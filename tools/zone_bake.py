"""Build-time baked lighting for a 3D zone (workstream S3): ambient occlusion and sun shadows folded into the
vertex colours of the finished chunks, so the PSP's fixed-function GE draws them for free.

The bake runs on the final chunk submeshes, whatever made them (extruded OSM buildings, hand landmark models,
imported dataset meshes, trees, props, draped ground), just before they are encoded:

1. Occluder heightmaps (`cell_m`, default 0.5 m) are rasterised from the near geometry of every chunk:
   `H` (buildings, landmarks, props: walls included), `R` (their non-vertical faces only: roofs, eaves, arcade
   ceilings) and `T` (tree canopies).
2. Sun shadow maps: `S(c) = max_t H(c + t u) - t tan(elevation)` along the bake sun (zone_common.SUN), so a
   point at height y is in shadow when y < S. Trees shadow through `T` at `tree_shadow` strength (leaves let
   light through).
3. Per vertex: the shadow test (offset along the normal, so walls don't shadow themselves), a horizon scan of
   `H` in 8 directions out to 18 m (sky visibility: contact darkening at wall bases, courtyards, narrow lanes),
   a cover test on `R` (under eaves, arcades and porches) and on `T` (under tree canopies), and a contact term
   for walls near the ground.
4. The vertex colour is scaled by new_light / old_light, where old_light is zone_common.shade()'s model for the
   same normal and new_light is the same model with the ambient term occluded and the direct term shadowed.
   Shadowed light leans slightly blue (sky light). Water, lit windows and emissive overlays are untouched.

The terrain and near ground paint have few vertices (an 8 m grid plus polygon edges), so `ground_cut` splits
near ground triangles along the outlines of building shadows (crisp shadows on lawns and paths), within the
chunk's spare triangle budget. Penumbrae are left to vertex interpolation.

Per zone, opt-in: `baked_lighting: true` or a mapping of the knobs below in the zone's regions.yaml entry or
campus yaml (docs/PIPELINE.md "Baked lighting"). Without it the pack is byte-identical to before.
"""
import math
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import shared_memory

import numpy as np

import pnfmt as F
import zone_common
from zone_common import AMBIENT, DIFFUSE, SKY

DEFAULTS = {
    "cell_m": 0.5,          # occluder heightmap resolution
    "ao": 0.55,             # how much of the ambient term occlusion can take away from the ground (0..1)
    "wall_ao": 0.4,         # the same for walls and props
    "roof_ao": 0.25,        # the same for roofs (they see the sky; the scan sees their own slope)
    "tree_ao": 0.45,        # the same for tree canopies (solid occluders only)
    "cover": 0.68,          # ambient left under a roof or arcade (fully covered; sandstone bounce keeps it warm)
    "canopy_cover": 0.78,   # ambient left under a tree canopy
    "contact": 0.22,        # extra darkening of walls at ground contact
    "contact_m": 1.4,       # its falloff height
    "tree_shadow": 0.62,    # sun blocked by a canopy (1 = as dark as a building shadow)
    "wall_sun": 0.0,        # cast sun shadows on walls (0 = none: AO, eave cover and contact only). Long facades
                            # are a few coarse quads or zigzag strips, and a per-vertex shadow edge across them
                            # lerps into sawtooth patches (walk-QA, Lagunita and the dorms), so walls stay smooth
    "shadow_tint": [0.97, 0.99, 1.03],   # shadowed light is sky light: a little bluer
    "min_factor": 0.42,
    "ground_cut": True,     # split near ground along building shadow outlines
    "ground_cut_max": 600,  # at most this many added triangles per chunk (and never past its near cap)
    "ground_cut_simplify": 1.0,   # shadow outline simplification (m): fewer outline vertices, fewer cut triangles
    "ground_cut_min_m2": 4.0,     # smaller shadow patches keep the vertex lerp
    "ground_cut_trees": True,     # cut tree shadows too (not only buildings, landmarks and props)
    "far": True,            # also bake lod 2 stand-ins (keeps the near/far switch from popping)
    "dedupe_walls": True,   # drop coincident back-to-back wall faces (they z-fight in a sawtooth; see back_to_back)
}

SOLID_KINDS = (F.SUB_BUILDING, F.SUB_LANDMARK, F.SUB_PROP)
GROUND_KINDS = (F.SUB_TERRAIN, F.SUB_GROUND)
BAKED_KINDS = SOLID_KINDS + GROUND_KINDS + (F.SUB_TREE,)
CLS_GROUND, CLS_SOLID, CLS_TREE = 0, 1, 2

DIRS = np.array([(math.cos(a), math.sin(a)) for a in np.arange(8) * math.pi / 4])
SCAN_D = np.array([0.75, 1.5, 3.0, 5.0, 8.0, 12.0, 18.0])       # ground
# Walls, roofs and props start past the eaves, cornices and pilasters of their own building: a heightmap sees an
# overhang as a solid column down to the ground, so a scan from under it would black out the whole facade.
SCAN_D_SOLID = np.array([2.0, 3.0, 5.0, 8.0, 12.0, 18.0])
SUN_OFF_SOLID = 1.5     # the same reason for the sun test (an eave narrower than this shades only via `eave`)
EAVE_M = 1.5            # wall vertices up to this far below an overhang darken toward it


