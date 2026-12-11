"""Tests for the extra campus landmarks (tools/zone_landmarks.py, tools/models/*).

Unit tests build every landmark from the cached OSM extract and DEM (skipped when the caches are
missing); the data test cross-checks the built chunks.pak (skipped until build_zone.py has run)."""
import math
import os
import struct
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

import pnfmt as F  # noqa: E402

CACHE = os.path.join(TOOLS, "cache")
DEM = tuple(os.path.join(CACHE, f"dem_stanford.{ext}") for ext in ("tif", "json"))
HAVE_CACHE = all(os.path.exists(path) for path in (os.path.join(CACHE, "osm_zone_stanford.json"), *DEM))
ZDIR = os.path.join(os.path.dirname(TOOLS), "data", "zones", "stanford")
HAVE_DATA = os.path.exists(os.path.join(ZDIR, "chunks.pak"))
TRI_LIMIT = 6000


@pytest.fixture(scope="module")
def built():
    if not HAVE_CACHE:
        pytest.skip("OSM/DEM caches missing (run fetch_dem.py / build_zone.py once)")
    import shapely
    import zone_osm
    import zone_landmarks
    from fetch_dem import Dem
    from zone_common import Proj, load_zone_cfg
    from zone_terrain import Terrain
    cfg = load_zone_cfg("stanford")
    proj = Proj(*cfg["origin"])
    cs = float(cfg["chunk_size"])
    w, s, e, n = cfg["bbox"]
    x0, z1 = proj.fwd(s, w)
    x1, z0 = proj.fwd(n, e)
    cr = (int(math.floor(x0 / cs)), int(math.floor(z0 / cs)), int(math.floor(x1 / cs)), int(math.floor(z1 / cs)))
    T = Terrain(Dem("stanford", paths=DEM), proj, cr, cs, cfg.get("terrain_cell_m", 4))
    _, polys, _ = zone_osm.load("stanford", cfg["bbox"])
    for f in polys:
        f["xz"] = shapely.transform(f["geom"], lambda a: np.column_stack([(a[:, 0] - proj.lon0) * proj.kx,
                                                                          -(a[:, 1] - proj.lat0) * proj.kz]))
    byid = {f["id"]: f for f in polys}
    lms = {lm["key"]: lm for lm in zone_landmarks.build_extra_landmarks(polys, T, proj)}
    return lms, byid, T, zone_landmarks


def test_all_landmarks_present(built):
    lms, _, _, zl = built
    want = set(zl.LANDMARK_OSM) | {k for k in zl.MINOR_OSM if k != "sunken_diamond_stadium"}
    assert set(lms) == want, want ^ set(lms)


def test_triangle_budget_and_nonempty(built):
    lms, _, _, _ = built
    for key, lm in lms.items():
        n = len(lm["mesh"])
        assert 50 < n <= TRI_LIMIT, (key, n)
        assert lm["report"]["tris"] == n


def test_positions_match_osm(built):
    from shapely.geometry import Point, Polygon
    lms, byid, _, _ = built
    for key, lm in lms.items():
        f = byid[lm["report"]["osm_id"]]
        g = f["xz"]
        if key == "stanford_stadium":                   # the bowl is centred on the field (the hole)
            g = max((Polygon(h) for h in g.interiors), key=lambda p: p.area)
        c = g.centroid
        P, _, _ = lm["mesh"].arrays()
        V = P.reshape(-1, 3)
        bx, bz = (V[:, 0].min() + V[:, 0].max()) / 2, (V[:, 2].min() + V[:, 2].max()) / 2
        assert math.hypot(bx - c.x, bz - c.y) < 10.0, (key, bx - c.x, bz - c.y)
        assert math.hypot(lm["report"]["x"] - c.x, lm["report"]["z"] - c.y) < 10.0, key
        # lat/lon in the report round-trips to the OSM feature
        lat, lon = lm["report"]["lat"], lm["report"]["lon"]
        geo = f["geom"] if f["geom"].geom_type != "Polygon" else Polygon(f["geom"].exterior)
        assert geo.buffer(0.0003).contains(Point(lon, lat)), key


def test_colliders_have_roof_heights_above_ground(built):
    lms, _, T, _ = built
    for key, lm in lms.items():
        assert lm["colliders"], key
        for poly, top in lm["colliders"]:
            assert poly.is_valid and poly.area > 1.0, key
            ground = T.min_under(poly if poly.geom_type == "Polygon" else poly.convex_hull)
            assert top > ground + 0.2, (key, top, ground)
            assert top < ground + 40.0, (key, top, ground)
            assert int(round(top * 10)) != 0 or abs(top) < 0.05


