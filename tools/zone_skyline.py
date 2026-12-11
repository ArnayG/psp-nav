"""Hero skyline (skyline.bin): low-poly stand-ins of a zone's tier-1 landmarks that the runtime draws past
the chunk draw distance, out to ~1.6 km (src/world3d/skyline.c), so Hoover Tower, Memorial Church, the
Main Quad front and the Dish stay on the horizon from the Oval, Palm Drive or the foothills.

Each item is a closed, outward-wound proxy (a few boxes, hip roofs and pyramids, ~15-40 triangles) sized
from the built zone itself: the far-LOD triangles in chunks.pak around the landmark's report position
give its footprint bands and heights; colours come from the landmark models' palettes, sun-shaded like
any baked mesh. The Dish is its own far mesh (models/dish.py, two-sided reflector: not culled).
Far canopy cells: where the zone's ocm_trees `boost` spots mark woods seen across open ground (the rim of
dry Lake Lagunita), one tree-line triangle per grid cell of far-LOD canopy, out to 450 m.

skyline.bin v1 (little endian, docs/FORMATS.md "skyline.bin"):
  header 16 B   "PNSK", u16 version = 1, u16 item count (1..48), u32 triangle count (1..512), u32 0
  items  24 B   f32 cx, cy, cz, radius (bounding sphere, zone metres), u16 triangles, u16 flags
                (1 = closed, outward wound: back faces may be dropped; 2 = far canopy cells, one
                triangle each, handed over per cell and drawn to 450 m), u32 first triangle
  vertices      triangles * 3 * (u32 ABGR, f32 x, y, z): absolute zone coordinates, baked colours

    python3 tools/zone_skyline.py <zone dir>      # (re)write <zone dir>/skyline.bin from a built zone
"""
import json
import math
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import pnfmt  # noqa: E402
from zone_common import Mesh  # noqa: E402
from models.prims import box, frustum  # noqa: E402

MAGIC, VERSION = b"PNSK", 1
MAX_ITEMS, MAX_TRIS = 48, 512
FLAG_CLOSED, FLAG_CANOPY = 1, 2
CANOPY_CELLS = (24.0, 32.0, 40.0)   # far canopy grid (m), coarser until the cells fit the triangle cap
HDR, ITEM, VERT = struct.Struct("<4sHHII"), struct.Struct("<4fHHI"), struct.Struct("<I3f")

# zone -> tier-1 skyline items (builder names below); report.json supplies the positions
TIERS = {"stanford": ("hoover", "memchu", "quad_front", "dish")}


# ------------------------------------------------------------------ zone access
class Built:
    """A built zone directory: report, chunk far triangles, heightfield."""

    def __init__(self, zone_dir, report=None):
        self.dir = zone_dir
        self.report = report if report is not None else json.load(open(os.path.join(zone_dir, "report.json")))
        self.lm = self.report.get("landmarks", {})
        _, self._ent = pnfmt.read_chunk_pak(os.path.join(zone_dir, "chunks.pak"))
        self._hf = self._read_height(os.path.join(zone_dir, "height.bin"))

    @staticmethod
    def _read_height(path):
        if not os.path.isfile(path):
            return None
        b = open(path, "rb").read()
        magic, _, _, x0, z0, cell, nx, nz = struct.unpack_from("<4sHHfffII", b, 0)
        if magic != b"PNHF":
            return None
        h = np.frombuffer(b, "<i2", nx * nz, struct.calcsize("<4sHHfffII")).reshape(nz, nx) / 10.0
        return x0, z0, cell, h

    def ground(self, x, z):
        if self._hf is None:
            return 0.0
        x0, z0, cell, h = self._hf
        i = int(np.clip(round((z - z0) / cell), 0, h.shape[0] - 1))
        j = int(np.clip(round((x - x0) / cell), 0, h.shape[1] - 1))
        return float(h[i, j])

    def far_tris(self, x0, z0, x1, z1, kinds=(pnfmt.SUB_BUILDING, pnfmt.SUB_LANDMARK), colours=False):
        """Far-LOD (lod 2) triangles of `kinds` whose centroid lies in the box -> (n,3,3) positions
        (colours=True: and their (n,3) ABGR vertex colours)."""
        out, cols = [], []
        for cx in range(math.floor(x0 / 128), math.floor(x1 / 128) + 1):
            for cz in range(math.floor(z0 / 128), math.floor(z1 / 128) + 1):
                blob = self._ent.get(pnfmt.chunk_key(cx, cz))
                if blob is None:
                    continue
                _, subs, _ = pnfmt.decode_chunk(blob, with_lod=True)
                for s in subs:
                    if len(s) == 3 and s[2] == 2 and s[0] in kinds and s[1]:
                        V = np.array([v[1:] for v in s[1]], np.float64).reshape(-1, 3, 3)
                        c = V.mean(1)
                        sel = (c[:, 0] >= x0) & (c[:, 0] <= x1) & (c[:, 2] >= z0) & (c[:, 2] <= z1)
                        out.append(V[sel])
                        cols.append(np.array([v[0] for v in s[1]], np.uint32).reshape(-1, 3)[sel])
        P = np.concatenate(out) if out else np.zeros((0, 3, 3))
        if colours:
            return P, (np.concatenate(cols) if cols else np.zeros((0, 3), np.uint32))
        return P


