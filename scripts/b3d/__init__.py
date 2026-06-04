"""b3d - a dependency-light toolkit for generating print-ready 3MF files for
Bambu Studio from Python or the command line.

Quick start (Python):

    from b3d import primitives as P, csg, threemf as T

    body = P.box(40, 30, 20)
    hole = P.cylinder(radius=5, height=40, segments=64).translated(0, 0, -10)
    part = csg.difference(body, hole)
    print(part.validate())                       # check it's watertight
    T.write_simple(part, "part.3mf", printer="x1c")

Or inherit a dialed-in profile from an existing model:

    T.swap_into("cube.3mf", part, "part.3mf", name="Bracket")

Everything is millimeters, Z up, outward-wound triangles.
"""

from .mesh import Mesh
from . import primitives
from . import extrude
from . import csg
from . import threemf
from . import text
from . import fasteners
from . import sdf

__all__ = ["Mesh", "primitives", "extrude", "csg", "threemf", "text",
           "fasteners", "sdf"]
