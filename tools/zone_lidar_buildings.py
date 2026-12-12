"""Consume zone-local lidar-method buildings without changing the producer's cache.

Each cached shell (tools/lidarmethod) gets a Look: wall, roof and trim materials from the world texture set
(tools/textures/world/materials.yaml) picked by building class and zone style, tinted with the NAIP roof colour
and a per-building wall colour. Walls use metre UVs from the cache: bay tiles (windows) repeat one per bay
along each wall and one per storey up from the ground, so window bands line up with the storeys.
"""
import json
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from zipfile import BadZipFile

import numpy as np

from zone_common import face_frames, hexrgb, material_id, materials, pack_abgr, shade

CACHE = Path(__file__).resolve().parent / "cache" / "lidarmethod"
MATERIAL_NAMES = ("bay_georgian", "bay_classical", "bay_modern", "bay_brutalist", "siding_lap", "stucco",
                  "brick_red", "precast_panel", "concrete", "ocm_quad_sandstone", "shingle_arch",
                  "ocm_clay_field", "membrane_roof", "metal_roof", "slate_roof",
                  # walls and roofs measured from the Stanford Open Campus Map (`ocm_looks`, tools/lidar_ocm_looks.py)
                  "ocm_rockface", "ocm_rubble", "ocm_church_stone", "limestone_ashlar", "ocm_buff_brick",
                  "ocm_church_tile", "copper_roof", "ocm_memchu_gable")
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
    front: tuple = None          # (facade tile, outward x, z): a per-quad tile is stretched over that face once,
    front_rgb: np.ndarray = None   # any other tiles it (a house's brick front); front_rgb tints it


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


STONE = {"ocm_quad_sandstone", "ocm_rockface", "ocm_rubble", "ocm_church_stone", "limestone_ashlar"}
BRICK = {"brick_red", "ocm_buff_brick"}
PITCHED_ROOFS = {"ocm_clay_field", "ocm_church_tile", "slate_roof", "shingle_arch", "copper_roof", "metal_roof"}
WALL_BAY = {**{m: "bay_classical" for m in STONE}, **{m: "bay_georgian" for m in BRICK}, "siding_lap": "bay_georgian",
            "stucco": "bay_georgian", "concrete": "bay_modern", "precast_panel": "bay_modern",
            "ocm_church_stone": "ocm_church_stone"}     # Memorial Church: dressed stone, no storeys of windows
# hero fronts: the surveyed wall material that marks the building -> its facade tile and which way the facade faces
FRONTS = {"ocm_church_stone": ("ocm_memchu_gable", 0.0, -1.0)}     # Memorial Church's mosaic front on the Quad
OSM_WALLS = {"sandstone": "ocm_quad_sandstone", "stone": "ocm_quad_sandstone", "limestone": "limestone_ashlar",
             "brick": "brick_red", "plaster": "stucco", "stucco": "stucco", "concrete": "concrete",
             "wood": "siding_lap", "timber_framing": "siding_lap"}
OSM_ROOFS = {"roof_tiles": "ocm_clay_field", "tile": "ocm_clay_field", "slate": "slate_roof", "copper": "copper_roof",
             "metal": "metal_roof", "tar_paper": "shingle_arch", "asphalt": "shingle_arch"}


def surveyed(tags, ocm=None):
    """The building's surveyed materials: its Open Campus Map summary (tools/lidar_ocm_looks.py) or else its OSM
    building:material (or material) / roof:material / building:colour tags -> {wall, wall_rgb, roof, roof_rgb}
    (None: unknown)."""
    out = {"wall": None, "wall_rgb": None, "roof": None, "roof_rgb": None}
    if ocm:
        if ocm.get("wall") in WALL_BAY and ocm.get("wall_share", 0) >= 0.25:   # mansards and glass walls: ours
            out["wall"], out["wall_rgb"] = ocm["wall"], ocm.get("wall_rgb")
        if ocm.get("roof") in PITCHED_ROOFS and ocm.get("roof_share", 0) >= 0.3:
            out["roof"], out["roof_rgb"] = ocm["roof"], ocm.get("roof_rgb")
    if out["wall"] is None:
        out["wall"] = OSM_WALLS.get(str(tags.get("building:material") or tags.get("material") or "").lower())
    if out["roof"] is None:
        out["roof"] = OSM_ROOFS.get(str(tags.get("roof:material", "")).lower())
    for key, tag in (("wall_rgb", "building:colour"), ("roof_rgb", "roof:colour")):
        if out[key] is None and str(tags.get(tag, "")).startswith("#") and len(tags[tag]) == 7:
            try:
                out[key] = hexrgb(tags[tag])
            except ValueError:
                pass
    return out


