"""Stanford Open Campus Map (HF Alexanderyue/stanford-open-campus-map, ODbL 1.0 + DbCL 1.0) building importer.

The dataset models 1,484 Stanford building exteriors as glTF binaries keyed by OSM id (w<n> / r<n>, s<n> for
Stanford-map-only buildings), in one metric frame: +X east, +Y up, +Z south, origin the Main Quad courtyard centre
(37.427486 N, 122.170263 W) at NAVD88 27.4607 m. This module reads those GLBs (numpy only), bakes their materials
to per-triangle colours, decimates them to the PSP budget and hands build_zone meshes in the Stanford zone frame.

Required credit (shown on Stanford load and in the README):
  "Contains data from the Stanford Open Campus Map and (c) OpenStreetMap contributors, ODbL 1.0."

    tools/.venv/bin/python tools/stanford_ocm.py fetch            # download into tools/cache/stanford-ocm/
    tools/.venv/bin/python tools/stanford_ocm.py info <file.glb>  # triangles and baked colour per material

build_zone uses it when the zone config has `ocm_buildings` (tools/regions.yaml, Stanford only): Importer.prepare
decimates every matched building per 128 m chunk piece (MeshLab quadric collapse, pymeshlab: build-time only),
records() feeds the building loop, make() / roof_factory() mesh the records. Ordinary buildings are hybrids (our
facade walls with windows to the dataset's measured eave, the dataset mesh above it); buildings whose walls don't
sit on the OSM outline (colonnades, the stadium) use the whole decimated mesh. docs/PIPELINE.md has the details.
"""
import collections
import copy
import functools
import io
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

import numpy as np
import shapely

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "stanford-ocm"
BASE_URL = "https://huggingface.co/datasets/Alexanderyue/stanford-open-campus-map/resolve/main/"
CREDIT = "Contains data from the Stanford Open Campus Map and © OpenStreetMap contributors, ODbL 1.0."
# dataset frame origin (metadata/frame.json, frame_version 2)
ORIGIN_LAT, ORIGIN_LON = 37.42748622598049, -122.17026267094948
ORIGIN_H = 27.4606990814209

DATASET_URL = "https://huggingface.co/datasets/Alexanderyue/stanford-open-campus-map"
ODBL_URL = "https://opendatacommons.org/licenses/odbl/1-0/"
DBCL_URL = "https://opendatacommons.org/licenses/dbcl/1-0/"


def credits():
    """zone.json `credits` (arrival toast + START > About/Credits) for a zone drawing any Open Campus Map layer."""
    return {"toast": "Data: Stanford Open Campus Map, OpenStreetMap, USGS 3DEP",
            "lines": [CREDIT,
                      "Stanford Open Campus Map 1.0 (huggingface.co/datasets/Alexanderyue/stanford-open-campus-map): "
                      "building models, trees, ground and textures, ODbL 1.0 / DbCL 1.0; unofficial, not affiliated with Stanford University",
                      "Map data: \u00a9 OpenStreetMap contributors, ODbL 1.0 (openstreetmap.org/copyright)",
                      "Elevation: U.S. Geological Survey, 3D Elevation Program (public domain)"]}


NOTICE = f"""PSP Nav - data/zones/<zone>: Stanford Open Campus Map notice

{CREDIT}

The building models, trees, ground and textures in this zone pack are derived from the Stanford Open
Campus Map 1.0 ({DATASET_URL}), decimated and baked for the PSP by tools/stanford_ocm*.py. The database is licensed
under the Open Database License 1.0 ({ODBL_URL}); its contents under the Database Contents License 1.0
({DBCL_URL}). This derived database is shared under ODbL 1.0. Map data (c) OpenStreetMap contributors,
ODbL 1.0 (https://www.openstreetmap.org/copyright). Elevation and building heights: U.S. Geological Survey,
3D Elevation Program (public domain). Unofficial; not affiliated with or endorsed by Stanford University.
"""


def write_notice(out_dir):
    (Path(out_dir) / "NOTICE-ODbL.txt").write_text(NOTICE, encoding="utf-8")


_CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


# ------------------------------------------------------------------------------------------------ glTF reading
def read_glb(path):
    """-> (gltf json, bin bytes)."""
    data = Path(path).read_bytes()
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2:
        raise ValueError(f"{path}: not a glTF 2 binary")
    off, js, binary = 12, None, b""
    while off < length:
        clen, ctype = struct.unpack_from("<II", data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == 0x4E4F534A:
            js = json.loads(chunk)
        elif ctype == 0x004E4942:
            binary = chunk
        off += 8 + clen
    return js, binary


def _accessor(js, binary, idx):
    a = js["accessors"][idx]
    n, comps, dt = a["count"], _NC[a["type"]], _CT[a["componentType"]]
    if "bufferView" not in a:
        return np.zeros((n, comps), dt)
    bv = js["bufferViews"][a["bufferView"]]
    start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    item = np.dtype(dt).itemsize * comps
    stride = bv.get("byteStride") or item
    if stride == item:
        arr = np.frombuffer(binary, dt, n * comps, start).reshape(n, comps)
    else:
        raw = np.frombuffer(binary, np.uint8, stride * (n - 1) + item, start)
        arr = np.lib.stride_tricks.as_strided(raw, (n, item), (stride, 1)).copy().view(dt).reshape(n, comps)
    if a.get("normalized"):
        arr = arr.astype(np.float32) / float(np.iinfo(dt).max)
    return arr


def _node_matrix(node):
    if "matrix" in node:
        return np.asarray(node["matrix"], np.float64).reshape(4, 4).T
    t = np.asarray(node.get("translation", [0, 0, 0]), np.float64)
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    s = np.asarray(node.get("scale", [1, 1, 1]), np.float64)
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


def _image(js, binary, tex_idx, cache):
    """Texture index -> RGB float array (H, W, 3) in 0..1, or None (KTX2 / missing)."""
    if tex_idx in cache:
        return cache[tex_idx]
    img = None
    tex = js.get("textures", [])[tex_idx]
    src = tex.get("source")
    if src is not None:
        im = js["images"][src]
        if "bufferView" in im and im.get("mimeType", "image/png") in ("image/png", "image/jpeg"):
            from PIL import Image
            bv = js["bufferViews"][im["bufferView"]]
            raw = binary[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]]
            pil = Image.open(io.BytesIO(raw)).convert("RGB")
            if max(pil.size) > 256:              # colour sampling only: keep it small
                pil.thumbnail((256, 256))
            img = np.asarray(pil, np.float32) / 255.0
    cache[tex_idx] = img
    return img


def srgb_to_linear(c):
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, np.float32), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


class GlbMesh:
    """Flattened triangles of one GLB in the dataset frame.

    tris (N,3,3) float32 positions; colour (N,3) sRGB 0..1 baked from baseColorFactor x the mean texture colour
    under each triangle's UVs x COLOR_0; mat (N,) material index; materials: list of names."""

    def __init__(self, tris, colour, mat, materials):
        self.tris, self.colour, self.mat, self.materials = tris, colour, mat, materials

    @classmethod
    def load(cls, path):
        js, binary = read_glb(path)
        mats = js.get("materials", [])
        names = [m.get("name") or f"mat{i}" for i, m in enumerate(mats)] + ["_default"]
        tex_cache = {}
        out_t, out_c, out_m = [], [], []
        scene = js.get("scenes", [{}])[js.get("scene", 0)]

        def visit(ni, parent):
            node = js["nodes"][ni]
            m = parent @ _node_matrix(node)
            if "mesh" in node:
                for prim in js["meshes"][node["mesh"]]["primitives"]:
                    if prim.get("mode", 4) != 4:
                        continue
                    attrs = prim["attributes"]
                    pos = _accessor(js, binary, attrs["POSITION"]).astype(np.float64)
                    pos = pos @ m[:3, :3].T + m[:3, 3]
                    if "indices" in prim:
                        idx = _accessor(js, binary, prim["indices"]).reshape(-1).astype(np.int64)
                    else:
                        idx = np.arange(len(pos))
                    idx = idx[:len(idx) // 3 * 3].reshape(-1, 3)
                    if np.linalg.det(m[:3, :3]) < 0:
                        idx = idx[:, ::-1]
                    tris = pos[idx]
                    mi = prim.get("material", len(names) - 1)
                    mat = mats[mi] if mi < len(mats) else {}
                    pbr = mat.get("pbrMetallicRoughness", {})
                    base = np.asarray(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3], np.float32)   # linear
                    col = np.tile(base, (len(tris), 1))
                    bt = pbr.get("baseColorTexture")
                    if bt is not None and f"TEXCOORD_{bt.get('texCoord', 0)}" in attrs:
                        img = _image(js, binary, bt["index"], tex_cache)
                        if img is not None:
                            uv = _accessor(js, binary, attrs[f"TEXCOORD_{bt.get('texCoord', 0)}"]).astype(np.float32)
                            tuv = uv[idx]                                       # (n,3,2)
                            # sample the centroid and the three corners pulled 1/3 toward it: a cheap area mean
                            c = tuv.mean(axis=1, keepdims=True)
                            pts = np.concatenate([c, tuv + (c - tuv) * 0.33], axis=1)
                            h, w = img.shape[:2]
                            px = np.mod(np.floor(pts[..., 0] * w), w).astype(np.int64)
                            py = np.mod(np.floor(pts[..., 1] * h), h).astype(np.int64)
                            col = col * srgb_to_linear(img[py, px].mean(axis=1))
                    if "COLOR_0" in attrs:
                        vc = _accessor(js, binary, attrs["COLOR_0"]).astype(np.float32)[:, :3]
                        col = col * vc[idx].mean(axis=1)
                    out_t.append(tris.astype(np.float32))
                    out_c.append(linear_to_srgb(col))
                    out_m.append(np.full(len(tris), mi, np.int32))
            for c in node.get("children", []):
                visit(c, m)

        for ni in scene.get("nodes", []):
            visit(ni, np.eye(4))
        if not out_t:
            return cls(np.zeros((0, 3, 3), np.float32), np.zeros((0, 3), np.float32), np.zeros(0, np.int32), names)
        return cls(np.concatenate(out_t), np.concatenate(out_c), np.concatenate(out_m), names)

    def __len__(self):
        return len(self.tris)


