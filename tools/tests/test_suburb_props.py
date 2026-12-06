"""Geometry and PNCK compatibility checks for suburban props."""
import math
from pathlib import Path
from random import Random
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pnfmt
from models import suburb_props as props


# Each case gives the bounds and triangle ceiling for one's near mesh.
CASES = [
    (props.stop_sign, {}, (0.70, 2.10, 0.13), 28),
    (props.mailbox, {}, (0.33, 1.44, 0.57), 36),
    (props.fire_hydrant, {}, (0.40, 0.80, 0.33), 40),
    (props.street_name_sign, {}, (1.12, 2.55, 0.94), 18),
    (props.basketball_hoop, {}, (3.20, 3.90, 3.62), 36),
    (props.curbside_bins, {}, (1.31, 1.09, 0.64), 40),
    (props.parked_car, {"variant": "sedan"}, (1.82, 1.43, 4.50), 60),
    (props.parked_car, {"variant": "suv"}, (2.00, 1.84, 4.76), 60),
    (props.parked_car, {"variant": "pickup"}, (2.04, 1.79, 5.10), 60),
    (props.golf_cart, {}, (1.18, 1.83, 2.27), 38),
    (props.playground_set, {}, (1.93, 3.43, 3.37), 38),
    (props.park_bench, {}, (1.80, 0.92, 0.58), 22),
    (props.picnic_shelter, {}, (4.60, 3.20, 3.80), 40),
    (props.swimming_pool, {}, (4.84, 0.18, 8.06), 26),
    (props.screened_lanai, {}, (5.84, 2.83, 9.08), 40),
    (props.backyard_fence, {"variant": "wood"}, (2.40, 1.85, 0.18), 36),
    (props.backyard_fence, {"variant": "vinyl"}, (2.40, 1.83, 0.18), 28),
    (props.sprinkler_lawn, {}, (6.30, 0.00, 4.70), 12),
    (props.us_flag, {}, (2.04, 5.80, 0.22), 39),
]


def case_ids():
    return [kwargs.get("variant", builder.__name__) for builder, kwargs, _, _ in CASES]


@pytest.mark.parametrize("builder, kwargs, size, budget", CASES, ids=case_ids())
def test_geometry_and_lod(builder, kwargs, size, budget):
    near = builder(0, 0, 0, rng=Random(98), **kwargs)
    far = builder(0, 0, 0, rng=Random(98), far=True, **kwargs)

    for vertices in (near, far):
        assert isinstance(vertices, list)
        assert len(vertices) > 0 and len(vertices) % 3 == 0
        assert all(isinstance(v, tuple) and len(v) == 4 for v in vertices)
        assert all(isinstance(c, int) and c >> 24 == 255 for c, *_ in vertices)
        xyz = np.array([v[1:] for v in vertices])
        assert np.isfinite(xyz).all()
        assert xyz[:, 1].min() >= 0
        a, b, c = xyz.reshape(-1, 3, 3).transpose(1, 0, 2)
        assert (np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-8).all()
        assert (np.ptp(xyz, axis=0) <= np.array(size) + 0.12).all()

    assert len(near) // 3 <= budget
    assert len(far) * 4 <= len(near)
    xyz = np.array([v[1:] for v in near])
    assert np.ptp(xyz, axis=0) == pytest.approx(size, abs=0.055)


@pytest.mark.parametrize("builder, kwargs, size, budget", CASES, ids=case_ids())
@pytest.mark.parametrize("far", (False, True), ids=("near", "far"))
def test_seed_and_compass_placement(builder, kwargs, size, budget, far):
    local = builder(0, 0, 0, rng=Random(42), far=far, **kwargs)
    placed = builder(12, 3, -49, 90, Random(42), far=far, **kwargs)
    assert placed == builder(12, 3, -49, 90, Random(42), far=far, **kwargs)
    expected = np.array([(12 - z, 3 + y, -49 + x) for _, x, y, z in local])
    np.testing.assert_allclose([v[1:] for v in placed], expected, atol=1e-12)


def test_car_paint_varies_with_seed_and_lighting_varies_with_yaw():
    batches = [props.parked_car(0, 0, 0, rng=Random(seed)) for seed in range(16)]
    assert len({tuple(v[0] for v in car) for car in batches}) >= 5
    assert all([v[1:] for v in car] == [v[1:] for v in batches[0]] for car in batches)
    rotated = props.parked_car(0, 0, 0, 90, Random(0))
    assert [v[0] for v in rotated] != [v[0] for v in batches[0]]


def test_chunk_round_trip():
    near = props.stop_sign(20, 1, 25, rng=Random(4))
    far = props.stop_sign(20, 1, 25, rng=Random(4), far=True)
    chunk = pnfmt.encode_chunk(0, 0, [(pnfmt.SUB_PROP, near, 1), (pnfmt.SUB_PROP, far, 2)])
    _, decoded, _ = pnfmt.decode_chunk(chunk)
    for (kind, vertices), source in zip(decoded, (near, far), strict=True):
        assert kind == pnfmt.SUB_PROP
        for (packed, *coords), (expected, *source_coords) in zip(vertices, source, strict=True):
            assert packed == expected
            assert all(math.isclose(a, b, abs_tol=1e-5) for a, b in zip(coords, source_coords))
