"""Cornell University landmark models (`type: model` in tools/campuses/cornell.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (reference only):
  mcgraw_tower      53 m grey-brown Cayuga stone clock tower at the top of Libe Slope (1891): square shaft with clock
                    faces, an arcaded belfry with corner pinnacles, a steep octagonal slate spire.
  uris_library      the attached Romanesque/Gothic library: buff-grey stone under steep dark slate gables.
  sage_chapel       red brick Victorian Gothic chapel: steep slate gables on a cross plan, a squat crossing tower.
  willard_straight  grey stone Collegiate Gothic union: steep slate roofs, a battlemented entrance tower on Ho Plaza.
  sibley            long stone hall closing the Arts Quad's north end, slate hip and a white central dome.
"""
import math

from models import prims
from models.campus_kit import (CLOCK_GLOW, DARK, GLASS, Frame, body_roof, col, drum_dome, footprint_windows, glow_from,
                              night, portico, tower, wall_windows)
from zone_common import Mesh, hexrgb

IVORY = hexrgb("#EDE6D2")
PANE = GLASS * 0.85          # deep-set windows in rough stone read darker than the glass default


def _box_panes(m, cx, cz, bw, bd, y0, y1, **kw):
    """wall_windows on the four faces of a local axis-aligned box (campus_kit.box_windows can't take a pane `w`:
    its own box-width parameter is also called w)."""
    x0, x1, z0, z1 = cx - bw / 2, cx + bw / 2, cz - bd / 2, cz + bd / 2
    for a, b, o in (((x0, z0), (x1, z0), (0, -1)), ((x1, z1), (x0, z1), (0, 1)),
                    ((x0, z1), (x0, z0), (-1, 0)), ((x1, z0), (x1, z1), (1, 0))):
        wall_windows(m, a, b, y0, y1, o, **kw)


def _front_skip(f, half_w):
    """skip(mid_x, mid_z, out) for footprint_windows: the front edges within half_w of the axis (a portico)."""
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w and dx * fx + dz * fz > 0
    return skip


def _clock(m, y, r, half, sign_axis):
    """Four clock faces (ivory disc + hands) on the shaft faces at height y."""
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        rim = prims.ngon(0, 0, r, 12)
        for a, b in zip(rim, rim[1:] + rim[:1]):
            if sz:
                z = sz * (half + 0.06)
                m.tri((0, y, z), (a[0], y + a[1], z), (b[0], y + b[1], z), IVORY, out=(0, 0, sz))
            else:
                x = sx * (half + 0.06)
                m.tri((x, y, 0), (x, y + a[1], a[0]), (x, y + b[1], b[0]), IVORY, out=(sx, 0, 0))
        t = r * 0.08
        hx, hy = r * 0.78 * math.sin(math.radians(60)), r * 0.78 * math.cos(math.radians(60))
        if sz:
            z = sz * (half + 0.1)
            m.quad((-t, y, z), (t, y, z), (t, y + r * 0.55, z), (-t, y + r * 0.55, z), DARK, out=(0, 0, sz))
            m.quad((0, y - t, z), (0, y + t, z), (hx * -sz, y + hy + t, z), (hx * -sz, y + hy - t, z), DARK,
                   out=(0, 0, sz))
        else:
            x = sx * (half + 0.1)
            m.quad((x, y, -t), (x, y, t), (x, y + r * 0.55, t), (x, y + r * 0.55, -t), DARK, out=(sx, 0, 0))
            m.quad((x, y - t, 0), (x, y + t, 0), (x, y + hy + t, hx * sx), (x, y + hy - t, hx * sx), DARK,
                   out=(sx, 0, 0))


def _bell(m, x, y, z, r, colour):
    """A chime bell hung at (x, y_top, z): flared bronze body and lip, about 1.3 r tall."""
    prims.frustum(m, x, z, r * 0.45, r * 0.62, y - 0.35 * r, y, 6, colour * 1.1)
    prims.frustum(m, x, z, r * 0.62, r, y - 1.15 * r, y - 0.35 * r, 6, colour, cap=False)
    prims.frustum(m, x, z, r * 1.08, r * 1.08, y - 1.3 * r, y - 1.15 * r, 6, colour * 0.9, cap=False)


