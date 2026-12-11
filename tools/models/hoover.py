"""Hoover Tower (original low-poly model): ~87 m sandstone shaft with setbacks, an open belfry high under
the crown (the carillon / observation level), corner pinnacles and a red-orange dome. Local frame: base centre at (0,0,0), faces
aligned with the local axes."""
import math

import numpy as np

from zone_common import Mesh, hexrgb
from models.prims import box, dome, frustum, panel_z

STONE = hexrgb("#DCC7A4")
STONE_LIGHT = hexrgb("#E8D8BA")
INSET = hexrgb("#6E604E")
OPENING = hexrgb("#2E2A26")
DOME = hexrgb("#C06848")

HEIGHT = 87.0
SHAFT = 17.0
SHAFT_TOP = 64.5       # top of the shaft cornice: the walkable ledge around the belfry (collider top)
BELFRY_TOP = 75.0      # the open carillon / observation level sits high, just under the crown (the real
                       # observation deck is at about 76 m of the 87 m)


def _face_details(shaft, belfry):
    """Details for the -z face; rotated onto all four faces."""
    m = Mesh()
    zf = -shaft / 2 - 0.15
    for k in (-1, 0, 1):                       # recessed vertical window channels on the shaft
        x = k * shaft * 0.26
        panel_z(m, x - 0.7, x + 0.7, 15.0, SHAFT_TOP - 5.0, zf, INSET)
    return m


def _belfry(m, b, y0, y1):
    """Open belfry: a dark inner core behind four corner piers and two slim piers per face, with an
    arch-head band, so the three tall bays on each side read as real openings."""
    core = b - 3.4
    box(m, 0, 0, core, core, y0, y1, OPENING, top=False)
    spring, head = y1 - 4.2, y1 - 2.6
    for sx in (-1, 1):
        for sz in (-1, 1):
            box(m, sx * (b / 2 - 1.2), sz * (b / 2 - 1.2), 2.4, 2.4, y0, y1, STONE)
    bay = (b - 2 * 2.4 - 2 * 1.0) / 3
    for k in range(4):                          # per face, built on the -z face then rotated
        f = Mesh()
        zf = -b / 2
        for x in (-bay / 2 - 0.5, bay / 2 + 0.5):
            box(f, x, zf + 0.8, 1.0, 1.6, y0, head, STONE)
        box(f, 0, zf + 0.8, b - 4.8, 1.6, head, y1, STONE, top=False)          # arch-head band
        for xa, xb in ((-b / 2 + 2.4, -bay / 2 - 1.0), (-bay / 2, bay / 2), (bay / 2 + 1.0, b / 2 - 2.4)):
            h = (xb - xa) * 0.42
            f.tri((xa, spring, zf - 0.02), (xa, head, zf - 0.02), (xa + h, head, zf - 0.02), STONE_LIGHT, out=(0, 0, -1))
            f.tri((xb, spring, zf - 0.02), (xb - h, head, zf - 0.02), (xb, head, zf - 0.02), STONE_LIGHT, out=(0, 0, -1))
        m.extend(f.transformed(yaw_deg=90 * k))
    box(m, 0, 0, b + 0.6, b + 0.6, y0, y0 + 1.1, STONE_LIGHT)                  # balustrade


def build():
    m = Mesh()
    s, b = SHAFT, 14.5
    box(m, 0, 0, s, s, 0.0, SHAFT_TOP - 1.5, STONE)                          # main shaft
    box(m, 0, 0, s + 1.2, s + 1.2, SHAFT_TOP - 1.5, SHAFT_TOP, STONE_LIGHT)    # cornice (ledge)
    _belfry(m, b, SHAFT_TOP, BELFRY_TOP)
    yc = BELFRY_TOP + 1.1
    box(m, 0, 0, b + 1.4, b + 1.4, BELFRY_TOP, yc, STONE_LIGHT)               # upper cornice
    for sx in (-1, 1):                                                         # corner pinnacles
        for sz in (-1, 1):
            cx, cz = sx * (b / 2 - 0.2), sz * (b / 2 - 0.2)
            box(m, cx, cz, 1.4, 1.4, yc, yc + 1.8, STONE_LIGHT)
            frustum(m, cx, cz, 0.8, 0.0, yc + 1.8, yc + 3.0, 4, DOME)
    frustum(m, 0, 0, 5.4, 5.4, yc, yc + 2.5, 8, STONE, cap=False)              # drum
    frustum(m, 0, 0, 5.9, 5.9, yc + 2.5, yc + 3.0, 8, STONE_LIGHT, cap=False)
    dome(m, 0, 0, 5.9, yc + 3.0, 5.6, 8, 3, DOME)
    frustum(m, 0, 0, 0.8, 0.8, yc + 8.5, yc + 9.4, 6, STONE_LIGHT)            # lantern
    frustum(m, 0, 0, 0.9, 0.0, yc + 9.4, HEIGHT, 6, DOME)                      # finial cap
    face = _face_details(s, b)
    for k in range(4):
        m.extend(face.transformed(yaw_deg=90 * k))
    return m


