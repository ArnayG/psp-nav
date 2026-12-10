"""Columbia University landmark models (`type: model` in tools/campuses/columbia.yaml).

Our own low-poly geometry from public facts and aerial photos: McKim, Mead & White, 1890s-1930s.
  low_library   Greek-cross limestone library on a terrace: square attic, stepped drum, low saucer dome
                (Pantheon-like, granite-grey), 10 Ionic columns across the south portico with a flat attic.
  butler        long limestone library: 14 Ionic columns along the South Lawn front over a rusticated base,
                attic storey above the colonnade.
  st_pauls      salmon-brick Latin-cross chapel: copper-green gabled arms, octagonal drum and dome with a lantern
                at the crossing, a portico on the entrance front.
  mck_hall      the College Walk classroom halls (Hamilton, Kent): pale limestone over a granite plinth and a
                rusticated base, string course, frieze and deep cornice, copper hipped roof with chimneys,
                regular window bays (round-headed on the ground floor), an entrance portico or doorway.
Structures: college_walk_gate (granite pylons, open iron gates, railings to the building line) and alma_mater
(the seated bronze figure on her granite pedestal at the foot of Low Steps).
"""
import math

from shapely.geometry import Point

from models import prims
from models.campus_kit import DARK, GLASS, Frame, body_roof, col, drum_dome, footprint_windows, portico, steps, wall_windows
from zone_common import Mesh


