#!/usr/bin/env python3
"""Build public university map regions and detailed campus zones from universities.yaml."""
import argparse
import fcntl
import hashlib
import json
import math
import re
import tempfile
import time
from pathlib import Path

import osm_common as oc
import campus_config
from pack import university_ready, write_json

DEFAULT_RADIUS_M = 1000
REGION_HALF_WIDTH_M = 2000
PAK_BUDGET = 30_000_000  # combined tiles.pak + chunks.pak per campus
OVERPASS_INTERVAL = 15.0
UNIVERSITIES = oc.TOOLS / "universities.yaml"
CAMPUSES = oc.TOOLS / "campuses"


class OverpassCache:
    def __init__(self, path, offline=False, existing=None):
        self.path = path
        self.offline = offline
        self.existing = existing
        self.last_request = None

    def before_request(self):
        if self.last_request is not None:
            time.sleep(max(0, OVERPASS_INTERVAL - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()

    def load(self, region_id, bbox):
        query = oc.overpass_query(bbox, campus=True)

        def cache_key(text):
            return f"{region_id}_{hashlib.sha256(text.encode()).hexdigest()[:16]}.osm"

        path = self.path / cache_key(query)
        roots = [p for p in (self.path, self.existing / "overpass" if self.existing else None) if p is not None]
        for key in [path.name, *([cache_key(oc.overpass_query(bbox))] if self.offline else [])]:
            for root in roots:
                cached = root / key
                if cached.is_file():
                    return oc.load_osm(cached, bbox=bbox)
        if self.offline:
            raise FileNotFoundError(f"No cached Overpass response for {region_id} matching {bbox}")
        self.path.mkdir(parents=True, exist_ok=True)
        oc._download_overpass(query, path, before_request=self.before_request, attempts=2)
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
    zone = dict(name=row["name"], where=row["where"], category="university", region=f"u_{row['id']}",
                origin=[lat, lon], bbox=bbox(radius), polygon=polygon, chunk_size=128, radius_m=radius,
                terrain_cell_m=4, terrain_mesh_m=16, style="campus", atmosphere=atmosphere,
                tri_cap=caps["near_triangles"], far_cap=caps["far_triangles"])
    zone.update({key: row[key] for key in ("airport", "airport_ll", "style_profile", "landmarks", "extra_detail_areas") if key in row})
    # Include the heightfield's rectangular chunk grid and a small interpolation margin.
    dem_bbox = bbox(math.ceil(radius / zone["chunk_size"]) * zone["chunk_size"] + 2)
    return region, zone, dem_bbox


def merge_manifest(manifest, built):
    result = dict(manifest)
    result.setdefault("format", 1)
    for kind in ("regions", "zones"):
        entries = list(result.get(kind, []))
        entries.extend(rid for rid in dict.fromkeys(built) if rid not in entries)
        result[kind] = entries
    return result


def publish_indexes(data_dir, universities):
    """data/universities.json via build_universities.build (one writer: airports + links), linking only
    campuses whose packs are complete, then add those to the public manifest."""
    import build_universities

    rows = build_universities.build(universities, build_universities.load_airports(), data_dir)["universities"]
    by_id = {row["id"]: row for row in universities}
    built = []
    for public in rows:
        rid = f"u_{public['id']}"
        if by_id[public["id"]].get("zone"):       # Stanford links to its full zone
            continue
        public.pop("region", None)
        public.pop("zone", None)
        if university_ready(data_dir, rid):
            built.append(rid)
            public.update(region=rid, zone=rid)
    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {"format": 1}
    write_json(manifest_path, merge_manifest(manifest, built))
    write_json(data_dir / "universities.json", {"format": 1, "universities": rows})


def build_one(row, paloalto, data_dir, cache, staging, *, force=False, offline=False, catalogue_row=None):
    import build_tiles
    import build_zone
    from university_dem import load_dem
    from campus_lidar import HeightSurface

    rid = f"u_{row['id']}"
    if row.get("zone"):
        print(f"{rid}: uses the full zone {row['zone']!r}")
        return
    if (not force and university_ready(data_dir, rid)
            and (data_dir / "zones" / rid / "report.json").is_file()):
        print(f"{rid}: already built")
        return
    region, zone, dem_bbox = university_configs(row, paloalto)
    if "airport" not in zone:   # the same nearest curated airport as data/universities.json
        import build_universities
        zone["airport"], zone["airport_ll"] = build_universities.nearest_airport(
            *zone["origin"], build_universities.load_airports())
    osm = cache.load(rid, region["bbox"])
    with tempfile.TemporaryDirectory(prefix=f"{rid}_", dir=staging) as tmp:
        stage = Path(tmp)
        tiles, _ = build_tiles.build_region(rid, cfg=region, osm=osm, out_dir=stage / "region")
        caps = campus_config.budgets(row, PAK_BUDGET)
        allowance = caps["pack_bytes"] - tiles.stat().st_size
        if allowance <= 0:
            raise ValueError(f"{rid}: tiles.pak alone exceeds the {caps['pack_bytes']:,}-byte budget")
        country = row.get("country", "US")
        local_dem = cache.path.parent / "dem"
        shared_dem = cache.existing / "dem" if cache.existing else None
        old_row = catalogue_row or row
        _, _, legacy_bbox = university_configs({**old_row, "radius_m": old_row.get("radius_m", 700)}, paloalto)
        dem = load_dem(rid, dem_bbox, country, local_dem, offline=offline, existing=shared_dem,
                       legacy_bbox=legacy_bbox)
        height_surface = None
        if country == "US":
            for root in filter(None, (local_dem, shared_dem)):
                height_surface = HeightSurface.load(root, rid, dem)
                if height_surface is not None:
                    break
        report = build_zone.build(rid, cfg=zone, osm=osm, dem=dem, out_dir=stage / "zone",
                                  pak_limit=allowance, height_surface=height_surface)
        report.update(pack_budget=caps, tile_pak_bytes=tiles.stat().st_size,
                      combined_pak_bytes=tiles.stat().st_size + report["pak_bytes"],
                      elevation_source=dem.source)
        write_json(stage / "zone" / "report.json", report)
        # Publish zone.json last so a run interrupted during publication is rebuilt on resume.
        (data_dir / "zones" / rid / "zone.json").unlink(missing_ok=True)
        for subdir, staged, files in (
            ("regions", "region", ("tiles.pak", "region.json")),
            ("zones", "zone", ("chunks.pak", "height.bin", "report.json", "zone.json")),
        ):
            dest = data_dir / subdir / rid
            dest.mkdir(parents=True, exist_ok=True)
            for filename in files:
                (stage / staged / filename).replace(dest / filename)
        combined = report["pak_bytes"] + (data_dir / "regions" / rid / "tiles.pak").stat().st_size
        print(f"{rid}: {combined:,} pak bytes, near max {report['tris_max']}, far max {report['far_view_max']}; {dem.source}")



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
    parser.add_argument("--force", action="store_true", help="rebuild outputs using existing downloads")
    parser.add_argument("--offline", action="store_true", help="use cached downloads only")
    parser.add_argument("--stage", choices=("build", "reference", "compare"), default="build")
    parser.add_argument("--cache-dir", type=Path, default=oc.REPO / "build" / "university-cache",
                        help="writable cache for new downloads")
    parser.add_argument("--read-cache-dir", type=Path, default=oc.CACHE, help="additional read-only cache")
    parser.add_argument("--data-dir", type=Path, default=None, help="pack output root (default data/)")
    parser.add_argument("--reference-dir", type=Path, default=oc.REPO / "build" / "university-reference",
                        help="reference instructions, screenshots and comparison output")
    args = parser.parse_args(argv)
    universities = oc.load_config(UNIVERSITIES)["universities"]
    by_id = {row["id"]: row for row in universities}
    if len(by_id) != len(universities) or any(not re.fullmatch(r"[a-z][a-z0-9_-]*", uid) for uid in by_id):
        parser.error("university IDs must be unique lowercase identifiers")
    catalogue = by_id.copy()
    selected = by_id if args.all else dict.fromkeys(uid.strip() for uid in args.only.split(","))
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
    failed = []
    with (staging / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        publish_indexes(data_dir, universities)
        for uid in selected:
            try:
                build_one(by_id[uid], paloalto, data_dir, cache, staging, force=args.force, offline=args.offline,
                          catalogue_row=catalogue[uid])
            except Exception as exc:
                oc.log(f"u_{uid}: {exc}")
                failed.append(uid)
            else:
                publish_indexes(data_dir, universities)
    size_report = campus_pack_totals(data_dir, universities)
    write_json(data_dir / "university_pack_totals.json", size_report)
    print(f"Campus catalogue packs: {size_report['available']}/{len(universities)}, "
          f"{size_report['total_pak_bytes']:,} bytes")
    if failed:
        oc.log(f"Failed: {', '.join(failed)}. Re-run to resume.")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
