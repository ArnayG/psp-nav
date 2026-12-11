"""UC San Diego landmark models (`type: model` in tools/campuses/ucsd.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  geisel   Geisel Library (William Pereira, 1970): an inverted ziggurat of concrete and glass. A concrete podium
           and a glazed core carry six tower floors whose deep cantilevered slabs step out floor by floor to the
           widest at the sixth storey and back in above, the glass set back behind each slab edge; concrete
           columns rise from the podium and splay out to the widest floor on every face, under a heavy fascia.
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
    m = Mesh()
    _prism(m, _ring(poly, PODIUM[1], c), 0.0, PODIUM[0] * h, concrete, top=concrete * 0.9)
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
    foot = _ring(poly, 0.44, c)
    knee_y = FLOORS[0][0] * h
    wide = _ring(poly, FLOORS[3][1] - 0.02, c)
    wide_y = FLOORS[3][0] * h
    def mids(pts):                                          # columns at the corners and mid-edge
        return [q for a, b in zip(pts, pts[1:] + pts[:1]) for q in (a, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))]
    for (ax, az), (bx, bz) in zip(mids(foot), mids(wide)):  # columns: up from the podium, then splayed out
        dx, dz = bx - ax, bz - az
        L = math.hypot(dx, dz) or 1.0
        px, pz = -dz / L * 0.6, dx / L * 0.6
        for (x0, y0, z0), (x1, y1, z1) in (((ax, PODIUM[0] * h, az), (ax, knee_y, az)),
                                           ((ax, knee_y, az), (bx, wide_y, bz))):
            q = [(x0 - px, y0, z0 - pz), (x0 + px, y0, z0 + pz), (x1 + px, y1, z1 + pz), (x1 - px, y1, z1 - pz)]
            m.quad(*q, concrete, out=(dx, -0.3 * (y1 - y0), dz))
            m.quad(q[1], q[0], q[3], q[2], concrete * 0.85, out=(-dx, 0.3 * (y1 - y0), -dz))
    return m.transformed(ty=ground)


MODELS = {"geisel": geisel}