# ------------------------------------------------------------------------------------------------ decimation
def weld(tris, tol=0.01):
    """Triangle soup -> (verts, faces), merging corners closer than tol (glTF splits vertices at every UV and
    normal seam, which would leave the decimator a mesh of disconnected islands). Drops degenerate faces."""
    flat = tris.reshape(-1, 3).astype(np.float64)
    key = np.round(flat / tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    faces = inv.reshape(-1, 3)
    ok = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    return flat[first], faces[ok], ok


def tri_normals(tris):
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    area = np.linalg.norm(n, axis=1)
    return n / np.maximum(area, 1e-12)[:, None], 0.5 * area


def transfer(src_tris, src_col, src_mat, dst_tris, normal_weight=4.0, block=4096, solid=()):
    """Per-triangle orientation, colour and material for the decimated mesh -> (dst_tris, colour, mat).

    Each source triangle votes for the nearest output triangle (centroid distance plus a penalty for lying in
    another plane, either facing). The quadric collapse flips about a quarter of the Main Quad's faces (welded
    thin parts), which bakes them dark: an output triangle is turned to face the area-weighted normal of its
    voters (or of its nearest source triangle). It then takes the voters' area-weighted mean colour (linear
    light) and dominant material; one without voters takes its nearest source triangle's. A `solid` material
    (indices: seating, SOLID_MAT_RE) wins an output triangle where it holds SOLID_SHARE of the votes, and that
    triangle takes its voters' colour only, so a bowl of seats keeps its colour instead of fading into the
    treads, risers and aisles between the rows."""
    sc, dc = src_tris.mean(axis=1), dst_tris.mean(axis=1)
    sn, sa = tri_normals(src_tris)
    dn, _ = tri_normals(dst_tris)
    owner = np.empty(len(sc), np.int64)
    d2 = (dc * dc).sum(1)
    for i in range(0, len(sc), block):
        c, n = sc[i:i + block], sn[i:i + block]
        dist = (c * c).sum(1)[:, None] + d2[None, :] - 2 * c @ dc.T
        dist += normal_weight * (1.0 - np.abs(n @ dn.T))
        owner[i:i + block] = dist.argmin(axis=1)
    w = np.maximum(sa, 1e-6)
    wsum = np.bincount(owner, w, minlength=len(dc))
    empty = wsum <= 0
    nearest = {int(j): int(((sc - dc[j]) ** 2).sum(1).argmin()) for j in np.nonzero(empty)[0]}
    ref = np.zeros((len(dc), 3))
    np.add.at(ref, owner, sn * w[:, None])
    for j, k in nearest.items():
        ref[j] = sn[k]
    flip = (dn * ref).sum(1) < 0
    dst_tris = dst_tris.copy()
    dst_tris[flip] = dst_tris[flip][:, ::-1]
    lin = srgb_to_linear(src_col)
    acc = np.zeros((len(dc), 3))
    np.add.at(acc, owner, lin * w[:, None])
    col = acc / np.maximum(wsum, 1e-12)[:, None]
    # dominant material by area
    nm = int(src_mat.max()) + 1 if len(src_mat) else 1
    votes = np.zeros((len(dc), nm))
    np.add.at(votes, (owner, src_mat), w)
    mat = votes.argmax(axis=1).astype(np.int32)
    solid = [i for i in solid if i < nm]        # a chunk piece may hold none of them
    if len(solid):          # seating: a share of SOLID_SHARE of the votes is enough (rows alternate with treads)
        sv = votes[:, np.asarray(solid)]
        best = sv.argmax(axis=1)
        win = sv[np.arange(len(dc)), best] >= SOLID_SHARE * np.maximum(wsum, 1e-12)
        mat[win] = np.asarray(solid, np.int32)[best[win]]
        own = np.isin(src_mat, np.asarray(solid)) & (src_mat == mat[owner])
        acc_s, w_s = np.zeros((len(dc), 3)), np.zeros(len(dc))
        np.add.at(acc_s, owner[own], lin[own] * w[own, None])
        np.add.at(w_s, owner[own], w[own])
        hit = w_s > 0
        col[hit] = acc_s[hit] / w_s[hit, None]
    for j, k in nearest.items():
        col[j], mat[j] = lin[k], src_mat[k]
    return dst_tris, linear_to_srgb(col), mat


def components(faces, n_verts):
    """Connected-component label per face (shared vertices), union-find in numpy."""
    parent = np.arange(n_verts)

    def find(x):
        while True:
            px = parent[x]
            ppx = parent[px]
            if np.array_equal(px, ppx):
                return px
            parent[x] = ppx
            x = ppx

    for a_, b_ in ((0, 1), (1, 2)):
        for _ in range(64):
            ra, rb = find(faces[:, a_]), find(faces[:, b_])
            diff = ra != rb
            if not diff.any():
                break
            lo, hi = np.minimum(ra[diff], rb[diff]), np.maximum(ra[diff], rb[diff])
            parent[hi] = lo
    return find(faces[:, 0])


MESHLAB_MIN = 40


SOLID_MAT_RE = re.compile(r"(^|_)seat(_|$)", re.I)     # decimate: materials that keep their own colour (transfer solid)
SOLID_SHARE = 0.3       # ... and win a triangle at this share of its votes (the stadium: 17,000 of its 18,000 m2 of seats)


def decimate(g, target, *, pre_weld=0.1, min_part_m2=0.6, boundary_weight=5.0):
    """GlbMesh -> (tris, colour, mat, info) with at most `target` triangles.

    The dataset meshes are mostly open panels and thin trim (Green Library's 6,000 frame triangles cover 280 m2),
    which a quadric decimator shrinks or eats. So: weld seams (1 cm), drop the small loose parts (frames, mullions,
    grilles: each under min_part_m2 of surface; their colour still bakes into what stays), cluster vertices on a
    pre_weld grid so the remaining panels join into sheets, then MeshLab's quadric edge collapse with boundary
    and normal preservation. Colour and material are re-sampled from the full-detail source (transfer)."""
    src = g.tris.astype(np.float64)
    if len(g) <= target:
        return src, g.colour, g.mat, {"weld": 0.0, "dropped_parts": 0}
    import pymeshlab
    verts, faces, _ = weld(src, 0.01)
    comp = components(faces, len(verts))
    _, area = tri_normals(verts[faces])
    _, inv = np.unique(comp, return_inverse=True)
    part_area = np.bincount(inv, area)
    big = part_area[inv] >= min_part_m2
    if big.sum() >= 0.5 * len(faces) or part_area.max() >= 0.5 * area.sum():
        dropped = int((part_area < min_part_m2).sum())
        tris = verts[faces[big]]
    else:
        dropped, tris = 0, verts[faces]
    info = {"dropped_parts": dropped}
    if not len(faces):
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.float32), np.zeros(0, np.int32), info
    if len(tris) < 4:
        tris, info["dropped_parts"] = verts[faces], 0
    for tol in (pre_weld, 2 * pre_weld, 4 * pre_weld):
        v, f, _ = weld(tris, tol)
        if len(f) < 4:
            out = tris
            break
        ms = pymeshlab.MeshSet()
        ms.add_mesh(pymeshlab.Mesh(v, f.astype(np.int32)))
        ms.meshing_decimation_quadric_edge_collapse(      # MeshLab segfaults collapsing to a handful of faces
            targetfacenum=max(MESHLAB_MIN, int(target)), preserveboundary=False, boundaryweight=boundary_weight, preservenormal=True,
            planarquadric=True, qualitythr=0.3, optimalplacement=True, preservetopology=False, autoclean=True)
        m = ms.current_mesh()
        out = m.vertex_matrix()[m.face_matrix()]
        info["weld"] = tol
        if len(out) <= max(MESHLAB_MIN, target) * 1.05:
            break
    _, area = tri_normals(out)
    out = out[area > 1e-3]
    if len(out) > target:                       # under MESHLAB_MIN: keep the biggest faces
        _, area = tri_normals(out)
        out = out[np.sort(np.argsort(-area, kind="stable")[:max(1, int(target))])]
    if not len(out):
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.float32), np.zeros(0, np.int32), info
    solid = [i for i, name in enumerate(g.materials or []) if SOLID_MAT_RE.search(str(name))]
    out, col, mat = transfer(src, g.colour, g.mat, out, solid=solid)
    return out, col, mat, info


def drop_hidden(tris, col, mat, base_y, eps=0.6):
    """Remove floor slabs: downward-facing triangles within eps of the building's base (never seen)."""
    n, _ = tri_normals(tris)
    keep = ~((n[:, 1] < -0.7) & (tris[:, :, 1].max(axis=1) < base_y + eps))
    return tris[keep], col[keep], mat[keep]


ROOF_CLIP_M = 3.0       # hybrid: dataset roof triangles whose centroid lies further than this outside the OSM outline go


def _near_outline(tz, fp, margin=ROOF_CLIP_M):
    """Mask of zone-frame triangles whose centroid lies inside fp grown by margin. A hybrid's walls are ours on the OSM
    outline, so dataset roof beyond its eaves is a lid over open ground nothing collides with: the Neukom Building's
    courtyard trellis joins its two wings, and decimated it closes into one 630 m2 ceiling over the Law School court."""
    if not len(tz):
        return np.zeros(0, bool)
    c = np.asarray(tz, np.float64).mean(axis=1)
    return shapely.contains_xy(fp.buffer(margin), c[:, 0], c[:, 2])


# ------------------------------------------------------------------------------------------------ frame
ORIGIN_E, ORIGIN_N = 573412.0846696323, 4142619.596149612


def ocm_to_lonlat(x, z):
    """Dataset frame (x east, z south, metres) -> (lon, lat) degrees, exact (UTM 10N, EPSG:32610)."""
    from pyproj import Transformer
    t = Transformer.from_crs("EPSG:32610", "EPSG:4326", always_xy=True)
    return t.transform(np.asarray(x, np.float64) + ORIGIN_E, ORIGIN_N - np.asarray(z, np.float64))


class Frame:
    """Dataset (x, z) -> zone (x, z): a quadratic fit of the exact UTM 10N -> lat/lon -> zone equirectangular
    projection over a 6 km grid (residual < 1 mm; an affine fit is ~1 m off at the campus edge).

    y: zone heights are metres above the DEM at the zone origin (zone_terrain y_ref), the dataset's are metres
    above NAVD88 27.4607 m, so y_zone = y_ocm + ORIGIN_H - y_ref (both NAVD88)."""

    def __init__(self, proj, y_ref=None):
        g = np.linspace(-3000, 3000, 25)
        X, Z = np.meshgrid(g, g)
        lon, lat = ocm_to_lonlat(X.ravel(), Z.ravel())
        zx, zz = proj.fwd(lat, lon)
        A = self._terms(X.ravel(), Z.ravel())
        self.M, *_ = np.linalg.lstsq(A, np.column_stack([zx, zz]), rcond=None)     # (6, 2)
        self.residual = float(np.abs(A @ self.M - np.column_stack([zx, zz])).max())
        self.dy = None if y_ref is None else ORIGIN_H - float(y_ref)

    @staticmethod
    def _terms(x, z):
        return np.column_stack([np.ones_like(x), x, z, x * x, x * z, z * z])

    def xz(self, x, z):
        x, z = np.asarray(x, np.float64), np.asarray(z, np.float64)
        shape = np.broadcast(x, z).shape
        out = self._terms(np.broadcast_to(x, shape).ravel(), np.broadcast_to(z, shape).ravel()) @ self.M
        return out[:, 0].reshape(shape), out[:, 1].reshape(shape)

    def points(self, P):
        """(..., 3) dataset xyz -> zone xyz (y shifted by dy when y_ref was given)."""
        P = np.asarray(P, np.float64)
        out = np.empty_like(P)
        out[..., 0], out[..., 2] = self.xz(P[..., 0], P[..., 2])
        out[..., 1] = P[..., 1] + (self.dy or 0.0)
        return out


# ------------------------------------------------------------------------------------------------ metadata
def buildings_meta(root=CACHE):
    return json.loads((Path(root) / "metadata" / "buildings.json").read_text())


def osm_key(meta_row):
    """('way'|'relation', id) or None for Stanford-map-only (s<n>) buildings."""
    osm = meta_row.get("osm")
    if not osm:
        return None
    kind, _, num = osm.partition("/")
    return kind, int(num)


# ------------------------------------------------------------------------------------------------ importer
VERSION = 21                    # bump to invalidate tools/cache/stanford-ocm/lod/ (18-20: unpublished trials)
LOD_FRACTIONS = {2: 1.0, 1: 0.5, 0: 0.25}       # build_zone facade levels -> share of the piece's near target
DEFAULTS = {
    "near_chunk_tris": 2600,    # buildings' share of a 128 m chunk at level 2 (cap 6000: terrain, paint, trees, props)
    "far_chunk_tris": 380,      # of the 700 far cap; trees get the rest
    "ratio": 0.08,              # wanted near tris = ratio x dataset tris, clamped, then scaled to the chunk share
    "min_tris": 24,
    "max_tris": 2400,
    "far_ratio": 0.006,
    "far_min": 10,
    "far_max": 160,
    "landmark_far_max": 420,    # far tris per chunk piece of a hero landmark's dataset stand-in (roof forms, arcades)
}


def ident(kind, fid):
    return ("w" if kind == "way" else "r") + str(int(fid))


def _row_key(row):
    k = osm_key(row)
    if k is None:
        return None
    return ("way" if k[0] == "way" else "rel", k[1])


def _split(tris, frame, cs):
    """Triangles (dataset frame) -> {chunk: index array} by centroid in the zone frame."""
    cx, cz = frame.xz(tris[:, :, 0].mean(axis=1), tris[:, :, 2].mean(axis=1))
    kx, kz = np.floor(cx / cs).astype(int), np.floor(cz / cs).astype(int)
    out = {}
    for ck in set(zip(kx.tolist(), kz.tolist())):
        out[ck] = np.nonzero((kx == ck[0]) & (kz == ck[1]))[0]
    return out


def _cache_path(row, tag):
    return CACHE / "lod" / f"{row['id']}-{row['sha256'][:10]}-v{VERSION}{_solid_tag(row)}-{tag}.npz"


@functools.lru_cache(maxsize=None)
def _material_names(path):
    """Material names of a GLB (its JSON chunk only)."""
    with open(path, "rb") as f:
        f.read(12)
        clen, _ = struct.unpack("<II", f.read(8))
        js = json.loads(f.read(clen))
    return tuple(str(m.get("name", "")) for m in js.get("materials", []))


def _solid_tag(row):
    """Cache tag: the buildings with seating materials (the stadium, Sunken Diamond, the Avery and tennis stands)
    were re-decimated when transfer() kept the seats' colour (r18), and those with clay tile materials when the
    shard gate's fallback roof kept its tiles apart from the rest (r20, roof_regions; c1, c2: unpublished trials);
    every other piece keeps its cache."""
    try:
        names = _material_names(str(CACHE / row["file"]))
    except (OSError, KeyError, ValueError, struct.error):
        return ""
    return ("s2" if any(SOLID_MAT_RE.search(n) for n in names) else "") + \
        ("c3" if any(CLAY_MAT_RE.search(n) for n in names) else "")


def _piece_counts(args):
    """Worker: (row, cs, proj params) -> {chunk: tris} for one building, cached."""
    row, cs, lat0, lon0 = args
    path = _cache_path(row, f"split{int(cs)}-{lat0:.6f}-{lon0:.6f}")
    if path.is_file():
        d = np.load(path)
        return row["id"], {(int(a), int(b)): int(n) for a, b, n in d["counts"]}
    from zone_common import Proj
    g = GlbMesh.load(CACHE / row["file"])
    sp = _split(g.tris, Frame(Proj(lat0, lon0)), cs)
    counts = {ck: len(ix) for ck, ix in sp.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, counts=np.array([(a, b, n) for (a, b), n in counts.items()], np.int64).reshape(-1, 3))
    return row["id"], counts


HYBRID_WALL_SHARE = 0.6      # dataset wall area below the eave within 1.5 m of the OSM outline: walls are ours
ROOF_SHARE = 0.6             # hybrid: share of the piece's near target spent on the dataset part above the eave


