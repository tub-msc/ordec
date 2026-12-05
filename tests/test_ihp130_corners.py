# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import pytest

from ordec.core import *
from ordec.lib import ihp130
from ordec.sim import Simulator
from .lib.devices import Ihp130CornerTb

pytestmark = pytest.mark.ihp130


def test_netlist_corner_and_temp():
    """Ensure corner and temp emit the correct netlist constructs."""
    h = SimHierarchy.from_schematic(Ihp130CornerTb().schematic)
    nl = Simulator(h).netlister.out()
    assert " mos_tt\n" in nl and " res_typ\n" in nl and " cap_typ\n" in nl
    assert "cornerHBT.lib\" hbt_typ\n" in nl and "cornerDIO.lib\" dio_tt\n" in nl
    assert ".option temp=" not in nl

    h = SimHierarchy.from_schematic(Ihp130CornerTb().schematic)
    corner = ihp130.Corner(mos="ss", res="typ", cap=ihp130.CapCorner.WCS, hbt="bcs", dio="ff")
    nl = h.simulate(corner=corner, temp=125).netlister.out()
    assert " mos_ss\n" in nl and " res_typ\n" in nl and " cap_wcs\n" in nl
    assert "cornerHBT.lib\" hbt_bcs\n" in nl and "cornerDIO.lib\" dio_ff\n" in nl
    assert "cornerMOShv.lib\" mos_ss\n" in nl
    assert f".option temp={R(125).compat_str()}\n" in nl

    h = SimHierarchy.from_schematic(Ihp130CornerTb().schematic)
    with pytest.raises(TypeError, match="expects an ihp130.Corner"):
        Simulator(h, corner="ss")


@pytest.mark.parametrize("cell,kwargs", [
    (ihp130.Nmos, dict(w="1u", l="100n")),
    (ihp130.Nmos, dict(w="100n", l="130n")),
    (ihp130.Nmos, dict(w="1u", l="20u")),
    (ihp130.Nmos, dict(w="1u", l="130n", ng=8)),
    (ihp130.Nmos, dict(w="1u", l="132n")),        # off the 5 nm grid
    (ihp130.Nmos, dict(w="1u", l="130n", ng=3)),  # w/ng off the grid
    (ihp130.NmosHv, dict(w="1u", l="400n")),
])
def test_mos_dimension_limits(cell, kwargs):
    with pytest.raises(ParameterError):
        cell(**kwargs)


def test_corner_class():
    assert ihp130.Corner.SS == ihp130.Corner(mos="ss")


def test_corner_simulation():
    """Non-tt sections of all three corner libraries exist and
    simulate at a non-default temperature."""
    h = SimHierarchy.from_schematic(Ihp130CornerTb().schematic)
    corner = ihp130.Corner(mos="ss", res="wcs", cap="wcs", hbt="wcs", dio="ss")
    h.simulate(corner=corner, temp=125).op()
    assert h.vdd.voltage[0] == pytest.approx(1.0)
    assert 0 < abs(float(h.i_vdc.p.current[0])) < 1


def test_temp_sweep():
    h = SimHierarchy.from_schematic(Ihp130CornerTb().schematic)
    h.simulate().temp_sweep(-40, 125, 4)
    assert h.sim_type == SimType.DCSWEEP
    assert h.sweep.quantity == Quantity.TEMPERATURE
    assert list(h.sweep) == pytest.approx([-40, 15, 70, 125])
    assert len(h.i_vdc.p.current) == 4
    with pytest.raises(ValueError, match="step_count"):
        h.simulate().temp_sweep(0, 100, 1)
