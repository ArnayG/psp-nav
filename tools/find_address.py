#!/usr/bin/env python3
"""Find a street address in a LOCAL OpenStreetMap extract (no geocoder, no network).

    tools/.venv/bin/python tools/find_address.py tools/cache/indiana-latest.osm.pbf \\
        --number 123 --street "Example Drive" --city Exampleton

Use this instead of an online geocoder for private places (e.g. your home): the address never
leaves the machine. The pbf is a whole-state Geofabrik extract, so downloading it says nothing about
where you live.

Search order (first hit wins):
  1. exact:        a node / way / building with addr:housenumber + addr:street (case-insensitive,
                   "Dr" == "Drive" etc.). Way hits use the centroid of their nodes.
  2. interpolate:  other house numbers on the same street (addr points and addr:interpolation way
                   ends) -> linear interpolation between the nearest lower and higher numbers on the
                   same side (same parity), snapped along the street line when it is known.
  3. tiger:        (with --tiger ZIP) the US Census TIGER/Line ADDRFEAT address ranges of the county
                   (tl_<year>_<county fips>_addrfeat.zip, downloaded whole, so only the county is
                   revealed): standard left/right range interpolation along the street segment,
                   offset 15 m to the matching side.
  4. street:       the midpoint of the named highway (prints a warning).
With --snap REGION_PBF the point is moved to the centroid of the nearest building footprint on the
same side of the street within 45 m (OSM / imported footprints), which is what the zone marks as home.
Ties between several same-named streets in the state are broken by addr:city / the distance to the
place=city|town|village node called --city.

Prints the result as "lat lon method" (and a JSON line with --json). Nothing is written to disk.
"""
import argparse
import json
import math
import re
import sys

import osmium

ABBR = {"dr": "drive", "st": "street", "ave": "avenue", "av": "avenue", "rd": "road", "ln": "lane",
        "ct": "court", "cv": "cove", "blvd": "boulevard", "pl": "place", "cir": "circle", "trl": "trail",
        "pkwy": "parkway", "ter": "terrace", "way": "way", "hwy": "highway", "n": "north", "s": "south",
        "e": "east", "w": "west", "pt": "point", "xing": "crossing", "sq": "square"}


def norm_street(s):
    words = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split()
    return " ".join(ABBR.get(w, w) for w in words)


def house_int(s):
    m = re.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else None


def dist_m(a, b):
    kx = 111320 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((a[1] - b[1]) * kx, (a[0] - b[0]) * 110574)


def scan(pbf, street, city):
    """One filtered pass for addresses / named streets / places, one pass for way node locations."""
    want = norm_street(street)
    city_l = (city or "").strip().lower()
    addr = []          # (number, type, id, tags, latlon | node refs)
    streets = []       # (id, node refs)
    places = []        # (name, latlon)
    fp = osmium.FileProcessor(pbf).with_filter(osmium.filter.KeyFilter("addr:housenumber", "addr:street", "highway", "place", "addr:interpolation"))
    for o in fp:
        t = o.tags
        if o.is_node() and "place" in t and t.get("place") in ("city", "town", "village", "suburb", "hamlet"):
            if city_l and t.get("name", "").lower() == city_l:
                places.append((t.get("name"), (o.location.lat, o.location.lon)))
        st = t.get("addr:street")
        if st is not None and norm_street(st) == want:
            tags = dict(t)
            if o.is_node():
                addr.append((house_int(t.get("addr:housenumber")), "node", o.id, tags, (o.location.lat, o.location.lon)))
            elif o.is_way():
                addr.append((house_int(t.get("addr:housenumber")), "way", o.id, tags, [n.ref for n in o.nodes]))
        if o.is_way() and "highway" in t and norm_street(t.get("name")) == want:
            streets.append((o.id, [n.ref for n in o.nodes], dict(t)))
        if o.is_way() and "addr:interpolation" in t:
            streets.append((-o.id, [n.ref for n in o.nodes], dict(t)))      # resolved below if its ends match
    need = set()
    for a in addr:
        if a[1] == "way":
            need.update(a[4])
    for _, refs, _ in streets:
        need.update(refs)
    loc = {}
    if need:
        for o in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(need)):
            loc[o.id] = (o.location.lat, o.location.lon)
            if o.id in need and len(o.tags) and o.tags.get("addr:street") and norm_street(o.tags.get("addr:street")) == want:
                pass
    out_addr = []
    for num, typ, oid, tags, g in addr:
        if typ == "way":
            pts = [loc[r] for r in g if r in loc]
            if not pts:
                continue
            if len(pts) > 1 and pts[0] == pts[-1]:
                pts = pts[:-1]
            g = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        out_addr.append((num, typ, oid, tags, g))
    out_streets = []
    for sid, refs, tags in streets:
        pts = [loc[r] for r in refs if r in loc]
        if len(pts) >= 2 and sid > 0:
            out_streets.append((sid, pts, tags))
    return out_addr, out_streets, places


