"""Extra suburban props/landmarks missing from models/suburb_props.py (original low-poly models):
streetlight (cobra-head / black post-top lantern), sized Florida lanai, church steeple, water tower.

Templates are zone_common.Mesh in local metres, base at y=0, "front" facing local -z.
instance() rotates by a compass yaw, scales, translates and bakes lighting (like models.props).
Note: the app renders with backface culling OFF, so thin parts can be single (two_sided) quads.

Triangle counts (see tests): streetlight 10 (both variants); lanai() ~50, steeple() 28,
water_tower() 40.
"""
import math

import numpy as np

from zone_common import Mesh, hexrgb, pack_abgr, shade
from models.prims import frustum, ngon

POLE_GREY = hexrgb("#8C9093")
POLE_DARK = hexrgb("#2B2D2F")
LAMP_LENS = hexrgb("#F2EBCF")
LANAI_SCREEN = hexrgb("#BFC4C3")
LANAI_FRAME = hexrgb("#D3D6D5")
STEEPLE_WHITE = hexrgb("#ECEAE3")
STEEPLE_BRICK = hexrgb("#8E4A3A")
LOUVRE = hexrgb("#3A3E42")
SPIRE_ROOF = hexrgb("#4E5257")
TOWER_TANK = hexrgb("#D9DFE2")
TOWER_LEGS = hexrgb("#9AA3A8")


def _q(m, a, b, c, d, col, out, two_sided=False):
    m.quad(a, b, c, d, col, out=out, two_sided=two_sided)


def streetlight(variant=0):
    """variant 0: 7.5 m galvanised pole with a cobra-head arm reaching towards -z (the street):
    pole 6 + arm 2 + head 2 = 10. variant 1: 4.5 m black post-top lantern: post 6 +
    inverted-pyramid glass 3 + cap 1 = 10."""
    m = Mesh()
    if variant % 2 == 0:
        frustum(m, 0, 0, 0.11, 0.06, 0.0, 7.5, 3, POLE_GREY, cap=False)
        # arm: thin vertical two-sided quad from the pole top out to z=-1.9
        _q(m, (0, 7.30, 0), (0, 7.30, -1.9), (0, 7.42, -1.9), (0, 7.45, 0), POLE_GREY, (1, 0, 0), True)
        # cobra head: slightly tilted slab under the arm end, lens towards the ground
        _q(m, (-0.17, 7.30, -1.55), (0.17, 7.30, -1.55), (0.17, 7.36, -2.20), (-0.17, 7.36, -2.20), hexrgb("#9EA3A6"),
           (0, -1, 0), True)
    else:
        frustum(m, 0, 0, 0.10, 0.05, 0.0, 3.85, 3, POLE_DARK, cap=False)
        y0, y1, r = 3.80, 4.40, 0.24
        ring = [(r * math.cos(a), y1, r * math.sin(a)) for a in (math.pi / 6 + k * 2 * math.pi / 3 for k in range(3))]
        for k in range(3):
            a, b = ring[k], ring[(k + 1) % 3]
            m.tri(a, b, (0, y0, 0), LAMP_LENS, out=((a[0] + b[0]) / 2, -0.2, (a[2] + b[2]) / 2), two_sided=True)
        cap = [(1.25 * p[0], y1 + 0.02, 1.25 * p[2]) for p in ring]
        m.tri(cap[0], cap[1], cap[2], POLE_DARK, out=(0, 1, 0), two_sided=True)
    return m


# ---------------------------------------------------------------- size-dependent builders
LANAI_BRONZE = hexrgb("#5E5246")


