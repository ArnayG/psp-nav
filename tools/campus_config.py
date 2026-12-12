"""Public campus overrides and campus-specific style defaults."""
from functools import lru_cache
from numbers import Real
import os
from pathlib import Path
import re

import yaml
from colours import parse_rgb

TOOLS = Path(__file__).resolve().parent
# PN_CAMPUS_STYLE_DIR: a scratch copy of the profiles for tools/hillclimb.py trials (spawned build workers inherit it)
STYLE_PROFILES = Path(os.environ["PN_CAMPUS_STYLE_DIR"]) if os.environ.get("PN_CAMPUS_STYLE_DIR") else TOOLS / "style_profiles"
ROOF_SHAPES = {"flat", "gabled", "hipped", "dome", "pyramidal", "skillion"}
LANDMARK_TYPES = {
    "clock_tower", "bell_tower", "gothic_tower", "dome", "classical_portico",
    "collegiate_gothic_quad", "chapel", "stadium_bowl", "modern_glass_box", "pagoda",
    "model",     # parameters.model: "<campus>.<name>" in tools/models/campus_<campus>.py
}
STYLE = {
    "default_height_m": 10,
    "building_heights_m": {"garage": 3.5, "garages": 3.5, "shed": 3, "carport": 3, "roof": 4,
                           "house": 7.5, "detached": 7.5, "chapel": 13, "church": 15,
                           "grandstand": 8, "stadium": 17},
    "wall_material": "brick_red", "roof_material": "shingle_arch",
    "window_material": "window_casement", "roof_shape": "flat", "roof_angle": 27,
    "palette": {},
}


def merge(base, override):
    result = dict(base)
    for key, value in override.items():
        current = result.get(key)
        result[key] = merge(current, value) if isinstance(current, dict) and isinstance(value, dict) else value
    return result


def coordinates(value):
    lat, lon = (value["lat"], value["lon"]) if isinstance(value, dict) else value
    lat, lon = float(lat), float(lon)
    if not (-85.05 < lat < 85.05 and -180 < lon < 180):
        raise ValueError("centre is outside the supported tile grid")
    return lat, lon


def campus_row(row, directory):
    path = directory / f"{row['id']}.yaml"
    override = yaml.safe_load(path.read_text()) if path.is_file() else {}
    result = merge(row, override or {})
    for spec in result.get("landmarks", []):
        if spec["osm_type"] not in ("way", "relation") or int(spec["osm_id"]) <= 0:
            raise ValueError(f"invalid landmark OSM reference in {path}")
        if spec["type"] not in LANDMARK_TYPES:
            raise ValueError(f"unknown landmark type {spec['type']!r} in {path}")
        wall = (spec.get("parameters") or {}).get("wall_material")
        if wall is not None and wall not in material_names():
            # build_zone wears a landmark's wall_material only when it names a texture: anything else (an OSM
            # word like "metal", a typo) silently left the campus default brick on the landmark (MSU's Broad)
            raise ValueError(f"unknown landmark wall_material {wall!r} for {spec.get('name', spec['osm_id'])!r} "
                             f"in {path}; valid texture names: {', '.join(sorted(material_names()))}")
    return result


def keep_facade_keys(row):
    """tools/campuses/<id>.yaml `keep_facade: [w/123, r/456, 789]` (a bare number is a way): buildings whose facades
    the near budget cuts only after every other building's (build_zone.campus_budget). -> {(osm_type, id)}."""
    keys = set()
    for ref in row.get("keep_facade") or []:
        text = str(ref)
        kind, _, num = text.rpartition("/")
        kind = {"": "way", "w": "way", "way": "way", "r": "relation", "relation": "relation"}.get(kind)
        if kind is None or not num.isdigit() or int(num) <= 0:
            raise ValueError(f"keep_facade: bad OSM reference {ref!r}")
        keys.add((kind, int(num)))
    return keys


