"""Bake a tiny map of the continental US for the plane-flight animation.

Downloads Natural Earth 1:50m vector data (public domain, https://www.naturalearthdata.com,
GeoJSON mirror at github.com/nvkelso/natural-earth-vector) into tools/cache/naturalearth/
(cached; --force re-downloads) and writes data/world/conus.bin (magic PNWM, see
docs/FORMATS.md, "World map").

Layers (draw order 2, 1, 3, 6, 5, 4):
  1 US land fill (lower 48)       geom 3 triangles
  2 neighbouring land fill         geom 3 (Canada, Mexico, Bahamas, Cuba)
  3 large lakes fill               geom 3
  4 coastline + Great Lakes shores geom 2 polylines
  5 US state borders               geom 2
  6 international borders          geom 2 (US-Canada, US-Mexico)

Fill polygons are cut on a 2x2 degree grid aligned to even degrees before triangulation, so
every triangle lies in exactly one cell; each cell becomes one triangle-list part.

    tools/.venv/bin/python tools/build_world.py [--out data/world/conus.bin] [--force] [--preview x.png]
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

import requests
import shapely
from shapely.geometry import LineString, MultiLineString, Polygon, box
from shapely.ops import linemerge, unary_union

REPO = Path(__file__).resolve().parent.parent
CACHE = REPO / "tools" / "cache" / "naturalearth"
NE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/{}.geojson"
NE_FILES = [
    "ne_50m_admin_1_states_provinces",
    "ne_50m_admin_1_states_provinces_lines",
    "ne_50m_coastline",
    "ne_50m_admin_0_countries",
    "ne_50m_admin_0_boundary_lines_land",
    "ne_50m_lakes",
]

LON_MIN, LON_MAX, LAT_MIN, LAT_MAX = -127.5, -65.0, 23.0, 50.5
LON0 = (LON_MIN + LON_MAX) / 2  # -96.25
LAT0 = (LAT_MIN + LAT_MAX) / 2  # 36.75
Q = 0.002
CELL = 2.0
MAGIC = b"PNWM"
VERSION = 1

K_US, K_NEIGHBOUR, K_LAKES, K_COAST, K_STATES, K_INTL = 1, 2, 3, 4, 5, 6
G_LINE, G_TRI = 2, 3
DRAW_ORDER = [K_NEIGHBOUR, K_US, K_LAKES, K_INTL, K_STATES, K_COAST]

FILL_TOL = 0.03   # Douglas-Peucker tolerance for fills, degrees
LINE_TOL = 0.03   # ... for polylines
LAKE_MIN_AREA = 0.15  # square degrees
GREAT_LAKES = {"Lake Superior", "Lake Michigan", "Lake Huron", "Lake Erie", "Lake Ontario"}
NEIGHBOURS = {"CAN", "MEX", "BHS", "CUB"}
NOT_CONUS = {"AK", "HI"}

BBOX = box(LON_MIN, LAT_MIN, LON_MAX, LAT_MAX)


# ---------------------------------------------------------------- data
def fetch(force=False):
    CACHE.mkdir(parents=True, exist_ok=True)
    for name in NE_FILES:
        path = CACHE / f"{name}.geojson"
        if path.exists() and path.stat().st_size > 0 and not force:
            continue
        print(f"downloading {name} ...", file=sys.stderr)
        r = requests.get(NE_URL.format(name), timeout=120)
        r.raise_for_status()
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(r.content)
        tmp.replace(path)


def load(name):
    with open(CACHE / f"{name}.geojson", encoding="utf-8") as f:
        feats = json.load(f)["features"]
    out = []
    for ft in feats:
        if ft.get("geometry") is None:
            continue
        props = {k.lower(): v for k, v in (ft.get("properties") or {}).items()}
        out.append((props, shapely.geometry.shape(ft["geometry"])))
    return out


# ---------------------------------------------------------------- geometry helpers
def polys_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if hasattr(g, "geoms"):
        return [p for sub in g.geoms for p in polys_of(sub)]
    return []


def lines_of(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type == "LinearRing":
        return [LineString(g.coords)]
    if hasattr(g, "geoms"):
        return [l for sub in g.geoms for l in lines_of(sub)]
    return []


def qx(lon):
    return int(round((lon - LON0) / Q))


def qy(lat):
    return int(round((lat - LAT0) / Q))


def cells():
    x0 = math.floor(LON_MIN / CELL) * CELL
    y0 = math.floor(LAT_MIN / CELL) * CELL
    x = x0
    while x < LON_MAX:
        y = y0
        while y < LAT_MAX:
            yield box(x, y, x + CELL, y + CELL)
            y += CELL
        x += CELL


def triangulate(poly):
    """Triangles (list of 3 (lon, lat) tuples) covering poly; centroid-inside filter."""
    tris = shapely.constrained_delaunay_triangles(poly)
    prep = shapely.prepared.prep(poly.buffer(1e-9))
    out = []
    for t in getattr(tris, "geoms", []):
        if prep.contains(t.centroid):
            out.append(list(t.exterior.coords)[:3])
    return out


def fill_parts(geom):
    """Cut on the grid, triangulate, quantize, wind CCW. One part (flat point list) per cell."""
    geom = geom.intersection(BBOX)
    parts = []
    for c in cells():
        piece = geom.intersection(c)
        pts = []
        for p in polys_of(piece):
            p = p.buffer(0)
            for pp in polys_of(p):
                for tri in triangulate(pp):
                    q = [(qx(a), qy(b)) for a, b in tri]
                    (x1, y1), (x2, y2), (x3, y3) = q
                    area2 = (x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1)
                    if area2 == 0:
                        continue
                    if area2 < 0:
                        q = [q[0], q[2], q[1]]
                    pts.extend(q)
        while pts:
            chunk, pts = pts[:65535 - 65535 % 3], pts[65535 - 65535 % 3:]
            parts.append(chunk)
    return parts


def line_parts(geom, tol=LINE_TOL):
    geom = geom.intersection(BBOX)
    ls = lines_of(geom)
    if not ls:
        return []
    merged = linemerge(MultiLineString(ls)) if len(ls) > 1 else ls[0]
    parts = []
    for l in lines_of(merged):
        l = l.simplify(tol, preserve_topology=False)
        q = []
        for a, b in l.coords:
            p = (qx(a), qy(b))
            if not q or q[-1] != p:
                q.append(p)
        if len(q) < 2:
            continue
        for i in range(0, len(q) - 1, 65534):
            parts.append(q[i:i + 65535])
    return parts


# ---------------------------------------------------------------- build
def build_layers():
    states = load("ne_50m_admin_1_states_provinces")
    us_polys = [g for p, g in states if p.get("adm0_a3") == "USA" and p.get("postal") not in NOT_CONUS]
    us = unary_union(us_polys).intersection(BBOX)

    countries = load("ne_50m_admin_0_countries")
    nb = unary_union([g for p, g in countries if p.get("adm0_a3") in NEIGHBOURS]).intersection(BBOX)
    # Grow neighbours into the US (but not into the sea) so independently simplified edges leave
    # no slivers: the US fill is drawn on top.
    all_land = unary_union([us, nb])
    nb_fill = nb.buffer(0.08).intersection(all_land.buffer(0)).simplify(FILL_TOL)

    lakes_src = load("ne_50m_lakes")
    lakes, great = [], []
    for p, g in lakes_src:
        if not g.intersects(BBOX):
            continue
        name = p.get("name") or ""
        if name in GREAT_LAKES:
            great.append(g)
            lakes.append(g)
        elif g.area > LAKE_MIN_AREA:
            lakes.append(g)
    lake_geom = unary_union(lakes).intersection(BBOX)

    coast = [g for _, g in load("ne_50m_coastline")]
    shores = [LineString(p.exterior.coords) for g in great for p in polys_of(g)]

    st_lines = [g for p, g in load("ne_50m_admin_1_states_provinces_lines") if p.get("adm0_a3") == "USA"]
    intl = [g for _, g in load("ne_50m_admin_0_boundary_lines_land")]

    return {
        K_US: (G_TRI, fill_parts(us.simplify(FILL_TOL))),
        K_NEIGHBOUR: (G_TRI, fill_parts(nb_fill)),
        K_LAKES: (G_TRI, fill_parts(lake_geom.simplify(FILL_TOL))),
        K_COAST: (G_LINE, line_parts(unary_union(coast + shores))),
        K_STATES: (G_LINE, line_parts(unary_union(st_lines).difference(unary_union(great).buffer(-0.02)))),
        K_INTL: (G_LINE, line_parts(unary_union(intl))),
    }


def encode(layers):
    out = bytearray(struct.pack("<4sHHfffI", MAGIC, VERSION, len(DRAW_ORDER), LON0, LAT0, Q, 0))
    for kind in DRAW_ORDER:
        geom, parts = layers[kind]
        body = bytearray()
        for pts in parts:
            assert 2 <= len(pts) <= 65535
            if geom == G_TRI:
                assert len(pts) % 3 == 0
            body += struct.pack("<H", len(pts))
            body += struct.pack(f"<{len(pts) * 2}h", *[v for p in pts for v in p])
        assert len(parts) <= 65535
        out += struct.pack("<BBHI", kind, geom, len(parts), len(body))
        out += body
    return bytes(out)


def decode(data):
    """Parse a PNWM file -> (header dict, [(kind, geom, [[(x, y), ...], ...]), ...])."""
    magic, ver, n, lon0, lat0, q, _ = struct.unpack_from("<4sHHfffI", data, 0)
    if magic != MAGIC:
        raise ValueError("bad magic")
    off = 24
    layers = []
    for _ in range(n):
        kind, geom, pc, size = struct.unpack_from("<BBHI", data, off)
        off += 8
        end = off + size
        parts = []
        for _ in range(pc):
            (cnt,) = struct.unpack_from("<H", data, off)
            off += 2
            xy = struct.unpack_from(f"<{cnt * 2}h", data, off)
            off += cnt * 4
            parts.append(list(zip(xy[0::2], xy[1::2])))
        if off != end:
            raise ValueError(f"layer {kind}: byte_size mismatch")
        layers.append((kind, geom, parts))
    if off != len(data):
        raise ValueError("trailing bytes")
    return {"version": ver, "lon0": lon0, "lat0": lat0, "q": q}, layers


NAMES = {K_US: "us land", K_NEIGHBOUR: "neighbour land", K_LAKES: "lakes",
         K_COAST: "coastline", K_STATES: "state borders", K_INTL: "intl borders"}


def preview(data, path, scale=12):
    from PIL import Image, ImageDraw
    hdr, layers = decode(data)
    w = int((LON_MAX - LON_MIN) * scale * 1.0)
    h = int((LAT_MAX - LAT_MIN) * scale * 1.25)
    img = Image.new("RGB", (w, h), (40, 70, 120))
    d = ImageDraw.Draw(img)

    def px(p):
        lon = hdr["lon0"] + p[0] * hdr["q"]
        lat = hdr["lat0"] + p[1] * hdr["q"]
        return ((lon - LON_MIN) / (LON_MAX - LON_MIN) * w, (LAT_MAX - lat) / (LAT_MAX - LAT_MIN) * h)

    fill = {K_US: (200, 190, 150), K_NEIGHBOUR: (150, 150, 140), K_LAKES: (60, 100, 160)}
    line = {K_COAST: ((20, 30, 60), 2), K_STATES: ((120, 100, 80), 1), K_INTL: ((200, 40, 40), 2)}
    for kind, geom, parts in layers:
        for pts in parts:
            if geom == G_TRI:
                for i in range(0, len(pts), 3):
                    d.polygon([px(p) for p in pts[i:i + 3]], fill=fill[kind])
            else:
                c, wd = line[kind]
                d.line([px(p) for p in pts], fill=c, width=wd)
    img.save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(REPO / "data" / "world" / "conus.bin"))
    ap.add_argument("--force", action="store_true", help="re-download Natural Earth data")
    ap.add_argument("--preview", help="also write a PNG preview (needs Pillow)")
    a = ap.parse_args(argv)

    fetch(a.force)
    layers = build_layers()
    data = encode(layers)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)

    for kind in DRAW_ORDER:
        geom, parts = layers[kind]
        npts = sum(len(p) for p in parts)
        extra = f" ({npts // 3} triangles)" if geom == G_TRI else ""
        print(f"layer {kind} {NAMES[kind]:15s} geom {geom}: {len(parts):5d} parts {npts:6d} points"
              f" {4 * npts + 2 * len(parts):7d} B{extra}")
    print(f"wrote {out} ({len(data)} bytes, {len(data) / 1024:.1f} KB)")
    if a.preview:
        preview(data, a.preview)
        print(f"preview {a.preview}")


if __name__ == "__main__":
    main()