def _eave_and_walls(tz, colour, mat, fp, base):
    """Piece in the zone frame (dataset y) -> (eave y, share of wall area on the footprint outline, wall colour).

    eave: the lowest major roof level, the area-weighted 10th percentile of the up-facing triangles at least 2.5 m
    above the base whose centroids fall inside the footprint (plinths, steps and terraces below that don't count).
    wall colour: the colour of the material with the most vertical area below the eave."""
    import shapely
    n, a = tri_normals(tz)
    cen = tz.mean(axis=1)
    inside = shapely.contains_xy(fp.buffer(0.5), cen[:, 0], cen[:, 2])
    up = (n[:, 1] > 0.5) & inside & (cen[:, 1] > base + 2.5)
    if not up.any():
        return None, 0.0, None
    order = np.argsort(cen[up, 1])
    cum = np.cumsum(a[up][order])
    eave = float(cen[up, 1][order][np.searchsorted(cum, 0.1 * cum[-1])])
    wall = (np.abs(n[:, 1]) < 0.3) & (cen[:, 1] < eave - 0.3)
    if not wall.any():
        return eave, 0.0, None
    d = shapely.distance(fp.boundary, shapely.points(cen[wall][:, [0, 2]]))
    share = float(a[wall][d < 1.5].sum() / max(a[wall].sum(), 1e-9))
    votes = np.bincount(mat[wall], a[wall])
    top = int(votes.argmax())
    sel = wall & (mat == top)
    wc = linear_to_srgb((srgb_to_linear(colour[sel]) * a[sel, None]).sum(0) / max(a[sel].sum(), 1e-9))
    return eave, share, wc


GLASS_RE = re.compile(r"glass|glaz", re.I)       # dataset glazing materials (Importer._wall_meta)


@functools.lru_cache(maxsize=64)
def _opaque_wall_cached(file, rid, lat0, lon0, cs, ck, eave):
    from zone_common import Proj
    g = GlbMesh.load(CACHE / file)
    frame = Frame(Proj(lat0, lon0))
    ix = _split(g.tris, frame, cs).get(ck)
    if ix is None or not len(ix):
        return None
    tz = frame.points(g.tris[ix])
    n, a = tri_normals(tz)
    glass = np.array([bool(GLASS_RE.search(str(m))) for m in g.materials])
    mat = g.mat[ix]
    wall = (np.abs(n[:, 1]) < 0.3) & (tz.mean(axis=1)[:, 1] < eave - 0.3) & ~glass[mat]
    if not wall.any():
        return None
    mi = int(np.bincount(mat[wall], a[wall]).argmax())
    sel = wall & (mat == mi)
    col = g.colour[ix][sel]
    wc = linear_to_srgb((srgb_to_linear(col) * a[sel, None]).sum(0) / max(a[sel].sum(), 1e-9))
    return mi, wc


def opaque_wall(row, proj, cs, ck, eave):
    """(material index, wall colour) of a hybrid piece's main wall material leaving glazing out (as _wall_material and
    _eave_and_walls measure it, below the eave), or None when the piece has no other wall: under a clay tile roof
    the windows are not the wall (the Alumni Center's stone, not its glass). Computed from the GLB on demand."""
    return _opaque_wall_cached(row["file"], row["id"], proj.lat0, proj.lon0, float(cs), tuple(ck), float(eave))


def _wall_material(tz, mat, eave):
    """Index of the dataset material with the most vertical area below the eave (-1: none): its tile, when
    stanford_ocm_materials maps it to one, textures our shell walls (Importer.wall_tile)."""
    n, a = tri_normals(tz)
    wall = (np.abs(n[:, 1]) < 0.3) & (tz.mean(axis=1)[:, 1] < eave - 0.3)
    if not wall.any():
        return -1
    return int(np.bincount(mat[wall], a[wall]).argmax())


MASS_GAP_M = 2.0        # roof levels further apart than this are separate masses (a tower over its podium)
MASS_MIN_M2 = 60.0      # ... when the higher level's roof covers at least this much plan area
MASS_MIN_SHARE = 0.03   # ... and this share of the footprint (rooftop plant and stair heads stay dataset)
MASS_MAX = 6             # the biggest levels by plan area


def _masses(tz, pfp, base, eave):
    """Stepped massing of a hybrid piece -> [(plan polygon, wall top y)]: mass 0 is the footprint up to the eave,
    then each higher roof level (a tower over its podium) with its plan region; regions are disjoint (a higher
    level takes its plan area from the lower ones). Our facade walls are extruded per mass, the dataset keeps
    only what is above the mass under it, so a tower's storeys are our clean walls, not decimated panels.

    Levels come from the plan's top surface: a 1 m grid over the footprint, each cell's highest flat (up-facing,
    near level) dataset face. Balconies and sills under a tower roof are hidden by the max, pitched roofs don't
    count, so the sorted cell tops break into plateaus (podium roof, tower roof) at gaps over MASS_GAP_M."""
    n, a = tri_normals(tz)
    cen = tz.mean(axis=1)
    flat = (n[:, 1] > 0.95) & (cen[:, 1] > eave + MASS_GAP_M)
    masses, taken = [], shapely.Polygon()
    if flat.sum() >= 2:
        x0, z0, x1, z1 = pfp.bounds
        gx, gz = np.meshgrid(np.arange(x0 + 0.5, x1, 1.0), np.arange(z0 + 0.5, z1, 1.0))
        gx, gz = gx.ravel(), gz.ravel()
        inside = shapely.contains_xy(pfp, gx, gz)
        gx, gz = gx[inside], gz[inside]
        fi = np.nonzero(flat)[0]
        polys = shapely.polygons(tz[fi][:, :, [0, 2]])
        ok = shapely.is_valid(polys) & (shapely.area(polys) > 1e-3)
        fi, polys = fi[ok], polys[ok]
        top = np.full(len(gx), -np.inf)
        if len(fi) and len(gx):
            pi, ti = shapely.STRtree(polys).query(shapely.points(gx, gz), predicate="intersects")
            np.maximum.at(top, pi, cen[fi[ti], 1])
        cell = np.isfinite(top)
        levels = []
        if cell.sum() >= MASS_MIN_M2:
            idx = np.nonzero(cell)[0][np.argsort(top[cell])]
            ys = top[idx]
            for grp in np.split(idx, np.nonzero(np.diff(ys) > MASS_GAP_M)[0] + 1):
                if len(grp) < max(MASS_MIN_M2, MASS_MIN_SHARE * pfp.area):
                    continue
                h = float(np.percentile(top[grp], 10))
                sq = shapely.box(gx[grp] - 0.55, gz[grp] - 0.55, gx[grp] + 0.55, gz[grp] + 0.55)
                reg = shapely.union_all(sq).buffer(-0.6, join_style="mitre").buffer(0.6, join_style="mitre")
                # the 1 m cell staircase along a diagonal tower face would be dozens of wall edges: simplify
                # before the clip so the outline's own edges stay exact
                reg = _clean_region(reg.simplify(2.0).buffer(0)).intersection(pfp).simplify(0.3)
                if reg.area >= max(MASS_MIN_M2, MASS_MIN_SHARE * pfp.area):
                    levels.append((reg, h))
        levels = sorted(levels, key=lambda t: -t[0].area)[:MASS_MAX]
        for reg, h in sorted(levels, key=lambda t: -t[1]):
            r = reg.difference(taken) if not taken.is_empty else reg
            r = _clean_region(r.buffer(-0.3, join_style="mitre").buffer(0.3, join_style="mitre"))
            if r.area >= MASS_MIN_M2:
                masses.append((r, h))
                taken = taken.union(r)
    rest = pfp.difference(taken) if not taken.is_empty else pfp
    return [(rest, eave)] + sorted(masses, key=lambda t: t[1])


# ------------------------------------------------------------------------------------------ shard gate
SHARD_SLIVER = 0.30     # fail: area share of sliver triangles (quality < 0.2) in the decimated roof
SHARD_DEV_DEG = 20.0    # fail: area-weighted angle between the decimated roof's up faces and the fitted planes
SHARD_JAG = 3.2         # fail: the decimated roof outline's length over its fitted regions' outline length
SHARD_VERT = 0.4        # fail: non-roof (steep) area of the decimated piece per m2 of its roof
ROOF_RMS_M = 1.2        # a region whose best fit is worse than this is a flat lid at its median height


def _quality(P):
    """Triangle shape quality 4*sqrt(3)*area / sum of squared edges (1 equilateral, 0 a sliver)."""
    e = np.stack([P[:, 1] - P[:, 0], P[:, 2] - P[:, 1], P[:, 0] - P[:, 2]], 1)
    a = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
    return 4 * np.sqrt(3) * a / np.maximum((e ** 2).sum(axis=(1, 2)), 1e-12)


CLAY_MAT_RE = re.compile(r"tile|clay|terracotta", re.I)
CLAY_SPLIT = 0.15      # a fallback roof with this share of its cells under clay tile, and of other cells: two colours
CLAY_SPLIT_M2 = 250.0  # ... and this much of each (1 m cells): big mixed roofs, not a house's porch deck


def _clay_faces(top):
    """Clay tile faces of a GlbMesh: a tile or clay material (the cache tag keys on these names, _solid_tag) that is
    clearly red over green and blue (as Importer's roof_tint)."""
    C = np.asarray(top.colour, np.float64)
    names = np.array([bool(CLAY_MAT_RE.search(str(n))) for n in top.materials] + [False], bool)
    mat = np.asarray(top.mat, np.int64)
    return names[np.where((mat >= 0) & (mat < len(names) - 1), mat, -1)] \
        & (C[:, 0] > 1.12 * C[:, 1]) & (C[:, 0] > 1.2 * C[:, 2])


def roof_regions(top, pfp, masses, split_clay=False):
    """The dataset roof above the massing as plan regions with a fitted roof each -> [region dict]:
    poly, base (the mass top under it: the roof's walls start there), model, colour, rms.
    Regions are the connected 1 m cells under the full-resolution roof faces of `top` (a GlbMesh, zone frame).
    `split_clay` (the shard gate's fallback roof): a roof that is part clay tile and part flat membrane, decks and
    skylights (Huang, Y2E2: tiled hips round pale courts) keeps its tiles apart: `tiles` (the clay cells' plan) in
    `tile_colour`, the rest in `colour`, on the same fitted surface, not one lid in their pale mean."""
    T = np.asarray(top.tris, np.float64)
    n, a = tri_normals(T)
    up = n[:, 1] > 0.3
    if up.sum() < 2:
        return []
    cen = T.mean(axis=1)
    x0, z0, x1, z1 = pfp.bounds
    gx, gz = np.meshgrid(np.arange(x0 + 0.5, x1, 1.0), np.arange(z0 + 0.5, z1, 1.0))
    gx, gz = gx.ravel(), gz.ravel()
    ins = shapely.contains_xy(pfp, gx, gz)
    gx, gz = gx[ins], gz[ins]
    ui = np.nonzero(up)[0]
    polys = shapely.polygons(T[ui][:, :, [0, 2]])
    ok = shapely.is_valid(polys) & (shapely.area(polys) > 1e-4)
    ui, polys = ui[ok], polys[ok]
    if not len(ui) or not len(gx):
        return []
    pi, ti = shapely.STRtree(polys).query(shapely.points(gx, gz), predicate="intersects")
    # the roof surface over a cell: its face plane at the cell centre (highest face wins)
    tri = T[ui[ti]]
    nn = n[ui[ti]]
    y = tri[:, 0, 1] - (nn[:, 0] * (gx[pi] - tri[:, 0, 0]) + nn[:, 2] * (gz[pi] - tri[:, 0, 2])) / np.maximum(nn[:, 1], 1e-3)
    ht = np.full(len(gx), -np.inf)
    np.maximum.at(ht, pi, y)
    cell = np.isfinite(ht)
    if cell.sum() < 4:
        return []
    sq = shapely.box(gx[cell] - 0.55, gz[cell] - 0.55, gx[cell] + 0.55, gz[cell] + 0.55)
    reg = shapely.union_all(sq).buffer(-0.6, join_style="mitre").buffer(0.6, join_style="mitre")
    # few, straight wall runs (as the masses): simplify before the clip so the outline's own edges stay exact;
    # a roof over (nearly) the whole piece is the piece's outline itself
    reg = _clean_region(reg.simplify(2.0).buffer(0), hole_m2=40.0).intersection(pfp).simplify(0.3)
    if reg.area >= 0.85 * pfp.area:
        reg = pfp
    clay_face = _clay_faces(top) if split_clay else np.zeros(len(T), bool)
    tiles = None
    if clay_face.any():
        order = np.argsort(y, kind="stable")           # the face on top of each cell: the highest, written last
        win = np.full(len(gx), -1)
        win[pi[order]] = ui[ti[order]]
        clay = cell & (win >= 0) & clay_face[np.maximum(win, 0)]
        share = clay.sum() / cell.sum()
        if CLAY_SPLIT <= share <= 1.0 - CLAY_SPLIT and min(clay.sum(), (cell & ~clay).sum()) >= CLAY_SPLIT_M2:
            # the tiles as a few clean runs: an opening drops their slivers
            sq = shapely.box(gx[clay] - 0.55, gz[clay] - 0.55, gx[clay] + 0.55, gz[clay] + 0.55)
            tiles = shapely.union_all(sq).buffer(-1.5, join_style="mitre").buffer(1.5, join_style="mitre")
            tiles = shapely.union_all([q for q in _polys(_clean_region(tiles.simplify(2.5).buffer(0), hole_m2=40.0))
                                       if q.area >= 40.0])
    cx, cz, hy = gx[cell], gz[cell], ht[cell]
    out = []
    for R in _polys(reg):
        R = shapely.Polygon(R.exterior, [r for r in R.interiors if shapely.Polygon(r).area >= 8.0])
        if R.is_empty or R.area < 8.0:
            continue
        sel = shapely.contains_xy(R.buffer(0.5), cx, cz)
        if sel.sum() < 4:
            continue
        rp = R.representative_point()
        base = max([h for g, h in masses if g.buffer(0.5).contains(rp)] or [masses[0][1]])
        fit = _fit_roof(R, cx[sel], cz[sel], hy[sel], base)
        inside = shapely.contains_xy(R, cen[:, 0], cen[:, 2]) & up

        def mean(m):
            return (top.colour[m] * a[m, None]).sum(0) / max(a[m].sum(), 1e-9)
        col = mean(inside) if inside.any() else np.array([0.6, 0.4, 0.33])
        r = dict(poly=R, base=base, colour=np.clip(col, 0, 1), **fit)
        t = tiles.intersection(R) if tiles is not None and not tiles.is_empty else None
        if t is not None and t.area >= 40.0 and R.area - t.area >= 40.0 \
                and (inside & clay_face).any() and (inside & ~clay_face).any():
            # the fitted roof keeps one surface; its tiles and the rest take their own colours (fitted_roof)
            r.update(tiles=t, tile_colour=np.clip(mean(inside & clay_face), 0, 1),
                     colour=np.clip(mean(inside & ~clay_face), 0, 1))
        out.append(r)
    return out


