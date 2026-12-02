# SPDX-FileCopyrightText: 2026 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

"""
Rendering of layouts to PNG, without a browser: for looking at layouts from
scripts, documentation and tests.

The image is drawn as the web viewer (web/src/view/layout.js) draws it, from
the same data (webdata) and by the same rules: the LayoutStyle with its blend
mode, outlines, crosses and fill patterns, pixel centre sampling without
anti-aliasing, each layer counting once per pixel, the subcell pin rule, and
labels in Inconsolata. Unlike the viewer, labels have a halo in the
background color.

The time goes into two kernels, fill_edges and draw_lines, which work on
plain numpy arrays only. They are written with numpy; a C implementation with
the same contract can replace them.
"""

import functools
import io
import math
import struct
import tarfile
import threading
import unicodedata
import zlib
from importlib.resources import files
import numpy as np
from public import public
from ..core import *
from .webdata import webdata
from .. import vite

# Shapes per kernel call (see LayerRaster), and expanded elements (edge
# rows, line pixels) per step within the numpy kernels: together they bound
# the memory of the temporary arrays.
BATCH = 1 << 18
CHUNK = 1 << 22

def chunks(n: np.ndarray):
    """Slices of consecutive items whose n add up to at most CHUNK (or one
    item, if it alone exceeds CHUNK)."""
    cum = np.cumsum(n)
    start = 0
    while start < len(n):
        base = cum[start - 1] if start else 0
        end = max(int(np.searchsorted(cum, base + CHUNK, side='right')), start + 1)
        yield slice(start, end)
        start = end

