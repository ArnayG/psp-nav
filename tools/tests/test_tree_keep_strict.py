"""tree_keep_areas `strict` with `pin: trunk`: only the trees whose trunk stands inside the disk are pinned
(pin_tree); the rest of the chunk's trees are thinned under the normal cap as in any chunk (Notre Dame's God Quad,
round 7). Without `pin: trunk` a strict area still pins every tree of each chunk it touches."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import build_zone  # noqa: E402
import pnfmt as F  # noqa: E402

TRI = np.zeros((1, 3, 3))


def _tree(n, h=10.0):
    P = np.repeat(TRI, n, 0).copy()
    P[0, 1, 1] = h          # height = ptp of y (the thinning keeps the tallest)
    return (P, None)


def _chunk(monkeypatch, disks):
    monkeypatch.setattr(build_zone, "make_building", lambda rec: (np.repeat(TRI, 100 * (rec["level"] + 1), 0), None, None))
    plaza = np.array([[[0, 0, 0], [20, 0, 0], [0, 0, 20]]], float)
    cd = build_zone.ChunkData()
    cd.tree_keep, cd.tree_strict, cd.tree_paint_share = 1.0, True, 0.0
    if disks is not None:
        cd.tree_pin_disks = disks
    # 20 trees: two rows (z = 0, 20) of 10 at x = 0, 10 .. 90; the disk (centre 0, 10, r 42) holds x 0..40 of each
    for i in range(20):
        x = (i % 10) * 10.0
        cd.trees.append(build_zone.pin_tree(cd, x, 0.0 if i < 10 else 20.0, _tree(20, 8.0 + i % 10)))
    cd.bld = [{"level": 3, "P": np.repeat(TRI, 400, 0), "C": None} for _ in range(2)]    # 800, facades to 0: 200
    cd.paint = [(F.SUB_GROUND, np.repeat(plaza, 2, 0), None, 1) for _ in range(50)]  # 100 big pieces
    return cd


def test_pin_tree_marks_only_trunks_in_the_disk():
    cd = build_zone.ChunkData()
    cd.tree_pin_disks = [(0.0, 0.0, 30.0)]
    assert isinstance(build_zone.pin_tree(cd, 10.0, 20.0, _tree(3)), build_zone.PinnedTree)
    assert not isinstance(build_zone.pin_tree(cd, 30.0, 10.0, _tree(3)), build_zone.PinnedTree)
    plain = build_zone.ChunkData()        # no strict disk: never pinned
    assert not isinstance(build_zone.pin_tree(plain, 0.0, 0.0, _tree(3)), build_zone.PinnedTree)
    P, C = build_zone.pin_tree(cd, 0.0, 0.0, _tree(3))      # still unpacks as (P, C)
    assert len(P) == 3 and C is None


def test_strict_disk_pins_its_trees_and_thins_the_rest(monkeypatch):
    # 400 tree tris (20 x 20), 800 building, 100 paint = 1300; cap 600 (facades at 0 leave 700). The old
    # whole-chunk rule kept all 20 trees and stayed over (the God Quad build failure); now the 10 pinned stay and
    # the unpinned ones are thinned until the chunk fits
    cd = _chunk(monkeypatch, [(0.0, 10.0, 42.0)])
    pinned = [t for t in cd.trees if isinstance(t, build_zone.PinnedTree)]
    assert len(pinned) == 10
    build_zone.enforce_budget(cd, 600, None, simplify_fixed=True, campus=True)
    assert cd.tri_count() <= 600
    assert all(any(t is p for t in cd.trees) for p in pinned), "a pinned tree was cut"
    assert len(cd.trees) < 20


def test_strict_disk_keeps_unpinned_trees_while_they_fit(monkeypatch):
    # light overshoot: keep 1.0 holds the unpinned trees too until the facades are spent
    cd = _chunk(monkeypatch, [(0.0, 10.0, 42.0)])
    build_zone.enforce_budget(cd, 1100, None, simplify_fixed=True, campus=True)
    assert len(cd.trees) == 20 and cd.tri_count() <= 1100


def test_strict_chunk_without_disk_record_pins_every_tree(monkeypatch):
    # a hand-made strict chunk (no tree_pin_disks) keeps the old whole-chunk rule
    cd = _chunk(monkeypatch, None)
    build_zone.enforce_budget(cd, 600, None, simplify_fixed=True, campus=True)
    assert len(cd.trees) == 20 and cd.tri_count() > 600


def test_pinned_trees_survive_the_fit_snapshot_and_pickle(monkeypatch):
    import pickle
    cd = _chunk(monkeypatch, [(0.0, 10.0, 42.0)])
    snap = build_zone._fit_snapshot(cd)
    cd.trees = []
    build_zone._fit_restore(cd, snap)
    assert sum(isinstance(t, build_zone.PinnedTree) for t in cd.trees) == 10
    back = pickle.loads(pickle.dumps(cd.trees))     # chunk fits run in worker processes
    assert sum(isinstance(t, build_zone.PinnedTree) for t in back) == 10 and len(back[0]) == 2


def test_default_strict_area_pins_the_whole_chunk(monkeypatch):
    # without `pin: trunk` the area's disk record is unbounded (_build: radius inf): every tree in the chunk is
    # pinned, as before (Stanford's strict areas stay as they were)
    cd = _chunk(monkeypatch, [(0.0, 10.0, float("inf"))])
    assert all(isinstance(t, build_zone.PinnedTree) for t in cd.trees)
    build_zone.enforce_budget(cd, 600, None, simplify_fixed=True, campus=True)
    assert len(cd.trees) == 20 and cd.tri_count() > 600
