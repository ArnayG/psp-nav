#!/usr/bin/env python3
"""Ambient-life points for a 3D zone: data/zones/<id>/ambient.json (docs/ART.md section 6, FORMATS.md).

Reads only cached data: the OSM extract the zone was built from (its `.osm-source` record: Overpass JSON,
.osm XML or .osm.pbf; for the packs without a record, the newest cached `u_<id>_*.osm`), the zone's
nav.bin (tools/zone_nav.py) and the chunks.pak colliders. Nothing is fetched and the zone is not rebuilt.
The game (src/world3d/ambient.c) seats people on the benches and picnic tables, runs water on fountains,
waves flags, sends pairs out to throw a frisbee or a ball on parks and pitches, pauses walkers at
entrances, cafes and bike racks, and (home zones) runs morning sprinklers, leans kids' bikes on
driveways and puts an umbrella and a float at the pool.

  { "format": 1,
    "benches":    [[x, z, yaw_deg], ...],   // amenity=bench nodes (baked by zone_props; yaw as it bakes it)
    "picnic":     [[x, z, yaw_deg], ...],   // leisure=picnic_table nodes (baked)
    "fountains":  [[x, z, r, kind], ...],   // kind 0 = generic basin (zone_props), 1 = mapped area
    "flags":      [[x, z, kind], ...],      // man_made=flagpole (baked pole); 1 = United States, 0 = school
    "benches_gen":[[x, z, yaw_deg], ...],   // added where OSM is sparse; the runtime draws these benches
    "flags_gen":  [[x, z], ...],            // a school flag where OSM maps no flagpole; runtime pole
    "play":       [[x, z, yaw_deg, kind], ...],   // catch spots on parks / pitches: 0 frisbee, 1 ball
    "pois":       [[x, z, kind], ...],      // on a walk node: 0 entrance, 1 cafe, 2 bike rack, 3 drinking water
    "bikes":      [[x, z, yaw_deg, kind], ...],   // runtime parked bikes: 0 adult, 1 kid's bike
    "sprinklers": [[x, z, yaw_deg], ...],   // front-lawn sprinklers (homes, mornings)
    "pool":       [[x, z, yaw_deg, kind], ...],   // pool props: 0 sun umbrella, 1 float (the home's pool)
    "life":       {"students": 0..1, "campus_ha": a, "mail": 0|1} }

Positions are zone metres (FORMATS.md 'Coordinates'). Generated spots sit on or beside nav.bin walk edges
and never inside a building or a large collider. Home zones read their suburb plan (houses, driveways,
pools) by running build_zone.build up to the planner (plan_hook) and write to data/private/zones/<id>/.
Data (c) OpenStreetMap contributors, ODbL.

Usage: tools/.venv/bin/python tools/zone_ambient.py stanford [u_mit ...] [--all] [--homes] [--out FILE]"""
import argparse
import glob
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from zone_common import Proj  # noqa: E402

PATH_KINDS = ("footway", "pedestrian", "path", "cycleway")   # as zone_props.PATH_KINDS
# runtime array sizes (src/world3d/ambient.c); the generator keeps the rows nearest the zone centre
CAP = {"benches": 512, "picnic": 512, "fountains": 64, "flags": 16, "benches_gen": 192, "flags_gen": 4,
       "play": 32, "pois": 384, "bikes": 32, "sprinklers": 24, "pool": 8}
BENCH_TARGET_PER_HA = 0.5      # campus bench density (OSM + generated) the generator fills up to
GEN_BENCH_PER_HA = 0.5         # at most this many generated benches per hectare of campus
GEN_BENCH_SPACING = 25.0       # m between any two benches (generated vs OSM or generated)
PLAY_CLEAR = 7.0               # m of open lawn around a catch spot (buildings, colliders, the area edge)
BIG_COLLIDER_M2 = 12.0         # as zone_nav: buildings, landmarks, sheds (props are smaller)
NAV_WALK, NAV_BIKE, NAV_CROSS = 0, 1, 2
EF_PATH, EF_SIDEWALK, EF_DERIVED = 1, 2, 4
HOME_RADIUS = 450.0            # suburb life within this distance of the home
POI_KIND = {"entrance": 0, "cafe": 1, "rack": 2, "water": 3}


