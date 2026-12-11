"""Consume zone-local lidar-method buildings without changing the producer's cache.

Each cached shell (tools/lidarmethod) gets a Look: wall, roof and trim materials from the world texture set
(tools/textures/world/materials.yaml) picked by building class and zone style, tinted with the NAIP roof colour
and a per-building wall colour. Walls use metre UVs from the cache: bay tiles (windows) repeat one per bay
along each wall and one per storey up from the ground, so window bands line up with the storeys.
"""
import json
import zlib
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from zone_common import hexrgb, material_id, materials, pack_abgr, shade

CACHE = Path(__file__).resolve().parent / "cache" / "lidarmethod"
MATERIAL_NAMES = ("bay_georgian", "bay_classical", "bay_modern", "bay_brutalist", "siding_lap", "stucco",
                  "brick_red", "precast_panel", "concrete", "ocm_quad_sandstone", "shingle_arch",
                  "ocm_clay_field", "membrane_roof", "metal_roof", "slate_roof")
# Every material a lidar shell can use; build_zone merges each into one submesh per chunk.
MATERIALS = np.array([material_id(n) for n in MATERIAL_NAMES], dtype=np.int16)
TILE_M = 4.0
FLAT_SLOPE = 0.12            # roof facets flatter than this take the flat-roof material

HOUSE = {"house", "detached", "semidetached_house", "terrace", "bungalow", "cabin", "farm", "residential"}
SHED = {"garage", "garages", "shed", "carport", "hut", "barn", "greenhouse", "storage_tank"}
INDUSTRIAL = {"industrial", "warehouse", "manufacture", "hangar", "service", "transformer_tower", "parking"}
CIVIC = {"church", "chapel", "school", "public", "civic", "government", "fire_station", "library"}
SIDING = ["#EDEAE2", "#D9D4C7", "#C8C2B0", "#B7B9B4", "#A9B4BC", "#C9C1A5", "#9FA89A", "#E3D6BC"]
STUCCO = ["#E9DFC9", "#E2D3B6", "#EFE8D8", "#D8C6A5", "#E6D8BE"]
COMMERCIAL = ["#C9BBA4", "#B9AE9C", "#D2C6B1", "#A98E78", "#BFB7AA"]
SANDSTONE = "#D4B994"


@dataclass
class Look:
    wall_rgb: np.ndarray
    roof_rgb: np.ndarray
    trim_rgb: np.ndarray
    wall: str
    plain_wall: str
    roof: str
    flat_roof: str
    trim: str
    bay_m: float = 3.2
    storey_m: float = 3.0


def _pick(options, key, salt):
    return hexrgb(options[zlib.crc32(f"{key}:{salt}".encode()) % len(options)])


def choose_look(key, tags, row, style, roof_rgb):
    """Materials and colours for one building from its OSM tags, size, fitted roof and the zone style."""
    kind = tags.get("building", tags.get("building:part", "yes"))
    area = float(row.get("area_m2", 0) or 0)
    ridge = float(row.get("ridge_h", 0) or 0)
    pitched = row.get("roof_type") not in ("flat", "tiered")
    reddish = roof_rgb[0] > roof_rgb[1] * 1.12 and roof_rgb[0] > roof_rgb[2] * 1.2
    roof = np.clip(roof_rgb * 1.12, 0, 1)
    if kind in SHED or (kind == "yes" and area < 45 and ridge < 5):
        wall = _pick(SIDING if style == "suburb" else STUCCO, key, "w")
        return Look(wall, roof, wall * 0.9, "siding_lap" if style == "suburb" else "stucco",
                    "siding_lap" if style == "suburb" else "stucco", "shingle_arch", "membrane_roof", "concrete")
    house = kind in HOUSE or (kind == "yes" and area < 380 and pitched and ridge < 11)
    if house:
        if style == "suburb":
            wall = _pick(SIDING, key, "w")
            brick = zlib.crc32(f"{key}:b".encode()) % 5 == 0
            return Look(hexrgb("#9C5A45") if brick else wall, roof, hexrgb("#F2F0EA"),
                        "bay_georgian", "brick_red" if brick else "siding_lap", "shingle_arch", "membrane_roof",
                        "concrete", bay_m=3.4, storey_m=2.9)
        wall = _pick(STUCCO, key, "w")
        return Look(wall, roof, hexrgb("#F2EEE4"), "bay_georgian", "stucco",
                    "ocm_clay_field" if reddish else "shingle_arch", "membrane_roof", "concrete", bay_m=3.4,
                    storey_m=3.0)
    if style == "campus":
        if pitched and reddish:          # sandstone and red tile: the Quad's Romanesque / Mission revival family
            return Look(hexrgb(SANDSTONE), roof, hexrgb("#C9AE86"), "bay_classical", "ocm_quad_sandstone",
                        "ocm_clay_field", "membrane_roof", "ocm_quad_sandstone", bay_m=3.6, storey_m=4.4)
        wall = _pick(STUCCO + COMMERCIAL[:2], key, "w")
        return Look(wall, roof, wall * 0.92, "bay_modern", "stucco", "ocm_clay_field" if reddish else "metal_roof",
                    "membrane_roof", "concrete", bay_m=3.2, storey_m=4.0)
    if kind in INDUSTRIAL:
        wall = _pick(["#BDB8AE", "#A8A9A4", "#C6BFAF", "#9AA3A8"], key, "w")
        return Look(wall, roof, wall * 0.9, "precast_panel", "precast_panel", "metal_roof", "membrane_roof",
                    "concrete")
    if kind in CIVIC:
        return Look(hexrgb("#9C5A45"), roof, hexrgb("#E9E4D8"), "bay_georgian", "brick_red", "slate_roof"
                    if pitched else "shingle_arch", "membrane_roof", "concrete", bay_m=3.4, storey_m=3.8)
    if kind in ("apartments", "dormitory", "hotel"):
        wall = _pick(SIDING + ["#B07A5E", "#C4B39A"], key, "w")
        return Look(wall, roof, hexrgb("#F2F0EA"), "bay_georgian", "siding_lap", "shingle_arch", "membrane_roof",
                    "concrete", bay_m=3.3, storey_m=3.0)
    wall = _pick(COMMERCIAL, key, "w")
    return Look(wall, roof, wall * 0.85, "bay_modern", "stucco", "shingle_arch", "membrane_roof", "concrete",
                bay_m=3.0, storey_m=3.9)


