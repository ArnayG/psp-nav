"""Checks for the Corvette C6 hero model (tools/models/corvette_c6.py)."""
import math
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import corvette_c6 as car  # noqa: E402
from car_model_checks import *  # noqa: E402,F401,F403  (the shared checks, run against `car_mod`)
import car_model_checks as chk  # noqa: E402


@pytest.fixture(scope="module")
def car_mod():
    return car


def _tail_lamps(c):
    """The round tail lamps: brighter and oranger than the red paint (green / red ratio)."""
    r = c[:, 0].astype(float)
    return (r > 150) & (c[:, 1] > 0.17 * r) & (c[:, 1] < 0.40 * r) & (c[:, 2] < 0.40 * r)


def test_nose_points_along_yaw(car_mod):    # overrides the shared check: the paint is red too
    for yaw in (0, 90, 180):
        verts = car.build_near(0, 0, 0, yaw, shadow=False)
        p, c = chk.xyz(verts), chk.rgb(verts)
        tail = p[_tail_lamps(c)]
        assert len(tail) > 0
        heading = np.array([math.sin(math.radians(yaw)), -math.cos(math.radians(yaw))])
        assert (tail[:, [0, 2]] @ heading).mean() < -1.5


def test_red_paint_and_lamps_distinct():
    verts = car.build_near(0, 0, 0, 0, shadow=False)
    p, c = chk.xyz(verts), chk.rgb(verts)
    flank = (np.abs(p[:, 0]) > 0.8) & (p[:, 1] > 0.45) & (p[:, 1] < 0.8)
    for zc, r in ((car.ZF, car.R_TYRE), (car.ZR, car.R_TYRE_REAR)):
        flank &= np.hypot(p[:, 2] - zc, p[:, 1] - r) > r + 0.12
    body = c[flank]
    red = (body[:, 0] > 100) & (body[:, 1] < 0.15 * body[:, 0]) & (body[:, 2] < 0.2 * body[:, 0])
    assert red.mean() > 0.6                                   # saturated red flanks
    assert not _tail_lamps(body).any()                        # paint never reads as a lamp
    # four round tail lamps on the tail face (two each side)
    lamps = p[_tail_lamps(c) & (p[:, 2] > car.HL - 0.02)]
    assert len(np.unique(np.round(np.abs(lamps[:, 0]) > 0.5))) == 2


def test_quad_centre_exhaust():
    verts = car.build_near(0, 0, 0, 0, shadow=False)
    p, c = chk.xyz(verts), chk.rgb(verts)
    chrome = (c.min(axis=1) > 170) & (np.ptp(c, axis=1) < 30) & (p[:, 2] > car.HL) & (p[:, 1] < 0.4)
    xs = np.unique(np.round(p[chrome][:, 0], 1))
    assert (np.abs(p[chrome][:, 0]) < 0.3).all() and len(p[chrome]) > 0
    assert (xs < 0).any() and (xs > 0).any()


def test_staggered_wheels():
    f, r = car.CAR.axles["front"], car.CAR.axles["rear"]
    assert r[2] > f[2] and r[3] > f[3]                        # bigger, wider rear tyres
    assert 2 * f[2] == pytest.approx(0.653, abs=0.005) and 2 * r[2] == pytest.approx(0.682, abs=0.005)


def test_low_and_cab_rearward():
    assert car.ROOF_Y < 1.25
    assert car.WS[0] > car.ZF + 0.7                           # long hood: windscreen well behind the front axle
