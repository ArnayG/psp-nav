"""WorldCraft-style campus building pass (docs/research/WORLDCRAFT.md strategies 2-4): building archetypes
(tools/building_class.py), NAIP roof sampling and calibration (tools/naip.py), Overture gap-fill
(tools/overture.py) and the gated, public-only hook (tools/worldcraft.py). All offline: synthetic data only."""
import colorsys
from pathlib import Path
import sys

import numpy as np
import pytest
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import building_class as BC
import campus_buildings
import campus_facade
import campus_sources
import naip
import overture
import worldcraft
from zone_common import Proj

PROJ = Proj(42.0, -83.0)
STYLE = {**__import__("campus_config").STYLE, "wall_material": "brick_red", "wall_colour": "#B5603F",
         "wall_mix": [{"material": "brick_red", "colour": "#B5603F", "weight": 0.6},
                      {"material": "limestone_ashlar", "colour": "#C8BFA8", "weight": 0.2},
                      {"material": "precast_panel", "colour": "#CBC8C0", "weight": 0.2}],
         "roof_shape": "flat", "roof_material": "slate_roof", "roof_colour": "#545A63",
         "flat_roof_material": "membrane_roof", "flat_roof_colour": "#DCDAD5",
         "historic_roof_shapes": {"hipped": 0.3, "gabled": 0.2}}


def feature(identifier, geom, tags=None, **extra):
    return {"id": identifier, "kind": "way", "xz": geom, "tags": dict(tags or {"building": "yes"}), **extra}


# ------------------------------------------------------------------ Overture

def rec(geom, datasets=("Microsoft ML Buildings",), **props):
    return ({"id": props.pop("id", "ov1"), "datasets": list(datasets), "height": None, "num_floors": None, **props}, geom)


def test_overture_adds_only_footprints_osm_lacks():
    osm = [feature(1, box(0, 0, 20, 20))]
    records = [rec(box(14, 14, 34, 34), id="a"),             # 9 % covered by OSM: missing -> added
               rec(box(2, 2, 18, 18), id="b"),               # fully covered: already mapped
               rec(box(100, 100, 120, 115), id="c", height=14.0,
                   datasets=("Microsoft ML Buildings", "USGS Lidar")),
               rec(box(200, 200, 220, 220), id="d", datasets=("OpenStreetMap",)),
               rec(box(300, 300, 320, 320), id="e", datasets=("Google Open Buildings",)),
               rec(box(400, 400, 402, 402), id="f")]          # 4 m2 shed: too small
    added, st = overture.gap_fill(osm, records)
    assert {f["tags"]["_overture"] for f in added} == {"a", "c"}
    assert st["added"] == 2 and st["skipped_overlap"] == 1 and st["skipped_osm_or_google"] == 2 and st["skipped_size"] == 1
    c = next(f for f in added if f["tags"]["_overture"] == "c")
    assert c["tags"]["height"] == "14.00" and c["tags"]["building"] == "yes" and c["id"] < 0
    assert "_src" not in c["tags"]                       # LiDAR may still measure it
    assert len({f["id"] for f in added}) == 2
    big_ml = [rec(box(0, 0, 30, 30), id="g", height=6.0)]          # 900 m2, ML-only height: style default instead
    added, st = overture.gap_fill([], big_ml)
    assert "height" not in added[0]["tags"] and st["ml_heights_dropped"] == 1


def test_overture_heights_only_where_osm_has_none():
    a = feature(1, box(0, 0, 30, 20))
    b = feature(2, box(50, 0, 80, 20), {"building": "yes", "building:levels": "4"})
    c = feature(3, box(100, 0, 130, 20), {"building": "yes", "_src": "cambridge_gis"})
    records = [rec(box(0, 0, 30, 21), datasets=("OpenStreetMap", "USGS Lidar"), height=17.5, id="x"),
               rec(box(50, 0, 80, 21), datasets=("OpenStreetMap",), height=40.0, id="y"),
               rec(box(100, 0, 130, 21), num_floors=5, id="z")]
    added, st = overture.gap_fill([a, b, c], records)
    assert not added and st["heights_added"] == 1
    assert a["tags"]["height"] == "17.50" and a["tags"]["_height_src"] == "overture"
    assert "height" not in b["tags"] and "height" not in c["tags"]


