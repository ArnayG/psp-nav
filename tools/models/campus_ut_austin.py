"""UT Austin landmark models (`type: model` / `type: model` structures in tools/campuses/ut-austin.yaml).

Our own low-poly geometry from public facts (Paul Cret's 1937 Main Building and Tower: 307 ft / 94 m) and
Google 3D aerials viewed as reference only:
  main_building  cream limestone Main Building under a low red-tile hip roof, arcaded south entrance with a
                 balustraded terrace, and the Tower: a square shaft with recessed window strips, gold clock faces,
                 a cornice balcony, a tall three-bay belfry of piers, an entablature, an upper stage and a small
                 lantern. The tower stands where OSM maps it (parameter tower_offset_m, east/south of the
                 footprint centroid, from the OSM "UT Tower" building:part).
  sutton_hall    Sutton Hall (Cass Gilbert, 1918): Mediterranean Renaissance, a cream limestone ground storey of
                 round-arched windows under three storeys of buff brick with tall sashes, a polychrome terra cotta
                 frieze under very deep bracketed eaves, a low red tile hip.
  littlefield    Littlefield Fountain (1933): a keyhole basin (round lower pool, narrower upper pool) with the
                 bronze group at its north end against a low limestone wall with side steps.
"""
import math

import shapely
import shapely.affinity
import shapely.geometry

from models import prims
from models.campus_kit import (CLOCK_GLOW, DARK, Frame, body_roof, box_windows, col, footprint_windows, glow_from, night,
                              wash_box)
from zone_common import Mesh, earcut_polygon, hexrgb

GOLD = hexrgb("#C8A24C")


def _strips(m, w, d, y0, y1, n, colour):
    """n recessed vertical window strips on each face of a w x d shaft (local, centred)."""
    for k in range(n):
        u = (k - (n - 1) / 2) / n
        for sz in (-1, 1):
            z = sz * (d / 2 + 0.03)
            x0, x1 = u * w - w * 0.045, u * w + w * 0.045
            m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), colour, out=(0, 0, sz))
        for sx in (-1, 1):
            x = sx * (w / 2 + 0.03)
            z0, z1 = u * d - d * 0.045, u * d + d * 0.045
            m.quad((x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0), colour, out=(sx, 0, 0))


def _clock(m, w, d, y, r, face, rim):
    for sz in (-1, 1):
        z = sz * (d / 2 + 0.06)
        pts = prims.ngon(0, y, r, 12)
        for a, b in zip(pts, pts[1:] + pts[:1]):
            m.tri((0, y, z), (a[0], a[1], z), (b[0], b[1], z), face, out=(0, 0, sz))
        prims.box(m, 0, z, r * 2.3, 0.1, y - r * 1.15, y - r * 1.0, rim)
    for sx in (-1, 1):
        x = sx * (w / 2 + 0.06)
        pts = prims.ngon(0, y, r, 12)
        for a, b in zip(pts, pts[1:] + pts[:1]):
            m.tri((x, y, 0), (x, a[1], a[0]), (x, b[1], b[0]), face, out=(sx, 0, 0))


