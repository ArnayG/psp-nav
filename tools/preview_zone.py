#!/usr/bin/env python3
"""Verification renders for a built 3D zone (reads data/zones/<zone>/ only).

    tools/.venv/bin/python tools/preview_zone.py --zone stanford

Writes to tools/cache/previews/:
  <zone>_top.png         top-down render of every chunk from vertex colours (+ landmark markers)
  <zone>_top_core.png    the same, zoomed on the core campus
  <zone>_oblique_*.png   perspective software renders (painter's algorithm) near the Quad/Hoover
  <zone>_height.png      the heightfield
  <zone>_core.obj/.mtl   core campus mesh with vertex colours (opens in Preview / Quick Look)
"""
import argparse
import json
import math
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402

import pnfmt as F  # noqa: E402
from zone_common import ROOT, Proj  # noqa: E402

OUT = os.path.join(HERE, "cache", "previews")
CHECK_POINTS = {   # name: (lat, lon) from OSM / landmarks, drawn as markers
    "Hoover Tower": (37.42752, -122.16677),
    "Memorial Church": (37.42689, -122.17047),
    "The Oval": (37.43000, -122.16942),
    "Main Quad": (37.42740, -122.17020),
}


def load_zone(zone_id, data_dir=None):
    d = data_dir or os.path.join(ROOT, "data", "zones", zone_id)
    if not data_dir and not os.path.exists(d):      # private overlay zone
        d = os.path.join(ROOT, "data", "private", "zones", zone_id)
    zj = json.load(open(os.path.join(d, "zone.json")))
    kind, blobs = F.read_chunk_pak(os.path.join(d, zj["pak"]))
    assert kind == F.PAK_KIND_CHUNKS
    return d, zj, blobs


