"""Shared 3D-zone helpers: projection (docs/FORMATS.md), baked lighting, triangle meshes, earcut."""
import math
import os

import mapbox_earcut
import numpy as np
import yaml
from shapely.geometry import Polygon
from colours import parse_rgb

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ---------------------------------------------------------------- projection
KZ = 110574.0


class Proj:
    """Zone-local equirectangular projection, exactly as in FORMATS.md 'Coordinates'."""

    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = float(lat0), float(lon0)
        self.kx = 111320.0 * math.cos(self.lat0 * math.pi / 180.0)
        self.kz = KZ

    def fwd(self, lat, lon):
        lat = np.asarray(lat, dtype=np.float64)
        lon = np.asarray(lon, dtype=np.float64)
        return (lon - self.lon0) * self.kx, -(lat - self.lat0) * self.kz

    def inv(self, x, z):
        x = np.asarray(x, dtype=np.float64)
        z = np.asarray(z, dtype=np.float64)
        return self.lat0 - z / self.kz, self.lon0 + x / self.kx


def load_zone_cfg(zone_id):
    import osm_common   # merges the private overlay (private/regions.yaml)
    return osm_common.load_config()["zones"][zone_id]


# ---------------------------------------------------------------- lighting
SUN_AZ_DEG = 225.0    # sun in the south-west (compass bearing *towards* the sun)
SUN_EL_DEG = 50.0
AMBIENT = 0.60
DIFFUSE = 0.45
SKY = 0.05
# Per-zone opt-in (campus yaml `ambient_floor`, set by build_universities_zones for that zone only): the least
# baked light a face gets, so sun-averted pale stone (a north-facing limestone front) reads as shaded stone
# rather than grey-taupe. None keeps the plain AMBIENT model for every other zone.
AMBIENT_FLOOR = None


def sun_vector():
    az, el = math.radians(SUN_AZ_DEG), math.radians(SUN_EL_DEG)
    # compass bearing -> zone xz: north = -z, east = +x
    return np.array([math.sin(az) * math.cos(el), math.sin(el), -math.cos(az) * math.cos(el)])


SUN = sun_vector()


def hexrgb(h):
    return np.array(parse_rgb(h), dtype=np.float64) / 255.0


def tri_normals(P):
    """P: (n,3,3) -> unit normals (n,3) from winding (b-a)x(c-a)."""
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    ln[ln == 0] = 1.0
    return n / ln


def orient(P, hint):
    """Flip triangles (swap v1/v2) whose normal points against hint (n,3) or (3,). In place, returns P."""
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    hint = np.broadcast_to(np.asarray(hint, dtype=np.float64), n.shape)
    bad = np.einsum("ij,ij->i", n, hint) < 0
    if bad.any():
        tmp = P[bad, 1].copy()
        P[bad, 1] = P[bad, 2]
        P[bad, 2] = tmp
    return P


def shade(P, two_sided=False):
    n = tri_normals(P)
    d = n @ SUN
    if two_sided:
        flip = n[:, 1] < 0
        d = np.where(flip, -d, d)
        ny = np.abs(n[:, 1])
    else:
        ny = n[:, 1]
    s = AMBIENT + DIFFUSE * np.maximum(d, 0.0) + SKY * np.maximum(ny, 0.0)
    return s if AMBIENT_FLOOR is None else np.maximum(s, AMBIENT_FLOOR)


def pack_abgr(rgb):
    """rgb float array (...,3) in 0..1 -> uint32 abgr (R in low byte), alpha 255."""
    c = np.clip(np.rint(np.asarray(rgb) * 255.0), 0, 255).astype(np.uint32)
    return (np.uint32(255) << np.uint32(24)) | (c[..., 2] << np.uint32(16)) | (c[..., 1] << np.uint32(8)) | c[..., 0]


# ---------------------------------------------------------------- meshes
_GROUP = [0]


def _groups(n):
    g = np.arange(_GROUP[0] + 1, _GROUP[0] + 1 + n, dtype=np.int64)
    _GROUP[0] += n
    return g


_MATS = {}


def materials():
    """Texture materials of the world set (tools/textures/world/materials.yaml): {name: spec} and
    {id: spec}; spec keys id, name, tile_m, per_quad, tint, mean_rgb (docs/FORMATS.md PNTX)."""
    if not _MATS:
        path = os.path.join(HERE, "textures", "world", "materials.yaml")
        with open(path) as f:
            for m in yaml.safe_load(f)["materials"]:
                m = dict(m)
                m["mean_rgb"] = np.asarray(m["mean_rgb"], dtype=np.float64)
                _MATS[m["name"]] = m
                _MATS[int(m["id"])] = m
    return _MATS


