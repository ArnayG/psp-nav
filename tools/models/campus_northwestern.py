"""Northwestern University landmark models (`type: model` in tools/campuses/northwestern.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only):
  deering   Charles Deering Library (1933, Collegiate Gothic): the long Indiana-limestone hall facing Deering
            Meadow under a steep grey slate gable, eleven tall traceried windows between buttresses over a row of
            pointed ground-floor arches, octagonal corner turrets with pinnacles at both ends; behind it the flat-
            roofed stack block with its narrow full-height lancets.
  uhall     University Hall (1869, Victorian Gothic): pale Joliet limestone, four storeys of pointed windows under a
            steep slate roof with cross gables, the clock tower at the south-west corner with corner pinnacles and
            a tall slate spire.
  millar    Alice Millar Chapel (1962, Gothic Revival): buff limestone nave under a steep slate gable running north-
            south, the north front's great window between pinnacled buttresses over the portal, tall clerestory
            lancets between buttresses, the great south window and the slender fleche on the ridge.
Structure:
  rock      The Rock (a quartzite boulder by University Hall, repainted by students; usually purple).
"""
import math

import numpy as np
from shapely.geometry import Point

from models import prims
from models.campus_georgetown import _span_x, _span_z
from models.campus_kit import DARK, GLASS, Frame, col, footprint_windows, outline_parapet
from models.campus_princeton import _local, corner, lancets, mottle_stone, range_roof
from zone_common import Mesh


def _pinnacle(m, x, z, r, y0, y1, cap, stone, trim):
    """Octagonal turret / pinnacle shaft from y0 to y1 with a ring and a pointed cap `cap` m tall."""
    prims.frustum(m, x, z, r, r, y0, y1, 8, stone, cap=False, phase=math.pi / 8)
    prims.frustum(m, x, z, r * 1.15, r * 1.15, y1 - 0.4, y1 + 0.3, 8, trim, phase=math.pi / 8)
    prims.frustum(m, x, z, r * 0.95, 0.0, y1 + 0.3, y1 + 0.3 + cap, 8, trim, phase=math.pi / 8)


def _front_skip(f, cos=0.7):
    """skip(mid_x, mid_z, out) for footprint_windows: edges facing the Frame's front (they get their own windows)."""
    fx, fz = f.world_dir(0, -1)
    return lambda x, z, out: out[0] * fx + out[1] * fz > cos


# --- Deering Library ---------------------------------------------------------------------------------------------