def apply_surveyed(look, found):
    """Colour sanity: a surveyed wall material (sandstone vs brick vs stucco) and roof material override the
    class-and-roof-colour guess; its colour tints the tile."""
    if found["wall"]:
        wall = found["wall"]
        rgb = np.asarray(found["wall_rgb"], float) if found["wall_rgb"] is not None else \
            np.asarray(materials()[wall]["mean_rgb"], float)
        look = replace(look, wall=WALL_BAY[wall], plain_wall=wall, wall_rgb=rgb,
                       trim=wall if wall in STONE else look.trim, trim_rgb=rgb * 0.92 if wall in STONE else look.trim_rgb)
        if wall in STONE:
            look = replace(look, bay_m=max(look.bay_m, 3.6), storey_m=max(look.storey_m, 4.2))
        if wall in FRONTS:
            look = replace(look, front=FRONTS[wall])
    if found["roof"]:
        look = replace(look, roof=found["roof"])
        if found["roof_rgb"] is not None:
            look = replace(look, roof_rgb=np.asarray(found["roof_rgb"], float))
    return look


def residential_look(look, spec, front=None):
    """A suburb house in its neighbourhood's style profile (style_profile.sample_house, as the regular home build
    draws it): lap siding in the profile's colours with sash windows, the brick of a brick-front house on the wall
    facing its street (`front`: outward x, z), the profile's shingle colour on the pitched roof."""
    siding = np.asarray(spec["siding"], float)
    look = replace(look, wall_rgb=siding, roof_rgb=np.asarray(spec["roof_col"], float),
                   trim_rgb=np.asarray(spec["trim"], float), wall="bay_georgian", plain_wall="siding_lap",
                   roof="shingle_arch", trim="siding_lap", bay_m=4.6, storey_m=2.9, front=None, front_rgb=None)
    if spec.get("brick") is not None and front is not None:
        look = replace(look, front=("brick_red", float(front[0]), float(front[1])),
                       front_rgb=np.asarray(spec["brick"], float))
    return look


def part_overreach(tags, row):
    """A building:part stacked under a taller one (Hoover Tower's base wings round its shaft) gathers the taller
    part's returns: a fitted ridge far over its mapped height -> extrude it from its OSM height instead."""
    if "building" in tags or tags.get("building:part", "no") == "no":
        return False
    from zone_style import parse_len
    h = parse_len(tags.get("height"))
    return h is not None and float(row.get("ridge_h", 0) or 0) > 1.3 * h + 3.0


def _zone_cfg(zone):
    try:
        import osm_common
        return osm_common.load_config()["zones"][zone]
    except Exception:
        return {}


