# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

from enum import Enum
import math
from functools import partial
from public import public

from ..rational import R
from ..geoprim import *
from ..ordb import *
from ..cell import Cell
from ..constraints import *
from ..context import (
    SymbolViewBuilder, SchematicViewBuilder, InstanceParams,
    InstanceResolutionError, unresolved_instance_ctx,
)
from .base import (
    coerce_tuple, SourceLocInfo, MixinSourceLoc, MixinPolygonalChain,
    GenericPolyR, PolyVec2R,
)

# wire_ids 11-13 were freed by the removal of the SchemInstanceUnresolved* node types.
WIRE_DOMAIN = 3 << 16

# Enums
# -----

def unflip(d4):
    """Attr factory for orientations on which mirroring has no visible effect."""
    return d4.unflip() if isinstance(d4, D4) else d4

@public
class PinType(Enum):
    In = 'in'
    Out = 'out'
    Inout = 'inout'

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

@public
class PinSupply(Enum):
    """The supply a pin carries, as LEF USE POWER and USE GROUND state it."""
    Power = 'power'
    Ground = 'ground'

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

@public
class HAlign(Enum):
    Left = 1
    Right = 2
    Center = 3

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

    def invert(self):
        """Swaps Left and Right; Center stays."""
        if self == self.Left:
            return self.Right
        elif self == self.Right:
            return self.Left
        return self

@public
class VAlign(Enum):
    Top = 1
    Bottom = 2
    Middle = 3

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

@public
class AnnotationKind(Enum):
    """Keys of the SymbolAnnotations that do not show a parameter."""
    CellName = 'cellname' #: Name of the instantiated cell (value holds the name).
    InstanceName = 'instancename' #: Name of the SchemInstance (value is None, the name is only known in the schematic).

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

@public
class SchemErrorType(Enum):
    OverlappingTerminals = 'Overlapping terminals'
    MissingTerminalConnection = 'Missing terminal connection'
    IncorrectTerminalConnection = 'Incorrect terminal connection'
    GeometricShort = 'Geometric short'
    OverlappingWires = 'Overlapping wires'
    OverlappingSchemConnPoints = 'Overlapping connection points'
    IncorrectlyPlacedSchemConnPoint = 'Incorrectly placed connection point'
    UnconnectedPin = 'Unconnected pin'
    StrayPinsInPortmap = 'Stray pins in portmap'
    SchemConnPointOverlappingTerminal = 'Connection point overlapping terminal'
    TerminalMultipleConnections = 'Terminal with multiple connections'
    UnconnectedWiring = 'Unconnected wiring'
    StraySchemConnPoint = 'Stray connection point'
    MissingSchemConnPoint = 'Missing connection point'
    NetMissesWiring = 'Net misses wiring'
    OverlappingInstances = 'Overlapping instances'

    def __repr__(self):
        return f'{self.__class__.__name__}.{self.name}'

# Symbol
# ------

class MixinRenderable:
    """Mixin providing SVG rendering for Symbol and Schematic subgraphs."""
    __slots__ = ()

    def render(self, **kwargs) -> 'Renderer':
        from ...schematic.render import render
        return render(self, **kwargs)

    def _repr_svg_(self):
        return self.render().svg().decode('ascii'), {'isolated': False}

    def webdata_static(self):
        return self.render().webdata()


