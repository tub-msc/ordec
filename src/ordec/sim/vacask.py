# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""VACASK support: the VACASK backend of Simulator (class Vacask), its
netlister (VacaskNetlister) and options (VacaskOptions).

VACASK (https://codeberg.org/arpadbuermen/VACASK) reads a Spectre-like
netlist language; leaf cells netlist themselves through their vacask_*
hooks (see SimLeafCell). Each analysis writes a rawfile in the format of
ngspice's, but without vector types."""

import logging
import os
import tempfile
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal

from ..core import *
from ..schematic import Netlister
from .batch import parse_raw, run_batch, RawfileMonitor, SimulatorUnsupported

logger = logging.getLogger(__name__)


class VacaskError(Exception):
    pass


@dataclass(frozen=True, kw_only=True)
class VacaskOptions:
    """
    VACASK simulator options, written to the "options" line of the
    netlist's control block. Unset fields (None) keep VACASK's defaults
    (given in parentheses, see the VACASK manual for the rest). Real-valued
    fields accept anything R accepts, e.g. "1e-12", 1e-4 or R("1n").
    """
    temp: R|None = None #: Simulation temperature in degrees C (27).

    # Tolerances
    reltol: R|None = None #: Relative error tolerance (1e-3).
    abstol: R|None = None #: Absolute current error tolerance in A (1e-12).
    vntol: R|None = None #: Absolute voltage error tolerance in V (1e-6).
    chgtol: R|None = None #: Charge tolerance in C (1e-15).

    # Convergence aids
    gmin: R|None = None #: Minimum conductance across device junctions in S (1e-12).
    gshunt: R|None = None #: Conductance from every node to ground in S (0).
    minr: R|None = None #: Minimum resistance in ohm, smaller resistors are clamped (0).
    op_itl: int|None = None #: Operating point iteration limit (100).
    nr_damping: R|None = None #: Newton-Raphson step damping factor, 0 < x <= 1 (1).

    # Transient analysis
    tran_method: Literal["trap", "euler", "gear", "gear2", "bdf", "bdf2", "am", "am2"]|None = None #: Integration method ("trap").
    tran_maxord: int|None = None #: Maximum order of the variable-order methods (2).
    tran_xmu: R|None = None #: Euler/trapezoidal mixture of "am" order 2, 0 = Euler, 0.5 = trapezoidal (0.5).
    tran_itl: int|None = None #: Transient iteration limit per timepoint (10).
    tran_minpts: int|None = None #: Minimum number of output timepoints (50).

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if value is None:
                continue
            if f.type == R|None:
                # frozen dataclass: bypass the frozen __setattr__.
                object.__setattr__(self, f.name, R(value))
            elif f.type == int|None:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TypeError(f"VacaskOptions.{f.name} must be int, got {value!r}.")
        methods = ("trap", "euler", "gear", "gear2", "bdf", "bdf2", "am", "am2")
        if self.tran_method not in (None, *methods):
            raise ValueError(f"Invalid VacaskOptions.tran_method {self.tran_method!r}.")

    def cards(self) -> list[str]:
        """Returns the name=value arguments of the "options" line, in field order."""
        ret = []
        for f in fields(self):
            value = getattr(self, f.name)
            if value is None:
                continue
            if isinstance(value, str):
                ret.append(f'{f.name}="{value}"')
            elif isinstance(value, R):
                ret.append(f"{f.name}={value.compat_str()}")
            else:
                ret.append(f"{f.name}={value}")
        return ret


class VacaskNetlister(Netlister):
    """
    Netlister for VACASK's netlist language. Leaf cells netlist through
    their vacask_netlist hook, writing instances as "name (nets) master
    params" (see terminals). Device models are declared on demand
    (require_model), simulator commands go to the control block
    (add_control) at the end of the netlist.
    """
    def __init__(self, directory: Directory, enable_savecurrents: bool = True,
            corner=None, options: VacaskOptions|None = None):
        super().__init__(directory, enable_savecurrents=enable_savecurrents,
            corner=corner, options=VacaskOptions() if options is None else options)
        self.loads = [] # OSDI files of device models
        self.models = {} # model name -> model line
        self.control = []
        # Search paths for relative load/include directives, e.g. of PDK
        # model files (VACASK's module/include path).
        self.module_paths = []
        self.include_paths = []
        # Initial conditions for transient analyses with uic (see add_ic).
        self.ics = []
        self.in_subckt = False

    def terminals(self, inst: SchemInstance, pins: list[Pin]) -> str:
        """The nets of the given pins of inst, as "(net1 net2 ...)"."""
        return "(" + " ".join(self.portmap(inst, pins)) + ")"

    def require_load(self, osdi_file: str):
        """Loads the OSDI file of device models, a path relative to the
        module path (e.g. VACASK's own "resistor.osdi")."""
        if osdi_file not in self.loads:
            self.loads.append(osdi_file)

    def require_model(self, name: str, master: str, *params: str):
        """Declares model name of the device master (with params), once."""
        line = " ".join(["model", name, master, *params])
        if self.models.setdefault(name, line) != line:
            raise ValueError(f"Conflicting declarations of model {name!r}.")

    def require_module_path(self, path):
        if str(path) not in self.module_paths:
            self.module_paths.append(str(path))

    def require_include_path(self, path):
        if str(path) not in self.include_paths:
            self.include_paths.append(str(path))

    def add_ic(self, inst: SchemInstance, pins: list[Pin], value: R):
        """
        Initial condition of the voltage between the nets of two pins of
        inst (first minus second), applied in transient analyses with uic.
        VACASK takes initial conditions as node list of the analysis, not
        per instance, so only top-level instances can have them.
        """
        if self.in_subckt:
            raise SimulatorUnsupported(f"{inst.symbol.cell}: initial conditions"
                " inside subcircuits are not supported by VACASK.")
        p, n = self.portmap(inst, pins)
        self.ics += [f'"{p}"', f'"{n}"', value.compat_str()]

    def add_control(self, *args):
        """Adds a line to the control block."""
        self.control.append(" ".join(args))

    def netlist_leaf(self, inst: SchemInstance):
        inst.symbol.cell.vacask_netlist(self, inst)

    def add_subckt_call(self, inst: SchemInstance):
        self.add(
            self.name_obj(inst, prefix="x"),
            self.terminals(inst, self.pinlist(inst.symbol)),
            self.directory.name_subgraph(inst.symbol),
        )

    def add_subckt_begin(self, name: str, nets: list[str]):
        self.add(f"subckt {name}({' '.join(nets)})")
        self.in_subckt = True

    def add_subckt_end(self, name: str):
        self.add("ends")
        self.in_subckt = False

    def netlist_hier(self, top: Schematic):
        """For testbenches, top-level is outside a subcircuit."""
        if not isinstance(top, Schematic):
            raise TypeError(f"netlist_hier requires Schematic, not {type(top)}.")
        # The first line of the netlist is its title.
        self.add(self.directory.name_subgraph(top))
        # Without, VACASK continues after a failed analysis and exits with 0.
        self.add_control("abort always")
        cards = self.options.cards()
        if cards:
            self.add_control("options", *cards)
        subckt_dep = self.netlist_schematic(top)
        self.netlist_hier_deps(subckt_dep)
        self.add_setup()

    def netlist_hier_symbol(self, top: Symbol):
        raise NotImplementedError("VacaskNetlister is for simulation, not LVS.")

    def out(self):
        title, *body = self.spice_cards
        return "\n".join([
            title,
            *(f'load "{f}"' for f in self.loads),
            *self.models.values(),
            *body,
            "control",
            *("  " + line for line in self.control),
            "endc",
        ]) + "\n"


def vacask_batch(netlist: str, module_paths: list[str] = (),
        include_paths: list[str] = (), tran_tstop: R|None = None) -> SimArray:
    """
    Runs VACASK on a netlist with a single analysis named "sim" and returns
    its results. Runs are cancellable and report progress like
    ngspice_batch.

    Args:
        module_paths: Directories searched first for relative load
            directives.
        include_paths: Directories searched first for relative include
            directives.
        tran_tstop: Stop time of a transient analysis, enabling a
            progress fraction.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmppath = Path(tmpdir)
        (tmppath / "netlist.sim").write_text(netlist)
        # VACASK reads the configuration files of the system and the user
        # (~/.vacaskrc.toml) unless one is given with --tomlfile.
        def toml_list(paths):
            return "[" + ", ".join(f'"{p}"' for p in paths) + "]"
        (tmppath / "vacask.toml").write_text(
            "[Paths]\n"
            f"module_path_prefix = {toml_list(module_paths)}\n"
            f"include_path_prefix = {toml_list(include_paths)}\n")

        rawfile = tmppath / "sim.raw"
        monitor = None if tran_tstop is None else RawfileMonitor(rawfile, tran_tstop)
        returncode, stdout_text = run_batch(
            ["vacask", "-qp", "--tomlfile", "vacask.toml", "netlist.sim"],
            tmpdir, os.environ, monitor, "Running VACASK")
        logger.debug("VACASK stdout:\n%s", stdout_text)
        if returncode != 0 or not rawfile.exists():
            raise VacaskError(
                f"VACASK failed (exit code {returncode}):\n{stdout_text}")
        return parse_raw(rawfile)


class Vacask:
    """
    VACASK backend of :class:`ordec.sim.Simulator`: netlist dialect
    (VacaskNetlister and the vacask_* hooks of SimLeafCell), analysis
    commands, batch run and signal names.
    """
    name = "vacask"
    options_class = VacaskOptions

    def __init__(self):
        # Quantity of the scale column (field 0) of the analysis, if any.
        self.scale_quantity = None
        # Fields of saved device output variables that are pin currents.
        self.current_fids = set()

    def netlister(self, directory, enable_savecurrents, corner, options) -> VacaskNetlister:
        return VacaskNetlister(directory, enable_savecurrents=enable_savecurrents,
            corner=corner, options=options)

    def current_pins(self, cell) -> dict[str, str]:
        return cell.vacask_current_pins()

    def internal_device(self, cell) -> str|None:
        return cell.vacask_internal_device()

    def add_saves(self, netlister, leaves, save_params):
        """
        Saves all node voltages and branch currents and, as output
        variables of the leaf devices, the pin currents given by
        vacask_current_pins (if enable_savecurrents) and the parameters
        given by vacask_save_params (if save_params). VACASK has no
        counterpart of ngspice's savecurrents.

        Args:
            leaves: (hierarchical name, cell) of all leaf instances.
        """
        netlister.add_control("save default")
        for name, cell in leaves:
            path = name.replace(".", ":")
            internal = cell.vacask_internal_device()
            if internal is not None:
                path += ":" + internal
            opvars = []
            if netlister.enable_savecurrents:
                # Branch currents are part of "save default".
                currents = [o for o in cell.vacask_current_pins() if o != "branch"]
                opvars += currents
                self.current_fids.update(f"{path}.{o}" for o in currents)
            if save_params:
                opvars += cell.vacask_save_params()
            for opvar in opvars:
                netlister.add_control("save", f"p('{path}', {opvar})")

    @staticmethod
    def values(start: R, stop: R, count: int) -> str:
        """count equidistant values from start to stop as VACASK vector."""
        if count == 1:
            return f"[{start.compat_str()}]"
        return "[" + ", ".join((start + (stop - start) * R(i) / R(count - 1)).compat_str()
            for i in range(count)) + "]"

    def add_op(self, netlister):
        netlister.add_control("analysis sim op")

    def add_tran(self, netlister, tstep, tstop, tstart, tmax, uic):
        args = [f"step={tstep.compat_str()}", f"stop={tstop.compat_str()}"]
        if tstart != 0:
            args.append(f"start={tstart.compat_str()}")
        # ngspice's default for the maximum step, which keeps the meaning of
        # tstep (and the accuracy of the results) the same.
        if tmax is None:
            tmax = min(tstep, (tstop - tstart) / 50)
        args.append(f"maxstep={tmax.compat_str()}")
        if uic:
            args.append('icmode="uic"')
            if netlister.ics:
                args.append(f"ic={{{', '.join(netlister.ics)}}}")
        netlister.add_control("analysis sim tran", *args)
        self.scale_quantity = Quantity.TIME

    def add_ac(self, netlister, scheme, n, fstart, fstop):
        if scheme == "lin":
            # VACASK's mode="lin" points=n gives n+1 points, ngspice's n.
            sweep = f"values={self.values(fstart, fstop, n)}"
        else:
            sweep = f'from={fstart.compat_str()} to={fstop.compat_str()} mode="{scheme}" points={n}'
        netlister.add_control("analysis sim ac", sweep)
        self.scale_quantity = Quantity.FREQUENCY

    def add_dc_sweep(self, netlister, source_name, start, stop, step_count):
        netlister.add_control("sweep sweep", f'instance="{source_name}"',
            'parameter="dc"', f"values={self.values(start, stop, step_count)}")
        netlister.add_control("analysis sim op")
        # Sources are named with their SPICE letter (v or i), as ngspice
        # tells the sweep type.
        self.scale_quantity = Quantity.CURRENT if source_name.startswith("i") else Quantity.VOLTAGE

    def add_temp_sweep(self, netlister, start, stop, step_count):
        netlister.add_control("sweep temp", 'option="temp"',
            f"values={self.values(start, stop, step_count)}")
        netlister.add_control("analysis sim op")
        self.scale_quantity = Quantity.TEMPERATURE

    def run(self, netlister, tran_tstop=None) -> SimArray:
        sim_array = vacask_batch(netlister.out(), netlister.module_paths,
            netlister.include_paths, tran_tstop)
        # VACASK's rawfiles have no vector types: the quantities follow from
        # the analysis and the signal names.
        result_fields = []
        for i, f in enumerate(sim_array.fields):
            if i == 0 and self.scale_quantity is not None:
                quantity = self.scale_quantity
            elif f.fid.endswith(":flow(br)") or f.fid in self.current_fids:
                quantity = Quantity.CURRENT
            elif "." in f.fid:
                quantity = None # device output variable
            else:
                quantity = Quantity.VOLTAGE
            result_fields.append(f._replace(quantity=quantity))
        return SimArray(tuple(result_fields), sim_array.data)

    def signal_name(self, fid: str) -> tuple[str, str|None]:
        """
        Parses a VACASK result name into (node_name, subname) like
        ngspice.parse_signal_name, with "." as hierarchy separator: node
        voltages ("x1:out") have subname None, branch currents
        ("x1:v1:flow(br)") "branch", device output variables
        ("x1:m1.gm") the variable name.
        """
        if fid.endswith(":flow(br)"):
            return fid[:-len(":flow(br)")].replace(":", "."), "branch"
        path, dot, opvar = fid.rpartition(".")
        if dot:
            return path.replace(":", "."), opvar
        return fid.replace(":", "."), None
