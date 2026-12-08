"""UCLA landmark models (`type: model` in tools/campuses/ucla.yaml).

Our own low-poly geometry from public facts (Royce and Powell are Romanesque: every arch is round-headed;
Kerckhoff is Gothic, pointed) and Google 3D aerials (visual reference only), Lombard Romanesque
north campus (Allison & Allison, George Kelham, 1929-31):
  royce_hall  red-brick auditorium: twin square campanili (~33 m, two arcaded belfry stages, low tile pyramid caps)
              framing a triple-arched portal with an arcaded gallery and a red-tile gable; ground-floor arcade
              along the front wings; red-tile roofs over the wings.
  powell      red-brick library on a cross plan under red-tile roofs; an octagonal brick drum over the rotunda
              with arched windows, a tiled octagonal roof and an arcaded lantern; triple-arched entrance.
  kerckhoff   Collegiate Gothic in cream cast stone: steep gables, a crenellated central bay with pinnacles.
Structures (STRUCTURES): janss_steps, the 87-step brick flight from the quad down to Wilson Plaza.
"""
import math

from models import prims
from models.campus_kit import DARK, Frame, body_roof, col, footprint_windows, tower, wall_windows
from zone_common import Mesh

BRICK = "#CC9A84"     # pinkish-tan brick sampled from the Royce / Powell street photos (~190,148,130 in sun)
TILE = "#A8624C"
STONE = "#E4D3B8"     # cream cast-stone banding, loggia and portal (photos ~218,198,170)


def _bands(m, poly, ground, bands, colour, proud=0.15):
    """Cream stone courses around the whole footprint (zone coords): bands = [(y0, y1), ...] above ground."""
    ring = poly.simplify(1.0).exterior
    ccw = ring.is_ccw
    pts = list(ring.coords)[:-1]
    for (ax, az), (bx, bz) in zip(pts, pts[1:] + pts[:1]):
        dx, dz = bx - ax, bz - az
        ln = math.hypot(dx, dz)
        if ln < 0.8:
            continue
        nx, nz = (dz / ln, -dx / ln) if ccw else (-dz / ln, dx / ln)
        a = (ax + nx * proud, az + nz * proud)
        b = (bx + nx * proud, bz + nz * proud)
        for y0, y1 in bands:
            m.quad((a[0], ground + y0, a[1]), (b[0], ground + y0, b[1]), (b[0], ground + y1, b[1]),
                   (a[0], ground + y1, a[1]), colour, out=(nx, 0, nz))


def _semi(m, c, u, r, colour, out, n=3):
    """A semicircular arch head (Romanesque): a fan of n triangles over centre c, in the plane spanned by the unit
    horizontal direction u = (ux, uz) and +y."""
    cx, cy, cz = c
    pts = [(cx + u[0] * r * math.cos(t), cy + r * math.sin(t), cz + u[1] * r * math.cos(t))
           for t in (math.pi * k / n for k in range(n + 1))]
    for p0, p1 in zip(pts, pts[1:]):
        m.tri(c, p0, p1, colour, out=out)


def _arches(m, x0, x1, n, y0, y1, z, colour, facing=-1):
    """n dark round-headed openings evenly across [x0, x1] on the plane z (front = -z): the head adds half the
    opening's width above y1."""
    w = (x1 - x0) / n
    for k in range(n):
        a = x0 + w * (k + 0.16)
        b = x0 + w * (k + 0.84)
        prims.panel_z(m, a, b, y0, y1, z, colour, facing=facing)
        _semi(m, ((a + b) / 2, y1, z), (1.0, 0.0), (b - a) / 2, colour, (0, 0, facing))


