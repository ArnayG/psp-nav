"""Footprint-based landmark buildings with facade detail (original procedural work).

`footprint_building()` extrudes a real OSM footprint (zone xz metres) and decorates it in vertex
colours only: a darker plinth band, window rows per floor (rectangular, arched or continuous
bands), all tessellated into the wall plane as coplanar cells so nothing overlaps (the PSP has a
16-bit depth buffer; thin overlay quads would z-fight), an optional ground-floor arcade on chosen
edges, a cornice/fascia in a trim colour and a hip roof with an eave overhang, or a flat roof
with a parapet. Everything returns an unbaked zone_common.Mesh in zone coordinates.
"""
import math

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient as shp_orient

from zone_common import Mesh, earcut_polygon, hexrgb

SANDSTONE = hexrgb("#D9C3A0")
SANDSTONE_LIGHT = hexrgb("#E8D9BC")
SANDSTONE_DARK = hexrgb("#B89D76")
TILE = hexrgb("#B4684F")    # weathered terracotta, as zone_style stanford tile_roof
TILE_DARK = hexrgb("#9A4331")
GLASS = hexrgb("#3E4A56")
GLASS_LIGHT = hexrgb("#5C6E80")
OPENING = hexrgb("#2F2A25")
FLAT_ROOF = hexrgb("#9C9890")
CONCRETE = hexrgb("#BDB8AE")

PITCH = math.tan(math.radians(27))
ARCADE_DEPTH = 2.4    # covered walk behind a ground-floor arcade (m)