def test_overture_height_of():
    assert overture.height_of({"height": 22.0}) == 22.0
    assert overture.height_of({"height": None, "num_floors": 3}) == pytest.approx(9.6)
    assert overture.height_of({"height": 900.0}) is None

    assert overture.useful({"datasets": ["OpenStreetMap", "Microsoft ML Buildings"]})
    assert not overture.useful({"datasets": ["OpenStreetMap"]})
    assert not overture.useful({"datasets": ["Google Open Buildings", "Microsoft ML Buildings"]})


def test_overture_ml_heights_only_on_small_footprints():
    ml = {"height": 6.5, "datasets": ["OpenStreetMap", "Microsoft ML Buildings"]}
    lidar = {"height": 12.0, "datasets": ["OpenStreetMap", "USGS Lidar"]}
    assert overture.height_of(ml, 120.0) == 6.5                   # a house: the model is fine
    assert overture.height_of(ml, 900.0) is None                  # a hall: ~40% low, use the style default
    assert overture.height_of(lidar, 900.0) == 12.0
    assert overture.height_of({**ml, "num_floors": 3}, 900.0) == pytest.approx(9.6)


# ------------------------------------------------------------------ NAIP

def mosaic(paint, size_m=200.0):
    """A synthetic 0.5 m NAIP mosaic centred on PROJ's origin; paint(img, to_px) draws on it."""
    half_lon, half_lat = size_m / 2 / PROJ.kx, size_m / 2 / PROJ.kz
    bbox = [PROJ.lon0 - half_lon, PROJ.lat0 - half_lat, PROJ.lon0 + half_lon, PROJ.lat0 + half_lat]
    n = int(size_m / 0.5)
    img = np.zeros((n, n, 4), np.uint8)
    img[...] = (95, 130, 70, 200)                  # lawn: high NDVI
    m = naip.Mosaic(img, bbox)

    def to_px(x, z):
        lat, lon = PROJ.inv(np.asarray(x, float), np.asarray(z, float))
        px, py = m.to_px(lat, lon)
        return int(round(float(px))), int(round(float(py)))
    paint(img, to_px)
    return m


def fill(img, to_px, x0, z0, x1, z1, value):
    a, b = to_px(x0, z0), to_px(x1, z1)
    img[min(a[1], b[1]):max(a[1], b[1]), min(a[0], b[0]):max(a[0], b[0])] = value


def test_naip_median_rejects_trees_and_shadow():
    def paint(img, to_px):
        fill(img, to_px, -20, -10, 20, 10, (160, 70, 55, 90))         # red tile roof
        fill(img, to_px, -20, -10, -8, 10, (60, 120, 50, 210))        # a tree crown over the west end
        fill(img, to_px, 8, -10, 20, -2, (20, 22, 25, 15))            # a shadow
    s = naip.sample(mosaic(paint), box(-20, -10, 20, 10), PROJ, height_m=1.0)
    assert s is not None
    assert s["rgb"] == pytest.approx([160, 70, 55], abs=2)
    assert BC.roof_family(s["rgb"]) == "red"
    assert s["valid"] < 0.9


def test_naip_finds_displaced_roof():
    def paint(img, to_px):
        fill(img, to_px, -14, -10, 26, 10, (200, 200, 198, 120))      # roof leaning 6 m east (relief displacement)
        fill(img, to_px, -20, -10, -14, 10, (120, 118, 112, 110))     # the paving the footprint's west strip sees
    s = naip.sample(mosaic(paint), box(-20, -10, 20, 10), PROJ, height_m=30.0)
    assert s["shift_m"] >= 4
    assert s["rgb"] == pytest.approx([200, 200, 198], abs=3)


def test_naip_pitch_cue():
    def gable(img, to_px):
        fill(img, to_px, -20, -8, 20, 0, (150, 150, 150, 90))         # sunlit face
        fill(img, to_px, -20, 0, 20, 8, (95, 95, 95, 60))             # shaded face (still above the shadow cut)

    def flat(img, to_px):
        fill(img, to_px, -20, -8, 20, 8, (150, 150, 150, 90))
    assert naip.sample(mosaic(gable), box(-20, -8, 20, 8), PROJ, 1.0)["cue"] == "pitched"
    assert naip.sample(mosaic(flat), box(-20, -8, 20, 8), PROJ, 1.0)["cue"] == "flat"