def lanai(w, d, h=3.2, bronze=False):
    """Florida screened pool enclosure over [-w/2,w/2] x [-d/2,d/2] (put it behind the house, over
    the painted pool; the house wall is at z = -d/2). All two-sided: a 0.45 m kick plate on the three
    open sides (6), a top rail (6), posts every ~2.3 m (2 each) and a hip-shaped cage roof: four hip
    rafters rising 1.3 m to a short ridge beam (10) plus a rafter pair across the middle (4). White or
    dark-bronze aluminium. The screen itself is left open so the pool and the deck read through it.
    ~50 tris."""
    m = Mesh()
    frame = LANAI_BRONZE if bronze else LANAI_FRAME
    plate = frame * (0.85 if bronze else 0.93)
    hx, hz = w / 2, d / 2
    pts = [(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)]
    knee, rail = 0.45, 0.16
    for k in (1, 2, 3):                        # side, back (far from the house), side
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % 4]
        o = ((ax + bx) / 2, 0, (az + bz) / 2)
        _q(m, (ax, 0, az), (bx, 0, bz), (bx, knee, bz), (ax, knee, az), plate, o, True)
        _q(m, (ax, h - rail, az), (bx, h - rail, bz), (bx, h, bz), (ax, h, az), frame, o, True)
        L = math.hypot(bx - ax, bz - az)
        n = max(1, int(round(L / 3.0)))
        pw = 0.07
        for i in range(n + 1 if k == 2 else n):
            t = i / n
            if k != 2 and i == 0:
                continue                        # corner posts come from the back side
            px, pz = ax + (bx - ax) * t, az + (bz - az) * t
            ux, uz = (bx - ax) / L, (bz - az) / L
            _q(m, (px - ux * pw, 0, pz - uz * pw), (px + ux * pw, 0, pz + uz * pw), (px + ux * pw, h, pz + uz * pw),
               (px - ux * pw, h, pz - uz * pw), frame, o, True)
    # cage roof: hip rafters from the four top corners to a ridge along x
    rise = 1.3
    ridge_half = max(0.4, hx - hz * 0.9)
    r0, r1 = (-ridge_half, h + rise, 0.0), (ridge_half, h + rise, 0.0)
    bw = 0.06
    for (cx, cz), r in (((-hx, -hz), r0), ((-hx, hz), r0), ((hx, -hz), r1), ((hx, hz), r1)):
        _q(m, (cx, h, cz - bw), (cx, h, cz + bw), (r[0], r[1], r[2] + bw), (r[0], r[1], r[2] - bw), frame, (0, 1, 0), True)
    _q(m, (r0[0], r0[1], -bw * 1.5), (r1[0], r1[1], -bw * 1.5), (r1[0], r1[1], bw * 1.5), (r0[0], r0[1], bw * 1.5), frame,
       (0, 1, 0), True)
    for sz in (-hz, hz):
        _q(m, (-bw, h, sz), (bw, h, sz), (bw, h + rise, 0.0), (-bw, h + rise, 0.0), frame, (0, 1, 0), True)
    return m


def steeple(base_w=4.0, tower_h=14.0, spire_h=10.0, brick=False):
    """Church bell tower + spire, base at y=0: square shaft (8) + belfry stage whose faces are a
    dark louvred opening under a white band (16) + 4-sided spire with a small eave (4) = 28."""
    m = Mesh()
    wall = STEEPLE_BRICK if brick else STEEPLE_WHITE
    band = STEEPLE_WHITE
    h = base_w / 2
    y_b0 = tower_h * 0.68
    y_b1 = tower_h - min(0.9, tower_h * 0.06)
    pts = [(-h, -h), (h, -h), (h, h), (-h, h)]
    for k in range(4):
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % 4]
        o = ((ax + bx) / 2, 0, (az + bz) / 2)
        sh = 1.0 if k % 2 == 0 else 0.96
        _q(m, (ax, 0, az), (bx, 0, bz), (bx, y_b0, bz), (ax, y_b0, az), wall * sh, o)
        _q(m, (ax, y_b0, az), (bx, y_b0, bz), (bx, y_b1, bz), (ax, y_b1, az), LOUVRE, o)
        _q(m, (ax, y_b1, az), (bx, y_b1, bz), (bx, tower_h, bz), (ax, tower_h, az), band * sh, o)
    e = h + 0.25
    R = [(-e, -e), (e, -e), (e, e), (-e, e)]
    for k in range(4):
        (ax, az), (bx, bz) = R[k], R[(k + 1) % 4]
        m.tri((ax, tower_h, az), (bx, tower_h, bz), (0, tower_h + spire_h, 0), SPIRE_ROOF * (1.0 if k % 2 == 0 else 0.92),
              out=((ax + bx) / 2, 0.3, (az + bz) / 2))
    return m


