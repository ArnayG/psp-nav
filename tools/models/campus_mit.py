"""MIT landmark models (`type: model` in tools/campuses/mit.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only):
  great_dome   Building 10 (Maclaurin, 1916): limestone block with the Killian Court colonnade (ten giant Ionic
               columns in a dark recess over steps, entablature and plain attic), a low square attic round the
               drum, the drum with its cornice, five stepped rings and the shallow grey saucer dome with its oculus.
               The Frame is centred on the dome (`offset_m`), the colonnade on the axis at the front face.
  rogers       Building 7 (77 Massachusetts Ave): the Mass Ave frontispiece (four Ionic columns between square
               antae in a dark glazed recess, entablature and inscribed attic, wide steps) and the Little Dome
               (square attic, drum, three stepped rings, saucer dome, lantern) behind it.
  stata        Ray and Maria Stata Center (Gehry, 2004): the podium with the West (Gates) and East (Dreyfoos)
               complexes on it, massed from the cached 3DEP LiDAR roof heights: orange brick blocks with
               white-framed sashes and set-back top storeys, crumpled steel towers lofted in leaning, twisting
               sections, the leaning yellow drum with its neck, the grey drum, the brick box cluster, the steel
               blob with its vent stack and the Student Street barrel roof.
  green        Cecil and Ida Green Building (Pei, 1964): 21-storey precast concrete slab, a recessed window grid,
               the two-storey open base, roof plant and the white radome.
"""
import math

import numpy as np

from models import prims
from models.campus_kit import DARK, GLASS, Frame, box_windows, col, fit_rect, footprint_windows, steps, wall_windows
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
    a = rd * 2 + 2.0                    # the attic square, held to the walls on each side (the back walls stand
    xl, xr = min(a / 2, f.reach(-1, 0)), min(a / 2, f.reach(1, 0))      # closer than the drum's square: its corners
    zf_, zb_ = min(a / 2, front), min(a / 2, f.reach(0, 1))            # hung 1.5 m past them)
    for pad, y0_, y1_, c_ in ((0.0, h - 0.2, h + 2.0, lime * 0.97), (0.4, h + 1.6, h + 2.0, lime * 1.04)):
        x0_, x1_ = -min(xl + pad, a / 2 + pad), min(xr + pad, a / 2 + pad)
        z0_, z1_ = -min(zf_ + pad, a / 2 + pad), min(zb_ + pad, a / 2 + pad)
        prims.box(m, (x0_ + x1_) / 2, (z0_ + z1_) / 2, x1_ - x0_, z1_ - z0_, y0_, y1_, c_)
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
    if params.get("lobby_mullions"):        # opt-in: the bronze-framed glass screen of Lobby 7 behind the columns
        bronze = col(params, "mullion_colour", "#4A3C2C")
        zs, iw = -(front + 1.8) - 0.08, pw - 6.0
        n = max(2, int(round(iw / float(params.get("mullion_bay_m", 1.6)))))
        for k in range(n + 1):
            x = -iw / 2 + iw * k / n
            m.quad((x - 0.11, y0, zs), (x + 0.11, y0, zs), (x + 0.11, y0 + col_h, zs), (x - 0.11, y0 + col_h, zs),
                   bronze, out=(0, 0, -1))
        for yt in (y0 + 3.4, y0 + 3.6, y0 + col_h * 0.62, y0 + col_h - 0.3):    # door head (doubled), transom, head
            m.quad((-iw / 2, yt - 0.12, zs), (iw / 2, yt - 0.12, zs), (iw / 2, yt + 0.12, zs), (-iw / 2, yt + 0.12, zs),
                   bronze, out=(0, 0, -1))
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

