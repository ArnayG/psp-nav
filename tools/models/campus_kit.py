"""Shared parts for campus landmark models (tools/models/campus_<id>.py, `type: model` landmarks).

A campus model is `fn(poly, ground, body_top, params, stone, roof) -> Mesh` in zone coordinates. The builder has
already extruded the OSM footprint `poly` to `body_top` (= ground + parameters.height_m) with a flat roof and
the campus facade, so a model adds what makes the building itself: domes, towers, porticoes, pitched roofs,
steps. Geometry is our own low-poly build from public facts (heights, column counts, aerial photos); colours are
hex strings in the landmark parameters.

Frame: `Frame(poly, params)` centres on the footprint and turns local -z to face `front_deg` (compass bearing,
0 = north, snapped to the nearest footprint axis unless `snap_front: false`); `frame.reach(dir)` is the distance
from the centre to the footprint edge along a local direction. Build in local metres with y relative to ground,
then `frame.place(mesh, ground)`.

Night: `night(mesh, glow, lights)` attaches what a model shows after dark to the mesh it returns (a landmark's,
in zone coordinates, or a structure's, in its local metres): `glow` is a Mesh of emissive triangles drawn additively
over the night scene (the SUB_EMISSIVE overlay Hoover's floodlights use: lit signs, clock faces, lanterns), and
`lights` lists extra lights.bin points `(kind, x, y, z)` (kind from zone_lights.KINDS; y relative to the model's
ground for structures, absolute for landmarks). The builder also puts a "flood" light at the foot of every glow wash.
Helpers: `glow_from` (relight a model's own dial / window triangles by colour), `wash` / `wash_box` / `wash_frame` (floodlit
uplight washes, WASHES warm / orange / gold), `glow_quad`.
"""
import math

import numpy as np
from shapely.geometry import LineString, Point

from campus_buildings import Roof, axes
from models import prims
from zone_common import Mesh, hexrgb

DARK = hexrgb("#2E3236")
GLASS = hexrgb("#3E4A55")


def col(params, key, default):
    return hexrgb(params.get(key, default))


def night(mesh, glow=None, lights=()):
    """Attach night extras to a campus model's mesh (module docstring) and return the mesh."""
    if glow is not None:
        mesh.night_glow = glow
    if lights:
        mesh.night_lights = [tuple(lt) for lt in lights]
    return mesh


# night overlay colours (additive: black adds nothing). Washes are (hot foot, top) pairs like Hoover's floodlights.
WASHES = {"warm": ("#C9B794", "#4A4436"), "orange": ("#D2783A", "#4A2A14"), "gold": ("#C8955C", "#4A3720")}
CLOCK_GLOW = hexrgb("#C2AE7E")        # a backlit clock dial
WINDOW_GLOW = hexrgb("#B98A4C")       # stained glass lit from inside


def glow_from(glow, mesh, match, colour, lift=0.05, tol=0.012):
    """Copy the triangles of `mesh` painted `match` (a clock's ivory dial, a chapel's GLASS) into `glow`, lifted
    `lift` m along their normals, in `colour`. Returns the triangle count."""
    P, C, _ = mesh.arrays()
    if not len(P):
        return 0
    sel = np.all(np.abs(C - np.asarray(match, float)) < tol, axis=(1, 2))
    if not sel.any():
        return 0
    Q = P[sel]
    N = np.cross(Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0])
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-9)
    for t, n in zip(Q + N[:, None, :] * lift, N):
        glow.tri(*t, colour, out=tuple(n))
    return int(sel.sum())


def wash(glow, a, b, y0, y1, out, kind="warm", lift=0.09, flood=True):
    """A floodlit wash on the wall from a to b ((x, z) foot corners): the beam's fan from a hot foot centre,
    dark at the foot corners, opening to the full width at y1 (four triangles, per-vertex colour; the black
    foot corners mark it as a wash for build_zone's flood light; flood=False, for a tower's upper stages, keeps
    them a hair above black so no light hangs at the stage's foot)."""
    hot, base = (hexrgb(c) for c in WASHES.get(kind, WASHES["warm"]))
    rim, edge = np.zeros(3) if flood else np.full(3, 0.03), base * 0.55
    on = math.hypot(*out) or 1.0
    ox, oz = out[0] / on * lift, out[1] / on * lift
    A = (a[0] + ox, y0, a[1] + oz)
    B = (b[0] + ox, y0, b[1] + oz)
    M0 = ((a[0] + b[0]) / 2 + ox, y0, (a[1] + b[1]) / 2 + oz)
    M1, D, C = (M0[0], y1, M0[2]), (A[0], y1, A[2]), (B[0], y1, B[2])
    nrm = np.array((out[0] / on, 0.0, out[1] / on))
    for tri_, cols in (((A, M0, M1), (rim, hot, base)), ((A, M1, D), (rim, base, edge)),
                       ((M0, B, M1), (hot, rim, base)), ((B, C, M1), (rim, edge, base))):
        p = np.asarray(tri_, float)
        if np.dot(np.cross(p[1] - p[0], p[2] - p[0]), nrm) < 0:   # wound outward here (Mesh.tri's own flip
            p, cols = p[[0, 2, 1]], (cols[0], cols[2], cols[1])   # now carries the colours too)
        glow.tri(*p, np.array(cols))