def mcgraw_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    st = col(params, "stone_colour", "#8E8474")
    slate = col(params, "roof_colour", "#4D4C55")
    bronze = col(params, "bell_colour", "#8A6E3A")
    h = body_top - ground
    w = float(params.get("width_m", 2 * min(f.reach(1, 0), f.reach(0, 1))))
    half = w / 2
    _clock(m, h - 9.5, min(1.9, half * 0.6), half, None)
    # narrow paired lancet slits up the shaft (Commons photo: 2 per face per stage, ~4 stages below the clock)
    _box_panes(m, 0, 0, w, w, 3.0, h - 12.5, bay=w / 2 - 0.2, rows=4, w=0.55, h=2.2, arch=0.35, margin=0.9,
                colour=PANE)
    _box_panes(m, 0, 0, w, w, h - 7.0, h - 0.8, bay=w, rows=1, w=0.9, h=3.0, arch=0.5, margin=1.0, colour=PANE)
    # the open belfry of the chimes: corner piers and a centre mullion each face round a dark core, the bells
    # hung in the two openings of every face, a sill and a cornice; corner pinnacles
    bw = w * 0.92
    by0, by1 = h, h + float(params.get("belfry_m", 6.5))
    prims.box(m, 0, 0, bw + 0.5, bw + 0.5, by0 - 0.1, by0 + 0.6, st * 1.06)                 # sill
    prims.box(m, 0, 0, bw - 2.6, bw - 2.6, by0 + 0.6, by1 - 0.9, DARK * 0.9)               # the shadowed core
    pier = max(0.8, bw * 0.16)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (bw - pier) / 2, sz * (bw - pier) / 2, pier, pier, by0 + 0.6, by1 - 0.9, st * 1.03)
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        mx, mz = sx * (bw / 2 - 0.3), sz * (bw / 2 - 0.3)
        prims.box(m, mx, mz, 0.6, 0.6, by0 + 0.6, by1 - 0.9, st)                            # centre mullion
        for k in (-1, 1):                                                                   # bells in the openings
            ox, oz = (k * bw * 0.195, 0) if sz else (0, k * bw * 0.195)
            _bell(m, sx * (bw / 2 - 0.75) + ox, by1 - 1.6, sz * (bw / 2 - 0.75) + oz, 0.55, bronze)
    prims.box(m, 0, 0, bw + 0.2, bw + 0.2, by1 - 0.9, by1 - 0.4, st * 1.02)                 # lintel course
    prims.box(m, 0, 0, bw + 0.7, bw + 0.7, by1 - 0.4, by1, st * 1.08)                       # cornice
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (bw / 2 - 0.5), sz * (bw / 2 - 0.5), 1.1, 1.1, by1 - 0.6, by1 + 1.6, st)
            prims.frustum(m, sx * (bw / 2 - 0.5), sz * (bw / 2 - 0.5), 0.7, 0.0, by1 + 1.6, by1 + 4.2, 4, slate)
    top = float(params.get("spire_top_m", 53.0))
    prims.frustum(m, 0, 0, bw * 0.56, bw * 0.07, by1, top - 1.0, 8, slate, phase=math.pi / 8)   # base ~ the belfry width
    prims.frustum(m, 0, 0, 0.12, 0.05, top - 1.0, top, 4, DARK)                         # finial
    glow = Mesh()                                                                       # night: the dials lit,
    glow_from(glow, m, IVORY, CLOCK_GLOW, lift=0.02)                                    # behind the hands
    return night(f.place(m, ground), f.place(glow, ground))


def uris_library(poly, ground, body_top, params, stone, roof):
    m = Mesh()
    slate = col(params, "roof_colour", "#4F4E58")
    wall = col(params, "wall_colour", "#9C9180")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 8.0)), slate, wall, shape="gabled")
    return m