def _rect_frame(R):
    """Minimum rotated rectangle of R -> (centre, long axis u, short axis v, half length, half width)."""
    c = np.asarray(R.minimum_rotated_rectangle.exterior.coords)[:4]
    e1, e2 = c[1] - c[0], c[2] - c[1]
    if np.linalg.norm(e1) < np.linalg.norm(e2):
        e1, e2 = e2, e1
    u, v = e1 / max(np.linalg.norm(e1), 1e-9), e2 / max(np.linalg.norm(e2), 1e-9)
    return c.mean(axis=0), u, v, 0.5 * np.linalg.norm(e1), 0.5 * np.linalg.norm(e2)


def _model_z(fit, x, z):
    """Roof height of a fitted model at plan points."""
    k, p = fit["model"], fit["params"]
    if k == "plane":
        return p[0] + p[1] * x + p[2] * z
    c, u, v, hl, hw = fit["frame"]
    l = (x - c[0]) * u[0] + (z - c[1]) * u[1]
    d = (x - c[0]) * v[0] + (z - c[1]) * v[1]
    if k == "gable":
        f = hw - np.abs(d)
    elif k == "gable_x":        # ridge across the short axis
        f = hl - np.abs(l)
    else:
        f = np.minimum(hw - np.abs(d), hl - np.abs(l))
    return p[0] + p[1] * f


def _fit_roof(R, x, z, y, base):
    """Least-squares roof over a region from the dataset roof heights at its cells: a plane (flat or mono-pitch),
    a gable (either axis) or a hip on the region's rotated rectangle; the simplest within 0.25 m of the best."""
    frame = _rect_frame(R)
    c, u, v, hl, hw = frame
    l = (x - c[0]) * u[0] + (z - c[1]) * u[1]
    d = (x - c[0]) * v[0] + (z - c[1]) * v[1]
    cands = []
    A = np.stack([np.ones_like(x), x - x.mean(), z - z.mean()], 1)
    sol, *_ = np.linalg.lstsq(A, y, rcond=None)
    p = np.array([sol[0] - sol[1] * x.mean() - sol[2] * z.mean(), sol[1], sol[2]])
    cands.append(("plane", p, 0.0))
    for k, f in (("gable", hw - np.abs(d)), ("gable_x", hl - np.abs(l)),
                 ("hip", np.minimum(hw - np.abs(d), hl - np.abs(l)))):
        B = np.stack([np.ones_like(f), f], 1)
        q, *_ = np.linalg.lstsq(B, y, rcond=None)
        if q[1] > 0.05:             # a ridge, not a valley
            cands.append((k, q, 0.25))
    best = None
    for k, prm, pen in cands:
        fit = {"model": k, "params": prm, "frame": frame}
        rms = float(np.sqrt(np.mean((_model_z(fit, x, z) - y) ** 2)))
        if best is None or rms + pen < best[0]:
            best = (rms + pen, rms, fit)
    _, rms, fit = best
    if rms > ROOF_RMS_M or float(np.min(_model_z(fit, x, z))) < base - 0.5:
        fit = {"model": "plane", "params": np.array([max(float(np.median(y)), base + 0.3), 0.0, 0.0]),
               "frame": frame}
        rms = float(np.sqrt(np.mean((fit["params"][0] - y) ** 2)))
    fit["rms"] = rms
    return fit


def _model_pieces(fit, R):
    """The region split where the model's height function changes plane -> [polygon]."""
    k = fit["model"]
    if k == "plane":
        return [R]
    c, u, v, hl, hw = fit["frame"]
    big = 4 * (hl + hw) + 10

    def P(pts):
        return shapely.Polygon([(c[0] + a_ * u[0] + b_ * v[0], c[1] + a_ * u[1] + b_ * v[1]) for a_, b_ in pts])
    if k == "gable":
        cells = [P([(-big, 0), (big, 0), (big, big), (-big, big)]), P([(-big, 0), (big, 0), (big, -big), (-big, -big)])]
    elif k == "gable_x":
        cells = [P([(0, -big), (0, big), (big, big), (big, -big)]), P([(0, -big), (0, big), (-big, big), (-big, -big)])]
    else:
        m = max(hl - hw, 0.0)
        cells = [P([(-m, 0), (m, 0), (m + big, big), (-m - big, big)]), P([(-m, 0), (m, 0), (m + big, -big), (-m - big, -big)]),
                 P([(m, 0), (m + big, big), (m + big, -big)]), P([(-m, 0), (-m - big, big), (-m - big, -big)])]
    out = []
    for g in cells:
        out += [q for q in _polys(R.intersection(g)) if q.area > 0.05]
    return out


ROOF_TOWER_M = 3.0      # a fitted roof whose lowest point stands this far over its mass is a tower of its own


def roof_lift(regions):
    """Highest low edge of a fitted roof region (>= MASS_MIN_M2) above the mass top under it, m: a roof floating
    over our wall top (a low terrace read as the eave, a pitched upper storey the flat massing missed) leaves the
    dataset's own walls between to be drawn as decimated faces, so the shard gate fails it (ROOF_TOWER_M)."""
    lift = 0.0
    for r in regions:
        if r["poly"].area < MASS_MIN_M2:
            continue
        pts = np.asarray(r["poly"].exterior.coords)
        lift = max(lift, float(np.min(_model_z(r, pts[:, 0], pts[:, 1]))) - r["base"])
    return lift


def _roof_masses(regions, masses):
    """Fitted roof regions standing well clear of the mass under them (a tower under a mono-pitch roof the flat
    top-surface massing could not see) become masses of their own: our facade up to the roof's low edge instead
    of a tall plain wall. Updates each region's base; -> masses (disjoint, mass 0 first, then by height)."""
    extra = []
    for r in regions:
        pts = np.asarray(r["poly"].exterior.coords)
        zmin = float(np.min(_model_z(r, pts[:, 0], pts[:, 1])))
        if zmin - r["base"] > ROOF_TOWER_M and r["poly"].area >= MASS_MIN_M2:
            extra.append((r["poly"], zmin))
            r["base"] = zmin
    if not extra:
        return masses
    eu = shapely.union_all([g for g, _ in extra])
    out = []
    for k, (g, h) in enumerate(masses):
        q = g.difference(eu)
        if q.area >= 1.0:
            out.append((q, h))
        elif k == 0:                    # mass 0 is never empty (its height is the eave)
            out.append((g, h))
    return out[:1] + sorted(out[1:] + extra, key=lambda t: t[1])


def fitted_roof(regions, wall_colour):
    """Our roof for regions whose dataset roof failed the shard gate: each region's fitted planes (earcut) in its
    roof colour, walls from the mass top up to the roof round its outline (gable ends, mono-pitch high sides)
    -> (tris (n,3,3) zone frame, colours (n,3))."""
    from zone_common import earcut_polygon
    T, C = [], []
    wc = np.clip(np.asarray(wall_colour, np.float64), 0, 1)
    for r in regions:
        fit, R, base = r, r["poly"], r["base"]
        tiles = r.get("tiles")
        for q in _model_pieces(fit, R):
            q = shapely.geometry.polygon.orient(q, 1.0)
            parts = [(q, r["colour"])]
            if tiles is not None and q.intersects(tiles):    # the clay tiles and the rest, one surface
                parts = [(p, r["tile_colour"]) for p in _polys(q.intersection(tiles))] + \
                    [(p, r["colour"]) for p in _polys(q.difference(tiles))]
            for qp, qc in parts:
                if qp.area < 0.05:
                    continue
                t2 = earcut_polygon(shapely.geometry.polygon.orient(qp, 1.0))
                if not len(t2):
                    continue
                # one plane per piece: evaluate at the piece's own vertices (exact for linear models)
                y = _model_z(fit, t2[..., 0].ravel(), t2[..., 1].ravel()).reshape(-1, 3)
                t3 = np.stack([t2[..., 0], np.maximum(y, base + 0.05), t2[..., 1]], -1)
                T.append(t3)
                C.append(np.repeat(np.asarray(qc, np.float64)[None], len(t3), 0))
            for ring in [q.exterior] + list(q.interiors):
                pts = np.asarray(ring.coords)
                for p0, p1 in zip(pts[:-1], pts[1:]):
                    mid = shapely.Point((p0 + p1) / 2)
                    if R.boundary.distance(mid) > 0.05 or np.hypot(*(p1 - p0)) < 0.05:
                        continue        # an inner seam between two roof planes: no wall
                    y0, y1 = _model_z(fit, np.array([p0[0], p1[0]]), np.array([p0[1], p1[1]]))
                    y0, y1 = max(y0, base + 0.05), max(y1, base + 0.05)
                    if max(y0, y1) - base < 0.1:
                        continue
                    a_, b_ = (p0[0], base, p0[1]), (p1[0], base, p1[1])
                    w = np.array([[a_, b_, (p1[0], y1, p1[1])], [a_, (p1[0], y1, p1[1]), (p0[0], y0, p0[1])]], np.float64)
                    nx, nz = (p1[1] - p0[1]), -(p1[0] - p0[0])        # this side's normal; outward faces out
                    out_ = R.contains(shapely.Point(mid.x + 0.1 * nx / max(np.hypot(nx, nz), 1e-9),
                                                    mid.y + 0.1 * nz / max(np.hypot(nx, nz), 1e-9)))
                    wn = np.cross(w[0, 1] - w[0, 0], w[0, 2] - w[0, 0])
                    if (wn[0] * nx + wn[2] * nz > 0) == out_:
                        w = w[:, [0, 2, 1]]
                    T.append(w)
                    C.append(np.repeat(wc[None], 2, 0))
    if not T:
        return np.zeros((0, 3, 3)), np.zeros((0, 3))
    T, C = np.concatenate(T), np.concatenate(C)
    n, a = tri_normals(T)
    keep = a > 1e-4
    T, C, n = T[keep], C[keep], n[keep]
    flip = (np.abs(n[:, 1]) > 0.3) & (n[:, 1] < 0)        # roofs face up
    T[flip] = T[flip][:, [0, 2, 1]]
    return T, C


def shard_metrics(P, regions):
    """Shard gate on a decimated roof piece P (zone frame) against its fitted regions -> dict: sliver (area share
    of triangles with quality < 0.2), dev (area-weighted angle in degrees between its up faces and the fitted
    model's normal), jag (outline length of its up faces' plan over the regions' outline), vert (steep area per
    m2 of roof) and pass."""
    res = {"sliver": 0.0, "dev": 0.0, "jag": 1.0, "vert": 0.0, "pass": True}
    if not len(P) or not regions:
        return res
    n, a = tri_normals(P)
    up = n[:, 1] > 0.3
    ua = float(a[up].sum())
    if ua < 1.0:
        return res
    res["sliver"] = float(a[_quality(P) < 0.2].sum() / max(a.sum(), 1e-9))
    res["vert"] = float(a[~up].sum() / ua)
    cen = P.mean(axis=1)
    num = den = 0.0
    for r in regions:
        sel = up & shapely.contains_xy(r["poly"], cen[:, 0], cen[:, 2])
        if not sel.any():
            continue
        e = 0.25          # model gradient by finite differences at each centroid -> its normal
        x, z = cen[sel, 0], cen[sel, 2]
        gx_ = (_model_z(r, x + e, z) - _model_z(r, x - e, z)) / (2 * e)
        gz_ = (_model_z(r, x, z + e) - _model_z(r, x, z - e)) / (2 * e)
        mn = np.stack([-gx_, np.ones_like(gx_), -gz_], 1)
        mn /= np.linalg.norm(mn, axis=1)[:, None]
        ang = np.degrees(np.arccos(np.clip((n[sel] * mn).sum(1), -1, 1)))
        num += float((ang * a[sel]).sum())
        den += float(a[sel].sum())
    res["dev"] = num / den if den > 0 else 0.0
    plan = shapely.union_all([t for t in shapely.polygons(P[up][:, :, [0, 2]]) if t.is_valid and t.area > 1e-4])
    rl = sum(r["poly"].length for r in regions)
    res["jag"] = float(plan.length / max(rl, 1e-6)) if not plan.is_empty else 1.0
    res["pass"] = bool(res["sliver"] <= SHARD_SLIVER and res["dev"] <= SHARD_DEV_DEG and res["jag"] <= SHARD_JAG
                       and res["vert"] <= SHARD_VERT)
    return res


