#!/usr/bin/env python3
"""Build data/landmarks/<zone>.json (the tiered landmark set the app merges, docs/FORMATS.md) from a curated list.

    tools/build_landmarks.py stanford        # tools/landmarks/stanford.json -> data/landmarks/stanford.json
    tools/build_landmarks.py --all

Each curated entry names its position by one of:
  "osm": "w123" | "r123" | "n123"   centroid of the feature (largest outer ring for relations, area-weighted)
  "osm_bbox": "r123"                centre of the feature bounds (relations whose rings are split into pieces)
  "at": [lat, lon]                  a hand-placed point (lines such as Palm Drive, unnamed areas)
OSM refs are looked up in the cached zone extract (tools/cache/osm_zone_<zone>.json and
osm_zone_<zone>_nodes.json); refs outside the zone fall back to the region extract named in the curated
file ("region_osm", default tools/cache/region_<region>.osm, an Overpass XML file).

Radii: the curated radius is a floor. For a building or area the builder raises it to cover most of the
footprint, min(0.8 x the farthest vertex from the centroid + 10 m, a per-tier cap of 150 / 110 / 70 m), so a
long building pops when you walk along its side, not only at its middle. "radius_fixed": true keeps the
curated value.

Centroids are computed on coordinates relative to the ring's first vertex: the shoelace sums on raw
lon/lat (about -122 x 37) lose enough precision to throw small buildings 100+ m off.
"""
import argparse
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
CACHE = os.path.join(TOOLS, "cache")
CATEGORIES = ("landmark", "dorm", "dining", "athletics", "academic", "outdoors", "art", "home")
# default icon + colour per category (the app derives the same when a file leaves them out)
RADIUS_CAP = {1: 150.0, 2: 110.0, 3: 70.0}
CAT_STYLE = {
    "landmark": ("star", "#c8961e"), "dorm": ("dorm", "#8c5a9e"), "dining": ("food", "#c0622a"),
    "athletics": ("flag", "#a3262a"), "academic": ("book", "#2f5f9e"), "outdoors": ("tree", "#3f8a3f"),
    "art": ("art", "#b0407a"), "home": ("home", "#a3262a"),
}


