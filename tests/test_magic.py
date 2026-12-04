# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0
import subprocess
from textwrap import dedent

import pytest

from ordec.core import *
from ordec.layout import gdsrecords
from ordec.lib import sky130, ihp130

pytestmark = pytest.mark.magic


def test_run_magic(tmp_path):
    (tmp_path / "gen.tcl").write_text(dedent("""\
        load top
        magic::gencell sky130::sky130_fd_pr__nfet_01v8 m1 w $w l 0.15
        select top cell
        gds write $gds
        """))
    sky130.run_magic("gen.tcl", tmp_path, capture="gen.log", w=1.0, gds="top.gds")
    _, structures = gdsrecords.scan((tmp_path / "top.gds").read_bytes())
    assert any(name.startswith(b"sky130_fd_pr__nfet_01v8_") for name, _, _ in structures)

    (tmp_path / "fail.tcl").write_text("no_such_command\n")
    with pytest.raises(subprocess.CalledProcessError):
        sky130.run_magic("fail.tcl", tmp_path, capture="fail.log")
    assert "no_such_command" in (tmp_path / "fail.log").read_text()


@viewgen_noctx
def sky130_layers():
    layers = LayerStack(unit=R('1n'))
    layers.met1 = Layer(gdslayer_shapes=GdsLayer(68, 20))
    return layers


@viewgen_noctx
def ihp130_layers():
    layers = LayerStack(unit=R('1n'))
    layers.met1 = Layer(gdslayer_shapes=GdsLayer(8, 0))
    return layers


LAYERS = {"sky130": sky130_layers, "ihp130": ihp130_layers}


class Sub(Cell):
    """Two met1 rects 100 nm apart, below the met1 spacing of both PDKs."""
    pdk = Parameter(str)

    @viewgen_noctx
    def layout(self):
        l = Layout(ref_layers=LAYERS[self.pdk](), cell=self)
        l % LayoutRect(layer=l.ref_layers.met1, rect=Rect4I(0, 0, 1000, 1000))
        l % LayoutRect(layer=l.ref_layers.met1, rect=Rect4I(1100, 0, 2100, 1000))
        return l


class Top(Cell):
    """Sub three times, one rotated, and a met1 rect 100 nm left of sub1."""
    pdk = Parameter(str)

    @viewgen_noctx
    def layout(self):
        l = Layout(ref_layers=LAYERS[self.pdk](), cell=self)
        l.sub1 = LayoutInstance(ref=Sub(self.pdk).layout, pos=(0, 0))
        l.sub2 = LayoutInstance(ref=Sub(self.pdk).layout, pos=(0, 5000))
        l.sub3 = LayoutInstance(ref=Sub(self.pdk).layout, pos=(5000, 10000), orient=R90)
        l % LayoutRect(layer=l.ref_layers.met1, rect=Rect4I(-1100, 0, -100, 1000))
        return l


# The startup file of ihp-sg13g2 sets magic's units to microns, the one of
# sky130A does not; the error boxes must come out the same in both.
@pytest.mark.parametrize("pdk, name, rule, description, space", [
    (sky130, "sky130", "met1.2", "Metal1 spacing < 0.14um (met1.2)", 140),
    pytest.param(ihp130, "ihp130", "M1.b", "Metal1 spacing < 0.18um (M1.b)", 180, marks=pytest.mark.ihp130),
], ids=["sky130", "ihp130"])
def test_run_magic_drc(pdk, name, rule, description, space):
    top, sub = Top(name).layout, Sub(name).layout
    report = pdk.run_magic_drc(top)
    # As in KLayout's deep mode (test_ihp130_drc_hier), Sub's violation is
    # attached once to Sub, in its coordinates, and the cross-hierarchy one
    # to the top cell. Magic marks a violation on both of its shapes.
    assert report.summary() == {rule: 4}
    assert [c.description for c in report.all(DrcCategory)] == [description]
    assert {c.ref_layout for c in report.all(DrcCell)} == {top, sub}
    d = space - 100
    assert {(b.item.cell.ref_layout, b.rect) for b in report.all(DrcBox)} == {
        (sub, Rect4I(1000 - d, 0, 1000, 1000)), (sub, Rect4I(1100, 0, 1100 + d, 1000)),
        (top, Rect4I(-100 - d, 0, -100, 1000)), (top, Rect4I(0, 0, d, 1000))}