def sage_chapel(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    wall = col(params, "wall_colour", "#C9B796")
    slate = col(params, "roof_colour", "#4E4D57")
    h = body_top - ground
    back, front = f.reach(0, 1), f.reach(0, -1)
    W = f.reach(1, 0) + f.reach(-1, 0)
    zc = (back - front) / 2
    nave = min(W, back + front) * 0.5
    rise = nave * 0.75                                    # steep Gothic pitch
    prims.gable(m, -nave / 2, nave / 2, -front, back, h, h + rise, wall, slate, ridge_axis="z")
    tz = zc + (back + front) * 0.12
    # the transept spans the footprint's own reach either side (a lopsided outline: 7.4 m right, 16 m left), not
    # +-W/2 about the frame centre, which stood the right gable end 4 m past the wall
    prims.gable(m, -f.reach(-1, 0), f.reach(1, 0), tz - nave * 0.45, tz + nave * 0.45, h, h + rise * 0.9, wall, slate,
                ridge_axis="x")
    tw = nave * 0.6
    tower(m, 0, tz, tw, tw, h, h + rise + float(params.get("tower_m", 4.5)), wall, cap="pyramid", cap_h=tw * 0.5,
          cap_col=slate, openings=1)
    if params.get("front_window"):           # opt-in (Rutgers' Kirkpatrick Chapel); Sage Chapel leaves it off
        _chapel_front(m, f, poly, h, rise, nave, wall, slate)
    out = f.place(m, ground)
    # tall pointed lancets in pairs along the nave and transept walls (Commons photo)
    fx, fz = f.world_dir(0, -1)
    skip = (lambda x_, z_, o: o[0] * fx + o[1] * fz > 0.7) if params.get("front_window") else None   # the front's own
    footprint_windows(out, poly, ground + 1.8, ground + h - 0.8, bay=3.4, rows=1, w=1.1, h=max(3.0, h - 3.5),
                      arch=0.9, margin=1.5, colour=PANE, skip=skip)
    return out


def _chapel_front(m, f, poly, h, rise, nave, wall, slate):
    """The Gothic chapel front (local coords; Kirkpatrick Chapel, Rutgers ref 02): on the gable wall a great pointed
    window in a pale stone surround with mullions, a transom and a small rose in its head; before it, on the
    plan's own porch bump (else on the wall), a gabled entrance porch with a pointed portal and corner pinnacles."""
    from models.campus_bu import _front_reach, _pointed
    xs = [k * 0.5 for k in range(-40, 41)]
    reach = {x: _front_reach(f, poly, x) for x in xs}
    rf = max(reach.values())
    inner = sorted(reach[x] for x in xs if abs(x) < nave / 2 and reach[x] > 0)
    zw = -(inner[len(inner) // 3] if inner else rf)          # the gable wall: the nave's front, not the porch
    pale = wall * 1.3
    ww = nave * 0.36
    wy0, ys = h * 0.32, h * 0.9
    _pointed(m, -ww / 2 - 0.45, ww / 2 + 0.45, wy0 - 0.45, ys, zw - 0.05, pale)               # the surround
    top = _pointed(m, -ww / 2, ww / 2, wy0, ys, zw - 0.09, PANE)                              # the window
    for k in (1, 2):                                                                          # mullions
        prims.box(m, -ww / 2 + ww * k / 3, zw - 0.13, 0.18, 0.08, wy0, ys + ww * 0.45, pale)
    prims.box(m, 0, zw - 0.13, ww, 0.08, (wy0 + ys) / 2, (wy0 + ys) / 2 + 0.18, pale)       # transom
    rr, ry = ww * 0.2, ys + (top - ys) * 0.42                                                 # the rose
    rim = prims.ngon(0, ry, rr, 10)
    for p0, p1 in zip(rim, rim[1:] + rim[:1]):
        m.tri((0, ry, zw - 0.13), (p0[0], p0[1], zw - 0.13), (p1[0], p1[1], zw - 0.13), pale, out=(0, 0, -1))
    run = [x for x in xs if reach[x] >= rf - 0.3]
    if run and rf + zw > 1.5 and max(run) - min(run) >= 3.0:                                  # the porch bump
        px0, px1, pz = min(run), max(run), -rf
    else:
        px0, px1, pz = -2.6, 2.6, zw - 2.4
    pc, pw = (px0 + px1) / 2, px1 - px0
    ph = max(3.2, h * 0.5)
    prims.box(m, pc, (pz + zw) / 2, pw, zw - pz + 0.1, 0.0, ph, wall)
    prims.gable(m, pc - pw / 2 - 0.15, pc + pw / 2 + 0.15, pz - 0.15, zw, ph, ph + pw * 0.65, wall, slate,
                ridge_axis="z")
    dw = min(2.6, pw * 0.45)
    _pointed(m, pc - dw / 2 - 0.35, pc + dw / 2 + 0.35, 0.0, ph * 0.5, pz - 0.05, pale)
    _pointed(m, pc - dw / 2, pc + dw / 2, 0.0, ph * 0.5, pz - 0.09, hexrgb("#2E2A26"))         # the portal
    for sx in (-1, 1):                                                                        # pinnacles
        px = pc + sx * (pw / 2 + 0.1)
        prims.box(m, px, pz + 0.3, 0.7, 0.7, 0.0, ph + 0.4, wall * 0.96)
        prims.frustum(m, px, pz + 0.3, 0.42, 0.0, ph + 0.4, ph + 2.2, 4, wall * 0.96, phase=math.pi / 4)


def willard_straight(poly, ground, body_top, params, stone, roof):
    m = Mesh()
    wall = col(params, "wall_colour", "#8F887B")
    slate = col(params, "roof_colour", "#4C4B54")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 6.5)), slate, wall, shape="gabled")
    f = Frame(poly, params)
    t = Mesh()
    tw = float(params.get("tower_w_m", 8.0))
    tx, tz = params.get("tower_local", [0.0, -f.reach(0, -1) + tw / 2])
    th = float(params.get("tower_m", 27.0))
    tower(t, tx, tz, tw, tw, 0.0, th, wall * 1.02, cap="battlement", openings=2)
    _box_panes(t, tx, tz, tw, tw, 2.0, th * 0.72, bay=tw / 2, rows=4, w=0.9, h=2.2, arch=0.3, margin=1.2, colour=PANE)
    m.extend(f.place(t, ground))
    h = body_top - ground
    footprint_windows(m, poly, ground + 1.0, ground + h - 0.6, bay=3.0, storey=3.8, w=1.2, h=1.9, arch=0.25,
                      margin=1.5, colour=PANE)
    return m


