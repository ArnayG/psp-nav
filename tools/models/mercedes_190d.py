"""Hero model: a 1985 Mercedes-Benz 190D (W201) in faded Signal Red.

Local frame: metres, +y up, ground at y = 0, the car centred on the origin with its FRONT along
local -z (the same convention as suburb_props.parked_car), so the compass yaw passed to the
builders is the bearing the nose points at. +x is the car's right (passenger) side.

    build_near(x, y, z, yaw_deg, plates=None)  -> ~850 tris, emit as lod 1 (near only)
    build_far(x, y, z, yaw_deg)   -> <= 60 tris, emit as lod 2 (far only)

Both return flat PNCK triangle lists of (abgr, x, y, z) with lighting baked by Mesh.bake() (the
same sun/ambient as every other zone mesh). There are no textures in the engine, so every detail
is geometry: the chrome grille with its slats, the hood star, the lamps, 15-hole hubcaps and the
licence plates, whose letters are pixel-font quads standing a few millimetres proud of a white
plate. The plate text is a parameter (`plates={"rear": ..., "front": ...}`, A-Z, 0-9 and space; in a
zone it comes from the hero_props entry in private/regions.yaml); the defaults are generic. y is the ground height at (x, z); the soft contact shadow is
drawn 1 cm above it, so pass the driveway surface height (terrain + paint lift) as y.
"""
import math

import numpy as np

from models.prims import box
from zone_common import Mesh, earcut_polygon, hexrgb
from shapely.geometry import Polygon

# ---------------------------------------------------------------- real W201 proportions
HL = 2.21            # half length (4.42 m overall, bumper to bumper)
HW = 0.835           # half body width (1.67 m; mirrors reach 0.862)
ROOF_Y = 1.40        # roof crown height (spec 1.38 m is to the roof edge-ish; the crown reads a little higher)
ZF, ZR = -1.42, 1.245    # axles (2.665 m wheelbase; 0.79 m front / 0.965 m rear overhang)
R_TYRE = 0.31        # 195/65 R15, about 0.62 m diameter
TRACK = 0.715        # half track (1.43 m)
TYRE_W = 0.185
ARCH_R = 0.362
SILL_Y = 0.22
FRONT_Z, REAR_Z = -2.15, 2.17          # front face / rear face planes (bumpers stand proud)
SH, IN = 0.045, 0.035                  # shoulder radius: drop and inset of the deck edge
# belt / deck height along the car (the slight W201 wedge): (z, y)
TOP = ((FRONT_Z, 0.745), (-1.95, 0.768), (-0.78, 0.838), (1.58, 0.90), (REAR_Z, 0.945))
GH_ROOF_HW = 0.635                     # half width at the roof edge (tumblehome)
ROOF_EDGE_Y = 1.375
WS_Z, ROOF_F, ROOF_R, C_Z = -0.78, -0.33, 0.99, 1.58   # windscreen base, roof ends, C-pillar base

# ---------------------------------------------------------------- colours
PAINT = hexrgb("A9141C")               # Signal Red 568: deep and saturated
SHEEN = hexrgb("DA7C86")               # sky reflection on the horizontal panels
CHROME = hexrgb("D3D8DD") * 1.10       # bright, slightly blue steel; still pops after shading
CHROME_LO = hexrgb("7C838A")            # the darker reflection at the bottom of vertical chrome
SILVER = hexrgb("CFCDC4")              # painted steel hubcap
RUBBER = hexrgb("232427")
TRIM = hexrgb("17191B")                # window surrounds, mirrors, handles, rubbing strip
PLASTIC = hexrgb("2D3135")             # bumpers / cladding (dark grey)
GLASS = hexrgb("1C2833")
GLASS_TOP = hexrgb("4A6582")           # windscreen / rear window catch the sky
WELL = hexrgb("0E0F10")
LAMP = hexrgb("EEF5FF") * 1.30          # clear glass, silver-white with a blue tint
LAMP_LO = hexrgb("CCD7E2") * 1.22       # (boosted: the nose faces away from the baked sun)
AMBER = hexrgb("F0920E")
TAIL_RED = hexrgb("E0262A")
TAIL_WHITE = hexrgb("E8E6E0")
GRILLE_DARK = hexrgb("1E2226")
SLAT = hexrgb("8C9399")
PLATE = hexrgb("F2F2EC")
INK = hexrgb("1B2C80")                 # dark blue
SHADOW_IN = hexrgb("3E3C38")
DRIVEWAY = hexrgb("BDB9AE")            # zone_style PAL["driveway"]; the shadow fades to it

