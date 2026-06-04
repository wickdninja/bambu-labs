"""Constructive Solid Geometry (union / difference / intersection) via BSP trees.

This is a Python port of the well-known csg.js algorithm (Evan Wallace). It lets
you do real modeling: a plate minus mounting holes, a bracket as box-union-box,
a shell as outer-minus-inner. It is dependency-free and good for the large
majority of practical Bambu parts.

Honest limitations: BSP CSG can get numerically fragile on exactly coplanar or
near-degenerate overlaps, and output triangle counts grow. For heavy or
adversarial boolean work, install `manifold3d`/`trimesh` and the toolkit will
prefer them (see threemf/notes). For everyday "box with holes," this is fine.

Operate on Mesh objects:
    union(a, b), difference(a, b), intersection(a, b)  -> Mesh
"""

from __future__ import annotations

from .mesh import Mesh

_EPS = 1e-4

# Prefer manifold3d if installed: it is guaranteed-manifold, fast, and immune to
# the coplanar/T-junction fragility of pure-Python BSP. The toolkit works without
# it; install with `pip install manifold3d` for bulletproof booleans.
try:
    import manifold3d as _m3d
    import numpy as _np
    _HAVE_M3D = True
except Exception:
    _HAVE_M3D = False


def _to_manifold(mesh):
    m = mesh.weld()  # drop degenerate/dup/sliver faces so manifold3d gets clean input
    if not m.faces or not m.vertices:
        raise ValueError(
            "csg input mesh is empty after cleanup (no valid triangles). "
            "Check that the source geometry is a closed solid."
        )
    verts = _np.ascontiguousarray(m.vertices, dtype=_np.float32)
    tris = _np.ascontiguousarray(m.faces, dtype=_np.uint32).reshape(-1, 3)
    return _m3d.Manifold(_m3d.Mesh(vert_properties=verts, tri_verts=tris))


def _from_manifold(man, name):
    m = man.to_mesh()
    verts = [tuple(map(float, v[:3])) for v in m.vert_properties]
    faces = [tuple(map(int, t)) for t in m.tri_verts]
    return Mesh(verts, faces, name).weld()


def _m3d_op(a, b, op, name):
    # Exactly coincident / tangent faces occasionally make manifold3d collapse a
    # union to an empty result. A deterministic sub-micron nudge on the second
    # operand breaks the degeneracy without visibly moving anything. Retry a few
    # times before giving up with a clear message.
    A = _to_manifold(a)
    for attempt in range(4):
        b_op = b if attempt == 0 else b.translated(
            1e-4 * (attempt), 1e-4 * (attempt % 2), 1e-4 * ((attempt + 1) % 2)
        )
        B = _to_manifold(b_op)
        res = {"union": A + B, "difference": A - B, "intersection": A ^ B}[op]
        out = _from_manifold(res, name)
        if out.faces:
            return out
        if op == "intersection":
            return out  # a genuinely empty intersection is valid (disjoint inputs)
    raise ValueError(
        f"csg.{op} produced an empty mesh even after jitter-retry; inputs may be "
        "exactly coincident or non-manifold. Nudge one input slightly and retry."
    )


class _V:
    __slots__ = ("x", "y", "z")

    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def clone(self):
        return _V(self.x, self.y, self.z)

    def add(self, b):
        return _V(self.x + b.x, self.y + b.y, self.z + b.z)

    def sub(self, b):
        return _V(self.x - b.x, self.y - b.y, self.z - b.z)

    def mul(self, f):
        return _V(self.x * f, self.y * f, self.z * f)

    def dot(self, b):
        return self.x * b.x + self.y * b.y + self.z * b.z

    def lerp(self, b, t):
        return self.add(b.sub(self).mul(t))

    def cross(self, b):
        return _V(
            self.y * b.z - self.z * b.y,
            self.z * b.x - self.x * b.z,
            self.x * b.y - self.y * b.x,
        )

    def length(self):
        return self.dot(self) ** 0.5

    def unit(self):
        l = self.length() or 1.0
        return self.mul(1.0 / l)


class _Vertex:
    __slots__ = ("pos",)

    def __init__(self, pos):
        self.pos = pos

    def clone(self):
        return _Vertex(self.pos.clone())

    def interpolate(self, other, t):
        return _Vertex(self.pos.lerp(other.pos, t))


class _Plane:
    __slots__ = ("normal", "w")

    def __init__(self, normal, w):
        self.normal = normal
        self.w = w

    @staticmethod
    def from_points(a, b, c):
        n = b.sub(a).cross(c.sub(a)).unit()
        return _Plane(n, n.dot(a))

    def clone(self):
        return _Plane(self.normal.clone(), self.w)

    def flip(self):
        self.normal = self.normal.mul(-1)
        self.w = -self.w

    def split_polygon(self, polygon, coplanar_front, coplanar_back, front, back):
        COPLANAR, FRONT, BACK, SPANNING = 0, 1, 2, 3
        polygon_type = 0
        types = []
        for v in polygon.vertices:
            t = self.normal.dot(v.pos) - self.w
            ptype = BACK if t < -_EPS else (FRONT if t > _EPS else COPLANAR)
            polygon_type |= ptype
            types.append(ptype)
        if polygon_type == COPLANAR:
            target = coplanar_front if self.normal.dot(polygon.plane.normal) > 0 else coplanar_back
            target.append(polygon)
        elif polygon_type == FRONT:
            front.append(polygon)
        elif polygon_type == BACK:
            back.append(polygon)
        else:  # SPANNING
            f, b = [], []
            n = len(polygon.vertices)
            for i in range(n):
                j = (i + 1) % n
                ti, tj = types[i], types[j]
                vi, vj = polygon.vertices[i], polygon.vertices[j]
                if ti != BACK:
                    f.append(vi)
                if ti != FRONT:
                    b.append(vi.clone() if ti != BACK else vi)
                if (ti | tj) == SPANNING:
                    t = (self.w - self.normal.dot(vi.pos)) / self.normal.dot(vj.pos.sub(vi.pos))
                    v = vi.interpolate(vj, t)
                    f.append(v)
                    b.append(v.clone())
            if len(f) >= 3:
                front.append(_Polygon(f))
            if len(b) >= 3:
                back.append(_Polygon(b))


