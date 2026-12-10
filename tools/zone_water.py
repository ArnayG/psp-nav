#!/usr/bin/env python3
"""Swimmable water for a 3D zone: data/zones/<id>/water.bin (docs/FORMATS.md 'water.bin').

Every pool, pond, lake, river and fountain basin of the zone becomes a water body with a surface height and
a depth profile, indexed by chunk for the runtime (src/world3d/water.c): the player swims where the water
is 1.1 m deep or more and wades in 0.3-1.1 m; the bike stops at deep water and a car stops at its edge.

Sources (the cached OSM extract the zone was built from, its `.osm-source` record; nothing is fetched):
  leisure=swimming_pool (outdoor), amenity=fountain areas, natural=water / water=* / waterway=riverbank /
  landuse=reservoir, and waterway=river/stream/canal lines buffered by their width tag (or 12 / 3 / 8 m)
  where no area already covers them. Fountain nodes (ambient.json kind 0, the zone_props basin) become small
  basins the prop already draws. Home zones also read private pools (see PRIVATE POOLS below) and write
  their water.bin to data/private/zones/<id>/.

Surface: the 5th percentile of the drawn terrain (+ paint lift) sampled every 2 m along the real shoreline
(not along cuts made by the zone frame). A river whose shoreline spans more than 1.5 m is split into
strips across its flow of at most 160 m (down to 20 m) with their own surface, so gorges step down. Pools sit 0.15 m below
the deck (ground + paint lift + deck_y).

PRIVATE POOLS (`pools:` lists; never committed):
  - private/hero/<zone>.yaml (the zone's `hero_house` spec): `yard.pool [x0, x1, z0, z1]` (enclosure
    `yard.lanai`) and a top-level `pools:` list, both in the hero-house local frame;
  - the zone's `neighbourhood:` yaml (default private/neighbourhood/<zone_id>.yaml) `pools:` and the zone's private/regions.yaml entry `pools:`, in zone
    metres (or `latlon:`).
  Entry: polygon [[x, z], ...] | rect [x0, x1, z0, z1] | latlon [[lat, lon], ...]; deck_y (m, default 0);
  depth (1.6); shallow (depth at the walls, default = depth; ramps to `depth` over 40 % of the short side); kind pool|spa|fountain; enclosure [[x, z], ...] |
  enclosure_rect [x0, x1, z0, z1] (checked: the pool must lie inside); ladder [x, z]; lit (hero default
  true, neighbours false).

  tools/.venv/bin/python tools/zone_water.py stanford [u_mit ...] [--all] [--out FILE] [--preview PNG] [--osm EXTRACT]

Builder hook (one call, after the pack and height.bin are written): zone_water.build(zone_id, zone_dir).
Data (c) OpenStreetMap contributors, ODbL."""
import argparse
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np
import shapely
import shapely.prepared
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import linemerge, polygonize, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from zone_common import Proj  # noqa: E402

# ---------------------------------------------------------------- format (keep in sync with water.c)
MAGIC = b"PNWT"
VERSION = 1
HDR = struct.Struct("<4sHHfIIIII")        # magic, version, flags, chunk_size, bodies, chunks, 0, 0, 0  (32 B)
BODY = struct.Struct("<hBBBBBBbbhhH")     # surface_cm, kind, flags, depth_dm, edge_dm, shelf_dm, draw_cm,
                                          # flow_x, flow_z, ladder_x_q8, ladder_z_q8, 0               (16 B)
CDIR = struct.Struct("<hhII")             # cx, cz, offset, size                                       (12 B)
PIECE = struct.Struct("<HHHHHH")          # body, pflags, ring_count, ring_verts, verts, tris          (12 B)
Q = 8.0                                   # x/z quantum: 1/8 m (i16 covers +-4096 m)
GRID = 16                                 # full-cell mask: 16 x 16 cells per chunk
SHORE_MARGIN = 8.0                        # rings are clipped to the chunk grown by this (m)
NO_LADDER = -32768
PF_MASK = 1

POOL, POND, LAKE, RIVER, STREAM, CANAL, FOUNTAIN, RESERVOIR, SPA = range(9)
KIND_NAMES = ["pool", "pond", "lake", "river", "stream", "canal", "fountain", "reservoir", "spa"]
F_LIT, F_NODRAW, F_HARD, F_FLOW, F_SEASONAL, F_PRIVATE = 1, 2, 4, 8, 16, 32
# Lake Lagunita has been a dry grass-and-dirt basin nearly every year since Stanford stopped filling it (2001): only
# the rare very wet winter floods it, so it carries no water body (walk-QA 2026-12-09: a December swim lake read wrong)
DRY_BASINS = {"Lake Lagunita"}
# fountains whose zone_landmarks model draws its own basin and water (the OSM ring would draw a flat patch beside it)
MODELLED_FOUNTAINS = {"Shumway Fountain"}
# kind -> (depth m, edge m, shelf m, flags)
PARAMS = {
    POOL: (1.6, 1.6, 0.0, F_HARD), SPA: (0.9, 0.9, 0.0, F_HARD), FOUNTAIN: (0.4, 0.4, 0.0, F_HARD),
    POND: (2.0, 0.0, 4.0, 0), LAKE: (3.0, 0.0, 8.0, 0), RESERVOIR: (3.0, 0.0, 8.0, 0),
    RIVER: (3.0, 0.0, 6.0, 0), CANAL: (2.5, 1.0, 2.0, 0), STREAM: (0.7, 0.0, 1.5, 0),
}
LINE_KIND = {"river": RIVER, "stream": STREAM, "canal": CANAL}
LINE_W = {"river": 12.0, "stream": 3.0, "canal": 8.0}     # default full widths (m)
FLOWING = (RIVER, STREAM, CANAL)
SHORE_STEP = 2.0              # shoreline sample spacing (m)
SURFACE_PCT = 5               # surface = this percentile of the shoreline terrain
SPLIT_RANGE = 1.5             # split a river whose shoreline spans more than this (m)
SPLIT_TILE, SPLIT_MIN = 160.0, 20.0
POOL_SUB = 2.0                # pools/fountains are triangulated on this sub-grid (m) ...
POOL_CELLS = 48               # ... coarsened (4 m, 8 m) so a big pool keeps to about this many grid cells (PSP budget)
SIMPLIFY = 0.6                # natural shorelines (m)
DRAW_SIMPLIFY = 1.2           # ... and their drawn surface (the chunk's water paint lies under it)
MIN_AREA = 1.0                # slivers below this are dropped (m^2)
LAKE_AREA = 30000.0           # an untyped natural=water this large is a lake
COPING = 0.15                 # pool water sits this far below the deck
POOL_DRAW_CM = 18             # drawn pool water: deck paint level + 3 cm
HERO_DRAW_CM = 23             # ... above the hero pool's emissive night overlay (+0.06)
DRAW_MIN_CM, DRAW_MAX_CM = 3, 10   # the runtime also lifts the surface over terrain poking above it
FOUNTAIN_R, FOUNTAIN_RIM = 2.2, 0.3   # zone_props basin(2.2): inner radius = r - rim width
FOUNTAIN_WATER = 0.20         # its water surface above the terrain (base -0.05, water at rim_h - 0.25)


