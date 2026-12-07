"""Extruded OSM buildings: walls with baked lighting, flat or hip-style roofs, collider rings."""
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient as shp_orient
import shapely.ops
from shapely.ops import split, unary_union

from zone_common import Mesh, earcut_polygon
from zone_style import PAL
from zone_lights import window_overlays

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
    if level == -2:
        p = ((ax, y0, az), (bx, y0, bz), (bx, eave, bz), (ax, eave, az))
        Q.append(p)
        Cq.append((st.wall * WALL_FOOT_DARK, st.wall * WALL_FOOT_DARK, st.wall, st.wall))
        return
    plinth_top = max(y0, min(ground + 0.75, eave - 0.5))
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


def facade_walls(m, poly, y0, ground, eave, st, level, edge_level=None, night=None):
    """Detailed walls for every ring of an oriented polygon. edge_level(ring_index, a, b) -> level
    optionally overrides the detail level per wall edge (ring 0 = exterior)."""
    Q, Cq = [], []
    for ri, ring in enumerate([poly.exterior] + list(poly.interiors)):
        c = np.asarray(ring.coords)
        for a, b in zip(c[:-1], c[1:]):
            lv = level if edge_level is None else min(level, edge_level(ri, a, b))
            _edge_quads(a, b, ground, y0, eave, st, lv, Q, Cq)
    _emit_quads(m, Q, Cq)
    if night is not None:
        window_overlays(night, Q, Cq, st.window, st.spacing, st.win_w)


def _emit_quads(m, Q, Cq):
    """Wall quads (n,4,3) whose outward side is the right of their bottom edge -> triangles."""
    if not len(Q):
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


def _passage_walls(m, poly, passages, y0, ground, eave, st, level, edge_level=None, night=None):
    """Walls of poly with passages cut through the ground floor: the facade runs on the cut outline
    (plain walls inside the passages), and above each opening a wall from the soffit to the eave
    (windows kept) with arch haunches, plus the soffit itself. Returns the cut polygon."""
    from shapely.geometry import Point
    cut = unary_union(passages).intersection(poly)
    rest = poly.difference(cut).buffer(0)
    bnd = poly.boundary
    y_open = min(ground + PASSAGE_OPEN_H, eave - 1.2)

    def lvl(ri, a, b):
        if bnd.distance(Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)) >= 0.1:
            return 0                               # passage side walls: plain
        return level if edge_level is None else edge_level(ri, a, b)
    for part in _poly_parts(rest):
        if part.area > 1.0:
            facade_walls(m, shp_orient(part, sign=1.0), y0, ground, eave, st, level, lvl, night)
    soffit = st.trim * 0.62
    Q, Cq = [], []
    for pp in _poly_parts(cut):
        flat_roof(m, pp, y_open, soffit)           # faces up; flipped below
        P_, C_, T_ = m.arrays()
        n_ = len(earcut_polygon(pp))
        if n_:
            P_[-n_:] = P_[-n_:][:, [0, 2, 1]]       # soffit faces down
        open_edge = bnd.intersection(pp.buffer(0.05))
        for ln in _line_parts(open_edge):
            c = list(ln.coords)
            for a, b in zip(c[:-1], c[1:]):
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 0.3:
                    continue
                ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                if poly.contains(Point(mx + uz * 0.3, mz - ux * 0.3)):   # right side must be outside
                    a, b = b, a
                    ux, uz = -ux, -uz
                q0, c0 = [], []
                _edge_quads(a, b, ground, y0, eave, st, level, q0, c0)
                for qq, cc in zip(q0, c0):
                    ya, yb = max(qq[0][1], y_open), qq[2][1]
                    if yb - ya < 0.02:
                        continue
                    Q.append(((qq[0][0], ya, qq[0][2]), (qq[1][0], ya, qq[1][2]), (qq[2][0], yb, qq[2][2]), (qq[3][0], yb, qq[3][2])))
                    Cq.append((cc[2], cc[2], cc[2], cc[2]))
                # arch haunches in the opening (round-arch hint)
                h = min(1.1, L * 0.3)
                nx, nz = uz, -ux
                for s0, s1 in ((0.0, h), (L, L - h)):
                    p0 = (a[0] + ux * s0, y_open - h * 0.9, a[1] + uz * s0)
                    p1 = (a[0] + ux * s0, y_open, a[1] + uz * s0)
                    p2 = (a[0] + ux * s1, y_open, a[1] + uz * s1)
                    m.tri(p0, p1, p2, st.wall * 0.9, out=(nx, 0, nz))
    _emit_quads(m, Q, Cq)
    if night is not None:
        window_overlays(night, Q, Cq, st.window, st.spacing, st.win_w)
    return rest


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


