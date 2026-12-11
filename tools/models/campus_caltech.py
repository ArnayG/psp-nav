"""Caltech landmark models (`type: model` in tools/campuses/caltech.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  beckman      Beckman Auditorium (Edward Durell Stone, 1964): a round white drum ringed by a colonnade of slim
               white columns under a wide flat overhang, a low white cone roof rising from the overhang's edge.
  mission      the Mediterranean / Spanish Colonial halls (Athenaeum, Dabney, Gates, Parsons-Gates): cream stucco
               under a red clay tile hip, deep round-arched loggia openings on the front, square-headed windows.
"""
import math

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, footprint_windows
from zone_common import Mesh, hexrgb


def beckman(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    white = col(params, "wall_colour", "#E9E6DE")
    h = body_top - ground
    r_out = min(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1))
    m = Mesh()
    core = r_out - float(params.get("colonnade_depth_m", 3.2))
    # the inner drum (the builder's body is the whole footprint; the drum face sits inside the columns)
    prims.frustum(m, 0, 0, core, core, 0, h - 1.4, 24, white * 0.93, cap=False)
    n = int(params.get("columns", 32))
    for k in range(n):
        a = 2 * math.pi * k / n
        prims.frustum(m, r_out * math.cos(a) * 0.97, r_out * math.sin(a) * 0.97, 0.35, 0.3, 0, h - 1.4, 6, white,
                      cap=False)
    prims.frustum(m, 0, 0, r_out + 0.6, r_out + 0.6, h - 1.4, h, 32, white * 1.03)         # the overhang ring
    # the roof: a low white cone from the overhang's edge (it hides the builder's flat body roof)
    prims.frustum(m, 0, 0, r_out + 0.6, 1.2, h + 0.05, h + float(params.get("dome_m", 5.0)), 32, white * 1.05)
    return f.place(m, ground)


def mission(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#DCCFB4")
    tile = col(params, "roof_colour", "#A85C46")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 3.5)), tile, wall, shape="hipped")
    storeys = int(params.get("storeys", 3))
    footprint_windows(zm, poly, ground + 1.0, body_top - 0.6, min_edge=6.0, bay=3.6, storey=(h - 1.6) / storeys,
                      w=float(params.get("window_w_m", 1.2)), h=float(params.get("window_h_m", 1.9)), rows=storeys,
                      colour=GLASS)
    m = Mesh()
    front = f.reach(0, -1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    arches = int(params.get("arches", 5))
    if arches:
        span = min(half * 1.6, arches * 3.6)
        step = span / arches
        zz = -front - 0.06
        for k in range(arches):        # dark round-arched loggia openings on the ground storey
            x = -span / 2 + step * (k + 0.5)
            w = step * 0.62
            prims.panel_z(m, x - w / 2, x + w / 2, 0.0, 2.8, zz, GLASS * 0.8, facing=-1)
            for t0, t1 in ((math.pi, math.pi * 2 / 3), (math.pi * 2 / 3, math.pi / 3), (math.pi / 3, 0.0)):
                m.tri((x, 2.8, zz), (x + w / 2 * math.cos(t0), 2.8 + w / 2 * math.sin(t0), zz),
                      (x + w / 2 * math.cos(t1), 2.8 + w / 2 * math.sin(t1), zz), GLASS * 0.8, out=(0, 0, -1))
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"beckman": beckman, "mission": mission}
