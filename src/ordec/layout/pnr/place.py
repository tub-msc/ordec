# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Row placement: order the cells for short wires, then fold the order into
abutted rows, every second one mirrored.
"""

from dataclasses import dataclass
import math
import random

from ordec.core import *


@dataclass(frozen=True)
class RowSlot:
    """A cell's place in the row fold."""
    pos: Vec2I
    orient: D4
    row: int


def order_cells(cells: dict[str, 'LeafCell'], nets: dict[str, 'NetInfo'],
        supply_nets: tuple[str | None, ...] = (), iters: int = 30
        ) -> list[str]:
    """Order the cells by iterated barycenters: each pass moves every cell to
    the mean position of the cells it shares a net with."""
    order = sorted(cells)
    sig_insts = [[t[0] for t in n.terminals] for n in nets.values()
        if n.name not in supply_nets and len(n.terminals) >= 2]
    # A cell's barycenter is its nets' position sums minus its own share, so a
    # pass needs only the per-net sums.
    cell_nets = {name: [] for name in order}
    for ni, insts in enumerate(sig_insts):
        occurrences = {}
        for inst in insts:
            occurrences[inst] = occurrences.get(inst, 0) + 1
        for inst, occ in occurrences.items():
            cell_nets[inst].append((ni, occ))
    net_len = [len(insts) for insts in sig_insts]
    for _ in range(iters):
        pos = {name: i for i, name in enumerate(order)}
        net_sum = [sum(pos[inst] for inst in insts) for insts in sig_insts]
        barycenter = {}
        for name in order:
            total, count = 0.0, 0
            for ni, occ in cell_nets[name]:
                total += net_sum[ni] - occ * pos[name]
                count += net_len[ni] - occ
            barycenter[name] = total / count if count else pos[name]
        order = sorted(order, key=lambda n: (barycenter[n], n))
    return order



def fold_rows(cells: dict[str, 'LeafCell'], order: list[str],
        cfg: 'GridConfig') -> list[list[str]]:
    """Fold the order into ``cfg.n_rows`` rows of minimal maximum width,
    padded with empty rows. Scoring and placement both fold here."""
    max_row_w = partition_width([cells[n].width for n in order], cfg.n_rows)
    rows = [[]]
    row_w = 0
    for name in order:
        w = cells[name].width
        if rows[-1] and row_w + w > max_row_w and len(rows) < cfg.n_rows:
            rows.append([]); row_w = 0
        rows[-1].append(name); row_w += w
    while len(rows) < cfg.n_rows:
        rows.append([])
    return rows



