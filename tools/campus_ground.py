"""Campus-specific OSM surfaces and field markings."""
import math

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from campus_buildings import axes
from zone_style import parse_len

PATHS = {"footway", "pedestrian", "path", "cycleway", "track", "bridleway", "steps"}
SURFACES = {
    "asphalt": "campus_asphalt", "concrete": "campus_concrete", "paving_stones": "pavers",
    "sett": "pavers", "cobblestone": "pavers", "brick": "campus_brick", "bricks": "campus_brick",
    "gravel": "campus_gravel", "fine_gravel": "campus_gravel", "compacted": "campus_gravel",
    "grass": "lawn_paint", "ground": "path", "dirt": "path",
}
SURFACE_PALETTE = {
    "campus_asphalt": "#62666A", "campus_concrete": "#C4C0B6",
    "campus_gravel": "#B3A690", "pitch_line": "#F1F0E6", "lawn_paint": "#659748",
    "campus_brick": "#A2664F",        # OSM surface=brick: red brick paving whatever the profile's plaza colour
}


def surface(tags, default):
    return SURFACES.get(tags.get("surface"), default)


def stream_width(tags):
    natural = {"stream": 1.5, "river": 12, "canal": 6, "ditch": 1.2}
    kind = tags.get("waterway")
    if kind not in natural or tags.get("tunnel") not in (None, "no") or tags.get("covered") == "yes" \
            or tags.get("location") == "underground":       # culverts and buried streams: no water paint
        return None
    value = parse_len(tags.get("width"))
    return value if value is not None and 0.4 <= value <= 80 else natural[kind]


def path(tags, key, width):
    if tags.get("highway") in PATHS:
        key = surface(tags, key)
        mapped = parse_len(tags.get("width"))
        if mapped is not None and 0.5 <= mapped <= 15:
            width = mapped
    return key, width


def field_markings(poly, sport):
    if poly.area < 90:
        return []
    axis, _ = axes(poly)
    angle = math.degrees(math.atan2(axis[1], axis[0]))
    c = poly.centroid
    local = affinity.rotate(poly, -angle, origin=c)
    w, s, e, n = local.bounds
    w, e = w + 0.6, e - 0.6
    s, n = s + 0.6, n - 0.6
    if e - w < 5 or n - s < 4:
        return []
    x, z = (w + e) / 2, (s + n) / 2
    data = [LineString([(w, s), (e, s), (e, n), (w, n), (w, s)])]
    if sport == "american_football":
        for q in np.linspace(w, e, 13)[1:-1]:
            data.append(LineString([(q, s), (q, n)]))
    elif sport in ("soccer", "football", "basketball", "tennis", "rugby", "hockey"):
        data.append(LineString([(x, s), (x, n)]))
        if sport in ("soccer", "football", "basketball"):
            data.append(Point(x, z).buffer(min(9.15 if sport != "basketball" else 1.8, (n - s) * 0.19), quad_segs=8).boundary)
        if sport in ("soccer", "football"):
            depth = min(16.5, (e - w) * 0.18)
            half = min(20.16, (n - s) * 0.32)
            for side, direction in ((w, 1), (e, -1)):
                data.append(LineString([(side, z - half), (side + direction * depth, z - half),
                                        (side + direction * depth, z + half), (side, z + half)]))
        if sport == "tennis":
            for q in (x - (e - w) * 0.25, x + (e - w) * 0.25):
                data.append(LineString([(q, s + 0.8), (q, n - 0.8)]))
            data.append(LineString([(w, s + 0.8), (e, s + 0.8)]))
            data.append(LineString([(w, n - 0.8), (e, n - 0.8)]))
    return [affinity.rotate(unary_union(data).buffer(0.07, cap_style="flat", join_style="mitre"),
                            angle, origin=c).intersection(poly)]


