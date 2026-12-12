"""Campus facade bay tiles: one storey-high window bay per tile, drawn into a whole wall quad at the mid-distance
facade level (tools/campus_facade.py, level 1), so a wall of many windows costs two triangles instead of a quad per
window. Tinted per-quad tiles: the wall colour is the vertex tint (mean_rgb = the masonry grey, so the masonry matches
the plain wall), frames are lighter and glass is dark; uv spans the wall quad with u repeats = bays and v repeats = storeys.

    tools/.venv/bin/python tools/textures/make_facade_tiles.py   # -> tools/textures/campus_facades/
    tools/.venv/bin/python tools/textures/make_world_set.py && tools/.venv/bin/python tools/build_textures.py world

Our own procedural pixel art (<= 16 colours, deterministic). Ids 41-45 live in make_tiles.IDS; make_tiles.build()
runs this too.
"""
import os
import sys

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_tiles as T  # noqa: E402
from make_tiles import blotches, quantise  # noqa: E402

IDS = {k: v for k, v in T.IDS.items() if k.startswith("bay_")}      # registered in make_tiles.IDS (global ids)
SET = "campus_facades"
N = 32
WALL, JOINT, GLASS, GLASS_HI, FRAME, SILL = 0.84, 0.70, 0.22, 0.42, 0.97, 0.93


