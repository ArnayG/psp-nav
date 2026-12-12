"""Terrain for a 3D zone: heightfield (PNHF), the 8 m chunk terrain mesh and draping of flat
polygons onto it."""
import math
from copy import copy

import numpy as np
import shapely
from shapely.geometry import box

from zone_common import AMBIENT, DIFFUSE, SKY, SUN, earcut_polygon, pack_abgr

MESH_CELL = 8.0       # default terrain mesh grid (m); must be a multiple of the heightfield cell
                      # (zones may set terrain_mesh_m, e.g. 16 m for flat suburbs)
FLAT_EPS = 0.05       # cells whose diagonal crease is below this are draped with one square clip


class Terrain:
    def __init__(self, dem, proj, chunk_range, chunk_size, hf_cell=4.0, mesh_cell=MESH_CELL):
        self.proj, self.cs = proj, float(chunk_size)
        cx0, cz0, cx1, cz1 = chunk_range
        self.x0, self.z0 = cx0 * self.cs, cz0 * self.cs
        self.cell = float(hf_cell)
        self.nx = int(round((cx1 + 1 - cx0) * self.cs / self.cell)) + 1
        self.nz = int(round((cz1 + 1 - cz0) * self.cs / self.cell)) + 1
        self.y_ref = float(dem.sample(proj.lat0, proj.lon0))
        xs = self.x0 + np.arange(self.nx) * self.cell
        zs = self.z0 + np.arange(self.nz) * self.cell
        X, Z = np.meshgrid(xs, zs)
        lat, lon = proj.inv(X, Z)
        # quantise to the decimetres stored in height.bin so mesh, drape and app all agree
        self.hf = np.round((dem.sample(lat, lon) - self.y_ref) * 10.0) / 10.0     # (nz, nx)
        self._set_mesh_cell(mesh_cell)

    def with_mesh_cell(self, mesh_cell):
        terrain = copy(self)
        terrain._set_mesh_cell(mesh_cell)
        return terrain

    def _set_mesh_cell(self, mesh_cell):
        self.mc = float(mesh_cell)
        assert self.mc % self.cell == 0 and self.cs % self.mc == 0
        self.step = int(self.mc // self.cell)
        self.mh = self.hf[::self.step, ::self.step]                                 # mesh nodes
        self.mnx, self.mnz = self.mh.shape[1], self.mh.shape[0]

    # -------------------------------------------------- sampling
    def hf_bilinear(self, x, z):
        """Bilinear sample of the 4 m heightfield, exactly as the app does (edge clamped)."""
        fx = np.clip((np.asarray(x, float) - self.x0) / self.cell, 0, self.nx - 1.000001)
        fz = np.clip((np.asarray(z, float) - self.z0) / self.cell, 0, self.nz - 1.000001)
        ix, iz = np.floor(fx).astype(int), np.floor(fz).astype(int)
        u, v = fx - ix, fz - iz
        h = self.hf
        return ((h[iz, ix] * (1 - u) + h[iz, ix + 1] * u) * (1 - v)
                + (h[iz + 1, ix] * (1 - u) + h[iz + 1, ix + 1] * u) * v)

    def y_at(self, x, z):
        """Exact height of the rendered 8 m triangulated terrain surface."""
        fx = np.clip((np.asarray(x, float) - self.x0) / self.mc, 0, self.mnx - 1.000001)
        fz = np.clip((np.asarray(z, float) - self.z0) / self.mc, 0, self.mnz - 1.000001)
        i, j = np.floor(fx).astype(int), np.floor(fz).astype(int)
        u, v = fx - i, fz - j
        h = self.mh
        h00, h10, h01, h11 = h[j, i], h[j, i + 1], h[j + 1, i], h[j + 1, i + 1]
        return np.where(u >= v, h00 + u * (h10 - h00) + v * (h11 - h10),
                        h00 + v * (h01 - h00) + u * (h11 - h01))

    def min_under(self, geom):
        """Lowest rendered terrain height under a polygon (boundary vertices + interior samples)."""
        return float(self.heights_under(geom).min())

    def max_under(self, geom):
        """Highest rendered terrain height under a polygon (same samples as min_under)."""
        return float(self.heights_under(geom).max())

    def heights_under(self, geom):
        """Rendered terrain heights at a polygon's boundary vertices and an interior mesh-cell grid."""
        pts = [np.asarray(geom.exterior.coords)] if geom.geom_type == "Polygon" else \
            [np.asarray(g.exterior.coords) for g in geom.geoms]
        P = np.concatenate(pts)
        minx, minz, maxx, maxz = geom.bounds
        gx = np.arange(minx, maxx + self.mc, self.mc)
        gz = np.arange(minz, maxz + self.mc, self.mc)
        GX, GZ = np.meshgrid(gx, gz)
        inside = shapely.contains_xy(geom, GX.ravel(), GZ.ravel())
        xs = np.concatenate([P[:, 0], GX.ravel()[inside]])
        zs = np.concatenate([P[:, 1], GZ.ravel()[inside]])
        return self.y_at(xs, zs)

    # -------------------------------------------------- mesh
    def node_normals(self):
        h = self.mh
        gx = np.gradient(h, self.mc, axis=1)
        gz = np.gradient(h, self.mc, axis=0)
        n = np.stack([-gx, np.ones_like(h), -gz], axis=-1)
        return n / np.linalg.norm(n, axis=-1, keepdims=True)

    def node_colors(self, base_rgb):
        """base_rgb: (mnz, mnx, 3) landcover colours -> baked abgr per node (smooth shading)."""
        n = self.node_normals()
        d = n @ SUN
        s = AMBIENT + DIFFUSE * np.maximum(d, 0) + SKY * np.maximum(n[..., 1], 0)
        tint = 1.0 + np.clip(self.mh, -20, 80) * 0.0015      # slight brightening with height
        return pack_abgr(base_rgb * (s * tint)[..., None])

    def node_xz(self):
        xs = self.x0 + np.arange(self.mnx) * self.mc
        zs = self.z0 + np.arange(self.mnz) * self.mc
        return np.meshgrid(xs, zs)

    def chunk_mesh(self, cx, cz, node_abgr):
        """-> (verts (n,3) float, colours (n,) uint32) triangle list for chunk (cx, cz)."""
        k = int(self.cs // self.mc)
        i0 = int(round((cx * self.cs - self.x0) / self.mc))
        j0 = int(round((cz * self.cs - self.z0) / self.mc))
        ii, jj = np.meshgrid(np.arange(i0, i0 + k), np.arange(j0, j0 + k))
        ii, jj = ii.ravel(), jj.ravel()
        # two tris per cell along the (i,j)-(i+1,j+1) diagonal, CCW seen from above
        a = (jj, ii); b = (jj, ii + 1); c = (jj + 1, ii + 1); d = (jj + 1, ii)
        idx = [a, c, b, a, d, c]
        X = self.x0 + np.stack([t[1] for t in idx], axis=1) * self.mc
        Z = self.z0 + np.stack([t[0] for t in idx], axis=1) * self.mc
        Y = np.stack([self.mh[t] for t in idx], axis=1)
        C = np.stack([node_abgr[t] for t in idx], axis=1)
        V = np.stack([X, Y, Z], axis=-1).reshape(-1, 3)
        return V, C.reshape(-1)

    # -------------------------------------------------- draping
    def drape(self, geom, lift=0.15):
        """Split a flat polygon (xz) along the terrain mesh so every piece lies on one terrain
        plane, then lift it. -> (n,3,3) triangles, CCW from above."""
        if geom.geom_type == "GeometryCollection":
            # a clip can leave slivers as lines or points beside the polygons (Brandeis decals): only areas
            # drape, and GEOS refuses to overlay a mixed-dimension collection
            geom = shapely.union_all([g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
        if geom.is_empty:
            return np.zeros((0, 3, 3))
        minx, minz, maxx, maxz = geom.bounds
        i0 = max(0, int(math.floor((minx - self.x0) / self.mc)))
        i1 = min(self.mnx - 2, int(math.floor((maxx - self.x0) / self.mc)))
        j0 = max(0, int(math.floor((minz - self.z0) / self.mc)))
        j1 = min(self.mnz - 2, int(math.floor((maxz - self.z0) / self.mc)))
        if i1 < i0 or j1 < j0:
            return np.zeros((0, 3, 3))
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1))
        ii, jj = ii.ravel(), jj.ravel()
        xa = self.x0 + ii * self.mc; za = self.z0 + jj * self.mc
        xb, zb = xa + self.mc, za + self.mc
        cells = shapely.box(xa, za, xb, zb)
        shapely.prepare(geom)
        hit = shapely.intersects(geom, cells)
        if not hit.any():
            return np.zeros((0, 3, 3))
        ii, jj, xa, za, xb, zb, cells = ii[hit], jj[hit], xa[hit], za[hit], xb[hit], zb[hit], cells[hit]
        h = self.mh
        crease = np.abs(h[jj, ii] + h[jj + 1, ii + 1] - h[jj, ii + 1] - h[jj + 1, ii]) * 0.5
        interior = shapely.contains(geom, cells)
        split = ~(crease < FLAT_EPS)
        if split.any():
            repeats = 1 + split
            starts = np.cumsum(repeats) - repeats
            first = starts[split]
            second = first + 1
            clips = np.repeat(cells, repeats)
            # Upper-right (u>=v) and lower-left triangles of the cell, in the original order.
            corners = np.column_stack((xa[split], za[split], xb[split], zb[split]))
            x0, z0, x1, z1 = corners.T
            low = np.column_stack((x0, z0))
            high = np.column_stack((x1, z1))
            clips[first] = shapely.polygons(np.stack((low, np.column_stack((x1, z0)), high), axis=1))
            clips[second] = shapely.polygons(np.stack((low, high, np.column_stack((x0, z1))), axis=1))
            full = np.repeat(interior, repeats)
        else:
            starts = np.arange(len(cells))
            clips = cells
            full = interior

        tris = [[] for _ in clips]
        if full.any():
            # Fixed convex rings need no earcut call. Keep earcut's vertex and triangle order.
            valid = np.zeros(len(clips), dtype=bool)
            valid[full] = shapely.area(clips[full]) >= 0.01
            flat = ~split & valid[starts]
            flat_indices = starts[flat]
            rings = shapely.get_coordinates(clips[flat_indices]).reshape(-1, 5, 2)
            for idx, mesh in zip(flat_indices, rings[:, [[2, 3, 0], [2, 0, 1]]]):
                tris[idx].append(mesh)
            if split.any():
                for indices in (first, second):
                    indices = indices[valid[indices]]
                    rings = shapely.get_coordinates(clips[indices]).reshape(-1, 4, 2)
                    for idx, mesh in zip(indices, rings[:, [[1, 2, 0]]]):
                        tris[idx].append(mesh)
        boundary = np.flatnonzero(~full)
        if len(boundary):
            pieces = shapely.intersection(clips[boundary], geom, grid_size=0.01)
            parts, indices = shapely.get_parts(pieces, return_index=True)
            keep = (shapely.get_type_id(parts) == shapely.GeometryType.POLYGON) & (shapely.area(parts) >= 0.01)
            for idx, polygon in zip(boundary[indices[keep]], parts[keep]):
                mesh = earcut_polygon(polygon)
                if len(mesh):
                    tris[idx].append(mesh)
        ordered = [mesh for group in tris for mesh in group]
        if not ordered:
            return np.zeros((0, 3, 3))
        T = np.concatenate(ordered)
        y = self.y_at(T[..., 0], T[..., 1]) + lift
        P = np.stack([T[..., 0], y, T[..., 1]], axis=-1)
        # CCW from above: normal must point +y
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = n[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        return P
