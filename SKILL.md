---
name: bambu-labs
description: >-
  Turn the terminal into a parametric 3D modeling tool that produces print-ready
  .3mf files for Bambu Studio (and any 3MF slicer). Use this whenever Nate wants
  to create, edit, inspect, measure, fix, or convert a 3D model or print file:
  generating shapes (box, cylinder, cone, pyramid, tube, sphere, prism, torus),
  building real parts (brackets, plates with bolt holes, enclosures, stands,
  mounts, adapters, spacers, jigs), boolean operations (union/difference/
  intersection), extruding or revolving 2D profiles, swapping geometry into an
  existing .3mf while keeping its print settings, validating that a mesh is
  watertight/manifold before printing, converting between .3mf and .stl, or
  unpacking/repacking a .3mf to hand-edit it. Trigger on ".3mf", "3mf", "STL",
  "Bambu", "Bambu Studio", "Bambu Labs", "print this", "model a ...", "make a
  bracket/mount/holder/stand/enclosure/spacer", "add holes", "cut a pocket",
  "is this printable", "fix this mesh", "guitar mount", or any request that ends
  in a thing to 3D print. Prefer this skill over writing ad-hoc STL/geometry code.
---

# Bambu Labs: terminal 3D modeling for Bambu Studio

This skill makes you a competent CAD-in-the-terminal tool. You model with a small
Python library (`b3d`), validate that the result will actually print, and write a
`.3mf` that Nate opens directly in Bambu Studio.

## Mental model (read once)

A `.3mf` is just a **ZIP** using Microsoft's OPC packaging (same family as
`.docx`). Inside:

- `3D/3dmodel.model` — XML listing each object's `<vertices>` and `<triangles>`,
  plus a `<build>` that places objects on the plate via a transform.
- `Metadata/*.config` — Bambu's print settings (profile, filament, plate). These
  are **not** geometry; they ride along.
- `[Content_Types].xml`, `_rels/.rels` — OPC plumbing.

Geometry is plain text: a list of `(x,y,z)` vertices in **millimeters** and a list
of triangles indexing them. That's the whole secret. Everything this skill does is
generating good triangles and packing them correctly.

Two ways to deliver a model, and choosing right matters:

| Strategy | Use when | Function |
|---|---|---|
| **From scratch** | New shape; Nate will pick the print profile in Bambu | `threemf.write_simple` |
| **Template swap** | You have an existing `.3mf` with a dialed-in profile and just want a different shape in it | `threemf.swap_into` |

The swap trick is how `cube.3mf` became `pyramid.3mf` with byte-identical print
settings: keep the container, replace only the mesh.

## The toolkit

Location (relative to this skill): `scripts/`

- `scripts/b3d/` — the library: `mesh`, `primitives`, `extrude`, `csg`, `sdf`,
  `text`, `fasteners`, `render`, `threemf`.
- `scripts/bambu3d.py` — CLI for routine one-shot operations.
- `scripts/selftest.py` — regression suite; run it after editing the toolkit.

**Invoke the library from a short Python script** for anything parametric or
compositional (this is the main path — you are writing CAD, so write code):

```python
import sys; sys.path.insert(0, "<skill>/scripts")
from b3d import primitives as P, extrude as E, csg, threemf as T

body = P.box(60, 40, 12)                                   # mm
holes = [P.cylinder(radius=2.5, height=20, segments=48)    # M5 clearance
            .translated(x, y, -1) for x, y in [(-22,-13),(22,-13),(22,13),(-22,13)]]
part = csg.difference(body, *holes)                        # drill 4 corners
print(part.validate()["print_ready"])                      # gate before writing
T.write_simple(part, "plate.3mf", printer="x1c", title="Mounting Plate")
```

**Use the CLI** for quick primitives, inspection, conversion:

