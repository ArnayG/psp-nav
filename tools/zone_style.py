"""Palette and OSM tag classification for 3D zones (stylised California campus look)."""
import math

from zone_common import hexrgb

PAL = {
    # terrain landcover (vertex colours of the terrain mesh)
    "ground":      hexrgb("#A3A46C"),   # default campus ground: olive / mixed lawn + dirt
    "dry_grass":   hexrgb("#C4A75E"),   # golden California hills
    "dirt":        hexrgb("#A88A60"),
    "lawn":        hexrgb("#6E9E45"),
    "park":        hexrgb("#76A24C"),
    "wood":        hexrgb("#557A3A"),
    "scrub":       hexrgb("#8A8C52"),
    "sand":        hexrgb("#D4C08E"),
    "farmland":    hexrgb("#B3A465"),
    "urban":       hexrgb("#A8A28A"),
    "lakebed":     hexrgb("#B39A6E"),   # Lake Lagunita: a dry, dull tan bowl (S5: reads apart from the golden hills)
    # ground paint
    "road":        hexrgb("#5B5D61"),
    "road_minor":  hexrgb("#6B6D70"),
    "parking":     hexrgb("#727477"),
    "footway":     hexrgb("#D9CFBC"),
    "cycleway":    hexrgb("#76787B"),   # asphalt bike paths (darker than the concrete walks)
    "path":        hexrgb("#CBB990"),   # decomposed granite paths
    "plaza":       hexrgb("#D9C9A6"),   # sandstone plaza
    "pitch":       hexrgb("#5E9C46"),
    "court":       hexrgb("#4F8A62"),   # hard tennis courts (Stanford: DecoTurf): green surround ...
    "court_play":  hexrgb("#3E6FA6"),   # ... blue playing area
    "pitch_sand":  hexrgb("#D8C59C"),   # sand volleyball
    "track":       hexrgb("#B0553F"),
    "oval_lawn":   hexrgb("#69A840"),
    "flowers":     hexrgb("#C2302A"),
    "water":       hexrgb("#4C86B8"),
    "pool":        hexrgb("#4FA6D0"),
    # buildings
    "sandstone":   hexrgb("#D9C3A0"),
    "stucco":      hexrgb("#E4D6BC"),
    "tile_roof":   hexrgb("#B5523B"),
    "flat_roof":   hexrgb("#9C9890"),
    # trees
    "trunk":       hexrgb("#6B4E34"),
    "palm_trunk":  hexrgb("#8C7656"),
    "leaf":        hexrgb("#4C7A34"),
    "leaf2":       hexrgb("#5C8A3A"),
    "conifer":     hexrgb("#3E6634"),
    "frond":       hexrgb("#5E8C3A"),
    "oak":         hexrgb("#3F5A2C"),   # dark coast live oak clumps on the golden hills
    # ground decals
    "curb":        hexrgb("#C9C4B8"),
    "road_line":   hexrgb("#E2B93B"),   # double yellow centre line
    "lane_line":   hexrgb("#E8E6DE"),
    "crosswalk":   hexrgb("#ECEAE2"),
    "stall_line":  hexrgb("#E4E2DA"),
    "oil_stain":   hexrgb("#4C4B4A"),   # drips in parking stalls / on driveways (zone_decals)
    "chalk_pink":  hexrgb("#E890B0"),   # sidewalk chalk on Stanford's plazas
    "chalk_blue":  hexrgb("#8CBDEB"),
    "chalk_yellow": hexrgb("#F2D46A"),
    "leaf_litter": hexrgb("#B09A58"),   # dry oak leaves under broadleaf trees
    # suburb paint (unused by Stanford)
    "driveway":    hexrgb("#BDB9AE"),
    "pavers":      hexrgb("#8D8A85"),          # grey concrete-paver driveways
    "water_edge":  hexrgb("#3C6577"),          # shallow, darker rim of retention ponds
    "pond_bank":   hexrgb("#5E9A3E"),          # lush mown grass on pond banks
    "sidewalk":    hexrgb("#CCC8BE"),
    "pool_deck":   hexrgb("#D8CDB4"),
    "island":      hexrgb("#5E9A3C"),   # roundabout island lawn
    "mulch":       hexrgb("#6B4A33"),
    "apron":       hexrgb("#9A6650"),   # brick / stamped-concrete truck apron
    "golf_fairway": hexrgb("#6BAE45"),
    "golf_rough":  hexrgb("#5E9A3E"),
    "golf_green":  hexrgb("#74BD4E"),
    "golf_tee":    hexrgb("#6CB248"),
    "bunker":      hexrgb("#E2D3A6"),
}
NEUTRAL_WALLS = [hexrgb(h) for h in ("#CFCAC0", "#BDB8AE", "#D8D2C4", "#C4BBA9", "#E0DCD2", "#B4AEA4")]
NEUTRAL_ROOFS = [hexrgb(h) for h in ("#8E8C88", "#7E7A74", "#9A958C", "#6E6C6A")]