def cell_centers(cells: dict[str, 'LeafCell'], order: list[str],
        cfg: 'GridConfig') -> dict[str, Vec2I]:
    """The cell centers of a folded order, with the mirrored rows reversed as
    in :func:`place_rows`."""
    row_height = cfg.row_height
    center = {}
    for row, row_cells in enumerate(fold_rows(cells, order, cfg)):
        if row % 2 == 1:
            row_cells = row_cells[::-1]
        x = 0
        y = row * row_height + row_height // 2
        for name in row_cells:
            w = cells[name].width
            center[name] = Vec2I(x + w // 2, y)
            x += w
    return center



def order_cells_sa(cells: dict[str, 'LeafCell'], nets: dict[str, 'NetInfo'],
        cfg: 'GridConfig', iters: int = 6000, seed: int = 1,
        resync: int = 500) -> list[str]:
    """Order the cells by simulated annealing, starting from
    :func:`order_cells`.

    The cost is the half-perimeter wirelength, vertical spans counted twice,
    plus the widest folded row times the row count, since the die follows
    that row. Swaps are scored incrementally and refolded exactly every
    ``resync`` accepted moves.
    """
    net_members = [sorted({t[0] for t in n.terminals}) for n in nets.values()
        if n.name not in cfg.supply_net_names and len(n.terminals) >= 2]
    net_members = [members for members in net_members if len(members) >= 2]
    if cfg.n_rows == 1 or not net_members:
        return order_cells(cells, nets, cfg.supply_net_names)
    membership = [frozenset(members) for members in net_members]
    nets_of = {name: [] for name in cells}
    for ni, members in enumerate(net_members):
        for name in members:
            nets_of[name].append(ni)

    def half_perim(box):
        return box.width + 2 * box.height

    width_weight = cfg.n_rows

    def full_state(order):
        center = cell_centers(cells, order, cfg)
        bbox = []
        for members in net_members:
            xs = [center[m].x for m in members]
            ys = [center[m].y for m in members]
            bbox.append(Rect4I(min(xs), min(ys), max(xs), max(ys)))
        row_of = {}
        row_sums = []
        for row, row_cells in enumerate(fold_rows(cells, order, cfg)):
            row_sums.append(sum(cells[n].width for n in row_cells))
            for name in row_cells:
                row_of[name] = row
        cost = sum(half_perim(box) for box in bbox) \
            + width_weight * max(row_sums)
        return center, bbox, row_of, row_sums, cost

    def moved_bbox(ni, box, moved, new_pos):
        # Only a member leaving the box's boundary needs a rescan.
        old = center[moved]
        if (old.x <= box.lx or old.x >= box.ux
                or old.y <= box.ly or old.y >= box.uy):
            xs = [new_pos.x if m == moved else center[m].x
                for m in net_members[ni]]
            ys = [new_pos.y if m == moved else center[m].y
                for m in net_members[ni]]
            return Rect4I(min(xs), min(ys), max(xs), max(ys))
        return Rect4I(min(box.lx, new_pos.x), min(box.ly, new_pos.y),
            max(box.ux, new_pos.x), max(box.uy, new_pos.y))

    rng = random.Random(seed)
    order = order_cells(cells, nets, cfg.supply_net_names)
    center, bbox, row_of, row_sums, cur_cost = full_state(order)
    best_order, best_cost = order[:], cur_cost
    temp = max(cur_cost / max(len(order), 1), 1.0)
    accepted = 0
    for _ in range(iters):
        a, b = rng.randrange(len(order)), rng.randrange(len(order))
        if a == b:
            continue
        cell_a, cell_b = order[a], order[b]
        pos_a, pos_b = center[cell_a], center[cell_b]
        # A net holding both cells keeps its box.
        touched = ([(ni, cell_a, pos_b) for ni in nets_of[cell_a]
                if cell_b not in membership[ni]]
            + [(ni, cell_b, pos_a) for ni in nets_of[cell_b]
                if cell_a not in membership[ni]])
        delta = 0.0
        new_boxes = []
        for ni, moved, new_pos in touched:
            box = moved_bbox(ni, bbox[ni], moved, new_pos)
            new_boxes.append((ni, box))
            delta += half_perim(box) - half_perim(bbox[ni])
        ra, rb = row_of[cell_a], row_of[cell_b]
        if ra != rb:
            wa, wb = cells[cell_a].width, cells[cell_b].width
            old_max = max(row_sums)
            row_sums[ra] += wb - wa
            row_sums[rb] += wa - wb
            delta += width_weight * (max(row_sums) - old_max)
        if delta <= 0 or rng.random() < math.exp(-delta / temp):
            order[a], order[b] = order[b], order[a]
            center[cell_a], center[cell_b] = pos_b, pos_a
            row_of[cell_a], row_of[cell_b] = rb, ra
            for ni, box in new_boxes:
                bbox[ni] = box
            cur_cost += delta
            accepted += 1
            if accepted % resync == 0:
                center, bbox, row_of, row_sums, cur_cost = full_state(order)
                if cur_cost < best_cost:
                    best_cost, best_order = cur_cost, order[:]
        elif ra != rb:
            row_sums[ra] += cells[cell_a].width - cells[cell_b].width
            row_sums[rb] += cells[cell_b].width - cells[cell_a].width
        temp *= 0.9995
    _, _, _, _, final_cost = full_state(order)
    if final_cost < best_cost:
        best_cost, best_order = final_cost, order[:]
    return best_order



def partition_width(widths: list[int], nrows: int) -> int:
    """The smallest maximum row width when the sequence of widths is split
    into at most ``nrows`` contiguous rows, by binary search."""
    if not widths:
        return 0
    lo, hi = max(widths), sum(widths)
    while lo < hi:
        mid = (lo + hi) // 2
        count, total = 1, 0
        for w in widths:
            if total + w > mid:
                count += 1; total = 0
            total += w
        if count <= nrows:
            hi = mid
        else:
            lo = mid + 1
    return lo



def transform_pins(local_pins: dict[str, list[Rect4I]], pos: Vec2I,
        orient: D4) -> dict[str, list[Rect4I]]:
    """Move pin rects from cell to die coordinates, as a LayoutInstance at
    ``pos`` with ``orient`` (R0 or MX) does."""
    x, y = pos.x, pos.y
    if orient == D4.MX:
        return {pin: [Rect4I(r.lx + x, y - r.uy, r.ux + x, y - r.ly)
            for r in rects] for pin, rects in local_pins.items()}
    return {pin: [Rect4I(r.lx + x, r.ly + y, r.ux + x, r.uy + y)
        for r in rects] for pin, rects in local_pins.items()}


def place_rows(cells: dict[str, 'LeafCell'], order: list[str],
        cfg: 'GridConfig') -> tuple[dict[str, RowSlot], int]:
    """Fold the order into rows, every second one mirrored and reversed so
    that neighbouring rows share a rail. Returns the slots and the widest
    row."""
    row_height = cfg.row_height

    rows = fold_rows(cells, order, cfg)

    slots = {}
    max_w = 0
    for row, row_cells in enumerate(rows):
        mirror = (row % 2 == 1)
        if mirror:
            row_cells = row_cells[::-1]
        row_y = (row + 1) * row_height if mirror else row * row_height
        orient = D4.MX if mirror else D4.R0
        x = 0
        for name in row_cells:
            slots[name] = RowSlot(Vec2I(x, row_y), orient, row)
            x += cells[name].width
        max_w = max(max_w, x)
    return slots, max_w