def _local(P, x, z, yaw_deg):
    """Zone points (...,3) -> the landmark frame of Mesh.transformed(yaw_deg, x, ., z) (inverse rotation)."""
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    dx, dz = P[..., 0] - x, P[..., 2] - z
    return np.stack([dx * c + dz * s, P[..., 1], -dx * s + dz * c], -1)


def _extent(L, lo=2, hi=98):
    """Robust local x / z extents of points L (n,3) -> (cx, cz, sx, sz)."""
    x0, x1 = np.percentile(L[:, 0], [lo, hi])
    z0, z1 = np.percentile(L[:, 2], [lo, hi])
    return (x0 + x1) / 2, (z0 + z1) / 2, max(x1 - x0, 1.0), max(z1 - z0, 1.0)


def hip(m, cx, cz, sx, sz, y0, y1, col):
    """Hip roof over the local rectangle (ridge along the long side): 6 triangles, wound outward."""
    hx, hz = sx / 2, sz / 2
    if sx >= sz:
        r = max(hx - hz, 0.0)
        a, b = (cx - r, y1, cz), (cx + r, y1, cz)
        m.quad((cx - hx, y0, cz - hz), (cx + hx, y0, cz - hz), b, a, col, out=(0, 1, -1))
        m.quad((cx + hx, y0, cz + hz), (cx - hx, y0, cz + hz), a, b, col, out=(0, 1, 1))
        m.tri((cx - hx, y0, cz + hz), (cx - hx, y0, cz - hz), a, col, out=(-1, 1, 0))
        m.tri((cx + hx, y0, cz - hz), (cx + hx, y0, cz + hz), b, col, out=(1, 1, 0))
    else:
        r = max(hz - hx, 0.0)
        a, b = (cx, y1, cz - r), (cx, y1, cz + r)
        m.quad((cx - hx, y0, cz + hz), (cx - hx, y0, cz - hz), a, b, col, out=(-1, 1, 0))
        m.quad((cx + hx, y0, cz - hz), (cx + hx, y0, cz + hz), b, a, col, out=(1, 1, 0))
        m.tri((cx - hx, y0, cz - hz), (cx + hx, y0, cz - hz), a, col, out=(0, 1, -1))
        m.tri((cx + hx, y0, cz + hz), (cx - hx, y0, cz + hz), b, col, out=(0, 1, 1))


def pyramid(m, cx, cz, sx, sz, y0, y1, col):
    hx, hz = sx / 2, sz / 2
    pts = [(cx - hx, cz - hz), (cx + hx, cz - hz), (cx + hx, cz + hz), (cx - hx, cz + hz)]
    for k in range(4):
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % 4]
        m.tri((ax, y0, az), (bx, y0, bz), (cx, y1, cz), col, out=((ax + bx) / 2 - cx, 0.4, (az + bz) / 2 - cz))


