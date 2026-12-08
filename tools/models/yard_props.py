"""Back-yard, street-corner and storefront props in local metres (+y up, front = local -z), for
tools/zone_yards.py and the hero yard (models/hero_house.yard_layout).

Every builder takes an absolute ground position and a compass yaw (Mesh.transformed convention:
local +x maps to (cos yaw, sin yaw) in zone x/z) and returns a flat PNCK vertex list like
models/suburb_props. Runs (fences) lie along local +x, so a run from a to b uses
yaw = degrees(atan2(bz - az, bx - ax)).

    fence_panel(x, y, z, yaw, length, kind, far)   kind: FENCE_KINDS
    fence_gate(x, y, z, yaw, width, kind)
    shed(x, y, z, yaw, w, d)                        garden shed, gable roof, double door at the front
    pergola(x, y, z, yaw, w, d)                     open timber pergola / gazebo frame
    trampoline(x, y, z, yaw, r)                     round trampoline with a safety-net frame
    playset(x, y, z, yaw)                           wooden swing set with a fort and a slide
    fire_pit(x, y, z, yaw)                          ring of stones with dark ash
    lounger(x, y, z, yaw)                           pool chaise longue (head end towards local -z)
    patio_set(x, y, z, yaw)                         round table, umbrella, four chairs
    pool_slide(x, y, z, yaw)                        curved fibreglass slide (exit towards local -z)
    traffic_signal(x, y, z, yaw, arm, heads)        mast-arm signal, the arm over the road along local +x,
                                                    heads facing local -z (the approaching drivers)
    store_sign(x, y, z, yaw, text, sub, colour, width)   wall-mounted channel letters on a facade
                                                    whose outward normal is local -z
    canopy(x, y, z, yaw, w, d, h)                   drive-through / entrance canopy on two posts
"""
import math

from models.prims import box, frustum, gable
from zone_common import Mesh, hexrgb

WOOD = hexrgb("A77950")
CEDAR = hexrgb("B08560")
GREY_WOOD = hexrgb("8E8478")
WHITE = hexrgb("EFEDE4")
BLACK = hexrgb("1E2023")
GALV = hexrgb("9DA3A6")
STONE = hexrgb("8C847A")
ASH = hexrgb("3A3532")
CANVAS = hexrgb("E9E2CF")
SIGNAL_BODY = hexrgb("2B2D22")      # dark olive signal housing
FIBRE = hexrgb("2F7FC4")            # blue slide

# kind -> (colour, height, style)
FENCE_KINDS = {
    "wood": (WOOD, 1.80, "boards"),               # 6 ft cedar privacy
    "wood_lattice": (CEDAR, 1.83, "lattice"),     # 5 ft boards + 1 ft lattice topper
    "vinyl": (WHITE, 1.78, "boards"),             # white vinyl privacy
    "aluminum": (BLACK, 1.52, "pickets"),         # 5 ft black aluminium pool fence
    "wrought_iron": (BLACK, 1.52, "pickets"),
    "white_aluminum": (WHITE, 1.52, "pickets"),
    "chain_link": (GALV, 1.22, "mesh"),
    "split_rail": (GREY_WOOD, 1.10, "rails"),
}


def kind_of(tag):
    """Map an OSM fence_type / material tag (or a survey label) to a FENCE_KINDS key."""
    t = str(tag or "").lower().replace("-", "_").replace(" ", "_")
    if t in FENCE_KINDS:
        return t
    if t in ("metal", "metal_bars", "railing", "bars", "iron", "steel", "aluminium", "pool"):
        return "aluminum"
    if t in ("chain", "chain_link", "wire", "mesh"):
        return "chain_link"
    if t in ("split_rail", "rail", "post_and_rail", "rails", "ranch"):
        return "split_rail"
    if t in ("plastic", "pvc"):
        return "vinyl"
    return "wood"


def _finish(m, x, y, z, yaw):
    points, colours = m.transformed(yaw_deg=yaw, tx=x, ty=y, tz=z).bake()
    return [(c, *p) for c, p in zip(colours.ravel().tolist(), points.reshape(-1, 3).tolist())]


def _panel(m, x0, x1, y0, y1, z, col):
    m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), col, out=(0, 0, -1), two_sided=True)


