"""UConn landmark models (`type: model` in tools/campuses/uconn.yaml).

Our own low-poly geometry from public facts, USGS 3DEP LiDAR and Commons photos (reference only). Storrs is
1920s-30s Colonial Revival red brick with limestone and white wood trim, and the concrete dome of the arena.
  wilbur_cross   The Wilbur Cross Building (1939, the old library): red brick on a limestone base storey, tall
                 round-headed windows, a hipped slate roof over the whole spread footprint, and a white lantern
                 cupola with a gilded dome on its brick base.
  gampel         Harry A. Gampel Pavilion (1990): a concrete ring wall under a deep fascia band and the low white
                 geodesic dome of the arena.
  congregational Storrs Congregational Church (1929): a brick meeting house under a gable roof, a white
                 four-column Corinthian portico and pediment, and the brick clock tower behind it rising to white
                 belfry stages and a spire.
"""
from shapely.geometry import Polygon

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, dial, footprint_windows, outline_parapet, portico
from zone_common import Mesh, hexrgb

WHITE = "#ECE9E1"
GOLD = hexrgb("#C9A43A")
DOOR = hexrgb("#E8E5DC")


def _band(f, poly, z0, z1):
    ring = [f.to_world(x, z) for x, z in ((-200, z0), (200, z0), (200, z1), (-200, z1))]
    return poly.intersection(Polygon(ring))


def wilbur_cross(poly, ground, body_top, params, stone, roof):
    brick = col(params, "wall_colour", "#93493A")
    lime = col(params, "stone_colour", "#CFC6B2")
    slate = col(params, "roof_colour", "#5B5E66")
    wood = col(params, "trim_colour", WHITE)
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 4.0))
    base = float(params.get("base_m", 2.8))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape="hipped")
    outline_parapet(zm, poly, ground, base, lime, proud=0.1, inner=False)                    # limestone base storey
    outline_parapet(zm, poly, body_top - 0.7, 0.7, lime, proud=0.08, inner=False)            # limestone cornice
    footprint_windows(zm, poly, ground + 0.5, ground + base - 0.4, min_edge=7.0, bay=5.6, storey=base, w=1.6,
                      h=1.2, rows=1, colour=GLASS, proud=0.13)
    for ww, hh, colour, proud in ((2.3, h - base - 3.2 + 0.3, lime, 0.04), (1.9, h - base - 3.2, GLASS, 0.07)):
        footprint_windows(zm, poly, ground + base + 1.0, body_top - 1.4, min_edge=7.0, bay=5.6, storey=h, w=ww,
                          h=hh, rows=1, colour=colour, proud=proud, round_arch=True, arch=ww / 2)
    c = poly.centroid
    e, n = params.get("cupola_at_m", [0.0, 0.0])
    cx, cz = c.x + float(e), c.y - float(n)
    ridge = body_top + rise
    w = float(params.get("cupola_w_m", 4.4))
    y = ridge - 1.0
    prims.box(zm, cx, cz, w + 1.2, w + 1.2, y - 1.5, y + 1.8, brick)                          # the brick base
    prims.box(zm, cx, cz, w, w, y + 1.8, y + 4.6, wood)                                       # the square stage
    prims.box(zm, cx, cz, w + 0.4, w + 0.4, y + 4.6, y + 5.0, wood * 1.03)
    top = y + 5.0
    lr = w * 0.42
    prims.frustum(zm, cx, cz, lr, lr, top, top + 4.2, 8, wood, cap=False)                     # the open lantern
    prims.frustum(zm, cx, cz, lr * 0.8, lr * 0.8, top + 0.6, top + 3.4, 8, GLASS * 0.7, cap=False)
    prims.frustum(zm, cx, cz, lr + 0.25, lr + 0.25, top + 4.2, top + 4.6, 8, wood * 1.03)
    prims.dome(zm, cx, cz, lr + 0.1, top + 4.6, lr * 1.25, 8, 3, GOLD)                        # the gilded dome
    prims.frustum(zm, cx, cz, 0.12, 0.0, top + 4.6 + lr * 1.25, top + 6.4 + lr * 1.25, 4, GOLD)
    return zm


def gampel(poly, ground, body_top, params, stone, roof):
    concrete = col(params, "wall_colour", "#B4ADA2")
    white = col(params, "roof_colour", "#E9EBEA")
    h = body_top - ground
    c = poly.centroid
    r = (poly.area / 3.14159) ** 0.5
    top = ground + float(params.get("dome_top_m", 38.5))
    m = Mesh()
    fb = float(params.get("fascia_m", 2.4))
    prims.frustum(m, c.x, c.y, r * 1.03, r * 1.03, body_top - fb, body_top, 24, concrete * 0.92,
                  cap_col=concrete * 0.85)                                                    # the fascia band
    prims.frustum(m, c.x, c.y, r * 0.99, r * 0.97, body_top, body_top + 1.2, 24, concrete * 0.96, cap=False)
    prims.dome(m, c.x, c.y, r * 0.97, body_top + 1.2, top - body_top - 1.2, 24, 4, white)     # the geodesic dome
    outline_parapet(m, poly, ground, float(params.get("entry_m", 3.6)), hexrgb("#5A5F62"), proud=0.06,
                    inner=False)                                                              # the recessed ground floor
    return m


