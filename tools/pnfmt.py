"""Writers/readers for the v1 binary formats. Mirror of docs/FORMATS.md and src/data/formats.h."""
import struct

PAK_KIND_TILES, PAK_KIND_CHUNKS = 1, 2
VT_EXTENT = 4096
GEOM_POINT, GEOM_LINE, GEOM_TRI = 1, 2, 3
LAYER_WATER, LAYER_LANDUSE, LAYER_WATERWAY, LAYER_BUILDING, LAYER_ROAD, LAYER_PLACE = range(1, 7)
SUB_TERRAIN, SUB_BUILDING, SUB_GROUND, SUB_TREE, SUB_WATER, SUB_LANDMARK, SUB_PROP = range(1, 8)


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


def encode_chunk(cx, cz, submeshes, colliders=()):
    """submeshes: list of (kind, vertices) or (kind, vertices, lod) with vertices = list of
    (abgr_u32, x, y, z), triangle list. lod: 0 always, 1 near only, 2 far only.
    colliders: list of rings [(x, z), ...] in zone coords, or (ring, top_m) tuples where top_m is the
    roof height in metres relative to y_ref (stored as int16 decimetres; 0 = unknown)."""
    xs, ys, zs = [], [], []
    for sm in submeshes:
        for _, x, y, z in sm[1]:
            xs.append(x); ys.append(y); zs.append(z)
    bmin = (min(xs), min(ys), min(zs)) if xs else (0.0, 0.0, 0.0)
    bmax = (max(xs), max(ys), max(zs)) if xs else (0.0, 0.0, 0.0)
    out = bytearray(struct.pack("<4sHHhhHH6f", b"PNCK", 1, len(submeshes), cx, cz, len(colliders), 0, *bmin, *bmax))
    for sm in submeshes:
        kind, verts = sm[0], sm[1]
        lod = sm[2] if len(sm) > 2 else 0
        assert len(verts) % 3 == 0
        out += struct.pack("<BBHI", kind, 3, lod, len(verts))
        for c, x, y, z in verts:
            out += struct.pack("<I3f", c, x, y, z)
    for col in colliders:
        if len(col) == 2 and isinstance(col[1], (int, float)) and not isinstance(col[0], (int, float)):
            ring, top = col
        else:
            ring, top = col, 0.0
        out += struct.pack("<Hh", len(ring), max(-32768, min(32767, int(round(top * 10)))))
        for x, z in ring:
            out += struct.pack("<2f", x, z)
    return bytes(out)


def encode_chunk_np(cx, cz, submeshes, colliders=()):
    """Fast encode_chunk for numpy input (byte-identical output): submeshes = list of
    (kind, P (n,3,3) float, C (n,3) uint32 abgr, lod)."""
    import numpy as np
    subs = [(k, np.asarray(P, np.float32).reshape(-1, 3), np.asarray(C, np.uint32).reshape(-1), lod)
            for k, P, C, lod in submeshes if len(P)]
    if subs:
        V = np.concatenate([s[1] for s in subs])
        bmin, bmax = V.min(axis=0).tolist(), V.max(axis=0).tolist()
    else:
        bmin = bmax = [0.0, 0.0, 0.0]
    out = bytearray(struct.pack("<4sHHhhHH6f", b"PNCK", 1, len(subs), cx, cz, len(colliders), 0, *bmin, *bmax))
    dt = np.dtype([("c", "<u4"), ("p", "<f4", 3)])
    for kind, V, C, lod in subs:
        out += struct.pack("<BBHI", kind, 3, lod, len(V))
        a = np.empty(len(V), dt)
        a["c"], a["p"] = C, V
        out += a.tobytes()
    for ring, top in colliders:
        out += struct.pack("<Hh", len(ring), max(-32768, min(32767, int(round(top * 10)))))
        out += np.asarray(ring, "<f4").reshape(-1).tobytes()
    return bytes(out)


def decode_chunk(data, with_lod=False):
    """-> ((cx, cz), [(kind, verts)] or [(kind, verts, lod)] with with_lod, collider rings)."""
    magic, ver, ns, cx, cz, nc, _ = struct.unpack_from("<4sHHhhHH", data, 0)
    assert magic == b"PNCK" and ver == 1
    off, subs = 40, []
    for _ in range(ns):
        kind, prim, lod, n = struct.unpack_from("<BBHI", data, off)
        off += 8
        verts = [struct.unpack_from("<I3f", data, off + 16 * i) for i in range(n)]
        off += 16 * n
        subs.append((kind, verts, lod) if with_lod else (kind, verts))
    cols, cols_top = [], []
    for _ in range(nc):
        n, top_dm = struct.unpack_from("<Hh", data, off)
        off += 4
        xz = struct.unpack_from("<%df" % (2 * n), data, off)
        off += 8 * n
        cols.append(list(zip(xz[0::2], xz[1::2])))
        cols_top.append(top_dm / 10.0)
    assert off == len(data)
    return (cx, cz), subs, cols


def decode_chunk_tops(data):
    """Like decode_chunk, but also returns each collider's roof height (metres, 0 = unknown)."""
    magic, ver, ns, cx, cz, nc, _ = struct.unpack_from("<4sHHhhHH", data, 0)
    off = 40
    for _ in range(ns):
        _, _, _, n = struct.unpack_from("<BBHI", data, off)
        off += 8 + 16 * n
    tops = []
    for _ in range(nc):
        n, top_dm = struct.unpack_from("<Hh", data, off)
        off += 4 + 8 * n
        tops.append(top_dm / 10.0)
    return tops


# ---------------- heightfield ----------------
def write_heightfield(path, x0, z0, cell, nx, nz, heights_m):
    """heights_m: row-major list/array of nx*nz floats (metres relative to y_ref)."""
    assert len(heights_m) == nx * nz
    out = bytearray(struct.pack("<4sHHfffII", b"PNHF", 1, 0, x0, z0, cell, nx, nz))
    dm = [max(-32768, min(32767, int(round(h * 10)))) for h in heights_m]
    out += struct.pack("<%dh" % len(dm), *dm)
    with open(path, "wb") as f:
        f.write(out)