def _front_skip(f, half_w, depth=40.0):
    """skip(mid_x, mid_z, out) for footprint_windows: the front edges within half_w of the axis."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w and dx * fx + dz * fz > 0
    return skip


def low_library(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "stone_colour", "#D3CBBA")
    dome_c = col(params, "dome_colour", "#A9A699")
    h = body_top - ground
    half = min(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1))
    front = f.reach(0, -1)
    a = half * 1.05                                         # attic square over the crossing
    prims.box(m, 0, 0, a, a, h - 0.2, h + 4.0, lime * 0.97)
    prims.box(m, 0, 0, a + 1.0, a + 1.0, h + 3.4, h + 4.0, lime * 1.04)
    r = a * 0.47
    y = h + 4.0
    for k, (rr, hh) in enumerate(((r * 1.02, 1.6), (r * 0.98, 1.3), (r * 0.93, 1.1))):   # stepped rings
        prims.frustum(m, 0, 0, rr, rr, y, y + hh, 24, dome_c * (1.04 - 0.03 * k), cap=False)
        prims.frustum(m, 0, 0, rr, rr * 0.95 if k < 2 else 0.0, y + hh, y + hh, 24, dome_c, cap=False)
        y += hh
    prims.dome(m, 0, 0, r * 0.93, y, float(params.get("dome_rise_m", 8.5)), 24, 4, dome_c)
    # the south portico: 10 Ionic columns, flat attic (no pediment), deep porch
    pw = float(params.get("portico_width_m", min(34.0, half * 1.25)))
    col_h = min(h * 0.62, 12.5)
    portico(m, pw, -front + 0.2, 6.0, int(params.get("portico_columns", 10)), col_h, lime, pediment=False,
            y0=0.0)
    prims.box(m, 0, -front - 3.0 + 0.2, pw + 0.4, 6.0, col_h + 1.9, col_h + 4.2, lime * 0.98)   # attic over the porch
    # the dark doorway wall behind the columns
    m.quad((-pw / 2 + 2, 0.4, -front - 0.05), (pw / 2 - 2, 0.4, -front - 0.05), (pw / 2 - 2, col_h - 0.5, -front - 0.05),
           (-pw / 2 + 2, col_h - 0.5, -front - 0.05), DARK * 1.4, out=(0, 0, -1))
    # Low Steps: a wide flight down from the portico terrace
    sw = float(params.get("steps_width_m", pw + 14))
    steps(m, sw, -front - 6.0, float(params.get("steps_depth_m", 9.0)), float(params.get("steps_rise_m", 2.2)), 7,
          col(params, "steps_colour", "#C4B7A6"))
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.5, ground + h - 3.5, skip=_front_skip(f, pw / 2 + 1.5), bay=7.5,
                      rows=2, w=1.7, h=3.6, colour=GLASS * 0.9, margin=3.0)
    return out


def butler(poly, ground, body_top, params, stone, roof):
    """height_m is the main block to the cornice over the colonnade storey; the set-back attic storey rises to
    `top_m` (OSM 31.4 m)."""
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "stone_colour", "#D6CEBD")
    granite = col(params, "granite_colour", "#A9A59B")
    roof_c = col(params, "roof_colour", "#C8C2B4")
    h = body_top - ground
    front = f.reach(0, -1)
    wide = f.reach(1, 0) + f.reach(-1, 0)
    span = float(params.get("colonnade_width_m", min(wide - 30, 70)))
    base = float(params.get("base_m", 6.5))
    col_h = float(params.get("column_m", 13.0))
    n = int(params.get("columns", 14))
    zf = -front
    # granite plinth and the string course over the rusticated ground storey, the whole front
    prims.box(m, 0, zf - 0.2, wide, 0.4, 0, 1.0, granite)
    prims.box(m, 0, zf - 0.3, wide + 0.4, 0.6, base - 0.55, base, lime * 1.06)
    # the colonnade standing proud of the facade, the balcony slab and the entablature with the names frieze
    r = 0.62
    z = zf - 1.6
    for k in range(n):
        x = -span / 2 + span * k / (n - 1)
        prims.box(m, x, z, 1.5, 1.5, base, base + 0.5, lime * 0.98)
        prims.frustum(m, x, z, r, r * 0.86, base + 0.5, base + col_h, 8, lime * 1.03, cap=False)
        prims.box(m, x, z, 1.7, 1.7, base + col_h - 0.55, base + col_h, lime * 1.07)
    prims.box(m, 0, zf - 1.5, span + 3, 3.2, base - 0.6, base, lime * 1.05)                    # balcony slab
    e0, e1 = base + col_h, base + col_h + 2.4
    prims.box(m, 0, zf - 1.5, span + 3, 3.2, e0, e1, lime * 1.07)                             # entablature
    prims.box(m, 0, zf - 1.6, span + 3.6, 3.6, e1 - 0.35, e1, lime * 1.12)                    # its cornice
    names = ("HOMER", "HERODOTUS", "SOPHOCLES", "PLATO", "ARISTOTLE", "DEMOSTHENES", "CICERO", "VERGIL")
    chars = sum(len(w) for w in names)
    gap = 1.6
    unit = (span - gap * (len(names) + 1)) / chars
    x = -span / 2 + gap
    zn = zf - 3.1 - 0.03
    for w in names:                            # the carved names: one dark line of lettering each
        L = unit * len(w) * 0.9
        m.quad((x, e0 + 0.85, zn), (x + L, e0 + 0.85, zn), (x + L, e0 + 1.4, zn), (x, e0 + 1.4, zn),
               DARK * 2.2, out=(0, 0, -1))
        x += unit * len(w) + gap
    m.quad((-span / 2, base, zf - 0.04), (span / 2, base, zf - 0.04), (span / 2, e0, zf - 0.04),
           (-span / 2, e0, zf - 0.04), DARK * 1.6, out=(0, 0, -1))                              # shadowed wall
    for k in range(n - 1):                     # tall reading-room windows between the columns
        x = -span / 2 + span * (k + 0.5) / (n - 1)
        hw = span / (n - 1) * 0.28
        m.quad((x - hw, base + 0.8, zf - 0.08), (x + hw, base + 0.8, zf - 0.08),
               (x + hw, e0 - 0.8, zf - 0.08), (x - hw, e0 - 0.8, zf - 0.08), GLASS * 0.8, out=(0, 0, -1))
    # main cornice at the body top; the roof slab between it and the attic
    prims.box(m, 0, 0, wide + 1.4, 2 * front + 1.4, h - 0.9, h, lime * 1.06, top_col=roof_c)
    a, b = (-wide / 2 + 1, zf), (wide / 2 - 1, zf)
    wall_windows(m, a, b, 1.3, base - 1.0, (0, -1), bay=3.4, rows=1, w=1.4, h=2.4, colour=GLASS)
    m.quad((-1.7, 1.0, zf - 0.07), (1.7, 1.0, zf - 0.07), (1.7, 4.8, zf - 0.07), (-1.7, 4.8, zf - 0.07),
           DARK * 1.2, out=(0, 0, -1))
    prims.box(m, 0, zf - 0.25, 5.0, 0.5, 4.8, 5.5, lime * 1.08)                                 # door hood
    y_up = e1 + 0.6                            # the storey over the entablature, up to the cornice
    if h - 1.2 - y_up > 2.0:
        wall_windows(m, a, b, y_up, h - 1.2, (0, -1), bay=3.4, rows=1, w=1.5, h=2.6, colour=GLASS)
    # the end pavilions beyond the colonnade: tall round-headed windows at the reading-room level
    for sgn in (-1, 1):
        x0, x1 = span / 2 + 2.0, wide / 2 - 1.0
        if x1 - x0 > 3.0:
            wa, wb = ((x0, zf), (x1, zf)) if sgn > 0 else ((-x1, zf), (-x0, zf))
            wall_windows(m, wa, wb, base + 1.0, base + col_h - 1.0, (0, -1), bay=4.6, rows=1, w=2.4, h=7.0,
                         arch=1.2, round_arch=True, colour=GLASS, margin=0.6)
    # the set-back attic storey: small square lights, its own cornice
    top = float(params.get("top_m", h + 5.4))
    if top - h > 2.0:
        aw, ad = wide - float(params.get("attic_inset_m", 10.0)), 2 * front - 9.0
        prims.box(m, 0, 0.5, aw, ad, h - 0.1, top - 0.5, lime * 0.97, top_col=roof_c)
        prims.box(m, 0, 0.5, aw + 0.9, ad + 0.9, top - 0.6, top, lime * 1.06, top_col=roof_c)
        za = 0.5 - ad / 2
        wall_windows(m, (-aw / 2, za), (aw / 2, za), h + 0.6, top - 0.9, (0, -1), bay=3.4, rows=1, w=1.2,
                     h=1.4, colour=GLASS, margin=1.5)
        wall_windows(m, (aw / 2, -za + 1.0), (-aw / 2, -za + 1.0), h + 0.6, top - 0.9, (0, 1), bay=3.4, rows=1,
                     w=1.2, h=1.4, colour=GLASS, margin=1.5)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.0, ground + h - 1.2, skip=_front_skip(f, wide / 2 + 2), bay=3.6,
                      storey=4.2, w=1.3, h=2.0, colour=GLASS)
    return out


def st_pauls(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    brick = col(params, "brick_colour", "#A67862")
    lime = col(params, "stone_colour", "#D2C8B4")
    copper = col(params, "roof_colour", "#7E9C88")
    dome_c = col(params, "dome_colour", "#8E8F70")
    h = body_top - ground
    L = f.reach(0, -1) + f.reach(0, 1)
    W = f.reach(1, 0) + f.reach(-1, 0)
    zc = (f.reach(0, 1) - f.reach(0, -1)) / 2
    arm = min(W, L) * 0.42                       # arm width of the cross
    rise = arm * 0.32
    prims.gable(m, -arm / 2, arm / 2, -f.reach(0, -1), f.reach(0, 1), h, h + rise, brick, copper, ridge_axis="z")
    prims.gable(m, -W / 2, W / 2, zc - arm / 2, zc + arm / 2, h, h + rise, brick, copper, ridge_axis="x")
    r = arm * 0.48
    prims.box(m, 0, zc, arm, arm, h, h + rise + 1.0, brick)
    top = drum_dome(m, 0, zc, r, h + rise + 1.0, float(params.get("drum_m", 6.0)), float(params.get("dome_rise_m", 6.5)),
                    brick, dome_c, n=16, lantern=0.22, lantern_col=lime, drum_sides=8)
    portico(m, min(arm * 1.05, 16), -f.reach(0, -1) + 0.2, 4.5, 6, min(h * 0.6, 9.0), lime, roof=copper, pediment=True)
    del top
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 2.0, ground + h - 1.5, skip=_front_skip(f, 9.0), bay=5.5, rows=1, w=1.8,
                      h=max(3.0, h - 5.0), arch=0.9, colour=GLASS, margin=1.5)
    return out


def _bands(m, poly, specs):
    """Horizontal mouldings round a footprint (zone coords): specs [(y0, y1, proud_m, colour)]. Each edge gets
    a face set `proud` out (stretched by it at both ends so square corners close), a ledge on top and a soffit
    under it."""
    from shapely.geometry.polygon import orient
    for p in getattr(poly, "geoms", [poly]):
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
                if o > 0.3:
                    m.quad((ax, y0, az), (bx, y0, bz), (p1[0], y0, p1[1]), (p0[0], y0, p0[1]), c * 0.7,
                           out=(0, -1, 0))


def mck_hall(poly, ground, body_top, params, stone, roof):
    """height_m is the body to the cornice; `roof_m` the copper hip's rise above it."""
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "stone_colour", "#D9D1C0")
    granite = col(params, "granite_colour", "#9E9A91")
    copper = col(params, "roof_colour", "#7FA596")
    chim = col(params, "chimney_colour", "#CFC6B3")
    h = body_top - ground
    base = float(params.get("base_m", 5.0))
    rise = float(params.get("roof_m", 4.5))
    front = f.reach(0, -1)
    zf = -front
    pw = float(params.get("portico_width_m", 12.0))
    nc = int(params.get("portico_columns", 0))
    if nc:
        ch = float(params.get("column_m", 8.5))
        top = portico(m, pw, zf + 0.2, float(params.get("portico_depth_m", 3.2)), nc, ch, lime * 1.04,
                      pediment=False, y0=0.6)
        prims.box(m, 0, zf - 1.4, pw + 0.8, 2.8, top, top + 1.1, lime * 1.06)          # balustrade / attic
        steps(m, pw + 2, zf - 3.2, 2.4, 0.6, 3, granite * 1.1)
    else:
        prims.box(m, 0, zf - 0.35, 6.0, 0.7, 0.0, base + 0.6, lime * 1.07)              # frontispiece
        prims.box(m, 0, zf - 0.6, 6.8, 1.2, base + 0.6, base + 1.3, lime * 1.1)
    m.quad((-1.4, 0.6, zf - (0.75 if not nc else 0.06)), (1.4, 0.6, zf - (0.75 if not nc else 0.06)),
           (1.4, 4.0, zf - (0.75 if not nc else 0.06)), (-1.4, 4.0, zf - (0.75 if not nc else 0.06)),
           DARK * 1.2, out=(0, 0, -1))                                                    # the doorway
    # the front's ground floor either side of the entrance (footprint_windows below skips that edge)
    hw = (pw / 2 + 0.5) if nc else 3.6
    for x0, x1 in ((-f.reach(-1, 0) + 0.8, -hw), (hw, f.reach(1, 0) - 0.8)):
        if x1 - x0 > 2.5:
            wall_windows(m, (x0, zf - 0.15), (x1, zf - 0.15), 1.4, base - 0.4, (0, -1), bay=3.3, rows=1, w=1.3,
                         h=2.2, arch=0.55, round_arch=True, colour=GLASS, margin=0.6)
    # chimneys paired along the ridge
    long_z = f.reach(0, -1) + f.reach(0, 1) > f.reach(1, 0) + f.reach(-1, 0)
    half_l = (f.reach(0, -1) + f.reach(0, 1)) / 2 if long_z else (f.reach(1, 0) + f.reach(-1, 0)) / 2
    half_s = (f.reach(1, 0) + f.reach(-1, 0)) / 2 if long_z else (f.reach(0, -1) + f.reach(0, 1)) / 2
    for u in (-0.62, 0.62):
        for v in (-0.22, 0.22):
            lx, lz = (v * half_s, u * half_l) if long_z else (u * half_l, v * half_s)
            if f.poly.buffer(-2.0).contains(Point(*f.to_world(lx, lz))):
                prims.box(m, lx, lz, 1.4, 2.6, h - 0.5, h + rise * 0.85 + 1.4, chim)
                prims.box(m, lx, lz, 1.7, 2.9, h + rise * 0.85 + 1.4, h + rise * 0.85 + 1.8, chim * 1.05)
    out = f.place(m, ground)
    g = ground
    _bands(out, poly, [(g, g + 1.0, 0.25, granite), (g + 1.0, g + base, 0.15, lime * 0.93),
                       (g + base, g + base + 0.45, 0.4, lime * 1.06), (g + h - 2.2, g + h - 1.0, 0.2, lime * 1.03),
                       (g + h - 1.0, g + h, 0.85, lime * 1.1)])
    body_roof(out, poly, g + h, rise + 0.8, copper, lime)
    skip = _front_skip(f, pw / 2 + 0.5 if nc else 3.6)
    # windows set beyond the rusticated band: ground floor round-headed, upper storeys square
    footprint_windows(out, poly.buffer(0.15, join_style=2), g + 1.4, g + base - 0.4, skip=skip, bay=3.3, rows=1,
                      w=1.3, h=2.2, arch=0.55, round_arch=True, colour=GLASS)
    footprint_windows(out, poly, g + base + 0.8, g + h - 2.4, bay=3.3,
                      storey=float(params.get("storey_m", 3.8)), w=1.3, h=2.3, colour=GLASS)
    return out