# ------------------------------------------------------------------ the Stanford tier-1 proxies
def hoover(z):
    """Hoover Tower: base block, shaft, belfry stage and the red tile cupola (~34 triangles)."""
    from models import hoover as hv
    lm = z.lm.get("hoover_tower")
    if not lm:
        return None
    x, zz, yaw = lm["x"], lm["z"], float(lm.get("yaw", 0.0))
    V = z.far_tris(x - 35, zz - 35, x + 35, zz + 35, kinds=(pnfmt.SUB_LANDMARK,))
    gy = z.ground(x, zz)
    top = float(lm.get("top_y") or (V[..., 1].max() if len(V) else gy + 87.0))
    H = top - gy
    L = _local(V.reshape(-1, 3), x, zz, yaw) if len(V) else np.zeros((0, 3))
    shaft = L[(L[:, 1] > gy + 0.35 * H) & (L[:, 1] < gy + 0.7 * H)]
    base = L[L[:, 1] < gy + 0.15 * H]
    scx, scz, ssx, ssz = _extent(shaft) if len(shaft) > 8 else (0.0, 0.0, 11.0, 11.0)
    s = min(max((ssx + ssz) / 2, 8.0), 16.0)            # the shaft is square
    m = Mesh()
    if len(base) > 8:
        bcx, bcz, bsx, bsz = _extent(base, 5, 95)
        bsx, bsz = min(bsx, 45.0), min(bsz, 45.0)
        box(m, bcx, bcz, bsx, bsz, gy - 2.0, gy + 0.13 * H, hv.STONE, top=True)
    box(m, scx, scz, s, s, gy, gy + 0.80 * H, hv.STONE, top=False)
    box(m, scx, scz, s * 0.86, s * 0.86, gy + 0.80 * H, gy + 0.88 * H, hv.STONE_LIGHT, top=True)
    pyramid(m, scx, scz, s * 0.80, s * 0.80, gy + 0.88 * H, top, hv.DOME)
    return m.transformed(yaw_deg=yaw, tx=x, tz=zz), (x, gy + H / 2, zz)


def memchu(z):
    """Memorial Church: nave with a gabled roof and the gold mosaic gable, transepts, crossing drum (~40)."""
    from models import memchu as mc
    lm = z.lm.get("memorial_church")
    if not lm:
        return None
    x, zz, yaw = lm["x"], lm["z"], float(lm.get("yaw", 0.0))
    L_, W_ = float(lm.get("L", 60.0)), float(lm.get("W", 50.0))
    gy = z.ground(x, zz)
    nave_w = max(14.0, W_ * 0.42)
    eave, ridge = gy + 14.0, gy + 21.0
    m = Mesh()
    zf, zb = -L_ / 2, L_ / 2 - 6.0
    box(m, 0, (zf + zb) / 2, nave_w, zb - zf, gy - 1.0, eave, mc.STONE, top=False)
    hx = nave_w / 2
    m.quad((-hx, eave, zf), (-hx, eave, zb), (0, ridge, zb), (0, ridge, zf), mc.ROOF, out=(-1, 1, 0))
    m.quad((hx, eave, zf), (hx, eave, zb), (0, ridge, zb), (0, ridge, zf), mc.ROOF, out=(1, 1, 0))
    m.tri((-hx, eave, zf), (hx, eave, zf), (0, ridge + 1.5, zf), mc.GOLD, out=(0, 0, -1))   # mosaic gable
    m.tri((-hx, eave, zb), (hx, eave, zb), (0, ridge, zb), mc.STONE, out=(0, 0, 1))
    zc = L_ * 0.12                                      # transept / crossing
    box(m, 0, zc, W_ * 0.9, 13.0, gy - 1.0, eave - 1.0, mc.STONE, top=False)
    hip(m, 0, zc, W_ * 0.9, 13.0, eave - 1.0, ridge - 1.0, mc.ROOF)
    box(m, 0, zc, 11.0, 11.0, ridge - 1.0, ridge + 5.0, mc.STONE_LIGHT, top=False)
    pyramid(m, 0, zc, 11.6, 11.6, ridge + 5.0, ridge + 10.0, mc.ROOF)
    return m.transformed(yaw_deg=yaw, tx=x, tz=zz), (x, gy + 12.0, zz)


