# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Place-and-route engine tests that need no KLayout run.

The placement and routing phases work on grid coordinates and pin rectangles
alone, so most of this file builds a synthetic GridConfig and a handful of
LeafCells and asserts on what the phases decide. The remaining tests run the
flow of tests/lib/pnr_cells.ord and check the layout it writes. Sign-off DRC
and LVS live in tests/test_ihp130_pnr.py.
"""

from dataclasses import replace

import pytest
import ordec.importer

from ordec.core import (East, FlippedNorth, GdsLayer, Layer, LayerStack,
    Layout, LayoutInstance, LayoutPin, LayoutRect, North, PolyVec2I, R,
    Rect4I, RoutingSpec, RoutingSpecLayer, South, West)
from ordec.layout import compare
from ordec.layout.pnr import PinAccessError, place_rows, route
from ordec.layout.pnr import place, router
from ordec.layout.pnr.flow import (GridConfig, GridCut, GridMetal, LeafCell,
    NetInfo, flatten_schematic, is_extlibrary_leaf, placed, read_block,
    routed_nets, stack_from_spec)
from ordec.layout.pnr.router import HORIZ, M2, M3, VERT
from ordec.lib.ihp130 import SG13G2

# A grid with the sg13g2 dimensions but no PDK behind it, so the placement and
# routing tests below run without the LEF, the GDS or KLayout.
METAL = GridMetal(width=210, space=210, ext=150, land_half=345,
    min_area_tracks=2)
CUT = GridCut(half=95, space=190, encl=10, encl_endcap=50)
GRID = GridConfig(
    x_pitch=480, y_pitch=420, row_height=3780, tracks_per_row=9,
    manufacturing_grid=5, vdd_pin='VDD', vss_pin='VSS', vdd_net='vdd',
    vss_net='vss', port_pad_inner=600,
    metals=(replace(METAL, pad_above=(105, 145)),) + (METAL,) * 4,
    cuts=(None,) + (CUT,) * 4)

CELL_W = 1920   # four x-tracks wide


@pytest.fixture
def fx():
    """The cells of tests/lib/pnr_cells.ord, which reads the sg13g2 standard
    cells on import."""
    from .lib import pnr_cells
    return pnr_cells


def pnr(cell, layout=None, port_edges=None):
    """Run the flow of tests/lib/pnr_cells.ord over ``cell``, the way its
    layout viewgen does, and return the frozen layout."""
    from .lib import pnr_cells
    if layout is None:
        layout = Layout(cell=cell, symbol=cell.symbol)
    pnr_cells.pnr(cell.schematic, layout, port_edges)
    return layout.freeze()


def die_of(layout):
    return next(r.rect for r in layout.all(LayoutRect)
        if r.layer == layout.ref_layers.prBoundary)


def pad_side(rect, die):
    """The die side a port pad is flush with."""
    return next(side for side, flush in ((North, rect.uy == die.uy),
        (South, rect.ly == die.ly), (West, rect.lx == die.lx),
        (East, rect.ux == die.ux)) if flush)


def leaf(pin_x=(280, 680), pin_y=(1050, 1650)):
    """A synthetic leaf cell with one input, one output and the two rails.

    The default pin rects enclose a track intersection with room for the via
    and its endcap, so they are reachable on the grid.
    """
    x0, x1 = pin_x
    y0, y1 = pin_y
    return LeafCell(cell=None, width=CELL_W, pins={
        'A':   [Rect4I(x0, y0, x1, y1)],
        'Y':   [Rect4I(CELL_W - x1, y0, CELL_W - x0, y1)],
        'VDD': [Rect4I(0, 3600, CELL_W, 3780)],
        'VSS': [Rect4I(0, 0, CELL_W, 180)]})


def chain(count, **kwargs):
    """``(cells, nets)`` for ``count`` leaves wired output to input."""
    cells = {f'i{k}': leaf(**kwargs) for k in range(count)}
    nets = {f'n{k}': NetInfo(f'n{k}', [(f'i{k}', 'Y'), (f'i{k + 1}', 'A')])
        for k in range(count - 1)}
    return cells, nets


def place_chain(count, n_rows=2, **kwargs):
    """``(cfg, slots, pins, nets, packed_width)`` for a placed chain."""
    cfg = replace(GRID, n_rows=n_rows)
    cells, nets = chain(count, **kwargs)
    order = place.order_cells_sa(cells, nets, cfg)
    slots, packed_w = place.place_rows(cells, order, cfg)
    pins = {name: place.transform_pins(cells[name].pins, slot.pos, slot.orient)
        for name, slot in slots.items()}
    return cfg, slots, pins, nets, packed_w


def route_chain(count, n_rows=2, **kwargs):
    """``(cfg, pins, nets, RoutingResult)`` for a placed and routed chain."""
    cfg, _slots, pins, nets, packed_w = place_chain(count, n_rows, **kwargs)
    result = router.route_nets(nets, pins, cfg, xmax=packed_w // cfg.x_pitch)
    return cfg, pins, nets, result


# --- placement -------------------------------------------------------------

def test_partition_width():
    # Three equal cells over two rows split 2 + 1, not 3 + 0.
    assert place.partition_width([100, 100, 100], 2) == 200
    assert place.partition_width([100, 100, 100], 1) == 300
    # A cell wider than the balanced average still sets the floor.
    assert place.partition_width([500, 100, 100], 2) == 500
    assert place.partition_width([], 2) == 0


def test_place_rows_boustrophedon():
    cfg, slots, _pins, _nets, packed_w = place_chain(4)

    rows = {}
    for slot in slots.values():
        rows.setdefault(slot.row, []).append(slot)
    assert set(rows) == {0, 1}
    # Odd rows are mirrored, which is what lets adjacent rows share a rail.
    assert {str(s.orient) for s in rows[0]} == {'D4.R0'}
    assert {str(s.orient) for s in rows[1]} == {'D4.MX'}
    # A mirrored row is placed from its top edge, so both rows span rows 0..2.
    assert {s.pos.y for s in rows[0]} == {0}
    assert {s.pos.y for s in rows[1]} == {2 * cfg.row_height}
    assert packed_w == 2 * CELL_W


def test_transform_pins_follows_the_fold():
    """A mirrored row's pin rects follow the cell into die coordinates."""
    cfg, slots, pins, _nets, _packed_w = place_chain(4)
    for name, slot in slots.items():
        for rects in pins[name].values():
            for r in rects:
                assert 0 <= r.ly and r.uy <= 2 * cfg.row_height
                assert slot.pos.x <= r.lx and r.ux <= slot.pos.x + CELL_W


