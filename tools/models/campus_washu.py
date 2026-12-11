"""Washington University in St. Louis (Danforth) landmark models (`type: model` in tools/campuses/washu.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  brookings  Brookings Hall (Cope & Stewardson, 1900): a Collegiate Gothic range in pink-red Missouri granite
             with limestone trim under steep slate, and at its centre the gatehouse over the archway to the
             Quadrangle: a broad tower block flanked by two tall octagonal turrets with battlements.
"""
import math

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, footprint_windows
from models.campus_duke import _turret_top
from zone_common import Mesh, hexrgb


def brookings(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 90: the east front to the Hilltop lawn
    wall = col(params, "wall_colour", "#9C7F6C")
    lime = col(params, "trim_colour", "#C9BFA8")
    slate = col(params, "roof_colour", "#4F5559")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 8.0)), slate, wall, shape="gabled")
    footprint_windows(zm, poly, ground + 1.2, body_top - 0.8, min_edge=5.0, bay=3.4, storey=(h - 2) / 4, w=1.6,
                      h=2.2, rows=4, colour=GLASS)
    m = Mesh()
    front, back = f.reach(0, -1), f.reach(0, 1)
    gw = float(params.get("gate_w_m", 16.0))
    gd = front + back
    top = float(params.get("tower_m", 30.0))
    prims.box(m, 0, (back - front) / 2, gw, gd + 1.0, 0, top - 2.0, wall)
    _turret_top(m, 0, (back - front) / 2, gw, gd + 1.0, top - 2.0, wall, parapet=1.6, turret_r=1.0, turret_h=1.5,
                pin_h=1.5, merlons=True, sides=6)
    tr = float(params.get("turret_r_m", 2.2))
    for sx in (-1, 1):                            # the two octagonal turrets either side of the arch
        for facing, z in ((-1, -front - 1.2), (1, back + 1.2)):
            x = sx * (gw / 2 - 1.6)
            prims.frustum(m, x, z, tr, tr, 0, top + 2.6, 8, wall * 1.02, cap=False)
            # corbelled, battlemented cap in the limestone trim, wider than the shaft (ref 02)
            prims.frustum(m, x, z, tr, tr * 1.25, top + 2.6, top + 3.4, 8, lime, cap=False)
            prims.frustum(m, x, z, tr * 1.25, tr * 1.25, top + 3.4, top + 4.8, 8, wall * 1.04, cap_col=lime)
            for k in range(4):                    # four merlons round the cap
                a = k * 1.5708 + 0.3927
                prims.box(m, x + tr * 1.05 * math.cos(a), z + tr * 1.05 * math.sin(a), 0.9, 0.9, top + 4.8, top + 5.7,
                          lime)
    for facing, z in ((-1, -front - 0.55), (1, back + 0.55)):
        prims.panel_z(m, -3.0, 3.0, 0.0, 5.0, z, hexrgb("#2A2826"), facing=facing, arch=2.6)      # the archway
        prims.panel_z(m, -3.8, 3.8, 0.0, 5.8, z - facing * 0.03, lime, facing=facing, arch=3.2)
        prims.panel_z(m, -3.5, 3.5, top - 12, top - 5, z, GLASS, facing=facing, arch=1.6)          # oriel above
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"brookings": brookings}
