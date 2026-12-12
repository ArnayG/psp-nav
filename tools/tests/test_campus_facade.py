"""Campus street-level facades (tools/campus_facade.py), level-1 bay tiles, party walls and footprint cleaning
(tools/zone_buildings.py, tools/build_zone.py). Synthetic geometry only, offline."""
import math
import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import build_zone  # noqa: E402
import campus_buildings  # noqa: E402
import campus_facade  # noqa: E402
import zone_buildings as zb  # noqa: E402
import zone_detail  # noqa: E402
from zone_far import _extrude  # noqa: E402


def _edges(poly):
    c = np.asarray(orient(poly, 1.0).exterior.coords)
    return list(zip(c[:-1], c[1:]))


def test_shared_wall_is_dropped_on_both_sides():
    a, b = box(0, 0, 10, 10), box(10, 0, 20, 10)
    for me, other in ((a, b), (b, a)):
        pieces = [zb.visible_pieces(p, q, other) for p, q in _edges(me)]
        assert sum(1 for pc in pieces if pc == []) == 1           # exactly the shared edge goes
        assert sum(1 for pc in pieces if len(pc) == 1) == 3


def test_partly_shared_wall_is_split():
    a, b = box(0, 0, 10, 10), box(10, 0, 20, 6)
    (shared,) = [(p, q) for p, q in _edges(a) if p[0] == 10 and q[0] == 10]
    (piece,) = zb.visible_pieces(*shared, b)
    ys = sorted([piece[0][1], piece[1][1]])
    assert np.allclose(ys, [6, 10], atol=0.07)


def test_neighbour_across_an_alley_keeps_the_wall():
    a, b = box(0, 0, 10, 10), box(10.6, 0, 20, 10)
    assert all(len(zb.visible_pieces(p, q, b)) == 1 for p, q in _edges(a))


def test_tapering_sliver_neighbour_still_hides_the_wall():
    a = box(0, 0, 10, 40)
    sliver = Polygon([(10, 0), (10, 40), (12, 40)])       # 2 m wide at the top, nothing at the bottom
    (shared,) = [(p, q) for p, q in _edges(a) if p[0] == 10 and q[0] == 10]
    left = zb.visible_pieces(*shared, sliver)
    assert sum(np.hypot(*(q - p)) for p, q in left) < 2.0


def test_far_stand_in_drops_the_shared_wall():
    a, b = box(0, 0, 10, 10), box(10, 0, 20, 10)
    P, _, _ = _extrude(a, 0.0, 12.0, np.ones(3) * 0.5, np.ones(3) * 0.5).arrays()
    drop = zb.hidden_wall_mask(P, a, b)
    assert drop.sum() == 2 and np.allclose(P[drop][..., 0], 10.0)


def test_clean_footprint_removes_spikes_and_slits():
    spike = Polygon([(0, 0), (10, 0), (10, 10), (5, 10), (5, 20), (5.0005, 10), (0, 10)])
    slit = Polygon([(0, 0), (10, 0), (10, 10), (5, 10), (5, 2), (5.0005, 10), (0, 10)])
    for g in (spike, slit):
        (q,) = build_zone.clean_footprint(g)
        assert abs(q.area - 100.0) < 0.5
        assert len(q.exterior.coords) <= 6
    (q,) = build_zone.clean_footprint(box(0, 0, 30, 12))
    assert abs(q.area - 360.0) < 1e-6


def _style(cls, wall="#B8B0A0"):
    col = campus_buildings.colour(wall, wall)
    st = zone_detail.facade_style("campus", col, 7, None)
    st.floor_h = 3.2
    campus_facade.apply_style(st, cls)
    return st


def test_bay_tiles_one_quad_per_storey_band():
    mats = campus_buildings.materials()
    st = _style("georgian")
    st.bay = campus_facade.bay_colour(st.wall)
    assert not np.allclose(st.bay, st.wall, atol=1e-3)
    Q, Cq = [], []
    zb._edge_quads((0.0, 0.0), (31.0, 0.0), 0.0, -0.4, 13.0, st, 1, Q, Cq)
    bays = [q for q, c in zip(Q, Cq) if c[0] is st.bay]
    assert len(bays) == 1 and len(Q) <= 4                      # plinth, bay, cornice (+ top band)
    finish = {"wall": mats["brick_flemish"], "roof": mats["slate_roof"], "window": mats["window_colonial"],
              "bay": mats["bay_georgian"]}
    m = zone_detail.Mesh() if hasattr(zone_detail, "Mesh") else None
    from zone_common import Mesh
    m = Mesh()
    zb._emit_quads(m, Q, Cq)
    P, _, used, groups = campus_buildings.finish_mesh(m, finish, st.window, np.zeros(len(m), bool),
                                                      bay_colour=st.bay, bay_spacing=st.spacing, bay_floor=st.floor_h)
    (bay,) = [g for g in groups if g[0] == mats["bay_georgian"]["id"]]
    uv = bay[3]
    assert np.isclose(np.ptp(uv[..., 0]), round(31.0 / st.spacing))
    assert np.isclose(np.ptp(uv[..., 1]), round((13.0 - st.cornice - 0.75) / st.floor_h))


def test_building_class_mapping():
    mats = campus_buildings.materials()
    f = lambda name: {"wall": mats[name]}
    assert campus_facade.building_class("gothic", f("brick_flemish"), {}, {}) == "georgian"
    assert campus_facade.building_class("georgian", f("limestone_ashlar"), {}, {}) == "beaux_arts"
    assert campus_facade.building_class("gothic", f("glass_curtain"), {}, {}) == "curtain"
    assert campus_facade.building_class("modern", f("concrete_board"), {}, {}) == "brutalist"


def test_extras_stay_under_their_cap():
    for cls in ("gothic", "georgian", "beaux_arts", "modern", "brutalist"):
        st = _style(cls)
        fp = box(0, 0, 40, 16)
        info = {"cls": cls, "doors": [(20.0, 16.0, 0.0, 1.0, True)], "y_at": lambda x, z: 0.0,
                "roof_col": np.array([0.5, 0.5, 0.5]), "base_col": None, "portico": cls in ("georgian", "beaux_arts")}
        st.door_gaps = campus_facade.door_spans(fp, info["doors"], cls)
        em = campus_facade.extras(fp, -0.4, 14.0, st, info, y_at=lambda x, z: 0.0, roof="flat")
        assert 0 < len(em) <= campus_facade.EXTRA_TRIS_MAX, cls