@public
class Symbol(MixinRenderable, SubgraphRoot):
    """
    A symbol of an individual cell.

    A symbol with a cell starts out with the default SymbolAnnotations:
    instance name, cell name (the class name of the cell) and one line per
    cell parameter (see Cell.annotation_params). Parameters left at their
    default are hidden (shown=False), unless the Parameter sets
    hide_default=False; schematics can still show them via an override.
    Symbols that want other annotations modify, remove or add to these, e.g.
    ``s.one(SymbolAnnotation.key_idx.query(AnnotationKind.CellName))`` or
    ``s.one(SymbolAnnotation.key_idx.query('w'))``.
    Construct with default_annotations=False to start without annotations.
    """
    view_builder = SymbolViewBuilder
    wire_id = WIRE_DOMAIN | 1
    outline = Attr(Rect4R, factory=coerce_tuple(Rect4R, 4))
    cell = LiveRef(Cell)
    #: Whether this is a box symbol (see place_pins). Annotation blocks of
    #: box symbols prefer the spot above the top left corner, those of drawn
    #: symbols the spot beside them (see :func:`ordec.schematic.place_annotations`).
    is_box = Attr(bool, default=False)

    def __new__(cls, default_annotations: bool = True, **kwargs):
        ret = super().__new__(cls, **kwargs)
        if default_annotations and ret.cell is not None:
            ret._add_default_annotations()
        return ret

    def portmap(self, **kwargs):
        def inserter_func(main, sgu, primary_nid):
            main_nid = main.set(symbol=self.subgraph).insert_into(sgu, primary_nid)
            for k, v in kwargs.items():
                SchemInstanceConn(ref=main_nid, here=v.nid, there=self[k].nid).insert_into(sgu, sgu.nid_generate())
            return main_nid
        return inserter_func

    def place_pins(self, hpadding=3, vpadding=3):
        """Makes this a box symbol, see :func:`ordec.schematic.symbol_place_pins`."""
        from ...schematic import symbol_place_pins
        symbol_place_pins(self, hpadding=hpadding, vpadding=vpadding)

    def _add_default_annotations(self):
        self % SymbolAnnotation(key=AnnotationKind.InstanceName)
        self % SymbolAnnotation(key=AnnotationKind.CellName, value=type(self.cell).__name__)
        for k, v, shown in self.cell.annotation_params():
            self % SymbolAnnotation(key=k, value=str(v), shown=shown)

@public
class Pin(Node):
    """Pins are single wire connections exposed through a symbol."""
    in_subgraphs = [Symbol]
    wire_id = WIRE_DOMAIN | 2

    pintype = Attr(PinType, default=PinType.Inout)
    pos     = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    #: Direction in which the pin points out of the symbol (the side its wire
    #: attaches). Mirroring has no visible effect on pins, so orient is
    #: stored unflipped.
    orient  = Attr(D4, default=D4.R0, factory=unflip)
    #: Whether the label is centered on the stub. Else, it is beside the
    #: stub, so that the wire passes by: above horizontal and left of
    #: vertical stubs. Centered labels suit stubs that do not continue into
    #: the drawing, e.g. of box symbols (see Symbol.place_pins). Sides and
    #: directions refer to the drawing, i.e. after the instance transform.
    center_label = Attr(bool, default=False)
    #: Whether the label of a vertical stub is rotated to run along it.
    #: False draws it horizontally, starting at the pin end towards the
    #: symbol, which reads better for short labels (e.g. 's', 'g', 'd').
    rotate_label = Attr(bool, default=True)
    #: Whether the pin name is drawn next to the pin. Hidden pin names still
    #: show in the detail view of the web UI.
    show_label = Attr(bool, default=True)
    show_arrow = Attr(bool, default=True) #: Whether the arrow indicating pintype is drawn at the pin.
    #: The supply the pin carries, None for a signal pin.
    supply = Attr(PinSupply)

    # Backwards compatibility: align was renamed to orient.
    def __new__(cls, align=None, **kwargs):
        if align is not None:
            kwargs['orient'] = align
        return super().__new__(cls, **kwargs)

    @property
    def align(self):
        return self.orient

    @align.setter
    def align(self, value):
        self.orient = value

@public
class SymbolPoly(GenericPolyR, MixinPolygonalChain):
    """A drawn polygonal chain in Symbol. For visual purposes only."""
    in_subgraphs = [Symbol]
    wire_id = WIRE_DOMAIN | 3

@public
class SymbolArc(Node):
    """A drawn circle or circular segment in Symbol. For visual purposes only."""
    in_subgraphs = [Symbol]
    wire_id = WIRE_DOMAIN | 4

    pos         = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2)) #: Center point
    radius      = Attr(R) #: Radius of the arc.
    angle_start = Attr(R, default=R(0)) #: Must be less than angle_end and between -1 and 1, with -1 representing -360° and 1 representing 360°.
    angle_end   = Attr(R, default=R(1)) #:Must be greater than angle_start and between -1 and 1, with -1 representing -360° and 1 representing 360°.
    
    def svg_path(arc) -> str:
        """
        Returns string representation of arc suitable for
        "d" attribute of SVG <path>.
        """
        def vec2r_on_circle(radius: R, angle: R) -> Vec2R:
            return Vec2R(
                x = radius * math.cos(2 * math.pi * angle),
                y = radius * math.sin(2 * math.pi * angle)
                )

        d = []
        x, y = arc.pos.tofloat()
        r = float(arc.radius)
        d.append(f"M{x} {y}")
        if arc.angle_start == 0 and arc.angle_end == 1:
            d.append(f"m{r} 0")
            d.append(f"a {r} {r} 0 0 0 {-2*r} 0")
            d.append(f"a {r} {r} 0 0 0 {2*r} 0")
        else:
            start = vec2r_on_circle(arc.radius, arc.angle_start)
            end = vec2r_on_circle(arc.radius, arc.angle_end)
            rel_end = end - start
            s_x, s_y = start.tofloat()
            e_dx, e_dy = rel_end.tofloat()

            large_arc_flag = int(arc.angle_end - arc.angle_start > R(1, 2))
            sweep_flag = 1
            d.append(f"m{s_x} {s_y}")
            d.append(f"a {r} {r} 0 {large_arc_flag} {sweep_flag} {e_dx} {e_dy}")
        return ' '.join(d)

