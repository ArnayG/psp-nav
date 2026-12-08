"""Binary readers and writers. Mirror of docs/FORMATS.md and src/data/formats.h."""
import math
import struct
from pathlib import Path
from typing import NamedTuple

PAK_KIND_TILES, PAK_KIND_CHUNKS = 1, 2
VT_EXTENT = 4096
GEOM_POINT, GEOM_LINE, GEOM_TRI = 1, 2, 3
LAYER_WATER, LAYER_LANDUSE, LAYER_WATERWAY, LAYER_BUILDING, LAYER_ROAD, LAYER_PLACE = range(1, 7)
SUB_TERRAIN, SUB_BUILDING, SUB_GROUND, SUB_TREE, SUB_WATER, SUB_LANDMARK, SUB_PROP, SUB_EMISSIVE = range(1, 9)
SUB_WINDOW = 9   # lit window panes: plain triangles, LOD 1 only, ordered by how late they stay lit
CHUNK_VERSION, TRI, TEX_TRI = 2, 3, 4
ROOF_MINOR, ROOF_KEY = 1, 1
UV_SCALE = 256    # textured vertices store int16 UVs in 1/256 tile repeats (20 B on disk)
MAX_CHUNK_SUBMESHES, MAX_CHUNK_BYTES = 256, 4 << 20
MAX_MATERIALS, MAX_TEXTURE_BYTES = 64, 1 << 20
TEXTURE_SIZES = {(32, 32), (64, 64), (128, 64)}


def _align(buf: bytearray, n: int):
    while len(buf) % n:
        buf.append(0)


# ---------------- pack ----------------
def write_pak(path, kind, blobs):
    """blobs: dict {(k0,k1,k2): bytes}. Writes sorted entries, 16-byte aligned blobs."""
    keys = sorted(blobs)
    head_size = 16 + 20 * len(keys)
    out = bytearray(head_size)
    _align(out, 16)
    entries = []
    for k in keys:
        _align(out, 16)
        entries.append((k, len(out), len(blobs[k])))
        out += blobs[k]
    struct.pack_into("<4sHHII", out, 0, b"PNPK", 1, kind, len(keys), 0)
    for i, (k, off, size) in enumerate(entries):
        struct.pack_into("<IIIII", out, 16 + 20 * i, k[0], k[1], k[2], off, size)
    with open(path, "wb") as f:
        f.write(out)


def read_pak(path):
    data = open(path, "rb").read()
    magic, ver, kind, count, _ = struct.unpack_from("<4sHHII", data, 0)
    assert magic == b"PNPK" and ver == 1, (magic, ver)
    out = {}
    for i in range(count):
        k0, k1, k2, off, size = struct.unpack_from("<IIIII", data, 16 + 20 * i)
        assert off % 16 == 0
        out[(k0, k1, k2)] = data[off:off + size]
    return kind, out


def read_chunk_pak(path):
    """Read the render and legacy collider entries of a chunk pack."""
    kind, entries = read_pak(path)
    assert kind == PAK_KIND_CHUNKS
    return kind, {key: blob for key, blob in entries.items() if key[2] == 0}


def chunk_key(cx, cz):
    return (cx + 32768, cz + 32768, 0)


# ---------------- vector tiles ----------------
def _clamp16(v):
    v = int(round(v))
    return -32768 if v < -32768 else 32767 if v > 32767 else v


def utf8_trunc(s, limit=255):
    """UTF-8 bytes of s, cut to at most `limit` bytes on a character boundary."""
    b = s.encode("utf-8")
    if len(b) <= limit:
        return b
    return b[:limit].decode("utf-8", "ignore").encode("utf-8")     # drops a split trailing char


def encode_tile(z, x, y, layers):
    """layers: list of (kind, geom, features); feature = (cls, name, parts); part = list of (x, y)
    in tile units. Layers are written in the given order (bottom first)."""
    out = bytearray(struct.pack("<4sHHIII", b"PNVT", 1, len(layers), z, x, y))
    for kind, geom, feats in layers:
        body = bytearray()
        for cls, name, parts in feats:
            nb = utf8_trunc(name or "", 255)
            body += struct.pack("<HBB", cls, 0, len(nb)) + nb
            if len(nb) % 2:
                body.append(0)
            body += struct.pack("<H", len(parts))
            for part in parts:
                if geom == GEOM_TRI:
                    assert len(part) % 3 == 0
                body += struct.pack("<H", len(part))
                body += struct.pack("<%dh" % (2 * len(part)), *[_clamp16(c) for p in part for c in p])
        assert len(body) % 2 == 0
        out += struct.pack("<BBHI", kind, geom, len(feats), len(body)) + body
    return bytes(out)


