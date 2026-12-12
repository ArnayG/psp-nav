"""Offline campus geometry, height provenance, material and configuration tests."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon, box
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_buildings as B
import campus_config as C
import campus_ground as G
import campus_landmarks as L
from campus_lidar import HeightSurface, ProjectedSurface
import pnfmt as F
from zone_common import Mesh, Proj


def feature(identifier, geom, tags, kind="way"):
    return {"id": identifier, "kind": kind, "xz": geom, "tags": tags}


def test_config_merge_and_caps(tmp_path):
    row = {"id": "sample", "lat": 42, "lon": -71, "radius_m": 900,
           "budgets": {"near_triangles": 4000, "pack_bytes": 21_000_000}}
    (tmp_path / "sample.yaml").write_text("""radius_m: 1200
centre: {lat: 42.2, lon: -71.2}
style_profile: campus_sample
landmarks:
  - osm_type: relation
    osm_id: 2
    type: gothic_tower
    parameters: {height_m: 40}
budgets: {near_triangles: 6000, far_triangles: 690}
""")
    merged = C.campus_row(row, tmp_path)
    assert merged["radius_m"] == 1200 and merged["style_profile"] == "campus_sample"
    assert C.coordinates(merged["centre"]) == (42.2, -71.2)
    assert C.budgets(merged, 30_000_000) == dict(near_triangles=6000, far_triangles=690, pack_bytes=21_000_000)
    assert row["budgets"]["near_triangles"] == 4000
    for caps in ({"near_triangles": 6001}, {"far_triangles": 701}, {"pack_bytes": 0}):
        with pytest.raises(ValueError):
            C.budgets({"budgets": caps}, 30_000_000)


def test_relation_parts_keep_floor_and_roof_heights(tmp_path):
    document = """<osm version="0.6">
  <node id="1" lat="42" lon="-71"/><node id="2" lat="42" lon="-70.998"/>
  <node id="3" lat="42.002" lon="-70.998"/><node id="4" lat="42.002" lon="-71"/>
  <node id="5" lat="42" lon="-70.999"/><node id="6" lat="42.002" lon="-70.999"/>
  <way id="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/>
    <tag k="building" v="university"/><tag k="building:material" v="stone"/><tag k="height" v="25"/></way>
  <way id="2"><nd ref="1"/><nd ref="5"/><nd ref="6"/><nd ref="4"/><nd ref="1"/>
    <tag k="building:part" v="yes"/><tag k="building:levels" v="4"/><tag k="building:min_level" v="1"/></way>
  <relation id="2"><member type="way" ref="1" role="outline"/><member type="way" ref="2" role="part"/>
    <tag k="type" v="building"/></relation>
