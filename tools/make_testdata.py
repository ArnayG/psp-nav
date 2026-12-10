#!/usr/bin/env python3
"""Generate a small synthetic data tree (region + zone) for developing/testing the app before the real
pipeline output exists.  Usage: tools/.venv/bin/python tools/make_testdata.py [--out data-test]

Writes: manifest.json, config.ini, landmarks.json, world/world.bin (copied from data/), two regions and two
zones for multi-region / travel testing:
  regions/testregion + zones/testzone   synthetic campus around the Main Quad (airport SFO)
  private/regions/testtown + private/zones/testhome   the same synthetic layout moved to downtown Denver
      (a public point, airport DEN, category "home"), as a private overlay with private/manifest.json and
      private/landmarks.json, so the app's overlay merge is exercised (docs/FORMATS.md)
  universities.json   three synthetic universities (one linked to testzone)
and sim/<zone>.gpx loops along each zone's synthetic paths.  Uses tools/pnfmt.py writers.
"""
from pathlib import Path

import argparse, json, math, os, shutil, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pnfmt as F  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIGIN = (37.4274, -122.1702)          # Main Quad
TBBOX = (-122.1780, 37.4220, -122.1600, 37.4470)   # minLon, minLat, maxLon, maxLat
ZOOMS = [12, 14, 16]


