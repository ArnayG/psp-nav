"""Georgia Tech landmark models (`type: model` / structures in tools/campuses/gatech.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D / Street View (visual reference only):
  techtower  Tech Tower (1888, the Lettie Pate Whitehead Evans Administration Building's tower): a square red
             brick shaft with stone string courses, a tall round-arched stage, a triple-window top stage and a
             corbelled cornice, the gold TECH letters standing on the cornice on all four faces (lit
             gold at night: campus_kit.night), and the steep
             pale slate pyramid roof with small gablets and a finial; pinned on the Evans building, whose
             grey slate hip it also roofs.
  dodd       (structure) Bobby Dodd Stadium at Historic Grant Field: the field sunk in a bowl of grey aluminium stands, the
             deep west stand under its press-box block, the double-deck north end, the lower east and south
             stands, red brick outer walls.
  campanile  (structure) the Kessler Campanile (1996): a slender tapering stainless steel spire, banded by
             its stacked plates, on a stepped pyramid base in the Campanile Fountain plaza.
"""
import math

import numpy as np
from shapely.geometry import Polygon

from models import prims
from models.campus_kit import DARK, GLASS, body_roof, col, glow_quad, night
from zone_common import Mesh

# TECH in strokes on a unit cell (x right, y up): (x0, y0, x1, y1) with stroke widths sx, sy
def _glyph(ch, sx, sy):
    h = (0.5 - sy / 2, 0.5 + sy / 2)
    return {
        "T": [(0, 1 - sy, 1, 1), (0.5 - sx / 2, 0, 0.5 + sx / 2, 1 - sy)],
        "E": [(0, 0, sx, 1), (sx, 1 - sy, 1, 1), (sx, h[0], 0.82, h[1]), (sx, 0, 1, sy)],
        "C": [(0, 0, sx, 1), (sx, 1 - sy, 1, 1), (sx, 0, 1, sy)],
        "H": [(0, 0, sx, 1), (1 - sx, 0, 1, 1), (sx, h[0], 1 - sx, h[1])],
    }[ch]


def _sign(m, centre, t, n, y0, word, lw, lh, gap, stroke, colour, glow=None, glow_colour=None):
    """`word` in flat letter strokes on the vertical plane through `centre` (x, z), n = out, t = the reader's
    right as seen from outside."""
    total = len(word) * lw + (len(word) - 1) * gap
    u0 = -total / 2
    sx, sy = stroke / lw, stroke / lh
    for i, ch in enumerate(word):
        ul = u0 + i * (lw + gap)
        for a0, b0, a1, b1 in _glyph(ch, sx, sy):
            pts = []
            for u, v in ((a0, b0), (a1, b0), (a1, b1), (a0, b1)):
                du = ul + u * lw
                pts.append((centre[0] + t[0] * du, y0 + v * lh, centre[1] + t[1] * du))
            m.quad(*pts, colour, out=(n[0], 0, n[1]))
            if glow is not None:                # the bulbs: the same strokes again in the night overlay
                glow_quad(glow, *pts, glow_colour, (n[0], 0, n[1]))


def _arch_window(m, a, b, y0, y1, out, colour=GLASS):
    """One round-headed window spanning a->b (x, z) from y0 to the springing at y1, a 3-step head."""
    on = math.hypot(*out)
    ox, oz = out[0] / on * 0.07, out[1] / on * 0.07
    nrm = (out[0] / on, 0.0, out[1] / on)
    ax, az = a[0] + ox, a[1] + oz
    bx, bz = b[0] + ox, b[1] + oz
    m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), colour, out=nrm)
    w = math.hypot(bx - ax, bz - az)
    cx, cz = (ax + bx) / 2, (az + bz) / 2
    prev = (ax, y1, az)
    for k in range(1, 4):
        th = math.pi * k / 4
        p = (cx - (bx - ax) / 2 * math.cos(th), y1 + w / 2 * math.sin(th), cz - (bz - az) / 2 * math.cos(th))
        m.tri(prev, p, (cx, y1, cz), colour, out=nrm)
        prev = p
    m.tri(prev, (bx, y1, bz), (cx, y1, cz), colour, out=nrm)


