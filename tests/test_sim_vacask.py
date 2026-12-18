# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""VACASK backend; the simulation results are checked by test_simulators."""

import threading
import time
from textwrap import dedent

import pytest

from ordec.core import *
from ordec.core.genrun import GenRun, GenCancelled
from ordec.sim import NgspiceOptions, VacaskOptions
from ordec.sim.vacask import vacask_batch, VacaskError
from .lib import sim as lib_test

pytestmark = pytest.mark.vacask


def test_netlist():
    h = SimHierarchy.from_schematic(lib_test.ResdivFlatTb().schematic)
    sim = h.simulate(simulator="vacask", temp=80, tran_method="gear")
    sim.op()
    assert sim.netlister.out() == dedent("""\
        resdivflattb
        load "resistor.osdi"
        model vsource vsource
        model resistor resistor
        vi0 (vss 0) vsource dc=0
        vi1 (vdd_ac vss) vsource dc=1.0e0
        vi1_ac (vdd vdd_ac) vsource mag=1.0e0
        ri2 (a vss) resistor r=1.0e2
        ri3 (b a) resistor r=1.0e2
        ri4 (vdd b) resistor r=1.0e2
        control
          abort always
          options temp=8.0e1 tran_method="gear"
          save default
          save p('ri2', i)
          save p('ri3', i)
          save p('ri4', i)
          analysis sim op
        endc
        """)


def test_options():
    with pytest.raises(TypeError):
        VacaskOptions(op_itl="50")
    with pytest.raises(ValueError):
        VacaskOptions(tran_method="foo")
    h = SimHierarchy.from_schematic(lib_test.ResdivFlatTb().schematic)
    with pytest.raises(TypeError, match="VacaskOptions"):
        h.simulate(simulator="vacask", options=NgspiceOptions())
    with pytest.raises(TypeError):
        h.simulate(simulator="vacask", method="gear") # an ngspice option
    with pytest.raises(ValueError, match="Unknown simulator"):
        h.simulate(simulator="spice3")


def test_error():
    netlist = dedent("""\
        bad netlist
        x0 (1 2) nonexistent_subckt
        control
          abort always
          analysis sim op
        endc
        """)
    with pytest.raises(VacaskError, match="nonexistent_subckt"):
        vacask_batch(netlist)


def test_progress_and_cancel():
    netlist = dedent("""\
        batch cancel test
        load "resistor.osdi"
        load "capacitor.osdi"
        model vsource vsource
        model resistor resistor
        model capacitor capacitor
        v1 (in 0) vsource type="pulse" val0=0 val1=1 rise=1u fall=1u width=1m period=2m
        r1 (in out) resistor r=1k
        c1 (out 0) capacitor c=1u
        control
          abort always
          analysis sim tran step=10n stop=10 maxstep=10n
        endc
        """)
    events = []
    run = GenRun(on_progress=lambda t: events.append(t['status']))
    result = []
    def worker():
        try:
            with run.activate():
                vacask_batch(netlist, tran_tstop=R(10))
        except GenCancelled:
            result.append("cancelled")
    t = threading.Thread(target=worker)
    t.start()
    time.sleep(1.0) # let VACASK get going
    run.request_cancel()
    t.join(timeout=10)
    assert not t.is_alive()
    assert result == ["cancelled"]
    assert "Transient simulation" in events
