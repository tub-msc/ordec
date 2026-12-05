# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import pytest
from textwrap import dedent
from ordec.schematic import Netlister, NgspiceOptions
from ordec.core import R
from .lib import sim as lib_test
from .lib.sim import expected_pwl_value, expected_pulse_value, expected_sin_value
from ordec.core import *

# Helper functions
# ----------------


def assert_simcolumn(col, expected, tol=0.01):
    """Assert that a SimColumn matches expected values within relative tolerance.

    Args:
        col: SimColumn to check.
        expected: List of expected float values.
        tol: Maximum allowed relative error (default 1%).
    """
    assert len(col) == len(expected), f"length mismatch: {len(col)} != {len(expected)}"
    for i, (got, exp) in enumerate(zip(col, expected)):
        if exp == 0:
            assert got == 0, f"[{i}] expected 0, got {got:.3e}"
        else:
            rel = abs((got - exp) / exp)
            assert rel <= tol, (
                f"[{i}] {got:.3e} differs from {exp:.3e} by {rel:.1%} (tol {tol:.1%})"
            )


def plot_trans(time_s, traces, outfile, time_scale=1e6, time_unit="us"):
    """Plot transient traces.

    Args:
        time_s: Iterable of time values in seconds.
        traces: Dict of trace name -> iterable values.
        outfile: Output image path.
        time_scale: Multiplier for time axis (default: to microseconds).
        time_unit: Label for time axis unit.
    """
    import numpy as np
    import matplotlib.pyplot as plt

    t = np.array(time_s) * time_scale
    fig, ax = plt.subplots(figsize=(8, 4))
    for name, values in traces.items():
        ax.plot(t, np.array(values), label=name)
    ax.set_xlabel(f"Time ({time_unit})")
    ax.set_ylabel("Value")
    ax.legend()
    ax.grid(True)
    fig.tight_layout()
    fig.savefig(outfile)
    plt.close(fig)


def plot_bode(freq_hz, response, outfile):
    """Plot Bode magnitude/phase from complex frequency response."""
    import numpy as np
    import matplotlib.pyplot as plt

    f = np.array(freq_hz)
    h = np.array(list(response))
    mag_db = 20 * np.log10(np.abs(h))
    phase_deg = np.degrees(np.angle(h))

    fig, (ax_mag, ax_phase) = plt.subplots(2, 1, figsize=(8, 6), sharex=True)
    ax_mag.semilogx(f, mag_db)
    ax_mag.set_ylabel("Magnitude (dB)")
    ax_mag.grid(True)
    ax_phase.semilogx(f, phase_deg)
    ax_phase.set_xlabel("Frequency (Hz)")
    ax_phase.set_ylabel("Phase (deg)")
    ax_phase.grid(True)
    fig.tight_layout()
    fig.savefig(outfile)
    plt.close(fig)

# Passive & ideal components
# --------------------------

def test_sim_op_flat():
    tb = lib_test.ResdivFlatTb()
    h = tb.sim_op
    assert h.a.voltage[0] == pytest.approx(1.0 / 3.0, abs=1e-12)
    assert h.b.voltage[0] == pytest.approx(2.0 / 3.0, abs=1e-12)

def test_sim_op_hier():
    lib_test.check_resdiv_hier_op(lib_test.ResdivHierTb().sim_op)


def test_sim_vpwltb_tran():
    tb = lib_test.VpwlTb()
    h = tb.sim_tran
    for t, out_v in zip(h.time, h.out.voltage):
        assert out_v == pytest.approx(expected_pwl_value(t), abs=1e-6)


def test_sim_ipwltb_tran():
    tb = lib_test.IpwlTb()
    h = tb.sim_tran
    for t, res_i in zip(h.time, h.res.p.current):
        assert res_i == pytest.approx(expected_pwl_value(t), abs=1e-8)


def test_sim_vpulsetb_tran():
    tb = lib_test.VpulseTb()
    src = tb.schematic.vsrc.symbol.cell
    h = tb.sim_tran
    for t, out_v in zip(h.time, h.out.voltage):
        expected = expected_pulse_value(t, src)
        assert out_v == pytest.approx(expected, abs=1e-6)


def test_sim_ipulsetb_tran():
    tb = lib_test.IpulseTb()
    src = tb.schematic.isrc.symbol.cell
    h = tb.sim_tran
    for t, res_i in zip(h.time, h.res.p.current):
        expected = expected_pulse_value(t, src)
        assert res_i == pytest.approx(expected, abs=1e-8)