def techtower(poly, ground, body_top, params, stone, roof):
    """Pinned on the Evans building: its grey slate hip over the extruded brick body, and the tower standing at
    `tower_offset_m` [x east, z south] from the footprint centroid (OSM's tower building:part)."""
    brick = col(params, "wall_colour", "#A24A37")
    trim = col(params, "trim_colour", "#D8CDB6")
    slate = col(params, "roof_colour", "#8F969B")
    tslate = col(params, "tower_roof_colour", "#9DAEB4")
    gold = col(params, "sign_colour", "#F6D57E")
    lit = col(params, "sign_glow_colour", "#D9A246")
    m = Mesh()
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 6.0)), slate, brick)       # zone coords
    c = poly.centroid
    dx, dz = params.get("tower_offset_m", (0.0, 0.0))
    cx, cz = c.x + dx, c.y + dz
    ring = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:4]
    e = ring[1] - ring[0]
    yaw = math.atan2(e[1], e[0])
    w = float(params.get("tower_w_m", 7.8))
    shaft = float(params.get("tower_m", 30.0))
    peak = float(params.get("roof_top_m", 42.0))
    eave = body_top - ground
    t, glow = Mesh(), Mesh()
    hw = w / 2
    prims.box(t, 0, 0, w, w, 0, shaft, brick, top=False)
    for y in (eave - 0.6, eave + 6.6, shaft - 4.2):                                   # stone string courses
        prims.box(t, 0, 0, w + 0.35, w + 0.35, y, y + 0.45, trim, top=False)
    prims.box(t, 0, 0, w + 0.5, w + 0.5, shaft - 1.6, shaft - 0.9, brick * 0.92, top=False)      # corbel table
    prims.box(t, 0, 0, w + 0.9, w + 0.9, shaft - 0.9, shaft, trim, top=True, top_col=tslate * 0.9)  # cornice
    faces = (((-hw, -hw), (hw, -hw), (0, -1)), ((hw, -hw), (hw, hw), (1, 0)),
             ((hw, hw), (-hw, hw), (0, 1)), ((-hw, hw), (-hw, -hw), (-1, 0)))
    for a, b, o in faces:
        ux, uz = (b[0] - a[0]) / w, (b[1] - a[1]) / w

        def at(s_):
            return (a[0] + ux * s_, a[1] + uz * s_)
        _arch_window(t, at(w * 0.3), at(w * 0.7), eave + 0.6, eave + 4.6, o)       # tall arched stage
        for k in range(3):                                                         # triple top-stage windows
            t0 = w * (0.22 + 0.2 * k)
            _arch_window(t, at(t0), at(t0 + w * 0.16), shaft - 3.7, shaft - 2.2, o, DARK)
        mid = ((a[0] + b[0]) / 2 + o[0] * 0.62, (a[1] + b[1]) / 2 + o[1] * 0.62)
        _sign(t, mid, (-ux, -uz), o, shaft + 0.15, "TECH", w * 0.19, 1.9, w * 0.05, 0.36, gold, glow, lit)   # on the cornice
        g0, g1 = at(w * 0.32), at(w * 0.68)                                        # a gablet on each roof face
        gm = ((g0[0] + g1[0]) / 2 + o[0] * 0.05, (g0[1] + g1[1]) / 2 + o[1] * 0.05)
        t.tri((g0[0], shaft + 2.3, g0[1]), (g1[0], shaft + 2.3, g1[1]), (gm[0], shaft + 4.6, gm[1]), trim * 0.95,
              out=(o[0], 0, o[1]))
    prims.frustum(t, 0, 0, (hw + 0.55) * math.sqrt(2), (hw - 0.3) * math.sqrt(2), shaft, shaft + 1.0, 4, tslate,
                  phase=math.pi / 4, cap=False)                                    # eave flare
    prims.frustum(t, 0, 0, (hw - 0.3) * math.sqrt(2), 0.0, shaft + 1.0, peak, 4, tslate, phase=math.pi / 4)
    prims.box(t, 0, 0, 0.25, 0.25, peak - 0.4, peak + 2.2, trim * 0.7, top=True)   # finial
    place = dict(yaw_deg=math.degrees(yaw), tx=cx, ty=ground, tz=cz)
    m.extend(t.transformed(**place))
    return night(m, glow.transformed(**place))       # the TECH letters glow gold after dark