def detailed_building(poly, base_y, top_y, st, roof_col, roof="flat", level=2, rooftop_box=False, edge_level=None,
                      passages=None, night=None, roof_factory=None, roof_triangles=None):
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
    custom = roof_factory(poly) if roof_factory else None
    if custom is not None:
        eave = custom.eave
    passages = [pp for pp in (passages or []) if pp.intersects(poly)]
    if passages and min(ground + PASSAGE_OPEN_H, eave - 1.2) < ground + 2.6:
        # too low to bridge: the passage is open to the sky, build the pieces on either side
        rest = poly.difference(unary_union(passages)).buffer(0)
        walks = []
        for q in _poly_parts(rest):
            if q.area > 1.0:
                qm, wk, _ = detailed_building(q, base_y, top_y, st, roof_col, roof, level, rooftop_box, edge_level, night=night, roof_factory=roof_factory,
                                                roof_triangles=roof_triangles)
                m.extend(qm)
                walks.append((q.area, wk))
        walk = sum(a * w for a, w in walks) / max(1e-6, sum(a for a, _ in walks)) if walks else eave
        return m, walk, eave
    if passages:
        _passage_walls(m, poly, passages, base_y, ground, eave, st, level, edge_level, night)
    else:
        facade_walls(m, poly, base_y, ground, eave, st, level, edge_level, night)
    rm = Mesh()
    walk = eave
    if custom is not None:
        custom.add(rm, roof_col, st.wall)
        walk = _roof_mean(rm, poly) or eave
    elif roof == "hip":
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
    if roof_triangles is not None:
        roof_triangles.append((rm.arrays()[0], eave))
    m.extend(rm)
    return m, walk, eave


# ================================================================ passages and arcades (walkability)
# OSM maps covered passages and arcades as paths running through building footprints. Without
# cuts every such building is a solid wall in free roam (the Main Quad was a closed box around the
# spawn). plan_openings() turns the paths into:
#   arcades   long paths running inside the footprint parallel to its edge (2-6.5 m in): a strip
#             between the path and that edge is taken out of the solid; the arcade model (piers,
#             spandrels, a lean-to roof) stands in it and only its piers collide;
#   passages  paths crossing the (remaining) footprint from one side to the other, or tagged
#             tunnel=building_passage / covered=yes: a >= 4.5 m wide cut through the colliders; the
#             mesh keeps the upper floors and the roof over the opening (detailed_building passages=).
PATH_HIGHWAYS = {"footway", "cycleway", "path", "pedestrian", "steps", "bridleway", "living_street", "track"}
PASSAGE_W = 4.5          # m, cut width (walk + bike; the Quad arches are about this wide)
PASSAGE_MAX = 60.0       # m, longest untagged crossing treated as a passage
PASSAGE_OPEN_H = 4.2     # m above the ground: soffit of the passage
ARCADE_MIN = 14.0        # m of path inside the footprint before it can be an arcade
ARCADE_DMAX = 6.5        # m, farthest the arcade path may run from the footprint edge
ARCADE_KEEP = 2.5        # m of building kept behind an arcade (thinner wings become open loggias)


def is_passage_way(tags):
    return tags.get("tunnel") == "building_passage" or tags.get("covered") in ("yes", "arcade") \
        or tags.get("location") == "covered"


def walk_path(tags):
    """True for OSM ways that are walkable/bikeable paths at ground level (inputs to the cuts)."""
    hw = tags.get("highway")
    if hw is None:
        return False
    if hw not in PATH_HIGHWAYS and not (is_passage_way(tags) and hw in ("service", "residential", "unclassified")):
        return False
    if tags.get("area") == "yes" or tags.get("indoor") in ("yes", "corridor", "room") or hw == "corridor":
        return False
    lay = tags.get("layer", "0").strip()
    if lay not in ("0", "") and tags.get("tunnel") != "building_passage":
        return False
    lvl = tags.get("level")
    if lvl is not None and not lvl.strip().startswith("0") and tags.get("tunnel") != "building_passage":
        return False
    return True


