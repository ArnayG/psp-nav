"""OSM building parts, roofs, facade finishes and campus landmark classification."""
import math
from functools import lru_cache

import numpy as np
from PIL import ImageColor
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import split, unary_union
import yaml

import building_class
import campus_config
from zone_common import earcut_polygon, face_fit_uv, fit_metres, orient, pack_abgr, shade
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
    # campus style tiles (tools/textures/make_campus_tiles.py)
    "limestone_ashlar": "#D6CFBF", "gothic_rubble": "#9E9383", "brick_flemish": "#9A5440",
    "concrete_board": "#B3AFA6", "precast_panel": "#C9C5BC", "rusticated_stone": "#C8C0B0",
    "copper_roof": "#6E9C88", "membrane_roof": "#A9A7A2", "marble_panel": "#E2D2C8",
}
ROOF_SHAPES = campus_config.ROOF_SHAPES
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


def merge_model_parts(features, model_keys):
    """A campus landmark model (yaml `type: model`) draws its whole building: the OSM building:parts of that
    building would out-height or overlap it and bury its roof, windows and towers (JHU Gilman Hall's 16 parts).
    The pinned record stands on the building's full outline and the building's other parts are dropped. A pin
    on one particular building:part (UMass Du Bois's tower over its plaza base) keeps that part and its siblings.
    Where the parts tile the outline, collect_buildings hands the outline to its largest part: that record then
    wears the building's own tags (`landmark_tags`), not the part's height, roof:shape and material (Penn State
    Old Main's 20 m brick skillion strip w/387272873 came out as a red-brick range over the stone model). Parts
    with no parent (the building itself is also tagged building:part) that lie inside a model's outline go too.
    features: collect_buildings output; model_keys: {(osm_type, id)} of the model pins.
    -> (features, [dropped part keys])"""
    model_keys = set(model_keys)

    def whole_pin(f):                     # pinned on the building (its outline, relation or the part that
        own = osm_key(f) in model_keys    # absorbed the outline), not on one chosen building:part
        alias = bool(set(map(tuple, f.get("aliases", []))) & model_keys)
        return alias or (own and "parent" not in f)
    owners = {tuple(f["parent"]) if "parent" in f else osm_key(f) for f in features if whole_pin(f)}
    # parts the spatial match left without a parent because the building itself is also tagged building:part
    # (NYU Bobst's rooftop parts, USC Mudd Hall's tower part): inside a model's outline they go too
    outlines = [f.get("outline") if "outline" in f else f.get("base_outline", f["xz"]) for f in features
                if whole_pin(f)]
    tree = shapely.STRtree(outlines) if outlines else None

    def inside_model(f):
        if tree is None or "parent" in f or "building:part" not in f["tags"] or whole_pin(f):
            return False
        g = f["xz"]
        return any(g.intersection(outlines[i]).area >= 0.8 * g.area for i in tree.query(g, predicate="intersects"))
    out, dropped = [], []
    for f in features:
        if inside_model(f):
            dropped.append(osm_key(f))
        elif whole_pin(f):
            whole = f.get("outline") if "outline" in f else f.get("base_outline", f["xz"])
            rec = dict(f, xz=whole, outline=whole)
            if f.get("aliases") and "landmark_tags" in f and "building:part" in f["tags"]:
                rec["tags"] = dict(f["landmark_tags"])      # the absorbed outline's tags, not its largest part's
            out.append(rec)
        elif "parent" in f and tuple(f["parent"]) in owners:
            dropped.append(osm_key(f))
        else:
            out.append(f)
    return out, dropped


LANDMARK_FINISH = ("wall_material", "wall_colour", "roof_colour")


def landmark_owners(features, pins):
    """{outline key: pin} of the pinned landmark buildings, keyed so their building:parts (`parent`) find it:
    a pin on the outline, on its relation (alias) or on the part that absorbed the outline."""
    owners = {}
    for f in features:
        pin = next((pins[k] for k in [osm_key(f), *map(tuple, f.get("aliases", []))] if k in pins), None)
        if pin is not None:
            owners.setdefault(tuple(f["parent"]) if "parent" in f else osm_key(f), pin)
    return owners


