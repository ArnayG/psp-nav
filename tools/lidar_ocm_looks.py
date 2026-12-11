"""Wall and roof materials for LiDAR-method shells from the Stanford Open Campus Map (ODbL 1.0, credit in zone.json).

The LiDAR method measures each building's massing; its looks otherwise come from the OSM class and the aerial
roof colour (zone_lidar_buildings.choose_look). Where the dataset models the same OSM footprint, its glTF
materials say what the walls and roofs are made of. Per building this keeps the dominant textured wall material
(sandstone, rock-faced stone, buff or red brick, stucco ...) and roof material by triangle area, mapped to the
world set's tiles by stanford_ocm_materials (the S4 tiles), plus their area-weighted baked colours.

    tools/.venv/bin/python tools/lidar_ocm_looks.py      # -> tools/cache/stanford-ocm/lidar_looks.json

build_zone reads it through zone_lidar_buildings.BuildingCache when the zone config has `ocm_looks: true`.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import stanford_ocm as O
from stanford_ocm_materials import ocm_material

OUT = O.CACHE / "lidar_looks.json"
WALL_NY = 0.3          # |normal.y| below this: a wall
ROOF_NY = 0.35         # normal.y above this (and above the eave band): a roof


def _vote(names, colour, area, sel):
    """-> (material, share of the selected area, area-weighted sRGB) of the dominant mapped material."""
    total = float(area[sel].sum())
    if total <= 0:
        return None, 0.0, None
    by = {}
    for name in {v for v in names[sel] if v is not None}:
        s = sel & (names == name)
        by[name] = (float(area[s].sum()), (colour[s] * area[s, None]).sum(axis=0) / max(float(area[s].sum()), 1e-9))
    if not by:
        return None, 0.0, None
    best = max(by, key=lambda k: by[k][0])
    return best, by[best][0] / total, [round(float(v), 4) for v in by[best][1]]


def look(path):
    m = O.GlbMesh.load(path)
    if not len(m):
        return None
    n, area = O.tri_normals(m.tris.astype(np.float64))
    mean_col = {i: m.colour[m.mat == i].mean(axis=0) for i in np.unique(m.mat)}
    mapped = {i: ocm_material(m.materials[i] if i < len(m.materials) else "", mean_col[i])[0] for i in mean_col}
    names = np.array([mapped[int(i)] for i in m.mat], dtype=object)
    y = m.tris[:, :, 1].mean(axis=1)
    base, top = float(m.tris[:, :, 1].min()), float(m.tris[:, :, 1].max())
    walls = np.abs(n[:, 1]) < WALL_NY
    roofs = (n[:, 1] > ROOF_NY) & (y > base + 0.4 * (top - base))
    wall, wall_share, wall_rgb = _vote(names, m.colour, area, walls)
    roof, roof_share, roof_rgb = _vote(names, m.colour, area, roofs)
    return {"wall": wall, "wall_share": round(wall_share, 3), "wall_rgb": wall_rgb,
            "roof": roof, "roof_share": round(roof_share, 3), "roof_rgb": roof_rgb}


def _task(row):
    key = O.osm_key(row)
    if key is None:
        return None
    path = O.CACHE / row["file"]
    try:
        return O.ident(*key), look(path)
    except (OSError, ValueError, KeyError) as exc:
        print(f"{row['id']}: {exc}", file=sys.stderr)
        return None


def main():
    rows = O.buildings_meta()
    out = {}
    with ProcessPoolExecutor(max_workers=6) as pool:
        for res in pool.map(_task, rows, chunksize=8):
            if res and res[1]:
                out[res[0]] = res[1]
    OUT.write_text(json.dumps(out, indent=0, sort_keys=True))
    walls = {}
    for v in out.values():
        walls[v["wall"]] = walls.get(v["wall"], 0) + 1
    print(f"{len(out)} buildings -> {OUT}; walls {dict(sorted(walls.items(), key=lambda kv: -kv[1]))}")


if __name__ == "__main__":
    main()
