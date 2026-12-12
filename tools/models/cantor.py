"""Cantor Arts Center and the Rodin Sculpture Garden (original low-poly models).

Cantor: the real footprint extruded as a two-storey sandstone museum with tall blind arched
bays and a red tile roof, plus a classical entrance portico (columns, entablature, pediment) on
the edge facing Lomita Drive (east). Rodin garden: bronze figure blocks on stone plinths, with the
Gates of Hell as a tall dark slab with a frame and a small Thinker on top, all at their OSM
artwork positions. The six Burghers of Calais stand in Memorial Court (build_burghers)."""
import math

import numpy as np
from shapely.geometry import Point, Polygon

from zone_common import Mesh, hexrgb
from models import facade
from models.prims import box, frustum

BRONZE = hexrgb("#6B4A2B")
BRONZE_DARK = hexrgb("#47321F")
VERDIGRIS = hexrgb("#5E7D68")
PLINTH = hexrgb("#BDB4A3")

EAVE_H = 13.0


def portico(m, a, u, n, s_mid, width, gy, h=10.5, depth=5.0):
    """Classical portico in front of a wall edge (start a, unit direction u, outward normal n)."""
    def P(s, d, y):
        return (a[0] + u[0] * s + n[0] * d, y, a[1] + u[1] * s + n[1] * d)
    s0, s1 = s_mid - width / 2, s_mid + width / 2
    # steps
    for i, (d, y) in enumerate(((depth + 1.6, 0.35), (depth + 0.8, 0.7))):
        c = (s0 - 1 + s1 + 1) / 2
        x, _, z = P(c, d / 2, 0)
        box(m, x, z, width + 2 - i, d, gy, gy + y, facade.SANDSTONE_LIGHT, yaw=math.atan2(u[1], u[0]))
    ncol = 6
    for k in range(ncol):
        s = s0 + 0.8 + (width - 1.6) * k / (ncol - 1)
        x, _, z = P(s, depth - 0.6, 0)
        frustum(m, x, z, 0.55, 0.48, gy + 0.7, gy + h - 1.4, 6, facade.SANDSTONE_LIGHT)
    # entablature
    x, _, z = P(s_mid, depth / 2, 0)
    box(m, x, z, width, depth + 0.4, gy + h - 1.4, gy + h, facade.SANDSTONE, top_col=facade.TILE, yaw=math.atan2(u[1], u[0]))
    # pediment
    peak = gy + h + 2.6
    m.tri(P(s0, depth + 0.2, gy + h), P(s1, depth + 0.2, gy + h), P(s_mid, depth + 0.2, peak), facade.SANDSTONE_LIGHT, out=(n[0], 0, n[1]))
    m.quad(P(s0, depth + 0.2, gy + h), P(s_mid, depth + 0.2, peak), P(s_mid, -0.5, peak), P(s0, -0.5, gy + h), facade.TILE,
           out=(-u[0] + n[0] * 0.01, 1, -u[1] + n[1] * 0.01))
    m.quad(P(s1, depth + 0.2, gy + h), P(s_mid, depth + 0.2, peak), P(s_mid, -0.5, peak), P(s1, -0.5, gy + h), facade.TILE,
           out=(u[0] + n[0] * 0.01, 1, u[1] + n[1] * 0.01))
    # dark doorway behind the columns
    d = 0.08
    m.quad(P(s_mid - 1.8, d, gy), P(s_mid + 1.8, d, gy), P(s_mid + 1.8, d, gy + 5.0), P(s_mid - 1.8, d, gy + 5.0), facade.OPENING, out=(n[0], 0, n[1]))


def build_cantor(fp, base_y, lomita_xz):
    """-> (Mesh, walk_top_y) (walk_top_y = mean roof height inside the footprint)."""
    poly = fp if fp.geom_type == "Polygon" else max(fp.geoms, key=lambda p: p.area)
    poly = poly.simplify(0.4, preserve_topology=True)
    eave = base_y + 0.4 + EAVE_H
    m, walk = facade.footprint_building(poly, base_y, eave, wall=facade.SANDSTONE, roof_col=facade.TILE, roof="hip",
                                       floors=2, windows="arch", bay=4.6, win_w=1.6, win_col=hexrgb("#8F7A5C"),
                                       min_edge=5.0)
    e = facade.edges_facing(poly, lomita_xz, min_len=20.0)
    if e:
        a, b, L, u, n = facade.edge_info(poly, next(iter(e)))
        portico(m, a, u, n, L / 2, min(22.0, L * 0.45), base_y + 0.4)
    return m, walk