@public
class SymbolAnnotationStack(Node):
    """
    Stack of SymbolAnnotations at a fixed position of a Symbol, typically
    inside its outline (e.g. the cell name inside a box symbol). The
    SymbolAnnotations referencing it are drawn as one line each. The text
    is never rotated; in rotated or mirrored instances, the alignment
    follows the instance transform, so that the stack stays on the same
    side of pos (e.g. inside a corner of the box).
    """
    in_subgraphs = [Symbol]
    wire_id = WIRE_DOMAIN | 17

    pos    = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    halign = Attr(HAlign, default=HAlign.Left) #: Left: the text extends right from pos; Right: left; Center: centered on pos.
    valign = Attr(VAlign, default=VAlign.Top) #: Top: the lines hang below pos; Bottom: they stack upwards.

@public
class SymbolAnnotation(Node):
    """
    One line of annotation text of a Symbol: the cell name, the instance
    name or a parameter, drawn as key=value. Besides cell parameters,
    parameter lines can show quantities derived from them, e.g. the nominal
    resistance of a resistor. Lines without ref form the annotation block,
    which the schematic places outside the symbol itself (see
    SchemInstance.annotation_pos). Lines are stacked in node order. Only
    lines with shown=True are drawn; a schematic can override this per
    instance with SchemAnnotationOverride.
    """
    in_subgraphs = [Symbol]
    wire_id = WIRE_DOMAIN | 18

    #: Fixed stack the line belongs to, None for the annotation block.
    ref   = LocalRef(SymbolAnnotationStack)
    #: What the line shows: an AnnotationKind, or the name of a parameter.
    key   = Attr(AnnotationKind|str, optional=False,
        typecheck_custom=lambda val: isinstance(val, (AnnotationKind, str)))
    value = Attr(str) #: Cell name or parameter value; None for AnnotationKind.InstanceName.
    shown = Attr(bool, default=True)

    ref_idx = Index(ref)
    key_idx = Index(key, unique=True)

# Schematic
# ---------

@public
class Schematic(MixinRenderable, SubgraphRoot):
    """A schematic of an individual cell."""
    view_builder = SchematicViewBuilder
    wire_id = WIRE_DOMAIN | 5
    symbol = SubgraphRef(Symbol)
    outline = Attr(Rect4R, factory=coerce_tuple(Rect4R, 4))
    cell = LiveRef(Cell)
    default_supply = LocalRef('Net', refcheck_custom=lambda val: issubclass(val, Net))
    default_ground = LocalRef('Net', refcheck_custom=lambda val: issubclass(val, Net))

    def webdata(self, viewnamer):
        """
        Adds to webdata_static the names of the schematics of the instances'
        cells (descend_view), by instance nid, where the view list offers
        them: the web UI opens these schematics (descend) under this name,
        and focuses a viewer of it instead of opening another one (see
        openViews in web/src/main.js). The schematics are not generated for
        this.
        """
        viewtype, data = self.webdata_static()
        descend_view = {}
        for inst in self.all(SchemInstance):
            cell = inst.symbol.cell
            viewgen = getattr(type(cell), 'schematic', None)
            name = viewnamer.viewgen_name(cell, viewgen)
            if name is not None:
                descend_view[inst.nid] = name
        data['descend_view'] = descend_view
        return viewtype, data

    def auto_wire(self):
        from ...schematic import auto_wire
        auto_wire(self)

    def place_ports(self):
        from ...schematic.helpers import schem_place_ports
        schem_place_ports(self)

    def place_unplaced_instances(self):
        from ...schematic.helpers import place_unplaced_instances
        place_unplaced_instances(self)

    def place_annotations(self):
        from ...schematic import place_annotations
        place_annotations(self)

    def check(self, add_conn_points=False, add_terminal_taps=False):
        from ...schematic import schem_check
        schem_check(self, add_conn_points=add_conn_points, add_terminal_taps=add_terminal_taps)

    def has_errors(self) -> bool:
        return any(True for _ in self.all(SchemErrorMarker))


