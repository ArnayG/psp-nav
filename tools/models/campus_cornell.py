"""Cornell University landmark models (`type: model` in tools/campuses/cornell.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (reference only):
  mcgraw_tower      53 m grey-brown Cayuga stone clock tower at the top of Libe Slope (1891): square shaft with clock
                    faces, an arcaded belfry with corner pinnacles, a steep octagonal slate spire.
  uris_library      the attached Romanesque/Gothic library: buff-grey stone under steep dark slate gables.
  sage_chapel       red brick Victorian Gothic chapel: steep slate gables on a cross plan, a squat crossing tower.
  willard_straight  grey stone Collegiate Gothic union: steep slate roofs, a battlemented entrance tower on Ho Plaza.
  sibley            long stone hall closing the Arts Quad's north end, slate hip and a white central dome.
"""
import math

from models import prims
from models.campus_kit import (DARK, GLASS, Frame, body_roof, col, drum_dome, footprint_windows, portico, tower,
                              wall_windows)
from zone_common import Mesh, hexrgb

IVORY = hexrgb("#EDE6D2")
PANE = GLASS * 0.85          # deep-set windows in rough stone read darker than the glass default


def _box_panes(m, cx, cz, bw, bd, y0, y1, **kw):
    """wall_windows on the four faces of a local axis-aligned box (campus_kit.box_windows can't take a pane `w`:
    its own box-width parameter is also called w)."""
    x0, x1, z0, z1 = cx - bw / 2, cx + bw / 2, cz - bd / 2, cz + bd / 2
    for a, b, o in (((x0, z0), (x1, z0), (0, -1)), ((x1, z1), (x0, z1), (0, 1)),
                    ((x0, z1), (x0, z0), (-1, 0)), ((x1, z0), (x1, z1), (1, 0))):
        wall_windows(m, a, b, y0, y1, o, **kw)