def part_finish(feature, owners):
    """A building:part of a pinned landmark wears that landmark's yaml finish (wall_material, wall_colour,
    roof_colour): the procedural types (classical_portico and friends) keep the OSM parts, whose roofs would
    otherwise show the campus flat-roof grey over the landmark's own roof colour (Hill Auditorium's 4 parts read
    grey over its red tile). -> parameters dict ({} if none)"""
    pin = owners.get(tuple(feature["parent"])) if "parent" in feature else None
    lp = (pin or {}).get("parameters") or {}
    return {k: lp[k] for k in LANDMARK_FINISH if lp.get(k)}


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


LEVELS_ROOF_MAX_M = 9.0


def levels_roof_rise(poly, finish, src):
    """Metres to add on top of a building whose height came only from building:levels (OSM counts the storeys
    below the roof): the rise its pitched roof will take, so the roof sits on the levels instead of eating them
    (Penn's Quad: five levels, 16 m, under a 45-degree gable 9 m high, showed two storeys of wall). A mapped
    roof:height is already in the height; flat roofs add nothing; capped at LEVELS_ROOF_MAX_M."""
    if src != "osm_levels" or finish.get("roof_height") is not None or finish.get("shape") in (None, "flat"):
        return 0.0
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda p: p.area)
    try:
        rise = Roof(poly, 0.0, 1e4, finish).rise
    except Exception:
        return 0.0
    return float(min(max(rise, 0.0), LEVELS_ROOF_MAX_M))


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


# OSM colour *names* (roof:colour=black/red/blue) are what a mapper saw, not a paint chip: pure CSS black/red/blue
# rendered as void-black and signal-red roofs (UGA, compare_final). Names map to weathered real-world tones.
NAMED_COLOURS = {"black": "#3B3C3E", "red": "#9A4A3B", "darkred": "#7E3B30", "blue": "#566A7C", "darkblue": "#3F4E5E",
                 "navy": "#3F4E5E", "green": "#5E7A5A", "darkgreen": "#4A5E47", "white": "#DEDCD5", "yellow": "#C9B46A",
                 "orange": "#B8693F", "brown": "#6E5242", "maroon": "#6E3A32", "purple": "#6A5A6E", "silver": "#AEB0B0",
                 "gray": "#8A8B8C", "darkgray": "#5E6062", "lightgray": "#B8B8B4", "beige": "#CFC2A4",
                 "lightbrown": "#9C7E62", "lightgreen": "#86A07C", "tan": "#B9A283", "cream": "#E3DCC8"}


def colour(value, fallback):
    try:
        name = str(value).strip().lower().replace("grey", "gray").replace(" ", "").replace("_", "")
        return np.asarray(ImageColor.getrgb(NAMED_COLOURS.get(name, name))[:3], float) / 255
    except ValueError:
        return np.asarray(ImageColor.getrgb(fallback), float) / 255


MODERN_TYPES = {"parking", "garage", "garages", "industrial", "warehouse", "hospital", "stadium", "sports_hall",
                "sports_centre", "retail", "commercial", "office", "greenhouse", "service", "transportation"}
MODERN_MATERIALS = {"glass", "concrete", "metal", "steel", "glass_curtain", "concrete_board", "precast_panel"}


def _unit(key, salt):
    """Deterministic per-building value in [0, 1) (the OSM id keyed hash used for finishes)."""
    return ((int(key) * 2654435761 + salt * 40503) % 1000003) / 1000003.0


def _vary(rgb, key, amount):
    """Per-building tone: brightness within +-amount, a slight per-channel drift (hue/warmth) of a third of it."""
    k = 1.0 + (2 * _unit(key, 1) - 1) * amount
    drift = np.array([(2 * _unit(key, c) - 1) * amount / 3 for c in (2, 3, 4)])
    return np.clip(np.asarray(rgb, float) * k * (1 + drift), 0, 1)