```bash
python3 scripts/bambu3d.py make cylinder radius=10 height=25 -o cup.3mf --printer x1c
python3 scripts/bambu3d.py make rounded_box x=60 y=40 z=10 radius=5 -o case.3mf
python3 scripts/bambu3d.py text "NATE" --size 15 --height 4 -o sign.3mf --printer x1c
python3 scripts/bambu3d.py inspect model.3mf      # stats + health
python3 scripts/bambu3d.py render model.3mf preview.png  # see it without a slicer
python3 scripts/bambu3d.py validate model.stl     # exit 0 if print-ready
python3 scripts/bambu3d.py swap template.3mf new.stl -o out.3mf --name Widget
python3 scripts/bambu3d.py stl model.3mf model.stl
python3 scripts/bambu3d.py unpack model.3mf ./dir  # hand-edit, then `pack`
```

See `references/toolkit-api.md` for the full API and a parametric-part cookbook.

## Workflow (follow this every time)

1. **Understand the part.** Dimensions in mm, what it mates with, wall thickness,
   hole sizes (leave clearance: ~0.2 mm for press-fit, ~0.4-0.5 mm for bolts).
   If a critical dimension is missing and you can't pick a sane default, ask.
2. **Model it in a script** under `scripts/` or a scratch dir. Compose primitives
   with transforms and CSG; extrude/revolve 2D profiles for custom cross-sections.
3. **Validate before you write.** Call `mesh.validate()` and require
   `print_ready` (and ideally strict `ok`). Never hand Nate a file you haven't
   checked. See "Validation" below.
4. **Write the `.3mf`.** `write_simple` for new, `swap_into` to inherit a profile.
   Pick the right `printer=` so it lands centered on the correct bed.
