"""Hero skyline (tools/zone_skyline.py -> skyline.bin, read by src/world3d/skyline.c): the encoder round trip,
the size caps the runtime enforces, and the Stanford proxies (closed and outward wound, within budget)."""
from pathlib import Path
import struct
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zone_skyline as S  # noqa: E402
from models.prims import box  # noqa: E402
from zone_common import Mesh  # noqa: E402


def _cube_item(name, c, h, flags=S.FLAG_CLOSED):
    m = Mesh()
    box(m, c[0], c[2], 2 * h, 2 * h, c[1] - h, c[1] + h, np.array((0.8, 0.7, 0.6)), top=True)
    P, C = m.bake()
    return (name, P, np.asarray(C, np.uint32).reshape(-1, 3), np.asarray(c, float), h * 1.75, flags)


def _volume(P):
    """Signed volume of a closed triangle soup (positive = outward winding)."""
    return float(np.einsum("ij,ij->i", P[:, 0], np.cross(P[:, 1], P[:, 2])).sum() / 6.0)


def test_round_trip():
    items = [_cube_item("a", (10, 20, -600), 15), _cube_item("b", (300, 40, -900), 20, flags=0)]
    blob = S.encode(items)
    assert blob[:4] == b"PNSK" and struct.unpack_from("<HHI", blob, 4) == (1, 2, sum(len(i[1]) for i in items))
    assert len(blob) == 16 + 2 * 24 + sum(len(i[1]) for i in items) * 3 * 16
    out = S.decode(blob)
    assert [o["flags"] for o in out] == [S.FLAG_CLOSED, 0]
    for o, it in zip(out, items):
        np.testing.assert_allclose(o["P"], it[1], atol=1e-3)
        assert (o["C"] == it[2]).all()
        np.testing.assert_allclose(o["centre"], it[3], atol=1e-4)


