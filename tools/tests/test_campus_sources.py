"""Campus building sources (tools/campus_sources.py, sim_import.py, campus_structures.py, the LiDAR roof fit):
id and footprint matching, LiDAR tier splits, the city-survey heuristics, yaml overrides, credits."""
import json
import math
from pathlib import Path
import sys

import numpy as np
import pytest
from shapely.geometry import Polygon, box
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_sources as S
import campus_structures
import sim_import
from campus_lidar import HeightSurface, ProjectedSurface
from zone_common import Proj

PROJ = Proj(40.0, -75.0)


def feature(identifier, geom, tags=None, kind="way", **extra):
    return {"id": identifier, "kind": kind, "xz": geom, "tags": dict(tags or {"building": "yes"}), **extra}


def rings(geom):
    """Shapely polygon in zone metres -> source rings in (lat, lon)."""
    out = []
    for ring in [geom.exterior, *geom.interiors]:
        x, z = np.asarray(ring.coords).T
        lat, lon = PROJ.inv(x, z)
        out.append(list(zip(lat.tolist(), lon.tolist())))
    return out


def record(geom=None, osm=None, height=20.0, **kw):
    rec = {"osm": osm, "rings": rings(geom) if geom is not None else None, "parts": None, "height": height,
           "min_height": None, "roof_shape": None, "roof_height": None, "wall_colour": None, "roof_colour": None}
    rec.update(kw)
    return rec


@pytest.fixture
def loaders(monkeypatch):
    table = {}
    monkeypatch.setattr(S, "LOADERS", {name: (lambda name=name, **_: table[name]) for name in ("sim", "survey")})
    monkeypatch.setattr(S, "MODES", {"survey": "coverage"})
    return table


def test_osm_id_match_sets_osm_style_tags(loaders):
    loaders["sim"] = [record(osm="w/1", height=28.98, roof_shape="hipped", roof_height=9.53,
                             wall_colour="#dcd7cc", roof_colour="#b5b3b7", wall_material="stone")]
    f = feature(1, box(0, 0, 40, 20), {"building": "university", "roof:colour": "#112233"})
    out, stats = S.apply({"sources": [{"name": "sim", "colours": "all"}]}, [f], PROJ, log=lambda *_: None)
    tags = out[0]["tags"]
    assert tags["height"] == "28.98" and tags["roof:shape"] == "hipped" and tags["roof:height"] == "9.53"
    assert tags["roof:colour"] == "#112233"          # OSM's own colour wins
    assert tags["building:colour"] == "#dcd7cc" and tags["building:material"] == "stone"
    assert tags["_src"] == "sim" and stats["sim"]["by_id"] == 1


def test_mapped_special_roof_shape_is_kept(loaders):
    loaders["sim"] = [record(osm="w/2", roof_shape="hipped", roof_height=4)]
    f = feature(2, box(0, 0, 20, 20), {"building": "yes", "roof:shape": "dome"})
    out, _ = S.apply({"sources": ["sim"]}, [f], PROJ, log=lambda *_: None)
    assert out[0]["tags"]["roof:shape"] == "dome" and out[0]["tags"]["height"] == "20.00"


def test_lidar_tiers_split_a_building_without_osm_parts(loaders):
    g = box(0, 0, 60, 20)
    parts = [record(box(0, 0, 40, 20), height=22.7), record(box(40, 0, 60, 20), height=26.7)]
    loaders["sim"] = [dict(record(osm="w/3", height=26.7), parts=parts)]
    out, stats = S.apply({"sources": ["sim"]}, [feature(3, g)], PROJ, log=lambda *_: None)
    assert stats["sim"]["split"] == 1 and len(out) == 2
    assert sorted(float(f["tags"]["height"]) for f in out) == [22.7, 26.7]
    assert sum(f["xz"].area for f in out) == pytest.approx(g.area, rel=1e-3)
    assert all(f["outline"].equals(g) and f["id"] == 3 for f in out)


