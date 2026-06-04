"""Text and lettering: turn a string into real 3D geometry from true font
outlines (not a bitmap trace), so labels, nameplates, and embossed/recessed text
come out crisp and printable.

Outlines are read with fontTools, flattened from their quadratic/cubic curves to
polylines, nested (so the hole in an 'O' or 'A' becomes an actual hole), and
extruded. Then emboss()/deboss() fuse the lettering onto a part with CSG.

`size` is the em size in mm (a capital letter is roughly 0.7 * size tall). Needs
fontTools (`pip install fonttools`); raises a clear error if it's missing.
"""

from __future__ import annotations

import os

from .mesh import Mesh
from . import extrude as E
from . import csg

# Sensible default fonts per platform; first existing wins. Override with font=.
_DEFAULT_FONTS = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def _resolve_font(font):
    if font:
        if not os.path.exists(font):
            raise FileNotFoundError(f"font not found: {font}")
        return font
    for f in _DEFAULT_FONTS:
        if os.path.exists(f):
            return f
    raise FileNotFoundError(
        "no default font found; pass font='/path/to/Something.ttf'"
    )


def _load(font_path):
    try:
        from fontTools.ttLib import TTFont
    except ImportError as e:
        raise ImportError(
            "text features need fontTools. Install with: pip3 install --user fonttools"
        ) from e
    # .ttc collections need a font index; take the first face.
    kwargs = {"fontNumber": 0} if font_path.lower().endswith(".ttc") else {}
    return TTFont(font_path, lazy=True, **kwargs)


def _glyph_contours(glyphset, glyph_name, steps):
    """Flatten one glyph to a list of closed polylines (font units)."""
    from fontTools.pens.basePen import BasePen

    class _Flatten(BasePen):
        def __init__(self, gs):
            super().__init__(gs)
            self.contours = []
            self.cur = None

        def _moveTo(self, p):
            self.cur = [p]

        def _lineTo(self, p):
            self.cur.append(p)

        def _curveToOne(self, p1, p2, p3):
            p0 = self.cur[-1]
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1 - t
                x = (mt**3 * p0[0] + 3 * mt**2 * t * p1[0]
                     + 3 * mt * t**2 * p2[0] + t**3 * p3[0])
                y = (mt**3 * p0[1] + 3 * mt**2 * t * p1[1]
                     + 3 * mt * t**2 * p2[1] + t**3 * p3[1])
                self.cur.append((x, y))

        def _qCurveToOne(self, p1, p2):
            p0 = self.cur[-1]
            for i in range(1, steps + 1):
                t = i / steps
                mt = 1 - t
                x = mt**2 * p0[0] + 2 * mt * t * p1[0] + t**2 * p2[0]
                y = mt**2 * p0[1] + 2 * mt * t * p1[1] + t**2 * p2[1]
                self.cur.append((x, y))

        def _closePath(self):
            poly = _dedupe(self.cur) if self.cur else []
            if len(poly) >= 3:
                self.contours.append(poly)
            self.cur = None

        def _endPath(self):
            self._closePath()

    pen = _Flatten(glyphset)
    glyphset[glyph_name].draw(pen)
    return pen.contours


def _dedupe(poly, tol=1e-6):
    """Drop consecutive duplicate points and a closing point equal to the start.
    Font outlines routinely repeat the move point on close, which would otherwise
    inject a zero-length edge and tear the extruded wall."""
    out = []
    for p in poly:
        if not out or abs(p[0] - out[-1][0]) > tol or abs(p[1] - out[-1][1]) > tol:
            out.append((float(p[0]), float(p[1])))
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) < tol and abs(out[0][1] - out[-1][1]) < tol:
        out.pop()
    return out


