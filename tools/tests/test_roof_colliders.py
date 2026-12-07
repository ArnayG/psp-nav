"""Roof collision data is sampled from the near mesh, including at chunk seams."""
import math
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from shapely.affinity import rotate
from shapely.geometry import Point, Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_buildings as B
from campus_config import STYLE
from roof_colliders import bucket, encode, facets
from zone_common import Mesh


class Grid:
    cs = 128

    def chunk_of(self, x, z):
        return math.floor(x / self.cs), math.floor(z / self.cs)


def decode_planes(blob, origin):
    magic, minor, overrides, count = struct.unpack_from("<4sHHI", blob)
    assert (magic, minor, overrides) == (b"PNRF", 1, 1)
    assert struct.unpack_from("<Hh", blob, 12) == (0, 148)
    offset = 16
    planes = []
    for _ in range(count):
        n, y_dm, dx, dz = struct.unpack_from("<Hhii", blob, offset)
        offset += 12
        points = np.array(struct.unpack_from(f"<{2 * n}h", blob, offset)).reshape(n, 2)
        offset += 4 * n
        points = points / 100 + origin
        poly = Polygon(points)
        assert 3 <= n <= 32 and poly.exterior.is_ccw and poly.equals(poly.convex_hull)
        planes.append((poly, points[0], y_dm / 10, np.array([dx, dz]) / 65536))
    assert offset == len(blob)
    return planes


@pytest.mark.parametrize("shape", ["gabled", "hipped"])
def test_quantised_facets_match_roof_mesh(shape):
    footprint = rotate(box(114.01, -12.02, 141.98, 8.98), 17)
    spec = B.finish({"roof:shape": shape, "roof:height": "4.28"}, STYLE)
    roof = B.Roof(footprint, 0, 19.05, spec)
    mesh = Mesh()
    roof.add(mesh, [1, 0, 0], [0, 0, 1])
    points, colours, _ = mesh.arrays()
    roof_points = points[np.all(colours == [1, 0, 0], axis=(1, 2))]
    surface = facets(points)
    if shape == "gabled":
        assert len(surface) == 2
    grid = Grid()
    sections = bucket(surface, {(cx, cz) for cx in (0, 1) for cz in (-1, 0)}, grid)
    assert len(sections) == 4
    planes = {
        key: decode_planes(encode(records, [(0, roof.eave)]), np.array(key) * grid.cs)
        for key, records in sections.items()
    }
    for tri in roof_points:
        for x, y, z in [*tri, tri.mean(axis=0)]:
            xz = np.array([x, z])
            hits = [sy + gradient @ (xz - anchor)
                    for poly, anchor, sy, gradient in planes[grid.chunk_of(x, z)]
                    if poly.distance(Point(x, z)) < 0.01]
            assert hits and max(hits) == pytest.approx(y, abs=0.1)


def test_flat_roof_uses_legacy_collider():
    mesh = Mesh()
    roof = B.Roof(box(0, 0, 10, 6), 0, 8, B.finish({"roof:shape": "flat"}, STYLE))
    roof.add(mesh, [1, 0, 0], [0, 0, 1])
    assert facets(mesh.arrays()[0]) == []
