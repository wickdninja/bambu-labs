"""Parametric solid primitives. Every function returns a welded, watertight,
outward-wound Mesh in millimeters, centered on the XY origin with its base on
z=0 unless noted. "Base on z=0" matches how a print sits on the plate, so you
can place a primitive on a bed with just an XY move.

Design choice: build each solid from polygon faces and let Mesh.from_polygons +
weld() stitch shared vertices. That keeps the construction readable (you can see
the cap rings and side quads) while still producing a single manifold body.
"""

from __future__ import annotations

import math

from .mesh import Mesh


def _ring(radius, n, z, phase=0.0):
    return [
        (radius * math.cos(phase + 2 * math.pi * i / n),
         radius * math.sin(phase + 2 * math.pi * i / n),
         z)
        for i in range(n)
    ]


def _cap(ring, z, up):
    """Triangulate a convex ring as a fan. up=True -> normal +z, else -z."""
    polys = []
    c = (0.0, 0.0, z)
    n = len(ring)
    for i in range(n):
        a = ring[i]
        b = ring[(i + 1) % n]
        polys.append([c, a, b] if up else [c, b, a])
    return polys


def box(x=20.0, y=20.0, z=20.0, center_z=False):
    """Axis-aligned box. Centered in XY; base on z=0 (or centered if center_z)."""
    hx, hy = x / 2.0, y / 2.0
    z0 = -z / 2.0 if center_z else 0.0
    z1 = z0 + z
    v = [
        (-hx, -hy, z0), (hx, -hy, z0), (hx, hy, z0), (-hx, hy, z0),
        (-hx, -hy, z1), (hx, -hy, z1), (hx, hy, z1), (-hx, hy, z1),
    ]
    f = [
        (0, 2, 1), (0, 3, 2),          # bottom (-z)
        (4, 5, 6), (4, 6, 7),          # top (+z)
        (0, 1, 5), (0, 5, 4),          # -y
        (1, 2, 6), (1, 6, 5),          # +x
        (2, 3, 7), (2, 7, 6),          # +y
        (3, 0, 4), (3, 4, 7),          # -x
    ]
    return Mesh(v, f, "box").weld()


def cube(size=20.0, center_z=False):
    return box(size, size, size, center_z=center_z)


def prism(radius=15.0, height=20.0, sides=6, center_z=False, phase=None):
    """Regular n-gon prism (sides>=3). phase rotates the polygon; default orients
    a flat edge toward -Y for even-sided prisms so they sit nicely."""
    if phase is None:
        phase = math.pi / sides  # flat-bottom orientation
    z0 = -height / 2.0 if center_z else 0.0
    z1 = z0 + height
    bottom = _ring(radius, sides, z0, phase)
    top = _ring(radius, sides, z1, phase)
    polys = []
    polys += _cap(bottom, z0, up=False)
    polys += _cap(top, z1, up=True)
    for i in range(sides):
        a, b = bottom[i], bottom[(i + 1) % sides]
        c, d = top[i], top[(i + 1) % sides]
        polys.append([a, b, d, c])  # outward quad
    return Mesh.from_polygons(polys, "prism").weld()


def cylinder(radius=10.0, height=20.0, segments=64, center_z=False):
    return prism(radius, height, sides=max(3, segments), center_z=center_z, phase=0.0)


def cone(radius=10.0, height=20.0, segments=64, center_z=False):
    """Cone with circular base on z=0 and apex up."""
    z0 = -height / 2.0 if center_z else 0.0
    base = _ring(radius, segments, z0)
    apex = (0.0, 0.0, z0 + height)
    polys = _cap(base, z0, up=False)
    for i in range(segments):
        a, b = base[i], base[(i + 1) % segments]
        polys.append([a, b, apex])
    return Mesh.from_polygons(polys, "cone").weld()


def frustum(radius_bottom=12.0, radius_top=6.0, height=20.0, segments=64, center_z=False):
    """Truncated cone (or cylinder when radii are equal)."""
    z0 = -height / 2.0 if center_z else 0.0
    z1 = z0 + height
    bottom = _ring(radius_bottom, segments, z0)
    top = _ring(radius_top, segments, z1)
    polys = _cap(bottom, z0, up=False) + _cap(top, z1, up=True)
    for i in range(segments):
        a, b = bottom[i], bottom[(i + 1) % segments]
        c, d = top[i], top[(i + 1) % segments]
        polys.append([a, b, d, c])
    return Mesh.from_polygons(polys, "frustum").weld()


