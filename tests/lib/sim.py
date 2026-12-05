# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import cmath
import math

import pytest

from ordec.core import *
from ordec.sim import Simulator

from ordec.lib.generic_mos import Nmos, Inv
from ordec.lib import Gnd, NoConn, Res, Vdc, Idc, Cap, Ind, Vsin, Ipwl, Ipulse, Isin, Vpulse, Vpwl
from ordec.lib import Vcvs, Vccs, Ccvs, Cccs, Iexpr
from ordec.lib import sky130, ihp130

class ResdivFlatTb(Cell):
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)

        s.vdd = Net()
        s.vss = Net()
        s.vdd_ac = Net()
        s.a = Net()
        s.b = Net()

        sym_vdc = Vdc(dc=1).symbol
        sym_vac = Vdc(ac_mag=1).symbol
        sym_gnd = Gnd().symbol
        sym_res = Res(r=100).symbol

        s.I0 = SchemInstance(sym_gnd.portmap(p=s.vss), pos=Vec2R(5, 0))
        s.I1 = SchemInstance(sym_vdc.portmap(n=s.vss, p=s.vdd_ac), pos=Vec2R(0, 6))
        s.I1_ac = SchemInstance(sym_vac.portmap(n=s.vdd_ac, p=s.vdd), pos=Vec2R(0, 12))
        s.I2 = SchemInstance(sym_res.portmap(n=s.vss, p=s.a), pos=Vec2R(5, 6))
        s.I3 = SchemInstance(sym_res.portmap(n=s.a, p=s.b), pos=Vec2R(5, 11))
        s.I4 = SchemInstance(sym_res.portmap(n=s.b, p=s.vdd), pos=Vec2R(5, 16))

        s.vss % SchemWire(vertices=[Vec2R(7, 4), Vec2R(7, 5), Vec2R(7, 6)])
        s.vss % SchemWire(vertices=[Vec2R(2, 6), Vec2R(2, 5), Vec2R(7, 5)])
        s.vdd_ac % SchemWire(vertices=[Vec2R(2, 10), Vec2R(2, 12)])
        s.vdd % SchemWire(
            vertices=[Vec2R(2, 16), Vec2R(2, 21), Vec2R(7, 21), Vec2R(7, 20)]
        )
        s.a % SchemWire(vertices=[Vec2R(7, 10), Vec2R(7, 11)])
        s.b % SchemWire(vertices=[Vec2R(7, 15), Vec2R(7, 16)])

        s.outline = Rect4R(lx=0, ly=0, ux=9, uy=21)

        s.check(add_conn_points=True)

        return s

    @viewgen_noctx
    def sim_op(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).op()
        return s

class ResdivHier2(Cell):
    r = Parameter(R)

    @viewgen_noctx
    def symbol(self):
        s = Symbol(cell=self)

        s.t = Pin(pintype=PinType.Inout, orient=North)
        s.r = Pin(pintype=PinType.Inout, orient=East)
        s.b = Pin(pintype=PinType.Inout, orient=South)
        s.place_pins(vpadding=2, hpadding=2)

        return s

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self, symbol=self.symbol)

        s.t = Net(pin=self.symbol.t)
        s.r = Net(pin=self.symbol.r)
        s.b = Net(pin=self.symbol.b)
        s.m = Net()

        s.t % SchemPort(pos=Vec2R(2, 12), orient=South)
        s.r % SchemPort(pos=Vec2R(10, 6), orient=West)
        s.b % SchemPort(pos=Vec2R(2, 0), orient=North)

        sym_res = Res(r=self.r).symbol

        s.I0 = SchemInstance(sym_res.portmap(n=s.b, p=s.m), pos=Vec2R(0, 1))
        s.I1 = SchemInstance(sym_res.portmap(n=s.m, p=s.t), pos=Vec2R(0, 7))
        s.I2 = SchemInstance(sym_res.portmap(n=s.r, p=s.m), pos=Vec2R(9, 4),
            orient=R90)

        s.outline = Rect4R(lx=0, ly=0, ux=10, uy=12)

        s.t % SchemWire(vertices=[Vec2R(2, 12), Vec2R(2, 11)])
        s.b % SchemWire(vertices=[Vec2R(2, 0), Vec2R(2, 1)])
        s.m % SchemWire(vertices=[Vec2R(2, 5), Vec2R(2, 6), Vec2R(2, 7)])
        s.m % SchemWire(vertices=[Vec2R(2, 6), Vec2R(5, 6)])
        s.r % SchemWire(vertices=[Vec2R(9, 6), Vec2R(10, 6)])

        s.check(add_conn_points=True)
        return s


