"""Per-building archetypes for campus zones: WorldCraft's "small classifiers plus rules" (WORLDCRAFT.md, strategy 2).

Before this, each campus building drew its wall material and roof form at random from the campus's `wall_mix` and
`historic_roof_shapes` (campus_buildings.mixed_wall / historic_roof). Now a transparent rule scorer puts every
building into one archetype, and the archetype sets the style knobs finish() already understands. The scorer
reads OSM tags (building, amenity, religion, building:architecture, building:material, roof:shape / roof:colour,
height / levels, start_date, name keywords), the footprint (area, aspect, rectangularity), the 3DEP LiDAR roof
fit (roof:shape from campus_sources) and the NAIP roof sample (colour family, tools/naip.py).

The NAIP flat-versus-pitched cue is measured but not used (USE_PITCH_CUE): on Michigan's 2,180 LiDAR-fitted
roofs its distribution is the same for flat and pitched roofs (best threshold no better than always guessing
"flat"; summer-noon NAIP lights both faces of a gable alike, and flat roofs' HVAC clutter splits as much).

Each rule adds points to one or more archetypes and records why; the highest score wins (ties go to the campus's
own default archetype). There is no learned piece: no ground-truth labels exist beyond OSM's sparse
building:architecture / building:material tags, and those are better used as rules (and as a held-out check,
see `agreement` in the stats) than as training data for 51 campuses.

Archetype -> knobs (style_for): wall material + colour (the campus's own colour for that material when its
`wall_mix` has it, so Georgia Tech brick stays Georgia Tech brick), roof form (pitched mix or flat), roof material
and colour (NAIP colour, calibrated, when sampled), facade class (window pattern, `_facade` for
campus_facade.building_class) and trim colour.

Explicit facts always win: annotate() never touches pinned landmarks or yaml building_overrides, and finish() still
reads building:material / building:colour / roof:shape / roof:colour tags before any archetype knob.
"""
import collections
import colorsys
import math
import re

import numpy as np

from zone_style import parse_len

ARCHETYPES = {
    # walls: preferred materials, best first. roof: pitched roof material. shapes: pitched roof mix (None: flat)
    "collegiate_gothic": dict(walls=("gothic_rubble", "limestone_ashlar", "sandstone_ashlar"), roof="slate_roof",
                              shapes={"gabled": 0.7, "hipped": 0.3}, facade="gothic", trim="#CFC6B3"),
    "georgian_brick": dict(walls=("brick_red", "brick_flemish", "brick_buff"), roof="slate_roof",
                           shapes={"gabled": 0.5, "hipped": 0.5}, facade="georgian", trim="#ECE9E1"),
    "romanesque_brick": dict(walls=("brick_red", "brick_flemish", "sandstone_ashlar"), roof="clay_tile_roof",
                             shapes={"hipped": 0.7, "gabled": 0.3}, facade="beaux_arts", trim="#C9B99A"),
    "classical_stone": dict(walls=("limestone_ashlar", "sandstone_ashlar", "rusticated_stone"), roof="copper_roof",
                            shapes=None, facade="beaux_arts", trim="#DAD3C3"),
    # no specific evidence: the campus's own hall -- its traditional wall mix, its roof mix, facade class and trim
    "campus_hall": dict(walls=(), roof=None, shapes="campus", facade=None, trim=None),
    "midcentury_brick": dict(walls=("brick_buff", "brick_red", "brick_flemish"), roof="membrane_roof",
                             shapes=None, facade="modern", trim="#B9B4AA"),
    # modern halls on a brick campus are mostly brick-clad (Georgia Tech's Klaus, Scheller): red brick ranks second
    "modern_lab": dict(walls=("precast_panel", "brick_red", "brick_buff", "concrete", "limestone_ashlar"),
                       prior=("precast_panel", "concrete"),      # the campus-mix prior: its modern materials only roof="membrane_roof",
                       shapes=None, facade="modern", trim="#C1BEB6"),
    "brutalist": dict(walls=("concrete_board", "concrete", "precast_panel"), roof="membrane_roof",
                      shapes=None, facade="brutalist", trim="#B3AFA6"),
    "glass_tower": dict(walls=("glass_curtain",), roof="membrane_roof", shapes=None, facade="curtain", trim="#C1BEB6"),
    "spanish_mission": dict(walls=("stucco",), roof="clay_tile_roof", shapes={"hipped": 0.6, "gabled": 0.4},
                            facade="beaux_arts", trim="#E3DCC8"),
    "house": dict(walls=("siding_lap", "brick_red", "stucco"), roof="shingle_arch",
                  shapes={"gabled": 0.6, "hipped": 0.4}, facade="georgian", trim="#ECE9E1"),
    "church": dict(walls=("gothic_rubble", "limestone_ashlar", "brick_red"), roof="slate_roof",
                   shapes={"gabled": 1.0}, facade="gothic", trim="#CFC6B3", roof_angle=45),
    "parking": dict(walls=("concrete", "precast_panel"), roof="concrete", shapes=None, facade="plain",
                    trim="#B9B4AA"),
    "industrial": dict(walls=("precast_panel", "metal_roof", "concrete", "brick_red"), roof="metal_roof",
                       shapes=None, facade="plain", trim="#9E9C96"),
}
USE_PITCH_CUE = False
# houses wear the neighbourhood's siding and brick, not the campus palette (WALL, weight)
HOUSE_WALLS = (("siding_lap", "#E4E1D8", 0.24), ("siding_lap", "#C9BFA8", 0.16), ("siding_lap", "#A9AEB0", 0.14),
               ("siding_lap", "#D9CFA2", 0.07), ("siding_lap", "#8E9AA0", 0.07), ("siding_lap", "#6E5A48", 0.06),
               ("brick_red", "#9A5444", 0.22),
               ("brick_buff", "#B9A27F", 0.10))
