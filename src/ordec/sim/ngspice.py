# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""ngspice support: batch-mode subprocess wrapper (ngspice_batch) and the
ngspice backend of Simulator (class Ngspice)."""

import os
import re
import sys
import shutil
import tempfile
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..core import R, SimArray
from ..schematic import Netlister, NgspiceOptions
from .batch import parse_raw, run_batch, RawfileMonitor

logger = logging.getLogger(__name__)


class NgspiceError(Exception):
    pass


@dataclass
class NgspiceSetup:
    """Return type for ngspice setup functions.

    Bundles the spiceinit commands with optional subprocess environment
    variables needed by the PDK (e.g. PDK_ROOT).
    """
    commands: list[str]
    env: dict[str, str] = field(default_factory=dict)




def check_errors(ngspice_out):
    """Helper function to raise NgspiceError in Python from "Error: ..."
    messages in Ngspice's output."""
    first_error_msg = None

    for line in ngspice_out.split("\n"):
        if "no such vector" in line:
            continue
        m = re.match(r"(?:stderr )?Error:\s*(.*)", line)
        if m and first_error_msg is None:
            first_error_msg = "Error: " + m.group(1)
        # ngspice reports invalid .option values only as warnings (e.g.
        # "Warning -- Option maxord > 6 not allowed") or without prefix
        # ("ci_curOpt: unsupported integration method") and continues
        # with the default value. Other warnings are left alone, as PDK
        # models emit them in regular runs.
        if first_error_msg is None and re.search(r"(?i)warning\b.*\boption\b|ci_curOpt", line):
            first_error_msg = line.strip()

    if first_error_msg:
        raise NgspiceError(first_error_msg)

def name_print_to_raw(name: str) -> str:
      """
      Convert an ngspice print-style signal name to rawfile-style. (Not
      currently used anywhere, because op() now also uses rawfile output instead
      of 'print all').

      Examples:
          a                   -> v(a)
          vgnd#branch         -> i(gnd)
          @m.xdut.mm2[is]     -> @m.xdut.mm2[is]
          i(@m.xdut.mm2[is])  -> i(@m.xdut.mm2[is])   # already raw-style
          v(a)                -> v(a)                 # already raw-style
      """
      s = name.strip()
      if not s:
          return s

      # Already raw-style.
      if re.fullmatch(r'[vViI]\(.*\)', s):
          return s

      # Internal/device parameter vectors stay as-is.
      if s.startswith('@'):
          return s

      # print-style branch current: "foo#branch" -> "i(foo)"
      if s.endswith('#branch'):
          return f"i({s[:-7]})"

      # Otherwise treat it as a node voltage: "a" -> "v(a)"
      return f"v({s})"


def _ngspice_executable() -> str:
    """Return the ngspice executable name for the current platform."""
    if sys.platform == "win32" and shutil.which("ngspice_con"):
        return "ngspice_con"
    return "ngspice"


