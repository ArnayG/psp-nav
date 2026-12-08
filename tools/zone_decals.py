"""Ground decals for 3D zones (docs/ART.md section 7): oil stains in parking lots and on driveways,
chalk on Stanford's busiest walks, crosswalk wear and leaf litter under broadleaf trees.

The renderer has no alpha in chunk meshes (vertex colour is 5650 on the PSP path), so decals are opaque,
vertex-coloured ground polygons draped a few centimetres over the paint, near LOD only, in the same
SUB_GROUND submesh as the other line decals: no extra draw calls and no texture memory. They are part
of the droppable decal tier (zone_style.DECAL_KEYS), so enforce_budget() sheds them first. Each kind is
capped per chunk so a chunk never gets more than MAX_PER_CHUNK decal patches (art bible: 40); cap_by_chunk
charges every clipped piece to the chunk that renders it.
Suburban zones (thousands of driveways and street trees, close to their pak limit) get a much sparser
set (SUBURB_CAP: oil on a few driveways, no leaf litter). Patches are small 5-6-gons so a
draped patch stays a handful of triangles. Everything is seeded from positions, so builds are reproducible."""
import collections
import math

import numpy as np
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from zone_detail import vnoise

MAX_PER_CHUNK = 40
CAP = {"oil_stain": 5, "chalk": 12, "leaf_litter": 6}           # per chunk (<= MAX_PER_CHUNK)
SUBURB_CAP = {"oil_stain": 2, "chalk": 0, "leaf_litter": 0}     # suburbs: pak budget (homes <= 160 MB)
LIFT = {"oil_stain": 0.03, "chalk_pink": 0.04, "chalk_blue": 0.04, "chalk_yellow": 0.04,
        "leaf_litter": 0.03}                                     # above PAINT_LIFT; line decals sit at 0.06
CHALK_KEYS = ("chalk_pink", "chalk_blue", "chalk_yellow")
LITTER_KINDS = {"broadleaf", "oak", "sycamore", "maple", "elm", "live_oak", "valley_oak", "plane", "ash",
                "liquidambar", "magnolia"}


def _rng(x, z, seed):
    return np.random.default_rng((int(round(x * 10)) * 73856093 ^ int(round(z * 10)) * 19349663 ^ seed) & 0xFFFFFFFF)


def _blob(x, z, rx, rz, ang, rng, n=8, rough=0.18):
    """Irregular n-gon ellipse around (x, z)."""
    a = np.linspace(0, 2 * math.pi, n, endpoint=False) + rng.uniform(0, 0.4)
    r = 1.0 + rng.uniform(-rough, rough, n)
    px, pz = np.cos(a) * rx * r, np.sin(a) * rz * r
    c, s = math.cos(ang), math.sin(ang)
    return Polygon(np.column_stack([x + px * c - pz * s, z + px * s + pz * c]))


def oil_stains(parking, driveways, per_m2=1 / 110.0, seed=11, suburb=False):
    """Dark drip stains: scattered over parking lots (~1 per 110 m2), one near the middle of some
    driveways (40%; suburbs 6%). -> [Polygon]."""
    p_drive = 0.06 if suburb else 0.40
    out = []
    for poly in parking:
        if poly.is_empty or not poly.is_valid:
            continue
        n = min(4 if suburb else 12, int(poly.area * per_m2))
        if n <= 0:
            continue
        c = poly.centroid
        rng = _rng(c.x, c.y, seed)
        minx, minz, maxx, maxz = poly.bounds
        tries = 0
        while n > 0 and tries < n * 6 + 10:
            tries += 1
            x, z = rng.uniform(minx, maxx), rng.uniform(minz, maxz)
            if not poly.contains(Point(x, z).buffer(0.9)):
                continue
            out.append(_blob(x, z, rng.uniform(0.45, 0.75), rng.uniform(0.3, 0.5), rng.uniform(0, math.pi), rng, n=6))
            n -= 1
    for poly in driveways:
        if poly.is_empty or not poly.is_valid or poly.area < 12:
            continue
        c = poly.representative_point()
        rng = _rng(c.x, c.y, seed + 1)
        if rng.random() >= p_drive:
            continue
        x, z = c.x + rng.uniform(-0.8, 0.8), c.y + rng.uniform(-0.8, 0.8)
        if poly.contains(Point(x, z).buffer(0.6)):
            out.append(_blob(x, z, rng.uniform(0.3, 0.5), rng.uniform(0.2, 0.35), rng.uniform(0, math.pi), rng, n=5))
    return out


