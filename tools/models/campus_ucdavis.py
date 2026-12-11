"""UC Davis landmark models (`type: model` in tools/campuses/ucdavis.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  hall         the 1920s Mediterranean Revival halls on the Quad (George Hart Hall, 1928; Walker Hall): tan
               stucco under hipped red clay tile, a taller entrance pavilion with its own hipped roof and an
               arched doorway over a flight of steps.
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, box_windows, col, steps
from zone_common import Mesh, hexrgb


def hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#D9C39A")
    tile = col(params, "roof_colour", "#A35D45")
    trim = col(params, "trim_colour", "#EDE2CC")
    h = body_top - ground
    m = Mesh()
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 3.2)), tile, wall)
    pw = float(params.get("pavilion_w_m", 12.0))
    pd = float(params.get("pavilion_d_m", 8.0))
    ph = h + float(params.get("pavilion_up_m", 4.0))
    front = f.reach(0, -1)
    z = -front + pd / 2 - float(params.get("pavilion_out_m", 1.5))
    local = Mesh()
    prims.box(local, 0, z, pw, pd, 0.0, ph, wall)
    prims.box(local, 0, z, pw + 0.6, pd + 0.6, ph - 0.5, ph, trim)
    prims.frustum(local, 0, z, max(pw, pd) * 0.62, 0.0, ph, ph + 2.6, 4, tile, phase=math.pi / 4)
    box_windows(local, 0, z, pw, pd, h * 0.45, ph - 0.8, faces="n", bay=pw / 4, storey=3.6, w=1.3, h=1.9, margin=1.2)
    prims.panel_z(local, -1.6, 1.6, 0.6, 4.2, z - pd / 2 - 0.05, hexrgb("#4A3A2E"), arch=1.2)   # the doorway
    steps(local, 7.0, z - pd / 2, 3.0, 0.9, 4, trim)
    m.extend(f.place(local, ground))
    return m


MODELS = {"hall": hall}