# ------------------------------------------------------------------ street-level detail (lamps, hedges, kerbs)
# Campus-style lamp posts: the first six triangles are the post, the next six the lantern lens
# (zone_lights.lamp_overlay reads P[6:12] for the night glow), then the cap.
LAMP_STYLES = {        # post colour, lens colour, post height, lantern (r0, r1, height), cap height
    "gothic": ("#2E2B28", "#F2E6C2", 3.6, (0.13, 0.24, 0.5), 0.28),
    "georgian": ("#1F2221", "#F6EED0", 3.9, (0.12, 0.26, 0.55), 0.24),
    "beaux_arts": ("#2A2E2C", "#F7F1DC", 4.3, (0.20, 0.20, 0.42), 0.20),
    "modern": ("#7C8084", "#ECEEEA", 5.4, (0.24, 0.24, 0.12), 0.10),
    "brutalist": ("#6E6F6E", "#ECEEEA", 4.8, (0.26, 0.26, 0.14), 0.10),
}
LAMP_SPACING = 28.0
HEDGE_SEG = 8.0
KERB_H, KERB_W = 0.14, 0.3
_LAMPS = {}


def lamp_template(cls):
    from models.prims import frustum
    from zone_common import Mesh, hexrgb
    cls = cls if cls in LAMP_STYLES else "georgian"
    if cls not in _LAMPS:
        post, lens, h, (r0, r1, lh), cap = LAMP_STYLES[cls]
        m = Mesh()
        frustum(m, 0, 0, 0.09, 0.06, 0.0, h, 3, hexrgb(post), cap=False)
        frustum(m, 0, 0, r0, r1, h - 0.05, h - 0.05 + lh, 3, hexrgb(lens), cap=False)
        frustum(m, 0, 0, r1 + 0.05, 0.0, h - 0.05 + lh, h - 0.05 + lh + cap, 3, hexrgb(post))
        _LAMPS[cls] = m.arrays()
    return _LAMPS[cls]


def lamp_instance(cls, x, y, z):
    from zone_common import pack_abgr, shade
    P, C, _ = lamp_template(cls)
    Q = P + np.array([x, y, z])
    return Q, pack_abgr(C * shade(Q)[:, None, None])


def restyle_lamps(chunks, cls):
    """Swap the generic lamp props (OSM street lamps) for the campus style, keeping position and night glow."""
    from zone_lights import lamp_overlay
    n = 0
    for cd in chunks.values():
        for i, (P, C, prio) in enumerate(cd.props):
            if id(P) not in cd.prop_lights or len(P) < 12:
                continue
            x, z = P[:6, :, 0].mean(), P[:6, :, 2].mean()
            Q, Cq = lamp_instance(cls, x, float(P[..., 1].min()), z)
            del cd.prop_lights[id(P)]
            cd.props[i] = (Q, Cq, prio)
            cd.prop_lights[id(Q)] = lamp_overlay(Q[6:12])
            n += 1
    return n


