"""Tests for the 2D tile pipeline. The tests on real data need a built pak:
    tools/.venv/bin/python tools/build_tiles.py paloalto
and are skipped otherwise."""
import json
import os
import struct
import sys

import pytest
from shapely.geometry import Polygon

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import build_tiles as B  # noqa: E402
import osm_common as oc  # noqa: E402
import pnfmt as F  # noqa: E402

REGION_DIR = oc.REPO / "data" / "regions" / "paloalto"
PAK = REGION_DIR / "tiles.pak"
needs_pak = pytest.mark.skipif(not PAK.exists(), reason="run tools/build_tiles.py paloalto first")


@pytest.fixture(scope="module")
def pak():
    return F.read_pak(PAK)


def _tile_at(blobs, z, lat, lon):
    fx, fy = oc.lonlat_to_tile(lon, lat, z)
    key = (z, int(fx), int(fy))
    assert key in blobs, key
    return F.decode_tile(blobs[key])[1]


# ---------------------------------------------------------------- unit tests (no data needed)
def test_triangulate_polygon_with_hole():
    outer = [(0, 0), (100, 0), (100, 100), (0, 100)]
    hole = [(40, 40), (60, 40), (60, 60), (40, 60)]
    pts = B.triangulate(Polygon(outer, [hole]), 0, 0, 1.0)
    assert len(pts) % 3 == 0 and pts
    area = 0
    for i in range(0, len(pts), 3):
        (ax, ay), (bx, by), (cx, cy) = pts[i:i + 3]
        area += abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
    assert area == pytest.approx(100 * 100 - 20 * 20)


def test_tile_math_roundtrip():
    lon, lat = -122.1702, 37.4274
    fx, fy = oc.lonlat_to_tile(lon, lat, 16)
    w, s, e, n = oc.tile_bounds(16, int(fx), int(fy))
    assert w <= lon <= e and s <= lat <= n


def test_simplify_tolerance_overzoom():
    assert B.simplify_tolerance(12, [12, 14, 16], 19) == 8.0   # shown at z12-13
    assert B.simplify_tolerance(16, [12, 14, 16], 19) == 2.0   # shown up to z19


# ---------------------------------------------------------------- real-data tests
@needs_pak
def test_region_json():
    r = json.load(open(REGION_DIR / "region.json"))
    assert r["id"] == "paloalto" and r["format"] == 1 and r["pak"] == "tiles.pak"
    assert r["data_zooms"] == [12, 14, 16] and "OpenStreetMap" in r["attribution"]


@needs_pak
def test_pak_index_sorted_and_aligned():
    data = PAK.read_bytes()
    magic, ver, kind, count, _ = struct.unpack_from("<4sHHII", data, 0)
    assert (magic, ver, kind) == (b"PNPK", 1, F.PAK_KIND_TILES) and count > 0
    keys, prev_end = [], 16 + 20 * count
    for i in range(count):
        k0, k1, k2, off, size = struct.unpack_from("<IIIII", data, 16 + 20 * i)
        keys.append((k0, k1, k2))
        assert off % 16 == 0 and off >= prev_end and off + size <= len(data)
        prev_end = off + size
        assert struct.unpack_from("<4sHHIII", data, off)[3:] == (k0, k1, k2)  # blob header matches key
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    assert {k[0] for k in keys} == {12, 14, 16}


@needs_pak
def test_real_tile_encode_decode_roundtrip(pak):
    _, blobs = pak
    fx, fy = oc.lonlat_to_tile(-122.1702, 37.4274, 16)   # Main Quad
    key = (16, int(fx), int(fy))
    (z, x, y), layers = F.decode_tile(blobs[key])
    assert (z, x, y) == key
    assert F.encode_tile(z, x, y, layers) == blobs[key]
    kinds = [k for k, _, _ in layers]
    assert F.LAYER_BUILDING in kinds and F.LAYER_ROAD in kinds