# ------------------------------------------------------------- terrain landcover
def landcover(tags):
    """OSM area tags -> palette key for terrain colouring, or None."""
    lu, nat, lei = tags.get("landuse"), tags.get("natural"), tags.get("leisure")
    if tags.get("name") == "Lake Lagunita":
        return "lakebed"
    if lu in ("grass", "village_green", "flowerbed") or lei in ("garden",):
        return "lawn"
    if lei in ("park", "common", "recreation_ground", "playground", "golf_course", "dog_park") \
            or lu in ("recreation_ground", "cemetery"):
        return "park"
    if lei in ("pitch", "stadium"):
        return "lawn"
    if nat == "wood" or lu == "forest":
        return "wood"
    if nat in ("scrub", "heath"):
        return "scrub"
    if nat in ("grassland",) or lu in ("meadow",):
        return "dry_grass"
    if lu in ("farmland", "orchard", "vineyard", "farmyard"):
        return "farmland"
    if nat in ("sand", "beach", "bare_rock") or lu in ("construction", "brownfield", "quarry"):
        return "dirt" if lu else "sand"
    if lu in ("residential", "commercial", "retail", "industrial", "garages", "railway"):
        return "urban"
    return None


# ------------------------------------------------------------- ground paint
# (priority, palette key); higher priority wins where paint overlaps
ROAD_W = {
    "motorway": 14, "trunk": 12, "primary": 11, "secondary": 10, "tertiary": 8,
    "primary_link": 7, "secondary_link": 7, "tertiary_link": 6, "motorway_link": 7, "trunk_link": 7,
    "residential": 7, "unclassified": 7, "living_street": 6, "service": 4.5, "road": 6,
    "pedestrian": 5, "footway": 2.4, "cycleway": 3.0, "path": 1.8, "steps": 2.4, "track": 3,
    "bridleway": 2, "corridor": 0,
}
ROAD_STYLE = {
    "motorway": "road", "trunk": "road", "primary": "road", "secondary": "road", "tertiary": "road",
    "primary_link": "road", "secondary_link": "road", "tertiary_link": "road", "motorway_link": "road",
    "trunk_link": "road", "residential": "road_minor", "unclassified": "road_minor",
    "living_street": "road_minor", "service": "road_minor", "road": "road_minor",
    "pedestrian": "plaza", "footway": "footway", "cycleway": "cycleway", "steps": "footway",
    "path": "path", "track": "dirt", "bridleway": "path",
}
PAINT_PRIORITY = ["pond_bank", "lawn_paint", "golf_rough", "golf_fairway", "golf_tee", "golf_green", "bunker",
                  "oval_lawn", "pitch", "pitch_sand", "court", "court_play", "track", "lakebed", "dirt", "island", "mulch", "parking", "pool_deck",
                  "plaza", "path", "footway", "cycleway", "sidewalk", "driveway", "pavers", "curb", "apron", "road_minor", "road",
                  "stall_line", "lane_line", "road_line", "crosswalk", "flowers"]
DECAL_KEYS = {"curb", "stall_line", "lane_line", "road_line", "crosswalk",
              "oil_stain", "chalk_pink", "chalk_blue", "chalk_yellow", "leaf_litter"}   # + zone_decals


def line_paint(tags):
    """-> (palette key, width) for a highway/railway line, or None."""
    hw = tags.get("highway")
    if hw is None or tags.get("tunnel") in ("yes", "building_passage") or tags.get("indoor") == "yes":
        return None
    if tags.get("area") == "yes":
        return None
    w = ROAD_W.get(hw)
    if not w:
        return None
    if tags.get("footway") == "sidewalk":
        w = 2.0
    if hw in ("footway", "path", "cycleway") and tags.get("surface") in ("dirt", "ground", "unpaved", "gravel", "fine_gravel", "compacted"):
        return "path", w
    return ROAD_STYLE[hw], w


