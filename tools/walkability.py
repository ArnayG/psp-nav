"""Walkability report for a built 3D zone: can you walk (and bike) everywhere you should?

    tools/.venv/bin/python tools/walkability.py --zone stanford [--png out.png] [--json out.json]

1. Rasterises the zone's colliders (what the game collides with: building rings, landmark parts,
   arcade piers, prop boxes; anything whose top is more than a step above the ground) at 1 m.
   Terrain never blocks: the physics has no slope limit (phys.c only slows you on slopes).
2. Flood-fills the free cells from the zone's default spawn (4-connected; cells touched by a
   collider count as blocked, which leaves about the player's 0.6 m radius of clearance).
3. Reports every free pocket over --min-area m2 (default 50) that the spawn can't reach. A pocket an
   OSM walkway runs into is a bug (a passage or courtyard entrance is missing); a pocket no path
   reaches is listed as an enclosed courtyard or light well (private / not mapped as accessible).
4. Reports every OSM footway/cycleway/path (zone_buildings.walk_path) that runs through a building
   collider: the path enters on one side and leaves on the other, but the collider has no passage
   cut. Paths that end inside a footprint are entrances, not crossings, and are ignored.

The same checks run in tools/tests/test_walkability.py so builds don't regress.
"""
import argparse
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np
import shapely
from PIL import Image, ImageDraw
from shapely.geometry import Point, Polygon

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import pnfmt as F  # noqa: E402

PHYS_STEP = 0.35          # src/world3d/phys.h
MIN_POCKET = 50.0         # m2
PATH_COLLIDER_MIN = 4.0   # m2: smaller colliders (piers, trunks, posts) are walked around, not crossings


# ------------------------------------------------------------------------------------- zone data
def zone_dir(zone_id):
    d = os.path.join(ROOT, "data", "zones", zone_id)
    if not os.path.exists(d):
        d = os.path.join(ROOT, "data", "private", "zones", zone_id)
    return d


def load_colliders(d):
    """-> (zone.json, [(ring ndarray (n,2), top_m)]) deduplicated across chunks."""
    zj = json.load(open(os.path.join(d, "zone.json")))
    kind, blobs = F.read_chunk_pak(os.path.join(d, zj["pak"]))
    seen, out = set(), []
    for blob in (blobs.values() if isinstance(blobs, dict) else blobs):
        if isinstance(blob, tuple):
            blob = blob[-1]
        _, _, nc, off = F._chunk_subs(blob)
        for _ in range(nc):
            n, top = struct.unpack_from("<Hh", blob, off)
            off += 4
            r = np.frombuffer(blob, "<f4", 2 * n, off).reshape(-1, 2).astype(np.float64)
            off += 8 * n
            key = (n, top, round(float(r[0, 0]), 2), round(float(r[0, 1]), 2), round(float(r[:, 0].sum()), 1))
            if key in seen:
                continue
            seen.add(key)
            out.append((r, top / 10.0))
    return zj, out


class Height:
    def __init__(self, d):
        data = open(os.path.join(d, "height.bin"), "rb").read()
        magic, ver, _, self.x0, self.z0, self.cell, self.nx, self.nz = struct.unpack_from("<4sHHfffII", data, 0)
        self.h = np.frombuffer(data, "<i2", self.nx * self.nz, 28).reshape(self.nz, self.nx) / 10.0

    def at(self, x, z):
        i = int(min(max(round((x - self.x0) / self.cell), 0), self.nx - 1))
        j = int(min(max(round((z - self.z0) / self.cell), 0), self.nz - 1))
        return float(self.h[j, i])