def sibley(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    wall = col(params, "wall_colour", "#A39886")
    slate = col(params, "roof_colour", "#4F4E58")
    dome_c = col(params, "dome_colour", "#E3E3DF")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 4.5)), slate, wall, shape="hipped")
    d = Mesh()
    h = body_top - ground
    r = float(params.get("dome_r_m", 6.5))
    prims.box(d, 0, 0, r * 2.3, r * 2.3, h - 0.2, h + 4.6, wall)
    drum_dome(d, 0, 0, r, h + 4.6, 3.0, r * 0.9, wall * 1.1, dome_c, n=16, lantern=0.2, lantern_col=dome_c)
    m.extend(f.place(d, ground))
    footprint_windows(m, poly, ground + 1.0, ground + h - 0.8, bay=3.2, storey=4.2, w=1.2, h=2.1, margin=1.5,
                      colour=PANE)
    return m


def goldwin_smith(poly, ground, body_top, params, stone, roof):
    """Pale limestone Beaux-Arts hall on the Arts Quad's east side: a 4-column Doric portico with a pediment on the
    quad front, slate hip over the wings."""
    m = Mesh()
    lime = col(params, "wall_colour", "#D0C8B5")
    slate = col(params, "roof_colour", "#6E6E72")
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 4.0)), slate, lime, shape="hipped")
    f = Frame(poly, params)
    p = Mesh()
    h = body_top - ground
    pw = float(params.get("portico_width_m", 16.0))
    zf = -f.reach(0, -1)
    depth = float(params.get("portico_depth_m", 5.5))
    top = portico(p, pw, zf + 0.2, depth, int(params.get("columns", 4)), min(h * 0.72, 12.0), lime * 1.04,
                  pediment=False, col_r=float(params.get("column_r_m", 0.95)))
    # the pediment, steep as on the Commons photo (about a quarter of the span), its cornice and a dark
    # inscription line on the frieze
    rise = pw * float(params.get("pediment_pitch", 0.24))
    z0, z1 = zf + 0.2 - depth - 0.4, zf + 0.2
    prims.box(p, 0, (z0 + z1) / 2, pw + 1.0, z1 - z0, top - 0.1, top + 0.45, lime * 1.1)
    prims.gable(p, -pw / 2 - 0.5, pw / 2 + 0.5, z0, z1, top + 0.45, top + 0.45 + rise, lime * 1.07, slate,
                ridge_axis="z")
    yi = top - 1.0
    p.quad((-pw * 0.3, yi, z0 + 0.38), (pw * 0.3, yi, z0 + 0.38), (pw * 0.3, yi + 0.4, z0 + 0.38),
           (-pw * 0.3, yi + 0.4, z0 + 0.38), DARK * 2.0, out=(0, 0, -1))
    m.extend(f.place(p, ground))
    footprint_windows(m, poly, ground + 1.0, ground + h - 1.2, skip=_front_skip(f, pw / 2 + 1.0), bay=3.6,
                      storey=4.6, w=1.4, h=2.4, margin=1.5, colour=PANE)
    # tall arched openings behind the columns (Commons photo)
    q = Mesh()
    wall_windows(q, (-pw / 2 + 1.5, -f.reach(0, -1) - 0.02), (pw / 2 - 1.5, -f.reach(0, -1) - 0.02), 0.6,
                 min(h * 0.72, 12.0) - 1.0, (0, -1), bay=pw / 4, rows=2, w=1.6, h=3.4, arch=0.8, colour=PANE)
    m.extend(f.place(q, ground))
    return m