def quad_front(z):
    """The Main Quad's front range (the Outer Quad side facing Palm Drive and the Oval): its building
    blocks along the front, each a box with a hip roof (~14 triangles a block)."""
    from models import quad as qd
    q, mc = z.lm.get("main_quad"), z.lm.get("memorial_church")
    if not q or not mc:
        return None
    qx, qz, yaw = q["x"], q["z"], float(mc.get("yaw", 0.0))     # the Quad axis is MemChu's
    V = z.far_tris(qx - 260, qz - 260, qx + 260, qz + 260)
    if not len(V):
        return None
    L = _local(V, qx, qz, yaw)                          # local -z = towards the front (Palm Drive)
    c = L.mean(1)
    inq = (np.abs(c[:, 0]) < 160) & (c[:, 2] > -200) & (c[:, 2] < 160)
    L, c = L[inq], c[inq]
    front = c[:, 2].min()
    sel = c[:, 2] < front + 26.0
    F, cf = L[sel], c[sel]
    order = np.argsort(cf[:, 0])
    blocks, cur = [], [order[0]] if len(order) else []
    for a, b in zip(order[:-1], order[1:]):             # split along the front at gaps > 5 m
        if F[b][:, 0].min() - F[cur][:, :, 0].max() > 5.0:
            blocks.append(cur)
            cur = []
        cur.append(b)
    if cur:
        blocks.append(cur)
    out = []                                            # one item per block: each hands over on its own
    for bl in blocks:
        P = F[bl].reshape(-1, 3)
        x0, x1 = P[:, 0].min(), P[:, 0].max()
        z0, z1 = np.percentile(P[:, 2], [2, 98])
        if x1 - x0 < 8.0:
            continue
        mx, mz = (x0 + x1) / 2, (z0 + z1) / 2
        g = z.ground(*_zone_xz(qx, qz, yaw, mx, mz))
        top = float(np.percentile(P[:, 1], 99))
        eave = g + max(min((top - g) * 0.62, 14.0), 6.0)
        m = Mesh()
        box(m, mx, mz, x1 - x0, z1 - z0, g - 1.0, eave, qd.STONE, top=False)
        hip(m, mx, mz, x1 - x0, z1 - z0, eave, max(top, eave + 2.0), qd.ROOF)
        cx, cz = _zone_xz(qx, qz, yaw, mx, mz)
        out.append((m.transformed(yaw_deg=yaw, tx=qx, tz=qz), (cx, (g + top) / 2, cz)))
    return out or None


def _zone_xz(x, z, yaw_deg, lx, lz):
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    return x + lx * c - lz * s, z + lx * s + lz * c


def dish(z):
    """The Stanford Dish: its own far mesh (models/dish.py), as build_zone places it. Two-sided reflector."""
    from models import dish as dm
    lm = z.lm.get("stanford_dish")
    if not lm:
        return None
    gy = float(lm.get("ground_y", z.ground(lm["x"], lm["z"])))
    m = dm.build(float(lm.get("elev", 58.0)), far=True).transformed(
        yaw_deg=float(lm.get("yaw", 0.0)), tx=lm["x"], ty=gy - 0.3, tz=lm["z"])
    return m, (lm["x"], gy + 26.0, lm["z"]), 0


BUILDERS = {"hoover": hoover, "memchu": memchu, "quad_front": quad_front, "dish": dish}


# ------------------------------------------------------------------ far canopy cells
def boost_spots(cfg):
    """S5's ocm_trees `boost` spots ({at: [x, z], r_m}) -> [(x, z, r)]: the woods seen across open ground
    (dry Lake Lagunita's rim, 290-400 m from the basin) get a far canopy band."""
    ot = (cfg or {}).get("ocm_trees")
    spots = ot.get("boost") if isinstance(ot, dict) else None
    return [(float(b["at"][0]), float(b["at"][1]), float(b.get("r_m", 200.0))) for b in spots or ()]


