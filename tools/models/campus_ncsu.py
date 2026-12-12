"""NC State landmark models (`type: model` in tools/campuses/ncsu.yaml).

Our own low-poly geometry from public facts and Commons photos (reference only; NC has no public 3DEP point
cloud, so heights are from public descriptions).
  belltower  The Memorial Belltower (1921-49): a 35 m tapering shaft of grey granite on a low terrace, slit
             windows up the faces, a carved band under the belfry, three tall round-arched openings a side and a
             flat cornice with corner blocks.
  holladay   Holladay Hall (1889, the first building): a three-storey red-brick centre block under a hipped slate
             roof with dormered end pavilions and four tall chimneys, a projecting entrance bay round a deep brick
             arch, and lower flat-roofed wings either side.
  reynolds   Reynolds Coliseum (1949): the brick arena's Art Deco limestone front, fluted pilasters between three
             tall windows, a flat parapet and the entrance canopy on posts.
"""
from shapely.geometry import Polygon

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, footprint_windows, outline_parapet
from zone_common import Mesh, hexrgb

DARK = hexrgb("#2C3034")
DOOR = hexrgb("#E4E0D6")


def _band(f, poly, x0, x1):
    """The part of the footprint between local x0..x1 (across the front), as a zone-coords polygon."""
    ring = [f.to_world(x, z) for x, z in ((x0, -200), (x1, -200), (x1, 200), (x0, 200))]
    return poly.intersection(Polygon(ring))


def belltower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    granite = col(params, "wall_colour", "#B9B5AB")
    top = float(params.get("tower_m", 35.0))
    w0, w1 = float(params.get("base_w_m", 7.2)), float(params.get("top_w_m", 5.6))
    bel = float(params.get("belfry_m", 8.5))
    y0 = body_top - ground
    yb = top - bel
    m = Mesh()
    prims.frustum(m, 0, 0, w0 * 0.7071, w1 * 0.7071, y0, yb, 4, granite, phase=0.7854, cap=False)  # the shaft
    for face in range(4):
        fm = Mesh()
        for y in (yb * 0.32, yb * 0.6):           # slit windows up the face
            t = (y - y0) / max(yb - y0, 1)
            z = -(w0 + (w1 - w0) * t) / 2 - 0.03
            prims.panel_z(fm, -0.3, 0.3, y, y + 1.6, z, DARK, facing=-1)
        for x in (-w1 * 0.22, w1 * 0.22):         # the shallow fluting either side of the slits
            prims.box(fm, x, -(w0 + w1) / 4 + 0.05, 0.25, 0.3, y0 + 2.0, yb - 0.6, granite * 0.94)
        z = -w1 / 2 - 0.2
        prims.panel_z(fm, -w1 / 2, w1 / 2, yb + 0.4, yb + 2.6, z - 0.02, granite * 0.88, facing=-1)  # carved band
        for k in (-1, 0, 1):                      # three tall round-arched openings
            x = k * w1 * 0.26
            prims.panel_z(fm, x - 0.45, x + 0.45, yb + 3.2, top - 1.8, z - 0.03, DARK, facing=-1, arch=0.45)
        m.extend(fm.transformed(yaw_deg=90 * face))
    prims.box(m, 0, 0, w1 + 0.4, w1 + 0.4, yb, top - 1.2, granite)                          # the belfry stage
    prims.box(m, 0, 0, w1 + 0.8, w1 + 0.8, top - 1.2, top - 0.6, granite * 1.04)            # the cornice
    for sx in (-1, 1):                            # corner blocks on the parapet
        for sz in (-1, 1):
            prims.box(m, sx * (w1 / 2 - 0.2), sz * (w1 / 2 - 0.2), 1.2, 1.2, top - 0.6, top + 0.6, granite)
    prims.box(m, 0, 0, w1, w1, top - 0.6, top, granite * 0.97)
    return f.place(m, ground)


