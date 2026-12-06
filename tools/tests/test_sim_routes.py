"""Every sim route (data/sim/<zone>.gpx, and data/private/sim/ when the private overlay exists) must lie on OSM ways: all points within 5 m of a cached way,
the loop closed, and no jumps between points. Skips routes whose OSM isn't cached in tools/cache."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import make_sim_route as R  # noqa: E402

ROUTES = sorted(R.SIM.glob("*.gpx")) + (sorted(R.PRIVATE_SIM.glob("*.gpx")) if R.PRIVATE_SIM.exists() else [])


@pytest.mark.parametrize("gpx", ROUTES, ids=[p.stem for p in ROUTES])
def test_route_on_osm_ways(gpx):
    zone = gpx.stem
    osm = R.find_osm(zone, R.zone_meta(zone))
    if not osm:
        pytest.skip(f"no cached OSM for {zone}")
    pts = R.read_gpx(gpx)
    assert len(pts) >= 10
    assert R.dist_m(pts[0], pts[-1]) < 1.0, "route must be a closed loop (the replay loops)"
    assert max(R.dist_m(a, b) for a, b in zip(pts, pts[1:])) <= R.MAX_STEP_M + 0.5
    worst, i = R.max_offset_m(pts, R.load_ways(osm))
    assert worst <= 5.0, f"point {i} {pts[i]} is {worst:.1f} m from the nearest OSM way"


def test_routes_exist():
    assert (R.SIM / "stanford.gpx").exists()


def test_snap_math():
    ways = [({"highway": "footway"}, [(37.0, -122.0), (37.0, -121.999)])]
    assert R.max_offset_m([(37.0, -121.9995)], ways)[0] < 0.01
    off, _ = R.max_offset_m([(37.0 + 10 / 110574.0, -121.9995)], ways)
    assert 9.9 < off < 10.1