# The octagons the Open Campus Map model's fallback roof flattens into its flat lid (r22 views 110-113): the
# entrance rotunda over the central block (a short drum under a low lead-grey dome) and the gallery octagons at
# the north and south ends (sandstone drums under grey pyramid roofs with a lantern). Centres, circumradii and
# first-corner angles (zone x towards z) are the dataset model's (r12236339); they match the OSM outline's bays.
DRUMS = (   # (name, lat, lon, circumradius m, first corner deg, kind)
    ("rotunda", 37.432945, -122.170603, 8.8, 12.0, "dome"),
    ("north_octagon", 37.433396, -122.170701, 9.9, 38.0, "pyramid"),
    ("south_octagon", 37.432677, -122.170950, 10.2, 38.0, "pyramid"),
)
ROOF_OVER_MIN_GROUND = 15.1     # the dataset model's lid stands this far over the footprint's lowest ground (r22)
LEAD = hexrgb("#878C8F")        # the drums' lead-grey roofs
LEAD_DARK = hexrgb("#6B7073")
LANTERN = hexrgb("#4A4F52")
WINDOW = hexrgb("#8F7A5C")      # the galleries' blind-arched bays, as build_cantor's


def _octagon(cx, cz, r, first_deg):
    return [(cx + r * math.cos(math.radians(first_deg + 45.0 * k)), cz + r * math.sin(math.radians(first_deg + 45.0 * k)))
            for k in range(8)]


def _ring(m, lo, hi, y0, y1, col, cx, cz):
    """Eight outward faces between octagon `lo` at y0 and octagon `hi` at y1 (walls when equal, roofs when not)."""
    for k in range(8):
        a, b, c, d = lo[k], lo[(k + 1) % 8], hi[(k + 1) % 8], hi[k]
        ox, oz = (a[0] + b[0]) / 2 - cx, (a[1] + b[1]) / 2 - cz
        up = 0.0 if lo is hi else 1.0
        m.quad((a[0], y0, a[1]), (b[0], y0, b[1]), (c[0], y1, c[1]), (d[0], y1, d[1]), col, out=(ox, up, oz))


def _fan(m, ring, y, apex_y, col, cx, cz):
    for k in range(8):
        a, b = ring[k], ring[(k + 1) % 8]
        m.tri((a[0], y, a[1]), (b[0], y, b[1]), (cx, apex_y, cz), col, out=(0.0, 1.0, 0.0))


def build_drums(fp, ground, proj):
    """Overlay for the dataset Cantor: its three octagons standing out of the lid. fp: the museum's footprint
    (zone frame), ground: the terrain (min_under), proj: the zone projection. -> (Mesh, colliders)."""
    m, cols = Mesh(), []
    roof = ground.min_under(fp) + ROOF_OVER_MIN_GROUND
    for _, lat, lon, r, first, kind in DRUMS:
        cx, cz = (float(v) for v in proj.fwd(lat, lon))
        if kind == "dome":                      # rises out of the lid: drum, two dome tiers, a flat cap
            oc = _octagon(cx, cz, r, first)
            top = roof + 1.0
            _ring(m, oc, oc, roof - 1.0, top, LEAD * 1.12, cx, cz)
            mid, cap = _octagon(cx, cz, r * 0.7, first), _octagon(cx, cz, r * 0.32, first)
            _ring(m, oc, mid, top, top + 1.0, LEAD, cx, cz)
            _ring(m, mid, cap, top + 1.0, top + 1.5, LEAD_DARK, cx, cz)
            _fan(m, cap, top + 1.5, top + 1.65, LANTERN, cx, cz)
            cols.append((Polygon(oc), top))
            continue
        oc = _octagon(cx, cz, r + 0.3, first)   # just outside the footprint's own bay walls
        gy = ground.min_under(Polygon(oc)) - 0.4
        top = roof + 0.5
        inner = fp.buffer(-0.8)
        with m.material("sandstone_ashlar"):    # the zone's material_remap gives it the dataset's own ashlar
            for k in range(8):                  # faces inside the museum only show above its lid
                a, b = oc[k], oc[(k + 1) % 8]
                mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                outside = not inner.contains(Point(mx, mz))
                y0 = gy if outside else roof - 1.0
                m.quad((a[0], y0, a[1]), (b[0], y0, b[1]), (b[0], top - 0.6, b[1]), (a[0], top - 0.6, a[1]),
                       facade.SANDSTONE, out=(mx - cx, 0.0, mz - cz))
                if outside:                     # a tall arched gallery window and a clerestory light above it
                    ux, uz = (b[0] - a[0]) / 2, (b[1] - a[1]) / 2
                    nx, nz = (mx - cx) * 0.012, (mz - cz) * 0.012
                    for f0, f1, w in ((0.18, 0.58, 0.36), (0.68, 0.86, 0.36)):
                        h0, h1 = gy + (top - gy) * f0, gy + (top - gy) * f1
                        p = [(mx + nx - ux * w, mz + nz - uz * w), (mx + nx + ux * w, mz + nz + uz * w)]
                        with m.material(None):
                            m.quad((p[0][0], h0, p[0][1]), (p[1][0], h0, p[1][1]), (p[1][0], h1, p[1][1]),
                                   (p[0][0], h1, p[0][1]), WINDOW, out=(mx - cx, 0.0, mz - cz))
            cor = _octagon(cx, cz, r + 0.65, first)
            _ring(m, cor, cor, top - 0.6, top, facade.SANDSTONE_LIGHT, cx, cz)      # cornice
        lan = _octagon(cx, cz, 1.5, first)
        _ring(m, cor, lan, top, top + 1.9, LEAD, cx, cz)                             # pyramid roof
        _ring(m, lan, lan, top + 1.9, top + 2.7, LANTERN, cx, cz)                    # glazed lantern
        _fan(m, lan, top + 2.7, top + 3.1, LEAD_DARK, cx, cz)
        cols.append((Polygon(oc), top))
    return m, cols


