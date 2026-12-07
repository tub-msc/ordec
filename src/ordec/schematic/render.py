# SPDX-FileCopyrightText: 2025 ORDeC contributors
# SPDX-License-Identifier: Apache-2.0

import xml.etree.ElementTree as ET
import math
import collections
from contextlib import contextmanager
from ..core import *
from enum import Enum
import re
from string import Template

class ArrowType(Enum):
    Pin = 1
    Port = 2

def clean_css(css: str) -> str:
    """remove newlines / unneeded spaces from CSS literal string"""
    return re.sub(r"\s+", " ", css).strip()

def annotation_lines(s: Symbol, inst: SchemInstance|None, stack: SymbolAnnotationStack|None = None) -> list[tuple[str, str]]:
    """
    The shown lines of the annotation block of symbol s (or of a fixed
    stack), as (text, svg_class), with the schematic's SchemAnnotationOverrides
    applied when drawn as instance inst. Instance name lines are omitted for
    a symbol on its own.
    """
    overrides = {}
    if inst is not None:
        for o in inst.root.all(SchemAnnotationOverride.ref_idx.query(inst)):
            overrides[o.there.nid] = o.shown
    if stack is None:
        # Index queries cannot select None.
        annotations = [a for a in s.all(SymbolAnnotation) if a.ref is None]
    else:
        annotations = s.all(SymbolAnnotation.ref_idx.query(stack))
    lines = []
    for a in annotations:
        if not overrides.get(a.nid, a.shown):
            continue
        if a.key == AnnotationKind.InstanceName:
            if inst is None:
                continue
            lines.append((inst.full_path_label(), 'instanceName'))
        elif a.key == AnnotationKind.CellName:
            lines.append((a.value or '', 'cellName'))
        else:
            lines.append((f'{a.key}={a.value}', 'params'))
    return lines

def transform_align(halign: HAlign, valign: VAlign, trans: TD4R) -> tuple[HAlign, VAlign]:
    """
    Alignment under trans of horizontal text anchored at a point in symbol
    coordinates. The text stays horizontal, but the quadrant it occupies
    relative to the point follows trans (a 90 degree rotation turns Middle
    into Center and vice versa).
    """
    q = trans.d4 * Vec2R({HAlign.Left: 1, HAlign.Right: -1, HAlign.Center: 0}[halign],
        {VAlign.Top: -1, VAlign.Bottom: 1, VAlign.Middle: 0}[valign])
    halign = HAlign.Left if q.x > 0 else HAlign.Right if q.x < 0 else HAlign.Center
    valign = VAlign.Top if q.y < 0 else VAlign.Bottom if q.y > 0 else VAlign.Middle
    return halign, valign

def stack_label_frame(stack: SymbolAnnotationStack, trans: TD4R) -> tuple[TD4R, HAlign, VAlign]:
    """
    Frame and alignment of a fixed annotation stack drawn under trans, for
    draw_label and label_rect, see transform_align.
    """
    halign, valign = transform_align(stack.halign, stack.valign, trans)
    return (trans * stack.pos).transl() * East, halign, valign

def annotation_row_chars(row: list) -> int:
    """Length of a text row; its entries are separated by one space."""
    return sum(len(text) for text, svg_class in row) + len(row) - 1

def annotation_rows(lines: list, wrap: int) -> list[list]:
    """
    Arranges the lines of an annotation block (see annotation_lines) into
    text rows: consecutive entries share a row as long as it stays within
    wrap characters. wrap=0 is the default arrangement with one entry per
    row; larger values make the block flatter.
    """
    rows = []
    for line in lines:
        if rows and annotation_row_chars(rows[-1] + [line]) <= wrap:
            rows[-1].append(line)
        else:
            rows.append([line])
    return rows