def test_pinned_landmark_takes_the_roof_but_is_not_split(loaders):
    parts = [record(box(0, 0, 10, 10), height=76.6), record(box(2, 2, 8, 8), height=82.2)]
    loaders["sim"] = [dict(record(osm="w/4", height=82.2), parts=parts)]
    out, _ = S.apply({"sources": ["sim"]}, [feature(4, box(0, 0, 10, 10))], PROJ, log=lambda *_: None,
                     pinned={("way", 4): {}})
    assert len(out) == 1 and out[0]["tags"]["height"] == "82.20"


def test_footprint_match_by_iou_containment_and_coverage(loaders):
    loaders["sim"] = [
        record(box(0.5, 0.5, 30, 20), height=17),            # IoU ~ 0.95 with feature 5
        record(box(100, 0, 160, 20), height=24),             # a terrace block containing house 6
        record(box(200, 0, 215, 20), height=10), record(box(215, 0, 230, 20), height=14),   # tiles feature 7
    ]
    feats = [feature(5, box(0, 0, 30, 20)), feature(6, box(110, 2, 118, 18)), feature(7, box(200, 0, 230, 20)),
             feature(8, box(400, 0, 420, 20))]
    out, stats = S.apply({"sources": ["sim"]}, feats, PROJ, log=lambda *_: None)
    h = {f["id"]: f["tags"].get("height") for f in out}
    assert h[5] == "17.00" and h[6] == "24.00" and h[7] == "12.00" and h[8] is None
    assert stats["sim"]["by_overlap"] == 3


def test_city_survey_flat_pitched_and_tower(loaders):
    loaders["survey"] = [
        record(box(0, 0, 30, 20), height=20.0, eave=19.6),        # flat
        record(box(100, 0, 112, 10), height=12.0, eave=8.0),      # 4 m rise over a 10 m wide house: gabled
        record(box(200, 0, 260, 40), height=40.0, eave=18.0),     # a tower over part of a wide block
    ]
    feats = [feature(1, box(0, 0, 30, 20)), feature(2, box(100, 0, 112, 10)), feature(3, box(200, 0, 260, 40)),
             feature(4, box(0, 0, 30, 20), {"building": "yes", "height": "33"})]
    out, _ = S.apply({"sources": ["survey"]}, feats, PROJ, log=lambda *_: None)
    t = {f["id"]: f["tags"] for f in out if "_src" in f["tags"] or "height" in f["tags"]}
    assert t[1]["roof:shape"] == "flat" and float(t[1]["height"]) == pytest.approx(20.0)
    assert t[2]["roof:shape"] == "gabled" and float(t[2]["roof:height"]) == pytest.approx(4.0)
    assert t[3]["roof:shape"] == "flat" and float(t[3]["height"]) == pytest.approx(18.0 + 6.0)
    assert t[4]["height"] == "33" and "_src" not in t[4]   # OSM's mapped height stays


def test_survey_steep_roof_mapped_pitched_in_osm_stays_pitched(loaders):
    # Straus Hall: a 7.9 m slate rise over a 12 m deep dorm is too steep for an unmapped roof (a penthouse), but OSM
    # maps it gabled, so it keeps its roof; an untagged footprint with the same survey is still a tower over a box
    loaders["survey"] = [record(box(0, 0, 60, 12), height=17.7, eave=9.8), record(box(100, 0, 160, 12), height=17.7, eave=9.8)]
    feats = [feature(1, box(0, 0, 60, 12), {"building": "yes", "roof:shape": "gabled"}),
             feature(2, box(100, 0, 160, 12))]
    out, _ = S.apply({"sources": ["survey"]}, feats, PROJ, log=lambda *_: None)
    t = {f["id"]: f["tags"] for f in out}
    assert t[1]["roof:shape"] == "gabled" and float(t[1]["roof:height"]) == pytest.approx(7.9)
    assert t[2]["roof:shape"] == "flat" and float(t[2]["height"]) == pytest.approx(9.8 + 0.4 * 7.9)