def floodlights(half=SHAFT / 2 + .09, y0=12.0, y1=57.0):
    """Four warm uplight washes on the shaft, below the observation deck: on planes `half` from the axis (just
    off the faces), from y0 up to y1 above the base. The defaults fit this model; shaft_fit() fits a dataset tower."""
    front = Mesh()
    z = -half
    w = 7.8 * half / (SHAFT / 2 + .09)
    base = hexrgb("#4A3720")         # light reaching the top of the wash
    rim = hexrgb("#000000")          # outer foot corners add nothing: the additive wash fades into the wall
    hot = hexrgb("#C8955C")
    front.tri((-w, y0, z), (0, y0, z), (0, y1, z), (rim, hot, base), out=(0, 0, -1))
    front.tri((0, y0, z), (w, y0, z), (0, y1, z), (hot, rim, base), out=(0, 0, -1))
    light = Mesh()
    for side in range(4):
        light.extend(front.transformed(yaw_deg=90 * side))
    return light


def shaft_fit(P, cx, cz, ground_y, lift=0.12):
    """Floodlight placement on another tower mesh (the Open Campus Map dataset tower): -> (cx, cz, yaw_deg, half,
    y0) with the shaft's centre and yaw from its upper shaft (40-58 m), `half` just off its outermost wall relief
    (30-57 m) and y0 the lowest height whose walls fit inside that (the wider plinth below would bury the foot).
    P: (n, 3, 3) triangles in zone coordinates; (cx, cz) a point inside the shaft."""
    from shapely.geometry import MultiPoint
    P = np.asarray(P, np.float64).reshape(-1, 3, 3)
    V = P.reshape(-1, 3)
    y = V[:, 1] - ground_y
    sel = (y > 40) & (y < 58) & (np.hypot(V[:, 0] - cx, V[:, 2] - cz) < 16)
    if sel.sum() < 8:
        return None
    r = MultiPoint(V[sel][:, [0, 2]]).minimum_rotated_rectangle
    co = list(r.exterior.coords)
    e = np.subtract(co[1], co[0])
    yaw = math.degrees(math.atan2(e[0], -e[1])) % 90.0
    cx, cz = r.centroid.x, r.centroid.y
    th = math.radians(yaw)
    cen = P.mean(axis=1)
    d = cen[:, [0, 2]] - (cx, cz)
    lx, lz = d[:, 0] * math.cos(th) + d[:, 1] * math.sin(th), -d[:, 0] * math.sin(th) + d[:, 1] * math.cos(th)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    wall = np.abs(n[:, 1]) < 0.3 * (np.linalg.norm(n, axis=1) + 1e-12)
    out = np.maximum(np.abs(lx), np.abs(lz))
    hy = cen[:, 1] - ground_y
    upper = wall & (hy > 30) & (hy < 57) & (out < 12)
    if not upper.any():
        return None
    half = float(np.percentile(out[upper], 99)) + lift
    ylo, yhi = P[..., 1].min(axis=1) - ground_y, P[..., 1].max(axis=1) - ground_y
    y0 = 12.0
    for h in range(12, 40):          # walls (by their height span) standing proud of the wash plane bury its foot
        band = wall & (ylo < h + 1) & (yhi > h) & (out < 12)
        if band.any() and np.percentile(out[band], 90) > half:
            y0 = h + 1.0
    return cx, cz, yaw, half, min(y0, 40.0)