def wash_box(glow, cx, cz, w, d, y0, y1, kind="warm", spread=1.0, flood=True):
    """wash() on the four faces of an axis-aligned local box (a tower shaft), each `spread` x its face wide."""
    hw, hd = w / 2 * spread, d / 2 * spread
    for a, b, o in (((cx - hw, cz - d / 2), (cx + hw, cz - d / 2), (0, -1)), ((cx + hw, cz + d / 2), (cx - hw, cz + d / 2), (0, 1)),
                    ((cx - w / 2, cz + hd), (cx - w / 2, cz - hd), (-1, 0)), ((cx + w / 2, cz - hd), (cx + w / 2, cz + hd), (1, 0))):
        wash(glow, a, b, y0, y1, o, kind, flood=flood)


def wash_frame(glow, f, y0, y1, kind="warm", flood=True):
    """wash() on the four faces of the builder's extruded body round a Frame's centroid, each at the
    footprint's own reach (an off-centre OSM square puts a centred wash_box inside the body)."""
    e, w_, s_, n_ = f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1)
    for a, b, o in (((-w_, -n_), (e, -n_), (0, -1)), ((e, s_), (-w_, s_), (0, 1)),
                    ((-w_, s_), (-w_, -n_), (-1, 0)), ((e, -n_), (e, s_), (1, 0))):
        wash(glow, a, b, y0, y1, o, kind, flood=flood)


def glow_quad(glow, a, b, c, d, colour, out, lift=0.04):
    """One emissive quad over a lit surface, lifted `lift` m along `out` so it never z-fights the face below."""
    on = np.asarray(out, float)
    on = on / (np.linalg.norm(on) or 1.0) * lift
    glow.quad(*[tuple(np.asarray(v, float) + on) for v in (a, b, c, d)], colour, out=tuple(out))


class Frame:
    def __init__(self, poly, params):
        self.poly = poly
        c = poly.representative_point() if params.get("centre") == "inside" else poly.centroid
        if params.get("offset_m"):          # [right, back] metres in the local frame, applied after the turn
            pass
        axis, _ = axes(poly)
        want = float(params.get("front_deg", 180.0))
        if params.get("snap_front", True):
            base = math.degrees(math.atan2(axis[0], -axis[1])) % 90.0      # compass bearing of the long axis mod 90
            want = base + round((want - base) / 90.0) * 90.0
        self.yaw = want % 360.0
        self.cx, self.cz = c.x, c.y
        if params.get("offset_m"):
            r, b = params["offset_m"]
            fx, fz = self.world_dir(0, -1)
            rx, rz = self.world_dir(1, 0)
            self.cx += rx * r - fx * b
            self.cz += rz * r - fz * b

    def world_dir(self, lx, lz):
        th = math.radians(self.yaw)
        return lx * math.cos(th) - lz * math.sin(th), lx * math.sin(th) + lz * math.cos(th)

    def to_world(self, lx, lz):
        dx, dz = self.world_dir(lx, lz)
        return self.cx + dx, self.cz + dz

    def reach(self, lx, lz, far=400.0):
        """Distance from the centre to the footprint boundary along local direction (lx, lz)."""
        dx, dz = self.world_dir(lx, lz)
        n = math.hypot(dx, dz)
        ray = LineString([(self.cx, self.cz), (self.cx + dx / n * far, self.cz + dz / n * far)])
        hit = self.poly.boundary.intersection(ray)
        if hit.is_empty:
            return 0.0
        pts = [hit] if hit.geom_type == "Point" else [g for g in getattr(hit, "geoms", []) if g.geom_type == "Point"]
        return max(Point(self.cx, self.cz).distance(p) for p in pts) if pts else 0.0

    def place(self, mesh, ground):
        return mesh.transformed(yaw_deg=self.yaw, tx=self.cx, ty=ground, tz=self.cz)


def colonnade(m, x0, x1, z, n, r, y0, y1, colour, sides=8):
    for x in np.linspace(x0, x1, n):
        prims.frustum(m, x, z, r, r * 0.86, y0, y1, sides, colour, cap=False)
        prims.box(m, x, z, r * 2.5, r * 2.5, y0, y0 + r * 0.8, colour * 0.95)              # base
        prims.box(m, x, z, r * 2.4, r * 2.4, y1 - r * 0.6, y1, colour * 1.03)              # capital


