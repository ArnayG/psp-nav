"""Richard Serra's "Sequence" (Cantor Arts Center, original low-poly model): two torqued weathering-steel
spirals joined in an S, 3.9 m tall and about 20 by 12 m, walked through by a corridor between the plates.

Each lobe is an outer and an inner plate on near-concentric arcs with its opening turned the other way (the S);
the plates lean in and out along their length (the torque). Local frame: the long axis is +x."""
import math

import numpy as np
from shapely.geometry import LineString

from zone_common import Mesh, hexrgb

STEEL = hexrgb("#7C4A2C")          # weathered (Cor-Ten) steel, the outer faces
STEEL_IN = hexrgb("#5F3822")       # ... in the corridor's shade
HEIGHT = 3.9
LOBE_DX = 4.6                      # lobe centres at +-LOBE_DX
R_OUT, R_IN = 5.6, 3.7             # the plates' radii: a ~1.9 m corridor between them
LEAN = 0.45                        # m: the top's in/out swing along a plate
SPAN = math.radians(290.0)         # each plate's arc; the rest is the lobe's opening
SEGS = 18


def _arcs():
    """[(centre x, radius, start angle, sweep)] of the four plates, local frame."""
    out = []
    for side, gap in ((-1.0, math.pi / 2), (1.0, -math.pi / 2)):        # openings face +z and -z: an S
        start = gap + (2 * math.pi - SPAN) / 2
        for r in (R_OUT, R_IN):
            out.append((side * LOBE_DX, r, start, SPAN))
    return out


def plate_lines(x, z, yaw):
    """The plates' plan lines (world), for colliders."""
    c, s = math.cos(yaw), math.sin(yaw)
    out = []
    for cx, r, a0, sweep in _arcs():
        pts = []
        for k in range(SEGS + 1):
            t = a0 + sweep * k / SEGS
            px, pz = cx + r * math.cos(t), r * math.sin(t)
            pts.append((x + px * c - pz * s, z + px * s + pz * c))
        out.append(LineString(pts))
    return out


def build(x, z, ground_y, yaw=0.0):
    """-> (Mesh, colliders [(Polygon, top_y)]) at (x, z), long axis turned by yaw (radians)."""
    m = Mesh()
    c, s = math.cos(yaw), math.sin(yaw)

    def w(px, pz):
        return x + px * c - pz * s, z + px * s + pz * c
    cols = []
    for i, (cx, r, a0, sweep) in enumerate(_arcs()):
        ts = a0 + sweep * np.arange(SEGS + 1) / SEGS
        lean = LEAN * np.sin(3.0 * (ts - a0) + i)                    # the torque: tops swing in and out
        base = [w(cx + r * math.cos(t), r * math.sin(t)) for t in ts]
        top = [w(cx + (r + d) * math.cos(t), (r + d) * math.sin(t)) for t, d in zip(ts, lean)]
        gy = [float(ground_y(*p)) for p in base]
        y0 = min(gy) - 0.2
        for k in range(SEGS):
            a = (base[k][0], gy[k] - 0.2, base[k][1])
            b = (base[k + 1][0], gy[k + 1] - 0.2, base[k + 1][1])
            cc = (top[k + 1][0], gy[k + 1] + HEIGHT, top[k + 1][1])
            d = (top[k][0], gy[k] + HEIGHT, top[k][1])
            mx, mz = (base[k][0] + base[k + 1][0]) / 2, (base[k][1] + base[k + 1][1]) / 2
            ox, oz = w(cx, 0.0)
            out = (mx - ox, 0.0, mz - oz)
            m.quad(a, b, cc, d, STEEL, out=out)                                  # the face away from the lobe centre
            m.quad(a, b, cc, d, STEEL_IN, out=(-out[0], 0.0, -out[2]))            # ... and towards it
        cols.append((LineString(base).buffer(0.3, cap_style=2), y0 + 0.2 + HEIGHT))
    return m, cols