def decode_tile(data):
    magic, ver, nl, z, x, y = struct.unpack_from("<4sHHIII", data, 0)
    assert magic == b"PNVT" and ver == 1
    off, layers = 20, []
    for _ in range(nl):
        kind, geom, nf, size = struct.unpack_from("<BBHI", data, off)
        off += 8
        end, feats = off + size, []
        for _ in range(nf):
            cls, _flags, nlen = struct.unpack_from("<HBB", data, off)
            off += 4
            name = data[off:off + nlen].decode("utf-8")
            off += nlen + (nlen % 2)
            (np_,) = struct.unpack_from("<H", data, off)
            off += 2
            parts = []
            for _ in range(np_):
                (pc,) = struct.unpack_from("<H", data, off)
                off += 2
                xy = struct.unpack_from("<%dh" % (2 * pc), data, off)
                off += 4 * pc
                parts.append(list(zip(xy[0::2], xy[1::2])))
            feats.append((cls, name, parts))
        assert off == end
        layers.append((kind, geom, feats))
    return (z, x, y), layers


# ---------------- zone chunks ----------------
def abgr(r, g, b, a=255):
    return (a << 24) | (b << 16) | (g << 8) | r


def encode_chunk(cx, cz, submeshes, colliders=(), *, collider_minor=0):
    """Plain submeshes: (kind, vertices[, lod]), with (abgr_u32, x, y, z) vertices.
    Textured submeshes: (kind, vertices, 1, material_id), with (u, v, abgr_u32, x, y, z)
    vertices. UVs are in tile repeats. All vertices are in triangle lists.
    lod: 0 always, 1 near only, 2 far only.
    colliders: list of rings [(x, z), ...] in zone coords, or (ring, top_m) tuples where top_m is the
    roof height in metres relative to y_ref (stored as int16 decimetres; 0 = unknown)."""
    xs, ys, zs = [], [], []
    version = 1
    for sm in submeshes:
        if len(sm) == 4:
            version = CHUNK_VERSION
        for vert in sm[1]:
            x, y, z = vert[-3:]
            xs.append(x); ys.append(y); zs.append(z)
    if version == CHUNK_VERSION and len(submeshes) > MAX_CHUNK_SUBMESHES:
        raise ValueError("PNCK v2 supports up to 256 submeshes")
    bmin = (min(xs), min(ys), min(zs)) if xs else (0.0, 0.0, 0.0)
    bmax = (max(xs), max(ys), max(zs)) if xs else (0.0, 0.0, 0.0)
    out = bytearray(struct.pack("<4sHHhhHH6f", b"PNCK", version, len(submeshes), cx, cz, len(colliders), collider_minor, *bmin, *bmax))
    for sm in submeshes:
        kind, verts = sm[0], sm[1]
        lod = sm[2] if len(sm) > 2 else 0
        if kind == SUB_EMISSIVE and (len(sm) == 4 or lod not in (0, 1, 2)):
            raise ValueError("emissive submeshes require plain triangles with LOD 0–2")
        if kind == SUB_WINDOW and (len(sm) == 4 or lod != 1 or len(verts) % 6):
            raise ValueError("window submeshes require whole panes (triangle pairs) with LOD 1")
        if len(verts) % 3:
            raise ValueError("triangle list must be a multiple of three vertices")
        if len(sm) == 4:
            material = sm[3]
            if lod != 1 or not 1 <= material <= MAX_MATERIALS:
                raise ValueError("textured submeshes require near LOD and material ID 1–64")
            out += struct.pack("<BBHI", kind, TEX_TRI, material, len(verts))
            for t in range(0, len(verts), 3):
                tri = verts[t:t + 3]
                if not all(math.isfinite(q) for vt in tri for q in vt[:2]):
                    raise ValueError("UVs must be finite")
                # whole repeats don't matter for a repeating texture: shift each triangle near 0
                # (quantise first, then shift by whole repeats, so decode -> encode is byte-exact)
                qt = [(round(vt[0] * UV_SCALE), round(vt[1] * UV_SCALE)) for vt in tri]
                su = min(q[0] for q in qt) // UV_SCALE * UV_SCALE
                sv = min(q[1] for q in qt) // UV_SCALE * UV_SCALE
                for (qu, qv), (u, v, c, x, y, z) in zip(qt, tri):
                    qu, qv = qu - su, qv - sv
                    if not (-32768 <= qu <= 32767 and -32768 <= qv <= 32767):
                        raise ValueError("a textured triangle spans more than 127 tile repeats")
                    out += struct.pack("<2hI3f", qu, qv, c, x, y, z)
        else:
            out += struct.pack("<BBHI", kind, TRI, lod, len(verts))
            for vert in verts:
                out += struct.pack("<I3f", *vert)
    for col in colliders:
        if len(col) == 2 and isinstance(col[1], (int, float)) and not isinstance(col[0], (int, float)):
            ring, top = col
        else:
            ring, top = col, 0.0
        out += struct.pack("<Hh", len(ring), max(-32768, min(32767, int(round(top * 10)))))
        for x, z in ring:
            out += struct.pack("<2f", x, z)
    if version == CHUNK_VERSION and len(out) > MAX_CHUNK_BYTES:
        raise ValueError("PNCK v2 chunk exceeds the 4 MiB streaming limit")
    return bytes(out)