def test_raised_neighbour_cuts_only_its_height_band():
    st = _style("georgian")
    a = box(0, 0, 10, 10)
    (shared,) = [(p, q) for p, q in _edges(a) if p[0] == 10 and q[0] == 10]
    Q, Cq = [], []
    zb._edge_quads(*shared, 0.0, -0.4, 12.0, st, 0, Q, Cq)
    zb.cut_covered(Q, Cq, 0, *shared, [(box(10, 0, 20, 10), 5.0, 12.0)])
    assert Q and max(max(p[1] for p in q) for q in Q) <= 5.0 + 1e-6      # only the band below the raised part stays


def _budget_chunk(n_bld=4, n_trees=40):
    """Chunk stand-in for enforce_budget: a building's triangle count is 100 per facade level above -1;
    every procedural tree is 10 triangles."""
    tri = np.zeros((1, 3, 3))
    cd = type("CD", (), {})()
    cd.parts, cd.paint, cd.props, cd.tex, cd.trees = {}, [], [], [], []
    cd.trees_proc = [(np.repeat(tri, 10, 0), None) for _ in range(n_trees)]
    cd.bld = [{"level": 3, "P": np.repeat(tri, 400, 0)} for _ in range(n_bld)]
    cd.tri_count = lambda: build_zone.ChunkData.tri_count(cd)
    return cd


def test_campus_budget_cuts_facades_last(monkeypatch):
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 100 * (rec["level"] + 1), 0), None, None))
    # 4 x 400 building + 400 tree tris = 2000: the smallest trees go first, every facade stays at level 3
    cd = _budget_chunk()
    for i, (P, C) in enumerate(cd.trees_proc):
        P = P.copy()
        P[0, 1, 1] = 1 + i                     # tree i is i + 1 m tall
        cd.trees_proc[i] = (P, C)
    steps = build_zone.enforce_budget(cd, 1800, None, simplify_fixed=True, campus=True)
    assert steps == ["trees_proc_small"] and all(r["level"] == 3 for r in cd.bld)
    assert len(cd.trees_proc) == 20 and min(np.ptp(P[..., 1]) for P, _ in cd.trees_proc) == 21   # the tallest stay
    # deeper cut: trees stop at TREE_KEEP, then the facades go (entrances kept on 3 -> 2)
    cd = _budget_chunk()
    steps = build_zone.enforce_budget(cd, 1500, None, simplify_fixed=True, campus=True)
    assert steps[:2] == ["trees_proc_small", "facade_2"] and len(cd.trees_proc) == 20 and cd.tri_count() <= 1500
    # non-campus zones keep the old order (procedural trees first)
    cd = _budget_chunk()
    steps = build_zone.enforce_budget(cd, 1600, None)
    assert steps[0] == "trees_proc" and all(r["level"] == 3 for r in cd.bld)
    # a `tree_keep_areas` chunk (a canopied green) keeps every tree until the facades are spent
    cd = _budget_chunk()
    cd.tree_keep = 1.0
    steps = build_zone.enforce_budget(cd, 1800, None, simplify_fixed=True, campus=True)
    assert steps[0] == "facade_2" and len(cd.trees_proc) == 40 and cd.tri_count() <= 1800


def test_campus_budget_drops_ground_detail_before_facades(monkeypatch):
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 100 * (rec["level"] + 1), 0), None, None))
    big = np.array([[[0, 0, 0], [20, 0, 0], [0, 0, 20]]], float)          # 200 m2 per triangle
    small = np.array([[[0, 0, 0], [2, 0, 0], [0, 0, 2]]], float)          # 2 m2
    cd = _budget_chunk(n_trees=0)
    cd.paint = [(3, np.repeat(big, 100, 0), None, 0), (3, np.repeat(small, 50, 0), None, 1)]   # path, a decal
    calls = []

    def repaint():                              # the chunk's paint without decals
        calls.append(1)
        return [cd.paint[0]]
    steps = build_zone.enforce_budget(cd, 1700, repaint, simplify_fixed=True, campus=True)
    assert steps == ["decals"] and calls and all(r["level"] == 3 for r in cd.bld) and len(cd.paint) == 1
    cd = _budget_chunk(n_trees=0)
    cd.paint = [(3, np.repeat(big, 100, 0), None, 0)] + [(3, small.copy(), None, 0) for _ in range(30)]
    steps = build_zone.enforce_budget(cd, 1710, None, simplify_fixed=True, campus=True)
    assert steps == ["paint_small"] and len(cd.paint) == 11 and all(r["level"] == 3 for r in cd.bld)


def test_keep_facade_buildings_are_cut_after_the_rest(monkeypatch):
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 100 * (rec["level"] + 1), 0), None, None))
    cd = _budget_chunk(n_bld=2, n_trees=0)
    cd.bld[0]["keep_facade"] = True             # the hero-adjacent range (campus yaml keep_facade)
    steps = build_zone.enforce_budget(cd, 500, None, simplify_fixed=True, campus=True)
    assert cd.bld[0]["level"] == 3 and cd.bld[1]["level"] == 0 and "facade_2_kept" not in steps
    cd = _budget_chunk(n_bld=2, n_trees=0)
    cd.bld[0]["keep_facade"] = True
    steps = build_zone.enforce_budget(cd, 300, None, simplify_fixed=True, campus=True)   # nothing else left
    assert cd.bld[1]["level"] == 0 and cd.bld[0]["level"] < 3 and "facade_2_kept" in steps


def test_keep_facade_references():
    import campus_config
    import pytest
    assert campus_config.keep_facade_keys({"keep_facade": ["w/12", "r/34", 56, "way/7"]}) == {
        ("way", 12), ("relation", 34), ("way", 56), ("way", 7)}
    assert campus_config.keep_facade_keys({}) == set()
    for bad in ("x/1", "w/abc", 0):
        with pytest.raises(ValueError):
            campus_config.keep_facade_keys({"keep_facade": [bad]})


