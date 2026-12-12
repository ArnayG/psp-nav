"""Princeton University landmark models (`type: model` in tools/campuses/princeton.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only).
Colours come from the street photos (the 3D aerials over-saturate). Window panes are the smallest faces, so a
landmark's far crown (`far_decoration_max`) keeps its roofs and towers and drops them first.
  nassau_hall   Nassau Hall (1756): a long three-storey block of brown sandstone under a slate hip, the central
                pavilion with a pediment on the front lawn side, the Faculty Room wing to Cannon Green under its own
                gable, rows of white-framed sash windows, and the white cupola (octagonal belfry, dark dome) on the
                ridge.
  chapel        Princeton University Chapel (1928): cross-plan Gothic nave in pale buff sandstone, low aisles,
                a tall clerestory under a steep grey slate gable, the transept gables, the west front's great
                window between pinnacled octagonal turrets, buttress pinnacles along the aisles.
  blair         Blair Hall (1897): the long collegiate Gothic range under steep slate hips, with Blair Arch, the
                square gate tower at its east end over the mapped passage (the great pointed arch open right
                through it, belfry lancets, the clock, a battlemented top with octagonal corner turrets).
  holder        Holder Hall (1910): courtyard ranges in grey-brown rubble under steep slate hips with brick
                chimneys, and Holder Tower at the north-east corner (buttressed, lancets, pinnacled parapet).
  east_pyne     East Pyne (1897): the brownstone Gothic quad round its courtyard, slate hips, a square corner
                tower with a battlemented top.
"""
import math

import numpy as np
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from campus_buildings import Roof, axes
from models import prims
from models.campus_kit import DARK, GLASS, Frame, col, dial, fit_rect, footprint_windows, wall_windows
from zone_common import Mesh


# --- shared helpers ---------------------------------------------------------------------------------------------

MOTTLE = {"amp": 0.10, "warm": 0.05, "scale_m": 3.0}     # the campus style's wall_mottle (fieldstone patchwork)


def mottle_stone(m, stones, params):
    """The campus wall mottling (campus_buildings.mottle) on a model's own stone faces, the triangles in one of
    the `stones` colours, so a tower reads as the same fieldstone as the range walls the builder mottles."""
    from campus_buildings import mottle
    P, C, _ = m.arrays()
    if not len(P):
        return m
    mask = np.zeros(len(P), bool)
    for s in stones:
        mask |= np.all(np.abs(C - np.asarray(s, float)) < 1e-6, axis=(1, 2))
    if mask.any():
        C[mask] = mottle(P[mask], C[mask], params.get("mottle", MOTTLE))
    return m


def _local(f, poly):
    """The footprint in the Frame's local coordinates (x right, z back; front = -z)."""
    th = math.radians(f.yaw)
    c, s = math.cos(th), math.sin(th)

    def tl(x, z):
        dx, dz = x - f.cx, z - f.cz
        return dx * c + dz * s, -dx * s + dz * c

    p = poly if poly.geom_type == "Polygon" else max(poly.geoms, key=lambda g: g.area)
    return Polygon([tl(*q) for q in p.exterior.coords], [[tl(*q) for q in r.coords] for r in p.interiors])


def hip(m, x0, x1, z0, z1, y0, rise, roof_col, inset=None):
    """A hipped roof on the local rectangle [x0,x1] x [z0,z1] from y0, ridge along the longer side."""
    w, d = x1 - x0, z1 - z0
    r = inset if inset is not None else min(w, d) / 2
    y1 = y0 + rise
    if w >= d:
        zc = (z0 + z1) / 2
        a, b = (x0 + r, y1, zc), (x1 - r, y1, zc)
        m.quad((x0, y0, z0), (x1, y0, z0), b, a, roof_col, out=(0, 1, -1))
        m.quad((x1, y0, z1), (x0, y0, z1), a, b, roof_col, out=(0, 1, 1))
        m.tri((x0, y0, z1), (x0, y0, z0), a, roof_col, out=(-1, 1, 0))
        m.tri((x1, y0, z0), (x1, y0, z1), b, roof_col, out=(1, 1, 0))
    else:
        xc = (x0 + x1) / 2
        a, b = (xc, y1, z0 + r), (xc, y1, z1 - r)
        m.quad((x0, y0, z1), (x0, y0, z0), a, b, roof_col, out=(-1, 1, 0))
        m.quad((x1, y0, z0), (x1, y0, z1), b, a, roof_col, out=(1, 1, 0))
        m.tri((x0, y0, z0), (x1, y0, z0), a, roof_col, out=(0, 1, -1))
        m.tri((x1, y0, z1), (x0, y0, z1), b, roof_col, out=(0, 1, 1))


def range_roof(m, poly, eave, rise, roof_col, wall_col):
    """Steep slate hips over a range or courtyard footprint (zone coords): the campus Roof's hip is a distance
    field from the walls, so every wing gets its own ridge and a courtyard its inner slopes."""
    spec = {"shape": "hipped", "across": False, "direction": None, "roof_height": rise, "roof_angle": 50}
    for p in getattr(poly, "geoms", [poly]):
        r = Roof(p, eave - 0.01, eave + rise, spec)
        r.rise, r.eave = rise, eave
        r.add(m, roof_col, wall_col)


def chimneys(m, poly, eave, rise, colour, spacing=16.0, w=1.0, d=1.7, above=1.8):
    """Brick chimney stacks along the range ridges (zone coords), on the footprint's medial line."""
    for p in getattr(poly, "geoms", [poly]):
        inner = p.buffer(-(2 * p.area / p.length) * 0.42)
        for q in getattr(inner, "geoms", [inner]):
            if q.is_empty or q.length < 2:
                continue
            ring = q.exterior
            n = max(1, int(ring.length / 2 / spacing))
            for k in range(n):
                pt = ring.interpolate((k + 0.5) / n * ring.length / 2 * 2, normalized=False)
                prims.box(m, pt.x, pt.y, w, d, eave + rise * 0.5, eave + rise + above, colour)


