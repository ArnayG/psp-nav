"""Tests for the 3D zone pipeline. Unit tests always run; output tests run on the real generated
data/zones/stanford/ (skipped if build_zone.py has not been run)."""
import json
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
from zone_common import Mesh, Proj, earcut_polygon, pack_abgr, tri_normals  # noqa: E402

ZDIR = os.path.join(os.path.dirname(TOOLS), "data", "zones", "stanford")
HAVE = all(os.path.exists(os.path.join(ZDIR, f)) for f in ("zone.json", "chunks.pak", "height.bin"))
need_data = pytest.mark.skipif(not HAVE, reason="run tools/build_zone.py first")

# OSM reference coordinates (centroids of the mapped features)
OSM_HOOVER = (37.427622, -122.166993)        # way 232805688
OSM_MEMCHU = (37.426893, -122.170471)        # way 836474103
OSM_S_BED = (37.429847, -122.169472)         # way 1425123465 (red flowerbed in the Oval)
TOL_M = 10.0


# ------------------------------------------------------------------ unit
def test_projection_matches_formats_md():
    p = Proj(37.4274, -122.1702)
    kx = 111320 * math.cos(37.4274 * math.pi / 180)
    x, z = p.fwd(37.42752, -122.16677)
    assert x == pytest.approx((-122.16677 + 122.1702) * kx)
    assert z == pytest.approx(-(37.42752 - 37.4274) * 110574)
    assert (float(x), float(z)) == pytest.approx((303.2, -13.3), abs=0.1)
    lat, lon = p.inv(x, z)
    assert (float(lat), float(lon)) == pytest.approx((37.42752, -122.16677), abs=1e-9)


def test_abgr_packing_matches_pnfmt():
    assert int(pack_abgr(np.array([1.0, 0.5, 0.0]))) == F.abgr(255, 128, 0)


def test_mesh_winding_and_yaw():
    m = Mesh()
    m.tri((0, 0, 0), (1, 0, 0), (0, 0, 1), (1, 1, 1), out=(0, 1, 0))
    P, _ = m.bake()
    assert tri_normals(P)[0][1] > 0.99
    # yaw 90: local front (-z, north) must face east (+x)
    f = Mesh()
    f.tri((0, 0, -1), (0.1, 0, -1), (0, 0.1, -1), (1, 1, 1))
    Q, _ = f.transformed(yaw_deg=90).bake()
    assert Q[0, 0, 0] == pytest.approx(1.0) and Q[0, 0, 2] == pytest.approx(0.0, abs=1e-9)


def test_earcut_with_hole():
    from shapely.geometry import Polygon
    p = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [[(4, 4), (6, 4), (6, 6), (4, 6)]])
    T = earcut_polygon(p)
    u, v = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    area = 0.5 * np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()
    assert area == pytest.approx(96.0)


def test_collider_rings_split_courtyards():
    from shapely.geometry import Point, Polygon
    from zone_buildings import collider_rings
    ring_building = Polygon([(0, 0), (40, 0), (40, 40), (0, 40)], [[(10, 10), (30, 10), (30, 30), (10, 30)]])
    rings = collider_rings(ring_building)
    assert all(len(r) >= 3 for r in rings)
    # courtyard centre is outside every ring; the solid part is inside one
    assert not any(Polygon(r).contains(Point(20, 20)) for r in rings)
    assert any(Polygon(r).contains(Point(5, 20)) for r in rings)
    assert sum(Polygon(r).area for r in rings) == pytest.approx(ring_building.area, rel=0.01)


# ------------------------------------------------------------------ real output
@pytest.fixture(scope="module")
def zone():
    zj = json.load(open(os.path.join(ZDIR, "zone.json")))
    kind, blobs = F.read_chunk_pak(os.path.join(ZDIR, "chunks.pak"))
    return zj, kind, blobs


def _near_tris(blob):
    """Triangles drawn up close: lod 0 (always) + lod 1 (near). lod 2 far stand-ins are excluded."""
    ns = struct.unpack_from("<H", blob, 6)[0]
    off, n = 40, 0
    for _ in range(ns):
        prim, lod, vc = struct.unpack_from("<BHI", blob, off + 1)
        if lod in (0, 1) or prim == F.TEX_TRI:          # textured: near only, field = material id
            n += vc // 3
        off += 8 + (20 if prim == F.TEX_TRI else 16) * vc
    return n


def _np_chunk(blob):
    sys.path.insert(0, TOOLS)
    from preview_zone import decode_np
    return decode_np(blob)


