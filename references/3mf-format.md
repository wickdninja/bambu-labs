# The 3MF format, in depth

3MF (3D Manufacturing Format) is an XML-based geometry format wrapped in an OPC
ZIP container. This is everything you need to read, write, or hand-edit one.

## Table of contents
- The container (OPC)
- `[Content_Types].xml`
- `_rels/.rels` and per-part rels
- `3D/3dmodel.model` — the model XML
- Mesh: vertices and triangles
- The build section and transforms
- Components and the production extension (multi-file models)
- Units, coordinate system, winding
- Minimal valid 3MF (copy-paste)

## The container (OPC)

A `.3mf` is a ZIP using Open Packaging Conventions. `unzip file.3mf` shows a tree.
Conventions that matter when writing one yourself:

- `[Content_Types].xml` must exist and should be the **first** entry in the
  archive. Some readers are strict about this.
- Paths inside use forward slashes and are referenced from the package root with
  a leading `/` in relationship targets.

## `[Content_Types].xml`

Maps file extensions to MIME types so readers know what each part is.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="png" ContentType="image/png"/>
</Types>
```

The two required defaults are `rels` and `model`. Add `png` if you ship
thumbnails, `gcode` if you ship sliced gcode (Bambu project files do).

## Relationships

`_rels/.rels` declares the package's root relationships — most importantly which
`.model` file is the start part:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1"
   Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
```

Bambu adds thumbnail relationships here too (cover images). When a model is split
across files (production extension), a per-part rels file
`3D/_rels/3dmodel.model.rels` points to the referenced object models.

## `3D/3dmodel.model` — the model XML

Root `<model>` with a unit, language, and namespaces, then `<resources>` (the
objects) and `<build>` (what's placed on the plate).

```xml
<model unit="millimeter" xml:lang="en-US"
       xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <metadata name="Title">My Part</metadata>
 <resources>
  <object id="1" type="model">
   <mesh> ... </mesh>
  </object>
 </resources>
 <build>
  <item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
 </build>
</model>
```

`unit` can be micron/millimeter/centimeter/inch/foot/meter; Bambu uses
millimeter. Object `id`s are integers unique within the file. `type="model"` is a
printable solid (others: `support`, `solidsupport`, `surface`, `other`).

## Mesh: vertices and triangles

```xml
<mesh>
 <vertices>
  <vertex x="-25" y="25" z="25"/>
  <vertex x="25" y="25" z="25"/>
  ...
 </vertices>
 <triangles>
  <triangle v1="0" v2="1" v3="2"/>
  ...
 </triangles>
</mesh>
```

- Vertices are indexed from 0 in document order.
- Each `<triangle>` references three vertex indices. Winding is **counter-
  clockwise as seen from outside the solid**, so the normal `(v1->v2) x (v1->v3)`
  points outward.
- A printable mesh should be **manifold and watertight**: every edge shared by
  exactly two triangles, no gaps, no self-intersections, consistent winding.
  Triangles may also carry per-triangle material/color attributes (`pid`, `p1`)
  via the materials extension — usually absent in plain geometry.

## The build section and transforms

`<build>` lists `<item>`s, each placing one object on the plate. The `transform`
is 12 numbers forming a 3×4 affine matrix in **column-major-ish 3MF order**:

```
"m00 m01 m02  m10 m11 m12  m20 m21 m22  m30 m31 m32"
```

representing

```
| m00 m01 m02 0 |
| m10 m11 m12 0 |
| m20 m21 m22 0 |
| m30 m31 m32 1 |
```

with points as **row vectors**: `p' = p · M`. So:

- The first 9 numbers are the 3×3 linear part (rotation/scale), row by row.
- The **last three numbers `m30 m31 m32` are the translation** (where the object
  lands on the bed).
- Identity + translation is `1 0 0 0 1 0 0 0 1  tx ty tz`.

Example from a real cube placed at bed center of a 256 mm plate, lifted to rest on
z=0: `transform="1 0 0 0 1 0 0 0 1 128 128 25"` (the cube's geometry was centered
at the origin spanning z = -25..25, so +25 puts its base at z=0).

If you bake world coordinates straight into the vertices, use an identity
transform and skip the math. That's what `write_simple` does.

## Components and the production extension (multi-file models)

Large or multi-body files split geometry across several `.model` files using the
**production extension** (`xmlns:p`, `requiredextensions="p"`). The main model
holds a thin component object that references the real mesh in another file:

```xml
<object id="2" p:UUID="..." type="model">
 <components>
  <component p:path="/3D/Objects/object_6.model" objectid="1"
             p:UUID="..." transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
 </components>
</object>
```

`/3D/Objects/object_6.model` is itself a `<model>` whose `<object id="1">` carries
the `<mesh>`. To find the actual geometry in any 3MF, look for the `.model` file
that contains `<vertices>` (the toolkit's `read_first_mesh` does exactly this).
`<components>` let one object instance another with its own transform — useful for
assemblies and repeated parts.

## Minimal valid 3MF (copy-paste)

Three files, zipped with `[Content_Types].xml` first:

```
[Content_Types].xml        # the Types block above
_rels/.rels                # start-part relationship to /3D/3dmodel.model
3D/3dmodel.model           # <model> with one <object><mesh> and a <build><item>
```

That opens in any 3MF slicer. Bambu applies a default profile on import. Add
`Metadata/*.config` to carry print settings (see `bambu-container.md`).
