"""Extruded OSM buildings: walls with baked lighting, flat or hip-style roofs, collider rings."""
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient as shp_orient
from shapely.ops import split

from zone_common import Mesh, earcut_polygon
from zone_style import PAL

ROOF_PITCH = math.tan(math.radians(27))
BASE_SINK = 0.4          # walls start this far below the lowest terrain point
WALL_FOOT_DARK = 0.82    # fake ambient occlusion at the wall foot


def walls(m, poly, y0, y1, col):
    """Extrude every ring of poly (CCW exterior / CW holes after orient) from y0 to y1."""
    foot = col * WALL_FOOT_DARK
    for ring in [poly.exterior] + list(poly.interiors):
        c = np.asarray(ring.coords)
        if len(c) < 4:
            continue
        a, b = c[:-1], c[1:]
        d = b - a
        L = np.hypot(d[:, 0], d[:, 1])
        keep = L > 0.05
        a, b, d = a[keep], b[keep], d[keep]
        n = len(a)
        if n == 0:
            continue
        P = np.empty((n, 2, 3, 3))
        A0 = np.stack([a[:, 0], np.full(n, y0), a[:, 1]], -1)
        B0 = np.stack([b[:, 0], np.full(n, y0), b[:, 1]], -1)
        A1 = np.stack([a[:, 0], np.full(n, y1), a[:, 1]], -1)
        B1 = np.stack([b[:, 0], np.full(n, y1), b[:, 1]], -1)
        P[:, 0] = np.stack([A0, B0, B1], 1)
        P[:, 1] = np.stack([A0, B1, A1], 1)
        C = np.empty((n, 2, 3, 3))
        C[:, 0] = np.stack([np.broadcast_to(foot, (n, 3)), np.broadcast_to(foot, (n, 3)), np.broadcast_to(col, (n, 3))], 1)
        C[:, 1] = np.stack([np.broadcast_to(foot, (n, 3)), np.broadcast_to(col, (n, 3)), np.broadcast_to(col, (n, 3))], 1)
        out = np.stack([d[:, 1], np.zeros(n), -d[:, 0]], -1)     # right of the edge = outside
        P = P.reshape(-1, 3, 3)
        hint = np.repeat(out, 2, axis=0)
        nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = np.einsum("ij,ij->i", nrm, hint) < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        Cc = C.reshape(-1, 3, 3)
        Cc[bad] = Cc[bad][:, [0, 2, 1]]
        m.add_arrays(P, Cc)


def flat_roof(m, poly, y, col):
    T = earcut_polygon(poly)
    if len(T):
        P = np.stack([T[..., 0], np.full(T.shape[:2], y), T[..., 1]], -1)
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = n[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)


def hip_roof(m, poly, y, col):
    """Hip-style roof by inset: slopes rise from the eaves to an inset ring, flat cap on top.
    Returns the roof's top height."""
    thick = 2.0 * poly.area / max(poly.length, 1e-6)     # ~ narrow width of a wing
    w = min(6.0, 0.48 * thick)
    if w < 1.0:
        flat_roof(m, poly, y, col)
        return y
    inner = poly.buffer(-w, join_style="mitre", mitre_limit=2.5)
    rise = w * ROOF_PITCH
    band = poly.difference(inner) if not inner.is_empty else poly
    bound = poly.boundary
    for p in (band.geoms if hasattr(band, "geoms") else [band]):
        if p.geom_type != "Polygon" or p.area < 0.05:
            continue
        T = earcut_polygon(p)
        if not len(T):
            continue
        d = shapely.distance(bound, shapely.points(T.reshape(-1, 2))).reshape(T.shape[:2])
        Y = y + rise * np.clip(d / w, 0, 1)
        P = np.stack([T[..., 0], Y, T[..., 1]], -1)
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = n[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)
    for p in (inner.geoms if hasattr(inner, "geoms") else [inner]):
        if p.geom_type == "Polygon" and not p.is_empty:
            flat_roof(m, p, y + rise, col * 0.97)
    return y + rise


def building_mesh(poly, base_y, top_y, wall_col, roof_col, roof="flat"):
    """poly: shapely Polygon in xz. Returns Mesh."""
    poly = shp_orient(poly, sign=1.0)
    m = Mesh()
    eave = top_y
    if roof == "hip":
        thick = 2.0 * poly.area / max(poly.length, 1e-6)
        w = min(6.0, 0.48 * thick)
        eave = max(base_y + 3.0, top_y - w * ROOF_PITCH)
    walls(m, poly, base_y, eave, wall_col)
    if roof == "hip":
        hip_roof(m, poly, eave, roof_col)
    else:
        flat_roof(m, poly, eave, roof_col)
    return m


