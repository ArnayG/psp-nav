"""Low-poly primitives for landmark builders (local coords, +y up). All faces wound outward."""
import math

import numpy as np


def box(m, cx, cz, sx, sz, y0, y1, col, top=True, top_col=None, yaw=0.0):
    """Axis-aligned (in the model frame, optionally rotated by yaw radians) box without bottom."""
    hx, hz = sx / 2, sz / 2
    c, s = math.cos(yaw), math.sin(yaw)
    corners = [(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)]
    pts = [(cx + x * c - z * s, cz + x * s + z * c) for x, z in corners]
    ctr = np.array([cx, (y0 + y1) / 2, cz])
    for k in range(4):
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % 4]
        q = [(ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az)]
        mid = np.array([(ax + bx) / 2, (y0 + y1) / 2, (az + bz) / 2])
        m.quad(*q, col, out=mid - ctr)
    if top:
        m.quad(*[(x, y1, z) for x, z in pts], top_col if top_col is not None else col, out=(0, 1, 0))


def ngon(cx, cz, r, n, phase=0.0):
    return [(cx + r * math.cos(phase + 2 * math.pi * k / n), cz + r * math.sin(phase + 2 * math.pi * k / n)) for k in range(n)]


def frustum(m, cx, cz, r0, r1, y0, y1, n, col, phase=None, cap=True, cap_col=None):
    """n-sided frustum from radius r0 at y0 to r1 at y1 (r1=0 -> pyramid)."""
    phase = math.pi / n if phase is None else phase
    lo, hi = ngon(cx, cz, r0, n, phase), ngon(cx, cz, r1, n, phase)
    for k in range(n):
        a0, b0 = lo[k], lo[(k + 1) % n]
        a1, b1 = hi[k], hi[(k + 1) % n]
        mid = ((a0[0] + b0[0]) / 2 - cx, 0.3, (a0[1] + b0[1]) / 2 - cz)
        if r1 <= 1e-6:
            m.tri((a0[0], y0, a0[1]), (b0[0], y0, b0[1]), (cx, y1, cz), col, out=mid)
        else:
            m.quad((a0[0], y0, a0[1]), (b0[0], y0, b0[1]), (b1[0], y1, b1[1]), (a1[0], y1, a1[1]), col, out=mid)
    if cap and r1 > 1e-6:
        cc = cap_col if cap_col is not None else col
        for k in range(1, n - 1):
            m.tri((hi[0][0], y1, hi[0][1]), (hi[k][0], y1, hi[k][1]), (hi[k + 1][0], y1, hi[k + 1][1]), cc, out=(0, 1, 0))


def dome(m, cx, cz, r, y0, h, n, rings, col):
    """Faceted dome: n sides, `rings` latitude bands, apex at y0+h."""
    prof = [(r * math.cos(0.5 * math.pi * t / rings), y0 + h * math.sin(0.5 * math.pi * t / rings)) for t in range(rings + 1)]
    for (ra, ya), (rb, yb) in zip(prof[:-1], prof[1:]):
        frustum(m, cx, cz, ra, rb if rb > 0.05 else 0.0, ya, yb, n, col, cap=False)


def gable(m, x0, x1, z0, z1, y_eave, y_ridge, wall_col, roof_col, ridge_axis="z", gable_ends=True):
    """Gabled roof over the rectangle [x0,x1]x[z0,z1]. ridge_axis: axis the ridge runs along."""
    if ridge_axis == "z":
        xm = (x0 + x1) / 2
        m.quad((x0, y_eave, z0), (x0, y_eave, z1), (xm, y_ridge, z1), (xm, y_ridge, z0), roof_col, out=(-1, 1, 0))
        m.quad((x1, y_eave, z0), (x1, y_eave, z1), (xm, y_ridge, z1), (xm, y_ridge, z0), roof_col, out=(1, 1, 0))
        if gable_ends:
            m.tri((x0, y_eave, z0), (x1, y_eave, z0), (xm, y_ridge, z0), wall_col, out=(0, 0, -1))
            m.tri((x0, y_eave, z1), (x1, y_eave, z1), (xm, y_ridge, z1), wall_col, out=(0, 0, 1))
    else:
        zm = (z0 + z1) / 2
        m.quad((x0, y_eave, z0), (x1, y_eave, z0), (x1, y_ridge, zm), (x0, y_ridge, zm), roof_col, out=(0, 1, -1))
        m.quad((x0, y_eave, z1), (x1, y_eave, z1), (x1, y_ridge, zm), (x0, y_ridge, zm), roof_col, out=(0, 1, 1))
        if gable_ends:
            m.tri((x0, y_eave, z0), (x0, y_eave, z1), (x0, y_ridge, zm), wall_col, out=(-1, 0, 0))
            m.tri((x1, y_eave, z0), (x1, y_eave, z1), (x1, y_ridge, zm), wall_col, out=(1, 0, 0))


def panel_z(m, x0, x1, y0, y1, z, col, facing=-1, arch=0.0):
    """Flat rectangular panel in the plane z=const facing +-z, optionally with a pointed/round
    'arch' triangle on top of height `arch` (used for dark window/door insets)."""
    m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), col, out=(0, 0, facing))
    if arch > 0:
        m.tri((x0, y1, z), (x1, y1, z), ((x0 + x1) / 2, y1 + arch, z), col, out=(0, 0, facing))