def _ribbon(m, a, b, off, col):
    e = lambda p, s: tuple(v + s * d for v, d in zip(p, off))
    m.quad(e(a, -1), e(b, -1), e(b, 1), e(a, 1), col, two_sided=True)


def fence_panel(x, y, z, yaw=0.0, length=2.4, kind="wood", far=False):
    """One fence bay of `length` m along local x with a post at its +x end (~6-30 tris)."""
    col, h, style = FENCE_KINDS.get(kind, FENCE_KINDS["wood"])
    m = Mesh()
    L = length / 2
    if style in ("boards", "lattice"):
        solid = h - 0.32 if style == "lattice" else h
        _panel(m, -L, L, 0.04, solid, 0.0, col)
        if not far:
            m.quad((-L, solid, -0.02), (L, solid, -0.02), (L, solid, 0.02), (-L, solid, 0.02), col * 0.9, out=(0, 1, 0))
            for low in (0.30, solid - 0.25):                 # rails on the back face
                _panel(m, -L, L, low, low + 0.09, 0.035, col * 0.8)
        if style == "lattice":
            _panel(m, -L, L, solid + 0.04, h - 0.04, 0.0, col * 0.55)          # shadowed gaps
            if not far:
                n = max(2, int(round(length / 0.6)))
                for i in range(n):                                            # criss-cross slats
                    xa = -L + length * i / n
                    xb = xa + length / n
                    _ribbon(m, (xa, solid + 0.04, -0.01), (xb, h - 0.04, -0.01), (0.02, 0, 0), col * 1.05)
                    _ribbon(m, (xb, solid + 0.04, -0.01), (xa, h - 0.04, -0.01), (0.02, 0, 0), col * 1.05)
                _panel(m, -L, L, h - 0.05, h, -0.012, col)
    elif style == "pickets":
        for yy in (0.10, h - 0.18, h - 0.06):
            _panel(m, -L, L, yy, yy + 0.04, 0.0, col)
        if not far:
            n = max(3, int(round(length / 0.32)))
            for i in range(n):
                px = -L + length * (i + 0.5) / n
                _ribbon(m, (px, 0.06, 0.0), (px, h - 0.02, 0.0), (0.012, 0, 0), col)
        else:
            _panel(m, -L, L, 0.10, h - 0.06, 0.0, col * 0.6)
    elif style == "mesh":
        _panel(m, -L, L, 0.05, h, 0.0, col * 0.55)
        _panel(m, -L, L, h - 0.04, h + 0.02, -0.01, col)
    else:   # split rail
        for yy in (0.35, 0.75):
            _ribbon(m, (-L, yy, 0.0), (L, yy, 0.0), (0, 0.06, 0), col)
    if not far:
        box(m, L, 0.0, 0.09 if style != "pickets" else 0.05, 0.09 if style != "pickets" else 0.05,
            0.0, h + (0.06 if style != "rails" else 0.1), col * 0.92)
    return _finish(m, x, y, z, yaw)


def fence_gate(x, y, z, yaw=0.0, width=1.2, kind="wood"):
    """A gate leaf filling `width` m along local x (framed, with a Z brace on wood gates)."""
    col, h, style = FENCE_KINDS.get(kind, FENCE_KINDS["wood"])
    m = Mesh()
    L = width / 2
    if style == "pickets":
        for yy in (0.10, h - 0.18, h - 0.06):
            _panel(m, -L, L, yy, yy + 0.05, 0.0, col)
        for i in range(max(3, int(width / 0.12))):
            px = -L + width * (i + 0.5) / max(3, int(width / 0.12))
            _ribbon(m, (px, 0.08, 0.0), (px, h - 0.04, 0.0), (0.011, 0, 0), col)
    else:
        top = h - (0.32 if style == "lattice" else 0.0)
        _panel(m, -L + 0.02, L - 0.02, 0.06, top, 0.0, col * 0.95)
        _ribbon(m, (-L + 0.1, 0.3, -0.03), (L - 0.1, top - 0.3, -0.03), (0, 0.06, 0), col * 0.78)
        for yy in (0.25, top - 0.3):
            _panel(m, -L + 0.05, L - 0.05, yy, yy + 0.1, -0.03, col * 0.82)
        m.quad((0.2 * L, 0.95, -0.05), (0.28 * L, 0.95, -0.05), (0.28 * L, 1.0, -0.05), (0.2 * L, 1.0, -0.05),
               BLACK, out=(0, 0, -1))
    for px in (-L, L):
        box(m, px, 0.0, 0.11, 0.11, 0.0, h + 0.12, col * 0.9)
    return _finish(m, x, y, z, yaw)