def num(v, default=None):
    try:
        return float(str(v).split(";")[0].replace("m", "").strip())
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- classification (unit-tested)
def area_kind(t, area=0.0):
    """Water kind of an OSM area, or None. `area` (m^2) decides lake vs pond for an untyped natural=water."""
    if t.get("leisure") == "swimming_pool":
        if t.get("indoor") == "yes" or t.get("covered") == "yes" or t.get("location") in ("indoor", "underground", "roof"):
            return None
        if t.get("swimming_pool") in ("hot_tub", "spa", "whirlpool") or t.get("leisure") == "spa":
            return SPA
        return POOL
    if t.get("amenity") == "fountain":
        return FOUNTAIN
    if t.get("covered") == "yes" or t.get("tunnel") not in (None, "no") or t.get("building"):
        return None
    w = t.get("water")
    if not (t.get("natural") == "water" or t.get("waterway") == "riverbank" or w or t.get("landuse") == "reservoir"):
        return None
    if w in ("wastewater", "fish_pass", "lock", "dock") or t.get("natural") == "wetland":
        return None
    if t.get("waterway") == "riverbank" or w in ("river", "oxbow", "rapids", "riverbank"):
        return RIVER
    if w == "canal":
        return CANAL
    if w in ("stream", "ditch", "drain"):
        return STREAM
    if w in ("lake", "lagoon"):
        return LAKE
    if w == "reservoir" or t.get("landuse") == "reservoir":
        return RESERVOIR
    if w in ("pond", "basin", "moat", "reflecting_pool"):
        return POND
    return LAKE if area >= LAKE_AREA else POND


def line_kind(t):
    ww = t.get("waterway")
    if ww not in LINE_KIND or t.get("tunnel") not in (None, "no") or t.get("covered") == "yes" \
            or t.get("location") == "underground":
        return None
    return LINE_KIND[ww]


def line_width(t):
    w = num(t.get("width"))
    if w is None or not 0.5 <= w <= 300:
        w = LINE_W[t["waterway"]]
    return w


def line_polygon(ln, t):
    """A waterway line as water: buffered by half its width (flat ends, so pieces butt cleanly)."""
    return ln.buffer(line_width(t) / 2.0, cap_style="flat", join_style="round", quad_segs=4)


# ---------------------------------------------------------------- OSM input
def _json_relation(el):
    outer, inner = [], []
    for m in el.get("members") or []:
        g = m.get("geometry")
        if m.get("type") != "way" or not g:
            continue
        pts = [(p["lon"], p["lat"]) for p in g if p]
        if len(pts) >= 2:
            (inner if m.get("role") == "inner" else outer).append(LineString(pts))
    if not outer:
        return None
    po = unary_union(list(polygonize(linemerge(outer))))
    if po.is_empty:
        return None
    if inner:
        pi = unary_union(list(polygonize(linemerge(inner))))
        po = po.difference(pi)
    return po.buffer(0)


def campus_edits(zone_id):
    """A campus zone's `osm_edits` (tools/campuses/<id>.yaml), so water sees the same corrected OSM as the zone
    (e.g. a stream the yaml marks as a culvert) -> list or None."""
    if not str(zone_id).startswith("u_"):
        return None
    path = Path(__file__).resolve().parent / "campuses" / f"{str(zone_id)[2:]}.yaml"
    if not path.is_file():
        return None
    import yaml
    return (yaml.safe_load(path.read_text()) or {}).get("osm_edits") or None


def read_osm(src, bbox=None, edits=None, origin=None):
    """-> areas [(tags, lon/lat geom)], lines [(tags, lon/lat LineString)], nodes [(tags, lon, lat)],
    bridges [(tags, lon/lat LineString)] (highways on a bridge or above ground). `edits`: campus osm_edits applied
    to an .osm extract first (origin = the zone origin they are measured from)."""
    areas, lines, nodes, bridges = [], [], [], []

    def take_line(t, g):
        if line_kind(t) is not None:
            lines.append((t, g))
        if t.get("highway") and (t.get("bridge") not in (None, "no") or (num(t.get("layer"), 0) or 0) > 0):
            bridges.append((t, g))

    if str(src).endswith(".json"):
        raw = json.load(open(src))["elements"]
        for el in raw:
            t = el.get("tags") or {}
            if not t:
                continue
            if el["type"] == "way" and el.get("geometry"):
                pts = [(p["lon"], p["lat"]) for p in el["geometry"] if p]
                if len(pts) < 2:
                    continue
                if len(pts) >= 4 and pts[0] == pts[-1] and area_kind(t) is not None:
                    areas.append((t, Polygon(pts).buffer(0)))
                take_line(t, LineString(pts))
            elif el["type"] == "relation" and t.get("type") in ("multipolygon", "boundary") and area_kind(t) is not None:
                g = _json_relation(el)
                if g is not None and not g.is_empty:
                    areas.append((t, g))
            elif el["type"] == "node":
                nodes.append((t, el["lon"], el["lat"]))
    else:
        import osm_common
        osm = osm_common.load_osm(src, bbox=tuple(bbox) if bbox else None)
        if edits:
            import campus_osm_edits
            osm = campus_osm_edits.apply(osm, edits, tuple(origin), log=lambda *a: None)
        for f in osm.areas:
            if area_kind(f.tags) is not None:
                areas.append((f.tags, f.geom))
        for f in osm.lines:
            take_line(f.tags, f.geom)
        for f in osm.nodes:
            if f.tags.get("amenity") == "fountain":
                nodes.append((f.tags, f.geom.x, f.geom.y))
    return areas, lines, nodes, bridges


# ---------------------------------------------------------------- geometry helpers
def polys(g):
    """Polygons of any geometry (MultiPolygon, GeometryCollection ...)."""
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if hasattr(g, "geoms"):
        return [p for sub in g.geoms for p in polys(sub)]
    return []


def to_xz(g, proj):
    def f(c):
        x, z = proj.fwd(c[:, 1], c[:, 0])
        return np.column_stack([np.asarray(x, float), np.asarray(z, float)])
    return shapely.transform(g, f)