PLATE_W, PLATE_H = 0.40, 0.20          # US plate is 0.305 x 0.152; ~1.3x so the text reads on a PSP
REAR_TEXT, FRONT_TEXT = "PSPNAV", "W201"   # generic defaults; real plate text is passed in (private)
SMALL_FONT_FROM = 6                    # plates with this many characters or more use the compact 3x5 font
FRONT_PLATE_X = 0.30                   # the front plate sits off-centre on the bumper, on the car's right (+x)
# hood cross-section: deck edge, crease, power-dome top ... (x, rise above the belt line)
HOOD_X = (-(HW - IN), -0.46, -0.27, 0.27, 0.46, HW - IN)
HOOD_Y = (0.0, 0.016, 0.034, 0.034, 0.016, 0.0)
TEXT_PROUD = 0.004                     # letters stand 4 mm off the plate (16-bit depth at 10 m: ~3 mm)

# 5x7 pixel font for the plate letters ('#' = ink). Proportional: the I is narrow.
FONT = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": ("###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "##..#", "#.#.#", "#..##", "#..##", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": ("####.", "....#", "....#", ".###.", "....#", "....#", "####."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": (".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."),
    " ": ("..",) * 7,
}
# Compact 3x5 font (M, N and W are wider, I is 1 wide) for long plates: at 3 m on the PSP each font
# column is ~1 screen pixel, where the 5x7 letters would already be mush.
FONT_SMALL = {
    "A": (".#.", "#.#", "###", "#.#", "#.#"),
    "B": ("##.", "#.#", "##.", "#.#", "##."),
    "C": (".##", "#..", "#..", "#..", ".##"),
    "D": ("##.", "#.#", "#.#", "#.#", "##."),
    "E": ("###", "#..", "###", "#..", "###"),
    "F": ("###", "#..", "##.", "#..", "#.."),
    "G": (".##", "#..", "#.#", "#.#", ".##"),
    "H": ("#.#", "#.#", "###", "#.#", "#.#"),
    "I": ("#", "#", "#", "#", "#"),
    "J": ("..#", "..#", "..#", "#.#", ".#."),
    "K": ("#.#", "#.#", "##.", "#.#", "#.#"),
    "L": ("#..", "#..", "#..", "#..", "###"),
    "M": ("#...#", "##.##", "#.#.#", "#...#", "#...#"),
    "N": ("#..#", "##.#", "#.##", "#..#", "#..#"),
    "O": (".#.", "#.#", "#.#", "#.#", ".#."),
    "P": ("##.", "#.#", "##.", "#..", "#.."),
    "Q": (".#.", "#.#", "#.#", "##.", ".##"),
    "R": ("##.", "#.#", "##.", "#.#", "#.#"),
    "S": (".##", "#..", ".#.", "..#", "##."),
    "T": ("###", ".#.", ".#.", ".#.", ".#."),
    "U": ("#.#", "#.#", "#.#", "#.#", "###"),
    "V": ("#.#", "#.#", "#.#", "#.#", ".#."),
    "W": ("#...#", "#...#", "#.#.#", "##.##", "#...#"),
    "X": ("#.#", "#.#", ".#.", "#.#", "#.#"),
    "Y": ("#.#", "#.#", ".#.", ".#.", ".#."),
    "Z": ("###", "..#", ".#.", "#..", "###"),
    "0": ("###", "#.#", "#.#", "#.#", "###"),
    "1": (".#.", "##.", ".#.", ".#.", "###"),
    "2": ("##.", "..#", ".#.", "#..", "###"),
    "3": ("##.", "..#", ".#.", "..#", "##."),
    "4": ("#.#", "#.#", "###", "..#", "..#"),
    "5": ("###", "#..", "##.", "..#", "##."),
    "6": (".##", "#..", "###", "#.#", "###"),
    "7": ("###", "..#", ".#.", ".#.", ".#."),
    "8": ("###", "#.#", "###", "#.#", "###"),
    "9": ("###", "#.#", "###", "..#", "##."),
    " ": (".",) * 5,
}


def plate_text(text):
    """Normalise plate text to the font's characters (upper case; unknown characters dropped)."""
    t = "".join(ch for ch in str(text).upper() if ch in FONT)
    return t.strip()                   # may be "" (a blank plate)


def plate_font(text):
    return FONT_SMALL if len(text) >= SMALL_FONT_FROM else FONT


class _PlateFonts(dict):
    """PLATE_FONTS[text] -> the font that plate text is drawn with (kept for callers/tests)."""
    def __missing__(self, text):
        return plate_font(text)


PLATE_FONTS = _PlateFonts()


def top(z):
    zs, ys = zip(*TOP)
    return float(np.interp(z, zs, ys))


def _finish(mesh, x, y, z, yaw_deg):
    points, colours = mesh.transformed(yaw_deg=yaw_deg, tx=x, ty=y, tz=z).bake()
    return [(colour, *point)
            for colour, point in zip(colours.ravel().tolist(), points.reshape(-1, 3).tolist())]


def _gquad(m, a, b, c, d, cols, out):
    """Quad with per-corner colours. Mesh.tri re-winds against `out` without reordering the
    colours, so wind it outward here first (reversing points and colours together)."""
    pts = np.array([a, b, c, d], float)
    cols = np.asarray(cols, float)
    if np.dot(np.cross(pts[1] - pts[0], pts[2] - pts[0]), out) < 0:
        pts, cols = pts[[0, 3, 2, 1]], cols[[0, 3, 2, 1]]
    m.quad(*map(tuple, pts), cols, out=out)


