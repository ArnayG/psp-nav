"""Overture Maps buildings for public campus zones: footprints missing from OSM and heights OSM lacks.

WORLDCRAFT.md strategy 4. Arnis fills OSM's building gaps from Overture. We do the same for a campus that
opts in (`overture_fill: true` in tools/campuses/<id>.yaml):

- fetch(): pulls the Overture buildings theme for the campus bbox straight from the public GeoParquet
  release on S3 (s3://overturemaps-us-west-2, anonymous) with duckdb, once, into
  tools/cache/overture/<campus>_<release>.geojson. Builds read only that cache, so a build never needs
  duckdb or the network once the cache exists.
- gap_fill(): Overture footprints with no OSM building covering more than ~30 % of them become new
  `building=yes` features (tagged `_overture: <id>`); an OSM building with no height / building:levels takes
  Overture's height or floor count when a matching Overture footprint has one (`_height_src: overture`).
  New features carry `_overture` (not `_src`), so the 3DEP LiDAR sample still measures them where it exists:
  LiDAR beats Overture's height, Overture beats the style default.

Overture records that are OSM themselves carry nothing new and are dropped. Records whose only source is
Google Open Buildings are dropped too: they are footprints traced from Google imagery, and nothing derived
from Google imagery goes into this pipeline (docs/research/WORLDCRAFT.md "Constraints").

Licence: Overture buildings are ODbL (OSM-derived rows) plus CDLA-Permissive-2.0 (Microsoft ML Buildings,
Esri Community Maps); the zone credits name Overture Maps Foundation (campus_sources.credits).
Never used for private home zones (worldcraft.check_public refuses before any request).
"""
import json
import math
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Polygon, shape

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "overture"
RELEASE = "2026-11-18.0"
BUCKET = "s3://overturemaps-us-west-2/release/{release}/theme=buildings/type=building/*"
EXT_DIR = TOOLS / "cache" / "duckdb_ext"       # keep duckdb's extension downloads inside the repo cache
SKIP_DATASETS = {"OpenStreetMap", "Google Open Buildings"}
OVERLAP_MAX = 0.30          # an Overture footprint covered more than this by OSM buildings is already mapped
MIN_AREA_M2 = 20.0          # sheds and slivers: not worth PSP triangles
MAX_AREA_M2 = 20000.0
FLOOR_M = 3.2               # campus_buildings.height's storey height
# Microsoft ML Buildings heights come from imagery and run ~40% low on real campus halls (Babson's three-storey
# Georgian dorms at 5-7 m; median 7 m vs 12-15 m LiDAR for >400 m2 footprints on 11 campuses). Trust them only
# for small footprints (houses, garages), where the style default would be too tall anyway.
ML_DATASET = "Microsoft ML Buildings"
MEASURED_DATASETS = {"USGS Lidar"}
ML_HEIGHT_MAX_AREA_M2 = 250.0
CREDIT = {"name": "Overture Maps Foundation", "toast": "Overture",
          "url": "https://overturemaps.org", "data": "buildings (ODbL / CDLA-Permissive-2.0)"}


def cache_path(campus_id, release=RELEASE):
    return CACHE / f"{campus_id}_{release}.geojson"


def fetch(campus_id, bbox, *, release=RELEASE, offline=False, log=print):
    """bbox [west, south, east, north] (lon/lat) -> path of the cached GeoJSON (fetched once with duckdb)."""
    path = cache_path(campus_id, release)
    if path.is_file():
        return path
    if offline:
        raise FileNotFoundError(f"{path} is not cached")
    import duckdb                                   # only the fetch needs it (pip install duckdb)
    from downloads import atomic_path
    w, s, e, n = (float(v) for v in bbox)
    EXT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"SET extension_directory='{EXT_DIR}'")
    con.execute(f"SET home_directory='{EXT_DIR}'")
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'")
    rows = con.execute(f"""
        SELECT id, ST_AsText(geometry) AS wkt, height, num_floors, class, subtype, roof_shape, roof_color,
               facade_material, list_transform(sources, lambda x: x.dataset) AS datasets
        FROM read_parquet('{BUCKET.format(release=release)}', hive_partitioning=1)
        WHERE bbox.xmin < {e} AND bbox.xmax > {w} AND bbox.ymin < {n} AND bbox.ymax > {s}
          AND coalesce(is_underground, false) = false
    """).fetchall()
    features = []
    for oid, wkt, h, floors, cls, subtype, roof_shape, roof_color, material, datasets in rows:
        geom = shapely.from_wkt(wkt)
        if geom is None or geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
            continue
        features.append({"type": "Feature", "geometry": shapely.geometry.mapping(geom), "properties": {
            "id": oid, "height": h, "num_floors": floors, "class": cls, "subtype": subtype,
            "roof_shape": roof_shape, "roof_color": roof_color, "facade_material": material,
            "datasets": list(datasets or [])}})
    doc = {"type": "FeatureCollection", "release": release, "bbox": [w, s, e, n],
           "licence": "ODbL / CDLA-Permissive-2.0 (Overture Maps Foundation)", "features": features}
    with atomic_path(path) as tmp:
        tmp.write_text(json.dumps(doc, separators=(",", ":")))
    log(f"overture: {campus_id}: {len(features)} buildings cached ({release})")
    return path


