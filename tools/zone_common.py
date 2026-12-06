"""Shared 3D-zone helpers: projection (docs/FORMATS.md), baked lighting, triangle meshes, earcut."""
import math
import os

import mapbox_earcut
import numpy as np
import yaml
from shapely.geometry import Polygon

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


def sun_vector():
    az, el = math.radians(SUN_AZ_DEG), math.radians(SUN_EL_DEG)
    # compass bearing -> zone xz: north = -z, east = +x
    return np.array([math.sin(az) * math.cos(el), math.sin(el), -math.cos(az) * math.cos(el)])


SUN = sun_vector()


def hexrgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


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
    return AMBIENT + DIFFUSE * np.maximum(d, 0.0) + SKY * np.maximum(ny, 0.0)


def pack_abgr(rgb):
    """rgb float array (...,3) in 0..1 -> uint32 abgr (R in low byte), alpha 255."""
    c = np.clip(np.rint(np.asarray(rgb) * 255.0), 0, 255).astype(np.uint32)
    return (np.uint32(255) << np.uint32(24)) | (c[..., 2] << np.uint32(16)) | (c[..., 1] << np.uint32(8)) | c[..., 0]


# ---------------------------------------------------------------- meshes
class Mesh:
    """Unlit triangle soup with per-vertex base colours. Winding: CCW seen from outside, i.e. the
    normal (b-a)x(c-a) points outward. Lighting is baked by .bake()."""

    def __init__(self):
        self._P, self._C, self._two = [], [], []

    def tri(self, a, b, c, col, out=None, two_sided=False):
        p = np.array([a, b, c], dtype=np.float64)[None]
        if out is not None:
            orient(p, out)
        col = np.asarray(col, dtype=np.float64)
        if col.ndim == 1:
            col = np.broadcast_to(col, (3, 3))
        self._P.append(p)
        self._C.append(col[None])
        self._two.append(np.array([two_sided]))

    def quad(self, a, b, c, d, col, out=None, two_sided=False):
        col = np.asarray(col, dtype=np.float64)
        if col.ndim == 2:  # per-corner colours
            self.tri(a, b, c, col[[0, 1, 2]], out, two_sided)
            self.tri(a, c, d, col[[0, 2, 3]], out, two_sided)
        else:
            self.tri(a, b, c, col, out, two_sided)
            self.tri(a, c, d, col, out, two_sided)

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

    def extend(self, other):
        self._P += other._P
        self._C += other._C
        self._two += other._two

    def arrays(self):
        if not self._P:
            return np.zeros((0, 3, 3)), np.zeros((0, 3, 3)), np.zeros(0, bool)
        P = np.concatenate(self._P)
        C = np.concatenate(self._C)
        T = np.concatenate(self._two)
        self._P, self._C, self._two = [P], [C], [T]
        return P, C, T

    def __len__(self):
        return sum(len(p) for p in self._P)

    def transformed(self, yaw_deg=0.0, tx=0.0, ty=0.0, tz=0.0, scale=1.0):
        """Rotate clockwise-from-above by yaw (compass convention: local -z 'front' faces the
        bearing yaw), scale, then translate."""
        P, C, T = self.arrays()
        th = math.radians(yaw_deg)
        c, s = math.cos(th), math.sin(th)
        x, y, z = P[..., 0] * scale, P[..., 1] * scale, P[..., 2] * scale
        Q = np.stack([x * c - z * s + tx, y + ty, x * s + z * c + tz], axis=-1)
        m = Mesh()
        m._P, m._C, m._two = [Q], [C.copy()], [T.copy()]
        return m

    def bake(self):
        """-> (P (n,3,3) float, colours (n,3) uint32 abgr) with lighting baked per face."""
        P, C, T = self.arrays()
        if len(P) == 0:
            return P, np.zeros((0, 3), np.uint32)
        s = np.empty(len(P))
        if (~T).any():
            s[~T] = shade(P[~T])
        if T.any():
            s[T] = shade(P[T], two_sided=True)
        return P, pack_abgr(C * s[:, None, None])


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