def test_survey_disagreeing_with_osm_levels_is_ignored(loaders):
    loaders["survey"] = [record(box(0, 0, 30, 30), height=63.0, eave=56.0)]
    feats = [feature(1, box(0, 0, 30, 30), {"building": "yes", "building:levels": "4"}),
             feature(2, box(0, 0, 30, 30), {"building": "parking"})]
    out, _ = S.apply({"sources": ["survey"]}, feats, PROJ, log=lambda *_: None)
    assert all("_src" not in f["tags"] for f in out)


def test_yaml_overrides_beat_sources_and_finish_only_rows(loaders):
    loaders["sim"] = [record(osm="w/1", height=9.0), record(osm="w/2", height=14.0)]
    cfg = {"sources": ["sim"], "building_overrides": [
        {"osm": "w/1", "height": 21.6, "roof_shape": "hipped", "roof_height": 4.1, "wall_colour": "#8A4A36"},
        {"osm": "w/2", "wall_colour": "#9C5A44", "wall_material": "brick"}]}
    out, stats = S.apply(cfg, [feature(1, box(0, 0, 20, 20)), feature(2, box(50, 0, 70, 20))], PROJ, log=lambda *_: None)
    a, b = out[0]["tags"], out[1]["tags"]
    assert a["height"] == "21.60" and a["building:colour"] == "#8A4A36" and a["_src"] == "overrides"
    assert b["building:colour"] == "#9C5A44" and b["building:material"] == "brick" and b["height"] == "14.00"
    with pytest.raises(ValueError):
        S.yaml_overrides({"building_overrides": [{"osm": "way 5", "height": 3}]})


def test_credits_toast_and_lines():
    cfg = {"credits": [{"name": "Berkeley Simulator", "author": "rikh1l", "url": "https://berkeley-simulator.pages.dev",
                        "data": "heights"}, {"name": "Environment Agency", "toast": "Environment Agency"}]}
    c = S.credits(cfg, "© OpenStreetMap contributors (ODbL); elevation: USGS 3DEP")
    assert c["toast"] == "Data: OpenStreetMap, USGS 3DEP, Berkeley Simulator by rikh1l, Environment Agency"
    assert c["lines"][0].startswith("Map data: OpenStreetMap") and "berkeley-simulator.pages.dev" in c["lines"][2]
    assert S.credits({}, "elevation: SRTM")["toast"] == "Data: OpenStreetMap"


def _surface(tmp_path, roof):
    """A 60 x 60 m DSM/DTM pair (1 m cells) around the projection origin with `roof` raised on flat ground."""
    proj = Proj(40, -75)
    north, west = proj.inv(-30, -30)
    south, east = proj.inv(30, 30)
    bbox = [float(v) for v in (west, south, east, north)]
    terrain = np.full((60, 60), 50.0, np.float32)
    dsm = terrain.copy()
    zz, xx = np.mgrid[0:60, 0:60] + 0.5 - 30
    dsm += roof(xx, zz).astype(np.float32)
    for name, data in (("dtm", terrain), ("dsm", dsm)):
        path = tmp_path / f"u_t_{name}.tif"
        tifffile.imwrite(path, data)
        path.with_suffix(".json").write_text(json.dumps({"bbox": bbox, "source": "point_cloud"}))
    return ProjectedSurface(HeightSurface.load(tmp_path, "u_t", None), proj)