@needs_pak
def test_all_tiles_valid(pak):
    order = [F.LAYER_WATER, F.LAYER_LANDUSE, F.LAYER_WATERWAY, F.LAYER_BUILDING, F.LAYER_ROAD, F.LAYER_PLACE]
    geom_of = {F.LAYER_WATER: 3, F.LAYER_LANDUSE: 3, F.LAYER_WATERWAY: 2, F.LAYER_BUILDING: 3,
               F.LAYER_ROAD: 2, F.LAYER_PLACE: 1}
    _, blobs = pak
    for key, blob in blobs.items():
        _, layers = F.decode_tile(blob)
        kinds = [k for k, _, _ in layers]
        assert kinds == sorted(kinds, key=order.index), (key, kinds)   # bottom-to-top draw order
        for kind, geom, feats in layers:
            assert geom == geom_of[kind]
            for cls, name, parts in feats:
                assert len(name.encode()) <= 255
                for part in parts:
                    if geom == F.GEOM_TRI:
                        assert len(part) % 3 == 0 and part
                    elif geom == F.GEOM_LINE:
                        assert len(part) >= 2
                    else:
                        assert len(part) == 1
                    for px, py in part:
                        assert -32768 <= px <= 32767 and -32768 <= py <= 32767
                        assert -512 <= px <= 4607 and -512 <= py <= 4607, (key, px, py)


@needs_pak
def test_tiles_cover_bbox(pak):
    _, blobs = pak
    bbox = oc.load_config()["regions"]["paloalto"]["bbox"]
    for z in (12, 14, 16):
        xs, ys = B.tile_range(bbox, z)
        for x in xs:
            for y in ys:
                assert (z, x, y) in blobs


def _roads(layers, name):
    return [cls for kind, _, feats in layers if kind == F.LAYER_ROAD for cls, n, _ in feats if n == name]


@needs_pak
def test_palm_drive_z16(pak):
    layers = _tile_at(pak[1], 16, 37.4370, -122.1672)
    assert 4 in _roads(layers, "Palm Drive")          # secondary


@needs_pak
def test_el_camino_real_z16(pak):
    for lat, lon in [(37.4300, -122.1560), (37.4440, -122.1700)]:
        layers = _tile_at(pak[1], 16, lat, lon)
        assert 3 in _roads(layers, "El Camino Real")  # primary


@needs_pak
def test_caltrain_and_creek_present(pak):
    _, blobs = pak
    # Caltrain near Palo Alto station; San Francisquito Creek near El Camino
    layers = _tile_at(blobs, 16, 37.4430, -122.1650)
    assert any(kind == F.LAYER_ROAD and cls == 11 for kind, _, feats in layers for cls, _, _ in feats)
    layers = _tile_at(blobs, 16, 37.4480, -122.1720)
    assert any(kind == F.LAYER_WATERWAY for kind, _, _ in layers)


@needs_pak
def test_z12_generalised(pak):
    _, blobs = pak
    for key, blob in blobs.items():
        if key[0] != 12:
            continue
        for kind, _, feats in F.decode_tile(blob)[1]:
            assert kind != F.LAYER_BUILDING
            if kind == F.LAYER_ROAD:
                assert {c for c, _, _ in feats} <= {1, 2, 3, 4, 5, 11, 12}


@needs_pak
def test_named_buildings_z16_only(pak):
    _, blobs = pak
    seen = set()
    for key, blob in blobs.items():
        for kind, _, feats in F.decode_tile(blob)[1]:
            if kind == F.LAYER_PLACE:
                for cls, name, _ in feats:
                    if cls == 4:
                        assert key[0] == 16 and name
                        seen.add(name)
    assert "Hoover Tower" in seen or any("Hoover" in n for n in seen)


# ---------------------------------------------------------------- buildings vs. walkways under roofs
def test_cut_out_buildings_unit():
    from shapely.geometry import LineString, box
    import shapely
    blds = [box(0, 0, 10, 10)]
    tree = shapely.STRtree(blds)
    # crosses the building: only the outside parts survive
    g = B.cut_out_buildings(LineString([(-5, 5), (15, 5)]), blds, tree)
    assert g is not None and abs(g.length - 10) < 1e-4
    assert not blds[0].buffer(-0.01).intersects(g)
    # entirely inside (an arcade): dropped
    assert B.cut_out_buildings(LineString([(1, 1), (9, 1)]), blds, tree) is None
    # running along the wall (on the boundary) and away from it: untouched
    along = LineString([(0, -1), (0, 11)])
    assert B.cut_out_buildings(along, blds, tree).length == along.length
    far = LineString([(20, 0), (30, 0)])
    assert B.cut_out_buildings(far, blds, tree) is far


