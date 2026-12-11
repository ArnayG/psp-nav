"""University of Michigan landmark models (`type: model` in tools/campuses/michigan.yaml).

Our own low-poly geometry from public facts and Google 3D aerials / Street View (reference only):
  burton_tower   Burton Memorial Tower (Albert Kahn, 1936): a pale limestone Art Deco shaft, three recessed window
                 strips a face, clock faces under a taller carillon stage of piers and dark louvred openings, two
                 set-back crown stages and a low copper pyramid to 65 m.
  hatcher        Hatcher Graduate Library: the 1920 north front on the Diag is dark red brick under a red tile hip,
                 a screen of giant limestone columns before tall two-storey windows, an entablature and steps; the
                 bookstacks rise as a taller flat-roofed brick block behind it.
  union          Michigan Union (1919): red brick Collegiate Gothic with limestone trim under grey slate, its State
                 Street front centred on a limestone tower bay of tall mullioned windows with octagonal corner
                 turrets and battlements.
  law_hall       Law Quadrangle halls (Hutchins Hall): buff-grey stone Collegiate Gothic under steep slate roofs,
                 pointed windows, a base course and a parapet band.
"""
import math

import shapely.affinity
from shapely.geometry import box as sbox
from shapely.geometry.polygon import orient

from models import prims
from models.campus_kit import (CLOCK_GLOW, DARK, GLASS, Frame, body_roof, col, footprint_windows, glow_from, night, steps,
                              wall_windows)
from zone_common import Mesh, earcut_polygon, hexrgb

IVORY = hexrgb("#EDE6D2")
PANE = GLASS * 0.85


# ---- helpers ---------------------------------------------------------------------------------------------------

def _local(f, poly):
    """Zone-coord polygon -> the frame's local coords (front = -z)."""
    return shapely.affinity.rotate(shapely.affinity.translate(poly, -f.cx, -f.cz), -f.yaw, origin=(0, 0))


def _zone(f, lpoly):
    """Local polygon -> zone coords."""
    return shapely.affinity.translate(shapely.affinity.rotate(lpoly, f.yaw, origin=(0, 0)), f.cx, f.cz)


def _parts(g):
    if g.is_empty:
        return []
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 4.0]


def _prism(m, poly, y0, y1, wall, top):
    """Extrude a zone polygon from y0 to y1: walls plus a flat top."""
    for p in _parts(poly):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 0.3:
                continue
            m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), wall, out=((bz - az) / L, 0, -(bx - ax) / L))
        for a, b, c in earcut_polygon(p):
            m.tri((a[0], y1, a[1]), (b[0], y1, b[1]), (c[0], y1, c[1]), top, out=(0, 1, 0))


def _bands(m, poly, specs):
    """Horizontal mouldings round a footprint (zone coords): specs [(y0, y1, proud_m, colour)]."""
    for p in _parts(poly):
        pts = list(orient(p.simplify(0.3), sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 1.0:
                continue
            dx, dz = (bx - ax) / L, (bz - az) / L
            nx, nz = dz, -dx
            for y0, y1, o, c in specs:
                p0 = (ax + nx * o - dx * o, az + nz * o - dz * o)
                p1 = (bx + nx * o + dx * o, bz + nz * o + dz * o)
                m.quad((p0[0], y0, p0[1]), (p1[0], y0, p1[1]), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), c,
                       out=(nx, 0, nz))
                m.quad((ax, y1, az), (bx, y1, bz), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), c * 1.04, out=(0, 1, 0))


