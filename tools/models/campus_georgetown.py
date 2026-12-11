"""Georgetown University landmark models (`type: model` in tools/campuses/georgetown.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only):
  healy     Healy Hall (1877-79, Flemish Romanesque): the long range of dark blue-grey Potomac gneiss with buff
            sandstone trim, four storeys of round-headed windows under a steep slate roof with a row of dormers,
            the projecting end pavilions under tall slate hips with their front cross gables and pointed corner
            turrets, the slim spired stair tower at the south-west corner (Riggs Library end), and the central
            clock tower on the Healy Lawn front: square stone shaft, clock lucarnes, corner pinnacles and the
            steep slate spire to ~61 m.
  dahlgren  Dahlgren Chapel of the Sacred Heart (1893): red brick nave under a steep dark slate gable, the west
            front's great traceried window between buttresses with stone copings, low aisles under lean-to roofs
            with a side gable each way, limestone dressings, the bellcote on the east gable and a cross on the west.
  turret    (structure) a brick stair tower standing against a hall: round under a conical slate cap (Old North's
            north-west tower) or square under a steep pyramid, with small dark windows up the shaft.
"""
import math

import numpy as np
from shapely.geometry import Point, Polygon

from models import prims
from models.campus_kit import CLOCK_GLOW, DARK, GLASS, Frame, col, footprint_windows, night
from models.campus_princeton import _local, hip, lancets
from zone_common import Mesh

HEALY_DIAL = np.minimum(CLOCK_GLOW * 1.3, 1.0)   # brighter than the stock dial: it has to read from the lawn (~85 m)


def _span_z(lp, x):
    """(zmin, zmax) of the local footprint's cut at local x, or None."""
    x0, z0, x1, z1 = lp.bounds
    cut = lp.intersection(Polygon([(x - 0.2, z0 - 1), (x + 0.2, z0 - 1), (x + 0.2, z1 + 1), (x - 0.2, z1 + 1)]))
    return None if cut.is_empty else (cut.bounds[1], cut.bounds[3])


def _span_x(lp, z):
    x0, z0, x1, z1 = lp.bounds
    cut = lp.intersection(Polygon([(x0 - 1, z - 0.2), (x1 + 1, z - 0.2), (x1 + 1, z + 0.2), (x0 - 1, z + 0.2)]))
    return None if cut.is_empty else (cut.bounds[0], cut.bounds[2])


def _band(lp, xa, xb):
    """Median front / back z of the footprint between local xa and xb (ignores porches and bays)."""
    spans = [s for s in (_span_z(lp, x) for x in np.linspace(xa + 0.5, xb - 0.5, 9)) if s]
    return float(np.median([s[0] for s in spans])), float(np.median([s[1] for s in spans]))


def _spirelet(m, x, z, r, y0, y1, cone, stone, trim, slate):
    """An octagonal corner turret from y0 to y1 with a ring and a pointed slate cap `cone` m tall."""
    prims.frustum(m, x, z, r, r, y0, y1, 8, stone, cap=False, phase=math.pi / 8)
    prims.frustum(m, x, z, r * 1.15, r * 1.15, y1 - 0.4, y1 + 0.3, 8, trim, phase=math.pi / 8)
    prims.frustum(m, x, z, r * 1.1, 0.0, y1 + 0.3, y1 + 0.3 + cone, 8, slate, phase=math.pi / 8)


def _dormers(m, xa, xb, z, side, eave, stone, slate, spacing=4.4):
    """A row of small gabled dormers on a roof slope whose eave runs along local x at depth z; side = -1 for the
    front slope (dormer faces -z), +1 for the back."""
    n = max(1, int((xb - xa) / spacing))
    for k in range(n):
        x = xa + (k + 0.5) * (xb - xa) / n
        zin = z - side * 2.6
        za, zc = min(z, zin), max(z, zin)
        prims.box(m, x, (za + zc) / 2, 1.9, zc - za, eave - 0.2, eave + 2.0, stone * 1.04, top=False)
        prims.gable(m, x - 1.1, x + 1.1, za, zc, eave + 2.0, eave + 3.4, stone * 1.04, slate, ridge_axis="z")
        zp = z + side * 0.06
        m.quad((x - 0.55, eave + 0.3, zp), (x + 0.55, eave + 0.3, zp), (x + 0.55, eave + 1.7, zp),
               (x - 0.55, eave + 1.7, zp), DARK, out=(0, 0, side))


