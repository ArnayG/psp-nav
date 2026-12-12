"""Case Western Reserve University landmark models (`type: model` in tools/campuses/case-western.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  lewis_building  The Peter B. Lewis Building (Frank Gehry, 2002): a red-brick block of offices whose roofs and upper
        walls burst into curling stainless-steel ribbons, sheets that peel off the walls, bulge out and roll back
        over the roofline, highest over its south-west corner (3DEP LiDAR: about 35 m).
"""
import math

import numpy as np

from zone_common import Mesh, hexrgb

STEEL = hexrgb("#C3C8CC")


def _ribbon(m, p, e, n, width, y0, y1, bulge, back, twist, colour, seg=7):
    """One steel sheet on a wall (zone coords): its foot centred on the wall point p (x, z), spanning `width` along
    the wall direction e, peeling off at y0, bulging `bulge` m out along the outward normal n at mid-height and
    rolling `back` m in over the roof to y1; `twist` (radians) turns its top edge about the vertical."""
    rows = []
    for k in range(seg + 1):
        t = k / seg
        out = bulge * math.sin(math.pi * t * 0.85) - back * t * t
        y = y0 + (y1 - y0) * (1 - (1 - t) ** 2)
        a = twist * t
        ex, ez = e[0] * math.cos(a) - n[0] * math.sin(a), e[1] * math.cos(a) - n[1] * math.sin(a)
        cx, cz = p[0] + n[0] * out, p[1] + n[1] * out
        hw = width / 2 * (1 - 0.25 * t)
        rows.append(((cx - ex * hw, y, cz - ez * hw), (cx + ex * hw, y, cz + ez * hw)))
    for k, ((a0, a1), (b0, b1)) in enumerate(zip(rows, rows[1:])):
        shade = colour * (0.86 + 0.16 * math.cos(k * 0.9))
        m.quad(a0, a1, b1, b0, shade, out=(n[0], 0.5, n[1]), two_sided=True)


def lewis_building(poly, ground, body_top, params, stone, roof):
    """The Lewis Building (ref 03, from Bellflower Road): the builder's brick body, and a steel ribbon on every
    `ribbon_m` run of each outer wall that faces one of `ribbon_faces` (compass bearings, +-70 degrees): each peels
    off the wall near its foot, bulges out and rolls back over the roof, the sheets rising toward
    `peak_at_m` ([east, north] m from the centroid) where they reach `peak_m`."""
    steel = hexrgb(params.get("steel_colour", "#C3C8CC"))
    h = body_top - ground
    peak = float(params.get("peak_m", 35.0))
    run = float(params.get("ribbon_m", 11.0))
    faces = [float(b) for b in params.get("ribbon_faces", [135, 225])]
    c = poly.centroid
    pe, pn = params.get("peak_at_m", [0.0, 0.0])
    px, pz = c.x + float(pe), c.y - float(pn)                # zone x east, z south
    reach = max(math.hypot(x - px, z - pz) for x, z in poly.exterior.coords)
    m = Mesh()
    coords = list(poly.exterior.coords)
    k = 0
    for (ax, az), (bx, bz) in zip(coords, coords[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L < run * 0.6:
            continue
        ex, ez = (bx - ax) / L, (bz - az) / L
        nx, nz = ez, -ex
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        if poly.contains(type(c)(mx + nx * 0.5, mz + nz * 0.5)):
            nx, nz = -nx, -nz                                # point the normal out of the footprint
        brg = math.degrees(math.atan2(nx, -nz)) % 360
        if not any(abs((brg - f + 180) % 360 - 180) <= 70 for f in faces):
            continue
        n_r = max(1, int(round(L / run)))
        for i in range(n_r):
            t = (i + 0.5) / n_r
            x, z = ax + (bx - ax) * t, az + (bz - az) * t
            near = 1 - min(1.0, math.hypot(x - px, z - pz) / max(reach, 1.0))
            r = (math.sin(k * 12.9898) * 43758.5453) % 1.0       # a fixed per-sheet jitter
            top = h + 2.0 + (peak - h - 2.0) * near ** 1.5 * (0.75 + 0.25 * r)
            _ribbon(m, (x, z), (ex, ez), (nx, nz), L / n_r * (1.2 + 0.25 * r), h * (0.08 + 0.12 * r), top,
                    3.5 + 3.5 * r, 4.0 + 5.0 * near, (r - 0.5) * 0.9, steel * (0.95 + 0.1 * r))
            k += 1
    return m.transformed(ty=ground)


MODELS = {"lewis_building": lewis_building}