class ResdivHier1(Cell):
    @viewgen_noctx
    def symbol(self):
        s = Symbol(cell=self)

        # Use paths to test path hierarchy handling:
        s.inputs = PathNode()
        s.outputs = PathNode()

        s.inputs.t = Pin(pintype=PinType.Inout, orient=North)
        s.outputs.r = Pin(pintype=PinType.Inout, orient=East)
        s.inputs.b = Pin(pintype=PinType.Inout, orient=South)
        s.place_pins(vpadding=2, hpadding=2)

        return s

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self, symbol=self.symbol)

        s.t = Net(pin=self.symbol.inputs.t)
        s.r = Net(pin=self.symbol.outputs.r)
        s.b = Net(pin=self.symbol.inputs.b)

        # Use paths to test path hierarchy handling:
        s.sub = PathNode()
        s.sub2 = PathNode()
        s.sub.subsub = PathNode()

        s.tr = Net()
        s.br = Net()
        s.sub.subsub.m = Net()

        s.t % SchemPort(pos=Vec2R(7, 11), orient=South)
        s.r % SchemPort(pos=Vec2R(15, 5), orient=West)
        s.b % SchemPort(pos=Vec2R(7, -1), orient=North)

        sym_1 = ResdivHier2(r=100).symbol
        sym_2 = ResdivHier2(r=200).symbol

        # s % SchemInstance(pos=Vec2R(5, 0), ref=sym_1, portmap={sym_1.t: s.m, sym_1.b:s.gnd, sym_1.r:s.br})
        
        s.I0 = SchemInstance(sym_1.portmap(t=s.sub.subsub.m, b=s.b, r=s.br), pos=Vec2R(5, 0))
        s.I1 = SchemInstance(sym_2.portmap(t=s.t, b=s.sub.subsub.m, r=s.tr), pos=Vec2R(5, 6))
        s.sub2.I2 = SchemInstance(sym_1.portmap(t=s.tr, b=s.br, r=s.r), pos=Vec2R(10, 3))

        s.outline = Rect4R(lx=5, ly=-1, ux=15, uy=12)

        s.b % SchemWire(vertices=[Vec2R(7, -1), Vec2R(7, 0)])
        s.sub.subsub.m % SchemWire(vertices=[Vec2R(7, 4), Vec2R(7, 6)])
        s.t % SchemWire(vertices=[Vec2R(7, 10), Vec2R(7, 11)])
        s.tr % SchemWire(vertices=[Vec2R(9, 8), Vec2R(12, 8), Vec2R(12, 7)])
        s.br % SchemWire(vertices=[Vec2R(9, 2), Vec2R(12, 2), Vec2R(12, 3)])
        s.r % SchemWire(vertices=[Vec2R(14, 5), Vec2R(15, 5)])

        s.check(add_conn_points=True)
        return s


class ResdivHierTb(Cell):
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)

        s.t = Net()
        s.t_ac = Net()
        s.r = Net()
        s.gnd = Net()

        hier1sym = ResdivHier1().symbol
        # Cannot use portmap() here, as the symbol has hierarchical pin paths.
        s.I0 = SchemInstance(symbol=hier1sym, pos=Vec2R(5, 0))
        s.I0 % SchemInstanceConn(here=s.t,   there=hier1sym.inputs.t)
        s.I0 % SchemInstanceConn(here=s.gnd, there=hier1sym.inputs.b)
        s.I0 % SchemInstanceConn(here=s.r,   there=hier1sym.outputs.r)

        s.I1 = SchemInstance(NoConn().symbol.portmap(a=s.r), pos=Vec2R(10, 0))
        s.I2 = SchemInstance(
            Vdc(dc=1).symbol.portmap(n=s.gnd, p=s.t_ac), pos=Vec2R(0, 0)
        )
        s.I2_ac = SchemInstance(
            Vdc(ac_mag=1).symbol.portmap(n=s.t_ac, p=s.t), pos=Vec2R(0, 6)
        )
        s.I3 = SchemInstance(Gnd().symbol.portmap(p=s.gnd), pos=Vec2R(0, -6))

        s.outline = Rect4R(lx=0, ly=-6, ux=14, uy=10)

        s.gnd % SchemWire(vertices=[Vec2R(2, -2), Vec2R(2, -1), Vec2R(2, 0)])
        s.gnd % SchemWire(vertices=[Vec2R(2, -1), Vec2R(7, -1), Vec2R(7, 0)])
        s.t_ac % SchemWire(vertices=[Vec2R(2, 4), Vec2R(2, 6)])
        s.t % SchemWire(vertices=[Vec2R(2, 10), Vec2R(2, 9), Vec2R(7, 9), Vec2R(7, 5), Vec2R(7, 4)])
        s.r % SchemWire(vertices=[Vec2R(9, 2), Vec2R(10, 2)])

        s.check(add_conn_points=True)
        return s

    @viewgen_noctx
    def sim_op(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).op()
        return s

