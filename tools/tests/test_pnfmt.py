import os, sys
from pathlib import Path
import struct

import pytest
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pnfmt as F
from build_textures import build_set
from models.textured_example import submeshes


def test_tile_roundtrip():
    layers = [(F.LAYER_WATER, F.GEOM_TRI, [(0, "Lake", [[(0, 0), (10, 0), (0, 10)]])]),
              (F.LAYER_ROAD, F.GEOM_LINE, [(3, "El Camino Real", [[(-5, 5), (4100, 20), (5000, 30)]])])]
    data = F.encode_tile(16, 10530, 25390, layers)
    (z, x, y), back = F.decode_tile(data)
    assert (z, x, y) == (16, 10530, 25390)
    assert back[0][2][0][2][0] == [(0, 0), (10, 0), (0, 10)]
    assert back[1][2][0][1] == "El Camino Real"


def test_pak_roundtrip_sorted_aligned(tmp_path):
    blobs = {(2, 1, 1): b"abc", (1, 5, 5): b"defgh", (1, 0, 9): b"x" * 33}
    p = tmp_path / "test.pak"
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


def test_mixed_chunk_roundtrip():
    authored = submeshes(width=4, height=3, tile_m=0.5, material=64)
    ring = [(0, 0), (4, 0), (4, 1), (0, 1)]
    blob = F.encode_chunk(-1, 2, authored, [(ring, 3.2)])
    assert struct.unpack_from("<H", blob, 4) == (F.CHUNK_VERSION,)
    assert F.decode_chunk(blob, with_lod=True) == ((-1, 2), authored, [ring])
    assert F.decode_chunk_tops(blob) == [3.2]
    assert F.decode_chunk(blob)[1] == [authored[0], authored[1][:2]]
    legacy = F.encode_chunk(-1, 2, authored[1:])
    assert struct.unpack_from("<H", legacy, 4) == (1,)
    assert F.decode_chunk(legacy, with_lod=True)[1] == authored[1:]


@pytest.mark.parametrize("lod,material", [(0, 1), (2, 1), (1, 0), (1, 65)])
def test_reject_bad_textured_submesh(lod, material):
    kind, verts, _, _ = submeshes()[0]
    with pytest.raises(ValueError):
        F.encode_chunk(0, 0, [(kind, verts, lod, material)])


def test_texture_roundtrip_with_full_mips_and_sparse_ids(tmp_path):
    def texture(id_, width, height, entries):
        palette = tuple(F.abgr(i, 255 - i, i, 200) for i in range(entries))
        levels = tuple(bytes((x + y * 5 + l) % entries
                             for y in range(max(1, height >> l))
                             for x in range(max(1, width >> l)))
                       for l in range(max(width, height).bit_length()))
        return F.TextureTile(id_, width, height, palette, levels)

    tile4, tile8 = texture(1, 32, 32, 16), texture(64, 128, 64, 256)
    path = tmp_path / "test.ptx"
    F.write_textures(path, [tile8, tile4])
    assert F.read_textures(path) == [tile4, tile8]
    blob = path.read_bytes()
    assert blob[96] == 0x10  # first pair of T4 indices, left texel in the low nibble
    assert blob[112] == 0x65  # second row of the first 16-byte-by-8 block
    for data in (blob[:-1], blob + b"\0", blob[:22] + b"\x10" + blob[23:]):
        with pytest.raises(ValueError):
            F.decode_textures(data)
    with pytest.raises(ValueError):
        F.encode_textures([tile4, tile4])


def test_build_textures_from_png(tmp_path):
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "materials.yaml").write_text(
        "materials: [{id: 6, name: green, size: 32, palette_size: 16, mip_levels: 2}]"
    )
    Image.new("RGBA", (32, 32), (11, 156, 61, 215)).save(source / "green.png")
    ptx = tmp_path / "test.ptx"
    assert build_set(source, ptx) == 1
    tile, = F.read_textures(ptx)
    assert (tile.id, tile.width, tile.height) == (6, 32, 32)
    assert tile.palette[tile.levels[0][0]] == F.abgr(11, 156, 61, 215)
    assert tile.palette[tile.levels[1][0]] == tile.palette[tile.levels[0][0]]


def test_shipped_default_texture_set():
    path = Path(__file__).resolve().parents[2] / "data" / "textures" / "default.ptx"
    tiles = F.read_textures(path)
    assert [t.id for t in tiles] == [1, 2, 3, 4]
    assert [len(t.palette) for t in tiles] == [16, 16, 16, 256]
    assert F.encode_textures(tiles) == path.read_bytes()


@pytest.mark.parametrize("art_set", ["suburb", "campus"])
def test_art_sets_pack_with_mips(tmp_path, art_set):
    """The texture-art sets (tools/textures/<set>/ schema) pack; repeating materials get mip chains."""
    import yaml
    src = Path(__file__).resolve().parents[1] / "textures" / art_set
    if not (src / "materials.yaml").exists():
        pytest.skip("no art set")
    out = tmp_path / f"{art_set}.ptx"
    n = build_set(src, out)
    spec = {m["id"]: m for m in yaml.safe_load((src / "materials.yaml").read_text())["materials"]}
    tiles = F.decode_textures(out.read_bytes())
    assert n == len(spec) == len(tiles)
    for t in tiles:
        m = spec[t.id]
        assert len(t.levels) == (1 if m.get("per_quad") else min(m["size"]).bit_length() - 3), m["name"]
