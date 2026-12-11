# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import math
from public import public

from ..core import *
from ..schematic import spice_params
 
VT0 = 0.4
COMMON_ARGS = [
    'KP=2.0e-5', # Transconductance parameter
    'LAMBDA=0.0', # Channel length modulation parameter
    'PHI=0.6', # Surface potential
    'GAMMA=0.0', # Bulk threshold parameter
    'TOX=10e-9', # Gate oxide thickness (enables Cgs/Cgd)
    'CBD=10e-15', # Bulk-drain junction capacitance
    'CBS=10e-15', # Bulk-source junction capacitance
]

def setup_generic_mos(netlister):
    netlister.add('.model', 'nmosgeneric', 'NMOS', 'level=1', f'VTO={VT0}', *COMMON_ARGS)
    netlister.add('.model', 'pmosgeneric', 'PMOS', 'level=1', f'VTO={-VT0}', *COMMON_ARGS)

def setup_generic_mos_vacask(netlister):
    """The models of setup_generic_mos for VACASK: its SPICE level 1 MOSFET
    (sp_mos1) takes the same parameters, lowercase."""
    common_args = [arg.lower() for arg in COMMON_ARGS]
    netlister.require_load("spice/mos1.osdi")
    netlister.require_model('nmosgeneric', 'sp_mos1', 'type=1', f'vto={VT0}', *common_args)
    netlister.require_model('pmosgeneric', 'sp_mos1', 'type=-1', f'vto={-VT0}', *common_args)

class Mos(SimLeafCell):
    """
    Shared base class of Nmos and Pmos.
    """
    l = Parameter(R, default=R('1u'), hide_default=False)
    w = Parameter(R, default=R('1u'), hide_default=False)
    def ngspice_current_pins(self):
        return {"id": "d", "is": "s", "ig": "g", "ib": "b"}

    def ngspice_save_params(self):
        return ["gm", "gds", "vdsat"]

    def ngspice_netlist(self, netlister, inst):
        netlister.require_netlist_setup(setup_generic_mos)
        pins = [inst.symbol.d, inst.symbol.g, inst.symbol.s, inst.symbol.b]
        netlister.add(
            netlister.name_obj(inst, prefix="m"),
            netlister.portmap(inst, pins),
            self.model_name,
            *spice_params({
                'l': self.l,
                'w': self.w,
            }))

    def vacask_current_pins(self):
        # Output variables of sp_mos1 (positive into the terminal).
        return {"i_d": "d", "i_s": "s", "i_g": "g", "i_b": "b"}

    def vacask_save_params(self):
        return ["gm", "gds", "vdsat"]

    def vacask_netlist(self, netlister, inst):
        netlister.require_netlist_setup(setup_generic_mos_vacask)
        pins = [inst.symbol.d, inst.symbol.g, inst.symbol.s, inst.symbol.b]
        netlister.add(
            netlister.name_obj(inst, prefix="m"),
            netlister.terminals(inst, pins),
            self.model_name,
            *spice_params({
                'l': self.l,
                'w': self.w,
            }))

@public
class Nmos(Mos):
    """
    Generic NMOS transistor (level 1 model).

    ``l`` and ``w`` default to 1u, against ORDeC's convention that a parameter
    without a sensible default value should have none. To make it easier to
    get started and simplify examples, tests and docs, this cell is an
    exception.
    """
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.g = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West, show_arrow=False, show_label=False, rotate_label=False)
        s.s = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.d = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)
        s.b = Pin(pos=Vec2R(4, 2), pintype=PinType.In, orient=East, show_arrow=False, show_label=False, rotate_label=False)
        
        s % SymbolPoly(vertices=[Vec2R(2, 0), Vec2R(2, 1.25), Vec2R(1.3, 1.25), Vec2R(1.3, 2.75), Vec2R(2, 2.75), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(1, 1.25), Vec2R(1, 2.75)])
        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1, 2)])
        s % SymbolPoly(vertices=[Vec2R(4, 2), Vec2R(1.3, 2)])
        s % SymbolPoly(vertices=[Vec2R(1.7, 1.8), Vec2R(1.3, 2), Vec2R(1.7, 2.2)])
        s % SymbolPoly(vertices=[Vec2R(1.6, 1.05), Vec2R(2, 1.25), Vec2R(1.6, 1.45)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    model_name = "nmosgeneric"    

@public
class Pmos(Mos):
    """
    Generic PMOS transistor (level 1 model).

    ``l`` and ``w`` default to 1u, against ORDeC's convention that a parameter
    without a sensible default value should have none. To make it easier to
    get started and simplify examples, tests and docs, this cell is an
    exception.
    """
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.g = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West, show_arrow=False, show_label=False, rotate_label=False)
        s.d = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South, show_arrow=False, show_label=False, rotate_label=False)
        s.s = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North, show_arrow=False, show_label=False, rotate_label=False)
        s.b = Pin(pos=Vec2R(4, 2), pintype=PinType.In, orient=East, show_arrow=False, show_label=False, rotate_label=False)
        
        s % SymbolPoly(vertices=[Vec2R(2, 0), Vec2R(2, 1.25), Vec2R(1.3, 1.25), Vec2R(1.3, 2.75), Vec2R(2, 2.75), Vec2R(2, 4)])
        s % SymbolPoly(vertices=[Vec2R(1, 1.25), Vec2R(1, 2.75)])
        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1, 2)])
        s % SymbolPoly(vertices=[Vec2R(4, 2), Vec2R(1.3, 2)])
        s % SymbolPoly(vertices=[Vec2R(1.7, 2.55), Vec2R(1.3, 2.75), Vec2R(1.7, 2.95)])
        s % SymbolPoly(vertices=[Vec2R(1.6, 1.8), Vec2R(2, 2), Vec2R(1.6, 2.2)])

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    model_name = "pmosgeneric"