def expand(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For items with n elements each: item index and index within the item
    of every element."""
    item = np.repeat(np.arange(len(n)), n)
    return item, np.arange(len(item)) - np.repeat(np.cumsum(n) - n, n)

def fill_edges(acc: np.ndarray, x0, y0, x1, y1, w):
    """
    Kernel: adds the winding numbers of polygon edges (pixel coordinates,
    y down) to acc (int32, H x W+1). In every row whose pixel centre lies
    in [min(y0, y1), max(y0, y1)), an edge going down adds w, an edge going
    up -w, at the first column whose centre is right of the edge. The
    cumulative sum of acc along x is then the winding number at each pixel
    centre.
    """
    h, w1 = acc.shape
    down = y1 > y0
    r0 = np.clip(np.ceil(np.minimum(y0, y1) - 0.5), 0, h).astype(np.int64)
    r1 = np.clip(np.ceil(np.maximum(y0, y1) - 0.5), 0, h).astype(np.int64)
    n = r1 - r0
    flat = acc.reshape(-1)
    for s in chunks(n):
        e, i = expand(n[s])
        if not len(e):
            continue
        e += s.start
        row = r0[e] + i
        x = x0[e] + (row + 0.5 - y0[e]) * (x1[e] - x0[e]) / (y1[e] - y0[e])
        col = np.clip(np.ceil(x - 0.5), 0, w1 - 1).astype(np.int64)
        np.add.at(flat, row * w1 + col, np.where(down[e], w[e], -w[e]).astype(np.int32))

def draw_lines(mask: np.ndarray, x0, y0, x1, y1):
    """
    Kernel: sets the pixels of lines (pixel coordinates, y down) in mask
    (bool, H x W). Along the line's major axis, every pixel centre in
    [min, max) of the line gets the pixel the line passes through there;
    the pixel of the end point (x1, y1) is set as well, so that closed
    outlines have no gap at the corner where two edges end.
    """
    h, w = mask.shape
    steep = np.abs(y1 - y0) > np.abs(x1 - x0)
    # Major (u) and minor (v) axis coordinates.
    u0, u1 = np.where(steep, y0, x0), np.where(steep, y1, x1)
    v0, v1 = np.where(steep, x0, y0), np.where(steep, x1, y1)
    # Only the pixel centres inside the image, so that the work does not
    # grow with the part of a line outside it (zoomed in with region).
    limit = np.where(steep, h, w)
    c0 = np.clip(np.ceil(np.minimum(u0, u1) - 0.5), 0, limit).astype(np.int64)
    c1 = np.clip(np.ceil(np.maximum(u0, u1) - 0.5), 0, limit).astype(np.int64)
    n = c1 - c0
    col, row = np.floor(x1).astype(np.int64), np.floor(y1).astype(np.int64)
    inside = (col >= 0) & (col < w) & (row >= 0) & (row < h)
    mask[row[inside], col[inside]] = True
    for s in chunks(n):
        e, i = expand(n[s])
        if not len(e):
            continue
        e += s.start
        u = c0[e] + i
        v = np.floor(v0[e] + (u + 0.5 - u0[e]) * (v1[e] - v0[e]) / (u1[e] - u0[e])).astype(np.int64)
        col, row = np.where(steep[e], v, u), np.where(steep[e], u, v)
        inside = (col >= 0) & (col < w) & (row >= 0) & (row < h)
        mask[row[inside], col[inside]] = True

def compose(m1: np.ndarray, m2: np.ndarray) -> np.ndarray:
    """m1 applied after m2, for arrays of webdata transforms (..., 6) (see
    composeTransforms in web/src/view/layout.js)."""
    a1, b1, c1, d1, tx1, ty1 = np.moveaxis(m1, -1, 0)
    a2, b2, c2, d2, tx2, ty2 = np.moveaxis(m2, -1, 0)
    return np.stack([
        a1*a2 + b1*c2, a1*b2 + b1*d2, c1*a2 + d1*c2, c1*b2 + d1*d2,
        a1*tx2 + b1*ty2 + tx1, c1*tx2 + d1*ty2 + ty1,
    ], axis=-1)

def apply(m: np.ndarray, x: np.ndarray, y: np.ndarray):
    """Points (x, y) under all transforms m (n x 6): arrays n x len(x)."""
    a, b, c, d, tx, ty = (m[:, i, None] for i in range(6))
    return a*x + b*y + tx, c*x + d*y + ty

def placements(cells, root: np.ndarray) -> dict:
    """Cell index -> transforms (n x 6) of all its placements, cell 0 placed
    by root (1 x 6)."""
    found = {}
    def visit(cell, m):
        found.setdefault(cell, []).append(m)
        inst = cells[cell]['instances']
        children = inst['cell']
        transforms = inst['transform'].reshape(-1, 6).astype(np.float64)
        for child in np.unique(children).tolist():
            t = transforms[children == child]
            visit(child, compose(m[:, None, :], t[None, :, :]).reshape(-1, 6))
    visit(0, root)
    return {cell: np.concatenate(ms) for cell, ms in found.items()}

def batches(n: int, per: int):
    """Slices of n placements with about BATCH shapes in all, for per shapes
    per placement."""
    step = max(1, BATCH // max(per, 1))
    for i in range(0, n, step):
        yield slice(i, i + step)

class LayerRaster:
    """Fill winding numbers and outline pixels of one layer. Shapes are
    transformed and passed to the kernels in batches of placements, so that
    memory does not grow with the number of shapes on the layer."""

    def __init__(self, size):
        w, h = size
        self.size = size
        self.acc = np.zeros((h, w + 1), np.int32)
        self.outline = np.zeros((h, w), bool)

    def add_rects(self, rects: np.ndarray, m: np.ndarray, cross: bool):
        r = rects.reshape(-1, 4).astype(np.float64)
        w, h = self.size
        for s in batches(len(m), len(r)):
            xa, ya = apply(m[s], r[:, 0], r[:, 1])
            xb, yb = apply(m[s], r[:, 2], r[:, 3])
            lx, ux = np.minimum(xa, xb).ravel(), np.maximum(xa, xb).ravel()
            ly, uy = np.minimum(ya, yb).ravel(), np.maximum(ya, yb).ravel()
            # Rects outside the image have no effect on it.
            keep = (ux >= 0) & (lx <= w) & (uy >= 0) & (ly <= h)
            lx, ly, ux, uy = lx[keep], ly[keep], ux[keep], uy[keep]
            # Left edge down, right edge up: winding 1 inside.
            fill_edges(self.acc, np.concatenate([lx, ux]), np.concatenate([ly, uy]),
                np.concatenate([lx, ux]), np.concatenate([uy, ly]), np.ones(2 * len(lx), np.int64))
            draw_lines(self.outline, np.concatenate([lx, ux, ux, lx]), np.concatenate([ly, ly, uy, uy]),
                np.concatenate([ux, ux, lx, lx]), np.concatenate([ly, uy, uy, ly]))
            if cross:
                draw_lines(self.outline, np.concatenate([lx, ux]), np.concatenate([ly, ly]),
                    np.concatenate([ux, lx]), np.concatenate([uy, uy]))

    def add_polys(self, offsets: np.ndarray, coords: np.ndarray, m: np.ndarray, cross: bool):
        # Polygons without vertices (repeated offsets) are left out.
        offs = np.unique(offsets.astype(np.int64))
        lengths = np.diff(offs)
        if not len(lengths):
            return
        xy = coords.reshape(-1, 2).astype(np.float64)
        poly = np.repeat(np.arange(len(lengths)), lengths)
        nxt = np.arange(len(xy)) + 1
        nxt[offs[1:] - 1] = offs[:-1] # each polygon's last vertex to its first
        area = np.add.reduceat(xy[:, 0] * xy[nxt, 1] - xy[nxt, 0] * xy[:, 1], offs[:-1])
        first = offs[:-1][lengths == 4]
        for s in batches(len(m), len(xy)):
            # Orientation of each polygon in each placement, so that the
            # interiors of all polygons get winding +1 (union, not
            # cancellation). Polygons with zero net area (e.g. a bowtie)
            # take either sign: their lobes are filled where no other shape
            # of the layer overlaps them (self-intersecting polygons are
            # invalid anyway).
            det = m[s, 0] * m[s, 3] - m[s, 1] * m[s, 2]
            w = np.where(det[:, None] * area[None, :] > 0, -1, 1)[:, poly]
            x, y = apply(m[s], xy[:, 0], xy[:, 1])
            x0, y0, x1, y1 = x.ravel(), y.ravel(), x[:, nxt].ravel(), y[:, nxt].ravel()
            fill_edges(self.acc, x0, y0, x1, y1, w.ravel())
            draw_lines(self.outline, x0, y0, x1, y1)
            if cross:
                # Diagonals of four-vertex polygons, as in the viewer.
                a, b = np.concatenate([first, first + 1]), np.concatenate([first + 2, first + 3])
                draw_lines(self.outline, x[:, a].ravel(), y[:, a].ravel(), x[:, b].ravel(), y[:, b].ravel())

    def masks(self) -> tuple[np.ndarray, np.ndarray]:
        """Fill and outline masks (bool, H x W)."""
        return np.cumsum(self.acc, axis=1)[:, :self.size[0]] != 0, self.outline

# Font of the labels, from the web frontend (as in loadLabels in
# web/src/view/layout.js: 20px Inconsolata, semi-condensed).
FONT = 'fonts/Inconsolata/Inconsolata-VariableFont_wdth,wght.ttf'
FONT_SIZE = 20
FONT_AXES = {'wght': 400, 'wdth': 87.5}
# FreeType faces must not be used by several threads at once, and faces
# must not be created or freed concurrently (they share FreeType's library
# object): font_lock guards font and its use.
font_lock = threading.Lock()
font = None

def font_face():
    """The label font (freetype.Face), created on first use: from the
    packaged frontend (webdist.tar) or, in editable installations, from the
    checkout's web/public."""
    global font
    with font_lock:
        if font is None:
            # Imported here: freetype-py fails on import if it cannot find
            # the FreeType library, which should affect labels only, not
            # ordec.layout.
            import freetype
            webdist_tar = files('ordec') / 'webdist.tar'
            if webdist_tar.is_file():
                with tarfile.open(webdist_tar) as tar:
                    data = tar.extractfile(f'./{FONT}').read()
            elif vite.available():
                data = (vite.web_path / 'public' / FONT).read_bytes()
            else:
                raise FileNotFoundError("Neither webdist.tar nor the web/ directory of a checkout was found.")
            face = freetype.Face(io.BytesIO(data))
            face.set_var_design_coords([FONT_AXES[axis.tag] for axis in face.get_variation_info().axes])
            face.set_pixel_sizes(0, FONT_SIZE)
            font = face
        return font

def line_height() -> int:
    face = font_face()
    return math.ceil((face.size.ascender - face.size.descender) / 64)

def overlap(start: int, size: int, limit: int) -> tuple[slice, slice] | None:
    """Slices of the part of [start, start + size) inside [0, limit): in
    target coordinates and relative to start, or None if there is none."""
    lo, hi = max(start, 0), min(start + size, limit)
    if lo >= hi:
        return None
    return slice(lo, hi), slice(lo - start, hi - start)

def line_bitmap(line: str) -> tuple[np.ndarray, np.ndarray]:
    """
    Text and halo coverage (float32, 0..1) of one label line, line_height()
    rows high plus one pixel of halo on each side. Unprintable characters
    are shown by their Python escape (e.g. \\x01). Characters missing in
    Inconsolata (e.g. CJK) are left blank.
    """
    import freetype
    # Precomposed characters: without text shaping, a combining mark would
    # be drawn after its base character instead of on it.
    line = unicodedata.normalize('NFC', line)
    line = ''.join(c if c.isprintable() else repr(c)[1:-1] for c in line)
    face = font_face()
    glyphs = []
    pen = 0
    with font_lock:
        ascender = face.size.ascender // 64
        for c in line:
            face.load_char(c, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_LIGHT)
            g = face.glyph
            bm = g.bitmap
            a = np.array(bm.buffer, np.uint8).reshape(bm.rows, bm.pitch)[:, :bm.width]
            glyphs.append((pen + g.bitmap_left, ascender - g.bitmap_top, a))
            pen += g.advance.x // 64
    text = np.zeros((line_height() + 2, pen + 2), np.float32)
    for x, y, a in glyphs:
        # Glyphs may reach beyond the line box (e.g. combining marks at its
        # end); they are cut there.
        oy = overlap(y + 1, a.shape[0], text.shape[0])
        ox = overlap(x + 1, a.shape[1], text.shape[1])
        if oy and ox:
            text[oy[0], ox[0]] = np.maximum(text[oy[0], ox[0]], a[oy[1], ox[1]] / 255)
    halo = text.copy()
    p = np.pad(text, 1)
    for dy in range(3):
        for dx in range(3):
            halo = np.maximum(halo, p[dy:dy + text.shape[0], dx:dx + text.shape[1]])
    return text, halo

def draw_label(img: np.ndarray, x: float, y: float, text: str, color, background, bitmap):
    """Draws a label centered on (x, y), each line centered horizontally (see
    addLine in web/src/view/layout.js). bitmap is line_bitmap or a cache of
    it."""
    lines = text.split('\n')
    lh = line_height()
    top = round(y) - math.ceil(len(lines) * lh / 2)
    for j, line in enumerate(lines):
        if not line:
            continue
        t, halo = bitmap(line)
        # Line box position, the bitmaps having a 1 px margin.
        x0 = round(x) - math.ceil((t.shape[1] - 2) / 2) - 1
        y0 = top + j * lh - 1
        oy = overlap(y0, t.shape[0], img.shape[0])
        ox = overlap(x0, t.shape[1], img.shape[1])
        if not (oy and ox):
            continue
        a, b = t[oy[1], ox[1]][..., None], halo[oy[1], ox[1]][..., None]
        region = img[oy[0], ox[0]]
        region[:] = region * (1 - b) + background * b
        region[:] = region * (1 - a) + color * a

def png(rgb: np.ndarray) -> bytes:
    """PNG data of an RGB image (H x W x 3, uint8)."""
    h, w, _ = rgb.shape
    # Every row starts with its filter type (0: none).
    raw = np.concatenate([np.zeros((h, 1), np.uint8), rgb.reshape(h, -1)], axis=1).tobytes()
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    return b''.join([
        b'\x89PNG\r\n\x1a\n',
        chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)),
        chunk(b'IDAT', zlib.compress(raw, 6)),
        chunk(b'IEND', b''),
    ])

