"""Stanford hero facade tiles from the Stanford Open Campus Map's own textures (set stanford_ocm, ids 46-58; 48, 49 and 55 unused).

The dataset (HF Alexanderyue/stanford-open-campus-map, ODbL 1.0 database / DbCL 1.0 contents) ships its
building textures inside the building GLBs. This script cuts our PSP tiles from them:

- repeating materials (sandstone, voussoirs, clay tile, brick...): the texture is resampled so one tile
  covers a square of `tile_m` metres, measured from the GLB's own UV density (metres per UV unit), and
  rotated so the image's vertical runs down the wall / down the roof slope like our planar UVs;
- per-quad materials (the Memorial Church facade mosaic): a crop of the facade art, stretched over one
  facade element (uv 0..1 over the quad / gable triangle).

Tiles are palette PNGs (16 or 256 colours) with a wrap-around resample, so they stay seamless. Repeating
tiles keep the dataset's own hue but are brightened to a mean of about 0.8 (make_world_set neutralises
them again for world.ptx; the zone colour then rides on the vertex colour).

Needs the cached GLBs (tools/cache/stanford-ocm/buildings/, see tools/stanford_ocm.py fetch):

    tools/.venv/bin/python tools/textures/make_ocm_tiles.py         # -> tools/textures/stanford_ocm/
    tools/.venv/bin/python tools/textures/make_world_set.py && tools/.venv/bin/python tools/build_textures.py world

Required credit: "Contains data from the Stanford Open Campus Map and (c) OpenStreetMap contributors, ODbL 1.0."
"""
import io
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(HERE))
BUILDINGS = TOOLS / "cache" / "stanford-ocm" / "buildings"
SET = "stanford_ocm"
CREDIT = "Contains data from the Stanford Open Campus Map and (c) OpenStreetMap contributors, ODbL 1.0."

# name: (id, glb stem, glTF material, size, palette, per_quad, note, extra)
#   extra: None or a dict: crop (x0, y0, x1, y1) image fractions (per-quad), flat (floor / arch soffit: never
#   turn the image for a slope), tile_m (override)
SPECS = {
    "ocm_quad_sandstone": (46, "r35820-main-quad", "quad_rough_sandstone", 64, 16, False,
                           "Main Quad coursed rough-dressed sandstone (walls)",
                           {"crop": (0.0, 0.0, 0.5, 0.5)}),
    "ocm_rockface": (47, "r35820-main-quad", "quad_north_gateway_rock_field", 64, 16, False,
                     "Main Quad rock-faced sandstone ashlar (outer walls, gateways, plinths)",
                     {"crop": (0.0, 0.0, 0.5, 1.0)}),
    "ocm_walk_tiles": (50, "r35820-main-quad", "quad_walk_tiles", 64, 16, False,
                       "Main Quad arcade walk, red and buff diamond tiles", {"flat": True}),
    "ocm_church_stone": (51, "w836474103-memorial-church", "sol_church_stone", 64, 16, False,
                         "Memorial Church dressed sandstone",
                         {"crop": (0.0, 0.0, 0.5, 1.0)}),
    "ocm_church_tile": (52, "w836474103-memorial-church", "sol_church_tile", 64, 16, False,
                        "Memorial Church clay tile roof", None),
    "ocm_memchu_gable": (53, "w836474103-memorial-church", "sol_church_art", (128, 64), 256, True,
                         "Memorial Church facade mosaic, the gable (Sermon on the Mount) over the gable triangle",
                         {"crop": (0.0, 0.0, 1.0, 0.36)}),
    "ocm_memchu_loggia": (54, "w836474103-memorial-church", "sol_church_art", (128, 64), 256, True,
                          "Memorial Church facade mosaic, the window loggia band under the gable",
                          {"crop": (0.0, 0.36, 1.0, 0.68)}),
    "ocm_buff_brick": (56, "w232805680-bing-wing", "bing_sol_brick", 64, 16, False,
                       "Green Library (Bing Wing) buff brick; also the Hoover Tower shaft", None),
    "ocm_rubble": (57, "w232805680-bing-wing", "bing_sol_rubble", 64, 16, False,
                   "Green Library (Bing Wing) coursed rubble sandstone", None),
    "ocm_clay_field": (58, "s03320-raikes-building", "wp_red_clay_field", 64, 16, False,
                       "campus red clay tile field (the common Stanford red-tile roof)", None),
}
IDS = {k: v[0] for k, v in SPECS.items()}
MEAN = 0.8
RELIEF = 1.0                                   # strength of the normal-map shading baked into the albedo
RELIEF_LIGHT = np.array([-0.35, 0.55, 0.76])   # tangent space (x right, y up the image, z out): high, from the left
RELIEF_LIGHT = RELIEF_LIGHT / np.linalg.norm(RELIEF_LIGHT)
CONTRAST = 1.5                                 # per-tile luminance spread about the mean (the PSP's 64 texels and
                                               # fog flatten the dataset's soft albedo)
