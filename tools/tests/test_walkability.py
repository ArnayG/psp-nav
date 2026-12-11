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


def test_tunnel_walk_on_a_party_wall_cuts_both_ranges():
    # Blair Arch: the tunnel walk is mapped on the shared edge of two ranges and, after footprint cleaning, lies a
    # hair outside both: it still cuts a passage through each, and a plain footway on an outer wall still doesn't
    west = Polygon([(0, 0), (19.99, 0), (19.99, 15), (0, 15)])
    east = Polygon([(20.01, 0), (40, 0), (40, 15), (20.01, 15)])
    pi = PathIndex([{"id": 1, "tags": {"highway": "footway", "tunnel": "yes"}, "coords": [(0.0, 20.0), (15.0, 20.0)]},
                    {"id": 2, "tags": {"highway": "footway"}, "coords": [(-0.01, 0.0), (-0.01, 40.0)]}],
                   lambda a, b: (b, a))
    for bld in (west, east):
        pl = plan_openings(bld, pi)
        assert len(pl["passages"]) == 1
        cut = pl["passages"][0].intersection(bld)
        assert cut.area > 15 * 2.0 and cut.bounds[3] - cut.bounds[1] >= 15 - 1e-6


def test_passage_soffit_follows_the_walk_and_a_mapped_height():
    import numpy as np
    from zone_buildings import FacadeStyle, detailed_building
    import campus_config
    bld = Polygon([(0, 0), (20, 0), (20, 15), (0, 15)])
    pi = PathIndex([{"id": 7, "tags": {"highway": "footway", "tunnel": "yes"}, "coords": [(-2.0, 10.0), (17.0, 10.0)]}],
                   lambda a, b: (b, a))
    pl = plan_openings(bld, pi)
    assert pl["passage_ways"] == [7]
    st = FacadeStyle((0.6, 0.6, 0.6), (0.1, 0.1, 0.1), (0.8, 0.8, 0.8))

    def soffit(opens):
        st.passage_open = opens
        m, _, _ = detailed_building(bld, 0.0, 16.0, st, np.array((0.4, 0.4, 0.4)), "flat", level=2, passages=pl["passages"])
        P, _, _ = m.arrays()
        c = P.mean(axis=1)
        inside = (np.abs(c[:, 0] - 10) < 1.5) & (c[:, 2] > 3) & (c[:, 2] < 12) & (np.ptp(P[:, :, 1], axis=1) < 1e-6)
        return sorted(set(np.round(c[inside, 1], 2)))[0]
    assert 4.0 < soffit(None) < 5.0                            # a storey over the floor
    assert soffit([(pl["passages"][0], 9.5)]) == 9.5
    assert soffit([(pl["passages"][0], 30.0)]) == 16.0 - 1.2      # never above the eave
    assert campus_config.passage_heights({"passage_heights": {"w/7": 9.5}}) == {7: 9.5}
    for bad in ({"r/7": 9.5}, {"w/7": 1.0}, {"w/x": 9.5}):
        with pytest.raises(ValueError):
            campus_config.passage_heights({"passage_heights": bad})


def test_passage_ending_on_a_corner_leaves_no_wall_across_its_ends():
    # the cut along a party wall ends on the footprint's corners: the difference left hair-thin spikes back along
    # the end edges to the party wall, which drew full-height walls across both open ends of Blair Arch's passage
    import math
    from shapely.geometry import LineString, Point
    from zone_buildings import FacadeStyle, _passage_walls
    from zone_common import Mesh
    from build_zone import clean_footprint
    st = FacadeStyle((0.6, 0.6, 0.6), (0.1, 0.1, 0.1), (0.8, 0.8, 0.8))
    for ang in range(0, 180, 7):
        t = math.radians(ang)

        def r(x, z):
            return (x * math.cos(t) - z * math.sin(t) + 0.123, x * math.sin(t) + z * math.cos(t) - 0.456)
        bld = clean_footprint(Polygon([r(0, 0), r(20, 0), r(20, 15), r(0, 15)]))[0]
        walk = LineString([r(20, 0), r(20, 15)])
        pi = PathIndex([{"id": 1, "tags": {"highway": "footway", "tunnel": "yes"}, "coords": [r(20, 0)[::-1], r(20, 15)[::-1]]}],
                       lambda a, b: (b, a))
        pl = plan_openings(bld, pi)
        assert len(pl["passages"]) == 1
        rest = _passage_walls(Mesh(), bld, pl["passages"], 0.0, 0.0, 12.0, st, 2)
        assert min(walk.distance(Point(c)) for c in rest.exterior.coords) > 1.0, ang
