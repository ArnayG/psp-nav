"""UMass Amherst landmark models (`type: model` in tools/campuses/umass.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  dubois   the W. E. B. Du Bois Library (Edward Durell Stone, 1973): a 28-storey square tower of red-brown brick
           with slit windows, banded by projecting concrete floor courses, a deeper band at the top floors and
           a recessed concrete crown.
"""
import math

from shapely.geometry.polygon import orient

from models import prims
from models.campus_kit import col
from zone_common import Mesh


def dubois(poly, ground, body_top, params, stone, roof):
    concrete = col(params, "trim_colour", "#CFC8BA")
    h = body_top - ground
    storeys = int(params.get("storeys", 28))
    every = int(params.get("band_every", 2))
    storey = h / storeys
    m = Mesh()
    p = max(getattr(poly, "geoms", [poly]), key=lambda g: g.area)
    pts = list(orient(p.simplify(0.8), sign=1.0).exterior.coords)
    longest = max(zip(pts, pts[1:]), key=lambda e: math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]))
    crown_yaw = math.atan2(longest[1][1] - longest[0][1], longest[1][0] - longest[0][0])
    for (ax, az), (bx, bz) in zip(pts, pts[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L < 4.0:
            continue
        ux, uz = (bx - ax) / L, (bz - az) / L
        ox, oz = uz, -ux
        yaw = math.atan2(uz, ux)
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        for r in range(every, storeys, every):                  # projecting concrete floor courses
            y = r * storey
            prims.box(m, mx + ox * 0.3, mz + oz * 0.3, L + 0.6, 0.6, y - 0.55, y, concrete, yaw=yaw)
        prims.box(m, mx + ox * 0.45, mz + oz * 0.45, L + 0.9, 0.9, h - 2 * storey, h + 0.3, concrete, yaw=yaw)
    c = p.centroid                                              # the recessed crown
    r = math.sqrt(p.area) * 0.36
    prims.box(m, c.x, c.y, r * 2, r * 2, h + 0.3, h + storey * 1.5, concrete * 0.95, yaw=crown_yaw)
    return m.transformed(ty=ground)


MODELS = {"dubois": dubois}
