"""Build standalone LiDAR building caches without writing packaged zone assets."""

import argparse
import json
from pathlib import Path

import fetch_dem
import fetch_lidar
import naip
import osm_common
from downloads import atomic_path, cache_lock
import zone_osm
from zone_common import Proj

from . import CACHE
from .buildings import build_zone_cache
from .points import PointTiles, request_areas


def _config(args, parser):
    config = osm_common.load_config(private=False if args.public_only else None)
    zones = config["zones"]
    source = args.source_zone or args.zone
    if source not in zones:
        parser.error(f"unknown source zone {source!r}")
    cfg = zones.get(args.zone, zones[source])
    if any(cfg.get(key) != zones[source].get(key) for key in ("origin", "bbox", "polygon")):
        parser.error("source zone must share the target origin, bounds and polygon")
    return cfg, source


def _auxiliary(zone, source, cfg, args, parser):
    bbox = cfg["bbox"]
    point_mode = args.area_mode or (cfg.get("lidar_method") or {}).get("area_mode", "exact")
    block_size = args.block_deg or (cfg.get("lidar_method") or {}).get("block_deg", 0.05)
    areas = request_areas(bbox, point_mode, block_size)
    request_bbox = [min(a[0] for a in areas), min(a[1] for a in areas),
                    max(a[2] for a in areas), max(a[3] for a in areas)]
    aligned = point_mode == "aligned_blocks"
    aux_id = f"{source}_lidarmethod_blocks_{str(block_size).replace('.', '_')}" if aligned else source
    tif, meta = map(Path, fetch_dem.dem_paths(source))
    if cfg.get("dem_source") == "tiles":
        # Private places: whole 1x1 degree 3DEP tiles cropped locally (the same terrain build_zone uses).
        dem = fetch_dem.Dem(source)
        tif = meta = None
    elif aligned and not (tif.is_file() and meta.is_file()):
        tif, meta = map(Path, fetch_dem.dem_paths(aux_id))
        if args.fetch and not (tif.is_file() and meta.is_file()):
            with cache_lock(tif):
                raster = fetch_dem.fetch_export(request_bbox, 1., output=tif)
                registered_bbox = fetch_dem.export_bbox(request_bbox, raster.shape, tif)
                with atomic_path(meta) as pending:
                    pending.write_text(json.dumps({"bbox": registered_bbox, "source": "USGS 3DEP"}))
    elif args.fetch and not (tif.is_file() and meta.is_file()):
        fetch_dem.fetch(source, res_m=1.)
    if tif is not None:
        if not (tif.is_file() and meta.is_file()):
            parser.error(f"no cached DEM for {source!r}; use --fetch to acquire inputs")
        dem = fetch_dem.Dem(source, paths=(tif, meta))

    points_path = CACHE / zone / "points"
    if args.fetch:
        proj = Proj(*cfg["origin"])
        fetch_lidar.build_points(zone, bbox, proj, float(dem.sample(*cfg["origin"])),
                                 root=points_path, area_mode=point_mode, block_deg=block_size, depth=args.depth,
                                 offline=args.cached_ept)
    if not (points_path / "index.json").is_file():
        parser.error(f"no classified point cache for {zone!r}; use --fetch")
    tiles = PointTiles(points_path)
    if args.area_mode and tiles.meta.get("area_mode") != point_mode:
        parser.error("cached point area mode differs from the requested mode; use --fetch")
    if tiles.meta.get("partial"):
        print("Using the partial local EPT calibration cache.")
    print(f"{tiles.meta['zone_points']:,} points ({tiles.meta['points_per_m2']:.2f} pts/m² in zone)")

    if cfg.get("osm_source") == "region":
        path = Path(zone_osm.pbf_cache(source))
        if path.is_file():
            osm = osm_common.load_osm(path, bbox=bbox)
            _, features, _, _ = zone_osm.from_osm(osm, bbox)
        elif args.fetch:
            _, features, _, _ = zone_osm.load_pbf(source, bbox, osm_common.fetch_region(cfg["region"]))
        else:
            parser.error(f"no cached OSM for {source!r}; use --fetch")
    else:
        if Path(zone_osm.json_cache(source)).is_file():
            _, features, _ = zone_osm.load(source, bbox)
        elif args.fetch or Path(zone_osm.json_cache(aux_id)).is_file():
            _, features, _ = zone_osm.load(aux_id, request_bbox)
        else:
            parser.error(f"no cached OSM for {source!r}; use --fetch")

    mosaic = None
    for ident in dict.fromkeys((zone, source, aux_id)):
        try:
            mosaic = naip.fetch(ident, request_bbox, offline=True)
            break
        except FileNotFoundError:
            continue
    if mosaic is None and args.fetch and not args.cached_ept:
        try:
            mosaic = naip.fetch(zone, cfg["bbox"])
        except RuntimeError as error:
            print(f"NAIP download failed: {error}")
    if mosaic is None:
        print("NAIP is unavailable in the cache. Using the default roof RGB.")
    return features, dem, tiles, mosaic


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build = sub.add_parser("buildings", help="fit a building cache for a configured zone")
    build.add_argument("--zone", required=True)
    build.add_argument("--source-zone", help="reuse inputs from another zone with the same frame")
    build.add_argument("--public-only", action="store_true")
    build.add_argument("--hero", action="append", default=[], metavar="OSM_ID",
                       help="give a way or relation (e.g. w123) the hero triangle budget")
    build.add_argument("--fetch", action="store_true")
    build.add_argument("--cached-ept", action="store_true", help="with --fetch, require existing EPT responses")
    build.add_argument("--area-mode", choices=("exact", "aligned_blocks"))
    build.add_argument("--block-deg", type=float)
    build.add_argument("--depth", type=int, help="cap EPT octree depth")
    build.add_argument("--jobs", type=int, help="fitting processes (default: cores - 2, at most 12)")
    build.add_argument("--skip-surfaces", action="store_true",
                       help="do not rewrite the DSM/DTM rasters used by trees_source: lidar_crowns")
    validate = sub.add_parser("validate", help="compare a Stanford LiDAR cache to the OCM meshes")
    validate.add_argument("--zone", default="stanford_lidar")
    validate.add_argument("--out", type=Path, default=Path(".orchestrator/ref/lidar-method"))
    validate.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    if not osm_common.valid_asset_id(args.zone):
        parser.error("invalid zone id")
    if args.action == "validate":
        from .validate import run_validation
        root = CACHE / args.zone
        if not (root / "manifest.json").is_file():
            parser.error(f"no building cache for {args.zone!r}")
        with cache_lock(root / "manifest.json"):
            run_validation(root, args.out, jobs=args.jobs)
    else:
        cfg, source = _config(args, parser)
        if args.hero:
            method = dict(cfg.get("lidar_method") or {})
            method["hero_buildings"] = [*(method.get("hero_buildings") or ()), *args.hero]
            cfg = {**cfg, "lidar_method": method}
        features, dem, tiles, mosaic = _auxiliary(args.zone, source, cfg, args, parser)
        if not args.skip_surfaces:
            from .surface import write_surfaces
            write_surfaces(args.zone, cfg, tiles)
        build_zone_cache(CACHE / args.zone, cfg, features, dem, tiles, mosaic, jobs=args.jobs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
