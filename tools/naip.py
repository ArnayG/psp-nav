"""USGS NAIP roof colour (and a flat-versus-pitched cue) per campus building. US campuses only.

WORLDCRAFT.md strategy 3. NAIP (USDA FSA / USGS, public domain, 0.6 m, 4 bands R G B NIR) is fetched once
per campus bbox from The National Map's public ImageServer (no API key) and cached under
tools/cache/naip/<campus>.tif (+ .json: bbox, size, source). Builds read only the cache.

sample_features() then samples every building footprint, eroded by ~1 m:

- NAIP is not a true orthophoto: a roof is displaced radially away from the image nadir by
  height x distance / flying height (metres for a 30 m hall). Each footprint is slid over a small search
  window (bounded by its height) to the offset where the roof inside it is most uniform, the roof's own
  registration against the image.
- vegetation (NDVI > 0.2: overhanging trees) and shadow (dark against the roof's own brightness) pixels are
  rejected; the roof colour is the per-channel median of the rest;
- a pitch cue: a pitched roof shows two faces lit differently, so the brightness of the two halves split
  along (and across) the footprint's long axis differs; a flat roof's halves match.

calibrate() maps the raw NAIP medians into the game palette: a per-campus white balance on the brightest
roofs (membrane / concrete roofs are near-neutral), then lightness and saturation are compressed into the
range of the roof colours in tools/style_profiles (NAIP's fixed stretch is punchier than our palette and
roofs came out oversaturated), then a small pull towards the archetype's own roof colour keeps the campus
cohesive.

Never used for private home zones (worldcraft.check_public refuses before any request).
"""
import colorsys
import json
import math
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "naip"
SERVICE = "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage"
UA = {"User-Agent": "psp-nav-pipeline/1.0 (campus data import)"}
PIXEL_M = 0.6
TILE_PX = 1500
DEADLINE_S = 180         # per request, whole response
CREDIT = {"name": "USDA NAIP imagery via USGS The National Map", "short": False,     # About / Credits only: the toast is full
          "url": "https://apps.nationalmap.gov",
          "data": "roof colours (public domain)"}

ERODE_M = 1.0
CHROMA_REF = 0.32        # p97 saturation of non-vegetation pixels in a well-balanced NAIP year (Alabama 0.44)
SAT_KEEP = 0.9
EDGE_M = 5.0             # the roof's outer band: tile / copper eaves around a flat membrane centre (Purdue)
NDVI_VEG = 0.20
MIN_PIXELS = 20
MIN_VALID_SHARE = 0.30
PITCH_HI = 0.10            # half-to-half brightness contrast above this: pitched
PITCH_LO = 0.045           # below this: flat
BLEND = 0.80               # calibrated NAIP share; the rest is the archetype's roof colour


# ------------------------------------------------------------------ fetch

def cache_paths(campus_id):
    return CACHE / f"{campus_id}.tif", CACHE / f"{campus_id}.json"


class Mosaic:
    """A cached 4-band NAIP image over [west, south, east, north] on a plain lon/lat grid (EPSG:4326)."""

    def __init__(self, image, bbox):
        self.image = image                        # (H, W, 4) uint8: R G B NIR
        self.bbox = [float(v) for v in bbox]
        self.h, self.w = image.shape[:2]

    def to_px(self, lat, lon):
        w, s, e, n = self.bbox
        return (np.asarray(lon) - w) / (e - w) * self.w, (n - np.asarray(lat)) / (n - s) * self.h

    def pixel_m(self, proj):
        w, s, e, n = self.bbox
        return (e - w) * proj.kx / self.w, (n - s) * proj.kz / self.h


def _get(params, attempts=8):          # the USGS server 504s under load: be patient, never parallel
    import requests
    last = None
    for attempt in range(attempts):
        try:
            # hard deadline: after a stalled TLS read the server can hold a socket open for hours (a hung build
            # holds data/.university-build/lock and blocks every campus build), so stream with a total budget
            t0 = time.monotonic()
            with requests.get(SERVICE, params=params, headers=UA, timeout=(15, 60), stream=True) as r:
                chunks = []
                for chunk in r.iter_content(1 << 16):
                    chunks.append(chunk)
                    if time.monotonic() - t0 > DEADLINE_S:
                        raise requests.Timeout(f"NAIP request over {DEADLINE_S} s")
                r._content = b"".join(chunks)
                if r.status_code == 200:
                    return r
                last = f"HTTP {r.status_code}: {r.content[:120]!r}"
        except requests.RequestException as e:
            last = str(e)
        time.sleep(min(60, 5 * (attempt + 1)))
    raise RuntimeError(f"NAIP export failed: {last}")