def config(zone_cfg):
    """The zone's `baked_lighting` knobs merged over DEFAULTS, or None when the zone does not opt in."""
    v = (zone_cfg or {}).get("baked_lighting")
    if not v:
        return None
    out = dict(DEFAULTS)
    if isinstance(v, dict):
        unknown = set(v) - set(DEFAULTS)
        if unknown:
            raise ValueError(f"baked_lighting: unknown keys {sorted(unknown)}")
        out.update(v)
    return out


# ------------------------------------------------------------------ heightmaps
class Grid:
    """A float32 max-heightmap over the xz box (x0, z0) .. (x0 + nx*cell, z0 + nz*cell); -1e4 = empty."""
    EMPTY = -1.0e4

    def __init__(self, x0, z0, nx, nz, cell, data=None):
        self.x0, self.z0, self.nx, self.nz, self.cell = float(x0), float(z0), int(nx), int(nz), float(cell)
        self.a = np.full((self.nz, self.nx), self.EMPTY, np.float32) if data is None else data

    def index(self, x, z):
        i = np.floor((np.asarray(x) - self.x0) / self.cell).astype(np.int64)
        j = np.floor((np.asarray(z) - self.z0) / self.cell).astype(np.int64)
        ok = (i >= 0) & (i < self.nx) & (j >= 0) & (j < self.nz)
        return np.clip(i, 0, self.nx - 1), np.clip(j, 0, self.nz - 1), ok

    def sample(self, x, z):
        i, j, ok = self.index(x, z)
        return np.where(ok, self.a[j, i], self.EMPTY)

    def splat(self, x, z, y):
        i, j, ok = self.index(x, z)
        lin = (j * self.nx + i)[ok]
        flat = self.a.reshape(-1)
        np.maximum.at(flat, lin, np.asarray(y, np.float32)[ok])


_LEVELS = np.array([1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256])


def tri_samples(P, step):
    """Points covering each triangle of P (n,3,3) at about `step` spacing (vertices and edges included)."""
    if not len(P):
        return np.zeros((0, 3))
    e = np.max(np.linalg.norm(P[:, [1, 2, 0]] - P, axis=2), axis=1)
    k = _LEVELS[np.minimum(np.searchsorted(_LEVELS, np.ceil(e / step)), len(_LEVELS) - 1)]
    out = []
    for lv in np.unique(k):
        sel = P[k == lv]
        i, j = np.meshgrid(np.arange(lv + 1), np.arange(lv + 1))
        keep = i + j <= lv
        u, v = i[keep] / lv, j[keep] / lv                                   # (m,)
        a, b, c = sel[:, 0], sel[:, 1], sel[:, 2]
        pts = a[:, None] + (b - a)[:, None] * u[None, :, None] + (c - a)[:, None] * v[None, :, None]
        out.append(pts.reshape(-1, 3))
    return np.concatenate(out)


def shadow_map(H, sun, skip_self=True, floor=None):
    """S(c) = max over t >= 1 cell of H(c + t u) - t |u| tan(el): heights below S at c are in the sun's shadow."""
    a = H.a
    S = np.full_like(a, Grid.EMPTY)
    ux, uz = sun[0], sun[2]
    horiz = math.hypot(ux, uz)
    if horiz < 1e-6:
        return Grid(H.x0, H.z0, H.nx, H.nz, H.cell, S)
    ux, uz = ux / horiz, uz / horiz
    tan_el = sun[1] / horiz
    occ = a > Grid.EMPTY / 2
    if not occ.any():
        return Grid(H.x0, H.z0, H.nx, H.nz, H.cell, S)
    rise = float(a[occ].max() - (a[occ].min() if floor is None else min(floor, a[occ].min())))
    kmax = int(math.ceil(rise / tan_el / H.cell)) + 2
    done = set()
    for k in range(1 if skip_self else 0, kmax + 1):
        dx, dz = int(round(k * ux)), int(round(k * uz))
        if (dx, dz) in done:
            continue
        done.add((dx, dz))
        drop = np.float32(math.hypot(dx, dz) * H.cell * tan_el)
        # S[j, i] = max(S[j, i], a[j + dz, i + dx] - drop)
        js, je = max(0, -dz), min(H.nz, H.nz - dz)
        is_, ie = max(0, -dx), min(H.nx, H.nx - dx)
        if je <= js or ie <= is_:
            continue
        np.maximum(S[js:je, is_:ie], a[js + dz:je + dz, is_ + dx:ie + dx] - drop, out=S[js:je, is_:ie])
    return Grid(H.x0, H.z0, H.nx, H.nz, H.cell, S)


def erode(G, r=1):
    """min over a (2r+1)^2 neighbourhood: the cover test for ground points ignores roof edges flush with walls."""
    a = G.a
    out = a.copy()
    for dz in range(-r, r + 1):
        for dx in range(-r, r + 1):
            sh = np.full_like(a, Grid.EMPTY)
            js, je = max(0, -dz), min(G.nz, G.nz - dz)
            is_, ie = max(0, -dx), min(G.nx, G.nx - dx)
            sh[js:je, is_:ie] = a[js + dz:je + dz, is_ + dx:ie + dx]
            np.minimum(out, sh, out=out)
    return Grid(G.x0, G.z0, G.nx, G.nz, G.cell, out)


