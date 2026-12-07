"""Night-only overlays for zone geometry. All colours are authored without sun shading."""
import hashlib
import math
import struct

import numpy as np

from zone_common import Mesh, hexrgb, pack_abgr, tri_normals

WINDOW_GLOW = hexrgb("#FFE1A1")
LAMP_GLOW = hexrgb("#FFF0BC")


def window_is_lit(centre):
    """Forty percent of panes on average, keyed by their zone-space centres."""
    key = struct.pack("<3i", *(round(float(v) * 100) for v in centre))
    return hashlib.blake2s(key, digest_size=1).digest()[0] < 102


def window_overlays(light, quads, colours, glass, spacing, pane_width):
    for q, c in zip(quads, colours):
        if c[2] is not glass:
            continue
        _glow_panes(light, q, spacing, pane_width)


def _glow_panes(light, q, spacing=None, pane_width=None):
    a, b, _, d = np.asarray(q)
    edge = b - a
    length = math.hypot(edge[0], edge[2])
    if length <= .12:
        return
    # Ribbons use the same pitch as individual bays, with unlit glass in between.
    count = max(1, round(length / spacing)) if spacing and length > pane_width + .05 else 1
    width = min(length / count - .10, (pane_width or length) - .06) / length
    normal = np.array([edge[2], 0, -edge[0]]) / length
    lift = .12 * normal + .04 * (d - a)
    height = .92 * (d - a)
    for i in range(count):
        centre = a + (i + .5) / count * edge
        if not window_is_lit(centre + .5 * (d - a)):
            continue
        left = centre - edge * (.5 * width) + lift
        right = centre + edge * (.5 * width) + lift
        light.quad(left, right, right + height, left + height, WINDOW_GLOW, out=normal)


def house_windows(mesh):
    light = Mesh()
    for pane in mesh.window_quads:
        _glow_panes(light, pane)
    return unlit(light)


def unlit(mesh):
    P, C, _ = mesh.arrays()
    return P, pack_abgr(C)


def lamp_overlay(triangles):
    normal = tri_normals(triangles)
    positions = triangles + .035 * normal[:, None, :]
    return positions, np.full((len(positions), 3), pack_abgr(LAMP_GLOW), dtype=np.uint32)
