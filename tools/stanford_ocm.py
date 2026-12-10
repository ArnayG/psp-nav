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
import io
import json
import math
import os
import struct
import sys
from pathlib import Path

import numpy as np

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


def transfer(src_tris, src_col, src_mat, dst_tris, normal_weight=4.0, block=4096):
    """Per-triangle colour and material for the decimated mesh: each source triangle votes for the nearest
    output triangle (centroid distance plus a penalty for facing another way), and an output triangle takes the
    area-weighted mean (linear light) of its voters and their dominant material; one without voters takes its
    nearest source triangle's."""
    sc, dc = src_tris.mean(axis=1), dst_tris.mean(axis=1)
    sn, sa = tri_normals(src_tris)
    dn, _ = tri_normals(dst_tris)
    owner = np.empty(len(sc), np.int64)
    d2 = (dc * dc).sum(1)
    for i in range(0, len(sc), block):
        c, n = sc[i:i + block], sn[i:i + block]
        dist = (c * c).sum(1)[:, None] + d2[None, :] - 2 * c @ dc.T
        dist += normal_weight * (1.0 - n @ dn.T)
        owner[i:i + block] = dist.argmin(axis=1)
    lin = srgb_to_linear(src_col)
    w = np.maximum(sa, 1e-6)
    acc = np.zeros((len(dc), 3))
    np.add.at(acc, owner, lin * w[:, None])
    wsum = np.bincount(owner, w, minlength=len(dc))
    col = acc / np.maximum(wsum, 1e-12)[:, None]
    # dominant material by area
    nm = int(src_mat.max()) + 1 if len(src_mat) else 1
    votes = np.zeros((len(dc), nm))
    np.add.at(votes, (owner, src_mat), w)
    mat = votes.argmax(axis=1).astype(np.int32)
    empty = wsum <= 0
    if empty.any():
        for j in np.nonzero(empty)[0]:
            k = int(((sc - dc[j]) ** 2).sum(1).argmin())
            col[j], mat[j] = lin[k], src_mat[k]
    return linear_to_srgb(col), mat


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
    col, mat = transfer(src, g.colour, g.mat, out)
    return out, col, mat, info


def drop_hidden(tris, col, mat, base_y, eps=0.6):
    """Remove floor slabs: downward-facing triangles within eps of the building's base (never seen)."""
    n, _ = tri_normals(tris)
    keep = ~((n[:, 1] < -0.7) & (tris[:, :, 1].max(axis=1) < base_y + eps))
    return tris[keep], col[keep], mat[keep]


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
VERSION = 2                     # bump to invalidate tools/cache/stanford-ocm/lod/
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
    return CACHE / "lod" / f"{row['id']}-{row['sha256'][:10]}-v{VERSION}-{tag}.npz"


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


def _pack(d):
    return {k: (np.asarray(v) if not isinstance(v, np.ndarray) else v) for k, v in d.items()}


def _lod_arrays(tris, col, mat):
    return {"P": tris.astype(np.float32), "C": np.round(np.clip(col, 0, 1) * 255).astype(np.uint8),
            "M": mat.astype(np.int16)}


