"""tools/zone_nav.py: derived sidewalks, building cuts, lane side by country, nav.bin round trip."""
import math
import os
import sys

import pytest
from shapely.geometry import LineString, Point, box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import zone_nav as zn  # noqa: E402


def road(coords, hw=3.5, **tags):
    return (LineString(coords), hw, {"highway": "residential", **tags})


def test_sidewalk_offset_beyond_the_kerb():
    r = road([(0, 0), (200, 0)])
    sw = zn.derive_sidewalks([r], [])
    assert sw, "no sidewalks derived"
    north = [p for p in sw if p.centroid.y < 0 and 20 < p.centroid.x < 180]
    south = [p for p in sw if p.centroid.y > 0 and 20 < p.centroid.x < 180]
    assert north and south, "a sidewalk on each side"
    for p in north + south:
        for f in (0.1, 0.5, 0.9):
            q = p.interpolate(f, normalized=True)
            assert abs(abs(q.y) - (3.5 + zn.SIDEWALK_OFFSET)) < 0.05


def test_sidewalk_turns_junction_corners_and_skips_mapped_ones():
    a = road([(-100, 0), (100, 0)])
    b = road([(0, 0), (0, 100)])
    sw = zn.derive_sidewalks([a, b], [])
    corner = Point(5.0, 5.0)        # the inside corner of the T between the two roads
    assert min(p.distance(corner) for p in sw) < 1.5
    for p in sw:                    # never on a carriageway
        assert p.distance(a[0]) > 4.9 or p.distance(b[0]) > 4.9
    mapped = [LineString([(-100, 5.0), (100, 5.0)])]   # a mapped sidewalk along the south side
    sw2 = zn.derive_sidewalks([a], mapped)
    assert not [p for p in sw2 if p.centroid.y > 0 and -80 < p.centroid.x < 80]
    assert [p for p in sw2 if p.centroid.y < 0]
    none = zn.derive_sidewalks([road([(0, 0), (100, 0)], sidewalk="no")], [])
    assert none == []


def test_service_roads_get_no_derived_sidewalk():
    assert zn.derive_sidewalks([(LineString([(0, 0), (80, 0)]), 2.25, {"highway": "service"})], []) == []


def test_edges_crossing_a_building_are_cut():
    bld = box(40, -10, 60, 10)
    lines = [LineString([(0, 0), (100, 0)]), LineString([(0, 30), (100, 30)])]
    out = zn.split_by_obstacles(lines, [bld])
    through = [ln for ln, i in out if i == 0]
    assert len(through) == 2, "the path through the building is split in two"
    for ln in through:
        assert ln.distance(bld) >= zn.OBSTACLE_PAD - 1e-6
    assert [ln for ln, i in out if i == 1][0].length == pytest.approx(100)
    # a tiny leftover between two buildings is dropped
    out2 = zn.split_by_obstacles([LineString([(0, 0), (30, 0)])], [box(10, -5, 14.6, 5), box(15.4, -5, 20, 5)])
    assert all(ln.length >= 1.0 for ln, _ in out2) and len(out2) == 2


@pytest.mark.parametrize("country,left", [("US", False), ("CA", False), ("CN", False), ("GB", True), ("IN", True),
                                          ("gb", True), (None, False)])
def test_lane_side_by_country(country, left):
    assert zn.left_traffic(country) is left
    # riding north (-z) along x = 0: right-hand traffic keeps to +x (east), left-hand to -x
    x, z = zn.lane_point((0, 0), (0, -100), 0.5, 3.5, zn.left_traffic(country))
    assert z == pytest.approx(-50)
    assert (x < 0) is left and abs(x) == pytest.approx(zn.lane_offset(3.5))


def test_zone_country_from_the_catalogue():
    assert zn.zone_country("u_imperial") == "GB"
    assert zn.zone_country("u_bits-pilani") == "IN"
    assert zn.zone_country("stanford") == "US"


def test_nav_bin_round_trip(tmp_path):
    xz = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (20.0, 80.0), (0.0, 5.0)]
    edges = [(0, 1, zn.KIND_WALK, 2.0, zn.EF_PATH), (1, 2, zn.KIND_WALK, 2.0, zn.EF_PATH),
             (2, 3, zn.KIND_BIKE, 7.0, zn.EF_ONEWAY), (0, 4, zn.KIND_CROSS, 3.0, 0)]
    path = tmp_path / "nav.bin"
    nn, nc, size = zn.write_nav(str(path), xz, {i: 1.5 for i in range(5)}, {4: zn.NF_BENCH}, edges, left=True)
    flags, nodes, ch = zn.read_nav(str(path))
    assert flags & zn.HF_LEFT_TRAFFIC and size % 4 == 0
    assert nn == 4 and nc == 3, "the two walk edges through degree-2 node 1 merge into one chain"
    walk = [c for c in ch if c[2] == zn.KIND_WALK][0]
    assert len(walk[5]) == 3 and walk[5][1] == pytest.approx((10.0, 0.0))
    bike = [c for c in ch if c[2] == zn.KIND_BIKE][0]
    assert bike[3] & zn.EF_ONEWAY and nodes[bike[0]][:2] == (20.0, 0.0), "oneway keeps its direction"
    assert all(abs(a[0] - b[0]) <= 31.75 and abs(a[1] - b[1]) <= 31.75 for a, b in zip(bike[5], bike[5][1:]))
    assert bike[5][-1] == pytest.approx((20.0, 80.0)) and bike[4] == 7.0
    assert [n for n in nodes if n[3] & zn.NF_BENCH] and all(n[2] == 1.5 for n in nodes)


def test_long_chain_is_cut_into_bounded_pieces(tmp_path):
    pts = [(i * 2.0, math.sin(i) * 3) for i in range(130)]
    xz = list(pts)
    edges = [(i, i + 1, zn.KIND_WALK, 2.0, 0) for i in range(len(pts) - 1)]
    path = tmp_path / "nav.bin"
    zn.write_nav(str(path), xz, {i: 0.0 for i in range(len(xz))}, {}, edges, left=False)
    _, nodes, ch = zn.read_nav(str(path))
    assert len(ch) >= 3 and all(len(c[5]) - 2 <= zn.MAX_CHAIN_VERTS for c in ch)
    total = sum(math.dist(a, b) for c in ch for a, b in zip(c[5], c[5][1:]))
    ref = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    assert total == pytest.approx(ref, rel=0.02)


def test_prune_drops_dangling_crossings_and_small_components():
    xz = [(0, 0), (200, 0), (200, 10), (500, 500), (505, 500)]
    edges = [(0, 1, zn.KIND_WALK, 2.0, 0), (1, 2, zn.KIND_CROSS, 3.0, 0), (3, 4, zn.KIND_WALK, 2.0, 0)]
    out = zn.prune(edges, xz)
    assert out == [edges[0]]
