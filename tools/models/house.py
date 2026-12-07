"""American suburban single-family houses (original low-poly models), two LODs each.

Local frame: metres, +y up, ground at y=0, the FRONT facade faces local -z (the street side);
Mesh.transformed(yaw_deg=...) turns local -z towards the compass bearing yaw.

Openings (windows, doors, garage doors) are tessellated INTO the wall plane as vertical strips
(plain strip = 1 quad, window strip = below/glass/above, door strip = door/above): no coplanar
overlays, which the PSP's 16-bit depth buffer could not resolve.

    house(w, d, ...)       rectangular house, near <= 60 tris, far <= 12 tris
    poly_house(poly, ...)  arbitrary (simplified) OSM footprint, near <= 90, far <= min(40, 3n-2)

Both return dict(near=Mesh, far=Mesh, eave=float, ridge=float, walk_top=float, garage_door_x=...).
"""
import math
import zlib

import numpy as np
from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient as shp_orient

from zone_common import Mesh, earcut_polygon, hexrgb


def _pal(*hs):
    return [hexrgb(h) for h in hs]


# ------------------------------------------------------------------ palettes
MIDWEST_BRICK = _pal("#8E4A3A", "#9C5B45", "#7E4436", "#A0604A")
MIDWEST_SIDING = _pal("#E8E4D8", "#D6CDB6", "#A9B3B8", "#93A08F", "#D9CBA8", "#7B8A99")
MIDWEST_WALLS = MIDWEST_BRICK + MIDWEST_SIDING
MIDWEST_ROOFS = _pal("#5A5652", "#6B6560", "#4A4744", "#75685A", "#3F3D3B")
# stucco: cream, soft peach, white, pale grey, sand, warm tan, pale butter, light coral-peach
FLORIDA_WALLS = _pal("#EDE3CC", "#F0D2B4", "#F2F0EA", "#D3D1CA", "#E6D6B3", "#E2C7A6", "#EEE2B9", "#EDC8B0")
FLORIDA_ROOFS_TILE = _pal("#B8643F", "#C47250", "#A9583A", "#B5714E", "#C0835F", "#9E5A3E")   # clay barrel tile
FLORIDA_ROOFS_SHINGLE = _pal("#6F6E6A", "#85847F", "#5E5D5A")
TRIM_WHITE = hexrgb("#F1EFE8")
WINDOW = hexrgb("#3C4853")           # dark blue-grey glass
WINDOW_SKY = hexrgb("#5E7286")       # profile houses: glass catching the sky (reads apart from dark shutters)
DOOR_COLS = _pal("#7A2E2A", "#2F3B4C", "#2E4A3A", "#5A4030", "#ECE9E0", "#3A3A3A")
GARAGE_DOOR = hexrgb("#E6E3DA")

STYLES = ("midwest", "florida")

NEAR_MAX = 84
PROC_NEAR_MAX = 64    # procedural (unmapped) lots: a little leaner, there are thousands of them
HOME_NEAR_MAX = 150   # the user's own house (one per zone) may be richer
PROFILE_NEAR_MAX = 140    # style-profile 2-storey houses on mapped lots (shuttered 2-storey fronts + gables)
PROFILE_NEAR_MAX_1 = 96   # style-profile 1-storey houses on mapped lots
PROFILE_PROC_MAX = 70     # style-profile 2-storey houses on procedural lots (keeps the largest suburb pak <= 160 MB)


# Florida style-profile houses (florida_house(); craftsman builds: street gables, shutters, stone)
FL_PROFILE_NEAR_MAX = 80      # 2-storey, mapped lot
FL_PROFILE_NEAR_MAX_1 = 70    # 1-storey, mapped lot
FL_PROFILE_PROC_MAX = 72      # 2-storey, procedural lot
FL_PROFILE_PROC_MAX_1 = 60    # 1-storey, procedural lot


def budget(src, style, storeys=1, profiled=False):
    """Near triangle budget of a planned house: mapped footprints get the most, procedural fill lots
    less; Florida's 1-storey stucco houses need fewer than Midwest brick-and-siding colonials.
    profiled = built from a style profile spec (midwest: shutters + steep street gables), which gets
    PROFILE_NEAR_MAX (2-storey) / PROFILE_NEAR_MAX_1 on mapped lots."""
    fl = style == "florida"
    if profiled and fl:
        if src == "proc":
            return FL_PROFILE_PROC_MAX if storeys >= 2 else FL_PROFILE_PROC_MAX_1
        return FL_PROFILE_NEAR_MAX if storeys >= 2 else FL_PROFILE_NEAR_MAX_1
    if profiled and not fl:
        if src == "proc":
            return PROFILE_PROC_MAX if storeys >= 2 else PROC_NEAR_MAX
        return PROFILE_NEAR_MAX if storeys >= 2 else PROFILE_NEAR_MAX_1
    if src == "osm_poly":
        return 80 if fl else POLY_NEAR_MAX
    if src == "proc":
        return 56 if fl else PROC_NEAR_MAX
    return 74 if fl else NEAR_MAX
FAR_MAX = 12
POLY_NEAR_MAX = 90
POLY_FAR_MAX = 40

# vertical dimensions (m)
EAVE_1 = 3.0          # wall top of a 1-storey house
EAVE_2 = 5.75         # wall top of a 2-storey house
WIN_SILL, WIN_HEAD = 0.95, 2.30
WIN2_SILL, WIN2_HEAD = 3.70, 5.00
DOOR_W, DOOR_H = 1.0, 2.25
GDOOR_W, GDOOR_H = 4.9, 2.2
FRIEZE = 0.22         # white frieze board under the front eave
SPLIT_Y = 2.46        # brick lower storey / siding upper storey line on 2-storey houses (= top of the
                      # lower window header boards, so the split costs no extra strip in window columns)


# taller proportions of style-profile houses (2000s production colonials: raised foundation, 9 ft
# ceilings): eave of a 2-storey ~6.7 m (Street View: about 3x the door height)
PROFILE_DIMS = dict(E1=3.15, E2=6.7, W1S=1.05, W1H=2.65, W2S=4.0, W2H=5.5, SPY=2.81, DH=2.4)


def _dims(spec):
    """(E1, E2, W1S, W1H, W2S, W2H, SPY, DH): storey / opening heights, taller for profile houses."""
    if spec is None:
        return EAVE_1, EAVE_2, WIN_SILL, WIN_HEAD, WIN2_SILL, WIN2_HEAD, SPLIT_Y, DOOR_H
    d = dict(PROFILE_DIMS, **(spec.get("dims") or {}))
    return d["E1"], d["E2"], d["W1S"], d["W1H"], d["W2S"], d["W2H"], d["SPY"], d["DH"]


# ------------------------------------------------------------------ low-level helpers
def _quad(m, a, b, c, d, col, out):
    """Quad with winding fixed here (so per-corner colours stay attached to their corners)."""
    a, b, c, d = (np.asarray(p, dtype=np.float64) for p in (a, b, c, d))
    col = np.asarray(col, dtype=np.float64)
    n = np.cross(b - a, c - a)
    if np.dot(n, out) < 0:
        b, d = d, b
        if col.ndim == 2:
            col = col[[0, 3, 2, 1]]
    m.quad(a, b, c, d, col)


def _tri(m, a, b, c, col, out):
    m.tri(a, b, c, col, out=out)


class _WindowGlass(np.ndarray):
    """Facade colour array tagged as glass for the night overlay exporter."""


def _glass(window):
    """Per-corner glass colour (bottom darker, top catches the sky)."""
    lo = window * 0.82
    hi = np.minimum(window * 1.18 + np.array([0.05, 0.07, 0.10]), 1.0)
    return np.stack([lo, hi]).view(_WindowGlass)


def _facade(m, A, B, y0, y1, cols, wall, out, split=None):
    """Wall from A=(x,z) to B=(x,z), y0..y1, with opening columns cols = [(s0, s1, [(ylo, yhi,
    col)...])] measured along A->B. col is (3,) or (2,3) = (bottom, top) colours.
    split = optional (y, upper_colour): plain wall strips crossing y change colour there (brick lower
    storey under siding)."""
    A, B = np.asarray(A, np.float64), np.asarray(B, np.float64)
    L = float(np.hypot(*(B - A)))
    if L < 1e-3:
        return
    u = (B - A) / L

    def P(s, y):
        return (A[0] + u[0] * s, y, A[1] + u[1] * s)

    def strip(s0, s1, ya, yb, col):
        if isinstance(col, _WindowGlass) and s1 - s0 > .12:
            a, b = P(s0, ya), P(s1, ya)
            c, d = P(s1, yb), P(s0, yb)
            if u[1] * out[0] - u[0] * out[2] < 0:
                a, b, c, d = b, a, d, c
            m.window_quads.append(np.asarray((a, b, c, d)))
        col = np.asarray(col, np.float64)
        if col.ndim == 2:
            col = np.stack([col[0], col[0], col[1], col[1]])
        _quad(m, P(s0, ya), P(s1, ya), P(s1, yb), P(s0, yb), col, out)

    def wstrip(s0, s1, ya, yb):
        if split is not None:
            ys, up = split
            if ya < ys - 0.02 and yb > ys + 0.02:
                strip(s0, s1, ya, ys, wall)
                strip(s0, s1, ys, yb, up)
                return
            if ya >= ys - 0.02:
                strip(s0, s1, ya, yb, up)
                return
        strip(s0, s1, ya, yb, wall)

    cur = 0.0
    for s0, s1, ops in sorted(cols, key=lambda c: c[0]):
        s0, s1 = max(s0, cur), min(s1, L)
        if s1 - s0 < 0.05:
            continue
        if s0 > cur + 1e-3:
            wstrip(cur, s0, y0, y1)
        y = y0
        for op in sorted(ops, key=lambda o: o[0]):
            ylo, yhi, col = op[:3]
            ylo, yhi = max(ylo, y), min(yhi, y1)
            if yhi - ylo < 0.05:
                continue
            if ylo > y + 1e-3:
                wstrip(s0, s1, y, ylo)
            if len(op) >= 5:                      # narrower opening inside the column
                a, b = s0 + max(op[3], 0.0), s0 + min(op[4], s1 - s0)
                side = op[5] if len(op) >= 6 else None      # shutters: (ylo, yhi, glass, a, b, shutter_col)
                for sa, sb in ((s0, a), (b, s1)):
                    if sb - sa > 1e-3:
                        if side is None:
                            wstrip(sa, sb, ylo, yhi)
                        else:
                            strip(sa, sb, ylo, yhi, side)
                strip(a, b, ylo, yhi, col)
            else:
                strip(s0, s1, ylo, yhi, col)
            y = yhi
        if y1 > y + 1e-3:
            wstrip(s0, s1, y, y1)
        cur = s1
    if L > cur + 1e-3:
        wstrip(cur, L, y0, y1)


def _win(sill, head, glass, trim, framed):
    """Window opening ops: glass, with a white header board when framed (+2 tris)."""
    if not framed:
        return [(sill, head, glass)]
    return [(sill, head, glass), (head, head + 0.16, trim)]


SHUTTER_W = 0.36      # each shutter beside a window (midwest profiles)


def _swin(sill, head, glass, trim, framed, shutter, ww):
    """Window ops for a column of width ww + 2 * SHUTTER_W: shutter | glass | shutter (+4 tris over a
    plain window; the shutters replace the white header board, which is left out). shutter None ->
    _win()."""
    if shutter is None:
        return _win(sill, head, glass, trim, framed)
    return [(sill, head, glass, SHUTTER_W, SHUTTER_W + ww, shutter)]


