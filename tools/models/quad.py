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
ROOF = hexrgb("#B4684F")    # weathered terracotta, as zone_style stanford tile_roof

DEPTH = 4.2       # arcade depth (wall to pier line)
BAY = 5.4         # target bay width (S1: 5.0 -> 5.4 pays for the round arches; the windows above follow it)
PIER = 0.9
SPRING = 3.0      # arch springing height
CROWN = 4.3       # arch crown / underside of the band
BAND_TOP = 5.3
ROOF_BACK = 6.6   # where the lean-to roof meets the wall
PAVE = hexrgb("#C9B999")   # the walk's sandstone-buff paving
FLOOR_OUT = 0.25  # the floor's step stands this far out from the pier faces into the court
FLOOR_LIFT = 0.18  # above the highest ground under the walk (ground paint is drawn 0.15 m up)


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


ROOF_UNDER = hexrgb("#8E6B55")      # tile underside / rafters seen from the walkway
POST_TOP = BAND_TOP                  # collider top of a pier (the arcade roof edge)
GROUP_DY = 0.15                      # max ground step (m) inside one merged arcade span


def arcade_runs(segs, ground_y, roof_col=ROOF, stone=STONE, bay=BAY, wall_h=None):
    """Arcades standing INSIDE a building footprint, from zone_buildings.plan_openings arcade_segs:
    (a, b, n, depth) edge pieces of the footprint with n the unit normal to the open side. The piers
    stand on the footprint edge, the lean-to tile roof runs back `depth` metres to the building's
    set-back wall, with a dark underside so the walkway reads as covered.
    -> (Mesh, posts) where posts are collider rings (1.1 m squares around every 0.9 m pier)."""
    m, posts = Mesh(), []
    k_h = 1.0 if wall_h is None else float(np.clip((wall_h - 0.4) / ROOF_BACK, 0.62, 1.0))
    spring, crown, band_top, roof_back = SPRING * k_h, CROWN * k_h, BAND_TOP * k_h, ROOF_BACK * k_h
    shade = stone * (STONE_SHADE / STONE)
    floor_col = stone * (PAVE / STONE)
    for si, ((ax, az), (bx, bz), (nx, nz), depth) in enumerate(segs):
        L = math.hypot(bx - ax, bz - az)
        if L < 2.5:
            continue
        ux, uz = (bx - ax) / L, (bz - az) / L
        n_bays = max(1, int(round(L / bay)))
        bw = L / n_bays
        back = -float(depth)
        ys = [float(ground_y(ax + ux * (k + .5) * bw - nx * PIER / 2, az + uz * (k + .5) * bw - nz * PIER / 2)) for k in range(n_bays)]

        # bays whose ground differs by under GROUP_DY share one band / soffit / roof / underside span per run
        # (PSP budget: 8 of a bay's 18 triangles; S2 2026-12-08, the Inner Quad chunks were ~1.2k over)
        groups, g0 = [], 0
        for k in range(1, n_bays + 1):
            if k == n_bays or abs(ys[k] - ys[g0]) > GROUP_DY:
                groups.append((g0, k))
                g0 = k
        gy = [sum(ys[a:b]) / (b - a) for a, b in groups]
        for gi, (ka, kb) in enumerate(groups):
            yg = gy[gi]

            def G(s, d, y):
                return (ax + ux * s + nx * d, yg + y, az + uz * s + nz * d)
            out = (nx, 0, nz)
            for k in range(ka, kb):
                s_a, s_b = k * bw, (k + 1) * bw
                y0 = ys[k]

                def P(s, d, y):
                    return (ax + ux * s + nx * d, y0 + y, az + uz * s + nz * d)
                # round (semicircular) arch over the clear opening between the pier faces, cut in the court
                # face; the piers rise to the crown so the walk has a flat lintel soffit (the band underside)
                # and no thin spandrel hangs free (walk QA 2026-12-10: the pointed haunch tris read as
                # inverted wedges hanging from the ceiling seen from inside the walk). Same triangle count
                # per bay as the pointed version plus two (PSP budget: the Quad chunks are landmark-bound).
                xa = min(max(s_a, PIER / 2), L - PIER / 2) + PIER / 2
                xb = min(max(s_b, PIER / 2), L - PIER / 2) - PIER / 2
                r = max(0.5, (xb - xa) / 2)
                spr = max(crown - r, 0.5 * crown)                         # spring (above the group ground)
                for sp in ([s_a, s_b] if k == n_bays - 1 else [s_a]):
                    sp_c = min(max(sp, PIER / 2), L - PIER / 2)
                    d0, d1 = -PIER, 0.0
                    q = [(sp_c - PIER / 2, d1), (sp_c + PIER / 2, d1), (sp_c + PIER / 2, d0), (sp_c - PIER / 2, d0)]
                    for i in (0, 1, 3):     # no back face (towards the wall): from the walk the front face's back shows
                        (s1, e1), (s2, e2) = q[i], q[(i + 1) % 4]
                        mm = ((s1 + s2) / 2 - sp_c, (e1 + e2) / 2 - (d0 + d1) / 2)
                        o = (ux * mm[0] + nx * mm[1], 0, uz * mm[0] + nz * mm[1])
                        m.quad(P(s1, e1, -0.3), P(s2, e2, -0.3), P(s2, e2, crown + yg - y0), P(s1, e1, crown + yg - y0), stone, out=o)
                    cq = [(sp_c - 0.55, 0.1), (sp_c + 0.55, 0.1), (sp_c + 0.55, -1.0), (sp_c - 0.55, -1.0)]
                    posts.append([(P(s, e, 0)[0], P(s, e, 0)[2]) for s, e in cq])     # 1.1 m: colliders under 1 m2 are dropped
                xm = (xa + xb) / 2
                arc = [(xm - r * math.cos(math.pi * i / 4), spr + (crown - spr) * math.sin(math.pi * i / 4)) for i in range(5)]
                for corner, pts in (((xa, crown), arc[0:3]), ((xb, crown), arc[2:5])):     # spandrels, fanned
                    for (p1, p2) in zip(pts[:-1], pts[1:]):
                        m.tri(G(corner[0], 0.0, corner[1]), G(p1[0], 0.0, p1[1]), G(p2[0], 0.0, p2[1]), stone, out=out)
            s_a, s_b, d = ka * bw, kb * bw, 0.0
            m.quad(G(s_a, d, crown), G(s_b, d, crown), G(s_b, d, band_top), G(s_a, d, band_top), stone, out=out)
            # the walk's paved floor, one step up from the court: it covers the ground paint under the roof
            # (walk QA 2026-12-10: OSM footway pieces clipped at the pier bases and baked per triangle read as
            # grey shards on the ground between the piers)
            yf = max(float(ground_y(*xz)) for xz in ((G(s, e, 0)[0], G(s, e, 0)[2]) for s in (s_a, (s_a + s_b) / 2, s_b)
                                                     for e in (FLOOR_OUT, back / 2, back))) + FLOOR_LIFT - yg
            yf += 0.035 * (si % 3)    # back-to-back walks (a pier row on each side) overlap: never coplanar
            m.quad(G(s_a, FLOOR_OUT, yf), G(s_a, back, yf), G(s_b, back, yf), G(s_b, FLOOR_OUT, yf), floor_col, out=(0, 1, 0))
            # its riser closes the step: the ground paint and terrain under the floor are culled (build_zone)
            m.quad(G(s_a, FLOOR_OUT, -0.3), G(s_b, FLOOR_OUT, -0.3), G(s_b, FLOOR_OUT, yf), G(s_a, FLOOR_OUT, yf), floor_col * 0.92, out=out)
            # lean-to tile roof from the band up to the set-back wall, and its underside: the walk's ceiling,
            # from the arch crowns on the court face back to the wall (it is the lintel soffit over the piers too)
            m.quad(G(s_a, d + 0.5, band_top - 0.2), G(s_b, d + 0.5, band_top - 0.2), G(s_b, back, roof_back), G(s_a, back, roof_back),
                   roof_col, out=(nx * 0.4, 1, nz * 0.4))
            m.quad(G(s_a, d, crown), G(s_b, d, crown), G(s_b, back, roof_back - 0.35), G(s_a, back, roof_back - 0.35),
                   ROOF_UNDER, out=(nx * 0.3, -1, nz * 0.3))
            # close the wedge between the roof and its underside at the ends of a run and where the
            # next span steps down with the ground (its dark underside showed through the open end)
            for sc, other, sg in ((s_a, gy[gi - 1] if gi else None, -1), (s_b, gy[gi + 1] if gi + 1 < len(groups) else None, 1)):
                if other is None or yg - other > 0.02:
                    m.quad(G(sc, d + 0.5, band_top - 0.2), G(sc, back, roof_back), G(sc, back, roof_back - 0.35), G(sc, d, crown),
                           shade, out=(ux * sg, 0, uz * sg))
    return m, posts


