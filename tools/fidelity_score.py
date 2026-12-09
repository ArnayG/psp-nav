#!/usr/bin/env python3
"""Numeric reference-vs-render fidelity score (dev tool; the automated version of judging campus_sbs sheets).

    tools/.venv/bin/python tools/fidelity_score.py score REF.jpg OURS.png [--kind street|aerial]
    tools/.venv/bin/python tools/fidelity_score.py validate          # agreement with the human-judged round 1
    tools/.venv/bin/python tools/fidelity_score.py segment REF.jpg --out seg.png   # debug: region overlay

Both images are centre-cropped to the 640x400 panel (exactly like campus_sbs.panel) and analysed at 160x100.
Sub-scores, each in [0, 1] (higher = closer to the reference):

- layout: both images are segmented the same way into sky / vegetation / built (walls, roofs) / ground with
  colour + position heuristics (sky = smooth blue or overcast pixels connected to the top edge; vegetation =
  green hue in CIE Lab; street views split the rest at a horizon row into built above and ground below; aerials
  keep it as built = roofs + paving). Layout compares the label mix per cell of a 8x5 grid.
- colour: per region, the distance between the dominant 4-colour Lab palettes (k-means; symmetric chamfer,
  lightness at half weight since photo exposure varies) and the Bhattacharyya overlap of its Lab histograms
  (a*b* 2-D plus L 1-D), weighted by the region's share of the reference.
- edges: edge-orientation histograms (Sobel on blurred greyscale) on the same grid: where the structure is
  and which way it runs (facade verticals, window rows, roof lines).
- ssim: structural similarity of 80x50 blurred greyscale.
- ortho (views of type `ortho` only, US campuses): our top-down render against a USGS NAIP orthophoto (public
  domain, 4-band): building-mask IoU, canopy IoU (NDVI), vegetation IoU and roof colour.

The view score is the weighted sum (WEIGHTS / ORTHO_WEIGHTS); sub-scores are always reported alongside it.
NAIP crops are fetched per ortho view (USGS ImageServer, square-degree pixels) and cached locally;
worldcraft.check_public refuses the private home zones (and any box near them) before a request is made.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
PANEL = (640, 400)
WORK = (160, 100)
GRID = (8, 5)                    # cells across, down (20x20 px at the working size)
SKY, VEG, BUILT, GROUND = range(4)
REGIONS = ("sky", "veg", "built", "ground")
HORIZON = 0.55                   # street views: the horizon row as a share of the height (pitch ~4 deg, fov 85)
WEIGHTS = {"layout": 0.30, "colour": 0.30, "edges": 0.25, "ssim": 0.15}
ORTHO_WEIGHTS = {"building_iou": 0.30, "canopy_iou": 0.30, "veg_iou": 0.15, "roof_colour": 0.25}
REGION_COLOUR_WEIGHT = {"sky": 0.5, "veg": 1.0, "built": 1.5, "ground": 1.0}   # sky colour is mostly weather


# ------------------------------------------------------------------ image helpers
def load_panel(path_or_img, size=PANEL):
    """RGB float array (h, w, 3) in [0, 1], centre-cropped to the panel aspect like campus_sbs.panel."""
    img = path_or_img if isinstance(path_or_img, Image.Image) else Image.open(path_or_img)
    img = ImageOps.fit(img.convert("RGB"), size, Image.LANCZOS)
    return np.asarray(img, dtype=np.float64) / 255.0


def resize(rgb, size):
    img = Image.fromarray((np.clip(rgb, 0, 1) * 255 + 0.5).astype(np.uint8))
    return np.asarray(img.resize(size, Image.BOX), dtype=np.float64) / 255.0


def rgb_to_lab(rgb):
    """sRGB [0,1] -> CIE Lab (D65)."""
    c = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def _shift_sum(img, kernel, axis):
    r = len(kernel) // 2
    pad = [(0, 0)] * img.ndim
    pad[axis] = (r, r)
    p = np.pad(img, pad, mode="edge")
    out = np.zeros_like(img, dtype=np.float64)
    n = img.shape[axis]
    for i, k in enumerate(kernel):
        out += k * np.take(p, np.arange(i, i + n), axis=axis)
    return out


def blur(img, sigma):
    if sigma <= 0:
        return img.astype(np.float64)
    r = max(1, int(math.ceil(3 * sigma)))
    x = np.arange(-r, r + 1)
    k = np.exp(-x * x / (2 * sigma * sigma))
    k /= k.sum()
    return _shift_sum(_shift_sum(img, k, 0), k, 1)


def sobel(g):
    gx = _shift_sum(_shift_sum(g, [1, 2, 1], 0), [-1, 0, 1], 1)
    gy = _shift_sum(_shift_sum(g, [-1, 0, 1], 0), [1, 2, 1], 1)
    return gx, gy


def _dilate(mask):
    out = mask.copy()
    out[1:] |= mask[:-1]
    out[:-1] |= mask[1:]
    out[:, 1:] |= mask[:, :-1]
    out[:, :-1] |= mask[:, 1:]
    return out


def flood_from_top(candidates):
    """Pixels of `candidates` 4-connected to the top row."""
    seed = np.zeros_like(candidates)
    seed[0] = candidates[0]
    while True:
        grown = _dilate(seed) & candidates
        if (grown == seed).all():
            return seed
        seed = grown


# ------------------------------------------------------------------ segmentation
def segment(rgb, kind="street"):
    """Label map (h, w) of SKY / VEG / BUILT / GROUND from colour and position (same rules for photo and render)."""
    lab = rgb_to_lab(blur(rgb, 0.7))
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    C = np.hypot(a, b)
    hue = np.degrees(np.arctan2(b, a)) % 360
    # grass and foliage sit at hue ~105-135; limestone, buff brick and sandstone at ~78-88 (not vegetation)
    veg = (((hue >= 97) & (hue <= 170) & (C >= 9) & (b > 2)) |
           ((hue >= 95) & (hue <= 175) & (C >= 5) & (L < 40) & (b > 1)))
    gx, gy = sobel(L)
    smooth = np.hypot(gx, gy) / 8 < 4.0
    sky_colour = ((b < -4) & (L > 45)) | ((C < 12) & (L > 70))
    bright = (L > 88) & (C < 10)          # blown-out overcast sky seen through branches is not smooth
    sky = flood_from_top(sky_colour & (smooth | bright) & ~veg)
    labels = np.full(L.shape, BUILT, dtype=np.int8)
    if kind != "aerial":
        labels[int(round(HORIZON * L.shape[0])):] = GROUND
    labels[veg] = VEG
    labels[sky] = SKY
    return labels


def overlay(rgb, labels):
    tint = np.array([[0.35, 0.6, 1.0], [0.2, 0.8, 0.2], [0.9, 0.4, 0.3], [0.8, 0.8, 0.3]])
    return np.clip(0.45 * rgb + 0.55 * tint[labels], 0, 1)


# ------------------------------------------------------------------ sub-scores
def _cells(shape):
    h, w = shape
    ys = np.linspace(0, h, GRID[1] + 1).astype(int)
    xs = np.linspace(0, w, GRID[0] + 1).astype(int)
    return [(slice(ys[j], ys[j + 1]), slice(xs[i], xs[i + 1])) for j in range(GRID[1]) for i in range(GRID[0])]


def layout_score(lr, lq):
    diffs = []
    for cell in _cells(lr.shape):
        pr = np.bincount(lr[cell].ravel(), minlength=4) / lr[cell].size
        pq = np.bincount(lq[cell].ravel(), minlength=4) / lq[cell].size
        diffs.append(0.5 * np.abs(pr - pq).sum())
    return float(1 - np.mean(diffs))


def _hists(lab):
    ab, _, _ = np.histogram2d(lab[:, 1], lab[:, 2], bins=8, range=[[-48, 48], [-48, 48]])
    l, _ = np.histogram(lab[:, 0], bins=10, range=(0, 100))
    ab = blur(ab, 0.6).ravel()
    l = np.convolve(l.astype(float), [0.25, 0.5, 0.25], mode="same")
    return ab / max(ab.sum(), 1e-9), l / max(l.sum(), 1e-9)


def palette(lab, k=4, iters=8, seed=0):
    """k dominant Lab colours (k-means, deterministic) and their pixel shares."""
    pts = lab.reshape(-1, 3)
    if len(pts) > 2000:
        pts = pts[np.random.default_rng(seed).choice(len(pts), 2000, replace=False)]
    order = np.argsort(pts[:, 0] + 0.01 * pts[:, 1])
    centres = pts[order[np.linspace(0, len(pts) - 1, k).astype(int)]].copy()
    for _ in range(iters):
        d = np.linalg.norm(pts[:, None, :] - centres[None], axis=2)
        lab_of = d.argmin(axis=1)
        for j in range(k):
            if (lab_of == j).any():
                centres[j] = pts[lab_of == j].mean(axis=0)
    shares = np.bincount(lab_of, minlength=k) / len(pts)
    return centres, shares


def palette_distance(pr, pq):
    """Symmetric chamfer distance between two weighted palettes; lightness counts half (exposure varies)."""
    (cr, wr), (cq, wq) = pr, pq
    diff = cr[:, None, :] - cq[None]
    d = np.sqrt((0.5 * diff[..., 0]) ** 2 + diff[..., 1] ** 2 + diff[..., 2] ** 2)
    return float(0.5 * ((wr * d.min(axis=1)).sum() + (wq * d.min(axis=0)).sum()))


def region_colour(lab_r, lab_q):
    """Similarity of two pixel sets (n, 3) in Lab: dominant-palette distance and histogram overlap."""
    dE = palette_distance(palette(lab_r), palette(lab_q))
    (ar, lr), (aq, lq) = _hists(lab_r), _hists(lab_q)
    bc = 0.5 * (np.sqrt(ar * aq).sum() + np.sqrt(lr * lq).sum())
    return 0.6 * math.exp(-dE / 15) + 0.4 * float(bc), dE


def colour_score(lab_r, lr, lab_q, lq):
    total, wsum, per = 0.0, 0.0, {}
    n = lr.size
    for r, name in enumerate(REGIONS):
        mr, mq = lr == r, lq == r
        share = mr.sum() / n
        if share < 0.02:
            continue
        w = share * REGION_COLOUR_WEIGHT[name]
        if mq.sum() / n < 0.005:
            s, dE = 0.0, None                       # the region is missing from our render
        else:
            s, dE = region_colour(lab_r[mr], lab_q[mq])
        per[name] = {"score": round(s, 4), "dE": None if dE is None else round(dE, 1), "share": round(float(share), 3)}
        total += w * s
        wsum += w
    return (total / wsum if wsum else 1.0), per


def _edge_hists(grey):
    gx, gy = sobel(blur(grey, 1.0))
    mag = np.hypot(gx, gy)
    mag = np.minimum(mag, np.percentile(mag, 95) + 1e-9)
    ori = (np.arctan2(gy, gx) % math.pi) / math.pi * 8
    bins = np.minimum(ori.astype(int), 7)
    H = np.array([np.bincount(bins[c].ravel(), weights=mag[c].ravel(), minlength=8) for c in _cells(grey.shape)])
    return H


def edge_score(gr, gq):
    Hr, Hq = _edge_hists(gr), _edge_hists(gq)
    Dr, Dq = Hr / max(Hr.sum(), 1e-9), Hq / max(Hq.sum(), 1e-9)
    spatial = np.minimum(Dr, Dq).sum()
    er = Hr.sum(axis=1)
    nr = Hr / np.maximum(er[:, None], 1e-9)
    nq = Hq / np.maximum(Hq.sum(axis=1)[:, None], 1e-9)
    orient = (np.minimum(nr, nq).sum(axis=1) * er).sum() / max(er.sum(), 1e-9)
    return float(0.5 * spatial + 0.5 * orient)


def ssim(gr, gq, sigma=1.5):
    C1, C2 = 0.01 ** 2, 0.03 ** 2
    mr, mq = blur(gr, sigma), blur(gq, sigma)
    vr = blur(gr * gr, sigma) - mr * mr
    vq = blur(gq * gq, sigma) - mq * mq
    cv = blur(gr * gq, sigma) - mr * mq
    s = ((2 * mr * mq + C1) * (2 * cv + C2)) / ((mr * mr + mq * mq + C1) * (vr + vq + C2))
    return float(np.clip(s.mean(), 0, 1))


def centre_shares(labels):
    """Label shares in the middle half of the width and the upper 60 % of the height: where the photo's subject
    building usually stands (used to flag a tree that newly hides it)."""
    h, w = labels.shape
    c = labels[:int(0.6 * h), w // 4: 3 * w // 4]
    return {n: round(float((c == i).mean()), 3) for i, n in enumerate(REGIONS)}


def score_images(ref, ours, kind="street"):
    """Score our render against the reference (both RGB arrays or paths; any size, centre-cropped to the panel)."""
    ref = ref if isinstance(ref, np.ndarray) else load_panel(ref)
    ours = ours if isinstance(ours, np.ndarray) else load_panel(ours)
    ref, ours = resize(ref, WORK), resize(ours, WORK)
    lr, lq = segment(ref, kind), segment(ours, kind)
    lab_r, lab_q = rgb_to_lab(ref), rgb_to_lab(ours)
    colour, per = colour_score(lab_r, lr, lab_q, lq)
    gr = rgb_to_lab(resize(ref, (80, 50)))[..., 0] / 100
    gq = rgb_to_lab(resize(ours, (80, 50)))[..., 0] / 100
    sub = {"layout": layout_score(lr, lq), "colour": colour,
           "edges": edge_score(lab_r[..., 0] / 100, lab_q[..., 0] / 100), "ssim": ssim(gr, gq)}
    total = sum(WEIGHTS[k] * v for k, v in sub.items())
    med = lambda lab, lbl: {n: [round(float(v), 1) for v in np.median(lab[lbl == i], axis=0)]
                            for i, n in enumerate(REGIONS) if (lbl == i).sum() >= 20}
    return {"score": round(total, 4), **{k: round(v, 4) for k, v in sub.items()}, "regions": per,
            "lab_ref": med(lab_r, lr), "lab_ours": med(lab_q, lq),
            "centre_ref": centre_shares(lr), "centre_ours": centre_shares(lq),
            "areas_ref": {n: round(float((lr == i).mean()), 3) for i, n in enumerate(REGIONS)},
            "areas_ours": {n: round(float((lq == i).mean()), 3) for i, n in enumerate(REGIONS)}}


# ------------------------------------------------------------------ ortho (NAIP) scoring
NAIP_SERVICE = "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage"
NAIP_UA = {"User-Agent": "psp-nav-fidelity/1.0 (public-domain orthophoto reference for a game map pipeline)"}
HILLCLIMB_REF = ROOT / ".orchestrator" / "ref" / "hillclimb"


def naip_export(bbox, width):
    """4-band NAIP over bbox [west, south, east, north] in EPSG:4326, `width` px wide. The ImageServer forces
    square *degree* pixels (it widens the extent otherwise), so the height follows the bbox's degree aspect."""
    import io
    import urllib.parse
    import urllib.request

    w, s, e, n = bbox
    height = int(round((n - s) / ((e - w) / width)))
    q = dict(bbox=",".join(f"{v:.7f}" for v in bbox), bboxSR=4326, imageSR=4326, size=f"{width},{height}",
             format="tiff", pixelType="U8", renderingRule=json.dumps({"rasterFunction": "None"}), f="image")
    req = urllib.request.Request(NAIP_SERVICE + "?" + urllib.parse.urlencode(q), headers=NAIP_UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
    a = np.asarray(Image.open(io.BytesIO(data)))
    if a.ndim != 3 or a.shape[2] < 4 or a.shape[:2] != (height, width):
        raise ValueError(f"NAIP export: unexpected image {a.shape}, wanted {(height, width, 4)}")
    return a[..., :4]


def naip_grid(campus, rect, res=1.0, cache_dir=None):
    """NAIP (R, G, B, NIR) uint8 on a zone-local grid rect (x0, z0, x1, z1) at `res` m/px, cached as a PNG
    (RGBA = RGB + NIR) in .orchestrator/ref/hillclimb/<campus>/. worldcraft.check_public refuses the private
    zones and any box near a private area before a request is made."""
    import worldcraft
    from zone_common import Proj

    cache_dir = Path(cache_dir) if cache_dir else HILLCLIMB_REF / campus
    key = "_".join(str(int(round(v))) for v in rect)
    path = cache_dir / f"naip_{key}_{res:g}m.png"
    w, h = int(round((rect[2] - rect[0]) / res)), int(round((rect[3] - rect[1]) / res))
    if path.is_file():
        return np.asarray(Image.open(path))
    zone = json.loads((ROOT / "data" / "zones" / f"u_{campus}" / "zone.json").read_text())
    proj = Proj(*zone["origin"])
    n, west = proj.inv(rect[0], rect[1])
    s_, east = proj.inv(rect[2], rect[3])
    bbox = [float(west), float(s_), float(east), float(n)]
    worldcraft.check_public(f"u_{campus}", worldcraft.zone_row(campus), bbox)
    img = naip_export(bbox, min(4000, int(round(w * res / 0.6))))
    # resample onto the metre grid (both grids are linear in lon/lat over a campus)
    out = np.asarray(Image.fromarray(img, "RGBA").resize((w, h), Image.BOX))
    cache_dir.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out, "RGBA").save(path)
    return out