def shed(x, y, z, yaw=0.0, w=3.0, d=2.4, wall="#C9BFA8", roof="#5F5A55", trim="#F0EEE6"):
    """Garden shed: walls, gable roof along local x, white trim, double door on the front (-z)."""
    m = Mesh()
    wc, rc, tc = hexrgb(wall), hexrgb(roof), hexrgb(trim)
    eave = 2.0
    box(m, 0, 0, w, d, 0.0, eave, wc, top=False)
    gable(m, -w / 2 - 0.15, w / 2 + 0.15, -d / 2 - 0.15, d / 2 + 0.15, eave, eave + 0.9, wc, rc, ridge_axis="x")
    dw = min(1.4, w * 0.5)
    m.quad((-dw / 2, 0.05, -d / 2 - 0.01), (dw / 2, 0.05, -d / 2 - 0.01), (dw / 2, 1.85, -d / 2 - 0.01),
           (-dw / 2, 1.85, -d / 2 - 0.01), wc * 0.86, out=(0, 0, -1))
    for a, b in (((-dw / 2, 0.05), (-dw / 2, 1.9)), ((dw / 2, 0.05), (dw / 2, 1.9)), ((0, 0.05), (0, 1.85)),
                 ((-dw / 2, 1.85), (dw / 2, 1.85))):
        _ribbon(m, (a[0], a[1], -d / 2 - 0.02), (b[0], b[1], -d / 2 - 0.02),
                (0.04, 0, 0) if a[0] == b[0] else (0, 0.04, 0), tc)
    return _finish(m, x, y, z, yaw)


def pergola(x, y, z, yaw=0.0, w=3.6, d=3.6, col="#8A6E55", roof=None):
    """Timber pergola (open slats) or, with `roof`, a solid-roof gazebo."""
    m = Mesh()
    c = hexrgb(col)
    h = 2.5
    for px in (-w / 2, w / 2):
        for pz in (-d / 2, d / 2):
            box(m, px, pz, 0.14, 0.14, 0.0, h, c)
    if roof:
        rc = hexrgb(roof)
        m.quad((-w / 2 - 0.2, h, -d / 2 - 0.2), (w / 2 + 0.2, h, -d / 2 - 0.2), (0, h + 1.0, 0), (0, h + 1.0, 0), rc,
               out=(0, 1, -1))
        m.tri((w / 2 + 0.2, h, -d / 2 - 0.2), (w / 2 + 0.2, h, d / 2 + 0.2), (0, h + 1.0, 0), rc, two_sided=True)
        m.tri((w / 2 + 0.2, h, d / 2 + 0.2), (-w / 2 - 0.2, h, d / 2 + 0.2), (0, h + 1.0, 0), rc, two_sided=True)
        m.tri((-w / 2 - 0.2, h, d / 2 + 0.2), (-w / 2 - 0.2, h, -d / 2 - 0.2), (0, h + 1.0, 0), rc, two_sided=True)
        m.tri((-w / 2 - 0.2, h, -d / 2 - 0.2), (w / 2 + 0.2, h, -d / 2 - 0.2), (0, h + 1.0, 0), rc, two_sided=True)
    else:
        for pz in (-d / 2, d / 2):
            box(m, 0, pz, w + 0.5, 0.08, h, h + 0.2, c)
        n = max(3, int(w / 0.45))
        for i in range(n):
            px = -w / 2 + w * (i + 0.5) / n
            box(m, px, 0, 0.06, d + 0.4, h + 0.2, h + 0.32, c * 1.05)
    return _finish(m, x, y, z, yaw)


def trampoline(x, y, z, yaw=0.0, r=2.1):
    m = Mesh()
    frustum(m, 0, 0, r, r, 0.85, 0.9, 10, BLACK, cap=True, cap_col=hexrgb("1A1C1E"))
    frustum(m, 0, 0, r + 0.12, r + 0.12, 0.8, 0.9, 10, hexrgb("2E5E9A"), cap=False)       # blue pad ring
    for i in range(4):
        a = i * math.pi / 2 + 0.4
        px, pz = math.cos(a) * (r + 0.05), math.sin(a) * (r + 0.05)
        _ribbon(m, (px, 0.0, pz), (px, 2.6, pz), (0.03, 0, 0), BLACK)
    frustum(m, 0, 0, r + 0.05, r + 0.05, 2.5, 2.56, 10, BLACK, cap=False)        # net top ring (the net itself is see-through)
    return _finish(m, x, y, z, yaw)