class NmosSourceFollowerTb(Cell):
    """Nmos (generic_mos) source follower with optional parameter vin."""

    vin = Parameter(R, optional=True, default=2)

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)

        s.vdd = Net()
        s.i = Net()
        s.i_ac = Net()
        s.o = Net()
        s.vss = Net()
        vin = self.vin

        s.I0 = SchemInstance(
            Nmos(w="5u", l="1u").symbol.portmap(d=s.vdd, s=s.o, g=s.i, b=s.vss),
            pos=Vec2R(11, 12),
        )

        s.I1 = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(11, 0))
        s.I2 = SchemInstance(
            Vdc(dc=5).symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 6)
        )
        s.I3 = SchemInstance(
            Vdc(dc=vin).symbol.portmap(n=s.vss, p=s.i_ac), pos=Vec2R(5, 6)
        )
        s.I3_ac = SchemInstance(
            Vdc(ac_mag=1).symbol.portmap(n=s.i_ac, p=s.i), pos=Vec2R(5, 12)
        )
        s.I4 = SchemInstance(
            Idc(dc="5u").symbol.portmap(n=s.vss, p=s.o), pos=Vec2R(11, 6)
        )

        s.outline = Rect4R(lx=0, ly=0, ux=16, uy=22)

        s.check(add_conn_points=True, add_terminal_taps=True)

        return s

    @viewgen_noctx
    def sim_op(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).op(save_params=True)
        return s

class InvTb(Cell):

    def add_inv_instance(self, s) -> R:
        """Add an inverter instance (i_inv) to the schematic.

        Returns:
            Supply voltage for the inverter.
        """
        sym_inv = Inv().symbol
        s.i_inv = SchemInstance(
            sym_inv.portmap(vdd=s.vdd, vss=s.vss, a=s.i, y=s.o), pos=Vec2R(11, 9)
        )
        return R(5)

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)

        s.vdd = Net()
        s.i = Net()
        s.i_ac = Net()
        s.o = Net()
        s.vss = Net()

        vdd = self.add_inv_instance(s)

        s.i_nc = SchemInstance(NoConn().symbol.portmap(a=s.o), pos=Vec2R(16, 9))
        s.i_gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(11, 0))
        s.i_vdd = SchemInstance(
            Vdc(dc=vdd).symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 6)
        )
        s.i_in = SchemInstance(
            Vdc(dc=0).symbol.portmap(n=s.vss, p=s.i_ac), pos=Vec2R(5, 6)
        )
        s.i_in_ac = SchemInstance(
            Vdc(ac_mag=1).symbol.portmap(n=s.i_ac, p=s.i), pos=Vec2R(5, 12)
        )

        s.outline = Rect4R(lx=0, ly=0, ux=20, uy=14)

        s.check(add_conn_points=True, add_terminal_taps=True)

        return s

    @viewgen_noctx
    def sim_dc(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).dc_sweep(
            self.schematic.i_in,
            R(0),
            R(self.schematic.i_vdd.symbol.cell.dc),
            251,
        )
        return s

    @viewgen_noctx
    def sim_op(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).op(save_params=True)
        return s

class InvSkyTb(InvTb):

    def add_inv_instance(self, s):
        sym_inv = sky130.Inv().symbol
        s.i_inv = SchemInstance(
            sym_inv.portmap(vdd=s.vdd, vss=s.vss, a=s.i, y=s.o), pos=Vec2R(11, 9)
        )
        return R(5)

class IhpInv(Cell):
    @viewgen_noctx
    def symbol(self) -> Symbol:
        s = Symbol(cell=self)

        # Define pins for the inverter
        s.vdd = Pin(pos=Vec2R(2, 4), pintype=PinType.Inout, orient=North)
        s.vss = Pin(pos=Vec2R(2, 0), pintype=PinType.Inout, orient=South)
        s.a = Pin(pos=Vec2R(0, 2), pintype=PinType.In, orient=West)
        s.y = Pin(pos=Vec2R(4, 2), pintype=PinType.Out, orient=East)

        # Draw the inverter symbol
        s % SymbolPoly(vertices=[Vec2R(0, 2), Vec2R(1, 2)])  # Input line
        s % SymbolPoly(vertices=[Vec2R(3.25, 2), Vec2R(4, 2)])  # Output line
        s % SymbolPoly(vertices=[Vec2R(1, 1), Vec2R(1, 3), Vec2R(2.75, 2), Vec2R(1, 1)])  # Triangle
        s % SymbolArc(pos=Vec2R(3, 2), radius=R(0.25))  # Output bubble

        s.outline = Rect4R(lx=0, ly=0, ux=4, uy=4)

        return s

    @viewgen_noctx
    def schematic(self) -> Schematic:
        s = Schematic(cell=self, symbol=self.symbol)
        s.a = Net(pin=self.symbol.a)
        s.y = Net(pin=self.symbol.y)
        s.vdd = Net(pin=self.symbol.vdd)
        s.vss = Net(pin=self.symbol.vss)

        # IHP130 specific parameters - using values from the old code
        nmos_params = {
            "l": "0.13u",
            "w": "0.495u",
            "m": 1,
            "ng": 1,
        }
        nmos = ihp130.Nmos(**nmos_params).symbol

        pmos_params = {
            "l": "0.13u",
            "w": "0.99u",
            "m": 1,
            "ng": 1,
        }
        pmos = ihp130.Pmos(**pmos_params).symbol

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
        return s


