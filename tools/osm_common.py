"""Shared OSM helpers for the PSP Nav pipeline (2D tiles and 3D zones).

Public API
----------
    load_config(path=None) -> dict
        Parsed tools/regions.yaml, with the private overlay private/regions.yaml (gitignored, same
        schema) merged on top when it exists. Private entries carry `_private: True`.

    is_private(kind, id, cfg=None) -> bool        kind = "regions" | "zones"
    data_root(private) -> Path                    data/ or data/private/
    out_root(kind, id, cfg=None) -> Path          data[/private]/<kind>/<id>

    fetch_bbox(bbox, source="overpass", name=None, pbf_url=None, force=False) -> Path
        Make sure OSM data for bbox = (minLon, minLat, maxLon, maxLat) is in tools/cache/ and return
        the file path. source="overpass" runs one Overpass query (cached as .osm XML);
        source="pbf" downloads the Geofabrik extract once and clips it with pyosmium (.osm.pbf).
        `name` names the cache file (default: derived from the bbox).

    fetch_region(region_id, force=False) -> Path
        fetch_bbox() using the region's settings in regions.yaml.

    load_osm(src, bbox=None) -> OsmData
        Parse an OSM file (path) -- or, if `src` is a bbox tuple, fetch it first via Overpass -- into
        shapely geometries (WGS84 lon/lat). Multipolygon relations and closed ways are assembled into
        (Multi)Polygons by osmium's area assembler. If `bbox` is given, features entirely outside it
        are dropped (geometries are NOT clipped).

    OsmData:
        .nodes : list[Feature]   tagged nodes (shapely Point)
        .lines : list[Feature]   all ways as LineStrings (open and closed), incl. building outlines
        .areas : list[Feature]   assembled areas, (Multi)Polygon. `osm_type` is "way" or "relation"
        .coastline_water(bbox) -> shapely geometry | None
            Sea/bay water polygon inside bbox reconstructed from natural=coastline ways
            (land on the left of the way direction, water on the right).

    Feature: dataclass(osm_type: str, osm_id: int, tags: dict[str, str], geom: shapely geometry)

    lonlat_to_tile(lon, lat, z) -> (fx, fy)   fractional Web Mercator tile coordinates
    tile_bounds(z, x, y) -> (minLon, minLat, maxLon, maxLat)

Example (zone pipeline):
    from osm_common import load_osm
    osm = load_osm((-122.19, 37.41, -122.15, 37.442))
    buildings = [f for f in osm.areas if "building" in f.tags]
"""
from __future__ import annotations

import hashlib
import math
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
CACHE = TOOLS / "cache"
CONFIG = TOOLS / "regions.yaml"
PRIVATE_DIR = REPO / "private"
PRIVATE_CONFIG = PRIVATE_DIR / "regions.yaml"
DATA = REPO / "data"
PRIVATE_DATA = DATA / "private"

USER_AGENT = "psp-nav-pipeline/0.1 (offline map builder; python-requests)"
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load_config(path=None, private=None) -> dict:
    """tools/regions.yaml merged with private/regions.yaml (when present). `private` overrides the
    overlay path (False = public only). An explicit `path` loads just that file."""
    with open(path or CONFIG) as f:
        cfg = yaml.safe_load(f) or {}
    if path is not None and private is None:
        return cfg
    pp = PRIVATE_CONFIG if private in (None, True) else (None if private is False else Path(private))
    if pp is not None and Path(pp).exists():
        with open(pp) as f:
            priv = yaml.safe_load(f) or {}
        for kind in ("regions", "zones"):
            for k, v in (priv.get(kind) or {}).items():
                v = dict(v or {})
                v["_private"] = True
                cfg.setdefault(kind, {})
                if cfg[kind] is None:
                    cfg[kind] = {}
                cfg[kind][k] = v
    return cfg


def is_private(kind, ident, cfg=None) -> bool:
    cfg = cfg if cfg is not None else load_config()
    return bool(((cfg.get(kind) or {}).get(ident) or {}).get("_private"))