def dodd(p):
    """The stands as sloped seating from the field's apron out to brick outer walls (local: x east, z south)."""
    seats = col(p, "seat_colour", "#B9BEC3")
    aisle = col(p, "aisle_colour", "#8C9298")
    brick = col(p, "wall_colour", "#8E4A3A")
    glass = col(p, "press_colour", "#5E6E7C")
    roof_c = col(p, "roof_colour", "#DADDDF")
    W, L = p.get("size_m", (161.0, 238.0))
    x0, x1, z0, z1 = -W / 2, W / 2, -L / 2, L / 2
    fx0, fx1, fz0, fz1 = p.get("field_box_m", (-19.0, 38.0, -53.0, 64.0))               # field + apron
    hw_, hn_, he_, hs_ = p.get("stand_m", (30.0, 27.0, 24.0, 11.0))                      # W N E S heights
    m = Mesh()
    lo = 1.2
    inner = {"w": ((fx0, fz1), (fx0, fz0)), "n": ((fx0, fz0), (fx1, fz0)),
             "e": ((fx1, fz0), (fx1, fz1)), "s": ((fx1, fz1), (fx0, fz1))}
    outer = {"w": ((x0, z1), (x0, z0)), "n": ((x0, z0), (x1, z0)),
             "e": ((x1, z0), (x1, z1)), "s": ((x1, z1), (x0, z1))}
    hts = {"w": hw_, "n": hn_, "e": he_, "s": hs_}
    outs = {"w": (-1, 0), "n": (0, -1), "e": (1, 0), "s": (0, 1)}
    order = ["w", "n", "e", "s"]
    cols = []
    for i, k in enumerate(order):
        (ia, ib), (oa, ob), h, o = inner[k], outer[k], hts[k], outs[k]
        n = 5                                   # seating rake in bands, darker cross-aisle risers between
        for j in range(n):
            t0, t1 = j / n, (j + 1) / n
            pp = [(ia[0] + (oa[0] - ia[0]) * t, lo + (h - lo) * t, ia[1] + (oa[1] - ia[1]) * t) for t in (t0, t1)]
            qq = [(ib[0] + (ob[0] - ib[0]) * t, lo + (h - lo) * t, ib[1] + (ob[1] - ib[1]) * t) for t in (t0, t1)]
            m.quad(pp[0], qq[0], qq[1], pp[1], seats if j % 2 == 0 else seats * 0.94, out=(-o[0], 1.0, -o[1]))
            if j:
                m.quad(pp[0], qq[0], (qq[0][0], qq[0][1] + 0.6, qq[0][2]), (pp[0][0], pp[0][1] + 0.6, pp[0][2]),
                       aisle, out=(-o[0], 0, -o[1]))
        m.quad((oa[0], 0, oa[1]), (ob[0], 0, ob[1]), (ob[0], h, ob[1]), (oa[0], h, oa[1]), brick, out=(o[0], 0, o[1]))
        m.quad((ia[0], 0, ia[1]), (ib[0], 0, ib[1]), (ib[0], lo, ib[1]), (ia[0], lo, ia[1]), brick * 0.8,
               out=(-o[0], 0, -o[1]))
        nk = order[(i + 1) % 4]                 # the corner seam where two rakes of different height meet
        if abs(h - hts[nk]) > 0.1:
            m.tri((ib[0], lo, ib[1]), (ob[0], h, ob[1]), (ob[0], hts[nk], ob[1]), brick * 0.9,
                  out=(o[0] + outs[nk][0], 0, o[1] + outs[nk][1]), two_sided=True)
        cols.append((Polygon([ia, ib, ob, oa]), h))
    pz0, pz1 = fz0 + 8, fz1 - 8                 # the west stand's press box; the north end's upper-deck canopy
    prims.box(m, x0 + 7, (pz0 + pz1) / 2, 12, pz1 - pz0, hw_, hw_ + 8.0, glass, top=False)
    prims.box(m, x0 + 7, (pz0 + pz1) / 2, 12.6, pz1 - pz0 + 0.6, hw_ + 8.0, hw_ + 8.8, roof_c, top=True)
    nx0, nx1 = fx0 - 10, fx1 + 10
    m.quad((nx0, hn_ + 5, z0 + 2), (nx1, hn_ + 5, z0 + 2), (nx1, hn_ + 4, z0 + 20), (nx0, hn_ + 4, z0 + 20), roof_c,
           out=(0, 1, 0), two_sided=True)
    for x in np.linspace(nx0 + 4, nx1 - 4, 5):
        prims.box(m, x, z0 + 3, 0.6, 0.6, hn_, hn_ + 5, aisle, top=False)
    return m, cols


def campanile(p):
    """The Kessler Campanile: tapering banded steel spire on a stepped pyramid base."""
    m = Mesh()
    steel = col(p, "colour", "#5B6066")
    band = col(p, "band_colour", "#80868C")
    base = col(p, "base_colour", "#6A6E72")
    h = float(p.get("height_m", 24.4))
    r0 = float(p.get("base_r_m", 0.6))
    for k, (rr, y0, y1) in enumerate(((2.2, 0.0, 0.7), (1.7, 0.7, 1.4), (1.25, 1.4, 2.1), (0.95, 2.1, 2.8))):   # stepped base
        prims.frustum(m, 0, 0, rr * math.sqrt(2), rr * math.sqrt(2) * 0.92, y0, y1, 4, base * (1 - 0.04 * k),
                      phase=math.pi / 4)
    n = 6                                                   # banded shaft: the stacked plates read as stripes
    ys = np.linspace(2.8, h, n + 1)
    rs = np.linspace(r0, 0.06, n + 1)
    for k in range(n):
        prims.frustum(m, 0, 0, rs[k] * math.sqrt(2), rs[k + 1] * math.sqrt(2) if k < n - 1 else 0.0,
                      ys[k], ys[k + 1], 4, steel if k % 2 == 0 else band, phase=math.pi / 4, cap=False)
    foot = Polygon([(-2.2, -2.2), (2.2, -2.2), (2.2, 2.2), (-2.2, 2.2)])
    return m, [(foot, h)]


MODELS = {"techtower": techtower}
STRUCTURES = {"campanile": campanile, "dodd": dodd}
