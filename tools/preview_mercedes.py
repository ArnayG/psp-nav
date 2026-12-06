#!/usr/bin/env python3
"""Preview renders of the Mercedes 190D hero model (tools/models/mercedes_190d.py).

    tools/.venv/bin/python tools/preview_mercedes.py [--photo PATH]

Writes PNGs to tools/cache/previews/mercedes/ (git-ignored) using a small numpy z-buffer
rasteriser with Gouraud vertex colours, as the PSP draws them:
  front34.png      front-3/4 from above the front-left corner (the reference photo's angle)
  side.png         left side, long lens
  rear_plate.png   close up on the rear plate (generic default text)
  front_plate.png  close up on the front plate (generic default text)
  far_lod.png      the <= 60-triangle far mesh from the front-3/4 angle
  psp_eye.png      480x272, eye level (1.6 m), ~6 m away, 60 deg vertical fov like the game
  psp_plate_{2,3,4}m.png  480x272 views of the rear plate from 2, 3 and 4 m
  compare.png      reference photo next to front34 (only with --photo; stays in the cache)
"""
import argparse
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from models import mercedes_190d as car  # noqa: E402
from zone_common import Mesh  # noqa: E402

OUT = os.path.join(HERE, "cache", "previews", "mercedes")
SKY = np.array([150, 196, 236]) / 255.0


def to_arrays(verts):
    """PNCK vertex list -> (P (n,3,3), RGB (n,3,3))."""
    a = np.array([v[1:] for v in verts], float).reshape(-1, 3, 3)
    c = np.array([v[0] for v in verts], np.uint32).reshape(-1, 3)
    rgb = np.stack([(c >> s) & 255 for s in (0, 8, 16)], -1) / 255.0
    return a, rgb


def ground(size=14, tile=1.0):
    """Driveway-coloured ground as 1 m tiles (tiles behind the camera are simply dropped)."""
    m = Mesh()
    g = car.DRIVEWAY
    for i in np.arange(-size, size, tile):
        for j in np.arange(-size, size, tile):
            k = 1.0 + 0.012 * (((int(i) * 7 + int(j) * 13) % 5) - 2)      # faint slab variation
            m.quad((i, 0, j), (i + tile, 0, j), (i + tile, 0, j + tile), (i, 0, j + tile), g * k, out=(0, 1, 0))
    P, C = m.bake()
    rgb = np.stack([(C >> s) & 255 for s in (0, 8, 16)], -1) / 255.0
    return P, rgb


def render(P, C, eye, target, w, h, fov=40.0, ss=1):
    """Z-buffered perspective render; fov is vertical (degrees) like mat_perspective."""
    W, H = w * ss, h * ss
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    fwd = target - eye
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 1, 0])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    V = P - eye
    cx, cy, cz = V @ right, V @ up, V @ fwd
    near = 0.05
    keep = (cz > near).all(axis=1)          # the scenes never straddle the near plane except ground
    f = 0.5 * H / math.tan(math.radians(fov) / 2)
    sx = W / 2 + f * cx / np.maximum(cz, near)
    sy = H / 2 - f * cy / np.maximum(cz, near)
    iz = 1.0 / np.maximum(cz, near)
    img = np.empty((H, W, 3))
    img[:] = SKY
    zb = np.zeros((H, W))
    for t in np.nonzero(keep)[0]:
        xs, ys = sx[t], sy[t]
        x0, x1 = max(int(np.floor(xs.min())), 0), min(int(np.ceil(xs.max())), W - 1)
        y0, y1 = max(int(np.floor(ys.min())), 0), min(int(np.ceil(ys.max())), H - 1)
        if x0 > x1 or y0 > y1:
            continue
        (ax, bx, cx_), (ay, by, cy_) = xs, ys
        d = (by - cy_) * (ax - cx_) + (cx_ - bx) * (ay - cy_)
        if abs(d) < 1e-12:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        l0 = ((by - cy_) * (X - cx_) + (cx_ - bx) * (Y - cy_)) / d
        l1 = ((cy_ - ay) * (X - cx_) + (ax - cx_) * (Y - cy_)) / d
        l2 = 1 - l0 - l1
        ins = (l0 >= 0) & (l1 >= 0) & (l2 >= 0)
        if not ins.any():
            continue
        z = l0 * iz[t, 0] + l1 * iz[t, 1] + l2 * iz[t, 2]
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        upd = ins & (z > sub)
        if not upd.any():
            continue
        sub[upd] = z[upd]
        col = (l0[upd, None] * C[t, 0] + l1[upd, None] * C[t, 1] + l2[upd, None] * C[t, 2])
        img[y0:y1 + 1, x0:x1 + 1][upd] = col
    if ss > 1:
        img = img.reshape(h, ss, w, ss, 3).mean(axis=(1, 3))
    return np.clip(img, 0, 1)


