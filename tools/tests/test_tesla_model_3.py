"""Checks for the Tesla Model 3 hero model (tools/models/tesla_model_3.py)."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import tesla_model_3 as car  # noqa: E402
from car_model_checks import *  # noqa: E402,F401,F403  (the shared checks, parametrised by `car` below)
import car_model_checks as chk  # noqa: E402


@pytest.fixture(scope="module")
def car_mod():
    return car


def test_white_paint_and_dark_glass_roof():
    verts = car.build_near(0, 0, 0, 0, shadow=False)
    p, c = chk.xyz(verts), chk.rgb(verts)
    flank = (np.abs(p[:, 0]) > 0.8) & (p[:, 1] > 0.45) & (p[:, 1] < 0.85)
    for zc in (car.ZF, car.ZR):
        flank &= np.hypot(p[:, 2] - zc, p[:, 1] - car.R_TYRE) > car.R_TYRE + 0.12
    body = c[flank]
    white = (body.min(axis=1) > 125) & (np.ptp(body, axis=1) < 25)     # (the shade side is ~0.6 x)
    assert white.mean() > 0.6                                  # white flanks (decals: lines, handles)
    roof = c[p[:, 1] > car.ROOF_Y - 0.06]
    assert (roof.max(axis=1) < 90).mean() > 0.8                 # the roof is dark glass, not paint


def test_no_front_plate_by_default_but_one_can_be_given():
    plain = car.build_near(0, 0, 0, 0)
    with_front = car.build_near(0, 0, 0, 0, plates={"rear": "AB 12", "front": "CD 34"})
    assert chk.glyph_count(plain, rear=False) == 0
    assert chk.glyph_count(with_front, rear=False) == 4
    assert chk.glyph_count(with_front, rear=True) == 4


def test_aero_wheels_are_grey_discs():
    from zone_common import Mesh
    m = Mesh()
    car.build_wheel(m, 1, car.ZF)
    v = car.cc.finish(m, 0, 0, 0, 0)
    c = chk.rgb(v)[chk.xyz(v)[:, 0] > car.TRACK + car.TYRE_W / 2 + 0.002]     # the cover, not the tyre
    grey = (np.ptp(c, axis=1) < 20) & (c.min(axis=1) > 25)
    assert len(c) and grey.mean() > 0.6
