"""Far-LOD tree masses (tools/zone_far.py): a chunk short of budget keeps its biggest masses, never one
canopy sheet over the whole chunk."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zone_far  # noqa: E402


def _radius(P):
    """Horizontal radius of each 13-triangle blob."""
    B = P.reshape(-1, zone_far.BLOB_TRIS * 3, 3)
    c = B.mean(axis=1)
    return np.sqrt(((B[:, :, [0, 2]] - c[:, None, [0, 2]]) ** 2).sum(-1)).max(axis=1)


def _woods():
    """A 128 m chunk planted every 6 m, plus a small grove off in one corner."""
    pts = [(x, 0.0, z, 9.0, 1.0, "oak") for x in np.arange(3, 100, 6.0) for z in np.arange(3, 125, 6.0)]
    pts += [(118.0 + dx, 0.0, 120.0 + dz, 6.0, 1.0, "oak") for dx in (0, 2) for dz in (0, 2)]
    return pts


def test_short_budget_keeps_biggest_masses_not_a_sheet():
    pts = _woods()
    full = zone_far.tree_blobs(pts, zone_far.BLOB_CELLS[0])[0]
    cap = 3 * zone_far.BLOB_TRIS + 5
    _, (P, C), steps = zone_far.fit_far([], [], pts, cap)
    assert 0 < len(P) <= cap and len(P) == len(C)
    assert len(P) % zone_far.BLOB_TRIS == 0
    assert "blobs_cut" in steps                          # the build log reports the cut
    assert _radius(P).max() <= 48.5                      # no chunk-wide canopy sheet (was ~80 m)
    assert len(P) < len(full)
    # the corner grove is the smallest mass: it goes before any of the woods
    centres = P.reshape(-1, zone_far.BLOB_TRIS * 3, 3).mean(axis=1)
    assert not ((centres[:, 0] > 110) & (centres[:, 2] > 110)).any()


def test_enough_budget_draws_every_mass():
    pts = _woods()
    _, (P, _), steps = zone_far.fit_far([], [], pts, 10_000)
    assert "blobs_cut" not in steps
    assert len(P) == len(zone_far.tree_blobs(pts, zone_far.BLOB_CELLS[0])[0])


def test_l_shaped_pitched_range_keeps_its_roof_far():
    """An L-shaped slate range (not boxy, so _pitched gives up) gets inset hips up to its ridge, not a flat lid."""
    from shapely.geometry import Polygon
    L = Polygon([(0, 0), (60, 0), (60, 14), (14, 14), (14, 50), (0, 50)])
    m = zone_far._hipped_any(L, 0.0, 20.0, (0.6, 0.55, 0.5), (0.4, 0.4, 0.42))
    P, _, _ = m.arrays()
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    roof = n[:, 1] > 1e-6
    assert P[..., 1].max() == 20.0 and P[roof][..., 1].min() < 15.0        # slopes from the eave to the ridge
    sloped = roof & (np.abs(n[:, 1]) < 0.99 * np.linalg.norm(n, axis=1))
    assert sloped.sum() >= 8
    assert zone_far._hipped_any(Polygon([(0, 0), (60, 0), (60, 2), (0, 2)]), 0.0, 20.0, (1, 1, 1), (1, 1, 1)) is None
