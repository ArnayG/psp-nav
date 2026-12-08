"""Deterministic destination, texture and light fixtures for the desktop coverage tests."""
import json
import struct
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


def tree(x, z):
    """A trunk-and-crown pyramid, enough for sway segmentation to find one tree."""
    green, bark = F.abgr(60, 110, 50), F.abgr(90, 70, 50)
    top, base = (x, 7.0, z), [(x - 2, 2.0, z - 2), (x + 2, 2.0, z - 2), (x + 2, 2.0, z + 2), (x - 2, 2.0, z + 2)]
    verts = [(bark, x, 0.0, z), (bark, x + 0.3, 0.0, z), (bark, x, 2.0, z)]
    for i in range(4):
        verts += [(green, *base[i]), (green, *base[(i + 1) % 4]), (green, *top)]
    return verts


def streaming(root):
    chunks = {}
    color = F.abgr(160, 140, 112)
    for cx in range(16):
        ox = cx * 128
        triangles, textured, facets = [], [], []
        for cell in range(16):
            x, z = 4 + 32 * (cell % 4), 4 + 32 * (cell // 4)
            tri = [(color, ox + x, 0, z), (color, ox + x + 8, 4, z), (color, ox + x, 0, z + 8)]
            triangles.extend(tri * 16)
            u = 40 if cx % 2 else 1  # exercise compact and wide texture UV storage
            textured.extend([(0, 0, *tri[0]), (u, 0, *tri[1]), (0, 1, *tri[2])])
            ring = [(x, z), (x + 8, z), (x + 8, z + 8), (x, z + 8)]
            facets.append(struct.pack("<Hhii", 4, 100, 0, 0) +
                          b"".join(struct.pack("<hh", rx * 100, rz * 100) for rx, rz in ring))
        key = F.chunk_key(cx, 0)
        chunks[key] = F.encode_chunk(cx, 0, [
            (F.SUB_GROUND, triangles),
            (F.SUB_BUILDING, triangles[:48], 1),
            (F.SUB_BUILDING, triangles[-48:], 2),
            (F.SUB_WINDOW, triangles[:6], 1),
            (F.SUB_EMISSIVE, triangles[6:12], 2),
            (F.SUB_BUILDING, textured, 1, 2),
            (F.SUB_TREE, tree(ox + 60, 60), 1),   # near tree: wind-sway morph pairs
        ], [([(ox + 4, 4), (ox + 12, 4), (ox + 12, 12), (ox + 4, 12)], 12)],
            collider_minor=F.ROOF_MINOR)
        chunks[(*key[:2], F.ROOF_KEY)] = (
            struct.pack("<4sHHIHh", b"PNRF", F.ROOF_MINOR, 1, len(facets), 0, 80) + b"".join(facets)
        )
    F.write_pak(root / "stream-chunks.pak", F.PAK_KIND_CHUNKS, chunks)

    key = (16, 5, 6)
    # One polyline crosses multiple worker slices, with a duplicate point in the middle.
    road = [(i % 4096, 80 + i // 4096) for i in range(4300)]
    road.insert(2048, road[2047])
    tile = F.encode_tile(*key, [
        (F.LAYER_ROAD, F.GEOM_LINE, [(1, "Main", [road]), (8, "Walk", [[(2, 3), (6, 5)]])]),
        (F.LAYER_WATERWAY, F.GEOM_LINE, [(1, "River", [[(10, 10), (20, 20)]])]),
    ])
    F.write_pak(root / "stream-tiles.pak", F.PAK_KIND_TILES, {key: tile})


if __name__ == "__main__":
    from zone_lights import MAX_LIGHTS, light_point, write_lights

    root = Path(sys.argv[1])
    destinations(root)
    textures(root)
    near = light_point("street", 10, 4, 0, 0)
    far = light_point("street", 500, 4, 0, 0)
    write_lights(root / "capped_lights.bin", [near] * MAX_LIGHTS + [far])
    streaming(root)