class NegatedWireOperand:
    """Wrapper enabling the ``--`` pseudo-operator for schematic wiring.

    The ``--`` connection operator (e.g. ``inst.d -- vss``) is not a dedicated
    grammar rule but a combination of Python's subtraction and negation:
    ``a -- b`` is parsed as ``a.__sub__(b.__neg__())``.  Both operand orders
    are supported (pin -- net *and* net -- pin) so the operator is commutative.
    """
    __slots__ = ('wrapped',)
    def __init__(self, wrapped):
        self.wrapped = wrapped

    def __rsub__(self, other):
        # Supports net -- pin (i.e. net - (-pin))
        wire_op = getattr(self.wrapped, '__wire_op__', None)
        if wire_op is not None:
            return wire_op(other)
        return NotImplemented

@public
class Net(Node):
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 6
    pin = ExternalRef(Pin, of_subgraph=lambda c: c.root.symbol)
    auto_wire = Attr(bool, default=True) #: Controls whether the Net is auto-wired

    pin_idx = Index(pin)

    def __neg__(self):
        return NegatedWireOperand(self)

    @property
    def port(self):
        return self.root.one(SchemPort.ref_idx.query(self))

    @property
    def pos(self):
        return self.port.pos

    @pos.setter
    def pos(self, value):
        self.port.pos = value

    @property
    def orient(self):
        return self.port.orient

    @orient.setter
    def orient(self, value):
        self.port.orient = value

    # Backwards compatibility: align was renamed to orient.
    @property
    def align(self):
        return self.port.orient

    @align.setter
    def align(self, value):
        self.port.orient = value

@public
class SchemPort(Node):
    """
    Port of a Schematic, corresponding to a Pin of the schematic's Symbol.
    """
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 7

    ref = LocalRef(Net, optional=False)
    ref_idx = Index(ref, unique=True)
    pos = ConstrainableAttr(Vec2R, placeholder=Vec2LinearTerm,
        factory=coerce_tuple(Vec2R, 2))
    pos_idx = Index(pos)
    #: Direction in which the port arrow points, towards the wire; the label
    #: is on the far side. Stored unflipped, like Pin.orient.
    orient = Attr(D4, default=D4.R0, factory=unflip)

    # Backwards compatibility: align was renamed to orient.
    def __new__(cls, align=None, **kwargs):
        if align is not None:
            kwargs['orient'] = align
        return super().__new__(cls, **kwargs)

    @property
    def align(self):
        return self.orient

    @align.setter
    def align(self, value):
        self.orient = value

@public
class SchemWire(GenericPolyR, MixinPolygonalChain):
    """A drawn schematic wire representing an electrical connection."""
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 8

    ref = LocalRef(Net, optional=False)
    ref_idx = Index(ref)

class SchemInstanceSubcursor(tuple):
    """
    Cursor providing transformed access to Symbol contents from SchemInstance.
    Transforms Symbol-space coordinates (Vec2R, Rect4R) to Schematic-space
    based on the instance's position and orientation; directions (D4, e.g.
    Pin.orient) are composed with the instance's orientation.
    """
    def __repr__(self):
        return f"{type(self).__name__}{tuple.__repr__(self)}"

    def inst(self):
        """Returns the SchemInstance."""
        return tuple.__getitem__(self, 0)

    def node(self):
        """Returns the current symbol-space node."""
        return tuple.__getitem__(self, 1)

    def transform(self):
        """Returns the instance's loc_transform (TD4R or TD4LinearTerm)."""
        return self.inst().loc_transform()

    def __getitem__(self, key):
        """Support indexing into pin hierarchies (e.g., inst['d'][0].pos)."""
        return SchemInstanceSubcursor((self.inst(), self.node()[key]))

    def __neg__(self):
        return NegatedWireOperand(self)

    def __wire_op__(self, here):
        conn = self.inst() % SchemInstanceConn(here=here, there=self.node())
        return conn

    def __sub__(self, other):
        if isinstance(other, NegatedWireOperand):
            return self.__wire_op__(other.wrapped)
        return NotImplemented

    def __getattr__(self, name):
        inner_ret = getattr(self.node(), name)
        if isinstance(inner_ret, (Rect4R, Vec2R)):
            # Transform symbol-space coordinates to schematic-space
            # Returns Rect4LinearTerm/Vec2LinearTerm if inst.pos is None,
            # or Rect4R/Vec2R if inst.pos is defined
            return self.transform() * inner_ret
        elif isinstance(inner_ret, D4):
            # Directions rotate/mirror with the instance, like coordinates do.
            return self.inst().orient * inner_ret
        elif isinstance(inner_ret, Node):
            return SchemInstanceSubcursor((self.inst(), inner_ret))
        else:
            return inner_ret


