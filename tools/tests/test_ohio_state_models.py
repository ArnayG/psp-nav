"""Ohio State landmark models (tools/models/campus_ohio_state.py) and the stadium bowl's rake parameters."""
import os
import sys

import numpy as np
from shapely.geometry import Polygon, box

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import campus_landmarks  # noqa: E402
from models import campus_ohio_state as osu  # noqa: E402
from zone_common import Mesh, hexrgb  # noqa: E402

STONE, ROOF = hexrgb("#D3C8B2"), hexrgb("#B9B6AE")


def _ys(mesh):
    P = mesh.arrays()[0].reshape(-1, 3)
    return P[:, 1].min(), P[:, 1].max(), len(P) // 3


def test_thompson_tower_and_mansard_rise_over_the_body():
    poly = box(-32, -44, 32, 46)                 # ~ the library's 64 x 90 m footprint, front (east) on local -z
    ground = 230.0
    params = {"front_deg": 90, "snap_front": False, "upper_m": 21, "tower_m": 48, "mansard_m": 6, "west_z_m": 32.3,
              "tower_box_m": [-19.4, -5.3, 18.6, 12.4]}
    lo, hi, tris = _ys(osu.thompson(poly, ground, ground + 16, params, STONE, ROOF))
    assert lo >= ground - 1.0
    assert ground + 54 <= hi <= ground + 58          # the mansard top (dormer gables sit on its slope)
    assert tris < 8000


def test_orton_tower_cap_and_turrets():
    poly = Polygon([(-20.6, -16), (20.7, -16), (20.7, 7), (8, 7), (8, 23.7), (-9.8, 23.7), (-9.8, 7), (-20.6, 7)])
    ground = 227.0
    params = {"front_deg": 0, "snap_front": False, "tower_at_m": [-16.9, -12.3], "tower_w_m": 7.4, "tower_m": 30,
              "cap_m": 9.5, "turret_at_m": [-7.5, -16.1], "bay_at_m": [21.0, -4.6]}
    lo, hi, tris = _ys(osu.orton(poly, ground, ground + 14, params, STONE, ROOF))
    assert abs(hi - (ground + 39.5)) < 0.01          # the bell tower's pyramid apex
    assert tris < 6000
    lo2, hi2, tris2 = _ys(osu.orton(poly, ground, ground + 14, {**params, "turret_at_m": None, "bay_at_m": None},
                                    STONE, ROOF))
    assert tris2 < tris                              # the turret and bay cones are optional


def test_rotunda_and_jet_structures():
    m, cols = osu.STRUCTURES["rotunda"]({"width_m": 46, "depth_m": 14, "height_m": 27})
    lo, hi, _ = _ys(m)
    assert hi > 27 + 3                                # attic and dome over the cornice
    assert cols and cols[0][1] == 27
    m, cols = osu.STRUCTURES["lake_jet"]({"height_m": 6})
    assert not cols and _ys(m)[1] == 6.8


def test_stadium_rake_start_and_rim_wall():
    ring = Polygon(box(-100, -130, 100, 130).exterior, [box(-40, -70, 40, 70).exterior])
    raised = campus_landmarks.StadiumRoof(ring, 0.0, 33.0, {"tiers": 8})
    assert abs(raised.eave - 0.58 * 33) < 1e-9            # the default (every other campus) is unchanged
    low = campus_landmarks.StadiumRoof(ring, 0.0, 33.0, {"tiers": 8, "rake_start": 0.12, "rim_wall": True})
    assert abs(low.eave - 0.12 * 33) < 1e-9
    seat, wall = hexrgb("#A9443F"), hexrgb("#D0CABE")
    m = Mesh()
    low.add(m, seat, wall)
    P, C = m.bake()
    P = np.asarray(P).reshape(-1, 3, 3)
    outer = np.abs(P[..., 0]).max(axis=1) > 99.5           # the outer rim wall's triangles
    assert outer.any() and P[outer][..., 1].max() == 33.0
    m2 = Mesh()
    campus_landmarks.StadiumRoof(ring, 0.0, 33.0, {"tiers": 8, "rake_start": 0.12}).add(m2, seat, wall)
    P2, C2 = m2.bake()
    outer2 = np.abs(np.asarray(P2).reshape(-1, 3, 3)[..., 0]).max(axis=1) > 99.5
    assert not np.array_equal(np.asarray(C)[outer], np.asarray(C2)[outer2])   # concrete rim, not darkened seats