def sample_line(g, step=SHORE_STEP):
    pts = []
    for ln in getattr(g, "geoms", [g]):
        if ln.is_empty or ln.length <= 0:
            continue
        n = max(1, int(ln.length / step))
        pts += [ln.interpolate(i / n, normalized=True).coords[0] for i in range(n + 1)]
    return pts


def shoreline(geom, frame_edge=None, cuts=None):
    """The real shore of a water polygon: its boundary without the parts lying on the zone frame's edge
    or on cuts (a river split into pieces)."""
    b = geom.boundary
    for g in (frame_edge, cuts):
        if g is not None and not g.is_empty:
            b = b.difference(g)
    return b


def surface_from_shore(shore, hfun, pct=SURFACE_PCT):
    """Low percentile of the terrain along the shore (None if there is no shore)."""
    pts = sample_line(shore)
    if not pts:
        return None
    return float(np.percentile([hfun(x, z) for x, z in pts], pct))


def shore_range(shore, hfun):
    pts = sample_line(shore)
    if len(pts) < 4:
        return 0.0
    h = [hfun(x, z) for x, z in pts]
    return float(np.percentile(h, 90) - np.percentile(h, SURFACE_PCT))


def interior_points(geom, limit=200):
    a = geom.area
    if a <= 0:
        return []
    step = max(2.0, math.sqrt(a / limit))
    x0, z0, x1, z1 = geom.bounds
    xs = np.arange(x0 + step / 2, x1, step)
    zs = np.arange(z0 + step / 2, z1, step)
    if len(xs) and len(zs):
        X, Z = np.meshgrid(xs, zs)
        pts = shapely.points(X.ravel(), Z.ravel())
        ok = shapely.contains(geom, pts)
        out = [(float(p.x), float(p.y)) for p in pts[ok]]
        if out:
            return out
    p = geom.representative_point()
    return [(p.x, p.y)]


def split_tiles(geom, size, origin=(0.0, 0.0)):
    """geom cut by a square grid of `size` -> [(piece, cell box)]."""
    x0, z0, x1, z1 = geom.bounds
    i0, i1 = math.floor((x0 - origin[0]) / size), math.floor((x1 - origin[0]) / size)
    j0, j1 = math.floor((z0 - origin[1]) / size), math.floor((z1 - origin[1]) / size)
    out = []
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            cb = box(origin[0] + i * size, origin[1] + j * size, origin[0] + (i + 1) * size, origin[1] + (j + 1) * size)
            for g in polys(geom.intersection(cb)):
                if g.area >= MIN_AREA:
                    out.append((g, cb))
    return out


# ---------------------------------------------------------------- bodies
class Body:
    __slots__ = ("geom", "kind", "flags", "surface", "depth", "edge", "shelf", "draw_cm", "flow", "ladder", "name")

    def __init__(self, geom, kind, flags=0, surface=0.0, depth=None, edge=None, shelf=None, draw_cm=DRAW_MIN_CM,
                 flow=(0, 0), ladder=None, name=""):
        d, e, s, f = PARAMS[kind]
        self.geom, self.kind, self.flags = geom, kind, flags | f
        self.surface = surface
        self.depth = d if depth is None else depth
        self.edge = e if edge is None else edge
        self.shelf = s if shelf is None else shelf
        self.draw_cm, self.flow, self.ladder, self.name = draw_cm, flow, ladder, name

    def depth_at(self, x, z):
        """Python mirror of the runtime depth profile (tests, preview)."""
        d = min(self.geom.exterior.distance(Point(x, z)) if self.geom.geom_type == "Polygon"
                else self.geom.boundary.distance(Point(x, z)), SHORE_MARGIN)
        if self.shelf <= 0:
            return self.depth
        return self.edge + (self.depth - self.edge) * min(1.0, d / self.shelf)


def natural_draw_cm(geom, surface, hfun_paint):
    """Lift of the drawn surface so it shows above the chunk's water paint (terrain + paint lift)."""
    ys = [hfun_paint(x, z) for x, z in interior_points(geom, 120)]
    need = (float(np.median(ys)) + 0.03 - surface) * 100.0 if ys else 0.0
    return int(round(min(max(need, DRAW_MIN_CM), DRAW_MAX_CM)))


def flow_of(geom, centrelines):
    """Length-weighted direction of the waterway centre lines through geom -> (fx, fz) x 127, or (0, 0)."""
    sx = sz = 0.0
    for ln in centrelines:
        if not ln.intersects(geom):
            continue
        part = ln.intersection(geom.buffer(1.0))
        for seg in getattr(part, "geoms", [part]):
            if seg.geom_type != "LineString":
                continue
            c = np.asarray(seg.coords)
            d = c[1:] - c[:-1]
            sx += float(d[:, 0].sum())
            sz += float(d[:, 1].sum())
    n = math.hypot(sx, sz)
    if n < 1.0:
        return (0, 0)
    return (int(round(sx / n * 127)), int(round(sz / n * 127)))


def split_strips(geom, size, axis):
    """geom cut into strips `size` wide across `axis` (0: cuts at constant x, 1: constant z) -> polygons."""
    lo, hi = (geom.bounds[0], geom.bounds[2]) if axis == 0 else (geom.bounds[1], geom.bounds[3])
    x0, z0, x1, z1 = geom.bounds
    n = max(1, int(math.ceil((hi - lo) / size)))
    step = (hi - lo) / n
    out = []
    for i in range(n):
        a, b = lo + i * step, lo + (i + 1) * step
        cb = box(a, z0 - 1, b, z1 + 1) if axis == 0 else box(x0 - 1, a, x1 + 1, b)
        out += [g for g in polys(geom.intersection(cb)) if g.area >= MIN_AREA]
    return out


def river_bodies(geom, kind, hfun_paint, frame_edge, centrelines, name="", flags=0):
    """A river/stream/canal component -> one body, or pieces with their own surface where it steps down.
    Pieces are strips across the main flow direction (never seams along the river, which would read as
    shore in the middle of the water)."""
    shore = shoreline(geom, frame_edge)
    if shore_range(shore, hfun_paint) <= SPLIT_RANGE:
        parts = [geom]
    else:
        parts, todo = [], [(geom, SPLIT_TILE)]
        while todo:
            g, size = todo.pop()
            fl = flow_of(g, centrelines)
            if fl != (0, 0):
                axis = 0 if abs(fl[0]) >= abs(fl[1]) else 1
            else:
                bx0, bz0, bx1, bz1 = g.bounds
                axis = 0 if bx1 - bx0 >= bz1 - bz0 else 1
            for piece in split_strips(g, size, axis):
                cuts = piece.boundary.difference(geom.boundary.buffer(0.05))
                if size / 2 >= SPLIT_MIN and shore_range(shoreline(piece, frame_edge, cuts), hfun_paint) > SPLIT_RANGE:
                    todo.append((piece, size / 2))
                else:
                    parts.append(piece)
    out = []
    for g in parts:
        for p in polys(g):
            if p.area < MIN_AREA:
                continue
            cuts = p.boundary.difference(geom.boundary.buffer(0.05)) if len(parts) > 1 else None
            s = surface_from_shore(shoreline(p, frame_edge, cuts), hfun_paint)
            if s is None:
                s = min(hfun_paint(x, z) for x, z in interior_points(p, 40))
            fl = flow_of(p, centrelines)
            out.append(Body(p, kind, flags | (F_FLOW if fl != (0, 0) else 0), s,
                            draw_cm=natural_draw_cm(p, s, hfun_paint), flow=fl, name=name))
    return out