def _signed_area(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _point_in(poly, pt):
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _nest(contours):
    """Group contours into (outer, [holes]) by even-odd nesting depth. A contour
    nested inside an odd number of others is a hole of the nearest enclosing
    outer. Robust to TrueType vs PostScript winding conventions."""
    reps = [c[0] for c in contours]
    depth = []
    for i, c in enumerate(contours):
        d = 0
        for j, other in enumerate(contours):
            if i == j:
                continue
            if _point_in(other, reps[i]):
                d += 1
        depth.append(d)
    groups = []
    for i, c in enumerate(contours):
        if depth[i] % 2 == 0:  # outer
            holes = []
            for j, other in enumerate(contours):
                if j != i and depth[j] == depth[i] + 1 and _point_in(c, reps[j]):
                    holes.append(other)
            # normalize winding: outer CCW, holes CW (extrude expects this)
            outer = c if _signed_area(c) > 0 else c[::-1]
            holes = [h if _signed_area(h) < 0 else h[::-1] for h in holes]
            groups.append((outer, holes))
    return groups


def text_2d(string, size=10.0, font=None, spacing=0.0, align="left", curve_steps=8):
    """Return positioned outline groups for `string`: a list of (outer, holes)
    polygons in mm, laid out left to right. `align` is left|center|right (about
    x=0). `spacing` adds mm between glyphs. Caps are ~0.7*size tall."""
    path = _resolve_font(font)
    tt = _load(path)
    upm = tt["head"].unitsPerEm
    scale = size / upm
    cmap = tt.getBestCmap()
    gs = tt.getGlyphSet()
    hmtx = tt["hmtx"]

    groups = []
    cursor = 0.0
    for ch in string:
        gname = cmap.get(ord(ch))
        if gname is None:
            cursor += size * 0.5 + spacing  # unknown glyph -> space-ish gap
            continue
        adv = hmtx[gname][0] * scale
        if ch != " ":
            for outer, holes in _nest(_glyph_contours(gs, gname, curve_steps)):
                o = [(x * scale + cursor, y * scale) for x, y in outer]
                hs = [[(x * scale + cursor, y * scale) for x, y in h] for h in holes]
                groups.append((o, hs))
        cursor += adv + spacing

    total_w = cursor - spacing if string else 0.0
    dx = {"left": 0.0, "center": -total_w / 2.0, "right": -total_w}.get(align, 0.0)
    if dx:
        groups = [([(x + dx, y) for x, y in o],
                   [[(x + dx, y) for x, y in h] for h in hs]) for o, hs in groups]
    return groups, total_w


def text_mesh(string, height=2.0, size=10.0, font=None, spacing=0.0,
              align="left", curve_steps=8):
    """Extrude `string` into a solid mesh `height` mm thick, sitting on z=0. Each
    letter is welded into one body. Good as a standalone sign or as the cutter/
    raiser for emboss()/deboss()."""
    groups, _ = text_2d(string, size, font, spacing, align, curve_steps)
    if not groups:
        raise ValueError("no printable glyphs in string")
    parts = [E.linear_extrude(o, height, holes=hs) for o, hs in groups]
    m = parts[0]
    for p in parts[1:]:
        m = m.merged(p)
    m.name = "text"
    return m


def _place_on_top(text, target, depth, align_xy=True):
    """Position a z=0-based text mesh so it straddles the top (+Z) face of target
    by `depth` mm (overlap into the part for a clean boolean)."""
    lo, hi = target.bounds()
    t = text
    if align_xy:
        tc = t.center()
        tlo, thi = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
        t = t.translated(tlo - tc[0], thi - tc[1], 0)
    # text base currently at z=0; move so it spans [hi_z - depth, hi_z - depth + h]
    return t.translated(0, 0, hi[2] - depth)


def emboss(target, string, size=10.0, raise_h=1.0, font=None, spacing=0.0,
           align="center", into=0.4, curve_steps=8):
    """Raise `string` off the top face of `target` by `raise_h` mm (union). `into`
    is how far the lettering reaches down into the part for a watertight join."""
    txt = text_mesh(string, raise_h + into, size, font, spacing, align, curve_steps)
    txt = _place_on_top(txt, target, into)
    return csg.union(target, txt)


def deboss(target, string, size=10.0, depth=1.0, font=None, spacing=0.0,
           align="center", curve_steps=8):
    """Recess `string` into the top face of `target` by `depth` mm (difference)."""
    txt = text_mesh(string, depth + 1.0, size, font, spacing, align, curve_steps)
    txt = _place_on_top(txt, target, depth)
    return csg.difference(target, txt)