def test_sim_vsintb_tran():
    tb = lib_test.VsinTb()
    src = tb.schematic.vsrc.symbol.cell
    h = tb.sim_tran
    for t, out_v in zip(h.time, h.out.voltage):
        expected = expected_sin_value(t, src)
        assert out_v == pytest.approx(expected, abs=1e-6)


def test_sim_isintb_tran():
    tb = lib_test.IsinTb()
    src = tb.schematic.isrc.symbol.cell
    h = tb.sim_tran
    for t, res_i in zip(h.time, h.res.p.current):
        expected = expected_sin_value(t, src)
        assert res_i == pytest.approx(expected, abs=1e-8)


def test_source_ac_spec_netlist():
    """Sources netlist an AC stimulus only when ac_mag is set explicitly.

    In an AC analysis the stimuli of all sources superpose, so sources without
    ac_mag (including pulse sources, which used to inject an implicit AC spec)
    must not emit an "ac" specification.
    """
    for tb_cls in [
        lib_test.VpulseTb, lib_test.IpulseTb,
        lib_test.VsinTb, lib_test.IsinTb,
        lib_test.VpwlTb, lib_test.IpwlTb,
    ]:
        nl = Netlister(Directory())
        nl.netlist_hier(tb_cls().schematic)
        assert " ac " not in nl.out(), f"unexpected AC spec in {tb_cls.__name__}"

    tb = lib_test.SineRL()
    src = tb.schematic.vsrc.symbol.cell
    nl = Netlister(Directory())
    nl.netlist_hier(tb.schematic)
    assert f" ac {src.ac_mag.compat_str()} {src.ac_phase.compat_str()} " in nl.out()


def test_sim_acrc_ac():
    tb = lib_test.AcRC()
    h = tb.sim_ac
    assert_simcolumn(h.out.voltage, tb.expected_out(h.freq), tol=0.02)


def test_sim_sinerl_ac():
    tb = lib_test.SineRL()
    h = tb.sim_ac
    assert_simcolumn(h.out.voltage, tb.expected_out(h.freq), tol=0.02)


def test_sim_pulsedrc_tran():
    tb = lib_test.PulsedRC()
    src = tb.schematic.vsrc.symbol.cell
    tau = float(tb.schematic.res.symbol.cell.r) * float(tb.schematic.cap.symbol.cell.c)

    h = tb.sim_tran
    expected_inp = [expected_pulse_value(t, src) for t in h.time]
    for got, exp in zip(h.inp.voltage, expected_inp):
        assert got == pytest.approx(exp, abs=1e-6)

    # Simple discrete RC update (backward Euler) on sampled Vin.
    expected_out = [float(h.out.voltage[0])]
    for i in range(1, len(h.time)):
        dt = float(h.time[i] - h.time[i - 1])
        alpha = dt / tau
        vin = expected_pulse_value(float(h.time[i]), src)
        y_prev = expected_out[-1]
        expected_out.append((y_prev + alpha * vin) / (1.0 + alpha))

    for got, exp in zip(h.out.voltage, expected_out):
        assert got == pytest.approx(exp, abs=0.07)


def test_sim_dependent_sources():
    lib_test.check_dependent_sources(lib_test.DependentSourceTb().sim_op)


def test_sim_iexpr_shunt():
    lib_test.check_shunt(lib_test.ShuntTb().sim_dc)
    with pytest.raises(ValueError, match="unknown pin 'x'"):
        Netlister(Directory()).netlist_hier(lib_test.ShuntTb(expr="V(p,x)").schematic)


def test_netlist_options():
    options = NgspiceOptions(temp=80, reltol="1e-4", itl4=50, method="gear", solver="klu", noopac=True)
    h = SimHierarchy.from_schematic(lib_test.ResdivFlatTb().schematic)
    assert dedent("""\
        .option temp=8.0e1
        .option reltol=1.0e-4
        .option itl4=50
        .option method=gear
        .option klu
        .option noopac
        """) in h.simulate(options=options).netlister.out()
    with pytest.raises(TypeError):
        h.simulate(options=options, reltol="1e-4")
    with pytest.raises(TypeError):
        NgspiceOptions(reltl=1e-4)
    with pytest.raises(TypeError):
        NgspiceOptions(itl4="50")
    for kwargs in [dict(method="foo"), dict(reltol=0), dict(gmin=-1), dict(xmu=2), dict(temp=-500)]:
        with pytest.raises(ValueError):
            NgspiceOptions(**kwargs)
    # Out-of-range value, which ngspice reports only as warning:
    from ordec.sim.ngspice import NgspiceError
    h = SimHierarchy.from_schematic(lib_test.ResdivFlatTb().schematic)
    with pytest.raises(NgspiceError, match="maxord"):
        h.simulate(maxord=10).op()