class InvIhpTb(InvTb):

    def add_inv_instance(self, s):
        sym_inv = IhpInv().symbol
        s.i_inv = SchemInstance(
            sym_inv.portmap(vdd=s.vdd, vss=s.vss, a=s.i, y=s.o), pos=Vec2R(11, 9)
        )
        return R(5)

class AcRC(Cell):
    """RC lowpass driven by the idiomatic AC stimulus: a Vdc with ac_mag."""
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.inp = Net()
        s.out = Net()

        res = Res(r=100).symbol
        cap = Cap(c="100n").symbol

        vsrc = Vdc(ac_mag=1).symbol

        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(6, -1))
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.inp), pos=Vec2R(0, 5))
        s.res = SchemInstance(res.portmap(n=s.out, p=s.inp), pos=Vec2R(10, 8), orient=West)
        s.cap = SchemInstance(cap.portmap(n=s.vss, p=s.out), pos=Vec2R(12, 5))

        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s

    @viewgen_noctx
    def sim_ac(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).ac('dec', '10', '1', '1G')
        return s

    def expected_out(self, freqs):
        """Analytic response of out at the given frequencies."""
        r = float(self.schematic.res.symbol.cell.r)
        c = float(self.schematic.cap.symbol.cell.c)
        return [1.0 / (1.0 + 1j * 2.0 * math.pi * f * r * c) for f in freqs]


class SineRL(Cell):
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.inp = Net()
        s.out = Net()

        ind = Ind(l="10m").symbol
        res = Res(r=100).symbol

        # Vsin with ac_mag/ac_phase covers the sine source's AC parameters in
        # the AC analysis tests (AcRC covers the Vdc-based AC stimulus).
        vsrc = Vsin(
            amplitude=1, freq=1, ac_mag=1, ac_phase=45,
        ).symbol

        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(6, -1))
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.inp), pos=Vec2R(0, 5))
        s.res = SchemInstance(res.portmap(n=s.out, p=s.inp), pos=Vec2R(10, 8), orient=West)
        s.ind = SchemInstance(ind.portmap(n=s.vss, p=s.out), pos=Vec2R(12, 5))

        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s

    @viewgen_noctx
    def sim_ac(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).ac('dec', '10', '1', '1G')
        return s

    def expected_out(self, freqs):
        """Analytic response of out at the given frequencies."""
        src = self.schematic.vsrc.symbol.cell
        r = float(self.schematic.res.symbol.cell.r)
        l = float(self.schematic.ind.symbol.cell.l)
        stimulus = float(src.ac_mag) * cmath.exp(1j * math.radians(float(src.ac_phase)))
        return [stimulus * 1j * 2.0 * math.pi * f * l / (r + 1j * 2.0 * math.pi * f * l) for f in freqs]


class PulsedRC(Cell):
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.inp = Net()
        s.out = Net()

        res = Res(r=100).symbol
        cap = Cap(c="100n").symbol

        vsrc = Vpulse(
            initial_value=0,
            pulsed_value=1,
            rise_time="10u",
            fall_time="10u",
            pulse_width="15u",
            period="50u",
        ).symbol

        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(6, -1))
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.inp), pos=Vec2R(0, 5))
        s.res = SchemInstance(res.portmap(n=s.out, p=s.inp), pos=Vec2R(10, 8), orient=West)
        s.cap = SchemInstance(cap.portmap(n=s.vss, p=s.out), pos=Vec2R(12, 5))

        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s

    @viewgen_noctx
    def sim_tran(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).tran("5u", "250u")
        return s

class SourceTb(Cell):
    demo_pwl_points = (
        (R("0u"), 0),
        (R("35u"), 1),
        (R("90u"), 0),
        (R("120u"), 0.5),
        (R("210u"), 0),
        (R("250u"), 1),
    )

    def add_source_instance(self, s: Schematic):
        raise NotImplementedError

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.out = Net()

        res = Res(r="1k").symbol

        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(6, -1))
        self.add_source_instance(s)
        s.res = SchemInstance(res.portmap(n=s.vss, p=s.out), pos=Vec2R(12, 5))

        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s

    @viewgen_noctx
    def sim_tran(self):
        s = SimHierarchy.from_schematic(self.schematic)
        Simulator(s).tran("5u", "250u")
        return s


class VpwlTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        vsrc = Vpwl(pwl=self.demo_pwl_points).symbol
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.out), pos=Vec2R(0, 5))


class IpwlTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        isrc = Ipwl(pwl=self.demo_pwl_points).symbol
        # Source oriented so positive Ipwl values produce positive resistor current.
        s.isrc = SchemInstance(isrc.portmap(p=s.vss, n=s.out), pos=Vec2R(0, 5))


class VpulseTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        vsrc = Vpulse(
            initial_value=0,
            pulsed_value=1,
            delay_time=0,
            rise_time="10u",
            fall_time="10u",
            pulse_width="15u",
            period="50u",
        ).symbol
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.out), pos=Vec2R(0, 5))


class IpulseTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        isrc = Ipulse(
            initial_value=0,
            pulsed_value="1m",
            delay_time=0,
            rise_time="10u",
            fall_time="10u",
            pulse_width="15u",
            period="50u",
        ).symbol
        # Source oriented so positive Ipulse values produce positive resistor current.
        s.isrc = SchemInstance(isrc.portmap(p=s.vss, n=s.out), pos=Vec2R(0, 5))


class VsinTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        vsrc = Vsin(
            dc=0.2,
            amplitude=0.8,
            freq="20k",
        ).symbol
        s.vsrc = SchemInstance(vsrc.portmap(n=s.vss, p=s.out), pos=Vec2R(0, 5))


class IsinTb(SourceTb):
    def add_source_instance(self, s: Schematic):
        isrc = Isin(
            dc="0.5m",
            amplitude="0.5m",
            freq="20k",
        ).symbol
        # Source oriented so positive Isin values produce positive resistor current.
        s.isrc = SchemInstance(isrc.portmap(p=s.vss, n=s.out), pos=Vec2R(0, 5))


class DependentSourceTb(Cell):
    """
    All four dependent sources, each driving a 1k load. The voltage-controlled
    ones see V(a) = 1 V, the current-controlled ones sit in series in the
    1 mA branch a -> r_ctrl -> c -> ccvs -> d -> cccs -> vss.
    """
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        for name in ["vss", "a", "c", "d", "o1", "o2", "o3", "o4"]:
            s[name] = Net()

        load = Res(r="1k").symbol
        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -5))
        s.vin = SchemInstance(Vdc(dc=1).symbol.portmap(p=s.a, n=s.vss), pos=Vec2R(0, 0))
        s.r_ctrl = SchemInstance(load.portmap(p=s.a, n=s.c), pos=Vec2R(0, 5))
        s.vcvs = SchemInstance(Vcvs(gain=2).symbol.portmap(p=s.o1, n=s.vss, cp=s.a, cn=s.vss), pos=Vec2R(5, 0))
        s.vccs = SchemInstance(Vccs(gain="1m").symbol.portmap(p=s.o2, n=s.vss, cp=s.a, cn=s.vss), pos=Vec2R(10, 0))
        s.ccvs = SchemInstance(Ccvs(gain="1k").symbol.portmap(p=s.o3, n=s.vss, cp=s.c, cn=s.d), pos=Vec2R(15, 0))
        s.cccs = SchemInstance(Cccs(gain=3).symbol.portmap(p=s.o4, n=s.vss, cp=s.d, cn=s.vss), pos=Vec2R(20, 0))
        for i, o in enumerate([s.o1, s.o2, s.o3, s.o4]):
            s[f"r{i+1}"] = SchemInstance(load.portmap(p=o, n=s.vss), pos=Vec2R(5*i + 5, 5))
        s.outline = Rect4R(lx=0, ly=-5, ux=25, uy=10)
        return s

    @viewgen_noctx
    def sim_op(self):
        s = SimHierarchy.from_schematic(self.schematic)
        s.simulate(reltol="1e-4", method="gear", solver="klu").op()
        return s


def ideal_shunt(vclamp=R("3.3"), g=R("1m")):
    return Iexpr(expr=f"{g.compat_str()}*max(V(p,n)-{vclamp.compat_str()},0)")


class ShuntTb(Cell):
    """An Iexpr (by default ideal_shunt()) across a swept voltage source."""
    expr = Parameter(str, default=ideal_shunt().expr)

    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.a = Net()
        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -5))
        s.vin = SchemInstance(Vdc(dc=0).symbol.portmap(p=s.a, n=s.vss), pos=Vec2R(0, 0))
        s.shunt = SchemInstance(Iexpr(expr=self.expr).symbol.portmap(p=s.a, n=s.vss), pos=Vec2R(5, 0))
        s.outline = Rect4R(lx=0, ly=-5, ux=10, uy=5)
        return s

    @viewgen_noctx
    def sim_dc(self):
        s = SimHierarchy.from_schematic(self.schematic)
        s.simulate().dc_sweep(self.schematic.vin, 0, 5, 11)
        return s