def _porch(m, A, B, s0, s1, depth, y_top, floor_col, roof_col, trim, posts=2):
    """Covered front porch on the wall A->B (x,z points, outward normal = right of A->B seen from
    above... passed explicitly via the wall direction) between s0..s1 along the wall: concrete stoop
    (4), shed roof sloping away from the wall (2) with a white fascia (2), white square-ish posts as
    two crossed two-sided quads (2 each). ~12-16 tris."""
    A, B = np.asarray(A, np.float64), np.asarray(B, np.float64)
    L = float(np.hypot(*(B - A)))
    u = (B - A) / L
    n = np.array([u[1], -u[0]])                  # outward (front) normal of a wall walked with the inside on the left

    def P(s, d, y):
        q = A + u * s + n * d
        return (float(q[0]), y, float(q[1]))
    out = (n[0], 0.0, n[1])
    fy = 0.12
    _quad(m, P(s0, 0, fy), P(s1, 0, fy), P(s1, depth, fy), P(s0, depth, fy), floor_col, (0, 1, 0))
    ylo = y_top - 0.32
    ov = 0.25
    _quad(m, P(s0 - ov, -0.02, y_top), P(s1 + ov, -0.02, y_top), P(s1 + ov, depth + ov, ylo), P(s0 - ov, depth + ov, ylo),
          roof_col, (n[0] * 0.3, 1.0, n[1] * 0.3))
    _quad(m, P(s0 - ov, depth + ov, ylo - 0.22), P(s1 + ov, depth + ov, ylo - 0.22), P(s1 + ov, depth + ov, ylo),
          P(s0 - ov, depth + ov, ylo), trim, out)
    pw = 0.11
    span = s1 - s0
    for k in range(posts):
        s = s0 + 0.15 + (span - 0.3) * (k / max(posts - 1, 1))
        d = depth - 0.15
        m.quad(P(s - pw, d, fy), P(s + pw, d, fy), P(s + pw, d, ylo - 0.2), P(s - pw, d, ylo - 0.2), trim,
               out=out, two_sided=True)


def _mean_roof(roofP, inside, bounds, default, n=24):
    """Plan-area-weighted mean roof height: sample a grid over bounds=(x0,z0,x1,z1), keep points
    where inside(x, z) is True, take the highest roof triangle above each point."""
    x0, z0, x1, z1 = bounds
    xs = x0 + (np.arange(n) + 0.5) / n * (x1 - x0)
    zs = z0 + (np.arange(n) + 0.5) / n * (z1 - z0)
    X, Z = np.meshgrid(xs, zs)
    X, Z = X.ravel(), Z.ravel()
    keep = inside(X, Z)
    X, Z = X[keep], Z[keep]
    if not len(X):
        return float(default)
    H = np.full(len(X), -np.inf)
    for t in roofP:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = t
        den = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
        if abs(den) < 1e-9:
            continue
        l0 = ((bz - cz) * (X - cx) + (cx - bx) * (Z - cz)) / den
        l1 = ((cz - az) * (X - cx) + (ax - cx) * (Z - cz)) / den
        l2 = 1 - l0 - l1
        ins = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
        y = l0 * ay + l1 * by + l2 * cy
        H = np.where(ins & (y > H), y, H)
    H = np.where(np.isfinite(H), H, default)
    return float(H.mean())


def _slope(m, a, b, c, d, col, out, stripes=0):
    """Roof slope quad a-b (eave) / d-c (ridge). stripes > 0 splits it into eave-to-ridge strips of
    alternating shade: the columns of a barrel (clay S-) tile roof."""
    if stripes <= 1:
        _quad(m, a, b, c, d, col, out)
        return
    a, b, c, d = (np.asarray(p, np.float64) for p in (a, b, c, d))
    for k in range(stripes):
        t0, t1 = k / stripes, (k + 1) / stripes
        e0, e1 = a + (b - a) * t0, a + (b - a) * t1
        r0, r1 = d + (c - d) * t0, d + (c - d) * t1
        sh = 1.06 if k % 2 == 0 else 0.92
        cc = np.minimum(col * sh, 1.0)
        _quad(m, e0, e1, r1, r0, np.stack([cc * 0.94, cc * 0.94, cc, cc]), out)


def _roof_gable_x(m, x0, x1, z0, z1, ye, t, ov, ov_l, ov_r, roof_col, gable_col, ends=(True, True), stripes=0):
    """Gable roof, ridge along x over [x0,x1]x[z0,z1]; eave overhang ov (front/back), rake
    overhang ov_l / ov_r at the x0 / x1 ends; wall-coloured gable triangles at the wall planes."""
    zm = (z0 + z1) / 2
    yr = ye + (z1 - z0) / 2 * t
    yo = ye - ov * t
    xa, xb = x0 - ov_l, x1 + ov_r
    _slope(m, (xa, yo, z0 - ov), (xb, yo, z0 - ov), (xb, yr, zm), (xa, yr, zm), roof_col, (0, 1, -1), stripes)
    _slope(m, (xa, yo, z1 + ov), (xb, yo, z1 + ov), (xb, yr, zm), (xa, yr, zm), roof_col * 0.97, (0, 1, 1), 0)
    if ends[0]:
        _tri(m, (x0, ye, z0), (x0, ye, z1), (x0, yr, zm), gable_col, (-1, 0, 0))
    if ends[1]:
        _tri(m, (x1, ye, z0), (x1, ye, z1), (x1, yr, zm), gable_col, (1, 0, 0))
    return yr


def _roof_hip(m, x0, x1, z0, z1, ye, t, ov, roof_col, stripes=0):
    X0, X1, Z0, Z1 = x0 - ov, x1 + ov, z0 - ov, z1 + ov
    yb = ye - ov * t
    W, D = X1 - X0, Z1 - Z0
    xm, zm = (X0 + X1) / 2, (Z0 + Z1) / 2
    h = min(W, D) / 2
    yr = yb + h * t
    side = roof_col * 0.96
    if W >= D:
        ra, rb = X0 + h, X1 - h
        if rb - ra > 1e-3:
            _slope(m, (X0, yb, Z0), (X1, yb, Z0), (rb, yr, zm), (ra, yr, zm), roof_col, (0, 1, -1), stripes)
            _slope(m, (X0, yb, Z1), (X1, yb, Z1), (rb, yr, zm), (ra, yr, zm), roof_col * 0.97, (0, 1, 1), 0)
        else:
            _tri(m, (X0, yb, Z0), (X1, yb, Z0), (xm, yr, zm), roof_col, (0, 1, -1))
            _tri(m, (X0, yb, Z1), (X1, yb, Z1), (xm, yr, zm), roof_col * 0.97, (0, 1, 1))
        _tri(m, (X0, yb, Z0), (X0, yb, Z1), (ra, yr, zm), side, (-1, 1, 0))
        _tri(m, (X1, yb, Z0), (X1, yb, Z1), (rb, yr, zm), side, (1, 1, 0))
    else:
        ra, rb = Z0 + h, Z1 - h
        _tri(m, (X0, yb, Z0), (X1, yb, Z0), (xm, yr, ra), roof_col, (0, 1, -1))
        _tri(m, (X0, yb, Z1), (X1, yb, Z1), (xm, yr, rb), roof_col * 0.97, (0, 1, 1))
        _quad(m, (X0, yb, Z0), (X0, yb, Z1), (xm, yr, rb), (xm, yr, ra), side, (-1, 1, 0))
        _quad(m, (X1, yb, Z0), (X1, yb, Z1), (xm, yr, rb), (xm, yr, ra), side, (1, 1, 0))
    return yr


def _gable_tri(m, cx0, cx1, z0, ye, rg, col, vent=None, out=(0, 0, -1)):
    """Gable triangle in the plane z = z0 (base cx0..cx1 at ye, apex at rg). vent = optional colour
    of a square louvre vent tessellated into it (9 tris instead of 1, no coplanar overlay)."""
    xm = (cx0 + cx1) / 2
    half = (cx1 - cx0) / 2
    H = rg - ye
    s = min(0.62, half * 0.32)
    yv = ye + H * 0.5
    ya, yb = yv - s / 2, yv + s / 2
    if vent is None or H < 1.6 or s < 0.3:
        _tri(m, (cx0, ye, z0), (cx1, ye, z0), (xm, rg, z0), col, out)
        return
    hw = lambda y: half * (rg - y) / H
    _quad(m, (cx0, ye, z0), (cx1, ye, z0), (xm + hw(ya), ya, z0), (xm - hw(ya), ya, z0), col, out)
    _quad(m, (xm - hw(ya), ya, z0), (xm - s / 2, ya, z0), (xm - s / 2, yb, z0), (xm - hw(yb), yb, z0), col, out)
    _quad(m, (xm + s / 2, ya, z0), (xm + hw(ya), ya, z0), (xm + hw(yb), yb, z0), (xm + s / 2, yb, z0), col, out)
    _quad(m, (xm - s / 2, ya, z0), (xm + s / 2, ya, z0), (xm + s / 2, yb, z0), (xm - s / 2, yb, z0), vent, out)
    _tri(m, (xm - hw(yb), yb, z0), (xm + hw(yb), yb, z0), (xm, rg, z0), col, out)


def _portico(m, A, B, s0, s1, depth, y_base, t_g, floor_col, roof_col, trim, gable_col):
    """Entry portico with a steep street-facing gable roof (the low, front 'nested' gable of 2000s
    colonials): stoop (2), two slopes (4), fascia-coloured gable (1), two white posts (4). ~11 tris."""
    A, B = np.asarray(A, np.float64), np.asarray(B, np.float64)
    L = float(np.hypot(*(B - A)))
    u = (B - A) / L
    n = np.array([u[1], -u[0]])

    def P(s_, d_, y):
        q = A + u * s_ + n * d_
        return (float(q[0]), y, float(q[1]))
    out = (n[0], 0.0, n[1])
    fy = 0.15
    _quad(m, P(s0, 0, fy), P(s1, 0, fy), P(s1, depth, fy), P(s0, depth, fy), floor_col, (0, 1, 0))
    half = (s1 - s0) / 2 + 0.15
    sm = (s0 + s1) / 2
    yr = y_base + half * t_g
    ov = 0.15
    for sg in (-1, 1):
        _quad(m, P(sm + sg * half, -0.02, y_base), P(sm + sg * half, depth + ov, y_base), P(sm, depth + ov, yr),
              P(sm, -0.02, yr), roof_col * (1.0 if sg < 0 else 0.92), (sg * u[0] + n[0] * 0.0, 1.0, sg * u[1]))
    _tri(m, P(sm - half, depth + ov, y_base), P(sm + half, depth + ov, y_base), P(sm, depth + ov, yr), gable_col, out)
    pw = 0.12
    for s_ in (s0 + 0.15, s1 - 0.15):
        d_ = depth - 0.15
        m.quad(P(s_ - pw, d_, fy), P(s_ + pw, d_, fy), P(s_ + pw, d_, y_base), P(s_ - pw, d_, y_base), trim,
               out=out, two_sided=True)


