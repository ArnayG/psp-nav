"""S1 Stanford hero fixes: round arcade heads with a recessed walk behind them (not flat dark panels),
the MemChu porch doors, the bbox_cut chunk mask, the smaller landmarks' models, the dataset sliver
filter and the Dish."""
import math
import os
import sys

import numpy as np
import pytest
from shapely.geometry import Polygon, box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models import facade, memchu  # noqa: E402
from zone_common import hexrgb  # noqa: E402


class FlatT:
    """Terrain stand-in: a plane at y = 0 (optionally a bowl)."""

    def __init__(self, f=None):
        self.f = f or (lambda x, z: np.zeros_like(np.asarray(x, float)))

    def y_at(self, x, z):
        return self.f(np.asarray(x, float), np.asarray(z, float))

    def heights_under(self, g):
        b = g.bounds
        xs, zs = np.meshgrid(np.linspace(b[0], b[2], 9), np.linspace(b[1], b[3], 9))
        return np.asarray(self.y_at(xs.ravel(), zs.ravel()), float)

    def min_under(self, g):
        return float(self.heights_under(g).min())

    def max_under(self, g):
        return float(self.heights_under(g).max())


def _tris(m):
    P, C, _ = m.arrays()
    return P.reshape(-1, 3, 3), C


def test_arcade_openings_are_recessed_not_dark_panels():
    poly = box(0, 0, 40, 14)
    m, _ = facade.footprint_building(poly, -0.4, 12.0, floors=3, windows="grid", arcade_edges={0}, ground_y=None)
    P, C = _tris(m)
    rgb = C.reshape(len(P), -1, 3).mean(axis=1)
    assert not np.any(np.all(np.isclose(rgb, facade.OPENING, atol=1e-3), axis=1)), "flat OPENING panels are back"
    # edge 0 runs along z = 0 (outward -z): the recess sits behind the wall plane, inside the footprint
    behind = (P[..., 2].max(axis=1) > 0.5) & (P[..., 2].min(axis=1) < facade.ARCADE_DEPTH + 0.1) & (P[..., 1].max(axis=1) < 5.0)
    assert behind.sum() >= 16
    assert P[..., 2].min() >= -1.0


