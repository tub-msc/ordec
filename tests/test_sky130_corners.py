# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import pytest
from textwrap import dedent

from ordec.core import *
from ordec.extlibrary import ExtLibrary
from ordec.lib import sky130
from .lib.devices import Sky130CornerTb


def current(corner) -> float:
    h = SimHierarchy.from_schematic(Sky130CornerTb().schematic)
    h.simulate(corner=corner).op()
    return abs(float(h.i_vdc.p.current[0]))


def test_corners():
    """The MOS and the resistor corner each move the current the expected way."""
    tt = current(None)
    assert current(sky130.Corner.TT) == tt
    assert current(sky130.Corner.FF) > tt > current(sky130.Corner.SS)
    assert current(sky130.Corner(res="low", cap="low")) > tt > current(sky130.Corner(res="high", cap="high"))


def test_netlist_corner():
    h = SimHierarchy.from_schematic(Sky130CornerTb().schematic)
    nl = h.simulate(corner=sky130.Corner(mos="sf", res="high", cap="low")).netlister.out()
    assert "corners/sf.spice" in nl and "r+c/res_high__cap_low.spice" in nl
    assert "corners/leak.spice" in h.simulate(corner=sky130.Corner(mos="leak")).netlister.out()
    with pytest.raises(ValueError):
        sky130.Corner(res="high")
    with pytest.raises(TypeError, match="sky130.Corner"):
        SimHierarchy.from_schematic(Sky130CornerTb().schematic).simulate(corner="ss").op()


def test_read_spice_device_map(tmp_path):
    """Imported devices become the cells with their sizes."""
    spice = tmp_path / "t.spice"
    spice.write_text(dedent("""\
        .subckt t a b
        X1 a a b b sky130_fd_pr__nfet_01v8 w=2u l=150n nf=2 m=3
        R1 a b sky130_fd_pr__res_generic_po w=1u l=2u m=2
        X2 a b b sky130_fd_pr__res_high_po_0p35 l=2.12u
        X3 a b b sky130_fd_pr__cap_var_lvt w=1u l=180n vm=2 m=3
        X4 a a b b b sky130_fd_pr__nfet_20v0_iso w=60u l=2u
        X5 a a b b sky130_fd_pr__npn_05v5_W1p00L1p00 m=2
        .ends
        """))
    lib = ExtLibrary()
    lib.read_spice(spice, device_map=sky130.device_map)
    cells = {type(i.symbol.cell): i.symbol.cell for i in lib["t"].schematic.all(SchemInstance)}
    mos = cells[sky130.Nmos]
    assert (mos.w, mos.l, mos.nf, mos.m) == (R("2u"), R("150n"), 2, 3)
    res = cells[sky130.Rpoly]
    assert (res.w, res.l, res.m) == (R("1u"), R("2u"), 2)
    # Cards that size the device other than the cell does: they give the
    # length of the model, the width of a varactor finger, or no width.
    assert (cells[sky130.RhighPo0p35].w, cells[sky130.RhighPo0p35].l) == (R("0.35u"), R("2u"))
    assert (cells[sky130.CapVarLvt].w, cells[sky130.CapVarLvt].nf, cells[sky130.CapVarLvt].m) == (R("2u"), 2, 3)
    assert cells[sky130.Nmos20v0Iso].w == R("60u")
    assert (cells[sky130.Npn].device, cells[sky130.Npn].m) == ("npn_05v5_W1p00L1p00", 2)