def area_paint(tags):
    """-> palette key for an area drawn as draped ground paint, or None."""
    if tags.get("building") or tags.get("indoor") or tags.get("layer", "0").startswith("-"):
        return None
    if tags.get("name") == "The Oval":
        return "oval_lawn"
    if tags.get("landuse") == "flowerbed" and tags.get("colour") == "red":
        return "flowers"
    hw = tags.get("highway") or tags.get("area:highway")
    if hw in ("pedestrian", "footway") or tags.get("place") == "square":
        return "plaza"
    if hw in ("service", "residential", "unclassified", "tertiary", "secondary", "primary"):
        return "road_minor"
    if tags.get("amenity") == "parking" and tags.get("parking", "surface") == "surface":
        return "parking"
    if tags.get("amenity") == "parking" and tags.get("parking") in (None, "surface"):
        return "parking"
    if tags.get("leisure") == "track":
        return "track"
    if tags.get("leisure") == "pitch":
        return "pitch"
    return None


def water_kind(tags):
    if tags.get("name") == "Lake Lagunita":
        return "lakebed"      # usually dry: tan, drawn as ground paint
    if tags.get("leisure") == "swimming_pool":
        return None if tags.get("indoor") == "yes" or tags.get("covered") == "yes" else "pool"
    if tags.get("amenity") == "fountain" or tags.get("natural") == "water" or "water" in tags \
            or tags.get("landuse") in ("reservoir", "basin"):
        return "water"
    return None


# ------------------------------------------------------------- buildings
HOUSEY = {"house", "detached", "semidetached_house", "terrace", "residential", "apartments",
          "garage", "garages", "shed", "carport", "bungalow", "hut"}
DEFAULT_H = {
    "house": 7.5, "detached": 7.5, "semidetached_house": 7.5, "terrace": 7.5, "residential": 8,
    "bungalow": 5, "apartments": 12, "dormitory": 12, "garage": 3.5, "garages": 3.5, "shed": 3,
    "carport": 3, "roof": 4, "hut": 3, "university": 13, "college": 13, "school": 9,
    "kindergarten": 5, "hospital": 22, "commercial": 9, "retail": 7, "office": 12, "church": 14,
    "parking": 10, "grandstand": 8, "stadium": 15, "industrial": 8, "warehouse": 8, "service": 4,
    "greenhouse": 4, "transformer_tower": 4, "yes": 9,
}


def parse_len(v):
    if v is None:
        return None
    s = str(v).strip().lower().replace(",", ".")
    try:
        if s.endswith("ft") or s.endswith("'"):
            result = float(s.rstrip("ft'").strip()) * 0.3048
        else:
            result = float(s.split()[0].rstrip("m"))
        return result if math.isfinite(result) else None
    except (IndexError, ValueError):
        return None


def building_height(tags):
    """-> total height (m) to the top of the roof, from tags or a per-type default."""
    h = parse_len(tags.get("height"))
    if h and 2 <= h <= 200:
        return h, "height"
    lv = parse_len(tags.get("building:levels"))
    if lv and 0 < lv < 60:
        rl = parse_len(tags.get("roof:levels")) or 0
        return lv * 3.5 + rl * 2.0 + 1.0, "levels"
    return DEFAULT_H.get(tags.get("building"), 9.0), "default"


# ------------------------------------------------------------- per-zone styles (regions.yaml `style`)
class Style:
    """Everything that differs between zone looks. `pal` is a full palette (PAL + overrides);
    the flags switch the Stanford-only procedural layers on/off. Stanford's values reproduce the
    original campus build exactly."""

    def __init__(self, name, pal_over=None, sky=(140, 196, 242), fog=(206, 224, 240), fog_range=(120, 220),
                 dry_hills=False, campus=False, suburb=False, trees=None, wood_mix=None, walls=None, roofs=None,
                 house_style=None, centre_line_names=None, centre_line_classes=None, tri_cap=6000,
                 commercial_walls=None, school_walls=None, curbs_everywhere=False):
        self.name = name
        self.pal = dict(PAL)
        for k, v in (pal_over or {}).items():
            self.pal[k] = hexrgb(v) if isinstance(v, str) else v
        self.sky, self.fog, self.fog_range = list(sky), list(fog), fog_range
        self.dry_hills, self.campus, self.suburb = dry_hills, campus, suburb
        self.trees = trees or {}              # yard/street tree mix: kind -> weight
        self.wood_mix = wood_mix or {}        # woods / wetlands mix: kind -> weight
        self.walls = walls or NEUTRAL_WALLS
        self.roofs = roofs or NEUTRAL_ROOFS
        self.house_style = house_style
        self.centre_line_names = centre_line_names        # regex (Stanford) or None
        self.centre_line_classes = centre_line_classes    # highway classes that get centre lines
        self.tri_cap = tri_cap
        self.commercial_walls = [hexrgb(h) for h in (commercial_walls or [])] or NEUTRAL_WALLS
        self.school_walls = [hexrgb(h) for h in (school_walls or [])] or NEUTRAL_WALLS
        self.curbs_everywhere = curbs_everywhere


