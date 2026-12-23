# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import math
import pytest
from ordec.core import *
from ordec.core import SimHierarchy
from ordec.lib import Gnd, Res
from ordec.core.schema.simhier import SimHierarchySubcursor
from .lib import sim as lib_test

def my_simhier():
    schematic = lib_test.ResdivHierTb().schematic
    return SimHierarchy.from_schematic(schematic)

def test_setattr_setitem_delattr_delitem():
    simhier = my_simhier()

    with pytest.raises(TypeError):
        simhier.some_name = SimInstance()

    with pytest.raises(TypeError):
        simhier['some_name'] = SimInstance()
    
    with pytest.raises(TypeError):
        del simhier.some_name

    with pytest.raises(TypeError):
        del simhier['some_name']


def test_navigate_siminstances():
    """Test navigation through SimInstances."""
    simhier = my_simhier()

    siminst_I0 = simhier.subcursor().I0
    assert isinstance(siminst_I0, SimInstance)
    assert siminst_I0.eref == simhier.schematic.I0
    assert siminst_I0.parent_inst == None
    # Ensure that the .subcursor() call can be omitted:
    assert siminst_I0 == simhier.I0 == simhier['I0']
    assert siminst_I0.full_path_list() == ['I0']

    assert isinstance(simhier.I0.sub2, SimHierarchySubcursor)
    assert simhier.I0.sub2.simhierarchy == simhier
    assert simhier.I0.sub2.siminst == simhier.I0
    assert simhier.I0.sub2.node == lib_test.ResdivHier1().schematic.sub2
    assert simhier.I0.sub2 == simhier['I0']['sub2'] == simhier.I0.sub2

    siminst_I0_I2 = simhier.I0.sub2.I2
    assert isinstance(siminst_I0_I2, SimInstance)
    assert siminst_I0_I2.eref == lib_test.ResdivHier1().schematic.sub2.I2
    assert siminst_I0_I2.parent_inst == siminst_I0
    assert siminst_I0_I2.full_path_list() == ['I0', 'sub2', 'I2']

def test_from_schematic_viewgen_error():
    """An AttributeError in a subcell's schematic is not hidden."""
    class Broken(Cell):
        @viewgen_noctx
        def symbol(self):
            return Symbol(cell=self, outline=Rect4R(0, 0, 1, 1))

        @viewgen_noctx
        def schematic(self):
            return Schematic(cell=self).missing

    s = Schematic()
    s.inst = SchemInstance(Broken().symbol.portmap())
    with pytest.raises(AttributeError, match="missing"):
        SimHierarchy.from_schematic(s.freeze())

def test_navigate_simnets_nets():
    """Test navigation to SimNets pointing to Nets."""
    simhier = my_simhier()

    simnet_gnd = simhier.gnd
    assert isinstance(simnet_gnd, SimNet)
    assert simnet_gnd.eref == simhier.schematic.gnd
    assert simnet_gnd.parent_inst == None
    assert simnet_gnd.full_path_list() == ['gnd']

    simnet_I0_I2_t = simhier.I0.sub2.I2.t
    assert isinstance(simnet_I0_I2_t, SimNet)
    assert simnet_I0_I2_t.eref == lib_test.ResdivHier2(r=100).schematic.t
    assert simnet_I0_I2_t.parent_inst == simhier.I0.sub2.I2
    assert simnet_I0_I2_t.full_path_list() == ['I0', 'sub2', 'I2', 't']

    # Make sure that we can navigate with a symbol subcursor as well, even
    # if the schematic subcursor is available:
    assert simnet_I0_I2_t == simhier.I0.sub2.I2.subcursor_symbol().t

    # This is more interesting in a case where the pin name in the symbol
    # differs from the net name in the schemtic: 
    assert simhier.I0.subcursor_symbol().inputs.b == simhier.I0.b

def test_navigate_simnets_pins():
    """Test navigation to SimNets pointing to Pins."""
    simhier = my_simhier()

    simnet_I3_p = simhier.I3.p
    assert isinstance(simnet_I3_p, SimNet)
    assert simnet_I3_p.eref == Gnd().symbol.p
    assert simnet_I3_p.parent_inst == simhier.I3
    assert simnet_I3_p.full_path_list() == ['I3', 'p']

    simnet_I0_I2_I1_n = simhier.I0.sub2.I2.I1.n
    assert isinstance(simnet_I0_I2_I1_n, SimNet)
    assert simnet_I0_I2_I1_n.eref == Res(r=100).symbol.n
    assert simnet_I0_I2_I1_n.parent_inst == simhier.I0.sub2.I2.I1
    assert simnet_I0_I2_I1_n.full_path_list() == ['I0', 'sub2', 'I2', 'I1', 'n']

