"""Implicit-surface sculpting with signed distance fields (SDF) — VECTORIZED.

This is how you make ORGANIC form in code: define the shape as a distance
function and blend parts with a SMOOTH union so they flow together like anatomy
instead of meeting at a hard boolean seam; add surface noise for bone/skin
texture; mesh watertight via manifold3d marching tetrahedra.

An SDF here is a `Field`: an object with `.eval(X,Y,Z)->dist` over numpy arrays
(NEGATIVE inside the solid) and an optional `.aabb` bounding box. Primitives,
operators and transforms all take and return Fields. Evaluation is vectorized and
`mesh()` samples the field on a grid ONCE (with per-primitive bounding-box
culling), so a 30-bone hand meshes at fine detail in seconds, not minutes.

    from b3d import sdf as S
    bone = S.flared_bone((0,0,0),(0,0,40), shaft=2.4, base=4.0, head=3.8)
    hand = S.blend([bone, ...], k=1.6)
    hand = S.displace(hand, amp=0.3, freq=0.16, kind="ridge")   # weathered bone
    m = S.mesh(hand, bounds=(-44,-8,-16, 34,95,70), detail=0.6)

`detail` = target edge length in mm (1.2 iterate, 0.5-0.7 finalize). For organic
bone work see `flared_bone` (pinched shaft + flared bicondylar ends — the single
thing that makes SDF bones read as bone, not balloon sticks) and `path_bone`
(shaft follows a curve). A worked skeleton hand lives in references/toolkit-api.md.

Credit: the vectorized backend, AABB-culled mesher, path_bone and richer
operators came out of a 6-agent design sprint on a skeletal-hand sculpt.
"""

from __future__ import annotations

import math

from .mesh import Mesh

try:
    import numpy as np
    import manifold3d as _m3d
    _OK = True
except Exception:
    _OK = False


# ===========================================================================
# Field: a vectorized SDF node carrying an optional AABB for culling.
# ===========================================================================
class Field:
    __slots__ = ("eval", "aabb", "_children", "_blend_k", "_blend_op")

    def __init__(self, eval_fn, aabb=None):
        self.eval = eval_fn          # (X,Y,Z ndarray) -> dist ndarray
        self.aabb = aabb             # (xmin,ymin,zmin,xmax,ymax,zmax) or None
        self._children = None
        self._blend_k = None
        self._blend_op = None

    def __call__(self, x, y, z):     # scalar spot-check (slow path)
        a = np.array([float(x)]);
        return float(self.eval(a, np.array([float(y)]), np.array([float(z)]))[0])


def _union_aabb(boxes, pad=0.0):
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    a = np.array(boxes, float)
    return (float(a[:, 0].min()) - pad, float(a[:, 1].min()) - pad,
            float(a[:, 2].min()) - pad, float(a[:, 3].max()) + pad,
            float(a[:, 4].max()) + pad, float(a[:, 5].max()) + pad)


# ===========================================================================
# Primitives (vectorized; each returns a Field with a tight AABB)
# ===========================================================================
def sphere(center=(0, 0, 0), radius=1.0):
    cx, cy, cz = center
    def ev(X, Y, Z):
        return np.sqrt((X - cx) ** 2 + (Y - cy) ** 2 + (Z - cz) ** 2) - radius
    return Field(ev, (cx - radius, cy - radius, cz - radius,
                      cx + radius, cy + radius, cz + radius))


def capsule(a, b, radius=1.0):
    ax, ay, az = a; bx, by, bz = b
    bax, bay, baz = bx - ax, by - ay, bz - az
    l2 = bax * bax + bay * bay + baz * baz or 1e-9
    def ev(X, Y, Z):
        pax, pay, paz = X - ax, Y - ay, Z - az
        h = np.clip((pax * bax + pay * bay + paz * baz) / l2, 0.0, 1.0)
        dx, dy, dz = pax - bax * h, pay - bay * h, paz - baz * h
        return np.sqrt(dx * dx + dy * dy + dz * dz) - radius
    return Field(ev, (min(ax, bx) - radius, min(ay, by) - radius, min(az, bz) - radius,
                      max(ax, bx) + radius, max(ay, by) + radius, max(az, bz) + radius))


