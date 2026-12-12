"""Harvard University landmark models (`type: model` / structure `type: model` in tools/campuses/harvard.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only).
Colours are sampled from the street photos (the 3D aerials over-saturate).
  widener          Widener Library (1915): red-brick block with limestone trim, 12 Corinthian columns across the
                   Tercentenary Theatre (north) front on a broad flight of steps between limestone cheek walls, a
                   limestone entablature, brick attic and cornice, a low copper hip ring round a flat roof.
  memorial_church  Memorial Church (1932): red-brick Georgian Revival church under a grey slate hip; a four-column
                   grey Doric portico with a pediment on the south flank and, right behind it, the brick tower
                   carrying the white steeple (belfry, octagonal stages, needle spire; 172 ft / 52 m).
  memorial_hall    Memorial Hall (1874): High Victorian Gothic in polychrome brick. Annenberg Hall's long nave and
                   the Memorial Transept under steep slate roofs banded in grey, red and pale slate, the polygonal
                   Sanders Theatre apse, and the crossing tower (59.4 m) with clock faces, corner turrets and a
                   steep pyramid roof.
  university_hall  University Hall (1815): pale granite, slate hip with a balustraded deck and chimneys, the round-
                   headed chapel windows in the middle of the Yard front.
  harvard_hall     Harvard Hall (1766): red brick, slate gable end to Johnston Gate, white cupola on the ridge.
  johnston_gate    (structure) Johnston Gate (1889): tall brick piers with limestone caps flanking the wrought-iron
                   carriage gate and its arched overthrow, small pedestrian gates and low brick walls with railings.
"""
import math

from shapely.geometry import Point, Polygon, box as sbox
from shapely.geometry.polygon import orient

from campus_buildings import Roof
from models import prims
from models.campus_kit import DARK, GLASS, Frame, col, colonnade, fit_rect, footprint_windows, steps, tower, wall_windows
from models.campus_princeton import _local
from zone_common import Mesh, hexrgb


def _front_skip(f, half_w):
    """skip(mid_x, mid_z, out) for footprint_windows: the front edges within half_w of the axis."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w and dx * fx + dz * fz > 0
    return skip


def _ring_roof(m, poly, eave, rise, inset, ring_col, deck_col):
    """A low hip ring `inset` m deep rising `rise` m round a flat deck (zone coords): the campus Roof's hip with
    its run clipped, the inner deck in its own colour."""
    r = Roof(poly, eave - 0.01, eave + rise, {"shape": "hipped", "across": False, "direction": None,
                                               "roof_height": rise, "roof_angle": 30})
    r.run, r.rise, r.eave = max(0.5, min(inset, r.run)), rise, eave
    faces = r.faces()
    inner = poly.buffer(-r.run, join_style="mitre")
    from zone_buildings import flat_roof
    from zone_osm import iter_polygons
    ring = Mesh()
    r.add(ring, ring_col, ring_col)
    P, C, T = ring.arrays()
    # recolour the deck (the faces at full rise) so the flat centre reads pale against the copper ring
    top = (abs(P[..., 1] - (eave + rise)) < 1e-3).all(axis=1)
    C[top] = deck_col
    m.add_arrays(P, C)
    del faces, inner, flat_roof, iter_polygons


def _hip(m, poly, eave, rise, roof_col, wall_col, shape="hipped"):
    Roof(poly, eave - 0.01, eave + rise, {"shape": shape, "across": False, "direction": None, "roof_height": rise,
                                          "roof_angle": 30}).add(m, roof_col, wall_col)


def _banded_hip(m, poly, eave, rise, bands):
    """A hipped roof (zone coords) whose slopes are cut into horizontal colour bands (polychrome slate): the
    campus Roof's height field, triangulated band by band between inward offsets of the footprint."""
    import numpy as np
    from zone_common import earcut_polygon, orient as orient_up
    from zone_osm import iter_polygons
    r = Roof(poly, eave - 0.01, eave + rise, {"shape": "hipped", "across": False, "direction": None,
                                               "roof_height": rise, "roof_angle": 30})
    r.rise, r.eave = rise, eave
    t0, cur = 0.0, poly
    for frac, c in bands:
        t1 = min(1.0, t0 + frac)
        inner = poly.buffer(-r.run * t1, join_style="mitre") if t1 < 1.0 else None
        ring = cur.difference(inner) if inner is not None and not inner.is_empty else cur
        for face in iter_polygons(ring):
            planar = earcut_polygon(face)
            pts = np.stack([planar[..., 0], r.height_at(planar), planar[..., 1]], axis=-1)
            orient_up(pts, (0, 1, 0))
            m.add_arrays(pts, c)
        if inner is None or inner.is_empty:
            return
        cur, t0 = inner, t1
    for face in iter_polygons(cur):
        planar = earcut_polygon(face)
        pts = np.stack([planar[..., 0], r.height_at(planar), planar[..., 1]], axis=-1)
        orient_up(pts, (0, 1, 0))
        m.add_arrays(pts, bands[-1][1])