def load(path):
    return json.loads(Path(path).read_text())["features"]


def useful(props):
    """False for records that add nothing (OSM rows) or that come from Google imagery."""
    datasets = set(props.get("datasets") or [])
    return bool(datasets) and not datasets <= SKIP_DATASETS and "Google Open Buildings" not in datasets


def ml_height(props):
    """True when the record's `height` can only have come from Microsoft's imagery model."""
    datasets = set(props.get("datasets") or [])
    return ML_DATASET in datasets and not datasets & MEASURED_DATASETS


def height_of(props, area=None):
    """Overture height in metres (height, else floors x 3.2) or None. `area` (m2) drops an ML-only height on a
    footprint of ML_HEIGHT_MAX_AREA_M2 or more."""
    h = props.get("height")
    if h is not None and area is not None and area >= ML_HEIGHT_MAX_AREA_M2 and ml_height(props):
        h = None
    if h is not None and math.isfinite(float(h)) and 2.0 <= float(h) <= 250:
        return float(h)
    floors = props.get("num_floors")
    if floors and 0 < int(floors) <= 60:
        return int(floors) * FLOOR_M
    return None


def project(features, proj, radius):
    """GeoJSON features -> [(props, xz Polygon)] in zone metres, inside `radius` of the origin."""
    out = []
    for f in features:
        geom = shape(f["geometry"])
        for poly in getattr(geom, "geoms", [geom]):
            lon, lat = np.asarray(poly.exterior.coords).T
            x, z = proj.fwd(lat, lon)
            holes = []
            for ring in poly.interiors:
                hl, ht = np.asarray(ring.coords).T
                hx, hz = proj.fwd(ht, hl)
                holes.append(np.column_stack([hx, hz]))
            g = Polygon(np.column_stack([x, z]), holes)
            if not g.is_valid:
                g = g.buffer(0)
            if g.is_empty or g.geom_type != "Polygon" or math.hypot(g.centroid.x, g.centroid.y) > radius:
                continue
            out.append((f["properties"], g))
    return out


def _has_height(tags):
    return bool(tags.get("height") or tags.get("building:levels"))


def gap_fill(features, overture, *, next_id=-1_000_000_001):
    """features: campus building features (dicts with kind/id/tags/xz); overture: project() output.
    Returns (new_features, stats). OSM features without a height get one in place (tags `height`,
    `_height_src`). New features are `kind: way` with negative ids starting at next_id, counting down."""
    osm = [f for f in features if ("building" in f["tags"] or "building:part" in f["tags"])
           and f["tags"].get("building") not in ("no", "construction")]
    osm_polys = [f["xz"] if f["xz"].is_valid else f["xz"].buffer(0) for f in osm]
    tree = shapely.STRtree(osm_polys) if osm_polys else None
    stats = {"records": len(overture), "added": 0, "heights_added": 0, "skipped_osm_or_google": 0,
             "skipped_overlap": 0, "skipped_size": 0, "ml_heights_dropped": 0}
    added, fid = [], next_id
    height_done = set()
    for props, g in sorted(overture, key=lambda it: str(it[0].get("id"))):      # deterministic ids
        hits = list(tree.query(g, predicate="intersects")) if tree is not None else []
        covered = sum(g.intersection(osm_polys[i]).area for i in hits) / max(g.area, 1e-6)
        h = height_of(props, g.area)
        if h is None and props.get("height") is not None:
            stats["ml_heights_dropped"] += 1
        if h is not None:
            # heights: the OSM parent (not a part) that this Overture footprint matches one-to-one (IoU >= 0.5)
            for i in hits:
                f = osm[i]
                if "parent" in f or _has_height(f["tags"]) or id(f) in height_done or f["tags"].get("_src"):
                    continue
                inter = g.intersection(osm_polys[i]).area
                if inter / max(g.area + osm_polys[i].area - inter, 1e-6) >= 0.5:
                    f["tags"] = {**f["tags"], "height": f"{h:.2f}", "_height_src": "overture"}
                    height_done.add(id(f))
                    stats["heights_added"] += 1
        if not useful(props):
            stats["skipped_osm_or_google"] += 1
            continue
        if covered > OVERLAP_MAX:
            stats["skipped_overlap"] += 1
            continue
        if not MIN_AREA_M2 <= g.area <= MAX_AREA_M2:
            stats["skipped_size"] += 1
            continue
        tags = {"building": "yes", "_overture": str(props.get("id"))}
        if h is not None:
            tags["height"] = f"{h:.2f}"
        if props.get("roof_shape") in ("flat", "gabled", "hipped", "pyramidal", "skillion", "dome"):
            tags["roof:shape"] = props["roof_shape"]
        if props.get("class"):
            tags["_overture_class"] = props["class"]
        added.append({"kind": "way", "id": fid, "tags": tags, "xz": g})
        fid -= 1
        stats["added"] += 1
    return added, stats
