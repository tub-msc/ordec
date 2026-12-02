# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import os
import numpy as np
from public import public
from ..core import *
from .helpers import path_to_poly_vertices, check_ref_layers, _interior_point
from .style import (default_style, user_style_path, read_customization,
    apply_customization, layer_name)

INT32_MIN = -2**31
INT32_MAX = 2**31 - 1

def int32(values) -> np.ndarray:
    a = np.asarray(values, dtype=np.int64)
    if a.size and (a.min() < INT32_MIN or a.max() > INT32_MAX):
        raise ValueError("Layout coordinates exceed the int32 range of the web viewer.")
    return a.astype(np.int32)

def td4_matrix(t: TD4I) -> tuple[int]:
    """(a, b, c, d, tx, ty) with x' = a*x + b*y + tx, y' = c*x + d*y + ty."""
    o = t * Vec2I(0, 0)
    ex = t * Vec2I(1, 0) - o
    ey = t * Vec2I(0, 1) - o
    return (ex.x, ey.x, ex.y, ey.y, o.x, o.y)

# (a, b, c, d) of each orientation: an instance's matrix is that of its
# orient, translated by its pos (see LayoutInstance.loc_transform). Building
# the TD4 per instance is slow for layouts with many instances.
D4_MATRIX = {o: td4_matrix(Vec2I(0, 0).transl() * o)[:4] for o in D4}

def transform_extents(m: np.ndarray, extents: np.ndarray):
    """Bounding box (lx, ly, ux, uy) of extents (n x 4) under matrices m
    (n x 6), or None for n = 0."""
    if not len(m):
        return None
    a, b, c, d, tx, ty = m.T
    lx, ly, ux, uy = extents.T
    xs = np.stack([a*x + b*y + tx for x in (lx, ux) for y in (ly, uy)])
    ys = np.stack([c*x + d*y + ty for x in (lx, ux) for y in (ly, uy)])
    return (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))

def union_extent(e1, e2):
    if e1 is None:
        return e2
    if e2 is None:
        return e1
    return (min(e1[0], e2[0]), min(e1[1], e2[1]), max(e1[2], e2[2]), max(e1[3], e2[3]))

def layer_styles(style: LayoutStyle | None) -> dict:
    """Layer nid -> weblayer style dict (see WebdataBuilder.weblayer)."""
    if style is None:
        return {}
    return {node.layer.nid: {
        'order': i,
        'styleFill': node.fill,
        'styleStroke': node.stroke,
        'styleCrossRect': node.cross,
        'pattern': None if node.pattern is None else node.pattern.name,
    } for i, node in enumerate(style.all(LayoutStyleLayer))}

# Layers without style have order None (see layerFill in
# web/src/view/layout-style.js).
NO_LAYER_STYLE = {
    'order': None,
    'styleFill': None,
    'styleStroke': None,
    'styleCrossRect': False,
    'pattern': None,
}

