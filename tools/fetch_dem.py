#!/usr/bin/env python3
"""Fetch bare-earth terrain (USGS 3DEP, public domain) for a 3D zone bbox.

Two sources, chosen by the zone's `dem_source` in regions.yaml:
  export  (default)  the 3DEP ImageServer `exportImage` endpoint, which resamples the best available
                     3DEP DEM (1 m LiDAR-derived over Stanford) to the requested grid. This sends
                     the zone bbox to the server.
  tiles              whole 1x1 degree USGS 3DEP 1/3 arc-second (~10 m) GeoTIFF tiles from the
                     public staged-products bucket (prd-tnm.s3.amazonaws.com), cached in
                     tools/cache/dem3dep/ and cropped locally. The request only names the 1-degree
                     tile, so nothing about the exact area of interest leaves the machine (use this
                     for private places such as a home).
Output is a float32 GeoTIFF in geographic lon/lat cached at tools/cache/dem_<zone>.tif, plus a
small JSON sidecar with the grid georeference.

    tools/.venv/bin/python tools/fetch_dem.py [--zone stanford] [--res 2.0] [--force]
"""
import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import requests
import tifffile

from downloads import DownloadError, atomic_path, cache_lock, download_file

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
UA = {"User-Agent": "psp-nav-pipeline/0.1"}
PAD_DEG = 0.0018  # fetch beyond the bbox so the whole chunk grid (which overhangs the bbox) has real data


def load_zone(zone_id):
    import osm_common   # merges the private overlay (private/regions.yaml)
    return osm_common.load_config()["zones"][zone_id]


def dem_paths(zone_id):
    return (os.path.join(CACHE, f"dem_{zone_id}.tif"), os.path.join(CACHE, f"dem_{zone_id}.json"))


TILE_URL = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/TIFF/current/{t}/USGS_13_{t}.tif"
TILE_DIR = os.path.join(CACHE, "dem3dep")


def tile_name(lat, lon):
    """USGS staged-product tile holding (lat, lon): n40w087 covers 39..40 N, 87..86 W."""
    n = int(math.floor(lat)) + 1
    w = -int(math.floor(lon))
    return f"{'n' if n >= 0 else 's'}{abs(n):02d}{'w' if w > 0 else 'e'}{abs(w):03d}"


def tiles_for_bbox(bbox):
    lon0, lat0, lon1, lat1 = bbox
    out = []
    for la in range(int(math.floor(lat0)), int(math.floor(lat1)) + 1):
        for lo in range(int(math.floor(lon0)), int(math.floor(lon1)) + 1):
            out.append(tile_name(la + 0.5, lo + 0.5))
    return out


def fetch_tile(name, force=False, *, tile_dir=None):
    """Download one whole 1x1 degree 3DEP tile (cached) -> local path."""
    tile_dir = TILE_DIR if tile_dir is None else tile_dir
    os.makedirs(tile_dir, exist_ok=True)
    path = os.path.join(tile_dir, f"USGS_13_{name}.tif")
    if os.path.exists(path) and not force:
        return path
    url = TILE_URL.format(t=name)
    print(f"downloading 3DEP tile {name} (~300-470 MB) ...")
    download_file(url, path, headers=UA, timeout=(20, 120), validate=validate_geotiff, force=force)
    return path


def validate_geotiff(path):
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        if "ModelPixelScaleTag" not in page.tags or "ModelTiepointTag" not in page.tags:
            raise ValueError("response did not contain GeoTIFF coordinates")


def _read_tile(path):
    """-> (array float32, lon_left, lat_top, res_lon, res_lat) of a 3DEP GeoTIFF tile."""
    with tifffile.TiffFile(path) as t:
        p = t.pages[0]
        sx, sy, _ = p.tags["ModelPixelScaleTag"].value
        tp = p.tags["ModelTiepointTag"].value
        a = p.asarray()
        nod = p.tags["GDAL_NODATA"].value if "GDAL_NODATA" in p.tags else None
    a = a.astype(np.float32)
    if nod is not None:
        a[a == float(str(nod).strip().strip(chr(0)))] = np.nan
    return a, float(tp[3]) - float(tp[0]) * sx, float(tp[4]) + float(tp[1]) * sy, float(sx), float(sy)


def fetch_from_tiles(zone_id, bbox, force=False, *, paths=None, tile_dir=None, request=None):
    """Use staged 3DEP tiles first, with Copernicus as the download fallback."""
    try:
        return _crop_tiles(zone_id, bbox, paths=paths, tile_dir=tile_dir, request=request)
    except (DownloadError, requests.RequestException, ValueError, KeyError) as exc:
        output = dem_paths(zone_id) if paths is None else paths
        cache = Path(tile_dir or TILE_DIR).parent / "dem"
        return _fetch_copernicus(zone_id, bbox, output, cache, exc, request=request)