def test_arch_heads_are_round():
    pts = facade._arch_pts(0.0, 2.0, 1.0, 2.0)
    assert len(pts) == facade.ARCH_SEGS + 1
    assert pts[0] == pytest.approx((0.0, 1.0)) and pts[-1] == pytest.approx((2.0, 1.0))
    assert pts[facade.ARCH_SEGS // 2] == pytest.approx((1.0, 2.0))
    # every point on the half ellipse: ((s - c) / r)^2 + ((y - y0) / h)^2 == 1
    for s, y in pts:
        assert (s - 1.0) ** 2 + (y - 1.0) ** 2 == pytest.approx(1.0)


def test_quad_arcade_walk_has_a_floor_and_no_hanging_wedges():
    from models import quad
    # a pier row on each side of one walk (back-to-back arcade segs over the same strip)
    segs = [((0.0, 0.0), (27.0, 0.0), (0.0, -1.0), 6.0), ((27.0, -6.0), (0.0, -6.0), (0.0, 1.0), 6.0)]
    m, posts = quad.arcade_runs(segs, lambda x, z: 0.0)
    P, C = _tris(m)
    flat = np.ptp(P[..., 1], axis=1) < 1e-6
    floors = flat & (P[..., 1].max(axis=1) < 1.0) & (P[..., 1].min(axis=1) > 0.1)
    assert floors.sum() >= 4                          # one quad per walk group, each side
    ys = sorted({round(float(y), 3) for y in P[floors][:, 0, 1]})
    assert len(ys) >= 2, "overlapping walk floors are coplanar (z-fighting)"
    assert min(ys) >= quad.FLOOR_LIFT - 1e-6          # above the ground paint
    # every triangle above the springing touches the arch crown band or a pier: nothing hangs below the
    # crown that is not part of a pier, a spandrel (which reaches the crown) or the floor
    lo = P[..., 1].max(axis=1) < quad.CROWN - 1e-3
    assert np.all(P[lo][..., 1].min(axis=1) < 1.0), "a triangle floats between floor and crown"
    assert len(posts) == 2 * (5 + 1)


def test_glazed_window_heads_stay_three_triangles():
    from zone_common import Mesh
    win, wall = hexrgb("#6E6C66"), hexrgb("#D9C3A0")
    for glazed, want in ((win, 3), (None, facade.ARCH_SEGS)):     # GE: only open arcade heads are round
        m = Mesh()
        facade._cell_rows(m, (0.0, 0.0), (1.0, 0.0), (0.0, -1.0), 2.0, [(2.0, 3.0, ("arch", wall, glazed, [(0.0, 2.0)]))])
        assert len(_tris(m)[0]) == want


def test_memchu_portals_are_wood_doors_under_gold_tympana():
    m = memchu.build(62.0, 40.0)
    _, C = _tris(m)
    rgb = C.reshape(len(C), -1, 3).mean(axis=1)
    assert not np.any(np.all(np.isclose(rgb, memchu.DARK, atol=1e-3), axis=1)), "the dark void portals are back"
    assert np.any(np.all(np.isclose(rgb, memchu.WOOD, atol=1e-3), axis=1))
    assert np.any(np.all(np.isclose(rgb, memchu.GOLD * 0.92, atol=1e-3), axis=1))


def test_strict_tree_keep_area_pays_with_paint_not_trees(monkeypatch):
    import build_zone
    import pnfmt as F
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 100 * (rec["level"] + 1), 0), None, None))
    plaza = np.array([[[0, 0, 0], [20, 0, 0], [0, 0, 20]]], float)        # 200 m2 a triangle: never "small" paint

    def chunk(strict):
        cd = type("CD", (), {})()
        cd.parts, cd.props, cd.tex, cd.trees = {}, [], [], []
        cd.trees_proc = [(np.repeat(tri, 10, 0), None) for _ in range(40)]           # 400
        cd.bld = [{"level": 3, "P": np.repeat(tri, 400, 0)} for _ in range(4)]       # 1600
        cd.paint = [(F.SUB_GROUND, np.repeat(plaza, 2, 0), None, 1) for _ in range(300)] + \
                   [(F.SUB_WATER, np.repeat(plaza, 50, 0), None, 1)]                  # 600 ground + 50 water
        cd.tree_keep, cd.tree_strict, cd.tree_paint_share = 1.0, strict, 1.0
        cd.tri_count = lambda: build_zone.ChunkData.tri_count(cd)
        return cd
    # keep 1.0 alone (Brown's greens): the facades go first, then the trees are halved away
    cd = chunk(False)
    build_zone.enforce_budget(cd, 1050, None, simplify_fixed=True, campus=True)
    assert len(cd.trees_proc) == 0 and len(cd.paint) == 301
    # strict, lightly over: paint pays what the small-tree thinning would have freed; trees and facades all stay
    cd = chunk(True)
    steps = build_zone.enforce_budget(cd, 2500, None, simplify_fixed=True, campus=True)
    assert steps == ["trees_proc_small_paid"] and len(cd.trees_proc) == 40 and cd.tri_count() <= 2500
    assert all(r["level"] == 3 for r in cd.bld)
    # strict (Stanford's White Plaza): every tree stays; the ground paint pays, the water stays
    cd = chunk(True)
    steps = build_zone.enforce_budget(cd, 1050, None, simplify_fixed=True, campus=True)
    assert len(cd.trees_proc) == 40 and cd.tri_count() <= 1050 and "trees_paid" in steps
    assert cd.paint[-1][0] == F.SUB_WATER
    # a landmark-bound chunk (over the cap whatever is cut) keeps its trees, and gives up only as much paint as
    # the trees would have freed (its GE stays where the plain order left it)
    cd = chunk(True)
    build_zone.enforce_budget(cd, 300, None, simplify_fixed=True, campus=True)
    assert len(cd.trees_proc) == 40 and len(cd.paint) == 101 and cd.tri_count() == 1050
    # paint_share caps what the paint gives up (White Plaza keeps its paving); the rest stays over the cap
    cd = chunk(True)
    cd.tree_paint_share = 0.25
    steps = build_zone.enforce_budget(cd, 1050, None, simplify_fixed=True, campus=True)
    assert len(cd.trees_proc) == 40 and len(cd.paint) == 226 and steps[-1] == "trees_kept"
    # lawn paint (on the lawn) pays first, the road (dark grey asphalt) last however small
    from zone_common import pack_abgr
    col = lambda rgb, n: np.repeat(pack_abgr(np.array(rgb, float))[None, None], n, 0).repeat(3, 1)
    road = (F.SUB_GROUND, plaza * 0.1, col((0.3, 0.3, 0.35), 1), 0)
    lawn = [(F.SUB_GROUND, np.repeat(plaza, 2, 0), col((0.37, 0.52, 0.22), 2), 0) for _ in range(3)]
    cd.paint = [road] + lawn
    assert build_zone._paint_pays(cd, 5) == 6 and cd.paint == [road]