def test_no_simpins_before_simulation():
    """SimPin nodes are not created by from_schematic(); only by simulation."""
    simhier = my_simhier()
    assert list(simhier.all(SimPin)) == []


def test_export_no_sim_data():
    """Test that export methods raise ValueError when no simulation data."""
    simhier = my_simhier()
    with pytest.raises(ValueError, match="No simulation data"):
        simhier.to_numpy()
    with pytest.raises(ValueError, match="No simulation data"):
        simhier.write_csv("/tmp/test.csv")


def test_to_numpy_all():
    """Test to_numpy() with all node-mapped signals (include=None), raw names."""
    import numpy as np
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op
    arr = h.to_numpy(translate_names=False)
    assert isinstance(arr, np.ndarray)
    assert len(arr) == len(h.r.voltage)
    for sn in h.all(SimNet):
        if sn.voltage is not None:
            assert sn.voltage.name in arr.dtype.names
    for sp in h.all(SimPin):
        if sp.current is not None:
            assert sp.current.name in arr.dtype.names


def test_to_numpy_include():
    """Test to_numpy() with specific nodes in include, raw names."""
    import numpy as np
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op
    arr = h.to_numpy(include=[h.r, h.I2.p], translate_names=False)
    assert isinstance(arr, np.ndarray)
    assert len(arr) == len(h.r.voltage)
    assert h.r.voltage.name in arr.dtype.names
    assert h.I2.p.current.name in arr.dtype.names
    # DC op-point has no independent variable, so just 2 fields
    assert len(arr.dtype.names) == 2


def test_to_numpy_invalid_include():
    """Test to_numpy() raises TypeError for invalid include nodes."""
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op
    with pytest.raises(TypeError, match="SimNet, SimPin, or SimParam"):
        h.to_numpy(include=[h.I0])


def test_write_csv_all(tmp_path):
    """Test write_csv() with all node-mapped signals (include=None), raw names."""
    import csv
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op
    outfile = tmp_path / "sim_all.csv"
    h.write_csv(outfile, translate_names=False)
    with open(outfile) as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert len(rows) == len(h.r.voltage)
    for sn in h.all(SimNet):
        if sn.voltage is not None:
            assert sn.voltage.name in header


def test_write_csv_include(tmp_path):
    """Test write_csv() with specific nodes in include, raw names."""
    import csv
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op
    outfile = tmp_path / "sim_include.csv"
    h.write_csv(outfile, include=[h.r, h.I2.p], translate_names=False)
    with open(outfile) as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert len(rows) == len(h.r.voltage)
    assert h.r.voltage.name in header
    assert h.I2.p.current.name in header
    # DC op-point has no independent variable, so just 2 fields
    assert len(header) == 2


def test_to_numpy_with_time_axis():
    """Test to_numpy() includes time axis for transient simulation, raw names."""
    import numpy as np
    tb = lib_test.VpwlTb()
    h = tb.sim_tran
    assert h.time is not None
    # The writer stores the run's single axis once, as a SimScale node;
    # data columns and scale view into the same rawfile buffer.
    assert [s.pos for s in h.all(SimScale)] == [0]
    assert h.scales == (h.time,)
    assert h.scales[0] is h.time
    assert h.out.voltage._data is h.time._data
    assert len(h.out.voltage) == len(h.time)
    arr = h.to_numpy(include=[h.out], translate_names=False)
    assert h.time.name in arr.dtype.names
    assert h.out.voltage.name in arr.dtype.names
    # time + 1 voltage field
    assert len(arr.dtype.names) == 2
    # First column should be time
    assert arr.dtype.names[0] == h.time.name


def test_write_csv_with_time_axis(tmp_path):
    """Test write_csv() includes time axis for transient simulation, raw names."""
    import csv
    tb = lib_test.VpwlTb()
    h = tb.sim_tran
    assert h.time is not None
    outfile = tmp_path / "sim_tran.csv"
    h.write_csv(outfile, include=[h.out], translate_names=False)
    with open(outfile) as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)
    assert h.time.name in header
    assert h.out.voltage.name in header
    # time + 1 voltage field
    assert len(header) == 2
    # First column should be time
    assert header[0] == h.time.name