def _zone_style(zone):
    try:
        import osm_common
        from zone_style import get_style
        cfg = osm_common.load_config()["zones"][zone]
        st = get_style(cfg.get("style", "stanford"))
        # A university zone in the generic campus style (stanford_lidar) still takes the campus looks.
        campus = st.campus or cfg.get("category") == "university"
        return "suburb" if st.suburb else "campus" if campus else "other"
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
        self.ocm = {}
        self.profiles = None          # suburb: (default profile, [(profile, prepared area polygon in lon/lat)])
        self.roads = None             # suburb: STRtree of street centrelines (zone metres) -> each house's front
        if self.style == "suburb":
            self._load_profiles(_zone_cfg(zone))
        if _zone_cfg(zone).get("ocm_looks"):
            try:
                import stanford_ocm
                self.ocm = json.loads((stanford_ocm.CACHE / "lidar_looks.json").read_text())
            except (OSError, ValueError) as exc:
                log(f"{zone}: ocm_looks: {exc} (run tools/lidar_ocm_looks.py); class looks only")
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

    def _load_profiles(self, cfg):
        try:
            import shapely
            import style_profile
            from zone_style import get_style
            default = {"midwest": "midwest_2000s_traditional", "florida": "florida_2000s_stucco"}.get(
                get_style(cfg.get("style", "stanford")).house_style)
            if not default:
                return
            dflt, areas = style_profile.zone_profiles(cfg, default=default)
            polys = []
            for prof, ll in areas:
                pg = shapely.Polygon([(lon, lat) for lat, lon in ll])
                if pg.is_valid and pg.area > 0:
                    shapely.prepare(pg)
                    polys.append((prof, pg))
            self.profiles = (dflt, polys)
        except Exception as exc:          # the class looks stay
            self.log(f"lidar houses: no style profile ({exc})")

    def set_roads(self, lines):
        """Street centrelines (shapely lines, zone metres): a suburb house's brick front faces the nearest."""
        import shapely
        self.roads = (shapely.STRtree(lines), lines) if lines else None

    def _house_spec(self, key, feature):
        import shapely
        if self.profiles is None:
            return None, None
        dflt, polys = self.profiles
        prof = dflt
        geom = feature.get("geom")
        if geom is not None:
            c = geom.centroid
            prof = next((p for p, pg in polys if pg.contains(c)), dflt)
        if prof is None:
            return None, None
        import style_profile
        spec = style_profile.sample_house(prof, zlib.crc32(key.encode()))
        front = None
        xz = feature.get("xz")
        if self.roads is not None and xz is not None:
            c = xz.centroid
            tree, lines = self.roads
            i = tree.nearest(c)
            if i is not None:
                from shapely.ops import nearest_points
                p = nearest_points(c, lines[int(i)])[1]
                d = np.array([p.x - c.x, p.y - c.y])
                if np.linalg.norm(d) > 1e-6:
                    front = d / np.linalg.norm(d)
        return spec, front

    def inherit_looks(self, parts, outlines):
        """building:parts take the surveyed look (ocm_looks) of the outline they stand in. -> parts given one."""
        import shapely
        cand = [(f["xz"], self.ocm[self.key(f)]) for f in outlines if self.key(f) in self.ocm]
        if not cand:
            return 0
        tree = shapely.STRtree([g for g, _ in cand])
        n = 0
        for f in parts:
            key, g = self.key(f), f["xz"]
            if key in self.ocm or g.area <= 0:
                continue
            for i in tree.query(g, predicate="intersects"):
                if cand[i][0].intersection(g).area >= 0.8 * g.area:
                    self.ocm[key] = cand[i][1]
                    n += 1
                    break
        return n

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
            tags = feature.get("tags", {})
            if part_overreach(tags, row):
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
            look = apply_surveyed(choose_look(key, tags, row, self.style, rgb[1]), surveyed(tags, self.ocm.get(key)))
            if self.style == "suburb" and look.wall == "bay_georgian" and look.storey_m < 3.0:   # a house
                spec, front = self._house_spec(key, feature)
                if spec is not None:
                    look = residential_look(look, spec, front)
            tris = verts[faces]
            return tris, fit_walls(tris, uv[faces], parts, look), parts, look, eave
        except (OSError, ValueError, TypeError, KeyError, AttributeError, BadZipFile, EOFError) as exc:
            self.invalid += 1
            self.log(f"{key}: ignoring LiDAR building cache: {exc}")
            return None