def material_id(name):
    """Material name (or id, or None/0) -> id (0 = untextured)."""
    if not name:
        return 0
    return int(materials()[name]["id"])


class _MatCtx:
    def __init__(self, mesh, mid):
        self.mesh, self.mid = mesh, mid

    def __enter__(self):
        self.prev, self.mesh.mat = self.mesh.mat, self.mid
        return self.mesh

    def __exit__(self, *a):
        self.mesh.mat = self.prev


class Mesh:
    """Unlit triangle soup with per-vertex base colours. Winding: CCW seen from outside, i.e. the
    normal (b-a)x(c-a) points outward. Lighting is baked by .bake().

    Optional texture materials (PNCK v2): triangles added inside `with m.material("brick_red"):`
    carry that material id; quads share a group id so per-quad materials (windows, doors) span the
    quad. UVs are generated at .bake_tex() from the final positions (planar, world-aligned)."""

    def __init__(self):
        self._P, self._C, self._two, self._M, self._G = [], [], [], [], []
        self.mat = 0
        self.window_quads = []  # optional glass panes marked by the facade builder

    def material(self, name):
        """Context manager: triangles added inside get this material (name, id or None)."""
        return _MatCtx(self, material_id(name))

    def _meta(self, n, group=None):
        self._M.append(np.full(n, self.mat, dtype=np.int16))
        self._G.append(np.full(n, group, dtype=np.int64) if group is not None else _groups(n))

    def tri(self, a, b, c, col, out=None, two_sided=False, _group=None):
        p = np.array([a, b, c], dtype=np.float64)[None]
        col = np.asarray(col, dtype=np.float64)
        if col.ndim == 1:
            col = np.broadcast_to(col, (3, 3))
        if out is not None:
            before = p[0, 1].copy()
            orient(p, out)
            if not np.array_equal(before, p[0, 1]):   # re-wound: per-vertex colours follow their vertices
                col = col[[0, 2, 1]]
        self._P.append(p)
        self._C.append(col[None])
        self._two.append(np.array([two_sided]))
        self._meta(1, _group)

    def quad(self, a, b, c, d, col, out=None, two_sided=False):
        g = int(_groups(1)[0])
        col = np.asarray(col, dtype=np.float64)
        if col.ndim == 2:  # per-corner colours
            self.tri(a, b, c, col[[0, 1, 2]], out, two_sided, g)
            self.tri(a, c, d, col[[0, 2, 3]], out, two_sided, g)
        else:
            self.tri(a, b, c, col, out, two_sided, g)
            self.tri(a, c, d, col, out, two_sided, g)

    def add_arrays(self, P, C, two_sided=False):
        P = np.asarray(P, dtype=np.float64).reshape(-1, 3, 3)
        if len(P) == 0:
            return
        C = np.asarray(C, dtype=np.float64)
        if C.ndim == 1:
            C = np.broadcast_to(C, (len(P), 3, 3))
        elif C.ndim == 2:
            C = np.broadcast_to(C[:, None, :], (len(P), 3, 3))
        self._P.append(P)
        self._C.append(np.array(C))
        self._two.append(np.full(len(P), two_sided))
        self._meta(len(P))

    def extend(self, other):
        other._sync()
        self._sync()
        self._P += other._P
        self._C += other._C
        self._two += other._two
        self._M += other._M
        self._G += other._G
        self.window_quads += other.window_quads

    def _sync(self):
        """Keep the material/group lists in step with _P when outside code edited _P/_C directly."""
        if len(self._M) != len(self._P) or any(len(m) != len(p) for m, p in zip(self._M, self._P)):
            n = sum(len(p) for p in self._P)
            M = np.concatenate(self._M) if self._M else np.zeros(0, np.int16)
            G = np.concatenate(self._G) if self._G else np.zeros(0, np.int64)
            if len(M) != n:
                M, G = np.zeros(n, np.int16), _groups(n)
            sizes = np.cumsum([len(p) for p in self._P])[:-1]
            self._M, self._G = list(np.split(M, sizes)), list(np.split(G, sizes))

    def arrays(self):
        if not self._P:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 3)), np.zeros(0, bool)
        self._sync()
        P = np.concatenate(self._P)
        C = np.concatenate(self._C)
        T = np.concatenate(self._two)
        M = np.concatenate(self._M)
        G = np.concatenate(self._G)
        self._P, self._C, self._two, self._M, self._G = [P], [C], [T], [M], [G]
        return P, C, T

    def mats(self):
        """-> (material ids (n,) int16, group ids (n,) int64), aligned with arrays()."""
        self.arrays()
        if not self._M:
            return np.zeros(0, np.int16), np.zeros(0, np.int64)
        return self._M[0], self._G[0]

    def __len__(self):
        return sum(len(p) for p in self._P)

    def transformed(self, yaw_deg=0.0, tx=0.0, ty=0.0, tz=0.0, scale=1.0):
        """Rotate clockwise-from-above by yaw (compass convention: local -z 'front' faces the
        bearing yaw), scale, then translate."""
        P, C, T = self.arrays()
        M, G = self.mats()
        th = math.radians(yaw_deg)
        c, s = math.cos(th), math.sin(th)
        x, y, z = P[..., 0] * scale, P[..., 1] * scale, P[..., 2] * scale
        Q = np.stack([x * c - z * s + tx, y + ty, x * s + z * c + tz], axis=-1)
        m = Mesh()
        m._P, m._C, m._two = [Q], [C.copy()], [T.copy()]
        m._M, m._G = [M.copy()], [G.copy()]
        for pane in self.window_quads:
            px, py, pz = (pane * scale).T
            m.window_quads.append(np.stack((px * c - pz * s + tx, py + ty, px * s + pz * c + tz), axis=-1))
        return m

    def _shade(self, P, T):
        s = np.empty(len(P))
        if (~T).any():
            s[~T] = shade(P[~T])
        if T.any():
            s[T] = shade(P[T], two_sided=True)
        return s

    def bake(self):
        """-> (P (n,3,3) float, colours (n,3) uint32 abgr) with lighting baked per face (materials
        ignored: the plain look, e.g. for far stand-ins)."""
        P, C, T = self.arrays()
        if len(P) == 0:
            return P, np.zeros((0, 3), np.uint32)
        return P, pack_abgr(C * self._shade(P, T)[:, None, None])

    def bake_tex(self):
        """-> (P, abgr (n,3), UV (n,3,2) float tile repeats, material ids (n,)). Textured triangles get
        vertex colour = baked light * colour / material mean (clamped), so the textured average keeps
        the colour; untextured ones are as bake() with zero UVs."""
        P, C, T = self.arrays()
        M, G = self.mats()
        n = len(P)
        UV = np.zeros((n, 3, 2))
        if n == 0:
            return P, np.zeros((0, 3), np.uint32), UV, M
        lit = C * self._shade(P, T)[:, None, None]
        tex = np.nonzero(M > 0)[0]
        if len(tex):
            mats = materials()
            for mid in np.unique(M[tex]):
                sel = tex[M[tex] == mid]
                spec = mats[int(mid)]
                lit[sel] = np.clip(lit[sel] / np.maximum(spec["mean_rgb"], 0.05), 0.0, 1.0)
                if spec.get("fit") == "bays":   # window bays / curtain-wall panels: whole bays x storeys per face
                    UV[sel] = face_fit_uv(P[sel], *fit_metres(spec))
                    continue
                UV[sel] = planar_uv(P[sel], G[sel], float(spec["tile_m"]), bool(spec.get("per_quad")),
                                    str(spec["name"]).startswith("garage"))
        return P, pack_abgr(lit), UV, M


