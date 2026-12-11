"""Local Geofabrik path for campus OSM (no live Overpass): selectors, clip, merge, extract choice, source order,
and parity with a cached Overpass response when the real extracts are on disk."""
import json
import sys
from pathlib import Path

import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import geofabrik as G
import osm_common as oc
import overpass

BBOX = (0.0, 0.0, 0.01, 0.01)
QUERY = oc.overpass_query(BBOX, campus=True)


def test_selectors_parse_the_campus_query():
    sel = G.selectors(QUERY)
    assert ("way", [("building", None, "")]) in sel
    assert ("relation", [("landuse", None, ""), ("type", "=", "multipolygon")]) in sel
    assert any(k == "node" and c == [("highway", "=", "street_lamp")] for k, c in sel)
    match = G.matcher(QUERY)
    assert match("way", {"building": "yes"}) and match("way", {"natural": "wood"})
    assert not match("way", {"natural": "peak"}) and not match("way", {"tourism": "hotel"})   # tourism needs a name
    assert match("way", {"tourism": "hotel", "name": "Inn"}) and not match("node", {"building": "yes"})
    assert match("relation", {"landuse": "grass", "type": "multipolygon"}) and not match("relation", {"landuse": "x"})
    assert match("node", {"amenity": "bench"}) and not match("node", {"amenity": "parking_space"})


def _write(path, nodes, ways, rels=()):
    import osmium
    with osmium.SimpleWriter(str(path)) as w:
        for nid, lon, lat, tags in nodes:
            w.add_node(osmium.osm.mutable.Node(id=nid, location=(lon, lat), tags=tags))
        for wid, refs, tags in ways:
            w.add_way(osmium.osm.mutable.Way(id=wid, nodes=refs, tags=tags))
        for rid, members, tags in rels:
            w.add_relation(osmium.osm.mutable.Relation(id=rid, members=members, tags=tags))


def _ids(path):
    import osmium
    out = {"n": set(), "w": set(), "r": set()}
    for o in osmium.FileProcessor(str(path)):
        out[o.type_str()].add(o.id)
    return out


def _sample(path):
    nodes = [(1, 0.002, 0.002, {}), (2, 0.004, 0.002, {}), (3, 0.004, 0.004, {"entrance": "yes"}),
             (4, 0.002, 0.004, {}),                                            # building 10 inside
             (5, 0.009, 0.005, {}), (6, 0.02, 0.005, {}), (7, 0.02, 0.006, {}),   # wood 11 crosses the edge
             (8, 0.03, 0.03, {}), (9, 0.031, 0.03, {}), (10, 0.031, 0.031, {}),   # far away
             (11, 0.005, 0.005, {"amenity": "bench"}), (12, 0.006, 0.006, {"amenity": "parking_space"}),
             (13, 0.007, 0.002, {}), (14, 0.008, 0.002, {})]
    ways = [(10, [1, 2, 3, 4, 1], {"building": "university"}),
            (11, [5, 6, 7, 5], {"natural": "wood"}),
            (12, [8, 9, 10, 8], {"building": "yes"}),                          # outside: dropped
            (13, [13, 14], {"power": "line"}),                                 # inside but not in the query
            (14, [8, 9, 10, 8], {}),                                           # outer of relation 20, outside
            (15, [5, 6], {})]                                                  # inner of relation 20, inside
    rels = [(20, [("w", 14, "outer"), ("w", 15, "inner")], {"type": "multipolygon", "landuse": "grass"}),
            (21, [("w", 12, "outer")], {"type": "multipolygon", "landuse": "farmland"})]   # no member inside
    _write(path, nodes, ways, rels)


