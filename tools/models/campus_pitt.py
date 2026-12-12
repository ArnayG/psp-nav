"""University of Pittsburgh landmark models (`type: model` in tools/campuses/pitt.yaml).

Our own low-poly geometry from public facts, OSM, USGS 3DEP LiDAR and Commons photos (reference only).
  cathedral  The Cathedral of Learning (Charles Klauder, 1926-37): 42 storeys and 163 m of Indiana limestone
             Late Gothic Revival. The tower climbs in setbacks from a four-storey base: the entrance block on the
             Fifth Avenue front, wings stepping up either side, the shaft and its crown of tracery and clustered
             pinnacles. Each stage is the union of the OSM building:parts at least that tall (`parts`: [height,
             ring of [east, north] m from the footprint centroid], mapped from the city's public massing data),
             so the setbacks stand exactly where the real ones do. On every stage: unbroken pale piers between
             dark window strips (the tower's vertical lines), a tall traceried window at the top of each broad
             face, a parapet and corner pinnacles; the crown's clustered pinnacles; the pointed entrance portal.
  heinz      Heinz Memorial Chapel (1933-38): French Gothic in limestone, a steep slate nave and transepts on a
             cross plan, buttresses with pinnacles between the tall lancet windows, the great transept windows,
             the deep pointed portal and its rose-traceried window on the front, and the slender flèche over the
             crossing.
"""
import math

from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from models import prims
from models.campus_kit import GLASS, WINDOW_GLOW, Frame, col, footprint_windows, glow_from, night
from zone_common import Mesh, earcut_polygon, hexrgb

DARK = hexrgb("#3E4347")
DOOR = hexrgb("#7A2E2A")          # Heinz Chapel's red doors (Commons photos)


def _rings(poly, parts):
    """`parts` ([height, [[east, north], ...]]) -> [(height, zone-coords Polygon)] about the footprint centroid."""
    c = poly.centroid
    out = []
    for h, ring in parts:
        p = Polygon([(c.x + float(e), c.y - float(n)) for e, n in ring]).buffer(0)
        if not p.is_empty:
            out.append((float(h), p))
    return out


