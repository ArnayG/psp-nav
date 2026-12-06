"""Hero house generator (models/hero_house.py) and its planner hook (zone_hero.py) on SYNTHETIC specs
(the real houses' parameters are private and never in tests)."""
import math
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from models import hero_house as HH  # noqa: E402
import zone_hero  # noqa: E402

COLONIAL = {
    "style": "midwest",
    "blocks": [
        {"rect": [-7.0, 7.0, -4.0, 6.0], "storeys": 2, "roof": "gable_x", "wall": "siding", "lower": "brick",
         "front": [{"kind": "window", "at": 5.0, "storey": 2, "shutters": True},
                   {"kind": "window", "at": 5.0, "storey": 1, "shutters": True},
                   {"kind": "window", "at": 1.0, "storey": 2, "units": 3, "w": 0.8, "arch_vent": True},
                   {"kind": "door", "at": 1.5, "sidelights": True}],
         "left": {"windows": 1}, "back": {"windows": 2}},
        {"rect": [-7.0, -0.5, -10.0, -4.0], "storeys": 1, "roof": "gable_z", "wall": "brick", "gable_wall": "siding",
         "front": [{"kind": "window", "at": -3.5, "units": 2, "shutters": True}],
         "left": [{"kind": "garage", "at": -7.0, "w": 3.0}]},
    ],
    "front_gables": [{"block": 0, "x0": -1.0, "x1": 5.0}],
    "porch": {"block": 0, "x0": 0.0, "x1": 6.8, "depth": 2.0, "columns": 4, "gap": [0.8, 2.3]},
    "chimney": {"x": -4.0, "z": 6.4},
    "yard": {"beds": "auto", "shrubs": "auto", "tree": [2.0, -9.0, 5.0, None], "ac": [-7.6, 2.0, 90], "patio": [-2, 3, 6, 9]},
}
CRAFTSMAN = {
    "style": "florida", "tile": False, "shutter_style": "board",
    "blocks": [
        {"rect": [-0.5, 8.0, 2.5, 10.0], "storeys": 2, "roof": "gable_x",
         "front": [{"kind": "door", "at": 1.1, "arch": True, "sidelights": True}]},
        {"rect": [-8.0, -0.5, -2.0, 5.5], "storeys": 1, "roof": "gable_z", "walls": {"front": "stone"},
         "gable_walls": {"front": "stone"}, "vent": "louver", "corbels": True,
         "front": [{"kind": "garage", "at": -4.25, "w": 4.9, "style": "carriage"}]},
        {"rect": [-8.0, 8.0, 10.0, 18.0], "storeys": 1, "roof": "hip"},
    ],
    "awnings": [{"block": 1, "x0": -7.0, "x1": -1.5}],
    "porch": {"block": 0, "x0": -0.5, "x1": 2.5, "depth": 3.0, "columns": 2, "railing": False, "taper": 0.07},
    "yard": {"pool": [-4, 4, 21, 26], "lanai": [-7, 7, 18, 28], "small_beds": [[7.2, 8.4, 22, 24]]},
}


@pytest.mark.parametrize("spec", [COLONIAL, CRAFTSMAN], ids=["colonial", "craftsman"])
def test_budgets_and_outputs(spec):
    res = HH.build(spec)
    assert 200 < res["tris"] <= HH.NEAR_MAX
    assert len(res["far"]) <= HH.FAR_MAX
    P, C = res["near"].bake()
    assert np.isfinite(P).all() and P[..., 1].min() > -0.01
    assert res["ridge"] > res["eave"] > 2.5
    assert res["footprint"].geom_type == "Polygon" and res["footprint"].area > 100
    assert res["garage_pt"] is not None and res["door_pt"] is not None
    assert all(w_ > 2.5 for _, w_ in res["blocks"])
    # everything sits within a few metres of the footprint (eaves, porch, chimney)
    x0, z0, x1, z1 = res["footprint"].bounds
    assert P[..., 0].min() > x0 - 4 and P[..., 0].max() < x1 + 4 and P[..., 2].min() > z0 - 4 and P[..., 2].max() < z1 + 4


