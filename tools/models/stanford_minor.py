"""Smaller Stanford landmarks (original low-poly models placed from their OSM footprints):

  sunken_diamond   Sunken Diamond: the baseball field sunk below the surrounding berm, with dirt
                   infield, grass square, mound, foul lines, warning track, outfield fence and stepped
                   grandstands behind home plate.
  frost            Frost Amphitheater: grass terraces stepping up the bowl from the stage (the bowl
                   itself is in the DEM), the stage platform and its back wall.
  bing_concert     Bing Concert Hall: the elliptical hall drum, flaring slightly as it rises, over a
                   low lobby podium with a glass band.
  mausoleum        Stanford Mausoleum: a small granite temple on a stepped base, four-column portico,
                   pediment roof, bronze door and a pair of sphinxes.

Every builder takes footprints in zone xz and terrain T (y_at / min_under / max_under) and returns
(Mesh, colliders, top_y). Draped ground pieces are triangulated with earcut and lifted above the
ground paint so they never z-fight it.
"""
import math

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient as shp_orient

from zone_common import Mesh, earcut_polygon, hexrgb
from models import facade
from models.prims import box, frustum

DIRT = hexrgb("#B5764A")
INFIELD = hexrgb("#5E9A3E")
CHALK = hexrgb("#F2F0E8")
FENCE = hexrgb("#2E5B3A")
SEATS = hexrgb("#8C2A22")
CONCRETE = hexrgb("#B3AEA4")
RISER_GRASS = hexrgb("#5A7E3C")
STAGE = hexrgb("#9C958A")
STAGE_BACK = hexrgb("#6C5A46")
CREAM = hexrgb("#E4D6BA")
CREAM_DARK = hexrgb("#C9B994")
HALL_ROOF = hexrgb("#A9A79F")
GRANITE = hexrgb("#BDB8AD")
GRANITE_DARK = hexrgb("#A29D93")
BRONZE = hexrgb("#4E4A3A")

LIFT = 0.22          # draped pieces sit above the ground paint (build_zone PAINT_LIFT 0.15)


def _drape(m, geom, T, col, lift=LIFT):
    """Earcut a (multi)polygon and lay it on the terrain surface, `lift` above it."""
    for p in getattr(geom, "geoms", [geom]):
        if p.geom_type != "Polygon" or p.is_empty or p.area < 0.05:
            continue
        tri = earcut_polygon(shp_orient(p, sign=1.0))
        if not len(tri):
            continue
        y = np.asarray(T.y_at(tri[..., 0].ravel(), tri[..., 1].ravel()), float).reshape(tri.shape[:2]) + lift
        P = np.stack([tri[..., 0], y, tri[..., 1]], -1)
        nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = nrm[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)


def _flat(m, geom, y, col, down=False):
    for p in getattr(geom, "geoms", [geom]):
        if p.geom_type != "Polygon" or p.is_empty or p.area < 0.05:
            continue
        tri = earcut_polygon(shp_orient(p, sign=1.0))
        if not len(tri):
            continue
        P = np.stack([tri[..., 0], np.full(tri.shape[:2], y), tri[..., 1]], -1)
        nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = (nrm[:, 1] > 0) if down else (nrm[:, 1] < 0)
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)


def _wall_along(m, line, y0_fn, h, col):
    """Vertical wall `h` tall along a polyline, standing on the terrain (two-sided)."""
    c = list(line.coords)
    for (ax, az), (bx, bz) in zip(c[:-1], c[1:]):
        if math.hypot(bx - ax, bz - az) < 0.05:
            continue
        ya, yb = float(y0_fn(ax, az)), float(y0_fn(bx, bz))
        m.quad((ax, ya, az), (bx, yb, bz), (bx, yb + h, bz), (ax, ya + h, az), col, two_sided=True)


def _ray_exit(poly, o, d, rmax=400.0):
    """Distance from o along unit d to the last crossing of poly's boundary (0 when it misses)."""
    seg = LineString([o, (o[0] + d[0] * rmax, o[1] + d[1] * rmax)])
    hit = seg.intersection(poly.boundary)
    pts = [g for g in getattr(hit, "geoms", [hit]) if g.geom_type == "Point"]
    return max((math.dist(o, (p.x, p.y)) for p in pts), default=0.0)


def _ray_first(poly, o, d, rmax=400.0):
    seg = LineString([o, (o[0] + d[0] * rmax, o[1] + d[1] * rmax)])
    hit = seg.intersection(poly.boundary)
    pts = [g for g in getattr(hit, "geoms", [hit]) if g.geom_type == "Point"]
    return min((math.dist(o, (p.x, p.y)) for p in pts), default=0.0)