def range_dormers(m, poly, eave, rise, stone, slate, trim, spacing=7.0, width=3.0, front_h=2.6, peak=1.7):
    """Collegiate Gothic wall dormers on range_roof's hips (zone coords): every `spacing` m round each ring of the
    footprint, the courtyard's included, a steep stone gable rising off the wall face in the wall `stone` with a
    `trim` mullioned light, slate cheeks and a slate gable roof running back into the slope (13 triangles each).
    The hip is a distance field, so a dormer stands only where its wall is the nearest one all the way back to
    its ridge (clear of the hips, valleys and the short jogs of a ragged range); a blocked spot tries a little
    either way along the wall."""
    import shapely
    for p in getattr(poly, "geoms", [poly]):
        run = Roof(p, eave - 0.01, eave + rise, {"shape": "hipped", "across": False, "direction": None,
                                                 "roof_height": rise, "roof_angle": 50}).run
        if rise < 2.0 or run < 2.5:
            continue
        slope = rise / run
        cf = 0.3                                                         # the front just in from the wall face
        k = min(1.0, (0.92 * run - cf) * slope / (front_h + peak))      # the dormer ridge stays on the slope
        hf, pk = front_h * k, peak * k
        w = width * min(1.0, k * 1.2)
        cb, cr = cf + hf / slope, cf + (hf + pk) / slope
        y0 = eave + cf * slope
        bound = p.boundary
        op = orient(p, sign=1.0)
        for ring in [op.exterior, *op.interiors]:
            pts = np.asarray(ring.coords)
            seg = np.hypot(*np.diff(pts, axis=0).T)
            ends = np.concatenate([[0.0], np.cumsum(seg)])
            n = int(ends[-1] // spacing)
            for i in range(n):
                for shift in (0.0, 0.3, -0.3):
                    at = ((i + 0.5 + shift) * ends[-1] / n) % ends[-1]
                    j = min(int(np.searchsorted(ends, at, side="right")) - 1, len(seg) - 1)
                    L, s = seg[j], at - ends[j]
                    if s - w / 2 < 0.2 or s + w / 2 > L - 0.2:
                        continue
                    a0 = pts[j]
                    t = (pts[j + 1] - a0) / L
                    inn = np.array([-t[1], t[0]])             # into the roof (holes run clockwise: into the range)
                    probe = [(q, c) for q in (s - w / 2, s, s + w / 2) for c in (cf, cb, cr)]
                    xy = np.array([a0 + t * q + inn * c for q, c in probe])
                    d = shapely.distance(bound, shapely.points(xy))
                    if (shapely.contains_xy(p, xy[:, 0], xy[:, 1]).all() and
                            np.all(np.abs(d - np.array([c for _, c in probe])) < 0.3)):
                        _dormer(m, a0, t, inn, s, w, cf, cb, cr, eave, y0, hf, pk, stone, slate, trim)
                        break


def _dormer(m, a0, t, inn, s, w, cf, cb, cr, eave, y0, hf, pk, stone, slate, trim):
    def P(q, c, y):
        x, z = a0 + t * q + inn * c
        return (float(x), float(y), float(z))

    out = (float(-inn[0]), 0.0, float(-inn[1]))
    l, r = s - w / 2, s + w / 2
    m.quad(P(l, cf, eave), P(r, cf, eave), P(r, cf, y0 + hf), P(l, cf, y0 + hf), stone, out=out)
    m.tri(P(s, cf, y0 + hf + pk), P(l, cf, y0 + hf), P(r, cf, y0 + hf), stone, out=out)
    for e in (l, r):                                     # slate cheeks
        o = (float(t[0] * (e - s)), 0.0, float(t[1] * (e - s)))
        m.tri(P(e, cf, y0), P(e, cf, y0 + hf), P(e, cb, y0 + hf), slate, out=o)
    for e in (l, r):                                     # the gable roof back into the slope
        o = (float(t[0] * (e - s)), 1.0, float(t[1] * (e - s)))
        m.quad(P(e, cf - 0.15, y0 + hf - 0.08), P(e, cb, y0 + hf - 0.08), P(s, cr, y0 + hf + pk),
               P(s, cf - 0.15, y0 + hf + pk), slate, out=o)
    for w_, h_, c_, dc in ((w * 0.62, hf * 0.8, trim, 0.05), (w * 0.46, hf * 0.66, GLASS * 0.8, 0.08)):
        yl = y0 + (hf - h_) / 2 + 0.05
        m.quad(P(s - w_ / 2, cf - dc, yl), P(s + w_ / 2, cf - dc, yl), P(s + w_ / 2, cf - dc, yl + h_),
               P(s - w_ / 2, cf - dc, yl + h_), c_, out=out)


def corner(poly, bearing_deg, size):
    """Centre of the footprint's end toward a compass bearing: the centroid of the part within `size` m of its
    extreme point in that direction (zone coords: x east, z south)."""
    ux, uz = math.sin(math.radians(bearing_deg)), -math.cos(math.radians(bearing_deg))
    pts = np.asarray(poly.exterior.coords if poly.geom_type == "Polygon" else
                     max(poly.geoms, key=lambda g: g.area).exterior.coords)
    score = pts @ np.array([ux, uz])
    top = score.max()
    big = 1000.0
    # a half-plane polygon {p . u >= top - size}
    px, pz = -uz, ux
    o = np.array([ux, uz]) * (top - size)
    half = Polygon([o + np.array([px, pz]) * big, o - np.array([px, pz]) * big,
                    o - np.array([px, pz]) * big + np.array([ux, uz]) * big,
                    o + np.array([px, pz]) * big + np.array([ux, uz]) * big])
    cut = poly.intersection(half)
    c = cut.centroid if not cut.is_empty else poly.centroid
    return c.x, c.y


def lancets(m, a, b, y0, y1, out, n, w, colour=GLASS):
    """n pointed windows evenly along the wall a->b (local or zone (x, z)), y0..y1 plus a lancet head."""
    ax, az = a
    bx, bz = b
    L = math.hypot(bx - ax, bz - az)
    if L < w:
        return
    ux, uz = (bx - ax) / L, (bz - az) / L
    on = math.hypot(*out)
    ox, oz = out[0] / on * 0.06, out[1] / on * 0.06
    nrm = (out[0] / on, 0.0, out[1] / on)
    for k in range(n):
        t = L * (k + 0.5) / n
        cx, cz = ax + ux * t + ox, az + uz * t + oz
        l = (cx - ux * w / 2, cz - uz * w / 2)
        r = (cx + ux * w / 2, cz + uz * w / 2)
        m.quad((l[0], y0, l[1]), (r[0], y0, r[1]), (r[0], y1, r[1]), (l[0], y1, l[1]), colour, out=nrm)
        m.tri((l[0], y1, l[1]), (r[0], y1, r[1]), (cx, y1 + w * 0.85, cz), colour, out=nrm)


def open_gate(t, w, d, y0, top, aw, ah, ay, stone, trim):
    """The tower body with a see-through pointed gate arch along local z (Blair Arch): two piers either side of
    the passage, the pointed vault over it (its soffit faces in and down), the spandrels round the arch head on
    both faces, a stone plinth under the passage floor when the arch stands above the model ground, the stone
    jambs and the arch-head moulding. Nothing closes the passage: the builder cuts the colliders along the mapped
    path through it. Returns the height where the solid tower above the gate starts."""
    ys, apex = ay + ah, ay + ah + aw * 0.55
    yl = apex + 1.0
    for sx in (-1, 1):                                  # the piers
        pw = (w - aw) / 2
        prims.box(t, sx * (aw / 2 + pw / 2), 0, pw, d, y0, yl, stone, top=False)
    if ay > y0 + 0.05:                                  # the passage floor on its plinth
        prims.box(t, 0, 0, aw, d + 0.2, y0, ay, stone * 0.9)
    for sx in (-1, 1):                                  # the pointed vault, faces into the passage
        a0, a1 = (sx * aw / 2, ys, -d / 2), (sx * aw / 2, ys, d / 2)
        b0, b1 = (0.0, apex, -d / 2), (0.0, apex, d / 2)
        t.quad(a0, a1, b1, b0, stone * 0.62, out=(-sx, -0.6, 0))
    for sz in (-1, 1):
        z = sz * d / 2
        for sx in (-1, 1):                              # spandrels: the face above the springing, beside the head
            t.quad((sx * aw / 2, ys, z), (0.0, apex, z), (0.0, yl, z), (sx * aw / 2, yl, z), stone, out=(0, 0, sz))
            zt = sz * (d / 2 + 0.06)                    # jambs and the moulding round the head
            xa, xb = sx * aw / 2, sx * (aw / 2 + 0.55)
            t.quad((xa, ay, zt), (xb, ay, zt), (xb, ys, zt), (xa, ys, zt), trim, out=(0, 0, sz))
            t.quad((xa, ys, zt), (xb, ys, zt), (0.0, apex + 0.6, zt), (0.0, apex, zt), trim, out=(0, 0, sz))
    return yl


def banded_turret(t, tx, tz, r, y0, y1, stone, trim, face=(0, -1), band_m=6.0, patches=None, plain=False):
    """Blair Arch's tall octagonal stair turret: the fieldstone shaft in bands (so the campus mottle has
    vertices to vary over), limestone quoins up its eight arrises, two limestone string courses, slit windows
    on its outward faces, a corbelled crown with a battlemented parapet of four merlons. `plain`: the courtyard
    pair, seen far less, has a two-band shaft and no slits."""
    ph = math.pi / 8
    ring = [(tx + math.cos(ph + k * math.pi / 4) * r, tz + math.sin(ph + k * math.pi / 4) * r) for k in range(8)]
    nb = 2 if plain else max(2, round((y1 - y0) / band_m))
    ys = [y0 + (y1 - y0) * i / nb for i in range(nb + 1)]
    for k in range(8):
        (ax, az), (bx, bz) = ring[k], ring[(k + 1) % 8]
        out = ((ax + bx) / 2 - tx, 0.0, (az + bz) / 2 - tz)
        for j, (ya, yb) in enumerate(zip(ys[:-1], ys[1:])):    # patchy fieldstone: each panel one of `patches`
            c = patches[(k * 5 + j * 3 + (k * j) % 3) % len(patches)] if patches else stone
            t.quad((ax, ya, az), (bx, ya, bz), (bx, yb, bz), (ax, yb, az), c, out=out)
    for k in range(8):                                  # limestone quoins on the arrises
        ax, az = ring[k]
        rx, rz = (ax - tx) / r, (az - tz) / r
        px, pz = -rz * 0.2, rx * 0.2
        ox, oz = ax + rx * 0.04, az + rz * 0.04
        t.quad((ox - px, y0, oz - pz), (ox + px, y0, oz + pz), (ox + px, y1, oz + pz), (ox - px, y1, oz - pz), trim,
               out=(rx, 0.0, rz))
    for f in (0.36, 0.72):                              # string courses
        yc = y0 + (y1 - y0) * f
        prims.frustum(t, tx, tz, r * 1.06, r * 1.06, yc, yc + 0.35, 8, trim, cap=False, phase=ph)
    fx, fz = face                                       # slit windows on the three faces looking out of the corner
    for k in range(8):
        a = ph + (k + 0.5) * math.pi / 4
        dx, dz = math.cos(a), math.sin(a)
        if plain or dx * fx + dz * fz < 0.35:
            continue
        (ax, az), (bx, bz) = ring[k], ring[(k + 1) % 8]
        mx, mz = (ax + bx) / 2 + dx * 0.05, (az + bz) / 2 + dz * 0.05
        ux, uz = (bx - ax) * 0.18, (bz - az) * 0.18
        for f in (0.24, 0.52, 0.84):
            yw = y0 + (y1 - y0) * f
            t.quad((mx - ux, yw, mz - uz), (mx + ux, yw, mz + uz), (mx + ux, yw + 1.3, mz + uz),
                   (mx - ux, yw + 1.3, mz - uz), DARK, out=(dx, 0.0, dz))
    prims.frustum(t, tx, tz, r, r * 1.14, y1 - 0.8, y1, 8, stone, cap=False, phase=ph)     # corbelled crown
    prims.frustum(t, tx, tz, r * 1.14, r * 1.14, y1, y1 + 1.0, 8, trim, cap=True, phase=ph)
    for k in range(0, 8, 2):                            # merlons on alternate faces, the crenels between
        a = ph + (k + 0.5) * math.pi / 4
        prims.box(t, tx + math.cos(a) * r * 1.06, tz + math.sin(a) * r * 1.06, 1.1, 1.1, y1 + 1.0, y1 + 2.0, trim,
                  yaw=a)


def gate_front(t, w, d, sz, y_gate, top, fr, trim, clock=True):
    """Blair Arch's gate front between its turrets (face z = sz * d / 2): limestone ashlar from the arch head to
    the parapet, the great mullioned window (two tiers of four lights) over the arch, a string course, the clock
    (campus_kit.dial) between paired lights under the parapet."""
    from models.campus_kit import dial
    z = sz * (d / 2 + 0.03)
    x0, x1 = -(w / 2 - fr * 0.9), w / 2 - fr * 0.9
    out = (0.0, 0.0, float(sz))
    t.quad((x0, y_gate - 1.0, z), (x1, y_gate - 1.0, z), (x1, top - 0.5, z), (x0, top - 0.5, z), trim, out=out)
    zw = sz * (d / 2 + 0.07)
    wy0 = y_gate + 1.4
    wy1 = min(wy0 + 5.2, top - 9.0)
    hw = min(2.6, (x1 - x0) * 0.34)
    t.quad((-hw - 0.3, wy0 - 0.3, zw - sz * 0.02), (hw + 0.3, wy0 - 0.3, zw - sz * 0.02),
           (hw + 0.3, wy1 + 0.5, zw - sz * 0.02), (-hw - 0.3, wy1 + 0.5, zw - sz * 0.02), trim * 1.08, out=out)
    mid = (wy0 + wy1) / 2
    for ya, yb in ((wy0, mid - 0.15), (mid + 0.15, wy1)):
        for k in range(4):
            xa = -hw + 2 * hw * k / 4 + 0.12
            xb = -hw + 2 * hw * (k + 1) / 4 - 0.12
            t.quad((xa, ya, zw), (xb, ya, zw), (xb, yb, zw), (xa, yb, zw), GLASS, out=out)
    ys = wy1 + 1.2
    t.quad((x0, ys, zw), (x1, ys, zw), (x1, ys + 0.35, zw), (x0, ys + 0.35, zw), trim * 1.12, out=out)
    if clock:
        cy = top - 4.6
        dial(t, 0.0, cy, zw, 1.25, trim * 1.25, sz, rim_col=DARK * 1.4)
        for sx in (-1, 1):
            for k in (0, 1):
                xa = sx * (2.0 + k * 0.9)
                xb = xa + sx * 0.7
                lo, hi = (xa, xb) if sx > 0 else (xb, xa)
                t.quad((lo, cy - 1.1, zw), (hi, cy - 1.1, zw), (hi, cy + 0.9, zw), (lo, cy + 0.9, zw), GLASS, out=out)


def gothic_tower(m, cx, cz, w, d, y0, top, stone, trim, yaw=0.0, turret_h=4.0, lancet_rows=2, arch=None,
                 buttress=True, arch_y0=None, front_turrets=0.0, clock=False, open_arch=False, turret_stones=None):
    """Square collegiate Gothic tower (local coords around (cx, cz), turned by yaw): belfry lancets on each
    face, a battlemented parapet and octagonal corner turrets with pinnacles. `arch` = (width, height) cuts a
    dark gate arch through the front and back faces; with `open_arch` the gate is a real see-through passage
    (open_gate)."""
    t = Mesh()
    gate_top = None
    if arch and open_arch:
        body_y0 = gate_top = open_gate(t, w, d, y0, top, arch[0], arch[1], arch_y0 if arch_y0 is not None else y0, stone, trim)
        prims.box(t, 0, 0, w, d, body_y0, top, stone)
        t.quad((-w / 2, body_y0, -d / 2), (-w / 2, body_y0, d / 2), (w / 2, body_y0, d / 2), (w / 2, body_y0, -d / 2),
               stone * 0.6, out=(0, -1, 0))             # the ceiling over the vault (seen only from inside)
        arch = None
    else:
        prims.box(t, 0, 0, w, d, y0, top, stone)
    if buttress:
        for sx in (-1, 1):
            for sz in (-1, 1):
                prims.box(t, sx * (w / 2 + 0.35), sz * (d / 2 + 0.35), 1.1, 1.1, y0, top - 6.0, stone * 0.97)
    for (a, b, o) in (((-w / 2, -d / 2), (w / 2, -d / 2), (0, -1)), ((w / 2, d / 2), (-w / 2, d / 2), (0, 1)),
                      ((-w / 2, d / 2), (-w / 2, -d / 2), (-1, 0)), ((w / 2, -d / 2), (w / 2, d / 2), (1, 0))):
        span = math.hypot(b[0] - a[0], b[1] - a[1])
        if front_turrets and o[0] == 0:
            continue                                    # the gate fronts get gate_front's limestone face
        lancets(t, a, b, top - 9.5, top - 3.5, o, 2, min(1.6, span / 5), DARK)
        if lancet_rows > 1:
            lancets(t, a, b, top - 17.0, top - 13.0, o, 1, min(1.4, span / 6))
    if arch:
        aw, ah = arch
        y0, ytop = (arch_y0 if arch_y0 is not None else y0), y0
        for sz in (-1, 1):
            z = sz * (d / 2 + 0.07)
            xs = (-aw / 2, aw / 2) if sz < 0 else (aw / 2, -aw / 2)
            t.quad((xs[0], y0, z), (xs[1], y0, z), (xs[1], y0 + ah, z), (xs[0], y0 + ah, z), DARK, out=(0, 0, sz))
            t.tri((xs[0], y0 + ah, z), (xs[1], y0 + ah, z), (0, y0 + ah + aw * 0.55, z), DARK, out=(0, 0, sz))
            z2 = sz * (d / 2 + 0.04)                                   # the stone surround
            xo = (-aw / 2 - 0.7, aw / 2 + 0.7) if sz < 0 else (aw / 2 + 0.7, -aw / 2 - 0.7)
            t.tri((xo[0], y0 + ah, z2), (xo[1], y0 + ah, z2), (0, y0 + ah + aw * 0.55 + 1.0, z2), trim,
                  out=(0, 0, sz))
            t.quad((xo[0], ytop, z2), (xo[1], ytop, z2), (xo[1], y0 + ah, z2), (xo[0], y0 + ah, z2), trim,
                   out=(0, 0, sz))
        y0 = ytop
    if front_turrets:                                   # Blair Arch: the limestone gate fronts between the turrets
        fr = front_turrets
        for sz in (-1, 1):
            gate_front(t, w, d, sz, gate_top if gate_top is not None else y0 + 9.0, top, fr, trim, clock=clock)
        for sx, sz in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            banded_turret(t, sx * (w / 2 - fr * 0.2), sz * (d / 2 + fr * 0.25), fr, y0, top + 5.5, stone * 0.97, trim,
                          face=(sx, sz), patches=turret_stones, plain=sz > 0)
    elif clock:                                         # a pale clock face on the front above the arch
        cy = top - 12.0
        ring = [(math.cos(a) * 1.4, cy + math.sin(a) * 1.4) for a in np.linspace(0, 2 * math.pi, 11)]
        for (xa, ya), (xb, yb) in zip(ring[:-1], ring[1:]):
            t.tri((0, cy, -d / 2 - 0.1), (xb, yb, -d / 2 - 0.1), (xa, ya, -d / 2 - 0.1), trim * 1.15, out=(0, 0, -1))
    # battlemented parapet and corner turrets
    prims.box(t, 0, 0, w + 0.5, d + 0.5, top - 0.5, top + 0.6, trim)
    n = max(3, int(w / 2.0)) | 1
    for side in (-1, 1):
        for k in range(0, n, 2):
            x = -w / 2 + w * (k + 0.5) / n
            prims.box(t, x, side * (d / 2), w / n, 0.6, top + 0.6, top + 1.6, trim)
            z = -d / 2 + d * (k + 0.5) / n
            prims.box(t, side * (w / 2), z, 0.6, d / n, top + 0.6, top + 1.6, trim)
    r = min(w, d) * 0.12
    for sx in (-1, 1):
        for sz in (-1, 1):
            tx, tz = sx * (w / 2 - r * 0.3), sz * (d / 2 - r * 0.3)
            prims.frustum(t, tx, tz, r, r, top - 4.0, top + turret_h, 8, stone * 1.02, cap=False)
            prims.box(t, tx, tz, r * 2.2, r * 2.2, top + turret_h - 0.4, top + turret_h + 0.3, trim)
            prims.frustum(t, tx, tz, r * 0.9, 0.0, top + turret_h + 0.3, top + turret_h + 3.2, 8, trim)
    m.extend(t.transformed(yaw_deg=yaw, tx=cx, tz=cz))


def range_windows(m, poly, ground, eave, trim, rows=3, bay=3.6, w=1.7, h=1.9, min_edge=4.0):
    """Collegiate Gothic mullioned windows on a range's walls (zone coords): pale limestone surrounds behind
    dark leaded panes, `rows` storeys between the ground and the eave."""
    footprint_windows(m, poly, ground + 1.3, eave - 0.8, min_edge=min_edge, bay=bay, storey=3.2, w=w + 0.5,
                      h=h + 0.45, colour=trim, rows=rows)
    for p in getattr(poly, "geoms", [poly]):
        op = orient(p, sign=1.0)
        rings = [list(op.exterior.coords)] + [list(r.coords) for r in op.interiors]
        for k, pts in enumerate(rings):
            for (ax, az), (bx, bz) in zip(pts, pts[1:]):
                L = math.hypot(bx - ax, bz - az)
                if L < min_edge:
                    continue
                out = ((bz - az) / L, -(bx - ax) / L)        # oriented rings: holes run clockwise, so this
                o = (out[0] * 0.03, out[1] * 0.03)           # points into the courtyard for them too
                if k:
                    wall_windows(m, (ax + o[0] * 0.5, az + o[1] * 0.5), (bx + o[0] * 0.5, bz + o[1] * 0.5),
                                 ground + 1.3, eave - 0.8, out, bay=bay, storey=3.2, w=w + 0.5, h=h + 0.45,
                                 colour=trim, rows=rows)
                wall_windows(m, (ax + o[0], az + o[1]), (bx + o[0], bz + o[1]), ground + 1.3, eave - 0.8, out,
                             bay=bay, storey=3.2, w=w, h=h, colour=GLASS * 0.8, rows=rows)


# --- Nassau Hall -------------------------------------------------------------------------------------------------

def nassau_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg ~340: local -z = the front lawn / FitzRandolph side
    sand = col(params, "wall_colour", "#8A6F55")
    slate = col(params, "roof_colour", "#5F6266")
    white = col(params, "trim_colour", "#E8E4D8")
    cupola_cap = col(params, "cupola_cap_colour", "#4E5458")
    h = body_top - ground
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    # the main block: its front and back walls are where the footprint's outer thirds run
    pts = np.asarray(lp.exterior.coords)
    outer = pts[np.abs(pts[:, 0] - (x0 + x1) / 2) > (x1 - x0) * 0.3]
    mz0, mz1 = float(outer[:, 1].min()), float(outer[:, 1].max())
    inset = float(params.get("end_inset_m", 4.0))
    mx0, mx1 = x0 + inset, x1 - inset
    depth = mz1 - mz0
    m = Mesh()
    rise = float(params.get("roof_rise_m", 6.5))
    hip(m, mx0, mx1, mz0, mz1, h, rise, slate, inset=depth / 2 + 1.0)
    prims.box(m, (mx0 + mx1) / 2, (mz0 + mz1) / 2, mx1 - mx0 + 0.5, depth + 0.5, h - 0.4, h + 0.05, white, top=False)
    # the end pavilions beyond the main roof: small hips of their own
    for ex0, ex1 in ((x0 - 1, mx0), (mx1, x1 + 1)):
        end = lp.intersection(Polygon([(ex0, z0 - 1), (ex1, z0 - 1), (ex1, z1 + 1), (ex0, z1 + 1)]))
        if end.is_empty or end.area < 8:
            continue
        a0, b0, a1, b1 = end.bounds                  # held to the pavilion's own walls (its bounding box put the
        a0, a1, b0, b1 = fit_rect(end, a0, a1, b0, b1, min_size=3.0)    # eave corners 3.8 m out past the steps)
        hip(m, a0, a1, b0, b1, h, min(rise, (b1 - b0) * 0.45), slate)
    # the Faculty Room wing to Cannon Green: the footprint behind the main block
    back = lp.intersection(Polygon([(x0 - 1, mz1 + 0.3), (x1 + 1, mz1 + 0.3), (x1 + 1, z1 + 1), (x0 - 1, z1 + 1)]))
    if not back.is_empty and back.area > 40:
        b = max(getattr(back, "geoms", [back]), key=lambda g: g.area)
        bx0, _, bx1, bz1 = b.bounds
        rise_w = (bx1 - bx0) * float(params.get("wing_pitch", 0.24))
        prims.gable(m, bx0 - 0.2, bx1 + 0.2, mz1 - 2.0, bz1 + 0.3, h, h + rise_w, sand, slate, ridge_axis="z",
                    gable_ends=False)
        zb = bz1 + 0.06                                  # the pediment on the Cannon Green front, cornice below it
        m.tri((bx1 + 0.2, h + 0.3, zb), (bx0 - 0.2, h + 0.3, zb), ((bx0 + bx1) / 2, h + rise_w, zb), sand * 1.06,
              out=(0, 0, 1))
        m.quad((bx1 + 0.3, h - 0.5, zb + 0.02), (bx0 - 0.3, h - 0.5, zb + 0.02), (bx0 - 0.3, h + 0.3, zb + 0.02),
               (bx1 + 0.3, h + 0.3, zb + 0.02), white, out=(0, 0, 1))
        prims.box(m, (bx0 + bx1) / 2, (mz1 - 2.0 + bz1) / 2, bx1 - bx0 + 0.4, bz1 - mz1 + 2.4, h - 0.4, h + 0.05,
                  white, top=False)
        # the Faculty Room's tall round-headed window, white-framed, and the door below it
        xw, ww = (bx0 + bx1) / 2, float(params.get("wing_window_w_m", 3.4))
        for pad, c, dz in ((0.45, white, 0.08), (0.0, GLASS, 0.11)):
            y0, y1 = 3.2 - pad, h - 3.6 + pad * 0.3
            m.quad((xw + ww / 2 + pad, y0, bz1 + dz), (xw - ww / 2 - pad, y0, bz1 + dz),
                   (xw - ww / 2 - pad, y1, bz1 + dz), (xw + ww / 2 + pad, y1, bz1 + dz), c, out=(0, 0, 1))
            r = ww / 2 + pad
            arc = [(xw + r * math.cos(a), y1 + r * math.sin(a)) for a in np.linspace(0, math.pi, 7)]
            for (xa, ya), (xb_, yb) in zip(arc[:-1], arc[1:]):
                m.tri((xw, y1, bz1 + dz), (xa, ya, bz1 + dz), (xb_, yb, bz1 + dz), c, out=(0, 0, 1))
        wing = (bx0, bx1, mz1)
    else:
        wing = None
    # the central pavilion's pediment on the front
    pw = float(params.get("pavilion_w_m", 13.0))
    zf = z0 - 0.05
    m.quad((-pw / 2, h - 0.4, zf), (pw / 2, h - 0.4, zf), (pw / 2, h + 0.3, zf), (-pw / 2, h + 0.3, zf), white,
           out=(0, 0, -1))
    m.tri((-pw / 2 - 0.3, h + 0.3, zf), (pw / 2 + 0.3, h + 0.3, zf), (0, h + 3.6, zf), sand * 1.05, out=(0, 0, -1))
    prims.gable(m, -pw / 2 - 0.3, pw / 2 + 0.3, zf, mz0 + 4.0, h + 0.3, h + 3.6, sand, slate, ridge_axis="z",
                gable_ends=False)
    # front door: arched, dark, white surround; three-step stoop
    m.quad((-1.6, 0.4, zf - 0.02), (1.6, 0.4, zf - 0.02), (1.6, 4.3, zf - 0.02), (-1.6, 4.3, zf - 0.02), white,
           out=(0, 0, -1))
    m.quad((-1.0, 0.4, zf - 0.05), (1.0, 0.4, zf - 0.05), (1.0, 3.6, zf - 0.05), (-1.0, 3.6, zf - 0.05), DARK,
           out=(0, 0, -1))
    prims.box(m, 0, zf - 1.3, 5.0, 2.6, -0.6, 0.45, col(params, "step_colour", "#A39C8E"))
    # the cupola on the ridge (`cupola_scale`: the 1859 cupola is tall and broad over the roof, photos 12, 15)
    cz = (mz0 + mz1) / 2
    k = float(params.get("cupola_scale", 1.0))
    v = k * float(params.get("cupola_stage_stretch", 1.0))   # the square base and the belfry taller, not the lantern
    yb = h + rise - 1.5
    prims.box(m, 0, cz, 4.6 * k, 4.6 * k, yb, yb + 3.0 * v, white)
    prims.box(m, 0, cz, 5.0 * k, 5.0 * k, yb + 3.3 * v - 0.5 * k, yb + 3.3 * v, white * 0.96)
    clock = bool(params.get("cupola_clock"))
    yb += 3.3 * v - 3.3                                 # the stages below keep their offsets from the base's top
    r = 1.9 * k
    prims.frustum(m, 0, cz, r, r, yb + 3.3, yb + 3.3 + 4.0 * v, 8, white, cap=False, phase=math.pi / 8)
    for q in range(4):                                  # the belfry's arched openings
        a = math.pi / 2 * q
        nx, nz = math.sin(a), -math.cos(a)
        ex, ez = math.cos(a), math.sin(a)
        px, pz = nx * (r * 0.93 + 0.03), cz + nz * (r * 0.93 + 0.03)
        y0, y1 = yb + 3.3 + 0.7 * v / k, yb + 3.3 + (2.2 if clock else 2.9) * v
        m.quad((px - ex * 0.5 * k, y0, pz - ez * 0.5 * k), (px + ex * 0.5 * k, y0, pz + ez * 0.5 * k),
               (px + ex * 0.5 * k, y1, pz + ez * 0.5 * k), (px - ex * 0.5 * k, y1, pz - ez * 0.5 * k), DARK,
               out=(nx, 0, nz))
    yt = yb + 3.3 + 4.0 * v
    if clock:   # `cupola_clock`: a dial over the arches on the belfry's front and back faces (photo 12)
        for sz in (-1, 1):
            dial(m, 0.0, yb + 3.3 + 3.15 * v, cz + sz * r * math.cos(math.pi / 8), r * math.tan(math.pi / 8) * 0.85,
                 white * 1.04, sz, rim_col=DARK * 1.4, n=10)
    prims.frustum(m, 0, cz, r * 1.12, r * 1.12, yt, yt + 0.5 * k, 8, white * 0.96, phase=math.pi / 8)
    prims.dome(m, 0, cz, r * 1.0, yt + 0.5 * k, 1.9 * v, 8, 2, cupola_cap)   # the bell dome rises with the stages
    top = float(params.get("cupola_top_m", 31.0))
    yl = yt + 0.5 * k + 1.7 * v
    prims.frustum(m, 0, cz, 0.55 * k, 0.45 * k, yl, max(yl + 1.0, top - 1.4), 6, white)
    prims.frustum(m, 0, cz, 0.12 * k, 0.0, max(yl + 1.0, top - 1.4), max(top, yl + 2.4), 4, cupola_cap)
    out = f.place(m, ground)
    # ivy over the main block and the wing's flanks (photos from Cannon Green); the pavilion front and the
    # Faculty Room's pediment front stay bare stone
    ivy = col(params, "ivy_colour", "#55653A")
    th = math.radians(f.yaw)
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for k, ((ax, az), (bx, bz)) in enumerate(zip(pts, pts[1:])):
            L = math.hypot(bx - ax, bz - az)
            if L < 3.0:
                continue
            o = ((bz - az) / L, -(bx - ax) / L)
            mx_, mz_ = (ax + bx) / 2 - f.cx, (az + bz) / 2 - f.cz
            lx, lz = mx_ * math.cos(th) + mz_ * math.sin(th), -mx_ * math.sin(th) + mz_ * math.cos(th)
            if (abs(lx) < pw / 2 + 0.5 and lz < mz0 + 1.0) or (wing and lz > z1 - 0.6):
                continue
            a = (ax + o[0] * 0.015, az + o[1] * 0.015)
            b = (bx + o[0] * 0.015, bz + o[1] * 0.015)
            tone = ivy * (0.92 + 0.16 * ((k * 7) % 5) / 4)
            out.quad((a[0], ground + 0.3, a[1]), (b[0], ground + 0.3, b[1]), (b[0], body_top - 0.9, b[1]),
                     (a[0], body_top - 0.9, a[1]), tone, out=(o[0], 0, o[1]))
    # white-framed sash windows, three storeys over a short basement (zone coords: the extruded body)
    def wing_front(x, z, o=None):
        dx, dz = x - f.cx, z - f.cz
        return bool(wing) and -dx * math.sin(th) + dz * math.cos(th) > z1 - 0.6

    footprint_windows(out, poly, ground + 1.6, body_top - 0.7, min_edge=4.0, bay=3.3, storey=4.0, w=1.45, h=2.45,
                      colour=white, rows=3, skip=wing_front)
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 4.0 or wing_front((ax + bx) / 2, (az + bz) / 2):
                continue
            o = ((bz - az) / L, -(bx - ax) / L)
            wall_windows(out, (ax + o[0] * 0.03, az + o[1] * 0.03), (bx + o[0] * 0.03, bz + o[1] * 0.03),
                         ground + 1.6, body_top - 0.7, o, bay=3.3, storey=4.0, w=1.1, h=2.15, colour=GLASS, rows=3)
    return out


# --- Princeton University Chapel ---------------------------------------------------------------------------------

def chapel(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                         # front_deg ~245: local -z = the west front
    buff = col(params, "wall_colour", "#B3A88F")
    trim = col(params, "trim_colour", "#C9C0AA")
    slate = col(params, "roof_colour", "#7D8085")
    h = body_top - ground                           # the aisles (the extruded body)
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    nave_w = float(params.get("nave_w_m", 13.0))
    eave = float(params.get("clerestory_m", 24.0))
    ridge = float(params.get("ridge_m", 36.0))
    # the crossing: where the footprint is widest across
    zs = np.linspace(z0 + 2, z1 - 2, 60)
    widths = []
    for z in zs:
        cut = lp.intersection(Polygon([(x0 - 1, z - 0.2), (x1 + 1, z - 0.2), (x1 + 1, z + 0.2), (x0 - 1, z + 0.2)]))
        widths.append(cut.bounds[2] - cut.bounds[0] if not cut.is_empty else 0)
    widths = np.asarray(widths)
    wide = zs[widths >= widths.max() * 0.85]
    tz0, tz1 = float(wide.min()), float(wide.max())
    if tz1 - tz0 < 8:
        tz0, tz1 = (tz0 + tz1) / 2 - 6.5, (tz0 + tz1) / 2 + 6.5
    tx0, tx1 = float(x0), float(x1)
    xc = float(np.median([(lp.intersection(Polygon([(x0 - 1, z - .2), (x1 + 1, z - .2), (x1 + 1, z + .2),
                                                       (x0 - 1, z + .2)])).bounds[0] +
                           lp.intersection(Polygon([(x0 - 1, z - .2), (x1 + 1, z - .2), (x1 + 1, z + .2),
                                                       (x0 - 1, z + .2)])).bounds[2]) / 2
                          for z in np.linspace(z0 + 3, tz0 - 2, 5)]))
    m = Mesh()
    nx0, nx1 = xc - nave_w / 2, xc + nave_w / 2
    nz0, nz1 = z0 + 0.3, z1 - 0.3
    # clerestory walls and the nave/chancel roof
    prims.box(m, xc, (nz0 + nz1) / 2, nave_w, nz1 - nz0, h - 0.5, eave, buff, top=False)
    prims.gable(m, nx0 - 0.4, nx1 + 0.4, nz0, nz1, eave, ridge, buff, slate, ridge_axis="z")
    # transepts: same height, ridge across
    prims.box(m, (tx0 + tx1) / 2, (tz0 + tz1) / 2, tx1 - tx0 - 0.6, tz1 - tz0, h - 0.5, eave, buff, top=False)
    prims.gable(m, tx0 + 0.3, tx1 - 0.3, tz0 - 0.4, tz1 + 0.4, eave, ridge, buff, slate, ridge_axis="x")
    # clerestory lancets along both sides of nave and chancel
    for side in (-1, 1):
        xw = xc + side * nave_w / 2
        for (za, zb) in ((nz0 + 4.0, tz0 - 1.0), (tz1 + 1.0, nz1 - 1.0)):
            n = max(1, int((zb - za) / 5.5))
            a, b = ((xw, za), (xw, zb)) if side > 0 else ((xw, zb), (xw, za))
            lancets(m, a, b, h + 2.0, eave - 4.0, (side, 0), n, 2.0)
    # the great windows: west front, transept ends, east end
    lancets(m, (xc - 4.5, nz0), (xc + 4.5, nz0), h * 0.5, eave + 1.0, (0, -1), 1, 7.0)
    lancets(m, (xc + 4.5, nz1), (xc - 4.5, nz1), h * 0.6, eave - 1.0, (0, 1), 1, 6.0)
    for side, xt in ((-1, tx0 + 0.3), (1, tx1 - 0.3)):
        za, zb = (tz0 + 2, tz1 - 2)
        a, b = ((xt, zb), (xt, za)) if side < 0 else ((xt, za), (xt, zb))
        lancets(m, a, b, h * 0.6, eave + 0.5, (side, 0), 1, min(6.0, zb - za - 1))
    # west front: the portal and two octagonal stair turrets with pinnacles
    m.quad((xc - 2.0, 0, nz0 - 0.08), (xc + 2.0, 0, nz0 - 0.08), (xc + 2.0, 6.5, nz0 - 0.08),
           (xc - 2.0, 6.5, nz0 - 0.08), DARK, out=(0, 0, -1))
    m.tri((xc - 2.0, 6.5, nz0 - 0.08), (xc + 2.0, 6.5, nz0 - 0.08), (xc, 9.0, nz0 - 0.08), DARK, out=(0, 0, -1))
    tt = float(params.get("turret_m", ridge - 2.0))
    for sx in (-1, 1):
        px = xc + sx * (nave_w / 2 + 0.6)
        prims.frustum(m, px, nz0 + 0.8, 1.8, 1.8, 0, tt, 8, buff * 1.02, cap=False, phase=math.pi / 8)
        prims.frustum(m, px, nz0 + 0.8, 1.95, 1.95, tt, tt + 0.6, 8, trim, phase=math.pi / 8)
        prims.frustum(m, px, nz0 + 0.8, 1.5, 0.0, tt + 0.6, tt + 6.0, 8, trim, phase=math.pi / 8)
    # gable crosses / finials: small pinnacles at the transept and west gable apexes
    for (px, pz) in ((xc, nz0), (tx0 + 0.3, (tz0 + tz1) / 2), (tx1 - 0.3, (tz0 + tz1) / 2), (xc, nz1)):
        prims.frustum(m, px, pz, 0.6, 0.0, ridge - 0.5, ridge + 2.5, 4, trim)
    # buttress pinnacles along the aisle walls
    for side in (-1, 1):
        for (za, zb) in ((nz0 + 4.0, tz0 - 1.0), (tz1 + 1.0, nz1 - 1.0)):
            n = max(1, int((zb - za) / 5.5))
            for k in range(n + 1):
                z = za + (zb - za) * k / n
                cut = lp.intersection(Polygon([(x0 - 1, z - .2), (x1 + 1, z - .2), (x1 + 1, z + .2), (x0 - 1, z + .2)]))
                if cut.is_empty:
                    continue
                xa = cut.bounds[2] if side > 0 else cut.bounds[0]
                prims.box(m, xa + side * 0.5, z, 1.0, 1.2, 0, h + 1.0, buff * 0.97, top=False)
                prims.frustum(m, xa + side * 0.5, z, 0.7, 0.0, h + 1.0, h + 4.0, 4, trim, phase=math.pi / 4)
    out = f.place(m, ground)
    # aisle windows on the extruded body
    footprint_windows(out, poly, ground + 2.0, body_top - 1.2, min_edge=5.0, bay=5.5, storey=20.0, w=1.8, h=5.0,
                      arch=1.4, rows=1)
    return out


def tower_spot(poly, params, bearing, reach, yaw):
    """Where a gate tower stands: the footprint corner toward `tower_bearing_deg`, turned to `tower_yaw_deg`, then
    slid `tower_fwd_m` along the direction its front faces (so an arch can sit proud of the range it pierces)."""
    cx, cz = corner(poly, float(params.get("tower_bearing_deg", bearing)), float(params.get("tower_reach_m", reach)))
    yaw = float(params.get("tower_yaw_deg", yaw))
    fwd = float(params.get("tower_fwd_m", 0.0))
    right = float(params.get("tower_right_m", 0.0))     # and across it (onto a mapped passage through the arch)
    th = math.radians(yaw)
    return (cx + fwd * math.sin(th) + right * math.cos(th), cz - fwd * math.cos(th) + right * math.sin(th), yaw)


# --- Blair Hall and Blair Arch -----------------------------------------------------------------------------------

def outside_tower(m, cx, cz, yaw, w, d):
    """The triangles of m whose centre lies outside the tower's w x d plan (centred on (cx, cz), turned by yaw):
    windows on range walls inside the tower would show in its open gate passage."""
    P, C, _ = m.arrays()
    out = Mesh()
    if not len(P):
        return out
    th = math.radians(yaw)
    c = P.mean(axis=1)
    dx, dz = c[:, 0] - cx, c[:, 2] - cz
    lx, lz = dx * math.cos(th) + dz * math.sin(th), -dx * math.sin(th) + dz * math.cos(th)
    keep = (np.abs(lx) > w / 2 + 0.3) | (np.abs(lz) > d / 2 + 0.3)
    out.add_arrays(P[keep], C[keep])
    return out


def blair(poly, ground, body_top, params, stone, roof):
    rubble = col(params, "wall_colour", "#85796A")
    trim = col(params, "trim_colour", "#CFC6B0")
    slate = col(params, "roof_colour", "#6E6F6E")
    brick = col(params, "chimney_colour", "#8C5444")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 7.0))
    out = Mesh()
    range_roof(out, poly, body_top, rise, slate, rubble)
    chimneys(out, poly, body_top, rise, brick, spacing=float(params.get("chimney_spacing_m", 18.0)))
    # the gate tower at the range's east end
    tw, td = float(params.get("tower_w_m", 12.0)), float(params.get("tower_d_m", 11.0))
    axis, _ = axes(poly)
    cx, cz, yaw = tower_spot(poly, params, 70.0, 12.0, math.degrees(math.atan2(axis[0], -axis[1])) + 90.0)
    win = Mesh()
    range_windows(win, poly, ground + float(params.get("window_base_m", 0.0)), body_top, trim,
                  rows=int(params.get("storeys", 3)))
    out.extend(outside_tower(win, cx, cz, yaw, tw, td))   # none on walls the tower swallows (the passage side)
    arch_y0 = float(params.get("tower_ground_m", 0.0))
    if params.get("open_arch") and params.get("_y_at"):      # the passage floor on the walk through it
        arch_y0 = max(0.0, float(params["_y_at"](cx, cz)) - ground)
    t = Mesh()
    gothic_tower(t, 0, 0, tw, td, 0, float(params.get("tower_m", 30.0)), rubble * 1.08, trim, yaw=0.0, turret_h=4.5,
                 arch=(float(params.get("arch_w_m", 4.6)), float(params.get("arch_h_m", 6.5))),
                 arch_y0=arch_y0, front_turrets=float(params.get("turret_r_m", 2.2)),
                 clock=True, open_arch=bool(params.get("open_arch", False)),
                 turret_stones=(rubble, rubble * 1.08 * 0.97, rubble * 0.92, rubble * 1.08))
    out.extend(t.transformed(yaw_deg=yaw, tx=cx, ty=ground, tz=cz))
    return mottle_stone(out, (rubble, rubble * 1.08, rubble * 1.08 * 1.03, rubble * 1.08 * 0.97, rubble * 0.92),
                        params)


