"""Checks for the Tesla Model X hero model (tools/models/tesla_model_x.py)."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import tesla_model_x as car  # noqa: E402
from car_model_checks import *  # noqa: E402,F401,F403  (the shared checks, parametrised by car_mod)
import car_model_checks as chk  # noqa: E402


@pytest.fixture(scope="module")
def car_mod():
    return car


def test_white_paint_and_panoramic_windscreen():
    verts = car.build_near(0, 0, 0, 0, shadow=False)
    p, c = chk.xyz(verts), chk.rgb(verts)
    flank = (np.abs(p[:, 0]) > 0.85) & (p[:, 1] > 0.45) & (p[:, 1] < 0.95)
    for zc in (car.ZF, car.ZR):
        flank &= np.hypot(p[:, 2] - zc, p[:, 1] - car.R_TYRE) > car.R_TYRE + 0.12
    body = c[flank]
    white = (body.min(axis=1) > 125) & (np.ptp(body, axis=1) < 25)
    assert white.mean() > 0.6
    # the windscreen glass reaches the roof, well behind the front axle and past the A-pillar base
    top = p[:, 1] > car.ROOF_Y - 0.10
    glass = top & (c[:, 2] > c[:, 0] + 15) & (c.max(axis=1) < 150)
    assert glass.any() and p[glass][:, 2].max() > 0.1
    # behind the windscreen the roof (falcon wings) is body colour
    tp, tc = p.reshape(-1, 3, 3).mean(axis=1), c.reshape(-1, 3, 3)[:, 0]     # triangle centroids
    roof = (tp[:, 1] > car.ROOF_Y - 0.15) & (tp[:, 2] > 0.4) & (tp[:, 2] < 1.2) & (np.abs(tp[:, 0]) < 0.4)
    assert roof.any() and (tc[roof].min(axis=1) > 150).mean() >= 0.5   # (the spine seam is dark)


def test_tall_crossover_proportions():
    R = car.REAL
    assert R["height"] / R["length"] > 0.32                      # much taller than a sedan
    assert car.R_TYRE * 2 == pytest.approx(0.7465, abs=0.005)      # 265/45 R20


def test_falcon_wing_data():
    doors = car.MODEL_INFO["falcon_wings"]
    assert {d["side"] for d in doors} == {"left", "right"}
    for d in doors:
        (x0, y0, z0), (x1, y1, z1) = d["hinge"]
        assert abs(x0) < 0.2 and y0 > car.ROOF_Y - 0.1 and z1 - z0 > 0.9    # on the roof spine
        out = np.array(d["outline"])
        assert out[:, 1].min() < 0.6 and np.ptp(out[:, 2]) > 0.9


def test_full_width_tail_bar():
    p, c = chk.xyz(car.build_near(0, 0, 0, 0)), chk.rgb(car.build_near(0, 0, 0, 0))
    red = p[(c[:, 0] > 130) & (c[:, 1] < 60) & (c[:, 2] < 70)]
    assert np.ptp(red[:, 0]) > 1.6


def test_no_front_plate_by_default():
    assert chk.glyph_count(car.build_near(0, 0, 0, 0), rear=False) == 0
    assert chk.glyph_count(car.build_near(0, 0, 0, 0, plates={"front": "AB 12"}), rear=False) == 4