MODELS = {"low_library": low_library, "butler": butler, "st_pauls": st_pauls, "mck_hall": mck_hall}


def sundial(p):
    """The 1914 Class sundial on College Walk: a round granite pedestal (the sphere it once carried is gone)."""
    m = Mesh()
    r, h = float(p.get("radius_m", 2.4)), float(p.get("height_m", 0.85))
    granite = col(p, "colour", "#8E8A84")
    prims.frustum(m, 0, 0, r * 1.08, r * 1.08, 0, 0.18, 16, granite * 0.92, cap=False)
    prims.frustum(m, 0, 0, r, r, 0.18, h - 0.12, 16, granite, cap=False)
    prims.frustum(m, 0, 0, r * 1.05, r * 1.05, h - 0.12, h, 16, granite * 1.06, cap=True)
    return m, [(Point(0, 0).buffer(r, quad_segs=4), h)]


def _seated(m, x, y, s, bz, attribute):
    """A seated robed bronze figure facing -z on a low block, scale s (1 = about 2.4 m seated): plinth block,
    seat, the robe falling over the shins, lap, torso, head, one forearm on the lap holding the attribute
    (an open book or a globe) and the other on the knee."""
    prims.box(m, x, 0.15 * s, 1.5 * s, 1.5 * s, y, y + 0.25 * s, bz * 0.85)
    y += 0.25 * s
    prims.box(m, x, 0.35 * s, 1.2 * s, 0.9 * s, y, y + 0.75 * s, bz * 0.92)                   # seat
    prims.box(m, x, -0.35 * s, 0.95 * s, 0.45 * s, y, y + 0.8 * s, bz)                       # robe over the shins
    prims.box(m, x, -0.05 * s, 0.95 * s, 0.85 * s, y + 0.75 * s, y + 1.05 * s, bz)           # lap
    prims.frustum(m, x, 0.3 * s, 0.4 * s, 0.26 * s, y + 1.05 * s, y + 1.95 * s, 6, bz)        # torso
    prims.frustum(m, x, 0.25 * s, 0.15 * s, 0.12 * s, y + 2.0 * s, y + 2.35 * s, 6, bz)       # head
    prims.box(m, x - 0.42 * s, -0.1 * s, 0.18 * s, 0.7 * s, y + 1.05 * s, y + 1.25 * s, bz * 1.05)   # forearms
    prims.box(m, x + 0.42 * s, -0.1 * s, 0.18 * s, 0.7 * s, y + 1.05 * s, y + 1.25 * s, bz * 1.05)
    if attribute == "globe":
        prims.frustum(m, x + 0.2 * s, -0.45 * s, 0.22 * s, 0.22 * s, y + 1.05 * s, y + 1.4 * s, 6, bz * 1.15)
        prims.frustum(m, x + 0.2 * s, -0.45 * s, 0.22 * s, 0.0, y + 1.4 * s, y + 1.55 * s, 6, bz * 1.15)
    else:
        prims.box(m, x, -0.45 * s, 0.6 * s, 0.35 * s, y + 1.05 * s, y + 1.15 * s, bz * 1.2)