def test_campus_budget_reraises_overshoot(monkeypatch):
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, rec["w"] * (rec["level"] + 1), 0), None, None))
    cd = _budget_chunk(n_bld=0, n_trees=0)
    # three small buildings (100 per level) cut first, then one big one (1000 per level) overshoots the cap
    cd.bld = [{"level": 3, "w": 100, "P": np.repeat(tri, 400, 0)} for _ in range(3)]
    cd.bld.append({"level": 3, "w": 1000, "P": np.repeat(tri, 4000, 0), "detail_priority": 1})
    cap = 4500   # 5200 tris: the small ones (cut first) free only 300, the big one then frees 1000
    steps = build_zone.enforce_budget(cd, cap, None, simplify_fixed=True, campus=True)
    assert "facade_reraise" in steps and cd.tri_count() <= cap
    assert sorted(r["level"] for r in cd.bld if r["w"] == 100) == [3, 3, 3]


def test_entrances_survive_the_level_3_strip():
    for cls in ("gothic", "georgian", "beaux_arts"):
        st = _style(cls)
        fp = box(0, 0, 40, 16)
        info = {"cls": cls, "doors": [(20.0, 16.0, 0.0, 1.0, True)], "y_at": lambda x, z: 0.0,
                "roof_col": np.array([0.5, 0.5, 0.5]), "base_col": None, "portico": cls in ("georgian", "beaux_arts")}
        st.door_gaps = campus_facade.door_spans(fp, info["doors"], cls)
        full = campus_facade.extras(fp, -0.4, 14.0, st, info, y_at=lambda x, z: 0.0, roof="flat")
        door = campus_facade.extras(fp, -0.4, 14.0, st, info, y_at=lambda x, z: 0.0, roof="flat", entrances_only=True)
        nodoor = campus_facade.extras(fp, -0.4, 14.0, st, dict(info, doors=[]), y_at=lambda x, z: 0.0, roof="flat",
                                      entrances_only=True)
        assert 0 < len(door) < len(full) and len(nodoor) == 0, cls


def test_campus_budget_marks_stripped_buildings_to_keep_entrances(monkeypatch):
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 100 * (rec["level"] + 1), 0), None, None))
    cd = _budget_chunk(n_trees=0)
    build_zone.enforce_budget(cd, 1200, None, simplify_fixed=True, campus=True)
    assert all(r["level"] == 2 and r.get("keep_entrances") for r in cd.bld)


def test_quad_pin_on_a_lawn_is_the_open_courtyard():
    quad = {"type": "collegiate_gothic_quad"}
    assert build_zone.courtyard_pin(quad, {"leisure": "park", "name": "Old Campus"})
    assert not build_zone.courtyard_pin(quad, {"building": "university"})
    assert not build_zone.courtyard_pin({"type": "stadium_bowl"}, {"leisure": "stadium"})


def test_courtyard_building_keeps_its_court_open():
    from zone_common import Mesh
    court = Polygon([(0, 0), (60, 0), (60, 40), (0, 40)], [[(15, 10), (45, 10), (45, 30), (15, 30)]])
    m = Mesh()
    zb.walls(m, court, 0.0, 12.0, np.array([0.6, 0.5, 0.4]))
    zb.flat_roof(m, court, 12.0, np.array([0.3, 0.3, 0.3]))
    P, _ = m.bake()
    P = np.asarray(P, float).reshape(-1, 3, 3)
    roof = P[np.ptp(P[:, :, 1], axis=1) < 1e-6]
    cx = roof[:, :, [0, 2]].mean(axis=1)
    assert len(roof) and not any(15 < x < 45 and 10 < z < 30 for x, z in cx)       # no roof over the court
    walls_ = P[np.ptp(P[:, :, 1], axis=1) > 1e-6]
    on_court = [t for t in walls_ if np.all((np.isclose(t[:, 0], 15) | np.isclose(t[:, 0], 45)) & (t[:, 2] >= 10) & (t[:, 2] <= 30))]
    assert on_court                                                                    # court walls face inward


def test_landmark_model_keeps_footprint_courts_open():
    # a chapel crown is a gable over the footprint's extent: it must not roof the court of a courtyard footprint
    court = Polygon([(0, 0), (40, 0), (40, 30), (0, 30)], [[(10, 8), (30, 8), (30, 22), (10, 22)]])
    rec = {"landmark": {"type": "chapel"}, "parts": [court]}
    courts = build_zone.landmark_courts(rec)
    span = [[0.0, 9.0, 0.0], [20.0, 12.0, 30.0], [40.0, 9.0, 0.0]]          # gable face across the court
    inside = [[12.0, 9.0, 10.0], [28.0, 9.0, 10.0], [20.0, 9.0, 20.0]]     # all over the court
    upright = [[15.0, 9.0, 15.0], [25.0, 9.0, 15.0], [25.0, 12.0, 15.0]]   # gable end standing in the court
    on_ring = [[10.0, 2.0, 8.0], [30.0, 2.0, 8.0], [30.0, 9.0, 8.0]]       # court wall
    P = np.array([span, inside, upright, on_ring])
    C = np.arange(12, dtype=np.uint32).reshape(4, 3)
    Q, QC = build_zone.cut_courts(P, C, courts, 1.0)
    assert len(Q) == len(QC) and len(Q) > 2
    assert any(np.allclose(t, on_ring) for t in Q)                         # walls on the ring stay
    cen = Q[:, :, [0, 2]].mean(axis=1)
    assert not shapely.contains_xy(courts, cen[:, 0], cen[:, 1]).any()     # nothing left over the court
    a = np.array(span)
    n = np.cross(a[1] - a[0], a[2] - a[0])
    rest = Q[(QC == C[0]).all(axis=1)]
    assert len(rest)                                                       # the gable outside the court survives
    assert np.allclose(((rest - a[0]) @ n), 0, atol=1e-6)                  # on the source plane
    assert (np.cross(rest[:, 1] - rest[:, 0], rest[:, 2] - rest[:, 0])[:, 1] * n[1] > 0).all()   # same facing
    plan = sum(Polygon(t[:, [0, 2]]).area for t in rest)
    assert math.isclose(plan, Polygon(a[:, [0, 2]]).difference(courts).area, rel_tol=1e-6)
    wings = [box(0, 0, 40, 8), box(0, 22, 40, 30), box(0, 8, 10, 22), box(30, 8, 40, 22)]   # a court of building:parts
    assert build_zone.landmark_courts({"landmark": {"type": "chapel"}, "parts": wings}).equals(courts)
    wing = {"landmark": {"type": "chapel"}, "parts": [box(0, 0, 40, 8)], "base_outline": court}   # pin on one part
    assert build_zone.landmark_courts(wing).equals(courts)
    assert build_zone.landmark_courts({"landmark": {"type": "chapel"}, "parts": [box(0, 0, 40, 8)]}) is None
    assert build_zone.landmark_courts({"landmark": {"type": "stadium_bowl"}, "parts": [court]}) is None
    assert build_zone.landmark_courts({"landmark": {"type": "collegiate_gothic_quad"}, "parts": [court]}) is None
    # `court_inset_m` holds the cut further off the court walls: a gate tower's oriel 3 m into the court stays
    deep = build_zone.landmark_courts({"landmark": {"type": "model", "parameters": {"court_inset_m": 4.0}}, "parts": [court]})
    assert courts.contains(Point(12.0, 15.0)) and not deep.contains(Point(12.0, 15.0)) and deep.contains(Point(20.0, 15.0))
    assert build_zone.landmark_courts({"landmark": None, "parts": [court]}) is None


