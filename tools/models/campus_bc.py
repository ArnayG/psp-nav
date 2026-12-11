"""Boston College landmark models (`type: model` in tools/campuses/bc.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  tower_hall   the Collegiate Gothic halls of the Heights in grey seam-faced granite (Gasson Hall, Maginnis &
               Walsh, 1913; Devlin Hall): a steep slate gabled roof over the body and a square tower on the
               front (or at `tower_at_m`, [east, north] of the centroid, where 3DEP LiDAR puts it) with tall
               lancet openings, a battlemented parapet and corner pinnacles; with `spire_m` a slender spire
               rises from the tower instead (Devlin Hall's fleche).
"""
from models import prims
from models.campus_kit import Frame, body_roof, box_windows, col, tower
from zone_common import Mesh, hexrgb


def tower_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    granite = col(params, "wall_colour", "#9C9A93")
    slate = col(params, "roof_colour", "#4F5559")
    trim = col(params, "trim_colour", "#C4C0B4")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 6.0)), slate, granite,
              shape=params.get("roof_shape", "gabled"))
    m = Mesh()
    tw = float(params.get("tower_w_m", 11.0))
    top = float(params.get("tower_m", 48.0))
    at = params.get("tower_at_m")                 # [east, north] metres from the footprint centroid (3DEP LiDAR)
    if at is not None:
        x = z = 0.0
    else:
        x = float(params.get("tower_x_m", 0.0))
        z = -f.reach(0, -1) + tw / 2 - float(params.get("tower_out_m", 2.0))
    spire = float(params.get("spire_m", 0.0))
    y1 = tower(m, x, z, tw, tw, 0.0, top - (spire if spire else 0.0), granite,
               cap="flat" if spire else "battlement", belfry=True, openings=2)
    box_windows(m, x, z, tw, tw, h * 0.35, (top - spire if spire else top) * 0.72, bay=tw / 2.2, storey=6.0,
                w=1.0, h=4.2, arch=1.0, margin=1.4, rows=2, colour=hexrgb("#2E3236"))
    for sx in (-1, 1):                                # corner buttress pinnacles
        for sz in (-1, 1):
            px, pz = x + sx * (tw / 2 - 0.4), z + sz * (tw / 2 - 0.4)
            prims.box(m, px, pz, 1.2, 1.2, 0.0, y1, trim * 0.95)
            prims.frustum(m, px, pz, 0.75, 0.0, y1, y1 + float(params.get("pinnacle_m", 4.5)), 4, trim)
    if spire:
        prims.frustum(m, x, z, tw * 0.36, tw * 0.36, y1, y1 + 2.0, 8, granite)
        prims.frustum(m, x, z, tw * 0.36, 0.0, y1 + 2.0, y1 + spire, 8, slate)
    if at is not None:
        c = poly.centroid
        out = m.transformed(yaw_deg=f.yaw, tx=c.x + float(at[0]), ty=ground, tz=c.y - float(at[1]))
    else:
        out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"tower_hall": tower_hall}