def water_tower(h=38.0):
    """Municipal water tower, total height h: 4 splayed legs (two-sided quads, 8) + 8-sided tank
    (16) + conical bottom (8) + conical roof (8) = 40. Tank diameter ~0.38 h."""
    m = Mesh()
    R = 0.19 * h
    yt0, yt1 = 0.62 * h, 0.86 * h            # cylindrical part of the tank
    ybot = 0.55 * h                           # bottom cone tip
    # legs: from the ground at radius 0.62R up to the tank's lower rim at 0.8R
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        c, s = math.cos(a), math.sin(a)
        px, pz = -s * 0.35, c * 0.35
        g = (0.75 * R * c, 0, 0.75 * R * s)
        t = (0.82 * R * c, yt0, 0.82 * R * s)
        _q(m, (g[0] - px, 0, g[2] - pz), (g[0] + px, 0, g[2] + pz), (t[0] + px, yt0, t[2] + pz),
           (t[0] - px, yt0, t[2] - pz), TOWER_LEGS, (c, 0, s), True)
    frustum(m, 0, 0, R, R, yt0, yt1, 8, TOWER_TANK, cap=False)
    lo = ngon(0, 0, R, 8, math.pi / 8)
    for k in range(8):
        a, b = lo[k], lo[(k + 1) % 8]
        o = ((a[0] + b[0]) / 2, -0.6, (a[1] + b[1]) / 2)
        m.tri((a[0], yt0, a[1]), (b[0], yt0, b[1]), (0, ybot, 0), TOWER_TANK * 0.9, out=o)
    frustum(m, 0, 0, R * 1.02, 0.0, yt1, h, 8, TOWER_TANK * 0.97, phase=math.pi / 8, cap=False)
    return m


# ---------------------------------------------------------------- instancing
_BUILDERS = {"streetlight": (streetlight, True)}
KINDS = tuple(_BUILDERS)
N_VARIANTS = {"streetlight": 2}
_T = {}


def template(kind, variant=0):
    variant = int(variant) % N_VARIANTS[kind]
    key = (kind, variant)
    if key not in _T:
        fn, takes_variant = _BUILDERS[kind]
        _T[key] = (fn(variant) if takes_variant else fn()).arrays()
    return _T[key]


def bake_arrays(P, C, two, x, y, z, yaw_deg=0.0, scale=(1.0, 1.0, 1.0)):
    sx, sy, sz = scale
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    X, Y, Zl = P[..., 0] * sx, P[..., 1] * sy, P[..., 2] * sz
    Q = np.stack([X * c - Zl * s + x, Y + y, X * s + Zl * c + z], axis=-1)
    sh = np.empty(len(Q))
    if (~two).any():
        sh[~two] = shade(Q[~two])
    if two.any():
        sh[two] = shade(Q[two], two_sided=True)
    return Q, pack_abgr(C * sh[:, None, None])


def instance(kind, x, y, z, yaw_deg=0.0, scale=(1.0, 1.0, 1.0), variant=0):
    """-> (P (n,3,3), abgr (n,3)) for one prop with lighting baked after rotation."""
    P, C, two = template(kind, variant)
    return bake_arrays(P, C, two, x, y, z, yaw_deg, scale)


def place(mesh, x, y, z, yaw_deg=0.0):
    """Bake a size-dependent Mesh (lanai/steeple/water_tower/house) at a position: -> (P, abgr)."""
    P, C, two = mesh.arrays()
    return bake_arrays(P, C, two, x, y, z, yaw_deg)