def _belfry_tower(m, x, z, w, y0, y1, brick, stone, tile, cap_h, foot=None):
    """A Romanesque campanile: plain shaft, string courses, two stages of paired arched openings, tile pyramid.
    y0 is the grade the tower rises from (its proportions); the shaft runs on down to `foot` (the model's base)."""
    prims.box(m, x, z, w, w, y0 if foot is None else min(foot, y0), y1, brick)
    h = y1 - y0
    for frac in (0.14, 0.26, 0.42, 0.62, 0.80):                     # the cream courses that stripe the shaft
        prims.box(m, x, z, w + 0.35, w + 0.35, y0 + h * frac, y0 + h * frac + 0.5, stone)
    for lo, hi, n in ((0.64, 0.78, 2), (0.82, 0.96, 3)):
        for sx, sz, out in ((0, -1, (0, 0, -1)), (0, 1, (0, 0, 1)), (-1, 0, (-1, 0, 0)), (1, 0, (1, 0, 0))):
            span = w * 0.8
            for k in range(n):
                a = -span / 2 + span * (k + 0.18) / n
                b = -span / 2 + span * (k + 0.82) / n
                ya, yb = y0 + h * lo, y0 + h * hi - (b - a) * 0.5
                ar = (b - a) * 0.5
                if sz:
                    zz = z + sz * (w / 2 + 0.04)
                    m.quad((x + a, ya, zz), (x + b, ya, zz), (x + b, yb, zz), (x + a, yb, zz), DARK, out=out)
                    _semi(m, (x + (a + b) / 2, yb, zz), (1.0, 0.0), ar, DARK, out)
                else:
                    xx = x + sx * (w / 2 + 0.04)
                    m.quad((xx, ya, z + a), (xx, ya, z + b), (xx, yb, z + b), (xx, yb, z + a), DARK, out=out)
                    _semi(m, (xx, yb, z + (a + b) / 2), (0.0, 1.0), ar, DARK, out)
    hw = w / 2
    for a, b, o in (((x - hw, z - hw), (x + hw, z - hw), (0, -1)), ((x + hw, z + hw), (x - hw, z + hw), (0, 1)),
                    ((x - hw, z + hw), (x - hw, z - hw), (-1, 0)), ((x + hw, z - hw), (x + hw, z + hw), (1, 0))):
        wall_windows(m, a, b, y0 + h * 0.44, y0 + h * 0.60, o, bay=w, w=0.9, h=2.6, arch=0.45, rows=1, margin=0.5,
                     colour=DARK, round_arch=True)                                                                    # shaft lights
    prims.box(m, x, z, w + 0.8, w + 0.8, y1 - 0.5, y1, stone)                                       # cornice
    prims.frustum(m, x, z, (w + 0.8) * 0.72, 0.0, y1, y1 + cap_h, 4, tile, phase=math.pi / 4)
    return y1 + cap_h


def _row_reach(f, poly, lz):
    """(right, left) local x extent of the footprint along the row at local z = lz (the front range, not the
    centroid row through a courtyard)."""
    from shapely.geometry import LineString
    a, b = f.to_world(-400.0, lz), f.to_world(400.0, lz)
    hit = poly.intersection(LineString([a, b]))
    if hit.is_empty:
        return f.reach(1, 0), f.reach(-1, 0)
    rx, rz = f.world_dir(1, 0)
    xs = [(x - f.cx) * rx + (z - f.cz) * rz for g in getattr(hit, "geoms", [hit]) for x, z in g.coords]
    return max(0.0, max(xs)), max(0.0, -min(xs))


def royce_hall(poly, ground, body_top, params, stone, roof):
    """Heights in params are above the quad (`front_grade_m` above the model's base: the hall stands on the lowest
    terrain under its footprint, and the hill falls away behind it, so the front is that much higher)."""
    f = Frame(poly, params)
    brick, trim, tile = col(params, "brick_colour", BRICK), col(params, "stone_colour", STONE), col(params, "tile_colour", TILE)
    h = body_top - ground
    g = float(params.get("front_grade_m", 0.0))
    hf = h - g                                              # the facade's height above the quad
    m = Mesh()
    front = f.reach(0, -1)
    gap = float(params.get("tower_gap_m", 22.0))          # centre-to-centre of the twin towers
    tw = float(params.get("tower_w_m", 8.0))
    th = g + float(params.get("tower_m", 30.0))
    zt = -front + tw * 0.35                                 # towers stand a little proud of the front
    for sx in (-1, 1):
        _belfry_tower(m, sx * gap / 2, zt, tw, g, th, brick, trim, tile, float(params.get("cap_m", 3.6)), foot=0.0)
    # the portal block between the towers: triple arches, a gallery of small arches, a tile gable
    pw = gap - tw
    zf = -front + 0.6
    ph = h + float(params.get("portal_extra_m", 4.0))
    prims.box(m, 0, zf + 3.0, pw, 6.0, 0.0, ph, brick)
    prims.box(m, 0, zf - 0.05, pw, 0.4, 0.0, g + hf * 0.48, trim, top=False)    # cream stone ground storey
    _arches(m, -pw / 2 + 0.8, pw / 2 - 0.8, 3, g + 0.3, g + hf * 0.42, zf - 0.3, DARK)
    prims.box(m, 0, zf - 0.1, pw, 0.5, g + hf * 0.55, g + hf * 0.55 + 0.4, trim)
    _arches(m, -pw / 2 + 1.0, pw / 2 - 1.0, 7, g + hf * 0.60, g + hf * 0.82, zf - 0.04, DARK)
    prims.gable(m, -pw / 2 - 0.2, pw / 2 + 0.2, zf - 0.3, zf + 6.0, ph, ph + pw * 0.24, brick, tile,
                ridge_axis="z")
    prims.box(m, 0, zf - 0.2, pw + 0.4, 0.6, ph - 0.5, ph, trim)
    # ground-floor arcade along the front of the wings
    reach_r, reach_l = _row_reach(f, poly, -front + 3.0)
    for sx, reach in ((1, reach_r), (-1, reach_l)):
        x0, x1 = sx * (gap / 2 + tw / 2 + 0.5), sx * (reach - 1.0)
        a, b = min(x0, x1), max(x0, x1)
        if b - a > 6:
            lh = min(5.5, hf * 0.36)
            prims.box(m, (a + b) / 2, -front + 0.3, b - a, 0.6, 0.0, g + lh + 1.0, trim)   # the pale loggia
            _arches(m, a, b, max(3, int((b - a) / 3.4)), g + 0.3, g + lh, -front - 0.05, DARK)
    out = f.place(m, ground)
    _bands(out, poly, ground, ((0.0, 1.2), (g + hf * 0.52, g + hf * 0.52 + 0.6), (h - 0.7, h)), trim)
    fx, fz = f.world_dir(0, -1)
    on_front = lambda mx, mz, o: o[0] * fx + o[1] * fz > 0.8          # the loggia covers the front ground storey
    if g > 4.0:                                                        # the lower floor down the hill behind
        footprint_windows(out, poly, ground + 1.5, ground + g - 0.5, skip=on_front, bay=4.0, w=1.4, h=2.2, rows=1)
    footprint_windows(out, poly, ground + g + 1.5, ground + g + hf * 0.5, skip=on_front, bay=4.0, w=1.4, h=2.2, rows=1)
    footprint_windows(out, poly, ground + g + hf * 0.56, ground + h - 1.2, bay=6.0, w=2.0, h=3.6, arch=1.0, rows=1,
                      round_arch=True)
    body_roof(out, poly, body_top, float(params.get("roof_rise_m", 3.5)), tile, brick)    # tile over the halls
    return out