def chalk(walk_u, hotspots, seed=23):
    """Sidewalk-chalk notices on the busiest plazas and walks (White Plaza, Main Quad...): each one a
    short row of 'letter' blocks (0.45 x 0.6 m) in one pastel colour, sometimes underlined.
    walk_u: union of the walkable paint (plaza, footway). -> {chalk key: [MultiPolygon row]}."""
    out = {k: [] for k in CHALK_KEYS}
    if walk_u is None or walk_u.is_empty:
        return out
    for name, hx, hz, r in hotspots:
        rng = _rng(hx, hz, seed)
        want = 8 if "Plaza" in name or "Quad" in name else 2
        tries = 0
        while want > 0 and tries < 60:
            tries += 1
            a, d = rng.uniform(0, 2 * math.pi), r * 0.5 * math.sqrt(rng.random())
            x, z = hx + d * math.cos(a), hz + d * math.sin(a)
            n = int(rng.integers(3, 7))
            ang = rng.uniform(0, math.pi)
            ux, uz = math.cos(ang), math.sin(ang)
            span = n * 0.62 + 0.6
            if not walk_u.contains(Point(x, z).buffer(span / 2 + 0.3)):
                continue
            underline = rng.random() < 0.5
            key = CHALK_KEYS[int(rng.integers(len(CHALK_KEYS)))]
            row = []
            for i in range(n):
                t = (i - (n - 1) / 2) * 0.62
                cx, cz = x + ux * t, z + uz * t
                w, h = 0.22 * rng.uniform(0.8, 1.1), 0.30 * rng.uniform(0.8, 1.15)
                pts = [(-w, -h), (w, -h), (w, h), (-w, h)]
                row.append(Polygon([(cx + px * ux - pz * uz, cz + px * uz + pz * ux) for px, pz in pts]))
            if underline:
                L, cz0 = span / 2 - 0.2, 0.48
                pts = [(-L, cz0), (L, cz0), (L, cz0 + 0.1), (-L, cz0 + 0.1)]
                row.append(Polygon([(x + px * ux - pz * uz, z + px * uz + pz * ux) for px, pz in pts]))
            out[key].append(MultiPolygon(row))
            want -= 1
    return out


def leaf_litter(trees, keep_out=None, seed=31, suburb=False):
    """2-3 (suburbs 1-2) small, ragged patches of dry leaves under the crown of some broadleaf trees,
    clipped off roads and buildings. trees: [(kind, x, z, height)]. -> [Polygon]."""
    if suburb and not SUBURB_CAP["leaf_litter"]:
        return []
    out = []
    for kind, x, z, h in trees:
        if kind not in LITTER_KINDS:
            continue
        rng = _rng(x, z, seed)
        if rng.random() < (0.75 if suburb else 0.6):   # not every tree: some lawns are raked
            continue
        n = int(rng.integers(1, 3) if suburb else rng.integers(2, 4))
        R = min(4.0, 0.9 + 0.18 * h)
        for _ in range(n):
            a, d = rng.uniform(0, 2 * math.pi), R * rng.uniform(0.2, 0.95)
            out.append(_blob(x + d * math.cos(a), z + d * math.sin(a), R * rng.uniform(0.16, 0.3),
                             R * rng.uniform(0.1, 0.2), rng.uniform(0, math.pi), rng, n=5, rough=0.35))
    if keep_out is not None and out:
        u = unary_union(out).difference(keep_out)
        return [g for g in getattr(u, "geoms", [u]) if g.geom_type == "Polygon" and g.area > 0.15]
    return out


def split_by_chunk(g, cs):
    """Pieces of polygon g clipped to each chunk square it overlaps: [((cx, cz), Polygon)]."""
    minx, minz, maxx, maxz = g.bounds
    out = []
    for cx in range(math.floor(minx / cs), math.floor(maxx / cs) + 1):
        for cz in range(math.floor(minz / cs), math.floor(maxz / cs) + 1):
            part = g.intersection(box(cx * cs, cz * cs, (cx + 1) * cs, (cz + 1) * cs))
            for q in getattr(part, "geoms", [part]):
                if q.geom_type == "Polygon" and q.area > 0.05:
                    out.append(((cx, cz), q))
    return out


def cap_by_chunk(decals, cs, chunks=None, *, suburb=False):
    """Enforce the per-chunk caps on the chunks that will render the pieces, not on source positions.
    decals: {key: [Polygon | MultiPolygon]}, one entry per patch (a chalk row is one MultiPolygon).
    Each patch is charged, in every chunk it overlaps (only `chunks`, when given), the polygon pieces
    split_by_chunk would cut there. A patch that would overflow any of its chunks is dropped whole, so
    pieces never go missing at a seam. Patches are visited in a stable geometric order (bounds, key, WKB),
    so the result does not depend on input order. -> {key: [patch]} (same keys)."""
    limits = SUBURB_CAP if suburb else CAP
    used = collections.Counter()
    out = {key: [] for key in decals}
    patches = sorted(((key, g) for key, geoms in decals.items() for g in geoms),
                     key=lambda pair: (pair[1].bounds, pair[0], pair[1].wkb))
    for key, patch in patches:
        kind = "chalk" if key in CHALK_KEYS else key
        limit = limits[kind]
        if not limit:
            continue
        charge = collections.Counter(ck for ck, _ in split_by_chunk(patch, cs) if chunks is None or ck in chunks)
        if any(used[kind, ck] + n > limit for ck, n in charge.items()):
            continue
        for ck, n in charge.items():
            used[kind, ck] += n
        out[key].append(patch)
    return out


def polygons(geoms):
    """Flatten capped patches (chalk rows are MultiPolygons) into plain polygons."""
    return [q for g in geoms for q in getattr(g, "geoms", [g])]


def crosswalk_wear(P, base, road_rgb, seed=41):
    """Worn zebra stripes: per-vertex mix toward the road colour (up to 50%) in tyre-track patches.
    P (n,3,3) draped triangles, base (n,3,3) colours -> new colours."""
    x, z = P[..., 0], P[..., 2]
    w = np.clip(0.2 + 0.6 * vnoise(x, z, 2.5, seed) + 0.4 * vnoise(x, z, 0.8, seed + 3), 0.0, 1.0) * 0.5
    return base * (1.0 - w[..., None]) + np.asarray(road_rgb)[None, None, :] * w[..., None]