def test_collider_top_matches_roof_mesh(built):
    """Hip-roofed buildings: top_m is the mean roof height, so it lies between eave and ridge."""
    lms, _, _, zl = built
    for key in zl.BUILDINGS:
        lm = lms[key]
        poly, top = lm["colliders"][0]
        P, _, _ = lm["mesh"].arrays()
        V = P.reshape(-1, 3)
        import shapely
        inside = shapely.contains_xy(poly, V[:, 0], V[:, 2])
        ridge = V[inside, 1].max() if inside.any() else V[:, 1].max()
        assert top <= ridge + 0.05, (key, top, ridge)
        assert top >= ridge - 8.0, (key, top, ridge)


def test_remove_ids_are_buildings(built):
    lms, byid, _, _ = built
    for key, lm in lms.items():
        for oid in lm["remove_ids"]:
            assert "building" in byid[oid]["tags"], (key, oid)


def test_fountain_basin_local_frame():
    from models import fountain
    m = fountain.basin(3.0)
    P, _, _ = m.arrays()
    V = P.reshape(-1, 3)
    assert abs(V[:, 1].min()) < 1e-6 and V[:, 1].max() < 4.0
    assert np.abs(V[:, [0, 2]]).max() <= 3.0 + 1e-6
    assert len(m) < 200


def _built_with_extra_landmarks():
    """True once build_zone.py has integrated zone_landmarks (its report lists the new keys)."""
    import json
    rp = os.path.join(CACHE, "zone_stanford_report.json")
    try:
        lm = json.load(open(rp)).get("landmarks", {})
    except (OSError, ValueError):
        return False
    return "stanford_stadium" in lm or "green_library_bing" in lm


@pytest.mark.skipif(not (HAVE_DATA and HAVE_CACHE and _built_with_extra_landmarks()),
                    reason="run tools/build_zone.py (with zone_landmarks integrated) first")
def test_landmark_triangles_in_built_pak(built):
    lms, _, _, _ = built
    import json
    zj = json.load(open(os.path.join(ZDIR, "zone.json")))
    cs = zj["chunk_size"]
    _, blobs = F.read_chunk_pak(os.path.join(ZDIR, "chunks.pak"))
    dt = np.dtype([("c", "<u4"), ("p", "<f4", 3)])
    dtx = np.dtype([("uv", "<i2", 2), ("c", "<u4"), ("p", "<f4", 3)])

    def landmark_centroids(cx, cz):
        blob = blobs.get(F.chunk_key(cx, cz))
        if blob is None:
            return np.zeros((0, 3))
        ns = struct.unpack_from("<H", blob, 6)[0]
        off, out = 40, []
        for _ in range(ns):
            kind, prim, _, n = struct.unpack_from("<BBHI", blob, off)
            off += 8
            tex = prim == F.TEX_TRI
            if kind == F.SUB_LANDMARK:
                v = np.frombuffer(blob, dtype=dtx if tex else dt, count=n, offset=off)
                out.append(v["p"].reshape(-1, 3, 3).mean(axis=1))
            off += (20 if tex else 16) * n
        return np.concatenate(out) if out else np.zeros((0, 3))

    import json as _json
    in_pak = set(_json.load(open(os.path.join(CACHE, "zone_stanford_report.json"))).get("landmarks", {}))
    for key, lm in lms.items():
        if key not in in_pak:          # added since the last build of the pack under test
            continue
        x, z = lm["report"]["x"], lm["report"]["z"]
        k0, k1 = int(math.floor(x / cs)), int(math.floor(z / cs))
        C = np.concatenate([landmark_centroids(k0 + i, k1 + j) for i in (-1, 0, 1) for j in (-1, 0, 1)])
        near = np.hypot(C[:, 0] - x, C[:, 2] - z) < 30.0 if len(C) else np.zeros(0, bool)
        assert near.sum() >= 20, (key, int(near.sum()))


def test_stadium_collider_is_not_a_walkable_lid(built):
    """The bowl is sunk into the berm: its collider must stand above the ground around it, or the player walks
    off the berm onto an invisible lid over the stands (walk QA 2026-12-09)."""
    lms, _, T, _ = built
    if "stanford_stadium" not in lms:
        pytest.skip("no stadium in this OSM extract")
    ring, top = lms["stanford_stadium"]["colliders"][0]
    from shapely.geometry import Polygon
    edge = Polygon(ring.exterior).buffer(1.0).exterior
    berm = max(float(T.y_at(*edge.interpolate(s).coords[0])) for s in range(0, int(edge.length), 2))
    assert top >= berm + 2.0, (top, berm)
