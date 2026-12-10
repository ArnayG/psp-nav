"""Stanford Open Campus Map trees (tools/stanford_ocm_trees.py), far palm silhouettes (zone_far) and the ground
helpers (tools/stanford_ocm_ground.py). Tests that need the downloaded dataset skip without it."""
import copy
import math
from pathlib import Path
import sys

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stanford_ocm as O  # noqa: E402
import stanford_ocm_ground as G  # noqa: E402
import stanford_ocm_trees as S  # noqa: E402
import zone_far  # noqa: E402
from models import trees  # noqa: E402
from zone_common import Proj  # noqa: E402

STANFORD = Proj(37.4274, -122.1702)
HAVE_TREES = S.CSV.is_file() and S.PROTO_GLB.is_file()


def _tree(kind, x, z, h=10.0, w=10.0, key=0):
    return {"kind": kind, "x": x, "z": z, "h": h, "w": w, "variant": key % trees.N_YAW, "tint": None, "proto": kind,
            "key": key}


def test_species_map_to_real_kinds():
    for fam, (kind, rgb) in S.SPECIES.items():
        assert kind in trees._KINDS, fam
        assert rgb is None or (len(rgb) == 3 and all(0.3 < c < 1.5 for c in rgb))
    for kind, lean in S.LEAN.items():
        assert trees._KINDS.get(lean) and len(trees.templates(lean)[0][0]) < len(trees.templates(kind)[0][0])


def test_shrubs_are_not_trees():
    for p in ("hedge_0", "bunchgrass_2", "groundcover_4", "shrub_native_1", "india_hawthorn_2", "vine_3", "cycad_0"):
        assert not S.is_tree(p)
    for p in ("coast_live_oak_3", "canary_island_date_palm_1", "london_plane_0", "young_tree_1"):
        assert S.is_tree(p)


def test_thin_merges_woods_keeps_palms_and_fits_budget():
    rng = np.random.default_rng(3)
    # a dense oak wood (3 m spacing, 10 m crowns) and a palm avenue in one chunk
    wood = [_tree("coast_live_oak", 10 + 3 * i, 10 + 3 * j, 8 + rng.random() * 4, 10, i * 20 + j)
            for i in range(10) for j in range(10)]
    palms = [_tree("canary_palm", 60 + 0.5 * k, 5 + 2.0 * k, 16, 12, 500 + k) for k in range(20)]   # 2 m apart
    kept, st, dropped = S.thin(copy.deepcopy(wood + palms), 128, chunk_tris=1000, outer_tris=300)
    assert st["merged"] > 0
    assert sum(t["kind"] == "canary_palm" for t in kept) == 20            # rows are never merged or dropped first
    assert sum(S.tris_of(t["kind"]) for t in kept) <= 1000
    assert len(kept) + len(dropped) + st["merged"] == len(wood) + len(palms)
    if dropped:                                                            # the smallest go first
        assert max(t["h"] * t["w"] for t in dropped) <= min(t["h"] * t["w"] for t in kept if t["kind"] != "canary_palm") + 1e-9


def test_thin_lean_outside_core():
    ts = [_tree("coast_live_oak", 20.0 * i + 5, 50.0, key=i) for i in range(5)]
    core = shapely.box(-1000, -1000, -500, -500)                         # chunk (0, 0) is outside it
    kept, st, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=1000, outer_tris=300, core=core)
    assert {t["kind"] for t in kept} == {"oak_lean"} and st["lean"] == 5
    kept, st, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=1000, outer_tris=300, core=shapely.box(-500, -500, 500, 500))
    assert {t["kind"] for t in kept} == {"coast_live_oak"} and st["lean"] == 0


