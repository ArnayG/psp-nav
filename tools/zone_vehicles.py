"""Drivable car placements for zone.json "vehicles" (the app's drive.c parks a car at each).

Cars only exist where this puts them; the app never spawns any. Sources:

  * hero props (private config) with `drivable: true` (build_zone.hero_props):
        at: home_driveway                  the home's driveway slot
        at: hero_local, pos: [x, z, yaw]   the hero house's local frame (zone_hero), e.g. a two-car garage
                                           apron; `snap: curb` moves the car onto the street beside the
                                           nearest curb (0.3 m off it), parallel to the road, and slides
                                           it along the road until it is clear of the driveway and mailbox
  * a zone's own `vehicles:` list (tools/regions.yaml), public cars with generic plates:
        - {model: corvette_c6, near: [lat, lon], yaw: 90}   nearest clear spot on a road / car park
        - {model: tesla_model_3, at: [x, z, yaw]}           exact zone metres
  * university zones without a `vehicles:` list get one car near the arrival point (spawn), on the
    closest clear stretch of road or car park, so every new campus has something to drive
    (`vehicles: []` turns that off).
"""
import importlib
import math
import zlib

import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points

import spawn_view

MODELS = ("mercedes_190d", "tesla_model_3", "tesla_model_x", "corvette_c6")
DRIVABLE = {"residential", "living_street", "unclassified", "service", "tertiary", "secondary", "primary",
            "tertiary_link", "secondary_link", "pedestrian"}   # campus malls/plazas: wide and car-sized
CURB_GAP = 0.3
WALK_PENALTY = 20.0      # metres: a path spot must be this much closer than a road spot to win


def car_size(model):
    """(half width, half length) of a car model."""
    mod = importlib.import_module(f"models.{model}")
    return float(mod.HW), float(mod.HL)


