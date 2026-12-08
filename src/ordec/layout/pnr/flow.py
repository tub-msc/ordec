# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
The place-and-route steps a layout viewgen calls: :func:`place_rows`,
:func:`stripes`, :func:`fill_rows`, :func:`route` and :func:`ring`. Each
reads the Schematic and the Layout and writes its result into the Layout,
which holds all state between them.

Every ORDB access of the engine is here. :mod:`.place` and :mod:`.router`
work on plain values.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from math import gcd

from public import public

from ordec.core import *
from ordec.extlibrary import ExtLibraryCell

from . import place, router
from .router import HORIZ, M1, M2, M3, M4, M5, VERT, GridNode


@dataclass(frozen=True)
class GridMetal:
    """A metal of the routing window as the engine draws it, in nm."""
    width: int
    space: int
    ext: int                 #: Wire overhang past its end
    land_half: int           #: Half length of a min-area landing
    min_area_tracks: int     #: Fewest grid steps of a wire run
    track_mult: int = 1      #: Track pitch in base pitches
    track_off: int = 0       #: Track offset in base pitches
    #: (cross, along) half sizes of the pads of the vias below and above,
    #: None where there is no via or the wires enclose it
    pad_below: tuple[int, int] | None = None
    pad_above: tuple[int, int] | None = None


@dataclass(frozen=True)
class GridCut:
    """A via cut of the routing window, in nm."""
    half: int                #: Half cut size
    space: int
    encl: int                #: Enclosure by the metal below, all sides
    encl_endcap: int         #: Enclosure on two opposite sides


