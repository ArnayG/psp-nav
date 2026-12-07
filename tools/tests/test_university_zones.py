"""Offline university pipeline checks using generated OSM XML and tiny GeoTIFFs."""
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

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

    way([(-7, -7), (7, -7), (7, 7), (-7, 7)], {"building": "university"}, closed=True)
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
    assert len({row["id"] for row in rows}) == len(rows) == 51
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
    chunk_kind, chunks = F.read_pak(chunk_pak)
    assert chunk_kind == F.PAK_KIND_CHUNKS and len(chunks) == 4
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