@need_data
def test_zone_json_fields(zone):
    zj, kind, blobs = zone
    for k in ("id", "name", "format", "origin", "y_ref_m", "polygon", "chunk_size", "chunk_range", "pak",
              "height", "sky_rgb", "fog_rgb", "fog_start", "fog_end", "default_spawn"):
        assert k in zj, k
    import yaml
    cfg = yaml.safe_load(open(os.path.join(TOOLS, "regions.yaml")))["zones"]["stanford"]
    assert zj["polygon"] == cfg["polygon"] and zj["origin"] == cfg["origin"]
    assert 10 < zj["y_ref_m"] < 50                       # Main Quad is ~25-30 m above sea level
    assert zj["fog_start"] < zj["fog_end"]
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    # every chunk of the range except those whose centre falls in a `bbox_cut` rectangle (build_zone.Zone.chunk_cuts)
    sys.path.insert(0, TOOLS)
    from zone_common import Proj
    proj, cs = Proj(*zj["origin"]), zj["chunk_size"]
    cuts = []
    for w, s, e, n in cfg.get("bbox_cut") or ():
        (x0, z1), (x1, z0) = proj.fwd(s, w), proj.fwd(n, e)
        cuts.append((float(x0), float(z0), float(x1), float(z1)))
    want = sum(1 for cx in range(cx0, cx1 + 1) for cz in range(cz0, cz1 + 1)
               if not any(x0 <= (cx + .5) * cs <= x1 and z0 <= (cz + .5) * cs <= z1 for x0, z0, x1, z1 in cuts))
    assert kind == F.PAK_KIND_CHUNKS and len(blobs) == want, (len(blobs), want)


@need_data
def test_chunk_decode_roundtrip(zone):
    _, _, blobs = zone
    chunks = sorted(k for k in blobs if k[2] == 0)          # (read_chunk_pak drops the PNRF companions at z 1)
    keys = sorted(chunks, key=lambda k: -len(blobs[k]))[:5] + chunks[::97]
    for k in keys:
        (cx, cz), subs, cols = F.decode_chunk(blobs[k], with_lod=True)
        assert F.chunk_key(cx, cz) == k
        tops = F.decode_chunk_tops(blobs[k])
        minor = F.chunk_collider_minor(blobs[k])
        assert minor in (0, F.ROOF_MINOR)
        assert F.encode_chunk(cx, cz, subs, list(zip(cols, tops)), collider_minor=minor) == blobs[k]


@need_data
def test_chunk_keys_match_vertex_positions(zone):
    zj, _, blobs = zone
    cs = zj["chunk_size"]
    # strict for geometry clipped to the chunk; centroid-based for the rest (intended overhang)
    for k, blob in blobs.items():
        cx, cz, subs, cols = _np_chunk(blob)
        assert F.chunk_key(cx, cz) == k
        x0, z0 = cx * cs, cz * cs
        hdr = struct.unpack_from("<6f", blob, 16)
        allv = []
        for kind, P, _ in subs:
            V = P.reshape(-1, 3)
            allv.append(V)
            if kind in (F.SUB_TERRAIN, F.SUB_GROUND, F.SUB_WATER):
                assert V[:, 0].min() >= x0 - 0.02 and V[:, 0].max() <= x0 + cs + 0.02, (k, kind)
                assert V[:, 2].min() >= z0 - 0.02 and V[:, 2].max() <= z0 + cs + 0.02, (k, kind)
            elif kind == F.SUB_LANDMARK:
                c = P.mean(axis=1)
                assert (c[:, 0] >= x0 - 0.01).all() and (c[:, 0] <= x0 + cs + 0.01).all()
                assert (c[:, 2] >= z0 - 0.01).all() and (c[:, 2] <= z0 + cs + 0.01).all()
            elif kind == F.SUB_TREE:
                assert V[:, 0].min() >= x0 - 12 and V[:, 0].max() <= x0 + cs + 12
                assert V[:, 2].min() >= z0 - 12 and V[:, 2].max() <= z0 + cs + 12
            elif kind == F.SUB_BUILDING:      # whole building lives in its centroid's chunk
                assert V[:, 0].min() >= x0 - 300 and V[:, 0].max() <= x0 + cs + 300
                assert V[:, 2].min() >= z0 - 300 and V[:, 2].max() <= z0 + cs + 300
        V = np.concatenate(allv)
        assert np.allclose(hdr[:3], V.min(axis=0), atol=1e-3) and np.allclose(hdr[3:], V.max(axis=0), atol=1e-3)
        for ring in cols:   # every collider overlaps (or is owned by) its chunk's neighbourhood
            assert ring[:, 0].max() >= x0 - 300 and ring[:, 0].min() <= x0 + cs + 300


