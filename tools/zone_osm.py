"""Minimal OSM fetch + parse for a 3D zone bbox (Overpass, cached in tools/cache/).

Data © OpenStreetMap contributors, ODbL. Overpass responses are cached
(delete the cache file or pass force=True to refresh).

Returns plain Python features with geometry projected later by the zone builder:
  ways:      list of dict(id, tags, coords=[(lat, lon), ...], closed=bool)
  polygons:  list of dict(id, kind='way'|'rel', tags, geom=shapely Polygon/MultiPolygon in (lon, lat))
  trees:     list of dict(id, tags, lat, lon)
"""
import hashlib
import json
import os
from pathlib import Path

import overpass
from downloads import atomic_path, cache_lock
from shapely.geometry import LineString, MultiPolygon, Polygon
from shapely.ops import linemerge, polygonize, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
UA = {"User-Agent": "psp-nav-pipeline/0.1"}

AREA_KEYS = ("building", "building:part", "historic", "landuse", "leisure", "natural", "amenity", "area:highway", "water",
             "place", "surface", "man_made", "parking", "landcover", "golf")


SOURCE_RECORD = ".osm-source"  # local build provenance, not part of distributable packs


def json_cache(zone_id):
    return os.path.join(CACHE, f"osm_zone_{zone_id}.json")


def pbf_cache(zone_id):
    return os.path.join(CACHE, f"osm_zone_{zone_id}.osm.pbf")


def _query(bbox):
    w, s, e, n = bbox
    return f"""[out:json][timeout:300];
(
  way({s},{w},{n},{e});
  relation["type"="multipolygon"]({s},{w},{n},{e});
  node["natural"="tree"]({s},{w},{n},{e});
);
out geom;"""

def fetch_raw(zone_id, bbox, force=False):
    """bbox = (minLon, minLat, maxLon, maxLat). Returns parsed Overpass JSON."""
    path = Path(json_cache(zone_id))
    if force or not path.is_file():
        with cache_lock(path):
            if force or not path.is_file():
                overpass.CLIENT.download(_query(bbox), path, headers=UA, log=print, bbox=bbox,
                                         query_for_bbox=_query, json_output=True)
    with path.open() as f:
        return json.load(f)


def _ring_poly(coords):
    if len(coords) < 4:
        return None
    p = Polygon(coords)
    if not p.is_valid:
        p = p.buffer(0)
    return p if not p.is_empty else None


def _assemble_mp(members):
    outers, inners = [], []
    for m in members:
        if m.get("type") != "way" or "geometry" not in m:
            continue
        pts = [(g["lon"], g["lat"]) for g in m["geometry"] if g]
        if len(pts) < 2:
            continue
        (inners if m.get("role") == "inner" else outers).append(LineString(pts))

    def rings(lines):
        if not lines:
            return None
        merged = linemerge(lines)
        polys = list(polygonize(merged))
        if not polys:
            return None
        return unary_union(polys)

    o = rings(outers)
    if o is None or o.is_empty:
        return None
    i = rings(inners)
    if i is not None and not i.is_empty:
        o = o.difference(i)
    if not o.is_valid:
        o = o.buffer(0)
    return o if not o.is_empty else None


def is_area(tags, closed):
    if not closed:
        return False
    if tags.get("area") == "no":
        return False
    if tags.get("area") == "yes":
        return True
    if "highway" in tags and "area:highway" not in tags:
        return tags.get("highway") == "pedestrian" and tags.get("area") == "yes"
    if tags.get("barrier") or tags.get("natural") == "tree_row":
        return False
    return any(k in tags for k in AREA_KEYS)


def load(zone_id, bbox, force=False):
    return parse_raw(fetch_raw(zone_id, bbox, force))


def parse_raw(raw):
    ways, polys, trees = [], [], []
    for el in raw["elements"]:
        t = el.get("tags", {})
        if el["type"] == "node":
            if t.get("natural") == "tree":
                trees.append({"id": el["id"], "tags": t, "lat": el["lat"], "lon": el["lon"]})
        elif el["type"] == "way":
            g = el.get("geometry")
            if not g or not t:
                continue
            coords = [(p["lat"], p["lon"]) for p in g if p]
            closed = len(coords) >= 4 and coords[0] == coords[-1]
            ways.append({"id": el["id"], "tags": t, "coords": coords, "closed": closed})
            if is_area(t, closed):
                p = _ring_poly([(lon, lat) for lat, lon in coords])
                if p is not None:
                    polys.append({"id": el["id"], "kind": "way", "tags": t, "geom": p})
        elif el["type"] == "relation":
            if not t:
                continue
            p = _assemble_mp(el.get("members", []))
            if p is not None:
                polys.append({"id": el["id"], "kind": "rel", "tags": t, "geom": p})
    return ways, polys, trees


def iter_polygons(geom):
    if isinstance(geom, Polygon):
        yield geom
    elif isinstance(geom, MultiPolygon):
        yield from geom.geoms
    elif hasattr(geom, "geoms"):
        for g in geom.geoms:
            yield from iter_polygons(g)