def test_to_numpy_ac_complex():
    """Test to_numpy() with AC simulation (complex values), raw names."""
    import numpy as np
    tb = lib_test.AcRC()
    h = tb.sim_ac
    assert h.freq is not None
    # The frequency scale is stored as a real view into the complex buffer:
    assert h.freq.dtype == 'f8'
    assert h.freq.quantity == Quantity.FREQUENCY
    arr = h.to_numpy(include=[h.out], translate_names=False)
    # freq + 1 voltage field
    assert len(arr.dtype.names) == 2
    assert arr.dtype.names[0] == h.freq.name
    vname = h.out.voltage.name
    assert vname in arr.dtype.names
    # AC data should be complex
    assert np.iscomplexobj(arr[vname])
    # Verify data integrity
    assert len(arr) == len(h.out.voltage)
    for i in range(min(5, len(arr))):
        assert arr[vname][i] == h.out.voltage[i]


def test_to_numpy_dc_sweep():
    """Test to_numpy() with DC sweep simulation, raw names."""
    import numpy as np
    tb = lib_test.InvTb()
    h = tb.sim_dc
    assert h.sim_type == SimType.DCSWEEP
    assert h.sweep is not None
    arr = h.to_numpy(include=[h.i, h.o], translate_names=False)
    # sweep + 2 voltage fields
    assert len(arr.dtype.names) == 3
    assert arr.dtype.names[0] == h.sweep.name
    assert h.i.voltage.name in arr.dtype.names
    assert h.o.voltage.name in arr.dtype.names
    # Verify data integrity
    assert len(arr) == len(h.i.voltage)
    for i in range(min(5, len(arr))):
        assert arr[h.i.voltage.name][i] == h.i.voltage[i]
        assert arr[h.o.voltage.name][i] == h.o.voltage[i]


def test_translate_names():
    """Test translate_names=True converts ngspice names to ORDB paths."""
    import numpy as np
    tb = lib_test.ResdivHierTb()
    h = tb.sim_op

    # Voltage and current translation
    arr = h.to_numpy(include=[h.r, h.I2.p])
    assert 'r.voltage' in arr.dtype.names
    assert 'I2.p.current' in arr.dtype.names
    assert h.r.voltage.name not in arr.dtype.names
    assert arr['r.voltage'][0] == h.r.voltage[0]
    assert arr['I2.p.current'][0] == h.I2.p.current[0]

    # Nested hierarchy paths
    arr = h.to_numpy(include=[h.I0.I0.I0.p])
    assert 'I0.I0.I0.p.current' in arr.dtype.names


def test_translate_names_axes(tmp_path):
    """Test that independent variable axes are translated correctly."""
    import csv
    import numpy as np

    # Transient: time axis
    h_tran = lib_test.VpwlTb().sim_tran
    arr = h_tran.to_numpy(include=[h_tran.out])
    assert arr.dtype.names[0] == 'time'
    assert 'out.voltage' in arr.dtype.names

    # AC: frequency axis
    h_ac = lib_test.AcRC().sim_ac
    arr = h_ac.to_numpy(include=[h_ac.out])
    assert arr.dtype.names[0] == 'frequency'

    # DC sweep: swept variables have no ORDB-side name and keep their
    # raw column name even when translating.
    h_sweep = lib_test.InvTb().sim_dc
    arr = h_sweep.to_numpy(include=[h_sweep.i])
    assert arr.dtype.names[0] == h_sweep.sweep.name == 'v(v-sweep)'

    # write_csv uses same translation
    outfile = tmp_path / "sim.csv"
    h_tran.write_csv(outfile, include=[h_tran.out])
    with open(outfile) as f:
        header = next(csv.reader(f))
    assert header == ['time', 'out.voltage']

def test_simhier_wire_roundtrip():
    """A simulated hierarchy round-trips over the wire: the SimScale
    axis and the result columns survive, viewing into one shared blob."""
    from ordec.core.wire import ExportTable, wire_decode

    h = lib_test.VpwlTb().sim_tran
    sg = h.subgraph
    ept = ExportTable()
    back = wire_decode(sg.wire_encode(ept), ept, sg.wire_deps(ept))
    assert back.subgraph == sg
    assert back.scales == h.scales
    assert list(back.out.voltage) == list(h.out.voltage)
    # All decoded columns view into the single transferred blob:
    assert back.out.voltage._data is back.time._data