def _cross_gable(m, cx0, cx1, z0, ye, t, ov, roof_col, gable_col, t_g=None, vent=None):
    """Street-facing gable over [cx0,cx1] on a front slope of pitch t (3 tris): two triangular
    slopes whose valleys run into the main roof, plus the gable triangle. t_g = optional steeper
    pitch of the gable itself (its ridge then runs back until it meets the main slope)."""
    t_g = t if t_g is None else max(float(t_g), t)
    half = (cx1 - cx0) / 2
    xm = (cx0 + cx1) / 2
    rg = ye + half * t_g
    zr = z0 + half * t_g / t
    t = t_g
    yo = ye - ov * t
    _tri(m, (cx0 - ov, yo, z0 - ov), (xm, rg, z0 - ov), (xm, rg, zr), roof_col * 1.03, (-1, 1, 0))
    _tri(m, (cx1 + ov, yo, z0 - ov), (xm, rg, z0 - ov), (xm, rg, zr), roof_col * 0.93, (1, 1, 0))
    _gable_tri(m, cx0, cx1, z0, ye, rg, gable_col, vent)
    return rg


def _far_box(x0, x1, z0, z1, eave, ridge, t, ov, wall, roof_col, window):
    """12-tri stand-in: 4 wall quads + 4-tri pyramid roof (with the near model's overhang)."""
    m = Mesh()
    fw = wall * 0.85 + window * 0.15
    yb = eave - ov * t
    ctr = np.array([(x0 + x1) / 2, 0, (z0 + z1) / 2])
    pts = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    for k in range(4):
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % 4]
        o = np.array([(ax + bx) / 2, 0, (az + bz) / 2]) - ctr
        _quad(m, (ax, 0, az), (bx, 0, bz), (bx, yb, bz), (ax, yb, az), fw * (1.0 if k % 2 == 0 else 0.97), o)
    R = [(x0 - ov, z0 - ov), (x1 + ov, z0 - ov), (x1 + ov, z1 + ov), (x0 - ov, z1 + ov)]
    apex = (ctr[0], ridge, ctr[2])
    for k in range(4):
        (ax, az), (bx, bz) = R[k], R[(k + 1) % 4]
        o = np.array([(ax + bx) / 2 - ctr[0], 0.8, (az + bz) / 2 - ctr[2]])
        _tri(m, (ax, yb, az), (bx, yb, bz), apex, roof_col * (1.0 if k % 2 == 0 else 0.96), o)
    return m


# ------------------------------------------------------------------ texture materials (PNCK v2)
TEXTURES = True        # tag near meshes with texture materials (tools/textures); False = plain colours


def _apart(col, other):
    """Nudge a garage door colour off the wall colour's shade ray. Materials are assigned by colour
    (texmap.assign matches shade variants), so a door the same hue as a pale wall would take the whole
    wall as raised garage panels. The nudge (~2 %) is not visible."""
    col = np.asarray(col, np.float64)
    if not TEXTURES or other is None:
        return col
    from models import texmap
    o = np.asarray(other, np.float64)
    ray = np.stack([o * s for s in texmap.SHADES])
    for step in (0.0, 1.0, -1.0, 2.0, -2.0):
        c = np.clip(col + step * np.array([0.025, 0.0, -0.025]), 0.0, 1.0)
        if all(np.abs(ray - c * k).max(axis=1).min() > 0.015 for k in (1.0, 0.98, 0.96)):
            return c
    return col


def _texture(m, wall, brick, roof_col, glass, shutter, gd_col, trim, style="midwest", tile=False, stone=False,
             stoop=None):
    """Tag the near mesh's surfaces with materials by colour (models/texmap.py): brick / ledgestone,
    siding or stucco, shingles or clay tile, colonial windows, shutters, raised-panel garage doors and
    the concrete stoop. Trim stays plain white. Returns the mesh."""
    if not TEXTURES:
        return m
    from models import texmap
    glass = np.asarray(glass, np.float64)
    gl = [glass[0], glass[1]] if glass.ndim == 2 else [glass]
    table = [(gd_col, "garage_raised_panel", (1.0, 0.98, 0.96)),
             (trim, "", (1.0, 0.98, 0.96)),
             (gl, "window_colonial", texmap.SHADES + (1.18,)),
             (shutter, "shutter"),
             (brick, ("ledgestone" if stone else texmap.brick_material(brick)) if brick is not None else None),
             (wall, "stucco" if style == "florida" else "siding_lap"),
             (roof_col, "clay_tile_roof" if tile else "shingle_arch"),
             (stoop, "concrete")]
    texmap.assign(m, table)
    return m


# ------------------------------------------------------------------ house()
def _rng(seed, style):
    return np.random.default_rng([abs(int(seed)) % (2 ** 31), zlib.crc32(style.encode())])


def _spread(a, b, n, ww, avoid=()):
    """n window columns of width ww evenly spread inside [a, b]."""
    if n <= 0 or b - a < ww + 0.6:
        return []
    out = []
    for k in range(n):
        c = a + (b - a) * (k + 0.5) / n
        out.append((c - ww / 2, c + ww / 2))
    return out