STONE = {"gothic_rubble", "limestone_ashlar", "sandstone_ashlar", "rusticated_stone", "ledgestone"}
BRICK = {"brick_red", "brick_buff", "brick_flemish"}
OSM_MATERIAL = {"brick": "brick", "stone": "stone", "sandstone": "stone", "limestone": "stone", "granite": "stone",
                "masonry": "stone", "concrete": "concrete", "reinforced_concrete": "concrete", "glass": "glass",
                "metal": "metal", "steel": "metal", "wood": "wood", "timber_framing": "wood", "stucco": "stucco",
                "plaster": "stucco", "cement_block": "concrete"}
ARCHITECTURE = {"gothic": "collegiate_gothic", "gothic_revival": "collegiate_gothic", "neo-gothic": "collegiate_gothic",
                "collegiate_gothic": "collegiate_gothic", "tudor": "collegiate_gothic",
                "romanesque": "romanesque_brick", "romanesque_revival": "romanesque_brick",
                "richardsonian_romanesque": "romanesque_brick", "georgian": "georgian_brick",
                "colonial": "georgian_brick", "federal": "georgian_brick", "colonial_revival": "georgian_brick",
                "neoclassical": "classical_stone", "classicism": "classical_stone", "beaux-arts": "classical_stone",
                "beaux_arts": "classical_stone", "renaissance_revival": "classical_stone", "art_deco": "classical_stone",
                "modern": "modern_lab", "modernism": "modern_lab", "contemporary": "modern_lab",
                "postmodern": "modern_lab", "international_style": "glass_tower", "high-tech": "glass_tower",
                "brutalist": "brutalist", "brutalism": "brutalist", "mission": "spanish_mission",
                "spanish_colonial": "spanish_mission", "mediterranean_revival": "spanish_mission"}
NAME_RULES = [   # (regex on the name, archetype, points)
    (r"\b(chapel|church|cathedral|basilica|synagogue|temple|mosque|meeting house)\b", "church", 5),
    (r"\b(parking|garage|ramp|carport|deck|structure)\b", "parking", 3),
    (r"\b(power ?plant|heating|chiller|utilit|boiler|steam|maintenance|facilities|warehouse|substation|service building|plant)\b",
     "industrial", 3),
    # not "engineering|science|technology": at Georgia Tech nearly every red-brick hall is named that way
    (r"\b(laborator|research cent|biomedical|nanotech|genomic|bioengineering|biotech|innovation)", "modern_lab", 2),
    (r"\b(stadium|arena|field ?house|natatorium|coliseum|recreation|athletic|aquatic|ice rink|pavilion)\b", "industrial", 2),
    # campus art / natural history museums are overwhelmingly dressed stone (UMMA, Chazen's old wing, Peabody)
    (r"\bmuseum\b", "classical_stone", 3.5),
    (r"\b(quad|quadrangle|cloister|tower)\b", "collegiate_gothic", 1),
    (r"\b(house|cottage|lodge|residence of)\b", "house", 1),
]
HOUSE_TYPES = {"house", "detached", "semidetached_house", "terrace", "bungalow", "cabin", "farm"}
FLAT_SHAPES = {"flat"}


def _footprint(g):
    mrr = g.minimum_rotated_rectangle
    pts = np.asarray(mrr.exterior.coords[:4])
    sides = sorted(np.linalg.norm(np.roll(pts, -1, axis=0) - pts, axis=1))
    long_, short = sides[-1], max(sides[0], 1e-6)
    return {"area": g.area, "aspect": long_ / short, "rect": g.area / max(mrr.area, 1e-6), "short": short}


