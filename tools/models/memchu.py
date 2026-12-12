"""Memorial Church (original low-poly model): gabled facade with a mosaic suggested by coloured
triangle panels above a porch of three round arches with the portals recessed behind them, a nave, a transept crossing with an octagonal drum, and an apse.
Local frame: facade faces local -z (towards the Inner Quad), origin at the footprint centre.
Dimensions are fitted to the footprint length L (along the nave) and width W (transepts)."""
import math

import numpy as np

from zone_common import Mesh, hexrgb
from models.prims import box, frustum, gable, panel_z

STONE = hexrgb("#D9C3A0")
WALK_TOP = 17.5
PORCH = 5.0           # depth of the arched entrance porch (OSM's outline includes it; the Inner Quad
                      # arcade walk runs through it, ~4 m behind the front)
PIER_D = 1.2        # collider top: midway between the nave eave (14) and ridge (21)
STONE_LIGHT = hexrgb("#E6D5B6")
ROOF = hexrgb("#B4684F")    # weathered terracotta, as zone_style stanford tile_roof
DARK = hexrgb("#3A322C")
WOOD = hexrgb("#7A5636")      # the porch's carved oak doors
GOLD = hexrgb("#D6A93A")
CROSS = hexrgb("#5A4B3D")     # the weathered bronze cross on the gable
MOSAIC = [hexrgb(h) for h in ("#2F5DA8", "#B83A2E", "#3E8A4E", "#E3C25A", "#7A4A9A", "#F2E6C8")]


def _mosaic(m, x0, x1, y0, y1, z, peak, *, n_x=8, n_y=4):
    """Gold field with figures suggested by coloured triangles, in the facade plane z (facing -z).
    Covers the rectangle [x0,x1]x[y0,y1] plus the gable triangle up to `peak`."""
    dx, dy = (x1 - x0) / n_x, (y1 - y0) / n_y
    for i in range(n_x):
        for j in range(n_y):
            xa, ya = x0 + i * dx, y0 + j * dy
            # figures (robed saints) in a band, gold elsewhere
            c1 = MOSAIC[(i * 3 + j) % 5] if 1 <= j <= 2 and 1 <= i <= n_x - 2 else GOLD
            c2 = MOSAIC[(i + 2 * j + 1) % 6] if 1 <= j <= 2 and 1 <= i <= n_x - 2 else GOLD * 0.93
            m.tri((xa, ya, z), (xa + dx, ya, z), (xa + dx, ya + dy, z), c1, out=(0, 0, -1))
            m.tri((xa, ya, z), (xa + dx, ya + dy, z), (xa, ya + dy, z), c2, out=(0, 0, -1))
    # gable field: gold triangle fan with a blue centre (Christ in glory)
    xm = (x0 + x1) / 2
    m.tri((x0, y1, z), (xm, y1, z), (xm, peak, z), GOLD, out=(0, 0, -1))
    m.tri((xm, y1, z), (x1, y1, z), (xm, peak, z), GOLD * 0.95, out=(0, 0, -1))
    w = (x1 - x0) * 0.12
    m.tri((xm - w, y1 + 0.3, z - 0.06), (xm + w, y1 + 0.3, z - 0.06), (xm, y1 + (peak - y1) * 0.7, z - 0.06), MOSAIC[0], out=(0, 0, -1))


def build(L=62.0, W=40.0, *, facade_only=False, mosaic_tex=False, peak=24.0):
    """facade_only: just the front block (porch, mosaic wall, gable, turrets), for the hybrid with the Open Campus
    Map body (tools/stanford_heroes.py). mosaic_tex: the mosaic as S4's two textured elements
    (stanford_ocm_materials.mosaic_facade) instead of coloured triangles."""
    m = Mesh()
    zf, zb = -L / 2, L / 2               # facade / back
    nave_w = max(14.0, W * 0.42)
    fac_w = nave_w + 4.0
    tr_z0, tr_z1 = zf + 0.52 * L, zf + 0.74 * L   # transept span along the nave
    apse_r = nave_w * 0.5
    nave_end = zb - apse_r
    eave, ridge = 14.0, 21.0

    if not facade_only:
        _body(m, L, W, zf, zb, nave_w, tr_z0, tr_z1, apse_r, nave_end, eave, ridge)
    _facade(m, zf, fac_w, mosaic_tex, peak)
    return m