REGION_OSM = oc.CACHE / "region_paloalto.osm"
needs_osm = pytest.mark.skipif(not (PAK.exists() and REGION_OSM.exists()), reason="needs the cached region OSM + pak")
# multipolygon buildings (relations with inner rings) that must be filled at z16
MP_BUILDINGS = {35820: "Main Quad", 12236339: "Cantor Arts Center", 18564360: "Stanford Stadium"}


@pytest.fixture(scope="module")
def osm_areas():
    osm = oc.load_osm(REGION_OSM, bbox=tuple(oc.load_config()["regions"]["paloalto"]["bbox"]))
    return {(f.osm_type, f.osm_id): f for f in osm.areas}


def _z16_layer(blobs, geom_ll, layer, geom):
    """Union of a layer's z16 primitives (triangles -> polygons, lines -> lines) over the tiles
    touched by geom_ll, in global z16 units; and geom_ll projected to the same units."""
    import shapely
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    W = (2 ** 16) * F.VT_EXTENT
    g = shapely.affinity.scale(B.project_world(geom_ll), W, W, origin=(0, 0))
    x0, y0, x1, y1 = (int(v // F.VT_EXTENT) for v in g.bounds)
    out = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            if (16, x, y) not in blobs:
                continue
            ox, oy = x * F.VT_EXTENT, y * F.VT_EXTENT
            for kind, gm, feats in F.decode_tile(blobs[(16, x, y)])[1]:
                if kind != layer or gm != geom:
                    continue
                for cls, _, parts in feats:
                    for p in parts:
                        pts = [(a + ox, b + oy) for a, b in p]
                        if geom == F.GEOM_TRI:
                            out += [Polygon(pts[i:i + 3]).buffer(0.5) for i in range(0, len(pts), 3)]
                        elif len(pts) >= 2:
                            out.append((cls, LineString(pts)))
    if geom == F.GEOM_TRI:
        return g, unary_union(out) if out else Polygon()
    return g, out


@needs_osm
@pytest.mark.parametrize("rel_id", sorted(MP_BUILDINGS))
def test_multipolygon_buildings_filled_z16(pak, osm_areas, rel_id):
    f = osm_areas[("relation", rel_id)]
    assert f.tags.get("building") and f.tags.get("name") == MP_BUILDINGS[rel_id]
    assert f.geom.geom_type == "MultiPolygon" or len(f.geom.interiors) >= 1    # really has holes
    g, fill = _z16_layer(pak[1], f.geom, F.LAYER_BUILDING, F.GEOM_TRI)
    covered = g.intersection(fill).area / g.area
    assert covered > 0.97, (MP_BUILDINGS[rel_id], covered)
    # holes (courtyards) stay open: building fill there is only what other buildings put there
    for hole in (g.interiors if g.geom_type == "Polygon" else []):
        h = Polygon(hole).buffer(-40)
        if h.area > 1e5:
            assert h.intersection(fill).area / h.area < 0.5


@needs_osm
def test_main_quad_arcade_footways_not_drawn_over_fill(pak, osm_areas):
    """The Quad's arcade walkways (plain highway=footway inside the building) must not be drawn on
    top of the building: that is what made the Quad look unfilled at z16+."""
    f = osm_areas[("relation", 35820)]
    g, lines = _z16_layer(pak[1], f.geom, F.LAYER_ROAD, F.GEOM_LINE)
    inner = g.buffer(-16)                      # 1 px at z16, ignores paths on the outline
    inside = sum(ln.intersection(inner).length for cls, ln in lines if cls in B.UNDER_ROOF_CLS)
    m_per_unit = 40075016.0 * 0.794 / ((2 ** 16) * F.VT_EXTENT)      # cos(37.43 deg)
    assert inside * m_per_unit < 60, inside * m_per_unit             # was ~1.9 km
