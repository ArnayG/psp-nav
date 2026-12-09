"""Campus detail for 3D zones: colour noise, 'where people walk' density, ground decals (curbs,
road centre lines, crosswalks, parking stall lines), facade styles, street furniture, bikes,
hedges, bushes and oak savanna placement. Everything is procedural or comes from OSM tags."""
import math
import re

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.affinity import rotate
from shapely.ops import unary_union

from zone_common import hexrgb, stable_rand
from zone_buildings import FacadeStyle

# ------------------------------------------------------------------ noise
def _hash2(ix, iz, seed):
    h = (ix.astype(np.int64) * 374761393 + iz.astype(np.int64) * 668265263 + seed * 2246822519) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.0


def vnoise(x, z, scale, seed=0):
    """Smooth value noise in [-1, 1] with feature size ~scale metres."""
    x = np.asarray(x, float) / scale
    z = np.asarray(z, float) / scale
    ix, iz = np.floor(x).astype(np.int64), np.floor(z).astype(np.int64)
    fx, fz = x - ix, z - iz
    ux, uz = fx * fx * (3 - 2 * fx), fz * fz * (3 - 2 * fz)
    a, b = _hash2(ix, iz, seed), _hash2(ix + 1, iz, seed)
    c, d = _hash2(ix, iz + 1, seed), _hash2(ix + 1, iz + 1, seed)
    return ((a * (1 - ux) + b * ux) * (1 - uz) + (c * (1 - ux) + d * ux) * uz) * 2.0 - 1.0


def tint(x, z, amp, seed=0):
    """Multiplicative colour tint 1 +- amp from two octaves of noise (mottled lawns, worn asphalt)."""
    return 1.0 + amp * (0.65 * vnoise(x, z, 23.0, seed) + 0.35 * vnoise(x, z, 7.0, seed + 17))


# ------------------------------------------------------------------ where people walk
# (name, x, z, radius) in zone metres, from the OSM features they are named after
HOTSPOTS = [
    ("Main Quad", 0, -10, 230), ("Memorial Court / Quad front", 10, -190, 110),
    ("White Plaza", 55, 285, 130), ("The Oval", 69, -294, 160), ("Palm Drive", 150, -600, 140),
    ("Engineering Quad", -350, -130, 170), ("Meyer / Green Library", 245, 120, 140),
    ("Tresidder", -66, 355, 110), ("Stanford Stadium", 805, -787, 220), ("Cantor / Rodin", -65, -580, 120),
    ("Hoover Tower", 300, -60, 110),
]


STANFORD_HOTSPOTS = list(HOTSPOTS)


def set_hotspots(spots):
    """Per-zone walk hotspots (Stanford's list for the campus style, none elsewhere)."""
    HOTSPOTS[:] = list(spots)


def walk_density(x, z, campus_mask=None):
    """0..1 detail density: 1 at the hotspots, ~0.45 elsewhere on campus, 0.12 off campus."""
    x = np.asarray(x, float)
    z = np.asarray(z, float)
    d = np.zeros_like(x)
    for _, hx, hz, r in HOTSPOTS:
        t = 1.0 - np.clip((np.hypot(x - hx, z - hz) - r * 0.6) / (r * 0.6), 0, 1)
        d = np.maximum(d, t)
    base = 0.12 if campus_mask is None else np.where(campus_mask, 0.45, 0.12)
    return np.maximum(d, base)


# ------------------------------------------------------------------ ground decals
MAJOR_ROADS = re.compile(r"^(Campus Drive( East| West)?|Palm Drive|Serra (Street|Mall)|Galvez Street|"
                         r"Junipero Serra Boulevard|Arboretum Road|Escondido Road|Lasuen Street|Via Ortega|"
                         r"Nelson Road|Panama Street|Santa Teresa Street|Mayfield Avenue|Stock Farm Road|"
                         r"Welch Road|Quarry Road|Bowdoin Street|Lomita Drive|Vidalakis Drive)$")


def centre_lines(ways, proj, classes=None):
    """Double-yellow centre lines on two-way major roads, white lane dashes on one-way multi-lane
    carriageways. classes=None: Stanford's named campus roads (MAJOR_ROADS); else every way whose
    highway class is in `classes` (suburb collectors). -> (yellow geoms, white geoms) in xz."""
    yellow, white = [], []
    for wy in ways:
        t = wy["tags"]
        if t.get("tunnel"):
            continue
        if classes is None:
            if t.get("highway") not in ("primary", "secondary", "tertiary", "unclassified", "residential") \
                    or not MAJOR_ROADS.match(t.get("name", "")):
                continue
        elif t.get("highway") not in classes or t.get("junction") == "roundabout":
            continue
        x, z = proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
        if len(x) < 2:
            continue
        ln = LineString(np.column_stack([x, z]))
        if t.get("oneway") in ("yes", "1", "true"):
            lanes = int(re.sub(r"\D", "", t.get("lanes", "1")) or 1)
            if lanes >= 2:
                L = ln.length
                for s in np.arange(2.0, L - 3.0, 9.0):           # 3 m dash, 6 m gap
                    seg = shapely.ops.substring(ln, s, min(L, s + 3.0))
                    white.append(seg.buffer(0.09, cap_style="flat"))
        else:
            yellow.append(ln.buffer(0.26, cap_style="flat").difference(ln.buffer(0.07, cap_style="flat")))
    return yellow, white