class RcIcTb(Cell):
    """RC discharge from the initial condition of the capacitor (uic)."""
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vss = Net()
        s.out = Net()
        s.gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(6, -1))
        s.res = SchemInstance(Res(r="1k").symbol.portmap(p=s.out, n=s.vss), pos=Vec2R(0, 5))
        s.cap = SchemInstance(Cap(c="1n", ic=1).symbol.portmap(p=s.out, n=s.vss), pos=Vec2R(12, 5))
        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s


# Reference values and checks shared by test_sim_highlevel and test_simulators
# ---------------------------------------------------------------------------

def check_resdiv_hier_op(h):
    assert h.r.voltage[0] == pytest.approx(0.3589743589743596, abs=1e-10)
    assert h.I0.I1.m.voltage[0] == pytest.approx(0.5897435897435901, abs=1e-10)
    # Top-level: voltage source current
    assert h.I2.p.current[0] == pytest.approx(-2.051282e-03, abs=1e-8)
    # Nested: ResdivHier1 -> ResdivHier2(r=100) -> Res I0.p
    assert h.I0.I0.I0.p.current[0] == pytest.approx(2.051282e-03, abs=1e-8)
    # Nested: ResdivHier1 -> ResdivHier2(r=200) -> Res I1.p
    assert h.I0.I1.I1.p.current[0] == pytest.approx(2.051282e-03, abs=1e-8)
    # Deeper nesting via path: ResdivHier1 -> sub2.I2 -> Res I2.p (no current: shorted)
    assert h.I0.sub2.I2.I2.p.current[0] == pytest.approx(0, abs=1e-10)

def check_dependent_sources(h):
    v_ctrl = h.a.voltage[0]
    i_ctrl = h.ccvs.cp.current[0]
    assert i_ctrl == pytest.approx(1e-3)
    assert h.cccs.cp.current[0] == pytest.approx(i_ctrl)
    assert h.o1.voltage[0] == pytest.approx(2 * v_ctrl)
    assert h.vccs.p.current[0] == pytest.approx(1e-3 * v_ctrl)
    assert h.o3.voltage[0] == pytest.approx(1e3 * i_ctrl)
    assert h.cccs.p.current[0] == pytest.approx(3 * i_ctrl)

def check_shunt(h):
    for v, i in zip(h.a.voltage, h.shunt.p.current):
        assert i == pytest.approx(1e-3 * max(v - 3.3, 0), abs=1e-12)

#: NmosSourceFollowerTb: vin -> o voltage, captured from ngspice.
SOURCE_FOLLOWER_OUT = {2: 1.2837721914145377, 3: 2.2837721567191442}