def rgb01(color: RGBColor) -> np.ndarray:
    return np.array([color.r, color.g, color.b], np.float32) / 255

def is_light(color: RGBColor) -> bool:
    """Same test as isLightBackground in web/src/view/layout-style.js."""
    return 0.3*color.r + 0.6*color.g + 0.1*color.b > 0.5 * 255

# Blend mode gains at the viewer's default intensity (see drawGLShapes and
# drawGLPost in web/src/view/layout.js).
GAIN = {'additive': math.exp(-20/15), 'over': 1, 'mix': 1, 'max': 1, 'ink': 0.25}
GAIN_MIX_POST = 1.5

def blend(buf: np.ndarray, mode: str, idx: np.ndarray, color: np.ndarray, weight: float):
    """Adds a layer's contribution of one color to the pixels idx of the
    intermediate buffer (H*W x 4), as layout-shapes.frag with the blending
    of drawGLShapes."""
    g = GAIN[mode]
    if mode == 'additive':
        buf[idx, :3] += -np.log(1 - 0.95 * color) * g * weight
    elif mode == 'ink':
        buf[idx, :3] += -np.log(1 - 0.95 * (1 - color)) * g * weight
    elif mode == 'over':
        buf[idx] = np.append(color * weight, weight) + buf[idx] * (1 - weight)
    elif mode == 'mix':
        buf[idx] += np.append(color * weight, weight)
    else: # max
        buf[idx] = np.maximum(buf[idx], np.append(color * weight * g, weight))

