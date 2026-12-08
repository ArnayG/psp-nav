"""tools/zone_water.py: river polygonisation, surface height, pool depth, enclosures, chunk index, water.bin
round trip, and the nav cut at water. Synthetic fixtures only."""
import math
import os
import sys

import pytest
from shapely.geometry import LineString, Point, Polygon, box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import zone_nav as zn  # noqa: E402
import zone_water as zw  # noqa: E402


def slope(x, z):        # synthetic terrain: rises 0.1 m per metre to the east
    return 0.1 * x


def flat(x, z):
    return 0.0


# ---------------------------------------------------------------- polygonisation
def test_river_line_uses_its_width_tag():
    ln = LineString([(0, 0), (100, 0)])
    p = zw.line_polygon(ln, {"waterway": "river", "width": "20"})
    assert p.area == pytest.approx(100 * 20, rel=0.01)
    assert p.bounds[1] == pytest.approx(-10, abs=0.01) and p.bounds[3] == pytest.approx(10, abs=0.01)


@pytest.mark.parametrize("ww,w", [("river", 12.0), ("stream", 3.0), ("canal", 8.0)])
def test_river_line_default_width_by_type(ww, w):
    p = zw.line_polygon(LineString([(0, 0), (0, 50)]), {"waterway": ww, "width": "bogus"})
    assert p.area == pytest.approx(50 * w, rel=0.01)


def test_culverts_and_untyped_lines_are_skipped():
    assert zw.line_kind({"waterway": "stream", "tunnel": "culvert"}) is None
    assert zw.line_kind({"waterway": "ditch"}) is None
    assert zw.line_kind({"waterway": "canal"}) == zw.CANAL


def test_area_kinds():
    assert zw.area_kind({"leisure": "swimming_pool"}) == zw.POOL
    assert zw.area_kind({"leisure": "swimming_pool", "indoor": "yes"}) is None
    assert zw.area_kind({"leisure": "swimming_pool", "swimming_pool": "hot_tub"}) == zw.SPA
    assert zw.area_kind({"amenity": "fountain"}) == zw.FOUNTAIN
    assert zw.area_kind({"natural": "water", "water": "river"}) == zw.RIVER
    assert zw.area_kind({"waterway": "riverbank"}) == zw.RIVER
    assert zw.area_kind({"natural": "water"}, 500) == zw.POND
    assert zw.area_kind({"natural": "water"}, 1e6) == zw.LAKE
    assert zw.area_kind({"natural": "water", "water": "wastewater"}) is None
    assert zw.area_kind({"building": "yes"}) is None


def test_lines_only_fill_where_no_area_covers_them():
    pond = box(40, -20, 60, 20)
    river = LineString([(0, 0), (100, 0)])
    bodies = zw.make_bodies([({"natural": "water", "water": "pond"}, pond)],
                            [({"waterway": "river", "width": "6"}, river)], [], None, flat, 0.15)
    kinds = sorted(zw.KIND_NAMES[b.kind] for b in bodies)
    assert kinds == ["pond", "river", "river"]                     # the line, split by the pond
    union = sum(b.geom.area for b in bodies)
    assert union == pytest.approx(pond.area + 6 * 80, rel=0.02)     # no overlap


# ---------------------------------------------------------------- surface height
def test_surface_is_the_low_shoreline_terrain():
    pond = box(0, 0, 50, 20)          # shore terrain from 0 (west) to 5 m (east)
    s = zw.surface_from_shore(zw.shoreline(pond), slope)
    assert 0.0 <= s <= 0.5             # the 5th percentile: the low (west) end, not the mean (2.5)
    b = zw.make_bodies([({"natural": "water", "water": "pond"}, pond)], [], [], None, slope, 0.15)[0]
    assert b.surface == pytest.approx(s + 0.15, abs=1e-6)          # + paint lift: the level you stand on


def test_frame_cut_edges_are_not_shore():
    lake = box(0, 0, 100, 100)
    frame = box(-50, -50, 60, 150)    # the zone ends at x = 60: the cut edge is not a shore
    high_east = lambda x, z: 0.0 if x < 1 else (9.0 if x > 59 else 3.0)
    bodies = zw.make_bodies([({"natural": "water", "water": "lake"}, lake)], [], [], frame, high_east, 0.0)
    assert len(bodies) == 1
    assert bodies[0].geom.bounds[2] == pytest.approx(60)
    sh = zw.shoreline(bodies[0].geom, frame.boundary.buffer(1.0))
    assert sh.length == pytest.approx(60 + 100 + 60, rel=0.05)


def test_steep_river_steps_down_in_pieces():
    river = LineString([(0, 0), (600, 0)])
    bodies = zw.make_bodies([], [({"waterway": "river", "width": "10"}, river)], [], None, lambda x, z: -0.05 * x, 0.0)
    assert len(bodies) >= 4                                        # 30 m of fall over 600 m
    by_x = sorted(bodies, key=lambda b: b.geom.centroid.x)
    surf = [b.surface for b in by_x]
    assert all(a >= b - 0.01 for a, b in zip(surf, surf[1:]))      # downhill all the way
    assert all(b.flags & zw.F_FLOW and b.flow[0] > 120 for b in bodies)   # flows east