# ---------------- geo helpers ----------------
def to_tile(lat, lon, z):
    n = 2 ** z
    lr = math.radians(lat)
    return (lon + 180) / 360 * n, (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n


def ll_to_tu(lat, lon, z, tx, ty):
    fx, fy = to_tile(lat, lon, z)
    return ((fx - tx) * F.VT_EXTENT, (fy - ty) * F.VT_EXTENT)


def tri_rect(lat0, lon0, lat1, lon1):
    """axis-aligned rect -> 2 triangles of (lat, lon)"""
    a, b, c, d = (lat0, lon0), (lat0, lon1), (lat1, lon1), (lat1, lon0)
    return [a, b, c, a, c, d]


def circle_tris(lat, lon, r_m, n=20):
    kx = 111320 * math.cos(math.radians(lat))
    out = []
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        out += [(lat, lon), (lat + math.sin(a0) * r_m / 110574, lon + math.cos(a0) * r_m / kx),
                (lat + math.sin(a1) * r_m / 110574, lon + math.cos(a1) * r_m / kx)]
    return out


# ---------------- synthetic map features (lat/lon) ----------------
def features():
    water = [("Lake Lagunita", circle_tris(37.4222, -122.1760, 180))]
    landuse = [
        (7, "", tri_rect(37.4230, -122.1780, 37.4330, -122.1610)),   # university
        (1, "The Oval", tri_rect(37.4292, -122.1705, 37.4312, -122.1688)),
        (8, "", tri_rect(37.4330, -122.1630, 37.4360, -122.1600)),
        (4, "", tri_rect(37.4400, -122.1640, 37.4470, -122.1600)),
        (3, "", tri_rect(37.4340, -122.1780, 37.4380, -122.1720)),
    ]
    buildings = []
    # Main Quad ring of buildings around the courtyard
    for (la0, lo0, la1, lo1) in [(37.4262, -122.1715, 37.4266, -122.1689), (37.4282, -122.1715, 37.4286, -122.1689),
                                 (37.4266, -122.1715, 37.4282, -122.1711), (37.4266, -122.1693, 37.4282, -122.1689)]:
        buildings.append(tri_rect(la0, lo0, la1, lo1))
    for i in range(6):
        for j in range(4):
            la, lo = 37.4405 + i * 0.0010, -122.1638 + j * 0.0009
            buildings.append(tri_rect(la, lo, la + 0.0004, lo + 0.0005))
    buildings.append(tri_rect(37.42740, -122.16690, 37.42765, -122.16665))  # "Hoover"
    roads = [
        (3, "El Camino Real", [(37.4320, -122.1780), (37.4400, -122.1680), (37.4470, -122.1600)]),
        (4, "Palm Drive", [(37.4398, -122.1666), (37.4316, -122.1692)]),
        (5, "University Avenue", [(37.4398, -122.1666), (37.4433, -122.1645), (37.4470, -122.1590)]),
        (6, "Jane Stanford Way", [(37.4288, -122.1780), (37.4288, -122.1600)]),
        (6, "Lasuen Street", [(37.4250, -122.1680), (37.4330, -122.1680)]),
        (7, "", [(37.4260, -122.1720), (37.4260, -122.1650)]),
        (8, "", [(37.4286, -122.1702), (37.4262, -122.1702)]),
        (8, "", [(37.4274, -122.1715), (37.4274, -122.1660)]),
        (9, "", [(37.4240, -122.1760), (37.4255, -122.1700), (37.4250, -122.1640)]),
        (10, "", [(37.4300, -122.1780), (37.4300, -122.1700)]),
        (11, "Caltrain", [(37.4300, -122.1780), (37.4430, -122.1652), (37.4470, -122.1615)]),
        (1, "US 101", [(37.4470, -122.1680), (37.4440, -122.1600)]),
    ]
    for i in range(6):   # residential grid
        la = 37.4402 + i * 0.0010
        roads.append((6, "Street %d" % (i + 1), [(la, -122.1640), (la, -122.1600)]))
    waterways = [(2, "San Francisquito Creek", [(37.4470, -122.1700), (37.4420, -122.1760), (37.4380, -122.1780)])]
    places = [(1, "Palo Alto", (37.4440, -122.1620)), (3, "Stanford", (37.4300, -122.1740)),
              (4, "Main Quad", (37.4274, -122.1702)), (4, "Hoover Tower", (37.4275, -122.1668))]
    return water, landuse, waterways, buildings, roads, places


# second test zone: the same layout shifted to downtown Denver (a public point, synthetic "home")
SHIFT2 = (39.7392 - ORIGIN[0], -104.9903 - ORIGIN[1])


def shifted(feats, dla, dlo):
    if not dla and not dlo:
        return feats
    def mv(p):
        return (p[0] + dla, p[1] + dlo)
    water, landuse, waterways, buildings, roads, places = feats
    return ([(n, [mv(p) for p in t]) for n, t in water], [(c, n, [mv(p) for p in t]) for c, n, t in landuse],
            [(c, n, [mv(p) for p in l]) for c, n, l in waterways], [[mv(p) for p in t] for t in buildings],
            [(c, n, [mv(p) for p in l]) for c, n, l in roads], [(c, n, mv(p)) for c, n, p in places])


def build_tiles(out_dir, rid="testregion", rname="Test Region", shift=(0.0, 0.0)):
    water, landuse, waterways, buildings, roads, places = shifted(features(), *shift)
    BBOX = (TBBOX[0] + shift[1], TBBOX[1] + shift[0], TBBOX[2] + shift[1], TBBOX[3] + shift[0])
    blobs = {}
    for z in ZOOMS:
        x0, y0 = to_tile(BBOX[3], BBOX[0], z)
        x1, y1 = to_tile(BBOX[1], BBOX[2], z)
        for tx in range(int(x0), int(x1) + 1):
            for ty in range(int(y0), int(y1) + 1):
                tu = lambda ll: ll_to_tu(ll[0], ll[1], z, tx, ty)  # noqa: E731
                def inside(pts):   # bbox overlap with the buffered tile
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    return min(xs) < 4700 and max(xs) > -600 and min(ys) < 4700 and max(ys) > -600
                L = []
                f = [(0, n, [[tu(p) for p in t]]) for n, t in water]
                L.append((F.LAYER_WATER, F.GEOM_TRI, [x for x in f if inside(x[2][0])]))
                f = [(c, n, [[tu(p) for p in t]]) for c, n, t in landuse]
                L.append((F.LAYER_LANDUSE, F.GEOM_TRI, [x for x in f if inside(x[2][0])]))
                f = [(c, n, [[tu(p) for p in l]]) for c, n, l in waterways]
                L.append((F.LAYER_WATERWAY, F.GEOM_LINE, [x for x in f if inside(x[2][0])]))
                if z >= 14:
                    f = [(0, "", [[tu(p) for p in t]]) for t in buildings]
                    L.append((F.LAYER_BUILDING, F.GEOM_TRI, [x for x in f if inside(x[2][0])]))
                rs = sorted(roads, key=lambda r: -r[0])   # low class (minor) first -> drawn below
                f = [(c, n, [[tu(p) for p in l]]) for c, n, l in rs if z >= 14 or c <= 5 or c == 11]
                L.append((F.LAYER_ROAD, F.GEOM_LINE, [x for x in f if inside(x[2][0])]))
                f = [(c, n, [[tu(p)]]) for c, n, p in places if z >= 15 or c <= 3]
                L.append((F.LAYER_PLACE, F.GEOM_POINT,
                          [x for x in f if 0 <= x[2][0][0][0] < 4096 and 0 <= x[2][0][0][1] < 4096]))
                L = [l for l in L if l[2]]
                blobs[(z, tx, ty)] = F.encode_tile(z, tx, ty, L)
    d = os.path.join(out_dir, "regions", rid)
    os.makedirs(d, exist_ok=True)
    F.write_pak(os.path.join(d, "tiles.pak"), F.PAK_KIND_TILES, blobs)
    json.dump({"id": rid, "name": rname, "format": 1, "bbox": list(BBOX), "data_zooms": ZOOMS,
               "min_view_zoom": 11, "max_view_zoom": 19, "pak": "tiles.pak",
               "attribution": "© OpenStreetMap contributors"},
              open(os.path.join(d, "region.json"), "w"), indent=1)
    return len(blobs)


# ---------------- synthetic zone ----------------
def height_at(x, z):
    return 3.0 * math.sin(x / 90.0) * math.cos(z / 110.0) + 0.004 * (x - z)


def shade(rgb, k):
    return F.abgr(*[max(0, min(255, int(c * k))) for c in rgb])


def box(x0, z0, x1, z1, y0, h, rgb):
    """axis-aligned box: walls + roof, baked simple lighting, CCW from outside."""
    y1 = y0 + h
    v = []
    def quad(a, b, c, d, col):
        v.extend([(col, *a), (col, *b), (col, *c), (col, *a), (col, *c), (col, *d)])
    quad((x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1), shade(rgb, 1.05))       # roof
    quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), shade(rgb, 0.95))       # south
    quad((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0), shade(rgb, 0.65))       # north
    quad((x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1), shade(rgb, 0.85))       # east
    quad((x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), shade(rgb, 0.75))       # west
    return v