def test_clip_keeps_what_overpass_returns(tmp_path):
    src, out = tmp_path / "state.osm.pbf", tmp_path / "clip.osm.pbf"
    _sample(src)
    G.clip(src, BBOX, out, QUERY)
    got = _ids(out)
    assert got["w"] == {10, 11, 14, 15}            # matching ways touching the bbox + relation 20's members
    assert got["r"] == {20}
    assert {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11} <= got["n"] and 12 not in got["n"] and 13 not in got["n"]
    osm = oc.load_osm(out, bbox=BBOX)
    assert {f.osm_id for f in osm.areas if f.tags.get("building")} == {10}
    assert {f.osm_id for f in osm.areas if f.tags.get("natural") == "wood"} == {11}   # whole, edge-crossing


def test_merge_dedupes_objects_on_a_state_line(tmp_path):
    a, b, out = tmp_path / "a.osm.pbf", tmp_path / "b.osm.pbf", tmp_path / "m.osm.pbf"
    _write(a, [(1, 0, 0, {}), (2, 0.001, 0, {})], [(5, [1, 2], {"highway": "path"})])
    _write(b, [(2, 0.001, 0, {}), (3, 0.002, 0, {})], [(5, [1, 2], {"highway": "path"}), (6, [2, 3], {"highway": "path"})])
    G.merge([a, b], out)
    got = _ids(out)
    assert got == {"n": {1, 2, 3}, "w": {5, 6}, "r": set()}


def test_regions_for_bbox_prefers_sub_extracts_and_spans_state_lines():
    regions = [{"id": "us/a", "parent": "us", "pbf": "a", "geom": box(0, 0, 10, 10)},
               {"id": "us/b", "parent": "us", "pbf": "b", "geom": box(10, 0, 20, 10)},
               {"id": "north", "parent": "us/a", "pbf": "n", "geom": box(0, 5, 10, 10)},
               {"id": "south", "parent": "us/a", "pbf": "s", "geom": box(0, 0, 10, 5)}]
    assert G.regions_for_bbox((1, 6, 2, 7), regions=regions) == ["north"]
    assert G.regions_for_bbox((1, 4, 2, 6), regions=regions) == ["north", "south"]
    assert G.regions_for_bbox((9, 6, 11, 7), regions=regions) == ["north", "us/b"]      # state line
    with pytest.raises(ValueError):
        G.regions_for_bbox((50, 50, 51, 51), regions=regions)


def test_fetch_reuses_a_fresh_file_and_offline_never_downloads(tmp_path, monkeypatch):
    f = tmp_path / "x.osm.pbf"
    f.write_bytes(b"x")
    assert G._fetch("https://example.invalid/x", f) == f                 # < 30 days old: no request
    with pytest.raises(FileNotFoundError):
        G._fetch("https://example.invalid/y", tmp_path / "y.osm.pbf", offline=True)


def _cache(tmp_path, monkeypatch):
    import build_universities_zones as U
    return U.OverpassCache(tmp_path / "overpass", offline=False, existing=None)


def test_builder_source_order(tmp_path, monkeypatch):
    """Overpass cache hit first, then the local extract; live Overpass only with the flag, and loudly."""
    import build_universities_zones as U
    cache = _cache(tmp_path, monkeypatch)
    src = tmp_path / "state.osm.pbf"
    _sample(src)
    clip = tmp_path / "clip.osm.pbf"
    G.clip(src, BBOX, clip, QUERY)
    calls = []
    monkeypatch.setattr(G, "campus_extract", lambda rid, bbox, query, offline=False: calls.append(rid) or clip)
    monkeypatch.setattr(oc, "_download_overpass", lambda *a, **k: pytest.fail("live Overpass"))
    osm = cache.load("u_x", BBOX)                                         # no cache: the extract
    assert calls == ["u_x"] and {f.osm_id for f in osm.areas if f.tags.get("building")} == {10}
    hit = cache.path / U.overpass_cache_key("u_y", QUERY)
    hit.parent.mkdir(parents=True, exist_ok=True)
    hit.write_text('<osm version="0.6"/>')
    cache.load("u_y", BBOX)                                               # cache hit: no extract
    assert calls == ["u_x"]

    def no_extract(*a, **k):
        raise FileNotFoundError("no extract")
    monkeypatch.setattr(G, "campus_extract", no_extract)
    monkeypatch.delenv(overpass.LIVE_FLAG, raising=False)
    with pytest.raises(FileNotFoundError, match="live Overpass is off"):
        cache.load("u_z", BBOX)
    monkeypatch.setenv(overpass.LIVE_FLAG, "1")
    monkeypatch.setattr(oc, "_download_overpass", lambda q, path, **k: Path(path).write_text('<osm version="0.6"/>'))
    cache.load("u_z", BBOX)                                               # flag on: live, as the last resort


