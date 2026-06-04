# b3d API reference + parametric-part cookbook

Import once, then compose. Everything is millimeters, Z up, outward-wound.

```python
import sys; sys.path.insert(0, "<skill>/scripts")
from b3d import Mesh
from b3d import primitives as P, extrude as E, csg, threemf as T
```

## Mesh (b3d.mesh.Mesh)

The central type: `Mesh(vertices, faces, name)`. Transforms return **new** meshes
(non-mutating), so you can chain.

| Method | Purpose |
|---|---|
| `translated(dx,dy,dz)` | move |
| `scaled(sx,sy=,sz=,about_center=)` | scale (negative mirrors + fixes winding) |
| `rotated(axis,degrees,about_center=)` | rotate about 'x'/'y'/'z' |
| `transformed(matrix)` | apply a 12- or 16-number affine (replay a 3MF transform) |
| `recentered_xy(cx,cy)` | center XY bbox at (cx,cy) |
| `dropped_to_z(z0=0)` | rest lowest point on z0 (sit on plate) |
| `merged(*others)` | concatenate geometry (no boolean) |
| `weld(tol=1e-6)` | merge coincident verts, drop degenerate/dup faces |
| `fix_winding()` | make winding consistent + outward (flood fill, then volume sign) |
| `validate()` | health report (see below) |
| `bounds() / size() / center() / volume()` | measurements (center() = bbox midpoint) |
| `center_of_mass()` | true volume-weighted centroid (use for balance/load, not center()) |
| `mass(density=1.24)` | grams of solid plastic (PA6-GF≈1.2, PETG≈1.27) |
| `section_area(axis, value)` | cross-section area (mm²) at a plane (robust on re-entrant/textured sections) |
| `mirrored(axis)` | mirror across x/y/z plane, winding auto-fixed (L↔R hand parts) |
| `clean_manifold()` | heal stray non-manifold fin/bowtie edges via a manifold3d round-trip (not self-contact) |
| `save_stl(path)` / `Mesh.load_stl(path)` | STL I/O (binary + ASCII) |
| `model_xml_body()` | the `<mesh>` XML fragment |

`validate()` returns a dict. Gate on it before writing:

```python
r = m.validate()
r["ok"]           # strictly manifold (watertight, consistent, outward)
r["print_ready"]  # closed solid, only T-junctions at worst -> Bambu slices it
r["watertight"], r["outward"], r["volume"]
r["real_boundary_edges"]  # >0 means a GENUINE hole; do not ship
r["t_junction_edges"]     # cut-face artifacts Bambu auto-repairs
r["issues"], r["print_issues"]   # human-readable
```

## Primitives (b3d.primitives)

All return welded, watertight, outward meshes. Centered on XY origin, base on z=0
(unless `center_z=True`, or where noted). `segments` controls roundness.

```python
P.box(x=20, y=20, z=20, center_z=False)
P.cube(size=20)
P.cylinder(radius=10, height=20, segments=64)
P.cone(radius=10, height=20, segments=64)
P.frustum(radius_bottom=12, radius_top=6, height=20, segments=64)   # truncated cone
P.prism(radius=15, height=20, sides=6)            # regular n-gon prism (hex, etc.)
P.pyramid(base=40, height=40, sides=4, base_y=None)  # sides=4: base = edge length
P.tube(radius_outer=12, radius_inner=8, height=20, segments=64)      # pipe / ring
P.sphere(radius=10, segments=48, center_z=True)
P.torus(radius_major=20, radius_minor=6, seg_major=64, seg_minor=32)
P.wedge(x=20, y=20, z=20)                          # ramp
P.rounded_box(x=40, y=30, z=20, radius=4, segments=8)   # rounded vertical edges
P.rounded_rect(w=40, h=30, radius=5, segments=8)        # 2D profile for extrude
P.capsule(radius=6, length=20, radius_top=None)         # bone/limb block; tapered if radius_top set
P.ring_positions(count=6, radius=20)                    # evenly spaced (x,y) on a circle
P.bolt_circle(count=4, circle_radius=20, hole_radius=1.7, depth=20)  # merged hole-cutters
```

## Fasteners (b3d.fasteners)

Standard metric fastener features with real dimensions baked in (M3–M8), so you
stop hand-guessing clearances. Each returns a CUTTER (or boss solid) you combine
with csg; build along +Z and translate into place, extending a hair past the
surface to avoid coplanar artifacts.

```python
from b3d import fasteners as F
part = csg.difference(part, F.clearance_hole("M5", depth=14).translated(x, y, -1))
part = csg.difference(part, F.counterbore("M5", depth=14, head_depth=6).translated(x, y, 6))
part = csg.difference(part, F.countersink("M4", depth=14, angle=90).translated(x, y, 6))
part = csg.difference(part, F.nut_pocket("M6", depth=14).translated(x, y, 6))  # captured steel nut
part = csg.union(part, F.heatset_boss("M5", boss_h=9))   # brass heat-set insert boss
F.METRIC["M5"]   # the dimension table (clear, tap, head_d/h, nut_af/t, insert_d/l, csk_d)
```