def collider_rings(poly, tol=0.5):
    """Hole-free rings whose union is the solid footprint (holes are cut open by splitting the
    polygon through each hole, so a courtyard stays walkable with simple point-in-ring tests)."""
    todo, done = [poly], []
    guard = 0
    while todo and guard < 200:
        guard += 1
        p = todo.pop()
        if p.is_empty or p.area < 1.0:
            continue
        if not p.interiors:
            done.append(p)
            continue
        hx = p.interiors[0].centroid.x
        minx, miny, maxx, maxy = p.bounds
        cut = LineString([(hx, miny - 1), (hx, maxy + 1)])
        parts = split(p, cut)
        if len(parts.geoms) < 2:
            done.append(Polygon(p.exterior))
            continue
        todo.extend(g for g in parts.geoms if g.geom_type == "Polygon")
    rings = []
    for p in done:
        s = p.simplify(tol, preserve_topology=True)
        c = list(s.exterior.coords)[:-1]
        if len(c) >= 3:
            rings.append([(float(x), float(z)) for x, z in c])
    return rings


# ================================================================ detailed facades
# Facade detail is tessellated INTO the wall plane (window quads share the wall's plane and
# vertices) instead of being overlaid, so nothing z-fights on the PSP's 16-bit depth buffer.
# Detail levels: 2 = individual windows per floor, 1 = continuous window ribbons, 0 = plain
# (plinth + cornice only). build_zone downgrades levels per chunk to hold the triangle cap.
EAVE_OVERHANG = 0.55
FASCIA_H = 0.35


class FacadeStyle:
    def __init__(self, wall, window, trim, plinth=None, floor_h=3.6, win_w=1.3, spacing=3.1,
                 win_h=1.55, first_sill=1.0, cornice=0.45, levels=None, ribbon_rows=99, ribbon_min=2.2):
        self.wall = np.asarray(wall, float)
        self.window = np.asarray(window, float)
        self.trim = np.asarray(trim, float)
        self.plinth = self.wall * 0.74 if plinth is None else np.asarray(plinth, float)
        self.floor_h, self.win_w, self.spacing, self.win_h = floor_h, win_w, spacing, win_h
        self.first_sill, self.cornice, self.levels = first_sill, cornice, levels
        self.ribbon_rows, self.ribbon_min = ribbon_rows, ribbon_min   # level-1 limits (cheap houses)


def _edge_quads(a, b, ground, y0, eave, st, level, Q, Cq):
    """Append the tessellated facade quads of edge a->b. Q: list of (4,2) [s,y] corners in
    the edge frame plus colours; returns nothing (appends to Q/Cq as world quads)."""
    ax, az = a
    bx, bz = b
    L = math.hypot(bx - ax, bz - az)
    if L < 0.05:
        return
    ux, uz = (bx - ax) / L, (bz - az) / L
    plinth_top = min(ground + 0.75, eave - 0.5)
    bands = [(y0, plinth_top, [(0.0, L, st.plinth)])]
    if L < 2.2:          # short jogs: plinth + plain wall only (keeps fussy footprints cheap)
        bands.append((plinth_top, eave, [(0.0, L, st.wall)]))
        level = -1
    top_free = eave - st.cornice
    cur = plinth_top
    if level > 0 and L >= 2.2:
        if st.levels:
            floors = int(st.levels)
        else:
            floors = int(round((top_free - ground) / st.floor_h))
        floors = max(1, min(floors, 20))
        fh = (top_free - ground) / floors if floors else st.floor_h
        wh = min(st.win_h, fh * 0.55)
        # window columns along the edge
        segs = []
        if level >= 2:
            n = int((L - 1.6 + (st.spacing - st.win_w)) // st.spacing)
            if n >= 1:
                pier = st.spacing - st.win_w
                content = n * st.win_w + (n - 1) * pier
                s = (L - content) / 2
                segs.append((0.0, s, st.wall))
                for k in range(n):
                    segs.append((s, s + st.win_w, st.window))
                    s += st.win_w
                    if k < n - 1:
                        segs.append((s, s + pier, st.wall))
                        s += pier
                segs.append((s, L, st.wall))
        elif L >= st.ribbon_min:
            m_ = min(0.9, L * 0.2)
            segs = [(0.0, m_, st.wall), (m_, L - m_, st.window), (L - m_, L, st.wall)]
        if segs:
            for i in range(min(floors, st.ribbon_rows) if level == 1 else floors):
                fb = ground + i * fh
                sill = fb + (st.first_sill if i == 0 else 0.9 * fh / 3.6 + 0.3)
                head = sill + wh
                if head > top_free - 0.15 or sill <= cur + 0.05:
                    continue
                bands.append((cur, sill, [(0.0, L, st.wall)]))
                bands.append((sill, head, segs))
                cur = head
    if level >= 0:
        if top_free > cur + 0.02:
            bands.append((cur, top_free, [(0.0, L, st.wall)]))
            cur = top_free
        bands.append((cur, eave, [(0.0, L, st.trim)]))
    foot = WALL_FOOT_DARK
    for (ya, yb, segs) in bands:
        if yb - ya < 0.01:
            continue
        for (s0, s1, col) in segs:
            if s1 - s0 < 0.01:
                continue
            p0 = (ax + ux * s0, az + uz * s0)
            p1 = (ax + ux * s1, az + uz * s1)
            Q.append(((p0[0], ya, p0[1]), (p1[0], ya, p1[1]), (p1[0], yb, p1[1]), (p0[0], yb, p0[1])))
            if ya == y0:
                Cq.append((col * foot, col * foot, col, col))
            else:
                Cq.append((col, col, col, col))


def facade_walls(m, poly, y0, ground, eave, st, level, edge_level=None):
    """Detailed walls for every ring of an oriented polygon. edge_level(ring_index, a, b) -> level
    optionally overrides the detail level per wall edge (ring 0 = exterior)."""
    Q, Cq = [], []
    for ri, ring in enumerate([poly.exterior] + list(poly.interiors)):
        c = np.asarray(ring.coords)
        for a, b in zip(c[:-1], c[1:]):
            lv = level if edge_level is None else min(level, edge_level(ri, a, b))
            _edge_quads(a, b, ground, y0, eave, st, lv, Q, Cq)
    if not Q:
        return
    Q = np.asarray(Q, float)                       # (n,4,3)
    Cq = np.asarray(Cq, float)                     # (n,4,3)
    P = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])
    C = np.concatenate([Cq[:, [0, 1, 2]], Cq[:, [0, 2, 3]]])
    # outward = right of the edge direction (exterior CCW / holes CW after orient)
    d = Q[:, 1] - Q[:, 0]
    out = np.stack([d[:, 2], np.zeros(len(d)), -d[:, 0]], -1)
    out = np.concatenate([out, out])
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    bad = np.einsum("ij,ij->i", nrm, out) < 0
    P[bad] = P[bad][:, [0, 2, 1]]
    C[bad] = C[bad][:, [0, 2, 1]]
    m.add_arrays(P, C)


