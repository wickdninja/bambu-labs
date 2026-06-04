#!/usr/bin/env python3
"""bambu3d - command-line front end for the b3d toolkit.

Common one-shot operations without writing a script. For anything parametric or
compositional (booleans, loops, custom profiles), write a short Python script
that imports `b3d` instead - the CLI covers the routine cases.

Examples:
  bambu3d.py make pyramid base=50 height=50 -o pyramid.3mf --printer x1c
  bambu3d.py make box x=40 y=30 z=20 -o block.3mf
  bambu3d.py swap cube.3mf model.stl -o out.3mf --name Widget
  bambu3d.py inspect cube.3mf
  bambu3d.py validate model.stl
  bambu3d.py unpack cube.3mf ./cube_dir
  bambu3d.py pack ./cube_dir out.3mf
  bambu3d.py stl cube.3mf model.stl        # extract geometry as STL
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from b3d import primitives as P  # noqa: E402
from b3d import threemf as T  # noqa: E402
from b3d.mesh import Mesh  # noqa: E402


def _kv(args):
    """Parse k=v tokens into a dict with numeric coercion; bare flags -> True."""
    out = {}
    for a in args:
        if "=" in a:
            k, v = a.split("=", 1)
            try:
                out[k] = float(v) if ("." in v or "e" in v.lower()) else int(v)
            except ValueError:
                out[k] = v
        else:
            out[a] = True
    return out


def _load_mesh(path):
    if path.lower().endswith(".stl"):
        return Mesh.load_stl(path)
    if path.lower().endswith(".3mf"):
        return T.read_first_mesh(path)
    raise SystemExit(f"unsupported input: {path} (use .stl or .3mf)")


def _report(m):
    r = m.validate()
    lo, hi = m.bounds()
    sz = m.size()
    print(f"  vertices: {r['vertices']}  faces: {r['faces']}")
    print(f"  size (mm): {sz[0]:.2f} x {sz[1]:.2f} x {sz[2]:.2f}")
    print(f"  bounds: ({lo[0]:.2f},{lo[1]:.2f},{lo[2]:.2f}) -> ({hi[0]:.2f},{hi[1]:.2f},{hi[2]:.2f})")
    print(f"  volume (mm^3): {abs(r['volume']):.2f}")
    if r["ok"]:
        print("  health: OK - strictly watertight, manifold, outward normals")
    elif r["print_ready"]:
        tj = r.get("t_junction_edges", 0)
        print(f"  health: PRINT-READY - closed solid, {tj} T-junction edges "
              "(Bambu auto-repairs on import)")
    else:
        print("  health: NOT PRINT-READY - " + "; ".join(r["print_issues"]))
    return r


def cmd_make(a):
    if a.shape not in P.PRIMITIVES:
        raise SystemExit(f"unknown shape '{a.shape}'. choices: {', '.join(P.PRIMITIVES)}")
    fn, _ = P.PRIMITIVES[a.shape]
    kwargs = _kv(a.params)
    mesh = fn(**kwargs)
    print(f"{a.shape}({kwargs}):")
    _report(mesh)
    T.write_simple(mesh, a.output, printer=a.printer, title=a.shape)
    print(f"wrote {a.output} (printer={a.printer})")


def cmd_text(a):
    from b3d import text as TX
    mesh = TX.text_mesh(a.string, height=a.height, size=a.size, font=a.font,
                        spacing=a.spacing, align=a.align)
    print(f'text "{a.string}" (size={a.size}mm, {a.height}mm thick):')
    _report(mesh)
    T.write_simple(mesh, a.output, printer=a.printer, title=a.string)
    print(f"wrote {a.output}")


def cmd_swap(a):
    mesh = _load_mesh(a.geometry)
    if mesh is None:
        raise SystemExit("could not read geometry from input")
    T.swap_into(a.template, mesh, a.output, fit=not a.no_fit, name=a.name)
    print(f"swapped geometry into profile from {a.template} -> {a.output}")
    if a.name:
        print(f"  named: {a.name}")


def cmd_inspect(a):
    mesh = _load_mesh(a.input)
    if mesh is None:
        raise SystemExit("no mesh found")
    print(f"{a.input}:")
    _report(mesh)


def cmd_validate(a):
    mesh = _load_mesh(a.input)
    r = _report(mesh)
    sys.exit(0 if r["ok"] else 1)


def cmd_unpack(a):
    T.unpack(a.input, a.dest)
    print(f"unpacked {a.input} -> {a.dest}")


def cmd_pack(a):
    T.pack(a.srcdir, a.output)
    print(f"packed {a.srcdir} -> {a.output}")


def cmd_render(a):
    from b3d.render import render
    mesh = _load_mesh(a.input)
    if mesh is None:
        raise SystemExit("no mesh found")
    render(mesh, a.output, size=a.size, azim=a.azim, elev=a.elev)
    print(f"rendered {a.output} ({len(mesh.faces)} faces)")


def cmd_stl(a):
    mesh = _load_mesh(a.input)
    if mesh is None:
        raise SystemExit("no mesh found")
    mesh.save_stl(a.output)
    print(f"wrote {a.output} ({len(mesh.faces)} triangles)")


def main():
    p = argparse.ArgumentParser(prog="bambu3d", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("make", help="generate a primitive -> .3mf")
    m.add_argument("shape", help="one of: " + ", ".join(P.PRIMITIVES))
    m.add_argument("params", nargs="*", help="k=v params, e.g. radius=10 height=20")
    m.add_argument("-o", "--output", required=True)
    m.add_argument("--printer", default="generic", help="x1c|p1s|a1|a1mini|h2d|generic")
    m.set_defaults(func=cmd_make)

    tx = sub.add_parser("text", help="extrude a string into a 3D sign -> .3mf")
    tx.add_argument("string")
    tx.add_argument("-o", "--output", required=True)
    tx.add_argument("--size", type=float, default=10.0, help="em size mm (cap ~0.7x)")
    tx.add_argument("--height", type=float, default=2.0, help="thickness mm")
    tx.add_argument("--font", default=None, help="path to a .ttf/.ttc")
    tx.add_argument("--spacing", type=float, default=0.0)
    tx.add_argument("--align", default="center", choices=["left", "center", "right"])
    tx.add_argument("--printer", default="generic")
    tx.set_defaults(func=cmd_text)

    s = sub.add_parser("swap", help="swap geometry into an existing profile .3mf")
    s.add_argument("template", help="existing .3mf whose print settings to keep")
    s.add_argument("geometry", help="new geometry: .stl or .3mf")
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--name", default=None)
    s.add_argument("--no-fit", action="store_true", help="don't reposition to old part's spot")
    s.set_defaults(func=cmd_swap)

    i = sub.add_parser("inspect", help="print mesh stats + health")
    i.add_argument("input")
    i.set_defaults(func=cmd_inspect)

    v = sub.add_parser("validate", help="exit 0 if watertight+outward, else 1")
    v.add_argument("input")
    v.set_defaults(func=cmd_validate)

    u = sub.add_parser("unpack", help="extract a .3mf to a directory")
    u.add_argument("input")
    u.add_argument("dest")
    u.set_defaults(func=cmd_unpack)

    k = sub.add_parser("pack", help="zip a directory into a .3mf")
    k.add_argument("srcdir")
    k.add_argument("output")
    k.set_defaults(func=cmd_pack)

    rn = sub.add_parser("render", help="render a .3mf/.stl to a preview PNG")
    rn.add_argument("input")
    rn.add_argument("output")
    rn.add_argument("--size", type=int, default=900)
    rn.add_argument("--azim", type=float, default=35.0)
    rn.add_argument("--elev", type=float, default=25.0)
    rn.set_defaults(func=cmd_render)

    t = sub.add_parser("stl", help="extract geometry from a .3mf/.stl to .stl")
    t.add_argument("input")
    t.add_argument("output")
    t.set_defaults(func=cmd_stl)

    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