def pool_body(geom, ground_mesh, lift, kind=POOL, deck_y=0.0, depth=None, shallow=None, lit=True, ladder=None,
              flags=0, draw_cm=POOL_DRAW_CM, name=""):
    """A pool: water COPING below the deck (terrain at the centroid + paint lift + deck_y), hard edge."""
    c = geom.representative_point()
    surface = ground_mesh(c.x, c.y) + lift + float(deck_y) - COPING
    d = PARAMS[kind][0] if depth is None else float(depth)
    e = min(d, d if shallow is None else float(shallow))
    shelf = 0.0
    if e < d:      # shallow at the walls, deepening toward the middle over 40 % of the short side
        r = geom.minimum_rotated_rectangle
        sides = sorted(Point(a).distance(Point(b)) for a, b in zip(list(r.exterior.coords)[:-1], list(r.exterior.coords)[1:]))
        shelf = min(SHORE_MARGIN, max(0.5, 0.4 * sides[0]))
    return Body(geom, kind, flags | (F_LIT if lit else 0), surface, depth=d, edge=e, shelf=shelf,
                draw_cm=draw_cm, ladder=ladder, name=name)


def inside_enclosure(pool, enclosure, tol=0.05):
    return pool.within(enclosure.buffer(tol, join_style="mitre"))


# ---------------------------------------------------------------- private pools
def _rect(r):
    x0, x1, z0, z1 = (float(v) for v in r)
    return box(min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1))


def _entry_geom(e, to, proj):
    if e.get("polygon"):
        return Polygon([to(float(x), float(z)) for x, z in e["polygon"]]).buffer(0)
    if e.get("rect"):
        x0, x1, z0, z1 = (float(v) for v in e["rect"])
        return Polygon([to(x0, z0), to(x1, z0), to(x1, z1), to(x0, z1)]).buffer(0)
    if e.get("latlon"):
        x, z = proj.fwd([p[0] for p in e["latlon"]], [p[1] for p in e["latlon"]])
        return Polygon(list(zip(np.asarray(x, float), np.asarray(z, float)))).buffer(0)
    return None


def _entry_enclosure(e, to):
    if e.get("enclosure"):
        return Polygon([to(float(x), float(z)) for x, z in e["enclosure"]]).buffer(0)
    if e.get("enclosure_rect"):
        x0, x1, z0, z1 = (float(v) for v in e["enclosure_rect"])
        return Polygon([to(x0, z0), to(x1, z0), to(x1, z1), to(x0, z1)]).buffer(0)
    return None


def pool_entries(entries, to, proj, ground_mesh, lift, lit_default, draw_cm, house=None, log=print, what="pool"):
    """`pools:` entries (see the module doc) -> bodies; checks each against its enclosure."""
    out = []
    for i, e in enumerate(entries or []):
        if not isinstance(e, dict):
            continue
        g = _entry_geom(e, to, proj)
        if g is None or g.is_empty or g.area < MIN_AREA:
            log(f"  water: {what} {i}: no usable outline, skipped")
            continue
        kind = {"pool": POOL, "spa": SPA, "fountain": FOUNTAIN}.get(str(e.get("kind", "pool")), POOL)
        enc = _entry_enclosure(e, to)
        if enc is not None:
            ok = inside_enclosure(g, enc)
            log(f"  water: {what} {i}: {'inside its enclosure (OK)' if ok else 'WARNING: not inside its enclosure'}")
        ladder = None
        if e.get("ladder"):
            ladder = to(float(e["ladder"][0]), float(e["ladder"][1]))
        elif house is not None:
            ladder = default_ladder(g, house)
        out.append(pool_body(g, ground_mesh, lift, kind, e.get("deck_y", 0.0), e.get("depth"), e.get("shallow"),
                             bool(e.get("lit", lit_default)), ladder, F_PRIVATE, draw_cm))
    return out


def default_ladder(pool, house):
    """Middle of the pool edge nearest the house, 0.3 m in from the rim."""
    ring = list(pool.exterior.coords)[:-1]
    best = None
    hc = house.centroid
    for a, b in zip(ring, ring[1:] + ring[:1]):
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        d = math.hypot(m[0] - hc.x, m[1] - hc.y)
        if best is None or d < best[0]:
            best = (d, m)
    m = best[1]
    c = pool.centroid
    dx, dz = c.x - m[0], c.y - m[1]
    n = math.hypot(dx, dz) or 1.0
    return (m[0] + dx / n * 0.3, m[1] + dz / n * 0.3)


def private_pools(zone_id, cfg, proj, ground_mesh, lift, log=print):
    """Pools from the private hero spec, private/neighbourhood/<zone>.yaml and the private regions.yaml entry."""
    import yaml
    bodies = []
    if cfg:
        try:
            import zone_hero
            spec = zone_hero.load_spec(cfg)
        except Exception as ex:
            log(f"  water: hero spec unreadable ({ex})")
            spec = None
        if spec and cfg.get("home"):
            pl = spec.get("place") or {}
            if pl.get("yaw") is None:
                log("  water: hero spec has no place.yaw; its pools are skipped")
            else:
                hx, hz = (float(v) for v in proj.fwd(*cfg["home"]))
                yaw = float(pl["yaw"])
                th = math.radians(yaw)
                c, s = math.cos(th), math.sin(th)
                dx, dz = float(pl.get("dx", 0.0)), float(pl.get("dz", 0.0))
                ox, oz = hx + dx * c - dz * s, hz + dx * s + dz * c
                to = lambda x, z: (ox + x * c - z * s, oz + x * s + z * c)     # zone_hero._xf
                house = None
                try:
                    from models import hero_house as HH
                    fp = HH.build(spec)["footprint"]
                    house = Polygon([to(x, z) for x, z in fp.exterior.coords])
                except Exception as ex:
                    log(f"  water: hero footprint unavailable ({ex}); ladder at the pool's first edge")
                    house = None
                entries = list(spec.get("pools") or [])
                y = spec.get("yard") or {}
                if y.get("pool"):
                    e = {"rect": y["pool"], "lit": True}
                    if isinstance(y.get("lanai"), (list, tuple)):
                        e["enclosure_rect"] = y["lanai"]
                    g = _entry_geom(e, to, proj)
                    dup = any(_entry_geom(o, to, proj) is not None and _entry_geom(o, to, proj).intersection(g).area > 0.5 * g.area
                              for o in entries)
                    if not dup:
                        entries.insert(0, e)
                bodies += pool_entries(entries, to, proj, ground_mesh, lift, True, HERO_DRAW_CM,
                                       house=house if house is not None else None, log=log, what="hero pool")
        if cfg.get("pools"):
            bodies += pool_entries(cfg["pools"], lambda x, z: (x, z), proj, ground_mesh, lift, False, POOL_DRAW_CM,
                                   log=log, what="zone pool")
    ref = (cfg or {}).get("neighbourhood") or f"neighbourhood/{zone_id}.yaml"
    nb = Path(ref) if os.path.isabs(ref) else Path(ROOT, "private", ref)
    if nb.exists():
        doc = yaml.safe_load(open(nb)) or {}
        bodies += pool_entries(doc.get("pools"), lambda x, z: (x, z), proj, ground_mesh, lift, False, POOL_DRAW_CM,
                               log=log, what="neighbourhood pool")
    return bodies