def _wall(rng, courses=8):
    img = np.full((N, N), WALL)
    img *= blotches(N, rng, 0.05)
    for r in range(0, N, N // courses):
        img[r, :] = JOINT
    return img


def _glass(img, x0, x1, y0, y1):
    img[y0:y1, x0:x1] = GLASS
    for k in range(y0, y1):                     # a diagonal sky reflection
        j = x0 + (k - y0) // 2
        if x0 <= j < x1 - 1:
            img[k, j] = GLASS_HI


def bay_gothic(rng):
    """Twin pointed lancets in a dressed-stone surround, a drip mould over them."""
    img = _wall(rng, 8)
    img[5:27, 9:23] = FRAME
    for x0 in (11, 17):
        _glass(img, x0, x0 + 4, 9, 25)
        img[8, x0 + 1:x0 + 3] = GLASS                 # the pointed heads
        img[7, x0 + 1:x0 + 3] = FRAME
    img[17, 11:21] = FRAME                            # transom
    img[4, 8:24] = SILL * 0.98
    img[27, 8:24] = SILL
    return img


def bay_gothic_tracery(rng):
    """Tall pointed lancet, a stone mullion forking into Y-tracery under the arch, a transom, in a dressed-stone
    surround with a sill (Collegiate Gothic: Boston College, Yale, Princeton)."""
    img = _wall(rng, 8)

    def pointed(r, top, spring, half):              # half-width of an equilateral (two-centred) arch at row r
        if r >= spring:
            return half
        t = (r - top + 0.5) / (spring - top)        # 0 at the apex .. 1 at the springing line
        y = (1 - t) * 3 ** 0.5                      # height above the springing, in units of the half-width
        return half * max(0.0, (4 - y * y) ** 0.5 - 1)
    for r in range(1, 28):                          # the dressed-stone surround, 14 texels wide
        h = pointed(r, 1, 10, 7.0)
        img[r, int(round(16 - h)):int(round(16 + h))] = FRAME
    for r in range(4, 27):                          # the glazed light inside it, 10 texels wide
        h = pointed(r, 4, 12, 5.0)
        a, b = int(round(16 - h)), int(round(16 + h))
        if b > a:
            _glass(img, a, b, r, r + 1)
    img[12:27, 15:17] = FRAME                       # the mullion
    for k in range(1, 5):                           # Y-tracery: it forks up to the arch
        img[12 - k, 15 - k] = FRAME
        img[12 - k, 16 + k] = FRAME
    img[19, 11:21] = FRAME                          # the transom
    img[27, 8:24] = SILL                            # the sill
    img[28, 8:24] = SILL * 0.9
    return img


def bay_georgian(rng):
    """12-over-12 sash, white frame and glazing bars, stone lintel and sill (Flemish-bond courses)."""
    img = _wall(rng, 10)
    img[5:8, 8:24] = SILL                             # lintel
    img[8:26, 10:22] = FRAME
    _glass(img, 11, 21, 9, 25)
    img[9:25, [14, 17]] = FRAME                       # glazing bars
    img[[13, 17, 21], 11:21] = FRAME
    img[26:28, 9:23] = SILL
    return img


def bay_classical(rng):
    """Tall round-headed window with a moulded architrave on smooth ashlar."""
    img = _wall(rng, 4)
    img[3:28, 9:23] = FRAME
    _glass(img, 11, 21, 7, 26)
    img[6, 12:20] = GLASS
    img[5, 13:19] = GLASS
    img[7:26, 16] = FRAME
    img[16, 11:21] = FRAME
    img[28:30, 8:24] = SILL
    return img


def bay_modern(rng):
    """Continuous ribbon of glazing over a spandrel band, mullions at the bay edges."""
    img = np.full((N, N), WALL) * blotches(N, rng, 0.03)
    _glass(img, 0, N, 8, 24)
    img[8:24, [0, 15, 16]] = 0.55
    img[7, :] = SILL
    img[24, :] = 0.66
    return img


def bay_modern_vertical(rng):
    """Tall glazing strip between stone piers, running through the storeys, a thin floor-line transom."""
    img = np.full((N, N), WALL) * blotches(N, rng, 0.03)
    _glass(img, 8, 24, 0, N)
    img[:, [8, 23]] = 0.55                            # the strip's side frames
    img[30, 8:24] = 0.55                              # the floor line behind the glass
    img[:, 7] = 0.74                                  # the pier's shadowed reveal
    return img


def bay_brutalist(rng):
    """Deep-set window in board-marked concrete: dark reveal shadow on the head and one side."""
    img = np.full((N, N), WALL) * blotches(N, rng, 0.04)
    for r in range(0, N, 4):
        img[r, :] *= 0.95
    img[6:26, 6:26] = 0.48                            # the reveal in shadow
    _glass(img, 9, 25, 9, 25)
    img[9:25, 17] = 0.4
    return img


def build(out_root=HERE):
    from PIL import Image
    d = os.path.join(out_root, SET)
    os.makedirs(d, exist_ok=True)
    mats = []
    for name, mid in IDS.items():
        g = np.clip(globals()[name](np.random.default_rng(4100 + mid)), 0, 1)
        im = quantise(np.repeat(g[..., None], 3, axis=2), 16)
        im.save(os.path.join(d, f"{name}.png"), optimize=True)
        # tint reference = the masonry texel, not the tile mean: the wall around the windows then matches the
        # building's plain wall tile, and the glass stays dark (vertex = light * wall colour / WALL)
        # fit: bays (zone_common.face_fit_uv): whole bays x storeys over each wall face; buildings pass their own bay
        # spacing and storey height (FacadeStyle), bay_m / storey_m are the defaults
        mats.append({"id": mid, "name": name, "file": f"{name}.png", "size": [N, N], "palette": 16, "tile_m": 3.0,
                     "per_quad": True, "fit": "bays", "bay_m": 3.0, "storey_m": 3.6, "tint": True, "mean_rgb": [WALL] * 3,
                     "note": globals()[name].__doc__.strip().split("\n")[0] + " (uv: bays x storeys over the wall quad)"})
    with open(os.path.join(d, "materials.yaml"), "w") as f:
        f.write(T.HEADER.format(set=SET).replace("tools/textures/make_tiles.py", "tools/textures/make_facade_tiles.py"))
        yaml.safe_dump({"set": SET, "materials": mats}, f, sort_keys=False, default_flow_style=None, width=120)
    return mats


if __name__ == "__main__":
    print(f"wrote {len(build())} facade bay tiles into tools/textures/{SET}")