# --- Holder Hall and Holder Tower -------------------------------------------------------------------------------

def holder(poly, ground, body_top, params, stone, roof):
    rubble = col(params, "wall_colour", "#7D7264")
    trim = col(params, "trim_colour", "#CFC6B0")
    slate = col(params, "roof_colour", "#6E6F6E")
    brick = col(params, "chimney_colour", "#8C5444")
    rise = float(params.get("roof_rise_m", 6.5))
    out = Mesh()
    range_roof(out, poly, body_top, rise, slate, rubble)
    chimneys(out, poly, body_top, rise, brick, spacing=float(params.get("chimney_spacing_m", 18.0)))
    range_windows(out, poly, ground, body_top, trim, rows=int(params.get("storeys", 3)))
    if params.get("dormer_spacing_m"):      # opt-in: the stone gabled dormers in the slate (view 09)
        range_dormers(out, poly, body_top, rise, rubble, slate, trim, spacing=float(params["dormer_spacing_m"]))
    tw = float(params.get("tower_w_m", 9.5))
    cx, cz = corner(poly, float(params.get("tower_bearing_deg", 30.0)), float(params.get("tower_reach_m", 10.0)))
    axis, _ = axes(poly)
    yaw = float(params.get("tower_yaw_deg", math.degrees(math.atan2(axis[0], -axis[1]))))
    t = Mesh()
    gothic_tower(t, 0, 0, tw, tw, 0, float(params.get("tower_m", 40.0)), rubble, trim, turret_h=4.0, lancet_rows=2)
    out.extend(t.transformed(yaw_deg=yaw, tx=cx, ty=ground, tz=cz))
    return mottle_stone(out, (rubble, rubble * 0.97, rubble * 1.02), params)