def _edges(p):
    """Exterior edges of a polygon (or each part of a multipolygon) with their outward unit normals."""
    for g in getattr(p, "geoms", [p]):
        pts = list(orient(g, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L > 0.3:
                yield (ax, az), (bx, bz), L, ((bz - az) / L, -(bx - ax) / L)


def _corners(p):
    """Convex corners of a polygon's exterior (zone coords): where a stage's pinnacles stand."""
    for g in getattr(p, "geoms", [p]):
        pts = list(orient(g, sign=1.0).exterior.coords)[:-1]
        n = len(pts)
        for i in range(n):
            (ax, az), (bx, bz), (cx, cz) = pts[i - 1], pts[i], pts[(i + 1) % n]
            cross = (bx - ax) * (cz - bz) - (bz - az) * (cx - bx)
            la, lb = math.hypot(bx - ax, bz - az), math.hypot(cx - bx, cz - bz)
            if cross < 0 and la > 1.5 and lb > 1.5:     # orient(sign=1) in x-east/z-south turns convex corners < 0
                yield bx, bz


def _stage(m, p, y0, y1, stone, pier, glass, top_col, bay=3.6, window=True, tracery=True, pinnacles=True):
    """One setback stage of the tower: walls of polygon p from y0 to y1 (absolute y), pale piers and dark window
    strips, a traceried window at the head of each broad face, a coping band, its roof terrace and pinnacles."""
    h = y1 - y0
    for (ax, az), (bx, bz), L, (nx, nz) in _edges(p):
        ux, uz = (bx - ax) / L, (bz - az) / L
        m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), stone, out=(nx, 0, nz))
        if not window or L < 2.5 or h < 4.0:
            continue
        n = max(1, int(round(L / bay)))
        w = L / n
        head = 0.0
        if tracery and L >= 12.0 and h >= 14.0:     # the tall pointed window that heads each broad face
            head = min(h * 0.32, 16.0)
            tw = min(L * 0.36, 7.5)
            mx, mz = (ax + bx) / 2 + nx * 0.14, (az + bz) / 2 + nz * 0.14
            ya, yb = y1 - 2.2 - head, y1 - 2.2 - tw * 0.55
            for k, (ww, cc, d) in enumerate(((tw / 2 + 0.6, pier, 0.0), (tw / 2, glass, 0.03))):
                o0 = (mx - ux * ww + nx * d, ya, mz - uz * ww + nz * d)
                o1 = (mx + ux * ww + nx * d, ya, mz + uz * ww + nz * d)
                o2 = (mx + ux * ww + nx * d, yb, mz + uz * ww + nz * d)
                o3 = (mx - ux * ww + nx * d, yb, mz - uz * ww + nz * d)
                m.quad(o0, o1, o2, o3, cc, out=(nx, 0, nz))
                m.tri(o3, o2, (mx + nx * d, yb + ww * 1.1, mz + nz * d), cc, out=(nx, 0, nz))
            for s in (-1, 0, 1):                  # stone mullions up the great window
                sx, sz = mx + ux * s * tw / 4 + nx * 0.06, mz + uz * s * tw / 4 + nz * 0.06
                m.quad((sx - ux * 0.18, ya, sz - uz * 0.18), (sx + ux * 0.18, ya, sz + uz * 0.18),
                       (sx + ux * 0.18, yb, sz + uz * 0.18), (sx - ux * 0.18, yb, sz - uz * 0.18), pier,
                       out=(nx, 0, nz))
        for i in range(n):
            t0, t1 = i * w, (i + 1) * w
            # a pale pier strip at the start of each bay (proud: it catches the light), a dark window strip
            # down the middle of the bay, both unbroken from the stage's foot to its head
            pa, pb = t0 + 0.05, t0 + min(0.9, w * 0.28)
            q = [(ax + ux * t + nx * 0.12, az + uz * t + nz * 0.12) for t in (pa, pb)]
            m.quad((q[0][0], y0, q[0][1]), (q[1][0], y0, q[1][1]), (q[1][0], y1 - 0.6, q[1][1]),
                   (q[0][0], y1 - 0.6, q[0][1]), pier, out=(nx, 0, nz))
            mid = (t0 + t1) / 2 + min(0.45, w * 0.14)
            ww = min(1.25, w * 0.3)
            far_face = head and abs(mid - L / 2) < min(L * 0.36, 7.5) / 2 + 0.8
            ytop = (y1 - 2.4 - head) if far_face else y1 - 2.0
            if ytop - (y0 + 1.2) < 2.0:
                continue
            q = [(ax + ux * t + nx * 0.07, az + uz * t + nz * 0.07) for t in (mid - ww / 2, mid + ww / 2)]
            m.quad((q[0][0], y0 + 1.2, q[0][1]), (q[1][0], y0 + 1.2, q[1][1]), (q[1][0], ytop, q[1][1]),
                   (q[0][0], ytop, q[0][1]), glass, out=(nx, 0, nz))
    # the coping band and the terrace on top of the stage
    for (ax, az), (bx, bz), L, (nx, nz) in _edges(p):
        a = (ax + nx * 0.3, az + nz * 0.3)
        b = (bx + nx * 0.3, bz + nz * 0.3)
        m.quad((a[0], y1 - 0.7, a[1]), (b[0], y1 - 0.7, b[1]), (b[0], y1 + 0.5, b[1]), (a[0], y1 + 0.5, a[1]),
               pier * 1.03, out=(nx, 0, nz))
    for t in earcut_polygon(p if p.geom_type == "Polygon" else max(p.geoms, key=lambda g: g.area)):
        m.tri(*[(x, y1 + 0.02, z) for x, z in t], top_col, out=(0, 1, 0))
    if pinnacles:
        for x, z in _corners(p):
            prims.box(m, x, z, 1.3, 1.3, y1 - 2.5, y1 + 1.4, pier, top=False)
            prims.frustum(m, x, z, 0.85, 0.0, y1 + 1.4, y1 + 4.2, 4, pier * 1.04, phase=math.pi / 4, cap=False)


