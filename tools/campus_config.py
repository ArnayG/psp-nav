"""Public campus overrides and campus-specific style defaults."""
from pathlib import Path
import re

import yaml

TOOLS = Path(__file__).resolve().parent
LANDMARK_TYPES = {
    "clock_tower", "bell_tower", "gothic_tower", "dome", "classical_portico",
    "collegiate_gothic_quad", "chapel", "stadium_bowl", "modern_glass_box", "pagoda",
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
    return result


def budgets(row, pack_bytes):
    caps = merge({"pack_bytes": pack_bytes, "near_triangles": 5000, "far_triangles": 700}, row.get("budgets", {}))
    limits = {"pack_bytes": (1, None), "near_triangles": (1, 6000), "far_triangles": (64, 700)}
    for key, (minimum, maximum) in limits.items():
        value = caps[key]
        if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
            raise ValueError(f"invalid campus budget {key}={value!r}")
    return caps


def load_style(profile_id, chain=()):
    if not profile_id:
        return STYLE
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", profile_id) or profile_id in chain:
        raise ValueError(f"invalid campus style inheritance at {profile_id!r}")
    path = TOOLS / "style_profiles" / f"{profile_id}.yaml"
    data = yaml.safe_load(path.read_text()) or {}
    return merge(load_style(data.get("parent"), (*chain, profile_id)), data.get("campus", {}))