def build_zone(out_dir, zid="testzone", zname="Test Campus", shift=(0.0, 0.0), extra=None):
    cs = 128
    rng = (-3, -3, 2, 2)
    cell = 4.0
    x0, z0 = rng[0] * cs, rng[1] * cs
    nx, nz = int((rng[2] - rng[0] + 1) * cs / cell) + 1, int((rng[3] - rng[1] + 1) * cs / cell) + 1
    heights = [height_at(x0 + i * cell, z0 + j * cell) for j in range(nz) for i in range(nx)]
    d = os.path.join(out_dir, "zones", zid)
    os.makedirs(d, exist_ok=True)
    F.write_heightfield(os.path.join(d, "height.bin"), x0, z0, cell, nx, nz, heights)

    buildings = [(-60, -40, 60, -28, 10, (226, 200, 160)), (-60, 28, 60, 40, 10, (226, 200, 160)),
                 (-60, -28, -48, 28, 10, (226, 200, 160)), (48, -28, 60, 28, 10, (226, 200, 160)),
                 (-15, 22, 15, 34, 22, (210, 180, 150)),   # "church"
                 (150, -10, 170, 10, 6, (200, 190, 180))]
    for i in range(5):
        for j in range(3):
            buildings.append((-300 + i * 50, 120 + j * 50, -270 + i * 50, 145 + j * 50, 8 + (i * 7 + j * 3) % 14,
                              (190, 175, 160)))
    blobs = {}
    for cx in range(rng[0], rng[2] + 1):
        for cz in range(rng[1], rng[3] + 1):
            if (cx, cz) == (2, -3):
                continue   # leave a hole: renderer must cope with missing chunks
            subs, cols = [], []
            terr, ground, trees = [], [], []
            bx, bz = cx * cs, cz * cs
            step = 8.0
            n = int(cs / step)
            for i in range(n):
                for j in range(n):
                    xa, za = bx + i * step, bz + j * step
                    xb, zb = xa + step, za + step
                    hs = [height_at(xa, za), height_at(xb, za), height_at(xb, zb), height_at(xa, zb)]
                    g = 0.85 + 0.05 * math.sin(xa * 0.05) + 0.03 * ((i + j) % 2)
                    col = shade((120, 170, 90), g)
                    p = [(xa, hs[0], za), (xb, hs[1], za), (xb, hs[2], zb), (xa, hs[3], zb)]
                    # CCW seen from above (+y): a, d, c ; a, c, b  (z is south)
                    terr += [(col, *p[0]), (col, *p[3]), (col, *p[2]), (col, *p[0]), (col, *p[2]), (col, *p[1])]
            subs.append((F.SUB_TERRAIN, terr))
            # paths: a cross through the origin
            for (pa, pb, w) in [((-200, 0), (200, 0), 4), ((0, -300), (0, 200), 6)]:
                if pa[1] == pb[1]:
                    za, zb2 = pa[1] - w / 2, pa[1] + w / 2
                    xa, xb = max(pa[0], bx), min(pb[0], bx + cs)
                    if xa < xb and bz <= pa[1] < bz + cs:
                        for xs in range(int(xa), int(xb), 8):
                            xe = min(xs + 8, xb)
                            q = [(xs, za), (xe, za), (xe, zb2), (xs, zb2)]
                            c = shade((215, 205, 185), 1)
                            pts = [(c, x, height_at(x, z) + 0.15, z) for x, z in q]
                            ground += [pts[0], pts[3], pts[2], pts[0], pts[2], pts[1]]
                else:
                    xa, xb = pa[0] - w / 2, pa[0] + w / 2
                    za, zb2 = max(pa[1], bz), min(pb[1], bz + cs)
                    if za < zb2 and bx <= pa[0] < bx + cs:
                        for zs in range(int(za), int(zb2), 8):
                            ze = min(zs + 8, zb2)
                            q = [(xa, zs), (xb, zs), (xb, ze), (xa, ze)]
                            c = shade((215, 205, 185), 1)
                            pts = [(c, x, height_at(x, z) + 0.15, z) for x, z in q]
                            ground += [pts[0], pts[3], pts[2], pts[0], pts[2], pts[1]]
            if ground:
                subs.append((F.SUB_GROUND, ground))
            bv = []
            for (ax, az, bx2, bz2, h, rgb) in buildings:
                mx, mz = (ax + bx2) / 2, (az + bz2) / 2
                if bx <= mx < bx + cs and bz <= mz < bz + cs:
                    y0 = min(height_at(ax, az), height_at(bx2, bz2)) - 0.5
                    bv += box(ax, az, bx2, bz2, y0, h, rgb)
                    cols.append([(ax, az), (bx2, az), (bx2, bz2), (ax, bz2)])
            if (cx, cz) == (1, -1):   # tower landmark at (166, -6) ~ Hoover-ish
                y0 = height_at(160, -12)
                bv_l = box(160, -12, 172, 0, y0, 60, (230, 210, 170)) + box(158, -14, 174, 2, y0 + 60, 6, (190, 90, 60))
                subs.append((F.SUB_LANDMARK, bv_l))
            if bv:
                subs.append((F.SUB_BUILDING, bv))
            for k in range(6):   # trees: simple tetrahedra
                tx, tz = bx + 13 + (k * 37 + cx * 11) % 100, bz + 9 + (k * 53 + cz * 7) % 110
                if any(ax - 3 <= tx <= bx2 + 3 and az - 3 <= tz <= bz2 + 3 for ax, az, bx2, bz2, _, _ in buildings):
                    continue
                ty = height_at(tx, tz)
                c1, c2 = shade((60, 120, 60), 1.0), shade((60, 120, 60), 0.7)
                top = (tx, ty + 7, tz)
                a, b, c = (tx - 2, ty + 1, tz + 1.5), (tx + 2, ty + 1, tz + 1.5), (tx, ty + 1, tz - 2)
                trees += [(c1, *a), (c1, *b), (c1, *top), (c2, *b), (c2, *c), (c2, *top), (c1, *c), (c1, *a), (c1, *top)]
            if trees:
                subs.append((F.SUB_TREE, trees))
            blobs[F.chunk_key(cx, cz)] = F.encode_chunk(cx, cz, subs, cols)
    F.write_pak(os.path.join(d, "chunks.pak"), F.PAK_KIND_CHUNKS, blobs)
    polygon = [[la + shift[0], lo + shift[1]] for la, lo in
               [[37.4330, -122.1760], [37.4330, -122.1620], [37.4230, -122.1620], [37.4230, -122.1760]]]
    origin = [ORIGIN[0] + shift[0], ORIGIN[1] + shift[1]]
    meta = {"id": zid, "name": zname, "format": 1, "origin": origin, "y_ref_m": 0.0,
            "polygon": polygon, "chunk_size": cs, "chunk_range": list(rng), "pak": "chunks.pak",
            "height": "height.bin", "sky_rgb": [150, 200, 240], "fog_rgb": [200, 220, 235], "fog_start": 120,
            "fog_end": 260, "default_spawn": [0, 60, 0]}
    meta.update(extra or {})
    json.dump(meta, open(os.path.join(d, "zone.json"), "w"), indent=1)
    write_sim_route(out_dir, zid, origin)
    return len(blobs)