# --------------------------------------------------------------------------------------------- diamond

def diamond_frame(pitch, stadium=None):
    """(home (x, z), unit direction home -> centre field) for a baseball pitch outline. The stands
    (stadium outline minus the pitch) are deepest behind home plate, so the backstop is where the
    ray from the pitch centroid towards the stands' centroid leaves the pitch; without a stadium,
    the outline vertex farthest from the centroid. Home plate stands 17 m in front of the backstop."""
    c = pitch.centroid
    o = (c.x, c.y)
    stands = stadium.difference(pitch) if stadium is not None else None
    if stands is not None and stands.area > 50:
        sc = stands.centroid
        d = (sc.x - c.x, sc.y - c.y)
        ln = math.hypot(*d) or 1.0
        d = (d[0] / ln, d[1] / ln)
        r = _ray_exit(pitch, o, d)
        back = (o[0] + d[0] * r, o[1] + d[1] * r)
    else:
        ring = np.asarray(pitch.exterior.coords)[:-1]
        back = tuple(ring[int(np.argmax(np.hypot(ring[:, 0] - c.x, ring[:, 1] - c.y)))])
    dv = (o[0] - back[0], o[1] - back[1])
    ln = math.hypot(*dv) or 1.0
    dv = (dv[0] / ln, dv[1] / ln)
    return (back[0] + dv[0] * 17.0, back[1] + dv[1] * 17.0), dv