def playset(x, y, z, yaw=0.0):
    """Wooden swing set: A-frame swing beam along local x with two swings, a fort with a green roof
    and a yellow slide out of the front."""
    m = Mesh()
    w_ = hexrgb("9C7350")
    for px in (-1.6, 1.6):
        _ribbon(m, (px, 0.0, -0.9), (px, 2.3, 0.0), (0.07, 0, 0), w_)
        _ribbon(m, (px, 0.0, 0.9), (px, 2.3, 0.0), (0.07, 0, 0), w_)
    box(m, 0, 0, 3.4, 0.14, 2.25, 2.4, w_)
    for px in (-0.7, 0.6):
        for dx in (-0.22, 0.22):
            _ribbon(m, (px + dx, 2.25, 0.0), (px + dx, 0.55, 0.0), (0.012, 0, 0), BLACK)
        box(m, px, 0, 0.5, 0.18, 0.5, 0.56, BLACK)
    box(m, 2.7, 0.0, 1.5, 1.5, 0.0, 1.5, w_, top=True, top_col=w_ * 1.1)
    gable(m, 1.9, 3.5, -0.8, 0.8, 2.6, 3.2, w_, hexrgb("2E6B3D"), ridge_axis="x")
    for px in (2.0, 3.4):
        for pz in (-0.7, 0.7):
            box(m, px, pz, 0.1, 0.1, 1.5, 2.6, w_)
    m.quad((2.35, 1.5, -0.75), (3.05, 1.5, -0.75), (3.05, 0.2, -2.6), (2.35, 0.2, -2.6), hexrgb("E8C33A"), out=(0, 1, -1))
    return _finish(m, x, y, z, yaw)


def fire_pit(x, y, z, yaw=0.0):
    m = Mesh()
    frustum(m, 0, 0, 0.62, 0.58, 0.0, 0.38, 8, STONE, cap=False)
    frustum(m, 0, 0, 0.48, 0.48, 0.0, 0.36, 8, STONE * 0.8, cap=False)
    m.quad((-0.45, 0.2, -0.45), (0.45, 0.2, -0.45), (0.45, 0.2, 0.45), (-0.45, 0.2, 0.45), ASH, out=(0, 1, 0))
    return _finish(m, x, y, z, yaw)


def lounger(x, y, z, yaw=0.0, col="#F2F0EA"):
    m = Mesh()
    c = hexrgb(col)
    box(m, 0, 0.35, 0.65, 1.3, 0.28, 0.36, c)
    m.quad((-0.32, 0.36, -0.3), (0.32, 0.36, -0.3), (0.32, 0.85, -0.85), (-0.32, 0.85, -0.85), c * 0.95, out=(0, 1, 1))
    for px in (-0.28, 0.28):
        for pz in (-0.25, 0.95):
            box(m, px, pz, 0.05, 0.05, 0.0, 0.3, GALV)
    return _finish(m, x, y, z, yaw)


def patio_set(x, y, z, yaw=0.0, umbrella="#2F5D7C"):
    m = Mesh()
    frustum(m, 0, 0, 0.55, 0.55, 0.7, 0.74, 8, BLACK * 1.4, cap=True)
    box(m, 0, 0, 0.06, 0.06, 0.0, 2.3, GALV)
    frustum(m, 0, 0, 1.3, 0.05, 1.9, 2.35, 8, hexrgb(umbrella), cap=False)
    for i in range(4):
        a = i * math.pi / 2 + math.pi / 4
        cx, cz = math.cos(a) * 0.95, math.sin(a) * 0.95
        box(m, cx, cz, 0.45, 0.45, 0.42, 0.47, BLACK * 1.4)
        box(m, cx * 1.2, cz * 1.2, 0.4 if abs(cz) > abs(cx) else 0.06, 0.06 if abs(cz) > abs(cx) else 0.4,
            0.45, 0.9, BLACK * 1.4)
    return _finish(m, x, y, z, yaw)


