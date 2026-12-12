"""Landmark far stand-ins (tools/zone_far.py fit_far): a chunk over its far cap trims landmark crowns before it
drops a landmark, so a tower never vanishes past the near range (Ohio State's Thompson Library, 2026-12-11)."""
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zone_far  # noqa: E402


def _rec(x0=0.0, landmark=True, crown=600, top=20.0, area=40.0):
    rng = np.random.default_rng(int(x0) + crown)
    P = np.stack([np.column_stack([x0 + rng.uniform(0, area, 3), top + rng.uniform(0, 30, 3), rng.uniform(0, area, 3)])
                  for _ in range(crown)]) if crown else np.zeros((0, 3, 3))
    C = np.full((len(P), 3), 0xFF808080, np.uint32)
    st = SimpleNamespace(wall=np.array([0.7, 0.68, 0.62]), window=np.array([0.2, 0.22, 0.25]))
    return {"st": st, "level": 1, "parts": [box(x0, 0, x0 + area, area)], "base_y": 0.0, "top_y": top,
            "roof_col": np.array([0.4, 0.4, 0.42]), "landmark": {"type": "model"} if landmark else None,
            "decoration": (P, C) if landmark else None}


def _body(rec):
    return len(zone_far.far_building({**rec, "decoration": None, "landmark": None})[0])


def test_roomy_chunk_keeps_the_full_crown():
    rec = _rec()
    bld, _, steps = zone_far.fit_far([rec], [], [], 10_000)
    assert len(bld) == 1 and len(bld[0][0]) == _body(rec) + zone_far.FAR_DECORATION_MAX
    assert not any(s.startswith("crown") for s in steps)


def test_tight_chunk_trims_the_crown_instead_of_dropping_the_landmark():
    rec = _rec()
    cap = _body(rec) + 150                       # the default 360-face crown cannot fit, a trimmed one can
    bld, _, steps = zone_far.fit_far([rec], [], [], cap)
    assert len(bld) == 1, steps                  # the landmark stays in the far set
    n = len(bld[0][0])
    assert n <= cap and n > _body(rec)           # body plus as much crown as fits
    assert P_top(bld[0][0]) > rec["top_y"]       # its crown still rises over the body
    assert any(s.startswith("crown") for s in steps)


def test_plain_buildings_go_before_any_crown_is_trimmed():
    lm, shed = _rec(), _rec(x0=200.0, landmark=False, area=12.0)
    cap = _body(lm) + zone_far.FAR_DECORATION_MAX            # room for the landmark, not the shed as well
    bld, _, steps = zone_far.fit_far([lm, shed], [], [], cap)
    assert len(bld) == 1 and len(bld[0][0]) == cap
    assert not any(s.startswith("crown") for s in steps)


def test_a_chunk_too_small_for_any_body_still_drops():
    rec = _rec()
    bld, _, _ = zone_far.fit_far([rec], [], [], 4)
    assert bld == []


def P_top(P):
    return float(np.asarray(P)[..., 1].max())


def test_portico_landmark_far_keeps_its_hipped_roof():
    """USC's Shrine Auditorium: a classical_portico's decoration is only the portico, so its far stand-in keeps the
    body's hip to the crown instead of a flat box at the eave; a tower landmark still stops at its eave."""
    rec = {**_rec(crown=40, top=23.0, area=60.0), "finish": {"wall": {}}, "roof": "hipped", "crown_top": 31.0}
    rec["parts"] = [box(0, 0, 90, 60)]
    portico = zone_far.far_building({**rec, "landmark": {"type": "classical_portico"}})[0]
    body = portico[: len(portico) - 40]                      # the decoration (portico) rides on top
    assert body[..., 1].max() >= 30.9                        # ridge at the crown
    assert np.isclose(body[..., 1], 31.0).sum() < len(body.reshape(-1, 3)) / 2   # a hip, not a flat 31 m box
    tower = zone_far.far_building({**rec, "landmark": {"type": "clock_tower"}})[0]
    assert tower[: len(tower) - 40][..., 1].max() <= 23.01


def test_far_keep_above_keeps_a_small_crown_whole():
    """Nassau Hall's cupola: many small faces over a big roof. With `far_keep_above_m` the faces above that height
    stay in the far stand-in ahead of the larger ones below; without it the largest faces win."""
    rec = _rec(crown=0)
    big = np.array([[[0, 14, 0], [30, 14, 0], [0, 18, 30]]] * 300, float)           # roof-sized faces, low
    rng = np.random.default_rng(3)
    small = np.array([[[10, 20, 10], [10.3, 20, 10], [10, 20.4, 10.2]]] * 80, float) + rng.uniform(0, 4, (80, 1, 3))
    P = np.concatenate([big, small])
    C = np.full((len(P), 3), 0xFF808080, np.uint32)
    params = {"far_decoration_max": 200}
    body = _body(rec)

    def crown_kept(extra):
        lm = {"type": "model", "parameters": {**params, **extra}}
        out = zone_far.far_building({**rec, "decoration": (P, C), "landmark": lm})[0][body:]
        assert len(out) == 200
        return int((out[:, :, 1].min(axis=1) >= 19.9).sum())

    assert crown_kept({}) == 0
    assert crown_kept({"far_keep_above_m": 19.5}) == 80