def zone_ll(origin, x, z):
    """zone metres -> (lat, lon), FORMATS.md projection"""
    return origin[0] - z / 110574.0, origin[1] + x / (111320.0 * math.cos(math.radians(origin[0])))


def write_sim_route(out_dir, zid, origin):
    """closed loop along the synthetic path cross (x axis -200..200 at z=0, z axis -300..200 at x=0), 5 m steps"""
    legs = [((0, 0), (180, 0)), ((180, 0), (0, 0)), ((0, 0), (0, -250)), ((0, -250), (0, 0)),
            ((0, 0), (-180, 0)), ((-180, 0), (0, 0))]
    pts = []
    for (ax, az), (bx, bz) in legs:
        n = max(1, int(math.hypot(bx - ax, bz - az) / 5))
        pts += [(ax + (bx - ax) * i / n, az + (bz - az) * i / n) for i in range(n)]
    pts.append((0, 0))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<gpx version="1.1" creator="make_testdata.py">',
             ' <trk><name>%s</name><trkseg>' % zid]
    for x, z in pts:
        la, lo = zone_ll(origin, x, z)
        lines.append('  <trkpt lat="%.7f" lon="%.7f"></trkpt>' % (la, lo))
    lines += [" </trkseg></trk>", "</gpx>", ""]
    open(os.path.join(out_dir, "sim", zid + ".gpx"), "w").write("\n".join(lines))