def roof_family(rgb):
    """NAIP roof colour (0..1 or 0..255) -> 'red' | 'green' | 'white' | 'dark' | 'grey' | 'brown'."""
    c = np.asarray(rgb, float)
    if c.max() > 1.5:
        c = c / 255.0
    h, l, s = colorsys.rgb_to_hls(*np.clip(c, 0, 1))
    hue = h * 360
    if s > 0.18 and (hue < 28 or hue > 340) and l < 0.7:
        return "red"
    # darker teal-grey is shadowed asphalt / slate, not copper; past ~185 deg it is blue-grey metal or slate under
    # sky light (the 190-200 bin was 860 of 1.8k "copper" roofs over 50 campuses: Alabama's houses went teal)
    if s > 0.12 and 140 <= hue <= 185 and l >= 0.3 and c.max() - c.min() >= 0.06:     # near white, HLS s overstates
        return "green"
    if l > 0.62:
        return "white"
    if l < 0.27:
        return "dark"
    if s > 0.15 and 20 <= hue < 50:
        return "brown"
    return "grey"


def campus_default(style):
    """The archetype a building with no evidence gets on this campus: its own hall (the campus's wall and roof
    mixes), except where the campus's main wall makes a specific archetype the norm (gothic stone, stucco)."""
    wall = style.get("wall_material", "brick_red")
    if wall == "gothic_rubble":
        return "collegiate_gothic"
    if wall == "stucco":
        return "spanish_mission"
    return "campus_hall"


def _mix_materials(style):
    return {m.get("material"): float(m.get("weight", 0)) for m in (style.get("wall_mix") or []) if m.get("material")} \
        or {style.get("wall_material", "brick_red"): 1.0}