def _gabled_rec(tags, hidden=None):
    import campus_config
    style = {**campus_config.STYLE, "wall_material": "brick_red", "roof_material": "slate_roof", "roof_shape": "gabled"}
    fp = box(0, 0, 30, 10)
    finish = campus_buildings.finish({"building": "university", "roof:shape": "gabled", "roof:angle": "45", **tags},
                                     style, key=3, height=16, area=fp.area)
    st = _style("gothic", "#845046")
    return {"parts": [fp], "base_y": -0.4, "top_y": 16.0, "st": st, "roof_col": finish["roof_col"], "roof": "gabled",
            "boxes": False, "level": 2, "id": 3, "passages": [], "canopy": False, "night_profile": "academic",
            "min_h": 0, "floor_y": None, "finish": finish, "landmark": None, "facade": None,
            "hidden": {0: hidden} if hidden is not None else {}}


def test_building_roof_landmark_keeps_its_model():
    # building=roof is a carport slab on posts ...
    rec = {**_gabled_rec({}), "canopy": True, "top_y": 3.0}
    P, _, _ = build_zone.make_building(rec)
    assert np.asarray(P).reshape(-1, 3)[:, 1].max() <= 3.0 + 1e-6
    # ... but a campus landmark mapped that way (a well-house, a gazebo) keeps its model on the body
    tall = (np.array([[[10, 3, 4], [12, 3, 4], [11, 9, 5]]], float), np.full((1, 3), 0xFFE0E0E0, np.uint32))
    rec = {**_gabled_rec({}), "canopy": True, "top_y": 3.0, "landmark": {"type": "model", "parameters": {}},
           "decoration": tall}
    P, _, _ = build_zone.make_building(rec)
    assert np.asarray(P).reshape(-1, 3)[:, 1].max() == 9.0


def test_stepped_gables_only_on_tagged_ranges_and_free_ends():
    plain, _, _ = build_zone.make_building(_gabled_rec({}))
    again, _, _ = build_zone.make_building(_gabled_rec({"roof:gable_end": "no"}))
    assert np.array_equal(np.asarray(plain), np.asarray(again))                  # no tag: the mesh is unchanged
    stepped, _, _ = build_zone.make_building(_gabled_rec({"roof:gable_end": "stepped"}))
    P0, P1 = np.asarray(plain).reshape(-1, 3, 3), np.asarray(stepped).reshape(-1, 3, 3)
    assert len(P1) > len(P0)
    new = P1[len(P0):] if np.allclose(P1[:len(P0)], P0) else P1
    # the new triangles stand on the two short ends (x = 0 and x = 30), at most `thick` (0.5 m) inside
    gable = [t for t in new if t[:, 1].max() > 8 and (t[:, 0].max() <= 0.55 or t[:, 0].min() >= 29.45)]
    assert gable and {0 if t[:, 0].max() <= 0.55 else 1 for t in gable} == {0, 1}
    assert all(t[:, 1].max() <= 16.0 + 0.8 + 0.4 + 1e-6 for t in gable)          # 0.8 m over the slope, capped ridge
    # a party wall over the east end: only the west end gets a parapet
    shared, _, _ = build_zone.make_building(_gabled_rec({"roof:gable_end": "stepped"}, hidden=box(30, 0, 50, 10)))   # the next range
    P2 = np.asarray(shared).reshape(-1, 3, 3)
    tall = lambda P, x0, x1: [t for t in P if t[:, 1].max() > 16.05 and x0 <= t[:, 0].min() and t[:, 0].max() <= x1]
    assert tall(P2, -0.1, 0.6) and not tall(P2, 29.4, 30.1)
    assert tall(P1, -0.1, 0.6) and tall(P1, 29.4, 30.1)


