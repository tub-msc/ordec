# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Routing on the track grid: pin access, pattern and maze search, and the
negotiated-congestion loop that resolves their conflicts.

It works on grid nodes and plain geometry values, so a routing problem is a
dict of terminals and its result a set of edges.
"""

import bisect
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass
import heapq

from public import public

from ordec.core.geoprim import D4, East, North, Rect4I, South, Vec2I, West


# Metal levels of the routing window from the pin-access metal up, which
# index StackLayers.metals and GridConfig.metals: M2 and M4 vertical, M3 and
# M5 horizontal.
M1, M2, M3, M4, M5 = range(5)
VERT = (M2, M4)        # vertical routing layers (move in y)
HORIZ = (M1, M3, M5)   # horizontal layers (move in x), M1 with use_m1

# Grid node (x track, y track, metal level), and a point (x, y) on the track
# or gcell grid.
GridNode = tuple[int, int, int]
GridPoint = tuple[int, int]


@public
class EscapeCapacityError(RuntimeError):
    """An edge has fewer free escape tracks than ports, which a wider die
    (North, South) or more rows (West, East) resolves."""

    def __init__(self, message: str, deficit: int, edge: D4):
        super().__init__(message)
        self.deficit = deficit   # missing escape tracks on that edge
        self.edge = edge


@public
class PinAccessError(RuntimeError):
    """A terminal cannot be reached on the grid, which no floorplan
    resolves."""


@public
class CongestionError(RuntimeError):
    """The routing did not converge, which a larger floorplan resolves."""


@dataclass(frozen=True)
class RouteSeg:
    """One routed segment of a net: a two-pin connection, its min-area
    extensions or its port escape."""
    edges: tuple[tuple[GridNode, GridNode], ...]
    nodes: frozenset[GridNode]
    pairs: tuple[tuple[int, GridNode], ...]  #: (terminal index, node) endpoints
    #: Nodes too close to an off-track bridge or a Metal1 landing
    shadows: tuple[GridNode, ...] = ()


@dataclass(frozen=True)
class RoutingResult:
    """A block's routing, by net name."""
    nets: dict          #: Routed edges and terminal access nodes
    port_escape: dict   #: Escape track and side of each port
    term_via: dict[str, dict[GridNode, Vec2I]]    #: Off-track vias
    term_land: dict[str, dict[GridNode, Rect4I]]  #: Metal1 landings
    reserved: frozenset[GridNode]  #: Shadows of the off-track bridges
    sub_nodes: dict     #: Access nodes reached through the sub-via


@dataclass(frozen=True)
class Access:
    """A Via1 position on a pin and the Metal2 node it reaches."""
    xi: int
    yi: int
    via: Vec2I
    land: Rect4I | None = None   #: Metal1 landing turned to the pin, if any


def escape_row(cfg: 'GridConfig', edge: D4) -> int:
    """The signal track a port escapes on, just inside the North or South
    rail."""
    if edge == North:
        return cfg.y_track_max - 1
    if edge == South:
        return 1
    raise ValueError(f"port edge must be North or South, not {edge!r}")


def escape_col(xmax: int, edge: D4) -> int:
    """The track a port escapes on, just inside the West or East edge."""
    if edge == West:
        return 1
    if edge == East:
        return xmax - 1
    raise ValueError(f"port edge must be West or East, not {edge!r}")


PORT_EDGES = (North, South, West, East)


def access_cut(cfg: 'GridConfig', rail: bool, direct: bool = False
        ) -> 'GridCut':
    if rail or direct or cfg.cuts[M1] is None:
        return cfg.cuts[M2]
    return cfg.cuts[M1]


def bridge_footprint(cfg: 'GridConfig', access: Access) -> Rect4I:
    """The Metal2 rect of an off-track access: the bridge to the track, the
    landing and the via pad."""
    m2 = cfg.metals[M2]
    m2_half = m2.width // 2
    pad_cross, pad_along = m2.pad_below or (0, 0)
    via_x, via_y = access.via
    tx = access.xi * cfg.x_pitch
    return Rect4I(min(via_x - pad_cross, min(via_x, tx) - m2_half),
        via_y - max(m2.land_half, pad_along),
        max(via_x + pad_cross, max(via_x, tx) + m2_half),
        via_y + max(m2.land_half, pad_along))


def tap_m2_land(cfg: 'GridConfig') -> tuple[int, int]:
    """Half sizes of a rail tap's Metal2 landing, pads included."""
    m2 = cfg.metals[M2]
    half_w, half_h = m2.width // 2, m2.land_half
    for pad in (m2.pad_below, m2.pad_above):
        if pad is not None:
            half_w, half_h = max(half_w, pad[0]), max(half_h, pad[1])
    return half_w, half_h