</osm>
"""
    from osm_common import load_osm
    from zone_osm import from_osm
    path = tmp_path / "parts.osm"
    path.write_text(document)
    osm = load_osm(path)
    _, areas, _, _ = from_osm(osm)
    proj = Proj(42, -71)
    for record in areas:
        record["xz"] = shapely.transform(record["geom"], lambda xy: np.column_stack(proj.fwd(xy[:, 1], xy[:, 0])))
    part, parent = sorted(B.collect_buildings(areas, osm.building_relations), key=lambda f: -f["id"])
    assert parent["aliases"] == [("relation", 2)]
    assert part["parent"] == ("way", 1)
    assert parent["xz"].intersection(part["xz"]).area == 0
    assert part["tags"]["building:material"] == "stone"
    assert B.height(part["tags"], C.STYLE) == (12.8, "osm_levels")
    assert B.minimum_height(part["tags"], 12.8) == 3.2
    assert B.height(parent["tags"], C.STYLE) == (25, "osm_height")
    assert B.height(parent["tags"], C.STYLE, (27, "3dep_dsm_dtm")) == (27, "3dep_dsm_dtm")
    assert B.height({"building": "university"}, {**C.STYLE, "default_height_m": 13}) == (13, "style_default")


@pytest.mark.parametrize("shape", sorted(B.ROOF_SHAPES))
def test_roof_mesh_respects_courtyard_and_height(shape):
    footprint = Polygon(box(-14, -10, 14, 10).exterior, [box(-2, -3, 2, 3).exterior])
    spec = B.finish({"roof:shape": shape, "roof:height": "4"}, C.STYLE)
    roof = B.Roof(footprint, 0, 18, spec)
    mesh = Mesh()
    roof.add(mesh, [1, 0, 0], [0, 0, 1])
    points, colours, _ = mesh.arrays()
    assert len(points)
    xy = points[np.all(colours == [1, 0, 0], axis=(1, 2))][..., [0, 2]]
    roof_area = shapely.union_all(shapely.polygons(xy))
    assert roof_area.symmetric_difference(footprint).area < 1e-6
    assert points[..., 1].max() == pytest.approx(18, abs=0.12)
    assert points[..., 1].min() == pytest.approx(18 if shape == "flat" else 14, abs=0.01)


def test_gable_angle_and_pyramid_apex():
    footprint = box(-10, -5, 10, 5)
    gable = B.Roof(footprint, 0, 16, B.finish({"roof:shape": "gabled", "roof:angle": "45"}, C.STYLE))
    assert gable.eave == pytest.approx(11)
    pyramid = B.Roof(footprint, 0, 16, B.finish({"roof:shape": "pyramidal", "roof:height": "5"}, C.STYLE))
    assert len(pyramid.faces()) == 4
    assert pyramid.height_at(np.array([[0, 0], [10, 0], [0, 5], [5, 0]])) == pytest.approx([16, 11, 11, 13.5])


def test_landmark_detection_and_original_geometry():
    assert B.landmark_type({"tower:type": "clock"}) == "clock_tower"
    assert B.landmark_type({"building": "chapel"}) == "chapel"
    assert B.landmark_type({"roof:shape": "dome"}) == "dome"
    assert B.landmark_type({"historic": "tower"}) == "gothic_tower"
    assert B.landmark_type({"building": "yes"}, (55, "3dep_point_cloud")) == "modern_glass_box"
    assert B.landmark_type({"building": "yes"}) is None
    p = box(-8, -6, 8, 6)
    for kind in C.LANDMARK_TYPES - {"stadium_bowl"}:
        params = {"colonnade": True, **({"model": "columbia.low_library"} if kind == "model" else {})}
        shape = L.detail(p, 0, 10, 20, {"type": kind, "parameters": params}, np.ones(3), np.ones(3) * 0.6)
        assert len(shape) >= 10
        assert np.isfinite(shape.arrays()[0]).all()
    stadium = L.stadium_outline(box(-45, -30, 45, 30))
    assert stadium.interiors and not stadium.contains(shapely.Point(0, 0))
    mesh = Mesh()
    L.stadium_roof(mesh, stadium, 5, 15, np.ones(3), 6)
    assert len(mesh) > 100
    assert mesh.arrays()[0][..., 1].max() == 15


def test_material_tags_encode_pnck(tmp_path):
    from build_textures import build_set
    from preview_zone import gather
    spec = B.finish({"building:material": "brick", "building:colour": "#AA6655",
                     "roof:material": "slate", "roof:colour": "grey"}, C.STYLE)
    assert (spec["wall"]["name"], spec["roof"]["name"], spec["window"]["name"]) == (
        "brick_red", "slate_roof", "window_casement")
    assert np.allclose(spec["wall_col"], np.array([170, 102, 85]) / 255)
    for value, name in (("glass", "glass_curtain"), ("concrete", "concrete"), ("stucco", "stucco"), ("stone", "sandstone_ashlar")):
        assert B.finish({"building:material": value}, C.STYLE)["wall"]["name"] == name
    tex = C.TOOLS / "textures"
    path = tmp_path / "campus.ptx"
    build_set(tex / "campus", path, include=[tex / "suburb"])
    ids = {tile.id for tile in F.read_textures(path)}
    assert {spec[k]["id"] for k in ("roof", "wall", "window")} <= ids
    P = np.array([[[0, 0, 0], [1, 0, 0], [1, 1, 0]]], dtype=float)
    uv = np.array([[[8, 3], [9, 3], [9, 4]]], dtype=float)
    colours = np.full((1, 3), 0xFF808080, np.uint32)
    blob = F.encode_chunk_np(0, 0, [(F.SUB_BUILDING, P, colours, 1, spec["wall"]["id"], uv)])
    _, submeshes, _ = F.decode_chunk(blob, with_lod=True)
    assert submeshes[0][3] == spec["wall"]["id"]
    assert submeshes[0][1][0][:2] == (0, 0)
    _, _, _, materials, coords = gather({F.chunk_key(0, 0): blob}, textured=True)
    assert materials.tolist() == [spec["wall"]["id"]]
    assert np.allclose(coords, uv - [8, 3])
    ribbon = P * [12, 1, 1]
    rgb = np.full((1, 3, 3), 0.4)
    _, _, repeats = B.texture_arrays(ribbon, rgb, np.zeros(1, bool), spec["window"],
                                     quads=True, window_spacing=3)
    assert np.ptp(repeats[..., 0]) == 4
    assert np.ptp(repeats[..., 1]) == 1


def test_3dep_dsm_dtm_building_height_and_canopy(tmp_path):
    proj = Proj(42, -71)
    north, west = proj.inv(-10, -10)
    south, east = proj.inv(10, 10)
    bbox = [float(v) for v in (west, south, east, north)]
    terrain = np.full((20, 20), 100.0, np.float32)
    dsm = terrain.copy()
    dsm[5:12, 5:12] += 16
    dsm[13:16, 13:16] += 5
    dsm[14, 14] += 3
    for name, data in (("dtm", terrain), ("dsm", dsm)):
        path = tmp_path / f"u_sample_{name}.tif"
        tifffile.imwrite(path, data)
        path.with_suffix(".json").write_text(json.dumps({"bbox": bbox, "source": "point_cloud"}))
    projected = ProjectedSurface(HeightSurface.load(tmp_path, "u_sample", None), proj)
    building = box(-5, -5, 2, 2)
    assert projected.building(building) == (16, "3dep_point_cloud")
    assert projected.building(box(-9, 4, -5, 8)) is None
    canopy = projected.canopy(building, Polygon(), [], 10)
    assert canopy == [pytest.approx((4.5, 4.5, 8))]
    assert projected.canopy(building, Polygon(), [(4, 5)], 10) == []
    surface = HeightSurface.load(tmp_path, "u_sample", None)
    surface.tree_free = [[proj.inv(x, z) for x, z in ((2, 2), (8, 2), (8, 8), (2, 8))]]   # campus yaml tree_free
    assert ProjectedSurface(surface, proj).canopy(building, Polygon(), [], 10) == []
    surface.tree_free = []
    surface.canopy_min_m = 9.0                       # campus yaml lidar_canopy: the 8 m crown is now too short
    assert ProjectedSurface(surface, proj).canopy(building, Polygon(), [], 10) == []


def test_ground_paint_follows_surface_and_mapped_pitch():
    assert G.path({"highway": "footway", "surface": "sett", "width": "3 m"}, "footway", 2.4) == ("pavers", 3)
    pitch = box(-45, -25, 45, 25)
    markings, = G.field_markings(pitch, "soccer")
    assert 40 < markings.area < 150
    assert pitch.covers(markings)


def test_join_split_osm_tunnel_through_building():
    from zone_buildings import PathIndex, plan_openings, solid_minus_passages
    way = [{"id": i, "coords": [(a, 0), (b, 0)],
            "tags": {"highway": "footway", "tunnel": "building_passage"}}
           for i, (a, b) in enumerate([(-15, -6), (-6, 6), (6, 15)])]
    paths = PathIndex(way, lambda x, z: (x, z))
    polygon = box(-12, -7, 12, 7)
    assert not plan_openings(polygon, paths)["passages"]
    plan = plan_openings(polygon, paths.with_joined_passages())
    remaining = shapely.union_all(solid_minus_passages(polygon, plan["passages"]))
    assert not remaining.intersects(shapely.LineString([(-12, 0), (12, 0)]))
    assert remaining.covers(shapely.Point(0, 4))


def test_passage_can_connect_two_existing_corridors():
    from zone_buildings import PathIndex, plan_openings, solid_minus_passages
    segments = [[(-15, -5), (0, -5), (15, -5)], [(-15, 5), (0, 5), (15, 5)],
                [(0, -5), (0, 5)]]
    ways = [{"id": i, "coords": points, "tags": {"highway": "footway", "tunnel": "building_passage"}}
            for i, points in enumerate(segments)]
    paths = PathIndex(ways, lambda x, z: (x, z))
    polygon = box(-12, -9, 12, 9)
    base = plan_openings(polygon, paths, arcades=False)
    assert len(base["passages"]) == 2
    result = plan_openings(polygon, paths, arcades=False, connect_passages=True)
    remaining = shapely.union_all(solid_minus_passages(polygon, result["passages"]))
    assert not remaining.intersects(shapely.LineString(segments[-1]))
    assert remaining.covers(shapely.Point(5, 0))


def test_ambient_floor_lifts_only_sun_averted_faces(monkeypatch):
    import zone_common
    north = np.array([[[0, 0, 0], [0, 1, 0], [1, 0, 0]]], float)        # vertical, facing -z (north)
    roof = np.array([[[0, 0, 0], [0, 0, 1], [1, 0, 0]]], float)         # flat, facing up
    if zone_common.tri_normals(north)[0, 2] > 0:
        north = north[:, ::-1]
    base_n, base_r = zone_common.shade(north)[0], zone_common.shade(roof[:, ::-1] if zone_common.tri_normals(roof)[0, 1] < 0 else roof)[0]
    assert base_n == pytest.approx(zone_common.AMBIENT)
    monkeypatch.setattr(zone_common, "AMBIENT_FLOOR", 0.72)
    assert zone_common.shade(north)[0] == pytest.approx(0.72)
    assert zone_common.shade(roof[:, ::-1] if zone_common.tri_normals(roof)[0, 1] < 0 else roof)[0] == pytest.approx(base_r)


def test_landmark_model_swallows_its_building_parts():
    """A landmark model draws its whole building, so the OSM building:parts of that building go (JHU Gilman's
    16 parts buried its model) and the pinned record grows back to the full outline. Other buildings keep theirs."""
    whole, east = box(0, 0, 20, 10), box(10, 0, 20, 10)
    west, tower = box(0, 0, 10, 10), box(4, 4, 6, 6)

    def rec(kind, ident, xz, **extra):
        return dict(kind=kind, id=ident, xz=xz, tags={"building": "yes"}, **extra)
    # parent kept as remainder polygon (outline set) + two parts; pin is the parent
    remainder = [rec("way", 1, west.difference(tower), outline=whole),
                 rec("way", 2, east, parent=("way", 1), base_outline=whole),
                 rec("way", 3, tower, parent=("way", 1), base_outline=whole)]
    # parent replaced by its largest part (aliases), plus a sibling part; pin is the relation
    replaced = [rec("way", 12, west, parent=("relation", 10), base_outline=whole, aliases=[("relation", 10)]),
                rec("way", 13, east, parent=("relation", 10), base_outline=whole)]
    other = [rec("way", 20, box(50, 0, 60, 10)), rec("way", 21, box(50, 0, 55, 5), parent=("way", 20))]
    out, dropped = B.merge_model_parts(remainder + replaced + other, {("way", 1), ("relation", 10)})
    assert sorted(dropped) == [("way", 2), ("way", 3), ("way", 13)]
    by_key = {B.osm_key(f): f for f in out}
    assert set(by_key) == {("way", 1), ("way", 12), ("way", 20), ("way", 21)}
    for key in (("way", 1), ("way", 12)):
        assert by_key[key]["xz"].equals(whole) and by_key[key]["outline"].equals(whole)
    assert by_key[("way", 21)]["xz"].equals(other[1]["xz"])
    assert B.merge_model_parts(other, set()) == (other, [])
    # a pin on one part (a tower over its base): that part keeps its own footprint, its siblings stay
    assert B.merge_model_parts(other, {("way", 21)}) == (other, [])


def test_landmark_model_record_wears_its_outline_tags():
    """Parts tiling the outline: collect_buildings hands the outline to the largest part, and the model pin on the
    outline then stands on that record. It must wear the building's tags, not the part's own height, roof shape
    and material (Penn State Old Main's 20 m brick skillion strip drew a red-brick range over the stone model)."""
    outline = dict(kind="way", id=1, xz=box(0, 0, 20, 10), tags={"building": "university", "name": "Old Main"})
    strip = dict(kind="way", id=2, xz=box(0, 0, 20, 6), tags={"building:part": "yes", "height": "20",
                                                             "roof:shape": "skillion", "building:material": "brick"})
    rest = dict(kind="way", id=3, xz=box(0, 6, 20, 10), tags={"building:part": "yes", "height": "14"})
    feats = list(B.collect_buildings([outline, strip, rest]))
    main = next(f for f in feats if f["id"] == 2)
    assert main["aliases"] == [("way", 1)] and main["tags"]["roof:shape"] == "skillion"
    out, dropped = B.merge_model_parts(feats, {("way", 1)})
    assert dropped == [("way", 3)]
    (rec,) = out
    assert rec["xz"].equals(outline["xz"])
    assert rec["tags"] == outline["tags"]
    # without a model pin the part keeps its own tags
    out, dropped = B.merge_model_parts(feats, set())
    assert next(f for f in out if f["id"] == 2)["tags"]["roof:shape"] == "skillion" and dropped == []


def test_landmark_model_drops_orphan_parts_inside_it():
    """A building tagged both building and building:part is no parent to its parts (NYU Bobst's rooftop
    structures, USC Mudd Hall's tower), so they stand alone; inside a model's outline they are dropped too."""
    pin = dict(kind="way", id=1, xz=box(0, 0, 20, 20), tags={"building": "university", "building:part": "yes"})
    roof = dict(kind="way", id=2, xz=box(5, 5, 10, 10), tags={"building:part": "yes", "min_height": "43"})
    edge = dict(kind="way", id=3, xz=box(18, 0, 30, 5), tags={"building:part": "yes"})     # mostly outside
    near = dict(kind="way", id=4, xz=box(40, 0, 50, 5), tags={"building": "yes"})
    feats = list(B.collect_buildings([pin, roof, edge, near]))
    assert all("parent" not in f for f in feats)
    out, dropped = B.merge_model_parts(feats, {("way", 1)})
    assert dropped == [("way", 2)]
    assert {f["id"] for f in out} == {1, 3, 4}
    assert B.merge_model_parts(feats, set())[1] == []


def test_procedural_landmark_parts_wear_its_finish():
    """A procedural landmark (classical_portico and friends) keeps its OSM building:parts; they wear the
    landmark's yaml wall_material / wall_colour / roof_colour, not the campus flat-roof grey (Hill Auditorium)."""
    def rec(ident, xz, **extra):
        return dict(kind="way", id=ident, xz=xz, tags={"building": "yes"}, **extra)
    finish = {"wall_material": "brick_red", "wall_colour": "#8A4C3C", "roof_colour": "#A8594A"}
    pins = {("way", 1): {"type": "classical_portico", "parameters": dict(finish, height_m=24)},
            ("relation", 10): {"type": "classical_portico", "parameters": {"roof_colour": "#73957F"}}}
    hill = [rec(1, box(0, 0, 10, 10), outline=box(0, 0, 20, 10)),
            rec(2, box(10, 0, 20, 10), parent=("way", 1), base_outline=box(0, 0, 20, 10))]
    # the outline absorbed into its largest part (alias = the pinned relation): the sibling part still finds it
    merged = [rec(12, box(30, 0, 40, 10), parent=("way", 11), aliases=[("relation", 10)]),
              rec(13, box(40, 0, 45, 10), parent=("way", 11))]
    other = [rec(20, box(50, 0, 60, 10)), rec(21, box(50, 0, 55, 5), parent=("way", 20))]
    owners = B.landmark_owners(hill + merged + other, pins)
    assert set(owners) == {("way", 1), ("way", 11)}
    assert B.part_finish(hill[1], owners) == finish              # finish keys only, no height_m
    assert B.part_finish(merged[1], owners) == {"roof_colour": "#73957F"}
    assert B.part_finish(other[1], owners) == {} and B.part_finish(other[0], owners) == {}
    assert B.part_finish(hill[0], owners) == {}                  # the pin itself takes its own parameters


def test_dense_wood_points_keep_off_the_paths():
    """An osm_edits wood with `wood_spacing_m` (UW-Madison's lakeshore slope) scatters on its finer grid and keeps
    trunks 3 m off the walks; the default 15 m campus wood draws the same rng as before (jitter +-5 m)."""
    import build_zone
    from shapely.geometry import LineString
    wood, walk = box(0, 0, 100, 60), LineString([(-10, 30), (110, 30)])
    x15, z15 = build_zone.wood_points(wood, 15.0, np.random.default_rng(7))
    rr = np.random.default_rng(7)
    gx, gz = np.meshgrid(np.arange(0, 100, 15.0), np.arange(0, 60, 15.0))
    ref_x = gx.ravel() + rr.uniform(-5, 5, gx.size)
    ref_z = gz.ravel() + rr.uniform(-5, 5, gz.size)
    ins = shapely.contains_xy(wood, ref_x, ref_z)
    assert np.array_equal(x15, ref_x[ins]) and np.array_equal(z15, ref_z[ins])
    x9, z9 = build_zone.wood_points(wood, 9.0, np.random.default_rng(7), clear=walk)
    assert len(x9) > 2 * len(x15)
    assert np.all(np.abs(z9 - 30) >= 3.0) and shapely.contains_xy(wood, x9, z9).all()
    with pytest.raises(ValueError):
        build_zone.wood_points(wood, 3.0, np.random.default_rng(7))


def test_portico_columns_stand_outside_an_irregular_footprint():
    """classical_portico anchors on the footprint's representative point; on an L-shaped outline that sits off
    centre, so the columns at -d*0.52 fell inside the body (Hill Auditorium). They now stand past the front reach,
    and a plain rectangle keeps its old placement."""
    from shapely.geometry import Point
    stone, roof = np.array([.8, .8, .8]), np.array([.6, .3, .3])
    ell = Polygon([(0, 0), (40, 0), (40, 12), (14, 12), (14, 50), (0, 50)])
    for rot in (0, 90, 180, 270):
        m = L.detail(ell, 0, 20, 26, {"type": "classical_portico", "parameters": {"columns": 4, "rotation_deg": rot}},
                     stone, roof)
        P = np.asarray(m.arrays()[0]).reshape(-1, 3)
        low = P[P[:, 1] < 6.5]                    # the column shafts, below the entablature
        assert len(low) and not any(ell.buffer(-0.05).contains(Point(x, z)) for x, _, z in low), rot
    rect = box(-20, -30, 20, 30)                  # default axis: the old -d*0.52 spot, just off the long wall
    m = L.detail(rect, 0, 20, 26, {"type": "classical_portico", "parameters": {"columns": 4}}, stone, roof)
    P = np.asarray(m.arrays()[0]).reshape(-1, 3)
    low = P[P[:, 1] < 6.5]
    gaps = [rect.exterior.distance(Point(x, z)) for x, _, z in low]
    assert not any(rect.buffer(-0.05).contains(Point(x, z)) for x, _, z in low) and max(gaps) < 2.0


def test_procedural_landmark_stone_colour_dresses_its_trim():
    """A procedural landmark's columns and pediment default to the wall colour; `stone_colour` gives them their own
    stone (Hill Auditorium: a limestone colonnade on red brick, which read as brick on brick)."""
    from zone_common import hexrgb
    brick, roof = np.array([.54, .30, .24]), np.array([.6, .3, .3])
    rect = box(-20, -30, 20, 30)

    def column_colour(params):
        m = L.detail(rect, 0, 20, 26, {"type": "classical_portico", "parameters": params}, brick, roof)
        P, C, _ = m.arrays()
        low = P[:, :, 1].max(axis=1) < 0.65 * 20 + 0.01      # the column shafts, below the entablature
        return C[low].reshape(-1, 3).mean(axis=0)
    assert np.allclose(column_colour({"columns": 4}), brick)
    assert np.allclose(column_colour({"columns": 4, "stone_colour": "#D8D0BD"}), hexrgb("#D8D0BD"))


def test_portico_order_scales_with_the_eave():
    """classical_portico columns rise ~0.65 of the eave height (a `roof_height_m` roof sits above the eave), capped
    at PORTICO_MAX_M, with the entablature and pediment above them in the trim stone (Hill read as a porch)."""
    stone, roof = np.array([.85, .83, .78]), np.array([.6, .3, .3])
    rect = box(-20, -30, 20, 30)

    def order(top, params):
        m = L.detail(rect, 0, top, top + 4, {"type": "classical_portico", "parameters": {"columns": 6, **params}},
                     stone, roof)
        P, C, _ = m.arrays()
        cols = P[np.isclose(C, stone).all(axis=(1, 2))]
        return cols[..., 1].max(), P[..., 1].max()
    shaft, top = order(24.3, {"roof_height_m": 6})
    assert top > 0.65 * 18.3 + 1.0                     # entablature + pediment above the 11.9 m order
    assert order(10, {})[1] < 10                       # a small hall: a small portico, under its own eaves
    tall = L.detail(rect, 0, 60, 64, {"type": "classical_portico", "parameters": {"columns": 6}}, stone, roof)
    shafts = [t for t in tall.arrays()[0] if t[:, 1].min() == 0]
    assert max(t[:, 1].max() for t in shafts) == pytest.approx(L.PORTICO_MAX_M)


def test_osm_statues_stand_a_cheap_figure_on_the_plinth():
    import campus_structures
    import zone_props
    from models import props
    assert zone_props.is_statue({"tourism": "artwork", "artwork_type": "statue"})
    assert zone_props.is_statue({"historic": "memorial", "memorial": "statue", "material": "bronze"})
    assert not zone_props.is_statue({"tourism": "artwork", "artwork_type": "sculpture"})
    assert not zone_props.is_statue({"historic": "memorial", "memorial": "plaque"})
    fig = Mesh()
    props.standing_figure(fig, 0.0, 1.9, props.STATUE_BRONZE)
    P, _, _ = fig.arrays()
    assert 30 <= len(P) <= 60                                    # cheap enough for every statue on a campus
    assert P[..., 1].max() == pytest.approx(1.9) and np.ptp(P[..., 0]) > 0.5   # arms give it shoulders
    bronze, _, _ = props.template("statue", 0)
    stone, _, _ = props.template("statue", 1)
    assert len(bronze) <= 60 and bronze[..., 1].max() > 2.5   # figure stands above the 1.1 m plinth
    Pb, Cb = props.instance("statue", 0, 0, 0, variant=0)
    Ps, Cs = props.instance("statue", 0, 0, 0, variant=1)
    assert not np.array_equal(Cb, Cs)                            # bronze and stone read differently
    m, _ = campus_structures.statue({"seated": False, "plinth_m": 2.6, "figure_m": 3.0})
    Pm, _, _ = m.arrays()
    assert Pm[..., 1].max() == pytest.approx(5.6) and len(Pm) <= 70