# --- Healy Hall --------------------------------------------------------------------------------------------------

def healy(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg 90: local -z = east (Healy Lawn), +x = south
    gneiss = col(params, "wall_colour", "#686A62")
    trim = col(params, "trim_colour", "#A0927A")
    slate = col(params, "roof_colour", "#5E6168")
    spire_c = col(params, "spire_colour", "#4E525A")
    eave = body_top - ground
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    xn = x0 + float(params.get("pavilion_n_m", 21.5))            # north pavilion: x0..xn
    xs = x1 - float(params.get("pavilion_s_m", 25.0))            # south pavilion: xs..x1
    mf, mb = _band(lp, xn, xs)                                  # the main range's front and back faces
    m = Mesh()
    # main range: steep slate hip with a row of dormers on both slopes
    rise = float(params.get("roof_rise_m", 8.5))
    hip(m, xn - 0.5, xs + 0.5, mf - 0.3, mb + 0.3, eave, rise, slate)
    prims.box(m, (xn + xs) / 2, (mf + mb) / 2, xs - xn, mb - mf + 0.9, eave - 0.9, eave, trim, top=False)  # cornice
    # the central clock tower: centred on the porch the footprint pushes out of the front
    probe = np.linspace(xn + 1, xs - 1, 80)
    fronts = np.array([(_span_z(lp, x) or (mf, mb))[0] for x in probe])
    porch = probe[fronts < mf - 1.0]
    tx = float(params.get("tower_x_m", porch.mean() if len(porch) else (xn + xs) / 2))
    tw = float(params.get("tower_w_m", 10.0))
    tz = (fronts.min() if len(porch) else mf - 2.5) + tw / 2
    shaft = float(params.get("tower_m", 40.0))
    spire = float(params.get("spire_m", 61.0))
    prims.box(m, tx, tz, tw, tw, 0, shaft, gneiss * 1.03)
    for sx in (-1, 1):                                          # corner buttresses
        for sz in (-1, 1):
            prims.box(m, tx + sx * (tw / 2 + 0.3), tz + sz * (tw / 2 + 0.3), 1.0, 1.0, 0, shaft - 4.0, gneiss)
    for y in (eave - 0.9, shaft - 0.7):                          # string courses
        prims.box(m, tx, tz, tw + 0.5, tw + 0.5, y, y + 0.7, trim, top=False)
    faces = (((tx - tw / 2, tz - tw / 2), (tx + tw / 2, tz - tw / 2), (0, -1)),
             ((tx + tw / 2, tz + tw / 2), (tx - tw / 2, tz + tw / 2), (0, 1)),
             ((tx - tw / 2, tz + tw / 2), (tx - tw / 2, tz - tw / 2), (-1, 0)),
             ((tx + tw / 2, tz - tw / 2), (tx + tw / 2, tz + tw / 2), (1, 0)))
    for a, b, o in faces:
        lancets(m, a, b, shaft - 8.5, shaft - 3.0, o, 2, 1.5, DARK)          # belfry openings
        lancets(m, a, b, eave + 3.0, eave + 7.0, o, 2, 1.2)
    # front door: a round-arched portal at the tower foot
    zf = tz - tw / 2 - 0.08
    m.quad((tx - 1.6, 0, zf), (tx + 1.6, 0, zf), (tx + 1.6, 4.2, zf), (tx - 1.6, 4.2, zf), DARK, out=(0, 0, -1))
    m.tri((tx - 1.6, 4.2, zf), (tx + 1.6, 4.2, zf), (tx, 5.8, zf), DARK, out=(0, 0, -1))
    # the spire: octagonal slate needle, four clock lucarnes at its foot, corner pinnacles
    r = tw * 0.47
    prims.frustum(m, tx, tz, r, r * 0.2, shaft, spire - 3.0, 8, spire_c, phase=math.pi / 8, cap=False)
    prims.frustum(m, tx, tz, r * 0.2, 0.0, spire - 3.0, spire, 8, spire_c * 0.9, phase=math.pi / 8)
    prims.box(m, tx, tz, 0.25, 0.25, spire, spire + 2.5, trim)                 # finial / cross
    prims.box(m, tx, tz, 1.4, 0.25, spire + 1.4, spire + 1.7, trim)
    lw, lh = tw * 0.42, 5.0
    glow = Mesh()
    for (dx, dz) in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        cx, cz = tx + dx * (r - 0.8), tz + dz * (r - 0.8)
        if dz:
            prims.box(m, cx, cz, lw, 2.4, shaft, shaft + lh, gneiss * 1.05, top=False)
            prims.gable(m, cx - lw / 2 - 0.2, cx + lw / 2 + 0.2, cz - 1.3, cz + 1.3, shaft + lh, shaft + lh + 2.6,
                        gneiss * 1.05, spire_c, ridge_axis="z")
        else:
            prims.box(m, cx, cz, 2.4, lw, shaft, shaft + lh, gneiss * 1.05, top=False)
            prims.gable(m, cx - 1.3, cx + 1.3, cz - lw / 2 - 0.2, cz + lw / 2 + 0.2, shaft + lh, shaft + lh + 2.6,
                        gneiss * 1.05, spire_c, ridge_axis="x")
        cy, cr = shaft + lh * 0.5, lw * 0.32                                     # the clock face
        ox, oz = cx + dx * 1.27, cz + dz * 1.27
        ring = [(math.cos(a) * cr, math.sin(a) * cr) for a in np.linspace(0, 2 * math.pi, 11)]
        gx, gz = ox + dx * 0.05, oz + dz * 0.05                                  # night: the dial lit from behind,
        halo = [(u * 1.3, v * 1.3) for (u, v) in ring]                           # its glow a touch wider and brighter
        for ((ua, va), (ub, vb)), ((ha, ka), (hb, kb)) in zip(zip(ring[:-1], ring[1:]), zip(halo[:-1], halo[1:])):
            if dz:
                m.tri((ox, cy, oz), (ox + ub, cy + vb, oz), (ox + ua, cy + va, oz), trim * 1.2, out=(0, 0, dz))
                glow.tri((gx, cy, gz), (gx + hb, cy + kb, gz), (gx + ha, cy + ka, gz), HEALY_DIAL, out=(0, 0, dz))
            else:
                m.tri((ox, cy, oz), (ox, cy + vb, oz + ub), (ox, cy + va, oz + ua), trim * 1.2, out=(dx, 0, 0))
                glow.tri((gx, cy, gz), (gx, cy + kb, gz + hb), (gx, cy + ka, gz + ha), HEALY_DIAL, out=(dx, 0, 0))
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, tx + sx * (tw / 2 - 0.2), tz + sz * (tw / 2 - 0.2), 0.75, 0.0, shaft - 0.5, shaft + 7.0,
                          4, spire_c, phase=math.pi / 4)
    # end pavilions: tall slate hips, a cross gable to the lawn, pointed turrets on the front corners
    prise = float(params.get("pavilion_rise_m", 12.0))
    for (pa, pb) in ((x0, xn), (xs, x1)):
        pf, pbk = _band(lp, pa, pb)
        hip(m, pa - 0.3, pb + 0.3, pf - 0.3, pbk + 0.3, eave, prise, slate)
        prims.box(m, (pa + pb) / 2, (pf + pbk) / 2, pb - pa + 0.6, pbk - pf + 0.9, eave - 0.9, eave, trim, top=False)
        gw = (pb - pa) * 0.55
        gc = (pa + pb) / 2
        prims.box(m, gc, pf + 3.5, gw, 7.0, eave - 0.5, eave + 1.2, gneiss * 1.04, top=False)
        prims.gable(m, gc - gw / 2, gc + gw / 2, pf - 0.05, pf + 7.0, eave + 1.2, eave + prise * 0.95, gneiss * 1.04,
                    slate, ridge_axis="z")
        prims.box(m, gc, pf - 0.05, 0.3, 0.3, eave + prise * 0.95, eave + prise * 0.95 + 2.2, trim)   # cross
        lancets(m, (gc - gw / 2, pf - 0.1), (gc + gw / 2, pf - 0.1), eave + 1.5, eave + 5.0, (0, -1), 3, 1.2)
        for xc in (pa + 1.3, pb - 1.3):
            _spirelet(m, xc, pf + 1.3, 1.7, eave - 7.0, eave + 4.0, 6.5, gneiss * 1.05, trim, slate)
        for xc in (pa + 1.0, pb - 1.0):
            _spirelet(m, xc, pbk - 1.0, 1.3, eave - 3.0, eave + 2.0, 4.0, gneiss * 1.05, trim, slate)
    # the stair tower at the south-west corner (Riggs Library end)
    rw = float(params.get("riggs_w_m", 6.5))
    rt = float(params.get("riggs_m", eave + 12.0))
    rx, rz = x1 - rw / 2 - 0.5, _band(lp, xs, x1)[1] - rw / 2 + 0.5
    prims.box(m, rx, rz, rw, rw, 0, rt, gneiss * 1.03)
    prims.box(m, rx, rz, rw + 0.5, rw + 0.5, rt - 0.7, rt, trim, top=False)
    for a, b, o in (((rx - rw / 2, rz + rw / 2), (rx - rw / 2, rz - rw / 2), (-1, 0)),
                    ((rx + rw / 2, rz - rw / 2), (rx + rw / 2, rz + rw / 2), (1, 0)),
                    ((rx + rw / 2, rz + rw / 2), (rx - rw / 2, rz + rw / 2), (0, 1))):
        lancets(m, a, b, rt - 6.5, rt - 2.5, o, 2, 1.0, DARK)
    prims.frustum(m, rx, rz, rw * 0.62, 0.0, rt, float(params.get("riggs_spire_m", rt + 17.0)), 8, spire_c,
                  phase=math.pi / 8)
    # dormers on the main range's slopes, either side of the tower
    for (xa, xb) in ((xn + 1.0, tx - tw / 2 - 1.0), (tx + tw / 2 + 1.0, xs - 1.0)):
        _dormers(m, xa, xb, mf + 0.6, -1, eave, gneiss, slate)
    _dormers(m, xn + 1.0, xs - 1.0, mb - 0.6, 1, eave, gneiss, slate)
    # chimneys where the pavilions meet the range
    for xc in (xn + 1.5, xs - 1.5):
        prims.box(m, xc, (mf + mb) / 2, 1.4, 2.4, eave + rise * 0.4, eave + rise + 1.8, gneiss * 0.95)
    out = f.place(m, ground)
    # four storeys of round-headed windows on the extruded body
    footprint_windows(out, poly, ground + 1.6, body_top - 1.4, min_edge=4.0, bay=3.4, storey=4.0, w=1.4, h=2.5,
                      colour=GLASS * 0.8, rows=4, arch=0.7, round_arch=True)
    return night(out, f.place(glow, ground))


