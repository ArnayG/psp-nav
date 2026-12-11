"""Ohio State University landmark models (`type: model` / model structures in tools/campuses/ohio-state.yaml).

Our own low-poly geometry from public facts, with Google 3D screenshots as viewing references only
(tools/cache/ref/campus_sv/ohio-state, never read by the pipeline):
  thompson   William Oxley Thompson Memorial Library at the west end of the Oval: a pale limestone body (front
             range to the Oval, two side wings under grey slate hips), the 11-storey stack tower under a slate
             mansard with dormers, glass-roofed atria either side of the tower, and the curved west reading-room
             addition with its glass band under a metal roof. The east front's five tall arched windows face the
             Oval.
  orton      Orton Hall (1893): rough local sandstone Romanesque under red tile hips, round-arched windows, the
             square bell tower (the Orton chimes) at the north-west corner under a steep red pyramid, a round
             stair turret on the Oval front and a round bay on the east end.
  rotunda    structure: Ohio Stadium's north rotunda (1922), the concrete entrance block on the horseshoe's curve:
             three tall arched windows between pilasters, cornice and attic, the shallow dome behind.
  lake_jet   structure: Mirror Lake's fountain jet, a white spray column with a ring of splash at the foot.
"""
import math

from shapely.geometry import box as sbox

from models import prims
from models.campus_kit import DARK, GLASS, Frame, body_roof, col, footprint_windows, tower, wall_windows
from models.campus_uw_madison import _bands, _local, _parts, _prism, _shell, _zone
from zone_common import Mesh

PANE = GLASS * 0.85


def _mansard(m, x0, z0, x1, z1, y0, y1, inset, colour, top):
    """A steep four-sided mansard (local coords) from the box x0..x1, z0..z1 at y0 to `inset` m in at y1, flat top."""
    a = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    b = [(x0 + inset, z0 + inset), (x1 - inset, z0 + inset), (x1 - inset, z1 - inset), (x0 + inset, z1 - inset)]
    outs = [(0, -1), (1, 0), (0, 1), (-1, 0)]
    for k in range(4):
        (ax, az), (bx, bz) = a[k], a[(k + 1) % 4]
        (cx, cz), (dx, dz) = b[(k + 1) % 4], b[k]
        o = outs[k]
        m.quad((ax, y0, az), (bx, y0, bz), (cx, y1, cz), (dx, y1, dz), colour, out=(o[0], 0.45, o[1]))
    m.quad((b[0][0], y1, b[0][1]), (b[1][0], y1, b[1][1]), (b[2][0], y1, b[2][1]), (b[3][0], y1, b[3][1]), top,
           out=(0, 1, 0))


def _dormers(m, x0, x1, z, n, y0, outz, wall, roof):
    """n dormers along a mansard face at local z (facing outz = -1 or 1), a little box with a pane and a gable."""
    for k in range(n):
        x = x0 + (k + 0.5) * (x1 - x0) / n
        zc = z + outz * 0.6
        prims.box(m, x, zc, 1.8, 1.6, y0, y0 + 2.2, wall)
        zf = zc + outz * 0.82
        m.quad((x - 0.55, y0 + 0.4, zf), (x + 0.55, y0 + 0.4, zf), (x + 0.55, y0 + 1.8, zf), (x - 0.55, y0 + 1.8, zf), PANE,
               out=(0, 0, outz))
        prims.gable(m, x - 1.0, x + 1.0, zc - 0.9, zc + 0.9, y0 + 2.2, y0 + 3.0, wall, roof, ridge_axis="z")


# ---- Thompson Library -------------------------------------------------------------------------------------------