def _sheen(col, k):
    return col * (1 - k) + SHEEN * k


def _poly_x(m, pts_zy, x, col, side, two_sided=False):
    """Flat polygon in the plane x = const given (z, y) points, facing +-x."""
    tris = earcut_polygon(Polygon(pts_zy))
    for t in tris:
        m.tri(*[(x, y, z) for z, y in t], col, out=(side, 0, 0), two_sided=two_sided)


def _rect_z(m, x0, x1, y0, y1, z, col, facing):
    m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), col, out=(0, 0, facing))


def _rect_x(m, z0, z1, y0, y1, x, col, side):
    m.quad((x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0), col, out=(side, 0, 0))


def _arch(zc, n=9):
    """Wheel-arch outline from the front sill point over the top to the rear sill point."""
    t0 = math.asin((SILL_Y - R_TYRE) / ARCH_R)
    ts = np.linspace(t0, math.pi - t0, n)
    return [(zc - ARCH_R * math.cos(t), R_TYRE + ARCH_R * math.sin(t)) for t in ts]


# ---------------------------------------------------------------- licence plates
def _glyph_rects(ch, font=FONT):
    """Greedy rectangles covering a glyph: merge horizontal runs, then stack identical runs."""
    rows = font[ch]
    open_, done = {}, []
    for r, row in enumerate(rows):
        runs, c = [], 0
        while c < len(row):
            if row[c] == "#":
                s = c
                while c < len(row) and row[c] == "#":
                    c += 1
                runs.append((s, c))
            else:
                c += 1
        nxt = {}
        for run in runs:
            nxt[run] = open_.pop(run, r)        # extend the rectangle from the row above
        done += [(c0, c1, r0, r) for (c0, c1), r0 in open_.items()]
        open_ = nxt
    done += [(c0, c1, r0, len(rows)) for (c0, c1), r0 in open_.items()]
    return sorted(done)


def text_rects(text, width, height, font=FONT):
    """Letter rectangles (x0, x1, y0, y1) centred on (0, 0), fitted into width x height, laid out
    left to right along +x. Pixels are 1.35x taller than wide, like condensed plate lettering."""
    if not text:
        return []
    rows = len(font[text[0]])
    cols = sum(len(font[ch][0]) for ch in text) + (len(text) - 1)
    px = min(width / cols, height / (rows * 1.35))
    py = px * 1.35
    x = -cols * px / 2
    out = []
    for ch in text:
        for c0, c1, r0, r1 in _glyph_rects(ch, font):
            out.append((x + c0 * px, x + c1 * px, rows / 2 * py - r1 * py, rows / 2 * py - r0 * py))
        x += (len(font[ch][0]) + 1) * px
    return out


def _plate(m, cx, cy, z, facing, text):
    """Plate holder, white plate, and text quads, each layer `facing`-ward of the last."""
    hw, hh = PLATE_W / 2, PLATE_H / 2
    _rect_z(m, cx - hw - 0.012, cx + hw + 0.012, cy - hh - 0.012, cy + hh + 0.012, z, TRIM, facing)
    zp = z + facing * 0.003
    _rect_z(m, cx - hw, cx + hw, cy - hh, cy + hh, zp, PLATE, facing)
    zt = zp + facing * TEXT_PROUD
    # thin blue band along the top like the Indiana plate header
    _rect_z(m, cx - hw + 0.01, cx + hw - 0.01, cy + hh - 0.026, cy + hh - 0.016, zt, INK * 1.15, facing)
    for x0, x1, y0, y1 in text_rects(text, PLATE_W * 0.90, PLATE_H * 0.60, plate_font(text)):
        if facing < 0:            # seen from the front the viewer's right is -x: mirror the layout
            x0, x1 = -x1, -x0
        _rect_z(m, cx + x0, cx + x1, cy - 0.012 + y0, cy - 0.012 + y1, zt, INK, facing)