def encode_chunk_np(cx, cz, submeshes, colliders=(), textured=(), *, collider_minor=0):
    """Fast encode_chunk for numpy input (byte-identical output): submeshes = list of
    (kind, P (n,3,3) float, C (n,3) uint32 abgr, lod) or (kind, P, C, 1, material, UV); textured = list of (kind, P, C, UV (n,3,2)
    tile repeats, material id) near-only PNCK v2 submeshes (any present -> chunk version 2)."""
    import numpy as np
    # campus builders pass textured submeshes inline as (kind, P, C, lod, material, uv) 6-tuples
    textured = list(textured) + [(sm[0], sm[1], sm[2], sm[5], sm[4]) for sm in submeshes if len(sm) == 6]
    if any(len(sm) == 6 and sm[3] != 1 for sm in submeshes):
        raise ValueError("textured submeshes require near LOD and material ID 1–64")
    submeshes = [sm for sm in submeshes if len(sm) == 4]
    subs = [(k, np.asarray(P, np.float32).reshape(-1, 3), np.asarray(C, np.uint32).reshape(-1), lod)
            for k, P, C, lod in submeshes if len(P)]
    tex = [(k, np.asarray(P, np.float64).reshape(-1, 3, 3), np.asarray(C, np.uint32).reshape(-1, 3),
            np.asarray(UV, np.float64).reshape(-1, 3, 2), int(mid)) for k, P, C, UV, mid in textured if len(P)]
    if any(not 1 <= t[4] <= MAX_MATERIALS for t in tex):
        raise ValueError("textured submeshes require material ID 1–64")
    allv = [s_[1] for s_ in subs] + [t[1].reshape(-1, 3).astype(np.float32) for t in tex]
    if allv:
        V = np.concatenate(allv)
        bmin, bmax = V.min(axis=0).tolist(), V.max(axis=0).tolist()
    else:
        bmin = bmax = [0.0, 0.0, 0.0]
    version = CHUNK_VERSION if tex else 1
    if version == CHUNK_VERSION and len(subs) + len(tex) > MAX_CHUNK_SUBMESHES:
        raise ValueError("PNCK v2 supports up to 256 submeshes")
    out = bytearray(struct.pack("<4sHHhhHH6f", b"PNCK", version, len(subs) + len(tex), cx, cz, len(colliders), collider_minor,
                                *bmin, *bmax))
    dt = np.dtype([("c", "<u4"), ("p", "<f4", 3)])
    for kind, V, C, lod in subs:
        if kind == SUB_EMISSIVE and lod not in (0, 1, 2):
            raise ValueError("emissive submeshes require LOD 0–2")
        if kind == SUB_WINDOW and (lod != 1 or len(V) % 6):
            raise ValueError("window submeshes require whole panes (triangle pairs) with LOD 1")
        out += struct.pack("<BBHI", kind, 3, lod, len(V))
        a = np.empty(len(V), dt)
        a["c"], a["p"] = C, V
        out += a.tobytes()
    dtt = np.dtype([("u", "<i2"), ("v", "<i2"), ("c", "<u4"), ("p", "<f4", 3)])
    for kind, P, C, UV, mid in tex:
        if not np.isfinite(UV).all():
            raise ValueError("UVs must be finite")
        q = np.rint(UV * UV_SCALE)                            # quantise, then shift each triangle
        q -= np.floor(q.min(axis=1, keepdims=True) / UV_SCALE) * UV_SCALE   # near 0 by whole repeats
        if (q < -32768).any() or (q > 32767).any():
            raise ValueError("a textured triangle spans more than 127 tile repeats")
        out += struct.pack("<BBHI", kind, TEX_TRI, mid, 3 * len(P))
        a = np.empty(3 * len(P), dtt)
        a["u"], a["v"] = q[..., 0].reshape(-1), q[..., 1].reshape(-1)
        a["c"], a["p"] = C.reshape(-1), P.reshape(-1, 3).astype(np.float32)
        out += a.tobytes()
    for ring, top in colliders:
        out += struct.pack("<Hh", len(ring), max(-32768, min(32767, int(round(top * 10)))))
        out += np.asarray(ring, "<f4").reshape(-1).tobytes()
    if version == CHUNK_VERSION and len(out) > MAX_CHUNK_BYTES:
        raise ValueError("PNCK v2 chunk exceeds the 4 MiB streaming limit")
    return bytes(out)