# Stata massing in a frame turned to the Vassar Street grid (u along Vassar St, bearing 66 deg; v across it toward
# Hockfield Court), metres off the footprint centroid. Measured from the USGS 3DEP LiDAR surface already cached for
# the MIT build (roof heights above ground) and dressed from the Google 3D aerials and Commons photos (reference
# only): the West (Gates) complex is orange brick with a metal tower and a grey drum on its north side; the East
# (Dreyfoos) complex has a crumpled steel tower at its west end and orange brick blocks; the yellow drum and the
# brick box cluster sit between them over the podium, and the steel pavilions and the Student Street roof are low.
STATA_YAW = 336.0          # local +u -> compass 66 deg, local -v (front) -> 336 deg
STATA_BRICK = [            # (u0, u1, v0, v1, top_m, set-back storeys)
    (-64, -47, -39, -8, 37.0, 0),        # West: the Vassar Street wing
    (-47, -30, -39, -10, 38.5, 0),
    (-63, -50, -26, -10, 42.0, 0),       #   its taller core
    (-55, -40, -10, 22, 40.5, 1),        #   the south arm over Compton Court (the "Ray and Maria" block)
    (-40, -31, -12, 3, 38.0, 0),
    (15, 47, -42, -24, 40.0, 1),         # East: the Dreyfoos block on Vassar Street
    (19, 31, -38, -27, 42.5, 0),         #   its stair core
    (4, 16, -42, -30, 36.5, 0),
    (13, 43, -17, 10, 32.5, 1),          #   the south block facing Hockfield Court
    (32, 41, 8, 14, 32.0, 0),
]
# steel: (u0, u1, v0, v1, top_m, crumple seed, tint, lean_deg, lean bearing in the u/v frame (0 = +u, 90 = +v))
STATA_METAL = [
    (-29, -16, -30, -16, 37.5, 1, "warm", 0, 0),      # the Gates metal tower (reads gold in the low sun)
    (-15, -1, -42, -24, 27.5, 2, "cool", 9, 20),      # the white-steel north pavilions, splayed apart
    (-14, -4, -24, -13, 22.5, 3, "cool", 14, 160),
    (0, 11, -27, -13, 43.0, 4, "cool", 12, 200),      # the Dreyfoos steel tower, leaning hardest
    (-3, 11, -11, 4, 20.5, 5, "cool", 10, 330),       # the pavilions on the podium (the Student Street side)
    (1, 9, 14, 22, 15.5, 6, "cool", 0, 0),            # the bulbous steel blob with its vent stack
    (-36, -31, -20, -11, 39.0, 7, "cool", 8, 270),
]
STATA_BOXES = [            # the brick "box cluster" beside the yellow drum: (u, v, w, d, top, lean_u, lean_v)
    (-28.5, 2.0, 7.0, 6.5, 22.5, 0.6, -0.4),
    (-25.0, 8.5, 6.0, 6.0, 20.0, -0.5, 0.5),
    (-29.0, 9.0, 5.0, 5.0, 17.0, 0.3, 0.6),
]


def _loft(m, lo, hi, y0, y1, colour, top_col=None, shades=None, sheen=None):
    """Four walls from the quad `lo` at y0 to the quad `hi` at y1 (corners (u, v), counter-clockwise from above in
    u-right/v-down), plus the top face. `shades` scales each wall's colour (crumpled steel catches light unevenly);
    `sheen` is the colour the upper corners of each wall shade toward (brushed steel picking up the sky)."""
    cu = sum(p[0] for p in lo) / 4
    cv = sum(p[1] for p in lo) / 4
    ys = list(y1) if isinstance(y1, (list, tuple)) else [y1] * 4      # per-corner tops: a sloped steel roof
    for k in range(4):
        a0, b0, b1, a1 = lo[k], lo[(k + 1) % 4], hi[(k + 1) % 4], hi[k]
        mid = ((a0[0] + b0[0]) / 2 - cu, 0.0, (a0[1] + b0[1]) / 2 - cv)
        c = colour * (shades[k] if shades else 1.0)
        if sheen is not None:
            c = np.array([c, c, sheen * (shades[k] if shades else 1.0), sheen * (shades[k] if shades else 1.0)])
        m.quad((a0[0], y0, a0[1]), (b0[0], y0, b0[1]), (b1[0], ys[(k + 1) % 4], b1[1]), (a1[0], ys[k], a1[1]), c,
               out=mid)
    if top_col is not None:
        m.quad(*[(u, y, v) for (u, v), y in zip(hi, ys)], top_col, out=(0, 1, 0))