def thompson(poly, ground, body_top, params, stone, roof):
    """height_m is the curved west addition (three storeys); the rest of the footprint (local z < west_z_m) rises
    to upper_m, the tower box (tower_box_m: x0, z0, x1, z1 local, front_deg 90 = the Oval) to tower_m under a
    mansard of mansard_m. Local -z faces the Oval (east)."""
    f = Frame(poly, params)
    st = col(params, "wall_colour", "#D3C8B2")
    slate = col(params, "slate_colour", "#5D6670")
    glass_roof = col(params, "glass_roof_colour", "#8FA3AD")
    metal = col(params, "metal_colour", "#8E9499")
    flat = col(params, "flat_colour", "#B9B6AE")
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    wz = float(params.get("west_z_m", 32.3))
    up = ground + float(params.get("upper_m", 21.0))
    main_l = lp.intersection(sbox(x0 - 1, z0 - 1, x1 + 1, wz))
    west_l = lp.difference(sbox(x0 - 1, z0 - 1, x1 + 1, wz))
    zm = Mesh()
    main_z = _zone(f, main_l)
    _prism(zm, main_z, body_top - 0.2, up, st, flat)
    _bands(zm, poly, [(ground - 0.4, ground + 1.2, 0.18, st * 0.86)])                       # granite base course
    _bands(zm, main_z, [(up - 1.1, up - 0.3, 0.35, st * 1.06)])                            # cornice
    # slate hips: the front range to the Oval and the two side wings; glass gables over the atria by the tower
    tx0, tz0, tx1, tz1 = params.get("tower_box_m", [-19.4, -5.3, 18.6, 12.4])
    ax = float(params.get("atrium_half_m", 13.5))
    rf = float(params.get("front_range_m", 21.5))                  # the front range's depth from the east face
    for box_, rise, colour, shape in (((x0 - 1, z0 - 1, x1 + 1, z0 + rf), 4.0, slate, "hipped"),
                                      ((x0 - 1, z0 + rf, -ax, wz), 3.5, slate, "hipped"),
                                      ((ax, z0 + rf, x1 + 1, wz), 3.5, slate, "hipped"),
                                      ((-ax, z0 + rf, ax, tz0), 2.6, glass_roof, "gabled"),
                                      ((-ax, tz1, ax, wz), 2.6, glass_roof, "gabled")):
        for p in _shell(_zone(f, lp.intersection(sbox(*box_)))):
            body_roof(zm, p.buffer(0.4, join_style=2), up, rise, colour, st * 0.9, shape=shape)
    # windows: the body's storeys, the front's centre left for the arcade; the upper storey over the main block
    zf = z0

    def front_centre(x, z, out):
        lx, lz = _local_pt(f, x, z)
        return lz < zf + 3.0 and abs(lx) < 13.0 and _faces(f, out, (0, -1))
    footprint_windows(zm, main_z, ground + 1.6, body_top - 0.6, min_edge=6.0, bay=3.4, storey=4.6, w=1.3, h=2.6,
                      colour=PANE, skip=front_centre)
    footprint_windows(zm, main_z, body_top + 0.6, up - 1.4, min_edge=6.0, bay=3.4, rows=1, w=1.2, h=2.0, colour=PANE)
    # the west reading-room addition: a stone base, a glass band all round its curve, a metal roof
    west_z = _zone(f, west_l)

    def inner(x, z, out):
        return _faces(f, out, (0, -1))                 # its wall against the main block is inside
    footprint_windows(zm, west_z, ground + 6.5, body_top - 0.9, min_edge=2.5, bay=2.7, rows=1, w=2.4, h=6.0,
                      colour=GLASS * 1.15, skip=inner, margin=0.3)
    footprint_windows(zm, west_z, ground + 1.6, ground + 5.2, min_edge=4.0, bay=4.0, rows=1, w=1.4, h=2.2,
                      colour=PANE, skip=inner)
    _prism(zm, west_z, body_top - 0.1, body_top + 0.7, metal, metal * 1.05)
    m = Mesh()
    # the east front's arcade: five tall round-arched windows through the two main storeys
    wall_windows(m, (-12.0, zf - 0.06), (12.0, zf - 0.06), 3.0, body_top - ground - 1.0, (0, -1), bay=4.6, rows=1,
                 w=2.8, h=9.0, arch=1.4, round_arch=True, colour=PANE, margin=0.4)
    prims.box(m, 0, zf - 0.3, 25.0, 0.6, body_top - ground + 0.2, body_top - ground + 1.4, st * 1.05)  # name frieze
    # the stack tower and its mansard
    th = float(params.get("tower_m", 48.0))
    mh = float(params.get("mansard_m", 6.0))
    cx, cz, w, d = (tx0 + tx1) / 2, (tz0 + tz1) / 2, tx1 - tx0, tz1 - tz0
    u = up - ground
    prims.box(m, cx, cz, w, d, u - 0.3, th, st * 1.02, top=False)
    prims.box(m, cx, cz, w + 0.8, d + 0.8, th - 0.9, th, st * 1.08, top=False)              # tower cornice
    for a, b, o in (((tx0, tz0 - 0.05), (tx1, tz0 - 0.05), (0, -1)), ((tx1, tz1 + 0.05), (tx0, tz1 + 0.05), (0, 1)),
                    ((tx0 - 0.05, tz1), (tx0 - 0.05, tz0), (-1, 0)), ((tx1 + 0.05, tz0), (tx1 + 0.05, tz1), (1, 0))):
        wall_windows(m, a, b, u + 1.0, th - 1.4, o, bay=3.2, storey=4.4, w=1.4, h=2.9, colour=PANE, margin=1.4)
    _mansard(m, tx0 - 0.4, tz0 - 0.4, tx1 + 0.4, tz1 + 0.4, th, th + mh, 1.9, slate, slate * 0.92)
    _dormers(m, tx0 + 2.0, tx1 - 2.0, tz0 + 0.5, int(params.get("dormers", 6)), th + 1.2, -1, st * 1.04, slate)
    _dormers(m, tx0 + 2.0, tx1 - 2.0, tz1 - 0.5, int(params.get("dormers", 6)), th + 1.2, 1, st * 1.04, slate)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def _local_pt(f, x, z):
    dx, dz = x - f.cx, z - f.cz
    th = math.radians(f.yaw)
    return dx * math.cos(th) + dz * math.sin(th), -dx * math.sin(th) + dz * math.cos(th)


