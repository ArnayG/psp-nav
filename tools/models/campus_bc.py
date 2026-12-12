"""Boston College landmark models (`type: model` in tools/campuses/bc.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  tower_hall   the Collegiate Gothic halls of the Heights in grey seam-faced granite (Gasson Hall, Maginnis &
               Walsh, 1913; Devlin Hall): a steep slate gabled roof over the body and a square tower on the
               front (or at `tower_at_m`, [east, north] of the centroid, where 3DEP LiDAR puts it) with tall
               lancet openings, a battlemented parapet and corner pinnacles; with `spire_m` a slender spire
               rises from the tower instead (Devlin Hall's fleche).
  bapst        Bapst Library (Maginnis & Walsh, 1928): tower_hall's granite body, slate and north tower, plus its
               south entrance bay: a deep pointed portal in moulded limestone rings round the carved tympanum and
               the double doors, a broad flight of steps, buttresses with gabled caps either side, a traceried
               window and a coped gable over it; tall paired Gothic windows (Gargan Hall) down the long sides.
"""
import math
from models import prims
from models.campus_bu import _front_reach, _pointed
from models.campus_kit import Frame, body_roof, box_windows, col, footprint_windows, steps, tower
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


def bapst(poly, ground, body_top, params, stone, roof):
    """Bapst Library: tower_hall (body, slate roof, the north tower at `tower_at_m`) and its south entrance bay
    (ref 02): the bay is the x run whose front reach is the plan's (OSM: 12 m wide, 3 m proud). In it a pointed
    portal in three moulded limestone rings, the carved tympanum over square-headed double doors, a broad flight
    of steps with a low coped cheek wall each side, stepped buttresses at the bay's corners with gabled caps, a
    traceried window above the portal and a coped gable with a finial. The long sides take tall pointed windows."""
    out = tower_hall(poly, ground, body_top, params, stone, roof)
    f = Frame(poly, params)
    granite = col(params, "wall_colour", "#9C9A93")
    trim = col(params, "trim_colour", "#C4C0B4")
    glass = hexrgb("#2E3236")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 6.0))
    rf = f.reach(0, -1)
    xs = [k * 0.5 for k in range(-60, 61)]
    on = [x for x in xs if _front_reach(f, poly, x) >= rf - 0.3]
    bx0, bx1 = (min(on), max(on)) if on else (-5.0, 5.0)
    bc, bw = (bx0 + bx1) / 2, bx1 - bx0
    m = Mesh()
    z = -rf
    apex = h + rise * 0.85
    m.tri((bx0, h - 0.4, z - 0.04), (bx1, h - 0.4, z - 0.04), (bc, apex, z - 0.04), granite * 1.02,
          out=(0, 0, -1))                                                      # the bay's gable
    for a, b in (((bx0 - 0.3, h - 0.4), (bc, apex + 0.45)), ((bc, apex + 0.45), (bx1 + 0.3, h - 0.4))):
        m.quad((a[0], a[1], z - 0.1), (b[0], b[1], z - 0.1), (b[0], b[1] - 0.55, z - 0.1),
               (a[0], a[1] - 0.55, z - 0.1), trim, out=(0, 0, -1))             # its coping
    prims.frustum(m, bc, z + 0.25, 0.4, 0.0, apex + 0.2, apex + 2.0, 4, trim)  # the finial
    W = min(bw * 0.42, 5.6)                                                    # the portal
    ys = float(params.get("portal_spring_m", 3.6))
    for k, (grow, colour) in enumerate(((1.5, trim), (0.95, trim * 0.9), (0.45, trim * 0.97))):
        _pointed(m, bc - W / 2 - grow, bc + W / 2 + grow, 0.4, ys, z - 0.06 - 0.06 * k, colour)  # moulded rings
    _pointed(m, bc - W / 2, bc + W / 2, 0.4, ys, z - 0.26, trim * 0.78)        # the tympanum
    dw = W * 0.62
    prims.panel_z(m, bc - dw / 2 - 0.25, bc + dw / 2 + 0.25, 0.4, ys + 0.25, z - 0.3, trim * 1.04)   # door frame
    prims.panel_z(m, bc - dw / 2, bc + dw / 2, 0.4, ys, z - 0.34, hexrgb("#3A2C22"))                 # the doors
    prims.box(m, bc, z - 0.36, 0.12, 0.06, 0.4, ys, hexrgb("#2A2018"))
    prims.box(m, bc, z - 0.36, 0.7, 0.12, ys + 0.6, ys + 2.0, trim * 1.08)     # the carved figure
    wy0 = ys + W * 0.87 + 1.6                                                  # the window over the portal
    ww = min(W * 0.8, bw * 0.4)
    wys = max(wy0 + 1.0, h - ww * 0.87 - 0.8)
    _pointed(m, bc - ww / 2 - 0.3, bc + ww / 2 + 0.3, wy0 - 0.3, wys, z - 0.08, trim * 0.96)
    _pointed(m, bc - ww / 2, bc + ww / 2, wy0, wys, z - 0.12, glass)
    for k in (1, 2):
        prims.box(m, bc - ww / 2 + ww * k / 3, z - 0.16, 0.2, 0.08, wy0, wys + ww * 0.5, trim)
    prims.box(m, bc, z - 0.16, ww, 0.08, (wy0 + wys) / 2, (wy0 + wys) / 2 + 0.2, trim)
    for sx, bx in ((-1, bx0), (1, bx1)):                                       # the corner buttresses
        px = bx - sx * 0.55
        prims.box(m, px, z - 0.55, 1.1, 1.1, 0.0, h * 0.55, granite * 0.97)
        prims.box(m, px, z - 0.3, 1.1, 0.6, h * 0.55, h - 0.6, granite * 0.97)
        prims.box(m, px, z - 0.55, 1.2, 1.2, h * 0.55 - 0.3, h * 0.55, trim)
        prims.frustum(m, px, z - 0.3, 0.6, 0.0, h - 0.6, h + 1.6, 4, trim, phase=math.pi / 4)
    sw = min(bw - 2.4, W + 4.0)
    steps(m, sw, z - 1.1, 3.0, 1.0, 5, trim * 0.94)                            # the steps
    for sx in (-1, 1):                                                         # the cheek walls
        prims.box(m, bc + sx * (sw / 2 + 0.35), z - 1.1 - 1.5, 0.7, 3.0, 0.0, 1.1, granite)
        prims.box(m, bc + sx * (sw / 2 + 0.35), z - 1.1 - 1.5, 0.85, 3.1, 1.1, 1.3, trim)
    fx, fz = f.world_dir(0, -1)
    fp = f.to_world(bc, z)

    def bay_front(x_, z_, o):
        return o[0] * fx + o[1] * fz > 0.7 and math.hypot(x_ - fp[0], z_ - fp[1]) < bw
    zm = Mesh()                                                                # the long sides' Gothic windows
    footprint_windows(zm, poly, ground + 1.6, body_top - 1.0, min_edge=6.0, bay=3.4, storey=6.2, w=1.5, h=4.4,
                      arch=1.3, margin=1.2, rows=2, colour=glass, skip=bay_front)
    placed = f.place(m, ground)
    placed.extend(zm)
    placed.extend(out)
    return placed


MODELS = {"tower_hall": tower_hall, "bapst": bapst}