class WebdataBuilder:
    def __init__(self, top: Layout, style: LayoutStyle | None, default: LayoutStyle | None):
        self.ref_layers = top.ref_layers
        self.layer_styles = layer_styles(style)
        self.default_layer_styles = layer_styles(default)
        self.directory = Directory()
        self.cells = [] # cell dicts, index = cell id
        self.cell_ids = {} # id(subgraph) -> cell id
        self.extents = [] # per cell id, whole hierarchy below
        self.layers = {} # Layer nid -> weblayer dict
        self.add_cell(top)

    def weblayer(self, nid):
        if nid not in self.layers:
            layer = self.ref_layers.subgraph.cursor_at(nid)
            self.layers[nid] = {
                'nid': nid,
                'path': layer_name(layer),
                # Pin layers hold the pins of LayoutPins and, in layouts read
                # from GDS (e.g. standard cells), the pin shapes and labels.
                'pin': layer.is_pinlayer,
                **self.layer_styles.get(nid, NO_LAYER_STYLE),
                # For resetting the layer to the default style in the viewer.
                'default': self.default_layer_styles.get(nid, NO_LAYER_STYLE),
            }
        return nid

    def add_cell(self, layout: Layout) -> int:
        key = id(layout.subgraph)
        if key in self.cell_ids:
            return self.cell_ids[key]
        cell_id = len(self.cells)
        self.cell_ids[key] = cell_id
        cell = {}
        self.cells.append(cell)
        self.extents.append(None)

        polys = {} # layer nid -> list of vertex lists
        labels = {} # layer nid -> list of labels
        def add_poly(layer_nid, vertices):
            polys.setdefault(self.weblayer(layer_nid), []).append(vertices)
        def add_label(layer_nid, pos, text):
            labels.setdefault(self.weblayer(layer_nid), []).append({
                'pos': [pos.x, pos.y], 'text': text})

        for poly in layout.all(LayoutPoly):
            add_poly(poly.layer.nid, poly.vertices())
        for path in layout.all(LayoutPath):
            add_poly(path.layer.nid, path_to_poly_vertices(path))
        for pin in layout.all(LayoutPin):
            ref = pin.ref
            if isinstance(ref, LayoutPoly):
                vertices = ref.vertices()
            elif isinstance(ref, LayoutPath):
                vertices = path_to_poly_vertices(ref)
            elif isinstance(ref, LayoutRect):
                r = ref.rect
                vertices = [Vec2I(r.lx, r.ly), Vec2I(r.ux, r.ly), Vec2I(r.ux, r.uy), Vec2I(r.lx, r.uy)]
            else:
                raise TypeError(f"Unsupported LayoutPin ref type {type(ref).__name__}.")
            pinlayer = ref.layer.pinlayer().nid
            add_poly(pinlayer, vertices)
            add_label(pinlayer, _interior_point(vertices), self.directory.name_node(pin.pin))
        for label in layout.all(LayoutLabel):
            add_label(label.layer.nid, label.pos, label.text)

        # Rects grouped by layer with one stable sort (nid order within a
        # layer is kept).
        rects = layout.arrays(LayoutRect)
        order = np.argsort(rects['layer'], kind='stable')
        rect_layers, starts = np.unique(rects['layer'][order], return_index=True)
        rects_of_layer = dict(zip(rect_layers.tolist(),
            np.split(rects['rect'][order], starts[1:])))
        for nid in rects_of_layer:
            self.weblayer(nid)

        extent = None
        cell['layers'] = []
        no_rects = np.empty((0, 4), dtype=np.int64)
        for nid in sorted(rects_of_layer.keys() | polys.keys() | labels.keys()):
            entry = {'layer': nid}
            r = rects_of_layer.get(nid, no_rects)
            entry['rects'] = int32(r.reshape(-1))
            if len(r):
                extent = union_extent(extent, (int(r[:, 0].min()), int(r[:, 1].min()),
                    int(r[:, 2].max()), int(r[:, 3].max())))
            pl = polys.get(nid, [])
            coords = [c for vertices in pl for v in vertices for c in (v.x, v.y)]
            entry['polyOffsets'] = int32(np.cumsum([0] + [len(v) for v in pl]))
            entry['polyCoords'] = int32(coords)
            if coords:
                xs, ys = coords[0::2], coords[1::2]
                extent = union_extent(extent, (min(xs), min(ys), max(xs), max(ys)))
            entry['labels'] = labels.get(nid, [])
            for label in entry['labels']:
                x, y = label['pos']
                extent = union_extent(extent, (x, y, x, y))
            cell['layers'].append(entry)

        inst_cells = []
        inst_matrices = []
        for inst in layout.all(LayoutInstance):
            check_ref_layers(layout, inst)
            pos = inst.pos
            inst_cells.append(self.add_cell(inst.ref))
            inst_matrices.append((*D4_MATRIX[inst.orient], pos.x, pos.y))
        for inst in layout.all(LayoutInstanceArray):
            check_ref_layers(layout, inst)
            child = self.add_cell(inst.ref)
            a, b, c, d, tx, ty = td4_matrix(inst.loc_transform())
            for col in range(inst.cols):
                for row in range(inst.rows):
                    off = col*inst.vec_col + row*inst.vec_row
                    inst_cells.append(child)
                    inst_matrices.append((a, b, c, d, tx + off.x, ty + off.y))
        inst_cells = np.array(inst_cells, dtype=np.int64)
        inst_matrices = np.array(inst_matrices, dtype=np.int64).reshape(-1, 6)
        # Extents of the instances, of those whose cell has any.
        has_extent = np.array([self.extents[c] is not None for c in inst_cells.tolist()], dtype=bool)
        child_extents = np.array([self.extents[c] for c in inst_cells[has_extent].tolist()], dtype=np.int64).reshape(-1, 4)
        extent = union_extent(extent, transform_extents(inst_matrices[has_extent], child_extents))
        cell['instances'] = {
            'cell': int32(inst_cells),
            'transform': int32(inst_matrices.reshape(-1)),
        }
        self.extents[cell_id] = extent
        return cell_id