def test_naip_calibration_tames_saturation():
    lo, hi, smax = naip.palette_range()
    assert 0.05 < lo < hi <= 0.9 and 0.1 < smax <= 0.55
    raw = [215, 80, 40]                                # punchy NAIP terracotta
    out = naip.calibrate(raw)
    s_in = colorsys.rgb_to_hls(*(np.array(raw) / 255))[2]
    h, l, s = colorsys.rgb_to_hls(*out)
    assert s < s_in and s <= smax + 1e-3 and lo <= l <= hi           # (4-decimal rounding)
    white = naip.calibrate([250, 250, 250])
    assert max(white) <= hi + 0.01                     # no blown-out membrane roofs
    near_white = naip.calibrate([238, 239, 244])      # Alabama's white metal roofs after the white balance
    assert max(near_white) - min(near_white) <= (244 - 238) / 255 + 1e-3      # stays white, not lavender
    gains = naip.white_balance([[200, 205, 230]] * 10 + [[90, 60, 50]] * 20)
    assert gains[2] < 1 and all(0.88 <= g <= 1.12 for g in gains)


# ------------------------------------------------------------------ archetypes

def test_classify_rules():
    big = box(0, 0, 60, 40)
    assert BC.classify({"building": "church"}, box(0, 0, 30, 15), STYLE)[0] == "church"
    assert BC.classify({"building": "parking"}, big, STYLE)[0] == "parking"
    assert BC.classify({"building": "house"}, box(0, 0, 12, 10), STYLE, height=7)[0] == "house"
    assert BC.classify({"building": "university", "building:architecture": "brutalist"}, big, STYLE)[0] == "brutalist"
    assert BC.classify({"building": "university", "name": "Chemistry Research Laboratory"}, big, STYLE, height=20)[0] == "modern_lab"
    red = {"rgb": [170, 80, 60], "cue": "pitched"}
    assert BC.classify({"building": "university"}, big, STYLE, red, 14)[0] == "romanesque_brick"
    slate = {"rgb": [60, 62, 68], "cue": "pitched"}
    assert BC.classify({"building": "university", "start_date": "1902", "roof:shape": "gabled"}, big, STYLE, slate,
                       14)[0] in ("georgian_brick", "collegiate_gothic")
    # a flat-roofed hall with no other evidence: the campus's own brick block (its facade class kept)
    assert BC.classify({"building": "university"}, box(0, 0, 80, 70), STYLE, {"rgb": [235, 235, 232], "cue": "flat"},
                       18)[0] in ("campus_hall", "modern_lab")
    assert BC.classify({"building": "university", "start_date": "1966"}, big, STYLE, None, 18)[0] in (
        "midcentury_brick", "brutalist")
    # the NAIP pitch cue alone does not decide the roof (USE_PITCH_CUE: no measurable signal)
    assert BC.classify({"building": "university"}, big, STYLE, {"rgb": [120, 120, 120], "cue": "pitched"}, 14)[0] == \
        BC.classify({"building": "university"}, big, STYLE, {"rgb": [120, 120, 120], "cue": "flat"}, 14)[0]
    # gothic needs stone on the campus: a brick-only campus does not get a gothic hall from a name alone
    brick_only = {**STYLE, "wall_mix": [{"material": "brick_red", "colour": "#A05040", "weight": 1}]}
    assert BC.classify({"building": "yes", "name": "North Quad"}, big, brick_only)[0] != "collegiate_gothic"
    # a large irregular flat-roofed museum is still a stone museum, not a lab; a house museum stays a house
    wing = box(0, 0, 70, 50).union(box(60, 30, 100, 90))
    assert BC.classify({"building": "university", "name": "University of Michigan Museum of Art", "roof:shape": "flat"},
                       wing, STYLE, None, 18)[0] == "classical_stone"
    assert BC.classify({"building": "detached", "name": "Museum On Main"}, box(0, 0, 12, 10), STYLE, None, 7)[0] == "house"


def test_archetype_knobs_drive_finish():
    g = box(0, 0, 40, 18)
    tags = {"building": "university"}
    sample = {"rgb": [170, 80, 60], "cue": "pitched", "colour": naip.calibrate([170, 80, 60])}
    feats = [feature(7, g, tags)]
    st = BC.annotate(feats, STYLE, {id(feats[0]): sample})
    t = feats[0]["tags"]
    assert t["_arch"] == "romanesque_brick" and st["classified"] == 1 and st["naip_coloured"] == 1
    fin = campus_buildings.finish(t, STYLE, key=7, height=14, area=g.area)
    assert fin["wall"]["name"] == "brick_red"                  # the campus's own brick ...
    assert fin["shape"] in ("gabled", "hipped")                 # ... the archetype's pitched roof
    assert fin["roof"]["name"] == "clay_tile_roof"
    assert fin["trim_colour"] == BC.ARCHETYPES["romanesque_brick"]["trim"]
    r, gch, b = fin["roof_col"]
    assert r > gch and r > b                                    # NAIP's red, calibrated
    # facade class (window pattern) follows the archetype through the campus_facade hook
    assert campus_facade.building_class("georgian", fin, t, STYLE) == "beaux_arts"


