"""University of Minnesota landmark models (`type: model` in tools/campuses/umn.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  colonnade_front  Cass Gilbert's Mall fronts: a brick block with a limestone colonnade of `columns` set in antis
        across its front, a full entablature and a limestone attic, and either a big brick gable rising behind
        (Northrop Auditorium, 1929: ten Ionic columns under the auditorium's gable) or a hipped roof (Walter
        Library, 1924).
  weisman  The Weisman Art Museum (Frank Gehry, 1993) on the river bluff: a plain brick and concrete block whose
        west face is a pile of brushed stainless-steel volumes, drums, tilted boxes and a leaning prism.
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, col, colonnade, footprint_windows
from zone_common import Mesh, hexrgb

GLASS = hexrgb("#2E3236")
DOOR = hexrgb("#6E4A2E")


def colonnade_front(poly, ground, body_top, params, stone, roof):
    """The front (ref): `columns` limestone columns across `colonnade_w_m`, standing `colonnade_out_m` before the
    wall on a podium of steps, tall dark windows over doors between them, the entablature and an attic of
    `attic_m`; behind, `gable_m` > 0 raises a brick gable over a `gable_w_m` block along the depth (Northrop),
    else the body takes a hipped roof of `roof_rise_m`."""
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#8A4A3A")
    lime = col(params, "stone_colour", "#D6CFBF")
    slate = col(params, "roof_colour", "#585C60")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    zm = Mesh()
    gable = float(params.get("gable_m", 0.0))
    if not gable:
        body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 4.0)), slate, brick)
    footprint_windows(zm, poly, ground + 1.5, body_top - 2.0, min_edge=6.0, bay=4.0, storey=(h - 3) / 3, w=1.6,
                      h=2.4, rows=3, colour=GLASS)
    m = Mesh()
    cw = float(params.get("colonnade_w_m", 30.0))
    n = int(params.get("columns", 10))
    out = float(params.get("colonnade_out_m", 2.5))
    pod = float(params.get("podium_m", 1.5))
    attic = float(params.get("attic_m", 4.0))
    ent = max(1.4, (h - pod - attic) * 0.12)
    ch = h - pod - attic - ent
    zc = -front - out
    prims.box(m, 0, -front - out / 2 - 0.6, cw + 3.0, out + 1.2, 0.0, pod, lime * 0.95)          # podium / steps
    for k in range(4):
        prims.box(m, 0, zc - 1.0 - k * 0.45, cw * 0.8, 0.45, 0.0, pod * (1 - k / 4), lime * 0.93)
    r = min(0.9, cw / n / 4.0)
    colonnade(m, -cw / 2 + r * 1.3, cw / 2 - r * 1.3, zc + r, n, r, pod, pod + ch, lime)
    for s in (-1, 1):                                                    # the antae
        prims.box(m, s * (cw / 2 + 0.8), -front - out / 2, 1.6, out, 0.0, pod + ch, lime)
    prims.box(m, 0, -front - out / 2, cw + 3.2, out + 0.4, pod + ch, pod + ch + ent, lime * 1.04)
    prims.box(m, 0, -front - out / 2 + 0.3, cw + 2.6, out, pod + ch + ent, h, lime)              # the attic
    bays = n - 1
    for k in range(bays):                                                # tall windows over doors behind
        x = -cw / 2 + r * 1.3 + (cw - r * 2.6) * (k + 0.5) / bays
        bw = (cw - r * 2.6) / bays * 0.6
        prims.panel_z(m, x - bw / 2, x + bw / 2, pod + 3.4, pod + ch - 1.0, -front - 0.05, GLASS)
        prims.panel_z(m, x - bw / 2, x + bw / 2, pod, pod + 3.0, -front - 0.05, DOOR)
    if gable:
        gw = float(params.get("gable_w_m", cw + 6.0))
        eave = h + float(params.get("gable_wall_m", 6.0))
        prims.box(m, 0, (-front + back) / 2, gw, front + back, h - 0.5, eave, brick)
        prims.gable(m, -gw / 2 - 0.3, gw / 2 + 0.3, -front - 0.3, back + 0.3, eave, gable, brick, slate,
                    ridge_axis="z")
        prims.box(m, 0, -front - 0.2, gw + 0.6, 0.8, eave - 0.6, eave, lime)          # the gable's stone cornice
    out_m = f.place(m, ground)
    out_m.extend(zm)
    return out_m


def weisman(poly, ground, body_top, params, stone, roof):
    """The Weisman (ref): over the builder's block, on its `steel_deg` face (the river front) a pile of stainless
    volumes: drums of different heights and radii, boxes turned off the grid, one leaning prism and a high box
    with a rolled cap, each set into the face so the steel reads as one sculpted mass."""
    f = Frame(poly, dict(params, front_deg=params.get("steel_deg", 270)))
    steel = col(params, "steel_colour", "#C9CDD2")
    h = body_top - ground
    front = f.reach(0, -1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    m = Mesh()
    z = -front - 1.0
    pieces = [  # (kind, x frac, z off, size a, size b, y0 frac, y1 m over body, yaw/lean)
        ("drum", -0.55, 1.0, 6.0, 5.6, 0.05, 6.0, 0.0),
        ("drum", 0.05, 0.5, 5.0, 4.6, 0.12, 9.0, 0.0),
        ("box", 0.45, 1.5, 9.0, 7.0, 0.0, 4.0, 18.0),
        ("box", -0.2, 4.0, 6.0, 6.0, 0.4, 13.0, -12.0),
        ("lean", 0.8, 1.0, 5.0, 8.0, 0.0, 6.0, 0.25),
        ("drum", 0.85, 5.0, 4.0, 3.6, 0.3, 3.0, 0.0),
        ("box", -0.88, 2.0, 7.0, 7.0, 0.0, 2.0, 8.0),
        ("box", -0.3, -0.5, 7.0, 3.0, 0.0, -2.0, -6.0),
        ("box", 0.25, -0.5, 6.0, 3.0, 0.0, -3.0, 10.0),
    ]
    for k, (kind, xf, zo, a, b, y0f, up, ang) in enumerate(pieces):
        x, zz = xf * half, z + zo
        y0, y1 = h * y0f, h + up
        shade = steel * (0.9 + 0.12 * math.cos(k * 1.7))
        if kind == "drum":
            prims.frustum(m, x, zz, a, b, y0, y1, 14, shade)
        elif kind == "box":
            prims.box(m, x, zz, a, b, y0, y1, shade, top_col=shade * 1.05, yaw=math.radians(ang))
        else:                                                           # a prism leaning out of the face
            w, d = a / 2, b / 2
            lean = ang * (y1 - y0)
            bot = [(x - w, zz - d), (x + w, zz - d), (x + w, zz + d), (x - w, zz + d)]
            top = [(px, pz - lean) for px, pz in bot]
            for i in range(4):
                (ax, az), (bx, bz) = bot[i], bot[(i + 1) % 4]
                (cx, cz), (dx, dz) = top[(i + 1) % 4], top[i]
                m.quad((ax, y0, az), (bx, y0, bz), (cx, y1, cz), (dx, y1, dz), shade, two_sided=True)
            m.quad(*[(px, y1, pz) for px, pz in top], shade * 1.05, out=(0, 1, 0), two_sided=True)
    # the high box with the rolled cap (ref: the curl over the top)
    prims.box(m, 0.2 * half, z + 7.0, 6.0, 5.0, h, h + 15.0, steel * 1.02, yaw=math.radians(6))
    for i in range(6):
        a0, a1 = math.pi * i / 6, math.pi * (i + 1) / 6
        y_a, y_b = h + 15.0 + 2.5 * math.sin(a0), h + 15.0 + 2.5 * math.sin(a1)
        z_a, z_b = z + 4.5 - 2.5 * math.cos(a0), z + 4.5 - 2.5 * math.cos(a1)
        m.quad((0.2 * half - 3, y_a, z_a), (0.2 * half + 3, y_a, z_a), (0.2 * half + 3, y_b, z_b),
               (0.2 * half - 3, y_b, z_b), steel, two_sided=True)
    return f.place(m, ground)


MODELS = {"colonnade_front": colonnade_front, "weisman": weisman}