def congregational(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 135: the portico and tower to the south-east
    brick = col(params, "wall_colour", "#8E4636")
    wood = col(params, "trim_colour", WHITE)
    slate = col(params, "roof_colour", "#4E5257")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 5.5))
    pd = float(params.get("portico_d_m", 3.5))
    front = f.reach(0, -1)
    main = _band(f, poly, -front + pd, 200)
    zm = Mesh()
    body_roof(zm, main, body_top, rise, slate, brick, shape="gabled")
    for ww, hh, colour, proud in ((2.0, 4.6, wood, 0.03), (1.6, 4.2, GLASS, 0.06)):
        footprint_windows(zm, main, ground + 3.0, body_top - 1.2, min_edge=8.0, bay=4.6, storey=h, w=ww, h=hh,
                          rows=1, colour=colour, proud=proud, round_arch=True, arch=ww / 2)
    outline_parapet(zm, main, body_top - 0.6, 0.6, wood, proud=0.06, inner=False)
    m = Mesh()
    pw = float(params.get("portico_w_m", 11.0))
    zf = -front
    for x in (-pw * 0.3, 0.0, pw * 0.3):          # three white doors behind the columns
        prims.panel_z(m, x - 0.9, x + 0.9, 0.6, 3.4, zf - 0.04, DOOR, facing=-1)
        prims.panel_z(m, x - 0.8, x + 0.8, 4.6, 7.2, zf - 0.04, GLASS, facing=-1, arch=0.8)
    ptop = portico(m, pw, zf - 0.1, 1.6, 4, h - 1.6, wood, slate, pediment=False, y0=0.0, col_r=0.42)
    width = f.reach(1, 0) + f.reach(-1, 0)
    prims.gable(m, -pw / 2 - 0.3, pw / 2 + 0.3, zf - 2.0, zf + pd + 0.6, ptop, ptop + rise * pw / width * 0.95,
                wood, slate, ridge_axis="z")                                                # the portico pediment
    tw = float(params.get("tower_w_m", 5.6))
    tz = zf + pd + tw / 2 + float(params.get("tower_in_m", 0.4))
    shaft = h + float(params.get("shaft_m", 5.5))
    prims.box(m, 0, tz, tw, tw, h - 1.0, shaft, brick)                                      # the brick clock stage
    for face in range(4):
        dm = Mesh()
        dial(dm, 0, shaft - 1.6, -tw / 2 - 0.01, tw * 0.17, hexrgb("#F2EFE6"), -1, rim_col=hexrgb("#2B2B2B"))
        m.extend(dm.transformed(yaw_deg=90 * face, tz=tz))
    prims.box(m, 0, tz, tw + 0.5, tw + 0.5, shaft, shaft + 0.8, wood)                       # cornice
    s1 = shaft + 0.8
    prims.box(m, 0, tz, tw - 0.6, tw - 0.6, s1, s1 + 4.6, wood)                             # the belfry stage
    for face in range(4):
        pm = Mesh()
        prims.panel_z(pm, -0.8, 0.8, s1 + 0.9, s1 + 3.4, -(tw - 0.6) / 2 - 0.02, GLASS * 0.7, facing=-1, arch=0.8)
        m.extend(pm.transformed(yaw_deg=90 * face, tz=tz))
    prims.box(m, 0, tz, tw - 0.2, tw - 0.2, s1 + 4.6, s1 + 5.2, wood * 1.03)
    s2 = s1 + 5.2
    lr = tw * 0.36
    prims.frustum(m, 0, tz, lr, lr, s2, s2 + 3.6, 8, wood, cap=False)                       # the octagonal lantern
    prims.frustum(m, 0, tz, lr * 0.82, lr * 0.82, s2 + 0.6, s2 + 3.0, 8, GLASS * 0.7, cap=False)
    prims.frustum(m, 0, tz, lr + 0.2, lr * 0.9, s2 + 3.6, s2 + 4.1, 8, wood * 1.03)
    spire_top = float(params.get("spire_top_m", 40.0))
    prims.frustum(m, 0, tz, lr * 0.8, 0.0, s2 + 4.1, spire_top, 8, wood)                     # the spire
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"wilbur_cross": wilbur_cross, "gampel": gampel, "congregational": congregational}