def _front_skip(f, half_w):
    """skip(mid_x, mid_z, out) for footprint_windows: the front edges within half_w of the axis (a portico)."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w and dx * fx + dz * fz > 0
    return skip


def _clock(m, y, r, half, sign_axis):
    """Four clock faces (ivory disc + hands) on the shaft faces at height y."""
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        rim = prims.ngon(0, 0, r, 12)
        for a, b in zip(rim, rim[1:] + rim[:1]):
            if sz:
                z = sz * (half + 0.06)
                m.tri((0, y, z), (a[0], y + a[1], z), (b[0], y + b[1], z), IVORY, out=(0, 0, sz))
            else:
                x = sx * (half + 0.06)
                m.tri((x, y, 0), (x, y + a[1], a[0]), (x, y + b[1], b[0]), IVORY, out=(sx, 0, 0))
        t = r * 0.08
        if sz:
            z = sz * (half + 0.1)
            m.quad((-t, y, z), (t, y, z), (t, y + r * 0.75, z), (-t, y + r * 0.75, z), DARK, out=(0, 0, sz))
        else:
            x = sx * (half + 0.1)
            m.quad((x, y, -t), (x, y, t), (x, y + r * 0.75, t), (x, y + r * 0.75, -t), DARK, out=(sx, 0, 0))


def mcgraw_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    st = col(params, "stone_colour", "#8E8474")
    slate = col(params, "roof_colour", "#4D4C55")
    h = body_top - ground
    w = float(params.get("width_m", 2 * min(f.reach(1, 0), f.reach(0, 1))))
    half = w / 2
    _clock(m, h - 9.5, min(1.9, half * 0.6), half, None)
    # narrow paired lancet slits up the shaft (Commons photo: 2 per face per stage, ~4 stages below the clock)
    _box_panes(m, 0, 0, w, w, 3.0, h - 12.5, bay=w / 2 - 0.2, rows=4, w=0.55, h=2.2, arch=0.35, margin=0.9,
                colour=PANE)
    _box_panes(m, 0, 0, w, w, h - 7.0, h - 0.8, bay=w, rows=1, w=0.9, h=3.0, arch=0.5, margin=1.0, colour=PANE)
    # belfry stage: slightly set back, arcaded (dark openings), corner pinnacles
    bw = w * 0.92
    by0, by1 = h, h + float(params.get("belfry_m", 6.5))
    tower(m, 0, 0, bw, bw, by0, by1, st * 1.03, cap="flat", belfry=True, openings=2)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (bw / 2 - 0.5), sz * (bw / 2 - 0.5), 1.1, 1.1, by1 - 0.6, by1 + 1.6, st)
            prims.frustum(m, sx * (bw / 2 - 0.5), sz * (bw / 2 - 0.5), 0.7, 0.0, by1 + 1.6, by1 + 4.2, 4, slate)
    top = float(params.get("spire_top_m", 53.0))
    prims.frustum(m, 0, 0, bw * 0.56, bw * 0.07, by1, top - 1.0, 8, slate, phase=math.pi / 8)   # base ~ the belfry width
    prims.frustum(m, 0, 0, 0.12, 0.05, top - 1.0, top, 4, DARK)                         # finial
    return f.place(m, ground)


def uris_library(poly, ground, body_top, params, stone, roof):
    m = Mesh()
    slate = col(params, "roof_colour", "#4F4E58")
    wall = col(params, "wall_colour", "#9C9180")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 8.0)), slate, wall, shape="gabled")
    return m


def sage_chapel(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    wall = col(params, "wall_colour", "#C9B796")
    slate = col(params, "roof_colour", "#4E4D57")
    h = body_top - ground
    back, front = f.reach(0, 1), f.reach(0, -1)
    W = f.reach(1, 0) + f.reach(-1, 0)
    zc = (back - front) / 2
    nave = min(W, back + front) * 0.5
    rise = nave * 0.75                                    # steep Gothic pitch
    prims.gable(m, -nave / 2, nave / 2, -front, back, h, h + rise, wall, slate, ridge_axis="z")
    tz = zc + (back + front) * 0.12
    prims.gable(m, -W / 2, W / 2, tz - nave * 0.45, tz + nave * 0.45, h, h + rise * 0.9, wall, slate, ridge_axis="x")
    tw = nave * 0.6
    tower(m, 0, tz, tw, tw, h, h + rise + float(params.get("tower_m", 4.5)), wall, cap="pyramid", cap_h=tw * 0.5,
          cap_col=slate, openings=1)
    out = f.place(m, ground)
    # tall pointed lancets in pairs along the nave and transept walls (Commons photo)
    footprint_windows(out, poly, ground + 1.8, ground + h - 0.8, bay=3.4, rows=1, w=1.1, h=max(3.0, h - 3.5),
                      arch=0.9, margin=1.5, colour=PANE)
    return out


def willard_straight(poly, ground, body_top, params, stone, roof):
    m = Mesh()
    wall = col(params, "wall_colour", "#8F887B")
    slate = col(params, "roof_colour", "#4C4B54")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 6.5)), slate, wall, shape="gabled")
    f = Frame(poly, params)
    t = Mesh()
    tw = float(params.get("tower_w_m", 8.0))
    tx, tz = params.get("tower_local", [0.0, -f.reach(0, -1) + tw / 2])
    th = float(params.get("tower_m", 27.0))
    tower(t, tx, tz, tw, tw, 0.0, th, wall * 1.02, cap="battlement", openings=2)
    _box_panes(t, tx, tz, tw, tw, 2.0, th * 0.72, bay=tw / 2, rows=4, w=0.9, h=2.2, arch=0.3, margin=1.2, colour=PANE)
    m.extend(f.place(t, ground))
    h = body_top - ground
    footprint_windows(m, poly, ground + 1.0, ground + h - 0.6, bay=3.0, storey=3.8, w=1.2, h=1.9, arch=0.25,
                      margin=1.5, colour=PANE)
    return m


def sibley(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    wall = col(params, "wall_colour", "#A39886")
    slate = col(params, "roof_colour", "#4F4E58")
    dome_c = col(params, "dome_colour", "#E3E3DF")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 4.5)), slate, wall, shape="hipped")
    d = Mesh()
    h = body_top - ground
    r = float(params.get("dome_r_m", 6.5))
    prims.box(d, 0, 0, r * 2.3, r * 2.3, h - 0.2, h + 4.6, wall)
    drum_dome(d, 0, 0, r, h + 4.6, 3.0, r * 0.9, wall * 1.1, dome_c, n=16, lantern=0.2, lantern_col=dome_c)
    m.extend(f.place(d, ground))
    footprint_windows(m, poly, ground + 1.0, ground + h - 0.8, bay=3.2, storey=4.2, w=1.2, h=2.1, margin=1.5,
                      colour=PANE)
    return m


def goldwin_smith(poly, ground, body_top, params, stone, roof):
    """Pale limestone Beaux-Arts hall on the Arts Quad's east side: a 4-column Doric portico with a pediment on the
    quad front, slate hip over the wings."""
    m = Mesh()
    lime = col(params, "wall_colour", "#D0C8B5")
    slate = col(params, "roof_colour", "#6E6E72")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 4.0)), slate, lime, shape="hipped")
    f = Frame(poly, params)
    p = Mesh()
    h = body_top - ground
    portico(p, float(params.get("portico_width_m", 16.0)), -f.reach(0, -1) + 0.2, 4.5,
            int(params.get("columns", 4)), min(h * 0.72, 12.0), lime * 1.04, roof=slate, pediment=True,
            col_r=0.75)
    m.extend(f.place(p, ground))
    pw = float(params.get("portico_width_m", 16.0))
    footprint_windows(m, poly, ground + 1.0, ground + h - 1.2, skip=_front_skip(f, pw / 2 + 1.0), bay=3.6,
                      storey=4.6, w=1.4, h=2.4, margin=1.5, colour=PANE)
    # tall arched openings behind the columns (Commons photo)
    q = Mesh()
    wall_windows(q, (-pw / 2 + 1.5, -f.reach(0, -1) - 0.02), (pw / 2 - 1.5, -f.reach(0, -1) - 0.02), 0.6,
                 min(h * 0.72, 12.0) - 1.0, (0, -1), bay=pw / 4, rows=2, w=1.6, h=3.4, arch=0.8, colour=PANE)
    m.extend(f.place(q, ground))
    return m


MODELS = {"goldwin_smith": goldwin_smith, "mcgraw_tower": mcgraw_tower, "uris_library": uris_library, "sage_chapel": sage_chapel,
          "willard_straight": willard_straight, "sibley": sibley}
STRUCTURES = {}