# ------------------------------------------------------------------ per-vertex lighting
def _open_up(t):          # cosine-weighted sky share above horizon angle a (tan t) for an up-facing point
    return 1.0 / (1.0 + t * t)                      # cos^2 a


def _open_wall(t):        # the same for a vertical face looking along the direction
    a = np.arctan(t)
    return (math.pi / 2 - a - np.sin(a) * np.cos(a)) / (math.pi / 2)


class Maps:
    """The baked occluder maps; picklable by name through shared memory for the worker processes."""
    NAMES = ("H", "R", "Re", "T", "S", "ST")

    def __init__(self, grids, cfg, sun):
        self.g, self.cfg, self.sun = grids, cfg, np.asarray(sun, np.float64)
        self.debug = None            # a dict: light() stores its terms there (tests, tuning)

    def light(self, V, N, cls, ground_y, nudge=None):
        """Vertices V (m,3), unit normals N (m,3), class per vertex, terrain y under each -> (m,3) RGB factor.
        nudge (m,3): extra offset of the sun test (cut shadow outlines), or None."""
        cfg, g = self.cfg, self.g
        H, R, Re, T, S, ST = (g[k] for k in self.NAMES)
        m = len(V)
        ny = N[:, 1]
        wall = np.abs(ny) < 0.5
        ground = cls == CLS_GROUND
        tree = cls == CLS_TREE
        above = V[:, 1] - ground_y
        roof = (cls == CLS_SOLID) & (ny >= 0.5) & (above > 2.0)

        # ---- sun: offset along the normal (walls), straight up (ground); `nudge` moves cut-outline vertices
        # into their own piece so the shadow edge is a step
        off = np.where(ground[:, None], np.array([0.0, 0.25, 0.0]),
                       N * np.where(wall, SUN_OFF_SOLID, 0.6)[:, None] + np.array([0.0, 0.05, 0.0]))
        Q = V + off if nudge is None else V + off + nudge
        soft = 0.35
        vis_solid = np.clip((Q[:, 1] - S.sample(Q[:, 0], Q[:, 2])) / soft + 0.5, 0.0, 1.0)
        vis_tree = np.clip((Q[:, 1] - ST.sample(Q[:, 0], Q[:, 2])) / soft + 0.5, 0.0, 1.0)
        vis_tree = np.where(tree, 1.0, vis_tree)          # canopies don't shadow canopies (their own crown)
        sunvis = vis_solid * (1.0 - cfg["tree_shadow"] * (1.0 - vis_tree))
        solid_wall = wall & ~tree & ~ground
        sunvis = np.where(solid_wall, 1.0 - cfg["wall_sun"] * (1.0 - sunvis), sunvis)

        # ---- sky visibility: horizon scan of H in 8 directions
        Qa = V + np.where(ground[:, None], np.array([0.0, 0.2, 0.0]), N * 0.3)
        tmax = np.zeros((m, 8))
        for k, (dx, dz) in enumerate(DIRS):
            best = np.zeros(m)
            for d, ds in zip(SCAN_D, np.r_[SCAN_D_SOLID, SCAN_D_SOLID[-1]]):
                dd = np.where(ground, d, ds)
                h = H.sample(Qa[:, 0] + dx * dd, Qa[:, 2] + dz * dd)
                np.maximum(best, (h - Qa[:, 1]) / dd, out=best)
            tmax[:, k] = best
        nh = N[:, [0, 2]]
        nl = np.linalg.norm(nh, axis=1, keepdims=True)
        nh = np.where(nl > 1e-6, nh / np.maximum(nl, 1e-6), 0.0)
        w = np.maximum(nh @ DIRS.T, 0.0)                                   # (m,8) facing weights
        ws = w.sum(axis=1)
        o_wall = np.where(ws > 1e-6, (w * _open_wall(tmax)).sum(axis=1) / np.maximum(ws, 1e-6), 1.0)
        o_up = _open_up(tmax).mean(axis=1)
        up = np.clip(ny, 0.0, 1.0)
        ao = up * o_up + (1.0 - up) * o_wall
        strength = np.where(roof, cfg["roof_ao"], np.where(tree, cfg["tree_ao"], np.where(ground, cfg["ao"], cfg["wall_ao"])))
        amb = 1.0 - strength * (1.0 - ao)

        # ---- cover: eaves, arcades, porches (roof map) and tree canopies
        near = V + N * 0.75          # past the cell a flush roof edge rasterises into
        gap = R.sample(near[:, 0], near[:, 2]) - V[:, 1]
        cov_w = np.where(gap > 0.1, np.clip(1.0 - gap / EAVE_M, 0.0, 1.0), 0.0) * 0.6
        cov_g = (Re.sample(V[:, 0], V[:, 2]) > V[:, 1] + 0.5).astype(np.float64)
        cov = np.where(ground, cov_g, np.where(roof | tree, 0.0, cov_w))
        amb *= 1.0 - (1.0 - cfg["cover"]) * cov
        sunvis = sunvis * (1.0 - cov)
        canopy = (T.sample(V[:, 0], V[:, 2]) > V[:, 1] + 1.0) & ~tree
        amb *= np.where(canopy, cfg["canopy_cover"], 1.0)

        # ---- contact: walls (and props) close to the ground
        contact = np.where(wall & ~tree, 1.0 - cfg["contact"] * np.exp(-np.clip(above, 0.0, None) / cfg["contact_m"]), 1.0)
        amb *= contact

        # ---- relight against zone_common.shade()'s model for the same normal
        d = np.maximum(N @ self.sun, 0.0)
        sky = SKY * np.maximum(ny, 0.0)
        old = AMBIENT + DIFFUSE * d + sky
        if zone_common.AMBIENT_FLOOR is not None:
            old = np.maximum(old, zone_common.AMBIENT_FLOOR)
        new = AMBIENT * amb + DIFFUSE * d * sunvis + sky * amb
        if self.debug is not None:
            self.debug.update(sunvis=sunvis, ao=ao, amb=amb, cov=cov, canopy=canopy, contact=contact, vis_solid=vis_solid,
                              vis_tree=vis_tree, old=old, new=new)
        f = np.clip(new / old, cfg["min_factor"], 1.0)
        shadowed = np.clip(1.0 - (new / old), 0.0, 1.0)                    # how much light was taken away
        tint = 1.0 + shadowed[:, None] * (np.asarray(cfg["shadow_tint"]) - 1.0)
        return f[:, None] * tint


