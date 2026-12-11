"""Campus style tiles: facade, roof, window and ground materials that give each university its own look
(docs/CAMPUS_STYLES.md). Our own procedural pixel art, generated deterministically like make_tiles.py and
following the same rules (seamless, <= 16 colours, 3-4+ texel features, 1-texel joints).

    tools/.venv/bin/python tools/textures/make_campus_tiles.py   # -> tools/textures/campus_styles/
    tools/.venv/bin/python tools/textures/make_world_set.py && tools/.venv/bin/python tools/build_textures.py world

Ids 23-40 and 60 are global like make_tiles.IDS. Campus profiles pick them by name (`wall_material`,
`roof_material`, `window_material`, `wall_aliases`, `ground_materials`).
"""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_tiles as T  # noqa: E402
from make_tiles import blotches, fbm, hexc, jitter, partition, quantise, solid  # noqa: E402

IDS = {
    "limestone_ashlar": 23, "gothic_rubble": 24, "brick_flemish": 25, "concrete_board": 26,
    "precast_panel": 27, "rusticated_stone": 28, "copper_roof": 29, "membrane_roof": 30,
    "window_gothic": 31, "window_ribbon": 32, "window_arched": 33, "grass_lush": 34, "grass_dry": 35,
    "grass_tropical": 36, "brick_paving": 37, "bluestone_flags": 38, "concrete_slab": 39,
    "decomposed_granite": 40, "marble_panel": 60,
}
assert all(T.IDS[k] == v for k, v in IDS.items())   # registered in make_tiles.IDS
JOINT = hexc("#BDB6A6")