def college_walk_gate(p):
    """A College Walk entrance (Broadway, Amsterdam): two tall granite pylons with a moulded cap and a crowning
    piece (bronze seated figures at Broadway, lanterns at Amsterdam) flank the open wrought-iron gates, and
    iron railings on a granite curb run out to the building line with a small pier at each end.
    Local -z faces the street (yaw = the walk's outward bearing)."""
    from shapely.geometry import box as sbox

    m, cols = Mesh(), []
    w = float(p.get("width_m", 30.0))
    op = float(p.get("opening_m", 13.0))
    ph = float(p.get("pylon_m", 6.2))
    pw = float(p.get("pylon_w_m", 2.6))
    stone = col(p, "stone_colour", "#C9C2B4")
    iron = col(p, "iron_colour", "#2B2E2B")
    bronze = col(p, "bronze_colour", "#5E5A44")
    lamp = col(p, "lamp_colour", "#F2E3B0")
    for sgn in (-1, 1):
        x = sgn * (op / 2 + pw / 2)
        prims.box(m, x, 0, pw + 0.6, pw + 0.6, 0, 0.7, stone * 0.9)
        prims.box(m, x, 0, pw, pw, 0.7, ph - 0.9, stone)
        prims.box(m, x, 0, pw + 0.5, pw + 0.5, ph - 0.9, ph - 0.5, stone * 1.07)
        prims.box(m, x, 0, pw + 0.2, pw + 0.2, ph - 0.5, ph, stone * 1.02)
        if p.get("figures"):                   # Keck's seated Letters (book) and Science (globe), facing the street
            _seated(m, x, ph, 0.72, bronze, "book" if sgn < 0 else "globe")
        else:
            prims.frustum(m, x, 0, 0.45, 0.3, ph, ph + 0.5, 8, bronze)
            prims.box(m, x, 0, 0.8, 0.8, ph + 0.5, ph + 1.6, lamp)
            prims.frustum(m, x, 0, 0.62, 0.0, ph + 1.6, ph + 2.1, 4, bronze, phase=math.pi / 4)
        cols.append((sbox(x - pw / 2 - 0.3, -pw / 2 - 0.3, x + pw / 2 + 0.3, pw / 2 + 0.3), ph))
        # the gate leaf swung open against the walk side (inward, +z), bars and rails
        hx = sgn * (op / 2 - 0.15)
        L = op / 2 * 0.92
        for y0, y1 in ((0.15, 0.35), (2.9, 3.1), (3.6, 3.75)):
            m.quad((hx, y0, 0.0), (hx, y0, L), (hx, y1, L), (hx, y1, 0.0), iron, out=(-sgn, 0, 0), two_sided=True)
        for k in range(1, 11):
            zb = L * k / 11
            yt = 3.6 + 0.5 * math.sin(math.pi * k / 11)
            m.quad((hx, 0.15, zb - 0.04), (hx, 0.15, zb + 0.04), (hx, yt, zb + 0.04), (hx, yt, zb - 0.04), iron,
                   out=(-sgn, 0, 0), two_sided=True)
        # railings out to the building line
        x0, x1 = sgn * (op / 2 + pw), sgn * (w / 2 - 0.6)
        lo, hi = min(x0, x1), max(x0, x1)
        if hi - lo > 1.5:
            prims.box(m, (lo + hi) / 2, 0, hi - lo, 0.6, 0, 0.55, stone * 0.92)
            m.quad((lo, 2.3, 0), (hi, 2.3, 0), (hi, 2.45, 0), (lo, 2.45, 0), iron, out=(0, 0, -1), two_sided=True)
            nb = int((hi - lo) / 0.45)
            for k in range(1, nb):
                xb = lo + (hi - lo) * k / nb
                m.quad((xb - 0.03, 0.55, 0), (xb + 0.03, 0.55, 0), (xb + 0.03, 2.55, 0), (xb - 0.03, 2.55, 0),
                       iron, out=(0, 0, -1), two_sided=True)
            xe = sgn * (w / 2 - 0.6)
            prims.box(m, xe, 0, 1.0, 1.0, 0, 2.9, stone)
            prims.box(m, xe, 0, 1.25, 1.25, 2.9, 3.2, stone * 1.06)
            cols.append((sbox(lo, -0.3, hi, 0.3), 2.5))
    return m, cols