def data_root(private=False) -> Path:
    return PRIVATE_DATA if private else DATA


def out_root(kind, ident, cfg=None) -> Path:
    """Where a region's / zone's outputs go: data/<kind>/<id> or data/private/<kind>/<id>."""
    return data_root(is_private(kind, ident, cfg)) / kind / ident


def find_built(kind, ident) -> Path:
    """The built dir of a region/zone, private first (falls back to the public path even if absent)."""
    p = PRIVATE_DATA / kind / ident
    return p if p.exists() else DATA / kind / ident


# ---------------------------------------------------------------- tile math
def lonlat_to_tile(lon, lat, z):
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    lr = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(lr)) / math.pi) / 2.0 * n
    return x, y


def tile_to_lonlat(fx, fy, z):
    n = 2.0 ** z
    lon = fx / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * fy / n))))
    return lon, lat


def tile_bounds(z, x, y):
    w, n = tile_to_lonlat(x, y, z)
    e, s = tile_to_lonlat(x + 1, y + 1, z)
    return (w, s, e, n)


# ---------------------------------------------------------------- fetching
def overpass_query(bbox, *, campus=False) -> str:
    """One query for everything the 2D tiles and 3D zones need. Relations are fetched complete
    (members outside the bbox included) so multipolygons assemble."""
    w, s, e, n = bbox
    b = f"({s:.6f},{w:.6f},{n:.6f},{e:.6f})"
    nat = "water|wood|scrub|grassland|wetland|heath|beach|sand|bare_rock|tree_row|tree|coastline"
    stmts = [
        f'way["highway"]{b};',
        f'way["railway"~"^(rail|light_rail|subway|tram|narrow_gauge|platform)$"]{b};',
        f'way["building"]{b};', f'relation["building"]{b};',
        f'way["building:part"]{b};',
        f'way["landuse"]{b};', f'relation["landuse"]["type"="multipolygon"]{b};',
        f'way["leisure"]{b};', f'relation["leisure"]["type"="multipolygon"]{b};',
        f'way["natural"~"^({nat})$"]{b};',
        f'relation["natural"~"^({nat})$"]["type"="multipolygon"]{b};',
        f'node["natural"="tree"]{b};',
        f'way["water"]{b};', f'relation["water"]["type"="multipolygon"]{b};',
        f'way["waterway"]{b};',
        f'way["amenity"]{b};', f'relation["amenity"]["type"="multipolygon"]{b};',
        f'way["man_made"]{b};',
        f'way["tourism"]["name"]{b};', f'way["historic"]["name"]{b};',
        f'way["barrier"]{b};',
        f'node["place"]{b};',
        f'node["amenity"]["name"]{b};', f'node["tourism"]["name"]{b};', f'node["historic"]["name"]{b};',
    ]
    if campus:
        stmts += [
            f'relation["building:part"]{b};', f'relation["type"="building"]{b};',
            f'way["historic"]{b};', f'relation["historic"]{b};', f'relation["man_made"]{b};',
            f'way["area:highway"]{b};', f'relation["highway"]["type"="multipolygon"]{b};',
            f'node["highway"="street_lamp"]{b};',
            f'node["amenity"~"^(bench|bicycle_parking|waste_basket|recycling|fountain)$"]{b};',
            f'node["leisure"="picnic_table"]{b};',
        ]
    return "[out:xml][timeout:300][maxsize:1073741824];\n(\n  " + "\n  ".join(stmts) + "\n);\n(._;>;);\nout body;\n"


