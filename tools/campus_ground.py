"""Campus-specific OSM surfaces and field markings."""
import math

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from campus_buildings import axes
from zone_style import parse_len

PATHS = {"footway", "pedestrian", "path", "cycleway", "track", "bridleway", "steps"}
SURFACES = {
    "asphalt": "campus_asphalt", "concrete": "campus_concrete", "paving_stones": "pavers",
    "sett": "pavers", "cobblestone": "pavers", "brick": "pavers",
    "gravel": "campus_gravel", "fine_gravel": "campus_gravel", "compacted": "campus_gravel",
    "grass": "lawn_paint", "ground": "path", "dirt": "path",
}
SURFACE_PALETTE = {
    "campus_asphalt": "#62666A", "campus_concrete": "#C4C0B6",
    "campus_gravel": "#B3A690", "pitch_line": "#F1F0E6", "lawn_paint": "#659748",
}


def surface(tags, default):
    return SURFACES.get(tags.get("surface"), default)


def stream_width(tags):
    natural = {"stream": 1.5, "river": 12, "canal": 6, "ditch": 1.2}
    kind = tags.get("waterway")
    if kind not in natural or tags.get("tunnel") not in (None, "no") or tags.get("covered") == "yes":
        return None
    value = parse_len(tags.get("width"))
    return value if value is not None and 0.4 <= value <= 80 else natural[kind]


def path(tags, key, width):
    if tags.get("highway") in PATHS:
        key = surface(tags, key)
        mapped = parse_len(tags.get("width"))
        if mapped is not None and 0.5 <= mapped <= 15:
            width = mapped
    return key, width


def field_markings(poly, sport):
    if poly.area < 90:
        return []
    axis, _ = axes(poly)
    angle = math.degrees(math.atan2(axis[1], axis[0]))
    c = poly.centroid
    local = affinity.rotate(poly, -angle, origin=c)
    w, s, e, n = local.bounds
    w, e = w + 0.6, e - 0.6
    s, n = s + 0.6, n - 0.6
    if e - w < 5 or n - s < 4:
        return []
    x, z = (w + e) / 2, (s + n) / 2
    data = [LineString([(w, s), (e, s), (e, n), (w, n), (w, s)])]
    if sport == "american_football":
        for q in np.linspace(w, e, 13)[1:-1]:
            data.append(LineString([(q, s), (q, n)]))
    elif sport in ("soccer", "football", "basketball", "tennis", "rugby", "hockey"):
        data.append(LineString([(x, s), (x, n)]))
        if sport in ("soccer", "football", "basketball"):
            data.append(Point(x, z).buffer(min(9.15 if sport != "basketball" else 1.8, (n - s) * 0.19), quad_segs=8).boundary)
        if sport in ("soccer", "football"):
            depth = min(16.5, (e - w) * 0.18)
            half = min(20.16, (n - s) * 0.32)
            for side, direction in ((w, 1), (e, -1)):
                data.append(LineString([(side, z - half), (side + direction * depth, z - half),
                                        (side + direction * depth, z + half), (side, z + half)]))
        if sport == "tennis":
            for q in (x - (e - w) * 0.25, x + (e - w) * 0.25):
                data.append(LineString([(q, s + 0.8), (q, n - 0.8)]))
            data.append(LineString([(w, s + 0.8), (e, s + 0.8)]))
            data.append(LineString([(w, n - 0.8), (e, n - 0.8)]))
    return [affinity.rotate(unary_union(data).buffer(0.07, cap_style="flat", join_style="mitre"),
                            angle, origin=c).intersection(poly)]
