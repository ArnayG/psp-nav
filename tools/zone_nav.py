#!/usr/bin/env python3
"""Ambient-life navigation graph for a 3D zone: data/zones/<id>/nav.bin (docs/FORMATS.md 'nav.bin').

Walkers, joggers and dog walkers follow walk edges (mapped footways, paths, steps, pedestrian streets,
mapped sidewalks, and sidewalks derived 1.5 m beyond the kerb of roads that have none mapped); they cross
roads only on crossing edges (mapped crossings, highway=crossing nodes and every arm of a road junction).
Cyclists ride bike edges (cycleways, bicycle-designated paths and the road network) in the right-hand lane,
or the left-hand one in left-traffic countries; the runtime offsets them from the centre line by the lane
offset the header and the edge width give.

Standalone: it reads the cached OSM extract the zone was built from (the zone's `.osm-source` record:
an Overpass JSON, a .osm XML or a local .osm.pbf), the zone's chunks.pak colliders and height.bin, and cuts
every chain at water (tools/zone_water.nav_water: pools, ponds, rivers, fountain basins; bridges kept). Nothing
is fetched and the zone is not rebuilt. Home zones live under data/private and their nav.bin stays there.

  tools/.venv/bin/python tools/zone_nav.py stanford [u_mit ...] [--all] [--out FILE] [--preview PNG] [--osm EXTRACT]

Builder hook (one call, after the pack and height.bin are written): zone_nav.build(zone_id, zone_dir).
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
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import substring, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from zone_common import Proj  # noqa: E402

# ---------------------------------------------------------------- format (keep in sync with ambient.c)
MAGIC = b"PNNV"
VERSION = 1
Q = 8.0                       # node x/z quantum: 1/8 m (i16 covers +-4096 m)
HDR = struct.Struct("<4sHHIIII")        # magic, version, flags, nodes, chains, verts, 0     (24 B)
NODE = struct.Struct("<hhhBB")          # x_q8, z_q8, y_dm, flags, 0                       (8 B)
CHAIN = struct.Struct("<HHBBBB")        # a, b, verts, kind << 6 | flags, width_q4, 0       (8 B)
MAX_CHAIN_VERTS = 48                    # interior vertices per chain (i8 quarter-metre steps; ambnav.h NAV_MAX_PTS)
HF_LEFT_TRAFFIC = 1
KIND_WALK, KIND_BIKE, KIND_CROSS = 0, 1, 2
EF_PATH, EF_SIDEWALK, EF_DERIVED, EF_LAWN, EF_ONEWAY, EF_STEPS = 1, 2, 4, 8, 16, 32
NF_BENCH, NF_POI, NF_JUNCTION = 1, 2, 4
MAX_NODES = 65535

# ---------------------------------------------------------------- tags
ROAD_W = {   # full carriageway width (m) as tools/zone_style.ROAD_W paints it
    "motorway": 14, "trunk": 12, "primary": 11, "secondary": 10, "tertiary": 8,
    "primary_link": 7, "secondary_link": 7, "tertiary_link": 6, "motorway_link": 7, "trunk_link": 7,
    "residential": 7, "unclassified": 7, "living_street": 6, "service": 4.5, "road": 6,
    "pedestrian": 5, "footway": 2.4, "cycleway": 3.0, "path": 1.8, "steps": 2.4,
}
CAR_ROADS = {"motorway", "trunk", "primary", "secondary", "tertiary", "primary_link", "secondary_link",
             "tertiary_link", "motorway_link", "trunk_link", "residential", "unclassified", "living_street",
             "service", "road"}
SIDEWALK_ROADS = {"primary", "secondary", "tertiary", "residential", "unclassified", "living_street", "road"}
BIKE_ROADS = {"primary", "secondary", "tertiary", "tertiary_link", "residential", "unclassified",
              "living_street", "service", "road"}
WALK_KINDS = {"footway", "path", "pedestrian", "steps"}
MINOR_SERVICE = {"driveway", "parking_aisle", "drive-through", "emergency_access"}
SIDEWALK_OFFSET = 1.5         # derived sidewalk centre line beyond the kerb (m)
LEFT_TRAFFIC = {"GB", "IN", "IE", "JP", "AU", "NZ", "ZA", "HK", "SG", "MY", "TH", "ID", "KE", "PK", "BD",
                "LK", "NP", "JM", "TT", "BS", "BB", "MT", "CY", "MU", "UG", "TZ", "ZM", "ZW", "BW", "NA",
                "MO", "BN", "FJ", "GY", "SR", "MZ", "MW", "LS", "SZ"}
BIG_COLLIDER_M2 = 12.0        # colliders this large split edges; smaller props are dodged at runtime
OBSTACLE_PAD = 0.35


def num(v, default=None):
    try:
        return float(str(v).split(";")[0].replace("m", "").strip())
    except (TypeError, ValueError):
        return default


def excluded(t):
    return (t.get("tunnel") not in (None, "no") or t.get("indoor") == "yes" or t.get("area") == "yes"
            or t.get("level", "0").split(";")[0] not in ("0", "") and t.get("highway") in WALK_KINDS
            or t.get("access") in ("no",) or t.get("construction") or t.get("highway") == "construction")


def road_half_width(t):
    hw = t.get("highway")
    w = num(t.get("width"))
    if w is None and hw in CAR_ROADS:
        lanes = num(t.get("lanes"))
        if lanes:
            w = max(lanes, 1) * 3.2
    if w is None or not 1.0 <= w <= 40:
        w = ROAD_W.get(hw, 6)
    return w / 2.0


def left_traffic(country):
    return (country or "US").upper() in LEFT_TRAFFIC


def lane_offset(half_width):
    """Distance from a road's centre line to the cyclist's line (middle of the lane, kept off the kerb).
    The runtime applies it on the right of the travel direction, or on the left for left traffic."""
    return min(max(half_width * 0.5, 0.6), 2.5)


def lane_point(a, b, t, half_width, left):
    """Cyclist position at fraction t of the directed segment a->b (zone x/z; +x east, +z south)."""
    dx, dz = b[0] - a[0], b[1] - a[1]
    ln = math.hypot(dx, dz) or 1.0
    rx, rz = -dz / ln, dx / ln         # right of travel when looking down from +y (yaw clockwise)
    s = lane_offset(half_width) * (-1.0 if left else 1.0)
    return a[0] + dx * t + rx * s, a[1] + dz * t + rz * s


# ---------------------------------------------------------------- inputs
def zone_country(zone_id):
    try:
        import yaml
        doc = yaml.safe_load(open(os.path.join(HERE, "universities.yaml")))
        rows = doc.get("universities", doc) if isinstance(doc, dict) else doc
        for u in rows or []:
            if isinstance(u, dict) and (u.get("zone") == zone_id or "u_" + str(u.get("id")) == zone_id):
                return u.get("country", "US")
    except Exception:
        pass
    return "US"


def zone_dir(zone_id):
    pub = Path(ROOT, "data", "zones", zone_id)
    priv = Path(ROOT, "data", "private", "zones", zone_id)
    return priv if not pub.exists() and priv.exists() else pub


def read_osm(src, bbox):
    """-> ways [(tags, [(lat, lon), ...])], nodes [(tags, lat, lon)], lawns [(lon/lat Polygon)]"""
    ways, nodes, lawns = [], [], []
    lawn_tag = lambda t: (t.get("landuse") in ("grass", "meadow", "village_green", "recreation_ground")
                          or t.get("leisure") in ("park", "garden", "common") or t.get("natural") == "grassland")
    if src.endswith(".json"):
        raw = json.load(open(src))["elements"]
        for el in raw:
            t = el.get("tags") or {}
            if el["type"] == "way" and el.get("geometry") and t:
                pts = [(p["lat"], p["lon"]) for p in el["geometry"] if p]
                if len(pts) >= 2:
                    ways.append((t, pts))
                    if lawn_tag(t) and len(pts) >= 4 and pts[0] == pts[-1]:
                        lawns.append(Polygon([(lo, la) for la, lo in pts]).buffer(0))
            elif el["type"] == "node" and t:
                nodes.append((t, el["lat"], el["lon"]))
        side = src[:-5] + "_nodes.json"
        if os.path.exists(side):
            for el in json.load(open(side))["elements"]:
                if el["type"] == "node":
                    nodes.append((el.get("tags") or {}, el["lat"], el["lon"]))
    else:
        import osm_common
        osm = osm_common.load_osm(src, bbox=tuple(bbox) if bbox else None)
        for f in osm.lines:
            if f.tags.get("highway"):
                ways.append((f.tags, [(y, x) for x, y in f.geom.coords]))
        for f in osm.nodes:
            nodes.append((f.tags, f.geom.y, f.geom.x))
        for f in osm.areas:
            if lawn_tag(f.tags):
                lawns.append(f.geom)
    return ways, nodes, lawns


def read_colliders(pak):
    """Collider rings of every chunk of a chunks.pak (zone x/z), without decoding the meshes."""
    import pnfmt
    rings = []
    _, entries = pnfmt.read_chunk_pak(pak)
    for blob in entries.values():
        _, _, nc, off = pnfmt._chunk_subs(blob)
        for _ in range(nc):
            n, _top = struct.unpack_from("<Hh", blob, off)
            off += 4
            xz = struct.unpack_from("<%df" % (2 * n), blob, off)
            off += 8 * n
            if n >= 3:
                rings.append(list(zip(xz[0::2], xz[1::2])))
    return rings


class Height:
    def __init__(self, path, step):
        d = open(path, "rb").read()
        magic, ver, _, self.x0, self.z0, self.cell, self.nx, self.nz = struct.unpack_from("<4sHHfffII", d, 0)
        assert magic == b"PNHF"
        self.h = np.frombuffer(d, "<i2", self.nx * self.nz, 28).reshape(self.nz, self.nx) * 0.1
        self.step = max(1, int(step))

    def y(self, x, z):   # as phys_mesh_height (the drawn terrain), before the paint lift
        s, mnx, mnz = self.step, (self.nx - 1) // self.step + 1, (self.nz - 1) // self.step + 1
        mc = self.cell * s
        fx = min(max((x - self.x0) / mc, 0), mnx - 1.0001)
        fz = min(max((z - self.z0) / mc, 0), mnz - 1.0001)
        i, j = int(fx), int(fz)
        u, v = fx - i, fz - j
        H = lambda a, b: self.h[b * s, a * s]
        ha, hb, hc, hd = H(i, j), H(i + 1, j), H(i + 1, j + 1), H(i, j + 1)
        return ha + (hb - ha) * u + (hc - hb) * v if u >= v else ha + (hc - hd) * u + (hd - ha) * v


def zone_frame(zone, zdir, proj, margin=60.0):
    """Where the graph may go: the built chunks, within `margin` of the zone polygon (if it has one)."""
    import pnfmt
    cs = zone.get("chunk_size", 128)
    _, entries = pnfmt.read_chunk_pak(zdir / zone.get("pak", "chunks.pak"))
    boxes = [shapely.box((k0 - 32768) * cs, (k1 - 32768) * cs, (k0 - 32767) * cs, (k1 - 32767) * cs) for k0, k1, _ in entries]
    frame = unary_union(boxes)
    poly = zone.get("polygon")
    if poly and len(poly) >= 3:
        x, z = proj.fwd([p[0] for p in poly], [p[1] for p in poly])
        frame = frame.intersection(Polygon(list(zip(x, z))).buffer(margin))
    return frame


# ---------------------------------------------------------------- geometry steps (unit-tested)
def derive_sidewalks(roads, mapped_walk, offset=SIDEWALK_OFFSET, piece=20.0, cover_m=3.0):
    """Sidewalk centre lines for roads without mapped ones. `roads`: [(LineString, half_width, tags)].
    The lines are the boundary of the union of the roads buffered by half-width + offset (so they turn
    the corners of junctions), cut into ~`piece` m pieces; a piece is dropped where a mapped walkway runs
    along it (half its samples within `cover_m`) or where its road has sidewalk=no."""
    keep = [(ln, hw, t) for ln, hw, t in roads if t.get("highway") in SIDEWALK_ROADS]
    if not keep:
        return []
    zone = unary_union([ln.buffer(hw + offset, quad_segs=4) for ln, hw, _ in keep])
    edge = zone.boundary
    lines = list(edge.geoms) if hasattr(edge, "geoms") else [edge]
    mtree = shapely.STRtree(mapped_walk) if mapped_walk else None
    rtree = shapely.STRtree([r[0] for r in keep])
    out = []
    for ln in lines:
        L = ln.length
        if L < 4:
            continue
        k = max(1, int(round(L / piece)))
        for i in range(k):
            p = substring(ln, L * i / k, L * (i + 1) / k)
            if p.length < 0.5 or p.geom_type != "LineString":
                continue
            samples = [p.interpolate(f, normalized=True) for f in np.linspace(0.1, 0.9, 5)]
            if mtree is not None:
                cov = sum(1 for s in samples if mtree.query_nearest(s, max_distance=cover_m).size)
                if cov >= 3:
                    continue
            mid = p.interpolate(0.5, normalized=True)
            r = keep[int(rtree.nearest(mid))]
            if r[2].get("sidewalk") in ("no", "none"):
                continue
            out.append(p)
    return out


def split_by_obstacles(lines, obstacles, pad=OBSTACLE_PAD, min_len=1.0):
    """Cut every line where it comes within `pad` of an obstacle polygon; pieces shorter than `min_len`
    are dropped. -> list of (LineString, source index)."""
    if not obstacles:
        return [(ln, i) for i, ln in enumerate(lines)]
    tree = shapely.STRtree(obstacles)
    out = []
    for i, ln in enumerate(lines):
        hit = tree.query(ln.buffer(pad, quad_segs=2))
        hit = [obstacles[j] for j in hit if obstacles[j].distance(ln) < pad]
        if not hit:
            out.append((ln, i))
            continue
        rest = ln.difference(unary_union([h.buffer(pad, quad_segs=2) for h in hit]))
        for g in getattr(rest, "geoms", [rest]):
            if g.geom_type == "LineString" and g.length >= min_len:
                out.append((g, i))
    return out


def node_lines(lines):
    """Split lines at every mutual crossing (shapely noding). -> list of LineStrings."""
    if not lines:
        return []
    u = unary_union(lines)
    return [g for g in getattr(u, "geoms", [u]) if g.geom_type == "LineString" and g.length > 0.01]


def connectors(lines, reach=2.5):
    """Short links from loose line ends to a nearby line they stop short of (sketchy mapping),
    overshooting by 5 cm so noding joins them."""
    if not lines:
        return []
    tree = shapely.STRtree(lines)
    ends = {}
    for ln in lines:
        for c in (ln.coords[0], ln.coords[-1]):
            k = (round(c[0], 1), round(c[1], 1))
            ends[k] = ends.get(k, 0) + 1
    out = []
    for i, ln in enumerate(lines):
        for c in (ln.coords[0], ln.coords[-1]):
            if ends[(round(c[0], 1), round(c[1], 1))] > 1:
                continue
            p = Point(c)
            best, bd = None, reach
            for j in tree.query(p.buffer(reach)):
                if j == i:
                    continue
                d = lines[j].distance(p)
                if 0.05 < d < bd:
                    best, bd = j, d
            if best is None:
                continue
            q = lines[best].interpolate(lines[best].project(p))
            dx, dz = q.x - c[0], q.y - c[1]
            dl = math.hypot(dx, dz)
            out.append(LineString([c, (q.x + dx / dl * 0.05, q.y + dz / dl * 0.05)]))
    return out


def perpendicular(ln, d, half):
    """Line across `ln` at distance d along it, reaching `half` m to each side."""
    d = min(max(d, 0.0), ln.length)
    p = ln.interpolate(d)
    a, b = ln.interpolate(max(d - 1.0, 0)), ln.interpolate(min(d + 1.0, ln.length))
    dx, dz = b.x - a.x, b.y - a.y
    l = math.hypot(dx, dz) or 1.0
    nx, nz = -dz / l, dx / l
    return LineString([(p.x - nx * half, p.y - nz * half), (p.x + nx * half, p.y + nz * half)])


# ---------------------------------------------------------------- graph
class Graph:
    def __init__(self):
        self.key, self.xz, self.edges = {}, [], {}

    def node(self, x, z):
        k = (int(round(x * Q)), int(round(z * Q)))
        i = self.key.get(k)
        if i is None:
            i = self.key[k] = len(self.xz)
            self.xz.append((k[0] / Q, k[1] / Q))
        return i

    def add_line(self, ln, kind, flags, width_m, simplify=0.35):
        ln = ln.simplify(simplify) if ln.length > 2 * simplify else ln
        cs = list(ln.coords)
        ids = [self.node(x, z) for x, z in cs]
        for a, b in zip(ids, ids[1:]):
            if a == b:
                continue
            k = (min(a, b), max(a, b), kind)
            old = self.edges.get(k)
            self.edges[k] = (a, b, width_m, flags) if old is None else (old[0], old[1], max(width_m, old[2]), old[3] | flags)

    def edge_list(self):
        return [(a, b, kind, w, f) for (_, _, kind), (a, b, w, f) in self.edges.items()]


def merge_close(edges, xz, r=0.75):
    """Collapse nodes closer than r (noding leaves slivers where lines cross at shallow angles)."""
    parent = {}

    def find(i):
        while parent.setdefault(i, i) != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    used = sorted({e[0] for e in edges} | {e[1] for e in edges})
    cell = {}
    for i in used:
        cell.setdefault((int(xz[i][0] // r), int(xz[i][1] // r)), []).append(i)
    for (cx, cz), ids in cell.items():
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for j in cell.get((cx + dx, cz + dz), ()):
                    for i in ids:
                        if i < j and math.dist(xz[i], xz[j]) < r:
                            ri, rj = find(i), find(j)
                            if ri != rj:
                                parent[max(ri, rj)] = min(ri, rj)
    out = {}
    for a, b, kind, w, f in edges:
        a, b = find(a), find(b)
        if a == b:
            continue
        k = (min(a, b), max(a, b), kind)
        old = out.get(k)
        if old is None:
            out[k] = (a, b, kind, w, f)
        else:
            ow = old[4] & f & EF_ONEWAY if old[0] == a else 0
            out[k] = (old[0], old[1], kind, max(w, old[3]), ((old[4] | f) & ~EF_ONEWAY) | ow)
    return list(out.values())


def prune(edges, xz, min_comp_m=120.0, frac=0.02):
    """Drop dangling crossings and tiny stubs, then small components (per mode: walk+crossing, bike)."""
    edges = list(edges)
    length = lambda e: math.dist(xz[e[0]], xz[e[1]])
    for _ in range(50):
        deg = {}
        for a, b, kind, *_ in edges:
            m = kind == KIND_BIKE
            deg[(a, m)] = deg.get((a, m), 0) + 1
            deg[(b, m)] = deg.get((b, m), 0) + 1
        keep = []
        for e in edges:
            a, b, kind = e[0], e[1], e[2]
            m = kind == KIND_BIKE
            loose = deg[(a, m)] == 1 or deg[(b, m)] == 1
            if loose and (kind == KIND_CROSS or length(e) < 0.6):
                continue
            keep.append(e)
        if len(keep) == len(edges):
            break
        edges = keep
    out = []
    for mode in (False, True):
        sub = [e for e in edges if (e[2] == KIND_BIKE) == mode]
        parent = {}

        def find(i):
            while parent.setdefault(i, i) != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for a, b, *_ in sub:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
        tot = {}
        for e in sub:
            r = find(e[0])
            tot[r] = tot.get(r, 0) + length(e)
        if not tot:
            continue
        big = max(tot.values())
        lim = max(min_comp_m, frac * big)
        out += [e for e in sub if tot[find(e[0])] >= lim]
    return out


def chains(edges, xz, nflags, max_verts=MAX_CHAIN_VERTS):
    """Merge runs of degree-2 nodes with the same kind, flags and width (and a consistent oneway direction)
    into polylines between nodes. -> [(a, b, [interior (x, z)], kind, flags, width_m)]"""
    adj = {}
    for i, e in enumerate(edges):       # walk + crossing and bike chain separately (shared nodes are fine)
        m = e[2] == KIND_BIKE
        adj.setdefault((e[0], m), []).append(i)
        adj.setdefault((e[1], m), []).append(i)
    key = lambda e: (e[2], e[4] & ~(EF_LAWN | EF_DERIVED), int(round(e[3])))   # lawn/derived and small width changes merge

    def through(v, m):
        es = adj[(v, m)]
        if len(es) != 2 or nflags.get(v, 0):
            return False
        e1, e2 = edges[es[0]], edges[es[1]]
        if key(e1) != key(e2):
            return False
        if e1[4] & EF_ONEWAY and (e1[1] == v) != (e2[0] == v):
            return False
        return True
    seen, out = set(), []

    def walk(s, ei):
        m = edges[ei][2] == KIND_BIKE
        pts, cur, run = [s], s, []
        while True:
            seen.add(ei)
            e = edges[ei]
            run.append(e)
            nxt = e[1] if e[0] == cur else e[0]
            pts.append(nxt)
            if not through(nxt, m) or nxt == s:
                break
            cand = [j for j in adj[(nxt, m)] if j != ei]
            if not cand or cand[0] in seen:
                break
            cur, ei = nxt, cand[0]
        e0 = run[0]
        if e0[4] & EF_ONEWAY and e0[0] != pts[0]:
            pts.reverse()
        fl = e0[4]
        for e in run:
            fl |= e[4] & (EF_LAWN | EF_DERIVED)
        e0 = (e0[0], e0[1], e0[2], max(e[3] for e in run), fl)
        # split into chains of <= max_verts interior points (the cut points become nodes)
        while len(pts) > 1:
            piece, pts = pts[:max_verts + 2], pts[max_verts + 1:]
            out.append((piece[0], piece[-1], piece[1:-1], e0[2], e0[4], e0[3]))
            if len(pts) == 1:
                break
    for v, m in adj:
        if not through(v, m):
            for ei in adj[(v, m)]:
                if ei not in seen:
                    walk(v, ei)
    for ei in range(len(edges)):          # loops without a breakpoint
        if ei not in seen:
            walk(edges[ei][0], ei)
    return out


def _deltas(p0, pts, p1):
    """Interior vertices as i8 quarter-metre steps from p0 (long steps get extra vertices; the last step
    to p1 is implicit, so it is subdivided too)."""
    out, cur = [], (round(p0[0] * Q) / Q, round(p0[1] * Q) / Q)
    tgts = list(pts) + [p1]
    for i, tgt in enumerate(tgts):
        last = i == len(tgts) - 1
        while True:
            dx, dz = tgt[0] - cur[0], tgt[1] - cur[1]
            n = int(math.ceil(max(abs(dx), abs(dz)) / 31.0))
            if n <= 1:
                break
            qx, qz = int(round(dx / n * 4)), int(round(dz / n * 4))
            out.append((qx, qz))
            cur = (cur[0] + qx / 4.0, cur[1] + qz / 4.0)
        if last:
            break
        qx, qz = int(round(dx * 4)), int(round(dz * 4))
        out.append((qx, qz))
        cur = (cur[0] + qx / 4.0, cur[1] + qz / 4.0)
    return out


def write_nav(path, xz, ys, nflags, edges, left, yfun=None):
    """Chains -> nav.bin. A chain whose (subdivided) polyline has more than MAX_CHAIN_VERTS interior points
    is cut, the cut points becoming new nodes (their height from `yfun`)."""
    xz, ys = list(xz), dict(ys)
    pieces = []
    for a, b, pts, kind, f, w in chains(edges, xz, nflags):
        d = _deltas(xz[a], [xz[i] for i in pts], xz[b])
        while len(d) > MAX_CHAIN_VERTS:
            cx, cz = round(xz[a][0] * Q) / Q, round(xz[a][1] * Q) / Q
            for qx, qz in d[:MAX_CHAIN_VERTS + 1]:
                cx, cz = cx + qx / 4.0, cz + qz / 4.0
            m = len(xz)
            xz.append((cx, cz))
            ys[m] = yfun(cx, cz) if yfun else ys.get(a, 0.0)
            pieces.append((a, m, d[:MAX_CHAIN_VERTS], kind, f, w))
            a, d = m, d[MAX_CHAIN_VERTS + 1:]
        pieces.append((a, b, d, kind, f, w))
    lim = 32767 / Q        # i16 nodes: a zone wider than +-4 km (a 3-mile private zone) keeps its inner network
    pieces = [c for c in pieces if all(abs(v) < lim for v in (*xz[c[0]], *xz[c[1]]))]
    used = sorted({c[0] for c in pieces} | {c[1] for c in pieces},
                  key=lambda i: (int(xz[i][1] // 64), int(xz[i][0] // 64), xz[i][0]))
    if len(used) > MAX_NODES or len(pieces) > MAX_NODES:
        raise ValueError(f"nav graph has {len(used)} nodes / {len(pieces)} chains (> {MAX_NODES})")
    remap = {o: n for n, o in enumerate(used)}
    rows, verts = [], bytearray()
    nv = 0
    for a, b, d, kind, f, w in sorted(pieces, key=lambda c: (remap[c[0]], remap[c[1]])):
        rows.append(CHAIN.pack(remap[a], remap[b], len(d), (kind << 6) | (f & 63), max(1, min(255, int(round(w * 4)))), 0))
        for qx, qz in d:
            verts += struct.pack("<bb", qx, qz)
        nv += len(d)
    out = bytearray(HDR.pack(MAGIC, VERSION, HF_LEFT_TRAFFIC if left else 0, len(used), len(rows), nv, 0))
    for o in used:
        x, z = xz[o]
        y = max(-32768, min(32767, int(round(ys[o] * 10))))
        out += NODE.pack(int(round(x * Q)), int(round(z * Q)), y, nflags.get(o, 0), 0)
    for r in rows:
        out += r
    out += verts
    out += b"\0" * (-len(out) % 4)
    with open(path, "wb") as fh:
        fh.write(out)
    return len(used), len(rows), len(out)


def read_nav(path):
    """-> (header flags, nodes [(x, z, y, flags)], chains [(a, b, kind, flags, width_m, [(x, z), ... a..b])])"""
    d = open(path, "rb").read()
    magic, ver, flags, nn, nc, nv, _ = HDR.unpack_from(d, 0)
    assert magic == MAGIC and ver == VERSION
    nodes = []
    for i in range(nn):
        x, z, y, f, _ = NODE.unpack_from(d, HDR.size + i * NODE.size)
        nodes.append((x / Q, z / Q, y / 10.0, f))
    off = HDR.size + nn * NODE.size
    voff = off + nc * CHAIN.size
    out = []
    for i in range(nc):
        a, b, n, kf, w, _ = CHAIN.unpack_from(d, off + i * CHAIN.size)
        pts, cx, cz = [nodes[a][:2]], nodes[a][0], nodes[a][1]
        for k in range(n):
            qx, qz = struct.unpack_from("<bb", d, voff + 2 * k)
            cx, cz = cx + qx / 4.0, cz + qz / 4.0
            pts.append((cx, cz))
        voff += 2 * n
        pts.append(nodes[b][:2])
        out.append((a, b, kf >> 6, kf & 63, w / 4.0, pts))
    return flags, nodes, out


# ---------------------------------------------------------------- build
def build(zone_id, zdir=None, out=None, country=None, osm_src=None, log=print):
    zdir = Path(zdir or zone_dir(zone_id))
    zone = json.load(open(zdir / "zone.json"))
    proj = Proj(*zone["origin"])
    rec = zdir / ".osm-source"
    if osm_src is None:
        if not rec.exists():
            raise FileNotFoundError(f"{zone_id}: no .osm-source record in {zdir}")
        r = json.load(open(rec))
        osm_src, bbox = r["path"], r.get("bbox")
    else:
        bbox = None
    if not os.path.exists(osm_src):
        raise FileNotFoundError(f"{zone_id}: cached OSM extract {osm_src} is missing")
    country = country or zone.get("country") or zone_country(zone_id)
    left = left_traffic(country)
    ways, nodes, lawns = read_osm(osm_src, bbox)

    def xz_line(pts):
        x, z = proj.fwd([p[0] for p in pts], [p[1] for p in pts])
        return LineString(list(zip(np.asarray(x, float), np.asarray(z, float))))

    def xz_pt(lat, lon):
        x, z = proj.fwd(lat, lon)
        return float(x), float(z)

    frame = zone_frame(zone, zdir, proj)
    roads, walks, bikes, crossings_mapped = [], [], [], []
    for t, pts in ways:
        hw = t.get("highway")
        if not hw or excluded(t):
            continue
        ln = xz_line(pts)
        if not ln.is_valid or ln.length < 0.5 or not frame.intersects(ln):
            continue
        ln = ln.intersection(frame)
        if ln.geom_type != "LineString":
            ln = max(getattr(ln, "geoms", [ln]), key=lambda g: g.length, default=None)
            if ln is None or ln.geom_type != "LineString":
                continue
        if hw in CAR_ROADS:
            half = road_half_width(t)
            minor = hw == "service" and t.get("service") in MINOR_SERVICE
            roads.append((ln, half, t, minor))
            if hw in BIKE_ROADS and t.get("bicycle") != "no" and not minor and t.get("access") != "private":
                ow = t.get("oneway") in ("yes", "1", "-1") and t.get("oneway:bicycle") != "no"
                if t.get("oneway") == "-1":
                    ln = LineString(list(ln.coords)[::-1])
                bikes.append((ln, 2 * half, EF_ONEWAY if ow else 0))
        elif hw in WALK_KINDS or hw == "cycleway":
            w = num(t.get("width")) or ROAD_W.get(hw, 2.0)
            w = min(max(w, 1.0), 8.0)
            if t.get("footway") == "crossing" or t.get("cycleway") == "crossing" or t.get("path") == "crossing":
                crossings_mapped.append(ln)
                continue
            if hw != "cycleway" or (t.get("foot") in ("yes", "designated") or t.get("segregated") is not None):
                f = EF_SIDEWALK if t.get("footway") == "sidewalk" or t.get("path") == "sidewalk" else EF_PATH
                if hw == "steps":
                    f |= EF_STEPS
                walks.append((ln, f, min(w, 4.0)))
            if hw == "cycleway" or (t.get("bicycle") in ("designated", "yes") and hw != "steps"):
                bikes.append((ln, max(w, 2.0), 0))

    # obstacles: big colliders of the built pack (buildings with their passages cut, landmarks, sheds)
    rings = read_colliders(zdir / zone.get("pak", "chunks.pak"))
    obst = []
    for r in rings:
        p = Polygon(r)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty and p.area >= BIG_COLLIDER_M2:
            obst.append(p)
    # ... and water (tools/zone_water.py: pools, ponds, rivers, fountain basins), with the bridges cut out
    try:
        import zone_water
        wet = zone_water.nav_water(zone_id, zdir, osm_src)
    except Exception as ex:                  # nav still builds without it
        log(f"{zone_id}: nav: water obstacles unavailable ({type(ex).__name__}: {ex})")
        wet = []
    obst += wet
    hts = Height(zdir / zone.get("height", "height.bin"), 1)
    hts.step = max(1, int(round(zone.get("terrain_mesh_m", 8) / hts.cell)))
    lift = zone.get("paint_lift_m", 0.15)

    car = [(ln, hw, t) for ln, hw, t, minor in roads if not minor]
    mapped = [w[0] for w in walks]
    derived = derive_sidewalks(car, mapped)
    # crossings: mapped ways, highway=crossing nodes, and every arm of a road junction
    xing = list(crossings_mapped)
    xnodes = [Point(xz_pt(la, lo)) for t, la, lo in nodes if t.get("highway") == "crossing"
              or t.get("railway") == "crossing"]
    sw_roads = [(ln, hw, t) for ln, hw, t in car if t.get("highway") in SIDEWALK_ROADS]
    if sw_roads:
        rtree = shapely.STRtree([r[0] for r in sw_roads])
        for p in xnodes:
            j = int(rtree.nearest(p))
            ln, hw, _ = sw_roads[j]
            if ln.distance(p) < 1.0:
                xing.append(perpendicular(ln, ln.project(p), hw + SIDEWALK_OFFSET + 1.2))
        ends = {}
        for j, (ln, hw, _) in enumerate(sw_roads):
            for k, c in ((0, ln.coords[0]), (1, ln.coords[-1])):
                ends.setdefault((round(c[0], 1), round(c[1], 1)), []).append((j, k))
            # junctions in the middle of a way (another way ends on it)
        for ln, hw, _ in sw_roads:
            for c in list(ln.coords)[1:-1]:
                key = (round(c[0], 1), round(c[1], 1))
                if key in ends:
                    ends[key].append((-1, 0))
        xtree = shapely.STRtree(xing) if xing else None
        for key, arms in ends.items():
            if len(arms) < 2 or (len(arms) == 2 and all(a[0] >= 0 for a in arms)):
                continue   # a plain continuation of a road (two ways meeting end to end)
            others = max((sw_roads[j][1] for j, _ in arms if j >= 0), default=4.0)
            # two crossings per junction (across its two narrowest arms) keep every corner reachable
            for j, k in sorted((a for a in arms if a[0] >= 0), key=lambda a: sw_roads[a[0]][1])[:2]:
                ln, hw, _ = sw_roads[j]
                d = others + SIDEWALK_OFFSET + 1.5
                if ln.length < d + 2:
                    continue
                at = d if k == 0 else ln.length - d
                cl = perpendicular(ln, at, hw + SIDEWALK_OFFSET + 1.2)
                if xtree is not None and xtree.query_nearest(cl.centroid, max_distance=6.0).size:
                    continue
                xing.append(cl)

    # walk network: mapped + derived + crossings, joined and noded, then cut at buildings
    srcs = [(ln, KIND_WALK, f, w) for ln, f, w in walks]
    srcs += [(ln, KIND_WALK, EF_SIDEWALK | EF_DERIVED, 2.0) for ln in derived]
    srcs += [(ln, KIND_CROSS, 0, 3.0) for ln in xing]
    base = [s[0] for s in srcs]
    links = connectors(base)
    srcs += [(ln, KIND_WALK, EF_PATH, 1.5) for ln in links]
    stree = shapely.STRtree([s[0] for s in srcs])
    cars = [(ln, hw) for ln, hw, t, minor in roads if not minor]
    ctree = shapely.STRtree([c[0] for c in cars]) if cars else None

    def on_carriage(piece):
        """Where a walkway crosses a road centre line: the part of it on that carriageway, else None."""
        if ctree is None:
            return None
        parts = []
        for j in ctree.query(piece):
            ln, hw = cars[int(j)]
            x = piece.intersection(ln)
            if x.is_empty:
                continue
            parts.append(x.buffer(hw + 0.3, quad_segs=2).intersection(ln.buffer(hw, quad_segs=2)))
        return unary_union(parts) if parts else None
    lawn_xz = []
    for g in lawns:
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon" and p.exterior is not None:
                x, z = proj.fwd([c[1] for c in p.exterior.coords], [c[0] for c in p.exterior.coords])
                lawn_xz.append(LineString(list(zip(x, z))))
    ltree = shapely.STRtree(lawn_xz) if lawn_xz else None
    walk_pieces = []
    for piece in node_lines([s[0] for s in srcs]):
        mid = piece.interpolate(0.5, normalized=True)
        src = srcs[int(stree.nearest(mid))]
        kind, f, w = src[1], src[2], src[3]
        carriage = on_carriage(piece) if kind == KIND_WALK else None
        if carriage is not None and piece.intersects(carriage):
            # a walkway drawn across a road is a crossing where it is on the carriageway
            inside = piece.intersection(carriage)
            for g in getattr(inside, "geoms", [inside]):
                if g.geom_type == "LineString" and g.length > 0.3:
                    walk_pieces.append((g, KIND_CROSS, 0, 3.0))
            piece = piece.difference(carriage)
            for g in getattr(piece, "geoms", [piece]):
                if g.geom_type == "LineString" and g.length > 0.05:
                    walk_pieces.append((g, kind, f, w))
            continue
        walk_pieces.append((piece, kind, f, w))
    # re-node (the carriage cut added split points) and cut at the obstacles
    cut = split_by_obstacles([p[0] for p in walk_pieces], obst)
    G = Graph()
    for ln, i in cut:
        _, kind, f, w = walk_pieces[i]
        if kind == KIND_WALK and ltree is not None:
            mid = ln.interpolate(0.5, normalized=True)
            if ltree.query_nearest(mid, max_distance=4.0).size:
                f |= EF_LAWN
        G.add_line(ln, kind, f, w)
    # bike network: noded, cut where the lane line would come near a building
    bsrc = bikes
    btree = shapely.STRtree([b[0] for b in bsrc]) if bsrc else None
    bpieces = []
    for piece in node_lines([b[0] for b in bsrc]):
        mid = piece.interpolate(0.5, normalized=True)
        ln0, w, f = bsrc[int(btree.nearest(mid))]
        if f & EF_ONEWAY:
            s0, s1 = ln0.project(Point(piece.coords[0])), ln0.project(Point(piece.coords[-1]))
            if s1 < s0:
                piece = LineString(list(piece.coords)[::-1])
        bpieces.append((piece, w, f))
    bcut = []
    if bpieces:
        tree = shapely.STRtree(obst) if obst else None
        for piece, w, f in bpieces:
            pad = lane_offset(w / 2) + OBSTACLE_PAD
            if tree is not None:
                hit = [obst[j] for j in tree.query(piece.buffer(pad, quad_segs=2)) if obst[j].distance(piece) < pad]
                if hit:
                    rest = piece.difference(unary_union([h.buffer(pad, quad_segs=2) for h in hit]))
                    for g in getattr(rest, "geoms", [rest]):
                        if g.geom_type == "LineString" and g.length >= 1.0:
                            bcut.append((g, w, f))
                    continue
            bcut.append((piece, w, f))
    for ln, w, f in bcut:
        add_bike(G, ln, w, f)

    edges = prune(merge_close(G.edge_list(), G.xz), G.xz)
    # node flags: benches / POIs near walk nodes, bike junctions
    nflags = {}
    used_walk = sorted({e[0] for e in edges if e[2] != KIND_BIKE} | {e[1] for e in edges if e[2] != KIND_BIKE})
    if used_walk:
        pts = shapely.points([G.xz[i] for i in used_walk])
        ntree = shapely.STRtree(pts)
        for t, la, lo in nodes:
            fl = NF_BENCH if t.get("amenity") == "bench" or t.get("leisure") == "picnic_table" else \
                NF_POI if t.get("amenity") in ("fountain", "drinking_water", "clock") or t.get("tourism") == "artwork" \
                or t.get("man_made") == "flagpole" else 0
            if not fl:
                continue
            p = Point(xz_pt(la, lo))
            j = ntree.query_nearest(p, max_distance=6.0 if fl == NF_BENCH else 10.0)
            if j.size:
                k = used_walk[int(j[0])]
                nflags[k] = nflags.get(k, 0) | fl
    bdeg = {}
    for a, b, kind, *_ in edges:
        if kind == KIND_BIKE:
            bdeg[a] = bdeg.get(a, 0) + 1
            bdeg[b] = bdeg.get(b, 0) + 1
    for k, d in bdeg.items():
        if d >= 3:
            nflags[k] = nflags.get(k, 0) | NF_JUNCTION
    ys = {i: float(hts.y(*G.xz[i])) + lift for i in {e[0] for e in edges} | {e[1] for e in edges}}
    dst = out or str(zdir / "nav.bin")
    nn, ne, size = write_nav(dst, G.xz, ys, nflags, edges, left, lambda x, z: float(hts.y(x, z)) + lift)
    kinds = [sum(1 for e in edges if e[2] == k) for k in (KIND_WALK, KIND_BIKE, KIND_CROSS)]
    log(f"{zone_id}: {dst}: {nn} nodes, {ne} edges (walk {kinds[0]}, bike {kinds[1]}, crossing {kinds[2]}; "
        f"{len(derived)} derived sidewalk pieces), {size / 1024:.1f} KB, {country} {'left' if left else 'right'} traffic")
    return {"nodes": nn, "edges": ne, "bytes": size, "walk": kinds[0], "bike": kinds[1], "crossing": kinds[2],
            "left": left, "path": dst}


def add_bike(G, ln, width, flags, simplify=0.5):
    """Bike edge chain a->b along the (directed) centre line; oneway keeps the stored direction."""
    ln = ln.simplify(simplify) if ln.length > 2 * simplify else ln
    ids = [G.node(x, z) for x, z in ln.coords]
    for a, b in zip(ids, ids[1:]):
        if a == b:
            continue
        k = (min(a, b), max(a, b), KIND_BIKE)
        old = G.edges.get(k)
        if old is not None:
            if old[0] != a and old[3] & EF_ONEWAY and flags & EF_ONEWAY:
                G.edges[k] = (old[0], old[1], max(old[2], width), old[3] & ~EF_ONEWAY)   # both ways
            elif not flags & EF_ONEWAY:
                G.edges[k] = (old[0], old[1], max(old[2], width), old[3] & ~EF_ONEWAY)
            continue
        G.edges[k] = (a, b, width, flags)


def preview(path, png, zone_id, window=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    flags, nodes, ch = read_nav(path)
    fig, ax = plt.subplots(figsize=(14, 14), dpi=110)
    col = {KIND_WALK: "#2f8f4a", KIND_BIKE: "#c0392b", KIND_CROSS: "#f39c12"}
    for a, b, kind, f, w, pts in ch:
        xs, zs = [p[0] for p in pts], [p[1] for p in pts]
        ax.plot(xs, zs, color=col[kind], lw=0.6 if kind != KIND_CROSS else 1.4, ls=":" if f & EF_DERIVED else "-")
    if window:
        x0, z0, x1, z1 = window
        ax.set_xlim(x0, x1)
        ax.set_ylim(z0, z1)
    ax.set_aspect("equal")
    ax.invert_yaxis()
    ax.set_title(f"{zone_id} nav: walk (green, dotted = derived sidewalk), bike (red), crossing (orange)")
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
    return 1 if bad and len(zones) == 1 else 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
