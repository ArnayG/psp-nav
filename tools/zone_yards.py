"""Surveyed back yards, OSM fences, street-corner signals and storefront detail for the suburb planner
(generic code; the survey data of real places stays private).

zone_suburb.plan() calls

    Y = zone_yards.Yards(cfg, proj)     # loads the zone's neighbourhood survey (None-safe)
    Y.surveyed(x, z)                    # inside the survey area: no procedural pools (the survey is the truth)
    Y.apply(P, ctx)                     # paint, props and trees into the plan

Neighbourhood survey file (YAML): `neighbourhood: <path>` on the zone's regions.yaml entry (relative to
private/ unless absolute), else private/neighbourhood/<zone id>.yaml when it exists. Coordinates are WGS84
`latlon` ([lat, lon] points) or zone metres `xz` ([x, z], +x east, +z south):

    survey_area: [[lat, lon], ...]              # where the survey is complete
    pools:                                      # also read by tools/zone_water.py (swimmable water)
      - {latlon: [[lat, lon], ...], deck: 1.2, depth: 1.8, kind: pool|spa, enclosure: [[lat, lon], ...]}
    lots:                                       # per-lot detail (any of the keys)
      - id: name
        fences: [{latlon: [...], kind: wood|wood_lattice|vinyl|aluminum|chain_link|split_rail, closed: false,
                  gates: [[lat, lon, width_m]]}]
        patios: [{latlon: [...], paint: pavers|pool_deck}]
        features: [{kind: shed|pergola|gazebo|trampoline|playset|fire_pit|patio_set|lounger, latlon: [lat, lon],
                    yaw: compass deg, ...options of models/yard_props}]
        trees: [{latlon: [lat, lon], h: 9, kind: midwest_oak}]
    fences: [...]   patios: [...]   features: [...]   trees: [...]   # same, outside any lot

From OSM (no survey needed): barrier=fence ways become fence bays (fence_type/material picks the kind),
highway=traffic_signals nodes become mast-arm signals over each approach, highway=stop nodes a stop sign
where the planner did not already put one, buildings of known chains (BRANDS) get their channel-letter
sign on the facades facing their parking (else the street), and service=drive-through ways a lane. A zone may add
`drive_throughs: [{lane: [[lat, lon], ...], width: 3.4, canopy: {latlon: [lat, lon], w: 4, d: 6}}]`.
"""
import math
import os

import numpy as np
import shapely
import yaml
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from zone_common import ROOT

# chain -> (main text, smaller text, letter colour, backing panel or None)
BRANDS = {
    "cvs": ("CVS", "pharmacy", "#CC0000", None),
    "walgreens": ("Walgreens", None, "#E31837", None),
    "kroger": ("Kroger", None, "#134B97", None),
    "target": ("TARGET", None, "#CC0000", None),
    "starbucks": ("STARBUCKS", None, "#00704A", None),
    "chase": ("CHASE", None, "#117ACA", None),
    "walmart": ("Walmart", None, "#0071CE", None),
    "meijer": ("meijer", None, "#D7282F", None),
    "speedway": ("Speedway", None, "#E2231A", None),
    "dollar general": ("DOLLAR GENERAL", None, "#000000", "#FFC220"),
    "mcdonald's": ("McDonald's", None, "#FFC72C", "#DA291C"),
    "panera bread": ("PANERA", None, "#4A6B30", None),
    "chick-fil-a": ("Chick-fil-A", None, "#DD0031", None),
    "marathon": ("MARATHON", None, "#0D3A80", None),
}
ROADS = ("motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
         "primary_link", "secondary_link", "tertiary_link")


def brand_of(tags):
    for k in ("brand", "name", "short_name"):
        v = str(tags.get(k, "")).lower().strip()
        if not v:
            continue
        for key in BRANDS:
            if v == key or v.startswith(key + " ") or v.startswith(key + "'"):
                return BRANDS[key]
    return None


def _yaw_of_run(ax, az, bx, bz):
    return math.degrees(math.atan2(bz - az, bx - ax)) % 360.0


def _bearing(fx, fz, tx, tz):
    return math.degrees(math.atan2(tx - fx, -(tz - fz))) % 360.0