def sunken_diamond(pitch, stadium, T):
    """pitch: leisure=pitch outline; stadium: leisure=stadium outline (pitch plus the stands)."""
    m = Mesh()
    pitch = Polygon(pitch.exterior).buffer(0)
    home, (ux, uz) = diamond_frame(pitch, Polygon(stadium.exterior).buffer(0))
    vx, vz = -uz, ux                                         # first-base side is to the right of u
    field_y = float(T.y_at(*home))

    def at(s, t):                                            # s along u, t along v from home
        return (home[0] + ux * s + vx * t, home[1] + uz * s + vz * t)
    bl = 27.43
    q = bl / math.sqrt(2)
    first, second, third = at(q, q), at(2 * q, 0.0), at(q, -q)
    mound = at(18.44, 0.0)
    far = 200.0
    fair = Polygon([home, at(far * 0.7071, far * 0.7071), at(far, 0.0), at(far * 0.7071, -far * 0.7071)])
    infield_arc = Point(mound).buffer(29.0, 24).intersection(fair.buffer(1.0))
    grass_sq = Polygon([home, first, second, third]).buffer(-4.0, join_style="mitre")
    lines = [LineString([home, at(far * 0.7071, far * 0.7071)]), LineString([home, at(far * 0.7071, -far * 0.7071)])]
    chalk = shapely.union_all([ln.buffer(0.18, cap_style="flat") for ln in lines]).intersection(pitch)
    bases = shapely.union_all([Point(p).buffer(0.5, 4) for p in (first, second, third)] + [Point(home).buffer(0.6, 5)])
    paths = shapely.union_all([LineString([home, first, second, third, home]).buffer(1.0)])
    dirt = shapely.union_all([infield_arc, Point(home).buffer(4.0, 16), paths, Point(mound).buffer(2.7, 12)])
    track = pitch.difference(pitch.buffer(-4.5)).intersection(fair).difference(Point(home).buffer(70.0))
    dirt = dirt.union(track).intersection(pitch)
    grass_sq = grass_sq.difference(Point(mound).buffer(2.7, 12))
    dirt = dirt.difference(grass_sq).difference(chalk).difference(bases)
    grass_sq = grass_sq.difference(chalk)
    _drape(m, dirt, T, DIRT)
    _drape(m, grass_sq, T, INFIELD)
    _drape(m, chalk.difference(bases), T, CHALK)
    _drape(m, bases.intersection(pitch), T, CHALK)
    # outfield fence along the fair part of the outline, the backstop net behind home
    outline = pitch.exterior
    fence = outline.intersection(fair.difference(Point(home).buffer(40.0)))
    for ln in getattr(fence, "geoms", [fence]):
        if ln.geom_type == "LineString":
            _wall_along(m, ln, T.y_at, 2.4, FENCE)
    back = outline.intersection(Point(home).buffer(30.0).difference(fair))
    for ln in getattr(back, "geoms", [back]):
        if ln.geom_type == "LineString":
            _wall_along(m, ln, lambda x, z: field_y, 1.2, FENCE * 0.8)

    # grandstands in the berm behind home: tiers between the pitch edge and the stadium outline
    stands = Polygon(stadium.exterior).buffer(0)
    edge = stands.buffer(1.0).exterior
    berm = max(float(T.y_at(*edge.interpolate(s).coords[0])) for s in range(0, int(edge.length), 3))
    n_t, segs = 6, 14
    base = field_y + 0.9
    rise = max(0.35, (berm + 0.3 - base) / n_t)
    th0, th1 = math.radians(100), math.radians(260)          # behind home, past both dugouts
    ring = []
    for i in range(segs + 1):
        th = th0 + (th1 - th0) * i / segs
        d = (ux * math.cos(th) + vx * math.sin(th), uz * math.cos(th) + vz * math.sin(th))
        r_in = max(_ray_exit(pitch, home, d), 6.0)
        r_out = _ray_exit(stands, home, d)
        ring.append((d, r_in, r_out if r_out > r_in + 3.0 else None))
    top = base
    for i in range(segs):
        (da, ia, oa), (db, ib, ob) = ring[i], ring[i + 1]
        if oa is None or ob is None:
            continue
        def P(d, r, y):
            return (home[0] + d[0] * r, y, home[1] + d[1] * r)
        out_a, out_b = (-da[0], -da[1]), (-db[0], -db[1])     # treads face the field
        m.quad(P(da, ia, field_y), P(db, ib, field_y), P(db, ib, base), P(da, ia, base), CONCRETE,
               out=(-(da[0] + db[0]), 0, -(da[1] + db[1])))
        for k in range(n_t):
            ra0, ra1 = ia + (oa - ia) * k / n_t, ia + (oa - ia) * (k + 1) / n_t
            rb0, rb1 = ib + (ob - ib) * k / n_t, ib + (ob - ib) * (k + 1) / n_t
            # each tier steps up the berm: never below the slope it is built into
            def ground(d, r0_, r1_):
                rs = (r0_, (r0_ + r1_) / 2, r1_)
                return max(float(T.y_at(home[0] + d[0] * r, home[1] + d[1] * r)) for r in rs) + 0.3
            ga, gb = ground(da, ra0, ra1), ground(db, rb0, rb1)
            ya, yb = max(base + rise * k, ga), max(base + rise * k, gb)
            col = SEATS * (0.94 if k % 2 else 1.0)
            m.quad(P(da, ra0, ya), P(db, rb0, yb), P(db, rb1, yb), P(da, ra1, ya), col, out=(0, 1, 0))
            if k < n_t - 1:
                na = max(base + rise * (k + 1), ground(da, ra1, ia + (oa - ia) * (k + 2) / n_t))
                nb = max(base + rise * (k + 1), ground(db, rb1, ib + (ob - ib) * (k + 2) / n_t))
            else:
                na, nb = ya + rise, yb + rise
            m.quad(P(da, ra1, ya), P(db, rb1, yb), P(db, rb1, max(nb, yb + 0.3)), P(da, ra1, max(na, ya + 0.3)), CONCRETE,
                   out=(-(da[0] + db[0]), 0, -(da[1] + db[1])))
            top = max(top, ya + rise, yb + rise)
        _ = out_a, out_b
    # press box on top behind home
    pb = at(-(_ray_exit(stands, home, (-ux, -uz)) - 4.0), 0.0)
    yaw = math.degrees(math.atan2(vx, -vz))
    box(m, pb[0], pb[1], 14.0, 4.0, top - 0.2, top + 3.2, CREAM, top_col=HALL_ROOF, yaw=-yaw)
    cols = [(stands.difference(pitch).buffer(0), top)] if stands.difference(pitch).area > 10 else []
    return m, cols, top


# --------------------------------------------------------------------------------------------- frost

