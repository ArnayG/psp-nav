"""Check the PNWM writer using a minimal Natural Earth-style cache fixture."""
import json
import struct
import sys
from pathlib import Path

from shapely.geometry import LineString, box, mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_world as world  # noqa: E402


def parse(data):
    magic, version, count, lon0, lat0, q, span = struct.unpack_from("<4sHHfffI", data)
    assert magic == b"PNWM" and version == 2
    off = 24
    layers = []
    for _ in range(count):
        kind, geom, pc, size = struct.unpack_from("<BBHI", data, off)
        off += 8
        assert size % 2 == 0
        end = off + size
        parts = []
        for _ in range(pc):
            (n,) = struct.unpack_from("<H", data, off)
            off += 2
            pts = list(struct.iter_unpack("<hh", data[off:off + 4 * n]))
            off += 4 * n
            assert len(pts) == n
            parts.append(pts)
        assert off == end
        layers.append((kind, geom, parts))
    assert off == len(data)
    return (lon0, lat0, q, span & 0xffff, span >> 16), layers


def test_bakes_from_cached_fixture(tmp_path, monkeypatch):
    def fail_download(*args, **kwargs):
        raise AssertionError("complete cache should never use the network")

    monkeypatch.setattr(world.requests, "get", fail_download)
    names = world.SOURCES["110m"]
    # Two sides of the Pacific, two quadrants and a hole crossing cell boundaries.
    mainland = box(-4, -4, 4, 4).difference(box(-1, -1, 1, 1))
    islands = [box(177, 10, 180, 15), box(-180, 10, -177, 15)]
    coast = [g.boundary for g in [mainland, *islands]]
    coast.append(LineString([(12, 23), (19, 24)]))
    for name, geoms in zip(names, ([mainland, *islands], coast)):
        (tmp_path / f"{name}.geojson").write_text(json.dumps({
            "features": [{"geometry": mapping(g)} for g in geoms],
        }), encoding="utf-8")

    path = tmp_path / "data/world/world.bin"
    world.main(["--cache", str(tmp_path), "--out", str(path)])
    data = path.read_bytes()
    assert data == world.bake(tmp_path, names)
    assert len(data) < world.MAX_BYTES
    check_geometry(data, check_fixture=True)


def check_geometry(data, check_fixture=False):
    header, layers = parse(data)
    assert header == (0, 0, 1 / 128, 180, 90)
    assert [(kind, geom) for kind, geom, _ in layers] == [(2, 3), (4, 2)]
    area = 0
    lons = set()
    for _, geom, parts in layers:
        assert parts
        for pts in parts:
            assert len(pts) >= 2
            xs, ys = zip(*pts)
            assert -180 * 128 <= min(xs) <= max(xs) <= 180 * 128
            assert -90 * 128 <= min(ys) <= max(ys) <= 90 * 128
            lons.update(xs)
            for values in (xs, ys):
                # All points in a part share an even-aligned 2° cell.
                edge = min(values) // 256 * 256
                assert max(values) <= edge + 256
            if geom == 3:
                assert len(pts) % 3 == 0
                for i in range(0, len(pts), 3):
                    (x, y), (u, v), (a, b) = pts[i:i + 3]
                    area2 = (u - x) * (b - y) - (v - y) * (a - x)
                    assert area2 > 0
                    area += area2
    assert {-180 * 128, 180 * 128}.issubset(lons)
    if check_fixture:
        assert area / (2 * 128**2) == 90  # land area with the hole preserved


def test_shipped_world_geometry():
    path = Path(__file__).resolve().parents[2] / "data/world/world.bin"
    data = path.read_bytes()
    assert len(data) <= world.MAX_BYTES
    check_geometry(data)