def check_inv_dc_sweep(h, tol=5e-4):
    """InvTb.sim_dc against the curve captured from ngspice."""
    i_ref = [0.000e+00, 2.000e-02, 4.000e-02, 6.000e-02, 8.000e-02, 1.000e-01, 1.200e-01, 1.400e-01, 1.600e-01, 1.800e-01, 2.000e-01, 2.200e-01, 2.400e-01, 2.600e-01, 2.800e-01, 3.000e-01, 3.200e-01, 3.400e-01, 3.600e-01, 3.800e-01, 4.000e-01, 4.200e-01, 4.400e-01, 4.600e-01, 4.800e-01, 5.000e-01, 5.200e-01, 5.400e-01, 5.600e-01, 5.800e-01, 6.000e-01, 6.200e-01, 6.400e-01, 6.600e-01, 6.800e-01, 7.000e-01, 7.200e-01, 7.400e-01, 7.600e-01, 7.800e-01, 8.000e-01, 8.200e-01, 8.400e-01, 8.600e-01, 8.800e-01, 9.000e-01, 9.200e-01, 9.400e-01, 9.600e-01, 9.800e-01, 1.000e+00, 1.020e+00, 1.040e+00, 1.060e+00, 1.080e+00, 1.100e+00, 1.120e+00, 1.140e+00, 1.160e+00, 1.180e+00, 1.200e+00, 1.220e+00, 1.240e+00, 1.260e+00, 1.280e+00, 1.300e+00, 1.320e+00, 1.340e+00, 1.360e+00, 1.380e+00, 1.400e+00, 1.420e+00, 1.440e+00, 1.460e+00, 1.480e+00, 1.500e+00, 1.520e+00, 1.540e+00, 1.560e+00, 1.580e+00, 1.600e+00, 1.620e+00, 1.640e+00, 1.660e+00, 1.680e+00, 1.700e+00, 1.720e+00, 1.740e+00, 1.760e+00, 1.780e+00, 1.800e+00, 1.820e+00, 1.840e+00, 1.860e+00, 1.880e+00, 1.900e+00, 1.920e+00, 1.940e+00, 1.960e+00, 1.980e+00, 2.000e+00, 2.020e+00, 2.040e+00, 2.060e+00, 2.080e+00, 2.100e+00, 2.120e+00, 2.140e+00, 2.160e+00, 2.180e+00, 2.200e+00, 2.220e+00, 2.240e+00, 2.260e+00, 2.280e+00, 2.300e+00, 2.320e+00, 2.340e+00, 2.360e+00, 2.380e+00, 2.400e+00, 2.420e+00, 2.440e+00, 2.460e+00, 2.480e+00, 2.500e+00, 2.520e+00, 2.540e+00, 2.560e+00, 2.580e+00, 2.600e+00, 2.620e+00, 2.640e+00, 2.660e+00, 2.680e+00, 2.700e+00, 2.720e+00, 2.740e+00, 2.760e+00, 2.780e+00, 2.800e+00, 2.820e+00, 2.840e+00, 2.860e+00, 2.880e+00, 2.900e+00, 2.920e+00, 2.940e+00, 2.960e+00, 2.980e+00, 3.000e+00, 3.020e+00, 3.040e+00, 3.060e+00, 3.080e+00, 3.100e+00, 3.120e+00, 3.140e+00, 3.160e+00, 3.180e+00, 3.200e+00, 3.220e+00, 3.240e+00, 3.260e+00, 3.280e+00, 3.300e+00, 3.320e+00, 3.340e+00, 3.360e+00, 3.380e+00, 3.400e+00, 3.420e+00, 3.440e+00, 3.460e+00, 3.480e+00, 3.500e+00, 3.520e+00, 3.540e+00, 3.560e+00, 3.580e+00, 3.600e+00, 3.620e+00, 3.640e+00, 3.660e+00, 3.680e+00, 3.700e+00, 3.720e+00, 3.740e+00, 3.760e+00, 3.780e+00, 3.800e+00, 3.820e+00, 3.840e+00, 3.860e+00, 3.880e+00, 3.900e+00, 3.920e+00, 3.940e+00, 3.960e+00, 3.980e+00, 4.000e+00, 4.020e+00, 4.040e+00, 4.060e+00, 4.080e+00, 4.100e+00, 4.120e+00, 4.140e+00, 4.160e+00, 4.180e+00, 4.200e+00, 4.220e+00, 4.240e+00, 4.260e+00, 4.280e+00, 4.300e+00, 4.320e+00, 4.340e+00, 4.360e+00, 4.380e+00, 4.400e+00, 4.420e+00, 4.440e+00, 4.460e+00, 4.480e+00, 4.500e+00, 4.520e+00, 4.540e+00, 4.560e+00, 4.580e+00, 4.600e+00, 4.620e+00, 4.640e+00, 4.660e+00, 4.680e+00, 4.700e+00, 4.720e+00, 4.740e+00, 4.760e+00, 4.780e+00, 4.800e+00, 4.820e+00, 4.840e+00, 4.860e+00, 4.880e+00, 4.900e+00, 4.920e+00, 4.940e+00, 4.960e+00, 4.980e+00, 5.000e+00]
    o_ref = [5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 5.000e+00, 4.999e+00, 4.999e+00, 4.998e+00, 4.998e+00, 4.997e+00, 4.996e+00, 4.995e+00, 4.994e+00, 4.993e+00, 4.991e+00, 4.990e+00, 4.988e+00, 4.987e+00, 4.985e+00, 4.983e+00, 4.981e+00, 4.979e+00, 4.977e+00, 4.974e+00, 4.972e+00, 4.969e+00, 4.966e+00, 4.963e+00, 4.960e+00, 4.957e+00, 4.953e+00, 4.950e+00, 4.946e+00, 4.942e+00, 4.938e+00, 4.934e+00, 4.929e+00, 4.925e+00, 4.920e+00, 4.915e+00, 4.910e+00, 4.905e+00, 4.899e+00, 4.893e+00, 4.887e+00, 4.881e+00, 4.875e+00, 4.868e+00, 4.862e+00, 4.855e+00, 4.847e+00, 4.840e+00, 4.832e+00, 4.824e+00, 4.816e+00, 4.807e+00, 4.798e+00, 4.789e+00, 4.780e+00, 4.770e+00, 4.760e+00, 4.750e+00, 4.739e+00, 4.728e+00, 4.716e+00, 4.704e+00, 4.692e+00, 4.680e+00, 4.667e+00, 4.653e+00, 4.639e+00, 4.625e+00, 4.610e+00, 4.595e+00, 4.579e+00, 4.562e+00, 4.545e+00, 4.527e+00, 4.509e+00, 4.490e+00, 4.470e+00, 4.449e+00, 4.428e+00, 4.406e+00, 4.382e+00, 4.358e+00, 4.333e+00, 4.307e+00, 4.279e+00, 4.250e+00, 4.220e+00, 4.187e+00, 4.154e+00, 4.118e+00, 4.080e+00, 4.039e+00, 3.996e+00, 3.950e+00, 3.899e+00, 3.844e+00, 3.784e+00, 3.717e+00, 3.640e+00, 3.550e+00, 3.440e+00, 3.292e+00, 2.904e+00, 1.710e+00, 1.560e+00, 1.449e+00, 1.360e+00, 1.283e+00, 1.216e+00, 1.156e+00, 1.101e+00, 1.050e+00, 1.004e+00, 9.606e-01, 9.201e-01, 8.822e-01, 8.464e-01, 8.125e-01, 7.805e-01, 7.500e-01, 7.210e-01, 6.934e-01, 6.670e-01, 6.417e-01, 6.175e-01, 5.943e-01, 5.720e-01, 5.506e-01, 5.300e-01, 5.102e-01, 4.911e-01, 4.727e-01, 4.550e-01, 4.379e-01, 4.214e-01, 4.054e-01, 3.900e-01, 3.751e-01, 3.607e-01, 3.468e-01, 3.333e-01, 3.203e-01, 3.077e-01, 2.955e-01, 2.837e-01, 2.723e-01, 2.612e-01, 2.505e-01, 2.401e-01, 2.300e-01, 2.203e-01, 2.109e-01, 2.017e-01, 1.929e-01, 1.843e-01, 1.760e-01, 1.680e-01, 1.603e-01, 1.528e-01, 1.455e-01, 1.385e-01, 1.317e-01, 1.251e-01, 1.188e-01, 1.126e-01, 1.067e-01, 1.010e-01, 9.546e-02, 9.014e-02, 8.500e-02, 8.006e-02, 7.530e-02, 7.071e-02, 6.631e-02, 6.207e-02, 5.800e-02, 5.410e-02, 5.035e-02, 4.677e-02, 4.333e-02, 4.006e-02, 3.692e-02, 3.394e-02, 3.110e-02, 2.840e-02, 2.583e-02, 2.341e-02, 2.111e-02, 1.895e-02, 1.691e-02, 1.500e-02, 1.322e-02, 1.156e-02, 1.001e-02, 8.588e-03, 7.279e-03, 6.085e-03, 5.003e-03, 4.032e-03, 3.170e-03, 2.415e-03, 1.765e-03, 1.220e-03, 7.768e-04, 4.348e-04, 1.923e-04, 4.788e-05, 2.871e-08, 2.941e-08, 2.954e-08, 2.940e-08, 2.926e-08, 2.913e-08, 2.899e-08, 2.886e-08, 2.873e-08, 2.860e-08, 2.847e-08, 2.834e-08, 2.821e-08, 2.808e-08, 2.796e-08, 2.783e-08, 2.771e-08, 2.759e-08, 2.747e-08, 2.735e-08, 2.723e-08]
    assert len(h.i.voltage) == len(i_ref)
    assert len(h.o.voltage) == len(o_ref)
    for got, ref in zip(h.i.voltage, i_ref):
        assert got == pytest.approx(ref, abs=tol)
    for got, ref in zip(h.o.voltage, o_ref):
        assert got == pytest.approx(ref, abs=tol)

