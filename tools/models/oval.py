"""The Oval and Palm Drive (original procedural layout): a grass ellipse with the red "S" flower bed,
plus Canary Island date palms lining Palm Drive up to the Oval.

Geometry comes from OSM when present (The Oval lawn, the red flowerbed, Palm Drive centreline,
mapped palm trees); procedural fallbacks keep the landmark if those features are ever edited away."""
import math

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.affinity import rotate, scale, translate

OVAL_LATLON = (37.43000, -122.16942)     # fallback centre of the lawn
PALM_SPACING = 11.0
PALM_OFFSET = 10.5                        # from the Palm Drive centreline


def fallback_ellipse(cx, cz, a=60.0, b=170.0, yaw_deg=-18.0):
    e = scale(Point(0, 0).buffer(1.0, quad_segs=8), a / 2, b / 2)
    return translate(rotate(e, yaw_deg, origin=(0, 0)), cx, cz)


def s_shape(cx, cz, size=10.0, yaw_deg=0.0):
    """A blocky 'S' made of 5 bars, for when the OSM flowerbed is missing."""
    w, t = size * 0.6, size * 0.18
    bars = [(0, -size / 2, w, t), (0, 0, w, t), (0, size / 2, w, t),
            (-w / 2 + t / 2, -size / 4, t, size / 2), (w / 2 - t / 2, size / 4, t, size / 2)]
    from shapely.ops import unary_union
    from shapely.geometry import box
    s = unary_union([box(x - bw / 2, z - bh / 2, x + bw / 2, z + bh / 2) for x, z, bw, bh in bars])
    return translate(rotate(s, yaw_deg, origin=(0, 0)), cx, cz)


def palm_drive_palms(palm_drive: LineString, existing_xz, end_trim=8.0):
    """Fill gaps along both sides of Palm Drive with palms where no mapped tree stands within
    6 m. existing_xz: (n,2) array of mapped tree positions. Returns list of (x, z)."""
    out = []
    ex = np.asarray(existing_xz).reshape(-1, 2)
    L = palm_drive.length
    s = end_trim
    while s < L - end_trim:
        p = palm_drive.interpolate(s)
        q = palm_drive.interpolate(min(L, s + 1.0))
        dx, dz = q.x - p.x, q.y - p.y
        n = math.hypot(dx, dz) or 1.0
        nx, nz = -dz / n, dx / n
        for side in (-1, 1):
            x, z = p.x + nx * PALM_OFFSET * side, p.y + nz * PALM_OFFSET * side
            if len(ex) == 0 or np.min(np.hypot(ex[:, 0] - x, ex[:, 1] - z)) > 6.0:
                out.append((x, z))
        s += PALM_SPACING
    return out