def _normals(P):
    return zone_common.tri_normals(P)


def chunk_factors(maps, items, terrain_y):
    """items: [(P (n,3,3), cls)] -> [(n,3,3) RGB factors] in the same order. Vertices that coincide (same
    position, normal and class) are lit once."""
    if not items:
        return []
    Vs, Ns, Cs, Ds, sizes = [], [], [], [], []
    for it in items:
        P, cls = it[0], it[1]
        nudge = it[2] if len(it) > 2 else None
        n = _normals(P)
        Vs.append(P.reshape(-1, 3))
        Ns.append(np.repeat(n, 3, axis=0))
        Cs.append(np.full(3 * len(P), cls, np.int8))
        Ds.append(np.zeros((3 * len(P), 3)) if nudge is None else np.asarray(nudge, np.float64).reshape(-1, 3))
        sizes.append(len(P))
    V, N, C, D = np.concatenate(Vs), np.concatenate(Ns), np.concatenate(Cs), np.concatenate(Ds)
    key = np.concatenate([np.round(V * 50.0), np.round(N * 20.0), C[:, None].astype(np.float64),
                          np.round(D * 50.0)], axis=1)
    uq, inv = np.unique(key, axis=0, return_inverse=True)
    first = np.zeros(len(uq), np.int64)
    first[inv[::-1]] = np.arange(len(V))[::-1]
    Vu, Nu, Cu, Du = V[first], N[first], C[first], D[first]
    fu = maps.light(Vu, Nu, Cu, terrain_y(Vu[:, 0], Vu[:, 2]), nudge=Du)
    f = fu[inv.reshape(-1)].astype(np.float32)
    out, at = [], 0
    for s in sizes:
        out.append(f[at:at + 3 * s].reshape(s, 3, 3))
        at += 3 * s
    return out


def unhide(maps, P, f, depth=2.5):
    """Ground vertices hidden inside a building (the terrain grid runs on under footprints) would smear their
    darkness up to a grid cell out onto the visible ground: in a triangle with both, the hidden corners take
    the mean factor of the visible ones."""
    V = P.reshape(-1, 3)
    hidden = (maps.g["Re"].sample(V[:, 0], V[:, 2]) > V[:, 1] + depth).reshape(-1, 3)
    mixed = hidden.any(axis=1) & ~hidden.all(axis=1)
    if not mixed.any():
        return f
    f = f.copy()
    vis = ~hidden[mixed]
    fm = f[mixed]
    mean = (fm * vis[..., None]).sum(axis=1) / vis.sum(axis=1)[:, None]
    fm[~vis] = np.repeat(mean[:, None, :], 3, axis=1)[~vis]
    f[mixed] = fm
    return f


def scale_abgr(C, f):
    """abgr (n,3) uint32 times per-vertex RGB factors (n,3,3) -> abgr (alpha kept)."""
    C = np.asarray(C, np.uint32).reshape(-1, 3)
    rgb = np.stack([(C >> s) & 255 for s in (0, 8, 16)], axis=-1).astype(np.float32)
    rgb = np.clip(np.rint(rgb * f), 0, 255).astype(np.uint32)
    return (C & np.uint32(0xFF000000)) | (rgb[..., 2] << 16) | (rgb[..., 1] << 8) | rgb[..., 0]