def powell(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick, trim, tile = col(params, "brick_colour", BRICK), col(params, "stone_colour", STONE), col(params, "tile_colour", TILE)
    h = body_top - ground
    g = float(params.get("front_grade_m", 0.0))             # front terrain above the base (see royce_hall)
    hf = h - g
    m = Mesh()
    zr = float(params.get("rotunda_z_m", -f.reach(0, -1) * 0.45))     # rotunda centre, local z (front = -z)
    r = float(params.get("drum_r_m", 8.5))
    y = h + 1.0
    drum_top = h + float(params.get("drum_m", 9.0))
    prims.frustum(m, 0, zr, r, r, h - 0.5, drum_top, 8, brick, cap=False)
    prims.frustum(m, 0, zr, r * 1.05, r * 1.05, drum_top - 0.5, drum_top, 8, trim, cap=False)
    for k in range(8):                                          # an arched window in each face of the drum
        a0, a1 = 2 * math.pi * k / 8 + math.pi / 8, 2 * math.pi * (k + 1) / 8 + math.pi / 8
        am = (a0 + a1) / 2
        cx, cz = math.cos(am) * r * 0.93, zr + math.sin(am) * r * 0.93
        tx, tz = -math.sin(am), math.cos(am)
        hw = r * 0.22
        y0, y1 = y + 1.2, drum_top - 2.4
        p = [(cx - tx * hw, y0, cz - tz * hw), (cx + tx * hw, y0, cz + tz * hw), (cx + tx * hw, y1, cz + tz * hw),
             (cx - tx * hw, y1, cz - tz * hw)]
        m.quad(*p, DARK, out=(math.cos(am), 0, math.sin(am)))
        _semi(m, (cx, y1, cz), (tx, tz), hw, DARK, (math.cos(am), 0, math.sin(am)))
    roof_top = drum_top + float(params.get("drum_roof_m", 4.5))
    prims.frustum(m, 0, zr, r * 1.08, r * 0.42, drum_top, roof_top, 8, tile)
    lr = r * 0.42
    lan_top = roof_top + float(params.get("lantern_m", 4.0))
    prims.frustum(m, 0, zr, lr, lr, roof_top, lan_top, 8, brick, cap=False)
    for k in range(8):
        am = 2 * math.pi * (k + 0.5) / 8 + math.pi / 8
        cx, cz = math.cos(am) * lr * 1.01, zr + math.sin(am) * lr * 1.01
        tx, tz = -math.sin(am), math.cos(am)
        hw = lr * 0.26
        p = [(cx - tx * hw, roof_top + 0.8, cz - tz * hw), (cx + tx * hw, roof_top + 0.8, cz + tz * hw),
             (cx + tx * hw, lan_top - 1.0, cz + tz * hw), (cx - tx * hw, lan_top - 1.0, cz - tz * hw)]
        m.quad(*p, DARK, out=(math.cos(am), 0, math.sin(am)))
    prims.frustum(m, 0, zr, lr * 1.15, 0.0, lan_top, lan_top + float(params.get("lantern_cap_m", 3.0)), 8, tile)
    # the entrance: a gabled brick frontispiece with three tall arches
    fw = float(params.get("portal_w_m", 16.0))
    zf = -f.reach(0, -1)
    prims.box(m, 0, zf + 1.5, fw, 3.0, 0.0, h + 1.0, brick)
    _arches(m, -fw / 2 + 1.0, fw / 2 - 1.0, 3, g + 0.3, g + hf * 0.55, zf - 0.05, DARK)
    prims.box(m, 0, zf - 0.1, fw, 0.5, g + hf * 0.62, g + hf * 0.62 + 0.4, trim)
    _arches(m, -fw / 2 + 1.5, fw / 2 - 1.5, 5, g + hf * 0.68, g + hf * 0.86, zf - 0.05, DARK)
    prims.gable(m, -fw / 2 - 0.3, fw / 2 + 0.3, zf - 0.3, zf + 3.0, h + 1.0, h + 1.0 + fw * 0.24, brick, tile, ridge_axis="z")
    out = f.place(m, ground)
    # Powell's cream-and-brick striped ground storey, the arcaded string course and the cornice
    _bands(out, poly, ground, ((0.0, g + 1.3), (g + hf * 0.36, g + hf * 0.36 + 0.9), (h - 0.7, h)), trim)
    # small square ground-storey windows, tall round-headed reading-room windows above (photo 09)
    footprint_windows(out, poly, ground + g + 1.6, ground + g + hf * 0.34, bay=3.6, w=1.3, h=2.4, rows=1)
    footprint_windows(out, poly, ground + g + hf * 0.42, ground + h - 1.0, bay=5.0, w=2.2, h=5.0, arch=1.1, rows=1,
                      round_arch=True)
    body_roof(out, poly, body_top, float(params.get("roof_rise_m", 4.0)), tile, brick)
    return out


def kerckhoff(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    cast = col(params, "stone_colour", "#CEC5B5")
    tile = col(params, "tile_colour", "#8E5A46")
    h = body_top - ground
    g = float(params.get("front_grade_m", 0.0))             # front terrain above the base (see royce_hall)
    m = Mesh()
    bw = float(params.get("bay_w_m", 12.0))                 # the crenellated central bay on the front
    zf = -f.reach(0, -1)
    prims.box(m, 0, zf + 2.0, bw, 4.0, 0.0, h + 4.0, cast * 1.03)
    for k in range(int(bw // 1.6)):
        prims.box(m, -bw / 2 + 0.8 + k * 1.6, zf + 0.25, 0.8, 0.5, h + 4.0, h + 5.0, cast)
    for sx in (-1, 1):
        prims.frustum(m, sx * (bw / 2 - 0.6), zf + 0.6, 0.7, 0.0, h + 4.0, h + 8.5, 4, cast)
    for k in range(3):                                      # tall gothic bay windows
        x = -bw / 2 + bw * (k + 0.5) / 3
        prims.panel_z(m, x - 1.2, x + 1.2, g + 3.0, h + 1.0, zf - 0.05, DARK * 1.5, arch=1.4)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.5, ground + h - 1.0, bay=3.2, storey=4.0, w=1.4, h=2.6, arch=0.7)  # rows run
    # from the base: on the downhill sides they are the lower floors, uphill the lowest rows go under the slope
    body_roof(out, poly, body_top, float(params.get("roof_rise_m", 6.0)), tile, cast, shape="gabled")
    return out


def janss_steps(p):
    """Brick flights with concrete landings down a hillside: local -z is downhill (yaw = the descent bearing).
    The flight rests on the terrain at its top (y=0) and descends `rise_m` over `length_m`."""
    m, cols = Mesh(), []
    w, L, rise = float(p.get("width_m", 16.0)), float(p.get("length_m", 80.0)), float(p.get("rise_m", 12.0))
    brick, conc = col(p, "colour", "#B47F6B"), col(p, "landing_colour", "#C9C0B2")
    flights = max(2, int(p.get("flights", 5)))
    per = L / flights
    for k in range(flights):
        z0 = -k * per
        y0 = -rise * k / flights
        steps = 10
        for s in range(steps):
            zz = z0 - per * 0.7 * (s + 0.5) / steps
            yy = y0 - rise / flights * (s + 1) / steps
            prims.box(m, 0, zz, w, per * 0.7 / steps + 0.02, yy - 0.6, yy + rise / flights / steps, brick)
        zl = z0 - per * 0.85
        prims.box(m, 0, zl, w, per * 0.3, y0 - rise / flights - 0.6, y0 - rise / flights, conc)
    return m, cols


MODELS = {"royce_hall": royce_hall, "powell": powell, "kerckhoff": kerckhoff}
STRUCTURES = {"janss_steps": janss_steps}