def _fetch_copernicus(zone_id, bbox, paths, cache, failure, *, request=None):
    from university_dem import load_copernicus

    print(f"3DEP unavailable ({type(failure).__name__}), trying Copernicus")
    dem = load_copernicus(zone_id, bbox, cache, [cache])
    if dem.download_failed:
        raise DownloadError("3DEP and Copernicus could not provide elevation for the requested area") from failure
    w, s, e, n = bbox
    width = max(2, math.ceil((e - w) * 3600))
    height = max(2, math.ceil((n - s) * 3600))
    lon = w + (np.arange(width) + 0.5) * (e - w) / width
    lat = n - (np.arange(height) + 0.5) * (n - s) / height
    array = dem.sample(lat[:, None], lon[None, :]).astype(np.float32)
    tif, meta = paths
    _save_dem(tif, meta, array, {"bbox": list(bbox), "width": width, "height": height,
                                 "res_m": 30, "source": dem.source}, request)
    print(f"  -> {Path(tif).name} using {dem.source}")
    return tif, meta


def _save_dem(tif, meta, array, metadata, request=None):
    if request is not None:
        metadata["request"] = request
    with cache_lock(meta):
        with atomic_path(tif) as pending:
            tifffile.imwrite(pending, array)
            # If interrupted between renames, the missing marker triggers a fresh build.
            Path(meta).unlink(missing_ok=True)
        with atomic_path(meta) as pending:
            pending.write_text(json.dumps(metadata, indent=1))


def _crop_tiles(zone_id, bbox, *, paths, tile_dir, request):
    """Crop (and mosaic, if the bbox straddles a degree line) whole 3DEP 1/3" tiles to bbox."""
    tif, meta = dem_paths(zone_id) if paths is None else paths
    lon0, lat0, lon1, lat1 = bbox
    names = tiles_for_bbox(bbox)
    res = None
    parts = []
    for nm in names:
        a, left, top, sx, sy = _read_tile(fetch_tile(nm, tile_dir=tile_dir))
        res = (sx, sy)
        parts.append((a, left, top))
    sx, sy = res
    # output grid aligned to the tile pixel grid, covering bbox
    ref_left, ref_top = parts[0][1], parts[0][2]
    c0 = int(math.floor((lon0 - ref_left) / sx)); c1 = int(math.ceil((lon1 - ref_left) / sx))
    r0 = int(math.floor((ref_top - lat1) / sy)); r1 = int(math.ceil((ref_top - lat0) / sy))
    out = np.full((r1 - r0, c1 - c0), np.nan, np.float32)
    for a, left, top in parts:
        dc = int(round((left - ref_left) / sx)); dr = int(round((ref_top - top) / sy))
        # rows/cols of this tile inside the output window
        rr0, rr1 = max(r0, dr), min(r1, dr + a.shape[0])
        cc0, cc1 = max(c0, dc), min(c1, dc + a.shape[1])
        if rr1 <= rr0 or cc1 <= cc0:
            continue
        sub = a[rr0 - dr:rr1 - dr, cc0 - dc:cc1 - dc]
        win = out[rr0 - r0:rr1 - r0, cc0 - c0:cc1 - c0]
        fill = np.isnan(win)
        win[fill] = sub[fill]
    if np.isnan(out).all():
        raise DownloadError("3DEP tiles have no data over the zone bbox")
    w_, s_ = ref_left + c0 * sx, ref_top - r1 * sy
    e_, n_ = ref_left + c1 * sx, ref_top - r0 * sy
    _save_dem(tif, meta, out, {"bbox": [w_, s_, e_, n_], "width": int(out.shape[1]),
                               "height": int(out.shape[0]), "res_m": round(sy * 110574, 2),
                               "tiles": names,
                               "source": "USGS 3DEP 1/3 arc-second DEM (staged 1x1 degree tiles, cropped locally)"},
              request)
    print(f"  -> {tif} {out.shape[1]}x{out.shape[0]} px from {names}, elev {np.nanmin(out):.1f}..{np.nanmax(out):.1f} m")
    return tif, meta


def _dem_request(zone_id, res_m):
    if not math.isfinite(res_m) or res_m <= 0:
        raise ValueError("DEM resolution must be positive and finite")
    zone = load_zone(zone_id)
    source = zone.get("dem_source", "export")
    pad = PAD_DEG * (3 if source == "tiles" else 1)
    w, s, e, n = zone["bbox"]
    # Staged tiles are cropped at their native resolution, so res_m is not part of a tiles request.
    return {"bbox": [w - pad, s - pad, e + pad, n + pad], "res_m": None if source == "tiles" else res_m,
            "source": source}