@public
class SchemInstance(Node, MixinSourceLoc):
    """
    An instance of a Symbol in a Schematic (foundation for schematic hierarchy).
    """
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 9

    pos = ConstrainableAttr(Vec2R, placeholder=Vec2LinearTerm,
        factory=coerce_tuple(Vec2R, 2))
    #: Rotation and mirroring of the symbol, applied after it is moved to pos
    #: (see loc_transform).
    orient = Attr(D4, default=D4.R0)
    #: Position of the annotation block in schematic coordinates. Set by
    #: Schematic.place_annotations() in the viewgen pipeline unless the
    #: schematic sets it explicitly. If still None when rendering (e.g. in
    #: hand-built schematics that do not call place_annotations), the block
    #: hangs from the top right corner of the symbol outline, ignoring
    #: annotation_halign and annotation_wrap.
    annotation_pos = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    #: Side the block extends to from annotation_pos, in schematic
    #: coordinates (Left: it extends right of it). Only used together with
    #: annotation_pos; the block always hangs below it.
    annotation_halign = Attr(HAlign, default=HAlign.Left)
    #: Arrangement of the annotation block: consecutive SymbolAnnotations
    #: share a text row as long as it stays within annotation_wrap
    #: characters; 0 means one per row. Set together with annotation_pos:
    #: place_annotations() chooses flatter blocks where vertical space is
    #: scarce.
    annotation_wrap = Attr(int, default=0)
    #: None only while the instance is unresolved in its view context; must be
    #: resolved before the schematic is finalized (checked in postprocess
    #: and schem_check).
    symbol = SubgraphRef(Symbol)

    def __new__(cls, connect=None, orientation=None, **kwargs):
        # Backwards compatibility: orientation was renamed to orient.
        if orientation is not None:
            kwargs['orient'] = orientation
        main = super().__new__(cls, **kwargs)
        if connect is None:
            return main
        else:
            return FuncInserter(partial(connect, main))

    # Backwards compatibility: orientation was renamed to orient.
    @property
    def orientation(self):
        return self.orient

    @orientation.setter
    def orientation(self, value):
        self.orient = value

    def loc_transform(self):
        pos = self.pos
        if isinstance(pos, Vec2LinearTerm):
            return TD4LinearTerm(transl=pos, d4=self.orient)
        else:
            return pos.transl() * self.orient

    @property
    def params(self):
        return InstanceParams(self)

    def subcursor(self):
        if self.symbol is None:
            raise InstanceResolutionError(
                f"Instance {self.full_path_label()} has no symbol: it is "
                "not an unresolved instance of the active viewgen."
            )
        return SchemInstanceSubcursor((self, self.symbol))

    def __getitem__(self, name):
        if self.symbol is None and unresolved_instance_ctx(self) is not None:
            return SchemInstanceUnresolvedSubcursor((self, name))
        return self.subcursor()[name]

    def __getattr__(self, name):
        if self.symbol is None and unresolved_instance_ctx(self) is not None:
            return SchemInstanceUnresolvedSubcursor((self, name))
        try:
            return getattr(self.subcursor(), name)
        except InstanceResolutionError as e:
            # __getattr__ must raise AttributeError: hasattr() and IPython's
            # repr probing rely on it (see Node.__getattr__).
            raise AttributeError(*e.args) from None

    def conns(self):
        return self.subgraph.all(SchemInstanceConn.ref_idx.query(self))

@public
class SchemInstanceConn(Node):
    """Maps one Pin of a SchemInstance to a Net of its Schematic."""
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 10

    ref = LocalRef(SchemInstance, optional=False)
    ref_idx = Index(ref)

    here = LocalRef(Net, optional=False,
        factory=lambda v: v.ref if isinstance(v, SchemPort) else v)
    there = ExternalRef(Pin, of_subgraph=lambda c: c.ref.symbol, optional=False) # ExternalRef to Pin in SchemInstance.symbol

    ref_pin_idx = CombinedIndex([ref, there], unique=True)