def test_flat_river_stays_one_body():
    river = LineString([(0, 0), (600, 0)])
    bodies = zw.make_bodies([], [({"waterway": "river"}, river)], [], None, flat, 0.0)
    assert len(bodies) == 1 and bodies[0].depth == 3.0 and bodies[0].shelf == 6.0


# ---------------------------------------------------------------- pools
def test_pool_depth_and_flags():
    pool = box(0, 0, 10, 5)
    b = zw.pool_body(pool, lambda x, z: 2.0, 0.15)
    assert b.kind == zw.POOL and b.depth == pytest.approx(1.6) and b.edge == pytest.approx(1.6)
    assert b.flags & zw.F_HARD and b.flags & zw.F_LIT and b.shelf == 0
    assert b.surface == pytest.approx(2.0 + 0.15 - zw.COPING)       # just under the deck
    assert 1.2 <= b.depth <= 2.0
    spa = zw.pool_body(pool, flat, 0.15, kind=zw.SPA)
    assert spa.depth == pytest.approx(0.9)                          # wading only
    f = zw.make_bodies([], [], [(0.0, 0.0, 2.2)], None, flat, 0.15)[0]
    assert f.kind == zw.FOUNTAIN and f.depth == pytest.approx(0.4) and f.flags & zw.F_NODRAW


def test_pool_inside_enclosure():
    pool = box(-3.0, 10.0, 5.0, 15.0)
    cage = box(-6.0, 8.0, 8.0, 18.0)
    assert zw.inside_enclosure(pool, cage)
    assert not zw.inside_enclosure(box(-3.0, 10.0, 9.0, 15.0), cage)   # sticks out through the screen


def test_private_entry_schema_and_enclosure_check():
    logs = []
    to = lambda x, z: (x + 100.0, z - 50.0)                           # a hero frame shifted into the zone
    entries = [{"rect": [0, 8, 0, 4], "enclosure_rect": [-2, 10, -2, 6], "deck_y": 0.3, "depth": 1.8, "shallow": 1.0},
               {"polygon": [[20, 0], [24, 0], [24, 4], [20, 4]], "kind": "spa", "enclosure": [[21, 1], [23, 1], [23, 3]]}]
    bodies = zw.pool_entries(entries, to, None, flat, 0.15, True, zw.HERO_DRAW_CM, house=box(90, -60, 110, -55),
                             log=logs.append)
    assert len(bodies) == 2
    a, s = bodies
    assert a.geom.bounds == pytest.approx((100, -50, 108, -46))
    assert a.depth == pytest.approx(1.8) and a.edge == pytest.approx(1.0)
    assert a.shelf == pytest.approx(0.4 * 4)                        # shallow at the walls, deep in the middle
    assert a.surface == pytest.approx(0.15 + 0.3 - zw.COPING)
    assert a.flags & zw.F_PRIVATE and a.flags & zw.F_LIT and a.ladder is not None
    assert a.geom.buffer(0.01).contains(Point(a.ladder))
    assert s.kind == zw.SPA
    assert "OK" in logs[0] and "WARNING" in logs[1]


# ---------------------------------------------------------------- chunk index
def test_ring_clip_keeps_a_margin():
    lake = box(-500, -500, 500, 500)
    rings = zw.clip_rings(lake, (0, 0, 128, 128))
    assert len(rings) == 1
    xs = [v[0] / zw.Q for v in rings[0]]
    assert min(xs) == pytest.approx(-zw.SHORE_MARGIN) and max(xs) == pytest.approx(128 + zw.SHORE_MARGIN)


def test_mask_cells_and_triangles_cover_the_chunk_part_once():
    pond = Polygon([(3, 3), (60, 3), (60, 45), (3, 45)])
    mask, tris = zw.draw_tris(pond, (0, 0, 128, 128), 8.0)
    full = sum(bin(r).count("1") for r in mask)
    assert full == 6 * 4                                            # cells 8..56 x 8..40
    assert mask[1] & (1 << 1) and not mask[0] & 1
    tri_area = sum(abs(Polygon(t).area) for t in tris)
    assert full * 64 + tri_area == pytest.approx(pond.area, rel=1e-6)
    _, ptris = zw.draw_tris(box(0, 0, 10, 5), (0, 0, 128, 128), 8.0, sub=2.0)
    assert len(ptris) == 2 * 5 * 3                                  # a 2 m sub-grid
    assert max(Polygon(t).length for t in ptris) < 2 * (2 + 2 + math.hypot(2, 2))