def decode_np(blob, with_lod=False, with_texture=False):
    """Fast numpy decode of a PNCK blob -> (cx, cz, [(kind, P (n,3,3), rgb (n,3))], colliders)."""
    (cx, cz), records, nc, off = F._chunk_subs(blob)
    subs = []
    for kind, prim, field, start, end, vertex in records:
        textured = prim == F.TEX_TRI
        lod = 1 if textured else field
        layout = [("c", "<u4"), ("p", "<f4", 3)]
        if textured:
            layout.insert(0, ("uv", "<i2", 2))
        v = np.frombuffer(blob, dtype=np.dtype(layout), count=(end - start) // vertex.size, offset=start)
        P = v["p"].astype(np.float64).reshape(-1, 3, 3)
        c = v["c"].reshape(-1, 3)
        rgb = np.stack([(c >> shift) & 255 for shift in (0, 8, 16)], -1).mean(axis=1) / 255.0
        if with_texture:
            uv = v["uv"].reshape(-1, 3, 2) / F.UV_SCALE if textured else np.zeros((len(P), 3, 2))
            subs.append((kind, P, rgb, lod, field if textured else 0, uv))
        else:
            if textured:   # untextured preview: vertex colour times the tile's average colour
                from zone_common import materials
                rgb = np.clip(rgb * materials().get(int(field), {}).get("mean_rgb", 1), 0, 1)
            subs.append((kind, P, rgb, lod) if with_lod else (kind, P, rgb))
    cols = []
    for _ in range(nc):
        n, _ = struct.unpack_from("<HH", blob, off)
        off += 4
        cols.append(np.frombuffer(blob, "<f4", 2 * n, off).reshape(-1, 2))
        off += 8 * n
    return cx, cz, subs, cols


NEAR_M = 90.0      # the app's default near distance (FORMATS.md SubMesh.lod)


def gather(blobs, rect=None, kinds=None, eye=None, cs=128.0, *, textured=False):
    """Triangles of every chunk (optionally only centroids inside rect). LOD like the app: with an
    eye position, chunks nearer than NEAR_M draw lod 0+1, the rest lod 0+2; without one, lod 0+1."""
    Ps, Cs, Ks, Ms, UVs = [], [], [], [], []
    for blob in blobs.values():
        cx, cz, subs, _ = decode_np(blob, with_lod=True, with_texture=textured)
        if rect is not None and ((cx + 1) * cs < rect[0] or cx * cs > rect[2] or (cz + 1) * cs < rect[1] or cz * cs > rect[3]):
            continue
        near = True
        if eye is not None:
            dx = max(cx * cs - eye[0], 0, eye[0] - (cx + 1) * cs)
            dz = max(cz * cs - eye[2], 0, eye[2] - (cz + 1) * cs)
            near = math.hypot(dx, dz) < NEAR_M
        for kind, P, rgb, lod, *tex in subs:
            if (lod == 2 and near) or (lod == 1 and not near):
                continue
            if kinds and kind not in kinds:
                continue
            if rect is not None:
                c = P.mean(axis=1)
                m = (c[:, 0] >= rect[0]) & (c[:, 0] <= rect[2]) & (c[:, 2] >= rect[1]) & (c[:, 2] <= rect[3])
                P, rgb = P[m], rgb[m]
                if textured:
                    tex[1] = tex[1][m]
            if len(P):
                Ps.append(P)
                Cs.append(rgb)
                Ks.append(np.full(len(P), kind))
                if textured:
                    Ms.append(np.full(len(P), tex[0], dtype=int))
                    UVs.append(tex[1])
    result = ((np.concatenate(Ps), np.concatenate(Cs), np.concatenate(Ks)) if Ps else
              (np.empty((0, 3, 3)), np.empty((0, 3)), np.empty(0, dtype=int)))
    if textured:
        result += (np.concatenate(Ms), np.concatenate(UVs)) if Ps else (np.empty(0, dtype=int), np.empty((0, 3, 2)))
    return result


def top_down(P, C, path, rect, proj, title, dpi=110, size=12, marks=True):
    order = np.argsort(P[:, :, 1].max(axis=1), kind="stable")
    P, C = P[order], C[order]
    fig, ax = plt.subplots(figsize=(size, size))
    ax.add_collection(PolyCollection(P[:, :, [0, 2]], facecolors=C, edgecolors="none", antialiased=False))
    if marks:
        for name, (lat, lon) in CHECK_POINTS.items():
            x, z = proj.fwd(lat, lon)
            ax.plot(x, z, "m+", ms=14, mew=2)
            ax.text(x + 8, z - 8, name, color="m", fontsize=9, weight="bold")
    ax.set_xlim(rect[0], rect[2]); ax.set_ylim(rect[3], rect[1])     # +z (south) down
    ax.set_aspect("equal"); ax.set_title(title); ax.set_xlabel("x east (m)"); ax.set_ylabel("z south (m)")
    fig.tight_layout(); fig.savefig(path, dpi=dpi); plt.close(fig)


def oblique(P, C, K, path, eye, target, zj, fov=60.0, w=1280, h=760, far=900.0, fog_scale=1.0):
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    fwd = target - eye; fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 1, 0]); right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    V = P - eye
    cx, cy, cz = V @ right, V @ up, V @ fwd
    near = 0.25
    keep = (cz > near).any(axis=1) & (cz.min(axis=1) < far)
    cx, cy, cz, Ck, Kk = cx[keep], cy[keep], cz[keep], C[keep], K[keep]
    f = 0.5 * w / math.tan(math.radians(fov) / 2)
    full = (cz > near).all(axis=1)
    polys, cols, kinds, dists = [], [], [], []
    sx, sy = w / 2 + f * cx[full] / cz[full], h / 2 - f * cy[full] / cz[full]
    polys += list(np.stack([sx, sy], -1))
    cols.append(Ck[full]); kinds.append(Kk[full]); dists.append(cz[full].mean(axis=1))
    # near-plane clip (Sutherland-Hodgman) for triangles crossing it, so the ground under the
    # eye-level camera is not dropped
    for i in np.nonzero(~full)[0]:
        pts = cam[i]
        outp = []
        for k in range(3):
            a, b = pts[k], pts[(k + 1) % 3]
            ina, inb = a[2] > near, b[2] > near
            if ina:
                outp.append(a)
            if ina != inb:
                t = (near - a[2]) / (b[2] - a[2])
                outp.append(a + t * (b - a))
        if len(outp) < 3:
            continue
        q = np.array(outp)
        polys.append(np.stack([w / 2 + f * q[:, 0] / q[:, 2], h / 2 - f * q[:, 1] / q[:, 2]], -1))
        cols.append(Ck[i:i + 1]); kinds.append(Kk[i:i + 1]); dists.append(np.array([q[:, 2].mean()]))
    Ck, Kk, dist = np.concatenate(cols), np.concatenate(kinds), np.concatenate(dists)
    # fog like the app
    fs, fe = zj["fog_start"] * fog_scale, zj["fog_end"] * fog_scale
    t = np.clip((dist - fs) / (fe - fs), 0, 1)[:, None]
    fog = np.array(zj["fog_rgb"]) / 255.0
    Cf = Ck * (1 - t) + fog * t
    # painter's algorithm in two passes: terrain first (far to near), then everything else, so the
    # draped paint (0.15 m above the terrain) is never painted over by the ground under it
    order = np.lexsort((-dist, Kk != F.SUB_TERRAIN))
    tris = [polys[i] for i in order]
    fig = plt.figure(figsize=(w / 100, h / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_facecolor(np.array(zj["sky_rgb"]) / 255.0)
    ax.add_collection(PolyCollection(tris, facecolors=Cf[order], edgecolors=Cf[order], linewidths=0.3, antialiased=False))
    ax.set_xlim(0, w); ax.set_ylim(h, 0); ax.axis("off")
    fig.savefig(path, dpi=100, facecolor=np.array(zj["sky_rgb"]) / 255.0); plt.close(fig)


def load_preview_textures():
    """Source tiles for the packed material IDs. The world set (data/textures/world.ptx, what the app loads) is
    the superset with the same IDs as the suburb and campus sets; reading only those two left every world-only
    tile (the level-1 facade bays, gothic rubble, slate...) as plain vertex colour, so an offline render showed
    a bay-tiled wall as blank brick."""
    from pathlib import Path
    from PIL import Image
    import yaml

    tiles = {}
    for texture_set in ("suburb", "campus", "world"):
        directory = Path(HERE) / "textures" / texture_set
        for material in yaml.safe_load((directory / "materials.yaml").read_text())["materials"]:
            if material["id"] in tiles:
                continue
            with Image.open(directory / material["file"]) as source:
                tiles[material["id"]] = np.asarray(source.convert("RGB"), dtype=float) / 255
    return tiles


def zbuffer(P, C, path, eye, target, zj, fov=60.0, w=960, h=544, far=None, fog_scale=1.0, *,
            material_ids=None, texcoords=None, textures=None):
    """Eye-level verification render with a real per-pixel depth buffer (like the app, but in
    float precision), near-plane clipped, with the app's linear fog. Slower than oblique()."""
    far = far or zj["fog_end"] * fog_scale + 20
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    fwd = target - eye; fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 1, 0]); right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    V = P - eye
    cx, cy, cz = V @ right, V @ up, V @ fwd
    near = 0.3
    keep = (cz > near).any(axis=1) & (cz.min(axis=1) < far)
    f = 0.5 * w / math.tan(math.radians(fov) / 2)
    # rough frustum cull in x/y
    lim = (np.abs(cx) - cz * (w / 2 / f) * 1.05 > 0) & (cx * np.sign(cx[:, :1]) > 0)
    keep &= ~lim.all(axis=1)
    cx, cy, cz, Ck = cx[keep], cy[keep], cz[keep], C[keep]
    triangles, cols, mats = [], [], []
    use_textures = material_ids is not None and texcoords is not None and textures
    cam = np.stack([cx, cy, cz], axis=-1)
    if use_textures:
        cam = np.concatenate([cam, texcoords[keep]], axis=-1)
        material_ids = material_ids[keep]
    for i in range(len(cz)):
        pts = cam[i]
        if min(p[2] for p in pts) > near:
            triangles.append(pts)
            cols.append(Ck[i])
            mats.append(material_ids[i] if use_textures else 0)
            continue
        outp = []
        for k in range(3):
            a, b = pts[k], pts[(k + 1) % 3]
            if a[2] > near:
                outp.append(a)
            if (a[2] > near) != (b[2] > near):
                t = (near - a[2]) / (b[2] - a[2])
                outp.append(a + t * (b - a))
        for k in range(1, len(outp) - 1):
            triangles.append([outp[0], outp[k], outp[k + 1]])
            cols.append(Ck[i])
            mats.append(material_ids[i] if use_textures else 0)
    if not triangles:
        sky = np.array(zj["sky_rgb"]) / 255.0
        plt.imsave(path, np.broadcast_to(sky, (h, w, 3)))
        return
    Tq = np.asarray(triangles)
    cols = np.asarray(cols)
    sx = w / 2 + f * Tq[..., 0] / Tq[..., 2]
    sy = h / 2 - f * Tq[..., 1] / Tq[..., 2]
    iz = 1.0 / Tq[..., 2]
    fog = np.array(zj["fog_rgb"]) / 255.0
    fs, fe = zj["fog_start"] * fog_scale, zj["fog_end"] * fog_scale
    img = np.empty((h, w, 3)); img[:] = np.array(zj["sky_rgb"]) / 255.0
    zb = np.zeros((h, w))                       # stores 1/z (bigger = nearer)
    x0s = np.clip(np.floor(sx.min(1)), 0, w - 1).astype(int); x1s = np.clip(np.ceil(sx.max(1)), 0, w - 1).astype(int)
    y0s = np.clip(np.floor(sy.min(1)), 0, h - 1).astype(int); y1s = np.clip(np.ceil(sy.max(1)), 0, h - 1).astype(int)
    vis = (sx.max(1) >= 0) & (sx.min(1) < w) & (sy.max(1) >= 0) & (sy.min(1) < h)
    for t in np.nonzero(vis)[0]:
        x0, x1, y0, y1 = x0s[t], x1s[t], y0s[t], y1s[t]
        (ax, bx, cx_), (ay, by, cy_) = sx[t], sy[t]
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
        z = l0 * iz[t, 0] + l1 * iz[t, 1] + l2 * iz[t, 2]
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        upd = ins & (z > sub)
        if not upd.any():
            continue
        sub[upd] = z[upd]
        dist = 1.0 / z[upd]
        ft = np.clip((dist - fs) / (fe - fs), 0, 1)[:, None]
        colour = cols[t]
        if mats[t] and mats[t] in textures:
            tile = textures[mats[t]]
            barycentric = np.column_stack([l0[upd], l1[upd], l2[upd]]) * iz[t]
            uv = (barycentric @ Tq[t, :, 3:]) / z[upd, None]
            tx = np.floor(uv[:, 0] * tile.shape[1]).astype(int) % tile.shape[1]
            ty = np.floor(uv[:, 1] * tile.shape[0]).astype(int) % tile.shape[0]
            colour = colour * tile[ty, tx]
        img[y0:y1 + 1, x0:x1 + 1][upd] = colour * (1 - ft) + fog * ft
    plt.imsave(path, np.clip(img, 0, 1))


