"""Penn State landmark models (`type: model` in tools/campuses/penn-state.yaml).

Our own low-poly geometry from public facts, USGS 3DEP LiDAR heights and Commons photos (reference only).
  old_main  Old Main (1930 rebuild of the 1863 hall): four storeys of rough brown-grey stone under a slate hip
            with dormers, the limestone portico of eight tall columns on a raised terrace with an inscribed attic,
            and behind it the bell tower: a square base, the clock stage, an open arched belfry with corner
            columns, a dome and lantern (45.6 m, 3DEP).
  schwab    Schwab Auditorium (1903): a cream Beaux-Arts hall, three tall round arches with iron balconies in the
            loggia projecting from its south-west end, a deep cornice and parapet over a low hipped roof.
  pattee    Pattee Library (1940): buff limestone with tall two-storey windows and a flat cornice; the entrance
            of four square columns in antis at the head of the Mall and the book-tower block rising behind it.
Offsets `*_at_m` are [east, north] metres from the footprint centroid (3DEP LiDAR / the OSM outline).
"""
import math

from shapely.geometry import LineString

from models import prims
from models.campus_kit import (GLASS, Frame, body_roof, col, colonnade, dial, footprint_windows, outline_parapet,
                               steps, wall_windows)
from zone_common import Mesh, hexrgb

DARK = hexrgb("#2C3034")
WOOD = hexrgb("#8C6A46")


def _loc(f, wx, wz):
    """Zone coords -> the frame's local (x, z)."""
    th = math.radians(f.yaw)
    dx, dz = wx - f.cx, wz - f.cz
    return dx * math.cos(th) + dz * math.sin(th), -dx * math.sin(th) + dz * math.cos(th)


def _at(f, poly, params, key, default=(0.0, 0.0)):
    """A `key` [east, north] offset from the footprint centroid as local (x, z)."""
    e, n = params.get(key, default)
    c = poly.centroid
    return _loc(f, c.x + float(e), c.y - float(n))


def _front_z(f, poly, x):
    """The footprint's front-most local z along the line at local x (None if it misses)."""
    hit = poly.intersection(LineString([f.to_world(x, -400), f.to_world(x, 400)]))
    if hit.is_empty:
        return None
    pts = [p for g in getattr(hit, "geoms", [hit]) for p in g.coords]
    return min(_loc(f, *p)[1] for p in pts)


def _arched(m, x0, x1, y0, y1, z, colour, facing=-1, n=4):
    """A panel facing -z (facing -1) with a semicircular head of radius (x1 - x0) / 2 on top of y1."""
    prims.panel_z(m, x0, x1, y0, y1, z, colour, facing=facing)
    r, xc = (x1 - x0) / 2, (x0 + x1) / 2
    pts = [(xc - r * math.cos(math.pi * k / n), y1 + r * math.sin(math.pi * k / n)) for k in range(n + 1)]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        a, b, c = (xc, y1, z), (ax, ay, z), (bx, by, z)
        m.tri(*((a, c, b) if facing < 0 else (a, b, c)), colour, out=(0, 0, facing))


def _soffit(m, x0, x1, z0, z1, y, colour):
    """A downward-facing quad (prims.box has no bottom face: an overhang seen from below needs one)."""
    m.quad((x1, y, z0), (x0, y, z0), (x0, y, z1), (x1, y, z1), colour, out=(0, -1, 0))


