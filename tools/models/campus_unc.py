"""UNC Chapel Hill landmark models (`type: model` in tools/campuses/unc.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  old_well     the Old Well (1897): a small white classical rotunda, eight columns round the well under a
               low dome, after the Temple of Love at Versailles.
  bell_tower   the Morehead-Patterson Bell Tower (1931): a slender square red-brick campanile with limestone
               quoins, an open limestone belfry with columns and a white stepped cap with a short finial, 52 m.
  south        South Building (1814): Georgian red brick, three storeys, hipped slate and a white belfry cupola
               (the build of Brown's University Hall, tools/models/campus_brown.py).
"""
import math

from models import prims
from models.campus_brown import university_hall
from models.campus_kit import Frame, col
from zone_common import Mesh, hexrgb


def old_well(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    white = col(params, "wall_colour", "#ECE9E1")
    r = min(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1)) * 0.92
    h = float(params.get("column_m", 4.2))
    m = Mesh()
    prims.frustum(m, 0, 0, r + 0.5, r + 0.5, -0.3, 0.45, 16, white * 0.95)               # the round platform
    for k in range(8):
        a = 2 * math.pi * k / 8
        prims.frustum(m, r * math.cos(a), r * math.sin(a), 0.22, 0.19, 0.45, 0.45 + h, 6, white, cap=False)
    prims.frustum(m, 0, 0, r + 0.35, r + 0.35, 0.45 + h, 1.25 + h, 16, white)            # the entablature ring
    prims.dome(m, 0, 0, r + 0.2, 1.25 + h, r * 0.6, 12, 3, white * 1.03)
    prims.frustum(m, 0, 0, 0.35, 0.0, 1.25 + h + r * 0.6, 1.25 + h + r * 0.6 + 1.0, 6, white)
    prims.frustum(m, 0, 0, 0.75, 0.75, 0.45, 1.3, 10, hexrgb("#8A8E8F"))                  # the fountain basin
    return f.place(m, ground)


def bell_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#8E4E3C")
    lime = col(params, "trim_colour", "#E2DCCD")
    h = body_top - ground                         # the brick shaft
    w = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1))
    top = float(params.get("tower_m", 52.0))
    m = Mesh()
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (w / 2 - 0.3), sz * (w / 2 - 0.3), 0.8, 0.8, 0, h, lime)
    b1 = h + (top - h) * 0.45
    prims.box(m, 0, 0, w + 0.5, w + 0.5, h, h + 0.8, lime)
    prims.box(m, 0, 0, w - 1.4, w - 1.4, h + 0.8, b1, hexrgb("#2E3236"))
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, sx * (w / 2 - 0.5), sz * (w / 2 - 0.5), 0.45, 0.4, h + 0.8, b1, 8, lime, cap=False)
    prims.box(m, 0, 0, w + 0.4, w + 0.4, b1, b1 + 1.2, lime)
    s = w
    y = b1 + 1.2
    for k in range(3):                            # the stepped white cap
        s *= 0.72
        prims.box(m, 0, 0, s, s, y, y + 1.8, lime)
        y += 1.8
    prims.frustum(m, 0, 0, s * 0.45, 0.0, y, max(top, y + 2.0), 8, lime)
    return f.place(m, ground)


MODELS = {"old_well": old_well, "bell_tower": bell_tower, "south": university_hall}
