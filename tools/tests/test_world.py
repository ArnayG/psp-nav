"""Tests for the PNWM world map. The tests on the real file need:
    tools/.venv/bin/python tools/build_world.py
and are skipped otherwise."""
import os
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import build_world as W  # noqa: E402

BIN = Path(__file__).resolve().parents[2] / "data" / "world" / "conus.bin"
needs_bin = pytest.mark.skipif(not BIN.exists(), reason="run tools/build_world.py first")


def parse(data):
    """Independent reader following docs/FORMATS.md (does not use W.decode)."""
    assert len(data) >= 24
    magic, ver, n, lon0, lat0, q, res = struct.unpack_from("<4sHHfffI", data, 0)
    assert magic == b"PNWM"
    assert ver == 1
    assert res == 0
    off = 24
    layers = []
    for _ in range(n):
        assert off % 2 == 0
        kind, geom, pc, size = struct.unpack_from("<BBHI", data, off)
        off += 8
        assert size % 2 == 0
        end = off + size
        parts = []
        for _ in range(pc):
            (cnt,) = struct.unpack_from("<H", data, off)
            off += 2
            xy = struct.unpack_from(f"<{cnt * 2}h", data, off)
            off += 4 * cnt
            parts.append(list(zip(xy[0::2], xy[1::2])))
        assert off == end, f"layer {kind}: byte_size mismatch"
        layers.append((kind, geom, parts))
    assert off == len(data), "trailing bytes"
    return (lon0, lat0, q), layers


def test_encode_roundtrip_synthetic():
    layers = {
        W.K_US: (W.G_TRI, [[(0, 0), (10, 0), (0, 10)]]),
        W.K_NEIGHBOUR: (W.G_TRI, []),
        W.K_LAKES: (W.G_TRI, [[(1, 1), (2, 1), (1, 2), (5, 5), (6, 5), (5, 6)]]),
        W.K_COAST: (W.G_LINE, [[(-3, -3), (4, 4), (5, -2)]]),
        W.K_STATES: (W.G_LINE, [[(0, 0), (1, 1)]]),
        W.K_INTL: (W.G_LINE, []),
    }
    data = W.encode(layers)
    (lon0, lat0, q), parsed = parse(data)
    assert lon0 == pytest.approx(-96.25) and lat0 == pytest.approx(36.75) and q == pytest.approx(0.002)
    assert [k for k, _, _ in parsed] == W.DRAW_ORDER
    for kind, geom, parts in parsed:
        assert (geom, parts) == layers[kind]
    hdr, dec = W.decode(data)
    assert [(k, g, p) for k, g, p in dec] == parsed


@needs_bin
def test_real_file():
    data = BIN.read_bytes()
    assert len(data) <= 120 * 1024
    (lon0, lat0, q), layers = parse(data)
    assert lon0 == pytest.approx(-96.25) and lat0 == pytest.approx(36.75) and q == pytest.approx(0.002)
    assert [k for k, _, _ in layers] == [2, 1, 3, 6, 5, 4]
    expect_geom = {1: 3, 2: 3, 3: 3, 4: 2, 5: 2, 6: 2}

    xmin, xmax = round((-127.5 - lon0) / q), round((-65.0 - lon0) / q)
    ymin, ymax = round((23.0 - lat0) / q), round((50.5 - lat0) / q)
    cell = round(2.0 / q)  # 1000 units
    # cell grid origin: even degrees -> offset of lon0/lat0 from the even-degree lines
    gx0 = round((-128.0 - lon0) / q)
    gy0 = round((22.0 - lat0) / q)

    for kind, geom, parts in layers:
        assert geom == expect_geom[kind]
        assert parts, f"layer {kind} empty"
        for pts in parts:
            assert 2 <= len(pts) <= 65535
            for x, y in pts:
                assert xmin - 1 <= x <= xmax + 1 and ymin - 1 <= y <= ymax + 1
            if geom == 3:
                assert len(pts) % 3 == 0
                for i in range(0, len(pts), 3):
                    (x1, y1), (x2, y2), (x3, y3) = pts[i:i + 3]
                    assert (x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1) > 0, "triangle not CCW"
                    # all three vertices inside the 2-degree cell holding the centroid
                    cx = gx0 + cell * (((x1 + x2 + x3) / 3 - gx0) // cell)
                    cy = gy0 + cell * (((y1 + y2 + y3) / 3 - gy0) // cell)
                    for x, y in pts[i:i + 3]:
                        assert cx <= x <= cx + cell and cy <= y <= cy + cell, "triangle spans cells"


@needs_bin
def test_real_file_content():
    _, layers = parse(BIN.read_bytes())
    by_kind = {k: parts for k, _, parts in layers}
    tris = lambda k: sum(len(p) for p in by_kind[k]) // 3  # noqa: E731
    assert tris(1) > 300   # US land
    assert tris(2) > 300   # neighbours
    assert tris(3) > 50    # lakes

    def contains(k, lon, lat):
        x, y = (lon + 96.25) / 0.002, (lat - 36.75) / 0.002
        for pts in by_kind[k]:
            for i in range(0, len(pts), 3):
                a, b, c = pts[i:i + 3]
                d1 = (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])
                d2 = (c[0] - b[0]) * (y - b[1]) - (c[1] - b[1]) * (x - b[0])
                d3 = (a[0] - c[0]) * (y - c[1]) - (a[1] - c[1]) * (x - c[0])
                if d1 >= 0 and d2 >= 0 and d3 >= 0:
                    return True
        return False

    assert contains(1, -98.0, 39.0)      # Kansas
    assert contains(1, -81.8, 28.0)      # central Florida
    assert contains(1, -122.0, 37.4)     # Palo Alto-ish
    assert not contains(1, -90.0, 26.0)  # Gulf of Mexico
    assert contains(2, -106.0, 28.0)     # Mexico (Chihuahua)
    assert contains(2, -80.0, 46.0)      # Ontario
    assert contains(3, -87.0, 43.5)      # Lake Michigan
    assert contains(3, -112.5, 41.1)     # Great Salt Lake
