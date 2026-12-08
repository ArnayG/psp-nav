"""Deterministic destination, texture and light fixtures for the desktop coverage tests."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pnfmt as F


def write_json(root, path, value):
    dest = root / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(value), encoding="utf-8")


def destinations(root):
    keys = [f"zone-{i:02d}" for i in range(80)]
    write_json(root, "manifest.json", {"zones": keys})
    # A real overlay manifest with empty arrays, plus an empty landmarks file.
    write_json(root, "private/manifest.json", {"regions": [], "zones": []})
    write_json(root, "private/landmarks.json", {"landmarks": []})
    for i, key in enumerate(keys):
        category = {1: "home", 3: "university", 4: "home"}.get(i, "campus")
        write_json(root, f"zones/{key}/zone.json", {
            "name": {1: "Zulu, CA", 3: "Standalone Campus", 4: "Alpha"}.get(i, key),
            "category": category,
            "origin": [10, i],
            "polygon": [[9.9, i - 0.1], [9.9, i + 0.1], [10.1, i + 0.1], [10.1, i - 0.1]],
        })
    write_json(root, "universities.json", {"universities": [
        {"id": "marker", "name": "Zulu University", "lat": -10, "lon": 0},
        # No explicit link. The coordinates are inside zone-02.
        {"id": "inside", "name": "Alpha University", "lat": 10.05, "lon": 2.05,
         "abbr": "AU", "colors": ["#123456", "#abcdef"]},
    ]})


def textures(root):
    palette = tuple(F.abgr(i * 16, 255 - i * 16, i) for i in range(16))
    level = bytes((x + 3 * y) % 16 for y in range(32) for x in range(32))
    mip = bytes((2 * x + y + 1) % 16 for y in range(16) for x in range(16))
    F.write_textures(root / "sparse.ptx", [F.TextureTile(2, 32, 32, palette, (level, mip))])

    rgb = [F.abgr(12, 34, 56), F.abgr(23, 45, 67), F.abgr(34, 56, 78)]
    legacy = [(rgb[0], 12, 0, 8), (rgb[0], 14, 0, 8), (rgb[0], 12, 1, 8)]

    def triangle(x, color):
        return [(0, 0, color, x, 0, 8), (1, 0, color, x + 2, 0, 8), (0, 1, color, x, 1, 8)]

    F.write_pak(root / "mixed.pak", F.PAK_KIND_CHUNKS, {
        F.chunk_key(-1, 0): F.encode_chunk(-1, 0, [(F.SUB_BUILDING, triangle(-4, rgb[1]), 1, 2)]),
        F.chunk_key(0, 0): F.encode_chunk(0, 0, [(F.SUB_BUILDING, legacy)]),
        F.chunk_key(1, 0): F.encode_chunk(1, 0, [
            (F.SUB_BUILDING, triangle(132, rgb[1]) + triangle(164, rgb[1]), 1, 2),
            (F.SUB_BUILDING, triangle(132, rgb[2]), 1, 64),
        ]),
    })

    # Two coloured panels with repeat UVs and distinct vertex tints.
    tiles = []
    panels = []
    for i, (id_, entries, rgb, tint) in enumerate((
        (2, 16, ((130, 165, 190), (154, 185, 206)), (240, 212, 224)),
        (64, 256, ((174, 115, 82), (200, 137, 102)), (218, 235, 206)),
    )):
        colors = tuple(F.abgr(*c) for c in rgb)
        palette = (colors[0],) + (0,) * (entries - 2) + (colors[1],)
        indices = bytes((entries - 1) * ((x // 8 + y // 8) % 2) for y in range(32) for x in range(32))
        tiles.append(F.TextureTile(id_, 32, 32, palette, (indices,)))
        color = F.abgr(*tint)
        a, b, c, d = [(u * 4, v * 4, color, (i + u) * 8, v * 8, 8)
                       for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))]
        panels.append((F.SUB_BUILDING, [a, b, c, a, c, d], 1, id_))
    pack = root / "panels.ptx"
    F.write_textures(pack, tiles)
    F.write_texture_means(pack, tiles)
    F.write_pak(root / "panels.pak", F.PAK_KIND_CHUNKS, {
        F.chunk_key(0, 0): F.encode_chunk(0, 0, panels),
    })


if __name__ == "__main__":
    from zone_lights import MAX_LIGHTS, light_point, write_lights

    root = Path(sys.argv[1])
    destinations(root)
    textures(root)
    near = light_point("street", 10, 4, 0, 0)
    far = light_point("street", 500, 4, 0, 0)
    write_lights(root / "capped_lights.bin", [near] * MAX_LIGHTS + [far])