def pool_slide(x, y, z, yaw=0.0):
    """Curved residential pool slide: ladder at local +z, chute curving down to the pool at -z."""
    m = Mesh()
    pts = [(0.0, 2.1, 1.2), (0.5, 1.9, 0.5), (0.6, 1.4, -0.2), (0.2, 0.9, -0.8), (-0.1, 0.5, -1.3)]
    for (ax, ay, az), (bx, by, bz) in zip(pts, pts[1:]):
        m.quad((ax - 0.3, ay, az), (ax + 0.3, ay, az), (bx + 0.3, by, bz), (bx - 0.3, by, bz), FIBRE, out=(0, 1, 0))
        m.quad((ax - 0.3, ay + 0.2, az), (ax - 0.3, ay, az), (bx - 0.3, by, bz), (bx - 0.3, by + 0.2, bz), FIBRE * 0.85,
               two_sided=True)
        m.quad((ax + 0.3, ay + 0.2, az), (ax + 0.3, ay, az), (bx + 0.3, by, bz), (bx + 0.3, by + 0.2, bz), FIBRE * 0.85,
               two_sided=True)
    for px in (-0.25, 0.25):
        _ribbon(m, (px, 0.0, 1.9), (px, 2.1, 1.25), (0.025, 0, 0), GALV)
        box(m, px, 0.6, 0.06, 0.06, 0.0, 1.9, GALV)
    return _finish(m, x, y, z, yaw)


def traffic_signal(x, y, z, yaw=0.0, arm=7.0, heads=2, far=False):
    """Mast-arm traffic signal: galvanised pole at the origin, arm along local +x over the lanes and
    `heads` three-lamp heads hanging from it, faces towards local -z."""
    m = Mesh()
    pole_h = 6.4
    frustum(m, 0, 0, 0.16, 0.12, 0.0, pole_h + 0.3, 6 if not far else 4, GALV, cap=True)
    _ribbon(m, (0.0, pole_h, 0.0), (arm, pole_h - 0.25 + arm * 0.03, 0.0), (0, 0.08, 0), GALV)
    lamps = (hexrgb("7A1A16"), hexrgb("8A6A14"), hexrgb("1E6F3A"))
    for i in range(max(1, heads)):
        hx = arm * (0.45 + 0.5 * i / max(1, heads - 1)) if heads > 1 else arm * 0.7
        top = pole_h - 0.1
        box(m, hx, 0.0, 0.38, 0.3, top - 1.1, top, SIGNAL_BODY)
        box(m, hx, -0.16, 0.55, 0.04, top - 1.2, top + 0.1, BLACK)                     # back plate
        if not far:
            for k, col in enumerate(lamps):
                cy = top - 0.2 - k * 0.35
                m.quad((hx - 0.12, cy - 0.12, -0.17), (hx + 0.12, cy - 0.12, -0.17), (hx + 0.12, cy + 0.12, -0.17),
                       (hx - 0.12, cy + 0.12, -0.17), col, out=(0, 0, -1))
                _ribbon(m, (hx - 0.14, cy + 0.14, -0.17), (hx + 0.14, cy + 0.14, -0.17), (0, 0.0, -0.08), SIGNAL_BODY)
    if not far:                                     # pedestrian button box + street name blade on the arm
        box(m, 0.0, -0.18, 0.18, 0.1, 1.0, 1.25, hexrgb("C8B32E"))
        _panel(m, arm * 0.2, arm * 0.2 + 1.6, pole_h - 0.55, pole_h - 0.2, -0.1, hexrgb("1F6B3A"))
    return _finish(m, x, y, z, yaw)