def _body(m, L, W, zf, zb, nave_w, tr_z0, tr_z1, apse_r, nave_end, eave, ridge):
    # nave
    box(m, 0, (zf + 3 + nave_end) / 2, nave_w, nave_end - zf - 3, 0, eave, STONE, top=False)
    gable(m, -nave_w / 2 - 0.4, nave_w / 2 + 0.4, zf + 3, nave_end, eave, ridge, STONE, ROOF, "z", gable_ends=False)
    # transept
    box(m, 0, (tr_z0 + tr_z1) / 2, W, tr_z1 - tr_z0, 0, eave, STONE, top=False)
    gable(m, -W / 2, W / 2, tr_z0 - 0.4, tr_z1 + 0.4, eave, ridge, STONE, ROOF, "x")
    # apse: half 8-gon
    pts = [(math.cos(a) * apse_r, nave_end + math.sin(a) * apse_r) for a in [math.pi * k / 6 for k in range(7)]]
    for (ax, az), (bx, bz) in zip(pts[:-1], pts[1:]):
        out = ((ax + bx) / 2, 0, (az + bz) / 2 - nave_end)
        m.quad((ax, 0, az), (bx, 0, bz), (bx, eave - 1, bz), (ax, eave - 1, az), STONE, out=out)
        m.tri((ax, eave - 1, az), (bx, eave - 1, bz), (0, ridge - 2, nave_end), ROOF, out=(out[0], 2, out[2]))
    m.tri((-apse_r, eave - 1, nave_end), (apse_r, eave - 1, nave_end), (0, ridge - 2, nave_end), STONE, out=(0, 0, -1))
    # crossing: octagonal drum + pyramid roof
    zc = (tr_z0 + tr_z1) / 2
    rc = nave_w * 0.55
    frustum(m, 0, zc, rc, rc, ridge - 2, ridge + 5, 8, STONE_LIGHT, cap=False)
    frustum(m, 0, zc, rc + 0.4, 0.0, ridge + 5, ridge + 10, 8, ROOF)


