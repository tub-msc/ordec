# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Simulator conformance: the same circuits, analyses and references on every
simulator (see docs/ref/simulators.rst). The references are analytic or
captured from ngspice.
"""

import cmath
import importlib
import math

import pytest

import ordec.importer
from ordec.core import *
from ordec.lib import Vpwl, Ipwl, Vpulse, Ipulse
from ordec.sim import SimulatorUnsupported
from .lib import sim as lib_test
from .test_sim_highlevel import expected_pwl_value, expected_pulse_value, expected_sin_value

SIMULATORS = ["ngspice", pytest.param("vacask", marks=pytest.mark.vacask)]

#: (simulator, case) -> reason. Such a case must raise SimulatorUnsupported.
UNSUPPORTED = {
    ("vacask", "Iexpr"): "The expression is in ngspice syntax.",
}

#: (simulator, case) -> tolerance, replacing the test's default of the same
#: kind (relative unless noted). At most 10% relative: larger deviations
#: make a case unsupported.
TOLERANCE = {
    # VACASK's SPICE level 1 MOSFET, a translation to Verilog-A, deviates
    # by up to 4e-4 from ngspice's.
    ("vacask", "source_follower"): 1e-3,
    ("vacask", "inv_dc_sweep"): 2e-3, # absolute, in V
}

@pytest.fixture(params=SIMULATORS)
def simulator(request):
    return request.param

def tol(simulator: str, case: str, default: float) -> float:
    return TOLERANCE.get((simulator, case), default)

def supported(simulator: str, case: str, f):
    """
    Returns f(), or None for an unsupported (simulator, case), for which f
    must raise SimulatorUnsupported.
    """
    if (simulator, case) in UNSUPPORTED:
        with pytest.raises(SimulatorUnsupported):
            f()
        return None
    return f()

def simulate(tb: Cell, simulator: str, analysis, **kwargs) -> SimHierarchy:
    """Simulation of tb's schematic, analysis(tb, Simulator) running the analysis."""
    h = SimHierarchy.from_schematic(tb.schematic)
    analysis(tb, h.simulate(simulator=simulator, **kwargs))
    return h

def op(tb, sim):
    sim.op()

# Ideal devices and analyses
# --------------------------

def test_op(simulator):
    h = simulate(lib_test.ResdivHierTb(), simulator, op)
    assert h.r.voltage[0] == pytest.approx(0.3589743589743596, abs=1e-10)
    assert h.I0.I1.m.voltage[0] == pytest.approx(0.5897435897435901, abs=1e-10)
    # Pin currents of a source and of nested resistors
    assert h.I2.p.current[0] == pytest.approx(-2.051282e-03, abs=1e-8)
    assert h.I0.I0.I0.p.current[0] == pytest.approx(2.051282e-03, abs=1e-8)
    assert h.I0.I1.I1.p.current[0] == pytest.approx(2.051282e-03, abs=1e-8)
    assert h.I0.sub2.I2.I2.p.current[0] == pytest.approx(0, abs=1e-10)

@pytest.mark.parametrize("tb_cls", [lib_test.VpwlTb, lib_test.IpwlTb, lib_test.VpulseTb,
    lib_test.IpulseTb, lib_test.VsinTb, lib_test.IsinTb])
def test_tran_source(simulator, tb_cls):
    tb = tb_cls()
    h = simulate(tb, simulator, lambda tb, sim: sim.tran("5u", "250u"))
    if tb_cls.__name__.startswith("I"):
        src, got, tol_abs = tb.schematic.isrc.symbol.cell, h.res.p.current, 1e-8
    else:
        src, got, tol_abs = tb.schematic.vsrc.symbol.cell, h.out.voltage, 1e-6
    if isinstance(src, (Vpwl, Ipwl)):
        expected = [expected_pwl_value(t) for t in h.time]
    elif isinstance(src, (Vpulse, Ipulse)):
        expected = [expected_pulse_value(t, src) for t in h.time]
    else:
        expected = [expected_sin_value(t, src) for t in h.time]
    assert list(got) == pytest.approx(expected, abs=tol_abs)

def test_tran_uic(simulator):
    """RC discharge from Cap.ic (1 V) with uic: out = exp(-t / RC)."""
    h = simulate(lib_test.RcIcTb(), simulator, lambda tb, sim: sim.tran("10n", "5u", uic=True))
    assert list(h.out.voltage) == pytest.approx([math.exp(-t / 1e-6) for t in h.time], abs=2e-3)