# ------------------------------------------------------------------------------------- labelling
def label_runs(free):
    """Connected components (4-connected) of a boolean grid via row runs + union-find.
    -> (labels int32 grid, -1 = blocked; areas per label)."""
    H, W = free.shape
    pad = np.zeros((H, W + 2), bool)
    pad[:, 1:-1] = free
    d = np.diff(pad.astype(np.int8), axis=1)
    rs, cs = np.nonzero(d == 1)
    re_, ce = np.nonzero(d == -1)
    # runs in row-major order: starts and ends pair up row by row
    row, start, end = rs, cs, ce                     # end exclusive
    n = len(row)
    parent = np.arange(n)
    if n:
        skey = row.astype(np.int64) * (W + 1) + start
        ekey = row.astype(np.int64) * (W + 1) + end
        # overlaps with runs in the next row: first run with end > s ... last run with start < e
        lo = np.searchsorted(ekey, (row + 1).astype(np.int64) * (W + 1) + start, side="right")
        hi = np.searchsorted(skey, (row + 1).astype(np.int64) * (W + 1) + end, side="left")
        cnt = np.maximum(hi - lo, 0)
        a = np.repeat(np.arange(n), cnt)
        b = (np.repeat(lo, cnt) + (np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt))).astype(np.int64)
        ok = row[b] == row[a] + 1
        a, b = a[ok], b[ok]
        while True:
            pa, pb = parent[a], parent[b]
            diff = pa != pb
            if not diff.any():
                break
            lo_, hi_ = np.minimum(pa, pb)[diff], np.maximum(pa, pb)[diff]
            np.minimum.at(parent, hi_, lo_)
            while True:
                p2 = parent[parent]
                if np.array_equal(p2, parent):
                    break
                parent = p2
    roots, lab = np.unique(parent, return_inverse=True)
    labels = np.full((H, W), -1, np.int32)
    lens = end - start
    for i in range(n):          # paint runs (vectorised per row would be faster; n is ~1e5)
        labels[row[i], start[i]:end[i]] = lab[i]
    areas = np.bincount(lab, weights=lens, minlength=len(roots))
    return labels, areas


# ------------------------------------------------------------------------------------- analysis
def analyze(zone_id, d=None, res=1.0, min_area=MIN_POCKET, paths=True, png=None):
    d = d or zone_dir(zone_id)
    zj, cols = load_colliders(d)
    hf = Height(d)
    cs = zj["chunk_size"]
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    x0, z0 = cx0 * cs, cz0 * cs
    W, H = int((cx1 + 1 - cx0) * cs / res), int((cz1 + 1 - cz0) * cs / res)
    img = Image.new("1", (W, H), 0)
    dr = ImageDraw.Draw(img)
    solid = []
    for r, top in cols:
        c = r.mean(axis=0)
        if top != 0 and top <= hf.at(c[0], c[1]) + PHYS_STEP:
            continue                                  # low enough to step onto
        pts = [((x - x0) / res, (z - z0) / res) for x, z in r]
        if len(pts) >= 3:
            dr.polygon(pts, fill=1, outline=1)
            solid.append((r, top))
    blocked = np.array(img, bool)
    labels, areas = label_runs(~blocked)
    sx, sz = zj["default_spawn"][:2]
    si, sj = int((sx - x0) / res), int((sz - z0) / res)
    spawn_lab = int(labels[sj, si])
    spawn_ok = spawn_lab >= 0
    reach = float(areas[spawn_lab]) * res * res if spawn_ok else 0.0
    # the outer region (touching the grid edge) is the "rest of the world"; the spawn must be in it
    edge = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    edge = set(int(e) for e in edge if e >= 0)
    rep = {"zone": zone_id, "res_m": res, "colliders": len(cols), "blocking": len(solid),
           "spawn": [sx, sz], "spawn_free": spawn_ok, "spawn_reaches_edge": spawn_lab in edge,
           "reachable_m2": round(reach), "pockets": [], "blocked_paths": []}

    big = np.nonzero(areas * res * res >= min_area)[0]
    big = [int(b) for b in big if b != spawn_lab]
    if big:
        lab_flat = labels.ravel()
        sel = np.isin(lab_flat, big)
        idx = np.nonzero(sel)[0]
        L = lab_flat[idx]
        order = np.argsort(L, kind="stable")
        idx, L = idx[order], L[order]
        cuts = np.searchsorted(L, big)
        ends = np.searchsorted(L, big, side="right")
        for b, a0, a1 in zip(big, cuts, ends):
            cells = idx[a0:a1]
            jj, ii = cells // W, cells % W
            cxm, czm = x0 + (ii.mean() + 0.5) * res, z0 + (jj.mean() + 0.5) * res
            rep["pockets"].append({"x": round(float(cxm), 1), "z": round(float(czm), 1),
                                   "area_m2": round(float(areas[b] * res * res)),
                                   "bbox": [round(float(x0 + ii.min() * res), 1), round(float(z0 + jj.min() * res), 1),
                                            round(float(x0 + (ii.max() + 1) * res), 1), round(float(z0 + (jj.max() + 1) * res), 1)],
                                   "_lab": b})
    pi = load_paths(zone_id, d, zj) if paths is True else paths
    rep["paths_checked"] = bool(pi is not None and pi is not False)
    if rep["paths_checked"]:
        _path_checks(rep, pi, solid, labels, x0, z0, res, W, H, spawn_lab)
    for p in rep["pockets"]:
        p.pop("_lab", None)
    rep["pockets"].sort(key=lambda p: -p["area_m2"])
    rep["path_pockets"] = [p for p in rep["pockets"] if p.get("paths")]
    rep["enclosed_courtyards"] = [p for p in rep["pockets"] if not p.get("paths")] if rep["paths_checked"] else []
    if png:
        _png(png, blocked, labels, spawn_lab, rep, x0, z0, res)
    return rep


