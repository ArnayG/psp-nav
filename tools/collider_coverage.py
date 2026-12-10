#!/usr/bin/env python3
"""Collider coverage for a built 3D zone: can the player walk into anything that is drawn as a building?

    tools/.venv/bin/python tools/collider_coverage.py --zone stanford [--json out.json] [--png out.png]

Two independent checks against what the game collides with (the chunk collider rings, walkability.py's
loader; parked cars aside, they are all world.c gather_rings uses):

1. Footprints. Every OSM building and building:part in the zone (the cached Overpass extract the build used, or --osm),
   sampled on a 2 m grid just inside its outline. A sample is "blocked" when it lies inside a collider
   ring whose top stands more than MIN_WALL_M above the terrain. A footprint is OK at >= 90 % blocked,
   PARTIAL at 30-90 %, NONE below. Each footprint also gets the share of its samples under a drawn
   building / landmark roof, so "NONE and drawn" (walk-through) is told apart from "NONE, not drawn"
   (the build skipped it: open structures, out of the zone, or a missing building).
2. Drawn mass. Every building / landmark triangle of the near view (lod 0+1) that faces up and stands
   more than MIN_ROOF_M above the terrain is rasterised at 1 m; cells no tall collider covers are
   grouped into 4-connected blobs. A blob over --min-area m2 is drawn roof the player can walk under or
   into. Arcades and porches are legitimately walkable (their piers are the colliders), so the list
   says how high the roof is and how much of it lies inside an OSM footprint; read it with that in mind.
3. Lids. Every collider over 500 m2 whose top is within a step of the highest ground just outside it: the
   player walks off that ground onto an invisible floor (the sunken stadium bowl).

The geometry comes from the published pack only (data/zones/<zone>/); nothing is rebuilt.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
import shapely
from PIL import Image, ImageDraw
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import pnfmt as F  # noqa: E402
import preview_zone as pz  # noqa: E402
import walkability as wk  # noqa: E402
from zone_common import Proj  # noqa: E402

MIN_WALL_M = 2.0      # a collider lower than this above the terrain is a prop / kerb, not a building wall
MIN_ROOF_M = 2.5      # drawn surfaces lower than this are walls' bases, steps, planters
OPEN_TYPES = {"roof", "canopy", "carport", "shelter", "pavilion", "bridge", "ruins", "construction",
              "no", "gazebo", "kiosk", "grandstand", "tent"}   # often drawn without walls on purpose


def osm_buildings(osm_path, proj):
    """-> [(osm 'w123'/'r123', tags, Polygon in zone coords)] for every building way / multipolygon."""
    d = json.load(open(osm_path))
    out = []
    for e in d["elements"]:
        tags = e.get("tags", {})
        if "building" not in tags and tags.get("building:part", "no") == "no":
            continue
        if e["type"] == "way" and "geometry" in e:
            members = [("outer", e["geometry"])]
        elif e["type"] == "relation":
            members = [(m.get("role") or "outer", m["geometry"]) for m in e.get("members", [])
                       if m.get("type") == "way" and m.get("role") in ("outer", "inner", "") and "geometry" in m]
        else:
            continue
        lines = {"outer": [], "inner": []}
        for role, g in members:
            if len(g) < 2:
                continue
            x, z = proj.fwd([p["lat"] for p in g], [p["lon"] for p in g])
            lines[role].append(list(zip(x, z)))
        if not lines["outer"]:
            continue
        if e["type"] == "way":
            if len(lines["outer"][0]) < 4:
                continue
            poly = Polygon(lines["outer"][0])
        else:   # multipolygon: outer rings minus the inner ones (courtyards, light wells)
            poly = unary_union(list(polygonize([LineString(l) for l in lines["outer"]])))
            holes = unary_union(list(polygonize([LineString(l) for l in lines["inner"]]))) if lines["inner"] else None
            if holes is not None and not holes.is_empty:
                poly = poly.difference(holes)
        if not poly.is_valid:
            poly = shapely.make_valid(poly).buffer(0)
        if poly.is_empty or poly.area < 4:
            continue
        out.append((f"{e['type'][0]}{e['id']}", tags, poly))
    return out


def passage_paths(osm_path, proj):
    """Mapped covered passages (zone_buildings.is_passage_way paths): the build cuts these out of the
    colliders on purpose, so a footprint they cross may be open inside."""
    from zone_buildings import is_passage_way, walk_path
    lines = []
    for e in json.load(open(osm_path))["elements"]:
        t = e.get("tags", {})
        if e["type"] != "way" or "geometry" not in e or len(e["geometry"]) < 2 or not walk_path(t) or not is_passage_way(t):
            continue
        x, z = proj.fwd([p["lat"] for p in e["geometry"]], [p["lon"] for p in e["geometry"]])
        lines.append(LineString(list(zip(x, z))))
    return shapely.STRtree(lines) if lines else None, lines


def interior_samples(poly, step=2.0, inset=0.6):
    inner = poly.buffer(-inset)
    if inner.is_empty:
        inner = poly
    x0, z0, x1, z1 = inner.bounds
    xs = np.arange(x0 + step / 2, x1, step)
    zs = np.arange(z0 + step / 2, z1, step)
    if len(xs) and len(zs):
        X, Z = np.meshgrid(xs, zs)
        pts = shapely.points(X.ravel(), Z.ravel())
        pts = pts[shapely.contains(inner, pts)]
    else:
        pts = np.array([], dtype=object)
    if len(pts) == 0:
        pts = np.array([inner.representative_point()])
    return pts


def analyze(zone_id, d=None, osm=None, min_area=8.0, png=None):
    d = d or wk.zone_dir(zone_id)
    zj, cols = wk.load_colliders(d)
    _, _, blobs = pz.load_zone(None, d)
    hf = wk.Height(d)
    proj = Proj(*zj["origin"])
    cs = zj["chunk_size"]
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    gx0, gz0 = cx0 * cs, cz0 * cs
    W, H = int((cx1 + 1 - cx0) * cs), int((cz1 + 1 - cz0) * cs)
    zone_poly = Polygon(list(zip(*proj.fwd([p[0] for p in zj["polygon"]], [p[1] for p in zj["polygon"]]))))

    # tall colliders -> shapely tree + 1 m raster
    tall = []
    for ring, top in cols:
        if len(ring) < 3:
            continue
        c = ring.mean(axis=0)
        g = hf.at(float(c[0]), float(c[1]))
        if top <= 0 or top - g > MIN_WALL_M:
            p = Polygon(ring)
            if not p.is_valid:
                p = shapely.make_valid(p).buffer(0)
            if not p.is_empty:
                tall.append((p, top - g if top > 0 else 99.0))
    geoms = [t[0] for t in tall]
    tree = shapely.STRtree(geoms)
    col_img = Image.new("1", (W, H), 0)
    dr = ImageDraw.Draw(col_img)
    for p in geoms:
        for part in getattr(p, "geoms", [p]):
            if part.geom_type == "Polygon":
                dr.polygon([(x - gx0, z - gz0) for x, z in part.exterior.coords], fill=1)
    col = np.array(col_img, bool)

    # drawn roofs (near view), 1 m raster, with the roof height above terrain per cell
    roof_img = Image.new("I", (W, H), 0)
    rd = ImageDraw.Draw(roof_img)
    for blob in blobs.values():
        _, _, subs, _ = pz.decode_np(blob, with_lod=True)
        for kind, P, _rgb, lod in subs:
            if kind not in (F.SUB_BUILDING, F.SUB_LANDMARK) or lod == 2:
                continue
            n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
            ln = np.linalg.norm(n, axis=1) + 1e-12
            up = np.abs(n[:, 1]) / ln > 0.3
            c = P.mean(axis=1)
            for i in np.nonzero(up)[0]:
                hgt = c[i, 1] - hf.at(c[i, 0], c[i, 2])
                if hgt < MIN_ROOF_M:
                    continue
                rd.polygon([(P[i, k, 0] - gx0, P[i, k, 2] - gz0) for k in range(3)], fill=int(min(hgt, 200) * 10))
    roof = np.array(roof_img, np.int32)
    drawn = roof > 0

    # 1. footprints
    rows = []
    ptree, plines = passage_paths(osm or default_osm(d, zone_id), proj)
    for oid, tags, poly in osm_buildings(osm or default_osm(d, zone_id), proj):
        if not zone_poly.contains(poly.representative_point()):
            continue
        pts = interior_samples(poly)
        hit = np.zeros(len(pts), bool)
        pi, gi = tree.query(pts, predicate="within")
        hit[np.unique(pi)] = True
        xy = shapely.get_coordinates(pts)
        ix = np.clip((xy[:, 0] - gx0).astype(int), 0, W - 1)
        iz = np.clip((xy[:, 1] - gz0).astype(int), 0, H - 1)
        drawn_f = float(drawn[iz, ix].mean())
        cov = float(hit.mean())
        status = "OK" if cov >= 0.9 else "PARTIAL" if cov >= 0.3 else "NONE"
        c = poly.centroid
        lat, lon = proj.inv(c.x, c.y)
        rows.append({"osm": oid, "name": tags.get("name", ""),
                     "building": tags.get("building") or "part:" + tags.get("building:part", ""),
                     "area_m2": round(poly.area, 1), "covered": round(cov, 3), "drawn": round(drawn_f, 3),
                     "passage": bool(ptree is not None and len(ptree.query(poly, predicate="intersects"))),
                     "status": status, "open_type": (tags.get("building") or tags.get("building:part", "")) in OPEN_TYPES,
                     "x": round(c.x, 1), "z": round(c.y, 1), "lat": round(float(lat), 6), "lon": round(float(lon), 6)})

    # 2. drawn mass with no collider
    fp_img = Image.new("1", (W, H), 0)
    fd = ImageDraw.Draw(fp_img)
    for oid, tags, poly in osm_buildings(osm or default_osm(d, zone_id), proj):
        for part in getattr(poly, "geoms", [poly]):
            if part.geom_type == "Polygon":
                fd.polygon([(x - gx0, z - gz0) for x, z in part.exterior.coords], fill=1)
    fp = np.array(fp_img, bool)
    loose = drawn & ~col
    labels, areas = wk.label_runs(loose)
    blobs_out = []
    big = np.nonzero(areas >= min_area)[0]
    if len(big):
        lab = labels.ravel()
        order = np.argsort(lab, kind="stable")
        sl = lab[order]
        starts = np.searchsorted(sl, big)
        ends = np.searchsorted(sl, big, side="right")
        for b, s, e in zip(big, starts, ends):
            idx = order[s:e]
            iz, ix = np.divmod(idx, W)
            hts = roof.ravel()[idx] / 10.0
            x, z = gx0 + ix.mean() + 0.5, gz0 + iz.mean() + 0.5
            if not zone_poly.contains(shapely.Point(x, z)):
                continue
            lat, lon = proj.inv(x, z)
            blobs_out.append({"area_m2": int(areas[b]), "x": round(float(x), 1), "z": round(float(z), 1),
                              "lat": round(float(lat), 6), "lon": round(float(lon), 6),
                              "roof_m_median": round(float(np.median(hts)), 1), "roof_m_max": round(float(hts.max()), 1),
                              "in_osm_footprint": round(float(fp.ravel()[idx].mean()), 2),
                              "bbox": [int(gx0 + ix.min()), int(gz0 + iz.min()), int(gx0 + ix.max() + 1), int(gz0 + iz.max() + 1)]})
    blobs_out.sort(key=lambda r: -r["area_m2"])

    lids = walkable_lids(cols, hf, proj)
    drawn_area = int(drawn.sum())
    uncovered = int((drawn & ~col).sum())
    summary = {
        "zone": zone_id, "colliders": len(cols), "tall_colliders": len(tall),
        "footprints": len(rows),
        "footprints_ok": sum(r["status"] == "OK" for r in rows),
        "footprints_partial": sum(r["status"] == "PARTIAL" for r in rows),
        "footprints_none": sum(r["status"] == "NONE" for r in rows),
        "walk_through_drawn": sum(r["status"] != "OK" and r["drawn"] >= 0.5 and not r["open_type"] for r in rows),
        "unexplained": len(unexplained(rows)),
        "not_drawn_no_collider": sum(r["status"] == "NONE" and r["drawn"] < 0.2 for r in rows),
        "drawn_roof_m2": drawn_area, "drawn_roof_without_collider_m2": uncovered,
        "drawn_roof_covered_pct": round(100.0 * (1 - uncovered / max(drawn_area, 1)), 1),
        "uncovered_blobs": len(blobs_out),
        "walkable_lids": len(lids),
    }
    if png:
        rgb = np.zeros((H, W, 3), np.uint8) + 255
        rgb[drawn] = (170, 170, 170)
        rgb[col] = (90, 140, 220)
        rgb[drawn & ~col] = (230, 30, 30)
        Image.fromarray(rgb).save(png)
    summary["lids"] = lids
    return summary, rows, blobs_out


LID_MIN_M2 = 500.0    # big colliders only: a small one whose top meets the uphill ground is a hillside roof


def walkable_lids(cols, hf, proj):
    """Big colliders whose top is within a step (0.35 m) of the highest ground just outside them, or below it:
    the player walks off that ground onto an invisible lid (the sunken Stanford Stadium bowl, 2026-12-09)."""
    out = []
    for ring, top in cols:
        if len(ring) < 3 or top == 0:
            continue
        p = Polygon(ring)
        if not p.is_valid or p.area < LID_MIN_M2:
            continue
        edge = p.buffer(0.8).exterior
        ground = max(hf.at(*edge.interpolate(s).coords[0]) for s in np.arange(0.0, edge.length, 2.0))
        if ground > top - 0.35:
            c = p.centroid
            lat, lon = proj.inv(c.x, c.y)
            out.append({"area_m2": round(p.area), "top_m": round(float(top), 2), "ground_m": round(float(ground), 2),
                        "x": round(c.x, 1), "z": round(c.y, 1), "lat": round(float(lat), 6), "lon": round(float(lon), 6)})
    return out


KNOWN_OPEN = {"r35820": "Main Quad relation: inner courts and arcades are walkable by design"}
MIN_PARTIAL = 0.6     # a footprint at least this blocked can't be walked into; the rest is passages / arcades / eaves
MIN_CHECK_M2 = 10.0   # the build drops sheds smaller than about this (build_zone: area < 6 after simplify)


def unexplained(rows):
    """Footprints whose missing collider no known build rule explains: NONE, or PARTIAL under MIN_PARTIAL, that are
    not open structures (roof / carport ...), tiny sheds, crossed by a mapped covered passage, or in KNOWN_OPEN."""
    return [r for r in rows
            if (r["status"] == "NONE" or (r["status"] == "PARTIAL" and r["covered"] < MIN_PARTIAL))
            and not r["open_type"] and r["area_m2"] >= MIN_CHECK_M2 and not r.get("passage") and r["osm"] not in KNOWN_OPEN]


def default_osm(d, zone_id):
    src = os.path.join(d, ".osm-source")
    if os.path.exists(src):
        p = json.load(open(src)).get("path", "")
        if os.path.exists(p):
            return p
    return os.path.join(HERE, "cache", f"osm_zone_{zone_id}.json")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--data", default=None, help="zone dir (default data/zones/<zone>)")
    ap.add_argument("--osm", default=None, help="Overpass JSON with building geometry (default: the build's source)")
    ap.add_argument("--min-area", type=float, default=8.0)
    ap.add_argument("--json", default=None)
    ap.add_argument("--png", default=None, help="1 px = 1 m map: grey drawn roof, blue collider, red drawn without collider")
    a = ap.parse_args(argv)
    summary, rows, blobs = analyze(a.zone, a.data, a.osm, a.min_area, a.png)
    print(json.dumps(summary, indent=1))
    un = unexplained(rows)
    print(f"\nunexplained (NONE, or PARTIAL < {MIN_PARTIAL:.0%}, no skip rule): {len(un)}")
    for r in un:
        print(f"  {r['osm']:>12} {r['status']:7} cov {r['covered']:.2f} drawn {r['drawn']:.2f} {r['area_m2']:8.0f} m2 "
              f"({r['lat']:.5f},{r['lon']:.5f}) {r['building']} {r['name']}")
    bad = [r for r in rows if r["status"] != "OK" and r["drawn"] >= 0.5 and not r["open_type"]]
    bad.sort(key=lambda r: -r["area_m2"])
    print(f"\nall drawn footprints under 90 % collider (P = crossed by a covered passage): {len(bad)}")
    for r in bad[:40]:
        print(f"  {r['osm']:>12} {r['status']:7}{' P' if r.get('passage') else '  '} cov {r['covered']:.2f} drawn {r['drawn']:.2f} "
              f"{r['area_m2']:8.0f} m2 ({r['lat']:.5f},{r['lon']:.5f}) {r['building']} {r['name']}")
    print(f"\nuncovered drawn-roof blobs >= {a.min_area:g} m2: {len(blobs)}")
    for b in blobs[:40]:
        print(f"  {b['area_m2']:6d} m2 at ({b['lat']:.5f},{b['lon']:.5f}) x{b['x']:.0f} z{b['z']:.0f} roof "
              f"{b['roof_m_median']}-{b['roof_m_max']} m, in OSM footprint {b['in_osm_footprint']:.0%}")
    print(f"\nwalkable lids (collider >= {LID_MIN_M2:g} m2 topped below the ground beside it): {len(summary['lids'])}")
    for b in summary["lids"]:
        print(f"  {b['area_m2']:6d} m2 at ({b['lat']:.5f},{b['lon']:.5f}) top {b['top_m']} m, ground beside {b['ground_m']} m")
    if a.json:
        json.dump({"summary": summary, "footprints": rows, "uncovered_blobs": blobs}, open(a.json, "w"), indent=1)
    return 1 if un or summary["lids"] else 0


if __name__ == "__main__":
    sys.exit(main())