def cycle_dashes(ways, proj, dash=1.5, gap=6.0, min_len=25.0, core_r=800.0):
    """White dashed centre line on bike paths (highway=cycleway) within core_r of the zone origin (the
    core campus; the asphalt colour alone marks them farther out, which keeps the pak in budget)."""
    out = []
    for wy in ways:
        t = wy["tags"]
        if t.get("highway") != "cycleway" or t.get("tunnel") or t.get("area") == "yes" or len(wy["coords"]) < 2:
            continue
        x, z = proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
        ln = LineString(np.column_stack([x, z]))
        L = ln.length
        if L < min_len or ln.distance(shapely.Point(0, 0)) > core_r:
            continue
        for s in np.arange(1.0, L - dash, dash + gap):
            out.append(shapely.ops.substring(ln, s, s + dash).buffer(0.07, cap_style="flat"))
    return out


def crosswalks(ways, nodes, proj, road_u):
    """Zebra stripes on marked crossings (footway=crossing ways), clipped to the road surface."""
    out = []
    for wy in ways:
        t = wy["tags"]
        if t.get("footway") != "crossing" and t.get("cycleway") != "crossing":
            continue
        if t.get("crossing") in ("unmarked", "no") or t.get("crossing:markings") == "no":
            continue
        x, z = proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
        if len(x) < 2:
            continue
        ln = LineString(np.column_stack([x, z]))
        L = ln.length
        if L < 2 or L > 40:
            continue
        for s in np.arange(0.3, L, 1.0):
            p = ln.interpolate(s)
            q = ln.interpolate(min(L, s + 0.5))
            dx, dz = q.x - p.x, q.y - p.y
            n = math.hypot(dx, dz)
            if n < 1e-3:
                continue
            ux, uz = dx / n, dz / n
            vx, vz = -uz * 1.5, ux * 1.5                          # 3 m wide stripes
            out.append(Polygon([(p.x + vx, p.y + vz), (q.x + vx, q.y + vz), (q.x - vx, q.y - vz), (p.x - vx, p.y - vz)]))
    if not out or road_u is None:
        return []
    return [unary_union(out).intersection(road_u)]


def curbs(road_u, area):
    """Light concrete curb strip just outside the road edge, inside `area` (the campus)."""
    if road_u is None or area is None:
        return []
    r = road_u.intersection(area)
    return [r.buffer(0.32, join_style="mitre").difference(road_u).intersection(area)]


def stall_lines(parking_polys, road_u):
    """Parking stall lines: rows of 0.14 m lines every 2.7 m, 5 m deep, in 17 m modules
    (stall + aisle + stall) along each lot's long axis, clipped to the lot shrunk by 0.8 m."""
    out = []
    for g in parking_polys:
        if g.area < 250 or g.area > 60000:
            continue
        mrr = g.minimum_rotated_rectangle
        c = list(mrr.exterior.coords)[:4]
        e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1])
        e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
        long_, short = (e1, e2) if math.hypot(*e1) >= math.hypot(*e2) else (e2, e1)
        ang = math.degrees(math.atan2(long_[1], long_[0]))
        cen = g.centroid
        # build in the lot frame (x along the long axis) then rotate back
        gl = rotate(g, -ang, origin=cen)
        minx, minz, maxx, maxz = gl.bounds
        lines = []
        z = minz + 1.0
        while z + 5.0 < maxz:
            for row in (0, 1):
                z0 = z + row * 12.0
                if z0 + 5.0 > maxz:
                    break
                for xx in np.arange(minx + 1.0, maxx - 1.0, 2.7):
                    lines.append(box(xx - 0.07, z0, xx + 0.07, z0 + 5.0))
            z += 17.0
        if not lines:
            continue
        u = rotate(unary_union(lines), ang, origin=cen)
        inner = g.buffer(-0.8)
        if inner.is_empty:
            continue
        u = u.intersection(inner)
        if road_u is not None:
            u = u.difference(road_u.buffer(0.4))
        if not u.is_empty:
            out.append(u)
    return out


# ------------------------------------------------------------------ facade styles
WINDOW = hexrgb("#434A53")
WINDOW_WARM = hexrgb("#4A4440")
TRIM_SANDSTONE = hexrgb("#ECE0C6")
TRIM_WHITE = hexrgb("#EEEAE2")
TILE_ROOFS = [hexrgb(h) for h in ("#B4684F", "#A85E48", "#BB7055", "#A05A45", "#B06650")]   # weathered terracotta (S1 refs, 2026-12-08)
FLAT_ROOFS = [hexrgb(h) for h in ("#9C9890", "#8E8B85", "#A7A39A", "#959388")]
COPPER = hexrgb("#5E9A84")
HOUSE_TILE = [hexrgb(h) for h in ("#A65A40", "#9A5440", "#B0654A")]


def jitter(col, key, amt=0.05):
    r = stable_rand(key, 4)
    k = 1.0 + (r[0] - 0.5) * 2 * amt
    return np.clip(np.asarray(col) * k * (1.0 + (r[1:4] - 0.5) * amt * 0.6), 0, 1)


def facade_style(kind, wall, key, levels=None):
    """kind: 'campus' | 'house' | 'other'."""
    r = stable_rand(key + 99, 3)
    wall = jitter(wall, key)
    if kind == "campus":
        return FacadeStyle(wall, WINDOW_WARM if r[0] < 0.4 else WINDOW, TRIM_SANDSTONE * (0.96 + 0.04 * r[1]),
                           floor_h=3.8, win_w=1.3, spacing=3.2 + 0.6 * r[2], win_h=1.7, levels=levels)
    if kind == "house":
        return FacadeStyle(wall, WINDOW, TRIM_WHITE, floor_h=3.0, win_w=1.2, spacing=3.6 + 1.2 * r[2],
                           win_h=1.3, first_sill=0.95, cornice=0.3, levels=levels, ribbon_rows=1, ribbon_min=4.0)
    return FacadeStyle(wall, WINDOW, TRIM_WHITE * 0.95, floor_h=3.6, win_w=1.6, spacing=3.0, win_h=1.6,
                       levels=levels)
