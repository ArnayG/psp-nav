"""NYU landmark models (`type: model` in tools/campuses/nyu.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only).
  arch    the Washington Square Arch (Stanford White, 1892): white Tuckahoe marble, 77 ft (23.5 m) tall, one
          round-headed opening 30 ft wide and 47 ft high on the Fifth Avenue axis, an entablature and a tall
          attic over it, and two statues of Washington on pedestals before the north piers; the moulded
          archivolt, the coffered vault's ribs, a Greek-key impost band, framed relief panels on the piers and
          wreathed roundels on their outer sides.
  bobst   Elmer Holmes Bobst Library (Philip Johnson and Richard Foster, 1972): a 12-storey, 46 m cube clad in
          red sandstone, its facades close-set rounded sandstone piers running the full height over dark
          recessed glass, with thin floor bands.
  campanile  Judson Memorial Church's campanile (McKim, Mead & White, 1892): a square tower of yellow Roman
          brick with terracotta string courses, tiers of round-arched windows, an open arcaded belfry under a
          low hipped tile roof and a cross.
"""
import math

from models import prims
from models.campus_kit import Frame, box_windows, col
from zone_common import Mesh, hexrgb


def arch(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                        # local -z = front (north, toward Fifth Avenue)
    marble = col(params, "wall_colour", "#E6E2D8")
    shade = marble * 0.86
    W = f.reach(1, 0) + f.reach(-1, 0)
    D = f.reach(0, 1) + f.reach(0, -1)
    top = float(params.get("tower_m", 23.5))
    ow = min(float(params.get("opening_m", 9.1)), W * 0.5)
    crown = float(params.get("opening_high_m", 14.3))
    spring = crown - ow / 2
    eave = crown + 2.4                             # the entablature over the archivolt
    m = Mesh()
    pier = (W - ow) / 2
    for s in (-1, 1):                              # the two piers, with a plinth
        x = s * (ow / 2 + pier / 2)
        prims.box(m, x, 0, pier + 0.4, D + 0.4, 0.0, 1.4, shade)
        prims.box(m, x, 0, pier, D, 1.4, eave, marble)
    r = ow / 2
    yc = lambda x: spring + math.sqrt(max(0.0, r * r - x * x))     # the intrados (a semicircle)
    n = 12                                         # the round head: slices from the intrados to the entablature
    for k in range(n):
        x0 = -r + ow * k / n
        x1 = x0 + ow / n
        ybot = max(yc(x0), yc(x1))                 # each slice stands on the circle's higher end ...
        prims.box(m, (x0 + x1) / 2, 0, x1 - x0 + 0.02, D, ybot, eave, marble)
        for s in (-1, 1):                          # ... and both faces fill down to the circle under it
            z = s * D / 2
            m.quad((x0, yc(x0), z), (x1, yc(x1), z), (x1, ybot, z), (x0, ybot, z), marble, out=(0, 0, s))
    vault = shade * 0.74                           # the coffered barrel vault, in shadow (faces in and down)
    seg = 12
    for k in range(seg):
        a0, a1 = math.pi * k / seg, math.pi * (k + 1) / seg
        p0 = (r * math.cos(a0), spring + r * math.sin(a0))
        p1 = (r * math.cos(a1), spring + r * math.sin(a1))
        am = (a0 + a1) / 2
        m.quad((p0[0], p0[1], -D / 2), (p1[0], p1[1], -D / 2), (p1[0], p1[1], D / 2), (p0[0], p0[1], D / 2),
               vault * (0.92 if k % 2 else 1.0), out=(-math.cos(am), -math.sin(am), 0))
    for s in (-1, 1):                              # imposts where the arch springs
        prims.box(m, s * (ow / 2 + 0.25), 0, 0.5, D + 0.3, spring - 0.6, spring, shade)
    for s in (-1, 1):                              # both faces: the relief of the spandrels and the keystone
        z = s * (D / 2 + 0.06)
        for sx in (-1, 1):                         # the winged Victories, as soft grey panels over the haunches
            prims.box(m, sx * (ow / 2 + 0.2), z, 3.2, 0.12, spring + ow * 0.32, eave - 0.5, shade * 0.97)
        prims.box(m, 0, z, 1.2, 0.18, crown - 0.3, eave, marble * 1.04)        # the keystone (the eagle)
        prims.box(m, 0, s * (D / 2 + 0.03), W - 1.0, 0.06, eave - 0.9, eave - 0.2, shade * 0.95)   # the frieze
        prims.box(m, 0, s * (D / 2 + 0.05), W - 4.0, 0.1, eave + 2.2, top - 2.0, shade * 0.93)     # the inscription
    # the carving (ref 01): the moulded archivolt round the opening on both faces, the vault's coffer ribs,
    # the Greek-key impost band round the piers, framed relief panels on the pier faces and the wreathed
    # roundels on the piers' outer sides
    rib = shade * 0.98
    for s in (-1, 1):
        z = s * (D / 2 + 0.08)
        for k in range(seg):
            a0, a1 = math.pi * k / seg, math.pi * (k + 1) / seg
            q = [(math.cos(a), math.sin(a)) for a in (a0, a1)]
            m.quad((q[0][0] * r, spring + q[0][1] * r, z), (q[1][0] * r, spring + q[1][1] * r, z),
                   (q[1][0] * (r + 1.0), spring + q[1][1] * (r + 1.0), z),
                   (q[0][0] * (r + 1.0), spring + q[0][1] * (r + 1.0), z), marble * 1.05, out=(0, 0, s))
    for k in range(seg + 1):                       # coffer ribs: along the vault at each segment joint ...
        a = math.pi * k / seg
        cx_, cy_ = math.cos(a) * (r - 0.06), spring + math.sin(a) * (r - 0.06)
        tx_, ty_ = -math.sin(a) * 0.18, math.cos(a) * 0.18
        m.quad((cx_ - tx_, cy_ - ty_, -D / 2), (cx_ + tx_, cy_ + ty_, -D / 2), (cx_ + tx_, cy_ + ty_, D / 2),
               (cx_ - tx_, cy_ - ty_, D / 2), rib, out=(-math.cos(a), -math.sin(a), 0))
    for j in range(1, 5):                          # ... and across it
        zj = -D / 2 + D * j / 5
        for k in range(seg):
            a0, a1 = math.pi * k / seg, math.pi * (k + 1) / seg
            p0 = (math.cos(a0) * (r - 0.06), spring + math.sin(a0) * (r - 0.06))
            p1 = (math.cos(a1) * (r - 0.06), spring + math.sin(a1) * (r - 0.06))
            am = (a0 + a1) / 2
            m.quad((p0[0], p0[1], zj - 0.16), (p1[0], p1[1], zj - 0.16), (p1[0], p1[1], zj + 0.16),
                   (p0[0], p0[1], zj + 0.16), rib, out=(-math.cos(am), -math.sin(am), 0))
    for sx in (-1, 1):
        x = sx * (ow / 2 + pier / 2)
        prims.box(m, x, 0, pier + 0.24, D + 0.24, spring - 1.5, spring - 0.7, shade * 0.9)   # Greek-key band
        for s in (-1, 1):                          # framed relief panels on both faces of each pier
            z = s * (D / 2 + 0.04)
            prims.box(m, x, z, pier - 1.4, 0.08, 2.4, spring - 2.2, marble * 1.04)
            prims.box(m, x, s * (D / 2 + 0.07), pier - 2.2, 0.06, 3.0, spring - 2.8, shade * 0.95)
        cy = (spring + eave) / 2                   # the roundel on the pier's outer side
        xo = sx * (W / 2 + 0.06)
        for rr, dx, colour in ((1.7, 0.0, marble * 1.05), (1.25, 0.04, shade * 0.92)):
            pts = [(math.cos(2 * math.pi * k / 12) * rr, math.sin(2 * math.pi * k / 12) * rr) for k in range(12)]
            for (u0, v0), (u1, v1) in zip(pts, pts[1:] + pts[:1]):
                m.tri((xo + sx * dx, cy, 0), (xo + sx * dx, cy + v0, u0), (xo + sx * dx, cy + v1, u1), colour,
                      out=(sx, 0, 0))
    prims.box(m, 0, 0, W + 0.8, D + 0.8, eave, eave + 1.3, marble * 1.03)       # the cornice
    prims.box(m, 0, 0, W, D, eave + 1.3, top - 0.6, marble)                    # the attic
    prims.box(m, 0, 0, W + 0.5, D + 0.5, top - 0.6, top, marble * 1.03)
    for s in (-1, 1):                              # Washington as Commander and as President, north piers
        x = s * (ow / 2 + pier / 2)
        z = -D / 2 - 1.2
        prims.box(m, x, z, 2.6, 2.0, 0.0, 3.0, shade)
        prims.frustum(m, x, z, 0.8, 0.55, 3.0, 7.4, 6, marble * 0.95)
        prims.frustum(m, x, z, 0.42, 0.3, 7.4, 8.2, 6, marble * 0.95)
    return f.place(m, ground)


def bobst(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    sand = col(params, "trim_colour", "#8E4A3C")
    h = body_top - ground
    storeys = int(params.get("storeys", 12))
    bay = float(params.get("bay_m", 4.6))
    m = Mesh()
    for lx, lz in ((1, 0), (-1, 0), (0, 1), (0, -1)):                         # each facade of the cube
        out = f.reach(lx, lz)
        tx, tz = (0, 1) if lx else (1, 0)
        half = min(f.reach(tx, tz), f.reach(-tx, -tz))
        n = max(2, int(2 * half // bay))
        for i in range(n + 1):                     # sandstone piers, full height, proud of the glass
            t = -half + 2 * half * i / n
            cx, cz = (out * lx + 0.5 * lx, t) if lx else (t, out * lz + 0.5 * lz)
            sx, sz = (1.0, 1.5) if lx else (1.5, 1.0)
            prims.box(m, cx, cz, sx, sz, 0.0, h + 0.6, sand)
        for r in range(1, storeys + 1, 2):         # thin bands every other floor
            y = r * h / storeys
            cx, cz = (out * lx + 0.15 * lx, 0.0) if lx else (0.0, out * lz + 0.15 * lz)
            sx, sz = (0.3, 2 * half) if lx else (2 * half, 0.3)
            prims.box(m, cx, cz, sx, sz, y - 0.35, y, sand * 0.92)
    return f.place(m, ground)


def campanile(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#C99A55")
    trim = col(params, "trim_colour", "#E0CFA8")
    tile = col(params, "roof_colour", "#5C5348")
    w = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1))
    top = float(params.get("tower_m", 45.0))
    bel = top - w * 0.9                            # the open belfry stage
    m = Mesh()
    prims.box(m, 0, 0, w, w, 0.0, bel, brick)
    tiers = int(params.get("tiers", 5))
    for k in range(1, tiers + 1):                  # terracotta string courses
        y = bel * k / (tiers + 0.6)
        prims.box(m, 0, 0, w + 0.4, w + 0.4, y - 0.3, y + 0.15, trim)
    box_windows(m, 0, 0, w, w, bel * 0.25, bel - 1.0, bay=w / 3.2, storey=bel * 0.75 / 4, w=0.9, h=2.6,
                arch=0.45, round_arch=True, margin=0.6, rows=4)
    prims.box(m, 0, 0, w + 0.5, w + 0.5, bel, bel + 0.5, trim)
    prims.box(m, 0, 0, w - 1.4, w - 1.4, bel + 0.5, top - 1.4, hexrgb("#2E2A26"))   # the open arcade's shadow
    for sx in (-1, 0, 1):                          # arcade piers and colonnettes
        for sz in (-1, 1):
            prims.box(m, sx * (w / 2 - 0.4), sz * (w / 2 - 0.4), 0.8, 0.8, bel + 0.5, top - 1.4, brick)
            prims.box(m, sz * (w / 2 - 0.4), sx * (w / 2 - 0.4), 0.8, 0.8, bel + 0.5, top - 1.4, brick)
    prims.box(m, 0, 0, w + 0.9, w + 0.9, top - 1.4, top - 0.6, trim)             # the eaves
    prims.frustum(m, 0, 0, (w + 0.9) * 0.72, 0.6, top - 0.6, top + w * 0.28, 4, tile, phase=math.pi / 4)
    y = top + w * 0.28
    prims.box(m, 0, 0, 0.25, 0.25, y, y + 2.4, trim)                           # the cross
    prims.box(m, 0, 0, 1.2, 0.25, y + 1.5, y + 1.8, trim)
    return f.place(m, ground)


def campanile_structure(p):
    """The campanile as a structure (it rises out of Judson Hall, which OSM maps as one block with it):
    -> (Mesh in local metres, [(collider polygon, top)])."""
    from shapely.geometry import box as square
    w = float(p.get("width_m", 7.5))
    poly = square(-w / 2, -w / 2, w / 2, w / 2)
    params = dict(p, snap_front=False, front_deg=0)
    return campanile(poly, 0.0, 0.0, params, None, None), [(poly, float(p.get("tower_m", 43.0)))]


def arch_structure(p):
    """The arch as a structure, so its opening is a real walk-through (OSM maps it as one solid building, whose
    collider would close the opening): -> (Mesh in local metres, front -z, [(collider polygon, top)]) with
    colliders on the two piers (plinth included) and the statue pedestals only; nothing spans the opening."""
    from shapely.geometry import box as rect
    W, D = float(p.get("width_m", 19.1)), float(p.get("depth_m", 7.0))
    poly = rect(-W / 2, -D / 2, W / 2, D / 2)
    params = dict(p, snap_front=False, front_deg=0)
    m = arch(poly, 0.0, 0.0, params, None, None)
    top = float(p.get("tower_m", 23.5))
    ow = min(float(p.get("opening_m", 9.1)), W * 0.5)
    pier = (W - ow) / 2
    cols = []
    for s in (-1, 1):
        x = s * (ow / 2 + pier / 2)
        cols.append((rect(x - pier / 2 - 0.2, -D / 2 - 0.2, x + pier / 2 + 0.2, D / 2 + 0.2), top))
        cols.append((rect(x - 1.3, -D / 2 - 2.2, x + 1.3, -D / 2 - 0.2), 3.0))    # the statue pedestals
    return m, cols


MODELS = {"arch": arch, "bobst": bobst, "campanile": campanile}
STRUCTURES = {"campanile": campanile_structure, "arch": arch_structure}