RIM = hexrgb("#CDB48C")
RIM_TOP = hexrgb("#E2D2B2")


def planter_rim(poly, ground_y, h=0.45, w=0.45, segs=14):
    """Low sandstone rim around an Inner Quad planting circle (OSM polygon, any shape: resampled
    to `segs` points on its outline). -> Mesh."""
    m = Mesh()
    ring = poly.exterior
    L = ring.length
    pts = [ring.interpolate(L * k / segs) for k in range(segs)]
    c = poly.centroid
    gy = float(ground_y(c.x, c.y))
    for k in range(segs):
        a, b = pts[k], pts[(k + 1) % segs]
        oa = np.array([a.x - c.x, a.y - c.y]); ob = np.array([b.x - c.x, b.y - c.y])
        ra, rb = np.linalg.norm(oa) or 1.0, np.linalg.norm(ob) or 1.0
        ia, ib = oa * (1 - w / ra), ob * (1 - w / rb)
        A, B = (a.x, a.y), (b.x, b.y)
        Ai, Bi = (c.x + ia[0], c.y + ia[1]), (c.x + ib[0], c.y + ib[1])
        mo = ((oa + ob) / 2)
        m.quad((A[0], gy - 0.2, A[1]), (B[0], gy - 0.2, B[1]), (B[0], gy + h, B[1]), (A[0], gy + h, A[1]), RIM, out=(mo[0], 0, mo[1]))
        m.quad((Ai[0], gy + h, Ai[1]), (Bi[0], gy + h, Bi[1]), (B[0], gy + h, B[1]), (A[0], gy + h, A[1]), RIM_TOP, out=(0, 1, 0))
        # (no inner face: the planting hides it; PSP budget)
    return m, gy + h