def render_ortho(zone_dir, rect, res=1.0):
    """Top-down (nadir, orthographic) render of a zone rect: RGB (h, w, 3) and submesh kind per pixel (0 = none).
    Painter's order by triangle height; lod 0+1 everywhere (as near)."""
    import preview_zone as pz

    _, zone, blobs = pz.load_zone(None, str(zone_dir))
    P, C, K = pz.gather(blobs, rect=rect, cs=zone["chunk_size"])
    w, h = int(round((rect[2] - rect[0]) / res)), int(round((rect[3] - rect[1]) / res))
    rgb = Image.new("RGB", (w, h), (0, 0, 0))
    lab = Image.new("L", (w, h), 0)
    dr, dl = ImageDraw.Draw(rgb), ImageDraw.Draw(lab)
    order = np.argsort(P[:, :, 1].max(axis=1), kind="stable")
    xs = (P[:, :, 0] - rect[0]) / res
    zs = (P[:, :, 2] - rect[1]) / res
    cols = (np.clip(C, 0, 1) * 255 + 0.5).astype(int)
    for t in order:
        poly = [(xs[t, 0], zs[t, 0]), (xs[t, 1], zs[t, 1]), (xs[t, 2], zs[t, 2])]
        dr.polygon(poly, fill=tuple(cols[t]))
        dl.polygon(poly, fill=int(K[t]))
    return np.asarray(rgb, dtype=np.float64) / 255, np.asarray(lab, dtype=np.int16)


