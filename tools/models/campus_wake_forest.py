"""Wake Forest University landmark models (`type: model` in tools/campuses/wake-forest.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  wait_chapel   Wait Chapel (Jens Fredrick Larson, 1956), closing Hearn Plaza: a Georgian red-brick auditorium under
        a slate gable, a white six-column portico and pediment on the plaza and, rising from the narthex behind it,
        the brick tower with white quoins, a white clock stage, an octagonal belfry and a green copper spire
        (3DEP LiDAR: about 66 m).
  reynolda_hall Reynolda Hall (Larson, 1956), facing the chapel across the plaza: red brick under a green copper
        hip, its six-column white portico raised on a rusticated limestone base of three arches with twin flights
        of steps.
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, col, footprint_windows, portico
from zone_common import Mesh, hexrgb

GLASS = hexrgb("#2E3236")
DOOR = hexrgb("#4A2E24")


def _arched(m, cx, cz, half, y0, y1, w, faces=4, colour=GLASS):
    """Round-headed dark openings on the faces (4) or sides (8) of a stage `half` from its centre."""
    for k in range(faces):
        a = 2 * math.pi * k / faces
        ox, oz = math.sin(a), -math.cos(a)
        px, pz = cx + ox * (half + 0.04), cz + oz * (half + 0.04)
        tx, tz = math.cos(a), math.sin(a)
        p = [(px - tx * w / 2, pz - tz * w / 2), (px + tx * w / 2, pz + tz * w / 2)]
        m.quad((p[0][0], y0, p[0][1]), (p[1][0], y0, p[1][1]), (p[1][0], y1, p[1][1]), (p[0][0], y1, p[0][1]),
               colour, out=(ox, 0, oz))
        m.tri((p[0][0], y1, p[0][1]), (p[1][0], y1, p[1][1]), (px, y1 + w * 0.5, pz), colour, out=(ox, 0, oz))


def wait_chapel(poly, ground, body_top, params, stone, roof):
    """Wait Chapel (ref 01): the auditorium's slate gable along the plan; the white portico of `columns` on the
    plaza front; the tower `tower_from_front_m` behind it: brick with white quoins to above the ridge, a white
    clock stage (a dial a face), an octagonal belfry with round-headed openings, a cornice and the copper spire."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#9A5440")
    white = col(params, "trim_colour", "#F0EDE6")
    slate = col(params, "roof_colour", "#4F5458")
    copper = col(params, "spire_colour", "#5E9A7E")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 8.0))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape=params.get("roof_shape", "gabled"))
    footprint_windows(zm, poly, ground + 2.0, body_top - 2.0, min_edge=6.0, bay=4.5, storey=30.0, w=1.8,
                      h=max(3.0, h - 7.0), arch=0.9, round_arch=True, rows=1, colour=GLASS)
    m = Mesh()
    front = f.reach(0, -1)
    pw = float(params.get("portico_w_m", 18.0))
    depth = float(params.get("portico_depth_m", 4.5))
    fg = float(params.get("front_ground_m", 0.0))        # the plaza above the footprint's lowest ground (a slope)
    col_h = min(13.0, (h - fg) * 0.62)
    portico(m, pw, -front, depth, int(params.get("columns", 6)), col_h, white, roof=slate, pediment=True, y0=fg + 0.9)
    prims.panel_z(m, -1.4, 1.4, fg + 0.9, fg + 5.0, -front - 0.05, DOOR, arch=0.9)
    tw = float(params.get("tower_w_m", 9.0))
    tz = -front + float(params.get("tower_from_front_m", 9.7))
    top = float(params.get("steeple_m", 66.0))
    t1 = float(params.get("shaft_m", h + rise + 4.0))   # the brick shaft with white quoins and a string course
    prims.box(m, 0, tz, tw, tw, h - 1.0, t1, brick)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (tw / 2 - 0.3), tz + sz * (tw / 2 - 0.3), 0.7, 0.7, h - 1.0, t1, white)
    prims.box(m, 0, tz, tw + 0.4, tw + 0.4, (h + t1) / 2, (h + t1) / 2 + 0.5, white)
    _arched(m, 0, tz, tw / 2, (h + t1) / 2 + 2.0, t1 - 2.5, tw * 0.2)
    prims.box(m, 0, tz, tw + 0.7, tw + 0.7, t1, t1 + 0.8, white * 1.04)          # the cornice
    s = top - t1
    w2 = tw * 0.82                                       # the clock stage, a dial a face
    c0, c1 = t1 + 0.8, t1 + 0.8 + s * 0.17
    prims.box(m, 0, tz, w2, w2, c0, c1, white)
    for k in range(4):
        a = k * math.pi / 2
        ox, oz = math.sin(a), -math.cos(a)
        cx, cz, cy, r = ox * (w2 / 2 + 0.06), tz + oz * (w2 / 2 + 0.06), (c0 + c1) / 2, w2 * 0.3
        tx, tzv = math.cos(a), math.sin(a)
        pts = [(cx + tx * r * math.cos(t), cy + r * math.sin(t), cz + tzv * r * math.cos(t))
               for t in (2 * math.pi * i / 10 for i in range(10))]
        for p, q in zip(pts, pts[1:] + pts[:1]):
            m.tri((cx, cy, cz), q, p, hexrgb("#F6F4EE"), out=(ox, 0, oz))
            m.tri((cx, cy, cz), p, q, hexrgb("#F6F4EE"), out=(ox, 0, oz))
    prims.box(m, 0, tz, w2 + 0.5, w2 + 0.5, c1, c1 + 0.5, white * 1.04)
    r3 = w2 * 0.5                                        # the octagonal belfry
    b0, b1 = c1 + 0.5, c1 + 0.5 + s * 0.17
    prims.frustum(m, 0, tz, r3, r3, b0, b1, 8, white, cap=False)
    _arched(m, 0, tz, r3 * 0.92, b0 + (b1 - b0) * 0.2, b0 + (b1 - b0) * 0.7, r3 * 0.5, faces=8)
    prims.frustum(m, 0, tz, r3 + 0.35, r3 + 0.35, b1, b1 + 0.5, 8, white * 1.05)
    prims.frustum(m, 0, tz, r3 * 0.95, 0.0, b1 + 0.5, top - 1.0, 8, copper)       # the copper spire
    prims.frustum(m, 0, tz, 0.2, 0.0, top - 1.2, top, 6, hexrgb("#C9B37A"))
    out = f.place(m, ground)
    out.extend(zm)
    return out