def test_caps():
    with pytest.raises(ValueError):
        S.encode([])
    m = Mesh()
    for k in range(S.MAX_TRIS // 10 + 1):                   # one item over the runtime's triangle cap
        box(m, k * 3.0, -900, 2, 2, 0, 2, np.ones(3))
    P, C = m.bake()
    with pytest.raises(ValueError):
        S.encode([("big", P, np.asarray(C, np.uint32).reshape(-1, 3), np.array((40.0, 1, -900)), 60.0, S.FLAG_CLOSED)])
    cube = _cube_item("cube", (0, 0, -900), 10)
    out = S.decode(S.encode([cube] * (S.MAX_ITEMS + 5)))      # items beyond MAX_ITEMS are dropped
    assert len(out) == S.MAX_ITEMS and out[-1]["P"].shape[0] == len(cube[1])


class _FakeBuilt:
    """A built zone stand-in: Stanford-like landmark records, a flat ground, far triangles from boxes."""

    def __init__(self):
        self.lm = {
            "hoover_tower": {"x": 283.5, "z": -24.6, "yaw": 14.7, "top_y": 83.9},
            "memorial_church": {"x": -24.0, "z": 56.1, "yaw": 17.3, "L": 59.8, "W": 51.3},
            "main_quad": {"x": -5.5, "z": -9.5},
            "stanford_dish": {"x": -742.6, "z": 2078.8, "yaw": 30.0, "elev": 58.0, "ground_y": 111.6},
        }
        m = Mesh()
        box(m, 283.5, -24.6, 30, 30, -2, 10, np.ones(3))         # Hoover base
        box(m, 283.5, -24.6, 11, 11, 0, 84, np.ones(3))          # shaft
        th = np.radians(17.3)
        for k in range(3):                                       # the Quad front range: three blocks
            lx, lz = -90 + k * 70, -130
            x, z = -5.5 + lx * np.cos(th) - lz * np.sin(th), -9.5 + lx * np.sin(th) + lz * np.cos(th)
            box(m, x, z, 50, 18, -1, 17, np.ones(3), yaw=th)
        self._P, _, _ = m.arrays()

    def ground(self, x, z):
        return 0.0

    def far_tris(self, x0, z0, x1, z1, kinds=None, colours=False):
        trees = kinds == (S.pnfmt.SUB_TREE,)
        P = self._trees if trees else self._P
        c = P.mean(1)
        sel = (c[:, 0] >= x0) & (c[:, 0] <= x1) & (c[:, 2] >= z0) & (c[:, 2] <= z1)
        if colours:
            return P[sel], np.full((int(sel.sum()), 3), 0xFF2F6A3E, np.uint32)
        return P[sel]

    _trees = None


def _with_woods(b, n_side=24):
    """A ring of far-LOD canopy sheets (flat 12 m triangles, 14 m up) round a Lake-Lagunita-like basin."""
    tris = []
    for i in range(n_side * 4):
        a = 2 * np.pi * i / (n_side * 4)
        for rr in (190.0, 220.0, 250.0):
            x, z = -520 + rr * np.cos(a), 550 + rr * np.sin(a)
            tris.append([[x - 6, 14, z - 4], [x + 6, 14, z - 4], [x, 15, z + 6]])
    b._trees = np.array(tris, float)
    return b


def test_stanford_proxies(monkeypatch):
    monkeypatch.setattr(S, "Built", lambda zone_dir, report=None: _FakeBuilt())
    items = S.items_for("stanford", _FakeBuilt())
    names = [i[0] for i in items]
    assert names[:2] == ["hoover", "memchu"] and "dish" in names
    assert sum(n.startswith("quad_front") for n in names) == 3
    total = sum(len(i[1]) for i in items)
    assert total <= S.MAX_TRIS - 40, f"skyline {total} tris: leave headroom under the runtime cap"
    for name, P, C, c, r, flags in items:
        assert np.linalg.norm(P.reshape(-1, 3) - c, axis=1).max() <= r
        if flags & S.FLAG_CLOSED:   # back faces are culled on the CPU: proxies must wind outward
            assert _volume(P - c) > 0, f"{name} winds inward"
            assert len(P) <= 48, f"{name}: {len(P)} tris"
    hv = items[0]
    assert hv[1][..., 1].max() == pytest.approx(83.9, abs=0.01)   # the cupola reaches the reported top
    S.decode(S.encode(items))


def test_write_skips_other_zones(tmp_path):
    assert S.write(str(tmp_path), "not_a_tier_zone") == {}
    assert not (tmp_path / "skyline.bin").exists()


CFG = {"ocm_trees": {"boost": [{"at": [-520, 550], "r_m": 270, "tris": 1400}]}}


def test_boost_spots():
    assert S.boost_spots(CFG) == [(-520.0, 550.0, 270.0)]
    assert S.boost_spots({"ocm_trees": True}) == [] and S.boost_spots(None) == []


def test_canopy_cells():
    b = _with_woods(_FakeBuilt())
    items = S.canopy_items(b, S.boost_spots(CFG), 400)
    assert items and all(it[5] == S.FLAG_CANOPY for it in items)
    cells = np.concatenate([it[1] for it in items])
    assert 40 <= len(cells) <= 400
    c = cells.mean(1)
    assert (np.hypot(c[:, 0] + 520, c[:, 2] - 550) < 270 + 30).all()       # inside the boost spot
    assert (cells[:, 2, 1] >= 6.0).all() and (cells[:, :2, 1] < 1.0).all()  # ground to canopy top
    for name, P, C, centre, r, flags in items:                            # one 128 m chunk an item
        cc = P.mean(1)
        assert len({(int(np.floor(x / 128)), int(np.floor(z / 128))) for x, z in cc[:, [0, 2]]}) == 1
        assert np.linalg.norm(P.reshape(-1, 3) - centre, axis=1).max() <= r
        assert (C == 0xFF2F6A3E).all()
    coarse = S.canopy_items(b, S.boost_spots(CFG), 60)                    # a smaller budget coarsens the grid
    assert 0 < sum(len(it[1]) for it in coarse) <= 60
    assert S.canopy_items(b, [], 400) == [] and S.canopy_items(b, S.boost_spots(CFG), 0) == []


def test_items_with_canopy_fit_the_cap():
    b = _with_woods(_FakeBuilt())
    items = S.items_for("stanford", b, CFG)
    assert any(it[0].startswith("canopy_") for it in items)
    assert sum(len(it[1]) for it in items) <= S.MAX_TRIS and len(items) <= S.MAX_ITEMS
    out = S.decode(S.encode(items))
    assert sum(o["flags"] == S.FLAG_CANOPY for o in out) == sum(it[0].startswith("canopy_") for it in items)