def otsu(values, lo, hi, bins=64):
    hist, edges = np.histogram(np.clip(values, lo, hi), bins=bins, range=(lo, hi))
    p = hist / max(hist.sum(), 1)
    centres = 0.5 * (edges[1:] + edges[:-1])
    w0 = np.cumsum(p)
    m0 = np.cumsum(p * centres)
    mt = m0[-1]
    between = (mt * w0 - m0) ** 2 / np.maximum(w0 * (1 - w0), 1e-12)
    return float(centres[int(np.argmax(between))])


def iou(a, b):
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 1.0


def naip_masks(naip, exclude):
    """Vegetation, canopy, building and shadow masks of a NAIP (h, w, 4) uint8 array."""
    r, n = naip[..., 0].astype(float), naip[..., 3].astype(float)
    ndvi = (n - r) / np.maximum(n + r, 1)
    veg = ndvi > otsu(ndvi[~exclude], -0.6, 0.6)
    lum = rgb_to_lab(naip[..., :3] / 255.0)[..., 0]
    shadow = lum < np.percentile(lum[~exclude], 8)
    vk = veg & ~exclude          # tree crowns are darker than lawns (self-shadowing): split the two modes
    canopy = veg & (lum < otsu(lum[vk], 0, 100)) if vk.sum() > 50 else veg
    built = ~veg & ~shadow & ~exclude
    return {"veg": veg, "canopy": canopy, "built": built, "shadow": shadow, "ndvi": ndvi}