def _params(bbox, size, f):
    return {"bbox": ",".join(f"{v:.9f}" for v in bbox), "bboxSR": 4326, "imageSR": 4326,
            "size": f"{size[0]},{size[1]}", "format": "tiff", "pixelType": "U8",
            "renderingRule": json.dumps({"rasterFunction": "None"}), "f": f}


def _export(bbox, size):
    """One tile. ArcGIS exportImage in EPSG:4326 forces square *degree* pixels and silently widens the extent to
    fit `size` otherwise (a metre-square request at 42 N came back stretched 1/cos(lat) in latitude), so the
    caller must ask for square degree pixels; f=json confirms the extent it will serve before the download."""
    import io
    import tifffile
    meta = _get(_params(bbox, size, "json")).json()
    ext = meta.get("extent") or {}
    got = [ext.get("xmin"), ext.get("ymin"), ext.get("xmax"), ext.get("ymax")]
    px = (bbox[2] - bbox[0]) / size[0]
    if None in got or max(abs(a - b) for a, b in zip(got, bbox)) > 0.25 * px \
            or (meta.get("width"), meta.get("height")) != tuple(size):
        raise RuntimeError(f"NAIP export would serve extent {got} {meta.get('width')}x{meta.get('height')} "
                           f"for {bbox} {size}: not registered")
    r = _get(_params(bbox, size, "image"))
    if r.content[:2] not in (b"II", b"MM"):
        raise RuntimeError(f"NAIP export returned {r.content[:120]!r}")
    a = tifffile.imread(io.BytesIO(r.content))
    if a.ndim != 3 or a.shape[2] < 4 or a.shape[:2] != (size[1], size[0]):
        raise RuntimeError(f"unexpected NAIP tile shape {a.shape}")
    return a[..., :4]


def grid(bbox, pixel_m=PIXEL_M):
    """Square-degree pixel grid over bbox: (bbox snapped to whole pixels, width, height, degrees per pixel).
    The pixel is PIXEL_M tall (latitude); in longitude it is the same number of degrees, i.e. finer."""
    from zone_common import KZ
    w, s, e, n = (float(v) for v in bbox)
    deg = pixel_m / KZ
    width, height = int(math.ceil((e - w) / deg)), int(math.ceil((n - s) / deg))
    return [w, n - height * deg, w + width * deg, n], width, height, deg


def fetch(campus_id, bbox, *, offline=False, log=print, export=None):
    """bbox [west, south, east, north] -> Mosaic, from the cache or fetched tile by tile and cached."""
    tif, meta = cache_paths(campus_id)
    if tif.is_file() and meta.is_file():
        import tifffile
        m = json.loads(meta.read_text())
        if m.get("grid") == "square_degree":          # caches from before the registration fix are refetched
            return Mosaic(tifffile.imread(tif), m["bbox"])
        if offline:
            raise FileNotFoundError(f"{tif} predates the square-degree grid; refetch it")
    if offline:
        raise FileNotFoundError(f"{tif} is not cached")
    import tifffile
    from downloads import atomic_path
    export = export or _export
    (w, s, e, n), width, height, deg = grid(bbox)
    image = np.zeros((height, width, 4), np.uint8)
    for y0 in range(0, height, TILE_PX):
        for x0 in range(0, width, TILE_PX):
            tw, th = min(TILE_PX, width - x0), min(TILE_PX, height - y0)
            tb = [w + x0 * deg, n - (y0 + th) * deg, w + (x0 + tw) * deg, n - y0 * deg]
            image[y0:y0 + th, x0:x0 + tw] = export(tb, (tw, th))
    CACHE.mkdir(parents=True, exist_ok=True)
    with atomic_path(tif) as tmp:
        tifffile.imwrite(tmp, image, compression="zlib")
    with atomic_path(meta) as tmp:
        tmp.write_text(json.dumps({"bbox": [w, s, e, n], "size": [width, height], "grid": "square_degree",
                                   "deg_per_px": deg, "source": SERVICE, "licence": "public domain (USDA FSA NAIP)",
                                   "fetched": time.strftime("%Y-%m-%d")}, indent=1))
    log(f"naip: {campus_id}: {width}x{height} px cached")
    return Mosaic(image, [w, s, e, n])


# ------------------------------------------------------------------ sampling

def _mask(poly_px, x0, y0, w, h):
    img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(img)
    for ring, value in [(poly_px.exterior, 1)] + [(r, 0) for r in poly_px.interiors]:
        draw.polygon([(x - x0, y - y0) for x, y in ring.coords], fill=value)
    return np.asarray(img, bool)


