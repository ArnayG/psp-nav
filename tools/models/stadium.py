"""Stanford Stadium (original low-poly model): a stepped seating bowl between the OSM stadium
ring's hole (the field edge) and its outer ring, cardinal-red and grey seating bands, a
concrete outer wall with a rim walkway, a press box on the west side, light towers and white
yard lines with cardinal end zones on the field. Built directly in zone coordinates."""
import math

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient as shp_orient

from zone_common import Mesh, hexrgb
from models.prims import box, frustum

CONCRETE = hexrgb("#C9C2B4")
CONCRETE_DARK = hexrgb("#A39B8C")
SEAT_RED = hexrgb("#9E2A2B")
SEAT_GREY = hexrgb("#8E8A86")
WHITE = hexrgb("#F2F2EE")
CARDINAL = hexrgb("#8C1515")
GLASS = hexrgb("#3E4A56")

N = 56            # samples around the bowl
TIERS = 9         # seating steps
RIM_H = 14.0      # rim above the field


def _ray_hit(ring_line, c, ang, far):
    ray = LineString([(c.x, c.y), (c.x + math.cos(ang) * far, c.y + math.sin(ang) * far)])
    hit = ray.intersection(ring_line)
    if hit.is_empty:
        return None
    pts = [hit] if hit.geom_type == "Point" else [g for g in getattr(hit, "geoms", []) if g.geom_type == "Point"]
    if not pts:
        return None
    p = max(pts, key=lambda q: q.distance(c))
    return p.x, p.y


def bowl_footprint(fp):
    """Smoothed (convex) outer ring and field hole used for both the mesh and the collider."""
    outer = Polygon(fp.exterior).convex_hull
    hole = max((Polygon(h) for h in fp.interiors), key=lambda p: p.area) if fp.interiors else outer.buffer(-30)
    return outer, hole.convex_hull


def hidden_ring(fp):
    """Where the bowl stands in for the ground: the seating ring between the field and the outer wall."""
    outer, hole = bowl_footprint(fp)
    return outer.buffer(-1.0).difference(hole.buffer(1.0))


