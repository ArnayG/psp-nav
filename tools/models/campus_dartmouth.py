"""Dartmouth College landmark models (`type: model` in tools/campuses/dartmouth.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  baker        Baker Memorial Library (1928, after Independence Hall): a long red-brick Georgian range under a
               slate roof, and on its south front a square brick tower that turns into white-painted wood stages
               (clock stage, an arcaded belfry, an octagonal lantern) and a slender spire, about 61 m (200 ft).
               Opt-in (Dartmouth's own, refs 03-04; Gilman leaves them off): `front_pediment` (a white-edged
               brick pediment on the front wall under the tower, a white pedimented door case on the entrance),
               `urns` round the clock stage and belfry, `spire_colour` (the verdigris cap) and a gilt vane.
  row_hall     Dartmouth Hall (1904 rebuild of the 1784 hall): white clapboard, three storeys under a hipped slate
               roof, pedimented central pavilion and a white belfry cupola (shared with Brown's University Hall).
"""
import math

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
    y0w, y1w, st = ground + 1.2, body_top - 0.8, (h - 2.0) / 3
    span = (y1w - y0w) / 3
    # `arched_top_only` (Gilman): rectangular sashes on the lower two storeys, round heads on the top one only
    bands = [(y0w, y0w + 2 * span, 2, 0.0), (y0w + 2 * span, y1w, 1, 0.5)] if params.get("arched_top_only") \
        else [(y0w, y1w, 3, 0.5)]
    glass = col(params, "window_colour", "#000000") if params.get("window_colour") else GLASS
    for a, b, rows, arch in bands:
        if params.get("window_frame_colour"):     # white-painted sash frames (Gilman): a larger pane behind the glass
            footprint_windows(zm, wpoly, a, b, min_edge=6.0, bay=3.4, storey=st, w=1.75, h=2.9, rows=rows,
                              colour=col(params, "window_frame_colour", "#EAE7DE"), arch=arch * 1.4, round_arch=True,
                              proud=0.03)
        footprint_windows(zm, wpoly, a, b, min_edge=6.0, bay=3.4, storey=st, w=1.3, h=2.4, rows=rows, colour=glass,
                          arch=arch, round_arch=True)
    if params.get("quoins") or params.get("cornice"):     # white stone quoins up the corners, a cornice at the eave
        from shapely.geometry.polygon import orient
        for pg in getattr(wpoly, "geoms", [wpoly]):
            pts = list(orient(pg, sign=1.0).exterior.coords)
            for (ax, az), (bx, bz) in zip(pts, pts[1:]):
                L = math.hypot(bx - ax, bz - az)
                if L < 1.0:
                    continue
                ux, uz = (bx - ax) / L, (bz - az) / L
                ox, oz = uz * 0.02, -ux * 0.02
                nrm = (uz, 0.0, -ux)
                if params.get("cornice"):
                    zm.quad((ax + ox, body_top - 0.7, az + oz), (bx + ox, body_top - 0.7, bz + oz),
                            (bx + ox, body_top + 0.05, bz + oz), (ax + ox, body_top + 0.05, az + oz), wood, out=nrm)
                if params.get("quoins") and L >= 3.0:
                    for (cx, cz), d in (((ax, az), 1), ((bx, bz), -1)):
                        ex, ez = cx + d * ux * 0.8, cz + d * uz * 0.8
                        zm.quad((cx + ox, ground, cz + oz), (ex + ox, ground, ez + oz),
                                (ex + ox, body_top - 0.7, ez + oz), (cx + ox, body_top - 0.7, cz + oz), wood, out=nrm)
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
    spire = col(params, "spire_colour", WHITE) * (1.0 if params.get("spire_colour") else 1.02)
    prims.frustum(m, 0, tz, w3 * 0.4, 0.0, l1, max(l1 + 4.0, top), 8, spire)
    if params.get("spire_colour"):                                             # the gilt vane
        prims.box(m, 0, tz, 0.12, 0.12, top - 0.5, top + 1.6, hexrgb("#C9A44A"))
        prims.box(m, 0.35, tz, 0.9, 0.08, top + 0.9, top + 1.3, hexrgb("#C9A44A"))
    if params.get("urns"):                                                     # urns on the stage corners
        for y, w in ((c1 + 0.6, w3 + 0.8), (b1 + 0.8, w3 + 0.4)):
            for sx in (-1, 1):
                for sz in (-1, 1):
                    ux, uz = sx * (w / 2 - 0.35), tz + sz * (w / 2 - 0.35)
                    prims.frustum(m, ux, uz, 0.22, 0.36, y, y + 0.7, 6, wood)
                    prims.frustum(m, ux, uz, 0.36, 0.0, y + 0.7, y + 1.3, 6, wood)
    if params.get("front_pediment"):
        _baker_front(m, f, poly, h, rise, tw, brick, wood, params)
    out = f.place(m, ground)
    out.extend(zm)
    # night: the four dials lit; `night_wash` (warm / orange / gold) floodlights the tower from the roof up
    glow = Mesh()
    glow_from(glow, m, hexrgb("#2F3A33"), CLOCK_GLOW)
    if params.get("night_wash"):
        wash_box(glow, 0, tz, tw, tw, h, b1, params["night_wash"])
    return night(out, f.place(glow, ground))