def _luma(rgb):
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _valid(px):
    """Per-pixel keep mask over (N, 4) samples: no vegetation, no shadow."""
    r, nir = px[:, 0].astype(float), px[:, 3].astype(float)
    ndvi = (nir - r) / np.maximum(nir + r, 1.0)
    y = _luma(px[:, :3].astype(float))
    not_veg = ndvi <= NDVI_VEG
    if not not_veg.any():
        return not_veg
    bright = np.percentile(y[not_veg], 75)
    return not_veg & (y >= max(28.0, 0.55 * bright))


def _uniformity(px):
    """Lower is a better roof fit: robust spread of the kept pixels relative to their brightness, plus the
    share of rejected (tree / shadow) pixels."""
    keep = _valid(px)
    share = keep.mean() if len(keep) else 0.0
    if keep.sum() < MIN_PIXELS:
        return 9.0
    rgb = px[keep, :3].astype(float)
    med = np.median(rgb, axis=0)
    spread = np.abs(rgb - med).sum(axis=1).mean()        # mean, not median: a 15 % strip of paving must count
    return spread / (_luma(med[None])[0] + 25.0) + 1.5 * (1.0 - share)


def _pitch(px_xy, keep, y, axis, centre):
    """Brightness contrast between the halves either side of the long axis and of the short axis."""
    best = 0.0
    for a in (axis, np.array([-axis[1], axis[0]])):
        side = ((px_xy - centre) @ np.array([-a[1], a[0]])) > 0
        sa, sb = keep & side, keep & ~side
        if sa.sum() < MIN_PIXELS // 2 or sb.sum() < MIN_PIXELS // 2:
            continue
        ya, yb = np.median(y[sa]), np.median(y[sb])
        best = max(best, abs(ya - yb) / max((ya + yb) / 2, 1.0))
    return best