def alma_mater(p):
    """Daniel Chester French's Alma Mater (1903): a robed woman seated on a throne, arms spread, a sceptre in
    her right hand and a book open on her lap, a laurel crown; bronze on a granite pedestal over steps.
    Local -z is the way she faces (down the Low Steps to College Walk)."""
    from shapely.geometry import box as sbox

    m = Mesh()
    pw, ph = float(p.get("plinth_w_m", 2.6)), float(p.get("plinth_m", 1.6))
    s = float(p.get("figure_m", 3.2)) / 3.2
    stone = col(p, "plinth_colour", "#B9B2A4")
    bz = col(p, "colour", "#6E6A4E")
    prims.box(m, 0, 0, pw + 1.4, pw + 1.6, 0, 0.3, stone * 0.92)
    prims.box(m, 0, 0, pw + 0.7, pw + 0.9, 0.3, 0.6, stone * 0.96)
    prims.box(m, 0, 0, pw, pw + 0.2, 0.6, ph - 0.25, stone)
    prims.box(m, 0, 0, pw + 0.3, pw + 0.5, ph - 0.25, ph, stone * 1.06)
    y = ph
    prims.box(m, 0, 0.35 * s, 1.9 * s, 1.5 * s, y, y + 0.95 * s, bz * 0.95)                    # throne seat
    prims.box(m, 0, 0.95 * s, 1.9 * s, 0.35 * s, y + 0.95 * s, y + 2.5 * s, bz * 0.9)          # throne back
    for sx in (-1, 1):
        prims.box(m, sx * 0.85 * s, 0.25 * s, 0.25 * s, 1.2 * s, y + 0.95 * s, y + 1.45 * s, bz * 0.92)  # arms
    prims.box(m, 0, -0.55 * s, 1.15 * s, 0.5 * s, y, y + 0.95 * s, bz)                         # robe over shins
    prims.box(m, 0, -0.2 * s, 1.15 * s, 0.9 * s, y + 0.95 * s, y + 1.3 * s, bz)                # lap
    prims.box(m, 0, -0.45 * s, 0.7 * s, 0.4 * s, y + 1.3 * s, y + 1.4 * s, bz * 1.15)          # the open book
    prims.frustum(m, 0, 0.35 * s, 0.48 * s, 0.3 * s, y + 1.3 * s, y + 2.35 * s, 6, bz)          # torso
    prims.frustum(m, 0, 0.3 * s, 0.17 * s, 0.14 * s, y + 2.4 * s, y + 2.8 * s, 6, bz)           # head
    prims.frustum(m, 0, 0.3 * s, 0.2 * s, 0.2 * s, y + 2.7 * s, y + 2.82 * s, 6, bz * 1.15, cap=False)  # laurel
    for sx in (-1, 1):                                                                          # spread arms
        prims.box(m, sx * 0.62 * s, 0.05 * s, 0.85 * s, 0.2 * s, y + 2.0 * s, y + 2.2 * s, bz, yaw=-sx * 0.45)
    xr = -1.05 * s                             # the sceptre in her right hand (her right is our -x facing -z)
    prims.box(m, xr, -0.25 * s, 0.09 * s, 0.09 * s, y + 0.2 * s, y + 3.3 * s, bz * 1.1)
    prims.frustum(m, xr, -0.25 * s, 0.14 * s, 0.0, y + 3.3 * s, y + 3.6 * s, 4, bz * 1.15)
    return m, [(sbox(-pw / 2 - 0.7, -pw / 2 - 0.8, pw / 2 + 0.7, pw / 2 + 0.8), ph)]


STRUCTURES = {"sundial": sundial, "college_walk_gate": college_walk_gate, "alma_mater": alma_mater}