def test_roof_dormers_opt_in_near_detail_on_the_long_eaves():
    """campus roof_dormers: rows of dormers in a gabled roof's long slopes at near detail (level 3) only, on the
    slope between eave and ridge, none on a party-wall side; without the key the mesh is unchanged."""
    from models.campus_kit import dormers
    rec = _gabled_rec({})
    plain, _, _ = build_zone.make_building({**rec, "level": 3})
    rec3 = {**rec, "level": 3, "finish": {**rec["finish"], "dormers": {"spacing_m": 5.0, "width_m": 1.6}}}
    with_d, _, _ = build_zone.make_building(rec3)
    assert len(np.asarray(with_d).reshape(-1, 3, 3)) > len(np.asarray(plain).reshape(-1, 3, 3))
    low, _, _ = build_zone.make_building({**rec3, "level": 2})
    assert len(np.asarray(low).reshape(-1, 3, 3)) == len(np.asarray(build_zone.make_building(rec)[0]).reshape(-1, 3, 3))
    fp = box(0, 0, 30, 10)
    m = dormers(fp, 11.0, 16.0, "gabled", np.array([.4, .4, .45]), np.array([.9, .9, .9]), np.array([.2, .2, .25]))
    P, _, _ = m.arrays()
    assert len(P) == 2 * 4 * 13                                     # (30 - 2 * 2.2) // 5.5 a side, 13 tris each
    assert P[..., 1].min() >= 11.0 and P[..., 1].max() <= 16.0      # between the eave and the ridge
    assert P[..., 2].min() > 0.5 and P[..., 2].max() < 9.5          # inside the footprint, on the slopes
    one = dormers(fp, 11.0, 16.0, "gabled", np.ones(3), np.ones(3), np.ones(3), skip=(box(0, 10, 30, 20),))
    assert len(one.arrays()[0]) == 4 * 13 and one.arrays()[0][..., 2].max() < 5.0
    L = Polygon([(0, 0), (30, 0), (30, 10), (10, 10), (10, 30), (0, 30)])
    assert len(dormers(L, 11.0, 16.0, "gabled", np.ones(3), np.ones(3), np.ones(3)).arrays()[0]) == 0


def _t_footprint():
    """A T-shaped plan like Deering Library: a 64 x 16 m hall with a narrower 42 x 31 m block behind it."""
    return Polygon([(-32, -21), (32, -21), (32, -5), (21, -5), (21, 26), (-21, 26), (-21, -5), (-32, -5)])


def test_outline_parapet_follows_the_outline_not_the_bounding_box():
    from shapely.geometry import Point
    from models.campus_kit import outline_parapet
    from zone_common import Mesh, hexrgb
    poly = _t_footprint()
    m = Mesh()
    outline_parapet(m, poly, 15.0, 0.9, hexrgb("#D7CBB3"), keep=lambda x, z: z > -4.5)
    P = np.asarray(m.arrays()[0])
    assert len(P) == 3 * 2 * 3                      # the three edges behind the hall, three faces of two triangles
    worst = max(poly.distance(Point(v[0], v[2])) for tri in P for v in tri)
    assert worst <= 0.1 + 1e-6                      # never more than `proud` off the walls
    assert P[:, :, 2].min() >= -5.0 - 0.11          # nothing on the hall's own edges


def test_deering_parapet_does_not_float_past_the_stack_block():
    """The stack block's parapet used to be a box over the footprint's bounding box: on Deering's T-shaped plan it
    overhung the stack block by 3.5 m each side and read in game as a frame floating above the roof."""
    from shapely.geometry import Point
    from models import campus_northwestern as nw
    from zone_common import hexrgb
    poly = _t_footprint()
    params = {"front_deg": 180, "hall_depth_m": 16, "hall_eave_m": 19, "ridge_m": 28, "bays": 11}
    m = nw.deering(poly, 0.0, 15.0, params, hexrgb("#C8B89B"), hexrgb("#5F6E70"))
    P = np.asarray(m.arrays()[0])
    band = P[(P[:, :, 1].min(1) >= 14.99) & (P[:, :, 1].max(1) <= 15.95)]
    assert len(band)
    assert max(poly.distance(Point(v[0], v[2])) for tri in band for v in tri) <= 0.15


def test_fit_rect_pulls_hanging_corners_onto_the_footprint():
    """Gables and blocks placed from measured spans hung their corners in mid-air where the OSM outline runs inside
    them (Harvard Memorial Hall's nave 4.8 m, MIT Stata's brick blocks 4.4 m; the parapet triage, 2026-12-11)."""
    from shapely.geometry import Point
    from models.campus_kit import fit_rect
    poly = _t_footprint()
    assert fit_rect(poly, -30, 30, -20, -6) == (-30, 30, -20, -6)        # already on it: untouched
    u0, u1, v0, v1 = fit_rect(poly, -30, 30, -20, 25)                    # the hall's width carried over the stack block
    for u in (u0, u1):
        for v in (v0, v1):
            assert poly.distance(Point(u, v)) <= 0.8 + 1e-6
    assert u1 - u0 >= 40.0 and v1 - v0 >= 20.0                           # pulled in, not collapsed


def test_memorial_hall_gables_stay_on_a_narrower_footprint():
    from shapely.geometry import Point, Polygon
    from models import campus_harvard as hv
    from zone_common import hexrgb
    # the default nave/transept spans with the nave's west range 5 m narrower than they assume
    poly = Polygon([(-14.5, -31), (21.5, -31), (21.5, -11), (18, -11), (18, 43), (-7.5, 43), (-7.5, -11),
                    (-14.5, -11)])
    params = {"front_deg": 180, "height_m": 14}
    m = hv.memorial_hall(poly, 0.0, 14.0, params, hexrgb("#8A4E3E"), hexrgb("#5F646C"))
    P = np.asarray(m.arrays()[0])
    band = P[(P[:, :, 1].min(1) >= 13.5) & (P[:, :, 1].max(1) <= 20.0)]
    assert len(band)
    assert max(poly.distance(Point(v[0], v[2])) for tri in band for v in tri) <= 1.5


def test_wall_gables_rise_from_the_long_walls_and_meet_the_roof():
    """The Penn Quad's cross gables: flush with both long walls, apex below the main ridge, back points on the
    main slope (no gap or spike where they meet it), none on a party-wall side."""
    from shapely.geometry import Polygon, box
    from models.campus_kit import wall_gables
    from zone_common import hexrgb
    poly = Polygon([(-30, -7), (30, -7), (30, 7), (-30, 7)])
    m = wall_gables(poly, 13.0, 20.0, hexrgb("#845046"), hexrgb("#6E777B"), hexrgb("#30363C"))
    P = np.asarray(m.arrays()[0])
    assert len(P) == 2 * 4 * 5                               # two walls, four gables at 11 m, five triangles each
    assert P[:, :, 1].max() < 20.0 and P[:, :, 1].min() >= 13.0 - 0.15
    assert np.abs(P[:, :, 2]).max() <= 7.0 + 0.3             # nothing past the walls but the 0.25 m roof lip
    inner = P[np.abs(P[:, :, 2]) < 6.5]                      # the back points: on the 45-degree-ish main slope
    assert len(inner) and np.allclose(inner[:, 1], 13.0 + 7.0 * (1 - np.abs(inner[:, 2]) / 7.0), atol=0.05)
    party = box(-31, 6.5, 31, 7.5)
    half = np.asarray(wall_gables(poly, 13.0, 20.0, hexrgb("#845046"), hexrgb("#6E777B"), hexrgb("#30363C"),
                                  skip=[party]).arrays()[0])
    assert len(half) == len(P) // 2 and half[:, :, 2].max() < 0.5