def travel_fixtures(out):
    overlap = [[-0.2, -0.2], [-0.2, 0.2], [0.2, 0.2], [0.2, -0.2]]
    home_overlap = [[9.9, 19.9], [9.9, 20.1], [10.1, 20.1], [10.1, 19.9]]
    for with_overlay in (False, True):
        root = Path(out) / ("travel-overlay" if with_overlay else "travel-public")
        fixtures = {
            "manifest.json": {"regions": ["testregion", "u_region"], "zones": ["campus_lidar", "campus", "u_zone"]},
            "regions/testregion/region.json": {"bbox": [-10, -10, 10, 10]},
            "regions/u_region/region.json": {"bbox": [50, 50, 52, 52]},
            "zones/campus/zone.json": {"origin": [0, 0], "airport": "SFO", "region": "testregion", "polygon": overlap},
            "zones/campus_lidar/zone.json": {"name": "Campus (LiDAR method)", "origin": [0, 0],
                                             "category": "university", "region": "testregion",
                                             "listed": False, "travel_only": True, "polygon": overlap},
            "zones/u_zone/zone.json": {"origin": [1, 2], "category": "university", "region": "testregion",
                                         "home": [1.01, 2.01], "default_spawn": [8.5, -3, 47]},
            "landmarks.json": {"landmarks": [{"name": "Public POI", "lat": 0, "lon": 0}]},
            "universities.json": {"format": 1, "universities": [
                {"id": "marker", "name": "Marker University", "lat": 40, "lon": 178,
                 "airport": "XYZ", "airport_ll": [40.5, 177.5], "colors": ["#123456", "#FFFFFF"]},
                {"id": "region", "name": "Regional University", "lat": 51, "lon": 51, "region": "u_region"},
                {"id": "zone", "name": "Campus University", "lat": 1.1, "lon": 2.1, "zone": "u_zone"},
            ]},
        }
        if with_overlay:
            fixtures.update({
                "private/manifest.json": {"regions": ["private-test", "testregion"], "zones": ["home_lidar", "test-home", "campus"]},
                "private/regions/testregion/region.json": {"name": "Conflicting private region", "bbox": [30, 30, 35, 35]},
                "private/regions/private-test/region.json": {"bbox": [19, 9, 22, 12]},
                "private/zones/home_lidar/zone.json": {
                    "name": "Synthetic LiDAR Home, Example", "origin": [10, 20], "category": "home",
                    "polygon": home_overlap, "region": "private-test", "travel_only": True,
                },
                "private/zones/test-home/zone.json": {
                    "polygon": home_overlap,
                    "origin": [10, 20], "home": [10.5, 20.5], "category": "home",
                    "where": "Synthetic Region", "airport": "TST", "airport_ll": [11, 21],
                },
                "private/zones/campus/zone.json": {
                    "name": "Campus Override", "origin": [0, 0], "airport": "SFO", "region": "testregion",
                },
                "private/landmarks.json": {"landmarks": [{"name": "Overlay POI", "lat": 10, "lon": 20}]},
            })
        for path, content in fixtures.items():
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(content) + "\n", encoding="utf-8")


def id_boundary_fixture(out):
    root = Path(out) / "id-boundary"
    good, long = "a" * 31, "a" * 32
    fixtures = {
        "manifest.json": {"regions": [long, good], "zones": [long, good]},
        "universities.json": {"universities": [
            {"id": "b" * 24, "lat": 1, "lon": 2}, {"id": "b" * 23, "lat": 1, "lon": 2}]},
    }
    for ident in (good, long):
        fixtures[f"regions/{ident}/region.json"] = {"id": ident}
        fixtures[f"zones/{ident}/zone.json"] = {"id": ident}
    for rel, value in fixtures.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")



