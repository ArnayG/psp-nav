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


def build(fp, field_y, ground_y=None):
    """fp: stadium polygon (outer ring + one hole = field) in zone xz. field_y: field height.
    ground_y(x, z): terrain height for draping the field markings. -> (Mesh, rim_y)."""
    outer, hole = bowl_footprint(fp)
    c = hole.centroid
    far = 2 * max(outer.bounds[2] - outer.bounds[0], outer.bounds[3] - outer.bounds[1])
    ol, il = outer.exterior, hole.exterior
    O, I = [], []
    for k in range(N):
        a = -2 * math.pi * k / N            # clockwise in xz == CCW seen from above (+y)
        o, i = _ray_hit(ol, c, a, far), _ray_hit(il, c, a, far)
        if o is None or i is None:
            continue
        O.append(o); I.append(i)
    O, I = np.array(O), np.array(I)
    n = len(O)
    m = Mesh()
    y0, rim = field_y, field_y + RIM_H
    # stepped bowl: tread + riser per tier
    prev = I
    prev_y = y0 + 1.2
    # front wall around the field
    for k in range(n):
        a, b = I[k], I[(k + 1) % n]
        out = (c.x - (a[0] + b[0]) / 2, 0, c.y - (a[1] + b[1]) / 2)
        m.quad((a[0], y0 - 0.3, a[1]), (b[0], y0 - 0.3, b[1]), (b[0], prev_y, b[1]), (a[0], prev_y, a[1]), CONCRETE, out=out)
    for t in range(1, TIERS + 1):
        f = t / TIERS
        cur = I + (O - I) * (0.04 + 0.92 * f)
        cy = y0 + 1.2 + (RIM_H - 2.0) * f
        col = SEAT_RED if (t % 3) else SEAT_GREY
        for k in range(n):
            a0, b0 = prev[k], prev[(k + 1) % n]
            a1, b1 = cur[k], cur[(k + 1) % n]
            out_in = (c.x - (a0[0] + b0[0]) / 2, 0, c.y - (a0[1] + b0[1]) / 2)
            # tread (horizontal) at prev_y from prev ring outwards to cur ring
            m.quad((a0[0], prev_y, a0[1]), (b0[0], prev_y, b0[1]), (b1[0], prev_y, b1[1]), (a1[0], prev_y, a1[1]),
                   CONCRETE_DARK if t == 1 else col * 0.92, out=(0, 1, 0))
            # riser facing the field
            m.quad((a1[0], prev_y, a1[1]), (b1[0], prev_y, b1[1]), (b1[0], cy, b1[1]), (a1[0], cy, a1[1]), col, out=out_in)
        prev, prev_y = cur, cy
    # rim walkway from the last tier to the outer ring, and the outer wall
    for k in range(n):
        a0, b0 = prev[k], prev[(k + 1) % n]
        a1, b1 = O[k], O[(k + 1) % n]
        m.quad((a0[0], prev_y, a0[1]), (b0[0], prev_y, b0[1]), (b1[0], rim, b1[1]), (a1[0], rim, a1[1]), CONCRETE, out=(0, 1, 0))
        out = ((a1[0] + b1[0]) / 2 - c.x, 0, (a1[1] + b1[1]) / 2 - c.y)
        for (ya, yb, col) in ((y0 - 1.0, rim - 2.2, CONCRETE_DARK), (rim - 2.2, rim - 1.4, CONCRETE * 0.9), (rim - 1.4, rim, CONCRETE)):
            m.quad((a1[0], ya, a1[1]), (b1[0], ya, b1[1]), (b1[0], yb, b1[1]), (a1[0], yb, a1[1]), col, out=out)
        if k % 2 == 0:      # portal openings on the outer wall
            mx, mz = (a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2
            ux, uz = b1[0] - a1[0], b1[1] - a1[1]
            L = math.hypot(ux, uz) or 1.0
            ux, uz = ux / L, uz / L
            nx, nz = out[0], out[2]
            nl = math.hypot(nx, nz) or 1.0
            nx, nz = nx / nl * 0.08, nz / nl * 0.08
            w = min(2.0, L * 0.3)
            m.quad((mx - ux * w + nx, y0, mz - uz * w + nz), (mx + ux * w + nx, y0, mz + uz * w + nz),
                   (mx + ux * w + nx, y0 + 3.2, mz + uz * w + nz), (mx - ux * w + nx, y0 + 3.2, mz - uz * w + nz),
                   hexrgb("#4A443E"), out=out)
    # press box on the west side (min x of the outer ring)
    kw = int(np.argmin(O[:, 0]))
    px, pz = (O[kw][0] + prev[kw][0]) / 2, (O[kw][1] + prev[kw][1]) / 2
    yaw = math.atan2(O[kw][1] - c.y, O[kw][0] - c.x) + math.pi / 2
    box(m, px, pz, 60.0, 6.0, rim - 2.0, rim + 6.0, CONCRETE, top_col=CONCRETE_DARK, yaw=yaw)
    box(m, px + math.cos(yaw - math.pi / 2) * 3.05, pz + math.sin(yaw - math.pi / 2) * 3.05, 56.0, 0.1, rim + 1.0, rim + 4.5, GLASS, top=False, yaw=yaw)
    # light towers at four quadrants
    for k in (n // 8, 3 * n // 8, 5 * n // 8, 7 * n // 8):
        x, z = O[k]
        frustum(m, x, z, 0.6, 0.4, rim, rim + 16.0, 4, CONCRETE_DARK)
        box(m, x, z, 4.0, 1.0, rim + 16.0, rim + 18.5, WHITE, yaw=math.atan2(z - c.y, x - c.x) + math.pi / 2)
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
    return m, rim
