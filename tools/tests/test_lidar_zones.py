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


def test_surveyed_materials_override_the_class_and_roof_colour_guess():
    row = {"area_m2": 1800, "ridge_h": 20, "roof_type": "hip"}
    grey_roof = np.array([0.66, 0.59, 0.56])          # muted aerial colour: not "reddish", so a stucco guess
    guess = zone_lidar_buildings.choose_look("w1", {"building": "university"}, row, "campus", grey_roof)
    assert guess.plain_wall == "stucco"
    ocm = {"wall": "ocm_quad_sandstone", "wall_share": 0.6, "wall_rgb": [0.75, 0.68, 0.55],
           "roof": "ocm_clay_field", "roof_share": 0.9, "roof_rgb": [0.61, 0.43, 0.37]}
    look = zone_lidar_buildings.apply_surveyed(guess, zone_lidar_buildings.surveyed({}, ocm))
    assert (look.wall, look.plain_wall, look.roof) == ("bay_classical", "ocm_quad_sandstone", "ocm_clay_field")
    assert np.allclose(look.wall_rgb, [0.75, 0.68, 0.55]) and np.allclose(look.roof_rgb, [0.61, 0.43, 0.37])
    # a glass-walled or mansard summary keeps our walls; OSM tags answer when there is no dataset match
    weak = zone_lidar_buildings.surveyed({}, {**ocm, "wall": "copper_roof"})
    assert weak["wall"] is None and weak["roof"] == "ocm_clay_field"
    tagged = zone_lidar_buildings.surveyed({"building:material": "brick", "building:colour": "#9c5a45"})
    look = zone_lidar_buildings.apply_surveyed(guess, tagged)
    assert (look.wall, look.plain_wall) == ("bay_georgian", "brick_red")
    assert np.allclose(look.wall_rgb, np.array([0x9c, 0x5a, 0x45]) / 255, atol=0.01)
    assert zone_lidar_buildings.apply_surveyed(guess, zone_lidar_buildings.surveyed({})) is guess
    for name in ("ocm_church_stone", "ocm_buff_brick", "ocm_church_tile"):
        assert material_id(name) in zone_lidar_buildings.MATERIALS


def test_stacked_part_with_a_ridge_far_over_its_height_is_extruded():
    base = {"building:part": "yes", "height": "11"}
    assert zone_lidar_buildings.part_overreach(base, {"ridge_h": 80.0})        # caught the tower's returns
    assert not zone_lidar_buildings.part_overreach(base, {"ridge_h": 13.0})
    assert not zone_lidar_buildings.part_overreach({"building": "yes", "height": "11"}, {"ridge_h": 80.0})
    assert not zone_lidar_buildings.part_overreach({"building:part": "yes"}, {"ridge_h": 80.0})


def test_suburb_house_takes_its_profile_colours_and_a_brick_front_toward_the_street():
    import style_profile
    spec = style_profile.sample_house(style_profile.load_profile("midwest_2000s_traditional"), 7)
    spec = {**spec, "brick": np.array([0.55, 0.30, 0.25])}
    guess = zone_lidar_buildings.choose_look("w9", {"building": "house"},
                                             {"area_m2": 200, "ridge_h": 8, "roof_type": "gable"}, "suburb",
                                             np.array([0.4, 0.4, 0.4]))
    look = zone_lidar_buildings.residential_look(guess, spec, (0.0, -1.0))
    assert (look.wall, look.plain_wall, look.roof) == ("bay_georgian", "siding_lap", "shingle_arch")
    assert np.allclose(look.wall_rgb, spec["siding"]) and np.allclose(look.roof_rgb, spec["roof_col"])
    # a 12 x 10 m box: only the wall facing the street (-z) is brick, the rest siding with windows
    corners, tris, uvs = [(0, 0), (0, 10), (12, 10), (12, 0)], [], []
    for (ax, az), (bx, bz) in zip(corners, corners[1:] + corners[:1]):
        p = [[ax, 0, az], [bx, 0, bz], [bx, 5.8, bz], [ax, 5.8, az]]
        n = float(np.hypot(bx - ax, bz - az))
        tris += [[p[0], p[1], p[2]], [p[0], p[2], p[3]]]
        uvs += [[[0, 0], [n, 0], [n, 5.8]], [[0, 0], [n, 5.8], [0, 5.8]]]
    _, _, (tp, _, _, mats) = zone_lidar_buildings.near(np.array(tris, float), np.array(uvs, float),
                                                       np.zeros(len(tris), int), look)
    normal_z = np.cross(tp[:, 1] - tp[:, 0], tp[:, 2] - tp[:, 0])[:, 2]
    assert set(mats[normal_z < -1e-6].tolist()) == {material_id("brick_red")}
    assert set(mats[normal_z >= -1e-6].tolist()) == {material_id("bay_georgian")}
    assert zone_lidar_buildings.residential_look(guess, spec).front is None     # no street known: all siding