def tower(m, base, params, lime, trim):
    """The Tower in local coords centred on its axis; base = its foot (y). Returns its night glow (local)."""
    w, d = float(params.get("shaft_w_m", 18.6)), float(params.get("shaft_d_m", 16.4))
    top = float(params.get("tower_top_m", 94.0))
    shaft = base + float(params.get("shaft_top_m", 66.0)) - (94.0 - top)
    prims.box(m, 0, 0, w + 2.4, d + 2.4, base, base + 26.0, lime * 0.98)                 # the lower stage in the building
    # its exterior faces (north = local +z, and the sides over the light courts): library stack windows
    box_windows(m, 0, 0, w + 2.46, d + 2.46, base + 1.0, base + 25.0, faces="sew", bay=3.6, storey=4.8,
                h=2.6, margin=1.6)
    prims.box(m, 0, 0, w, d, base + 26.0, shaft, lime)
    _strips(m, w, d, base + 28.0, shaft - 7.5, 3, hexrgb("#5E5A52"))
    _clock(m, w, d, shaft - 3.6, min(w, d) * 0.17, GOLD, DARK)
    prims.box(m, 0, 0, w + 1.6, d + 1.6, shaft, shaft + 1.0, trim)                     # balcony cornice
    prims.box(m, 0, 0, w + 1.0, d + 1.0, shaft + 1.0, shaft + 1.8, lime * 0.96)         # balustrade
    bw, bd = w * 0.83, d * 0.84
    b0, b1 = shaft + 1.8, shaft + 13.0
    prims.box(m, 0, 0, bw * 0.62, bd * 0.62, b0, b1, DARK)                              # the open belfry's dark core
    for sx in (-1, 1):                                                                 # corner + middle piers
        for sz in (-1, 1):
            prims.box(m, sx * bw * 0.43, sz * bd * 0.43, bw * 0.14, bd * 0.14, b0, b1, lime)
        for k in (-1, 1):
            prims.box(m, sx * bw * 0.48, k * bd * 0.16, 0.9, 1.4, b0, b1, lime * 1.03)
            prims.box(m, k * bw * 0.16, sx * bd * 0.48, 1.4, 0.9, b0, b1, lime * 1.03)
    prims.box(m, 0, 0, bw + 0.8, bd + 0.8, b1, b1 + 2.2, trim)                          # entablature
    u1 = b1 + 2.2 + 6.0
    prims.box(m, 0, 0, w * 0.64, d * 0.68, b1 + 2.2, u1, lime)                          # upper stage
    prims.box(m, 0, 0, w * 0.70, d * 0.74, u1, u1 + 0.8, trim)
    lr = min(w, d) * 0.17                                                               # small lantern
    prims.frustum(m, 0, 0, lr, lr, u1 + 0.8, base + top - 2.2, 8, lime * 1.02)
    prims.frustum(m, 0, 0, lr * 1.1, 0.0, base + top - 2.2, base + top, 8, trim)
    # night: the gold dials lit and every stage floodlit, warm white by default or burnt orange as on game
    # nights (`night_wash: orange`)
    glow = Mesh()
    glow_from(glow, m, GOLD, CLOCK_GLOW)
    kind = params.get("night_wash", "warm")
    for w_, d_, y0, y1 in ((w, d, base + 26.0, shaft), (bw, bd, b0, b1), (w * 0.64, d * 0.68, b1 + 2.2, u1)):
        wash_box(glow, 0, 0, w_, d_, y0, y1, kind, flood=False)   # its floods stand on the roofs: no light 26 m up
    return glow


