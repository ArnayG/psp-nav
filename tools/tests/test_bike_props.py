"""Parked bikes, racks and parked cars: compact solid props with no degenerate, sliver or inward faces, and rack
rows whose bikes don't pass through each other (Stanford walk-QA: EVGR / Wilbur / FloMo racks read as shards)."""
import random
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely
from shapely.geometry import MultiPoint

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zone_props  # noqa: E402
from models import props, suburb_props  # noqa: E402


def _faces(P):
    P = np.asarray(P, dtype=np.float64).reshape(-1, 3, 3)
    area = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1) / 2
    edge = np.max([np.linalg.norm(P[:, i] - P[:, (i + 1) % 3], axis=1) for i in range(3)], axis=0)
    return area, area / np.maximum(edge ** 2, 1e-12)


@pytest.mark.parametrize("variant", range(len(props.BIKE_FRAMES)))
def test_bike_is_compact_and_clean(variant):
    P, C, two = props.template("bike", variant)
    area, shape = _faces(P)
    assert len(P) <= 12
    assert np.isfinite(P).all() and (area > 1e-3).all(), "degenerate bike face"
    assert (shape >= 0.05).all(), "sliver / spike face"
    lo, hi = P.reshape(-1, 3).min(axis=0), P.reshape(-1, 3).max(axis=0)
    assert abs(lo[1]) < 1e-6, "wheels stand on the ground"
    assert hi[0] - lo[0] <= 0.6 and hi[1] <= 1.0 and 1.5 <= hi[2] - lo[2] <= 1.8
    assert hi[0] - lo[0] >= 0.4, "the handlebar keeps the bike visible end-on"


def test_rack_is_rails_not_a_panel():
    P, _, _ = props.template("rack")
    area, _ = _faces(P)                  # rails are long thin strips by design: no sliver check here
    assert len(P) == 4 and (area > 1e-3).all()
    ys = sorted({round(float(y), 2) for y in P[..., 1].ravel()})
    assert ys[0] > 0.1 and ys[-1] < 0.9, "two rails above the ground, not a full-height panel"


def test_rack_row_bikes_do_not_interpenetrate():
    placed = []
    orig = zone_props._add
    zone_props._add = lambda chunks, Z, x, z, P, C, lvl: placed.append(np.asarray(P)) or True

    class Z:
        chunk_of = staticmethod(lambda x, z: (0, 0))

    try:
        for yaw in (0.0, 37.0, 90.0):
            placed.clear()
            zone_props._rack_row({}, Z, 0.0, 0.0, 0.0, yaw, 16, 1, random.Random(2), occ=lambda c: 1.0)
            bikes = [P for P in placed if len(P) == len(props.template("bike")[0])]
            assert len(bikes) == 16
            plans = [MultiPoint(P[..., [0, 2]].reshape(-1, 2)).convex_hull for P in bikes]
            for i, a in enumerate(plans):
                for b in plans[i + 1:]:
                    assert a.intersection(b).area < 0.05 * min(a.area, b.area), "parked bikes pass through each other"
            ux, uz = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
            rail = shapely.geometry.LineString([(-6 * ux, -6 * uz), (6 * ux, 6 * uz)])
            for p in plans:
                assert p.distance(rail) == 0.0, "each bike's front wheel stands in the rail"
    finally:
        zone_props._add = orig


@pytest.mark.parametrize("variant", ["sedan", "suv", "pickup"])
@pytest.mark.parametrize("far", [False, True])
def test_parked_cars_have_no_degenerate_or_inward_faces(variant, far):
    got = {}
    orig = suburb_props._finish
    suburb_props._finish = lambda m, *a: got.setdefault("m", m) and orig(m, *a)
    try:
        suburb_props.parked_car(0, 0, 0, 0, random.Random(1), variant=variant, far=far)
    finally:
        suburb_props._finish = orig
    P, _, two = got["m"].arrays()
    area, _ = _faces(P)
    assert np.isfinite(P).all() and (area > 1e-5).all(), "degenerate car face"
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    out = P.mean(axis=1) - P.reshape(-1, 3).mean(axis=0)
    assert (np.einsum("ij,ij->i", n, out)[~two] >= -0.05).all(), "a one-sided car face points inward"


def test_parallel_rack_rows_leave_room_for_both_sides_bikes():
    P, _, _ = props.template("bike")
    reach = zone_props.BIKE_OFFSET + float(np.abs(P[..., 2]).max())     # rail -> the far end of a parked bike
    assert zone_props.RACK_ROW_PITCH >= 2 * reach, "bikes of neighbouring rack rows would pass through each other"
