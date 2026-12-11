"""Geofabrik US extracts: the local OSM path for public campus builds (no live Overpass).

overpass-api.de banned this machine on 2026-12-11 for our campus-build volume. Campus OSM now comes from the
Overpass cache when it has the campus, else from a Geofabrik state extract clipped locally:

    state_pbf(region)          tools/cache/geofabrik/<region>-latest.osm.pbf, downloaded once (plain HTTPS, one
                               at a time, the pipeline's generic User-Agent) and reused while younger than 30 days
    regions_for_bbox(bbox)     the extracts covering a bbox, from Geofabrik's index-v1.json polygons (same cache
                               rule); a bbox on a state line gets both states (Georgetown: DC + Virginia), and a
                               state Geofabrik splits (California: norcal / socal) gets its sub-extract
    campus_extract(id, bbox)   each covering extract clipped to the bbox with exactly the campus Overpass query's
                               selectors (osm_common.overpass_query(campus=True), parsed, so the two can't drift)
                               plus its recurse-down (way nodes, relation members), merged and de-duplicated, cached
                               per campus in tools/cache/geofabrik/clips/; osm_common.load_osm reads it exactly
                               like a cached Overpass .osm response

Public campuses only: private home zones never come through here (build_universities_zones builds only the
campus catalogue). Data (c) OpenStreetMap contributors, ODbL; extracts by Geofabrik GmbH.
"""

import hashlib
import json
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "geofabrik"
BASE = "https://download.geofabrik.de/"
INDEX_URL = BASE + "index-v1.json"
MAX_AGE_DAYS = 30
CLIP_VERSION = 1                   # bump when the clip logic changes: cached clips are keyed on it


def log(msg):
    print(msg, flush=True)


def _fresh(path, max_age_days=MAX_AGE_DAYS):
    path = Path(path)
    return path.is_file() and time.time() - path.stat().st_mtime < max_age_days * 86400


def _fetch(url, out, *, offline=False, max_age_days=MAX_AGE_DAYS):
    """out, downloaded from url unless it exists and is younger than max_age_days. One download at a time
    (a shared lock in the cache dir). Offline: an existing file of any age, else FileNotFoundError."""
    import osm_common as oc
    from downloads import cache_lock, download_file
    out = Path(out)
    if _fresh(out, max_age_days):
        return out
    if offline:
        if out.is_file():
            log(f"geofabrik: {out.name} is older than {max_age_days} days; offline, using it")
            return out
        raise FileNotFoundError(f"offline and no Geofabrik file {out}")
    CACHE.mkdir(parents=True, exist_ok=True)
    with cache_lock(CACHE / "downloads"):
        if _fresh(out, max_age_days):                # another process fetched it while we waited
            return out
        log(f"geofabrik: download {url}")
        download_file(url, out, headers={"User-Agent": oc.USER_AGENT}, timeout=(20, 300), attempts=5,
                      force=out.is_file())
        out.touch()
    return out


# ---------------------------------------------------------------- which extracts
def index(*, offline=False):
    """[{id, parent, pbf, geom}] for Geofabrik's United States extracts (the states, DC and their sub-extracts)."""
    from shapely.geometry import shape
    doc = json.loads(_fetch(INDEX_URL, CACHE / "index-v1.json", offline=offline).read_text())
    rows = {f["properties"]["id"]: f for f in doc["features"]}

    def under_us(fid):
        """us/<state> and its sub-extracts (norcal, socal); not the multi-state groups (us-midwest, ...)."""
        seen = set()
        while fid in rows and fid not in seen:
            if fid.startswith("us/"):
                return True
            seen.add(fid)
            fid = rows[fid]["properties"].get("parent")
        return False

    out = []
    for fid, f in rows.items():
        p = f["properties"]
        if f.get("geometry") and p.get("urls", {}).get("pbf") and under_us(fid):
            out.append({"id": fid, "parent": p.get("parent"), "pbf": p["urls"]["pbf"], "geom": shape(f["geometry"])})
    return out


def regions_for_bbox(bbox, *, offline=False, regions=None):
    """Geofabrik extract ids covering bbox = (w, s, e, n): every US extract it touches, the most specific ones (an
    extract is dropped when one of its sub-extracts covers its part of the bbox)."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    frame = box(*bbox)
    regions = regions if regions is not None else index(offline=offline)
    hit = {r["id"]: r for r in regions if r["geom"].intersects(frame)}
    keep = []
    for rid, r in hit.items():
        kids = [k for k in hit.values() if k["parent"] == rid]
        if kids and unary_union([k["geom"] for k in kids]).intersection(frame).area >= \
                r["geom"].intersection(frame).area * 0.999:
            continue
        keep.append(rid)
    if not keep:
        raise ValueError(f"no Geofabrik US extract covers {bbox}")
    return sorted(keep)


def state_pbf(region_id, *, offline=False, regions=None):
    regions = regions if regions is not None else index(offline=offline)
    url = next(r["pbf"] for r in regions if r["id"] == region_id)
    return _fetch(url, CACHE / Path(url).name, offline=offline)          # ohio-latest.osm.pbf, norcal-latest...


# ---------------------------------------------------------------- the campus query's selectors
_STMT = re.compile(r"^\s*(node|way|relation)((?:\[[^\]]*\])+)\(")
_COND = re.compile(r'\["([^"]+)"(?:(=|~)"([^"]*)")?\]')


def selectors(query):
    """Overpass statements like way["natural"~"^(water|wood)$"](bbox); -> [(kind, [(key, op, value)])]."""
    out = []
    for line in query.splitlines():
        m = _STMT.match(line)
        if m:
            out.append((m.group(1), [(k, op or None, v) for k, op, v in _COND.findall(m.group(2))]))
    return out


def matcher(query):
    """-> fn(kind, tags) -> bool: does an OSM object match any of the query's statements."""
    by_kind = {}
    for kind, conds in selectors(query):
        by_kind.setdefault(kind, []).append([(k, op, re.compile(v) if op == "~" else v) for k, op, v in conds])

    def match(kind, tags):
        for conds in by_kind.get(kind, ()):
            for k, op, v in conds:
                t = tags.get(k)
                if t is None or (op == "=" and t != v) or (op == "~" and not v.search(t)):
                    break
            else:
                return True
        return False
    return match


