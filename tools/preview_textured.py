#!/usr/bin/env python3
"""Textured software renders (PNCK v2 materials), like the PSP: nearest texel sampling from the
world set's tiles (tools/textures/world), a mip level picked per triangle from its texel density,
modulated by the vertex colour, then the zone's linear fog.

    tools/.venv/bin/python tools/preview_textured.py house [--out DIR]   # profile houses, PSP eye view
    tools/.venv/bin/python tools/preview_textured.py zone ZONE --eye x,y,z --target x,y,z [--out FILE]

Library: render(tris, eye, target, w, h, fov, sky, fog) where tris = (P (n,3,3), rgb (n,3,3),
UV (n,3,2), M (n,)); load_zone_tris(blobs, eye, rect) decodes chunks (v1 and v2) with the app's LOD.
"""
import argparse
import math
import os
import struct
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from zone_common import materials  # noqa: E402

_TILES = {}
NEAR_M = 90.0


def tile_levels(mid):
    """Material id -> list of mip levels (float rgb arrays), box-filtered like build_textures.py."""
    if mid not in _TILES:
        spec = materials()[int(mid)]
        path = os.path.join(HERE, "textures", "world", spec["file"])
        im = Image.open(path).convert("RGB")
        levels = [np.asarray(im, np.float64) / 255.0]
        per_quad = bool(spec.get("per_quad"))
        w, h = im.size
        k = 1
        while not per_quad and min(w, h) >> k >= 8:
            levels.append(np.asarray(im.resize((w >> k, h >> k), Image.Resampling.BOX), np.float64) / 255.0)
            k += 1
        _TILES[mid] = levels
    return _TILES[mid]


def _clip_near(cx, cy, cz, C, UV, near):
    """Clip one triangle (camera space) against z = near; -> list of (pts (k,3), C (k,3), UV (k,2))."""
    pts = [(np.array([cx[k], cy[k], cz[k]]), C[k], UV[k]) for k in range(3)]
    out = []
    for k in range(3):
        a, b = pts[k], pts[(k + 1) % 3]
        if a[0][2] > near:
            out.append(a)
        if (a[0][2] > near) != (b[0][2] > near):
            t = (near - a[0][2]) / (b[0][2] - a[0][2])
            out.append(tuple(a[j] + t * (b[j] - a[j]) for j in range(3)))
    return [tuple(np.stack([out[0][j], out[i][j], out[i + 1][j]]) for j in range(3)) for i in range(1, len(out) - 1)]