def many_zones_fixture(out, n=60):
    """many-zones/: n lite university zones + regions (more than the old 8-slot limit), all linked
    from universities.json, plus 2 private homes; metadata only (zone assets load lazily)."""
    root = Path(out) / "many-zones"
    ids = [f"u_t{i:02d}" for i in range(n)]
    files = {"manifest.json": {"format": 1, "regions": ids, "zones": ids},
             "universities.json": {"format": 1, "universities": [
                 {"id": f"t{i:02d}", "name": f"Test University {i:02d}", "lat": -60 + 2 * i, "lon": -170 + 5 * i,
                  "airport": "SFO", "colors": ["#123456", "#FFFFFF"], "region": rid, "zone": rid}
                 for i, rid in enumerate(ids)]},
             "private/manifest.json": {"format": 1, "regions": [], "zones": ["home_a", "home_b"]},
             "private/zones/home_a/zone.json": {"origin": [10, 20], "category": "home"},
             "private/zones/home_b/zone.json": {"origin": [11, 21], "category": "home"}}
    for i, rid in enumerate(ids):
        lat, lon = -60 + 2 * i, -170 + 5 * i
        files[f"regions/{rid}/region.json"] = {"bbox": [lon - 0.02, lat - 0.02, lon + 0.02, lat + 0.02]}
        files[f"zones/{rid}/zone.json"] = {"origin": [lat, lon], "category": "university", "region": rid}
    for path, content in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(content) + "\n", encoding="utf-8")


def merge_campus_fixture(out):
    """merge-campus/: a full campus zone (category "campus", like stanford in paloalto) around a school
    whose universities.json entry links a lite university zone, plus an unrelated campus zone. The school
    must link the full zone (one Universities row, no duplicate), the lite zone must not be listed, and
    the unrelated zone goes to the "Other" picker group. Also a private home for default favourites."""
    root = Path(out) / "merge-campus"
    box = lambda la, lo, d: [[la - d, lo - d], [la - d, lo + d], [la + d, lo + d], [la + d, lo - d]]
    files = {
        "manifest.json": {"format": 1, "regions": ["full", "u_lite"], "zones": ["fullcampus", "u_lite", "museum"]},
        "regions/full/region.json": {"bbox": [-122.3, 37.3, -122.0, 37.6]},
        "regions/u_lite/region.json": {"bbox": [-122.2, 37.4, -122.1, 37.5]},
        "zones/fullcampus/zone.json": {"name": "Big Campus", "origin": [37.43, -122.17], "region": "full",
                                       "polygon": box(37.43, -122.17, 0.03)},
        "zones/u_lite/zone.json": {"origin": [37.43, -122.17], "category": "university", "region": "u_lite",
                                   "polygon": box(37.43, -122.17, 0.01)},
        "zones/museum/zone.json": {"name": "Museum", "origin": [40.0, -100.0], "polygon": box(40.0, -100.0, 0.01)},
        "universities.json": {"format": 1, "universities": [
            {"id": "stanford", "name": "Stanford University", "lat": 37.4275, "lon": -122.1697,
             "colors": ["#8C1515", "#FFFFFF"], "region": "u_lite", "zone": "u_lite"},
            {"id": "other", "name": "Other College", "lat": 10, "lon": 10, "colors": ["#123456", "#FFFFFF"]}]},
        "private/manifest.json": {"format": 1, "regions": [], "zones": ["home_a"]},
        "private/zones/home_a/zone.json": {"origin": [30, 30], "category": "home", "polygon": box(30, 30, 0.01)},
        "private/landmarks.json": {"landmarks": [{"name": "Home A", "lat": 30, "lon": 30, "category": "home", "icon": "home"}]},
        "landmarks.json": {"landmarks": [{"name": "Fountain", "lat": 37.43, "lon": -122.17}]},
    }
    for path, content in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(content) + "\n", encoding="utf-8")


