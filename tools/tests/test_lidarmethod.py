import json
from pathlib import Path
import sys

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fetch_dem import DemGrid
from lidarmethod.buildings import VERSION, build_zone_cache, fit_building, triangle_budget
from lidarmethod.points import PointTiles, write_tiles
from lidarmethod.validate import symmetric_distance, voxel_metrics
from naip import Mosaic
from zone_common import Proj

RECT = box(-10, -6, 10, 6)
L_SHAPE = Polygon([(-10, -6), (10, -6), (10, 1), (0, 1), (0, 9), (-10, 9)])


def cloud(poly, profile, *, n=1500, noise=0.025, cls=6):
    rng = np.random.default_rng(6)
    w, s, e, t = poly.bounds
    xz = rng.uniform([w, s], [e, t], size=(n * 2, 2))
    xz = xz[shapely.contains_xy(poly.buffer(-0.42), *xz.T)][:n]
    y = 6 + profile(*xz.T) + rng.normal(0, noise, len(xz))
    return np.column_stack((xz[:, 0], y, xz[:, 1])), np.full(len(xz), cls, np.uint8)


def closed_and_outward(mesh):
    assert mesh["verts"].dtype == np.float32
    assert mesh["faces"].dtype == np.int32
    assert mesh["part"].dtype == np.uint8
    assert mesh["uv"].dtype == np.float32
    assert np.isfinite(mesh["uv"]).all()
    assert len(mesh["uv"]) == len(mesh["verts"])
    verts, index = np.unique(np.round(mesh["verts"], 4), axis=0, return_inverse=True)
    faces = index[mesh["faces"]]
    edges = np.column_stack((faces.ravel(), faces[:, [1, 2, 0]].ravel()))
    _, inv, count = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    assert (count == 2).all()
    signs = np.where(edges[:, 0] < edges[:, 1], 1, -1)
    assert not np.bincount(inv, weights=signs).any()
    tri = verts[faces]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    assert np.linalg.norm(normals, axis=1).min() > 0
    assert np.all(normals[mesh["part"] == 1, 1] > 0)
    assert np.all(normals[mesh["part"] == 3, 1] < 0)
    volume = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
    assert volume > 0
    return tri