@need_data
def test_triangle_budgets(zone):
    _, _, blobs = zone
    counts = []
    for blob in blobs.values():
        counts.append(_near_tris(blob))
    counts = np.array(counts)
    assert counts.max() <= 6000
    assert counts.mean() <= 3000


@need_data
def test_heightfield_sane(zone):
    zj, _, _ = zone
    data = open(os.path.join(ZDIR, "height.bin"), "rb").read()
    magic, ver, _, x0, z0, cell, nx, nz = struct.unpack_from("<4sHHfffII", data, 0)
    assert magic == b"PNHF" and ver == 1 and cell == 4.0
    assert len(data) == 28 + 2 * nx * nz
    cs = zj["chunk_size"]
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    assert (x0, z0) == (cx0 * cs, cz0 * cs)
    assert (nx - 1) * cell == (cx1 - cx0 + 1) * cs and (nz - 1) * cell == (cz1 - cz0 + 1) * cs
    h = np.frombuffer(data, "<i2", nx * nz, 28).reshape(nz, nx) / 10.0
    ix, iz = int(round(-x0 / cell)), int(round(-z0 / cell))
    assert abs(h[iz, ix]) < 0.5                         # origin is the reference
    absolute = h + zj["y_ref_m"]
    core = absolute[iz - 100:iz + 100, ix - 100:ix + 100]   # +-400 m around the Quad
    assert 15 < core.min() and core.max() < 45            # campus ~20-40 m above sea level
    # foothills to the south-west are much higher
    jz, jx = int(round((1600 - z0) / cell)), int(round((-800 - x0) / cell))
    assert h[jz, jx] > 60
    assert -40 < h.min() and h.max() < 250


def _landmark_vertices(blobs, cs, x, z, r):
    out = []
    for blob in blobs.values():
        cx, cz, subs, _ = _np_chunk(blob)
        if abs((cx + 0.5) * cs - x) > r + cs or abs((cz + 0.5) * cs - z) > r + cs:
            continue
        for kind, P, rgb in subs:
            if kind == F.SUB_LANDMARK:
                out.append((P, rgb))
    return out


@need_data
def test_landmark_positions_match_osm(zone):
    zj, _, blobs = zone
    p = Proj(*zj["origin"])
    cs = zj["chunk_size"]
    # Hoover Tower: the finial apex (highest landmark vertex nearby) sits over the OSM footprint centre
    hx, hz = p.fwd(*OSM_HOOVER)
    V = np.concatenate([P.reshape(-1, 3) for P, _ in _landmark_vertices(blobs, cs, hx, hz, 80)])
    near = V[np.hypot(V[:, 0] - hx, V[:, 2] - hz) < 60]
    top = near[np.argmax(near[:, 1])]
    lat, lon = p.inv(top[0], top[2])
    d = math.hypot((lon - OSM_HOOVER[1]) * p.kx, (lat - OSM_HOOVER[0]) * p.kz)
    assert d < TOL_M, d
    ground = near[:, 1].min()
    assert 80 < top[1] - ground < 95                     # ~87 m tall
    # Memorial Church: centre of the landmark geometry around the OSM church
    mx, mz = p.fwd(*OSM_MEMCHU)
    V = np.concatenate([P.reshape(-1, 3) for P, _ in _landmark_vertices(blobs, cs, mx, mz, 60)])
    V = V[np.hypot(V[:, 0] - mx, V[:, 2] - mz) < 35]
    bx, bz = (V[:, 0].min() + V[:, 0].max()) / 2, (V[:, 2].min() + V[:, 2].max()) / 2
    assert math.hypot(bx - mx, bz - mz) < TOL_M
    # The Oval "S": red ground paint centroid vs the OSM flowerbed
    sx, sz = p.fwd(*OSM_S_BED)
    reds = []
    for blob in blobs.values():
        cx, cz, subs, _ = _np_chunk(blob)
        if abs((cx + 0.5) * cs - sx) > cs or abs((cz + 0.5) * cs - sz) > cs:
            continue
        for kind, P, rgb in subs:
            if kind == F.SUB_GROUND:
                m = (rgb[:, 0] > 0.55) & (rgb[:, 1] < 0.3) & (rgb[:, 2] < 0.3)
                reds.append(P[m].mean(axis=1))
    R = np.concatenate(reds)
    assert len(R) > 3
    assert math.hypot(R[:, 0].mean() - sx, R[:, 2].mean() - sz) < TOL_M


