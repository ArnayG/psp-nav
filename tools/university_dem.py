"""Cached public elevation for university zones."""
import math

import numpy as np
import requests
import tifffile

from fetch_dem import DemGrid, UA, fetch_export

GLO30 = "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com"
COPERNICUS_SOURCE = "Copernicus DEM GLO-30 (modified)"
DEM_ERRORS = (requests.RequestException, OSError, ValueError, RuntimeError, KeyError)


class FlatDem:
    source = "flat terrain"

    def sample(self, lat, lon):
        return np.zeros_like(lat, dtype=float)


def tile_name(lat, lon):
    ns = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}"
    ew = f"{'E' if lon >= 0 else 'W'}{abs(lon):03d}"
    return f"Copernicus_DSM_COG_10_{ns}_00_{ew}_00_DEM"


def fetch_tile(cache, name):
    path = cache / f"{name}.tif"
    if path.is_file():
        return path
    tmp = path.with_suffix(".part")
    try:
        with requests.get(f"{GLO30}/{name}/{name}.tif", headers=UA, stream=True, timeout=(10, 45)) as response:
            response.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in response.iter_content(1 << 20):
                    f.write(chunk)
        with tifffile.TiffFile(tmp) as tif:
            if not tif.geotiff_metadata:
                raise ValueError(f"{name} did not contain GeoTIFF coordinates")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def read_tile(path, bbox):
    """Read a COG and retain only the window needed for bilinear interpolation."""
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        dx, dy, _ = page.tags["ModelPixelScaleTag"].value
        col, row, _, x, y, _ = page.tags["ModelTiepointTag"].value[:6]
        west, north = x - col * dx, y + row * dy
        if tif.geotiff_metadata.get("GTRasterTypeGeoKey") == 2:  # PixelIsPoint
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
    def __init__(self, tiles, missing):
        self.tiles = tiles
        self.source = COPERNICUS_SOURCE + ("; flat where unavailable" if missing else "")

    def sample(self, lat, lon):
        lat, lon = np.asarray(lat), np.asarray(lon)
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
            if cached_path:
                grid = DemGrid(tifffile.imread(cached_path), bbox)
            elif offline and legacy_bbox and (prior := cached(f"3dep_{zone_id}_{_bbox_tag(legacy_bbox)}.tif")):
                grid = DemGrid(tifffile.imread(prior), legacy_bbox)
            elif not offline:
                a = fetch_export(bbox, res_m=8, timeout=(10, 45))
                grid = DemGrid(a, bbox)
                tmp = path.with_suffix(".part")
                try:
                    tifffile.imwrite(tmp, a)
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                grid = None
            if grid is not None:
                grid.source = "USGS 3DEP (public domain)"
                if not cached_path and offline:
                    grid.source += "; edge elevations extended from the legacy cached extent"
                return grid
        except DEM_ERRORS as exc:
            print(f"{zone_id}: 3DEP unavailable ({exc})")

    w, s, e, n = bbox
    tiles, missing = {}, False
    for lat in range(math.floor(s), math.floor(n) + 1):
        for lon in range(math.floor(w), math.floor(e) + 1):
            name = tile_name(lat, lon)
            path = cached(f"{name}.tif")
            if offline and path is None:
                missing = True
                continue
            try:
                tiles[(lat, lon)] = read_tile(path or fetch_tile(cache, name), bbox)
            except DEM_ERRORS as exc:
                print(f"{zone_id}: {name} unavailable ({exc})")
                missing = True
    return CopernicusDem(tiles, missing) if tiles else FlatDem()
