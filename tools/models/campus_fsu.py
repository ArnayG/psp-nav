"""Florida State University landmark models (`type: model` in tools/campuses/fsu.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  westcott   The Westcott Building (1911, wrapped round Ruby Diamond Concert Hall): Collegiate Gothic in red brick
        with cast-stone trim at the head of College Avenue, its east front two square brick towers banded and
        battlemented in cast stone framing a tall windowed centre bay over the arched entrance (LiDAR: about 24 m).
  dodd_hall  Dodd Hall (1925, the old library): red brick and cast stone under slate, its entrance bay a tall
        stepped gable round a great pointed stone arch, with an octagonal brick tower beside it crowned in cast
        stone (LiDAR: about 29 m).
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, col, footprint_windows, tower
from zone_common import Mesh, hexrgb

GLASS = hexrgb("#2E3236")
DOOR = hexrgb("#4A2E24")


def _merlons(m, cx, cz, w, d, y, colour, n=4, h=1.2):
    """A battlement of merlons round a w x d top at y."""
    for k in range(n):
        o = (k - (n - 1) / 2) / n
        for s in (-1, 1):
            prims.box(m, cx + s * (w / 2 - 0.3), cz + o * d, 0.6, d / (2 * n), y, y + h, colour)
            prims.box(m, cx + o * w, cz + s * (d / 2 - 0.3), w / (2 * n), 0.6, y, y + h, colour)


def westcott(poly, ground, body_top, params, stone, roof):
    """Westcott (ref 01, through the gate on College Avenue): the brick body under a low tile hip; on the front two
    square towers `tower_sep_m` apart, cast-stone bands at their set-offs and a cast-stone battlemented top; between
    them the centre bay, a tall pale stone window panel over the arched entrance, a coped stone parapet."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#9C4E3A")
    trim = col(params, "trim_colour", "#E2DACB")
    tile = col(params, "roof_colour", "#9C5A44")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 3.0)), tile, brick)
    footprint_windows(zm, poly, ground + 1.2, body_top - 1.2, min_edge=6.0, bay=3.6, storey=(h - 2) / 3, w=1.3,
                      h=2.2, rows=3, colour=GLASS)
    m = Mesh()
    front = f.reach(0, -1)
    sep = float(params.get("tower_sep_m", 13.0))
    tw = float(params.get("tower_w_m", 6.0))
    top = float(params.get("tower_m", 22.5))
    zf = -front - float(params.get("tower_out_m", 1.0))
    for s in (-1, 1):
        x = s * sep / 2
        prims.box(m, x, zf + tw / 2, tw, tw, 0.0, top, brick)
        for y in (h * 0.45, h - 0.6):                                  # cast-stone bands
            prims.box(m, x, zf + tw / 2, tw + 0.3, tw + 0.3, y, y + 0.5, trim)
        prims.box(m, x, zf + tw / 2, tw + 0.4, tw + 0.4, top - 2.2, top, trim)          # the stone top stage
        prims.panel_z(m, x - 0.6, x + 0.6, h * 0.55, top - 3.0, zf - 0.05, GLASS)
        _merlons(m, x, zf + tw / 2, tw + 0.4, tw + 0.4, top, trim)
    cw = sep - tw                                                      # the centre bay
    cb = float(params.get("bay_m", h + 2.0))
    prims.box(m, 0, zf + 2.0, cw, 4.0, 0.0, cb, brick)
    prims.box(m, 0, zf + 2.0, cw + 0.2, 4.2, cb, cb + 0.9, trim)
    prims.panel_z(m, -cw * 0.32, cw * 0.32, 5.5, cb - 1.5, zf - 0.05, trim * 0.98)
    prims.panel_z(m, -cw * 0.25, cw * 0.25, 6.0, cb - 2.0, zf - 0.08, GLASS)
    prims.panel_z(m, -cw * 0.42, cw * 0.42, 0.0, 4.6, zf - 0.05, trim)                 # the arched entrance
    prims.panel_z(m, -cw * 0.3, cw * 0.3, 0.0, 3.6, zf - 0.08, DOOR, arch=1.0)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def dodd_hall(poly, ground, body_top, params, stone, roof):
    """Dodd Hall (ref 02): the brick ranges under slate with tall traceried windows; the entrance bay at `bay_x_m`
    along the front, projecting `bay_out_m`, a stepped cast-stone-coped gable to `gable_m` round a great pointed
    arch (dark recess, stone surround) over the door and steps; beside it the octagonal brick tower to `tower_m`
    with a cast-stone crown and merlons."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#9C4E3A")
    trim = col(params, "trim_colour", "#E2DACB")
    slate = col(params, "roof_colour", "#5A5E62")
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 6.0)), slate, brick, shape="gabled")
    footprint_windows(zm, poly, ground + 1.5, body_top - 1.0, min_edge=6.0, bay=4.2, storey=40.0, w=1.6,
                      h=max(3.0, h - 4.0), arch=1.0, rows=1, colour=GLASS)
    m = Mesh()
    front = f.reach(0, -1)
    bx = float(params.get("bay_x_m", 0.0))
    bw = float(params.get("bay_w_m", 12.0))
    out_m = float(params.get("bay_out_m", 3.0))
    gable = float(params.get("gable_m", 22.0))
    z0, z1 = -front - out_m, -front + 4.0
    eave = h + 1.0
    prims.box(m, bx, (z0 + z1) / 2, bw, z1 - z0, 0.0, eave, brick)
    m.tri((bx - bw / 2, eave, z0), (bx + bw / 2, eave, z0), (bx, gable, z0), brick, out=(0, 0, -1))
    for s in (-1, 1):                                                  # the gable's stone copings, in steps
        for k in range(4):
            t0, t1 = k / 4, (k + 1) / 4
            xa, ya = bx + s * bw / 2 * (1 - t0), eave + (gable - eave) * t0
            xb = bx + s * bw / 2 * (1 - t1)
            prims.box(m, (xa + xb) / 2, z0 + 0.2, abs(xb - xa) + 0.2, 0.8, ya, eave + (gable - eave) * t1, trim)
    prims.gable(m, bx - bw / 2, bx + bw / 2, z0, z1, eave, gable, brick, slate, ridge_axis="z", gable_ends=False)
    aw, ah = bw * 0.58, eave - 1.0                                     # the great pointed arch
    prims.panel_z(m, bx - aw / 2 - 0.8, bx + aw / 2 + 0.8, 0.0, ah * 0.78, z0 - 0.04, trim, arch=aw * 0.55)
    prims.panel_z(m, bx - aw / 2, bx + aw / 2, 0.0, ah * 0.74, z0 - 0.08, GLASS, arch=aw * 0.48)
    prims.panel_z(m, bx - 0.9, bx + 0.9, 0.0, 3.4, z0 - 0.12, DOOR)
    for k in range(5):                                                 # the steps
        prims.box(m, bx, z0 - 0.4 - k * 0.4, aw + 1.0 - k * 0.2, 0.4, 0.0, 0.9 - k * 0.18, trim * 0.95)
    tr = float(params.get("tower_r_m", 3.3))
    tx = bx + float(params.get("tower_side", 1)) * (bw / 2 + tr * 0.6)
    tz = z0 + tr * 0.9
    top = float(params.get("tower_m", 27.0))
    prims.frustum(m, tx, tz, tr, tr, 0.0, top - 2.6, 8, brick, phase=math.pi / 8, cap=False)
    prims.frustum(m, tx, tz, tr + 0.15, tr + 0.15, h * 0.62, h * 0.62 + 0.4, 8, trim, phase=math.pi / 8)
    prims.frustum(m, tx, tz, tr + 0.25, tr + 0.25, top - 2.6, top, 8, trim, phase=math.pi / 8)
    for k in range(8):
        a = math.pi / 8 + k * math.pi / 4
        if k % 2 == 0:
            prims.box(m, tx + math.cos(a) * (tr - 0.2), tz + math.sin(a) * (tr - 0.2), 0.9, 0.9, top, top + 0.9, trim)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"westcott": westcott, "dodd_hall": dodd_hall}