def _figure(m, x, z, gy, h, yaw, col=BRONZE, plinth_h=1.2, pose=0):
    if plinth_h > 0:
        box(m, x, z, 1.4, 1.4, gy, gy + plinth_h, PLINTH, top_col=PLINTH * 1.05, yaw=yaw)
    y = gy + plinth_h
    frustum(m, x, z, 0.36, 0.26, y, y + h * 0.48, 4, col * 0.9, phase=yaw + math.pi / 4)        # legs / robe
    frustum(m, x, z, 0.34, 0.22, y + h * 0.48, y + h * 0.82, 4, col, phase=yaw + math.pi / 4)   # torso
    box(m, x, z, 0.28, 0.28, y + h * 0.84, y + h, col * 1.1, yaw=yaw)                            # head
    ux, uz = math.cos(yaw), math.sin(yaw)
    for side in (-1, 1):                                                                         # arms
        ax, az = x + ux * side * 0.36, z + uz * side * 0.36
        lift = h * (0.30 if (pose == 1 and side > 0) else 0.0)
        box(m, ax, az, 0.16, 0.16, y + h * 0.45 + lift, y + h * 0.80 + lift, col * 0.95, yaw=yaw)


def _gates_of_hell(m, gx, gz, gy, yaw, dx, dz):
    W, H, D = 6.4, 6.4, 1.2
    box(m, gx, gz, W + 1.2, D + 1.0, gy, gy + 0.6, PLINTH, yaw=yaw)
    box(m, gx, gz, W, D, gy + 0.6, gy + H, BRONZE_DARK, top_col=BRONZE, yaw=yaw)
    box(m, gx, gz, W + 0.8, D + 0.4, gy + H, gy + H + 0.6, BRONZE, yaw=yaw)                   # lintel
    for side in (-1, 1):                                                                        # pilasters
        px, pz = gx + math.cos(yaw) * side * (W / 2 + 0.2), gz + math.sin(yaw) * side * (W / 2 + 0.2)
        box(m, px, pz, 0.7, D + 0.3, gy + 0.6, gy + H, BRONZE, yaw=yaw)
    # door relief panels on the garden-facing side
    fx, fz = -dx * (D / 2 + 0.03), -dz * (D / 2 + 0.03)
    for side in (-1, 1):
        ox, oz = math.cos(yaw) * side * 1.3, math.sin(yaw) * side * 1.3
        cx, cz = gx + fx + ox, gz + fz + oz
        ux, uz = math.cos(yaw), math.sin(yaw)
        m.quad((cx - ux * 1.1, gy + 1.0, cz - uz * 1.1), (cx + ux * 1.1, gy + 1.0, cz + uz * 1.1),
               (cx + ux * 1.1, gy + 4.6, cz + uz * 1.1), (cx - ux * 1.1, gy + 4.6, cz - uz * 1.1), BRONZE * 0.8, out=(-dx, 0, -dz))
    tx, tz = gx - dx * 0.9, gz - dz * 0.9                   # the Thinker above the doors
    box(m, tx, tz, 0.6, 0.6, gy + H - 1.6, gy + H - 0.9, BRONZE, yaw=yaw)
    box(m, tx, tz, 0.35, 0.35, gy + H - 0.9, gy + H - 0.5, BRONZE * 1.1, yaw=yaw)
    return Polygon([(gx + math.cos(yaw) * sx * (W / 2 + 0.6) + dx * sz * (D / 2 + 0.5),
                     gz + math.sin(yaw) * sx * (W / 2 + 0.6) + dz * sz * (D / 2 + 0.5)) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))]), gy + H + 0.6