def _faces(f, out, local_dir):
    """True when a zone-coords outward normal `out` points along the local direction (within ~45 degrees)."""
    wx, wz = f.world_dir(*local_dir)
    n = math.hypot(*out) or 1.0
    return (out[0] * wx + out[1] * wz) / n > 0.7


# ---- Orton Hall -------------------------------------------------------------------------------------------------

def orton(poly, ground, body_top, params, stone, roof):
    """height_m is the stone walls to the eave; red tile hips over the front range (local z < wing_z_m) and the
    rear wing; the bell tower (tower_at_m, tower_w_m) rises to tower_m under a cap_m pyramid. front_deg 0: the
    Oval (north) is local -z."""
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#A3735A")
    tile = col(params, "roof_colour", "#B24A3C")
    trim = col(params, "trim_colour", "#C4A27E")
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    wzc = float(params.get("wing_z_m", 7.1))
    h = body_top - ground
    zm = Mesh()
    fr = params.get("front_box_m", [-20.6, -16.0, 20.7, 7.1])
    wg = params.get("wing_box_m", [-9.8, 7.1, 8.0, 23.7])
    for box_, rise in ((fr, float(params.get("roof_rise_m", 5.5))), (wg, float(params.get("wing_rise_m", 4.5)))):
        for p in _shell(_zone(f, lp.intersection(sbox(*box_)))):
            body_roof(zm, p.buffer(0.6, join_style=2), body_top, rise, tile, wall * 0.9)
    _bands(zm, poly, [(ground - 0.4, ground + 1.4, 0.2, wall * 0.82), (ground + 5.0, ground + 5.4, 0.12, trim),
                      (body_top - 0.7, body_top - 0.2, 0.25, trim)])
    # round-arched (Romanesque) windows: a tall ground storey, then two upper storeys
    footprint_windows(zm, poly, ground + 1.6, ground + 4.8, min_edge=5.0, bay=3.2, rows=1, w=1.3, h=2.2, arch=0.65,
                      round_arch=True, colour=PANE)
    footprint_windows(zm, poly, ground + 5.8, body_top - 0.9, min_edge=5.0, bay=3.0, storey=3.6, w=1.1, h=2.0,
                      arch=0.55, round_arch=True, colour=PANE)
    m = Mesh()
    tx, tz = params.get("tower_at_m", [-15.8, -11.8])
    tw = float(params.get("tower_w_m", 7.4))
    tt = float(params.get("tower_m", 30.0))
    tower(m, tx, tz, tw, tw, 0.0, tt, wall * 1.03, cap="pyramid", cap_h=float(params.get("cap_m", 9.5)), cap_col=tile,
          belfry=True, openings=2)
    e = tw / 2 + 0.05
    for a, b, o in (((tx - tw / 2, tz - e), (tx + tw / 2, tz - e), (0, -1)), ((tx + tw / 2, tz + e), (tx - tw / 2, tz + e), (0, 1)),
                    ((tx - e, tz + tw / 2), (tx - e, tz - tw / 2), (-1, 0)), ((tx + e, tz - tw / 2), (tx + e, tz + tw / 2), (1, 0))):
        wall_windows(m, a, b, h + 1.0, tt - 7.5, o, bay=3.0, storey=4.2, w=1.0, h=2.4, arch=0.5, round_arch=True,
                     colour=PANE, margin=1.6)
    prims.box(m, tx, tz, tw + 0.5, tw + 0.5, h - 0.6, h + 0.2, trim)                         # string course
    # the round stair turret on the Oval front and the round bay at the east end, each under a red cone
    for key, r_, top_h, cone in (("turret", 3.0, h + 2.5, 4.8), ("bay", 2.9, h - 0.8, 3.6)):
        at = params.get(f"{key}_at_m")
        if not at:
            continue
        bx, bz = at
        prims.frustum(m, bx, bz, r_, r_, -0.4, top_h, 10, wall, cap=False)
        prims.frustum(m, bx, bz, r_ + 0.35, 0.0, top_h, top_h + cone, 10, tile)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"thompson": thompson, "orton": orton}