def test_wall_gables_skip_notches_on_a_ragged_range_and_fit_a_short_unit():
    """A Penn Quad range with a deep notch in one long wall: gables only where the wall is on the eave line, none
    in the notch (the roof stands above the eave there); a short unit between party walls still gets one."""
    from shapely.geometry import Polygon
    from models.campus_kit import wall_gables
    from zone_common import hexrgb
    cols = (hexrgb("#845046"), hexrgb("#6E777B"), hexrgb("#30363C"))
    ragged = Polygon([(-30, -7), (30, -7), (30, 7), (12, 7), (12, 1), (-12, 1), (-12, 7), (-30, 7)])
    assert ragged.area < 0.85 * ragged.minimum_rotated_rectangle.area
    P = np.asarray(wall_gables(ragged, 13.0, 20.0, *cols).arrays()[0])
    assert len(P) == (4 + 2) * 5                             # four on the straight wall, two beside the notch
    north = P[P[:, :, 2].mean(axis=1) > 0]
    assert len(north) and (np.abs(north[:, :, 0]) > 12 - 0.01).all()
    short = Polygon([(0, -7), (12, -7), (12, 7), (0, 7)])
    assert len(np.asarray(wall_gables(short, 13.0, 20.0, *cols).arrays()[0])) == 2 * 5


def test_beinecke_recess_gets_the_box_underside_and_corner_piers():
    """Beinecke with the builder's `recess_m`: the marble box keeps the full footprint and gains a downward
    granite underside at the glass storey's top; the corner piers are `recess_piers_m` square at the corners."""
    from shapely.geometry import box
    from models import campus_yale
    poly = box(0, 0, 41, 27.3)
    plain = campus_yale.MODELS["beinecke"](poly, 0.0, 4.2, {"front_deg": 90}, None, None)
    rec = campus_yale.MODELS["beinecke"](poly, 0.0, 4.2, {"front_deg": 90, "recess_m": 4.0, "recess_piers_m": 2.2},
                                         None, None)
    P0, P = np.asarray(plain.arrays()[0]), np.asarray(rec.arrays()[0])
    assert len(P) == len(P0) + 2
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    under = P[(n[:, 1] < 0) & (np.abs(P[:, :, 1] - 4.18).max(axis=1) < 0.01)]
    assert len(under) == 2
    assert np.isclose(np.ptp(under[:, :, 0]), 41, atol=0.6) and np.isclose(np.ptp(under[:, :, 2]), 27.3, atol=0.6)
    low = P[P[:, :, 1].max(axis=1) <= 4.31]                   # the piers: vertical faces up to the storey's top
    assert set(np.round(low[:, :, 0].ravel(), 1)) == {0.0, 2.2, 38.8, 41.0}
    assert set(np.abs(np.round(low[:, :, 2].ravel(), 1))) == {0.0, 2.2, 25.1, 27.3}


def test_campus_budget_reraises_into_what_the_tree_cut_freed(monkeypatch):
    """Princeton's Blair Arch chunk: the facade cut ran to level 0 and the chunk was still over, so the trees were
    halved too, which left room under the cap; that room goes back to the facades (Buyers Hall's bays)."""
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 30 * (rec["level"] + 1), 0), None, None))
    cd = _budget_chunk(n_bld=0, n_trees=40)
    cd.bld = [{"level": 3, "P": np.repeat(tri, 120, 0), "keep_facade": True}]
    steps = build_zone.enforce_budget(cd, 160, None, simplify_fixed=True, campus=True)
    assert "trees_proc" in steps and steps[-1] == "facade_reraise"
    assert cd.bld[0]["level"] == 1 and cd.tri_count() <= 160


def test_nassau_cupola_stage_stretch_raises_the_belfry_not_the_lantern():
    """Nassau Hall's cupola (photo 12): `cupola_stage_stretch` makes the square base, the belfry and the bell dome
    taller; at 1 the geometry is unchanged, and the lantern keeps its length under a raised cupola_top_m."""
    from shapely.geometry import box
    from models import campus_princeton
    from zone_common import hexrgb
    poly = box(-30, -10, 30, 10)
    base = {"front_deg": 0, "roof_rise_m": 6.5, "cupola_scale": 1.35, "cupola_top_m": 35.0}
    fn = campus_princeton.MODELS["nassau_hall"]
    args = (poly, 0.0, 13.0)
    cols = (hexrgb("#A8936F"), hexrgb("#45494C"))
    P0 = np.asarray(fn(*args, base, *cols).arrays()[0])
    P1 = np.asarray(fn(*args, {**base, "cupola_stage_stretch": 1.0}, *cols).arrays()[0])
    assert np.array_equal(P0, P1)
    P2 = np.asarray(fn(*args, {**base, "cupola_stage_stretch": 1.65, "cupola_top_m": 43.0}, *cols).arrays()[0])
    assert len(P2) == len(P0) and P2[..., 1].max() == 43.0
    def lantern(P):                                           # the thin lantern and spire round the cupola's axis
        axis = P.reshape(-1, 3)[np.argmax(P[..., 1])][[0, 2]]
        near = (np.linalg.norm(P[..., [0, 2]] - axis, axis=-1) < 0.8).all(axis=1)
        return np.ptp(P[near][..., 1])
    assert abs(lantern(P2) - lantern(P0)) < 0.6