def _download_overpass(query: str, out: Path, *, before_request=None, attempts=7):
    import requests
    tmp = out.with_suffix(out.suffix + ".part")
    last = None
    wait = 15
    for attempt in range(attempts):  # exponential backoff for busy public instances
        if attempt:
            log(f"overpass: all endpoints busy, retrying in {wait} s")
            time.sleep(wait)
            wait = min(wait * 2, 600)
        for url in OVERPASS_ENDPOINTS:
            if before_request is not None:
                before_request()
            try:
                log(f"overpass: POST {url}")
                with requests.post(url, data={"data": query}, headers={"User-Agent": USER_AGENT},
                                   timeout=(20, 600), stream=True) as r:
                    if r.status_code == 429:
                        last = f"{url}: 429 rate limited"
                        log("  " + last + "; backing off 30 s")
                        time.sleep(30)
                        continue
                    if r.status_code != 200:
                        last = f"{url}: HTTP {r.status_code}"
                        log("  " + last)
                        continue
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                with tmp.open("rb") as f:
                    head = f.read(4096)
                    f.seek(max(0, tmp.stat().st_size - 2048))
                    tail = f.read()
                if b"<osm" not in head or b"</osm>" not in tail or b"runtime error" in tail:
                    last = f"{url}: incomplete/errored response"
                    log("  " + last)
                    continue
                tmp.replace(out)
                log(f"  saved {out} ({out.stat().st_size / 1e6:.1f} MB)")
                return
            except Exception as ex:  # network errors -> try the next instance
                last = f"{url}: {ex!r}"
                log("  " + last)
            time.sleep(5)  # be polite between instances
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"all Overpass endpoints failed; last error: {last}")


def _download_file(url: str, out: Path):
    import requests
    tmp = out.with_suffix(out.suffix + ".part")
    log(f"download {url}")
    with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=(20, 600)) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 22):
                f.write(chunk)
    tmp.replace(out)


def _clip_pbf(src: Path, bbox, out: Path):
    """Clip a .pbf to bbox with pyosmium. Ways crossing the bbox are kept whole (all their nodes),
    and relations having any kept member are kept with all their member ways, so areas assemble."""
    import osmium
    w, s, e, n = bbox

    # pass 1: nodes inside bbox
    inside_nodes = set()
    for o in osmium.FileProcessor(str(src), osmium.osm.NODE):
        loc = o.location
        if loc.valid() and w <= loc.lon <= e and s <= loc.lat <= n:
            inside_nodes.add(o.id)
    # pass 2: ways touching bbox, relations
    keep_ways, rels = set(), {}
    for o in osmium.FileProcessor(str(src), osmium.osm.WAY | osmium.osm.RELATION):
        if o.is_way():
            if any(r.ref in inside_nodes for r in o.nodes):
                keep_ways.add(o.id)
        else:
            rels[o.id] = [(m.type, m.ref) for m in o.members]
    keep_rels = {rid for rid, ms in rels.items()
                 if any((t == "w" and r in keep_ways) or (t == "n" and r in inside_nodes) for t, r in ms)}
    for rid in keep_rels:
        for t, r in rels[rid]:
            if t == "w":
                keep_ways.add(r)
    # pass 3: nodes of kept ways
    need_nodes = set(inside_nodes)
    for o in osmium.FileProcessor(str(src), osmium.osm.WAY):
        if o.id in keep_ways:
            need_nodes.update(r.ref for r in o.nodes)
    # pass 4: write
    tmp = out.with_suffix(".part.osm.pbf")
    if tmp.exists():
        tmp.unlink()
    with osmium.SimpleWriter(str(tmp)) as wr:
        for o in osmium.FileProcessor(str(src)):
            if (o.is_node() and o.id in need_nodes) or (o.is_way() and o.id in keep_ways) or \
               (o.is_relation() and o.id in keep_rels):
                wr.add(o)
    tmp.replace(out)


def _bbox_tag(bbox):
    return hashlib.sha1(repr(tuple(round(v, 6) for v in bbox)).encode()).hexdigest()[:10]