class Yards:
    def __init__(self, cfg, proj):
        self.cfg, self.proj = cfg, proj
        self.data = {}
        path = cfg.get("neighbourhood")
        if path:
            path = path if os.path.isabs(path) else os.path.join(ROOT, "private", path)
        else:
            zid = cfg.get("id") or cfg.get("_id")
            cand = os.path.join(ROOT, "private", "neighbourhood", f"{zid}.yaml") if zid else None
            path = cand if cand and os.path.exists(cand) else None
        if path and os.path.exists(path):
            with open(path) as f:
                self.data = yaml.safe_load(f) or {}
            print(f"  neighbourhood survey: {len(self.data.get('pools') or [])} pools, {len(self.data.get('lots') or [])} lots")
        self.area = None
        if self.data.get("survey_area"):
            self.area = Polygon(self.pts({"latlon": self.data["survey_area"]}))
            shapely.prepare(self.area)

    # -------------------------------------------------------------- geometry helpers
    def pts(self, e, key=None):
        """Zone-metre points of an entry's `latlon` / `xz` (or of e[key] when given a list)."""
        if key is not None:
            e = {"latlon": e[key]} if not isinstance(e[key], dict) else e[key]
        if e.get("xz") is not None:
            return [(float(a), float(b)) for a, b in e["xz"]]
        ll = e["latlon"]
        if ll and not isinstance(ll[0], (list, tuple)):
            ll = [ll]
        x, z = self.proj.fwd([float(p[0]) for p in ll], [float(p[1]) for p in ll])
        return [(float(a), float(b)) for a, b in zip(np.atleast_1d(x), np.atleast_1d(z))]

    def surveyed(self, x, z):
        return self.area is not None and self.area.contains(Point(x, z))

    # -------------------------------------------------------------- planner hook
    def apply(self, P, ctx):
        """ctx: roads [(line, half_width, highway, name, id, tags)], road_tree, nodes, ways, bld_feats,
        grid (Polygon), tree(kind, x, z, h, key) -> tree record, home (x, z) or None, detail_m."""
        d = self.data
        lots = list(d.get("lots") or [])
        lots.append({k: d.get(k) for k in ("fences", "patios", "features", "trees")})
        for p in d.get("pools") or []:
            self._pool(P, p)
        for lot in lots:
            for f in lot.get("fences") or []:
                self._fence(P, self.pts(f), f.get("kind", "wood"), f.get("closed", False),
                            [self.pts({"latlon": [g[0], g[1]]})[0] + (float(g[2]),) for g in f.get("gates") or []])
            for pa in lot.get("patios") or []:
                g = Polygon(self.pts(pa)).buffer(0)
                if not g.is_empty:
                    P.paint[pa.get("paint", "pavers")].append(g)
                    P.stats["yard_patios"] += 1
            for fe in lot.get("features") or []:
                (x, z), = self.pts(fe)
                opt = {k: v for k, v in fe.items() if k not in ("kind", "latlon", "xz", "yaw")}
                P.props.append((fe["kind"], x, z, float(fe.get("yaw", 0.0)), 0, 1, opt))
                P.stats["yard_" + fe["kind"]] += 1
            for i, t in enumerate(lot.get("trees") or []):
                (x, z), = self.pts(t)
                P.trees.append(ctx["tree"](t.get("kind", "midwest_oak"), x, z, float(t.get("h", 9.0)),
                                           int(abs(x * 31 + z * 17)) + i))
                P.stats["yard_trees"] += 1
        self._osm_fences(P, ctx)
        self._signals(P, ctx)
        self._storefronts(P, ctx)
        self._drive_throughs(P, ctx)

    def _pool(self, P, p):
        g = Polygon(self.pts(p)).buffer(0)
        if g.is_empty or g.area < 3:
            return
        P.paint["pool"].append(g)
        P.paint["pool_deck"].append(g.buffer(float(p.get("deck", 1.2)), join_style="mitre").difference(g))
        if p.get("enclosure"):
            self._fence(P, self.pts(p, "enclosure"), p.get("fence", "aluminum"), True, [])
        P.stats["survey_pools"] += 1

    def _fence(self, P, pts, kind, closed, gates, far=False):
        from models.hero_house import ring_fence_props
        if len(pts) < 2:
            return
        spec = {"ring": [list(p) for p in pts], "closed": bool(closed), "kind": kind,
                "gates": [[g[0], g[1], g[2]] for g in gates]}
        for k, x, z, yaw, opt in ring_fence_props(spec):
            if far:
                opt["far"] = True
            P.props.append((k, x, z, yaw, 0, 1 if not far else 0, opt))
            P.stats["fence_bays"] += 1

    def _osm_fences(self, P, ctx):
        home, det = ctx.get("home"), ctx.get("detail_m", 1e9)
        for wy in ctx["ways"]:
            t = wy["tags"]
            if t.get("barrier") != "fence" or len(wy["coords"]) < 2:
                continue
            x, z = self.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
            pts = list(zip(np.asarray(x, float), np.asarray(z, float)))
            ln = LineString(pts)
            if ln.length > 600 or not ln.intersects(ctx["grid"]):
                continue
            far = home is not None and ln.distance(Point(home)) > det
            self._fence(P, pts, _osm_fence_kind(t), False, [], far=far)
            P.stats["osm_fences"] += 1

    def _signals(self, P, ctx):
        roads = [r for r in ctx["roads"] if r[2] in ROADS]
        if not roads:
            return
        tree = shapely.STRtree([r[0] for r in roads])
        placed = [(x, z) for k, x, z, *_ in P.props if k == "stop_sign"]
        sig_done = []
        for n in ctx["nodes"]:
            hw = n["tags"].get("highway")
            if hw not in ("traffic_signals", "stop"):
                continue
            x, z = (float(v) for v in self.proj.fwd(n["lat"], n["lon"]))
            pt = Point(x, z)
            if not ctx["grid"].contains(pt):
                continue
            idx = tree.query(pt, predicate="dwithin", distance=1.5)
            if not len(idx):
                continue
            if hw == "stop":
                r = roads[int(min(idx, key=lambda i: roads[int(i)][0].distance(pt)))]
                ln, hw_ = r[0], r[1]
                s = ln.project(pt)
                # the approach ends at the nearer end of the way (the junction); the sign stands on the right
                to_end = 1 if s > ln.length / 2 else -1
                a, b = ln.interpolate(max(0.0, s - 1.0)), ln.interpolate(min(ln.length, s + 1.0))
                ux, uz = (b.x - a.x) * to_end, (b.y - a.y) * to_end
                L = math.hypot(ux, uz) or 1.0
                ux, uz = ux / L, uz / L
                sx, sz = x - uz * (hw_ + 0.9), z + ux * (hw_ + 0.9)
                if any(math.hypot(sx - a_, sz - b_) < 9 for a_, b_ in placed):
                    continue
                placed.append((sx, sz))
                P.props.append(("stop_sign", sx, sz, _bearing(sx, sz, sx - ux, sz - uz), 0, 0, None))
                P.stats["osm_stop_signs"] += 1
                continue
            if any(math.hypot(x - a_, z - b_) < 25 for a_, b_ in sig_done):
                continue
            sig_done.append((x, z))
            # one mast arm per approach: walk each road touching the node back 1 m to get its direction
            arms = []
            for i in tree.query(pt, predicate="dwithin", distance=12.0):
                ln, hw_ = roads[int(i)][0], roads[int(i)][1]
                s = ln.project(pt)
                for sgn in (-1, 1):
                    s2 = s + sgn * 14.0
                    if s2 < 0 or s2 > ln.length:
                        continue
                    q = ln.interpolate(s2)
                    ux, uz = x - q.x, z - q.y                    # approach direction (towards the junction)
                    L = math.hypot(ux, uz)
                    if L < 4:
                        continue
                    ux, uz = ux / L, uz / L
                    if any(ux * a + uz * b > 0.8 for a, b, *_ in arms):
                        continue
                    arms.append((ux, uz, hw_))
            for ux, uz, hw_ in arms[:4]:
                # pole on the far-right corner after the junction, arm reaching left over the lanes,
                # heads facing the approaching drivers
                rx, rz = -uz, ux                                 # right of the driver (+z south, x east)
                px, pz = x + ux * (hw_ + 2.0) + rx * (hw_ + 1.2), z + uz * (hw_ + 2.0) + rz * (hw_ + 1.2)
                yaw = _yaw_of_run(px, pz, px - rx, pz - rz)      # local +x = towards the lanes (driver's left)
                arm = min(9.0, max(4.5, hw_ + 2.5))
                P.props.append(("traffic_signal", px, pz, yaw, 0, 1, {"arm": arm, "heads": 2 if hw_ > 3.6 else 1}))
                P.stats["traffic_signals"] += 1

    def _storefronts(self, P, ctx):
        """Channel letters on the two facades a shopper sees: the ones with the most parking in front
        (storefronts face their lot), then the ones nearest a public road."""
        from shapely.geometry import Polygon as _Poly
        from zone_style import building_height
        roads = [r for r in ctx["roads"] if r[2] in ROADS and r[5].get("service") is None]
        rtree = shapely.STRtree([r[0] for r in roads]) if roads else None
        lots = [f["xz"] for f in ctx.get("polys") or [] if f["tags"].get("amenity") == "parking"]
        ltree = shapely.STRtree(lots) if lots else None
        for f in ctx["bld_feats"]:
            br = brand_of(f["tags"])
            if br is None or rtree is None:
                continue
            g = f["xz"]
            if not ctx["grid"].contains(g.centroid):
                continue
            h = float(building_height(f["tags"])[0] or 6.0)
            rect = g.minimum_rotated_rectangle
            cs = list(rect.exterior.coords)[:4]
            cen = rect.centroid
            edges = []
            for (ax, az), (bx, bz) in zip(cs, cs[1:] + cs[:1]):
                L = math.hypot(bx - ax, bz - az)
                if L < 8:
                    continue
                mx, mz = (ax + bx) / 2, (az + bz) / 2
                nx, nz = mx - cen.x, mz - cen.y
                nl = math.hypot(nx, nz) or 1.0
                nx, nz = nx / nl, nz / nl
                q = Point(mx + nx * 3, mz + nz * 3)
                near = rtree.query(q.buffer(80.0))
                dist = min(roads[int(i)][0].distance(q) for i in near) if len(near) else 1e9
                park = 0.0
                if ltree is not None:            # parking within a 40 m deep strip in front of the facade
                    strip = _Poly([(ax, az), (bx, bz), (bx + nx * 40, bz + nz * 40), (ax + nx * 40, az + nz * 40)])
                    for j in ltree.query(strip):
                        g_ = lots[int(j)]
                        park += (g_ if g_.is_valid else g_.buffer(0)).intersection(strip).area
                edges.append((-round(park / 200.0), dist, mx, mz, nx, nz, L))
            for _, dist, mx, mz, nx, nz, L in sorted(edges)[:2]:
                x, z = mx + nx * 0.05, mz + nz * 0.05
                text, sub, colour, backing = br
                P.props.append(("store_sign", x, z, _bearing(x, z, x + nx, z + nz), 0, 1,
                                {"text": text, "sub": sub, "colour": colour, "backing": backing,
                                 "width": min(10.0, 0.6 * L), "h": max(2.8, min(h - 1.9, 4.6))}))
                P.stats["store_signs"] += 1

    def _drive_throughs(self, P, ctx):
        lanes = []
        for wy in ctx["ways"]:
            t = wy["tags"]
            if t.get("service") == "drive-through" and t.get("highway") == "service":
                x, z = self.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
                lanes.append((list(zip(np.asarray(x, float), np.asarray(z, float))), 3.4, None))
        for e in self.cfg.get("drive_throughs") or []:
            lanes.append((self.pts({"latlon": e["lane"]}), float(e.get("width", 3.4)), e.get("canopy")))
        bpolys = [f["xz"] for f in ctx["bld_feats"]]
        for pts, w, can in lanes:
            ln = LineString(pts)
            P.paint["parking"].append(ln.buffer(w / 2, cap_style="flat"))
            P.stats["drive_throughs"] += 1
            if not can:
                continue
            (cx, cz), = self.pts(can)
            s = ln.project(Point(cx, cz))
            a, b = ln.interpolate(max(0, s - 1)), ln.interpolate(min(ln.length, s + 1))
            ux, uz = b.x - a.x, b.y - a.y
            L = math.hypot(ux, uz) or 1.0
            ux, uz = ux / L, uz / L
            yaw = math.degrees(math.atan2(-ux, uz)) % 360.0          # local +z along the lane
            c_, s_ = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
            px_, pz_ = cx + c_ * 2, cz + s_ * 2                       # the post side (local +x)
            near_b = min((g.distance(Point(px_, pz_)) for g in bpolys), default=1e9) < \
                min((g.distance(Point(cx - c_ * 2, cz - s_ * 2)) for g in bpolys), default=1e9)
            if near_b:          # posts must stand on the side away from the building
                yaw = (yaw + 180.0) % 360.0
            P.props.append(("canopy", cx, cz, yaw, 0, 1, {"w": float(can.get("w", 4.0)), "d": float(can.get("d", 6.0)),
                                                         "h": float(can.get("h", 4.2)), "trim": can.get("trim", "#B01E23")}))
            P.stats["canopies"] += 1


def _osm_fence_kind(t):
    from models.yard_props import kind_of
    return kind_of(t.get("fence_type") or t.get("material") or "wood")