def _chunk_subs(data):
    magic, ver, ns, cx, cz, nc, _ = struct.unpack_from("<4sHHhhHH", data, 0)
    assert magic == b"PNCK" and ver in (1, CHUNK_VERSION)
    assert ver == 1 or (ns <= MAX_CHUNK_SUBMESHES and len(data) <= MAX_CHUNK_BYTES)
    off, subs = 40, []
    for _ in range(ns):
        kind, prim, field, n = struct.unpack_from("<BBHI", data, off)
        off += 8
        assert prim == TRI or (ver == CHUNK_VERSION and prim == TEX_TRI and 1 <= field <= MAX_MATERIALS)
        vertex = struct.Struct("<2hI3f" if prim == TEX_TRI else "<I3f")
        end = off + n * vertex.size
        assert n % 3 == 0 and end <= len(data)
        subs.append((kind, prim, field, off, end, vertex))
        off = end
    return (cx, cz), subs, nc, off


def decode_chunk(data, with_lod=False):
    """Return coordinates, submeshes and collider rings. Textured tuples always include LOD and ID."""
    coords, records, nc, off = _chunk_subs(data)
    view = memoryview(data)
    subs = []
    for kind, prim, field, start, end, vertex in records:
        verts = list(vertex.iter_unpack(view[start:end]))
        if prim == TEX_TRI:
            verts = [(u / UV_SCALE, v / UV_SCALE, c, x, y, z) for u, v, c, x, y, z in verts]
            subs.append((kind, verts, 1, field))
        else:
            subs.append((kind, verts, field) if with_lod else (kind, verts))
    cols = []
    for _ in range(nc):
        n, top_dm = struct.unpack_from("<Hh", data, off)
        off += 4
        xz = struct.unpack_from("<%df" % (2 * n), data, off)
        off += 8 * n
        cols.append(list(zip(xz[0::2], xz[1::2])))
    assert off == len(data)
    return coords, subs, cols


def chunk_collider_minor(data):
    """The PNCK header's collider minor (ROOF_MINOR when the chunk has a PNRF roof companion entry)."""
    return struct.unpack_from("<4sHHhhHH", data, 0)[6]


def decode_chunk_tops(data):
    """Like decode_chunk, but also returns each collider's roof height (metres, 0 = unknown)."""
    _, _, nc, off = _chunk_subs(data)
    tops = []
    for _ in range(nc):
        n, top_dm = struct.unpack_from("<Hh", data, off)
        off += 4 + 8 * n
        tops.append(top_dm / 10.0)
    return tops


# ---------------- repeating world textures ----------------
class TextureTile(NamedTuple):
    id: int
    width: int
    height: int
    palette: tuple  # 16 or 256 ABGR integers
    levels: tuple   # bytes per level, one index per texel in row-major order


