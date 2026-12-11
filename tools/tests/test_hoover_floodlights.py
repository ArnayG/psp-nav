"""Hoover's floodlights fit a dataset tower's shaft (models/hoover.shaft_fit), not just the hand model."""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models import hoover  # noqa: E402
from models.prims import box  # noqa: E402
from zone_common import Mesh  # noqa: E402


def _tower(cx, cz, yaw, half, plinth_half, plinth_top, ground):
    m = Mesh()
    box(m, 0, 0, 2 * plinth_half, 2 * plinth_half, 0, plinth_top, (0.8, 0.7, 0.6))
    for y in range(int(plinth_top), 66, 3):          # a shaft in storeys, so every height band has walls
        box(m, 0, 0, 2 * half, 2 * half, y, y + 3, (0.8, 0.7, 0.6))
    return m.transformed(yaw_deg=yaw, tx=cx, ty=ground, tz=cz).arrays()[0]


def test_shaft_fit_finds_the_shaft_and_clears_the_plinth():
    P = _tower(120.0, -40.0, 12.0, 8.3, 9.0, 21.0, 30.0)
    cx, cz, yaw, half, y0 = hoover.shaft_fit(P, 118.0, -41.5, 30.0)
    assert math.hypot(cx - 120.0, cz + 40.0) < 0.05
    assert abs(yaw - 12.0) < 0.2
    assert 8.3 < half < 8.6                     # just off the faces, not inside them
    assert 20.0 <= y0 <= 22.0                   # the wash foot sits above the wider plinth


def test_floodlights_sit_on_the_fitted_planes():
    L = hoover.floodlights(8.43, 15.0, 57.0)
    P = L.arrays()[0]
    assert len(P) == 8
    out = np.maximum(np.abs(P[..., 0]), np.abs(P[..., 2]))
    assert np.allclose(out, 8.43, atol=1e-6)
    assert np.isclose(P[..., 1].min(), 15.0) and np.isclose(P[..., 1].max(), 57.0)
    default = hoover.floodlights().arrays()[0]
    assert np.isclose(np.maximum(np.abs(default[..., 0]), np.abs(default[..., 2])).max(), hoover.SHAFT / 2 + .09)


def test_shaft_fit_gives_up_without_a_shaft():
    m = Mesh()
    box(m, 0, 0, 10, 10, 0, 8, (0.5, 0.5, 0.5))
    assert hoover.shaft_fit(m.arrays()[0], 0, 0, 0.0) is None
