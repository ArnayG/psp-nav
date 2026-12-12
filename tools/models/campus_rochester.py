"""University of Rochester landmark models (`type: model` in tools/campuses/rochester.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  rush_rhees  Rush Rhees Library (Gordon and Kaelber, 1930), closing the Eastman Quadrangle: a red-brick front range
        over a limestone ground storey under a low slate hip, the six-column limestone portico and pediment on the
        quad, and behind it the round tower: a brick base, a ring of columns, a windowed upper drum with a
        balustrade, and a columned lantern with a cupola and finial 186 ft (56.7 m) up. The flat-roofed stack
        additions behind keep the builder's body.
"""
import math

import shapely.affinity
import shapely.geometry

from models import prims
from models.campus_kit import Frame, body_roof, col, fit_rect, footprint_windows, outline_parapet, portico, steps
from zone_common import Mesh

GLASS = (0.16, 0.18, 0.22)


def _rect(f, x0, x1, z0, z1):
    """A local-frame rectangle as a zone-coordinate polygon (for body_roof)."""
    r = shapely.geometry.box(x0, z0, x1, z1)
    r = shapely.affinity.rotate(r, f.yaw, origin=(0, 0))
    return shapely.affinity.translate(r, f.cx, f.cz)


def _ring(m, cx, cz, r, y0, y1, n, colour, sides=6, cr=0.38):
    """n shafts of radius cr standing on a circle of radius r (a drum's columns, piers or a balustrade's urns)."""
    for k in range(n):
        a = 2 * math.pi * k / n
        prims.frustum(m, cx + math.cos(a) * r, cz + math.sin(a) * r, cr, cr * 0.88, y0, y1, sides, colour, cap=False)