# ------------------------------------------------------------------ ground cut along building shadows
def shadow_polygons(maps, cb, ground_y_fn, simplify=1.0, min_area=4.0, trees=True):
    """Building and tree shadow outlines on the ground in chunk box cb (shapely polygon or None): cells whose ground is
    under S, traced with contourpy at the half level and simplified."""
    import contourpy
    import shapely
    from shapely.geometry import Polygon
    S = maps.g["S"]
    x0, z0, x1, z1 = cb.bounds
    i0, j0, _ = S.index(x0 - 2, z0 - 2)
    i1, j1, _ = S.index(x1 + 2, z1 + 2)
    if i1 - i0 < 2 or j1 - j0 < 2:
        return None
    xs = S.x0 + (np.arange(i0, i1 + 1) + 0.5) * S.cell
    zs = S.z0 + (np.arange(j0, j1 + 1) + 0.5) * S.cell
    X, Z = np.meshgrid(xs, zs)
    gy = ground_y_fn(X, Z) + 0.25
    under = S.a[j0:j1 + 1, i0:i1 + 1] - gy
    if trees:
        under = np.maximum(under, maps.g["ST"].a[j0:j1 + 1, i0:i1 + 1] - gy)
    H = maps.g["H"].a[j0:j1 + 1, i0:i1 + 1]
    field = np.clip(under, -1.0, 1.0)
    field[H > Grid.EMPTY / 2] = 1.0           # under the building itself: merge with the shadow (no ground drawn)
    if field.max() <= 0:
        return None
    gen = contourpy.contour_generator(xs, zs, field, fill_type=contourpy.FillType.OuterOffset)
    polys = []
    pts, offs = gen.filled(0.0, 2.0)
    for p, o in zip(pts, offs):
        rings = [p[o[k]:o[k + 1]] for k in range(len(o) - 1)]
        rings = [r for r in rings if len(r) >= 4]
        if not rings:
            continue
        g = Polygon(rings[0], rings[1:]).buffer(0)
        if not g.is_empty and g.area >= min_area:
            polys.append(g)
    if not polys:
        return None
    geom = shapely.union_all(polys).simplify(simplify).buffer(0)
    geom = geom.intersection(cb)
    return None if geom.is_empty else geom


def cut_ground(P, C, UV, geom, budget, side_in=None):
    """Split triangles P (n,3,3) (with colours (n,3) abgr and optional UVs (n,3,2)) along the outline of
    geom, biggest triangles first, while the added count stays within `budget`. Pieces are re-triangulated in
    the triangle's own plane, colours and UVs interpolated linearly.
    side_in: the side labels of an earlier cut, carried over for the triangles this one keeps.
    -> (P, C, UV, side (n,) int8: -1 untouched, 0 in the shadow, 1 outside, added) or None when it would add more than `budget` triangles."""
    import shapely
    from zone_common import earcut_polygon
    if geom is None or not len(P) or budget <= 0:
        return None
    tris = shapely.polygons(P[:, :, [0, 2]])
    bd = geom.boundary
    shapely.prepare(bd)
    area = shapely.area(tris)
    hit = np.flatnonzero(shapely.intersects(tris, bd) & (area > 0.02))
    if not len(hit):
        return None
    hit = hit[np.argsort(-area[hit], kind="stable")]     # the biggest triangles smear a shadow edge the most
    inside = shapely.intersection(tris[hit], geom, grid_size=0.01)
    outside = shapely.difference(tris[hit], geom, grid_size=0.01)
    newP, newC, newUV, newS, drop = [], [], [], [], []
    added = 0
    rgb = np.stack([(C >> s) & 255 for s in (0, 8, 16, 24)], axis=-1).astype(np.float64)
    for t, a, b in zip(hit, inside, outside):
        pieces, sides = [], []
        for side, g in ((0, a), (1, b)):
            for poly in shapely.get_parts(g):
                if poly.geom_type == "Polygon" and poly.area > 1e-3:
                    tri_xz = earcut_polygon(poly)
                    if len(tri_xz):
                        pieces.append(tri_xz)
                        sides.append(np.full(len(tri_xz), side, np.int8))
        if not pieces:
            continue
        xz = np.concatenate(pieces)                                         # (k,3,2)
        tri = P[t]
        # barycentric weights in the xz projection of the source triangle
        a2, b2, c2 = tri[0, [0, 2]], tri[1, [0, 2]], tri[2, [0, 2]]
        M = np.array([b2 - a2, c2 - a2]).T
        det = np.linalg.det(M)
        if abs(det) < 1e-9:
            continue
        uv = np.linalg.solve(M, (xz - a2).reshape(-1, 2).T).T.reshape(-1, 3, 2)
        w = np.stack([1 - uv[..., 0] - uv[..., 1], uv[..., 0], uv[..., 1]], axis=-1)   # (k,3,3)
        w = np.clip(w, 0.0, 1.0)
        w /= w.sum(axis=-1, keepdims=True)
        np_ = np.einsum("kvi,ic->kvc", w, tri)
        # keep the source winding (earcut gives CCW in xz; flip where it disagrees)
        n0 = np.cross(tri[1] - tri[0], tri[2] - tri[0])[1]
        nk = np.cross(np_[:, 1] - np_[:, 0], np_[:, 2] - np_[:, 0])[:, 1]
        flip = np.sign(nk) != np.sign(n0)
        np_[flip] = np_[flip][:, [0, 2, 1]]
        w[flip] = w[flip][:, [0, 2, 1]]
        if added + len(np_) - 1 > budget:
            continue                                       # over budget: this one keeps the vertex lerp
        added += len(np_) - 1
        newP.append(np_)
        newS.append(np.concatenate(sides))
        cc = np.einsum("kvi,ic->kvc", w, rgb[t])
        cc = np.clip(np.rint(cc), 0, 255).astype(np.uint32)
        newC.append(cc[..., 0] | (cc[..., 1] << 8) | (cc[..., 2] << 16) | (cc[..., 3] << 24))
        if UV is not None:
            newUV.append(np.einsum("kvi,ic->kvc", w, UV[t]))
        drop.append(t)
    if not drop:
        return None
    keep = np.ones(len(P), bool)
    keep[drop] = False
    P2 = np.concatenate([P[keep]] + newP)
    C2 = np.concatenate([C[keep]] + newC)
    UV2 = np.concatenate([UV[keep]] + newUV) if UV is not None else None
    kept = np.full(int(keep.sum()), -1, np.int8) if side_in is None else side_in[keep]
    S2 = np.concatenate([kept] + newS)
    return P2, C2, UV2, S2, added


