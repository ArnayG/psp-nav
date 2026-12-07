"""OSM building parts, roofs, facade finishes and campus landmark classification."""
import math
from functools import lru_cache

import numpy as np
from PIL import ImageColor
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import split, unary_union
import yaml

import campus_config
from zone_common import earcut_polygon, orient, pack_abgr, shade
from zone_osm import iter_polygons
from zone_style import parse_len

WALL_MATERIAL = {
    "brick": "brick_red", "stone": "sandstone_ashlar", "sandstone": "sandstone_ashlar",
    "limestone": "sandstone_ashlar", "masonry": "sandstone_ashlar", "stucco": "stucco",
    "plaster": "stucco", "concrete": "concrete", "glass": "glass_curtain",
    "wood": "siding_lap", "metal": "metal_roof",
}
ROOF_MATERIAL = {
    "tile": "clay_tile_roof", "tiles": "clay_tile_roof", "clay_tiles": "clay_tile_roof",
    "roof_tiles": "clay_tile_roof", "slate": "slate_roof", "shingle": "shingle_arch",
    "shingles": "shingle_arch", "asphalt_shingle": "shingle_arch", "metal": "metal_roof",
    "copper": "metal_roof", "zinc": "metal_roof", "tin": "metal_roof",
    "concrete": "concrete", "glass": "glass_curtain", "asphalt": "asphalt",
}
COLOURS = {
    "brick_red": "#A56350", "brick_buff": "#BEA47F", "sandstone_ashlar": "#CDB992",
    "ledgestone": "#ABA79E", "stucco": "#DAD1BE", "concrete": "#C1BEB6",
    "glass_curtain": "#648799", "siding_lap": "#BEB1A2", "metal_roof": "#858E91",
    "shingle_arch": "#777470", "slate_roof": "#626973", "clay_tile_roof": "#A95F44",
    "asphalt": "#767674",
}
ROOF_SHAPES = {"flat", "gabled", "hipped", "dome", "pyramidal", "skillion"}
NON_HEIGHT_TAGS = ("building:material", "building:colour", "roof:material", "roof:colour", "roof:shape")


def osm_key(feature):
    return ("relation" if feature["kind"] == "rel" else "way", feature["id"])


def collect_buildings(polys, relations=()):
    """Associate explicit relation members first, then spatially match otherwise unowned parts."""
    areas = {osm_key(f): f for f in polys}
    parents = {k: f for k, f in areas.items() if "building" in f["tags"] and "building:part" not in f["tags"]}
    parts = {k: f for k, f in areas.items() if f["tags"].get("building:part") not in (None, "no")}
    assigned = {}
    for oid, tags, members in relations:
        refs = [("way" if kind == "w" else "relation", ref, role) for kind, ref, role in members]
        outlines = [k for typ, ref, role in refs if role == "outline" and (k := (typ, ref)) in areas]
        relation_parts = [k for typ, ref, role in refs if role == "part" and (k := (typ, ref)) in areas]
        for key in relation_parts:
            parts[key] = areas[key]
            parents.pop(key, None)
        if outlines:
            outline = outlines[0]
            parent = areas[outline]
            parent_tags = {**tags, **parent["tags"]}
            parent_tags.setdefault("building", "yes")
            parents[outline] = dict(parent, tags=parent_tags, aliases=[("relation", oid)])
            assigned.update((key, outline) for key in relation_parts)
    valid = [(key, f) for key, f in parents.items() if f["tags"].get("building") not in ("no", "construction")]
    parent_polys = [f["xz"] for _, f in valid]
    index = shapely.STRtree(parent_polys)
    children = {}
    part_records = {}
    for key, part in parts.items():
        owner = assigned.get(key)
        if owner is None:
            geom = part["xz"]
            candidates = [i for i in index.query(geom, predicate="intersects")
                          if geom.intersection(parent_polys[i]).area >= geom.area * 0.8]
            if candidates:
                owner = valid[min(candidates, key=lambda i: parent_polys[i].area)][0]
        if owner is not None:
            children.setdefault(owner, []).append(key)
            parent_tags = parents[owner]["tags"]
            tags = {k: parent_tags[k] for k in NON_HEIGHT_TAGS if k in parent_tags}
            tags.update(part["tags"])
            tags.setdefault("building", parent_tags.get("building", "yes"))
            part = dict(part, tags=tags, parent=owner, base_outline=parents[owner]["xz"])
        part_records[key] = part
    for key, parent in parents.items():
        if key in children:
            member_keys = children[key]
            outline = parent["xz"]
            remainder = outline.difference(unary_union([part_records[k]["xz"] for k in member_keys]))
            if remainder.area < 6:
                main = max(member_keys, key=lambda k: part_records[k]["xz"].area)
                record = part_records[main]
                part_records[main] = dict(record, aliases=[key, *parent.get("aliases", [])],
                                          landmark_tags=parent["tags"])
                continue
            parent = dict(parent, xz=remainder, outline=outline)
        yield parent
    yield from part_records.values()
    for key, feature in areas.items():
        if key not in parents and key not in parts:
            yield feature


