# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Single-device testbenches and the reference values of the PDK devices,
captured from ngspice, shared by the PDK tests and test_simulators.
"""

from ordec.core import *
from ordec.lib import ihp130, sky130, Gnd, Vdc


def supply_current(cell, volts, freq=None, simulator="ngspice", **conns):
    """Supply current of one device, its pins on the nets ``vdd`` or ``vss``;
    with freq, the current magnitude for an AC source of amplitude volts."""
    class Tb(Cell):
        @viewgen_noctx
        def schematic(self):
            s = Schematic(cell=self)
            s.vdd = Net()
            s.vss = Net()
            s.i_gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -1))
            source = Vdc(ac_mag=volts) if freq else Vdc(dc=volts)
            s.i_vdc = SchemInstance(source.symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 5))
            s.x = SchemInstance(
                cell.symbol.portmap(**{pin: getattr(s, net) for pin, net in conns.items()}),
                pos=Vec2R(12, 5))
            s.auto_wire()
            s.check(add_conn_points=True, add_terminal_taps=True)
            return s

    h = SimHierarchy.from_schematic(Tb().schematic)
    if freq:
        h.simulate(simulator=simulator).ac("lin", 1, freq, freq)
    else:
        h.simulate(simulator=simulator).op()
    return abs(complex(h.i_vdc.p.current[0]))


# ihp130: an LV Nmos of the HV size draws 1.28 mA; the taps draw 1 V / R
# (262.85 and 98 Ohm); the HBTs are forward biased diodes, npn13G2 base and
# collector joined; nmoscl_2 leaks at 1.2 V.
IHP130_DEVICE_OP = [
    (ihp130.NmosHv(w="1u", l="450n"), "3.3", dict(d="vdd", g="vdd", s="vss", b="vss"), 532.68e-6),
    (ihp130.PmosHv(w="1u", l="450n"), "3.3", dict(d="vss", g="vss", s="vdd", b="vdd"), 219.31e-6),
    (ihp130.Ntap1(w="0.78u", l="0.78u"), "1", dict(tie="vdd", nw="vss"), 3.8045e-3),
    (ihp130.Ptap1(w="3u", l="0.8u"), "1", dict(tie="vdd", sub="vss"), 10.204e-3),
    (ihp130.Npn13G2(), "0.8", dict(c="vdd", b="vdd", e="vss", sub="vss"), 138.62e-6),
    (ihp130.PnpMPA(w="1u", l="2u"), "0.8", dict(e="vdd", b="vss", c="vss"), 10.142e-6),
    (ihp130.Diodevdd2kv(), "0.8", dict(pad="vdd", vdd="vss", vss="vss"), 133.90e-6),
    (ihp130.Nmoscl2(), "1.2", dict(vdd="vdd", vss="vss"), 430.12e-9),
    (ihp130.RfNmos(w="1u", l="0.72u"), "1.2", dict(d="vdd", g="vdd", s="vss", b="vss"), 179.91e-6),
    (ihp130.Dantenna(w="0.78u", l="0.78u"), "0.8", dict(p="vdd", n="vss"), 389.91e-9),
    (ihp130.SchottkyNbl1(), "0.3", dict(p="vdd", n="vss", sub="vss"), 6.1977e-6),
    (ihp130.Rpara(r="1k"), "1", dict(p="vdd", n="vss"), 1e-3),
]

# Capacitance from the AC current at 1 MHz, C = |I| / (2 pi f) for 1 V.
IHP130_DEVICE_AC = [
    (ihp130.Svaricap(w="9.74u", l="0.3u"), dict(g1="vdd", nw="vss", g2="vss", sub="vss"), 12.883e-15),
    (ihp130.Cpara(c="20f"), dict(p="vdd", n="vss"), 20e-15),
    (ihp130.Rfcmim(w="7u", l="7u", wfeed="3u"), dict(p="vdd", n="vss", sub="vss"), 74.621e-15),
]

# sky130: resistance from 1 V across the resistor, bulk pin to vss.
SKY130_RESISTOR_OP = [
    (sky130.Rpoly(l="2u", w="2u"), 48.07),
    (sky130.Rpoly(l="2u", w="0.5u", nx=3, snake=True), 769.1),
    (sky130.RhighPo0p35(l="2u", w="0.35u"), 2977),
    (sky130.RhighPo5p73(l="6u", w="5.73u"), 413.7),
    (sky130.RxhighPo0p35(l="2u", w="0.35u"), 1.273e4),
    (sky130.Rnd(l="2.1u", w="0.42u"), 574.2),
    (sky130.Rpd(l="2.1u", w="0.42u"), 900.7),
    (sky130.RndHv(l="2.1u", w="0.42u"), 545.5),
    (sky130.RpdHv(l="2.1u", w="0.42u"), 916.5),
    (sky130.Rl1(l="2u", w="0.17u"), 130.2),
    (sky130.Rm1(l="10u", w="0.14u"), 12.26),
    (sky130.Rm5(l="20u", w="1.6u"), 0.3735),
    (sky130.RisoPw(l="26.5u", w="2.65u"), 3.799e4),
    (sky130.RisoPw(l="26.5u", w="2.65u", nx=3, snake=True), 1.164e5),
    (sky130.RhighPo0p35(l="4u", w="0.35u", nx=2, snake=True), 5354),
    (sky130.RhighPo0p35(l="2u", w="0.35u", m=2), 2977 / 2),
    (sky130.Rnd(l="2.1u", w="0.42u", nx=2), 574.2 / 2),
]

def resistor_conns(cell) -> dict:
    return dict(p="vdd", n="vss") | ({cell.bulk: "vss"} if cell.bulk else {})

# Capacitance from the AC current at 1 MHz, C = |I| / (2 pi f) for 1 V.
SKY130_CMIM_AC = [
    (sky130.Cmim(l="5u", w="5u"), 5.3282e-14),
    (sky130.Cmim(l="10u", w="8u"), 1.6592e-13),
    (sky130.Cmim2(l="5u", w="5u"), 5.3282e-14),
    (sky130.Cmim(l="5u", w="5u", m=2), 2 * 5.3282e-14),
]

# Forward current at 0.8 V.
SKY130_DIODE_OP = [
    (sky130.DiodePw2nd(w="1u", l="1u"), 3.31e-5),
    (sky130.DiodePd2nw(w="1u", l="1u"), 1.2e-5),
    (sky130.DiodePd2nw11v0(w="1u", l="1u"), 1.75e-7),
]

# The current through a diode-connected device at 1 V. Sizes of the special
# cells are bins of their models.
SKY130_MOS_OP = [
    (sky130.NmosLvt(w="1u", l="0.15u"), 1.25e-4),
    (sky130.PmosHvt(w="1u", l="0.15u"), 1.57e-3),
    (sky130.NmosHv(w="1u", l="0.5u"), 7.44e-6),
    (sky130.PmosHv(w="1u", l="0.5u"), 1.07e-5),
    (sky130.Nmos05v0Nvt(w="1u", l="0.9u"), 5.6e-5),
    (sky130.Nmos03v3Nvt(w="1u", l="0.5u"), 1.31e-4),
    (sky130.NmosG5v0d16v0(w="5u", l="0.7u"), 1.91e-5),
    (sky130.Nmos20v0(w="30u", l="2u"), 4.81e-5),
    (sky130.EsdNmos(w="20.35u", l="0.165u"), 1.84e-3),
    (sky130.NmosLatch(w="0.21u", l="0.15u"), 1.4e-5),
    (sky130.PmosPass(w="0.14u", l="0.15u"), 2.08e-2),
]
MOS_CONNS = dict(d="vdd", g="vdd", s="vss", b="vss")

# Current at 1 V, pins on vdd (1) or vss (0); None: no reference value.
SKY130_FIXED_DEVICE_OP = [
    (sky130.RfNmos(device="rf_nfet_01v8_aM02W1p65L0p15"), dict(d=1, g=1, s=0, b=0), 2.56e-4),
    (sky130.RfPmos(device="rf_pfet_01v8_aM02W1p65L0p15"), dict(d=0, g=0, s=1, b=1), None),
    (sky130.Npn(device="npn_05v5_W1p00L1p00"), dict(c=1, b=1, e=0, sub=0), None),
    (sky130.Pnp(device="pnp_05v5_W0p68L0p68"), dict(c=0, b=0, e=1), 2.22e-4),
    (sky130.Inductor(device="ind_03_90"), dict(a=1, b=0, ct=0, sub=0), None),
]

def fixed_conns(conn: dict) -> dict:
    return {pin: "vdd" if high else "vss" for pin, high in conn.items()}


class Sky130CornerTb(Cell):
    """One device of each corner library (MOS, resistor, capacitor) on a 1 V source."""
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vdd = Net()
        s.vss = Net()
        s.i_gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -1))
        s.i_vdc = SchemInstance(Vdc(dc=1).symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 5))
        nmos = sky130.Nmos(w="1u", l="150n").symbol
        s.m = SchemInstance(nmos.portmap(d=s.vdd, g=s.vdd, s=s.vss, b=s.vss), pos=Vec2R(12, 5))
        s.r = SchemInstance(sky130.Rpoly(l="2u", w="1u").symbol.portmap(p=s.vdd, n=s.vss), pos=Vec2R(24, 5))
        s.c = SchemInstance(sky130.Cmim(l="5u", w="5u").symbol.portmap(p=s.vdd, n=s.vss), pos=Vec2R(36, 5))
        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s


class Ihp130CornerTb(Cell):
    """One device of each corner library (LV and HV MOS, resistor,
    capacitor, HBT, diode) across 1 V, so every .lib section is loaded."""
    @viewgen_noctx
    def schematic(self):
        s = Schematic(cell=self)
        s.vdd = Net()
        s.vss = Net()
        s.i_gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -1))
        s.i_vdc = SchemInstance(
            Vdc(dc=1).symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 5))
        s.m = SchemInstance(
            ihp130.Nmos(l="130n", w="1u").symbol.portmap(
                d=s.vdd, g=s.vdd, s=s.vss, b=s.vss),
            pos=Vec2R(12, 5))
        s.mhv = SchemInstance(
            ihp130.NmosHv(l="450n", w="1u").symbol.portmap(
                d=s.vdd, g=s.vdd, s=s.vss, b=s.vss),
            pos=Vec2R(30, 5))
        s.r = SchemInstance(
            ihp130.Rsil(l="0.5u", w="0.5u").symbol.portmap(p=s.vdd, n=s.vss, sub=s.vss),
            pos=Vec2R(18, 5))
        s.c = SchemInstance(
            ihp130.Cmim(l="6.99u", w="6.99u").symbol.portmap(p=s.vdd, n=s.vss),
            pos=Vec2R(24, 5))
        s.q = SchemInstance(
            ihp130.Npn13G2().symbol.portmap(c=s.vdd, b=s.vss, e=s.vss, sub=s.vss),
            pos=Vec2R(36, 5))
        s.d = SchemInstance(
            ihp130.Diodevdd2kv().symbol.portmap(vdd=s.vdd, pad=s.vss, vss=s.vss),
            pos=Vec2R(42, 5))
        s.auto_wire()
        s.check(add_conn_points=True, add_terminal_taps=True)
        return s