@dataclass(frozen=True)
class GridConfig:
    """The routing grid and the emitted geometry, in nm."""
    x_pitch: int             #: Base pitch of the vertical tracks
    y_pitch: int             #: Base pitch of the horizontal tracks
    row_height: int
    tracks_per_row: int
    manufacturing_grid: int
    vdd_pin: str
    vss_pin: str
    metals: tuple[GridMetal, ...]     #: The routing window's metals, by level
    cuts: tuple[GridCut | None, ...]  #: The cut below each of metals
    port_pad_inner: int      #: Depth of a port pad into the block
    vdd_net: str | None = None
    vss_net: str | None = None
    #: Half sizes (x, y) of the Metal1 landing over a sub-via
    sub_land: tuple[int, int] | None = None
    n_rows: int = 1
    via_cost: float = 4.0    #: A* cost of a layer change, in tracks
    min_area_pass: bool = True
    use_upper: bool = True   #: Route on Metal4 and Metal5
    use_m5: bool = True
    use_m1: bool = False     #: Route horizontally on Metal1 too

    @property
    def y_track_max(self) -> int:
        return self.n_rows * self.tracks_per_row

    @property
    def supply_pin_names(self) -> tuple[str, str]:
        return (self.vdd_pin, self.vss_pin)

    @property
    def supply_net_names(self) -> tuple[str | None, str | None]:
        return (self.vdd_net, self.vss_net)

    def is_signal_track(self, yi: int) -> bool:
        # Tracks on a row boundary sit on a rail.
        return 0 < yi < self.y_track_max and yi % self.tracks_per_row != 0

    @classmethod
    def from_spec(cls, spec: RoutingSpec, stack: 'StackLayers',
            row_height: int, vdd_pin: str, vss_pin: str,
            top_layer: Layer | None = None) -> 'GridConfig':
        """Derive the grid from the tracks and DRC rules of ``spec``. Where
        a rule leaves a shape open, it is the smallest that meets the rule.

        ``top_layer`` is the topmost metal to route on, the third to fifth
        of the window.
        """
        window = stack.metals[:M5 + 1]
        m = [spec_rule(spec, metal) for metal in window]
        for metal, r in zip(window, m):
            if r.route_pitch is None or r.route_offset is None:
                raise ValueError(f"the routing spec gives no route_pitch and "
                    f"route_offset for {metal.full_path_str()}")
        x_pitch = gcd(*(v for lvl in VERT
            for v in (m[lvl].route_pitch, m[lvl].route_offset)))
        y_pitch = gcd(*(v for lvl in HORIZ
            for v in (m[lvl].route_pitch, m[lvl].route_offset)))
        if row_height % y_pitch:
            raise ValueError(f"the row height {row_height} is no multiple "
                f"of the horizontal track grid {y_pitch}")
        mg = stack.layer_set.manufacturing_grid
        if mg is None:
            raise ValueError("the layer stack gives no manufacturing_grid")

        def up(n):   # rounded up to the manufacturing grid
            return -(-n // mg) * mg

        def pad(r, enc, endcap):   # a via's (cross, along) pad half sizes
            return (r.route_via_width // 2 + enc,
                r.route_via_width // 2 + endcap)

        v = [None if cut is None else spec_rule(spec, cut)
            for cut in stack.cuts[:M5 + 1]]
        # Pads only where a wire is narrower than its via plus enclosure.
        enclosed = all(
            m[lvl].route_wire_width >= r.route_via_width + 2 * r.route_enc_top
            and (lvl == M2 or m[lvl - 1].route_wire_width
                >= r.route_via_width + 2 * r.route_enc_bottom)
            for lvl, r in enumerate(v[M2:], M2))
        metals = []
        for lvl, r in enumerate(m):
            below, above = v[lvl], (v[lvl + 1] if lvl < M5 else None)
            base, step = (x_pitch, y_pitch) if lvl in VERT \
                else (y_pitch, x_pitch)
            length = -(-r.route_min_area // r.route_wire_width)
            # Metal1 carries no wires, so its pads are the via landings.
            padded = lvl == M1 or not enclosed
            metals.append(GridMetal(
                width=r.route_wire_width,
                space=r.route_wire_space,
                ext=r.route_wire_ext,
                land_half=up(-(-r.route_min_area // (2 * r.route_wire_width))),
                min_area_tracks=max(1,
                    -(-(length - 2 * r.route_wire_ext) // step)),
                track_mult=r.route_pitch // base,
                track_off=r.route_offset // base,
                pad_below=pad(below, below.route_enc_top,
                    below.route_endcap_top) if padded and below else None,
                pad_above=pad(above, above.route_enc_bottom,
                    above.route_endcap_bottom) if padded and above else None))
        cuts = tuple(None if r is None else GridCut(
            half=r.route_via_width // 2,
            space=r.route_via_space,
            encl=r.route_enc_bottom,
            encl_endcap=r.route_endcap_bottom) for r in v)
        sub_land = None
        if cuts[M1] is not None:
            # The Metal1 landing holds the pads of the sub-via below and Via1
            # above, thin in y and grown along x to the minimum area.
            sub_pad, via1_pad = metals[M1].pad_below, metals[M1].pad_above
            half_h = max(sub_pad[0], via1_pad[0])
            need_w = -(-m[M1].route_min_area // (2 * half_h))
            sub_land = (up(max(-(-need_w // 2), sub_pad[1], via1_pad[1])),
                half_h)
            # Metal1 then carries no signal pins and routes too, on tracks
            # far enough apart for the Via1 pads of neighbours.
            m1 = metals[M1]
            mult = m1.track_mult
            while mult * y_pitch < 2 * m1.pad_above[0] + m1.space:
                mult += m1.track_mult
            metals[M1] = replace(m1, track_mult=mult)
        top = M5
        if top_layer is not None:
            if top_layer not in window[M3:]:
                raise ValueError("top_layer must be the third, fourth or "
                    "fifth metal of the routing window")
            top = window.index(top_layer)

        return cls(
            x_pitch=x_pitch,
            y_pitch=y_pitch,
            row_height=row_height,
            tracks_per_row=row_height // y_pitch,
            manufacturing_grid=mg,
            vdd_pin=vdd_pin,
            vss_pin=vss_pin,
            metals=tuple(metals),
            cuts=cuts,
            # Port pads meet the minimum area of Metal3 and Metal4 alone.
            port_pad_inner=up(max(-(-m[lvl].route_min_area
                // m[lvl].route_wire_width) for lvl in (M3, M4))),
            sub_land=sub_land,
            use_upper=top >= M4,
            use_m5=top >= M5,
            use_m1=cuts[M1] is not None)


@dataclass(frozen=True)
class StackLayers:
    """The layers of the engine's routing window and the metals above it."""
    layer_set: LayerStack
    metals: tuple[Layer, ...]        #: From the pin-access metal up, by level
    cuts: tuple[Layer | None, ...]   #: The cut below each of metals
    access: Layer | None             #: Signal-pin metal below metals[M1]


def stack_from_spec(routing_spec: RoutingSpec, pin_layer: Layer,
        access_layer: Layer | None = None) -> StackLayers:
    """The routing window from ``pin_layer`` up, in the ``route_id`` order of
    the RoutingSpec, which alternates metals and vias."""
    rsls = sorted(routing_spec.all(RoutingSpecLayer), key=lambda l: l.route_id)
    layers = [rsl.layer for rsl in rsls]
    if pin_layer not in layers:
        raise ValueError(f"the pin-access metal {pin_layer.full_path_str()} "
            "is not in the routing spec")
    base = layers.index(pin_layer)
    if len(rsls) - base < 9:
        raise ValueError(
            f"the routing spec holds {len(rsls) - base} layers from the "
            "pin-access metal up, but the engine routes a five-metal window "
            "and needs nine: the pin-access metal, four routing metals and "
            "the four vias between them")
    for i, rsl in enumerate(rsls[base:]):
        if (rsl.route_wire_width is not None) != (i % 2 == 0):
            raise ValueError(
                f"routing spec layer with route_id {rsl.route_id} breaks the "
                "metal/via alternation the engine requires (metals carry a "
                "route_wire_width, vias do not)")
    sub_via = None
    if access_layer is not None:
        if base < 2 or layers[base - 2] != access_layer:
            raise ValueError("the access layer must be the metal below the "
                "pin-access metal in the routing spec")
        sub_via = layers[base - 1]
    w = layers[base:]
    return StackLayers(layer_set=routing_spec.ref_layers,
        metals=tuple(w[0::2]), cuts=(sub_via,) + tuple(w[1::2]),
        access=access_layer)


def spec_rule(spec: RoutingSpec, layer: Layer) -> RoutingSpecLayer:
    return spec.one(RoutingSpecLayer.layer_index.query(layer))


@dataclass(frozen=True)
class ViaCut:
    """The cut array geometry of a via in the RoutingSpec, in nm."""
    cut: int
    cut_pitch: int
    encl_above: int
    encl_below: int

    @classmethod
    def from_spec(cls, spec: RoutingSpec, layer: Layer) -> 'ViaCut':
        r = spec_rule(spec, layer)
        return cls(cut=r.route_via_width,
            cut_pitch=r.route_via_width + r.route_via_space,
            encl_above=max(r.route_enc_top, r.route_endcap_top),
            encl_below=max(r.route_enc_bottom, r.route_endcap_bottom))


def supply_pins(cells: list[Cell], spec: RoutingSpec
        ) -> tuple[str, str, tuple[str, ...], Layer, Layer | None]:
    """The supply conventions of the leaf cells: ``(vdd_pin, vss_pin,
    well_pins, pin_layer, access_layer)``.

    A supply pin (:class:`PinSupply`) on a metal is a rail, and that metal is
    the pin-access metal. One without metal is a well pin. Signal pins on the
    metal below make it the access layer.
    """
    order = [rsl.layer for rsl in sorted(spec.all(RoutingSpecLayer),
        key=lambda l: l.route_id) if rsl.route_wire_width is not None]
    metals = {layer.nid: layer for layer in order}
    rails = {PinSupply.Power: set(), PinSupply.Ground: set()}
    wells = set()
    signal = set()   # nids of the metals with signal pins
    for cell in cells:
        layers_of = {}   # pin nid -> nids of its layers
        for lp in cell.abstract.all(LayoutPin):
            layers_of.setdefault(lp.pin.nid, set()).add(lp.ref.layer.nid)
        for pin in cell.symbol.all(Pin):
            on_metal = layers_of.get(pin.nid, set()) & metals.keys()
            if pin.supply is None:
                signal |= on_metal
            elif on_metal:
                rails[pin.supply] |= {(pin.full_path_str(), nid)
                    for nid in on_metal}
            else:
                wells.add(pin.full_path_str())
    for supply, found in rails.items():
        if not found:
            raise ValueError(f"the leaf cells mark no {supply.value} pin. "
                "read_lef takes the supply pins from the LEF USE, so read the "
                "LEF before any other source of the symbols")
        if len(found) > 1:
            names = sorted({name for name, _nid in found})
            raise ValueError(f"the leaf cells carry the {supply.value} pins "
                f"{names} on {len({nid for _name, nid in found})} metal(s), "
                f"but the engine supports one {supply.value} pin name on one "
                "metal")
    ((vdd_pin, vdd_metal),) = rails[PinSupply.Power]
    ((vss_pin, vss_metal),) = rails[PinSupply.Ground]
    if vdd_metal != vss_metal:
        raise ValueError(f"the power pin {vdd_pin} and the ground pin "
            f"{vss_pin} sit on different metals")
    i = order.index(metals[vdd_metal])
    below = {order[i - 1].nid} if i else set()
    access = signal - {vdd_metal}
    if access - below:
        raise ValueError(f"signal pins sit on "
            f"{sorted(metals[nid].full_path_str() for nid in access - below)}"
            ", but only the pin-access metal and the metal below it can "
            "carry them")
    return (vdd_pin, vss_pin, tuple(sorted(wells)), metals[vdd_metal],
        order[i - 1] if access else None)


def cell_boundary(cell: Cell) -> Rect4I:
    abstract = cell.abstract
    for r in abstract.all(LayoutRect):
        if r.layer == abstract.ref_layers.prBoundary:
            return r.rect
    raise ValueError(f"{cell.name}: the abstract has no boundary")


def leaf_cell(cell: Cell, stack: StackLayers, rails: tuple[str, str]
        ) -> tuple['LeafCell', frozenset[str], int]:
    """A leaf cell's pins, obstructions and size from its abstract, the pins
    it routed up to the pin-access metal, and its height.

    Supply pins (``rails``) are reached on the pin-access metal, signal pins
    on the access layer if they have shapes there.
    """
    owned = {layer.nid for layer in stack.metals[1:] + stack.cuts[1:]}
    abstract = cell.abstract
    by_pin = {}       # pin name -> {layer nid: [Rect4I]}
    pin_shapes = set()
    for lp in abstract.all(LayoutPin):
        pin_shapes.add(lp.ref.nid)
        by_pin.setdefault(lp.pin.full_path_str(), {}).setdefault(
            lp.ref.layer.nid, []).append(lp.ref.rect)
    off, obs = set(), []
    for r in abstract.all(LayoutRect):
        if r.layer.nid in owned:
            off.add(r.layer.full_path_str())
        elif r.nid in pin_shapes:
            continue
        elif r.layer == stack.metals[M1]:
            obs.append(r.rect)
    if off:
        raise ValueError(f"{cell.name}: geometry on {sorted(off)}. The "
            "engine routes the metals above the pin-access metal and the "
            "cuts between them, so a leaf cell must keep off them")
    boundary = cell_boundary(cell)
    pins, direct = {}, set()
    for name, rects in by_pin.items():
        m1_rects = rects.get(stack.metals[M1].nid, [])
        if name in rails or stack.access is None:
            pins[name] = m1_rects
        elif rects.get(stack.access.nid):
            pins[name] = rects[stack.access.nid]
        else:
            pins[name] = m1_rects
            if m1_rects:
                direct.add(name)
    return (LeafCell(cell, pins, boundary.width, tuple(obs)),
        frozenset(direct), boundary.height)


@dataclass
class NetInfo:
    """A net with its terminals and, for a port, its symbol pin."""
    name: str
    terminals: list[tuple[str, str]] = field(default_factory=list)
    port_pin: Pin | None = None


@dataclass(frozen=True)
class LeafCell:
    """A leaf cell as the engine places it: pin and obstruction rects on the
    pin-access metal, in cell coordinates."""
    cell: Cell | None
    pins: dict[str, list[Rect4I]]
    width: int
    obs: tuple[Rect4I, ...] = ()


def leaf_name(node: Node) -> str:
    return node.full_path_str().split('.')[-1]


@public
def is_extlibrary_leaf(cell: Cell) -> bool:
    """The default routing-leaf test: true for an external-library cell, whose
    schematic is transistor level, false for a composite to flatten."""
    return isinstance(cell, ExtLibraryCell)


def pin_nets(inst: SchemInstance) -> dict[str, str]:
    return {leaf_name(conn.there): leaf_name(conn.here)
        for conn in inst.conns()}



def flatten_schematic(schematic: Schematic,
        is_leaf: Callable[[Cell], bool]) -> tuple[dict[str, Cell], dict]:
    """The leaf instances by flat name and the terminals of each net.

    Composites are expanded recursively, their internal nets prefixed with
    the instance name and their ports mapped to the parent's nets.
    """
    leaf_insts = {}
    net_terminals = {}

    def recurse(sch, prefix, port_to_net):
        def canon(net_name):
            if net_name in port_to_net:
                return port_to_net[net_name]
            return prefix + net_name if prefix else net_name
        for inst in sch.all(SchemInstance):
            iname = prefix + leaf_name(inst)
            subcell = inst.symbol.cell
            pin_to_net = {pin: canon(net)
                for pin, net in pin_nets(inst).items()}
            if is_leaf(subcell):
                leaf_insts[iname] = subcell
                for pin, net in pin_to_net.items():
                    net_terminals.setdefault(net, []).append((iname, pin))
            else:
                # The class, so that a schematic viewgen that raises is not
                # taken for a missing one.
                if not hasattr(type(subcell), 'schematic'):
                    raise ValueError(
                        f"instance {iname!r} is a {type(subcell).__name__}, "
                        "which is neither a routing leaf nor a composite with "
                        "a schematic to flatten. The engine places standard "
                        "cells, so a device-level cell has to be laid out by "
                        "hand and composed with the placed block at the "
                        "parent level")
                recurse(subcell.schematic, iname + '/', pin_to_net)

    recurse(schematic, '', {})
    return leaf_insts, net_terminals



def extract(schematic: Schematic, leaf_insts: dict[str, Cell],
        net_terminals: dict, leaves: dict[Cell, LeafCell],
        abut_pins: tuple[str, ...]
        ) -> tuple[dict[str, LeafCell], dict[str, NetInfo]]:
    """The leaf instances and nets of a flattened schematic, without the
    terminals of the pins connected by abutment."""
    if abut_pins:
        net_terminals = {net: [t for t in terms if t[1] not in abut_pins]
            for net, terms in net_terminals.items()}

    cells = {name: leaves[cell] for name, cell in leaf_insts.items()}
    nets = {net_name: NetInfo(net_name, list(terms))
        for net_name, terms in net_terminals.items()}

    for net in schematic.all(Net):
        if net.pin is not None:
            net_name = leaf_name(net)
            if net_name in nets:
                nets[net_name].port_pin = net.pin

    return cells, nets


@dataclass(frozen=True)
class Block:
    """A schematic as the steps read it, with its leaf cells' conventions."""
    stack: StackLayers
    cfg: GridConfig
    cells: dict[str, LeafCell]
    nets: dict[str, NetInfo]
    direct_pins: frozenset[tuple[str, str]]


def read_block(schematic: Schematic, layout: Layout, spec: RoutingSpec,
        is_leaf: Callable[[Cell], bool], top_layer: Layer | None = None
        ) -> Block:
    """Flatten the schematic and derive the grid from its leaf cells.

    The supply nets are the nets on the cells' supply pins, whatever their
    names. The layout is bound to the spec's layers if it is not yet.
    """
    cell = schematic.cell   # for the error messages only
    leaf_insts, net_terminals = flatten_schematic(schematic, is_leaf)
    if not leaf_insts:
        raise ValueError(f"the schematic of {cell} holds no leaf cells")
    leaf_cells = list(dict.fromkeys(leaf_insts.values()))
    vdd_pin, vss_pin, well_pins, pin_layer, access_layer = supply_pins(
        leaf_cells, spec)
    stack = stack_from_spec(spec, pin_layer, access_layer)
    check_layout_layers(layout, stack, cell)
    leaves = {c: leaf_cell(c, stack, (vdd_pin, vss_pin)) for c in leaf_cells}
    heights = {height for _leaf, _direct, height in leaves.values()}
    if len(heights) > 1:
        raise ValueError(f"the leaf cells are {sorted(heights)} nm tall, but "
            "the engine places cells of a single row height")
    cfg = GridConfig.from_spec(spec, stack, heights.pop(), vdd_pin, vss_pin,
        top_layer)
    cells, nets = extract(schematic, leaf_insts, net_terminals,
        {c: leaf for c, (leaf, _direct, _height) in leaves.items()}, well_pins)

    # Rail abutment shorts all rails of a supply pin, so each supply pin may
    # carry only one net.
    supply_nets = []
    for pname in cfg.supply_pin_names:
        domains = sorted({net_name for net_name, net in nets.items()
            if any(p == pname for _i, p in net.terminals)})
        if len(domains) > 1:
            raise ValueError(f"nets {domains} all drive {pname} pins. Rail "
                "abutment would short them together, and the engine supports "
                "only one supply domain")
        if not domains:
            raise ValueError(f"no net connects the {pname} pins")
        supply_nets.append(domains[0])
    if supply_nets[0] == supply_nets[1]:
        raise ValueError(f"the net {supply_nets[0]!r} connects both the "
            f"{cfg.vdd_pin} and the {cfg.vss_pin} pins")
    cfg = replace(cfg, vdd_net=supply_nets[0], vss_net=supply_nets[1])

    direct_pins = frozenset((iname, pname)
        for iname, lcell in cells.items()
        for pname in leaves[lcell.cell][1])
    return Block(stack, cfg, cells, nets, direct_pins)


def routed_nets(nets: dict[str, NetInfo], cfg: GridConfig
        ) -> dict[str, NetInfo]:
    """The nets to route: signal nets of two or more terminals, one-terminal
    ports, and a net from each supply-tied signal pin to its cell's rail."""
    signal_nets = {net_name: net for net_name, net in nets.items()
        if len(net.terminals) >= 2 and net_name not in cfg.supply_net_names}
    for supply_net, supply_pin in ((cfg.vdd_net, cfg.vdd_pin),
            (cfg.vss_net, cfg.vss_pin)):
        net = nets[supply_net]
        for iname, pname in net.terminals:
            if pname not in cfg.supply_pin_names:
                tie_name = f'_tie_{supply_net}_{iname}_{pname}'
                signal_nets[tie_name] = NetInfo(tie_name,
                    [(iname, pname), (iname, supply_pin)])

    for net_name, net in nets.items():
        if (net.port_pin is not None and net_name not in signal_nets
                and net_name not in cfg.supply_net_names):
            signal_nets[net_name] = net
    return signal_nets


def supply_ports(blk: Block) -> dict[str, Pin | None]:
    # None for a supply net that is no port.
    return {pname: blk.nets[net].port_pin for pname, net
        in zip(blk.cfg.supply_pin_names, blk.cfg.supply_net_names)}


def stripe_levels(layout: Layout, stack: StackLayers,
        ports: dict[str, Pin | None]) -> dict[int, list[tuple[str, Rect4I]]]:
    """The stripes in the layout by metal level, found by the supply-port pins
    they carry."""
    owner = {pin: pname for pname, pin in ports.items() if pin is not None}
    levels = {}
    for lp in layout.all(LayoutPin):
        layer = lp.ref.layer
        if lp.pin in owner and layer in stack.metals[1:]:
            levels.setdefault(stack.metals.index(layer), []).append(
                (owner[lp.pin], lp.ref.rect))
    return levels


def core(layout: Layout) -> LayoutRect:
    """The die boundary, which only ring moves off the origin."""
    rects = [] if layout.ref_layers is None else [r for r
        in layout.all(LayoutRect) if r.layer == layout.ref_layers.prBoundary]
    if len(rects) != 1:
        raise ValueError(f"the layout holds {len(rects)} die boundaries, but "
            "place_rows draws exactly one")
    if rects[0].rect.lx or rects[0].rect.ly:
        raise ValueError("ring has grown the die, so it must be the last step")
    return rects[0]


def placed(layout: Layout, blk: Block
        ) -> tuple[dict[str, LeafCell], dict, dict[str, int]]:
    """The LeafCell, pins and row of every instance in the layout, fillers
    and well taps included."""
    leaves, pins, rows = {}, {}, {}
    others = {}   # Cell -> LeafCell, for the instances outside the schematic
    for inst in layout.all(LayoutInstance):
        name = inst.full_path_str()
        leaf = blk.cells.get(name)
        if leaf is None:
            cell = inst.ref.cell
            if cell not in others:
                others[cell] = leaf_cell(cell, blk.stack,
                    blk.cfg.supply_pin_names)[0]
            leaf = others[cell]
        leaves[name] = leaf
        pins[name] = place.transform_pins(leaf.pins, inst.pos, inst.orient)
        # A mirrored row is placed from its top edge.
        rows[name] = inst.pos.y // blk.cfg.row_height \
            - (inst.orient == D4.MX)
    return leaves, pins, rows


def emit_net_direct(layout: Layout, stack: StackLayers,
        edges: list[tuple[GridNode, GridNode]], term_m2: list[GridNode],
        cfg: GridConfig,
        term_via: dict[GridNode, Vec2I] | None = None,
        term_land: dict[GridNode, Rect4I] | None = None,
        sub_set: Iterable[GridNode] = ()):
    """Emit one routed net at concrete coordinates: its wire paths,
    via cuts with pads where the wires do not enclose them, and the terminal
    stacks down to the pins.

    ``term_via`` moves an off-track terminal's Via1 onto its pin,
    ``term_land`` gives the pin-aware Metal1 landings, and ``sub_set`` holds
    the terminals reached through the sub-via.
    """
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    vert_runs = {}    # (layer, xi) -> set(yi)   on vertical layers (M2, M4)
    horiz_runs = {}   # (layer, yi) -> set(xi)   on horizontal layers (M3, M5)
    vias = set()  # (xi, yi, level of the metal above)
    # Emitted rects, for healing.
    net_metal = {M1: [], M2: [], M3: [], M4: [], M5: []}

    def put(layer, rect):
        net_metal[layer].append(rect)
        layout % LayoutRect(layer=stack.metals[layer], rect=rect)

    def add_node(node):
        xi, yi, layer = node
        if layer in VERT: vert_runs.setdefault((layer, xi), set()).add(yi)
        elif layer in HORIZ: horiz_runs.setdefault((layer, yi), set()).add(xi)

    for a, b in edges:
        # Both ends of every edge, so a layer the net only passes through
        # still gets metal.
        add_node(a); add_node(b)
        if a[2] != b[2]:
            vias.add((a[0], a[1], max(a[2], b[2])))

    def runs(positions):
        sorted_pos = sorted(positions); out = []; start = end = sorted_pos[0]
        for pos in sorted_pos[1:]:
            if pos == end + 1: end = pos
            else: out.append((start, end)); start = end = pos
        out.append((start, end)); return out

    def path(layer, p0, p1):
        metal = cfg.metals[layer]
        half_w, ext = metal.width // 2, metal.ext
        net_metal[layer].append(Rect4I(
            min(p0.x, p1.x) - (ext if p0.y == p1.y else half_w),
            min(p0.y, p1.y) - (half_w if p0.y == p1.y else ext),
            max(p0.x, p1.x) + (ext if p0.y == p1.y else half_w),
            max(p0.y, p1.y) + (half_w if p0.y == p1.y else ext)))
        layout % LayoutPath(layer=stack.metals[layer], width=metal.width,
            endtype=PathEndType.Custom, ext_bgn=ext, ext_end=ext,
            vertices=[p0, p1])

    # A single-node run is a landing in a via stack, which gets a min-area
    # rect, since a zero-length path emits no metal.
    for (layer, xi), y_tracks in vert_runs.items():
        half_w = cfg.metals[layer].width // 2
        land_half = cfg.metals[layer].land_half
        for y0, y1 in runs(y_tracks):
            if y0 != y1:
                path(layer, Vec2I(xi * x_pitch, y0 * y_pitch),
                    Vec2I(xi * x_pitch, y1 * y_pitch))
                continue
            put(layer, Rect4I(
                xi * x_pitch - half_w, y0 * y_pitch - land_half,
                xi * x_pitch + half_w, y0 * y_pitch + land_half))
    for (layer, yi), x_tracks in horiz_runs.items():
        half_w = cfg.metals[layer].width // 2
        land_half = cfg.metals[layer].land_half
        for x0, x1 in runs(x_tracks):
            if x0 != x1:
                path(layer, Vec2I(x0 * x_pitch, yi * y_pitch),
                    Vec2I(x1 * x_pitch, yi * y_pitch))
                continue
            put(layer, Rect4I(
                x0 * x_pitch - land_half, yi * y_pitch - half_w,
                x0 * x_pitch + land_half, yi * y_pitch + half_w))
    for xi, yi, upper in vias:
        half = cfg.cuts[upper].half
        vx, vy = xi * x_pitch, yi * y_pitch
        layout % LayoutRect(layer=stack.cuts[upper], rect=Rect4I(
            vx - half, vy - half, vx + half, vy + half))
        for layer, pad in ((upper - 1, cfg.metals[upper - 1].pad_above),
                (upper, cfg.metals[upper].pad_below)):
            if pad is None:
                continue
            cross_half, along_half = pad
            dx, dy = ((cross_half, along_half) if layer in VERT
                else (along_half, cross_half))
            put(layer, Rect4I(vx - dx, vy - dy, vx + dx, vy + dy))
    term_via = term_via or {}
    m2 = cfg.metals[M2]
    via1_half = cfg.cuts[M2].half
    m2_half_w = m2.width // 2

    def sub_via(via_x, via_y, land):
        # The sub-via cut and the Metal1 landing it shares with Via1.
        half = cfg.cuts[M1].half
        layout % LayoutRect(layer=stack.cuts[M1], rect=Rect4I(
            via_x - half, via_y - half, via_x + half, via_y + half))
        layout % LayoutRect(layer=stack.metals[M1], rect=land)

    def term_m2_pad(via_x, via_y):
        if m2.pad_below is None:
            return
        cross_half, along_half = m2.pad_below
        put(M2, Rect4I(
            via_x - cross_half, via_y - along_half,
            via_x + cross_half, via_y + along_half))

    # Two terminals of one net may share an access node.
    for node in dict.fromkeys(term_m2):
        xi, yi, _layer = node
        if node in term_via:
            # Off-track pin: the via sits on the pin, with a Metal2 jog to the
            # track. The pin gives the endcap, so a Metal1 landing is added
            # only on the sub-layer.
            via_x, via_y = term_via[node]
            if node in sub_set:
                sub_via(via_x, via_y, (term_land or {})[node])
            term_m2_pad(via_x, via_y)
            layout % LayoutRect(layer=stack.cuts[M2], rect=Rect4I(
                via_x - via1_half, via_y - via1_half,
                via_x + via1_half, via_y + via1_half))
            lo, hi = min(via_x, xi * x_pitch), max(via_x, xi * x_pitch)
            put(M2, Rect4I(
                lo - m2_half_w, via_y - m2.land_half,
                hi + m2_half_w, via_y + m2.land_half))
        else:
            via_x, via_y = xi * x_pitch, yi * y_pitch
            if node in sub_set:
                sub_via(via_x, via_y, (term_land or {})[node])
            term_m2_pad(via_x, via_y)
            layout % LayoutRect(layer=stack.cuts[M2], rect=Rect4I(
                via_x - via1_half, via_y - via1_half,
                via_x + via1_half, via_y + via1_half))
            # The Metal1 landing gives the endcap on short pins.
            land = (term_land or {}).get(node)
            if land is None:
                half_w, half_h = cfg.metals[M1].pad_above
                land = Rect4I(via_x - half_w, via_y - half_h,
                    via_x + half_w, via_y + half_h)
            layout % LayoutRect(layer=stack.metals[M1], rect=land)

    # Two pieces of a net closer than the spacing form a notch: fill the gap
    # with metal at least wire wide.
    mgrid = cfg.manufacturing_grid

    def filler_span(lo, hi, a_lo, a_hi, b_lo, b_hi, wmin):
        gap = lo - hi   # positive when the axes do not overlap
        if gap > 0:
            g = max(20, (wmin - gap + 1) // 2 + 10)
            g = -(-g // mgrid) * mgrid
            return hi - g, lo + g
        span_lo, span_hi = lo, hi
        short = wmin - (hi - lo)
        if short > 0:
            grow_lo = min(lo - min(a_lo, b_lo), -(-short // 2))
            grow_lo = grow_lo // mgrid * mgrid
            span_lo -= grow_lo
            grow_hi = min(max(a_hi, b_hi) - hi, short - grow_lo)
            grow_hi = -(-grow_hi // mgrid) * mgrid
            span_hi += grow_hi
        return span_lo, span_hi

    for layer, rects in net_metal.items():
        space = cfg.metals[layer].space
        wmin = cfg.metals[layer].width
        for i in range(len(rects)):
            a = rects[i]
            for j in range(i + 1, len(rects)):
                b = rects[j]
                gx0, gx1 = max(a.lx, b.lx), min(a.ux, b.ux)
                gy0, gy1 = max(a.ly, b.ly), min(a.uy, b.uy)
                dgx, dgy = max(0, gx0 - gx1), max(0, gy0 - gy1)
                if dgx * dgx + dgy * dgy >= space * space:
                    continue   # euclidean spacing satisfied
                if dgx == 0 and dgy == 0:
                    continue   # touching or overlapping already
                fx0, fx1 = filler_span(gx0, gx1, a.lx, a.ux, b.lx, b.ux,
                    wmin)
                fy0, fy1 = filler_span(gy0, gy1, a.ly, a.uy, b.ly, b.uy,
                    wmin)
                layout % LayoutRect(layer=stack.metals[layer],
                    rect=Rect4I(fx0, fy0, fx1, fy1))



def insert_well_taps(slots: dict[str, place.RowSlot],
        cells: dict[str, LeafCell], tap_distance: int, tap_w: int
        ) -> tuple[dict[str, place.RowSlot], dict[str, place.RowSlot], int]:
    """Re-abut each row with a tap cell before any run of cells would exceed
    ``tap_distance``, and at least one per row. Returns the tap slots, the
    shifted cell slots and the widest row."""
    by_row = {}
    for name, slot in slots.items():
        by_row.setdefault(slot.row, []).append((slot.pos.x, name))
    new_slots = {}
    tap_slots = {}
    packed_w = 0
    k = 0
    for row, entries in sorted(by_row.items()):
        entries.sort()
        row_y = slots[entries[0][1]].pos.y
        orient = slots[entries[0][1]].orient
        x = 0
        since = 0
        tapped = False
        for _x, name in entries:
            w = cells[name].width
            if since + w > tap_distance:
                tap_slots[f"welltap{k}"] = place.RowSlot(Vec2I(x, row_y),
                    orient, row)
                k += 1
                x += tap_w
                since = 0
                tapped = True
            new_slots[name] = place.RowSlot(Vec2I(x, row_y), orient, row)
            x += w
            since += w
        if not tapped:
            tap_slots[f"welltap{k}"] = place.RowSlot(Vec2I(x, row_y), orient,
                row)
            k += 1
            x += tap_w
        packed_w = max(packed_w, x)
    return tap_slots, new_slots, packed_w


@public
def place_rows(schematic: Schematic, layout: Layout, spec: RoutingSpec, *,
        rows: int | None = None, width: int | None = None,
        utilization: float = 0.9, aspect: float = 1.0,
        tap: Cell | None = None, tap_distance: int = 0,
        is_leaf: Callable[[Cell], bool] = is_extlibrary_leaf):
    """Place the schematic's leaf cells in abutted rows and draw the die.

    The cells are ordered for short wires and folded into rows packed from
    the left, every second row mirrored to share a rail. The die is a
    ``prBoundary`` rect at the origin, a whole number of sites wide. Without
    ``rows`` and ``width``, its area is the cell area over ``utilization``,
    shaped towards ``aspect`` (height over width), and it is at least as wide
    as the widest row and as one escape column per port.

    Args:
        width: the die width in nm.
        tap: a well-tap cell, placed so that no run of cells exceeds
            ``tap_distance`` (nm).
        is_leaf: true for a cell placed as-is, false for a composite to
            flatten. A leaf needs an ``abstract`` view.
    """
    if (tap is None) != (tap_distance == 0):
        raise ValueError("well-tap insertion needs both tap and tap_distance, "
            "or neither")
    cell = schematic.cell   # for the error messages only
    if any(True for _ in layout.all(LayoutInstance)):
        raise ValueError(f"the layout of {cell} already holds placed "
            "instances, and place_rows places all of them")
    blk = read_block(schematic, layout, spec, is_leaf)
    cfg, cells, nets = blk.cfg, blk.cells, blk.nets
    total_w = sum(c.width for c in cells.values())
    core_area = total_w * cfg.row_height / utilization
    if rows is None:
        rows = max(1, round((core_area * aspect) ** 0.5 / cfg.row_height))
    cfg = replace(cfg, n_rows=rows)
    order = place.order_cells_sa(cells, nets, cfg)
    slots, packed_w = place.place_rows(cells, order, cfg)
    # Wide cells can leave the last rows empty, which the die drops.
    rows = 1 + max(slot.row for slot in slots.values())
    tap_slots = {}
    if tap is not None:
        tap_w = leaf_cell(tap, blk.stack, cfg.supply_pin_names)[0].width
        tap_slots, slots, packed_w = insert_well_taps(slots, cells,
            tap_distance, tap_w)
    if width is None:
        ports = sum(1 for net_name, net in nets.items()
            if net.port_pin is not None
                and net_name not in cfg.supply_net_names)
        width = max(round(core_area / (rows * cfg.row_height)),
            (ports - 1) * cfg.x_pitch, packed_w)
    elif width < packed_w:
        raise ValueError(f"the die width {width} is below the widest row of "
            f"{packed_w} nm")
    site = cfg.x_pitch * cfg.metals[M2].track_mult
    die_w = -(-width // site) * site

    for name in cells:
        slot = slots[name]
        setattr(layout, name, LayoutInstance(ref=cells[name].cell.layout,
            pos=slot.pos, orient=slot.orient))
    for name, slot in tap_slots.items():
        setattr(layout, name, LayoutInstance(ref=tap.layout,
            pos=slot.pos, orient=slot.orient))
    layout % LayoutRect(layer=blk.stack.layer_set.prBoundary,
        rect=Rect4I(0, 0, die_w, rows * cfg.row_height))


@public
def fill_rows(layout: Layout, fillers: list[Cell]):
    """Close every row to the die edge with filler cells, which keep the rails
    and wells continuous. Call it after :func:`stripes`, which may widen the
    die."""
    die_w = core(layout).rect.ux
    by_width = {cell_boundary(f).width: f for f in fillers}
    row_end = {}   # row -> (end, y, orient)
    for inst in layout.all(LayoutInstance):
        size = cell_boundary(inst.ref.cell)
        row = inst.pos.y // size.height - (inst.orient == D4.MX)
        end = inst.pos.x + size.width
        if end > row_end.get(row, (0,))[0]:
            row_end[row] = (end, inst.pos.y, inst.orient)
    for row, (x, y, orient) in sorted(row_end.items()):
        for w in sorted(by_width, reverse=True):
            while die_w - x >= w:
                setattr(layout, f"fill_{row}_{x}", LayoutInstance(
                    ref=by_width[w].layout, pos=Vec2I(x, y), orient=orient))
                x += w
        if x != die_w:
            raise ValueError(f"the filler cells (widths {sorted(by_width)}) "
                f"cannot tile the {die_w - x} nm tail of row {row}")


@public
def route(schematic: Schematic, layout: Layout, spec: RoutingSpec, *,
        top_layer: Layer | None = None,
        port_edges: dict[Pin, D4] | None = None,
        is_leaf: Callable[[Cell], bool] = is_extlibrary_leaf):
    """Route the signal nets and pin the ports.

    Every rect already in the layout is fixed metal the routing keeps clear
    of. Each signal port leaves by a pad on a die edge, and a supply port
    without a pin yet is pinned on a rail. Call it after :func:`fill_rows`.
    A block of several rows needs stripes.

    Args:
        top_layer: the topmost metal to route on, the third to fifth from the
            pin-access metal up.
        port_edges: the die side (North, South, East or West) each symbol pin
            leaves by. A port left out leaves by its nearest edge.
    """
    blk = read_block(schematic, layout, spec, is_leaf, top_layer)
    stack, cells, nets = blk.stack, blk.cells, blk.nets
    edges = None
    if port_edges is not None:
        net_of = {net.port_pin: net_name for net_name, net in nets.items()
            if net.port_pin is not None}
        unknown = [pin.full_path_str() for pin in port_edges
            if pin not in net_of]
        if unknown:
            raise ValueError(f"port_edges names {unknown}, which are no ports "
                f"of {schematic.cell}")
        edges = {net_of[pin]: side for pin, side in port_edges.items()}
    die = core(layout).rect
    die_w = die.ux
    cfg = replace(blk.cfg, n_rows=die.uy // blk.cfg.row_height)
    xmax = die_w // cfg.x_pitch
    leaves, pins, rows = placed(layout, blk)

    ends = dict.fromkeys(range(cfg.n_rows), 0)
    for inst in layout.all(LayoutInstance):
        name = inst.full_path_str()
        ends[rows[name]] = max(ends.get(rows[name], 0),
            inst.pos.x + leaves[name].width)
    short = [row for row, end in ends.items() if end != die_w]
    if short:
        raise ValueError(f"rows {short} end short of the {die_w} nm die "
            "edge, so their rails and wells are open. fill_rows closes them")
    if cfg.n_rows >= 2 and not stripe_levels(layout, stack,
            supply_ports(blk)):
        raise ValueError("a multi-row block needs stripes: without them its "
            "inner rails would float")

    for shape_type in (LayoutPoly, LayoutPath):
        if any(True for _ in layout.all(shape_type)):
            raise ValueError(f"the layout holds a {shape_type.__name__}, "
                "but route takes only rects as fixed metal, and it runs once")
    level_of = {metal.nid: lvl
        for lvl, metal in enumerate(stack.metals[:M5 + 1])}
    fixed = {lvl: [] for lvl in level_of.values()}
    for r in layout.all(LayoutRect):
        if r.layer.nid in level_of:
            fixed[level_of[r.layer.nid]].append(r.rect)

    signal_nets = routed_nets(nets, cfg)
    port_nets = {net_name for net_name, net in signal_nets.items()
        if net.port_pin is not None}

    term_net = {}
    for net_name, net in nets.items():
        for iname, pname in net.terminals:
            term_net[(iname, pname)] = net_name
    supply_net = dict(zip(cfg.supply_pin_names, cfg.supply_net_names))

    # The Metal1 an access landing must clear or merge with, by net. On an
    # access sub-layer, signal pins are below Metal1 and do not count.
    m1_shapes = [(rect, None) for rect in fixed[M1]]
    for inst in layout.all(LayoutInstance):
        name = inst.full_path_str()
        for pname, rects in pins[name].items():
            if (cfg.cuts[M1] is not None
                    and pname not in cfg.supply_pin_names
                    and (name, pname) not in blk.direct_pins):
                continue
            snet = term_net.get((name, pname), supply_net.get(pname))
            for rect in rects:
                m1_shapes.append((rect, snet))
        obs = place.transform_pins({'o': leaves[name].obs}, inst.pos,
            inst.orient)['o']
        for rect in obs:
            m1_shapes.append((rect, None))

    shapes = {lvl: fixed[lvl] for lvl in (M2, M3, M4, M5)}
    if cfg.use_m1:
        # Metal1 wires keep clear of all cell metal by the Via1 pad, which
        # is wider than a wire.
        g = cfg.metals[M1].pad_above[0] - cfg.metals[M1].width // 2
        shapes[M1] = [Rect4I(r.lx - g, r.ly - g, r.ux + g, r.uy + g)
            for r, _snet in m1_shapes]
    blocked = frozenset(router.shape_blockage(shapes, cfg, xmax))

    routing = router.route_nets(signal_nets, pins, cfg, xmax, port_nets,
        blocked, fixed[M2], edges, m1_shapes, blk.direct_pins)
    if cfg.min_area_pass:
        router.extend_min_area(routing.nets, cfg, xmax,
            blocked | routing.reserved)

    for net_name, (edges, term_m2) in routing.nets.items():
        emit_net_direct(layout, stack, edges, term_m2, cfg,
            routing.term_via.get(net_name), routing.term_land.get(net_name),
            routing.sub_nodes.get(net_name, ()))
    emit_ports(layout, stack, nets, pins, routing, cfg, die_w)


def check_layout_layers(layout: Layout, stack: StackLayers, cell: Cell):
    """Bind a layout without layers to the stack's, or reject a layout bound
    to other layers."""
    if layout.ref_layers is None:
        layout.ref_layers = stack.layer_set
    elif layout.ref_layers != stack.layer_set:
        raise ValueError(
            f"the layout of {cell} is bound to a different layer set than "
            "the place-and-route target emits on")


def emit_ports(layout: Layout, stack: StackLayers, nets: dict[str, NetInfo],
        pins: dict, routing: router.RoutingResult, cfg: GridConfig,
        die_w: int):
    """Pin every port: a signal port on a pad flush with its die edge, on
    Metal4 at North and South and on Metal3 at West and East, and a supply
    port without a pin on a rail."""
    x_pitch, y_pitch = cfg.x_pitch, cfg.y_pitch
    die_h = cfg.n_rows * cfg.row_height
    inner = cfg.port_pad_inner
    pinned = {lp.pin for lp in layout.all(LayoutPin)}
    for net_name, net in nets.items():
        if net.port_pin is None:
            continue
        if net_name in routing.nets:             # signal port
            track, edge = routing.port_escape[net_name]
            if edge in (North, South):
                track_x = track * x_pitch
                half_w = cfg.metals[M4].width // 2
                lo, hi = ((die_h - inner, die_h) if edge == North
                    else (0, inner))
                port_rect = layout % LayoutRect(layer=stack.metals[M4],
                    rect=Rect4I(track_x - half_w, lo, track_x + half_w, hi))
            else:
                track_y = track * y_pitch
                half_w = cfg.metals[M3].width // 2
                lo, hi = ((die_w - inner, die_w) if edge == East
                    else (0, inner))
                port_rect = layout % LayoutRect(layer=stack.metals[M3],
                    rect=Rect4I(lo, track_y - half_w, hi, track_y + half_w))
        elif net.port_pin in pinned:              # supply on its stripes
            continue
        else:                                    # supply on a rail
            # The rail, not a signal pin tied to the supply.
            iname, pname = next((i, p) for i, p in net.terminals
                if p in cfg.supply_pin_names)
            port_rect = layout % LayoutRect(layer=stack.metals[M1],
                rect=largest_rect(pins[iname][pname]))
        port_rect.create_pin(net.port_pin)


def largest_rect(rects: list[Rect4I]) -> Rect4I:
    return max(rects, key=lambda r: r.width * r.height)



def supply_rails(pins: dict, pname: str) -> list[tuple[int, int]]:
    """The distinct y spans of the rails of one supply pin."""
    rails = set()
    for pin_rects in pins.values():
        if pin_rects.get(pname):
            rail = largest_rect(pin_rects[pname])
            rails.add((rail.ly, rail.uy))
    return sorted(rails)


def stripe_count(extent: int, width: int, pitch: int, spacing: int) -> int:
    # Even, so both supplies get as many stripes, with half a spacing to each
    # die edge.
    n = 2 * max(1, round(extent / (2 * pitch)))
    while n >= 2 and n * (width + spacing) > extent:
        n -= 2
    return n


def rail_rows(pins: dict, cfg: GridConfig) -> dict[int, str]:
    """The supply pin of the rail on each row boundary."""
    rows = {}
    for pname in cfg.supply_pin_names:
        for y0, y1 in supply_rails(pins, pname):
            rows[round((y0 + y1) / 2 / cfg.row_height)] = pname
    return rows


def fit_cuts(width: int, encl: int, via: ViaCut) -> int:
    return 1 + max(0, (width - 2 * encl - via.cut) // via.cut_pitch)


def tap_cuts_x(width: int, via: ViaCut) -> int:
    return fit_cuts(width, via.encl_above, via)


def tap_land_dims(cfg: GridConfig, level: int, width: int, via: ViaCut
        ) -> tuple[int, int]:
    """Half sizes (x, y) of a rail tap's top landing, which holds the cut row
    under the stripe and the pads of the via below."""
    span = via.cut + (tap_cuts_x(width, via) - 1) * via.cut_pitch
    metal = cfg.metals[level - 1]
    x_half, y_half = metal.land_half, metal.width // 2
    if metal.pad_below is not None:
        cross, along = metal.pad_below
        x_half = max(x_half, along)
        y_half = max(y_half, cross)
    return (max(span // 2 + via.encl_below, x_half),
        max(via.cut // 2 + via.encl_below, y_half))


@public
def stripes(schematic: Schematic, layout: Layout, spec: RoutingSpec,
        layer: Layer, width: int, pitch: int, *,
        is_leaf: Callable[[Cell], bool] = is_extlibrary_leaf):
    """Add a layer of power stripes, alternating the two supplies at one pair
    per ``pitch`` (nm).

    Counting the pin-access metal as level 0, odd levels run vertically and
    even ones horizontally. The first layer is vertical and taps the rails;
    it widens the die where a block of several rows cannot fit two stripes,
    so call it before :func:`fill_rows`. Each further call adds the layer
    above the last. A layer that does not fit the die is left out, and so is
    every layer above it. Every stripe carries a pin of its supply.
    """
    blk = read_block(schematic, layout, spec, is_leaf)
    stack = blk.stack
    bound = core(layout)
    die_w, die_h = bound.rect.ux, bound.rect.uy
    cfg = replace(blk.cfg, n_rows=die_h // blk.cfg.row_height)
    ports = supply_ports(blk)
    for pname, pin in ports.items():
        if pin is None:
            raise ValueError(f"the supply net of the {pname} pins is no port, "
                "but the stripes carry its pin")
    if layer not in stack.metals[1:]:
        raise ValueError(f"the stripe layer {layer.full_path_str()} is no "
            "metal above the pin-access metal in the routing spec")
    lvl = stack.metals.index(layer)
    vert = lvl % 2 == 1
    spacing = spec_rule(spec, layer).route_wire_space
    via = ViaCut.from_spec(spec, stack.cuts[lvl])
    levels = stripe_levels(layout, stack, ports)
    if not levels:
        if not vert:
            return   # left out, since the first layer was
        if width < via.cut + 2 * via.encl_above:
            raise ValueError(f"stripes {width} nm wide cannot enclose one "
                "rail-tap via cut")
        # Two stripes for a block of several rows, and in the routing window
        # room for their corridors and a few escape columns.
        need = 2 * (width + spacing) if cfg.n_rows >= 2 else 0
        if lvl <= M5:
            clearance = (width + cfg.metals[lvl].width) // 2 + spacing
            need = max(need, 4 * clearance
                + 3 * cfg.x_pitch * cfg.metals[M4].track_mult)
        site = cfg.x_pitch * cfg.metals[M2].track_mult
        if need > die_w:
            die_w = -(-need // site) * site
            bound.update(rect=Rect4I(0, 0, die_w, die_h))
    else:
        if lvl != max(levels) + 1:
            raise ValueError(f"the next stripes layer is "
                f"{stack.metals[max(levels) + 1].full_path_str()}, since each "
                "layer connects to the one below it")
        below = levels[lvl - 1]
        below_width = below[0][1].height if vert else below[0][1].width
        if (width < via.cut + 2 * via.encl_above
                or below_width < via.cut + 2 * via.encl_below):
            raise ValueError(f"stripes {width} nm wide and the "
                f"{below_width} nm ones below cannot enclose one crossing via "
                "cut")

    extent = die_w if vert else die_h
    n = stripe_count(extent, width, pitch, spacing)
    if n < 2:
        return   # left out, and the block keeps its self-tied rails
    slot = extent / n
    _leaves, pins, _rows = placed(layout, blk)
    centers = []   # (supply pin name, center), an x if vert, else a y
    if vert:
        # On track columns, nudged off those where a rail tap would leave a
        # pin no access, which deadlocks the routing.
        x_pitch = cfg.x_pitch
        xmax = die_w // x_pitch
        avoid = router.tap_avoid_columns(routed_nets(blk.nets, cfg), pins,
            cfg, blk.direct_pins)
        if lvl <= M5:
            lmult, loff = cfg.metals[lvl].track_mult, cfg.metals[lvl].track_off
        else:
            lmult, loff = 1, 0
        col_margin = -(-(width // 2) // x_pitch)
        col_sep = -(-(width + spacing) // x_pitch)
        reach = max(1, round(slot / (2 * x_pitch)))
        steps = max(1, reach // lmult)
        prev_col = None
        for k in range(n):
            nominal = (round(slot * (k + 0.5) / x_pitch) - loff
                + lmult // 2) // lmult * lmult + loff
            lo = col_margin if prev_col is None else prev_col + col_sep
            col = None
            for delta in sorted((d * lmult
                    for d in range(-steps, steps + 1)), key=abs):
                cand = nominal + delta
                if lo <= cand <= xmax - col_margin and cand not in avoid:
                    col = cand
                    break
            if col is None:
                raise router.CongestionError(f"power stripe {k} on "
                    f"{layer.full_path_str()} found no usable track column")
            prev_col = col
            centers.append((cfg.supply_pin_names[k % 2], col * x_pitch))
    else:
        mg = cfg.manufacturing_grid
        for k in range(n):
            centers.append((cfg.supply_pin_names[k % 2],
                round(slot * (k + 0.5) / mg) * mg))

    via_layer = stack.cuts[lvl]
    if not levels:
        # A via stack from every rail of the stripe's net up to the stripe.
        rails = rail_rows(pins, cfg)
        cuts = tap_cuts_x(width, via)
        span = via.cut + (cuts - 1) * via.cut_pitch
        overhang = via.encl_above + via.cut // 2
        for pname, xc in centers:
            tap_rows = [r for r, owner in rails.items() if owner == pname]
            y0 = -overhang if 0 in tap_rows else 0
            y1 = die_h + overhang if cfg.n_rows in tap_rows else die_h
            stripe = layout % LayoutRect(layer=layer,
                rect=Rect4I(xc - width // 2, y0, xc + width // 2, y1))
            stripe.create_pin(ports[pname])
            for row in tap_rows:
                y = row * cfg.row_height
                # Landings stand upright on vertical layers and lie flat on
                # horizontal ones, which keeps them off the tracks beside
                # the rail. The top one holds the cut row.
                for tap_lvl in range(1, lvl):
                    metal = cfg.metals[tap_lvl]
                    vh = cfg.cuts[tap_lvl].half
                    layout % LayoutRect(layer=stack.cuts[tap_lvl],
                        rect=Rect4I(xc - vh, y - vh, xc + vh, y + vh))
                    half_w, land_half = metal.width // 2, metal.land_half
                    if metal.pad_below is not None:
                        # Pads of the via below and, unless topmost, above.
                        cross, along = metal.pad_below
                        if tap_lvl < lvl - 1:
                            cross = max(cross, metal.pad_above[0])
                            along = max(along, metal.pad_above[1])
                        half_w = max(half_w, cross)
                        land_half = max(land_half, along)
                    if tap_lvl == lvl - 1:
                        x_half, y_half = tap_land_dims(cfg, lvl, width, via)
                        land = Rect4I(xc - x_half, y - y_half,
                            xc + x_half, y + y_half)
                    elif tap_lvl in VERT:
                        land = Rect4I(xc - half_w, y - land_half,
                            xc + half_w, y + land_half)
                    else:
                        land = Rect4I(xc - land_half, y - half_w,
                            xc + land_half, y + half_w)
                    layout % LayoutRect(layer=stack.metals[tap_lvl],
                        rect=land)
                for i in range(cuts):
                    cx = xc - span // 2 + via.cut // 2 + i * via.cut_pitch
                    layout % LayoutRect(layer=via_layer, rect=Rect4I(
                        cx - via.cut // 2, y - via.cut // 2,
                        cx + via.cut // 2, y + via.cut // 2))
    else:
        # A cut array at every same-net crossing with the layer below.
        encl = max(via.encl_above, via.encl_below)
        n_this = fit_cuts(width, encl, via)
        n_below = fit_cuts(below_width, encl, via)
        nx, ny = (n_this, n_below) if vert else (n_below, n_this)
        span_x = via.cut + (nx - 1) * via.cut_pitch
        span_y = via.cut + (ny - 1) * via.cut_pitch
        for pname, c in centers:
            half = width // 2
            rect = (Rect4I(c - half, 0, c + half, die_h) if vert
                else Rect4I(0, c - half, die_w, c + half))
            stripe = layout % LayoutRect(layer=layer, rect=rect)
            stripe.create_pin(ports[pname])
            for below_pname, below_rect in below:
                if below_pname != pname:
                    continue
                c_below = ((below_rect.ly + below_rect.uy) // 2 if vert
                    else (below_rect.lx + below_rect.ux) // 2)
                xc, yc = (c, c_below) if vert else (c_below, c)
                for i in range(nx):
                    for j in range(ny):
                        cx = xc - span_x // 2 + via.cut // 2 \
                            + i * via.cut_pitch
                        cy = yc - span_y // 2 + via.cut // 2 \
                            + j * via.cut_pitch
                        layout % LayoutRect(layer=via_layer, rect=Rect4I(
                            cx - via.cut // 2, cy - via.cut // 2,
                            cx + via.cut // 2, cy + via.cut // 2))


def emit_via_array(layout: Layout, via_layer: Layer, via: ViaCut,
        x0: int, y0: int, x1: int, y1: int):
    """A centered cut array that the metals enclose in the given region."""
    encl = max(via.encl_above, via.encl_below)
    nx = fit_cuts(x1 - x0, encl, via)
    ny = fit_cuts(y1 - y0, encl, via)
    cx0 = (x0 + x1) // 2 - (via.cut + (nx - 1) * via.cut_pitch) // 2
    cy0 = (y0 + y1) // 2 - (via.cut + (ny - 1) * via.cut_pitch) // 2
    for i in range(nx):
        for j in range(ny):
            cx = cx0 + i * via.cut_pitch
            cy = cy0 + j * via.cut_pitch
            layout % LayoutRect(layer=via_layer,
                rect=Rect4I(cx, cy, cx + via.cut, cy + via.cut))


@public
def ring(schematic: Schematic, layout: Layout, spec: RoutingSpec,
        h_layer: Layer, v_layer: Layer, width: int, offset: int, *,
        is_leaf: Callable[[Cell], bool] = is_extlibrary_leaf):
    """Wrap the core in a loop per supply, ``offset`` (nm) outside it, which
    the stripes of ``h_layer`` and ``v_layer`` tie into.

    The two layers are adjacent stripe layers, the horizontal segments on
    ``h_layer``. The top segment of each loop carries a pin of its supply.
    The die grows to the outer loop, so ring is the last step. A block
    without stripes on ``v_layer`` gets no ring.
    """
    blk = read_block(schematic, layout, spec, is_leaf)
    stack, cfg = blk.stack, blk.cfg
    bound = core(layout)
    die_w, die_h = bound.rect.ux, bound.rect.uy
    ports = supply_ports(blk)
    for layer in (h_layer, v_layer):
        if layer not in stack.metals[1:]:
            raise ValueError(f"the ring layer {layer.full_path_str()} is no "
                "metal above the pin-access metal in the routing spec")
    h_level, v_level = stack.metals.index(h_layer), stack.metals.index(v_layer)
    if v_level % 2 != 1 or h_level % 2 != 0:
        raise ValueError("the ring needs a vertical (odd) v_layer and a "
            "horizontal (even) h_layer")
    if abs(h_level - v_level) != 1:
        raise ValueError("the ring's two layers must be adjacent, one via "
            "joins them at the corners")
    spacing = max(spec_rule(spec, h_layer).route_wire_space,
        spec_rule(spec, v_layer).route_wire_space)
    if offset < spacing:
        raise ValueError("the ring's offset must be at least its spacing, so "
            "the inner loop clears the core")
    via = ViaCut.from_spec(spec, stack.cuts[max(h_level, v_level)])
    levels = stripe_levels(layout, stack, ports)
    # The corners carry the vertical stripes' supply around the loop.
    if v_level not in levels:
        return
    v_stripes = levels[v_level]
    h_stripes = levels.get(h_level, [])
    spans = ([width] + [rect.width for _pname, rect in v_stripes]
        + [rect.height for _pname, rect in h_stripes])
    if min(spans) < via.cut + 2 * max(via.encl_above, via.encl_below):
        raise ValueError("the ring and its stripe layers must be wide enough "
            "for the corner via to keep its enclosure")

    via_layer = stack.cuts[max(h_level, v_level)]
    loops = {}
    for k, pname in enumerate(cfg.supply_pin_names):
        d_lo = offset + k * (width + spacing)
        d_hi = d_lo + width
        loops[pname] = (d_lo, d_hi)
        top = layout % LayoutRect(layer=h_layer, rect=Rect4I(
            -d_hi, die_h + d_lo, die_w + d_hi, die_h + d_hi))
        layout % LayoutRect(layer=h_layer, rect=Rect4I(
            -d_hi, -d_hi, die_w + d_hi, -d_lo))
        layout % LayoutRect(layer=v_layer, rect=Rect4I(
            -d_hi, -d_hi, -d_lo, die_h + d_hi))
        layout % LayoutRect(layer=v_layer, rect=Rect4I(
            die_w + d_lo, -d_hi, die_w + d_hi, die_h + d_hi))
        top.create_pin(ports[pname])
        for x0, y0 in ((-d_hi, die_h + d_lo), (die_w + d_lo, die_h + d_lo),
                (-d_hi, -d_hi), (die_w + d_lo, -d_hi)):
            emit_via_array(layout, via_layer, via,
                x0, y0, x0 + width, y0 + width)

    for pname, rect in v_stripes:   # vertical stripes reach the h segments
        d_lo, d_hi = loops[pname]
        xc = (rect.lx + rect.ux) // 2
        half = min(rect.width, width) // 2
        layout % LayoutRect(layer=v_layer, rect=Rect4I(
            rect.lx, die_h, rect.ux, die_h + d_hi))
        layout % LayoutRect(layer=v_layer, rect=Rect4I(
            rect.lx, -d_hi, rect.ux, 0))
        emit_via_array(layout, via_layer, via,
            xc - half, die_h + d_lo, xc + half, die_h + d_hi)
        emit_via_array(layout, via_layer, via,
            xc - half, -d_hi, xc + half, -d_lo)
    for pname, rect in h_stripes:   # horizontal stripes reach the v segments
        d_lo, d_hi = loops[pname]
        yc = (rect.ly + rect.uy) // 2
        half = min(rect.height, width) // 2
        layout % LayoutRect(layer=h_layer, rect=Rect4I(
            die_w, rect.ly, die_w + d_hi, rect.uy))
        layout % LayoutRect(layer=h_layer, rect=Rect4I(
            -d_hi, rect.ly, 0, rect.uy))
        emit_via_array(layout, via_layer, via,
            die_w + d_lo, yc - half, die_w + d_hi, yc + half)
        emit_via_array(layout, via_layer, via,
            -d_hi, yc - half, -d_lo, yc + half)
    margin = offset + 2 * width + spacing
    bound.update(rect=Rect4I(-margin, -margin, die_w + margin, die_h + margin))
