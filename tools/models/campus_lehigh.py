"""Lehigh University landmark models (`type: model` in tools/campuses/lehigh.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  packer_church  Packer Memorial Church (Edward T. Potter, 1887): grey quartzite Gothic Revival trimmed in buff
        sandstone under a steep red roof, its square west tower rising in set-back stages banded in sandstone to a
        belfry, a battlemented top and corner pinnacles (3DEP LiDAR: about 50 m to the pinnacles).
"""
from models import prims
from models.campus_kit import Frame, body_roof, col, footprint_windows, tower
from zone_common import Mesh, hexrgb

GLASS = hexrgb("#2E3236")


def packer_church(poly, ground, body_top, params, stone, roof):
    """Packer Memorial Church (ref 01, from the south-west): the nave and transepts' steep red gables over grey
    rubble walls with tall pointed windows; the square tower at `tower_at_m` ([east, north] m from the footprint
    centroid, from the LiDAR's tallest returns), sandstone string courses at its set-backs, two pointed belfry
    openings a face, a battlement and four pinnacles."""
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#77736C")
    trim = col(params, "trim_colour", "#B79C74")
    red = col(params, "roof_colour", "#A0574A")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 9.0)), red, wall, shape="gabled")
    footprint_windows(zm, poly, ground + 2.5, body_top - 1.0, min_edge=6.0, bay=4.2, storey=40.0, w=1.3,
                      h=max(3.0, h - 5.0), arch=1.4, rows=1, colour=GLASS)
    m = Mesh()
    tw = float(params.get("tower_w_m", 9.0))
    top = float(params.get("tower_m", 44.0))
    stages = (0.0, 0.34, 0.62)
    for k, a in enumerate(stages):                    # set-back stages, a sandstone course at each
        y0 = top * a
        y1 = top * (stages[k + 1] if k + 1 < len(stages) else 1.0)
        w = tw - k * 0.6
        if k + 1 < len(stages):
            prims.box(m, 0, 0, w, w, y0, y1, wall)
        else:
            tower(m, 0, 0, w, w, y0, y1, wall, cap="battlement", belfry=True, openings=2)
        prims.box(m, 0, 0, w + 0.5, w + 0.5, y1 - 0.6, y1, trim)
    w = tw - (len(stages) - 1) * 0.6
    for sx in (-1, 1):                                # corner pinnacles
        for sz in (-1, 1):
            px, pz = sx * (w / 2 - 0.3), sz * (w / 2 - 0.3)
            prims.box(m, px, pz, 1.0, 1.0, top, top + 1.2, trim)
            prims.frustum(m, px, pz, 0.6, 0.0, top + 1.2, top + float(params.get("pinnacle_m", 6.0)), 4, trim)
    at = params.get("tower_at_m", [0.0, 0.0])
    c = poly.centroid
    out = m.transformed(yaw_deg=f.yaw, tx=c.x + float(at[0]), ty=ground, tz=c.y - float(at[1]))
    out.extend(zm)
    return out


MODELS = {"packer_church": packer_church}