def test_bode_helpers():
    """Test the pure mag_db/phase_deg helpers, including phase unwrap."""
    from ordec.sim import mag_db, phase_deg

    assert mag_db([10, 1, 0.1]) == pytest.approx([20.0, 0.0, -20.0])
    assert mag_db([0]) == pytest.approx([-6000.0])  # clamped to floor

    # Response circling through -170deg -> +170deg: raw phase jumps by
    # +340deg; unwrap turns that into a continuous -190deg.
    vals = [
        complex(math.cos(math.radians(a)), math.sin(math.radians(a)))
        for a in (0, -90, -170, 170)
    ]
    assert phase_deg(vals, unwrap=False) == pytest.approx([0, -90, -170, 170])
    assert phase_deg(vals) == pytest.approx([0, -90, -170, -190])


def test_bode_plot():
    """Test Bode report building from AC results, via the Report method
    (which lazily wraps ordec.sim.helpers.bode_plot)."""
    import cmath
    from ordec.core.schema import Report

    h = lib_test.AcRC().sim_ac
    report = Report()
    mag_plot, phase_plot = report.bode_plot(h.inp, h.out)
    assert [s.name for s in mag_plot.series()] == ["inp", "out"]
    assert mag_plot.group == phase_plot.group
    _, data = report.webdata_static()

    mag, phase = data["elements"]
    assert mag["ylabel"] == "Magnitude (dB)"
    assert phase["ylabel"] == "Phase (°)"
    for plot in (mag, phase):
        assert plot["element_type"] == "plot2d"
        assert plot["xscale"] == "log"
        assert plot["x"].tolist() == [f.real for f in h.freq]
        assert [s["name"] for s in plot["series"]] == ["inp", "out"]
    # Both plots share one PlotGroup for x-axis synchronization.
    assert mag["group"] == phase["group"] is not None

    out_v = list(h.out.voltage)
    assert mag["series"][1]["values"] == pytest.approx(
        [20 * math.log10(abs(v)) for v in out_v])
    assert phase["series"][1]["values"] == pytest.approx(
        [math.degrees(cmath.phase(v)) for v in out_v])


def test_bode_plot_ref():
    """Test that ref= divides all signals by the reference signal."""
    from ordec.core.schema import Report
    from ordec.sim import bode_plot

    h = lib_test.AcRC().sim_ac
    report = Report()
    bode_plot(report, h.out, ref=h.inp)
    _, data = report.webdata_static()

    mag = data["elements"][0]
    expected = [
        20 * math.log10(abs(v / r))
        for v, r in zip(h.out.voltage, h.inp.voltage)
    ]
    assert mag["series"][0]["values"] == pytest.approx(expected)


def test_plot2d_simnet_series():
    """Report.plot2d with bare SimNet/SimPin nodes: names derived from the
    node paths, values from the recorded columns, axis labels inferred
    from the column labels."""
    from ordec.core.schema import Report

    h = lib_test.VpwlTb().sim_tran
    report = Report()
    report.plot2d(h.time, h.out)
    report.plot2d(h.time, h.out, h.res.p)
    _, data = report.webdata_static()
    plot = data["elements"][0]
    assert plot["element_type"] == "plot2d"
    assert plot["x"] == pytest.approx(list(h.time))
    assert [s["name"] for s in plot["series"]] == ["out"]
    assert plot["series"][0]["values"] == pytest.approx(list(h.out.voltage))
    assert plot["xlabel"] == "Time (s)"
    assert plot["ylabel"] == "Voltage (V)"
    assert plot["height"] == "300px"
    # Mixed voltages and currents join the distinct column labels.
    mixed = data["elements"][1]
    assert [s["name"] for s in mixed["series"]] == ["out", "res.p"]
    assert mixed["ylabel"] == "Voltage (V), Current (A)"


def test_bode_plot_errors():
    from ordec.core.schema import Report
    from ordec.sim import bode_plot

    h_ac = lib_test.AcRC().sim_ac
    report = Report()
    with pytest.raises(ValueError, match="at least one signal"):
        bode_plot(report)
    with pytest.raises(TypeError, match="SimNet or SimPin"):
        bode_plot(report, ("raw", [1.0, 2.0]))
    # Signals from two different SimHierarchies must be rejected.
    h_other = lib_test.SineRL().sim_ac
    with pytest.raises(ValueError, match="same SimHierarchy"):
        bode_plot(report, h_ac.out, h_other.out)
    # Non-AC results have no frequency axis.
    h_tran = lib_test.VpwlTb().sim_tran
    with pytest.raises(ValueError, match="no AC results"):
        bode_plot(report, h_tran.out)