def deering(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg 270: local -z = west (Deering Meadow), +x = north
    lime = col(params, "wall_colour", "#C9C1B0")
    trim = col(params, "trim_colour", "#D8D1C2")
    slate = col(params, "roof_colour", "#5F6E70")
    h = body_top - ground                           # the stack block (the extruded body, flat roof)
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    depth = float(params.get("hall_depth_m", 16.0))
    eave = float(params.get("hall_eave_m", 19.0))
    ridge = float(params.get("ridge_m", 28.0))
    zf = float(np.median([s[0] for s in (_span_z(lp, x) for x in np.linspace(x0 + 14, x1 - 14, 7)) if s]))
    zb = zf + depth
    m = Mesh()
    # the hall: walls raised above the stack block, the steep slate gable along its length
    prims.box(m, (x0 + x1) / 2, (zf + zb) / 2, x1 - x0, depth, h - 0.3, eave, lime, top=False)
    prims.box(m, (x0 + x1) / 2, (zf + zb) / 2, x1 - x0 + 0.6, depth + 0.6, eave - 0.8, eave, trim, top=False)
    prims.gable(m, x0 - 0.3, x1 + 0.3, zf - 0.3, zb + 0.3, eave, ridge, lime, slate, ridge_axis="x")
    # the front: buttresses, tall traceried windows, the ground-floor arcade
    nb = int(params.get("bays", 11))
    bx0, bx1 = x0 + 7.0, x1 - 7.0
    for k in range(nb + 1):
        x = bx0 + (bx1 - bx0) * k / nb
        prims.box(m, x, zf - 0.55, 1.1, 1.1, 0, eave - 1.0, lime * 0.97, top=False)
        prims.frustum(m, x, zf - 0.55, 0.6, 0.0, eave - 1.0, eave + 2.5, 4, trim, phase=math.pi / 4)
    lancets(m, (bx0, zf - 0.04), (bx1, zf - 0.04), 6.5, eave - 4.0, (0, -1), nb, 2.3, GLASS * 0.9)
    lancets(m, (bx0, zf - 0.04), (bx1, zf - 0.04), 1.2, 3.8, (0, -1), nb, 2.0, DARK)
    for (xa, xb) in ((x0, bx0), (bx1, x1)):                       # end bays: two storeys of windows
        lancets(m, (xa + 1.0, zf - 0.04), (xb - 1.0, zf - 0.04), 2.0, 5.0, (0, -1), 2, 1.3, GLASS * 0.9)
        lancets(m, (xa + 1.0, zf - 0.04), (xb - 1.0, zf - 0.04), 8.0, 13.0, (0, -1), 2, 1.4, GLASS * 0.9)
    # the hall's end gables carry tall windows too
    for xe, o in ((x0, -1), (x1, 1)):
        a, b = ((xe - 0.05 * o, zb - 3), (xe - 0.05 * o, zf + 3)) if o < 0 else ((xe + 0.05, zf + 3), (xe + 0.05, zb - 3))
        lancets(m, a, b, eave - 7.0, eave + 2.5, (o, 0), 1, 3.6, GLASS * 0.9)
    # octagonal corner turrets at the hall's four corners
    tt = float(params.get("turret_m", ridge + 1.0))
    for xc in (x0 + 0.6, x1 - 0.6):
        for zc in (zf + 0.6, zb - 0.6):
            _pinnacle(m, xc, zc, 1.7, 0, tt, 4.5, lime * 1.02, trim)
    # the entrance: three deep arches in the middle of the front
    for k in (-1, 0, 1):
        x = (x0 + x1) / 2 + k * 3.4
        m.quad((x - 1.2, 0, zf - 1.15), (x + 1.2, 0, zf - 1.15), (x + 1.2, 3.6, zf - 1.15), (x - 1.2, 3.6, zf - 1.15),
               DARK, out=(0, 0, -1))
        m.tri((x - 1.2, 3.6, zf - 1.15), (x + 1.2, 3.6, zf - 1.15), (x, 5.2, zf - 1.15), DARK, out=(0, 0, -1))
    prims.box(m, (x0 + x1) / 2, zf - 0.6, 10.6, 1.2, 0, 6.5, lime * 1.03)                   # porch block
    # stone tracery on the eleven great windows: a mullion up each and two transoms
    for k in range(nb):
        x = bx0 + (bx1 - bx0) * (k + 0.5) / nb
        prims.panel_z(m, x - 0.1, x + 0.1, 6.5, eave - 3.2, zf - 0.08, trim, facing=-1)
        for yt in (6.5 + (eave - 10.5) * 0.36, 6.5 + (eave - 10.5) * 0.7):
            prims.panel_z(m, x - 1.15, x + 1.15, yt - 0.1, yt + 0.1, zf - 0.08, trim, facing=-1)
    out = f.place(m, ground)
    # the stack block's parapet, on its own outline (the edges behind the hall), not the footprint's bounding box
    outline_parapet(out, poly, ground + h, 0.9, trim, keep=lambda x, z: _behind(f, x, z, zb + 0.5))
    # narrow full-height lancets round the stack block (the front gets its own above), with two limestone
    # transoms across each on the same grid
    kw = dict(min_edge=5.0, skip=_front_skip(f), bay=3.6, storey=20.0, rows=1)
    footprint_windows(out, poly, ground + 2.0, body_top - 1.5, w=1.2, h=11.0, colour=GLASS * 0.85, arch=1.0, **kw)
    for yb in (5.6, 9.4):
        footprint_windows(out, poly, ground + 2.0 + yb, ground + 2.2 + yb, w=1.3, h=0.2, colour=trim, proud=0.1, **kw)
    return mottle_stone(out, (lime, lime * 0.97, lime * 1.02, lime * 1.03), params)


def _behind(f, x, z, zmin):
    """True when the zone point (x, z) lies at local z >= zmin (behind the hall front)."""
    th = math.radians(f.yaw)
    dx, dz = x - f.cx, z - f.cz
    return -dx * math.sin(th) + dz * math.cos(th) >= zmin


# --- University Hall ---------------------------------------------------------------------------------------------

def uhall(poly, ground, body_top, params, stone, roof):
    lime = col(params, "wall_colour", "#CFC6B2")
    trim = col(params, "trim_colour", "#E0D9C8")
    slate = col(params, "roof_colour", "#5C6B70")
    rise = float(params.get("roof_rise_m", 8.0))
    m = Mesh()
    range_roof(m, poly, body_top, rise, slate, lime)
    footprint_windows(m, poly, ground + 1.5, body_top - 1.0, min_edge=4.0, bay=3.2, storey=3.8, w=1.2, h=2.4,
                      colour=GLASS * 0.85, rows=4, arch=0.6)
    # the clock tower at the south-west corner
    cx, cz = corner(poly, float(params.get("tower_bearing_deg", 235.0)), float(params.get("tower_reach_m", 7.0)))
    tw = float(params.get("tower_w_m", 7.0))
    top = ground + float(params.get("tower_m", 28.0))
    spire = ground + float(params.get("spire_m", 42.0))
    t = Mesh()
    prims.box(t, 0, 0, tw, tw, ground, top, lime * 1.03)
    prims.box(t, 0, 0, tw + 0.5, tw + 0.5, top - 0.7, top, trim, top=False)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(t, sx * (tw / 2 + 0.25), sz * (tw / 2 + 0.25), 0.8, 0.8, ground, top - 2.0, lime)
            _pinnacle(t, sx * (tw / 2 - 0.3), sz * (tw / 2 - 0.3), 0.55, top - 1.5, top + 1.5, 2.8, lime, trim)
    for (a, b, o) in (((-tw / 2, -tw / 2), (tw / 2, -tw / 2), (0, -1)), ((tw / 2, tw / 2), (-tw / 2, tw / 2), (0, 1)),
                      ((-tw / 2, tw / 2), (-tw / 2, -tw / 2), (-1, 0)), ((tw / 2, -tw / 2), (tw / 2, tw / 2), (1, 0))):
        lancets(t, a, b, top - 9.0, top - 5.5, o, 2, 1.0, DARK)
        cy, cr = top - 2.8, 1.25
        mx, mz = (a[0] + b[0]) / 2 + o[0] * 0.08, (a[1] + b[1]) / 2 + o[1] * 0.08
        ring = [(math.cos(q) * cr, math.sin(q) * cr) for q in np.linspace(0, 2 * math.pi, 11)]
        for (ua, va), (ub, vb) in zip(ring[:-1], ring[1:]):
            if o[1]:
                t.tri((mx, cy, mz), (mx + ub * o[1], cy + vb, mz), (mx + ua * o[1], cy + va, mz), trim * 1.15,
                      out=(0, 0, o[1]))
            else:
                t.tri((mx, cy, mz), (mx, cy + vb, mz - ub * o[0]), (mx, cy + va, mz - ua * o[0]), trim * 1.15,
                      out=(o[0], 0, 0))
    prims.frustum(t, 0, 0, tw * 0.62, 0.0, top, spire, 8, slate * 0.9, phase=math.pi / 8)
    m.extend(t.transformed(yaw_deg=float(params.get("tower_yaw_deg", 13.0)), tx=cx, tz=cz))
    return m


# --- Alice Millar Chapel -----------------------------------------------------------------------------------------

def millar(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg 0: local -z = north (Sheridan Road), +x = east
    lime = col(params, "wall_colour", "#CFC4AA")
    trim = col(params, "trim_colour", "#DDD4BE")
    slate = col(params, "roof_colour", "#5E6366")
    eave = body_top - ground
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    spans = [s for s in (_span_x(lp, z) for z in np.linspace(z0 + 4, z0 + (z1 - z0) * 0.7, 9)) if s]
    nx0, nx1 = float(np.median([s[0] for s in spans])), float(np.median([s[1] for s in spans]))
    xc, nw = (nx0 + nx1) / 2, nx1 - nx0
    ends = [z for z in np.linspace(z0 + 1, z1 - 1, 80) if (_span_x(lp, z) or (0, 0))[0] <= nx0 + 1.5]
    nz1 = float(max(ends)) if ends else z1
    ridge = float(params.get("ridge_m", 27.0))
    m = Mesh()
    prims.box(m, xc, (z0 + nz1) / 2, nw + 0.6, nz1 - z0 + 0.6, eave - 0.8, eave, trim, top=False)
    prims.gable(m, nx0 - 0.4, nx1 + 0.4, z0 - 0.3, nz1 + 0.3, eave, ridge, lime, slate, ridge_axis="z")
    # north front: great window, portal, pinnacled buttresses; the great south window
    lancets(m, (xc - 3.6, z0 - 0.06), (xc + 3.6, z0 - 0.06), 6.0, eave + 5.0, (0, -1), 1, 6.6, GLASS * 0.95)
    m.quad((xc - 1.8, 0, z0 - 0.9), (xc + 1.8, 0, z0 - 0.9), (xc + 1.8, 4.0, z0 - 0.9), (xc - 1.8, 4.0, z0 - 0.9), DARK,
           out=(0, 0, -1))
    prims.box(m, xc, z0 - 0.45, 5.6, 0.9, 0, 5.2, lime * 1.03)
    for sx in (nx0 - 0.3, nx1 + 0.3):
        _pinnacle(m, sx, z0 - 0.3, 1.0, 0, ridge - 3.0, 3.5, lime * 0.98, trim)
    prims.box(m, xc, z0 - 0.05, 0.3, 0.3, ridge - 0.5, ridge + 2.0, trim)
    lancets(m, (xc + 3.0, nz1 + 0.06), (xc - 3.0, nz1 + 0.06), 6.0, eave + 4.0, (0, 1), 1, 5.6, GLASS * 0.95)
    # clerestory lancets between buttresses along both sides
    nb = max(3, int((nz1 - z0 - 6) / 5.0))
    for side, xw in ((-1, nx0), (1, nx1)):
        a, b = ((xw - 0.05, nz1 - 3), (xw - 0.05, z0 + 3)) if side < 0 else ((xw + 0.05, z0 + 3), (xw + 0.05, nz1 - 3))
        lancets(m, a, b, 3.5, eave - 3.0, (side, 0), nb, 2.0, GLASS * 0.9)
        for k in range(nb + 1):
            z = z0 + 3 + (nz1 - z0 - 6) * k / nb
            prims.box(m, xw + side * 0.5, z, 1.0, 1.0, 0, eave - 1.0, lime * 0.97, top=False)
            prims.frustum(m, xw + side * 0.5, z, 0.55, 0.0, eave - 1.0, eave + 1.6, 4, trim, phase=math.pi / 4)
    # the fleche on the ridge toward the south end
    fz = z0 + (nz1 - z0) * float(params.get("fleche_at", 0.7))
    top = ground + float(params.get("fleche_m", 48.0))
    prims.frustum(m, xc, fz, 1.6, 1.6, ridge - 2.5, ridge + 3.5, 8, slate * 0.85, phase=math.pi / 8, cap=False)
    lancets(m, (xc - 1.4, fz - 1.55), (xc + 1.4, fz - 1.55), ridge, ridge + 3.0, (0, -1), 1, 0.9, DARK)
    prims.frustum(m, xc, fz, 1.6, 0.0, ridge + 3.5, top - ground, 8, slate * 0.8, phase=math.pi / 8)
    return f.place(m, ground)


def library(poly, ground, body_top, params, stone, roof):
    """University Library (Netsch, 1970): three finned concrete reading towers joined by low links, each crowned
    by a round ribbed drum on its white roof, the square core shaft rising where the links meet (Google 3D).
    The towers are the footprint's three big lobes (what survives a `lobe_m` inset); zone coords throughout."""
    conc = col(params, "wall_colour", "#C7C2B6")
    drum_c = col(params, "drum_colour", "#D3CFC6")
    cap_c = col(params, "drum_roof_colour", "#BDB8AE")
    h = body_top
    m = Mesh()
    p = poly if poly.geom_type == "Polygon" else max(poly.geoms, key=lambda g: g.area)
    core = p.buffer(-float(params.get("lobe_m", 9.0)))
    lobes = sorted([g for g in getattr(core, "geoms", [core]) if g.area > 120], key=lambda g: -g.area)[:3]
    n = 16
    for g in lobes:
        c = g.centroid
        side = math.sqrt(g.area) + 2 * float(params.get("lobe_m", 9.0))
        r = side * float(params.get("drum_frac", 0.3))
        y0, y1 = h, h + float(params.get("drum_m", 3.4))
        pts = [(c.x + r * math.cos(2 * math.pi * k / n), c.y + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
        for k in range(n):                       # ribbed: the drum's faces alternate light and shade
            (ax, az), (bx, bz) = pts[k], pts[(k + 1) % n]
            mx, mz = (ax + bx) / 2 - c.x, (az + bz) / 2 - c.y
            m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), drum_c * (1.0 if k % 2 else 0.9),
                   out=(mx, 0, mz))
        prims.frustum(m, c.x, c.y, r * 1.04, r * 0.9, y1, y1 + 0.7, n, cap_c)
    if len(lobes) == 3:                          # the core shaft where the three links meet
        cx = sum(g.centroid.x for g in lobes) / 3
        cz = sum(g.centroid.y for g in lobes) / 3
        if p.contains(Point(cx, cz)):
            w = float(params.get("core_w_m", 9.0))
            prims.box(m, cx, cz, w, w * 0.8, h - 0.5, h + float(params.get("core_m", 10.0)), conc * 0.96)
    return m


# --- The Rock (structure) ----------------------------------------------------------------------------------------

def rock(p):
    """A rounded quartzite boulder about 3 m long and 2 m high under thick layers of paint."""
    m = Mesh()
    paint = col(p, "colour", "#55307F")
    band = col(p, "band_colour", "#ECE8F0")
    rings = [(0.0, 1.35, 1.0), (0.7, 1.55, 1.15), (1.5, 1.2, 0.9), (2.0, 0.55, 0.45)]   # (y, rx, rz)
    n = 9
    jit = [1.0, 0.86, 1.08, 0.94, 1.12, 0.9, 1.04, 0.83, 1.1]
    pts = [[(math.cos(2 * math.pi * k / n + 0.3 * i) * rx * jit[(k + i) % n],
             y, math.sin(2 * math.pi * k / n + 0.3 * i) * rz * jit[(k + 2 * i) % n]) for k in range(n)]
           for i, (y, rx, rz) in enumerate(rings)]
    for i in range(len(rings) - 1):
        c = band if i == 1 else paint
        for k in range(n):
            a, b = pts[i][k], pts[i][(k + 1) % n]
            c1, d = pts[i + 1][(k + 1) % n], pts[i + 1][k]
            mid = ((a[0] + b[0]) / 2, 0.2, (a[2] + b[2]) / 2)
            m.quad(a, b, c1, d, c * (0.92 + 0.08 * ((k * 5) % 3)), out=mid)
    top = pts[-1]
    for k in range(1, n - 1):
        m.tri(top[0], top[k], top[k + 1], paint * 1.05, out=(0, 1, 0))
    return m, [(Point(0, 0).buffer(1.5, 4), 2.0)]


MODELS = {"deering": deering, "uhall": uhall, "millar": millar, "library": library}
STRUCTURES = {"rock": rock}