def test_explicit_tags_and_pins_win():
    g = box(0, 0, 40, 18)
    tagged = feature(1, g, {"building": "university", "building:material": "stone", "roof:colour": "#336699",
                            "roof:shape": "flat"})
    pinned = feature(2, g)
    override = feature(3, g, {"building": "yes", "building:colour": "#FFFFFF"})
    feats = [tagged, pinned, override]
    sample = {"rgb": [170, 80, 60], "cue": "pitched", "colour": naip.calibrate([170, 80, 60])}
    st = BC.annotate(feats, STYLE, {id(f): sample for f in feats}, pinned={("way", 2)}, skip_refs={"w/3"})
    assert st["skipped_pinned"] == 1 and st["skipped_override"] == 1
    assert "_arch" not in pinned["tags"] and "_arch" not in override["tags"]
    fin = campus_buildings.finish(tagged["tags"], STYLE, key=1, height=14, area=g.area)
    assert fin["shape"] == "flat"
    assert np.allclose(fin["roof_col"], np.array([0x33, 0x66, 0x99]) / 255)
    assert fin["wall"]["name"] == "sandstone_ashlar"            # OSM's stone, not the archetype's pick


def test_houses_wear_house_walls():
    feats = [feature(i, box(0, 0, 12, 10), {"building": "house"}) for i in range(1, 40)]
    BC.annotate(feats, STYLE, {})
    walls = {f["tags"]["_arch_style"]["wall_material"] for f in feats}
    assert "siding_lap" in walls and walls <= {"siding_lap", "brick_red", "brick_buff"}
    assert all("_facade" in f["tags"] for f in feats)
    block = feature(99, box(0, 0, 80, 70), {"building": "university", "roof:shape": "flat"})
    BC.annotate([block], STYLE, {})
    assert block["tags"]["_arch"] == "campus_hall" and "_facade" not in block["tags"]      # campus facade class
    halls = [feature(i, box(0, 0, 50, 30), {"building": "university"}) for i in range(100, 160)]
    BC.annotate(halls, STYLE, {})
    walls = {f["tags"]["_arch_style"]["wall_material"] for f in halls if f["tags"]["_arch"] == "campus_hall"}
    assert walls == {"brick_red", "limestone_ashlar"}         # the campus mix, minus modern panels (need evidence)


def test_addressed_or_residential_small_buildings_are_houses():
    # Michigan 07 (812 Monroe St): building=yes, 373 m2, 8 m, an address, a flat LiDAR roof -> was a campus brick hall
    porch = feature(1, box(0, 0, 21, 18), {"building": "yes", "addr:housenumber": "812", "height": "8.2",
                                           "roof:shape": "flat"})
    BC.annotate([porch], STYLE, {})
    assert porch["tags"]["_arch"] == "house"
    assert porch["tags"]["_arch_style"]["historic_roof_shapes"] == {"flat": 1.0}        # LiDAR roof kept
    # residential landuse: a small low unaddressed block inside it is a house, the same block outside is not
    land = {"kind": "way", "id": 50, "tags": {"landuse": "residential"}, "xz": box(-100, -100, 0, 100)}
    inside = feature(2, box(-40, 0, -20, 18), {"building": "yes", "height": "8"})
    outside = feature(3, box(20, 0, 40, 18), {"building": "yes", "height": "8"})
    BC.annotate([land, inside, outside], STYLE, {})
    assert inside["tags"]["_arch"] == "house" and outside["tags"]["_arch"] != "house"
    # big or tall addressed buildings stay campus buildings
    hall = feature(4, box(0, 0, 50, 30), {"building": "yes", "addr:housenumber": "500", "height": "16"})
    BC.annotate([hall], STYLE, {})
    assert hall["tags"]["_arch"] != "house"
    # houses can be wood: the house palette has lap siding in light and stained-wood tones
    assert {c for w, c, _ in BC.HOUSE_WALLS if w == "siding_lap"} >= {"#E4E1D8", "#6E5A48"}