def sample(mosaic, poly_xz, proj, height_m=10.0, debug=False):
    """One footprint (zone metres) -> {rgb (raw 0..255), pitch, cue, pixels, valid, shift_m} or None."""
    from shapely.geometry import Polygon
    g = poly_xz if poly_xz.is_valid else poly_xz.buffer(0)
    core = g.buffer(-ERODE_M)
    if core.is_empty or core.area < 0.35 * g.area:
        core = g.buffer(-ERODE_M / 2)
    if core.is_empty:
        return None
    if core.geom_type != "Polygon":
        core = max(core.geoms, key=lambda p: p.area)

    def to_px(poly):
        x, z = np.asarray(poly.exterior.coords).T
        lat, lon = proj.inv(x, z)
        cx, cy = mosaic.to_px(lat, lon)
        holes = []
        for ring in poly.interiors:
            hx, hz = np.asarray(ring.coords).T
            hlat, hlon = proj.inv(hx, hz)
            holes.append(np.column_stack(mosaic.to_px(hlat, hlon)))
        return Polygon(np.column_stack([cx, cy]), holes)

    pp = to_px(core)
    pmx, pmz = mosaic.pixel_m(proj)
    reach = int(math.ceil(min(max(0.45 * float(height_m), 2.0), 15.0) / min(pmx, pmz)))
    minx, miny, maxx, maxy = pp.bounds
    x0, y0 = int(math.floor(minx)), int(math.floor(miny))
    w, h = int(math.ceil(maxx)) - x0 + 1, int(math.ceil(maxy)) - y0 + 1
    if x0 - reach < 0 or y0 - reach < 0 or x0 + w + reach > mosaic.w or y0 + h + reach > mosaic.h:
        return None
    mask = _mask(pp, x0, y0, w, h)
    if mask.sum() < MIN_PIXELS:
        return None
    win = mosaic.image[y0 - reach:y0 + h + reach, x0 - reach:x0 + w + reach]
    step = max(1, reach // 6)
    best = None
    for dy in range(-reach, reach + 1, step):
        for dx in range(-reach, reach + 1, step):
            px = win[reach + dy:reach + dy + h, reach + dx:reach + dx + w][mask]
            score = _uniformity(px) + 0.004 * math.hypot(dx, dy)        # prefer the smaller shift on ties
            if best is None or score < best[0]:
                best = (score, dx, dy)
    _, dx, dy = best
    sub = win[reach + dy:reach + dy + h, reach + dx:reach + dx + w]
    px = sub[mask]
    keep = _valid(px)
    if keep.sum() < MIN_PIXELS or keep.mean() < MIN_VALID_SHARE:
        return None
    rgb = np.median(px[keep, :3].astype(float), axis=0)
    edge_rgb = None
    inner = core.buffer(-EDGE_M)
    if not inner.is_empty and inner.area >= 0.15 * core.area:
        inner_mask = np.zeros_like(mask)
        for part in getattr(inner, "geoms", [inner]):
            if part.geom_type == "Polygon":
                inner_mask |= _mask(to_px(part), x0, y0, w, h)
        band = mask & ~inner_mask
        bpx = sub[band]
        bkeep = _valid(bpx) if len(bpx) else np.zeros(0, bool)
        if bkeep.sum() >= MIN_PIXELS:
            edge_rgb = np.median(bpx[bkeep, :3].astype(float), axis=0)
    yy, xx = np.nonzero(mask)
    pts = np.column_stack([xx, yy]).astype(float)
    mrr = np.asarray(pp.minimum_rotated_rectangle.exterior.coords[:4])
    edges = np.roll(mrr, -1, axis=0) - mrr
    axis = edges[np.linalg.norm(edges, axis=1).argmax()]
    axis = axis / max(np.linalg.norm(axis), 1e-9)
    pitch = _pitch(pts, keep, _luma(px[:, :3].astype(float)), axis, pts[keep].mean(axis=0))
    cue = "pitched" if pitch >= PITCH_HI else "flat" if pitch <= PITCH_LO else None
    if debug:
        y = _luma(px[:, :3].astype(float))
        fish = []
        for a in (axis, np.array([-axis[1], axis[0]])):
            side = ((pts - pts[keep].mean(axis=0)) @ np.array([-a[1], a[0]])) > 0
            sa, sb = keep & side, keep & ~side
            if sa.sum() > 5 and sb.sum() > 5:
                within = (y[sa].var() * sa.sum() + y[sb].var() * sb.sum()) / (sa.sum() + sb.sum())
                fish.append((y[sa].mean() - y[sb].mean()) ** 2 / max(within, 1.0))
        h_, l_, s_ = colorsys.rgb_to_hls(*(rgb / 255))
        cv = float(y[keep].std() / max(y[keep].mean(), 1))
        p90 = float(np.percentile(np.abs(y[keep] - np.median(y[keep])), 90) / max(np.median(y[keep]), 1))
        names = ("half", "fisher", "cv", "p90dev", "light", "sat", "hue", "area_px", "valid")
        vals = (pitch, max(fish) if fish else 0, cv, p90, l_, s_, h_, float(mask.sum()), float(keep.mean()))
        return {"features": vals, "features_names": names}
    return {"rgb": [round(float(v), 1) for v in rgb], "pitch": round(float(pitch), 3), "cue": cue,
            "pixels": int(len(px)), "valid": round(float(keep.mean()), 3),
            "shift_m": round(math.hypot(dx * pmx, dy * pmz), 1),
            "edge_rgb": None if edge_rgb is None else [round(float(v), 1) for v in edge_rgb]}


def _height(tags):
    from zone_style import parse_len
    h = parse_len(tags.get("height"))
    if h is not None and 1 <= h <= 400:
        return h
    levels = parse_len(tags.get("building:levels"))
    return levels * 3.2 if levels and 0 < levels < 120 else 10.0


def chroma_gain(mosaic):
    """NAIP years differ a lot in saturation (Indiana's Purdue mosaic: p97 0.19, its terracotta reads beige-grey;
    Alabama 0.44): the gain that brings the mosaic's non-vegetation p97 saturation to CHROMA_REF, clamped 1..2."""
    a = mosaic.image[::4, ::4].reshape(-1, mosaic.image.shape[2]).astype(float) / 255.0
    rgb, nir = a[:, :3], a[:, 3]
    ndvi = (nir - rgb[:, 0]) / np.maximum(nir + rgb[:, 0], 1e-6)
    mx, mn = rgb.max(1), rgb.min(1)
    light = (mx + mn) / 2
    sat = np.where(light < 0.5, (mx - mn) / np.maximum(mx + mn, 1e-6), (mx - mn) / np.maximum(2 - mx - mn, 1e-6))
    keep = (ndvi < 0.1) & (light > 0.2) & (light < 0.85)
    if keep.sum() < 1000:
        return 1.0
    return float(np.clip(CHROMA_REF / max(float(np.percentile(sat[keep], 97)), 1e-3), 1.0, 2.0))


def stretch(rgb, gain):
    """Raw 0..255 colour with its HLS saturation scaled by `gain` (hue and lightness kept)."""
    h, l, s = colorsys.rgb_to_hls(*np.clip(np.asarray(rgb, float) / 255.0, 0, 1))
    return [round(v * 255, 1) for v in colorsys.hls_to_rgb(h, l, min(1.0, s * gain))]


def sample_features(features, mosaic, proj):
    """Sample every building / part footprint -> ({id(feature): calibrated sample}, stats)."""
    raw = {}
    total = 0
    for f in features:
        tg = f["tags"]
        if not ("building" in tg or "building:part" in tg) or tg.get("building") in ("no", "construction", "roof"):
            continue
        total += 1
        s = sample(mosaic, f["xz"], proj, _height(tg))
        if s is not None:
            raw[id(f)] = s
    cg = chroma_gain(mosaic)
    for s in raw.values():
        s["rgb_raw"] = s["rgb"]
        s["rgb"] = stretch(s["rgb"], cg)
        if s.get("edge_rgb") is not None:
            s["edge_rgb"] = stretch(s["edge_rgb"], cg)
    gains = white_balance([s["rgb"] for s in raw.values()])
    for s in raw.values():
        s["colour"] = calibrate(s["rgb"], gains)
        if s.get("edge_rgb") is not None:
            s["edge_colour"] = calibrate(s["edge_rgb"], gains)
    cues = [s["cue"] for s in raw.values()]
    stats = {"buildings": total, "sampled": len(raw), "pitched_cue": cues.count("pitched"),
             "flat_cue": cues.count("flat"), "gains": [round(g, 3) for g in gains], "chroma_gain": round(cg, 2),
             "median_shift_m": round(float(np.median([s["shift_m"] for s in raw.values()])), 1) if raw else None}
    return raw, stats


# ------------------------------------------------------------------ calibration

@lru_cache(maxsize=1)
def palette_range():
    """(lightness lo, hi, max saturation) over every roof colour in tools/style_profiles."""
    import yaml
    from PIL import ImageColor
    ls, ss = [], []
    for path in (TOOLS / "style_profiles").glob("*.yaml"):
        doc = yaml.safe_load(path.read_text()) or {}
        block = doc.get("campus") or {}
        for key in ("roof_colour", "flat_roof_colour"):
            v = block.get(key)
            if isinstance(v, str) and v.startswith("#"):
                r, g, b = (c / 255 for c in ImageColor.getrgb(v)[:3])
                _, l, s = colorsys.rgb_to_hls(r, g, b)
                ls.append(l)
                ss.append(s)
    if len(ls) < 4:
        return 0.20, 0.86, 0.40
    return (max(0.12, float(np.percentile(ls, 2)) - 0.04), min(0.90, float(np.percentile(ls, 98)) + 0.02),
            min(0.55, float(np.percentile(ss, 95)) + 0.03))


def white_balance(rgbs):
    """Per-channel gains that make the median of the brightest third of the roofs neutral (clamped)."""
    if len(rgbs) < 8:
        return (1.0, 1.0, 1.0)
    a = np.asarray(rgbs, float)
    y = _luma(a)
    top = a[y >= np.percentile(y, 66)]
    ref = np.median(top, axis=0)
    grey = _luma(ref[None])[0]
    return tuple(float(np.clip(grey / max(c, 1.0), 0.88, 1.12)) for c in ref)


def calibrate(rgb, gains=(1.0, 1.0, 1.0)):
    """Raw NAIP 0..255 median -> palette-range colour 0..1 (before the archetype blend)."""
    c = np.clip(np.asarray(rgb, float) * np.asarray(gains) / 255.0, 0, 1)
    h, l, s = colorsys.rgb_to_hls(*c)
    lo, hi, smax = palette_range()
    l = lo + (hi - lo) * l                       # compress, keeping order: white membrane stays the lightest
    # keep the *absolute* chroma (max - min), not HLS saturation: near white, a 2-3 % channel spread is a large HLS
    # saturation, and carrying it down to the compressed lightness turned Alabama's white metal roofs lavender
    span = max(1e-6, 1 - abs(2 * l - 1))
    s = min((float(c.max() - c.min()) / span) * SAT_KEEP, smax)
    return [round(v, 4) for v in colorsys.hls_to_rgb(h, l, s)]


def blend(naip_rgb, archetype_rgb, share=BLEND):
    return [round(share * a + (1 - share) * b, 4) for a, b in zip(naip_rgb, archetype_rgb)]


def hexcolour(rgb):
    return "#" + "".join(f"{int(round(max(0, min(1, v)) * 255)):02X}" for v in rgb)