def test_campus_trim_chunk_keeps_its_tallest_trees_over_props(monkeypatch):
    """zone `campus_trim` (Stanford): a core chunk whose buildings and paint fill the cap gives up its OSM props
    before its last trees, then keeps its tallest trees up to CAMPUS_TREE_FLOOR triangles with ground paint paying
    (at least CAMPUS_TREE_PAINT_KEEP of the paint stays). Round Hoover and Green had benches and no near tree."""
    import build_zone
    import pnfmt as F
    tri = np.zeros((1, 3, 3))
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(tri, 1000, 0), None, None))
    plaza = np.array([[[0, 0, 0], [20, 0, 0], [0, 0, 20]]], float)

    def chunk():
        cd = build_zone.ChunkData()
        cd.bld = [{"level": 0, "P": np.repeat(tri, 1000, 0), "C": None}]              # 1000, nothing left to cut
        cd.paint = [(F.SUB_GROUND, np.repeat(plaza, 2, 0), None, 1) for _ in range(50)]   # 100
        cd.props = [(np.repeat(tri, 10, 0), None, 0) for _ in range(8)]                 # 80 OSM props
        for i in range(20):                                                             # 200: tree i is i + 1 m
            P = np.repeat(tri, 10, 0).copy()
            P[0, 1, 1] = 1 + i
            cd.trees_proc.append((P, None))
        return cd
    # university zones: unchanged, the trees are halved away before the last props
    cd = chunk()
    build_zone.enforce_budget(cd, 1100, None, simplify_fixed=True, campus=True)
    assert cd.trees_proc == [] and cd.tri_count() <= 1100
    # campus_trim: the props go, the 4 tallest trees stay and 40 paint triangles pay for them
    monkeypatch.setattr(build_zone, "CAMPUS_TRIM", True)
    cd = chunk()
    steps = build_zone.enforce_budget(cd, 1100, None, simplify_fixed=True, campus=True)
    assert "props_before_trees" in steps and "trees_proc_floor_paid" in steps and cd.props == []
    assert sorted(float(np.ptp(P[..., 1])) for P, _ in cd.trees_proc) == [17, 18, 19, 20]
    assert len(cd.paint) == 30 and cd.tri_count() <= 1100
    # lighter: the 10 trees the first thinning left all stay, 40 paint triangles pay for the last 4 of them
    cd = chunk()
    steps = build_zone.enforce_budget(cd, 1160, None, simplify_fixed=True, campus=True)
    assert cd.props == [] and len(cd.trees_proc) == 10 and len(cd.paint) == 30 and cd.tri_count() <= 1160