def cathedral(poly, ground, body_top, params, stone, roof):
    lime = col(params, "wall_colour", "#C9C2B2")
    pier = col(params, "pier_colour", "#D8D2C4")
    glass = col(params, "window_colour", "#4A5056")
    terrace = col(params, "terrace_colour", "#8E8C86")
    parts = _rings(poly, params.get("parts", []))
    crown = float(params.get("crown_parapet_m", 155.0))     # the crown's parapet line; pinnacles reach `top`
    levels = sorted({h for h, _ in parts})
    m = Mesh()
    y_prev = body_top - ground
    top = levels[-1] if levels else y_prev
    for k, lv in enumerate(levels):
        shape = unary_union([p for h, p in parts if h >= lv]).buffer(0.05, join_style=2).buffer(-0.05, join_style=2)
        if shape.is_empty:
            continue
        y1 = min(lv, crown) if lv == top else lv
        short = y1 - y_prev < 6.0
        _stage(m, shape, ground + y_prev, ground + y1, lime, pier, glass, terrace, window=not short,
               tracery=not short, pinnacles=lv != top)
        y_prev = y1
    # the crown: clustered pinnacles at the corners and mid-faces of the shaft over its pierced parapet
    core = unary_union([p for h, p in parts if h >= top])
    if not core.is_empty:
        yc = ground + y_prev
        for x, z in _corners(core):
            for dx, dz, r, hh in ((0, 0, 1.5, top - y_prev + 0.0), (1.4, 0, 0.8, (top - y_prev) * 0.7),
                                  (0, 1.4, 0.8, (top - y_prev) * 0.7), (-1.4, 0, 0.8, (top - y_prev) * 0.7),
                                  (0, -1.4, 0.8, (top - y_prev) * 0.7)):
                px, pz = x + dx, z + dz
                if not core.buffer(0.6).contains(Polygon([(px - .1, pz - .1), (px + .1, pz - .1),
                                                          (px + .1, pz + .1), (px - .1, pz + .1)])):
                    continue
                prims.frustum(m, px, pz, r, r * 0.8, yc - 6.0, yc + hh * 0.55, 8 if r > 1 else 4, pier,
                              cap=False)
                prims.frustum(m, px, pz, r * 0.85, 0.0, yc + hh * 0.55, yc + hh, 8 if r > 1 else 4, pier * 1.05,
                              cap=False)
        for (ax, az), (bx, bz), L, (nx, nz) in _edges(core):
            if L < 8.0:
                continue
            mx, mz = (ax + bx) / 2, (az + bz) / 2
            prims.frustum(m, mx, mz, 0.7, 0.0, yc + 0.5, yc + (top - y_prev) * 0.45, 4, pier * 1.05,
                          phase=math.pi / 4, cap=False)
        prims.frustum(m, core.centroid.x, core.centroid.y, 0.25, 0.12, yc, ground + top + 4.0, 4, DARK, cap=False)
    # the entrance portal on the front (front_deg: the Fifth Avenue face of the entrance block)
    f = Frame(poly, dict(params, snap_front=params.get("snap_front", True)))
    pm = Mesh()
    ex, ez = params.get("portal_at_m", (0.0, 0.0))
    c = poly.centroid
    wx, wz = c.x + float(ex), c.y - float(ez)
    th = math.radians(f.yaw)
    dx, dz = wx - f.cx, wz - f.cz
    lx, lz = dx * math.cos(th) + dz * math.sin(th), -dx * math.sin(th) + dz * math.cos(th)
    pw = float(params.get("portal_w_m", 5.0))
    prims.panel_z(pm, lx - pw / 2 - 1.6, lx + pw / 2 + 1.6, 0.0, 9.0, lz - 0.1, pier, arch=4.4)
    prims.panel_z(pm, lx - pw / 2, lx + pw / 2, 0.0, 7.0, lz - 0.16, DARK, arch=pw * 0.62)
    for sx in (-1, 1):                            # the portal's flanking pinnacled buttresses
        prims.box(pm, lx + sx * (pw / 2 + 2.2), lz - 0.6, 1.2, 1.2, 0.0, 13.0, pier, top=False)
        prims.frustum(pm, lx + sx * (pw / 2 + 2.2), lz - 0.6, 0.8, 0.0, 13.0, 16.5, 4, pier * 1.04,
                      phase=math.pi / 4, cap=False)
    m.extend(f.place(pm, ground))
    # the four-storey base's pointed windows (the builder extrudes it to height_m)
    zm = Mesh()
    footprint_windows(zm, poly, ground + 1.8, body_top - 1.6, min_edge=5.0, bay=4.2, rows=2, w=1.4, h=4.2,
                      arch=1.0, colour=glass, proud=0.06)
    m.extend(zm)
    glow = Mesh()
    glow_from(glow, m, glass, WINDOW_GLOW)
    return night(m, glow)