For load-bearing parts read `references/engineering.md` — the load path must end in
steel (captured nut / insert / lag into a stud), never printed plastic threads.

## Text / lettering (b3d.text)

Real font outlines (via fontTools), extruded and optionally fused onto a part.
`size` is em size in mm (a capital is ~0.7*size tall). Default font is Arial;
pass `font="/path/to/X.ttf"` for another. All glyphs A-Z a-z 0-9 and punctuation
come out strictly manifold.

```python
from b3d import text as TX
sign = TX.text_mesh("OFFLOAD", height=3, size=12, align="center")   # standalone
plate = P.rounded_box(80, 24, 4, radius=4)
TX.emboss(plate, "NATE", size=11, raise_h=1.2)   # raised letters on top face (union)
TX.deboss(plate, "S/N 0042", size=8, depth=0.8)  # recessed letters (difference)
TX.text_2d("Hi", size=10)                          # -> [(outer, [holes])] polygons
```

Emboss/deboss center the text on the part's top (+Z) face by default. For text on
a side or at an angle, build with `text_mesh`, then `rotated`/`translated` it into
place and `csg.union`/`csg.difference` yourself.

## Organic sculpting with SDFs (b3d.sdf)

For organic/non-mechanical form. An SDF is a callable `f(x,y,z)` returning signed
distance (negative inside). Build with primitives, combine with operators, mesh
with `mesh()`. The killer feature is `smooth_union`: seams become smooth fillets,
so parts flow together like anatomy.

```python
from b3d import sdf as S
# primitives (all return an SDF callable)
S.sphere(center, r)             S.capsule(a, b, r)            # constant-width bone
S.round_cone(a, b, r1, r2)      # TAPERED bone shaft (r1 at a, r2 at b)
S.ellipsoid(center, (rx,ry,rz)) S.box(center, half, rounding) S.plane(point, normal)
# operators (combine/modify -> SDF)
S.union(*f)  S.intersection(*f)  S.subtract(a,b)
S.smooth_union(a,b,k)  S.smooth_subtract(a,b,k)  S.blend([...], k)   # k = fillet radius
S.round(f,r)  S.shell(f,t)  S.displace(f, amp, freq, octaves, seed)  # surface texture
# domain warps
S.translate(f,dx,dy,dz)  S.rotate(f,axis,deg)  S.scale(f,s)  S.mirror(f,axis)
# mesh it (watertight, via manifold3d marching tetrahedra)
m = S.mesh(f, bounds=(xmin,ymin,zmin, xmax,ymax,zmax), detail=0.8)
```

`detail` is target edge length in mm: 1.3 for quick iteration, 0.7–0.8 to finalize.
Cost scales with primitive count × 1/detail³, so keep iteration coarse. Bounds must
enclose the surface with a little margin.

**Worked example — a skeletal finger:**
```python
def finger(mcp, yaw, lengths, pitches):   # pitches = absolute angle +Y->+Z, curls up
    import math
    pts, pos = [mcp], mcp
    for L, p in zip(lengths, pitches):
        d = (math.sin(math.radians(yaw))*math.cos(math.radians(p)),
             math.cos(math.radians(yaw))*math.cos(math.radians(p)),
             math.sin(math.radians(p)))
        pos = (pos[0]+d[0]*L, pos[1]+d[1]*L, pos[2]+d[2]*L); pts.append(pos)
    bones = [S.round_cone(pts[i], pts[i+1], 3.0-0.3*i, 2.7-0.3*i) for i in range(len(pts)-1)]
    joints = [S.sphere(pt, 3.8-0.5*i) for i, pt in enumerate(pts)]
    return S.blend(bones + joints, k=1.1)
```
A full skeleton-hand build lives at `~/src/me/3d/attempts/sdf-sculpt/hand.py`.

## Preview rendering (b3d.render)

```python
from b3d.render import render
render(mesh, "preview.png", size=900, azim=35, elev=25)   # single part
render([base, adapter, cradle], "assembly.png", size=(1200, 800))  # fit check
```

`render` accepts a single mesh or a LIST of meshes (merged for an assembly/fit
preview), and `size` as an int (square) or `(width, height)` tuple.

## Extrude / revolve (b3d.extrude)

Turn 2D profiles into solids. A profile is `[(x,y), ...]` describing a simple
polygon (CCW). This is where custom cross-sections come from.

```python
E.linear_extrude(profile, height=10, holes=None, twist=0, segments=1)
#   holes: list of inner loops to cut (bolt holes, windows). Cut via CSG -> clean.
#   twist: total degrees bottom->top (raise `segments` for smooth twist).
E.revolve(profile, segments=64, angle=360)   # lathe about Z; profile pts (radius, z)
E.loft(profile_bottom, profile_top, height)  # taper/transition between two same-N profiles
E.triangulate(poly)                           # ear-clip a polygon -> index triples
```