def test_reraise_that_does_not_fit_keeps_the_levels_textured_walls(monkeypatch):
    """A dataset shell's bay walls are textured (rec['T']). A facade raise 1 -> 2 that did not fit restored P but
    left the attempt's T, so the Alumni Center kept its level-1 plinth and roof with no wall between (r18)."""
    import build_zone
    tri = np.zeros((1, 3, 3))

    def make(rec):
        n = 100 * rec["level"]
        rec["T"] = (np.repeat(tri, 42, 0), None, None, None) if rec["level"] == 1 else None
        return np.repeat(tri, n, 0), np.zeros((n, 3)), []
    monkeypatch.setattr(build_zone, "make_building", make)
    cd = build_zone.ChunkData()
    rec = {"level": 1, "P": np.repeat(tri, 100, 0), "C": None, "T": (np.repeat(tri, 42, 0), None, None, None)}
    cd.bld = [rec]
    steps = []
    build_zone.reraise(cd, 150, {id(rec): 2}, steps)
    assert rec["level"] == 1 and len(rec["P"]) == 100 and len(rec["T"][0]) == 42 and steps == []
    snap = build_zone._fit_snapshot(cd)
    rec["T"] = None
    build_zone._fit_restore(cd, snap)
    assert len(rec["T"][0]) == 42


def test_dataset_tower_does_not_hide_its_podiums_walls(monkeypatch):
    """stanford_ocm.mass_records: a tower's walls start 0.5 m under its podium's eave. party_walls counted the tower
    as grounded (min_h 0), so the podium's walls under the tower's stretch of the outline were dropped from the ground
    up and the tower floated (the Alumni Center, r18). Now only the 0.5 m band under the eave leaves the podium."""
    import build_zone
    calls = []
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (calls.append(rec) or rec["P"], rec["C"], rec["walks"]))
    tri = np.zeros((1, 3, 3))
    podium = {"parts": [box(0, 0, 40, 20)], "base_y": 0.0, "eaves": [10.0], "walks": [10.0], "P": tri, "C": None,
              "level": 2}
    tower = {"parts": [box(0, 0, 20, 20)], "base_y": 9.5, "eaves": [20.0], "walks": [20.0], "P": tri, "C": None,
             "level": 1, "ocm_mass": 20.0, "min_h": 0.0}
    cd = build_zone.ChunkData()
    cd.bld = [podium, tower]
    build_zone.party_walls({(0, 0): cd})
    assert not podium.get("hidden")
    (band,) = podium["hidden_y"][0]
    assert band[1:] == (9.5, 10.0)
    assert not tower.get("hidden") and not tower.get("hidden_y")


def test_bbox_cut_drops_only_the_cut_chunks():
    import build_zone
    cfg = {"origin": [37.4274, -122.1702], "chunk_size": 128, "bbox": [-122.19, 37.4083, -122.15, 37.4465]}
    full = set(build_zone.Zone("stanford", cfg=dict(cfg), out_dir="/nonexistent").chunks())
    cut_cfg = dict(cfg, bbox_cut=[[-122.20, 37.4424, -122.1760, 37.46], [-122.1600, 37.4424, -122.14, 37.46]])
    Z = build_zone.Zone("stanford", cfg=cut_cfg, out_dir="/nonexistent")
    kept = set(Z.chunks())
    assert kept < full
    gate = Z.chunk_of(*Z.proj.fwd(37.4425, -122.1655))           # Palm Drive at El Camino stays
    mall = Z.chunk_of(*Z.proj.fwd(37.4440, -122.1710))           # Stanford Shopping Center stays
    downtown = Z.chunk_of(*Z.proj.fwd(37.4445, -122.1560))       # Palo Alto beyond the gate is cut
    assert gate in kept and mall in kept and downtown in full and downtown not in kept
    # nothing below the cut's south edge is touched
    south = {ck for ck in full if (ck[1] + 0.5) * 128 > Z.proj.fwd(37.4424, -122.17)[1]}
    assert south <= kept