def _piece_masses(gm, pfp, eave):
    """A chunk piece's share of the building's higher masses (those over this piece's eave), mass 0 the rest."""
    higher, taken = [], shapely.Polygon()
    for g, h in gm:
        if h <= eave + MASS_GAP_M:
            continue
        q = shapely.MultiPolygon([x for x in _polys(g.intersection(pfp).difference(taken)) if x.area >= 1.0])
        if q.area >= 1.0:
            higher.append((q, h))
            taken = taken.union(q)
    rest = pfp.difference(taken) if higher else pfp
    return [(rest, eave)] + sorted(higher, key=lambda t: t[1])


def _clean_region(g, hole_m2=150.0):
    """A mass plan without slivers: pieces under MASS_MIN_M2 and holes under hole_m2 (rooftop plant, light wells
    the dataset roof covers anyway) go, so a tower is a few wall runs, not a fringe of short edges."""
    keep = []
    for q in _polys(g):
        if q.area < MASS_MIN_M2:
            continue
        holes = [r for r in q.interiors if shapely.Polygon(r).area >= hole_m2]
        keep.append(shapely.Polygon(q.exterior, holes))
    return shapely.MultiPolygon(keep) if len(keep) > 1 else keep[0] if keep else shapely.Polygon()


def _mass_heights(masses, cen, up):
    """Per triangle centroid: the wall top of the mass under it (vertical faces: within 0.8 m of a higher mass
    count as its wall, so a tower's dataset walls go with the tower's own facade)."""
    H = np.full(len(cen), masses[0][1])
    for g, h in masses[1:]:
        gin = shapely.contains_xy(g, cen[:, 0], cen[:, 2])
        gnear = shapely.contains_xy(g.buffer(0.8), cen[:, 0], cen[:, 2])
        H = np.where((up & gin) | (~up & gnear), np.maximum(H, h), H)
    return H


def entry_masses(e):
    """[(polygon zone xz, wall top zone y)] of a hybrid entry (mass 0 first), cached."""
    if "masses" not in e:
        meta = e["lods"]["meta"]
        if "mass_h" in meta:
            gs = list(shapely.from_wkb(np.asarray(meta["mass_wkb"], np.uint8).tobytes()).geoms)
            e["masses"] = [(g, float(h) + e["dy"]) for g, h in zip(gs, np.asarray(meta["mass_h"]))]
        else:
            e["masses"] = [(e["fp"], e["eave_y"])]
    return e["masses"]


def mass_slabs(e, poly):
    """[(polygon, slab y)]: the slabs under the dataset roof inside poly, one per mass (disjoint)."""
    out = []
    for g, h in entry_masses(e):
        q = g.intersection(poly) if poly is not None else g
        if not q.is_empty and q.area > 1.0:
            out.append((q, h - SLAB_DROP_M))
    return out


def _pack(d):
    return {k: (np.asarray(v) if not isinstance(v, np.ndarray) else v) for k, v in d.items()}


def _lod_arrays(tris, col, mat):
    return {"P": tris.astype(np.float32), "C": np.round(np.clip(col, 0, 1) * 255).astype(np.uint8),
            "M": mat.astype(np.int16)}


def _decimate_piece(args):
    """Worker: one building's chunk pieces at their LOD targets. -> (row id, {chunk: {lod: arrays}}, materials).

    lods "2" "1" "0" (full mesh, near levels), "far", and for hybrid pieces "r2" "r1" "r0": the part above the
    eave only; "meta" holds mode (0 mesh, 1 hybrid), eave (dataset datum), wall colour."""
    row, cs, lat0, lon0, targets, fp_wkb, force_mesh, *more = args
    force_fb = bool(more and more[0])       # `force_fallback`: the shard gate fails it whatever its metrics
    tag = "-".join(f"{ck[0]}_{ck[1]}_" + "_".join(str(int(t)) for t in ts) for ck, ts in sorted(targets.items()))
    import hashlib
    key = f"{cs}{lat0:.6f}{lon0:.6f}{tag}{force_mesh}{hashlib.sha1(fp_wkb or b'').hexdigest()[:8]}" + ("fb" if force_fb else "")
    path = _cache_path(row, "lod" + hashlib.sha1(key.encode()).hexdigest()[:12])
    if path.is_file():
        d = np.load(path, allow_pickle=False)
        out = {}
        for k in d.files:
            if k == "materials":
                continue
            ck0, ck1, lod, what = k.split("|")
            out.setdefault((int(ck0), int(ck1)), {}).setdefault(lod, {})[what] = d[k]
        return row["id"], out, list(d["materials"])
    import shapely
    from zone_common import Proj
    g = GlbMesh.load(CACHE / row["file"])
    frame = Frame(Proj(lat0, lon0))
    sp = _split(g.tris, frame, cs)
    fp = shapely.from_wkb(fp_wkb) if fp_wkb else None
    base = float(g.tris[:, :, 1].min())
    out, flat = {}, {}
    gm = []             # the building's higher masses, measured on the whole mesh: a tower split by a chunk line
    if fp is not None and not force_mesh and len(sp) > 1:      # stays one tower, not a sliver per piece
        tz_all = frame.points(g.tris)
        e_all = _eave_and_walls(tz_all, g.colour, g.mat, fp, base)[0]
        gm = _masses(tz_all, fp, base, e_all)[1:] if e_all is not None else []
    for ck, ts in targets.items():
        ix = sp.get(ck)
        if ix is None or not len(ix):
            continue
        tz = frame.points(g.tris[ix])
        piece = GlbMesh(tz, g.colour[ix], g.mat[ix], g.materials)
        mode, eave, wc, masses = 0, None, None, None
        if fp is not None and not force_mesh and ts[0] > 0:
            box = shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs)
            pfp = fp.intersection(box) if len(sp) > 1 else fp
            if not pfp.is_empty:
                eave, share, wc = _eave_and_walls(tz, piece.colour, piece.mat, pfp, base)
                # shell hybrid by default: our clean facade walls on the OSM outline up to the dataset's eave,
                # the decimated dataset roof above; no roof level found -> our extrusion (mode 2)
                mode = 1 if eave is not None and eave > base + 2.5 else 2
                if mode == 1:
                    masses = _piece_masses(gm, pfp, eave) if len(sp) > 1 else _masses(tz, pfp, base, eave)
        elif ts[0] <= 0 and not force_mesh:     # far-only landmark (the Main Quad): roof forms over plain walls
            n_, a_ = tri_normals(tz)
            cy_ = tz.mean(axis=1)[:, 1]
            up_ = (n_[:, 1] > 0.5) & (cy_ > base + 2.5)
            if up_.any():
                o_ = np.argsort(cy_[up_])
                cum_ = np.cumsum(a_[up_][o_])
                eave = float(cy_[up_][o_][np.searchsorted(cum_, 0.1 * cum_[-1])])
                mode = 3
        if mode == 2:
            out[ck] = {"meta": {"mode": np.array(2), "eave": np.array(np.nan),
                                "wall": np.asarray((0.8, 0.75, 0.68), np.float32)}}
            for what, v in out[ck]["meta"].items():
                flat[f"{ck[0]}|{ck[1]}|meta|{what}"] = v
            continue
        res, gate = {}, None
        lods = () if mode in (1, 3) else ("far",) if ts[0] <= 0 else ("2", "1", "0", "far")
        for lod in lods:
            t = ts[{"2": 0, "1": 1, "0": 2, "far": 3}[lod]]
            tris, col, mat, _ = decimate(piece, max(4, int(t)))
            tris, col, mat = drop_hidden(tris, col, mat, base)
            res[lod] = _lod_arrays(tris, col, mat)
        if mode in (1, 3):
            cy = tz.mean(axis=1)[:, 1]
            nup, _ = tri_normals(tz)
            H = _mass_heights(masses, tz.mean(axis=1), nup[:, 1] > 0.5) if masses else eave
            above = (cy > H + 0.25) | ((nup[:, 1] > 0.5) & (cy > H - 0.5))
            if mode == 1:       # the roof stops at the OSM outline (our walls), eaves and overhangs included
                above &= _near_outline(tz, pfp)
            top = GlbMesh(tz[above], piece.colour[above], piece.mat[above], g.materials)
            for lod, t in zip(("r2", "r1", "r0", "far") if mode == 1 else ("far",),
                              (*(x * ROOF_SHARE for x in ts[:3]), ts[3]) if mode == 1 else (ts[3],)):
                if len(top):     # far: the roof only too; build_zone adds plain walls to the eave (hybrid_far)
                    tris, col, mat, _ = decimate(top, max(4, int(t)))
                    tris, col, mat = drop_hidden(tris, col, mat, eave)
                    if mode == 1:       # a collapse that still bridges a court between two wings
                        keep = _near_outline(tris, pfp)
                        tris, col, mat = tris[keep], col[keep], mat[keep]
                else:
                    tris, col, mat = np.zeros((0, 3, 3)), np.zeros((0, 3)), np.zeros(0, np.int32)
                res[lod] = _lod_arrays(tris, col, mat)
            if mode == 1 and len(top):  # shard gate: a roof that decimates to slivers and shards is drawn as
                pfp_ = pfp              # fitted roof planes instead (our clean quads in its colour)
                regions = roof_regions(top, pfp_, masses or [(pfp_, eave)])
                gate = shard_metrics(res["r2"]["P"].astype(np.float64), regions)
                gate["pass"] = gate["pass"] and not force_fb
                gate["lift"] = roof_lift(regions)
                gate["pass"] = gate["pass"] and gate["lift"] <= ROOF_TOWER_M
                if not gate["pass"]:
                    regions = roof_regions(top, pfp_, masses or [(pfp_, eave)], split_clay=True)
                    masses = _roof_masses(regions, masses or [(pfp_, eave)])
                    rt, rc = fitted_roof(regions, wc if wc is not None else (0.8, 0.75, 0.68))
                    for lod in ("r2", "r1", "r0", "far"):
                        res[lod] = _lod_arrays(rt, rc, np.full(len(rt), -1, np.int32))
        res["meta"] = {"mode": np.array(mode), "eave": np.array(eave if eave is not None else np.nan),
                       "wall": np.asarray(wc if wc is not None else (0.8, 0.75, 0.68), np.float32)}
        if mode == 1:
            res["meta"]["wall_mat"] = np.array(_wall_material(tz, piece.mat, eave), np.int32)
        if gate is not None:
            res["meta"]["gate"] = np.array([float(gate["pass"]), gate["sliver"], gate["dev"], gate["jag"],
                                            gate["vert"], gate.get("lift", 0.0)], np.float64)
        if masses:
            res["meta"]["mass_h"] = np.array([h for _, h in masses], np.float64)
            res["meta"]["mass_wkb"] = np.frombuffer(shapely.to_wkb(shapely.GeometryCollection(
                [g for g, _ in masses])), np.uint8)
        out[ck] = res
        for lod, arrs in res.items():
            for what, v in arrs.items():
                flat[f"{ck[0]}|{ck[1]}|{lod}|{what}"] = v
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part.npz")
    np.savez_compressed(tmp, materials=np.array(g.materials), **flat)
    tmp.replace(path)
    return row["id"], out, list(g.materials)