def test_budget_trims_details_in_order():
    big = dict(COLONIAL)
    res_full = HH.build(big, near_max=5000)
    res = HH.build(big, near_max=res_full["tris"] - 20)
    assert res["tris"] <= res_full["tris"] - 20
    assert res["lod"]["shutters"]                    # the most recognisable detail is dropped last


def test_wall_hidden_by_taller_neighbour():
    # a 1-storey block flush in front of a 2-storey one: the 2-storey front wall starts at the low eave
    spec = {"blocks": [{"rect": [-5, 5, 0, 8], "storeys": 2, "roof": "hip"},
                       {"rect": [-5, 5, -6, 0], "storeys": 1, "roof": "hip"}]}
    res = HH.build(spec, near_max=5000)
    P, _, _ = res["near"].arrays()
    # no wall triangle of the main block's front (z == 0) below the low block's eave
    on = np.all(np.abs(P[..., 2]) < 1e-6, axis=1) & np.all(np.abs(P[..., 0]) <= 5 + 1e-6, axis=1)
    assert on.any()
    assert P[on][..., 1].min() >= HH.EAVE_1 - 1e-6


def test_merge_cols_splits_overlaps():
    a = (0.0, 2.0, [(1.0, 2.0, np.ones(3))])
    b = (1.0, 3.0, [(3.0, 4.0, np.zeros(3))])
    out = HH._merge_cols([a, b])
    assert [(round(s0, 2), round(s1, 2), len(o)) for s0, s1, o in out] == [(0.0, 1.0, 1), (1.0, 2.0, 2), (2.0, 3.0, 1)]


def test_yard_layout_and_props():
    res = HH.build(COLONIAL)
    yd = HH.yard_layout(COLONIAL, res)
    assert yd["paint"]["mulch"] and yd["paint"]["apron"]
    assert all(not g.intersects(res["footprint"].buffer(-0.05)) for g in yd["paint"]["mulch"])
    kinds = {p[0] for p in yd["props"]}
    assert {"hero_shrub", "hero_flower", "ac_unit"} <= kinds
    yc = HH.yard_layout(CRAFTSMAN, HH.build(CRAFTSMAN))
    assert yc["lanai"] is not None and yc["paint"]["pool"]
    for kind, opts in (("hero_shrub", {}), ("hero_flower", {}), ("ac_unit", {}), ("fence", {"len": 2.4}),
                       ("hero_mailbox", {"number": "1234"})):
        v = zone_hero.prop_pc(kind, 1.0, 2.0, 3.0, 45.0, opts)
        assert v and len(v) % 3 == 0 and all(len(t) == 4 for t in v)


def test_mailbox_digits():
    plain = HH.numbered_mailbox(0, 0, 0, 0, "")
    num = HH.numbered_mailbox(0, 0, 0, 0, "808")
    # vertices: "808" = 7 + 6 + 7 segments, x 2 sides x 2 tris, plus a 2-tri plate per side
    assert len(num) - len(plain) == 3 * ((7 + 6 + 7) * 2 * 2 + 2 * 2)


def test_zone_hook_without_spec():
    assert zone_hero.load_spec({}) is None
    assert zone_hero.load_spec({"hero_house": "does/not/exist.yaml"}) is None
    assert zone_hero.load_spec({"hero_house": {"blocks": []}}) == {"blocks": []}


def test_world_placement_matches_mesh_transform():
    rec = {"hero_origin": (10.0, -5.0, 30.0)}
    from shapely.geometry import Point
    to = zone_hero._xf(rec)
    from zone_common import Mesh
    m = Mesh()
    m.tri((2.0, 0, 3.0), (2.0, 1, 3.0), (2.5, 0, 3.0), (1, 1, 1))
    Pm, _, _ = m.transformed(yaw_deg=30.0, tx=10.0, tz=-5.0).arrays()
    wx, wz = to(2.0, 3.0)
    assert math.isclose(Pm[0, 0, 0], wx, abs_tol=1e-9) and math.isclose(Pm[0, 0, 2], wz, abs_tol=1e-9)
    g = zone_hero._poly_world(rec, Point(2.0, 3.0))
    assert math.isclose(g.x, wx, abs_tol=1e-9) and math.isclose(g.y, wz, abs_tol=1e-9)
