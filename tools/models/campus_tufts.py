"""Tufts University landmark models (`type: model` in tools/campuses/tufts.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  cupola_hall  the Georgian Revival brick halls of the Hill (Carmichael Hall, 1954): the builder's brick body under
               a slate hipped roof that follows the footprint, a white cornice along its own outline, and a white
               wood belfry cupola with an octagonal lantern and dome on the central range (`cupola_at_m`, [x, z] in
               the Frame's local metres).
"""
from models import prims
from models.campus_brown import _cupola
from models.campus_kit import Frame, body_roof, col, outline_parapet
from zone_common import Mesh


def cupola_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#8C4636")
    slate = col(params, "roof_colour", "#4A4D52")
    white = col(params, "trim_colour", "#F1EFE8")
    dome = col(params, "dome_colour", "#C9CCCF")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 4.0))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape=params.get("roof_shape", "hipped"))
    outline_parapet(zm, poly, body_top - 0.5, 0.5, white, inner=False, proud=0.05)      # the white cornice
    m = Mesh()
    cx, cz = (float(v) for v in params.get("cupola_at_m", (0.0, 0.0)))
    w = float(params.get("cupola_w_m", 3.6))
    y0 = h + rise * 0.85
    prims.box(m, cx, cz, w + 0.6, w + 0.6, h + rise * 0.45, y0, white * 0.97)        # its plinth out of the roof
    _cupola(m, cx, cz, w, y0, white, dome)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"cupola_hall": cupola_hall}
