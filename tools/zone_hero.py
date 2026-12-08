"""Hero house hook for the suburb planner (generic code; the parameters of a real house stay private).

A zone may name a hero house spec (`hero_house: hero/<zone>.yaml` in its regions.yaml entry, a path
relative to private/ unless absolute). The planner (zone_suburb.plan) then models the zone's home
with models/hero_house.py instead of a generic house, and this module lays out its lot:

    spec = load_spec(cfg)                       # None when the zone has no hero house
    setup_home(rec, spec, proj, cfg, placed)    # turn the home record into a hero record
    lot(P, rec, ctx)                            # driveway, mailbox, hero car slot, yard, lanai
    prop_pc(kind, x, y, z, yaw, opts)           # PNCK vertex lists for the hero yard props

Spec keys used here (besides the house keys documented in models/hero_house.py):
    place: {anchor: home, yaw: deg, dx, dz}      where the local origin goes (anchor = the zone's `home`)
    driveway: {apron: [x0, x1, z0, z1], path: [[x, z], [x, z]], w, paint: driveway|pavers}
              the path runs from its first point in the direction of the second until it meets a road
    car: [x, z, local_yaw]                        hero car slot (regions.yaml hero_props at: home_driveway)
    mailbox: {number}   hoop: [x, z, local_yaw]   walk: [[x, z], ...] (front walk, 1.2 m)
    yard: see hero_house.yard_layout
"""
import math
import os

import numpy as np
import yaml
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from zone_common import ROOT

from models.yard_props import KINDS as YARD_KINDS

HERO_KINDS = ("hero_shrub", "hero_flower", "hero_mailbox", "ac_unit", "fence") + YARD_KINDS


def load_spec(cfg):
    ref = cfg.get("hero_house")
    if not ref:
        return None
    if isinstance(ref, dict):
        return ref
    path = ref if os.path.isabs(ref) else os.path.join(ROOT, "private", ref)
    if not os.path.exists(path):
        print(f"  WARNING: hero house spec {ref!r} not found; the home stays a generic house")
        return None
    with open(path) as f:
        return yaml.safe_load(f)


def _xf(rec):
    """local (x, z) -> world for a hero record."""
    ox, oz, yaw = rec["hero_origin"]
    th = math.radians(yaw)
    c, s = math.cos(th), math.sin(th)
    return lambda x, z: (ox + x * c - z * s, oz + x * s + z * c)


def _poly_world(rec, g):
    ox, oz, yaw = rec["hero_origin"]
    # Mesh.transformed: (x, z) -> (x c - z s, x s + z c) is a rotation by +yaw in the x-z plane
    return translate(rotate(g, yaw, origin=(0, 0), use_radians=False), ox, oz)


def setup_home(rec, spec, proj, cfg, placed):
    """Make the planner's home record a hero record (house built by models/hero_house.py)."""
    from models import hero_house as HH
    pl = spec.get("place") or {}
    hx, hz = (float(v) for v in proj.fwd(*cfg["home"]))
    yaw = float(pl["yaw"]) if pl.get("yaw") is not None else float(rec["yaw"])
    th = math.radians(yaw)
    dx, dz = float(pl.get("dx", 0.0)), float(pl.get("dz", 0.0))
    ox, oz = hx + dx * math.cos(th) - dz * math.sin(th), hz + dx * math.sin(th) + dz * math.cos(th)
    res = HH.build(spec)
    rec["hero"] = spec
    rec["hero_res"] = res
    rec["hero_origin"] = (ox, oz, yaw)
    fpw = _poly_world(rec, res["footprint"])
    x0, z0, x1, z1 = res["footprint"].bounds
    to = _xf(rec)
    rec["cx"], rec["cz"] = to((x0 + x1) / 2, (z0 + z1) / 2)
    rec["w"], rec["d"], rec["yaw"] = x1 - x0, z1 - z0, yaw
    rec["poly"] = None
    rec["hero_fp"] = fpw
    rec["garage"] = "hero" if res["garage_pt"] is not None else None
    rec["garage_world"] = to(*res["garage_pt"]) if res["garage_pt"] is not None else None
    rec["porch"] = "hero"
    # keep the neighbours' procedural lots off the hero lot (house + yard extents)
    ext = [res["footprint"]]
    y = spec.get("yard") or {}
    for k in ("pool", "patio", "fence"):
        if y.get(k):
            a, b, c, d = y[k]
            ext.append(box(a, c, b, d))
    for k in ("pool_fence", "deck"):           # rings: [[x, z], ...] or {ring: [...]}
        ring = y.get(k)
        ring = ring.get("ring") if isinstance(ring, dict) else ring
        if ring and len(ring) >= 3:
            ext.append(Polygon(ring).convex_hull)
    if isinstance(y.get("lanai"), (list, tuple)):
        a, b, c, d = y["lanai"]
        ext.append(box(a, c, b, d))
    dw = spec.get("driveway") or {}
    if dw.get("apron"):
        a, b, c, d = dw["apron"]
        ext.append(box(a, c, b, d))
    placed.append(_poly_world(rec, unary_union(ext).buffer(2.0, join_style="mitre")))
    print(f"  hero house: {res['tris']} near / {len(res['far'])} far tris, ridge {res['ridge']:.1f} m")
    return rec