def score_ortho(naip, ours_rgb, ours_kind):
    """Score a top-down render (rgb, kind per pixel) against a NAIP array of the same grid."""
    k = ours_kind
    green = segment(ours_rgb, "aerial") == VEG
    water = k == 5
    paint = (k == 3) & ~green                   # mapped roads, paths, plazas: not buildings in either image
    exclude = water | _dilate(paint)
    m = naip_masks(naip, exclude)
    ours_built = (k == 2) | (k == 6)
    ours_canopy = k == 4
    ours_veg = ours_canopy | green
    sub = {"building_iou": iou(ours_built & ~exclude, m["built"]),
           "canopy_iou": iou(ours_canopy & ~water, m["canopy"] & ~water),
           "veg_iou": iou(ours_veg & ~water, m["veg"] & ~water)}
    both = ours_built & m["built"]
    if both.sum() > 50:
        ln = rgb_to_lab(naip[..., :3][both] / 255.0)
        lo = rgb_to_lab(ours_rgb[both])
        d = np.median(ln, axis=0) - np.median(lo, axis=0)
        dE = float(np.sqrt((0.5 * d[0]) ** 2 + d[1] ** 2 + d[2] ** 2))   # NAIP exposure varies: L counts half
        sub["roof_colour"] = math.exp(-dE / 20)
        sub["roof_dE"] = round(dE, 1)
        sub["roof_lab_naip"] = [round(float(v), 1) for v in np.median(ln, axis=0)]
        sub["roof_lab_ours"] = [round(float(v), 1) for v in np.median(lo, axis=0)]
    else:
        sub["roof_colour"] = 0.0
    sub["canopy_share_naip"] = float((m["canopy"] & ~water).mean())
    sub["canopy_share_ours"] = float((ours_canopy & ~water).mean())
    total = sum(ORTHO_WEIGHTS[key] * sub[key] for key in ORTHO_WEIGHTS)
    return {"score": round(total, 4), **{key: (round(v, 4) if isinstance(v, float) else v) for key, v in sub.items()}}