def _legacy_matches(metadata, request):
    """A pair written before requests were recorded: keep it (no refetch) while its own record shows the
    same source family and export resolution, and its grid covers the requested box to within a pixel.
    Copernicus fallback data stands in for either source."""
    if "Copernicus" not in metadata.get("source", ""):
        tiles = "tiles" in metadata
        if tiles != (request["source"] == "tiles"):
            return False
        if not tiles and abs(float(metadata["res_m"]) - float(request["res_m"])) > 1e-6:
            return False
    w, s, e, n = metadata["bbox"]
    px, py = (e - w) / metadata["width"], (n - s) / metadata["height"]
    rw, rs, re_, rn = request["bbox"]
    return w <= rw + px and s <= rs + py and e >= re_ - px and n >= rn - py


def _recorded_res(meta):
    """The resolution the cached pair was requested at (legacy export pairs: their res_m), else 2 m."""
    try:
        metadata = json.loads(Path(meta).read_text())
        if "request" in metadata:
            res_m = float(metadata["request"]["res_m"])
        elif "exportImage" in metadata.get("source", ""):
            res_m = float(metadata["res_m"])
        else:
            return 2.0
        return res_m if math.isfinite(res_m) and res_m > 0 else 2.0
    except (OSError, ValueError, KeyError, TypeError):
        return 2.0


def _cached_dem(tif, meta, request):
    """(metadata, array) when the cached pair answers `request` and the TIFF reads as a sane grid."""
    try:
        metadata = json.loads(Path(meta).read_text())
        recorded = metadata.get("request")
        if recorded is None:
            if not _legacy_matches(metadata, request):
                return None
        elif recorded != request:
            return None
        w, s, e, n = metadata["bbox"]
        if not all(map(math.isfinite, (w, s, e, n))) or not (w < e and s < n):
            return None
        array = tifffile.imread(tif)
        if (array.ndim == 2 and min(array.shape) >= 2
                and array.shape == (metadata["height"], metadata["width"])
                and np.any((array >= -100) & (array <= 9000))):
            return metadata, array
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        pass
    return None


def fetch(zone_id, res_m=2.0, force=False):
    tif, meta = dem_paths(zone_id)
    request = _dem_request(zone_id, res_m)
    with cache_lock(tif):
        if not force and _cached_dem(tif, meta, request) is not None:
            return tif, meta
        return _fetch_dem(zone_id, tif, meta, request, force)


def _fetch_dem(zone_id, tif, meta, request, force):
    bbox = tuple(request["bbox"])
    res_m = request["res_m"]
    if request["source"] == "tiles":
        return fetch_from_tiles(zone_id, bbox, force, paths=(tif, meta), request=request)
    key = hashlib.sha256(json.dumps((*bbox, float(res_m))).encode()).hexdigest()[:16]
    export = Path(CACHE) / "dem" / f"export_{zone_id}_{key}.tif"
    try:
        arr = fetch_export(bbox, res_m, output=export, force=force)
    except (DownloadError, requests.RequestException, ValueError) as exc:
        return _fetch_copernicus(zone_id, bbox, (tif, meta), export.parent, exc, request=request)
    h, w = arr.shape
    _save_dem(tif, meta, arr, {"bbox": list(export_bbox(bbox, arr.shape, export)), "width": w, "height": h, "res_m": res_m,
                               "source": "USGS 3DEP Bare Earth DEM (exportImage)", "url": URL}, request)
    print(f"  -> {tif}  elev {np.nanmin(arr):.1f}..{np.nanmax(arr):.1f} m")
    return tif, meta


def fetch_export(bbox, res_m, timeout=(10, 45), *, output=None, force=False):
    """Fetch a WGS84 3DEP raster, with pixel centres inside the requested bounds."""
    lon0, lat0, lon1, lat1 = bbox
    latc = 0.5 * (lat0 + lat1)
    w = int(math.ceil((lon1 - lon0) * 111320 * math.cos(math.radians(latc)) / res_m))
    h = int(math.ceil((lat1 - lat0) * 110574 / res_m))
    params = {
        "bbox": f"{lon0},{lat0},{lon1},{lat1}", "bboxSR": 4326, "imageSR": 4326,
        "size": f"{w},{h}", "format": "tiff", "pixelType": "F32",
        "noDataInterpretation": "esriNoDataMatchAny", "interpolation": "RSP_BilinearInterpolation",
        "f": "image",
    }
    print(f"fetching 3DEP DEM {w}x{h} px (~{res_m} m) ...")

    def read(path):
        array = tifffile.imread(path).astype(np.float32)
        if array.shape != (h, w):
            raise ValueError(f"unexpected DEM shape {array.shape}, wanted {(h, w)}")
        DemGrid(array, bbox)
        return array

    def download(path):
        array = None

        def validate(pending):
            nonlocal array
            array = read(pending)

        download_file(URL, path, params=params, headers=UA, timeout=timeout, validate=validate, force=force)
        return array if array is not None else read(path)

    if output is not None:
        return download(output)
    with TemporaryDirectory() as directory:
        return download(Path(directory) / "export.tif")


