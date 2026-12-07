# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Tests place-and-route using ihp130; runs DRC+LVS on a small result.
"""

import pytest
import ordec.importer

from ordec.core import Layout, LayoutPin, LayoutRect, Rect4I
from ordec.layout.pnr import ring
from ordec.layout.pnr.flow import leaf_cell, stack_from_spec, supply_pins
from ordec.lib import ihp130

pytestmark = pytest.mark.ihp130


@pytest.fixture
def fx():
    """The cells of tests/lib/pnr_cells.ord, which reads the sg13g2 standard
    cells on import."""
    from .lib import pnr_cells
    return pnr_cells


def leaf(fx, name):
    """The engine's view of one sg13g2 cell, read from its abstract."""
    stack = stack_from_spec(ihp130.SG13G2().default_routing_spec,
        fx.layers.Metal1)
    return leaf_cell(fx.stdcells[name], stack, ("VDD", "VSS"))[0]


def test_leaf_pins_inverter(fx):
    # The conventions come from the LEF: the supply pins by their USE, the
    # pin-access metal by the rails' layer.
    assert supply_pins([fx.Inv], ihp130.SG13G2().default_routing_spec) \
        == ("VDD", "VSS", (), fx.layers.Metal1, None)
    inv = leaf(fx, "sg13g2_inv_1")
    assert set(inv.pins) == {"A", "Y", "VDD", "VSS"}
    assert inv.pins["A"] == [Rect4I(310, 1520, 625, 1850)]
    assert inv.pins["Y"] == [Rect4I(855, 610, 1085, 3175)]
    assert Rect4I(0, 3560, 1440, 4000) in inv.pins["VDD"]
    assert inv.width == 1440


def test_leaf_pins_are_per_pin(fx):
    """Nor2's Y and B overlap by bounding box but not as LEF rectangles.

    A bbox-driven via would short the two nets, so the router needs the clean
    per-pin rects to place its access on the intended pin.
    """
    pins = leaf(fx, "sg13g2_nor2_1").pins

    def bbox(rs):
        return (min(r.lx for r in rs), min(r.ly for r in rs),
            max(r.ux for r in rs), max(r.uy for r in rs))

    y, b = bbox(pins["Y"]), bbox(pins["B"])
    assert y[0] < b[2] and b[0] < y[2] and y[1] < b[3] and b[1] < y[3]
    for ry in pins["Y"]:
        for rb in pins["B"]:
            assert ry.ux <= rb.lx or rb.ux <= ry.lx \
                or ry.uy <= rb.ly or rb.uy <= ry.ly


def test_upper_metal_leaf_rejected(fx):
    """The engine routes the metals above the leaf cells, so a leaf with its
    own geometry up there is rejected instead of being silently shorted."""
    with pytest.raises(ValueError, match=r"geometry on \['Metal2', 'Via1'\]"):
        leaf(fx, "sg13g2_sdfbbp_1")


def test_split_supply_rejected(fx):
    with pytest.raises(ValueError, match="Rail abutment"):
        fx.SplitSupply().layout


def test_supply_nets_by_connectivity(fx):
    pinned = {p.pin.full_path_str() for p in fx.RenamedSupply().layout.all(
        LayoutPin)}
    assert {"vcc", "vss"} <= pinned


def test_drc_lvs_clean(fx):
    """A single row with off-track pin access from xor2's Y stays DRC and
    LVS clean."""
    cell = fx.RippleAdder(n=2)
    assert ihp130.run_drc(cell.layout).summary() == {}
    assert ihp130.run_lvs(cell.layout, cell.symbol).clean()


def test_ring_drc_lvs_clean(fx):
    """A multi-row block (stripes, rail taps, shared rails) with a core
    power ring in the die margin stays DRC and LVS clean.

    sg13g2 carries the ring on the two top metals, TopMetal2 for the
    horizontal segments and TopMetal1 for the vertical ones.
    """
    cell = fx.DffArray(n=4)
    layout = Layout(cell=cell, symbol=cell.symbol)
    fx.pnr(cell.schematic, layout)
    ring(cell.schematic, layout, ihp130.SG13G2().default_routing_spec,
        fx.layers.TopMetal2, fx.layers.TopMetal1, 2200, 3000)
    layout = layout.freeze()
    # The ring emits into the negative margin outside the core.
    assert min(r.rect.ly for r in layout.all(LayoutRect)) < 0
    assert ihp130.run_drc(layout).summary() == {}
    assert ihp130.run_lvs(layout, cell.symbol).clean()
