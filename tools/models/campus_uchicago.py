"""University of Chicago landmark models (`type: model` in tools/campuses/uchicago.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (reference only). Collegiate Gothic in
grey-cream Indiana limestone; the quads have steep red-orange clay tile roofs, the chapel and Mandel slate.
  rockefeller   Rockefeller Memorial Chapel (Goodhue, 1928): cross-plan nave under a steep slate gable, a square
                carillon tower to ~63 m on the east flank north of the crossing (OSM's tower part) with buttressed corners and a pinnacled parapet.
  harper        Harper Memorial Library (1912): the reading-room range under a steep tile gable, tall lancet
                windows to the Midway, two square towers at its ends with octagonal corner turrets and pinnacles.
  mitchell      Mitchell Tower (1908, after Magdalen Tower): square limestone tower, belfry lancets, a
                crenellated parapet with four octagonal corner turrets and pinnacles.
"""
from models import prims
from models.campus_kit import GLASS, Frame, body_roof, box_windows, col, footprint_windows, wall_windows
from zone_common import Mesh


def _turreted_top(m, cx, cz, w, d, y, colour, parapet=1.6, turret_h=4.5, pin_h=3.5, turret_r=None,
                  merlons=True, sides=8, mid_pins=False):
    """Parapet on a w x d tower top at y (battlemented, or a plain pierced-parapet band when merlons is
    False), with octagonal corner turrets and pinnacles; mid_pins adds a pinnacle at each side's middle."""
    r = turret_r or min(w, d) * 0.11
    n = max(3, int(w / 2.2))
    if not merlons:
        prims.box(m, cx, cz, w + 0.5, d + 0.5, y - 0.05, y + parapet, colour * 0.97)
        n = 0
    for side in (-1, 1):
        for k in range(n):
            if k % 2 == 0:
                x = cx - w / 2 + w * (k + 0.5) / n
                prims.box(m, x, cz + side * (d / 2 - 0.3), w / n, 0.6, y, y + parapet, colour)
                z = cz - d / 2 + d * (k + 0.5) / n
                prims.box(m, cx + side * (w / 2 - 0.3), z, 0.6, d / n, y, y + parapet, colour)
    if merlons:
        prims.box(m, cx, cz, w, d, y - 0.05, y + parapet * 0.45, colour * 0.97)
    for sx in (-1, 1):
        for sz in (-1, 1):
            tx, tz = cx + sx * (w / 2 - r * 0.6), cz + sz * (d / 2 - r * 0.6)
            prims.frustum(m, tx, tz, r, r, y - 3.0, y + turret_h, sides, colour * 1.02, cap=False)
            prims.frustum(m, tx, tz, r * 1.12, 0.0, y + turret_h, y + turret_h + pin_h, sides, colour * 1.05)
    if mid_pins:
        for px, pz in ((cx, cz - d / 2), (cx, cz + d / 2), (cx - w / 2, cz), (cx + w / 2, cz)):
            prims.frustum(m, px, pz, r * 0.6, 0.0, y + parapet, y + parapet + pin_h * 1.2, 4, colour * 1.05,
                          cap=False)


def _lancets(m, x0, x1, z, y0, y1, n, facing, width=None):
    """Tall pointed dark windows on a facade plane at local z (facing -1 = -z / front, +1 = back)."""
    step = (x1 - x0) / n
    w = width or step * 0.45
    zz = z + facing * 0.06
    for k in range(n):
        x = x0 + step * (k + 0.5)
        a, b = (x - w / 2, x + w / 2) if facing < 0 else (x + w / 2, x - w / 2)
        m.quad((a, y0, zz), (b, y0, zz), (b, y1, zz), (a, y1, zz), GLASS, out=(0, 0, facing))
        m.tri((a, y1, zz), (b, y1, zz), (x, y1 + w * 0.9, zz), GLASS, out=(0, 0, facing))


def _stone(params, default):
    return col(params, "stone_colour", params.get("wall_colour", default))


def rockefeller(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 0: local -z = north
    lime = _stone(params, "#BDB4A2")
    slate = col(params, "roof_colour", "#5E646B")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 13.0)), slate, lime, shape="gabled")
    m = Mesh()
    front, back = f.reach(0, -1), f.reach(0, 1)
    tw = float(params.get("tower_w_m", 15.0))
    tx, tz = params.get("tower_at_m", (0.0, -front + tw / 2 - 1.0))   # [right, back] of the centroid
    top = float(params.get("tower_m", 63.0))
    # tall pointed nave and transept windows round the extruded body (not behind the tower)
    wx, wz = f.to_world(tx, tz)
    footprint_windows(zm, poly, ground + 4.5, body_top - 2.5, min_edge=6.0, bay=8.0, storey=40.0, w=2.8, h=13.0,
                      arch=2.4, rows=1, skip=lambda x, z, o: abs(x - wx) < tw / 2 + 2 and abs(z - wz) < tw / 2 + 2)
    m.extend(_rock_tower(tw, top, lime, h))
    m = m.transformed(tx=tx, tz=tz)
    # the south (Midway) gable front: a great window
    _lancets(m, -6, 6, back, h * 0.25, h * 0.85, 1, 1, width=7.0)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def _rock_tower(tw, top, lime, h):
    m = Mesh()
    tz = 0.0
    prims.box(m, 0, tz, tw, tw, 0, top - 7.0, lime)
    for sx in (-1, 1):                                       # stepped corner buttresses
        for sz in (-1, 1):
            prims.frustum(m, sx * (tw / 2 + 0.9), tz + sz * (tw / 2 + 0.9), 2.4, 1.5, 0, top - 7.0, 4,
                          lime * 0.99, phase=0.785, cap=False)
    for face in (-1, 1):                                     # belfry lancets on all four faces
        _lancets(m, -tw / 2 + 2, tw / 2 - 2, tz + face * tw / 2, top - 22, top - 10, 3, face, width=2.2)
    for sx in (-1, 1):
        mm = Mesh()
        _lancets(mm, -tw / 2 + 2, tw / 2 - 2, sx * tw / 2, top - 22, top - 10, 3, sx, width=2.2)
        m.extend(mm.transformed(yaw_deg=90, tx=0, tz=tz))
    # a pierced parapet band with corner and mid-side pinnacles (lean: the chapel's far stand-in shares a
    # 700-tri chunk with its neighbours and the Midway canopy)
    _turreted_top(m, 0, tz, tw, tw, top - 7.0, lime, parapet=2.0, turret_h=3.5, pin_h=4.0, turret_r=1.7,
                  merlons=False, sides=6, mid_pins=True)
    return m


