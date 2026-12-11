"""Campus model night extras (models.campus_kit.night): emissive glow and lights.bin points from campus landmark
models and structures (build_zone's campus_night hook), e.g. Georgia Tech's lit TECH letters."""
import math
from pathlib import Path
import sys

import numpy as np
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_landmarks
import campus_structures
from models import campus_kit
from zone_common import Mesh, Proj

PROJ = Proj(40.0, -75.0)


def test_night_attaches_glow_and_lights():
    m, glow = Mesh(), Mesh()
    campus_kit.glow_quad(glow, (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), np.ones(3), (0, 0, -1), lift=0.1)
    P = glow.arrays()[0]
    assert len(P) == 2 and np.allclose(P[..., 2], -0.1)          # lifted off the lit face along `out`
    assert campus_kit.night(m, glow, [("lantern", 1, 2, 3)]) is m
    assert m.night_glow is glow and m.night_lights == [("lantern", 1, 2, 3)]
    assert not hasattr(campus_kit.night(Mesh()), "night_glow")


def test_tech_tower_letters_glow_above_the_cornice():
    poly = box(0, 0, 40, 40)
    spec = {"type": "model", "parameters": {"model": "gatech.techtower", "height_m": 16, "tower_offset_m": [0, 10],
                                             "tower_m": 30, "roof_top_m": 42}}
    deco = campus_landmarks.detail(poly, 5.0, 21.0, 21.0, spec, np.ones(3), np.ones(3))
    G = deco.night_glow.arrays()[0]
    assert len(G) >= 4 * 12 * 2                                   # TECH (12 strokes) on four faces
    assert G[..., 1].min() >= 5.0 + 30.0 and G[..., 1].max() <= 5.0 + 33.0
    c = G.reshape(-1, 3)[:, [0, 2]].mean(axis=0)
    assert np.allclose(c, (20, 30), atol=0.5)                     # on the tower, not the building's centre


def test_structure_night_extras_follow_the_placement(monkeypatch):
    def lamp(p):
        m, glow = Mesh(), Mesh()
        m.quad((-1, 0, 0), (1, 0, 0), (1, 2, 0), (-1, 2, 0), np.ones(3), out=(0, 0, -1))
        glow.quad((-1, 1, 0), (1, 1, 0), (1, 2, 0), (-1, 2, 0), np.ones(3), out=(0, 0, -1))
        return campus_kit.night(m, glow, [("lantern", 1.0, 2.0, 0.0)]), []

    monkeypatch.setattr(campus_structures, "campus_model", lamp)

    class Flat:
        @staticmethod
        def y_at(x, z):
            return 10.0

    spec = {"name": "Lamp", "type": "model", "at": {"lat": 40.0, "lon": -75.0}, "yaw_deg": 90,
            "parameters": {"model": "x.lamp"}}
    out = campus_structures.build([spec], Flat, PROJ, log=lambda *_: None)[0]
    G = out["glow"].arrays()[0]
    assert np.allclose(G[..., 1].min(), 11.0) and np.allclose(G[..., 1].max(), 12.0)
    (kind, x, y, z, g), = out["lights"]
    # yaw 90 turns local +x to +z (Mesh.transformed): the point 1 m along x lands 1 m along z
    assert kind == "lantern" and math.isclose(x, 0.0, abs_tol=1e-9) and math.isclose(z, 1.0)
    assert y == 12.0 and g == 10.0
    plain = campus_structures.build([{**spec, "type": "gate", "parameters": {}}], Flat, PROJ, log=lambda *_: None)[0]
    assert "glow" not in plain and "lights" not in plain