def _front_skip(f, half_w):
    """skip(mid_x, mid_z, out) for footprint_windows: front-facing edges within half_w of the axis."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w
    return skip


def _strips(m, w, d, y0, y1, n, colour, frac=0.09):
    """n recessed vertical window strips on each face of a w x d shaft (local, centred)."""
    for k in range(n):
        u = (k - (n - 1) / 2) / n
        for sz in (-1, 1):
            z = sz * (d / 2 + 0.03)
            x0, x1 = u * w - w * frac / 2, u * w + w * frac / 2
            m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), colour, out=(0, 0, sz))
        for sx in (-1, 1):
            x = sx * (w / 2 + 0.03)
            z0, z1 = u * d - d * frac / 2, u * d + d * frac / 2
            m.quad((x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0), colour, out=(sx, 0, 0))


def _clock(m, y, r, half):
    """Four clock faces (ivory disc, dark hands) on the faces of a square shaft at height y."""
    rim = prims.ngon(0, 0, r, 12)
    t = r * 0.08
    hx, hy = r * 0.7 * math.sin(math.radians(60)), r * 0.7 * math.cos(math.radians(60))
    for s in (-1, 1):
        for ax in ("z", "x"):
            def P(u, v, e=0.06):
                return (u, y + v, s * (half + e)) if ax == "z" else (s * (half + e), y + v, u)
            out = (0, 0, s) if ax == "z" else (s, 0, 0)
            for a, b in zip(rim, rim[1:] + rim[:1]):
                m.tri(P(0, 0), P(a[0], a[1]), P(b[0], b[1]), IVORY, out=out)
            m.quad(P(-t, 0, 0.1), P(t, 0, 0.1), P(t, r * 0.55, 0.1), P(-t, r * 0.55, 0.1), DARK, out=out)
            m.quad(P(0, -t, 0.1), P(0, t, 0.1), P(hx, hy + t, 0.1), P(hx, hy - t, 0.1), DARK, out=out)


# ---- Burton Memorial Tower --------------------------------------------------------------------------------------

def burton_tower(poly, ground, body_top, params, stone, roof):
    """height_m is the shaft to the clock band; the carillon stage, crown and copper pyramid rise to top_m."""
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "stone_colour", "#D6D1C4")
    cop = col(params, "roof_colour", "#8E9E93")
    h = body_top - ground
    w = float(params.get("width_m", 2 * min(f.reach(1, 0), f.reach(0, 1))))
    # never inside the builder's extruded shaft: the dials and window strips sank into a 13.2 m OSM square
    w = max(w, 2 * max(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1)) + 0.04)
    half = w / 2
    top = float(params.get("top_m", 65.0))
    prims.box(m, 0, 0, w + 0.9, w + 0.9, -0.6, 3.6, lime * 0.93)                         # plinth
    prims.box(m, 0, 0, w + 0.5, w + 0.5, 3.6, 4.1, lime * 1.04)
    _strips(m, w, w, 5.2, h - 7.0, 3, PANE, frac=0.1)                                 # the Art Deco window strips
    for y in (5.2 + k * (h - 12.2) / 6 for k in range(1, 6)):                          # spandrels across the strips
        _strips(m, w + 0.04, w + 0.04, y - 0.35, y + 0.35, 3, lime * 0.9, frac=0.11)
    _clock(m, h - 3.6, min(2.3, half * 0.36), half)
    # the carillon stage: a slightly set-in box, four piers a face round three tall dark louvred openings
    bw, by0, by1 = w - 0.8, h, h + float(params.get("belfry_m", 10.5))
    prims.box(m, 0, 0, w + 0.4, w + 0.4, h - 0.5, h + 0.3, lime * 1.05)              # sill course
    prims.box(m, 0, 0, bw - 1.6, bw - 1.6, by0 + 0.3, by1 - 1.2, lime * 0.42)       # the shadowed core
    pier = bw * 0.13
    for k in range(4):
        u = -bw / 2 + pier / 2 + k * (bw - pier) / 3
        for s in (-1, 1):
            prims.box(m, u, s * (bw / 2 - pier / 2), pier, pier, by0 + 0.3, by1 - 1.2, lime)
            prims.box(m, s * (bw / 2 - pier / 2), u, pier, pier, by0 + 0.3, by1 - 1.2, lime)
    for k in range(5):                                                                  # louvres in the openings
        y = by0 + 1.5 + k * (by1 - by0 - 3.2) / 4
        prims.box(m, 0, 0, bw - 0.9, bw - 0.9, y, y + 0.25, lime * 0.62, top=False)
    prims.box(m, 0, 0, bw + 0.3, bw + 0.3, by1 - 1.2, by1, lime * 1.04)              # lintel course
    c1 = by1 + float(params.get("crown_m", 2.6))
    prims.box(m, 0, 0, bw - 1.6, bw - 1.6, by1, c1, lime)                              # set-back crown stages
    c2 = c1 + 1.5
    prims.box(m, 0, 0, bw - 3.6, bw - 3.6, c1, c2, lime * 0.97)
    prims.frustum(m, 0, 0, (bw - 3.6) * 0.72, 0.0, c2, top - 0.6, 4, cop, phase=math.pi / 4)
    prims.frustum(m, 0, 0, 0.12, 0.05, top - 0.6, top, 4, DARK)
    glow = Mesh()                                                                    # night: the dials lit,
    glow_from(glow, m, IVORY, CLOCK_GLOW, lift=0.02)                                 # behind the hands
    return night(f.place(m, ground), f.place(glow, ground))


# ---- Hatcher Graduate Library -----------------------------------------------------------------------------------

def hatcher(poly, ground, body_top, params, stone, roof):
    """height_m is the 1920 front block to its eaves (front_depth_m deep from the north face) under the tile hip;
    the rest of the footprint (the bookstacks and the 1970 south block) rises to stacks_m."""
    f = Frame(poly, params)
    lime = col(params, "stone_colour", "#D4CCB8")
    brick = col(params, "wall_colour", "#84503F")
    tile = col(params, "roof_colour", "#AE5A48")
    h = body_top - ground
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    fd = float(params.get("front_depth_m", 28.0))
    front = lp.intersection(sbox(x0 - 1, z0 - 1, x1 + 1, z0 + fd))
    rear = lp.difference(sbox(x0 - 1, z0 - 1, x1 + 1, z0 + fd))
    zm = Mesh()
    fz = _zone(f, front)
    body_roof(zm, fz.buffer(0.7, join_style=2), body_top, float(params.get("roof_rise_m", 5.5)), tile, brick * 0.85)
    _bands(zm, fz, [(body_top - 2.6, body_top - 0.3, 0.22, lime * 1.02), (ground - 0.4, ground + 1.4, 0.2, lime * 0.9)])
    rz = _zone(f, rear)
    stacks = ground + float(params.get("stacks_m", 32.0))
    _prism(zm, rz, body_top - 0.2, stacks, brick * 0.94, hexrgb("#6E6A66"))
    _bands(zm, rz, [(stacks - 1.0, stacks, 0.15, brick * 1.05)])
    footprint_windows(zm, rz, body_top + 0.8, stacks - 1.6, min_edge=8.0, bay=3.2, storey=3.4, w=1.0, h=2.0,
                      colour=PANE)
    # front block side/back walls; the north face gets the colonnade below
    footprint_windows(zm, fz, ground + 1.8, body_top - 3.0, min_edge=8.0, bay=3.4, storey=4.2, w=1.3, h=2.4,
                      colour=PANE, skip=_front_skip(f, 999.0))
    footprint_windows(zm, rz, ground + 1.8, body_top - 3.0, min_edge=8.0, bay=3.4, storey=4.2, w=1.3, h=2.4,
                      colour=PANE)
    # the north front (local): its width where the block meets the front plane
    fr = front.intersection(sbox(x0 - 1, z0 - 0.5, x1 + 1, z0 + 2.0)).bounds
    fx0, fx1 = fr[0], fr[2]
    W = fx1 - fx0
    cx = (fx0 + fx1) / 2
    m = Mesh()
    cw = W * float(params.get("colonnade_frac", 0.66))
    n = int(params.get("columns", 9))
    y0, y1 = 4.2, h - 3.0
    prims.box(m, cx, z0 - 0.6, W + 0.4, 1.4, -0.6, 4.2, lime * 0.92)                     # the limestone podium
    wall_windows(m, (cx - cw / 2, z0 - 0.02), (cx + cw / 2, z0 - 0.02), y0 + 0.4, y1 - 0.4, (0, -1),
                 bay=cw / (n - 1), rows=2, w=cw / (n - 1) * 0.62, h=(y1 - y0) * 0.44, colour=PANE * 0.9)
    for k in range(n):                                                                  # giant columns
        x = cx - cw / 2 + k * cw / (n - 1)
        prims.frustum(m, x, z0 - 1.4, 0.62, 0.55, y0, y1, 8, lime, cap=False)
        prims.box(m, x, z0 - 1.4, 1.5, 1.5, y0, y0 + 0.6, lime * 0.95)
        prims.box(m, x, z0 - 1.4, 1.45, 1.45, y1 - 0.5, y1, lime * 1.03)
    prims.box(m, cx, z0 - 1.1, cw + 1.6, 2.4, y1, h - 0.2, lime * 1.04)                 # entablature
    for s in (-1, 1):                                                                   # stone quoins on the ends
        prims.box(m, cx + s * (W / 2 - 0.5), z0 - 0.08, 1.2, 0.3, 4.2, h - 2.6, lime * 0.97)
    steps(m, cw * 0.55, z0 - 1.4, 6.0, 1.6, 4, lime * 0.9)
    m.quad((cx - 1.6, 4.2, z0 - 0.05), (cx + 1.6, 4.2, z0 - 0.05), (cx + 1.6, 8.6, z0 - 0.05),
           (cx - 1.6, 8.6, z0 - 0.05), DARK, out=(0, 0, -1))                           # the door
    out = f.place(m, ground)
    out.extend(zm)
    return out


# ---- Michigan Union ---------------------------------------------------------------------------------------------

def union(poly, ground, body_top, params, stone, roof):
    """height_m is the brick body to the eaves; the limestone tower bay on the front rises to tower_m."""
    f = Frame(poly, params)
    lime = col(params, "stone_colour", "#D8D0BD")
    brick = col(params, "wall_colour", "#94503E")
    slate = col(params, "roof_colour", "#6A6E74")
    h = body_top - ground
    tw = float(params.get("tower_w_m", 15.0))
    zm = Mesh()
    body_roof(zm, poly.buffer(0.5, join_style=2), body_top, float(params.get("roof_rise_m", 4.0)), slate, brick * 0.85)
    _bands(zm, poly, [(ground - 0.4, ground + 1.2, 0.18, lime * 0.92), (ground + 4.4, ground + 4.8, 0.12, lime),
                      (body_top - 1.1, body_top - 0.3, 0.2, lime * 1.03)])
    footprint_windows(zm, poly, ground + 1.6, body_top - 1.4, min_edge=6.0, bay=3.3, storey=3.6, w=1.3, h=2.1,
                      colour=PANE, skip=_front_skip(f, tw / 2 + 0.5))
    m = Mesh()
    zf = -f.reach(0, -1)
    th = float(params.get("tower_m", 27.0))
    td = 7.0
    tz = zf + td / 2 - 1.6                                                              # projects 1.6 m
    prims.box(m, 0, tz, tw, td, -0.5, th, lime)
    # three tall lights a storey, stone mullions between them
    for r, (ya, yb) in enumerate(((5.0, 10.0), (11.2, 16.4), (17.6, th - 3.6))):
        for k in (-1, 0, 1):
            x = k * tw * 0.27
            wl = tw * 0.2
            m.quad((x - wl / 2, ya, zf - 1.62), (x + wl / 2, ya, zf - 1.62), (x + wl / 2, yb, zf - 1.62),
                   (x - wl / 2, yb, zf - 1.62), PANE, out=(0, 0, -1))
            m.quad((x - 0.12, ya, zf - 1.66), (x + 0.12, ya, zf - 1.66), (x + 0.12, yb, zf - 1.66),
                   (x - 0.12, yb, zf - 1.66), lime * 1.05, out=(0, 0, -1))
        prims.box(m, 0, zf - 1.7, tw * 0.88, 0.3, yb + 0.1, yb + 0.6, lime * 1.04)       # transom courses
    wall_windows(m, (tw / 2 + 0.02, zf - 1.6), (tw / 2 + 0.02, zf - 1.6 + td), 5.0, th - 3.6, (1, 0), bay=td,
                 rows=3, w=1.4, h=3.0, colour=PANE)
    wall_windows(m, (-tw / 2 - 0.02, zf - 1.6 + td), (-tw / 2 - 0.02, zf - 1.6), 5.0, th - 3.6, (-1, 0), bay=td,
                 rows=3, w=1.4, h=3.0, colour=PANE)
    # the entrance arch
    m.quad((-2.2, 0.0, zf - 1.63), (2.2, 0.0, zf - 1.63), (2.2, 3.4, zf - 1.63), (-2.2, 3.4, zf - 1.63), DARK,
           out=(0, 0, -1))
    m.tri((-2.2, 3.4, zf - 1.63), (2.2, 3.4, zf - 1.63), (0.0, 4.6, zf - 1.63), DARK, out=(0, 0, -1))
    # battlements and the octagonal corner turrets
    for k in range(5):
        x = -tw / 2 + 0.6 + k * (tw - 1.2) / 4
        prims.box(m, x, zf - 1.3, 1.1, 0.6, th, th + 1.2, lime)
    for s in (-1, 1):
        prims.frustum(m, s * (tw / 2), zf - 1.3, 1.05, 1.05, -0.5, th + 2.4, 8, lime * 1.02, cap=False)
        prims.frustum(m, s * (tw / 2), zf - 1.3, 1.25, 1.25, th + 2.4, th + 3.0, 8, lime * 1.06)
        prims.frustum(m, s * (tw / 2), zf - 1.3, 0.9, 0.0, th + 3.0, th + 4.6, 8, lime)
    out = f.place(m, ground)
    out.extend(zm)
    return out


# ---- Law Quadrangle ---------------------------------------------------------------------------------------------

def law_hall(poly, ground, body_top, params, stone, roof):
    """Buff-grey stone Collegiate Gothic hall: steep slate roof, base course, parapet band, pointed windows."""
    lime = col(params, "stone_colour", "#BDB29C")
    wall = col(params, "wall_colour", "#B2A790")
    slate = col(params, "roof_colour", "#5C6067")
    m = Mesh()
    body_roof(m, poly.buffer(0.35, join_style=2), body_top, float(params.get("roof_rise_m", 7.0)), slate, wall * 0.9)
    _bands(m, poly, [(ground - 0.4, ground + 1.1, 0.18, lime * 0.88), (body_top - 1.0, body_top - 0.2, 0.22, lime)])
    footprint_windows(m, poly, ground + 1.5, body_top - 1.3, min_edge=5.0, bay=3.4, storey=3.4, w=1.15, h=2.3,
                      arch=0.55, colour=PANE)
    return m


MODELS = {"burton_tower": burton_tower, "hatcher": hatcher, "union": union, "law_hall": law_hall}
