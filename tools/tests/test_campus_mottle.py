"""Campus wall mottling and per-campus facade proportions (Boston College's puddingstone granite, tall Gothic lights)."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_buildings as B  # noqa: E402
import campus_config  # noqa: E402
import campus_facade  # noqa: E402


def test_mottle_varies_stone_by_position_deterministically():
    rng = np.random.default_rng(3)
    pts = rng.uniform(-40, 40, (200, 3, 3))
    grey = np.full((200, 3, 3), 0.55)
    a = B.mottle(pts, grey, {"amp": 0.1, "warm": 0.07, "scale_m": 3.5})
    assert np.array_equal(a, B.mottle(pts, grey, {"amp": 0.1, "warm": 0.07, "scale_m": 3.5}))
    lum = a.mean(axis=-1)
    assert lum.std() > 0.01 and np.all(np.abs(lum / 0.55 - 1) <= 0.1 + 1e-9)       # lightness within +-amp
    warmth = a[..., 0] - a[..., 2]
    assert warmth.max() > 0.02 and warmth.min() < -0.02                          # brown and grey patches
    assert np.allclose(B.mottle(pts, grey, {"amp": 0, "warm": 0}), grey)


def test_facade_params_override_the_class_proportions():
    class St:
        trim = np.array([0.8, 0.8, 0.8])
    st = campus_facade.apply_style(St(), "gothic", {"gothic": {"win_h": 3.0, "spacing": 3.6}, "georgian": {"win_h": 9}})
    assert st.win_h == 3.0 and st.spacing == 3.6 and st.win_w == campus_facade.PARAMS["gothic"]["win_w"]
    plain = campus_facade.apply_style(St(), "gothic")
    assert plain.win_h == campus_facade.PARAMS["gothic"]["win_h"]


def test_style_schema_checks_mottle_and_facade_params():
    style = dict(campus_config.load_style("campus_u_bc"))
    assert style["wall_mottle"]["amp"] == 0.10 and style["facade_params"]["gothic"]["win_h"] == 3.0
    with pytest.raises(ValueError, match="wall_mottle.hue"):
        campus_config.validate_style({**style, "wall_mottle": {"hue": 0.1}})
    with pytest.raises(ValueError, match="facade_params.rococo"):
        campus_config.validate_style({**style, "facade_params": {"rococo": {}}})


def test_portico_stands_on_the_terrain_at_its_front():
    """A classical_portico on a slope stands on the ground at its own front (UVA Old Cabell faces the higher Lawn):
    with y_at the colonnade's footing rises to the front terrain and the order is measured from there; without
    y_at (or on flat ground) nothing changes."""
    import campus_landmarks as L
    from shapely.geometry import box
    stone, roof = np.array([.9, .9, .88]), np.array([.5, .3, .3])
    rect = box(-30, -20, 30, 20)                       # long axis east-west: the front faces -z (north)
    spec = {"type": "classical_portico", "parameters": {"columns": 6}}

    def columns(y_at):
        P, C, _ = L.detail(rect, 0, 18, 22, spec, stone, roof, y_at=y_at).arrays()
        cols = P[np.isclose(C, stone).all(axis=(1, 2))]
        foot = cols[..., 1].min()
        shafts = cols[cols[..., 1].min(axis=1) < foot + 1e-6]      # the faces rising from the footing
        return foot, shafts[..., 1].max()
    flat = columns(None)
    assert flat == columns(lambda x, z: np.zeros_like(np.asarray(x, float)))
    lo, hi = columns(lambda x, z: np.where(np.asarray(z) < -15, 7.0, 0.0))    # the Lawn side is 7 m higher
    assert abs(lo - 7.0) < 1e-6 and abs((hi - lo) - 0.65 * 11) < 1e-6 and flat[0] == 0


def test_portico_width_narrows_the_colonnade():
    """portico_w_m centres a narrower portico on a long front (Eaton Hall: four columns on a broad library);
    the pediment spans portico_w_m and the default stays 0.76 of the front."""
    import campus_landmarks as L
    from shapely.geometry import box
    stone, roof = np.array([.9, .9, .88]), np.array([.5, .3, .3])
    rect = box(-30, -20, 30, 20)

    def span(params):
        P, _, _ = L.detail(rect, 0, 18, 22, {"type": "classical_portico", "parameters": params}, stone, roof).arrays()
        return P[..., 0].max() - P[..., 0].min()
    wide, narrow = span({"columns": 4}), span({"columns": 4, "portico_w_m": 13})
    assert abs(wide - (2 * 60 * 0.38 + 1)) < 0.2 and abs(narrow - 13) < 0.2


def test_campus_picks_the_gothic_tracery_bay_tile():
    """facade_params.gothic.bay swaps the level-1 bay tile (a global texture id, no triangles); other campuses and
    classes keep their defaults, and the schema only takes registered bay_* tiles."""
    import zone_detail
    from shapely.geometry import box
    mats = B.materials()
    assert mats["bay_gothic_tracery"]["id"] == 59 and mats["bay_gothic_tracery"]["per_quad"]

    def bay(cls, params):
        st = zone_detail.facade_style("campus", np.array([0.55, 0.52, 0.48]), 1, 3)
        finish = {"facade_params": params}
        campus_facade.prepare(st, cls, finish, {}, box(0, 0, 20, 10), 12, np.ones(3), "pinned", None, None)
        return finish["bay"]["name"]
    tracery = {"gothic": {"bay": "bay_gothic_tracery"}}
    assert bay("gothic", tracery) == "bay_gothic_tracery"
    assert bay("gothic", None) == "bay_gothic" and bay("georgian", tracery) == "bay_georgian"
    style = dict(campus_config.load_style("campus_u_bc"))
    with pytest.raises(ValueError, match="facade_params.gothic.bay"):
        campus_config.validate_style({**style, "facade_params": {"gothic": {"bay": "brick_red"}}})


def test_marble_panel_tile_is_a_tinted_stone_wall():
    """marble_panel (id 60, Emory's Georgia marble slabs) is a tinted wall tile that the facade code treats as
    stone, so Emory's Quadrangle halls keep their stone class and trim."""
    import campus_facade
    mats = B.materials()
    assert mats["marble_panel"]["id"] == 60 and not mats["marble_panel"]["per_quad"]
    assert "marble_panel" in campus_facade.STONE and "marble_panel" in B.COLOURS