def harper(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 180: local -z = south, the Midway front
    lime = _stone(params, "#BAB4A7")
    tile = col(params, "roof_colour", "#A8654F")
    h = body_top - ground
    m = Mesh()
    half = min(f.reach(1, 0), f.reach(-1, 0))
    front, back = f.reach(0, -1), f.reach(0, 1)
    depth = front + back
    tw = min(float(params.get("tower_w_m", 13.0)), depth * 0.62)
    tower_top = float(params.get("tower_m", 38.0))
    xs = (-half + tw / 2 + 0.5, half - tw / 2 - 0.5)
    rise = float(params.get("roof_rise_m", 10.0))
    # reading room range between the towers: steep tile gable along the long axis
    x0, x1 = xs[0] + tw / 2, xs[1] - tw / 2
    zc = (back - front) / 2
    prims.gable(m, x0, x1, -front + 0.4, back - 0.4, h, h + rise, lime, tile, ridge_axis="x")
    nl = int(params.get("lancets", 7))
    _lancets(m, x0 + 1, x1 - 1, -front, h * 0.46, h - 3.6, nl, -1, width=2.6)   # the reading-room storey
    _lancets(m, x0 + 1, x1 - 1, back, h * 0.46, h - 3.6, nl, 1, width=2.6)
    for facing, z in ((-1, -front), (1, back)):                                # battlemented parapet
        zz = z + facing * 0.05
        m.quad((x0, h - 0.2, zz), (x1, h - 0.2, zz), (x1, h + 0.7, zz), (x0, h + 0.7, zz), lime * 0.97,
               two_sided=True)
        nm = max(4, int((x1 - x0) / 3.2))
        for k in range(0, nm, 2):
            a = x0 + (x1 - x0) * k / nm
            b = a + (x1 - x0) / nm
            m.quad((a, h + 0.7, zz), (b, h + 0.7, zz), (b, h + 1.5, zz), (a, h + 1.5, zz), lime * 0.97,
                   two_sided=True)
    # the two lower storeys: square-headed mullioned windows all round (zone coords, the extruded body)
    zm = Mesh()
    footprint_windows(zm, poly, ground + 1.4, ground + h * 0.40, min_edge=6.0, bay=3.4, storey=4.0, w=1.5, h=2.3,
                      rows=2)
    for x in xs:
        prims.box(m, x, zc, tw, depth - 0.6, h - 0.2, tower_top - 2.0, lime)
        for facing, zf in ((-1, -front), (1, back)):                           # the towers' reading-room storey
            wall_windows(m, (x - tw / 2, zf), (x + tw / 2, zf), h * 0.44, h - 2.5, (0, facing), bay=3.6,
                         storey=5.0, w=1.4, h=4.0, arch=1.0, rows=2)
        box_windows(m, x, zc, tw, depth - 0.6, h + 2.0, tower_top - 11.0, faces="ns" + ("w" if x < 0 else "e"),
                    bay=3.6, storey=4.5, w=1.2, h=2.6, arch=0.9)
        _turreted_top(m, x, zc, tw, depth - 0.6, tower_top - 2.0, lime, parapet=1.4, turret_h=3.0, pin_h=3.0,
                      turret_r=1.3)
        for face, zf in ((-1, zc - (depth - 0.6) / 2), (1, zc + (depth - 0.6) / 2)):
            _lancets(m, x - tw / 2 + 2, x + tw / 2 - 2, zf, tower_top - 10, tower_top - 4, 2, face, width=1.6)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def mitchell(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    lime = _stone(params, "#B8B0A0")
    h = body_top - ground
    m = Mesh()
    w = f.reach(1, 0) + f.reach(-1, 0)
    d = f.reach(0, 1) + f.reach(0, -1)
    for face in (-1, 1):
        _lancets(m, -w / 2 + 1.2, w / 2 - 1.2, face * d / 2, h - 10, h - 2.5, 2, face, width=1.4)
        mm = Mesh()
        _lancets(mm, -d / 2 + 1.2, d / 2 - 1.2, face * w / 2, h - 10, h - 2.5, 2, face, width=1.4)
        m.extend(mm.transformed(yaw_deg=90))
    box_windows(m, 0, 0, w, d, 3.0, h - 11.5, bay=4.0, storey=13.0, w=1.0, h=2.6, arch=0.6)
    # lean (its far stand-in shares a tight chunk with the Hutchinson Court gables): plain parapet band
    _turreted_top(m, 0, 0, w, d, h, lime, parapet=1.4, turret_h=3.5, pin_h=3.0, turret_r=1.0, merlons=False,
                  sides=6)
    return f.place(m, ground)


MODELS = {"rockefeller": rockefeller, "harper": harper, "mitchell": mitchell}
