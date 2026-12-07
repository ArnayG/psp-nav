#!/usr/bin/env python3
"""Build sim-GPS walking routes (GPX) that follow real OSM ways.

The sim GPS backend replays a GPX at walking speed and interpolates linearly between points, so every
point and every segment of the route must lie on a footway/road, or the dot cuts through buildings.
This tool routes between via points over the OSM way graph (cached OSM in tools/cache/) and writes the
polyline of OSM node positions, densified to <= 8 m spacing, as data/sim/<zone>.gpx (private zones from
private/regions.yaml: data/private/sim/<zone>.gpx).

Routes are closed loops (the last via point is the first), so the looping replay never teleports.

Usage:
    tools/.venv/bin/python tools/make_sim_route.py stanford            # built-in via points
    tools/.venv/bin/python tools/make_sim_route.py myhome              # loop around zone.json "home"
    tools/.venv/bin/python tools/make_sim_route.py --all               # every zone with cached OSM
    tools/.venv/bin/python tools/make_sim_route.py ZONE --osm FILE --via LAT,LON --via LAT,LON ...

OSM input: tools/cache/region_<region>.osm (Overpass XML) or tools/cache/osm_zone_<zone>.json
(Overpass JSON), whichever exists; --osm overrides. Pedestrian ways are preferred (footway, sidewalk,
path, pedestrian); big roads cost more so the route takes the sidewalk where one is mapped; motorways,
trunks, ramps, access=no and foot=no ways are never used. access=private roads are walkable (the homes
sit in private subdivisions). A zone without hand-picked via points gets an auto loop from its `home`:
targets ~320 m away at three bearings, picked among nodes reachable within ~700 m of walking, so a
gated subdivision with one exit stays a short neighbourhood walk instead of a 20 km detour.

Public helpers (used by tools/tests/test_sim_routes.py):
    load_ways(path) -> list[(tags, [(lat, lon), ...])]   highway ways from an OSM XML/JSON file
    read_gpx(path) -> [(lat, lon), ...]
    max_offset_m(points, ways) -> (max distance in m from any point to the nearest way, index)
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
CACHE = TOOLS / "cache"
SIM = REPO / "data" / "sim"
ZONES = REPO / "data" / "zones"
PRIVATE_SIM = REPO / "data" / "private" / "sim"
PRIVATE_ZONES = REPO / "data" / "private" / "zones"

# cost multiplier per highway class (lower = preferred). Missing = not walkable.
COST = {
    "footway": 0.8, "pedestrian": 0.8, "path": 0.9, "steps": 1.6, "living_street": 1.0,
    "residential": 1.15, "service": 1.2, "unclassified": 1.2, "track": 1.3, "cycleway": 1.3,
    "tertiary": 1.15, "tertiary_link": 1.3, "secondary": 1.25, "secondary_link": 1.4,
    "primary": 1.4, "primary_link": 1.6,
}
SIDEWALK_BONUS = 0.85            # footway=sidewalk / crossing: cheapest of all
MAX_STEP_M = 8.0                 # densify so the replay's straight segments stay on the way

# Built-in via points (lat, lon). The route visits them in order and returns to the first.
ROUTES = {
    "stanford": {
        "name": "Downtown Palo Alto - Palm Drive - Main Quad - Hoover Tower loop",
        "via": [
            (37.446234, -122.161296),   # University Ave at Emerson St
            (37.444273, -122.163236),   # University Ave at Alma St
            (37.4302, -122.1697),       # The Oval
            (37.4274, -122.1702),       # Main Quad courtyard
            (37.42752, -122.16700),     # Hoover Tower plaza
        ],
    },
}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- OSM loading
def _walkable(tags):
    h = tags.get("highway")
    if h not in COST:
        return False
    attached = tags.get("sidewalk") in ("both", "left", "right", "yes")   # sidewalk drawn as part of the road
    if tags.get("foot") in ("no", "private") and not attached:
        return False
    if tags.get("access") == "no" and tags.get("foot") not in ("yes", "designated", "permissive"):
        return False
    # access=private stays walkable: gated subdivisions (the homes) are private roads
    if tags.get("area") == "yes":
        return False
    return True


def load_osm_graph_source(path):
    """-> (nodes {id: (lat, lon)}, ways [(tags, [node ids])]) for every highway way."""
    path = Path(path)
    nodes, ways = {}, []
    if path.suffix == ".json":
        data = json.loads(path.read_text())
        for e in data.get("elements", []):
            if e["type"] == "node":
                nodes[e["id"]] = (e["lat"], e["lon"])
        for e in data.get("elements", []):
            if e["type"] == "way" and "highway" in e.get("tags", {}):
                ways.append((e["tags"], [n for n in e["nodes"] if n in nodes]))
    else:
        import osmium

        class H(osmium.SimpleHandler):
            def way(self, w):
                if "highway" not in w.tags:
                    return
                ids = []
                for n in w.nodes:
                    try:
                        nodes[n.ref] = (n.lat, n.lon)
                        ids.append(n.ref)
                    except osmium.InvalidLocationError:
                        pass
                ways.append(({t.k: t.v for t in w.tags}, ids))

        H().apply_file(str(path), locations=True)
    return nodes, ways


def load_ways(path):
    nodes, ways = load_osm_graph_source(path)
    return [(t, [nodes[i] for i in ids]) for t, ids in ways if len(ids) >= 2]


# ---------------------------------------------------------------- geometry
def _kx(lat):
    return 111320.0 * math.cos(math.radians(lat))


def dist_m(a, b):
    kx = _kx((a[0] + b[0]) / 2)
    return math.hypot((b[1] - a[1]) * kx, (b[0] - a[0]) * 110574.0)


def _seg_dist(p, a, b, kx):
    ax, ay = (a[1] - p[1]) * kx, (a[0] - p[0]) * 110574.0
    bx, by = (b[1] - p[1]) * kx, (b[0] - p[0]) * 110574.0
    ex, ey = bx - ax, by - ay
    l2 = ex * ex + ey * ey
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, -(ax * ex + ay * ey) / l2))
    return math.hypot(ax + ex * t, ay + ey * t)


def max_offset_m(points, ways, grid=0.002):
    """Largest distance (m) from any point to the nearest segment of `ways`, and its index."""
    cells = {}
    for _, coords in ways:
        for a, b in zip(coords, coords[1:]):
            for gy in range(int(min(a[0], b[0]) // grid), int(max(a[0], b[0]) // grid) + 1):
                for gx in range(int(min(a[1], b[1]) // grid), int(max(a[1], b[1]) // grid) + 1):
                    cells.setdefault((gy, gx), []).append((a, b))
    worst, wi = 0.0, -1
    for i, p in enumerate(points):
        kx = _kx(p[0])
        gy, gx = int(p[0] // grid), int(p[1] // grid)
        best = 1e9
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for a, b in cells.get((gy + dy, gx + dx), ()):
                    best = min(best, _seg_dist(p, a, b, kx))
        if best > worst:
            worst, wi = best, i
    return worst, wi


# ---------------------------------------------------------------- routing
class Graph:
    def __init__(self, nodes, ways):
        self.nodes = nodes
        self.adj = {}
        for tags, ids in ways:
            if not _walkable(tags):
                continue
            f = COST[tags["highway"]]
            if tags.get("sidewalk") in ("both", "left", "right", "yes"):
                f *= 0.9
            if tags.get("indoor") == "yes" or tags.get("tunnel") in ("building_passage", "yes") or tags.get("covered") == "yes":
                f *= 4.0                   # arcades/passages run under 3D building meshes: avoid them
            if tags.get("footway") in ("sidewalk", "crossing") or tags.get("highway") == "footway" and tags.get("footway") is None and "sidewalk" in tags.get("name", "").lower():
                f *= SIDEWALK_BONUS
            for a, b in zip(ids, ids[1:]):
                if a == b:
                    continue
                w = dist_m(nodes[a], nodes[b]) * f
                self.adj.setdefault(a, []).append((b, w))
                self.adj.setdefault(b, []).append((a, w))
        self._largest_component()

    def _largest_component(self):
        seen, best = set(), set()
        self.comp_of = {}
        for s in self.adj:
            if s in seen:
                continue
            comp, stack = {s}, [s]
            while stack:
                u = stack.pop()
                for v, _ in self.adj[u]:
                    if v not in comp:
                        comp.add(v)
                        stack.append(v)
            seen |= comp
            for n in comp:
                self.comp_of[n] = comp
            if len(comp) > len(best):
                best = comp
        self.main = best

    def snap(self, p, comp=None):
        best, bd = None, 1e18
        for n in (comp if comp is not None else self.main):
            d = dist_m(p, self.nodes[n])
            if d < bd:
                best, bd = n, d
        return best, bd

    def route(self, s, t):
        dist, prev, pq = {s: 0.0}, {}, [(0.0, s)]
        goal = self.nodes[t]
        while pq:
            d, u = heapq.heappop(pq)
            if u == t:
                break
            if d > dist.get(u, 1e18) + 1e-9:
                continue
            for v, w in self.adj[u]:
                nd = d + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if t not in dist:
            raise SystemExit("no path between via points")
        path = [t]
        while path[-1] != s:
            path.append(prev[path[-1]])
        _ = goal
        return path[::-1]


def build_route(graph, via):
    ids = []
    # the network the start point is on (a gated subdivision can be its own component), if it is a real one
    n0, _ = graph.snap(via[0], comp=graph.adj.keys())
    comp = graph.comp_of[n0] if len(graph.comp_of[n0]) >= 200 else graph.main
    for p in via:
        n, d = graph.snap(p, comp)
        if d > 60:
            log(f"  warning: a via point is {d:.0f} m from the nearest walkable way")
        ids.append(n)
    if len(set(ids)) == 1:
        start = ids[0]
        ids = [start, graph.adj[start][0][0], start]
    if ids[-1] != ids[0]:
        ids.append(ids[0])                 # close the loop
    path = []
    for a, b in zip(ids, ids[1:]):
        seg = graph.route(a, b)
        path += seg if not path else seg[1:]
    pts = [graph.nodes[n] for n in path]
    out = [pts[0]]                         # densify
    for a, b in zip(pts, pts[1:]):
        d = dist_m(a, b)
        k = max(1, int(math.ceil(d / MAX_STEP_M)))
        for i in range(1, k + 1):
            out.append((a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k))
    return out


def auto_loop_via(graph, home, radius=320.0):
    """A neighbourhood loop from `home`: out to points ~radius m away at three bearings and back."""
    # targets are real nodes reachable from the home along the network (a gated subdivision may have a
    # single exit, so straight-line targets can mean a 20 km detour): Dijkstra out to ~2.2*radius of
    # walking, keep nodes radius*0.4..1.4 away in a straight line
    n0, _ = graph.snap(home, comp=graph.adj.keys())
    if len(graph.comp_of[n0]) < 200:
        n0, _ = graph.snap(home)
    kx = _kx(home[0])
    limit = 2.2 * radius
    dist, pq = {n0: 0.0}, [(0.0, n0)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, 1e18) or d > limit:
            continue
        for v, w in graph.adj[u]:
            nd = d + dist_m(graph.nodes[u], graph.nodes[v])
            if nd < dist.get(v, 1e18):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    cand = []
    for n, walked in dist.items():
        if walked > limit:
            continue
        la, lo = graph.nodes[n]
        dy, dx = (la - home[0]) * 110574.0, (lo - home[1]) * kx
        d = math.hypot(dx, dy)
        if 0.4 * radius <= d <= 1.4 * radius:
            cand.append((math.degrees(math.atan2(dx, dy)) % 360.0, d, n, walked))
    via = [home]
    for brg in (20.0, 140.0, 260.0):
        if not cand:
            break
        def cost(c):
            db = abs((c[0] - brg + 180.0) % 360.0 - 180.0)
            return db * 2.0 + abs(c[1] - radius) * 0.2 + c[3] * 0.05
        best = min(cand, key=cost)
        via.append(graph.nodes[best[2]])
    return via


# ---------------------------------------------------------------- IO
def read_gpx(path):
    txt = Path(path).read_text()
    return [(float(a), float(b)) for a, b in re.findall(r'<trkpt lat="([-\d.]+)" lon="([-\d.]+)"', txt)]


def write_gpx(path, name, pts):
    total = sum(dist_m(a, b) for a, b in zip(pts, pts[1:]))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="psp-nav tools/make_sim_route.py" xmlns="http://www.topografix.com/GPX/1/1">',
             f" <metadata><name>{name}</name><desc>Routed along OpenStreetMap ways (ODbL), closed loop, "
             f"{total:.0f} m, {len(pts)} points. Replayed by the sim GPS backend at walking speed.</desc></metadata>",
             " <trk><name>sim</name><trkseg>"]
    lines += [f'  <trkpt lat="{la:.7f}" lon="{lo:.7f}"></trkpt>' for la, lo in pts]
    lines += [" </trkseg></trk>", "</gpx>", ""]
    Path(path).write_text("\n".join(lines))
    return total


def _cfg_zones():
    try:
        import osm_common   # tools/regions.yaml + the private overlay
        return osm_common.load_config().get("zones") or {}
    except Exception:
        return {}


def zone_is_private(zone):
    return (PRIVATE_ZONES / zone / "zone.json").exists() or bool((_cfg_zones().get(zone) or {}).get("_private"))


def zone_meta(zone):
    """zone.json if the zone is built (public or private), else its regions.yaml entry (home/region/origin)."""
    for d in (PRIVATE_ZONES, ZONES):
        p = d / zone / "zone.json"
        if p.exists():
            return json.loads(p.read_text())
    return _cfg_zones().get(zone) or {}


def zone_ids():
    ids = {p.name for d in (ZONES, PRIVATE_ZONES) if d.exists() for p in d.iterdir() if (p / "zone.json").exists()}
    ids |= set(_cfg_zones().keys())
    return sorted(ids)


def find_osm(zone, meta):
    cands = []
    if meta.get("region"):
        cands += [CACHE / f"region_{meta['region']}.osm", CACHE / f"region_{meta['region']}.json",
                  CACHE / f"region_{meta['region']}.osm.pbf"]
    cands += [CACHE / f"osm_zone_{zone}.json", CACHE / f"osm_zone_{zone}.osm.pbf", CACHE / f"region_{zone}.osm",
              CACHE / f"region_{zone}.osm.pbf", CACHE / f"zone_{zone}.osm", CACHE / f"osm_zone_{zone}.osm"]
    if zone == "stanford":
        cands.insert(0, CACHE / "region_paloalto.osm")
    for c in cands:
        if c.exists():
            return c
    return None


def make(zone, osm=None, via=None, out=None, *, meta=None, radius=320):
    generated = meta is not None
    if meta is None:
        meta = zone_meta(zone)
    src = Path(osm) if osm else find_osm(zone, meta)
    if not src:
        log(f"{zone}: no cached OSM in tools/cache, skipping")
        return None
    log(f"{zone}: loading {src.name}")
    nodes, ways = load_osm_graph_source(src)
    g = Graph(nodes, ways)
    if not g.adj:
        raise ValueError("OSM extract has no walkable roads or paths")
    log(f"  graph: {len(g.adj)} nodes, main component {len(g.main)}")
    route = {} if generated else ROUTES.get(zone, {})
    name = route.get("name", f"{meta.get('name', zone)} neighbourhood loop")
    if via:
        pts_via = via
    elif route:
        pts_via = route["via"]
    elif meta.get("home"):
        pts_via = auto_loop_via(g, tuple(meta["home"]), radius)
    else:
        o = meta.get("origin")
        if not o:
            log(f"{zone}: no via points, no home and no origin")
            return None
        pts_via = auto_loop_via(g, tuple(o), radius)
    pts = build_route(g, pts_via)
    out = Path(out) if out else (PRIVATE_SIM if zone_is_private(zone) else SIM) / f"{zone}.gpx"
    out.parent.mkdir(parents=True, exist_ok=True)
    total = write_gpx(out, name, pts)
    worst, wi = max_offset_m(pts, [(t, [nodes[i] for i in ids]) for t, ids in ways if len(ids) >= 2])
    log(f"  wrote {out.relative_to(REPO) if out.is_relative_to(REPO) else out}: {len(pts)} points, {total:.0f} m "
        f"({total / 1.4 / 60:.1f} min at 1.4 m/s), max offset from a way {worst:.2f} m")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zone", nargs="?")
    ap.add_argument("--all", action="store_true", help="every zone in data/zones with cached OSM")
    ap.add_argument("--osm")
    ap.add_argument("--via", action="append", help="LAT,LON (repeatable); the loop returns to the first")
    ap.add_argument("--out")
    a = ap.parse_args()
    via = [tuple(float(v) for v in s.split(",")) for s in a.via] if a.via else None
    if a.all:
        for z in zone_ids():
            make(z)
    elif a.zone:
        make(a.zone, a.osm, via, a.out)
    else:
        ap.error("give a zone id or --all")


if __name__ == "__main__":
    main()