def frost(poly, T, steps=10):
    """Terraces as darker grass risers in arcs about the stage at the bowl's low point."""
    m = Mesh()
    poly = Polygon(poly.exterior).buffer(0)
    # the stage: lowest terrain in the bowl, sampled on a grid
    minx, minz, maxx, maxz = poly.bounds
    xs, zs = np.meshgrid(np.arange(minx, maxx, 4.0), np.arange(minz, maxz, 4.0))
    inside = shapely.contains_xy(poly.buffer(-6.0), xs, zs)
    hs = np.asarray(T.y_at(xs[inside], zs[inside]), float)
    k = int(np.argmin(hs))
    low = (float(xs[inside][k]), float(zs[inside][k]))
    # the bowl rises away from the stage towards the outline's far side
    c = poly.centroid
    ax, az = c.x - low[0], c.y - low[1]
    ln = math.hypot(ax, az) or 1.0
    ax, az = ax / ln, az / ln
    stage_c = (low[0] - ax * 6.0, low[1] - az * 6.0)
    if not poly.contains(Point(stage_c)):
        stage_c = low
    rmax = max(math.dist(stage_c, p) for p in poly.exterior.coords)
    r0 = 14.0
    step = (rmax - r0) / steps
    sector = Polygon([stage_c] + [(stage_c[0] + 400 * math.cos(math.atan2(az, ax) + t),
                                   stage_c[1] + 400 * math.sin(math.atan2(az, ax) + t))
                                  for t in np.linspace(-1.35, 1.35, 9)])
    bands = []
    for i in range(steps):
        r = r0 + step * (i + 1)
        band = Point(stage_c).buffer(r, 10).difference(Point(stage_c).buffer(r - 1.3, 10))
        bands.append(band)
    risers = shapely.union_all(bands).intersection(sector).intersection(poly.buffer(-1.5))
    _drape(m, risers, T, RISER_GRASS)
    # stage platform and the back wall behind it (facing up the bowl)
    yaw = math.degrees(math.atan2(ax, -az))
    sg = Polygon([(stage_c[0] + dx, stage_c[1] + dz) for dx, dz in ((-9, -5), (9, -5), (9, 5), (-9, 5))])
    sg = shapely.affinity.rotate(sg, -yaw, origin=stage_c)
    gy = T.min_under(sg)
    top = T.max_under(sg) + 1.2
    box(m, stage_c[0], stage_c[1], 18.0, 10.0, gy - 0.3, top, STAGE, top_col=STAGE * 1.08, yaw=-yaw)
    bx, bz = stage_c[0] - ax * 5.6, stage_c[1] - az * 5.6
    box(m, bx, bz, 20.0, 1.2, gy - 0.3, top + 5.0, STAGE_BACK, yaw=-yaw)
    return m, [(sg, top)], top


# --------------------------------------------------------------------------------------------- Bing hall