# ---------------------------------------------------------------- parity with a cached Overpass response
REAL = Path(__file__).resolve().parents[1] / "cache" / "geofabrik"
PARITY = [  # campus, Overpass cache file, extracts it needs (Dartmouth sits on the NH / VT line)
    ("wellesley", "u_wellesley_798018e91427fd9c.osm", ["massachusetts"]),
    ("dartmouth", "u_dartmouth_cef23218a9787e90.osm", ["new-hampshire", "vermont"]),
]


def parity(campus, cached_name, monkeypatch=None):
    """Buildings / landmarks / areas from the cached Overpass response vs the Geofabrik clip -> report dict."""
    import build_universities_zones as U
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    rows = {r["id"]: r for r in oc.load_config(U.UNIVERSITIES)["universities"]}
    import campus_config
    row = campus_config.campus_row(rows[campus], U.CAMPUSES)
    region = U.university_configs(row, oc.load_config(private=False)["regions"]["paloalto"])[0]
    bbox = tuple(region["bbox"])
    cached = next(p / cached_name for p in (oc.REPO / "build" / "university-cache" / "overpass", oc.CACHE)
                  if (p / cached_name).is_file())
    a = oc.load_osm(cached, bbox=bbox)
    b = oc.load_osm(G.campus_extract("u_" + campus, bbox, oc.overpass_query(bbox, campus=True)), bbox=bbox)

    def buildings(d):
        return {(f.osm_type, f.osm_id): f.geom for f in d.areas if "building" in f.tags}
    ba, bb = buildings(a), buildings(b)
    common = ba.keys() & bb.keys()
    moved = sum(1 for k in common if ba[k].symmetric_difference(bb[k]).area > 0.05 * ba[k].area)
    landmarks = [(lm["osm_type"], lm["osm_id"]) for lm in (row.get("landmarks") or []) if lm.get("osm_id")]
    return {"bbox": bbox,
            "buildings": (len(ba), len(bb)), "only_overpass": len(ba.keys() - bb.keys()),
            "only_geofabrik": len(bb.keys() - ba.keys()), "reshaped": moved,
            "area_m2_ratio": sum(g.area for g in bb.values()) / max(1e-12, sum(g.area for g in ba.values())),
            "landmarks_missing": [k for k in landmarks if k not in bb and k in ba],
            "areas": (len(a.areas), len(b.areas)), "lines": (len(a.lines), len(b.lines)),
            "nodes": (len(a.nodes), len(b.nodes))}


@pytest.mark.parametrize("campus,cached,states", PARITY)
def test_geofabrik_matches_cached_overpass(campus, cached, states, monkeypatch):
    if not (REAL / "index-v1.json").is_file() or not all((REAL / f"{s}-latest.osm.pbf").is_file() for s in states):
        pytest.skip("real Geofabrik extracts not downloaded")
    monkeypatch.setattr(G, "CACHE", REAL)
    try:
        r = parity(campus, cached)
    except StopIteration:
        pytest.skip("campus not in the Overpass cache")
    print(campus, json.dumps(r, default=str))
    n = r["buildings"][0]
    # OSM moved on between the cached Overpass response and today's extract: a few percent of edits, no losses
    assert r["only_overpass"] <= 0.03 * n and r["reshaped"] <= 0.03 * n
    assert 0.97 <= r["area_m2_ratio"] <= 1.03 and not r["landmarks_missing"]