5. **Deliver the file** with the SendUserFile tool (it's the artifact, surface it),
   and state the real dimensions, volume, and health in one or two lines. Note any
   caveat (e.g. "thumbnails regenerate on slice", "overhang at 60° may need
   support"). For anything visual, also `b3d.render` (or `bambu3d.py render`) a
   preview PNG and send it — Nate works visually and a slicer screenshot isn't
   always handy.

## Validation (this is what separates a toy from a tool)

`mesh.validate()` returns a report. The fields that matter:

- `ok` — **strictly** manifold: watertight, consistent winding, outward normals,
  no degenerate faces. Primitives, extrudes, revolves, and manifold3d-backed
  booleans hit this.
- `print_ready` — a closed solid with positive volume and no *genuine* gaps. It
  tolerates T-junctions (cut-face artifacts that Bambu auto-repairs on import,
  shown as `edges_fixed` in `model_settings.config`). This is the real bar for
  "will it slice."
- `issues` / `print_issues` — human-readable problems. A real open boundary
  ("genuine open edges") means an actual hole in the surface: do not ship it; fix
  with `mesh.fix_winding()`, `mesh.weld()`, or rethink the construction.

Downloaded/scanned models (like Nate's guitar mounts) often report defects — that's
the model, not the toolkit. Bambu repairs minor ones; flag major ones to Nate.

## Robust booleans need manifold3d

CSG (union/difference/intersection) and holes use `manifold3d` when installed,
which is guaranteed-manifold and fast. Without it, the pure-Python BSP fallback
still produces closed, slicer-repairable solids (`print_ready`, with T-junctions),
just not strictly manifold. Check with `csg.backend_name()`. If it reports
`pure-python-bsp` and Nate is doing serious boolean work, offer:

```bash
pip3 install --user manifold3d
```

It is already installed in this environment.

## Coordinates, units, plates

- Millimeters, right-handed, **Z up**. Triangles wound CCW seen from outside.
- Primitives are centered on the XY origin with their **base on z=0** (rests on
  the plate). `write_simple` then centers them on the chosen bed.
- Printers and bed sizes: `x1c`/`x1`/`p1s`/`p1p`/`a1` = 256×256, `a1mini` =
  180×180, `h2d` = 350×320, `generic` = 256×256. Pass via `printer=`.

## Organic / sculpted form (the right tool for non-boxy shapes)

Primitives + booleans only make mechanical, hard-seamed shapes. For anything
organic — a hand, a bone, a creature, a smooth flowing handle — use **`b3d.sdf`**
(signed distance fields). You define the form as distance functions and blend them
with `smooth_union` so parts flow into each other like anatomy instead of meeting
at a boolean edge; `displace` adds surface texture (bone pitting, wrinkles); then
`sdf.mesh(f, bounds, detail)` meshes it watertight via manifold3d marching
tetrahedra. This is sculpting in code, and it looks it.

```python
from b3d import sdf as S
finger = S.blend([
    S.round_cone((0,0,0),(0,0,24), 3.2, 2.6),   # tapered bone shaft
    S.round_cone((0,0,24),(0,5,42), 2.8, 2.2),
    S.sphere((0,0,24), 3.6), S.sphere((0,5,42), 2.6),  # knuckle + tip
], k=1.2)                                          # k = blend/fillet radius
finger = S.displace(finger, amp=0.3, freq=0.16)    # bone texture
m = S.mesh(finger, bounds=(-8,-8,-6, 8,12,48), detail=0.8)  # smaller detail = finer
```

For bones specifically, use the built-in **`sdf.flared_bone(a, b, shaft, base,
head, condyle_split, groove)`** — a pinched diaphysis with flared bicondylar
epiphyses. That single primitive is what makes SDF bones read as real bone instead
of balloon-on-a-stick sticks; build every phalanx/metacarpal from it. **`path_bone`**
gives curved shafts. For weathered surface use `displace(..., kind="ridge")` (bone
striations) and `kind="worley"` (foramina/pitting).

The backend is vectorized with bounding-box culling, so meshing is fast: a full
30-bone hand at `detail=0.6` is ~20s (a textured 5-bone test is sub-second).
Iterate at `detail=1.0`, finalize at `0.5-0.7`. The polished skeleton-hand sculpt
in `~/src/me/3d/attempts/hero/hero.py` is the runnable reference (forearm + carpus +
flared bones + grip pose + weathered surface).

## Load-bearing parts

For anything that holds weight (mounts, brackets, hooks, stands), read
`references/engineering.md` first. The short version: the load path must end in a
**steel fastener into a wall stud** (use `fasteners.nut_pocket` / `heatset_boss` /
`countersink`, never printed plastic threads), and **print orientation** is the
dominant strength variable because FDM is weak between layers — orient so bending
tension runs along the layers, not peeling them. Use `mesh.mass()`,
`center_of_mass()`, and `section_area()` to check stress instead of guessing.

## Honest limits (and the roadmap)

- `swap_into` replaces the **first** mesh in a multi-object `.3mf`. For multi-body
  files (some of Nate's guitar mounts have 2-3 objects), unpack and edit the
  specific object model, or rebuild from scratch.
- No exact curved-surface kernel (NURBS/STEP). Curves are tessellated; raise
  `segments` for smoother round parts. Rounded *vertical* edges are easy
  (`rounded_box`); **3D fillets on arbitrary edges** are not supported — overlap
  unioned bodies / use `capsule` joints to soften seams instead.
- **No mesh offset / shell-with-clearance** (`offset_surface`). To fit an insert to
  a scanned organic surface with a gap, the current workaround is `scaled(1.0x,
  about_center=True)` (non-uniform clearance) — imperfect; a true offset is a known
  gap.
- **No sweep-along-path** yet (`extrude.loft` does taper/transition between two
  profiles; `revolve` does axisymmetric). Articulated fingers / curved channels are
  faked with chained `capsule` segments + `sphere` joints.
- **No printable threads** (use clearance + captured nut / heat-set insert from
  `b3d.fasteners`) and **no named-anchor `mate()` assembly system** — align parts
  with explicit transforms and shared constants.
- `write_simple(place=True)` re-centers geometry on the bed, so re-reading the file
  is not your authoring frame (keep the in-memory mesh, or use `place=False`).
- Color/paint, supports, and multi-plate layouts are preserved on swap but not
  generated from scratch.

## References

- `references/3mf-format.md` — the 3MF/OPC format in depth (XML schema, build
  transforms, production extension, the exact files and what each does).
- `references/bambu-container.md` — Bambu's specific files, `model_settings.config`
  anatomy, and the template-swap recipe step by step.
- `references/toolkit-api.md` — full `b3d` API + a cookbook of real parametric
  parts (brackets, enclosures, standoffs, knobs, hooks).
- `references/engineering.md` — load paths, FDM layer orientation, fastener/anchor
  sizing, and material selection for parts that hold weight. Read before any mount.