def round_cone(a, b, r1=1.0, r2=0.6):
    """Tapered capsule (iq's exact round-cone), vectorized. The bone-shaft base."""
    ax, ay, az = a; bx, by, bz = b
    bax, bay, baz = bx - ax, by - ay, bz - az
    l2 = bax * bax + bay * bay + baz * baz or 1e-9
    rr = r1 - r2; a2 = l2 - rr * rr; il2 = 1.0 / l2
    sgn = 1.0 if rr >= 0 else -1.0
    def ev(X, Y, Z):
        pax, pay, paz = X - ax, Y - ay, Z - az
        yv = pax * bax + pay * bay + paz * baz
        zv = yv - l2
        xpx = pax * l2 - bax * yv; xpy = pay * l2 - bay * yv; xpz = paz * l2 - baz * yv
        x2 = xpx * xpx + xpy * xpy + xpz * xpz
        y2 = yv * yv * l2; z2 = zv * zv * l2
        k = sgn * rr * rr * x2
        out = (np.sqrt(np.maximum(x2 * a2 * il2, 0.0)) + yv * rr) * il2 - r1
        capB = np.sign(zv) * a2 * z2 > k
        capA = np.sign(yv) * a2 * y2 < k
        out = np.where(capB, np.sqrt(np.maximum(x2 + z2, 0.0)) * il2 - r2, out)
        out = np.where(~capB & capA, np.sqrt(np.maximum(x2 + y2, 0.0)) * il2 - r1, out)
        return out
    rmax = max(r1, r2)
    return Field(ev, (min(ax, bx) - rmax, min(ay, by) - rmax, min(az, bz) - rmax,
                      max(ax, bx) + rmax, max(ay, by) + rmax, max(az, bz) + rmax))


def ellipsoid(center=(0, 0, 0), radii=(1, 1, 1)):
    cx, cy, cz = center; rx, ry, rz = radii
    def ev(X, Y, Z):
        kx, ky, kz = (X - cx) / rx, (Y - cy) / ry, (Z - cz) / rz
        k0 = np.sqrt(kx * kx + ky * ky + kz * kz)
        kxx, kyy, kzz = (X - cx) / rx ** 2, (Y - cy) / ry ** 2, (Z - cz) / rz ** 2
        k1 = np.sqrt(kxx * kxx + kyy * kyy + kzz * kzz)
        k1 = np.where(k1 == 0, 1e-9, k1)
        return k0 * (k0 - 1.0) / k1
    return Field(ev, (cx - rx, cy - ry, cz - rz, cx + rx, cy + ry, cz + rz))


def box(center=(0, 0, 0), half=(1, 1, 1), rounding=0.0):
    cx, cy, cz = center; hx, hy, hz = half
    def ev(X, Y, Z):
        qx = np.abs(X - cx) - hx + rounding
        qy = np.abs(Y - cy) - hy + rounding
        qz = np.abs(Z - cz) - hz + rounding
        ox, oy, oz = np.maximum(qx, 0.0), np.maximum(qy, 0.0), np.maximum(qz, 0.0)
        return (np.sqrt(ox * ox + oy * oy + oz * oz)
                + np.minimum(np.maximum(qx, np.maximum(qy, qz)), 0.0) - rounding)
    return Field(ev, (cx - hx, cy - hy, cz - hz, cx + hx, cy + hy, cz + hz))


def superellipsoid(center=(0, 0, 0), radii=(1, 1, 1), e=2.5):
    """Rounded-box family via an L^e norm (e=2 ellipsoid, e->inf box). Good for
    flat-but-soft palm/heel masses. Approximate distance; blend it, don't subtract."""
    cx, cy, cz = center; rx, ry, rz = radii; inv = 1.0 / e
    scale = min(rx, ry, rz)
    def ev(X, Y, Z):
        ax = np.abs((X - cx) / rx); ay = np.abs((Y - cy) / ry); az = np.abs((Z - cz) / rz)
        return ((ax ** e + ay ** e + az ** e) ** inv - 1.0) * scale
    return Field(ev, (cx - rx, cy - ry, cz - rz, cx + rx, cy + ry, cz + rz))