def height(tags, style, measured=None):
    if measured is not None:
        return measured
    explicit = parse_len(tags.get("height"))
    if explicit is not None and 0.5 <= explicit <= 600:
        return explicit, "osm_height"
    levels = parse_len(tags.get("building:levels"))
    if levels is not None and 0 < levels <= 180:
        return levels * 3.2 + max(0, parse_len(tags.get("roof:height")) or 0), "osm_levels"
    kind = tags.get("building")
    default = style["building_heights_m"].get(kind, style["default_height_m"])
    return max(float(default), requested_minimum(tags) + 3.2), "style_default"


def requested_minimum(tags):
    minimum = parse_len(tags.get("min_height"))
    if minimum is None:
        minimum = 3.2 * (parse_len(tags.get("building:min_level")) or 0)
    return max(0, minimum)


def minimum_height(tags, total):
    return min(requested_minimum(tags), max(0, total - 0.5))


def landmark_type(tags, measured=None):
    kind = tags.get("building")
    tower = tags.get("tower:type")
    historic = tags.get("historic")
    architecture = tags.get("building:architecture")
    if tower in ("clock", "clock_tower"):
        return "clock_tower"
    if tower in ("bell", "bell_tower", "belfry", "campanile"):
        return "bell_tower"
    if kind == "pagoda" or architecture == "pagoda":
        return "pagoda"
    if kind == "stadium" or tags.get("leisure") == "stadium":
        return "stadium_bowl"
    if tags.get("roof:shape") == "dome":
        return "dome"
    if kind in ("church", "cathedral", "chapel"):
        return "chapel"
    if tower or tags.get("man_made") == "tower" or historic in ("tower", "castle", "fort"):
        return "gothic_tower" if historic or architecture == "gothic" else "bell_tower"
    if measured is not None and measured[0] >= 45:
        return "modern_glass_box"
    if historic and historic != "no" and kind and kind != "no":
        return "collegiate_gothic_quad" if architecture == "gothic" else "classical_portico"
    return None


@lru_cache(maxsize=1)
def materials():
    # The runtime packs the world set (the suburb + campus union, global ids, neutral detail tiles), so
    # bake vertex tints against its mean colours (tools/textures/make_world_set.py).
    path = campus_config.TOOLS / "textures" / "world" / "materials.yaml"
    return {entry["name"]: entry for entry in yaml.safe_load(path.read_text())["materials"]}


def colour(value, fallback):
    try:
        return np.asarray(ImageColor.getrgb(str(value).replace("grey", "gray"))[:3], float) / 255
    except ValueError:
        return np.asarray(ImageColor.getrgb(fallback), float) / 255


def finish(tags, style, landmark=None):
    def choose(raw, default, aliases):
        def resolve(name):
            key = str(name).strip().lower()
            return aliases.get(key, key)
        selected = resolve(raw)
        return selected if selected in materials() else resolve(default)

    wall = choose(tags.get("building:material"), "glass" if landmark == "modern_glass_box" else style["wall_material"], WALL_MATERIAL)
    roof = choose(tags.get("roof:material"), style["roof_material"], ROOF_MATERIAL)
    window = style["window_material"]
    wall_default = COLOURS.get(wall, "#BAB5AB")
    roof_default = COLOURS.get(roof, "#777470")
    wall_profile = None if landmark == "modern_glass_box" and not tags.get("building:material") else style.get("wall_colour")
    shape = tags.get("roof:shape", style["roof_shape"])
    shape = {"gable": "gabled", "hip": "hipped"}.get(shape, shape)
    if shape not in ROOF_SHAPES:
        shape = style["roof_shape"]
    return {
        "wall": materials()[wall], "roof": materials()[roof], "window": materials()[window],
        "wall_col": colour(tags.get("building:colour", wall_profile), wall_default),
        "roof_col": colour(tags.get("roof:colour", style.get("roof_colour")), roof_default),
        "wall_tint": "building:colour" in tags or wall_profile is not None,
        "roof_tint": "roof:colour" in tags or style.get("roof_colour") is not None,
        "shape": shape, "roof_height": parse_len(tags.get("roof:height")),
        "roof_angle": parse_len(tags.get("roof:angle")) or float(style["roof_angle"]),
        "across": tags.get("roof:orientation") == "across", "direction": parse_len(tags.get("roof:direction")),
    }