class PathIndex:
    """Walkable OSM paths in zone xz with a spatial index. ways: zone_osm way dicts; fwd(lat, lon)->(x, z)."""

    def __init__(self, ways, fwd):
        self.lines, self.tags, self.ids = [], [], []
        for w in ways:
            t = w["tags"]
            if len(w["coords"]) < 2 or not walk_path(t):
                continue
            ls = LineString([fwd(la, lo) for la, lo in w["coords"]])
            if ls.length < 0.5:
                continue
            self.lines.append(ls)
            self.tags.append(t)
            self.ids.append(w["id"])
        self.tree = shapely.STRtree(self.lines)

    def with_extra(self, lines, tags=None):
        """A copy with extra (virtual) path lines, e.g. a court's arcade walk OSM doesn't map."""
        o = PathIndex.__new__(PathIndex)
        o.lines = self.lines + list(lines)
        o.tags = self.tags + [dict(tags or {"highway": "footway", "covered": "arcade"}) for _ in lines]
        o.ids = self.ids + [-1] * len(lines)
        o.tree = shapely.STRtree(o.lines)
        return o

    def with_joined_passages(self):
        """Join explicitly mapped passage segments split at intermediate OSM nodes."""
        tagged = [line for line, tags in zip(self.lines, self.tags) if tags.get("tunnel") == "building_passage"]
        if len(tagged) < 2:
            return self
        unique = {geom.normalize().wkb for geom in tagged}
        joined = [ln for ln in _line_parts(shapely.ops.linemerge(tagged)) if ln.normalize().wkb not in unique]
        return self.with_extra(joined, {"highway": "footway", "tunnel": "building_passage"}) if joined else self

    def near(self, geom):
        return [int(i) for i in self.tree.query(geom)]


