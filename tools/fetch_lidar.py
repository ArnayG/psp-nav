#!/usr/bin/env python3
"""USGS 3DEP LiDAR point clouds -> a campus surface (DSM) and bare-earth (DTM) raster pair.

Reads the public Entwine (EPT) copies of the 3DEP point clouds (s3://usgs-lidar-public, listed in
hobuinc/usgs-lidar boundaries/resources.geojson), fetching only the octree nodes inside the campus bbox, and
writes tools/cache/dem/<zone>_dsm.tif and <zone>_dtm.tif (+ .json metadata) in the layout
campus_lidar.HeightSurface.load expects. 3DEP data is public domain (credit "USGS 3DEP").

    tools/.venv/bin/python tools/fetch_lidar.py --only princeton,berkeley [--cell 1.0] [--depth 9]
"""
import argparse
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path

import numpy as np
import requests

from downloads import atomic_path

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "lidar"
DEM = TOOLS / "cache" / "dem"
RESOURCES = "https://raw.githubusercontent.com/hobuinc/usgs-lidar/master/boundaries/resources.geojson"
R = 6378137.0
NOISE = {7, 18}         # low / high noise
GROUND = {2}
UA = {"User-Agent": "psp-nav-pipeline/1.0 (campus lidar)"}


def merc(lat, lon):
    return R * np.radians(lon), R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def unmerc(x, y):
    return np.degrees(2 * np.arctan(np.exp(y / R)) - np.pi / 2), np.degrees(x / R)


def _get(session, url, path=None):
    if path is not None and path.is_file():
        return path.read_bytes()
    for attempt in range(4):
        try:
            r = session.get(url, timeout=60, headers=UA)
            if r.status_code == 200:
                if path is not None:
                    with atomic_path(path) as tmp:
                        tmp.write_bytes(r.content)
                return r.content
            if r.status_code == 404:
                return None
        except requests.RequestException:
            pass
    raise RuntimeError(f"could not fetch {url}")


def resources(bbox):
    """EPT resources intersecting the bbox, preferring near-complete coverage and recent surveys."""
    from shapely.geometry import Point, shape, box
    path = CACHE / "resources.geojson"
    if not path.is_file() and _get(requests.Session(), RESOURCES, path) is None:
        raise RuntimeError("3DEP EPT resource catalog was not found")
    w, s, e, n = bbox
    area = box(w, s, e, n)
    out = []
    for f in json.loads(path.read_text())["features"]:
        g = shape(f["geometry"])
        if g.intersects(area):
            cover = g.intersection(area).area / area.area
            year = max([int(t) for t in f["properties"]["name"].replace("-", "_").split("_") if t.isdigit() and len(t) == 4] or [0])
            out.append((cover >= 0.98, year, cover, f["properties"]))
    out.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
    return [p for *_, p in out]


def nodes(session, base, ept, bbox_m, depth, *, get=_get):
    """Octree node keys (D-X-Y-Z) intersecting the mercator bbox, down to `depth`."""
    x0, y0, _, x1, y1, _ = ept["bounds"]
    width = x1 - x0
    bx0, by0, bx1, by1 = bbox_m
    out = []

    def walk(hier_key):
        h = json.loads(get(session, f"{base}/ept-hierarchy/{hier_key}.json",
                            CACHE / "ept" / base.rsplit("/", 1)[-1] / "hier" / f"{hier_key}.json"))
        for key, count in h.items():
            d, x, y, z = map(int, key.split("-"))
            if d > depth:
                continue
            size = width / 2 ** d
            nx0, ny0 = x0 + x * size, y0 + y * size
            if nx0 > bx1 or nx0 + size < bx0 or ny0 > by1 or ny0 + size < by0:
                continue
            if count == -1:
                if key != hier_key:
                    walk(key)
            elif count > 0:
                out.append(key)

    walk("0-0-0-0")
    return sorted(set(out))


def read_node(session, base, key, *, get=_get):
    import laspy
    name = base.rsplit("/", 1)[-1]
    data = get(session, f"{base}/ept-data/{key}.laz", CACHE / "ept" / name / "data" / f"{key}.laz")
    if data is None:
        return None
    las = laspy.read(__import__("io").BytesIO(data))
    cls = np.asarray(las.classification)
    keep = ~np.isin(cls, list(NOISE))
    return (np.asarray(las.x)[keep], np.asarray(las.y)[keep], np.asarray(las.z)[keep], cls[keep],
            np.asarray(las.return_number)[keep])


