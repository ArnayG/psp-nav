"""Brandeis University landmark models (`type: model` in tools/campuses/brandeis.yaml).

Our own low-poly geometry from public facts, OSM, USGS 3DEP LiDAR and Commons photos (reference only).
  castle   Usen Castle (1928, John H. Smith, built for Middlesex University): grey-brown fieldstone (random
           rubble) blocks with dressed-stone window surrounds and crenellated parapets. Along its east-west
           spine: the four-storey west block with its corner turrets (the south-west one the tallest point), the
           low link, a taller middle block and the great round tower at the east end. Each block is a slice of
           the OSM outline by east offset (`blocks`: [east0, east1, height m], heights from 3DEP LiDAR).
  chapel   The Three Chapels (1955, Harrison & Abramovitz: Berlin, Bethlehem and Harlan) round Chapels Pond:
           pale grey glazed-brick volumes, each opening on the pond through one tall glass wall of dark steel
           mullions between brick piers (`front_deg`: the bearing of the pond), a flat coping.
  library  Goldfarb Library (1959; Farber, 1980s, beside it): a long two-storey red-brick block with tall glazed
           slots in white frames, a coping, and the glass entrance pavilion with its pyramidal roof on the brick
           plaza (`entrance_at_m`).
Offsets `*_at_m` are [east, north] metres from the footprint centroid (3DEP LiDAR / the OSM outline).
"""
import math

from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient

from models import prims
from models.campus_kit import GLASS, WINDOW_GLOW, col, footprint_windows, glow_from, night, outline_parapet
from zone_common import Mesh, earcut_polygon, hexrgb

DARK = hexrgb("#33383C")
STEEL = hexrgb("#2A2C2E")
WHITE = hexrgb("#E4E2DC")