# ---------------------------------------------------------------- parts
def _body(m):
    paint_top = _sheen(PAINT, 0.18)
    stations = [z for z, _ in TOP]
    for side in (-1, 1):
        x = side * HW
        outline = ([(FRONT_Z, 0.45)] + _arch(ZF) + _arch(ZR) + [(REAR_Z, 0.47)]   # ends tuck behind the bumpers
                   + [(z, top(z) - SH) for z in reversed(stations)])
        _poly_x(m, outline, x, PAINT, side)
        # rounded shoulder between the flank and the deck
        for z0, z1 in zip(stations[:-1], stations[1:]):
            a, b = (x, top(z0) - SH, z0), (x, top(z1) - SH, z1)
            c, d = (side * (HW - IN), top(z1), z1), (side * (HW - IN), top(z0), z0)
            m.quad(a, b, c, d, _sheen(PAINT, 0.08), out=(side, 1.2, 0))
        # dark wheel wells: back panel plus a liner around each arch
        for zc in (ZF, ZR):
            arch = _arch(zc, 7)
            _poly_x(m, arch, side * 0.60, WELL, side)
            for (za, ya), (zb, yb) in zip(arch[:-1], arch[1:]):
                m.quad((side * 0.60, ya, za), (side * 0.60, yb, zb), (side * HW, yb, zb),
                       (side * HW, ya, za), WELL, out=(0, zc - (za + zb) / 2, R_TYRE - (ya + yb) / 2))
        xs = side * (HW + 0.004)
        _rect_x(m, ZF + 0.351, ZR - 0.351, SILL_Y, 0.305, xs, PLASTIC, side)          # sill cladding
        za, zb = -1.093, 0.918                                                      # rubbing strip
        m.quad((xs, 0.462, za), (xs, 0.488, zb), (xs, 0.513, zb), (xs, 0.485, za), TRIM, out=(side, 0, 0))
        # door shut lines
        for zl, y0 in ((-0.83, 0.31), (0.34, 0.31), (1.37, 0.665)):
            _rect_x(m, zl - 0.004, zl + 0.004, y0, top(zl) - SH - 0.01, side * (HW + 0.002), TRIM, side)
        for zh in (0.12, 1.15):                                                      # door handles
            _rect_x(m, zh, zh + 0.12, top(zh) - 0.07, top(zh) - 0.043, side * (HW + 0.006), TRIM, side)
        # mirror on the door, ahead of the front window
        box(m, side * 0.836, -0.60, 0.052, 0.10, top(-0.6) + 0.035, top(-0.6) + 0.13, TRIM)

    # hood: crowned, with the W201 power dome - a raised centre panel whose two crease lines run
    # back from the grille shell to the windscreen
    hx = HOOD_X
    hy = HOOD_Y
    hood = [FRONT_Z, -1.95, WS_Z]
    for z0, z1 in zip(hood[:-1], hood[1:]):
        for i in range(len(hx) - 1):
            q = [(hx[i], top(z0) + hy[i], z0), (hx[i + 1], top(z0) + hy[i + 1], z0),
                 (hx[i + 1], top(z1) + hy[i + 1], z1), (hx[i], top(z1) + hy[i], z1)]
            k = (0.10, 0.20, 0.24, 0.20, 0.10)[i]
            _gquad(m, *q, [_sheen(PAINT, k)] * 2 + [_sheen(PAINT, k + 0.05)] * 2, out=(0, 1, 0))
    # trunk lid (plain crown)
    hx = [-(HW - IN), -0.40, 0.40, HW - IN]
    hy = [0.0, 0.018, 0.018, 0.0]
    for i in range(3):
        q = [(hx[i], top(C_Z) + hy[i], C_Z), (hx[i + 1], top(C_Z) + hy[i + 1], C_Z),
             (hx[i + 1], top(REAR_Z) + hy[i + 1] * 0.6, REAR_Z), (hx[i], top(REAR_Z) + hy[i] * 0.6, REAR_Z)]
        m.quad(*q, paint_top, out=(0, 1, 0))
    # nose and tail faces
    for zf, facing, crown in ((FRONT_Z, -1, 1.0), (REAR_Z, 1, 0.6)):
        t = top(zf)
        yb = 0.45 if facing < 0 else 0.47
        if facing < 0:
            crest = [(x, t + y) for x, y in zip(HOOD_X[::-1], HOOD_Y[::-1])]
        else:
            crest = [(HW - IN, t), (0.40, t + 0.018 * crown), (-0.40, t + 0.018 * crown), (-(HW - IN), t)]
        pts = [(-HW, yb), (HW, yb), (HW, t - SH)] + crest + [(-HW, t - SH)]
        for i in range(1, len(pts) - 1):
            m.tri((*pts[0], zf), (*pts[i], zf), (*pts[i + 1], zf), PAINT * 0.97, out=(0, 0, facing))


def _gh_point(z, y, side, off=0.0):
    """A point on the tumblehome side of the glasshouse, pushed `off` metres outwards."""
    t0 = top(z)
    f = (y - t0) / (ROOF_EDGE_Y - t0)
    return (side * ((HW - IN) - f * ((HW - IN) - GH_ROOF_HW) + off), y, z)


