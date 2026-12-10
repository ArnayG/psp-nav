"""Classified 256 m tiles in the zone frame, with centimetre XYZ and ASPRS class."""

import json
import math
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from downloads import atomic_path, cache_lock

CLASSES = (1, 2, 3, 4, 5, 6, 17)
TILE_M = 256
VERSION = 1
POINT = np.dtype([("xyz_cm", "<i4", (3,)), ("classification", "u1")])


def request_areas(bbox, mode, block_deg=0.05):
    west, south, east, north = bbox
    if not (-180 <= west < east <= 180 and -90 < south < north < 90):
        raise ValueError("expected a finite WGS84 footprint bbox")
    if mode == "exact":
        return [tuple(bbox)]
    if mode != "aligned_blocks" or not 0 < block_deg <= 180:
        raise ValueError("expected aligned_blocks with a cell size in (0, 180]")
    step = Decimal(str(block_deg))
    w, s, e, n = (Decimal(str(v)) / step for v in bbox)
    x0 = int(w.to_integral_value(rounding=ROUND_FLOOR))
    x1 = int(e.to_integral_value(rounding=ROUND_CEILING))
    y0 = int(s.to_integral_value(rounding=ROUND_FLOOR))
    y1 = int(n.to_integral_value(rounding=ROUND_CEILING))
    return [(max(-180., float(x * step)), max(-90., float(y * step)),
             min(180., float((x + 1) * step)), min(90., float((y + 1) * step)))
            for y in range(y0, y1) for x in range(x0, x1)]


def _tile_keys(bounds):
    w, s, e, n = (math.floor(v / TILE_M) for v in bounds)
    return ((x, z) for z in range(s, n + 1) for x in range(w, e + 1))


def _filename(x, z):
    return f"{x}_{z}.npz"


def write_tiles(root, batches, proj, y_ref, metadata):
    """Spool each batch to disk by tile, then compress and publish a complete index."""
    root = Path(root)
    index = root / "index.json"
    with cache_lock(index), TemporaryDirectory(dir=root, prefix=".points-") as scratch:
        scratch = Path(scratch)
        generation = scratch.name.removeprefix(".")
        count = 0
        density_count = 0
        classes = np.zeros(256, np.int64)
        w, s, e, n = metadata["bbox"]
        for lat, lon, elev, cls in batches:
            cls = np.where(cls == 0, 1, cls)
            keep = np.isin(cls, CLASSES) & np.isfinite(elev) & np.isfinite(lat) & np.isfinite(lon)
            lat, lon, elev, cls = lat[keep], lon[keep], elev[keep], cls[keep]
            x, z = proj.fwd(lat, lon)
            packed = np.empty(len(cls), dtype=POINT)
            packed["xyz_cm"] = np.rint(np.column_stack((x, elev - y_ref, z)) * 100)
            packed["classification"] = cls
            cell = packed["xyz_cm"][:, (0, 2)] // (TILE_M * 100)
            order = np.lexsort((cell[:, 1], cell[:, 0]))
            cell, packed = cell[order], packed[order]
            groups = np.split(np.arange(len(cell)), np.flatnonzero(np.any(np.diff(cell, axis=0), axis=1)) + 1)
            for group in groups:
                if len(group):
                    tx, tz = cell[group[0]]
                    with (scratch / f"{tx}_{tz}.raw").open("ab") as stream:
                        packed[group].tofile(stream)
            classes += np.bincount(cls, minlength=256)
            count += len(cls)
            density_count += int(np.count_nonzero((w <= lon) & (lon < e) & (s <= lat) & (lat < n)))
        if density_count == 0:
            raise ValueError("No classified lidar returns inside the zone")
        tiles = []
        for raw in sorted(scratch.glob("*.raw")):
            packed = np.fromfile(raw, dtype=POINT)
            tile = raw.with_suffix(".npz")
            np.savez_compressed(tile, xyz_cm=packed["xyz_cm"], classification=packed["classification"])
            raw.unlink()
            tiles.append(tile.name)
        area = (e - w) * proj.kx * (n - s) * proj.kz
        result = {**metadata, "version": VERSION, "origin": [proj.lat0, proj.lon0], "y_ref_m": y_ref,
                  "tile_m": TILE_M, "points": count, "zone_points": density_count,
                  "points_per_m2": density_count / area, "classes": {str(c): int(classes[c]) for c in CLASSES},
                  "tile_dir": generation, "tiles": tiles}
        scratch.rename(root / generation)
        with atomic_path(index) as pending:
            pending.write_text(json.dumps(result, indent=2) + "\n")
        return result


class PointTiles:
    def __init__(self, root):
        self.root = Path(root)
        self.meta = json.loads((self.root / "index.json").read_text())
        if self.meta["version"] != VERSION or self.meta["tile_m"] != TILE_M:
            raise ValueError("Unsupported classified point cache version")
        self.tiles = set(self.meta["tiles"])
        self._load = lru_cache(maxsize=12)(self._read)

    def _read(self, name):
        with np.load(self.root / self.meta["tile_dir"] / name) as tile:
            return tile["xyz_cm"] * 0.01, tile["classification"]

    def query(self, bounds):
        w, s, e, n = bounds
        parts = []
        for x, z in _tile_keys(bounds):
            name = _filename(x, z)
            if name not in self.tiles:
                continue
            xyz, cls = self._load(name)
            take = (w <= xyz[:, 0]) & (xyz[:, 0] <= e) & (s <= xyz[:, 2]) & (xyz[:, 2] <= n)
            parts.append((xyz[take], cls[take]))
        if not parts:
            return np.empty((0, 3)), np.empty(0, np.uint8)
        return tuple(np.concatenate(parts_i) for parts_i in zip(*parts))
