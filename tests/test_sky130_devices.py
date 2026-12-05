# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import math

import pytest

from ordec.core import *
from ordec.lib import sky130, Gnd, Vdc
from .lib.thinwrap import gallery_wrapper_cell
from .lib.devices import (supply_current, resistor_conns, fixed_conns, MOS_CONNS,
    SKY130_RESISTOR_OP, SKY130_CMIM_AC, SKY130_DIODE_OP, SKY130_MOS_OP, SKY130_FIXED_DEVICE_OP)

# One gallery for a single DRC and a single LVS run (deck startup dominates).
# The guard rings of the NMOS devices and the substrate resistors tie the
# common substrate, whose net the LVS deck merges by name.
GALLERY = [
    sky130.Nmos(w="1u", l="150n"), sky130.NmosLvt(w="1u", l="150n"), sky130.NmosHv(w="1u", l="500n"),
    sky130.Nmos05v0Nvt(w="1u", l="900n"), sky130.Nmos03v3Nvt(w="1u", l="500n"),
    sky130.Pmos(w="1u", l="150n"), sky130.PmosLvt(w="1u", l="350n"), sky130.PmosHvt(w="1u", l="150n"),
    sky130.PmosHv(w="1u", l="500n"),
    sky130.Rpoly(l="1.65u", w="0.33u"), sky130.Rpoly(l="2u", w="0.5u", nx=3, snake=True),
    sky130.Rnd(l="2.1u", w="0.42u"), sky130.Rpd(l="2.1u", w="0.42u"), sky130.RndHv(l="2.1u", w="0.42u"),
    sky130.RpdHv(l="2.1u", w="0.42u"), sky130.RhighPo0p35(l="2u", w="0.35u"),
    sky130.RxhighPo0p69(l="2u", w="0.69u"), sky130.RhighPo5p73(l="2u", w="5.73u"),
    sky130.RisoPw(l="26.5u", w="2.65u"),
    sky130.Rl1(l="2u", w="0.5u"), sky130.Rm1(l="2u", w="0.5u"), sky130.Rm3(l="2u", w="1u"), sky130.Rm5(l="5u", w="2u"),
    sky130.Rpoly(l="1.65u", w="0.33u", hv_guard=True), sky130.RhighPo0p35(l="2u", w="0.35u", n_guard=True),
    sky130.Cmim(l="5u", w="5u"), sky130.Cmim2(l="5u", w="5u"),
    sky130.Cmim(l="8u", w="8u", ny=2), sky130.Cmim2(l="8u", w="8u", ny=2),
    sky130.DiodePw2nd(), sky130.DiodePw2ndLvt(), sky130.DiodePw2ndNvt(), sky130.DiodePw2nd11v0(),
    sky130.DiodePd2nw(), sky130.DiodePd2nwLvt(), sky130.DiodePd2nwHvt(), sky130.DiodePd2nw11v0(),
    sky130.CapVarLvt(w="1u", l="180n"), sky130.CapVarHvt(w="1u", l="180n"),
    sky130.CapVpp(device="cap_vpp_11p5x11p7_m1m2_noshield"), sky130.Photodiode(),
]
SUBSTRATE = "nmos0_b"
TIES = ("nmoslvt1_b", "nmoshv2_b", "nmos05v0nvt3_b", "nmos03v3nvt4_b")

def test_gallery():
    wrapper = gallery_wrapper_cell(GALLERY, "Gallery", substrate=SUBSTRATE, ties=TIES)
    assert sky130.run_drc(wrapper.layout, use_tempdir=True).summary() == {}
    assert sky130.run_lvs(wrapper.layout, wrapper.symbol, use_tempdir=True, substrate_net=SUBSTRATE).clean()


@pytest.mark.magic
def test_gallery_magic():
    wrapper = gallery_wrapper_cell(GALLERY, "Gallery", substrate=SUBSTRATE, ties=TIES)
    # Magic reads the contacts of the LVT, NVT and HVT diodes from GDS as
    # plain diode contacts, which then fail licon.5a: the copyup rules of the
    # cifinput section of sky130A.tech ignore the threshold implants.
    assert sky130.run_magic_drc(wrapper.layout).summary() == {"licon.5a": 32}
    # The N-well ring of the SONOS FET's deep N-well is left to the array.
    assert sky130.run_magic_drc(sky130.SonosFet(w="1u", l="150n").layout).summary() == {"nwell.5a, 7": 4}


@pytest.mark.parametrize("build", [
    lambda: sky130.Nmos(w="1u", l="100n"),
    lambda: sky130.Nmos(w="300n", l="150n"),
    lambda: sky130.Nmos(w="1u", l="150n", nf=4),
    lambda: sky130.Nmos(w="2u", l="150n", nf=3),
    lambda: sky130.Rpoly(l="2u", w="1u", nx=0),
    lambda: sky130.Rm1(l="1u", w="0.039u"),
    lambda: sky130.Photodiode(nx=0),
    lambda: sky130.CapVpp(device="npn_05v5_W1p00L1p00"),
], ids=["short-l", "narrow-w", "narrow-finger", "indivisible", "no-stripe", "narrow-res", "no-diode", "other-family"])
def test_dimension_limits(build):
    """Out-of-range dimensions are rejected at cell construction, before
    they can silently reach simulation or layout."""
    with pytest.raises(ParameterError):
        build()


