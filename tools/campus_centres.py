"""Measure catalogue and build centres using cached campus OSM extracts."""
import argparse
from itertools import chain
import json
from pathlib import Path
import unicodedata

import numpy as np
from pyproj import Transformer
from pyproj.enums import TransformDirection
from shapely import make_valid, transform, union_all
from shapely.geometry import Point

from build_universities import read_yaml
from campus_config import campus_row, coordinates
from osm_common import Feature, load_osm
from zone_osm import iter_polygons, parse_raw


TOOLS = Path(__file__).resolve().parent
MAX_OFFSET_M = 400
OSM_NAMES = {
    "berkeley": "University of California, Berkeley",
    "bits-pilani": "Birla Institute of Technology and Science - BITS",
    "mit": "Massachusetts Institute of Technology",
    "tamu": "Texas A&M University",
    "ubc": "The University of British Columbia Vancouver",
    "ucla": "University of California, Los Angeles",
    "ucsb": "University of California, Santa Barbara",
    "ucsd": "University of California, San Diego",
    "umass": "University of Massachusetts Amherst",
    "uoft": "University of Toronto St. George",
    "ut-austin": "University of Texas at Austin",
    "utd": "University of Texas at Dallas",
}
SHARED_EXTRACTS = {
    "northeastern": ("u_mit", "u_harvard"),
    "stanford": ("region_paloalto",),
}


def extract_paths(root, campus_id):
    """Yield distinct campus extracts, including known overlapping extracts."""
    seen = set()
    prefixes = (f"u_{campus_id}", f"osm_zone_u_{campus_id}", f"osm_zone_{campus_id}",
                *SHARED_EXTRACTS.get(campus_id, ()))
    for prefix in prefixes:
        for directory in (root, root / "overpass"):
            paths = (*directory.glob(f"{prefix}.osm*"), *directory.glob(f"{prefix}_*.osm*"),
                     directory / f"{prefix}.json")
            for path in sorted(paths):
                if not path.is_file() or not path.name.endswith((".osm", ".osm.pbf", ".json")):
                    continue
                stat = path.stat()
                key = stat.st_dev, stat.st_ino
                if key not in seen:
                    seen.add(key)
                    yield path


def local_projection(build_centre):
    lat, lon = coordinates(build_centre)
    return Transformer.from_crs(
        "EPSG:4326", f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84", always_xy=True
    )


def projected_polygons(geometry, projection):
    geometry = transform(geometry, lambda xy: np.column_stack(projection.transform(*xy.T)))
    if not geometry.is_valid:
        geometry = make_valid(geometry)
    return [part for part in iter_polygons(geometry) if part.area > 0]


def normalized_name(name):
    name = unicodedata.normalize("NFKC", name).casefold()
    words = "".join(c if c.isalnum() else " " for c in name).split()
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def campus_polygon(areas, school, projection, amenity="university"):
    """Select the largest named parcel near the build centre when the site is split."""
    names = {normalized_name(school["name"])}
    alias = OSM_NAMES.get(school["id"])
    if alias:
        names.add(normalized_name(alias))
    candidates = []
    for feature in areas:
        tags = feature.tags
        if tags.get("amenity") != amenity or tags.get("building"):
            continue
        feature_names = (normalized_name(tags.get(key, "")) for key in ("name", "name:en", "official_name", "short_name"))
        if names.isdisjoint(feature_names):
            continue
        for polygon in projected_polygons(feature.geom, projection):
            candidates.append((polygon, feature))
    origin = Point(0, 0)
    return max(candidates, key=lambda match: (match[0].distance(origin) <= MAX_OFFSET_M, match[0].area),
               default=(None, None))


def extract_areas(path):
    if path.suffix == ".json":
        with path.open() as source:
            _, polygons, _ = parse_raw(json.load(source))
        return [
            Feature("way" if f["kind"] == "way" else "relation", f["id"], f["tags"], f["geom"])
            for f in polygons
        ]
    return load_osm(path).areas


def building_centre(areas, projection):
    """Weight buildings by footprint area and count overlapping footprints once."""
    buildings = [
        polygon
        for feature in areas
        if feature.tags.get("building") not in (None, "no")
        for polygon in projected_polygons(feature.geom, projection)
    ]
    return union_all(buildings).centroid


def audit_school(school, cache):
    build_centre = campus_row(school, TOOLS / "campuses").get("centre", school)
    projection = local_projection(build_centre)
    lat, lon = coordinates(school)
    catalogue = Point(*projection.transform(lon, lat))
    origin = Point(0, 0)
    result = {
        "id": school["id"],
        "catalogue": [lat, lon],
        "build": coordinates(build_centre),
        "catalogue_to_build_m": catalogue.distance(origin),
    }
    paths = list(extract_paths(cache, school["id"]))
    if not paths:
        return result

    extracts = [extract_areas(path) for path in paths]
    areas = list(chain.from_iterable(extracts))
    polygon, feature = campus_polygon(areas, school, projection)
    if polygon is None:
        centre = building_centre(extracts[0], projection)
        result["basis"] = f"buildings in {paths[0].name}"
        polygon, feature = campus_polygon(areas, school, projection, amenity="college")
    else:
        centre = polygon.centroid
        result["basis"] = "university polygon"

    if polygon is not None:
        result["boundary"] = f"{feature.osm_type}/{feature.osm_id}"
        result["boundary_gap_m"] = catalogue.distance(polygon)
    if not centre.is_empty:
        lon, lat = projection.transform(centre.x, centre.y, direction=TransformDirection.INVERSE)
        result["centre"] = [lat, lon]
        result["catalogue_offset_m"] = catalogue.distance(centre)
        result["build_offset_m"] = origin.distance(centre)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, default=TOOLS / "universities.yaml")
    parser.add_argument("--cache", type=Path, default=TOOLS / "cache")
    args = parser.parse_args()
    schools = read_yaml(args.catalogue, "universities")
    print(json.dumps([audit_school(school, args.cache) for school in schools], indent=2))


if __name__ == "__main__":
    main()
