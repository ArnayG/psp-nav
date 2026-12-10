"""Fountains (original low-poly models): a generic round basin, White Plaza's "Claw" (White
Memorial Fountain: dark bronze prongs curling up out of a round pool), Tanner Fountain (a
square, stepped pool with a grid of jets) and the Red Hoop (Shumway) Fountain by Green Library. Local builders use local coords (base centre at the
origin, y up); the *_from_footprint helpers build in zone coords from OSM rings."""
import math

import numpy as np
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient as shp_orient

from zone_common import Mesh, earcut_polygon, hexrgb
from models.prims import frustum, ngon

STONE = hexrgb("#D3C3A6")
STONE_DARK = hexrgb("#B5A486")
WATER = hexrgb("#5A9CC8")
WATER_LIGHT = hexrgb("#9CCBE6")
SPRAY = hexrgb("#E2F0F8")
BRONZE_DARK = hexrgb("#3B3027")
BRONZE = hexrgb("#7A5A36")
HOOP_RED = hexrgb("#B8322A")
PAVERS = hexrgb("#C9B99A")


def _disc(m, cx, cz, r, y, n, col):
    pts = ngon(cx, cz, r, n)
    for k in range(1, n - 1):
        m.tri((pts[0][0], y, pts[0][1]), (pts[k][0], y, pts[k][1]), (pts[k + 1][0], y, pts[k + 1][1]), col, out=(0, 1, 0))


def basin(radius=3.0, rim_h=0.5, n=12, jet=True):
    """Generic round fountain: stone rim ring, water surface, optional central pedestal + jet.
    Local coords, base at y=0. ~5n+20 tris."""
    m = Mesh()
    rw = max(0.3, radius * 0.08)
    frustum(m, 0, 0, radius, radius, 0.0, rim_h, n, STONE, cap=False)           # outer rim wall
    frustum(m, 0, 0, radius - rw, radius - rw, rim_h, rim_h - 0.25, n, STONE_DARK, cap=False)  # inner face
    ro, ri = ngon(0, 0, radius, n, math.pi / n), ngon(0, 0, radius - rw, n, math.pi / n)
    for k in range(n):                                                            # rim top
        a, b = ro[k], ro[(k + 1) % n]
        c, d = ri[(k + 1) % n], ri[k]
        m.quad((a[0], rim_h, a[1]), (b[0], rim_h, b[1]), (c[0], rim_h, c[1]), (d[0], rim_h, d[1]), STONE * 1.05, out=(0, 1, 0))
    _disc(m, 0, 0, radius - rw, rim_h - 0.25, n, WATER)
    if jet:
        frustum(m, 0, 0, radius * 0.18, radius * 0.14, 0.0, rim_h + 0.5, 6, STONE)
        frustum(m, 0, 0, radius * 0.10, 0.0, rim_h + 0.5, rim_h + 0.5 + radius * 0.6, 5, SPRAY)
    return m


