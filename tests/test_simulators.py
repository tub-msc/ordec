# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Simulator conformance: the same circuits, analyses and references on every
simulator (see docs/ref/simulators.rst). The references are analytic or
captured from ngspice, shared with test_sim_highlevel and the PDK tests.
"""

import importlib
import math

import pytest

import ordec.importer
from ordec.core import *
from ordec.lib import Vpwl, Ipwl, Vpulse, Ipulse, Vsin, Isin
from ordec.sim import SimulatorUnsupported
from .lib import sim as lib_test
from .lib.sim import expected_pwl_value, expected_pulse_value, expected_sin_value
from .lib.devices import (supply_current, resistor_conns, fixed_conns, MOS_CONNS,
    IHP130_DEVICE_OP, IHP130_DEVICE_AC, SKY130_RESISTOR_OP, SKY130_CMIM_AC, SKY130_DIODE_OP,
    SKY130_MOS_OP, SKY130_FIXED_DEVICE_OP, Sky130CornerTb, Ihp130CornerTb)

SIMULATORS = ["ngspice", pytest.param("vacask", marks=pytest.mark.vacask)]

#: (simulator, case) -> reason. Such a case must raise SimulatorUnsupported.
UNSUPPORTED = {
    ("vacask", "Iexpr"): "The expression is in ngspice syntax.",
    ("vacask", "ihp130.Svaricap"): "The model converted by sg13g2tovc has a voltage-dependent resistance.",
    ("vacask", "sky130.NmosG5v0d16v0"): "Deviates from ngspice by 16%.",
    ("vacask", "sky130.NmosLatch"): "BSIM3 3.2 model, run on BSIM3 3.3: deviates from ngspice by 26%.",
    ("vacask", "sky130.PmosPass"): "BSIM3 3.2 model, run on BSIM3 3.3: does not converge.",
    ("vacask", "sky130.RfNmos"): "VACASK's ngspice reader fails on the model file.",
    ("vacask", "sky130.RfPmos"): "VACASK's ngspice reader fails on the model file.",
}

#: (simulator, case) -> tolerance, replacing the test's default of the same
#: kind (relative unless noted). At most 10% relative: larger deviations
#: make a case unsupported.
TOLERANCE = {
    # The parasitic diodes of the p+ diffusion resistor to its well conduct
    # on ngspice only. They are forward biased in this test (well on vss);
    # with the well on the higher potential, both agree.
    ("vacask", "sky130.Rpd"): 0.1,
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
    lib_test.check_resdiv_hier_op(simulate(lib_test.ResdivHierTb(), simulator, op))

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

@pytest.mark.parametrize("tb_cls", [lib_test.AcRC, lib_test.SineRL])
def test_ac(simulator, tb_cls):
    tb = tb_cls()
    h = simulate(tb, simulator, lambda tb, sim: sim.ac("dec", 10, 1, "1G"))
    assert list(h.out.voltage) == pytest.approx(tb.expected_out(h.freq), rel=0.02)

def test_dependent_sources(simulator):
    lib_test.check_dependent_sources(simulate(lib_test.DependentSourceTb(), simulator, op))

def test_expr_source(simulator):
    h = supported(simulator, "Iexpr", lambda: simulate(lib_test.ShuntTb(), simulator,
        lambda tb, sim: sim.dc_sweep(tb.schematic.vin, 0, 5, 11)))
    if h is not None:
        lib_test.check_shunt(h)

def test_mos_op_save_params(simulator):
    """generic_mos source follower, with the device parameters."""
    for vin, expected in lib_test.SOURCE_FOLLOWER_OUT.items():
        h = simulate(lib_test.NmosSourceFollowerTb(vin=vin), simulator,
            lambda tb, sim: sim.op(save_params=True))
        assert h.o.voltage[0] == pytest.approx(expected, rel=tol(simulator, "source_follower", 1e-6))
        assert h.I0.params['gm'].value[0] > 0

def test_dc_sweep(simulator):
    h = simulate(lib_test.InvTb(), simulator, lambda tb, sim: sim.dc_sweep(
        tb.schematic.i_in, 0, tb.schematic.i_vdd.symbol.cell.dc, 251))
    assert h.sweep.quantity == Quantity.VOLTAGE
    lib_test.check_inv_dc_sweep(h, tol=tol(simulator, "inv_dc_sweep", 5e-4))

@pytest.mark.ihp130
def test_temp_sweep(simulator):
    h = simulate(Ihp130CornerTb(), simulator, lambda tb, sim: sim.temp_sweep(-40, 125, 4))
    assert h.sweep.quantity == Quantity.TEMPERATURE
    assert list(h.sweep) == pytest.approx([-40, 15, 70, 125])
    assert len(h.i_vdc.p.current) == 4

# PDK devices
# -----------

def device_case(cell) -> str:
    """The case of a PDK device: <PDK module>.<class>, e.g. sky130.Rpd."""
    return f"{type(cell).__module__.rsplit('.', 1)[-1]}.{type(cell).__name__}"

@pytest.mark.ihp130
@pytest.mark.parametrize("cell,volts,conns,expected", IHP130_DEVICE_OP)
def test_ihp130_device_op(simulator, cell, volts, conns, expected):
    case = device_case(cell)
    i = supported(simulator, case, lambda: supply_current(cell, volts, simulator=simulator, **conns))
    if i is not None:
        assert i == pytest.approx(expected, rel=tol(simulator, case, 0.02))

@pytest.mark.ihp130
@pytest.mark.parametrize("cell,conns,expected", IHP130_DEVICE_AC)
def test_ihp130_device_ac(simulator, cell, conns, expected):
    case = device_case(cell)
    i = supported(simulator, case, lambda: supply_current(cell, "1", 1e6, simulator=simulator, **conns))
    if i is not None:
        assert i / (2 * math.pi * 1e6) == pytest.approx(expected, rel=tol(simulator, case, 0.02))

@pytest.mark.parametrize("cell,expected_r", SKY130_RESISTOR_OP)
def test_sky130_resistor_op(simulator, cell, expected_r):
    i = supply_current(cell, 1, simulator=simulator, **resistor_conns(cell))
    assert 1 / i == pytest.approx(expected_r, rel=tol(simulator, device_case(cell), 0.02))

@pytest.mark.parametrize("cell,expected_c", SKY130_CMIM_AC)
def test_sky130_cmim_ac(simulator, cell, expected_c):
    i = supply_current(cell, 1, 1e6, simulator=simulator, p="vdd", n="vss")
    assert i / (2 * math.pi * 1e6) == pytest.approx(expected_c, rel=0.02)

@pytest.mark.parametrize("cell,expected_i", SKY130_DIODE_OP)
def test_sky130_diode_op(simulator, cell, expected_i):
    i = supply_current(cell, R("0.8"), simulator=simulator, p="vdd", n="vss")
    assert i == pytest.approx(expected_i, rel=0.05)

@pytest.mark.parametrize("cell,expected_i", SKY130_MOS_OP)
def test_sky130_mos_op(simulator, cell, expected_i):
    case = device_case(cell)
    i = supported(simulator, case, lambda: supply_current(cell, 1, simulator=simulator, **MOS_CONNS))
    if i is not None:
        assert i == pytest.approx(expected_i, rel=tol(simulator, case, 0.05))

@pytest.mark.parametrize("cell,conn,expected_i", SKY130_FIXED_DEVICE_OP)
def test_sky130_fixed_device_op(simulator, cell, conn, expected_i):
    case = device_case(cell)
    i = supported(simulator, case, lambda: supply_current(cell, 1, simulator=simulator, **fixed_conns(conn)))
    if i is not None:
        assert i > 0
        if expected_i is not None:
            assert i == pytest.approx(expected_i, rel=tol(simulator, case, 0.05))

def corner_current(tb, simulator, corner) -> float:
    return abs(simulate(tb, simulator, op, corner=corner).i_vdc.p.current[0])

def test_sky130_corners(simulator):
    from ordec.lib import sky130
    tb = Sky130CornerTb()
    tt = corner_current(tb, simulator, None)
    assert corner_current(tb, simulator, sky130.Corner.FF) > tt > corner_current(tb, simulator, sky130.Corner.SS)

@pytest.mark.ihp130
def test_ihp130_corners(simulator):
    from ordec.lib import ihp130
    tb = Ihp130CornerTb()
    tt = corner_current(tb, simulator, None)
    assert corner_current(tb, simulator, ihp130.Corner(mos="ff")) > tt > corner_current(tb, simulator, ihp130.Corner(mos="ss"))

# Example circuits
# ----------------

def oscillation_frequency(time, values) -> float:
    """Frequency from the rising crossings of the mid level in the second half."""
    t, v = list(time), list(values)
    half = [i for i, x in enumerate(t) if x > t[-1] / 2]
    mid = (max(v[i] for i in half) + min(v[i] for i in half)) / 2
    crossings = [t[i - 1] + (mid - v[i - 1]) * (t[i] - t[i - 1]) / (v[i] - v[i - 1])
        for i in half[1:] if v[i - 1] < mid <= v[i]]
    return (len(crossings) - 1) / (crossings[-1] - crossings[0])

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
    pytest.param("amp", "AmpTb", lambda tb, sim: sim.ac("dec", 10, "1M", "1G"),
        lambda h: [abs(h.vout.voltage[0]), abs(h.vout.voltage[-1])], [2.64894, 0.0145082],
        id="amp", marks=pytest.mark.ihp130),
    pytest.param("stdcells", "InvTb",
        lambda tb, sim: sim.dc_sweep(tb.schematic.i_in, 0, tb.schematic.i_vdd.symbol.cell.dc, 100),
        lambda h: [h.o.voltage[0], h.o.voltage[50]], [1.2, 0.595882],
        id="stdcells", marks=pytest.mark.ihp130),
    pytest.param("vco_pseudodiff", "VcoTb", lambda tb, sim: sim.tran("10p", "30n"),
        lambda h: [oscillation_frequency(h.time, h.out_p[0].voltage)], [4.30301e8],
        id="vco_pseudodiff", marks=pytest.mark.ihp130),
]

@pytest.mark.parametrize("module,testbench,analysis,values,expected", EXAMPLES)
def test_example(simulator, module, testbench, analysis, values, expected):
    tb = getattr(importlib.import_module(f"ordec.examples.{module}"), testbench)()
    h = simulate(tb, simulator, analysis)
    assert values(h) == pytest.approx(expected, rel=tol(simulator, module, 1e-3), abs=1e-6)
