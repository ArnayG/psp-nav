"""Dartmouth College landmark models (`type: model` in tools/campuses/dartmouth.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  baker        Baker Memorial Library (1928, after Independence Hall): a long red-brick Georgian range under a
               slate roof, and on its south front a square brick tower that turns into white-painted wood stages
               (clock stage, an arcaded belfry, an octagonal lantern) and a slender spire, about 61 m (200 ft).
  row_hall     Dartmouth Hall (1904 rebuild of the 1784 hall): white clapboard, three storeys under a hipped slate
               roof, pedimented central pavilion and a white belfry cupola (shared with Brown's University Hall).
"""
from models import prims
from models.campus_brown import university_hall
from models.campus_kit import CLOCK_GLOW, GLASS, Frame, body_roof, col, footprint_windows, glow_from, night, wash_box
from zone_common import Mesh, hexrgb

WHITE = "#EAE7DE"
IVORY = hexrgb("#EDE4CC")


def baker(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 180: the tower and entrance face the Green
    brick = col(params, "wall_colour", "#8C4A38")
    slate = col(params, "roof_colour", "#4E5358")
    wood = col(params, "trim_colour", WHITE)
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 5.0))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape="hipped")
    # a footprint jogged by pilasters (Gilman's 3 m bays) has no edge long enough: window a simplified outline
    simp = float(params.get("window_simplify_m", 0.0))
    wpoly = poly.buffer(0.15, join_style=2).simplify(simp) if simp else poly
    footprint_windows(zm, wpoly, ground + 1.2, body_top - 0.8, min_edge=6.0, bay=3.4, storey=(h - 2.0) / 3, w=1.3,
                      h=2.4, rows=3, colour=GLASS, arch=0.5, round_arch=True)
    m = Mesh()
    front = f.reach(0, -1)
    tw = float(params.get("tower_w_m", 9.0))
    top = float(params.get("tower_m", 61.0))
    tz = -front + float(params.get("tower_from_front_m", tw / 2))     # the tower's centre, back from the front
    brick_top = h + rise + 4.0
    prims.box(m, 0, tz, tw, tw, 0, brick_top, brick)
    prims.box(m, 0, tz, tw + 0.6, tw + 0.6, brick_top, brick_top + 0.7, wood)
    # clock stage (white wood, a clock face a side)
    c0, c1 = brick_top + 0.7, brick_top + 6.5
    w2 = tw * 0.82
    prims.box(m, 0, tz, w2, w2, c0, c1, wood)
    for k in range(4):
        mm = Mesh()
        cy, r = (c0 + c1) / 2, w2 * 0.3
        rim = prims.ngon(0, cy, r, 12)
        for a, b in zip(rim, rim[1:] + rim[:1]):
            mm.tri((0, cy, -w2 / 2 - 0.06), (a[0], a[1], -w2 / 2 - 0.06), (b[0], b[1], -w2 / 2 - 0.06),
                   hexrgb("#2F3A33"), out=(0, 0, -1))
        m.extend(mm.transformed(yaw_deg=90 * k, tz=tz))
    # arcaded belfry: corner posts round a dark core, a balustrade
    b0, b1 = c1 + 0.4, c1 + 7.0
    w3 = w2 * 0.86
    prims.box(m, 0, tz, w3 + 0.8, w3 + 0.8, c1, c1 + 0.6, wood)
    prims.box(m, 0, tz, w3 - 1.2, w3 - 1.2, b0, b1, hexrgb("#2E3236"))
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (w3 / 2 - 0.4), tz + sz * (w3 / 2 - 0.4), 0.8, 0.8, b0, b1, wood)
    prims.box(m, 0, tz, w3 + 0.4, w3 + 0.4, b1, b1 + 0.8, wood)
    # octagonal lantern and spire
    l0, l1 = b1 + 0.8, b1 + 5.5
    prims.frustum(m, 0, tz, w3 * 0.38, w3 * 0.36, l0, l1, 8, wood, cap=False)
    prims.frustum(m, 0, tz, w3 * 0.4, 0.0, l1, max(l1 + 4.0, top), 8, wood * 1.02)
    out = f.place(m, ground)
    out.extend(zm)
    # night: the four dials lit; `night_wash` (warm / orange / gold) floodlights the tower from the roof up
    glow = Mesh()
    glow_from(glow, m, hexrgb("#2F3A33"), CLOCK_GLOW)
    if params.get("night_wash"):
        wash_box(glow, 0, tz, tw, tw, h, b1, params["night_wash"])
    return night(out, f.place(glow, ground))


MODELS = {"baker": baker, "row_hall": university_hall}
