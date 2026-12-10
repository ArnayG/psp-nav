"""University of Southern California landmark models (`type: model` in tools/campuses/usc.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only). University Park is
Italian Romanesque: red-orange brick with cast-stone trim under red clay tile.
  bovard   Bovard Administration Building / Auditorium (1921): a brick hall under a red tile hip with a square
           brick tower on the Trousdale front: round-arched belfry openings, cast-stone bands, a low tile
           pyramid cap (and its Trojan figures, too small to model), about 49 m.
  tile_hall  a Romanesque brick hall under a red tile hip with a round-arched ground-floor arcade (Doheny,
           Mudd Hall): the build of Caltech's Mediterranean halls with brick colours.
"""
from models import prims
from models.campus_caltech import mission
from models.campus_kit import GLASS, Frame, body_roof, box_windows, col, footprint_windows
from zone_common import Mesh, hexrgb


def bovard(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 270: the Trousdale Parkway front (west)
    brick = col(params, "wall_colour", "#9A4E3A")
    trim = col(params, "trim_colour", "#D9CBB0")
    tile = col(params, "roof_colour", "#A85A44")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 4.0)), tile, brick, shape="hipped")
    footprint_windows(zm, poly, ground + 1.2, body_top - 0.8, min_edge=6.0, bay=3.6, storey=(h - 2) / 3, w=1.4,
                      h=2.3, rows=3, colour=GLASS, arch=0.6, round_arch=True)
    m = Mesh()
    front = f.reach(0, -1)
    tw = float(params.get("tower_w_m", 10.0))
    top = float(params.get("tower_m", 49.0))
    tx, tb = params.get("tower_at_m", (0.0, None))
    tz = -front + tw / 2 if tb is None else float(tb)
    shaft = top - 5.0
    prims.box(m, tx, tz, tw, tw, 0, shaft, brick)
    for y in (h, shaft - 9.0):
        prims.box(m, tx, tz, tw + 0.5, tw + 0.5, y, y + 0.6, trim)
    box_windows(m, tx, tz, tw, tw, shaft - 8.0, shaft - 1.0, bay=2.6, storey=7.0, w=1.3, h=5.0, arch=0.7,
                round_arch=True, colour=hexrgb("#2E3236"))
    box_windows(m, tx, tz, tw, tw, h + 2.0, shaft - 11.0, bay=4.0, storey=6.0, w=1.0, h=2.0, colour=GLASS)
    prims.box(m, tx, tz, tw + 1.0, tw + 1.0, shaft, shaft + 0.6, trim)
    prims.frustum(m, tx, tz, (tw + 1.0) * 0.72, 0.0, shaft + 0.6, top, 4, tile, phase=0.785)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"bovard": bovard, "tile_hall": mission}