def _edges(p):
    """Exterior edges of a polygon (or each part of a multipolygon) with their outward unit normals (zone
    coords: x east, z south)."""
    for g in getattr(p, "geoms", [p]):
        pts = list(orient(g, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L > 0.3:
                yield (ax, az), (bx, bz), L, ((bz - az) / L, -(bx - ax) / L)


def _cap(m, p, y, colour):
    for g in getattr(p, "geoms", [p]):
        for t in earcut_polygon(g):
            m.tri(*[(x, y, z) for x, z in t], colour, out=(0, 1, 0))


def _bearing(deg):
    """A compass bearing -> the zone (x, z) unit direction."""
    b = math.radians(deg)
    return math.sin(b), -math.cos(b)


def castle(poly, ground, body_top, params, stone, roof):
    rubble = col(params, "wall_colour", "#8E877B")
    dressed = col(params, "trim_colour", "#CBC3B1")
    glass = col(params, "window_colour", "#3A4044")
    leads = col(params, "roof_colour", "#6F6D68")
    wall_mat = params.get("wall_material", "gothic_rubble")
    # block_walls false: the blocks' walls come from osm_edits buildings on the same slices (the builder's textured
    # fieldstone and its windows); the model keeps the parapets, turrets and the low link's windows
    walls = bool(params.get("block_walls", True))
    c = poly.centroid
    x0, z0, x1, z1 = poly.bounds
    base = body_top - ground
    blocks = []
    for e0, e1, h in params.get("blocks", []):
        b = poly.intersection(box(c.x + float(e0), z0 - 1, c.x + float(e1), z1 + 1))
        b = b.buffer(0.02, join_style=2).buffer(-0.02, join_style=2)
        if not b.is_empty and b.area > 4.0:
            blocks.append((float(h), b))

    def covered(x, z, h):
        """Inside a block at least h tall (a face there is buried)."""
        q = Point(x, z)
        return any(hb >= h - 0.05 and b.buffer(0.05).contains(q) for hb, b in blocks)

    m = Mesh()
    merlon_w, gap = 0.9, 0.8
    short = [0]
    for h, b in blocks:
        y1 = ground + h
        for (ax, az), (bx, bz), L, (nx, nz) in _edges(b):
            mx, mz = (ax + bx) / 2, (az + bz) / 2
            if covered(mx + nx * 0.4, mz + nz * 0.4, h):
                continue
            ux, uz = (bx - ax) / L, (bz - az) / L
            if h > base + 0.3 and walls:          # the block's walls above the extruded body
                with m.material(wall_mat):
                    m.quad((ax, ground + base, az), (bx, ground + base, bz), (bx, y1, bz), (ax, y1, az), rubble,
                           out=(nx, 0, nz))
            # windows: dressed surrounds with dark panes, one per bay and storey above the body's own
            ylo = ground + (base + 0.9 if h > base + 0.3 else 1.2)
            rows = int((y1 - 1.6 - ylo) // 3.3)
            n = int((L - 0.6) // 3.4)
            if n == 0 and L >= 1.6:               # a round tower's facets: a window column on every third
                short[0] += 1
                n = 1 if short[0] % 3 == 0 else 0
            for i in range(n if walls or h <= base + 0.3 else 0):
                t = (i + 0.5) * L / n
                px, pz = ax + ux * t + nx * 0.06, az + uz * t + nz * 0.06
                for r in range(max(0, rows)):
                    yc = ylo + (r + 0.5) * 3.3
                    for ww, hh, cc, d in ((0.62, 1.05, dressed, 0.0), (0.42, 0.85, glass, 0.03)):
                        qx, qz = px + nx * d, pz + nz * d
                        m.quad((qx - ux * ww, yc - hh, qz - uz * ww), (qx + ux * ww, yc - hh, qz + uz * ww),
                               (qx + ux * ww, yc + hh, qz + uz * ww), (qx - ux * ww, yc + hh, qz - uz * ww), cc,
                               out=(nx, 0, nz))
            # the crenellated parapet: a coping band and merlons along the edge
            m.quad((ax + nx * 0.12, y1 - 0.5, az + nz * 0.12), (bx + nx * 0.12, y1 - 0.5, bz + nz * 0.12),
                   (bx + nx * 0.12, y1 + 0.35, bz + nz * 0.12), (ax + nx * 0.12, y1 + 0.35, az + nz * 0.12),
                   dressed * 0.9, out=(nx, 0, nz))
            k = max(1, int(L // (merlon_w + gap)))
            for i in range(k):
                t = (i + 0.5) * L / k
                yaw = math.atan2(uz, ux)
                with m.material(wall_mat):
                    prims.box(m, ax + ux * t - nx * 0.15, az + uz * t - nz * 0.15, merlon_w, 0.5, y1 + 0.35,
                              y1 + 1.25, rubble, yaw=yaw)
        _cap(m, b, y1 + 0.02, leads)
    # corner turrets: [east, north, radius, height]
    for e, nn, r, h in params.get("turrets", []):
        x, z = c.x + float(e), c.y - float(nn)
        r, h = float(r), float(h)
        with m.material(wall_mat):
            prims.frustum(m, x, z, r, r, ground + base, ground + h, 8, rubble, cap=False)
        prims.frustum(m, x, z, r, r, ground + h - 0.01, ground + h, 8, leads, cap=True)
        prims.frustum(m, x, z, r + 0.3, r + 0.3, ground + h - 0.4, ground + h + 0.3, 8, dressed * 0.9, cap=False)
        for i in range(6):                        # its merlons
            a = 2 * math.pi * i / 6
            with m.material(wall_mat):
                prims.box(m, x + math.cos(a) * (r + 0.05), z + math.sin(a) * (r + 0.05), 0.7, 0.45,
                          ground + h + 0.3, ground + h + 1.1, rubble, yaw=a + math.pi / 2)
        for i in range(3):                        # slit windows up the turret
            a = 2 * math.pi * (i + 0.25) / 3
            ox, oz = math.cos(a), math.sin(a)
            for y in range(int(base + 2.0), int(h - 2.0), 4):
                q = (x + ox * (r + 0.04), z + oz * (r + 0.04))
                tx, tz = -oz * 0.25, ox * 0.25
                m.quad((q[0] - tx, ground + y, q[1] - tz), (q[0] + tx, ground + y, q[1] + tz),
                       (q[0] + tx, ground + y + 1.3, q[1] + tz), (q[0] - tx, ground + y + 1.3, q[1] - tz), glass,
                       out=(ox, 0, oz))
    for e, nn, top in params.get("masts", []):    # the flagpole on the tall turret (the LiDAR maximum)
        prims.frustum(m, c.x + float(e), c.y - float(nn), 0.08, 0.05, ground + 20.0, ground + float(top), 4, DARK,
                      cap=False)
    # the extruded body's own windows (the link and the ground storeys), its coping and arched doorway
    footprint_windows(m, poly, ground + 1.2, body_top - 1.2, min_edge=3.0, bay=3.4, storey=3.3, w=0.84, h=1.7,
                      colour=glass, proud=0.06, skip=lambda x, z, out: covered(x + out[0] * 0.4, z + out[1] * 0.4,
                                                                                base + 1.0))
    outline_parapet(m, poly, body_top - 0.4, 0.4, dressed * 0.9, proud=0.12, inner=False,
                    keep=lambda x, z: not any(b.buffer(0.3).contains(Point(x, z)) for h, b in blocks
                                              if h > base + 0.3))
    glow = Mesh()
    glow_from(glow, m, glass, WINDOW_GLOW)
    return night(m, glow)


def chapel(poly, ground, body_top, params, stone, roof):
    brick = col(params, "wall_colour", "#C3C0B8")
    pier = col(params, "pier_colour", "#B5B1A8")
    coping = col(params, "coping_colour", "#45484B")
    fx, fz = _bearing(float(params.get("front_deg", 0.0)))
    h = body_top - ground
    # the glass wall: the footprint edge facing the pond best (length-weighted)
    best, score = None, 0.0
    for e in _edges(poly):
        (ax, az), (bx, bz), L, (nx, nz) = e
        s = L * (nx * fx + nz * fz)
        if L >= 3.5 and s > score:
            best, score = e, s
    m = Mesh()
    outline_parapet(m, poly, body_top - 0.5, 0.6, coping, proud=0.1, inner=False)
    if best is not None:
        (ax, az), (bx, bz), L, (nx, nz) = best
        ux, uz = (bx - ax) / L, (bz - az) / L
        gw = min(L - 1.6, float(params.get("glass_w_m", 6.0)))
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        o = 0.05
        g0 = (mx - ux * gw / 2 + nx * o, mz - uz * gw / 2 + nz * o)
        g1 = (mx + ux * gw / 2 + nx * o, mz + uz * gw / 2 + nz * o)
        y0, y1 = ground + 0.25, body_top - 0.9
        m.quad((g0[0], y0, g0[1]), (g1[0], y0, g1[1]), (g1[0], y1, g1[1]), (g0[0], y1, g0[1]), GLASS,
               out=(nx, 0, nz))
        n = max(2, int(round(gw / 1.25)))         # dark steel mullions and transoms
        for i in range(n + 1):
            t = -gw / 2 + i * gw / n
            px, pz = mx + ux * t + nx * 0.09, mz + uz * t + nz * 0.09
            m.quad((px - ux * 0.09, y0, pz - uz * 0.09), (px + ux * 0.09, y0, pz + uz * 0.09),
                   (px + ux * 0.09, y1, pz + uz * 0.09), (px - ux * 0.09, y1, pz - uz * 0.09), STEEL,
                   out=(nx, 0, nz))
        for k in range(1, 4):
            y = y0 + k * (y1 - y0) / 4
            m.quad((g0[0] + nx * 0.04, y - 0.07, g0[1] + nz * 0.04), (g1[0] + nx * 0.04, y - 0.07, g1[1] + nz * 0.04),
                   (g1[0] + nx * 0.04, y + 0.07, g1[1] + nz * 0.04), (g0[0] + nx * 0.04, y + 0.07, g0[1] + nz * 0.04),
                   STEEL, out=(nx, 0, nz))
        # the door at the foot of the glass, the brick piers framing it
        m.quad((mx - ux * 0.6 + nx * 0.11, y0, mz - uz * 0.6 + nz * 0.11),
               (mx + ux * 0.6 + nx * 0.11, y0, mz + uz * 0.6 + nz * 0.11),
               (mx + ux * 0.6 + nx * 0.11, y0 + 2.4, mz + uz * 0.6 + nz * 0.11),
               (mx - ux * 0.6 + nx * 0.11, y0 + 2.4, mz - uz * 0.6 + nz * 0.11), STEEL, out=(nx, 0, nz))
        yaw = math.atan2(uz, ux)
        for s in (-1, 1):                         # the brick piers either side, proud of the glass
            t = s * (gw / 2 + 0.45)
            with m.material(params.get("wall_material", "brick_buff")):
                prims.box(m, mx + ux * t + nx * 0.3, mz + uz * t + nz * 0.3, 0.9, 0.7, ground, body_top + 0.15,
                          brick, yaw=yaw)
        prims.box(m, mx + nx * 0.25, mz + nz * 0.25, gw + 0.2, 0.5, body_top - 0.9, body_top - 0.2, coping, yaw=yaw)
    glow = Mesh()
    glow_from(glow, m, GLASS, WINDOW_GLOW)
    return night(m, glow)


def library(poly, ground, body_top, params, stone, roof):
    brick = col(params, "wall_colour", "#94523F")
    frame = col(params, "frame_colour", "#E2E0DA")
    coping = col(params, "coping_colour", "#CFCBC2")
    wall_mat = params.get("wall_material", "brick_red")
    c = poly.centroid
    low = body_top - ground                       # the glazed link the builder extrudes (height_m)
    top = float(params.get("main_m", low))
    # the two-storey brick block: the outline north of the `main_cut` line ([east, north] ends)
    (e0, n0), (e1, n1) = params.get("main_cut", ((-200.0, -200.0), (200.0, -200.0)))
    a_, b_ = (c.x + float(e0), c.y - float(n0)), (c.x + float(e1), c.y - float(n1))
    dx, dz = b_[0] - a_[0], b_[1] - a_[1]
    L = math.hypot(dx, dz)
    ux, uz = dx / L, dz / L
    far = 400.0
    north = Polygon([(a_[0] - ux * far, a_[1] - uz * far), (b_[0] + ux * far, b_[1] + uz * far),
                     (b_[0] + ux * far + uz * far, b_[1] + uz * far - ux * far),
                     (a_[0] - ux * far + uz * far, a_[1] - uz * far - ux * far)])
    main = poly.intersection(north).buffer(0.02, join_style=2).buffer(-0.02, join_style=2)
    rest = poly.difference(main.buffer(0.05, join_style=2))
    m = Mesh()

    def slots(a, b, L, n_, y0, y1):
        """Tall glazed slots in white frames, two to a ~9 m bay."""
        (ax, az), (bx, bz) = a, b
        nx, nz = n_
        ux, uz = (bx - ax) / L, (bz - az) / L
        k = max(1, int(L // 9.0))
        for i in range(k):
            t = (i + 0.5) * L / k
            for s_ in (-0.95, 0.95):
                qx, qz = ax + ux * (t + s_) + nx * 0.06, az + uz * (t + s_) + nz * 0.06
                for w2, cc, d, lo, hi in ((0.75, frame, 0.0, 0.6, 0.9), (0.59, GLASS, 0.03, 0.75, 1.05)):
                    rx, rz = qx + nx * d, qz + nz * d
                    m.quad((rx - ux * w2 / 2, y0 + lo, rz - uz * w2 / 2), (rx + ux * w2 / 2, y0 + lo, rz + uz * w2 / 2),
                           (rx + ux * w2 / 2, y1 - hi, rz + uz * w2 / 2), (rx - ux * w2 / 2, y1 - hi, rz - uz * w2 / 2),
                           cc, out=(nx, 0, nz))

    if not main.is_empty and top > low + 0.3:
        for (ax, az), (bx, bz), L, (nx, nz) in _edges(main):
            mx, mz = (ax + bx) / 2, (az + bz) / 2
            on_outline = poly.exterior.distance(Point(mx, mz)) < 0.3
            with m.material(wall_mat):
                m.quad((ax, ground + low, az), (bx, ground + low, bz), (bx, ground + top, bz), (ax, ground + top, az),
                       brick, out=(nx, 0, nz))
            if L >= 6.0:
                slots((ax, az), (bx, bz), L, (nx, nz), ground if on_outline else ground + low, ground + top)
            m.quad((ax + nx * 0.08, ground + top - 0.45, az + nz * 0.08), (bx + nx * 0.08, ground + top - 0.45, bz + nz * 0.08),
                   (bx + nx * 0.08, ground + top + 0.05, bz + nz * 0.08), (ax + nx * 0.08, ground + top + 0.05, az + nz * 0.08),
                   coping, out=(nx, 0, nz))
        _cap(m, main, ground + top + 0.02, col(params, "roof_colour", "#8E8C86"))
    # the glazed link: glass on a white frame over the low walls, mullions every ~1.6 m
    for (ax, az), (bx, bz), L, (nx, nz) in _edges(poly):
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        if main.buffer(0.3).contains(Point(mx, mz)) or L < 1.0:
            continue
        o = 0.06
        m.quad((ax + nx * o, ground + 0.4, az + nz * o), (bx + nx * o, ground + 0.4, bz + nz * o),
               (bx + nx * o, body_top - 0.6, bz + nz * o), (ax + nx * o, body_top - 0.6, az + nz * o), GLASS,
               out=(nx, 0, nz))
        ux, uz = (bx - ax) / L, (bz - az) / L
        for i in range(int(L // 1.6) + 1):
            t = min(L, i * 1.6)
            px, pz = ax + ux * t + nx * 0.1, az + uz * t + nz * 0.1
            m.quad((px - ux * 0.07, ground + 0.4, pz - uz * 0.07), (px + ux * 0.07, ground + 0.4, pz + uz * 0.07),
                   (px + ux * 0.07, body_top - 0.6, pz + uz * 0.07), (px - ux * 0.07, body_top - 0.6, pz - uz * 0.07),
                   frame, out=(nx, 0, nz))
    outline_parapet(m, rest, body_top - 0.6, 0.6, frame, proud=0.1, inner=False)
    # the entrance pavilion's pyramidal glass roof over the plaza tip, on a white frame band
    ex, ez = params.get("entrance_at_m", (0.0, 0.0))
    px, pz = c.x + float(ex), c.y - float(ez)
    pw = float(params.get("entrance_w_m", 10.0))
    pd = float(params.get("entrance_d_m", 8.0))
    ph = float(params.get("entrance_m", 10.0))
    yaw = math.radians(float(params.get("entrance_yaw_deg", 0.0)))
    prims.box(m, px, pz, pw, pd, body_top - 0.05, body_top + 0.5, frame, yaw=yaw)
    r = math.hypot(pw, pd) / 2
    prims.frustum(m, px, pz, r, 0.9, body_top + 0.5, ground + ph - 0.8, 4, col(params, "skylight_colour", "#8FA6B4"),
                  phase=yaw + math.atan2(pd, pw), cap=False)
    prims.box(m, px, pz, 1.6, 1.6, ground + ph - 0.8, ground + ph, frame, yaw=yaw)
    glow = Mesh()
    glow_from(glow, m, GLASS, WINDOW_GLOW)
    return night(m, glow)


MODELS = {"castle": castle, "chapel": chapel, "library": library}