def _facade(m, zf, fac_w, mosaic_tex, peak):
    # facade: the upper wall (mosaic, gable) stands on a porch of three round arches; the portals
    # are recessed PORCH metres behind the arches (not panels on the front plane)
    fz0, fz1 = zf, zf + 3.0 + PORCH
    crown_y, top_lo = 6.6, 7.4
    box(m, 0, (fz0 + fz1) / 2, fac_w, fz1 - fz0, top_lo, 16.0, STONE, top=True)
    m.quad((-fac_w / 2, top_lo, fz0), (fac_w / 2, top_lo, fz0), (fac_w / 2, top_lo, fz0 + PORCH),
           (-fac_w / 2, top_lo, fz0 + PORCH), STONE * 0.7, out=(0, -1, 0))                  # porch ceiling
    zp = fz0 + PORCH                                                                     # portal wall plane
    box(m, 0, zp + 1.5, fac_w, 3.0, 0, top_lo, STONE * 0.8, top=False)                   # portal wall (in shade)
    pier = 1.5
    span = (fac_w - 4 * pier) / 3
    xs = [-fac_w / 2 + pier / 2 + k * (span + pier) for k in range(4)]
    for k, x in enumerate(xs):
        box(m, x, fz0 + PIER_D / 2, pier, PIER_D, 0, top_lo, STONE_LIGHT, top=False)
    for k in range(3):
        # round (Romanesque) arch: springs half a span below the crown; spandrels fanned from the
        # pier tops, and the intrados runs back through the pier depth
        xa, xb = xs[k] + pier / 2, xs[k + 1] - pier / 2
        xm, r = (xa + xb) / 2, (xb - xa) / 2
        spring = crown_y - r
        pts = [(xm - r * math.cos(math.pi * i / 4), spring + r * math.sin(math.pi * i / 4)) for i in range(5)]
        m.quad((xa, crown_y, fz0), (xb, crown_y, fz0), (xb, top_lo, fz0), (xa, top_lo, fz0), STONE_LIGHT, out=(0, 0, -1))
        for i in range(2):
            m.tri((xa, crown_y, fz0), (*pts[i], fz0), (*pts[i + 1], fz0), STONE_LIGHT, out=(0, 0, -1))
            m.tri((xb, crown_y, fz0), (*pts[2 + i], fz0), (*pts[3 + i], fz0), STONE_LIGHT, out=(0, 0, -1))
        for (xa_, ya_), (xb_, yb_) in zip(pts[:-1], pts[1:]):
            mx, my = (xa_ + xb_) / 2 - xm, (ya_ + yb_) / 2 - spring
            m.quad((xa_, ya_, fz0), (xb_, yb_, fz0), (xb_, yb_, fz0 + PIER_D), (xa_, ya_, fz0 + PIER_D),
                   STONE * 0.84, out=(-mx, -my, 0))
        # the portal behind it: a carved-wood double door under a gold mosaic tympanum, framed in
        # light stone, in the back wall of the porch
        w, hd = (1.4, 3.6) if k == 1 else (1.0, 3.1)
        zd = zp - 0.10
        panel_z(m, xm - w - 0.35, xm + w + 0.35, 0.0, hd, zp - 0.05, STONE_LIGHT)                 # jamb frame
        panel_z(m, xm - w, xm, 0.0, hd, zd, WOOD)
        panel_z(m, xm, xm + w, 0.0, hd, zd, WOOD * 0.88)
        _fan_z(m, xm, hd, w, zd, GOLD * 0.92)
    m.tri((-fac_w / 2, 16, fz0), (fac_w / 2, 16, fz0), (0, peak, fz0), STONE, out=(0, 0, -1))
    m.tri((-fac_w / 2, 16, fz1), (fac_w / 2, 16, fz1), (0, peak, fz1), STONE, out=(0, 0, 1))
    m.quad((-fac_w / 2, 16, fz0), (0, peak, fz0), (0, peak, fz1), (-fac_w / 2, 16, fz1), ROOF, out=(-1, 1, 0))
    m.quad((fac_w / 2, 16, fz0), (0, peak, fz0), (0, peak, fz1), (fac_w / 2, 16, fz1), ROOF, out=(1, 1, 0))
    # facade side turrets: short stone pinnacles just over the gable's shoulders (the street views from the Inner Quad;
    # tall red cones up to the gable peak read as a castle), and the cross on the gable apex
    for sx in (-1, 1):
        x = sx * (fac_w / 2 + 1.2)
        box(m, x, fz0 + PORCH + 1.5, 2.6, 3.0, 0, 16.6, STONE_LIGHT)
        frustum(m, x, fz0 + PORCH + 1.5, 1.7, 0.0, 16.6, 18.8, 4, STONE * 0.94, phase=math.pi / 4)
    zc = fz0 + 0.5
    box(m, 0.0, zc, 0.36, 0.36, peak - 0.3, peak + 2.6, CROSS)
    box(m, 0.0, zc, 1.5, 0.36, peak + 1.55, peak + 1.9, CROSS)
    # the mosaic fills the wall between the porch and the gable, and the gable itself
    zm = fz0 - 0.12
    panel_z(m, -fac_w / 2 + 0.6, fac_w / 2 - 0.6, top_lo + 0.1, top_lo + 0.6, zm, STONE_LIGHT)     # cornice band
    if mosaic_tex:
        from stanford_ocm_materials import mosaic_facade
        mosaic_facade(m, -fac_w / 2 + 1.0, fac_w / 2 - 1.0, top_lo + 0.7, 15.6, zm, peak - 1.2)
    else:
        _mosaic(m, -fac_w / 2 + 1.0, fac_w / 2 - 1.0, top_lo + 0.7, 15.6, zm, peak - 1.2)