def ngspice_batch(netlist: str, spiceinit_commands: list[str] | None = None,
    no_auto_gnd: bool = True, env: dict[str, str] | None = None,
    tran_tstop: Optional[R] = None,
) -> SimArray:
    """Run ngspice in batch mode and return simulation results.

    Batch mode streams data to disk during simulation, keeping memory
    usage constant regardless of result size. The netlist must contain
    embedded analysis directives (.tran, .ac, .dc, .op).

    Runs are cancellable via view-generation cancellation (the ngspice
    process is killed) and report progress while running. If tran_tstop
    is given, a progress fraction is derived from the growing rawfile;
    otherwise only a status message is reported.

    Args:
        netlist: Complete SPICE netlist with analysis directives.
        spiceinit_commands: Extra commands for .spiceinit (from PDK
            setup funcs).
        no_auto_gnd: Disable ngspice auto-grounding of 'gnd' net.
        tran_tstop: Stop time of the netlist's .tran directive, enabling
            a progress fraction (simulated time / tstop).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmppath = Path(tmpdir)

        # Write .spiceinit — ngspice reads it from the working directory.
        init_lines = ["set filetype=binary"]
        if no_auto_gnd:
            init_lines.append("set no_auto_gnd")
        if spiceinit_commands:
            init_lines.extend(spiceinit_commands)
        (tmppath / ".spiceinit").write_text("\n".join(init_lines) + "\n")

        # Write netlist.
        (tmppath / "netlist.sp").write_text(netlist)

        rawfile = tmppath / "sim.raw"
        monitor = None if tran_tstop is None else RawfileMonitor(rawfile, tran_tstop)
        exe = _ngspice_executable()
        logger.debug("Running ngspice batch: %s", exe)
        returncode, stdout_text = run_batch(
            [exe, "-b", "-r", "sim.raw", "netlist.sp"], tmpdir,
            env or os.environ, monitor, "Running ngspice")
        logger.debug("ngspice batch stdout:\n%s", stdout_text)

        check_errors(stdout_text)
        if returncode != 0:
            raise NgspiceError(
                f"ngspice exited with code {returncode}:\n{stdout_text}")

        if not rawfile.exists():
            raise NgspiceError(
                f"ngspice did not produce a rawfile:\n{stdout_text}")

        return parse_raw(rawfile)



def parse_signal_name(name):
    """Parse a rawfile-style ngspice signal name into (node_name, subname).

    Returns (node_name, subname) where subname is None for voltage nodes,
    or a string like "branch" / "is" for currents and device parameters.
    """
    def strip_type_prefix(s):
        """Strip single-letter SPICE device type prefix (e.g. 'm.', 'n.')."""
        if len(s) > 2 and s[1] == '.' and s[0].isalpha():
            return s[2:]
        return s

    if name.startswith("v(") and name.endswith(")"):
        inner = name[2:-1]
        if inner.startswith("@") and "[" in inner:
            bracket = inner.index("[")
            return (strip_type_prefix(inner[1:bracket]), inner[bracket+1:-1])
        if "#" in inner:
            inner = strip_type_prefix(inner)
            path, param = inner.rsplit("#", 1)
            return (path, param)
        return (inner, None)
    if name.startswith("i(") and name.endswith(")"):
        inner = name[2:-1]
        if inner.startswith("@") and "[" in inner:
            bracket = inner.index("[")
            return (strip_type_prefix(inner[1:bracket]), inner[bracket+1:-1])
        if ":" in inner:
            inst, port = inner.rsplit(":", 1)
            return (inst, port)
        return (inner, "branch")
    if name.startswith("@") and "[" in name:
        bracket = name.index("[")
        return (strip_type_prefix(name[1:bracket]), name[bracket+1:-1])
    return (name, None)


class Ngspice:
    """
    ngspice backend of :class:`ordec.sim.Simulator`: netlist dialect
    (:class:`ordec.schematic.Netlister` and the ngspice_* hooks of
    SimLeafCell), analysis cards, batch run and signal names.
    """
    name = "ngspice"
    options_class = NgspiceOptions

    def netlister(self, directory, enable_savecurrents, corner, options) -> Netlister:
        return Netlister(directory, enable_savecurrents=enable_savecurrents,
            corner=corner, options=options)

    def current_pins(self, cell) -> dict[str, str]:
        return cell.ngspice_current_pins()

    def internal_device(self, cell) -> str|None:
        return cell.ngspice_internal_device()

    def add_saves(self, netlister, leaves, save_params):
        """
        Adds .save directives. Pin currents need none (.option
        savecurrents, see Netlister.netlist_hier); with save_params, the
        device parameters listed by each leaf cell's ngspice_save_params
        are saved in addition to everything else.

        Args:
            leaves: (hierarchical name, cell) of all leaf instances.

        Devices below the top level must be referenced with their device
        type letter prefixed (e.g. ``@m.xdut.mm1[gm]``). PDK cells that
        wrap the actual device in a model subcircuit report the inner
        device name via ngspice_internal_device (e.g. ihp130's
        ``nsg13_lv_nmos``), which is appended to the path.
        """
        if not save_params:
            return
        netlister.add(".save all")
        for name, cell in leaves:
            params = cell.ngspice_save_params()
            if not params:
                continue
            internal = cell.ngspice_internal_device()
            if internal is not None:
                name = f"{internal[0]}.{name}.{internal}"
            elif "." in name:
                name = f"{name.split('.')[-1][0]}.{name}"
            for param in params:
                netlister.add(f".save @{name}[{param}]")

    def add_op(self, netlister):
        netlister.add(".op")

    def add_tran(self, netlister, tstep, tstop, tstart, tmax, uic):
        args = [tstep.compat_str(), tstop.compat_str(), tstart.compat_str()]
        if tmax is not None:
            args.append(tmax.compat_str())
        if uic:
            args.append("uic")
        netlister.add(".tran", *args)

    def add_ac(self, netlister, scheme, n, fstart, fstop):
        netlister.add(".ac", scheme, str(n), fstart.compat_str(), fstop.compat_str())

    def add_dc_sweep(self, netlister, source_name, start, stop, step_count):
        step = (stop - start) / R(step_count - 1)
        netlister.add(".dc", source_name,
            start.compat_str(), stop.compat_str(), step.compat_str())

    def add_temp_sweep(self, netlister, start, stop, step_count):
        step = (stop - start) / R(step_count - 1)
        netlister.add(".dc", "temp",
            start.compat_str(), stop.compat_str(), step.compat_str())

    def collect_setup(self, netlister) -> tuple[list[str], dict[str, str]]:
        """Spiceinit commands and environment from the netlister's
        ngspice setup functions (Netlister.require_ngspice_setup)."""
        commands = []
        env = dict(os.environ)
        for func in netlister.ngspice_setup_funcs:
            setup = func()
            commands.extend(setup.commands)
            for k, v in setup.env.items():
                if k in env and env[k] != v:
                    raise ValueError(
                        f"Conflicting ngspice env for {k!r}: "
                        f"{env[k]!r} vs {v!r}")
                env[k] = v
        return commands, env

    def run(self, netlister, tran_tstop=None) -> SimArray:
        commands, env = self.collect_setup(netlister)
        return ngspice_batch(netlister.out(), spiceinit_commands=commands,
            env=env, tran_tstop=tran_tstop)

    def signal_name(self, fid: str) -> tuple[str, str|None]:
        return parse_signal_name(fid)
