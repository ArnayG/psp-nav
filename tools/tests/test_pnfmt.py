import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pnfmt as F


def test_tile_roundtrip():
    layers = [(F.LAYER_WATER, F.GEOM_TRI, [(0, "Lake", [[(0, 0), (10, 0), (0, 10)]])]),
              (F.LAYER_ROAD, F.GEOM_LINE, [(3, "El Camino Real", [[(-5, 5), (4100, 20), (5000, 30)]])])]
    data = F.encode_tile(16, 10530, 25390, layers)
    (z, x, y), back = F.decode_tile(data)
    assert (z, x, y) == (16, 10530, 25390)
    assert back[0][2][0][2][0] == [(0, 0), (10, 0), (0, 10)]
    assert back[1][2][0][1] == "El Camino Real"


def test_pak_roundtrip_sorted_aligned():
    blobs = {(2, 1, 1): b"abc", (1, 5, 5): b"defgh", (1, 0, 9): b"x" * 33}
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.pak")
        F.write_pak(p, F.PAK_KIND_TILES, blobs)
        kind, back = F.read_pak(p)
        assert kind == F.PAK_KIND_TILES and back == blobs


def test_chunk_roundtrip():
    v = [(F.abgr(255, 0, 0), 0.0, 1.0, 2.0)] * 3
    data = F.encode_chunk(-3, 4, [(F.SUB_BUILDING, v)], [[(0, 0), (1, 0), (1, 1)]])
    (cx, cz), subs, cols = F.decode_chunk(data)
    assert (cx, cz) == (-3, 4) and subs[0][0] == F.SUB_BUILDING and len(subs[0][1]) == 3
    assert cols[0][2] == (1.0, 1.0)


def test_tile_name_truncated_on_char_boundary():
    name = "a" + "é" * 200                         # 401 bytes; byte 255 falls inside a 2-byte char
    b = F.utf8_trunc(name, 255)
    assert len(b) <= 255 and b.decode("utf-8") == name[:len(b.decode("utf-8"))]
    blob = F.encode_tile(16, 1, 2, [(F.LAYER_PLACE, F.GEOM_POINT, [(4, name, [[(10, 10)]])])])
    (_, layers) = F.decode_tile(blob)
    assert layers[0][2][0][1] == b.decode("utf-8")
    assert F.utf8_trunc("€" * 100, 255).decode("utf-8") == "€" * 85