def lot(P, rec, ctx):
    """Driveway, mailbox, car slot, hoop, front walk, yard paint/props/trees and lanai of a hero home.
    ctx: dict(roads=[(line, half_width, highway, name, id, tags)], S=style, tree=_tree, pick=_pick)."""
    from models import hero_house as HH
    spec, res = rec["hero"], rec["hero_res"]
    to = _xf(rec)
    ox, oz, yaw = rec["hero_origin"]
    pw = lambda g: _poly_world(rec, g)
    P.hero_origin = (ox, oz, yaw)
    P.hero_roads = ctx["roads"]
    dw = spec.get("driveway") or {}
    paint_key = dw.get("paint", "driveway")
    street_hit = None
    if dw.get("path"):
        path = [to(float(x), float(z)) for x, z in dw["path"]]
        p0, p1 = np.array(path[0]), np.array(path[-1])
        d = p1 - p0
        d = d / max(np.linalg.norm(d), 1e-9)
        ray = LineString([tuple(p0), tuple(p0 + d * 80.0)])
        best = None
        for ln, hw_, hw, nm, wid, tg in ctx["roads"]:
            if hw in ("motorway", "trunk", "service") or not ln.intersects(ray):
                continue
            g = ln.intersection(ray)
            for pt in getattr(g, "geoms", [g]):
                if pt.geom_type != "Point":
                    continue
                dd = Point(p0).distance(pt)
                if best is None or dd < best[0]:
                    best = (dd, pt, hw_, (ln, hw_, hw, nm, wid, tg))
        w = float(dw.get("w", 5.5))
        if best is not None:
            dd, q, hw_, road = best
            rec["hero_road"] = road                 # zone.json spawn faces the house from this street
            street_hit = (np.array([q.x, q.y]), hw_, dd, d)
            P.paint[paint_key].append(LineString([tuple(p0), (q.x, q.y)]).buffer(w / 2, cap_style="flat"))
            P.hero_keepout.append(LineString([tuple(p0), (q.x, q.y)]).buffer(w / 2 + 0.5, cap_style="flat"))
            # mailbox at the curb on the house's left of the driveway end
            curb = dd - hw_ - 0.7
            side = np.array([-d[1], d[0]])
            m = p0 + d * curb + side * (w / 2 + 0.9)
            if curb > 2:
                num = (spec.get("mailbox") or {}).get("number", "")
                ang = math.degrees(math.atan2(d[0], -d[1])) % 360.0
                P.props.append(("hero_mailbox", float(m[0]), float(m[1]), ang, 0, 0, {"number": str(num)}))
                P.hero_keepout.append(Point(float(m[0]), float(m[1])).buffer(1.2))
        else:
            P.paint[paint_key].append(LineString(path).buffer(w / 2, cap_style="flat"))
    if dw.get("apron"):
        a, b, c, d_ = dw["apron"]
        P.paint[paint_key].append(pw(box(a, c, b, d_)))
    if spec.get("walk"):
        P.paint["sidewalk"].append(pw(LineString(spec["walk"]).buffer(0.6, cap_style="flat", join_style="mitre")))
    if spec.get("car"):
        x, z, ly = spec["car"]
        wx, wz = to(float(x), float(z))
        P.home_driveway = (wx, wz, (yaw + float(ly)) % 360.0)
    if spec.get("hoop"):
        x, z, ly = spec["hoop"]
        wx, wz = to(float(x), float(z))
        P.props.append(("basketball_hoop", wx, wz, (yaw + float(ly)) % 360.0, 0, 0, None))
    yd = HH.yard_layout(spec, res)
    for k, polys in yd["paint"].items():
        for g in polys:
            if not g.is_empty:
                P.paint[k].append(pw(g))
    for kind, x, z, ly, opt in yd["props"]:
        wx, wz = to(x, z)
        if kind == "trash_bin":
            P.props.append(("trash_bin", wx, wz, (yaw + ly) % 360.0, 0, 0, None))
        else:
            P.props.append((kind, wx, wz, (yaw + ly) % 360.0, 0, 0, dict(opt, seed=int(abs(wx * 100 + wz * 7)))))
    S = ctx["S"]
    for i, (x, z, h, kind) in enumerate(yd["trees"]):
        wx, wz = to(x, z)
        kind = kind if kind else ctx["pick"](S.trees, (i * 0.37) % 1.0)
        P.trees.append(ctx["tree"](kind, wx, wz, h, int(rec["key"]) * 10 + 100 + i))
    if yd["lanai"] is not None:
        lx, lz, lw, ld = yd["lanai"]
        wx, wz = to(lx, lz)
        P.lanais.append((wx, wz, lw, ld, yaw))
        P.stats["lanais"] += 1
    P.stats["hero_house"] += 1


def prop_pc(kind, x, y, z, yaw, opts):
    """PNCK vertex list for a hero yard prop (build_zone wraps it with _pc)."""
    from models import hero_house as HH
    opts = opts or {}
    if kind in ("hero_shrub", "hero_flower"):
        return HH.shrub(x, y - 0.05, z, yaw, s=opts.get("s", 1.0), flowers=kind == "hero_flower", seed=opts.get("seed", 0))
    if kind == "hero_mailbox":
        return HH.numbered_mailbox(x, y, z, yaw, opts.get("number", ""))
    if kind == "ac_unit":
        return HH.ac_unit(x, y, z, yaw)
    if kind == "fence":
        return HH.fence_segment(x, y, z, yaw, opts.get("len", 2.4), opts.get("variant", "vinyl"))
    if kind in YARD_KINDS:                  # back-yard / corner / storefront props (models/yard_props)
        from models import yard_props as YP
        return YP.build(kind, x, y, z, yaw, opts)
    return None