# ---------------------------------------------------------------- clip
def clip(src, bbox, out, query):
    """Clip a Geofabrik .pbf to what `query` (an osm_common.overpass_query) returns for bbox: matching nodes in the
    bbox, matching ways with a node in it, matching relations with a member in it, then recurse down (`(._;>;)`):
    the nodes of every kept way and the member nodes / ways (and their nodes) of every kept relation."""
    import osmium
    w, s, e, n = bbox
    match = matcher(query)
    inside, nodes = set(), set()
    for o in osmium.FileProcessor(str(src), osmium.osm.NODE):
        loc = o.location
        if loc.valid() and w <= loc.lon <= e and s <= loc.lat <= n:
            inside.add(o.id)
            if len(o.tags) and match("node", o.tags):
                nodes.add(o.id)
    touching, ways, rels = set(), set(), {}
    for o in osmium.FileProcessor(str(src), osmium.osm.WAY | osmium.osm.RELATION):
        if o.is_way():
            if any(r.ref in inside for r in o.nodes):
                touching.add(o.id)
                if len(o.tags) and match("way", o.tags):
                    ways.add(o.id)
        elif len(o.tags) and match("relation", o.tags):
            rels[o.id] = [(m.type, m.ref) for m in o.members]
    keep_rels = {rid for rid, ms in rels.items()
                 if any((t == "w" and r in touching) or (t == "n" and r in inside) for t, r in ms)}
    for rid in keep_rels:
        for t, r in rels[rid]:
            if t == "w":
                ways.add(r)
            elif t == "n":
                nodes.add(r)
    for o in osmium.FileProcessor(str(src), osmium.osm.WAY):
        if o.id in ways:
            nodes.update(r.ref for r in o.nodes)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".clip-", dir=out.parent) as directory:
        tmp = Path(directory) / "clip.osm.pbf"
        with osmium.SimpleWriter(str(tmp)) as wr:
            for o in osmium.FileProcessor(str(src)):
                if (o.is_node() and o.id in nodes) or (o.is_way() and o.id in ways) or \
                        (o.is_relation() and o.id in keep_rels):
                    wr.add(o)
        tmp.replace(out)
    return {"nodes": len(nodes), "ways": len(ways), "relations": len(keep_rels)}


def merge(srcs, out):
    """De-duplicated union of several .osm.pbf clips (objects on a state line are in both extracts)."""
    import osmium
    out = Path(out)
    with TemporaryDirectory(prefix=".merge-", dir=out.parent) as directory:
        tmp = Path(directory) / "merged.osm.pbf"
        reader = osmium.MergeInputReader()
        for src in srcs:
            reader.add_file(str(src))
        with osmium.SimpleWriter(str(tmp)) as wr:
            class W:
                def node(self, o):
                    wr.add_node(o)

                def way(self, o):
                    wr.add_way(o)

                def relation(self, o):
                    wr.add_relation(o)
            reader.apply(W())
        tmp.replace(out)


def campus_extract(region_id, bbox, query, *, offline=False):
    """The campus's OSM as a local .osm.pbf (see module doc). Cached per campus, keyed on the bbox, the query, the
    clip version and the source extracts' dates."""
    from downloads import cache_lock
    regions = index(offline=offline)
    ids = regions_for_bbox(bbox, regions=regions)
    srcs = [state_pbf(r, regions=regions, offline=offline) for r in ids]
    key = hashlib.sha256(json.dumps([CLIP_VERSION, [round(v, 6) for v in bbox], query,
                                     [(p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in srcs]]).encode())
    out = CACHE / "clips" / f"{region_id}_{key.hexdigest()[:16]}.osm.pbf"
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    with cache_lock(out):
        if out.is_file():
            return out
        log(f"geofabrik: {region_id}: clipping {', '.join(ids)} to {tuple(round(v, 5) for v in bbox)}")
        if len(srcs) == 1:
            stats = clip(srcs[0], bbox, out, query)
        else:
            with TemporaryDirectory(prefix=".clips-", dir=out.parent) as directory:
                parts = []
                for i, src in enumerate(srcs):
                    part = Path(directory) / f"{i}.osm.pbf"
                    clip(src, bbox, part, query)
                    parts.append(part)
                merge(parts, out)
            stats = {"merged": ids}
        log(f"geofabrik: {region_id}: {out.name} {stats} ({out.stat().st_size / 1e6:.1f} MB)")
    return out
