#!/usr/bin/env python3
"""OSM -> layered vector tiles (docs/FORMATS.md "Vector tile blob") packed into tiles.pak.

    tools/.venv/bin/python tools/build_tiles.py paloalto          # fetches OSM first if not cached

Writes data/regions/<id>/tiles.pak (pak kind 1, keys (z, x, y)) and data/regions/<id>/region.json.
Design notes live in docs/PIPELINE.md ("2D tiles").
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict

import mapbox_earcut as earcut
import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.ops import linemerge

import osm_common as oc
import pnfmt as F

EXTENT = F.VT_EXTENT
LINE_BUFFER = 64        # tile units of overlap for polylines (so strokes cross tile edges cleanly)
POLY_BUFFER = 4         # small overlap for triangles to hide rounding cracks between tiles
MAX_PART = 65535 // 3 * 3

# ------------------------------------------------------------------ classification tables
ROAD_CLS = {
    "motorway": 1, "trunk": 2, "primary": 3, "secondary": 4, "tertiary": 5,
    "primary_link": 3, "secondary_link": 4, "tertiary_link": 5,
    "residential": 6, "unclassified": 6, "living_street": 6, "road": 6,
    "service": 7,
    "footway": 8, "pedestrian": 8, "steps": 8,
    "path": 9, "track": 9, "bridleway": 9,
    "cycleway": 10,
    "motorway_link": 12, "trunk_link": 12,
}
RAIL_VALUES = {"rail", "light_rail", "narrow_gauge", "subway", "tram"}
# Draw order inside the road layer: minor first, major last (motorway on top), then rail (thin, drawn over roads).
ROAD_ORDER = [9, 8, 10, 7, 6, 12, 5, 4, 3, 2, 1, 11]

LANDUSE_TAGS = [  # (key, value-set, cls); first match wins
    ("leisure", {"golf_course"}, 12),
    ("leisure", {"pitch", "track", "stadium"}, 8),
    ("amenity", {"parking"}, 10),
    ("amenity", {"university", "college", "school", "kindergarten"}, 7),
    ("landuse", {"education"}, 7),
    ("amenity", {"grave_yard"}, 9), ("landuse", {"cemetery"}, 9),
    ("leisure", {"park", "garden", "nature_reserve", "playground", "dog_park", "common"}, 1),
    ("landuse", {"recreation_ground", "village_green"}, 1),
    ("landuse", {"forest"}, 3), ("natural", {"wood"}, 3),
    ("landuse", {"grass", "meadow", "greenfield"}, 2),
    ("natural", {"grassland", "heath", "scrub", "wetland"}, 2),
    ("landuse", {"farmland", "orchard", "vineyard", "farmyard", "allotments", "plant_nursery"}, 11),
    ("landuse", {"residential"}, 4),
    ("landuse", {"commercial", "retail"}, 5),
    ("landuse", {"industrial", "railway", "construction", "depot", "garages"}, 6),
]
# Draw order inside the landuse layer (big background classes first, small detail last).
LANDUSE_ORDER = [4, 5, 6, 11, 7, 9, 12, 3, 2, 1, 8, 10]

PLACE_CLS = {"city": 1, "town": 2, "village": 2, "suburb": 3, "neighbourhood": 3, "quarter": 3, "hamlet": 3}

# ------------------------------------------------------------------ per-zoom generalisation
# min areas are in screen px^2 at 256 px/tile at that data zoom; 1 px = 16 tile units.
ZOOM_RULES = {
    12: dict(roads={1, 2, 3, 4, 5, 11, 12}, rail_main_only=True, waterways={1, 2}, waterway_named_only=True,
             landuse={1, 2, 3, 4, 5, 6, 7, 9, 11, 12}, water_min=12, landuse_min=40, building_min=None,
             places={1, 2}, named_buildings=False, road_names={1, 2, 3, 4}),
    14: dict(roads={1, 2, 3, 4, 5, 6, 11, 12}, rail_main_only=True, waterways={1, 2}, waterway_named_only=False,
             landuse=set(range(1, 13)), water_min=4, landuse_min=6, building_min=8,
             places={1, 2, 3}, named_buildings=False, road_names={1, 2, 3, 4, 5, 6}),
    16: dict(roads=set(range(1, 13)), rail_main_only=False, waterways={1, 2}, waterway_named_only=False,
             landuse=set(range(1, 13)), water_min=0.5, landuse_min=0.5, building_min=0.25,
             places={1, 2, 3, 4}, named_buildings=True, road_names=set(range(1, 13))),
}


def simplify_tolerance(z, data_zooms, max_view_zoom):
    """~1 screen px (16 units at 256 px/tile) at the deepest view zoom this data zoom is shown at
    (data zooms are overzoomed up to the next data zoom, the last one up to max_view_zoom)."""
    higher = [d for d in data_zooms if d > z]
    top = (min(higher) - 1) if higher else max_view_zoom
    return 16.0 / (2 ** (top - z))


# ------------------------------------------------------------------ helpers
def safe_name(s, limit=255):
    if not s:
        return ""
    b = s.encode("utf-8")
    if len(b) <= limit:
        return s
    return b[:limit].decode("utf-8", "ignore")


def project_world(geom):
    """lon/lat -> normalised Web Mercator [0,1]^2 (y down)."""
    def f(c):
        lon, lat = c[:, 0], np.clip(c[:, 1], -85.05112878, 85.05112878)
        x = (lon + 180.0) / 360.0
        y = (1.0 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2.0
        return np.column_stack([x, y])
    return shapely.transform(geom, f)


def classify_landuse(tags):
    for k, vals, cls in LANDUSE_TAGS:
        if tags.get(k) in vals:
            if k == "amenity" and tags.get(k) == "parking" and tags.get("parking") in ("underground", "multi-storey", "rooftop"):
                return None
            return cls
    return None


def is_water_area(tags):
    return (tags.get("natural") == "water" or "water" in tags and tags.get("natural") != "wetland"
            or tags.get("landuse") in ("reservoir", "basin", "salt_pond")
            or tags.get("waterway") in ("riverbank", "dock")
            or tags.get("leisure") == "swimming_pool")


def polygons_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if g.geom_type in ("MultiPolygon", "GeometryCollection"):
        out = []
        for p in g.geoms:
            out.extend(polygons_of(p))
        return out
    return []


def lines_of(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if g.geom_type in ("MultiLineString", "GeometryCollection"):
        out = []
        for p in g.geoms:
            out.extend(lines_of(p))
        return out
    return []


def triangulate(poly, ox, oy, scale):
    """Polygon (global units) -> flat list of int (x, y) triangle vertices in tile units."""
    rings = [np.asarray(poly.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in poly.interiors]
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return []
    verts = np.concatenate(rings)
    verts = (verts - (ox, oy)) * scale
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    idx = earcut.triangulate_float64(verts, ends)
    if len(idx) == 0:
        return []
    q = np.rint(verts[idx]).astype(np.int32).reshape(-1, 3, 2)
    # drop triangles that collapsed when snapping to the integer grid
    a = (q[:, 1, 0] - q[:, 0, 0]) * (q[:, 2, 1] - q[:, 0, 1]) - (q[:, 2, 0] - q[:, 0, 0]) * (q[:, 1, 1] - q[:, 0, 1])
    q = q[a != 0]
    return [tuple(p) for p in q.reshape(-1, 2).tolist()]


def quantize_line(line, ox, oy, scale):
    c = np.rint((np.asarray(line.coords) - (ox, oy)) * scale).astype(np.int32)
    if len(c) < 2:
        return []
    keep = np.ones(len(c), bool)
    keep[1:] = np.any(c[1:] != c[:-1], axis=1)
    c = c[keep]
    if len(c) < 2:
        return []
    return [tuple(p) for p in c.tolist()]


def chunked(seq, n):
    return [seq[i:i + n] for i in range(0, len(seq), n)]


UNDER_ROOF_CLS = {8, 9, 10}     # footway/pedestrian/steps, path/track, cycleway
MIN_PATH_PIECE = 2e-5            # degrees (~2 m): drop slivers left over after cutting
WALL_INSET = 5e-6                # degrees (~0.5 m): paths on or hugging a wall are not "inside"


def cut_out_buildings(g, buildings, tree):
    """Remove the parts of a path line that run inside building footprints (arcades, passages).
    Returns the remaining (Multi)LineString, or None if nothing visible is left."""
    hits = tree.query(g, predicate="intersects")
    if len(hits) == 0:
        return g
    for i in hits:
        inner = buildings[i].buffer(-WALL_INSET, join_style="mitre")
        if inner.is_empty:
            continue
        g = g.difference(inner)
        if g.is_empty:
            return None
    parts = [ln for ln in lines_of(g) if ln.length >= MIN_PATH_PIECE]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else MultiLineString(parts)


# ------------------------------------------------------------------ feature extraction
class Feat:
    __slots__ = ("layer", "cls", "name", "geom", "minzoom", "area", "extra")

    def __init__(self, layer, cls, name, geom, area=0.0, extra=None):
        self.layer, self.cls, self.name, self.geom, self.area, self.extra = layer, cls, name, geom, area, extra or {}


def extract(osm: oc.OsmData, bbox):
    """Classify OSM features. Returns list[Feat] with geometry in normalised world coords, clipped to bbox."""
    frame_ll = box(*bbox)
    feats = []

    def clip(g):
        if g.within(frame_ll):
            return g
        return shapely.make_valid(g).intersection(frame_ll) if not g.is_valid else g.intersection(frame_ll)

    building_ll = []        # valid building footprints (lon/lat) for cutting walkways under roofs

    # areas
    for f in osm.areas:
        t = f.tags
        g = f.geom
        if "building" in t and t["building"] != "no":
            layer, cls = F.LAYER_BUILDING, 0
            if t.get("location") != "underground" and not t.get("layer", "0").startswith("-"):
                bg = g if g.is_valid else shapely.make_valid(g)
                building_ll.extend(polygons_of(bg))
        elif is_water_area(t):
            layer, cls = F.LAYER_WATER, 0
        else:
            c = classify_landuse(t)
            if c is None:
                continue
            layer, cls = F.LAYER_LANDUSE, c
        if not g.is_valid:
            g = shapely.make_valid(g)
        g = clip(g)
        if g.is_empty:
            continue
        pg = project_world(g)
        feats.append(Feat(layer, cls, "", pg, pg.area))
        if layer == F.LAYER_BUILDING and t.get("name"):
            rp = project_world(g.representative_point() if g.geom_type != "GeometryCollection"
                               else max(polygons_of(g), key=lambda p: p.area).representative_point())
            feats.append(Feat(F.LAYER_PLACE, 4, safe_name(t["name"]), rp, pg.area))

    # coastline -> sea/bay water
    sea = osm.coastline_water(bbox)
    if sea is not None and not sea.is_empty:
        pg = project_world(sea)
        feats.append(Feat(F.LAYER_WATER, 0, "", pg, pg.area))

    # Walkways under roofs (arcades, covered passages, corridors mapped as plain footways) lie inside
    # building footprints. Drawn on top of the building fill they hide it -- the Main Quad, whose
    # ~1.9 km of arcade footways sit inside its multipolygon, read as red outlines with no fill.
    # Cut minor paths out of buildings; roads and the parts outside footprints are kept.
    bld_tree = shapely.STRtree(building_ll) if building_ll else None

    # lines
    for f in osm.lines:
        t = f.tags
        hw, rw, ww = t.get("highway"), t.get("railway"), t.get("waterway")
        if hw in ROAD_CLS and t.get("area") != "yes" and t.get("indoor") not in ("yes", "corridor"):
            layer, cls = F.LAYER_ROAD, ROAD_CLS[hw]
            main = True
        elif rw in RAIL_VALUES:
            layer, cls = F.LAYER_ROAD, 11
            main = rw == "rail" and t.get("service") is None and t.get("usage") != "industrial"
        elif ww in ("river", "stream", "canal", "drain", "ditch"):
            layer, cls = F.LAYER_WATERWAY, 1 if ww == "river" else 2
            main = ww in ("river", "stream", "canal")
        else:
            continue
        g = clip(f.geom)
        if g.is_empty:
            continue
        if layer == F.LAYER_ROAD and cls in UNDER_ROOF_CLS and bld_tree is not None:
            g = cut_out_buildings(g, building_ll, bld_tree)
            if g is None:
                continue
        pg = project_world(g)
        feats.append(Feat(layer, cls, safe_name(t.get("name", "")), pg, extra={"main": main}))

    # place nodes
    for f in osm.nodes:
        c = PLACE_CLS.get(f.tags.get("place"))
        if c and f.tags.get("name") and frame_ll.contains(f.geom):
            feats.append(Feat(F.LAYER_PLACE, c, safe_name(f.tags["name"]), project_world(f.geom)))
    return feats


# ------------------------------------------------------------------ per-zoom build
def tile_range(bbox, z):
    x0, y0 = oc.lonlat_to_tile(bbox[0], bbox[3], z)
    x1, y1 = oc.lonlat_to_tile(bbox[2], bbox[1], z)
    return range(int(x0), int(x1) + 1), range(int(y0), int(y1) + 1)


def select_for_zoom(feats, z, tol):
    """Filter + simplify for one data zoom. Returns list of (layer, cls, name, geom_in_zoom_units)."""
    R = ZOOM_RULES[z]
    world = (2 ** z) * EXTENT          # global units at this zoom
    px2 = (16.0 / world) ** 2           # one 256-px-tile pixel^2 in normalised world units
    out = []
    for f in feats:
        L = f.layer
        if L == F.LAYER_ROAD:
            if f.cls not in R["roads"]:
                continue
            if f.cls == 11 and R["rail_main_only"] and not f.extra["main"]:
                continue
        elif L == F.LAYER_WATERWAY:
            if f.cls not in R["waterways"]:
                continue
            if not f.extra["main"] and z < 16:
                continue
            if R["waterway_named_only"] and not f.name:
                continue
        elif L == F.LAYER_WATER:
            if f.area < R["water_min"] * px2:
                continue
        elif L == F.LAYER_LANDUSE:
            if f.cls not in R["landuse"] or f.area < R["landuse_min"] * px2:
                continue
        elif L == F.LAYER_BUILDING:
            if R["building_min"] is None or f.area < R["building_min"] * px2:
                continue
        elif L == F.LAYER_PLACE:
            if f.cls not in R["places"]:
                continue
        g = shapely.affinity.scale(f.geom, world, world, origin=(0, 0))
        if L != F.LAYER_PLACE:
            g = g.simplify(tol, preserve_topology=L in (F.LAYER_WATER, F.LAYER_LANDUSE, F.LAYER_BUILDING))
            if g.is_empty:
                continue
        name = f.name
        if L == F.LAYER_ROAD and f.cls not in R["road_names"]:
            name = ""
        if L == F.LAYER_WATERWAY and z < 14:
            name = f.name
        out.append((L, f.cls, name, g, f.area))
    return out


def build_tile(z, x, y, items, tree):
    ox, oy = x * EXTENT, y * EXTENT
    lb = box(ox - LINE_BUFFER, oy - LINE_BUFFER, ox + EXTENT + LINE_BUFFER, oy + EXTENT + LINE_BUFFER)
    pb = box(ox - POLY_BUFFER, oy - POLY_BUFFER, ox + EXTENT + POLY_BUFFER, oy + EXTENT + POLY_BUFFER)
    tile_box = box(ox, oy, ox + EXTENT, oy + EXTENT)
    tris = defaultdict(list)             # (layer, cls) -> flat triangle vertex list
    lines = defaultdict(list)            # (layer, cls, name) -> list of LineStrings (global units)
    points = []                          # (cls, name, (x, y), sortkey)
    for i in tree.query(lb):
        L, cls, name, g, area = items[i]
        if L == F.LAYER_PLACE:
            # each label lives in exactly one tile (the one containing it) -> no duplicate labels
            px, py = g.x, g.y
            if ox <= px < ox + EXTENT and oy <= py < oy + EXTENT:
                points.append((cls, name, (int(round(px - ox)), int(round(py - oy))), -area))
            continue
        if L in (F.LAYER_ROAD, F.LAYER_WATERWAY):
            c = g.intersection(lb)
            lines[(L, cls, name)].extend(lines_of(c))
            continue
        if not g.intersects(pb):
            continue
        c = g if g.within(pb) else g.intersection(pb)
        if not c.is_valid:
            c = shapely.make_valid(c)
        for p in polygons_of(c):
            if p.area < 1.0:
                continue
            tris[(L, cls)].extend(triangulate(p, ox, oy, 1.0))

    layers = []

    def tri_layer(L, order):
        fs = []
        for cls in order:
            pts = tris.get((L, cls))
            if pts:
                fs.append((cls, "", chunked(pts, MAX_PART)))
        if fs:
            layers.append((L, F.GEOM_TRI, fs))

    def line_layer(L, order):
        fs = []
        for cls in order:
            for (LL, c, name), ls in sorted(lines.items(), key=lambda kv: kv[0][2]):
                if LL != L or c != cls or not ls:
                    continue
                merged = linemerge(MultiLineString(ls)) if len(ls) > 1 else ls[0]
                parts = []
                for ln in lines_of(merged):
                    q = quantize_line(ln, ox, oy, 1.0)
                    parts.extend(chunked(q, 65535) if len(q) > 1 else [])
                parts = [p for p in parts if len(p) >= 2]
                if parts:
                    fs.append((cls, name, parts))
        if fs:
            layers.append((L, F.GEOM_LINE, fs))

    tri_layer(F.LAYER_WATER, [0])
    tri_layer(F.LAYER_LANDUSE, LANDUSE_ORDER)
    line_layer(F.LAYER_WATERWAY, [1, 2])
    tri_layer(F.LAYER_BUILDING, [0])
    line_layer(F.LAYER_ROAD, ROAD_ORDER)
    if points:
        points.sort(key=lambda p: (p[0], p[3]))   # city before town before suburb ...; bigger first
        layers.append((F.LAYER_PLACE, F.GEOM_POINT, [(c, n, [[xy]]) for c, n, xy, _ in points]))
    return layers


def build_region(region_id, verbose=True, *, cfg=None, osm=None, out_dir=None):
    if cfg is None:
        cfg = oc.load_config()["regions"][region_id]
    bbox = tuple(cfg["bbox"])
    zooms = cfg["data_zooms"]
    t0 = time.time()
    if osm is None:
        osm = oc.load_osm(oc.fetch_region(region_id), bbox=bbox)
    oc.log(f"loaded OSM: {len(osm.nodes)} nodes, {len(osm.lines)} ways, {len(osm.areas)} areas "
           f"({time.time() - t0:.1f}s)")
    feats = extract(osm, bbox)
    oc.log(f"classified {len(feats)} features ({time.time() - t0:.1f}s)")

    blobs, stats = {}, {}
    for z in zooms:
        tol = simplify_tolerance(z, zooms, cfg["max_view_zoom"])
        items = select_for_zoom(feats, z, tol)
        tree = shapely.STRtree([it[3] for it in items])
        xs, ys = tile_range(bbox, z)
        n = size = 0
        biggest = 0
        for x in xs:
            for y in ys:
                blob = F.encode_tile(z, x, y, build_tile(z, x, y, items, tree))
                blobs[(z, x, y)] = blob
                n += 1
                size += len(blob)
                biggest = max(biggest, len(blob))
        stats[z] = dict(tiles=n, bytes=size, max_tile=biggest, features=len(items), tolerance=tol)
        oc.log(f"z{z}: {n} tiles, {size / 1024:.0f} KiB (max tile {biggest / 1024:.1f} KiB), "
               f"{len(items)} features, DP tol {tol:g} units ({time.time() - t0:.1f}s)")

    if out_dir is None:
        out_dir = oc.data_root(cfg.get("_private")) / "regions" / region_id   # private regions -> data/private/
    out_dir.mkdir(parents=True, exist_ok=True)
    pak = out_dir / "tiles.pak"
    F.write_pak(pak, F.PAK_KIND_TILES, blobs)
    region = {
        "id": region_id, "name": cfg["name"], "format": 1,
        "bbox": list(bbox), "data_zooms": zooms,
        "min_view_zoom": cfg["min_view_zoom"], "max_view_zoom": cfg["max_view_zoom"],
        "pak": "tiles.pak", "attribution": "© OpenStreetMap contributors",
    }
    with open(out_dir / "region.json", "w") as f:
        json.dump(region, f, indent=2, ensure_ascii=False)
        f.write("\n")
    oc.log(f"wrote {pak} ({pak.stat().st_size / 1e6:.2f} MB, {len(blobs)} tiles) in {time.time() - t0:.1f}s")
    return pak, stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("regions", nargs="*")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    cfg = oc.load_config()
    ids = list(cfg["regions"]) if a.all else a.regions
    if not ids:
        ap.error("name a region or pass --all")
    for rid in ids:
        _, stats = build_region(rid)
        print(f"{rid}:")
        tot = 0
        for z, s in stats.items():
            tot += s["bytes"]
            print(f"  z{z}: {s['tiles']:5d} tiles  {s['bytes'] / 1024:8.1f} KiB  max {s['max_tile'] / 1024:6.1f} KiB")
        print(f"  total blobs {tot / 1024:.1f} KiB")


if __name__ == "__main__":
    main()