Note: `revolve` lathes about the **Z axis**; `rotated()` it onto another axis if
you need the part lying down. `loft` needs both profiles to have the same number
of points in the same winding order (point i ↔ point i).

**Revolve convention:** for a closed *solid* of revolution, the profile's first
and last points must sit on the axis (`radius = 0`). Those endpoints collapse to
the axis and cap the top and bottom; the points between are the silhouette. A
profile that ends off-axis leaves an open seam (validate will flag it).

Example — a hex standoff with a through-hole, and a lathed vase:

```python
import math
hexagon = [(8*math.cos(math.radians(60*i)), 8*math.sin(math.radians(60*i))) for i in range(6)]
hole    = [(2.5*math.cos(math.radians(10*i)), 2.5*math.sin(math.radians(10*i))) for i in range(36)]
standoff = E.linear_extrude(hexagon, 15, holes=[hole])

# (radius, z), endpoints on the axis so it closes into a solid
vase = E.revolve([(0,0),(18,0),(16,6),(8,22),(13,38),(11,40),(0,40)], segments=96)
```

## CSG (b3d.csg)

`union`, `difference`, `intersection`. Variadic: `difference(body, h1, h2, h3)`.
Uses `manifold3d` if installed (strict manifold), else BSP fallback (print_ready).

```python
csg.union(a, b, *rest)
csg.difference(a, b, *rest)        # a minus everything else
csg.intersection(a, b, *rest)
csg.backend_name()                 # "manifold3d" or "pure-python-bsp"
```

## 3MF I/O (b3d.threemf)

```python
T.write_simple(meshes, "out.3mf", printer="x1c", title="Part", place=True)
#   meshes: a Mesh or list. Multiple are auto-arranged in a grid on the plate.
#   GOTCHA: place=True (default) bakes a translate to center the part on the bed,
#   so read_first_mesh() of the written file is NOT in your authoring frame (it's
#   bed-centered, dropped to z=0). Keep your in-memory mesh for further ops, or
#   pass place=False to write in your own coordinates.
T.swap_into("template.3mf", mesh, "out.3mf", fit=True, name="Widget")
#   keep template's print settings; replace geometry; reposition to old part's spot
T.read_first_mesh("any.3mf")       # pull geometry back out as a Mesh
T.unpack("f.3mf", "dir") ; T.pack("dir", "f.3mf")
T.PRINTERS                          # bed sizes + centers
```

## Cookbook: real parametric parts

**Mounting plate with 4 corner holes**
```python
plate = P.box(80, 60, 4)
d = 1.7  # M3 self-tap
holes = [P.cylinder(d, 10, 32).translated(x, y, -1)
         for x in (-32, 32) for y in (-22, 22)]
part = csg.difference(plate, *holes)
```

**L-bracket (two plates + fillet-free corner) with bolt holes**
```python
base = P.box(60, 30, 5)
wall = P.box(5, 30, 35).translated(-27.5, 0, 0).dropped_to_z(0)
bracket = csg.union(base, wall)
bracket = csg.difference(bracket,
    P.cylinder(2.5, 20, 48).translated(15, 0, -1),       # base bolt
    P.cylinder(2.5, 20, 48).rotated('y', 90).translated(-27.5, 0, 25))  # wall bolt
```

**Rounded-rectangle enclosure shell (offset walls)**
```python
def rrect(w, h, r, n=8):
    import math
    pts = []
    for cx, cy, a0 in [(w/2-r, h/2-r, 0), (-w/2+r, h/2-r, 90),
                       (-w/2+r, -h/2+r, 180), (w/2-r, -h/2+r, 270)]:
        for i in range(n+1):
            a = math.radians(a0 + 90*i/n)
            pts.append((cx + r*math.cos(a), cy + r*math.sin(a)))
    return pts
outer = E.linear_extrude(rrect(60, 40, 6), 25)
inner = E.linear_extrude(rrect(56, 36, 4), 23).translated(0, 0, 2)  # 2mm walls+floor
shell = csg.difference(outer, inner)
```

**Knob with knurl-ish flats**
```python
knob = csg.union(P.cylinder(12, 10, 64), P.prism(13, 10, sides=12))  # gripable
knob = csg.difference(knob, P.cylinder(3, 12, 32).translated(0,0,-1))  # D-shaft hole
```

**Wall hook**
```python
back = P.box(20, 4, 40)
arm  = P.cylinder(5, 30, 48).rotated('x', 90).translated(0, -17, 35)
hook = csg.union(back, arm)
hook = csg.difference(hook, P.cylinder(2.2, 10, 32).translated(0, 0, 10),
                            P.cylinder(2.2, 10, 32).translated(0, 0, 30))  # screw holes
```

After building any of these: `print(part.validate()["print_ready"])`, then
`T.write_simple(part, "part.3mf", printer="x1c")`, then deliver the file.