MAX_TILE_M = 4.5      # one 64-texel tile over at most 4.5 m (7 cm texels)


def _srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def material_texture(glb, material):
    """-> (RGB float image 0..1 with the base colour factor applied, uv stats dict) for one glTF material.
    stats: mu, mv (metres per UV unit along u and v), slope_u (the u axis runs up/down a slope more than v),
    v_down (v grows downwards on walls / down the slope)."""
    from stanford_ocm import _accessor, read_glb
    js, binary = read_glb(BUILDINGS / f"{glb}.glb")
    mi = next(i for i, m in enumerate(js["materials"]) if m.get("name") == material)
    pbr = js["materials"][mi]["pbrMetallicRoughness"]
    tex = pbr["baseColorTexture"]

    def image(tex_index):
        im = js["images"][js["textures"][tex_index]["source"]]
        bv = js["bufferViews"][im["bufferView"]]
        raw = binary[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]]
        return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB"), np.float64) / 255.0
    img = image(tex["index"])
    factor = np.asarray(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3], np.float64)
    img = _linear_to_srgb(_srgb_to_linear(img) * factor)
    nt = js["materials"][mi].get("normalTexture")
    if nt is not None:                     # bake the relief the PSP can't light: Lambert from the normal map
        nrm = image(nt["index"])
        if nrm.shape[:2] != img.shape[:2]:
            nrm = np.asarray(Image.fromarray(np.uint8(nrm * 255)).resize(img.shape[1::-1], Image.Resampling.BILINEAR),
                             np.float64) / 255.0
        n = nrm * 2.0 - 1.0
        n[..., :2] *= float(nt.get("scale", 1.0))
        n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
        shade = np.clip((n @ RELIEF_LIGHT) / RELIEF_LIGHT[2], 0.45, 1.35)
        img = np.clip(img * shade[..., None] ** RELIEF, 0, 1)
    T, B, W = [], [], []
    for mesh in js["meshes"]:
        for prim in mesh["primitives"]:
            if prim.get("material") != mi:
                continue
            a = prim["attributes"]
            pos = _accessor(js, binary, a["POSITION"]).astype(np.float64)
            uv = _accessor(js, binary, a[f"TEXCOORD_{tex.get('texCoord', 0)}"]).astype(np.float64)
            idx = _accessor(js, binary, prim["indices"]).reshape(-1, 3).astype(np.int64) if "indices" in prim \
                else np.arange(len(pos)).reshape(-1, 3)
            p, t = pos[idx], uv[idx]
            e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
            d1, d2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
            det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
            ok = np.abs(det) > 1e-9
            r = 1.0 / np.where(ok, det, 1.0)
            dpdu = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) * r[:, None]
            dpdv = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) * r[:, None]
            area = 0.5 * np.linalg.norm(np.cross(e1, e2), axis=1)
            T.append(dpdu[ok]); B.append(dpdv[ok]); W.append(area[ok])
    T, B, W = np.concatenate(T), np.concatenate(B), np.concatenate(W)

    def wmedian(x):
        o = np.argsort(x)
        c = np.cumsum(W[o])
        return float(x[o][np.searchsorted(c, c[-1] / 2)])
    tn, bn = np.linalg.norm(T, axis=1), np.linalg.norm(B, axis=1)
    stats = {"mu": wmedian(tn), "mv": wmedian(bn),
             "slope_u": wmedian(np.abs(T[:, 1]) / np.maximum(tn, 1e-9)) > wmedian(np.abs(B[:, 1]) / np.maximum(bn, 1e-9)),
             "v_down": wmedian(-np.sign(B[:, 1])) >= 0}
    return img, stats