# --- East Pyne ---------------------------------------------------------------------------------------------------

def oriel(m, w, d, y0, y1, trim, proj=0.7, lights=4):
    """A stone oriel on both gate faces of a tower (local z = +-d/2) over the arch: a shallow bay on a corbel,
    its front a dark window cut into `lights` by limestone mullions and one transom (East Pyne, view 10)."""
    iw = w - 0.7
    for sz in (-1, 1):
        zo = sz * (d / 2 + proj)
        prims.box(m, 0, sz * (d / 2 + proj / 2), w, proj, y0, y1, trim)
        prims.box(m, 0, sz * (d / 2 + proj * 0.35), w * 0.7, proj * 0.7, y0 - 0.9, y0, trim * 0.95)    # corbel
        z, z2 = zo + sz * 0.03, zo + sz * 0.06
        m.quad((-iw / 2, y0 + 0.4, z), (iw / 2, y0 + 0.4, z), (iw / 2, y1 - 0.4, z), (-iw / 2, y1 - 0.4, z), DARK,
               out=(0, 0, sz))
        for k in range(1, lights):
            x = -iw / 2 + iw * k / lights
            m.quad((x - 0.09, y0 + 0.4, z2), (x + 0.09, y0 + 0.4, z2), (x + 0.09, y1 - 0.4, z2),
                   (x - 0.09, y1 - 0.4, z2), trim, out=(0, 0, sz))
        ym = (y0 + y1) / 2
        m.quad((-iw / 2, ym - 0.09, z2), (iw / 2, ym - 0.09, z2), (iw / 2, ym + 0.09, z2), (-iw / 2, ym + 0.09, z2),
               trim, out=(0, 0, sz))