def test_range_dormers_stand_on_the_hip_slopes_round_a_courtyard_and_are_opt_in():
    """Princeton's range dormers (East Pyne view 10, Holder view 09): on every long wall, the courtyard's too,
    each dormer sits on the hip slope a quarter of the way up, clear of the corners' hips and valleys; without
    `dormer_spacing_m` the East Pyne model is unchanged."""
    from models import campus_princeton
    from zone_common import Mesh
    court = box(0, 0, 60, 40).difference(box(12, 12, 48, 28))
    m = Mesh()
    campus_princeton.range_dormers(m, court, 13.0, 6.0, np.array([0.4, 0.3, 0.25]), np.array([0.4, 0.4, 0.4]),
                                   np.array([0.8, 0.8, 0.7]))
    P, _, _ = m.arrays()
    assert len(P) and len(P) % 13 == 0
    roof = campus_buildings.Roof(court, 12.99, 19.0, {"shape": "hipped", "across": False, "direction": None,
                                                      "roof_height": 6.0, "roof_angle": 50})
    roof.rise, roof.eave = 6.0, 13.0                    # as range_roof sets them
    xz = P.reshape(-1, 3)[:, [0, 2]]
    assert shapely.contains_xy(court, xz[:, 0], xz[:, 1]).all()
    assert P[:, :, 1].min() >= 13.0 and P[:, :, 1].max() <= 19.0
    # the slate cheeks and gable roofs stand on the slope, never sunk into it (a dormer only where its own wall
    # is the nearest one back to its ridge, clear of the hips and valleys)
    _, C, _ = m.arrays()
    sl = P[np.all(np.isclose(C, 0.4), axis=(1, 2))].reshape(-1, 3)
    assert len(sl) and np.all(sl[:, 1] >= roof.height_at(sl[:, [0, 2]]) - 0.35)
    inner = shapely.distance(box(12, 12, 48, 28).boundary, shapely.points(xz)) < 6.0
    assert inner.any() and (~inner).any()              # round the courtyard as well as outside
    params = {"height_m": 13, "roof_rise_m": 6, "tower": False}
    plain = campus_princeton.east_pyne(court, 0.0, 13.0, params, None, None)
    dormered = campus_princeton.east_pyne(court, 0.0, 13.0, dict(params, dormer_spacing_m=7.0), None, None)
    assert len(dormered.arrays()[0]) > len(plain.arrays()[0])


def test_fourth_pass_model_options_are_opt_in_and_add_their_geometry():
    """East Pyne's oriel over the gate arch (Princeton view 10), Lobby 7's bronze mullions (MIT view 02) and Memorial
    Church's stouter portico shafts (Harvard view 09): each changes its model only when its parameter is set."""
    from models import campus_harvard, campus_mit, campus_princeton
    court = box(0, 0, 60, 40).difference(box(12, 12, 48, 28))
    pyne = {"height_m": 13, "roof_rise_m": 6, "tower_m": 22, "tower_w_m": 9, "tower_d_m": 12, "arch_w_m": 4,
            "arch_h_m": 5}
    n0 = len(campus_princeton.east_pyne(court, 0.0, 13.0, pyne, None, None).arrays()[0])
    P1 = campus_princeton.east_pyne(court, 0.0, 13.0, dict(pyne, oriel_w_m=5.2), None, None).arrays()[0]
    assert len(P1) > n0
    rect = box(0, 0, 60, 40)
    rog = {"height_m": 22.7, "portico_width_m": 24, "column_m": 13, "columns": 4, "front_deg": 180}
    r0 = campus_mit.rogers(rect, 0.0, 22.7, rog, None, None).arrays()[0]
    r1 = campus_mit.rogers(rect, 0.0, 22.7, dict(rog, lobby_mullions=True), None, None).arrays()[0]
    assert len(r1) > len(r0)
    church = {"height_m": 12, "front_deg": 180, "spire_top_m": 52.4}
    c0 = campus_harvard.memorial_church(box(0, 0, 50, 30), 0.0, 12.0, church, None, None).arrays()[0]
    c1 = campus_harvard.memorial_church(box(0, 0, 50, 30), 0.0, 12.0, dict(church, portico_column_r_m=0.98), None,
                                        None).arrays()[0]
    assert len(c1) == len(c0) and not np.allclose(c1, c0)


def test_preview_textures_cover_every_world_material():
    """Offline renders (campus_sbs, preview_zone) must texture what the app textures: every material in the world
    set (data/textures/world.ptx), the level-1 facade bay tiles included. Reading only the suburb and campus sets
    drew a bay-tiled wall as plain vertex colour, which read as a blank wall."""
    import yaml
    import preview_zone
    world = yaml.safe_load((Path(__file__).resolve().parents[1] / "textures" / "world" / "materials.yaml").read_text())
    tiles = preview_zone.load_preview_textures()
    assert {m["id"] for m in world["materials"]} <= set(tiles)
    assert any(m["name"].startswith("bay_") for m in world["materials"])


def test_budget_level0_keeps_the_bay_tile_at_the_plain_wall_cost():
    """campus_budget's last facade step (1 -> 0) flags the building `bay0`: its long walls keep the level-1 bay
    tile (windows painted in the texture) at exactly the triangles of a plain wall, so a chunk cut to level 0
    no longer shows blank boxes; short jogs stay plain as before."""
    import zone_detail
    poly = Polygon([(0, 0), (40, 0), (40, 14), (22, 14), (22, 15.5), (0, 15.5)])

    def mesh(level, bay0):
        st = zone_detail.facade_style("campus", np.array([0.6, 0.35, 0.28]), 1, 4)
        st.bay = campus_facade.bay_colour(st.wall)
        st.bay_level0 = bay0
        P, C, _ = zb.detailed_building(poly, 0.0, 14.0, st, np.array([0.4, 0.4, 0.4]), "flat", level=level)[0].arrays()
        return len(P), int(np.all(np.isclose(C, st.bay, atol=1e-3), axis=(1, 2)).sum())

    plain, bay0, level1 = mesh(0, False), mesh(0, True), mesh(1, False)
    assert plain[1] == 0 and bay0[1] > 0
    assert plain[0] == bay0[0] == level1[0]
    import inspect
    src = inspect.getsource(build_zone.campus_budget)
    assert 'rec["bay0"] = True' in src


