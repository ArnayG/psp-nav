"""Cached public elevation for university zones."""
import math
import os

import numpy as np
import requests
import tifffile

from downloads import download_file
from fetch_dem import DemGrid, UA, export_bbox, fetch_export, validate_geotiff

GLO30 = "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com"
COPERNICUS_SOURCE = "Copernicus DEM GLO-30 (modified)"
ALLOW_FLAT = "PN_ALLOW_FLAT_TERRAIN"      # "1": an offline US build may fall back to flat (test fixtures)
DEM_ERRORS = (requests.RequestException, OSError, ValueError, RuntimeError, KeyError)


class FlatDem:
    source = "flat terrain"

    def __init__(self, *, download_failed=False):
        self.download_failed = download_failed

    def sample(self, lat, lon):
        return np.zeros_like(lat, dtype=float)


def tile_name(lat, lon):
    ns = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}"
    ew = f"{'E' if lon >= 0 else 'W'}{abs(lon):03d}"
    return f"Copernicus_DSM_COG_10_{ns}_00_{ew}_00_DEM"


def fetch_tile(cache, name):
    path = cache / f"{name}.tif"
    if not path.is_file():
        download_file(f"{GLO30}/{name}/{name}.tif", path, headers=UA, timeout=(10, 45), validate=validate_geotiff)
    return path


def read_tile(path, bbox):
    """Read a COG and retain only the window needed for bilinear interpolation."""
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        dx, dy, _ = page.tags["ModelPixelScaleTag"].value
        col, row, _, x, y, _ = page.tags["ModelTiepointTag"].value[:6]
        west, north = x - col * dx, y + row * dy
        if (tif.geotiff_metadata or {}).get("GTRasterTypeGeoKey") == 2:  # PixelIsPoint
            west, north = west - dx / 2, north + dy / 2
        nodata = page.tags.get("GDAL_NODATA")
        w, s, e, n = bbox
        c0 = min(page.imagewidth - 2, max(0, math.floor((w - west) / dx) - 1))
        c1 = max(c0 + 2, min(page.imagewidth, math.ceil((e - west) / dx) + 1))
        r0 = min(page.imagelength - 2, max(0, math.floor((north - n) / dy) - 1))
        r1 = max(r0 + 2, min(page.imagelength, math.ceil((north - s) / dy) + 1))
        a = page.asarray()[r0:r1, c0:c1].astype(np.float32)
    if nodata is not None:
        a[a == float(nodata.value)] = np.nan
    return DemGrid(a, (west + c0 * dx, north - r1 * dy, west + c1 * dx, north - r0 * dy))


class CopernicusDem:
    def __init__(self, tiles, missing, *, download_failed=False):
        self.tiles = tiles
        self.download_failed = download_failed
        self.source = COPERNICUS_SOURCE + ("; flat where unavailable" if missing else "")

    def sample(self, lat, lon):
        lat, lon = np.broadcast_arrays(lat, lon)
        iy, ix = np.floor(lat), np.floor(lon)
        out = np.zeros_like(lat, dtype=float)
        for (y, x), grid in self.tiles.items():
            mask = (iy == y) & (ix == x)
            out[mask] = grid.sample(lat[mask], lon[mask])
        return out


def load_dem(zone_id, bbox, country, cache, *, offline=False, existing=None, legacy_bbox=None):
    roots = [p for p in (cache, existing) if p is not None]

    def cached(name):
        return next((p / name for p in roots if (p / name).is_file()), None)

    if not offline:
        cache.mkdir(parents=True, exist_ok=True)
    if country == "US":
        # Include the request bounds in the key so changes to the radius use the right raster.
        from osm_common import _bbox_tag

        path = cache / f"3dep_{zone_id}_{_bbox_tag(bbox)}.tif"
        try:
            cached_path = cached(path.name)
            # exportImage serves square-degree pixels over a taller box than requested (fetch_dem.export_bbox)
            if cached_path:
                a = tifffile.imread(cached_path)
                grid = DemGrid(a, export_bbox(bbox, a.shape, cached_path))
            elif offline and legacy_bbox and (prior := cached(f"3dep_{zone_id}_{_bbox_tag(legacy_bbox)}.tif")):
                a = tifffile.imread(prior)
                grid = DemGrid(a, export_bbox(legacy_bbox, a.shape, prior))
            elif not offline:
                a = fetch_export(bbox, res_m=8, output=path)
                grid = DemGrid(a, export_bbox(bbox, a.shape, path))
            else:
                grid = None
            if grid is not None:
                grid.source = "USGS 3DEP (public domain)"
                if not cached_path and offline:
                    grid.source += "; edge elevations extended from the legacy cached extent"
                return grid
        except DEM_ERRORS as exc:
            print(f"{zone_id}: 3DEP unavailable ({exc})")

    dem = load_copernicus(zone_id, bbox, cache, roots, offline=offline)
    if country == "US" and offline and isinstance(dem, FlatDem) and os.environ.get(ALLOW_FLAT) != "1":
        # a new US campus built offline before its first online build would silently ship flat ground
        raise FileNotFoundError(f"{zone_id}: offline and no cached 3DEP or Copernicus elevation for {bbox}; "
                                "build it once without --offline (3DEP elevation) or it comes out flat")
    return dem


def load_copernicus(zone_id, bbox, cache, roots, *, offline=False):
    w, s, e, n = bbox
    tiles, missing = {}, False
    for lat in range(math.floor(s), math.floor(n) + 1):
        for lon in range(math.floor(w), math.floor(e) + 1):
            name = tile_name(lat, lon)
            matches = (root / f"{name}.tif" for root in roots)
            path = next((candidate for candidate in matches if candidate.is_file()), None)
            if offline and path is None:
                missing = True
                continue
            try:
                tiles[(lat, lon)] = read_tile(path or fetch_tile(cache, name), bbox)
            except DEM_ERRORS as exc:
                print(f"{zone_id}: {name} unavailable ({exc})")
                missing = True
    if not tiles:
        return FlatDem(download_failed=not offline)
    return CopernicusDem(tiles, missing, download_failed=missing and not offline)