@need_data
def test_default_spawn_is_walkable(zone):
    from shapely.geometry import Point, Polygon
    zj, _, blobs = zone
    x, z, _ = zj["default_spawn"]
    cs = zj["chunk_size"]
    blob = blobs[F.chunk_key(int(math.floor(x / cs)), int(math.floor(z / cs)))]
    _, _, _, cols = _np_chunk(blob)
    assert cols, "expected building colliders around the Quad"
    assert not any(Polygon(r).contains(Point(x, z)) for r in cols if len(r) >= 3)
    p = Proj(*zj["origin"])
    lat, lon = p.inv(x, z)
    assert Polygon([(lo, la) for la, lo in zj["polygon"]]).contains(Point(float(lon), float(lat)))


# ------------------------------------------------------------------ collider roof heights (top_dm)
def _all_colliders_with_tops(blobs):
    """-> list of unique (ring (n,2) array, top_m) over all chunks."""
    seen, out = set(), []
    for blob in blobs.values():
        _, _, cols = F.decode_chunk(blob)
        tops = F.decode_chunk_tops(blob)
        for ring, top in zip(cols, tops):
            key = (round(ring[0][0], 2), round(ring[0][1], 2), len(ring))
            if key in seen:
                continue
            seen.add(key)
            out.append((np.asarray(ring), top))
    return out


@need_data
def test_collider_top_dm_coverage(zone):
    _, _, blobs = zone
    cols = _all_colliders_with_tops(blobs)
    assert len(cols) > 3000
    nonzero = sum(1 for _, t in cols if t != 0.0)
    assert nonzero / len(cols) >= 0.95, (nonzero, len(cols))


@need_data
def test_collider_top_dm_matches_roof_mesh(zone):
    """top_dm must be the roof height the mesh shows: the plan-area-weighted mean height of the
    up-facing building/landmark triangles inside the ring, within 0.5 m (flat roofs: the slab;
    hip roofs: the walkable average, see PIPELINE.md)."""
    import shapely
    from shapely.geometry import Polygon
    _, _, blobs = zone
    Ps = []
    for blob in blobs.values():
        _, _, subs, _ = _np_chunk(blob)
        for kind, P, _ in subs:
            if kind in (F.SUB_BUILDING, F.SUB_LANDMARK):
                Ps.append(P)
    P = np.concatenate(Ps)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1)
    up = (n[:, 1] / np.maximum(ln, 1e-12)) > 0.3
    P, area = P[up], 0.5 * np.abs(n[up, 1])
    cen = P.mean(axis=1)
    tree = shapely.STRtree(shapely.points(cen[:, [0, 2]]))
    checked = good = 0
    worst = []
    for ring, top in _all_colliders_with_tops(blobs):
        if top == 0.0 or len(ring) < 3:
            continue
        poly = Polygon(ring)
        if not poly.is_valid or poly.area < 20:
            continue
        idx = tree.query(poly, predicate="contains")
        if len(idx) == 0 or area[idx].sum() < 0.3 * poly.area:
            continue
        mean = float((cen[idx, 1] * area[idx]).sum() / area[idx].sum())
        checked += 1
        if abs(mean - top) <= 0.5:
            good += 1
        else:
            worst.append((round(abs(mean - top), 2), round(float(ring[0][0])), round(float(ring[0][1]))))
    assert checked > 2000
    print(f"top_dm vs roof mesh: {good}/{checked} within 0.5 m")
    assert good / checked >= 0.95, (good, checked, sorted(worst)[-10:])


@need_data
def test_ocm_shard_gate_is_logged(zone):
    """Stanford dataset buildings (tools/stanford_ocm.py): every hybrid piece went through the shard gate, and the
    count of pieces drawn as fitted roof planes instead of their decimated mesh is in report.json."""
    path = os.path.join(ZDIR, "report.json")
    rep = json.load(open(path)).get("ocm_buildings") if os.path.exists(path) else None
    if not rep:
        pytest.skip("no dataset buildings in this pack")
    if "shard_gate" not in rep:
        pytest.skip("pack built before the shard gate")
    gate = rep["shard_gate"]
    assert gate["pass"] + gate["fail"] == rep["hybrid_pieces"]
    assert gate["pass"] > 0 and len(gate["fail_ids"]) <= gate["fail"]


@need_data
def test_chunk_cap_6000(zone):
    _, _, blobs = zone
    counts = []
    for blob in blobs.values():
        counts.append(_near_tris(blob))
    counts = np.array(counts)
    assert counts.max() <= 6000, counts.max()
    assert counts.mean() <= 3000, counts.mean()