def classify(tags, g, style, naip=None, height=None, residential=False):
    """-> (archetype, score, reasons). Pure rules; every point recorded in `reasons`.
    `residential`: the footprint's centroid lies in landuse=residential (annotate looks it up)."""
    score = collections.Counter()
    why = collections.defaultdict(list)

    def add(arch, pts, reason):
        score[arch] += pts
        why[arch].append(f"{reason}+{pts:g}")

    fp = _footprint(g)
    kind = tags.get("building", "yes")
    name = str(tags.get("name", "")).lower()
    mix = _mix_materials(style)
    campus_has = lambda *mats: any(mix.get(m, 0) > 0 for m in mats)
    default = campus_default(style)
    add(default, 1.0, "campus_default")
    # campus palette priors: the campus's own mix shares (0..1.5 points)
    for arch, spec in ARCHETYPES.items():
        share = sum(mix.get(m, 0) for m in spec.get("prior", spec["walls"][:2])) / max(sum(mix.values()), 1e-6)
        if share > 0 and arch not in ("house", "church", "parking", "industrial", "midcentury_brick"):
            add(arch, round(1.5 * share, 2), "campus_mix")
    # --- OSM tags
    if kind in ("church", "chapel", "cathedral", "temple", "synagogue", "mosque") \
            or tags.get("amenity") == "place_of_worship" or tags.get("religion"):
        add("church", 6, f"building={kind}/worship")
    if kind in ("parking", "garage", "garages", "carport") or tags.get("amenity") == "parking" or tags.get("parking") == "multi-storey":
        add("parking" if fp["area"] > 150 else "house", 6, f"building={kind}")
    if kind in ("industrial", "warehouse", "service", "hangar", "manufacture", "transformer_tower", "greenhouse"):
        add("industrial", 5, f"building={kind}")
    if kind in ("stadium", "sports_hall", "sports_centre", "riding_hall", "grandstand"):
        add("industrial", 3, f"building={kind}")
        add("modern_lab", 2, f"building={kind}")
    if kind in HOUSE_TYPES or (kind in ("residential", "apartments", "yes") and fp["area"] < 220 and (height or 9) < 11):
        add("house", 4 if kind in HOUSE_TYPES else 2, f"building={kind} small")
    # a small, low, addressed building or one in residential landuse is a house (Michigan 07: 812 Monroe St, a
    # wooden porch house tagged building=yes at 373 m2, came out a campus brick hall)
    if kind in ("yes", "residential", "apartments", "detached", "house") and fp["area"] < 450 and (height or 9) <= 12:
        if tags.get("addr:housenumber"):
            add("house", 3, "addr small")
        if residential:
            add("house", 1.5, "residential landuse small")
    if kind in ("hospital", "office", "commercial", "retail", "government"):
        add("modern_lab", 2, f"building={kind}")
    if kind in ("dormitory", "residential", "apartments") and fp["area"] >= 220:
        add("campus_hall", 1.0, f"building={kind}")
    arch_tag = str(tags.get("building:architecture", "")).lower().replace(" ", "_")
    if arch_tag in ARCHITECTURE:
        add(ARCHITECTURE[arch_tag], 6, f"architecture={arch_tag}")
    material = OSM_MATERIAL.get(str(tags.get("building:material", "")).lower())
    if material == "brick":
        for arch in ("georgian_brick", "romanesque_brick", "campus_hall", "midcentury_brick"):
            add(arch, 2, "material=brick")
    elif material == "stone":
        for arch in ("collegiate_gothic", "classical_stone", "church"):
            add(arch, 2, "material=stone")
    elif material == "concrete":
        add("brutalist", 2.5, "material=concrete")
        add("modern_lab", 2, "material=concrete")
        add("parking", 1, "material=concrete")
    elif material == "glass":
        add("glass_tower", 4, "material=glass")
    elif material == "metal":
        add("industrial", 3, "material=metal")
    elif material == "wood":
        add("house", 3, "material=wood")
    elif material == "stucco":
        add("spanish_mission", 3, "material=stucco")
    year = parse_len(str(tags.get("start_date", tags.get("building:start_date", ""))).strip()[:4])
    if year:
        if year < 1915:
            for arch in ("collegiate_gothic", "georgian_brick", "romanesque_brick", "classical_stone", "church", "house"):
                add(arch, 1.5, f"built {int(year)}")
        elif year < 1945:
            for arch in ("collegiate_gothic", "georgian_brick", "classical_stone"):
                add(arch, 1.5, f"built {int(year)}")
        elif year < 1980:
            add("midcentury_brick", 2, f"built {int(year)}")
            add("brutalist", 2, f"built {int(year)}")
        else:
            add("modern_lab", 2, f"built {int(year)}")
            add("glass_tower", 1, f"built {int(year)}")
    for pattern, arch, pts in NAME_RULES:
        if name and re.search(pattern, name):
            add(arch, pts, "name")
    # --- height and footprint
    h = height or 0
    if h >= 45:
        add("glass_tower", 3, f"h={h:.0f}m")
        add("modern_lab", 1.5, f"h={h:.0f}m")
    elif h >= 25:
        add("modern_lab", 1.5, f"h={h:.0f}m")
        add("brutalist", 1, f"h={h:.0f}m")
    elif 0 < h < 8 and fp["area"] < 300:
        add("house", 1.5, f"low h={h:.0f}m small")
    if fp["area"] > 6000:
        add("modern_lab", 2, "area>6000")
        add("parking", 0.5, "area>6000")
    elif fp["area"] > 2500 and fp["rect"] < 0.6:
        add("modern_lab", 1.5, "large irregular")
    if fp["rect"] > 0.92 and fp["area"] > 1500 and fp["aspect"] > 1.6:
        add("parking", 1, "big plain rectangle")
        add("midcentury_brick", 0.75, "big plain rectangle")
    if fp["aspect"] > 3.5 and fp["short"] < 22 and 8 < h < 40:
        add("midcentury_brick", 1.5, "slab")
    # --- roof evidence: OSM/LiDAR roof shape, NAIP colour family and pitch cue
    shape = tags.get("roof:shape")
    pitched_known = shape is not None and shape not in FLAT_SHAPES
    flat_known = shape in FLAT_SHAPES
    cue = (naip or {}).get("cue") if USE_PITCH_CUE else None
    if pitched_known or (shape is None and cue == "pitched"):
        src = "roof:shape" if shape else "naip_pitch"
        for arch in ("campus_hall", "georgian_brick", "collegiate_gothic", "romanesque_brick", "house", "church",
                     "spanish_mission"):
            add(arch, 2 if shape else 1, f"{src} pitched")
    if flat_known or (shape is None and cue == "flat"):
        src = "roof:shape" if shape else "naip_flat"
        for arch in ("campus_hall", "midcentury_brick", "modern_lab", "brutalist", "glass_tower", "parking", "industrial",
                     "classical_stone"):
            add(arch, 1.5 if shape else 0.75, f"{src} flat")
    roof_rgb = None
    if tags.get("roof:colour"):
        import campus_buildings
        roof_rgb = campus_buildings.colour(tags["roof:colour"], "#777470")
    elif naip and naip.get("rgb") is not None:
        roof_rgb = np.asarray(naip["rgb"], float) / 255.0
    if roof_rgb is not None:
        fam = roof_family(roof_rgb)
        if fam == "red":
            add("romanesque_brick", 2.5, "roof red")
            if campus_has("stucco") or style.get("roof_material") == "clay_tile_roof" and style.get("wall_material") == "stucco":
                add("spanish_mission", 2.5, "roof red, stucco campus")
            add("house", 0.5, "roof red")
        elif fam == "green":
            add("classical_stone", 2, "roof copper green")
            add("collegiate_gothic", 1, "roof copper green")
        elif fam == "white":
            for arch in ("modern_lab", "campus_hall", "industrial"):
                add(arch, 1.0, "roof white membrane")
        elif fam == "dark" and (pitched_known or cue == "pitched"):
            add("georgian_brick", 1.5, "roof dark slate")
            add("collegiate_gothic", 1.5, "roof dark slate")
            add("church", 1, "roof dark slate")
        elif fam == "dark":
            add("campus_hall", 1, "roof dark flat")
            add("modern_lab", 1, "roof dark flat")
        elif fam == "brown":
            add("house", 1, "roof brown shingle")
    # an archetype needs its walls on this campus unless the building's own tags call for it
    for arch in ("collegiate_gothic", "spanish_mission"):
        if score[arch] and not campus_has(*ARCHETYPES[arch]["walls"]) and arch_tag not in ARCHITECTURE \
                and not (arch == "spanish_mission" and material == "stucco"):
            add(arch, -3, "walls not in campus palette")
    # ties: the campus's own hall, then the campus default (a specific archetype needs a strictly better score)
    best = max(score.items(), key=lambda kv: (round(kv[1], 6), kv[0] == "campus_hall", kv[0] == default, kv[0]))
    return best[0], round(best[1], 2), why[best[0]]