def annotation_anchor(s: Symbol, trans: TD4R, inst: SchemInstance|None) -> tuple[TD4R, HAlign, int]:
    """
    Anchor of the annotation block (frame and halign for
    Renderer.draw_label) and its arrangement (wrap, see annotation_rows):
    the instance's annotation_pos, annotation_halign and annotation_wrap if
    set. Else (a symbol on its own, or an instance of a schematic that never
    ran place_annotations), the block hangs from the top right corner of the
    symbol outline, pin_text_space right of it. Rendering never searches for
    a free spot. The text starts right at the anchor (space=0 in
    draw_label): the placement keeps the block apart from other shapes.
    """
    if inst is not None and inst.annotation_pos is not None:
        return inst.annotation_pos.transl() * East, inst.annotation_halign, inst.annotation_wrap
    corner = (trans * s.outline).northeast
    return (corner + Vec2R(Renderer.pin_text_space, 0)).transl() * East, HAlign.Left, 0

def annotation_extent(s: Symbol, trans: TD4R, inst: SchemInstance|None) -> Rect4R | None:
    """
    Estimated bounding box of the annotation block of s (drawn as instance
    inst, or on its own), or None if no line of it is shown.
    """
    lines = annotation_lines(s, inst)
    if not lines:
        return None
    anchor, halign, wrap = annotation_anchor(s, trans, inst)
    rows = annotation_rows(lines, wrap)
    return Renderer.label_rect(anchor, max(annotation_row_chars(row) for row in rows), len(rows), halign=halign, space=0)

def symbol_areas(s: Symbol) -> list[str]:
    """
    Returns the areas enclosed by the drawing of symbol s as SVG paths: closed
    polygonal chains, full circles and outlines of open chains and arcs that
    meet end to end (e.g. the body of an AND gate). The web UI fills them to
    highlight instances (see mark in web/src/view/svg.js).
    """
    areas = []
    # The end points of the open pieces, merged where they meet, i.e. are
    # closer than 0.01: arc end points are floats computed from angles, so
    # they meet only up to rounding, and gaps this small do not show.
    points = []
    def point(xy):
        for i, p in enumerate(points):
            if math.dist(p, xy) < 0.01:
                return i
        points.append(xy)
        return len(points) - 1
    # Open pieces as (start point, end point, path commands from start to
    # end, path commands from end to start).
    pieces = []
    for poly in s.all(SymbolPoly):
        vertices = poly.vertices()
        if vertices[0] == vertices[-1]:
            areas.append(poly.svg_path())
            continue
        v = [p.tofloat() for p in vertices]
        pieces.append((point(v[0]), point(v[-1]),
            ' '.join(f'L{x} {y}' for x, y in v[1:]),
            ' '.join(f'L{x} {y}' for x, y in v[-2::-1])))
    for arc in s.all(SymbolArc):
        if arc.angle_start == 0 and arc.angle_end == 1:
            areas.append(arc.svg_path())
            continue
        cx, cy = arc.pos.tofloat()
        r = float(arc.radius)
        (ax, ay), (bx, by) = [(cx + r*math.cos(2*math.pi*a), cy + r*math.sin(2*math.pi*a))
            for a in (arc.angle_start, arc.angle_end)]
        large = int(arc.angle_end - arc.angle_start > R(1, 2))
        pieces.append((point((ax, ay)), point((bx, by)),
            f'A{r} {r} 0 {large} 1 {bx} {by}',
            f'A{r} {r} 0 {large} 0 {ax} {ay}'))
    # Peel off pieces with a loose end (e.g. the leads attached to an
    # outline), until only outlines remain.
    while True:
        degree = collections.Counter(p for start, end, *_ in pieces for p in (start, end))
        outlines = [piece for piece in pieces if degree[piece[0]] > 1 and degree[piece[1]] > 1]
        if len(outlines) == len(pieces):
            break
        pieces = outlines
    # Walk along each outline back to its start. Where outlines branch
    # (e.g. a box with a divider), a walk takes pieces that border another
    # area too, so that the walk around the other area ends elsewhere: such
    # areas are left out.
    while pieces:
        start, end, forward, _ = pieces.pop(0)
        x, y = points[start]
        d = [f'M{x} {y}', forward]
        while end != start:
            piece = next((piece for piece in pieces if end in piece[:2]), None)
            if piece is None:
                break
            pieces.remove(piece)
            if piece[0] == end:
                d.append(piece[2])
                end = piece[1]
            else:
                d.append(piece[3])
                end = piece[0]
        else:
            areas.append(' '.join(d) + ' Z')
    return areas

