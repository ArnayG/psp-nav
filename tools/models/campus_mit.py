"""MIT landmark models (`type: model` in tools/campuses/mit.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only):
  great_dome   Building 10 (Maclaurin, 1916): limestone block with the Killian Court colonnade (ten giant Ionic
               columns in a dark recess over steps, entablature and plain attic), a low square attic round the
               drum, the drum with its cornice, five stepped rings and the shallow grey saucer dome with its oculus.
               The Frame is centred on the dome (`offset_m`), the colonnade on the axis at the front face.
  rogers       Building 7 (77 Massachusetts Ave): the Mass Ave frontispiece (four Ionic columns between square
               antae in a dark glazed recess, entablature and inscribed attic, wide steps) and the Little Dome
               (square attic, drum, three stepped rings, saucer dome, lantern) behind it.
  stata        Ray and Maria Stata Center (Gehry, 2004): a low podium with brick-orange and brushed-metal towers
               leaning off plumb, the yellow drum, curved metal pavilions; punched windows.
  green        Cecil and Ida Green Building (Pei, 1964): 21-storey precast concrete slab, a recessed window grid,
               the two-storey open base, roof plant and the white radome.
"""
import math

from models import prims
from models.campus_kit import DARK, GLASS, Frame, box_windows, col, footprint_windows, steps
from zone_common import Mesh