def _rect(u0, u1, v0, v1, du=0.0, dv=0.0, scale=1.0, twist=0.0):
    cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
    c, s = math.cos(math.radians(twist)), math.sin(math.radians(twist))
    out = []
    for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
        x, z = (u - cu) * scale, (v - cv) * scale
        out.append((cu + du + x * c - z * s, cv + dv + x * s + z * c))
    return out


def _framed_windows(m, a, b, y0, y1, out, frame, glass, bay, storey, max_rows):
    """White-framed sashes: a pale frame pane and the dark glass just proud of it."""
    kw = dict(bay=bay, storey=storey, margin=1.4, max_rows=max_rows)
    wall_windows(m, a, b, y0, y1, out, w=1.7, h=2.25, colour=frame, proud=0.05, **kw)
    wall_windows(m, a, b, y0, y1, out, w=1.25, h=1.85, colour=glass, proud=0.09, **kw)


def _crumple(m, u0, u1, v0, v1, y0, y1, colour, seed, glass, lean=(0.0, 0.0), sheen=None):
    """A steel volume in three lofted sections that lean, swell and twist against each other, so its walls fold
    like Gehry's panels; small punched windows on the two lower sections. `lean` (degrees, bearing in the u/v
    frame) shears the whole volume over so it tilts off plumb, the way Stata's steel towers do."""
    sh = math.tan(math.radians(lean[0]))
    su, sv = sh * math.cos(math.radians(lean[1])), sh * math.sin(math.radians(lean[1]))
    rnd = [((seed * 7919 + k * 104729) % 1000) / 1000.0 - 0.5 for k in range(12)]
    w, d = u1 - u0, v1 - v0
    hs = [y0, y0 + (y1 - y0) * 0.42, y0 + (y1 - y0) * 0.78, y1]
    lean = 0.16 * min(w, d)
    rects = [_rect(u0, u1, v0, v1)]
    for k in range(1, 4):       # swell in the middle, lean out and back, twist; the shear on top of that
        rects.append(_rect(u0, u1, v0, v1, du=lean * (k if k < 3 else 1.6) * (0.7 + rnd[k]) + su * (hs[k] - y0),
                           dv=lean * k * rnd[k + 4] * 1.5 + sv * (hs[k] - y0),
                           scale=(1.12, 1.04, 0.86)[k - 1] + 0.1 * rnd[k + 8], twist=9.0 * rnd[k + 2] * k))
    slope = min(w, d) * 0.22
    tops = [y1 - slope * f for f in (0.0, 0.5 + rnd[9], 1.0, 0.4 + rnd[10])]
    for k in range(3):
        shades = [1.0 + 0.2 * rnd[(k * 4 + j) % 12] for j in range(4)]
        _loft(m, rects[k], rects[k + 1], hs[k], tops if k == 2 else hs[k + 1], colour,
              top_col=(sheen if sheen is not None else colour) * 1.08 if k == 2 else None, shades=shades,
              sheen=sheen)
        if k < 2 and hs[k + 1] - hs[k] > 4.0:
            lo, hi = rects[k], rects[k + 1]
            cu = sum(p[0] for p in lo) / 4
            cv = sum(p[1] for p in lo) / 4
            for j in range(4):
                a = ((lo[j][0] + hi[j][0]) / 2, (lo[j][1] + hi[j][1]) / 2)
                b = ((lo[(j + 1) % 4][0] + hi[(j + 1) % 4][0]) / 2, (lo[(j + 1) % 4][1] + hi[(j + 1) % 4][1]) / 2)
                o = ((a[0] + b[0]) / 2 - cu, (a[1] + b[1]) / 2 - cv)
                wall_windows(m, a, b, hs[k] + 1.2, hs[k + 1] - 0.8, o, bay=4.6, storey=4.2, w=1.5, h=1.6,
                             colour=glass, margin=1.6, max_rows=3, proud=0.25)


