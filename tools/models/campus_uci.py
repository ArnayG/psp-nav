"""UC Irvine landmark models (`type: model` in tools/campuses/uci.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  pereira   William Pereira's 1960s concrete halls round Aldrich Park (Langson Library, the Social Science
            Tower, Steinhaus): the extruded body wrapped in a white precast sun screen, a deep slab at every
            floor and closely set vertical fins over the upper storeys, the ground floor left open behind them
            and a heavy roof fascia.
"""
import math

from shapely.geometry.polygon import orient

from models import prims
from models.campus_kit import col
from zone_common import Mesh


def pereira(poly, ground, body_top, params, stone, roof):
    white = col(params, "trim_colour", "#E4E0D6")
    h = body_top - ground
    storeys = int(params.get("storeys", max(2, round(h / 4.2))))
    storey = h / storeys
    base = float(params.get("base_m", storey))           # fins start above the ground floor
    bay = float(params.get("fin_bay_m", 2.6))
    depth = float(params.get("fin_depth_m", 1.1))
    slab = float(params.get("slab_depth_m", 1.4))
    min_edge = float(params.get("min_edge_m", 6.0))
    m = Mesh()
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p.simplify(float(params.get("simplify_m", 0.8))), sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < min_edge:
                continue
            ux, uz = (bx - ax) / L, (bz - az) / L
            ox, oz = uz, -ux                                    # outward normal (exterior is CCW)
            yaw = math.atan2(uz, ux)
            mx, mz = (ax + bx) / 2, (az + bz) / 2
            for r in range(1, storeys + 1):                    # a slab at every floor and the roof fascia
                y = r * storey
                d = slab * (1.25 if r == storeys else 1.0)
                prims.box(m, mx + ox * d / 2, mz + oz * d / 2, L + d, d, y - (0.9 if r == storeys else 0.45),
                          y + (0.5 if r == storeys else 0.0), white, yaw=yaw)
            n = max(1, int(L // bay))
            for i in range(1, n):                              # fins over the upper storeys
                t = L * i / n
                cx, cz = ax + ux * t + ox * depth / 2, az + uz * t + oz * depth / 2
                prims.box(m, cx, cz, 0.35, depth, base, h, white, yaw=yaw)
    return m.transformed(ty=ground)


MODELS = {"pereira": pereira}