def _baker_front(m, f, poly, h, rise, tw, brick, wood, params):
    """Baker's front under the tower (refs 03-04, local coords): on the main front wall a brick pediment with a
    white raking cornice and a white oculus, its base a white entablature; on the entrance jog in front of it a
    white door case (two pilasters, a lintel and a small pediment round the dark door)."""
    from models.campus_bu import _front_reach
    xs = [k * 0.5 for k in range(-12, 13)]
    reach = {x: _front_reach(f, poly, x) for x in xs}
    rf = max(reach.values())
    jog = [x for x in xs if reach[x] >= rf - 0.3]                     # the entrance jog (OSM: 6 m, 3 m proud)
    wall = sorted(reach[x] for x in xs if reach[x] < rf - 1.0)
    zw = -(wall[len(wall) // 2] if wall else rf) - 0.06                # the main front wall's plane
    pw = float(params.get("pediment_w_m", tw + 5.0))
    py0, py1 = h - 0.2, h + rise * 0.8
    prims.box(m, 0, zw - 0.2, pw + 0.6, 0.4, py0 - 0.6, py0, wood)                       # the entablature
    m.tri((-pw / 2, py0, zw - 0.05), (pw / 2, py0, zw - 0.05), (0, py1, zw - 0.05), brick, out=(0, 0, -1))
    for a, b in (((-pw / 2 - 0.4, py0), (0, py1 + 0.35)), ((0, py1 + 0.35), (pw / 2 + 0.4, py0))):
        m.quad((a[0], a[1], zw - 0.25), (b[0], b[1], zw - 0.25), (b[0], b[1] - 0.5, zw - 0.25),
               (a[0], a[1] - 0.5, zw - 0.25), wood, out=(0, 0, -1))                    # the raking cornice
    oy = py0 + (py1 - py0) * 0.4
    for r, z, colour in ((1.0, zw - 0.12, wood), (0.68, zw - 0.15, hexrgb("#2E3236"))):    # the oculus
        rim = prims.ngon(0, oy, r, 12)
        for p0, p1 in zip(rim, rim[1:] + rim[:1]):
            m.tri((0, oy, z), (p0[0], p0[1], z), (p1[0], p1[1], z), colour, out=(0, 0, -1))
    jx0, jx1 = (min(jog), max(jog)) if jog else (-3.0, 3.0)
    jc, jz = (jx0 + jx1) / 2, -rf - 0.06
    dw, dh = 2.0, 3.6
    for sx in (-1, 1):                                                                    # the door case
        prims.box(m, jc + sx * (dw / 2 + 0.45), jz - 0.15, 0.5, 0.3, 0.0, dh + 0.3, wood)
    prims.box(m, jc, jz - 0.2, dw + 1.8, 0.4, dh + 0.3, dh + 0.9, wood)
    m.tri((jc - dw / 2 - 1.0, dh + 0.9, jz - 0.4), (jc + dw / 2 + 1.0, dh + 0.9, jz - 0.4), (jc, dh + 1.9, jz - 0.4),
          wood, out=(0, 0, -1))
    prims.panel_z(m, jc - dw / 2, jc + dw / 2, 0.2, dh, jz - 0.04, hexrgb("#2E3236"))


MODELS = {"baker": baker, "row_hall": university_hall}