# ---------------------------------------------------------------- inputs
def zone_dir(zone_id):
    pub = Path(ROOT, "data", "zones", zone_id)
    priv = Path(ROOT, "data", "private", "zones", zone_id)
    return priv if not pub.exists() and priv.exists() else pub


def osm_source(zone_id, zdir):
    """-> (path, bbox or None) of the cached extract the zone was built from."""
    rec = Path(zdir) / ".osm-source"
    if rec.exists():
        r = json.load(open(rec))
        if os.path.exists(r["path"]):
            return r["path"], r.get("bbox")
    js = os.path.join(HERE, "cache", f"osm_zone_{zone_id}.json")
    if os.path.exists(js):
        return js, None
    cands = []
    for d in (os.path.join(HERE, "cache", "overpass"), os.path.join(ROOT, "build", "university-cache", "overpass")):
        cands += [p for p in glob.glob(os.path.join(d, f"{zone_id}_*.osm")) if os.path.getsize(p) > 0]
    if not cands:
        raise FileNotFoundError(f"{zone_id}: no cached OSM extract (.osm-source or tools/cache/overpass/{zone_id}_*.osm)")
    return max(cands, key=os.path.getmtime), None


def area_tags(t):
    return ("building" in t or t.get("leisure") or t.get("amenity") or t.get("landuse") or t.get("area") == "yes"
            or t.get("natural") or t.get("man_made"))


def read_features(src, bbox=None):
    """-> nodes [(id, tags, lon, lat)], lines [(id, tags, LineString lon/lat)], areas [(id, tags, Polygon lon/lat)]"""
    nodes, lines, areas = [], [], []
    if src.endswith(".json"):
        for el in json.load(open(src))["elements"]:
            t = el.get("tags") or {}
            if el["type"] == "node" and t:
                nodes.append((el["id"], t, el["lon"], el["lat"]))
            elif el["type"] == "way" and el.get("geometry") and t:
                pts = [(p["lon"], p["lat"]) for p in el["geometry"] if p]
                if len(pts) < 2:
                    continue
                lines.append((el["id"], t, LineString(pts)))
                if len(pts) >= 4 and pts[0] == pts[-1] and area_tags(t):
                    g = Polygon(pts).buffer(0)
                    if not g.is_empty:
                        areas.append((el["id"], t, g))
        side = src[:-5] + "_nodes.json"
        if os.path.exists(side):
            for el in json.load(open(side))["elements"]:
                if el["type"] == "node" and el.get("tags"):
                    nodes.append((el["id"], el["tags"], el["lon"], el["lat"]))
    else:
        import osm_common
        osm = osm_common.load_osm(src, bbox=tuple(bbox) if bbox else None)
        nodes = [(f.osm_id, f.tags, f.geom.x, f.geom.y) for f in osm.nodes]
        lines = [(f.osm_id, f.tags, f.geom) for f in osm.lines]
        areas = [(f.osm_id, f.tags, f.geom) for f in osm.areas]
    return nodes, lines, areas


def projector(proj):
    def fn(c):
        x, z = proj.fwd(c[:, 1], c[:, 0])
        return np.column_stack([x, z])
    return lambda g: shapely.transform(g, fn)


def read_obstacles(zdir, zone):
    """Big collider rings of the built pack (zone_nav.read_colliders)."""
    import zone_nav
    pak = Path(zdir) / zone.get("pak", "chunks.pak")
    out = []
    if not pak.exists():
        return out
    for r in zone_nav.read_colliders(pak):
        p = Polygon(r)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area >= BIG_COLLIDER_M2:
            out.append(p)
    return out