def rush_rhees(poly, ground, body_top, params, stone, roof):
    """Rush Rhees Library (ref 01, from the Eastman Quadrangle): brick front range with limestone ground storey and
    cornice, slate hip; a projecting limestone portico of six columns standing on the ground storey, an entablature
    and a pediment; behind it the round tower in stages to 56.7 m."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#94503E")
    lime = col(params, "stone_colour", "#DDD6C6")
    slate = col(params, "roof_colour", "#4E5458")
    h = body_top - ground
    front = f.reach(0, -1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    range_d = float(params.get("range_depth_m", 20.0))
    rise = float(params.get("roof_rise_m", 4.5))
    zm = Mesh()
    # the front range's hip on the rectangle fitted to the footprint: the plan's front bump (the portico bay) stands
    # 3 m proud of the wings and the courts notch its back corners, so the bare span rectangle hung 1.9 m in the air
    lp = shapely.affinity.rotate(shapely.affinity.translate(poly, -f.cx, -f.cz), -f.yaw, origin=(0, 0))
    rx0, rx1, rz0, rz1 = fit_rect(lp, -half, half, -front, -front + range_d)
    body_roof(zm, _rect(f, rx0, rx1, rz0, rz1), body_top, rise, slate, brick)
    footprint_windows(zm, poly, ground + 5.6, body_top - 1.6, min_edge=8.0, bay=4.2, storey=6.0, w=1.9, h=4.6,
                      colour=GLASS)
    ex, ez = f.world_dir(1, 0), f.world_dir(0, 1)

    def in_range(x, z):                                               # zone point -> on the front range's walls
        return (x - f.cx) * ez[0] + (z - f.cz) * ez[1] < -front + range_d
    gs = float(params.get("ground_storey_m", 5.0))                    # the limestone ground storey and cornice,
    outline_parapet(zm, poly, ground, gs, lime, keep=in_range, proud=0.08, inner=False)   # on the outline's walls
    outline_parapet(zm, poly, body_top - 1.2, 1.2, lime * 1.04, keep=in_range, proud=0.4, inner=False)
    m = Mesh()
    pw = float(params.get("portico_w_m", 21.0))                       # the portico on the ground storey
    depth = float(params.get("portico_depth_m", 3.2))
    prims.box(m, 0, -front - depth / 2, pw + 1.0, depth, 0.0, gs, lime * 0.97)
    for k in (-1, 0, 1):                                              # its three doors
        prims.panel_z(m, k * 4.2 - 1.0, k * 4.2 + 1.0, 0.4, 3.6, -front - depth - 0.05, (0.36, 0.22, 0.16))
    portico(m, pw, -front, depth, int(params.get("columns", 6)), h - gs - 2.6, lime, roof=slate, pediment=True,
            y0=gs)
    steps(m, pw * 0.6, -front - depth, 3.0, 0.6, 3, lime * 0.95)
    # the round tower behind the front range
    tz = -front + float(params.get("tower_back_m", 24.0))
    r = float(params.get("tower_r_m", 7.0))
    top = float(params.get("tower_top_m", 56.7))
    s = top / 56.7
    base = h + rise * 0.3 + 3.0 * s
    prims.frustum(m, 0, tz, r * 1.02, r * 1.02, h - 0.5, base, 20, brick, cap=False)
    prims.frustum(m, 0, tz, r * 1.08, r * 1.08, base - 0.6, base, 20, lime, cap=True)
    cols = base + 7.4 * s                                             # the colonnade round a dark loggia
    prims.frustum(m, 0, tz, r * 0.82, r * 0.82, base, cols, 14, GLASS, cap=False)
    _ring(m, 0, tz, r * 0.98, base, cols, int(params.get("drum_columns", 20)), lime)
    ent = cols + 1.4 * s
    prims.frustum(m, 0, tz, r * 1.08, r * 1.08, cols, ent, 20, lime * 1.04, cap=True)
    drum = ent + 6.4 * s                                              # the upper drum: brick, windows, stone piers
    r2 = r * 0.86
    prims.frustum(m, 0, tz, r2, r2, ent, drum, 16, brick, cap=False)
    _ring(m, 0, tz, r2 + 0.05, ent, drum, 16, lime, sides=4, cr=0.42)
    _ring(m, 0, tz, r2 + 0.02, ent + 1.6 * s, drum - 1.4 * s, 16, GLASS, sides=4, cr=0.55)
    prims.frustum(m, 0, tz, r2 * 1.1, r2 * 1.1, drum, drum + 0.9 * s, 16, lime * 1.04, cap=True)
    _ring(m, 0, tz, r2 * 1.04, drum + 0.9 * s, drum + 2.0 * s, 12, lime, sides=4, cr=0.35)   # balustrade urns
    att = drum + 3.2 * s                                              # the stepped attic up to the lantern
    prims.frustum(m, 0, tz, r2 * 0.82, r2 * 0.55, drum + 0.9 * s, att, 16, lime * 0.98, cap=True)
    rl = r * 0.36
    lan = att + 5.4 * s                                               # the columned lantern, cupola and finial
    prims.frustum(m, 0, tz, rl * 0.7, rl * 0.7, att, lan, 8, GLASS, cap=False)
    _ring(m, 0, tz, rl, att, lan, 8, lime, cr=0.26)
    prims.frustum(m, 0, tz, rl * 1.15, rl * 1.15, lan, lan + 0.7 * s, 10, lime * 1.04, cap=True)
    cup = lan + 0.7 * s
    prims.dome(m, 0, tz, rl * 0.95, cup, 2.6 * s, 10, 3, lime)
    prims.frustum(m, 0, tz, 0.35, 0.05, cup + 2.4 * s, top, 6, lime * 1.05)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def _lancet(w, ys, a, seg=6):
    """The pointed profile y = ys + a * sqrt(1 - |x| / w) from x = -w to w (vertical at the springing, a point at the
    apex) as (x, y) pairs."""
    xs = [-w + w * (k / seg) ** 0.8 for k in range(seg)] + [0.0] + [w - w * (k / seg) ** 0.8 for k in range(seg - 1, -1, -1)]
    return [(x, ys + a * math.sqrt(max(0.0, 1 - abs(x) / w))) for x in xs]


def _vault(m, w, ys, a, l, shell, lattice, frame, along="z", diamond=False):
    """A pointed barrel vault of half-width w (springing ys, rise a) and half-length l, its two ends filled with a
    dark pointed window crossed by light mullions and transoms (Interfaith Chapel's concrete lattice)."""
    prof = _lancet(w, ys, a)

    def P(u, y, v):                        # profile coordinate u, height y, axial v -> local (x, y, z)
        return (u, y, v) if along == "z" else (v, y, u)

    for (u0, y0), (u1, y1) in zip(prof, prof[1:]):
        nu = 1.0 if u0 + u1 > 0 else -1.0
        out = (nu, 1.0, 0.0) if along == "z" else (0.0, 1.0, nu)
        m.quad(P(u0, y0, -l), P(u1, y1, -l), P(u1, y1, l), P(u0, y0, l), shell, out=out)
    for e in (-1, 1):
        v = e * (l + 0.04)
        out = (0, 0, e) if along == "z" else (e, 0, 0)
        for (u0, y0), (u1, y1) in zip(prof, prof[1:]):
            m.tri(P(0.0, ys, v), P(u0, y0, v), P(u1, y1, v), lattice, out=out)
        v2 = e * (l + 0.1)
        if diamond:                                                  # the criss-cross concrete lattice (ref 02)
            def inside(u, y):
                return ys <= y <= ys + a * math.sqrt(max(0.0, 1 - abs(u) / w)) - 0.2 and abs(u) <= w - 0.2
            n = 7
            for sl in (1.0, -1.0):                                   # bars at about 60 deg either way
                k_ = sl * 0.58                                       # du/dy
                for i in range(-n - 3, n + 4):
                    c = i * 2 * w / n                                # u at the springing line
                    ts = [ys + (a * 1.2) * j / 40 for j in range(41)]
                    pts = [(c + k_ * (y - ys), y) for y in ts if inside(c + k_ * (y - ys), y)]
                    if len(pts) < 2:
                        continue
                    (ua, ya), (ub, yb) = pts[0], pts[-1]
                    hw = 0.13
                    m.quad(P(ua - hw, ya, v2), P(ua + hw, ya, v2), P(ub + hw, yb, v2), P(ub - hw, yb, v2), frame, out=out)
            continue
        for k in range(-3, 4):                                       # mullions up to the arch
            u = k * w / 4
            yt = ys + a * math.sqrt(max(0.0, 1 - abs(u) / w)) - 0.3
            m.quad(P(u - 0.16, ys, v2), P(u + 0.16, ys, v2), P(u + 0.16, yt, v2), P(u - 0.16, yt, v2), frame, out=out)
        for j in range(1, 4):                                         # transoms
            y = ys + a * j / 4
            uw = w * (1 - ((y - ys) / a) ** 2) - 0.2
            m.quad(P(-uw, y - 0.14, v2), P(uw, y - 0.14, v2), P(uw, y + 0.14, v2), P(-uw, y + 0.14, v2), frame, out=out)


def interfaith_chapel(poly, ground, body_top, params, stone, roof):
    """Interfaith Chapel (1970, on the Genesee; ref 02, east entrance): a square red-brick base with a smooth concrete
    frieze over the entrance, crowned by two crossing pointed concrete vaults whose four ends are tall pointed
    lattice windows."""
    f = Frame(poly, params)
    concrete = col(params, "stone_colour", "#C9C4B8")
    h = body_top - ground
    half = min(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1))
    m = Mesh()
    w = half * float(params.get("vault_half_frac", 0.55))
    band = float(params.get("frieze_m", 2.4))
    prims.box(m, 0, 0, half * 1.5, half * 1.5, h - 0.3, h + band, concrete)     # the frieze block under the crown
    ys = h + band
    rise = float(params.get("crown_m", 11.0))
    l = half * 0.62
    for along in ("z", "x"):
        _vault(m, w, ys, rise, l, concrete, GLASS, concrete * 1.06, along=along,
               diamond=params.get("lattice") == "diamond")
    if params.get("entrance_floor_m") is not None:
        _entrance(m, f, w, h, band, float(params["entrance_floor_m"]), concrete, half)
    out = f.place(m, ground)
    return out


