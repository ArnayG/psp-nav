"""Terrain/ground consistency: the 3DEP exportImage extent, and building bases on the rendered terrain."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_dem  # noqa: E402
import university_dem as D  # noqa: E402
from build_zone import GroundFit  # noqa: E402


def test_export_bbox_square_degree_pixels():
    """A metre-square request at 42 N comes back with square-degree pixels over a taller (centred) box."""
    bbox = (-76.49649, 42.43892, -76.47151, 42.45748)
    w, s, e, n = fetch_dem.export_bbox(bbox, (257, 257))
    assert (w, e) == pytest.approx((bbox[0], bbox[2]))
    assert (n - s) == pytest.approx(e - w)                    # 257 x 257 square-degree pixels
    assert (s + n) / 2 == pytest.approx((bbox[1] + bbox[3]) / 2)
    assert (n - bbox[3]) * 111_000 == pytest.approx(356, abs=5)   # the ~356 m the Cornell raster really extends
    assert fetch_dem.export_bbox((w, s, e, n), (257, 257)) == pytest.approx((w, s, e, n))   # idempotent


def test_export_bbox_prefers_geotags(tmp_path):
    path = tmp_path / "x.tif"
    tifffile.imwrite(path, np.zeros((4, 8), np.float32), extratags=[
        (33550, 'd', 3, (0.5, 0.25, 0), False), (33922, 'd', 6, (0, 0, 0, 10, 50, 0), False),
        (34735, 'H', 8, (1, 1, 0, 1, 1025, 0, 1, 1), False)])
    assert fetch_dem.export_bbox((0, 0, 1, 1), (4, 8), path) == pytest.approx((10, 49, 14, 50))


def test_load_dem_reads_cached_3dep_at_its_served_extent(tmp_path):
    """A north-south ramp: the cached raster must be sampled where the server put it, not squeezed into the box."""
    bbox = (-76.49649, 42.43892, -76.47151, 42.45748)
    true = fetch_dem.export_bbox(bbox, (257, 257))
    rows = np.linspace(true[3], true[1], 257 * 2 + 1)[1::2]          # pixel-centre latitude per row
    ramp = np.repeat(((rows - true[1]) * 111_000)[:, None], 257, axis=1).astype(np.float32)
    from osm_common import _bbox_tag
    tifffile.imwrite(tmp_path / f"3dep_sample_{_bbox_tag(bbox)}.tif", ramp)
    dem = D.load_dem("sample", bbox, "US", tmp_path, offline=True)
    for lat in (42.440, 42.448, 42.456):
        assert float(dem.sample(lat, -76.484)) == pytest.approx((lat - true[1]) * 111_000, abs=2.0)


def test_ground_fit_report_and_assertion():
    g = GroundFit()
    g.add(1, 0.0, 3.0, 10.0)
    g.add(2, 0.0, 12.0, 8.0)       # eaves below the uphill ground
    out = g.check(log=lambda *_: None)
    assert out["buildings"] == 2 and out["eaves_below_uphill_ground"] == 1 and out["base_off_terrain_gt_0_5m"] == 0
    g.add(3, 0.9, 0.0, 5.0)
    with pytest.raises(AssertionError):
        g.check(log=lambda *_: None)


def test_min_and_max_under_follow_the_rendered_mesh():
    from zone_terrain import Terrain

    class Ramp:
        def sample(self, lat, lon):
            return (np.asarray(lon) + 122.17) * 88_000.0 * 0.1    # 0.1 rise per metre east

    from zone_common import Proj
    T = Terrain(Ramp(), Proj(37.43, -122.17), (-1, -1, 0, 0), 128, hf_cell=4.0, mesh_cell=8.0)
    fp = box(-20, -10, 20, 10)
    assert T.max_under(fp) - T.min_under(fp) == pytest.approx(4.0, abs=0.3)
    assert T.min_under(fp) == pytest.approx(float(T.y_at(-20, 0)), abs=0.05)


def test_drape_takes_only_the_areas_of_a_mixed_collection():
    """A clip can return polygons with line or point slivers beside them (Brandeis decals). GEOS refuses to
    overlay a mixed-dimension collection, so drape keeps the areas only."""
    from shapely.geometry import GeometryCollection, LineString, Point, box
    from zone_common import Proj
    from zone_terrain import Terrain

    class Flat:
        def sample(self, lat, lon):
            return np.zeros_like(np.asarray(lon, dtype=float))

    T = Terrain(Flat(), Proj(37.43, -122.17), (-1, -1, 0, 0), 128, hf_cell=4.0, mesh_cell=8.0)
    sq = box(-10, -10, 10, 10)
    mixed = GeometryCollection([sq, LineString([(20, 0), (30, 0)]), Point(40, 0)])
    P = T.drape(mixed)
    assert len(P) and np.allclose(P, T.drape(sq))
    assert not len(T.drape(GeometryCollection([LineString([(0, 0), (5, 0)])])))
