"""Tiny offscreen previewer: rasterize a mesh to a PNG so you can SEE a part
(isometric, flat-shaded, z-buffered) without opening a slicer. Needs numpy + PIL,
both already present. Not a beauty renderer; a fast "does this look right" check.
"""

from __future__ import annotations

import numpy as np
from PIL import Image

from .mesh import Mesh


def render(mesh, path, size=900, azim=35.0, elev=25.0,
           bg=(248, 248, 250), base=(0.62, 0.66, 0.74)):
    """Render a mesh (or a list of meshes, for an assembly/fit check) to a PNG.

    `size` may be an int (square) or a (width, height) tuple. A list of meshes is
    merged and rendered together, so you can preview how parts fit before printing.
    """
    if isinstance(mesh, (list, tuple)):
        if not mesh:
            raise ValueError("render() got an empty list of meshes")
        combined = mesh[0]
        for extra in mesh[1:]:
            combined = combined.merged(extra)
        mesh = combined
    if isinstance(size, (list, tuple)):
        W, H = int(size[0]), int(size[1])
    else:
        W = H = int(size)
    V = np.asarray(mesh.vertices, dtype=np.float64)
    F = np.asarray(mesh.faces, dtype=np.int64)
    if len(V) == 0 or len(F) == 0:
        raise ValueError(
            "render(): mesh has no triangles. If this came from a CSG/section cut, "
            "the result may be empty or too thin to have surface area."
        )

    # center, then rotate into a 3/4 view (azimuth about Z, elevation about X)
    V = V - V.mean(axis=0)
    az, el = np.radians(azim), np.radians(elev)
    Rz = np.array([[np.cos(az), -np.sin(az), 0], [np.sin(az), np.cos(az), 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, np.cos(el), -np.sin(el)], [0, np.sin(el), np.cos(el)]])
    with np.errstate(all="ignore"):   # silence spurious macOS-BLAS matmul warnings
        P = V @ Rz.T @ Rx.T

    tri = P[F]                                  # (n,3,3)
    # flat-shade by face normal vs a fixed light
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = n / np.where(ln == 0, 1, ln)
    light = np.array([0.3, 0.4, 0.85]); light = light / np.linalg.norm(light)
    with np.errstate(all="ignore"):
        shade = np.clip(0.25 + 0.75 * (n @ light), 0.12, 1.0)

    # orthographic screen mapping with margin
    xy = tri[:, :, :2].reshape(-1, 2)
    lo, hi = xy.min(axis=0), xy.max(axis=0)
    span = (hi - lo).max() or 1.0
    m = min(W, H) * 0.08
    sc = (min(W, H) - 2 * m) / span
    cx, cy = (lo + hi) / 2.0

    def to_px(p):
        x = W / 2.0 + (p[:, 0] - cx) * sc
        y = H / 2.0 - (p[:, 1] - cy) * sc          # flip Y for image space
        return np.stack([x, y], axis=1)

    img = np.zeros((H, W, 3), dtype=np.float64)
    img[:] = np.array(bg) / 255.0
    zbuf = np.full((H, W), -1e9)
    base = np.array(base)

    # paint back-to-front-ish by depth as a cheap fallback, but use z-buffer too
    depth = tri[:, :, 2].mean(axis=1)
    order = np.argsort(depth)                    # far first
    for fi in order:
        t = tri[fi]
        sp = to_px(t)
        z = t[:, 2]
        minx, miny = np.floor(sp.min(axis=0)).astype(int)
        maxx, maxy = np.ceil(sp.max(axis=0)).astype(int)
        minx, miny = max(minx, 0), max(miny, 0)
        maxx, maxy = min(maxx, W - 1), min(maxy, H - 1)
        if maxx <= minx or maxy <= miny:
            continue
        xs, ys = np.meshgrid(np.arange(minx, maxx + 1), np.arange(miny, maxy + 1))
        px = np.stack([xs.ravel(), ys.ravel()], axis=1).astype(np.float64)
        (x0, y0), (x1, y1), (x2, y2) = sp
        d = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(d) < 1e-9:
            continue
        a = ((y1 - y2) * (px[:, 0] - x2) + (x2 - x1) * (px[:, 1] - y2)) / d
        b = ((y2 - y0) * (px[:, 0] - x2) + (x0 - x2) * (px[:, 1] - y2)) / d
        c = 1 - a - b
        inside = (a >= -1e-4) & (b >= -1e-4) & (c >= -1e-4)
        if not inside.any():
            continue
        pa, pb, pc = px[inside], None, None
        zi = a[inside] * z[0] + b[inside] * z[1] + c[inside] * z[2]
        xi = pa[:, 0].astype(int); yi = pa[:, 1].astype(int)
        keep = zi > zbuf[yi, xi]
        yi, xi, zi = yi[keep], xi[keep], zi[keep]
        zbuf[yi, xi] = zi
        img[yi, xi] = base * shade[fi]

    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(path)
    return path