_PTX_HEADER = struct.Struct("<4sHHII")
_PTX_RECORD = struct.Struct("<HHHBBII")


def _texture_levels(width, height, count):
    if (width, height) not in TEXTURE_SIZES or not 1 <= count <= max(width, height).bit_length():
        raise ValueError("invalid texture dimensions or mip count")
    for level in range(count):
        yield max(1, width >> level), max(1, height >> level)


def _texture_stride(width, bits):
    return ((width * bits + 127) // 128) * 16


def _texture_offset(x, y, stride, bits):
    byte = x * bits // 8
    return (y // 8 * stride + (byte & ~15)) * 8 + (y % 8) * 16 + byte % 16


def encode_textures(tiles):
    """Pack TextureTile objects into a PNTX v1 blob."""
    tiles = sorted(tiles, key=lambda t: t.id)
    if not 1 <= len(tiles) <= MAX_MATERIALS:
        raise ValueError("invalid material count")
    out = bytearray(_PTX_HEADER.size)
    last_id = 0
    for tile in tiles:
        if not last_id < tile.id <= MAX_MATERIALS:
            raise ValueError("duplicate or out-of-range material ID")
        last_id = tile.id
        size = len(tile.palette)
        if size not in (16, 256):
            raise ValueError("palette must have 16 or 256 entries")
        bits = 4 if size == 16 else 8
        dims = list(_texture_levels(tile.width, tile.height, len(tile.levels)))
        out += _PTX_RECORD.pack(tile.id, tile.width, tile.height, bits, len(dims), 0, 0)
        out += struct.pack(f"<{size}I", *tile.palette)
        for (w, h), indices in zip(dims, tile.levels):
            if len(indices) != w * h or max(indices, default=0) >= size:
                raise ValueError("invalid texture indices")
            stride = _texture_stride(w, bits)
            packed = bytearray(stride * ((h + 7) & ~7))
            for i, index in enumerate(indices):
                y, x = divmod(i, w)
                off = _texture_offset(x, y, stride, bits)
                packed[off] |= index << (4 * (x & 1) if bits == 4 else 0)
            out += packed
    _PTX_HEADER.pack_into(out, 0, b"PNTX", 1, len(tiles), len(out), 0)
    return bytes(out)


def decode_textures(data):
    """Read a PNTX blob into TextureTile objects, rejecting invalid structure."""
    if len(data) < _PTX_HEADER.size:
        raise ValueError("truncated PNTX header")
    magic, version, count, size, reserved = _PTX_HEADER.unpack_from(data)
    if magic != b"PNTX" or version != 1 or reserved or size != len(data) or size > MAX_TEXTURE_BYTES:
        raise ValueError("invalid PNTX header")
    if not 1 <= count <= MAX_MATERIALS:
        raise ValueError("invalid material count")
    off, last_id, tiles = _PTX_HEADER.size, 0, []
    for _ in range(count):
        if off + _PTX_RECORD.size > size:
            raise ValueError("truncated material header")
        id_, width, height, bits, count, r0, r1 = _PTX_RECORD.unpack_from(data, off)
        off += _PTX_RECORD.size
        if not last_id < id_ <= MAX_MATERIALS or bits not in (4, 8) or r0 or r1:
            raise ValueError("invalid material header")
        last_id = id_
        dims = list(_texture_levels(width, height, count))
        entries = 1 << bits
        if off + 4 * entries > size:
            raise ValueError("truncated palette")
        palette = struct.unpack_from(f"<{entries}I", data, off)
        off += 4 * entries
        levels = []
        for w, h in dims:
            stride = _texture_stride(w, bits)
            end = off + stride * ((h + 7) & ~7)
            if end > size:
                raise ValueError("truncated mip level")
            indices = bytearray()
            for y in range(h):
                for x in range(w):
                    index = data[off + _texture_offset(x, y, stride, bits)]
                    indices.append((index >> (4 * (x & 1))) & 15 if bits == 4 else index)
            levels.append(bytes(indices))
            off = end
        tiles.append(TextureTile(id_, width, height, palette, tuple(levels)))
    if off != size:
        raise ValueError("trailing bytes after materials")
    return tiles


def write_textures(path, tiles):
    Path(path).write_bytes(encode_textures(tiles))


def read_textures(path):
    with Path(path).open("rb") as f:
        return decode_textures(f.read(MAX_TEXTURE_BYTES + 1))


def write_texture_means(path, tiles):
    """Write the .mean companion: 64 little-endian opaque ABGR entries, zero for absent IDs."""
    means = [0] * MAX_MATERIALS
    for tile in tiles:
        pixels = [tile.palette[index] for index in tile.levels[0]]
        n = len(pixels)
        rgb = [(sum((p >> shift) & 255 for p in pixels) + n // 2) // n for shift in (0, 8, 16)]
        means[tile.id - 1] = abgr(*rgb)
    Path(path).with_suffix(".mean").write_bytes(struct.pack(f"<{MAX_MATERIALS}I", *means))


# ---------------- heightfield ----------------
def write_heightfield(path, x0, z0, cell, nx, nz, heights_m):
    """heights_m: row-major list/array of nx*nz floats (metres relative to y_ref)."""
    assert len(heights_m) == nx * nz
    out = bytearray(struct.pack("<4sHHfffII", b"PNHF", 1, 0, x0, z0, cell, nx, nz))
    dm = [max(-32768, min(32767, int(round(h * 10)))) for h in heights_m]
    out += struct.pack("<%dh" % len(dm), *dm)
    with open(path, "wb") as f:
        f.write(out)


# ---------------- runtime vehicle model (PNMD v1, see docs/PNMD.md) ----------------
MODEL_MAX_BYTES = 1024 * 1024


def model_token(value):
    """A model or variant ID safe to use as one component of a filename."""
    return (isinstance(value, str) and 0 < len(value) < 32 and
            all(c.isascii() and (c.islower() or c.isdigit() or c in "_-") for c in value))


MODEL_MATERIAL_EMISSIVE = 1


def encode_model(submeshes, wheels, bmin, bmax, seat, exit_point, *, emissive=None):
    """Encode body and wheel meshes. emissive maps optional body overlay LODs to lamp triangles."""
    if len(wheels) != 4 or any(len(w) != 4 for w in wheels):
        raise ValueError("expected four wheel anchors (x, y, z, radius)")
    if any(len(point) != 3 for point in (bmin, bmax, seat, exit_point)):
        raise ValueError("expected three coordinates for each box corner, seat and exit")
    metadata = (*bmin, *bmax, *(v for w in wheels for v in w), *seat, *exit_point)
    if not all(-100 <= v <= 100 for v in metadata):
        raise ValueError("invalid model geometry")
    if (any(b - a < 0.05 for a, b in zip(bmin, bmax)) or
        any(w[3] < 0.05 or w[3] > 2 for w in wheels) or
        min(wheels[0][2], wheels[1][2]) - max(wheels[2][2], wheels[3][2]) < 0.1 or
        min(wheels[0][0] - wheels[1][0], wheels[2][0] - wheels[3][0]) < 0.1):
        raise ValueError("invalid collision box or wheel layout")
    expected = {(part, lod) for part in range(5) for lod in (1, 2)}
    if len(submeshes) != len(expected) or {(part, lod) for part, lod, _ in submeshes} != expected:
        raise ValueError("expected near and far meshes for body and all four wheels")
    emissive = {} if emissive is None else emissive
    if any(lod not in (1, 2) for lod in emissive):
        raise ValueError("emissive model overlays require near or far LOD")
    records = [(part, lod, vertices, 0) for part, lod, vertices in submeshes]
    records.extend((0, lod, vertices, MODEL_MATERIAL_EMISSIVE) for lod, vertices in sorted(emissive.items()))
    out = bytearray(struct.pack("<4sHH28f8x", b"PNMD", 1, len(records), *metadata))
    for part, lod, vertices, flags in records:
        if not vertices or len(vertices) % 3:
            raise ValueError("expected a nonempty triangle list")
        if len(out) + 16 * (1 + len(vertices)) > MODEL_MAX_BYTES:
            raise ValueError("model exceeds size limit")
        out += struct.pack("<BBHII4x", part, GEOM_TRI, lod, len(vertices), flags)
        for c, x, y, z in vertices:
            if not all(-100 <= v <= 100 for v in (x, y, z)):
                raise ValueError("invalid model vertex")
            out += struct.pack("<I3f", c, x, y, z)
    return bytes(out)