def fit_walls(tris, uv, parts, look):
    """Whole-shell UVs (n,3,3) for chunk_meshes: columns 0-1 the cache's metres, except on the walls of a bay-tiled
    look, which get them refitted per wall FACE (zone_common.face_frames) so each face spans whole bays (look.bay_m)
    across and whole storeys (look.storey_m) from its base to its eave; near() then repeats them without any per-
    triangle normalisation, so a wall cut at a chunk edge keeps one mapping and no window is cut at a corner or eave.
    Column 2 is 1 on the faces big enough for the bay tile (a full storey and most of a bay, standing on the
    ground), 0 elsewhere: constant over a face, so it survives the chunk clipping."""
    out = np.concatenate([np.asarray(uv, float), np.zeros(uv.shape[:2] + (1,))], axis=2)
    walls = np.flatnonzero(parts == 0)
    if not len(walls) or not materials()[look.wall].get("per_quad", False):
        return out
    P = np.asarray(tris[walls], float)
    ids, u, frame = face_frames(P, min_rise=0.25 * look.storey_m)
    keep = ids >= 0
    u0, width, y0, top = frame.T
    height = top - y0
    base = np.full(len(walls), np.inf)        # the face's lowest point above the ground (cache v = metres up)
    for f in np.unique(ids[keep]):
        sel = ids == f
        base[sel] = uv[walls[sel], :, 1].min()
    full = keep & (height >= look.storey_m * 0.8) & (width >= look.bay_m * 0.7) & (base < 0.5)
    nb = np.maximum(1, np.rint(width / look.bay_m))
    ns = np.maximum(1, np.rint(height / look.storey_m))
    w = walls[full]
    out[w, :, 0] = (u[full] - u0[full, None]) / width[full, None] * (nb[full] * look.bay_m)[:, None]
    out[w, :, 1] = (P[full][..., 1] - y0[full, None]) / height[full, None] * (ns[full] * look.storey_m)[:, None]
    out[w, :, 2] = 1.0
    return out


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
    if uv.shape[-1] < 3:        # cache metres not yet fitted over the whole shell (fit_walls): fit this piece
        uv = fit_walls(tris, uv, parts, look)
    tris, uv, parts = tris[keep], uv[keep], parts[keep]
    fitted = uv[:, 0, 2] > 0.5
    uv = uv[..., :2]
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
        # Faces too small for a full storey and most of a bay (judged per whole face by fit_walls, so a wall cut at a
        # chunk edge does not change tile) and faces off the ground keep the plain wall material.
        full = fitted[walls]
        names[walls[full]] = look.wall
        names[walls[~full]] = look.plain_wall
    else:
        names[walls] = look.wall
    front = np.zeros(len(tris), bool)
    if look.front and len(walls):
        # the facade: walls facing `front` in the 3 m depth band holding most of their area; one tile over it all
        name, fx, fz = look.front
        n = np.cross(tris[walls, 1] - tris[walls, 0], tris[walls, 2] - tris[walls, 0])[:, [0, 2]]
        area = np.linalg.norm(n, axis=1)
        n /= np.maximum(area, 1e-9)[:, None]
        rough = n @ np.array([fx, fz]) > 0.5      # snap the asked direction to the walls' own (a house to its road)
        if rough.any():
            fx, fz = (n[rough] * area[rough, None]).sum(axis=0) / max(float(np.linalg.norm((n[rough] * area[rough, None]).sum(axis=0))), 1e-9)
        depth = tris[walls][:, :, [0, 2]].mean(axis=1) @ np.array([fx, fz])
        facing = n @ np.array([fx, fz]) > 0.8
        stretched = mats[name].get("per_quad", False)
        if facing.any():
            band = np.floor(depth / 3.0)
            best = max(set(band[facing].tolist()), key=lambda b: area[facing & (band == b)].sum())
            front[walls[facing & (np.abs(depth - 3.0 * (best + 0.5)) <= 3.0)]] = True
            if np.ptp(tris[front][:, :, [0, 2]] @ np.array([-fz, fx])) >= (8.0 if stretched else 3.0):
                names[front] = name
            else:
                front[:] = False
    repeats = np.empty_like(uv, dtype=float)
    ids = np.zeros(len(tris), dtype=np.int16)
    rgb = _face_colours(tris, parts, look)
    if front.any() and look.front_rgb is not None:
        rgb[front] = look.front_rgb
    lit = shade(tris)
    colours = np.empty((len(tris), 3, 3))
    for name in set(names):
        sel = names == name
        spec = mats[name]
        ids[sel] = spec["id"]
        if front.any() and name == look.front[0] and stretched:
            side = tris[sel][:, :, [0, 2]] @ np.array([-fz, fx])
            lo, span = side.min(), max(float(np.ptp(side)), 1e-6)
            repeats[sel, :, 0] = (side - lo) / span
            repeats[sel, :, 1] = 1.0 - uv[sel, :, 1] / max(float(uv[sel, :, 1].max()), 1e-6)
        elif spec.get("per_quad"):
            # fit_walls metres: each face spans whole bays across and whole storeys from its base to its eave
            repeats[sel, :, 0] = uv[sel, :, 0] / look.bay_m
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