def _line_parts(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    out = []
    for p in getattr(g, "geoms", []):
        out += _line_parts(p)
    return out


def _poly_parts(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    out = []
    for p in getattr(g, "geoms", []):
        out += _poly_parts(p)
    return out


def _ray_len(poly, q, d, far=40.0):
    """Distance from q along unit direction d to poly's boundary (far if none)."""
    seg = LineString([q, (q[0] + d[0] * far, q[1] + d[1] * far)])
    hit = seg.intersection(poly.boundary)
    if hit.is_empty:
        return far
    return float(min(math.hypot(p.x - q[0], p.y - q[1]) for p in shapely.get_parts(shapely.extract_unique_points(hit))))


def _arcade_strip(p, comp):
    """Arcade strip for a path component inside polygon p, or None. -> (strip Polygon, depth)."""
    L = comp.length
    n = max(4, int(L / 2.0))
    pts = [comp.interpolate(f, normalized=True) for f in np.linspace(0.02, 0.98, n)]
    bnd = p.boundary
    d = np.array([bnd.distance(q) for q in pts])
    near = (d <= ARCADE_DMAX) & (d >= 0.8)
    if near.mean() < 0.7:
        return None
    # side of the line the nearest edge is on (+1 left, -1 right), majority vote
    votes, thick = 0, []
    for q, dq, ok in zip(pts, d, near):
        if not ok:
            continue
        f = comp.project(q)
        a, b = comp.interpolate(max(0.0, f - 0.5)), comp.interpolate(min(L, f + 0.5))
        tx, tz = b.x - a.x, b.y - a.y
        nb = shapely.ops.nearest_points(bnd, q)[0]
        cr = tx * (nb.y - q.y) - tz * (nb.x - q.x)
        votes += 1 if cr > 0 else -1
        vx, vz = q.x - nb.x, q.y - nb.y
        vl = math.hypot(vx, vz)
        if vl > 1e-6:
            thick.append(dq + _ray_len(p, (q.x, q.y), (vx / vl, vz / vl)))
    side = 1.0 if votes >= 0 else -1.0
    dmed = float(np.median(d[near]))
    depth = float(np.clip(dmed + 1.2, 3.5, 5.5))
    tmed = float(np.median(thick)) if thick else 99.0
    if tmed - depth < ARCADE_KEEP:
        depth = tmed + 1.0                      # thin wing: the whole width is an open loggia
    outer = comp.buffer(side * (dmed + 3.0), single_sided=True)
    inner = comp.buffer(-side * max(0.3, depth - dmed), single_sided=True)
    strip = outer.union(inner).intersection(p)
    strip = max(_poly_parts(strip), key=lambda g: g.area, default=None)
    if strip is None or strip.area < 10.0:
        return None
    return strip, depth


def plan_openings(poly, paths, arcades=True, max_len=None, *, connect_passages=False):
    """Passages and arcades for one footprint polygon from the walkable OSM paths (PathIndex).
    -> dict(solid=[Polygon] remaining building parts, strips=[(Polygon, depth)], arcade_segs=[(a, b,
    n, depth)] edge pieces of the arcades with n the unit normal towards the open side,
    passages=[Polygon] cut rectangles (may reach outside solid), n_paths)."""
    out = {"solid": [poly], "strips": [], "arcade_segs": [], "passages": []}
    if paths is None or not paths.lines:
        return out
    idx = paths.near(poly)
    if not idx:
        return out
    shapely.prepare(poly)
    comps = []
    for i in idx:
        ls = paths.lines[i]
        if not poly.intersects(ls):
            continue
        comps.append((i, ls))
    if not comps:
        return out
    strips = []
    if arcades and poly.area > 150:
        for i, ls in comps:
            for comp in _line_parts(ls.intersection(poly)):
                if comp.length >= ARCADE_MIN and paths.tags[i].get("tunnel") != "building_passage":
                    r = _arcade_strip(poly, comp)
                    if r is not None:
                        strips.append(r)
    solid = poly
    if strips:
        cut = unary_union([s for s, _ in strips])
        rest = poly.difference(cut)
        if rest.area < 0.35 * poly.area:          # mostly paths: leave it alone (plaza mapped as a building)
            strips = []
        else:
            solid = rest
            out["strips"] = strips
            for s in _poly_parts(cut):
                dep = max((d for g, d in strips if g.intersection(s).area > 1.0), default=4.5)
                edge = s.boundary.intersection(poly.boundary.buffer(0.05))
                for ln in _line_parts(shapely.ops.linemerge(edge) if edge.geom_type == "MultiLineString" else edge):
                    ln = ln.simplify(0.8)
                    c = list(ln.coords)
                    for a, b in zip(c[:-1], c[1:]):
                        L = math.hypot(b[0] - a[0], b[1] - a[1])
                        if L < 2.5:
                            continue
                        ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                        nx, nz = -uz, ux
                        mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                        if poly.contains(shapely.Point(mx + nx * 0.4, mz + nz * 0.4)):
                            nx, nz = -nx, -nz
                        out["arcade_segs"].append((a, b, (nx, nz), dep))
    # passages: crossings of what's left of the solid
    passages = []
    connectors = []
    solid_parts = [g for g in _poly_parts(solid.buffer(0)) if g.area > 1.0]
    for part in solid_parts:
        bnd = part.boundary
        for i, ls in comps:
            if not part.intersects(ls):
                continue
            tagged = is_passage_way(paths.tags[i])
            ends = [shapely.Point(ls.coords[0]), shapely.Point(ls.coords[-1])]
            for comp in _line_parts(ls.intersection(part)):
                if comp.length < 0.3 or comp.length > (max_len or (90.0 if tagged else PASSAGE_MAX)):
                    continue
                c0, c1 = shapely.Point(comp.coords[0]), shapely.Point(comp.coords[-1])
                internal_ends = [c for c in (c0, c1)
                                 if bnd.distance(c) > 0.6 and any(c.distance(e) < 0.05 for e in ends)]
                if not internal_ends:
                    passages.append(_passage_rect(comp))
                elif connect_passages and paths.tags[i].get("tunnel") == "building_passage":
                    connectors.append((internal_ends, comp))
    # A mapped link between two open corridors can end at junctions inside the building.
    while connectors and passages:
        open_area = unary_union(passages)
        remaining = []
        for endpoints, comp in connectors:
            if all(open_area.covers(p) for p in endpoints):
                passages.append(_passage_rect(comp))
            else:
                remaining.append((endpoints, comp))
        if len(remaining) == len(connectors):
            break
        connectors = remaining
    if passages:
        out["passages"] = passages
    out["solid"] = solid_parts if solid_parts else []
    return out


def _passage_rect(comp, w=PASSAGE_W, ext=1.5):
    c = list(comp.coords)
    (ax, az), (bx, bz) = c[0], c[1]
    L0 = math.hypot(bx - ax, bz - az) or 1.0
    (cx, cz), (dx, dz) = c[-2], c[-1]
    L1 = math.hypot(dx - cx, dz - cz) or 1.0
    pts = [(ax - (bx - ax) / L0 * ext, az - (bz - az) / L0 * ext)] + c + [(dx + (dx - cx) / L1 * ext, dz + (dz - cz) / L1 * ext)]
    return LineString(pts).buffer(w / 2, cap_style="flat", join_style="mitre", mitre_limit=2.0)


def solid_minus_passages(part, passages):
    """Collider polygon(s) of a building part with its passages cut out."""
    if not passages:
        return [part]
    return [g for g in _poly_parts(part.difference(unary_union(passages)).buffer(0)) if g.area > 1.0]
