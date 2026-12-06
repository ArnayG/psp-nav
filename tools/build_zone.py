#!/usr/bin/env python3
"""Build a walkable low-poly 3D zone (FORMATS.md: zone.json, chunks.pak, height.bin).

    tools/.venv/bin/python tools/fetch_dem.py --zone stanford     # once (cached)
    tools/.venv/bin/python tools/build_zone.py --zone stanford

Inputs: tools/regions.yaml (zone origin/polygon/bbox/chunk_size/style), USGS 3DEP DEM (fetch_dem.py),
OpenStreetMap via Overpass (zone_osm.py) or, for private places (osm_source: region), the zone's 2D
region .osm.pbf clipped from a state extract. Outputs go to data/zones/<zone>/.

Every chunk gets LOD classes (FORMATS.md SubMesh.lod): lod 0 terrain + area paint + water, lod 1
near-only detail (buildings with facades, decals, props, trees, big landmarks), lod 2 far-only
stand-ins (buildings as plain boxes, landmark footprints, merged tree blobs; <= FAR_CAP tris).
"""
import argparse
import collections
import json
import math
import os
import sys
import time

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import linemerge, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pnfmt as F                                   # noqa: E402
import zone_osm                                     # noqa: E402
from fetch_dem import Dem                           # noqa: E402
import zone_detail                                  # noqa: E402
import zone_landmarks                               # noqa: E402
import zone_props                                   # noqa: E402
import zone_suburb                                  # noqa: E402
import zone_far                                     # noqa: E402
from zone_style import get_style                    # noqa: E402
from zone_buildings import collider_rings, detailed_building   # noqa: E402
from zone_common import ROOT, Mesh, Proj, load_zone_cfg, pack_abgr, shade, stable_rand   # noqa: E402
from zone_style import (DECAL_KEYS, NEUTRAL_ROOFS, NEUTRAL_WALLS, PAINT_PRIORITY, PAL, HOUSEY,   # noqa: E402
                        area_paint, building_height, landcover, line_paint, parse_len, water_kind)
from zone_terrain import Terrain                    # noqa: E402
from models import hoover, memchu, oval, quad, trees   # noqa: E402

TRI_TARGET_AVG = 3000
TRI_CAP = 6000            # hard cap on near triangles (lod 0 + lod 1) per chunk; styles may lower it
FAR_CAP = 700             # far stand-ins (lod 2) per chunk, not counting the coarse far ground
FAR_TERRAIN_M = 32.0      # far ground: terrain grid (m) and draped major paint
FAR_DROP = 0.25           # far ground sits this much lower, so it never pokes through a near neighbour
FAR_PAINT_KEYS = ("road", "road_minor", "parking", "water", "pitch", "track", "oval_lawn", "lakebed", "plaza",
                  "golf_fairway", "golf_green", "golf_rough", "bunker", "island", "dirt")
PAINT_LIFT = 0.15
WATER_KINDS = {"water", "pool", "water_edge"}
SKY_RGB = [140, 196, 242]
FOG_RGB = [206, 224, 240]
FOG_START, FOG_END = 120, 220

# Landmark OSM ids (looked up by name as a fallback, so OSM edits don't silently drop them)
HOOVER = {"id": 232805688, "name": "Hoover Tower"}
MEMCHU = {"id": 836474103, "name": "Memorial Church"}
MAINQUAD = {"id": 35820, "name": "Main Quad"}
MAIN_QUAD_EAVE_M = 10.5           # OSM says 5 levels (incl. basement/roof); the real quad is ~2-3 storeys


def log(*a):
    print(*a, flush=True)


class Zone:
    def __init__(self, zone_id):
        self.id = zone_id
        self.cfg = load_zone_cfg(zone_id)
        lat0, lon0 = self.cfg["origin"]
        self.proj = Proj(lat0, lon0)
        self.cs = float(self.cfg["chunk_size"])
        w, s, e, n = self.cfg["bbox"]
        x0, z1 = self.proj.fwd(s, w)
        x1, z0 = self.proj.fwd(n, e)
        self.bbox_xz = (float(x0), float(z0), float(x1), float(z1))
        self.chunk_range = (int(math.floor(x0 / self.cs)), int(math.floor(z0 / self.cs)),
                            int(math.floor(x1 / self.cs)), int(math.floor(z1 / self.cs)))
        # private zones (private/regions.yaml) build into data/private/zones/<id>
        self.out_dir = os.path.join(ROOT, "data", "private" if self.cfg.get("_private") else "", "zones", zone_id)
        self.dev = False
        dev = os.environ.get("PSPNAV_DEV_CHUNKS")
        if dev:
            # quick look-dev builds: only the chunks within N of the origin, written to tools/cache/dev_zones
            r = int(dev)
            c0, c1, c2, c3 = self.chunk_range
            self.chunk_range = (max(c0, -r), max(c1, -r), min(c2, r - 1), min(c3, r - 1))
            self.out_dir = os.path.join(HERE, "cache", "dev_zones", zone_id)
            self.dev = True

    def to_xz(self, geom):
        kx, kz, lon0, lat0 = self.proj.kx, self.proj.kz, self.proj.lon0, self.proj.lat0
        return shapely.transform(geom, lambda a: np.column_stack([(a[:, 0] - lon0) * kx, -(a[:, 1] - lat0) * kz]))

    def chunk_of(self, x, z):
        return int(math.floor(x / self.cs)), int(math.floor(z / self.cs))

    def chunk_box(self, cx, cz):
        return box(cx * self.cs, cz * self.cs, (cx + 1) * self.cs, (cz + 1) * self.cs)

    def chunks(self):
        cx0, cz0, cx1, cz1 = self.chunk_range
        for cz in range(cz0, cz1 + 1):
            for cx in range(cx0, cx1 + 1):
                yield cx, cz


class ChunkData:
    """Everything that ends up in one chunk, kept by budget tier so enforce_budget() can thin it:
    parts (terrain, landmarks: always kept), paint (draped ground + water, decals droppable),
    bld (building records, re-meshable at a lower facade level), trees (mapped), trees_proc
    (procedural groves / oak savanna), props ((P, C, prio): 0 = OSM-tagged, 1 = procedural)."""

    def __init__(self):
        self.parts = collections.defaultdict(list)
        self.paint = []
        self.bld = []
        self.trees = []
        self.trees_proc = []
        self.props = []
        self.colliders = []                           # (ring, top_m)
        self.tree_pts = []                            # (x, y, z, height, width, kind) for far blobs
        self.far_extra = []                           # [(P, C)] extra lod-2 props (hero props)

    def add(self, kind, P, C):
        if len(P):
            self.parts[kind].append((P, C))

    def items(self, kind, lod=None):
        if kind in (F.SUB_GROUND, F.SUB_WATER):
            return [(P, C) for k, P, C, l in self.paint if k == kind and (lod is None or l == lod)] + \
                (self.parts.get(kind, []) if lod in (None, 0) else [])
        if kind == F.SUB_BUILDING:
            return [(r["P"], r["C"]) for r in self.bld if len(r["P"])] + self.parts.get(kind, [])
        if kind == F.SUB_TREE:
            return self.trees + self.trees_proc
        if kind == F.SUB_PROP:
            return [(P, C) for P, C, _ in self.props]
        return self.parts.get(kind, [])

    def tri_count(self):
        return (sum(len(P) for v in self.parts.values() for P, _ in v) + sum(len(P) for _, P, _, _ in self.paint)
                + sum(len(r["P"]) for r in self.bld) + sum(len(P) for P, _ in self.trees + self.trees_proc)
                + sum(len(P) for P, _, _ in self.props))


def make_building(rec):
    """Mesh a building record at rec['level'] -> (P, C baked, walk_top per part)."""
    m, walks = Mesh(), []
    for p in rec["parts"]:
        bm, walk, _ = detailed_building(p, rec["base_y"], rec["top_y"], rec["st"], rec["roof_col"], rec["roof"],
                                        level=rec["level"], rooftop_box=rec["boxes"])
        m.extend(bm)
        walks.append(walk)
    P, C = m.bake()
    return P, C, walks


def enforce_budget(cd, cap, repaint):
    """Thin a chunk until it fits the hard triangle cap. Order: half the procedural props,
    procedural trees, ground decals, facade windows -> ribbons, remaining procedural props,
    facade ribbons -> plain, mapped trees, OSM furniture. Returns the steps taken."""
    steps = []
    over = lambda: cd.tri_count() > cap

    def halve(lst):
        return lst[::2] if len(lst) > 1 else []
    if over():
        proc = [p for p in cd.props if p[2] > 0]
        cd.props = [p for p in cd.props if p[2] == 0] + proc[::2]
        steps.append("props_half")
    while over() and cd.trees_proc:
        cd.trees_proc = halve(cd.trees_proc)
        steps.append("trees_proc")
    if over():
        cd.paint = repaint()
        steps.append("decals")
    for target in (1, None, 0):
        if not over():
            break
        if target is None:
            cd.props = [p for p in cd.props if p[2] == 0]
            steps.append("props_proc_all")
            continue
        for rec in sorted(cd.bld, key=lambda r: -len(r["P"])):
            if rec["level"] > target and not rec.get("fixed"):
                rec["level"] = target
                rec["P"], rec["C"], _ = make_building(rec)
                if not over():
                    break
        steps.append(f"facade_{target}")
    while over() and cd.trees:
        cd.trees = halve(cd.trees)
        steps.append("trees")
    while over() and cd.props:
        cd.props = halve(cd.props)
        steps.append("props")
    return steps