def axes(poly):
    points = np.asarray(poly.minimum_rotated_rectangle.exterior.coords[:4])
    edges = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(edges, axis=1)
    axis = edges[lengths.argmax()] / lengths.max()
    if axis[0] < 0 or (axis[0] == 0 and axis[1] < 0):
        axis = -axis
    return axis, np.array([-axis[1], axis[0]])


class Roof:
    """A piecewise roof height field clipped and triangulated inside the OSM rings."""

    def __init__(self, poly, base, top, spec):
        self.poly = poly
        self.top = top
        self.shape = spec["shape"]
        self.axis, self.cross = axes(poly)
        if spec["across"]:
            self.axis, self.cross = self.cross, -self.axis
        if self.shape == "skillion" and spec["direction"] is not None:
            angle = math.radians(spec["direction"])
            self.cross = np.array([math.sin(angle), -math.cos(angle)])
            self.axis = np.array([-self.cross[1], self.cross[0]])
        coords = np.asarray(poly.exterior.coords)
        cross = coords @ self.cross
        self.low, self.high = cross.min(), cross.max()
        self.span = self.high - self.low
        self.rectangular_pyramid = self.shape == "pyramidal" and not poly.interiors and poly.equals(poly.minimum_rotated_rectangle)
        self.apex = np.array(poly.centroid.coords[0])
        self.half_long = np.ptp(coords @ self.axis) / 2
        self.run = self.span if self.shape == "skillion" else self.span / 2
        if self.shape == "hipped":
            self.run = min(self.run, 2 * poly.area / poly.length * 0.48)
        if self.shape in ("pyramidal", "dome"):
            # Largest inward offset that still has area. Works for courtyards and wings.
            lo, hi = 0.0, self.run
            for _ in range(10):
                mid = (lo + hi) / 2
                if poly.buffer(-mid).is_empty:
                    hi = mid
                else:
                    lo = mid
            self.run = max(0.05, lo * 0.985)
        rise = spec["roof_height"]
        if rise is None:
            rise = self.run * math.tan(math.radians(max(0, min(80, spec["roof_angle"]))))
        self.rise = 0.0 if self.shape == "flat" else max(0.0, min(rise, top - base - 0.8))
        self.eave = top - self.rise

    def height_at(self, p):
        if self.rectangular_pyramid:
            u = abs((p - self.apex) @ self.axis) / self.half_long
            v = abs((p - self.apex) @ self.cross) / (self.span / 2)
            frac = np.clip(1 - np.maximum(u, v), 0, 1)
        elif self.shape in ("gabled", "skillion"):
            u = (p @ self.cross - self.low) / max(self.span, 0.05)
            u = np.clip(u, 0, 1)
            frac = 1 - abs(2 * u - 1) if self.shape == "gabled" else 1 - u
        elif self.shape == "flat":
            frac = np.zeros(p.shape[:-1])
        else:
            dist = shapely.distance(self.poly.boundary, shapely.points(p.reshape(-1, 2))).reshape(p.shape[:-1])
            frac = np.clip(dist / max(self.run, 0.05), 0, 1)
            if self.shape == "dome":
                frac = np.sqrt(1 - (1 - frac) ** 2)
        return self.eave + self.rise * frac

    def faces(self):
        p = self.poly
        if not self.rise:
            return [p]
        if self.rectangular_pyramid:
            ring = list(p.exterior.coords)
            return [Polygon([a, b, self.apex]) for a, b in zip(ring[:-1], ring[1:])]
        if self.shape == "gabled":
            at = (self.low + self.high) / 2 * self.cross
            along = np.asarray(p.exterior.coords) @ self.axis
            ridge = LineString([at + (along.min() - 1) * self.axis, at + (along.max() + 1) * self.axis])
            return list(split(p, ridge).geoms)
        if self.shape == "skillion":
            return [p]
        faces = []
        current = p
        bands = (0.18, 0.45, 0.75, 1.0) if self.shape == "dome" else (1.0,)
        for fraction in bands:
            inset = p.buffer(-self.run * fraction, join_style="mitre")
            if inset.is_empty:
                break
            faces.extend(iter_polygons(current.difference(inset)))
            current = inset
        faces.extend(iter_polygons(current))
        return faces

    def add(self, mesh, roof_colour, wall_colour):
        for face in self.faces():
            planar = earcut_polygon(face)
            y = self.height_at(planar)
            points = np.stack([planar[..., 0], y, planar[..., 1]], axis=-1)
            orient(points, (0, 1, 0))
            mesh.add_arrays(points, roof_colour)
        if self.rise and self.shape in ("gabled", "skillion"):
            # Close the gable ends and the tall side of a shed roof above the facade.
            edge = self.poly.boundary
            for face in self.faces():
                for ring in [face.exterior, *face.interiors]:
                    pts = np.asarray(ring.coords)
                    heights = self.height_at(pts)
                    for a, b, ha, hb in zip(pts[:-1], pts[1:], heights[:-1], heights[1:]):
                        mid = shapely.Point(*(a + b) / 2)
                        if max(ha, hb) <= self.eave + 1e-5 or edge.distance(mid) > 1e-5:
                            continue
                        normal = np.array([b[1] - a[1], a[0] - b[0]])
                        if self.poly.contains(shapely.Point(np.asarray(mid.coords[0]) + normal * 1e-4)):
                            normal = -normal
                        a0, b0 = (a[0], self.eave, a[1]), (b[0], self.eave, b[1])
                        a1, b1 = (a[0], ha, a[1]), (b[0], hb, b[1])
                        out = (normal[0], 0, normal[1])
                        if hb > self.eave + 1e-5:
                            mesh.tri(a0, b0, b1, wall_colour, out=out)
                        if ha > self.eave + 1e-5:
                            mesh.tri(a0, b1, a1, wall_colour, out=out)