# ---------------------------------------------------------------- street furniture / POI nodes
FURNITURE_FILTERS = [
    '["highway"="street_lamp"]', '["amenity"="bench"]', '["leisure"="picnic_table"]',
    '["amenity"="bicycle_parking"]', '["amenity"="waste_basket"]', '["amenity"="recycling"]',
    '["amenity"="fountain"]', '["amenity"="drinking_water"]', '["man_made"="flagpole"]',
    '["highway"="crossing"]', '["tourism"="artwork"]', '["amenity"="clock"]',
]


def _furniture_query(bbox):
    w, s, e, n = bbox
    body = "\n".join(f"  node{flt}({s},{w},{n},{e});" for flt in FURNITURE_FILTERS)
    return f"[out:json][timeout:180];\n(\n{body}\n);\nout;"


def load_nodes(zone_id, bbox, force=False):
    """Tagged furniture/POI nodes (lamps, benches, bike parking, bins, fountains, crossings,
    artworks) in the zone bbox, from a second cached Overpass query.
    -> list of dict(id, tags, lat, lon)."""
    query = _furniture_query(bbox)
    key = hashlib.sha256(query.encode()).hexdigest()[:16]
    path = Path(CACHE) / f"osm_zone_{zone_id}_nodes_{key}.json"
    if force or not path.is_file():
        with cache_lock(path):
            if force or not path.is_file():
                if force or not _adopt_legacy_nodes(zone_id, bbox, path):
                    overpass.CLIENT.download(query, path, headers=UA, log=print, bbox=bbox,
                                             query_for_bbox=_furniture_query, json_output=True)
    with path.open() as f:
        raw = json.load(f)
    return [{"id": el["id"], "tags": el.get("tags", {}), "lat": el["lat"], "lon": el["lon"]}
            for el in raw["elements"] if el["type"] == "node"]


def _adopt_legacy_nodes(zone_id, bbox, path):
    """Reuse a furniture cache from before query-keyed names (osm_zone_<id>_nodes.json) when it passes the
    shared Overpass validation (no remark, so not a partial result) and every node lies in the bbox, so
    offline builds keep working. A partial or foreign file is ignored and the query runs again."""
    legacy = Path(CACHE) / f"osm_zone_{zone_id}_nodes.json"
    if not legacy.is_file():
        return False
    w, s, e, n = bbox
    try:
        raw = overpass._read_json(legacy)
        if not all(el["type"] == "node" and w <= el["lon"] <= e and s <= el["lat"] <= n
                   for el in raw["elements"]):
            return False
    except (OSError, ValueError, KeyError, TypeError, overpass._OverpassFailure):
        return False
    with atomic_path(path) as pending:
        pending.write_bytes(legacy.read_bytes())
    return True


# ---------------------------------------------------------------- local .osm.pbf source (private places)
def load_pbf(zone_id, bbox, region_pbf, pad_deg=0.003):
    """Zone OSM from a LOCAL extract instead of Overpass (nothing about the zone leaves the machine):
    the region's clipped .osm.pbf (osm_common.fetch_region) is clipped again to the zone bbox (+pad)
    into tools/cache/osm_zone_<zone>.osm.pbf and parsed with osmium.
    -> (ways, polys, trees, nodes) in the same dict shapes as load() / load_nodes(); `nodes` holds
    every tagged node (furniture, addresses, stop signs, crossings ...)."""
    import osm_common as oc
    from pathlib import Path
    w, s, e, n = bbox
    zb = (w - pad_deg, s - pad_deg, e + pad_deg, n + pad_deg)
    src = Path(region_pbf)
    out = Path(pbf_cache(zone_id))
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        print(f"clipping {src.name} -> {out.name}")
        oc._clip_pbf(src, zb, out)
    return from_osm(oc.load_osm(out, bbox=zb))


def from_osm(osm, bbox=None):
    """Convert shared XML/PBF features into the zone builder's input records."""
    from shapely.geometry import box

    frame = box(*bbox) if bbox is not None else None
    ways, polys, trees, nodes = [], [], [], []
    for f in osm.lines:
        if frame is not None and not frame.intersects(f.geom):
            continue
        coords = [(y, x) for x, y in f.geom.coords]
        closed = len(coords) >= 4 and coords[0] == coords[-1]
        ways.append({"id": f.osm_id, "tags": f.tags, "coords": coords, "closed": closed})
    for f in osm.areas:
        if frame is not None and not frame.intersects(f.geom):
            continue
        if f.osm_type == "way" and not is_area(f.tags, True):
            continue
        if f.osm_type == "relation" and f.tags.get("type") not in ("multipolygon", None):
            continue
        g = f.geom
        if not g.is_valid:
            g = g.buffer(0)
        if g.is_empty:
            continue
        polys.append({"id": f.osm_id, "kind": "way" if f.osm_type == "way" else "rel", "tags": f.tags, "geom": g})
    for f in osm.nodes:
        if frame is not None and not frame.covers(f.geom):
            continue
        d = {"id": f.osm_id, "tags": f.tags, "lat": f.geom.y, "lon": f.geom.x}
        if f.tags.get("natural") == "tree":
            trees.append(d)
        nodes.append(d)
    return ways, polys, trees, nodes
