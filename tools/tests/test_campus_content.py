"""Content checks for the campus style profiles (tools/style_profiles/campus_*.yaml) and the per-campus
configs (tools/campuses/<id>.yaml); see docs/CAMPUS_STYLES.md and docs/UNIVERSITIES.md. Offline."""
import math
import re
from pathlib import Path

import sys

import numpy as np
import pytest
import yaml

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import campus_config  # noqa: E402
PROFILES = sorted((TOOLS / "style_profiles").glob("campus_*.yaml"))
CATALOGUE = {u["id"]: u for u in yaml.safe_load(open(TOOLS / "universities.yaml"))["universities"]}
LANDMARK_TYPES = {"clock_tower", "bell_tower", "gothic_tower", "dome", "classical_portico",
                  "collegiate_gothic_quad", "chapel", "stadium_bowl", "modern_glass_box", "pagoda"}
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _load(p):
    return yaml.safe_load(open(p))


@pytest.mark.parametrize("path", PROFILES, ids=lambda p: p.stem)
def test_campus_profile(path):
    prof = _load(path)
    assert prof["id"] == path.stem
    if prof["kind"] == "campus_site":          # per-campus profile: parent family + sampled builder block
        assert (TOOLS / "style_profiles" / f"{prof['parent']}.yaml").exists()
        for k, v in prof["campus"].items():
            if k.endswith("_colour"):
                assert HEX.match(v), k
        for v in prof["campus"].get("palette", {}).values():
            assert HEX.match(v)
        return
    assert prof["kind"] == "campus"
    for key in ("walls", "roofs"):
        mix = prof[key]
        assert abs(sum(m["weight"] for m in mix) - 1) < 1e-6, key
        for m in mix:
            assert HEX.match(m["colour"]) and m["material"]
    assert abs(sum(prof["roof_shapes"].values()) - 1) < 1e-6
    assert abs(sum(prof["vegetation"]["tree_mix"].values()) - 1) < 1e-6
    assert abs(sum(w for _, w in prof["heights"]["levels"]) - 1) < 1e-6
    w = prof["windows"]
    assert 0 < w["wall_ratio"] < 0.6 and HEX.match(w["frame"]) and HEX.match(w["glass"])
    a = prof["atmosphere"]
    assert len(a["sky_rgb"]) == 3 and len(a["fog_rgb"]) == 3 and a["fog_start"] < a["fog_end"]


def test_every_university_has_a_campus_config():
    have = {p.stem for p in (TOOLS / "campuses").glob("*.yaml")}
    assert set(CATALOGUE) <= have


@pytest.mark.parametrize("cid", sorted(CATALOGUE))
def test_campus_config(cid):
    cfg = _load(TOOLS / "campuses" / f"{cid}.yaml")
    assert (TOOLS / "style_profiles" / f"{cfg['style_profile']}.yaml").exists()
    u, c = CATALOGUE[cid], cfg["centre"]
    moved = math.hypot((c["lat"] - u["lat"]) * 110540, (c["lon"] - u["lon"]) * 111320 * math.cos(math.radians(u["lat"])))
    assert moved < 2500, f"centre {moved:.0f} m from the catalogue point"
    assert 500 <= cfg["radius_m"] <= 1500
    seen = set()
    for lm in cfg.get("landmarks") or []:
        assert lm["osm_type"] in ("way", "relation") and isinstance(lm["osm_id"], int)
        assert lm["type"] in LANDMARK_TYPES and isinstance(lm.get("parameters", {}), dict)
        assert (lm["osm_type"], lm["osm_id"]) not in seen
        seen.add((lm["osm_type"], lm["osm_id"]))
    for lm in cfg.get("landmarks_pending") or []:
        assert lm["type"] in LANDMARK_TYPES and lm["name"]
    assert 2 <= len(cfg.get("landmarks") or []) + len(cfg.get("landmarks_pending") or []) <= 5


def test_untagged_roofs_follow_the_campus_mix():
    """Old low buildings take the profile's pitched mix, modern/tall/large ones stay flat, `{flat: 1}` keeps all flat."""
    import campus_buildings as cb
    style = {"roof_shape": "flat", "historic_roof_shapes": {"gabled": 0.6, "hipped": 0.4}}
    shapes = [cb.historic_roof({"building": "university"}, style, k, height=14, area=900) for k in range(400)]
    assert {"gabled", "hipped"} <= set(shapes) and "flat" not in shapes
    assert cb.historic_roof({"building": "university"}, style, 7, height=40, area=900) == "flat"
    assert cb.historic_roof({"building": "university", "start_date": "1968"}, style, 7, height=12, area=900) == "flat"
    assert cb.historic_roof({"building": "parking"}, style, 7, height=10, area=900) == "flat"
    assert cb.historic_roof({}, {**style, "historic_roof_shapes": {"flat": 1.0, "gabled": 0.5}}, 7, 10, 500) == "flat"


def test_building_tone_varies_but_tags_win():
    import campus_buildings as cb
    style = campus_config.load_style("campus_u_harvard")
    cols = {tuple(np.round(cb.finish({"building": "university"}, style, key=k)["wall_col"], 3)) for k in range(30)}
    assert len(cols) > 20
    tagged = cb.finish({"building": "university", "building:colour": "#336699"}, style, key=3)["wall_col"]
    assert np.allclose(tagged, np.array([0x33, 0x66, 0x99]) / 255)