class Renderer:
    """
    Instantiate the Renderer class and then call one of its render_ methods,
    e.g. render_schematic(). draw_... and other methods are more internal.
    Afterwards, obtain the result via the svg() method.
    """

    pin_text_space = 0.125
    port_text_space = 0.15 + 0.5
    # Estimated character width in schematic units (11pt Inconsolata at 75%
    # stretch, scaled by 0.045), for layout that has to reserve text space.
    label_char_width = 0.3
    pixel_per_unit = 25
    conn_point_radius = 0.1625
    # font_size_internal_pt must match the font-size in the css class
    # attribute. It has no effect on the rendered text size: draw_label()
    # divides it back out via its scale transform. Its value is a more-or-less
    # arbitrary constant kept near the browser default (12pt), so that text
    # degrades gracefully in contexts where the CSS is not applied.
    font_size_internal_pt = 11
    # The actual rendered font size, measured in schematic coordinates where
    # the grid pitch is 1: 0.66 makes one line of text about 2/3 of a grid
    # square tall, regardless of font_size_internal_pt and pixel_per_unit.
    font_size_actual_grid_units = 0.66
    css = ""

    def __init__(self, include_nids: bool=True, enable_css: bool=True):
        """
        Args:
            include_nids: controls whether to include id="nid123" attributes.
                These ids make the SVG more useful for interactions, but make
                them less comparable in test scenarios.
        """
        self.include_nids = include_nids

        self.root = ET.Element('svg', xmlns="http://www.w3.org/2000/svg", )
        if enable_css:
            style = ET.SubElement(self.root, 'style', type='text/css')
            style.text = self.css
        # All rules of css are scoped to this group's class, so that they do
        # not apply to the surroundings of inline SVG in HTML documents (web
        # UI, Jupyter, Sphinx).
        self.group_stack = [ET.SubElement(self.root, 'g', {'class': 'schematic'})]

    @property
    def cur_group(self):
        return self.group_stack[-1]

    @contextmanager
    def subgroup(self, node=None, existing_group=None, data_nid=None):
        if existing_group:
            self.group_stack.append(existing_group)
        else:
            self.group_stack.append(ET.SubElement(self.cur_group, 'g'))
        if data_nid is not None and self.include_nids:
            self.cur_group.attrib['data-nid'] = str(data_nid)
        try:
            yield
        finally:
            self.group_stack.pop()

    @classmethod
    def label_rect(cls, trans: TD4R, n_chars: int, n_lines: int, halign=HAlign.Left, valign=VAlign.Top, space=None) -> Rect4R:
        """
        Estimated bounding box of a label drawn by draw_label with the same
        arguments, using label_char_width per character.
        """
        direction = trans.d4.unflip()
        if direction in (West, South):
            halign = halign.invert()
        frame = trans.transl.transl()
        if direction in (North, South):
            frame *= R90
        if space is None:
            space = cls.pin_text_space
        length = cls.label_char_width * n_chars
        if halign == HAlign.Left:
            x0, x1 = 0, space + length
        elif halign == HAlign.Right:
            x0, x1 = -(space + length), 0
        else:
            x0, x1 = -length/2, length/2
        depth = cls.font_size_actual_grid_units * n_lines
        if valign == VAlign.Top:
            y0, y1 = -(space + depth), 0
        elif valign == VAlign.Bottom:
            y0, y1 = 0, space + depth
        else:
            y0, y1 = -depth/2, depth/2
        return frame * Rect4R(x0, y0, x1, y1)

    def draw_label(self, text: str|list[list[tuple[str, str]]], trans: TD4R, halign=HAlign.Left, valign=VAlign.Top, space=None, svg_class: str=""):
        """
        Draws text (possibly multi-line, separated by newlines) extending from
        the translation of trans in the direction of its D4 component. Text
        is never rotated by 180 degrees: for West and South, halign is
        inverted instead.

        text is either a string drawn with svg_class, or a list of rows, each
        a list of (text, svg_class) spans that are drawn in one line,
        separated by spaces.

        Returns the <text> element.
        """

        direction = trans.d4.unflip()
        pos = trans.transl

        if direction in (West, South):
            halign = halign.invert()

        # g_matrix has same basic translation as trans, but limits rotations of text
        # to 0 or 90 degrees (so that you never have to rotate your head by 180 degrees)
        g_matrix = pos.transl()
        if direction in (South, North):
             g_matrix *= R90

        # Furthermore, g_matrix adds some space (padding):
        if space is None:
            space = self.pin_text_space
        g_matrix *= Vec2R(
            x = {HAlign.Left: +1, HAlign.Right: -1, HAlign.Center: 0}[halign]*space,
            y = {VAlign.Bottom: +1, VAlign.Top: -1, VAlign.Middle: 0}[valign]*space,
            ).transl()

        # The CSS font-size resolves in the <text> element's local coordinate
        # system, where one em is font_size_internal_pt*96/72 user units
        # (1in = 96px = 72pt, see
        # https://www.w3.org/TR/css-values-4/#absolute-lengths).
        # The scale below divides that out again, so that
        # one em spans font_size_actual_grid_units schematic units.
        # Rounding avoids float noise (0.045000000000000005) in the SVG.
        # The negative y_scale un-flips the y-axis flip of setup_canvas.
        scale = round(self.font_size_actual_grid_units / (self.font_size_internal_pt * 96/72), 6)
        tag = ET.SubElement(self.cur_group, 'text', transform=g_matrix.svg_transform(x_scale=scale, y_scale=-scale))

        if isinstance(text, str):
            rows = [[(line, svg_class)] for line in text.split('\n')]
        else:
            rows = text
        if len(rows) == 1 and len(rows[0]) == 1:
            # Make the XML tree more compact by skipping <tspan> for single-line text:
            tag.text, svg_class = rows[0][0]
        else:
            svg_class = ""
            # Rows stack away from the anchor: downwards for Top, upwards
            # for Bottom, centered for Middle.
            first = {VAlign.Top: 0, VAlign.Bottom: 1-len(rows),
                VAlign.Middle: -(len(rows)-1)/2}[valign]
            for idx, row in enumerate(rows):
                tspan = ET.SubElement(tag, 'tspan', x="0", y=f"{first+idx}em")
                if len(row) == 1:
                    spans = [tspan]
                else:
                    spans = [ET.SubElement(tspan, 'tspan') for span in row]
                for span, (span_text, span_class) in zip(spans, row):
                    span.text = span_text
                    if span_class:
                        span.attrib['class'] = span_class
                for span in spans[:-1]:
                    span.tail = ' '

        tag.attrib['dominant-baseline'] = {
            VAlign.Top: 'hanging',
            VAlign.Bottom: 'ideographic',
            VAlign.Middle: 'middle',
            }[valign]
        tag.attrib['text-anchor'] = {HAlign.Left: 'start', HAlign.Right: 'end', HAlign.Center: 'middle'}[halign]
        if svg_class:
            tag.attrib['class'] = svg_class
        return tag

    def setup_canvas(self, rect: Rect4R, padding: float = 1.0, scale_viewbox: float|int = 1):
        """
        Configures the SVG coordinate system to how we like it, setting
        attributes of the root <svg> tag and the transform attribute of the
        topmost <g>.

        Args:
            rect: Canvas extent.
            padding: Extend canvas by padding units beyond rect in all directions.
            scale_viewbox: Both the <svg> viewbox size and the topmost <g>
                tranform matrix are scaled by this factor. As a result, the
                value of scale_viewbox should have no effect on the resulting
                graphical data. However, some renderers cannot deal with certain
                viewbox scales. For example, Firefox version 128 shows blurry
                graphics when the viewbox is very small (like 5e-6). As a
                workaround for this issue, set scale_viewbox to a large number
                such as 1e6 for layouts.
        """

        assert len(self.group_stack) == 1 # ensures that there is no subgroup() currently active.

        lx, ly, ux, uy = rect.tofloat()

        lx_p = lx - padding
        ly_p = ly - padding
        ux_p = ux + padding
        uy_p = uy + padding
        w_p = ux_p - lx_p
        h_p = uy_p - ly_p

        self.root.attrib['width'] = f'{w_p*self.pixel_per_unit}px'
        self.root.attrib['height'] = f'{h_p*self.pixel_per_unit}px'
        self.viewbox = [scale_viewbox*lx_p, scale_viewbox*ly_p, scale_viewbox*w_p, scale_viewbox*h_p]
        self.root.attrib['viewBox'] = ' '.join([str(x) for x in self.viewbox])
        # This matrix maps (x, y) to (x, (uy+ly)-y), both scaled by
        # scale_viewbox: it flips the y axis (schematic y points up, SVG y
        # points down) by mirroring about the canvas midline y=(uy+ly)/2,
        # which maps the canvas y range [ly, uy] onto itself. This also
        # holds for the padded range, because the padding is symmetric.
        self.cur_group.attrib['transform']=f"matrix({scale_viewbox} 0 0 {-scale_viewbox} 0 {(uy+ly)*scale_viewbox})"

    def indent_xml_recursive(self, elem, depth):
        if elem.tag in ('text',):
            # Spaces within <text></text> are sometimes rendered. To avoid this,
            # no not add spaces / new lines within <text></text.
            return
        if elem.text:
            # Also skip elements with leading text to avoid messing up something
            # here. This is likely never the case, unless indent_xml() is called
            # twice.
            return
        if len(elem):
            # For elements that have children, indent children:

            indent = '  '
            indent_here  = '\n' + depth*indent
            indent_below = '\n' + (depth + 1)*indent

            # Increase indentation after <opening> tag:
            elem.text =  indent_below
            for i, subelem in enumerate(elem):
                if not subelem.tail:
                    if i < len(elem)-1:
                        subelem.tail = indent_below
                    else:
                        # Reduce indentation for </closing> tag after last element:
                        subelem.tail = indent_here
                self.indent_xml_recursive(subelem, depth + 1)

    def indent_xml(self):
        """Add newlines and indent SVG without messing up <text>."""
        self.indent_xml_recursive(self.root, 0)

    def inner_svg(self) -> bytes:
        """
        Like svg(), but without the top <svg> tag and without the <style>
        element: the web UI loads the CSS once via api/schematic.css.
        """
        return b''.join(ET.tostring(e) for e in self.root if e.tag != 'style')

    def svg(self) -> bytes:
        """
        Returns SVG XML data as bytes. (Does not depend on cairo or other
        fancy SVG libraries.)
        """
        return ET.tostring(self.root)

    def webdata(self):
        return 'svg', {
            'inner': self.inner_svg().decode('ascii'),
            'viewbox': self.viewbox,
            'width': self.root.attrib.get('width'),
            'height': self.root.attrib.get('height'),
        }