def test_minor_landmarks_stand_on_their_footprints():
    from models import stanford_minor as sm
    T = FlatT()
    hall = Polygon([(0, 0), (90, 0), (95, 60), (5, 70)])
    m, cols, top = sm.bing_concert(hall, T)
    assert 100 < len(m) < 1200 and 15 < top < 40 and sm.check_frame(m, hall) > 0.99
    maus = box(0, 0, 13, 8)
    m, cols, top = sm.mausoleum(maus, T)
    assert len(m) < 300 and 6 < top < 12 and sm.check_frame(m, maus) > 0.99
    bowl = Polygon([(0, 0), (100, 0), (100, 80), (0, 80)])
    T2 = FlatT(lambda x, z: 0.1 * np.hypot(x - 50, z - 10))         # rises away from the stage end
    m, cols, top = sm.frost(bowl, T2)
    assert len(m) < 700 and sm.check_frame(m, bowl) > 0.97
    fan = Polygon([(0, 0)] + [(120 * math.cos(t), 120 * math.sin(t)) for t in np.linspace(0, math.pi / 2, 12)])
    stadium = fan.buffer(18.0).intersection(box(-30, -30, 50, 50)).union(fan)
    m, cols, top = sm.sunken_diamond(fan, stadium, T)
    home, u = sm.diamond_frame(fan, stadium)
    assert math.hypot(*home) < 25.0 and u[0] > 0.5 and u[1] > 0.5          # home near the fan's apex, facing out
    assert len(m) < 1500 and cols


def test_dark_slivers_mask():
    import stanford_heroes as sh
    Q = np.array([[[0, 0, 0], [12, 0, 0], [12, 0, 0.2]],          # 12 m needle
                  [[0, 0, 0], [2, 0, 0], [0, 0, 2]]], float)        # ordinary triangle
    dark, light = np.full((2, 3), 0.1), np.full((2, 3), 0.7)
    assert sh.dark_slivers(Q, dark).tolist() == [True, False]
    assert not sh.dark_slivers(Q, light).any()


def test_stadium_rim_follows_the_berm():
    from models import stadium
    outer = Polygon([(math.cos(t) * 120, math.sin(t) * 90) for t in np.linspace(0, 2 * math.pi, 40)[:-1]])
    hole = Polygon([(math.cos(t) * 60, math.sin(t) * 35) for t in np.linspace(0, 2 * math.pi, 40)[:-1]])
    fp = Polygon(outer.exterior, [hole.exterior])
    # berm 10 m up on the west (the press box side), flat to the east
    m, rim = stadium.build(fp, 0.0, lambda x, z: np.where(np.asarray(x) < 0, 10.0 * np.clip((np.hypot(x / 1.2, z * 1.3) - 50) / 50, 0, 1), 0.0))
    P, _ = _tris(m)
    east = P[..., 0].min(axis=1) > 100
    assert east.any() and P[east][..., 1].max() < 4.0 + 1e-6    # the east rim sits low (no floating slab)
    assert rim > 9.0                                            # the west rim reaches the berm crest
    far, far_rim = stadium.build(fp, 0.0, None, far=True)
    assert len(far) < 400 < len(m) and far_rim == pytest.approx(14.0)
    ring = stadium.hidden_ring(fp)
    assert ring.area > 0.5 * (outer.area - hole.area)


def test_dish_model_budget():
    from models import dish
    near, far = dish.build(58.0), dish.build(58.0, far=True)
    assert 100 < len(near) <= 300 and len(far) <= 90
    P, _ = _tris(near)
    assert P[..., 1].max() > dish.PED_H + 10.0                 # the bowl rises well above its pedestal


