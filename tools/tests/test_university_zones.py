"""Offline university pipeline checks using generated OSM XML and tiny GeoTIFFs."""
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import requests
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_universities_zones as U
import osm_common as oc
import pack
import pnfmt as F
import university_dem as D
from zone_common import Proj
from build_zone import Zone


@pytest.fixture
def campus_osm():
    root = ET.Element("osm", version="0.6")
    proj = Proj(42.1, -71.1)
    nodes, ways = [], []

    def node(x, z, tags=None):
        lat, lon = proj.inv(x, z)
        element = ET.Element("node", id=str(len(nodes) + 1), lat=f"{lat:.7f}", lon=f"{lon:.7f}")
        for k, v in (tags or {}).items():
            ET.SubElement(element, "tag", k=k, v=v)
        nodes.append(element)
        return element.get("id")

    def way(coords, tags, closed=False):
        element = ET.Element("way", id=str(1000 + len(ways)))
        refs = [node(x, z) for x, z in coords]
        for ref in refs + refs[:int(closed)]:
            ET.SubElement(element, "nd", ref=ref)
        for k, v in tags.items():
            ET.SubElement(element, "tag", k=k, v=v)
        ways.append(element)

    way([(-7, -7), (7, -7), (7, 7), (-7, 7)],
        {"building": "university", "roof:shape": "gabled", "roof:height": "3"}, closed=True)
    way([(-70, 0), (70, 0)], {"highway": "footway"})  # closest point is just outside the building
    way([(-70, 3), (70, 3)], {"highway": "footway", "foot": "private"})
    way([(-70, -25), (70, -25)], {"highway": "residential"})
    way([(36, 24), (58, 24), (58, 55), (36, 55)], {"natural": "water"}, closed=True)
    node(22, 30, {"natural": "tree"})
    node(26, 24, {"amenity": "bench"})
    way([(-42, 24), (-34, 24), (-34, 32), (-42, 32)], {"amenity": "fountain"}, closed=True)
    # Concentrate mapped buildings in one corner to exercise both near and far fitting.
    for x in range(12, 70, 6):
        for z in range(-72, -29, 6):
            way([(x, z), (x + 4, z), (x + 4, z + 4), (x, z + 4)], {"building": "university"}, closed=True)
    root.extend(nodes + ways)
    return ET.tostring(root)


def test_merge_manifest_preserves_entries():
    old = {"format": 1, "regions": ["existing_map", "u_old"], "zones": ["existing_zone"], "extra": 42}
    new = U.merge_manifest(old, ["u_old", "u_new", "u_new"])
    assert new == {"format": 1, "regions": ["existing_map", "u_old", "u_new"],
                   "zones": ["existing_zone", "u_old", "u_new"], "extra": 42}
    assert old["zones"] == ["existing_zone"]


def test_catalogue_configs():
    rows = oc.load_config(U.UNIVERSITIES)["universities"]
    paloalto = oc.load_config()["regions"]["paloalto"]
    assert len({row["id"] for row in rows}) == len(rows) == 82
    for row in rows:
        region, zone, _ = U.university_configs(row, paloalto)
        assert region["data_zooms"] == [12, 14, 16]
        assert zone["region"] == f"u_{row['id']}"
        assert zone["radius_m"] == 1000
        assert len(zone["polygon"]) == 32
        projection = Proj(*zone["origin"])
        w, s, e, n = region["bbox"]
        x0, z0 = projection.fwd(n, w)
        x1, z1 = projection.fwd(s, e)
        assert (x1 - x0, z1 - z0) == pytest.approx((4000, 4000))
    disk = Zone(zone["region"], zone, Path("."))
    assert (0, 0) in disk.chunks()
    assert (7, 7) not in disk.chunks()


