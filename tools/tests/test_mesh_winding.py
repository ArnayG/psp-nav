"""Mesh.tri / Mesh.quad with out=: re-winding a triangle against `out` keeps every per-vertex colour on its
own vertex (it used to swap the positions only, so Hoover's floodlight washes, car contact shadows and the
striped sprinkler lawns had their gradients scrambled)."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zone_common import Mesh


def _colour_at(P, C, xyz):
    hit = np.all(np.isclose(P, xyz), axis=-1)
    return C[hit][0]


def test_rewound_triangle_keeps_vertex_colours():
    red, green, blue = np.eye(3)
    a, b, c = (0, 0, 0), (1, 0, 0), (0, 0, 1)       # winds downward: out=+y flips it
    m = Mesh()
    m.tri(a, b, c, np.array([red, green, blue]), out=(0, 1, 0))
    P, C, _ = m.arrays()
    n = np.cross(P[0, 1] - P[0, 0], P[0, 2] - P[0, 0])
    assert n[1] > 0                                   # re-wound to face +y
    for v, col in ((a, red), (b, green), (c, blue)):
        assert np.allclose(_colour_at(P[0], C[0], v), col)


def test_unflipped_and_uniform_triangles_are_unchanged():
    red, green, blue = np.eye(3)
    m = Mesh()
    m.tri((0, 0, 0), (0, 0, 1), (1, 0, 0), np.array([red, green, blue]), out=(0, 1, 0))   # already +y
    m.tri((0, 0, 0), (1, 0, 0), (0, 0, 1), red, out=(0, 1, 0))                             # flipped, one colour
    P, C, _ = m.arrays()
    assert np.allclose(C[0], [red, green, blue]) and np.allclose(P[0], [(0, 0, 0), (0, 0, 1), (1, 0, 0)])
    assert np.allclose(C[1], red)


def test_quad_corner_colours_follow_their_corners():
    lo, hi = np.full(3, 0.2), np.full(3, 0.8)
    corners = [(0, 0, 0), (2, 0, 0), (2, 0, 2), (0, 0, 2)]   # winds downward
    m = Mesh()
    m.quad(*corners, np.array([lo, lo, hi, hi]), out=(0, 1, 0))
    P, C, _ = m.arrays()
    for t in range(2):
        for k in range(3):
            assert np.allclose(C[t, k], hi if P[t, k, 2] > 1 else lo)   # z = 2 edge bright, z = 0 dark