def build_rodin(garden, ground_y, cantor_xz, artworks=None):
    """Sculptures of the Rodin garden. artworks: [(x, z, name)] OSM tourism=artwork nodes inside the
    garden (the real positions of the Gates of Hell and every figure); without them a procedural
    layout. -> (Mesh, colliders [(Polygon, top_y)])."""
    m, cols = Mesh(), []
    c = garden.centroid
    dx, dz = cantor_xz[0] - c.x, cantor_xz[1] - c.y
    dl = math.hypot(dx, dz) or 1.0
    dx, dz = dx / dl, dz / dl
    gates = [a for a in (artworks or []) if "Gates of Hell" in a[2]]
    if gates:
        gx, gz = gates[0][0], gates[0][1]
        # it faces into the garden: the slab's back is towards the museum
        dx, dz = gx - c.x, gz - c.y
        dl = math.hypot(dx, dz) or 1.0
        dx, dz = dx / dl, dz / dl
    else:
        inner = garden.buffer(-5.0)
        t = 0.0
        while inner.contains(Point(c.x + dx * (t + 1), c.y + dz * (t + 1))) and t < 60:
            t += 1
        gx, gz = c.x + dx * t, c.y + dz * t
    yaw = math.atan2(dz, dx) + math.pi / 2                  # slab plane perpendicular to the axis
    cols.append(_gates_of_hell(m, gx, gz, float(ground_y(gx, gz)), yaw, dx, dz))
    figs = [a for a in (artworks or []) if "Gates of Hell" not in a[2]]
    if figs:
        for k, (x, z, name) in enumerate(figs):
            small = any(w in name for w in ("Head", "Torso", "Lepage", "Lorrain"))
            col = VERDIGRIS if k % 5 == 4 else BRONZE
            yaw_k = math.atan2(c.y - z, c.x - x)              # figures face the garden centre
            _figure(m, x, z, float(ground_y(x, z)), 1.0 if small else 2.0 + 0.25 * (k % 3), yaw_k, col=col,
                    plinth_h=1.6 if small else 1.1, pose=k % 2)
        return m, cols
    ring = garden.buffer(-4.0).exterior
    for k in range(10):
        p = ring.interpolate(k / 10.0, normalized=True)
        if Point(p.x, p.y).distance(Point(gx, gz)) < 7 or Point(p.x, p.y).distance(c) < 6:
            continue
        col = VERDIGRIS if k % 4 == 3 else BRONZE
        _figure(m, p.x, p.y, float(ground_y(p.x, p.y)), 2.2 + 0.3 * (k % 3), yaw + k, col=col, pose=k % 2)
    return m, cols


def build_burghers(x, z, ground_y, yaw):
    """The Burghers of Calais (Memorial Court): six life-size bronze figures in a loose group on a
    low stone base. yaw (radians) turns the group. -> (Mesh, collider (Polygon, top_y))."""
    m = Mesh()
    by = float(ground_y(x, z))
    ux, uz = math.cos(yaw), math.sin(yaw)
    vx, vz = -uz, ux
    box(m, x, z, 5.6, 3.4, by - 0.2, by + 0.3, PLINTH, top_col=PLINTH * 1.04, yaw=yaw)
    spots = ((-1.8, -0.7), (-0.5, -0.9), (0.9, -0.6), (-1.2, 0.7), (0.3, 0.8), (1.8, 0.5))
    for k, (a, b) in enumerate(spots):
        fx, fz = x + ux * a + vx * b, z + uz * a + vz * b
        _figure(m, fx, fz, by + 0.3, 2.0 + 0.12 * ((k * 5) % 3), yaw + 0.5 * (k - 2.5), plinth_h=0.0, pose=k % 2)
    ring = Polygon([(x + ux * a * 2.6 + vx * b * 1.5, z + uz * a * 2.6 + vz * b * 1.5)
                    for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    return m, (ring, by + 2.3)