MODERN_WALLS = {"glass_curtain", "concrete", "concrete_board", "precast_panel", "metal_roof"}


def arch_walls(arch, style):
    """Wall materials an archetype may wear on this campus (campus_hall: the campus's traditional ones)."""
    if arch != "campus_hall":
        return ARCHETYPES[arch]["walls"]
    mix = [m for m in (style.get("wall_mix") or []) if m.get("material") and float(m.get("weight", 0)) > 0]
    return tuple(m["material"] for m in mix if m["material"] not in MODERN_WALLS
                 or style.get("wall_material") in MODERN_WALLS) or (style.get("wall_material", "brick_red"),)


def _wall_for(arch, style, key):
    """The archetype's wall material and the campus's colour for it."""
    mix = [m for m in (style.get("wall_mix") or []) if m.get("material")]
    allowed = arch_walls(arch, style)
    pool = [m for m in mix if m["material"] in allowed and float(m.get("weight", 0)) > 0]
    colours = style.get("material_colours") or {}
    if pool:
        # the archetype's preference order weighs in (campus_hall: the plain campus mix)
        rank = (lambda m: 1.0) if arch == "campus_hall" else (lambda m: (1.0, 0.6, 0.35, 0.2)[min(allowed.index(m["material"]), 3)])
        weights = [float(m["weight"]) * rank(m) for m in pool]
        u = ((int(key) * 2654435761 + 9 * 40503) % 1000003) / 1000003.0 * sum(weights)
        acc = 0.0
        for m, w in zip(pool, weights):
            acc += w
            if u < acc:
                break
        return m["material"], m.get("colour") or colours.get(m["material"])
    if style.get("wall_material") in allowed:
        return style["wall_material"], style.get("wall_colour")
    return allowed[0], colours.get(allowed[0])


def _roof_material_for(arch, family, pitched, style):
    if not pitched:
        return style.get("flat_roof_material") or "membrane_roof"
    by_family = {"red": "clay_tile_roof", "green": "copper_roof", "dark": "slate_roof", "brown": "shingle_arch",
                 "grey": "slate_roof", "white": "metal_roof"}
    if family in by_family:
        return by_family[family]
    spec_roof = ARCHETYPES[arch]["roof"]
    return style.get("roof_material") if spec_roof in ("membrane_roof", "concrete") else spec_roof


def knobs(arch, tags, g, style, key, naip=None):
    """Archetype -> the per-building style keys merged over the campus style (stored as tags['_arch_style'])."""
    import campus_buildings
    import naip as naip_mod
    spec = ARCHETYPES[arch]
    if arch == "house":
        u = ((int(key) * 2654435761 + 11 * 40503) % 1000003) / 1000003.0 * sum(w for *_, w in HOUSE_WALLS)
        acc = 0.0
        for wall, wall_colour, w in HOUSE_WALLS:
            acc += w
            if u < acc:
                break
    else:
        wall, wall_colour = _wall_for(arch, style, key)
    out = {"wall_material": wall, "wall_colour": wall_colour or campus_buildings.COLOURS.get(wall), "wall_mix": [],
           "historic_share": 1.0}
    if spec["trim"]:
        out["_arch_trim"] = spec["trim"]
    shape = tags.get("roof:shape")
    cue = (naip or {}).get("cue") if USE_PITCH_CUE else None
    fp = _footprint(g)
    family = roof_family(np.asarray(naip["rgb"]) / 255.0) if naip and naip.get("rgb") is not None else None
    if spec["shapes"] == "campus" and not (cue and not shape):
        # the campus's own roof mix decides pitched or flat (finish/historic_roof); NAIP sets material and colour
        del out["historic_share"]
        if naip:
            out.update(naip_roof_knobs(naip, style))
        return out
    if spec["shapes"] == "campus":
        spec = dict(spec, shapes={"hipped": 0.5, "gabled": 0.5}, roof="slate_roof")
    if shape:
        pitched = shape not in FLAT_SHAPES
    elif cue in ("pitched", "flat"):
        pitched = cue == "pitched"
    else:
        pitched = spec["shapes"] is not None
    if pitched:
        shapes = dict(spec["shapes"] or {"hipped": 0.5, "gabled": 0.5})
        if cue == "pitched" and not shape:      # NAIP saw a pitch: gables on long narrow footprints, hips otherwise
            shapes = {"gabled": 1.0} if fp["aspect"] > 1.8 else {"hipped": 1.0}
        out["historic_roof_shapes"] = shapes
        out["pitched_max_area_m2"] = max(float(style.get("pitched_max_area_m2", 5000)), 5000.0)
    else:
        out["historic_roof_shapes"] = {"flat": 1.0}
    if spec.get("roof_angle"):
        out["roof_angle"] = spec["roof_angle"]
    if pitched and naip:
        naip = naip_pitched(naip)
        family = roof_family(np.asarray(naip["rgb"]) / 255.0) if naip.get("rgb") is not None else family
    roof = _roof_material_for(arch, family, pitched, style)
    cool = arch == "house" and pitched and _cool_house(naip)
    if cool:
        roof = _house_shingle(style)
    out["roof_material"] = roof
    base_roof = (style.get("roof_colour") if roof == style.get("roof_material") else None) \
        or campus_buildings.COLOURS.get(roof, "#777470")
    if naip and naip.get("colour") is not None:
        out["roof_colour"] = out["flat_roof_colour"] = (
            _nudged(style.get("roof_colour") if roof == style.get("roof_material") else None, roof, naip, span=0.12)
            if cool else _naip_roof(naip, roof, style))
        out["roof_tone_var"] = 0.03
    else:
        out["roof_colour"] = base_roof
    return out