# --- routing ---------------------------------------------------------------

def test_route_nets_connects_every_net():
    _cfg, _pins, nets, result = route_chain(4)
    assert set(result.nets) == set(nets)
    for name, net in nets.items():
        edges, term_m2 = result.nets[name]
        assert edges, f"net {name} routed to nothing"
        # Every access node is on the wire graph, and there is at most one
        # per terminal (two terminals may share a node when they agree on the
        # via geometry).
        nodes = {n for edge in edges for n in edge}
        assert 1 <= len(set(term_m2)) <= len(net.terminals)
        assert set(term_m2) <= nodes


def test_route_nets_stays_on_legal_tracks():
    cfg, _pins, _nets, result = route_chain(4)
    for edges, _term_m2 in result.nets.values():
        for a, b in edges:
            assert 0 <= a[1] <= cfg.y_track_max
            assert 0 <= b[1] <= cfg.y_track_max
            if a[2] != b[2]:
                # A layer change is a via, which may never sit on a rail track.
                assert a[:2] == b[:2]
                assert cfg.is_signal_track(a[1])
            elif a[2] in VERT:
                assert a[0] == b[0]     # vertical layers step in y
            else:
                assert a[1] == b[1]     # horizontal layers step in x


def test_pin_access_error_on_unreachable_pin():
    """A pin too narrow for a via and its enclosure is permanently unroutable,
    which the engine reports rather than working around."""
    with pytest.raises(PinAccessError, match="no routable access point"):
        route_chain(4, pin_x=(400, 600))


def test_spacing_neighbors_only_flags_facing_ends():
    reach = router.spacing_reach(GRID)
    # A uniform stack conflicts one step away on every layer.
    assert all(r == 1 for r in reach.values())
    # A horizontal layer conflicts one x step away, not on the parallel track.
    assert set(router.spacing_neighbors((5, 3, M3), reach)) \
        == {(4, 3, M3), (6, 3, M3)}
    # A vertical layer conflicts along y instead.
    assert set(router.spacing_neighbors((5, 3, M2), reach)) \
        == {(5, 2, M2), (5, 4, M2)}


