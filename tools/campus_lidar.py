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


DEBUG = False
# LiDAR canopy trees: one tree per crown peak at least this tall, no two closer than the spacing (5 m let a
# single broad crown or a shrub bed become a cluster of trees, which far LOD then merges into a forest blob).
CANOPY_MIN_M = 5.0
CANOPY_SPACING_M = 8.0


class HeightSurface:
    def __init__(self, normalized, bbox, source):
        self.values, self.bbox, self.source = normalized, bbox, source
        self.tree_free = []          # [[lat, lon], ...] rings (campus yaml `tree_free`) where no canopy tree stands
        self.canopy_min_m, self.canopy_spacing_m = CANOPY_MIN_M, CANOPY_SPACING_M   # campus yaml `lidar_canopy`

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
        self.min_m = float(getattr(surface, "canopy_min_m", CANOPY_MIN_M))
        self.spacing_m = float(getattr(surface, "canopy_spacing_m", CANOPY_SPACING_M))
        rings = [[proj.fwd(lat, lon) for lat, lon in ring] for ring in getattr(surface, "tree_free", None) or []]
        self.tree_free = shapely.union_all([shapely.Polygon(r) for r in rings if len(r) >= 3]) if rings else None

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

    def samples(self, footprint, inset=0.8):
        """(x, z, height above ground) of the raster cells inside the footprint (inset from the walls)."""
        inner = footprint.buffer(-inset)
        if inner.is_empty:
            inner = footprint
        w, s, e, n = inner.bounds
        i, j = self.x.searchsorted([w, e])
        k, l = self.z.searchsorted([s, n])
        if i >= j or k >= l:
            return None
        X, Z = np.meshgrid(self.x[i:j], self.z[k:l])
        inside = shapely.contains_xy(inner, X, Z)
        H = self.values[k:l, i:j][inside]
        X, Z = X[inside], Z[inside]
        ok = np.isfinite(H)
        return X[ok], Z[ok], H[ok], int(inside.sum())

    def roof(self, footprint):
        """Height and roof fit of a building from the surface model, or None when the data does not cover it:
        {height, shape: flat|gabled|hipped, roof_height, pitch_deg}. Gable and hip are fitted as a plane rising
        from the eaves toward the ridge (the long axis) or toward the middle, and kept only when they explain
        the heights much better than a flat roof and give a building-like pitch (9-55 degrees)."""
        got = self.samples(footprint)
        if got is None:
            return None
        x, z, h, n = got
        above = h >= 1.5
        if above.sum() < 6 or above.sum() < 0.55 * max(n, 1):
            return None
        x, z, h = x[above], z[above], h[above]
        top = float(np.percentile(h, 78))
        if len(h) < 24 or footprint.area < 40:
            return {"height": top, "shape": "flat", "roof_height": None, "pitch_deg": 0.0}
        if footprint.geom_type != "Polygon":       # multipolygons: one roof plane fit is meaningless
            return {"height": top, "shape": "flat", "roof_height": None, "pitch_deg": 0.0}
        from campus_buildings import axes
        axis, cross = axes(footprint)
        ring = np.asarray(footprint.exterior.coords)
        u = np.column_stack([x, z]) @ cross
        lo, hi = (ring @ cross).min(), (ring @ cross).max()
        half = (hi - lo) / 2
        t_gable = np.clip(half - np.abs(u - (lo + hi) / 2), 0, None)
        t_hip = shapely.distance(footprint.boundary, shapely.points(np.column_stack([x, z])))
        t_hip = np.minimum(t_hip, half)

        def fit(t):
            A = np.column_stack([np.ones_like(t), t])
            keep = np.ones(len(t), bool)
            for _ in range(2):              # drop chimneys, plant and overhanging trees, then refit
                coef, *_ = np.linalg.lstsq(A[keep], h[keep], rcond=None)
                res = h - A @ coef
                keep = np.abs(res) < max(1.0, 2.5 * np.median(np.abs(res[keep])))
            return coef, float(np.median(np.abs(res[keep]))), keep.mean()

        base = float(np.median(np.abs(h - np.median(h))))
        best = None
        for shape, t in (("gabled", t_gable), ("hipped", t_hip)):
            (eave, k), mad, kept = fit(t)
            run = float(t.max()) if len(t) else 0.0
            rise = k * run
            pitch = math.degrees(math.atan(max(k, 0)))
            if DEBUG:
                print(f"  {shape}: eave {eave:.1f} rise {rise:.1f} pitch {pitch:.0f} mad {mad:.2f} flat {base:.2f} kept {kept:.2f}")
            if k <= 0 or rise < 1.5 or not 9 <= pitch <= 55 or kept < 0.6 or mad > 0.75 * base:
                continue
            if best is None or mad < best[1]:
                best = (shape, mad, eave, rise, pitch)
        if best is None:
            return {"height": top, "shape": "flat", "roof_height": None, "pitch_deg": 0.0}
        shape, _, eave, rise, pitch = best
        return {"height": float(eave + rise), "shape": shape, "roof_height": float(rise), "pitch_deg": pitch}

    def canopy(self, building_union, excluded, mapped_trees, radius):
        h, w = self.values.shape
        if min(h, w) < 3:
            return []
        a = np.nan_to_num(self.values, nan=-np.inf)
        core = a[1:-1, 1:-1]
        peak = (core >= self.min_m) & (core <= 45)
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
        if self.tree_free is not None:
            keep &= ~shapely.intersects_xy(self.tree_free, x, z)
        occupied = {}
        result = []

        def cell(x_, z_):
            return math.floor(x_ / self.spacing_m), math.floor(z_ / self.spacing_m)

        for x_, z_ in mapped_trees:
            occupied.setdefault(cell(x_, z_), []).append((x_, z_))
        for i in np.argsort(-core[iy, ix], kind="stable"):
            if not keep[i]:
                continue
            x_, z_ = float(x[i]), float(z[i])
            cx, cz = cell(x_, z_)
            if any((x_ - a_) ** 2 + (z_ - b_) ** 2 < self.spacing_m ** 2
                   for dx in (-1, 0, 1) for dz in (-1, 0, 1)
                   for a_, b_ in occupied.get((cx + dx, cz + dz), ())):
                continue
            occupied.setdefault((cx, cz), []).append((x_, z_))
            result.append((x_, z_, float(core[iy[i], ix[i]])))
        return result