def _entrance(m, f, w, h, band, floor, concrete, half):
    """The east entrance (ref 02): the frieze carried forward to the wall face over a screen of three door pairs
    between pale lattice panels; `floor` is the entrance's ground above the model's (low, river-side) ground."""
    zf = f.reach(0, -1)
    zb = half * 0.75
    if zf > zb + 0.3:                                                 # the frieze over the doors, out to the face
        prims.box(m, 0, -(zb + zf) / 2 - 0.15, 2 * w * 1.1, zf - zb + 0.3, h - 0.3, h + band, concrete)
        prims.box(m, 0, -zf - 0.2, 2 * w * 1.3, 0.6, h - 0.6, h - 0.1, concrete * 0.96)   # the lower step either side
    z = -zf - 0.06
    out = (0, 0, -1)
    y0, y1 = floor, h - 0.3
    if y1 - y0 < 2.5:
        return
    m.quad((-w, y0, z), (w, y0, z), (w, y1, z), (-w, y1, z), GLASS, out=out)
    pale = concrete * 1.1
    wood = (0.42, 0.29, 0.19)
    z2 = z - 0.05
    dw = 2 * w / 7
    for k in range(7):                                                # panel, door, panel, door, panel, door, panel
        xa, xb = -w + k * dw + 0.1, -w + (k + 1) * dw - 0.1
        if k % 2:
            yt = min(y1 - 0.4, y0 + 3.2)
            m.quad((xa, y0, z2), (xb, y0, z2), (xb, yt, z2), (xa, yt, z2), wood, out=out)
        else:
            for j in range(4):                                        # the lattice slats
                x = xa + (xb - xa) * (j + 0.5) / 4
                m.quad((x - 0.07, y0, z2), (x + 0.07, y0, z2), (x + 0.07, y1, z2), (x - 0.07, y1, z2), pale, out=out)


MODELS = {"rush_rhees": rush_rhees, "interfaith_chapel": interfaith_chapel}
