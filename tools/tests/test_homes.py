"""Tests for home zones and the LOD layout of every zone.

Homes are personal places from the private overlay (private/regions.yaml, gitignored; built into
data/private/). Their ids come from the merged config, so this file names none, and the home tests skip
in a public clone. Per-zone expectations (e.g. how many ponds the build should find) are read from the
zone's optional `expect:` mapping in its regions.yaml entry.

Data tests run on the generated data[/private]/zones/<id>/ and data[/private]/regions/<id>/ trees and
skip when a zone or region has not been built. A few checks also read tools/cache/ (the build report,
the zone OSM clip) and skip when the cache is absent."""
import json
import math
import os
import struct
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
REPO = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

import osm_common as oc  # noqa: E402
import pnfmt as F  # noqa: E402
from zone_common import Proj  # noqa: E402

CFG = oc.load_config()
ZONES = tuple(z for z in CFG.get("zones") or {} if not z.startswith("u_"))
HOMES = tuple(z for z, c in (CFG.get("zones") or {}).items() if (c or {}).get("home") and c.get("_private"))
REGIONS = tuple(CFG.get("regions") or {})
FAR_CAP = 700


def near_cap(z):
    return int((CFG["zones"][z] or {}).get("tri_cap", 6000))


def expect(z, key):
    v = ((CFG["zones"].get(z) or {}).get("expect") or {}).get(key)
    if v is None:
        pytest.skip(f"no expect.{key} for this zone")
    return v


def homes_param():
    return HOMES or [pytest.param(None, marks=pytest.mark.skip(reason="no private overlay (private/regions.yaml)"))]
FAR_KINDS = (F.SUB_BUILDING, F.SUB_LANDMARK, F.SUB_TREE, F.SUB_PROP)   # stand-ins (terrain/paint far is ground)
RESIDENTIAL = {"residential", "living_street", "unclassified", "service", "tertiary"}


def zdir(z):
    return str(oc.find_built("zones", z))


def built(z):
    return all(os.path.exists(os.path.join(zdir(z), f)) for f in ("zone.json", "chunks.pak", "height.bin"))


_cache = {}


def load(z):
    if not built(z):
        pytest.skip(f"run tools/build_zone.py --zone {z} first")
    if z not in _cache:
        zj = json.load(open(os.path.join(zdir(z), "zone.json")))
        kind, blobs = F.read_chunk_pak(os.path.join(zdir(z), "chunks.pak"))
        _cache[z] = (zj, kind, blobs)
    return _cache[z]


def report(z):
    p = os.path.join(TOOLS, "cache", f"zone_{z}_report.json")
    if not os.path.exists(p):
        pytest.skip("no build report in tools/cache")
    return json.load(open(p))