def _greenhouse(m):
    bx = HW - IN
    ws = [(-bx, top(WS_Z), WS_Z), (bx, top(WS_Z), WS_Z), (GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F), (-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F)]
    rw = [(GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R), (-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R), (-bx, top(C_Z), C_Z), (bx, top(C_Z), C_Z)]
    for quad, outv in ((ws, (0, 0.85, -1)), (rw, (0, 1.2, 1))):
        # Rubber gasket as a ring around the pane, coplanar and not overlapping it: a pane drawn a few mm
        # proud of a full black quad z-fights on the PSP's 16-bit depth buffer (a jagged thick black rim).
        q = np.array(quad)
        c = q.mean(axis=0)
        inset = [tuple(p + (c - p) * np.array([0.03, 0.035, 0.035])) for p in q]
        for i in range(4):
            j = (i + 1) % 4
            m.quad(quad[i], quad[j], inset[j], inset[i], TRIM, out=outv)
        m.quad(*inset, GLASS * 0.25 + GLASS_TOP * 0.85, out=outv)      # sky reflection, flat
    # roof: two panels meeting at a slight crown
    rt = _sheen(PAINT, 0.22)
    for s in (-1, 1):
        m.quad((s * GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F), (s * GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R),
               (0, ROOF_Y, ROOF_R), (0, ROOF_Y, ROOF_F), rt, out=(s * 0.2, 1, 0))
    yb = top(WS_Z)
    for side in (-1, 1):
        def panel(pts, col, off):
            P = [_gh_point(z, y, side, off) for z, y in pts]
            tris = earcut_polygon(Polygon(pts))
            idx = {pt: i for i, pt in enumerate(pts)}
            for t in tris:
                m.tri(*[P[idx[(float(z), float(y))]] for z, y in t], col, out=(side, 0.45, 0))
        frame = [(WS_Z, yb), (C_Z, top(C_Z)), (ROOF_R, ROOF_EDGE_Y), (ROOF_F, ROOF_EDGE_Y)]
        panel(frame, TRIM, 0.0)
        def a_line(y):        # z of the A-pillar (windscreen side edge) at height y
            return WS_Z + (y - yb) / (ROOF_EDGE_Y - yb) * (ROOF_F - WS_Z)

        def c_line(y):        # z of the C-pillar rear edge at height y
            return C_Z + (y - top(C_Z)) / (ROOF_EDGE_Y - top(C_Z)) * (ROOF_R - C_Z)
        gt, b = ROOF_EDGE_Y - 0.027, (lambda zz: top(zz) + 0.024)
        panel([(WS_Z, yb), (WS_Z + 0.075, top(WS_Z + 0.075) + 0.004), (a_line(ROOF_EDGE_Y - 0.02) + 0.035, ROOF_EDGE_Y - 0.02),
               (ROOF_F, ROOF_EDGE_Y)], PAINT * 0.95, 0.003)                                  # A-pillar
        panel([(1.31, top(1.31) + 0.003), (C_Z, top(C_Z)), (ROOF_R, ROOF_EDGE_Y),
               (c_line(gt - 0.01) - 0.025, gt - 0.01)], PAINT * 0.95, 0.003)                 # C-pillar
        vy0, vy1 = top(1.3) + 0.15, top(1.3) + 0.22
        panel([(c_line(vy0) - 0.17, vy0), (c_line(vy0) - 0.05, vy0), (c_line(vy1) - 0.05, vy1),
               (c_line(vy1) - 0.12, vy1)], TRIM, 0.006)                                     # C-pillar vent
        fz = a_line(b(WS_Z + 0.1)) + 0.06
        for g in ([(fz, b(fz)), (0.29, b(0.29)), (0.29, gt), (a_line(gt) + 0.05, gt)],      # front door
                  [(0.39, b(0.39)), (0.85, b(0.85)), (0.85, gt), (0.39, gt)],            # rear door
                  [(0.89, b(0.89)), (1.27, b(1.27)), (c_line(gt) - 0.035, gt), (0.89, gt)]):  # quarter light
            panel(g, GLASS, 0.010)               # proud enough of the frame for a 16-bit depth buffer