def house(w, d, storeys=1, roof="gable", wall=None, roof_col=None, trim=None, window=None, door=None, garage=None,
          garage_w=6.0, style="midwest", seed=0, brick=None, porch=None, near_max=None, tile=False, spec=None):
    """w = width along local x (street frontage), d = depth along z, front facade at z = -d/2.
    storeys 1 or 2. roof 'gable' (ridge along x) | 'hip'. garage None | 'left' | 'right': an
    attached garage with a (2-car, ~4.9 m x 2.2 m) garage door on the front facade at that end.
    Colours are rgb float arrays (0..1); None picks from the style's palettes (seeded).
    brick: optional masonry colour: 2-storey -> brick lower storey on the front (and sides when the
    budget allows) under `wall` siding; 1-storey -> brick walls with siding gables.
    porch None | 'door' | 'full': covered front porch with white posts over the door / the living front.
    near_max: triangle budget of the near mesh (default NEAR_MAX).
    spec: optional style_profile.sample_house() dict (midwest): pitch_deg / gable_pitch_deg, brick_mode
    ('full' = the whole front is brick, gables too), shutters, front_gables (street-facing gables on the
    main roof), garage 'side_load_*' (garage door on the side wall, shuttered windows on the front),
    garage_door colour.
    -> dict(near=Mesh, far=Mesh, eave=float, ridge=float, walk_top=float,
            garage_door_x=float|None,   # local x of the garage door centre (driveway goes there)
            side_load=bool)             # garage door on the side wall: driveway runs beside the house"""
    style = style if style in STYLES else "midwest"
    rng = _rng(seed, style)
    if style == "florida" and spec is not None:
        return florida_house(w, d, storeys, roof, wall=wall, roof_col=roof_col, trim=trim, window=window, door=door,
                             garage=garage, garage_w=garage_w, seed=seed, brick=brick, porch=porch,
                             near_max=near_max, tile=tile, spec=spec)
    spec = spec if (spec is not None and style == "midwest") else None
    E1, E2, W1S, W1H, W2S, W2H, SPY, DH = _dims(spec)
    w, d = float(max(w, 5.0)), float(max(d, 5.0))
    storeys = 2 if storeys >= 2 else 1
    roof = "hip" if roof == "hip" else "gable"
    # ---- seeded choices (always drawn, so the stream does not depend on which colours were given)
    r = rng.random(12)
    if style == "florida":
        walls_p, roofs_p = FLORIDA_WALLS, (FLORIDA_ROOFS_TILE if r[0] < 0.6 else FLORIDA_ROOFS_SHINGLE)
        pitch = (20.0 + 4.0 * r[1]) if roof == "hip" else (22.0 + 5.0 * r[1])
        ov = 0.55
    else:
        walls_p, roofs_p = MIDWEST_WALLS, MIDWEST_ROOFS
        pitch = (30.0 + 7.0 * r[1]) if roof == "gable" else (26.0 + 5.0 * r[1])
        ov = 0.4
    wall = np.asarray(wall, np.float64) if wall is not None else walls_p[int(r[2] * len(walls_p)) % len(walls_p)]
    roof_col = np.asarray(roof_col, np.float64) if roof_col is not None else roofs_p[int(r[3] * len(roofs_p)) % len(roofs_p)]
    trim = np.asarray(trim, np.float64) if trim is not None else TRIM_WHITE
    window = np.asarray(window, np.float64) if window is not None else WINDOW
    door = np.asarray(door, np.float64) if door is not None else DOOR_COLS[int(r[4] * len(DOOR_COLS)) % len(DOOR_COLS)]
    if spec is not None and spec.get("pitch_deg"):
        pitch = float(spec["pitch_deg"]) if roof == "gable" else min(float(spec["pitch_deg"]), 34.0)
    t = math.tan(math.radians(pitch))
    t_g = math.tan(math.radians(float(spec.get("gable_pitch_deg") or pitch))) if spec is not None else None
    ww = (1.2, 1.5, 1.8)[int(r[5] * 3) % 3] if storeys == 1 else (1.0, 1.15, 1.3)[int(r[5] * 3) % 3]
    door_f = r[6]
    n_gables = int(spec.get("front_gables", 0)) if spec is not None else (1 if r[7] < 0.75 else 0)
    cross_ok = style == "midwest" and roof == "gable" and n_gables > 0
    if spec is not None:
        window = WINDOW_SKY if spec.get("window") is None else np.asarray(spec["window"], np.float64)
    glass = _glass(window)
    gd_col = GARAGE_DOOR if spec is None or spec.get("garage_door") is None else np.asarray(spec["garage_door"], np.float64)
    gd_col = _apart(gd_col, wall)
    near_max = NEAR_MAX if near_max is None else int(near_max)
    if spec is not None and spec.get("near_cap"):
        near_max = min(near_max, int(spec["near_cap"]))
    brick = None if brick is None else np.asarray(brick, np.float64)
    full_brick = brick is not None and spec is not None and spec.get("brick_mode") == "full"
    lo_col = brick if brick is not None else wall            # front / lower storey masonry
    split2 = (SPY, wall) if (brick is not None and storeys == 2 and not full_brick) else None
    gable_col = brick if full_brick else wall                # street-facing gable triangles
    shutter = None if spec is None or spec.get("shutters") is None else np.asarray(spec["shutters"], np.float64)
    side_load = spec is not None and str(spec.get("garage", "")).startswith("side_load")
    sww = ww + 2 * SHUTTER_W                                 # window column incl. shutters

    def wops_(sill, head, o):
        return _swin(sill, head, glass, trim, o["trim"], shutter if o["shutters"] else None, ww)
    porch_kind = porch if porch in ("door", "full") else None
    stoop = hexrgb("#BEB8AC")

    x0, x1, z0, z1 = -w / 2, w / 2, -d / 2, d / 2
    eave = E2 if storeys == 2 else E1
    # ---- garage geometry
    gside = garage if garage in ("left", "right") else None
    gw = min(float(garage_w), w * 0.5) if gside else 0.0
    wing = None
    if gside and storeys == 2 and w - gw >= 7.0:
        wing = (x1 - gw, x1) if gside == "right" else (x0, x0 + gw)
        mx0, mx1 = (x0, x1 - gw) if gside == "right" else (x0 + gw, x1)
    else:
        mx0, mx1 = x0, x1
    gdw = min(GDOOR_W, max(gw - 0.8, 2.4)) if gside else 0.0

    def build(o):
        """o: dict of optional features; -> (near Mesh, roof triangles list, garage_door_x)."""
        m, rm = Mesh(), Mesh()
        cw = sww if o["shutters"] else ww          # front window column width (shutters included)
        front_cols, back_cols = [], []
        gx = None
        sx0 = mx0 - x0                       # main box in front-wall s coordinates (s = x - x0)
        sx1 = mx1 - x0
        wing_cols = []
        if gside and wing is None:          # garage inside the main box at one end
            if gside == "right":
                ga, gb = sx1 - gw, sx1
            else:
                ga, gb = sx0, sx0 + gw
            gc = (ga + gb) / 2
            if side_load:
                # side-load garage: shuttered windows on the street side, the door on the side wall
                cw_ = sww if o["shutters"] else ww
                wops = wops_(W1S, W1H, o) + (wops_(W2S, W2H, o) if storeys == 2 and o["upper_over_garage"] else [])
                gcols = [(a_, b_, wops) for a_, b_ in _spread(ga + 0.3, gb - 0.3, min(o["sl_win"], 2 if gb - ga > 2 * cw_ + 1.6 else 1), cw_)]
                gx = None
            else:
                ops = [(0.0, GDOOR_H, gd_col)]
                if o["trim"]:
                    ops.append((GDOOR_H, SPY, trim))
                if storeys == 2 and o["upper_over_garage"]:
                    ops.append((W2S, W2H, glass, gdw / 2 - 1.3, gdw / 2 + 1.3))
                gcols = [(gc - gdw / 2, gc + gdw / 2, ops)]
                gx = x0 + gc
            front_cols += gcols
            la, lb = (sx0, ga) if gside == "right" else (gb, sx1)
        else:
            la, lb = sx0, sx1
        # ---- living part of the front facade
        if storeys == 1:
            # door at a seeded position, nearer the garage when there is one
            span = lb - la
            if gside == "right":
                dc = la + span * (0.55 + 0.25 * door_f)
            elif gside == "left":
                dc = la + span * (0.45 - 0.25 * door_f)
            else:
                dc = la + span * (0.38 + 0.24 * door_f)
            dc = min(max(dc, la + 0.9), lb - 0.9)
            front_cols.append((dc - DOOR_W / 2, dc + DOOR_W / 2, [(0.0, DH, door)]))
            segs = [[la, dc - DOOR_W / 2 - 0.3, 0], [dc + DOOR_W / 2 + 0.3, lb, 0]]
            for _ in range(o["front_win"]):     # give each window to the roomiest side
                k = max((0, 1), key=lambda i: (segs[i][1] - segs[i][0]) / (segs[i][2] + 1))
                if (segs[k][1] - segs[k][0]) / (segs[k][2] + 1) < cw + (0.9 if cw == ww else 0.5):
                    break
                segs[k][2] += 1
            for a0, b0, nk in segs:
                front_cols += [(a, b, wops_(W1S, W1H, o)) for a, b in _spread(a0, b0, nk, cw)]
        else:
            dc = (la + lb) / 2              # colonial: centred door, symmetric bays
            dops = [(0.0, DH, door)]
            if o["upper_over_door"] and spec is not None:
                # 2-storey entry: a tall (arched) window from above the door to the upper window heads
                dops += [(DH + 0.18, W2H + 0.25, glass), (W2H + 0.25, W2H + 0.45, trim)]
            elif o["upper_over_door"]:
                dops += _win(W2S, W2H, glass, trim, o["trim"])
            front_cols.append((dc - DOOR_W / 2 - 0.1, dc + DOOR_W / 2 + 0.1, dops))
            n = o["front_win"][0]
            half = (lb - la) / 2
            for k in range(n):
                off = (DOOR_W / 2 + 0.5) + (half - DOOR_W / 2 - 0.5) * (k + 0.5) / n
                for sgn in (-1, 1):
                    c = dc + sgn * off
                    front_cols.append((c - cw / 2, c + cw / 2, wops_(W1S, W1H, o) + wops_(W2S, W2H, o)))
        # ---- front wall (+ white frieze board under the eave)
        ftop = eave - FRIEZE if o["frieze"] else eave
        _facade(m, (x0 + sx0, z0), (x0 + sx1, z0), 0.0, ftop, [(a - sx0, b - sx0, ops) for a, b, ops in front_cols],
                lo_col, (0, 0, -1), split=split2 if o["split"] else None)
        if o["porch"]:
            if porch_kind == "full" and lb - la > 5.0:
                pa, pb, dep = la + 0.3, lb - 0.3, 2.1
            else:
                pa, pb, dep = max(la + 0.2, dc - 1.5), min(lb - 0.2, dc + 1.5), 1.6
            ytop = (eave - FRIEZE - 0.05) if storeys == 1 else 3.15
            npost = 2 if pb - pa < 6.0 else 3
            if spec is not None and porch_kind != "full":
                _portico(m, (x0, z0), (x1, z0), pa + 0.3, pb - 0.3, dep, DH + 0.35, t_g, stoop, roof_col, trim,
                         gable_col if storeys == 2 else trim)
            else:
                _porch(m, (x0, z0), (x1, z0), pa, pb, dep, ytop, stoop, roof_col, trim, posts=npost)
        if o["frieze"]:
            _quad(m, (mx0, ftop, z0), (mx1, ftop, z0), (mx1, eave, z0), (mx0, eave, z0), trim, (0, 0, -1))
        # ---- back wall
        nb = o["back_win"]
        bl = mx1 - mx0
        bops = [(W1S, W1H, glass)] + ([(W2S, W2H, glass)] if storeys == 2 and o["back_upper"] else [])
        back_cols = [(a, b, bops) for a, b in _spread(0.8, bl - 0.8, nb, 1.2)]
        if style == "florida" and nb >= 1 and bl >= 7.0:
            # sliding glass doors onto the patio / lanai, plus a window beside them
            c = bl * 0.5
            back_cols = [(c - 1.3, c + 1.3, [(0.0, 2.15, glass)])]
            if nb >= 2:
                back_cols += [(a, b, bops) for a, b in _spread(c + 1.9, bl - 0.6, 1, 1.2)]
        one_brick = brick is not None and storeys == 1
        _facade(m, (mx1, z1), (mx0, z1), 0.0, eave, back_cols, (brick if one_brick else wall) * 0.98, (0, 0, 1))
        # ---- sides (a window each when the budget allows)
        side_col = brick if one_brick else (brick if (split2 and o["brick_sides"]) else wall)
        ssplit = (SPY, wall * 0.96) if (split2 and o["brick_sides"]) else None
        sc = [(d / 2 - 0.6, d / 2 + 0.6, [(W1S, W1H, glass)])] if (o["side_win"] and d >= 6.0) else []
        scl, scr = sc, sc
        if side_load and gside and wing is None:
            sdw = min(gdw, d - 1.4)
            if gside == "right":                 # facade runs front -> back
                scr = [(0.6, 0.6 + sdw, [(0.0, GDOOR_H, gd_col)])]
            else:                                # facade runs back -> front
                scl = [(d - 0.6 - sdw, d - 0.6, [(0.0, GDOOR_H, gd_col)])]
        _facade(m, (mx0, z1), (mx0, z0), 0.0, eave, scl, side_col * 0.96, (-1, 0, 0), split=ssplit)
        _facade(m, (mx1, z0), (mx1, z1), 0.0, eave, scr, side_col * 0.96, (1, 0, 0), split=ssplit)
        # ---- main roof
        nst = (5 if (mx1 - mx0) < 13 else 7) if (tile and o["tile"]) else 0     # front slope only
        if roof == "hip":
            ridge = _roof_hip(rm, mx0, mx1, z0, z1, eave, t, ov, roof_col, stripes=nst)
        else:
            ridge = _roof_gable_x(rm, mx0, mx1, z0, z1, eave, t, ov, ov, ov, roof_col, wall * 0.96, stripes=nst)
        if o["cross"] and spec is None:
            if gside and wing is None:
                ca, cb = (x0 + sx1 - gw, x0 + sx1) if gside == "right" else (x0 + sx0, x0 + sx0 + gw)
                ca, cb = ca + 0.3, cb - 0.3
            else:
                c = x0 + dc
                ca, cb = c - 2.3, c + 2.3
            ca, cb = max(ca, mx0 + 0.2), min(cb, mx1 - 0.2)
            if (cb - ca) / 2 * t < (ridge - eave) - 0.4 and cb - ca > 2.5:
                _cross_gable(rm, ca, cb, z0, eave, t, ov, roof_col, wall)
        elif o["cross"]:
            # profile houses: 1-3 steep street-facing gables (a big one over a bay, one over the entry,
            # one over an in-box garage), side by side, never overlapping
            cands = []
            if gside and wing is None:
                ga_, gb_ = (x0 + sx1 - gw, x0 + sx1) if gside == "right" else (x0 + sx0, x0 + sx0 + gw)
                cands.append((ga_ + 0.3, gb_ - 0.3))
            lw = (lb - la)
            big = min(8.4, max(4.0, lw * 0.5))
            away_right = gside == "left" or (gside is None and door_f >= 0.5)
            if away_right:
                cands.insert(0, (x0 + lb - 0.3 - big, x0 + lb - 0.3))
            else:
                cands.insert(0, (x0 + la + 0.3, x0 + la + 0.3 + big))
            cands.append((x0 + dc - 1.7, x0 + dc + 1.7))
            used = []
            for ca, cb in cands:
                if len(used) >= o["gables"]:
                    break
                ca, cb = max(ca, mx0 + 0.2), min(cb, mx1 - 0.2)
                if cb - ca < 2.5 or any(ca < ub + 0.15 and ua < cb + 0.15 for ua, ub in used):
                    continue
                if (cb - ca) / 2 * t_g >= (ridge - eave) - 0.3:
                    continue
                _cross_gable(rm, ca, cb, z0, eave, t, ov, roof_col, gable_col, t_g=t_g,
                             vent=trim if (not used and o["vent"]) else None)
                used.append((ca, cb))
        # ---- 1-storey garage wing (2-storey houses)
        if wing is not None:
            wa, wb = wing
            wz0 = z0 + 0.6
            wz1 = min(z1, wz0 + 7.2)
            we = E1
            wt = min(t, (eave - 0.3 - we) / ((wz1 - wz0) / 2))
            inner = wa if gside == "right" else wb
            outer = wb if gside == "right" else wa
            # garage door next to the main block, plain pier at the outer end
            sdoor = []
            if side_load:
                # side-load: shuttered windows on the street side, the door on the outer side wall
                cw_ = sww if o["shutters"] else ww
                cols = [(a_, b_, wops_(W1S, W1H, o)) for a_, b_ in
                        _spread(0.5, (wb - wa) - 0.5, min(o["sl_win"], 2 if (wb - wa) > 2 * cw_ + 1.6 else 1), cw_)]
                sdw = min(gdw, (wz1 - wz0) - 1.0)
                sdoor = [(0.5, 0.5 + sdw, [(0.0, GDOOR_H, gd_col)])]
                gx = None
            elif gside == "right":
                cols = [(0.0, gdw, [(0.0, GDOOR_H, gd_col)])]
                gx = wa + gdw / 2
            else:
                cols = [((wb - wa) - gdw, wb - wa, [(0.0, GDOOR_H, gd_col)])]
                gx = wb - gdw / 2
            if o["trim"] and not side_load:
                cols = [(a_, b_, ops_ + [(GDOOR_H, SPY, trim)]) for a_, b_, ops_ in cols]
            _facade(m, (wa, wz0), (wb, wz0), 0.0, we, cols, lo_col, (0, 0, -1))
            _facade(m, (wb, wz1), (wa, wz1), 0.0, we, [], wall * 0.98, (0, 0, 1))
            so = 1 if gside == "right" else -1
            wcol = lo_col if o["brick_sides"] else wall
            if so > 0:
                _facade(m, (outer, wz0), (outer, wz1), 0.0, we, sdoor, wcol * 0.96, (1, 0, 0))
            else:
                L_ = wz1 - wz0
                _facade(m, (outer, wz1), (outer, wz0), 0.0, we, [(L_ - b_, L_ - a_, op_) for a_, b_, op_ in sdoor],
                        wcol * 0.96, (-1, 0, 0))
            if gside == "right":
                _roof_gable_x(rm, wa, wb, wz0, wz1, we, wt, ov, 0.0, ov, roof_col, wall * 0.96, ends=(False, True))
            else:
                _roof_gable_x(rm, wa, wb, wz0, wz1, we, wt, ov, ov, 0.0, roof_col, wall * 0.96, ends=(True, False))
        m.extend(rm)
        return m, rm, ridge, gx

    # ---- features: start with everything and drop the least valuable until within budget
    if storeys == 1:
        span = (w - gw)
        nmax = int(min(4, max(1, (span - 2.0) // (ww + 1.6))))
        o = dict(front_win=nmax, back_win=2, cross=cross_ok, frieze=True, back_upper=False, upper_over_door=False,
                 upper_over_garage=False, trim=True, brick_sides=False, side_win=True, porch=bool(porch_kind),
                 tile=bool(tile))
    else:
        o = dict(front_win=(2, 2), back_win=2, cross=cross_ok and spec is not None, frieze=True, back_upper=True,
                 upper_over_door=True, upper_over_garage=True, trim=True, brick_sides=False, side_win=True,
                 porch=bool(porch_kind), tile=bool(tile))
    o["shutters"] = shutter is not None
    o["gables"] = max(1, n_gables)
    o["sl_win"] = 2                 # street-side windows of a side-load garage
    o["vent"] = spec is not None    # louvre vent in the big street gable
    o["split"] = True               # brick lower storey / siding upper (False: brick to the eave)
    drops = [("back_upper", False), ("back_win", 1), ("side_win", False), ("brick_sides", False), ("back_win", 0),
             ("frieze", False), ("vent", False), ("gables", 2), ("gables", 1), ("shutters", False), ("cross", False),
             ("upper_over_door", False), ("porch", False), ("tile", False), ("trim", False)]
    if spec is not None and storeys == 2:
        # profile 2-storey fronts: the gables and shutters carry the look; the door's upper window, the
        # window over the garage and the outer window pair go before them
        drops = [("back_upper", False), ("back_win", 1), ("side_win", False), ("brick_sides", False),
                 ("back_win", 0), ("frieze", False), ("upper_over_garage", False), ("front_win", (1, 1)),
                 ("vent", False), ("upper_over_door", False), ("gables", 2), ("shutters", False), ("gables", 1),
                 ("cross", False),
                 ("porch", False), ("tile", False), ("trim", False), ("sl_win", 1), ("split", False), ("sl_win", 0)]
    if tile:
        # tile roofs read better than a third or fourth front window
        drops = drops[:-3] + [("front_win", k) for k in range(nmax - 1, 1, -1)] + drops[-3:] if storeys == 1 else drops
    if storeys == 1:
        drops += [("front_win", k) for k in range(nmax - 1, 0, -1)]
    else:
        drops += [("front_win", (1, 1)), ("upper_over_garage", False)]
    near, rm, ridge, gx = build(o)
    for key, val in drops:
        if len(near) <= near_max:
            break
        if o[key] == val:
            continue
        o[key] = val
        near, rm, ridge, gx = build(o)
    # ---- walk_top over the wall footprint (main block + wing)
    rects = [(mx0, z0, mx1, z1)]
    if wing is not None:
        rects.append((wing[0], z0 + 0.6, wing[1], min(z1, z0 + 0.6 + 7.2)))

    def inside(X, Z):
        k = np.zeros(len(X), bool)
        for a, b, c, e in rects:
            k |= (X >= a) & (X <= c) & (Z >= b) & (Z <= e)
        return k

    roofP, _, _ = rm.arrays()
    walk = _mean_roof(roofP, inside, (x0, z0, x1, z1), eave)
    far = _far_box(x0, x1, z0, z1, eave, ridge, t, ov, wall, roof_col, window)
    sl = bool(side_load and gside)
    if sl:
        gx = (x1 + 2.2) if gside == "right" else (x0 - 2.2)     # driveway beside the garage wall
    _texture(near, wall, brick, roof_col, glass, shutter, gd_col, trim, style=style, tile=bool(tile and style == "florida"),
             stone=bool(spec is not None and spec.get("build") == "craftsman"), stoop=stoop)
    return dict(near=near, far=far, roof_mesh=rm, wall_eave=float(E1 if wing is not None else eave),
                eave=float(eave), ridge=float(ridge), walk_top=float(walk),
                garage_door_x=None if gx is None else float(gx), side_load=sl)


# ------------------------------------------------------------------ florida_house()
def florida_house(w, d, storeys=1, roof="hip", wall=None, roof_col=None, trim=None, window=None, door=None,
                  garage=None, garage_w=6.0, seed=0, brick=None, porch=None, near_max=None, tile=False, spec=None):
    """Florida house from a style-profile spec (style_profile.sample_house); house(style="florida",
    spec=...) lands here. spec["build"] picks the builder:
      'stucco' (default when the spec has no build): the classic 1990s-2000s Florida house: stucco walls,
               hip/gable roof with clay barrel-tile stripes when spec["tile"], arched-entry portico,
               sliding doors onto the lanai.
      'craftsman': the 2010s builder "coastal craftsman": steep street-facing gables (a 1-storey garage
               wing gable beside a 2-storey front gable on 2-storey houses), divided-lite windows with
               shutters, a covered entry porch, stone (spec brick colour) on the lower storey of the front,
               shingle roof (no tile), colours from the profile.
    Same return dict as house()."""
    spec = dict(spec or {})
    build = spec.get("build") or "stucco"
    nm = NEAR_MAX if near_max is None else int(near_max)
    if build != "craftsman":
        return house(w, d, storeys, roof, wall=wall, roof_col=roof_col, trim=trim, window=window, door=door,
                     garage=garage, garage_w=garage_w, style="florida", seed=seed, brick=None, porch=porch,
                     near_max=nm, tile=bool(spec.get("tile", tile)), spec=None)
    stone = brick if brick is not None else spec.get("brick")
    storeys = 2 if storeys >= 2 else 1
    if storeys == 1 or stone is None:
        stone = None                    # 1-storey: no stone (a full stone front reads as brick)
        spec["brick_mode"] = None
    else:
        spec["brick_mode"] = "lower"    # stone on the lower storey of the front, siding / stucco above
    spec["tile"] = False
    # the midwest builder carries the spec geometry (street gables, shutters, garage wing); Florida only
    # changes the materials and the budget
    return house(w, d, storeys, roof, wall=wall, roof_col=roof_col, trim=trim, window=window, door=door,
                 garage=garage, garage_w=garage_w, style="midwest", seed=seed, brick=stone, porch=porch,
                 near_max=nm, tile=False, spec=spec)


# ------------------------------------------------------------------ poly_house()
def _offset_ring(V, dist):
    """Offset a CCW ring (n,2) by dist (positive = inwards) via intersection of the offset edge
    lines (mitre). Returns (n,2) or None if it degenerates (edge flips / self-intersection)."""
    n = len(V)
    E = np.roll(V, -1, axis=0) - V
    L = np.linalg.norm(E, axis=1)
    if (L < 1e-6).any():
        return None
    U = E / L[:, None]
    N = np.stack([-U[:, 1], U[:, 0]], 1)         # left normal = inwards for a CCW ring
    out = np.empty_like(V)
    for i in range(n):
        j = (i - 1) % n                           # edges j (into vertex i) and i (out of it)
        p1, d1 = V[j] + N[j] * dist, U[j]
        p2, d2 = V[i] + N[i] * dist, U[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-6:                       # collinear edges
            out[i] = V[i] + N[i] * dist
            continue
        s = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out[i] = p1 + d1 * s
    E2 = np.roll(out, -1, axis=0) - out
    if (np.einsum("ij,ij->i", E2, E) <= 1e-6).any():
        return None
    q = Polygon(out)
    if not q.is_valid or q.area < 0.5:
        return None
    # mitre spikes: a vertex may not move further than ~3x the offset
    if (np.linalg.norm(out - V, axis=1) > 3.2 * abs(dist) + 1e-6).any():
        return None
    return out


def poly_house(poly, eave, roof_col, wall, trim, window, front=None, seed=0):
    """Arbitrary footprint (shapely Polygon in LOCAL xz around the origin, <= ~10 vertices, already
    simplified) for OSM building footprints that are not rectangular. Walls up to `eave` (y), a cheap
    hip roof (inset style), a window strip on edges >= 4 m.
    front = optional (ux, uz) unit vector towards the street: those edges get a door + more windows.
    -> same dict keys (garage_door_x None)."""
    roof_col, wall, trim, window = (np.asarray(c, np.float64) for c in (roof_col, wall, trim, window))
    eave = float(eave)
    poly = Polygon(poly.exterior)
    poly = shp_orient(poly, sign=1.0)
    tol = 0.3
    while len(poly.exterior.coords) - 1 > 12 and tol < 5:
        poly = shp_orient(Polygon(poly.simplify(tol, preserve_topology=True).exterior), sign=1.0)
        tol *= 1.6
    V = np.asarray(poly.exterior.coords, np.float64)[:-1]
    n = len(V)
    rng = np.random.default_rng(abs(int(seed)) % (2 ** 31))
    pitch = 24.0 + 4.0 * rng.random()
    t = math.tan(math.radians(pitch))
    glass = _glass(window)
    # ---- roof: inset hip (eave overhang + slopes to an inset ring + flat cap)
    rm = Mesh()
    thick = 2.0 * poly.area / max(poly.length, 1e-6)
    inner, w_in = None, min(4.0, 0.48 * thick)
    while w_in >= 0.8:
        inner = _offset_ring(V, w_in)
        if inner is not None:
            break
        w_in *= 0.7
    ov = 0.4
    outer = _offset_ring(V, -ov)
    if outer is None:
        outer, ov = V.copy(), 0.0
    yo = eave - ov * t
    if inner is not None:
        ytop = eave + w_in * t
        for i in range(n):
            k = (i + 1) % n
            mid = (V[i] + V[k]) / 2
            ctr = V.mean(0)
            o = (mid[0] - ctr[0], 2.0, mid[1] - ctr[1])
            col = roof_col * (1.0 if i % 2 == 0 else 0.96)
            _quad(rm, (outer[i][0], yo, outer[i][1]), (outer[k][0], yo, outer[k][1]),
                  (inner[k][0], ytop, inner[k][1]), (inner[i][0], ytop, inner[i][1]), col, o)
        T = earcut_polygon(Polygon(inner))
        for tri in T:
            _tri(rm, (tri[0][0], ytop, tri[0][1]), (tri[1][0], ytop, tri[1][1]), (tri[2][0], ytop, tri[2][1]),
                 roof_col * 0.97, (0, 1, 0))
    else:
        ytop = eave
        T = earcut_polygon(Polygon(V))
        for tri in T:
            _tri(rm, (tri[0][0], eave, tri[0][1]), (tri[1][0], eave, tri[1][1]), (tri[2][0], eave, tri[2][1]),
                 roof_col, (0, 1, 0))
    # ---- walls with greedy openings
    E = [(V[i], V[(i + 1) % n]) for i in range(n)]
    Ls = [float(np.hypot(*(b - a))) for a, b in E]
    outs = [np.array([(b - a)[1], 0.0, -(b - a)[0]]) / max(L, 1e-9) for (a, b), L in zip(E, Ls)]
    fv = None if front is None else np.array([front[0], 0.0, front[1]], np.float64)
    fscore = [0.0 if fv is None else float(o @ fv) for o in outs]
    two_rows = eave >= WIN2_HEAD + 0.4
    feats = {i: dict(door=None, wins=[]) for i in range(n)}

    def wall_tris():
        tot = 0
        for i in range(n):
            f = feats[i]
            k = len(f["wins"]) + (f["door"] is not None)
            per = 3 if not two_rows else 5
            tot += 2 * (k + 1) + 2 * per * len(f["wins"]) + (4 if f["door"] is not None else 0)
        return tot

    budget = POLY_NEAR_MAX - len(rm)
    # priority list
    order = []
    if fv is not None:
        cand = [i for i in range(n) if fscore[i] > 0.5 and Ls[i] >= 2.5]
        if cand:
            di = max(cand, key=lambda i: Ls[i] * fscore[i])
            order.append(("door", di))
        for rnd in range(4):
            for i in sorted([i for i in range(n) if fscore[i] > 0.5 and Ls[i] >= 4.0], key=lambda i: -Ls[i]):
                order.append(("win", i))
    for rnd in range(2):
        for i in sorted([i for i in range(n) if Ls[i] >= 4.0 and fscore[i] <= 0.5], key=lambda i: -Ls[i]):
            if rnd == 0 or Ls[i] >= 9.0:
                order.append(("win", i))

    def layout(i):
        """Opening columns of edge i from its feature counts, evenly spaced."""
        f = feats[i]
        L = Ls[i]
        items = (["door"] if f["door"] is not None else []) + ["win"] * len(f["wins"])
        k = len(items)
        if k == 0:
            return []
        if f["door"] is not None and k > 1:     # door in the middle of the window row
            items = ["win"] * (len(f["wins"]) // 2) + ["door"] + ["win"] * (len(f["wins"]) - len(f["wins"]) // 2)
        cols = []
        for j, it in enumerate(items):
            c = L * (j + 0.5) / k
            if it == "door":
                ops = [(0.0, DOOR_H, hexrgb("#4A3A2E"))]
                cols.append((c - DOOR_W / 2, c + DOOR_W / 2, ops))
            else:
                ops = [(WIN_SILL, WIN_HEAD, glass)] + ([(WIN2_SILL, WIN2_HEAD, glass)] if two_rows else [])
                cols.append((c - 0.6, c + 0.6, ops))
        return cols

    def fits(i, extra):
        L = Ls[i]
        k = len(feats[i]["wins"]) + (feats[i]["door"] is not None) + extra
        return L / k >= 2.2

    for kind, i in order:
        if not fits(i, 1):
            continue
        if kind == "door":
            feats[i]["door"] = True
        else:
            feats[i]["wins"].append(True)
        if wall_tris() > budget:
            if kind == "door":
                feats[i]["door"] = None
            else:
                feats[i]["wins"].pop()
    m = Mesh()
    for i, ((a, b), o) in enumerate(zip(E, outs)):
        shade_k = 1.0 if i % 2 == 0 else 0.97
        _facade(m, a, b, 0.0, eave, layout(i), wall * shade_k, o)
    m.extend(rm)
    roofP, _, _ = rm.arrays()
    from shapely import contains_xy
    walk = _mean_roof(roofP, lambda X, Z: contains_xy(poly, X, Z), poly.bounds, eave)
    ridge = float(ytop)
    # ---- far: walls as single quads + flat top at walk_top height
    far = Mesh()
    fw = wall * 0.85 + window * 0.15
    FV = V
    if 3 * n - 2 > POLY_FAR_MAX:
        FV = np.asarray(shp_orient(poly.minimum_rotated_rectangle, sign=1.0).exterior.coords)[:-1]
    fn = len(FV)
    yf = max(walk, eave)
    for i in range(fn):
        a, b = FV[i], FV[(i + 1) % fn]
        o = np.array([(b - a)[1], 0.0, -(b - a)[0]])
        _quad(far, (a[0], 0, a[1]), (b[0], 0, b[1]), (b[0], yf, b[1]), (a[0], yf, a[1]), fw * (1.0 if i % 2 == 0 else 0.97), o)
    for tri in earcut_polygon(Polygon(FV)):
        _tri(far, (tri[0][0], yf, tri[0][1]), (tri[1][0], yf, tri[1][1]), (tri[2][0], yf, tri[2][1]), roof_col, (0, 1, 0))
    return dict(near=m, far=far, eave=eave, ridge=ridge, walk_top=float(walk), garage_door_x=None)


# ------------------------------------------------------------------ footprint_house()
def _prep_ring(poly, maxv=10):
    """Simplified CCW exterior ring (n,2) of a local footprint polygon (<= maxv vertices)."""
    poly = shp_orient(Polygon(poly.exterior), sign=1.0)
    tol = 0.3
    while len(poly.exterior.coords) - 1 > maxv and tol < 5:
        q = poly.simplify(tol, preserve_topology=True)
        if q.geom_type == "Polygon" and q.is_valid and q.area > 0.8 * poly.area:
            poly = shp_orient(Polygon(q.exterior), sign=1.0)
        tol *= 1.6
    if len(poly.exterior.coords) - 1 > maxv + 4:
        poly = shp_orient(poly.minimum_rotated_rectangle, sign=1.0)
    V = np.asarray(poly.exterior.coords, np.float64)[:-1]
    return V, poly


def _edges(V):
    n = len(V)
    E = [(V[i], V[(i + 1) % n]) for i in range(n)]
    Ls = [float(np.hypot(*(b - a))) for a, b in E]
    outs = [np.array([(b - a)[1], -(b - a)[0]]) / max(L, 1e-9) for (a, b), L in zip(E, Ls)]
    return E, Ls, outs


def poly_layout(poly, front, seed=0, garage_ok=True):
    """Opening layout of a footprint house, shared by the suburb planner (driveway, porch) and
    footprint_house(): which edge carries the front door and which (if any) an attached garage door.
    poly: local shapely Polygon; front: (ux, uz) towards the street.
    -> dict(door=(edge, s), garage=(edge, s_centre, width) | None, garage_pt=(x, z) | None)"""
    V, _ = _prep_ring(poly)
    E, Ls, outs = _edges(V)
    fv = np.asarray(front, np.float64)
    fv = fv / max(np.linalg.norm(fv), 1e-9)
    score = [float(o @ fv) for o in outs]
    fwd = [float(((a + b) / 2) @ fv) for a, b in E]
    fronts = [i for i in range(len(E)) if score[i] > 0.55 and Ls[i] >= 2.4]
    if not fronts:
        i = int(np.argmax([s * L for s, L in zip(score, Ls)]))
        fronts = [i]
    area = Polygon(V).area
    r = np.random.default_rng(abs(int(seed)) % (2 ** 31) + 17).random(2)
    garage = None
    if garage_ok and area >= 110:
        cand = [i for i in fronts if 5.2 <= Ls[i] <= 9.8]
        if len(fronts) >= 2 and cand:
            # an attached garage is usually its own front wall section (projecting or set back)
            gi = max(cand, key=lambda i: (fwd[i], Ls[i]))
            w = min(GDOOR_W, Ls[gi] - 0.8)
            garage = (gi, Ls[gi] / 2, w)
        if garage is None:
            li = max(fronts, key=lambda i: Ls[i])
            if Ls[li] >= 13.0:
                end = r[0] < 0.5
                gc = 3.3 if end else Ls[li] - 3.3
                garage = (li, gc, GDOOR_W)
    rest = [i for i in fronts if garage is None or i != garage[0]]
    if rest:
        di = max(rest, key=lambda i: Ls[i] * (1.0 + 0.15 * (fwd[i] < max(fwd) - 0.5)))
        ds = Ls[di] * (0.42 + 0.16 * r[1])
    else:
        di = garage[0]
        gi, gc, gw = garage
        # door in the larger span beside the garage
        left, right = gc - gw / 2, Ls[gi] - (gc + gw / 2)
        ds = (left / 2) if left > right else (gc + gw / 2 + right / 2)
    gpt = None
    if garage is not None:
        a, b = E[garage[0]]
        u = (b - a) / Ls[garage[0]]
        p = a + u * garage[1] + outs[garage[0]] * 0.05
        gpt = (float(p[0]), float(p[1]))
    return dict(door=(di, float(ds)), garage=garage, garage_pt=gpt)


def _max_rect(G, cw, ch):
    """Largest-area all-True axis rectangle in the boolean grid G (ny, nx) with cell sizes cw (nx,)
    and ch (ny,) -> (j0, j1, i0, i1) inclusive cell indices, or None. Brute force (grids are tiny)."""
    ny, nx = G.shape
    S = np.zeros((ny + 1, nx + 1), int)
    S[1:, 1:] = np.cumsum(np.cumsum(G.astype(int), 0), 1)
    cx = np.concatenate([[0], np.cumsum(cw)]); cy = np.concatenate([[0], np.cumsum(ch)])
    best, bestA = None, 0.0
    for j0 in range(ny):
        for j1 in range(j0, ny):
            for i0 in range(nx):
                for i1 in range(i0, nx):
                    cnt = S[j1 + 1, i1 + 1] - S[j0, i1 + 1] - S[j1 + 1, i0] + S[j0, i0]
                    if cnt != (j1 - j0 + 1) * (i1 - i0 + 1):
                        break
                    A = (cx[i1 + 1] - cx[i0]) * (cy[j1 + 1] - cy[j0])
                    if A > bestA:
                        bestA, best = A, (j0, j1, i0, i1)
    return best


def _rect_roofs(spoly, ua, vb, eave, t, ov, kind, roof_col, rise_cap, stripes=0, street=None):
    """Roof for a footprint: decompose it (in its main-axis frame a = p.ua, b = p.vb) into up to three
    axis rectangles (largest first) and give each a gable or hip roof along its own long side, like the
    main block + wings of a real house; wings are lowered under the main ridge and extended into the
    main roof so the valleys form by intersection. Leftover slivers get a flat roof at the eave.
    street: optional dict(front=(fx, fz), n=int, t_g=float, col=rgb, u=float): up to n steep street-facing
    cross gables on the main block's front slope (gable roofs whose ridge runs along the street), only
    over spans where the main block's front wall is an outside wall.
    -> (roof Mesh, ridge y, [gable-end triangles ((p0, p1, p2), out)])"""
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union
    V = np.asarray(spoly.exterior.coords)[:-1]
    A, B = V @ ua, V @ vb

    def merged(vals):
        vals = sorted(vals)
        out = [vals[0]]
        for v in vals[1:]:
            if v - out[-1] > 0.6:
                out.append(v)
            else:
                out[-1] = (out[-1] + v) / 2 if v - out[-1] < 0.3 else out[-1]
        out[0], out[-1] = min(vals), max(vals)
        return np.asarray(out)
    xa, xb = merged(A), merged(B)
    fwd = lambda a, b: (a * ua[0] + b * vb[0], a * ua[1] + b * vb[1])
    ab_poly = Polygon(np.column_stack([A, B]))
    if not ab_poly.is_valid:
        ab_poly = ab_poly.buffer(0)
    ca, cb = (xa[:-1] + xa[1:]) / 2, (xb[:-1] + xb[1:]) / 2
    from shapely import contains_xy
    CA, CB = np.meshgrid(ca, cb)
    G = contains_xy(ab_poly, CA, CB)
    cw, ch = np.diff(xa), np.diff(xb)
    total = ab_poly.area
    rects = []
    left = G.copy()
    for k in range(3):
        r = _max_rect(left, cw, ch)
        if r is None:
            break
        j0, j1, i0, i1 = r
        R = (xa[i0], xa[i1 + 1], xb[j0], xb[j1 + 1])
        area = (R[1] - R[0]) * (R[3] - R[2])
        if area < (12.0 if k == 0 else max(9.0, 0.07 * total)) or min(R[1] - R[0], R[3] - R[2]) < 2.4:
            if k == 0:
                rects.append((A.min(), A.max(), B.min(), B.max()))
            break
        rects.append(R)
        left[j0:j1 + 1, i0:i1 + 1] = False
        if sum((q[1] - q[0]) * (q[3] - q[2]) for q in rects) > 0.95 * total:
            break
    rm = Mesh()
    gables = []
    ridge = eave
    main_rise = None
    tm = t

    def outside(a, b):
        return not ab_poly.buffer(0.05).contains(Point(a, b))
    for k, (ra0, ra1, rb0, rb1) in enumerate(rects):
        Wa, Wb = ra1 - ra0, rb1 - rb0
        along_a = Wa >= Wb
        if street and k > 0 and max(Wa, Wb) < 3.2 * min(Wa, Wb):
            # wings of profile houses (garage-forward bays): ridge towards the street, gable facing it
            fa = street["front"][0] * ua[0] + street["front"][1] * ua[1]
            fb = street["front"][0] * vb[0] + street["front"][1] * vb[1]
            if abs(fa) > 0.75:
                along_a = True
            elif abs(fb) > 0.75:
                along_a = False
        half = (Wb if along_a else Wa) / 2
        tt = min(t, rise_cap / max(half, 0.5))
        if main_rise is not None:
            tt = min(tt, max(main_rise - 0.3, 0.6) / max(half, 0.5))
        rise = half * tt
        if main_rise is None:
            main_rise, tm = rise, tt
        # rect-local frame (x along the ridge, z across): (x, z) -> (a, b)
        if along_a:
            to_ab = lambda x, z: (x, z)
            x0, x1, z0, z1 = ra0, ra1, rb0, rb1
        else:
            to_ab = lambda x, z: (-z, x)          # x = b, z = -a
            x0, x1, z0, z1 = rb0, rb1, -ra1, -ra0
        # ridge ends on the outside wall get a gable / rake; inner ends run into the main roof
        zm = (z0 + z1) / 2
        ends = []
        exts = []
        for xe, sgn in ((x0, -1), (x1, 1)):
            a, b = to_ab(xe + sgn * 0.35, zm)
            ext_out = outside(a, b)
            ends.append(ext_out)
            exts.append(ov if ext_out else (0.0 if k == 0 else rise / max(tm, 0.3) + 0.4))
        m = Mesh()
        if kind == "hip" and k == 0 or (kind == "hip" and all(ends)):
            yr = _roof_hip(m, x0, x1, z0, z1, eave, tt, ov, roof_col * (1.0 if k == 0 else 0.98),
                           stripes=stripes if k == 0 else 0)
        else:
            yr = _roof_gable_x(m, x0 - (0.0 if ends[0] else exts[0]), x1 + (0.0 if ends[1] else exts[1]),
                               z0, z1, eave, tt, ov, ov if ends[0] else 0.0, ov if ends[1] else 0.0,
                               roof_col * (1.0 if k == 0 else 0.98), roof_col, ends=(False, False),
                               stripes=stripes if k == 0 else 0)
            for (xe, ok_, o) in ((x0, ends[0], -1), (x1, ends[1], 1)):
                if ok_ or k == 0:
                    p = [(xe, eave, z0), (xe, eave, z1), (xe, eave + rise, zm)]
                    q = []
                    for (x_, y_, z_) in p:
                        a_, b_ = to_ab(x_, z_)
                        X, Z = fwd(a_, b_)
                        q.append((X, y_, Z))
                    oa, ob = to_ab(o, 0.0)
                    OX, OZ = fwd(oa, ob)
                    gables.append((tuple(q), (OX, 0.0, OZ)))
        if k == 0 and street and street.get("n") and not (kind == "hip") and along_a is not None:
            _street_gables(m, street, to_ab, fwd, outside, x0, x1, z0, z1, eave, tt, ov, roof_col, yr)
        ridge = max(ridge, yr)

        def mp(X, Z, to_ab=to_ab):
            a_, b_ = to_ab(X, Z)
            return fwd(a_, b_)
        _xf_mesh(m, mp)
        rm.extend(m)
    # flat roof over what the blocks miss (diagonal corners, small bays)
    if rects:
        cover = unary_union([sbox(q[0], q[2], q[1], q[3]) for q in rects]).buffer(0.05)
        rest = ab_poly.difference(cover)
        for p in (rest.geoms if hasattr(rest, "geoms") else [rest]):
            if p.geom_type != "Polygon" or p.area < 0.6:
                continue
            for tri in earcut_polygon(p):
                q = [(*fwd(a_, b_),) for a_, b_ in tri]
                _tri(rm, (q[0][0], eave + 0.03, q[0][1]), (q[1][0], eave + 0.03, q[1][1]), (q[2][0], eave + 0.03, q[2][1]),
                     roof_col * 0.95, (0, 1, 0))
    return rm, ridge, gables


def _street_gables(m, street, to_ab, fwd, outside, x0, x1, z0, z1, eave, tt, ov, roof_col, yr):
    """Front cross gables for _rect_roofs' main block (rect-local frame: x along the ridge, z across)."""
    # the street direction in the rect-local frame
    fx, fz = street["front"]
    best = None
    for zs, sgn in ((z0, -1.0), (z1, 1.0)):
        a, b = to_ab(0.0, sgn)
        a0, b0 = to_ab(0.0, 0.0)
        dx, dz = fwd(a - a0, b - b0)
        dot = dx * fx + dz * fz
        if best is None or dot > best[0]:
            best = (dot, zs, sgn)
    dot, zf, sgn = best
    if dot < 0.7:
        return                                    # the ridge does not run along the street
    t_g = max(float(street.get("t_g") or tt), tt)
    L = x1 - x0
    u = float(street.get("u", 0.5))
    big = min(8.4, max(4.0, L * 0.48))
    cands = []
    # the big gable: preferred end first, then shrunk / slid along the front until it sits on an outside wall
    for f in (1.0, 0.8, 0.62):
        b_ = big * f
        for c0 in ((x0 + 0.4, x1 - 0.4 - b_) if u < 0.5 else (x1 - 0.4 - b_, x0 + 0.4)):
            cands.append((c0, c0 + b_, 0))
        cands.append(((x0 + x1 - b_) / 2, (x0 + x1 + b_) / 2, 0))
    cands += [((x0 + x1) / 2 - 1.7, (x0 + x1) / 2 + 1.7, 1),
              (x1 - 0.4 - 3.6, x1 - 0.4, 2) if u < 0.5 else (x0 + 0.4, x0 + 0.4 + 3.6, 2)]
    done = set()
    used = []
    zm = (z0 + z1) / 2
    for ca, cb, grp in cands:
        if len(used) >= int(street["n"]):
            break
        if grp in done:
            continue
        ca, cb = max(ca, x0 + 0.2), min(cb, x1 - 0.2)
        if cb - ca < 2.6 or any(ca < ub + 0.15 and ua_ < cb + 0.15 for ua_, ub in used):
            continue
        if (cb - ca) / 2 * t_g >= (yr - eave) - 0.3:
            continue
        # the front wall must be an outside wall along the whole gable
        ok = True
        for xs in (ca + 0.3, (ca + cb) / 2, cb - 0.3):
            ao, bo = to_ab(xs, zf + sgn * 0.4)
            ai, bi = to_ab(xs, zf - sgn * 0.4)
            if not outside(ao, bo) or outside(ai, bi):
                ok = False
        if not ok:
            continue
        tmp = Mesh()
        # build with the front at -z (z' = sgn * z), then mirror back if the front is the +z side
        _cross_gable(tmp, ca, cb, -abs(zf - zm) + 0.0, eave, tt, ov, roof_col, street["col"], t_g=t_g,
                     vent=street.get("vent") if not used else None)
        if sgn > 0:
            for i, P in enumerate(tmp._P):
                Q = P.copy()
                Q[..., 2] = -Q[..., 2]
                tmp._P[i] = Q[:, [0, 2, 1]]
                tmp._C[i] = tmp._C[i][:, [0, 2, 1]]
        for i, P in enumerate(tmp._P):
            Q = P.copy()
            Q[..., 2] = Q[..., 2] + zm
            tmp._P[i] = Q
        m.extend(tmp)
        used.append((ca, cb))
        done.add(grp)


def _xf_mesh(m, fn):
    """Apply an xz mapping to every vertex of a Mesh built in a helper frame (in place)."""
    for i, P in enumerate(m._P):
        Q = P.copy()
        X, Z = fn(P[..., 0], P[..., 2])
        Q[..., 0], Q[..., 2] = X, Z
        m._P[i] = Q
    return m


def footprint_house(poly, storeys=1, roof="gable", wall=None, roof_col=None, trim=None, window=None, door=None,
                    front=(0.0, -1.0), brick=None, porch=False, style="midwest", seed=0, near_max=None, layout=None,
                    tile=False, spec=None):
    """Any (simplified) OSM footprint as a proper suburban house: walls on the real footprint, a gable or
    hip roof fitted to the footprint's main axis (minimum rotated rectangle) and clipped to the footprint
    plus eave overhang, wall tops following the roof (gable ends, raised walls in L-corners), openings
    from poly_layout(): front door (+ porch), attached garage door, framed windows (two rows on
    2-storey houses), brick lower storey under siding. near <= near_max (90), far 12 (box + hip).
    spec: optional style_profile.sample_house() dict (midwest; see house()): steeper pitch, full brick
    fronts with brick street gables, shutters on the street-side windows, sky glass.
    -> dict(near, far, eave, ridge, walk_top, garage_door_x=None, garage_pt)"""
    style = style if style in STYLES else "midwest"
    spec = spec if (spec is not None and style == "midwest") else None
    E1, E2, W1S, W1H, W2S, W2H, SPY, DH = _dims(spec)
    rng = _rng(seed, style)
    rr = rng.random(8)
    near_max = POLY_NEAR_MAX if near_max is None else int(near_max)
    storeys = 2 if storeys >= 2 else 1
    roof = "hip" if roof == "hip" else "gable"
    wall = np.asarray(wall if wall is not None else MIDWEST_SIDING[0], np.float64)
    roof_col = np.asarray(roof_col if roof_col is not None else MIDWEST_ROOFS[0], np.float64)
    trim = np.asarray(trim if trim is not None else TRIM_WHITE, np.float64)
    window = np.asarray(window if window is not None else WINDOW, np.float64)
    door = np.asarray(door if door is not None else DOOR_COLS[0], np.float64)
    brick = None if brick is None else np.asarray(brick, np.float64)
    if spec is not None:
        window = WINDOW_SKY if spec.get("window") is None else np.asarray(spec["window"], np.float64)
    glass = _glass(window)
    gd_col = GARAGE_DOOR if spec is None or spec.get("garage_door") is None else np.asarray(spec["garage_door"], np.float64)
    gd_col = _apart(gd_col, wall)
    shutter = None if spec is None or spec.get("shutters") is None else np.asarray(spec["shutters"], np.float64)
    full_brick = brick is not None and spec is not None and spec.get("brick_mode") == "full"
    layout = layout or poly_layout(poly, front, seed)
    V, spoly = _prep_ring(poly)
    n = len(V)
    E, Ls, outs = _edges(V)
    eave = E2 if storeys == 2 else E1
    if style == "florida":
        pitch = (20.0 + 4.0 * rr[0]) if roof == "hip" else (22.0 + 5.0 * rr[0])
        ov = 0.55
    else:
        pitch = (30.0 + 7.0 * rr[0]) if roof == "gable" else (26.0 + 5.0 * rr[0])
        ov = 0.4
        if spec is not None and spec.get("pitch_deg"):
            pitch = float(spec["pitch_deg"]) if roof == "gable" else min(float(spec["pitch_deg"]), 34.0)
    t = math.tan(math.radians(pitch))
    # ---- main axis frame (a along the long side of the minimum rotated rectangle, b across)
    mrr = np.asarray(spoly.minimum_rotated_rectangle.exterior.coords)[:4]
    e1, e2 = mrr[1] - mrr[0], mrr[2] - mrr[1]
    ua = e1 if np.hypot(*e1) >= np.hypot(*e2) else e2
    ua = ua / np.linalg.norm(ua)
    vb = np.array([-ua[1], ua[0]])
    A_, B_ = V @ ua, V @ vb
    a0, a1, b0, b1 = A_.min(), A_.max(), B_.min(), B_.max()
    D, W = b1 - b0, a1 - a0
    rise_cap = 3.4 if storeys == 1 else 3.8
    if spec is not None:
        rise_cap = 4.6 if storeys == 1 else 5.6          # steep profile roofs
    roof_cache = {}
    n_street = int(spec.get("front_gables", 0)) if (spec is not None and roof == "gable") else 0
    g_col = (brick if full_brick else wall)
    t_gs = math.tan(math.radians(float(spec.get("gable_pitch_deg") or pitch))) if spec is not None else None

    def roofs(stripes, ng=0):
        if (stripes, ng) not in roof_cache:
            street = dict(front=tuple(front), n=ng, t_g=t_gs, col=g_col, u=float(rr[1]),
                          vent=trim if spec is not None else None) if ng else None
            roof_cache[(stripes, ng)] = _rect_roofs(spoly, ua, vb, eave, t, ov, roof, roof_col, rise_cap, stripes,
                                                    street=street)
        return roof_cache[(stripes, ng)]
    rm, ridge, gables = roofs(5 if tile else 0, n_street)

    fv = np.asarray(front, np.float64)
    fscore = [float(o @ fv) for o in outs]
    di, ds = layout["door"]
    gar = layout["garage"]
    two = storeys == 2
    lo_col = brick if brick is not None else wall
    split2 = (SPY, wall) if (brick is not None and two and not full_brick) else None
    upper_col = wall
    stoop = hexrgb("#BEB8AC")

    # ---- feature state (dropped greedily until the budget fits)
    nwin = {}
    for i in range(n):
        L = Ls[i]
        if fscore[i] > 0.55:
            nwin[i] = int(min(4, max(0, (L - 1.0) // 2.6)))
        elif L >= 4.0:
            nwin[i] = 2 if L >= 10.0 else 1
        else:
            nwin[i] = 0
    st = dict(trim=True, porch=bool(porch), upper=two, side=True, tile=bool(tile), shutters=shutter is not None,
              gables=n_street)

    def edge_cols(i):
        L = Ls[i]
        res = []                                  # reserved [s0, s1]
        cols = []
        if gar is not None and gar[0] == i:
            gi, gc, gw = gar
            g0, g1 = max(0.3, gc - gw / 2), min(L - 0.3, gc + gw / 2)
            ops = [(0.0, GDOOR_H, gd_col)] + ([(GDOOR_H, SPY, trim)] if st["trim"] else [])
            if two and st["upper"] and g1 - g0 > 3.0:
                ops.append((W2S, W2H, glass, (g1 - g0) / 2 - 1.3, (g1 - g0) / 2 + 1.3))
            cols.append((g0, g1, ops))
            res.append((g0 - 0.5, g1 + 0.5))
        if i == di:
            dc = min(max(ds, DOOR_W / 2 + 0.4), L - DOOR_W / 2 - 0.4)
            for r0_, r1_ in res:
                if r0_ < dc + DOOR_W / 2 and dc - DOOR_W / 2 < r1_:
                    dc = r0_ - DOOR_W / 2 - 0.1 if r0_ - DOOR_W / 2 - 0.1 > DOOR_W / 2 + 0.3 else r1_ + DOOR_W / 2 + 0.1
            ops = [(0.0, DH, door)] + ([(DH, SPY, trim)] if st["trim"] and spec is None else [])
            if two and st["upper"] and spec is not None:
                ops += [(DH + 0.18, W2H + 0.25, glass), (W2H + 0.25, W2H + 0.45, trim)]   # 2-storey entry window
            elif two and st["upper"]:
                ops += _win(W2S, W2H, glass, trim, st["trim"])
            cols.append((dc - DOOR_W / 2, dc + DOOR_W / 2, ops))
            res.append((dc - DOOR_W / 2 - 0.5, dc + DOOR_W / 2 + 0.5))
        k = nwin[i] if (fscore[i] > 0.55 or st["side"]) else 0
        if k:
            # free spans between reserved intervals
            res.sort()
            spans, cur = [], 0.4
            for r0_, r1_ in res:
                if r0_ > cur:
                    spans.append((cur, r0_))
                cur = max(cur, r1_)
            if L - 0.4 > cur:
                spans.append((cur, L - 0.4))
            ww = 1.2
            tot = sum(b - a for a, b in spans)
            front_e = fscore[i] > 0.55
            sh_ = shutter if (front_e and st["shutters"]) else None
            ops = _swin(W1S, W1H, glass, trim, st["trim"] and front_e, sh_, ww)
            if two and (st["upper"] or not front_e) and (front_e or L >= 6):
                ops = ops + _swin(W2S, W2H, glass, trim, st["trim"] and front_e, sh_, ww)
            if sh_ is not None:
                ww = ww + 2 * SHUTTER_W
            left = k
            for a_, b_ in sorted(spans, key=lambda sp: -(sp[1] - sp[0])):
                if left <= 0:
                    break
                cnt = max(1, min(left, int(round(k * (b_ - a_) / max(tot, 1e-6)))))
                while cnt and (b_ - a_) / cnt < ww + 0.8:
                    cnt -= 1
                for c0, c1 in _spread(a_, b_, cnt, ww):
                    cols.append((c0, c1, ops))
                left -= cnt
        return cols

    def build():
        nonlocal rm, ridge, gables
        rm, ridge, gables = roofs(5 if st["tile"] else 0, st["gables"])
        m = Mesh()
        for i, ((a, b), o) in enumerate(zip(E, outs)):
            sh = 1.0 if i % 2 == 0 else 0.97
            o3 = (o[0], 0.0, o[1])
            front_e = fscore[i] > 0.55
            col = lo_col if (front_e or brick is not None and not two) else wall
            spl = split2 if front_e else None            # brick fronts: sides and back stay siding
            if spl is not None:
                spl = (spl[0], spl[1] * sh)
            _facade(m, a, b, 0.0, eave, edge_cols(i), col * sh, o3, split=spl)
        fv3 = np.array([fv[0], 0.0, fv[1]])
        for tri_pts, o3 in gables:                    # gable-end triangles of the roof blocks (siding)
            street = full_brick and float(np.dot(np.asarray(o3, np.float64), fv3)) > 0.55 * max(np.linalg.norm(o3), 1e-9)
            _tri(m, *tri_pts, (lo_col if street else upper_col) * 0.95, o3)
        if st["porch"]:
            a, b = E[di]
            L = Ls[di]
            dc = min(max(ds, 1.0), L - 1.0)
            pa, pb = max(0.2, dc - 1.5), min(L - 0.2, dc + 1.5)
            if gar is not None and gar[0] == di:
                g0, g1 = gar[1] - gar[2] / 2 - 0.3, gar[1] + gar[2] / 2 + 0.3
                if dc < gar[1]:
                    pb = min(pb, g0)
                else:
                    pa = max(pa, g1)
            if pb - pa > 1.8:
                ytop = (eave - 0.25) if not two else 3.15
                if spec is not None:
                    _portico(m, a, b, pa + 0.3, pb - 0.3, 1.7, DH + 0.35, t_gs, stoop, roof_col, trim,
                             lo_col if (two and full_brick) else trim)
                else:
                    _porch(m, a, b, pa, pb, 1.7, ytop, stoop, roof_col, trim, posts=2)
        m.extend(rm)
        return m

    near = build()
    drops = []
    others = sorted([i for i in range(n) if fscore[i] <= 0.55 and nwin[i]], key=lambda i: Ls[i])
    for i in others:
        drops.append(("win", i, nwin[i] - 1))
    drops.append(("side", None, False))
    fronts = sorted([i for i in range(n) if fscore[i] > 0.55 and nwin[i] > 2], key=lambda i: Ls[i])
    for i in fronts:
        drops.append(("win", i, 2))
    drops.append(("porch", None, False))
    for i in sorted([i for i in range(n) if fscore[i] > 0.55 and nwin[i] > 1], key=lambda i: Ls[i]):
        drops.append(("win", i, 1))
    drops += [("gables", None, min(n_street, 1)), ("shutters", None, False), ("gables", None, 0), ("tile", None, False),
              ("trim", None, False), ("upper", None, False)]
    for i in sorted([i for i in range(n) if fscore[i] > 0.55 and nwin[i]], key=lambda i: Ls[i]):
        drops.append(("win", i, 0))
    for kind, i, val in drops:
        if len(near) <= near_max:
            break
        if kind == "win":
            if nwin[i] <= val:
                continue
            nwin[i] = val
        else:
            if st[kind] == val:
                continue
            st[kind] = val
        near = build()
    if len(near) > near_max:
        # pathological footprint: fall back to the minimum rotated rectangle
        V, spoly = _prep_ring(spoly.minimum_rotated_rectangle)
        return footprint_house(spoly, storeys, roof, wall, roof_col, trim, window, door, front, brick, False, style,
                               seed, near_max, None, spec=spec)
    roofP, _, _ = rm.arrays()
    from shapely import contains_xy
    walk = _mean_roof(roofP, lambda X, Z: contains_xy(spoly, X, Z), spoly.bounds, eave)
    # ---- far: 12-tri box + hip over the main-axis rectangle (in the a/b frame, mapped back)
    A_, B_ = V @ ua, V @ vb
    a0, a1, b0, b1 = A_.min(), A_.max(), B_.min(), B_.max()
    far = _far_box(a0, a1, b0, b1, eave, max(ridge, eave + 0.5), t, ov, wall * 0.5 + lo_col * 0.5, roof_col, window)
    _xf_mesh(far, lambda A, B: (A * ua[0] + B * vb[0], A * ua[1] + B * vb[1]))
    _texture(near, wall, brick, roof_col, glass, shutter, gd_col, trim, style=style, tile=bool(tile), stoop=stoop)
    return dict(near=near, far=far, roof_mesh=rm, eave=float(eave), ridge=float(ridge), walk_top=float(walk), garage_door_x=None,
                garage_pt=layout["garage_pt"])