def test_naip_only_sets_roof_material_and_colour():
    red = {"rgb": [170, 80, 60], "cue": "pitched", "colour": naip.calibrate([170, 80, 60])}
    grey = {"rgb": [120, 122, 126], "cue": "flat", "colour": naip.calibrate([120, 122, 126])}
    a, b = feature(1, box(0, 0, 40, 20), {"building": "university"}), feature(2, box(0, 0, 40, 20), {"building": "university"})
    st = BC.annotate([a, b], STYLE, {id(a): red, id(b): grey}, classify_buildings=False)
    assert st["classified"] == 0 and st["naip_coloured"] == 2
    assert "_arch" not in a["tags"] and "_facade" not in a["tags"]          # walls / facade untouched
    assert a["tags"]["_arch_style"]["roof_material"] == "clay_tile_roof"
    assert b["tags"]["_arch_style"]["roof_material"] == "slate_roof"
    assert set(a["tags"]["_arch_style"]) <= {"roof_material", "roof_colour", "flat_roof_colour", "roof_tone_var"}


def test_naip_chroma_gain_restores_washed_out_years():
    def paint(img, to_px):
        img[..., :3] = (140, 132, 128)                                  # paving, faintly warm
        img[..., 3] = 60
        fill(img, to_px, -30, -20, 30, 20, (176, 154, 146, 70))          # terracotta, as a hazy NAIP year shows it
    m = mosaic(paint)
    g = naip.chroma_gain(m)
    assert 1.5 <= g <= 2.0
    assert BC.roof_family([176, 154, 146]) != "red" and BC.roof_family(naip.stretch([176, 154, 146], g)) == "red"
    assert naip.stretch([150, 150, 150], g) == pytest.approx([150, 150, 150], abs=0.5)     # neutrals stay neutral
    assert BC.roof_family([50, 65, 65]) != "green"                       # shadowed dark roofing is not copper
    assert BC.roof_family([115, 140, 151]) != "green"                    # blue-grey metal under sky light
    assert BC.roof_family([110, 160, 140]) == "green"                    # verdigris
    assert BC.roof_family([224, 232, 228]) != "green"                    # near-white tint: HLS s 0.17, chroma 0.03


def test_tile_campus_keeps_tile_under_hazy_naip():
    tile = {**STYLE, "roof_material": "clay_tile_roof", "roof_colour": "#A0523C"}
    hazy = {"rgb": [176, 154, 146], "colour": naip.calibrate([176, 154, 146])}       # Purdue terracotta, washed out
    k = BC.naip_roof_knobs(hazy, tile)
    assert k["roof_material"] == "clay_tile_roof"
    r, g, b = (int(k["roof_colour"][i:i + 2], 16) for i in (1, 3, 5))
    assert r > g + 30                                                 # the campus's tile red, not mauve
    slate = {"rgb": [96, 104, 116], "colour": naip.calibrate([96, 104, 116])}         # cool grey: real slate
    assert BC.naip_roof_knobs(slate, tile)["roof_material"] == "slate_roof"
    assert BC.naip_roof_knobs(hazy, STYLE)["roof_material"] != "clay_tile_roof"       # a slate campus: no tile bias


def test_naip_eave_band_colours_pitched_roofs():
    # Purdue: a flat grey membrane centre ringed by red tile eaves; the footprint median is grey
    def paint(img, to_px):
        fill(img, to_px, -30, -20, 30, 20, (175, 85, 60, 60))        # tile ring
        fill(img, to_px, -25, -15, 25, 15, (150, 150, 150, 90))      # flat membrane centre
    s = naip.sample(mosaic(paint), box(-30, -20, 30, 20), PROJ, height_m=1.0)
    assert BC.roof_family(s["rgb"]) in ("grey", "white")
    assert BC.roof_family(s["edge_rgb"]) == "red"
    s["colour"], s["edge_colour"] = naip.calibrate(s["rgb"]), naip.calibrate(s["edge_rgb"])
    k = BC.naip_roof_knobs(s, STYLE)
    assert k["roof_material"] == "clay_tile_roof"
    r, g, b = (int(k["roof_colour"][i:i + 2], 16) for i in (1, 3, 5))
    assert r > g + 20 and r > b + 20                              # pitched roofs: the tile
    r, g, b = (int(k["flat_roof_colour"][i:i + 2], 16) for i in (1, 3, 5))
    assert abs(r - b) < 20                                       # flat roofs: the grey membrane
    # an all-grey roof keeps its median everywhere
    plain = naip.sample(mosaic(lambda img, to_px: fill(img, to_px, -30, -20, 30, 20, (150, 150, 150, 90))),
                        box(-30, -20, 30, 20), PROJ, height_m=1.0)
    assert BC.naip_pitched({**plain, "colour": [0.6] * 3, "edge_colour": [0.6] * 3}).get("_edge") is None