# generic_mos tests
# -----------------

def test_generic_mos_netlister():
    nl = Netlister(Directory())
    nl.netlist_hier(lib_test.NmosSourceFollowerTb(vin=2).schematic)
    netlist = nl.out()

    assert netlist.count('.model nmosgeneric NMOS level=1') == 1
    assert netlist.count('.model pmosgeneric PMOS level=1') == 1

def test_generic_mos_nmos_sourcefollower():
    for vin, expected in lib_test.SOURCE_FOLLOWER_OUT.items():
        h = lib_test.NmosSourceFollowerTb(vin=vin).sim_op
        assert h.o.voltage[0] == pytest.approx(expected, abs=1e-6)

def test_op_save_params():
    tb = lib_test.NmosSourceFollowerTb(vin=2)
    h = tb.sim_op
    nmos = h.I0
    assert nmos.params['gm'].value[0] > 0
    assert nmos.params['gm'].value.quantity == Quantity.ADMITTANCE
    assert nmos.params['gds'].value[0] == pytest.approx(0)

    # Test SimParam in to_numpy include list (only gm, no other fields)
    arr = h.to_numpy(include=[nmos.params['gm']])
    assert arr.dtype.names == ("I0.params['gm'].value",)
    assert arr["I0.params['gm'].value"][0] == nmos.params['gm'].value[0]

def test_op_save_params_nested():
    """Devices below the top level need their device type letter prefixed.

    The inverter's mosfets sit inside the i_inv subcircuit. Without the
    "m." prefix ngspice accepts the save directive but reports zeros for
    every parameter, so check the name here: both devices are biased off,
    which makes the values themselves legitimately ~0.
    """
    tb = lib_test.InvTb()
    h = tb.sim_op
    assert h.i_inv.pd.params['gm'].value.name == "@m.xi_inv.mpd[gm]"

def test_generic_mos_inv_dc_sweep():
    tb = lib_test.InvTb()
    h = tb.sim_dc
    assert h.sim_type == SimType.DCSWEEP
    lib_test.check_inv_dc_sweep(h)


# SKY130 tests
# ------------

def test_sky130_inv_dc_sweep():
    tb = lib_test.InvSkyTb()
    h = tb.sim_dc
    assert h.sim_type == SimType.DCSWEEP
    # vin=0 -> output ~5V
    assert h.o.voltage[0] == pytest.approx(4.999999973187308, abs=1e-10)
    # vin=2.5 -> midpoint
    assert h.o.voltage[125] == pytest.approx(1.9806063550640076, abs=1e-6)
    # vin=5 -> output ~0V
    assert h.o.voltage[-1] == pytest.approx(0.00012158997833462999, abs=1e-10)

def test_sky130_nmos_out_of_range():
    # Out-of-range dimensions fail at cell construction (params_check),
    # before ngspice's model binning would reject them.
    from ordec.core import ParameterError
    from ordec.lib import sky130

    with pytest.raises(ParameterError):
        sky130.Nmos(l="100n", w="250n")

# IHP130 tests
# ------------

@pytest.mark.ihp130
def test_ihp130_inv_op_save_params():
    """Device parameters of mosfets wrapped in a PSP103 model subcircuit.

    These are only reachable as @n.<path>.<inner device>[param]; addressing
    the subcircuit call instead yields zeros for every parameter. vth is
    checked because it holds regardless of bias (both devices are off).
    """
    tb = lib_test.InvIhpTb()
    h = tb.sim_op
    assert h.i_inv.pd.params['vth'].value.name == \
        "v(@n.xi_inv.xpd.nsg13_lv_nmos[vth])"
    assert h.i_inv.pd.params['vth'].value[0] == pytest.approx(0.4484, abs=1e-3)
    # PSP103 reports the pmos threshold as a magnitude, hence positive:
    assert h.i_inv.pu.params['vth'].value[0] == pytest.approx(0.4599, abs=1e-3)

@pytest.mark.ihp130
def test_ihp130_inv_dc_sweep():
    tb = lib_test.InvIhpTb()
    h = tb.sim_dc
    assert h.sim_type == SimType.DCSWEEP
    # vin=0 -> output ~5V
    assert h.o.voltage[0] == pytest.approx(4.999573, abs=1e-4)
    # vin=5 -> output ~0V
    assert h.o.voltage[-1] == pytest.approx(0.00024556, abs=1e-5)
