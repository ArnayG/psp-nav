"""Window-bay tiles fit each whole wall face (zone_common.face_fit_uv): whole bays across, whole storeys up, the
same mapping however the face is split into triangles or chunk pieces; plain wall tiles keep world tiling."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import campus_buildings
import stanford_ocm
import zone_lidar_buildings
from zone_common import Mesh, face_fit_uv, material_id, materials, planar_uv, wall_faces


def wall_quad(x0, x1, y0, y1, z=0.0):
    """Two triangles of a wall in the plane z, facing +z (outward), x0 -> x1 left to right seen from outside."""
    a, b, c, d = (x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)
    return np.array([[a, b, c], [a, c, d]], float)


def fan(points, centre):
    """A convex polygon (seen from +z, anticlockwise) split into triangles round an interior point."""
    pts = [np.asarray(p, float) for p in points]
    return np.array([[centre, pts[i], pts[(i + 1) % len(pts)]] for i in range(len(pts))], float)


def at(P, uv, x, y):
    """The uv a triangulated face maps onto the point (x, y) of the plane z = 0 (barycentric in the triangle holding it)."""
    for tri, t in zip(P, uv):
        a, b, c = tri[:, :2]
        m = np.array([b - a, c - a]).T
        if abs(np.linalg.det(m)) < 1e-12:
            continue
        s, r = np.linalg.solve(m, np.array([x, y]) - a)
        if s >= -1e-9 and r >= -1e-9 and s + r <= 1 + 1e-9:
            return t[0] + s * (t[1] - t[0]) + r * (t[2] - t[0])
    raise AssertionError((x, y))


def test_10m3_wall_with_3m_bays_holds_exactly_3_whole_bays_and_whole_storeys():
    P = wall_quad(0.0, 10.3, 0.0, 7.4)
    uv = face_fit_uv(P, 3.0, 3.6)
    assert np.allclose(np.ptp(uv[..., 0]), 3.0)              # round(10.3 / 3) = 3, stretched over the whole face
    assert np.allclose(np.ptp(uv[..., 1]), 2.0)              # round(7.4 / 3.6) = 2 storeys
    assert np.allclose(uv, np.rint(uv))                       # corners, ground and eave on tile edges: no cut window
    assert np.allclose(at(P, uv, 0.0, 0.0), (0, 2)) and np.allclose(at(P, uv, 10.3, 7.4), (3, 0))  # v = 0 = top row


def test_face_split_into_4_triangles_gets_one_consistent_mapping():
    quad = wall_quad(0.0, 10.3, 0.0, 7.4)
    split = fan([(0, 0, 0), (10.3, 0, 0), (10.3, 7.4, 0), (0, 7.4, 0)], np.array([4.1, 2.9, 0.0]))
    assert len(split) == 4
    ids, _ = wall_faces(split)
    assert len(set(ids.tolist())) == 1
    a, b = face_fit_uv(quad, 3.0, 3.6), face_fit_uv(split, 3.0, 3.6)
    for x, y in [(0.3, 0.2), (5.0, 3.7), (9.9, 7.0), (4.1, 2.9), (7.7, 1.1)]:
        assert np.allclose(at(quad, a, x, y), at(split, b, x, y))


def test_gable_and_stepped_base_fit_storeys_from_the_lowest_point_to_the_eave():
    # a gable end 9 m wide: eave 6.9 m, ridge 10 m, the ground stepping up 0.5 m over the right half
    pts = [(0, 0, 0), (4.5, 0, 0), (4.5, 0.5, 0), (9, 0.5, 0), (9, 6.9, 0), (4.5, 10, 0), (0, 6.9, 0)]
    P = fan(pts, np.array([3.0, 3.0, 0.0]))
    uv = face_fit_uv(P, 3.0, 3.5)
    assert np.allclose(at(P, uv, 0, 0), (0, 2))                    # anchored on the base: the ground floor is whole
    assert np.allclose(at(P, uv, 0, 6.9), (0, 0)) and np.allclose(at(P, uv, 9, 6.9), (3, 0))   # 2 storeys to the eave
    assert at(P, uv, 4.5, 10)[1] < 0                              # the gable carries on above the eave


def test_separate_stretches_of_one_plane_fit_on_their_own():
    P = np.concatenate([wall_quad(0, 7.0, 0, 7), wall_quad(12.0, 16.4, 0, 7)])   # a 5 m passage between them
    ids, _ = wall_faces(P)
    assert ids[0] == ids[1] != ids[2] == ids[3]
    uv = face_fit_uv(P, 3.0, 3.5)
    assert np.allclose(np.ptp(uv[:2, :, 0]), 2) and np.allclose(np.ptp(uv[2:, :, 0]), 1)
    assert np.allclose(uv[2:, :, 0].min(), 0)


def test_faces_of_other_walls_and_roofs_are_kept_apart():
    a, b, c, d = (0, 0, 0), (0, 0, -6), (0, 7, -6), (0, 7, 0)                    # a perpendicular wall at x = 0
    side = np.array([[a, b, c], [a, c, d]], float)
    roof = np.array([[(0, 7, 0), (0, 7, -6), (6, 7, -6)]], float)
    P = np.concatenate([wall_quad(0, 6, 0, 7), side, roof])
    ids, _ = wall_faces(P)
    assert ids[0] == ids[1] and ids[2] == ids[3] and ids[0] != ids[2] and ids[4] == -1


def test_non_window_materials_keep_continuous_world_tiling():
    P = wall_quad(0.0, 10.3, 0.0, 7.4)
    for name in ("limestone_ashlar", "marble_panel", "brick_flemish", "stucco"):
        assert materials()[material_id(name)].get("fit") is None
        m = Mesh()
        m.quad(*P[0], P[1][2], (0.8, 0.8, 0.8))
        m.mats()[0][:] = material_id(name)
        _, _, uv, _ = m.bake_tex()
        P2, _, _ = m.arrays()
        assert np.allclose(uv, planar_uv(P2, np.zeros(2, np.int64), materials()[name]["tile_m"]))
    # campus finish: a plain stone wall tile is world-tiled at tile_m as before
    spec = campus_buildings.materials()["limestone_ashlar"]
    _, _, uv = campus_buildings.texture_arrays(P, np.full((2, 3, 3), 0.8), np.zeros(2, bool), spec)
    assert np.allclose(np.ptp(uv[..., 0]), 10.3 / spec["tile_m"]) and np.allclose(np.ptp(uv[..., 1]), 7.4 / spec["tile_m"])


def test_window_bay_and_curtain_materials_carry_the_fit_flag():
    mats = materials()
    for name in ("bay_gothic", "bay_georgian", "bay_classical", "bay_modern", "bay_brutalist", "bay_gothic_tracery",
                 "glass_curtain"):
        assert mats[name]["fit"] == "bays" and mats[name]["bay_m"] > 0 and mats[name]["storey_m"] > 0


def test_mesh_bake_tex_fits_a_curtain_wall_per_face():
    m = Mesh()
    P = wall_quad(0.0, 11.0, 0.0, 9.0)
    m.quad(*P[0], P[1][2], (0.5, 0.6, 0.7))
    m.mats()[0][:] = material_id("glass_curtain")
    _, _, uv, _ = m.bake_tex()
    assert np.allclose(np.ptp(uv[..., 0]), 5) and np.allclose(np.ptp(uv[..., 1]), 4)   # 11/2.4 -> 5, 9/2.4 -> 4
    assert np.allclose(uv, np.rint(uv))


def test_campus_bay_band_cut_by_a_covered_stretch_keeps_one_mapping():
    # the level-1 bay band (plinth top 0.8 m to cornice 11.6 m) of a 20.5 m wall, the top-right corner cut away
    # (zone_buildings.cut_covered) so it is a five-triangle L, not a quad
    pts = [(0, 0.8, 0), (20.5, 0.8, 0), (20.5, 6.0, 0), (14.0, 6.0, 0), (14.0, 11.6, 0), (0, 11.6, 0)]
    P = np.concatenate([fan(pts[:4], np.array([10.0, 3.0, 0.0])), fan([pts[0], pts[3], pts[4], pts[5]], np.array([5.0, 8.0, 0.0]))])
    spec = campus_buildings.materials()["bay_gothic"]
    fits, _, uv = campus_buildings.texture_arrays(P, np.full((len(P), 3, 3), 0.8), np.zeros(len(P), bool), spec,
                                                  quads=True, tint=True, window_spacing=3.1, v_spacing=3.6)
    assert fits.all()
    assert np.allclose(at(P, uv, 0, 0.8), (0, 3)) and np.allclose(at(P, uv, 20.5, 0.8), (7, 3))   # 20.5/3.1 -> 7
    assert np.allclose(at(P, uv, 0, 11.6), (0, 0))      # 10.8 m / 3.6 -> 3 storeys, eave on a tile edge
    assert np.allclose(at(P, uv, 14.0, 6.0), at(P[:4], uv[:4], 14.0, 6.0))


def test_ocm_bay_uv_fits_each_face():
    P = np.concatenate([wall_quad(0, 9.4, 1.0, 12.0), fan([(12, 1, 0), (18, 1, 0), (18, 12, 0), (12, 12, 0)],
                                                           np.array([15.0, 4.0, 0.0]))])
    mid = material_id("bay_modern")
    uv = np.zeros((len(P), 3, 2))
    rec = {"T": (P, None, uv, np.full(len(P), mid)), "ocm": {"bay_tile": "bay_modern"},
           "st": SimpleNamespace(spacing=3.1, floor_h=3.6)}
    assert stanford_ocm.bay_uv(rec) == len(P)
    assert np.allclose(np.ptp(uv[:2, :, 0]), 3) and np.allclose(np.ptp(uv[2:, :, 0]), 2)
    assert np.allclose(at(P[2:], uv[2:], 12, 1), (0, 3)) and np.allclose(at(P[2:], uv[2:], 18, 12), (2, 0))
    assert np.allclose(np.ptp(uv[..., 1]), 3)           # 11 m / 3.6 -> 3 storeys


def test_lidar_wall_cut_at_a_chunk_edge_keeps_the_whole_face_fit():
    look = zone_lidar_buildings.Look(np.full(3, 0.7), np.full(3, 0.5), np.full(3, 0.9), "bay_modern", "stucco",
                                     "shingle_arch", "membrane_roof", "concrete", bay_m=3.2, storey_m=3.9)
    # an 18.7 m wall 8.5 m high, its cache uv in metres along the edge and up from the ground; the chunk edge at x = 5
    P = wall_quad(0.0, 18.7, 0.0, 8.5)
    uv = np.stack([P[..., 0], P[..., 1]], axis=-1)
    parts = np.zeros(2, np.uint8)
    full = zone_lidar_buildings.fit_walls(P, uv, parts, look)
    pieces = []
    for lo, hi in ((0.0, 5.0), (5.0, 18.7)):
        for tri, t in zip(P, full):
            poly = np.concatenate([tri, t], axis=1)
            poly = zone_lidar_buildings.clip_edge(poly, 0, lo, 1)
            poly = zone_lidar_buildings.clip_edge(poly, 0, hi, -1)
            if len(poly) >= 3:
                pieces += [[poly[0], poly[i - 1], poly[i]] for i in range(2, len(poly))]
    pieces = np.array(pieces)
    tris, tuv = pieces[..., :3], pieces[..., 3:]
    _, _, (tp, _, rep, ids) = zone_lidar_buildings.near(tris, tuv, np.zeros(len(tris), np.uint8), look)
    assert len(tp) == len(tris) and (ids == material_id("bay_modern")).all()   # the 5 m sliver keeps the bay tile
    assert np.allclose(at(tp, rep, 0, 0), (0, 1)) and np.allclose(at(tp, rep, 18.7, 0), (6, 1))   # 18.7/3.2 -> 6
    assert np.allclose(at(tp, rep, 18.7, 8.5), (6, -1))                     # 8.5/3.9 -> 2 storeys to the eave
    assert np.allclose(at(tp, rep, 5.0 - 1e-9, 4.0), at(tp, rep, 5.0 + 1e-9, 4.0), atol=1e-6)   # no seam at the cut
