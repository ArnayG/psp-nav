"""tools/zone_ambient.py: generated benches, catch spots, suburb life, campus size; real zones when built."""
import json
import os
import sys

import pytest
from shapely.geometry import LineString, Point, box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import zone_ambient as za  # noqa: E402


class FakeNav:
    """za.Nav stand-in: walk lines and roads given directly."""

    def __init__(self, walk=(), roads=()):
        self.walk, self.roads = list(walk), list(roads)
        self.roads_w = [6.0] * len(self.roads)
        self.paths, self.paths_w = list(self.walk), [2.4] * len(self.walk)
        self.nodes = [c for ln in self.walk for c in (ln.coords[0], ln.coords[-1])]

    ok = True

    def walk_dist(self, x, z, maxd=200.0):
        return min((ln.distance(Point(x, z)) for ln in self.walk), default=1e9)

    def on_road(self, x, z, pad=1.0):
        return any(ln.distance(Point(x, z)) < 3.0 + pad for ln in self.roads)

    def snap(self, x, z, maxd):
        best = min(self.nodes, key=lambda n: (n[0] - x) ** 2 + (n[1] - z) ** 2, default=None)
        return best if best and Point(best).distance(Point(x, z)) <= maxd else None


def test_students_share_grows_with_campus_size():
    assert za.students_share(10) == 0.6
    assert za.students_share(25) == 0.6
    assert za.students_share(100) > za.students_share(40)
    assert za.students_share(400) == 0.9 == za.students_share(3000)


def test_generated_benches_beside_paths_out_of_buildings():
    path = LineString([(0, 0), (300, 0)])
    other = LineString([(150, -50), (150, 50)])
    bld = za.Blocked([box(40, -12, 80, 1.0)])          # a building right beside the path's south side
    nav = FakeNav([path, other])
    campus = box(-10, -100, 310, 100)
    out = za.gen_benches([path, other], [2.4, 2.4], campus, bld, nav, [(200.0, 2.0)], 50, spacing=25.0)
    assert out, "no benches generated"
    for x, z, yaw in out:
        assert not bld(x, z, 0.6), "bench inside / against the building"
        assert 1.5 < min(path.distance(Point(x, z)), other.distance(Point(x, z))) < 2.6, "bench not beside a path"
        assert Point(x, z).distance(Point(200, 2)) >= 25.0, "too close to the OSM bench"
    for i, (x, z, _) in enumerate(out):
        for a, b, _ in out[i + 1:]:
            assert (x - a) ** 2 + (z - b) ** 2 >= 25.0 ** 2
    # faces the path: yaw points from the bench to the nearest path point
    x, z, yaw = next(b for b in out if abs(b[1]) < 3 and abs(b[0] - 150) > 5)
    assert (yaw in (0.0, 180.0)) or abs(yaw - (0.0 if z > 0 else 180.0)) < 1.0
    assert len(za.gen_benches([path], [2.4], campus, bld, nav, [], 3)) == 3, "n_max is a hard cap"
    assert za.gen_benches([path], [2.4], box(1000, 1000, 1001, 1001), bld, nav, [], 10) == [], "outside the campus"


def test_play_spots_on_open_lawns_only():
    nav = FakeNav([LineString([(-100, -10), (300, -10)])])
    park = box(0, 0, 80, 50)
    pitch = box(120, 0, 220, 60)
    tennis = box(250, 0, 280, 30)
    tiny = box(-50, 0, -40, 10)
    bld = za.Blocked([box(30, 20, 45, 35)])           # a pavilion in the park
    spots = za.play_spots([({"leisure": "park"}, park), ({"leisure": "pitch", "sport": "soccer"}, pitch),
                           ({"leisure": "pitch", "sport": "tennis"}, tennis), ({"leisure": "park"}, tiny)], bld, nav)
    assert spots
    kinds = {}
    for x, z, yaw, k in spots:
        p = Point(x, z)
        assert not bld(x, z, za.PLAY_CLEAR)
        assert not tennis.contains(p) and not tiny.contains(p)
        kinds[k] = kinds.get(k, 0) + 1
        if pitch.contains(p):
            assert k == 1 and abs(yaw - 90.0) < 1e-6      # ball, along the pitch's long (east-west) axis
    assert kinds.get(1) and kinds.get(0), "a ball pair on the pitch and a frisbee pair in the park"