def unlisted_fixture(out):
    """unlisted/: the campus listing gate (universities.json "listed"). A full campus zone (Stanford-like,
    listed), a listed lite campus, a legacy row without the key (listed), two unlisted lite campuses (one
    whose region a private home shares, so the region stays) and an unlisted map-only marker. The app hides
    the unlisted ones unless [debug] show_unlisted_campuses / PN_SHOW_UNLISTED is set."""
    root = Path(out) / "unlisted"
    box = lambda la, lo, d: [[la - d, lo - d], [la - d, lo + d], [la + d, lo + d], [la + d, lo - d]]
    bbox = lambda la, lo, d: [lo - d, la - d, lo + d, la + d]
    lite = lambda la, lo, rid: {"origin": [la, lo], "category": "university", "region": rid,
                                "home": [la, lo], "polygon": box(la, lo, 0.01)}
    uni = lambda ident, name, la, lo, **kw: {"id": ident, "name": name, "lat": la, "lon": lo,
                                             "colors": ["#123456", "#FFFFFF"], **kw}
    files = {
        "manifest.json": {"format": 1, "regions": ["full", "u_shown", "u_hid", "u_hid2"],
                          "zones": ["fullcampus", "u_shown", "u_hid", "u_hid2"]},
        "regions/full/region.json": {"bbox": bbox(37.43, -122.17, 0.1)},
        "regions/u_shown/region.json": {"name": "Shown U", "bbox": bbox(45, -90, 0.02)},
        "regions/u_hid/region.json": {"name": "Hidden U", "bbox": bbox(40, -80, 0.02)},
        "regions/u_hid2/region.json": {"name": "Hidden Two", "bbox": bbox(42, -85, 0.02)},
        "zones/fullcampus/zone.json": {"name": "Big Campus", "origin": [37.43, -122.17], "region": "full",
                                       "polygon": box(37.43, -122.17, 0.03)},
        "zones/u_shown/zone.json": {"name": "Shown U", **lite(45, -90, "u_shown")},
        "zones/u_hid/zone.json": {"name": "Hidden U", **lite(40, -80, "u_hid")},
        "zones/u_hid2/zone.json": {"name": "Hidden Two", **lite(42, -85, "u_hid2")},
        "landmarks/u_hid.json": {"landmarks": [{"name": "Hidden Quad", "lat": 40, "lon": -80, "tier": 1,
                                                "radius": 50, "blurb": "x", "short": "HQ"}]},
        "universities.json": {"format": 1, "universities": [
            uni("stanford", "Stanford University", 37.4275, -122.1697, listed=True),
            uni("shown", "Shown U", 45, -90, zone="u_shown", region="u_shown", listed=True),
            uni("legacy", "Legacy College", 10, 10),
            uni("hid", "Hidden U", 40, -80, zone="u_hid", region="u_hid", listed=False),
            uni("hid2", "Hidden Two", 42, -85, zone="u_hid2", region="u_hid2", listed=False),
            uni("ghost", "Ghost College", 20, 20, listed=False)]},
        "private/manifest.json": {"format": 1, "regions": [], "zones": ["home_b"]},
        "private/zones/home_b/zone.json": {"origin": [42.005, -85.005], "category": "home", "region": "u_hid2",
                                           "polygon": box(42.005, -85.005, 0.001)},
    }
    for path, content in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(content) + "\n", encoding="utf-8")


