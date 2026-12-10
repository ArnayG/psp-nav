"""Consume zone-local lidar-method buildings without changing the producer's cache."""
import json
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from zone_common import pack_abgr, shade

CACHE = Path(__file__).resolve().parent / "cache" / "lidarmethod"
# Reserved PNCK material IDs, left unassigned in the stock texture set.
MATERIALS = np.array([59, 60, 61, 62], dtype=np.int16)
TILE_M = 4.0


class BuildingCache:
    def __init__(self, zone, log):
        self.path = CACHE / zone
        self.log = log
        self.entries = {}
        self.invalid = 0
        try:
            manifest = json.loads((self.path / "manifest.json").read_text())
            entries = manifest.get("buildings", manifest.get("entries"))
            if isinstance(entries, dict):
                self.entries = entries
            elif isinstance(entries, list):
                self.entries = {e["id"]: e for e in entries}
            else:
                raise ValueError("missing building entries")
        except FileNotFoundError:
            log(f"{zone}: LiDAR building manifest missing; using extrusions")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log(f"{zone}: invalid LiDAR building manifest: {exc}; using extrusions")

    @staticmethod
    def key(feature):
        return ("r" if feature.get("kind") in ("relation", "rel") else "w") + str(feature["id"])

    def load(self, feature):
        key = self.key(feature)
        if key not in self.entries:
            return None
        try:
            row = self.entries[key]
            if row.get("fallback"):
                return None
            with np.load(self.path / "buildings" / f"{key}.npz", allow_pickle=False) as data:
                verts, faces, uv, parts = (data[k] for k in ("verts", "faces", "uv", "part"))
            if (verts.ndim != 2 or verts.shape[1] != 3 or uv.shape != (len(verts), 2)
                    or faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
                    or faces.dtype.kind not in "iu" or faces.min() < 0 or faces.max() >= len(verts)
                    or parts.shape != (len(faces),) or parts.dtype.kind not in "iu"
                    or parts.min() < 0 or parts.max() > 3
                    or not np.isfinite(verts).all() or not np.isfinite(uv).all()):
                raise ValueError("invalid vertices, triangles, parts or UVs")
            source_rgb = np.asarray([row["wall_rgb"], row["roof_rgb"]])
            rgb = source_rgb.astype(float)
            eave = float(row["ground_y"]) + float(row["eave_h"])
            if (rgb.shape != (2, 3) or not np.isfinite(rgb).all() or rgb.min() < 0 or rgb.max() > 255
                    or not np.isfinite(eave) or not (parts == 1).any()):
                raise ValueError("invalid colours or eave, or no roof")
            if source_rgb.dtype.kind in "iu" or rgb.max() > 1:
                rgb /= 255
            return verts[faces], uv[faces], parts, rgb, eave
        except (OSError, ValueError, TypeError, KeyError, AttributeError, BadZipFile, EOFError) as exc:
            self.invalid += 1
            self.log(f"{key}: ignoring LiDAR building cache: {exc}")
            return None


def clip_edge(polygon, axis, edge, sign):
    if not len(polygon):
        return polygon
    out = []
    for a, b in zip(np.roll(polygon, 1, axis=0), polygon):
        da, db = sign * (a[axis] - edge), sign * (b[axis] - edge)
        if (da >= 0) != (db >= 0):
            point = a + (b - a) * (da / (da - db))
            point[axis] = edge
            out.append(point)
        if db >= 0:
            out.append(b)
    return np.asarray(out)


def nondegenerate(p):
    return np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) > 1e-7


def chunk_meshes(tris, uv, parts, zone, chunks):
    """Clip at chunk planes in 3D and interpolate source UVs along every cut."""
    xyzuv = np.concatenate((tris, uv), axis=2).astype(float)
    minima = np.floor(tris.min(axis=1)[:, [0, 2]] / zone.cs).astype(int)
    maxima = np.floor(tris.max(axis=1)[:, [0, 2]] / zone.cs).astype(int)
    left, top, right, bottom = zone.chunk_range
    for cx in range(max(left, minima[:, 0].min()), min(right, maxima[:, 0].max()) + 1):
        for cz in range(max(top, minima[:, 1].min()), min(bottom, maxima[:, 1].max()) + 1):
            ck = (cx, cz)
            if ck not in chunks:
                continue
            lo, hi = (cx, cz), (cx + 1, cz + 1)
            hit = ((minima <= lo) & (maxima >= lo)).all(axis=1)
            inside = hit & (minima == maxima).all(axis=1)
            pieces, labels = [xyzuv[inside]], [parts[inside]]
            for tri, part in zip(xyzuv[hit & ~inside], parts[hit & ~inside]):
                for axis, low, high in zip((0, 2), lo, hi):
                    tri = clip_edge(tri, axis, low * zone.cs, 1)
                    tri = clip_edge(tri, axis, high * zone.cs, -1)
                if len(tri) >= 3:
                    fan = np.array([[tri[0], tri[i - 1], tri[i]] for i in range(2, len(tri))])
                    pieces.append(fan)
                    labels.append(np.full(len(fan), part))
            p = np.concatenate(pieces)
            keep = nondegenerate(p[:, :, :3])
            if keep.any():
                yield ck, p[keep, :, :3], p[keep, :, 3:], np.concatenate(labels)[keep]


def baked(tris, parts, rgb):
    colours = rgb[np.isin(parts, (1, 2)).astype(int)]
    lit = pack_abgr(colours * shade(tris)[:, None])
    return np.repeat(lit[:, None], 3, axis=1)


def near(tris, uv, parts, rgb):
    colours = baked(tris, parts, rgb)
    repeats = uv / TILE_M
    # The binary supports at most 127 repeats across a face.
    tex = (np.ptp(repeats, axis=1) < 126).all(axis=1)
    return (tris[~tex], colours[~tex],
            (tris[tex], colours[tex], repeats[tex], MATERIALS[parts[tex]]))


def coarsen(tris, parts, cell):
    """Cluster vertices while keeping representatives on the source mesh.

    Pin vertices at the piece's outer X/Z bounds to preserve chunk seams.
    """
    verts = tris.reshape(-1, 3)
    cells = np.floor(verts / cell)
    for axis in (0, 2):
        value = verts[:, axis]
        edge = (value == value.min()) | (value == value.max())
        cells[edge, axis] = value[edge] / cell
    _, index, inverse = np.unique(cells, axis=0, return_index=True, return_inverse=True)
    indices = inverse.reshape(-1, 3)
    simplified = verts[index[indices]]
    keep = nondegenerate(simplified)
    if not keep.any():
        return tris, np.arange(len(tris))
    _, unique = np.unique(np.column_stack((np.sort(indices[keep], axis=1), parts[keep])),
                          axis=0, return_index=True)
    selected = np.flatnonzero(keep)[np.sort(unique)]
    return simplified[selected], selected


def far(tris, parts, rgb):
    positions, selected = coarsen(tris, parts, cell=0.75)
    return positions, baked(positions, parts[selected], rgb)
