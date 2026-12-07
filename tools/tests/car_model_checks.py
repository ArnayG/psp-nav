"""Shared checks for the loft-built hero cars (models/car_common.py users).

A test module imports these with `from car_model_checks import *` and defines a module fixture
`car_mod` returning the car module; pytest then runs every check below against that car. A car module
must provide REAL (real dimensions), CAR, ZF, ZR, R_TYRE, ROOF_Y, MIRROR_BOX, REAR_TEXT, SEAT,
build_near / build_far / build_wheel / build_far_wheel and MODEL_INFO.
"""
import math

import numpy as np
import pytest

from models import car_common as cc
from zone_common import Mesh

__all__ = ["xyz", "rgb", "glyph_count", "body_points", "near", "far"] + [
    n for n in ("test_triangle_lists_valid", "test_dimensions_match_real_car", "test_wheelbase_and_track",
                "test_wheels_touch_the_ground", "test_contact_shadow_just_above_ground",
                "test_triangle_budgets", "test_deterministic", "test_yaw_and_translation",
                "test_nose_points_along_yaw", "test_rear_plate_text_is_a_parameter",
                "test_separate_wheels_for_the_runtime", "test_runtime_parts_layout",
                "test_runtime_model_encodes", "test_no_bright_badge_colours")]


def xyz(verts):
    return np.array([v[1:] for v in verts], float)


def rgb(verts):
    c = np.array([v[0] for v in verts], np.uint32)
    return np.stack([(c >> s) & 255 for s in (0, 8, 16)], -1).astype(int)


def body_points(mod, verts):
    """Vertices without the contact shadow and the door mirrors."""
    p = xyz(verts)
    z0, z1, y0, y1 = mod.MIRROR_BOX
    mirror = (p[:, 2] > z0) & (p[:, 2] < z1) & (p[:, 1] > y0) & (p[:, 1] < y1) & (np.abs(p[:, 0]) > mod.REAL["width"] / 2 - 0.08)
    return p[(p[:, 1] > 0.02) & ~mirror]


def glyph_count(verts, rear):
    """Number of letters on the rear (or front) plate: ink triangles grouped by the gaps between glyphs."""
    p = xyz(verts).reshape(-1, 3, 3)
    c = rgb(verts).reshape(-1, 3, 3)[:, 0]
    ink = (c[:, 1] - c[:, 0] > 18) & (c[:, 1] > c[:, 2]) & (c.max(axis=1) < 140)
    zc = p[:, :, 2].mean(axis=1)
    end = zc > 0 if rear else zc < 0
    flat = np.ptp(p[:, :, 2], axis=1) < 1e-6
    sel = p[ink & end & flat]
    if len(sel) == 0:
        return 0
    spans = sorted((t[:, 0].min(), t[:, 0].max()) for t in sel)
    groups, edge = 0, None
    for x0, x1 in spans:
        if edge is None or x0 > edge + 1e-4:
            groups += 1
            edge = x1
        edge = max(edge, x1)
    return groups


@pytest.fixture(scope="module")
def near(car_mod):
    return car_mod.build_near(0, 0, 0, 0)


@pytest.fixture(scope="module")
def far(car_mod):
    return car_mod.build_far(0, 0, 0, 0)


@pytest.mark.parametrize("which", ("near", "far"))
def test_triangle_lists_valid(which, near, far):
    verts = near if which == "near" else far
    assert isinstance(verts, list) and len(verts) > 0 and len(verts) % 3 == 0
    assert all(isinstance(v, tuple) and len(v) == 4 for v in verts)
    assert all(isinstance(c, int) and c >> 24 == 255 for c, *_ in verts)
    p = xyz(verts)
    assert np.isfinite(p).all()
    assert p[:, 1].min() >= -1e-9
    a, b, c = p.reshape(-1, 3, 3).transpose(1, 0, 2)
    assert (np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-10).all()


@pytest.mark.parametrize("which", ("near", "far"))
def test_dimensions_match_real_car(car_mod, which, near, far):
    p = body_points(car_mod, near if which == "near" else far)
    R = car_mod.REAL
    assert np.ptp(p[:, 2]) == pytest.approx(R["length"], rel=0.02)
    assert np.ptp(p[:, 0]) == pytest.approx(R["width"], rel=0.02)
    assert p[:, 1].max() == pytest.approx(R["height"], rel=0.02)
    assert abs(p[:, 0].max() + p[:, 0].min()) < 0.01                 # symmetric
    assert abs(p[:, 2].max() + p[:, 2].min()) < 0.05                 # centred on the footprint
    if which == "near":                                               # mirrors stick out like the real ones
        allp = xyz(near)
        assert np.ptp(allp[allp[:, 1] > 0.02][:, 0]) > R["width"] + 0.08


def test_wheelbase_and_track(car_mod):
    R = car_mod.REAL
    f, r = car_mod.CAR.axles["front"], car_mod.CAR.axles["rear"]
    assert r[0] - f[0] == pytest.approx(R["wheelbase"], rel=0.005)
    assert 2 * f[1] == pytest.approx(R["track_front"], rel=0.01)
    assert 2 * r[1] == pytest.approx(R["track_rear"], rel=0.01)
    # front overhang, wheelbase and rear overhang add up to the length
    assert (f[0] - car_mod.CAR.front_z) + (r[0] - f[0]) + (car_mod.CAR.rear_z - r[0]) == pytest.approx(R["length"], rel=0.005)


def test_wheels_touch_the_ground(car_mod, near):
    p = xyz(near)
    for zc in (car_mod.CAR.axles["front"][0], car_mod.CAR.axles["rear"][0]):
        for side in (-1, 1):
            tyre = p[(p[:, 1] < 0.003) & (np.abs(p[:, 2] - zc) < 0.2) & (p[:, 0] * side > 0.5)]
            assert len(tyre) > 0, (zc, side)