# ------------------------------------------------------------------ validation against round-1 human judgement
FIDELITY = ROOT / ".orchestrator" / "ref" / "campus-fidelity"
HUMAN_PAIRS = [("columbia", "03"), ("ucla", "03"), ("ut-austin", "05"), ("uoft", "09")]


def _view_kind(campus, nn):
    import yaml
    views = yaml.safe_load((FIDELITY / campus / "views.yaml").read_text())["views"]
    for v in views:
        if Path(v["file"]).stem.split("_")[0] == nn:
            return v.get("type", "street"), FIDELITY / campus / v["file"]
    return None, None


def compare_pair(campus, nn):
    kind, ref = _view_kind(campus, nn)
    d = FIDELITY / campus / "renders"
    before, after = d / f"before_{nn}.png", d / f"after_{nn}.png"
    if kind is None or not (ref.is_file() and before.is_file() and after.is_file()):
        return None
    sb, sa = score_images(ref, before, kind), score_images(ref, after, kind)
    return {"campus": campus, "view": nn, "kind": kind, "before": sb, "after": sa,
            "agree": sa["score"] > sb["score"]}


def validate(all_pairs=True):
    named = [r for r in (compare_pair(c, nn) for c, nn in HUMAN_PAIRS) if r]
    rest = []
    if all_pairs:
        for d in sorted(p for p in FIDELITY.iterdir() if (p / "views.yaml").is_file()):
            for f in sorted((d / "renders").glob("after_*.png")):
                nn = f.stem.split("_")[1]
                if (d.name, nn) in HUMAN_PAIRS:
                    continue
                r = compare_pair(d.name, nn)
                if r:
                    rest.append(r)
    return named, rest


