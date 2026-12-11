"""Campus structures keep a silhouette-true far stand-in (campus_structures far builders, build_zone HERO_FAR):
gates their posts and lintel, the Big C its slab, fountains basin and jet, the Albert Memorial its full spire."""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import campus_structures as cs  # noqa: E402


class _Proj:
    def fwd(self, lat, lon):
        return (lon - 0.0) * 1e5, -(lat - 0.0) * 1e5


class _T:
    def __init__(self, slope=0.0, far_drop=0.0):
        self.slope, self.far_drop = slope, far_drop

    def y_at(self, x, z):
        return 10.0 + self.slope * x

    def with_mesh_cell(self, mc):
        t = _T(self.slope)
        t.y_at = lambda x, z: 10.0 + self.slope * x + self.far_drop     # the coarse grid off the true slope
        return t


SPECS = [
    {"name": "Sather Gate", "type": "gate", "at": {"lat": 0.0, "lon": 0.0}, "yaw_deg": 30,
     "parameters": {"width_m": 12, "height_m": 9, "depth_m": 2.2}},
    {"name": "The Albert Memorial", "type": "memorial", "at": {"lat": 0.001, "lon": 0.0},
     "parameters": {"podium_m": 52, "height_m": 54}},
    {"name": "Fountain", "type": "fountain", "at": {"lat": 0.002, "lon": 0.0},
     "parameters": {"radius_m": 10, "tiers": 1}},
    {"name": "The Big C", "type": "hill_letter", "at": {"lat": 0.003, "lon": 0.0},
     "parameters": {"size_m": 20, "stroke_m": 4.6, "gap_deg": 80}},
    {"name": "Mirror Lake fountain", "type": "model", "at": {"lat": 0.004, "lon": 0.0},
     "parameters": {"model": "ohio-state.lake_jet", "height_m": 6.0}},
    {"name": "Johnston Gate", "type": "model", "at": {"lat": 0.005, "lon": 0.0},
     "parameters": {"model": "harvard.johnston_gate"}},
]


@pytest.fixture(scope="module")
def items():
    return {it["key"]: it for it in cs.build(SPECS, _T(slope=0.3, far_drop=1.0), _Proj(), log=lambda *a: None)}


@pytest.mark.parametrize("key", [s["name"] for s in SPECS])
def test_far_is_small_and_reaches_the_near_top(items, key):
    it = items[key]
    assert it.get("far") is not None, f"{key} has no far stand-in"
    fp, fm = it["far"]
    F = fm.arrays()[0]
    N = it["mesh"].arrays()[0]
    assert 8 <= len(F) <= cs.FAR_MAX_TRIS
    assert len(F) < len(N)
    # the silhouette: as tall as the near model (a lantern or finial tip may go) and as wide
    assert F[..., 1].max() >= N[..., 1].max() - 0.5
    assert np.ptp(F[..., 0]) >= 0.8 * np.ptp(N[..., 0]) and np.ptp(F[..., 2]) >= 0.45 * np.ptp(N[..., 2])
    # the footprint covers the colliders, so build_zone drops their old boxes for this far mesh
    for g, _ in it["colliders"]:
        assert g.difference(fp).area < 0.05 * g.area


def test_albert_memorial_spire_full_height(items):
    fm = items["The Albert Memorial"]["far"][1]
    assert fm.arrays()[0][..., 1].max() == pytest.approx(10.0 + 54.0, abs=0.01)


def test_gate_is_posts_and_lintel_not_a_block(items):
    """The opening stays open: no far triangle spans the carriage way below the lintel."""
    P = cs.gate_far({"width_m": 12, "height_m": 9, "depth_m": 2.2}).arrays()[0]
    span, base = 12 * 0.42, 9 * 0.62
    low = P[..., 1].max(axis=1) < base - 0.6
    inside = (np.abs(P[..., 0]) < span / 2 - 0.05).all(axis=1)
    assert not (low & inside).any()


def test_big_c_slab_clears_the_far_terrain(items):
    """Draped on whichever is higher, the near slope or the coarse 32 m far ground, so it never sinks."""
    fm = items["The Big C"]["far"][1]
    P = fm.arrays()[0].reshape(-1, 3)
    ground = 10.0 + 0.3 * P[:, 0]
    assert (P[:, 1] >= ground + 1.0 + 0.35).all()      # the far grid stands 1 m over the slope here
    assert len(fm.arrays()[0]) <= 16


def test_models_without_far_keep_the_collider_boxes():
    """A campus model that sets no m.far gets no far item: landmark_standin still boxes its colliders."""
    spec = [{"name": "Rotunda", "type": "model", "at": {"lat": 0.0, "lon": 0.0},
             "parameters": {"model": "ohio-state.rotunda"}}]
    it = cs.build(spec, _T(), _Proj(), log=lambda *a: None)[0]
    assert "far" not in it