def landing_access(rects: list[Rect4I], cfg: 'GridConfig') -> list[Access]:
    """Via positions on a pin that a landing encloses
    (``GridConfig.sub_land``), on track first."""
    if not rects:
        return []
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    m2 = cfg.metals[M2]
    mg = cfg.manufacturing_grid

    def covered(px, py):
        return any(r.lx <= px <= r.ux and r.ly <= py <= r.uy for r in rects)

    xlo = min(r.lx for r in rects); xhi = max(r.ux for r in rects)
    on, off = [], []
    for yi in range(1, cfg.y_track_max):
        if not cfg.is_signal_track(yi):
            continue
        ty = yi * y_pitch
        for xi in range(xlo // x_pitch, xhi // x_pitch + 2):
            if (xi - m2.track_off) % m2.track_mult:
                continue
            tx = xi * x_pitch
            if covered(tx, ty):
                on.append(Access(xi, yi, Vec2I(tx, ty)))
                continue
            # Off-track: a via on the pin, bridged to the column on Metal2.
            row = [r for r in rects if r.ly <= ty <= r.uy]
            if not row:
                continue
            lo = min(r.lx for r in row); hi = max(r.ux for r in row)
            vx = max(lo, min(hi, round(tx / mg) * mg))
            if covered(vx, ty):
                off.append(Access(xi, yi, Vec2I(vx, ty)))
    return on + off


def access_nodes(rects: list[Rect4I], cfg: 'GridConfig',
        allow_rail: bool = False, direct: bool = False) -> list[Access]:
    """The Via1 positions on a pin and their Metal1 landings.

    A via sits where a track crossing leaves the pin enough enclosure. A
    pin without one falls back to :func:`union_access`, then
    :func:`offtrack_access`, whose vias have no landing. Rails (``allow_rail``)
    take any track.
    """
    if not rects:
        return []
    cut = access_cut(cfg, allow_rail, direct)
    half_w, endcap = cfg.metals[M1].pad_above
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    m2 = cfg.metals[M2]
    found = {}   # (xi, yi) -> (Access, tier). tier 0 = paired endcap
    for (x0, y0, x1, y1) in rects:
        for xi in range(x0 // x_pitch, x1 // x_pitch + 2):
            if (xi - m2.track_off) % m2.track_mult:
                continue
            track_x = xi * x_pitch
            left, right = track_x - cut.half - x0, x1 - (track_x + cut.half)
            if left < cut.encl or right < cut.encl:
                continue
            ylo, yhi = (0, cfg.y_track_max) if allow_rail else (1, cfg.y_track_max - 1)
            for yi in range(ylo, yhi + 1):
                if not allow_rail and not cfg.is_signal_track(yi):
                    continue
                track_y = yi * y_pitch
                bottom, top = track_y - cut.half - y0, y1 - (track_y + cut.half)
                if bottom < cut.encl or top < cut.encl:
                    continue
                # Via1 needs its endcap on two opposite sides, which a tall pin
                # gives vertically and a wide one horizontally. Otherwise the
                # landing reaches past the pin.
                pair_x = left >= cut.encl_endcap and right >= cut.encl_endcap
                pair_y = bottom >= cut.encl_endcap and top >= cut.encl_endcap
                pair = pair_x or pair_y
                if not (pair
                        or max(left, right, bottom, top) >= cut.encl_endcap):
                    continue
                if pair_x and not pair_y:
                    land = Rect4I(track_x - endcap, track_y - half_w,
                            track_x + endcap, track_y + half_w)
                else:
                    land = Rect4I(track_x - half_w, track_y - endcap,
                            track_x + half_w, track_y + endcap)
                key, tier = (xi, yi), 0 if pair else 1
                if key not in found or tier < found[key][1]:
                    found[key] = (Access(xi, yi, Vec2I(track_x, track_y),
                        land), tier)
    if found:
        # Only the best tier, so all candidates of a pin are alike.
        best = min(tier for _access, tier in found.values())
        return [access for access, tier in found.values() if tier == best]
    if allow_rail:
        return []
    union = union_access(rects, cfg, direct)
    if union:
        return union
    return offtrack_access(rects, cfg, direct)



def offtrack_access(rects: list[Rect4I], cfg: 'GridConfig',
        direct: bool = False) -> list[Access]:
    """Vias on a pin off the vertical tracks, bridged to the nearest one on
    Metal2. The pin itself gives the endcap."""
    if not rects:
        return []
    cut = access_cut(cfg, False, direct)
    mgrid = cfg.manufacturing_grid
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    m2 = cfg.metals[M2]
    out = []
    for (x0, y0, x1, y1) in rects:
        # via-x range in rect
        xlo, xhi = x0 + cut.half + cut.encl, x1 - cut.half - cut.encl
        if xhi < xlo:
            continue
        for yi in range(1, cfg.y_track_max):
            if not cfg.is_signal_track(yi):
                continue
            track_y = yi * y_pitch
            bottom, top = track_y - cut.half - y0, y1 - (track_y + cut.half)
            if bottom < cut.encl or top < cut.encl:
                continue
            # The grid x in the pin nearest a Metal2 track, and the track
            # on the other side as a second candidate.
            mid = (xlo + xhi) / 2
            near = round((mid / x_pitch - m2.track_off) / m2.track_mult) \
                * m2.track_mult + m2.track_off
            other = near - m2.track_mult if near * x_pitch >= mid \
                else near + m2.track_mult
            # The pin gives the endcaps, vertically or else horizontally.
            pair_y = bottom >= cut.encl_endcap and top >= cut.encl_endcap
            for xi in (near, other):
                if xi < m2.track_off:
                    continue
                via_x = max(xlo, min(xhi, round(xi * x_pitch / mgrid) * mgrid))
                if not pair_y:
                    lo_x = x0 + cut.half + cut.encl_endcap
                    hi_x = x1 - cut.half - cut.encl_endcap
                    if hi_x < lo_x:
                        continue
                    via_x = max(lo_x, min(hi_x,
                        -(-via_x // mgrid) * mgrid))
                    via_x = min(hi_x // mgrid * mgrid,
                        max(-(-lo_x // mgrid) * mgrid, via_x))
                left, right = via_x - cut.half - x0, x1 - (via_x + cut.half)
                if not (pair_y or (left >= cut.encl_endcap
                        and right >= cut.encl_endcap)):
                    continue
                out.append(Access(xi, yi, Vec2I(via_x, track_y)))
    return out



def union_access(rects: list[Rect4I], cfg: 'GridConfig', direct: bool = False
        ) -> list[Access]:
    """On-track vias on a pin that only its rects together enclose, measured
    by casting rays from the via; the landing grows where the metal reaches
    furthest."""
    if not rects:
        return []
    cut = access_cut(cfg, False, direct)
    half_w, endcap = cfg.metals[M1].pad_above
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    m2 = cfg.metals[M2]
    mgrid = cfg.manufacturing_grid

    def covered(px, py):
        return any(rect.lx <= px <= rect.ux and rect.ly <= py <= rect.uy
            for rect in rects)

    def reach(cx, cy, dx, dy):   # contiguous Metal1 extent from the via centre
        d = 0
        while covered(cx + dx * (d + mgrid), cy + dy * (d + mgrid)):
            d += mgrid
        return d

    xlo, xhi = min(r.lx for r in rects), max(r.ux for r in rects)
    out = []
    for xi in range(xlo // x_pitch, xhi // x_pitch + 2):
        if (xi - m2.track_off) % m2.track_mult:
            continue
        track_x = xi * x_pitch
        for yi in range(1, cfg.y_track_max):
            if not cfg.is_signal_track(yi) or not covered(track_x, yi * y_pitch):
                continue
            track_y = yi * y_pitch
            left = reach(track_x, track_y, -1, 0) - cut.half
            right = reach(track_x, track_y, 1, 0) - cut.half
            bottom = reach(track_x, track_y, 0, -1) - cut.half
            top = reach(track_x, track_y, 0, 1) - cut.half
            if (min(left, right, bottom, top) < cut.encl
                    or max(left, right, bottom, top) < cut.encl_endcap):
                continue
            pair_x = left >= cut.encl_endcap and right >= cut.encl_endcap
            pair_y = bottom >= cut.encl_endcap and top >= cut.encl_endcap
            if pair_x and not pair_y:
                land = Rect4I(track_x - endcap, track_y - half_w,
                        track_x + endcap, track_y + half_w)
            else:
                land = Rect4I(track_x - half_w, track_y - endcap,
                        track_x + half_w, track_y + endcap)
            out.append(Access(xi, yi, Vec2I(track_x, track_y), land))
    return out



def grid_moves(node: GridNode, cfg: 'GridConfig', xmax: int
        ) -> Iterator[tuple[GridNode, float]]:
    """The moves out of a node and their costs. A layer change costs
    ``cfg.via_cost`` and is not allowed on rail tracks."""
    xi, yi, layer = node
    on_signal = cfg.is_signal_track(yi)
    via_cost = cfg.via_cost
    # A layer change lands on a track of both layers. Moves along a wire stay
    # on the base grid.
    metals = cfg.metals

    def on_layer(to_layer):
        metal = metals[to_layer]
        c = xi if to_layer in VERT else yi
        return (c - metal.track_off) % metal.track_mult == 0
    # Vertical moves reach the edge rails, where a supply-tied terminal can
    # sit.
    if layer == M1:                      # horizontal, below M2 (use_m1)
        if xi + 1 <= xmax: yield (xi + 1, yi, M1), 1.0
        if xi - 1 >= 0:    yield (xi - 1, yi, M1), 1.0
        if on_layer(M2): yield (xi, yi, M2), via_cost
    elif layer == M2:                    # vertical (move in y, rails pass through)
        if yi + 1 <= cfg.y_track_max: yield (xi, yi + 1, M2), 1.0
        if yi - 1 >= 0:               yield (xi, yi - 1, M2), 1.0
        if on_signal and on_layer(M3): yield (xi, yi, M3), via_cost
        if on_signal and cfg.use_m1 and on_layer(M1):
            yield (xi, yi, M1), via_cost
    elif layer == M3:                    # horizontal (move in x), via down to M2, up to M4
        if xi + 1 <= xmax: yield (xi + 1, yi, M3), 1.0
        if xi - 1 >= 0:    yield (xi - 1, yi, M3), 1.0
        if on_layer(M2): yield (xi, yi, M2), via_cost
        if on_signal and cfg.use_upper and on_layer(M4):
            yield (xi, yi, M4), via_cost
    elif layer == M4:                    # vertical (second vertical layer)
        if yi + 1 <= cfg.y_track_max: yield (xi, yi + 1, M4), 1.0
        if yi - 1 >= 0:               yield (xi, yi - 1, M4), 1.0
        if on_signal:
            if on_layer(M3): yield (xi, yi, M3), via_cost
            if cfg.use_m5 and on_layer(M5): yield (xi, yi, M5), via_cost
    elif layer == M5:                    # horizontal (second horizontal layer)
        if xi + 1 <= xmax: yield (xi + 1, yi, M5), 1.0
        if xi - 1 >= 0:    yield (xi - 1, yi, M5), 1.0
        if on_layer(M4): yield (xi, yi, M4), via_cost



class GridAdjacency(dict):
    """The moves of each node without the blocked ones, computed on first
    use, since a maze search touches only a small part of the grid."""

    def __init__(self, cfg: 'GridConfig', xmax: int,
            blocked: frozenset[GridNode] = frozenset()):
        super().__init__()
        self.cfg = cfg
        self.xmax = xmax
        self.blocked = blocked

    def __missing__(self, node: GridNode) -> tuple[tuple[GridNode, float], ...]:
        moves = tuple(move for move in grid_moves(node, self.cfg, self.xmax)
            if move[0] not in self.blocked)
        self[node] = moves
        return moves



def astar(starts: Iterable[GridNode], goals: Iterable[GridNode], cfg: 'GridConfig',
        xmax: int, history: dict[GridNode, float], occupancy: dict[GridNode, int],
        own_use: dict[GridNode, int], penalty: float,
        allowed: frozenset[GridPoint] | None = None,
        adj: 'GridAdjacency | None' = None) -> list[GridNode] | None:
    """The cheapest path from a start to a goal, or None.

    A node costs its congestion ``history``, plus ``penalty`` per other net
    on it unless the net already uses it (``own_use``). ``allowed`` limits
    the search to a corridor of ``(xi, yi)``.
    """
    goal_set = set(goals)
    # Distance to the goals' bounding box, a lower bound computed in O(1).
    gx_lo = min(n[0] for n in goals); gx_hi = max(n[0] for n in goals)
    gy_lo = min(n[1] for n in goals); gy_hi = max(n[1] for n in goals)
    # Plus the layer changes the path needs at least, since a layer moves
    # only along its direction.
    goal_classes = {n[2] in VERT for n in goals}
    goal_vert = goal_classes.pop() if len(goal_classes) == 1 else None
    via_cost = cfg.via_cost

    def heuristic(node):
        xi, yi = node[0], node[1]
        dx = gx_lo - xi if xi < gx_lo else (xi - gx_hi if xi > gx_hi else 0)
        dy = gy_lo - yi if yi < gy_lo else (yi - gy_hi if yi > gy_hi else 0)
        vert = node[2] in VERT
        if dx and dy:            # needs both classes: 1 change, 2 if it must return
            changes = 1 if goal_vert is None else (2 if vert == goal_vert else 1)
        elif dx:                 # needs a horizontal layer at some point
            changes = vert + (1 if goal_vert else 0)
        elif dy:                 # needs a vertical layer at some point
            changes = (not vert) + (0 if goal_vert or goal_vert is None else 1)
        else:
            changes = 0 if goal_vert is None or vert == goal_vert else 1
        return dx + dy + changes * via_cost

    frontier = []
    cost = {}            # node -> cheapest known cost to reach it
    came_from = {}
    hist_cost, occupants = history.get, occupancy.get
    for start in starts:
        start_cost = hist_cost(start, 0.0)
        if start not in own_use:
            start_cost += penalty * occupants(start, 0)
        cost[start] = start_cost
        heapq.heappush(frontier, (start_cost + heuristic(start), 0.0, start))
    heappush, heappop = heapq.heappush, heapq.heappop
    while frontier:
        _, _, current = heappop(frontier)
        if current in goal_set:
            path = [current]
            while current in came_from:
                current = came_from[current]; path.append(current)
            return path[::-1]
        moves = adj[current] if adj is not None else grid_moves(current, cfg, xmax)
        cur_cost = cost[current]
        for neighbor, step in moves:
            if allowed is not None and (neighbor[0], neighbor[1]) not in allowed:
                continue
            new_cost = cur_cost + step + hist_cost(neighbor, 0.0)
            if neighbor not in own_use:
                new_cost += penalty * occupants(neighbor, 0)
            if neighbor not in cost or new_cost < cost[neighbor]:
                cost[neighbor] = new_cost; came_from[neighbor] = current
                # Ties go to the deeper node, which follows one of many equal
                # paths instead of all of them.
                heappush(frontier,
                    (new_cost + heuristic(neighbor), -new_cost, neighbor))
    return None



def gcell_astar(starts: Iterable[GridPoint], goal: GridPoint,
        gcell_xmax: int, gcell_ymax: int,
        gcell_cost: Callable[[GridPoint], float]) -> list[GridPoint]:
    """The cheapest path on the gcell grid from a start to ``goal``."""
    frontier = []
    cost = {}
    came_from = {}
    for start in starts:
        cost[start] = 0.0
        heapq.heappush(frontier, (abs(start[0] - goal[0]) + abs(start[1] - goal[1]), start))
    while frontier:
        _, current = heapq.heappop(frontier)
        if current == goal:
            path = [current]
            while current in came_from:
                current = came_from[current]; path.append(current)
            return path
        cur_x, cur_y = current
        for nbr_x, nbr_y in ((cur_x + 1, cur_y), (cur_x - 1, cur_y),
                             (cur_x, cur_y + 1), (cur_x, cur_y - 1)):
            if not (0 <= nbr_x <= gcell_xmax and 0 <= nbr_y <= gcell_ymax):
                continue
            nbr = (nbr_x, nbr_y)
            new_cost = cost[current] + gcell_cost(nbr)
            if nbr not in cost or new_cost < cost[nbr]:
                cost[nbr] = new_cost; came_from[nbr] = current
                heapq.heappush(frontier,
                    (new_cost + abs(nbr_x - goal[0]) + abs(nbr_y - goal[1]), nbr))
    return [goal]



def global_route(routed_nets: dict[str, 'NetInfo'],
        term_access: dict, cfg: 'GridConfig', xmax: int, gcell_w: int = 5,
        gcell_h: int = 5) -> dict[str, frozenset[GridPoint]]:
    """Each net's corridor of tracks for the detailed routing: a tree on a
    grid of gcells, routed with negotiated congestion, plus one gcell
    around it."""
    def gcell_of(node):
        return (node[0] // gcell_w, node[1] // gcell_h)

    gcell_xmax = xmax // gcell_w + 1
    gcell_ymax = cfg.y_track_max // gcell_h + 1
    net_gcells = {}
    for net_name in routed_nets:
        net_gcells[net_name] = list({gcell_of(node)
            for term in term_access[net_name] for node in term})
    gcell_cap = gcell_w + gcell_h
    history = {}
    penalty = [0.5]
    demand = {}
    corridors = {}

    def gcell_cost(gcell):
        return (1.0 + history.get(gcell, 0.0)
            + penalty[0] * max(0, demand.get(gcell, 0)))

    def route(net_name):
        gcells = net_gcells[net_name]
        if not gcells:
            raise PinAccessError(f"net {net_name!r} has no routable pin access "
                "(a terminal pin could not be reached on or off the track grid)")
        tree = {gcells[0]}
        for gcell in gcells[1:]:
            if gcell not in tree:
                tree.update(gcell_astar(tree, gcell,
                    gcell_xmax, gcell_ymax, gcell_cost))
        return tree

    for net_name in routed_nets:
        corridors[net_name] = route(net_name)
        for gcell in corridors[net_name]:
            demand[gcell] = demand.get(gcell, 0) + 1

    for _ in range(400):
        congested = {gcell for gcell, d in demand.items() if d > gcell_cap}
        if not congested:
            break
        for gcell in congested:
            history[gcell] = history.get(gcell, 0.0) + 1.0
        penalty[0] = min(penalty[0] * 1.3, 40.0)
        for net_name in list(routed_nets):
            if not (corridors[net_name] & congested):
                continue
            for gcell in corridors[net_name]:
                demand[gcell] -= 1
            corridors[net_name] = route(net_name)
            for gcell in corridors[net_name]:
                demand[gcell] = demand.get(gcell, 0) + 1

    for net_name in corridors:
        halo = set()
        for (gcell_x, gcell_y) in corridors[net_name]:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    halo.add((gcell_x + dx, gcell_y + dy))
        corridors[net_name] = frozenset(
            (gcell_x * gcell_w + dx, gcell_y * gcell_h + dy)
            for (gcell_x, gcell_y) in halo
            for dx in range(gcell_w) for dy in range(gcell_h))
    return corridors



def mst_edges(points: list[GridPoint]) -> list[tuple[int, int]]:
    """Prim's minimum spanning tree in the Manhattan metric, as index pairs.
    Its edges are the two-pin segments a net is routed and ripped up by."""
    n = len(points)
    if n <= 1:
        return []
    INF = float('inf')
    dist = [INF] * n
    near = [0] * n
    in_tree = [False] * n
    dist[0] = 0
    edges = []
    for _ in range(n):
        best, bi = INF, -1
        for i in range(n):
            if not in_tree[i] and dist[i] < best:
                best, bi = dist[i], i
        in_tree[bi] = True
        if bi != 0:
            edges.append((near[bi], bi))
        bx, by = points[bi]
        for j in range(n):
            if not in_tree[j]:
                d = abs(points[j][0] - bx) + abs(points[j][1] - by)
                if d < dist[j]:
                    dist[j] = d
                    near[j] = bi
    return edges


def shape_blockage(shapes: dict[int, list[Rect4I]], cfg: 'GridConfig',
        xmax: int) -> set[GridNode]:
    """The grid nodes whose wire metal would come within spacing of the
    fixed rects ``shapes`` (``{metal level: [rect]}``)."""
    blocked = set()
    for layer, rects in shapes.items():
        metal = cfg.metals[layer]
        half_w, ext = metal.width // 2, metal.ext
        reach_x, reach_y = (half_w, ext) if layer in VERT else (ext, half_w)
        reach_x += metal.space
        reach_y += metal.space
        for r in rects:
            # The nodes strictly inside the rect grown by the reach.
            x0 = max(0, (r.lx - reach_x) // cfg.x_pitch + 1)
            x1 = min(xmax, -(-(r.ux + reach_x) // cfg.x_pitch) - 1)
            y0 = max(0, (r.ly - reach_y) // cfg.y_pitch + 1)
            y1 = min(cfg.y_track_max, -(-(r.uy + reach_y) // cfg.y_pitch) - 1)
            for xi in range(x0, x1 + 1):
                for yi in range(y0, y1 + 1):
                    blocked.add((xi, yi, layer))
    return blocked


def spacing_reach(cfg: 'GridConfig') -> dict[int, int]:
    """``{metal level: steps}`` within which two wire ends on a track
    conflict, ``d * step < 2 * ext + space``."""
    reach = {}
    for layer in (M1, M2, M3, M4, M5):
        metal = cfg.metals[layer]
        step = cfg.y_pitch if layer in VERT else cfg.x_pitch
        reach[layer] = max(1, -(-(2 * metal.ext + metal.space) // step) - 1)
    return reach


def spacing_neighbors(node: GridNode, reach: dict[int, int]
        ) -> tuple[GridNode, ...]:
    """The nodes on the same track whose wire ends would be too close to
    those of ``node``. Parallel tracks are a pitch apart and never are."""
    xi, yi, layer = node
    r = reach[layer]
    if layer in HORIZ:
        return tuple((xi + d, yi, layer)
            for d in range(-r, r + 1) if d)
    if layer in VERT:
        return tuple((xi, yi + d, layer)
            for d in range(-r, r + 1) if d)
    return ()



class Congestion:
    """Who uses which node, and where that conflicts, kept up to date as
    segments are added and removed.

    An owner is a net name, or ``('shadow', net)`` for the shadow of an
    off-track bridge or a Metal1 landing, which conflicts like a net but is
    never ripped up on its own.
    """

    def __init__(self, reach: dict[int, int],
            foot_rects: dict | None = None):
        self.reach = reach
        # key -> (rect, kind, spacing) of the off-grid access shapes. Two of one
        # kind and of different nets within spacing conflict.
        self.foot_rects = foot_rects or {}
        self.foot = {}        # key -> refcount of chosen accesses
        self.foot_bad = set() # frozenset of two conflicting foot keys
        self.history = {}     # node -> accumulated historical-congestion cost
        self.occupancy = {}   # node -> number of owners currently using it
        self.node_nets = {}   # node -> set(owner)
        self.routes = {}      # net -> {segment key: RouteSeg}
        self.net_use = {}     # owner -> {node: segments of that owner on it}
        self.overused = set()
        self.spacing_bad = set()   # canonical (lower, upper) node pairs

    def update_spacing(self, node: GridNode):
        # The same-track pairs this node belongs to or lies between, since a
        # gap between two pieces of one net is a notch.
        xi, yi, layer = node
        r = self.reach.get(layer)
        if r is None:
            return
        if layer in HORIZ:
            line = [(xi + d, yi, layer) for d in range(-r, r + 1)]
        else:
            line = [(xi, yi + d, layer) for d in range(-r, r + 1)]
        occ = [self.node_nets.get(n) and {o for o in self.node_nets[n]
            if not isinstance(o, tuple)} for n in line]
        for i in range(len(line)):
            for j in range(i + 1, min(i + r + 1, len(line))):
                if not i <= r <= j:
                    continue
                a, b = line[i], line[j]
                pair = (a, b) if a < b else (b, a)
                here, there = occ[i], occ[j]
                bad = False
                if here and there:
                    shared = here & there
                    if not shared:
                        bad = True
                    elif j - i >= 2:
                        # A gap of free nodes is filled by the notch
                        # healing of flow.emit_net_direct.
                        bad = not any(
                            all(o in k_occ if k_occ
                                else not self.node_nets.get(n)
                                for n, k_occ in zip(line[i + 1:j],
                                    occ[i + 1:j]))
                            for o in shared)
                if bad:
                    self.spacing_bad.add(pair)
                else:
                    self.spacing_bad.discard(pair)

    def add_nodes(self, owner: Hashable, nodes: Iterable[GridNode]):
        use = self.net_use.setdefault(owner, {})
        for node in nodes:
            count = use.get(node, 0)
            use[node] = count + 1
            if count == 0:   # first segment of this owner on the node
                self.occupancy[node] = self.occupancy.get(node, 0) + 1
                self.node_nets.setdefault(node, set()).add(owner)
                self.update_overuse(node)
                self.update_spacing(node)

    def remove_nodes(self, owner: Hashable, nodes: Iterable[GridNode]):
        use = self.net_use[owner]
        for node in nodes:
            count = use[node] - 1
            if count:
                use[node] = count
            else:
                del use[node]
                self.occupancy[node] = self.occupancy[node] - 1
                self.node_nets[node].discard(owner)
                self.update_overuse(node)
                self.update_spacing(node)

    def update_overuse(self, node: GridNode):
        # Shadows may share a node, since the footprint pairs check their
        # spacing. A node is overused once a net shares it.
        owners = self.node_nets.get(node, ())
        real = sum(1 for o in owners if not isinstance(o, tuple))
        if real >= 1 and len(owners) >= 2 or real >= 2:
            self.overused.add(node)
        else:
            self.overused.discard(node)

    def add_seg(self, net_name: str, key: Hashable, seg: RouteSeg):
        self.routes[net_name][key] = seg
        self.add_nodes(net_name, seg.nodes)
        if seg.shadows:
            self.add_nodes(('shadow', net_name), seg.shadows)
        for ti, node in seg.pairs:
            for kind in ('m2', 'm1', 'via', 'mcon'):
                self.add_foot((net_name, ti, node, kind))

    def remove_seg(self, net_name: str, key: Hashable):
        seg = self.routes[net_name].pop(key)
        self.remove_nodes(net_name, seg.nodes)
        if seg.shadows:
            self.remove_nodes(('shadow', net_name), seg.shadows)
        for ti, node in seg.pairs:
            for kind in ('m2', 'm1', 'via', 'mcon'):
                self.remove_foot((net_name, ti, node, kind))

    def add_foot(self, key: Hashable):
        entry = self.foot_rects.get(key)
        if entry is None:
            return
        count = self.foot.get(key, 0)
        self.foot[key] = count + 1
        if count:
            return
        (x0, y0, x1, y1), kind, sp = entry
        for other in self.foot:
            if other is key:
                continue
            (ox0, oy0, ox1, oy1), okind, _ = self.foot_rects[other]
            if okind != kind:   # different layers do not conflict
                continue
            if not (x0 - sp < ox1 and x1 + sp > ox0
                    and y0 - sp < oy1 and y1 + sp > oy0):
                continue
            # Same-net landings may overlap but not come within spacing apart.
            # Distinct cuts within spacing always conflict.
            if kind == 'm1' and other[0] == key[0]:
                overlap = (x0 < ox1 and x1 > ox0 and y0 < oy1 and y1 > oy0)
                if overlap:
                    continue
            self.foot_bad.add(frozenset((key, other)))

    def remove_foot(self, key: Hashable):
        if key not in self.foot:
            return
        count = self.foot[key] - 1
        if count:
            self.foot[key] = count
            return
        del self.foot[key]
        self.foot_bad = {pair for pair in self.foot_bad if key not in pair}

    def conflicts(self) -> tuple[set[GridNode], set[str]]:
        """The contested nodes and the nets to rip up."""
        nodes = set(self.overused)
        for pair in self.spacing_bad:
            nodes.update(pair)
        owners = set()
        for node in nodes:
            for owner in self.node_nets.get(node, ()):
                owners.add(owner)
                if isinstance(owner, tuple):
                    # A shadow's net can resolve it by moving its terminal.
                    owners.add(owner[1])
        for pair in self.foot_bad:
            for key in pair:
                owners.add(key[0])
                nodes.add(key[2])
        return nodes, {net for net in owners if net in self.routes}


def route_nets(routed_nets: dict[str, 'NetInfo'], pins: dict,
        cfg: 'GridConfig', xmax: int, port_nets: Iterable[str] = (),
        blocked: frozenset[GridNode] = frozenset(), m2_shapes: Iterable[Rect4I] = (),
        port_edges: dict[str, D4] | None = None,
        m1_shapes: Iterable[tuple[Rect4I, str | None]] = (),
        direct_pins: frozenset[tuple[str, str]] = frozenset()) -> RoutingResult:
    """Route the nets by negotiated congestion.

    Each net is split into two-pin segments along a spanning tree of its
    terminals, routed by L and Z patterns or by A*. Each pass then reroutes
    the segments on a conflict, at a rising cost, until none is left.

    Args:
        port_nets: the nets that escape to a die edge.
        blocked: nodes taken by fixed metal (:func:`shape_blockage`).
        m2_shapes: the fixed Metal2, which off-track bridges keep clear of.
        port_edges: the side each port leaves by. A port left out leaves by
            its nearest edge.
        m1_shapes: the Metal1 of the cells and its nets, which access
            landings keep clear of or merge with.
        direct_pins: the terminals on the pin-access metal of a stack with
            an access layer.
    """
    if port_edges:
        # An unknown name would fall back to the nearest edge in silence.
        # Supplies leave on their stripes, so their names are ignored.
        known = set(port_nets) | set(cfg.supply_net_names)
        unknown = sorted(set(port_edges) - known)
        if unknown:
            raise ValueError(
                f"port_edges names {unknown}, which are no escaped ports of "
                f"this block. Its ports are {sorted(port_nets)}")
        bad = [edge for edge in port_edges.values() if edge not in PORT_EDGES]
        if bad:
            raise ValueError(f"port_edges sides must be North, South, East "
                f"or West, not {bad}")
        if not cfg.use_upper:
            vertical = sorted(name for name, edge in port_edges.items()
                if edge in (North, South))
            if vertical:
                raise ValueError(
                    f"ports {vertical} name the North or South side, whose "
                    "Metal4 pads are unreachable with use_upper disabled")

    # The access candidates per terminal, and the off-track vias and landings
    # by (net, terminal, node), since pins can share a candidate node.
    term_access = {}
    term_via = {}
    term_land = {}
    foot_rects = {}   # (net, ti, node, kind) -> off-grid access shape
    sub_nodes = set()  # (net, node) reached through a pin-access sub-via
    sole = {}   # node -> (net, inst, pin) for terminals with a single candidate
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch

    m1, m2, m3, m4 = (cfg.metals[M1], cfg.metals[M2], cfg.metals[M3],
        cfg.metals[M4])
    sub_via, via1 = cfg.cuts[M1], cfg.cuts[M2]
    # Off-track candidates whose Metal2 bridge comes within spacing of fixed
    # Metal2 are dropped.
    spacing = m2.space
    m1_spacing = m1.space
    m2_half_w = m2.width // 2

    # Cell metal on the pin layer, bucketed by x so a landing checks only
    # its neighborhood.
    m1_buckets = {}
    for rect, snet in m1_shapes:
        for bx in range(rect.lx // 10000, rect.ux // 10000 + 1):
            m1_buckets.setdefault(bx, []).append((rect, snet))

    def land_clear(own_nets, land):
        # The landing keeps spacing from foreign metal, and from its own
        # net's metal unless it overlaps it.
        x0, y0, x1, y1 = land
        merged = False
        near_own = False
        for bx in range((x0 - m1_spacing) // 10000,
                (x1 + m1_spacing) // 10000 + 1):
            for rect, snet in m1_buckets.get(bx, ()):
                if (x0 - m1_spacing < rect.ux and x1 + m1_spacing > rect.lx
                        and y0 - m1_spacing < rect.uy
                        and y1 + m1_spacing > rect.ly):
                    if snet not in own_nets:
                        return False
                    near_own = True
                    if (x0 <= rect.ux and x1 >= rect.lx
                            and y0 <= rect.uy and y1 >= rect.ly):
                        merged = True
        return merged or not near_own

    def bridge_clear(access):
        via_x, via_y = access.via
        x_lo = min(via_x, access.xi * x_pitch) - m2_half_w - spacing
        x_hi = max(via_x, access.xi * x_pitch) + m2_half_w + spacing
        y_lo = via_y - m2.land_half - spacing
        y_hi = via_y + m2.land_half + spacing
        for r in m2_shapes:
            if x_lo < r.ux and x_hi > r.lx and y_lo < r.uy and y_hi > r.ly:
                return False
        return True

    for net_name, net in routed_nets.items():
        cands = []
        for ti, (iname, pname) in enumerate(net.terminals):
            term = []
            # A supply pin's metal carries the rail's net.
            own_nets = {net_name}
            if pname == cfg.vdd_pin:
                own_nets.add(cfg.vdd_net)
            elif pname == cfg.vss_pin:
                own_nets.add(cfg.vss_net)
            rail = pname in cfg.supply_pin_names
            # With an access layer, signal pins are reached through a Metal1
            # landing, and sub-layer pins also through the sub-via.
            direct = (iname, pname) in direct_pins
            landing_based = sub_via is not None and not rail
            is_sub = landing_based and not direct

            def try_candidates(candidates):
                for access in candidates:
                    node = (access.xi, access.yi, M2)
                    if node in blocked:   # taken by fixed metal
                        continue
                    # an alternative beyond the die
                    if not 0 <= access.xi <= xmax:
                        continue
                    via_x, via_y = access.via
                    off_track = access.via != (access.xi * x_pitch,
                        access.yi * y_pitch)
                    if off_track and not bridge_clear(access):
                        continue
                    if landing_based:
                        half_w, half_h = cfg.sub_land
                        land = Rect4I(via_x - half_w, via_y - half_h,
                            via_x + half_w, via_y + half_h)
                        if not land_clear(own_nets, land):
                            continue
                        if node in term:
                            continue
                        term.append(node)
                        if is_sub:
                            sub_nodes.add((net_name, node))
                        term_land[(net_name, ti, node)] = land
                        # The landing and its cuts are off-grid shapes for
                        # the conflict check.
                        foot_rects[(net_name, ti, node, 'm1')] = (
                            land, 'm1', m1.space)
                        vh = via1.half
                        foot_rects[(net_name, ti, node, 'via')] = (
                            Rect4I(via_x - vh, via_y - vh, via_x + vh,
                                via_y + vh), 'via', via1.space)
                        if is_sub:
                            sh = sub_via.half
                            foot_rects[(net_name, ti, node, 'mcon')] = (
                                Rect4I(via_x - sh, via_y - sh, via_x + sh,
                                    via_y + sh), 'mcon', sub_via.space)
                        if off_track:
                            term_via[(net_name, ti, node)] = access.via
                            foot_rects[(net_name, ti, node, 'm2')] = (
                                bridge_footprint(cfg, access), 'm2',
                                m2.space)
                        continue
                    if not off_track:
                        # Only a landing that protrudes from the pin needs
                        # clearance.
                        half_w, half_h = m1.pad_above
                        land = access.land if access.land is not None \
                            else Rect4I(via_x - half_w, via_y - half_h,
                                via_x + half_w, via_y + half_h)
                        inside = any(r.lx <= land.lx and r.ly <= land.ly
                                and r.ux >= land.ux and r.uy >= land.uy
                            for r in pins[iname][pname])
                        if not inside and not land_clear(own_nets, land):
                            continue
                    if node in term:
                        continue
                    term.append(node)
                    vh = via1.half
                    foot_rects[(net_name, ti, node, 'via')] = (
                        Rect4I(via_x - vh, via_y - vh, via_x + vh,
                            via_y + vh), 'via', via1.space)
                    if off_track:
                        term_via[(net_name, ti, node)] = access.via
                        foot_rects[(net_name, ti, node, 'm2')] = (
                            bridge_footprint(cfg, access), 'm2', m2.space)
                    elif access.land is not None:
                        term_land[(net_name, ti, node)] = access.land

            if direct:
                try_candidates(landing_access(pins[iname][pname], cfg))
            else:
                try_candidates(access_nodes(pins[iname][pname], cfg, rail,
                    False))
                if not term and not rail:
                    # Off-track vias need no landing, which may have collided.
                    try_candidates(offtrack_access(pins[iname][pname], cfg))
            if not term:
                raise PinAccessError(f"pin {iname}.{pname} (net {net_name!r}) "
                    "has no routable access point on or off the track grid")
            # Two nets whose only candidate is the same node cannot both route.
            if len(term) == 1:
                other = sole.get(term[0])
                if other is not None and other[0] != net_name:
                    raise PinAccessError(
                        f"pins {other[1]}.{other[2]} (net {other[0]!r}) and "
                        f"{iname}.{pname} (net {net_name!r}) share their only "
                        "grid access node, so both nets cannot be routed")
                sole[term[0]] = (net_name, iname, pname)
            cands.append(term)
        term_access[net_name] = cands

    # The detailed routing stays in each net's corridor, or falls back to the
    # whole grid.
    corridors = global_route(routed_nets, term_access, cfg, xmax)

    # Each port gets its own escape track on its edge, near the mean of its
    # pin candidates, so that each escape searches for one goal.
    def mean_pos(port_name, axis):
        cs = [n[axis] for term in term_access[port_name] for n in term]
        return sum(cs) / len(cs)

    def chosen_edge(port_name):
        if port_edges and port_name in port_edges:
            return port_edges[port_name]
        # The nearest edge, so that a port does not cross the block to leave.
        x = mean_pos(port_name, 0) * x_pitch
        y = mean_pos(port_name, 1) * y_pitch
        dists = {West: x, East: xmax * x_pitch - x,
            South: y, North: cfg.y_track_max * y_pitch - y}
        if not cfg.use_upper:
            # North and South pads sit on Metal4, which is off limits.
            dists.pop(North), dists.pop(South)
        return min(dists, key=dists.get)

    escape_at = {}   # port net -> (track index, edge)
    by_edge = {}
    for port_name in sorted(port_nets):
        by_edge.setdefault(chosen_edge(port_name), []).append(port_name)
    m4_half_w = m4.width // 2

    def pad_fits(x):
        # The pad must stay inside the die.
        return m4_half_w <= x * x_pitch <= xmax * x_pitch - m4_half_w

    for edge, names in by_edge.items():
        if edge in (North, South):
            yrow = escape_row(cfg, edge)
            usable = [x for x in range(m4.track_off, xmax + 1, m4.track_mult)
                if pad_fits(x) and (x, yrow, M4) not in blocked]
            axis = 0
        else:
            xcol = escape_col(xmax, edge)
            usable = [y for y in range(m3.track_off, cfg.y_track_max + 1,
                    m3.track_mult)
                if cfg.is_signal_track(y) and (xcol, y, M3) not in blocked]
            axis = 1
        if len(names) > len(usable):
            raise EscapeCapacityError(f"{len(names)} port escapes on the "
                f"{edge.lefdef()} edge need more tracks than the die has free "
                f"({len(usable)})", len(names) - len(usable), edge)
        prefs = sorted((mean_pos(name, axis), name) for name in names)
        prev = -1
        for k, (pref, port_name) in enumerate(prefs):
            hi = len(usable) - (len(prefs) - k)   # room for the ports after us
            prev = min(max(prev + 1, bisect.bisect_left(usable, round(pref))), hi)
            escape_at[port_name] = (usable[prev], edge)

    reach = spacing_reach(cfg)
    cong = Congestion(reach, foot_rects)
    history, occupancy = cong.history, cong.occupancy
    node_nets, routes, net_use = cong.node_nets, cong.routes, cong.net_use
    port_escape = {}      # port net -> (track, edge) of its pad
    penalty = [0.5]       # present-congestion penalty, raised each rip-up pass
    adj = GridAdjacency(cfg, xmax, blocked)

    # Segment keys per net: ('t', k) for spanning-tree edge k, 'seat' for the
    # access node of a one-terminal net, 'ext' for the min-area extensions and
    # 'esc' for the port escape.
    topo = {net_name: mst_edges([term[0][:2] for term in term_access[net_name]])
        for net_name in routed_nets}

    def make_node_cost(net_name):
        # Nodes of the net's own segments cost only history, so its segments
        # share tracks. For the min-area growth; A* inlines the same cost.
        own = net_use[net_name]
        def node_cost(node, _hist=history.get, _occ=occupancy.get, _own=own):
            base = _hist(node, 0.0)
            if node in _own:
                return base
            return base + penalty[0] * _occ(node, 0)
        return node_cost

    def jog_reserved(net_name, ti, node):
        # Reserve the nodes within spacing of an off-track terminal's
        # footprint, for its own net too.
        if (net_name, ti, node) not in term_via:
            return ()
        rect = foot_rects[(net_name, ti, node, 'm2')][0]
        xi, yi, _layer = node
        # A node's metal reaches past it by a wire end or a landing.
        margin = max(m2.ext, m2.land_half) + spacing
        shadows = []
        for nxi in (xi - m2.track_mult, xi + m2.track_mult):
            if not 0 <= nxi <= xmax:
                continue
            tx = nxi * x_pitch
            if (rect.lx - spacing >= tx + m2_half_w
                    or rect.ux + spacing <= tx - m2_half_w):
                continue
            for nyi in range(max(0, (rect.ly - margin) // y_pitch + 1),
                    min(cfg.y_track_max, (rect.uy + margin) // y_pitch) + 1):
                shadows.append((nxi, nyi, M2))
        return tuple(shadows)

    land_shadows = {}

    def land_reserved(net_name, ti, node):
        # Metal1 wires keep clear of a terminal's landing, its own net's too.
        foot = foot_rects.get((net_name, ti, node, 'm1'))
        if not cfg.use_m1 or foot is None:
            return ()
        key = (net_name, ti, node)
        if key not in land_shadows:
            land_shadows[key] = tuple(sorted(shape_blockage({M1: [foot[0]]},
                cfg, xmax)))
        return land_shadows[key]

    def pattern_route(net_name, starts, goals):
        # An L or Z path between the closest access nodes whose nodes are all
        # free, or None, which leaves the segment to A*.
        own = {net_name}

        def free(node):
            if node in blocked or history.get(node):
                return False
            here = node_nets.get(node)
            if here and here != own:
                return False
            for neighbor in spacing_neighbors(node, reach):
                there = node_nets.get(neighbor)
                if there and there - own:
                    return False
            return True

        def bendable(y):
            # A bend is a via between M2 and M3, so the row must be a signal
            # track that exists on M3.
            return (cfg.is_signal_track(y)
                and (y - m3.track_off) % m3.track_mult == 0)

        def m2_run(xi, y0, y1):
            step = 1 if y1 >= y0 else -1
            return [(xi, y, M2) for y in range(y0, y1 + step, step)]

        def m3_run(yi, x0, x1):
            step = 1 if x1 >= x0 else -1
            return [(x, yi, M3) for x in range(x0, x1 + step, step)]

        # Only the closest few pairs of access nodes.
        pairs = sorted(((s, g) for s in starts for g in goals),
            key=lambda sg: abs(sg[0][0] - sg[1][0]) + abs(sg[0][1] - sg[1][1]))
        for s, g in pairs[:8]:
            if s[2] != M2 or g[2] != M2:
                continue
            (x1, y1, _layer), (x2, y2, _layer) = s, g
            cands = []
            if x1 == x2:
                cands.append(m2_run(x1, y1, y2))
            else:
                if bendable(y2):
                    cands.append(m2_run(x1, y1, y2)
                        + m3_run(y2, x1, x2) + [(x2, y2, M2)])
                if bendable(y1):
                    cands.append([(x1, y1, M2)] + m3_run(y1, x1, x2)
                        + m2_run(x2, y1, y2))
            for path in cands:
                if all(map(free, path)):
                    return path
        # Z patterns: the crossover track swept between the endpoints.
        for s, g in pairs[:4]:
            if s[2] != M2 or g[2] != M2:
                continue
            (x1, y1, _layer), (x2, y2, _layer) = s, g
            if x1 == x2 or y1 == y2:
                continue
            y_lo, y_hi = sorted((y1, y2))
            for y_bend in range(y_lo + 1, y_hi):
                if not bendable(y_bend):
                    continue
                path = (m2_run(x1, y1, y_bend) + m3_run(y_bend, x1, x2)
                    + m2_run(x2, y_bend, y2))
                if all(map(free, path)):
                    return path
            # Horizontal-vertical-horizontal, on sampled bend columns.
            if bendable(y1) and bendable(y2):
                x_lo, x_hi = sorted((x1, x2))
                for x_bend in range(x_lo + 1, x_hi, max((x_hi - x_lo) // 16, 1)):
                    if (x_bend - m2.track_off) % m2.track_mult:
                        continue
                    path = ([(x1, y1, M2)] + m3_run(y1, x1, x_bend)
                        + m2_run(x_bend, y1, y2) + m3_run(y2, x_bend, x2)
                        + [(x2, y2, M2)])
                    if all(map(free, path)):
                        return path
        return None

    def route_seg(net_name, key, allowed):
        node_cost = make_node_cost(net_name)
        terms = term_access[net_name]
        own_use = net_use[net_name]

        if key == 'seat':
            node = terms[0][0]
            return RouteSeg((), frozenset((node,)), ((0, node),),
                jog_reserved(net_name, 0, node)
                + land_reserved(net_name, 0, node))

        if isinstance(key, tuple):        # ('t', k): one tree edge
            ti, tj = topo[net_name][key[1]]
            path = (pattern_route(net_name, terms[ti], terms[tj])
                or astar(terms[ti], terms[tj], cfg, xmax, history, occupancy,
                    own_use, penalty[0], allowed, adj)
                or astar(terms[ti], terms[tj], cfg, xmax, history, occupancy,
                    own_use, penalty[0], None, adj))
            if path is None:
                # The grid is connected, so this is permanent.
                raise PinAccessError(f"net {net_name!r} could not be routed: a "
                    "terminal is unreachable on the routing grid")
            shadows = (jog_reserved(net_name, ti, path[0])
                + jog_reserved(net_name, tj, path[-1])
                + land_reserved(net_name, ti, path[0])
                + land_reserved(net_name, tj, path[-1]))
            return RouteSeg(tuple(zip(path, path[1:])), frozenset(path),
                ((ti, path[0]), (tj, path[-1])), shadows)

        if key == 'esc':
            # Port escape: route the net to its reserved track at the die
            # edge, where the parent connects.
            tree = set(own_use)
            track, edge = escape_at[net_name]
            if edge in (North, South):
                yrow = escape_row(cfg, edge)
                goal = [(track, yrow, M4)]
                fallback = [(x, yrow, M4) for x
                    in range(m4.track_off, xmax + 1, m4.track_mult)
                    if pad_fits(x)]
            else:
                xcol = escape_col(xmax, edge)
                goal = [(xcol, track, M3)]
                fallback = [(xcol, y, M3) for y
                    in range(m3.track_off, cfg.y_track_max + 1, m3.track_mult)
                    if cfg.is_signal_track(y)]
            path = astar(tree, goal, cfg, xmax, history, occupancy, own_use,
                penalty[0], None, adj)
            if path is None:   # blocked track: any node on that edge will do
                path = astar(tree, fallback, cfg, xmax, history, occupancy,
                    own_use, penalty[0], None, adj)
            if path is None:
                # The grid is connected, so this is permanent.
                raise PinAccessError(f"port {net_name!r} cannot reach its "
                    f"{edge.lefdef()} edge")
            axis = 0 if edge in (North, South) else 1
            port_escape[net_name] = (path[-1][axis], edge)
            shadows = ()
            if edge in (West, East):
                # The side pad covers more of its row than the path, so
                # those nodes are reserved.
                row = path[-1][1]
                reach = (cfg.port_pad_inner + m3.space + m3.ext) // x_pitch
                cols = (range(0, reach + 1) if edge == West
                    else range(xmax - reach, xmax + 1))
                on_path = frozenset(path)
                shadows = tuple((x, row, M3) for x in cols
                    if 0 <= x <= xmax and (x, row, M3) not in on_path)
            return RouteSeg(tuple(zip(path, path[1:])), frozenset(path), (),
                shadows)

        # key == 'ext': each run of the net grown to the min-area span, inside
        # the negotiation so that a conflicting extension is rerouted.
        vert_runs, horiz_runs = {}, {}
        for (xi, yi, layer) in own_use:
            if layer in VERT: vert_runs.setdefault((layer, xi), set()).add(yi)
            elif layer in HORIZ: horiz_runs.setdefault((layer, yi), set()).add(xi)
        ext_edges, ext_nodes = [], set()

        def grow(coords, make_node, lo_b, hi_b, mat):
            run = sorted(coords)
            while run[-1] - run[0] < mat:
                hi, lo = run[-1] + 1, run[0] - 1
                hi_ok = hi <= hi_b and make_node(hi) not in blocked
                lo_ok = lo >= lo_b and make_node(lo) not in blocked
                # Toward the cheaper side when both are free.
                pick_hi = hi_ok and (not lo_ok
                    or node_cost(make_node(hi)) <= node_cost(make_node(lo)))
                if pick_hi:
                    ext_edges.append((make_node(run[-1]), make_node(hi)))
                    ext_nodes.add(make_node(hi)); run.append(hi)
                elif lo_ok:
                    ext_edges.append((make_node(run[0]), make_node(lo)))
                    ext_nodes.add(make_node(lo)); run.insert(0, lo)
                else:
                    break

        for (layer, xi), y_tracks in vert_runs.items():
            grow(y_tracks, lambda p, X=xi, L=layer: (X, p, L), 1,
                cfg.y_track_max - 1, cfg.metals[layer].min_area_tracks)
        for (layer, yi), x_tracks in horiz_runs.items():
            grow(x_tracks, lambda p, Y=yi, L=layer: (p, Y, L), 0, xmax,
                cfg.metals[layer].min_area_tracks)
        return RouteSeg(tuple(ext_edges), frozenset(ext_nodes), ())

    add_seg, remove_seg, conflicts = cong.add_seg, cong.remove_seg, cong.conflicts

    for net_name in routed_nets:
        routes[net_name] = {}
        net_use[net_name] = {}
        allowed = corridors[net_name]
        if len(term_access[net_name]) == 1:
            add_seg(net_name, 'seat', route_seg(net_name, 'seat', allowed))
        for k in range(len(topo[net_name])):
            add_seg(net_name, ('t', k), route_seg(net_name, ('t', k), allowed))
        add_seg(net_name, 'ext', route_seg(net_name, 'ext', allowed))
        if net_name in port_nets:
            add_seg(net_name, 'esc', route_seg(net_name, 'esc', allowed))

    # Each pass reroutes the segments on a conflict. A moved segment also
    # moves its net's extensions and escape.
    for iteration in range(3000):
        bad_nodes, bad_nets = conflicts()
        if not bad_nodes:
            break
        for node in bad_nodes:
            history[node] = history.get(node, 0.0) + 1.0
        penalty[0] = min(penalty[0] * 1.05, 50.0)
        # Once congestion has built up, let stubborn nets leave their corridor.
        allow_escape = iteration > 200
        for net_name in sorted(bad_nets):
            segs = routes[net_name]
            redo = {key for key, seg in segs.items()
                if not bad_nodes.isdisjoint(seg.nodes)}
            if redo - {'esc'}:
                redo |= {'ext', 'esc'} & segs.keys()
            order = [key for key in segs if key in redo]   # seat/topo, ext, esc
            for key in order:
                remove_seg(net_name, key)
            allowed = None if allow_escape else corridors[net_name]
            for key in order:
                add_seg(net_name, key, route_seg(net_name, key, allowed))
    else:
        raise CongestionError(
            f"router did not converge: {len(bad_nodes)} conflict nodes")

    # The vias and landings of the access nodes the segments chose. Two
    # terminals of a net may share a node only with the same via.
    routing, net_via, net_land = {}, {}, {}
    reserved = set()   # bridge-shadow nodes, kept clear of later wire growth
    for net_name, segs in routes.items():
        edges, pairs = [], []
        for seg in segs.values():
            edges.extend(seg.edges)
            pairs.extend(seg.pairs)
            reserved.update(seg.shadows)
        routing[net_name] = (edges, [node for _ti, node in pairs])
        tv = net_via.setdefault(net_name, {})
        tl = net_land.setdefault(net_name, {})
        seen = {}   # node -> terminal index that claimed it
        for ti, node in pairs:
            via = term_via.get((net_name, ti, node))
            if node in seen:
                if (seen[node] != ti
                        and via != term_via.get((net_name, seen[node], node))):
                    terms = routed_nets[net_name].terminals
                    a, b = terms[seen[node]], terms[ti]
                    raise PinAccessError(
                        f"net {net_name!r}: pins {a[0]}.{a[1]} and "
                        f"{b[0]}.{b[1]} landed on one grid node with "
                        "different via geometry")
                continue
            seen[node] = ti
            if via is not None:
                tv[node] = via
            # A sub-via terminal has a landing next to its off-track via.
            land = term_land.get((net_name, ti, node))
            if land is not None:
                tl[node] = land
    net_sub = {}
    for net_name, node in sub_nodes:
        net_sub.setdefault(net_name, set()).add(node)
    return RoutingResult(nets=routing, port_escape=port_escape,
        term_via=net_via, term_land=net_land, reserved=frozenset(reserved),
        sub_nodes=net_sub)



def tap_avoid_columns(routed_nets: dict[str, 'NetInfo'], pins: dict,
        cfg: 'GridConfig', direct_pins: frozenset[tuple[str, str]] = frozenset()
        ) -> set[int]:
    """The track columns where a rail tap would take every access candidate
    of a terminal, which deadlocks the routing.

    A tap takes a candidate whose min-area growth reaches its blocked nodes,
    or whose off-track bridge comes within spacing of its landing. The test
    is conservative: a false hit only moves a tap.
    """
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    m2 = cfg.metals[M2]
    mat, half_w, land_half = m2.min_area_tracks, m2.width // 2, m2.land_half
    tap_half_w, tap_half_h = tap_m2_land(cfg)
    spacing = m2.space
    # Taps sit on every rail of a stripe's net, the edge rails included.
    rail_zones = [(r * cfg.tracks_per_row - 1, r * cfg.tracks_per_row + 1)
        for r in range(cfg.n_rows + 1)]

    def killer_columns(access):
        # The columns whose tap would take this candidate.
        xi, yi = access.xi, access.yi
        via_x, via_y = access.via
        cols = set()
        if any(yi - mat <= hi and yi + mat >= lo for lo, hi in rail_zones):
            cols.add(xi)
        if access.via != (xi * x_pitch, yi * y_pitch):   # off-track bridge
            # The test of bridge_clear in route_nets.
            x_lo = min(via_x, xi * x_pitch) - half_w - spacing
            x_hi = max(via_x, xi * x_pitch) + half_w + spacing
            near_rail = any(
                abs(via_y - r * cfg.row_height) < land_half + tap_half_h
                    + spacing
                for r in range(cfg.n_rows + 1))
            if near_rail:
                for xc in range(max(x_lo // x_pitch, 0), x_hi // x_pitch + 2):
                    if (x_lo < xc * x_pitch + tap_half_w
                            and x_hi > xc * x_pitch - tap_half_w):
                        cols.add(xc)
        return cols

    avoid = set()
    for net in routed_nets.values():
        for iname, pname in net.terminals:
            rail = pname in cfg.supply_pin_names
            # The same candidates as route_nets.
            if not rail and (iname, pname) in direct_pins:
                cands = landing_access(pins[iname][pname], cfg)
            else:
                cands = access_nodes(pins[iname][pname], cfg, rail)
            fatal = None   # columns that take every candidate so far
            for access in cands:
                cols = killer_columns(access)
                fatal = cols if fatal is None else fatal & cols
                if not fatal:
                    break
            if fatal:
                avoid |= fatal
    return avoid



def extend_min_area(result: dict, cfg: 'GridConfig', xmax: int,
        keepout: frozenset[GridNode] = frozenset()) -> dict:
    """Grow each wire run of the routing in place to the min-area span of its
    layer, into free nodes outside ``keepout``."""
    node_net = {}   # (xi, yi, layer) -> net_name
    for net_name, (edges, _term_m2) in result.items():
        for a, b in edges:
            node_net[a] = net_name; node_net[b] = net_name

    reach = spacing_reach(cfg)

    def free(node, net_name):
        if node in keepout:
            return False
        owner = node_net.get(node)
        if owner is not None and owner != net_name:
            return False
        for adj in spacing_neighbors(node, reach):
            adj_owner = node_net.get(adj)
            if adj_owner is not None and adj_owner != net_name:
                return False
        return True

    for net_name, (edges, term_m2) in result.items():
        nodes = set()
        for a, b in edges:
            nodes.add(a); nodes.add(b)
        vert = {}    # (layer, xi) -> set(yi)   for the vertical layers
        horiz = {}   # (layer, yi) -> set(xi)   for the horizontal layers
        for (xi, yi, layer) in nodes:
            if layer in VERT: vert.setdefault((layer, xi), set()).add(yi)
            elif layer in HORIZ: horiz.setdefault((layer, yi), set()).add(xi)

        def grow(fixed, coords, lo, hi, make_node, mat):
            run = sorted(coords)
            need = mat - (run[-1] - run[0])
            while need > 0:
                lo_ok = run[0] - 1 >= lo and free(make_node(fixed, run[0] - 1), net_name)
                hi_ok = run[-1] + 1 <= hi and free(make_node(fixed, run[-1] + 1), net_name)
                if hi_ok:
                    next_t = run[-1] + 1
                    edges.append((make_node(fixed, run[-1]), make_node(fixed, next_t)))
                    node_net[make_node(fixed, next_t)] = net_name; run.append(next_t)
                elif lo_ok:
                    next_t = run[0] - 1
                    edges.append((make_node(fixed, run[0]), make_node(fixed, next_t)))
                    node_net[make_node(fixed, next_t)] = net_name; run.insert(0, next_t)
                else:
                    break
                need -= 1

        for (layer, xi), y_tracks in vert.items():
            grow(xi, y_tracks, 1, cfg.y_track_max - 1,
                lambda xi, yi, L=layer: (xi, yi, L),
                cfg.metals[layer].min_area_tracks)
        for (layer, yi), x_tracks in horiz.items():
            grow(yi, x_tracks, 0, xmax,
                lambda yi, xi, L=layer: (xi, yi, L),
                cfg.metals[layer].min_area_tracks)
    return result