def test_suburb_points():
    # two houses facing south (yaw 180: local -z = south), driveways on their west side, a pool behind one
    houses = [dict(cx=0, cz=0, w=12, d=10, yaw=180, key=1, home=True),
              dict(cx=40, cz=0, w=12, d=10, yaw=180, key=2, home=False)]
    driveways = [box(-6, 5, -0.6, 20), box(34, 5, 39.4, 20)]
    pools = [box(-3, -16, 4, -10)]
    road = LineString([(-100, 22), (200, 22)])
    nav = FakeNav([LineString([(-100, 18.5), (200, 18.5)])], [road])
    bld = za.Blocked([za.Polygon([(-6, -5), (6, -5), (6, 5), (-6, 5)])])
    out = za.suburb_points(houses, driveways, pools, (0.0, 0.0), True, bld, nav, seed=3)
    assert out["sprinklers"], "the home gets a sprinkler"
    for x, z, yaw in out["sprinklers"]:
        assert not any(d.contains(Point(x, z)) for d in driveways), "sprinkler on the driveway"
        assert 5 < z < 17, "sprinkler on the front lawn"
    assert [p for p in out["pool"] if p[3] == 0] and [p for p in out["pool"] if p[3] == 1]
    flt = [p for p in out["pool"] if p[3] == 1][0]
    assert pools[0].buffer(0.1).contains(Point(flt[0], flt[1])), "the float is on the water"
    assert za.suburb_points(houses, driveways, pools, (0.0, 0.0), False, bld, nav)["pool"] == [], "Indiana: no pool props"
    many = [dict(cx=i * 20.0, cz=0, w=12, d=10, yaw=180, key=i, home=False) for i in range(200)]
    dws = [box(i * 20 - 6, 5, i * 20 - 0.6, 20) for i in range(200)]
    o = za.suburb_points(many, dws, [], (0.0, 0.0), False, za.Blocked([]), FakeNav([], []), radius=5000)
    assert 0 < len(o["bikes"]) <= za.CAP["bikes"]
    for x, z, yaw, k in o["bikes"]:
        assert k == 1 and any(d.contains(Point(x, z)) for d in dws), "kid's bike off the driveway"
    assert len(o["sprinklers"]) <= za.CAP["sprinklers"]


def test_keep_nearest():
    rows = [[float(i), 0.0] for i in range(10, 0, -1)]
    assert za.keep_nearest(rows, 3) == [[1.0, 0.0], [2.0, 0.0], [3.0, 0.0]]
    assert za.keep_nearest(rows, 30) is rows


ZONES = ["u_mit", "u_berkeley", "u_uchicago"]


@pytest.mark.parametrize("zone_id", ZONES)
def test_real_zone_output(zone_id, tmp_path):
    zdir = za.zone_dir(zone_id)
    if not (zdir / "nav.bin").exists() or not (zdir / "chunks.pak").exists():
        pytest.skip(f"{zone_id} not built")
    try:
        za.osm_source(zone_id, zdir)
    except FileNotFoundError:
        pytest.skip("no cached OSM extract")
    out = tmp_path / "ambient.json"
    res = za.build(zone_id, out=str(out), log=lambda *a: None)
    doc = json.load(open(out))
    assert doc["format"] == 1 and 0.6 <= doc["life"]["students"] <= 0.9
    for k, cap in za.CAP.items():
        assert len(doc.get(k, [])) <= cap, k
    zone = json.load(open(zdir / "zone.json"))
    big = za.Blocked(za.read_obstacles(zdir, zone))
    nav = za.Nav(zdir / "nav.bin")
    for k in ("benches_gen", "flags_gen", "play", "pois"):
        for r in res.get(k, []):
            assert not big(r[0], r[1]), f"{k} row inside a building: {r}"
            assert nav.walk_dist(r[0], r[1], 80) < 70, f"{k} row far from any walkway: {r}"
    assert res["play"] or res["pois"], "a campus with nothing alive"
