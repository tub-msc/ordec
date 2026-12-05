# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""High-level simulation interface bridging ORDB and the simulators.

Simulator takes a SimHierarchy, netlists it for the selected simulator
(ngspice or VACASK), runs the simulator in batch mode and maps the rawfile
results back onto SimNet, SimPin and SimParam nodes."""

import logging
from typing import Literal

logger = logging.getLogger(__name__)

from ..core import *
from ..core.context import NodeContext
from .ngspice import Ngspice

#: Simulator name -> backend class. A backend implements the
#: simulator-specific parts of Simulator (see Ngspice).
SIMULATORS = {
    'ngspice': Ngspice,
}


class SimulatorUnsupported(Exception):
    """A cell or analysis that the selected simulator does not support."""


class Simulator:
    """Batch-mode circuit simulator.

    Netlists a SimHierarchy for the selected simulator, runs it in batch
    mode (streaming results to disk), and maps rawfile results back onto
    SimNet, SimPin and SimParam nodes. Prefer the
    :meth:`SimHierarchy.simulate` convenience method over constructing this
    directly, e.g. ``simhier.simulate().op()`` instead of
    ``Simulator(simhier).op()``.

    Args:
        simhier: The simulation hierarchy to simulate.
        simulator: Name of the simulator, a key of SIMULATORS ("ngspice"
            or "vacask").
        enable_savecurrents: Record pin currents of leaf devices.
        corner: Process corner, interpreted by the PDK in use (e.g.
            :class:`ordec.lib.ihp130.Corner` for ihp130 or
            :class:`ordec.lib.sky130.Corner` for sky130). None selects the
            PDK's typical corner.
        options: Simulator options of the class matching simulator
            (:class:`NgspiceOptions` for ngspice). None keeps the
            simulator's defaults.
    """

    def __init__(self, simhier: SimHierarchy, simulator: str = "ngspice",
            enable_savecurrents: bool = True, corner=None, options=None):
        try:
            backend_class = SIMULATORS[simulator]
        except KeyError:
            raise ValueError(f"Unknown simulator {simulator!r}, expected one"
                f" of {', '.join(map(repr, SIMULATORS))}.") from None
        self.backend = backend_class()
        if options is None:
            options = backend_class.options_class()
        elif not isinstance(options, backend_class.options_class):
            raise TypeError(f"Simulator {simulator!r} takes options of type"
                f" {backend_class.options_class.__name__}, not {options!r}.")

        self.simhier = simhier
        self.top = self.simhier.schematic
        self.directory = Directory()

        progress("Netlisting")
        self.netlister = self.backend.netlister(self.directory,
            enable_savecurrents, corner, options)
        self.netlister.netlist_hier(self.top)

    def hier_simobj_of_name(self, name: str) -> SimInstance|SimNet:
        return self.netlister.hier_simobj_of_name(self.simhier, name)

    def ctx(self):
        """Return a context for ORD simulation view generators."""
        return NodeContext(self)

    def _add_saves(self, save_params):
        leaves = [(self.netlister.name_hier_simobj(si), si.eref.symbol.cell)
            for si in self.simhier.all(SimInstance) if si.schematic is None]
        self.backend.add_saves(self.netlister, leaves, save_params)

    def _store_results(self, sim_array: SimArray):
        """Assign result columns to SimNet/SimPin/SimParam nodes."""
        sim_type = self.simhier.sim_type
        if not sim_array.fields:
            raise ValueError("Simulation returned no fields")

        # The independent variable is field 0 in the rawfile, except for
        # op results, which have none. All result columns of the run
        # share this axis; it is stored once, as a SimScale node.
        if sim_type == SimType.OP:
            data_fields = list(enumerate(sim_array.fields))
        else:
            scale = sim_array.column(0)
            # AC rawfiles store the frequency scale as complex with zero
            # imaginary part; .real is a zero-copy f8 view into the same
            # buffer.
            if scale.dtype == 'c16':
                scale = scale.real
            self.simhier % SimScale(pos=0, column=scale)
            data_fields = list(enumerate(sim_array.fields))[1:]

        for i, f in data_fields:
            fid = f.fid
            column = sim_array.column(i)
            node_name, subname = self.backend.signal_name(fid)
            try:
                sense = None
                if subname == "branch":
                    sense = self.netlister.sense_of_name(self.simhier, node_name)
                if sense is not None:
                    siminstance, pin = sense
                    simpin = self.simhier % SimPin(instance=siminstance, eref=pin)
                    simpin.current = column
                elif subname is None:
                    simnet = self.hier_simobj_of_name(node_name)
                    simnet.voltage = column
                else:
                    # Try progressively shorter paths for internal model nodes
                    siminstance = None
                    remaining_path = []
                    parts = node_name.split(".")
                    for plen in range(len(parts), 0, -1):
                        try_path = ".".join(parts[:plen])
                        try:
                            siminstance = self.hier_simobj_of_name(try_path)
                            remaining_path = parts[plen:]
                            break
                        except KeyError:
                            continue
                    if siminstance is None:
                        continue

                    if remaining_path:
                        full_subname = ".".join(remaining_path) + "#" + subname
                    else:
                        full_subname = subname

                    # siminstance can be a hierarchical cell here; only leaf
                    # cells carry the netlisting hooks.
                    cell = siminstance.eref.symbol.cell
                    is_leaf = isinstance(cell, SimLeafCell)
                    if is_leaf:
                        pin_map = self.backend.current_pins(cell)
                    else:
                        pin_map = {}

                    if subname in pin_map and not remaining_path:
                        pin = getattr(siminstance.eref.symbol, pin_map[subname])
                        existing = list(self.simhier.all(
                            SimPin.instance_eref_idx.query((siminstance, pin))))
                        if existing:
                            logger.warning(
                                "duplicate current signal %r for %s, skipping",
                                fid, node_name)
                            continue
                        simpin = self.simhier % SimPin(instance=siminstance, eref=pin)
                        simpin.current = column
                    elif siminstance.schematic is not None and not remaining_path:
                        pin = None
                        try:
                            net = siminstance.schematic[subname]
                            if hasattr(net, 'pin') and net.pin is not None:
                                pin = net.pin
                        except (KeyError, AttributeError, QueryException):
                            pass
                        if pin is None:
                            continue
                        existing = list(self.simhier.all(
                            SimPin.instance_eref_idx.query((siminstance, pin))))
                        if existing:
                            continue
                        simpin = self.simhier % SimPin(instance=siminstance, eref=pin)
                        simpin.current = column
                    elif ":" in fid:
                        # Port currents (i(inst:port)) that couldn't be mapped to SimPins
                        continue
                    else:
                        # Parameters of a device wrapped in a PDK model
                        # subcircuit belong to the wrapping instance:
                        if is_leaf:
                            internal = self.backend.internal_device(cell)
                            if internal is not None and remaining_path == [internal]:
                                full_subname = subname
                        simparam = self.simhier % SimParam(
                            instance=siminstance, name=full_subname)
                        simparam.value = column
            except KeyError:
                # Signals without a counterpart in the SimHierarchy, e.g.
                # internal nodes of device models.
                continue

    def _run(self, tran_tstop=None):
        self._store_results(self.backend.run(self.netlister, tran_tstop))

    def op(self, save_params=False):
        self.simhier.sim_type = SimType.OP
        self._add_saves(save_params)
        self.backend.add_op(self.netlister)
        self._run()

    def tran(self, tstep, tstop, tstart=R(0), tmax=None, uic=False,
             save_params=False):
        """
        Run a transient analysis (ngspice ``.tran``).

        Args:
            tstep: Output/save interval in seconds (not the internal step).
            tstop: Stop time in seconds.
            tstart: Time at which output recording starts; the simulation
                itself always begins at t=0.
            tmax: Optional cap on the internal timestep in seconds.
            uic: "Use initial conditions": skip the initial DC operating
                point and start from the ``ic=`` values of capacitors and
                inductors (e.g. Cap.ic, Cmim.ic); all other node voltages
                start at 0. Useful to precharge a state deterministically
                or when the DC solution is ill-defined (oscillators).
            save_params: Also record the device parameters listed by each
                leaf cell (ngspice_save_params etc.).
        """
        self.simhier.sim_type = SimType.TRAN
        self._add_saves(save_params)
        self.backend.add_tran(self.netlister, R(tstep), R(tstop), R(tstart),
            None if tmax is None else R(tmax), uic)
        self._run(tran_tstop=R(tstop))

    def ac(self, scheme: Literal["dec", "oct", "lin"], n: int,
           fstart: R, fstop: R, save_params=False):
        if scheme not in ("dec", "oct", "lin"):
            raise ValueError(f"Invalid AC scheme {scheme!r}.")
        self.simhier.sim_type = SimType.AC
        self._add_saves(save_params)
        self.backend.add_ac(self.netlister, scheme, n, R(fstart), R(fstop))
        self._run()

    def dc_sweep(self, source, vstart, vstop, step_count: int, save_params=False):
        """
        DC sweep of the DC value of source (a SchemInstance of an
        independent source) from vstart to vstop in step_count points.
        """
        if step_count < 2:
            raise ValueError("step_count must be >= 2")
        source_name = self.directory.existing_name_node(source)
        self.simhier.sim_type = SimType.DCSWEEP
        self._add_saves(save_params)
        self.backend.add_dc_sweep(self.netlister, source_name,
            R(vstart), R(vstop), step_count)
        self._run()

    def temp_sweep(self, start, stop, step_count: int, save_params=False):
        """
        DC sweep over temperate variable (ngspice ``.dc temp``) from ``start``
        to ``stop`` degrees C in ``step_count`` points. The optional
        ``options.temp`` given to :class:`Simulator` is overridden by this
        sweep.
        """
        if step_count < 2:
            raise ValueError("step_count must be >= 2")
        self.simhier.sim_type = SimType.DCSWEEP
        self._add_saves(save_params)
        self.backend.add_temp_sweep(self.netlister, R(start), R(stop), step_count)
        self._run()