@public
class Inv(Cell):
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.vdd = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North)
        s.vss = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South)
        s.a = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West)
        s.y = Pin(pos=Vec2R(4, 2), pintype=PinType.Out, orient=East)

        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1, 2)])
        s % SymbolPoly(vertices=[Vec2R(3.25, 2), Vec2R(4, 2)])
        s % SymbolPoly(vertices=[Vec2R(1, 1), Vec2R(1, 3), Vec2R(2.75, 2), Vec2R(1, 1)])
        s % SymbolArc(pos=Vec2R(3, 2), radius=R(0.25))

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)
        return s

    @viewgen_noctx
    def schematic(self) -> Schematic:
        s = Schematic(cell=self, symbol=self.symbol)

        s.a = Net(pin=self.symbol.a)
        s.y = Net(pin=self.symbol.y)
        s.vdd = Net(pin=self.symbol.vdd)
        s.vss = Net(pin=self.symbol.vss)

        nmos = Nmos(w="500n", l="250n").symbol
        pmos = Pmos(w="500n", l="250n").symbol

        s.pd = SchemInstance(nmos.portmap(s=s.vss, b=s.vss, g=s.a, d=s.y), pos=Vec2R(3, 2))
        s.pu = SchemInstance(pmos.portmap(s=s.vdd, b=s.vdd, g=s.a, d=s.y), pos=Vec2R(3, 8))

        s.vdd % SchemPort(pos=Vec2R(2, 13), orient=East)
        s.vss % SchemPort(pos=Vec2R(2, 1), orient=East)
        s.a % SchemPort(pos=Vec2R(1, 7), orient=East)
        s.y % SchemPort(pos=Vec2R(9, 7), orient=West)
        
        s.vss % SchemWire([Vec2R(2, 1), Vec2R(5, 1), Vec2R(8, 1), Vec2R(8, 4), Vec2R(7, 4)])
        s.vss % SchemWire([Vec2R(5, 1), s.pd.pos + nmos.s.pos])
        s.vdd % SchemWire([Vec2R(2, 13), Vec2R(5, 13), Vec2R(8, 13), Vec2R(8, 10), Vec2R(7, 10)])
        s.vdd % SchemWire([Vec2R(5, 13), s.pu.pos + pmos.s.pos])
        s.a % SchemWire([Vec2R(3, 4), Vec2R(2, 4), Vec2R(2, 7), Vec2R(2, 10), Vec2R(3, 10)])
        s.a % SchemWire([Vec2R(1, 7), Vec2R(2, 7)])
        s.y % SchemWire([Vec2R(5, 6), Vec2R(5, 7), Vec2R(5, 8)])
        s.y % SchemWire([Vec2R(5, 7), Vec2R(9, 7)])

        s.outline = Rect4R(lx=0, ly=1, ux=10, uy=13)

        s.check(add_conn_points=True)
        s.place_annotations()
        return s