# --- Dahlgren Chapel ---------------------------------------------------------------------------------------------

def dahlgren(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg 270: local -z = the west front, +x = north
    brick = col(params, "wall_colour", "#9C4A35")
    trim = col(params, "trim_colour", "#D2C8B4")
    slate = col(params, "roof_colour", "#55585E")
    h = body_top - ground                           # the aisle walls (the extruded body)
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    # the chancel's width (the narrow east part) sets the nave; the wide west part carries the aisles
    back = [s for s in (_span_x(lp, z) for z in np.linspace(z1 - 9, z1 - 4.5, 5)) if s]
    cx0, cx1 = float(np.median([s[0] for s in back])), float(np.median([s[1] for s in back]))
    xc, nw = (cx0 + cx1) / 2, cx1 - cx0
    probe = np.linspace(z0 + 0.5, z1 - 0.5, 60)
    widths = np.array([(lambda s: s[1] - s[0] if s else 0)(_span_x(lp, z)) for z in probe])
    wide = probe[widths > nw + 3.0]
    wz1 = float(wide.max()) if len(wide) else z0 + (z1 - z0) * 0.5
    ends = probe[widths > nw * 0.6]
    nz1 = float(np.percentile(ends, 92)) if len(ends) else z1         # the chancel's east wall (not the apse)
    eave = float(params.get("nave_eave_m", 10.0))
    ridge = float(params.get("ridge_m", 20.0))
    m = Mesh()
    nx0, nx1 = xc - nw / 2, xc + nw / 2
    prims.box(m, xc, (z0 + nz1) / 2, nw, nz1 - z0 - 0.2, h - 0.3, eave, brick, top=False)
    prims.gable(m, nx0 - 0.4, nx1 + 0.4, z0 - 0.3, nz1 + 0.2, eave, ridge, brick, slate, ridge_axis="z")
    # aisles: lean-to slate roofs from the outer walls up to the nave, a side gable each way
    span = _span_x(lp, (z0 + wz1) / 2) or (x0, x1)
    for side, xo in ((-1, span[0]), (1, span[1])):
        xn = nx0 if side < 0 else nx1
        za, zb = z0 + 0.1, wz1
        m.quad((xo, h, za), (xo, h, zb), (xn, eave - 0.6, zb), (xn, eave - 0.6, za), slate, out=(side * 0.6, 1, 0))
        m.tri((xo, h, za), (xn, eave - 0.6, za), (xn, h, za), brick, out=(0, 0, -1))
        m.tri((xo, h, zb), (xn, h, zb), (xn, eave - 0.6, zb), brick, out=(0, 0, 1))
        gz, gw = (z0 + wz1) / 2 + 1.0, min(8.0, (wz1 - z0) * 0.5)
        lo, hi = (xo - 0.2, xn) if side < 0 else (xn, xo + 0.2)
        prims.box(m, (lo + hi) / 2, gz, hi - lo, gw, h - 0.3, h + 0.5, brick, top=False)
        prims.gable(m, lo, hi, gz - gw / 2, gz + gw / 2, h + 0.5, h + 0.5 + gw * 0.75, brick, slate, ridge_axis="x")
        a, b = ((xo - 0.25, gz + gw / 2 - 1), (xo - 0.25, gz - gw / 2 + 1)) if side < 0 else \
            ((xo + 0.25, gz - gw / 2 + 1), (xo + 0.25, gz + gw / 2 - 1))
        lancets(m, a, b, h * 0.45, h + 1.8, (side, 0), 1, gw * 0.42, GLASS * 0.85)
    # west front: the great window in a stone surround, buttresses with copings, the door
    zf = z0 - 0.08
    lancets(m, (xc - 2.9, zf - 0.02), (xc + 2.9, zf - 0.02), h * 0.55, eave + 1.0, (0, -1), 1, 5.0, trim)
    lancets(m, (xc - 2.5, zf - 0.07), (xc + 2.5, zf - 0.07), h * 0.6, eave + 0.6, (0, -1), 1, 4.2, GLASS * 0.85)
    for sx in (nx0 - 0.2, nx1 + 0.2):
        prims.box(m, sx, z0 - 0.4, 1.1, 1.2, 0, eave + 1.5, brick * 0.97, top=False)
        prims.frustum(m, sx, z0 - 0.4, 0.8, 0.0, eave + 1.5, eave + 3.5, 4, trim, phase=math.pi / 4)
    prims.box(m, xc, z0 - 0.06, 0.35, 0.35, ridge - 0.3, ridge + 2.2, trim)               # the cross
    prims.box(m, xc, z0 - 0.06, 1.4, 0.35, ridge + 1.0, ridge + 1.35, trim)
    # the bellcote on the east gable
    prims.box(m, xc, nz1 - 0.6, 1.7, 1.0, ridge - 1.2, ridge + 2.2, trim * 0.95)
    m.quad((xc - 0.45, ridge, nz1 - 1.15), (xc + 0.45, ridge, nz1 - 1.15), (xc + 0.45, ridge + 1.6, nz1 - 1.15),
           (xc - 0.45, ridge + 1.6, nz1 - 1.15), DARK, out=(0, 0, -1))
    prims.frustum(m, xc, nz1 - 0.6, 1.1, 0.0, ridge + 2.2, ridge + 4.0, 4, slate, phase=math.pi / 4)
    # chancel windows and the east window
    for side in (-1, 1):
        xw = xc + side * (nw / 2 + 0.05)
        a, b = ((xw, nz1 - 1.0), (xw, wz1 + 1.0)) if side < 0 else ((xw, wz1 + 1.0), (xw, nz1 - 1.0))
        lancets(m, a, b, h * 0.5, eave - 1.5, (side, 0), max(1, int((nz1 - wz1) / 4.5)), 1.3, GLASS * 0.85)
    lancets(m, (xc + 2.0, nz1 + 0.1), (xc - 2.0, nz1 + 0.1), eave - 2.0, eave + 3.0, (0, 1), 1, 2.6, GLASS * 0.85)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.2, body_top - 0.6, min_edge=4.0, bay=3.6, storey=8.0, w=1.1, h=2.2,
                      colour=GLASS * 0.85, rows=1, arch=0.7)
    return out