def test_thin_headroom_and_hot_views():
    """A full chunk keeps only MIN_ROOM of trees, and those past its headroom come out spare (procedural: cut before
    the facades); a hot view chunk keeps the planted inventory species before the generic woods."""
    ts = [_tree("coast_live_oak", 4.0 * i + 2, 50.0, 10.0, 8, key=i) for i in range(30)]
    kept, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=1000, outer_tris=300, room=lambda ck: 100)
    assert sum(S.tris_of(t["kind"]) for t in kept) <= S.MIN_ROOM
    assert all(t["spare"] for t in kept)                                   # 100 - SPARE_MARGIN < 0
    kept, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=1000, outer_tris=300, room=lambda ck: 5000)
    assert not any(t["spare"] for t in kept)
    kept, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=1000, outer_tris=300, room=lambda ck: S.SPARE_MARGIN + 100)
    acc = 0
    for t in kept:
        acc += S.tris_of(t["kind"])
        assert t["spare"] == (acc > 100)
    mix = [_tree("coast_live_oak", 4.0 * i + 2, 20.0, 14.0, 10, key=i) for i in range(30)] + \
          [_tree("olive", 4.0 * i + 2, 90.0, 6.0, 5, key=100 + i) for i in range(10)]
    for t in mix:
        t["proto"] = t["kind"] + "_01"                                      # dataset prototype names
    hot = shapely.Point(64, 64).buffer(10)
    kept, _, _ = S.thin(copy.deepcopy(mix), 128, chunk_tris=1000, outer_tris=300, hot=hot, hot_tris=300)
    assert sum(t["kind"] == "olive" for t in kept) == 10                  # inventory before volume
    assert sum(S.tris_of(t["kind"]) for t in kept) <= 300


def test_thin_keeps_palm_avenues_whole():
    """Palm Drive outside the core: 24 canary palms in one chunk outlive its 200-tri outer budget; the oaks go."""
    palms = [_tree("canary_palm", 60.0, 5.0 * k + 2, 18.0, 6, key=k) for k in range(24)]
    oaks = [_tree("coast_live_oak", 20.0 + 8 * k, 30.0, 12.0, 12, key=100 + k) for k in range(10)]
    core = shapely.box(-1000, -1000, -500, -500)
    kept, _, dropped = S.thin(copy.deepcopy(palms + oaks), 128, chunk_tris=700, outer_tris=200, core=core)
    assert sum(t["kind"] == "canary_palm" for t in kept) == 24
    assert all(t["kind"] != "canary_palm" for t in dropped) and dropped