def pitched_roof_fixture(out):
    """Three roof shapes and a minor-0 chunk, independent of the production roof emitter."""
    def rect(x0, z0, x1, z1):
        return [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]

    def facet(cx, ring, y, dx, dz):
        return struct.pack("<Hhii", len(ring), round(y * 10), round(dx * 65536), round(dz * 65536)) + b"".join(
            struct.pack("<hh", (x - cx * 128) * 100, z * 100) for x, z in ring)

    gable = rect(124, 4, 132, 12)
    hip = rect(38, 44, 50, 52)
    steep = rect(65, 52, 73, 60)
    blobs = {F.chunk_key(-1, 0): F.encode_chunk(-1, 0, [], [(rect(-20, 4, -10, 12), 12)])}
    damaged = F.chunk_key(-2, 0)
    blobs[damaged] = F.encode_chunk(-2, 0, [], [(rect(-148, 4, -138, 12), 12)], collider_minor=F.ROOF_MINOR)
    blobs[(*damaged[:2], F.ROOF_KEY)] = struct.pack("<4sHHIHh", b"PNRF", F.ROOF_MINOR, 1, 1, 0, 80)
    for cx, cols, eaves, planes in [
        (0, [(gable, 11), (hip, 11), (steep, 13)], [10, 10, 8], [
            (rect(124, 4, 128, 12), 10, 0.5, 0),
            ([(38, 44), (50, 44), (46, 48), (42, 48)], 10, 0, 0.5),
            ([(50, 44), (50, 52), (46, 48)], 10, -0.5, 0),
            ([(50, 52), (38, 52), (42, 48), (46, 48)], 10, 0, -0.5),
            ([(38, 52), (38, 44), (42, 48)], 10, 0.5, 0),
            (steep, 8, 1.25, 0),
            (rect(43, 49, 45, 51), 16, 0, 0),
        ]),
        (1, [(gable, 11)], [10], [(rect(128, 4, 132, 12), 12, -0.5, 0)]),
    ]:
        key = F.chunk_key(cx, 0)
        blobs[key] = F.encode_chunk(cx, 0, [], cols, collider_minor=F.ROOF_MINOR)
        blobs[(*key[:2], F.ROOF_KEY)] = (
            struct.pack("<4sHHI", b"PNRF", F.ROOF_MINOR, len(eaves), len(planes))
            + b"".join(struct.pack("<Hh", i, y * 10) for i, y in enumerate(eaves))
            + b"".join(facet(cx, *plane) for plane in planes)
        )
    F.write_pak(Path(out) / "pitched_roofs.pak", F.PAK_KIND_CHUNKS, blobs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data-test"))
    a = ap.parse_args()
    out = a.out
    os.makedirs(os.path.join(out, "sim"), exist_ok=True)
    nt = build_tiles(out)
    nc = build_zone(out, extra={
        "region": "testregion", "airport": "SFO", "style": "stanford",
        "vehicles": [
            {"model": "mercedes_190d", "x": 1, "z": 2, "yaw_deg": 90},
            {"model": "../invalid", "x": 1, "z": 2, "yaw_deg": 90},
            {"model": "mercedes_190d", "x": -5, "z": 18, "yaw_deg": -20, "variant": "fixture"},
        ],
    })
    priv = os.path.join(out, "private")
    os.makedirs(os.path.join(priv, "sim"), exist_ok=True)
    nt += build_tiles(priv, "testtown", "Test Town", SHIFT2)
    home = list(zone_ll([ORIGIN[0] + SHIFT2[0], ORIGIN[1] + SHIFT2[1]], 0, 28))   # the "church" box, as a house
    nc += build_zone(priv, "testhome", "Test Home, Colorado", SHIFT2,
                     {"region": "testtown", "airport": "TST", "airport_ll": [39.8561, -104.6737],
                      "style": "midwest_suburb", "home": home, "category": "home", "where": "Colorado"})
    json.dump({"format": 1, "regions": ["testregion"], "zones": ["testzone"]},
              open(os.path.join(out, "manifest.json"), "w"))
    json.dump({"format": 1, "regions": ["testtown"], "zones": ["testhome"]},
              open(os.path.join(priv, "manifest.json"), "w"))
    json.dump({"landmarks": [{"name": "Test Home", "lat": home[0], "lon": home[1], "category": "home",
                              "icon": "home", "color": "#8c1515", "show3d": True}]},
              open(os.path.join(priv, "landmarks.json"), "w"))
    json.dump({"format": 1, "universities": [
        {"id": "testu", "name": "Test University", "where": "California", "abbr": "TU", "lat": ORIGIN[0],
         "lon": ORIGIN[1], "colors": ["#8C1515", "#FFFFFF"], "airport": "SFO", "zone": "testzone"},
        {"id": "mapu", "name": "Map Only College", "where": "Massachusetts", "abbr": "MOC", "lat": 42.3601,
         "lon": -71.0942, "colors": ["#A31F34", "#8A8B8C"], "airport": "BOS", "airport_ll": [42.3656, -71.0096]},
        {"id": "faru", "name": "Far Away Institute", "where": "England", "abbr": "", "lat": 51.7548,
         "lon": -1.2544, "colors": ["#002147", "#FFFFFF"], "airport": "LHR", "airport_ll": [51.47, -0.4543]}]},
        open(os.path.join(out, "universities.json"), "w"))
    os.makedirs(os.path.join(out, "world"), exist_ok=True)
    for rel in ("config.ini", "landmarks.json", os.path.join("world", "world.bin")):
        src = os.path.join(ROOT, "data", rel)
        dst = os.path.join(out, rel)
        if os.path.exists(src) and not (rel == "landmarks.json" and os.path.exists(dst)):
            shutil.copyfile(src, dst)
    travel_fixtures(out)
    many_zones_fixture(out)
    id_boundary_fixture(out)
    merge_campus_fixture(out)
    unlisted_fixture(out)
    pitched_roof_fixture(out)
    os.makedirs(os.path.join(out, "textures"), exist_ok=True)
    shutil.copyfile(os.path.join(ROOT, "data", "textures", "default.ptx"),
                    os.path.join(out, "textures", "default.ptx"))
    print("testdata: %s  (%d tiles, %d chunks)" % (out, nt, nc))


if __name__ == "__main__":
    main()