class _Polygon:
    __slots__ = ("vertices", "plane")

    def __init__(self, vertices):
        self.vertices = vertices
        self.plane = _Plane.from_points(vertices[0].pos, vertices[1].pos, vertices[2].pos)

    def clone(self):
        return _Polygon([v.clone() for v in self.vertices])

    def flip(self):
        self.vertices.reverse()
        self.plane.flip()


class _Node:
    def __init__(self, polygons=None):
        self.plane = None
        self.front = None
        self.back = None
        self.polygons = []
        if polygons:
            self.build(polygons)

    def clone(self):
        node = _Node()
        node.plane = self.plane.clone() if self.plane else None
        node.front = self.front.clone() if self.front else None
        node.back = self.back.clone() if self.back else None
        node.polygons = [p.clone() for p in self.polygons]
        return node

    def invert(self):
        for p in self.polygons:
            p.flip()
        if self.plane:
            self.plane.flip()
        if self.front:
            self.front.invert()
        if self.back:
            self.back.invert()
        self.front, self.back = self.back, self.front

    def clip_polygons(self, polygons):
        if not self.plane:
            return list(polygons)
        front, back = [], []
        for p in polygons:
            self.plane.split_polygon(p, front, back, front, back)
        if self.front:
            front = self.front.clip_polygons(front)
        back = self.back.clip_polygons(back) if self.back else []
        return front + back

    def clip_to(self, bsp):
        self.polygons = bsp.clip_polygons(self.polygons)
        if self.front:
            self.front.clip_to(bsp)
        if self.back:
            self.back.clip_to(bsp)

    def all_polygons(self):
        result = list(self.polygons)
        if self.front:
            result += self.front.all_polygons()
        if self.back:
            result += self.back.all_polygons()
        return result

    def build(self, polygons):
        if not polygons:
            return
        if not self.plane:
            self.plane = polygons[0].plane.clone()
        front, back = [], []
        for p in polygons:
            self.plane.split_polygon(p, self.polygons, self.polygons, front, back)
        if front:
            if not self.front:
                self.front = _Node()
            self.front.build(front)
        if back:
            if not self.back:
                self.back = _Node()
            self.back.build(back)


def _mesh_to_polys(mesh):
    polys = []
    for a, b, c in mesh.faces:
        if a == b or b == c or a == c:
            continue
        vs = [_Vertex(_V(*mesh.vertices[i])) for i in (a, b, c)]
        polys.append(_Polygon(vs))
    return polys


def _polys_to_mesh(polys, name="csg"):
    verts = []
    faces = []
    idx = {}
    # Weld to 3 decimals (1 micron): the two sides of a cut interpolate the same
    # crossing point independently and land a hair apart, which would otherwise
    # read as a crack. Snapping them together closes the seam.
    def vid(p):
        key = (round(p.x, 3), round(p.y, 3), round(p.z, 3))
        if key not in idx:
            idx[key] = len(verts)
            verts.append((p.x, p.y, p.z))
        return idx[key]

    for poly in polys:
        ids = [vid(v.pos) for v in poly.vertices]
        for i in range(1, len(ids) - 1):
            t = (ids[0], ids[i], ids[i + 1])
            if t[0] != t[1] and t[1] != t[2] and t[0] != t[2]:
                faces.append(t)
    return Mesh(verts, faces, name).weld()


def _op(a, b, op):
    A = _Node(_mesh_to_polys(a))
    B = _Node(_mesh_to_polys(b))
    if op == "union":
        A.clip_to(B); B.clip_to(A); B.invert(); B.clip_to(A); B.invert()
        A.build(B.all_polygons())
        return _polys_to_mesh(A.all_polygons(), "union")
    if op == "intersection":
        A.invert(); B.clip_to(A); B.invert(); A.clip_to(B); B.clip_to(A)
        A.build(B.all_polygons()); A.invert()
        return _polys_to_mesh(A.all_polygons(), "intersection")
    # difference: a - b
    A.invert(); A.clip_to(B); B.clip_to(A); B.invert(); B.clip_to(A); B.invert()
    A.build(B.all_polygons()); A.invert()
    return _polys_to_mesh(A.all_polygons(), "difference")


def _run(a, b, rest, op):
    backend = _m3d_op if _HAVE_M3D else (lambda x, y, o, n: _op(x, y, o))
    m = backend(a, b, op, op)
    for r in rest:
        m = backend(m, r, op, op)
    return m


def union(a, b, *rest):
    return _run(a, b, rest, "union")


def difference(a, b, *rest):
    return _run(a, b, rest, "difference")


def intersection(a, b, *rest):
    return _run(a, b, rest, "intersection")


def backend_name():
    return "manifold3d" if _HAVE_M3D else "pure-python-bsp"
