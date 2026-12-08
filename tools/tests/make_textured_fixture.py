"""Generate two dense synthetic wall views at the worst triangle counts in docs/PERF.md."""

import argparse
import json
import math
from pathlib import Path
import shutil
import sys

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import pnfmt as F


def wall_chunk(triangles):
    # Four horizontal material bands. Every band crosses x=32 (a cell boundary)
    # so material batching has multiple ranges per bind.
    subs = []
    quads = triangles // 2
    for id_ in range(1, 5):
        count = quads // 4 + (id_ <= quads % 4)
        rows = math.ceil(count / 64)
        y0 = 4.0 * (id_ - 1)
        c = F.abgr(224, 224, 224)

        def point(x, y):
            z = -22.0 + (x - 6.0) / 13.0
            return (x, 16.0 - y, c, x, y, z)

        near = []
        for row in range(rows):
            columns = min(64, count - row * 64)
            for col in range(columns):
                x1, x2 = (6 + 52 * (col + d) / columns for d in (0, 1))
                y1, y2 = (y0 + 4 * (row + d) / rows for d in (0, 1))
                a, b, c1, d = point(x1, y1), point(x2, y1), point(x2, y2), point(x1, y2)
                near.extend((a, b, c1, a, c1, d))
        a, b, c1, d = point(6, y0), point(58, y0), point(58, y0 + 4), point(6, y0 + 4)
        far = [v[2:] for v in (a, b, c1, a, c1, d)]
        subs.extend(((F.SUB_BUILDING, near, 1, id_), (F.SUB_BUILDING, far, 2)))
    lamps = []
    glow = F.abgr(255, 220, 150)
    for row in range(4):
        for column in range(8):
            x, y = 8 + 6 * column, 1 + 4 * row

            def light(x, y):
                return (glow, x, y, -21.88 + (x - 6.0) / 13.0)

            a, b, c, d = light(x, y), light(x + 2, y), light(x + 2, y + 1.4), light(x, y + 1.4)
            lamps.extend((a, b, c, a, c, d))
    subs.append((F.SUB_EMISSIVE, lamps, 1))
    return F.encode_chunk(0, -1, subs)


def write_fixture(out, triangles):
    zone = out / "zones" / "wall"
    zone.mkdir(parents=True, exist_ok=True)
    (out / "textures").mkdir(exist_ok=True)
    shutil.copyfile(TOOLS.parent / "data/textures/default.ptx", out / "textures/default.ptx")
    (out / "manifest.json").write_text(json.dumps({"format": 1, "regions": [], "zones": ["wall"]}))
    (out / "config.ini").write_text("[gfx]\nadaptive = 0\n")
    (zone / "zone.json").write_text(json.dumps({
        "format": 1, "id": "wall", "name": "Material wall", "origin": [0, 0], "y_ref_m": 0,
        "polygon": [[-0.01, -0.01], [-0.01, 0.01], [0.01, 0.01], [0.01, -0.01]],
        "chunk_size": 128, "chunk_range": [0, -1, 0, -1],
        "pak": "chunks.pak", "height": "height.bin", "default_spawn": [32, 15, 0],
        "sky_rgb": [150, 200, 240], "fog_rgb": [200, 220, 235], "fog_start": 45, "fog_end": 130,
    }))
    F.write_heightfield(zone / "height.bin", -128, -128, 128, 3, 3, [0] * 9)
    F.write_pak(zone / "chunks.pak", F.PAK_KIND_CHUNKS, {F.chunk_key(0, -1): wall_chunk(triangles)})


def write_dense_cells(out):
    color = F.abgr(170, 160, 130)
    vertices = []
    for z in range(4, 128, 32):
        for x in range(4, 128, 32):
            a, b, c, d = [(u, v, color, x + u * 24, 0, z + v * 24)
                          for u, v in ((0, 0), (0, 1), (1, 1), (1, 0))]
            vertices.extend((a, b, c, a, c, d) * 600)
    F.write_pak(out / "dense-cells.pak", F.PAK_KIND_CHUNKS, {
        F.chunk_key(0, 0): F.encode_chunk(0, 0, [(F.SUB_GROUND, vertices, 1, 1)]),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    for count in (18804, 19356):
        write_fixture(args.out / str(count), count)
    write_dense_cells(args.out)
