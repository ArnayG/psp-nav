"""UC San Diego landmark models (`type: model` in tools/campuses/ucsd.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  geisel   Geisel Library (William Pereira, 1970): an inverted ziggurat of concrete and glass. A concrete podium
           and a glazed core carry six tower floors whose deep cantilevered slabs step out floor by floor to the
           widest at the sixth storey and back in above, the glass set back behind each slab edge; sixteen square
           concrete columns rise from the podium and lean out, standing clear of the glass under the slab edges,
           to the widest floor on every face, under a heavy fascia.
"""
import math

from shapely import affinity

from models.campus_kit import col
from zone_common import Mesh

# tower floors: (bottom as a fraction of the full height, scale of the footprint at the slab edge)
FLOORS = ((0.30, 0.62), (0.42, 0.76), (0.54, 0.89), (0.66, 1.00), (0.78, 0.97), (0.88, 0.90))
PODIUM = (0.20, 0.62)                       # the concrete base: top fraction, scale
PIER = 0.30                                 # the glazed core under the tower


def _ring(poly, s, c):
    hull = affinity.scale(poly.convex_hull.simplify(1.0), s, s, origin=c)
    pts = list(hull.exterior.coords)[:-1]
    if hull.exterior.is_ccw is False:
        pts.reverse()
    return pts


def _prism(m, pts, y0, y1, side, top=None, bottom=None):
    cx = sum(p[0] for p in pts) / len(pts)
    cz = sum(p[1] for p in pts) / len(pts)
    for (ax, az), (bx, bz) in zip(pts, pts[1:] + pts[:1]):
        m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), side,
               out=((ax + bx) / 2 - cx, 0.0, (az + bz) / 2 - cz))
    for y, colour, up in ((y1, top, 1), (y0, bottom, -1)):
        if colour is None:
            continue
        for (ax, az), (bx, bz) in zip(pts, pts[1:] + pts[:1]):
            m.tri((cx, y, cz), (ax, y, az), (bx, y, bz), colour, out=(0, up, 0))


def geisel(poly, ground, body_top, params, stone, roof):
    concrete = col(params, "trim_colour", "#CFC8BA")
    glass = col(params, "glass_colour", "#4C5F6B")
    h = float(params.get("tower_m", 30.0))
    c = poly.centroid
    # opt-in `podium_ground: high`: the site falls ~5 m north from Library Walk, and on the footprint's lowest
    # ground the podium roof sat level with the south walk, burying the base storey and the piers' feet (ref 01).
    # Stand the tower on the podium ring's highest terrain, the base floors' glass set back under a deck slab and
    # the piers carried down past it to the ground (refs 01, 02: no blank podium wall).
    lift = 0.0
    y_at = params.get("_y_at")
    if params.get("podium_ground") == "high" and y_at is not None:
        import numpy as np
        ring = np.asarray(_ring(poly, PODIUM[1], c))
        lift = float(np.clip(np.max(y_at(ring[:, 0], ring[:, 1])) - ground, 0.0, 8.0))
    m = Mesh()
    pod = lift + PODIUM[0] * h
    if params.get("podium_ground") == "high":           # the base floors glazed behind the piers, under a deck slab
        deck = float(params.get("deck_m", 1.1))        # ref 01: a deep concrete fascia over the entrance glass,
        _prism(m, _ring(poly, PODIUM[1], c), pod - deck, pod, concrete, top=concrete * 0.9,   # in front of the
               bottom=concrete * 0.72)                                                       # piers' feet
        _prism(m, _ring(poly, PODIUM[1] - 0.06, c), 0.0, pod - deck, glass)
    else:
        _prism(m, _ring(poly, PODIUM[1], c), 0.0, pod, concrete, top=concrete * 0.9)
    tower = m
    m = Mesh()
    _prism(m, _ring(poly, PIER, c), PODIUM[0] * h, FLOORS[0][0] * h, glass)
    tops = [f[0] for f in FLOORS[1:]] + [1.0 - 0.05]
    for (b, s), t in zip(FLOORS, tops):
        y0, y1 = b * h, t * h
        slab = 1.1
        _prism(m, _ring(poly, s, c), y0, y0 + slab, concrete, bottom=concrete * 0.72)   # the cantilevered slab
        _prism(m, _ring(poly, s - 0.07, c), y0 + slab, y1, glass)                      # recessed glass
    top = tops[-1] * h
    _prism(m, _ring(poly, FLOORS[-1][1] + 0.02, c), top, top + 1.4, concrete, top=concrete * 0.95,
           bottom=concrete * 0.72)                                                      # the roof fascia
    _prism(m, _ring(poly, 0.3, c), top + 1.4, h, concrete, top=concrete)               # the mechanical crown
    # the splayed columns (ref 01, 02): square concrete piers standing outside the glass, under the slab edges.
    # Upright from the podium roof to the first tower floor, then leaning out radially on the line that keeps
    # them between each floor's glass (s - 0.07) and its slab edge (s), to the widest floor's slab.
    margin = float(params.get("column_inset", 0.035))
    knee_y, knee_s = FLOORS[0][0] * h, FLOORS[0][1] - margin
    wide_y, wide_s = FLOORS[3][0] * h + 1.1, FLOORS[3][1] - margin
    cw, cd = float(params.get("column_w_m", 1.7)), float(params.get("column_d_m", 1.3))
    foot = -lift if params.get("podium_ground") == "high" else PODIUM[0] * h   # down past the glazed base floors
    def mids(pts):                                          # columns at the corners and mid-edge
        return [q for a, b in zip(pts, pts[1:] + pts[:1]) for q in (a, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))]
    for (ax, az), (bx, bz) in zip(mids(_ring(poly, knee_s, c)), mids(_ring(poly, wide_s, c))):
        rx, rz = bx - c.x, bz - c.y
        L = math.hypot(rx, rz) or 1.0
        rx, rz = rx / L, rz / L                             # radial (out) and tangential unit vectors
        tx, tz = -rz, rx
        for (x0, y0, z0), (x1, y1, z1) in (((ax, foot, az), (ax, knee_y, az)),
                                           ((ax, knee_y, az), (bx, wide_y, bz))):
            for (u, v), (u2, v2), shade in (((1, -1), (1, 1), 1.0), ((1, 1), (-1, 1), 0.86),
                                            ((-1, 1), (-1, -1), 0.8), ((-1, -1), (1, -1), 0.9)):
                def at(x, y, z, a, b):
                    return (x + tx * a * cw / 2 + rx * b * cd / 2, y, z + tz * a * cw / 2 + rz * b * cd / 2)
                nx, nz = tx * (u + u2) + rx * (v + v2), tz * (u + u2) + rz * (v + v2)
                m.quad(at(x0, y0, z0, u, v), at(x0, y0, z0, u2, v2), at(x1, y1, z1, u2, v2), at(x1, y1, z1, u, v),
                       concrete * shade, out=(nx, 0.0, nz))
    tower.extend(m.transformed(ty=lift))
    return tower.transformed(ty=ground)


MODELS = {"geisel": geisel}