def is_modern(tags, style, height=None, area=None):
    """Modern / tall / very large / service building (flat roof, modern wall materials)."""
    year = parse_len(str(tags.get("start_date", tags.get("building:start_date", ""))).strip()[:4])
    levels = parse_len(tags.get("building:levels"))
    return (tags.get("building") in MODERN_TYPES
            or str(tags.get("building:material", "")).lower() in MODERN_MATERIALS
            or (year is not None and year >= float(style.get("modern_after", 1950)))
            or (levels is not None and levels >= float(style.get("pitched_max_levels", 6)))
            or (height is not None and height > float(style.get("pitched_max_height_m", 24)))
            or (area is not None and area > float(style.get("pitched_max_area_m2", 5000))))


def mixed_wall(tags, style, key, height=None, area=None):
    """(material, colour) for an untagged building from the campus's `wall_mix` ([{material, colour, weight}]):
    modern buildings draw from its modern materials, older ones from the rest. None without a mix."""
    mix = [m for m in (style.get("wall_mix") or []) if m.get("material") in materials() and float(m.get("weight", 0)) > 0]
    if not mix:
        return None
    modern = is_modern(tags, style, height)          # (footprint size alone flattens a roof, not its walls)
    modern_campus = style.get("wall_material") in MODERN_MATERIALS     # concrete campuses: old buildings are concrete too
    pool = mix if modern or modern_campus else [m for m in mix if m["material"] not in MODERN_MATERIALS] or mix
    weight = [float(m["weight"]) * (3.0 if modern and m["material"] in MODERN_MATERIALS else 1.0) for m in pool]
    u, acc = _unit(key, 8) * sum(weight), 0.0
    for m, w in zip(pool, weight):
        acc += w
        if u < acc:
            return m["material"], m.get("colour")
    return pool[-1]["material"], pool[-1].get("colour")


def historic_roof(tags, style, key, height=None, area=None):
    """Roof shape for a building OSM gives none: a pitched shape from the campus's `historic_roof_shapes` mix for
    older-looking low buildings, flat for modern / tall / very large / service buildings (docs/CAMPUS_STYLES.md)."""
    mix = style.get("historic_roof_shapes")
    if not mix:
        return style["roof_shape"]
    if float(mix.get("flat", 0)) >= 1.0:       # a site profile can declare its older buildings flat too
        return "flat"
    if is_modern(tags, style, height, area) or _unit(key, 5) >= float(style.get("historic_share", 1.0)):
        return "flat"
    total = max(1.0, sum(max(float(w), 0.0) for w in mix.values()))   # weights below 1 leave the rest flat
    u, acc = _unit(key, 6) * total, 0.0
    for shape, w in mix.items():
        acc += max(float(w), 0.0)
        if u < acc and shape in ROOF_SHAPES:
            return shape
    return "flat"


