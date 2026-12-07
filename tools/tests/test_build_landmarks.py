"""Tests for tools/build_landmarks.py and the shipped tiered landmark sets (data/landmarks/*.json)."""
import json
import math
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

import build_landmarks as BL  # noqa: E402

CACHE = os.path.join(TOOLS, "cache")
HAVE_CACHE = os.path.exists(os.path.join(CACHE, "osm_zone_stanford.json"))
SETS = sorted(f for f in os.listdir(os.path.join(ROOT, "data", "landmarks")) if f.endswith(".json"))


def test_ring_centroid_precise_for_small_buildings():
    # a 20 x 10 m box at Stanford: the centroid must land in its middle (raw-coordinate shoelace was 100+ m off)
    lat0, lon0 = 37.4365, -122.1700
    dlat, dlon = 10 / 110574.0, 20 / (111320.0 * math.cos(math.radians(lat0)))
    ring = [(lat0, lon0), (lat0, lon0 + dlon), (lat0 + dlat, lon0 + dlon), (lat0 + dlat, lon0), (lat0, lon0)]
    la, lo, area = BL.ring_centroid(ring)
    assert abs(la - (lat0 + dlat / 2)) * 110574 < 0.05
    assert abs(lo - (lon0 + dlon / 2)) * 88400 < 0.05
    assert abs(area - 200) < 2