def fit_metres(spec):
    """(bay_m, storey_m) of a `fit: bays` material (tools/textures/*/materials.yaml), defaulting to its tile_m."""
    tile = float(spec["tile_m"])
    return float(spec.get("bay_m", tile)), float(spec.get("storey_m", tile))


FIT_MAX_REPEATS = 120   # the binary allows <= 127 repeats along one triangle


def _touching(lo, hi, block=1024):
    """Connected components of boxes (k,2) lo..hi that overlap: -> a component label per box (min-label
    propagation with pointer jumping)."""
    k = len(lo)
    lab = np.arange(k)
    whole = k <= 2 * block
    touch = ((lo[:, None] <= hi[None]) & (hi[:, None] >= lo[None])).all(axis=2) if whole else None
    while True:
        new = lab.copy()
        for b0 in range(0, k, block):
            sl = slice(b0, min(k, b0 + block))
            t = touch[sl] if whole else ((lo[sl, None] <= hi[None]) & (hi[sl, None] >= lo[None])).all(axis=2)
            new[sl] = np.minimum(new[sl], np.where(t, lab[None, :], k).min(axis=1))
        new = new[new]
        if np.array_equal(new, lab):
            return lab
        lab = new


def wall_faces(P, angle_tol=0.01, plane_tol=0.05, gap=0.05):
    """Face ids (n,) of triangles P (n,3,3): one id per wall face, i.e. triangles that are coplanar (horizontal normals
    within angle_tol rad, planes within plane_tol m) and touch in that plane (their (along-wall, y) boxes overlap or
    come within `gap` m). However a face was split (two triangles of a quad, a gable fan, a terrain-stepped base, a
    party-wall cut), its pieces share an id; separate stretches of one plane (across a passage) do not.
    Near-horizontal triangles get -1. -> (ids (n,), u (n,3) metres along the wall, rightwards seen from outside)."""
    n = len(P)
    ids = np.full(n, -1, np.int64)
    u = np.zeros((n, 3))
    if n == 0:
        return ids, u
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    hz = np.linalg.norm(nrm[:, [0, 2]], axis=1)
    wall = hz > 0.15 * np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)
    if not wall.any():
        return ids, u
    w = np.flatnonzero(wall)
    nh = nrm[w][:, [0, 2]] / hz[w, None]
    ang = np.arctan2(nh[:, 1], nh[:, 0])
    # normal clusters: sort the angles, rotate the largest gap to the wrap, break on gaps (and spans) > angle_tol
    order = np.argsort(ang)
    a = ang[order]
    gaps = np.diff(np.r_[a, a[0] + 2 * np.pi])
    cut = int(np.argmax(gaps)) + 1
    order = np.r_[order[cut:], order[:cut]]
    a = np.unwrap(ang[order])
    next_id = 0
    start = 0
    for i in range(1, len(order) + 1):
        if i < len(order) and a[i] - a[i - 1] <= angle_tol and a[i] - a[start] <= 4 * angle_tol:
            continue
        grp = w[order[start:i]]
        start = i
        mean = nh[np.searchsorted(w, grp)].mean(axis=0)
        mean /= max(float(np.linalg.norm(mean)), 1e-12)
        tx, tz = mean[1], -mean[0]                     # cross(up, normal): rightwards for a viewer outside
        d = P[grp][:, :, [0, 2]].mean(axis=1) @ mean
        uu = P[grp][:, :, 0] * tx + P[grp][:, :, 2] * tz
        u[grp] = uu
        po = np.argsort(d)
        ds = d[po]
        s0 = 0
        for j in range(1, len(po) + 1):
            if j < len(po) and ds[j] - ds[j - 1] <= plane_tol and ds[j] - ds[s0] <= 4 * plane_tol:
                continue
            plane = po[s0:j]
            s0 = j
            # touching pieces: connected components of overlapping (u, y) boxes
            lo = np.stack([uu[plane].min(axis=1), P[grp[plane]][:, :, 1].min(axis=1)], axis=1) - gap
            hi = np.stack([uu[plane].max(axis=1), P[grp[plane]][:, :, 1].max(axis=1)], axis=1) + gap
            _, local = np.unique(_touching(lo, hi), return_inverse=True)
            ids[grp[plane]] = next_id + local
            next_id += int(local.max()) + 1
    return ids, u