def test_thin_boost_raises_budget_within_room():
    """A boost spot (Lake Lagunita's rim) lifts a chunk's tree budget, but never past its headroom."""
    ts = [_tree("oak_lean", 3.0 * (i % 40) + 2, 3.0 * (i // 40) + 2, 9.0, 4, key=i) for i in range(160)]
    base, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=700, outer_tris=200)
    up, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=700, outer_tris=200, boost=lambda box: 1400)
    n = lambda kept: sum(S.tris_of(t["kind"]) for t in kept)
    assert n(base) <= 700 < n(up) <= 1400
    capped, _, _ = S.thin(copy.deepcopy(ts), 128, chunk_tris=700, outer_tris=200, boost=lambda box: 1400,
                          room=lambda ck: 500)
    assert n(capped) <= 500


def test_dry_basin_is_grass_with_a_damp_centre():
    """Lake Lagunita: terrain colours, golden grass at the rim side and darker in the low centre; the flat lakebed
    paint goes and the shore footway becomes the dirt loop trail."""
    bed = shapely.Point(0, 0).buffer(150)
    X, Z = np.meshgrid(np.arange(-200, 201, 4.0), np.arange(-200, 201, 4.0))
    H = 10.0 + np.hypot(X, Z) / 50.0                                   # a bowl: 10 m low centre
    lc = np.full(X.shape + (3,), 0.5)
    out = G.basin_colours(lc, X, Z, [bed], H)
    assert np.allclose(out[0, 0], 0.5)                                 # outside the basin: unchanged
    centre, rim = out[50, 50], out[50, 50 + 30]                        # 0 m and 120 m from the centre
    assert centre.sum() < rim.sum()                                    # damp low centre darker than the grass
    assert rim[0] > rim[2] + 0.15 and rim[1] > rim[2] + 0.1            # golden, not grey or blue
    trail = shapely.LineString([(-170, 0), (-170, 50)]).buffer(1.5)
    away = shapely.LineString([(300, 0), (300, 50)]).buffer(1.5)
    paint = {"lakebed": [bed], "footway": [trail, away], "path": []}
    rep = {}
    G.basin_paint(paint, rep, log=lambda *a: None)
    assert paint["lakebed"] == [] and len(paint["footway"]) == 1 and paint["path"]
    assert rep["ocm_basin"]["trail_m2"] > 100


def test_tint_abgr():
    from zone_common import pack_abgr
    C = pack_abgr(np.array([[0.5, 0.5, 0.5]]))
    out = zone_far._abgr_to_rgb(S.tint_abgr(C, (1.2, 1.0, 0.5)))
    assert np.allclose(out[0], [0.6, 0.5, 0.25], atol=1 / 255)
    assert (S.tint_abgr(C, (1, 1, 1)) >> 24 == 255).all()


def test_frame_origin_and_inverse():
    fr = O.Frame(STANFORD)
    x, z = fr.xz(0.0, 0.0)
    assert abs(float(x) + 5.54) < 0.05 and abs(float(z) + 9.53) < 0.05
    inv = G.InverseFrame(fr)
    px, pz = np.array([0.0, 1200.0, -900.0]), np.array([0.0, -800.0, 1500.0])
    bx, bz = inv.xz(*fr.xz(px, pz))
    assert np.abs(bx - px).max() < 0.05 and np.abs(bz - pz).max() < 0.05


def test_far_palms_keep_their_silhouette():
    pts = [(10.0 * k, 0.0, 5.0, 16.0, 1.0, "canary_palm") for k in range(10)] + \
          [(5.0 + k, 0.0, 60.0, 9.0, 1.25, "broadleaf") for k in range(10)]
    _, (P, C), steps = zone_far.fit_far([], [], pts, 700)
    assert (len(P) - 10 * zone_far.PALM_FAR_TRIS) % zone_far.BLOB_TRIS == 0 and len(P) > 10 * zone_far.PALM_FAR_TRIS
    tall = P[P[..., 1].max(axis=1) > 12.0]
    assert len(tall) >= 10 * 5                       # palm heads up at 16 m, not merged into a 9 m blob
    # a tight budget cuts palms (tallest kept) before it breaks the cap
    _, (P2, _), steps2 = zone_far.fit_far([], [], pts, 60)
    assert len(P2) <= 60 and "palms_cut" in steps2
    # a hot view chunk keeps only max_palms silhouettes, the rest join the blobs
    _, (P3, _), steps3 = zone_far.fit_far([], [], pts, 700, max_palms=3)
    assert (len(P3) - 3 * zone_far.PALM_FAR_TRIS) % zone_far.BLOB_TRIS == 0 and "palms_cut" in steps3
    assert len(P3) < len(P)


def test_new_species_shapes():
    """Each species reads by its silhouette: fan palms are poles, stone pines umbrellas, redwoods spires."""
    def span(kind):
        P, _ = trees.templates(kind)[0]
        return max(np.ptp(P[..., 0]), np.ptp(P[..., 2]))
    assert span("fan_palm") < 0.25 < span("redwood") < span("pine") < span("coast_live_oak") <= span("stone_pine") + 0.1
    P, _ = trees.templates("stone_pine")[0]
    crown = P[P[..., 1].min(axis=1) > 0.5]
    assert len(crown) and crown[..., 1].min() > 0.6       # an umbrella high on a bare trunk


@pytest.mark.skipif(not HAVE_TREES, reason="Stanford Open Campus Map vegetation not downloaded")
def test_dataset_trees_in_zone():
    d = S.load_trees()
    assert 50000 < len(d["x"]) < 60000
    fams = {S.family(p) for p in np.unique(d["proto"])}
    assert fams <= set(S.SPECIES), fams - set(S.SPECIES)
    tr = S.zone_trees(O.Frame(STANFORD), d, lambda x, z: (np.abs(x) < 400) & (np.abs(z) < 400))
    assert len(tr) > 3000
    palms = [t for t in tr if t["kind"] == "canary_palm"]
    assert len(palms) > 60 and np.median([t["h"] for t in palms]) > 12
    assert all(t["key"] % trees.N_YAW == t["variant"] for t in tr[:500])


@pytest.mark.skipif(not G.BUNDLE.is_file(), reason="Stanford Open Campus Map ground bundle not downloaded")
def test_oval_lawn_is_inset():
    lawn = G.oval_lawn(O.Frame(STANFORD))
    assert 12000 < lawn.area < 20000                     # the real lawn, inside the loop road's parking lane
    assert lawn.contains(shapely.Point(65, -290))