def holladay(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the arched entrance face
    brick = col(params, "wall_colour", "#94503C")
    slate = col(params, "roof_colour", "#4C5156")
    trim = col(params, "trim_colour", "#E6E1D6")
    h = body_top - ground                         # the wings
    ch = float(params.get("centre_m", 13.5))
    cw = float(params.get("centre_w_m", 28.0))
    rise = float(params.get("roof_rise_m", 3.6))
    centre = _band(f, poly, -cw / 2, cw / 2)
    wings = poly.difference(centre)
    zm = Mesh()
    yc = ground + ch
    m = Mesh()
    front, back = f.reach(0, -1), f.reach(0, 1)
    outline_parapet(zm, centre, body_top - 0.05, ch - h + 0.05, brick * 0.96, proud=0.02, inner=False)  # raised centre
    footprint_windows(zm, wings, ground + 1.2, body_top - 0.8, min_edge=6.0, bay=3.6, storey=(h - 2.0) / 2,
                      w=1.3, h=2.2, rows=2, colour=GLASS, proud=0.06, round_arch=True, arch=0.65)
    outline_parapet(zm, wings, body_top - 0.1, 0.7, brick * 0.9)                              # the wings' parapet
    footprint_windows(zm, centre, ground + 1.2, yc - 0.8, min_edge=6.0, bay=3.4, storey=(ch - 2.0) / 3,
                      w=1.2, h=2.2, rows=3, colour=GLASS, proud=0.08, round_arch=True, arch=0.6)
    outline_parapet(zm, centre, yc - 0.5, 0.5, trim, proud=0.06, inner=False)                 # the white cornice
    body_roof(zm, centre, yc, rise, slate, brick, shape="hipped")
    for sx in (-1, 1):                            # dormered end pavilions and the tall chimneys
        for z, facing in ((-front, -1), (back, 1)):
            prims.box(m, sx * (cw / 2 - 2.6), z - facing * 2.4, 3.2, 3.0, ch, ch + 2.6, slate)
            prims.panel_z(m, sx * (cw / 2 - 2.6) - 0.6, sx * (cw / 2 - 2.6) + 0.6, ch + 0.6, ch + 2.0,
                          z - facing * 0.88, trim, facing=facing)
        for zz in (-front * 0.4, back * 0.4):
            prims.box(m, sx * (cw / 2 - 0.9), zz, 1.6, 1.0, ch, ch + rise + 2.2, brick * 0.95)
    bw = float(params.get("bay_w_m", 8.0))        # the entrance bay: brick piers either side of a deep arch
    for z, facing in ((-front, -1), (back, 1)):
        for sx in (-1, 1):
            prims.box(m, sx * bw / 2, z + facing * 0.3, 1.2, 0.6, 0, ch + 0.4, brick * 1.06)
        zz = z + facing * 0.08                    # on the centre block's own wall
        prims.panel_z(m, -2.6, 2.6, 0.0, 4.4, zz, brick * 0.78, facing=facing, arch=2.6)     # the brick arch ring
        prims.panel_z(m, -2.1, 2.1, 0.0, 4.0, zz + facing * 0.03, DARK, facing=facing, arch=2.1)
        prims.panel_z(m, -0.9, 0.9, 0.0, 2.6, zz + facing * 0.06, DOOR, facing=facing)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def reynolds(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the limestone entrance front
    lime = col(params, "stone_colour", "#D2CCBF")
    h = body_top - ground
    front = f.reach(0, -1)
    w = min(float(params.get("front_w_m", 40.0)), 2 * min(f.reach(1, 0), f.reach(-1, 0)))
    m = Mesh()
    zf = -front
    g = float(params.get("front_ground_m", 0.0))  # the street in front stands above the footprint's lowest ground
    prims.box(m, 0, zf + 0.6, w, 1.6, 0, h + 1.4, lime)                                      # the limestone front
    for k in range(4):                            # fluted pilasters with stepped finials
        x = -w * 0.3 + k * w * 0.2
        prims.box(m, x, zf - 0.1, w * 0.07, 0.6, 0, h + 1.4, lime * 1.05)
        prims.box(m, x, zf - 0.2, w * 0.03, 0.4, h - 3.0, h - 0.4, lime * 0.9)
    for k in range(3):                            # three tall windows
        x = -w * 0.2 + k * w * 0.2
        prims.panel_z(m, x - w * 0.045, x + w * 0.045, g + 6.4, h - 3.4, zf - 0.22, GLASS, facing=-1)
    cw = w * 0.82                                 # the entrance canopy on posts
    prims.box(m, 0, zf - 2.2, cw, 4.4, g + 4.2, g + 5.2, lime * 1.02)
    y = g + 4.2                                   # its soffit in shade (prims.box has no bottom: from the street
    m.quad((cw / 2, y, zf - 4.4), (-cw / 2, y, zf - 4.4), (-cw / 2, y, zf), (cw / 2, y, zf), lime * 0.62,
           out=(0, -1, 0))                        # under it the slab was invisible against the limestone front)
    for k in range(5):
        x = -cw / 2 + 0.6 + k * (cw - 1.2) / 4
        prims.box(m, x, zf - 3.9, 0.7, 0.7, 0, g + 4.2, lime)
    for k in range(3):
        x = -w * 0.2 + k * w * 0.2
        prims.panel_z(m, x - 2.4, x + 2.4, g, g + 3.4, zf - 0.22, DARK, facing=-1)
    return f.place(m, ground)


MODELS = {"belltower": belltower, "holladay": holladay, "reynolds": reynolds}
