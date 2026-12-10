"""Build compact convex collision facets from the same triangles as the near roof mesh."""
import struct
from collections import defaultdict

import numpy as np
from shapely.geometry import MultiPoint, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

import pnfmt as F
from zone_osm import iter_polygons

XZ_SCALE = 100
SLOPE_SCALE = 65536
MAX_POINTS = 32


def facets(triangles, *, include_flat=False):
    """Return (polygon, dx, dz, intercept) for upward-facing roof surfaces."""
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    upward = normals[:, 1] > 1e-8
    triangles, normals = triangles[upward], normals[upward]
    slopes = -normals[:, [0, 2]] / normals[:, 1, None]
    if not include_flat and not np.any(np.abs(slopes) > 1e-5):
        return []
    groups = defaultdict(list)
    for tri, (dx, dz) in zip(triangles, slopes):
        if max(abs(dx), abs(dz)) >= 32767:
            continue
        intercept = tri[0, 1] - dx * tri[0, 0] - dz * tri[0, 2]
        plane = (dx, dz, intercept)
        groups[tuple(round(float(v), 8) for v in plane)].append((Polygon(tri[:, [0, 2]]), *plane))
    result = []
    for group in groups.values():
        if len(group) > 1:
            merged = list(iter_polygons(unary_union([f[0] for f in group])))
            if merged and all(p.equals(p.convex_hull) and len(p.convex_hull.exterior.coords) <= MAX_POINTS + 1 for p in merged):
                result.extend((p.convex_hull, *group[0][1:]) for p in merged)
                continue
        result.extend(group)
    return result


def bucket(surface, chunks, zone):
    """Clip each convex polygon to the chunks it covers, with a centimetre at seams."""
    by_chunk = defaultdict(list)
    for poly, dx, dz, intercept in surface:
        x0, z0, x1, z1 = poly.bounds
        margin = 1 / XZ_SCALE
        cx0, cz0 = zone.chunk_of(x0 - margin, z0 - margin)
        cx1, cz1 = zone.chunk_of(x1 + margin, z1 + margin)
        for cz in range(cz0, cz1 + 1):
            for cx in range(cx0, cx1 + 1):
                key = cx, cz
                if key not in chunks:
                    continue
                bx, bz = cx * zone.cs, cz * zone.cs
                clipped = poly.intersection(box(bx - margin, bz - margin, bx + zone.cs + margin, bz + zone.cs + margin))
                if clipped.geom_type != "Polygon" or clipped.is_empty:
                    continue
                snapped = MultiPoint([(round((x - bx) * XZ_SCALE), round((z - bz) * XZ_SCALE))
                                      for x, z in clipped.exterior.coords]).convex_hull
                if snapped.geom_type != "Polygon":
                    continue
                ring = [(int(x), int(z)) for x, z in list(orient(snapped, sign=1).exterior.coords)[:-1]]
                # A clipped 32-gon can have extra corners. Split it into convex pieces if needed.
                rings = [ring] if len(ring) <= MAX_POINTS else [
                    (ring[0], ring[i], ring[i + 1]) for i in range(1, len(ring) - 1)]
                for points in rings:
                    x, z = points[0]
                    y_dm = round(10 * (intercept + dx * (bx + x / XZ_SCALE) + dz * (bz + z / XZ_SCALE)))
                    if not -32768 <= y_dm <= 32767:
                        raise ValueError("roof facet height exceeds the collider range")
                    record = struct.pack("<Hhii", len(points), y_dm, round(dx * SLOPE_SCALE), round(dz * SLOPE_SCALE))
                    by_chunk[key].append(record + b"".join(struct.pack("<hh", *point) for point in points))
    return by_chunk


def encode(records, rings):
    """Encode the companion entry. Rings are (legacy collider index, eave height in metres)."""
    out = bytearray(struct.pack("<4sHHI", b"PNRF", F.ROOF_MINOR, len(rings), len(records)))
    for index, eave in rings:
        out += struct.pack("<Hh", index, round(eave * 10))
    return bytes(out) + b"".join(records)