def test_lidar_roof_fit_gable_hip_and_flat(tmp_path):
    inside = lambda x, z: (np.abs(x) < 15) & (np.abs(z) < 6)
    gable = _surface(tmp_path, lambda x, z: np.where(inside(x, z), 8 + 0.6 * (6 - np.abs(z)), 0))
    fit = gable.roof(box(-15, -6, 15, 6))
    assert fit["shape"] == "gabled" and fit["height"] == pytest.approx(11.6, abs=0.4)
    assert fit["pitch_deg"] == pytest.approx(math.degrees(math.atan(0.6)), abs=3)
    flat = _surface(tmp_path, lambda x, z: np.where(inside(x, z), 12.0, 0))
    assert flat.roof(box(-15, -6, 15, 6))["shape"] == "flat"
    hip_d = lambda x, z: np.minimum(15 - np.abs(x), 6 - np.abs(z))
    hip = _surface(tmp_path, lambda x, z: np.where(inside(x, z), 7 + 0.7 * np.clip(hip_d(x, z), 0, None), 0))
    assert hip.roof(box(-15, -6, 15, 6))["shape"] == "hipped"
    assert flat.roof(box(-29, 20, -25, 24)) is None        # bare ground: no building there


def test_sim_loaders_parse_published_formats(tmp_path, monkeypatch):
    import gzip
    root = tmp_path / "sims"
    (root / "berkeley").mkdir(parents=True)
    data = {"styles": ["classical", "brick"], "b": [
        ["w/9", 0, 87.0, "dcd7cc", "b5b3b7", 0, 5, [[19.45, 1, 28.98, 24.9, -1.86, [0, 0, 400, 0, 400, 200, 0, 200], []]]],
        ["w/10", 1, 90.0, "8a4a36", "bfc4ca", 0, 4, [[10, 0, 0, 0, 0, [0, 0, 100, 0, 100, 100], []],
                                                     [14, 0, 0, 0, 0, [100, 0, 200, 0, 200, 100], []]]]]}
    with gzip.open(root / "berkeley" / "buildings.json.gz", "wt") as fh:
        json.dump(data, fh)
    for name in ("roofs.json.gz", "manifest.json"):
        (root / "berkeley" / name).write_text("{}")
    monkeypatch.setattr(sim_import, "CACHE", root)
    recs = {r["osm"]: r for r in sim_import.berkeley(offline=True)}
    assert recs["w/9"]["height"] == 28.98 and recs["w/9"]["roof_shape"] == "hipped" and recs["w/9"]["wall_material"] == "stone"
    assert recs["w/10"]["parts"] and [p["height"] for p in recs["w/10"]["parts"]] == [10, 14]
    with pytest.raises(FileNotFoundError):
        sim_import.princeton(offline=True)


def test_structures_build_meshes_and_colliders():
    class Flat:
        @staticmethod
        def y_at(x, z):
            return np.asarray(10.0 + 0.1 * np.asarray(z) * 0, float) if np.ndim(x) else 10.0 + 0.05 * float(x)

    specs = [{"name": "Gate", "type": "gate", "at": {"lat": 40.0, "lon": -75.0}, "parameters": {"width_m": 12}},
             {"name": "Seats", "type": "amphitheatre", "at": {"lat": 40.0005, "lon": -75.0}, "yaw_deg": "uphill"},
             {"name": "C", "type": "hill_letter", "at": {"lat": 40.001, "lon": -75.0}},
             {"name": "Fountain", "type": "fountain", "at": {"lat": 40.0015, "lon": -75.0}},
             {"name": "Memorial", "type": "memorial", "at": {"lat": 40.002, "lon": -75.0}}]
    out = campus_structures.build(specs, Flat, PROJ, log=lambda *_: None)
    assert [o["report"]["type"] for o in out] == ["gate", "amphitheatre", "hill_letter", "fountain", "memorial"]
    assert all(len(o["mesh"].arrays()[0]) > 0 for o in out)
    assert len(out[0]["colliders"]) == 4 and out[1]["colliders"] == [] and len(out[4]["colliders"]) == 1
    with pytest.raises(ValueError):
        campus_structures.build([{"name": "x", "type": "pyramid", "at": {"lat": 40, "lon": -75}}], Flat, PROJ)
