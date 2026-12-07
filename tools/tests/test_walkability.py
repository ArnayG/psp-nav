"""Walkability of the built Stanford zone (tools/walkability.py): the spawn reaches the rest of the
campus, the Main Quad opens at its north, west and east arches, every OSM path that crosses a
building has a passage cut, and no unreachable pocket has a mapped path running into it."""
import os
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import walkability as W  # noqa: E402
from zone_buildings import PathIndex, plan_openings  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

ZDIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "data", "zones", "stanford")
HAVE = os.path.exists(os.path.join(ZDIR, "chunks.pak"))


@pytest.fixture(scope="module")
def rep():
    if not HAVE:
        pytest.skip("Stanford zone not built")
    return W.analyze("stanford", ZDIR)


def test_spawn_reaches_campus(rep):
    assert rep["spawn_free"]
    assert rep["spawn_reaches_edge"]
    assert rep["reachable_m2"] > 5_000_000


def test_no_path_crosses_a_collider(rep):
    if not rep["paths_checked"]:
        pytest.skip("no OSM cache")
    assert rep["blocked_paths"] == [], rep["blocked_paths"][:10]


def test_no_unreachable_pocket_with_paths(rep):
    if not rep["paths_checked"]:
        pytest.skip("no OSM cache")
    assert rep["path_pockets"] == [], rep["path_pockets"][:10]


def test_label_runs():
    g = np.zeros((7, 9), bool)
    g[1:3, 1:4] = True          # pocket A
    g[4:6, 5:8] = True          # pocket B
    g[2, 3:6] = True            # joins A to ... row 2 cols 3-5
    g[3, 5] = True              # ... down to B
    lab, areas = W.label_runs(g)
    assert lab[1, 1] == lab[5, 7] >= 0
    assert sorted(areas.tolist()) == [g.sum()]
    g[3, 5] = False
    lab, areas = W.label_runs(g)
    assert lab[1, 1] != lab[5, 7]


def test_plan_openings_passage_and_arcade():
    # a 40 x 12 m block: a path crosses it (passage) and one runs 3 m inside its long edge (arcade)
    bld = Polygon([(0, 0), (40, 0), (40, 12), (0, 12)])
    # coords are (lat, lon); fwd maps (a, b) -> (x, z) = (b, a)
    pi = PathIndex([{"id": 1, "tags": {"highway": "footway"}, "coords": [(-5.0, 20.0), (17.0, 20.0)]},
                    {"id": 2, "tags": {"highway": "cycleway"}, "coords": [(3.0, -10.0), (3.0, 50.0)]}],
                   lambda a, b: (b, a))
    pl = plan_openings(bld, pi)
    assert pl["strips"], "arcade strip along the edge"
    assert all(s.area < 0.5 * bld.area for s, _ in pl["strips"])
    assert pl["passages"], "passage where the footway crosses"
    assert pl["arcade_segs"]