def test_memchu_floodlight_is_a_smooth_warm_wash_not_mosaic_cells():
    """The night wash adds to the textured mosaic: one warm hue graded per vertex, no flat coloured cells."""
    import numpy as np
    from models import memchu
    for peak in (22.5, 24.0):
        P, C, _ = memchu.floodlights(80.0, 40.0, peak=peak).arrays()
        assert len(P) >= 40                                   # a fine grid, not a handful of big triangles
        assert C.max() <= 0.5                                 # never washes the mosaic out
        chroma = C / np.maximum(C.max(axis=-1, keepdims=True), 1e-9)
        assert np.allclose(chroma, chroma.reshape(-1, 3)[0], atol=1e-6)   # one hue: no MOSAIC blues/greens
        assert (np.ptp(C[..., 0], axis=1) > 1e-4).any()       # graded per vertex
        assert abs(P[..., 1].max() - (peak - 1.2)) < 1e-6     # reaches the gable top, no higher


def test_frost_has_its_stage_canopy_and_stone_rows():
    """Frost's stage house: a grey canopy roof over the stage on two towers, stone seat rows in front of it."""
    import numpy as np
    import shapely
    from shapely.geometry import Point, Polygon
    from models import stanford_minor as sm

    class Bowl:                        # lowest at (10, 30), rising away to the north-east
        def y_at(self, x, z):
            return 0.02 * ((np.asarray(x) - 10.0) ** 2 + (np.asarray(z) - 30.0) ** 2) ** 0.5 * 8.0

        def min_under(self, g):
            return float(np.min(self.y_at(*np.asarray(g.exterior.coords).T)))

        def max_under(self, g):
            return float(np.max(self.y_at(*np.asarray(g.exterior.coords).T)))
    poly = Polygon([(0, 20), (40, 0), (110, 60), (60, 110)])
    m, cols, top = sm.frost(poly, Bowl())
    P, C, _ = m.arrays()
    canopy = np.all(np.isclose(C, sm.CANOPY), axis=(1, 2))
    assert canopy.sum() == 2                                   # the roof's top surface
    stage = cols[0][0]
    roof = Polygon(P[canopy][0][:, [0, 2]].tolist() + P[canopy][1][:, [0, 2]].tolist()).convex_hull
    assert roof.contains(stage.buffer(-0.5)) or shapely.union_all([Polygon(t[:, [0, 2]]) for t in P[canopy]]).contains(stage)
    assert P[canopy][..., 1].min() > cols[0][1] + 7.0          # well above the stage floor
    assert len(cols) == 3 and all(abs(c[0].area - 2.4 * 2.4) < 0.2 for c in cols[1:])   # the two towers
    # the stage box is aligned with its collider (one frame for box and outline)
    st = np.all(np.isclose(C, sm.STAGE * 1.08), axis=(1, 2))
    assert st.any() and stage.buffer(0.05).contains(shapely.MultiPoint(P[st].reshape(-1, 3)[:, [0, 2]]))
    rows = np.all(np.isclose(C, sm.STONE_ROW), axis=(1, 2))
    assert rows.sum() >= 12
    c = stage.centroid
    d = np.hypot(P[rows][..., 0] - c.x, P[rows][..., 2] - c.y)
    assert 10.5 < d.min() and d.max() < 16.0                   # just past the canopy's front, below the terraces
    assert top >= P[..., 1].max() - 1e-6
    # with OSM's canopy outline (building=roof): the canopy is that outline and the stage stands under it
    c0, cb = np.array([16.0, 34.0]), np.array(poly.centroid.coords[0])
    ax_ = (cb - c0) / np.linalg.norm(cb - c0)
    pu = np.array([-ax_[1], ax_[0]])
    roof = Polygon([tuple(c0 + u * pu + v * ax_) for u, v in ((-15, -11), (15, -11), (16, 12), (-16, 12))])
    m, cols, top = sm.frost(poly, Bowl(), roof=roof)
    P, C, _ = m.arrays()
    canopy = np.all(np.isclose(C, sm.CANOPY), axis=(1, 2))
    lid = shapely.union_all([Polygon(t[:, [0, 2]]) for t in P[canopy]])
    assert abs(lid.area - roof.area) < 1.0 and lid.buffer(0.5).contains(cols[0][0])
    assert all(roof.buffer(1.5).contains(c[0]) for c in cols[1:])        # the towers carry its front
    rows = np.all(np.isclose(C, sm.STONE_ROW), axis=(1, 2))
    assert rows.any() and not shapely.MultiPoint(P[rows].reshape(-1, 3)[:, [0, 2]]).intersects(roof.buffer(-0.5))


