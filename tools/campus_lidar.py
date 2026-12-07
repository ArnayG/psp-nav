"""Building heights and canopy peaks from paired USGS 3DEP elevation rasters."""
import json
import math

import numpy as np
import shapely
import tifffile

from fetch_dem import DemGrid


def read_grid(path):
    meta = json.loads(path.with_suffix(".json").read_text())
    bbox = tuple(map(float, meta["bbox"]))
    pixels = tifffile.imread(path).astype(np.float32)
    if pixels.ndim != 2 or min(pixels.shape) < 2 or len(bbox) != 4 or not (bbox[0] < bbox[2] and bbox[1] < bbox[3]):
        raise ValueError(f"invalid 3DEP raster {path}")
    if "nodata" in meta:
        pixels[pixels == float(meta["nodata"])] = np.nan
    return pixels, bbox, meta


class HeightSurface:
    def __init__(self, normalized, bbox, source):
        self.values, self.bbox, self.source = normalized, bbox, source

    @classmethod
    def load(cls, cache, zone_id, terrain):
        surface = cache / f"{zone_id}_dsm.tif"
        if not surface.is_file():
            return None
        dsm, bbox, meta = read_grid(surface)
        dtm_file = cache / f"{zone_id}_dtm.tif"
        if dtm_file.is_file():
            bare, dtm_bounds, _ = read_grid(dtm_file)
            dtm = DemGrid(bare, dtm_bounds, fill_nodata=False)
        elif isinstance(terrain, DemGrid):
            dtm = terrain
        else:
            raise ValueError("a 3DEP bare-earth DTM is required alongside the DSM")

        w, s, e, n = bbox
        h, width = dsm.shape
        lon = w + (np.arange(width) + 0.5) * (e - w) / width
        lat = n - (np.arange(h) + 0.5) * (n - s) / h
        bare = dtm.sample(lat[:, None], lon[None, :], outside=np.nan)
        diff = dsm - bare
        diff[(dsm < -100) | (dsm > 9000) | (diff < -5) | (diff > 600)] = np.nan
        source = "3dep_point_cloud" if meta.get("source") == "point_cloud" else "3dep_dsm_dtm"
        return cls(diff, bbox, source)


class ProjectedSurface:
    def __init__(self, surface, proj):
        w, s, e, n = surface.bbox
        h, width = surface.values.shape
        self.x, _ = proj.fwd(n, w + (np.arange(width) + 0.5) * (e - w) / width)
        _, self.z = proj.fwd(n - (np.arange(h) + 0.5) * (n - s) / h, w)
        self.values, self.source = surface.values, surface.source

    def building(self, footprint):
        inner = footprint.buffer(-0.65)
        if inner.is_empty:
            inner = footprint
        w, s, e, n = inner.bounds
        i, j = self.x.searchsorted([w, e])
        k, l = self.z.searchsorted([s, n])
        local = self.values[k:l, i:j]
        values = local[shapely.contains_xy(inner, self.x[None, i:j], self.z[k:l, None])]
        valid = values[np.isfinite(values)]
        above = valid[valid >= 1.5]
        if len(above) < 3 or len(above) < 0.55 * len(values):
            return None
        return float(np.percentile(above, 78)), self.source

    def canopy(self, building_union, excluded, mapped_trees, radius):
        h, w = self.values.shape
        if min(h, w) < 3:
            return []
        a = np.nan_to_num(self.values, nan=-np.inf)
        core = a[1:-1, 1:-1]
        peak = (core >= 3.5) & (core <= 45)
        for i in range(3):
            for j in range(3):
                if (i, j) == (1, 1):
                    continue
                neighbor = a[i:i + h - 2, j:j + w - 2]
                peak &= core > neighbor if (i, j) < (1, 1) else core >= neighbor
        iy, ix = np.nonzero(peak)
        x, z = self.x[ix + 1], self.z[iy + 1]
        keep = ((x * x + z * z <= radius * radius)
                & ~shapely.intersects_xy(building_union.buffer(2), x, z)
                & ~shapely.intersects_xy(excluded, x, z))
        occupied = {}
        result = []

        def cell(x_, z_):
            return math.floor(x_ / 5), math.floor(z_ / 5)

        for x_, z_ in mapped_trees:
            occupied.setdefault(cell(x_, z_), []).append((x_, z_))
        for i in np.argsort(-core[iy, ix], kind="stable"):
            if not keep[i]:
                continue
            x_, z_ = float(x[i]), float(z[i])
            cx, cz = cell(x_, z_)
            if any((x_ - a_) ** 2 + (z_ - b_) ** 2 < 25
                   for dx in (-1, 0, 1) for dz in (-1, 0, 1)
                   for a_, b_ in occupied.get((cx + dx, cz + dz), ())):
                continue
            occupied.setdefault((cx, cz), []).append((x_, z_))
            result.append((x_, z_, float(core[iy[i], ix[i]])))
        return result
