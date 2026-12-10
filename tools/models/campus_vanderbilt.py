"""Vanderbilt University landmark models (`type: model` in tools/campuses/vanderbilt.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only):
  kirkland  Kirkland Hall (1906 rebuild): red brick with limestone dressings, round-arched windows, a steep hipped
            grey slate roof, and the slender square clock tower at the east end: brick shaft with stone quoins,
            four clock faces, the open belfry stage, a cornice with corner urns and a low pyramid cap.
  peabody   The Peabody College esplanade halls (1910s-20s Georgian Revival, Cohen Memorial Hall, the Social-
            Religious Building now the Wyatt Center): red brick boxes with a giant limestone colonnade in antis on
            the lawn front, a full limestone entablature and attic as the cornice round a flat roof, arched niches
            either side of the colonnade, tall sash windows; with `dome_r_m` a drum and shallow dome over the
            centre (the Wyatt Center).
"""
import math

import numpy as np

from models import prims
from models.campus_kit import DARK, GLASS, Frame, col, footprint_windows
from models.campus_northwestern import _front_skip
from models.campus_princeton import corner, range_roof
from zone_common import Mesh


# --- Kirkland Hall -----------------------------------------------------------------------------------------------

def kirkland(poly, ground, body_top, params, stone, roof):
    brick = col(params, "wall_colour", "#9A4E3C")
    trim = col(params, "trim_colour", "#E2DCCD")
    slate = col(params, "roof_colour", "#6E6878")
    rise = float(params.get("roof_rise_m", 7.0))
    m = Mesh()
    range_roof(m, poly, body_top, rise, slate, brick)
    footprint_windows(m, poly, ground + 1.4, body_top - 1.2, min_edge=4.0, bay=3.4, storey=4.2, w=1.4, h=2.6,
                      colour=GLASS * 0.85, rows=4, arch=0.7, round_arch=True)
    # the clock tower at the east end
    cx, cz = corner(poly, float(params.get("tower_bearing_deg", 59.0)), float(params.get("tower_reach_m", 7.0)))
    tw = float(params.get("tower_w_m", 7.0))
    shaft = float(params.get("tower_m", 40.0))
    t = Mesh()
    prims.box(t, 0, 0, tw, tw, 0, shaft, brick * 1.04)
    for sx in (-1, 1):                                              # limestone quoins up the corners
        for sz in (-1, 1):
            prims.box(t, sx * (tw / 2 - 0.25), sz * (tw / 2 - 0.25), 0.62, 0.62, 0, shaft, trim * 0.97, top=False)
    for y in (body_top - ground, shaft - 9.5):                      # string courses
        prims.box(t, 0, 0, tw + 0.4, tw + 0.4, y - 0.6, y, trim, top=False)
    bel = 6.0                                                       # the open belfry stage above the shaft
    prims.box(t, 0, 0, tw - 0.6, tw - 0.6, shaft, shaft + bel, trim)
    for (dx, dz) in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        for k in (-1, 1):
            off = k * tw * 0.2
            px, pz = dx * (tw / 2 - 0.25) + (off if dz else 0), dz * (tw / 2 - 0.25) + (off if dx else 0)
            hw = tw * 0.12
            if dz:
                t.quad((px - hw, shaft + 1.0, pz + dz * 0.05), (px + hw, shaft + 1.0, pz + dz * 0.05),
                       (px + hw, shaft + bel - 1.0, pz + dz * 0.05), (px - hw, shaft + bel - 1.0, pz + dz * 0.05),
                       DARK, out=(0, 0, dz))
            else:
                t.quad((px + dx * 0.05, shaft + 1.0, pz - hw), (px + dx * 0.05, shaft + 1.0, pz + hw),
                       (px + dx * 0.05, shaft + bel - 1.0, pz + hw), (px + dx * 0.05, shaft + bel - 1.0, pz - hw),
                       DARK, out=(dx, 0, 0))
        cy, cr = shaft - 4.5, tw * 0.3                              # the clock faces
        ox, oz = dx * (tw / 2 + 0.08), dz * (tw / 2 + 0.08)
        ring = [(math.cos(a) * cr, math.sin(a) * cr) for a in np.linspace(0, 2 * math.pi, 11)]
        for (ua, va), (ub, vb) in zip(ring[:-1], ring[1:]):
            if dz:
                t.tri((ox, cy, oz), (ox + ub * dz, cy + vb, oz), (ox + ua * dz, cy + va, oz), trim * 1.15, out=(0, 0, dz))
            else:
                t.tri((ox, cy, oz), (ox, cy + vb, oz - ub * dx), (ox, cy + va, oz - ua * dx), trim * 1.15, out=(dx, 0, 0))
    top = shaft + bel
    prims.box(t, 0, 0, tw + 0.3, tw + 0.3, top, top + 0.8, trim)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(t, sx * (tw / 2 - 0.4), sz * (tw / 2 - 0.4), 0.45, 0.2, top + 0.8, top + 2.4, 6, trim)
    prims.frustum(t, 0, 0, tw * 0.55, 0.0, top + 0.8, top + 0.8 + float(params.get("cap_m", 4.0)), 4, slate,
                  phase=math.pi / 4)
    m.extend(t.transformed(yaw_deg=float(params.get("tower_yaw_deg", 59.0)), tx=cx, ty=ground, tz=cz))
    return m