def face_fit_uv(P, bay_m, storey_m, max_repeats=FIT_MAX_REPEATS, faces=None):
    """Tile repeats (n,3,2) that fit a window-bay tile to each whole wall face (wall_faces): round(W / bay_m) bays across
    (at least 1) from u = 0 on the face's left edge, and round(H / storey_m) storeys up anchored on the face's base, so
    no window is cut at a corner, the ground or the eave (each face stretches a little instead). H runs from the face's
    lowest point to the higher of its two side edges' tops (the eave): a gable above it carries on the storey rhythm.
    v = 0 is the tile's top row, so v is a whole number at the base and at the eave. Near-horizontal triangles keep
    world-planar repeats of bay_m."""
    P = np.asarray(P, np.float64)
    ids, u, frame = face_frames(P, faces, min_rise=0.25 * storey_m)
    out = planar_uv(P, np.zeros(len(P), np.int64), bay_m) if (ids < 0).any() else np.zeros(P.shape[:2] + (2,))
    w = ids >= 0
    if not w.any():
        return out
    u0, width, y0, top = frame[w].T
    height = top - y0
    nb = np.clip(np.rint(width / bay_m), 1, max_repeats)
    ns = np.clip(np.rint(height / storey_m), 1, max_repeats)
    out[w, :, 0] = (u[w] - u0[:, None]) / width[:, None] * nb[:, None]
    out[w, :, 1] = (top[:, None] - P[w][..., 1]) / height[:, None] * ns[:, None]
    return out


