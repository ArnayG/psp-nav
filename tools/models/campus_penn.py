"""University of Pennsylvania landmark models (`type: model` in tools/campuses/penn.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only).
Colours are sampled from the street photos (the 3D aerials over-saturate). Window panes are the smallest faces,
so each landmark's far crown (`far_decoration_max` in penn.yaml) keeps its roofs and towers and drops them.
  college_hall     grey-green serpentine Victorian Gothic hall (1872) over a darker rough base: three rows of
                   pointed-arch windows with red-brown surrounds, a grey-blue slate mansard with gabled dormers,
                   tall square chimney stacks (optionally two short towers on the College Green front).
  fisher           Frank Furness's library (1891): red sandstone, brick and terracotta over a rusticated brownstone
                   base, round-headed windows, steep red-slate gable, a tall square crenellated tower with a stair
                   turret, the round apse with a conical roof ringed by stepped terracotta gables, big chimneys.
  irvine           Irvine Auditorium (1932): red-brown brick Gothic hall with a tall central square tower and
                   corner pinnacles.
  memorial_tower   the Quadrangle's gate tower (1901): brick and limestone, battlements and two octagonal
                   corner turrets capped with copper ogee domes.
"""
import math

from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient

from campus_buildings import Roof
from models import prims
from models.campus_georgetown import _span_x
from models.campus_kit import DARK, GLASS, Frame, box_windows, col, fit_rect, footprint_windows, outline_parapet, tower
from models.campus_princeton import _local
from zone_common import Mesh


def _edges(poly, min_len):
    """(a, (ux, uz), (nx, nz), L) per exterior edge of at least min_len m, normal pointing out (zone coords)."""
    ring = list(orient(Polygon(poly.exterior), 1.0).exterior.coords)
    for a, b in zip(ring[:-1], ring[1:]):
        L = math.dist(a, b)
        if L >= min_len:
            ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            yield a, (ux, uz), (uz, -ux), L


def _arch(m, a, u, n, s, off, w, y0, y1, colour):
    """A pointed-arch opening (quad + lancet head) on the wall plane `off` m out, centred s m along the edge."""
    cx, cz = a[0] + u[0] * s + n[0] * off, a[1] + u[1] * s + n[1] * off
    l, r = (cx - u[0] * w / 2, cz - u[1] * w / 2), (cx + u[0] * w / 2, cz + u[1] * w / 2)
    m.quad((l[0], y0, l[1]), (r[0], y0, r[1]), (r[0], y1, r[1]), (l[0], y1, l[1]), colour, out=(n[0], 0, n[1]))
    m.tri((l[0], y1, l[1]), (r[0], y1, r[1]), (cx, y1 + w * 0.85, cz), colour, out=(n[0], 0, n[1]))