def post(buf: np.ndarray, mode: str, bg: np.ndarray) -> np.ndarray:
    """Colors of the intermediate buffer on background bg, as
    layout-post.frag."""
    rgb, a = buf[:, :3], buf[:, 3:]
    if mode == 'additive':
        o = 1 - (1 - bg) * np.exp(-rgb)
    elif mode == 'mix':
        avg = np.divide(rgb, a, out=np.zeros_like(rgb), where=a > 0)
        t = 1 - np.exp(-a * GAIN_MIX_POST)
        o = bg + (avg - bg) * t
    elif mode == 'ink':
        o = bg * np.exp(-rgb)
    else: # over, max
        o = rgb + bg * (1 - np.minimum(a, 1))
    return np.clip(o, 0, 1)

@public
def render_png(layout: Layout.Frozen, path=None, *, region: Rect4I | None = None, size: int = 1600,
    labels: bool = True, subcell_pins: bool = False, style: LayoutStyle | None = None) -> bytes | None:
    """
    Renders a layout to PNG, as the web viewer shows it.

    Args:
        layout: The layout.
        path: File to write the PNG to. If None, the PNG is returned.
        region: Area to render, in layout coordinates. Defaults to the
            extent of the layout plus a small margin.
        size: Size of the longer side of the image in pixels.
        labels: Whether labels are drawn.
        subcell_pins: Whether the shapes and labels on pin layers (pins) of
            instantiated cells are drawn, not only those of the layout
            itself.
        style: LayoutStyle to use. Defaults to the default LayoutStyle of
            the layout's LayerStack. The user's customization of it, which
            the web viewer applies, is not applied here.

    Returns:
        The PNG data if path is None, else None.

    Raises:
        ValueError: If the layout is empty and no region is given, or if
            style is for another LayerStack than the layout's.
    """
    _, data = webdata(layout, style=style)
    wstyle = data['style'] # the LayoutStyle as sent to the viewer
    mode = 'additive' if wstyle is None else wstyle['blend']
    background = RGBColor(0, 0, 0) if wstyle is None else wstyle['background']
    light = is_light(background)

    if region is None:
        if data['extent'] is None:
            raise ValueError("The layout is empty and no region is given.")
        lx, ly, ux, uy = data['extent']
        pad = max(ux - lx, uy - ly, 1) * 0.02
        lx, ly, ux, uy = lx - pad, ly - pad, ux + pad, uy + pad
    else:
        lx, ly, ux, uy = region.lx, region.ly, region.ux, region.uy
    scale = size / max(ux - lx, uy - ly, 1) # pixels per layout unit
    w = max(1, round((ux - lx) * scale))
    h = max(1, round((uy - ly) * scale))

    cells = data['cells']
    # Layout coordinates to pixels, y pointing down:
    places = placements(cells, np.array([[scale, 0, 0, -scale, -lx*scale, uy*scale]]))
    # Layers drawn for the layout itself only (see subcell_pins).
    top_only = set() if subcell_pins else {l['nid'] for l in data['layers'] if l['pin']}
    entries = [{e['layer']: e for e in cell['layers']} for cell in cells]
    patterns = {p['name']: p['rows'] for p in wstyle['patterns']} if wstyle else {}

    buf = np.zeros((h * w, 4), np.float32)
    # Drawing order as layerOrder in web/src/view/layout-style.js: the
    # LayoutStyle order, then the unstyled layers in plain white (black on
    # light backgrounds).
    for layer in sorted(data['layers'], key=lambda l: (l['order'] is None, l['order'] or 0, l['nid'])):
        nid = layer['nid']
        unstyled = layer['order'] is None
        fill = (RGBColor(0, 0, 0) if light else RGBColor(255, 255, 255)) if unstyled else layer['styleFill']
        stroke = None if unstyled else layer['styleStroke']
        if fill is None and stroke is None:
            continue
        raster = LayerRaster((w, h))
        for cell, m in places.items():
            entry = entries[cell].get(nid)
            if entry is None or (cell != 0 and nid in top_only):
                continue
            raster.add_rects(entry['rects'], m, layer['styleCrossRect'])
            raster.add_polys(entry['polyOffsets'], entry['polyCoords'], m, layer['styleCrossRect'])
        fill_mask, outline = raster.masks()
        # Outline first; the fill leaves its pixels alone (one contribution
        # per layer and pixel, as with the depth test in the viewer).
        if stroke is not None:
            blend(buf, mode, np.flatnonzero(outline), rgb01(stroke), 1.0)
        if fill is not None:
            if stroke is not None:
                fill_mask &= ~outline
            if layer['pattern'] is not None:
                # 16 x 16 bits, top row first, most significant bit left,
                # anchored at the image's top left corner.
                bits = np.array([[row >> (15 - x) & 1 for x in range(16)] for row in patterns[layer['pattern']]], bool)
                fill_mask &= bits[np.arange(h)[:, None] % 16, np.arange(w)[None, :] % 16]
            weight = wstyle['opacity'] if mode == 'over' else 1.0
            blend(buf, mode, np.flatnonzero(fill_mask), rgb01(fill), weight)
    bg = rgb01(background)
    img = post(buf, mode, bg).reshape(h, w, 3)

    if labels:
        color = np.zeros(3, np.float32) if light else np.ones(3, np.float32)
        # Label lines repeat (e.g. pin names of standard cells); cached for
        # this image only.
        bitmap = functools.cache(line_bitmap)
        for cell, m in places.items():
            for entry in cells[cell]['layers']:
                if cell != 0 and entry['layer'] in top_only:
                    continue
                for label in entry['labels']:
                    text = label['text']
                    xs, ys = apply(m, np.float64(label['pos'][0]), np.float64(label['pos'][1]))
                    xs, ys = xs.ravel(), ys.ravel()
                    # Only placements whose label reaches into the image (half
                    # its extent around the position, plus rounding).
                    lines = text.split('\n')
                    rx = max(bitmap(line)[0].shape[1] for line in lines) / 2 + 1
                    ry = len(lines) * line_height() / 2 + 2
                    near = (xs > -rx) & (xs < w + rx) & (ys > -ry) & (ys < h + ry)
                    for x, y in zip(xs[near].tolist(), ys[near].tolist()):
                        draw_label(img, x, y, text, color, bg, bitmap)

    data = png((img * 255 + 0.5).astype(np.uint8))
    if path is None:
        return data
    with open(path, 'wb') as f:
        f.write(data)