def _stata_fit(poly, c):
    """fit(u0, u1, v0, v1) -> the volume's base rectangle held to the podium footprint (the LiDAR-measured
    volumes are placed in the Vassar Street frame; where OSM's podium outline runs inside them their walls rose
    from mid-air at the podium roof)."""
    from shapely.geometry import Polygon
    th = math.radians(STATA_YAW)
    cs, sn = math.cos(th), math.sin(th)
    p = poly if poly.geom_type == "Polygon" else max(poly.geoms, key=lambda g: g.area)
    lp = Polygon([((x - c.x) * cs + (z - c.y) * sn, -(x - c.x) * sn + (z - c.y) * cs)
                  for x, z in p.exterior.coords])
    return lambda u0, u1, v0, v1: fit_rect(lp, u0, u1, v0, v1)


def _lean_drum(m, cu, cv, radii, y0, y1, lean_deg, bearing, n, colour, cap_col):
    """A drum whose axis leans `lean_deg` off plumb toward `bearing` (u/v frame) and whose radius runs through
    `radii` from foot to top, in len(radii) - 1 bands, with a cap. Returns the (u, v) of its top centre."""
    sh = math.tan(math.radians(lean_deg))
    su, sv = sh * math.cos(math.radians(bearing)), sh * math.sin(math.radians(bearing))
    nb = len(radii) - 1
    ys = [y0 + (y1 - y0) * i / nb for i in range(nb + 1)]
    rings = [prims.ngon(cu + su * (y - y0), cv + sv * (y - y0), r, n, math.pi / n) for y, r in zip(ys, radii)]
    for i in range(nb):
        lo, hi = rings[i], rings[i + 1]
        ca = (cu + su * (ys[i] - y0), cv + sv * (ys[i] - y0))
        for k in range(n):
            a0, b0, a1, b1 = lo[k], lo[(k + 1) % n], hi[k], hi[(k + 1) % n]
            mid = ((a0[0] + b0[0]) / 2 - ca[0], 0.2, (a0[1] + b0[1]) / 2 - ca[1])
            m.quad((a0[0], ys[i], a0[1]), (b0[0], ys[i], b0[1]), (b1[0], ys[i + 1], b1[1]), (a1[0], ys[i + 1], a1[1]),
                   colour * (1.0 + 0.04 * (i - 1)), out=mid)
    top = rings[-1]
    for k in range(1, n - 1):
        m.tri((top[0][0], y1, top[0][1]), (top[k][0], y1, top[k][1]), (top[k + 1][0], y1, top[k + 1][1]), cap_col,
              out=(0, 1, 0))
    return cu + su * (y1 - y0), cv + sv * (y1 - y0)


def _hidden(a, b, out, top, vols=None):
    """True when most of the wall a-b is backed, just outside it, by another Stata volume at least 60% as tall
    (the cores inside their wings, blocks that abut): no sashes there."""
    vols = vols or [(r[:4], r[4]) for r in STATA_BRICK] + [(r[:4], r[4]) for r in STATA_METAL]
    covered = 0
    for k in range(8):
        t = (k + 0.5) / 8
        pu, pv = a[0] + (b[0] - a[0]) * t + out[0] * 1.5, a[1] + (b[1] - a[1]) * t + out[1] * 1.5
        covered += any(u0 < pu < u1 and v0 < pv < v1 and h >= 0.6 * top for (u0, u1, v0, v1), h in vols)
    return covered >= 4