def finish(tags, style, landmark=None, *, key=0, height=None, area=None):
    style = building_class.style_for(tags, style)   # per-building archetype knobs (tools/building_class.py)

    def choose(raw, default, aliases):
        def resolve(name):
            key = str(name).strip().lower()
            return aliases.get(key, key)
        selected = resolve(raw)
        return selected if selected in materials() else resolve(default)

    # a campus style can re-point OSM material names at its own tiles (`wall_aliases`, `roof_aliases`),
    # e.g. brick -> brick_flemish at Harvard, stone -> gothic_rubble at Princeton (docs/CAMPUS_STYLES.md)
    wall_aliases = {**WALL_MATERIAL, **(style.get("wall_aliases") or {})}
    roof_aliases = {**ROOF_MATERIAL, **(style.get("roof_aliases") or {})}
    wall = choose(tags.get("building:material"), "glass" if landmark == "modern_glass_box" else style["wall_material"], wall_aliases)
    roof = choose(tags.get("roof:material"), style["roof_material"], roof_aliases)
    window = style["window_material"]
    wall_default = COLOURS.get(wall, "#BAB5AB")
    roof_default = COLOURS.get(roof, "#777470")
    wall_profile = None if landmark == "modern_glass_box" and not tags.get("building:material") else style.get("wall_colour")
    if tags.get("building:material") and wall != choose(None, style["wall_material"], wall_aliases):
        # OSM says another material than the campus's main one: use that material's own colour, not the profile's
        wall_profile = (style.get("material_colours") or {}).get(wall)
    elif not tags.get("building:material") and landmark != "modern_glass_box":
        picked = mixed_wall(tags, style, key, height, area)
        if picked is not None:                 # the campus's wall mix: brick halls next to stone and concrete
            wall, wall_profile = picked[0], picked[1] or COLOURS.get(picked[0])
            wall_default = COLOURS.get(wall, "#BAB5AB")
    # landmarks keep the campus default (their parametric detail sits on it); others follow the historic mix
    shape = tags.get("roof:shape") or (style["roof_shape"] if landmark else historic_roof(tags, style, key, height, area))
    shape = {"gable": "gabled", "hip": "hipped"}.get(shape, shape)
    if shape not in ROOF_SHAPES:
        shape = style["roof_shape"]
    roof_colour = style.get("roof_colour")
    if shape == "flat" and style.get("flat_roof_material") and not tags.get("roof:material"):
        # flat roofs get the campus's membrane/gravel tile and colour instead of its pitched-roof slate/tile
        roof = choose(None, style["flat_roof_material"], roof_aliases)
        roof_default = COLOURS.get(roof, "#9C9890")
        roof_colour = style.get("flat_roof_colour", roof_colour)
    wall_col = colour(tags.get("building:colour", wall_profile), wall_default)
    roof_col = colour(tags.get("roof:colour", roof_colour), roof_default)
    if "building:colour" not in tags:          # per-building tone within the campus palette
        wall_col = _vary(wall_col, key, float(style.get("wall_tone_var", 0.08)))
    if "roof:colour" not in tags:
        roof_col = _vary(roof_col, int(key) + 17, float(style.get("roof_tone_var", 0.10)))
    return {
        "wall": materials()[wall], "roof": materials()[roof], "window": materials()[window],
        "wall_col": wall_col,
        "roof_col": roof_col,
        "wall_tint": "building:colour" in tags or wall_profile is not None,
        "roof_tint": "roof:colour" in tags or roof_colour is not None,
        "shape": shape, "roof_height": parse_len(tags.get("roof:height")),
        "roof_angle": parse_len(tags.get("roof:angle")) or float(style["roof_angle"]),
        "across": tags.get("roof:orientation") == "across", "direction": parse_len(tags.get("roof:direction")),
        "trim_colour": style.get("_arch_trim"),      # None unless an archetype set it
        "gable_end": tags.get("roof:gable_end"),     # "stepped": crow-stepped end parapets (campus osm_edits)
        "wall_gables": parse_len(tags.get("roof:wall_gables")),   # cross gables out of the long walls every N m
        "facade_params": style.get("facade_params"),  # campus window proportions per facade class (campus_facade)
        "mottle": style.get("wall_mottle"),            # campus wall mottling (finish_mesh): {amp, warm, scale_m}
        "dormers": style.get("roof_dormers"),          # campus dormers on pitched roofs (campus_kit.dormers)
    }


def mottle(points, colours, params):
    """Vertex-colour mottling of a stone wall (Boston College's grey-brown puddingstone granite): smooth noise in
    world position varies each vertex's lightness by +-amp and shifts it warm (brown) or cool (grey) by +-warm,
    so neighbouring wall quads and storeys differ the way a patchwork of stones does. Deterministic, no triangles.
    points, colours: (n, 3, 3) -> colours (n, 3, 3)"""
    amp, warm = float(params.get("amp", 0.08)), float(params.get("warm", 0.05))
    k = 2 * math.pi / max(0.5, float(params.get("scale_m", 4.0)))
    x, y, z = points[..., 0] * k, points[..., 1] * k, points[..., 2] * k
    light = (np.sin(x * 1.00 + y * 1.71 + 0.3) + np.sin(z * 1.31 - y * 0.93 + 1.1) + np.sin((x + z) * 0.67 + y * 0.57 + 2.3)) / 3
    tone = (np.sin(x * 0.53 - z * 0.81 + y * 1.13 + 0.7) + np.sin(z * 0.61 + x * 0.29 - y * 0.77 + 2.9)) / 2
    out = colours * (1 + amp * light)[..., None]
    out = out + (warm * tone)[..., None] * np.array([1.0, 0.25, -1.25]) * colours.mean(axis=-1, keepdims=True)
    return np.clip(out, 0, 1)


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


