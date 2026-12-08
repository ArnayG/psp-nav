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
    mainland = box(-4, -4, 4, 4)
    islands = [box(177, 10, 180, 15), box(-180, 10, -177, 15)]
    coast = [g.boundary for g in [mainland, *islands]]
    coast.append(LineString([(12, 23), (19, 24)]))
    for name, geoms in zip(names, ([mainland, *islands], coast, [box(-1, -1, 1, 1)])):
        (tmp_path / f"{name}.geojson").write_text(json.dumps({
            "features": [{"geometry": mapping(g)} for g in geoms],
        }), encoding="utf-8")

    path = tmp_path / "data/world/world.bin"
    world.main(["--cache", str(tmp_path), "--out", str(path), "--basemap-only"])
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


def test_biome_and_city_bake_from_cached_sources(tmp_path, monkeypatch):
    import numpy as np
    import tifffile

    def fail_download(*args, **kwargs):
        raise AssertionError("complete cache should never use the network")

    monkeypatch.setattr(world.requests, "get", fail_download)
    raster = np.zeros((1800, 3600), dtype=np.uint8)
    points = [
        (35.0, -116.0, 16, world.ARID),   # Mojave
        (39.5, -116.5, 7, world.ARID),    # Great Basin shrublands
        (46.0, 105.0, 10, world.STEPPE),  # Mongolian grassland
        (42.0, -93.5, 12, world.FARM),    # Iowa cropland
        (72.0, -40.0, 15, world.ICE),     # Greenland inland ice
        (-3.5, -61.5, 2, world.FOREST),   # Amazon forest
    ]
    for lat, lon, igbp, _ in points:
        row, col = int(90 - lat) * 10, int(lon + 180) * 10
        raster[row:row + 3, col:col + 10] = igbp  # water/nodata do not outvote land
        raster[row + 3:row + 4, col:col + 10] = 255
    tifffile.imwrite(tmp_path / world.MODIS_TIF, raster)

    places = [
        {"properties": {"POP_MAX": pop}, "geometry": {"type": "Point", "coordinates": [lon, lat]}}
        for lon, lat, pop in [(179.9, 0, 10), (-122.4, 37.8, 3_000_000), (-122.4, 37.8, 350_000)]
    ]
    (tmp_path / f"{world.PLACES}.geojson").write_text(json.dumps({"features": places}))
    out = tmp_path / "world/world.bin"
    world.main(["--cache", str(tmp_path), "--out", str(out), "--flight-data-only"])
    biomes = out.with_name("biomes.bin").read_bytes()
    assert biomes[:4] == b"PNB1" and len(biomes) == 4 + 360 * 180
    for lat, lon, _, biome in points:
        assert biomes[4 + int(90 - lat) * 360 + int(180 + lon)] == biome
    assert biomes[4 + 90 * 360 + 30] == world.UNKNOWN  # Pacific
    places = out.with_name("places.bin").read_bytes()
    assert places[:4] == b"PNC1"
    assert list(struct.iter_unpack("<hhH", places[4:])) == [
        (*world.quantize((-122.4, 37.8)), 3), (*world.quantize((179.9, 0)), 1),
    ]
