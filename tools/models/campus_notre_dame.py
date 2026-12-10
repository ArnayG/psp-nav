"""University of Notre Dame landmark models (`type: model` in tools/campuses/notre-dame.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only). The old campus is
cream "Notre Dame brick" (St. Joseph's Lake clay) under blue-grey slate.
  main_building  the Main Building (1879): a cross-plan Second Empire hall with steep slate mansard roofs and, over
                 the crossing, a square base, a windowed drum and the gilded dome with a lantern and the statue of
                 Mary, about 57 m (187 ft).
  basilica       the Basilica of the Sacred Heart (1888): a French Gothic Revival nave under a steep slate gable
                 and the front tower with an octagonal belfry and a tall slate spire, about 70 m (230 ft).
"""
from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, drum_dome, footprint_windows
from zone_common import Mesh, hexrgb

GOLD = "#C9A24A"


def main_building(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                           # front_deg 180: the south front on the Main Quad
    brick = col(params, "wall_colour", "#CDB98F")
    slate = col(params, "roof_colour", "#5A6470")
    gold = col(params, "dome_colour", GOLD)
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 6.0)), slate, brick, shape="hipped")
    storeys = int(params.get("storeys", 5))
    footprint_windows(zm, poly, ground + 1.4, body_top - 0.6, min_edge=5.0, bay=3.0, storey=(h - 2) / storeys,
                      w=1.1, h=2.2, rows=storeys, colour=GLASS, arch=0.45, round_arch=True)
    m = Mesh()
    bw = float(params.get("rotunda_w_m", 16.0))
    base_top = h + float(params.get("base_m", 9.0))
    prims.box(m, 0, 0, bw, bw, 0, base_top, brick)
    for sx in (-1, 1):                                # corner pavilions of the base, slate caps
        for sz in (-1, 1):
            prims.box(m, sx * (bw / 2 - 1.2), sz * (bw / 2 - 1.2), 2.6, 2.6, base_top - 0.5, base_top + 2.0, brick)
    r = bw * 0.42
    top = drum_dome(m, 0, 0, r, base_top, float(params.get("drum_m", 8.0)), float(params.get("dome_m", 11.0)),
                    brick, gold, n=16, lantern=0.22, lantern_col=gold)
    prims.frustum(m, 0, 0, 0.45, 0.35, top, top + 4.5, 6, gold)                     # the statue of Mary
    # drum windows
    for k in range(8):
        mm = Mesh()
        prims.panel_z(mm, -0.8, 0.8, base_top + 2.0, base_top + 5.6, -r - 0.05, GLASS, facing=-1, arch=0.7)
        m.extend(mm.transformed(yaw_deg=45 * k))
    out = f.place(m, ground)
    out.extend(zm)
    return out


def basilica(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                           # front_deg 180: the tower front faces south
    brick = col(params, "wall_colour", "#CDB98F")
    slate = col(params, "roof_colour", "#56606B")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    half = float(params.get("nave_half_m", 11.0))
    tw = float(params.get("tower_w_m", 9.0))
    top = float(params.get("tower_m", 70.0))
    m = Mesh()
    tz = -front + tw / 2
    prims.gable(m, -half, half, tz + tw / 2 - 0.3, back - 0.5, h, h + float(params.get("roof_rise_m", 10.0)), brick,
                slate, ridge_axis="z")
    t0, t1 = params.get("transept_m", (back * 0.25, back * 0.65))
    th = float(params.get("transept_half_m", 17.0))
    prims.gable(m, -th, th, t0, t1, h, h + float(params.get("roof_rise_m", 10.0)) * 0.95, brick, slate,
                ridge_axis="x")
    sq_top = top * 0.45                               # the square tower, an octagonal belfry, the spire
    prims.box(m, 0, tz, tw, tw, 0, sq_top, brick)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, sx * tw / 2, tz + sz * tw / 2, 0.9, 0.0, sq_top - 1.0, sq_top + 4.0, 4, brick * 1.04)
    oct_top = top * 0.6
    prims.frustum(m, 0, tz, tw * 0.48, tw * 0.46, sq_top, oct_top, 8, brick, cap=False)
    for k in range(8):
        mm = Mesh()
        prims.panel_z(mm, -0.9, 0.9, sq_top + 2.0, oct_top - 2.5, -tw * 0.47 - 0.05, GLASS, facing=-1, arch=1.0)
        m.extend(mm.transformed(yaw_deg=45 * k, tz=tz))
    prims.frustum(m, 0, tz, tw * 0.5, 0.0, oct_top, top, 8, slate)
    prims.frustum(m, 0, tz, 0.12, 0.0, top, top + 2.5, 4, hexrgb(GOLD))              # the cross
    prims.panel_z(m, -2.2, 2.2, 0.0, 6.5, -front - 0.08, hexrgb("#4A3A2C"), facing=-1, arch=2.6)   # portal
    zm = Mesh()
    footprint_windows(zm, poly, ground + 3.0, body_top - 1.5, min_edge=5.0, bay=5.0, storey=30.0, w=1.8, h=7.0,
                      arch=1.4, rows=1, colour=GLASS)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"main_building": main_building, "basilica": basilica}
