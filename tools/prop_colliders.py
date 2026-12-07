"""Simple box colliders for props, so free roam can't walk through parked cars, lanai cages, mailboxes,
hydrants, bins, posts and tree trunks (FORMATS.md "Zone chunk blob", colliders).

Props are written as ordinary collider rings (closed rectangle, roof height `top_dm` = the prop's top), so
the app needs no new format: you stand on a car roof like on a low building, you can't walk through a
cage wall, and a mailbox is a 0.35 m wall you jump over. The game ignores colliders smaller than 1.2 m for
camera pull-in and smaller than 2.5 m as grapple anchors, so small props never steal the camera or the
grapple.

Colliders carry the identity of their mesh from placement through budget fitting.

They are kept apart from ChunkData.colliders because the spawn check (and anything else that looks for
"inside a building") must keep ignoring props.
"""
import math

from weakref import ref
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


def add(chunks, Z, mesh, owner, ring, top, kind, report):
    xs = [p[0] for p in ring]
    zs = [p[1] for p in ring]
    poly = Polygon(ring)
    if not poly.is_valid or poly.area < 1e-3:
        return
    record = ([(float(a), float(b)) for a, b in ring], _top(top), owner, ref(mesh))
    for kx in range(Z.chunk_of(min(xs), 0)[0], Z.chunk_of(max(xs), 0)[0] + 1):
        for kz in range(Z.chunk_of(0, min(zs))[1], Z.chunk_of(0, max(zs))[1] + 1):
            if (kx, kz) in chunks and poly.intersects(Z.chunk_box(kx, kz)):
                cd = chunks[(kx, kz)]
                if not hasattr(cd, "prop_cols"):
                    cd.prop_cols = []
                cd.prop_cols.append(record)
    counts = report.setdefault("prop_colliders", {})
    counts[kind] = counts.get(kind, 0) + 1


def prune(chunks):
    """Drop the colliders whose owning mesh was trimmed, including copies across chunk edges."""
    survivors = {key: {id(item[0]) for item in cd.props + cd.trees + cd.trees_proc}
                 for key, cd in chunks.items()}
    for cd in chunks.values():
        cd.prop_cols = [(ring, top, owner, mesh) for ring, top, owner, mesh in cd.prop_cols
                        if id(mesh()) in survivors[owner]]