def save(img, name, out):
    path = os.path.join(out, name)
    plt.imsave(path, img)
    return path


# camera presets in the car's local frame (front = -z, left = -x)
FRONT34 = ((-3.35, 2.0, -3.05), (0.6, 0.3, 0.3))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photo", help="reference photo for compare.png (never copied out of the cache)")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    Pn, Cn = to_arrays(car.build_near(0, 0, 0, 0))
    Pf, Cf = to_arrays(car.build_far(0, 0, 0, 0))
    Pg, Cg = ground()
    near = (np.concatenate([Pg, Pn]), np.concatenate([Cg, Cn]))
    far = (np.concatenate([Pg, Pf]), np.concatenate([Cg, Cf]))
    shots = {
        "front34.png": (near, FRONT34, (1024, 768), 56, 2),
        "side.png": (near, ((-11.0, 1.0, 0.0), (0, 0.65, 0)), (1200, 500), 22, 2),
        "rear34.png": (near, ((3.6, 1.9, 4.4), (-0.1, 0.6, 0.4)), (1024, 768), 45, 2),
        "rear_plate.png": (near, ((0.0, 0.85, 3.25), (0, 0.66, 2.2)), (800, 500), 40, 2),
        "front_plate.png": (near, ((car.FRONT_PLATE_X * 0.5, 0.55, -3.3), (car.FRONT_PLATE_X * 0.5, 0.38, -2.2)), (800, 500), 40, 2),
        "far_lod.png": (far, FRONT34, (1024, 768), 50, 2),
        "psp_eye.png": (near, ((-3.9, 1.6, -4.6), (0, 0.6, 0)), (480, 272), 60, 1),
        "psp_plate_2m.png": (near, ((0.3, 1.6, 2.2 + 2.0), (0, 0.66, 2.2)), (480, 272), 60, 1),
        "psp_plate_3m.png": (near, ((0.3, 1.6, 2.2 + 3.0), (0, 0.66, 2.2)), (480, 272), 60, 1),
        "psp_plate_4m.png": (near, ((0.3, 1.6, 2.2 + 4.0), (0, 0.66, 2.2)), (480, 272), 60, 1),
        "psp_front_3m.png": (near, ((-0.3, 1.6, -2.2 - 3.0), (0, 0.4, -2.2)), (480, 272), 60, 1),
    }
    imgs = {}
    for name, ((P, C), (eye, tgt), (w, h), fov, ss) in shots.items():
        imgs[name] = render(P, C, eye, tgt, w, h, fov, ss)
        print("wrote", save(imgs[name], name, a.out))
    if a.photo:
        photo = plt.imread(a.photo)[..., :3]
        photo = photo / 255.0 if photo.dtype == np.uint8 else photo
        model = imgs["front34.png"]
        ph, pw = photo.shape[:2]
        mh, mw = model.shape[:2]
        if (ph, pw) != (mh, mw):        # nearest-neighbour fit of the photo to the render size
            yi = (np.arange(mh) * ph / mh).astype(int)
            xi = (np.arange(mw) * pw / mw).astype(int)
            photo = photo[yi][:, xi]
        comp = np.concatenate([photo, np.ones((mh, 8, 3)), model], axis=1)
        print("wrote", save(comp, "compare.png", a.out))
    print(f"near {len(Pn)} tris, far {len(Pf)} tris")
    return 0


if __name__ == "__main__":
    sys.exit(main())
