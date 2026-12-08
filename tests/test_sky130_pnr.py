# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Tests place-and-route using sky130; runs DRC+LVS on small results.

The sky130hd stack exercises what sg13g2 cannot: per-layer track multiples,
via landing pads, li1 sub-layer pin access, well-abutment pins, power
stripes inside the routing window and signal wires on met1.
"""

import os
from pathlib import Path

import pytest
import ordec.importer

from ordec.core import LayoutPath, Rect4I
from ordec.layout.pnr.flow import leaf_cell, stack_from_spec, supply_pins
from ordec.lib import sky130


def stdcells_installed():
    root = os.environ.get("ORDEC_PDK_SKY130A")
    return root is not None and \
        (Path(root) / "libs.ref/sky130_fd_sc_hd").is_dir()


pytestmark = pytest.mark.skipif(not stdcells_installed(),
    reason="sky130_fd_sc_hd not installed under the sky130A PDK")


@pytest.fixture(scope="module")
def fx():
    from .lib import pnr_cells_sky130
    return pnr_cells_sky130


def test_leaf_pins_inverter(fx):
    spec = sky130.SKY130().default_routing_spec
    # The well pins are supply pins without metal, and the signal pins on
    # li1 put access on the layer below the rails.
    assert supply_pins([fx.Inv], spec) == ("VPWR", "VGND", ("VNB", "VPB"),
        fx.layers.met1, fx.layers.li1)
    stack = stack_from_spec(spec, fx.layers.met1, fx.layers.li1)
    inv = leaf_cell(fx.Inv, stack, ("VPWR", "VGND"))[0]
    # Signal pins on li1, rails on met1, well pins present but empty.
    assert inv.pins["A"] == [Rect4I(320, 1075, 650, 1315)]
    assert Rect4I(0, -240, 1380, 240) in inv.pins["VGND"]
    assert inv.pins["VNB"] == []


def test_drc_lvs_clean(fx):
    """A multi-row block with met4/met5 stripes, li1 pin access, signal
    wires on met1 and a flip-flop stays DRC and LVS clean."""
    cell = fx.RippleAdder(n=4)
    assert any(p.layer == fx.layers.met1 for p in cell.layout.all(LayoutPath))
    assert sky130.run_drc(cell.layout).summary() == {}
    assert sky130.run_lvs(cell.layout, cell.symbol).clean()