@public
class Ringosc(Cell):
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.vdd = Pin(pintype=PinType.Inout, orient=North)
        s.vss = Pin(pintype=PinType.Inout, orient=South)
        s.y = Pin(pintype=PinType.Out, orient=East)

        s.place_pins(vpadding=2, hpadding=2)
        return s

    @viewgen_noctx
    def schematic(self) -> Schematic:
        s = Schematic(cell=self, symbol=self.symbol)

        s.y0 = Net()
        s.y1 = Net()
        s.y2 = Net(pin=self.symbol.y)
        s.vdd = Net(pin=self.symbol.vdd)
        s.vss = Net(pin=self.symbol.vss)

        inv = Inv().symbol
        s.i0 = SchemInstance(inv.portmap(vdd=s.vdd, vss=s.vss, a=s.y2, y=s.y0), pos=Vec2R(4, 2))
        s.i1 = SchemInstance(inv.portmap(vdd=s.vdd, vss=s.vss, a=s.y0, y=s.y1), pos=Vec2R(10, 2))
        s.i2 = SchemInstance(inv.portmap(vdd=s.vdd, vss=s.vss, a=s.y1, y=s.y2), pos=Vec2R(16, 2))
        s.vdd % SchemPort(pos=Vec2R(2, 7), orient=East)
        s.vss % SchemPort(pos=Vec2R(2, 1), orient=East)
        s.y2 % SchemPort(pos=Vec2R(22, 4), orient=West)
        
        s.outline = Rect4R(lx=0, ly=0, ux=24, uy=8)

        s.y0 % SchemWire(vertices=[s.i0.pos+inv.y.pos, s.i1.pos+inv.a.pos])
        s.y1 % SchemWire(vertices=[s.i1.pos+inv.y.pos, s.i2.pos+inv.a.pos])
        s.y2 % SchemWire(vertices=[s.i2.pos+inv.y.pos, Vec2R(21, 4), Vec2R(22, 4)])
        s.y2 % SchemWire(vertices=[Vec2R(21, 4), Vec2R(21, 8), Vec2R(3, 8), Vec2R(3, 4), s.i0.pos+inv.a.pos])

        s.vss % SchemWire(vertices=[Vec2R(2, 1), Vec2R(6, 1), Vec2R(12, 1), Vec2R(18, 1), Vec2R(18, 2)])
        s.vss % SchemWire(vertices=[Vec2R(6, 1), Vec2R(6, 2)])
        s.vss % SchemWire(vertices=[Vec2R(12, 1), Vec2R(12, 2)])

        s.vdd % SchemWire(vertices=[Vec2R(2, 7), Vec2R(6, 7), Vec2R(12, 7), Vec2R(18, 7), Vec2R(18, 6)])
        s.vdd % SchemWire(vertices=[Vec2R(6, 7), Vec2R(6, 6)])
        s.vdd % SchemWire(vertices=[Vec2R(12, 7), Vec2R(12, 6)])

        s.check(add_conn_points=True)
        s.place_annotations()
        return s

@public
class And2(Cell):
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.vdd = Pin(pos=Vec2R(2.5, 5), pintype=PinType.Inout, orient=North)
        s.vss = Pin(pos=Vec2R(2.5, 0), pintype=PinType.Inout, orient=South)
        s.a = Pin(pos=Vec2R(0, 3), pintype=PinType.In, orient=West)
        s.b = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West)
        s.y = Pin(pos=Vec2R(5, 2.5), pintype=PinType.Out, orient=East)

        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1, 2)])
        s % SymbolPoly(vertices=[Vec2R(0, 3), Vec2R(1, 3)])
        s % SymbolPoly(vertices=[Vec2R(4, 2.5), Vec2R(5, 2.5)])
        s % SymbolPoly(vertices=[Vec2R(2.75, 1.25), Vec2R(1, 1.25), Vec2R(1, 3.75), Vec2R(2.75, 3.75)])
        s % SymbolArc(pos=Vec2R(2.75, 2.5), radius=R(1.25), angle_start=R(-0.25), angle_end=R(0.25))
        s.outline = Rect4R(lx=0, ly=0, ux=5, uy=5)

        return s

@public
class Or2(Cell):
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        s.vdd = Pin(pos=Vec2R(2.5, 5), pintype=PinType.Inout, orient=North)
        s.vss = Pin(pos=Vec2R(2.5, 0), pintype=PinType.Inout, orient=South)
        s.a = Pin(pos=Vec2R(0, 3), pintype=PinType.In, orient=West)
        s.b = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West)
        s.y = Pin(pos=Vec2R(5, 2.5), pintype=PinType.Out, orient=East)

        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1.3, 2)])
        s % SymbolPoly(vertices=[Vec2R(0, 3), Vec2R(1.3, 3)])
        s % SymbolPoly(vertices=[Vec2R(4, 2.5), Vec2R(5, 2.5)])
        s % SymbolPoly(vertices=[Vec2R(1, 3.75), Vec2R(1.95, 3.75)])
        s % SymbolPoly(vertices=[Vec2R(1, 1.25), Vec2R(1.95, 1.25)])
        # The arcs end where the lines do and meet at the tip (4.06, 2.5),
        # so that they enclose an area (see symbol_areas in render.py): the
        # angles (in turns) follow from these end points.
        back = math.asin(1.25/2.4) / (2*math.pi)
        tip = math.asin(1.15/2.4) / (2*math.pi)
        s % SymbolArc(pos=Vec2R(1 - 2.4*math.cos(2*math.pi*back), 2.5), radius=R(2.4), angle_start=R(-back), angle_end=R(back))
        s % SymbolArc(pos=Vec2R(1.95, 1.35), radius=R(2.4), angle_start=R(tip), angle_end=R(0.25))
        s % SymbolArc(pos=Vec2R(1.95, 3.65), radius=R(2.4), angle_start=R(-0.25), angle_end=R(-tip))
        s.outline = Rect4R(lx=0, ly=0, ux=5, uy=5)

        return s
