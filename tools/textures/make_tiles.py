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


# ------------------------------------------------------------------ masonry
def brick(rng, base, var, mortar, size=64, course=4, length=16):
    """Running bond: courses of `course` texels (course-1 brick + 1 mortar), bricks `length` long."""
    img = solid(size, size, mortar) * (0.97 + 0.06 * fbm(size, rng, ((8, 1.0),)))[..., None]
    tones = [base * (1 + d) for d in var]
    n = fbm(size, rng, ((16, 0.6), (32, 0.4)))
    for r in range(size // course):
        y0 = r * course
        off = (length // 2) * (r % 2) + int(rng.integers(-1, 2)) * (r % 3 == 0)
        for b in range(size // length):
            t = tones[int(rng.integers(len(tones)))] * (0.96 + 0.08 * rng.random())
            for x in range(length - 1):
                xx = (off + b * length + x) % size
                for k in range(course - 1):
                    yy = y0 + k
                    shade = (1.04, 1.0, 0.9)[min(k, 2)] if course - 1 == 3 else (1.03 if k == 0 else (0.9 if k == course - 2 else 1.0))
                    img[yy, xx] = t * shade * (0.95 + 0.1 * n[yy, xx])
    return img


def brick_red(rng):
    return brick(rng, rgb(0.80, 0.55, 0.48), (-0.12, -0.05, 0.0, 0.05, 0.10), rgb(0.90, 0.88, 0.84))


def brick_buff(rng):
    return brick(rng, rgb(0.88, 0.78, 0.64), (-0.10, -0.04, 0.0, 0.04, 0.08), rgb(0.93, 0.91, 0.87))


def ledgestone(rng, size=64):
    img = solid(size, size, rgb(0.30, 0.29, 0.27))
    tones = [rgb(0.80, 0.77, 0.70), rgb(0.70, 0.67, 0.61), rgb(0.88, 0.85, 0.78), rgb(0.62, 0.60, 0.56),
             rgb(0.78, 0.72, 0.62), rgb(0.92, 0.90, 0.85)]
    n = fbm(size, rng, ((16, 0.5), (32, 0.5)))
    y = 0
    for hgt in partition(size, 3, 6, rng):
        x0 = int(rng.integers(size))
        x = 0
        for L in partition(size, 5, 18, rng):
            t = tones[int(rng.integers(len(tones)))]
            for dx in range(L - 1):
                xx = (x0 + x + dx) % size
                for k in range(hgt - 1):
                    yy = y + k
                    s = 1.08 if k == 0 else (0.86 if k == hgt - 2 and hgt > 3 else 1.0)
                    img[yy, xx] = t * s * (0.9 + 0.2 * n[yy, xx])
            x += L
        y += hgt
    return img


def sandstone_ashlar(rng, size=64):
    """Big dressed sandstone blocks: 16-texel courses, 32-texel blocks, half offset, light joints."""
    img = solid(size, size, rgb(0.93, 0.89, 0.80))
    tones = [rgb(0.90, 0.80, 0.64), rgb(0.86, 0.75, 0.58), rgb(0.93, 0.84, 0.69), rgb(0.82, 0.72, 0.56),
             rgb(0.89, 0.77, 0.60)]
    n = fbm(size, rng, ((8, 0.4), (16, 0.35), (64, 0.25)))
    for r in range(size // 16):
        off = 16 * (r % 2)
        for b in range(size // 32):
            t = tones[int(rng.integers(len(tones)))]
            for x in range(31):
                xx = (off + b * 32 + x) % size
                for k in range(15):
                    yy = r * 16 + k
                    s = 1.05 if k == 0 else (0.88 if k == 14 else (0.95 if x == 30 else 1.0))
                    img[yy, xx] = t * s * (0.92 + 0.16 * n[yy, xx])
    return img


def stucco(rng, size=32):
    n = fbm(size, rng, ((4, 0.45), (8, 0.35), (16, 0.2)))
    sp = rng.random((size, size))
    v = 0.88 + 0.08 * n - 0.06 * (sp > 0.93) + 0.04 * (sp < 0.05)
    return np.ones((size, size, 3)) * v[..., None] * rgb(1.0, 0.99, 0.96)


# ------------------------------------------------------------------ siding, roofs
def siding_lap(rng, size=32, board=4):
    """Horizontal lap siding: bright board face fading down to a dark shadow line under each lap."""
    prof = {4: [0.97, 0.93, 0.88, 0.66]}[board]
    grain = fbm(size, rng, ((16, 0.5), (32, 0.5)), h=size)
    img = np.zeros((size, size, 3))
    for y in range(size):
        v = prof[y % board] * (0.99 + 0.02 * grain[y])
        img[y] = v[:, None] * rgb(0.98, 0.98, 0.97)
    return img


def shingle_arch(rng, size=64, course=8):
    """Architectural (laminated) shingles: random-width tabs per course in 5 tones, dark shadow line at
    the butt, darker 'dragon tooth' laminate patches, granule speckle."""
    img = np.zeros((size, size, 3))
    tones = [0.80, 0.72, 0.86, 0.66, 0.76]
    sp = rng.random((size, size))
    for r in range(size // course):
        y0 = r * course
        x0 = int(rng.integers(size))
        x = 0
        for L in partition(size, 4, 11, rng):
            t = tones[int(rng.integers(len(tones)))]
            tooth = rng.random() < 0.45
            for dx in range(L):
                xx = (x0 + x + dx) % size
                for k in range(course):
                    yy = y0 + k
                    if dx == L - 1:
                        v = t * 0.72                      # gap between tabs
                    elif k == course - 1:
                        v = 0.56                           # shadow under the next course
                    elif tooth and k >= course - 4:
                        v = t * 0.78
                    else:
                        v = t * (1.04 if k == 0 else 1.0)
                    v *= 0.94 + 0.10 * sp[yy, xx]
                    img[yy, xx] = v
            x += L
    return img * rgb(0.99, 0.98, 0.97)


def clay_tile_roof(rng, size=64, col=8, row=16):
    """Mission / barrel clay tiles: alternating convex caps (lit crest) and concave pans in 8-texel
    columns, 16-texel rows with an overlap shadow; per-tile tone variation (blended clay)."""
    img = np.zeros((size, size, 3))
    tones = [rgb(0.95, 0.80, 0.70), rgb(0.90, 0.72, 0.62), rgb(0.98, 0.86, 0.74), rgb(0.84, 0.66, 0.58),
             rgb(0.93, 0.76, 0.62)]
    cap = [0.62, 0.86, 1.00, 1.04, 0.98, 0.88, 0.70, 0.55]
    pan = [0.70, 0.66, 0.62, 0.60, 0.60, 0.62, 0.66, 0.70]
    n = fbm(size, rng, ((16, 0.5), (32, 0.5)))
    for c in range(size // col):
        is_cap = c % 2 == 0
        offs = (row // 2) * (c % 2)
        for r in range(size // row):
            t = tones[int(rng.integers(len(tones)))]
            for k in range(row):
                yy = (offs + r * row + k) % size
                along = 1.06 if k < 2 else (0.70 if k == row - 1 else (0.85 if k == row - 2 else 1.0))
                for dx in range(col):
                    xx = c * col + dx
                    p = (cap if is_cap else pan)[dx]
                    img[yy, xx] = t * p * along * (0.95 + 0.1 * n[yy, xx])
    return img * 1.16


# ------------------------------------------------------------------ openings (per quad)
GLASS_TOP, GLASS_BOT = rgb(0.42, 0.50, 0.58), rgb(0.12, 0.15, 0.19)


def _glass(h, w, rng):
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    t = np.clip(y * 1.1 - x * 0.35 + 0.1, 0, 1)              # sky reflection, diagonal
    t = np.round(t * 4) / 4                                    # banded: survives quantisation
    return GLASS_TOP * (1 - t)[..., None] + GLASS_BOT * t[..., None]


def window_colonial(rng, size=32):
    """Double-hung window, 6-over-6 colonial grids: white frame, meeting rail, dark glass."""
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
    """Campus / commercial window: deeper cream frame, 2x3 lites, dark glass."""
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
    g = _glass(6, 32, rng)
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
    """Broom-finished concrete with a control joint on the tile edge (every tile_m)."""
    n = fbm(size, rng, ((4, 0.5), (8, 0.3), (32, 0.2)))
    sp = rng.random((size, size))
    v = 0.80 + 0.08 * n - 0.05 * (sp > 0.94)
    streak = 0.015 * np.sin(np.arange(size) * 2 * np.pi * 8 / size)[:, None]   # broom marks
    v = v + streak
    v[0, :] = 0.58; v[:, 0] = 0.58
    v[1, :] = np.minimum(v[1, :], 0.74); v[:, 1] = np.minimum(v[:, 1], 0.74)
    return v[..., None] * rgb(0.99, 0.98, 0.95)


def asphalt(rng, size=64):
    n = fbm(size, rng, ((4, 0.5), (16, 0.5)))
    sp = rng.random((size, size))
    v = 0.36 + 0.05 * n
    v = np.where(sp > 0.92, v + 0.11, v)
    v = np.where(sp < 0.05, v - 0.08, v)
    return v[..., None] * rgb(0.98, 1.0, 1.04)


def grass(rng, size=64):
    """Lawn: patchy green with short vertical blade strokes (light and dark)."""
    n = fbm(size, rng, ((4, 0.5), (8, 0.3), (16, 0.2)))
    base = rgb(0.40, 0.58, 0.25)
    img = base * (0.90 + 0.18 * n)[..., None]
    img = img + (rgb(0.03, 0.03, -0.01) * (n > 0.6)[..., None])
    for _ in range(180):
        x, y = int(rng.integers(size)), int(rng.integers(size))
        L = int(rng.integers(2, 4))
        c = rgb(0.50, 0.67, 0.31) if rng.random() < 0.5 else rgb(0.32, 0.48, 0.21)
        for k in range(L):
            img[(y + k) % size, x] = c * (0.95 + 0.1 * rng.random())
    return img


def mulch(rng, size=32):
    img = solid(size, size, rgb(0.30, 0.20, 0.14))
    cols = [rgb(0.44, 0.29, 0.18), rgb(0.36, 0.23, 0.15), rgb(0.22, 0.14, 0.10), rgb(0.52, 0.36, 0.24)]
    for _ in range(170):
        x, y = int(rng.integers(size)), int(rng.integers(size))
        c = cols[int(rng.integers(len(cols)))]
        horiz = rng.random() < 0.5
        L = int(rng.integers(2, 5))
        for k in range(L):
            img[(y + (0 if horiz else k)) % size, (x + (k if horiz else 0)) % size] = c
    return img


def pavers(rng, size=64):
    """Tumbled concrete pavers in a basketweave (pairs of 16x8 bricks alternating direction in 16x16
    cells), tan/brown/charcoal blend, sand joints."""
    img = solid(size, size, rgb(0.62, 0.58, 0.50))
    tones = [rgb(0.80, 0.68, 0.54), rgb(0.70, 0.56, 0.44), rgb(0.62, 0.50, 0.42), rgb(0.86, 0.78, 0.64),
             rgb(0.54, 0.50, 0.48)]
    n = fbm(size, rng, ((16, 0.5), (32, 0.5)))
    for cy in range(size // 16):
        for cx in range(size // 16):
            horiz = (cx + cy) % 2 == 0
            for k in range(2):
                t = tones[int(rng.integers(len(tones)))]
                if horiz:
                    ys, xs = slice(cy * 16 + k * 8, cy * 16 + k * 8 + 7), slice(cx * 16, cx * 16 + 15)
                else:
                    ys, xs = slice(cy * 16, cy * 16 + 15), slice(cx * 16 + k * 8, cx * 16 + k * 8 + 7)
                img[ys, xs] = t * (0.94 + 0.12 * n[ys, xs])[..., None]
                img[ys.start, xs] = t * 1.06
    return img


def bark(rng, size=32):
    """Furrowed bark: vertical ridges with meandering dark fissures (u wraps around the trunk)."""
    base = rgb(0.47, 0.40, 0.33)
    n = fbm(size, rng, ((4, 0.4), (8, 0.6)), h=size)
    img = base * (0.9 + 0.2 * n)[..., None]
    for k in range(5):
        x0 = k * size / 5 + rng.random() * 2
        ph = rng.random() * 2 * np.pi
        for y in range(size):
            x = int(round(x0 + 1.4 * np.sin(2 * np.pi * y / size * 2 + ph))) % size
            img[y, x] = base * 0.45
            img[y, (x + 1) % size] = base * 0.7
            img[y, (x - 1) % size] = base * 1.18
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
                         "tile_m": tile_m, "per_quad": per_quad, "tint": tint,
                         "mean_rgb": [round(float(c), 3) for c in mean], "note": note})
        with open(os.path.join(d, "materials.yaml"), "w") as f:
            f.write(HEADER.format(set=set_name))
            yaml.safe_dump({"set": set_name, "materials": mats}, f, sort_keys=False, default_flow_style=None,
                           width=120)
    return tiles


if __name__ == "__main__":
    t = build()
    print(f"wrote {len(t)} tiles into {', '.join(SETS)}")