class Nav:
    """nav.bin chains as LineStrings: walk (incl. crossings), mapped paths, roads (bike chains)."""

    def __init__(self, path):
        self.walk, self.paths, self.roads, self.nodes = [], [], [], []
        self.walk_w, self.paths_w, self.roads_w = [], [], []
        if path and os.path.exists(path):
            import zone_nav
            _, nodes, chains = zone_nav.read_nav(path)
            walk_nodes = set()
            for a, b, kind, flags, w, pts in chains:
                if len(pts) < 2:
                    continue
                ln = LineString(pts)
                if ln.length < 0.3:
                    continue
                if kind in (NAV_WALK, NAV_CROSS):
                    self.walk.append(ln)
                    self.walk_w.append(w)
                    walk_nodes |= {a, b}
                    if kind == NAV_WALK and flags & EF_PATH:
                        self.paths.append(ln)
                        self.paths_w.append(w)
                elif kind == NAV_BIKE and not flags & EF_PATH:
                    self.roads.append(ln)
                    self.roads_w.append(w)
            self.nodes = [nodes[i][:2] for i in sorted(walk_nodes)]
        self.walk_t = shapely.STRtree(self.walk) if self.walk else None
        self.road_t = shapely.STRtree(self.roads) if self.roads else None
        self.node_t = shapely.STRtree(shapely.points(self.nodes)) if self.nodes else None

    @property
    def ok(self):
        return self.walk_t is not None

    def walk_dist(self, x, z, maxd=200.0):
        if self.walk_t is None:
            return 1e9
        p = Point(x, z)
        i = self.walk_t.query_nearest(p, max_distance=maxd)
        return min(self.walk[int(j)].distance(p) for j in i) if len(i) else 1e9

    def on_road(self, x, z, pad=1.0):
        """Within a carriageway (bike chain width / 2) + pad."""
        if self.road_t is None:
            return False
        p = Point(x, z)
        for j in self.road_t.query(p.buffer(12.0 + pad)):
            if self.roads[int(j)].distance(p) < self.roads_w[int(j)] / 2 + pad:
                return True
        return False

    def snap(self, x, z, maxd):
        """Nearest walk node within maxd -> (x, z) or None."""
        if self.node_t is None:
            return None
        i = self.node_t.query_nearest(Point(x, z), max_distance=maxd)
        return self.nodes[int(i[0])] if len(i) else None


class Blocked:
    """Inside a building footprint or a big pack collider (with a pad)."""

    def __init__(self, polys):
        self.polys = [p for p in polys if p is not None and not p.is_empty]
        self.tree = shapely.STRtree(self.polys) if self.polys else None

    def __call__(self, x, z, pad=0.0):
        if self.tree is None:
            return False
        p = Point(x, z)
        if pad <= 0:
            return any(self.polys[int(i)].contains(p) for i in self.tree.query(p))
        return len(self.tree.query(p, predicate="dwithin", distance=pad)) > 0


# ---------------------------------------------------------------- pure steps (unit-tested)
def students_share(campus_ha):
    """Share of the people on a campus who look like students (backpacks, school colours): a small campus
    (~25 ha) has more townspeople and visitors walking through, a big one (>= 400 ha) is mostly students."""
    a = max(float(campus_ha or 0), 1.0)
    t = (math.log(a) - math.log(25.0)) / (math.log(400.0) - math.log(25.0))
    return round(0.6 + 0.3 * min(max(t, 0.0), 1.0), 2)


def face_yaw(x, z, qx, qz):
    """Compass yaw (degrees) of something at (x, z) facing the point (qx, qz) (zone_props convention)."""
    return math.degrees(math.atan2(qx - x, -(qz - z))) % 360.0


