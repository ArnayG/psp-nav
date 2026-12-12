"""Procedural pixel-art material tiles for the textured 3D world (PNTX, docs/FORMATS.md).

    python tools/textures/make_tiles.py            # writes tools/textures/<set>/*.png + materials.yaml

Every tile is generated deterministically (numpy RNG with a fixed seed per material), made seamless
(all noise is periodic, all patterns wrap), and quantised to at most 16 colours (4-bit CLUT) without
dithering. PNGs are saved as palette (P-mode) images, so the CLUT can be read straight from the file.

Design rules (PSP: 480x272, tiles seen at 1-3 m per repeat from ~5-40 m):
  * features are 3-4+ texels wide (brick courses, siding boards, shingle courses), 1 texel joints;
    finer detail turns into shimmer when minified;
  * tinted materials (tint: true) are bright and near-neutral, with the pattern in luminance, so the
    vertex colour (baked light x per-house colour / mean_rgb) varies the palette per house without
    exceeding 1.0;
  * untinted materials (grass, asphalt, mulch, pavers, bark, windows) carry their own colour; builders
    give them a grey vertex colour (baked light only).
See the header written into materials.yaml for the schema.
"""
import os

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))

# global material ids (stable; 0 is reserved for "untextured"). A name has the same id in every set.
IDS = {
    "brick_red": 1, "brick_buff": 2, "siding_lap": 3, "shingle_arch": 4, "stucco": 5, "ledgestone": 6,
    "window_colonial": 7, "shutter": 8, "garage_raised_panel": 9, "garage_carriage": 10, "concrete": 11,
    "asphalt": 12, "grass": 13, "mulch": 14, "pavers": 15, "bark": 16, "clay_tile_roof": 17,
    "sandstone_ashlar": 18, "window_casement": 19, "glass_curtain": 20,
    "slate_roof": 21, "metal_roof": 22,
}
# campus style tiles (make_campus_tiles.py, set campus_styles), registered here so ids stay global
IDS.update({
    "limestone_ashlar": 23, "gothic_rubble": 24, "brick_flemish": 25, "concrete_board": 26,
    "precast_panel": 27, "rusticated_stone": 28, "copper_roof": 29, "membrane_roof": 30,
    "window_gothic": 31, "window_ribbon": 32, "window_arched": 33, "grass_lush": 34, "grass_dry": 35,
    "grass_tropical": 36, "brick_paving": 37, "bluestone_flags": 38, "concrete_slab": 39,
    "decomposed_granite": 40,
})
# campus facade bay tiles (make_facade_tiles.py, set campus_facades: level-1 window bays)
IDS.update({"bay_gothic": 41, "bay_georgian": 42, "bay_classical": 43, "bay_modern": 44, "bay_brutalist": 45})
IDS.update({"bay_gothic_tracery": 59})      # opt-in Collegiate Gothic bay (campus style facade_params.gothic.bay)
IDS.update({"marble_panel": 60})            # Georgia marble panel facing (make_campus_tiles.py; Emory's Quadrangle)
IDS.update({"bay_modern_vertical": 61})     # tall glazing strips between piers (facade:glazing=vertical)
# Stanford Open Campus Map tiles (make_ocm_tiles.py, set stanford_ocm: cut from the dataset's own DbCL textures)
IDS.update({"ocm_quad_sandstone": 46, "ocm_rockface": 47,
            "ocm_walk_tiles": 50, "ocm_church_stone": 51, "ocm_church_tile": 52, "ocm_memchu_gable": 53,
            "ocm_memchu_loggia": 54, "ocm_buff_brick": 56, "ocm_rubble": 57,
            "ocm_clay_field": 58})


