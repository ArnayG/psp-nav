"""Columbia University landmark models (`type: model` in tools/campuses/columbia.yaml).

Our own low-poly geometry from public facts and aerial photos: McKim, Mead & White, 1890s-1930s.
  low_library   Greek-cross limestone library on a terrace: square attic, stepped drum, low saucer dome
                (Pantheon-like, granite-grey), 10 Ionic columns across the south portico with a flat attic.
  butler        long limestone library: 14 Ionic columns along the South Lawn front over a rusticated base,
                attic storey above the colonnade.
  st_pauls      salmon-brick Latin-cross chapel: copper-green gabled arms, octagonal drum and dome with a lantern
                at the crossing, a portico on the entrance front.
"""
from models import prims
from models.campus_kit import DARK, GLASS, Frame, col, drum_dome, footprint_windows, portico, steps, wall_windows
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
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "stone_colour", "#D6CEBD")
    h = body_top - ground
    front = f.reach(0, -1)
    span = float(params.get("colonnade_width_m", min(f.reach(1, 0) + f.reach(-1, 0) - 30, 70)))
    base = float(params.get("base_m", 6.5))
    col_h = float(params.get("column_m", 13.0))
    n = int(params.get("columns", 14))
    # a shallow colonnade standing proud of the facade on the rusticated base, entablature with the names frieze
    r = 0.62
    z = -front - 1.6
    for k in range(n):
        x = -span / 2 + span * k / (n - 1)
        prims.frustum(m, x, z, r, r * 0.86, base, base + col_h, 8, lime * 1.03, cap=False)
        prims.box(m, x, z, 1.6, 1.6, base + col_h - 0.5, base + col_h, lime * 1.06)
    prims.box(m, 0, -front - 1.5, span + 3, 3.2, base - 0.6, base, lime * 1.05)                    # balcony slab
    prims.box(m, 0, -front - 1.5, span + 3, 3.2, base + col_h, base + col_h + 2.2, lime * 1.07)   # entablature
    m.quad((-span / 2, base, -front - 0.04), (span / 2, base, -front - 0.04), (span / 2, base + col_h, -front - 0.04),
           (-span / 2, base + col_h, -front - 0.04), DARK * 1.6, out=(0, 0, -1))                  # shadowed wall
    top = max(h, base + col_h + 2.2)
    prims.box(m, 0, 0, 2 * f.reach(1, 0) - 2, 2 * front - 2, h - 0.1, top + 0.8, lime * 0.98)   # parapet band
    wide = f.reach(1, 0) + f.reach(-1, 0)
    a, b = (-wide / 2 + 1, -front), (wide / 2 - 1, -front)
    wall_windows(m, a, b, 0.8, base - 1.0, (0, -1), bay=3.4, rows=1, w=1.4, h=2.6, colour=GLASS)
    # the attic storey: a tall row (large enough to survive the far stand-in's largest-faces cut) and small
    # square lights above it
    y_att = base + col_h + 2.4
    wall_windows(m, a, b, y_att, y_att + (h - 0.6 - y_att) * 0.62, (0, -1), bay=3.4, rows=1, w=1.6, h=2.6, colour=GLASS)
    wall_windows(m, a, b, y_att + (h - 0.6 - y_att) * 0.62, h - 0.6, (0, -1), bay=3.4, rows=1, w=1.2, h=1.2,
                 colour=GLASS)
    # the end pavilions beyond the colonnade: tall round-arched windows at the reading-room level
    for sgn in (-1, 1):
        x0, x1 = span / 2 + 2.0, wide / 2 - 1.0
        if x1 - x0 > 3.0:
            wa, wb = ((x0, -front), (x1, -front)) if sgn > 0 else ((-x1, -front), (-x0, -front))
            wall_windows(m, wa, wb, base + 1.0, base + col_h - 1.0, (0, -1), bay=4.6, rows=1, w=2.4, h=7.5,
                         arch=1.2, colour=GLASS, margin=0.6)
    for k in range(n - 1):                     # tall reading-room windows between the columns
        x = -span / 2 + span * (k + 0.5) / (n - 1)
        hw = span / (n - 1) * 0.28
        m.quad((x - hw, base + 0.8, -front - 0.08), (x + hw, base + 0.8, -front - 0.08),
               (x + hw, base + col_h - 0.8, -front - 0.08), (x - hw, base + col_h - 0.8, -front - 0.08),
               GLASS * 0.8, out=(0, 0, -1))
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.0, ground + h - 0.8, skip=_front_skip(f, wide / 2 + 2), bay=3.6,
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


MODELS = {"low_library": low_library, "butler": butler, "st_pauls": st_pauls}


def sundial(p):
    """The 1914 Class sundial on College Walk: a round granite pedestal (the sphere it once carried is gone)."""
    from shapely.geometry import Point

    m = Mesh()
    r, h = float(p.get("radius_m", 2.4)), float(p.get("height_m", 0.85))
    granite = col(p, "colour", "#8E8A84")
    prims.frustum(m, 0, 0, r * 1.08, r * 1.08, 0, 0.18, 16, granite * 0.92, cap=False)
    prims.frustum(m, 0, 0, r, r, 0.18, h - 0.12, 16, granite, cap=False)
    prims.frustum(m, 0, 0, r * 1.05, r * 1.05, h - 0.12, h, 16, granite * 1.06, cap=True)
    return m, [(Point(0, 0).buffer(r, quad_segs=4), h)]


STRUCTURES = {"sundial": sundial}
