"""Core mesh type: vertices + triangles, with validation, transforms, and I/O.

A Mesh is the lingua franca of this toolkit. Primitives produce Meshes,
CSG/extrude operate on Meshes, and the 3mf writer serializes Meshes. Keeping
one small, dependency-light type at the center makes everything composable.

Coordinates are millimeters (the 3mf unit Bambu uses). Right-handed, Z up.
Triangle winding is counter-clockwise when viewed from outside, so the normal
(v1-v0) x (v2-v0) points OUT of the solid. Slicers tolerate some sloppiness,
but a watertight, outward-wound, manifold mesh is what prints cleanly, so we
make it easy to check and fix.
"""

from __future__ import annotations

import math
import struct
from collections import defaultdict

try:
    import numpy as np
except Exception:  # numpy is present in this env, but stay importable without it
    np = None

Vec3 = tuple


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class Mesh:
    """A triangle mesh. vertices: list of (x,y,z). faces: list of (i,j,k) indices."""

    def __init__(self, vertices=None, faces=None, name="object"):
        self.vertices = [tuple(map(float, v)) for v in (vertices or [])]
        self.faces = [tuple(map(int, f)) for f in (faces or [])]
        self.name = name

    # ---- construction helpers -------------------------------------------------
    def copy(self):
        m = Mesh(list(self.vertices), list(self.faces), self.name)
        return m

    @classmethod
    def from_polygons(cls, polys, name="object"):
        """Build a mesh from a list of polygons (each a list of (x,y,z) points).

        Polygons with >3 points are fan-triangulated, which is only correct for
        convex polygons. Primitives use this for quad side walls (always convex).
        """
        verts = []
        faces = []
        index = {}

        def vid(p):
            key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
            if key not in index:
                index[key] = len(verts)
                verts.append(tuple(map(float, p)))
            return index[key]

        for poly in polys:
            ids = [vid(p) for p in poly]
            for i in range(1, len(ids) - 1):
                faces.append((ids[0], ids[i], ids[i + 1]))
        return cls(verts, faces, name)

    # ---- geometry queries -----------------------------------------------------
    def bounds(self):
        if not self.vertices:
            return (0, 0, 0), (0, 0, 0)
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def size(self):
        lo, hi = self.bounds()
        return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])

    def center(self):
        lo, hi = self.bounds()
        return ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)

    def volume(self):
        """Signed volume via the divergence theorem. Positive when outward-wound."""
        total = 0.0
        for a, b, c in self.faces:
            p, q, r = self.vertices[a], self.vertices[b], self.vertices[c]
            total += _dot(p, _cross(q, r))
        return total / 6.0

    def center_of_mass(self):
        """Volume-weighted centroid of the enclosed solid. Unlike center() (which
        is the bounding-box midpoint), this is the true balance point, correct for
        asymmetric parts. Needed for any real load/balance reasoning."""
        vol = 0.0
        cx = cy = cz = 0.0
        for a, b, c in self.faces:
            p, q, r = self.vertices[a], self.vertices[b], self.vertices[c]
            v = _dot(p, _cross(q, r)) / 6.0
            vol += v
            cx += v * (p[0] + q[0] + r[0]) / 4.0
            cy += v * (p[1] + q[1] + r[1]) / 4.0
            cz += v * (p[2] + q[2] + r[2]) / 4.0
        if abs(vol) < 1e-12:
            return self.center()
        return (cx / vol, cy / vol, cz / vol)

    def mass(self, density=1.24):
        """Mass in grams for a SOLID part of the given density (g/cm^3). Defaults
        to PLA (~1.24). PA6-GF ~1.2, PETG ~1.27. This is the solid-volume mass;
        a real FDM print with sparse infill weighs less, so treat it as an upper
        bound on plastic and a good proxy for strength-relevant cross-sections."""
        return abs(self.volume()) / 1000.0 * density  # mm^3 -> cm^3 then * g/cm^3

    def section_area(self, axis="z", value=0.0, robust=True, samples=240):
        """Cross-sectional area (mm^2) of the solid sliced by the plane axis=value,
        for section-modulus / bending-stress checks at a wrist or neck.

        Collects the triangle-plane intersection segments, then (robust=True)
        rasterizes the enclosed region by even-odd ray crossing on a grid. The
        raster is reliable on re-entrant, multi-loop, and heavily textured sections
        where the fast oriented-shoelace sum (robust=False) can sign-cancel."""
        ai = {"x": 0, "y": 1, "z": 2}[axis]
        ui, vi = [(1, 2), (0, 2), (0, 1)][ai]
        segs = []
        for a, b, c in self.faces:
            tri = [self.vertices[a], self.vertices[b], self.vertices[c]]
            d = [p[ai] - value for p in tri]
            if all(x > 0 for x in d) or all(x < 0 for x in d):
                continue
            pts = []
            for i in range(3):
                j = (i + 1) % 3
                if (d[i] > 0) != (d[j] > 0):
                    t = d[i] / (d[i] - d[j])
                    pts.append((tri[i][ui] + t * (tri[j][ui] - tri[i][ui]),
                                tri[i][vi] + t * (tri[j][vi] - tri[i][vi])))
            if len(pts) == 2:
                segs.append((pts[0], pts[1]))
        if not segs:
            return 0.0
        if not robust:
            area2 = sum(u0 * v1 - u1 * v0 for (u0, v0), (u1, v1) in segs)
            return abs(area2) / 2.0
        try:
            import numpy as np
        except Exception:
            area2 = sum(u0 * v1 - u1 * v0 for (u0, v0), (u1, v1) in segs)
            return abs(area2) / 2.0
        s = np.array(segs, float)                       # (S,2,2)
        au, av = s[:, 0, 0], s[:, 0, 1]
        bu, bv = s[:, 1, 0], s[:, 1, 1]
        lo_u, hi_u = float(min(au.min(), bu.min())), float(max(au.max(), bu.max()))
        lo_v, hi_v = float(min(av.min(), bv.min())), float(max(av.max(), bv.max()))
        if hi_u <= lo_u or hi_v <= lo_v:
            return 0.0
        n = max(16, int(samples))
        us = np.linspace(lo_u, hi_u, n)
        vs = np.linspace(lo_v, hi_v, n)
        cell = (hi_u - lo_u) / (n - 1) * (hi_v - lo_v) / (n - 1)
        inside_count = 0
        # for each scan row v, count how many segments a +u ray from each sample
        # point crosses (even-odd). Vectorized over segments per row.
        for vv in vs:
            cross = (av > vv) != (bv > vv)               # segments straddling vv
            if not cross.any():
                continue
            ac, bc = (au[cross], av[cross]), (bu[cross], bv[cross])
            t = (vv - ac[1]) / (bc[1] - ac[1])
            u_int = ac[0] + t * (bc[0] - ac[0])           # u where each seg crosses vv
            # count, per sample u, how many crossings lie to the right (u_int > u)
            cnt = (u_int[None, :] > us[:, None]).sum(axis=1)
            inside_count += int((cnt % 2 == 1).sum())
        return inside_count * cell

    def clean_manifold(self):
        """Heal minor non-manifold defects (the stray fin/bowtie edges that fine
        SDF and CSG meshing leave behind) via a manifold3d round-trip, then orient
        outward. Returns a new Mesh. This fixes the common 'a few non-manifold
        edges' case that blocks strict print_ready. It does NOT fix genuine
        self-contact (e.g. fingertips pinching a palm) — that needs a geometry
        change (separate the surfaces or fuse them with a larger blend)."""
        try:
            import numpy as np
            import manifold3d as m3
        except Exception:
            return self.fix_winding()
        base = self.weld()
        V = np.ascontiguousarray(base.vertices, dtype=np.float32)
        F = np.ascontiguousarray(base.faces, dtype=np.uint32).reshape(-1, 3)
        mm = m3.Mesh(vert_properties=V, tri_verts=F)
        try:
            mm.merge()
        except Exception:
            pass
        out = m3.Manifold(mm).to_mesh()
        m = Mesh([tuple(map(float, v[:3])) for v in out.vert_properties],
                 [tuple(map(int, t)) for t in out.tri_verts], self.name).weld()
        if m.volume() < 0:
            m.faces = [(a, c, b) for a, b, c in m.faces]
        return m

    def mirrored(self, axis="x"):
        """Mirror across the given axis plane (x -> reflect X, etc.). Winding is
        auto-corrected so normals stay outward. Turns a right-hand part into a
        left-hand one in a line."""
        s = {"x": (-1, 1, 1), "y": (1, -1, 1), "z": (1, 1, -1)}[axis]
        return self.scaled(*s)

    # ---- transforms (return a new mesh; original untouched) -------------------
    def translated(self, dx=0.0, dy=0.0, dz=0.0):
        m = self.copy()
        m.vertices = [(x + dx, y + dy, z + dz) for x, y, z in m.vertices]
        return m

    def scaled(self, sx=1.0, sy=None, sz=None, about_center=False):
        sy = sx if sy is None else sy
        sz = sx if sz is None else sz
        cx, cy, cz = self.center() if about_center else (0, 0, 0)
        m = self.copy()
        m.vertices = [
            (cx + (x - cx) * sx, cy + (y - cy) * sy, cz + (z - cz) * sz)
            for x, y, z in m.vertices
        ]
        if (sx * sy * sz) < 0:  # mirror flips winding; restore outward normals
            m.faces = [(a, c, b) for a, b, c in m.faces]
        return m

    def rotated(self, axis="z", degrees=0.0, about_center=False):
        ang = math.radians(degrees)
        ca, sa = math.cos(ang), math.sin(ang)
        cx, cy, cz = self.center() if about_center else (0, 0, 0)

        def rot(p):
            x, y, z = p[0] - cx, p[1] - cy, p[2] - cz
            if axis == "x":
                y, z = y * ca - z * sa, y * sa + z * ca
            elif axis == "y":
                x, z = x * ca + z * sa, -x * sa + z * ca
            else:
                x, y = x * ca - y * sa, x * sa + y * ca
            return (x + cx, y + cy, z + cz)

        m = self.copy()
        m.vertices = [rot(v) for v in m.vertices]
        return m

    def transformed(self, matrix):
        """Apply a 4x4 (or 3x4 row-major) affine matrix given as 12 or 16 numbers
        or a nested list. Useful for replaying 3mf/Bambu transforms exactly."""
        m4 = _as_matrix(matrix)
        m = self.copy()
        out = []
        for x, y, z in m.vertices:
            nx = m4[0][0] * x + m4[0][1] * y + m4[0][2] * z + m4[0][3]
            ny = m4[1][0] * x + m4[1][1] * y + m4[1][2] * z + m4[1][3]
            nz = m4[2][0] * x + m4[2][1] * y + m4[2][2] * z + m4[2][3]
            out.append((nx, ny, nz))
        m.vertices = out
        det = _det3(m4)
        if det < 0:
            m.faces = [(a, c, b) for a, b, c in m.faces]
        return m

    def recentered_xy(self, cx=0.0, cy=0.0):
        """Center the mesh's XY bounding box at (cx, cy). Z untouched."""
        c = self.center()
        return self.translated(cx - c[0], cy - c[1], 0)

    def dropped_to_z(self, z0=0.0):
        """Translate so the lowest point sits at z0 (rests on the plate)."""
        lo, _ = self.bounds()
        return self.translated(0, 0, z0 - lo[2])

    # ---- combination ----------------------------------------------------------
    def merged(self, *others):
        """Concatenate meshes into one (no boolean; just combined geometry).

        Fine for placing separate solids that don't intersect. For overlapping
        solids that must become one watertight body, use csg.union instead.
        """
        m = self.copy()
        for o in others:
            base = len(m.vertices)
            m.vertices.extend(o.vertices)
            m.faces.extend((a + base, b + base, c + base) for a, b, c in o.faces)
        return m

    def weld(self, tol=1e-6):
        """Merge coincident vertices and drop degenerate/duplicate faces. This is
        what makes a pile of independent triangles into a manifold solid."""
        index = {}
        remap = []
        newverts = []
        q = 1.0 / tol
        for v in self.vertices:
            key = (round(v[0] * q), round(v[1] * q), round(v[2] * q))
            if key not in index:
                index[key] = len(newverts)
                newverts.append(v)
            remap.append(index[key])
        seen = set()
        newfaces = []
        for a, b, c in self.faces:
            t = (remap[a], remap[b], remap[c])
            if t[0] == t[1] or t[1] == t[2] or t[0] == t[2]:
                continue  # degenerate (repeated index)
            # drop near-zero-area slivers too: collinear triangles survive index
            # checks but break manifold3d and create non-manifold artifacts.
            p, q, r = newverts[t[0]], newverts[t[1]], newverts[t[2]]
            n = _cross(_sub(q, p), _sub(r, p))
            if _dot(n, n) < 1e-18:
                continue
            key = tuple(sorted(t))
            if key in seen:
                continue  # duplicate
            seen.add(key)
            newfaces.append(t)
        m = Mesh(newverts, newfaces, self.name)
        return m

    # ---- validation -----------------------------------------------------------
    def validate(self):
        """Return a dict describing manifold health. The print-critical checks:

        watertight: every edge borders exactly 2 triangles (no holes, no
            non-manifold edges shared by 3+ faces).
        consistent_winding: shared edges are traversed in opposite directions by
            their two faces (the signature of a coherently oriented surface).
        outward: signed volume is positive (normals point out, not in).
        """
        report = {
            "vertices": len(self.vertices),
            "faces": len(self.faces),
            "degenerate_faces": 0,
            "boundary_edges": 0,
            "nonmanifold_edges": 0,
            "watertight": True,
            "consistent_winding": True,
            "outward": True,
            "volume": 0.0,
            "issues": [],
        }
        edges = defaultdict(int)        # undirected edge -> count
        directed = defaultdict(int)     # directed edge -> count
        boundary = []                   # the actual edges bordering only 1 face
        for a, b, c in self.faces:
            if a == b or b == c or a == c:
                report["degenerate_faces"] += 1
                continue
            for u, v in ((a, b), (b, c), (c, a)):
                edges[frozenset((u, v))] += 1
                directed[(u, v)] += 1
        for e, n in edges.items():
            if n == 1:
                report["boundary_edges"] += 1
                boundary.append(tuple(e))
            elif n > 2:
                report["nonmanifold_edges"] += 1
        for (u, v), n in directed.items():
            if directed.get((v, u), 0) != n:
                report["consistent_winding"] = False
                break
        report["watertight"] = (
            report["boundary_edges"] == 0 and report["nonmanifold_edges"] == 0
        )
        # Distinguish genuine holes from T-junctions (a boundary edge whose span is
        # covered by a vertex lying on it). T-junctions are what BSP CSG leaves
        # behind; Bambu silently repairs them on import (its "edges_fixed" pass),
        # so a mesh that is "closed except for T-junctions" still prints fine.
        t_junctions, real_holes = self._classify_boundary(boundary)
        report["t_junction_edges"] = t_junctions
        report["real_boundary_edges"] = real_holes
        report["print_ready"] = (
            real_holes == 0
            and report["nonmanifold_edges"] == 0
            and report["degenerate_faces"] == 0
        )
        report["volume"] = self.volume()
        report["outward"] = report["volume"] >= 0
        if report["degenerate_faces"]:
            report["issues"].append(f"{report['degenerate_faces']} degenerate faces")
        if report["boundary_edges"]:
            report["issues"].append(
                f"{report['boundary_edges']} open boundary edges (not watertight)"
            )
        if report["nonmanifold_edges"]:
            report["issues"].append(
                f"{report['nonmanifold_edges']} non-manifold edges (shared by 3+ faces)"
            )
        if not report["consistent_winding"]:
            report["issues"].append("inconsistent triangle winding")
        if not report["outward"]:
            report["issues"].append("normals point inward (negative volume)")
        report["ok"] = not report["issues"]
        # A softer bar than strict manifold: closed solid Bambu can slice as-is.
        report["print_issues"] = []
        if report["real_boundary_edges"]:
            report["print_issues"].append(
                f"{report['real_boundary_edges']} genuine open edges (a real hole/gap)"
            )
        if report["nonmanifold_edges"]:
            report["print_issues"].append(
                f"{report['nonmanifold_edges']} non-manifold edges"
            )
        if report["degenerate_faces"]:
            report["print_issues"].append(f"{report['degenerate_faces']} degenerate faces")
        if not report["outward"]:
            report["print_issues"].append("inward normals")
        return report

    def _classify_boundary(self, boundary):
        """Split boundary edges into T-junctions (covered by a vertex on the edge)
        and real holes. Bounded work: skips the scan for very large boundary sets
        and conservatively calls them real."""
        if not boundary:
            return 0, 0
        if len(boundary) > 6000:
            return 0, len(boundary)
        V = self.vertices
        # bucket vertices into a coarse grid for nearest-on-segment tests
        t_count = 0
        real = 0
        for u, v in boundary:
            p, q = V[u], V[v]
            dx, dy, dz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
            seglen2 = dx * dx + dy * dy + dz * dz
            if seglen2 < 1e-12:
                continue
            covered = False
            for w, c in enumerate(V):
                if w == u or w == v:
                    continue
                t = ((c[0] - p[0]) * dx + (c[1] - p[1]) * dy + (c[2] - p[2]) * dz) / seglen2
                if t <= 1e-4 or t >= 1 - 1e-4:
                    continue
                px = p[0] + t * dx, p[1] + t * dy, p[2] + t * dz
                d2 = (c[0] - px[0]) ** 2 + (c[1] - px[1]) ** 2 + (c[2] - px[2]) ** 2
                if d2 < 1e-8:
                    covered = True
                    break
            if covered:
                t_count += 1
            else:
                real += 1
        return t_count, real

    def fix_winding(self):
        """Make winding globally consistent (flood fill across shared edges), then
        flip everything if the resulting solid is inside-out. Assumes the mesh is
        connected and watertight; best-effort otherwise."""
        m = self.weld()
        n = len(m.faces)
        if n == 0:
            return m
        # adjacency by undirected edge
        edge_faces = defaultdict(list)
        for fi, (a, b, c) in enumerate(m.faces):
            for u, v in ((a, b), (b, c), (c, a)):
                edge_faces[frozenset((u, v))].append(fi)
        faces = [list(f) for f in m.faces]
        visited = [False] * n
        for start in range(n):
            if visited[start]:
                continue
            visited[start] = True
            stack = [start]
            while stack:
                fi = stack.pop()
                a, b, c = faces[fi]
                dir_edges = {(a, b), (b, c), (c, a)}
                for u, v in ((a, b), (b, c), (c, a)):
                    for nb in edge_faces[frozenset((u, v))]:
                        if nb == fi or visited[nb]:
                            continue
                        na, nbb, nc = faces[nb]
                        nb_dir = {(na, nbb), (nbb, nc), (nc, na)}
                        # neighbours agree if they traverse the shared edge oppositely
                        if (u, v) in nb_dir:  # same direction -> flip neighbour
                            faces[nb] = [na, nc, nbb]
                        visited[nb] = True
                        stack.append(nb)
        m.faces = [tuple(f) for f in faces]
        if m.volume() < 0:
            m.faces = [(a, c, b) for a, b, c in m.faces]
        return m

    # ---- I/O ------------------------------------------------------------------
    def to_stl_binary(self):
        """Serialize to binary STL bytes (universal interchange)."""
        out = bytearray(b"\0" * 80)
        out += struct.pack("<I", len(self.faces))
        for a, b, c in self.faces:
            p, q, r = self.vertices[a], self.vertices[b], self.vertices[c]
            n = _cross(_sub(q, p), _sub(r, p))
            ln = math.sqrt(_dot(n, n)) or 1.0
            n = (n[0] / ln, n[1] / ln, n[2] / ln)
            out += struct.pack("<3f", *n)
            out += struct.pack("<3f", *p)
            out += struct.pack("<3f", *q)
            out += struct.pack("<3f", *r)
            out += struct.pack("<H", 0)
        return bytes(out)

    def save_stl(self, path):
        with open(path, "wb") as f:
            f.write(self.to_stl_binary())

    @classmethod
    def load_stl(cls, path, name=None):
        """Load binary or ASCII STL. Welds vertices so the result is index-shared."""
        with open(path, "rb") as f:
            data = f.read()
        tris = []
        is_ascii = data[:5].lower() == b"solid" and b"facet" in data[:1024].lower()
        if is_ascii:
            tri = []
            for tok in data.decode("ascii", "replace").split():
                if tok == "vertex":
                    tri.append("v")
                elif len(tri) and tri[-1] == "v":
                    tri[-1] = float(tok)
                    if len([t for t in tri if isinstance(t, float)]) % 3 == 0 and len(tri) >= 3:
                        pass
            # simpler robust ASCII parse:
            tris = _parse_ascii_stl(data.decode("ascii", "replace"))
        else:
            count = struct.unpack("<I", data[80:84])[0]
            off = 84
            for _ in range(count):
                vals = struct.unpack("<12fH", data[off:off + 50])
                off += 50
                tris.append(((vals[3], vals[4], vals[5]),
                             (vals[6], vals[7], vals[8]),
                             (vals[9], vals[10], vals[11])))
        verts = []
        faces = []
        idx = {}

        def vid(p):
            key = (round(p[0], 5), round(p[1], 5), round(p[2], 5))
            if key not in idx:
                idx[key] = len(verts)
                verts.append(tuple(map(float, p)))
            return idx[key]

        for p, q, r in tris:
            faces.append((vid(p), vid(q), vid(r)))
        import os
        return cls(verts, faces, name or os.path.splitext(os.path.basename(path))[0])

    def model_xml_body(self, indent=" " * 4):
        """Return the <mesh>...</mesh> XML fragment used inside a 3mf object."""
        lines = [f"{indent}<mesh>", f"{indent} <vertices>"]
        for x, y, z in self.vertices:
            lines.append(f'{indent}  <vertex x="{_num(x)}" y="{_num(y)}" z="{_num(z)}"/>')
        lines.append(f"{indent} </vertices>")
        lines.append(f"{indent} <triangles>")
        for a, b, c in self.faces:
            lines.append(f'{indent}  <triangle v1="{a}" v2="{b}" v3="{c}"/>')
        lines.append(f"{indent} </triangles>")
        lines.append(f"{indent}</mesh>")
        return "\n".join(lines)


