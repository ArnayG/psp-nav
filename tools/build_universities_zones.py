#!/usr/bin/env python3
"""Build public university map regions and detailed campus zones from universities.yaml."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
import fcntl
import hashlib
import json
import math
import multiprocessing
import os
import tempfile
import time
from pathlib import Path

import osm_common as oc
import overpass
import campus_config
from build_workers import DEFAULT_JOBS, positive_jobs, worker_limit
from downloads import DownloadError, cache_lock
from pack import university_ready, write_json

DEFAULT_RADIUS_M = 1000
REGION_HALF_WIDTH_M = 2000
PAK_BUDGET = 30_000_000  # combined tiles.pak + chunks.pak per campus
OVERPASS_INTERVAL = 15.0
UNIVERSITIES = oc.TOOLS / "universities.yaml"
CAMPUSES = oc.TOOLS / "campuses"
# Bump when the builder's output changes for unchanged inputs (geometry, colours, pack layout), so the next
# normal run rebuilds every published campus once. The config inputs themselves are fingerprinted.
BUILDER_VERSION = 2   # 2: served DEM extent and nav.bin generation (review 5)
FINGERPRINT = "build_fingerprint.json"


def overpass_cache_key(region_id, query):
    return f"{region_id}_{hashlib.sha256(query.encode()).hexdigest()[:16]}.osm"


class OverpassCache:
    def __init__(self, path, offline=False, existing=None, request_clock=None):
        self.path = path
        self.offline = offline
        self.existing = existing
        self.last_request = None
        self.request_clock = request_clock

    def before_request(self):
        if self.request_clock is not None:
            # Share the request start interval across campus processes, including retries.
            with self.request_clock.get_lock():
                self.last_request = self.request_clock.value or None
                self._wait_for_interval()
                self.request_clock.value = self.last_request
            return
        self._wait_for_interval()

    def _wait_for_interval(self):
        if self.last_request is not None:
            time.sleep(max(0, OVERPASS_INTERVAL - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()

    def load(self, region_id, bbox):
        query = oc.overpass_query(bbox, campus=True)

        path = self.path / overpass_cache_key(region_id, query)
        roots = [p for p in (self.path, self.existing / "overpass" if self.existing else None) if p is not None]
        for key in [path.name, *([overpass_cache_key(region_id, oc.overpass_query(bbox))] if self.offline else [])]:
            for root in roots:
                cached = root / key
                if cached.is_file():
                    return oc.load_osm(cached, bbox=bbox)
        # no cached Overpass response: the campus's Geofabrik state extract, clipped locally (geofabrik.py)
        try:
            import geofabrik
            return oc.load_osm(geofabrik.campus_extract(region_id, bbox, query, offline=self.offline), bbox=bbox)
        except (FileNotFoundError, ValueError, DownloadError) as exc:     # offline / outside the US / fetch
            pbf_error = exc
        if self.offline or not overpass.live_allowed():
            raise FileNotFoundError(f"No cached Overpass response for {region_id} matching {bbox}, and no local "
                                    f"Geofabrik extract ({pbf_error}); live Overpass is off "
                                    f"({overpass.LIVE_FLAG}=1 enables it)")
        print(f"!!! LIVE OVERPASS for {region_id}: {overpass.LIVE_FLAG}=1 is set", flush=True)
        with cache_lock(path):
            if not path.is_file():
                oc._download_overpass(query, path, bbox=bbox,
                                      query_for_bbox=lambda bounds: oc.overpass_query(bounds, campus=True),
                                      before_request=self.before_request)
            return oc.load_osm(path, bbox=bbox)


def university_configs(row, paloalto):
    from zone_common import Proj

    lat, lon = campus_config.coordinates(row.get("centre", (row["lat"], row["lon"])))
    country = row.get("country", "US")
    radius = float(row.get("radius_m", DEFAULT_RADIUS_M))
    if not 0 < radius <= REGION_HALF_WIDTH_M:
        raise ValueError(f"radius_m must be between 0 and {REGION_HALF_WIDTH_M} m")
    projection = Proj(lat, lon)

    def bbox(half_width):
        return [lon - half_width / projection.kx, lat - half_width / projection.kz,
                lon + half_width / projection.kx, lat + half_width / projection.kz]

    region = {k: paloalto[k] for k in ("data_zooms", "min_view_zoom", "max_view_zoom")}
    region.update(name=row["name"], bbox=bbox(REGION_HALF_WIDTH_M))
    if not (-180 < region["bbox"][0] < region["bbox"][2] < 180
            and -85.05 < region["bbox"][1] < region["bbox"][3] < 85.05):
        raise ValueError("Campus bounds are outside the supported tile grid")
    polygon = []
    for i in range(32):
        angle = 2 * math.pi * i / 32
        polygon.append([float(v) for v in projection.inv(radius * math.cos(angle), radius * math.sin(angle))])
    if country in ("IN", "CN") or abs(lat) < 25:
        atmosphere = dict(sky_rgb=[160, 194, 222], fog_rgb=[211, 218, 222], fog_start=85, fog_end=195)
    elif abs(lat) >= 50:
        atmosphere = dict(sky_rgb=[147, 185, 224], fog_rgb=[204, 217, 230], fog_start=105, fog_end=220)
    else:
        atmosphere = dict(sky_rgb=[140, 196, 242], fog_rgb=[206, 224, 240], fog_start=110, fog_end=220)
    caps = campus_config.budgets(row, PAK_BUDGET)
    campus_config.keep_facade_keys(row)          # validate the references before a build starts
    campus_config.passage_heights(row)
    zone = dict(name=row["name"], where=row["where"], category="university", region=f"u_{row['id']}",
                origin=[lat, lon], bbox=bbox(radius), polygon=polygon, chunk_size=128, radius_m=radius,
                terrain_cell_m=4, terrain_mesh_m=16, terrain_mesh_hilly_m=8, style="campus", atmosphere=atmosphere,
                tri_cap=caps["near_triangles"], far_cap=caps["far_triangles"])
    zone.update({key: row[key] for key in ("airport", "airport_ll", "style_profile", "landmarks", "extra_detail_areas",
                                         "sources", "credits", "building_overrides", "keep_facade", "structures", "tree_free",
                                         "tree_keep_areas", "country", "building_class", "naip_roofs", "overture_fill",
                                         "baked_lighting", "passage_heights", "near_cap_areas") if key in row})
    # Include the heightfield's rectangular chunk grid and a small interpolation margin.
    dem_bbox = bbox(math.ceil(radius / zone["chunk_size"]) * zone["chunk_size"] + 2)
    return region, zone, dem_bbox


def merge_manifest(manifest, built, generated=()):
    stale = set(generated) - set(built)
    result = dict(manifest)
    result.setdefault("format", 1)
    for kind in ("regions", "zones"):
        entries = [ident for ident in result.get(kind, []) if ident not in stale]
        entries.extend(rid for rid in dict.fromkeys(built) if rid not in entries)
        result[kind] = entries
    return result


def publish_indexes(data_dir, universities, airports=None):
    """data/universities.json via build_universities.build (one writer: airports + links), linking only
    campuses whose packs are complete, then add those to the public manifest."""
    import build_universities

    catalogue_path = data_dir / "universities.json"
    previous = json.loads(catalogue_path.read_text())["universities"] if catalogue_path.is_file() else []
    explicit = {row[key] for row in universities for key in ("zone", "region") if row.get(key)}
    generated = {f"u_{row['id']}" for row in universities if not row.get("zone")}
    for row in previous:
        asset_id = f"u_{row['id']}"
        if row.get("zone") == row.get("region") == asset_id:
            generated.add(asset_id)
    generated -= explicit

    if airports is None:
        airports = build_universities.load_airports()
    catalogue = build_universities.build(universities, airports, data_dir)
    built = [row["zone"] for row in catalogue["universities"] if row.get("zone") in generated]
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {"format": 1}
    write_json(manifest_path, merge_manifest(manifest, built, generated))
    write_json(catalogue_path, catalogue)


def build_fingerprint(row, paloalto):
    """What a published pack was built from (review 4 #16): the effective campus row (catalogue + campus
    override), its resolved style profile (parents merged and validated), the shared region settings, the
    pack budget and BUILDER_VERSION. A pack is reused only while this matches."""
    inputs = json.loads(json.dumps({
        "builder_version": BUILDER_VERSION, "pak_budget": PAK_BUDGET,
        "campus": {k: v for k, v in row.items() if k != "listed"},   # listing a campus never rebuilds it
        "style": campus_config.load_style(row.get("style_profile")),
        "region": {k: paloalto[k] for k in ("data_zooms", "min_view_zoom", "max_view_zoom")},
    }, sort_keys=True, default=str))
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"sha256": digest, "inputs": inputs}


def pending_fingerprint(row, paloalto, data_dir, *, force, adopt):
    """Return the fingerprint for a campus that needs a fresh build."""
    rid = f"u_{row['id']}"
    if row.get("zone"):
        print(f"{rid}: uses the full zone {row['zone']!r}")
        return
    fingerprint = build_fingerprint(row, paloalto)
    for subdir in ("regions", "zones"):
        _recover_swap(data_dir / subdir / rid)
    if not force and already_built(data_dir, rid, fingerprint):
        print(f"{rid}: already built")
        return
    fingerprint_path = data_dir / "zones" / rid / FINGERPRINT
    if adopt and not force and not fingerprint_path.is_file() and already_built(data_dir, rid):
        write_json(fingerprint_path, {**fingerprint, "navigation": navigation_outcome(fingerprint_path.parent)})
        print(f"{rid}: adopted the existing pack for the current configuration")
        return
    if not force and already_built(data_dir, rid):
        print(f"{rid}: configuration changed since the pack was built (or it has no fingerprint); rebuilding")
    return fingerprint


def build_one(row, paloalto, stage, catalogue_row, airports, fingerprint, jobs, *, cache):
    import build_tiles
    import build_zone
    from university_dem import load_dem
    from campus_lidar import HeightSurface

    rid = f"u_{row['id']}"
    region, zone, dem_bbox = university_configs(row, paloalto)
    zone["offline_sources"] = cache.offline  # optional building, imagery and simulator inputs
    if "airport" not in zone:   # the same nearest curated airport as data/universities.json
        import build_universities
        zone["airport"], zone["airport_ll"] = build_universities.nearest_airport(
            *zone["origin"], airports)
    osm = cache.load(rid, region["bbox"])
    if row.get("osm_edits"):       # per-campus OSM corrections (tools/campus_osm_edits.py)
        import campus_osm_edits
        osm = campus_osm_edits.apply(osm, row["osm_edits"], tuple(zone["origin"]))
    tiles, _ = build_tiles.build_region(rid, cfg=region, osm=osm, out_dir=stage / "region")
    caps = campus_config.budgets(row, PAK_BUDGET)
    tile_bytes = tiles.stat().st_size
    allowance = caps["pack_bytes"] - tile_bytes
    if allowance <= 0:
        raise ValueError(f"{rid}: tiles.pak alone exceeds the {caps['pack_bytes']:,}-byte budget")
    country = row.get("country", "US")
    local_dem = cache.path.parent / "dem"
    shared_dem = cache.existing / "dem" if cache.existing else None
    _, _, legacy_bbox = university_configs({**catalogue_row, "radius_m": catalogue_row.get("radius_m", 700)}, paloalto)
    dem = load_dem(rid, dem_bbox, country, local_dem, offline=cache.offline, existing=shared_dem,
                   legacy_bbox=legacy_bbox)
    height_surface = None
    if country == "US":
        for root in filter(None, (local_dem, shared_dem)):
            height_surface = HeightSurface.load(root, rid, dem)
            if height_surface is not None:
                break
    if height_surface is not None and row.get("tree_free"):     # open lawns: no LiDAR canopy trees inside
        height_surface.tree_free = [r["ring"] if isinstance(r, dict) else r for r in row["tree_free"]]
    if height_surface is not None and row.get("lidar_canopy"):   # {min_m, spacing_m}: denser/sparser canopy trees
        lc = row["lidar_canopy"]
        height_surface.canopy_min_m = float(lc.get("min_m", height_surface.canopy_min_m))
        height_surface.canopy_spacing_m = float(lc.get("spacing_m", height_surface.canopy_spacing_m))
        if not (2.0 <= height_surface.canopy_min_m <= 15.0 and 3.0 <= height_surface.canopy_spacing_m <= 20.0):
            raise ValueError(f"{rid}: lidar_canopy {lc} out of range (min_m 2..15, spacing_m 3..20)")
    import zone_common
    floor = row.get("ambient_floor")
    if floor is not None and not 0.6 <= float(floor) <= 0.9:
        raise ValueError(f"{rid}: ambient_floor {floor} outside 0.6..0.9")
    zone_common.AMBIENT_FLOOR = float(floor) if floor is not None else None   # per zone: reset for every build
    try:
        report = build_zone.build(rid, cfg=zone, osm=osm, dem=dem, out_dir=stage / "zone",
                                  pak_limit=allowance, height_surface=height_surface, jobs=jobs)
    finally:
        zone_common.AMBIENT_FLOOR = None
    combined = tile_bytes + report["pak_bytes"]
    report.update(pack_budget=caps, tile_pak_bytes=tile_bytes, combined_pak_bytes=combined,
                  elevation_source=dem.source)
    write_json(stage / "zone" / "report.json", report)
    write_json(stage / "zone" / FINGERPRINT, {**fingerprint, "navigation": navigation_outcome(stage / "zone")})
    message = (f"{rid}: {combined:,} pak bytes, near max {report['tris_max']}, "
               f"far max {report['far_view_max']}; {dem.source}")
    return dem.source, getattr(dem, "download_failed", False), message


def _init_campus_worker(cache):
    global _worker_cache
    _worker_cache = cache


def _campus_worker(build_args):
    return build_one(*build_args, cache=_worker_cache)

# zone assets every staged build must contain (publish_staged validates them before publishing)
STAGED_ZONE_FILES = ("chunks.pak", "height.bin", "lights.bin", "report.json")


def navigation_outcome(zone):
    """What the build left in zone/nav.bin: "graph", "empty" (a valid file without walkable edges) or
    "absent" (no usable source). Recorded in the fingerprint so a pack missing its expected graph rebuilds."""
    from zone_nav import CHAIN, HDR, MAGIC, NODE, VERSION

    try:
        with (zone / "nav.bin").open("rb") as file:
            header = file.read(HDR.size)
            size = os.fstat(file.fileno()).st_size
    except FileNotFoundError:
        return "absent"
    if len(header) != HDR.size:
        raise ValueError("truncated navigation header")
    magic, version, _, nodes, edges, vertices, _ = HDR.unpack(header)
    if magic != MAGIC or version != VERSION:
        raise ValueError("invalid navigation header")
    payload_end = HDR.size + nodes * NODE.size + edges * CHAIN.size + 2 * vertices
    if size != payload_end + (-payload_end % 4):
        raise ValueError("navigation file size does not match its header")
    return "graph" if nodes and edges else "empty"


def already_built(data_dir, rid, fingerprint=None):
    """Complete and current: the pack files, the build report and the night lights (packs built before
    lights.bin existed are rebuilt; the runtime itself still opens them, without pools). With a fingerprint
    (build_fingerprint) the published FINGERPRINT must match it too: a pack built from another campus row,
    style profile or builder version, or from before fingerprints existed, is rebuilt once."""
    zone = data_dir / "zones" / rid
    if not (university_ready(data_dir, rid) and (zone / "report.json").is_file() and (zone / "lights.bin").is_file()):
        return False
    if fingerprint is None:
        return True
    try:
        built = json.loads((zone / FINGERPRINT).read_text())
        if built["sha256"] != fingerprint["sha256"]:
            return False
        # "absent" is a completed outcome (no usable source); otherwise the published graph must match.
        expected = built["navigation"]
        return expected == "absent" or expected == navigation_outcome(zone)
    except (OSError, ValueError, KeyError, TypeError):
        return False


# Build products the publisher never carries over from the old pack when the new stage lacks them: a
# graph or fingerprint from another build must not outlive its pack (review 5 #5).
NOT_CARRIED = ("nav.bin", FINGERPRINT)


def _validate_stage(stage, source_record):
    """Raise (before anything live changes) unless the stage holds a complete pack."""
    required = [stage / "region" / name for name in ("tiles.pak", "region.json")]
    required += [stage / "zone" / name for name in (*STAGED_ZONE_FILES, source_record, "zone.json")]
    missing = [str(path.relative_to(stage)) for path in required if not path.is_file() or not path.stat().st_size]
    if missing:
        raise ValueError(f"incomplete staged build, not published: missing or empty {', '.join(missing)}")
    navigation_outcome(stage / "zone")          # a staged nav.bin must be well formed (raises ValueError)


def _recover_swap(dest):
    """A publication interrupted between its two renames left the old pack at .<rid>.old: put it back."""
    old = dest.with_name(f".{dest.name}.old")
    if old.exists() and not dest.exists():
        old.replace(dest)


def _swap_dir(staged, dest, keep):
    """Replace directory dest with the staged one plus dest's files that the stage lacks (except `keep` says
    no), by renaming whole directories: the live pack is never emptied file by file."""
    import shutil

    new, old = dest.with_name(f".{dest.name}.new"), dest.with_name(f".{dest.name}.old")
    shutil.rmtree(new, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    def link(src, dst):                    # hard links on one filesystem (no copy), else a copy
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)

    shutil.copytree(staged, new, copy_function=link)
    if dest.is_dir():
        for item in dest.iterdir():
            if not (new / item.name).exists() and keep(item.name):
                if item.is_dir():
                    shutil.copytree(item, new / item.name, copy_function=link)
                else:
                    link(item, new / item.name)
        dest.replace(old)
    dest.parent.mkdir(parents=True, exist_ok=True)
    new.replace(dest)
    shutil.rmtree(old, ignore_errors=True)


def publish_staged(stage, data_dir, rid, source_record):
    """Publish a staged build. The stage is validated first (complete pack, well-formed nav.bin); on any
    failure the live pack is left exactly as it was. Each of data/regions/<rid> and data/zones/<rid> is then
    replaced as a whole directory (two renames): the new zone directory holds every staged file (pack,
    lights, report, nav, water, ambient, source record, fingerprint, zone.json) plus the old pack's files
    the build does not produce (ambient.json or water.bin written by their own tools), except a stale
    nav.bin or fingerprint (NOT_CARRIED). build_zone always writes lights.bin, so a rebuild replaces a stale
    copy; a stage without a fingerprint leaves none behind, so nothing vouches for different contents."""
    _validate_stage(stage, source_record)
    for subdir, staged in (("regions", "region"), ("zones", "zone")):
        dest = data_dir / subdir / rid
        _recover_swap(dest)
        _swap_dir(stage / staged, dest, keep=lambda name: subdir == "regions" or name not in NOT_CARRIED)


def campus_pack_totals(data_dir, universities):
    from pack import university_ready

    campuses = {}
    for row in universities:
        uid = row["id"]
        zone_id = row.get("zone", f"u_{uid}")
        zone_path = data_dir / "zones" / zone_id
        if not row.get("zone") and not university_ready(data_dir, zone_id):
            campuses[uid] = None
            continue
        zone_file = zone_path / "zone.json"
        if not zone_file.is_file():
            campuses[uid] = None
            continue
        zone = json.loads(zone_file.read_text())
        region = zone.get("region", row.get("region", zone_id))
        tile = data_dir / "regions" / region / "tiles.pak"
        chunk = zone_path / zone["pak"]
        campuses[uid] = tile.stat().st_size + chunk.stat().st_size if tile.is_file() and chunk.is_file() else None
    available = [size for size in campuses.values() if size is not None]
    return {"campuses": campuses, "available": len(available), "total_pak_bytes": sum(available)}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--only", help="comma-separated university IDs, e.g. mit,yale")
    selection.add_argument("--all", action="store_true", help="build every university in the catalogue")
    selection.add_argument("--retry-failed", action="store_true", help="build only campuses listed in the cache failures file")
    parser.add_argument("--force", action="store_true", help="rebuild outputs using existing downloads")
    parser.add_argument("--offline", action="store_true", help="use cached downloads only")
    parser.add_argument("--adopt-unfingerprinted", action="store_true",
                        help="stamp complete packs that predate build fingerprints with the current configuration "
                             "instead of rebuilding them (only when they are known to be current)")
    parser.add_argument("--jobs", type=positive_jobs, default=DEFAULT_JOBS,
                        help="maximum build processes, limited by available memory (default %(default)s)")
    parser.add_argument("--stage", choices=("build", "reference", "compare"), default="build")
    parser.add_argument("--cache-dir", type=Path, default=oc.REPO / "build" / "university-cache",
                        help="writable cache for new downloads")
    parser.add_argument("--read-cache-dir", type=Path, default=oc.CACHE, help="additional read-only cache")
    parser.add_argument("--data-dir", type=Path, default=None, help="pack output root (default data/)")
    parser.add_argument("--reference-dir", type=Path, default=oc.REPO / "build" / "university-reference",
                        help="reference instructions, screenshots and comparison output")
    args = parser.parse_args(argv)
    if args.retry_failed and args.stage != "build":
        parser.error("--retry-failed requires --stage build")
    universities = oc.load_config(UNIVERSITIES)["universities"]
    from build_universities import load_airports, validate_ids
    try:
        validate_ids(universities)
    except ValueError as exc:
        parser.error(str(exc))
    by_id = {row["id"]: row for row in universities}
    catalogue = by_id.copy()
    selected = list(by_id) if args.all else []
    if args.only:
        selected = list(dict.fromkeys(uid.strip() for uid in args.only.split(",")))
    unknown = set(selected) - by_id.keys()
    if unknown:
        parser.error("unknown university IDs: " + ", ".join(repr(uid) for uid in sorted(unknown)))
    by_id = {uid: campus_config.campus_row(row, CAMPUSES) for uid, row in by_id.items()}
    universities = list(by_id.values())
    paloalto = oc.load_config(private=False)["regions"]["paloalto"]
    data_dir = args.data_dir or oc.REPO / "data"
    cache = OverpassCache(args.cache_dir / "overpass", args.offline, args.read_cache_dir)
    if args.stage != "build":
        from campus_reference import run
        return run(args.stage, [by_id[uid] for uid in selected], paloalto, data_dir, cache, args.reference_dir)
    staging = data_dir / ".university-build"
    staging.mkdir(parents=True, exist_ok=True)
    failures_path = args.cache_dir / "failures.json"
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    failed, skipped = [], 0
    elevation = {}
    with (staging / "lock").open("a") as lock, cache_lock(failures_path), ExitStack() as stack:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = set(json.loads(failures_path.read_text())["failed"]) if failures_path.is_file() else set()
        pending.intersection_update(by_id)
        if args.retry_failed:
            selected = [uid for uid in by_id if uid in pending]
        if not selected:
            print("Campus build summary: no failed campuses to retry.")
            return 0
        from zone_osm import SOURCE_RECORD

        airports = load_airports()
        publish_indexes(data_dir, universities, airports)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=staging)))
        fingerprints, preflight_errors = {}, {}
        for uid in selected:
            try:
                fingerprint = pending_fingerprint(by_id[uid], paloalto, data_dir,
                                                  force=args.force or uid in pending,
                                                  adopt=args.adopt_unfingerprinted)
                if fingerprint is not None:
                    fingerprints[uid] = fingerprint
            except Exception as exc:
                preflight_errors[uid] = exc
        processes = worker_limit(args.jobs, len(fingerprints))
        # A single build may use chunk workers. A campus pool already owns this job budget.
        chunk_jobs = 1 if processes > 1 else args.jobs
        build_args = {uid: (by_id[uid], paloalto, work / f"u_{uid}",
                            catalogue[uid], airports, fingerprint, chunk_jobs)
                      for uid, fingerprint in fingerprints.items()}
        futures = {}
        if processes > 1:
            ctx = multiprocessing.get_context("spawn")
            cache.request_clock = ctx.Value("d", 0.0)
            pool = stack.enter_context(ProcessPoolExecutor(
                max_workers=processes, mp_context=ctx, initializer=_init_campus_worker, initargs=(cache,),
            ))
            futures = {uid: pool.submit(_campus_worker, build_args[uid]) for uid in build_args}
        # Publish completed stages in selection order, as in a serial build.
        for uid in selected:
            try:
                if uid in preflight_errors:
                    raise preflight_errors[uid]
                if uid not in build_args:
                    skipped += 1
                else:
                    if uid in futures:
                        result = futures[uid].result()
                    else:
                        result = build_one(*build_args[uid], cache=cache)
                    source, download_failed, message = result
                    rid = f"u_{uid}"
                    try:
                        publish_staged(work / rid, data_dir, rid, SOURCE_RECORD)
                    finally:
                        publish_indexes(data_dir, universities, airports)
                    print(message)
                    elevation[source] = elevation.get(source, 0) + 1
                    if download_failed:
                        raise RuntimeError("elevation coverage incomplete after 3DEP/Copernicus fallback")
            except Exception as exc:
                oc.log(f"u_{uid}: {exc}")
                failed.append(uid)
                pending.add(uid)
            else:
                pending.discard(uid)
            write_json(failures_path, {"failed": sorted(pending)})
        size_report = campus_pack_totals(data_dir, universities)
        write_json(data_dir / "university_pack_totals.json", size_report)
    print(f"Campus build summary: {len(selected) - skipped - len(failed)} succeeded, "
          f"{skipped} skipped, {len(failed)} failed.", flush=True)
    for source, count in sorted(elevation.items()):
        print(f"  Elevation used by {count} campus(es): {source}")
    print(f"  Catalogue packs: {size_report['available']}/{len(universities)}, "
          f"{size_report['total_pak_bytes']:,} bytes")
    if failed:
        print(f"  Failed: {', '.join(failed)}. Re-run with --retry-failed.")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