def _front(m, front_text=FRONT_TEXT):
    z0 = FRONT_Z
    # grille shell: chrome sides, top sloping back into the hood, dark mesh, horizontal slats
    gx, gy0, gy1, gz = 0.20, 0.50, 0.815, -2.163
    for s in (-1, 1):
        m.quad((s * gx, gy0, z0), (s * gx, gy0, gz), (s * gx, gy1, gz), (s * gx, gy1, z0), CHROME * 0.72, out=(s, 0, 0))
    m.quad((-gx, gy1, gz), (gx, gy1, gz), (gx - 0.02, top(-2.12) + HOOD_Y[2] + 0.004, -2.12), (-gx + 0.02, top(-2.12) + HOOD_Y[2] + 0.004, -2.12), CHROME, out=(0, 1, -0.5))
    _gquad(m, (-gx, gy0, gz), (gx, gy0, gz), (gx, gy1, gz), (-gx, gy1, gz), [CHROME_LO, CHROME_LO, CHROME, CHROME], out=(0, 0, -1))
    _rect_z(m, -gx + 0.028, gx - 0.028, gy0 + 0.026, gy1 - 0.026, gz - 0.003, GRILLE_DARK, -1)
    for k in range(6):
        y = gy0 + 0.05 + k * 0.042
        _rect_z(m, -gx + 0.03, gx - 0.03, y, y + 0.014, gz - 0.006, SLAT, -1)
    _rect_z(m, -0.007, 0.007, gy0 + 0.026, gy1 - 0.026, gz - 0.007, CHROME * 0.95, -1)   # centre rib
    # the three-pointed star standing on the shell
    sz, cy, r = -2.135, 0.868, 0.034
    m.quad((-0.005, 0.812, sz), (0.005, 0.812, sz), (0.005, cy - r, sz), (-0.005, cy - r, sz), CHROME, out=(0, 0, -1), two_sided=True)
    ring = [(r * math.sin(a), cy + r * math.cos(a)) for a in np.linspace(0, math.tau, 9)[:-1]]
    for i in range(8):
        (ax, ay), (bx, by) = ring[i], ring[(i + 1) % 8]
        m.quad((ax, ay, sz), (bx, by, sz), (bx * 0.8, cy + (by - cy) * 0.8, sz), (ax * 0.8, cy + (ay - cy) * 0.8, sz),
               CHROME, out=(0, 0, -1), two_sided=True)
    for a in (0.0, 2 * math.pi / 3, 4 * math.pi / 3):
        tip = (r * 0.85 * math.sin(a), cy + r * 0.85 * math.cos(a), sz)
        bl = (0.007 * math.sin(a + 1.9), cy + 0.007 * math.cos(a + 1.9), sz)
        br = (0.007 * math.sin(a - 1.9), cy + 0.007 * math.cos(a - 1.9), sz)
        m.tri(tip, bl, br, CHROME, out=(0, 0, -1), two_sided=True)
    # headlamps: black bezel, clear lens (lighter at the top), amber indicator outboard
    for s in (-1, 1):
        x0, x1, xa = 0.226, 0.788, 0.60
        a, b = sorted((s * (x0 - 0.01), s * (x1 + 0.01)))
        _rect_z(m, a, b, 0.508, 0.722, z0 - 0.003, TRIM, -1)
        a, b = sorted((s * x0, s * (xa - 0.006)))
        lens = np.array([LAMP_LO, LAMP_LO, LAMP, LAMP])
        _gquad(m, (a, 0.516, z0 - 0.006), (b, 0.516, z0 - 0.006), (b, 0.713, z0 - 0.006), (a, 0.713, z0 - 0.006),
               lens, out=(0, 0, -1))
        a, b = sorted((s * xa, s * x1))
        _rect_z(m, a, b, 0.516, 0.713, z0 - 0.006, AMBER, -1)
    # bumper
    _bumper(m, -1.75, -2.11, -HL, 0.24, 0.50)
    _rect_z(m, -0.80, 0.80, 0.395, 0.42, -HL - 0.002, TRIM, -1)          # rub strip on the bumper face
    _plate(m, FRONT_PLATE_X, 0.335, -HL - 0.002, -1, front_text)


def _bumper(m, zw, zc, ze, y0, y1):
    """Wrap-around bumper: plan outline from the wheel-arch end zw round the chamfer zc to ze."""
    w = HW + 0.008
    plan = [(-w, zw), (-w, zc), (-w + 0.065, ze), (w - 0.065, ze), (w, zc), (w, zw)]
    sgn = 1 if ze > 0 else -1
    for (ax, az), (bx, bz) in zip(plan[:-1], plan[1:]):
        nx, nz = bz - az, -(bx - ax)
        if nx * ax + nz * az < 0:
            nx, nz = -nx, -nz
        m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), PLASTIC, out=(nx, 0, nz))
    for i in range(1, len(plan) - 1):
        m.tri((plan[0][0], y1, plan[0][1]), (plan[i][0], y1, plan[i][1]), (plan[i + 1][0], y1, plan[i + 1][1]),
              PLASTIC * 1.1, out=(0, 1, 0))
    del sgn


def _rear(m, rear_text=REAR_TEXT):
    z0 = REAR_Z + 0.003
    for s in (-1, 1):
        # ribbed tail lamp: outboard amber, red, white reverse, red, with dark ribs across
        a, b = sorted((s * 0.29, s * 0.81))
        _rect_z(m, a, b, 0.545, 0.81, z0, TRIM, 1)
        segs = ((0.665, 0.80, AMBER), (0.50, 0.66, TAIL_RED), (0.42, 0.495, TAIL_WHITE), (0.30, 0.415, TAIL_RED))
        for xa, xb, col in segs:
            a, b = sorted((s * xa, s * xb))
            _rect_z(m, a, b, 0.555, 0.80, z0 + 0.002, col, 1)
        a, b = sorted((s * 0.30, s * 0.80))
        for y in (0.615, 0.675, 0.735):
            _rect_z(m, a, b, y, y + 0.009, z0 + 0.004, TRIM, 1)
    _rect_z(m, -0.022, 0.022, 0.86, 0.904, z0, CHROME, 1)                 # boot-lid star badge
    _rect_z(m, 0.47, 0.62, 0.835, 0.853, z0, CHROME, 1)                   # "190 D" script (right, seen from behind)
    _bumper(m, 1.60, 2.12, HL, 0.25, 0.52)
    _rect_z(m, -0.80, 0.80, 0.41, 0.435, HL + 0.002, TRIM, 1)
    _plate(m, 0.0, 0.66, z0, 1, rear_text)