def bing_concert(poly, T, segs=16):
    """Lobby podium on the footprint; the elliptical hall drum rising out of it."""
    poly = Polygon(poly.exterior).simplify(0.4, preserve_topology=True)
    base = T.min_under(poly) - 0.4
    pod_top = base + 0.4 + 7.0
    # the podium: one continuous lobby glass band per wall (cheap: a few cells an edge), flat roof, fascia
    m = Mesh()
    poly = shp_orient(poly, sign=1.0)
    g0 = base + 0.4
    trim = hexrgb("#F1E9D8")
    for a, b, L, u, n in facade._edges(poly.exterior):
        band = [(0.8, L - 0.8)] if L > 4.0 else []
        facade._cell_rows(m, a, u, n, L, [(base, g0 + 0.6, ("solid", CREAM * 0.86)),
                                          (g0 + 0.6, g0 + 4.6, ("win", CREAM, facade.GLASS_LIGHT, band)),
                                          (g0 + 4.6, pod_top - 0.6, ("solid", CREAM)),
                                          (pod_top - 0.6, pod_top, ("solid", trim))])
    facade.flat_cap(m, poly, pod_top, HALL_ROOF)
    mrr = poly.minimum_rotated_rectangle
    cc = list(mrr.exterior.coords)[:4]
    e1 = (cc[1][0] - cc[0][0], cc[1][1] - cc[0][1])
    e2 = (cc[2][0] - cc[1][0], cc[2][1] - cc[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    major = e1 if l1 >= l2 else e2
    th = math.atan2(major[1], major[0])
    a, b = max(l1, l2) * 0.33, min(l1, l2) * 0.36
    c = poly.centroid
    y0, y1 = pod_top - 0.5, pod_top + 16.5

    def ring(scale, y):
        out = []
        for i in range(segs):
            t = 2 * math.pi * i / segs
            px, pz = a * scale * math.cos(t), b * scale * math.sin(t)
            out.append((c.x + px * math.cos(th) - pz * math.sin(th), y, c.y + px * math.sin(th) + pz * math.cos(th)))
        return out
    lo, mid, hi = ring(1.0, y0), ring(1.0, pod_top + 1.2), ring(1.07, y1)
    for i in range(segs):
        j = (i + 1) % segs
        o = ((lo[i][0] + lo[j][0]) / 2 - c.x, 0, (lo[i][2] + lo[j][2]) / 2 - c.y)
        m.quad(lo[i], lo[j], mid[j], mid[i], CREAM_DARK, out=o)                # recessed reveal at the podium
        m.quad(mid[i], mid[j], hi[j], hi[i], CREAM if i % 2 else CREAM * 0.97, out=o)
    crown = (c.x, y1 + 2.2, c.y)
    for i in range(segs):
        j = (i + 1) % segs
        m.tri(hi[i], hi[j], crown, HALL_ROOF, out=(0, 1, 0))
    drum = Polygon([(p[0], p[2]) for p in hi])
    cols = [(poly, pod_top), (drum.intersection(poly.buffer(2.0)).buffer(0), y1 + 1.0)]
    return m, cols, y1 + 2.2


# --------------------------------------------------------------------------------------------- mausoleum

def mausoleum(poly, T, facing=(1.0, 0.0)):
    """Granite temple fitted to the footprint's rotated rectangle; the portico end is the short end
    whose outward normal is nearest `facing` (zone xz)."""
    mrr = Polygon(poly.exterior).minimum_rotated_rectangle
    cc = list(mrr.exterior.coords)[:4]
    e1 = (cc[1][0] - cc[0][0], cc[1][1] - cc[0][1])
    e2 = (cc[2][0] - cc[1][0], cc[2][1] - cc[1][1])
    l1, l2 = math.hypot(*e1), math.hypot(*e2)
    L, W = max(l1, l2), min(l1, l2)
    ax = e1 if l1 >= l2 else e2
    ux, uz = ax[0] / L, ax[1] / L
    if ux * facing[0] + uz * facing[1] > 0:                 # local -z (the front) is along -u
        ux, uz = -ux, -uz
    # local frame: front faces local -z; local +z runs along (ux, uz)
    c = mrr.centroid
    gy = T.min_under(mrr) - 0.2
    m = Mesh()
    hz, hx = L / 2, W / 2
    for k, (dx, h) in enumerate(((0.8, 0.3), (0.4, 0.6), (0.0, 0.9))):
        box(m, 0, 0, W + 2 * dx, L + 2 * dx, 0.0, h + 0.2, GRANITE_DARK if k == 0 else GRANITE)
    s0 = 1.1
    por = min(2.8, L * 0.25)
    box(m, 0, por / 2, W - 1.0, L - por, s0, 6.0, GRANITE)
    m.quad((-0.8, s0, -hz + por - 0.06), (0.8, s0, -hz + por - 0.06), (0.8, s0 + 3.2, -hz + por - 0.06),
           (-0.8, s0 + 3.2, -hz + por - 0.06), BRONZE, out=(0, 0, -1))
    for i in range(4):
        x = -hx + 0.75 + i * (W - 1.5) / 3
        frustum(m, x, -hz + 0.7, 0.36, 0.30, s0, 5.9, 6, GRANITE * 1.04, cap=False)
    box(m, 0, 0, W, L, 5.9, 6.8, GRANITE * 1.03)                                       # entablature
    peak = 6.8 + W * 0.22
    m.quad((-hx - 0.2, 6.8, -hz - 0.2), (-hx - 0.2, 6.8, hz + 0.2), (0, peak, hz + 0.2), (0, peak, -hz - 0.2),
           GRANITE_DARK, out=(-1, 1, 0))
    m.quad((hx + 0.2, 6.8, -hz - 0.2), (hx + 0.2, 6.8, hz + 0.2), (0, peak, hz + 0.2), (0, peak, -hz - 0.2),
           GRANITE_DARK, out=(1, 1, 0))
    m.tri((-hx, 6.8, -hz), (hx, 6.8, -hz), (0, peak - 0.15, -hz), GRANITE, out=(0, 0, -1))
    m.tri((-hx, 6.8, hz), (hx, 6.8, hz), (0, peak - 0.15, hz), GRANITE, out=(0, 0, 1))
    for sx in (-1, 1):                                                                   # sphinxes
        x, z = sx * (hx + 1.6), -hz - 1.4
        box(m, x, z, 0.9, 2.4, 0.0, 0.9, GRANITE_DARK)
        box(m, x, z - 0.8, 0.8, 0.8, 0.9, 1.7, GRANITE_DARK)
    yaw = math.degrees(math.atan2(-ux, uz))
    mesh = m.transformed(yaw_deg=yaw, tx=c.x, ty=gy, tz=c.y)
    return mesh, [(mrr.buffer(0.4), gy + 6.8)], gy + peak


def check_frame(mesh, poly):
    """Test helper: fraction of a model's vertices that land within 6 m of its footprint."""
    P, _, _ = mesh.arrays()
    V = P.reshape(-1, 3)
    near = shapely.contains_xy(poly.buffer(6.0), V[:, 0], V[:, 2])
    return float(near.mean()) if len(V) else 0.0