def test_build_from_fixture(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    els = [{"type": "node", "id": 1, "lat": 37.43, "lon": -122.17, "tags": {"name": "Statue"}},
           {"type": "way", "id": 2, "bounds": {"minlat": 37.42, "minlon": -122.18, "maxlat": 37.4201, "maxlon": -122.1799},
            "geometry": [{"lat": 37.42, "lon": -122.18}, {"lat": 37.42, "lon": -122.1799}, {"lat": 37.4201, "lon": -122.1799},
                         {"lat": 37.4201, "lon": -122.18}, {"lat": 37.42, "lon": -122.18}], "tags": {"name": "Hall"}}]
    (cache / "osm_zone_t.json").write_text(json.dumps({"elements": els}))
    cur = tmp_path / "t.json"
    cur.write_text(json.dumps({"zone": "t", "landmarks": [
        {"name": "Statue", "short": "S", "category": "art", "tier": 2, "radius": 15, "osm": "n1", "blurb": "b"},
        {"name": "Hall", "category": "dorm", "tier": 3, "radius": 20, "osm": "w2", "blurb": "c"},
        {"name": "Lawn", "category": "outdoors", "tier": 1, "radius": 50, "at": [37.41, -122.16], "blurb": "d"}]}))
    out = tmp_path / "out.json"
    recs = BL.build("t", str(cur), str(out), cache=str(cache), quiet=True)
    assert [r["name"] for r in recs] == ["Statue", "Hall", "Lawn"]
    assert recs[0]["icon"] == "art" and recs[1]["icon"] == "dorm" and recs[1]["short"] == "Hall"
    assert abs(recs[1]["lat"] - 37.42005) < 1e-6 and abs(recs[1]["lon"] + 122.17995) < 1e-6
    assert json.load(open(out))["landmarks"][2]["lat"] == 37.41
    # unknown refs and categories fail loudly
    cur.write_text(json.dumps({"zone": "t", "landmarks": [
        {"name": "X", "category": "nope", "tier": 1, "radius": 5, "osm": "w999"}]}))
    with pytest.raises(SystemExit):
        BL.build("t", str(cur), str(tmp_path / "o2.json"), cache=str(cache), quiet=True)


@pytest.mark.parametrize("name", SETS)
def test_shipped_set(name):
    d = json.load(open(os.path.join(ROOT, "data", "landmarks", name)))
    lms = d["landmarks"]
    names = [l["name"] for l in lms]
    assert len(names) == len(set(names)), "duplicate names"
    for l in lms:
        assert l["category"] in BL.CATEGORIES and l["category"] != "home", l["name"]   # homes only in private files
        assert l["tier"] in (1, 2, 3) and 10 <= l["radius"] <= 200, l["name"]
        assert 0 < len(l["blurb"]) < 96 and 0 < len(l["short"]) < 20 and len(l["name"]) < 48, l["name"]
        assert l["blurb"].isascii() and l["name"].isascii(), l["name"]   # the 8 px font is ASCII
    # positions inside the zone's bounding box (with a margin for areas straddling its edge)
    zone = json.load(open(os.path.join(ROOT, "data", "zones", d["zone"], "zone.json")))
    lats = [p[0] for p in zone["polygon"]]
    lons = [p[1] for p in zone["polygon"]]
    inside = [l for l in lms if min(lats) - 0.003 <= l["lat"] <= max(lats) + 0.003 and
              min(lons) - 0.004 <= l["lon"] <= max(lons) + 0.004]
    assert len(inside) >= len(lms) - 2, "too many landmarks outside the zone"


def test_stanford_set_contents():
    d = json.load(open(os.path.join(ROOT, "data", "landmarks", "stanford.json")))
    by = {l["name"]: l for l in d["landmarks"]}
    assert 60 <= len(by) <= 120
    for n in ("Hoover Tower", "Main Quad", "Memorial Church", "Green Library", "The Oval", "White Plaza",
              "Tresidder Memorial Union", "Stanford Stadium", "Lake Lagunita"):
        assert by[n]["tier"] == 1, n
    assert by["Florence Moore Hall"]["short"] == "FloMo" and by["Memorial Church"]["short"] == "MemChu"
    assert by["The Coffee House"]["short"] == "CoHo" and by["Lake Lagunita"]["short"] == "Lake Lag"
    # the Claw sits in White Plaza, the Clock Tower beside it, MemChu at the head of the Quad
    def dist(a, b):
        return math.hypot((a["lat"] - b["lat"]) * 110574, (a["lon"] - b["lon"]) * 88400)
    assert dist(by["The Claw"], by["White Plaza"]) < 45
    assert dist(by["Memorial Church"], by["Main Quad"]) < 100
    assert dist(by["Hoover Tower"], by["Main Quad"]) > 250


@pytest.mark.skipif(not HAVE_CACHE, reason="OSM cache missing (tools/cache/osm_zone_stanford.json)")
def test_stanford_rebuild_matches(tmp_path):
    out = tmp_path / "stanford.json"
    BL.build("stanford", out_path=str(out), quiet=True)
    assert json.load(open(out)) == json.load(open(os.path.join(ROOT, "data", "landmarks", "stanford.json")))


def _osm_xml(order):
    """A square way (w1) and a relation (r1) whose outer ring is w1, with elements written in `order`."""
    pts = [(37.0, -122.0), (37.0, -121.999), (37.001, -121.999), (37.001, -122.0)]
    nodes = "".join('<node id="%d" lat="%r" lon="%r"/>' % (i + 1, la, lo) for i, (la, lo) in enumerate(pts))
    way = '<way id="1">' + "".join('<nd ref="%d"/>' % k for k in (1, 2, 3, 4, 1)) + "</way>"
    rel = '<relation id="1"><member type="way" ref="1" role="outer"/></relation>'
    parts = {"n": nodes, "w": way, "r": rel}
    return '<?xml version="1.0"?><osm>' + "".join(parts[k] for k in order) + "</osm>"


def test_osm_xml_fallback_independent_of_order(tmp_path):
    """Review 4 #18: node-first and reversed extracts give identical centroids and extents."""
    got = []
    for order in ("nwr", "rwn", "wrn"):
        p = tmp_path / ("x_%s.osm" % order)
        p.write_text(_osm_xml(order))
        idx = BL.index_osm_xml(str(p), {"w1", "r1", "n3"})
        assert set(idx) == {"w1", "r1", "n3"}, order
        got.append({k: (v[0], v[1], sorted(v[2])) for k, v in idx.items()})
    assert got[0] == got[1] == got[2]
    (la, lo), _, pts = got[0]["w1"]
    assert abs(la - 37.0005) < 1e-6 and abs(lo + 121.9995) < 1e-6 and len(pts) == 5


def test_osm_xml_partial_ring_skipped(tmp_path):
    """A way whose nodes are missing is skipped, not built from the nodes that happen to be there."""
    p = tmp_path / "partial.osm"
    p.write_text('<?xml version="1.0"?><osm><node id="1" lat="37" lon="-122"/>'
                 '<way id="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/></way></osm>')
    assert BL.index_osm_xml(str(p), {"w1"}) == {}