def _banded_gable(m, x0, x1, z0, z1, eave, ridge, wall, bands, axis="z"):
    """A steep gable over the local rectangle with its slopes in horizontal colour bands (polychrome slate):
    `bands` = [(fraction of the slope, colour), ...] from the eave up. Gable ends in `wall`."""
    t0 = 0.0
    for frac, c in bands:
        t1 = min(1.0, t0 + frac)
        ya, yb = eave + (ridge - eave) * t0, eave + (ridge - eave) * t1
        if axis == "z":
            xm, hw = (x0 + x1) / 2, (x1 - x0) / 2
            for s in (-1, 1):
                xa, xb = xm + s * hw * (1 - t0), xm + s * hw * (1 - t1)
                m.quad((xa, ya, z0), (xa, ya, z1), (xb, yb, z1), (xb, yb, z0), c, out=(s, 1, 0))
        else:
            zm, hw = (z0 + z1) / 2, (z1 - z0) / 2
            for s in (-1, 1):
                za, zb = zm + s * hw * (1 - t0), zm + s * hw * (1 - t1)
                m.quad((x0, ya, za), (x1, ya, za), (x1, yb, zb), (x0, yb, zb), c, out=(0, 1, s))
        t0 = t1
    if axis == "z":
        xm = (x0 + x1) / 2
        m.tri((x0, eave, z0), (x1, eave, z0), (xm, ridge, z0), wall, out=(0, 0, -1))
        m.tri((x0, eave, z1), (x1, eave, z1), (xm, ridge, z1), wall, out=(0, 0, 1))
    else:
        zm = (z0 + z1) / 2
        m.tri((x0, eave, z0), (x0, eave, z1), (x0, ridge, zm), wall, out=(-1, 0, 0))
        m.tri((x1, eave, z0), (x1, eave, z1), (x1, ridge, zm), wall, out=(1, 0, 0))


def _banded_frustum(m, cx, cz, r0, r1, y0, y1, n, bands, phase=None):
    """prims.frustum split into horizontal colour bands (polychrome slate on the tower's pyramid)."""
    t0 = 0.0
    for frac, c in bands:
        t1 = min(1.0, t0 + frac)
        prims.frustum(m, cx, cz, r0 + (r1 - r0) * t0, r0 + (r1 - r0) * t1, y0 + (y1 - y0) * t0, y0 + (y1 - y0) * t1, n,
                      c, phase=phase, cap=t1 >= 1.0)
        t0 = t1


