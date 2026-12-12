"""Tufts University landmark models (`type: model` in tools/campuses/tufts.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  cupola_hall  the Georgian Revival brick halls of the Hill (Carmichael Hall, 1954): the builder's brick body under
               a slate hipped roof that follows the footprint, a white cornice along its own outline, and a white
               wood belfry cupola with an octagonal lantern and dome on the central range (`cupola_at_m`, [x, z] in
               the Frame's local metres).
  eaton_hall   Eaton Hall (1908, Carnegie library, over the Green; ref 01): red brick on a pale stone ground storey
               under a stone cornice and low parapet, tall round-headed windows on the main floor and small ones
               above, and the plan's front bump as an all-stone pavilion: four Ionic columns in antis on the ground
               storey, entablature and pediment with an oculus, steps up to the door.
"""
import math

from models import prims
from models.campus_brown import _cupola
from models.campus_kit import Frame, body_roof, col, footprint_windows, outline_parapet, portico, steps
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


def eaton_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    white = col(params, "stone_colour", "#ECE8DE")
    glass = (0.16, 0.18, 0.22)
    h = body_top - ground
    gs = float(params.get("ground_storey_m", 3.8))
    px0, px1 = (float(v) for v in params.get("pavilion_x_m", (-7.0, 4.5)))   # the front bump, local metres
    ez = f.world_dir(0, 1)
    ex = f.world_dir(1, 0)

    def local(x, z):
        return (x - f.cx) * ex[0] + (z - f.cz) * ex[1], (x - f.cx) * ez[0] + (z - f.cz) * ez[1]
    zf = -f.reach(0, -1)                                              # the bump's face (the footprint's front)
    zm = Mesh()
    outline_parapet(zm, poly, ground, gs, white * 0.96, proud=0.08, inner=False)          # the stone ground storey
    outline_parapet(zm, poly, body_top - 1.0, 1.6, white, proud=0.3)                     # cornice and low parapet

    def on_pavilion(x, z, o):
        lx, lz = local(x, z)
        return px0 - 0.3 <= lx <= px1 + 0.3 and lz < zf + 2.0
    footprint_windows(zm, poly, ground + 0.9, ground + gs - 0.5, min_edge=6.0, skip=on_pavilion, bay=3.4,
                      storey=3.0, w=1.2, h=1.8, rows=1)
    footprint_windows(zm, poly, ground + gs + 0.9, ground + gs + 4.9, min_edge=6.0, skip=on_pavilion, bay=3.4,
                      storey=4.0, w=1.5, h=3.2, arch=0.75, round_arch=True, rows=1)
    if h - gs > 7.5:
        footprint_windows(zm, poly, body_top - 3.0, body_top - 1.2, min_edge=6.0, skip=on_pavilion, bay=3.4,
                          storey=1.8, w=1.2, h=1.3, rows=1)
    m = Mesh()
    pm = Mesh()
    pw = px1 - px0
    prims.box(pm, 0, zf + 0.6, pw + 0.4, 1.4, 0.0, h - 0.95, white)  # the pavilion's stone face over the brick
    for x in (-pw / 2, pw / 2):                                       # its corner pilasters
        prims.box(pm, x, zf - 0.15, 1.0, 0.5, gs, h - 1.0, white * 1.04)
    depth = float(params.get("portico_depth_m", 2.2))
    ent = max(1.2, (h - gs - 1.0) * 0.16)
    top = portico(pm, pw - 1.2, zf, depth, int(params.get("columns", 4)), h - gs - ent - 0.2, white, roof=white * 0.9,
                  pediment=True, y0=gs)
    rise = (pw - 1.2) * 0.13
    zo = zf - depth - 0.36
    yo, ro = top - rise * 0.55, min(0.5, rise * 0.28)                 # the pediment's oculus
    pts = prims.ngon(0, yo, ro, 10)
    for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
        pm.tri((0, yo, zo), (bx, by, zo), (ax, ay, zo), glass, out=(0, 0, -1))
    prims.panel_z(pm, -1.1, 1.1, 0.0, gs - 0.6, zf - 0.07, (0.30, 0.22, 0.16), arch=0.6)   # the door
    steps(pm, pw * 0.5, zf, 2.4, 0.9, 4, white * 0.92)
    m.extend(pm.transformed(tx=(px0 + px1) / 2))
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"cupola_hall": cupola_hall, "eaton_hall": eaton_hall}