def render(tris, eye, target, w=480, h=272, fov=60.0, sky=(0.55, 0.77, 0.95), fog=None, textured=True):
    """fov is horizontal like preview_zone.zbuffer. fog = (rgb, start, end) or None."""
    P, Crgb, UV, M = tris
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    fwd = target - eye
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 1, 0])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    V = P - eye
    CX, CY, CZ = V @ right, V @ up, V @ fwd
    near = 0.3
    f = 0.5 * w / math.tan(math.radians(fov) / 2)
    img = np.empty((h, w, 3))
    img[:] = sky
    zb = np.zeros((h, w))
    keep = np.nonzero((CZ > near).any(axis=1))[0]
    for t in keep:
        parts = [(np.stack([CX[t], CY[t], CZ[t]], -1), Crgb[t], UV[t])] if (CZ[t] > near).all() else \
            [(p, c, u) for p, c, u in _clip_near(CX[t], CY[t], CZ[t], Crgb[t], UV[t], near)]
        mid = int(M[t]) if textured else 0
        for pts, col, uv in parts:
            iz = 1.0 / pts[:, 2]
            sx = w / 2 + f * pts[:, 0] * iz
            sy = h / 2 - f * pts[:, 1] * iz
            x0, x1 = max(int(np.floor(sx.min())), 0), min(int(np.ceil(sx.max())), w - 1)
            y0, y1 = max(int(np.floor(sy.min())), 0), min(int(np.ceil(sy.max())), h - 1)
            if x0 > x1 or y0 > y1:
                continue
            (ax, bx, cx_), (ay, by, cy_) = sx, sy
            d = (by - cy_) * (ax - cx_) + (cx_ - bx) * (ay - cy_)
            if abs(d) < 1e-9:
                continue
            X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            l0 = ((by - cy_) * (X - cx_) + (cx_ - bx) * (Y - cy_)) / d
            l1 = ((cy_ - ay) * (X - cx_) + (ax - cx_) * (Y - cy_)) / d
            l2 = 1 - l0 - l1
            ins = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
            if not ins.any():
                continue
            z = l0 * iz[0] + l1 * iz[1] + l2 * iz[2]
            sub = zb[y0:y1 + 1, x0:x1 + 1]
            upd = ins & (z > sub)
            if not upd.any():
                continue
            sub[upd] = z[upd]
            w0, w1, w2 = l0[upd] * iz[0] / z[upd], l1[upd] * iz[1] / z[upd], l2[upd] * iz[2] / z[upd]
            c = w0[:, None] * col[0] + w1[:, None] * col[1] + w2[:, None] * col[2]
            if mid:
                u = w0 * uv[0, 0] + w1 * uv[1, 0] + w2 * uv[2, 0]
                v = w0 * uv[0, 1] + w1 * uv[1, 1] + w2 * uv[2, 1]
                levels = tile_levels(mid)
                th, tw = levels[0].shape[:2]
                # texels per pixel from the triangle's uv area vs screen area -> mip level
                sa = abs(d) / 2
                ua = abs((uv[1, 0] - uv[0, 0]) * (uv[2, 1] - uv[0, 1]) - (uv[2, 0] - uv[0, 0]) * (uv[1, 1] - uv[0, 1])) / 2
                rho = math.sqrt(max(ua * tw * th, 1e-9) / max(sa, 1e-9))
                lv = min(len(levels) - 1, max(0, int(math.floor(math.log2(max(rho, 1.0))))))
                tex = levels[lv]
                th, tw = tex.shape[:2]
                tu = (np.floor(np.mod(u, 1.0) * tw).astype(int)) % tw
                tv = (np.floor(np.mod(v, 1.0) * th).astype(int)) % th
                c = c * tex[tv, tu]
            if fog is not None:
                frgb, fs, fe = fog
                ft = np.clip((1.0 / z[upd] - fs) / (fe - fs), 0, 1)[:, None]
                c = c * (1 - ft) + np.asarray(frgb) * ft
            img[y0:y1 + 1, x0:x1 + 1][upd] = c
    return np.clip(img, 0, 1)


def rgb(C):
    """uint32 abgr (n,3) -> rgb floats (n,3,3)."""
    C = np.asarray(C, np.uint32)
    return np.stack([(C >> s) & 255 for s in (0, 8, 16)], -1).astype(np.float64) / 255.0


def decode(blob):
    """PNCK v1/v2 blob -> (cx, cz, [(kind, P, rgb (n,3,3), UV (n,3,2), M (n,), lod)])."""
    magic, ver, ns, cx, cz, nc, _ = struct.unpack_from("<4sHHhhHH", blob, 0)
    assert magic == b"PNCK" and ver in (1, 2)
    off, subs = 40, []
    dt = np.dtype([("c", "<u4"), ("p", "<f4", 3)])
    dtt = np.dtype([("u", "<i2"), ("v", "<i2"), ("c", "<u4"), ("p", "<f4", 3)])
    for _ in range(ns):
        kind, prim, field, n = struct.unpack_from("<BBHI", blob, off)
        off += 8
        if prim == 4:
            a = np.frombuffer(blob, dtype=dtt, count=n, offset=off)
            off += 20 * n
            P = a["p"].astype(np.float64).reshape(-1, 3, 3)
            UV = (np.stack([a["u"], a["v"]], -1).astype(np.float64) / 256.0).reshape(-1, 3, 2)
            subs.append((kind, P, rgb(a["c"].reshape(-1, 3)), UV, np.full(len(P), field, np.int16), 1))
        else:
            a = np.frombuffer(blob, dtype=dt, count=n, offset=off)
            off += 16 * n
            P = a["p"].astype(np.float64).reshape(-1, 3, 3)
            subs.append((kind, P, rgb(a["c"].reshape(-1, 3)), np.zeros((len(P), 3, 2)), np.zeros(len(P), np.int16), field))
    return cx, cz, subs


