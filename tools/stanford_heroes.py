"""Stanford hero landmarks from the Stanford Open Campus Map (ODbL 1.0 / DbCL 1.0; tools/stanford_ocm.py reads it).

S1 compared the dataset meshes, decimated to the PSP budget, with our hand models (tools/models/hoover.py,
memchu.py, quad.py) against the reference views in .orchestrator/ref/stanford/S1/ and kept the more accurate one:

- Hoover Tower (w232805688): the dataset mesh, near and far. It has the right shaft, belfry, red-tile dome and lantern,
  and the base wings. Our colliders and floodlights stay.
- Memorial Church (w836474103): a hybrid. The dataset body (nave, transepts, crossing drum and dome, apse) has the right
  massing from the air. Our hand facade (the three-arch porch and the mosaic, S4's textured art) is kept, because
  decimation turns the porch carving into noise.
- Main Quad (r35820): our hand model near (arcades, passages, windows, colliders). S2's importer uses the dataset only
  for its far stand-in (regions.yaml ocm_buildings.landmark_far).

Zone config (regions.yaml, Stanford): `ocm_heroes: {hoover: {near: 1500, far: 160}, memchu: {near: 1400, far: 140}}`.
Without it, or without the dataset cache (tools/stanford_ocm.py fetch), build_zone keeps the hand models.
Decimated meshes are cached in tools/cache/stanford-ocm/hero/ (gitignored).
"""
import hashlib
import json
import math

import numpy as np

import stanford_ocm as so

STEMS = {"hoover": "w232805688-hoover-tower", "memchu": "w836474103-memorial-church"}
CACHE = so.CACHE / "hero"
# colour multipliers on the dataset's baked sRGB: its Hoover stone bakes a neutral grey-white (175,176,170 in street view 13
# against the photo's 174,166,159 under a blue sky, and the warm buff of the aerials); warm it toward hoover.py's #DCC7A4
TINT = {"hoover": (1.05, 0.98, 0.88)}
# hand-model local frame of Memorial Church (models/memchu.py): the facade block is the front FACADE_DEPTH metres
FACADE_DEPTH = 8.4


def available(name):
    return (so.CACHE / "buildings" / f"{STEMS[name]}.glb").is_file()


def _decimated(name, target):
    """-> (tris (n,3,3) dataset frame, colour (n,3) sRGB 0..1, material names per tri), cached by GLB hash + target."""
    path = so.CACHE / "buildings" / f"{STEMS[name]}.glb"
    h = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"{name}_{h}_{int(target)}_v{getattr(so, 'VERSION', 0)}.npz"     # so.VERSION: decimation fixes
    if cf.is_file():
        d = np.load(cf, allow_pickle=False)
        names = json.loads(str(d["names"]))
        return d["P"], d["C"], [names[i] for i in d["M"]]
    g = so.GlbMesh.load(path)
    tris, col, mat, _ = so.decimate(g, int(target))
    tris = np.asarray(tris, np.float64)
    keep = np.asarray(mat) >= 0
    np.savez(cf, P=tris[keep], C=np.asarray(col)[keep], M=np.asarray(mat)[keep], names=json.dumps(g.materials))
    return tris[keep], np.asarray(col)[keep], [g.materials[i] for i in np.asarray(mat)[keep]]


