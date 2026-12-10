"""Tree templates (tools/models/trees.py) and the mature yard trees of style profiles (zone_suburb)."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import style_profile as SPf  # noqa: E402
import zone_suburb as ZS  # noqa: E402
from models import trees  # noqa: E402

MAX_TRIS = {"oak": 30, "live_oak": 30, "palm": 25, "shade_maple": 45, "shade_oak": 45, "shade_lean": 19, "tall_spruce": 18, "arborvitae": 15,
            # Stanford Open Campus Map species (tools/stanford_ocm_trees.py)
            "coast_live_oak": 19, "oak_lean": 11, "valley_oak": 25, "canary_palm": 25, "fan_palm": 21, "palm_far": 11,
            "eucalyptus": 27, "euc_lean": 11, "round_lean": 11, "redwood": 18, "olive": 19, "pine": 24, "stone_pine": 13}


@pytest.mark.parametrize("kind", sorted(trees._KINDS))
def test_template_sane(kind):
    for P, C in trees.templates(kind):
        assert len(P) == len(C) and len(P) <= MAX_TRIS.get(kind, 18)
        assert np.isfinite(P).all()
        assert P[..., 1].min() >= -1e-9
        if kind in MAX_TRIS:
            assert P[..., 1].max() <= 1.0 + 1e-9                # unit height
    assert kind in trees.FAR_COLOURS and kind in trees.WIDTH_SCALE


def test_mature_kinds_vary_in_colour_and_old_kinds_do_not():
    cols = {tuple(trees.templates("shade_maple")[k][1][-1]) for k in range(trees.N_YAW)}
    assert len(cols) > 1
    # older kinds stay untinted (Stanford near content unchanged)
    assert not {"broadleaf", "conifer", "palm", "oak", "maple", "midwest_oak", "spruce"} & set(trees.TINTS)


def test_mature_tree_size():
    """A 13 m shade maple is about 10-13 m across."""
    P, _ = trees.instance("shade_maple", 0, 0, 0, 13.0, trees.WIDTH_SCALE["shade_maple"], 0)
    span = max(np.ptp(P[..., 0]), np.ptp(P[..., 2]))
    assert 9.0 <= span <= 14.0


class _Plan:
    def __init__(self):
        self.trees = []


def _rec(prof, key):
    return {"spec": SPf.sample_house(prof, key)}


def test_mature_yard_trees_from_profile():
    prof = SPf.load_profile("midwest_2000s_traditional")
    P = _Plan()
    lots = 400
    placed = [ZS._mature_yard_trees(P, _rec(prof, k), 0.0, 0.0, 15.0, 12.0, 0.0, k, 1) for k in range(lots)]
    est = sum(1 for n in placed if n)
    assert 0.75 * lots < est < 0.95 * lots                  # mature_tree_share 0.85
    assert all(n in (0, 1, 2) for n in placed)
    kinds = {t[0] for t in P.trees}
    assert {"shade_maple", "shade_oak"} <= kinds
    for kind, x, z, h, _, _ in P.trees:
        lo, hi = ZS.MATURE_H[kind]
        assert lo - 1e-6 <= h <= hi + 1e-6
        assert abs(x) < 20 and abs(z) < 30                # on the lot
    # far from home the shade trees use the lean template
    P2 = _Plan()
    for k in range(100):
        ZS._mature_yard_trees(P2, _rec(prof, k), 0.0, 0.0, 15.0, 12.0, 0.0, k, 1, lean=True)
    assert not {"shade_maple", "shade_oak"} & {t[0] for t in P2.trees}


def test_profiles_without_mature_trees_place_none():
    prof = SPf.load_profile("florida_2000s_stucco")
    P = _Plan()
    assert sum(ZS._mature_yard_trees(P, _rec(prof, k), 0.0, 0.0, 15.0, 12.0, 0.0, k, 1) for k in range(50)) == 0