def face_frames(P, faces=None, min_rise=0.0):
    """Per triangle, its wall face's frame (wall_faces): -> (ids (n,), u (n,3), frame (n,4) = face u0, width, base y,
    eave y). The eave is the higher of the face's two side edges' tops: a gable's slope rises above it, and where a
    stretch of the face is lower (a neighbour's roof covers its top, a lower wing's eave) that stretch ends part-way up
    a storey, as if hidden, while the main height keeps whole storeys. A face whose side edges reach less than
    min_rise above its base uses its own top. Rows of near-horizontal triangles are 0."""
    P = np.asarray(P, np.float64)
    ids, u = wall_faces(P) if faces is None else faces
    frame = np.zeros((len(P), 4))
    y = P[..., 1]
    walls = np.flatnonzero(ids >= 0)
    walls = walls[np.argsort(ids[walls], kind="stable")]
    for sel in np.split(walls, np.flatnonzero(np.diff(ids[walls])) + 1) if len(walls) else ():
        uu, yy = u[sel], y[sel]
        u0, u1 = float(uu.min()), float(uu.max())
        y0 = float(yy.min())
        width = max(u1 - u0, 1e-6)
        edge = max(0.05, 0.002 * width)
        top = max(float(yy[np.abs(uu - e) <= edge].max()) for e in (u0, u1))
        if top - y0 < max(min_rise, 1e-3):     # no side edge reaches up (a sliver): the face's own top
            top = float(yy.max())
        frame[sel] = (u0, width, y0, max(top, y0 + 1e-6))
    return ids, u, frame


def planar_uv(P, G, tile_m, per_quad=False, repeat_u=False):
    """World-aligned planar UVs (tile repeats) per triangle: u along the face's horizontal tangent,
    v down the face (v = 0 is the tile's top row). Near-flat faces map x -> u, z -> v. Per-quad
    materials span each group (quad) 0..1 (repeat_u: u in whole repeats of tile_m, e.g. a two-car
    garage door shows two single-door panels)."""
    n = tri_normals(P)
    up = np.array([0.0, 1.0, 0.0])
    t = np.cross(np.broadcast_to(up, n.shape), n)
    tl = np.linalg.norm(t, axis=1)
    flat = tl < 0.15
    t[flat] = (1.0, 0.0, 0.0)
    t[~flat] /= tl[~flat, None]
    b = np.cross(n, t)
    b[flat] = (0.0, 0.0, -1.0)
    u = np.einsum("tvk,tk->tv", P, t)
    v = -np.einsum("tvk,tk->tv", P, b)
    if not per_quad:
        return np.stack([u, v], axis=-1) / tile_m
    out = np.zeros(P.shape[:2] + (2,))
    order = np.argsort(G, kind="stable")
    Gs = G[order]
    starts = np.r_[0, np.nonzero(np.diff(Gs))[0] + 1]
    for s0, s1 in zip(starts, np.r_[starts[1:], len(Gs)]):
        idx = order[s0:s1]
        uu, vv = u[idx], v[idx]
        w = max(uu.max() - uu.min(), 1e-6)
        h = max(vv.max() - vv.min(), 1e-6)
        su = max(1.0, round(w / tile_m)) if repeat_u else 1.0
        out[idx, :, 0] = (uu - uu.min()) / w * su
        out[idx, :, 1] = (vv - vv.min()) / h
    return out


# ---------------------------------------------------------------- polygons
def earcut_polygon(poly: Polygon):
    """Triangulate a shapely polygon (with holes) -> (n,3,2) array of xz triangles."""
    rings = [np.asarray(poly.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in poly.interiors]
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return np.zeros((0, 3, 2))
    verts = np.concatenate(rings)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    idx = mapbox_earcut.triangulate_float64(verts, ends)
    if len(idx) == 0:
        return np.zeros((0, 3, 2))
    return verts[np.asarray(idx).reshape(-1, 3)]


def stable_rand(key, n=1):
    """Deterministic pseudo-random floats in [0,1) from an integer key."""
    rs = np.random.default_rng(abs(int(key)) % (2 ** 32))
    return rs.random(n)