# --- Peabody esplanade halls -------------------------------------------------------------------------------------

def peabody(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # local -z = the lawn front
    brick = col(params, "wall_colour", "#9A5544")
    lime = col(params, "trim_colour", "#DCD5C5")
    h = body_top - ground
    front = f.reach(0, -1)
    zf = -front
    width = float(params.get("portico_w_m", 24.0))
    n = int(params.get("columns", 6))
    m = Mesh()
    # the giant colonnade in antis: a shallow recess, columns, antae, entablature
    ent = float(params.get("entablature_m", 2.2))
    col_h = h - ent - float(params.get("podium_m", 1.4))
    y0 = h - ent - col_h
    m.quad((-width / 2, y0, zf - 0.04), (width / 2, y0, zf - 0.04), (width / 2, y0 + col_h, zf - 0.04),
           (-width / 2, y0 + col_h, zf - 0.04), DARK * 1.4, out=(0, 0, -1))
    r = min(0.75, width / n / 4.4)
    inner = width / 2 - 1.6 - r * 1.4
    for k in range(n):
        x = -inner + 2 * inner * k / max(1, n - 1)
        prims.box(m, x, zf - 1.3, r * 2.5, r * 2.5, y0, y0 + r * 0.8, lime * 0.95)
        prims.frustum(m, x, zf - 1.3, r, r * 0.88, y0 + r * 0.8, y0 + col_h - r * 0.7, 6, lime, cap=False)
        prims.box(m, x, zf - 1.3, r * 2.8, r * 2.4, y0 + col_h - r * 0.7, y0 + col_h, lime * 1.04)
    for s in (-1, 1):
        prims.box(m, s * (width / 2 - 0.8), zf - 1.0, 1.6, 2.0, 0, y0 + col_h, lime * 0.98)
    prims.box(m, 0, zf - 1.1, width + 0.4, 2.4, y0 + col_h, h, lime * 1.03)
    prims.box(m, 0, zf - 1.5, width - 2.0, 3.0, 0, y0, lime * 0.9)                       # podium and steps
    for k in range(3):
        prims.box(m, 0, zf - 3.0 - k * 0.45, width - 4.0, 0.45, 0, y0 * (3 - k) / 3, lime * 0.93)
    # arched niches either side of the colonnade
    for s in (-1, 1):
        x = s * (width / 2 + 3.2)
        if abs(x) + 1.6 < f.reach(s, 0):
            m.quad((x - 1.5, 1.5, zf - 0.06), (x + 1.5, 1.5, zf - 0.06), (x + 1.5, 6.5, zf - 0.06),
                   (x - 1.5, 6.5, zf - 0.06), lime * 0.95, out=(0, 0, -1))
            pts = [(x + 1.5 * math.cos(a), 6.5 + 1.5 * math.sin(a)) for a in np.linspace(0, math.pi, 5)]
            for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:]):
                m.tri((x, 6.5, zf - 0.06), (xa, ya, zf - 0.06), (xb, yb, zf - 0.06), lime * 0.95, out=(0, 0, -1))
    # the dome (Wyatt Center)
    dr = float(params.get("dome_r_m", 0.0))
    if dr:
        dz = float(params.get("dome_back_m", 0.0))
        prims.frustum(m, 0, dz, dr * 1.15, dr * 1.15, h, h + 1.6, 16, lime * 0.98)
        prims.frustum(m, 0, dz, dr, dr, h + 1.6, h + 1.6 + dr * 0.55, 16, lime, cap=False)
        prims.dome(m, 0, dz, dr * 1.03, h + 1.6 + dr * 0.55, dr * 0.55, 16, 3, col(params, "dome_colour", "#D9DEDC"))
        prims.frustum(m, 0, dz, dr * 0.16, dr * 0.16, h + 1.6 + dr * 1.08, h + 2.8 + dr * 1.1, 8,
                      col(params, "dome_colour", "#D9DEDC"))
    out = f.place(m, ground)
    # the limestone entablature / attic as the cornice round the flat roof
    lp = poly.buffer(0.35, join_style=2)
    for p in getattr(lp, "geoms", [lp]):
        pts = list(p.exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 0.5:
                continue
            nx, nz = (bz - az) / L, -(bx - ax) / L
            for (ya, yb, c) in ((body_top - ent, body_top, lime), (body_top, body_top + 1.0, lime * 0.96)):
                out.quad((ax, ya, az), (bx, ya, bz), (bx, yb, bz), (ax, yb, az), c, out=(nx, 0, nz))
                out.quad((bx, ya, bz), (ax, ya, az), (ax, yb, az), (bx, yb, bz), c, out=(-nx, 0, -nz))
    footprint_windows(out, poly, ground + 1.6, body_top - ent - 0.6, min_edge=5.0, skip=_front_skip(f), bay=3.6,
                      storey=4.0, w=1.4, h=2.6, colour=GLASS * 0.85, rows=int(params.get("storeys", 3)))
    return out


MODELS = {"kirkland": kirkland, "peabody": peabody}
