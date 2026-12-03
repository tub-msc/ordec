# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import pytest

from ordec.core import *
from ordec.extlibrary import ExtLibrary
from ordec.lib import ihp130

@pytest.mark.ihp130
def test_read_lef():
    lef = ihp130.pdk().stdcell_lef
    layers = ihp130.SG13G2().layers

    lib = ExtLibrary()
    lib.read_lef(lef, layers)

    inv = lib["sg13g2_inv_1"].symbol
    pin_names = {pin.full_path_str() for pin in inv.all(Pin)}
    assert pin_names == {"A", "Y", "VDD", "VSS"}

    assert inv.A.pintype == PinType.In
    assert inv.Y.pintype == PinType.Out
    assert inv.VSS.pintype == PinType.Inout
    assert inv.VDD.pintype == PinType.Inout

    abstract = lib["sg13g2_inv_1"].abstract
    a_rects = [(p.ref.layer, p.ref.rect) for p in abstract.all(LayoutPin) if p.pin == inv.A]
    assert a_rects == [(layers.Metal1, Rect4I(310, 1520, 625, 1850))]
    boundary = [r.rect for r in abstract.all(LayoutRect) if r.layer == layers.prBoundary]
    assert boundary == [Rect4I(0, 0, 1440, 3780)]

@pytest.mark.xfail(reason="Undesirable behavior of sc-leflib, raising cryptic LefReaderException instead of FileNotFoundError.")
def test_read_lef_file_not_found():
    lib = ExtLibrary()
    with pytest.raises(FileNotFoundError):
        lib.read_lef("/does_not_exist")
