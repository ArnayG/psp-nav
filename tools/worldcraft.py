"""WorldCraft-style building pass for public campus zones (docs/research/WORLDCRAFT.md strategies 2-4).

One hook, called at the end of campus_sources.apply(), before build_zone's building loop. Each step is
gated per campus in tools/campuses/<id>.yaml and is off by default:

    overture_fill: true     # Overture Maps footprints missing from OSM + heights OSM lacks (tools/overture.py)
    naip_roofs: true        # per-building roof colour / pitch cue from USGS NAIP (tools/naip.py), US only
    building_class: true    # per-building archetype -> style knobs (tools/building_class.py)

Explicit facts always win: yaml `building_overrides`, survey / sim sources, OSM tags (building:material,
roof:colour, roof:shape ...) and landmark pins are never re-styled (building_class.annotate skips them or
lets finish() read their tags first).

Privacy: the online fetches only run for public campus zones (`u_<id>`, category university). check_public()
refuses any zone with a `home`, any private zone id and any bbox that comes near a private region or zone
(private/regions.yaml), before a single request is made.

CLI (fetch caches ahead of a build; builds read only the caches):
    tools/.venv/bin/python tools/worldcraft.py fetch michigan uw-madison gatech
"""
import math
import os
import sys
from pathlib import Path

import yaml

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

FLAGS = ("building_class", "naip_roofs", "overture_fill")
PRIVATE_MARGIN_DEG = 0.1         # ~10 km: no fetch box may come this close to a private region / zone


class PrivateZoneError(RuntimeError):
    pass


def enabled(cfg, flag):
    # PN_WORLDCRAFT_OFF=1: dev-only "before" builds for side-by-sides (scratch --data-dir, never data/)
    return bool(cfg.get(flag)) and not os.environ.get("PN_WORLDCRAFT_OFF")


def any_enabled(cfg):
    return any(enabled(cfg, f) for f in FLAGS)


def _private_boxes():
    import osm_common
    path = osm_common.PRIVATE_DIR / "regions.yaml"
    if not path.is_file():
        return []
    doc = yaml.safe_load(path.read_text()) or {}
    boxes = []
    for kind in ("regions", "zones"):
        for cfg in (doc.get(kind) or {}).values():
            if isinstance(cfg, dict) and cfg.get("bbox"):
                boxes.append([float(v) for v in cfg["bbox"]])
    return boxes


def _near(a, b, margin):
    return not (a[2] < b[0] - margin or a[0] > b[2] + margin or a[3] < b[1] - margin or a[1] > b[3] + margin)


def check_public(zone_id, cfg, bbox):
    """Raise PrivateZoneError unless this is a public campus zone whose fetch box is far from every private
    region / zone. Never prints the private coordinates."""
    if not str(zone_id).startswith("u_") or cfg.get("home") or cfg.get("_private") \
            or cfg.get("category", "university") != "university":
        raise PrivateZoneError(f"{zone_id}: not a public campus zone; no online requests")
    import osm_common
    for kind in ("zones", "regions"):
        if osm_common.is_private(kind, zone_id):
            raise PrivateZoneError(f"{zone_id}: private; no online requests")
    if any(_near(bbox, box, PRIVATE_MARGIN_DEG) for box in _private_boxes()):
        raise PrivateZoneError(f"{zone_id}: fetch box comes near a private area; no online requests")


def fetch_bbox(origin, radius_m, margin_m=64.0):
    """[west, south, east, north] around the zone origin covering the chunk grid plus a margin."""
    from zone_common import Proj
    lat, lon = origin
    proj = Proj(lat, lon)
    half = math.ceil(float(radius_m) / 128.0) * 128.0 + margin_m
    return [lon - half / proj.kx, lat - half / proj.kz, lon + half / proj.kx, lat + half / proj.kz]


def zone_row(campus_id):
    import campus_config
    doc = yaml.safe_load((TOOLS / "universities.yaml").read_text())
    rows = doc["universities"] if isinstance(doc, dict) else doc
    row = next(r for r in rows if r["id"] == campus_id)
    return campus_config.campus_row(row, TOOLS / "campuses")