def ring_centroid(pts):
    """(lat, lon, area_m2) of a ring of (lat, lon); the middle vertex for open or degenerate rings."""
    if len(pts) < 4 or pts[0] != pts[-1]:
        la, lo = pts[len(pts) // 2]
        return la, lo, 0.0
    oy, ox = pts[0]
    a = cx = cy = 0.0
    for (y0, x0), (y1, x1) in zip(pts, pts[1:]):
        x0 -= ox; y0 -= oy; x1 -= ox; y1 -= oy
        c = x0 * y1 - x1 * y0
        a += c; cx += (x0 + x1) * c; cy += (y0 + y1) * c
    if abs(a) < 1e-18:
        return pts[0][0], pts[0][1], 0.0
    kx = 111320.0 * math.cos(math.radians(oy))
    return oy + cy / (3 * a), ox + cx / (3 * a), abs(a) / 2 * kx * 110574.0


def _pts(geom):
    return [(p["lat"], p["lon"]) for p in geom if p]


def extent_m(pts, la, lo):
    """Farthest vertex of pts from (la, lo), in metres."""
    kx = 111320.0 * math.cos(math.radians(la))
    return max((math.hypot((a - la) * 110574.0, (b - lo) * kx) for a, b in pts), default=0.0)


def index_overpass_json(paths):
    """{ref: (centroid (lat, lon), bbox-centre (lat, lon))} for every element of Overpass 'out geom' JSON files."""
    idx = {}
    for path in paths:
        if not os.path.exists(path):
            continue
        for e in json.load(open(path)).get("elements", []):
            ref = e["type"][0] + str(e["id"])
            if e["type"] == "node":
                idx[ref] = ((e["lat"], e["lon"]), (e["lat"], e["lon"]), [])
                continue
            b = e.get("bounds")
            bc = ((b["minlat"] + b["maxlat"]) / 2, (b["minlon"] + b["maxlon"]) / 2) if b else None
            if e["type"] == "way" and e.get("geometry"):
                pts = _pts(e["geometry"])
                la, lo, _ = ring_centroid(pts)
                idx[ref] = ((la, lo), bc or (la, lo), pts)
            elif e["type"] == "relation":
                best, allp = None, []
                for m in e.get("members", []):
                    if m.get("role") == "outer" and m.get("geometry"):
                        pts = _pts(m["geometry"])
                        allp += pts
                        c = ring_centroid(pts)
                        if best is None or c[2] > best[2]:
                            best = c
                if best or bc:
                    idx[ref] = ((best[0], best[1]) if best and best[2] > 0 else bc, bc or best[:2], allp)
    return idx


def index_osm_xml(path, want):
    """The same for the refs in `want`, from an OSM XML file. Collects every node, way and relation first and
    resolves afterwards, so the result does not depend on element order (Overpass writes types in any order).
    A way or relation with a member it cannot find is skipped (with a warning), never built from a partial ring."""
    nodes, ways, rels, idx = {}, {}, {}, {}
    if not os.path.exists(path):
        return idx
    for _, el in ET.iterparse(path):
        if el.tag == "node":
            nodes[el.get("id")] = (float(el.get("lat")), float(el.get("lon")))
        elif el.tag == "way":
            ways[el.get("id")] = [c.get("ref") for c in el if c.tag == "nd"]
        elif el.tag == "relation":
            rels[el.get("id")] = [m.get("ref") for m in el if m.tag == "member" and m.get("type") == "way"
                                  and m.get("role") == "outer"]
        if el.tag in ("node", "way", "relation"):
            el.clear()

    def way_pts(wid):
        refs = ways.get(wid)
        if refs is None or any(r not in nodes for r in refs):
            return None
        return [nodes[r] for r in refs]

    def bbox_centre(pts):
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        return ((min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2)

    for ref in sorted(want):
        kind, oid = ref[0], ref[1:]
        if kind == "n" and oid in nodes:
            idx[ref] = (nodes[oid], nodes[oid], [])
        elif kind == "w" and oid in ways:
            pts = way_pts(oid)
            if not pts:
                print("build_landmarks: %s has members missing from %s (skipped)" % (ref, path), file=sys.stderr)
                continue
            la, lo, _ = ring_centroid(pts)
            idx[ref] = ((la, lo), bbox_centre(pts), pts)
        elif kind == "r" and oid in rels:
            rings = [way_pts(w) for w in rels[oid]]
            if not rings or any(r is None for r in rings):
                print("build_landmarks: %s has members missing from %s (skipped)" % (ref, path), file=sys.stderr)
                continue
            allp = [p for r in rings for p in r]
            best = max((ring_centroid(r) for r in rings), key=lambda c: c[2])
            bc = bbox_centre(allp)
            idx[ref] = ((best[0], best[1]) if best[2] > 0 else bc, bc, allp)
    return idx


def build(zone, curated_path=None, out_path=None, cache=CACHE, quiet=False):
    curated_path = curated_path or os.path.join(TOOLS, "landmarks", zone + ".json")
    out_path = out_path or os.path.join(ROOT, "data", "landmarks", zone + ".json")
    src = json.load(open(curated_path))
    entries = src["landmarks"]
    idx = index_overpass_json([os.path.join(cache, "osm_zone_%s.json" % zone),
                               os.path.join(cache, "osm_zone_%s_nodes.json" % zone)])
    refs = {e.get("osm") or e.get("osm_bbox") for e in entries} - {None}
    missing = {r for r in refs if r not in idx}
    if missing:
        region_osm = src.get("region_osm") or os.path.join(cache, "region_%s.osm" % src.get("region", "paloalto"))
        idx.update(index_osm_xml(region_osm, missing))
    out, names, errors = [], set(), []
    for e in entries:
        name = e["name"]
        if name in names:
            errors.append("duplicate name %r" % name)
        names.add(name)
        if e.get("category") not in CATEGORIES:
            errors.append("%s: unknown category %r" % (name, e.get("category")))
        radius = float(e["radius"])
        if "at" in e:
            la, lo = e["at"]
        else:
            ref = e.get("osm") or e.get("osm_bbox")
            if ref not in idx:
                errors.append("%s: OSM ref %s not found in the caches" % (name, ref))
                continue
            la, lo = idx[ref][1] if "osm_bbox" in e else idx[ref][0]
            if idx[ref][2] and not e.get("radius_fixed"):
                radius = max(radius, min(0.8 * extent_m(idx[ref][2], la, lo) + 10.0, RADIUS_CAP[int(e["tier"])]))
        icon, color = CAT_STYLE[e["category"]]
        rec = {"name": name, "short": e.get("short", name), "lat": round(la, 6), "lon": round(lo, 6),
               "category": e["category"], "icon": e.get("icon", icon), "color": e.get("color", color),
               "tier": int(e["tier"]), "radius": round(radius), "blurb": e.get("blurb", "")}
        if e.get("osm") or e.get("osm_bbox"):
            rec["osm"] = e.get("osm") or e.get("osm_bbox")
        out.append(rec)
    if errors:
        raise SystemExit("build_landmarks %s:\n  " % zone + "\n  ".join(errors))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        f.write('{ "format": 1, "zone": %s,\n  "attribution": "Positions: OpenStreetMap contributors (ODbL)",\n'
                '  "landmarks": [\n' % json.dumps(zone))
        f.write(",\n".join("  " + json.dumps(r, ensure_ascii=True) for r in out))
        f.write("\n] }\n")
    if not quiet:
        print("%s: %d landmarks -> %s" % (zone, len(out), os.path.relpath(out_path, ROOT)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("zones", nargs="*")
    ap.add_argument("--all", action="store_true", help="every tools/landmarks/*.json")
    a = ap.parse_args(argv)
    zones = a.zones
    if a.all:
        zones = sorted(f[:-5] for f in os.listdir(os.path.join(TOOLS, "landmarks")) if f.endswith(".json"))
    if not zones:
        ap.error("name a zone or pass --all")
    for z in zones:
        build(z)


if __name__ == "__main__":
    sys.exit(main())