def load_paths(zone_id, d=None, meta=None):
    """Read recorded build sources or a matching legacy cache without fetching anything."""
    from zone_common import load_zone_cfg, Proj
    import osm_common as oc
    import zone_osm
    from zone_buildings import PathIndex

    d = Path(d or zone_dir(zone_id))
    meta = meta if meta is not None else json.loads((d / "zone.json").read_text())
    record = d / zone_osm.SOURCE_RECORD
    try:
        cfg = load_zone_cfg(zone_id)
    except KeyError:
        cfg = {}
    bbox = cfg.get("bbox")
    if bbox is None and meta.get("polygon"):
        lats, lons = zip(*meta["polygon"])
        bbox = [min(lons), min(lats), max(lons), max(lats)]
    if record.is_file():
        source = json.loads(record.read_text(encoding="utf-8"))
        candidates = [Path(source["path"])]
        bbox = source["bbox"]
    elif meta.get("category") == "university":
        from build_universities_zones import overpass_cache_key
        region = d.parent.parent / "regions" / meta.get("region", zone_id) / "region.json"
        if not region.is_file():
            return None
        region_bbox = json.loads(region.read_text())["bbox"]
        roots = (Path(ROOT) / "build" / "university-cache" / "overpass", oc.CACHE / "overpass")
        candidates = [root / overpass_cache_key(zone_id, oc.overpass_query(region_bbox, campus=campus))
                      for campus in (True, False) for root in roots]
    elif cfg.get("osm_source") == "region":
        candidates = [Path(zone_osm.pbf_cache(zone_id))]
    elif cfg:
        profiles = oc.PRIVATE_DIR if cfg.get("_private") else oc.TOOLS
        candidates = [profiles / "places" / zone_id / "neighborhood.osm.pbf",
                      Path(zone_osm.json_cache(zone_id))]
    else:
        return None
    source = next((path for path in candidates if path.is_file()), None)
    origin = meta.get("origin", cfg.get("origin"))
    if source is None or origin is None:
        return None
    if source.suffix == ".json":
        ways, _, _ = zone_osm.parse_raw(json.loads(source.read_text()))
    else:
        ways, _, _, _ = zone_osm.from_osm(oc.load_osm(source, bbox=bbox), bbox)
    return PathIndex(ways, Proj(*origin).fwd)