def footprint(model, x, z, yaw, pad=0.0):
    hw, hl = car_size(model)
    th = math.radians(yaw)
    fx, fz = math.sin(th), -math.cos(th)          # nose direction (compass yaw)
    rx, rz = -fz, fx                              # right side
    pts = [(x + fx * a * (hl + pad) + rx * b * (hw + pad), z + fz * a * (hl + pad) + rz * b * (hw + pad))
           for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    return Polygon(pts)


def road_yaw(line, q, hint=None):
    """Compass yaw of the road direction at point q (the one closer to `hint`)."""
    d = line.project(q)
    a, b = line.interpolate(max(d - 1.0, 0)), line.interpolate(min(d + 1.0, line.length))
    yaw = math.degrees(math.atan2(b.x - a.x, -(b.y - a.y))) % 360.0
    if hint is not None and abs((yaw - hint + 180) % 360 - 180) > 90:
        yaw = (yaw + 180) % 360
    return yaw


def _rec(model, x, z, yaw, variant="default"):
    return {"model": model, "x": round(float(x), 2), "z": round(float(z), 2), "yaw_deg": round(float(yaw) % 360, 1),
            "variant": variant}


def hero_local(spec, sub, Z, chunks, log):
    """Placement for a drivable hero prop with at: hero_local (None + a warning when impossible)."""
    name = spec.get("model")
    if sub is None or getattr(sub, "hero_origin", None) is None:
        log(f"WARNING: hero prop {name!r}: at: hero_local needs a hero house in this zone; skipped")
        return None
    pos = spec.get("pos") or []
    if len(pos) != 3:
        log(f"WARNING: hero prop {name!r}: at: hero_local needs pos: [x, z, yaw]; skipped")
        return None
    ox, oz, oyaw = sub.hero_origin
    th = math.radians(oyaw)
    c, s = math.cos(th), math.sin(th)
    x, z = ox + pos[0] * c - pos[1] * s, oz + pos[0] * s + pos[1] * c
    yaw = (oyaw + float(pos[2])) % 360.0
    if spec.get("snap") == "curb":
        x, z, yaw = snap_curb(name, x, z, yaw, sub, log)
    if Z.chunk_of(x, z) not in chunks:
        return None
    return _rec(name, x, z, yaw, spec.get("variant", "default"))


def snap_curb(model, x, z, yaw, sub, log):
    """Parallel-park on the street next to the nearest curb, clear of driveways and the mailbox."""
    hw, hl = car_size(model)
    p = Point(x, z)
    best = None
    for road in sub.hero_roads or []:
        line, half = road[0], road[1]
        d = line.distance(p)
        if best is None or d < best[0]:
            best = (d, line, half)
    if best is None:
        log(f"WARNING: hero prop {model!r}: snap: curb found no street; kept the configured spot")
        return x, z, yaw
    _, line, half = best
    keep = [k for k in getattr(sub, "hero_keepout", [])]
    q = nearest_points(line, p)[0]
    off = half - CURB_GAP - hw                       # centre distance from the road centreline
    for k in range(0, 61):
        step = (k + 1) // 2 * 0.5 * (1 if k % 2 else -1)
        d = min(max(line.project(q) + step, 0.0), line.length)
        qq = line.interpolate(d)
        ry = road_yaw(line, qq, yaw)
        th = math.radians(ry)
        nx, nz = math.cos(th), math.sin(th)          # right of the travel direction
        side = 1.0 if (p.x - qq.x) * nx + (p.y - qq.y) * nz >= 0 else -1.0
        cx, cz = qq.x + nx * side * off, qq.y + nz * side * off
        fp = footprint(model, cx, cz, ry, pad=0.3)
        if not any(fp.intersects(kp) for kp in keep):
            clear = min([fp.distance(kp) for kp in keep] or [99.0])
            log(f"hero car {model}: curb-snapped {math.hypot(cx - x, cz - z):.1f} m from the configured spot "
                f"(slid {step:+.1f} m along the street), {CURB_GAP} m off the curb, yaw {ry:.0f}, "
                f"{clear:.1f} m clear of driveway/mailbox")
            return cx, cz, ry
    log(f"WARNING: hero prop {model!r}: no curb spot clear of the driveway/mailbox; kept the configured spot")
    return x, z, yaw


def _road_lines(Z, ways):
    out = []
    for w in ways:
        t = w["tags"]
        hw = t.get("highway")
        park = t.get("amenity") == "parking"
        walk = hw in ("footway", "path", "cycleway") and t.get("indoor") != "yes" and t.get("bridge") in (None, "no")
        if not (hw in DRIVABLE or park or walk) or t.get("tunnel") not in (None, "no") or t.get("area") == "yes" and not park:
            continue
        if len(w["coords"]) < 2:
            continue
        line = Z.to_xz(LineString([(lon, lat) for lat, lon in w["coords"]]))
        if park:
            line = line.boundary if hasattr(line, "boundary") and line.is_closed else line
            out.append((line, 2.5, "parking"))
        elif walk:
            out.append((line, 0.0, "walk"))     # a car parked on a campus path: only near a cool spot
        else:
            lanes = 1 if hw in ("service", "pedestrian") else 2
            out.append((line, 3.0 * lanes / 2 + (0.5 if hw in ("secondary", "primary") else 0), hw))
    return out


def find_spot(model, target, Z, T, chunks, rings, roads, taken, min_from=None, radius=80.0, paths=True):
    """Nearest clear spot to `target` along a road (parked at its right edge) or car park.
    min_from: a keep-out geometry (spawn_view.arrival_keepout) the car's footprint must not touch,
    or an (x, z) point the car centre stays 6 m from."""
    hw, hl = car_size(model)
    tp = Point(target)
    cand = []
    for line, half, kind in roads:
        if line.is_empty or line.distance(tp) > radius or (kind == "walk" and not paths):
            continue
        d0 = line.project(tp)
        for k in range(0, int(radius / 2)):
            for sgn in ((1,) if k == 0 else (1, -1)):
                d = d0 + sgn * k * 2.0
                if d < 0 or d > line.length:
                    continue
                q = line.interpolate(d)
                ry = road_yaw(line, q)
                th = math.radians(ry)
                nx, nz = math.cos(th), math.sin(th)
                off = max(half - CURB_GAP - hw, 0.0) if kind not in ("parking", "walk") else 0.0
                score = math.hypot(q.x + nx * off - tp.x, q.y + nz * off - tp.y) + (WALK_PENALTY if kind == "walk" else 0)
                cand.append((score, q.x + nx * off, q.y + nz * off, ry))
    cand.sort(key=lambda c: c[0])
    for dist, x, z, yaw in cand[:4000]:
        if Z.chunk_of(x, z) not in chunks:
            continue
        fp = footprint(model, x, z, yaw, pad=0.6)
        if min_from is not None:
            if hasattr(min_from, "intersects"):
                if fp.intersects(min_from):
                    continue
            elif math.hypot(x - min_from[0], z - min_from[1]) < 6.0:
                continue
        if any(fp.intersects(t) for t in taken):
            continue
        if any(fp.intersects(r) for r in rings if r.distance(Point(x, z)) < 8):
            continue
        ys = [float(T.y_at(px, pz)) for px, pz in list(fp.exterior.coords)[:4]]
        if max(ys) - min(ys) > 2 * hl * 0.12:          # steeper than ~12 %
            continue
        return _rec(model, x, z, yaw)
    return None


def clear_placement(z, chunks, rec, taken):
    model, x, zz, yaw = (rec[key] for key in ("model", "x", "z", "yaw_deg"))
    if model not in MODELS or z.chunk_of(x, zz) not in chunks:
        return None
    fp = footprint(model, x, zz, yaw, pad=0.10)  # include mirrors and runtime bounds rounding
    if any(fp.intersects(other) for other in taken):
        return None
    west, south, east, north = fp.bounds
    cx0, cz0 = z.chunk_of(west, south)
    cx1, cz1 = z.chunk_of(east, north)
    for cx in range(cx0, cx1 + 1):
        for cz in range(cz0, cz1 + 1):
            cd = chunks.get((cx, cz))
            if cd is None:
                return None
            if any(len(ring) >= 3 and fp.intersects(Polygon(ring))
                   for ring, *_ in (*cd.colliders, *getattr(cd, "prop_cols", ()))):
                return None
    return fp


def validate_placements(z, chunks, placements, log):
    result, taken = [], []
    for rec in placements:
        fp = clear_placement(z, chunks, rec, taken)
        if fp is None:
            log(f"WARNING: vehicle {rec['model']!r}: placement overlaps baked geometry; skipped")
            continue
        taken.append(fp)
        result.append(rec)
    return result


def public_vehicles(Z, T, chunks, ways, spawn, lite, existing, log, zone_id="", extra_rings=(), home_xz=None):
    """The zone's `vehicles:` list (and the university default) -> placements. Cars keep clear of
    where the app starts you. Filter existing campus placements in place once arrival is known."""
    keep = spawn_view.arrival_keepout(spawn, home_xz) if lite else (spawn[0], spawn[1])
    taken = []
    if lite:
        allowed = []
        for rec in existing:
            fp = footprint(rec["model"], rec["x"], rec["z"], rec["yaw_deg"], 0.3)
            if fp.intersects(keep):
                log(f"WARNING: vehicle {rec['model']!r}: placement overlaps campus arrival; skipped")
                continue
            allowed.append(rec)
            taken.append(fp)
        existing[:] = allowed
    specs = Z.cfg.get("vehicles")
    if specs is None and lite:
        mid = MODELS[zlib.crc32(str(zone_id).encode()) % len(MODELS)]
        specs = [{"model": mid, "near_spawn": True}]
    if not specs:
        return []
    if not lite:
        taken = [footprint(v["model"], v["x"], v["z"], v["yaw_deg"], 0.3) for v in existing]
    rings = []
    rings.extend(Polygon(r) for r, _ in extra_rings if len(r) >= 3)
    for cd in chunks.values():
        for r, _ in cd.colliders:
            if len(r) >= 3:
                rings.append(Polygon(r))
    for cd in chunks.values():
        for r, *_ in getattr(cd, "prop_cols", []):          # (ring, top, owner, mesh)
            if len(r) >= 3:
                rings.append(Polygon(r))
    roads = _road_lines(Z, ways)
    out = []
    for spec in specs:
        model = spec.get("model")
        if model not in MODELS:
            log(f"WARNING: vehicle {model!r}: unknown model; skipped")
            continue
        rec = None
        if spec.get("at"):
            x, z, yaw = (list(spec["at"]) + [0])[:3]
            rec = _rec(model, x, z, yaw) if Z.chunk_of(x, z) in chunks else None
        else:
            if spec.get("near_spawn"):
                target = (spawn[0], spawn[1])
            elif spec.get("near"):
                target = Z.proj.fwd([spec["near"][0]], [spec["near"][1]])
                target = (float(np.asarray(target[0]).ravel()[0]), float(np.asarray(target[1]).ravel()[0]))
            else:
                log(f"WARNING: vehicle {model!r}: needs at: or near:; skipped")
                continue
            rec = find_spot(model, target, Z, T, chunks, rings, roads, taken,
                            min_from=keep, paths=not spec.get("near_spawn"))
            if rec is None and spec.get("near_spawn"):   # car-free campus core: further out, then a path
                rec = (find_spot(model, target, Z, T, chunks, rings, roads, taken, keep, 220.0, False)
                       or find_spot(model, target, Z, T, chunks, rings, roads, taken, keep, 80.0, True))
            if rec is not None and spec.get("yaw") is not None:
                # face the requested way along the road
                if abs((rec["yaw_deg"] - float(spec["yaw"]) + 180) % 360 - 180) > 90:
                    rec["yaw_deg"] = round((rec["yaw_deg"] + 180) % 360, 1)
        if rec is None or clear_placement(Z, chunks, rec, taken) is None:
            log(f"WARNING: vehicle {model!r}: no clear spot found; skipped")
            continue
        padded = footprint(model, rec["x"], rec["z"], rec["yaw_deg"], 0.3)
        if lite and padded.intersects(keep):
            log(f"WARNING: vehicle {model!r}: placement overlaps campus arrival; skipped")
            continue
        taken.append(padded)
        out.append(rec)
        log(f"vehicle {model}: at ({rec['x']:.1f}, {rec['z']:.1f}) yaw {rec['yaw_deg']:.0f}")
    return out