MODELS = {"goldwin_smith": goldwin_smith, "mcgraw_tower": mcgraw_tower, "uris_library": uris_library, "sage_chapel": sage_chapel,
          "willard_straight": willard_straight, "sibley": sibley}
def _edges(ring):
    """Exterior edges of a local ring [(x, z), ...] as (a, b, unit dir, outward normal, length), CCW-normalised."""
    from shapely.geometry import Polygon
    from shapely.geometry.polygon import orient
    pts = list(orient(Polygon(ring), sign=1.0).exterior.coords)
    out = []
    for (ax, az), (bx, bz) in zip(pts, pts[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L >= 1.0:
            d = ((bx - ax) / L, (bz - az) / L)
            out.append(((ax, az), (bx, bz), d, (d[1], -d[0]), L))
    return out


def _strip(m, a, b, n, off, y0, y1, colour):
    """A vertical quad along a..b set `off` m out along n, from y0 to y1."""
    (ax, az), (bx, bz) = a, b
    m.quad((ax + n[0] * off, y0, az + n[1] * off), (bx + n[0] * off, y0, bz + n[1] * off),
           (bx + n[0] * off, y1, bz + n[1] * off), (ax + n[0] * off, y1, az + n[1] * off), colour,
           out=(n[0], 0, n[1]))


def olin_library(p):
    """Olin Library (1961) dressed over its builder body: a dark recessed ground storey under the cantilevered
    block, a pale fascia at the cantilever, the upper floors as dark glass behind close-set pale vertical fins,
    a dark band under the roof and a pale roof fascia (Google 3D, reference only). `ring` is the OSM footprint in
    this structure's local frame (front -z at yaw), heights from the structure's ground."""
    m = Mesh()
    ring = [tuple(v) for v in p["ring"]]
    top = float(p.get("top_m", 23.0))
    rec = float(p.get("recess_m", 4.4))
    low = float(p.get("below_m", -2.5))
    pitch = float(p.get("fin_pitch_m", 1.6))
    pale = col(p, "fin_colour", "#E4E0D5")
    glass = col(p, "glass_colour", "#4C5862")
    dark = col(p, "recess_colour", "#3B3E42")
    for a, b, d, n, L in _edges(ring):
        _strip(m, a, b, n, 0.05, low, rec, dark)                                   # recessed ground storey
        _strip(m, a, b, n, 0.05, rec + 0.9, top - 2.3, glass)                      # glazing behind the fins
        _strip(m, a, b, n, 0.05, top - 2.3, top - 1.1, dark * 1.1)                 # top-floor band
        for y0, y1, o in ((rec, rec + 0.9, 0.55), (top - 1.1, top + 0.15, 0.4)):   # fascias, with ledge + soffit
            ea = (a[0] - d[0] * o, a[1] - d[1] * o)
            eb = (b[0] + d[0] * o, b[1] + d[1] * o)
            _strip(m, ea, eb, n, o, y0, y1, pale)
            for y, c, ny in ((y1, pale * 1.03, 1), (y0, pale * 0.62, -1)):
                m.quad((a[0], y, a[1]), (b[0], y, b[1]), (eb[0] + n[0] * o, y, eb[1] + n[1] * o),
                       (ea[0] + n[0] * o, y, ea[1] + n[1] * o), c, out=(0, ny, 0))
        k = max(1, int(L / pitch))
        fw = min(0.75, L / k * 0.45) / 2
        for i in range(k):
            t = (i + 0.5) * L / k
            cx, cz = a[0] + d[0] * t, a[1] + d[1] * t
            _strip(m, (cx - d[0] * fw, cz - d[1] * fw), (cx + d[0] * fw, cz + d[1] * fw), n, 0.3, rec + 0.9,
                   top - 2.3, pale)
    return m, []


def _mansard(m, cx, cz, w, d, y0, rise, inset, slate, cap):
    """A mansard cap on the w x d rectangle at y0: four steep slopes inset `inset` over `rise`, a flat top."""
    x0, x1, z0, z1 = cx - w / 2, cx + w / 2, cz - d / 2, cz + d / 2
    i = inset
    lo = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    hi = [(x0 + i, z0 + i), (x1 - i, z0 + i), (x1 - i, z1 - i), (x0 + i, z1 - i)]
    for k in range(4):
        (ax, az), (bx, bz) = lo[k], lo[(k + 1) % 4]
        (cx1, cz1), (dx1, dz1) = hi[(k + 1) % 4], hi[k]
        mx, mz = (ax + bx) / 2 - cx, (az + bz) / 2 - cz
        m.quad((ax, y0, az), (bx, y0, bz), (cx1, y0 + rise, cz1), (dx1, y0 + rise, dz1), slate, out=(mx, 0.4, mz))
    m.quad(*[(x, y0 + rise, z) for x, z in hi], cap, out=(0, 1, 0))


def white_hall(p):
    """White Hall (1868), Second Empire on Stone Row: over the builder's stone body and slate hip, raised
    mansard pavilions at the centre and both ends (dark slate, windows in their stone faces) and a row of
    gabled dormers on the quad slope. Local -z faces the Arts Quad (yaw), x along the range."""
    m = Mesh()
    L, D = float(p.get("length_m", 51.6)), float(p.get("depth_m", 16.4))
    eave = float(p.get("eave_m", 13.5))
    rise = float(p.get("roof_m", 4.5))
    stone = col(p, "stone_colour", "#8A8379")
    slate = col(p, "roof_colour", "#4F535B")
    cap = col(p, "cap_colour", "#5E646B")
    pavs = p.get("pavilions") or [[0.0, 11.0, 4.8], [-L / 2 + 4.6, 9.2, 3.4], [L / 2 - 4.6, 9.2, 3.4]]
    for x, pw, extra in pavs:
        y1 = eave + extra
        prims.box(m, x, 0, pw, D + 0.8, eave - 0.6, y1, stone * 1.02, top=False)
        prims.box(m, x, 0, pw + 0.5, D + 1.3, y1 - 0.4, y1, stone * 1.1, top=False)       # cornice
        for zs in (-1, 1):
            wall_windows(m, (x - pw / 2, zs * (D / 2 + 0.4)), (x + pw / 2, zs * (D / 2 + 0.4)), eave - 0.2,
                         y1 - 0.6, (0, zs), bay=pw / 3, rows=1, w=1.1, h=2.0, arch=0.4, round_arch=True,
                         colour=PANE, margin=0.8)
        _mansard(m, x, 0, pw + 0.5, D + 1.3, y1, float(p.get("mansard_m", 3.6)), 1.3, slate, cap)
    # gabled dormers on the quad slope between the pavilions
    zc = -D / 2 + 2.6
    for x0, x1 in ((pavs[1][0] + pavs[1][1] / 2, pavs[0][0] - pavs[0][1] / 2),
                   (pavs[0][0] + pavs[0][1] / 2, pavs[2][0] - pavs[2][1] / 2)):
        n = max(1, int((x1 - x0) / 4.2))
        for k in range(n):
            x = x0 + (x1 - x0) * (k + 0.5) / n
            prims.box(m, x, zc, 1.6, 2.2, eave, eave + 2.3, stone * 1.05, top=False)
            prims.gable(m, x - 1.0, x + 1.0, zc - 1.2, zc + 1.1, eave + 2.3, eave + 3.3, stone * 1.05, slate,
                        ridge_axis="z")
            m.quad((x - 0.45, eave + 0.5, zc - 1.13), (x + 0.45, eave + 0.5, zc - 1.13),
                   (x + 0.45, eave + 2.0, zc - 1.13), (x - 0.45, eave + 2.0, zc - 1.13), PANE, out=(0, 0, -1))
    return m, []


STRUCTURES = {"olin_library": olin_library, "white_hall": white_hall}