def test_mst_edges_spans_all_terminals():
    points = [(0, 0), (10, 0), (10, 10), (0, 10)]
    edges = router.mst_edges(points)
    assert len(edges) == len(points) - 1
    reached = {0}
    for i, j in edges:
        assert (i in reached) != (j in reached)   # a tree, never a cycle
        reached |= {i, j}
    assert reached == set(range(len(points)))


def test_track_multiples_respected():
    """On a stack with coarser upper layers, every wire node and layer change
    sits on its layer's own tracks."""
    cfg, _slots, pins, nets, packed_w = place_chain(6)
    cfg = replace(cfg, metals=tuple(replace(metal, track_mult=mult)
        for metal, mult in zip(cfg.metals, (1, 1, 2, 2, 4))))
    result = router.route_nets(nets, pins, cfg, packed_w // cfg.x_pitch)
    seen = set()
    for edges, _term_m2 in result.nets.values():
        for edge in edges:
            for xi, yi, layer in edge:
                seen.add(layer)
                mult = cfg.metals[layer].track_mult
                assert (xi if layer in VERT else yi) % mult == 0
    assert M3 in seen, "the chain should still use the coarser M3 tracks"


def test_route_nets_avoids_fixed_metal():
    """Fixed metal takes its nodes from the router, here one the routing
    used before."""
    cfg, _slots, pins, nets, packed_w = place_chain(6)
    xmax = packed_w // cfg.x_pitch

    def routed(result):
        return {n for edges, _term_m2 in result.nets.values()
            for edge in edges for n in edge}

    node = next(n for n in sorted(routed(router.route_nets(nets, pins, cfg,
        xmax))) if n[2] in HORIZ)
    x, y = node[0] * cfg.x_pitch, node[1] * cfg.y_pitch
    blocked = router.shape_blockage(
        {node[2]: [Rect4I(x - 10, y - 10, x + 10, y + 10)]}, cfg, xmax)
    assert node in blocked
    result = router.route_nets(nets, pins, cfg, xmax, blocked=blocked)
    assert routed(result).isdisjoint(blocked)


# --- the whole flow --------------------------------------------------------

@pytest.mark.ihp130
def test_deterministic(fx):
    """Two runs of the same cell emit identical geometry.

    The engine uses sets, dicts and an RNG throughout, so this guards against
    an ordering change quietly making the output unstable.
    """
    assert compare(pnr(fx.InvChain(n=8)), pnr(fx.InvChain(n=8))) is None


@pytest.mark.ihp130
@pytest.mark.parametrize("name,n", [
    ("RippleAdder", 2),     # off-track pin access
    ("Crossbar", 4),        # max-fan-out nets
    ("TiedReset", 4),       # signal pins tied to a rail
    ("PairChain", 3),       # flattened composite sub-cells
], ids=["ripple_adder", "crossbar", "tied_reset", "pair_chain"])
def test_every_terminal_lands_on_its_pin(fx, name, n):
    """Every Via1 lands on a pin of a placed cell, on or off track, and every
    routed signal pin carries one, the bus pins and supply-tied pins too."""
    cell = getattr(fx, name)(n=n)
    layout = pnr(cell)
    blk = read_block(cell.schematic, layout, SG13G2().default_routing_spec,
        is_extlibrary_leaf)
    _leaves, pins, _rows = placed(layout, blk)
    centers = [((r.rect.lx + r.rect.ux) // 2, (r.rect.ly + r.rect.uy) // 2)
        for r in layout.all(LayoutRect) if r.layer == blk.stack.cuts[M2]]

    def on(rects):
        return [(x, y) for x, y in centers
            if any(r.lx <= x <= r.ux and r.ly <= y <= r.uy for r in rects)]

    assert len(on([r for inst_pins in pins.values()
        for rects in inst_pins.values() for r in rects])) == len(centers)
    for net in routed_nets(blk.nets, blk.cfg).values():
        for iname, pname in net.terminals:
            if pname not in blk.cfg.supply_pin_names:
                assert on(pins[iname][pname]), f"{iname}.{pname} has no Via1"


@pytest.mark.ihp130
def test_every_port_gets_a_pin(fx):
    layout = pnr(fx.InvChain(n=4))
    symbol = fx.InvChain(n=4).symbol
    pinned = {p.pin.nid for p in layout.all(LayoutPin)}
    assert {symbol.a.nid, symbol.y.nid, symbol.vdd.nid, symbol.vss.nid} \
        <= pinned


@pytest.mark.ihp130
def test_floorplan_grows_rows(fx):
    """A cell too wide for one row lands on several and still routes."""
    small, large = pnr(fx.InvChain(n=4)), pnr(fx.InvChain(n=32))
    assert die_of(small).uy == 3780
    assert die_of(large).uy > 3780
    assert die_of(large).ux >= die_of(small).ux
    # The multi-row die carries both stripe layers.
    assert {p.ref.layer.full_path_str() for p in large.all(LayoutPin)
        if p.pin.full_path_str() == "vdd"} == {"TopMetal1", "TopMetal2"}


@pytest.mark.ihp130
def test_flatten_expands_composites(fx):
    """A composite sub-cell is replaced by its own leaves, with its internal
    nets uniquified by the instance prefix and its ports rewired."""
    leaves, nets = flatten_schematic(fx.PairChain(n=3).schematic,
        is_extlibrary_leaf)

    # Three InvPairs of two inverters each, none of them composite any more.
    assert sorted(leaves) == [f"pr[{i}]/i{k}" for i in range(3) for k in (0, 1)]
    # Each pair's internal net survives as its own, prefixed net.
    assert {"pr[0]/mid", "pr[1]/mid", "pr[2]/mid"} <= set(nets)
    assert nets["pr[1]/mid"] == [("pr[1]/i0", "Y"), ("pr[1]/i1", "A")]
    # The sub-cell ports are gone, rewired onto the parent's nets.
    assert nets["nd[0]"] == [("pr[0]/i1", "Y"), ("pr[1]/i0", "A")]
    assert nets["a"] == [("pr[0]/i0", "A")]
    assert len(nets["vdd"]) == len(leaves)


@pytest.mark.ihp130
def test_hierarchical_cell_routes(fx):
    layout = pnr(fx.PairChain(n=3))
    assert sum(1 for i in layout.all(LayoutInstance)
        if i.full_path_str().startswith("pr[")) == 6


@pytest.mark.ihp130
def test_ports_escape_to_the_nearest_edge(fx):
    """Every port leaves by one of the four die edges, and a block with
    ports on all sides spreads them rather than piling onto one edge."""
    layout = pnr(fx.DffArray(n=8))
    die = die_of(layout)
    sides = {p.pin.full_path_str(): pad_side(p.ref.rect, die)
        for p in layout.all(LayoutPin)
        if p.pin.full_path_str() not in ("vdd", "vss")}
    assert set(sides) == {"clk", "rst"} \
        | {f"{p}[{i}]" for p in ("d", "q") for i in range(8)}
    assert len(set(sides.values())) >= 2


@pytest.mark.ihp130
def test_port_edges_place_the_pads(fx):
    """A parent that knows its floorplan can override the choice, on any of
    the four sides. The supplies, which leave on their stripes, are accepted
    too, since the natural thing to pass is every pin of the symbol."""
    cell = fx.DffArray(n=4)
    sym = cell.symbol
    sides = {sym.clk: North, sym.rst: South, sym.vdd: North, sym.vss: South}
    sides |= {sym.d[i]: West for i in range(4)}
    sides |= {sym.q[i]: East for i in range(4)}
    layout = pnr(cell, port_edges=sides)
    die = die_of(layout)
    for p in layout.all(LayoutPin):
        if p.pin not in (sym.vdd, sym.vss):
            assert pad_side(p.ref.rect, die) == sides[p.pin], p.pin


@pytest.mark.ihp130
def test_port_edges_rejected(fx):
    """A pin of another block or a flipped side would otherwise fall back to
    the nearest edge in silence."""
    cell = fx.DffArray(n=4)
    with pytest.raises(ValueError, match="no ports"):
        pnr(cell, port_edges={fx.InvChain(n=2).symbol.a: North})
    with pytest.raises(ValueError, match="North, South, East or West"):
        pnr(cell, port_edges={cell.symbol.clk: FlippedNorth})


def test_escape_row_is_just_inside_the_rail():
    cfg = replace(GRID, n_rows=3)
    assert router.escape_row(cfg, North) == cfg.y_track_max - 1
    assert router.escape_row(cfg, South) == 1
    assert cfg.is_signal_track(router.escape_row(cfg, North))
    assert cfg.is_signal_track(router.escape_row(cfg, South))
    with pytest.raises(ValueError, match="must be North or South"):
        router.escape_row(cfg, West)


# --- what the engine refuses ----------------------------------------------

@pytest.mark.ihp130
def test_hand_geometry_is_fixed_metal(fx):
    """A rect drawn in the viewgen is fixed metal, which the routing keeps
    its layer's spacing from (M3.b)."""
    layout = fx.HandGeometry().layout
    metal3 = layout.ref_layers.Metal3
    stray = Rect4I(0, 2000, 3000, 2200)
    # Metal3 runs are horizontal paths of a 200 nm wire.
    ys = [v.pos.y for v in layout.all(PolyVec2I) if v.ref.layer == metal3]
    assert ys and not any(stray.ly - 310 < y < stray.uy + 310 for y in ys)
    for r in layout.all(LayoutRect):
        if r.layer == metal3 and r.rect != stray:
            assert max(r.rect.lx - stray.ux, stray.lx - r.rect.ux,
                r.rect.ly - stray.uy, stray.ly - r.rect.uy) >= 210


@pytest.mark.ihp130
def test_steps_run_once(fx):
    """A second placement or routing would merge over the first one, so the
    steps refuse it."""
    cell = fx.InvChain(n=2)
    layout = pnr(cell).mutable_copy()
    spec = SG13G2().default_routing_spec
    with pytest.raises(ValueError, match="already holds placed instances"):
        place_rows(cell.schematic, layout, spec)
    with pytest.raises(ValueError, match="takes only rects"):
        route(cell.schematic, layout, spec)


@pytest.mark.ihp130
def test_device_level_instance_rejected(fx):
    """A bare transistor is neither a routing leaf nor a composite, and the
    error names the instance rather than failing on a missing attribute."""
    with pytest.raises(ValueError, match=r"instance 'm0' is a Nmos"):
        fx.DeviceLeaf().layout


def test_short_routing_spec_rejected():
    """A spec without the engine's full five-metal window cannot bind."""
    layers = LayerStack()
    layers.unit = R("1n")
    layers.M1 = Layer(gdslayer_shapes=GdsLayer(layer=1, data_type=0))
    layers.V1 = Layer(gdslayer_shapes=GdsLayer(layer=2, data_type=0))
    layers.M2 = Layer(gdslayer_shapes=GdsLayer(layer=3, data_type=0))
    frozen = layers.freeze()
    spec = RoutingSpec(ref_layers=frozen)
    spec % RoutingSpecLayer(layer=frozen.M1, route_id=0, route_wire_width=200)
    spec % RoutingSpecLayer(layer=frozen.V1, route_id=1)
    spec % RoutingSpecLayer(layer=frozen.M2, route_id=2, route_wire_width=200)
    with pytest.raises(ValueError, match="needs nine"):
        stack_from_spec(spec, frozen.M1)


@pytest.mark.ihp130
def test_foreign_layer_set_rejected(fx):
    """A layout already bound to another PDK's layers would take this
    engine's geometry on the wrong ones."""
    other = LayerStack()
    other.unit = R("1n")
    other.SomeMetal = Layer(gdslayer_shapes=GdsLayer(layer=1, data_type=0))
    foreign = Layout(ref_layers=other.freeze())
    with pytest.raises(ValueError, match="different layer set"):
        pnr(fx.InvChain(n=2), layout=foreign)


@pytest.mark.ihp130
def test_layout_holds_the_placement(fx):
    """The placement lives on the layout's LayoutInstances, one per leaf,
    with the filler cells closing the rows to the die boundary."""
    layout = pnr(fx.InvChain(n=4))
    insts = {i.full_path_str() for i in layout.all(LayoutInstance)}
    assert sum(1 for n in insts if n.startswith("inv[")) == 4
    assert any(n.startswith("fill") for n in insts)
    assert die_of(layout).ux % 480 == 0
    # This die is too narrow for a stripe pair, so the single-row block keeps
    # its self-tied rails, which carry the supply pins.
    assert {p.ref.layer.full_path_str() for p in layout.all(LayoutPin)
        if p.pin.full_path_str() in ("vdd", "vss")} == {"Metal1"}
