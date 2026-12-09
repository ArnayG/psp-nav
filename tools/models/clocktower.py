"""Stanford Clock Tower (original low-poly model, placed at the OSM amenity=clock support=tower node
by White Plaza): a slender open tower of four piers on a low plinth, a bell stage, a clock stage
with a white face on every side and a low pyramid cap. Local frame: base centre at (0,0,0)."""
import math

from zone_common import Mesh, hexrgb
from models.prims import box, frustum, panel_z

CONCRETE = hexrgb("#D8CDB8")
DARK = hexrgb("#3A3632")
FACE = hexrgb("#F2EEE4")
HAND = hexrgb("#2A2A2A")
ROOF = hexrgb("#B4684F")    # weathered terracotta, as zone_style stanford tile_roof
BRONZE = hexrgb("#7A5A34")

HEIGHT = 19.0
W = 3.2                 # tower width


def build():
    m = Mesh()
    box(m, 0, 0, W + 1.6, W + 1.6, -0.3, 0.5, CONCRETE * 0.92)                 # plinth
    p = 0.7
    for sx in (-1, 1):                                                          # four open piers
        for sz in (-1, 1):
            box(m, sx * (W / 2 - p / 2), sz * (W / 2 - p / 2), p, p, 0.5, 13.0, CONCRETE)
    for y in (5.0, 9.0):                                                        # tie beams
        box(m, 0, 0, W, W, y, y + 0.35, CONCRETE * 0.96, top=True)
    box(m, 0, 0, W - 1.6, W - 1.6, 10.0, 12.6, DARK, top=False)                # bell chamber core
    frustum(m, 0, 0, 0.7, 0.9, 10.6, 12.2, 6, BRONZE)                          # bell
    box(m, 0, 0, W + 0.3, W + 0.3, 13.0, 16.4, CONCRETE)                       # clock stage
    for k in range(4):
        f = Mesh()
        z = -(W + 0.3) / 2 - 0.05
        panel_z(f, -1.2, 1.2, 13.5, 15.9, z, FACE)
        panel_z(f, -0.06, 0.06, 14.7, 15.6, z - 0.03, HAND)                    # minute hand
        f.quad((-0.05, 14.7, z - 0.03), (0.6, 14.9, z - 0.03), (0.6, 15.0, z - 0.03), (-0.05, 14.8, z - 0.03), HAND, out=(0, 0, -1))
        m.extend(f.transformed(yaw_deg=90 * k))
    box(m, 0, 0, W + 0.8, W + 0.8, 16.4, 16.8, CONCRETE * 1.04)               # cornice
    frustum(m, 0, 0, (W + 0.8) / math.sqrt(2), 0.0, 16.8, HEIGHT, 4, ROOF, phase=math.pi / 4)
    return m
