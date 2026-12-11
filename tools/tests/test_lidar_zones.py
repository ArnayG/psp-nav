import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_zone
import osm_common
import pnfmt
import zone_lidar_buildings
import zone_lidar_trees
from zone_common import Proj, material_id


def test_zone_build_uses_cache_across_chunks_and_falls_back_per_building(tmp_path, monkeypatch):
    proj = Proj(0, 0)
    source = tmp_path / "lidarmethod" / "fixture"
    subdir = source / "buildings"
    subdir.mkdir(parents=True)
    monkeypatch.setattr(zone_lidar_buildings, "CACHE", source.parent)
    row = dict(id="w123", ground_y=0, eave_h=6, wall_rgb=[120, 100, 80], roof_rgb=[160, 70, 45])
    (source / "manifest.json").write_text(json.dumps({"version": 1, "entries": [row, dict(row, id="r456")]}))
    verts = np.array([[118, 0, 8], [138, 0, 8], [118, 6, 8], [138, 6, 8],
                      [118, 8, 14], [138, 8, 14]], dtype=np.float32)
    faces = np.array([[0, 2, 3], [0, 3, 1], [2, 4, 5], [2, 5, 3]], dtype=np.int32)
    np.savez(subdir / "w123.npz", verts=verts, faces=faces, part=np.array([0, 0, 1, 1], dtype=np.uint8),
             uv=verts[:, [0, 1]].copy())

    def footprint(x0, z0, x1, z1):
        west_lat, west_lon = proj.inv(x0, z0)
        east_lat, east_lon = proj.inv(x1, z1)
        return shapely.box(west_lon, east_lat, east_lon, west_lat)

    osm = osm_common.OsmData([], [], [
        osm_common.Feature("way", 123, {"building": "yes"}, footprint(118, 8, 138, 14)),
        osm_common.Feature("relation", 456, {"building": "yes"}, footprint(65, 8, 78, 18)),
    ])
    flat = SimpleNamespace(sample=lambda lat, lon: np.zeros_like(lat, dtype=float))
    cfg = dict(origin=[0, 0], bbox=[0, -0.001, 0.002, 0.00001], chunk_size=128, name="Fixture",
               polygon=[[0, 0], [-0.001, 0], [-0.001, 0.002], [0, 0.002]], style="campus",
               category="university", buildings_source="lidarmethod", travel_only=True, listed=False, pak_cap_mb=1)
    dest = tmp_path / "zone"
    report = build_zone.build("fixture", cfg=cfg, osm=osm, dem=flat, out_dir=dest)
    assert report["lidarmethod_buildings"] == dict(imported=1, extrusion=1, invalid=1, manifest_entries=2)
    assert json.loads((dest / "zone.json").read_text())["travel_only"]
    _, chunks = pnfmt.read_pak(dest / "chunks.pak")
    for cx in (0, 1):
        key = pnfmt.chunk_key(cx, 0)
        _, submeshes, _ = pnfmt.decode_chunk(chunks[key], with_lod=True)
        roof = next(sm[1] for sm in submeshes if len(sm) == 4 and sm[3] == material_id("shingle_arch"))
        assert any(x == 128 and y > 6 for _, _, _, x, y, _ in roof)
        assert all(cx * 128 <= x <= (cx + 1) * 128 for _, _, _, x, _, _ in roof)
        assert any(sm[0] == pnfmt.SUB_BUILDING and sm[2] == 2 for sm in submeshes)
        assert 6.0 in pnfmt.decode_chunk_tops(chunks[key])
        assert (*key[:2], pnfmt.ROOF_KEY) in chunks


def test_watershed_separates_crowns_in_shared_canopy_and_excludes_ring():
    x, z = np.meshgrid(np.arange(24), np.arange(18))
    surface = SimpleNamespace(x=x[0], z=z[:, 0], values=np.maximum(
        13 - np.hypot(x - 7, z - 9) * 1.5, 9 - np.hypot(x - 15, z - 9)).astype(np.float32))
    detected = zone_lidar_trees.crowns(surface, shapely.Polygon())
    assert [(x, z) for x, z, *_ in detected] == [(7, 9), (15, 9)]
    assert all(4 < h <= 13 and r > 1 for _, _, h, r, _ in detected)
    filtered = zone_lidar_trees.crowns(surface, shapely.box(0, 0, 11, 18))
    assert [(x, z) for x, z, *_ in filtered] == [(15, 9)]