class HeightField:
    """Reader + bilinear sampler for height.bin (same rules as the app: edge clamped)."""

    def __init__(self, d):
        data = open(os.path.join(d, "height.bin"), "rb").read()
        magic, ver, _, self.x0, self.z0, self.cell, self.nx, self.nz = struct.unpack_from("<4sHHfffII", data, 0)
        assert magic == b"PNHF" and ver == 1
        self.h = np.frombuffer(data, "<i2", self.nx * self.nz, 28).reshape(self.nz, self.nx) / 10.0

    def sample(self, x, z):
        fx = min(max((x - self.x0) / self.cell, 0), self.nx - 1.000001)
        fz = min(max((z - self.z0) / self.cell, 0), self.nz - 1.000001)
        i, j = int(fx), int(fz)
        u, v = fx - i, fz - j
        h = self.h
        return float((h[j, i] * (1 - u) + h[j, i + 1] * u) * (1 - v) + (h[j + 1, i] * (1 - u) + h[j + 1, i + 1] * u) * v)


def heightfield_png(d, path):
    data = open(os.path.join(d, "height.bin"), "rb").read()
    magic, ver, _, x0, z0, cell, nx, nz = struct.unpack_from("<4sHHfffII", data, 0)
    h = np.frombuffer(data, "<i2", nx * nz, 28).reshape(nz, nx) / 10.0
    fig, ax = plt.subplots(figsize=(10, 10))
    im = ax.imshow(h, extent=(x0, x0 + (nx - 1) * cell, z0 + (nz - 1) * cell, z0), cmap="terrain")
    ax.contour(np.linspace(x0, x0 + (nx - 1) * cell, nx), np.linspace(z0, z0 + (nz - 1) * cell, nz), h,
               levels=np.arange(-20, 140, 10), colors="k", linewidths=0.3)
    fig.colorbar(im, ax=ax, label="m relative to y_ref"); ax.set_title(f"height.bin {nx}x{nz} @ {cell} m")
    ax.set_xlabel("x east (m)"); ax.set_ylabel("z south (m)")
    fig.tight_layout(); fig.savefig(path, dpi=100); plt.close(fig)
    return h