def test_modern_vertical_glazing_draws_tall_strips_not_storey_ribbons():
    """facade:glazing=vertical on a modern campus building (Northwestern's Crowe Hall): tall window strips from the
    first sill to under the cornice between piers, instead of one ribbon per storey; opt-in, ribbons otherwise."""
    import zone_detail
    poly = box(0, 0, 30, 12)

    def windows(tags):
        st = zone_detail.facade_style("campus", np.array([0.75, 0.72, 0.66]), 1, 4)
        finish = {"facade_params": None}
        campus_facade.prepare(st, "modern", finish, tags, poly, 16.0, np.array([0.4, 0.4, 0.4]), None, None, None)
        P, C, _ = zb.detailed_building(poly, 0.0, 16.0, st, np.array([0.4, 0.4, 0.4]), "flat", level=2)[0].arrays()
        w = np.all(np.isclose(C, st.window, atol=1e-3), axis=(1, 2))
        return P[w]

    ribbons, strips = windows({}), windows({"facade:glazing": "vertical"})
    assert len(ribbons) and len(strips)
    h = lambda P: np.ptp(P[:, :, 1], axis=1).max()
    assert h(strips) > 8.0 > h(ribbons)                  # one strip runs most of the 16 m height
    assert getattr(zone_detail.facade_style("campus", np.array([0.7, 0.7, 0.7]), 1, 4), "vertical", False) is False
    # at facade level 1 (and the budget's last step) the bay tile is the vertical-strip one, id 61
    import campus_buildings
    for tags, want in (({}, "bay_modern"), ({"facade:glazing": "vertical"}, "bay_modern_vertical")):
        finish = {"facade_params": None}
        campus_facade.prepare(zone_detail.facade_style("campus", np.array([0.75, 0.72, 0.66]), 1, 4), "modern",
                              finish, tags, poly, 16.0, np.array([0.4, 0.4, 0.4]), None, None, None)
        assert finish["bay"] == campus_buildings.materials()[want]
    assert campus_buildings.materials()["bay_modern_vertical"]["id"] == 61


def test_levels_only_height_puts_the_pitched_roof_on_top_of_the_levels():
    """building:levels counts the storeys under the roof: a levels-only building's pitched roof goes on top (Penn's
    Quad, five levels under a 45-degree gable, showed two storeys of wall). Mapped heights / roof:height and flat
    roofs are unchanged; the added rise is capped."""
    range_ = box(0, 0, 40, 14)
    spec = {"shape": "gabled", "across": False, "direction": None, "roof_height": None, "roof_angle": 45.0}
    add = campus_buildings.levels_roof_rise(range_, spec, "osm_levels")
    assert math.isclose(add, 7.0, abs_tol=0.05)                      # half the 14 m depth at 45 degrees
    roof = campus_buildings.Roof(range_, 0.0, 16.0 + add, spec)
    assert roof.eave >= 16.0 - 1e-6                                  # five levels of wall below the eave
    assert campus_buildings.levels_roof_rise(range_, spec, "osm_height") == 0.0
    assert campus_buildings.levels_roof_rise(range_, dict(spec, roof_height=5.0), "osm_levels") == 0.0
    assert campus_buildings.levels_roof_rise(range_, dict(spec, shape="flat"), "osm_levels") == 0.0
    deep = campus_buildings.levels_roof_rise(box(0, 0, 60, 40), spec, "osm_levels")
    assert deep == campus_buildings.LEVELS_ROOF_MAX_M


def test_untextured_model_decoration_stays_plain():
    """A model with no `with m.material(...)` faces keeps the plain path: only `decoration`, baked as before."""
    from zone_common import Mesh
    from models import prims
    m = Mesh()
    prims.box(m, 5, 5, 2, 2, 16, 20, np.array([0.6, 0.55, 0.5]))
    keys = build_zone.landmark_decoration(m)
    assert set(keys) == {"decoration"}
    P0, C0 = m.bake()
    assert np.array_equal(keys["decoration"][0], P0) and np.array_equal(keys["decoration"][1], C0)
    rec = {**_gabled_rec({}), "landmark": {"type": "model", "parameters": {}}, **keys}
    P, C, _ = build_zone.make_building(rec)
    body = build_zone.make_building({**_gabled_rec({}), "landmark": {"type": "model", "parameters": {}}})
    assert np.array_equal(np.asarray(P).reshape(-1, 3, 3), np.concatenate([np.asarray(body[0]).reshape(-1, 3, 3), P0]))
    assert np.array_equal(C, np.concatenate([body[1], C0])) and "T" not in rec


def test_textured_model_decoration_goes_to_textured_submeshes():
    """Faces a model draws inside `with m.material(...)` leave the plain mesh for rec["T"] (PNCK v2 near
    submeshes with planar UVs); the far stand-in's `decoration` still holds every face."""
    from zone_common import Mesh, material_id
    from models import prims
    m = Mesh()
    prims.box(m, 5, 5, 2, 2, 16, 20, np.array([0.6, 0.55, 0.5]))            # plain: 10 triangles
    with m.material("gothic_rubble"):
        prims.box(m, 20, 5, 4, 4, 16, 24, np.array([0.56, 0.53, 0.48]))     # textured: 10 triangles
    keys = build_zone.landmark_decoration(m)
    assert len(keys["decoration"][0]) == 20
    rec = {**_gabled_rec({}), "landmark": {"type": "model", "parameters": {}}, **keys}
    P, C, _ = build_zone.make_building(rec)
    body = build_zone.make_building({**_gabled_rec({}), "landmark": {"type": "model", "parameters": {}}})
    assert len(np.asarray(P).reshape(-1, 3, 3)) == len(np.asarray(body[0]).reshape(-1, 3, 3)) + 10
    TP, TC, TUV, TM = rec["T"]
    assert len(TP) == 10 and set(TM.tolist()) == {material_id("gothic_rubble")}
    assert np.abs(TUV).max() > 0                                          # tiled, not a zero UV