def texture_arrays(points, colours, two_sided, material, *, roof=False, quads=False, tint=False, window_spacing=None):
    """Project in metres and bake light and tint for PNCK textured triangles."""
    normal = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    horizontal = np.linalg.norm(normal[:, [0, 2]], axis=1)
    vertical = np.column_stack([-normal[:, 2], normal[:, 0]]) / np.maximum(horizontal[:, None], 1e-8)
    vertical[horizontal < 1e-8] = (1, 0)
    u = np.einsum("nvi,ni->nv", points[..., [0, 2]], vertical)
    v = -points[..., 1]
    if roof:
        # Preserve repeat spacing along the slope, even on vertical standing seams.
        slope = np.cross(normal, np.column_stack([vertical[:, 0], np.zeros(len(points)), vertical[:, 1]]))
        slope /= np.maximum(np.linalg.norm(slope, axis=1, keepdims=True), 1e-8)
        v = np.einsum("nvi,ni->nv", points, slope)
    uv = np.stack([u, v], axis=-1) / material["tile_m"]
    if quads:
        low, high = uv.min(axis=1, keepdims=True), uv.max(axis=1, keepdims=True)
        uv = (uv - low) / np.maximum(high - low, 1e-8)
        if window_spacing is not None:
            width = (high[:, 0, 0] - low[:, 0, 0]) * material["tile_m"]
            repeats = np.maximum(1, np.rint(width / window_spacing))
            uv[..., 0] *= repeats[:, None]
    # The binary format allows at most 127 repeats along a single triangle.
    fits = (np.ptp(uv, axis=1) < 126).all(axis=1)
    light = shade(points)
    light[two_sided] = shade(points[two_sided], two_sided=True)
    mean = np.asarray(material["mean_rgb"])
    rgb = colours / np.maximum(mean, 0.01) if tint or material["tint"] else np.ones_like(colours)
    return fits, pack_abgr(rgb * light[:, None, None]), uv


def finish_mesh(mesh, spec, window_colour, roof_faces, *, window_spacing=None):
    points, colours, two = mesh.arrays()
    roof_faces = np.asarray(roof_faces, dtype=bool)
    windows = np.all(np.isclose(colours, window_colour), axis=(1, 2)) & ~roof_faces
    groups = []
    used = np.zeros(len(points), dtype=bool)
    for key, mask in (("roof", roof_faces), ("window", windows), ("wall", ~roof_faces & ~windows)):
        if not mask.any():
            continue
        ids = np.flatnonzero(mask)
        material = spec[key]
        fits, colours_baked, uv = texture_arrays(points[ids], colours[ids], two[ids], material,
                                                  roof=key == "roof", quads=material["per_quad"], tint=spec.get(f"{key}_tint", False),
                                                  window_spacing=window_spacing if key == "window" else None)
        used[ids[fits]] = True
        groups.append((material["id"], points[ids[fits]], colours_baked[fits], uv[fits]))
    _, baked = mesh.bake()
    return points, baked, used, groups