# ------------------------------------------------------------------ helpers
def vnoise(n, cells, rng, h=None, cells_y=None):
    """Periodic smooth value noise in [0, 1], shape (h or n, n); `cells` lattice cells across."""
    h = h or n
    cy = cells_y or cells
    g = rng.random((cy, cells))
    def axis(m, c):
        x = np.arange(m) * c / m
        i0 = np.floor(x).astype(int)
        f = x - i0
        f = f * f * (3 - 2 * f)
        return i0 % c, (i0 + 1) % c, f
    x0, x1, fx = axis(n, cells)
    y0, y1, fy = axis(h, cy)
    a = g[np.ix_(y0, x0)]; b = g[np.ix_(y0, x1)]; c = g[np.ix_(y1, x0)]; d = g[np.ix_(y1, x1)]
    fx = fx[None, :]; fy = fy[:, None]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def fbm(n, rng, octaves=((4, 0.5), (8, 0.3), (16, 0.2)), h=None):
    out = np.zeros((h or n, n))
    for cells, w in octaves:
        out += w * vnoise(n, cells, rng, h=h, cells_y=max(1, cells * (h or n) // n))
    return out / sum(w for _, w in octaves)


def rgb(*c):
    return np.array(c, dtype=np.float64)


def hexc(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


def solid(h, w, col):
    return np.ones((h, w, 3)) * col


def partition(total, lo, hi, rng):
    """Random lengths in [lo, hi] summing exactly to total."""
    out = []
    left = total
    while left > 0:
        if left <= hi:
            if left < lo and out:
                out[-1] += left
            else:
                out.append(left)
            break
        L = int(rng.integers(lo, hi + 1))
        if left - L < lo:
            L = left - lo if left - lo >= lo else left
        out.append(L)
        left -= L
    return out


def quantise(img, colours=16):
    a = (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)
    im = Image.fromarray(a, "RGB")
    if len(np.unique(a.reshape(-1, 3), axis=0)) <= colours:
        return im.quantize(colors=colours, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
    return im.quantize(colors=colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)


# ------------------------------------------------------------------ painterly helpers (docs/ART.md 7)
MORTAR = hexc("#CFC2A8")                    # warm mortar / joint colour (art bible 7)


def blotches(n, rng, amp=0.08, h=None, scales=((2, 0.5), (4, 0.3), (8, 0.2))):
    """Soft value variation 1 +- amp at 2-3 scales (big blotches, never per-texel noise), periodic.
    `scales` are lattice cells across the tile: 2 / 4 / 8 cells = 32 / 16 / 8-texel blotches at 64."""
    f = fbm(n, rng, scales, h=h)
    f = (f - f.mean()) / max(float(f.std()), 1e-6)
    return 1.0 + amp * np.clip(f / 2.0, -1.0, 1.0)


def hue_shift(c, deg):
    """Rotate an RGB colour (or array of them) about the grey axis by deg degrees."""
    a = np.radians(deg)
    k = np.ones(3) / np.sqrt(3.0)
    cs, sn = np.cos(a), np.sin(a)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    R = np.eye(3) * cs + sn * K + (1 - cs) * np.outer(k, k)
    return np.asarray(c, dtype=np.float64) @ R.T


def jitter(rng, col, val=0.08, hue=3.0):
    """Per-element colour variance: value +- val, hue +- hue degrees."""
    return hue_shift(col, rng.uniform(-hue, hue)) * (1.0 + rng.uniform(-val, val))


# ------------------------------------------------------------------ masonry
def brick(rng, base, var, mortar=MORTAR, size=64, course=4, length=16):
    """Running bond: courses of `course` texels (course-1 brick + 1 warm mortar joint), bricks `length`
    long; per-brick tone + small hue jitter, a lit top row and a shaded bottom row per brick, and soft
    blotches at three scales over the whole wall (weighted to the smaller scales: the 2 m repeat of a
    big blotch would show as a grid on long walls)."""
    blot = blotches(size, rng, 0.06, scales=((2, 0.25), (4, 0.4), (8, 0.35)))
    img = solid(size, size, mortar) * blot[..., None]
    for r in range(size // course):
        y0 = r * course
        off = (length // 2) * (r % 2) + int(rng.integers(-1, 2)) * (r % 3 == 0)
        for b in range(size // length):
            t = jitter(rng, base * (1 + var[int(rng.integers(len(var)))]), 0.03, 2.5)
            for x in range(length - 1):
                xx = (off + b * length + x) % size
                for k in range(course - 1):
                    yy = y0 + k
                    shade = 1.06 if k == 0 else (0.90 if k == course - 2 else 1.0)
                    img[yy, xx] = t * shade * blot[yy, xx]
    return img


def brick_red(rng):
    return brick(rng, rgb(0.80, 0.55, 0.47), (-0.10, -0.05, 0.0, 0.05, 0.09))


def brick_buff(rng):
    return brick(rng, rgb(0.85, 0.73, 0.57), (-0.08, -0.04, 0.0, 0.04, 0.07), mortar=MORTAR * 1.10)


def ledgestone(rng, size=64):
    """Stacked ledgestone: random-length stones in 3-6 texel courses, warm dark recess between them."""
    blot = blotches(size, rng, 0.07)
    img = solid(size, size, rgb(0.38, 0.33, 0.28)) * blot[..., None]
    tones = [rgb(0.82, 0.78, 0.70), rgb(0.72, 0.68, 0.61), rgb(0.88, 0.84, 0.76), rgb(0.66, 0.62, 0.56),
             rgb(0.80, 0.73, 0.62), rgb(0.92, 0.89, 0.83)]
    y = 0
    for hgt in partition(size, 3, 6, rng):
        x0 = int(rng.integers(size))
        x = 0
        for L in partition(size, 5, 18, rng):
            t = jitter(rng, tones[int(rng.integers(len(tones)))], 0.04, 3.0)
            for dx in range(L - 1):
                xx = (x0 + x + dx) % size
                for k in range(hgt - 1):
                    yy = y + k
                    s = 1.08 if k == 0 else (0.86 if k == hgt - 2 and hgt > 3 else 1.0)
                    img[yy, xx] = t * s * blot[yy, xx]
            x += L
        y += hgt
    return img


def sandstone_ashlar(rng, size=64):
    """Big dressed (rusticated) sandstone blocks: 16-texel courses, 32-texel blocks, half offset, light
    warm joints with a crisp shadow under each block; each block has its own tone and hue, a lit top
    edge, and soft weathering blotches run over the wall at three scales."""
    blot = blotches(size, rng, 0.06, scales=((2, 0.55), (4, 0.3), (8, 0.15)))
    img = solid(size, size, MORTAR * 1.14) * blot[..., None]
    tones = [rgb(0.89, 0.79, 0.63), rgb(0.86, 0.75, 0.58), rgb(0.92, 0.83, 0.68), rgb(0.83, 0.73, 0.57),
             rgb(0.89, 0.77, 0.60)]
    for r in range(size // 16):
        off = 16 * (r % 2)
        for b in range(size // 32):
            t = jitter(rng, tones[int(rng.integers(len(tones)))], 0.03, 2.5)
            for x in range(31):
                xx = (off + b * 32 + x) % size
                for k in range(15):
                    yy = r * 16 + k
                    s = 1.06 if k == 0 else (0.76 if k == 14 else (0.92 if (k == 13 or x == 30) else 1.0))
                    img[yy, xx] = t * s * blot[yy, xx]
    return img


def stucco(rng, size=32):
    """Sand-finish stucco: only soft trowel blotches at three scales (no speckle)."""
    v = 0.90 * blotches(size, rng, 0.04)
    return v[..., None] * rgb(1.0, 0.99, 0.96)


# ------------------------------------------------------------------ siding, roofs
def siding_lap(rng, size=32, board=4):
    """Horizontal lap siding: bright board face fading down to a dark shadow line under each lap; boards
    vary a little in value, with soft blotches over the wall."""
    prof = {4: [0.98, 0.94, 0.89, 0.66]}[board]
    blot = blotches(size, rng, 0.035)
    img = np.zeros((size, size, 3))
    for y in range(size):
        if y % board == 0:
            bv = 1.0 + rng.uniform(-0.025, 0.025)
        v = prof[y % board] * bv * blot[y]
        img[y] = v[:, None] * rgb(0.98, 0.98, 0.97)
    return img


def shingle_arch(rng, size=64, course=8):
    """Architectural (laminated) shingles: random-width tabs per course, each with its own value (+-8%)
    and hue (+-3 deg); a sunlit highlight along the top edge of every row, a shadow line at the butt,
    darker 'dragon tooth' laminate patches and soft weathering blotches (no granule speckle)."""
    img = np.zeros((size, size, 3))
    base = rgb(0.78, 0.77, 0.76)
    blot = blotches(size, rng, 0.06)
    for r in range(size // course):
        y0 = r * course
        x0 = int(rng.integers(size))
        x = 0
        for L in partition(size, 4, 11, rng):
            t = jitter(rng, base, 0.08, 3.0)
            tooth = rng.random() < 0.45
            for dx in range(L):
                xx = (x0 + x + dx) % size
                for k in range(course):
                    yy = y0 + k
                    if k == course - 1:
                        c = base * 0.56                    # shadow under the next course
                    elif dx == L - 1:
                        c = t * 0.74                       # gap between tabs
                    elif k == 0:
                        c = t * 1.14                       # top-edge highlight of the row
                    elif tooth and k >= course - 4:
                        c = t * 0.80
                    else:
                        c = t
                    img[yy, xx] = c * blot[yy, xx]
            x += L
    return img


def clay_tile_roof(rng, size=64, col=8, row=16):
    """Mission / barrel clay tiles: alternating convex caps (lit crest) and concave pans in 8-texel
    columns, 16-texel rows; every tile has its own value (+-8%) and hue (+-3 deg) (blended clay), a
    highlight along the top edge of each row and an overlap shadow at its foot."""
    img = np.zeros((size, size, 3))
    base = rgb(0.93, 0.76, 0.65)
    cap = [0.62, 0.86, 1.00, 1.05, 0.98, 0.88, 0.70, 0.55]
    pan = [0.70, 0.66, 0.62, 0.60, 0.60, 0.62, 0.66, 0.70]
    blot = blotches(size, rng, 0.06)
    for c in range(size // col):
        is_cap = c % 2 == 0
        offs = (row // 2) * (c % 2)
        for r in range(size // row):
            t = jitter(rng, base, 0.08, 3.0)
            for k in range(row):
                yy = (offs + r * row + k) % size
                along = 1.14 if k == 0 else (1.07 if k == 1 else (0.68 if k == row - 1 else (0.84 if k == row - 2 else 1.0)))
                for dx in range(col):
                    xx = c * col + dx
                    p = (cap if is_cap else pan)[dx]
                    img[yy, xx] = t * p * along * blot[yy, xx]
    return img * 1.14


# ------------------------------------------------------------------ openings (per quad)
GLASS_TOP, GLASS_BOT = hexc("#9CC3E6"), hexc("#3E5672")   # sky reflection, top to bottom (art bible 7)
GLINT = hexc("#DCEBF7")


def _glass(h, w, rng, glint=True):
    """Glass: vertical sky gradient (banded so it survives 16 colours) and one diagonal glint."""
    y = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    t = np.round(y * 5) / 5
    img = GLASS_TOP * (1 - t)[..., None] + GLASS_BOT * t[..., None]
    if glint:
        xx, yy = np.meshgrid(np.arange(w), np.arange(h))
        d = (xx + yy) - int(w * 0.62)                      # one 45-degree band, upper left half
        band = (d >= 0) & (d < 3) & (yy < h * 0.62)
        img[band] = GLINT
        img[(d == 3) & (yy < h * 0.62)] = GLASS_TOP * 1.04
    return img


def window_colonial(rng, size=32):
    """Double-hung window, 6-over-6 colonial grids: white frame, meeting rail, sky-reflecting glass."""
    W = rgb(0.96, 0.96, 0.94)
    img = _glass(size, size, rng)
    img[:2, :] = W; img[-2:, :] = W; img[:, :2] = W; img[:, -2:] = W
    img[15:17, :] = W                                          # meeting rail
    img[17, 2:-2] = rgb(0.70, 0.70, 0.68)                      # rail shadow on the lower sash
    for x in (11, 20):                                         # 3 lites across
        img[:, x] = rgb(0.90, 0.90, 0.88)
    for y in (8, 24):                                          # 2 rows per sash
        img[y, :] = rgb(0.90, 0.90, 0.88)
    img[2, 2:-2] = rgb(0.62, 0.62, 0.60)                       # head shadow
    img[-3, 2:-2] = rgb(0.98, 0.98, 0.97)                      # sill highlight
    return img


def window_casement(rng, size=32):
    """Campus / commercial window: deeper cream frame, 2x3 lites, sky-reflecting glass."""
    F = rgb(0.92, 0.88, 0.80)
    img = _glass(size, size, rng)
    img[:3, :] = F; img[-3:, :] = F; img[:, :3] = F; img[:, -3:] = F
    img[:, 15:17] = F
    for y in (12, 21):
        img[y, :] = F * 0.95
    img[3, 3:-3] = F * 0.6
    img[3:-3, 3] = F * 0.7
    return img


def shutter(rng, size=32):
    """Louvred shutter, near white (the vertex colour gives it its colour): stiles, rails, two
    louvre panels of 2-texel slats."""
    img = solid(size, size, rgb(0.90, 0.90, 0.90))
    for y in range(3, size - 3):
        if 15 <= y <= 16:
            continue
        img[y, 4:-4] = 0.98 if y % 2 else 0.66
    img[:, 3] = 0.72; img[:, -4] = 0.95
    img[2, 3:-3] = 0.72; img[17, 4:-4] = 0.72
    img[:, :1] = 0.80; img[:, -1:] = 0.80
    return img


def garage_raised_panel(rng, size=32):
    """Sectional raised-panel door: 4 sections high x 4 panels per 2.44 m width (u repeats across the
    door width, v spans the door height)."""
    img = solid(size, size, rgb(0.93, 0.93, 0.92))
    for s in range(4):
        y0 = s * 8
        img[y0 + 7, :] = 0.56                                  # section joint
        img[y0, :] = 0.98
        for p in range(4):
            x0 = p * 8
            img[y0 + 2:y0 + 6, x0 + 1:x0 + 7] = 0.88           # recessed field
            img[y0 + 1, x0 + 1:x0 + 7] = 0.72                  # top bevel in shadow
            img[y0 + 1:y0 + 6, x0 + 1] = 0.78                  # left bevel
            img[y0 + 6, x0 + 1:x0 + 7] = 1.00                  # bottom bevel lit
            img[y0 + 1:y0 + 7, x0 + 7] = 0.97                  # right bevel lit
            img[y0 + 3:y0 + 5, x0 + 2:x0 + 6] = 0.92           # raised centre
    return img * rgb(1.0, 1.0, 0.99)


def garage_carriage(rng, size=32):
    """Carriage-house door leaf (one per 2.44 m): row of 4 lites on top, vertical board grooves,
    frame, dark strap hinges and a handle."""
    img = solid(size, size, rgb(0.90, 0.90, 0.89))
    g = _glass(6, 32, rng, glint=False)
    for p in range(4):
        x0 = p * 8
        img[2:7, x0 + 2:x0 + 7] = g[:5, x0 + 2:x0 + 7]
        img[1, x0 + 1:x0 + 8] = 0.72
    for x in range(2, size, 4):
        img[9:size - 2, x] = 0.64                              # board grooves
    img[8, :] = 0.98; img[size - 2:, :] = 0.80
    img[:, 0] = 0.74; img[:, -1] = 0.98
    for y in (11, 26):                                          # strap hinges
        img[y, 1:7] = 0.22; img[y, -7:-1] = 0.22
    img[19:21, 14] = 0.22; img[19:21, 17] = 0.22               # handles
    return img


# ------------------------------------------------------------------ ground
def concrete(rng, size=64):
    """Broom-finished concrete with a control joint on the tile edge (every tile_m); soft blotches at
    three scales instead of speckle."""
    v = 0.82 * blotches(size, rng, 0.05, scales=((4, 0.5), (8, 0.3), (16, 0.2)))   # one slab per tile
    streak = 0.015 * np.sin(np.arange(size) * 2 * np.pi * 8 / size)[:, None]   # broom marks
    v = v + streak
    v[0, :] = 0.58; v[:, 0] = 0.58
    v[1, :] = np.minimum(v[1, :], 0.74); v[:, 1] = np.minimum(v[:, 1], 0.74)
    v[-1, :] = np.minimum(v[-1, :], 0.74); v[:, -1] = np.minimum(v[:, -1], 0.74)   # bevel both sides of the joint
    return v[..., None] * rgb(0.99, 0.98, 0.95)


def asphalt(rng, size=64):
    """Road surface: soft worn (warm, light) and patched (cool, dark) blotches at three scales."""
    w = blotches(size, rng, 0.08, scales=((2, 0.3), (4, 0.35), (8, 0.2), (16, 0.15)))
    tone = blotches(size, rng, 1.0, scales=((2, 0.6), (4, 0.4)))     # >1 worn, <1 fresh patch
    img = (0.38 * w)[..., None] * np.ones(3)
    warm = np.clip(tone - 1.0, -1, 1)[..., None]
    return img * (rgb(1.0, 1.0, 1.02) + warm * rgb(0.03, 0.01, -0.03))


def grass(rng, size=64):
    """Lawn: yellow-green with soft painted clumps (4-8 texels): a lighter, yellower top and a cooler,
    darker crescent at the foot of each clump, over big mowing blotches. No 1-texel blades."""
    base = rgb(0.52, 0.66, 0.29)
    img = base * blotches(size, rng, 0.08)[..., None]
    yy, xx = np.mgrid[0:size, 0:size]
    light, dark = rgb(0.60, 0.72, 0.31), rgb(0.42, 0.57, 0.28)
    for _ in range(34):
        cx, cy = rng.uniform(0, size), rng.uniform(0, size)
        rx, ry = rng.uniform(2.5, 4.5), rng.uniform(2.0, 3.2)
        dx = (xx - cx + size / 2) % size - size / 2
        dy = (yy - cy + size / 2) % size - size / 2
        inside = (dx / rx) ** 2 + (dy / ry) ** 2 <= 1.0
        foot = inside & (((dx / rx) ** 2 + ((dy + 1.4) / ry) ** 2) > 1.0)    # lower rim (v down)
        top = inside & (((dx / rx) ** 2 + ((dy + 1.2) / (ry * 0.8)) ** 2) <= 1.0)
        k = 0.96 + 0.08 * rng.random()
        img[inside] = base * 1.02 * k
        img[top] = light * k
        img[foot] = dark * k
    return img


def mulch(rng, size=32):
    """Shredded bark mulch: 2-texel-wide chips in four browns over a dark base with soft blotches."""
    blot = blotches(size, rng, 0.08)
    img = solid(size, size, rgb(0.30, 0.20, 0.14)) * blot[..., None]
    cols = [rgb(0.44, 0.29, 0.18), rgb(0.36, 0.23, 0.15), rgb(0.24, 0.15, 0.10), rgb(0.52, 0.36, 0.24)]
    for _ in range(70):
        x, y = int(rng.integers(size)), int(rng.integers(size))
        c = cols[int(rng.integers(len(cols)))]
        horiz = rng.random() < 0.5
        L = int(rng.integers(3, 6))
        for k in range(L):
            for t in range(2):
                yy = (y + (t if horiz else k)) % size
                xx = (x + (k if horiz else t)) % size
                img[yy, xx] = c * blot[yy, xx]
    return img


def pavers(rng, size=64):
    """Tumbled concrete pavers in a basketweave (pairs of 16x8 bricks alternating direction in 16x16
    cells), tan/brown/charcoal blend with per-paver hue jitter, lit top edge, shaded foot, warm sand
    joints, soft blotches."""
    blot = blotches(size, rng, 0.07)
    img = solid(size, size, MORTAR * 0.84) * blot[..., None]
    tones = [rgb(0.80, 0.68, 0.54), rgb(0.70, 0.56, 0.44), rgb(0.62, 0.50, 0.42), rgb(0.86, 0.78, 0.64),
             rgb(0.56, 0.51, 0.48)]
    for cy in range(size // 16):
        for cx in range(size // 16):
            horiz = (cx + cy) % 2 == 0
            for k in range(2):
                t = jitter(rng, tones[int(rng.integers(len(tones)))], 0.04, 3.0)
                if horiz:
                    ys, xs = slice(cy * 16 + k * 8, cy * 16 + k * 8 + 7), slice(cx * 16, cx * 16 + 15)
                else:
                    ys, xs = slice(cy * 16, cy * 16 + 15), slice(cx * 16 + k * 8, cx * 16 + k * 8 + 7)
                img[ys, xs] = t * blot[ys, xs][..., None]
                img[ys.start, xs] = t * 1.07 * blot[ys.start, xs][..., None]
                img[ys.stop - 1, xs] = t * 0.90 * blot[ys.stop - 1, xs][..., None]
    return img


def bark(rng, size=32):
    """Furrowed bark: vertical ridges with meandering dark fissures (u wraps around the trunk)."""
    base = rgb(0.49, 0.41, 0.33)
    img = base * blotches(size, rng, 0.09, h=size)[..., None]
    for k in range(5):
        x0 = k * size / 5 + rng.random() * 2
        ph = rng.random() * 2 * np.pi
        for y in range(size):
            x = int(round(x0 + 1.4 * np.sin(2 * np.pi * y / size * 2 + ph))) % size
            img[y, x] = base * 0.50
            img[y, (x + 1) % size] = base * 0.72
            img[y, (x - 1) % size] = base * 1.16
    return img


def glass_curtain(rng, size=32):
    img = solid(size, size, rgb(0.71, 0.81, 0.87))
    for y in range(size):
        img[y] *= 1.06 - 0.19 * y / size
    img[:, :2] = rgb(0.46, 0.51, 0.54)
    img[:3, :] = rgb(0.49, 0.54, 0.57)
    img[:, 2] *= 1.1
    return img


def slate_roof(rng, size=64):
    img = solid(size, size, rgb(0.64, 0.66, 0.69))
    for y in range(0, size, 8):
        img[y:y + 1] *= 0.75
        for x in range(y % 16, size, 16):
            img[y + 1:y + 8, x] *= 0.80
            cols = (np.arange(x + 1, x + 16) % size)
            img[y + 1:y + 8, cols] *= rng.uniform(0.89, 1.12)
            img[y + 1, cols] *= 1.08                         # top-edge highlight of the row
    return img


def metal_roof(rng, size=32):
    img = solid(size, size, rgb(0.78, 0.79, 0.80))
    img[:, ::16] *= 0.57
    img[:, 1::16] *= 1.15
    img[:, 15::16] *= 0.87
    return img


# ------------------------------------------------------------------ sets
GEN = {
    "brick_red": brick_red, "brick_buff": brick_buff, "siding_lap": siding_lap, "shingle_arch": shingle_arch,
    "stucco": stucco, "ledgestone": ledgestone, "window_colonial": window_colonial, "shutter": shutter,
    "garage_raised_panel": garage_raised_panel, "garage_carriage": garage_carriage, "concrete": concrete,
    "asphalt": asphalt, "grass": grass, "mulch": mulch, "pavers": pavers, "bark": bark,
    "clay_tile_roof": clay_tile_roof, "sandstone_ashlar": sandstone_ashlar, "window_casement": window_casement,
    "glass_curtain": glass_curtain, "slate_roof": slate_roof, "metal_roof": metal_roof,
}
# name: (tile_m, tint, per_quad, note)
META = {
    "brick_red": (2.0, True, False, "wall brick, running bond; tint with the house brick colour"),
    "brick_buff": (2.0, True, False, "buff / tan brick"),
    "siding_lap": (1.2, True, False, "horizontal lap siding, 8 boards per tile; tint with the siding colour"),
    "shingle_arch": (2.0, True, False, "architectural shingles; u along the eave, v up the slope"),
    "stucco": (1.5, True, False, "sand-finish stucco"),
    "ledgestone": (1.2, True, False, "stacked ledgestone accent (wainscot, columns)"),
    "window_colonial": (1.0, False, True, "double-hung 6-over-6 window; uv 0..1 over the window quad"),
    "shutter": (1.0, True, True, "louvred shutter; uv 0..1 over the shutter quad; tint with the shutter colour"),
    "garage_raised_panel": (2.44, True, True, "sectional raised-panel door: u = metres across / tile_m, v 0..1 over the door height"),
    "garage_carriage": (2.44, True, True, "carriage-style door leaf: u = metres across / tile_m, v 0..1 over the door height"),
    "concrete": (1.5, False, False, "driveways, walks, curbs; control joint on the tile edge"),
    "asphalt": (2.0, False, False, "road surface with aggregate"),
    "grass": (2.0, False, False, "lawn"),
    "mulch": (1.0, False, False, "landscape beds"),
    "pavers": (1.0, False, False, "basketweave paver walks / patios"),
    "bark": (1.0, False, False, "tree trunks; u around the trunk"),
    "clay_tile_roof": (1.6, True, False, "barrel (mission) clay tile roof; u along the eave, v up the slope"),
    "sandstone_ashlar": (2.4, True, False, "dressed sandstone blocks (campus)"),
    "window_casement": (1.0, False, True, "campus window, 2x3 lites, cream frame; uv 0..1 over the window quad"),
    "glass_curtain": (2.4, True, False, "opaque glazed curtain wall with mullions"),
    "slate_roof": (2.0, True, False, "staggered rectangular slate courses"),
    "metal_roof": (1.6, True, False, "standing seam metal roof"),
}
# panel tiles fitted per wall face (whole panels, none cut at a corner or the eave): see `fit` in HEADER
FIT = {"glass_curtain": {"fit": "bays", "bay_m": 2.4, "storey_m": 2.4}}
SETS = {
    "suburb": ["brick_red", "brick_buff", "siding_lap", "shingle_arch", "stucco", "ledgestone", "window_colonial",
               "shutter", "garage_raised_panel", "garage_carriage", "concrete", "asphalt", "grass", "mulch", "pavers",
               "bark", "clay_tile_roof"],
    "campus": ["sandstone_ashlar", "clay_tile_roof", "stucco", "window_casement", "concrete", "asphalt", "grass",
               "pavers", "bark", "mulch", "glass_curtain", "slate_roof", "metal_roof"],
}

HEADER = """\
# Material tiles for the "{set}" texture set (generated by tools/textures/make_tiles.py; edit there).
# tools/build_textures.py packs these into data/textures/{set}.ptx (PNTX, docs/FORMATS.md).
#
# Per material:
#   id        global material id (stable across sets; 0 = untextured)
#   name      material name (= the PNG file stem)
#   file      tile PNG next to this file (palette PNG, power-of-two size, <= `palette` colours)
#   size      [width, height] in texels
#   palette   CLUT entries: 16 = 4-bit (GU_PSM_T4), 256 = 8-bit (GU_PSM_T8)
#   tile_m    world metres per texture repeat: u = metres along the surface / tile_m (GU_REPEAT).
#             For per_quad materials it is the width of one element (garage doors repeat across)
#   per_quad  true: uv spans the element quad (window, shutter: 0..1 both ways; garage doors: u in
#             repeats of tile_m across the door, v 0..1 over the door height). v = 0 is the TOP row
#   tint      true: the vertex colour carries the per-object colour, i.e.
#               vertex = baked_light * target_colour / mean_rgb   (clamped to 1)
#             so the textured average matches the target colour; false: vertex = baked_light (grey)
#   mean_rgb  average tile colour (0..1), for the tint normalisation above and for far LOD colours
#   fit       bays: a window-bay / curtain-panel tile fitted to each whole wall face (zone_common.face_fit_uv):
#             round(width / bay_m) bays across and round(height / storey_m) storeys from the face's base to its
#             eave, so no window is cut at a corner, the ground or the eave; absent: continuous world tiling
"""


def build(out_root=HERE):
    import yaml
    tiles = {}
    for name, fn in GEN.items():
        rng = np.random.default_rng(1000 + IDS[name])
        tiles[name] = quantise(fn(rng), 16)
    for set_name, names in SETS.items():
        d = os.path.join(out_root, set_name)
        os.makedirs(d, exist_ok=True)
        mats = []
        for name in names:
            im = tiles[name]
            im.save(os.path.join(d, f"{name}.png"), optimize=True)
            mean = np.asarray(im.convert("RGB"), dtype=np.float64).reshape(-1, 3).mean(axis=0) / 255.0
            tile_m, tint, per_quad, note = META[name]
            mats.append({"id": IDS[name], "name": name, "file": f"{name}.png", "size": list(im.size), "palette": 16,
                         "tile_m": tile_m, "per_quad": per_quad, **FIT.get(name, {}), "tint": tint,
                         "mean_rgb": [round(float(c), 3) for c in mean], "note": note})
        with open(os.path.join(d, "materials.yaml"), "w") as f:
            f.write(HEADER.format(set=set_name))
            yaml.safe_dump({"set": set_name, "materials": mats}, f, sort_keys=False, default_flow_style=None,
                           width=120)
    import make_campus_tiles  # campus_styles set; imports this module's helpers, so load it last
    make_campus_tiles.build(out_root)
    import make_facade_tiles  # campus_facades set
    make_facade_tiles.build(out_root)
    return tiles


if __name__ == "__main__":
    t = build()
    print(f"wrote {len(t)} tiles into {', '.join(SETS)}")