def build(fp, field_y, ground_y=None, *, far=False):
    """fp: stadium polygon (outer ring + one hole = field) in zone xz. field_y: field height.
    ground_y(x, z): terrain height for draping the field markings. -> (Mesh, rim_y).
    far: the far stand-in (16 spokes, two seating bands, no portals / towers / markings), so the zone's
    collider-box stand-in (the collider stands a wall's height over the berm) never shows as a floating slab."""
    n_spokes, tiers = (16, 2) if far else (N, TIERS)
    outer, hole = bowl_footprint(fp)
    c = hole.centroid
    far = 2 * max(outer.bounds[2] - outer.bounds[0], outer.bounds[3] - outer.bounds[1])
    ol, il = outer.exterior, hole.exterior
    O, I = [], []
    for k in range(n_spokes):
        a = -2 * math.pi * k / n_spokes            # clockwise in xz == CCW seen from above (+y)
        o, i = _ray_hit(ol, c, a, far), _ray_hit(il, c, a, far)
        if o is None or i is None:
            continue
        O.append(o); I.append(i)
    O, I = np.array(O), np.array(I)
    n = len(O)
    m = Mesh()
    y0, rim = field_y, field_y + RIM_H
    # The real bowl is dug into an earth berm, and the DEM has it: each spoke's rim sits on the berm
    # crest along it (between 4 m and RIM_H above the field), so no rim floats over low ground; the
    # terrain under the seating ring is culled by the zone build (hide_terrain), so the berm no longer
    # pokes through the seats in jagged stripes (walk QA 2026-12-09).
    def tg(x, z):
        return float(ground_y(x, z)) if ground_y is not None else -1e9

    rim_k = np.full(n, rim)
    if ground_y is not None:
        for k in range(n):
            crest = max(tg(*(I[k] + (O[k] - I[k]) * f)) for f in np.linspace(0.3, 1.0, 8))
            rim_k[k] = min(rim, max(y0 + 4.0, crest + 0.4))
    rings = [I]
    heights = [np.full(n, y0 + 1.2)]
    for t in range(1, tiers + 1):
        f = t / tiers
        cur = I + (O - I) * (0.04 + 0.92 * f)
        plan = y0 + 1.2 + (rim_k - 2.0 - y0 - 1.2) * f
        rings.append(cur)
        heights.append(np.maximum(plan, heights[-1] + 0.25))
    # front wall around the field
    for k in range(n):
        a, b = I[k], I[(k + 1) % n]
        ya, yb = heights[0][k], heights[0][(k + 1) % n]
        out = (c.x - (a[0] + b[0]) / 2, 0, c.y - (a[1] + b[1]) / 2)
        m.quad((a[0], y0 - 0.3, a[1]), (b[0], y0 - 0.3, b[1]), (b[0], yb, b[1]), (a[0], ya, a[1]), CONCRETE, out=out)
    for t in range(1, tiers + 1):
        prev, cur, py, cy = rings[t - 1], rings[t], heights[t - 1], heights[t]
        col = SEAT_RED if (t % 3 or far) else SEAT_GREY
        for k in range(n):
            j = (k + 1) % n
            a0, b0 = prev[k], prev[j]
            a1, b1 = cur[k], cur[j]
            out_in = (c.x - (a0[0] + b0[0]) / 2, 0, c.y - (a0[1] + b0[1]) / 2)
            m.quad((a0[0], py[k], a0[1]), (b0[0], py[j], b0[1]), (b1[0], py[j], b1[1]), (a1[0], py[k], a1[1]),
                   CONCRETE_DARK if t == 1 else col * 0.92, out=(0, 1, 0))
            m.quad((a1[0], py[k], a1[1]), (b1[0], py[j], b1[1]), (b1[0], cy[j], b1[1]), (a1[0], cy[k], a1[1]), col, out=out_in)
    prev, py = rings[-1], heights[-1]
    rim_y = np.maximum(rim_k, py + 0.2)
    # rim walkway from the last tier to the outer ring, and the outer wall down into the berm
    for k in range(n):
        j = (k + 1) % n
        a0, b0 = prev[k], prev[j]
        a1, b1 = O[k], O[j]
        ra, rb = rim_y[k], rim_y[j]
        m.quad((a0[0], py[k], a0[1]), (b0[0], py[j], b0[1]), (b1[0], rb, b1[1]), (a1[0], ra, a1[1]), CONCRETE, out=(0, 1, 0))
        out = ((a1[0] + b1[0]) / 2 - c.x, 0, (a1[1] + b1[1]) / 2 - c.y)
        for (da, db, col) in ((None, 2.2, CONCRETE_DARK), (2.2, 1.4, CONCRETE * 0.9), (1.4, 0.0, CONCRETE)):
            ya0 = y0 - 1.0 if da is None else ra - da
            yb0 = y0 - 1.0 if da is None else rb - da
            m.quad((a1[0], ya0, a1[1]), (b1[0], yb0, b1[1]), (b1[0], rb - db, b1[1]), (a1[0], ra - db, a1[1]), col, out=out)
        if k % 2 == 0 and not far:      # portal openings on the outer wall, where it stands clear of the berm
            mx, mz = (a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2
            gy = max(y0, tg(mx, mz))
            if gy + 3.2 > min(ra, rb) - 2.2:
                continue
            ux, uz = b1[0] - a1[0], b1[1] - a1[1]
            L = math.hypot(ux, uz) or 1.0
            ux, uz = ux / L, uz / L
            nx, nz = out[0], out[2]
            nl = math.hypot(nx, nz) or 1.0
            nx, nz = nx / nl * 0.08, nz / nl * 0.08
            w = min(2.0, L * 0.3)
            m.quad((mx - ux * w + nx, gy, mz - uz * w + nz), (mx + ux * w + nx, gy, mz + uz * w + nz),
                   (mx + ux * w + nx, gy + 3.2, mz + uz * w + nz), (mx - ux * w + nx, gy + 3.2, mz - uz * w + nz),
                   hexrgb("#4A443E"), out=out)
    # press box on the west side (min x of the outer ring)
    kw = int(np.argmin(O[:, 0]))
    px, pz = (O[kw][0] + prev[kw][0]) / 2, (O[kw][1] + prev[kw][1]) / 2
    yaw = math.atan2(O[kw][1] - c.y, O[kw][0] - c.x) + math.pi / 2
    rw = float(rim_y[kw])
    box(m, px, pz, 60.0, 6.0, rw - 2.0, rw + 6.0, CONCRETE, top_col=CONCRETE_DARK, yaw=yaw)
    box(m, px + math.cos(yaw - math.pi / 2) * 3.05, pz + math.sin(yaw - math.pi / 2) * 3.05, 56.0, 0.1, rw + 1.0, rw + 4.5, GLASS, top=False, yaw=yaw)
    if far:
        return m, float(rim_y.max())
    # light towers at four quadrants
    for k in (n // 8, 3 * n // 8, 5 * n // 8, 7 * n // 8):
        x, z = O[k]
        rk = float(rim_y[k])
        frustum(m, x, z, 0.6, 0.4, rk, rk + 16.0, 4, CONCRETE_DARK)
        box(m, x, z, 4.0, 1.0, rk + 16.0, rk + 18.5, WHITE, yaw=math.atan2(z - c.y, x - c.x) + math.pi / 2)
    # field markings (on top of the parent's draped pitch paint)
    mrr = hole.minimum_rotated_rectangle
    cs = list(mrr.exterior.coords)[:4]
    e1 = np.subtract(cs[1], cs[0]); e2 = np.subtract(cs[2], cs[1])
    ax = e1 if np.linalg.norm(e1) > np.linalg.norm(e2) else e2
    ux, uz = ax / np.linalg.norm(ax)
    px_, pz_ = -uz, ux
    half_l, half_w = 50.0, 24.4                 # 100 yd field ~ 91 m + end zones, 53 yd wide

    def P(s, w):
        x, z = c.x + ux * s + px_ * w, c.y + uz * s + pz_ * w
        y = (float(ground_y(x, z)) if ground_y is not None else field_y) + 0.3
        return (x, y, z)

    def Q(s0, s1, w0, w1, col):
        ws = np.linspace(w0, w1, 5) if abs(w1 - w0) > 10 else [w0, w1]      # drape long strips
        ss = np.linspace(s0, s1, 9) if abs(s1 - s0) > 10 else [s0, s1]
        for i in range(len(ss) - 1):
            for j in range(len(ws) - 1):
                m.quad(P(ss[i], ws[j]), P(ss[i + 1], ws[j]), P(ss[i + 1], ws[j + 1]), P(ss[i], ws[j + 1]), col, out=(0, 1, 0))
    for s in np.arange(-45.7, 45.8, 9.14):      # every 10 yards
        Q(s - 0.3, s + 0.3, -half_w, half_w, WHITE)
    for sgn in (-1, 1):                         # end zones
        Q(sgn * 45.7, sgn * 54.8, -half_w, half_w, CARDINAL) if sgn > 0 else Q(-54.8, -45.7, -half_w, half_w, CARDINAL)
    Q(-54.8, 54.8, half_w - 0.2, half_w + 0.2, WHITE)
    Q(-54.8, 54.8, -half_w - 0.2, -half_w + 0.2, WHITE)
    return m, float(rim_y.max())