def gothic_walls(m, poly, ground, eave, stone, trim, base_col, storeys=3, spacing=3.4, win_w=1.15, min_edge=2.8):
    """Rows of pointed-arch windows with red-brown surrounds on every wall, over a darker rough stone base."""
    glass = DARK * 1.6
    base_top = ground + 1.7
    sh = (eave - 0.6 - base_top) / storeys
    for a, u, n, L in _edges(poly, min_edge):
        q = [(a[0] + n[0] * 0.03, a[1] + n[1] * 0.03), (a[0] + u[0] * L + n[0] * 0.03, a[1] + u[1] * L + n[1] * 0.03)]
        m.quad((q[0][0], ground - 1.5, q[0][1]), (q[1][0], ground - 1.5, q[1][1]), (q[1][0], base_top, q[1][1]),
               (q[0][0], base_top, q[0][1]), base_col, out=(n[0], 0, n[1]))
        bays = int((L - 0.8) // spacing)
        if bays < 1:
            continue
        step = L / bays
        for k in range(bays):
            s = step * (k + 0.5)
            for f in range(storeys):
                y0 = base_top + f * sh + sh * 0.18
                y1 = y0 + sh * (0.52 if f else 0.48)
                _arch(m, a, u, n, s, 0.05, win_w + 0.5, y0 - 0.25, y1, trim)
                _arch(m, a, u, n, s, 0.09, win_w, y0, y1 - 0.1, glass)


def mansard(m, poly, eave, rise, inset, roof_col, top_col=None):
    """A mansard on the footprint (zone coords): steep slopes rising `rise` over the first `inset` metres, then
    a flat deck. The campus Roof's hip with its run clipped to the inset gives exactly that profile."""
    r = Roof(poly, eave - 0.01, eave + rise, {"shape": "hipped", "across": False, "direction": None,
                                               "roof_height": rise, "roof_angle": 70})
    r.run = max(0.5, min(inset, r.run))
    r.rise = rise
    r.eave = eave
    r.add(m, roof_col, roof_col)


def dormers(m, poly, eave, rise, inset, wall, roof_col, trim, spacing=6.5, min_edge=9.0):
    """Gabled dormers stepped up the mansard's lower slope along every long edge (zone coords). Kept to 11
    tris each (face, cheeks, gable, roof, window) so the hall's far stand-in shares its chunk with Irvine
    under the far cap."""
    for a, (ux, uz), (nx, nz), L in _edges(poly, min_edge):
        n = max(1, int((L - 4) // spacing))
        for k in range(n):
            s = (L - (n - 1) * spacing) / 2 + k * spacing
            x, z = a[0] + ux * s - nx * inset * 0.45, a[1] + uz * s - nz * inset * 0.45
            w, d = 1.9, inset * 0.9
            y0, y1 = eave + 0.3, eave + rise * 0.62
            fx, fz = x + nx * d / 2, z + nz * d / 2        # the dormer face
            bx, bz = x - nx * d / 2, z - nz * d / 2        # where its ridge meets the slope
            hw = w / 2
            f0, f1 = (fx - ux * hw, fz - uz * hw), (fx + ux * hw, fz + uz * hw)
            m.quad((f0[0], y0, f0[1]), (f1[0], y0, f1[1]), (f1[0], y1, f1[1]), (f0[0], y1, f0[1]), wall,
                   out=(nx, 0, nz))
            for sgn, fp in ((-1, f0), (1, f1)):            # cheeks: one triangle each down to the slope
                m.tri((fp[0], y0, fp[1]), (fp[0], y1, fp[1]), (bx + ux * hw * sgn, y1, bz + uz * hw * sgn), wall,
                      out=(ux * sgn, 0, uz * sgn))
            p0 = (fx - ux * (hw + 0.15), y1, fz - uz * (hw + 0.15))
            p1 = (fx + ux * (hw + 0.15), y1, fz + uz * (hw + 0.15))
            ap = (fx, y1 + 1.3, fz)
            m.tri(p0, p1, ap, trim, out=(nx, 0, nz))
            q0 = (bx - ux * (hw + 0.15), y1, bz - uz * (hw + 0.15))
            q1 = (bx + ux * (hw + 0.15), y1, bz + uz * (hw + 0.15))
            qa = (bx, y1 + 1.3, bz)
            m.quad(p0, ap, qa, q0, roof_col, out=(-ux, 1, -uz))
            m.quad(ap, p1, q1, qa, roof_col, out=(ux, 1, uz))
            m.quad((fx - ux * 0.55 + nx * 0.03, y0 + 0.4, fz - uz * 0.55 + nz * 0.03),       # the window
                   (fx + ux * 0.55 + nx * 0.03, y0 + 0.4, fz + uz * 0.55 + nz * 0.03),
                   (fx + ux * 0.55 + nx * 0.03, y1 - 0.2, fz + uz * 0.55 + nz * 0.03),
                   (fx - ux * 0.55 + nx * 0.03, y1 - 0.2, fz - uz * 0.55 + nz * 0.03), DARK * 1.5, out=(nx, 0, nz))


def college_hall(poly, ground, body_top, params, stone, roof):
    stone_c = col(params, "stone_colour", "#878B7C")
    slate = col(params, "roof_colour", "#5E646B")
    trim = col(params, "trim_colour", "#84503F")
    rise, inset = float(params.get("mansard_m", 6.5)), float(params.get("mansard_inset_m", 3.2))
    m = Mesh()
    mansard(m, poly, body_top, rise, inset, slate)
    dormers(m, poly, body_top, rise, inset, stone_c, slate, trim,
            spacing=float(params.get("dormer_spacing_m", 6.0)), min_edge=float(params.get("dormer_min_edge_m", 7.0)))
    gothic_walls(m, poly, ground, body_top, stone_c, trim, col(params, "base_colour", "#5C5F50"),
                 storeys=int(params.get("storeys", 3)))
    # chimney stacks at the corners of the footprint's rectangle, rising through the mansard
    rect = list(poly.minimum_rotated_rectangle.exterior.coords)[:4]
    c = poly.centroid
    for x, z in rect:
        px, pz = c.x + (x - c.x) * 0.8, c.y + (z - c.y) * 0.8
        if poly.contains(Polygon([(px - 1, pz - 1), (px + 1, pz - 1), (px + 1, pz + 1), (px - 1, pz + 1)])):
            prims.box(m, px, pz, 2.2, 2.2, body_top - 1, body_top + rise + 3.5, stone_c * 0.95)
    if not params.get("towers", True):
        return m
    # the two short towers on the College Green front with steep pyramid caps
    f = Frame(poly, params)
    t = Mesh()
    front = f.reach(0, -1)
    span = float(params.get("tower_span_m", 18))
    h = body_top - ground
    for sx in (-1, 1):
        tower(t, sx * span / 2, -front + 2.5, 6.0, 6.0, 0, h + rise + 1.5, stone_c, cap="pyramid", cap_h=6.5,
              cap_col=slate, belfry=False)
    m.extend(f.place(t, ground))
    return m


def fisher(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                               # front (-z) = the round apse end
    brick = col(params, "brick_colour", "#8A4A3E")
    terracotta = col(params, "terracotta_colour", "#94584A")
    red_roof = col(params, "roof_colour", "#6E4640")
    h = body_top - ground
    L = f.reach(0, -1) + f.reach(0, 1)
    W = min(f.reach(1, 0), f.reach(-1, 0)) * 2
    zc = (f.reach(0, 1) - f.reach(0, -1)) / 2
    m = Mesh()
    rise = float(params.get("roof_rise_m", 9.0))
    lp = _local(f, poly)                    # the reading-room gable held to the walls: its frame rectangle hung
    gx0, gx1, gz0, gz1 = fit_rect(lp, -W / 2, W / 2, zc - L / 2 + W * 0.6, zc + L / 2)   # 4.6 m past the notches
    prims.gable(m, gx0, gx1, gz0, gz1, h, h + rise, brick, red_roof, ridge_axis="z")
    # the round apse with its conical roof, sized and centred on the footprint's own apse end (the frame's
    # half-width overshot it by up to 8 m and floated a ring of roof past the walls)
    front = -f.reach(0, -1)
    sp = _span_x(lp, front + 6.0) or (-W / 2, W / 2)
    ar, ax = (sp[1] - sp[0]) / 2, (sp[0] + sp[1]) / 2
    az = front + ar
    prims.frustum(m, ax, az, ar, ar, h - 0.5, h + 1.0, 16, terracotta, cap=False)
    prims.frustum(m, ax, az, ar * 1.03, ar * 0.12, h + 1.0, h + rise * 0.9, 16, red_roof)
    # the tower beside the entrance (east side), pyramid roof
    tx, tz = float(params.get("tower_x_m", W * 0.42)), float(params.get("tower_z_m", zc + L * 0.05))
    th = float(params.get("tower_m", 30))
    tower(m, tx, tz, 8.5, 8.5, 0, th, brick, cap="battlement", cap_h=4.0, belfry=True)
    box_windows(m, tx, tz, 8.56, 8.56, h + 1.0, th - 7.0, bay=2.8, storey=5.0, w=1.0, h=2.6, arch=0.6, margin=1.4)
    prims.frustum(m, tx + 3.6, tz - 3.6, 1.3, 1.3, th - 6, th + 3, 8, terracotta)          # corner stair turret
    prims.frustum(m, tx + 3.6, tz - 3.6, 1.4, 0.0, th + 3, th + 8, 8, red_roof)
    # stepped terracotta gables round the apse roof: a gable face over a short wall, two roof slopes behind
    for k in range(5):
        a = math.pi * (0.15 + 0.7 * k / 4)                 # across the front half of the apse
        ux, uz = math.cos(a), -math.sin(a)                 # outward (local -z is the front)
        px, pz = -uz, ux                                   # along the wall
        cx, cz = ax + ux * ar * 1.02, az + uz * ar * 1.02
        gw, gy = 1.3, h + 1.0
        l, r = (cx - px * gw, cz - pz * gw), (cx + px * gw, cz + pz * gw)
        back = (cx - ux * 2.2, cz - uz * 2.2)
        nrm = (ux, 0.0, uz)
        m.quad((l[0], h - 0.3, l[1]), (r[0], h - 0.3, r[1]), (r[0], gy, r[1]), (l[0], gy, l[1]), terracotta, out=nrm)
        m.tri((l[0], gy, l[1]), (r[0], gy, r[1]), (cx, gy + 2.6, cz), terracotta, out=nrm)
        for (sx_, sz_) in (l, r):
            m.quad((sx_, gy, sz_), (cx, gy + 2.6, cz), (back[0], gy + 2.6, back[1]),
                   (sx_ - ux * 2.2, gy, sz_ - uz * 2.2), red_roof, out=(0, 1, 0))
        m.quad((cx - px * 0.45 + ux * 0.04, gy, cz - pz * 0.45 + uz * 0.04),
               (cx + px * 0.45 + ux * 0.04, gy, cz + pz * 0.45 + uz * 0.04),
               (cx + px * 0.45 + ux * 0.04, gy + 1.2, cz + pz * 0.45 + uz * 0.04),
               (cx - px * 0.45 + ux * 0.04, gy + 1.2, cz - pz * 0.45 + uz * 0.04), GLASS, out=nrm)
    # chimneys
    for z in (zc - L * 0.15, zc + L * 0.3):
        if lp.buffer(-1.5).contains(Point(-W * 0.35, z)):
            prims.box(m, -W * 0.35, z, 2.0, 2.4, h, h + rise + 3.5, brick * 0.95)
    out = f.place(m, ground)
    # Furness's rusticated brownstone base round the whole building, under the red sandstone and brick
    # (its top course level `base_m` over the highest ground round the walls: the site falls away to the
    # apse, so a base measured from the lowest corner would be buried on the plaza side)
    base = col(params, "base_colour", "#5E3B2E")
    y_at = params.get("_y_at")
    hi_g = max([ground] + ([float(y_at(x, z)) for x, z in poly.exterior.coords] if y_at else []))
    b_top = min(hi_g + float(params.get("base_m", 4.0)), body_top - 6.0)
    outline_parapet(out, poly, ground - 0.2, b_top - ground + 0.2, base, proud=0.15, inner=False)
    # the extruded body above it: tall round-headed reading-room windows in two storeys, small square lights in
    # the base
    footprint_windows(out, poly, b_top + 0.6, body_top - 0.8, bay=3.4, storey=4.2, w=1.5, h=3.2, arch=0.75,
                      round_arch=True, colour=GLASS)
    footprint_windows(out, poly, b_top - 2.8, b_top - 0.6, bay=3.4, storey=3.0, w=1.0, h=1.2, colour=DARK,
                      proud=0.2, rows=1)
    return out


def irvine(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "brick_colour", "#7E4A3C")
    lime = col(params, "stone_colour", "#BDB5A6")
    slate = col(params, "roof_colour", "#5E6266")
    h = body_top - ground
    m = Mesh()
    w = float(params.get("tower_w_m", 11.0))
    top = float(params.get("tower_m", 48.0))
    tz = float(params.get("tower_z_m", -f.reach(0, -1) + w * 0.7))
    tower(m, 0, tz, w, w, 0, top, brick, cap="flat", belfry=True, openings=2)
    box_windows(m, 0, tz, w + 0.06, w + 0.06, h + 1.0, top - 9.0, bay=3.2, storey=6.0, w=1.1, h=3.4, arch=0.9,
                margin=1.6)
    for sx in (-1, 1):                                    # corner pinnacles and a parapet
        for sz in (-1, 1):
            px, pz = sx * (w / 2 - 0.6), tz + sz * (w / 2 - 0.6)
            prims.box(m, px, pz, 1.4, 1.4, top - 6, top + 1.5, lime)
            prims.frustum(m, px, pz, 0.9, 0.0, top + 1.5, top + 6.5, 4, lime)
    prims.box(m, 0, tz, w + 0.4, w + 0.4, top, top + 1.2, lime)
    # the auditorium's low hipped slate roof
    prims.frustum(m, 0, (f.reach(0, 1) - f.reach(0, -1)) / 2 + 4, min(f.reach(1, 0), f.reach(0, 1)) * 0.8, 3.0,
                  h, h + 5.0, 4, slate, phase=math.pi / 4)
    out = f.place(m, ground)
    # the hall: tall gothic lancets in two tiers
    footprint_windows(out, poly, ground + 1.5, body_top - 1.0, bay=4.2, storey=8.0, w=1.6, h=5.0, arch=1.2)
    return out


def memorial_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "brick_colour", "#8A5444")
    lime = col(params, "stone_colour", "#C4BBAA")
    copper = col(params, "copper_colour", "#6E9488")
    m = Mesh()
    w = float(params.get("tower_w_m", 10.0))
    top = float(params.get("tower_m", 27.0))
    front = f.reach(0, -1)
    tz = -front + w / 2
    prims.box(m, 0, tz, w, w, 0, top, brick)
    box_windows(m, 0, tz, w + 0.04, w + 0.04, 9.0, top - 1.5, bay=3.0, storey=4.5, w=1.1, h=2.2, arch=0.5,
                margin=1.6)
    prims.box(m, 0, tz - w / 2 - 0.05, 4.0, 0.3, 0, 6.5, DARK)                  # the gate arch
    prims.box(m, 0, tz - w / 2 - 0.1, 5.0, 0.4, 6.5, 7.5, lime)
    for k in range(5):                                                             # battlements
        prims.box(m, -w / 2 + w * (k + 0.5) / 5, tz - w / 2 + 0.4, w / 10, 0.8, top, top + 1.4, lime)
        prims.box(m, -w / 2 + w * (k + 0.5) / 5, tz + w / 2 - 0.4, w / 10, 0.8, top, top + 1.4, lime)
    for sx in (-1, 1):          # front corner turrets, corbelled out of the tower's corners (they began in mid-air)
        x, z = sx * (w / 2 - 0.2), tz - w / 2 + 0.2
        prims.frustum(m, x, z, 0.25, 1.5, top - 10.5, top - 8, 8, lime * 0.95, cap=False)
        prims.frustum(m, x, z, 1.5, 1.5, top - 8, top + 2.5, 8, lime)
        prims.frustum(m, x, z, 1.6, 1.6, top + 2.5, top + 3.2, 8, lime * 1.05)
        prims.dome(m, x, z, 1.6, top + 3.2, 2.4, 8, 3, copper)
        prims.frustum(m, x, z, 0.35, 0.0, top + 5.6, top + 7.6, 6, copper)
    out = f.place(m, ground)
    footprint_windows(out, poly, ground + 1.5, body_top - 0.8, bay=3.4, storey=3.6, w=1.2, h=2.0)
    return out


MODELS = {"college_hall": college_hall, "fisher": fisher, "irvine": irvine, "memorial_tower": memorial_tower}