class SchematicRenderer(Renderer):
    #: Color of the wiring: wires, junctions, port arrows, tap points and net
    #: names. It is inserted into css below instead of being defined as a CSS
    #: custom property (var()): the SVGs are also opened outside of
    #: browsers, and e.g. Inkscape and librsvg do not support custom
    #: properties, so that the wiring would lose its color there.
    wire_color = '#1a80e6'

    css = clean_css(Template("""
        .schematic {
            stroke-linecap: butt;
            stroke-linejoin: bevel;
        }
        .schematic text {
            font-size: 11pt;
            font-family: "Inconsolata", monospace;
            font-stretch: 75%;
        }
        .schematic .instanceName, .schematic .cellName {
            font-weight: bold;
        }
        .schematic .instanceName {
            fill: #f00;
        }
        .schematic .pinLabel, .schematic .pinArrow, .schematic .params, .schematic .cellName {
            fill: #000;
        }
        .schematic .symbolOutline {
            stroke: none;
        }
        .schematic .symbolPoly {
            stroke: #000;
        }
        .schematic .symbolOutline, .schematic .symbolPoly, .schematic .schemWire, .schematic .tapPoint {
            fill: none;
            stroke-width: 0.1;
        }
        .schematic g[data-srcline] .symbolOutline {
            pointer-events: all;
        }
        .schematic .grid {
            fill: #ccc;
        }
        .schematic .detailOnly {
            display: none;
        }
        .schematic .schemWire, .schematic .tapPoint {
            stroke: $wire_color;
        }
        .schematic .schemWire {
            stroke-linecap: square;
        }
        .schematic .connPoint, .schematic .portArrow {
            fill: $wire_color;
        }
        .schematic .portLabel, .schematic .tapPointLabel {
            fill: $wire_color;
            paint-order: stroke;
            stroke: #fff;
            stroke-opacity: 0.6;
            stroke-width: 4px;
            stroke-linejoin: round;
        }
        .schematic .errorMarker {
            fill: rgba(255, 0, 0, 0.25);
            stroke: none;
        }
    """).substitute(wire_color=wire_color))

    def __init__(self, include_nids: bool=True, enable_css: bool=True, enable_grid: bool=True):
        self.enable_grid = enable_grid
        # Set by render_schematic: the web UI offers the crossing styles (see
        # web/src/view/svg.js) only for schematics, not for symbols.
        self.is_schematic = False
        # Names of the nets and instances by nid: what the selection of the
        # web UI offers (see web/src/view/svg.js).
        self.selectable = {}
        # symbol_areas by symbol (see draw_symbol).
        self.symbol_areas = {}
        return super().__init__(include_nids=include_nids, enable_css=enable_css)

    def webdata(self):
        view_type, data = super().webdata()
        data['is_schematic'] = self.is_schematic
        data['selectable'] = self.selectable
        return view_type, data

    def draw_grid(self, rect: Rect4R, dot_size: float = 0.1):
        lx, ly, ux, uy = rect.tofloat()
        with self.subgroup():
            self.cur_group.attrib['class']='grid detailOnly'

            for x in range(math.floor(lx), math.ceil(ux)+1):
                for y in range(math.floor(ly), math.ceil(uy)+1):
                    ET.SubElement(self.cur_group, 'rect',
                        x=str(x - dot_size/2), y=str(y - dot_size/2),
                        height=str(dot_size), width=str(dot_size)
                        )

    def render_symbol(self, s: Symbol):
        # The annotation block usually lies outside the outline.
        canvas = s.outline
        extent = annotation_extent(s, TD4R(), None)
        if extent is not None:
            canvas = canvas.extend(extent.southwest).extend(extent.northeast)
        self.setup_canvas(canvas)
        if self.enable_grid:
            self.draw_grid(s.outline)
        self.draw_symbol(s, TD4R())

    def render_schematic(self, s: Schematic):
        self.is_schematic = True
        self.selectable = {node.nid: node.full_path_label()
            for node in [*s.all(Net), *s.all(SchemInstance)]}
        # Annotation blocks may lie outside the outline (e.g. of instances
        # that were never placed, see annotation_anchor).
        canvas = s.outline
        for inst in s.all(SchemInstance):
            extent = annotation_extent(inst.symbol, inst.loc_transform(), inst)
            if extent is not None:
                canvas = canvas.extend(extent.southwest).extend(extent.northeast)
        self.setup_canvas(canvas)
        if self.enable_grid:
            self.draw_grid(s.outline)

        for poly in s.all(SchemWire):
            p = ET.SubElement(self.cur_group, 'path', d=poly.svg_path())
            p.attrib['class'] = 'schemWire'
            if self.include_nids:
                p.attrib['data-nid'] = str(poly.ref.nid)

        for p in s.all(SchemConnPoint):
            # The web UI matches cx/cy against the wire vertices of svg_path
            # (findCrossings in web/src/view/svg.js): both must be the same
            # float values.
            cx, cy = p.pos.tofloat()
            circle = ET.SubElement(self.cur_group, 'circle', cx=str(cx), cy=str(cy), r=str(self.conn_point_radius))
            circle.attrib['class'] = 'connPoint'
            if self.include_nids:
                circle.attrib['data-nid'] = str(p.ref.nid)

        for p in s.all(SchemTapPoint):
            self.draw_schem_tappoint(p)

        for inst in s.all(SchemInstance):
            with self.subgroup(node=inst, data_nid=inst.nid):
                # The web UI gives all instances a context menu (see svg.js).
                if self.include_nids:
                    self.cur_group.attrib['class'] = 'schemInstance'
                # Source location for click-to-source
                if self.include_nids and inst.src_loc is not None:
                    self.cur_group.attrib['data-srcfile'] = str(inst.src_loc.filename)
                    self.cur_group.attrib['data-srcline'] = str(inst.src_loc.line)
                    self.cur_group.attrib['data-srccol'] = str(inst.src_loc.column)
                self.draw_symbol(inst.symbol, inst.loc_transform(), inst)

        for port in s.all(SchemPort):
            with self.subgroup(node=port, data_nid=port.ref.nid):
                self.draw_schem_port(port)

        for err in s.all(SchemErrorMarker):
            self.draw_error_marker(err)

    def draw_error_marker(self, err: SchemErrorMarker):
        cx, cy = err.pos.tofloat()
        circle = ET.SubElement(self.cur_group, 'circle',
            cx=str(cx), cy=str(cy), r='0.5')
        circle.attrib['class'] = 'errorMarker'
        circle.attrib['data-error'] = err.error_type.value

    def draw_symbol(self, s: Symbol, trans: TD4R, inst: SchemInstance|None=None):
        # The outline rect is not drawn (stroke: none), but stays in the SVG
        # as the hit area for click-to-source (see pointer-events rule in css
        # and svg.js) and to identify instance groups in the web UI.
        rect = trans * s.outline
        lx, ly, ux, uy = rect.tofloat()
        outline = ET.SubElement(self.cur_group, 'rect',
            x=str(lx), y=str(ly), width=str(ux-lx), height=str(uy-ly))
        outline.attrib['class'] = 'symbolOutline'

        for stack in s.all(SymbolAnnotationStack):
            lines = annotation_lines(s, inst, stack)
            if lines:
                frame, halign, valign = stack_label_frame(stack, trans)
                self.draw_label([[line] for line in lines], frame, halign=halign, valign=valign)

        lines = annotation_lines(s, inst)
        if lines:
            anchor, halign, wrap = annotation_anchor(s, trans, inst)
            self.draw_label(annotation_rows(lines, wrap), anchor, halign=halign, space=0)

        for poly in s.all(SymbolPoly):
            p = ET.SubElement(self.cur_group, 'path', d=poly.svg_path(),
                transform=trans.svg_transform())
            p.attrib['class'] = 'symbolPoly'

        for arc in s.all(SymbolArc):
            p = ET.SubElement(self.cur_group, 'path', d=arc.svg_path(),
                transform=trans.svg_transform())
            p.attrib['class'] = 'symbolPoly'

        # The areas enclosed by the drawing are not drawn (fill attribute,
        # in case the css is missing), but filled by the selection highlight
        # of the web UI (see mark in svg.js). All instances of a symbol have
        # the same areas.
        if inst is not None and self.include_nids:
            if s not in self.symbol_areas:
                self.symbol_areas[s] = symbol_areas(s)
            for area in self.symbol_areas[s]:
                p = ET.SubElement(self.cur_group, 'path', d=area,
                    transform=trans.svg_transform(), fill='none')
                p.attrib['class'] = 'symbolArea'

        for pin in s.all(Pin):
            self.draw_pin(pin, trans)

    def draw_pin(self, pin: Pin, trans: TD4R):
        # Flip by 180 degrees, as the text face the opposite of the pin direction:
        trans_local = trans * pin.pos.transl() * R180 * pin.orient

        if pin.show_arrow:
            self.draw_arrow(ArrowType.Pin, pin.pintype, trans_local)

        label_trans, halign, valign, space = self.pin_label_frame(pin, trans_local)
        # Hidden labels stay in the SVG for the detail view (see css).
        svg_class = 'pinLabel' if pin.show_label else 'pinLabel detailOnly'
        self.draw_label(pin.full_path_label(), label_trans, halign=halign, valign=valign, space=space, svg_class=svg_class)

    @classmethod
    def pin_label_frame(cls, pin: Pin, trans_local: TD4R) -> tuple[TD4R, HAlign, VAlign, float]:
        """
        Frame, alignment and space of the label of pin for draw_label and
        label_rect, given the pin frame trans_local of draw_pin.
        """
        direction = trans_local.d4.unflip()
        space = cls.pin_text_space
        if pin.center_label and pin.show_arrow:
            # A centered label runs into the arrow, which reaches 0.2
            # into the symbol (see draw_arrow), so it starts past its tip.
            space += 0.1
        if direction in (East, West) or pin.rotate_label:
            # Text along the stub: above (left of) it or centered on it.
            valign = VAlign.Middle if pin.center_label else VAlign.Bottom
            return trans_local, HAlign.Left, valign, space
        else:
            # Horizontal text, starting at the pin end and extending towards
            # the symbol (down for South, up for North): left of the stub or
            # centered on it.
            halign = HAlign.Center if pin.center_label else HAlign.Left
            valign = VAlign.Top if direction == South else VAlign.Bottom
            return trans_local.transl.transl() * West, halign, valign, space

    def draw_arrow(self, arrowtype: ArrowType, pt: PinType, trans: TD4R):
        if arrowtype == ArrowType.Pin:
            svg_class = 'pinArrow'
            center = True
            halfheight = 0.2
            width = 0.4
        else:
            svg_class='portArrow'
            center=False
            halfheight=0.25
            width=0.5
        arrow_left = pt in (PinType.Inout, PinType.Out)
        arrow_right = pt in (PinType.Inout, PinType.In)

        left_tip = halfheight if arrow_left else 0
        right_tip = halfheight if arrow_right else 0

        if center:
            m = trans * Vec2R(x=0,y=width/2).transl()
        else:
            m = trans

        d = ' '.join([
            "M0 0",
            f"L{halfheight} {-right_tip}",
            f"L{halfheight} {-width+left_tip}",
            f"L0 {-width}",
            f"L{-halfheight} {-width+left_tip}",
            f"L{-halfheight} {-right_tip}",
            "Z",
            ])

        p=ET.SubElement(self.cur_group, 'path', d=d, transform=m.svg_transform())
        p.attrib['class']=svg_class

    @staticmethod
    def port_overlap(pt: PinType) -> R:
        """
        How far the port arrow reaches over the end of its wire. Arrows with
        a tip at the wire (In, Inout) overlap it up to their full width
        (halfheight in draw_arrow), so that they look attached like the flat
        side of Out arrows.
        """
        return R('0.25') if pt in (PinType.In, PinType.Inout) else R(0)

    def draw_schem_port(self, p: SchemPort):
        trans = p.pos.transl() * p.orient
        overlap = self.port_overlap(p.ref.pin.pintype)
        self.draw_arrow(ArrowType.Port, p.ref.pin.pintype, trans * Vec2R(0, overlap).transl())

        label = p.ref.pin.full_path_label()
        self.draw_label(label, trans*R180,
            space=self.port_text_space - float(overlap), halign=HAlign.Left, valign=VAlign.Middle,
            svg_class='portLabel')

    def draw_schem_tappoint(self, p: SchemTapPoint):
        is_default_supply = p.root.default_supply == p.ref
        is_default_ground = p.root.default_ground == p.ref
        if is_default_supply:
            d = ' '.join([
                "M0 0",
                "L0 1.0",
                "M0.25 0.5",
                "L0 1.0",
                "L-0.25 0.5",
                ])
        elif is_default_ground:
            d = ' '.join([
                "M0 0",
                "L0 0.5",
                "M-0.375 0.5",
                "L0.375 0.5",
                "M-0.25 0.75",
                "L0.25 0.75",
                "M-0.125, 1.0",
                "L0.125 1.0",
                ])
        else:
            d = ' '.join([
                "M0 0",
                "L0 0.5",
                ])

        tran = p.loc_transform()

        path = ET.SubElement(self.cur_group, 'path', d=d, transform=tran.svg_transform())
        path.attrib['class'] = 'tapPoint'
        if self.include_nids:
            path.attrib['data-nid'] = str(p.ref.nid)

        if not (is_default_supply or is_default_ground):
            label = p.ref.full_path_label()
            text = self.draw_label(label, tran,
                space=self.port_text_space, valign=VAlign.Middle,
                svg_class="tapPointLabel")
            if self.include_nids:
                text.attrib['data-nid'] = str(p.ref.nid)

def render(obj, **kwargs) -> Renderer:
    if isinstance(obj, Symbol):
        r = SchematicRenderer(**kwargs)
        r.render_symbol(obj)
    elif isinstance(obj, Schematic):
        r = SchematicRenderer(**kwargs)
        r.render_schematic(obj)
    else:
        raise TypeError(f"Unsupported object {obj} for rendering.")
    r.indent_xml()
    return r