def portico(m, width, z_face, depth, n, col_h, stone, roof=None, pediment=True, y0=0.0, col_r=None):
    """Columns across x in [-width/2, width/2] standing in front of a facade at local z_face (front = -z), an
    entablature, and a pediment (or a flat attic). Returns the top y."""
    r = col_r or min(0.9, max(0.3, width / n / 4.2))
    zc = z_face - depth + r * 1.4
    colonnade(m, -width / 2 + r * 1.3, width / 2 - r * 1.3, zc, n, r, y0, y0 + col_h, stone)
    ent = max(1.2, col_h * 0.16)
    top = y0 + col_h + ent
    prims.box(m, 0, z_face - depth / 2, width + 0.6, depth, y0 + col_h, top, stone * 1.04)
    prims.box(m, 0, z_face - depth / 2, width + 0.2, depth - 0.2, y0, y0 + 0.5, stone * 0.92)          # stylobate
    if pediment:
        rise = width * 0.13
        z0, z1 = z_face - depth - 0.3, z_face
        prims.gable(m, -width / 2 - 0.3, width / 2 + 0.3, z0, z1, top, top + rise, stone * 1.06,
                    roof if roof is not None else stone, ridge_axis="z")
        top += rise
    return top


def drum_dome(m, cx, cz, r, y0, drum_h, dome_h, drum_col, dome_col, n=20, lantern=0.0, lantern_col=None,
              drum_sides=None):
    """A drum (optionally n-sided, e.g. 8 for an octagon) with a dome and an optional lantern of radius
    `lantern` x r. Returns the apex y."""
    prims.frustum(m, cx, cz, r, r, y0, y0 + drum_h, drum_sides or n, drum_col, cap=False)
    prims.frustum(m, cx, cz, r * 1.04, r * 1.04, y0 + drum_h - 0.5, y0 + drum_h, drum_sides or n, drum_col * 1.05,
                  cap=False)
    prims.dome(m, cx, cz, r, y0 + drum_h, dome_h, n, 4, dome_col)
    top = y0 + drum_h + dome_h
    if lantern:
        lr = r * lantern
        lc = lantern_col if lantern_col is not None else drum_col
        prims.frustum(m, cx, cz, lr, lr, top - dome_h * 0.06, top + lr * 1.6, 8, lc, cap=True)
        prims.frustum(m, cx, cz, lr * 1.1, 0.0, top + lr * 1.6, top + lr * 2.6, 8, dome_col)
        top += lr * 2.6
    return top


def tower(m, cx, cz, w, d, y0, y1, wall, cap="pyramid", cap_h=None, cap_col=None, belfry=True, yaw=0.0,
          openings=2):
    """Square tower from y0 to y1 with dark belfry openings near the top and a cap: pyramid | hip | spire |
    flat | battlement | dome. Returns the top y."""
    prims.box(m, cx, cz, w, d, y0, y1, wall, yaw=yaw)
    if belfry:
        h = min(6.0, (y1 - y0) * 0.16)
        for k in range(openings):
            ox = (k - (openings - 1) / 2) * w / (openings + 0.6)
            for sx, sz, ex, ez in ((0, -1, 1, 0), (0, 1, 1, 0), (-1, 0, 0, 1), (1, 0, 0, 1)):
                px = cx + sx * (w / 2 + 0.03) + ex * ox
                pz = cz + sz * (d / 2 + 0.03) + ez * ox
                hw = w / (openings + 0.6) * 0.32
                if sz:
                    m.quad((px - hw, y1 - h - 1, pz), (px + hw, y1 - h - 1, pz), (px + hw, y1 - 1.2, pz),
                           (px - hw, y1 - 1.2, pz), DARK, out=(0, 0, sz))
                else:
                    m.quad((px, y1 - h - 1, pz - hw), (px, y1 - h - 1, pz + hw), (px, y1 - 1.2, pz + hw),
                           (px, y1 - 1.2, pz - hw), DARK, out=(sx, 0, 0))
    cc = cap_col if cap_col is not None else wall
    ch = cap_h if cap_h is not None else max(w, d) * 0.6
    prims.box(m, cx, cz, w + 0.6, d + 0.6, y1 - 0.6, y1, wall * 1.06, yaw=yaw)                 # cornice
    if cap == "pyramid":
        prims.frustum(m, cx, cz, max(w, d) * 0.72, 0.0, y1, y1 + ch, 4, cc, phase=math.pi / 4 + yaw)
        return y1 + ch
    if cap == "hip":
        prims.frustum(m, cx, cz, max(w, d) * 0.74, max(w, d) * 0.18, y1, y1 + ch, 4, cc, phase=math.pi / 4 + yaw)
        return y1 + ch
    if cap == "spire":
        prims.frustum(m, cx, cz, max(w, d) * 0.62, 0.0, y1, y1 + ch, 8, cc)
        return y1 + ch
    if cap == "dome":
        prims.frustum(m, cx, cz, w * 0.42, w * 0.42, y1, y1 + ch * 0.35, 8, wall)
        prims.dome(m, cx, cz, w * 0.42, y1 + ch * 0.35, ch * 0.65, 10, 3, cc)
        return y1 + ch
    if cap == "battlement":
        for k in range(4):
            for s in (-1, 1):
                prims.box(m, cx + s * (w / 2 - 0.6), cz + (k - 1.5) * d / 4, 1.0, d / 8, y1, y1 + 1.4, wall)
                prims.box(m, cx + (k - 1.5) * w / 4, cz + s * (d / 2 - 0.6), w / 8, 1.0, y1, y1 + 1.4, wall)
        for sx in (-1, 1):
            for sz in (-1, 1):
                prims.frustum(m, cx + sx * (w / 2 - 0.7), cz + sz * (d / 2 - 0.7), 0.9, 0.0, y1, y1 + ch * 0.5, 4, wall)
        return y1 + 1.4
    return y1