def rasterize(pts, bbox, cell):
    """-> (dsm, dtm) float32 arrays, north row first, on a lon/lat grid of ~cell metres."""
    w, s, e, n = bbox
    lat0 = (s + n) / 2
    kx = 111320.0 * math.cos(math.radians(lat0))
    nx = int(math.ceil((e - w) * kx / cell))
    ny = int(math.ceil((n - s) * 110574.0 / cell))
    x, y, z, cls, ret = pts
    lat, lon = unmerc(x, y)
    i = np.floor((n - lat) / (n - s) * ny).astype(np.int64)
    j = np.floor((lon - w) / (e - w) * nx).astype(np.int64)
    ok = (i >= 0) & (i < ny) & (j >= 0) & (j < nx)
    i, j, z, cls = i[ok], j[ok], z[ok], cls[ok]
    flat = i * nx + j
    dsm = np.full(ny * nx, -np.inf, np.float32)
    np.maximum.at(dsm, flat, z.astype(np.float32))
    g = np.isin(cls, list(GROUND))
    dtm = np.full(ny * nx, np.inf, np.float32)
    np.minimum.at(dtm, flat[g], z[g].astype(np.float32))
    dsm[~np.isfinite(dsm)] = np.nan
    dtm[~np.isfinite(dtm)] = np.nan
    return dsm.reshape(ny, nx), fill(dtm.reshape(ny, nx))


def fill(a, passes=60):
    """Fill holes (under buildings) by repeated neighbour averaging from the edges inward."""
    a = a.copy()
    for _ in range(passes):
        hole = ~np.isfinite(a)
        if not hole.any():
            break
        p = np.pad(a, 1, constant_values=np.nan)
        stack = np.stack([p[1:-1, :-2], p[1:-1, 2:], p[:-2, 1:-1], p[2:, 1:-1]])
        with np.errstate(invalid="ignore"), __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore", RuntimeWarning)
            mean = np.nanmean(stack, axis=0)
        a[hole] = mean[hole]
    if not np.isfinite(a).all():           # far from any ground return: coarse fill
        a[~np.isfinite(a)] = np.nanmedian(a)
    return a


def write(path, arr, bbox, source):
    import tifffile
    path.parent.mkdir(parents=True, exist_ok=True)
    out = np.where(np.isfinite(arr), arr, -9999).astype(np.float32)
    tifffile.imwrite(path, out)
    path.with_suffix(".json").write_text(json.dumps({"bbox": list(bbox), "nodata": -9999, "source": "point_cloud",
                                                     "dataset": source}))


def build(zone_id, bbox, *, cell=1.0, depth=None, jobs=8, log=print):
    session = requests.Session()
    for res in resources(bbox):
        base = res["url"].rsplit("/", 1)[0]
        ept = json.loads(_get(session, res["url"], CACHE / "ept" / res["name"] / "ept.json"))
        bm = (*merc(bbox[1], bbox[0]), *merc(bbox[3], bbox[2]))
        d = depth
        if d is None:   # the octree level whose point spacing is about the raster cell (mercator metres)
            width = ept["bounds"][3] - ept["bounds"][0]
            spacing = 1.3 * cell / math.cos(math.radians((bbox[1] + bbox[3]) / 2))
            d = max(6, math.ceil(math.log2(width / (ept.get("span", 256) * spacing))))
        keys = nodes(session, base, ept, bm, d)
        depth_used = d
        log(f"{zone_id}: {res['name']}: {len(keys)} nodes to depth {depth_used}")
        if not keys:
            continue
        with ThreadPoolExecutor(jobs) as ex:
            parts = [p for p in ex.map(lambda k: read_node(session, base, k), keys) if p is not None]
        pts = tuple(np.concatenate([p[i] for p in parts]) for i in range(5))
        log(f"{zone_id}: {len(pts[0]):,} points")
        dsm, dtm = rasterize(pts, bbox, cell)
        cover = np.isfinite(dsm).mean()
        if cover < 0.6:
            log(f"{zone_id}: {res['name']} covers only {cover:.0%}; trying the next dataset")
            continue
        write(DEM / f"{zone_id}_dsm.tif", dsm, bbox, res["name"])
        write(DEM / f"{zone_id}_dtm.tif", dtm, bbox, res["name"])
        log(f"{zone_id}: wrote {dsm.shape[1]}x{dsm.shape[0]} DSM/DTM ({cover:.0%} cells with returns)")
        return res["name"]
    raise RuntimeError(f"{zone_id}: no 3DEP point cloud covers the campus")