def pyramid(base=40.0, height=40.0, sides=4, center_z=False, base_y=None):
    """Pyramid with a regular n-gon base and a single apex. `base` is the
    circumscribed diameter (point-to-point across the base). For sides=4 this is
    a classic square pyramid rotated 45 deg; pass base_y to make a rectangular
    base of base x base_y instead."""
    z0 = -height / 2.0 if center_z else 0.0
    apex = (0.0, 0.0, z0 + height)
    if sides == 4:
        # square (or rectangular) base, axis-aligned, `base` = edge length
        hx, hy = base / 2.0, (base_y if base_y is not None else base) / 2.0
        ring = [(-hx, -hy, z0), (hx, -hy, z0), (hx, hy, z0), (-hx, hy, z0)]
    else:
        # regular n-gon, `base` = circumscribed diameter (point-to-point)
        r = base / 2.0
        ring = _ring(r, sides, z0, math.pi / 2)
    polys = _cap(ring, z0, up=False)
    n = len(ring)
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        polys.append([a, b, apex])
    return Mesh.from_polygons(polys, "pyramid").weld()


def capsule(radius=6.0, length=20.0, radius_top=None, segments=48, cap_steps=12):
    """A cylinder (optionally tapered) with hemispherical end caps, along +Z. This
    is THE building block for organic/bone/limb work: a finger phalanx, a rounded
    standoff, a smooth strut. `length` is the straight body between the two cap
    equators; total tip-to-tip = radius + length + radius_top. Bottom pole sits at
    z=0. Tapered when radius_top != radius."""
    import math as _m
    r0 = radius
    r1 = radius if radius_top is None else radius_top
    caps = max(2, cap_steps)
    prof = []
    for i in range(caps + 1):              # bottom hemisphere, pole at z=0
        a = -_m.pi / 2 + (_m.pi / 2) * i / caps
        prof.append((r0 * _m.cos(a), r0 + r0 * _m.sin(a)))
    prof.append((r1, r0 + length))         # body
    for i in range(1, caps + 1):           # top hemisphere
        a = (_m.pi / 2) * i / caps
        prof.append((r1 * _m.cos(a), r0 + length + r1 * _m.sin(a)))
    from . import extrude as _E
    m = _E.revolve(prof, segments=segments)
    m.name = "capsule"
    return m


def ring_positions(count=6, radius=20.0, start_deg=0.0):
    """The (x, y) centers of `count` points evenly spaced on a circle. Use for
    bolt circles, finger roots, repeated features."""
    return [
        (radius * math.cos(math.radians(start_deg + 360.0 * i / count)),
         radius * math.sin(math.radians(start_deg + 360.0 * i / count)))
        for i in range(count)
    ]


def bolt_circle(count=4, circle_radius=20.0, hole_radius=1.7, depth=20.0,
                segments=24, start_deg=0.0, center_z=True):
    """A set of `count` cylindrical hole-cutters arranged on a bolt circle, merged
    into one mesh. Subtract it from a plate to drill an evenly spaced pattern:

        holes = bolt_circle(4, circle_radius=22, hole_radius=2.5, depth=12)
        plate = csg.difference(plate, holes)
    """
    cutters = [
        cylinder(hole_radius, depth, segments, center_z=center_z).translated(x, y, 0)
        for x, y in ring_positions(count, circle_radius, start_deg)
    ]
    m = cutters[0]
    for c in cutters[1:]:
        m = m.merged(c)
    m.name = "bolt_circle"
    return m


def tube(radius_outer=12.0, radius_inner=8.0, height=20.0, segments=64, center_z=False):
    """Hollow pipe / ring wall. Manifold with an inner and outer wall plus two
    annular caps."""
    if radius_inner >= radius_outer:
        raise ValueError("radius_inner must be < radius_outer")
    z0 = -height / 2.0 if center_z else 0.0
    z1 = z0 + height
    ob = _ring(radius_outer, segments, z0)
    ot = _ring(radius_outer, segments, z1)
    ib = _ring(radius_inner, segments, z0)
    it = _ring(radius_inner, segments, z1)
    polys = []
    for i in range(segments):
        j = (i + 1) % segments
        polys.append([ob[i], ob[j], ot[j], ot[i]])      # outer wall (out)
        polys.append([it[i], it[j], ib[j], ib[i]])      # inner wall (in)
        polys.append([ib[i], ib[j], ob[j], ob[i]])      # bottom annulus (-z)
        polys.append([ot[i], ot[j], it[j], it[i]])      # top annulus (+z)
    return Mesh.from_polygons(polys, "tube").weld()