def store_sign(x, y, z, yaw=0.0, text="STORE", sub=None, colour="#CC0000", width=8.0, backing=None):
    """Channel letters on a facade (outward normal local -z, letters 6 cm proud): `text` large, `sub`
    (optional) smaller beside it on the same baseline. y is the letters' baseline."""
    from models.mercedes_190d import FONT, text_rects
    m = Mesh()
    col = hexrgb(colour)
    main = "".join(ch for ch in str(text).upper() if ch in FONT or ch == " ")
    small = "".join(ch for ch in str(sub or "").upper() if ch in FONT or ch == " ")
    font = {**FONT, " ": tuple("." * 3 for _ in FONT["A"])}
    hm = min(1.4, width / max(1, len(main)) * 1.05)
    hs = hm * 0.42
    wm = len(main) * hm * 0.78
    ws = len(small) * hs * 0.78
    total = wm + (0.35 + ws if small else 0)
    if total > width:
        k = width / total
        hm, hs, wm, ws, total = hm * k, hs * k, wm * k, ws * k, width
    x0 = -total / 2
    if backing:
        _panel(m, x0 - 0.3, x0 + total + 0.3, -0.25, hm + 0.25, -0.02, hexrgb(backing))
    for t, h, w, cx in ((main, hm, wm, x0 + wm / 2), (small, hs, ws, x0 + wm + 0.35 + ws / 2)):
        if not t:
            continue
        for a, b, c, d in text_rects(t, w, h, font):
            # seen from the front (local -z) local +x is the viewer's left: lay the text out along -x
            m.quad((-(cx + a), h / 2 + c, -0.06), (-(cx + b), h / 2 + c, -0.06), (-(cx + b), h / 2 + d, -0.06),
                   (-(cx + a), h / 2 + d, -0.06), col, out=(0, 0, -1))
    return _finish(m, x, y, z, yaw)


def canopy(x, y, z, yaw=0.0, w=4.0, d=6.0, h=4.2, col="#D8D4CC", trim="#B01E23"):
    """Flat canopy w (local x) by d (local z) at height h on two posts on its local +x side (the far
    side of a drive-through lane at local -x), with a coloured fascia band."""
    m = Mesh()
    c, t = hexrgb(col), hexrgb(trim)
    box(m, 0, 0, w, d, h, h + 0.35, c, top=True)
    box(m, 0, 0, w + 0.04, d + 0.04, h + 0.12, h + 0.3, t, top=False)
    for pz in (-d / 2 + 0.4, d / 2 - 0.4):
        box(m, w / 2 - 0.3, pz, 0.3, 0.3, 0.0, h, c * 0.9)
    return _finish(m, x, y, z, yaw)


KINDS = ("yard_fence", "yard_gate", "shed", "pergola", "gazebo", "trampoline", "playset", "fire_pit", "lounger",
         "patio_set", "pool_slide", "traffic_signal", "store_sign", "canopy")


def build(kind, x, y, z, yaw, o):
    """Dispatch for zone_hero.prop_pc: o = the prop's option dict."""
    o = o or {}
    if kind == "yard_fence":
        return fence_panel(x, y, z, yaw, o.get("len", 2.4), o.get("kind", "wood"), o.get("far", False))
    if kind == "yard_gate":
        return fence_gate(x, y, z, yaw, o.get("len", 1.2), o.get("kind", "wood"))
    if kind == "shed":
        return shed(x, y, z, yaw, o.get("w", 3.0), o.get("d", 2.4), o.get("wall", "#C9BFA8"), o.get("roof", "#5F5A55"))
    if kind == "pergola":
        return pergola(x, y, z, yaw, o.get("w", 3.6), o.get("d", 3.6))
    if kind == "gazebo":
        return pergola(x, y, z, yaw, o.get("w", 3.4), o.get("d", 3.4), col=o.get("col", "#EDEBE4"),
                       roof=o.get("roof", "#5B5753"))
    if kind == "trampoline":
        return trampoline(x, y, z, yaw, o.get("r", 2.1))
    if kind == "playset":
        return playset(x, y, z, yaw)
    if kind == "fire_pit":
        return fire_pit(x, y, z, yaw)
    if kind == "lounger":
        return lounger(x, y, z, yaw)
    if kind == "patio_set":
        return patio_set(x, y, z, yaw)
    if kind == "pool_slide":
        return pool_slide(x, y, z, yaw)
    if kind == "traffic_signal":
        return traffic_signal(x, y, z, yaw, o.get("arm", 7.0), o.get("heads", 2))
    if kind == "store_sign":
        return store_sign(x, y + o.get("h", 4.4), z, yaw, o.get("text", ""), o.get("sub"), o.get("colour", "#CC0000"),
                          o.get("width", 8.0), o.get("backing"))
    if kind == "canopy":
        return canopy(x, y, z, yaw, o.get("w", 4.0), o.get("d", 6.0), o.get("h", 4.2), o.get("col", "#D8D4CC"),
                      o.get("trim", "#B01E23"))
    return None
