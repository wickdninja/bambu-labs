"""3MF container I/O for Bambu Studio.

A .3mf is an OPC (Open Packaging Conventions) ZIP. Two production paths:

1. write_simple(...)  -> build a clean, valid core-3MF from scratch. Geometry
   only; Bambu applies a default print profile on import. Use for brand-new
   models where you'll pick the profile in the slicer.

2. swap_into(template, mesh, out) -> take an EXISTING Bambu .3mf and replace just
   the mesh, preserving every print setting, plate, filament and thumbnail. Use
   when you want your new shape to inherit a dialed-in profile (the trick that
   turned cube.3mf into pyramid.3mf with identical settings).

Plus unpack()/pack() for hand-editing, and read_first_mesh() to pull geometry
back out of any .3mf for inspection or remixing.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile

from .mesh import Mesh, _num

# Bed sizes (mm) and bed-center, keyed by printer. Center = where to drop a part.
PRINTERS = {
    "x1c": {"bed": (256, 256, 256), "center": (128, 128)},
    "x1": {"bed": (256, 256, 256), "center": (128, 128)},
    "p1s": {"bed": (256, 256, 256), "center": (128, 128)},
    "p1p": {"bed": (256, 256, 256), "center": (128, 128)},
    "a1": {"bed": (256, 256, 256), "center": (128, 128)},
    "a1mini": {"bed": (180, 180, 180), "center": (90, 90)},
    "h2d": {"bed": (350, 320, 325), "center": (175, 160)},
    "generic": {"bed": (256, 256, 256), "center": (128, 128)},
}

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    ' <Default Extension="png" ContentType="image/png"/>\n'
    '</Types>\n'
)

DOTRELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    '</Relationships>\n'
)


# ---------------------------------------------------------------------------
# Packing helpers
# ---------------------------------------------------------------------------
def pack(srcdir, out_path):
    """Zip a directory tree into a .3mf, writing [Content_Types].xml first (some
    OPC readers require it as the first archive entry)."""
    files = []
    for root, _, names in os.walk(srcdir):
        for n in names:
            full = os.path.join(root, n)
            arc = os.path.relpath(full, srcdir).replace(os.sep, "/")
            files.append((arc, full))
    files.sort(key=lambda t: (t[0] != "[Content_Types].xml", t[0]))
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, full in files:
            z.write(full, arc)
    return out_path


def unpack(path, dest):
    """Extract a .3mf into dest (created if needed). Returns dest."""
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        z.extractall(dest)
    return dest


# ---------------------------------------------------------------------------
# From-scratch writer
# ---------------------------------------------------------------------------
def _layout(meshes, center, gap=8.0):
    """Place meshes on the plate: single -> centered; many -> tidy grid. Returns
    new meshes translated into world (plate) coordinates, resting on z=0."""
    import math as _m
    cx, cy = center
    placed = []
    if len(meshes) == 1:
        placed.append(meshes[0].recentered_xy(cx, cy).dropped_to_z(0.0))
        return placed
    cols = int(_m.ceil(_m.sqrt(len(meshes))))
    sizes = [m.size() for m in meshes]
    cell = max(max(s[0], s[1]) for s in sizes) + gap
    rows = int(_m.ceil(len(meshes) / cols))
    x0 = cx - (cols - 1) * cell / 2.0
    y0 = cy - (rows - 1) * cell / 2.0
    for i, m in enumerate(meshes):
        r, c = divmod(i, cols)
        placed.append(m.recentered_xy(x0 + c * cell, y0 + r * cell).dropped_to_z(0.0))
    return placed


def write_simple(meshes, out_path, printer="generic", title="b3d model", place=True):
    """Write a minimal valid core-3MF containing one or more meshes. Bambu opens
    it and applies a default profile. Geometry is baked in world coordinates."""
    if isinstance(meshes, Mesh):
        meshes = [meshes]
    pr = PRINTERS.get(printer.lower(), PRINTERS["generic"])
    work = [m.weld() for m in meshes]
    if place:
        work = _layout(work, pr["center"])

    objects = []
    items = []
    for i, m in enumerate(work, start=1):
        objects.append(
            f'  <object id="{i}" type="model">\n'
            f"{m.model_xml_body()}\n"
            f"  </object>"
        )
        items.append(f'   <item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 0 0 0" printable="1"/>')

    model = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        ' <metadata name="Application">b3d</metadata>\n'
        f' <metadata name="Title">{_xml_escape(title)}</metadata>\n'
        ' <resources>\n'
        + "\n".join(objects)
        + "\n </resources>\n <build>\n"
        + "\n".join(items)
        + "\n </build>\n</model>\n"
    )

    tmp = tempfile.mkdtemp(prefix="b3d_")
    try:
        _write(tmp, "[Content_Types].xml", CONTENT_TYPES)
        _write(tmp, "_rels/.rels", DOTRELS)
        _write(tmp, "3D/3dmodel.model", model)
        pack(tmp, out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


# ---------------------------------------------------------------------------
# Template swap (preserve print settings)
# ---------------------------------------------------------------------------
def swap_into(template_path, mesh, out_path, fit=True, name=None):
    """Replace the geometry in an existing Bambu .3mf with `mesh`, keeping all
    print settings/plates/thumbnails. By default the new mesh is fit to where the
    old one sat (same XY center, same base height) so it lands on the plate."""
    tmp = tempfile.mkdtemp(prefix="b3d_swap_")
    try:
        unpack(template_path, tmp)
        model_file = _find_mesh_model(tmp)
        if not model_file:
            raise ValueError("no mesh-bearing .model found in template")
        old_xml = _read(model_file)
        old_mesh = _parse_mesh(old_xml)

        new_mesh = mesh.weld()
        if fit and old_mesh and old_mesh.vertices:
            oc = old_mesh.center()
            olo, _ = old_mesh.bounds()
            new_mesh = new_mesh.recentered_xy(oc[0], oc[1]).dropped_to_z(olo[2])

        new_block = new_mesh.model_xml_body(indent="   ")
        new_xml = re.sub(r"<mesh>.*?</mesh>", new_block.strip(), old_xml, count=1, flags=re.S)
        _write_abs(model_file, new_xml)

        # keep Bambu's face-count bookkeeping honest
        nfaces = len(new_mesh.faces)
        _update_model_settings(tmp, nfaces, name)
        if name:
            _retitle(tmp, name)

        pack(tmp, out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


def read_first_mesh(path):
    """Extract the first mesh found in a .3mf as a Mesh (welded). For inspection
    or remixing an existing model."""
    tmp = tempfile.mkdtemp(prefix="b3d_read_")
    try:
        unpack(path, tmp)
        model_file = _find_mesh_model(tmp)
        if not model_file:
            return None
        return _parse_mesh(_read(model_file))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# internals
# ---------------------------------------------------------------------------
def _find_mesh_model(root):
    """Find the .model file that actually holds vertices. Bambu may split it into
    3D/Objects/object_*.model (production extension); core files inline it."""
    candidates = []
    for dirpath, _, names in os.walk(root):
        for n in names:
            if n.endswith(".model"):
                candidates.append(os.path.join(dirpath, n))
    # prefer files that contain <vertices>
    for c in sorted(candidates, key=lambda p: ("Objects" not in p, p)):
        if "<vertices" in _read(c):
            return c
    return None


def _parse_mesh(xml):
    verts = [
        (float(x), float(y), float(z))
        for x, y, z in re.findall(
            r'<vertex[^>]*x="([^"]+)"[^>]*y="([^"]+)"[^>]*z="([^"]+)"', xml
        )
    ]
    faces = [
        (int(a), int(b), int(c))
        for a, b, c in re.findall(
            r'<triangle[^>]*v1="([^"]+)"[^>]*v2="([^"]+)"[^>]*v3="([^"]+)"', xml
        )
    ]
    return Mesh(verts, faces)


def _update_model_settings(root, nfaces, name):
    path = os.path.join(root, "Metadata", "model_settings.config")
    if not os.path.exists(path):
        return
    xml = _read(path)
    xml = re.sub(r'(face_count=")\d+(")', rf"\g<1>{nfaces}\g<2>", xml)
    if name:
        xml = re.sub(r'(key="name" value=")[^"]*(")', rf"\g<1>{_xml_escape(name)}\g<2>", xml)
    _write_abs(path, xml)


def _retitle(root, name):
    path = os.path.join(root, "3D", "3dmodel.model")
    if not os.path.exists(path):
        return
    xml = _read(path)
    if "<metadata name=\"Title\">" in xml:
        xml = re.sub(r'(<metadata name="Title">).*?(</metadata>)',
                     rf"\g<1>{_xml_escape(name)}\g<2>", xml)
    _write_abs(path, xml)


def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _write(root, rel, text):
    _write_abs(os.path.join(root, rel), text)


def _write_abs(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _read(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()