def test_contact_shadow_just_above_ground(car_mod, near):
    p = xyz(near).reshape(-1, 3, 3)
    flat = np.all(np.abs(p[:, :, 1] - 0.01) < 1e-9, axis=1)
    s = p[flat].reshape(-1, 3)
    assert np.ptp(s[:, 0]) > car_mod.REAL["width"] and np.ptp(s[:, 2]) > car_mod.REAL["length"]


def test_triangle_budgets(car_mod, near, far):
    assert len(near) // 3 <= 900
    assert len(far) // 3 <= 60
    assert car_mod.MODEL_INFO["tris_near"] == len(near) // 3
    assert car_mod.MODEL_INFO["tris_far"] == len(far) // 3
    # an optional front plate (none by default: many US states issue rear plates only) costs ~50-65 more
    assert len(car_mod.build_near(0, 0, 0, 0, plates={"front": "ABC 123"})) // 3 <= 970


@pytest.mark.parametrize("which", ("build_near", "build_far"))
def test_deterministic(car_mod, which):
    b = getattr(car_mod, which)
    assert b(12.5, 3, -49, 33) == b(12.5, 3, -49, 33)


@pytest.mark.parametrize("which", ("build_near", "build_far"))
def test_yaw_and_translation(car_mod, which):
    b = getattr(car_mod, which)
    local = xyz(b(0, 0, 0, 0))
    placed = xyz(b(12, 3, -49, 90))
    expected = np.stack([12 - local[:, 2], 3 + local[:, 1], -49 + local[:, 0]], -1)
    np.testing.assert_allclose(placed, expected, atol=1e-9)


def test_nose_points_along_yaw(car_mod):
    """The red tail lamps are at local +z (the nose is -z), and turn with the yaw."""
    for yaw in (0, 90, 180):
        verts = car_mod.build_near(0, 0, 0, yaw, shadow=False)
        p, c = xyz(verts), rgb(verts)
        tail = p[(c[:, 0] > 130) & (c[:, 1] < 60) & (c[:, 2] < 70)]
        assert len(tail) > 0
        heading = np.array([math.sin(math.radians(yaw)), -math.cos(math.radians(yaw))])
        assert (tail[:, [0, 2]] @ heading).mean() < -1.5


def test_rear_plate_text_is_a_parameter(car_mod, near):
    text = car_mod.REAR_TEXT.replace(" ", "")
    assert glyph_count(near, rear=True) == len(text)
    custom = car_mod.build_near(0, 0, 0, 0, plates={"rear": "QWERTYU"})
    assert glyph_count(custom, rear=True) == 7
    assert len(car_mod.build_near(0, 0, 0, 0, plates={"rear": "!"})) > 0      # a blank plate still builds


def test_separate_wheels_for_the_runtime(car_mod):
    full = car_mod.build_near(0, 0, 0, 0)
    body = car_mod.build_near(0, 0, 0, 0, wheels=False)
    n = 0
    for zc, side in cc.wheel_layout(car_mod.CAR):
        m = Mesh()
        car_mod.build_wheel(m, side, zc)
        n += len(m)
    assert len(body) // 3 + n == len(full) // 3
    farf, farb = car_mod.build_far(0, 0, 0, 0), car_mod.build_far(0, 0, 0, 0, wheels=False)
    assert len(farb) < len(farf)


def test_runtime_parts_layout(car_mod):
    parts = cc.runtime_parts(car_mod)
    assert {(p, l) for p, l, _ in parts["submeshes"]} == {(p, l) for p in range(5) for l in (1, 2)}
    w = parts["wheels"]
    assert len(w) == 4
    assert min(w[0][2], w[1][2]) - max(w[2][2], w[3][2]) == pytest.approx(car_mod.REAL["wheelbase"], rel=0.005)
    assert w[0][0] > w[1][0] and w[2][0] > w[3][0]                 # PNMD frame: x mirrored, +z forward
    for (zc, side), (x, y, z, r) in zip(cc.wheel_layout(car_mod.CAR), w):
        assert y == pytest.approx(r) and z == pytest.approx(-zc)
    # wheel meshes are centred on their anchors
    for part in range(1, 5):
        verts = [v for p, l, v in parts["submeshes"] if p == part and l == 1][0]
        q = xyz(verts)
        assert abs(q[:, 1].mean()) < 0.05 and abs(q[:, 2].mean()) < 0.05
    lo, hi = parts["bmin"], parts["bmax"]
    assert hi[2] - lo[2] == pytest.approx(car_mod.REAL["length"], rel=0.02)
    assert parts["seat"][0] > 0 and parts["exit_point"][0] > hi[0]   # driver (left) side is +x in PNMD


def test_runtime_model_encodes(car_mod):
    pnfmt = pytest.importorskip("pnfmt")
    if not hasattr(pnfmt, "encode_model"):
        pytest.skip("pnfmt.encode_model not on this branch yet (vehicle-core)")
    parts = cc.runtime_parts(car_mod)
    data = pnfmt.encode_model(parts["submeshes"], parts["wheels"], parts["bmin"], parts["bmax"],
                              parts["seat"], parts["exit_point"])
    assert data[:4] == b"PNMD" and len(data) < pnfmt.MODEL_MAX_BYTES


def test_no_bright_badge_colours(car_mod, near):
    """No badges: nothing gold/chrome-bright on the nose or tail other than lamps and the plate."""
    p, c = xyz(near), rgb(near)
    gold = (c[:, 0] > 180) & (c[:, 1] > 140) & (c[:, 2] < 80)
    assert not gold.any()
