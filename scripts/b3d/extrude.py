"""2D -> 3D operations: linear extrude and revolve. These are the workhorses of
real parametric modeling (the OpenSCAD `linear_extrude` / `rotate_extrude`).

A profile is a list of (x, y) points describing a simple polygon (no self-
intersections). For linear_extrude the polygon lives in the XY plane and is
pushed up +Z. For revolve the profile lives in the XZ-ish plane (x = radius from
axis, y = height) and is swept around the Z axis.
"""

from __future__ import annotations

import math

from .mesh import Mesh


def _signed_area(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def _is_ccw(poly):
    return _signed_area(poly) > 0


def _point_in_tri(p, a, b, c):
    def cross(o, u, v):
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])
    d1 = cross(p, a, b)
    d2 = cross(p, b, c)
    d3 = cross(p, c, a)
    has_neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    has_pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (has_neg and has_pos)


def triangulate(poly):
    """Ear-clipping triangulation of a simple polygon. Returns a list of index
    triples into `poly`. Handles convex and concave shapes; not holes (see
    linear_extrude for hole support via bridging)."""
    n = len(poly)
    if n < 3:
        return []
    idx = list(range(n))
    if not _is_ccw(poly):
        idx.reverse()
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        clipped = False
        m = len(idx)
        for i in range(m):
            i0, i1, i2 = idx[(i - 1) % m], idx[i], idx[(i + 1) % m]
            a, b, c = poly[i0], poly[i1], poly[i2]
            # convex vertex?
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 0:
                continue
            # no other vertex inside this ear
            ear = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                if _point_in_tri(poly[j], a, b, c):
                    ear = False
                    break
            if ear:
                tris.append((i0, i1, i2))
                del idx[i]
                clipped = True
                break
        if not clipped:
            break  # degenerate; bail with what we have
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def linear_extrude(profile, height=10.0, holes=None, twist=0.0, segments=1):
    """Extrude a 2D polygon along +Z to make a solid.

    profile: outer boundary as [(x,y), ...].
    holes: list of inner boundaries (each [(x,y), ...]) to cut out (e.g. bolt
        holes in a plate). Holes are bridged into the outer loop so caps stay a
        single triangulated surface.
    twist: total degrees of rotation from bottom to top (segments controls the
        vertical resolution when twisting).
    """
    outer = [tuple(map(float, p)) for p in profile]
    hole_list = [[tuple(map(float, p)) for p in h] for h in (holes or [])]

    # Polygon-with-holes: cut each hole as an extruded pillar via CSG. With
    # manifold3d present this is exactly manifold; on the BSP fallback it is a
    # closed, slicer-repairable solid. Either way the result is print-ready.
    if hole_list:
        if twist:
            raise ValueError("twist with holes is unsupported; cut holes via csg.difference instead")
        from . import csg
        body = linear_extrude(outer, height)
        pillars = [linear_extrude(h, height + 2.0).translated(0, 0, -1.0) for h in hole_list]
        return csg.difference(body, *pillars)

    ring = outer
    cap_tris = triangulate(outer)

    layers = max(1, segments) if twist else 1
    verts = []
    faces = []

    def emit_layer(z, ang):
        ca, sa = math.cos(ang), math.sin(ang)
        base = len(verts)
        for x, y in ring:
            verts.append((x * ca - y * sa, x * sa + y * ca, z))
        return base

    layer_bases = []
    for L in range(layers + 1):
        t = L / layers
        layer_bases.append(emit_layer(height * t, math.radians(twist) * t))

    n = len(ring)
    # bottom cap (normal -z): reverse winding
    b0 = layer_bases[0]
    for a, b, c in cap_tris:
        faces.append((b0 + a, b0 + c, b0 + b))
    # top cap (normal +z)
    bt = layer_bases[-1]
    for a, b, c in cap_tris:
        faces.append((bt + a, bt + b, bt + c))
    # side walls between consecutive layers
    for L in range(layers):
        lo = layer_bases[L]
        hi = layer_bases[L + 1]
        for i in range(n):
            j = (i + 1) % n
            faces.append((lo + i, lo + j, hi + j))
            faces.append((lo + i, hi + j, hi + i))
    return Mesh(verts, faces, "extrude").fix_winding()


def loft(profile_bottom, profile_top, height=10.0):
    """Loft between two 2D profiles (a tapered/contoured extrude). Both profiles
    must have the SAME number of points in the SAME winding order; point i on the
    bottom connects to point i on the top. Great for transitions: a round wrist to
    a rectangular flange, a wide cradle mouth to a narrow throat. For matched
    convex profiles the result is a clean manifold."""
    a = [tuple(map(float, p)) for p in profile_bottom]
    b = [tuple(map(float, p)) for p in profile_top]
    if len(a) != len(b):
        raise ValueError("loft profiles must have the same number of points")
    n = len(a)
    verts = [(x, y, 0.0) for x, y in a] + [(x, y, height) for x, y in b]
    faces = []
    cap = triangulate(a)
    for i, j, k in cap:
        faces.append((i, j, k))                 # bottom
        faces.append((i + n, j + n, k + n))     # top
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, j + n))
        faces.append((i, j + n, i + n))
    return Mesh(verts, faces, "loft").fix_winding()


def revolve(profile, segments=64, angle=360.0):
    """Surface of revolution: sweep a profile around the Z axis. profile points
    are (radius, height) = (distance from Z axis, z). The profile is treated as
    an open chain that, together with the axis, bounds the solid; the first and
    last points should lie on or define the silhouette. For a full closed profile
    polygon, it revolves the polygon area (like a lathe)."""
    prof = [(float(r), float(z)) for r, z in profile]
    seg = max(3, segments)
    full = abs(angle - 360.0) < 1e-6
    steps = seg if full else seg
    verts = []
    rings = []
    for s in range(steps + (0 if full else 1)):
        a = math.radians(angle) * (s / steps if not full else s / steps)
        ca, sa = math.cos(a), math.sin(a)
        ring = []
        for r, z in prof:
            ring.append((r * ca, r * sa, z))
        base = len(verts)
        verts.extend(ring)
        rings.append(base)
    faces = []
    np_ = len(prof)
    ring_count = len(rings)
    for si in range(ring_count if full else ring_count - 1):
        b0 = rings[si]
        b1 = rings[(si + 1) % ring_count] if full else rings[si + 1]
        for i in range(np_ - 1):
            faces.append((b0 + i, b0 + i + 1, b1 + i + 1))
            faces.append((b0 + i, b1 + i + 1, b1 + i))
    m = Mesh(verts, faces, "revolve")
    return m.fix_winding()