def old_main(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the portico and Old Main lawn
    wall = col(params, "wall_colour", "#8A7B68")
    lime = col(params, "stone_colour", "#D8D0BE")
    slate = col(params, "roof_colour", "#5F666C")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 5.0))
    pw = float(params.get("portico_w_m", 23.6))
    pd = float(params.get("portico_d_m", 5.8))
    px, pz = _at(f, poly, params, "portico_at_m")  # the centre of the portico's front face
    terrace = float(params.get("terrace_m", 2.2))

    def in_portico(wx, wz, out):
        x, z = _loc(f, wx, wz)
        return abs(x - px) < pw / 2 + 0.5 and pz - 0.5 < z < pz + pd + 0.5

    zm = Mesh()
    footprint_windows(zm, poly, 0.9 + ground, ground + 4.2, min_edge=6.0, skip=in_portico, bay=3.4, rows=1,
                      w=1.3, h=2.2, colour=GLASS, proud=0.06, round_arch=True, arch=0.65)      # arched ground floor
    footprint_windows(zm, poly, ground + 4.8, body_top - 0.6, min_edge=6.0, skip=in_portico, bay=3.4, rows=3,
                      w=1.2, h=2.1, colour=GLASS, proud=0.06)
    outline_parapet(zm, poly, body_top - 0.45, 0.45, lime * 0.92, proud=0.12, inner=False)   # stone eave course
    body_roof(zm, poly, body_top, rise, slate, wall, shape="hipped")
    m = Mesh()
    # the portico: its block (the OSM outline) reads as the deep shaded loggia behind the columns
    x0, x1 = px - pw / 2, px + pw / 2
    prims.panel_z(m, x0 + 0.3, x1 - 0.3, terrace, h, pz - 0.03, wall * 0.6)
    wall_windows(m, (x0 + 1.2, pz - 0.06), (x1 - 1.2, pz - 0.06), terrace + 3.6, h - 1.4, (0, -1), bay=2.9,
                 rows=3, w=1.1, h=2.0, colour=hexrgb("#D9D4C8"), proud=0.0)                   # pale window frames
    wall_windows(m, (x0 + 1.2, pz - 0.09), (x1 - 1.2, pz - 0.09), terrace + 3.6, h - 1.4, (0, -1), bay=2.9,
                 rows=3, w=0.8, h=1.7, colour=GLASS, proud=0.0)
    for k in (-1, 0, 1):                          # three arched doors at the head of the steps
        _arched(m, px + k * 3.0 - 0.9, px + k * 3.0 + 0.9, terrace, terrace + 2.4, pz - 0.08, WOOD * 1.25)
    prims.box(m, px, pz - 1.9, pw + 1.0, 3.8, 0, terrace, lime * 0.9)                      # the terrace
    sm = Mesh()
    steps(sm, 9.0, 0.0, 4.2, terrace, 7, lime * 0.86)
    m.extend(sm.transformed(tx=px, tz=pz - 3.8))
    for sx in (-1, 1):                            # low stone walls flanking the steps
        prims.box(m, px + sx * 5.2, pz - 5.9, 1.0, 4.2, 0, terrace + 0.4, lime * 0.82)
    ytop = h - 1.4
    colonnade(m, x0 + 1.0, x1 - 1.0, pz - 1.7, 8, 0.72, terrace, ytop, lime)
    prims.box(m, px, pz - 1.5, pw + 0.6, 3.4, ytop, h + 0.4, lime * 1.03)                  # entablature
    _soffit(m, x0 - 0.3, x1 + 0.3, pz - 3.2, pz, ytop, lime * 0.6)
    prims.box(m, px, pz - 1.6, pw + 1.4, 3.8, h + 0.4, h + 1.0, lime * 1.08)               # cornice
    prims.box(m, px, pz - 0.6, pw - 0.6, 2.6, h + 1.0, h + 3.6, lime)                       # inscribed attic
    prims.panel_z(m, px - pw * 0.36, px + pw * 0.36, h + 1.6, h + 3.0, pz - 1.92, lime * 0.86)
    # the bell tower, centred behind the portico
    tx, tz = _at(f, poly, params, "tower_at_m")
    top = float(params.get("tower_m", 45.6))
    tm = Mesh()
    yb = h + rise + 1.2                           # the square base clears the ridge
    prims.box(tm, 0, 0, 10.6, 10.6, h, yb, lime)
    prims.box(tm, 0, 0, 11.2, 11.2, yb - 0.5, yb, lime * 1.06)
    yc = yb + 7.4                                 # the clock stage
    cw = 9.0
    prims.box(tm, 0, 0, cw, cw, yb, yc, lime)
    prims.box(tm, 0, 0, cw + 0.8, cw + 0.8, yc, yc + 0.6, lime * 1.07)
    yr = yc + 0.6
    ye = top - 9.6                                # the open belfry: a core with paired corner columns
    prims.box(tm, 0, 0, 5.6, 5.6, yr, ye, lime * 0.97)
    prims.box(tm, 0, 0, 7.6, 7.6, ye, ye + 0.9, lime * 1.06)
    for sx in (-1, 1):
        for sz in (-1, 1):
            for ox, oz in ((0.0, 0.0), (-0.95, 0.0), (0.0, -0.95)):
                prims.frustum(tm, sx * (3.3 + ox), sz * (3.3 + oz), 0.36, 0.3, yr, ye, 6, lime * 1.04, cap=False)
    for face in range(4):
        fm = Mesh()
        zc = -cw / 2
        for sx in (-1, 1):                        # corner pilasters on the clock stage
            prims.box(fm, sx * (cw / 2 - 0.45), zc - 0.15, 0.9, 0.3, yb, yc, lime * 1.04)
        dial(fm, 0, yb + 4.2, zc - 0.03, 1.45, hexrgb("#ECE8DC"), -1, rim_col=lime * 0.7)
        prims.panel_z(fm, -0.7, 0.7, yb + 0.6, yb + 2.4, zc - 0.03, DARK)
        fm.tri((-cw / 2 - 0.4, yc + 0.6, zc - 0.42), (cw / 2 + 0.4, yc + 0.6, zc - 0.42), (0, yc + 2.2, zc - 0.42),
               lime * 1.05, out=(0, 0, -1))                                                    # small pediment
        _arched(fm, -1.2, 1.2, yr + 0.7, ye - 1.5, -2.83, DARK)                              # tall arched opening
        tm.extend(fm.transformed(yaw_deg=90 * face))
    yd = ye + 0.9
    prims.frustum(tm, 0, 0, 3.0, 3.0, yd, yd + 0.9, 8, lime, cap=False)
    prims.dome(tm, 0, 0, 3.1, yd + 0.9, 3.5, 8, 3, lime * 0.98)
    yl = yd + 4.2
    prims.frustum(tm, 0, 0, 0.75, 0.75, yl, yl + 2.2, 6, lime)
    prims.frustum(tm, 0, 0, 0.9, 0.0, yl + 2.2, top, 6, lime * 0.95)
    m.extend(tm.transformed(tx=tx, tz=tz))
    # dormers on the front slope either side of the portico
    zmain = pz + pd
    for k in range(-12, 13):
        x = px + k * 4.0
        if abs(x - px) < pw / 2 + 1.5:
            continue
        zf = _front_z(f, poly, x)
        zf2 = _front_z(f, poly, x + 1.0 if x > px else x - 1.0)
        if zf is None or zf2 is None or abs(zf - zmain) > 0.6 or abs(zf2 - zmain) > 0.6:
            continue
        z = zf + 1.6
        prims.box(m, x, z, 1.9, 2.0, h, h + 2.5, wall * 0.95)
        prims.gable(m, x - 1.1, x + 1.1, z - 1.1, z + 1.0, h + 2.5, h + 3.4, wall, slate, ridge_axis="z")
        prims.panel_z(m, x - 0.95, x + 0.95, h + 0.3, h + 2.5, z - 1.02, hexrgb("#E2DED4"))
        prims.panel_z(m, x - 0.55, x + 0.55, h + 0.6, h + 2.2, z - 1.05, GLASS)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def schwab(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the arched loggia (south-west end)
    cream = col(params, "wall_colour", "#E2DCCB")
    roofc = col(params, "roof_colour", "#7B7D7A")
    h = body_top - ground
    front = f.reach(0, -1)
    lw = float(params.get("loggia_w_m", 13.5))
    zm = Mesh()

    def loggia(wx, wz, out):
        x, z = _loc(f, wx, wz)
        return abs(x) < lw / 2 + 1.0 and z < -front + 1.0

    outline_parapet(zm, poly, ground, 1.5, cream * 0.88, proud=0.1, inner=False)            # the base course
    footprint_windows(zm, poly, ground + 2.4, body_top - 1.6, min_edge=5.0, skip=loggia, bay=4.4, rows=2,
                      w=1.4, h=2.7, colour=GLASS, proud=0.07)
    outline_parapet(zm, poly, body_top - 0.9, 0.9, cream * 1.06, proud=0.45, inner=False)   # the deep cornice
    outline_parapet(zm, poly, body_top, 1.1, cream, proud=0.08, inner=True)                  # the parapet
    body_roof(zm, poly.buffer(-1.0, join_style=2), body_top + 0.3, float(params.get("roof_rise_m", 3.4)),
              roofc, cream, shape="hipped")
    m = Mesh()
    z = -front
    g = float(params.get("loggia_floor_m", 1.6))
    aw = lw / 3
    for k in range(4):                            # piers between the three arches
        x = -lw / 2 + k * aw
        prims.box(m, x, z - 0.35, 1.3, 0.7, 0, h - 1.0, cream * 1.04)
    for k in range(3):
        x = -lw / 2 + (k + 0.5) * aw
        r = aw / 2 - 0.85
        _arched(m, x - r - 0.3, x + r + 0.3, g, h - 2.6 - r, z - 0.02, cream * 0.9)
        _arched(m, x - r, x + r, g, h - 2.6 - r, z - 0.05, DARK)
        prims.box(m, x, z - 0.35, 2 * r, 0.5, g + 3.6, g + 3.75, DARK)                     # iron balcony rail
        prims.box(m, x, z - 0.35, 2 * r, 0.5, g + 3.0, g + 3.1, DARK)
        prims.panel_z(m, x - 0.8, x + 0.8, g, g + 2.6, z - 0.08, WOOD)
    sm = Mesh()
    steps(sm, lw - 1.0, 0.0, 2.4, g, 5, cream * 0.86)
    m.extend(sm.transformed(tz=z))
    out = f.place(m, ground)
    out.extend(zm)
    return out


def pattee(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the entrance at the head of the Mall
    buff = col(params, "wall_colour", "#D3C3A2")
    h = body_top - ground
    ex, ez = _at(f, poly, params, "entrance_at_m")
    ew = float(params.get("entrance_w_m", 19.0))

    def entrance(wx, wz, out):
        x, z = _loc(f, wx, wz)
        return abs(x - ex) < ew / 2 + 1.0 and abs(z - ez) < 2.5

    zm = Mesh()
    footprint_windows(zm, poly, ground + 2.4, body_top - 2.2, min_edge=6.0, skip=entrance, bay=6.0, rows=1,
                      w=2.2, h=(body_top - ground - 4.6) * 0.95, colour=GLASS, proud=0.07)      # tall windows
    outline_parapet(zm, poly, body_top - 1.2, 0.8, buff * 1.07, proud=0.3, inner=False)      # the cornice
    outline_parapet(zm, poly, body_top - 0.4, 0.8, buff, proud=0.05, inner=True)
    m = Mesh()
    x0, x1 = ex - ew / 2, ex + ew / 2
    hc = float(params.get("centre_m", h))         # the entrance pavilion stands above the wings
    cd = float(params.get("centre_d_m", 14.0))
    if hc > h + 0.5:
        prims.box(m, ex, ez + cd / 2, ew + 3.0, cd, h - 0.4, hc - 1.2, buff)
        prims.box(m, ex, ez + cd / 2 - 0.15, ew + 3.6, cd + 0.6, hc - 1.2, hc - 0.6, buff * 1.07)
        prims.box(m, ex, ez + cd / 2, ew + 3.0, cd, hc - 0.6, hc, buff * 0.98)
    h = hc
    prims.panel_z(m, x0 + 0.4, x1 - 0.4, 1.4, h - 3.0, ez - 0.03, buff * 0.66)               # the shaded loggia
    for k in (-1.5, -0.5, 0.5, 1.5):              # doors with tall windows over them between the columns
        x = ex + k * ew / 5
        prims.panel_z(m, x - 1.0, x + 1.0, 1.4, 4.4, ez - 0.06, WOOD)
        prims.panel_z(m, x - 1.0, x + 1.0, 5.4, h - 4.4, ez - 0.06, GLASS)
    for k in range(6):                            # end piers and four square columns in antis
        x = x0 + 1.0 + k * (ew - 2.0) / 5
        w = 2.0 if k in (0, 5) else 1.4
        prims.box(m, x, ez - 1.0, w, 2.0 if k in (0, 5) else 1.4, 1.4, h - 3.0, buff * 1.04)
    prims.box(m, ex, ez - 1.2, ew + 0.4, 2.4, h - 3.0, h - 1.2, buff * 1.06)               # the entablature
    _soffit(m, x0, x1, ez - 2.4, ez, h - 3.0, buff * 0.6)
    prims.box(m, ex, ez - 1.5, ew + 6.0, 3.0, 0, 1.4, buff * 0.9)                            # the entrance terrace
    sm = Mesh()
    steps(sm, ew + 2.0, 0.0, 3.2, 1.4, 5, buff * 0.86)
    m.extend(sm.transformed(tx=ex, tz=ez - 3.0))
    tx, tz = _at(f, poly, params, "tower_at_m")   # the book-tower block behind the entrance
    top = float(params.get("tower_m", 21.6))
    tw, td = float(params.get("tower_w_m", 20.0)), float(params.get("tower_d_m", 11.0))
    prims.box(m, tx, tz, tw, td, h - 0.5, top - 1.0, buff)
    prims.box(m, tx, tz, tw + 0.8, td + 0.8, top - 1.0, top - 0.5, buff * 1.07)
    prims.box(m, tx, tz, tw, td, top - 0.5, top, buff * 0.98)
    for zz, facing in ((tz - td / 2 - 0.05, -1), (tz + td / 2 + 0.05, 1)):
        for k in range(5):
            x = tx - tw * 0.36 + k * tw * 0.18
            prims.panel_z(m, x - 1.2, x + 1.2, h + 0.3, top - 1.7, zz, GLASS, facing=facing)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"old_main": old_main, "schwab": schwab, "pattee": pattee}