def test_parts_follow_parent_archetype():
    parent = feature(10, box(0, 0, 40, 20), {"building": "church"})
    part = feature(11, box(0, 0, 10, 20), {"building:part": "yes", "building": "yes"}, parent=("way", 10))
    BC.annotate([part, parent], STYLE, {})
    assert part["tags"]["_arch"] == parent["tags"]["_arch"] == "church"


def test_style_for_is_a_noop_without_archetype():
    assert BC.style_for({"building": "yes"}, STYLE) is STYLE
    fin = campus_buildings.finish({"building": "yes"}, STYLE, key=5, height=10, area=400)
    assert fin["trim_colour"] is None
    assert campus_facade.building_class("georgian", fin, {"building": "yes"}, STYLE) == campus_facade.building_class(
        "georgian", fin, {"building": "yes"}, STYLE)


# ------------------------------------------------------------------ gate and privacy

def test_flags_default_off_and_hook_noop():
    feats = [feature(1, box(0, 0, 20, 20))]
    out, st = worldcraft.apply({"region": "u_test"}, feats, PROJ)
    assert out is feats and st == {} and not worldcraft.any_enabled({})
    assert worldcraft.credits({}) == []
    names = [e["name"] for e in worldcraft.credits({"overture_fill": True, "naip_roofs": True})]
    assert "Overture Maps Foundation" in names and any("NAIP" in n for n in names)
    lines = campus_sources.credits({"overture_fill": True})["lines"]
    assert any("Overture" in line for line in lines)


@pytest.mark.parametrize("zone_id,cfg", [
    ("h_private", {"category": "home"}),
    ("u_x", {"home": [1, 2]}),
    ("u_x", {"_private": True}),
    ("stanford", {"category": "university"}),
])
def test_private_zones_never_fetch(zone_id, cfg):
    with pytest.raises(worldcraft.PrivateZoneError):
        worldcraft.check_public(zone_id, cfg, [-83.1, 41.9, -83.0, 42.0])


