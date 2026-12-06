"""Main Quad arcades (original low-poly model): repeated round-arch bays approximated by piers,
an arch spandrel band and a red tile lean-to roof, running along every side of the Inner Quad
courtyard. Built directly in zone coordinates from the courtyard ring (an inner ring of the OSM
Main Quad building), so it follows the real footprint."""
import math

import numpy as np
from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient

from zone_common import Mesh, hexrgb

STONE = hexrgb("#D9C3A0")
STONE_SHADE = hexrgb("#C9B18C")
ROOF = hexrgb("#B5523B")

DEPTH = 4.2       # arcade depth (wall to pier line)
BAY = 5.0         # target bay width
PIER = 0.9
SPRING = 3.0      # arch springing height
CROWN = 4.3       # arch crown / underside of the band
BAND_TOP = 5.3
ROOF_BACK = 6.6   # where the lean-to roof meets the wall


def courtyard_ring(quad_poly):
    """Largest interior ring of the (oriented) Main Quad polygon -> shapely Polygon (courtyard)."""
    if not quad_poly.interiors:
        return None
    ring = max(quad_poly.interiors, key=lambda r: Polygon(r).area)
    return Polygon(ring)


def build(courtyard: Polygon, ground_y, skip=None, simplify=1.5, outward=False, edge_ok=None):
    """courtyard: polygon of the open court (xz). ground_y(x, z) -> terrain height.
    skip: optional geometry; bays whose centre falls inside are left out (e.g. the church).
    outward=True runs the arcade around the OUTSIDE of a building footprint instead (e.g. the Quad
    front on Memorial Court); edge_ok(mid_x, mid_z, nx, nz) -> bool selects which edges get one."""
    m = Mesh()
    # CCW: court interior on the left; CW for an outward arcade so the left side is outside
    c = orient(courtyard.simplify(simplify), sign=-1.0 if outward else 1.0)
    pts = np.asarray(c.exterior.coords)
    for (ax, az), (bx, bz) in zip(pts[:-1], pts[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L < 2 * BAY:
            continue
        ux, uz = (bx - ax) / L, (bz - az) / L
        nx, nz = -uz, ux                                   # left normal = into the court
        if edge_ok is not None and not edge_ok((ax + bx) / 2, (az + bz) / 2, nx, nz):
            continue
        n_bays = max(1, int(round((L - DEPTH) / BAY)))
        s0 = DEPTH * 0.5
        bay = (L - DEPTH) / n_bays
        for k in range(n_bays):
            s_a, s_b = s0 + k * bay, s0 + (k + 1) * bay
            mid = (s_a + s_b) / 2
            cx, cz = ax + ux * mid + nx * DEPTH, az + uz * mid + nz * DEPTH
            if skip is not None and skip.contains(Point(cx, cz)):
                continue
            y0 = float(ground_y(cx, cz))

            def P(s, d, y):
                return (ax + ux * s + nx * d, y0 + y, az + uz * s + nz * d)

            out = (nx, 0, nz)
            # pier at the start of the bay (the last bay also gets a closing pier)
            for sp in ([s_a, s_b] if k == n_bays - 1 else [s_a]):
                for (d0, d1) in ((DEPTH - PIER, DEPTH),):
                    q = [(sp - PIER / 2, d1), (sp + PIER / 2, d1), (sp + PIER / 2, d0), (sp - PIER / 2, d0)]
                    for i in range(4):
                        (s1, e1), (s2, e2) = q[i], q[(i + 1) % 4]
                        mm = ((s1 + s2) / 2 - sp, (e1 + e2) / 2 - (d0 + d1) / 2)
                        o = (ux * mm[0] + nx * mm[1], 0, uz * mm[0] + nz * mm[1])
                        m.quad(P(s1, e1, 0), P(s2, e2, 0), P(s2, e2, SPRING), P(s1, e1, SPRING), STONE, out=o)
            # spandrel band + arch haunches on the court side
            d = DEPTH
            m.quad(P(s_a, d, CROWN), P(s_b, d, CROWN), P(s_b, d, BAND_TOP), P(s_a, d, BAND_TOP), STONE, out=out)
            h = (s_b - s_a) * 0.36
            m.tri(P(s_a, d, SPRING), P(s_a, d, CROWN), P(s_a + h, d, CROWN), STONE_SHADE, out=out)
            m.tri(P(s_b, d, SPRING), P(s_b - h, d, CROWN), P(s_b, d, CROWN), STONE_SHADE, out=out)
            # band underside (soffit) so the arcade reads from below/inside
            m.quad(P(s_a, d, CROWN), P(s_b, d, CROWN), P(s_b, d - PIER, CROWN), P(s_a, d - PIER, CROWN), STONE_SHADE, out=(0, -1, 0))
            # lean-to tile roof from the band top up to the wall
            m.quad(P(s_a, d + 0.5, BAND_TOP - 0.2), P(s_b, d + 0.5, BAND_TOP - 0.2), P(s_b, 0, ROOF_BACK), P(s_a, 0, ROOF_BACK), ROOF,
                   out=(nx * 0.4, 1, nz * 0.4))
    return m