class Importer:
    """Dataset buildings for a zone (regions.yaml `ocm_buildings`), matched to OSM features by id.

    prepare() splits every wanted building into its zone-chunk pieces, gives each piece a near and far triangle
    target (the dataset's own density, scaled so a chunk's pieces share near_chunk_tris / far_chunk_tris), and
    decimates them in parallel (cached in tools/cache/stanford-ocm/lod/). records() then hands build_zone one
    record per piece with LODs for facade levels 2/1/0 and a far stand-in."""

    def __init__(self, cfg, proj, cs, log=print, root=CACHE):
        o = cfg.get("ocm_buildings") or {}
        self.opts = {**DEFAULTS, **{k: v for k, v in o.items() if k in DEFAULTS}}
        self.proj, self.cs, self.log = proj, float(cs), log
        self.frame = Frame(proj)
        self.rows = {}
        for row in buildings_meta(root):
            key = _row_key(row)
            if key is not None:
                self.rows[key] = row
        self.keep_ours = {str(v) for v in o.get("keep_ours", [])}
        self.force_mesh = {str(v) for v in o.get("force_mesh", [])}
        # one-off shard offenders the gate's metrics miss: drawn as fitted roof planes and banded masses anyway
        self.force_fallback = {str(v) for v in o.get("force_fallback", [])}
        self.wall_tint = {str(k): v for k, v in (o.get("wall_tint") or {}).items()}     # ident -> "#RRGGBB"
        self.saturation = float(o.get("saturation", 1.0))
        self.roof_tint = o.get("roof_tint")        # "#RRGGBB": the clay-tile roofs' mean (S1's terracotta)
        self.landmark_far = [str(v) for v in o.get("landmark_far", [])]
        self.pieces = {}            # row id -> {chunk: {lod: arrays}}
        self.materials = {}
        self.stats = {"matched": 0, "pieces": 0}

    def match(self, f):
        key = (f.get("kind"), int(f["id"]))
        if ident(*key) in self.keep_ours:
            return None
        return self.rows.get(key)

    def landmark_rows(self):
        by_ident = {ident(*k): r for k, r in self.rows.items()}
        return [by_ident[i] for i in self.landmark_far if i in by_ident]

    def prepare(self, features, jobs=1):
        from concurrent.futures import ProcessPoolExecutor
        rows, fps = {}, {}
        for f in features:
            r = self.match(f)
            if r is not None:
                rows[r["id"]] = r
                fps[r["id"]] = f["xz"]
        far_only = {r["id"] for r in self.landmark_rows()} - set(rows)
        for r in self.landmark_rows():
            rows.setdefault(r["id"], r)
        lat0, lon0 = self.proj.lat0, self.proj.lon0
        t0 = __import__("time").time()
        args = [(r, self.cs, lat0, lon0) for r in rows.values()]
        with ProcessPoolExecutor(max(1, jobs)) as ex:
            counts = dict(ex.map(_piece_counts, args, chunksize=8))
        o = self.opts
        want, want_far = {}, {}
        per_chunk, per_chunk_far = {}, {}
        for rid, cc in counts.items():
            for ck, n in cc.items():
                w = min(o["max_tris"], max(o["min_tris"], o["ratio"] * n)) if rid not in far_only else 0
                wf = min(o["landmark_far_max"] if rid in far_only else o["far_max"], max(o["far_min"], o["far_ratio"] * n))
                want[(rid, ck)], want_far[(rid, ck)] = w, wf
                per_chunk[ck] = per_chunk.get(ck, 0) + w
                per_chunk_far[ck] = per_chunk_far.get(ck, 0) + wf
        targets = {}
        for (rid, ck), w in want.items():
            k = min(1.0, o["near_chunk_tris"] / max(per_chunk[ck], 1))
            kf = min(1.0, o["far_chunk_tris"] / max(per_chunk_far[ck], 1))
            near = max(o["min_tris"] / 2, w * k) if rid not in far_only else 0
            far = max(4, want_far[(rid, ck)] * kf)
            targets.setdefault(rid, {})[ck] = tuple(int(round(near * LOD_FRACTIONS[l])) for l in (2, 1, 0)) + (int(far),)
        import shapely
        by_rid = {r["id"]: ident(*k) for k, r in self.rows.items()}
        args = [(rows[rid], self.cs, lat0, lon0, ts,
                 shapely.to_wkb(fps[rid]) if rid in fps else None, by_rid.get(rid) in self.force_mesh,
                 by_rid.get(rid) in self.force_fallback)
                for rid, ts in targets.items()]
        args.sort(key=lambda a: -sum(counts[a[0]["id"]].values()))     # biggest first: better packing
        if os.environ.get("OCM_SERIAL"):            # debugging: one at a time, naming each building
            for a_ in args:
                print("ocm:", a_[0]["id"], flush=True)
                rid, out, mats = _decimate_piece(a_)
                self.pieces[rid], self.materials[rid] = out, mats
        else:
            with ProcessPoolExecutor(max(1, jobs)) as ex:
                for rid, out, mats in ex.map(_decimate_piece, args):
                    self.pieces[rid], self.materials[rid] = out, mats
        self.rows_by_id = rows
        self._ident = {r["id"]: ident(*k) for k, r in self.rows.items()}
        self.far_only = far_only
        modes = collections.Counter(int(p["meta"]["mode"]) for v in self.pieces.values() for p in v.values())
        self.stats["hybrid_pieces"], self.stats["ours_pieces"] = modes[1], modes[2]
        gates = [p["meta"]["gate"] for v in self.pieces.values() for p in v.values() if "gate" in p["meta"]]
        self.stats["shard_gate"] = {"pass": int(sum(g[0] > 0.5 for g in gates)), "fail": int(sum(g[0] <= 0.5 for g in gates)),
                                    "fail_ids": sorted({self._ident.get(rid, str(rid)) for rid, v in self.pieces.items()
                                                        for p in v.values() if "gate" in p["meta"] and p["meta"]["gate"][0] <= 0.5})}
        self.stats.update(matched=len(rows) - len(far_only), pieces=sum(len(v) for v in self.pieces.values()),
                          dataset_tris=int(sum(sum(c.values()) for c in counts.values())),
                          near_tris_l2=int(sum(len((p.get("2") or p.get("r2") or {"P": ()})["P"]) for v in self.pieces.values()
                                               for p in v.values())),
                          far_tris=int(sum(len(p["far"]["P"]) for v in self.pieces.values() for p in v.values() if "far" in p)),
                          seconds=round(__import__("time").time() - t0, 1))
        self.log(f"ocm buildings: {self.stats}")
        return self.stats

    # -------------------------------------------------------------------- build_zone records
    def mesh(self, rid, arrays, dy):
        """LOD arrays -> zone_common.Mesh (colours as vertex colours; materials tagged via S4's table)."""
        from zone_common import Mesh
        m = Mesh()
        P = arrays["P"].astype(np.float64)
        P[..., 1] += dy
        C = self.adjust(rid, P, arrays["C"].astype(np.float64) / 255.0)
        M = arrays["M"]
        names = self.materials[rid]
        try:
            from stanford_ocm_materials import ocm_material
        except ImportError:
            ocm_material = None
        for mi in np.unique(M):
            sel = M == mi
            name = None
            if ocm_material is not None and 0 <= mi < len(names):
                name, _ = ocm_material(names[mi], tuple(C[sel].mean(axis=0)))
            if name:
                with m.material(name):
                    m.add_arrays(P[sel], C[sel])
            else:
                m.add_arrays(P[sel], C[sel])
        return m

    def adjust(self, rid, P, C):
        """Zone colour grading of the baked dataset colours: `saturation` (the dataset leans on its viewer's
        tonemapping and reads dull and grey under our flat light) and per-building `wall_tint` (the vertical
        faces' area-weighted mean is rescaled to the given colour)."""
        if self.saturation != 1.0 and len(C):
            lum = (C @ np.array([0.299, 0.587, 0.114]))[:, None]
            C = np.clip(lum + (C - lum) * self.saturation, 0, 1)
        if not len(C):
            return C
        n, a = tri_normals(P)
        tint = self.wall_tint.get(self._ident.get(rid)) if hasattr(self, "_ident") else None
        if tint:
            C = _rescale(C, a, np.abs(n[:, 1]) < 0.3, tint)
        if self.roof_tint:          # clay tile: up-facing, clearly red over green and blue
            clay = (n[:, 1] > 0.4) & (C[:, 0] > 1.12 * C[:, 1]) & (C[:, 0] > 1.2 * C[:, 2])
            C = _rescale(C, a, clay, self.roof_tint)
        return C

    def ground_offset(self, rid, ground_y):
        """dy that seats the dataset mesh's lowest point 0.15 m into our terrain under the footprint."""
        return float(ground_y) - float(self.rows_by_id[rid]["bounds"][1]) - 0.15

    def records(self, f, fp_xz, ground_y, chunk_box, y_at=None):
        """-> [(chunk, ocm entry)] for a matched feature; entry goes into a build_zone record as rec['ocm'].
        y_at(x, z): terrain, for the highest ground round the outline (a mesh-mode collider stands above it)."""
        row = self.match(f)
        if row is None or row["id"] not in self.pieces:
            return []
        rid = row["id"]
        dy = self.ground_offset(rid, ground_y)
        berm = ground_y
        if y_at is not None:
            edge = fp_xz.buffer(1.0).boundary
            berm = max([ground_y] + [float(y_at(*edge.interpolate(d).coords[0])) for d in np.arange(0, edge.length, 2.0)])
        out = []
        for ck, lods in self.pieces[rid].items():
            piece_fp = fp_xz.intersection(chunk_box(*ck)) if len(self.pieces[rid]) > 1 else fp_xz
            meta = lods["meta"]
            if int(meta["mode"]) == 2:          # no dataset roof level: our extrusion stays
                continue
            hybrid = int(meta["mode"]) == 1
            out.append((ck, {"rid": rid, "lods": lods, "dy": dy, "fp": piece_fp, "base_y": ground_y, "hybrid": hybrid,
                             "berm_y": berm,
                             "eave_y": float(meta["eave"]) + dy if hybrid else None,
                             "wall": self.wall_colour(rid, lods), "wall_tile": self.wall_tile(rid, lods),
                             "bay_tile": self.bay_tile(rid, lods)}))
        for _, e in out:                # part_walks: a part's roof can come from every chunk piece
            e["siblings"] = [x for _, x in out if x["hybrid"]]
        return out

    def hybrid_far(self, e, polys, base_y):
        """Far stand-in of a hybrid piece: the dataset roof's far LOD over plain walls up to the eave (as near)."""
        from zone_buildings import walls
        m = self.mesh(e["rid"], e["lods"]["far"], e["dy"])
        for p in polys:                 # whole outline: towers' far walls start at the eave (mass_records)
            for q in _polys(p.simplify(1.0)):
                if q.area > 4.0:
                    walls(m, shapely.geometry.polygon.orient(q, 1.0), base_y, e["eave_y"], np.clip(e["wall"], 0, 1))
        return m.bake()

    def landmark_far_meshes(self, T, polys):
        """{chunk: [(P, C)]}: dataset far stand-ins for the hero landmarks (`landmark_far`), in place of
        zone_far.landmark_standin's boxes: the Quad keeps its hips and arcade rhythm past the near range."""
        by_key = {(f.get("kind"), int(f["id"])): f for f in polys}
        out = {}
        for row in self.landmark_rows():
            f = by_key.get(_row_key(row))
            gy = float(T.min_under(f["xz"])) if f is not None else float(row["bounds"][1]) + ORIGIN_H - T.y_ref
            for ck, pc in self.far_pieces(row["id"], gy, f["xz"] if f is not None else None).items():
                out.setdefault(ck, []).append(pc)
        return out

    def far_pieces(self, rid, ground_y, fp=None):
        """{chunk: (P, C baked)} far stand-ins of a landmark (our hero model keeps the near view): the dataset roof
        above the eave over plain walls on the footprint (mode 3), or the whole decimated mesh."""
        dy = self.ground_offset(rid, ground_y)
        out = {}
        for ck, lods in self.pieces.get(rid, {}).items():
            if "far" not in lods:
                continue
            if int(lods["meta"]["mode"]) == 3 and fp is not None:
                e = {"rid": rid, "lods": lods, "dy": dy, "eave_y": float(lods["meta"]["eave"]) + dy,
                     "wall": self.wall_colour(rid, lods)}
                piece = fp.intersection(shapely.box(ck[0] * self.cs, ck[1] * self.cs, (ck[0] + 1) * self.cs,
                                                    (ck[1] + 1) * self.cs))
                out[ck] = self.hybrid_far(e, [] if piece.is_empty else [piece], ground_y)
            else:
                out[ck] = self.mesh(rid, lods["far"], dy).bake()
        return out

    def _wall_meta(self, rid, lods):
        """-> (wall material index, wall colour) of a piece: the cached meta, except under a clay tile roof, where
        glazing is not the wall (opaque_wall): the Alumni Center's windows outvote its stone (2,637 m2 to 2,388)."""
        meta = lods["meta"]
        mi = int(meta["wall_mat"]) if "wall_mat" in meta else -1
        names = self.materials.get(rid) or []
        wc = np.asarray(meta["wall"], float)
        if 0 <= mi < len(names) and GLASS_RE.search(str(names[mi])) and self._clay_roofed(rid) \
                and int(meta["mode"]) == 1:
            ck = next((k for k, v in self.pieces.get(rid, {}).items() if v is lods), None)
            alt = opaque_wall(self.rows_by_id[rid], self.proj, self.cs, ck, float(meta["eave"])) \
                if ck is not None else None
            if alt is not None:
                mi, wc = alt
        return mi, wc

    def wall_tile(self, rid, lods):
        """The world-set tile (S4's stanford_ocm_materials table) of the piece's main wall material, or None
        (glass, metal, an unmapped name): our shell walls wear it instead of plain vertex colour."""
        mi, wc = self._wall_meta(rid, lods)
        names = self.materials.get(rid) or []
        if not 0 <= mi < len(names):
            return None
        try:
            from stanford_ocm_materials import ocm_material
        except ImportError:
            return None
        name, _ = ocm_material(names[mi], tuple(wc))
        return name if name in WALL_TILES else None     # a mansard's slate or shingle stays on the roof

    def bay_tile(self, rid, lods):
        """Window bay tile of a shell (tools/textures/campus_facades, tinted by the wall colour): a round-headed window
        on masonry, a punched window in concrete for concrete and precast walls (EVGR), else a glazing band over a
        spandrel."""
        mi, _ = self._wall_meta(rid, lods)
        names = self.materials.get(rid) or []
        name = str(names[mi]).lower() if 0 <= mi < len(names) else ""
        tile = self.wall_tile(rid, lods)
        meta = lods["meta"]
        top = max([float(meta["eave"])] + [float(h) for h in np.asarray(meta.get("mass_h", []), float).ravel()])
        low = top - float(self.rows_by_id[rid]["bounds"][1]) <= CLASSICAL_MAX_M
        if (tile in MASONRY_TILES and low) or (hasattr(self, "_ident") and self._ident.get(rid) in self.wall_tint):
            return "bay_classical"      # low sandstone / brick and the tinted landmarks (Green): a round-headed window
        if tile == "stucco" and low and self._clay_roofed(rid):
            return "bay_classical"      # Spanish Colonial / Mission Revival (Old Union, the Clubhouse, Lagunita Court,
            #                             Toyon): stucco under red tile has arched windows, not glazing bands
        punched = re.search(r"concrete|precast|brutal|board|evgr", name) or tile in ("concrete", "precast_panel")
        return "bay_brutalist" if punched else "bay_modern"

    def _clay_roofed(self, rid):
        """Whether the building's dataset model has a clay tile roof material (stanford_ocm_materials' clay tiles)."""
        from stanford_ocm_materials import ocm_material
        return any(ocm_material(str(n))[0] in CLAY_TILES for n in self.materials.get(rid) or [])

    def wall_colour(self, rid, lods):
        """The zone's wall_tint for a landmark (the Quad's dressed stone), else the piece's measured wall colour
        graded like the dataset's own faces (adjust: `saturation`), so shell walls meet the roof storeys."""
        tint = self.wall_tint.get(self._ident.get(rid)) if hasattr(self, "_ident") else None
        if tint:
            return np.array([int(tint[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0
        c = np.asarray(self._wall_meta(rid, lods)[1], np.float64)
        lum = float(c @ np.array([0.299, 0.587, 0.114]))
        return np.clip(lum + (c - lum) * self.saturation, 0, 1)


def _rescale(C, area, sel, hexcol):
    """Scale the selected colours (linear light, per channel) so their area-weighted mean is hexcol."""
    if not sel.any():
        return C
    want = srgb_to_linear(np.array([int(hexcol[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0)
    lin = srgb_to_linear(C[sel])
    have = (lin * area[sel, None]).sum(0) / max(area[sel].sum(), 1e-9)
    C = C.copy()
    C[sel] = linear_to_srgb(np.clip(lin * (want / np.maximum(have, 1e-3)), 0, 1))
    return C


def make(rec, roof_parts=None, split_tex=None):
    """build_zone.make_building for a dataset record: the LOD for rec['level'] -> (P, C, walks); textured
    triangles go to rec['T'] (split_tex) and roof triangles to roof_parts (pitched-roof colliders)."""
    e = rec["ocm"]
    imp = e["importer"]
    lod = {2: "2", 3: "2", 1: "1", 0: "0"}.get(rec["level"], "0")
    if e["hybrid"]:             # a chunk piece of a hybrid building: its part above the eave (the walls are rec's)
        m = imp.mesh(e["rid"], e["lods"]["r" + lod], e["dy"])
    else:
        arrays = e["lods"].get(lod) or e["lods"]["2"]
        m = imp.mesh(e["rid"], arrays, e["dy"])
    if not e["hybrid"]:         # plazas, steps and floors at grade: our ground draws them, and they are no roof
        m = _drop_low_floors(m, rec["base_y"] + LOW_FLOOR_M)
    if split_tex is not None:
        P, C, TX = split_tex(m)
    else:
        (P, C), TX = m.bake(), None
    rec["T"] = TX
    allP = P if TX is None else np.concatenate([P, TX[0]])
    n, _ = tri_normals(allP) if len(allP) else (np.zeros((0, 3)), np.zeros(0))
    up = n[:, 1] > 0.35
    if roof_parts is not None:          # one roof list per part (build_zone zips parts, walks, roof_parts)
        roof_parts.append([(allP[up], float(allP[up][:, :, 1].min()))] if up.any() else [])
        roof_parts.extend([] for _ in range(len(rec.get("parts") or [1]) - 1))
    if rec.get("far") is None:
        rec["far"] = (imp.hybrid_far(e, [] if rec.get("ocm_piece") else [e["fp"]], rec["base_y"]) if e["hybrid"]
                      else imp.mesh(e["rid"], e["lods"]["far"], e["dy"]).bake())
    # a collider top the player can never step onto, nor walk onto from the ground round it (the stadium bowl
    # is sunk into its berm: walk QA 2026-12-09)
    floor = max(rec["base_y"], e.get("berm_y", rec["base_y"])) + MIN_TOP_M
    whole = max(floor, roof_mean(allP, None, rec["top_y"]))
    return P, C, [max(floor, roof_mean(allP, p, whole)) for p in (rec.get("parts") or [None])]


LOW_FLOOR_M = 1.0       # mesh mode: upward faces lower than this over the base are dropped (grade, steps)
MIN_TOP_M = 2.5         # collider tops at least this over the base: no dataset building can be walked onto
SLAB_DROP_M = 0.4       # hybrid: our roof slab under the dataset roof, this far below the eave (shows through gaps)


def _drop_low_floors(m, y):
    """zone_common.Mesh without its upward faces lying entirely below y."""
    from zone_common import Mesh
    P, C, T = m.arrays()
    if not len(P):
        return m
    M, G = m.mats()
    n, _ = tri_normals(P)
    keep = ~((n[:, 1] > 0.5) & (P[:, :, 1].max(axis=1) < y))
    if keep.all():
        return m
    out = Mesh()
    out._P, out._C, out._two, out._M, out._G = [P[keep]], [C[keep]], [T[keep]], [M[keep]], [G[keep]]
    return out


def roof_mean(P, poly, fallback):
    """Plan-area-weighted mean height of the upward faces of P whose centroid lies in poly (all of them when poly
    is None): a collider's top_dm is the roof height the mesh shows (test_zone.test_collider_top_dm_matches_roof_mesh)."""
    if not len(P):
        return fallback
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1)
    up = (n[:, 1] / np.maximum(ln, 1e-12)) > 0.3
    if poly is not None:
        cen = P.mean(axis=1)
        up &= shapely.contains_xy(poly, cen[:, 0], cen[:, 2])
    area = 0.5 * np.abs(n[up, 1])
    if area.sum() < 1e-6:
        return fallback
    return float((P[up].mean(axis=1)[:, 1] * area).sum() / area.sum())


def part_walks(rec, walks):
    """Collider tops for a hybrid record's parts: the dataset roof over each part (only the first part's
    roof_factory call adds the roof piece, so detailed_building leaves the others at the eave)."""
    P = roof_triangles(rec)
    return [ring_walk(rec, P, p) for p in rec["parts"]]


def ring_walk(rec, P, p):
    """Collider top over polygon p of a hybrid building: the plan-area-weighted mean of the dataset's upward
    faces in p and the mass slabs under them (what test_zone's top_dm check measures), never below the floor."""
    e = rec["ocm"]
    hu = e.get("higher_union")
    if rec.get("ocm_mass") is None and hu is not None and not hu.is_empty:
        q = p.difference(hu)            # the podium; each tower over it has its own collider at its own top
        p = q if q.area >= 4.0 else p           # as collider_parts (all tower: no podium ring, any top)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1)
    cen = P.mean(axis=1)
    up = ((n[:, 1] / np.maximum(ln, 1e-12)) > 0.3) & shapely.contains_xy(p, cen[:, 0], cen[:, 2])
    a = 0.5 * np.abs(n[up, 1])
    num, den = float((cen[up, 1] * a).sum()), float(a.sum())
    for g, y in e.get("slab_set") or mass_slabs(e, None):
        q = g.intersection(p)
        if not q.is_empty:
            num, den = num + q.area * y, den + q.area
    floor = max(rec["base_y"], e.get("berm_y", rec["base_y"])) + MIN_TOP_M
    return max(floor, num / den) if den > 1e-9 else floor


def ring_colliders(rec, poly, walk):
    """[(hole-free ring polygon, top)] for a hybrid record's collider polygon: each ring at the roof the pack
    shows over it (near roof piece + slabs, and the far stand-in: test_zone's top_dm measures every LOD), so a
    podium ring, a tower ring and the slivers between them each stand at their own roof."""
    from zone_buildings import collider_rings
    e = rec.get("ocm")
    if e is None or not e.get("hybrid"):
        return [(poly, walk)]
    if "_ring_P" not in rec:
        P = [roof_triangles(rec)]
        for x in e.get("siblings") or [e]:
            Q = np.asarray(x["lods"].get("far", {}).get("P", np.zeros((0, 3, 3))), np.float64).reshape(-1, 3, 3)
            if len(Q):
                Q = Q.copy()
                Q[..., 1] += x["dy"]
                P.append(Q)
        P = np.concatenate(P)
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        up = (n[:, 1] / np.maximum(np.linalg.norm(n, axis=1), 1e-12)) > 0.3
        cen = P[up].mean(axis=1)
        rec["_ring_P"] = (cen, 0.5 * np.abs(n[up, 1]))
    cen, a = rec["_ring_P"]
    slabs = e.get("slab_set") or mass_slabs(e, None)
    towers = slabs[1:]                  # far: the towers' stand-ins have their slab too, the podium's none
    floor = max(rec["base_y"], e.get("berm_y", rec["base_y"])) + MIN_TOP_M
    out = []
    for p in zone_polys(poly):
        for ring in collider_rings(p):
            R = shapely.Polygon(ring)
            inside = shapely.contains_xy(R, cen[:, 0], cen[:, 2])
            num, den = float((cen[inside, 1] * a[inside]).sum()), float(a[inside].sum())
            for k, (g, y) in enumerate(slabs + towers):
                q = g.intersection(R)
                if not q.is_empty:
                    num, den = num + q.area * y, den + q.area
            top = max(floor, num / den) if den >= 0.3 * R.area and den > 1e-9 else walk
            out.append((R, top))
    return out


def zone_polys(g):
    return _polys(g) if g.geom_type != "Polygon" else [g]


def roof_triangles(rec):
    """All chunk pieces' dataset roof triangles at the record's level (zone y), for ring_walk."""
    e = rec["ocm"]
    lod = {2: "r2", 3: "r2", 1: "r1", 0: "r0"}.get(rec["level"], "r0")
    Ps = []
    for x in e.get("siblings") or [e]:
        Q = np.asarray(x["lods"][lod]["P"], np.float64)
        if len(Q):
            Q = Q.copy()
            Q[..., 1] += x["dy"]
            Ps.append(Q)
    return np.concatenate(Ps) if Ps else np.zeros((0, 3, 3))


def setup_masses(rec, e_main):
    """For a hybrid building's main record: every chunk piece's higher masses, the union they take from mass 0,
    and the slab set (mass 0 over the record's parts at its eave, each higher mass at its top) that ring_walk
    and HybridRoof share. -> [(polygon, top y)] of the higher masses."""
    sibs = e_main.get("siblings") or [e_main]
    by_h = collections.defaultdict(list)     # one tower split by chunk lines: its pieces share the height
    for x in sibs:
        for g, h in entry_masses(x)[1:]:
            by_h[round(h, 2)].append(g)
    higher = [(shapely.union_all(gs).buffer(0.01, join_style="mitre").buffer(-0.01, join_style="mitre"), h)
              for h, gs in sorted(by_h.items())]
    base = shapely.union_all(rec["parts"])
    higher = [(g.intersection(base), h) for g, h in higher]     # this record's own outline only
    higher = [(shapely.MultiPolygon([q for q in _polys(g) if q.area >= 20.0]), h) for g, h in higher]   # as mass_records
    higher = [(g, h) for g, h in higher if g.area >= 1.0]
    if higher:      # podium pieces left between towers and the outline: slivers, and pieces whose dataset roof
        hu = shapely.union_all([g for g, _ in higher])      # stands at a tower's height, join the tower they touch
        P = roof_triangles(rec)
        for q in _polys(base.difference(hu)):
            if q.area >= 400.0:
                continue
            near = [i for i in range(len(higher)) if higher[i][0].distance(q) < 0.5]
            if not near:
                continue
            m = roof_mean(P, q, None) if q.area >= 20.0 else None
            if m is not None and m > e_main["eave_y"] + MASS_GAP_M:
                k = min(near, key=lambda i: abs(higher[i][1] - m))
            elif q.area < 20.0:
                k = near[0]
            else:
                continue
            higher[k] = (shapely.union_all([higher[k][0], q.buffer(0.05, join_style="mitre")]), higher[k][1])
    hu = shapely.union_all([g for g, _ in higher]) if higher else shapely.Polygon()
    slab_set = [(base.difference(hu) if higher else base, e_main["eave_y"] - SLAB_DROP_M)] + \
        [(g, h - SLAB_DROP_M) for g, h in higher]
    for x in sibs:
        x["slab_set"], x["higher_union"] = slab_set, hu
    return higher


def mass_records(rec, e_main, make_building):
    """Extra building records for the higher masses (towers over a podium): our facade up to each mass's top
    with a slab under the dataset roof (MassRoof). Call setup_masses first. -> [(record, walks)]."""
    out = []
    for g, h in setup_masses(rec, e_main):
        parts = [q for q in _polys(g) if q.area >= 20.0]
        if not parts:
            continue
        # the tower's facade starts just under the podium eave: below it the record's own walls (on the outline)
        # or the podium's volume (inside) show, and two coincident walls would z-fight; ribbon windows (level 1)
        # keep a tower's storeys cheap; cut with its podium (detail_priority 1) when its chunk is over the cap
        y0 = min(e_main["eave_y"], h - 2.5) - 0.5
        st = copy.copy(rec["st"])
        st.ribbon_rows, st.ribbon_margin = 99, 0.0      # a tower bands every storey even over a low podium
        mr = {"parts": parts, "base_y": y0, "floor_y": rec["base_y"], "top_y": h, "st": st,
              "roof_col": rec["roof_col"], "roof": "flat", "level": min(rec["level"], 1), "id": rec["id"],
              "boxes": False, "passages": [], "canopy": False, "min_h": rec.get("min_h", 0.0), "ocm": e_main,
              "ocm_mass": h, "detail_priority": 1, "night_profile": rec.get("night_profile", "default")}
        mr["P"], mr["C"], walks = make_building(mr)
        mr["walks"] = walks
        mr["far"] = _walls_far(shapely.union_all(parts).simplify(1.0), y0, h, e_main["wall"])
        out.append((mr, walks))
    return out


WALL_TILES = {"stucco", "concrete", "precast_panel", "siding_lap", "brick_red", "ocm_buff_brick", "ocm_quad_sandstone",
              "ocm_rockface", "ocm_rubble", "ocm_church_stone", "limestone_ashlar"}     # Importer.wall_tile
MASONRY_TILES = {"ocm_quad_sandstone", "ocm_buff_brick", "limestone_ashlar", "ocm_rockface", "ocm_rubble",
                 "ocm_church_stone", "brick_red"}
CLASSICAL_MAX_M = 22.0  # ... up to this height (the 2019 hospital's stone-named panels stay modern bands)
CLAY_TILES = {"ocm_clay_field", "ocm_church_tile"}      # a stucco shell under one of these: the Mission bay too
BAY_SHADE = 0.985      # the bay quads' vertex colour (the tile is tinted by it): the wall's, told apart exactly
WINDOW_SHADE = 0.55    # a shell's window bands: the wall colour darkened (glass in the wall's tone, not navy)
WINDOW_FRAC = 0.45     # ... this share of each storey; the rest is the solid sill / spandrel strip


def storey_ribbons(rec, min_h=10.0, textured=True):
    """Facade style of a hybrid shell (its own copy; call after the wall colour is set): window bands a darker
    shade of the wall, WINDOW_FRAC of each storey high, so a tall concrete or stucco block reads as punched
    storeys rather than navy-and-white stripes. Taller than min_h: level-1 facades draw a band on every storey,
    corner to corner, not the ground floor only (a 20 m dataset podium with one ribbon reads as a beige box)."""
    import copy
    st = rec["st"] = copy.copy(rec["st"])
    st.window = np.clip(np.asarray(st.wall, float) * WINDOW_SHADE, 0, 1)
    st.win_frac, st.win_h = WINDOW_FRAC, 99.0
    if textured and (rec.get("ocm") or {}).get("bay_tile"):
        # level 1: one bay-tiled quad a wall from plinth to cornice (u = bays, v = storeys; wall_tex / bay_uv), so a
        # tower keeps its storeys of windows for 2 triangles a wall where per-storey ribbons cost 4 a storey
        st.bay = np.clip(np.asarray(st.wall, float) * BAY_SHADE, 0, 1)
        st.bay_level0 = True    # the bay quad costs what a plain wall does: a budget cut to level 0 keeps the windows
    if rec["top_y"] - rec["base_y"] > min_h:
        st.ribbon_rows = 99
        st.ribbon_margin = 0.0       # one quad a storey a wall: a tower's ribbons fit its chunk's budget


def wall_tex(m, rec):
    """Tag a hybrid shell's wall faces (wall colour and its shades; not the window bands) with the piece's wall
    tile (Importer.wall_tile), so the walls read as the dataset's own brick, stucco or concrete."""
    from models import texmap
    from zone_buildings import WALL_FOOT_DARK
    from zone_common import material_id
    e, st, n = rec.get("ocm") or {}, rec["st"], 0
    bay = getattr(st, "bay", None)
    if bay is not None and e.get("bay_tile") and len(m):
        _, C, _ = m.arrays()
        M, _ = m.mats()
        refs = np.stack([bay, bay * WALL_FOOT_DARK])
        hit = (np.abs(C[:, :, None, :] - refs[None, None]).max(axis=-1) < 2e-4).any(axis=-1).all(axis=-1) & (M <= 0)
        M[hit] = material_id(e["bay_tile"])
        n += int(hit.sum())
    tile = e.get("wall_tile")
    if tile:
        n += texmap.assign(m, [(st.window, ""), (st.wall, tile)])
    return n


def bay_uv(rec, max_repeats=120):
    """After split_tex: the bay-tiled wall quads (wall_tex) get whole bays (st.spacing) across and whole storeys
    (st.floor_h) up over each wall FACE (zone_common.face_fit_uv, as campus_buildings.texture_arrays lays the campus
    bay tiles): a quad cut by a covered stretch or a neighbour keeps one mapping, no window cut at a corner or eave."""
    from zone_common import face_fit_uv, material_id
    T, tile = rec.get("T"), (rec.get("ocm") or {}).get("bay_tile")
    if not T or not tile:
        return 0
    P, _, UV, M = T
    sel = np.flatnonzero(M == material_id(tile))
    if not len(sel):
        return 0
    st = rec["st"]
    UV[sel] = face_fit_uv(np.asarray(P[sel], np.float64), st.spacing, st.floor_h, max_repeats=max_repeats)
    return len(sel)


def collider_parts(rec, polys):
    """A hybrid record's collider polygons less its towers' plan (each tower has its own collider at its top),
    so a podium ring's top is the podium roof the mesh shows."""
    hu = (rec.get("ocm") or {}).get("higher_union")
    if hu is None or hu.is_empty:
        return polys
    out = []
    for p in polys:
        q = p.difference(hu.buffer(-0.05, join_style="mitre"))
        out += [g for g in _polys(q) if g.area >= 4.0]     # a part all tower: the towers' colliders only
    return out


class MassRoof:
    """roof_factory object of a mass record: walls to the mass top, a slab just under the dataset roof."""

    def __init__(self, poly, top, colour):
        self.poly, self.eave, self.colour = poly, top, colour

    def add(self, mesh, roof_colour, wall_colour):
        from zone_buildings import flat_roof
        for q in _polys(self.poly):
            if q.area >= LID_MIN_M2:
                flat_roof(mesh, shapely.geometry.polygon.orient(q, 1.0), self.eave - SLAB_DROP_M, self.colour)


def _walls_far(g, y0, y1, colour):
    from zone_common import Mesh
    from zone_buildings import walls, flat_roof
    m = Mesh()
    for q in _polys(g):
        if q.area > 4.0:
            q = shapely.geometry.polygon.orient(q, 1.0)
            walls(m, q, y0, y1, np.clip(colour, 0, 1))
            flat_roof(m, q, y1 - SLAB_DROP_M, np.clip(colour, 0, 1) * 0.8)
    return m.bake()


class HybridRoof:
    """zone_buildings.detailed_building roof_factory object for a hybrid record: our facade walls run to the
    dataset's eave, and the dataset mesh above the eave (roof, parapets, upper storeys of taller parts) is the roof.
    The first part of a record adds the whole roof piece; later parts (split by passages) add nothing."""

    def __init__(self, rec, poly=None):
        self.rec, self.poly, self.eave = rec, poly, rec["ocm"]["eave_y"]

    def add(self, mesh, roof_colour, wall_colour):
        e = self.rec["ocm"]
        if self.poly is not None and not self.poly.is_empty:     # every part: the mass-0 slab under the dataset roof
            from zone_buildings import flat_roof
            hu = e.get("higher_union")
            for q in _polys(self.poly.difference(hu) if hu is not None and not hu.is_empty else self.poly):
                if q.area >= LID_MIN_M2:
                    flat_roof(mesh, shapely.geometry.polygon.orient(q, 1.0), self.eave - SLAB_DROP_M, e["slab"])
        if self.rec.get("_roof_done"):
            return
        self.rec["_roof_done"] = True
        lod = {2: "r2", 3: "r2", 1: "r1", 0: "r0"}.get(self.rec["level"], "r0")
        mesh.extend(e["importer"].mesh(e["rid"], e["lods"][lod], e["dy"]))


LID_MIN_M2 = 2.0


def roof_cover(e):
    """Plan coverage of the hybrid record's dataset roof (every r2 triangle projected), cached on the entry."""
    if "cover" not in e:
        P = np.asarray(e["lods"]["r2"]["P"], np.float64)
        tris = shapely.polygons(P[:, :, [0, 2]]) if len(P) else []
        tris = [t for t in tris if t.is_valid and t.area > 1e-4]
        e["cover"] = (shapely.union_all(tris).buffer(0.25, quad_segs=1, join_style="mitre").simplify(0.2)
                      if tris else shapely.Polygon())
    return e["cover"]


def lid(e, poly):
    """The part of poly the dataset roof leaves open (holes, missing panels): our lid fills only that."""
    g = poly.difference(roof_cover(e))
    if g.is_empty:
        return g
    return g.buffer(-0.4, join_style="mitre").buffer(0.4, join_style="mitre").simplify(0.3).intersection(poly)


def _polys(g):
    return [g] if g.geom_type == "Polygon" else [q for q in getattr(g, "geoms", []) if q.geom_type == "Polygon"]


def roof_factory(rec):
    """-> roof_factory(poly) for build_zone.make_building on a hybrid record (None when it has no roof piece)."""
    e = rec["ocm"]
    if rec.get("ocm_mass") is not None:
        col = e.get("slab", np.clip(np.asarray(e["wall"], np.float64) * 0.8, 0, 1))
        return lambda poly: MassRoof(poly, rec["ocm_mass"], col)
    if not len(e["lods"]["r2"]["P"]):
        return None
    if "slab" not in e:                 # the lid takes the dataset roof's mean colour
        r = e["lods"]["r2"]
        _, a = tri_normals(np.asarray(r["P"], np.float64))
        C = e["importer"].adjust(e["rid"], np.asarray(r["P"], np.float64), np.asarray(r["C"], np.float64) / 255.0)
        e["slab"] = np.clip((C * a[:, None]).sum(0) / max(a.sum(), 1e-9) * 0.85, 0, 1)
    rec.pop("_roof_done", None)
    return lambda poly: HybridRoof(rec, poly)


def fetch(root=CACHE, jobs=8, log=print):
    """Download the metadata, licence files and every building GLB (sha256-checked; present files are kept)."""
    import hashlib
    from concurrent.futures import ThreadPoolExecutor
    import requests
    root = Path(root)
    s = requests.Session()
    for name in ("metadata/buildings.json", "metadata/frame.json", "metadata/release.json", "README.md",
                 "ATTRIBUTION.txt", "NOTICE.txt", "LICENCE.txt"):
        p = root / name
        if not p.is_file():
            p.parent.mkdir(parents=True, exist_ok=True)
            r = s.get(BASE_URL + name, timeout=120)
            r.raise_for_status()
            p.write_bytes(r.content)

    def get(row):
        p = root / row["file"]
        if p.is_file() and p.stat().st_size == row["bytes"]:
            return 0
        p.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(5):
            try:
                r = s.get(BASE_URL + row["file"], timeout=120)
            except requests.RequestException:
                continue
            if r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == row["sha256"]:
                tmp = p.with_suffix(".part")
                tmp.write_bytes(r.content)
                tmp.replace(p)
                return 1
        log(f"FAILED {row['file']}")
        return -1

    with ThreadPoolExecutor(jobs) as ex:
        res = list(ex.map(get, buildings_meta(root)))
    log(f"stanford-ocm: {res.count(1)} downloaded, {res.count(0)} cached, {res.count(-1)} failed")
    return res.count(-1) == 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fetch":
        sys.exit(0 if fetch() else 1)
    if len(sys.argv) > 2 and sys.argv[1] == "info":
        g = GlbMesh.load(sys.argv[2])
        print(len(g), "tris")
        u, c = np.unique(g.mat, return_counts=True)
        for i, n in sorted(zip(u, c), key=lambda t: -t[1]):
            cols = g.colour[g.mat == i].mean(axis=0)
            print(f"  {g.materials[i]:40s} {n:7d}  rgb {(cols * 255).astype(int)}")