def _path_checks(rep, pi, solid, labels, x0, z0, res, W, H, spawn_lab):
    polys = []
    for r, top in solid:
        p = Polygon(r)
        if not p.is_valid:
            p = p.buffer(0)
        if p.area >= PATH_COLLIDER_MIN:
            polys.append(p)
    tree = shapely.STRtree(polys)
    seen = set()
    for li, ls in enumerate(pi.lines):
        ends = [Point(ls.coords[0]), Point(ls.coords[-1])]
        for j in tree.query(ls):
            poly = polys[int(j)]
            inter = ls.intersection(poly)
            for comp in getattr(inter, "geoms", [inter]):
                if comp.geom_type != "LineString" or comp.length < 1.0:
                    continue
                c0, c1 = Point(comp.coords[0]), Point(comp.coords[-1])
                if any(c.distance(e) < 0.05 for c in (c0, c1) for e in ends):
                    continue                          # the path ends inside: an entrance
                m = comp.interpolate(0.5, normalized=True)
                key = (pi.ids[li] if hasattr(pi, "ids") else li, round(m.x), round(m.y))
                if key in seen:
                    continue
                seen.add(key)
                rep["blocked_paths"].append({"way": pi.ids[li] if hasattr(pi, "ids") else None,
                                             "highway": pi.tags[li].get("highway"),
                                             "x": round(m.x, 1), "z": round(m.y, 1), "len_m": round(comp.length, 1)})
    # which pockets a path runs into
    labs = {p["_lab"]: p for p in rep["pockets"]}
    if labs:
        for li, ls in enumerate(pi.lines):
            n = max(2, int(ls.length / 1.0))
            pts = np.array([ls.interpolate(f, normalized=True).coords[0] for f in np.linspace(0, 1, n)])
            ii = ((pts[:, 0] - x0) / res).astype(int)
            jj = ((pts[:, 1] - z0) / res).astype(int)
            ok = (ii >= 0) & (ii < W) & (jj >= 0) & (jj < H)
            for b in set(int(v) for v in labels[jj[ok], ii[ok]]) & set(labs):
                labs[b].setdefault("paths", []).append(pi.ids[li] if hasattr(pi, "ids") else li)


def _png(path, blocked, labels, spawn_lab, rep, x0, z0, res):
    rgb = np.full(blocked.shape + (3,), 235, np.uint8)
    rgb[labels == spawn_lab] = (205, 232, 200)
    rgb[blocked] = (90, 80, 70)
    other = (labels >= 0) & (labels != spawn_lab)
    rgb[other] = (240, 190, 120)
    im = Image.fromarray(rgb)
    dr = ImageDraw.Draw(im)
    for p in rep["pockets"]:
        x, z = (p["x"] - x0) / res, (p["z"] - z0) / res
        col = (220, 0, 0) if p.get("paths") else (200, 120, 0)
        dr.ellipse([x - 6, z - 6, x + 6, z + 6], outline=col, width=2)
    for b in rep["blocked_paths"]:
        x, z = (b["x"] - x0) / res, (b["z"] - z0) / res
        dr.rectangle([x - 4, z - 4, x + 4, z + 4], outline=(0, 0, 230), width=2)
    sx, sz = rep["spawn"]
    x, z = (sx - x0) / res, (sz - z0) / res
    dr.ellipse([x - 8, z - 8, x + 8, z + 8], fill=(0, 160, 0))
    im.save(path)


def summary(rep):
    lines = [f"walkability {rep['zone']}: spawn {'free' if rep['spawn_free'] else 'BLOCKED'}, "
             f"{'reaches the zone edge' if rep['spawn_reaches_edge'] else 'ENCLOSED'}, reachable {rep['reachable_m2']} m2, "
             f"{rep['blocking']} blocking colliders",
             f"  pockets >= {MIN_POCKET:.0f} m2 unreachable: {len(rep['pockets'])}"
             + (f" ({len(rep['path_pockets'])} with OSM paths into them, "
                f"{len(rep['enclosed_courtyards'])} enclosed courtyards)" if rep["paths_checked"] else "")]
    if rep["paths_checked"]:
        lines.append(f"  OSM paths crossing a collider without a passage: {len(rep['blocked_paths'])}")
    else:
        lines.append("  OSM paths unchecked (source unavailable or checks disabled)")
    for p in rep["path_pockets"][:40]:
        lines.append(f"    PATH POCKET ({p['x']}, {p['z']}) {p['area_m2']} m2 ways {p['paths'][:4]}")
    for b in rep["blocked_paths"][:60]:
        lines.append(f"    BLOCKED {b['highway']} way {b['way']} at ({b['x']}, {b['z']}) {b['len_m']} m")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--data", default=None, help="zone directory (default data/zones/<zone>)")
    ap.add_argument("--res", type=float, default=1.0)
    ap.add_argument("--png", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    rep = analyze(a.zone, a.data, a.res, png=a.png)
    print(summary(rep))
    if a.json:
        json.dump(rep, open(a.json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