def _wrap_resize(img, size):
    """Resample a seamless image to size (w, h) with wrap-around borders (stays seamless)."""
    h, w = img.shape[:2]
    big = np.tile(img, (3, 3, 1))
    pil = Image.fromarray(np.uint8(np.clip(big, 0, 1) * 255 + 0.5))
    W, H = size
    out = pil.resize((3 * W, 3 * H), Image.Resampling.LANCZOS)
    return np.asarray(out, np.float64)[H:2 * H, W:2 * W] / 255.0


def seam_ok(img, axis):
    """True if the image wraps seamlessly along `axis` (1: left/right edges, 0: top/bottom): the edge-to-edge
    jump is no bigger than the biggest jump between neighbouring interior columns / rows (+ a little)."""
    b = img.mean(axis=2)
    if axis == 0:
        b = b.T
    cols = np.abs(np.diff(b, axis=1)).mean(axis=0)
    return np.abs(b[:, 0] - b[:, -1]).mean() <= cols.max() + 4 / 255


def crop_seamless(img, box, overlap=0.15):
    """Crop (x0, y0, x1, y1) image fractions of a seamless image and keep it seamless: along each cut axis the
    pixels just past the cut are cross-faded into the start, so the wrap continues the original image."""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
    big = np.tile(img, (2, 2, 1))
    out = big[y0:y1, x0:x1].copy()
    for axis, (a, b) in ((1, (x0, x1)), (0, (y0, y1))):
        n = b - a
        if n >= (w if axis == 1 else h):
            continue
        o = max(2, int(n * overlap))
        ramp = np.linspace(1.0, 0.0, o)[:, None] if axis == 0 else np.linspace(1.0, 0.0, o)[None, :]
        past = big[y0:y1, x1:x1 + o] if axis == 1 else big[y1:y1 + o, x0:x0 + out.shape[1]]
        head = out[:, :o] if axis == 1 else out[:o]
        mixed = past * ramp[..., None] + head * (1 - ramp[..., None])
        if axis == 1:
            out[:, :o] = mixed
        else:
            out[:o] = mixed
    return out