def skirts(TF, cx, cz, node_abgr, depth=2.0):
    """Vertical skirts hanging from the four edges of a coarse far-terrain chunk, so the seam to a
    finer (near) neighbour never shows a crack. -> (P, C)."""
    k = int(TF.cs // TF.mc)
    i0 = int(round((cx * TF.cs - TF.x0) / TF.mc)); j0 = int(round((cz * TF.cs - TF.z0) / TF.mc))
    P, C = [], []
    edges = [[(j0, i0 + t) for t in range(k + 1)], [(j0 + k, i0 + t) for t in range(k + 1)],
             [(j0 + t, i0) for t in range(k + 1)], [(j0 + t, i0 + k) for t in range(k + 1)]]
    for e in edges:
        for (ja, ia), (jb, ib) in zip(e[:-1], e[1:]):
            a = (TF.x0 + ia * TF.mc, TF.mh[ja, ia] - FAR_DROP, TF.z0 + ja * TF.mc)
            b = (TF.x0 + ib * TF.mc, TF.mh[jb, ib] - FAR_DROP, TF.z0 + jb * TF.mc)
            a2, b2 = (a[0], a[1] - depth, a[2]), (b[0], b[1] - depth, b[2])
            ca, cb_ = node_abgr[ja, ia], node_abgr[jb, ib]
            P += [[a, b, b2], [a, b2, a2]]
            C += [[ca, cb_, cb_], [ca, cb_, ca]]
    return np.asarray(P, float), np.asarray(C, np.uint32)


def building_ok(f, removed_ids, bbox_poly):
    """The OSM building filter used by the building pass (and the suburb planner)."""
    tg = f["tags"]
    if "building" not in tg or f["id"] in removed_ids:
        return False
    if tg.get("building") in ("no", "construction") or tg.get("location") == "underground" \
            or tg.get("layer", "0").startswith("-"):
        return False
    return f["xz"].intersects(bbox_poly)


def _pc(verts):
    """PNCK vertex list [(abgr, x, y, z), ...] -> (P (n,3,3), C (n,3))."""
    if not verts:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    a = np.asarray(verts, dtype=np.float64)
    return a[:, 1:].reshape(-1, 3, 3), a[:, 0].astype(np.uint32).reshape(-1, 3)


def _as_pc(obj):
    """Accept a Mesh, a (P, C) pair or a PNCK vertex list."""
    if obj is None:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    if isinstance(obj, Mesh):
        return obj.bake()
    if isinstance(obj, tuple) and len(obj) == 2 and hasattr(obj[0], "shape"):
        return obj
    return _pc(list(obj))


SUBURB_KIND = {("midwest", "broadleaf"): "midwest_oak", ("midwest", "oak"): "midwest_oak", ("midwest", "conifer"): "spruce",
               ("florida", "broadleaf"): "live_oak", ("florida", "oak"): "live_oak", ("florida", "conifer"): "slash_pine"}


def suburb_buildings(sub, S, T, Z, chunks, bfps, landmark_mesh, landmark_cols, churches, polys, report):
    """House models for every planned house (OSM footprints + procedural), plus the suburb props:
    mailboxes, cars, streetlights, stop signs, lanai cages, pond fountains, corn edges, steeples."""
    from models import house as H, suburb_props as SP, suburb_extra as SX, props as PR
    n = 0
    for h in sub.houses:
        if h.get("hero") is not None:
            # hero house (zone_hero / models/hero_house.py): built once by the planner, placed here
            res = h["hero_res"]
            ox, oz, hyaw = h["hero_origin"]
            fp = h["hero_fp"]
            ty = T.min_under(fp)
            near = res["near"].transformed(yaw_deg=hyaw, tx=ox, ty=ty, tz=oz)
            far = res["far"].transformed(yaw_deg=hyaw, tx=ox, ty=ty, tz=oz)
        elif h["poly"] is None:
            fp = zone_suburb._rect(h["cx"], h["cz"], h["w"], h["d"], h["yaw"])
            res = H.house(h["w"], h["d"], h["storeys"], h["roof"], wall=h["wall"], roof_col=h["roof_col"], trim=H.TRIM_WHITE,
                          window=H.WINDOW, door=h["door"], garage=h["garage"], style=S.house_style, seed=int(h["key"]) % 2 ** 31,
                          brick=h.get("brick"), porch=h.get("porch"), tile=h.get("tile", False), spec=h.get("spec"),
                          near_max=H.HOME_NEAR_MAX if h["home"] else H.budget(h["src"], S.house_style, h["storeys"],
                                                                              h.get("spec") is not None))
            ty = T.min_under(fp)
            near = res["near"].transformed(yaw_deg=h["yaw"], tx=h["cx"], ty=ty, tz=h["cz"])
            far = res["far"].transformed(yaw_deg=h["yaw"], tx=h["cx"], ty=ty, tz=h["cz"])
            h["garage_x"] = res.get("garage_door_x")
        else:
            fp = h.get("fp") or h["poly"].simplify(0.6, preserve_topology=True)
            c = fp.centroid
            loc = shapely.affinity.translate(fp, -c.x, -c.y)
            ty = T.min_under(fp)
            th = math.radians(h["yaw"])
            res = H.footprint_house(loc, h["storeys"] or 1, h["roof"], wall=h["wall"], roof_col=h["roof_col"], trim=H.TRIM_WHITE,
                                    window=H.WINDOW, door=h["door"], front=(math.sin(th), -math.cos(th)), brick=h.get("brick"),
                                    porch=bool(h.get("porch")), style=S.house_style, seed=int(h["key"]) % 2 ** 31,
                                    tile=h.get("tile", False),
                                    layout=h.get("layout"), spec=h.get("spec"),
                                    near_max=H.HOME_NEAR_MAX if h["home"] else H.budget("osm_poly", S.house_style, h["storeys"] or 1,
                                                                                        h.get("spec") is not None))
            near = res["near"].transformed(tx=c.x, ty=ty, tz=c.y)
            far = res["far"].transformed(tx=c.x, ty=ty, tz=c.y)
        P, C = near.bake()
        FP, FC = far.bake()
        ck = Z.chunk_of(fp.centroid.x, fp.centroid.y)
        if ck not in chunks:
            continue
        rec = {"parts": [fp], "base_y": ty, "top_y": ty + res["ridge"], "walks": [ty + res["walk_top"]], "level": 0,
               "fixed": True, "P": P, "C": C, "far": (FP, FC), "id": h["key"], "home": h["home"]}
        chunks[ck].bld.append(rec)
        if h.get("hero") is not None:      # one collider per block, each at its own roof height
            import zone_hero
            for bp, wt in res["blocks"]:
                colliders_for(chunks, Z, zone_hero._poly_world(h, bp), ty + wt, owner=ck)
        else:
            colliders_for(chunks, Z, fp, ty + res["walk_top"], owner=ck)
        bfps.append(fp)
        n += 1

    def put(x, z, pc, prio=1):
        ck = Z.chunk_of(x, z)
        if ck in chunks and len(pc[0]):
            chunks[ck].props.append((pc[0], pc[1], prio))
            return True
        return False
    import zone_hero
    rng = np.random.default_rng(777)
    cnt = collections.Counter()
    for kind, x, z, yaw, var, prio, scale in sub.props:
        y = float(T.y_at(x, z))
        r = np.random.default_rng(int(abs(x * 131 + z * 7919)) % 2 ** 32)
        if kind == "mailbox":
            pc = _pc(SP.mailbox(x, y, z, yaw, r, far=True,          # 7-tri version: thousands of these
                                style=scale if scale in SP.MAILBOX_STYLES else "classic"))
        elif kind == "stop_sign":
            pc = _pc(SP.stop_sign(x, y, z, yaw, r))
        elif kind == "street_sign":
            pc = _pc(SP.street_name_sign(x, y, z, yaw, r, on_stop_post=bool(var)))
        elif kind == "hydrant":
            pc = _pc(SP.fire_hydrant(x, y, z, yaw, r))
        elif kind == "car":
            # driveway cars (prio 1 from the plan) get the full model, parking-lot rows the 12-tri one
            pc = _pc(SP.parked_car(x, y, z, yaw, r, variant=("sedan", "suv", "pickup", "sedan", "suv")[var % 5],
                                   far=scale == "lot"))
        elif kind == "basketball_hoop":
            pc = _pc(SP.basketball_hoop(x, y, z, yaw, r))
        elif kind == "trash_bin":
            pc = _pc(SP.curbside_bins(x, y, z, yaw, r, far=True))
        elif kind == "streetlight":
            pc = SX.instance("streetlight", x, y, z, yaw, variant=var)
        elif kind in ("bush", "artwork"):
            pc = PR.instance(kind, x, y - (0.1 if kind == "bush" else 0), z, yaw, scale=scale or (1, 1, 1), variant=var)
        elif kind in zone_hero.HERO_KINDS:
            pc = _pc(zone_hero.prop_pc(kind, x, y, z, yaw, scale))
        else:
            continue
        if put(x, z, pc, prio):
            cnt[kind] += 1
    for cx, cz, w, d, yaw in sub.lanais:
        y = float(T.y_at(cx, cz))
        if put(cx, cz, SX.lanai(w, d, bronze=int(abs(cx * 7.0 + cz * 13.0)) % 3 == 0).transformed(yaw_deg=yaw, tx=cx, ty=y, tz=cz).bake()):
            cnt["lanai"] += 1
    from models import entry_props as EP
    for x, z, r_ in sub.fountains:
        if put(x, z, EP.pond_fountain(r_).transformed(tx=x, ty=float(T.y_at(x, z)) + 0.1, tz=z).bake()):
            cnt["pond_fountain"] += 1
    for x, z, yaw, wd in getattr(sub, "gates", []):          # gated-community gates and entry monuments
        if put(x, z, EP.gate(wd).transformed(yaw_deg=yaw, tx=x, ty=float(T.y_at(x, z)), tz=z).bake()):
            cnt["gate"] += 1
    for x, z, yaw in getattr(sub, "entries", []):
        if put(x, z, EP.entry_sign().transformed(yaw_deg=yaw, tx=x, ty=float(T.y_at(x, z)), tz=z).bake()):
            cnt["entry_sign"] += 1
    corn_lo, corn_hi = np.array([0.30, 0.45, 0.17]), np.array([0.50, 0.62, 0.26])
    for ring in sub.corn:
        L = ring.length
        pts = [ring.interpolate(s_) for s_ in np.arange(0, L, 9.0)] + [ring.interpolate(L)]
        for a, b in zip(pts[:-1], pts[1:]):
            ya, yb = float(T.y_at(a.x, a.y)) - 0.1, float(T.y_at(b.x, b.y)) - 0.1
            m = Mesh()
            dx, dz = b.x - a.x, b.y - a.y
            m.quad((a.x, ya, a.y), (b.x, yb, b.y), (b.x, yb + 2.5, b.y), (a.x, ya + 2.5, a.y),
                   np.array([corn_lo, corn_lo, corn_hi, corn_hi]), out=(dz, 0, -dx))
            if put((a.x + b.x) / 2, (a.y + b.y) / 2, m.bake()):
                cnt["corn_edge"] += 1
    # church steeples at the street end of the church footprint
    for f, g in churches:
        mrr = g.minimum_rotated_rectangle
        cc = list(mrr.exterior.coords)[:4]
        e1 = (cc[1][0] - cc[0][0], cc[1][1] - cc[0][1]); e2 = (cc[2][0] - cc[1][0], cc[2][1] - cc[1][1])
        L1, L2 = math.hypot(*e1), math.hypot(*e2)
        ax_ = e1 if L1 >= L2 else e2
        Lm = max(L1, L2)
        c = g.centroid
        ux, uz = ax_[0] / Lm, ax_[1] / Lm
        sx_, sz_ = c.x + ux * (Lm / 2 - 3.0), c.y + uz * (Lm / 2 - 3.0)
        if not g.contains(Point(sx_, sz_)):
            sx_, sz_ = c.x, c.y
        y = T.min_under(g)
        bw = min(6.0, max(3.5, min(L1, L2) * 0.3))
        hgt = building_height(f["tags"])[0]
        stp = SX.steeple(bw, hgt + 6.0, 10.0 + bw, brick=S.house_style == "midwest").transformed(
            yaw_deg=math.degrees(math.atan2(ux, -uz)), tx=sx_, ty=y, tz=sz_)
        landmark_mesh.extend(stp)
        cnt["steeple"] += 1
    # water towers (man_made=water_tower areas or nodes)
    for f in polys:
        if f["tags"].get("man_made") == "water_tower":
            c = f["xz"].centroid
            ht = parse_len(f["tags"].get("height")) or 38.0
            landmark_mesh.extend(SX.water_tower(ht).transformed(tx=c.x, ty=float(T.y_at(c.x, c.y)), tz=c.y))
            landmark_cols.append((Point(c.x, c.y).buffer(4.0, quad_segs=3), float(T.y_at(c.x, c.y)) + ht * 0.8))
            cnt["water_tower"] += 1
    report["suburb_objects"] = dict(cnt)
    log(f"suburb houses {n}, objects {dict(cnt)}")
    return n


def hero_props(Z, T, sub, chunks, report):
    """regions.yaml `hero_props: [{model: NAME, at: home_driveway, plates: {...}}]`: a hand-made model from
    tools/models/NAME.py (build_near(x, y, z, yaw_deg) -> lod 1, build_far(...) -> lod 2) centred on the
    home's driveway, nose (local -z) towards the house along the driveway axis. Missing modules are
    skipped with a warning so builds keep working."""
    import importlib
    specs = Z.cfg.get("hero_props") or []
    out = []
    for spec in specs:
        name = spec.get("model")
        try:
            mod = importlib.import_module(f"models.{name}")
        except ImportError as ex:
            log(f"WARNING: hero prop {name!r} skipped (tools/models/{name}.py not importable: {ex})")
            continue
        if spec.get("at") != "home_driveway" or sub is None or sub.home_driveway is None:
            log(f"WARNING: hero prop {name!r}: no home driveway in this zone; skipped")
            continue
        x, z, yaw = sub.home_driveway
        y = float(T.y_at(x, z)) + PAINT_LIFT          # stands on the driveway paint
        kw = {k: spec[k] for k in ("plates",) if k in spec}     # e.g. plate text from private/regions.yaml
        near = _as_pc(mod.build_near(x, y, z, yaw, **kw))
        far = _as_pc(mod.build_far(x, y, z, yaw)) if hasattr(mod, "build_far") else None
        ck = Z.chunk_of(x, z)
        if ck in chunks:
            chunks[ck].props.append((near[0], near[1], 0))       # never thinned by the budget
            if far is not None and len(far[0]):
                chunks[ck].far_extra.append(far)
            out.append({"model": name, "x": round(x, 2), "z": round(z, 2), "yaw": round(yaw, 1),
                        "near_tris": int(len(near[0])), "far_tris": int(len(far[0])) if far is not None else 0})
            log(f"hero prop {name}: at ({x:.1f}, {z:.1f}) yaw {yaw:.0f}, {len(near[0])} / {0 if far is None else len(far[0])} tris")
    report["hero_props"] = out


def find_feature(polys, spec):
    for f in polys:
        if f["id"] == spec["id"]:
            return f
    for f in polys:
        if f["tags"].get("name") == spec["name"]:
            return f
    return None


# ---------------------------------------------------------------------------------------- build
def colliders_for(chunks, Z, poly, top, owner=None):
    """Split poly into hole-free collider rings and add (ring, top_m) to every chunk it overlaps
    (and to `owner`, the chunk that holds the building's mesh)."""
    for p in zone_osm.iter_polygons(poly):
        for ring in collider_rings(p):
            rb = Polygon(ring)
            xs = [q[0] for q in ring]; zs = [q[1] for q in ring]
            for kx in range(Z.chunk_of(min(xs), 0)[0], Z.chunk_of(max(xs), 0)[0] + 1):
                for kz in range(Z.chunk_of(0, min(zs))[1], Z.chunk_of(0, max(zs))[1] + 1):
                    if (kx, kz) in chunks and ((kx, kz) == owner or rb.intersects(Z.chunk_box(kx, kz))):
                        chunks[(kx, kz)].colliders.append((ring, top_value(top)))


def top_value(top):
    """Roof height in metres for the collider; a real roof that rounds to 0 dm would read as
    'unknown', so nudge it to +-0.1 m."""
    t = round(float(top), 1)
    if t == 0.0:
        t = 0.1
    return t


def build(zone_id):
    t0 = time.time()
    Z = Zone(zone_id)
    os.makedirs(Z.out_dir, exist_ok=True)
    log(f"zone {zone_id}: chunks {Z.chunk_range} bbox_xz {[round(v, 1) for v in Z.bbox_xz]}")

    S = get_style(Z.cfg.get("style", "stanford"))
    PAL = S.pal
    zone_detail.set_hotspots(zone_detail.STANFORD_HOTSPOTS if S.campus else [])
    cap = int(Z.cfg.get("tri_cap", S.tri_cap))
    dem = Dem(zone_id)
    T = Terrain(dem, Z.proj, Z.chunk_range, Z.cs, Z.cfg.get("terrain_cell_m", 4), Z.cfg.get("terrain_mesh_m", 8))
    log(f"terrain: y_ref {T.y_ref:.2f} m, hf {T.nx}x{T.nz}, rel {T.hf.min():.1f}..{T.hf.max():.1f} m, style {S.name}, cap {cap}")

    if Z.cfg.get("osm_source", "overpass") == "region":
        # private place: clip the zone out of the 2D region's local pbf (never Overpass)
        import osm_common as oc
        ways, polys, osm_trees, nodes = zone_osm.load_pbf(zone_id, Z.cfg["bbox"], oc.fetch_region(Z.cfg["region"]))
    else:
        ways, polys, osm_trees = zone_osm.load(zone_id, Z.cfg["bbox"])
        nodes = zone_osm.load_nodes(zone_id, Z.cfg["bbox"])
    log(f"osm: {len(ways)} ways, {len(polys)} areas, {len(osm_trees)} trees, {len(nodes)} nodes")
    for f in polys:
        f["xz"] = Z.to_xz(f["geom"])
    bbox_poly = box(*Z.bbox_xz)
    grid_poly = box(Z.chunk_range[0] * Z.cs, Z.chunk_range[1] * Z.cs,
                    (Z.chunk_range[2] + 1) * Z.cs, (Z.chunk_range[3] + 1) * Z.cs)
    chunks = {c: ChunkData() for c in Z.chunks()}

    # ------------------------------------------------------------ landmarks (first: they remove OSM buildings)
    removed_ids, footprint_cut, paint_suppress = set(), [], set()
    landmark_mesh = Mesh()
    landmark_cols = []                 # (polygon, top_m)
    report = {"landmarks": {}}

    hv = find_feature(polys, HOOVER) if S.campus else None
    hoover_fp = None
    if hv is not None:
        fp = hoover_fp = hv["xz"]
        c = fp.centroid
        mrr = fp.minimum_rotated_rectangle.exterior.coords
        e = (mrr[1][0] - mrr[0][0], mrr[1][1] - mrr[0][1])
        yaw = math.degrees(math.atan2(e[0], -e[1])) % 90.0
        gy = T.min_under(fp)
        tower = hoover.build().transformed(yaw_deg=yaw, tx=c.x, ty=gy - 0.3, tz=c.y)
        landmark_mesh.extend(tower)
        removed_ids.add(hv["id"])
        # shaft collider: the 17 m square, top = the cornice ledge at the shaft top
        th = math.radians(yaw)
        cs_, sn_ = math.cos(th), math.sin(th)
        hs = hoover.SHAFT / 2
        shaft = Polygon([(c.x + x * cs_ - z * sn_, c.y + x * sn_ + z * cs_) for x, z in ((-hs, -hs), (hs, -hs), (hs, hs), (-hs, hs))])
        shaft_top = gy - 0.3 + hoover.SHAFT_TOP
        landmark_cols.append((shaft, shaft_top))
        # low sandstone base wings around the shaft, from the real footprint
        st = zone_detail.facade_style("campus", PAL["sandstone"], hv["id"], levels=2)
        base, base_walk, _ = detailed_building(fp.simplify(0.5), gy - 0.4, gy + 12.0, st, PAL["tile_roof"], roof="hip", level=2)
        landmark_mesh.extend(base)
        wings = fp.difference(shaft)
        if not wings.is_empty:
            landmark_cols.append((wings, base_walk))
        lat, lon = Z.proj.inv(c.x, c.y)
        report["landmarks"]["hoover_tower"] = {"x": round(c.x, 2), "z": round(c.y, 2), "yaw": round(yaw, 1),
                                               "lat": float(lat), "lon": float(lon), "tris": len(tower) + len(base),
                                               "top_y": round(gy - 0.3 + hoover.HEIGHT, 1), "shaft_top_m": round(shaft_top, 1)}

    mq = find_feature(polys, MAINQUAD) if S.campus else None
    quad_center = (0.0, 0.0)
    court = None
    mq_poly = None
    if mq is not None:
        mq_poly = shapely.geometry.polygon.orient(mq["xz"], 1.0)
        court = quad.courtyard_ring(mq_poly)
        if court is not None:
            quad_center = (court.centroid.x, court.centroid.y)

    mc = find_feature(polys, MEMCHU) if S.campus else None
    memchu_fp = None
    if mc is not None:
        memchu_fp = mc["xz"]
        cx_, cz_, yaw, L, W = memchu.fit_from_footprint(memchu_fp, quad_center)
        gy = T.min_under(memchu_fp)
        church = memchu.build(L, W).transformed(yaw_deg=yaw, tx=cx_, ty=gy - 0.3, tz=cz_)
        landmark_mesh.extend(church)
        footprint_cut.append(memchu_fp.buffer(0.5))
        landmark_cols.append((memchu_fp, gy - 0.3 + memchu.WALK_TOP))
        lat, lon = Z.proj.inv(cx_, cz_)
        report["landmarks"]["memorial_church"] = {"x": round(cx_, 2), "z": round(cz_, 2), "yaw": round(yaw, 1),
                                                  "L": round(L, 1), "W": round(W, 1), "lat": float(lat), "lon": float(lon),
                                                  "tris": len(church)}
    if court is not None:
        skip = memchu_fp.buffer(3.0) if memchu_fp is not None else None
        arc = quad.build(court, T.y_at, skip=skip)
        # the smaller Outer Quad courts get arcades too, and so does the Quad front on Memorial Court
        n_courts = 1
        for ring in mq_poly.interiors:
            cp = Polygon(ring)
            if 2000 < cp.area < court.area * 0.9:
                arc.extend(quad.build(cp, T.y_at, skip=skip))
                n_courts += 1
        qminz = mq_poly.bounds[1]
        front_ok = lambda mx, mz, nx, nz: nz < -0.75 and mz < qminz + 25 and abs(mx - quad_center[0]) < 120
        front = quad.build(Polygon(mq_poly.exterior), T.y_at, skip=skip, outward=True, edge_ok=front_ok)
        arc.extend(front)
        landmark_mesh.extend(arc)
        report["landmarks"]["main_quad"] = {"courtyard_area_m2": round(court.area), "arcade_tris": len(arc),
                                            "arcaded_courts": n_courts, "front_arcade_tris": len(front),
                                            "x": round(court.centroid.x, 2), "z": round(court.centroid.y, 2)}
    if mq_poly is not None:
        # the Quad buildings themselves: a landmark (split across chunks by triangle, never
        # downgraded by the chunk budget) with two tall storeys of windows on every wall
        g = mq["xz"]
        if memchu_fp is not None:
            g = g.difference(memchu_fp.buffer(0.5))
        g = g.simplify(0.5, preserve_topology=True)
        base_y = T.min_under(g) - 0.4
        st = zone_detail.facade_style("campus", PAL["sandstone"], mq["id"], levels=2)
        st.spacing, st.win_w, st.win_h = 4.6, 1.6, 2.1
        qminz = mq_poly.bounds[1]
        qcx = quad_center[0]

        def quad_edge_level(ri, a, b, qminz=qminz, qcx=qcx):
            """windows on the courts and the Memorial Court front, ribbons on the back/sides,
            plain walls in the small light wells (keeps the Quad under 6k triangles)"""
            if ri > 0:
                return 2 if math.hypot(b[0] - a[0], b[1] - a[1]) > 0 and abs(a[0] - qcx) < 400 and court_big(a) else 0
            mz = (a[1] + b[1]) / 2
            return 2 if mz < qminz + 25 and abs((a[0] + b[0]) / 2 - qcx) < 120 else 1
        big_courts = [Polygon(r).buffer(1.0) for r in mq_poly.interiors if Polygon(r).area > 2000]
        court_big = lambda a: any(c_.contains(Point(a[0], a[1])) for c_ in big_courts)
        n_q = 0
        for p in zone_osm.iter_polygons(g):
            if p.area < 6.0:
                continue
            qm, walk, _ = detailed_building(p, base_y, base_y + 0.4 + MAIN_QUAD_EAVE_M + 3.0, st, PAL["tile_roof"], roof="hip",
                                            level=2, edge_level=quad_edge_level)
            landmark_mesh.extend(qm)
            landmark_cols.append((p, walk))
            n_q += len(qm)
        removed_ids.add(mq["id"])
        report["landmarks"].setdefault("main_quad", {})["building_tris"] = n_q

    # new campus landmarks (tools/zone_landmarks.py)
    for lm in (zone_landmarks.build_extra_landmarks(polys, T, Z.proj) if S.campus else []):
        removed_ids |= set(lm["remove_ids"])
        landmark_mesh.extend(lm["mesh"])
        landmark_cols += list(lm["colliders"])
        report["landmarks"][lm["key"]] = lm["report"]
        if lm["key"] in ("the_claw", "tanner_fountain"):
            paint_suppress.add(lm["report"]["osm_id"])       # the model has its own water

    # ------------------------------------------------------------ terrain colours (landcover)
    NX, NZ = T.node_xz()
    lc = np.empty(NX.shape + (3,))
    lc[:] = PAL["ground"]
    if S.dry_hills:
        hills = np.clip((T.mh - 12.0) / 15.0, 0, 1)[..., None]       # golden dry grass higher up
        lc = lc * (1 - hills) + PAL["dry_grass"] * hills
    lcs = [(f["xz"].area, landcover(f["tags"]), f) for f in polys if landcover(f["tags"])]
    lcs.sort(key=lambda t: -t[0])
    flat_x, flat_z = NX.ravel(), NZ.ravel()
    lc_flat = lc.reshape(-1, 3)
    for _, key, f in lcs:
        g = f["xz"]
        minx, minz, maxx, maxz = g.bounds
        sel = np.nonzero((flat_x >= minx) & (flat_x <= maxx) & (flat_z >= minz) & (flat_z <= maxz))[0]
        if len(sel) == 0:
            continue
        inside = shapely.contains_xy(g, flat_x[sel], flat_z[sel])
        lc_flat[sel[inside]] = PAL[key]
    # mottled lawns / grass: two octaves of value noise baked into the node colours
    lc = lc * zone_detail.tint(NX, NZ, 0.075, seed=3)[..., None]
    if S.suburb:
        # lot-to-lot lawn colour: some yards greener and lusher, some drier and yellower
        hue = zone_detail.vnoise(NX, NZ, 29.0, seed=9)
        lc = np.clip(lc * (1.0 + 0.09 * hue[..., None] * np.array([0.9, 0.25, -0.7])), 0, 1)
    node_abgr = T.node_colors(lc)

    # ------------------------------------------------------------ suburb plan (houses, driveways, props ...)
    bbox_poly = box(*Z.bbox_xz)
    bld_feats = [f for f in polys if building_ok(f, removed_ids, bbox_poly)]
    sub = None
    if S.suburb:
        sub = zone_suburb.plan(Z, T, S, ways, polys, nodes, bld_feats, Z.cfg)
        log(f"suburb plan: {dict(sub.stats)}  ({time.time() - t0:.0f}s)")
        report["suburb"] = dict(sub.stats)
        report["poi"] = {k: v for k, v in sub.poi.items()}
        report["poi"]["lanai"] = [(round(a, 1), round(b, 1), round(y, 1)) for a, b, w_, d_, y in sub.lanais]
        if sub.pond_banks:
            # lush mown banks around retention ponds, baked into the terrain node colours
            banks = unary_union([g.buffer(7.0, quad_segs=2) for g in sub.pond_banks])
            fx, fz = NX.ravel(), NZ.ravel()
            minx, minz, maxx, maxz = banks.bounds
            sel = np.nonzero((fx >= minx) & (fx <= maxx) & (fz >= minz) & (fz <= maxz))[0]
            ins = sel[shapely.contains_xy(banks, fx[sel], fz[sel])]
            lcf = lc.reshape(-1, 3)
            lcf[ins] = lcf[ins] * 0.35 + PAL["pond_bank"] * 0.65
            node_abgr = T.node_colors(lc)

    # ------------------------------------------------------------ ground paint + water + decals
    paint = collections.defaultdict(list)
    if sub is not None:
        for k, gs in sub.paint.items():
            paint[k] += [g for g in gs if not g.is_empty]
    for wy in ways:
        lp = line_paint(wy["tags"])
        if lp is None:
            continue
        key, width = lp
        lat = [c[0] for c in wy["coords"]]; lon = [c[1] for c in wy["coords"]]
        x, z = Z.proj.fwd(lat, lon)
        if len(x) < 2:
            continue
        paint[key].append(LineString(np.column_stack([x, z])).buffer(width / 2, quad_segs=2))
    parking_polys = []
    for f in polys:
        if f["id"] in paint_suppress:
            continue
        k = area_paint(f["tags"])
        wk = water_kind(f["tags"])
        if wk:
            k = wk
        if k:
            paint[k].append(f["xz"])
        if k == "parking":
            parking_polys.append(f["xz"])
    # The Oval landmark: OSM lawn + red S, with procedural fallbacks
    if S.campus:
        has_oval = any(f["tags"].get("name") == "The Oval" for f in polys)
        has_s = any(f["tags"].get("landuse") == "flowerbed" and f["tags"].get("colour") == "red" for f in polys)
        ox, oz = Z.proj.fwd(*oval.OVAL_LATLON)
        if not has_oval:
            paint["oval_lawn"].append(oval.fallback_ellipse(float(ox), float(oz)))
        if not has_s:
            paint["flowers"].append(oval.s_shape(float(ox), float(oz)))
        report["landmarks"]["oval"] = {"osm_lawn": has_oval, "osm_s_bed": has_s}

    univ = [f["xz"] for f in polys if f["tags"].get("amenity") in ("university", "college")]
    univ_u = unary_union(univ) if univ else None
    if univ_u is not None:
        shapely.prepare(univ_u)

    def clean_union(geoms):
        geoms = [g if g.is_valid else g.buffer(0) for g in geoms]
        return unary_union(geoms).intersection(grid_poly)

    road_u = clean_union(paint["road"] + paint["road_minor"]) if (paint["road"] or paint["road_minor"]) else None
    yellow, white = zone_detail.centre_lines(ways, Z.proj, None if S.campus else S.centre_line_classes)
    paint["road_line"] += yellow
    paint["lane_line"] += white
    paint["crosswalk"] += zone_detail.crosswalks(ways, nodes, Z.proj, road_u)
    if S.curbs_everywhere:
        # suburbs: curbs along collectors and arterials (residential streets get sidewalks instead)
        major = clean_union(paint["road"]) if paint["road"] else None
        paint["curb"] += zone_detail.curbs(major, grid_poly)
    else:
        hot = unary_union([Point(hx, hz).buffer(r * 0.8) for _, hx, hz, r in zone_detail.HOTSPOTS])
        paint["curb"] += zone_detail.curbs(road_u, hot.intersection(univ_u) if univ_u is not None else hot)
    paint["stall_line"] += zone_detail.stall_lines(parking_polys, road_u)

    paint_trees = {}
    for key, geoms in paint.items():
        if not geoms:
            continue
        u = clean_union(geoms)
        u = u.simplify(0.2 if key not in DECAL_KEYS else 0.03)
        parts = [p for p in zone_osm.iter_polygons(u) if p.area > (0.2 if key not in DECAL_KEYS else 0.05)]
        if parts:
            paint_trees[key] = (parts, shapely.STRtree(parts))
    log(f"paint classes: {sorted(paint_trees)}  ({time.time() - t0:.0f}s)")
    PAINT_AMP = {"pond_bank": 0.08, "oval_lawn": 0.08, "pitch": 0.06, "lakebed": 0.10, "lawn_paint": 0.08, "dirt": 0.06, "path": 0.05,
                 "road": 0.035, "road_minor": 0.035, "parking": 0.04, "plaza": 0.06, "footway": 0.035,
                 "golf_fairway": 0.07, "golf_rough": 0.08, "golf_green": 0.04, "bunker": 0.05, "island": 0.08,
                 "mulch": 0.10, "driveway": 0.03, "pavers": 0.07, "sidewalk": 0.03, "apron": 0.08, "pool_deck": 0.03}

    order_all = [k for k in reversed(PAINT_PRIORITY + ["pool", "water", "water_edge"]) if k in paint_trees]
    order_all = sorted(order_all, key=lambda k: 0 if k in WATER_KINDS else 1)        # water on top of all

    PAINT_TRIS = collections.Counter()
    OVERLAY_KEYS = ("stall_line", "lane_line", "road_line", "crosswalk") + (("curb",) if S.suburb else ())

    def paint_chunk(cx, cz, with_decals=True):
        """Drape every paint class over chunk (cx, cz); higher priority classes cut lower ones out,
        so area paint never overlaps (no z-fighting). Thin line decals (centre lines, crosswalks,
        stall lines) are draped OVER the paint 6 cm higher instead of being cut in, which would
        shatter parking lots and roads into thousands of slivers; at the distance where 6 cm
        stops resolving on a 16-bit depth buffer they are sub-pixel anyway. -> [(kind, P, C)]."""
        cb = Z.chunk_box(cx, cz)
        taken, out = None, []

        def emit(key, g, lift, lod=0):
            P = T.drape(g, lift)
            if len(P):
                PAINT_TRIS[key] += len(P)
                base = np.broadcast_to(PAL[key][None, None, :] * shade(P)[:, None, None], (len(P), 3, 3))
                amp = PAINT_AMP.get(key, 0.0)
                if amp:
                    base = base * zone_detail.tint(P[..., 0], P[..., 2], amp, seed=5)[..., None]
                out.append((F.SUB_WATER if key in WATER_KINDS else F.SUB_GROUND, P, pack_abgr(base), lod))
        for key in order_all:
            if key in OVERLAY_KEYS or (not with_decals and key in DECAL_KEYS):
                continue
            parts, tree = paint_trees[key]
            idx = tree.query(cb, predicate="intersects")
            if len(idx) == 0:
                continue
            g = unary_union(shapely.intersection(np.asarray(parts, dtype=object)[idx], cb))
            if taken is not None:
                g = g.difference(taken)
            if g.is_empty:
                continue
            taken = g if taken is None else unary_union([taken, g])
            emit(key, g, PAINT_LIFT)
        if with_decals:
            for key in OVERLAY_KEYS:
                if key not in paint_trees:
                    continue
                parts, tree = paint_trees[key]
                idx = tree.query(cb, predicate="intersects")
                if len(idx):
                    g = unary_union(shapely.intersection(np.asarray(parts, dtype=object)[idx], cb))
                    if not g.is_empty:
                        emit(key, g, PAINT_LIFT + 0.06, lod=1)      # thin decals: near only
        return out

    for (cx, cz), cd in chunks.items():
        cd.paint = paint_chunk(cx, cz)
    log(f"paint draped: tris by class {dict(PAINT_TRIS.most_common())} ({time.time() - t0:.0f}s)")

    # surfaces where nothing may stand (props, procedural trees, bushes)
    hard_keys = [k for k in ("road", "road_minor", "parking", "track", "pitch", "oval_lawn", "water", "pool",
                             "footway", "path", "plaza", "flowers", "driveway", "pavers", "sidewalk", "pool_deck", "apron",
                             "golf_green", "bunker", "golf_tee") if k in paint_trees]
    hard_u = unary_union([unary_union(paint_trees[k][0]) for k in hard_keys])
    shapely.prepare(hard_u)
    road_free = unary_union([unary_union(paint_trees[k][0]) for k in ("road", "road_minor", "parking", "water", "pool", "track")
                             if k in paint_trees])
    shapely.prepare(road_free)

    # ------------------------------------------------------------ buildings
    cut_u = unary_union(footprint_cut) if footprint_cut else None
    nb, hsrc, BTRIS = 0, collections.Counter(), collections.Counter()
    bfps = []                                # footprints (for tree/prop exclusion)
    ctx = {}
    if not S.campus:
        for name, test in (("commercial", lambda t: t.get("landuse") in ("commercial", "retail") or t.get("shop")),
                           ("school", lambda t: t.get("amenity") in ("school", "college", "kindergarten")),
                           ("church", lambda t: t.get("amenity") == "place_of_worship")):
            gs = [f["xz"] for f in polys if test(f["tags"]) and "building" not in f["tags"]]
            ctx[name] = unary_union([g if g.is_valid else g.buffer(0) for g in gs]) if gs else None
            if ctx[name] is not None:
                shapely.prepare(ctx[name])
    churches = []
    for f in polys:
        tg = f["tags"]
        if "building" not in tg or f["id"] in removed_ids:
            continue
        if sub is not None and f["id"] in sub.osm_house_ids:
            continue
        if tg.get("building") in ("no", "construction") or tg.get("location") == "underground" \
                or tg.get("layer", "0").startswith("-"):
            continue
        g = f["xz"]
        if not g.intersects(bbox_poly):
            continue
        if cut_u is not None and g.intersects(cut_u):
            inter = g.intersection(cut_u).area
            if inter > 0.5 * g.area:
                continue
            g = g.difference(cut_u)
        g = g.simplify(0.9 if tg.get("building") in HOUSEY or (tg.get("building") == "yes" and g.area < 350) else 0.5, preserve_topology=True)
        if g.is_empty or g.area < 6.0:
            continue
        total_h, src = building_height(tg)
        hsrc[src] += 1
        btype = tg.get("building")
        c = g.centroid
        campus = btype in ("university", "college") or (
            univ_u is not None and btype not in HOUSEY and univ_u.contains(c))
        house = btype in HOUSEY or (btype == "yes" and not campus and g.area < 350 and src == "default")
        r = stable_rand(f["id"], 4)
        levels = parse_len(tg.get("building:levels"))
        levels = int(levels) if levels and 0 < levels < 40 else None
        thick = 2.0 * g.area / max(g.length, 1e-6)
        if campus:
            wall = PAL["stucco"] if r[0] < 0.3 else PAL["sandstone"]
            modern = (levels or 0) >= 4 or total_h > 16 or (thick > 28 and r[3] < 0.6)
            if tg.get("roof:shape") in ("flat",) or (modern and tg.get("roof:shape") is None):
                roof, roof_col = "flat", zone_detail.FLAT_ROOFS[int(r[1] * 4)]
            else:
                roof = "hip"
                roof_col = zone_detail.COPPER if r[1] < 0.035 else zone_detail.TILE_ROOFS[int(r[2] * 5)]
            st = zone_detail.facade_style("campus", wall, f["id"], levels)
        elif not S.campus and not (house and g.area < 600):
            # suburb non-house buildings: strip malls, schools, churches, offices, apartments
            inside = lambda k: ctx.get(k) is not None and ctx[k].contains(c)
            kind = ("church" if btype in ("church", "chapel", "cathedral") or tg.get("amenity") == "place_of_worship" or inside("church")
                    else "school" if btype in ("school", "kindergarten") or inside("school")
                    else "commercial" if btype in ("retail", "commercial", "supermarket", "office") or tg.get("shop") or inside("commercial")
                    else "other")
            pal_ = S.school_walls if kind in ("school", "church") else S.commercial_walls if kind == "commercial" else S.walls
            wall = pal_[int(r[0] * len(pal_))]
            if kind == "church" or (btype in ("apartments", "residential") and g.area < 2500):
                roof, roof_col = "hip", S.roofs[int(r[2] * len(S.roofs))]
            else:
                roof, roof_col = "flat", zone_detail.FLAT_ROOFS[int(r[1] * 4)]
            st = zone_detail.facade_style("other", wall, f["id"], levels)
            suburb_plain = kind == "other" and g.area < 900          # townhouses, sheds, outbuildings: plain
            if kind == "church" and g.area > 200:
                churches.append((f, g))
        else:
            wall = NEUTRAL_WALLS[int(r[0] * len(NEUTRAL_WALLS))]
            if house and btype not in ("garage", "garages", "carport", "shed") and g.area > 30:
                roof = "hip"
                roof_col = zone_detail.HOUSE_TILE[int(r[2] * 3)] if r[1] < 0.45 else NEUTRAL_ROOFS[int(r[1] * len(NEUTRAL_ROOFS))]
            else:
                roof, roof_col = "flat", NEUTRAL_ROOFS[int(r[1] * len(NEUTRAL_ROOFS))]
            st = zone_detail.facade_style("house" if house else "other", wall, f["id"], levels)
        if tg.get("roof:shape") == "flat":
            roof = "flat"
        roof_col = zone_detail.jitter(roof_col, f["id"] + 7, 0.04)
        base_y = T.min_under(g) - 0.4
        top_y = base_y + 0.4 + total_h
        cxk, czk = Z.chunk_of(c.x, c.y)
        if (cxk, czk) not in chunks:
            continue
        parts = [p for p in zone_osm.iter_polygons(g) if p.area >= 6.0]
        # facade detail level: individual windows on campus and where people walk, ribbons on
        # ordinary off-campus buildings, plain walls on garages/sheds
        dens = float(zone_detail.walk_density(np.array([c.x]), np.array([c.y]), np.array([campus]))[0])
        if btype in ("garage", "garages", "carport", "shed", "hut", "roof") or g.area < 25:
            level = 0
        elif not S.campus and locals().get("suburb_plain"):
            level = 0
        elif campus or dens > 0.5:
            level = 2
        else:
            level = 1
        rec = {"parts": parts, "base_y": base_y, "top_y": top_y, "st": st, "roof_col": roof_col, "roof": roof,
               "boxes": roof == "flat" and campus, "level": level, "id": f["id"]}
        P, C, walks = make_building(rec)
        rec["P"], rec["C"], rec["walks"] = P, C, walks
        BTRIS[("campus" if campus else "house" if house else "other", level)] += len(P)
        BTRIS[("n", "campus" if campus else "house" if house else "other")] += 1
        chunks[(cxk, czk)].bld.append(rec)
        nb += 1
        bfps.append(g)
        for p, wk in zip(parts, walks):
            colliders_for(chunks, Z, p, wk, owner=(cxk, czk))
    if sub is not None:
        nh = suburb_buildings(sub, S, T, Z, chunks, bfps, landmark_mesh, landmark_cols, churches, polys, report)
        BTRIS[("n", "suburb_house")] += nh
    hero_props(Z, T, sub, chunks, report)
    for poly, top in landmark_cols:
        colliders_for(chunks, Z, poly, top)
        bfps.append(poly)
    log(f"buildings: {nb}, heights from {dict(hsrc)}, tris by (kind, level) {dict(BTRIS)}  ({time.time() - t0:.0f}s)")
    bld_u = unary_union([b for b in bfps if b.is_valid] + ([memchu_fp] if memchu_fp is not None else []))
    shapely.prepare(bld_u)
    bld_near = bld_u.buffer(2.5)
    shapely.prepare(bld_near)

    def free(xs, zs, margin_bld=True):
        xs, zs = np.asarray(xs, float), np.asarray(zs, float)
        ok = ~shapely.contains_xy(hard_u, xs, zs)
        ok &= ~shapely.contains_xy(bld_near if margin_bld else bld_u, xs, zs)
        return ok

    campus_xy = (lambda xs, zs: shapely.contains_xy(univ_u, xs, zs)) if univ_u is not None else (lambda xs, zs: np.zeros(len(xs), bool))

    # ------------------------------------------------------------ trees
    tree_pts = []      # (kind, x, z, height, key, procedural)
    added_palms = n_oak = n_ct = 0
    def tree_kind(tags):
        lt, sp, ge = tags.get("leaf_type"), tags.get("species", ""), tags.get("genus", "")
        if lt == "palm" or ge in ("Phoenix", "Washingtonia", "Syagrus", "Trachycarpus") or sp.startswith(("Phoenix", "Washingtonia")):
            return "palm"
        if lt == "needleleaved" or ge in ("Pinus", "Cedrus", "Sequoia", "Cupressus"):
            return "conifer"
        if ge == "Quercus" or sp.startswith("Quercus"):
            return "oak"
        return "broadleaf"
    otx, otz = Z.proj.fwd([t["lat"] for t in osm_trees], [t["lon"] for t in osm_trees])
    for t_, x, z in zip(osm_trees, otx, otz):
        k = tree_kind(t_["tags"])
        r = stable_rand(t_["id"], 2)
        h = {"palm": 14.0, "conifer": 13.0, "broadleaf": 9.0, "oak": 9.0}[k] * (0.8 + 0.4 * r[0])
        hh = parse_len(t_["tags"].get("height"))
        if hh and 2 < hh < 60:
            h = hh
        tree_pts.append((k, float(x), float(z), h, t_["id"], False))
    if S.campus:
        # Palm Drive palms to fill any gaps in the mapped avenue
        pd_lines = []
        for wy in ways:
            if wy["tags"].get("name") == "Palm Drive" and wy["tags"].get("highway") in ("secondary", "tertiary", "unclassified"):
                x, z = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
                pd_lines.append(LineString(np.column_stack([x, z])))
        if pd_lines:
            merged = linemerge(pd_lines)
            lines = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
            ex = np.array([(p[1], p[2]) for p in tree_pts]) if tree_pts else np.zeros((0, 2))
            for ln in lines:
                if ln.length < 30:
                    continue
                for i, (x, z) in enumerate(oval.palm_drive_palms(ln, ex)):
                    if box(*Z.bbox_xz).contains(Point(x, z)):
                        tree_pts.append(("palm", x, z, 13.0 + 2.0 * stable_rand(int(x * 1000 + z), 1)[0], int(abs(x * 7919 + z * 104729)), False))
                        added_palms += 1
    # tree rows + woods
    for wy in ways:
        if wy["tags"].get("natural") == "tree_row":
            x, z = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
            ln = LineString(np.column_stack([x, z]))
            for s in np.arange(4.0, ln.length, 8.0):
                p = ln.interpolate(s)
                tree_pts.append(("broadleaf", p.x, p.y, 8.0 + 3 * stable_rand(wy["id"] + int(s), 1)[0], wy["id"] * 1000 + int(s), False))
    n_wood = 0
    WOOD_SP = 15.0 if S.campus else (19.0 if S.house_style == "midwest" else 28.0)
    wet_ok = S.house_style == "florida"
    for f in polys:
        tg_ = f["tags"]
        is_wood = tg_.get("natural") == "wood" or tg_.get("landuse") == "forest"
        is_swamp = wet_ok and tg_.get("natural") == "wetland" and tg_.get("wetland") in (None, "swamp", "mangrove", "bog")
        if not (is_wood or is_swamp):
            continue
        g = f["xz"].intersection(bbox_poly)
        if g.is_empty:
            continue
        minx, minz, maxx, maxz = g.bounds
        gx, gz = np.meshgrid(np.arange(minx, maxx, WOOD_SP), np.arange(minz, maxz, WOOD_SP))
        rr = np.random.default_rng(f["id"] % 2 ** 32)
        gx = gx.ravel() + rr.uniform(-5, 5, gx.size); gz = gz.ravel() + rr.uniform(-5, 5, gz.size)
        ins = shapely.contains_xy(g, gx, gz)
        for i, (x, z) in enumerate(zip(gx[ins], gz[ins])):
            if S.wood_mix:
                k = zone_suburb._pick(S.wood_mix, rr.random())
                tree_pts.append((k, float(x), float(z), (9.0 if k != "slash_pine" else 15.0) + 6.0 * rr.random(), f["id"] * 10000 + i, True))
                n_wood += 1
                continue
            hill = float(np.clip((T.y_at(x, z) - 12.0) / 15.0, 0, 1))
            k = "conifer" if rr.random() < 0.12 else ("oak" if rr.random() < 0.3 + 0.6 * hill else "broadleaf")
            tree_pts.append((k, float(x), float(z), 8.0 + 5.0 * rr.random(), f["id"] * 10000 + i, True))
            n_wood += 1
    if S.campus:
        # oak savanna: dark oak clumps scattered over the golden foothills (value-noise clumps)
        OAK_SP = 9.0
        gx, gz = np.meshgrid(np.arange(Z.bbox_xz[0], Z.bbox_xz[2], OAK_SP), np.arange(Z.bbox_xz[1], Z.bbox_xz[3], OAK_SP))
        gx, gz = gx.ravel(), gz.ravel()
        rr = np.random.default_rng(1234)
        gx = gx + rr.uniform(-3.5, 3.5, gx.size); gz = gz + rr.uniform(-3.5, 3.5, gz.size)
        hillv = np.clip((T.y_at(gx, gz) - 12.0) / 15.0, 0, 1)
        clump = zone_detail.vnoise(gx, gz, 55.0, seed=11) + 0.35 * zone_detail.vnoise(gx, gz, 17.0, seed=12)
        sel = (hillv > 0.5) & (clump > 0.55) & ~campus_xy(gx, gz)
        sel[sel] &= free(gx[sel], gz[sel])
        n_oak = 0
        for i, (x, z) in enumerate(zip(gx[sel], gz[sel])):
            tree_pts.append(("oak", float(x), float(z), 6.5 + 4.0 * rr.random(), 77000000 + i, True))
            n_oak += 1
        # extra campus trees: sparse groves on open campus ground (away from paths, buildings, the Oval)
        CT_SP = 13.0
        gx, gz = np.meshgrid(np.arange(Z.bbox_xz[0], Z.bbox_xz[2], CT_SP), np.arange(Z.bbox_xz[1], Z.bbox_xz[3], CT_SP))
        gx, gz = gx.ravel() + rr.uniform(-4, 4, gx.size), gz.ravel() + rr.uniform(-4, 4, gx.size)
        grove = zone_detail.vnoise(gx, gz, 40.0, seed=21)
        sel = campus_xy(gx, gz) & (grove > 0.25)
        if court is not None:
            sel &= ~shapely.contains_xy(court.buffer(-3), gx, gz)
        sel[sel] &= free(gx[sel], gz[sel])
        if len(tree_pts):
            ex = shapely.STRtree(shapely.points([(p[1], p[2]) for p in tree_pts]))
            near = ex.query(shapely.points(np.column_stack([gx[sel], gz[sel]])), predicate="dwithin", distance=6.0)
            bad = np.zeros(sel.sum(), bool)
            bad[near[0]] = True
            idx = np.nonzero(sel)[0]
            sel[idx[bad]] = False
        n_ct = 0
        for i, (x, z) in enumerate(zip(gx[sel], gz[sel])):
            k = "oak" if rr.random() < 0.45 else ("conifer" if rr.random() < 0.1 else "broadleaf")
            tree_pts.append((k, float(x), float(z), 7.5 + 5.0 * rr.random(), 78000000 + i, True))
            n_ct += 1
    # suburb yard, street and roundabout trees (clear of houses, driveways, pools, roads)
    if sub is not None and sub.trees:
        sx_ = np.array([t[1] for t in sub.trees]); sz_ = np.array([t[2] for t in sub.trees])
        ok_ = free(sx_, sz_, margin_bld=False) & ~shapely.contains_xy(bld_u.buffer(2.0), sx_, sz_)
        for (k, x, z, h, wsc, key), ok1 in zip(sub.trees, ok_):
            if ok1:
                tree_pts.append((k, float(x), float(z), h, key, True))
    # drop trees that stand inside buildings
    pts = shapely.points([(p[1], p[2]) for p in tree_pts])
    inside = shapely.contains_xy(bld_u, [p[1] for p in tree_pts], [p[2] for p in tree_pts])
    nt = collections.Counter()
    WIDTH = collections.defaultdict(lambda: 1.2, {**getattr(trees, "WIDTH_SCALE", {}),       # new kinds
                                                  "broadleaf": 1.25, "conifer": 1.0, "palm": 1.0, "oak": 1.55})
    for (k, x, z, h, key, procedural), bad in zip(tree_pts, inside):
        if bad:
            continue
        ck = Z.chunk_of(x, z)
        if ck not in chunks:
            continue
        y = float(T.y_at(x, z)) - 0.2
        if S.suburb:
            # suburbs use their own species instead of the campus templates
            k = SUBURB_KIND.get((S.house_style, k), k)
        P, C = trees.instance(k, x, y, z, h, WIDTH[k], key)
        (chunks[ck].trees_proc if procedural else chunks[ck].trees).append((P, C))
        chunks[ck].tree_pts.append((x, y, z, h, WIDTH[k], k))
        nt[k] += 1
    log(f"trees: {dict(nt)} (wood {n_wood}, oak savanna {n_oak}, campus groves {n_ct}, Palm Drive palms {added_palms})  ({time.time() - t0:.0f}s)")

    # ------------------------------------------------------------ street furniture, bikes, hedges, bushes
    nprops = zone_props.place_all(chunks, Z, T, ways, polys, nodes, free, campus_xy, hard_u, road_free, bld_u,
                                  [f for f in polys if "building" in f["tags"] and f["id"] not in removed_ids
                                   and not (sub is not None and f["id"] in sub.osm_house_ids)], univ_u)
    log(f"props: {dict(nprops)}  ({time.time() - t0:.0f}s)")

    # ------------------------------------------------------------ landmark triangles -> chunks by centroid
    P, C = landmark_mesh.bake()
    cen = P.mean(axis=1)
    kx = np.floor(cen[:, 0] / Z.cs).astype(int)
    kz = np.floor(cen[:, 2] / Z.cs).astype(int)
    for ck in set(zip(kx.tolist(), kz.tolist())):
        sel = (kx == ck[0]) & (kz == ck[1])
        if ck in chunks:
            chunks[ck].add(F.SUB_LANDMARK, P[sel], C[sel])
    report["landmark_tris"] = int(len(P))

    # ------------------------------------------------------------ terrain + budget + encode
    blobs, counts, steps = {}, {}, collections.Counter()
    far_counts, far_steps, ground_far_counts = {}, collections.Counter(), {}
    # coarse far ground (lod 2): 32 m terrain grid with edge skirts + major paint only; the full
    # terrain and paint become lod 1 (near)
    TF = Terrain(dem, Z.proj, Z.chunk_range, Z.cs, Z.cfg.get("terrain_cell_m", 4), FAR_TERRAIN_M)
    kf = int(FAR_TERRAIN_M // T.mc)
    node_abgr_far = TF.node_colors(lc[::kf, ::kf][:TF.mnz, :TF.mnx])
    far_paint = {}
    for key in FAR_PAINT_KEYS:
        if key in paint_trees:
            u = unary_union(paint_trees[key][0]).simplify(1.0)
            parts = [p for p in zone_osm.iter_polygons(u) if p.area > 25.0]
            if parts:
                far_paint[key] = (parts, shapely.STRtree(parts))
    far_order = [k for k in order_all if k in far_paint]

    def ground_far(cx, cz):
        V, Cv = TF.chunk_mesh(cx, cz, node_abgr_far)
        P = V.reshape(-1, 3, 3).copy()
        C = Cv.reshape(-1, 3)
        P[..., 1] -= FAR_DROP
        sk = skirts(TF, cx, cz, node_abgr_far)
        out = [(F.SUB_TERRAIN, np.concatenate([P, sk[0]]), np.concatenate([C, sk[1]]))]
        cb = Z.chunk_box(cx, cz)
        taken = None
        for key in far_order:
            parts, tree = far_paint[key]
            idx = tree.query(cb, predicate="intersects")
            if len(idx) == 0:
                continue
            g = unary_union(shapely.intersection(np.asarray(parts, dtype=object)[idx], cb))
            if taken is not None:
                g = g.difference(taken)
            if g.is_empty:
                continue
            taken = g if taken is None else unary_union([taken, g])
            Pp = TF.drape(g, PAINT_LIFT)
            if len(Pp):
                Pp[..., 1] -= FAR_DROP
                base = np.broadcast_to(PAL[key][None, None, :] * shade(Pp)[:, None, None], (len(Pp), 3, 3))
                out.append((F.SUB_WATER if key in WATER_KINDS else F.SUB_GROUND, Pp, pack_abgr(base)))
        return out

    lm_polys = [(p if p.geom_type == "Polygon" else p, t) for poly, t in landmark_cols for p in zone_osm.iter_polygons(poly)]
    lm_tree = shapely.STRtree([p for p, _ in lm_polys]) if lm_polys else None
    import prop_colliders                     # box colliders for cars, cages, mailboxes, trunks (props)
    report["prop_colliders"] = prop_colliders.add_all(chunks, Z, T, sub, report)
    log(f"prop colliders: {report['prop_colliders']}")
    for (cx, cz), cd in chunks.items():
        V, Cv = T.chunk_mesh(cx, cz, node_abgr)
        cd.parts[F.SUB_TERRAIN].insert(0, (V.reshape(-1, 3, 3), Cv.reshape(-1, 3)))
        for st_ in enforce_budget(cd, cap, lambda: paint_chunk(cx, cz, with_decals=False)):
            steps[st_] += 1
        # ---- far stand-ins (lod 2)
        lm = cd.parts.get(F.SUB_LANDMARK, [])
        lmP = np.concatenate([p.reshape(-1, 3, 3) for p, _ in lm]) if lm else np.zeros((0, 3, 3))
        lmC = np.concatenate([c.reshape(-1, 3) for _, c in lm]) if lm else np.zeros((0, 3), np.uint32)
        lm_lod = 0 if len(lmP) <= zone_far.LANDMARK_LOD0_MAX else 1
        fixed = []
        if lm_lod == 1 and lm_tree is not None:
            cb = Z.chunk_box(cx, cz)
            cols_ = [lm_polys[int(i)] for i in lm_tree.query(cb, predicate="intersects")]
            fixed.append(zone_far.landmark_standin(cb, cols_, lmP, lmC))
        bfar, tfar, fst = zone_far.fit_far(cd.bld, fixed + cd.far_extra, cd.tree_pts, FAR_CAP)
        for st_ in fst:
            far_steps[st_] += 1

        def cat(items):
            items = [(p, c) for p, c in items if len(p)]
            if not items:
                return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
            return (np.concatenate([p.reshape(-1, 3, 3) for p, _ in items]),
                    np.concatenate([c.reshape(-1, 3) for _, c in items]))
        gfar = ground_far(cx, cz)
        subs = [(F.SUB_TERRAIN, *cat(cd.items(F.SUB_TERRAIN)), 1),
                (F.SUB_GROUND, *cat(cd.items(F.SUB_GROUND, 0)), 1),
                (F.SUB_GROUND, *cat(cd.items(F.SUB_GROUND, 1)), 1),
                (F.SUB_WATER, *cat(cd.items(F.SUB_WATER)), 1)] + [(k, P_, C_, 2) for k, P_, C_ in gfar] + [
                (F.SUB_BUILDING, *cat(cd.items(F.SUB_BUILDING)), 1),
                (F.SUB_BUILDING, *cat(bfar), 2),
                (F.SUB_LANDMARK, lmP, lmC, lm_lod),
                (F.SUB_LANDMARK, *cat(fixed), 2),
                (F.SUB_TREE, *cat(cd.items(F.SUB_TREE)), 1),
                (F.SUB_TREE, *tfar, 2),
                (F.SUB_PROP, *cat(cd.items(F.SUB_PROP)), 1),
                (F.SUB_PROP, *cat(cd.far_extra), 2)]
        counts[(cx, cz)] = cd.tri_count()
        ground_far_counts[(cx, cz)] = sum(len(P_) for _, P_, _ in gfar)
        far_counts[(cx, cz)] = sum(len(P) for k, P, C, l in subs if l == 2) - ground_far_counts[(cx, cz)]
        blobs[F.chunk_key(cx, cz)] = F.encode_chunk_np(cx, cz, subs, cd.colliders + prop_colliders.surviving(cd, chunks))
    pak = os.path.join(Z.out_dir, "chunks.pak")
    F.write_pak(pak, F.PAK_KIND_CHUNKS, blobs)
    hfp = os.path.join(Z.out_dir, "height.bin")
    F.write_heightfield(hfp, T.x0, T.z0, T.cell, T.nx, T.nz, T.hf.ravel().tolist())
    log(f"encoded ({time.time() - t0:.0f}s)")

    # ------------------------------------------------------------ zone.json
    spawn = list(Z.cfg.get("default_spawn", [0, 0, 0]))
    home_ll = None
    if sub is not None and sub.home is not None:
        h = sub.home
        spawn = [round(h["spawn_x"], 1), round(h["spawn_z"], 1), h["spawn_yaw"]]
        lat, lon = Z.proj.inv(h["front_x"], h["front_z"])
        home_ll = [round(float(lat), 7), round(float(lon), 7)]
        report["home"] = {"house_xz": [round(h["x"], 1), round(h["z"], 1)], "front_xz": [round(h["front_x"], 1), round(h["front_z"], 1)],
                          "osm_id": h["osm_id"], "street_way": h["street_way"]}
    # regions.yaml's spawn must be walkable; otherwise fall back to the Quad courtyard / origin
    def walkable(x, z):
        ck = Z.chunk_of(x, z)
        if ck not in chunks:
            return False
        return not any(len(r) >= 3 and Polygon(r).buffer(1.5).contains(Point(x, z)) for r, _ in chunks[ck].colliders)
    cands = [tuple(spawn[:2])] + ([(round(court.centroid.x, 1), round(court.centroid.y, 1))] if court is not None else []) + [(0.0, 0.0)]
    for x, z in cands:
        if walkable(x, z):
            if (x, z) != tuple(spawn[:2]):
                log(f"NOTE: default_spawn {spawn[:2]} is inside a building; using {[x, z]}")
            spawn = [x, z, spawn[2]]
            break
    report["default_spawn"] = spawn
    zj = {
        "id": zone_id, "name": Z.cfg.get("name", zone_id), "format": 1,
        "origin": [Z.proj.lat0, Z.proj.lon0], "y_ref_m": round(T.y_ref, 2),
        "terrain_mesh_m": T.mc, "paint_lift_m": PAINT_LIFT,      # the app stands on the drawn surface
        "polygon": Z.cfg["polygon"],
        "chunk_size": int(Z.cs), "chunk_range": list(Z.chunk_range),
        "pak": "chunks.pak", "height": "height.bin",
        "sky_rgb": S.sky, "fog_rgb": S.fog, "fog_start": S.fog_range[0], "fog_end": S.fog_range[1],
        "default_spawn": spawn,
        "attribution": "© OpenStreetMap contributors (ODbL); elevation: USGS 3DEP (public domain)",
        "style": S.name,
    }
    for k in ("region", "airport", "category", "where", "airport_ll"):
        if Z.cfg.get(k):
            zj[k] = Z.cfg[k]
    if home_ll is not None:
        zj["home"] = home_ll
    elif Z.cfg.get("home"):
        zj["home"] = list(Z.cfg["home"])
    with open(os.path.join(Z.out_dir, "zone.json"), "w") as f:
        json.dump(zj, f, indent=2, ensure_ascii=False)
        f.write("\n")

    # ------------------------------------------------------------ report
    vals = np.array(list(counts.values()))
    bins = [0, 600, 1000, 2000, 3000, 4000, 5000, 6000, 8000, 10 ** 9]
    hist, _ = np.histogram(vals, bins=bins)
    ncol = sum(len(cd.colliders) for cd in chunks.values())
    ntop = sum(1 for cd in chunks.values() for _, t in cd.colliders if round(t * 10) != 0)
    report.update({
        "chunks": len(counts), "tris_total": int(vals.sum()), "tris_avg": round(float(vals.mean()), 1),
        "tris_max": int(vals.max()), "tris_max_chunk": list(max(counts, key=counts.get)),
        "chunks_over_4k": int((vals > 4000).sum()),
        "histogram": {f"{bins[i]}-{bins[i + 1] - 1 if bins[i + 1] < 10 ** 9 else 'inf'}": int(h) for i, h in enumerate(hist)},
        "budget_steps": dict(steps), "pak_bytes": os.path.getsize(pak), "height_bytes": os.path.getsize(hfp),
        "colliders": ncol, "colliders_with_top": ntop,
        "y_ref_m": round(T.y_ref, 2), "buildings": nb, "building_height_sources": dict(hsrc), "trees": dict(nt),
        "props": dict(nprops), "seconds": round(time.time() - t0, 1),
        "far_total": int(sum(far_counts.values())), "far_avg": round(float(np.mean(list(far_counts.values()))), 1),
        "far_max": int(max(far_counts.values())), "far_steps": dict(far_steps), "tri_cap": cap,
        "far_ground_avg": round(float(np.mean(list(ground_far_counts.values()))), 1),
        "far_ground_max": int(max(ground_far_counts.values())),
    })
    os.makedirs(os.path.join(HERE, "cache"), exist_ok=True)
    with open(os.path.join(Z.out_dir, "report.json") if Z.dev else os.path.join(HERE, "cache", f"zone_{zone_id}_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    log(json.dumps({k: report[k] for k in ("chunks", "tris_total", "tris_avg", "tris_max", "tris_max_chunk", "chunks_over_4k",
                                           "histogram", "budget_steps", "colliders", "colliders_with_top",
                                           "pak_bytes", "height_bytes", "far_avg", "far_max", "far_steps",
                                           "far_ground_avg", "far_ground_max")}, indent=1))
    if report["tris_avg"] > TRI_TARGET_AVG:
        log(f"WARNING: average {report['tris_avg']} tris/chunk exceeds target {TRI_TARGET_AVG}")
    assert report["tris_max"] <= max(cap, TRI_CAP if S.campus else cap), "chunk over hard triangle cap"
    assert report["far_max"] <= FAR_CAP, "chunk over far cap"
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    a = ap.parse_args()
    build(a.zone)
    return 0


if __name__ == "__main__":
    sys.exit(main())