# ---------------------------------------------------------------- assembly
def make_bodies(areas, lines, fountains, frame, hts_mesh, lift, extra_pools=(), log=print):
    """areas: [(tags, xz geom)], lines: [(tags, xz LineString)], fountains: [(x, z, r)] (prop basins),
    hts_mesh(x, z) = drawn terrain. Bodies never overlap: pools > fountains > areas > lines."""
    hp = lambda x, z: hts_mesh(x, z) + lift
    frame_edge = frame.boundary.buffer(1.0) if frame is not None else None
    clip = (lambda g: g.intersection(frame)) if frame is not None else (lambda g: g)
    bodies = []
    taken = []

    def free(g):
        if taken:
            g = g.difference(unary_union(taken))
        return g

    for b in extra_pools:            # private pools first
        g = clip(b.geom)
        for p in polys(g):
            if p.area >= MIN_AREA:
                b2 = Body(p, b.kind, b.flags, b.surface, b.depth, b.edge, b.shelf, b.draw_cm, b.flow, b.ladder, b.name)
                bodies.append(b2)
                taken.append(p)
    for t, g in areas:               # OSM pools and spas
        k = area_kind(t)
        if k not in (POOL, SPA):
            continue
        g0 = clip(g)
        if g0.is_empty:
            continue
        g1 = free(g0)
        if g1.area < 0.7 * g0.area:   # mostly a private pool already: the same pool
            continue
        for p in polys(g1):
            if p.area >= MIN_AREA:
                bodies.append(pool_body(p, hts_mesh, lift, k, lit=t.get("access") != "private" or t.get("lit") == "yes",
                                        name=t.get("name", "")))
                taken.append(p)
    for t, g in areas:               # mapped fountain basins
        if area_kind(t) != FOUNTAIN:
            continue
        for p in polys(free(clip(g))):
            if p.area >= MIN_AREA:
                s = surface_from_shore(shoreline(p, frame_edge), hp)
                own = t.get("name") in MODELLED_FOUNTAINS     # its landmark model draws a round basin and water
                bodies.append(Body(p, FOUNTAIN, F_NODRAW if own else 0,
                                   s if s is not None else hp(*p.representative_point().coords[0]),
                                   draw_cm=0 if own else natural_draw_cm(p, s or 0.0, hp), name=t.get("name", "")))
                taken.append(p)
    for x, z, r in fountains:        # zone_props basins (the prop draws the water)
        p = Point(x, z).buffer(max(0.5, r - FOUNTAIN_RIM), quad_segs=4)
        if frame is not None and not frame.contains(Point(x, z)):
            continue
        p = free(p)
        for q in polys(p):
            if q.area >= MIN_AREA:
                bodies.append(Body(q, FOUNTAIN, F_NODRAW, hts_mesh(x, z) + FOUNTAIN_WATER, draw_cm=0))
                taken.append(q)
    # natural areas: unioned, then one body per connected component (its kind from the biggest source)
    nat = []
    for t, g in areas:
        g2 = clip(g)
        if g2.is_empty:
            continue
        k = area_kind(t, to_area(g2))
        if k in (POOL, SPA, FOUNTAIN, None):
            continue
        if t.get("name") in DRY_BASINS:      # drawn as a dry lakebed (zone_style "lakebed"), never water
            continue
        nat.append((t, k, g2))
    centre = [ln for t, ln in lines]
    # still water first, then rivers (never unioned across the two: a lake next to its gorge keeps its own level)
    for group in ([n for n in nat if n[1] not in FLOWING], [n for n in nat if n[1] in FLOWING]):
        if not group:
            continue
        u = free(unary_union([g for _, _, g in group]))
        tree = shapely.STRtree([g for _, _, g in group])
        for comp in polys(u):
            comp = comp.simplify(SIMPLIFY, preserve_topology=True)
            if comp.area < MIN_AREA:
                continue
            idx = tree.query(comp)
            best = max(idx, key=lambda j: group[j][2].intersection(comp).area) if len(idx) else None
            t, k = (group[best][0], group[best][1]) if best is not None else ({}, POND)
            if k in (LAKE, POND) and to_area(comp) >= LAKE_AREA and not t.get("water"):
                k = LAKE
            fl = F_SEASONAL if t.get("name") == "Lake Lagunita" else 0      # only Lagunita: wet Dec-Apr
            name = t.get("name", "")
            if k in FLOWING:
                bodies += river_bodies(comp, k, hp, frame_edge, centre, name, fl)
            else:
                s = surface_from_shore(shoreline(comp, frame_edge), hp)
                if s is None:
                    s = min(hp(x, z) for x, z in interior_points(comp, 40))
                bodies.append(Body(comp, k, fl, s, draw_cm=natural_draw_cm(comp, s, hp), name=name))
            taken.append(comp)
    # waterway lines where no area covers them
    by_kind = {}
    for t, ln in lines:
        k = line_kind(t)
        if k is None:
            continue
        g = clip(line_polygon(ln, t))
        if not g.is_empty:
            by_kind.setdefault(k, []).append((t, g))
    for k in (RIVER, CANAL, STREAM):
        if k not in by_kind:
            continue
        u = free(unary_union([g for _, g in by_kind[k]]))
        for comp in polys(u):
            comp = comp.simplify(SIMPLIFY * 0.5, preserve_topology=True)
            if comp.area < MIN_AREA * 4:
                continue
            ts = [t for t, g in by_kind[k] if g.intersects(comp)]
            t = ts[0] if ts else {}
            bodies += river_bodies(comp, k, hp, frame_edge, centre, t.get("name", ""), 0)
            taken.append(comp)
    return bodies