def subs_of(blob):
    """-> [(kind, lod, tris, P (n,3,3) float32)] straight from the PNCK bytes."""
    ns = struct.unpack_from("<H", blob, 6)[0]
    off, out = 40, []
    dt = np.dtype([("c", "<u4"), ("p", "<f4", 3)])
    dtx = np.dtype([("uv", "<i2", 2), ("c", "<u4"), ("p", "<f4", 3)])      # textured (v2, prim 4)
    for _ in range(ns):
        kind, prim, lod, n = struct.unpack_from("<BBHI", blob, off)
        tex = prim == F.TEX_TRI
        v = np.frombuffer(blob, dtype=dtx if tex else dt, count=n, offset=off + 8)
        out.append((kind, 1 if tex else lod, n // 3, v["p"].reshape(-1, 3, 3)))   # textured = near, field = material
        off += 8 + (20 if tex else 16) * n
    return out


# ------------------------------------------------------------------ every zone: LOD layout and caps
@pytest.mark.parametrize("z", ZONES)
def test_zone_loads(z):
    zj, kind, blobs = load(z)
    assert kind == F.PAK_KIND_CHUNKS
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    # every chunk of the range except those whose centre falls in a `bbox_cut` rectangle (build_zone.Zone.chunk_cuts)
    proj, cs = Proj(*zj["origin"]), zj["chunk_size"]
    cuts = []
    for w, s, e, n in (CFG["zones"][z] or {}).get("bbox_cut") or ():
        (x0, z1), (x1, z0) = proj.fwd(s, w), proj.fwd(n, e)
        cuts.append((float(x0), float(z0), float(x1), float(z1)))
    want = sum(1 for cx in range(cx0, cx1 + 1) for cz in range(cz0, cz1 + 1)
               if not any(x0 <= (cx + .5) * cs <= x1 and z0 <= (cz + .5) * cs <= z1 for x0, z0, x1, z1 in cuts))
    assert len(blobs) == want, (len(blobs), want)
    for k in sorted(blobs)[::53]:
        (cx, cz), subs, cols = F.decode_chunk(blobs[k])
        assert F.chunk_key(cx, cz) == k


@pytest.mark.parametrize("z", ZONES)
def test_lod_flags_valid(z):
    _, _, blobs = load(z)
    seen = set()
    for blob in blobs.values():
        for kind, lod, n, _ in subs_of(blob):
            assert lod in (0, 1, 2), (kind, lod)
            seen.add(lod)
    assert {1, 2} <= seen          # every zone ships near detail and far stand-ins


@pytest.mark.parametrize("z", ZONES)
def test_near_and_far_caps(z):
    _, _, blobs = load(z)
    near, far = [], []
    for blob in blobs.values():
        s = subs_of(blob)
        near.append(sum(n for k, lod, n, _ in s if lod in (0, 1)))
        far.append(sum(n for k, lod, n, _ in s if lod == 2 and k in FAR_KINDS))
    near, far = np.array(near), np.array(far)
    if (CFG["zones"][z] or {}).get("campus_trim"):
        # `campus_trim` zones (Stanford, S1 dfa98e6/6afc102): tri_cap is what the campus order trims to, but fixed
        # geometry (hero landmarks, dataset buildings, strict tree_keep_areas trees) stays over it and the full-zone
        # GE sweep gates those views. Hard ceiling: the 6000-triangle chunk limit; a few chunks over the trim cap.
        assert near.max() <= 6000, near.max()
        assert (near > near_cap(z)).mean() <= 0.05, int((near > near_cap(z)).sum())
    else:
        assert near.max() <= near_cap(z), near.max()
    assert near.mean() <= 3000, near.mean()
    assert far.max() <= FAR_CAP, far.max()


@pytest.mark.parametrize("z", ZONES)
def test_far_ground_covers_every_chunk(z):
    """Each chunk with near terrain also has a coarse lod2 terrain, so far chunks never show holes."""
    _, _, blobs = load(z)
    for k, blob in blobs.items():
        s = subs_of(blob)
        if any(kd == F.SUB_TERRAIN and lod == 1 for kd, lod, _, _ in s):
            assert any(kd == F.SUB_TERRAIN and lod == 2 for kd, lod, _, _ in s), k


@pytest.mark.parametrize("z", ZONES)
def test_collider_top_dm_coverage(z):
    _, _, blobs = load(z)
    tot = nz = 0
    for blob in blobs.values():
        tops = F.decode_chunk_tops(blob)
        tot += len(tops)
        nz += sum(1 for t in tops if t != 0.0)
    assert tot > 1000
    assert nz / tot >= 0.95, (nz, tot)


# ------------------------------------------------------------------ the homes
@pytest.mark.parametrize("z", homes_param())
def test_home_fields(z):
    zj, _, _ = load(z)
    cfg = CFG["zones"][z]
    assert zj["region"] == cfg["region"] and zj["airport"] == cfg["airport"]
    assert zj["style"] == cfg["style"]
    assert len(zj["home"]) == 2 and len(zj["default_spawn"]) == 3
    assert zj.get("category") == "home"


@pytest.mark.parametrize("z", homes_param())
def test_home_is_private(z):
    """A home builds under data/private/, never into the public data/ tree."""
    assert oc.out_root("zones", z) == oc.PRIVATE_DATA / "zones" / z
    assert not (oc.DATA / "zones" / z).exists()
    rid = CFG["zones"][z].get("region")
    if rid:
        assert oc.is_private("regions", rid, CFG) and not (oc.DATA / "regions" / rid).exists()


@pytest.mark.parametrize("z", homes_param())
def test_home_inside_zone(z):
    from shapely.geometry import Point, Polygon
    zj, _, blobs = load(z)
    lat, lon = zj["home"]
    poly = Polygon([(lo, la) for la, lo in zj["polygon"]])
    assert poly.contains(Point(lon, lat))
    # well inside: at least 2.5 km of zone in every direction (the ~2 mile walk)
    p = Proj(*zj["origin"])
    x, z_ = p.fwd(lat, lon)
    ring = np.array([p.fwd(la, lo) for la, lo in zj["polygon"]])
    assert Polygon(ring).exterior.distance(Point(x, z_)) > 2500
    # the front yard is next to a house collider and the spawn is not inside a building
    cs = zj["chunk_size"]
    near_cols = []
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            k = F.chunk_key(int(math.floor(x / cs)) + dx, int(math.floor(z_ / cs)) + dz)
            if k in blobs:
                near_cols += F.decode_chunk(blobs[k])[2]
    rings = [Polygon(r) for r in near_cols if len(r) >= 3]
    assert min(r.distance(Point(x, z_)) for r in rings) < 25
    sx, sz, _ = zj["default_spawn"]
    assert not any(r.contains(Point(sx, sz)) for r in rings)
    assert math.hypot(sx - x, sz - z_) < 40


@pytest.mark.parametrize("z", homes_param())
def test_spawn_on_residential_street(z):
    pbf = os.path.join(TOOLS, "cache", f"osm_zone_{z}.osm.pbf")
    if not os.path.exists(pbf):
        pytest.skip("zone OSM clip not cached")
    import osmium
    from shapely.geometry import LineString, Point
    zj, _, _ = load(z)
    p = Proj(*zj["origin"])
    sx, sz, _ = zj["default_spawn"]
    lat0, lon0 = p.inv(sx, sz)
    fp = osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.KeyFilter("highway"))
    best = 1e9
    for o in fp:
        if not o.is_way() or o.tags.get("highway") not in RESIDENTIAL:
            continue
        try:
            pts = [(n.lon, n.lat) for n in o.nodes]
        except osmium.InvalidLocationError:
            continue
        if len(pts) < 2:
            continue
        lons = [a for a, _ in pts]
        lats = [b for _, b in pts]
        if min(lons) > lon0 + 0.002 or max(lons) < lon0 - 0.002 or min(lats) > lat0 + 0.002 or max(lats) < lat0 - 0.002:
            continue
        xy = [p.fwd(b, a) for a, b in pts]
        best = min(best, LineString(xy).distance(Point(sx, sz)))
    assert best < 7.0, best


@pytest.mark.parametrize("z", homes_param())
def test_roundabouts(z):
    need = expect(z, "roundabouts")
    zj, _, blobs = load(z)
    r = report(z)
    rb = r.get("poi", {}).get("roundabout", [])
    assert len(rb) >= need, len(rb)
    # every recorded roundabout has an island built: near ground/tree/prop geometry around its centre
    cs = zj["chunk_size"]
    for item in rb[:10]:
        x, z_ = item[0], item[1]
        blob = blobs[F.chunk_key(int(math.floor(x / cs)), int(math.floor(z_ / cs)))]
        hits = 0
        for kind, lod, n, P in subs_of(blob):
            if lod == 1 and kind in (F.SUB_GROUND, F.SUB_TREE, F.SUB_PROP):
                c = P.mean(axis=1)
                hits += int((np.hypot(c[:, 0] - x, c[:, 2] - z_) < 12).sum())
        assert hits > 10, (item, hits)


@pytest.mark.parametrize("z", homes_param())
def test_ponds(z):
    need_area = expect(z, "pond_area_m2")
    zj, _, blobs = load(z)
    area = 0.0
    for blob in blobs.values():
        for kind, lod, n, P in subs_of(blob):
            if kind == F.SUB_WATER and lod in (0, 1):
                a = P[:, 1] - P[:, 0]
                b = P[:, 2] - P[:, 0]
                area += 0.5 * float(np.abs(a[:, 0] * b[:, 2] - a[:, 2] * b[:, 0]).sum())
    assert area > need_area, area                       # retention ponds and the river edge
    r = report(z)
    assert len(r.get("poi", {}).get("pond", [])) >= expect(z, "ponds")


@pytest.mark.parametrize("z", homes_param())
def test_lanais(z):
    need = expect(z, "lanais")
    r = report(z)
    assert len(r.get("poi", {}).get("lanai", [])) >= need


@pytest.mark.parametrize("z", homes_param())
def test_hero_props_built(z):
    specs = CFG["zones"][z].get("hero_props") or []
    if not specs:
        pytest.skip("no hero_props for this zone")
    r = report(z)
    hp = r.get("hero_props", [])
    if not hp:
        pytest.skip("hero prop model not available")
    assert [h["model"] for h in hp] == [s_["model"] for s_ in specs][:len(hp)]


# ------------------------------------------------------------------ 2D regions
@pytest.mark.parametrize("rid", REGIONS)
def test_region_tiles_cover_bbox(rid):
    import osm_common as oc
    d = str(oc.find_built("regions", rid))
    if not os.path.exists(os.path.join(d, "tiles.pak")):
        pytest.skip(f"run tools/build_tiles.py {rid} first")
    rj = json.load(open(os.path.join(d, "region.json")))
    _, blobs = F.read_pak(os.path.join(d, "tiles.pak"))
    w, s, e, n = rj["bbox"]
    for z in rj["data_zooms"]:
        x0, y0 = (int(v) for v in oc.lonlat_to_tile(w, n, z))
        x1, y1 = (int(v) for v in oc.lonlat_to_tile(e, s, z))
        missing = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) if (z, x, y) not in blobs]
        assert not missing, (z, missing[:5], len(missing))