def expected_pwl_value(t):
    points = [(float(tp), float(vp)) for tp, vp in SourceTb.demo_pwl_points]
    if t <= points[0][0]:
        return points[0][1]
    if t >= points[-1][0]:
        return points[-1][1]
    for i in range(len(points) - 1):
        t0, v0 = points[i]
        t1, v1 = points[i + 1]
        if t0 <= t <= t1:
            if t1 == t0:
                return v1
            alpha = (t - t0) / (t1 - t0)
            return v0 + alpha * (v1 - v0)
    return points[-1][1]

def float0(v):
    """float(v), treating an unset (None) parameter as 0."""
    return 0.0 if v is None else float(v)

def expected_pulse_value(t, src):
    initial_value = float0(src.initial_value)
    pulsed_value = float(src.pulsed_value)
    delay_time = float0(src.delay_time)
    rise_time = float0(src.rise_time)
    fall_time = float0(src.fall_time)
    pulse_width = float0(src.pulse_width)
    period = float0(src.period)

    if t < delay_time:
        return initial_value

    tau = (t - delay_time) % period

    if rise_time > 0 and tau < rise_time:
        alpha = tau / rise_time
        return initial_value + alpha * (pulsed_value - initial_value)

    if tau < rise_time + pulse_width:
        return pulsed_value

    if fall_time > 0 and tau < rise_time + pulse_width + fall_time:
        alpha = (tau - rise_time - pulse_width) / fall_time
        return pulsed_value + alpha * (initial_value - pulsed_value)

    return initial_value

def expected_sin_value(t, src):
    offset = float0(src.dc)
    amplitude = float(src.amplitude)
    frequency = float(src.freq)
    delay = float0(src.delay)
    damping = float0(src.damping)

    if t < delay:
        return offset
    td = t - delay
    return offset + amplitude * math.sin(2 * math.pi * frequency * td) * math.exp(-damping * td)