def naip_knobs(tags, style, naip, house=False):
    """NAIP roof colour only (naip_roofs without building_class): keep the campus's knobs, colour the roof."""
    return naip_roof_knobs(naip, style, house=house)


ROOF_BY_FAMILY = {"red": "clay_tile_roof", "green": "copper_roof", "dark": "slate_roof", "brown": "shingle_arch",
                  "grey": "slate_roof", "white": "metal_roof"}


def naip_pitched(naip):
    """The sample that colours *pitched* roofs: the outer band's when it is tile / copper / shingle and the whole
    footprint's median is a neutral grey or white (a flat membrane centre ringed by red tile eaves: Purdue's halls
    went grey from the median while the tile ring is what every oblique and street view sees)."""
    if not naip or naip.get("edge_rgb") is None or naip.get("edge_colour") is None or naip.get("rgb") is None:
        return naip
    fam = roof_family(np.asarray(naip["rgb"]) / 255.0)
    efam = roof_family(np.asarray(naip["edge_rgb"]) / 255.0)
    if efam in ("red", "green", "brown") and fam in ("grey", "white", "dark"):
        return {**naip, "rgb": naip["edge_rgb"], "colour": naip["edge_colour"], "_edge": True}
    return naip


def _keep_campus_tile(family, naip, style):
    """On a tile / copper campus (the style profile's roof material), a warm-tinted neutral NAIP roof is that
    material seen through a hazy NAIP year (Purdue, ECU: terracotta at HLS saturation 0.1-0.17, hue 10-20), so it
    keeps the campus material; cool greys and dark roofs still switch it (Michigan's Law Quad slate)."""
    own = {v: k for k, v in CHROMA_ROOFS.items()}.get(style.get("roof_material"))
    if own is None or family not in ("grey", "white", "brown") or naip.get("rgb") is None:
        return family
    h, l, s = colorsys.rgb_to_hls(*np.clip(np.asarray(naip["rgb"], float) / 255.0, 0, 1))
    hue = h * 360
    warm = (hue < 45 or hue > 330) if own == "red" else (140 <= hue <= 200) if own == "green" else (hue < 50)
    return own if warm and s >= 0.05 and l < 0.8 else family


def _sunlit_slate(family, naip, style):
    """On a slate / shingle campus, a neutral *white* NAIP roof is mostly the sun-facing slope of a grey slate or
    shingle roof (Babson's Georgian halls read 200-215 grey in NAIP and dark slate from the ground), not white metal.
    Those keep the campus roof, nudged by NAIP's lightness; flat roofs are untouched (flat_roof_colour)."""
    if family != "white" or style.get("roof_material") not in ("slate_roof", "shingle_arch") or naip.get("rgb") is None:
        return False
    c = np.clip(np.asarray(naip["rgb"], float) / 255.0, 0, 1)
    return float(c.max() - c.min()) < 0.08          # absolute chroma: near white, HLS saturation overstates a tint


COOL_HUES = (140.0, 260.0)       # mint, teal, blue-grey, slate blue
COOL_CHROMA_MAX = 0.16           # absolute (max - min): a pale tint, not a painted blue / green metal roof


def _cool_house(naip):
    """A house roof NAIP sees as a pale cool tint (Alabama's mint and blue-grey houses: canopy bleed, sky on metal,
    weathered shingle) -> True. Saturated blue / green paint stays as NAIP saw it."""
    if not naip or naip.get("rgb") is None:
        return False
    c = np.clip(np.asarray(naip["rgb"], float) / 255.0, 0, 1)
    chroma = float(c.max() - c.min())
    if chroma < 0.03:                                   # already neutral
        return False
    hue = colorsys.rgb_to_hls(*c)[0] * 360
    return COOL_HUES[0] <= hue <= COOL_HUES[1] and chroma < COOL_CHROMA_MAX