def test_private_zone_hook_skips_before_any_request(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("fetched for a private zone")
    monkeypatch.setattr(overture, "fetch", boom)
    monkeypatch.setattr(naip, "fetch", boom)
    feats = [feature(1, box(0, 0, 20, 20))]
    out, st = worldcraft.apply({"region": "h_private", "home": [0, 0], "overture_fill": True, "naip_roofs": True},
                               feats, PROJ)
    assert "skipped" in st and out is feats


def test_private_bbox_is_refused(monkeypatch):
    monkeypatch.setattr(worldcraft, "_private_boxes", lambda: [[-83.05, 41.95, -83.04, 41.96]])
    with pytest.raises(worldcraft.PrivateZoneError):
        worldcraft.check_public("u_x", {}, [-83.1, 41.9, -83.0, 42.0])
    worldcraft.check_public("u_x", {}, [-70.1, 41.9, -70.0, 42.0])      # far away: fine


def test_naip_fetch_registers_tiles(monkeypatch, tmp_path):
    """ArcGIS exportImage (EPSG:4326) serves square degree pixels and widens anything else: fetch must ask for
    square-degree tiles that tile the bbox exactly, so a known footprint lands where it is (no shift)."""
    monkeypatch.setattr(naip, "CACHE", tmp_path)
    roof = (-10.0, -6.0, 14.0, 8.0)                     # a known footprint, zone metres
    lat_a, lon_a = PROJ.inv(np.array([roof[0], roof[2]]), np.array([roof[1], roof[3]]))
    calls = []

    def server(bbox, size):
        dx, dy = (bbox[2] - bbox[0]) / size[0], (bbox[3] - bbox[1]) / size[1]
        assert dx == pytest.approx(dy, rel=1e-9), "non-square degree pixels: ArcGIS would widen the extent"
        calls.append((bbox, size))
        lon = bbox[0] + (np.arange(size[0]) + 0.5) * dx
        lat = bbox[3] - (np.arange(size[1]) + 0.5) * dy
        inside = ((lat[:, None] >= lat_a.min()) & (lat[:, None] <= lat_a.max())
                  & (lon[None, :] >= lon_a.min()) & (lon[None, :] <= lon_a.max()))
        img = np.zeros((size[1], size[0], 4), np.uint8)
        img[...] = (95, 130, 70, 200)
        img[inside] = (180, 90, 70, 90)
        return img
    monkeypatch.setattr(naip, "TILE_PX", 60)            # several tiles and seams over a small box
    bbox = worldcraft.fetch_bbox((PROJ.lat0, PROJ.lon0), 40, margin_m=-80)
    m = naip.fetch("t", bbox, export=server)
    assert len(calls) > 4
    assert m.bbox[0] == pytest.approx(bbox[0]) and m.bbox[3] == pytest.approx(bbox[3])
    s = naip.sample(m, box(*roof), PROJ, height_m=20)
    assert s["shift_m"] <= 0.7 and s["rgb"] == pytest.approx([180, 90, 70], abs=1)
    assert naip.fetch("t", bbox, offline=True).image.shape == m.image.shape     # cached with its grid


def test_sunlit_slate_keeps_campus_slate():
    import naip
    slate_campus = {"roof_material": "slate_roof", "roof_colour": "#5D6168", "flat_roof_material": "membrane_roof"}
    sunlit = {"rgb": [202, 205, 207], "colour": naip.calibrate([202, 205, 207])}       # Babson's Park Manor halls
    k = BC.naip_roof_knobs(sunlit, slate_campus)
    assert k["roof_material"] == "slate_roof"
    l = colorsys.rgb_to_hls(*(np.array([int(k["roof_colour"][i:i + 2], 16) for i in (1, 3, 5)]) / 255))[1]
    assert abs(l - colorsys.rgb_to_hls(0x5D / 255, 0x61 / 255, 0x68 / 255)[1]) <= 0.081
    assert BC.naip_roof_knobs(sunlit, {**slate_campus, "roof_material": "clay_tile_roof"})["roof_material"] == "metal_roof"
    bluish = {"rgb": [208, 215, 219], "colour": naip.calibrate([208, 215, 219])}       # HLS s 0.13, chroma 0.04
    assert BC.naip_roof_knobs(bluish, slate_campus)["roof_material"] == "slate_roof"


def test_cool_house_roofs_go_to_neutral_shingle():
    import naip
    style = {"roof_material": "metal_roof", "roof_colour": "#858E91", "flat_roof_material": "membrane_roof"}
    mint = {"rgb": [192, 218, 210], "colour": naip.calibrate([192, 218, 210])}         # Alabama: pale mint house
    blue_grey = {"rgb": [115, 140, 151], "colour": naip.calibrate([115, 140, 151])}
    painted = {"rgb": [40, 90, 160], "colour": naip.calibrate([40, 90, 160])}          # a real blue metal roof
    for s in (mint, blue_grey):
        k = BC.naip_roof_knobs(s, style, house=True)
        assert k["roof_material"] == "shingle_arch"
        r, g, b = (int(k["roof_colour"][i:i + 2], 16) for i in (1, 3, 5))
        h = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[0] * 360
        assert not 140 <= h <= 260 or max(r, g, b) - min(r, g, b) <= 8                # warm / neutral shingle
    assert BC.naip_roof_knobs(mint, style)["roof_material"] == "copper_roof"            # a hall keeps NAIP's call
    assert BC.naip_roof_knobs(painted, style, house=True)["roof_material"] != "shingle_arch"
    slate = {**style, "roof_material": "slate_roof", "roof_colour": "#5D6168"}
    assert BC.naip_roof_knobs(blue_grey, slate, house=True)["roof_material"] == "slate_roof"   # campus's own
    house = BC.is_house({"building": "yes", "addr:housenumber": "812"}, box(0, 0, 10, 12))
    hall = BC.is_house({"building": "yes"}, box(0, 0, 10, 12))
    assert house and not hall and BC.is_house({"building": "yes"}, box(0, 0, 10, 12), residential=True)
    assert BC.is_house({"building": "apartments"}, box(0, 0, 15, 20), residential=True)      # a small walk-up
    assert not BC.is_house({"building": "apartments"}, box(0, 0, 30, 40), residential=True)  # a block