def export_obj(P, C, path):
    """OBJ with per-vertex colours (the 'v x y z r g b' extension that Preview/Quick Look read)."""
    with open(path, "w") as f:
        f.write("# PSP Nav zone preview. Data (c) OpenStreetMap contributors (ODbL), USGS 3DEP.\n")
        V = P.reshape(-1, 3)
        Cv = np.repeat(C, 3, axis=0)
        lines = [f"v {x:.2f} {y:.2f} {-z:.2f} {r:.3f} {g:.3f} {b:.3f}\n" for (x, y, z), (r, g, b) in zip(V, Cv)]
        f.writelines(lines)
        # z flipped -> handedness flips -> reverse winding to keep faces outward
        f.writelines(f"f {i * 3 + 1} {i * 3 + 3} {i * 3 + 2}\n" for i in range(len(P)))


def by_side(bx, bz, d):
    """Offset d metres sideways (perpendicular to the front direction bx, bz)."""
    return (-bz * d, bx * d)


def suburb_views(zone_id, zj, hf, data_dir=None):
    """Views for a home zone from zone.json (spawn = in the street facing the house) and the build
    report's points of interest. -> {name: (eye_xyz_rel, target_xyz_rel, fog_scale)} heights above ground."""
    rep_path = os.path.join(HERE, "cache", f"zone_{zone_id}_report.json")
    if data_dir and os.path.exists(os.path.join(data_dir, "report.json")):
        rep_path = os.path.join(data_dir, "report.json")          # dev builds keep their own report
    rp = json.load(open(rep_path)) if os.path.exists(rep_path) else {}
    sx, sz, yaw = zj["default_spawn"]
    th = math.radians(yaw)
    fx, fz = math.sin(th), -math.cos(th)            # facing the house
    rx, rz = math.cos(th), math.sin(th)
    v = {
        "eye_home.png": ((sx - fx * 4, 1.7, sz - fz * 4), (sx + fx * 20, 3.0, sz + fz * 20), 1.0),
        "eye_home_street.png": ((sx, 1.7, sz), (sx + rx * 60, 2.0, sz + rz * 60), 1.0),
        "eye_home_street2.png": ((sx, 1.7, sz), (sx - rx * 60, 2.0, sz - rz * 60), 1.0),
        "aerial_home.png": ((sx - fx * 45 - rx * 25, 38, sz - fz * 45 - rz * 25), (sx + fx * 15, 0, sz + fz * 15), 2.5),
        "aerial_wide.png": ((sx - fx * 300, 220, sz - fz * 300), (sx + fx * 250, 0, sz + fz * 250), 6.0),
    }
    hm = rp.get("home") or {}
    if hm.get("house_xz"):
        # hero-house close-ups: a front-3/4 from the sidewalk corner and an aerial over the back yard
        hx, hz = hm["house_xz"]
        dd = math.hypot(hx - sx, hz - sz) or 1.0
        ux, uz = (hx - sx) / dd, (hz - sz) / dd          # street -> house
        px, pz = -uz, ux
        v["eye_home_34.png"] = ((sx + px * 16 + ux * 3, 1.7, sz + pz * 16 + uz * 3), (hx, 3.5, hz), 1.0)
        v["eye_home_34b.png"] = ((sx - px * 16 + ux * 3, 1.7, sz - pz * 16 + uz * 3), (hx, 3.5, hz), 1.0)
        v["aerial_home_back.png"] = ((hx + ux * 38 + px * 18, 26, hz + uz * 38 + pz * 18), (hx, 0, hz), 2.5)
    poi = rp.get("poi", {})
    for i, (x, z, r) in enumerate(sorted(poi.get("roundabout", []), key=lambda t: math.hypot(t[0] - sx, t[1] - sz))[:2]):
        v[f"aerial_roundabout{i}.png"] = ((x - 40, 32, z + 40), (x, 0, z), 2.5)
        v[f"eye_roundabout{i}.png"] = ((x - r - 22, 1.7, z + 8), (x, 2.0, z), 1.0)
    ponds = sorted((t for t in poi.get("pond", []) if t[2] >= 3000), key=lambda t: math.hypot(t[0] - sx, t[1] - sz))
    for i, (x, z, a) in enumerate(ponds[:2]):
        rr = math.sqrt(a / math.pi)
        v[f"aerial_pond{i}.png"] = ((x - rr - 40, 40, z + rr + 40), (x, 0, z), 2.5)
        v[f"eye_pond{i}.png"] = ((x - rr - 12, 1.7, z + 4), (x, 1.0, z), 1.0)
        if i == 0:
            # level gaze across the pond to the tree line / far stand-ins on the horizon
            v["eye_horizon.png"] = ((x - rr - 12, 1.7, z + 4), (x + 400, 1.9, z - 40), 1.0)
    lan = sorted(poi.get("lanai", []), key=lambda t: math.hypot(t[0] - sx, t[1] - sz))
    if lan:
        x, z, yy = lan[0]
        t2 = math.radians(yy)
        bx, bz = math.sin(t2), -math.cos(t2)        # house front direction; lanai is behind
        v["aerial_lanai.png"] = ((x - bx * 30 + 25, 30, z - bz * 30 + 25), (x, 0, z), 2.5)
        v["eye_lanai_street.png"] = ((x + bx * 34 + by_side(bx, bz, 25)[0], 1.7, z + bz * 34 + by_side(bx, bz, 25)[1]),
                                     (x + bx * 34 - by_side(bx, bz, 40)[0], 1.5, z + bz * 34 - by_side(bx, bz, 40)[1]), 1.0)
        v["eye_lanai_back.png"] = ((x - bx * 16 + by_side(bx, bz, 6)[0], 1.7, z - bz * 16 + by_side(bx, bz, 6)[1]), (x, 1.6, z), 1.0)
    return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--skip-full", action="store_true", help="skip the slow full-zone top-down render")
    ap.add_argument("--out", default=OUT, help="output directory (e.g. tools/cache/previews/before)")
    ap.add_argument("--only-views", action="store_true", help="only the oblique/eye-level renders")
    ap.add_argument("--data", default=None, help="zone directory to read (default data/zones/<zone>)")
    ap.add_argument("--views", default=None, help="comma-separated substrings: only render matching views")
    a = ap.parse_args()
    out = a.out
    os.makedirs(out, exist_ok=True)
    d, zj, blobs = load_zone(a.zone, a.data)
    proj = Proj(*zj["origin"])
    cs = zj["chunk_size"]
    cx0, cz0, cx1, cz1 = zj["chunk_range"]
    p = lambda n: os.path.join(out, f"{a.zone}_{n}")
    if zj.get("style", "stanford") != "stanford":
        if out == OUT:
            out = os.path.join(OUT, a.zone)
            os.makedirs(out, exist_ok=True)
        hf = HeightField(d)
        views = suburb_views(a.zone, zj, hf, d)
        for name, (e, t, fsc) in views.items():
            if a.views and not any(k in name for k in a.views.split(",")):
                continue
            eye = (e[0], hf.sample(e[0], e[2]) + e[1], e[2])
            tgt = (t[0], hf.sample(t[0], t[2]) + t[1], t[2])
            R = 260 if fsc <= 1.0 else 700
            rect = (min(e[0], t[0]) - R, min(e[2], t[2]) - R, max(e[0], t[0]) + R, max(e[2], t[2]) + R)
            P_, C_, K_ = gather(blobs, rect=rect, eye=eye, cs=cs)
            if name.startswith("eye_"):
                zbuffer(P_, C_, os.path.join(out, name), eye, tgt, zj, fog_scale=fsc)
            else:
                oblique(P_, C_, K_, os.path.join(out, name), eye, tgt, zj, fog_scale=fsc, far=2500)
            print("wrote", name, flush=True)
        if not a.only_views:
            hx, hz = zj["default_spawn"][:2]
            r = (hx - 400, hz - 400, hx + 400, hz + 400)
            Pc, Cc, Kc = gather(blobs, rect=r, cs=cs)
            top_down(Pc, Cc, os.path.join(out, "top_home.png"), r, proj, f"{a.zone} around home (top-down)", marks=False)
            heightfield_png(d, os.path.join(out, "height.png"))
        print("wrote previews to", out)
        return 0

    hx, hz = proj.fwd(*CHECK_POINTS["Hoover Tower"])
    core = (-450, -650, 650, 250)
    if not a.only_views:
        Pc, Cc, Kc = gather(blobs, rect=core)
        top_down(Pc, Cc, p("top_core.png"), core, proj, f"{a.zone} core (top-down, vertex colours)", size=12)
    if not a.skip_full and not a.only_views:
        Pa, Ca, _ = gather(blobs)
        top_down(Pa, Ca, p("top.png"), (cx0 * cs, cz0 * cs, (cx1 + 1) * cs, (cz1 + 1) * cs), proj,
                 f"{a.zone}: all chunks", dpi=150, size=14, marks=True)
    hf = HeightField(d)
    # name: (eye, target, fog_scale). Aerial shots stretch the fog (x3) so the layout stays readable;
    # eye-level shots use the app's real fog.
    views = {
        "oblique_aerial.png": ((-150, 160, -480), (60, 0, -20), 3.0),     # over Palm Drive: Oval, Quad, Hoover
        "oblique_quad.png": ((-40, 45, -170), (0, 0, 10), 2.0),          # Quad front from above Memorial Court
        "oblique_hoover.png": ((200, 20, -110), (300, 45, -15), 1.0),    # looking SE up at Hoover Tower
        "oblique_palmdrive.png": ((150, 1.7, -620), (70, 3, -330), 1.0),  # eye level on Palm Drive facing the Oval
        "oblique_innerquad.png": ((-20, 1.7, -40), (-25, 8, 60), 1.0),   # Inner Quad facing MemChu
        "oblique_hills.png": ((200, 150, 500), (-700, 0, 1500), 5.0),     # SW foothills
        # eye level (1.7 m) walking views with the app's real fog
        "eye_mainquad.png": ((-15, 1.7, -35), (-20, 6, 60), 1.0),         # Inner Quad arcades towards MemChu
        "eye_quadfront.png": ((10, 1.7, -190), (0, 6, -60), 1.0),         # Memorial Court towards the Quad front
        "eye_whiteplaza.png": ((20, 1.7, 335), (85, 4, 255), 1.0),         # White Plaza towards the Claw / Old Union
        "eye_palmdrive.png": ((182, 1.7, -705), (100, 5, -380), 1.0),       # on Palm Drive, palms framing the Oval + Quad
        "eye_engquad.png": ((-380, 1.7, -110), (-300, 6, -230), 1.0),      # Engineering Quad towards Gates / Packard
        "eye_greenlib.png": ((180, 1.7, 160), (250, 6, 60), 1.0),          # Meyer Green towards Green Library
        "eye_stadium.png": ((700, 1.7, -690), (805, 6, -790), 1.0),        # approaching Stanford Stadium
        "oblique_stadium.png": ((620, 70, -560), (805, 0, -787), 1.6),     # stadium bowl from above
        "oblique_engquad.png": ((-250, 60, 20), (-360, 0, -150), 1.6),     # Engineering Quad from above
        "eye_cantor.png": ((-30, 1.7, -470), (-65, 5, -580), 1.0),         # Rodin garden / Cantor
    }
    # heights above ground -> absolute y using height.bin
    views = {n: ((e[0], hf.sample(e[0], e[2]) + e[1], e[2]), (t[0], hf.sample(t[0], t[2]) + t[1], t[2]), fs)
             for n, (e, t, fs) in views.items()}
    big = (-700, -1100, 900, 500)
    Pb, Cb, Kb = gather(blobs, rect=big)
    Pall, Call, Kall = gather(blobs, kinds=(F.SUB_TERRAIN, F.SUB_BUILDING, F.SUB_LANDMARK, F.SUB_TREE))
    for name, (eye, tgt, fsc) in views.items():
        if name.startswith("eye_"):
            zbuffer(Pb, Cb, p(name), eye, tgt, zj, fog_scale=fsc)
            continue
        hills = name == "oblique_hills.png"
        oblique(Pall if hills else Pb, Call if hills else Cb, Kall if hills else Kb, p(name), eye, tgt, zj, fog_scale=fsc, far=3000 if name == "oblique_hills.png" else 900)
    if a.only_views:
        print("wrote previews to", out)
        return 0
    heightfield_png(d, p("height.png"))
    obj_rect = (-260, -420, 380, 140)
    Po, Co, _ = gather(blobs, rect=obj_rect)
    export_obj(Po, Co, p("core.obj"))
    print("wrote previews to", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