def test_water_bin_round_trip(tmp_path):
    bodies = [zw.pool_body(box(10, 10, 20, 15), lambda x, z: 1.0, 0.15, ladder=(10.5, 12.0)),
              zw.Body(box(-140, -20, 140, 300), zw.LAKE, zw.F_SEASONAL, -2.5, draw_cm=7)]
    chunks = zw.chunk_pieces(bodies, 128.0)
    path = tmp_path / "water.bin"
    size = zw.write_water(path, bodies, chunks, 128.0)
    data = path.read_bytes()
    assert size == len(data) and size % 4 == 0 and data[:4] == b"PNWT"
    w = zw.read_water(str(path))
    assert w["chunk_size"] == 128.0 and len(w["bodies"]) == 2
    p, l = w["bodies"]
    assert p["kind"] == zw.POOL and p["depth"] == pytest.approx(1.6) and p["edge"] == pytest.approx(1.6)
    assert p["ladder"] == pytest.approx((10.5, 12.0)) and p["flags"] & zw.F_HARD
    assert l["surface"] == pytest.approx(-2.5) and l["shelf"] == pytest.approx(8.0) and l["flags"] & zw.F_SEASONAL
    assert l["draw"] == pytest.approx(0.07)
    assert set(w["chunks"]) == set(chunks)
    keys = list(w["chunks"])
    assert keys == sorted(keys)
    # the lake fills chunk (0, 0) except the pool: full cells there, and the pool piece has explicit tris
    pcs = w["chunks"][(0, 0)]
    assert {pc["body"] for pc in pcs} == {0, 1}
    lake_pc = [pc for pc in pcs if pc["body"] == 1][0]
    assert sum(bin(r).count("1") for r in lake_pc["mask"]) > 100
    pool_pc = [pc for pc in pcs if pc["body"] == 0][0]
    assert pool_pc["tris"] and all(i < len(pool_pc["verts"]) for t in pool_pc["tris"] for i in t)
    # q8 quantisation round-trips the pool corners exactly
    assert (10.0, 10.0) in pool_pc["rings"][0] and (20.0, 15.0) in pool_pc["rings"][0]


def test_quantise_range():
    assert zw.quantise(4095.0) == 32760
    with pytest.raises(AssertionError):
        zw.quantise(5000.0)


# ---------------------------------------------------------------- NPC paths
def test_nav_edges_are_cut_at_water_but_keep_bridges():
    river = ({"natural": "water", "water": "river"}, box(-1000, 40, 1000, 60))
    pool = ({"leisure": "swimming_pool"}, box(200, -10, 210, 10))
    bridge = ({"highway": "footway", "bridge": "yes"}, LineString([(0, 30), (0, 70)]))
    water = zw.water_obstacles([river, pool], [], [bridge])
    over_bridge = LineString([(0, 0), (0, 100)])
    through_river = LineString([(50, 0), (50, 100)])
    through_pool = LineString([(190, 0), (220, 0)])
    cut = zn.split_by_obstacles([over_bridge, through_river, through_pool], water)
    by_src = {}
    for ln, i in cut:
        by_src.setdefault(i, []).append(ln)
    assert len(by_src[0]) == 1 and by_src[0][0].length == pytest.approx(100)     # bridges stay open
    assert len(by_src[1]) == 2 and all(not ln.intersects(river[1]) for ln in by_src[1])
    assert len(by_src[2]) == 2 and all(not ln.intersects(pool[1]) for ln in by_src[2])


def test_big_pools_get_a_coarser_grid():
    assert zw.pool_sub(9 * 5, 128) == 2.0                    # a back-yard pool keeps the 2 m ripple grid
    assert zw.pool_sub(15 * 25, 128) == 4.0                  # a 25 m club pool: 4 m cells
    assert zw.pool_sub(25 * 50, 128) == 8.0                  # a 50 m competition pool: 8 m cells
    assert zw.pool_sub(100 * 100, 128) == 8.0                # never coarser than one mask cell
    for area in (10, 300, 1250, 5000, 50000):
        s = zw.pool_sub(area, 128)
        assert (128 / s).is_integer() and (area / (s * s) <= zw.POOL_CELLS or s == 128 / zw.GRID)
    big = box(0, 0, 50, 25)
    _, tris = zw.draw_tris(big, (0, 0, 128, 128), 8.0, zw.pool_sub(big.area, 128))
    assert len(tris) <= 2 * zw.POOL_CELLS * 1.5


def test_osm_source_record_survives_a_moved_repo(tmp_path, monkeypatch):
    zdir = tmp_path / "z"
    zdir.mkdir()
    (zdir / "zone.json").write_text('{"origin": [0, 0]}')
    cache = tmp_path / "repo" / "tools" / "cache"
    cache.mkdir(parents=True)
    (cache / "x.osm").write_text("")
    (zdir / ".osm-source").write_text('{"path": "/old/place/psp-nav/tools/cache/x.osm"}')
    monkeypatch.setattr(zw, "ROOT", str(tmp_path / "repo"))
    seen = {}

    def fake_read(path, *a, **k):
        seen["path"] = path
        raise RuntimeError("stop")

    monkeypatch.setattr(zw, "read_osm", fake_read)
    with pytest.raises(RuntimeError):
        zw.build("z", str(zdir))
    assert seen["path"] == str(cache / "x.osm")