def texture_arrays(points, colours, two_sided, material, *, roof=False, quads=False, tint=False, window_spacing=None,
                   v_spacing=None):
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
    fit = None
    if quads and v_spacing is not None:     # level-1 bay tiles: the building's own bay width and storey
        fit = (window_spacing or material["tile_m"], v_spacing)
    elif not roof and material.get("fit") == "bays":   # curtain-wall panels on a plain wall
        fit = fit_metres(material)
    if fit is not None:
        # whole bays x storeys over each wall FACE (zone_common.face_fit_uv), not per triangle: a face split by a gable,
        # a stepped base or a party-wall cut keeps one mapping, and no window is cut at a corner, the plinth or eave
        uv = face_fit_uv(points, *fit)
    elif quads:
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


def finish_mesh(mesh, spec, window_colour, roof_faces, *, window_spacing=None, trim_colour=None, base_colour=None,
                plain_colours=(), bay_colour=None, bay_spacing=None, bay_floor=None):
    """Texture a building mesh by colour: roof faces, windows, then (campus facades, tools/campus_facade.py) trim
    (spec['trim']) and rusticated base (spec['base']) faces, faces in `plain_colours` left untextured (doors), and
    everything else on the wall tile."""
    points, colours, two = mesh.arrays()
    roof_faces = np.asarray(roof_faces, dtype=bool)
    windows = np.all(np.isclose(colours, window_colour), axis=(1, 2)) & ~roof_faces
    taken = roof_faces | windows
    masks = [("roof", roof_faces), ("window", windows)]
    if bay_colour is not None and spec.get("bay") is not None:     # level-1 bay quads (u = bays, v = storeys)
        mask = np.all(np.isclose(colours, bay_colour, atol=1e-3), axis=(1, 2)) & ~taken
        masks.append(("bay", mask))
        taken |= mask
    for colour_, key in ((trim_colour, "trim"), (base_colour, "base")):
        if colour_ is not None and spec.get(key) is not None:
            mask = np.all(np.isclose(colours, colour_, atol=2e-3), axis=(1, 2)) & ~taken
            masks.append((key, mask))
            taken |= mask
    for colour_ in plain_colours:
        taken |= np.all(np.isclose(colours, colour_, atol=2e-3), axis=(1, 2))
    masks.append(("wall", ~taken))
    groups = []
    used = np.zeros(len(points), dtype=bool)
    for key, mask in masks:
        if not mask.any():
            continue
        ids = np.flatnonzero(mask)
        material = spec[key]
        cols = colours[ids]
        if spec.get("mottle") and key in ("wall", "bay"):    # tinted stone: the patchwork rides on the tint
            cols = mottle(points[ids], cols, spec["mottle"])
        fits, colours_baked, uv = texture_arrays(points[ids], cols, two[ids], material,
                                                  roof=key == "roof", quads=material["per_quad"],
                                                  tint=spec.get(f"{key}_tint", key in ("trim", "base", "bay")),
                                                  window_spacing=bay_spacing if key == "bay" else
                                                  window_spacing if key == "window" else None,
                                                  v_spacing=bay_floor if key == "bay" else None)
        used[ids[fits]] = True
        groups.append((material["id"], points[ids[fits]], colours_baked[fits], uv[fits]))
    _, baked = mesh.bake()
    return points, baked, used, groups