@public
class SchemAnnotationOverride(Node):
    """Overrides the shown flag of one SymbolAnnotation for one SchemInstance."""
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 19

    ref = LocalRef(SchemInstance, optional=False)
    ref_idx = Index(ref)
    there = ExternalRef(SymbolAnnotation, of_subgraph=lambda c: c.ref.symbol, optional=False)
    ref_there_idx = CombinedIndex([ref, there], unique=True)
    shown = Attr(bool, optional=False)


class SchemInstanceUnresolvedSubcursor(tuple):
    """
    Cursor recording an access path into the future symbol of an unresolved
    instance (tuple layout: (instance, *path)). Wire ops record deferred
    connections in the view context. Any other attribute access requires
    the resolved symbol: it resolves the instance and replays the recorded
    path through the resolved subcursor.
    """
    def __repr__(self):
        return f"{type(self).__name__}{tuple.__repr__(self)}"

    def __eq__(self, other):
        return type(self) == type(other) and super().__eq__(other)

    @property
    def _inst(self):
        # tuple.__getitem__ to bypass the path-extending __getitem__ below
        return tuple.__getitem__(self, 0)

    @property
    def _path(self):
        return tuple.__getitem__(self, slice(1, None))

    def __getitem__(self, key):
        return SchemInstanceUnresolvedSubcursor(self + (key,))

    def __getattr__(self, name):
        return getattr(self._resolve_cursor(), name)

    def _resolve_cursor(self):
        """
        Resolves the instance (if still unresolved) and replays the recorded
        path through the resolved SchemInstanceSubcursor, so geometry values
        transform to schematic space as on resolved instances.
        """
        inst = self._inst
        ctx = unresolved_instance_ctx(inst)
        if ctx is not None:
            ctx.resolve_instance(inst)
        cursor = inst.subcursor()
        for step in self._path:
            if isinstance(step, int):
                cursor = cursor[step]
            else:
                cursor = getattr(cursor, step)
        return cursor

    def __neg__(self):
        return NegatedWireOperand(self)

    def __wire_op__(self, here):
        # A SchemPort operand is coerced to its Net by the factory of
        # SchemInstanceConn.here when the connection is created.
        inst = self._inst
        ctx = unresolved_instance_ctx(inst)
        if ctx is None:
            # The instance was resolved after this cursor was created;
            # connect through the resolved subcursor instead.
            return self._resolve_cursor().__wire_op__(here)
        ctx.record_unresolved_conn(inst, here, self._path)

    def __sub__(self, other):
        if isinstance(other, NegatedWireOperand):
            return self.__wire_op__(other.wrapped)
        return NotImplemented


@public
class SchemTapPoint(Node):
    """
    A schematic tap point for connecting points by label, typically visualized
    using the net's name.
    """
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 14

    ref = LocalRef(Net, optional=False)
    ref_idx = Index(ref)

    pos = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    pos_idx = Index(pos)
    #: Direction in which the tap glyph and its label extend away from pos,
    #: i.e. away from the wire. Stored unflipped, like Pin.orient.
    orient = Attr(D4, default=D4.R0, factory=unflip)

    # Backwards compatibility: align was renamed to orient.
    def __new__(cls, align=None, **kwargs):
        if align is not None:
            kwargs['orient'] = align
        return super().__new__(cls, **kwargs)

    @property
    def align(self):
        return self.orient

    @align.setter
    def align(self, value):
        self.orient = value

    def loc_transform(self):
        return self.pos.transl() * self.orient

@public
class SchemConnPoint(Node):
    """A schematic point to indicate a connection at a 3- or 4-way junction of wires."""
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 15
    ref = LocalRef(Net, optional=False)
    ref_idx = Index(ref)

    pos = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    pos_idx = Index(pos)

@public
class SchemErrorMarker(Node):
    """An error marker indicating a schematic check failure."""
    in_subgraphs = [Schematic]
    wire_id = WIRE_DOMAIN | 16
    ref = LocalRef(Schematic)
    pos = Attr(Vec2R, factory=coerce_tuple(Vec2R, 2))
    error_type = Attr(SchemErrorType)

# PolyVec2R vertex nodes (defined in .base) may appear in Symbol and Schematic
# subgraphs:
PolyVec2R.in_subgraphs.append(Symbol)
PolyVec2R.in_subgraphs.append(Schematic)
