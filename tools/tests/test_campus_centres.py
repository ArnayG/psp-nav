from itertools import chain
from pathlib import Path
import sys

import pytest
from shapely.geometry import Point

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import campus_centres as centres  # noqa: E402
from build_universities import read_yaml  # noqa: E402
from campus_config import campus_row  # noqa: E402


@pytest.mark.parametrize("school", read_yaml(TOOLS / "universities.yaml", "universities"), ids=lambda s: s["id"])
def test_catalogue_point_near_campus_polygon(school):
    campus_id = school["id"]
    fixtures = TOOLS / "tests" / "fixtures" / "campus_centres"
    paths = [path for root in (fixtures, TOOLS / "cache") for path in centres.extract_paths(root, campus_id)]
    if not paths:
        pytest.skip("No local campus OSM extract")

    build = campus_row(school, TOOLS / "campuses")
    projection = centres.local_projection(build.get("centre", school))
    areas = list(chain.from_iterable(centres.extract_areas(path) for path in paths))
    polygon, feature = centres.campus_polygon(areas, school, projection)
    if polygon is None:
        polygon, feature = centres.campus_polygon(areas, school, projection, amenity="college")
    if polygon is None:
        pytest.skip("No named campus polygon in the local extract")

    point = Point(*projection.transform(school["lon"], school["lat"]))
    offset = point.distance(polygon)
    assert offset <= centres.MAX_OFFSET_M, (
        f"{campus_id}: catalogue point is {offset:.1f} m from {feature.osm_type}/{feature.osm_id}"
    )