def _zone_style(zone):
    try:
        import osm_common
        from zone_style import get_style
        st = get_style(osm_common.load_config()["zones"][zone].get("style", "stanford"))
        return "suburb" if st.suburb else "campus" if st.campus else "other"
    except Exception:            # fixtures and unknown zones: neutral campus-like choices
        return "campus"


class BuildingCache:
    def __init__(self, zone, log, style=None):
        self.path = CACHE / zone
        self.style = style or _zone_style(zone)
        self.log = log
        self.entries = {}
        self.invalid = 0
        self.building_class = True
        self.covered = set()
        try:
            manifest = json.loads((self.path / "manifest.json").read_text())
            entries = manifest.get("buildings", manifest.get("entries"))
            self.building_class = manifest.get("building_class", True)
            self.covered = set(manifest.get("covered_by_parts", ()))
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
            # Unmeasured roofs (no or too few returns, under trees) keep the procedural extrusion. Without a
            # building class every row is flagged fallback; trust the fit by its residual quality instead.
            density = row.get("pts_per_m2") or 0
            if not self.building_class:
                if density < 1 or row.get("quality", 0) < 0.45:
                    return None
            elif row.get("fallback") and density < 5:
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
            look = choose_look(key, feature.get("tags", {}), row, self.style, rgb[1])
            return verts[faces], uv[faces], parts, look, eave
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


def _face_colours(tris, parts, look):
    """Per-face plain colours: walls, roofs (1) and trim/parapets (2)."""
    rgb = np.empty((len(tris), 3))
    rgb[parts == 0] = look.wall_rgb
    rgb[parts == 1] = look.roof_rgb
    rgb[parts == 2] = look.trim_rgb
    rgb[parts == 3] = look.wall_rgb * 0.5
    return rgb


def baked(tris, parts, look):
    lit = pack_abgr(_face_colours(tris, parts, look) * shade(tris)[:, None])
    return np.repeat(lit[:, None], 3, axis=1)


def _slope(tris):
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return np.linalg.norm(n[:, [0, 2]], axis=1) / np.maximum(np.abs(n[:, 1]), 1e-9)


def near(tris, uv, parts, look):
    """-> (plain P, plain C, (P, C, UV repeats, material ids)) for one chunk piece of a cached shell.
    The bottom cap is dropped: it lies on the terrain and is never seen."""
    keep = parts != 3
    tris, uv, parts = tris[keep], uv[keep], parts[keep]
    mats = materials()
    names = np.empty(len(tris), dtype=object)
    names[parts == 2] = look.trim
    roof = parts == 1
    flat = _slope(tris) < FLAT_SLOPE
    names[roof & flat] = look.flat_roof
    names[roof & ~flat] = look.roof
    walls = np.flatnonzero(parts == 0)
    bay = mats[look.wall].get("per_quad", False)
    if len(walls) and bay:
        # Gable ends and other faces too small for a full storey keep the plain wall material.
        height = np.ptp(uv[walls, :, 1], axis=1)
        width = np.ptp(uv[walls, :, 0], axis=1)
        full = (height >= look.storey_m * 0.8) & (width >= look.bay_m * 0.7) & (uv[walls, :, 1].min(axis=1) < 0.5)
        names[walls[full]] = look.wall
        names[walls[~full]] = look.plain_wall
    else:
        names[walls] = look.wall
    repeats = np.empty_like(uv, dtype=float)
    ids = np.zeros(len(tris), dtype=np.int16)
    rgb = _face_colours(tris, parts, look)
    lit = shade(tris)
    colours = np.empty((len(tris), 3, 3))
    for name in set(names):
        sel = names == name
        spec = mats[name]
        ids[sel] = spec["id"]
        if spec.get("per_quad"):
            width = np.ptp(uv[sel, :, 0], axis=1, keepdims=True)
            bays = np.maximum(1, np.rint(width / look.bay_m))
            u0 = uv[sel, :, 0].min(axis=1, keepdims=True)
            repeats[sel, :, 0] = (uv[sel, :, 0] - u0) / np.maximum(width, 1e-6) * bays
            repeats[sel, :, 1] = 1.0 - uv[sel, :, 1] / look.storey_m
        else:
            repeats[sel] = uv[sel] / float(spec["tile_m"])
        tint = rgb[sel] / np.maximum(spec["mean_rgb"], 0.05) if spec.get("tint") else np.ones_like(rgb[sel])
        colours[sel] = np.clip(tint * lit[sel, None], 0, 1)[:, None, :]
    packed = pack_abgr(colours)
    # The binary supports at most 127 repeats across a face.
    tex = (np.ptp(repeats, axis=1) < 126).all(axis=1) & (np.abs(repeats).max(axis=(1, 2)) < 2000)
    plain = baked(tris[~tex], parts[~tex], look)
    return tris[~tex], plain, (tris[tex], packed[tex], repeats[tex], ids[tex])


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


def far(tris, parts, look):
    keep = parts != 3
    positions, selected = coarsen(tris[keep], parts[keep], cell=0.75)
    return positions, baked(positions, parts[keep][selected], look)