@pytest.mark.parametrize(("kind", "profile"), [
    ("gable", lambda x, z: 3 * (1 - abs(z) / 6)),
    ("hip", lambda x, z: np.minimum(6 - abs(z), 10 - abs(x)) * 0.5),
    ("shed", lambda x, z: (z + 6) / 4),
    ("gambrel", lambda x, z: 3 * np.minimum(1.55 * (1 - abs(z) / 6), 1 - 0.56 * abs(z) / 6)),
    ("mansard", lambda x, z: 3 * np.minimum(1.75 * np.minimum(6 - abs(z), 10 - abs(x)) / 6,
                                            0.57 + 0.43 * np.minimum(6 - abs(z), 10 - abs(x)) / 6)),
])
def test_rectilinear_roof(kind, profile):
    xyz, cls = cloud(RECT, profile)
    mesh, entry = fit_building(RECT, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == kind
    assert entry["ridge_h"] == pytest.approx(9, abs=0.16)
    assert entry["eave_h"] == pytest.approx(6, abs=0.18)
    assert entry["tris"] <= 60


def test_parapet():
    xyz, cls = cloud(RECT, lambda x, z: np.where((abs(x) > 9.2) | (abs(z) > 5.2), 0.7, 0.))
    mesh, entry = fit_building(RECT, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == "flat"
    assert entry["ridge_h"] == pytest.approx(6.7, abs=0.12)
    assert 2 in mesh["part"]


def test_l_shaped_hip():
    def hip(x, z):
        distances = []
        for a, b in zip(L_SHAPE.exterior.coords, list(L_SHAPE.exterior.coords)[1:]):
            w, e = sorted([a[0], b[0]])
            s, n = sorted([a[1], b[1]])
            distances.append(np.maximum.reduce((w - x, x - e, s - z, z - n)))
        return 0.65 * np.min(distances, axis=0)
    xyz, cls = cloud(L_SHAPE, hip)
    mesh, entry = fit_building(L_SHAPE, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == "hip"
    assert entry["n_planes"] >= 5
    assert entry["tris"] <= triangle_budget(L_SHAPE.area)


def test_stepped_tiers_touching_footprint_edge():
    xyz, cls = cloud(RECT, lambda x, z: np.where(x > 2, 4., 0.))
    mesh, entry = fit_building(RECT, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == "tiered"
    assert entry["ridge_h"] == pytest.approx(10, abs=0.16)
    assert entry["eave_h"] == pytest.approx(6, abs=0.15)


def test_raised_tower_on_podium():
    xyz, cls = cloud(RECT, lambda x, z: np.where((abs(x) < 4) & (abs(z) < 3), 7., 0.))
    mesh, entry = fit_building(RECT, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == "tiered"
    assert entry["ridge_h"] == pytest.approx(13, abs=0.15)


def test_dome():
    poly = box(-12, -12, 12, 12)
    profile = lambda x, z: 5 * np.sqrt(np.maximum(0., 1 - (x * x + z * z) / 144))
    xyz, cls = cloud(poly, profile)
    mesh, entry = fit_building(poly, xyz, cls, 0, {})
    closed_and_outward(mesh)
    assert entry["roof_type"] == "dome"
    assert entry["ridge_h"] == pytest.approx(11, abs=0.55)
    assert 5 < entry["n_planes"] < 25


def test_class_fallback_tags_and_uv():
    xyz, cls = cloud(RECT, lambda x, z: 0 * x, n=6, noise=0.32, cls=1)
    tags = {"roof:shape": "gabled", "roof:height": "2", "height": "7", "min_height": "2"}
    mesh, entry = fit_building(RECT, xyz, cls, 0, tags)
    tri = closed_and_outward(mesh)
    assert entry["fallback"]
    assert entry["roof_type"] == "gable"
    assert tri[..., 1].min() == 2
    assert entry["ridge_h"] == pytest.approx(7, abs=0.11)
    walls = mesh["faces"][mesh["part"] == 0]
    assert np.allclose(mesh["uv"][walls, 1], mesh["verts"][walls, 1])
    a, b = walls[:, 0], walls[:, 1]
    assert np.allclose(abs(mesh["uv"][a, 0] - mesh["uv"][b, 0]),
                       np.linalg.norm(mesh["verts"][a][:, (0, 2)] - mesh["verts"][b][:, (0, 2)], axis=1))


def test_holes_and_triangle_budgets():
    theta = np.linspace(0, 2 * np.pi, 145)[:-1]
    circle = np.column_stack((np.cos(theta), np.sin(theta)))
    poly = Polygon(circle * 8., [circle * 3.])
    mesh, entry = fit_building(poly, np.empty((0, 3)), np.empty(0, np.uint8), 0, {})
    closed_and_outward(mesh)
    assert entry["tris"] <= triangle_budget(poly.area) == 150
    assert triangle_budget(50) == 60
    assert triangle_budget(300) == 400
    assert triangle_budget(100, hero=True) == 1500
    assert triangle_budget(1000, hero=True) == 1500


def test_voxel_and_surface_distance():
    xyz, cls = cloud(RECT, lambda x, z: 0 * x)
    mesh, entry = fit_building(RECT, xyz, cls, 0, {})
    tri = closed_and_outward(mesh).astype(float)
    iou, (eave, ridge, kind), (_, _, ours_kind) = voxel_metrics(tri, tri, entry["ground_y"])
    assert iou == 1.
    assert kind == "flat"
    assert ridge == pytest.approx(eave)
    assert symmetric_distance(tri, tri, samples=64) < 1e-7
    step = tri + [1, 0, 0]
    assert voxel_metrics(tri, step, 0)[0] == pytest.approx(19 / 21)
    assert symmetric_distance(tri, step, samples=64) > 0


def test_manifest_schema_and_naip(tmp_path):
    proj = Proj(0., 0.)
    bbox = [-0.001, -0.001, 0.001, 0.001]
    dem = DemGrid(np.full((16, 16), 30.), bbox)
    xyz, cls = cloud(RECT, lambda x, z: 3 * (1 - abs(z) / 6))
    lat, lon = proj.inv(xyz[:, 0], xyz[:, 2])
    write_tiles(tmp_path / "points", [(lat, lon, xyz[:, 1] + 30, cls)], proj, 30.,
                {"bbox": bbox})
    footprints = [shapely.transform(RECT, lambda a: np.column_stack(proj.inv(*a.T)[::-1]))]
    features = [{"kind": "way", "id": 42, "tags": {"building": "house"}, "geom": geom} for geom in footprints]
    image = np.ones((40, 40, 4), np.uint8) * [63, 76, 132, 255]
    build_zone_cache(tmp_path, {"bbox": bbox, "origin": [0., 0.]}, features, dem,
                     PointTiles(tmp_path / "points"), Mosaic(image, bbox))
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["version"] == VERSION
    assert manifest["failures"] == []
    [entry] = manifest["buildings"]
    assert set(entry) == {"id", "osm_id", "area_m2", "ground_y", "eave_h", "ridge_h", "roof_type",
                          "n_planes", "pts_per_m2", "quality", "fallback", "simplified", "tris", "roof_rgb", "wall_rgb"}
    assert entry["id"] == "w42"
    assert entry["osm_id"] == 42
    assert entry["roof_rgb"] == [63, 76, 132]
    assert 0 <= entry["quality"] <= 1
    with np.load(tmp_path / "buildings/w42.npz") as mesh:
        assert set(mesh.files) == {"verts", "faces", "part", "uv"}
        closed_and_outward(mesh)


def test_large_and_hero_mesh_budgets():
    theta = np.linspace(0, 2 * np.pi, 281)[:-1]
    radial = np.tile([30., 29.7], 140)
    ring = radial[:, None] * np.column_stack((np.cos(theta), np.sin(theta)))
    poly = Polygon(ring)
    args = (poly, np.empty((0, 3)), np.empty(0, np.uint8), 0, {})
    large, standard = fit_building(*args)
    hero, higher = fit_building(*args, hero=True)
    closed_and_outward(large)
    closed_and_outward(hero)
    # A 2,800 m² footprint gets the large-building budget; the hero budget keeps more outline detail.
    assert triangle_budget(poly.area) == 800
    assert standard["tris"] <= 800 < higher["tris"] <= 1500


def test_tall_compact_roof_on_a_wide_building():
    poly = box(-17, -14, 17, 14)
    xyz, cls = cloud(poly, lambda x, z: np.where((abs(x) < 6) & (abs(z) < 5), 45. - 0.09 * abs(x), 0.))
    mesh, entry = fit_building(poly, xyz, cls, 0, {}, hero=True)
    closed_and_outward(mesh)
    assert entry["roof_type"] == "tiered"
    assert entry["ridge_h"] == pytest.approx(51., abs=0.65)
    assert entry["eave_h"] == pytest.approx(6., abs=0.25)


def test_outline_keeps_only_the_footprint_outside_its_parts():
    from zone_common import Proj
    from lidarmethod.buildings import _without_parts
    proj = Proj(0., 0.)

    def feature(fid, xz, tags):
        lat, lon = proj.inv(*np.asarray(xz.exterior.coords).T)
        return {"kind": "way", "id": fid, "tags": tags, "geom": Polygon(np.column_stack((lon, lat)))}

    ring = feature(1, box(0, 0, 60, 40), {"building": "university"})
    tower = feature(2, box(5, 5, 25, 25), {"building:part": "yes"})
    alone = feature(3, box(100, 0, 110, 10), {"building": "yes"})
    covered = feature(4, box(200, 0, 210, 10), {"building": "yes"})
    west = feature(5, box(200, 0, 205, 10), {"building:part": "yes"})
    east = feature(6, box(205, 0, 210, 10), {"building:part": "yes"})
    out = {f["id"]: f for f in _without_parts([ring, tower, alone, covered, west, east], proj)}
    assert out[1]["xz_minus_parts"].area == pytest.approx(60 * 40 - 20 * 20, rel=0.01)
    assert "xz_minus_parts" not in out[2] and "xz_minus_parts" not in out[3]
    assert out[4]["xz_minus_parts"].is_empty


def test_zero_area_ears_are_oriented_to_close_the_shell():
    from lidarmethod.buildings import _orient_slivers, _welded_closed
    # A tetrahedron's base split at a point on one edge: the collinear ear has no normal of its own.
    a, b, c, d, m = (np.array(p, float) for p in ((0, 0, 0), (4, 0, 0), (0, 0, 4), (1, 3, 1), (2, 0, 0)))
    tris = np.array([[a, m, d], [m, b, d], [b, c, d], [c, a, d], [a, c, b], [a, b, m]], dtype=np.float32)
    tris[5] = tris[5][::-1]                  # the ear's winding starts wrong
    assert not _welded_closed(tris)
    flip = _orient_slivers(tris)
    tris[flip] = tris[flip][:, ::-1]
    assert flip.tolist() == [False] * 5 + [True] and _welded_closed(tris)