# ------------------------------------------------------------------ zone pass
_W = {}


def _attach(spec, cfg, sun, terrain):
    for name, (shm_name, shape, x0, z0, cell) in spec.items():
        shm = shared_memory.SharedMemory(name=shm_name)
        _W.setdefault("shm", []).append(shm)
        a = np.ndarray(shape, np.float32, buffer=shm.buf)
        _W[name] = Grid(x0, z0, shape[1], shape[0], cell, a)
    _W["maps"] = Maps({k: _W[k] for k in Maps.NAMES}, cfg, sun)
    _W["terrain"] = terrain


def back_to_back(maps, walls, sun, cover_min=0.95):
    """Coincident wall faces with opposite normals (party walls, building parts on their outline, dataset shells)
    z-fight in a sawtooth with culling off, and the bake makes their two colours differ more. walls: [(P (n,3,3),
    normals (n,3))] of one LOD -> [bool (n,) drop masks]. A face is dropped when opposite faces in its plane cover
    it; of a pair the one facing into the building mass goes (else the one turned from the sun), so the kept
    face keeps the colour of the side people see."""
    import shapely
    if not walls:
        return []
    P = np.concatenate([w[0] for w in walls])
    N = np.concatenate([w[1] for w in walls])
    sizes = [len(w[0]) for w in walls]
    drop = np.zeros(len(P), bool)
    vert = np.abs(N[:, 1]) < 0.3
    if vert.sum() < 2:
        return np.split(drop, np.cumsum(sizes)[:-1])
    idx = np.flatnonzero(vert)
    n = N[idx]
    flip = (n[:, 0] < -1e-6) | ((np.abs(n[:, 0]) <= 1e-6) & (n[:, 2] < 0))
    cn = np.where(flip[:, None], -n, n)                       # canonical plane normal
    c = P[idx].mean(axis=1)
    d = (cn * c).sum(axis=1)
    ang = np.round(np.arctan2(cn[:, 2], cn[:, 0]) / 0.02).astype(np.int64)
    db = np.floor(d / 0.04).astype(np.int64)
    bins = {}
    for j, key in enumerate(zip(ang.tolist(), db.tolist())):
        bins.setdefault(key, []).append(j)
    Re = maps.g["Re"]
    def enclosed(cc, nn):
        a = Re.sample(cc[:, 0] + nn[:, 0], cc[:, 2] + nn[:, 2]) > cc[:, 1] + 0.3
        b = Re.sample(cc[:, 0] + 2 * nn[:, 0], cc[:, 2] + 2 * nn[:, 2]) > cc[:, 1] + 0.3
        return a & b
    enc = enclosed(c, n)
    score = n @ np.asarray(sun, np.float64) + 1e-3 * (n @ np.array([0.6, 0.0, 0.8]))
    u = np.stack([-cn[:, 2], np.zeros(len(cn)), cn[:, 0]], axis=1)       # in-plane horizontal axis
    for (a_, b_), js in bins.items():
        cand = [k for da in (-1, 0, 1) for dd in (-1, 0, 1) for k in bins.get((a_ + da, b_ + dd), ())]
        if len(cand) < 2:
            continue
        cand = np.array(sorted(set(cand)))
        for j in js:
            opp = cand[((n[cand] @ n[j]) < -0.995) & (np.abs(d[cand] - d[j]) < 0.03)]
            if not len(opp):
                continue
            uj = u[j]
            tri = lambda k: shapely.Polygon([(p @ uj, p[1]) for p in P[idx[k]]])
            A = tri(j)
            if not A.is_valid or A.area < 1e-4:
                continue
            polys = [tri(k) for k in opp]
            ov = np.array([A.intersection(q).area if q.is_valid else 0.0 for q in polys])
            if ov.max() <= 0.0 or shapely.union_all([q for q, o in zip(polys, ov) if o > 0]).intersection(A).area \
                    < cover_min * A.area:
                continue
            m = opp[int(np.argmax(ov))]
            if (enc[j] and not enc[m]) or (enc[j] == enc[m] and score[j] < score[m]):
                drop[idx[j]] = True
    return np.split(drop, np.cumsum(sizes)[:-1])