def _front_skip(f, half_w):
    """skip(mid_x, mid_z, out) for footprint_windows: front-facing edges within half_w of the axis."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w
    return skip


def _ionic(m, x, z, r, y0, y1, stone):
    """A giant-order column: plinth, 6-sided shaft (broad faces, so the far stand-in keeps the columns when it
    drops small facets), a wide flat capital."""
    prims.box(m, x, z, r * 2.6, r * 2.6, y0, y0 + r * 0.9, stone * 0.95)
    prims.frustum(m, x, z, r, r * 0.9, y0 + r * 0.9, y1 - r * 0.7, 6, stone, cap=False)
    prims.box(m, x, z, r * 3.0, r * 2.4, y1 - r * 0.7, y1, stone * 1.04)


def _rings(m, cx, cz, rings, y, colour):
    """Stepped rings [(radius, height), ...] from y up; each a short cylinder with its tread. Returns the top y."""
    for k, (r, h) in enumerate(rings):
        prims.frustum(m, cx, cz, r, r, y, y + h, 24, colour * (1.03 - 0.025 * k), cap=False)
        nxt = rings[k + 1][0] if k + 1 < len(rings) else 0.0
        prims.frustum(m, cx, cz, r, nxt, y + h, y + h, 24, colour * 1.06, cap=False)
        y += h
    return y


def _colonnade_front(m, front, width, n, col_h, y0, stone, recess=DARK * 1.3, antae=0.0, depth=1.6):
    """Columns in antis on the front face (local z = -front): a dark recess on the wall, n columns just proud of
    it, optional square antae at the ends, and the entablature over them. Returns the entablature top y."""
    z = -front
    m.quad((-width / 2, y0, z - 0.04), (width / 2, y0, z - 0.04), (width / 2, y0 + col_h, z - 0.04),
           (-width / 2, y0 + col_h, z - 0.04), recess, out=(0, 0, -1))
    r = min(0.95, width / n / 4.4)
    inner = width / 2 - (antae + r * 1.6 if antae else r * 1.6)
    for k in range(n):
        x = -inner + 2 * inner * k / max(1, n - 1)
        _ionic(m, x, z - depth + r, r, y0, y0 + col_h, stone)
    if antae:
        for s in (-1, 1):
            prims.box(m, s * (width / 2 - antae / 2), z - depth / 2, antae, depth, y0, y0 + col_h, stone * 0.98)
    ent = max(1.4, col_h * 0.14)
    prims.box(m, 0, z - depth / 2, width + 0.8, depth + 0.1, y0 + col_h, y0 + col_h + ent, stone * 1.05)
    prims.box(m, 0, z - depth / 2, width, depth, 0.0, y0, stone * 0.93)                     # podium
    return y0 + col_h + ent


# --- Building 10 and the Great Dome ------------------------------------------------------------------------------

def great_dome(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "wall_colour", "#C8C1B9")
    lead = col(params, "dome_colour", "#9A9A96")
    h = body_top - ground
    front = f.reach(0, -1)
    # the Killian Court colonnade
    pw = float(params.get("portico_width_m", 36.0))
    y0 = float(params.get("podium_m", 2.4))
    col_h = float(params.get("column_m", 15.5))
    top = _colonnade_front(m, front, pw, int(params.get("columns", 10)), col_h, y0, lime, depth=1.8)
    prims.box(m, 0, -front - 0.4, pw + 2.0, 0.8, top, h + 0.6, lime * 1.02)                # the attic band
    steps(m, pw - 2.0, -front - 1.8, float(params.get("steps_depth_m", 5.0)), y0, 5, lime * 0.9)
    # square attic round the drum, drum, cornice, five stepped rings, saucer dome, oculus
    rd = float(params.get("drum_r_m", 19.3))
    a = rd * 2 + 2.0
    prims.box(m, 0, 0, a, a, h - 0.2, h + 2.0, lime * 0.97)
    prims.box(m, 0, 0, a + 0.8, a + 0.8, h + 1.6, h + 2.0, lime * 1.04)
    yd = h + float(params.get("drum_m", 10.0))
    prims.frustum(m, 0, 0, rd, rd, h + 2.0, yd - 0.8, 28, lime, cap=False)
    prims.frustum(m, 0, 0, rd * 1.03, rd * 1.03, yd - 0.8, yd, 28, lime * 1.05, cap=False)
    # the dedication plaque on the drum, toward the court
    m.quad((-3.2, yd - 4.2, -rd - 0.06), (3.2, yd - 4.2, -rd - 0.06), (3.2, yd - 2.6, -rd - 0.06),
           (-3.2, yd - 2.6, -rd - 0.06), lime * 0.8, out=(0, 0, -1))
    rings = [(rd * 0.875, 0.75), (rd * 0.84, 0.75), (rd * 0.80, 0.75), (rd * 0.76, 0.75), (rd * 0.725, 0.75)]
    y = _rings(m, 0, 0, [(rd * 1.03, 0.01)] + rings, yd, lime * 0.98)
    rc = rd * 0.68
    prims.dome(m, 0, 0, rc, y, float(params.get("dome_rise_m", 4.4)), 24, 3, lead)
    yo = y + float(params.get("dome_rise_m", 4.4))
    prims.frustum(m, 0, 0, rc * 0.33, rc * 0.3, yo - 0.9, yo - 0.5, 12, GLASS * 1.2, cap=True)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 2.5, ground + h - 3.0, skip=_front_skip(f, pw / 2 + 2.0), bay=4.4,
                      rows=4, w=2.0, h=3.4, colour=GLASS * 0.9, margin=2.0)
    return out


# --- Building 7 (77 Massachusetts Avenue) and the Little Dome -----------------------------------------------------

def rogers(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    lime = col(params, "wall_colour", "#BDB8AF")
    lead = col(params, "dome_colour", "#9A9A96")
    h = body_top - ground
    # the Mass Ave frontispiece, on the dome's axis at the street face
    front = float(params.get("front_m", f.reach(0, -1)))
    pw = float(params.get("portico_width_m", 24.0))
    y0 = float(params.get("podium_m", 2.2))
    col_h = float(params.get("column_m", 13.0))
    prims.box(m, 0, -front - 0.9, pw + 4.0, 1.8, 0.0, h + 3.2, lime * 1.01, top=True)       # the pavilion
    top = _colonnade_front(m, front + 1.8, pw, int(params.get("columns", 4)), col_h, y0, lime,
                           recess=GLASS * 1.15, antae=3.0, depth=1.4)
    prims.box(m, 0, -front - 3.3, pw + 1.0, 0.3, top + 0.8, top + 2.4, lime * 0.86)        # inscription band
    prims.box(m, 0, -front - 1.0, pw + 5.0, 2.2, h + 3.2, h + 4.4, lime * 1.04)             # stepped attic
    steps(m, pw + 4.0, -front - 3.2, float(params.get("steps_depth_m", 6.0)), y0, 6, lime * 0.88)
    # the Little Dome: square attic, drum, stepped rings, saucer, lantern
    rd = float(params.get("drum_r_m", 13.3))
    prims.box(m, 0, 0, rd * 2 + 4, rd * 2 + 4, h - 0.2, h + 1.8, lime * 0.97)
    yd = h + 1.8 + float(params.get("drum_m", 3.2))
    prims.frustum(m, 0, 0, rd, rd, h + 1.8, yd, 24, lime, cap=False)
    y = _rings(m, 0, 0, [(rd * 1.03, 0.01), (rd * 0.85, 0.75), (rd * 0.8, 0.75), (rd * 0.76, 0.75)], yd,
               lime * 0.98)
    rc = rd * 0.7
    rise = float(params.get("dome_rise_m", 4.5))
    prims.dome(m, 0, 0, rc, y, rise, 20, 3, lead)
    prims.frustum(m, 0, 0, rc * 0.34, rc * 0.34, y + rise - 0.4, y + rise + 0.6, 10, GLASS * 1.2, cap=True)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 2.5, ground + h - 2.5, skip=_front_skip(f, pw / 2 + 3.0), bay=4.2,
                      rows=4, w=1.9, h=3.0, colour=GLASS * 0.9, margin=2.0)
    return out


# --- Stata Center --------------------------------------------------------------------------------------------------

def leaning_box(m, cx, cz, w, d, y0, y1, colour, lean=(0.0, 0.0), yaw=0.0, top_scale=1.0, top_col=None):
    """A box whose top face is shifted by `lean` (x, z metres) and scaled by top_scale: Gehry's off-plumb
    volumes. yaw in degrees turns the footprint."""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    corners = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]
    lo = [(cx + x * c - z * s, y0, cz + x * s + z * c) for x, z in corners]
    hi = [(cx + lean[0] + (x * c - z * s) * top_scale, y1, cz + lean[1] + (x * s + z * c) * top_scale)
          for x, z in corners]
    for k in range(4):
        a0, b0, b1, a1 = lo[k], lo[(k + 1) % 4], hi[(k + 1) % 4], hi[k]
        mid = ((a0[0] + b0[0]) / 2 - cx, 0.0, (a0[2] + b0[2]) / 2 - cz)
        m.quad(a0, b0, b1, a1, colour, out=mid)
    m.quad(*hi, top_col if top_col is not None else colour * 1.05, out=(0, 1, 0))


# volumes off the footprint centroid in zone metres (x east, z south; north = -z), from Google 3D (reference
# only) and the Commons photos: (kind, dx, dz, w, d, top_m, lean_x, lean_z, yaw_deg, top_scale)
STATA = [
    ("brick", -46, -14, 20, 16, 36.0, 0.0, 0.0, 24, 1.0),      # the south-west brick-orange block (Vassar side)
    ("brick", -26, -2, 18, 14, 30.0, 0.0, 0.0, 24, 1.0),
    ("metal", -22, -34, 15, 14, 40.0, 2.5, -1.5, 30, 0.82),     # the Gates tower, silver, leaning
    ("brick", 42, -36, 22, 16, 38.0, 0.0, 0.0, 24, 1.0),       # the Dreyfoos tower, brick-orange
    ("metal", 30, -22, 12, 12, 34.0, -2.0, 1.5, 10, 0.8),      # Dreyfoos's leaning metal top
    ("metal", 12, 8, 16, 12, 18.0, 2.0, 0.0, -10, 0.9),        # the curved metal pavilions over the street
    ("metal", -4, -18, 10, 9, 22.0, -1.5, 1.0, 40, 0.85),
]


def stata(poly, ground, body_top, params, stone, roof):
    brick = col(params, "brick_colour", "#B98466")
    metal = col(params, "metal_colour", "#A3A4A8")
    yellow = col(params, "accent_colour", "#D8B34A")
    base = body_top - ground
    c = poly.centroid
    out = Mesh()
    for kind, dx, dz, w, d, top, lx, lz, yaw, ts in STATA:
        x, z = c.x + dx, c.y + dz
        colour = brick if kind == "brick" else metal
        leaning_box(out, x, z, w, d, ground + base - 0.2, ground + top, colour, lean=(lx, lz), yaw=yaw,
                    top_scale=ts, top_col=colour * 0.9)
        if kind == "brick":
            # punched windows: rotate the box faces' panes with the box
            win = Mesh()
            box_windows(win, 0, 0, w, d, base + 1.0, top - 1.5, bay=3.2, storey=3.8, w=1.5, h=1.7,
                        colour=GLASS * 0.85, margin=1.2)
            out.extend(win.transformed(yaw_deg=yaw, tx=x, ty=ground, tz=z))
        else:
            win = Mesh()
            box_windows(win, 0, 0, w * 0.9, d * 0.9, base + 2.0, top - 3.0, bay=4.5, storey=4.5, w=1.4, h=1.6,
                        colour=GLASS * 0.8, margin=1.5, max_rows=4)
            out.extend(win.transformed(yaw_deg=yaw, tx=x + lx * 0.4, ty=ground, tz=z + lz * 0.4))
    # the yellow drum, leaning
    yx, yz = c.x - 8, c.y - 6
    prims.frustum(out, yx, yz, 5.5, 4.6, ground + base - 0.2, ground + 25.0, 10, yellow, cap=True)
    prims.frustum(out, yx + 0.8, yz - 0.5, 4.6, 3.2, ground + 25.0, ground + 28.0, 10, yellow * 0.95, cap=True)
    # podium windows: a band of glass along the long walls
    footprint_windows(out, poly, ground + 1.0, ground + base - 1.0, bay=5.0, rows=2, w=3.0, h=2.0,
                      colour=GLASS * 0.85, margin=2.0, min_edge=8.0)
    return out


# --- Green Building (54) -------------------------------------------------------------------------------------------

def green(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    conc = col(params, "wall_colour", "#E3D9C8")
    h = body_top - ground
    hw, hd = f.reach(1, 0), f.reach(0, -1)
    hb = f.reach(0, 1)
    # the window grid: one recessed pane per bay per storey, the slab's long faces 8 bays, the ends 3
    storeys = int(params.get("storeys", 21))
    y0 = float(params.get("base_m", 7.0))
    sh = (h - y0 - 1.5) / (storeys - 1)
    faces = [((-hw, -hd), (hw, -hd), (0, -1), 8), ((hw, hb), (-hw, hb), (0, 1), 8),
             ((-hw, hb), (-hw, -hd), (-1, 0), 3), ((hw, -hd), (hw, hb), (1, 0), 3)]
    for (ax, az), (bx, bz), (ox, oz), n in faces:
        L = math.hypot(bx - ax, bz - az)
        ux, uz = (bx - ax) / L, (bz - az) / L
        bay = L / n
        for i in range(n):
            t = (i + 0.5) * bay
            px, pz = ax + ux * t + ox * 0.05, az + uz * t + oz * 0.05
            pw = bay * 0.62
            for r in range(storeys - 1):
                yb = y0 + r * sh + sh * 0.18
                yt = yb + sh * 0.6
                m.quad((px - ux * pw / 2, yb, pz - uz * pw / 2), (px + ux * pw / 2, yb, pz + uz * pw / 2),
                       (px + ux * pw / 2, yt, pz + uz * pw / 2), (px - ux * pw / 2, yt, pz - uz * pw / 2),
                       GLASS * 0.85, out=(ox, 0, oz))
        # the open two-storey base: a dark recess behind the piers
        m.quad((ax + ox * 0.06 + ux * 1.0, 0.0, az + oz * 0.06 + uz * 1.0),
               (bx + ox * 0.06 - ux * 1.0, 0.0, bz + oz * 0.06 - uz * 1.0),
               (bx + ox * 0.06 - ux * 1.0, y0 - 1.0, bz + oz * 0.06 - uz * 1.0),
               (ax + ox * 0.06 + ux * 1.0, y0 - 1.0, az + oz * 0.06 + uz * 1.0), DARK * 1.2, out=(ox, 0, oz))
    # roof plant and the radome
    prims.box(m, -hw * 0.45, (hb - hd) / 2, hw * 0.6, (hb + hd) * 0.6, h, h + 4.0, conc * 0.92)
    rx = hw * 0.45
    rr = float(params.get("radome_r_m", 5.5))
    prims.frustum(m, rx, (hb - hd) / 2, rr * 0.7, rr * 0.7, h, h + 2.5, 10, conc * 0.95, cap=False)
    prims.frustum(m, rx, (hb - hd) / 2, rr * 0.75, rr, h + 2.5, h + 2.5 + rr * 0.6, 14, col(params, "radome_colour", "#F2F2EE"), cap=False)
    prims.dome(m, rx, (hb - hd) / 2, rr, h + 2.5 + rr * 0.6, rr * 0.9, 14, 3, col(params, "radome_colour", "#F2F2EE"))
    return f.place(m, ground)


MODELS = {"great_dome": great_dome, "rogers": rogers, "stata": stata, "green": green}