def _roof_mean(rm, poly):
    """Area-weighted mean height of roof triangles whose centroid lies inside poly."""
    P, _, _ = rm.arrays()
    if not len(P):
        return None
    cen = P.mean(axis=1)
    ins = shapely.contains_xy(poly, cen[:, 0], cen[:, 2])
    if not ins.any():
        ins[:] = True
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    area = 0.5 * np.abs(n[:, 1])                    # projected (plan) area
    w = area[ins]
    if w.sum() <= 0:
        return float(cen[ins, 1].mean())
    return float((cen[ins, 1] * w).sum() / w.sum())


def detailed_building(poly, base_y, top_y, st, roof_col, roof="flat", level=2, rooftop_box=False, edge_level=None):
    """Facade-detailed building. -> (Mesh, walk_top_y, eave_y).

    walk_top_y (used for collider top_dm) is the eave for flat roofs and the plan-area-weighted
    mean height of the roof surface inside the footprint for hip roofs (a 'walkable average':
    at most ~1.2 m off anywhere on the low 22-27 degree roofs)."""
    poly = shp_orient(poly, sign=1.0)
    m = Mesh()
    ground = base_y + BASE_SINK
    eave = top_y
    if roof == "hip":
        thick = 2.0 * poly.area / max(poly.length, 1e-6)
        w = min(6.0, 0.48 * thick)
        eave = max(base_y + 3.0, top_y - w * ROOF_PITCH)
    facade_walls(m, poly, base_y, ground, eave, st, level, edge_level)
    rm = Mesh()
    walk = eave
    if roof == "hip":
        rp = poly.buffer(EAVE_OVERHANG, join_style="mitre", mitre_limit=2.0)
        ye = eave - EAVE_OVERHANG * ROOF_PITCH
        if rp.geom_type == "Polygon" and rp.is_valid:
            rp = shp_orient(rp, sign=1.0)
            hip_roof(rm, rp, ye, roof_col)
            walls(m, rp, ye - FASCIA_H, ye, st.trim * 0.92)       # fascia board under the eave line
        else:
            hip_roof(rm, poly, eave, roof_col)
        walk = _roof_mean(rm, poly) or eave
    else:
        flat_roof(rm, poly, eave, roof_col)
        if rooftop_box and poly.area > 350:
            rpnt = poly.buffer(-4.0)
            if not rpnt.is_empty:
                c = rpnt.representative_point()
                sz = min(6.0, math.sqrt(poly.area) * 0.18)
                from models.prims import box as _box
                _box(rm, c.x, c.y, sz, sz * 0.7, eave, eave + 1.6, roof_col * 1.12)
    m.extend(rm)
    return m, walk, eave
