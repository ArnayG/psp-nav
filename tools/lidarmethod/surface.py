"""DSM/DTM rasters from the classified point cache, for lidar crown trees (campus_lidar.HeightSurface).

Writes tools/cache/dem/<zone>_dsm.tif and _dtm.tif on the zone bbox's lon/lat grid, the same layout as
fetch_lidar.build, without fetching the point cloud a second time.
"""

import numpy as np

import fetch_lidar
from zone_common import Proj

GROUND = (2,)


def rasterize_tiles(tiles, cfg, cell=1.0):
    w, s, e, n = cfg["bbox"]
    proj = Proj(*cfg["origin"])
    y_ref = float(tiles.meta["y_ref_m"])
    nx = int(np.ceil((e - w) * proj.kx / cell))
    ny = int(np.ceil((n - s) * proj.kz / cell))
    dsm = np.full(ny * nx, -np.inf, np.float32)
    dtm = np.full(ny * nx, np.inf, np.float32)
    for name in sorted(tiles.tiles):
        xyz, cls = tiles._load(name)
        lat, lon = proj.inv(xyz[:, 0], xyz[:, 2])
        i = np.floor((n - lat) / (n - s) * ny).astype(np.int64)
        j = np.floor((lon - w) / (e - w) * nx).astype(np.int64)
        ok = (i >= 0) & (i < ny) & (j >= 0) & (j < nx) & (cls != 7) & (cls != 18)
        flat = i[ok] * nx + j[ok]
        z = (xyz[ok, 1] + y_ref).astype(np.float32)
        np.maximum.at(dsm, flat, z)
        g = np.isin(cls[ok], GROUND)
        np.minimum.at(dtm, flat[g], z[g])
    dsm[~np.isfinite(dsm)] = np.nan
    dtm[~np.isfinite(dtm)] = np.nan
    return dsm.reshape(ny, nx), fetch_lidar.fill(dtm.reshape(ny, nx))


def write_surfaces(zone, cfg, tiles, cell=1.0, log=print):
    dsm, dtm = rasterize_tiles(tiles, cfg, cell)
    dataset = ", ".join(tiles.meta.get("datasets") or [tiles.meta.get("dataset", "3DEP")])
    fetch_lidar.write(fetch_lidar.DEM / f"{zone}_dsm.tif", dsm, cfg["bbox"], dataset)
    fetch_lidar.write(fetch_lidar.DEM / f"{zone}_dtm.tif", dtm, cfg["bbox"], dataset)
    log(f"{zone}: wrote {dsm.shape[1]}x{dsm.shape[0]} DSM/DTM ({np.isfinite(dsm).mean():.0%} cells with returns)")
