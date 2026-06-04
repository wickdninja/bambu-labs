"""Standard fastener features for load-bearing parts: clearance holes, counter-
bores, countersinks, captured-nut pockets, and heat-set insert bosses, with real
metric dimensions baked in so you stop guessing clearances.

Every function returns a CUTTER mesh (or boss solid) you combine with csg:

    body  = P.box(40, 40, 10)
    body  = csg.difference(body, clearance_hole("M5", depth=12).translated(0,0,-1))
    body  = csg.difference(body, counterbore("M5", depth=12, head_depth=5).translated(0,0,2))

Cutters are built along +Z (drilling downward into a top face at the part's z),
centered on the origin; translate/rotate them into place. Extend the depth a hair
past the surface (the .translated(-1) idiom) to avoid coplanar-face artifacts.

Dimensions (mm): clearance = normal fit; tap = self-tap/thread-forming pilot in
plastic; head_d/head_h = socket-cap head; nut_af = hex nut across-flats; nut_t =
nut thickness; insert_d/insert_l = brass heat-set insert bore. Sources: ISO 4762
socket caps, ISO 4032 nuts, common heat-set (e.g. McMaster/CNC Kitchen) sizes.
"""

from __future__ import annotations

import math

from . import primitives as P
from . import csg

# size -> dict of standard dimensions (mm)
METRIC = {
    "M3": {"clear": 3.4, "tap": 2.5, "head_d": 5.5, "head_h": 3.0,
           "nut_af": 5.5, "nut_t": 2.4, "insert_d": 4.0, "insert_l": 4.0, "csk_d": 6.0},
    "M4": {"clear": 4.5, "tap": 3.3, "head_d": 7.0, "head_h": 4.0,
           "nut_af": 7.0, "nut_t": 3.2, "insert_d": 5.6, "insert_l": 5.0, "csk_d": 8.0},
    "M5": {"clear": 5.5, "tap": 4.2, "head_d": 8.5, "head_h": 5.0,
           "nut_af": 8.0, "nut_t": 4.0, "insert_d": 6.4, "insert_l": 5.8, "csk_d": 10.0},
    "M6": {"clear": 6.6, "tap": 5.0, "head_d": 10.0, "head_h": 6.0,
           "nut_af": 10.0, "nut_t": 5.0, "insert_d": 8.0, "insert_l": 6.0, "csk_d": 12.0},
    "M8": {"clear": 9.0, "tap": 6.8, "head_d": 13.0, "head_h": 8.0,
           "nut_af": 13.0, "nut_t": 6.5, "insert_d": 9.6, "insert_l": 8.0, "csk_d": 16.0},
}

_SEG = 48


def _dims(size):
    if size not in METRIC:
        raise ValueError(f"unknown size {size!r}; have {', '.join(METRIC)}")
    return METRIC[size]


def clearance_hole(size="M5", depth=20.0, segments=_SEG):
    """A through/blind clearance hole (bolt passes freely)."""
    d = _dims(size)
    return P.cylinder(d["clear"] / 2.0, depth, segments)


def tap_hole(size="M5", depth=20.0, segments=_SEG):
    """A pilot for thread-forming screws straight into plastic (use sparingly for
    load paths; prefer a heat-set insert or a steel nut)."""
    d = _dims(size)
    return P.cylinder(d["tap"] / 2.0, depth, segments)


def counterbore(size="M5", depth=20.0, head_depth=None, clearance=0.3, segments=_SEG):
    """Clearance hole plus a flat-bottomed recess so a socket-cap head sits flush
    or buried. `head_depth` is how far down the head pocket goes from z=0 (default
    = head height). Cut so the shaft runs down (-Z) and the head pocket up (+Z)."""
    d = _dims(size)
    head_depth = d["head_h"] if head_depth is None else head_depth
    shaft = P.cylinder(d["clear"] / 2.0, depth, segments).translated(0, 0, -depth)
    head = P.cylinder(d["head_d"] / 2.0 + clearance, head_depth + 1.0, segments)
    return csg.union(shaft, head)


def countersink(size="M5", depth=20.0, angle=90.0, segments=_SEG):
    """Clearance hole plus a conical seat for a flat-head screw (default 90 deg).
    Cone opens upward at z=0; shaft runs down."""
    d = _dims(size)
    top_r = d["csk_d"] / 2.0
    cone_h = top_r / math.tan(math.radians(angle / 2.0))
    shaft = P.cylinder(d["clear"] / 2.0, depth, segments).translated(0, 0, -depth)
    cone = P.frustum(d["clear"] / 2.0, top_r, cone_h, segments)
    return csg.union(shaft, cone)


def nut_pocket(size="M5", depth=20.0, through=True, clearance=0.25, segments=_SEG):
    """A hex pocket to capture a standard nut, plus the bolt clearance hole through
    it. Drop a steel nut in here so the bolt threads into metal, not plastic. The
    hex opens upward at z=0; the bolt shaft runs down (-Z)."""
    d = _dims(size)
    af = d["nut_af"] + clearance                 # across flats + slip fit
    circ_r = af / math.sqrt(3)                   # hex circumradius from across-flats
    pocket = P.prism(circ_r, d["nut_t"] + 1.0, sides=6, phase=0.0)
    shaft = P.cylinder(d["clear"] / 2.0, depth, segments).translated(0, 0, -depth)
    return csg.union(pocket, shaft)


def heatset_boss(size="M5", boss_h=8.0, wall=2.5, segments=_SEG):
    """A solid cylindrical BOSS with a blind bore sized for a brass heat-set
    insert. Returns the boss SOLID (union it onto your part), already bored. Boss
    sits on z=0 going +Z; the insert melts in from the top."""
    d = _dims(size)
    boss_r = d["insert_d"] / 2.0 + wall
    boss = P.cylinder(boss_r, boss_h, segments)
    bore = P.cylinder(d["insert_d"] / 2.0, d["insert_l"] + 0.5, segments).translated(
        0, 0, boss_h - d["insert_l"])
    return csg.difference(boss, bore)