def build_wheel(m, side, zc, *, detail=True):
    n = 12
    ang = [i * math.tau / n + math.pi / n for i in range(n)]
    rv = R_TYRE / math.cos(math.pi / n)      # vertex radius: the flats (and the contact patch) sit at R_TYRE
    xo, xi = side * (TRACK + TYRE_W / 2), side * (TRACK - TYRE_W / 2)
    ring = [(R_TYRE + rv * math.cos(a), zc + rv * math.sin(a)) for a in ang]
    for i in range(n):
        (ya, za), (yb, zb) = ring[i], ring[(i + 1) % n]
        mid = (0, (ya + yb) / 2 - R_TYRE, (za + zb) / 2 - zc)
        m.quad((xi, ya, za), (xi, yb, zb), (xo, yb, zb), (xo, ya, za), RUBBER, out=mid)
    for i in range(1, n - 1):
        m.tri((xo, *ring[0]), (xo, *ring[i]), (xo, *ring[i + 1]), RUBBER * 1.05, out=(side, 0, 0))
    if not detail:
        _rect_x(m, zc - 0.11, zc + 0.11, R_TYRE - 0.11, R_TYRE + 0.11, xo + side * 0.004,
                SILVER * 0.8, side)
        for i in range(1, n - 1):
            m.tri((xi, *ring[0]), (xi, *ring[i]), (xi, *ring[i + 1]), RUBBER, out=(-side, 0, 0))
        return
    # hubcap: silver dish, 15 slots near the rim, star in the middle
    xh = xo + side * 0.003
    hub = [(R_TYRE + 0.19 * math.cos(a), zc + 0.19 * math.sin(a)) for a in ang]
    for i in range(1, n - 1):
        m.tri((xh, *hub[0]), (xh, *hub[i]), (xh, *hub[i + 1]), SILVER, out=(side, 0, 0))
    xs = xh + side * 0.003
    for k in range(15):
        a = k * math.tau / 15
        slot = [(xs, R_TYRE + r * math.cos(a + da), zc + r * math.sin(a + da))
                for r, da in ((0.132, -0.09), (0.176, -0.075), (0.176, 0.075), (0.132, 0.09))]
        m.quad(*slot, PLASTIC, out=(side, 0, 0))
    for k in range(5):                  # five small holes round the star
        a = k * math.tau / 5 + 0.3
        pc = (R_TYRE + 0.072 * math.cos(a), zc + 0.072 * math.sin(a))
        m.tri((xs, pc[0] + 0.011, pc[1]), (xs, pc[0] - 0.007, pc[1] + 0.01), (xs, pc[0] - 0.007, pc[1] - 0.01),
              PLASTIC, out=(side, 0, 0))
    for k in range(3):
        a = k * math.tau / 3
        m.tri((xs, R_TYRE + 0.036 * math.cos(a), zc + 0.036 * math.sin(a)),
              (xs, R_TYRE + 0.008 * math.cos(a + 2.0), zc + 0.008 * math.sin(a + 2.0)),
              (xs, R_TYRE + 0.008 * math.cos(a - 2.0), zc + 0.008 * math.sin(a - 2.0)), PLASTIC, out=(side, 0, 0))


def _far_static_wheel(m, side, zc):
    x0 = side * HW
    hexs = [(x0 + side * 0.008, R_TYRE + R_TYRE * math.cos(a), zc + R_TYRE * math.sin(a))
            for a in np.arange(6) * math.tau / 6]
    for i in range(1, 5):
        m.tri(hexs[0], hexs[i], hexs[i + 1], RUBBER, out=(side, 0, 0))
    _rect_x(m, zc - 0.11, zc + 0.11, R_TYRE - 0.11, R_TYRE + 0.11, x0 + side * 0.012, SILVER * 0.8, side)


def _shadow(m, ground, inner=(0.82, 2.12), outer=(1.04, 2.40), far=False):
    """Soft contact shadow 1 cm above the ground: dark core fading to the ground colour."""
    y = 0.01
    ix, iz = inner
    ox, oz = outer
    core = SHADOW_IN * 0.5 + ground * 0.5
    ic = [(-ix, y, -iz), (ix, y, -iz), (ix, y, iz), (-ix, y, iz)]
    if far:
        m.quad(*ic, core * 1.15, out=(0, 1, 0))
        return
    oc = [(-ox, y, -oz), (ox, y, -oz), (ox, y, oz), (-ox, y, oz)]
    m.quad(*ic, core, out=(0, 1, 0))
    for i in range(4):
        j = (i + 1) % 4
        _gquad(m, oc[i], oc[j], ic[j], ic[i], [ground, ground, core, core], out=(0, 1, 0))