def repeat_tile(img, stats, size, flat=False, max_m=MAX_TILE_M, crop=None):
    """World-square seamless tile -> (image (size, size, 3), tile_m)."""
    if crop:
        img = crop_seamless(img, crop)
        stats = dict(stats, mu=stats["mu"] * (crop[2] - crop[0]), mv=stats["mv"] * (crop[3] - crop[1]))
    if stats["slope_u"] and not flat:      # u runs down the slope: turn the image so rows run along the eave
        img = np.transpose(img, (1, 0, 2))
        stats = dict(stats, mu=stats["mv"], mv=stats["mu"])
    if not stats["v_down"] and not flat:
        img = img[::-1]
    su, sv = stats["mu"], stats["mv"]       # metres covered by the whole image along x / y
    # a big image (several metres) may itself repeat: halve it along an axis while the half still wraps
    for axis in (1, 0):
        while (su if axis == 1 else sv) > max_m:
            half = img[:, :img.shape[1] // 2] if axis == 1 else img[:img.shape[0] // 2]
            if not seam_ok(half, axis):
                break
            img = half
            su, sv = (su / 2, sv) if axis == 1 else (su, sv / 2)
    # repeat the image along its shorter world axis until the two sides are (nearly) equal
    nx, ny = 1, 1
    if su >= sv:
        ny = max(1, int(round(su / sv)))
    else:
        nx = max(1, int(round(sv / su)))
    img = np.tile(img, (ny, nx, 1))
    side = (su * nx + sv * ny) / 2
    k = 1
    while side * k < 0.5:
        k *= 2
    img = np.tile(img, (k, k, 1))
    return _wrap_resize(img, (size, size)), round(side * k, 3)


def roll_seam(img):
    """Roll a seamless tile so its wrap edges fall between the most alike neighbouring columns / rows (a mortar
    joint exactly on the edge would read as a seam)."""
    b = img.mean(axis=2)
    for axis in (1, 0):
        d = np.abs(b - np.roll(b, -1, axis=axis)).mean(axis=1 - axis)      # jump between k and k+1 (wrapping)
        k = int(np.argmin(d)) + 1
        img, b = np.roll(img, -k, axis=axis), np.roll(b, -k, axis=axis)
    return img


def quantise(img, colours):
    pil = Image.fromarray(np.uint8(np.clip(img, 0, 1) * 255 + 0.5))
    return pil.quantize(colors=colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)


def brighten(img, mean=MEAN, contrast=CONTRAST):
    """Spread the luminance about its mean by `contrast`, then scale so the mean channel value is `mean`, keeping
    the hue (tinted tiles must be bright)."""
    lum = img.mean(axis=2, keepdims=True)
    m = lum.mean()
    img = img * np.clip((m + (lum - m) * contrast) / np.maximum(lum, 1e-3), 0, 4)
    return np.clip(img * (mean / max(img.mean(), 0.02)), 0, 1)


def build(out_root=HERE):
    import yaml
    from make_tiles import HEADER
    d = Path(out_root) / SET
    d.mkdir(parents=True, exist_ok=True)
    mats = []
    for name, (id_, glb, material, size, pal, per_quad, note, extra) in SPECS.items():
        img, stats = material_texture(glb, material)
        if per_quad:
            h, w = img.shape[:2]
            x0, y0, x1, y1 = extra["crop"]
            crop = Image.fromarray(np.uint8(img[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] * 255 + 0.5))
            tile = np.asarray(crop.resize(size, Image.Resampling.LANCZOS), np.float64) / 255.0
            tile_m, tint = 1.0, False
        else:
            extra = extra or {}
            tile, tile_m = repeat_tile(img, stats, size, flat=extra.get("flat", False), crop=extra.get("crop"))
            tile_m = extra.get("tile_m", tile_m)
            tile, tint = roll_seam(brighten(tile)), True
            size = (size, size)
        im = quantise(tile, pal)
        im.save(d / f"{name}.png", optimize=True)
        mean = np.asarray(im.convert("RGB"), np.float64).reshape(-1, 3).mean(axis=0) / 255.0
        mats.append({"id": id_, "name": name, "file": f"{name}.png", "size": list(size), "palette": pal,
                     "tile_m": float(tile_m), "per_quad": per_quad, "tint": tint,
                     "mean_rgb": [round(float(c), 3) for c in mean], "note": note,
                     "source": f"Stanford Open Campus Map 1.0, buildings/{glb}.glb material {material} (DbCL 1.0)"})
        print(f"{name:20s} id {id_}  {size}  pal {pal}  tile_m {tile_m}  uv m/unit {stats['mu']:.2f} x {stats['mv']:.2f}"
              f"{'  slope-u' if stats['slope_u'] else ''}")
    with open(d / "materials.yaml", "w") as f:
        f.write(HEADER.format(set=SET).replace("make_tiles.py", "make_ocm_tiles.py"))
        f.write(f"# Cut from the Stanford Open Campus Map's own textures (DbCL 1.0). {CREDIT}\n")
        yaml.safe_dump({"set": SET, "materials": mats}, f, sort_keys=False, default_flow_style=None, width=120)
    return mats


if __name__ == "__main__":
    build()
