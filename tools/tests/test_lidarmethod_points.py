import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fetch_lidar
from lidarmethod.points import PointTiles, request_areas, write_tiles
from zone_common import Proj


def test_aligned_blocks_and_tiles(tmp_path):
    bbox = (-0.05, 0., 0.05, 0.051)
    assert request_areas(bbox, "exact") == [bbox]
    cells = request_areas(bbox, "aligned_blocks")
    assert len(cells) == 4
    assert cells[0] == (-0.05, 0., 0., 0.05)
    assert cells[-1] == (0., 0.05, 0.05, 0.1)
    assert request_areas((-0.049, 0.001, 0.049, 0.052), "aligned_blocks") == cells

    proj = Proj(0.025, 0.)
    lat, lon = proj.inv([-256.01, -0.02, 0., 256.01, 15., 18.], [1., 2., 3., 4., 5., 7.])
    meta = write_tiles(tmp_path, [(lat, lon, np.array([3.127] * 6), np.array([1, 2, 3, 6, 17, 18]))],
                       proj, 1., {"bbox": list(bbox)})
    tiles = PointTiles(tmp_path)
    xyz, cls = tiles.query((-257., 0., 257., 10.))
    assert (cls == [1, 2, 3, 17, 6]).all()
    assert np.allclose(xyz[:, 1], 2.13)
    assert xyz[0, 0] == pytest.approx(-256.01)
    assert meta["zone_points"] == 5
    assert meta["points_per_m2"] > 0


def test_fetches_each_whole_cell_and_reads_shared_node_once(tmp_path, monkeypatch):
    catalogue = tmp_path / "raw"
    monkeypatch.setattr(fetch_lidar, "CACHE", catalogue)
    requests = []
    calls = []
    bbox = [-0.012, 0.014, 0.011, 0.04]
    proj = Proj(0.025, 0.)

    def resources(area):
        requests.append(area)
        return [{"name": "Test", "url": "https://example.invalid/Test/ept.json"}]

    def get(session, url, path):
        return json.dumps({"dataType": "laszip", "srs": {"horizontal": "3857"}}).encode()

    def read_node(session, base, key, *, get):
        calls.append(key)
        lats = np.full(5, 0.02)
        lons = np.array([-0.034, -0.001, 0.001, 0.039, 0.057])
        x, y = fetch_lidar.merc(lats, lons)
        return x, y, np.full(5, 20.), np.array([6, 2, 17, 5, 3]), np.ones(5)

    monkeypatch.setattr(fetch_lidar, "resources", resources)
    monkeypatch.setattr(fetch_lidar, "_get", get)
    monkeypatch.setattr(fetch_lidar, "nodes", lambda *args, **kwargs: ["shared"])
    monkeypatch.setattr(fetch_lidar, "read_node", read_node)
    out = tmp_path / "points"
    meta = fetch_lidar.build_points("test", bbox, proj, 10., root=out, area_mode="aligned_blocks")
    assert requests == [(-0.05, 0., 0., 0.05), (0., 0., 0.05, 0.05)]
    assert calls == ["shared"]
    # Whole cells are requested, but only the zone bbox (+0.0008°) is stored.
    assert meta["points"] == 2
    assert meta["zone_points"] == 2
    xyz, cls = PointTiles(out).query((-6000, -6000, 6000, 6000))
    assert set(cls) == {2, 17}
    assert np.all(xyz[:, 1] == 10.)
    assert fetch_lidar.build_points("test", bbox, proj, 10., root=out, area_mode="aligned_blocks") == meta
    assert calls == ["shared"]