def test_layout_limits():
    """Snakes that the generator cannot draw and repeats of a fixed cell are
    rejected at layout generation."""
    for cell in (sky130.RhighPo0p69(l="0.5u", w="0.69u", nx=2, snake=True),
            sky130.RhighPo0p35(l="2.5u", w="0.35u", nx=2, snake=True),
            sky130.CapVpp(device="cap_vpp_11p5x11p7_m1m2_noshield", m=2)):
        with pytest.raises(ParameterError):
            cell.layout


def test_mos_diffusion_per_finger():
    """ad/as/pd/ps derive from the per-finger width, since each diffusion
    region is w/nf wide."""
    d1 = sky130.Nmos(w="500n", l="150n").diffusion_params()
    d4 = sky130.Nmos(w="2u", l="150n", nf=4).diffusion_params()
    assert d4['ad'] == 2 * d1['ad']   # two drain regions of the same width
    assert d4['as_'] == 3 * d1['as_']


@pytest.mark.parametrize("cell,expected_r", SKY130_RESISTOR_OP)
def test_resistor_op(cell, expected_r):
    """Ngspice op-point: drive each resistor with 1 V and check R = V / I."""
    r = 1.0 / supply_current(cell, 1, **resistor_conns(cell))
    assert r == pytest.approx(expected_r, rel=0.02)
    assert cell.nominal_resistance() == pytest.approx(r, rel=0.1)


@pytest.mark.parametrize("cell,expected_c", SKY130_CMIM_AC)
def test_cmim_ac(cell, expected_c):
    freq = 1e6
    c = supply_current(cell, 1, freq, p="vdd", n="vss") / (2 * math.pi * freq)
    assert c == pytest.approx(expected_c, rel=0.02)


@pytest.mark.parametrize("cell,expected_i", SKY130_DIODE_OP)
def test_diode_op(cell, expected_i):
    assert supply_current(cell, R("0.8"), p="vdd", n="vss") == pytest.approx(expected_i, rel=0.05)


@pytest.mark.parametrize("cell,expected_i", SKY130_MOS_OP)
def test_mos_op(cell, expected_i):
    assert supply_current(cell, 1, **MOS_CONNS) == pytest.approx(expected_i, rel=0.05)


@pytest.mark.parametrize("cell,conn,expected_i", SKY130_FIXED_DEVICE_OP)
def test_fixed_device_op(cell, conn, expected_i):
    """Each model simulates and each fixed cell loads from the PDK's GDS."""
    current = supply_current(cell, 1, **fixed_conns(conn))
    assert current > 0
    if expected_i is not None:
        assert current == pytest.approx(expected_i, rel=0.05)
    assert any(True for _ in cell.layout.all(LayoutRect))


def test_discoverable_instances():
    """The instances that the web UI lists have a symbol, and the shared base
    classes list none."""
    for cls in vars(sky130).values():
        if isinstance(cls, type) and issubclass(cls, SimLeafCell):
            for cell in cls.discoverable_instances():
                cell.symbol
    assert sky130.Mos.discoverable_instances() == []


def test_fixed_cells_load():
    """Every cell of sky130_fd_pr.gds reads with the layer stack."""
    lib = sky130.pr_library()
    assert len(lib.layout_funcs) == 292
    for name in lib.layout_funcs:
        lib[name].layout


def test_mos_save_params():
    """Device parameters are read through the model subcircuit."""
    class Tb(Cell):
        @viewgen_noctx
        def schematic(self):
            s = Schematic(cell=self)
            s.vdd = Net()
            s.vss = Net()
            s.i_gnd = SchemInstance(Gnd().symbol.portmap(p=s.vss), pos=Vec2R(0, -1))
            s.i_vdc = SchemInstance(Vdc(dc=1).symbol.portmap(n=s.vss, p=s.vdd), pos=Vec2R(0, 5))
            s.m = SchemInstance(sky130.Nmos(w="1u", l="150n").symbol.portmap(d=s.vdd, g=s.vdd, s=s.vss, b=s.vss),
                pos=Vec2R(12, 5))
            s.auto_wire()
            s.check(add_conn_points=True, add_terminal_taps=True)
            return s

    h = SimHierarchy.from_schematic(Tb().schematic)
    h.simulate().op(save_params=True)
    assert h.m.params['id'].value[0] == pytest.approx(abs(float(h.i_vdc.p.current[0])), rel=0.01)
    assert h.m.params['vth'].value[0] > 0