def _house_shingle(style):
    """The campus's neutral pitched-roof material for a house: its own shingle / slate, else architectural shingle."""
    return style.get("roof_material") if style.get("roof_material") in ("shingle_arch", "slate_roof") else "shingle_arch"


def is_house(tags, g, residential=False):
    """Small residential building for the house roof clamp: a house type, or a small yes/residential footprint that is
    addressed or stands in residential landuse (the classify() house rule's evidence, without the archetype)."""
    kind = tags.get("building")
    if kind in HOUSE_TYPES:
        return True
    return kind in ("yes", "residential", "detached", "apartments") and g.area < 450 and \
        (residential or "addr:housenumber" in tags) and (_height(tags) or 9) <= 12


def _nudged(own, material, naip, k=0.4, span=0.08):
    """The campus's (or the material's) roof colour with a little of the calibrated NAIP lightness."""
    import campus_buildings
    import naip as naip_mod
    base = campus_buildings.colour(own or campus_buildings.COLOURS.get(material, "#626973"), "#626973")
    h, l, s = colorsys.rgb_to_hls(*np.clip(base, 0, 1))
    ln = colorsys.rgb_to_hls(*np.clip(np.asarray(naip["colour"], float), 0, 1))[1]
    l = float(np.clip(l + k * (ln - 0.6), l - span, l + span))
    return naip_mod.hexcolour(colorsys.hls_to_rgb(h, l, s))


def naip_roof_knobs(naip, style, house=False):
    """Roof material from the NAIP colour family, roof colours from the calibrated NAIP colour (the pilots' roof win).
    Pitched roofs take the eave band when it is tile / copper (naip_pitched); flat roofs keep the footprint median.
    `house`: a small residential building, whose cool-tinted pitched roof goes to the neutral shingle (_cool_house)."""
    out = {}
    pitched = naip_pitched(naip)
    family = roof_family(np.asarray(pitched["rgb"]) / 255.0) if pitched.get("rgb") is not None else None
    family = _keep_campus_tile(family, pitched, style)
    sunlit = _sunlit_slate(family, pitched, style)
    cool = house and _cool_house(pitched)
    if cool:
        out["roof_material"] = _house_shingle(style)
    elif sunlit:
        out["roof_material"] = style["roof_material"]
    elif family in ROOF_BY_FAMILY:
        out["roof_material"] = ROOF_BY_FAMILY[family]
    if naip.get("colour") is not None:
        if cool:
            mat = out["roof_material"]
            own = style.get("roof_colour") if style.get("roof_material") == mat else None
            out["roof_colour"] = _nudged(own, mat, pitched, span=0.12)
        else:
            out["roof_colour"] = (_nudged(style.get("roof_colour"), style["roof_material"], pitched) if sunlit else
                                  _naip_roof(pitched, out.get("roof_material") or style.get("roof_material"), style))
        out["flat_roof_colour"] = _naip_roof(naip, style.get("flat_roof_material") or "membrane_roof")
        out["roof_tone_var"] = 0.03
    return out


CHROMA_ROOFS = {"red": "clay_tile_roof", "green": "copper_roof", "brown": "shingle_arch"}


def _naip_roof(naip, material, style=None):
    """Calibrated NAIP colour pulled a little towards the roof *material's* own colour (slate grey, clay red,
    membrane), not the campus's roof paint: blending a grey slate roof toward Michigan's red tile turned it pink.
    Tile / copper / shingle roofs keep their material's hue and saturation (the campus's own tuned roof colour when
    it is that material) and take only a little lightness from NAIP: a hazy NAIP year shows terracotta as a light
    mauve (Purdue, ECU), while NAIP's family call (tile vs slate vs membrane) is what it gets right."""
    import campus_buildings
    import naip as naip_mod
    fam = roof_family(naip["rgb"]) if naip.get("rgb") is not None else None
    if fam in CHROMA_ROOFS and CHROMA_ROOFS[fam] == material or material in CHROMA_ROOFS.values() and \
            _keep_campus_tile(fam, naip, style or {}) != fam:
        own = (style or {}).get("roof_colour") if (style or {}).get("roof_material") == material else None
        return _nudged(own, material, naip)
    target = campus_buildings.colour(campus_buildings.COLOURS.get(material or "membrane_roof", "#9C9890"), "#9C9890")
    return naip_mod.hexcolour(naip_mod.blend(naip["colour"], target))


def style_for(tags, style):
    """finish()'s hook: the campus style with this building's archetype knobs merged over it (no-op otherwise)."""
    extra = tags.get("_arch_style")
    if not extra:
        return style
    return {**style, **extra}


def _height(tags):
    h = parse_len(tags.get("height"))
    if h is not None and 0.5 <= h <= 600:
        return h
    levels = parse_len(tags.get("building:levels"))
    return levels * 3.2 if levels and 0 < levels < 180 else None