def test_ac(simulator):
    """RC low pass (AcRC) and RL high pass (SineRL)."""
    tb = lib_test.AcRC()
    r, c = float(tb.schematic.res.symbol.cell.r), float(tb.schematic.cap.symbol.cell.c)
    h = simulate(tb, simulator, lambda tb, sim: sim.ac("dec", 10, 1, "1G"))
    expected = [1 / (1 + 2j * math.pi * f * r * c) for f in h.freq]
    assert list(h.out.voltage) == pytest.approx(expected, rel=0.02)
    tb = lib_test.SineRL()
    src = tb.schematic.vsrc.symbol.cell
    r, l = float(tb.schematic.res.symbol.cell.r), float(tb.schematic.ind.symbol.cell.l)
    h = simulate(tb, simulator, lambda tb, sim: sim.ac("dec", 10, 1, "1G"))
    stimulus = float(src.ac_mag) * cmath.exp(1j * math.radians(float(src.ac_phase)))
    expected = [stimulus * 2j * math.pi * f * l / (r + 2j * math.pi * f * l) for f in h.freq]
    assert list(h.out.voltage) == pytest.approx(expected, rel=0.02)

def test_dependent_sources(simulator):
    h = simulate(lib_test.DependentSourceTb(), simulator, op)
    v_ctrl = h.a.voltage[0]
    i_ctrl = h.ccvs.cp.current[0]
    assert i_ctrl == pytest.approx(1e-3)
    assert h.cccs.cp.current[0] == pytest.approx(i_ctrl)
    assert h.o1.voltage[0] == pytest.approx(2 * v_ctrl)
    assert h.vccs.p.current[0] == pytest.approx(1e-3 * v_ctrl)
    assert h.o3.voltage[0] == pytest.approx(1e3 * i_ctrl)
    assert h.cccs.p.current[0] == pytest.approx(3 * i_ctrl)

def test_expr_source(simulator):
    h = supported(simulator, "Iexpr", lambda: simulate(lib_test.ShuntTb(), simulator,
        lambda tb, sim: sim.dc_sweep(tb.schematic.vin, 0, 5, 11)))
    if h is not None:
        for v, i in zip(h.a.voltage, h.shunt.p.current):
            assert i == pytest.approx(1e-3 * max(v - 3.3, 0), abs=1e-12)

def test_mos_op_save_params(simulator):
    """generic_mos source follower, with the device parameters."""
    for vin, expected in {2: 1.2837721914145377, 3: 2.2837721567191442}.items():
        h = simulate(lib_test.NmosSourceFollowerTb(vin=vin), simulator,
            lambda tb, sim: sim.op(save_params=True))
        assert h.o.voltage[0] == pytest.approx(expected, rel=tol(simulator, "source_follower", 1e-6))
        assert h.I0.params['gm'].value[0] > 0

def test_dc_sweep(simulator):
    """generic_mos inverter (InvTb), points of the curve of test_sim_highlevel."""
    h = simulate(lib_test.InvTb(), simulator, lambda tb, sim: sim.dc_sweep(
        tb.schematic.i_in, 0, tb.schematic.i_vdd.symbol.cell.dc, 251))
    assert h.sweep.quantity == Quantity.VOLTAGE
    got = [h.o.voltage[i] for i in (0, 100, 150, 250)]
    assert got == pytest.approx([5, 4.449, 0.5506, 0], abs=tol(simulator, "inv_dc_sweep", 5e-4))

def test_temp_sweep(simulator):
    h = simulate(lib_test.NmosSourceFollowerTb(vin=2), simulator,
        lambda tb, sim: sim.temp_sweep(-40, 125, 4))
    assert h.sweep.quantity == Quantity.TEMPERATURE
    assert list(h.sweep) == pytest.approx([-40, 15, 70, 125])
    assert len(h.o.voltage) == 4

# Example circuits
# ----------------

# (module, testbench, analysis, key values, their references captured from ngspice)
EXAMPLES = [
    pytest.param("voltagedivider", "VoltageDivider", op,
        lambda h: [h.a.voltage[0], h.b.voltage[0]], [1 / 3, 2 / 3], id="voltagedivider"),
    pytest.param("currentmirror", "CurrentMirror", op,
        lambda h: [h.l.voltage[0], h.r.voltage[0], h.vsrc.p.current[0]], [1.81421, 4.7, -4e-5],
        id="currentmirror"),
    pytest.param("diffpair", "DiffPairTb", lambda tb, sim: sim.dc_sweep(tb.schematic.vinp, 1.5, 3.5, 100),
        lambda h: [h.outp.voltage[0], h.outp.voltage[50], h.outp.voltage[-1]], [5, 4.50293, 4.02],
        id="diffpair"),
    pytest.param("nand2", "Nand2Tb", op, lambda h: [h.y.voltage[0]], [5], id="nand2"),
    pytest.param("rc_curve", "RC", lambda tb, sim: sim.tran("10u", "50m"),
        lambda h: [h.a.voltage[-1]], [0.993262], id="rc_curve"),
]

@pytest.mark.parametrize("module,testbench,analysis,values,expected", EXAMPLES)
def test_example(simulator, module, testbench, analysis, values, expected):
    tb = getattr(importlib.import_module(f"ordec.examples.{module}"), testbench)()
    h = simulate(tb, simulator, analysis)
    assert values(h) == pytest.approx(expected, rel=tol(simulator, module, 1e-3), abs=1e-6)