def heinz(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the portal front facing the Cathedral
    lime = col(params, "wall_colour", "#CFC8B8")
    slate = col(params, "roof_colour", "#4E555C")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    nw = float(params.get("nave_w_m", 13.0))
    tw = float(params.get("transept_w_m", 12.0))
    tz = float(params.get("transept_z_m", 4.0))   # the crossing's local z (+ = towards the back)
    tl, tr = params.get("transept_x_m", (-f.reach(-1, 0), f.reach(1, 0)))   # the transept ends, local x
    rise = float(params.get("roof_rise_m", 10.0))
    top = float(params.get("spire_m", 77.0))
    m = Mesh()
    z0, z1 = -front + 3.2, back - 0.4
    prims.gable(m, -nw / 2, nw / 2, z0, z1, h, h + rise, lime, slate, ridge_axis="z")              # nave
    tl, tr = float(tl), float(tr)
    prims.gable(m, tl + 0.4, tr - 0.4, tz - tw / 2, tz + tw / 2, h, h + rise * min(1.0, tw / nw), lime, slate,
                ridge_axis="x")
    # buttresses with pinnacles along the nave walls, a lancet between each pair
    nb = max(2, int((tz - tw / 2 - z0) // 6.5))
    for sx in (-1, 1):
        for k in range(nb + 1):
            z = z0 + 1.0 + k * (tz - tw / 2 - z0 - 2.0) / nb
            prims.box(m, sx * (nw / 2 + 0.6), z, 1.2, 1.4, 0.0, h + 1.2, lime * 1.03, top=False)
            prims.frustum(m, sx * (nw / 2 + 0.6), z, 0.75, 0.0, h + 1.2, h + 4.0, 4, lime * 1.06,
                          phase=math.pi / 4, cap=False)
    for xe in (tl, tr):                           # pinnacled corners of the transept ends
        if abs(xe) < nw / 2 + 2.0:
            continue
        for sz in (-1, 1):
            x, z = xe - math.copysign(0.2, xe), tz + sz * (tw / 2 + 0.2)
            prims.box(m, x, z, 1.4, 1.4, 0.0, h + 2.0, lime * 1.03, top=False)
            prims.frustum(m, x, z, 0.85, 0.0, h + 2.0, h + 6.0, 4, lime * 1.06, phase=math.pi / 4, cap=False)
    for xe in (tl, tr):                           # the great transept windows
        if abs(xe) < nw / 2 + 2.0:
            continue
        wm = Mesh()
        ww = tw * 0.5
        # built on the plane z = -|xe| facing -z, then turned so -z points along the arm (-x or +x); local z
        # along the face maps to -/+ the crossing's z
        zc = -tz if xe < 0 else tz
        prims.panel_z(wm, zc - ww / 2 - 0.5, zc + ww / 2 + 0.5, 3.0, h - 2.6, -abs(xe) - 0.04, lime * 0.9,
                      arch=ww * 0.6)
        prims.panel_z(wm, zc - ww / 2, zc + ww / 2, 3.4, h - 3.0, -abs(xe) - 0.08, GLASS, arch=ww * 0.5)
        m.extend(wm.transformed(yaw_deg=-90 if xe < 0 else 90))
    # the front: corner buttress-towers with pinnacles, the deep portal, its great window and gable tracery
    zf = -front
    for sx in (-1, 1):
        prims.box(m, sx * (nw / 2 - 0.2), zf + 1.2, 2.4, 2.4, 0.0, h + 3.0, lime * 1.02, top=False)
        prims.frustum(m, sx * (nw / 2 - 0.2), zf + 1.2, 1.5, 1.3, h + 3.0, h + 6.5, 8, lime * 1.04, cap=False)
        prims.frustum(m, sx * (nw / 2 - 0.2), zf + 1.2, 1.4, 0.0, h + 6.5, h + 11.0, 8, lime * 1.06, cap=False)
    prims.box(m, 0, zf + 1.6, nw - 2.0, 3.2, 0.0, h, lime)                                   # the front block
    prims.gable(m, -nw / 2 + 1.0, nw / 2 - 1.0, zf, zf + 3.2, h, h + rise, lime, slate, ridge_axis="z")
    prims.panel_z(m, -3.6, 3.6, 0.0, 8.5, zf - 0.04, lime * 0.86, arch=3.8)                 # portal surround
    prims.panel_z(m, -2.6, 2.6, 0.0, 6.6, zf - 0.08, lime * 0.62, arch=2.8)
    prims.panel_z(m, -1.9, 1.9, 0.0, 5.2, zf - 0.12, DOOR)
    prims.panel_z(m, -3.0, 3.0, 11.0, h - 2.0, zf - 0.06, GLASS, arch=2.6)                  # the great window
    prims.panel_z(m, -0.2, 0.2, 11.0, h + 0.3, zf - 0.09, lime)
    m.tri((-nw / 2 + 1.0, h, zf - 0.05), (nw / 2 - 1.0, h, zf - 0.05), (0, h + rise, zf - 0.05), lime * 1.04,
          out=(0, 0, -1))                                                                     # the front gable
    # the slender fleche over the crossing: an open octagonal lantern on the ridge and a tall needle spire
    yr = h + rise
    prims.frustum(m, 0, tz, 2.6, 2.4, yr - 2.0, yr + 4.5, 8, lime * 0.98, cap=False)
    for k in range(8):
        a = k * math.pi / 4
        prims.box(m, 2.5 * math.cos(a), tz + 2.5 * math.sin(a), 0.4, 0.4, yr + 4.5, yr + 11.0, slate * 1.1)
    prims.frustum(m, 0, tz, 1.4, 1.4, yr + 4.5, yr + 11.0, 8, DARK, cap=False)
    prims.frustum(m, 0, tz, 2.9, 2.6, yr + 11.0, yr + 12.0, 8, slate * 1.05, cap=False)
    prims.frustum(m, 0, tz, 2.6, 0.0, yr + 12.0, top, 8, slate * 1.08)
    zm = Mesh()                                   # lancets round the extruded walls, none behind the front block

    def skip(wx, wz, out):
        lx = (wx - f.cx) * math.cos(math.radians(f.yaw)) + (wz - f.cz) * math.sin(math.radians(f.yaw))
        lz = -(wx - f.cx) * math.sin(math.radians(f.yaw)) + (wz - f.cz) * math.cos(math.radians(f.yaw))
        return lz < zf + 3.4 or ((lx > tr - 1.0 or lx < tl + 1.0) and abs(lz - tz) < tw / 2 + 0.5)
    footprint_windows(zm, poly, ground + 3.0, body_top - 2.0, min_edge=4.0, skip=skip, bay=6.5, rows=1,
                      w=2.0, h=(h - 5.0) * 0.95, arch=1.6, colour=GLASS, proud=0.06)
    out = f.place(m, ground)
    out.extend(zm)
    glow = Mesh()
    glow_from(glow, out, GLASS, WINDOW_GLOW)
    return night(out, glow)


MODELS = {"cathedral": cathedral, "heinz": heinz}
