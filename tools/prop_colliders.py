"""Simple box colliders for props, so free roam can't walk through parked cars, lanai cages, mailboxes,
hydrants, bins, posts and tree trunks (FORMATS.md "Zone chunk blob", colliders).

Props are written as ordinary collider rings (closed rectangle, roof height `top_dm` = the prop's top), so
the app needs no new format: you stand on a car roof like on a low building, you can't walk through a
cage wall, and a mailbox is a 0.35 m wall you jump over. The game ignores colliders smaller than 1.2 m for
camera pull-in and smaller than 2.5 m as grapple anchors, so small props never steal the camera or the
grapple.

    add_all(chunks, Z, T, sub, report)   fills ChunkData.prop_cols (before the per-chunk budget pass)
    surviving(cd, chunks)                [(ring, top)] to encode with the chunk: only colliders whose prop
                                         or tree mesh survived the triangle budget (no invisible walls)

They are kept apart from ChunkData.colliders because the spawn check (and anything else that looks for
"inside a building") must keep ignoring props.
"""
import math

import numpy as np
from shapely.geometry import Polygon

# kind -> (width along local x, depth along local z, height) in metres; None = no collider
CAR = {"sedan": (1.78, 4.50, 1.43), "suv": (1.96, 4.76, 1.84), "pickup": (2.00, 5.10, 1.79)}
CAR_VARIANTS = ("sedan", "suv", "pickup", "sedan", "suv")   # zone_suburb plan: variant index -> model
PROP_BOX = {
    "mailbox": (0.34, 0.60, 1.35),
    "hero_mailbox": (0.34, 0.60, 1.35),
    "hydrant": (0.40, 0.40, 0.80),
    "trash_bin": (1.40, 0.66, 1.05),          # two carts side by side
    "stop_sign": (0.16, 0.16, 2.40),
    "street_sign": (0.16, 0.16, 2.60),
    "streetlight": (0.26, 0.26, 6.00),
    "basketball_hoop": (0.30, 0.30, 3.05),
    "ac_unit": (0.95, 0.95, 1.00),
}
HERO_CAR = {"mercedes_190d": (1.67, 4.42, 1.40)}
TRUNK = 0.5                                  # tree trunk square (m)
LANAI_H = 3.2                                # screened cage wall height (models/suburb_extra.lanai)
FENCE_H, FENCE_T = 1.8, 0.12


def rect(cx, cz, w, d, yaw_deg):
    """Rectangle centred at (cx, cz), w along local x, d along local z, compass yaw as Mesh.transformed
    (same as zone_suburb._rect)."""
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    pts = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]
    return [(cx + x * c - z * s, cz + x * s + z * c) for x, z in pts]


def prop_box(kind, x, z, yaw, var=0, scale=None):
    """-> (ring, height above the ground) for a suburb plan prop, or None if it gets no collider."""
    if kind == "car":
        w, d, h = CAR[CAR_VARIANTS[int(var) % len(CAR_VARIANTS)]]
        return rect(x, z, w, d, yaw), h
    if kind == "fence":
        L = float((scale or {}).get("len", 2.4)) if isinstance(scale, dict) else 2.4
        return rect(x, z, L, FENCE_T, yaw), FENCE_H
    if kind in PROP_BOX:
        w, d, h = PROP_BOX[kind]
        return rect(x, z, w, d, yaw), h
    return None


def _top(y):
    """Collider roof height in metres, as build_zone.top_value (0.0 would read as 'unknown')."""
    t = round(float(y), 1)
    return 0.1 if t == 0.0 else t


def _add(chunks, Z, ring, top, cls="prop"):
    xs = [p[0] for p in ring]
    zs = [p[1] for p in ring]
    poly = Polygon(ring)
    if not poly.is_valid or poly.area < 1e-3:
        return 0
    n = 0
    owner = Z.chunk_of(float(np.mean(xs)), float(np.mean(zs)))
    for kx in range(Z.chunk_of(min(xs), 0)[0], Z.chunk_of(max(xs), 0)[0] + 1):
        for kz in range(Z.chunk_of(0, min(zs))[1], Z.chunk_of(0, max(zs))[1] + 1):
            if (kx, kz) in chunks and poly.intersects(Z.chunk_box(kx, kz)):
                chunks[(kx, kz)].prop_cols.append(([(float(a), float(b)) for a, b in ring], _top(top), owner, cls))
                n += 1
    return n


def add_all(chunks, Z, T, sub, report):
    """Colliders for the suburb plan props, lanai cages, hero props (from report["hero_props"]) and the
    trunks of every planted tree (ChunkData.tree_pts). Returns {kind: count}."""
    cnt = {}

    def bump(k):
        cnt[k] = cnt.get(k, 0) + 1

    for cd in chunks.values():
        if not hasattr(cd, "prop_cols"):
            cd.prop_cols = []
    if sub is not None:
        for kind, x, z, yaw, var, prio, scale in sub.props:
            if Z.chunk_of(x, z) not in chunks:
                continue
            b = prop_box(kind, x, z, yaw, var, scale)
            if b is None:
                continue
            ring, h = b
            if _add(chunks, Z, ring, float(T.y_at(x, z)) + h):
                bump(kind)
        for cx, cz, w, d, yaw in sub.lanais:
            if Z.chunk_of(cx, cz) in chunks and _add(chunks, Z, rect(cx, cz, w, d, yaw), float(T.y_at(cx, cz)) + LANAI_H):
                bump("lanai")
    for hp in (report or {}).get("hero_props", []):
        dims = HERO_CAR.get(hp.get("model"))
        if dims:
            w, d, h = dims
            x, z = hp["x"], hp["z"]
            if _add(chunks, Z, rect(x, z, w, d, hp["yaw"]), float(T.y_at(x, z)) + h):
                bump(hp["model"])
    for cd in list(chunks.values()):
        for x, y, z, h, width, kind in cd.tree_pts:
            if _add(chunks, Z, rect(x, z, TRUNK, TRUNK, 0), y + h, "tree"):
                bump("tree")
    return cnt


def _mesh_boxes(items):
    """xz bounding boxes (m, 4) of a list of (P, C) meshes (P (n,3,3) or (3n,3))."""
    out = []
    for it in items:
        P = np.asarray(it[0]).reshape(-1, 3)
        if len(P):
            out.append((P[:, 0].min(), P[:, 2].min(), P[:, 0].max(), P[:, 2].max()))
    return np.array(out, float).reshape(-1, 4)


def surviving(cd, chunks):
    """Colliders of this chunk whose prop / tree mesh is still in its owner chunk after enforce_budget."""
    cols = getattr(cd, "prop_cols", [])
    if not cols:
        return []
    cache = {}

    def boxes(owner, cls):
        k = (owner, cls)
        if k not in cache:
            o = chunks.get(owner)
            if o is None:
                cache[k] = np.zeros((0, 4))
            elif cls == "tree":
                cache[k] = _mesh_boxes(list(o.trees) + list(o.trees_proc))
            else:
                cache[k] = _mesh_boxes(list(o.props) + list(getattr(o, "far_extra", [])))
        return cache[k]
    out = []
    for ring, top, owner, cls in cols:
        b = boxes(owner, cls)
        cx = sum(p[0] for p in ring) / len(ring)
        cz = sum(p[1] for p in ring) / len(ring)
        if len(b) and np.any((b[:, 0] - 0.3 <= cx) & (cx <= b[:, 2] + 0.3) & (b[:, 1] - 0.3 <= cz) & (cz <= b[:, 3] + 0.3)):
            out.append((ring, top))
    return out