def mesh(name, target, proj, ground_y, y_ref, *, textured=True, keep=None):
    """Dataset hero as a zone_common.Mesh in the zone frame. Heights stay absolute (both are NAVD88 3DEP:
    y_zone = y_ocm + ORIGIN_H - y_ref) unless that leaves the mesh's lowest point more than 1.5 m off our ground
    (ground_y, the lowest terrain under the footprint); then the lowest point is seated 0.15 m into it.
    Material groups get S4's tiles (stanford_ocm_materials.ocm_material) when textured. keep(P_zone) -> bool mask
    selects triangles (the MemChu hybrid drops the dataset facade)."""
    from zone_common import Mesh
    P, C, names = _decimated(name, target)
    if name in TINT:
        C = np.clip(C * np.asarray(TINT[name]), 0.0, 1.0)
    Q = so.Frame(proj, y_ref=y_ref).points(P)
    low = float(Q[..., 1].min())
    if abs(low - float(ground_y)) > 1.5:
        Q[..., 1] += float(ground_y) - low - 0.15
    if keep is not None:
        sel = keep(Q)
        Q, C, names = Q[sel], C[sel], [n for n, s in zip(names, sel) if s]
    sel = ~dark_slivers(Q, C)
    Q, C, names = Q[sel], C[sel], [n for n, s in zip(names, sel) if s]
    m = Mesh()
    try:
        from stanford_ocm_materials import ocm_material
    except ImportError:
        ocm_material, textured = None, False
    names = np.asarray(names, dtype=object)
    for n in dict.fromkeys(names.tolist()):
        sel = names == n
        tile = ocm_material(n, tuple(C[sel].mean(axis=0)))[0] if textured else None
        if tile:
            with m.material(tile):
                m.add_arrays(Q[sel], C[sel])
        else:
            m.add_arrays(Q[sel], C[sel])
    return m


def dark_slivers(Q, C, *, min_len=3.0, aspect=0.03, dark=0.22):
    """Mask of decimation leftovers: long needle triangles (area / longest edge^2 < aspect, longest edge
    > min_len m) in dark colours (bronze trim collapsed by the decimator), which read as stray black
    wedges on the ground (walk QA: the Hoover north plaza, 2026-12-09)."""
    Q = np.asarray(Q, float)
    if not len(Q):
        return np.zeros(0, bool)
    e = np.linalg.norm(Q[:, [1, 2, 0]] - Q, axis=2).max(axis=1)
    area = 0.5 * np.linalg.norm(np.cross(Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0]), axis=1)
    lum = np.asarray(C, float).reshape(len(Q), -1, 3).mean(axis=1) @ np.array([0.3, 0.59, 0.11])
    return (e > min_len) & (area < aspect * e * e) & (lum < dark)


def to_local(Q, cx, cz, yaw_deg):
    """Zone xz -> a hand model's local frame (inverse of Mesh.transformed(yaw_deg, tx=cx, tz=cz))."""
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    dx, dz = Q[..., 0] - cx, Q[..., 2] - cz
    return dx * c + dz * s, -dx * s + dz * c


def memchu_body_keep(cx, cz, yaw_deg, L):
    """Mask for the MemChu hybrid: dataset triangles behind the hand facade block (local z > -L/2 + FACADE_DEPTH)."""
    def keep(Q):
        _, lz = to_local(Q, cx, cz, yaw_deg)
        return lz.min(axis=1) > -L / 2 + FACADE_DEPTH - 0.5
    return keep


QUAD_STEM = "r35820-main-quad"


def _quad_points():
    """Vertices of the dataset Main Quad (dataset frame), cached by GLB hash."""
    path = so.CACHE / "buildings" / f"{QUAD_STEM}.glb"
    h = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"quad_pts_{h}.npy"
    if cf.is_file():
        return np.load(cf)
    pts = np.unique(np.asarray(so.GlbMesh.load(path).tris, np.float32).reshape(-1, 3), axis=0)
    np.save(cf, pts)
    return pts


def quad_ridges(pieces, proj, y_ref, q=99.5, min_pts=40):
    """Ridge height (zone y) of each Main Quad building piece (shapely polygons in zone xz) from the dataset mesh: the
    q-th percentile of the dataset's vertex heights inside the piece (its detail crowds the low arcades and walls, so a
    high one: 99.5 reads the ridge, not a finial); None where it has fewer than min_pts vertices. The real Quad's
    ranges differ (the Memorial Court front 17-20 m with its pavilions, the outer ranges 14-17 m, the one-storey Inner
    Quad ranges 12 m); one height for all of it was 13.5 m."""
    import shapely
    if not (so.CACHE / "buildings" / f"{QUAD_STEM}.glb").is_file():
        return [None] * len(pieces)
    Q = so.Frame(proj, y_ref=y_ref).points(_quad_points().astype(np.float64))
    out = []
    for pc in pieces:
        inside = shapely.contains_xy(pc, Q[:, 0], Q[:, 2])
        out.append(float(np.percentile(Q[inside, 1], q)) if inside.sum() >= min_pts else None)
    return out