# ---- structures -------------------------------------------------------------------------------------------------

def rotunda(p):
    """Ohio Stadium's north rotunda: a width_m x depth_m concrete block, facade on local z = 0 facing -z (yaw = the
    compass bearing it faces), height_m to the cornice; arches tall arched windows between pilasters; a shallow
    dome (dome_r_m) behind the attic."""
    m, cols = Mesh(), []
    W, D, H = float(p.get("width_m", 46.0)), float(p.get("depth_m", 14.0)), float(p.get("height_m", 27.0))
    conc = col(p, "colour", "#D3CCBF")
    n = int(p.get("arches", 3))
    aw, ah = float(p.get("arch_w_m", 8.0)), float(p.get("arch_h_m", 17.0))
    prims.box(m, 0, D / 2, W, D, -0.5, H, conc)
    pitch = W / (n + 1)
    for k in range(n):
        x = (k - (n - 1) / 2) * pitch
        y0, y1 = 2.5, 2.5 + ah - aw / 2
        z = -0.18                                        # proud enough not to z-fight the face at range
        m.quad((x - aw / 2, y0, z), (x + aw / 2, y0, z), (x + aw / 2, y1, z), (x - aw / 2, y1, z), PANE, out=(0, 0, -1))
        pts = [(x + aw / 2 * math.cos(t), y1 + aw / 2 * math.sin(t)) for t in [math.pi * i / 6 for i in range(7)]]
        for a, b in zip(pts, pts[1:]):
            m.tri((x, y1, z), (b[0], b[1], z), (a[0], a[1], z), PANE, out=(0, 0, -1))
        for t in (0.33, 0.66):                                             # transoms in the glazing
            yy = y0 + (y1 - y0) * t
            m.quad((x - aw / 2, yy - 0.15, z - 0.05), (x + aw / 2, yy - 0.15, z - 0.05), (x + aw / 2, yy + 0.15, z - 0.05),
                   (x - aw / 2, yy + 0.15, z - 0.05), conc * 0.9, out=(0, 0, -1))
    for k in range(n + 1):                                                 # pilasters between and beside the arches
        x = (k - n / 2) * pitch
        prims.box(m, x, -0.45, 2.0, 0.9, 0.0, H - 2.6, conc * 1.04)
    prims.box(m, 0, -0.5, W + 1.4, 1.6, H - 2.6, H - 0.6, conc * 1.07)                       # cornice
    prims.box(m, 0, D / 2, W - 6.0, D - 2.0, H, H + 3.0, conc * 0.97)                       # attic
    r = float(p.get("dome_r_m", 13.0))
    prims.dome(m, 0, D / 2 + 2.0, r, H + 1.0, float(p.get("dome_h_m", 5.5)), 16, 3, col(p, "dome_colour", "#BDB6A9"))
    cols.append((sbox(-W / 2, 0, W / 2, D), H))
    return m, cols


def lake_jet(p):
    """A fountain jet: a white spray column height_m high with a splash ring on the water (no collider)."""
    m = Mesh()
    h, r = float(p.get("height_m", 6.0)), float(p.get("radius_m", 0.7))
    spray, foam = col(p, "colour", "#E9EEF0"), col(p, "foam_colour", "#D4E0E4")
    prims.frustum(m, 0, 0, r, r * 0.25, 0.0, h, 8, spray, cap=False)
    prims.frustum(m, 0, 0, r * 0.25, 0.0, h, h + 0.8, 8, spray * 1.02)
    prims.frustum(m, 0, 0, r * 4.0, r * 3.2, 0.02, 0.35, 12, foam, cap=True, cap_col=foam)
    far = Mesh()                       # far stand-in (campus_structures): the spray column and its splash ring
    prims.frustum(far, 0, 0, r, r * 0.25, 0.0, h, 4, spray, cap=False)
    prims.frustum(far, 0, 0, r * 0.25, 0.0, h, h + 0.8, 4, spray * 1.02)
    prims.frustum(far, 0, 0, r * 4.0, r * 3.2, 0.02, 0.35, 6, foam, cap=True, cap_col=foam)
    m.far = far
    return m, []


STRUCTURES = {"rotunda": rotunda, "lake_jet": lake_jet}