def test_serra_sequence_is_two_steel_spirals_with_a_walkable_corridor():
    """Sequence (r21 view 101b): two lobes of plates 3.9 m tall about 20 m long, the corridor between them open."""
    import numpy as np
    import shapely
    from shapely.geometry import Point
    from models import serra
    m, cols = serra.build(10.0, 20.0, lambda x, z: 2.0 + 0.0 * np.asarray(x), yaw=0.0)
    P, C, _ = m.arrays()
    assert len(P) <= 400 and abs(P[..., 1].max() - (2.0 + serra.HEIGHT)) < 1e-6
    span = P[..., 0].max() - P[..., 0].min()
    assert 18.0 < span < 23.0 and 10.0 < P[..., 2].max() - P[..., 2].min() < 14.0
    solid = shapely.union_all([g for g, _ in cols])
    mid = (serra.R_OUT + serra.R_IN) / 2
    assert not solid.contains(Point(10.0 - serra.LOBE_DX, 20.0 - mid))       # in the corridor: free
    assert all(abs(t - (2.0 + serra.HEIGHT)) < 0.25 for _, t in cols)


def test_hard_tennis_courts_paint_blue_in_a_green_surround():
    """Taube (r21 view 103): DecoTurf courts are a green surround with the blue doubles court; a block outline
    holding mapped single courts stays green; sand is sand, grass stays pitch."""
    import collections
    from shapely.geometry import box as sbox
    import build_zone as B
    paint = collections.defaultdict(list)
    one = sbox(0, 0, 36.0, 18.0)
    assert B.court_paint(one, {"leisure": "pitch", "sport": "tennis", "surface": "decoturf"}, paint) == "court"
    play = paint["court_play"][0]
    assert abs(play.area - 23.77 * 10.97) < 0.5 and one.buffer(-1.0).contains(play)
    block = sbox(-5, -5, 80.0, 40.0)
    assert B.court_paint(block, {"leisure": "pitch", "surface": "decoturf"}, paint) == "court"
    B.court_blocks(paint)
    assert len(paint["court_play"]) == 1 and "court_block" not in paint      # it holds a mapped court
    lone = collections.defaultdict(list)
    B.court_paint(sbox(200, 0, 280, 40), {"leisure": "pitch", "surface": "decoturf"}, lone)
    B.court_blocks(lone)
    assert len(lone["court_play"]) == 4                                          # 80 m: four courts across
    assert all(abs(q.area - 23.77 * 10.97) < 0.5 for q in lone["court_play"])
    narrow = collections.defaultdict(list)
    B.court_paint(sbox(0, 0, 60, 20), {"leisure": "pitch", "surface": "decoturf"}, narrow)
    B.court_blocks(narrow)
    assert len(narrow["court_play"]) == 1 and abs(narrow["court_play"][0].area - 55 * 15) < 1.0
    assert B.court_paint(one, {"leisure": "pitch", "sport": "beachvolleyball", "surface": "sand"}, paint) == "pitch_sand"
    assert B.court_paint(one, {"leisure": "pitch", "sport": "soccer", "surface": "grass"}, paint) is None