def street_detail(chunks, Z, T, ways, nodes, free, campus_xy, road_u, cls, add, hot=lambda x, z: False):
    """Procedural campus furniture for university zones: campus-style lamps along footways (where OSM maps none
    within 14 m), low box hedges along walks beside lawns at the busy core, and raised kerbs on road edges inside
    the campus. add(chunks, Z, x, z, P, C, prio, lamp=) is zone_props._add. -> counts"""
    import shapely
    from models import props
    from zone_common import Mesh, hexrgb
    cnt = {"lamp": 0, "hedge": 0, "kerb": 0}
    y_at = lambda x, z: float(T.y_at(x, z))
    lamps = []
    for n in nodes:
        if n["tags"].get("highway") == "street_lamp":
            x, z = Z.proj.fwd(n["lat"], n["lon"])
            lamps.append(Point(float(x), float(z)))
    lamp_tree = shapely.STRtree(lamps) if lamps else None
    rng = np.random.default_rng(7)
    for w in ways:
        t = w["tags"]
        if t.get("highway") not in ("footway", "pedestrian", "path", "cycleway") or len(w["coords"]) < 2:
            continue
        if t.get("indoor") not in (None, "no") or t.get("tunnel") not in (None, "no") or t.get("covered") not in (None, "no"):
            continue
        ln = LineString([Z.proj.fwd(la, lo) for la, lo in w["coords"]])
        L = ln.length
        if L < 10:
            continue
        mid = ln.interpolate(0.5, normalized=True)
        if not campus_xy(np.array([mid.x]), np.array([mid.y]))[0]:
            continue
        width = 5.0 if t["highway"] == "pedestrian" else 2.4
        busy = hot(mid.x, mid.y)
        if not busy:
            continue
        for k, s in enumerate(np.arange(LAMP_SPACING * 0.5, L - 2.0, LAMP_SPACING)):
            p, q = ln.interpolate(s), ln.interpolate(min(L, s + 0.8))
            dx, dz = q.x - p.x, q.y - p.y
            nrm = math.hypot(dx, dz)
            if nrm < 1e-6:
                continue
            ux, uz = dx / nrm, dz / nrm
            side = 1 if (k + w["id"]) % 2 else -1
            off = width / 2 + 0.7
            x, z = p.x - uz * off * side, p.y + ux * off * side
            if free(np.array([x]), np.array([z]), margin_bld=False)[0] and (
                    lamp_tree is None or not len(lamp_tree.query(Point(x, z), predicate="dwithin", distance=14.0))):
                P, C = lamp_instance(cls, x, y_at(x, z), z)
                if add(chunks, Z, x, z, P, C, 1, lamp=True):
                    cnt["lamp"] += 1
            # low hedges flanking walks at the busy core (quads): both sides where the ground is free
            if busy and rng.random() < 0.45 and s + HEDGE_SEG < L - 2.0:
                e = ln.interpolate(s + HEDGE_SEG)
                for hs in (-1, 1):
                    hoff = width / 2 + 0.55
                    x0, z0 = p.x - uz * hoff * hs + ux * 1.2, p.y + ux * hoff * hs + uz * 1.2
                    x1, z1 = e.x - uz * hoff * hs - ux * 1.2, e.y + ux * hoff * hs - uz * 1.2
                    xm, zm = (x0 + x1) / 2, (z0 + z1) / 2
                    if free(np.array([x0, xm, x1]), np.array([z0, zm, z1]), margin_bld=True).all():
                        P, C = props.hedge(x0, z0, x1, z1, min(y_at(x0, z0), y_at(x1, z1)), height=0.62, width=0.55)
                        if add(chunks, Z, xm, zm, P, C, 1):
                            cnt["hedge"] += 1
    # raised kerbs along road edges inside the campus
    if road_u is not None and not road_u.is_empty:
        kerb_col = hexrgb("#BDB8AD")
        polys = getattr(road_u, "geoms", [road_u])
        for poly in polys:
            if poly.geom_type != "Polygon":
                continue
            for ring in [poly.exterior, *poly.interiors]:
                line = ring.simplify(0.4)
                c = np.asarray(line.coords)
                for a, b in zip(c[:-1], c[1:]):
                    L = math.dist(a, b)
                    if L < 1.0:
                        continue
                    ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                    nx, nz = uz, -ux
                    mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                    if not (campus_xy(np.array([mx]), np.array([mz]))[0] and hot(mx, mz)):
                        continue
                    if poly.contains(Point(mx + nx * 0.3, mz + nz * 0.3)):
                        nx, nz = -nx, -nz                       # n points away from the road
                    n_seg = max(1, int(L // 12.0))
                    for j in range(n_seg):
                        s0, s1 = L * j / n_seg, L * (j + 1) / n_seg
                        p0 = (a[0] + ux * s0, a[1] + uz * s0)
                        p1 = (a[0] + ux * s1, a[1] + uz * s1)
                        y0, y1 = y_at(*p0), y_at(*p1)
                        lo0, lo1 = y0 + 0.06, y1 + 0.06
                        hi0, hi1 = y0 + 0.15 + KERB_H, y1 + 0.15 + KERB_H
                        m = Mesh()
                        m.quad((p0[0], lo0, p0[1]), (p1[0], lo1, p1[1]), (p1[0], hi1, p1[1]), (p0[0], hi0, p0[1]),
                               kerb_col, out=(-nx, 0, -nz))
                        q0 = (p0[0] + nx * KERB_W, p0[1] + nz * KERB_W)
                        q1 = (p1[0] + nx * KERB_W, p1[1] + nz * KERB_W)
                        m.quad((p0[0], hi0, p0[1]), (p1[0], hi1, p1[1]), (q1[0], hi1, q1[1]), (q0[0], hi0, q0[1]),
                               kerb_col * 1.06, out=(0, 1, 0))
                        P, C = m.bake()
                        xm, zm = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
                        if add(chunks, Z, xm, zm, P.reshape(-1, 3, 3), C.reshape(-1, 3), 1):
                            cnt["kerb"] += 1
    return cnt
