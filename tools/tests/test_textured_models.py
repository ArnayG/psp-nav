"""Texture materials on models (zone_common.Mesh materials, models/texmap.py, house/hero builders) and
the PNCK v2 numpy encoder."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pnfmt as F  # noqa: E402
import style_profile as SPf  # noqa: E402
from models import house as H  # noqa: E402
from zone_common import Mesh, hexrgb, material_id, materials, planar_uv  # noqa: E402


def _names(mesh):
    M, _ = mesh.mats()
    return {materials()[int(i)]["name"] for i in np.unique(M) if i}


def test_material_context_and_transform_keep_ids():
    m = Mesh()
    with m.material("brick_red"):
        m.quad((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0), hexrgb("#8E4A3A"), out=(0, 0, -1))
    m.tri((0, 0, 0), (1, 0, 0), (0, 1, 0), hexrgb("#FFFFFF"), out=(0, 0, -1))
    t = m.transformed(yaw_deg=33, tx=100, tz=-50)
    M, G = t.mats()
    assert M.tolist() == [material_id("brick_red")] * 2 + [0]
    assert G[0] == G[1] != G[2]                       # a quad is one group
    P, C, UV, MM = t.bake_tex()
    assert len(P) == 3 and UV.shape == (3, 3, 2)
    # the brick wall is 4 m x 3 m: 2 x 1.5 repeats at tile_m 2.0
    u = UV[:2, :, 0]
    v = UV[:2, :, 1]
    assert np.ptp(u) == pytest.approx(4.0 / materials()["brick_red"]["tile_m"])
    assert np.ptp(v) == pytest.approx(3.0 / materials()["brick_red"]["tile_m"])


def test_per_quad_uvs_span_the_quad():
    P = np.array([[[0, 1, 0], [1.2, 1, 0], [1.2, 2.5, 0]], [[0, 1, 0], [1.2, 2.5, 0], [0, 2.5, 0]]], float) + 500.0
    uv = planar_uv(P, np.array([7, 7]), 1.0, per_quad=True)
    assert uv[..., 0].min() == pytest.approx(0) and uv[..., 0].max() == pytest.approx(1)
    assert uv[..., 1].min() == pytest.approx(0) and uv[..., 1].max() == pytest.approx(1)
    # v = 0 is the top of the window
    top = P[..., 1] == P[..., 1].max()
    assert np.allclose(uv[..., 1][top], 0.0)


def test_profile_house_gets_materials():
    prof = SPf.load_profile("midwest_2000s_traditional")
    sp = SPf.sample_house(prof, 0)
    r = H.house(15, 11, 2, "gable", wall=sp["siding"], roof_col=sp["roof_col"], brick=sp["brick"], garage="right",
                spec=sp, near_max=140)
    names = _names(r["near"])
    assert {"shingle_arch", "window_colonial"} <= names
    assert names & {"brick_red", "brick_buff"} or "siding_lap" in names
    assert not _names(r["far"])                         # far stand-ins stay plain
    old, H.TEXTURES = H.TEXTURES, False
    try:
        r2 = H.house(15, 11, 2, "gable", wall=sp["siding"], roof_col=sp["roof_col"], brick=sp["brick"],
                     garage="right", spec=sp, near_max=140)
    finally:
        H.TEXTURES = old
    assert not _names(r2["near"])


def test_encode_chunk_np_textured_matches_reference_encoder():
    rng = np.random.default_rng(3)
    P = rng.random((4, 3, 3)) * 60
    C = rng.integers(0, 2 ** 32, (4, 3), dtype=np.uint64).astype(np.uint32)
    UV = rng.random((4, 3, 2)) * 40 - 20
    a = F.encode_chunk_np(2, -3, [(1, P, C, 1)], [], textured=[(2, P, C, UV, 5)])
    b = F.encode_chunk(2, -3, [(1, [(int(C[t, k]), *P[t, k]) for t in range(4) for k in range(3)], 1),
                               (2, [(UV[t, k, 0], UV[t, k, 1], int(C[t, k]), *P[t, k]) for t in range(4) for k in range(3)], 1, 5)])
    assert a == b
    assert F.encode_chunk_np(0, 0, [(1, P, C, 1)])[4:6] == b"\x01\x00"      # untextured stays v1


def test_garage_door_never_takes_a_pale_wall():
    """A garage door the same hue as the wall would tag the whole wall as raised panels."""
    wall = H.GARAGE_DOOR * 0.97
    r = H.house(15, 11, 1, "hip", wall=wall, roof_col=hexrgb("#5A5E62"), garage="right", style="florida")
    M, _ = r["near"].mats()
    n = int((M == material_id("garage_raised_panel")).sum())
    assert 0 < n <= 8
    assert int((M == material_id("stucco")).sum()) > 20