def _decimate_piece(args):
    """Worker: one building's chunk pieces at their LOD targets. -> (row id, {chunk: {lod: arrays}}, materials).

    lods "2" "1" "0" (full mesh, near levels), "far", and for hybrid pieces "r2" "r1" "r0": the part above the
    eave only; "meta" holds mode (0 mesh, 1 hybrid), eave (dataset datum), wall colour."""
    row, cs, lat0, lon0, targets, fp_wkb, force_mesh = args
    tag = "-".join(f"{ck[0]}_{ck[1]}_" + "_".join(str(int(t)) for t in ts) for ck, ts in sorted(targets.items()))
    import hashlib
    key = f"{cs}{lat0:.6f}{lon0:.6f}{tag}{force_mesh}{hashlib.sha1(fp_wkb or b'').hexdigest()[:8]}"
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
    for ck, ts in targets.items():
        ix = sp.get(ck)
        if ix is None or not len(ix):
            continue
        tz = frame.points(g.tris[ix])
        piece = GlbMesh(tz, g.colour[ix], g.mat[ix], g.materials)
        mode, eave, wc = 0, None, None
        if fp is not None and not force_mesh:
            box = shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs)
            pfp = fp.intersection(box) if len(sp) > 1 else fp
            if not pfp.is_empty:
                eave, share, wc = _eave_and_walls(tz, piece.colour, piece.mat, pfp, base)
                if eave is not None and wc is not None and share >= HYBRID_WALL_SHARE and eave > base + 2.5:
                    mode = 1
        res = {}
        lods = ("far",) if mode or ts[0] <= 0 else ("2", "1", "0", "far")
        for lod in lods:
            t = ts[{"2": 0, "1": 1, "0": 2, "far": 3}[lod]]
            tris, col, mat, _ = decimate(piece, max(4, int(t)))
            tris, col, mat = drop_hidden(tris, col, mat, base)
            res[lod] = _lod_arrays(tris, col, mat)
        if mode:
            cy = tz.mean(axis=1)[:, 1]
            nup, _ = tri_normals(tz)
            above = (cy > eave + 0.25) | ((nup[:, 1] > 0.5) & (cy > eave - 0.5))
            top = GlbMesh(tz[above], piece.colour[above], piece.mat[above], g.materials)
            for lod, t in zip(("r2", "r1", "r0"), ts[:3]):
                if len(top):
                    tris, col, mat, _ = decimate(top, max(4, int(t * ROOF_SHARE)))
                    tris, col, mat = drop_hidden(tris, col, mat, eave)
                else:
                    tris, col, mat = np.zeros((0, 3, 3)), np.zeros((0, 3)), np.zeros(0, np.int32)
                res[lod] = _lod_arrays(tris, col, mat)
        res["meta"] = {"mode": np.array(mode), "eave": np.array(eave if eave is not None else np.nan),
                       "wall": np.asarray(wc if wc is not None else (0.8, 0.75, 0.68), np.float32)}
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
                 shapely.to_wkb(fps[rid]) if rid in fps else None, by_rid.get(rid) in self.force_mesh)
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
        self.stats["hybrid_pieces"] = int(sum(int(p["meta"]["mode"]) for v in self.pieces.values() for p in v.values()))
        self.stats.update(matched=len(rows) - len(far_only), pieces=sum(len(v) for v in self.pieces.values()),
                          dataset_tris=int(sum(sum(c.values()) for c in counts.values())),
                          near_tris_l2=int(sum(len((p.get("2") or p.get("r2") or {"P": ()})["P"]) for v in self.pieces.values()
                                               for p in v.values())),
                          far_tris=int(sum(len(p["far"]["P"]) for v in self.pieces.values() for p in v.values())),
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

    def records(self, f, fp_xz, ground_y, chunk_box):
        """-> [(chunk, ocm entry)] for a matched feature; entry goes into a build_zone record as rec['ocm']."""
        row = self.match(f)
        if row is None or row["id"] not in self.pieces:
            return []
        rid = row["id"]
        dy = self.ground_offset(rid, ground_y)
        out = []
        for ck, lods in self.pieces[rid].items():
            piece_fp = fp_xz.intersection(chunk_box(*ck)) if len(self.pieces[rid]) > 1 else fp_xz
            meta = lods["meta"]
            hybrid = bool(int(meta["mode"]))
            out.append((ck, {"rid": rid, "lods": lods, "dy": dy, "fp": piece_fp, "base_y": ground_y, "hybrid": hybrid,
                             "eave_y": float(meta["eave"]) + dy if hybrid else None,
                             "wall": np.asarray(meta["wall"], np.float64)}))
        return out

    def landmark_far_meshes(self, T, polys):
        """{chunk: [(P, C)]}: dataset far stand-ins for the hero landmarks (`landmark_far`), in place of
        zone_far.landmark_standin's boxes: the Quad keeps its hips and arcade rhythm past the near range."""
        by_key = {(f.get("kind"), int(f["id"])): f for f in polys}
        out = {}
        for row in self.landmark_rows():
            f = by_key.get(_row_key(row))
            gy = float(T.min_under(f["xz"])) if f is not None else float(row["bounds"][1]) + ORIGIN_H - T.y_ref
            for ck, pc in self.far_pieces(row["id"], gy).items():
                out.setdefault(ck, []).append(pc)
        return out

    def far_pieces(self, rid, ground_y):
        """{chunk: (P, C baked)} far stand-ins of a landmark (our hero model keeps the near view)."""
        dy = self.ground_offset(rid, ground_y)
        return {ck: self.mesh(rid, lods["far"], dy).bake() for ck, lods in self.pieces.get(rid, {}).items()}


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
    if split_tex is not None:
        P, C, TX = split_tex(m)
    else:
        (P, C), TX = m.bake(), None
    rec["T"] = TX
    allP = P if TX is None else np.concatenate([P, TX[0]])
    n, a = tri_normals(allP) if len(allP) else (np.zeros((0, 3)), np.zeros(0))
    up = n[:, 1] > 0.35
    walk = float((allP[up][:, :, 1].mean(axis=1) * a[up]).sum() / max(a[up].sum(), 1e-9)) if up.any() else rec["top_y"]
    if roof_parts is not None:          # one roof list per part (build_zone zips parts, walks, roof_parts)
        roof_parts.append([(allP[up], float(allP[up][:, :, 1].min()))] if up.any() else [])
        roof_parts.extend([] for _ in range(len(rec.get("parts") or [1]) - 1))
    if rec.get("far") is None:
        far = e["lods"]["far"]
        rec["far"] = imp.mesh(e["rid"], far, e["dy"]).bake()
    return P, C, [walk] * max(1, len(rec.get("parts") or [1]))


class HybridRoof:
    """zone_buildings.detailed_building roof_factory object for a hybrid record: our facade walls run to the
    dataset's eave, and the dataset mesh above the eave (roof, parapets, upper storeys of taller parts) is the roof.
    The first part of a record adds the whole roof piece; later parts (split by passages) add nothing."""

    def __init__(self, rec):
        self.rec, self.eave = rec, rec["ocm"]["eave_y"]

    def add(self, mesh, roof_colour, wall_colour):
        if self.rec.get("_roof_done"):
            return
        self.rec["_roof_done"] = True
        e = self.rec["ocm"]
        lod = {2: "r2", 3: "r2", 1: "r1", 0: "r0"}.get(self.rec["level"], "r0")
        mesh.extend(e["importer"].mesh(e["rid"], e["lods"][lod], e["dy"]))


def roof_factory(rec):
    """-> roof_factory(poly) for build_zone.make_building on a hybrid record (None when it has no roof piece)."""
    e = rec["ocm"]
    if not len(e["lods"]["r2"]["P"]):
        return None
    rec.pop("_roof_done", None)
    return lambda poly: HybridRoof(rec)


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
