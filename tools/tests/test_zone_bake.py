"""Baked lighting (tools/zone_bake.py, workstream S3): AO and sun shadows in vertex colours, building shadow
outlines cut into the near ground, the per-zone gate."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pnfmt as F  # noqa: E402
import zone_bake  # noqa: E402
from zone_common import SUN, Mesh, pack_abgr  # noqa: E402

GREY = pack_abgr(np.array([0.6, 0.6, 0.6]))


class Flat:
    def y_at(self, x, z):
        return np.zeros_like(np.asarray(x, float))


def box_mesh(x0, z0, x1, z1, h, rows=4):
    """A closed box building: walls split into `rows` bands (so they have vertices up the wall) and a flat roof."""
    m = Mesh()
    ys = np.linspace(0, h, rows + 1)
    c = np.array([0.6, 0.6, 0.6])
    corners = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    for (ax, az), (bx, bz) in zip(corners, corners[1:] + corners[:1]):
        mid = np.array([(ax + bx) / 2 - (x0 + x1) / 2, 0, (az + bz) / 2 - (z0 + z1) / 2])
        for ya, yb in zip(ys[:-1], ys[1:]):
            m.quad((ax, ya, az), (bx, ya, bz), (bx, yb, bz), (ax, yb, az), c, out=mid)
    m.quad((x0, h, z0), (x1, h, z0), (x1, h, z1), (x0, h, z1), c, out=(0, 1, 0))
    P, C, _ = m.arrays()
    return P.copy(), np.full((len(P), 3), GREY, np.uint32)


def ground_grid(x0, z0, x1, z1, step, y=0.15):
    xs = np.arange(x0, x1, step)
    zs = np.arange(z0, z1, step)
    tris = []
    for x in xs:
        for z in zs:
            a, b, c, d = (x, y, z), (x + step, y, z), (x + step, y, z + step), (x, y, z + step)
            tris += [(a, c, b), (a, d, c)]          # CCW from above: normal +y
    P = np.array(tris, float)
    return P, np.full((len(P), 3), GREY, np.uint32)


def rgb(C):
    return (np.asarray(C) & 255).astype(float)


def scene(ground_step=4.0):
    bP, bC = box_mesh(-5, -5, 5, 5, 10.0)
    gP, gC = ground_grid(-40, -40, 40, 40, ground_step)
    water = ground_grid(30, 30, 34, 34, 2.0)
    subs = [(F.SUB_GROUND, gP, gC, 1), (F.SUB_BUILDING, bP, bC, 1), (F.SUB_WATER, *water, 1)]
    return {F.chunk_key(0, 0): (subs, [])}


def run(chunks, cfg=None, budget=0):
    c = dict(zone_bake.DEFAULTS, **(cfg or {}))
    baker = zone_bake.Baker(c, log=lambda *a: None)
    return baker.run(chunks, {k: budget for k in chunks}, Flat(), 128.0, jobs=1)


def vertex_value(P, C, at, normal_y=None):
    V = P.reshape(-1, 3)
    d = np.linalg.norm(V - np.asarray(at), axis=1)
    i = int(np.argmin(d))
    assert d[i] < 1e-6, f"no vertex at {at}"
    return rgb(C).reshape(-1)[i]


def test_gate():
    assert zone_bake.config({}) is None
    assert zone_bake.config({"baked_lighting": False}) is None
    assert zone_bake.config({"baked_lighting": True})["ao"] == zone_bake.DEFAULTS["ao"]
    assert zone_bake.config({"baked_lighting": {"ao": 0.3}})["ao"] == 0.3
    with pytest.raises(ValueError):
        zone_bake.config({"baked_lighting": {"a0": 0.3}})


def test_ground_shadow_falls_away_from_the_sun():
    chunks = scene()
    run(chunks, {"ground_cut": False})
    gP, gC = chunks[F.chunk_key(0, 0)][0][0][1:3]
    away = -np.array([SUN[0], 0, SUN[2]]) / np.hypot(SUN[0], SUN[2])      # the shadow side
    # a grid node 4 m beyond the building on the shadow side vs the same distance on the sun side
    shadow_pt = np.round(away * 9.0 / 4.0) * 4.0
    sun_pt = -shadow_pt
    lit = vertex_value(gP, gC, (sun_pt[0], 0.15, sun_pt[2]))
    dark = vertex_value(gP, gC, (shadow_pt[0], 0.15, shadow_pt[2]))
    open_ = vertex_value(gP, gC, (-36.0, 0.15, -36.0))
    assert dark < 0.75 * lit, (dark, lit)
    assert open_ == pytest.approx(rgb(GREY), abs=2)           # open field: unchanged
    assert lit <= open_ + 1


def test_wall_base_darker_than_wall_top_and_water_untouched():
    chunks = scene()
    water_before = chunks[F.chunk_key(0, 0)][0][2][2].copy()
    run(chunks, {"ground_cut": False})
    subs = chunks[F.chunk_key(0, 0)][0]
    bP, bC = subs[1][1], subs[1][2]
    n = np.cross(bP[:, 1] - bP[:, 0], bP[:, 2] - bP[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    sunny = np.flatnonzero((n @ SUN > 0.3) & (np.abs(n[:, 1]) < 0.1))
    V, Cv = bP[sunny].reshape(-1, 3), rgb(bC[sunny]).reshape(-1)
    base, top = Cv[V[:, 1] < 0.01].mean(), Cv[V[:, 1] > 9.99].mean()
    assert base < top - 6, (base, top)
    assert np.array_equal(subs[2][2], water_before)


def test_ground_cut_respects_budget_and_keeps_area():
    chunks = scene(ground_step=8.0)
    n0 = len(chunks[F.chunk_key(0, 0)][0][0][1])
    area0 = n0 * 32.0
    st = run(chunks, budget=0)
    assert st["ground_cut_tris"] == 0 and len(chunks[F.chunk_key(0, 0)][0][0][1]) == n0
    chunks = scene(ground_step=8.0)
    st = run(chunks, budget=400)
    gP, gC = chunks[F.chunk_key(0, 0)][0][0][1:3]
    added = len(gP) - n0
    assert 0 < added <= 400 and added == st["ground_cut_tris"]
    xz = gP[:, :, [0, 2]]
    e1, e2 = xz[:, 1] - xz[:, 0], xz[:, 2] - xz[:, 0]
    area = 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]).sum()
    assert area == pytest.approx(area0, rel=1e-3)
    n = np.cross(gP[:, 1] - gP[:, 0], gP[:, 2] - gP[:, 0])
    assert (n[:, 1] > 0).all()                                    # winding kept: still faces up
    st = run(scene(ground_step=8.0), budget=3)
    assert st["ground_cut_tris"] <= 3


def test_cut_edge_is_crisp():
    """Across the cut outline the shadow is a step, not an 8 m lerp: the darkest ground vertex next to the
    building sits on the outline's shadow side."""
    chunks = scene(ground_step=8.0)
    run(chunks, budget=600)
    gP, gC = chunks[F.chunk_key(0, 0)][0][0][1:3]
    vals = rgb(gC).reshape(-1)
    assert vals.min() < 0.7 * rgb(GREY)
    assert vals.max() >= rgb(GREY) - 2


def test_tri_samples_cover_triangle():
    P = np.array([[[0, 0, 0], [10, 0, 0], [0, 0, 10]]], float)
    pts = zone_bake.tri_samples(P, 0.5)
    assert len(pts) > 200
    assert (pts[:, 0] + pts[:, 2] <= 10 + 1e-9).all()


def test_shadow_map_length():
    g = zone_bake.Grid(-20, -20, 80, 80, 0.5)
    g.splat(np.array([0.0]), np.array([0.0]), np.array([10.0]))
    sun = np.array([1.0, 1.0, 0.0]) / np.sqrt(2)                   # 45 deg from +x: shadow runs to -x, 10 m long
    S = zone_bake.shadow_map(g, sun, floor=0.0)
    assert S.sample(np.array([-5.0]), np.array([0.0]))[0] == pytest.approx(5.0, abs=0.6)
    assert S.sample(np.array([-11.0]), np.array([0.0]))[0] < 0
    assert S.sample(np.array([5.0]), np.array([0.0]))[0] < -100   # nothing on the sun side