# ------------------------------------------------------------------ walls (tinted, bright, near neutral)
def limestone_ashlar(rng, size=64):
    """Smooth dressed limestone: 16-texel courses of 21/22-texel blocks, hairline joints, faint blotches."""
    blot = blotches(size, rng, 0.04)
    img = solid(size, size, JOINT * 0.97)
    base = hexc("#E2DDD2")
    for r in range(size // 16):
        off = (11 * (r % 2) + int(rng.integers(0, 3))) % size
        parts = partition(size, 18, 26, rng)
        for x0, L in zip(np.cumsum([0] + parts)[:-1], parts):
            t = jitter(rng, base, 0.03, 1.5)
            for x in range(int(L) - 1):
                xx = (off + int(x0) + x) % size
                img[r * 16:r * 16 + 15, xx] = t
    return img * blot[..., None]


def gothic_rubble(rng, size=64):
    """Random-coursed squared rubble (Collegiate Gothic): 5-9 texel courses, 6-16 texel stones, strong
    per-stone value variance, dark recessed joints."""
    blot = blotches(size, rng, 0.05)
    img = solid(size, size, hexc("#8E887E"))
    base = hexc("#D2CCC0")
    y = 0
    for h in partition(size, 5, 9, rng):
        x = int(rng.integers(0, 8))
        for L in partition(size, 6, 16, rng):
            t = jitter(rng, base, 0.16, 5)
            for dx in range(L - 1):
                img[y:y + h - 1, (x + dx) % size] = t
            img[y, [(x + dx) % size for dx in range(L - 1)]] = t * 1.07   # lit top edge
            x += L
        y += h
    return img * blot[..., None]


def brick_flemish(rng, size=64):
    """Flemish bond (Georgian brick): each course alternates stretchers (8 texels) and darker glazed headers
    (4 texels), centred over each other; 4-texel courses, light lime mortar."""
    blot = blotches(size, rng, 0.05, scales=((2, 0.25), (4, 0.4), (8, 0.35)))
    img = solid(size, size, hexc("#D8D0C0")) * blot[..., None]
    base = hexc("#E4D8D0")
    for r in range(size // 4):
        off = 6 * (r % 2)
        x = 0
        k = 0
        while x < size:
            L = 8 if k % 2 == 0 else 4
            t = jitter(rng, base * (0.80 if L == 4 else 1.0), 0.05, 2)
            for dx in range(L - 1):
                xx = (off + x + dx) % size
                img[r * 4:r * 4 + 3, xx] = t * blot[r * 4:r * 4 + 3, xx, None]
            img[r * 4, [(off + x + dx) % size for dx in range(L - 1)]] *= 1.05
            x += L
            k += 1
    return img


def concrete_board(rng, size=64):
    """Board-formed concrete (Brutalist): 8-texel horizontal board bands with alternating tone, grain
    streaks, form-tie holes on a 32-texel grid."""
    img = solid(size, size, hexc("#D8D5CE")) * blotches(size, rng, 0.06)[..., None]
    grain = fbm(size, rng, ((32, 0.6), (16, 0.4)), h=size)
    for b in range(size // 8):
        k = 1.0 + (0.04 if b % 2 else -0.03) + rng.uniform(-0.02, 0.02)
        img[b * 8:b * 8 + 8] *= k
        img[b * 8] *= 0.92
    img *= (0.96 + 0.08 * grain)[..., None]
    for y in (12, 44):
        for x in (12, 44):
            img[y:y + 2, x:x + 2] *= 0.62
    return img


def precast_panel(rng, size=64):
    """Precast concrete panels: 32x32-texel panels with 1-texel dark reveals and a soft lit top edge."""
    img = solid(size, size, hexc("#DDD9D0"))
    for py in range(2):
        for px in range(2):
            t = jitter(rng, np.ones(3), 0.04, 1)
            img[py * 32:py * 32 + 32, px * 32:px * 32 + 32] *= t
            img[py * 32 + 1, px * 32:px * 32 + 32] *= 1.06
    img[[31, 63], :] *= 0.6
    img[:, [31, 63]] *= 0.6
    return img * blotches(size, rng, 0.04)[..., None]


def rusticated_stone(rng, size=64):
    """Rusticated granite (Beaux-Arts base): 16-texel courses with a deep 2-texel channel under each
    course and widely spaced vertical joints."""
    img = solid(size, size, hexc("#E6E2DA")) * blotches(size, rng, 0.05)[..., None]
    for r in range(size // 16):
        y = r * 16
        img[y + 14] *= 0.78
        img[y + 15] *= 0.6
        img[y] *= 1.05
        off = 16 * (r % 2)
        for x in (off, off + 32):
            img[y:y + 14, x % size] *= 0.8
        img[y:y + 14] *= jitter(rng, np.ones(3), 0.03, 1)
    return img


# ------------------------------------------------------------------ roofs
def copper_roof(rng, size=64):
    """Patinated copper standing seam: 8-texel pans, raised seams, uneven verdigris streaks down the slope."""
    img = solid(size, size, hexc("#E0E6E2"))
    streak = fbm(size, rng, ((16, 0.5), (4, 0.5)), h=size)
    img *= (0.88 + 0.2 * np.repeat(streak[:1], size, axis=0) * 0.5 + 0.1 * streak)[..., None]
    for x in range(0, size, 8):
        img[:, x] *= 1.12
        img[:, (x + 1) % size] *= 0.82
    return img


def membrane_roof(rng, size=64):
    """Flat roof: ballast gravel blotches over membrane sheets with 32-texel lap seams."""
    img = solid(size, size, hexc("#D6D4CF")) * blotches(size, rng, 0.07, scales=((4, 0.3), (8, 0.4), (16, 0.3)))[..., None]
    img[[0, 32], :] *= 0.86
    img[:, [20, 52]] *= 0.92
    return img


# ------------------------------------------------------------------ windows (per quad, own colours)
def _frame(size, colour):
    return solid(size, size, hexc(colour))


def window_gothic(rng, size=32):
    """Collegiate Gothic window: stone surround, two pointed lancets with diamond leading, mullion."""
    img = _frame(size, "#C9C1AF")
    glass = T._glass(size, size, rng, glint=False)
    for y in range(3, size - 2):
        for x in range(3, size - 3):
            if 15 <= x <= 16:
                continue
            cx = 9.0 if x < 16 else 22.5
            if y < 11 and abs(x - cx) > (y - 3) * 0.8 + 0.5:
                continue                       # pointed arch head
            lead = ((x + y) % 6 == 0) or ((x - y) % 6 == 0)
            img[y, x] = glass[y, x] * (0.55 if lead else 0.9)
    img[size // 2, 3:size - 3] = hexc("#B3AB99")   # transom
    return img


def window_ribbon(rng, size=32):
    """Ribbon window: dark tinted glass band with thin vertical mullions every 8 texels, spandrel above and
    below."""
    img = _frame(size, "#B9B6AE")
    glass = T._glass(size, size, rng) * 0.75
    img[6:26] = glass[6:26]
    img[6:26, ::8] = hexc("#4A4E52")
    img[6] = hexc("#5A5E62")
    img[25] = hexc("#8A8C8E")
    return img


def window_arched(rng, size=32):
    """Round-headed window (Romanesque / Beaux-Arts / Mediterranean): deep reveal, semicircular head,
    2x4 lites, dark frame."""
    img = _frame(size, "#CFC6B4")
    glass = T._glass(size, size, rng)
    cx, r = 15.5, 10.5
    for y in range(4, size - 3):
        for x in range(5, size - 5):
            if y < 4 + r and (x - cx) ** 2 + (y - (4 + r)) ** 2 > r * r:
                continue
            bar = x in (15, 16) or y in (14, 22)
            img[y, x] = hexc("#4D3F33") if bar else glass[y, x]
    img[size - 3:size - 1] = hexc("#B8AE9A")   # sill
    return img


# ------------------------------------------------------------------ ground (neutralised in the world set)
def grass_lush(rng, size=64):
    """Dense cool lawn (Northeast / Midwest / PNW): small dark clumps and mower stripes 16 texels wide."""
    img = solid(size, size, hexc("#5E9A44"))
    img *= blotches(size, rng, 0.10, scales=((8, 0.3), (16, 0.5), (32, 0.2)))[..., None]
    img[:, :32] *= 1.05
    clump = fbm(size, rng, ((16, 0.6), (32, 0.4)))
    img[clump > 0.62] *= 0.8
    return img


def grass_dry(rng, size=64):
    """Dry summer lawn (California / Texas): gold-green patches and bare-soil holes."""
    img = solid(size, size, hexc("#9CA35C"))
    f = fbm(size, rng, ((4, 0.4), (8, 0.4), (16, 0.2)))
    img[f > 0.58] = hexc("#C2AE6A")
    img[f > 0.70] = hexc("#B89C70")
    img[f < 0.36] = hexc("#7E9248")
    return img * blotches(size, rng, 0.05)[..., None]


def grass_tropical(rng, size=64):
    """Coarse broad-blade turf (St Augustine / Bermuda, Southern and Indian campuses): big soft clumps
    with bright tips."""
    img = solid(size, size, hexc("#4F9440"))
    f = fbm(size, rng, ((8, 0.6), (16, 0.4)))
    img *= (0.85 + 0.3 * f)[..., None]
    img[f > 0.68] = hexc("#79B250")
    return img


def brick_paving(rng, size=64):
    """Herringbone red brick paving (Harvard Yard, Penn, UW Red Square): 8x4-texel bricks at 90 degrees."""
    img = solid(size, size, hexc("#BFB4A4"))
    base = hexc("#E2D6CE")
    for by in range(0, size, 4):
        for bx in range(0, size, 8):
            t = jitter(rng, base, 0.07, 2)
            horiz = ((bx // 8) + (by // 4)) % 2 == 0
            if horiz:
                img[by:by + 3, bx:bx + 7] = t
            else:
                img[by:by + 3, bx:bx + 3] = t
                img[by:by + 3, bx + 4:bx + 7] = t * 0.95
    return img * blotches(size, rng, 0.05)[..., None]


def bluestone_flags(rng, size=64):
    """Irregular rectangular bluestone / flagstone paving (Yale, Princeton, Cornell walks)."""
    img = solid(size, size, hexc("#7E7C78"))
    y = 0
    for h in partition(size, 10, 22, rng):
        x = int(rng.integers(0, 10))
        for L in partition(size, 12, 28, rng):
            t = jitter(rng, hexc("#D6D6D4"), 0.10, 6)
            for dx in range(L - 1):
                img[y:y + h - 1, (x + dx) % size] = t
            x += L
        y += h
    return img * blotches(size, rng, 0.05)[..., None]


def concrete_slab(rng, size=64):
    """Large sidewalk slabs (1.5 m) with tooled joints and broom texture."""
    img = solid(size, size, hexc("#DCD9D2")) * blotches(size, rng, 0.05)[..., None]
    img *= (0.97 + 0.06 * fbm(size, rng, ((64, 0.7), (32, 0.3))))[..., None]
    img[[0, 32], :] *= 0.74
    img[:, [0, 32]] *= 0.74
    return img


def decomposed_granite(rng, size=64):
    """Decomposed granite / fine gravel walk (Stanford-like dry campuses, Rice, UCSD): grain blotches."""
    img = solid(size, size, hexc("#E0D2B8"))
    img *= blotches(size, rng, 0.08, scales=((8, 0.3), (16, 0.4), (32, 0.3)))[..., None]
    g = fbm(size, rng, ((32, 1.0),))
    img[g > 0.66] *= 0.86
    img[g < 0.30] *= 1.06
    return img


def marble_panel(rng, size=64):
    """Georgia marble panel facing (Emory's Quadrangle): ~1 m rectangular slabs in ashlar courses, a patchwork
    of pink, white and grey stones with faint drifting veins, light hairline joints. 16-texel courses (0.75 m at
    tile_m 3.0) of 18-28 texel slabs, each picks one of four marble tones."""
    tones = [hexc("#E9CDC3"), hexc("#F0ECE6"), hexc("#CFCBC6"), hexc("#E3D3CA")]
    weights = np.array([0.34, 0.26, 0.18, 0.22])
    vein = fbm(size, rng, ((4, 0.4), (8, 0.35), (16, 0.25)))
    img = solid(size, size, hexc("#D9D3CA"))
    for r in range(size // 16):
        off = (9 * (r % 2) + int(rng.integers(0, 5))) % size
        parts = partition(size, 18, 28, rng)
        for x0, L in zip(np.cumsum([0] + parts)[:-1], parts):
            t = jitter(rng, tones[int(rng.choice(4, p=weights))], 0.035, 2.0)
            for x in range(int(L) - 1):
                xx = (off + int(x0) + x) % size
                col = img[r * 16:r * 16 + 15, xx]
                col[:] = t
                band = np.abs(vein[r * 16:r * 16 + 15, xx] - 0.5) < 0.012     # hairline drifting veins
                col[band] = t * 0.95
    return img


GEN = {n: globals()[n] for n in IDS}
META = {   # tile_m, tint, per_quad, note
    "limestone_ashlar": (2.4, True, False, "smooth dressed limestone / Portland stone ashlar (neoclassical, Beaux-Arts)"),
    "gothic_rubble": (2.0, True, False, "random-coursed squared rubble (Collegiate Gothic grey/brown stone, Hokie stone)"),
    "brick_flemish": (1.8, True, False, "Flemish bond brick with darker headers (Georgian, Colonial Revival)"),
    "concrete_board": (2.4, True, False, "board-formed concrete with form-tie holes (Brutalist)"),
    "precast_panel": (3.0, True, False, "precast concrete panels with reveals (1960s-70s modern)"),
    "rusticated_stone": (2.4, True, False, "rusticated granite / limestone base courses (Beaux-Arts)"),
    "copper_roof": (1.6, True, False, "patinated copper standing seam; u along the eave"),
    "membrane_roof": (3.0, True, False, "flat membrane / ballast roof with lap seams"),
    "window_gothic": (1.0, False, True, "pointed twin-lancet window with leading; uv 0..1 over the window quad"),
    "window_ribbon": (1.0, False, True, "ribbon window band with mullions; uv 0..1 over the window quad"),
    "window_arched": (1.0, False, True, "round-headed window, 2x4 lites; uv 0..1 over the window quad"),
    "grass_lush": (2.0, True, False, "dense cool lawn with mower stripes (Northeast, Midwest, PNW)"),
    "grass_dry": (2.5, True, False, "dry gold-green lawn with bare patches (California, Texas)"),
    "grass_tropical": (2.0, True, False, "coarse broad-blade turf (Southern US, India)"),
    "brick_paving": (1.2, True, False, "herringbone brick paving"),
    "bluestone_flags": (2.4, True, False, "irregular rectangular bluestone / flagstone paving"),
    "concrete_slab": (3.0, True, False, "1.5 m sidewalk slabs with tooled joints"),
    "decomposed_granite": (2.0, True, False, "decomposed granite / fine gravel walk"),
    "marble_panel": (3.0, True, False, "Georgia marble slab facing: pink, white and grey ~1 m panels (Emory)"),
}
SET = "campus_styles"


def build(out_root=HERE):
    import yaml
    d = os.path.join(out_root, SET)
    os.makedirs(d, exist_ok=True)
    mats = []
    for name, fn in GEN.items():
        rng = np.random.default_rng(2000 + IDS[name])
        im = quantise(fn(rng), 16)
        path = os.path.join(d, f"{name}.png")
        im.save(path, optimize=True)
        tile_m, tint, per_quad, note = META[name]
        if tint:  # tinted tiles carry pattern only (bright, near neutral); the campus colour is the vertex tint
            from make_world_set import neutral_tile
            neutral_tile(path, path)
            im = T.Image.open(path) if hasattr(T, "Image") else __import__("PIL.Image").Image.open(path)
        mean = np.asarray(im.convert("RGB"), dtype=np.float64).reshape(-1, 3).mean(axis=0) / 255.0
        mats.append({"id": IDS[name], "name": name, "file": f"{name}.png", "size": list(im.size), "palette": 16,
                     "tile_m": tile_m, "per_quad": per_quad, "tint": tint,
                     "mean_rgb": [round(float(c), 3) for c in mean], "note": note})
    with open(os.path.join(d, "materials.yaml"), "w") as f:
        f.write(T.HEADER.format(set=SET).replace("tools/textures/make_tiles.py", "tools/textures/make_campus_tiles.py"))
        yaml.safe_dump({"set": SET, "materials": mats}, f, sort_keys=False, default_flow_style=None, width=120)
    return mats


if __name__ == "__main__":
    print(f"wrote {len(build())} campus style tiles into tools/textures/{SET}")