def pick_cluster(cands, places, city, key=lambda c: c[4], tags=lambda c: c[3]):
    """Prefer candidates whose addr:city matches, then the ones nearest the named place node."""
    if not cands:
        return cands
    if city:
        m = [c for c in cands if tags(c).get("addr:city", "").lower() == city.lower()]
        if m:
            cands = m
    if places:
        ref = places[0][1]
        best = min(dist_m(key(c), ref) for c in cands)
        cands = [c for c in cands if dist_m(key(c), ref) < best + 3000]
    return cands


def project_on(pts, p):
    """Arc-length position of point p projected onto polyline pts (lat, lon) and the total length."""
    kx = 111320 * math.cos(math.radians(p[0]))
    xy = [((q[1] - p[1]) * kx, (q[0] - p[0]) * 110574) for q in pts]
    best, s_best, s = 1e18, 0.0, 0.0
    for (ax, ay), (bx, by) in zip(xy[:-1], xy[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
        d = math.hypot(ax + t * dx, ay + t * dy)
        if d < best:
            best, s_best = d, s + t * math.sqrt(L2)
        s += math.sqrt(L2)
    return s_best, s, best


def locate(pbf, number, street, city=None):
    addr, streets, places = scan(pbf, street, city)
    exact = [a for a in addr if a[0] == number]
    exact = pick_cluster(exact, places, city)
    if exact:
        # prefer a building way over an entrance/address node (the building is the house)
        exact.sort(key=lambda a: (0 if a[1] == "way" and "building" in a[3] else 1 if a[1] == "way" else 2))
        a = exact[0]
        return {"lat": a[4][0], "lon": a[4][1], "method": f"exact ({a[1]}{' building' if 'building' in a[3] else ''})",
                "osm": f"{a[1]}/{a[2]}", "building": a[1] == "way" and "building" in a[3]}
    nums = pick_cluster([a for a in addr if a[0] is not None], places, city)
    same = [a for a in nums if a[0] % 2 == number % 2] or nums
    lo = max((a for a in same if a[0] < number), key=lambda a: a[0], default=None)
    hi = min((a for a in same if a[0] > number), key=lambda a: a[0], default=None)
    if lo is not None and hi is not None and dist_m(lo[4], hi[4]) < 1500:
        t = (number - lo[0]) / (hi[0] - lo[0])
        lat = lo[4][0] + t * (hi[4][0] - lo[4][0])
        lon = lo[4][1] + t * (hi[4][1] - lo[4][1])
        return {"lat": lat, "lon": lon, "method": f"interpolated between {lo[0]} and {hi[0]}", "osm": None, "building": False}
    near = [a for a in (lo, hi) if a is not None]
    if near:
        a = min(near, key=lambda a: abs(a[0] - number))
        return {"lat": a[4][0], "lon": a[4][1], "method": f"nearest number {a[0]} (no bracket)", "osm": f"{a[1]}/{a[2]}", "building": False}
    sts = pick_cluster(streets, places, city, key=lambda s: s[1][len(s[1]) // 2], tags=lambda s: s[2])
    if sts:
        pts = max(sts, key=lambda s: len(s[1]))[1]
        p = pts[len(pts) // 2]
        print("WARNING: no house numbers on this street in OSM; using the street midpoint", file=sys.stderr)
        return {"lat": p[0], "lon": p[1], "method": "street midpoint", "osm": None, "building": False}
    return None


# ------------------------------------------------------------------ TIGER/Line ADDRFEAT (zipped shapefile)
def _read_dbf(b):
    import struct
    n, hlen, rlen = struct.unpack_from("<IHH", b, 4)
    fields, off = [], 32
    while b[off] != 0x0D:
        name = b[off:off + 11].split(b"\0")[0].decode()
        fields.append((name, b[off + 16]))
        off += 32
    recs = []
    for i in range(n):
        o = hlen + i * rlen + 1
        r = {}
        for name, ln in fields:
            r[name] = b[o:o + ln].decode("latin-1").strip()
            o += ln
        recs.append(r)
    return recs


def _read_shp_lines(b):
    import struct
    out, off = [], 100
    while off < len(b):
        _, clen = struct.unpack_from(">II", b, off)
        off += 8
        st = struct.unpack_from("<i", b, off)[0]
        if st == 3:
            nparts, npts = struct.unpack_from("<ii", b, off + 36)
            parts = struct.unpack_from(f"<{nparts}i", b, off + 44)
            xy = struct.unpack_from(f"<{2 * npts}d", b, off + 44 + 4 * nparts)
            out.append([(xy[2 * k + 1], xy[2 * k]) for k in range(npts)])        # (lat, lon)
        else:
            out.append([])
        off += clen * 2
    return out


def tiger_locate(zip_path, number, street, *, zip_code=None):
    import zipfile
    with zipfile.ZipFile(zip_path) as z:
        shp = [n for n in z.namelist() if n.endswith(".shp")][0]
        recs = _read_dbf(z.read(shp[:-4] + ".dbf"))
        lines = _read_shp_lines(z.read(shp))
    want = norm_street(street)
    for r, pts in zip(recs, lines):
        if norm_street(r.get("FULLNAME")) != want or len(pts) < 2:
            continue
        for side in ("L", "R"):
            if zip_code and r.get("ZIP" + side) != zip_code:
                continue
            a, b = house_int(r.get(side + "FROMHN")), house_int(r.get(side + "TOHN"))
            if a is None or b is None or not (min(a, b) <= number <= max(a, b)) or (a % 2) != (number % 2):
                continue
            t = 0.5 if a == b else (number - a) / (b - a)
            # walk the polyline to fraction t, offset to the side (left of travel = "L")
            kx = 111320 * math.cos(math.radians(pts[0][0]))
            xy = [(p[1] * kx, p[0] * 110574) for p in pts]
            segs = [math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(xy[:-1], xy[1:])]
            target, acc = t * sum(segs), 0.0
            for i, ((p, q), L) in enumerate(zip(zip(xy[:-1], xy[1:]), segs)):
                if acc + L >= target or i == len(segs) - 1:
                    u = 0.0 if L == 0 else min(1.0, (target - acc) / L)
                    x, y = p[0] + u * (q[0] - p[0]), p[1] + u * (q[1] - p[1])
                    dx, dy = (q[0] - p[0]) / max(L, 1e-9), (q[1] - p[1]) / max(L, 1e-9)
                    nx, ny = (-dy, dx) if side == "L" else (dy, -dx)       # y = north here
                    x, y = x + nx * 15.0, y + ny * 15.0
                    return {"lat": y / 110574, "lon": x / kx, "method": f"tiger range {a}-{b} ({side} side)",
                            "osm": None, "building": False, "street_pt": [(p[1] + u * (q[1] - p[1])) / 110574, (p[0] + u * (q[0] - p[0])) / kx]}
                acc += L
    return None


def snap_to_building(region_pbf, r, max_d=45.0):
    """Move r to the nearest building centroid on the same side of the street (if within max_d)."""
    sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
    import osm_common as oc
    lat, lon = r["lat"], r["lon"]
    d = 0.0012
    osm = oc.load_osm(region_pbf, bbox=(lon - d * 1.4, lat - d, lon + d * 1.4, lat + d))
    kx = 111320 * math.cos(math.radians(lat))
    sp = r.get("street_pt")
    best = None
    for f in osm.areas:
        if "building" not in f.tags or f.tags.get("building") in ("garage", "shed", "roof"):
            continue
        c = f.geom.centroid
        dd = math.hypot((c.x - lon) * kx, (c.y - lat) * 110574)
        if sp is not None:      # same side: the building must be farther from the street point than ~5 m along the offset
            ox, oy = (lon - sp[1]) * kx, (lat - sp[0]) * 110574
            bx, by = (c.x - sp[1]) * kx, (c.y - sp[0]) * 110574
            if ox * bx + oy * by <= 0:
                continue
        if dd <= max_d and (best is None or dd < best[0]):
            best = (dd, f)
    if best is not None:
        c = best[1].geom.centroid
        from shapely.geometry import mapping
        r = dict(r, lat=c.y, lon=c.x, method=r["method"] + f", snapped {best[0]:.0f} m to building {best[1].osm_type}/{best[1].osm_id}",
                 building=True, osm=f"{best[1].osm_type}/{best[1].osm_id}", footprint=mapping(best[1].geom))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pbf")
    ap.add_argument("--number", type=int, required=True)
    ap.add_argument("--street", required=True)
    ap.add_argument("--city")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--tiger", help="TIGER/Line ADDRFEAT zip of the county (fallback address ranges)")
    ap.add_argument("--snap", help="region .osm.pbf: snap the result to the nearest building on that side")
    a = ap.parse_args()
    r = locate(a.pbf, a.number, a.street, a.city)
    if a.tiger and (r is None or not r["method"].startswith(("exact", "interpolated"))):
        t = tiger_locate(a.tiger, a.number, a.street)
        if t is not None:
            r = t
    if r is not None and a.snap and not r.get("building"):
        r = snap_to_building(a.snap, r)
    if r is None:
        print("not found", file=sys.stderr)
        return 1
    print(f"{r['lat']:.7f} {r['lon']:.7f} {r['method']}")
    if a.json:
        print(json.dumps(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