STYLES = {
    # Stanford roofs: weathered terracotta (S1 reference set), not the brighter generic clay red
    # Stanford daylight (S3): a deeper Californian blue over a dry, slightly grey summer haze
    "stanford": Style("stanford", pal_over={"tile_roof": "#B4684F"}, dry_hills=True, campus=True,
                      sky=(122, 172, 228), fog=(200, 213, 226)),
    "campus_lite": Style("campus_lite", tri_cap=4000),
    "campus": Style("campus", tri_cap=5000),
    "midwest_suburb": Style(
        "midwest_suburb",
        pal_over={"ground": "#6F9C47", "dry_grass": "#7FA24E", "lawn": "#68A23F", "park": "#6CA444",
                  "wood": "#3F6A2E", "scrub": "#6E8E44", "farmland": "#5F8A34", "urban": "#7E9A5A",
                  "road": "#55575B", "road_minor": "#5E6064", "parking": "#66686B",
                  "footway": "#CFCBC2", "path": "#B9AA88", "plaza": "#CFCAC0", "pitch": "#5FA043",
                  "water": "#4E7F9E", "pool": "#4FA9D6", "curb": "#CFCCC4"},
        sky=(138, 190, 236), fog=(204, 220, 232), fog_range=(120, 230),
        suburb=True, trees={"maple": 0.58, "midwest_oak": 0.28, "spruce": 0.14},
        wood_mix={"maple": 0.45, "midwest_oak": 0.40, "spruce": 0.15},
        house_style="midwest", centre_line_classes=("primary", "secondary", "tertiary"), tri_cap=5000,
        commercial_walls=["#B9A88E", "#A8957A", "#C9BBA2", "#9C6F58", "#D2C6B0", "#8E8478"],
        school_walls=["#9A5B45", "#8C4E3C", "#A66A50", "#B07A5E"], curbs_everywhere=True),
    "florida_suburb": Style(
        "florida_suburb",
        pal_over={"ground": "#7FA04C", "dry_grass": "#9CA45E", "lawn": "#72A242", "park": "#74A646",
                  "wood": "#3E5F34", "scrub": "#7C8E4E", "farmland": "#8E9E58", "urban": "#8FA266",
                  "sand": "#DDD1AC", "road": "#57595C", "road_minor": "#606265", "parking": "#6A6C6F",
                  "footway": "#D6D2C8", "path": "#CDBF9C", "plaza": "#D8D2C4", "pitch": "#62A646",
                  "water": "#3F7A8C", "pool": "#4CB4DA", "curb": "#D4D0C6"},
        sky=(150, 202, 240), fog=(214, 228, 236), fog_range=(120, 230),
        suburb=True, trees={"live_oak": 0.38, "sabal": 0.27, "slash_pine": 0.25, "palm": 0.10},
        wood_mix={"slash_pine": 0.55, "live_oak": 0.25, "sabal": 0.12, "midwest_oak": 0.08},
        house_style="florida", centre_line_classes=("primary", "secondary", "tertiary"), tri_cap=5000,
        commercial_walls=["#E6D9BE", "#D9C8A8", "#EFE8D8", "#CDBFA6", "#E2CFB4", "#BFB7A8"],
        school_walls=["#E2D2B4", "#D6C3A2", "#CDB894"], curbs_everywhere=True),
}


def get_style(name):
    if name not in STYLES:
        raise KeyError(f"unknown zone style {name!r}; known: {', '.join(STYLES)}")
    return STYLES[name]