def _prong(m, base, out_dir, h, r0, segs=4):
    """A tapered 4-sided prong rising from base and curling outwards (a 'claw')."""
    ox, oz = out_dir
    pts = []
    for i in range(segs + 1):
        t = i / segs
        # quarter-circle-ish curl: mostly up first, then out and slightly down at the tip
        ang = t * math.radians(110)
        R = h * 0.55
        dx = R * (1 - math.cos(ang))
        dy = R * math.sin(ang) * 1.6
        pts.append((base[0] + ox * dx, base[1] + dy, base[2] + oz * dx, r0 * (1 - 0.8 * t)))
    px, pz = -oz, ox
    for (x0, y0, z0, ra), (x1, y1, z1, rb) in zip(pts[:-1], pts[1:]):
        sq0 = [(x0 + px * sx * ra + ox * sz * ra, y0, z0 + pz * sx * ra + oz * sz * ra) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        sq1 = [(x1 + px * sx * rb + ox * sz * rb, y1, z1 + pz * sx * rb + oz * sz * rb) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        c = np.array([(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2])
        for k in range(4):
            a0, b0, a1, b1 = sq0[k], sq0[(k + 1) % 4], sq1[k], sq1[(k + 1) % 4]
            mid = (np.array(a0) + np.array(b0) + np.array(a1) + np.array(b1)) / 4 - c
            m.quad(a0, b0, b1, a1, BRONZE_DARK if k % 2 else BRONZE_DARK * 1.25, out=mid)


def claw(radius=7.0, sculpture_h=5.5, n=16):
    """White Memorial Fountain ('The Claw'). Local coords, base at y=0."""
    m = basin(radius, rim_h=0.55, n=n, jet=False)
    frustum(m, 0, 0, 1.6, 1.3, 0.0, 0.9, 6, BRONZE_DARK)                 # central bronze hub
    for k in range(7):
        a = 2 * math.pi * k / 7 + 0.3
        d = (math.cos(a), math.sin(a))
        h = sculpture_h * (0.85 + 0.3 * ((k * 37) % 7) / 7)
        _prong(m, (d[0] * 0.8, 0.6, d[1] * 0.8), d, h, 0.42)
    for k in range(5):                                                      # spray around the hub
        a = 2 * math.pi * k / 5
        frustum(m, math.cos(a) * 2.6, math.sin(a) * 2.6, 0.18, 0.0, 0.3, 1.6, 4, SPRAY)
    return m


def tanner(size=12.0):
    """Tanner Fountain: shallow stepped square pool with a grid of low jets. Local coords."""
    m = Mesh()
    h = size / 2
    for i, (s, y0, y1) in enumerate(((h, 0.0, 0.25), (h - 0.8, 0.25, 0.45))):     # two shallow steps
        pts = [(-s, -s), (s, -s), (s, s), (-s, s)]
        for k in range(4):
            a, b = pts[k], pts[(k + 1) % 4]
            mid = ((a[0] + b[0]) / 2, 0, (a[1] + b[1]) / 2)
            m.quad((a[0], y0, a[1]), (b[0], y0, b[1]), (b[0], y1, b[1]), (a[0], y1, a[1]), STONE if i == 0 else STONE_DARK, out=mid)
        r = s - 0.8
        inner = [(-r, -r), (r, -r), (r, r), (-r, r)]
        for k in range(4):
            a, b, c, d = pts[k], pts[(k + 1) % 4], inner[(k + 1) % 4], inner[k]
            m.quad((a[0], y1, a[1]), (b[0], y1, b[1]), (c[0], y1, c[1]), (d[0], y1, d[1]), STONE * 1.04, out=(0, 1, 0))
    w = h - 1.6
    m.quad((-w, 0.3, -w), (w, 0.3, -w), (w, 0.3, w), (-w, 0.3, w), WATER, out=(0, 1, 0))
    for i in range(-2, 3):
        for j in range(-2, 3):
            x, z = i * w * 0.38, j * w * 0.38
            hh = 1.4 if (i, j) == (0, 0) else (0.9 if abs(i) + abs(j) <= 2 else 0.5)
            frustum(m, x, z, 0.16, 0.0, 0.3, 0.3 + hh, 4, SPRAY)
    return m


def red_hoop(radius=4.5, n=12):
    """Red Hoop (Shumway) Fountain: a low round stone basin on a paved apron, a big red steel hoop standing
    on edge across the pool. Local coords. ~5n + 2n + 48 tris."""
    m = basin(radius, rim_h=0.45, n=n, jet=False)
    ro, ri = ngon(0, 0, radius + 1.6, n, math.pi / n), ngon(0, 0, radius, n, math.pi / n)
    for k in range(n):                                          # pavers round the rim (not a pool on the lawn)
        a, b, c, d = ro[k], ro[(k + 1) % n], ri[(k + 1) % n], ri[k]
        m.quad((a[0], 0.04, a[1]), (b[0], 0.04, b[1]), (c[0], 0.04, c[1]), (d[0], 0.04, d[1]), PAVERS, out=(0, 1, 0))
    R, t, segs = radius * 0.62, 0.16, 8                         # the hoop: an 8-gon ring of 3-sided tube in the x-y plane
    cy = R + 0.15
    ring = [(R * math.sin(2 * math.pi * k / segs), cy - R * math.cos(2 * math.pi * k / segs)) for k in range(segs)]
    for k in range(segs):
        (x0, y0), (x1, y1) = ring[k], ring[(k + 1) % segs]
        prof = []
        for (x, y) in ((x0, y0), (x1, y1)):
            dx, dy = x / R, (y - cy) / R                        # outward in the hoop plane
            prof.append([(x + dx * t * c1, y + dy * t * c1, t * s1)
                         for c1, s1 in ((math.cos(a), math.sin(a)) for a in (0.0, 2.09, 4.19))])
        for j in range(3):
            p0, p1, q1, q0 = prof[0][j], prof[0][(j + 1) % 3], prof[1][(j + 1) % 3], prof[1][j]
            mid = ((p0[0] + q1[0]) / 2, (p0[1] + q1[1]) / 2 - cy, (p0[2] + q1[2]) / 2)
            m.quad(p0, p1, q1, q0, HOOP_RED, out=mid)
    return m


def from_footprint(kind, fp, ground_y):
    """Place a fountain in zone coords fitted to an OSM footprint. kind: 'claw' | 'tanner' | 'basin'.
    -> (Mesh, centre (x, z), radius)."""
    outer = Polygon(fp.exterior) if fp.geom_type == "Polygon" else fp.convex_hull
    c = outer.centroid
    r = math.sqrt(outer.area / math.pi)
    if kind == "claw":
        # the OSM relation is the surrounding ledge (outer) with the pool as its hole
        pool = max((Polygon(h) for h in fp.interiors), key=lambda p: p.area) if fp.interiors else None
        rp = math.sqrt(pool.area / math.pi) if pool is not None else r * 0.75
        mesh = claw(radius=rp)
        ledge = Mesh()
        from models.prims import frustum as fr
        fr(ledge, 0, 0, r, r, 0.0, 0.25, 16, STONE_DARK, cap=False)
        ro, ri = ngon(0, 0, r, 16, math.pi / 16), ngon(0, 0, rp, 16, math.pi / 16)
        for k in range(16):
            a, b, cc, d = ro[k], ro[(k + 1) % 16], ri[(k + 1) % 16], ri[k]
            ledge.quad((a[0], 0.25, a[1]), (b[0], 0.25, b[1]), (cc[0], 0.25, cc[1]), (d[0], 0.25, d[1]), STONE, out=(0, 1, 0))
        mesh.extend(ledge)
    elif kind == "tanner":
        mrr = outer.minimum_rotated_rectangle
        cs = list(mrr.exterior.coords)
        e = (cs[1][0] - cs[0][0], cs[1][1] - cs[0][1])
        side = math.sqrt(outer.area) * 1.05
        yaw = math.degrees(math.atan2(e[0], -e[1])) % 90.0
        mesh = tanner(side).transformed(yaw_deg=yaw)
    elif kind == "red_hoop":
        mesh = red_hoop(r)
    else:
        mesh = basin(r)
    gy = float(ground_y(c.x, c.y))
    return mesh.transformed(tx=c.x, ty=gy - 0.05, tz=c.y), (c.x, c.y), r