def canopy_items(built, spots, budget):
    """One triangle per grid cell of far-LOD tree canopy inside the spots: a tree-line silhouette from the
    ground to the canopy top, facing the spot centre (two-sided), in the cell's own far-tree colour. Grouped
    per 128 m chunk (SK_FLAG_CANOPY items; the runtime hands each cell over on its own). The grid coarsens
    until the cells fit `budget` triangles."""
    if not spots or budget <= 0:
        return []
    x0 = min(x - r for x, z, r in spots); x1 = max(x + r for x, z, r in spots)
    z0 = min(z - r for x, z, r in spots); z1 = max(z + r for x, z, r in spots)
    V, C = built.far_tris(x0, z0, x1, z1, kinds=(pnfmt.SUB_TREE,), colours=True)
    if not len(V):
        return []
    c = V.mean(1)
    d = np.min([np.hypot(c[:, 0] - x, c[:, 2] - z) - r for x, z, r in spots], axis=0)
    V, C, c = V[d < 0], C[d < 0], c[d < 0]
    if not len(V):
        return []
    for cell in CANOPY_CELLS:
        key = np.floor(c[:, [0, 2]] / cell).astype(np.int64)
        uk, inv = np.unique(key, axis=0, return_inverse=True)
        if len(uk) <= budget:
            break
    inv = inv.reshape(-1)
    keep = np.argsort(-np.bincount(inv, minlength=len(uk)), kind="stable")[:budget]   # still over: densest cells
    chunks = {}
    for k in sorted(keep):
        sel = inv == k
        cx, cz = (float(v) for v in c[sel][:, [0, 2]].mean(0))
        g = built.ground(cx, cz)
        top = float(np.clip(V[sel][..., 1].max(), g + 6.0, g + 28.0))
        sx, sz = min(spots, key=lambda s_: math.hypot(cx - s_[0], cz - s_[1]))[:2]
        fx, fz = sx - cx, sz - cz                       # face the open ground the band is seen from
        ln = math.hypot(fx, fz) or 1.0
        tx, tz = -fz / ln, fx / ln
        P_ = V[sel].reshape(-1, 3)
        across = (P_[:, 0] - cx) * tx + (P_[:, 2] - cz) * tz
        w = float(np.clip((across.max() - across.min()) * 1.4, cell * 1.1, cell * 1.8))   # overlap: one tree line
        col = np.median(np.stack([(C[sel] >> s_) & 255 for s_ in (0, 8, 16)], -1).reshape(-1, 3), axis=0)
        abgr = int(0xFF000000 | int(col[2]) << 16 | int(col[1]) << 8 | int(col[0]))
        tri = np.array([[cx - tx * w / 2, g + 0.5, cz - tz * w / 2], [cx + tx * w / 2, g + 0.5, cz + tz * w / 2],
                        [cx, top, cz]])
        chunks.setdefault((math.floor(cx / 128), math.floor(cz / 128)), []).append((tri, abgr))
    out = []
    for ck, cells in sorted(chunks.items()):
        P = np.stack([t for t, _ in cells])
        C_ = np.array([[a, a, a] for _, a in cells], np.uint32)
        centre = P.reshape(-1, 3).mean(0)
        rad = float(np.linalg.norm(P.reshape(-1, 3) - centre, axis=1).max()) + 0.5
        out.append((f"canopy_{ck[0]}_{ck[1]}", P, C_, centre, rad, FLAG_CANOPY))
    return out