def build_points(zone_id, bbox, proj, y_ref, *, root=None, area_mode="exact", block_deg=0.05,
                 depth=None, jobs=8, offline=False, log=print):
    """Keep classified returns from the full-resolution EPT hierarchy (or an explicit depth)."""
    from lidarmethod import CACHE as point_cache
    from lidarmethod.points import PointTiles, request_areas, write_tiles

    if jobs < 1 or (depth is not None and depth < 0):
        raise ValueError("EPT jobs must be positive and depth must be nonnegative")
    root = Path(root) if root is not None else point_cache / zone_id / "points"
    areas = request_areas(bbox, area_mode, block_deg)
    metadata = {"bbox": list(bbox), "areas": [list(a) for a in areas], "area_mode": area_mode, "depth": depth}
    if (root / "index.json").is_file():
        cached = PointTiles(root).meta
        if (all(cached.get(k) == v for k, v in metadata.items())
                and cached["origin"] == [proj.lat0, proj.lon0] and abs(cached["y_ref_m"] - y_ref) < 0.001):
            log(f"{zone_id}: {cached['zone_points']:,} cached points ({cached['points_per_m2']:.2f} pts/m²)")
            return cached

    def read(session, url, path):
        if offline and not path.is_file():
            raise FileNotFoundError(f"EPT response is not cached: {path.name}")
        return _get(session, url, path)

    if offline and not (CACHE / "resources.geojson").is_file():
        raise FileNotFoundError("EPT resource catalog is not cached")
    session = requests.Session()
    plan = {}
    sources = set()
    for area in areas:
        bm = (*merc(area[1], area[0]), *merc(area[3], area[2]))
        for res in resources(area):
            base = res["url"].rsplit("/", 1)[0]
            path = CACHE / "ept" / base.rsplit("/", 1)[-1] / "ept.json"
            raw = read(session, res["url"], path)
            if raw is None:
                continue
            ept = json.loads(raw)
            if str(ept.get("srs", {}).get("horizontal")) != "3857" or ept.get("dataType") != "laszip":
                continue
            keys = nodes(session, base, ept, bm, depth if depth is not None else math.inf, get=read)
            if keys:
                for key in keys:
                    plan.setdefault((base, key), []).append(area)
                sources.add(res["name"])
                break
        else:
            raise RuntimeError(f"{zone_id}: no supported 3DEP point cloud covers a requested cell")

    def batch(item):
        (base, key), cells = item
        p = read_node(session, base, key, get=read)
        if p is None:
            raise FileNotFoundError(f"EPT hierarchy references missing node {key}")
        x, y, elev, cls, _ = p
        lat, lon = unmerc(x, y)
        mask = np.zeros(len(x), bool)
        for w, s, e, n in cells:
            mask |= (w <= lon) & (lon < e) & (s <= lat) & (lat < n)
        # Aligned blocks only hide the area of interest from the server; keep the zone (+~70 m) on disk.
        w, s, e, n = keep
        mask &= (w <= lon) & (lon <= e) & (s <= lat) & (lat <= n)
        return lat[mask], lon[mask], elev[mask], cls[mask]

    pad = 0.0008
    keep = (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    log(f"{zone_id}: {len(plan)} EPT nodes for {len(areas)} request cells")
    metadata["datasets"] = sorted(sources)
    items = iter(plan.items())
    with ThreadPoolExecutor(jobs) as pool:
        def batches():
            while group := list(islice(items, jobs * 2)):
                yield from pool.map(batch, group)
        result = write_tiles(root, batches(), proj, y_ref, metadata)
    log(f"{zone_id}: {result['zone_points']:,} points ({result['points_per_m2']:.2f} pts/m² in zone)")
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", required=True, help="comma-separated university ids")
    ap.add_argument("--cell", type=float, default=1.0)
    ap.add_argument("--depth", type=int, default=None, help="octree depth (default: matched to --cell)")
    args = ap.parse_args(argv)
    import build_universities_zones as B
    import campus_config
    import osm_common as oc
    rows = {r["id"]: r for r in oc.load_config(B.UNIVERSITIES)["universities"]}
    pal = oc.load_config(private=False)["regions"]["paloalto"]
    for uid in args.only.split(","):
        row = campus_config.campus_row(rows[uid], B.CAMPUSES)
        _, zone, dem_bbox = B.university_configs(row, pal)
        build(f"u_{uid}", dem_bbox, cell=args.cell, depth=args.depth)
    return 0


if __name__ == "__main__":
    sys.exit(main())