def _clip_local(f, poly, x0, x1, z0, z1):
    """The footprint (zone coords) clipped to a local rectangle of the frame."""
    pts = [f.to_world(x, z) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
    g = poly.intersection(Polygon(pts))
    if g.geom_type != "Polygon":
        parts = [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]
        g = max(parts, key=lambda p: p.area) if parts else Polygon()
    return g


def widener(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    brick = col(params, "brick_colour", "#8E5342")
    lime = col(params, "stone_colour", "#D8D0BF")
    h = body_top - ground
    front = f.reach(0, -1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    rise = float(params.get("steps_rise_m", 3.0))
    col_top = float(params.get("column_top_m", 16.0))
    span = float(params.get("colonnade_width_m", 40.0))
    n = int(params.get("columns", 12))
    z_col = -front - 1.3
    # the porch deck, the flight of steps and the limestone cheek walls either side
    prims.box(m, 0, -front - 1.5, span + 4.0, 3.0, 0, rise, lime * 0.96)
    sd = float(params.get("steps_depth_m", 10.0))
    steps(m, span + 2.0, -front - 3.0, sd, rise, 8, col(params, "steps_colour", "#BDB6A8"))
    for s in (-1, 1):
        prims.box(m, s * (span / 2 + 2.6), -front - 3.0 - sd / 2 + 0.6, 3.2, sd + 1.2, 0, rise + 1.3, lime)
    # 12 Corinthian columns, the entablature with the inscription band, the brick attic behind is the body
    colonnade(m, -span / 2 + 1.2, span / 2 - 1.2, z_col, n, 0.78, rise, col_top, lime * 1.04)
    prims.box(m, 0, -front - 1.2, span + 3.0, 2.6, col_top, col_top + 2.4, lime * 1.06)
    prims.box(m, 0, -front - 1.2, span + 3.6, 3.0, col_top + 2.4, col_top + 2.9, lime * 1.1)        # cornice lip
    # the brick wall in the colonnade's shadow: two tiers of tall windows and the three doors
    a, b = (-span / 2 + 1.0, -front - 0.06), (span / 2 - 1.0, -front - 0.06)
    m.quad((a[0], rise, a[1]), (b[0], rise, b[1]), (b[0], col_top, b[1]), (a[0], col_top, a[1]), brick * 0.62,
           out=(0, 0, -1))
    wall_windows(m, (a[0], a[1] - 0.04), (b[0], b[1] - 0.04), rise + 0.4, col_top - 0.8, (0, -1), bay=span / (n - 1),
                 rows=2, w=1.7, h=3.6, colour=GLASS * 0.85, margin=span / (n - 1) / 2)
    # limestone cornice and string course wrapped round the (near-rectangular) block, stone quoins at the corners
    W, L = f.reach(1, 0) + f.reach(-1, 0), front + f.reach(0, 1)
    zc = (f.reach(0, 1) - front) / 2
    prims.box(m, 0, zc, W + 0.7, L + 0.7, h - 1.0, h, lime * 1.04)
    prims.box(m, 0, zc, W + 0.3, L + 0.3, rise - 0.2, rise + 0.5, lime)
    prims.box(m, 0, zc, W + 0.2, L + 0.2, 0, 0.9, lime * 0.92)                                    # base course
    out = f.place(m, ground)
    _ring_roof(out, poly, body_top, float(params.get("roof_rise_m", 2.6)), float(params.get("roof_inset_m", 6.0)),
               col(params, "roof_colour", "#8DA197"), col(params, "deck_colour", "#B8BBB5"))
    # the side and back elevations: tall windows in limestone frames over the base, small attic lights
    skip = _front_skip(f, span / 2 + 1.0)
    footprint_windows(out, poly, ground + rise + 0.8, ground + col_top - 0.6, skip=skip, min_edge=8.0, bay=4.4,
                      rows=2, w=2.4, h=4.4, colour=lime * 0.97, margin=1.6)
    footprint_windows(out, poly, ground + rise + 0.8, ground + col_top - 0.6, skip=skip, min_edge=8.0, bay=4.4,
                      rows=2, w=1.7, h=3.7, colour=GLASS, margin=1.6)
    footprint_windows(out, poly, ground + 1.1, ground + rise - 0.2, skip=skip, min_edge=8.0, bay=4.4, rows=1,
                      w=1.4, h=1.4, colour=GLASS, margin=1.6)
    footprint_windows(out, poly, ground + col_top + 2.6, ground + h - 1.4, min_edge=8.0, bay=4.4, rows=1, w=1.3,
                      h=1.5, colour=GLASS, margin=1.6)
    del half
    return out


def memorial_church(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                      # front (-z) = the south flank on Tercentenary Theatre
    m = Mesh()
    brick = col(params, "brick_colour", "#8C4F40")
    white = col(params, "steeple_colour", "#F0EEE8")
    doric = col(params, "portico_colour", "#B4B1A7")
    slate = col(params, "roof_colour", "#80858C")
    h = body_top - ground
    front = f.reach(0, -1)
    tx = float(params.get("tower_x_m", 0.0))
    tw = float(params.get("tower_w_m", 7.6))
    tz = -front + tw / 2 + float(params.get("tower_setback_m", 0.8))
    shaft = float(params.get("shaft_m", 24.0))
    top = float(params.get("spire_top_m", 52.4))
    # the brick tower: arched belfry windows in the top of the shaft, a white cornice
    prims.box(m, tx, tz, tw, tw, h - 1.0, shaft, brick)
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        a = (tx - tw / 2, tz + sz * (tw / 2 + 0.04)) if sz else (tx + sx * (tw / 2 + 0.04), tz - tw / 2)
        b = (tx + tw / 2, tz + sz * (tw / 2 + 0.04)) if sz else (tx + sx * (tw / 2 + 0.04), tz + tw / 2)
        wall_windows(m, a, b, shaft - 6.5, shaft - 1.6, (sx, sz), bay=3.4, rows=1, w=1.3, h=3.6, arch=0.65,
                     round_arch=True, colour=GLASS * 1.3, margin=0.4)
    prims.box(m, tx, tz, tw + 0.9, tw + 0.9, shaft - 0.2, shaft + 0.6, white)
    # white steeple: balustraded square stage, the belfry with arched openings and corner urns, two octagons, spire
    y = shaft + 0.6
    prims.box(m, tx, tz, tw - 0.4, tw - 0.4, y, y + 1.3, white)
    y += 1.3
    bw = tw - 1.6
    tower(m, tx, tz, bw, bw, y, y + 6.0, white, cap="flat", belfry=True, openings=1)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, tx + sx * (bw / 2 + 0.3), tz + sz * (bw / 2 + 0.3), 0.35, 0.0, y + 6.0, y + 7.6, 4, white)
    y += 6.6
    r = bw * 0.48
    prims.frustum(m, tx, tz, r, r, y, y + 4.2, 8, white, cap=False)
    prims.frustum(m, tx, tz, r * 1.1, r * 1.1, y + 4.2, y + 4.7, 8, white * 1.02, cap=False)
    y += 4.7
    prims.frustum(m, tx, tz, r * 0.72, r * 0.72, y, y + 2.6, 8, white, cap=False)
    y += 2.6
    prims.frustum(m, tx, tz, r * 0.78, 0.0, y, top, 8, white)
    prims.box(m, tx, tz, 0.12, 0.12, top, top + 1.4, DARK)                        # the weather-vane rod
    # the four-column grey Doric portico with its pediment, on a short flight of steps
    pw = float(params.get("portico_width_m", 13.0))
    pd = float(params.get("portico_depth_m", 5.0))
    ph = float(params.get("portico_column_m", 9.0))
    base = 1.2
    zc = -front - pd + 1.1
    cr = float(params.get("portico_column_r_m", 0.74))       # the column radius (the real shafts are stout)
    ci = 1.3 + max(0.0, cr - 0.74)
    colonnade(m, tx - pw / 2 + ci, tx + pw / 2 - ci, zc, 4, cr, base, base + ph, doric)
    prims.box(m, tx, -front - pd / 2, pw + 0.6, pd, base + ph, base + ph + 1.7, doric * 1.05)
    prims.gable(m, tx - pw / 2 - 0.3, tx + pw / 2 + 0.3, -front - pd - 0.2, -front, base + ph + 1.7,
                base + ph + 1.7 + pw * 0.26, doric * 1.08, slate, ridge_axis="z")
    prims.box(m, tx, -front - pd / 2, pw + 0.2, pd, 0, base, doric * 0.9)
    steps(m, pw + 0.2, -front - pd, 2.4, base, 4, doric * 0.88)
    m.quad((tx - 1.0, base, -front - 0.06), (tx + 1.0, base, -front - 0.06), (tx + 1.0, base + 4.2, -front - 0.06),
           (tx - 1.0, base + 4.2, -front - 0.06), hexrgb("#3F5E64"), out=(0, 0, -1))      # the blue-green door
    out = f.place(m, ground)
    _hip(out, poly, body_top, float(params.get("roof_rise_m", 5.5)), slate, brick)
    # tall round-headed windows in white frames along the flanks; on the south front either side of the portico
    fx, fz = f.world_dir(0, -1)

    def front_edge(x, z, o):
        return o[0] * fx + o[1] * fz > 0.7 and (x - f.cx) * fx + (z - f.cz) * fz > front - 1.0
    win = dict(bay=5.2, rows=1, arch=1.15, round_arch=True, margin=1.5)
    # the white frame, the pane 4 cm proud of it (the two at one depth z-fought into streaks), then the sash's
    # glazing bars: a centre bar and three cross bars proud of the pane
    for w_, h_, a_, c_, d_, dy in ((2.3, 5.6, 1.15, white * 0.92, 0.05, 0.0), (1.9, 5.2, 0.95, GLASS * 1.1, 0.09, 0.0),
                                   (0.12, 5.2, 0.0, white * 0.9, 0.12, 0.0), (1.9, 0.1, 0.0, white * 0.9, 0.12, -1.3),
                                   (1.9, 0.1, 0.0, white * 0.9, 0.12, 0.0), (1.9, 0.1, 0.0, white * 0.9, 0.12, 1.3)):
        win.update(w=w_, h=h_, arch=a_, colour=c_, proud=d_)
        ya, yb_ = ground + 2.0 + dy, body_top - 1.4 + dy    # a cross bar off the pane's centre: the band shifted
        footprint_windows(out, poly, ya, yb_, skip=front_edge, min_edge=6.0, **win)
        lo, hi = params.get("front_span_m", [-20.5, 24.5])
        for xa, xb in ((lo, tx - pw / 2 - 0.8), (tx + pw / 2 + 0.8, hi)):
            if xb - xa > 3.0:
                a, b = f.to_world(xa, -front - 0.02), f.to_world(xb, -front - 0.02)
                wall_windows(out, (a[0], a[1]), (b[0], b[1]), ya, yb_, (fx, fz), **win)
    # the white cornice band under the eaves
    for p in getattr(poly, "geoms", [poly]):
        ring = list(orient(Polygon(p.exterior), 1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(ring[:-1], ring[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 2.0:
                continue
            nx, nz = (bz - az) / L * 0.08, -(bx - ax) / L * 0.08
            out.quad((ax + nx, body_top - 0.9, az + nz), (bx + nx, body_top - 0.9, bz + nz),
                     (bx + nx, body_top, bz + nz), (ax + nx, body_top, az + nz), white * 0.95,
                     out=(nx, 0, nz))
    return out


POLY_SLATE = (("#686D76", 0.24), ("#7E6560", 0.09), ("#686D76", 0.18), ("#8C8D8C", 0.07), ("#686D76", 0.20),
              ("#7E6560", 0.07), ("#686D76", 0.15))


def memorial_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                      # front (-z) = the Sanders Theatre apse (east)
    m = Mesh()
    brick = col(params, "brick_colour", "#8A4E3E")
    trim = col(params, "stone_colour", "#BCA98F")
    bands = [(fr, hexrgb(c)) for c, fr in POLY_SLATE]
    h = body_top - ground
    # the measured nave and transept spans, each held to the OSM footprint so no gable corner hangs past a wall
    # (the nave's west corner stood 4.8 m out over the yard, the transept's south end past its arm)
    lp = _local(f, poly)
    nx0, nx1, nz0, nz1 = fit_rect(lp, *params.get("nave_x_m", [-12.5, 18.0]), *params.get("nave_z_m", [-11.0, 43.0]))
    ridge = float(params.get("ridge_m", 30.0))
    # the nave (Annenberg Hall) and the Memorial Transept: steep banded slate gables
    _banded_gable(m, nx0, nx1, nz0, nz1, h, ridge, brick, bands, axis="z")
    tx0, tx1, tz0, tz1 = fit_rect(lp, *params.get("transept_x_m", [-14.5, 21.5]),
                                  *params.get("transept_z_m", [-31.0, -11.0]))
    _banded_gable(m, tx0, tx1, tz0, tz1, h, ridge - 2.0, brick, bands, axis="x")
    # gable-end lancets: the tall traceried windows of the transept ends and the nave's west end
    for s, xx in ((-1, tx0), (1, tx1)):
        zm = (tz0 + tz1) / 2
        m.quad((xx + s * 0.06, h - 6.0, zm - 2.6), (xx + s * 0.06, h - 6.0, zm + 2.6), (xx + s * 0.06, h + 5.0, zm + 2.6),
               (xx + s * 0.06, h + 5.0, zm - 2.6), GLASS, out=(s, 0, 0))
        m.tri((xx + s * 0.06, h + 5.0, zm - 2.6), (xx + s * 0.06, h + 5.0, zm + 2.6), (xx + s * 0.06, h + 8.0, zm),
              GLASS, out=(s, 0, 0))
    xm = (nx0 + nx1) / 2
    m.quad((xm - 3.0, h - 7.0, nz1 + 0.06), (xm + 3.0, h - 7.0, nz1 + 0.06), (xm + 3.0, h + 6.0, nz1 + 0.06),
           (xm - 3.0, h + 6.0, nz1 + 0.06), GLASS, out=(0, 0, 1))
    m.tri((xm - 3.0, h + 6.0, nz1 + 0.06), (xm + 3.0, h + 6.0, nz1 + 0.06), (xm, h + 9.5, nz1 + 0.06), GLASS,
          out=(0, 0, 1))
    # the crossing tower: brick shaft with lancet belfry and clock faces, corner turrets, steep pyramid, finial
    cx, cz = params.get("tower_at_m", [2.3, -16.7])
    tw = float(params.get("tower_w_m", 11.5))
    shaft = float(params.get("tower_shaft_m", 41.0))
    top = float(params.get("tower_top_m", 59.4))
    prims.box(m, cx, cz, tw, tw, h, shaft, brick)
    prims.box(m, cx, cz, tw + 0.3, tw + 0.3, ridge - 1.0, ridge, trim)                      # stone band
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        if sz:
            a, b = (cx - tw / 2, cz + sz * (tw / 2 + 0.04)), (cx + tw / 2, cz + sz * (tw / 2 + 0.04))
        else:
            a, b = (cx + sx * (tw / 2 + 0.04), cz - tw / 2), (cx + sx * (tw / 2 + 0.04), cz + tw / 2)
        wall_windows(m, a, b, ridge + 0.6, shaft - 6.0, (sx, sz), bay=3.6, rows=1, w=1.2, h=6.0, arch=1.0,
                     colour=DARK * 1.2, margin=0.9)
        # the clock face high on each side
        ccx, ccz = (cx + sx * (tw / 2 + 0.08), cz + sz * (tw / 2 + 0.08))
        rim = [(math.cos(2 * math.pi * k / 10), math.sin(2 * math.pi * k / 10)) for k in range(10)]
        yc, rc = shaft - 2.6, 1.7
        ux, uz = (1, 0) if sz else (0, 1)
        for (c0, s0), (c1, s1) in zip(rim, rim[1:] + rim[:1]):
            m.tri((ccx, yc, ccz), (ccx + ux * rc * c0, yc + rc * s0, ccz + uz * rc * c0),
                  (ccx + ux * rc * c1, yc + rc * s1, ccz + uz * rc * c1), hexrgb("#E9E2CF"), out=(sx, 0, sz))
    prims.box(m, cx, cz, tw + 0.8, tw + 0.8, shaft - 0.3, shaft + 0.5, trim)
    slate = hexrgb(params.get("roof_colour", "#5F646C"))
    _banded_frustum(m, cx, cz, tw * 0.70, tw * 0.16, shaft + 0.5, top - 2.6, 4, bands, phase=math.pi / 4)
    prims.box(m, cx, cz, tw * 0.24, tw * 0.24, top - 2.6, top - 2.0, DARK)                   # iron cresting
    prims.box(m, cx, cz, 0.25, 0.25, top - 2.0, top, DARK)                                    # iron finial
    for sx in (-1, 1):
        for sz in (-1, 1):
            px, pz = cx + sx * (tw / 2 - 0.2), cz + sz * (tw / 2 - 0.2)
            prims.frustum(m, px, pz, 1.1, 1.1, shaft - 4.0, shaft + 3.0, 8, brick * 1.05, cap=False)
            prims.frustum(m, px, pz, 1.25, 0.0, shaft + 3.0, shaft + 8.0, 8, slate)
    # lucarnes on the pyramid: a small gabled dormer per face
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        dx, dz = cx + sx * tw * 0.30, cz + sz * tw * 0.30
        if sz:
            prims.gable(m, dx - 1.3, dx + 1.3, dz - 1.2, dz + 1.2, shaft + 2.5, shaft + 6.5, brick, slate, ridge_axis="z")
        else:
            prims.gable(m, dx - 1.2, dx + 1.2, dz - 1.3, dz + 1.3, shaft + 2.5, shaft + 6.5, brick, slate, ridge_axis="x")
    out = f.place(m, ground)
    # the Sanders Theatre apse: a polygonal hip on the footprint east of the transept
    apse = _clip_local(f, poly, -60, 60, -80, tz0)
    if not apse.is_empty and apse.area > 30:
        _banded_hip(out, apse, body_top, float(params.get("apse_rise_m", 11.0)), bands)
    # the low west/north annexes keep the builder's flat roof; lancets all round the body
    footprint_windows(out, poly, ground + 1.8, body_top - 1.2, min_edge=6.0, bay=4.2, rows=2, w=1.5, h=3.8,
                      arch=1.0, colour=GLASS, margin=1.2)
    return out


def university_hall(poly, ground, body_top, params, stone, roof):
    """University Hall (Bulfinch, 1815): pale grey Chelmsford granite, three storeys over a basement, a slate hip
    with a white balustraded deck and tall chimneys; the round-headed windows of the old chapel storey in the
    middle of the Yard (west) front, where the John Harvard statue stands."""
    f = Frame(poly, params)                      # front (-z) = the west front on the Old Yard
    m = Mesh()
    granite = col(params, "stone_colour", "#CFCCC3")
    white = col(params, "trim_colour", "#E9E6DE")
    slate = col(params, "roof_colour", "#6A6F77")
    h = body_top - ground
    L, D = f.reach(1, 0) + f.reach(-1, 0), f.reach(0, -1) + f.reach(0, 1)
    rise = float(params.get("roof_rise_m", 4.2))
    prims.box(m, 0, 0, L * 0.34, 3.0, h + rise - 0.4, h + rise + 0.6, slate * 1.1, top_col=slate)     # the deck
    prims.box(m, 0, 0, L * 0.34 + 0.2, 3.2, h + rise + 0.6, h + rise + 1.5, white)                  # balustrade
    for sx in (-0.36, -0.2, 0.2, 0.36):
        prims.box(m, sx * L, 0, 1.4, 2.0, h, h + rise + 3.0, granite * 0.96)                       # chimneys
    prims.box(m, 0, 0, L + 0.4, D + 0.4, h - 0.7, h, white * 0.98)                                   # cornice
    for x0, x1 in ((-L * 0.5 + 1.5, -L * 0.12), (L * 0.12, L * 0.5 - 1.5)):
        wall_windows(m, (x0, -D / 2 - 0.02), (x1, -D / 2 - 0.02), 2.2, h - 1.2, (0, -1), bay=3.4, rows=3, w=1.2,
                     h=2.0, colour=GLASS * 1.05, margin=0.5)
    wall_windows(m, (-L * 0.12, -D / 2 - 0.02), (L * 0.12, -D / 2 - 0.02), 2.2, 5.6, (0, -1), bay=3.0, rows=1,
                 w=1.2, h=2.0, colour=GLASS * 1.05, margin=0.4)
    wall_windows(m, (-L * 0.12, -D / 2 - 0.02), (L * 0.12, -D / 2 - 0.02), 6.4, h - 1.2, (0, -1), bay=3.0, rows=1,
                 w=1.4, h=4.0, arch=0.7, round_arch=True, colour=GLASS * 1.05, margin=0.4)
    wall_windows(m, (-L / 2 + 1.0, -D / 2 - 0.02), (L / 2 - 1.0, -D / 2 - 0.02), 0.25, 1.5, (0, -1), bay=3.4,
                 rows=1, w=1.1, h=0.9, colour=GLASS, margin=0.6)                                     # basement
    out = f.place(m, ground)
    _hip(out, poly, body_top, rise, slate, granite)
    fx, fz = f.world_dir(0, -1)
    footprint_windows(out, poly, ground + 2.2, body_top - 1.2, skip=lambda x, z, o: o[0] * fx + o[1] * fz > 0.7,
                      min_edge=6.0, bay=3.4, rows=3, w=1.2, h=2.0, colour=GLASS * 1.05, margin=1.0)
    return out


def harvard_hall(poly, ground, body_top, params, stone, roof):
    """Harvard Hall (1766): red brick under a slate gable whose west gable end faces Johnston Gate, a white
    cornice, three rows of sash windows and the white cupola on the ridge."""
    f = Frame(poly, params)                      # front (-z) = the west gable end
    m = Mesh()
    brick = col(params, "brick_colour", "#93503F")
    white = col(params, "trim_colour", "#ECE9E1")
    slate = col(params, "roof_colour", "#5E6572")
    h = body_top - ground
    W = f.reach(1, 0) + f.reach(-1, 0)
    z0, z1 = -f.reach(0, -1), f.reach(0, 1)
    rise = float(params.get("roof_rise_m", 5.5))
    xc = (f.reach(1, 0) - f.reach(-1, 0)) / 2
    prims.gable(m, xc - W / 2 - 0.3, xc + W / 2 + 0.3, z0 - 0.3, z1 + 0.3, h, h + rise, brick, slate, ridge_axis="z")
    prims.box(m, xc, (z0 + z1) / 2, W + 0.3, z1 - z0 + 0.3, h - 0.6, h, white)                       # cornice
    for z in (z0 + 4.0, z1 - 4.0):
        for sx in (-1, 1):
            prims.box(m, xc + sx * W * 0.28, z, 1.2, 1.6, h + rise * 0.4, h + rise + 1.6, brick * 0.95)  # chimneys
    # the cupola: square white base, an open octagonal lantern, small dome and vane
    cz = z0 + (z1 - z0) * float(params.get("cupola_at", 0.38))
    y0 = h + rise - 0.6
    prims.box(m, xc, cz, 3.0, 3.0, y0, y0 + 2.4, white)
    r = 1.25
    prims.frustum(m, xc, cz, r, r, y0 + 2.4, y0 + 4.4, 6, white, cap=False)
    for k in range(0, 6, 2):
        a = 2 * math.pi * (k + 0.5) / 6
        px, pz = xc + math.cos(a) * r * 0.92, cz + math.sin(a) * r * 0.92
        ux, uz = -math.sin(a) * 0.3, math.cos(a) * 0.3
        m.quad((px - ux, y0 + 2.8, pz - uz), (px + ux, y0 + 2.8, pz + uz), (px + ux, y0 + 4.0, pz + uz),
               (px - ux, y0 + 4.0, pz - uz), DARK, out=(math.cos(a), 0, math.sin(a)))
    prims.dome(m, xc, cz, r * 1.1, y0 + 4.4, 1.4, 6, 2, white)
    prims.box(m, xc, cz, 0.1, 0.1, y0 + 5.8, y0 + 7.0, DARK)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.2, body_top - 0.9, min_edge=5.0, bay=3.2, rows=3, w=1.15, h=1.9,
                      colour=white * 0.95, margin=0.8)
    footprint_windows(out, poly, ground + 1.2, body_top - 0.9, min_edge=5.0, bay=3.2, rows=3, w=0.95, h=1.7,
                      colour=GLASS, margin=0.8)
    return out


MODELS = {"widener": widener, "memorial_church": memorial_church, "memorial_hall": memorial_hall,
          "university_hall": university_hall, "harvard_hall": harvard_hall}


def johnston_gate(p):
    """Johnston Gate: the main brick piers (limestone caps) either side of the carriage gate under an iron
    overthrow, pedestrian gates between smaller piers, short brick wall stubs with railings. Local frame: the
    gate line runs along x, +z into the Yard."""
    m, cols = Mesh(), []
    brick = col(p, "brick_colour", "#8E4F3E")
    lime = col(p, "stone_colour", "#D4CCBA")
    iron = col(p, "iron_colour", "#26292B")
    gw = float(p.get("gate_width_m", 4.6))
    ph = float(p.get("pier_m", 5.4))
    for s in (-1, 1):
        x = s * (gw / 2 + 0.8)
        prims.box(m, x, 0, 1.6, 1.6, 0, ph, brick)
        prims.box(m, x, 0, 1.9, 1.9, ph, ph + 0.45, lime)
        prims.frustum(m, x, 0, 0.55, 0.0, ph + 0.45, ph + 1.5, 4, lime, phase=math.pi / 4)     # stone finial
        cols.append((sbox(x - 0.8, -0.8, x + 0.8, 0.8), ph + 1.5))
        # pedestrian gate, then its smaller pier and the wall stub with a railing
        x2 = s * (gw / 2 + 1.6 + 1.6 + 0.5)
        prims.box(m, x2, 0, 1.0, 1.0, 0, 3.7, brick, top_col=lime)
        cols.append((sbox(x2 - 0.5, -0.5, x2 + 0.5, 0.5), 3.7))
        xa, xb = s * (gw / 2 + 1.6), x2 - s * 0.5
        lo, hi = min(xa, xb), max(xa, xb)
        m.quad((lo, 0.1, 0), (hi, 0.1, 0), (hi, 2.4, 0), (lo, 2.4, 0), iron, two_sided=True)
        m.quad((lo, 2.4, 0), (hi, 2.4, 0), ((lo + hi) / 2, 3.0, 0), ((lo + hi) / 2, 3.0, 0), iron, two_sided=True)
        wa, wb = x2 + s * 0.5, x2 + s * float(p.get("wall_m", 6.0))
        lo, hi = min(wa, wb), max(wa, wb)
        prims.box(m, (lo + hi) / 2, 0, hi - lo, 0.6, 0, 1.15, brick, top_col=lime)
        m.quad((lo, 1.15, 0), (hi, 1.15, 0), (hi, 2.5, 0), (lo, 2.5, 0), iron * 1.2, two_sided=True)
        cols.append((sbox(lo, -0.3, hi, 0.3), 1.15))
    # the carriage gate leaves (shown open would block nothing; drawn as a closed grille plane is wrong at the
    # Yard's main entrance, so they stand folded back against the piers) and the arched overthrow with its lamp
    for s in (-1, 1):
        x = s * (gw / 2 - 0.1)
        m.quad((x, 0.1, 0.0), (x, 0.1, gw / 2), (x, 3.6, gw / 2), (x, 3.6, 0.0), iron, two_sided=True)
    n = 4
    pts = [(-gw / 2 + gw * k / n, ph - 0.6 + 1.6 * math.sin(math.pi * k / n)) for k in range(n + 1)]
    for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:]):
        m.quad((xa, ya, 0), (xb, yb, 0), (xb, yb + 0.35, 0), (xa, ya + 0.35, 0), iron, two_sided=True)
    m.quad((-gw / 2, ph - 0.9, 0), (gw / 2, ph - 0.9, 0), (gw / 2, ph - 0.6, 0), (-gw / 2, ph - 0.6, 0), iron,
           two_sided=True)
    prims.box(m, 0, 0, 0.5, 0.5, ph + 1.0, ph + 1.7, hexrgb("#E8DDB0"))                      # the lantern
    # far stand-in (campus_structures): the four piers to their finials, the wall stubs and the overthrow arch
    from campus_structures import posts_lintel_far
    x1, x2 = gw / 2 + 0.8, gw / 2 + 1.6 + 1.6 + 0.5
    wl = float(p.get("wall_m", 6.0))
    m.far = posts_lintel_far([(-x1, 1.6, 1.6, ph + 1.5), (x1, 1.6, 1.6, ph + 1.5), (-x2, 1.0, 1.0, 3.7),
                              (x2, 1.0, 1.0, 3.7), (-(x2 + 0.5 + wl / 2), wl, 0.6, 2.5), (x2 + 0.5 + wl / 2, wl, 0.6, 2.5)],
                             arch=(-gw / 2, gw / 2, ph - 0.9, ph + 1.0, 0.5), stone=brick, metal=iron)
    return m, cols


STRUCTURES = {"johnston_gate": johnston_gate}
