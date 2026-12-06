"""Hoover Tower (original low-poly model): ~87 m sandstone shaft with setbacks, a belfry with dark
openings, corner pinnacles and a red-orange dome. Local frame: base centre at (0,0,0), faces
aligned with the local axes."""
from zone_common import Mesh, hexrgb
from models.prims import box, dome, frustum, panel_z

STONE = hexrgb("#DCC7A4")
STONE_LIGHT = hexrgb("#E8D8BA")
INSET = hexrgb("#6E604E")
OPENING = hexrgb("#2E2A26")
DOME = hexrgb("#C8643C")

HEIGHT = 87.0
SHAFT = 17.0
SHAFT_TOP = 59.0       # top of the shaft cornice: the walkable ledge around the belfry (collider top)


def _face_details(shaft, belfry):
    """Details for the -z face; rotated onto all four faces."""
    m = Mesh()
    zf = -shaft / 2 - 0.15
    for k in (-1, 0, 1):                       # vertical window strips on the shaft
        x = k * shaft * 0.26
        panel_z(m, x - 0.7, x + 0.7, 15.0, 54.0, zf, INSET)
    zb = -belfry / 2 - 0.15
    for k in (-1, 0, 1):                       # tall arched belfry openings
        x = k * belfry * 0.27
        panel_z(m, x - 1.25, x + 1.25, 61.5, 69.0, zb, OPENING, arch=1.3)
    return m


def build():
    m = Mesh()
    s, b = SHAFT, 14.5
    box(m, 0, 0, s, s, 0.0, 57.5, STONE)                       # main shaft
    box(m, 0, 0, s + 1.2, s + 1.2, 57.5, 59.0, STONE_LIGHT)    # cornice
    box(m, 0, 0, b, b, 59.0, 71.5, STONE)                      # belfry
    box(m, 0, 0, b + 1.4, b + 1.4, 71.5, 72.8, STONE_LIGHT)    # upper cornice
    for sx in (-1, 1):                                         # corner pinnacles
        for sz in (-1, 1):
            cx, cz = sx * (b / 2 - 0.2), sz * (b / 2 - 0.2)
            box(m, cx, cz, 1.6, 1.6, 72.8, 75.2, STONE_LIGHT)
            frustum(m, cx, cz, 0.9, 0.0, 75.2, 76.6, 4, DOME)
    frustum(m, 0, 0, 5.4, 5.4, 72.8, 76.4, 8, STONE, cap=False)  # drum
    frustum(m, 0, 0, 5.9, 5.9, 76.4, 77.0, 8, STONE_LIGHT, cap=False)
    dome(m, 0, 0, 5.9, 77.0, 7.0, 8, 3, DOME)
    frustum(m, 0, 0, 0.9, 0.9, 84.0, 85.6, 6, STONE_LIGHT)       # lantern
    frustum(m, 0, 0, 1.0, 0.0, 85.6, HEIGHT, 6, DOME)            # finial cap
    face = _face_details(s, b)
    for k in range(4):
        m.extend(face.transformed(yaw_deg=90 * k))
    return m