def _cls(kind):
    return CLS_GROUND if kind in GROUND_KINDS else CLS_TREE if kind == F.SUB_TREE else CLS_SOLID


def _bake_task(task):
    """One chunk: (key, [(index, kind, lod, P, C, UV|None)], cut budget, chunk box) -> replacements."""
    key, entries, budget, cb_bounds = task
    maps, terrain = _W["maps"], _W["terrain"]
    cfg = maps.cfg
    geo = {idx: [P, C, UV, None] for idx, kind, lod, P, C, UV in entries}
    dropped = 0
    if cfg["dedupe_walls"]:
        for lod in sorted({e[2] for e in entries if e[1] in SOLID_KINDS}):
            group = [e for e in entries if e[1] in SOLID_KINDS and e[2] == lod]
            masks = back_to_back(maps, [(e[3], _normals(e[3])) for e in group], maps.sun)
            for e, mk in zip(group, masks):
                if mk.any():
                    P, C, UV, side = geo[e[0]]
                    geo[e[0]] = [P[~mk], C[~mk], None if UV is None else np.asarray(UV)[~mk], side]
                    dropped += int(mk.sum())
    added = 0
    outlines = {}
    if cfg["ground_cut"] and budget > 0:
        import shapely
        from shapely.geometry import box
        cb = box(*cb_bounds)
        args = (terrain.y_at, cfg["ground_cut_simplify"], cfg["ground_cut_min_m2"])
        g_bld = shadow_polygons(maps, cb, *args, trees=False)
        passes = [g_bld]
        if cfg["ground_cut_trees"]:          # tree shadows get what the building shadows leave of the budget
            g_all = shadow_polygons(maps, cb, *args, trees=True)
            if g_all is not None:
                passes.append(g_all if g_bld is None else g_all.difference(g_bld.buffer(0.05)))
        # paint first (it is what shows), biggest submesh first; the terrain only where no paint covers it
        paint = [e for e in entries if e[1] == F.SUB_GROUND and e[2] == 1]
        terr = [e for e in entries if e[1] == F.SUB_TERRAIN and e[2] == 1]
        order = sorted(paint, key=lambda e: -len(e[3])) + sorted(terr, key=lambda e: -len(e[3]))
        cover = None
        for geom in passes:
            if geom is None or geom.is_empty:
                continue
            geom_t = None
            for idx, kind, lod, _, _, _ in order:
                left = min(budget, cfg["ground_cut_max"]) - added
                if left <= 0:
                    break
                g = geom
                if kind == F.SUB_TERRAIN and paint:
                    if cover is None:
                        cover = shapely.union_all(shapely.polygons(np.concatenate([e[3] for e in paint])[:, :, [0, 2]]),
                                                  grid_size=0.01).buffer(0.05)
                    if geom_t is None:
                        geom_t = geom.difference(cover)
                    g = geom_t
                    if g.is_empty:
                        continue
                P, C, UV, side = geo[idx]
                r = cut_ground(P, C, UV, g, left, side_in=side)
                if r is None:
                    continue
                P2, C2, UV2, side2, n_add = r
                added += n_add
                geo[idx] = [P2, C2, UV2, side2]
                outlines[idx] = g.boundary if idx not in outlines else outlines[idx].union(g.boundary)
    items = []
    for idx, kind, lod, _, _, _ in entries:
        P, C, UV, side = geo[idx]
        nudge = None
        outline = outlines.get(idx)
        if side is not None and outline is not None:
            # vertices on the shadow outline sample the sun a little inside their own piece: a crisp edge
            import shapely
            V = P.reshape(-1, 3)
            on = (shapely.distance(shapely.points(V[:, 0], V[:, 2]), outline) < 0.05) & (np.repeat(side, 3) >= 0)
            to_c = np.repeat(P.mean(axis=1), 3, axis=0) - V
            to_c[:, 1] = 0.0
            ln = np.linalg.norm(to_c, axis=1, keepdims=True)
            nudge = np.where(on[:, None], to_c / np.maximum(ln, 1e-6) * np.minimum(0.3, ln * 0.5), 0.0)
        items.append((P, _cls(kind), nudge))
    facs = chunk_factors(maps, items, terrain.y_at)
    out = {}
    for (idx, kind, lod, _, _, _), f in zip(entries, facs):
        P, C, UV, _ = geo[idx]
        if kind in GROUND_KINDS:
            f = unhide(maps, P, f)
        out[idx] = [P, scale_abgr(C, f), UV]
    return key, out, (added, dropped)