def test_build_resume_and_budgets(tmp_path, monkeypatch, campus_osm):
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.json").write_text('{"format":1,"regions":["existing"],"zones":["existing"]}')
    private = data / "private"
    private.mkdir()
    (private / "manifest.json").write_text('{"format":1,"regions":["example_private"],"zones":["example_private"]}')
    row = dict(id="sample-campus", name="Sample University", where="Example State", lat=42.1, lon=-71.1,
               radius_m=100, abbr="SU", colors=["#A01D30"], airport="TST", airport_ll=[42.2, -71.2])
    cfg = tmp_path / "schools.yaml"
    cfg.write_text(json.dumps({"universities": [row]}))
    monkeypatch.setattr(U, "UNIVERSITIES", cfg)
    monkeypatch.setattr(oc, "REPO", tmp_path)
    monkeypatch.setattr(U, "PAK_BUDGET", 265_000)
    monkeypatch.setattr(D, "load_dem", lambda *args, **kwargs: D.FlatDem())
    requests_made = []

    def download(query, path, **kwargs):
        requests_made.append(query)
        path.write_bytes(campus_osm)

    monkeypatch.setattr(oc, "_download_overpass", download)
    monkeypatch.setenv("PN_LIVE_OVERPASS", "1")      # the stub stands in for live Overpass
    args = ["--cache-dir", str(tmp_path / "cache")]
    assert U.main(["--only", "sample-campus", *args]) == 0
    assert len(requests_made) == 1
    rid = "u_sample-campus"
    region_dir, zone_dir = data / "regions" / rid, data / "zones" / rid
    zone = json.loads((zone_dir / "zone.json").read_text())
    region = json.loads((region_dir / "region.json").read_text())
    assert zone["category"] == "university"
    assert len(zone["vehicles"]) == 1
    assert zone["region"] == region["id"] == rid
    assert zone["where"] == row["where"]
    assert zone["origin"] == [row["lat"], row["lon"]]
    assert zone["airport_ll"] == row["airport_ll"]
    assert zone["home"] != zone["origin"]
    x, z = Proj(*zone["origin"]).fwd(*zone["home"])
    assert [x, z] == pytest.approx(zone["default_spawn"][:2])
    assert abs(x) == pytest.approx(8.5, abs=0.03)
    assert abs(z) < 0.01
    assert region["data_zooms"] == [12, 14, 16]
    assert "OpenStreetMap" in region["attribution"]
    assert "flat terrain" in zone["attribution"]

    tile_pak, chunk_pak = region_dir / "tiles.pak", zone_dir / "chunks.pak"
    assert tile_pak.stat().st_size + chunk_pak.stat().st_size <= U.PAK_BUDGET
    tile_kind, tiles = F.read_pak(tile_pak)
    assert tile_kind == F.PAK_KIND_TILES and {key[0] for key in tiles} == {12, 14, 16}
    chunk_kind, chunks = F.read_chunk_pak(chunk_pak)
    assert chunk_kind == F.PAK_KIND_CHUNKS and len(chunks) == 4
    _, entries = F.read_pak(chunk_pak)
    for key, chunk in chunks.items():
        assert int.from_bytes(chunk[14:16], "little") == F.ROOF_MINOR
        assert entries[(*key[:2], F.ROOF_KEY)].startswith(b"PNRF")
    seen_kinds = set()
    near_max, far_max = 0, 0
    for blob in chunks.values():
        _, submeshes, _ = F.decode_chunk(blob, with_lod=True)
        seen_kinds.update(sm[0] for sm in submeshes)
        near_max = max(near_max, sum(len(sm[1]) // 3 for sm in submeshes if sm[2] in (0, 1)))
        far_max = max(far_max, sum(len(sm[1]) // 3 for sm in submeshes if sm[2] in (0, 2)))
        assert any(sm[0] == F.SUB_TERRAIN and sm[2] == 2 for sm in submeshes)
    assert 600 < near_max <= 5000
    assert 500 < far_max <= 700
    assert {F.SUB_GROUND, F.SUB_BUILDING, F.SUB_WATER, F.SUB_TREE} <= seen_kinds
    assert (zone_dir / "height.bin").read_bytes().startswith(b"PNHF")
    report = json.loads((zone_dir / "report.json").read_text())
    assert report["walkability"]["spawn_free"]
    assert report["textured_triangles"]
    assert report["props"]["fountain_area"] == 1
    assert report["props"]["bench_osm"] == 1
    assert "source" in report["building_heights"][0]
    totals = json.loads((data / "university_pack_totals.json").read_text())
    assert totals["total_pak_bytes"] == tile_pak.stat().st_size + chunk_pak.stat().st_size

    manifest = json.loads((data / "manifest.json").read_text())
    assert manifest == {"format": 1, "regions": ["existing", rid], "zones": ["existing", rid]}
    assert pack.build_manifest(data, {"regions": {}, "zones": {}})["zones"] == [rid]
    index = json.loads((data / "universities.json").read_text())["universities"]
    assert index[0]["region"] == index[0]["zone"] == rid

    mtime = chunk_pak.stat().st_mtime_ns
    assert U.main(["--all", "--offline", *args]) == 0
    assert chunk_pak.stat().st_mtime_ns == mtime
    assert U.main(["--all", "--force", *args]) == 0
    assert chunk_pak.stat().st_mtime_ns > mtime
    assert len(requests_made) == 1
    (zone_dir / "height.bin").unlink()
    assert U.main(["--all", "--offline", *args]) == 0
    assert (zone_dir / "height.bin").is_file()
    assert len(requests_made) == 1

    reference = tmp_path / "reference"
    opts = ["--all", "--offline", "--reference-dir", str(reference), *args]
    assert U.main(["--stage", "reference", *opts]) == 0
    assert (reference / "reference_todo.md").read_text().count("maps/@?") == 6
    photos = reference / "screenshots" / row["id"]
    photos.mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (640, 400), (25, 50, 75)).save(photos / "spot_01.png")
    assert U.main(["--stage", "compare", *opts]) == 0
    with Image.open(reference / "compare" / row["id"] / "spot_01.png") as pair:
        assert pair.size == (1280, 400)
        assert pair.getpixel((12, 12)) == (25, 50, 75)
    comparison = json.loads((reference / "compare.json").read_text())[row["id"]]
    assert comparison[0]["screenshot"] is True and comparison[1]["screenshot"] is False

    from walkability import analyze, summary
    checked = analyze(rid, zone_dir)
    assert checked["paths_checked"], "walkability uses the builder's custom Overpass directory"
    for path in (tmp_path / "cache" / "overpass").glob("*.osm"):
        path.unlink()
    unchecked = analyze(rid, zone_dir)
    assert not unchecked["paths_checked"] and "paths unchecked" in summary(unchecked)
    assert unchecked["enclosed_courtyards"] == []
    (zone_dir / "height.bin").unlink()
    # A failed rebuild must not leave either generated manifest entry selectable.
    assert U.main(["--all", "--offline", *args, "--read-cache-dir", str(tmp_path / "unused")]) == 1
    manifest = json.loads((data / "manifest.json").read_text())
    assert manifest["zones"] == manifest["regions"] == ["existing"]
    index = json.loads((data / "universities.json").read_text())["universities"]
    assert "zone" not in index[0] and "region" not in index[0]
    # A full zone explicitly linked by a catalogue row is outside generated readiness checks.
    U.publish_indexes(data, [dict(row, zone="existing", region="existing")])
    full = json.loads((data / "universities.json").read_text())["universities"][0]
    assert full["zone"] == full["region"] == "existing"


@pytest.mark.parametrize("cached", [False, True], ids=["cache-miss", "cache-hit"])
def test_offline_build_uses_only_cached_optional_sources(tmp_path, monkeypatch, campus_osm, cached):
    import downloads
    import naip
    import overture
    import sim_import

    uid = "sample-campus"
    rid = f"u_{uid}"
    row = dict(id=uid, name="Sample University", where="Example State", lat=42.1, lon=-71.1,
               radius_m=100, abbr="SU", colors=["#A01D30"], airport="TST", airport_ll=[42.2, -71.2],
               sources=["cambridge_gis"], naip_roofs=True, overture_fill=True)
    catalogue = tmp_path / "schools.yaml"
    catalogue.write_text(json.dumps({"universities": [row]}))
    monkeypatch.setattr(U, "UNIVERSITIES", catalogue)
    monkeypatch.setattr(D, "load_dem", lambda *args, **kwargs: D.FlatDem())
    monkeypatch.delenv("PN_WORLDCRAFT_OFF", raising=False)

    cache = tmp_path / "cache"
    (cache / "overpass").mkdir(parents=True)
    paloalto = oc.load_config(private=False)["regions"]["paloalto"]
    region, _, _ = U.university_configs(row, paloalto)
    key = U.overpass_cache_key(rid, oc.overpass_query(region["bbox"], campus=True))
    (cache / "overpass" / key).write_bytes(campus_osm)
    monkeypatch.setattr(sim_import, "CACHE", cache / "sims")
    monkeypatch.setattr(overture, "CACHE", cache / "overture")
    monkeypatch.setattr(overture, "EXT_DIR", cache / "duckdb_ext")
    monkeypatch.setattr(naip, "CACHE", cache / "naip")

    def unexpected_download(*args, **kwargs):
        pytest.fail("An offline campus build tried to fetch optional source data")

    monkeypatch.setattr(downloads, "download_file", unexpected_download)
    monkeypatch.setitem(sys.modules, "duckdb", SimpleNamespace(connect=unexpected_download))
    monkeypatch.setattr(naip, "_export", unexpected_download)

    if cached:
        cambridge = sim_import.CACHE / "cambridge_gis" / "BASEMAP_Buildings.geojson"
        geojson = json.dumps({"type": "FeatureCollection", "features": []})
        for path in (cambridge, overture.cache_path(uid)):
            path.parent.mkdir(parents=True)
            path.write_text(geojson)
        tif, meta = naip.cache_paths(uid)
        tif.parent.mkdir(parents=True)
        tifffile.imwrite(tif, np.full((32, 32, 4), 128, dtype=np.uint8), photometric="rgb")
        meta.write_text(json.dumps({"grid": "square_degree", "bbox": region["bbox"]}))

    data = tmp_path / "data"
    assert U.main(["--only", uid, "--offline", "--jobs", "1", "--cache-dir", str(cache),
                   "--read-cache-dir", str(cache), "--data-dir", str(data)]) == 0
    sources = json.loads((data / "zones" / rid / "report.json").read_text())["building_sources"]
    gis = sources["cambridge_gis"]
    buildings = sources["worldcraft"]["overture"]
    imagery = sources["worldcraft"]["naip"]
    if cached:
        assert gis["records"] == buildings["records"] == 0
        assert imagery["buildings"] > 0
    else:
        assert all("is not cached" in source["error"] for source in (gis, buildings, imagery))


def test_parallel_builds_match_serial_pack_hashes(tmp_path, monkeypatch, campus_osm):
    if U.worker_limit(3, 2) == 1:
        pytest.skip("insufficient memory for parallel builds")
    monkeypatch.setenv(D.ALLOW_FLAT, "1")          # the fixture campuses have no cached elevation
    row = dict(id="sample-campus", name="Sample University", where="Example State", lat=42.1, lon=-71.1,
               radius_m=100, abbr="SU", colors=["#A01D30"], airport="TST", airport_ll=[42.2, -71.2])
    rows = [row, dict(row, id="second-campus", name="Second University")]
    catalogue = tmp_path / "schools.yaml"
    catalogue.write_text(json.dumps({"universities": rows}))
    monkeypatch.setattr(U, "UNIVERSITIES", catalogue)
    cache = tmp_path / "cache"
    (cache / "overpass").mkdir(parents=True)
    paloalto = oc.load_config(private=False)["regions"]["paloalto"]
    for school in rows:
        region, _, _ = U.university_configs(school, paloalto)
        rid = f"u_{school['id']}"
        key = U.overpass_cache_key(rid, oc.overpass_query(region["bbox"], campus=True))
        (cache / "overpass" / key).write_bytes(campus_osm)
    args = ["--offline", "--cache-dir", str(cache), "--read-cache-dir", str(cache)]

    def hashes(output):
        return {path.relative_to(output): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in output.rglob("*") if path.suffix in (".pak", ".bin")}

    serial = tmp_path / "serial"
    assert U.main(["--all", "--jobs", "1", "--data-dir", str(serial), *args]) == 0
    expected = hashes(serial)
    for school in rows:
        rid = f"u_{school['id']}"
        assert Path("regions", rid, "tiles.pak") in expected
        for name in ("chunks.pak", "height.bin", "lights.bin", "nav.bin"):
            assert Path("zones", rid, name) in expected

    chunks = tmp_path / "parallel-chunks"
    assert U.main(["--only", row["id"], "--jobs", "3", "--data-dir", str(chunks), *args]) == 0
    assert hashes(chunks) == {path: digest for path, digest in expected.items() if "u_sample-campus" in path.parts}

    campuses = tmp_path / "parallel-campuses"
    assert U.main(["--all", "--jobs", "3", "--data-dir", str(campuses), *args]) == 0
    assert hashes(campuses) == expected
    for filename in ("manifest.json", "universities.json", "university_pack_totals.json"):
        assert (campuses / filename).read_bytes() == (serial / filename).read_bytes()


def test_elevation_fallback_and_cache(tmp_path, monkeypatch):
    calls = []

    def unavailable(*args, **kwargs):
        calls.append("3DEP")
        raise requests.ConnectionError("unavailable")

    bbox = (-5.3, 52.4, -5.1, 52.6)
    monkeypatch.setattr(D, "fetch_export", unavailable)
    name = D.tile_name(52, -6)
    assert name == "Copernicus_DSM_COG_10_N52_00_W006_00_DEM"
    path = tmp_path / f"{name}.tif"
    tifffile.imwrite(path, np.arange(16, dtype=np.float32).reshape(4, 4), extratags=[
        (33550, 'd', 3, (0.25, 0.25, 0), False),
        (33922, 'd', 6, (0, 0, 0, -6, 53, 0), False),
        (34735, 'H', 8, (1, 1, 0, 1, 1025, 0, 1, 2), False),
    ])
    dem = D.load_dem("sample", bbox, "GB", tmp_path, offline=True)
    assert dem.source == D.COPERNICUS_SOURCE
    assert float(dem.sample(52.5, -5.25)) == pytest.approx(11)
    assert calls == []
    dem = D.load_dem("sample", bbox, "US", tmp_path)
    assert dem.source == D.COPERNICUS_SOURCE and calls == ["3DEP"]
    assert D.load_dem("sample", bbox, "GB", tmp_path / "empty", offline=True).source == "flat terrain"


def test_offline_us_campus_without_cached_elevation_fails_instead_of_flat(tmp_path, monkeypatch):
    """An offline build of a new US campus (no cached 3DEP raster, no Copernicus tile) must fail loudly rather than
    publish a pack on flat ground; outside the US flat stays the offline fallback."""
    bbox = (-75.39, 40.60, -75.37, 40.61)
    with pytest.raises(FileNotFoundError, match="without --offline"):
        D.load_dem("u_new", bbox, "US", tmp_path / "empty", offline=True)
    assert D.load_dem("u_new", bbox, "GB", tmp_path / "empty", offline=True).source == "flat terrain"
    monkeypatch.setenv(D.ALLOW_FLAT, "1")
    assert D.load_dem("u_new", bbox, "US", tmp_path / "empty", offline=True).source == "flat terrain"


def test_publish_night_lights_and_freshness(tmp_path):
    """Review 4 #1: lights.bin is published with the pack, replaces a stale copy, and gates 'already built'."""
    import struct
    import zone_lights as L
    data, rid = tmp_path / "data", "u_lamp"

    def stage(points):
        st = tmp_path / f"stage{len(points)}"
        for sub, files in (("region", ("tiles.pak", "region.json")),
                           ("zone", ("chunks.pak", "height.bin", "report.json", "source.json", "zone.json"))):
            (st / sub).mkdir(parents=True)
            for f in files:
                (st / sub / f).write_bytes(b"x")
        L.write_lights(str(st / "zone" / "lights.bin"), points)
        return st

    def published_count():
        return struct.unpack_from("<I", (data / "zones" / rid / "lights.bin").read_bytes(), 8)[0]

    U.publish_staged(stage([L.light_point("street", 1, 5, 2, 0)]), data, rid, "source.json")
    assert published_count() == 1 and U.already_built(data, rid)
    U.publish_staged(stage([]), data, rid, "source.json")          # rebuilt without the lamp
    assert published_count() == 0
    (data / "zones" / rid / "lights.bin").unlink()                  # a pack from before the night lights
    assert not U.already_built(data, rid)


def _snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _staged_pack(root, *, nav=True, extra=(), drop=(), source="source.json"):
    """A complete stage (region + zone) for publish_staged, minus `drop`, plus `extra` zone files."""
    from zone_nav import KIND_WALK, write_nav
    import zone_lights as L

    for sub, files in (("region", ("tiles.pak", "region.json")),
                       ("zone", ("chunks.pak", "height.bin", "report.json", source, "zone.json", *extra))):
        (root / sub).mkdir(parents=True, exist_ok=True)
        for name in files:
            (root / sub / name).write_bytes(root.name.encode())
    L.write_lights(str(root / "zone" / "lights.bin"), [])
    if nav:
        write_nav(root / "zone" / "nav.bin", [(0, 0), (2, 0)], {0: 0, 1: 0}, {}, [(0, 1, KIND_WALK, 2, 0)], False)
    for name in drop:
        (root / name).unlink()
    return root


def test_publish_swaps_whole_pack_and_never_breaks_the_live_one(tmp_path):
    """Publication validates the stage first and swaps whole directories: an incomplete or corrupt stage
    leaves the previous pack byte for byte; a stage without nav.bin drops the old graph (review 5 #5) but
    keeps files the build does not produce (ambient.json, water.bin from their own tools)."""
    data, rid = tmp_path / "data", "u_swap"
    U.publish_staged(_staged_pack(tmp_path / "first", extra=("water.bin",)), data, rid, "source.json")
    zone = data / "zones" / rid
    (zone / "ambient.json").write_text("{}")
    assert U.navigation_outcome(zone) == "graph" and U.university_ready(data, rid)
    before = _snapshot(data)
    broken = {
        "no_lights": dict(drop=("zone/lights.bin",)),
        "no_source": dict(drop=("zone/source.json",)),
        "no_tiles": dict(drop=("region/tiles.pak",)),
        "no_zone_json": dict(drop=("zone/zone.json",)),
    }
    for name, kwargs in broken.items():
        with pytest.raises(ValueError, match="incomplete staged build"):
            U.publish_staged(_staged_pack(tmp_path / name, **kwargs), data, rid, "source.json")
        assert _snapshot(data) == before, name
    corrupt = _staged_pack(tmp_path / "corrupt_nav")
    (corrupt / "zone" / "nav.bin").write_bytes((corrupt / "zone" / "nav.bin").read_bytes()[:-4])
    with pytest.raises(ValueError, match="navigation"):
        U.publish_staged(corrupt, data, rid, "source.json")
    assert _snapshot(data) == before

    U.publish_staged(_staged_pack(tmp_path / "second", nav=False), data, rid, "source.json")
    assert not (zone / "nav.bin").exists() and U.navigation_outcome(zone) == "absent"
    assert (zone / "ambient.json").read_text() == "{}" and (zone / "water.bin").read_bytes() == b"first"
    assert (zone / "chunks.pak").read_bytes() == b"second"
    assert sorted(p.name for p in zone.parent.iterdir()) == [rid]           # no .new / .old left behind

    # A publication interrupted between its two renames is recovered before the next build looks.
    zone.replace(zone.with_name(f".{rid}.old"))
    U._recover_swap(zone)
    assert (zone / "chunks.pak").read_bytes() == b"second"


def test_failed_campus_build_leaves_the_published_pack_untouched(tmp_path, monkeypatch, capsys):
    """A build that raises, or returns an incomplete stage, must not touch data/zones/<rid>."""
    config = tmp_path / "universities.yaml"
    config.write_text(json.dumps({"universities": [{"id": "alpha"}]}))
    from zone_osm import SOURCE_RECORD

    data = tmp_path / "data"
    U.publish_staged(_staged_pack(tmp_path / "published", source=SOURCE_RECORD), data, "u_alpha", SOURCE_RECORD)
    before = _snapshot(data / "zones") | _snapshot(data / "regions")
    monkeypatch.setattr(U, "UNIVERSITIES", config)
    monkeypatch.setattr(U.campus_config, "campus_row", lambda row, directory: row)
    monkeypatch.setattr(U, "publish_indexes", lambda *a: None)
    monkeypatch.setattr(U, "campus_pack_totals", lambda *a: {"available": 0, "total_pak_bytes": 0})
    monkeypatch.setattr(U, "pending_fingerprint", lambda row, *a, **k: {"sha256": "new"})

    def crash(row, paloalto, stage, *args, **kwargs):
        (stage / "zone").mkdir(parents=True)
        (stage / "zone" / "chunks.pak").write_bytes(b"half written")
        raise RuntimeError("campus_config exploded mid-build")

    def incomplete(row, paloalto, stage, *args, **kwargs):
        _staged_pack(stage, drop=("zone/lights.bin",), source=SOURCE_RECORD)
        return "3DEP", False, "built"

    args = ["--only", "alpha", "--jobs", "1", "--cache-dir", str(tmp_path / "cache"), "--data-dir", str(data)]
    for build in (crash, incomplete):
        monkeypatch.setattr(U, "build_one", build)
        assert U.main(args) == 1
        assert _snapshot(data / "zones") | _snapshot(data / "regions") == before, build.__name__
    assert "0 succeeded, 0 skipped, 1 failed" in capsys.readouterr().out

    def complete(row, paloalto, stage, *args, **kwargs):            # the same path publishes a good stage
        _staged_pack(stage, source=SOURCE_RECORD)
        return "3DEP", False, "built"

    monkeypatch.setattr(U, "build_one", complete)
    assert U.main(args) == 0 and (data / "zones" / "u_alpha" / "chunks.pak").read_bytes() == b"u_alpha"


def test_build_fingerprint_rebuilds_after_inherited_style_change(tmp_path, monkeypatch, campus_osm):
    """Review 4 #16: a changed parent palette rebuilds the published pack once; an identical rerun reuses it.
    The tile and zone builders are stubbed (fast, offline); the Overpass extract is cached on the first run."""
    import build_tiles
    import build_zone
    import campus_config
    import zone_lights
    from zone_nav import KIND_WALK, write_nav
    from zone_osm import SOURCE_RECORD

    data = tmp_path / "data"
    data.mkdir()
    styles, campuses = tmp_path / "style_profiles", tmp_path / "campuses"
    styles.mkdir()
    campuses.mkdir()
    (styles / "family.yaml").write_text("campus:\n  roof_shape: gabled\n  palette: {lawn: '#5E8040'}\n")
    (styles / "site.yaml").write_text("parent: family\ncampus:\n  wall_colour: '#9B5745'\n")
    (campuses / "fp-campus.yaml").write_text("style_profile: site\nradius_m: 100\n")
    row = dict(id="fp-campus", name="Fingerprint University", where="Example", lat=42.1, lon=-71.1,
               country="GB", abbr="FU", colors=["#A01D30"], airport="TST", airport_ll=[42.2, -71.2])
    cfg = tmp_path / "schools.yaml"
    cfg.write_text(json.dumps({"universities": [row]}))
    monkeypatch.setattr(U, "UNIVERSITIES", cfg)
    monkeypatch.setattr(U, "CAMPUSES", campuses)
    monkeypatch.setattr(campus_config, "STYLE_PROFILES", styles)
    monkeypatch.setattr(oc, "REPO", tmp_path)
    monkeypatch.setattr(D, "load_dem", lambda *args, **kwargs: D.FlatDem())
    requests_made, zone_builds = [], []
    current_version = U.BUILDER_VERSION
    with_navigation = True

    def download(query, path, **kwargs):
        requests_made.append(query)
        path.write_bytes(campus_osm)

    def build_region(rid, cfg, osm, out_dir):
        out_dir.mkdir(parents=True)
        (out_dir / "tiles.pak").write_bytes(b"tiles")
        (out_dir / "region.json").write_text("{}")
        return out_dir / "tiles.pak", None

    def build(rid, cfg, osm, dem, out_dir, pak_limit, height_surface, *, jobs):
        palette = campus_config.load_style(cfg["style_profile"])["palette"]
        zone_builds.append(palette["lawn"])
        out_dir.mkdir(parents=True)
        for name in ("chunks.pak", "height.bin", SOURCE_RECORD):
            (out_dir / name).write_bytes(palette["lawn"].encode())
        zone_lights.write_lights(str(out_dir / "lights.bin"), [])
        if U.BUILDER_VERSION == current_version and with_navigation:
            write_nav(out_dir / "nav.bin", [(0, 0), (2, 0)], {0: 0, 1: 0}, {},
                      [(0, 1, KIND_WALK, 2, 0)], False)
        (out_dir / "zone.json").write_text(json.dumps({"id": rid, "pak": "chunks.pak", "region": rid}))
        return {"pak_bytes": 7, "tris_max": 1, "far_view_max": 1}

    monkeypatch.setattr(oc, "_download_overpass", download)
    monkeypatch.setenv("PN_LIVE_OVERPASS", "1")      # the stub stands in for live Overpass
    monkeypatch.setattr(build_tiles, "build_region", build_region)
    monkeypatch.setattr(build_zone, "build", build)
    args = ["--only", "fp-campus", "--cache-dir", str(tmp_path / "cache"), "--read-cache-dir", str(tmp_path / "none")]
    rid = "u_fp-campus"
    chunks, stamp = data / "zones" / rid / "chunks.pak", data / "zones" / rid / U.FINGERPRINT

    monkeypatch.setattr(U, "BUILDER_VERSION", 1)
    assert U.main(args) == 0
    nav = stamp.with_name("nav.bin")
    assert not nav.exists()
    monkeypatch.setattr(U, "BUILDER_VERSION", current_version)
    assert U.main([*args, "--offline"]) == 0
    assert zone_builds == ["#5E8040", "#5E8040"] and len(requests_made) == 1
    zone_builds.pop(0)
    first = json.loads(stamp.read_text())
    assert first["navigation"] == "graph" and nav.exists()
    contents = nav.read_bytes()
    nav.write_bytes(contents[:-1])
    assert not U.already_built(data, rid, first)
    nav.unlink()
    assert not U.already_built(data, rid, first)
    nav.write_bytes(contents)
    assert first["inputs"]["style"]["palette"] == {"lawn": "#5E8040"}
    assert first["inputs"]["campus"]["style_profile"] == "site"
    assert U.main([*args, "--offline"]) == 0                    # identical inputs: reused
    assert len(zone_builds) == 1

    (styles / "family.yaml").write_text("campus:\n  roof_shape: gabled\n  palette: {lawn: '#4A7A30'}\n")
    assert U.main([*args, "--offline"]) == 0                    # parent palette changed: rebuilt once
    assert zone_builds == ["#5E8040", "#4A7A30"] and chunks.read_bytes() == b"#4A7A30"
    assert json.loads(stamp.read_text())["sha256"] != first["sha256"]
    assert U.main([*args, "--offline"]) == 0                    # and reused on the next identical run
    assert len(zone_builds) == 2 and len(requests_made) == 1

    (campuses / "fp-campus.yaml").write_text("style_profile: site\nradius_m: 120\n")
    assert U.main([*args, "--offline"]) == 0                    # campus override changed: rebuilt
    assert len(zone_builds) == 3

    stamp.unlink()                                              # a pack from before fingerprints: rebuilt once
    assert U.main([*args, "--offline"]) == 0
    assert len(zone_builds) == 4 and stamp.is_file()
    stamp.unlink()                                              # ...unless explicitly adopted as current
    assert U.main([*args, "--offline", "--adopt-unfingerprinted"]) == 0
    assert len(zone_builds) == 4 and stamp.is_file()
    assert U.main([*args, "--offline"]) == 0
    assert len(zone_builds) == 4

    # A campus with no usable source can publish and reuse a pack without a graph.
    nav.unlink()
    with_navigation = False
    assert U.main([*args, "--offline"]) == 0
    assert json.loads(stamp.read_text())["navigation"] == "absent" and not nav.exists()
    assert U.main([*args, "--offline"]) == 0
    assert len(zone_builds) == 5

    (styles / "family.yaml").write_text("campus:\n  roof_shape: gabled\n  palette: {lawn: 'not a colour'}\n")
    assert U.main([*args, "--offline"]) == 1                    # an invalid style fails that campus, loudly
    assert len(zone_builds) == 5
