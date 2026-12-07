#!/usr/bin/env python3
"""Ambient-life points for a 3D zone: data/zones/<id>/ambient.json (docs/ART.md section 6).

Reads only the cached Overpass files (tools/cache/osm_zone_<id>.json and osm_zone_<id>_nodes.json, written
by zone_osm.load / load_nodes); nothing is fetched. The game (src/world3d/ambient.c) uses the file, when
present, to seat students on the real benches and picnic tables, put moving water on fountains and wave
flags on flagpoles. Without it the zone still gets walkers, birds and squirrels from the ground paint.

  { "format": 1,
    "benches":   [[x, z, yaw_deg], ...],     // amenity=bench nodes; yaw as tools/zone_props.py bakes it
    "picnic":    [[x, z, yaw_deg], ...],     // leisure=picnic_table nodes
    "fountains": [[x, z, r, kind], ...],     // kind 0 = generic basin (zone_props), 1 = mapped area
    "flags":     [[x, z, kind], ...] }       // man_made=flagpole; kind 1 = United States, 0 = plain

Positions are zone metres (FORMATS.md 'Coordinates'). Data © OpenStreetMap contributors, ODbL.
Usage: tools/zone_ambient.py stanford [--out data/zones/stanford/ambient.json]"""
import argparse
import json
import math
import os
import sys

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from zone_common import Proj  # noqa: E402

PATH_KINDS = ("footway", "pedestrian", "path", "cycleway")   # as zone_props.PATH_KINDS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zone")
    ap.add_argument("--out")
    a = ap.parse_args()
    zdir = os.path.join(ROOT, "data", "zones", a.zone)
    zone = json.load(open(os.path.join(zdir, "zone.json")))
    proj = Proj(*zone["origin"])
    raw_p = os.path.join(HERE, "cache", f"osm_zone_{a.zone}.json")
    nodes_p = os.path.join(HERE, "cache", f"osm_zone_{a.zone}_nodes.json")
    if not os.path.exists(raw_p):
        sys.exit(f"no Overpass cache for {a.zone} ({raw_p}); build the zone first")
    raw = json.load(open(raw_p))["elements"]
    nodes = json.load(open(nodes_p))["elements"] if os.path.exists(nodes_p) else []

    def xz(lat, lon):
        x, z = proj.fwd(lat, lon)
        return float(x), float(z)

    paths, fountain_areas, buildings = [], [], []
    for el in raw:
        t, g = el.get("tags", {}), el.get("geometry")
        if el["type"] != "way" or not g or not t:
            continue
        pts = [xz(p["lat"], p["lon"]) for p in g if p]
        if len(pts) < 2:
            continue
        if t.get("highway") in PATH_KINDS and t.get("footway") != "crossing" and not t.get("tunnel") \
                and t.get("indoor") != "yes" and t.get("area") != "yes":
            ln = LineString(pts)
            if ln.length > 1.0:
                paths.append(ln)
        elif t.get("amenity") == "fountain" and len(pts) >= 4:
            fountain_areas.append(Polygon(pts).buffer(0))
        elif "building" in t and len(pts) >= 4:
            buildings.append(Polygon(pts).buffer(0))
    tree = shapely.STRtree(paths) if paths else None
    bld = shapely.STRtree(buildings) if buildings else None

    def indoor(x, z):
        if bld is None:
            return False
        p = Point(x, z)
        return any(buildings[int(i)].contains(p) for i in bld.query(p))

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

    out = {"format": 1, "benches": [], "picnic": [], "fountains": [], "flags": []}
    fu = shapely.union_all(fountain_areas).buffer(6.0) if fountain_areas else None
    pts_f = []
    for n in nodes:
        t = n.get("tags", {})
        x, z = xz(n["lat"], n["lon"])
        if indoor(x, z):
            continue
        if t.get("amenity") == "bench" or t.get("leisure") == "picnic_table":
            key = "benches" if t.get("amenity") == "bench" else "picnic"
            out[key].append([round(x, 2), round(z, 2), round(face_path(x, z, n["id"]), 1)])
        elif t.get("amenity") == "fountain":
            if fu is None or not fu.contains(Point(x, z)):
                pts_f.append((x, z))
        elif t.get("man_made") == "flagpole":
            us = 1 if t.get("country") == "US" or t.get("subject") == "United States" else 0
            out["flags"].append([round(x, 2), round(z, 2), us])
    kept = []                                   # rows of jets mapped as separate nodes: one fountain
    for x, z in pts_f:
        if all((x - a) ** 2 + (z - b) ** 2 > 9.0 for a, b in kept):
            kept.append((x, z))
    out["fountains"] = [[round(x, 2), round(z, 2), 2.2, 0] for x, z in kept]
    for p in fountain_areas:
        c = p.centroid
        r = math.sqrt(p.area / math.pi)
        if r >= 1.0:
            out["fountains"].append([round(c.x, 2), round(c.y, 2), round(min(r, 12.0), 2), 1])
    dst = a.out or os.path.join(zdir, "ambient.json")
    with open(dst, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"{dst}: {len(out['benches'])} benches, {len(out['picnic'])} picnic tables, "
          f"{len(out['fountains'])} fountains, {len(out['flags'])} flags")


if __name__ == "__main__":
    np.seterr(all="ignore")
    main()