# ------------------------------------------------------------------ encode / decode
def items_for(zone_id, built, cfg=None):
    """[(name, P (n,3,3), ABGR (n,3) uint32, centre (3,), radius, flags)] for the zone's tier list, then
    the far canopy cells of its ocm_trees boost spots in the triangles left under MAX_TRIS."""
    out = []
    for name in TIERS.get(zone_id, ()):
        r = BUILDERS[name](built)
        if r is None:
            continue
        for k, part in enumerate(r if isinstance(r, list) else [r]):
            mesh, centre = part[0], np.asarray(part[1], np.float64)
            flags = part[2] if len(part) > 2 else FLAG_CLOSED
            P, C = mesh.bake()
            if not len(P):
                continue
            rad = float(np.linalg.norm(P.reshape(-1, 3) - centre, axis=1).max()) + 0.5
            out.append((name if k == 0 else f"{name}_{k}", P, np.asarray(C, np.uint32).reshape(-1, 3), centre, rad, flags))
    left = MAX_TRIS - sum(len(it[1]) for it in out)
    return out + canopy_items(built, boost_spots(cfg), left)[:MAX_ITEMS - len(out)]


def encode(items):
    items = list(items)[:MAX_ITEMS]
    total = sum(len(it[1]) for it in items)
    if not items or total > MAX_TRIS:
        raise ValueError(f"skyline: {len(items)} items, {total} triangles (1..{MAX_ITEMS} items, <= {MAX_TRIS} tris)")
    out = bytearray(HDR.pack(MAGIC, VERSION, len(items), total, 0))
    first = 0
    for _, P, _, c, r, flags in items:
        out += ITEM.pack(float(c[0]), float(c[1]), float(c[2]), float(r), len(P), int(flags), first)
        first += len(P)
    for _, P, C, *_ in items:
        for tri, cols in zip(P, C):
            for (x, y, zz), col in zip(tri, cols):
                out += VERT.pack(int(col), float(x), float(y), float(zz))
    return bytes(out)


def decode(blob):
    """-> list of dicts (centre, radius, flags, P (n,3,3), C (n,3)) — the runtime loader's checks."""
    magic, ver, n, total, _ = HDR.unpack_from(blob, 0)
    assert magic == MAGIC and ver == VERSION and 1 <= n <= MAX_ITEMS and 1 <= total <= MAX_TRIS
    assert len(blob) == HDR.size + n * ITEM.size + total * 3 * VERT.size
    heads = [ITEM.unpack_from(blob, HDR.size + i * ITEM.size) for i in range(n)]
    V = np.frombuffer(blob, np.dtype([("c", "<u4"), ("p", "<f4", 3)]), total * 3, HDR.size + n * ITEM.size)
    out, first = [], 0
    for cx, cy, cz, r, nt, flags, f0 in heads:
        assert f0 == first
        seg = V[first * 3:(first + nt) * 3]
        out.append({"centre": (cx, cy, cz), "radius": r, "flags": flags,
                    "P": seg["p"].reshape(-1, 3, 3).astype(np.float64), "C": seg["c"].reshape(-1, 3)})
        first += nt
    assert first == total
    return out


def write(zone_dir, zone_id, report=None, log=print, cfg=None):
    """Write <zone_dir>/skyline.bin for a built zone (no tier list or nothing found: remove any old file).
    cfg: the zone's regions.yaml entry (default: loaded). Returns {name: triangles} for the report."""
    path = os.path.join(zone_dir, "skyline.bin")
    if zone_id not in TIERS:
        return {}
    if cfg is None:
        from zone_common import load_zone_cfg
        cfg = load_zone_cfg(zone_id)
    items = items_for(zone_id, Built(zone_dir, report), cfg)
    if not items:
        if os.path.exists(path):
            os.remove(path)
        return {}
    blob = encode(items)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, path)
    summary = {name: len(P) for name, P, *_ in items if not name.startswith("canopy_")}
    canopy = [len(P) for name, P, *_ in items if name.startswith("canopy_")]
    if canopy:
        summary["canopy_cells"] = sum(canopy)
        summary["canopy_items"] = len(canopy)
    log(f"skyline: {path}: {summary}, {len(blob)} bytes")
    return summary


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    zone_dir = argv[1].rstrip("/")
    zone_id = json.load(open(os.path.join(zone_dir, "zone.json")))["id"]
    write(zone_dir, zone_id)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