def turret(p):
    """A brick stair tower: `sides` 10 (round, conical cap) or 4 (square, pyramid), radius_m, height_m, cap_m."""
    m = Mesh()
    brick = col(p, "colour", "#8A4433")
    trim = col(p, "trim_colour", "#CFC6B4")
    slate = col(p, "roof_colour", "#4E5258")
    n = int(p.get("sides", 10))
    r = float(p.get("radius_m", 2.6))
    h = float(p.get("height_m", 17.0))
    cap = float(p.get("cap_m", 6.0))
    ph = math.pi / 4 if n == 4 else 0.0
    rr = r * (math.sqrt(2) if n == 4 else 1.0)          # a square's half-width r -> its corner radius
    prims.frustum(m, 0, 0, rr, rr, 0, h, n, brick, cap=False, phase=ph)
    prims.frustum(m, 0, 0, rr * 1.08, rr * 1.08, h - 0.6, h, n, trim, cap=False, phase=ph)   # cornice band
    prims.frustum(m, 0, 0, rr * 1.12, 0.0, h, h + cap, n, slate, phase=ph)
    k = 4 if n == 4 else 5                              # windows on alternate faces, three storeys
    for i in range(0, n, max(1, n // k)):
        a0, a1 = ph + 2 * math.pi * i / n, ph + 2 * math.pi * (i + 1) / n
        ax, az = math.cos(a0) * rr, math.sin(a0) * rr
        bx, bz = math.cos(a1) * rr, math.sin(a1) * rr
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        ux, uz = (bx - ax) * 0.18, (bz - az) * 0.18
        ox, oz = math.cos((a0 + a1) / 2) * 0.06, math.sin((a0 + a1) / 2) * 0.06
        for y in (h * 0.3, h * 0.55, h * 0.8):
            m.quad((mx - ux + ox, y, mz - uz + oz), (mx + ux + ox, y, mz + uz + oz),
                   (mx + ux + ox, y + 1.5, mz + uz + oz), (mx - ux + ox, y + 1.5, mz - uz + oz), DARK,
                   out=(mx, 0, mz))
    foot = Point(0, 0).buffer(r, 2) if n != 4 else Polygon([(-r, -r), (r, -r), (r, r), (-r, r)])
    return m, [(foot, h + cap)]


MODELS = {"healy": healy, "dahlgren": dahlgren}
STRUCTURES = {"turret": turret}
