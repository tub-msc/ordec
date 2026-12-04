# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
from contextlib import contextmanager
import subprocess
import tempfile

from ..core import Directory, DrcReport, Layout
from ..layout import write_gds, magic

def check_dir(path: Path) -> Path:
    if not path.is_dir():
        raise Exception(f"Directory {path} not found.")
    return path

def check_file(path: Path) -> Path:
    if not path.is_file():
        raise Exception(f"File {path} not found.")
    return path

@contextmanager
def rundir(name: str, use_tempdir: bool):
    if use_tempdir:
        with tempfile.TemporaryDirectory() as cwd_str:
            yield Path(cwd_str)
    else:
        d = Path.cwd() / name
        d.mkdir(exist_ok=True)
        yield d


class PdkDict(dict):
    __getattr__ = dict.get
    __setattr__ = dict.__setitem__
    __delattr__ = dict.__delitem__


def run_magic_drc(l: Layout, run_magic, use_tempdir: bool) -> DrcReport:
    """
    Run the full DRC of a PDK's magic technology over a layout, with
    run_magic the PDK's function that runs a script with that technology.
    """
    directory = Directory()
    with rundir('magic_drc', use_tempdir) as cwd:
        with open(cwd / "layout.gds", "wb") as f:
            write_gds(l, f, directory)
        top = directory.name_subgraph(l)
        # Remove the report of a previous run in this directory, so a failure
        # below cannot be mistaken for a fresh result. magic.log goes with the
        # tempdir, so a failure re-raises with it.
        (cwd / "drc.txt").unlink(missing_ok=True)
        try:
            run_magic(magic.DRC_SCRIPT, cwd, capture="magic.log", gds="layout.gds", top=top, report="drc.txt")
        except subprocess.CalledProcessError as e:
            text = (cwd / "magic.log").read_text(errors='replace')
            raise Exception(f"Magic DRC run failed:\n{text}") from e
        report = DrcReport(ref_layout=l, top_cell_name=top)
        magic.parse_drc(cwd / "drc.txt", report, directory)
        return report