def _print_validation(named, rest):
    def line(r):
        b, a = r["before"], r["after"]
        subs = " ".join(f"{k} {b[k]:.3f}->{a[k]:.3f}" for k in WEIGHTS)
        return f"  {r['campus']:<10} {r['view']} {r['kind']:<6} {b['score']:.3f} -> {a['score']:.3f} " \
               f"{'AGREE' if r['agree'] else 'disagree'}  ({subs})"
    print("Human-judged pairs (after clearly better):")
    for r in named:
        print(line(r))
    print(f"  agreement {sum(r['agree'] for r in named)}/{len(named)}")
    if rest:
        print("All other round-1 before/after pairs (after = the version the fidelity round shipped):")
        for r in rest:
            print(line(r))
        print(f"  agreement {sum(r['agree'] for r in rest)}/{len(rest)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("ref")
    s.add_argument("ours")
    s.add_argument("--kind", default="street", choices=("street", "aerial"))
    v = sub.add_parser("validate")
    v.add_argument("--named-only", action="store_true")
    v.add_argument("--json", default=None, help="also write the full results here")
    g = sub.add_parser("segment")
    g.add_argument("image")
    g.add_argument("--kind", default="street", choices=("street", "aerial"))
    g.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "score":
        print(json.dumps(score_images(a.ref, a.ours, a.kind), indent=1))
    elif a.cmd == "validate":
        named, rest = validate(not a.named_only)
        _print_validation(named, rest)
        if a.json:
            Path(a.json).write_text(json.dumps({"named": named, "rest": rest}, indent=1))
    elif a.cmd == "segment":
        rgb = resize(load_panel(a.image), WORK)
        Image.fromarray((overlay(rgb, segment(rgb, a.kind)) * 255).astype(np.uint8)).resize(PANEL, Image.NEAREST).save(a.out)


if __name__ == "__main__":
    main()