def passage_heights(row):
    """tools/campuses/<id>.yaml `passage_heights: {w/123: 9.0}`: the open height (m over the walk) of the passages
    cut along that OSM path way, where it isn't the usual storey (Blair Arch's vault). -> {way id: metres}."""
    out = {}
    for ref, value in (row.get("passage_heights") or {}).items():
        kind, _, num = str(ref).rpartition("/")
        if kind not in ("", "w", "way") or not num.isdigit() or int(num) <= 0:
            raise ValueError(f"passage_heights: bad OSM way reference {ref!r}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 2.5 <= value <= 25:
            raise ValueError(f"passage_heights: {ref} height {value!r} is outside 2.5-25 m")
        out[int(num)] = float(value)
    return out


def budgets(row, pack_bytes):
    caps = merge({"pack_bytes": pack_bytes, "near_triangles": 5000, "far_triangles": 700}, row.get("budgets", {}))
    limits = {"pack_bytes": (1, None), "near_triangles": (1, 6000), "far_triangles": (64, 700)}
    for key, (minimum, maximum) in limits.items():
        value = caps[key]
        if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
            raise ValueError(f"invalid campus budget {key}={value!r}")
    return caps


# ------------------------------------------------------------------ campus style schema (review 4 #17)
# The effective (merged) `campus` block every university zone builds from: docs/CAMPUS_STYLES.md.
# Bounds are generous sanity limits, not taste: they catch typos (14 -> 140 is allowed, 1400 is not).
MATERIAL_FIELDS = ("wall_material", "roof_material", "window_material", "flat_roof_material")
COLOUR_FIELDS = ("wall_colour", "roof_colour", "flat_roof_colour", "trim_colour")
NUMBER_FIELDS = {                   # field: (minimum, maximum)
    "default_height_m": (0.5, 600), "roof_angle": (0, 80), "modern_after": (1000, 3000),
    "pitched_max_levels": (0, 200), "pitched_max_height_m": (0, 600), "pitched_max_area_m2": (0, 1e7),
    "historic_share": (0, 1), "wall_tone_var": (0, 0.5), "roof_tone_var": (0, 0.5),
    "tree_density_per_ha": (0, 2000), "tree_cap": (0, 100_000),
}
MAPPING_FIELDS = ("building_heights_m", "palette", "ground_materials", "trees", "wall_aliases", "roof_aliases",
                  "material_colours", "historic_roof_shapes", "wall_mottle", "facade_params", "roof_dormers")
MOTTLE_KEYS = {"amp": (0, 0.5), "warm": (0, 0.5), "scale_m": (0.5, 100)}     # campus_buildings.mottle
DORMER_KEYS = {"spacing_m": (2.5, 30), "width_m": (0.6, 4), "min_rise_m": (1, 12)}    # campus_kit.dormers
FACADE_CLASSES = ("gothic", "georgian", "beaux_arts", "modern", "brutalist", "curtain", "plain")   # campus_facade
FACADE_PARAMS = {"win_w": (0.2, 10), "win_h": (0.2, 20), "spacing": (0.5, 30), "win_frac": (0.1, 1), "cornice": (0, 5)}
GROUND_KEYS = {"terrain", "lawn", "gravel", "brick", "footway", "path", "plaza", "pavers", "sidewalk", "campus_concrete"}
STYLE_FIELDS = {*STYLE, *MATERIAL_FIELDS, *COLOUR_FIELDS, *NUMBER_FIELDS, *MAPPING_FIELDS, "roof_shape", "wall_mix",
                "canopy_tint"}


@lru_cache(maxsize=1)
def material_names():
    """The world texture set's material names (tools/textures/world/materials.yaml)."""
    path = TOOLS / "textures" / "world" / "materials.yaml"
    return frozenset(entry["name"] for entry in yaml.safe_load(path.read_text())["materials"])


@lru_cache(maxsize=1)
def tree_kinds():
    from models import trees
    return frozenset(trees._KINDS)


def valid_colour(value):
    if not isinstance(value, str):
        return False
    try:
        parse_rgb(value)
    except ValueError:
        return False
    return True


def validate_style(style, where="campus style"):
    """Check an effective campus style; raise ValueError naming `where` and the offending field."""
    def fail(field, message):
        raise ValueError(f"{where}: {field}: {message}")

    def number(field, value, minimum, maximum, integer=False):
        if isinstance(value, bool) or not isinstance(value, Real) or (integer and int(value) != value):
            fail(field, f"expected a{'n integer' if integer else ' number'}, got {value!r}")
        if not minimum <= value <= maximum:
            fail(field, f"{value!r} is outside [{minimum}, {maximum}]")

    def material(field, value):
        if not isinstance(value, str) or value not in material_names():
            fail(field, f"unknown material {value!r} (tools/textures/world/materials.yaml)")

    def colour(field, value):
        if not valid_colour(value):
            fail(field, f"invalid colour {value!r}")

    if not isinstance(style, dict):
        fail("campus", f"expected a mapping, got {type(style).__name__}")
    unknown = sorted(str(k) for k in style if k not in STYLE_FIELDS)
    if unknown:
        fail(unknown[0], "unknown campus style field (docs/CAMPUS_STYLES.md)")
    for field in MAPPING_FIELDS:
        if field in style and style[field] is not None and not isinstance(style[field], dict):
            fail(field, f"expected a mapping, got {type(style[field]).__name__}")
        for key in (style.get(field) or {}):
            if not isinstance(key, str):
                fail(f"{field}.{key!r}", "keys must be strings")
    for field in MATERIAL_FIELDS:
        if field in style:
            material(field, style[field])
    for field in COLOUR_FIELDS:
        if field in style and style[field] is not None:
            colour(field, style[field])
    for field, (minimum, maximum) in NUMBER_FIELDS.items():
        if field in style:
            number(field, style[field], minimum, maximum, integer=field == "tree_cap")
    if style.get("roof_shape") not in ROOF_SHAPES:
        fail("roof_shape", f"unknown roof shape {style.get('roof_shape')!r} (one of {sorted(ROOF_SHAPES)})")
    for kind, value in (style.get("building_heights_m") or {}).items():
        number(f"building_heights_m.{kind}", value, 0.5, 600)
    for kind, value in (style.get("palette") or {}).items():
        colour(f"palette.{kind}", value)
    for key, value in (style.get("ground_materials") or {}).items():
        if key not in GROUND_KEYS:
            fail(f"ground_materials.{key}", f"unknown ground surface (one of {sorted(GROUND_KEYS)})")
        material(f"ground_materials.{key}", value)
    for kind, value in (style.get("trees") or {}).items():
        if kind not in tree_kinds():
            fail(f"trees.{kind}", "unknown tree kind (tools/models/trees.py)")
        number(f"trees.{kind}", value, 0, 1000)
    for field in ("wall_aliases", "roof_aliases"):
        for name, value in (style.get(field) or {}).items():
            material(f"{field}.{name}", value)
    for name, value in (style.get("material_colours") or {}).items():
        material(f"material_colours.{name}", name)
        colour(f"material_colours.{name}", value)
    for shape, value in (style.get("historic_roof_shapes") or {}).items():
        if shape not in ROOF_SHAPES:
            fail(f"historic_roof_shapes.{shape}", f"unknown roof shape (one of {sorted(ROOF_SHAPES)})")
        number(f"historic_roof_shapes.{shape}", value, 0, 1000)
    if style.get("canopy_tint") is not None:       # build_zone: rgb multiplier on every tree colour
        tint = style["canopy_tint"]
        if not isinstance(tint, (list, tuple)) or len(tint) != 3:
            fail("canopy_tint", f"expected [r, g, b] multipliers, got {tint!r}")
        for i, value in enumerate(tint):
            number(f"canopy_tint[{i}]", value, 0.3, 1.5)
    for key, value in (style.get("wall_mottle") or {}).items():
        if key not in MOTTLE_KEYS:
            fail(f"wall_mottle.{key}", f"unknown field (one of {sorted(MOTTLE_KEYS)})")
        number(f"wall_mottle.{key}", value, *MOTTLE_KEYS[key])
    for key, value in (style.get("roof_dormers") or {}).items():
        if key not in DORMER_KEYS:
            fail(f"roof_dormers.{key}", f"unknown field (one of {sorted(DORMER_KEYS)})")
        number(f"roof_dormers.{key}", value, *DORMER_KEYS[key])
    for cls, params in (style.get("facade_params") or {}).items():
        if cls not in FACADE_CLASSES:
            fail(f"facade_params.{cls}", f"unknown facade class (one of {list(FACADE_CLASSES)})")
        if not isinstance(params, dict):
            fail(f"facade_params.{cls}", f"expected a mapping, got {type(params).__name__}")
        for key, value in params.items():
            if key == "bay":                 # the class's level-1 bay tile (tools/textures/make_facade_tiles.py)
                if not isinstance(value, str) or not value.startswith("bay_"):
                    fail(f"facade_params.{cls}.bay", f"expected a bay_* facade tile, got {value!r}")
                material(f"facade_params.{cls}.bay", value)
                continue
            if key not in FACADE_PARAMS:
                fail(f"facade_params.{cls}.{key}", f"unknown field (one of {sorted([*FACADE_PARAMS, 'bay'])})")
            number(f"facade_params.{cls}.{key}", value, *FACADE_PARAMS[key])
    mix = style.get("wall_mix")
    if mix is not None and not isinstance(mix, list):
        fail("wall_mix", f"expected a list, got {type(mix).__name__}")
    for i, entry in enumerate(mix or []):
        field = f"wall_mix[{i}]"
        if not isinstance(entry, dict):
            fail(field, f"expected a mapping, got {type(entry).__name__}")
        extra = sorted(str(k) for k in entry if k not in ("material", "colour", "weight"))
        if extra:
            fail(f"{field}.{extra[0]}", "unknown wall_mix field")
        material(f"{field}.material", entry.get("material"))
        if entry.get("colour") is not None:
            colour(f"{field}.colour", entry["colour"])
        number(f"{field}.weight", entry.get("weight", 0), 0, 1000)
    return style


def _read_profile(profile_id):
    path = STYLE_PROFILES / f"{profile_id}.yaml"
    if not path.is_file():
        raise ValueError(f"campus style {profile_id!r}: no profile {path}")
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise ValueError(f"campus style {profile_id!r}: malformed YAML in {path}: {exc}") from None
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise ValueError(f"campus style {profile_id!r}: {path} must be a mapping")
    parent = data.get("parent")
    if parent is not None and not isinstance(parent, str):
        raise ValueError(f"campus style {profile_id!r}: parent: expected a profile id, got {parent!r}")
    block = data.get("campus") or {}
    if not isinstance(block, dict):
        raise ValueError(f"campus style {profile_id!r}: campus: expected a mapping, got {type(block).__name__}")
    return parent, block


def load_style(profile_id, chain=()):
    """The effective campus style for a profile: builder defaults < parent chain < the profile's `campus`
    block. Each level is validated as it is merged, so an error names the profile that introduced it."""
    if not profile_id:
        return STYLE
    if not isinstance(profile_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", profile_id) or profile_id in chain:
        raise ValueError(f"invalid campus style inheritance at {profile_id!r}")
    parent, block = _read_profile(profile_id)
    style = merge(load_style(parent, (*chain, profile_id)), block)
    via = f" (inherited by {' <- '.join(reversed(chain))})" if chain else ""
    return validate_style(style, f"campus style {profile_id!r}{via}")