def plane(point=(0, 0, 0), normal=(0, 0, 1)):
    px, py, pz = point; nx, ny, nz = normal
    nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nx, ny, nz = nx / nl, ny / nl, nz / nl
    def ev(X, Y, Z):
        return (X - px) * nx + (Y - py) * ny + (Z - pz) * nz
    return Field(ev, None)


# ---- bone helpers ---------------------------------------------------------
def _basis(a, b):
    ax, ay, az = a; bx, by, bz = b
    ux, uy, uz = bx - ax, by - ay, bz - az
    L = math.sqrt(ux * ux + uy * uy + uz * uz) or 1e-9
    ux, uy, uz = ux / L, uy / L, uz / L
    rx, ry, rz = (0.0, 0.0, 1.0)
    if abs(uz) > 0.9:
        rx, ry, rz = (1.0, 0.0, 0.0)
    vx, vy, vz = uy * rz - uz * ry, uz * rx - ux * rz, ux * ry - uy * rx
    vl = math.sqrt(vx * vx + vy * vy + vz * vz) or 1e-9
    vx, vy, vz = vx / vl, vy / vl, vz / vl
    wx, wy, wz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return (ux, uy, uz), (vx, vy, vz), (wx, wy, wz), L


def _along(a, u, t):
    return (a[0] + u[0] * t, a[1] + u[1] * t, a[2] + u[2] * t)


def _off(p, v, s, w, t):
    return (p[0] + v[0] * s + w[0] * t, p[1] + v[1] * s + w[1] * t, p[2] + v[2] * s + w[2] * t)


def flared_bone(a, b, shaft=2.2, base=3.6, head=3.4, condyle_split=0.5,
                groove=0.4, base_concavity=0.0, k=0.7, head_lift=0.0):
    """An anatomically flared long bone from a (proximal/base) to b (distal/head):
    a pinched cylindrical SHAFT, a flared BASE, and a flared bicondylar HEAD (two
    rounded condyles with a shallow trochlear groove). This is THE primitive that
    makes SDF bones read as real bone instead of tapered sticks.

    condyle_split: how far the two head condyles separate (0 = single ball).
    groove: depth of the median notch between condyles. base_concavity: depth of
    the articular cup cut into the base face. k: fillet tying the parts into one.
    """
    u, v, w, L = _basis(a, b)
    base_c = _along(a, u, base * 0.45)
    head_c = _along(b, u, -head * 0.45)
    if head_lift:
        head_c = (head_c[0] + w[0] * head_lift, head_c[1] + w[1] * head_lift,
                  head_c[2] + w[2] * head_lift)
    mid = _along(a, u, L * 0.5)
    parts = [
        round_cone(base_c, mid, shaft * 1.18, shaft),
        round_cone(mid, head_c, shaft, shaft * 1.12),
        sphere(base_c, base * 0.82),
        sphere(_off(base_c, v, base * 0.45, w, 0.0), base * 0.62),
        sphere(_off(base_c, v, -base * 0.45, w, 0.0), base * 0.62),
        sphere(_off(head_c, v, head * condyle_split, w, head * 0.10), head * 0.74),
        sphere(_off(head_c, v, -head * condyle_split, w, head * 0.10), head * 0.74),
        sphere(_off(head_c, w, -head * 0.18, v, 0.0), head * 0.66),
    ]
    bone = blend(parts, k)
    if groove > 0:
        bone = smooth_subtract(bone, sphere(_off(head_c, u, head * 0.95, w, head * 0.55),
                                            head * 0.62), k=0.5)
    if base_concavity > 0:
        R = base * 2.4
        bone = smooth_subtract(bone, sphere(_along(a, u, -(R - base_concavity)), R), k=0.6)
    return bone


