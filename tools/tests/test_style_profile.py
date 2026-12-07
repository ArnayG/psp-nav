"""Style profiles (tools/style_profile.py) and the profile-driven midwest house builders."""
from pathlib import Path
import sys

import numpy as np
import pytest
from shapely import affinity
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import style_profile as SPf  # noqa: E402
from models import house as H  # noqa: E402

MW = "midwest_2000s_traditional"
# campus_*.yaml are campus style profiles (docs/CAMPUS_STYLES.md), not house profiles
PUBLIC = sorted(p.stem for p in (Path(__file__).resolve().parents[1] / "style_profiles").glob("*.yaml")
                if not p.stem.startswith("campus_"))


@pytest.mark.parametrize("pid", PUBLIC)
def test_public_profiles_load_and_sample(pid):
    prof = SPf.load_profile(pid)
    assert prof["id"] == pid
    types = set()
    for s in range(200):
        h = SPf.sample_house(prof, s)
        types.add(h["type"])
        assert h["floors"] in (1, 2)
        assert h["roof"] in SPf.ROOFS and h["garage"] in SPf.GARAGES and h["porch"] in SPf.PORCHES
        for k in ("siding", "roof_col", "trim", "door"):
            assert h[k].shape == (3,) and (0 <= h[k]).all() and (h[k] <= 1).all()
        assert (h["brick"] is None) == (h["brick_mode"] is None)
        assert 15 <= h["pitch_deg"] <= 50
    assert len(types) >= 2


def test_sample_is_deterministic():
    a = SPf.sample_house(MW, 1234)
    b = SPf.sample_house(MW, 1234)
    assert a["type"] == b["type"] and np.allclose(a["siding"], b["siding"])


def test_parent_merge(tmp_path):
    p = tmp_path / "child.yaml"
    p.write_text(f"id: child\nparent: {MW}\nmaterials:\n  trim: '#000000'\n")
    prof = SPf.load_profile(str(p))
    base = SPf.load_profile(MW)
    assert prof["materials"]["trim"] == "#000000"
    assert prof["materials"]["brick"] == base["materials"]["brick"]          # merged one level deep
    assert prof["house_types"] == base["house_types"]


def test_zone_profiles_area(tmp_path):
    cfg = {"style_profile": MW, "style_profiles": [{"id": MW, "area": [[0, 0], [0, 1], [1, 1]]}]}
    dflt, areas = SPf.zone_profiles(cfg)
    assert dflt["id"] == MW and len(areas) == 1 and len(areas[0][1]) == 3


@pytest.mark.parametrize("seed", range(12))
def test_profile_house_budgets(seed):
    prof = SPf.load_profile(MW)
    sp = SPf.sample_house(prof, seed)
    g = None if sp["garage"] == "none" else ("left" if sp["garage_left"] else "right")
    porch = {"covered_full": "full", "covered_small": "door"}.get(sp["porch"])
    for src in ("osm", "proc"):
        nm = H.budget(src, "midwest", sp["floors"], True)
        r = H.house(16, 12, sp["floors"], "hip" if sp["roof"] == "hip" else "gable", wall=sp["siding"],
                    roof_col=sp["roof_col"], brick=sp["brick"], door=sp["door"], garage=g, porch=porch, seed=seed,
                    near_max=nm, spec=sp)
        assert len(r["near"]) <= nm and len(r["far"]) <= H.FAR_MAX
        if r["side_load"]:
            assert abs(r["garage_door_x"]) > 8.0                # driveway beside the house
    shape = Polygon([(0, 0), (16, 0), (16, 8), (9, 8), (9, 13), (0, 13)])
    loc = affinity.translate(shape, -shape.centroid.x, -shape.centroid.y)
    nm = H.budget("osm_poly", "midwest", sp["floors"], True)
    r = H.footprint_house(loc, sp["floors"], "gable", wall=sp["siding"], roof_col=sp["roof_col"], brick=sp["brick"],
                          porch=True, front=(0.0, -1.0), seed=seed, near_max=nm, spec=sp)
    assert len(r["near"]) <= nm and len(r["far"]) <= H.FAR_MAX
    P, _, _ = r["near"].arrays()
    assert np.isfinite(P).all() and P[..., 1].min() >= -1e-6


def test_shutters_and_street_gables_add_detail():
    sp = SPf.sample_house(MW, 3)
    sp = dict(sp, floors=2, brick=np.array([0.55, 0.3, 0.25]), brick_mode="full", front_gables=2,
              shutters=np.array([0.1, 0.1, 0.1]), garage="front_load_2")
    plain = H.house(16, 12, 2, "gable", brick=sp["brick"], seed=3, near_max=400)
    prof = H.house(16, 12, 2, "gable", brick=sp["brick"], seed=3, near_max=400, spec=sp)
    assert len(prof["near"]) > len(plain["near"])
    _, C, _ = prof["near"].arrays()
    assert (np.abs(C - 0.1).max(axis=-1) < 1e-6).any()          # shutter-coloured triangles present