# ---- module helpers -----------------------------------------------------------
def _num(x):
    """Compact number formatting: integers stay integers, floats trimmed."""
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return f"{x:.6f}".rstrip("0").rstrip(".")


def _as_matrix(matrix):
    if isinstance(matrix, (list, tuple)) and matrix and isinstance(matrix[0], (list, tuple)):
        rows = [list(r) for r in matrix]
    else:
        nums = [float(v) for v in (matrix.split() if isinstance(matrix, str) else matrix)]
        if len(nums) == 12:  # 3mf style: column-major 3x4 (4 columns of xyz)
            # 3mf transform is "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32"
            # representing columns; translation is the last triple.
            rows = [
                [nums[0], nums[3], nums[6], nums[9]],
                [nums[1], nums[4], nums[7], nums[10]],
                [nums[2], nums[5], nums[8], nums[11]],
            ]
        elif len(nums) == 16:
            rows = [nums[0:4], nums[4:8], nums[8:12]]
        else:
            raise ValueError("matrix must have 12 or 16 numbers")
    while len(rows) < 3:
        rows.append([0, 0, 0, 0])
    for r in rows:
        while len(r) < 4:
            r.append(0)
    return rows


def _det3(m4):
    a, b, c = m4[0][0], m4[0][1], m4[0][2]
    d, e, f = m4[1][0], m4[1][1], m4[1][2]
    g, h, i = m4[2][0], m4[2][1], m4[2][2]
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _parse_ascii_stl(text):
    tris = []
    cur = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "vertex":
            cur.append((float(parts[1]), float(parts[2]), float(parts[3])))
            if len(cur) == 3:
                tris.append((cur[0], cur[1], cur[2]))
                cur = []
    return tris