def apply(cfg, features, proj, *, zone_id=None, pinned=(), lidar=None, log=print):
    """The hook: Overture gap-fill, NAIP roof sampling, archetype classification -> (features, stats)."""
    stats = {}
    if not any_enabled(cfg):
        return features, stats
    zone_id = zone_id or cfg.get("region") or ""
    campus_id = str(zone_id)[2:]
    radius = float(cfg.get("radius_m", 1000))
    origin = (proj.lat0, proj.lon0)
    bbox = fetch_bbox(origin, radius)
    offline = bool(cfg.get("offline_sources"))
    from shapely.geometry import box
    zone_box = box(-radius, -radius, radius, radius)       # build_zone's bbox_xz: the OSM extract is far larger

    def in_zone(f):
        return f["xz"].intersects(zone_box)
    try:
        check_public(zone_id, cfg, bbox)
    except PrivateZoneError as e:
        log(f"worldcraft: {e}; skipped")
        return features, {"skipped": str(e)}
    if enabled(cfg, "overture_fill"):
        import overture
        try:
            path = overture.fetch(campus_id, fetch_bbox(origin, radius, 200.0), offline=offline, log=log)
            records = overture.project(overture.load(path), proj, radius + 400)
            added, st = overture.gap_fill(features, records)
            # only footprints build_zone will build (it skips buildings off the zone box): honest counts
            added = [f for f in added if f["xz"].intersects(zone_box)]
            st["added"] = len(added)
            if lidar is not None and added:          # LiDAR roof fits for the new footprints too
                import campus_sources
                fits = campus_sources.lidar_records(added, lidar, set(), pinned)
                for f in added:
                    rec = fits.get(id(f))
                    if rec is not None:
                        f["tags"] = {**campus_sources._tags(f, rec, "lidar", "none"), "_overture": f["tags"]["_overture"]}
                st["lidar_fitted"] = len(fits)
            features = list(features) + added
            stats["overture"] = st
            log(f"worldcraft: overture: {st}")
        except Exception as e:          # noqa: BLE001  (a data source failing must not fail the build)
            log(f"worldcraft: overture unavailable ({e}); skipped")
            stats["overture"] = {"error": str(e)}
    naip_samples = {}
    if enabled(cfg, "naip_roofs"):
        if cfg.get("country", "US") != "US":
            stats["naip"] = {"skipped": "NAIP covers the US only"}
        else:
            import naip
            try:
                mosaic = naip.fetch(campus_id, bbox, offline=offline, log=log)
                naip_samples, st = naip.sample_features([f for f in features if in_zone(f)], mosaic, proj)
                stats["naip"] = st
                log(f"worldcraft: naip: {st}")
            except Exception as e:      # noqa: BLE001
                log(f"worldcraft: naip unavailable ({e}); skipped")
                stats["naip"] = {"error": str(e)}
    if enabled(cfg, "building_class") or naip_samples:
        import building_class
        import campus_config
        style = campus_config.load_style(cfg.get("style_profile"))
        skip = {str(o["osm"]) for o in cfg.get("building_overrides") or []}
        st = building_class.annotate([f for f in features if in_zone(f)], style, naip_samples, pinned=pinned, skip_refs=skip,
                                     classify_buildings=enabled(cfg, "building_class"))
        stats["building_class"] = st
        log(f"worldcraft: building_class: {st}")
    dump = os.environ.get("PN_WORLDCRAFT_DUMP")          # debug: per-building inputs / outputs for tuning
    if dump:
        import json
        rows = []
        for f in features:
            tg = f["tags"]
            if "building" in tg or "building:part" in tg:
                rows.append({"id": f["id"], "xz": [list(map(float, p)) for p in f["xz"].exterior.coords]
                             if f["xz"].geom_type == "Polygon" else None,
                             "tags": {k: v for k, v in tg.items() if isinstance(v, str)},
                             "naip": naip_samples.get(id(f)), "style": tg.get("_arch_style")})
        Path(dump).write_text(json.dumps(rows))
    return features, stats


def credits(cfg):
    """Extra zone.json credit entries for the enabled sources (campus_sources.credits appends them)."""
    out = []
    if enabled(cfg, "overture_fill"):
        import overture
        out.append(overture.CREDIT)
    if enabled(cfg, "naip_roofs") and cfg.get("country", "US") == "US":
        import naip
        out.append(naip.CREDIT)
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Fetch the Overture / NAIP caches for public campuses")
    ap.add_argument("cmd", choices=["fetch"])
    ap.add_argument("campus", nargs="+")
    ap.add_argument("--no-naip", action="store_true")
    ap.add_argument("--no-overture", action="store_true")
    a = ap.parse_args(argv)
    for cid in a.campus:
        row = zone_row(cid)
        origin = tuple(float(v) for v in ((row["centre"]["lat"], row["centre"]["lon"]) if "centre" in row
                                          else (row["lat"], row["lon"])))
        radius = float(row.get("radius_m", 1000))
        bbox = fetch_bbox(origin, radius)
        check_public(f"u_{cid}", {**row, "category": "university"}, fetch_bbox(origin, radius, 200.0))
        if not a.no_overture:
            import overture
            print(overture.fetch(cid, fetch_bbox(origin, radius, 200.0)))
        if not a.no_naip and row.get("country", "US") == "US":
            import naip
            print(naip.fetch(cid, bbox))


if __name__ == "__main__":
    main()