def reynolda_hall(poly, ground, body_top, params, stone, roof):
    """Reynolda Hall (ref 02, from Hearn Plaza): the brick ranges under a low green copper hip; on the centre block
    a rusticated limestone base of three round arches (`base_m` high) carrying six white columns, the entablature
    and a pediment, a flight of steps each side up to the portico floor."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#9A5440")
    white = col(params, "trim_colour", "#F0EDE6")
    lime = col(params, "base_colour", "#D8D2C4")
    copper = col(params, "roof_colour", "#6E9A86")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 3.5)), copper, brick)
    footprint_windows(zm, poly, ground + 1.2, body_top - 1.2, min_edge=6.0, bay=3.6, storey=(h - 2.0) / 3, w=1.3,
                      h=2.2, rows=3, colour=GLASS)
    m = Mesh()
    front = f.reach(0, -1)
    pw = float(params.get("portico_w_m", 22.0))
    depth = float(params.get("portico_depth_m", 4.0))
    bh = float(params.get("base_m", 4.5))
    fg = float(params.get("front_ground_m", 0.0))        # the plaza above the footprint's lowest ground (a slope)
    zf = -front - depth
    prims.box(m, 0, -front - depth / 2, pw + 1.6, depth, 0.0, fg + bh, lime)         # the rusticated base
    for k in range(1, int(bh / 0.6)):
        prims.box(m, 0, zf - 0.02, pw + 1.62, 0.06, fg + k * 0.6 - 0.04, fg + k * 0.6, lime * 0.9)
    aw = pw / 6
    r = min(aw / 2, bh * 0.4)                            # the three round-headed arches (ref 02), keystoned
    ys = min(fg + bh * 0.55, fg + bh - r - 0.45)
    for k in (-1, 0, 1):
        cx = k * aw * 1.25
        prims.panel_z(m, cx - r, cx + r, fg, ys, zf - 0.06, GLASS)
        rim = [(cx + r * math.cos(math.pi * j / 8), ys + r * math.sin(math.pi * j / 8)) for j in range(9)]
        for (ax, ay), (bx, by) in zip(rim, rim[1:]):
            m.tri((cx, ys, zf - 0.06), (bx, by, zf - 0.06), (ax, ay, zf - 0.06), GLASS, out=(0, 0, -1))
        prims.box(m, cx, zf - 0.1, 0.55, 0.2, ys + r - 0.15, ys + r + 0.4, lime * 1.06)
    for sx in (-1, 1):                                   # the twin flights against the base's ends
        for k in range(8):
            y = fg + bh * (k + 1) / 8
            prims.box(m, sx * (pw / 2 + 0.8 + 1.0), zf + 0.6 + (7 - k) * 0.42 - 0.2, 2.0, 0.42 * (8 - k) * 1.0 + 0.2,
                      y - bh / 8, y, lime * 0.96)
    portico(m, pw, -front, depth, int(params.get("columns", 6)), max(4.0, h - fg - bh - 2.0), white, roof=copper,
            pediment=True, y0=fg + bh)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"wait_chapel": wait_chapel, "reynolda_hall": reynolda_hall}