def stata(poly, ground, body_top, params, stone, roof):
    brick = col(params, "brick_colour", "#E6A26C")
    metal = col(params, "metal_colour", "#CDD3DA")           # light brushed steel
    sheen = col(params, "metal_sheen_colour", "#C3D3E8")     # the blue of the sky in it
    warm = col(params, "metal_warm_colour", "#D6D2C6")
    yellow = col(params, "accent_colour", "#E2B62C")
    frame = col(params, "frame_colour", "#E8E4DA")
    glass = GLASS * 0.85
    base = body_top - ground
    c = poly.centroid
    fit = _stata_fit(poly, c)
    bricks = [(*fit(*r[:4]), *r[4:]) for r in STATA_BRICK]
    metals = [(*fit(*r[:4]), *r[4:]) for r in STATA_METAL]
    vols = [(r[:4], r[4]) for r in bricks + metals]
    m = Mesh()
    y0 = base - 0.2
    for u0, u1, v0, v1, top, setback in bricks:
        eave = top - (4.0 if setback else 0.0)
        _loft(m, _rect(u0, u1, v0, v1), _rect(u0, u1, v0, v1), y0, eave, brick, top_col=brick * 0.86)
        if setback:     # a recessed top storey and a parapet coping
            _loft(m, _rect(u0, u1, v0, v1, scale=0.82), _rect(u0, u1, v0, v1, scale=0.82), eave, top, brick * 0.97,
                  top_col=brick * 0.84)
        prims.box(m, (u0 + u1) / 2 + (u1 - u0) * 0.18, (v0 + v1) / 2, min(5.0, (u1 - u0) * 0.3),
                  min(4.0, (v1 - v0) * 0.3), top, top + 2.2, DARK * 2.2)       # roof plant
        sides = (((u0, v0), (u1, v0), (0, -1)), ((u1, v0), (u1, v1), (1, 0)), ((u1, v1), (u0, v1), (0, 1)),
                 ((u0, v1), (u0, v0), (-1, 0)))
        for a, b, o in sides:
            if _hidden(a, b, o, top, vols):
                continue
            _framed_windows(m, a, b, base + 1.2, eave - 1.0, o, frame, glass, bay=4.6, storey=4.6, max_rows=6)
    for u0, u1, v0, v1, top, seed, tint, lean_deg, lean_brg in metals:
        _crumple(m, u0, u1, v0, v1, y0, top, metal, seed, glass, lean=(lean_deg, lean_brg),
                 sheen=warm if tint == "warm" else sheen)     # the Gates tower's steel takes the low sun's gold
    for u, v, w, d, top, lu, lv in STATA_BOXES:
        lo = _rect(u - w / 2, u + w / 2, v - d / 2, v + d / 2)
        hi = _rect(u - w / 2, u + w / 2, v - d / 2, v + d / 2, du=lu, dv=lv, scale=0.94)
        _loft(m, lo, hi, y0, top, brick * 1.03, top_col=metal * 0.95, shades=[1.0, 0.96, 1.04, 0.98])
    # the yellow drum, leaning 11 deg toward Vassar Street and tapering, with its narrow neck
    nu, nv = _lean_drum(m, -18.0, 6.5, (6.2, 6.0, 4.9), y0, 21.5, 11.0, 250.0, 14, yellow, yellow * 0.9)
    prims.frustum(m, nu + 0.9, nv - 0.9, 2.3, 2.0, 21.5, 25.0, 10, yellow * 0.96, cap=True)
    # the grey drum on the Vassar Street side, with a shallow cone roof
    prims.frustum(m, -21.0, -36.5, 5.2, 5.2, y0, 21.0, 14, metal * 0.8, cap=False)
    prims.frustum(m, -21.0, -36.5, 5.6, 1.2, 21.0, 23.0, 14, DARK * 1.6, cap=True)
    # the blob's vent stack
    prims.frustum(m, 6.5, 17.0, 1.1, 0.9, 15.0, 19.5, 8, metal * 1.05, cap=True, cap_col=DARK)
    # the Student Street roof: a steel barrel along the podium between the complexes
    for k, (a0, a1, h0, h1) in enumerate(((-4.0, -1.5, 0.0, 2.2), (-1.5, 1.5, 2.2, 2.8), (1.5, 4.0, 2.8, 0.0))):
        m.quad((-30, base + h0, 8 + a0), (14, base + h0, 8 + a0), (14, base + h1, 8 + a1), (-30, base + h1, 8 + a1),
               metal * (1.0 + 0.06 * k), out=(0, 1, -0.6 + 0.6 * k))
    out = m.transformed(yaw_deg=STATA_YAW, tx=c.x, ty=ground, tz=c.y)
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