def east_pyne(poly, ground, body_top, params, stone, roof):
    brown = col(params, "wall_colour", "#7A5646")
    trim = col(params, "trim_colour", "#9C7A66")
    slate = col(params, "roof_colour", "#5E6266")
    rise = float(params.get("roof_rise_m", 6.0))
    out = Mesh()
    range_roof(out, poly, body_top, rise, slate, brown)
    range_windows(out, poly, ground, body_top, trim, rows=int(params.get("storeys", 3)), bay=3.4, w=1.5, h=2.1)
    if params.get("dormer_spacing_m"):      # opt-in: the stone gabled dormers round the courtyard (view 10)
        range_dormers(out, poly, body_top, rise, brown, slate, trim, spacing=float(params["dormer_spacing_m"]))
    if params.get("tower", True):
        tw = float(params.get("tower_w_m", 8.0))
        axis, _ = axes(poly)
        cx, cz, yaw = tower_spot(poly, params, 290.0, 9.0, math.degrees(math.atan2(axis[0], -axis[1])))
        t = Mesh()
        arch = (float(params["arch_w_m"]), float(params.get("arch_h_m", 5.5))) if "arch_w_m" in params else None
        gothic_tower(t, 0, 0, tw, float(params.get("tower_d_m", tw)), 0, float(params.get("tower_m", 26.0)), brown,
                     trim, turret_h=2.5, lancet_rows=1, buttress=False, arch=arch)
        if params.get("oriel_w_m"):         # opt-in: the mullioned oriel over the gate arch (view 10)
            oy = float(params.get("oriel_y0_m", 8.9))
            oriel(t, float(params["oriel_w_m"]), float(params.get("tower_d_m", tw)), oy,
                  oy + float(params.get("oriel_h_m", 3.4)), trim)
        out.extend(t.transformed(yaw_deg=yaw, tx=cx, ty=ground, tz=cz))
    return mottle_stone(out, (brown, brown * 0.97, brown * 1.02), params)


MODELS = {"nassau_hall": nassau_hall, "chapel": chapel, "blair": blair, "holder": holder, "east_pyne": east_pyne}


def cannon(p):
    """The Big Cannon on Cannon Green: an iron gun buried muzzle-down, its breech and cascabel above the gravel."""
    m = Mesh()
    iron = col(p, "colour", "#2B2D2E")
    prims.frustum(m, 0, 0, 0.42, 0.34, -0.2, 0.9, 8, iron, cap=False)
    prims.dome(m, 0, 0, 0.34, 0.9, 0.3, 8, 2, iron)
    prims.frustum(m, 0, 0, 0.1, 0.12, 1.15, 1.35, 6, iron)
    from shapely.geometry import Point
    return m, [(Point(0, 0).buffer(0.45, 4), 1.3)]


STRUCTURES = {"cannon": cannon}