def to_area(g):
    return float(g.area)


# ---------------------------------------------------------------- chunk pieces (unit-tested)
def quantise(v):
    q = int(round(v * Q))
    assert -32768 < q <= 32767, f"coordinate {v} m outside the i16 q8 range"
    return q


def clip_rings(geom, cb, margin=SHORE_MARGIN):
    """Rings (outer and holes) of geom clipped to the chunk box grown by margin -> [[(qx, qz), ...]]."""
    x0, z0, x1, z1 = cb
    g = geom.intersection(box(x0 - margin, z0 - margin, x1 + margin, z1 + margin))
    out = []
    for p in polys(g):
        for r in [p.exterior] + list(p.interiors):
            pts = []
            for x, z in list(r.coords)[:-1]:
                q = (quantise(x), quantise(z))
                if not pts or pts[-1] != q:
                    pts.append(q)
            while len(pts) > 1 and pts[0] == pts[-1]:
                pts.pop()
            if len(pts) >= 3:
                out.append(pts)
    return out


def _earcut(p):
    from zone_common import earcut_polygon
    return earcut_polygon(p)


def draw_tris(geom, cb, cell, sub=None):
    """Drawn surface inside the exact chunk box: (mask rows [16 x u16], [triangles as 3 (x, z) points]).
    Natural water: whole 8 m cells go in the mask, the rest is earcut as one polygon (holes at the cells). sub: triangulate everything on
    this finer grid instead (pools, fountains) and leave the mask empty."""
    x0, z0, x1, z1 = cb
    inside = geom.intersection(box(x0, z0, x1, z1))
    mask = [0] * GRID
    tris = []
    if inside.is_empty:
        return mask, tris
    step = sub or cell
    nx = int(round((x1 - x0) / step))
    bx0, bz0, bx1, bz1 = inside.bounds
    i0, i1 = max(0, int((bx0 - x0) // step)), min(nx - 1, int((bx1 - x0) // step))
    j0, j1 = max(0, int((bz0 - z0) // step)), min(nx - 1, int((bz1 - z0) // step))
    prep = shapely.prepared.prep(inside)
    full = []
    for j in range(j0, j1 + 1):
        for i in range(i0, i1 + 1):
            c = box(x0 + i * step, z0 + j * step, x0 + (i + 1) * step, z0 + (j + 1) * step)
            if not prep.intersects(c):
                continue
            if sub is None:
                if prep.contains(c):
                    mask[j] |= 1 << i
                    full.append(c)
                continue
            for p in polys(inside.intersection(c)):        # pools: a fine grid of small triangles
                if p.area >= 1e-3:
                    tris += [[(float(a), float(b)) for a, b in t] for t in _earcut(p)]
    if sub is None:                                         # natural: the rest in one earcut
        rest = inside.difference(unary_union(full)) if full else inside
        for p in polys(rest):
            if p.area >= 1e-3:
                tris += [[(float(a), float(b)) for a, b in t] for t in _earcut(p)]
    return mask, tris


def index_tris(tris):
    """Quantised, deduplicated vertices and u16 indices; degenerate triangles dropped."""
    verts, idx, out = [], {}, []
    for t in tris:
        q = [(quantise(x), quantise(z)) for x, z in t]
        if (q[1][0] - q[0][0]) * (q[2][1] - q[0][1]) - (q[1][1] - q[0][1]) * (q[2][0] - q[0][0]) == 0:
            continue
        ii = []
        for v in q:
            if v not in idx:
                idx[v] = len(verts)
                verts.append(v)
            ii.append(idx[v])
        out.append(ii)
    return verts, out


def pool_sub(area, cs):
    """Pool/fountain triangulation grid: POOL_SUB, doubled while the body would need more than POOL_CELLS
    cells, up to one mask cell; always a divisor of the chunk size so the grid stays aligned."""
    step = POOL_SUB
    while step * 2 <= cs / GRID and area / (step * step) > POOL_CELLS and (cs / (step * 2)).is_integer():
        step *= 2
    return step


def chunk_pieces(bodies, cs):
    """-> {(cx, cz): [piece dict]} with body, mask, rings, verts, tris."""
    cell = cs / GRID
    chunks = {}
    for bi, b in enumerate(bodies):
        x0, z0, x1, z1 = b.geom.bounds
        for cx in range(math.floor(x0 / cs), math.floor(x1 / cs) + 1):
            for cz in range(math.floor(z0 / cs), math.floor(z1 / cs) + 1):
                cb = (cx * cs, cz * cs, (cx + 1) * cs, (cz + 1) * cs)
                if b.geom.intersection(box(*cb)).area < 1e-3:
                    continue
                rings = clip_rings(b.geom, cb)
                if not rings:
                    continue
                if b.flags & F_NODRAW:
                    mask, tris = [0] * GRID, []
                else:
                    sub = pool_sub(b.geom.area, cs) if b.kind in (POOL, SPA, FOUNTAIN) else None
                    g = b.geom if sub else b.geom.simplify(DRAW_SIMPLIFY, preserve_topology=True)
                    mask, tris = draw_tris(g, cb, cell, sub)
                verts, tri = index_tris(tris)
                assert len(verts) <= 65535 and len(tri) <= 65535 and sum(map(len, rings)) <= 65535
                chunks.setdefault((cx, cz), []).append(dict(body=bi, mask=mask, rings=rings, verts=verts, tris=tri))
    return chunks


# ---------------------------------------------------------------- encode / decode
def _clamp(v, lo, hi):
    return max(lo, min(hi, int(round(v))))


def encode_body(b):
    lx, lz = (quantise(b.ladder[0]), quantise(b.ladder[1])) if b.ladder else (NO_LADDER, NO_LADDER)
    return BODY.pack(_clamp(b.surface * 100, -32767, 32767), b.kind, b.flags & 0xFF,
                     _clamp(b.depth * 10, 0, 255), _clamp(min(b.edge, b.depth) * 10, 0, 255),
                     _clamp(min(b.shelf, SHORE_MARGIN) * 10, 0, 80), _clamp(b.draw_cm, 0, 255),
                     _clamp(b.flow[0], -127, 127), _clamp(b.flow[1], -127, 127), lx, lz, 0)


def pad4(b):
    return b + b"\0" * (-len(b) % 4)


def encode_chunk(pieces):
    out = struct.pack("<HH", len(pieces), 0)
    for p in pieces:
        has_mask = any(p["mask"])
        nrv = sum(len(r) for r in p["rings"])
        out += PIECE.pack(p["body"], PF_MASK if has_mask else 0, len(p["rings"]), nrv, len(p["verts"]), len(p["tris"]))
        if has_mask:
            out += struct.pack("<16H", *p["mask"])
        out = pad4(out + struct.pack("<%dH" % len(p["rings"]), *[len(r) for r in p["rings"]]))
        for r in p["rings"]:
            out += struct.pack("<%dh" % (2 * len(r)), *[c for v in r for c in v])
        out += struct.pack("<%dh" % (2 * len(p["verts"])), *[c for v in p["verts"] for c in v])
        out = pad4(out + struct.pack("<%dH" % (3 * len(p["tris"])), *[i for t in p["tris"] for i in t]))
    return out


def encode(bodies, chunks, cs):
    keys = sorted(chunks)
    blobs = [encode_chunk(chunks[k]) for k in keys]
    head = HDR.size + BODY.size * len(bodies) + CDIR.size * len(keys)
    out = HDR.pack(MAGIC, VERSION, 0, float(cs), len(bodies), len(keys), 0, 0, 0)
    out += b"".join(encode_body(b) for b in bodies)
    off = head + (-head % 4)
    dirs = b""
    for k, blob in zip(keys, blobs):
        dirs += CDIR.pack(k[0], k[1], off, len(blob))
        off += len(blob) + (-len(blob) % 4)
    out = pad4(out + dirs)
    for blob in blobs:
        out += pad4(blob)
    return out


def write_water(path, bodies, chunks, cs):
    data = encode(bodies, chunks, cs)
    tmp = str(path) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return len(data)


def read_water(path_or_bytes):
    """Decode a water.bin -> dict(chunk_size, bodies=[dict], chunks={(cx, cz): [piece dict]}) (metres)."""
    d = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, "rb").read()
    magic, ver, flags, cs, nb, nc, *_ = HDR.unpack_from(d, 0)
    assert magic == MAGIC and ver == VERSION
    bodies = []
    o = HDR.size
    for _ in range(nb):
        s, k, f, dep, edge, shelf, dcm, fx, fz, lx, lz, _z = BODY.unpack_from(d, o)
        o += BODY.size
        bodies.append(dict(surface=s / 100.0, kind=k, flags=f, depth=dep / 10.0, edge=edge / 10.0, shelf=shelf / 10.0,
                           draw=dcm / 100.0, flow=(fx, fz), ladder=None if lx == NO_LADDER else (lx / Q, lz / Q)))
    chunks = {}
    for _ in range(nc):
        cx, cz, off, size = CDIR.unpack_from(d, o)
        o += CDIR.size
        assert off % 4 == 0 and off + size <= len(d)
        np_, _z = struct.unpack_from("<HH", d, off)
        p = off + 4
        pieces = []
        for _ in range(np_):
            body, pf, rc, rv, nv, nt = PIECE.unpack_from(d, p)
            p += PIECE.size
            mask = list(struct.unpack_from("<16H", d, p)) if pf & PF_MASK else [0] * GRID
            if pf & PF_MASK:
                p += 32
            rl = struct.unpack_from("<%dH" % rc, d, p)
            p += 2 * rc
            p += -p % 4
            assert sum(rl) == rv
            rx = struct.unpack_from("<%dh" % (2 * rv), d, p)
            p += 4 * rv
            rings, k = [], 0
            for n in rl:
                rings.append([(rx[2 * (k + i)] / Q, rx[2 * (k + i) + 1] / Q) for i in range(n)])
                k += n
            vx = struct.unpack_from("<%dh" % (2 * nv), d, p)
            p += 4 * nv
            verts = [(vx[2 * i] / Q, vx[2 * i + 1] / Q) for i in range(nv)]
            ti = struct.unpack_from("<%dH" % (3 * nt), d, p)
            p += 6 * nt
            p += -p % 4
            tris = [ti[3 * i:3 * i + 3] for i in range(nt)]
            assert all(i < nv for t in tris for i in t) and body < nb
            pieces.append(dict(body=body, mask=mask, rings=rings, verts=verts, tris=tris))
        assert p <= off + size
        chunks[(cx, cz)] = pieces
    return dict(chunk_size=cs, flags=flags, bodies=bodies, chunks=chunks)


# ---------------------------------------------------------------- zone inputs
def zone_dir(zone_id):
    pub = Path(ROOT, "data", "zones", zone_id)
    priv = Path(ROOT, "data", "private", "zones", zone_id)
    return priv if not pub.exists() and priv.exists() else pub


def ambient_fountains(zdir):
    p = zdir / "ambient.json"
    if not p.exists():
        return []
    try:
        doc = json.load(open(p))
    except (OSError, ValueError):
        return []
    return [(float(f[0]), float(f[1]), float(f[2])) for f in doc.get("fountains", []) if len(f) >= 4 and int(f[3]) == 0]


def node_fountains(nodes, proj, areas_xz):
    """Fountain nodes outside mapped fountain areas -> zone_props basins (when the zone has no ambient.json)."""
    fu = unary_union([g for t, g in areas_xz if t.get("amenity") == "fountain"]).buffer(6.0) if areas_xz else None
    out = []
    for t, lon, lat in nodes:
        if t.get("amenity") != "fountain":
            continue
        x, z = proj.fwd(lat, lon)
        p = Point(float(x), float(z))
        if fu is not None and not fu.is_empty and fu.contains(p):
            continue
        if any(math.hypot(p.x - a, p.y - b) < 3.0 for a, b, _ in out):
            continue
        out.append((p.x, p.y, FOUNTAIN_R))
    return out


def zone_inputs(zone_id, zdir=None, osm_src=None):
    """(zone, zdir, proj, frame, Height, lift, areas_xz, lines_xz, fountains, bridges_xz)"""
    import zone_nav
    zdir = Path(zdir or zone_dir(zone_id))
    zone = json.load(open(zdir / "zone.json"))
    proj = Proj(*zone["origin"])
    bbox = None
    if osm_src is None:
        rec = zdir / ".osm-source"
        if not rec.exists():
            raise FileNotFoundError(f"{zone_id}: no .osm-source record in {zdir}")
        r = json.load(open(rec))
        osm_src, bbox = r["path"], r.get("bbox")
        for mark in ("/tools/cache/", "/build/university-cache/"):    # the repo moved since the build
            if not os.path.exists(osm_src) and mark in osm_src:
                moved = ROOT + mark + osm_src.split(mark, 1)[1]
                if os.path.exists(moved):
                    osm_src = moved
    if not os.path.exists(osm_src):
        raise FileNotFoundError(f"{zone_id}: cached OSM extract {osm_src} is missing")
    areas, lines, nodes, bridges = read_osm(osm_src, bbox, campus_edits(zone.get("id", zone_id)), zone["origin"])
    frame = zone_nav.zone_frame(zone, zdir, proj)
    hts = zone_nav.Height(zdir / zone.get("height", "height.bin"), 1)
    hts.step = max(1, int(round(zone.get("terrain_mesh_m", 2 * hts.cell) / hts.cell)))
    lift = float(zone.get("paint_lift_m", 0.15))
    areas_xz = []
    for t, g in areas:
        g = to_xz(g, proj)
        if not g.is_valid:
            g = g.buffer(0)
        if not g.is_empty and g.intersects(frame):
            areas_xz.append((t, g))
    lines_xz = [(t, to_xz(g, proj)) for t, g in lines]
    lines_xz = [(t, g) for t, g in lines_xz if g.intersects(frame)]
    bridges_xz = [(t, to_xz(g, proj)) for t, g in bridges]
    fountains = ambient_fountains(zdir) if (zdir / "ambient.json").exists() else node_fountains(nodes, proj, areas_xz)
    return zone, zdir, proj, frame, hts, lift, areas_xz, lines_xz, fountains, bridges_xz


def nav_water(zone_id, zdir=None, osm_src=None, bridge_pad=1.0):
    """Water polygons NPCs must not walk or ride through (zone x/z), with the bridges cut out.
    Used by tools/zone_nav.py as obstacles. -> (list of Polygon, bridges)"""
    zone, zdir, proj, frame, hts, lift, areas, lines, fountains, bridges = zone_inputs(zone_id, zdir, osm_src)
    return water_obstacles(areas, lines, bridges, frame, bridge_pad)


def water_obstacles(areas, lines, bridges, frame=None, bridge_pad=1.0):
    gs = [g for t, g in areas if area_kind(t, g.area) not in (None,)]
    gs += [line_polygon(ln, t) for t, ln in lines if line_kind(t) is not None]
    if not gs:
        return []
    u = unary_union(gs)
    if frame is not None:
        u = u.intersection(frame.buffer(60))
    if bridges:
        import zone_nav
        u = u.difference(unary_union([ln.buffer(zone_nav.road_half_width(t) + bridge_pad, cap_style="flat")
                                      for t, ln in bridges]))
    return [p for p in polys(u) if p.area >= MIN_AREA]


# ---------------------------------------------------------------- build
def build(zone_id, zdir=None, out=None, osm_src=None, log=print):
    zone, zdir, proj, frame, hts, lift, areas, lines, fountains, _ = zone_inputs(zone_id, zdir, osm_src)
    private = "private" in Path(zdir).resolve().parts
    extra = []
    if private:
        try:
            import zone_common
            cfg = zone_common.load_zone_cfg(zone_id)
        except Exception as ex:
            log(f"  water: no zone config ({ex})")
            cfg = None
        extra = private_pools(zone_id, cfg, proj, hts.y, lift, log=log)
    bodies = make_bodies(areas, lines, fountains, frame, hts.y, lift, extra, log=log)
    cs = float(zone.get("chunk_size", 128))
    chunks = chunk_pieces(bodies, cs)
    path = Path(out) if out else zdir / "water.bin"
    size = write_water(path, bodies, chunks, cs)
    kinds = {}
    for b in bodies:
        kinds[KIND_NAMES[b.kind]] = kinds.get(KIND_NAMES[b.kind], 0) + 1
    named = sorted({b.name for b in bodies if b.name})
    log(f"{zone_id}: water.bin {len(bodies)} bodies ({', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))}), "
        f"{len(chunks)} wet chunks, {size / 1024:.1f} KB" + (f"; named: {', '.join(named[:12])}" if named and not private else ""))
    return dict(path=str(path), bodies=len(bodies), chunks=len(chunks), bytes=size, kinds=kinds, names=named,
                objects=bodies)


def preview(path, png, zone_id):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    w = read_water(path)
    col = {POOL: "#2fc6d6", SPA: "#7fe0e0", FOUNTAIN: "#9ad", POND: "#3c7fb0", LAKE: "#2d6aa0", RESERVOIR: "#2d6aa0",
           RIVER: "#1f4f7a", STREAM: "#4a8ab8", CANAL: "#30608a"}
    fig, ax = plt.subplots(figsize=(14, 14), dpi=110)
    cs = w["chunk_size"]
    cell = cs / GRID
    for (cx, cz), ps in w["chunks"].items():
        for p in ps:
            b = w["bodies"][p["body"]]
            c = col.get(b["kind"], "#36c")
            for j, row in enumerate(p["mask"]):
                for i in range(GRID):
                    if row >> i & 1:
                        x0, z0 = cx * cs + i * cell, cz * cs + j * cell
                        ax.add_patch(plt.Rectangle((x0, z0), cell, cell, color=c, lw=0))
            for t in p["tris"]:
                ax.fill([p["verts"][i][0] for i in t], [p["verts"][i][1] for i in t], color=c, lw=0)
            for r in p["rings"]:
                ax.plot([v[0] for v in r + r[:1]], [v[1] for v in r + r[:1]], color="k", lw=0.3)
    ax.set_aspect("equal")
    ax.autoscale()
    ax.invert_yaxis()
    ax.set_title(f"{zone_id} water: {len(w['bodies'])} bodies, {len(w['chunks'])} chunks")
    fig.savefig(png)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("zones", nargs="*")
    ap.add_argument("--all", action="store_true", help="Stanford, every university zone and the home zones")
    ap.add_argument("--out")
    ap.add_argument("--preview")
    ap.add_argument("--osm", help="cached OSM extract to use when the zone has no .osm-source record")
    a = ap.parse_args()
    zones = list(a.zones)
    if a.all:
        zones += sorted(p.name for p in Path(ROOT, "data", "zones").iterdir() if (p / "zone.json").exists())
        pz = Path(ROOT, "data", "private", "zones")
        if pz.exists():
            zones += sorted(p.name for p in pz.iterdir() if (p / "zone.json").exists())
    bad = 0
    for z in zones:
        try:
            r = build(z, out=a.out if len(zones) == 1 else None, osm_src=a.osm if len(zones) == 1 else None)
            if a.preview:
                preview(r["path"], a.preview if len(zones) == 1 else a.preview.replace(".png", f"_{z}.png"), z)
        except (FileNotFoundError, ValueError) as ex:
            print(f"{z}: skipped: {ex}")
            bad += 1
        except Exception as ex:                 # one bad zone must not stop --all
            if len(zones) == 1:
                raise
            print(f"{z}: FAILED: {type(ex).__name__}: {ex}")
            bad += 1
    return 1 if bad and len(zones) == 1 else 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