def body_roof(m, poly, eave, rise, roof_col, wall_col, shape="hipped"):
    """A pitched roof (zone coords) on the whole footprint above the builder's flat-roofed body."""
    spec = {"shape": shape, "across": False, "direction": None, "roof_height": rise, "roof_angle": 30}
    Roof(poly, eave - 0.01, eave + rise, spec).add(m, roof_col, wall_col)


def steps(m, width, z0, depth, rise, n, colour):
    """A flight of n steps in local coords descending toward -z from z0 (top at y=rise)."""
    for k in range(n):
        y = rise * (n - k) / n
        prims.box(m, 0, z0 - depth * (k + 0.5) / n, width, depth / n, y - rise / n - 0.2, y, colour)


def wall_windows(m, a, b, y0, y1, out, bay=3.6, storey=4.0, w=1.3, h=2.2, colour=GLASS, margin=1.0,
                 arch=0.0, rows=None, max_rows=8, round_arch=False, proud=0.05):
    """A grid of dark window panes on the wall from a to b (local or zone (x, z) points), between heights
    y0..y1, set `proud` (5 cm) off the wall toward `out` (an outward (x, z) direction; a larger, less proud pane
    of the same grid behind it reads as a painted frame). One pane per bay x storey;
    `arch` > 0 adds a pointed head of that height (one more triangle), or with `round_arch` a semicircular head
    (Romanesque / Italianate; three triangles). Returns the pane count."""
    ax, az = a
    bx, bz = b
    L = math.hypot(bx - ax, bz - az)
    span = L - 2 * margin
    if span < w or y1 - y0 < h * 0.9:
        return 0
    n = max(1, int(span // bay))
    rows = rows or max(1, min(max_rows, int((y1 - y0) // storey)))
    ux, uz = (bx - ax) / L, (bz - az) / L
    on = math.hypot(*out) or 1.0
    ox, oz = out[0] / on * proud, out[1] / on * proud
    nrm = (out[0] / on, 0.0, out[1] / on)
    hw, hh = w / 2, min(h, (y1 - y0) / rows * 0.7) / 2
    for i in range(n):
        t = margin + (i + 0.5) * span / n
        px, pz = ax + ux * t + ox, az + uz * t + oz
        for r in range(rows):
            yc = y0 + (r + 0.5) * (y1 - y0) / rows
            p0 = (px - ux * hw, yc - hh, pz - uz * hw)
            p1 = (px + ux * hw, yc - hh, pz + uz * hw)
            p2 = (px + ux * hw, yc + hh, pz + uz * hw)
            p3 = (px - ux * hw, yc + hh, pz - uz * hw)
            m.quad(p0, p1, p2, p3, colour, out=nrm)
            if arch and round_arch:
                pts = [(px + ux * hw * math.cos(t), yc + hh + arch * math.sin(t), pz + uz * hw * math.cos(t))
                       for t in (math.pi, math.pi * 2 / 3, math.pi / 3, 0.0)]
                for q0, q1 in zip(pts, pts[1:]):
                    m.tri((px, yc + hh, pz), q0, q1, colour, out=nrm)
            elif arch:
                m.tri(p3, p2, (px, yc + hh + arch, pz), colour, out=nrm)
    return n * rows


def box_windows(m, cx, cz, bw, bd, y0, y1, faces="nsew", **kw):
    """wall_windows on the faces of an axis-aligned local box bw x bd (n = -z front, s = +z, w = -x, e = +x);
    keyword args (w, h, bay, ...) are the panes'."""
    x0, x1, z0, z1 = cx - bw / 2, cx + bw / 2, cz - bd / 2, cz + bd / 2
    sides = {"n": ((x0, z0), (x1, z0), (0, -1)), "s": ((x1, z1), (x0, z1), (0, 1)),
             "w": ((x0, z1), (x0, z0), (-1, 0)), "e": ((x1, z0), (x1, z1), (1, 0))}
    return sum(wall_windows(m, a, b, y0, y1, o, **kw) for f, (a, b, o) in sides.items() if f in faces)


def footprint_windows(m, poly, y0, y1, min_edge=5.0, skip=None, **kw):
    """wall_windows around a footprint polygon in zone coords (the builder's extruded landmark body), on every
    exterior edge at least `min_edge` long. `skip(mid_x, mid_z, out)` -> True leaves an edge blank (e.g. where a
    portico stands)."""
    from shapely.geometry.polygon import orient
    polys = getattr(poly, "geoms", [poly])
    total = 0
    for p in polys:
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < min_edge:
                continue
            out = ((bz - az) / L, -(bx - ax) / L)
            if skip and skip((ax + bx) / 2, (az + bz) / 2, out):
                continue
            total += wall_windows(m, (ax, az), (bx, bz), y0, y1, out, **kw)
    return total


def outline_parapet(m, poly, y, height, colour, keep=None, thick=0.35, proud=0.1, inner=True):
    """A parapet that follows a footprint's own outline (zone coords): on each exterior edge whose midpoint
    `keep(x, z)` accepts (all edges by default), an outer face set `proud` off the wall from y to y + height, its
    coping on top and the inner face `thick` inside. A bounding-box parapet overhangs any L-, T- or U-shaped
    footprint and floats in the air past its walls; this one cannot leave the outline by more than `proud`.
    inner=False draws only the outer face and the top: a plinth or base course against the wall."""
    from shapely.geometry.polygon import orient
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 0.5 or (keep is not None and not keep((ax + bx) / 2, (az + bz) / 2)):
                continue
            ox, oz = (bz - az) / L, -(bx - ax) / L
            o = ((ax + ox * proud, az + oz * proud), (bx + ox * proud, bz + oz * proud))
            i = ((ax - ox * thick, az - oz * thick), (bx - ox * thick, bz - oz * thick))
            y1 = y + height
            m.quad((o[0][0], y, o[0][1]), (o[1][0], y, o[1][1]), (o[1][0], y1, o[1][1]), (o[0][0], y1, o[0][1]),
                   colour, out=(ox, 0.0, oz))
            m.quad((o[0][0], y1, o[0][1]), (o[1][0], y1, o[1][1]), (i[1][0], y1, i[1][1]), (i[0][0], y1, i[0][1]),
                   colour * 1.04, out=(0.0, 1.0, 0.0))
            if inner:
                m.quad((i[1][0], y, i[1][1]), (i[0][0], y, i[0][1]), (i[0][0], y1, i[0][1]),
                       (i[1][0], y1, i[1][1]), colour * 0.92, out=(-ox, 0.0, -oz))


def fit_rect(lp, u0, u1, v0, v1, tol=0.8, step=0.5, min_size=4.0):
    """(u0, u1, v0, v1) pulled in, `step` metres at a time on the two sides meeting at any corner more than `tol`
    outside the local footprint `lp`, until every corner stands on it. For volumes placed from measured spans
    (a gable, a block) whose corners would otherwise hang in mid-air where the OSM outline runs inside them."""
    inside = lp.buffer(tol)
    for _ in range(80):
        bad = [(su, sv) for su, sv in ((0, 0), (1, 0), (1, 1), (0, 1))
               if not inside.contains(Point((u0, u1)[su], (v0, v1)[sv]))]
        if not bad:
            break
        for su, sv in bad:
            if u1 - u0 > min_size:
                u0, u1 = (u0 + step, u1) if su == 0 else (u0, u1 - step)
            if v1 - v0 > min_size:
                v0, v1 = (v0 + step, v1) if sv == 0 else (v0, v1 - step)
    return u0, u1, v0, v1


def dial(m, x, y, z, r, face_col, facing, rim_col=None, hand_col=DARK, n=12, hands=(10.2, 1.0)):
    """A round clock face in the plane z = const (local or zone coords) facing +z (facing 1) or -z (-1): an n-gon
    face, a rim ring in `rim_col` round it and the two hands (`hands` = (hour, minute) on a 12-hour dial).
    2n + 2n + 2 triangles."""
    pts = [(math.cos(2 * math.pi * k / n) * r, math.sin(2 * math.pi * k / n) * r) for k in range(n)]
    out = (0.0, 0.0, float(facing))
    zf, zr, zh = z + 0.02 * facing, z + 0.01 * facing, z + 0.05 * facing

    def tri(p0, p1, p2, c, zz):         # wound to face `facing`
        a, b, c_ = (x + p0[0], y + p0[1], zz), (x + p1[0], y + p1[1], zz), (x + p2[0], y + p2[1], zz)
        m.tri(*((a, b, c_) if facing < 0 else (a, c_, b)), c, out=out)
    for p0, p1 in zip(pts, pts[1:] + pts[:1]):
        tri((0.0, 0.0), p0, p1, face_col, zf)
        if rim_col is not None:
            q0, q1 = (p0[0] * 1.18, p0[1] * 1.18), (p1[0] * 1.18, p1[1] * 1.18)
            tri(p0, q0, q1, rim_col, zr)
            tri(p0, q1, p1, rim_col, zr)
    for hour, length in ((hands[0] / 12, 0.55), (hands[1] / 12, 0.85)):
        a = math.pi / 2 - 2 * math.pi * hour
        ux, uy = math.cos(a), math.sin(a)
        wx, wy = -uy * r * 0.06, ux * r * 0.06
        tri((wx, wy), (ux * r * length, uy * r * length), (-wx, -wy), hand_col, zh)


def dormers(poly, eave, ridge, shape, roof_col, front_col, glass, spacing=5.5, width=1.6, across=False, skip=()):
    """Gabled dormers along the long eaves of a gabled or hipped roof over a boxy footprint (Harvard's Georgian
    dorms: a row of white-fronted dormers in the slate), laid out like campus_buildings.Roof (ridge along the long
    axis, or across it with across=True). Each dormer stands on the slope a quarter of the way up: a front wall
    in `front_col` with a sash (a `front_col` frame round a `glass` pane), slate cheeks and a little gable roof
    in `roof_col` running back into the slope (13 triangles). None on a footprint that is not boxy, on a short
    roof, or along an eave whose mid-point lies in one of `skip` (party walls). Returns a Mesh."""
    import shapely
    from zone_common import Mesh as _Mesh
    m = _Mesh()
    rect = poly.minimum_rotated_rectangle
    rise = ridge - eave
    if rect.geom_type != "Polygon" or poly.area < 0.85 * rect.area or rise < 1.2:
        return m
    axis, cross = axes(poly)
    if across:
        axis, cross = cross, -axis
    pts = np.asarray(poly.exterior.coords)
    along, acr = pts @ axis, pts @ cross
    a0, a1 = float(along.min()), float(along.max())
    low, high = float(acr.min()), float(acr.max())
    half = (high - low) / 2
    run = half if shape == "gabled" else min(half, 2 * poly.area / poly.length * 0.48)
    if half < 3.0 or run < 2.0:
        return m
    end_in = 2.2 + (run if shape == "hipped" else 0.0)          # clear of the hips and the gable ends
    n = int((a1 - a0 - 2 * end_in) // spacing)
    if n < 1:
        return m
    slope = rise / run
    hf = min(1.7, rise * 0.45)                                   # the front wall's height
    peak = min(0.75, width * 0.45)

    def P(a, c, y):
        x, z = axis * a + cross * c
        return (float(x), float(y), float(z))

    for side in (-1.0, 1.0):
        edge = high if side > 0 else low
        mid_a = (a0 + a1) / 2
        ex, ez = axis * mid_a + cross * edge
        if any(g is not None and shapely.intersects_xy(g.buffer(0.3), float(ex), float(ez)) for g in skip):
            continue
        out = (float(cross[0] * side), 0.0, float(cross[1] * side))
        cf = edge - side * run * 0.25                            # the front face, a quarter up the slope
        y0 = eave + rise * 0.25
        cb = cf - side * hf / slope                              # where the cheeks meet the slope
        cr = cf - side * (hf + peak) / slope                     # where the dormer ridge meets the slope
        span = (a1 - a0 - 2 * end_in) / n
        for k in range(n):
            a = a0 + end_in + (k + 0.5) * span
            l, r = (a - width / 2, a + width / 2) if side > 0 else (a + width / 2, a - width / 2)
            m.quad(P(l, cf, y0), P(r, cf, y0), P(r, cf, y0 + hf), P(l, cf, y0 + hf), front_col, out=out)
            m.tri(P(a, cf, y0 + hf + peak), P(l, cf, y0 + hf), P(r, cf, y0 + hf), front_col, out=out)
            for e in (l, r):                                     # slate cheeks
                o = (float(axis[0] * (e - a)), 0.0, float(axis[1] * (e - a)))
                m.tri(P(e, cf, y0), P(e, cf, y0 + hf), P(e, cb, y0 + hf), roof_col, out=o)
            for e in (l, r):                                     # the gable roof back into the slope
                o = (float(axis[0] * (e - a)), 1.0, float(axis[1] * (e - a)))
                m.quad(P(e, cf + side * 0.15, y0 + hf - 0.08), P(e, cb, y0 + hf - 0.08), P(a, cr, y0 + hf + peak),
                       P(a, cf + side * 0.15, y0 + hf + peak), roof_col, out=o)
            fo = cf + side * 0.05                                # the sash: frame and pane
            for w_, h_, c_, d_ in ((width * 0.62, hf * 0.78, front_col * 1.04, fo), (width * 0.46, hf * 0.62, glass, fo + side * 0.03)):
                yl = y0 + (hf - h_) / 2 + 0.05
                ll, rr = (a - w_ / 2, a + w_ / 2) if side > 0 else (a + w_ / 2, a - w_ / 2)
                m.quad(P(ll, d_, yl), P(rr, d_, yl), P(rr, d_, yl + h_), P(ll, d_, yl + h_), c_, out=out)
    return m


def wall_gables(poly, eave, ridge, wall_col, roof_col, glass, spacing=11.0, width=6.5, across=False, skip=()):
    """Cross gables rising out of the long walls of a gabled range (Jacobean / Collegiate Gothic: the Penn Quad's
    brick gable bays every few windows), laid out like campus_buildings.Roof (ridge along the long axis, or across
    it with across=True). Each is a wall triangle flush with the facade from the eave to a steep apex, with a
    window in it, and two roof slopes running back from the facade into the main slope (the valley lines lie on
    it): 5 triangles. None on a footprint far from boxy, on a shallow roof, along an eave whose mid-point lies in
    one of `skip` (party walls), or where the wall is not on the eave line (a notch or a wing on a ragged range,
    whose roof stands above the eave there). Returns a Mesh."""
    import shapely
    from zone_common import Mesh as _Mesh
    m = _Mesh()
    rect = poly.minimum_rotated_rectangle
    rise = ridge - eave
    if rect.geom_type != "Polygon" or poly.area < 0.6 * rect.area or rise < 2.0:
        return m
    axis, cross = axes(poly)
    if across:
        axis, cross = cross, -axis
    pts = np.asarray(poly.exterior.coords)
    along, acr = pts @ axis, pts @ cross
    a0, a1 = float(along.min()), float(along.max())
    low, high = float(acr.min()), float(acr.max())
    half = (high - low) / 2
    end_in = 3.0
    n = int((a1 - a0 - 2 * end_in) // spacing)
    if n < 1 and a1 - a0 >= width + 2 * end_in - 0.5:   # a short unit between party walls: one gable, centred
        n = 1
    if half < 3.0 or n < 1:
        return m
    slope = rise / half
    gh = min(width * 0.8, rise * 0.9)                     # steeper than the main roof, below its ridge

    def P(a, c, y):
        x, z = axis * a + cross * c
        return (float(x), float(y), float(z))

    span = (a1 - a0 - 2 * end_in) / n
    ring = poly.exterior
    tol = max(1.6, half * 0.5)                            # how far a wall may sit in from the eave line

    def wall(a, edge, side):
        """Cross position of the wall at `a` on this side, if it lies within `tol` of the eave line."""
        hit = ring.intersection(shapely.LineString([P(a, edge + side, 0)[::2], P(a, edge - side * tol, 0)[::2]]))
        cs = [float(c) for q in getattr(hit, "geoms", [hit]) if not q.is_empty for c in np.asarray(q.coords) @ cross]
        return (max(cs) if side > 0 else min(cs)) if cs else None

    for side in (-1.0, 1.0):
        edge = high if side > 0 else low
        out = (float(cross[0] * side), 0.0, float(cross[1] * side))
        for k in range(n):
            a = a0 + end_in + (k + 0.5) * span
            l, r = (a - width / 2, a + width / 2) if side > 0 else (a + width / 2, a - width / 2)
            cl, ca, cr = (wall(e, edge, side) for e in (l, a, r))
            if cl is None or ca is None or cr is None or abs(ca - (cl + cr) / 2) > 0.3:
                continue                                  # a notch, a corner or a jog under this gable
            ex, ez = axis * a + cross * ca
            if any(g is not None and shapely.intersects_xy(g.buffer(0.3), float(ex), float(ez)) for g in skip):
                continue                                  # a party wall
            # a wall set in from the eave line (a ragged range under one roof) meets the roof that much higher
            # up the slope: the gable rises from there, its apex kept below the ridge
            yl, ya, yr = (eave + side * (edge - c) * slope for c in (cl, ca, cr))
            top = min(ya + gh, ridge - 0.6)
            if top - max(yl, yr) < 1.5:
                continue
            cb = edge - side * (top - eave) / slope           # where its ridge runs into the main slope
            if not poly.contains(shapely.LineString([P(a, ca - side * 0.3, 0)[::2], P(a, cb - side * 0.3, 0)[::2]])):
                continue
            fl, fa, fr = (c + side * 0.04 for c in (cl, ca, cr))
            m.tri(P(l, fl, yl - 0.05), P(r, fr, yr - 0.05), P(a, fa, top), wall_col, out=out)
            for e, fe, ye in ((l, fl, yl), (r, fr, yr)):
                o = (float(axis[0] * (e - a)), 1.0, float(axis[1] * (e - a)))
                m.tri(P(e, fe + side * 0.25, ye - 0.12), P(a, fa + side * 0.25, top + 0.1), P(a, cb, top),
                      roof_col, out=o)
            ww, wh = width * 0.26, (top - ya) * 0.42
            ll, rr = (a - ww / 2, a + ww / 2) if side > 0 else (a + ww / 2, a - ww / 2)
            y0 = ya + (top - ya) * 0.14
            m.quad(P(ll, fa + side * 0.03, y0), P(rr, fa + side * 0.03, y0), P(rr, fa + side * 0.03, y0 + wh),
                   P(ll, fa + side * 0.03, y0 + wh), glass, out=out)
    return m


def stepped_gables(poly, eave, ridge, colour, steps=4, above=0.8, thick=0.5, across=False, cap_colour=None,
                   skip=()):
    """Crow-stepped gable parapets (Jacobean / Flemish ranges: the Penn Quad) on the two ends of a gabled roof
    over `poly` (zone coords, ridge along the footprint's long axis as campus_buildings.Roof lays it, or across
    it with across=True). Each end gets a wall slab `thick` m deep whose top climbs in `steps` steps a side
    `above` m over the roof slope to a capped block over the ridge. An end whose mid-point lies in one of the
    `skip` geometries (the hidden party-wall spans the builder computed for this part) gets none: it abuts the
    next range. Returns a Mesh (~74 triangles a gable at 4 steps)."""
    import shapely
    from zone_common import Mesh as _Mesh
    axis, cross = axes(poly)
    if across:
        axis, cross = cross, -axis
    pts = np.asarray(poly.exterior.coords)
    along, acr = pts @ axis, pts @ cross
    low, high = float(acr.min()), float(acr.max())
    mid, half = (low + high) / 2, (high - low) / 2
    rise = ridge - eave
    m = _Mesh()
    if half < 1.0 or rise < 0.5:
        return m
    cap = cap_colour if cap_colour is not None else colour * 1.06
    sw = half / (steps + 0.5)
    # the stepped profile as (c0, c1, y) segments across the gable, outer steps first, the ridge block between
    segs = []
    for k in range(steps):
        y = eave + rise * (k + 1) / (steps + 1) + above
        segs.append((low + k * sw, low + (k + 1) * sw, y))
    top = ridge + above + 0.4
    segs.append((low + steps * sw, high - steps * sw, top))
    for k in reversed(range(steps)):
        y = eave + rise * (k + 1) / (steps + 1) + above
        segs.append((high - (k + 1) * sw, high - k * sw, y))

    def roof_y(c):
        return eave + rise * max(0.0, 1 - abs(c - mid) / half)

    for end, sgn in ((float(along.min()), -1.0), (float(along.max()), 1.0)):
        ex, ez = axis * end + cross * mid
        if any(g is not None and shapely.intersects_xy(g.buffer(0.3), float(ex), float(ez)) for g in skip):
            continue                                   # a party wall: the neighbouring range carries on
        a_out, a_in = end + sgn * 0.03, end - sgn * thick

        def P(a, c, y):
            x, z = axis * a + cross * c
            return (float(x), float(y), float(z))

        n_out = (float(axis[0] * sgn), 0.0, float(axis[1] * sgn))
        n_in = (-n_out[0], 0.0, -n_out[2])
        for i, (c0, c1, y) in enumerate(segs):
            m.quad(P(a_out, c0, eave), P(a_out, c1, eave), P(a_out, c1, y), P(a_out, c0, y), colour, out=n_out)
            yb = min(roof_y(c0), roof_y(c1)) - 0.2
            if y > yb:
                m.quad(P(a_in, c0, yb), P(a_in, c1, yb), P(a_in, c1, y), P(a_in, c0, y), colour, out=n_in)
            m.quad(P(a_out, c0, y), P(a_out, c1, y), P(a_in, c1, y), P(a_in, c0, y), cap, out=(0, 1, 0))
            if i + 1 < len(segs):                      # the riser between this step and the next
                y2 = segs[i + 1][2]
                ylo, yhi = min(y, y2), max(y, y2)
                face = (-float(cross[0]), 0.0, -float(cross[1])) if y2 < y else (float(cross[0]), 0.0, float(cross[1]))
                m.quad(P(a_out, c1, ylo), P(a_in, c1, ylo), P(a_in, c1, yhi), P(a_out, c1, yhi), colour, out=face)
        for c, face in ((low, (-float(cross[0]), 0.0, -float(cross[1]))), (high, (float(cross[0]), 0.0, float(cross[1])))):
            m.quad(P(a_out, c, eave), P(a_in, c, eave), P(a_in, c, segs[0][2]), P(a_out, c, segs[0][2]), colour, out=face)
    return m