def fetch_bbox(bbox, source="overpass", name=None, pbf_url=None, force=False) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    name = name or f"bbox_{_bbox_tag(bbox)}"
    if source == "overpass":
        out = CACHE / f"{name}.osm"
        meta = CACHE / f"{name}.osm.query"
        q = overpass_query(bbox)
        if out.exists() and not force and meta.exists() and meta.read_text() == q:
            log(f"cached: {out}")
            return out
        _download_overpass(q, out)
        meta.write_text(q)
        return out
    if source == "pbf":
        if not pbf_url:
            raise ValueError("source=pbf needs pbf_url")
        src = CACHE / Path(pbf_url).name
        if not src.exists() or force:
            _download_file(pbf_url, src)
        out = CACHE / f"{name}.osm.pbf"
        if out.exists() and not force and out.stat().st_mtime >= src.stat().st_mtime:
            log(f"cached: {out}")
            return out
        _clip_pbf(src, bbox, out)
        return out
    raise ValueError(f"unknown source {source!r}")


def fetch_region(region_id, force=False) -> Path:
    r = load_config()["regions"][region_id]
    return fetch_bbox(tuple(r["bbox"]), r.get("source", "overpass"), name=f"region_{region_id}",
                      pbf_url=r.get("pbf_url"), force=force)


# ---------------------------------------------------------------- parsing
@dataclass
class Feature:
    osm_type: str
    osm_id: int
    tags: dict
    geom: object = field(repr=False)


@dataclass
class OsmData:
    nodes: list
    lines: list
    areas: list
    building_relations: list = field(default_factory=list)

    def coastline_water(self, bbox):
        from shapely.geometry import box
        from shapely.ops import linemerge, polygonize, unary_union
        coast = [f.geom for f in self.lines if f.tags.get("natural") == "coastline"]
        if not coast:
            return None
        frame = box(*bbox)
        merged = linemerge(coast)
        clipped = merged.intersection(frame)
        if clipped.is_empty:
            return None
        faces = list(polygonize(unary_union([clipped, frame.boundary])))
        d = (bbox[2] - bbox[0]) * 1e-4
        right = clipped.buffer(-d, single_sided=True)
        left = clipped.buffer(d, single_sided=True)
        water = [p for p in faces if p.intersection(right).area > p.intersection(left).area]
        return unary_union(water) if water else None


def load_osm(src, bbox=None) -> OsmData:
    import osmium
    from shapely import wkb
    from shapely.geometry import box

    if isinstance(src, (tuple, list)):
        bbox = bbox or tuple(src)
        src = fetch_bbox(tuple(src))
    frame = box(*bbox) if bbox else None
    fab = osmium.geom.WKBFactory()
    nodes, lines, areas = [], [], []
    building_relations = []

    class H(osmium.SimpleHandler):
        def node(self, n):
            if len(n.tags) == 0:
                return
            try:
                g = wkb.loads(fab.create_point(n), hex=True)
            except Exception:
                return
            nodes.append(Feature("node", n.id, dict(n.tags), g))

        def way(self, w):
            if len(w.nodes) < 2 or len(w.tags) == 0:
                return
            try:
                g = wkb.loads(fab.create_linestring(w), hex=True)
            except Exception:
                return
            lines.append(Feature("way", w.id, dict(w.tags), g))

        def relation(self, r):
            if r.tags.get("type") != "building":
                return
            members = [(m.type, m.ref, m.role) for m in r.members if m.type in ("w", "r")]
            building_relations.append((r.id, dict(r.tags), members))

        def area(self, a):
            try:
                g = wkb.loads(fab.create_multipolygon(a), hex=True)
            except Exception:
                return
            if len(g.geoms) == 1:
                g = g.geoms[0]
            t, oid = ("way", a.orig_id()) if a.from_way() else ("relation", a.orig_id())
            areas.append(Feature(t, oid, dict(a.tags), g))

    H().apply_file(str(src), locations=True, idx="flex_mem")
    if frame is not None:
        nodes = [f for f in nodes if frame.intersects(f.geom)]
        lines = [f for f in lines if frame.intersects(f.geom)]
        areas = [f for f in areas if frame.intersects(f.geom)]
    return OsmData(nodes, lines, areas, building_relations)
