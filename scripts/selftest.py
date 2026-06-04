#!/usr/bin/env python3
"""Regression self-test for the b3d toolkit. Run after any change:

    python3 scripts/selftest.py

Exits 0 if every primitive, extrude, revolve, boolean, and 3mf roundtrip is
print-ready (and strictly manifold where expected). Prints a one-line summary per
case so a failure is easy to localize.
"""

import math
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from b3d import primitives as P, extrude as E, csg, threemf as T  # noqa: E402
from b3d.mesh import Mesh  # noqa: E402

fails = []


def expect(name, mesh, strict=False):
    r = mesh.validate()
    good = r["ok"] if strict else r["print_ready"]
    tag = "STRICT" if strict else "print"
    status = "ok" if good else "FAIL " + str(r["print_issues"] or r["issues"])
    print(f"  [{tag:6s}] {name:16s} F={len(mesh.faces):6d}  {status}")
    if not good:
        fails.append(name)
    return mesh


print("CSG backend:", csg.backend_name())
print("primitives (strict-manifold expected):")
expect("box", P.box(40, 30, 20), strict=True)
expect("cube", P.cube(20), strict=True)
expect("cylinder", P.cylinder(10, 20, 64), strict=True)
expect("cone", P.cone(10, 20, 48), strict=True)
expect("frustum", P.frustum(12, 6, 20, 48), strict=True)
expect("prism6", P.prism(15, 20, 6), strict=True)
expect("pyramid4", P.pyramid(50, 50, 4), strict=True)
expect("pyramid6", P.pyramid(40, 30, 6), strict=True)
expect("tube", P.tube(12, 8, 20, 64), strict=True)
expect("sphere", P.sphere(10, 48), strict=True)
expect("torus", P.torus(20, 6, 64, 32), strict=True)
expect("wedge", P.wedge(20, 20, 20), strict=True)

print("extrude / revolve:")
star = [( (20 if i % 2 == 0 else 9) * math.cos(math.pi * i / 5),
          (20 if i % 2 == 0 else 9) * math.sin(math.pi * i / 5)) for i in range(10)]
expect("star", E.linear_extrude(star, 8), strict=True)
plate = [(-25, -25), (25, -25), (25, 25), (-25, 25)]
hole = [(5, -5), (5, 5), (-5, 5), (-5, -5)]
expect("plate_hole", E.linear_extrude(plate, 6, holes=[hole]))
expect("twist", E.linear_extrude(plate, 30, twist=90, segments=30), strict=True)
expect("vase", E.revolve([(0, 0), (18, 0), (16, 6), (8, 22), (13, 38), (11, 40), (0, 40)], 96), strict=True)

print("capsule / loft / fasteners / measures:")
expect("capsule", P.capsule(6, 20, radius_top=4), strict=True)
expect("finger union", csg.union(
    P.capsule(5, 15, radius_top=4.2),
    P.sphere(4.5, 24).translated(0, 0, 20),
    P.capsule(4.2, 13, radius_top=3.6).translated(0, 0, 20)))
expect("loft", E.loft([(-15, -10), (15, -10), (15, 10), (-15, 10)],
                      [(-8, -6), (8, -6), (8, 6), (-8, 6)], 20), strict=True)
from b3d import fasteners as Fz  # noqa: E402
expect("counterbore plate", csg.difference(
    P.box(40, 40, 12), Fz.counterbore("M5", depth=14, head_depth=6).translated(0, 0, 6)))
expect("nut pocket plate", csg.difference(
    P.box(40, 40, 12), Fz.nut_pocket("M6", depth=14).translated(0, 0, 6)))
expect("heatset boss", Fz.heatset_boss("M5", boss_h=9), strict=True)
expect("bolt circle", csg.difference(P.box(60, 60, 8),
                                     P.bolt_circle(4, 18, 2.5, 12)))
_b = P.box(40, 20, 10)
assert abs(_b.mass(1.2) - 9.6) < 0.01, "mass wrong"
assert abs(_b.section_area("z", 5) - 800) < 1, "section_area z wrong"
assert abs(_b.section_area("x", 0) - 200) < 4, "section_area non-Z axis wrong"
assert abs(_b.center_of_mass()[2] - 5) < 1e-6, "center_of_mass wrong"
import math as _m
_tube = P.tube(12, 8, 20, 96)  # re-entrant annulus section
assert abs(_tube.section_area("z", 10) - _m.pi * (144 - 64)) < 8, "re-entrant section_area wrong"
# clean_manifold heals a fin (non-manifold edge)
_finny = Mesh([(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10), (5, 5, 5.0001)],
              [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2), (1, 2, 4)], "finny")
assert _finny.clean_manifold().validate()["ok"], "clean_manifold failed to heal fin"
print("  [check ] mass/section_area(+reentrant)/center_of_mass/clean_manifold  ok")

print("rounded + text:")
expect("rounded_box", P.rounded_box(40, 30, 10, radius=5), strict=True)
try:
    from b3d import text as TX
    expect("text OFFLOAD", TX.text_mesh("OFFLOAD", height=3, size=12), strict=True)
    expect("text mixed", TX.text_mesh("Nate 3D-8", height=2, size=10, align="center"), strict=True)
    expect("emboss", TX.emboss(P.rounded_box(80, 24, 4, radius=4), "OFFLOAD", size=11, raise_h=1.2))
    expect("deboss", TX.deboss(P.rounded_box(80, 24, 4, radius=4), "OFFLOAD", size=11, depth=1.0))
except ImportError:
    print("  [skip  ] text (fontTools not installed)")

print("booleans:")
expect("difference", csg.difference(P.box(40, 30, 20), P.cylinder(5, 40, 64).translated(0, 0, -10)))
expect("union", csg.union(P.box(20, 20, 20), P.box(20, 20, 20).translated(10, 10, 10)))
expect("intersection", csg.intersection(P.sphere(14, 32), P.box(20, 20, 20, center_z=True)))

print("sdf sculpting:")
try:
    from b3d import sdf as S
    bone = S.blend([S.round_cone((0, 0, 0), (0, 0, 30), 4, 2.5),
                    S.sphere((0, 0, 0), 5), S.sphere((0, 0, 30), 3)], 2.0)
    hm = S.mesh(bone, (-8, -8, -8, 8, 8, 38), detail=1.2, name="bone")
    expect("sdf bone (smooth-union)", hm, strict=True)
except ImportError:
    print("  [skip  ] sdf (manifold3d not installed)")

print("3mf I/O:")
part = csg.difference(P.box(40, 30, 12), P.cylinder(4, 40, 48).translated(0, 0, -10))
with tempfile.TemporaryDirectory() as d:
    f = os.path.join(d, "p.3mf")
    T.write_simple(part, f, printer="x1c")
    ok_zip = zipfile.is_zipfile(f) and zipfile.ZipFile(f).namelist()[0] == "[Content_Types].xml"
    back = T.read_first_mesh(f)
    ok_rt = back is not None and len(back.faces) == len(part.faces)
    print(f"  [io    ] write_simple+roundtrip   zip={ok_zip} faces_match={ok_rt}")
    if not (ok_zip and ok_rt):
        fails.append("3mf_io")

print()
if fails:
    print("SELFTEST FAILED:", ", ".join(fails))
    sys.exit(1)
print("SELFTEST PASSED")
