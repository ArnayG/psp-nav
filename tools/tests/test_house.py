"""Budget and layout checks for the suburban house models (models/house.py)."""
from pathlib import Path
import sys

import numpy as np
import pytest
from shapely.geometry import Polygon
from shapely import affinity

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import house as H  # noqa: E402

SHAPES = {
    "rect": [(0, 0), (15, 0), (15, 11), (0, 11)],
    "L": [(0, 0), (16, 0), (16, 8), (9, 8), (9, 13), (0, 13)],
    "T": [(0, 0), (18, 0), (18, 7), (12, 7), (12, 14), (6, 14), (6, 7), (0, 7)],
    "jog": [(0, 0), (6, 0), (6, -1.5), (13, -1.5), (13, 0), (17, 0), (17, 12), (0, 12)],
    "skew": [(0, 0), (14, 2), (13, 12), (-1, 10)],
}


@pytest.mark.parametrize("name", sorted(SHAPES))
@pytest.mark.parametrize("storeys, roof, brick, tile", [(1, "gable", False, False), (2, "gable", True, False),
                                                      (1, "hip", False, True), (2, "hip", True, False)])
def test_footprint_house_budget(name, storeys, roof, brick, tile):
    g = Polygon(SHAPES[name])
    loc = affinity.translate(g, -g.centroid.x, -g.centroid.y)
    r = H.footprint_house(loc, storeys, roof, brick=H.MIDWEST_BRICK[0] if brick else None, porch=True,
                          front=(0.0, -1.0), seed=7, tile=tile, style="florida" if tile else "midwest")
    assert 20 <= len(r["near"]) <= H.POLY_NEAR_MAX
    assert len(r["far"]) <= H.FAR_MAX
    eave = H.EAVE_2 if storeys == 2 else H.EAVE_1
    assert r["ridge"] > eave and eave <= r["walk_top"] <= r["ridge"]
    P, _, _ = r["near"].arrays()
    assert np.isfinite(P).all() and P[..., 1].min() >= -1e-6


@pytest.mark.parametrize("storeys", (1, 2))
@pytest.mark.parametrize("garage", (None, "left", "right"))
@pytest.mark.parametrize("porch", (None, "door", "full"))
def test_house_budget_and_brick(storeys, garage, porch):
    r = H.house(15, 12, storeys, "gable", garage=garage, brick=H.MIDWEST_BRICK[1], porch=porch, seed=3)
    assert len(r["near"]) <= H.NEAR_MAX and len(r["far"]) <= H.FAR_MAX
    r2 = H.house(15, 12, storeys, "gable", garage=garage, seed=3, near_max=H.PROC_NEAR_MAX)
    assert len(r2["near"]) <= H.PROC_NEAR_MAX


def test_poly_layout_finds_projecting_garage():
    # a 7 m garage block projecting 3 m towards the street (-z) from a 20 m wide house
    g = Polygon([(0, 0), (7, 0), (7, -3), (14, -3), (14, 0), (20, 0), (20, 10), (0, 10)])
    loc = affinity.translate(g, -g.centroid.x, -g.centroid.y)
    lay = H.poly_layout(loc, (0.0, -1.0))
    assert lay["garage"] is not None and lay["garage_pt"] is not None
    assert lay["garage_pt"][1] < -5.0                  # on the projecting front wall
    assert lay["door"][0] != lay["garage"][0]