def _key(f):
    return ("relation" if f.get("kind") == "rel" else "way", f["id"])


def _residential_index(features):
    """-> fn(geometry) -> bool: is the footprint's centroid inside a landuse=residential polygon."""
    from shapely import STRtree
    polys = [f["xz"] for f in features if f["tags"].get("landuse") == "residential"
             and getattr(f.get("xz"), "geom_type", "") in ("Polygon", "MultiPolygon")]
    if not polys:
        return lambda g: False
    tree = STRtree(polys)
    return lambda g: len(tree.query(g.representative_point(), predicate="within")) > 0


def annotate(features, style, naip_samples=None, *, pinned=(), classify_buildings=True, skip_refs=()):
    """Tag campus building features in place with `_arch`, `_arch_style`, `_facade` (and `_naip_roof`).
    Pinned landmarks and yaml building_overrides are left alone. -> stats."""
    naip_samples = naip_samples or {}
    pinned = set(pinned)
    skip_refs = set(skip_refs)
    stats = {"buildings": 0, "classified": 0, "naip_coloured": 0, "skipped_pinned": 0, "skipped_override": 0,
             "archetypes": collections.Counter(), "agreement": {"material_checked": 0, "material_agree": 0,
                                                               "pitch_checked": 0, "pitch_agree": 0}}
    parents = {}
    residential = _residential_index(features)
    ordered = sorted(features, key=lambda f: "parent" in f)      # parents before their parts
    for f in ordered:
        tg = f["tags"]
        if not ("building" in tg or "building:part" in tg) or tg.get("building") in ("no", "construction"):
            continue
        stats["buildings"] += 1
        key = _key(f)
        refs = {key, *map(tuple, f.get("aliases", []))}
        if "parent" in f:
            refs.add(tuple(f["parent"]))
        if refs & pinned:
            stats["skipped_pinned"] += 1
            continue
        osm_refs = {("w/" if t == "way" else "r/") + str(i) for t, i in refs}
        if osm_refs & skip_refs or tg.get("_src") == "overrides":
            stats["skipped_override"] += 1
            continue
        g = f["xz"] if f["xz"].is_valid else f["xz"].buffer(0)
        sample = naip_samples.get(id(f))
        tags = dict(tg)
        h = _height(tg)
        if sample is not None:
            if sample.get("colour") is not None:
                import naip as naip_mod
                tags["_naip_roof"] = naip_mod.hexcolour(sample["colour"])
            tags["_naip_cue"] = sample.get("cue") or "none"
            if tg.get("_src") == "lidar" and tg.get("roof:shape") and sample.get("cue"):
                stats["agreement"]["pitch_checked"] += 1
                stats["agreement"]["pitch_agree"] += (tg["roof:shape"] != "flat") == (sample["cue"] == "pitched")
        if classify_buildings:
            parent_arch = parents.get(tuple(f["parent"])) if "parent" in f else None
            if parent_arch:
                arch, why = parent_arch, ["parent"]
            else:
                arch, _, why = classify(tg, g, style, sample, h, residential=residential(g))
            tags["_arch_why"] = " ".join(why)            # transparent: the rules that picked it
            if "parent" not in f:
                parents[key] = arch
            if tg.get("building:material") in OSM_MATERIAL and not parent_arch:     # held-out check
                hidden = {k: v for k, v in tg.items() if k != "building:material"}
                guess = classify(hidden, g, style, sample, h)[0]
                walls = set(arch_walls(guess, style)[:2] if guess != "campus_hall" else arch_walls(guess, style))
                fam = OSM_MATERIAL[tg["building:material"]]
                ok = (fam == "brick" and walls & BRICK) or (fam == "stone" and walls & STONE) \
                    or (fam == "concrete" and walls & {"concrete", "concrete_board", "precast_panel"}) \
                    or (fam == "glass" and "glass_curtain" in walls) or (fam == "wood" and "siding_lap" in walls) \
                    or (fam == "metal" and "metal_roof" in walls) or (fam == "stucco" and "stucco" in walls)
                stats["agreement"]["material_checked"] += 1
                stats["agreement"]["material_agree"] += bool(ok)
            tags["_arch"] = arch
            tags["_arch_style"] = knobs(arch, tg, g, style, f["id"], sample)
            if ARCHETYPES[arch]["facade"]:
                tags["_facade"] = ARCHETYPES[arch]["facade"]
            stats["classified"] += 1
            stats["archetypes"][arch] += 1
        elif sample is not None and sample.get("colour") is not None:
            tags["_arch_style"] = naip_knobs(tg, style, sample, house=is_house(tg, g, residential(g)))
        if sample is not None and sample.get("colour") is not None and not tg.get("roof:colour"):
            stats["naip_coloured"] += 1
        f["tags"] = tags
    stats["archetypes"] = dict(stats["archetypes"].most_common())
    return stats