def export_bbox(bbox, shape, path=None):
    """The extent an exportImage raster really covers, as (west, south, east, north) pixel edges.

    The 3DEP ImageServer keeps pixels square in *degrees*: it uses the larger of the two requested pixel sizes and
    centres the requested box, so our metre-square requests (fewer degrees of latitude per pixel than of longitude)
    come back covering ~1/cos(lat) more latitude than asked. Read against the requested box, terrain was squeezed
    north-south by ~0.75 (features up to ~350 m out of place at a campus edge, slopes steepened, buildings sunk into
    hills; 13.7 m std against 3DEP LiDAR at Cornell, 2.1 m once fixed). GeoTIFF tags win when the file has them; the
    inference is idempotent, so a box that is already the true extent is returned unchanged."""
    if path is not None:
        try:
            with tifffile.TiffFile(path) as tif:
                page = tif.pages[0]
                if "ModelPixelScaleTag" in page.tags and "ModelTiepointTag" in page.tags:
                    sx, sy = page.tags["ModelPixelScaleTag"].value[:2]
                    col, row, _, x, y = page.tags["ModelTiepointTag"].value[:5]
                    west, north = x - col * sx, y + row * sy
                    if (tif.geotiff_metadata or {}).get("GTRasterTypeGeoKey") == 2:   # PixelIsPoint
                        west, north = west - sx / 2, north + sy / 2
                    return (west, north - page.imagelength * sy, west + page.imagewidth * sx, north)
        except (OSError, ValueError, KeyError, IndexError):
            pass
    lon0, lat0, lon1, lat1 = map(float, bbox)
    h, w = shape[:2]
    px = max((lon1 - lon0) / w, (lat1 - lat0) / h)
    cx, cy = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    return (cx - px * w / 2, cy - px * h / 2, cx + px * w / 2, cy + px * h / 2)


class DemGrid:
    """Bilinear sampler over the cached 4326 grid. Row 0 is the north edge; pixel centres."""

    def __init__(self, array, bbox, *, fill_nodata=True):
        self.a = np.asarray(array, dtype=np.float32).copy()
        self.lon0, self.lat0, self.lon1, self.lat1 = bbox
        self.h, self.w = self.a.shape
        bad = ~np.isfinite(self.a) | (self.a < -100) | (self.a > 9000)
        if bad.all():
            raise ValueError("DEM contains no valid elevations")
        if bad.any():
            self.a[bad] = np.nanmedian(self.a[~bad]) if fill_nodata else np.nan

    def sample(self, lat, lon, *, outside=None):
        lat = np.asarray(lat, dtype=np.float64)
        lon = np.asarray(lon, dtype=np.float64)
        fx = (lon - self.lon0) / (self.lon1 - self.lon0) * self.w - 0.5
        fy = (self.lat1 - lat) / (self.lat1 - self.lat0) * self.h - 0.5
        fx = np.clip(fx, 0, self.w - 1.000001)
        fy = np.clip(fy, 0, self.h - 1.000001)
        ix = np.floor(fx).astype(int); iy = np.floor(fy).astype(int)
        tx = fx - ix; ty = fy - iy
        a = self.a
        sampled = ((a[iy, ix] * (1 - tx) + a[iy, ix + 1] * tx) * (1 - ty)
                + (a[iy + 1, ix] * (1 - tx) + a[iy + 1, ix + 1] * tx) * ty)
        if outside is not None:
            sampled = np.where((lon < self.lon0) | (lon > self.lon1) | (lat < self.lat0) | (lat > self.lat1),
                               outside, sampled)
        return sampled


class Dem(DemGrid):
    def __init__(self, zone_id, *, paths=None):
        """The zone's cached DEM (fetched on demand), or explicit (tif, meta) paths."""
        tif, meta = dem_paths(zone_id) if paths is None else paths
        if paths is None:
            with cache_lock(tif):
                request = _dem_request(zone_id, _recorded_res(meta))
                pair = _cached_dem(tif, meta, request)
                if pair is None:
                    _fetch_dem(zone_id, tif, meta, request, False)
                    pair = _cached_dem(tif, meta, request)
                if pair is None:
                    raise ValueError(f"{zone_id}: invalid generated DEM")
                metadata, array = pair
        else:
            metadata = json.loads(Path(meta).read_text())
            array = tifffile.imread(tif)
        self.source = metadata.get("source", "USGS 3DEP (public domain)")
        bbox = metadata["bbox"]
        if "request" not in metadata and "exportImage" in self.source:
            bbox = export_bbox(bbox, array.shape, tif)
        super().__init__(array, bbox)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--res", type=float, default=2.0, help="target pixel size in metres")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    fetch(a.zone, a.res, a.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