def websettings(style: LayoutStyle) -> dict:
    return {
        'background': style.background,
        'blend': style.blend.value,
        'opacity': style.opacity,
    }

@public
def webstyle(style: LayoutStyle | None, default: LayoutStyle | None,
        customization: dict | None) -> dict | None:
    if style is None:
        return None
    user_settings = [k for k in customization or {} if k not in ('layers', 'patterns')]
    user_layers = list((customization or {}).get('layers', {}))
    return {
        'key': style.key,
        # The user's customization file (written by the viewer's style
        # editing) and which settings and layers it sets.
        'userFile': str(user_style_path(style.key)),
        'customized': bool(user_settings or user_layers),
        'userSettings': user_settings,
        'userLayers': user_layers,
        # Set in container images: files written there are lost with the
        # container (see the images in flake.nix).
        'userFileEphemeral': os.environ.get('ORDEC_CONFIG_EPHEMERAL', '') not in ('', '0'),
        **websettings(style),
        # Pattern rows as 16-bit integers, top first, most significant bit
        # left (see LayoutStylePattern).
        'patterns': [{
            'name': p.name,
            'rows': [int.from_bytes(p.bits[2*y:2*y + 2], 'big') for y in range(16)],
        } for p in style.all(LayoutStylePattern)],
        # For resetting to the default style in the viewer.
        'default': websettings(default),
    }

def webdata(layout: Layout.Frozen, customize: bool = False, style: LayoutStyle | None = None):
    """
    Web viewer data (web/src/view/layout.js) of a layout, keeping its
    hierarchy: every distinct layout (the given one and all instantiated
    ones) is one cell, sent once, with per-layer int32 arrays; instances
    refer to cells by index. See docs/dev/webui.rst for the format.

    Args:
        layout: The layout.
        customize: Whether to apply the user's customization of the
            LayoutStyle (see LayoutStyle.customized); only for the live
            viewer, as it makes the result depend on a file outside the
            design.
        style: LayoutStyle to use instead of the default one of the
            layout's LayerStack (see default_style). It is then also the
            style the viewer resets to.
    """
    if style is None:
        style = default_style(layout.ref_layers)
    elif style.ref_layers.subgraph != layout.ref_layers.subgraph:
        raise ValueError("The LayoutStyle refers to a different LayerStack than the layout.")
    default = style
    customization = None
    if customize and default is not None:
        customization = read_customization(default.key)
        if customization is not None:
            style = apply_customization(default, customization)
    b = WebdataBuilder(layout, style, default)
    extent = b.extents[0]
    return 'layout', {
        'style': webstyle(style, default, customization),
        'layers': [b.layers[nid] for nid in sorted(b.layers)],
        'cells': b.cells,
        'extent': None if extent is None else tuple(extent),
        'unit': float(layout.ref_layers.unit),
    }