def _edges(ring):
    c = np.asarray(ring.coords)
    for (ax, az), (bx, bz) in zip(c[:-1], c[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L < 0.05:
            continue
        ux, uz = (bx - ax) / L, (bz - az) / L
        yield (ax, az), (bx, bz), L, (ux, uz), (uz, -ux)     # outward normal = right of a CCW edge


def _wall_quad(m, a, u, n, s0, s1, y0, y1, off, col):
    """Quad in the plane of a wall edge (a, direction u, outward normal n), from arc length s0..s1,
    height y0..y1, offset `off` outward."""
    def P(s, y):
        return (a[0] + u[0] * s + n[0] * off, y, a[1] + u[1] * s + n[1] * off)
    m.quad(P(s0, y0), P(s1, y0), P(s1, y1), P(s0, y1), col, out=(n[0], 0, n[1]))


def _wall_tri(m, a, u, n, p0, p1, p2, off, col):
    def P(s, y):
        return (a[0] + u[0] * s + n[0] * off, y, a[1] + u[1] * s + n[1] * off)
    m.tri(P(*p0), P(*p1), P(*p2), col, out=(n[0], 0, n[1]))


def walls(m, poly, y0, y1, col, foot_dark=0.82):
    for ring in [poly.exterior] + list(poly.interiors):
        for a, b, L, u, n in _edges(ring):
            m.quad((a[0], y0, a[1]), (b[0], y0, b[1]), (b[0], y1, b[1]), (a[0], y1, a[1]),
                   np.array([col * foot_dark, col * foot_dark, col, col]), out=(n[0], 0, n[1]))


def flat_cap(m, poly, y, col):
    T = earcut_polygon(poly)
    if len(T):
        P = np.stack([T[..., 0], np.full(T.shape[:2], y), T[..., 1]], -1)
        nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = nrm[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)


def hip_roof(m, poly, y_edge, col, max_w=6.0):
    """Hip-style roof by inset over `poly` (already including any overhang): rises from y_edge at
    the boundary to a flat cap. Returns the cap height."""
    thick = 2.0 * poly.area / max(poly.length, 1e-6)
    w = min(max_w, 0.48 * thick)
    if w < 1.0:
        flat_cap(m, poly, y_edge, col)
        return y_edge
    inner = poly.buffer(-w, join_style="mitre", mitre_limit=2.5)
    rise = w * PITCH
    band = poly.difference(inner) if not inner.is_empty else poly
    bound = poly.boundary
    for p in getattr(band, "geoms", [band]):
        if p.geom_type != "Polygon" or p.area < 0.05:
            continue
        T = earcut_polygon(p)
        if not len(T):
            continue
        d = shapely.distance(bound, shapely.points(T.reshape(-1, 2))).reshape(T.shape[:2])
        Y = y_edge + rise * np.clip(d / w, 0, 1)
        P = np.stack([T[..., 0], Y, T[..., 1]], -1)
        nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = nrm[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, col)
    for p in getattr(inner, "geoms", [inner]):
        if p.geom_type == "Polygon" and not p.is_empty:
            flat_cap(m, p, y_edge + rise, col * 0.96)
    return y_edge + rise


def _cell_rows(m, a, u, n, L, rows):
    """Coplanar facade cells for one wall edge. rows: list of (y0, y1, spec) bottom-up where spec is
    ('solid', col) | ('win', wall_col, win_col, spans) | ('arch', wall_col, win_col, spans);
    spans = [(s0, s1), ...] sorted window spans along the edge. Cells tile the wall exactly, so
    windows never overlap the wall (no z-fighting on the PSP's 16-bit depth buffer)."""
    for y0, y1, spec in rows:
        if y1 - y0 < 0.02:
            continue
        kind = spec[0]
        if kind == "solid":
            _wall_quad(m, a, u, n, 0.0, L, y0, y1, 0.0, spec[1])
            continue
        wall, win, spans = spec[1], spec[2], spec[3]
        s = 0.0
        for s0, s1 in spans:
            if s0 > s + 0.01:
                _wall_quad(m, a, u, n, s, s0, y0, y1, 0.0, wall)
            if kind == "win" and win is not None:
                _wall_quad(m, a, u, n, s0, s1, y0, y1, 0.0, win)
            if kind == "arch":
                # head through (s0, y0), (c, y1), (s1, y0), the wall spandrels fanned from the two top corners.
                # An open arcade head (win None) is round (ARCH_SEGS steps: its recess soffit follows it); a glazed
                # window head stays the 3-triangle point (GE: round glazed heads cost Green/Cantor ~+800 tris,
                # bench_render core spots over 24 ms, S1 2026-12-11)
                c = (s0 + s1) / 2
                segs = ARCH_SEGS if win is None else 2
                pts = _arch_pts(s0, s1, y0, y1, segs)
                h = segs // 2
                for i in range(h):
                    _wall_tri(m, a, u, n, (s0, y1), pts[i], pts[i + 1], 0.0, wall)
                    _wall_tri(m, a, u, n, (s1, y1), pts[h + i], pts[h + i + 1], 0.0, wall)
                if win is not None:
                    _wall_tri(m, a, u, n, (s0, y0), (s1, y0), (c, y1), 0.0, win)
            s = s1
        if L > s + 0.01:
            _wall_quad(m, a, u, n, s, L, y0, y1, 0.0, wall)


ARCH_SEGS = 4          # segments of a round arch head (even: the crown is a vertex)


def _arch_pts(s0, s1, y0, y1, segs=ARCH_SEGS):
    """Half ellipse from (s0, y0) over the crown (mid, y1) to (s1, y0), as segs + 1 (s, y) points."""
    c, r = (s0 + s1) / 2, (s1 - s0) / 2
    return [(c - r * math.cos(math.pi * i / segs), y0 + (y1 - y0) * math.sin(math.pi * i / segs))
            for i in range(segs + 1)]


def _arcade_recess(m, a, u, n, spans, y_floor, y_spring, y_crown, depth, wall):
    """The inside of a ground-floor arcade cut through the wall plane: a back wall `depth` metres in,
    jambs, a round-headed soffit and a paved floor, all in shade, so the openings read as covered
    walks rather than flat dark panels. Everything sits behind the wall plane, inside the footprint."""
    def P(s, y, off):
        return (a[0] + u[0] * s + n[0] * off, y, a[1] + u[1] * s + n[1] * off)
    back, jamb, soffit, floor = wall * 0.80, wall * 0.90, wall * 0.84, wall * 0.86   # the bake shades them (AO, cover)
    d = -depth
    for s0, s1 in spans:
        c = (s0 + s1) / 2
        m.quad(P(s0, y_floor, d), P(s1, y_floor, d), P(s1, y_crown, d), P(s0, y_crown, d), back, out=(n[0], 0, n[1]))
        for s, sg in ((s0, 1.0), (s1, -1.0)):
            m.quad(P(s, y_floor, 0), P(s, y_floor, d), P(s, y_spring, d), P(s, y_spring, 0), jamb,
                   out=(u[0] * sg, 0, u[1] * sg))
        pts = _arch_pts(s0, s1, y_spring, y_crown)
        for (sa, ya), (sb, yb) in zip(pts[:-1], pts[1:]):
            ms, my = (sa + sb) / 2 - c, (ya + yb) / 2 - y_spring      # soffit faces the arch centre
            ln = math.hypot(ms, my) or 1.0
            m.quad(P(sa, ya, 0), P(sb, yb, 0), P(sb, yb, d), P(sa, ya, d), soffit,
                   out=(-u[0] * ms / ln, -my / ln, -u[1] * ms / ln))
        m.quad(P(s0, y_floor + 0.03, 0), P(s1, y_floor + 0.03, 0), P(s1, y_floor + 0.03, d), P(s0, y_floor + 0.03, d),
               floor, out=(0, 1, 0))


def _spans(L, bay, w, margin=0.6):
    nb = int((L - 2 * margin) // bay)
    if nb < 1:
        return []
    s0 = (L - nb * bay) / 2
    return [(s0 + (k + 0.5) * bay - w / 2, s0 + (k + 0.5) * bay + w / 2) for k in range(nb)]


def footprint_building(poly, base_y, eave_y, wall=SANDSTONE, roof_col=TILE, roof="hip", floors=3,
                       windows="grid", bay=3.4, win_w=1.4, win_col=GLASS, trim=SANDSTONE_LIGHT,
                       plinth=None, overhang=0.7, arcade_edges=(), arcade_h=4.2, ground_y=None,
                       min_edge=3.0):
    """poly: shapely Polygon (holes allowed) in zone xz. base_y: wall foot (below ground), eave_y:
    wall top. windows: 'grid' | 'arch' | 'band' | None. arcade_edges: set of exterior edge indices
    that get a ground-floor arcade of dark arched openings instead of windows.
    -> (Mesh, walk_top_y): walk_top_y is the collider roof height, i.e. the plan-area-weighted mean
    height of the hip roof inside the footprint, or the slab height for a flat roof."""
    poly = shp_orient(poly, sign=1.0)
    m = Mesh()
    g0 = base_y + 0.4                                   # nominal ground level
    fh = (eave_y - g0) / max(1, floors)
    plinth = wall * 0.80 if plinth is None else plinth
    cornice = eave_y - (0.55 if roof == "hip" else 0.0)
    rings = [poly.exterior] + list(poly.interiors)
    for ri, ring in enumerate(rings):
        for ei, (a, b, L, u, n) in enumerate(_edges(ring)):
            rows = []
            arcade = ri == 0 and ei in arcade_edges and L >= 8.0
            if L < min_edge or windows is None:
                rows = [(base_y, g0 + 0.9, ("solid", plinth)), (g0 + 0.9, cornice, ("solid", wall)),
                        (cornice, eave_y, ("solid", trim))]
                _cell_rows(m, a, u, n, L, rows)
                continue
            if windows == "band":
                spans = []
                s = 0.6
                while s + 1.0 < L - 0.6:
                    e = min(L - 0.6, s + 2.4)
                    spans.append((s, e)); s = e + 0.18
            else:
                spans = _spans(L, bay, win_w)
            y = g0 + 0.9
            f_start = 0
            if arcade:
                aspans = _spans(L, bay * 1.25, bay * 0.9, margin=0.8)
                yb = g0 + arcade_h * 0.95
                ya = yb - min(bay * 0.45, arcade_h * 0.35)           # near-semicircular heads
                rows += [(base_y, g0, ("solid", plinth)), (g0, ya, ("win", wall, None, aspans)),
                         (ya, yb, ("arch", wall, None, aspans)), (yb, g0 + arcade_h, ("solid", wall)),
                         (g0 + arcade_h, g0 + arcade_h + 0.45, ("solid", trim))]
                _arcade_recess(m, a, u, n, aspans, g0, ya, yb, ARCADE_DEPTH, wall)
                y = g0 + arcade_h + 0.45
                f_start = max(1, int(math.ceil((arcade_h + 0.45) / fh))) if fh > 0 else floors
            else:
                rows.append((base_y, y, ("solid", plinth)))
            for f in range(f_start, floors):
                fy0, fy1 = g0 + f * fh, g0 + (f + 1) * fh
                y_lo, y_hi = fy0 + 0.28 * fh, fy0 + 0.80 * fh
                y_lo = max(y_lo, y + 0.15)
                top_lim = cornice - 0.15 if f == floors - 1 else fy1 - 0.3
                y_hi = min(y_hi, top_lim)
                if y_hi - y_lo < 0.8 or not spans:
                    continue
                rows.append((y, y_lo, ("solid", wall)))
                if windows == "arch":
                    ya = y_hi - (win_w / 2) * 0.9
                    rows += [(y_lo, ya, ("win", wall, win_col, spans)), (ya, y_hi, ("arch", wall, win_col, spans))]
                else:
                    rows.append((y_lo, y_hi, ("win", wall, win_col, spans)))
                y = y_hi
                if f < floors - 1 and floors >= 2 and windows != "band" and ri == 0:
                    sc = fy1 - 0.12
                    if sc > y + 0.05:
                        rows += [(y, sc, ("solid", wall)), (sc, sc + 0.24, ("solid", trim * 0.97))]
                        y = sc + 0.24
            rows += [(y, cornice, ("solid", wall)), (cornice, eave_y, ("solid", trim))]
            _cell_rows(m, a, u, n, L, rows)
    if roof == "hip":
        big = poly.buffer(overhang, join_style="mitre", mitre_limit=2.5) if overhang > 0 else poly
        big = Polygon(big.exterior) if big.geom_type == "Polygon" else big
        if poly.interiors:                             # keep courtyards open
            big = big.difference(Polygon(poly.exterior).difference(poly).buffer(-overhang, join_style="mitre"))
        y_edge = eave_y - overhang * PITCH
        rm = Mesh()
        for bp in getattr(big, "geoms", [big]):
            if bp.geom_type != "Polygon":
                continue
            bp = shp_orient(bp, sign=1.0)
            hip_roof(rm, bp, y_edge, roof_col)
            for ring in [bp.exterior] + list(bp.interiors):   # fascia board under the eave edge
                for a, b, L, u, n in _edges(ring):
                    _wall_quad(m, a, u, n, 0.0, L, y_edge - 0.35, y_edge + 0.02, 0.0, trim)
        walk = roof_mean(rm, poly, eave_y)
        m.extend(rm)
        return m, walk
    # flat roof with a parapet / cornice
    flat_cap(m, poly, eave_y, roof_col)
    for a, b, L, u, n in _edges(poly.exterior):
        _wall_quad(m, a, u, n, -0.15, L + 0.15, eave_y - 0.4, eave_y + 0.7, 0.15, trim)
        m.quad((a[0] + n[0] * 0.15, eave_y + 0.7, a[1] + n[1] * 0.15), (b[0] + n[0] * 0.15, eave_y + 0.7, b[1] + n[1] * 0.15),
               (b[0] - n[0] * 0.25, eave_y + 0.7, b[1] - n[1] * 0.25), (a[0] - n[0] * 0.25, eave_y + 0.7, a[1] - n[1] * 0.25),
               trim * 0.95, out=(0, 1, 0))
    return m, eave_y


def roof_mean(roof_mesh, poly, default):
    """Walkable roof height: plan-area-weighted mean height of the roof triangles whose centroid
    lies inside the footprint (the eave overhang is excluded)."""
    P, _, _ = roof_mesh.arrays()
    if len(P) == 0:
        return default
    cen = P.mean(axis=1)
    inside = shapely.contains_xy(poly, cen[:, 0], cen[:, 2])
    if not inside.any():
        return default
    Q = P[inside]
    u, v = Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0]
    area = 0.5 * np.abs(u[:, 0] * v[:, 2] - u[:, 2] * v[:, 0])
    if area.sum() <= 0:
        return default
    return float((Q[:, :, 1].mean(axis=1) * area).sum() / area.sum())


def edges_facing(poly, target_xz, min_len=8.0, k=1):
    """Indices of the k longest-ish exterior edges (CCW order, as footprint_building enumerates them)
    whose outward normal points most towards target_xz."""
    poly = shp_orient(poly, sign=1.0)
    c = poly.centroid
    tx, tz = target_xz[0] - c.x, target_xz[1] - c.y
    tl = math.hypot(tx, tz) or 1.0
    scored = []
    for i, (a, b, L, u, n) in enumerate(_edges(poly.exterior)):
        if L >= min_len:
            scored.append(((n[0] * tx + n[1] * tz) / tl * math.sqrt(L), i))
    scored.sort(reverse=True)
    return {i for _, i in scored[:k]}


def edge_info(poly, idx):
    poly = shp_orient(poly, sign=1.0)
    for i, e in enumerate(_edges(poly.exterior)):
        if i == idx:
            return e
    return None
