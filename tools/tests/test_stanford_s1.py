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