def main_building(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, {**params, "snap_front": True})
    lime = col(params, "stone_colour", "#D2C6B0")
    trim = col(params, "trim_colour", "#DCD2BF")
    tile = col(params, "roof_colour", "#AD5E48")
    h = body_top - ground
    world = Mesh()
    tx, tz = params.get("tower_offset_m", [0.0, 0.0])
    c = poly.centroid
    # red-tile hips on the wings; the central block round the Tower is flat-roofed (Google 3D)
    fx, fz = params.get("flat_core_m", [30.0, 22.0])
    core = shapely.affinity.rotate(shapely.geometry.box(-fx, -fz, fx, fz), f.yaw, origin=(0, 0))
    core = shapely.affinity.translate(core, c.x + float(tx), c.y + float(tz))
    wings = poly.difference(core)
    for piece in getattr(wings, "geoms", [wings]):
        if piece.geom_type == "Polygon" and piece.area > 40:
            body_roof(world, piece, body_top, float(params.get("roof_rise_m", 4.0)), tile, lime)
    # window grids on the extruded body (street photos: arched ground floor, then three rows of sash windows at
    # ~4.3 m bays); none on the walls round the Tower's base (its own grid) or behind the south arcade
    aw = float(params.get("arcade_width_m", 26.0))
    tower_box = shapely.geometry.Point(c.x + float(tx), c.y + float(tz)).buffer(15.0)
    fx_, fz_ = f.world_dir(0, -1)

    def near_tower(x, z, out):
        return tower_box.contains(shapely.geometry.Point(x, z))

    def behind_arcade(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return near_tower(x, z, out) or (out[0] * fx_ + out[1] * fz_ > 0.7 and dx * fx_ + dz * fz_ > 0
                                         and abs(dx * fz_ - dz * fx_) < aw / 2 + 4.0)
    footprint_windows(world, poly, ground + 1.2, ground + 6.0, skip=behind_arcade, rows=1, bay=4.3, w=1.6, h=3.2,
                      arch=0.8)
    footprint_windows(world, poly, ground + 9.2, body_top - 0.9, skip=near_tower, bay=4.3, storey=3.6, w=1.3, h=2.2)
    m = Mesh()
    front = f.reach(0, -1)
    # the south entrance: an arcade of five round-headed arches (dark openings, a 6-segment half-disc head)
    for k in range(5):
        x = -aw / 2 + aw * (k + 0.5) / 5
        hw, spring, zf = aw / 5 * 0.31, 3.8, -front - 0.06
        m.quad((x - hw, 0.2, zf), (x + hw, 0.2, zf), (x + hw, spring, zf), (x - hw, spring, zf), DARK * 1.3, out=(0, 0, -1))
        pts = [(x + hw * math.cos(math.pi * i / 6), spring + hw * math.sin(math.pi * i / 6)) for i in range(7)]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            m.tri((x, spring, zf), (ax, ay, zf), (bx, by, zf), DARK * 1.3, out=(0, 0, -1))
    prims.box(m, 0, -front - 2.6, aw + 6, 5.2, 0.0, 0.9, lime * 0.95)                  # terrace steps
    prims.box(m, 0, -front - 0.4, aw + 2, 0.8, min(h - 1.0, 7.6), min(h - 1.0, 7.6) + 1.1, trim)   # balustrade
    world.extend(f.place(m, ground))
    t = Mesh()
    glow = tower(t, 0.0, params, lime, trim)
    place = dict(yaw_deg=f.yaw, tx=c.x + float(tx), ty=ground, tz=c.y + float(tz))
    world.extend(t.transformed(**place))
    return night(world, glow.transformed(**place))


def battle_hall(poly, ground, body_top, params, stone, roof):
    """Cass Gilbert's Battle Hall (1911): cream limestone under a low red-tile hip with deep eaves; small square
    ground-floor windows, a tall arched piano nobile at ~6 m bays, a frieze band under the eave."""
    lime = col(params, "stone_colour", "#D2C6B0")
    tile = col(params, "roof_colour", "#AD5E48")
    m = Mesh()
    eave_poly = poly.buffer(float(params.get("eave_m", 1.4)), join_style=2)
    prims_band(m, poly, body_top - 2.2, body_top - 0.2, lime * 0.9)
    body_roof(m, eave_poly, body_top, float(params.get("roof_rise_m", 3.6)), tile, lime * 0.8)
    soffit = lime * 0.72                                                                 # the eave's underside
    for p in getattr(eave_poly.difference(poly), "geoms", [eave_poly.difference(poly)]):
        for a, b, c in earcut_polygon(p):
            m.tri((a[0], body_top - 0.02, a[1]), (b[0], body_top - 0.02, b[1]), (c[0], body_top - 0.02, c[1]),
                  soffit, out=(0, -1, 0))
    footprint_windows(m, poly, ground + 1.2, ground + 4.6, rows=1, bay=6.0, w=1.5, h=2.2)
    footprint_windows(m, poly, ground + 6.0, body_top - 2.8, rows=1, bay=6.0, w=2.4, h=4.4, arch=0.7)
    return m


def sutton_hall(poly, ground, body_top, params, stone, roof):
    """Sutton Hall: the builder extrudes the buff brick body; the model adds the limestone ground storey band with its
    round-arched windows, the sash grid above, the frieze, the deep eave soffit and the tile hip."""
    lime = col(params, "stone_colour", "#DCCFB4")
    frieze = col(params, "frieze_colour", "#B98E5A")
    tile = col(params, "roof_colour", "#A55A43")
    h = body_top - ground
    base = float(params.get("base_m", 5.2))
    m = Mesh()
    prims_band(m, poly, ground - 0.4, ground + base, lime)                         # limestone ground storey
    prims_band(m, poly, ground + base, ground + base + 0.5, lime * 1.04)          # string course
    prims_band(m, poly, body_top - 1.8, body_top - 0.2, frieze)                   # terra cotta frieze
    eave_poly = poly.buffer(float(params.get("eave_m", 2.0)), join_style=2)
    body_roof(m, eave_poly, body_top, float(params.get("roof_rise_m", 3.2)), tile, lime * 0.8)
    soffit = frieze * 0.7
    for p in getattr(eave_poly.difference(poly), "geoms", [eave_poly.difference(poly)]):
        for a, b, c in earcut_polygon(p):
            m.tri((a[0], body_top - 0.02, a[1]), (b[0], body_top - 0.02, b[1]), (c[0], body_top - 0.02, c[1]),
                  soffit, out=(0, -1, 0))
    footprint_windows(m, poly.buffer(0.06, join_style=2), ground + 0.6, ground + base - 1.4, rows=1, bay=4.2, w=2.0,
                      h=2.6, arch=1.0, round_arch=True)                       # outside the limestone band
    footprint_windows(m, poly, ground + base + 1.0, body_top - 2.2, rows=int(params.get("upper_rows", 3)), bay=4.2,
                      storey=3.8, w=1.5, h=2.4)
    return m


def prims_band(m, poly, y0, y1, colour):
    """A frieze band 8 cm proud of every exterior wall between y0 and y1 (zone coords)."""
    from shapely.geometry.polygon import orient
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 0.5:
                continue
            ox, oz = (bz - az) / L * 0.08, -(bx - ax) / L * 0.08
            m.quad((ax + ox, y0, az + oz), (bx + ox, y0, bz + oz), (bx + ox, y1, bz + oz), (ax + ox, y1, az + oz),
                   colour, out=(ox / 0.08, 0.0, oz / 0.08))


def mall_hedges(p):
    """Two clipped box hedges bordering the Main Mall terrace, along local z (yaw = the mall axis), at x = +-offset_m,
    in segments with gaps for the cross walks. Colliders at their top."""
    from shapely.geometry import box as sbox
    m, cols = Mesh(), []
    hedge = col(p, "colour", "#3E5A2E")
    off, L = float(p.get("offset_m", 15.2)), float(p.get("length_m", 68.0))
    w, h, gap, n = float(p.get("width_m", 1.0)), float(p.get("height_m", 0.85)), float(p.get("gap_m", 3.0)), int(p.get("segments", 3))
    seg = (L - gap * (n - 1)) / n
    for sx in (-1, 1):
        for k in range(n):
            z0 = -L / 2 + k * (seg + gap)
            prims.box(m, sx * off, z0 + seg / 2, w, seg, -0.4, h, hedge, top_col=hedge * 1.12)
            cols.append((sbox(sx * off - w / 2, z0, sx * off + w / 2, z0 + seg), h))
    return m, cols


def littlefield(p):
    """Keyhole fountain, local coords: yaw 0 puts the sculpture at the north (-z) end."""
    m, cols = Mesh(), []
    stone = col(p, "colour", "#D8CFBD")
    water = col(p, "water_colour", "#6FA7C0")
    bronze = col(p, "bronze_colour", "#5A5F4C")
    r = float(p.get("radius_m", 14.0))
    zc = float(p.get("lower_offset_m", 5.0))
    prims.frustum(m, 0, zc, r, r, 0, 0.6, 24, stone, cap=False)
    prims.frustum(m, 0, zc, r - 0.6, r - 0.6, 0, 0.42, 24, water, cap=True, cap_col=water)
    uw, ul = r * 0.95, r * 1.1
    z0 = zc - r - ul + 3.0
    prims.box(m, 0, z0 + ul / 2, uw + 1.2, ul, 0, 0.9, stone)
    prims.box(m, 0, z0 + ul / 2, uw, ul - 1.2, 0, 0.95, water)
    prims.frustum(m, 0, z0 + 2.0, uw / 2 + 0.6, uw / 2 + 0.6, 0, 0.9, 16, stone, cap=True, cap_col=water)
    # the bronze group: ship's prow with the winged figure, sea horses either side
    prims.box(m, 0, z0 + 2.5, 2.6, 5.0, 0.9, 2.6, bronze)
    prims.frustum(m, 0, z0 + 5.4, 1.3, 0.2, 0.9, 2.4, 6, bronze)
    prims.frustum(m, 0, z0 + 2.0, 0.6, 0.35, 2.6, 6.2, 6, bronze)
    prims.frustum(m, 0, z0 + 2.0, 1.6, 0.0, 5.6, 6.6, 6, bronze)                           # wings
    for sx in (-1, 1):
        prims.box(m, sx * 3.2, z0 + 4.0, 1.4, 3.0, 0.9, 2.4, bronze, yaw=sx * 0.5)
        prims.frustum(m, sx * 3.4, z0 + 5.2, 0.5, 0.3, 2.0, 3.4, 5, bronze)
    # the stepped limestone back wall with stairs at both ends
    wz = z0 - 1.6
    prims.box(m, 0, wz, uw + 8, 2.0, 0, 2.4, stone * 0.96)
    for sx in (-1, 1):
        for k in range(5):
            prims.box(m, sx * (uw / 2 + 6.5), wz + 1.0 + k * 0.8, 4.0, 0.8, 0, 2.4 - k * 0.48, stone)
    from shapely.geometry import Point, box as sbox
    cols.append((Point(0, zc).buffer(r, quad_segs=6), 0.6))
    cols.append((sbox(-uw / 2 - 0.6, z0, uw / 2 + 0.6, z0 + ul), 0.9))
    cols.append((sbox(-uw / 2 - 4, wz - 1.0, uw / 2 + 4, wz + 1.0), 2.4))
    return m, cols


MODELS = {"main_building": main_building, "battle_hall": battle_hall, "sutton_hall": sutton_hall}
STRUCTURES = {"littlefield": littlefield, "mall_hedges": mall_hedges}