def _catmull_rom(points, samples_per_seg=10):
    P = np.asarray(points, float)
    if len(P) == 2:
        ts = np.linspace(0, 1, samples_per_seg + 1)[:, None]
        return P[0][None] * (1 - ts) + P[1][None] * ts
    ext = np.vstack([P[0] + (P[0] - P[1]), P, P[-1] + (P[-1] - P[-2])])
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for t in np.linspace(0, 1, samples_per_seg, endpoint=False):
            t2, t3 = t * t, t * t * t
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t +
                              (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 +
                              (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    out.append(P[-1])
    return np.asarray(out)


def path_bone(points, radii, samples_per_seg=10):
    """A bone (or any tube) whose shaft follows a smooth curve through `points`,
    with per-point `radii` interpolated along it. Fingers, ribs, horns curve
    naturally instead of being dead-straight sticks."""
    C = _catmull_rom(points, samples_per_seg)
    P = np.asarray(points, float)
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    cum = np.concatenate([[0], np.cumsum(seg)]); cum /= (cum[-1] or 1.0)
    Cseg = np.linalg.norm(np.diff(C, axis=0), axis=1)
    Ccum = np.concatenate([[0], np.cumsum(Cseg)]); Ccum /= (Ccum[-1] or 1.0)
    R = np.interp(Ccum, cum, np.asarray(radii, float))
    A = C[:-1]; B = C[1:]; AB = B - A
    L2 = np.maximum((AB * AB).sum(1), 1e-9)
    Ra, Rb = R[:-1], R[1:]
    def ev(X, Y, Z):
        Pq = np.stack([X, Y, Z], axis=-1)
        PA = Pq[:, None, :] - A[None, :, :]
        h = np.clip((PA * AB[None]).sum(-1) / L2[None], 0.0, 1.0)
        closest = PA - AB[None] * h[..., None]
        d = np.sqrt((closest * closest).sum(-1))
        r = Ra[None] + (Rb - Ra)[None] * h
        return (d - r).min(axis=1)
    rmax = float(R.max())
    return Field(ev, (float(C[:, 0].min()) - rmax, float(C[:, 1].min()) - rmax,
                      float(C[:, 2].min()) - rmax, float(C[:, 0].max()) + rmax,
                      float(C[:, 1].max()) + rmax, float(C[:, 2].max()) + rmax))


# ===========================================================================
# Operators
# ===========================================================================
def union(*fs):
    fs = list(fs)
    def ev(X, Y, Z):
        out = fs[0].eval(X, Y, Z)
        for g in fs[1:]:
            out = np.minimum(out, g.eval(X, Y, Z))
        return out
    return Field(ev, _union_aabb([f.aabb for f in fs]))


def _intersect_aabb(boxes):
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    a = np.array(boxes, float)
    lo = a[:, :3].max(axis=0)
    hi = a[:, 3:].min(axis=0)
    if np.any(hi <= lo):
        return None
    return (float(lo[0]), float(lo[1]), float(lo[2]),
            float(hi[0]), float(hi[1]), float(hi[2]))


def intersection(*fs):
    fs = list(fs)
    def ev(X, Y, Z):
        out = fs[0].eval(X, Y, Z)
        for g in fs[1:]:
            out = np.maximum(out, g.eval(X, Y, Z))
        return out
    # the intersection lives inside the overlap of the operands' boxes -> cull to it
    return Field(ev, _intersect_aabb([f.aabb for f in fs]))


def subtract(a, b):
    return Field(lambda X, Y, Z: np.maximum(a.eval(X, Y, Z), -b.eval(X, Y, Z)), a.aabb)


def smooth_union(a, b, k=2.0):
    def ev(X, Y, Z):
        da, db = a.eval(X, Y, Z), b.eval(X, Y, Z)
        h = np.clip(0.5 + 0.5 * (db - da) / k, 0.0, 1.0)
        return db * (1 - h) + da * h - k * h * (1 - h)
    return Field(ev, _union_aabb([a.aabb, b.aabb], pad=k))


def smooth_subtract(a, b, k=2.0):
    def ev(X, Y, Z):
        da, db = a.eval(X, Y, Z), b.eval(X, Y, Z)
        h = np.clip(0.5 - 0.5 * (db + da) / k, 0.0, 1.0)
        return da * (1 - h) + (-db) * h + k * h * (1 - h)
    return Field(ev, a.aabb)


def smooth_union_exp(a, b, k=2.0):
    """Exponential smooth-min: a rounder, more 'inflated' blend than the
    polynomial smin. Good for fleshy continuous transitions (palm web, wrist)."""
    def ev(X, Y, Z):
        da, db = a.eval(X, Y, Z), b.eval(X, Y, Z)
        m = np.minimum(da, db)
        return m - k * np.log(np.exp((m - da) / k) + np.exp((m - db) / k))
    return Field(ev, _union_aabb([a.aabb, b.aabb], pad=k))


def chamfer_union(a, b, k=1.0):
    """A 45-degree chamfered union (flat bevel at the seam, not a round fillet)."""
    def ev(X, Y, Z):
        da, db = a.eval(X, Y, Z), b.eval(X, Y, Z)
        return np.minimum(np.minimum(da, db), (da + db - k) * 0.70710678)
    return Field(ev, _union_aabb([a.aabb, b.aabb], pad=k))


def blend(fs, k=2.0, op=smooth_union):
    """Smooth-union a list of Fields with a common fillet radius. Marks children
    so mesh() can cull each by its bounding box for speed."""
    fs = list(fs)
    out = fs[0]
    for g in fs[1:]:
        out = op(out, g, k)
    out._children = fs
    out._blend_k = k
    out._blend_op = op
    return out


# ===========================================================================
# Surface texture: value / ridge / cellular(Worley) noise (vectorized)
# ===========================================================================
def _hash3(I, J, K, seed):
    n = (I * 374761393 + J * 668265263 + K * 2147483647 + seed * 982451653).astype(np.int64)
    n = (n ^ (n >> 13)) * 1274126177
    n = (n ^ (n >> 16)) & 0x7FFFFFFF
    return n.astype(np.float64) / 0x7FFFFFFF * 2.0 - 1.0


def _vnoise(X, Y, Z, seed):
    I = np.floor(X).astype(np.int64); J = np.floor(Y).astype(np.int64); K = np.floor(Z).astype(np.int64)
    fx, fy, fz = X - I, Y - J, Z - K
    ux = fx * fx * (3 - 2 * fx); uy = fy * fy * (3 - 2 * fy); uz = fz * fz * (3 - 2 * fz)
    def h(di, dj, dk):
        return _hash3(I + di, J + dj, K + dk, seed)
    def lp(a, b, t):
        return a + (b - a) * t
    x00 = lp(h(0, 0, 0), h(1, 0, 0), ux); x10 = lp(h(0, 1, 0), h(1, 1, 0), ux)
    x01 = lp(h(0, 0, 1), h(1, 0, 1), ux); x11 = lp(h(0, 1, 1), h(1, 1, 1), ux)
    return lp(lp(x00, x10, uy), lp(x01, x11, uy), uz)


def _fbm(X, Y, Z, octaves, seed, ridge=False):
    total = np.zeros_like(X); amp = 1.0; f = 1.0; norm = 0.0
    for o in range(octaves):
        n = _vnoise(X * f, Y * f, Z * f, seed + o)
        if ridge:
            n = 1.0 - np.abs(n); n = n * n
        total += amp * n; norm += amp; amp *= 0.5; f *= 2.0
    return total / (norm or 1.0)


def _worley(X, Y, Z, seed):
    I = np.floor(X).astype(np.int64); J = np.floor(Y).astype(np.int64); K = np.floor(Z).astype(np.int64)
    best = np.full(X.shape, 1e9)
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for dk in (-1, 0, 1):
                ci, cj, ck = I + di, J + dj, K + dk
                px = ci + (_hash3(ci, cj, ck, seed) * 0.5 + 0.5)
                py = cj + (_hash3(ci, cj, ck, seed + 7) * 0.5 + 0.5)
                pz = ck + (_hash3(ci, cj, ck, seed + 13) * 0.5 + 0.5)
                best = np.minimum(best, (X - px) ** 2 + (Y - py) ** 2 + (Z - pz) ** 2)
    return np.sqrt(best)


def displace(f, amp=0.5, freq=0.15, octaves=2, seed=0, kind="fbm"):
    """Push the surface by noise. kind: 'fbm' (broad bumps), 'ridge' (sharp bone
    crests/striations), 'worley' (cellular pitting / foramina). Keep amp ~0.2-0.5mm
    and features >~0.4mm so it survives FDM printing."""
    def ev(X, Y, Z):
        base = f.eval(X, Y, Z)
        if kind == "worley":
            n = _worley(X * freq, Y * freq, Z * freq, seed) - 0.6
        elif kind == "ridge":
            n = _fbm(X * freq, Y * freq, Z * freq, octaves, seed, ridge=True) - 0.5
        else:
            n = _fbm(X * freq, Y * freq, Z * freq, octaves, seed)
        return base - amp * n
    box = None
    if f.aabb is not None:
        x0, y0, z0, x1, y1, z1 = f.aabb; p = abs(amp) + 0.5
        box = (x0 - p, y0 - p, z0 - p, x1 + p, y1 + p, z1 + p)
    return Field(ev, box)


# ===========================================================================
# Domain transforms
# ===========================================================================
def translate(f, dx=0, dy=0, dz=0):
    box = None
    if f.aabb:
        x0, y0, z0, x1, y1, z1 = f.aabb
        box = (x0 + dx, y0 + dy, z0 + dz, x1 + dx, y1 + dy, z1 + dz)
    return Field(lambda X, Y, Z: f.eval(X - dx, Y - dy, Z - dz), box)


def scale(f, s=1.0):
    return Field(lambda X, Y, Z: f.eval(X / s, Y / s, Z / s) * s,
                 None if not f.aabb else tuple(c * s for c in f.aabb))


def rotate(f, axis="z", degrees=0.0):
    a = math.radians(degrees); ca, sa = math.cos(a), math.sin(a)
    def ev(X, Y, Z):
        if axis == "x":
            Y, Z = ca * Y + sa * Z, -sa * Y + ca * Z
        elif axis == "y":
            X, Z = ca * X - sa * Z, sa * X + ca * Z
        else:
            X, Y = ca * X + sa * Y, -sa * X + ca * Y
        return f.eval(X, Y, Z)
    return Field(ev, None)  # rotated AABB not tracked (mesh falls back to full grid)


def mirror(f, axis="x"):
    if axis == "x":
        return Field(lambda X, Y, Z: f.eval(np.abs(X), Y, Z), None)
    if axis == "y":
        return Field(lambda X, Y, Z: f.eval(X, np.abs(Y), Z), None)
    return Field(lambda X, Y, Z: f.eval(X, Y, np.abs(Z)), None)


def round(f, r=1.0):
    box = None
    if f.aabb:
        x0, y0, z0, x1, y1, z1 = f.aabb
        box = (x0 - r, y0 - r, z0 - r, x1 + r, y1 + r, z1 + r)
    return Field(lambda X, Y, Z: f.eval(X, Y, Z) - r, box)


def shell(f, thickness=1.0):
    return Field(lambda X, Y, Z: np.abs(f.eval(X, Y, Z)) - thickness, f.aabb)


# ===========================================================================
# Fast mesher: sample-once (AABB culling) -> grid -> level_set trilinear callback
# ===========================================================================
def _sample_grid(f, bounds, h):
    x0, y0, z0, x1, y1, z1 = bounds
    nx = max(2, int(math.ceil((x1 - x0) / h)) + 1)
    ny = max(2, int(math.ceil((y1 - y0) / h)) + 1)
    nz = max(2, int(math.ceil((z1 - z0) / h)) + 1)
    xs = np.linspace(x0, x1, nx); ys = np.linspace(y0, y1, ny); zs = np.linspace(z0, z1, nz)
    sx = (x1 - x0) / (nx - 1); sy = (y1 - y0) / (ny - 1); sz = (z1 - z0) / (nz - 1)
    children = getattr(f, "_children", None)
    if not children:
        grid = np.empty((nx, ny, nz), np.float32)
        Y, Z = np.meshgrid(ys, zs, indexing="ij")
        Yf, Zf = Y.ravel(), Z.ravel()
        for ix, xv in enumerate(xs):
            grid[ix] = f.eval(np.full(Yf.shape, xv), Yf, Zf).reshape(ny, nz).astype(np.float32)
        return grid, (x0, y0, z0), (sx, sy, sz)
    k = getattr(f, "_blend_k", 2.0)
    grid = np.full((nx, ny, nz), 1e6, np.float32)
    for child in children:
        ab = child.aabb if child.aabb is not None else bounds
        ax0, ay0, az0, ax1, ay1, az1 = ab
        pad = k + 1.0
        ix0 = max(0, int((ax0 - pad - x0) / sx)); ix1 = min(nx, int((ax1 + pad - x0) / sx) + 2)
        iy0 = max(0, int((ay0 - pad - y0) / sy)); iy1 = min(ny, int((ay1 + pad - y0) / sy) + 2)
        iz0 = max(0, int((az0 - pad - z0) / sz)); iz1 = min(nz, int((az1 + pad - z0) / sz) + 2)
        if ix0 >= ix1 or iy0 >= iy1 or iz0 >= iz1:
            continue
        Xs, Ys, Zs = np.meshgrid(xs[ix0:ix1], ys[iy0:iy1], zs[iz0:iz1], indexing="ij")
        d = child.eval(Xs.ravel(), Ys.ravel(), Zs.ravel()).reshape(Xs.shape).astype(np.float32)
        sub = grid[ix0:ix1, iy0:iy1, iz0:iz1]
        hh = np.clip(0.5 + 0.5 * (d - sub) / k, 0.0, 1.0)
        grid[ix0:ix1, iy0:iy1, iz0:iz1] = d * (1 - hh) + sub * hh - k * hh * (1 - hh)
    return grid, (x0, y0, z0), (sx, sy, sz)


def mesh(f, bounds, detail=0.8, name="sdf", supersample=1.0):
    """Mesh a Field (or a plain scalar SDF callable) into a watertight Mesh via
    manifold3d marching tetrahedra, fed a cheap trilinear lookup into a grid that
    is sampled ONCE (with bounding-box culling). detail = output edge length (mm).
    supersample<1 samples the grid finer than the mesh for crisper texture."""
    if not _OK:
        raise ImportError("sdf meshing needs manifold3d + numpy (pip install manifold3d)")
    if not isinstance(f, Field):                 # accept a legacy scalar SDF callable
        scalar = f
        f = Field(lambda X, Y, Z: np.vectorize(scalar)(X, Y, Z))
    grid, origin, spacing = _sample_grid(f, bounds, detail * supersample)
    ox, oy, oz = origin; sx, sy, sz = spacing; nx, ny, nz = grid.shape
    G = grid

    def cb(x, y, z):
        gx = (x - ox) / sx; gy = (y - oy) / sy; gz = (z - oz) / sz
        i = min(max(int(gx), 0), nx - 2); j = min(max(int(gy), 0), ny - 2); k = min(max(int(gz), 0), nz - 2)
        tx = gx - i; ty = gy - j; tz = gz - k
        c000 = G[i, j, k]; c100 = G[i + 1, j, k]; c010 = G[i, j + 1, k]; c110 = G[i + 1, j + 1, k]
        c001 = G[i, j, k + 1]; c101 = G[i + 1, j, k + 1]; c011 = G[i, j + 1, k + 1]; c111 = G[i + 1, j + 1, k + 1]
        x00 = c000 + (c100 - c000) * tx; x10 = c010 + (c110 - c010) * tx
        x01 = c001 + (c101 - c001) * tx; x11 = c011 + (c111 - c011) * tx
        y0v = x00 + (x10 - x00) * ty; y1v = x01 + (x11 - x01) * ty
        return -(y0v + (y1v - y0v) * tz)

    man = _m3d.Manifold.level_set(cb, list(bounds), detail)
    mm = man.to_mesh()
    verts = [tuple(map(float, v[:3])) for v in mm.vert_properties]
    faces = [tuple(map(int, t)) for t in mm.tri_verts]
    return Mesh(verts, faces, name).weld()
