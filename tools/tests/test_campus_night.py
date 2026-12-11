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


def _glow_tris(model, poly, height, **params):
    from models import (campus_berkeley, campus_cornell, campus_dartmouth, campus_duke, campus_georgetown,
                        campus_michigan, campus_uchicago, campus_ut_austin, campus_yale)
    mods = {"berkeley": campus_berkeley, "cornell": campus_cornell, "dartmouth": campus_dartmouth,
            "duke": campus_duke, "georgetown": campus_georgetown, "michigan": campus_michigan,
            "uchicago": campus_uchicago, "ut_austin": campus_ut_austin, "yale": campus_yale}
    mod, name = model.split(".")
    m = mods[mod].MODELS[name](poly, 0.0, height, params, None, None)
    glow = getattr(m, "night_glow", None)
    return glow.arrays()[0] if glow is not None else np.zeros((0, 3, 3))


def test_night_pass_models_glow_their_dials_washes_and_windows():
    tower, hall = box(0, 0, 10, 10), box(0, 0, 40, 90)
    cases = {  # model: (footprint, body height, params, min glow tris, min glow top y)
        "georgetown.healy": (box(0, 0, 97, 30), 17.0, {"front_deg": 90}, 40, 35.0),
        "cornell.mcgraw_tower": (tower, 40.0, {}, 40, 28.0),
        "michigan.burton_tower": (box(0, 0, 14, 14), 50.0, {}, 40, 44.0),
        "uchicago.mitchell": (tower, 30.0, {}, 8, 29.0),
        "uchicago.rockefeller": (hall, 25.0, {}, 4, 15.0),
        "dartmouth.baker": (box(0, 0, 60, 30), 13.0, {"front_deg": 180, "night_wash": "warm"}, 56, 30.0),
        "yale.harkness_tower": (box(0, 0, 11, 11), 40.0, {}, 64, 55.0),
        "berkeley.campanile": (box(0, 0, 11, 11), 60.0, {}, 40, 55.0),
        "ut_austin.main_building": (box(0, 0, 120, 80), 18.0, {}, 64, 80.0),
        "duke.chapel": (box(0, 0, 40, 90), 22.0, {"front_deg": 120}, 4, 15.0),
    }
    for model, (poly, h, params, n, ytop) in cases.items():
        P = _glow_tris(model, poly, h, **params)
        assert len(P) >= n, (model, len(P))
        assert P[..., 1].max() >= ytop, (model, P[..., 1].max())


def test_wash_fades_from_a_hot_foot_to_black_corners():
    glow = Mesh()
    campus_kit.wash_box(glow, 0, 0, 8, 8, 0, 30, "orange")
    P, C, _ = glow.arrays()
    assert len(P) == 16
    top = C[P[..., 1] > 29]
    assert top.min() > 0.0 and top.max() < 0.35                                       # a dim, broad top
    foot = C[(P[..., 1] < 0.1)]
    assert foot.max() > 0.7 and foot.min(axis=1).min() == 0.0                          # hot centre, black rim
    assert np.allclose(np.abs(P[..., [0, 2]]).max(), 4.09)                              # lifted off the faces