# ---------------------------------------------------------------- builders
def build_near(x, y, z, yaw_deg=0.0, *, shadow=True, ground_rgb=DRIVEWAY, plates=None, wheels=True):
    """Full-detail hero mesh (emit as lod 1). Front of the car faces compass bearing yaw_deg.
    plates = {"rear": TEXT, "front": TEXT} overrides the generic default plate text."""
    plates = plates or {}
    rear_text = plate_text(plates.get("rear", REAR_TEXT))
    front_text = plate_text(plates.get("front", FRONT_TEXT))
    m = Mesh()
    if shadow:
        _shadow(m, np.asarray(ground_rgb, float))
    if wheels:
        for side in (-1, 1):
            for zc in (ZF, ZR):
                build_wheel(m, side, zc)
    _body(m)
    _greenhouse(m)
    _front(m, front_text)
    _rear(m, rear_text)
    return _finish(m, x, y, z, yaw_deg)


def build_far(x, y, z, yaw_deg=0.0, *, shadow=True, ground_rgb=DRIVEWAY, wheels=True):
    """<= 60-triangle stand-in (emit as lod 2): wedge body, dark glasshouse, wheels, lamps."""
    m = Mesh()
    if shadow:
        _shadow(m, np.asarray(ground_rgb, float), far=True)
    yf, yr, yb = top(-HL + 0.04), top(HL - 0.04), 0.24
    for side in (-1, 1):
        x0 = side * HW
        m.quad((x0, yb, -HL), (x0, yb, HL), (x0, yr, HL), (x0, yf, -HL), PAINT, out=(side, 0, 0))
        gh = [(WS_Z, top(WS_Z)), (C_Z, top(C_Z)), (ROOF_R, ROOF_EDGE_Y), (ROOF_F, ROOF_EDGE_Y)]
        m.quad(*[_gh_point(zz, yy, side) for zz, yy in gh], GLASS, out=(side, 0.45, 0))
        if wheels:
            for zc in (ZF, ZR):
                _far_static_wheel(m, side, zc)
    bx = HW - IN
    m.quad((-HW, yf, -HL), (HW, yf, -HL), (bx, top(WS_Z), WS_Z), (-bx, top(WS_Z), WS_Z), _sheen(PAINT, 0.2), out=(0, 1, 0))
    m.quad((-bx, top(C_Z), C_Z), (bx, top(C_Z), C_Z), (HW, yr, HL), (-HW, yr, HL), _sheen(PAINT, 0.2), out=(0, 1, 0))
    ws = [(-bx, top(WS_Z), WS_Z), (bx, top(WS_Z), WS_Z), (GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F), (-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F)]
    rw = [(-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R), (GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R), (bx, top(C_Z), C_Z), (-bx, top(C_Z), C_Z)]
    m.quad(*ws, GLASS_TOP * 0.8, out=(0, 0.85, -1))
    m.quad(*rw, GLASS_TOP * 0.8, out=(0, 1.2, 1))
    m.quad((-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F), (GH_ROOF_HW, ROOF_EDGE_Y, ROOF_F), (GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R),
           (-GH_ROOF_HW, ROOF_EDGE_Y, ROOF_R), _sheen(PAINT, 0.22), out=(0, 1, 0))
    for zf, facing, yt in ((-HL, -1, yf), (HL, 1, yr)):
        _rect_z(m, -HW, HW, 0.33, yt, zf, PAINT * 0.97, facing)
        _rect_z(m, -HW, HW, yb, 0.33 if facing < 0 else 0.52, zf + facing * 0.004, PLASTIC, facing)
        for s in (-1, 1):
            a, b = sorted((s * 0.23, s * 0.79))
            if facing < 0:
                _rect_z(m, a, b, 0.53, 0.69, zf - 0.006, LAMP_LO if s < 0 else LAMP_LO * 0.95, -1)
            else:
                _rect_z(m, a, b, 0.555, 0.80, zf + 0.006, TAIL_RED, 1)
    return _finish(m, x, y, z, yaw_deg)


def _tri_count(verts):
    return len(verts) // 3


MODEL_INFO = {
    "name": "Mercedes-Benz 190D (W201), 1985, Signal Red",
    "length_m": 2 * HL,
    "width_m": 2 * HW,                 # body; mirrors add ~2.7 cm a side (overall 1.724 m)
    "height_m": ROOF_Y,
    "wheelbase_m": ZR - ZF,
    "track_m": 2 * TRACK,
    "tyre_diameter_m": 2 * R_TYRE,
    "front": "local -z (yaw_deg = compass bearing of the nose, like suburb_props)",
    "origin": "centre of the footprint, on the ground",
    "plates": {"rear": REAR_TEXT, "front": FRONT_TEXT},
    "plate_size_m": (PLATE_W, PLATE_H),
    "lod": {"near": 1, "far": 2},
    "shadow": "contact shadow 1 cm above y: 1.64 x 4.24 m dark core fading to ground_rgb at 2.08 x 4.80 m",
    "docs": __doc__,
}
MODEL_INFO["tris_near"] = _tri_count(build_near(0, 0, 0))
MODEL_INFO["tris_far"] = _tri_count(build_far(0, 0, 0))