def _fan_z(m, xm, y0, r, z, col, segs=4, facing=-1):
    """Half disc (radius r, centre (xm, y0)) standing on y0 in the plane z, facing +-z."""
    pts = [(xm - r * math.cos(math.pi * i / segs), y0 + r * math.sin(math.pi * i / segs)) for i in range(segs + 1)]
    for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:]):
        m.tri((xm, y0, z), (xa, ya, z), (xb, yb, z), col, out=(0, 0, facing))


def porch_layout(L=62.0, W=40.0):
    """Local-frame (x, z) rectangles: the walkable porch strip across the whole front, and the
    porch piers (collider posts). Same frame as build()."""
    zf = -L / 2
    nave_w = max(14.0, W * 0.42)
    fac_w = nave_w + 4.0
    pier = 1.5
    span = (fac_w - 4 * pier) / 3
    xs = [-fac_w / 2 + pier / 2 + k * (span + pier) for k in range(4)]
    strip = [(-W, zf - 3.0), (W, zf - 3.0), (W, zf + PORCH - 0.3), (-W, zf + PORCH - 0.3)]
    piers = [[(x - pier / 2, zf), (x + pier / 2, zf), (x + pier / 2, zf + PIER_D), (x - pier / 2, zf + PIER_D)] for x in xs]
    return strip, piers


def fit_from_footprint(poly_xz, quad_center_xz):
    """-> (cx, cz, yaw_deg, L, W) for a church footprint: long axis is the nave, the facade end is
    the one nearer to the Inner Quad centre."""
    mrr = poly_xz.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)[:4]
    e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1])
    e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    ax = e1 if l1 >= l2 else e2
    L, W = max(l1, l2), min(l1, l2)
    ux, uz = ax[0] / max(L, 1e-9), ax[1] / max(L, 1e-9)
    cen = poly_xz.centroid
    qx, qz = quad_center_xz
    if (qx - cen.x) * ux + (qz - cen.y) * uz < 0:
        ux, uz = -ux, -uz
    # facade direction (ux, uz) in zone coords -> compass yaw (north = -z, east = +x)
    yaw = math.degrees(math.atan2(ux, -uz))
    return cen.x, cen.y, yaw, L, W


FLOOD = hexrgb("#FFCB8C")      # the floodlights' warm gold
FLOOD_GAIN = 0.46              # added at the foot of the mosaic, centre (emissive blends additively)


def floodlights(L, W, peak=24.0, n_x=8, n_y=4, n_gable=4):
    """The floodlit mosaic for the emissive pass: one warm wash over the mosaic wall and gable, brightest at the
    foot and centre (lamps on the porch roof) and falling off upwards and to the sides, per vertex on a fine grid.
    It adds to the mosaic below: the coarse coloured cells it used to be drew as large flat triangles over the
    textured mosaic at night (r20 republish capture)."""
    fac_w = max(14.0, W * .42) + 4.0
    x0, x1, y0, y1, top = -fac_w / 2 + 1, fac_w / 2 - 1, 8.1, 15.6, peak - 1.2
    z, hw = -L / 2 - .23, (x1 - x0) / 2

    def lit(x, y):
        fall = 1.0 - 0.55 * (y - y0) / (top - y0) - 0.35 * (x / hw) ** 2
        return FLOOD * FLOOD_GAIN * max(0.15, fall)

    m = Mesh()
    ys = list(np.linspace(y0, y1, n_y + 1)) + list(np.linspace(y1, top, n_gable + 1)[1:])
    half = [hw if y <= y1 + 1e-6 else hw * (top - y) / (top - y1) for y in ys]
    for j in range(len(ys) - 1):
        ya, yb, ha, hb = ys[j], ys[j + 1], half[j], half[j + 1]
        for i in range(n_x):
            ta, tb = -1 + 2 * i / n_x, -1 + 2 * (i + 1) / n_x
            a, b = (ta * ha, ya, z), (tb * ha, ya, z)
            c, d = (tb * hb, yb, z), (ta * hb, yb, z)
            cols = np.array([lit(p[0], p[1]) for p in (a, b, c, d)])
            if hb < 1e-6:           # the gable's apex row: a fan of triangles to the peak
                m.tri(a, b, c, cols[:3], out=(0, 0, -1))
                continue
            m.quad(a, b, c, d, cols, out=(0, 0, -1))
    return m