def gen_benches(paths, widths, campus, blocked, nav, existing, n_max, spacing=GEN_BENCH_SPACING, step=18.0,
                lawns=None, seed=1):
    """Benches beside mapped campus paths where OSM has few. paths/widths: nav walk chains (EF_PATH) and their
    widths. A bench stands width/2 + 0.8 m off the path, faces it, is inside `campus`, clear of buildings and
    colliders (0.6 m), off every other walkway and road, and `spacing` from every other bench. Paths near
    lawns score higher (quad paths). -> [[x, z, yaw], ...]"""
    if n_max <= 0 or not paths:
        return []
    rng = np.random.default_rng(seed)
    lawn_u = unary_union(lawns) if lawns else None
    cands = []
    for li, (ln, w) in enumerate(zip(paths, widths)):
        L = ln.length
        if L < 10:
            continue
        for k, s in enumerate(np.arange(step * 0.5, L - 2.0, step)):
            p, q = ln.interpolate(s), ln.interpolate(min(L, s + 0.8))
            dx, dz = q.x - p.x, q.y - p.y
            nrm = math.hypot(dx, dz)
            if nrm < 1e-6:
                continue
            ux, uz = dx / nrm, dz / nrm
            side = 1 if (k + li) % 2 else -1
            off = w / 2 + 0.8
            x, z = p.x + uz * off * side, p.y - ux * off * side
            score = min(w, 4.0) * 0.25 + rng.random() * 0.6
            if lawn_u is not None and lawn_u.distance(Point(x, z)) < 4.0:
                score += 1.0
            cands.append((score, x, z, p.x, p.y, off))
    cands.sort(key=lambda c: -c[0])
    cell = max(spacing, 1.0)
    grid = {}

    def add(x, z):
        grid.setdefault((int(x // cell), int(z // cell)), []).append((x, z))

    def near(x, z):
        i, j = int(x // cell), int(z // cell)
        return any((x - a) ** 2 + (z - b) ** 2 < spacing * spacing
                   for di in (-1, 0, 1) for dj in (-1, 0, 1) for a, b in grid.get((i + di, j + dj), ()))

    for e in existing:
        add(e[0], e[1])
    out = []
    for score, x, z, px, pz, off in cands:
        if len(out) >= n_max:
            break
        if campus is not None and not campus.contains(Point(x, z)):
            continue
        if near(x, z) or blocked(x, z, 0.6):
            continue
        if nav.walk_dist(x, z, 10.0) < off - 0.25 or nav.on_road(x, z, 1.5):
            continue
        out.append([round(x, 2), round(z, 2), round(face_yaw(x, z, px, pz), 1)])
        add(x, z)
    return out


def play_spots(areas, blocked, nav, cap=CAP["play"], clear=PLAY_CLEAR):
    """Catch spots on open lawns: leisure=park / pitch / garden areas. areas: [(tags, Polygon xz)]. One spot
    per area (two on areas over 1.5 ha), `clear` m inside the area and from buildings and colliders, off
    roads, within 60 m of a walk edge. yaw along the area's long axis. kind 1 (a ball) on ball-game pitches,
    else 0 (a frisbee). -> [[x, z, yaw, kind], ...]"""
    out = []
    for t, g in sorted(areas, key=lambda a: -a[1].area):
        if len(out) >= cap or g.area < 300:
            continue
        sport = str(t.get("sport", ""))
        if t.get("leisure") == "pitch" and any(s in sport for s in ("tennis", "basketball", "swimming", "volleyball", "skate")):
            continue
        if t.get("indoor") == "yes" or t.get("covered") == "yes":
            continue
        kind = 1 if any(s in sport for s in ("baseball", "softball", "american_football", "soccer", "football", "rugby")) else 0
        inner = g.buffer(-clear)
        if inner.is_empty:
            continue
        mrr = g.minimum_rotated_rectangle
        c = list(mrr.exterior.coords)[:3]
        e1, e2 = (c[1][0] - c[0][0], c[1][1] - c[0][1]), (c[2][0] - c[1][0], c[2][1] - c[1][1])
        ax = e1 if math.hypot(*e1) >= math.hypot(*e2) else e2
        yaw = math.degrees(math.atan2(ax[0], -ax[1])) % 180.0
        want = 2 if g.area > 15000 else 1
        cand = [inner.representative_point(), inner.centroid]
        x0, z0, x1, z1 = inner.bounds
        cand += [Point(x0 + (x1 - x0) * fx, z0 + (z1 - z0) * fz) for fx in (0.5, 0.25, 0.75) for fz in (0.5, 0.25, 0.75)]
        got = 0
        for p in cand:
            if got >= want or len(out) >= cap:
                break
            if not inner.contains(p) or blocked(p.x, p.y, clear) or nav.on_road(p.x, p.y, clear):
                continue
            if nav.ok and nav.walk_dist(p.x, p.y, 60.0) > 60.0:
                continue
            if any((p.x - o[0]) ** 2 + (p.y - o[1]) ** 2 < 30.0 ** 2 for o in out):
                continue
            out.append([round(p.x, 2), round(p.y, 2), round(yaw, 1), kind])
            got += 1
    return out


def keep_nearest(rows, cap, cx=0.0, cz=0.0):
    if len(rows) <= cap:
        return rows
    return sorted(rows, key=lambda r: (r[0] - cx) ** 2 + (r[1] - cz) ** 2)[:cap]


# ---------------------------------------------------------------- suburb (home zones)
def _l2w(cx, cz, yaw_deg, lx, lz):
    """zone_suburb._local_to_world: local (x right, -z front) -> zone x/z."""
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    return cx + lx * c - lz * s, cz + lx * s + lz * c


def suburb_points(houses, driveways, pools, home_xz, florida, blocked, nav, seed=7, radius=HOME_RADIUS):
    """Morning sprinklers on a few front lawns, kids' bikes on some driveways, pool props at the home's pool.
    houses: [dict(cx, cz, w, d, yaw, key, home)] (zone_suburb records); driveways / pools: Polygons.
    -> dict(sprinklers, bikes, pool)"""
    hx, hz = home_xz
    rng = np.random.default_rng(seed)
    dw_tree = shapely.STRtree(driveways) if driveways else None
    near = [h for h in houses if math.hypot(h["cx"] - hx, h["cz"] - hz) < radius]
    near.sort(key=lambda h: (h["cx"] - hx) ** 2 + (h["cz"] - hz) ** 2)
    spr, bikes = [], []
    for i, h in enumerate(near):
        u = rng.random(4)
        cx, cz, w, d, yaw = h["cx"], h["cz"], h["w"], h["d"], h["yaw"]
        dw = None
        if dw_tree is not None:
            j = dw_tree.query_nearest(Point(cx, cz), max_distance=max(w, d) + 6.0)
            dw = driveways[int(j[0])] if len(j) else None
        # sprinkler: the front lawn, on the side away from the driveway, 4.5 m in front of the facade
        if len(spr) < CAP["sprinklers"] and (u[0] < 0.12 or (h.get("home") and not spr)):
            for side in (1, -1):
                sx, sz = _l2w(cx, cz, yaw, side * w * 0.25, -(d / 2 + 4.5))
                if dw is not None:
                    s2x, s2z = _l2w(cx, cz, yaw, -side * w * 0.25, -(d / 2 + 4.5))
                    if dw.distance(Point(sx, sz)) < dw.distance(Point(s2x, s2z)):
                        continue
                    if dw.distance(Point(sx, sz)) < 1.5:
                        continue
                if blocked(sx, sz, 0.5) or nav.walk_dist(sx, sz, 5.0) < 1.6 or nav.on_road(sx, sz, 1.5):
                    continue
                spr.append([round(sx, 2), round(sz, 2), round((yaw + 180.0) % 360.0, 1)])
                break
        # kid's bike: on the driveway near the garage end, leaning a little off its line
        if len(bikes) < CAP["bikes"] and dw is not None and u[1] < 0.12:
            from shapely.ops import nearest_points
            g = nearest_points(dw, Point(cx, cz))[0]           # the garage end of the driveway
            c = dw.centroid
            L = math.hypot(c.x - g.x, c.y - g.y) or 1.0
            t = min(2.2 + u[2] * 1.5, L)
            bx, bz = g.x + (c.x - g.x) / L * t + (u[3] - 0.5) * 1.6, g.y + (c.y - g.y) / L * t
            if dw.buffer(-0.4).contains(Point(bx, bz)) and not blocked(bx, bz, 0.3):
                bikes.append([round(bx, 2), round(bz, 2), round((yaw + 60 + 240 * u[2]) % 360.0, 1), 1])
    pool = []
    if florida and pools:
        hp = Point(hx, hz)
        pg = min(pools, key=lambda g: g.distance(hp))
        if pg.distance(hp) < 40.0:
            mrr = pg.minimum_rotated_rectangle
            c = list(mrr.exterior.coords)[:4]
            e1, e2 = (c[1][0] - c[0][0], c[1][1] - c[0][1]), (c[2][0] - c[1][0], c[2][1] - c[1][1])
            long_, short = (e1, e2) if math.hypot(*e1) >= math.hypot(*e2) else (e2, e1)
            L, W = math.hypot(*long_), math.hypot(*short)
            ux, uz, vx, vz = long_[0] / L, long_[1] / L, short[0] / W, short[1] / W
            cen = pg.centroid
            yaw = math.degrees(math.atan2(ux, -uz)) % 360.0
            # umbrella on the deck past the far short side (away from the house), float on the water
            far = 1 if Point(cen.x + ux * L, cen.y + uz * L).distance(hp) > Point(cen.x - ux * L, cen.y - uz * L).distance(hp) else -1
            uxw, uzw = cen.x + ux * far * (L / 2 + 1.0) + vx * (W / 2 - 0.6), cen.y + uz * far * (L / 2 + 1.0) + vz * (W / 2 - 0.6)
            pool.append([round(uxw, 2), round(uzw, 2), round(yaw, 1), 0])
            pool.append([round(cen.x + ux * L * 0.18, 2), round(cen.y + uz * L * 0.18, 2), round(yaw, 1), 1])
            if L > 7:
                pool.append([round(cen.x - ux * L * 0.22 + vx * W * 0.15, 2), round(cen.y - uz * L * 0.22 + vz * W * 0.15, 2),
                             round((yaw + 70) % 360.0, 1), 1])
    return {"sprinklers": spr, "bikes": bikes, "pool": pool}


def suburb_of(Z, sub):
    """The parts of a zone_suburb plan the suburb life needs ({} without a plan)."""
    if sub is None:
        return {}
    return {"houses": [dict(cx=h["cx"], cz=h["cz"], w=h["w"], d=h["d"], yaw=h["yaw"], key=h.get("key"),
                            home=bool(h.get("home"))) for h in sub.houses],
            "driveways": [g for g in sub.paint.get("driveway", []) if not g.is_empty],
            "pools": [g for g in sub.paint.get("pool", []) if not g.is_empty],
            "home": (sub.home["x"], sub.home["z"]) if sub.home else None,
            "florida": "florida" in str(Z.cfg.get("style", ""))}


def load_suburb_plan(zone_id):
    """Run build_zone.build up to the suburb planner (nothing is written) -> suburb_of(plan)."""
    import build_zone
    return build_zone.build(zone_id, plan_hook=lambda Z, T, sub: suburb_of(Z, sub))


# ---------------------------------------------------------------- build
def build(zone_id, zdir=None, out=None, suburb=None, log=print):
    """Write ambient.json for one zone. suburb: suburb_of(plan) for home zones (run the planner when None;
    {} = no suburb life)."""
    zdir = Path(zdir or zone_dir(zone_id))
    zone = json.load(open(zdir / "zone.json"))
    proj = Proj(*zone["origin"])
    P = projector(proj)
    university = zone.get("category") == "university" or zone_id.startswith("u_") or zone_id == "stanford"
    home = zone.get("category") == "home"
    src, bbox = osm_source(zone_id, zdir)
    nodes, lines, areas = read_features(src, bbox)
    nav = Nav(zdir / "nav.bin")

    def xz(lon, lat):
        x, z = proj.fwd(lat, lon)
        return float(x), float(z)

    paths, fountain_areas, buildings, lawns, play_areas, campus_polys, racks = [], [], [], [], [], [], []
    cafes = []
    for oid, t, g in lines:
        if t.get("highway") in PATH_KINDS and t.get("footway") != "crossing" and not t.get("tunnel") \
                and t.get("indoor") != "yes" and t.get("area") != "yes":
            ln = P(g)
            if ln.length > 1.0:
                paths.append(ln)
    for oid, t, g in areas:
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        a = P(g)
        if not a.is_valid:
            a = a.buffer(0)
        if a.is_empty:
            continue
        if t.get("amenity") == "fountain":
            fountain_areas.append(a)
        if "building" in t and t.get("building") not in ("roof", "no"):
            buildings.append(a)
            if t.get("amenity") == "cafe":
                cafes.append(a.centroid.coords[0])
        elif t.get("amenity") == "cafe":
            cafes.append(a.centroid.coords[0])
        if t.get("amenity") in ("university", "college") and a.area > 2000:
            campus_polys.append(a)
        if t.get("leisure") in ("park", "pitch", "garden", "common", "recreation_ground") or t.get("landuse") in ("grass", "village_green"):
            lawns.append(a)
            if t.get("leisure") in ("park", "pitch", "common", "recreation_ground") or t.get("landuse") == "village_green" \
                    or (t.get("landuse") == "grass" and a.area >= 2500):    # campus lawns (quads, glades)
                play_areas.append((t, a))
        if t.get("amenity") == "bicycle_parking" and a.area < 3000:
            racks.append(a.centroid.coords[0])
    tree = shapely.STRtree(paths) if paths else None
    bld = Blocked(buildings)
    big = Blocked(buildings + read_obstacles(zdir, zone))

    def indoor(x, z):
        return bld(x, z)

    def face_path(x, z, nid):
        """zone_props: face the nearest footway point (within 25 m) or a hashed yaw."""
        r = (nid * 2654435761) % 1000 / 1000.0
        if tree is not None:
            p = Point(x, z)
            i = tree.nearest(p)
            ln = paths[int(i)]
            d = ln.distance(p)
            if 0.3 < d <= 25.0:
                q = ln.interpolate(ln.project(p))
                return math.degrees(math.atan2(q.x - x, -(q.y - z)))
        return 360 * r

    res = {"format": 1, "benches": [], "picnic": [], "fountains": [], "flags": []}
    fu = shapely.union_all(fountain_areas).buffer(6.0) if fountain_areas else None
    pts_f, pois = [], []
    for nid, t, lon, lat in nodes:
        x, z = xz(lon, lat)
        if indoor(x, z):
            if t.get("amenity") == "cafe":
                cafes.append((x, z))       # a cafe inside a building: its door is on the nearest walk node
            continue
        if t.get("amenity") == "bench" or t.get("leisure") == "picnic_table":
            key = "benches" if t.get("amenity") == "bench" else "picnic"
            res[key].append([round(x, 2), round(z, 2), round(face_path(x, z, nid), 1)])
        elif t.get("amenity") == "fountain":
            if fu is None or not fu.contains(Point(x, z)):
                pts_f.append((x, z))
        elif t.get("man_made") == "flagpole":
            us = 1 if t.get("country") == "US" or t.get("subject") == "United States" or \
                "united states" in str(t.get("flag:name", "")).lower() else 0
            res["flags"].append([round(x, 2), round(z, 2), us])
        elif t.get("amenity") == "drinking_water":
            pois.append((x, z, POI_KIND["water"]))
        elif t.get("amenity") == "bicycle_parking":
            racks.append((x, z))
        elif t.get("amenity") == "cafe":
            cafes.append((x, z))
        if "entrance" in t and t.get("entrance") not in ("no", "emergency", "service", "garage") and university:
            pois.append((x, z, POI_KIND["entrance"]))
    kept = []                                   # rows of jets mapped as separate nodes: one fountain
    for x, z in pts_f:
        if all((x - a) ** 2 + (z - b) ** 2 > 9.0 for a, b in kept):
            kept.append((x, z))
    res["fountains"] = [[round(x, 2), round(z, 2), 2.2, 0] for x, z in kept]
    for p in fountain_areas:
        for q in getattr(p, "geoms", [p]):
            c = q.centroid
            r = math.sqrt(q.area / math.pi)
            if r >= 1.0:
                res["fountains"].append([round(c.x, 2), round(c.y, 2), round(min(r, 12.0), 2), 1])
    pois += [(x, z, POI_KIND["cafe"]) for x, z in cafes] + [(x, z, POI_KIND["rack"]) for x, z in racks]

    # POIs: snapped to the nearest walk node (doors and counters are on the building edge)
    seen = set()
    res["pois"] = []
    for x, z, k in pois:
        s = nav.snap(x, z, 20.0 if k == POI_KIND["entrance"] else 15.0)
        if s is None or (round(s[0], 1), round(s[1], 1), k) in seen:
            continue
        seen.add((round(s[0], 1), round(s[1], 1), k))
        res["pois"].append([round(s[0], 2), round(s[1], 2), k])

    # campus size: the mapped university grounds around the zone origin, else the zone polygon
    campus = None
    if university:
        hit = [p for p in campus_polys if p.distance(Point(0, 0)) < 400.0]
        if hit:
            campus = unary_union(hit)
        elif zone.get("polygon"):
            pl = zone["polygon"]
            x, z = proj.fwd([p[0] for p in pl], [p[1] for p in pl])
            campus = Polygon(list(zip(x, z))).buffer(0)
    campus_ha = campus.area / 1e4 if campus is not None else 0.0
    life = {}
    if university:
        life["students"] = students_share(campus_ha)
        life["campus_ha"] = round(campus_ha, 1)
        # sparse OSM benches: fill along the mapped campus paths up to BENCH_TARGET_PER_HA
        have = [(b[0], b[1]) for b in res["benches"] + res["picnic"]]
        inside = sum(1 for x, z in have if campus is None or campus.contains(Point(x, z)))
        n_gen = int(min(BENCH_TARGET_PER_HA * campus_ha - inside, GEN_BENCH_PER_HA * campus_ha, CAP["benches_gen"]))
        res["benches_gen"] = gen_benches(nav.paths, nav.paths_w, campus, big, nav, have, n_gen, lawns=lawns,
                                         seed=sum(map(ord, zone_id))) if n_gen > 0 and nav.ok else []
        # a school flag where OSM maps no flagpole: beside the widest mapped path near the zone origin
        if not res["flags"] and nav.paths:
            res["flags_gen"] = []
            order = sorted(range(len(nav.paths)), key=lambda i: nav.paths[i].distance(Point(0, 0)) - nav.paths_w[i] * 8)
            for i in order[:60]:
                ln, w = nav.paths[i], nav.paths_w[i]
                p = ln.interpolate(0.5, normalized=True)
                q = ln.interpolate(min(ln.length, ln.project(p) + 1.0))
                dx, dz = q.x - p.x, q.y - p.y
                n = math.hypot(dx, dz) or 1.0
                for side in (1, -1):
                    x, z = p.x - dz / n * (w / 2 + 2.5) * side, p.y + dx / n * (w / 2 + 2.5) * side
                    if big(x, z, 2.0) or nav.walk_dist(x, z, 5.0) < 1.5 or nav.on_road(x, z, 2.0):
                        continue
                    if campus is not None and not campus.contains(Point(x, z)):
                        continue
                    if all(math.hypot(x - a, z - b) > 150 for a, b in res["flags_gen"]):
                        res["flags_gen"].append([round(x, 2), round(z, 2)])
                    break
                if len(res["flags_gen"]) >= 2:
                    break
    res["play"] = play_spots(play_areas, big, nav)
    if home:
        sub = suburb if suburb is not None else load_suburb_plan(zone_id)
        hxz = sub.get("home") if sub else None
        if hxz is None and zone.get("home"):
            hxz = xz(zone["home"][1], zone["home"][0])
        if sub and hxz is not None:
            s = suburb_points(sub["houses"], sub["driveways"], sub["pools"], hxz, sub["florida"], big, nav)
            res.update(s)
            res["play"] = keep_nearest(res["play"], 8, *hxz)
            for k in ("pois",):
                res[k] = keep_nearest(res[k], 96, *hxz)
        life["mail"] = 1
    res["life"] = life
    for k, cap in CAP.items():
        if k in res:
            res[k] = keep_nearest(res[k], cap)
    dst = out or os.path.join(zdir, "ambient.json")
    with open(dst, "w") as f:
        json.dump(res, f, separators=(",", ":"))
    log(f"{dst}: " + ", ".join(f"{len(v)} {k}" for k, v in res.items() if isinstance(v, list)) +
        (f", students {life.get('students')} ({campus_ha:.0f} ha)" if university else ""))
    return res


def all_zones():
    zs = sorted(p.name for p in Path(ROOT, "data", "zones").iterdir() if (p / "zone.json").exists())
    return zs


def home_zones():
    d = Path(ROOT, "data", "private", "zones")
    return sorted(p.name for p in d.iterdir() if (p / "zone.json").exists()) if d.exists() else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zones", nargs="*")
    ap.add_argument("--all", action="store_true", help="every public zone (Stanford + universities)")
    ap.add_argument("--homes", action="store_true", help="the private home zones (suburb life; runs the planner)")
    ap.add_argument("--out")
    a = ap.parse_args()
    zones = list(a.zones) + (all_zones() if a.all else []) + (home_zones() if a.homes else [])
    if not zones:
        ap.error("name a zone, or --all / --homes")
    bad = []
    for z in zones:
        try:
            build(z, out=a.out if len(zones) == 1 else None)
        except FileNotFoundError as e:
            print(f"{z}: skipped ({e})")
            bad.append(z)
    return 1 if bad and len(bad) == len(zones) else 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
