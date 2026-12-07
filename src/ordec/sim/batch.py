# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared parts of the batch-mode simulator wrappers (ngspice, VACASK):
running the simulator subprocess and reading its binary rawfiles. No ORDB
knowledge."""

import mmap
import os
import re
import struct
import subprocess
import threading
from pathlib import Path
from typing import Optional

from ..core import R, Quantity, SimArray, SimArrayField
from ..core.genrun import progress, checkpoint, cancelable_subprocess


class SimulatorUnsupported(Exception):
    """A cell or analysis that the selected simulator does not support."""


# Quantities for the vector types that ngspice defines with a unit
# (typesdef.c); used to tag SimArray fields when parsing rawfiles. The
# unit-less types (notype, pole, zero, s-param) stay untagged, as does
# phase, whose unit is not recorded in the rawfile (see Quantity).
RAW_TYPE_QUANTITIES = {
    'time': Quantity.TIME,
    'frequency': Quantity.FREQUENCY,
    'voltage': Quantity.VOLTAGE,
    'current': Quantity.CURRENT,
    'voltage-density': Quantity.VOLTAGE_DENSITY,
    'current-density': Quantity.CURRENT_DENSITY,
    'voltage^2-density': Quantity.VOLTAGE_SQUARED_DENSITY,
    'current^2-density': Quantity.CURRENT_SQUARED_DENSITY,
    'voltage^2': Quantity.VOLTAGE_SQUARED,
    'current^2': Quantity.CURRENT_SQUARED,
    'temp-sweep': Quantity.TEMPERATURE,
    'res-sweep': Quantity.RESISTANCE,
    'impedance': Quantity.IMPEDANCE,
    'admittance': Quantity.ADMITTANCE,
    'power': Quantity.POWER,
    'decibel': Quantity.DECIBEL,
    'capacitance': Quantity.CAPACITANCE,
    'charge': Quantity.CHARGE,
    'temperature': Quantity.TEMPERATURE,
}

def parse_raw(fn, use_mmap=True) -> SimArray:
    """Parse a binary rawfile (as written by ngspice and VACASK).

    Returns a SimArray whose fields carry name, dtype and quantity metadata.
    Real simulations (tran, op) yield float64 values; AC simulations yield
    complex128 values.

    Args:
        fn: Path to the rawfile.
        use_mmap: If True (default), back the data with an mmap so the
            OS pages in only the columns actually accessed. Falls back
            to a plain read when False or when the file is empty.
    """
    info = {}
    var_names = []
    var_quantities = []

    with open(fn, "rb") as f:
        while True:
            line = f.readline()
            if not line:
                raise ValueError("Unexpected EOF while reading rawfile header")
            l = line.rstrip(b"\n").decode("ascii")

            if l.startswith("\t"):
                parts = l.split("\t")
                if len(parts) < 4:
                    raise ValueError(f"Malformed variable line in rawfile: {l!r}")
                _, var_idx, var_name, var_type = parts[:4]
                assert int(var_idx) == len(var_names)
                var_names.append(var_name)
                # The AC frequency scale is typed "frequency grid=3",
                # hence the split.
                var_quantities.append(
                    RAW_TYPE_QUANTITIES.get(var_type.split(' ', 1)[0]))
            else:
                if ":" not in l:
                    raise ValueError(f"Malformed header line in rawfile: {l!r}")
                lhs, rhs = l.split(":", 1)
                info[lhs] = rhs.strip()
                if lhs == "Binary":
                    break

        if "No. Variables" not in info or "No. Points" not in info:
            raise ValueError("Missing required rawfile header fields")
        if len(var_names) != int(info["No. Variables"]):
            raise ValueError(
                f"Rawfile variable count mismatch: parsed {len(var_names)}, "
                f"header says {info['No. Variables']}"
            )
        no_points = int(info["No. Points"])

        # AC simulations store complex-valued vectors; transient/op use real.
        is_complex = "complex" in info.get("Flags", "").lower()
        dtype = 'c16' if is_complex else 'f8'

        fields = tuple(
            SimArrayField(name, dtype, quantity)
            for name, quantity in zip(var_names, var_quantities)
        )

        # Calculate expected bytes per record
        field_size = 16 if is_complex else 8
        record_size = field_size * len(var_names)
        expected_bytes = record_size * no_points

        if use_mmap and expected_bytes > 0:
            data_offset = f.tell()
            # mmap holds its own reference to the underlying fd, so it
            # remains valid after the `with` closes the Python file object.
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            # Slicing mmap directly copies into bytes; memoryview gives
            # a zero-copy slice that still references the mmap.
            mv = memoryview(mm)[data_offset : data_offset + expected_bytes]
            if len(mv) != expected_bytes:
                raise ValueError(
                    f"Expected {expected_bytes} bytes, got {len(mv)}"
                )
            return SimArray(fields, mv)
        else:
            data = f.read(expected_bytes)
            if len(data) != expected_bytes:
                raise ValueError(
                    f"Expected {expected_bytes} bytes, got {len(data)}"
                )
            return SimArray(fields, data)


def format_time(t: float) -> str:
    """
    Format a time in seconds for display, e.g. 0.0012345 -> "1.235ms".
    Rounds to 4 significant digits and reuses R's SI suffixes; the
    trailing "." that R appends to suffix-less numbers is dropped.
    """
    return str(R(float(f"{t:.4g}"))).rstrip('.') + 's'


class RawfileMonitor:
    """Progress monitor for a binary rawfile that a simulator is
    still writing.

    Batch mode streams the rawfile during simulation: header first (with
    "No. Points: 0", patched on completion), then data rows appended
    continuously. The first variable of each row is the independent
    variable (time for tran), so the last complete row tells how far the
    simulation has come.
    """
    def __init__(self, fn, tstop: R):
        self.fn = Path(fn)
        self.tstop = float(R(tstop))
        self.data_offset = None
        self.row_size = None

    def _parse_header(self) -> bool:
        """Try to parse the rawfile header; returns True once complete."""
        try:
            with open(self.fn, "rb") as f:
                head = f.read(65536)
        except OSError:
            return False
        m = re.search(rb"^Binary:\n", head, re.MULTILINE)
        if not m:
            return False
        header = head[:m.end()]
        m_nvars = re.search(rb"No\. Variables:\s*(\d+)", header)
        if not m_nvars:
            return False
        n_vars = int(m_nvars.group(1))
        m_flags = re.search(rb"Flags:\s*([^\n]*)", header)
        is_complex = m_flags and (b"complex" in m_flags.group(1))
        self.row_size = n_vars * (16 if is_complex else 8)
        self.data_offset = m.end()
        return True

    def poll(self) -> Optional[tuple[float, float]]:
        """
        Simulation progress as (fraction of tstop, simulated time in
        seconds), or None if not known yet.
        """
        if self.data_offset is None and not self._parse_header():
            return None
        if self.tstop <= 0:
            return None
        try:
            file_size = os.path.getsize(self.fn)
            n_rows = (file_size - self.data_offset) // self.row_size
            if n_rows <= 0:
                return None
            with open(self.fn, "rb") as f:
                f.seek(self.data_offset + (n_rows - 1) * self.row_size)
                buf = f.read(8)
        except OSError:
            return None
        if len(buf) < 8:
            return None
        t_last = struct.unpack("<d", buf)[0]
        return min(t_last / self.tstop, 1.0), t_last



def run_batch(args: list[str], cwd, env: dict[str, str],
        monitor: Optional[RawfileMonitor] = None,
        status: str = "Running simulator") -> tuple[int, str]:
    """Run a simulator subprocess to completion, returning its exit code
    and its combined stdout/stderr text.

    The run is cancellable via view-generation cancellation (the process is
    killed) and reports progress while running: from monitor if given
    (transient simulations), otherwise only the status message.
    """
    if monitor is None:
        progress(status)

    # Simulators such as ngspice start one OpenMP thread per core, and idle
    # OpenMP threads spin by default. When several simulator processes share
    # the cores (parallel tests, concurrent view generation, hub
    # instances), the spinning threads starve each other and sub-second
    # simulations take minutes. Passive waiting avoids this; a value set by
    # the user takes precedence.
    env = dict(env)
    env.setdefault('OMP_WAIT_POLICY', 'passive')

    p = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, env=env)

    # Drain stdout on a side thread: reading here would block the
    # progress-poll loop, not reading at all could stall the simulator on a
    # full pipe buffer.
    stdout_chunks = []
    def drain_stdout():
        for chunk in iter(lambda: p.stdout.read(65536), b""):
            stdout_chunks.append(chunk)
    reader = threading.Thread(target=drain_stdout, daemon=True)
    reader.start()

    try:
        with cancelable_subprocess(p):
            while True:
                try:
                    p.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
                checkpoint()
                if monitor is not None:
                    polled = monitor.poll()
                    if polled is not None:
                        frac, t_now = polled
                        progress("Transient simulation", frac,
                            detail=f"{format_time(t_now)} / "
                                f"{format_time(monitor.tstop)}")
    finally:
        # On cancellation, make sure the simulator is dead before the
        # caller cleans up its temp dir.
        if p.poll() is None:
            p.kill()
            p.wait()
        reader.join()

    stdout_text = b"".join(stdout_chunks).decode("ascii", errors="replace")
    if p.returncode != 0:
        # A kill from request_cancel() lands here; report the cancellation
        # rather than a spurious simulator failure. Guarded on returncode so
        # a run that completed just before the cancel still returns its data.
        checkpoint()
    return p.returncode, stdout_text