class Baker:
    """Collects the finished chunks, bakes them in parallel and hands the submeshes back."""

    def __init__(self, cfg, sun=None, log=print):
        self.cfg, self.log = cfg, log
        self.sun = np.asarray(zone_common.SUN if sun is None else sun, np.float64)

    def build_maps(self, chunks):
        """chunks: {key: (subs, tex)} -> the occluder and shadow grids."""
        cell = float(self.cfg["cell_m"])
        solid, roofs, canopy = [], [], []
        for subs, tex in chunks.values():
            for sm in list(subs) + [(t[0], t[1], t[2], 1) for t in tex]:
                kind, P, lod = sm[0], sm[1], sm[3]
                if lod == 2 or not len(P):
                    continue
                P = np.asarray(P, np.float64).reshape(-1, 3, 3)
                if kind in SOLID_KINDS:
                    solid.append(P)
                elif kind == F.SUB_TREE:
                    canopy.append(P)
        allP = solid + canopy
        if not allP:
            return None
        V = np.concatenate([p.reshape(-1, 3) for p in allP])
        x0, z0 = V[:, 0].min() - 20, V[:, 2].min() - 20
        x1, z1 = V[:, 0].max() + 20, V[:, 2].max() + 20
        nx, nz = int(math.ceil((x1 - x0) / cell)), int(math.ceil((z1 - z0) / cell))
        G = {k: Grid(x0, z0, nx, nz, cell) for k in ("H", "R", "T")}
        for P in solid:
            n = _normals(P)
            for part, grids in ((P, ("H",)), (P[np.abs(n[:, 1]) >= 0.3], ("R",))):
                pts = tri_samples(part, cell * 0.7)
                for gname in grids:
                    G[gname].splat(pts[:, 0], pts[:, 2], pts[:, 1])
        for P in canopy:
            pts = tri_samples(P, cell * 0.7)
            G["T"].splat(pts[:, 0], pts[:, 2], pts[:, 1])
        G["Re"] = erode(G["R"], 1)
        floor = float(V[:, 1].min())
        G["S"] = shadow_map(G["H"], self.sun, floor=floor)
        G["ST"] = shadow_map(G["T"], self.sun, floor=floor)
        return G

    def run(self, chunks, budgets, terrain, chunk_size, jobs=1):
        """chunks: {pnfmt.chunk_key(cx, cz): (subs, tex)} as handed to pnfmt.encode_chunk_np; budgets: {key:
        spare near triangles}. Rewrites colours (and, with ground_cut, near ground geometry) in place.
        -> stats dict."""
        t0 = time.time()
        G = self.build_maps(chunks)
        if G is None:
            return {"chunks": 0}
        t1 = time.time()
        shms, spec = [], {}
        try:
            for name, g in G.items():
                shm = shared_memory.SharedMemory(create=True, size=max(1, g.a.nbytes))
                shms.append(shm)
                np.ndarray(g.a.shape, np.float32, buffer=shm.buf)[:] = g.a
                spec[name] = (shm.name, g.a.shape, g.x0, g.z0, g.cell)
            del G
            tasks, where = [], {}
            for key, (subs, tex) in chunks.items():
                entries = []
                for si, sm in enumerate(subs):
                    if sm[0] in BAKED_KINDS and len(sm[1]) and (sm[3] != 2 or self.cfg["far"]):
                        uv = sm[5] if len(sm) == 6 else None
                        entries.append((("s", si), sm[0], sm[3], np.asarray(sm[1], np.float64).reshape(-1, 3, 3),
                                        np.asarray(sm[2], np.uint32).reshape(-1, 3), uv))
                for ti, t in enumerate(tex):
                    if t[0] in BAKED_KINDS and len(t[1]):
                        entries.append((("t", ti), t[0], 1, np.asarray(t[1], np.float64).reshape(-1, 3, 3),
                                        np.asarray(t[2], np.uint32).reshape(-1, 3), np.asarray(t[3], np.float64)))
                cx, cz = key[0] - 32768, key[1] - 32768        # pnfmt.chunk_key
                tasks.append((key, entries, int(budgets.get(key, 0)),
                              (cx * chunk_size, cz * chunk_size, (cx + 1) * chunk_size, (cz + 1) * chunk_size)))
            added_total, cut_chunks = 0, 0
            if jobs > 1:
                ctx = multiprocessing.get_context("spawn")
                with ProcessPoolExecutor(max_workers=jobs, mp_context=ctx, initializer=_attach,
                                         initargs=(spec, self.cfg, self.sun, terrain)) as pool:
                    results = list(pool.map(_bake_task, tasks, chunksize=2))
            else:
                _attach(spec, self.cfg, self.sun, terrain)
                results = [_bake_task(t) for t in tasks]
                for shm in _W.pop("shm", []):
                    shm.close()
            dropped_total = 0
            for key, out, (added, dropped) in results:
                subs, tex = chunks[key]
                dropped_total += dropped
                added_total += added
                cut_chunks += added > 0
                for (where_, i), (P, C, UV) in out.items():
                    if where_ == "s":
                        sm = list(subs[i])
                        sm[1], sm[2] = P, C
                        if len(sm) == 6:
                            sm[5] = UV
                        subs[i] = tuple(sm)
                    else:
                        t = list(tex[i])
                        t[1], t[2], t[3] = P, C, UV
                        tex[i] = tuple(t)
        finally:
            for shm in shms:
                shm.close()
                shm.unlink()
        stats = {"chunks": len(chunks), "maps_s": round(t1 - t0, 1), "bake_s": round(time.time() - t1, 1),
                 "ground_cut_tris": int(added_total), "ground_cut_chunks": int(cut_chunks),
                 "back_to_back_walls_dropped": int(dropped_total)}
        self.log(f"baked lighting: {stats}")
        return stats