def load_zone_tris(blobs, eye, rect=None, cs=128.0):
    """Triangles around eye with the app's LOD (near chunks: lod 0+1 incl. textured, else 0+2)."""
    out = [[], [], [], []]
    for blob in blobs.values():
        _, _, _, cx, cz = struct.unpack_from("<4sHHhh", blob, 0)
        if rect is not None and ((cx + 1) * cs < rect[0] or cx * cs > rect[2] or (cz + 1) * cs < rect[1] or cz * cs > rect[3]):
            continue
        dx = max(cx * cs - eye[0], 0, eye[0] - (cx + 1) * cs)
        dz = max(cz * cs - eye[2], 0, eye[2] - (cz + 1) * cs)
        near = math.hypot(dx, dz) < NEAR_M
        for kind, P, C, UV, M, lod in decode(blob)[2]:
            if (lod == 2 and near) or (lod == 1 and not near):
                continue
            for i, a in enumerate((P, C, UV, M)):
                out[i].append(a)
    return tuple(np.concatenate(a) for a in out)


def _houses(out):
    import style_profile as SPf
    from models import house as H
    from zone_common import Mesh, hexrgb
    os.makedirs(out, exist_ok=True)
    prof = SPf.load_profile("midwest_2000s_traditional")
    parts = []
    for i, k in enumerate((0, 2, 3)):
        sp = SPf.sample_house(prof, k)
        r = H.house(15.0, 11.0, sp["floors"], "gable", wall=sp["siding"], roof_col=sp["roof_col"], brick=sp["brick"],
                    garage="right", spec=sp, near_max=140)
        parts.append(r["near"].transformed(tx=(i - 1) * 22.0))
    g = Mesh()
    with g.material("grass"):
        g.quad((-45, 0, -40), (45, 0, -40), (45, 0, 20), (-45, 0, 20), hexrgb("#6E9E45"), out=(0, 1, 0))
    parts.append(g)
    m = Mesh()
    for p in parts:
        m.extend(p)
    P, C, UV, M = m.bake_tex()
    tris = (P, rgb(C), UV, M)
    for name, eye, tgt in (("psp_eye.png", (0, 1.7, -24), (0, 4, 0)), ("psp_34.png", (-14, 1.7, -20), (4, 4, 0))):
        for tx in (True, False):
            img = render(tris, eye, tgt, 480, 272, 60.0, textured=tx)
            Image.fromarray((img * 255).astype(np.uint8)).save(os.path.join(out, name.replace(".png", "" if tx else "_plain") + ".png"))
            big = Image.fromarray((img * 255).astype(np.uint8)).resize((960, 544), Image.NEAREST)
            big.save(os.path.join(out, name.replace(".png", "_x2.png" if tx else "_plain_x2.png")))
    print("wrote", out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("house", "zone"))
    ap.add_argument("zone", nargs="?")
    ap.add_argument("--eye")
    ap.add_argument("--target")
    ap.add_argument("--data")
    ap.add_argument("--out", default=os.path.join(HERE, "..", "build", "textured_preview"))
    a = ap.parse_args()
    if a.what == "house":
        _houses(a.out)
        return 0
    import json
    import pnfmt as F
    import preview_zone as PZ
    d, zj, blobs = PZ.load_zone(a.zone, a.data)
    eye = [float(v) for v in a.eye.split(",")]
    tgt = [float(v) for v in a.target.split(",")]
    tris = load_zone_tris(blobs, eye, (eye[0] - 400, eye[2] - 400, eye[0] + 400, eye[2] + 400))
    fog = (np.array(zj["fog_rgb"]) / 255.0, zj["fog_start"], zj["fog_end"])
    img = render(tris, eye, tgt, 960, 544, 75.0, np.array(zj["sky_rgb"]) / 255.0, fog)
    Image.fromarray((img * 255).astype(np.uint8)).save(a.out if a.out.endswith(".png") else os.path.join(a.out, "zone.png"))
    _ = (json, F)
    return 0


if __name__ == "__main__":
    sys.exit(main())