def sphere(radius=10.0, segments=48, rings=None, center_z=True):
    """UV sphere. Centered at origin by default; pass center_z=False to rest the
    south pole on z=0 (handy for placing a dome/ball on the plate)."""
    seg = max(3, segments)
    rng = max(2, rings or max(3, segments // 2))
    verts = []
    # poles + latitude rings
    south = (0.0, 0.0, -radius)
    north = (0.0, 0.0, radius)
    lat_rings = []
    for r in range(1, rng):
        theta = math.pi * r / rng  # 0..pi
        z = radius * math.cos(theta)
        rad = radius * math.sin(theta)
        lat_rings.append(_ring(rad, seg, z))
    polys = []
    # south cap
    for i in range(seg):
        a, b = lat_rings[0][i], lat_rings[0][(i + 1) % seg]
        polys.append([south, b, a])
    # middle bands
    for k in range(len(lat_rings) - 1):
        lo = lat_rings[k]
        hi = lat_rings[k + 1]
        for i in range(seg):
            j = (i + 1) % seg
            polys.append([lo[i], lo[j], hi[j], hi[i]])
    # north cap
    top = lat_rings[-1]
    for i in range(seg):
        a, b = top[i], top[(i + 1) % seg]
        polys.append([a, b, north])
    m = Mesh.from_polygons(polys, "sphere").weld()
    if m.volume() < 0:  # pole-cap fans come out wound inward; flip to outward
        m.faces = [(a, c, b) for a, b, c in m.faces]
    if not center_z:
        m = m.dropped_to_z(0.0)
    return m


def torus(radius_major=20.0, radius_minor=6.0, seg_major=64, seg_minor=32, center_z=False):
    """Donut. Lies in the XY plane; base on z=0 unless center_z."""
    R, r = radius_major, radius_minor
    grid = []
    for i in range(seg_major):
        u = 2 * math.pi * i / seg_major
        ring = []
        for j in range(seg_minor):
            vv = 2 * math.pi * j / seg_minor
            x = (R + r * math.cos(vv)) * math.cos(u)
            y = (R + r * math.cos(vv)) * math.sin(u)
            z = r * math.sin(vv)
            ring.append((x, y, z))
        grid.append(ring)
    polys = []
    for i in range(seg_major):
        ni = (i + 1) % seg_major
        for j in range(seg_minor):
            nj = (j + 1) % seg_minor
            polys.append([grid[i][j], grid[ni][j], grid[ni][nj], grid[i][nj]])
    m = Mesh.from_polygons(polys, "torus").weld()
    if not center_z:
        m = m.dropped_to_z(0.0)
    return m


def rounded_rect(w=40.0, h=30.0, radius=5.0, segments=8):
    """2D profile (list of (x,y), CCW, centered) of a rectangle with rounded
    corners. Feed to extrude.linear_extrude, or use rounded_box for the solid."""
    r = min(radius, w / 2.0, h / 2.0)
    cx, cy = w / 2.0 - r, h / 2.0 - r
    pts = []
    for sign_x, sign_y, a0 in [(1, 1, 0.0), (-1, 1, 90.0), (-1, -1, 180.0), (1, -1, 270.0)]:
        ccx, ccy = sign_x * cx, sign_y * cy
        for i in range(segments + 1):
            a = math.radians(a0 + 90.0 * i / segments)
            pts.append((ccx + r * math.cos(a), ccy + r * math.sin(a)))
    return pts


def rounded_box(x=40.0, y=30.0, z=20.0, radius=4.0, segments=8, center_z=False):
    """Box with rounded vertical edges (the common 'soft rectangle' part). For
    rounded top/bottom edges too, you'd fillet in CAD; FDM parts rarely need it."""
    from . import extrude as _E
    m = _E.linear_extrude(rounded_rect(x, y, radius, segments), z)
    if center_z:
        m = m.translated(0, 0, -z / 2.0)
    m.name = "rounded_box"
    return m


def wedge(x=20.0, y=20.0, z=20.0):
    """Right-triangular wedge (ramp): full height at -x edge, zero at +x edge."""
    hx, hy = x / 2.0, y / 2.0
    v = [
        (-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0),  # base
        (-hx, -hy, z), (-hx, hy, z),                            # top edge at -x
    ]
    f = [
        (0, 2, 1), (0, 3, 2),     # base
        (0, 1, 4),                # -y slope
        (3, 5, 2),                # +y slope  (corrected winding below via weld/fix)
        (1, 2, 5), (1, 5, 4),     # +x vertical? -> ramp face
        (0, 4, 5), (0, 5, 3),     # -x vertical face
    ]
    return Mesh(v, f, "wedge").fix_winding()


# Registry for the CLI: name -> (callable, help string)
PRIMITIVES = {
    "box": (box, "box x= y= z= [center_z]"),
    "rounded_box": (rounded_box, "rounded_box x= y= z= radius= segments="),
    "cube": (cube, "cube size="),
    "cylinder": (cylinder, "cylinder radius= height= segments="),
    "capsule": (capsule, "capsule radius= length= [radius_top=] segments="),
    "cone": (cone, "cone radius= height= segments="),
    "frustum": (frustum, "frustum radius_bottom= radius_top= height= segments="),
    "prism": (prism, "prism radius= height= sides="),
    "pyramid": (pyramid, "pyramid base= height= sides= [base_y=]"),
    "tube": (tube, "tube radius_outer= radius_inner= height= segments="),
    "sphere": (sphere, "sphere radius= segments="),
    "torus": (torus, "torus radius_major= radius_minor= seg_major= seg_minor="),
    "wedge": (wedge, "wedge x= y= z="),
}
