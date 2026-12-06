"""Community entrance props and pond fountains (original low-poly models; generic, no place data).

Local frame as models/house.py: metres, +y up, ground at y = 0, the FRONT faces local -z.

    pond_fountain(r)      aerator spray on a retention pond: a wide low skirt of spray + a taller central jet,
                          16 tris
    gate(width)           a gated-community gate across a road of the given width: two lantern pillars
                          (white board siding over a stone base, metal hip cap) with dark aluminium swing
                          leaves between them, 64 tris (local x = across the road)
    entry_sign(length)    the subdivision monument beside the entrance: a stone base, a dark horizontal
                          plank sign wall with a light letter band, and a lantern pillar at each end, 78 tris
                          (faces local -z, the approaching road)
"""
import numpy as np

from models.prims import box, frustum
from zone_common import Mesh, hexrgb

SPRAY = np.array([0.93, 0.95, 0.97])
SPRAY_HI = np.array([0.98, 0.99, 1.0])
STONE = hexrgb("#9C8466")
STONE_LIGHT = hexrgb("#B8A184")
BOARD = hexrgb("#ECEAE3")
CAP = hexrgb("#5C6166")           # weathered metal cap
LANTERN = hexrgb("#F2E3A6")
GATE_DARK = hexrgb("#3B3029")     # dark bronze / brown aluminium
PLANK = hexrgb("#5A4535")
LETTERS = hexrgb("#D9D4C6")


def pond_fountain(r=1.6):
    """Spray skirt (6-sided frustum without cap, open top) + a central jet (4-sided pyramid)."""
    m = Mesh()
    frustum(m, 0, 0, r, r * 0.35, 0.0, r * 0.9, 6, SPRAY, cap=False)
    frustum(m, 0, 0, r * 0.32, 0.0, r * 0.7, r * 2.6, 4, SPRAY_HI, cap=False)
    return m


def _pillar(m, x, z, h=2.3, w=0.7):
    """Lantern pillar: stone base, white board shaft, lantern box, metal pyramid cap (28 tris)."""
    box(m, x, z, w + 0.1, w + 0.1, 0.0, 0.75, STONE, top=False)
    box(m, x, z, w, w, 0.75, h, BOARD, top=False)
    box(m, x, z, w * 0.55, w * 0.55, h, h + 0.45, LANTERN, top=False)
    frustum(m, x, z, w * 0.62, 0.0, h + 0.45, h + 0.85, 4, CAP, phase=np.pi / 4, cap=False)


def gate(width=8.0):
    """Two pillars just outside the road edges and two swing leaves meeting in the middle."""
    m = Mesh()
    hw = width / 2 + 0.6
    _pillar(m, -hw, 0.0, h=2.4, w=0.8)
    _pillar(m, hw, 0.0, h=2.4, w=0.8)
    # leaves: a 1.6 m high frame with a slight arch, two-sided thin panels (they read as railings from afar)
    for sx in (-1, 1):
        a, b = sx * (hw - 0.45), sx * 0.05
        lo, hi_out, hi_in = 0.15, 1.55, 1.85
        m.quad((a, lo, 0.0), (b, lo, 0.0), (b, hi_in, 0.0), (a, hi_out, 0.0), GATE_DARK, out=(0, 0, -1), two_sided=True)
        # top rail, a little proud so the arch reads against the sky
        m.quad((a, hi_out, -0.03), (b, hi_in, -0.03), (b, hi_in + 0.08, -0.03), (a, hi_out + 0.08, -0.03), GATE_DARK * 0.8,
               out=(0, 0, -1), two_sided=True)
    return m


def entry_sign(length=9.0):
    """Monument wall (local x along the wall, face towards -z)."""
    m = Mesh()
    L = float(length)
    box(m, 0.0, 0.0, L, 0.8, 0.0, 0.7, STONE)                                   # stone base
    box(m, 0.0, 0.05, L - 1.6, 0.35, 0.7, 1.9, PLANK, top_col=PLANK * 0.85)     # plank sign wall
    # letter band: a light strip proud of the planks (one quad)
    m.quad((-L * 0.36, 1.05, -0.14), (L * 0.36, 1.05, -0.14), (L * 0.36, 1.45, -0.14), (-L * 0.36, 1.45, -0.14),
           LETTERS, out=(0, 0, -1))
    _pillar(m, -L / 2 + 0.4, 0.0, h=2.2, w=0.75)
    _pillar(m, L / 2 - 0.4, 0.0, h=2.2, w=0.75)
    return m
