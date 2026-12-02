# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import io
import math
import numpy as np
from PIL import Image
from ordec.core import *
from ordec.lib.ihp130 import SG13G2
from ordec.layout import render_png, flatten
from ordec.layout.style import apply_customization
from .lib.layoutgl_example import layoutgl_example

def png_image(png) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert('RGB')

# 1 pixel = 10 layout units at size 100, y pointing down.
REGION = Rect4I(0, 0, 1000, 1000)

def pixel(img, x, y):
    return img.getpixel((x // 10, (1000 - y) // 10))

def test_render_png():
    img = png_image(render_png(layoutgl_example(), size=100, region=REGION,
        labels=False, subcell_pins=True))
    assert img.size == (100, 100)
    assert pixel(img, 900, 100) == (0, 0, 0) # background
    # Metal1 only, Metal3.pin only (from the rotated subcell instance), both:
    metal1, metal3, both = pixel(img, 100, 900), pixel(img, 700, 300), pixel(img, 300, 300)
    assert len({metal1, metal3, both, (0, 0, 0)}) == 4

    # Without subcell_pins, the pin layers of the subcell are left out.
    default = png_image(render_png(layoutgl_example(), size=100, region=REGION))
    assert pixel(default, 700, 300) == (0, 0, 0)
    assert pixel(default, 100, 900) == metal1
    assert default != png_image(render_png(layoutgl_example(), size=100, region=REGION, labels=False))

def test_render_png_blend():
    # A Metal2 triangle, with a Metal3 square (drawn above it) overlapping its
    # corner, in every blend mode of a given LayoutStyle, on a grey
    # background: the colors of the viewer's shaders at default intensity.
    layers = SG13G2().layers
    l = Layout(ref_layers=layers)
    l % LayoutPoly(layer=layers.Metal2, vertices=[Vec2I(0, 0), Vec2I(1000, 0), Vec2I(0, 1000)])
    l % LayoutRect(layer=layers.Metal3, rect=Rect4I(0, 0, 200, 200))
    b, c, c3 = 0x40 / 255, np.array([0xcc, 0xcc, 0xd9]) / 255, np.array([0xd8, 0, 0]) / 255
    expected = {
        LayoutBlend.Additive: 1 - (1 - b) * (1 - 0.95 * c) ** math.exp(-20/15),
        LayoutBlend.Over: 0.5 * c + 0.5 * b, # opacity 0.5
        LayoutBlend.Mix: b + (c - b) * (1 - math.exp(-1.5)),
        LayoutBlend.Max: c,
        LayoutBlend.Ink: b * (1 - 0.95 * (1 - c)) ** 0.25,
    }
    imgs = {}
    for blend in LayoutBlend:
        style = apply_customization(SG13G2().layout_style, {'blend': blend.value, 'background': '#404040', 'opacity': 0.5})
        imgs[blend] = img = png_image(render_png(l.freeze(), size=100, region=REGION, style=style))
        assert pixel(img, 800, 800) == (0x40,) * 3, blend
        assert np.abs(np.array(pixel(img, 300, 300)) - 255 * expected[blend]).max() <= 1, blend
    # Over mode: Metal3 over Metal2 over the background.
    over = 0.5 * c3 + 0.5 * (0.5 * c + 0.5 * b)
    assert np.abs(np.array(pixel(imgs[LayoutBlend.Over], 100, 100)) - 255 * over).max() <= 1

def test_render_pixels():
    # Exact pixels: 1 pixel = 8 layout units (exact in floating point).
    # Pixel (row, col) has its centre at layout (8*col + 4, 1024 - 8*row - 4).
    layers = SG13G2().layers
    style = apply_customization(SG13G2().layout_style, {'layers': {
        'Metal1': {'fill': '#3366cc', 'stroke': '#ffffff'},
        'Metal3': {'fill': '#d80000', 'pattern': 'dots'},
    }})
    l = Layout(ref_layers=layers)
    # Rows 50-90, columns 10-60:
    l % LayoutRect(layer=layers.Metal1, rect=Rect4I(80, 304, 480, 624))
    # A rect and an overlapping triangle (slanted edge; edges and vertices
    # off the pixel grid), crossed rect and 4-vertex polygon, patterned rect,
    # rect across the image edge, label.
    l % LayoutRect(layer=layers.Metal2, rect=Rect4I(560, 304, 720, 466))
    l % LayoutPoly(layer=layers.Metal2, vertices=[Vec2I(560, 302), Vec2I(560, 546), Vec2I(720, 302)])
    l % LayoutRect(layer=layers.Via1, rect=Rect4I(80, 784, 240, 944))
    l % LayoutPoly(layer=layers.Via2, vertices=[Vec2I(320, 784), Vec2I(480, 784), Vec2I(480, 944), Vec2I(320, 944)])
    l % LayoutRect(layer=layers.Metal3, rect=Rect4I(560, 784, 800, 944))
    l % LayoutRect(layer=layers.Metal5, rect=Rect4I(-40, 0, 40, 40))
    l % LayoutLabel(layer=layers.Metal4, pos=Vec2I(512, 144), text='MMMMMMMM')
    a = np.asarray(png_image(render_png(l.freeze(), size=128, region=Rect4I(0, 0, 1024, 1024), style=style)))
    bg = (0, 0, 0)

    # Outline (rows 50 and 90, columns 10 and 60) over fill (the rest).
    win = a[45:95, 5:65]
    outline, fill = a[50, 10], a[70, 30]
    box = np.zeros(win.shape[:2], bool)
    box[5:46, 5:56] = True
    inner = np.zeros_like(box)
    inner[6:45, 6:55] = True
    assert ((win == outline).all(-1) == (box & ~inner)).all()
    assert ((win == fill).all(-1) == inner).all()
    # Additive blend of #3366cc at the viewer's default intensity.
    expected = [255 * (1 - (1 - 0.95 * c / 255) ** math.exp(-20/15)) for c in (0x33, 0x66, 0xcc)]
    assert np.abs(fill - expected).max() <= 1

    # Union of rect and triangle: exactly the pixel centres in either.
    rows, cols = np.mgrid[0:128, 0:128]
    x, y = 8 * cols + 4, 1024 - 8 * rows - 4
    union = ((x > 560) & (x < 720) & (y > 304) & (y < 466)) \
        | ((x > 560) & (y > 302) & (61 * x + 40 * y < 56000))
    assert ((a == a[85, 75]).all(-1) == union).all()
    # The rect across the left image edge.
    assert tuple(a[126, 2]) != bg
    # Crosses of the rect and of the polygon, nothing else inside them.
    assert tuple(a[20, 20]) == tuple(a[19, 20]) != bg and tuple(a[15, 20]) == bg
    assert tuple(a[20, 50]) == tuple(a[19, 50]) != bg and tuple(a[15, 50]) == bg
    # The dots pattern, anchored at the top left corner: set at (16, 80)
    # and (18, 82), not at (16, 81).
    assert tuple(a[16, 80]) == tuple(a[18, 82]) != bg and tuple(a[16, 81]) == bg
    # The label (white text, by its bright pixels) is centered on (row 110,
    # column 64): its line box is, and Inconsolata's capitals lie about in
    # the middle of the line box.
    text = (a[95:125] > 127).all(-1)
    cols, rows = np.nonzero(text.any(0))[0], np.nonzero(text.any(1))[0] + 95
    assert abs((cols.min() + cols.max()) / 2 - 64) <= 1
    assert abs((rows.min() + rows.max()) / 2 - 110) <= 1

def test_render_hierarchy():
    # Instances in all orientations and an instance array of a cell with
    # overlapping polygons in both vertex orders render as their flattening.
    layers = SG13G2().layers
    sub = Layout(ref_layers=layers)
    sub % LayoutPoly(layer=layers.Metal1, vertices=[Vec2I(0, 0), Vec2I(0, 300), Vec2I(100, 300),
        Vec2I(100, 100), Vec2I(300, 100), Vec2I(300, 0)])
    sub % LayoutPoly(layer=layers.Metal1, vertices=[Vec2I(50, 50), Vec2I(250, 50), Vec2I(50, 250)])
    sub % LayoutRect(layer=layers.Metal1, rect=Rect4I(0, 0, 120, 40))
    sub = sub.freeze()
    top = Layout(ref_layers=layers)
    for i, orient in enumerate(D4):
        top % LayoutInstance(pos=Vec2I(500 + 800*(i % 4), 500 + 800*(i // 4)), orient=orient, ref=sub)
    top % LayoutInstanceArray(pos=Vec2I(500, 2100), orient=D4.MY90, ref=sub,
        cols=3, rows=2, vec_col=Vec2I(800, 0), vec_row=Vec2I(0, 500))
    region = Rect4I(-100, -100, 3400, 3400)
    hier = render_png(top.freeze(), size=350, region=region)
    # Union, not cancellation: in the R0 instance, where the L and the
    # triangle overlap looks like where only the L is.
    img = png_image(hier)
    at = lambda x, y: img.getpixel(((500 + x + 100) // 10, (3400 - 500 - y) // 10))
    assert at(75, 75) == at(80, 290) != (0, 0, 0)
    flatten(top)
    assert hier == render_png(top.freeze(), size=350, region=region)
