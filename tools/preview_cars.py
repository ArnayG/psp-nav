#!/usr/bin/env python3
"""Preview renders of the modern hero cars (tools/models/{tesla_model_3,tesla_model_x,corvette_c6}.py).

    tools/.venv/bin/python tools/preview_cars.py [model ...]

Writes PNGs to tools/cache/previews/cars/<model>/ (git-ignored) with the z-buffer rasteriser of
preview_mercedes.py (Gouraud vertex colours, as the PSP draws them):
  front34.png / rear34.png   3/4 views from above the front-left / rear-right corner
  side.png / top.png / front.png / rear.png
                             orthographic views with the REAL dimensions drawn over them in red:
                             length x height box, wheelbase and tyre circles (side), length x width
                             (top), width x height (front/rear)
  psp_*.png                  480x272 at the game's 60 deg vertical fov: eye level at 6 m (front 3/4
                             and rear 3/4), the far LOD at 40 m
  sheet.png                  all of the above on one page
and ../sheet_all.png comparing the cars side by side at PSP resolution.
"""
import importlib
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from preview_mercedes import ground, render, to_arrays  # noqa: E402

OUT = os.path.join(HERE, "cache", "previews", "cars")
MODELS = ("tesla_model_3", "tesla_model_x", "corvette_c6")
DIST = 400.0          # orthographic views: a very long lens from far away


def ortho(P, C, view, half_w, w, h, centre=(0, 0.7, 0)):
    """Near-orthographic render; returns (image, metres->pixel function)."""
    cx, cy, cz = centre
    if view == "top":                 # lay the car along the page: horizontal = z, vertical = x
        P = np.stack([P[..., 2], P[..., 1], -P[..., 0]], -1)
        cx, cz = cz, 0.0
        centre = (cx, cy, cz)
    eye = {"side": (-DIST, cy, cz), "top": (cx, DIST, cz + 1e-3), "front": (cx, cy, -DIST),
           "rear": (cx, cy, DIST)}[view]
    fov_h = 2 * math.degrees(math.atan(half_w / DIST))
    fov = 2 * math.degrees(math.atan(math.tan(math.radians(fov_h) / 2) * h / w))
    img = render(P, C, eye, centre, w, h, fov, 2)
    s = w / (2 * half_w)

    def px(a, b):        # view-plane metres (horizontal a, vertical b) -> pixels
        return w / 2 + (a - {"side": cz, "top": cx, "front": cx, "rear": cx}[view]) * s * (
            -1 if view == "rear" else 1), h / 2 - (b - {"side": cy, "top": -cz, "front": cy, "rear": cy}[view]) * s
    return img, px


def overlay(ax, px, segs, circles=()):
    for (a0, b0), (a1, b1) in segs:
        (x0, y0), (x1, y1) = px(a0, b0), px(a1, b1)
        ax.plot([x0, x1], [y0, y1], color="#E02020", lw=1.0)
    for a, b, r in circles:
        t = np.linspace(0, math.tau, 48)
        pts = [px(a + r * math.cos(u), b + r * math.sin(u)) for u in t]
        ax.plot([p[0] for p in pts], [p[1] for p in pts], color="#E02020", lw=0.8)


def box(a0, a1, b0, b1):
    return [((a0, b0), (a1, b0)), ((a1, b0), (a1, b1)), ((a1, b1), (a0, b1)), ((a0, b1), (a0, b0))]


def figure(img, segs, circles, path, px, title):
    h, w = img.shape[:2]
    fig = plt.figure(figsize=(w / 100, h / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.imshow(img)
    overlay(ax, px, segs, circles)
    ax.text(6, 16, title, color="#E02020", fontsize=9)
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    ax.axis("off")
    fig.savefig(path)
    plt.close(fig)
    return plt.imread(path)[..., :3]


def previews(name, out_root=OUT):
    mod = importlib.import_module(f"models.{name}")
    out = os.path.join(out_root, name)
    os.makedirs(out, exist_ok=True)
    R = mod.REAL
    Pn, Cn = to_arrays(mod.build_near(0, 0, 0, 0))
    Pf, Cf = to_arrays(mod.build_far(0, 0, 0, 0))
    Pg, Cg = ground()
    near = (np.concatenate([Pg, Pn]), np.concatenate([Cg, Cn]))
    far = (np.concatenate([Pg, Pf]), np.concatenate([Cg, Cf]))
    L, W, H = R["length"], R["width"], R["height"]
    zf, zr = mod.CAR.axles["front"][0], mod.CAR.axles["rear"][0]
    rf, rr = mod.CAR.axles["front"][2], mod.CAR.axles["rear"][2]
    zc = (mod.CAR.front_z + mod.CAR.rear_z) / 2
    imgs = {}
    k = L / 4.6
    shots = {
        "front34.png": (near, ((-3.6 * k, 2.0, -3.4 * k), (0.4, 0.45, 0.2)), (1024, 640), 50),
        "rear34.png": (near, ((3.5 * k, 1.9, 4.0 * k), (-0.2, 0.5, 0.3)), (1024, 640), 50),
        "psp_front34.png": (near, ((-3.9, 1.6, -4.6), (0, 0.6, 0)), (480, 272), 60),
        "psp_rear34.png": (near, ((3.6, 1.6, 4.9), (0, 0.6, 0)), (480, 272), 60),
        "psp_side.png": (near, ((-6.0, 1.6, 0.0), (0, 0.6, 0)), (480, 272), 60),
        "psp_far40m.png": (far, ((-26.0, 2.0, -30.0), (0, 0.6, 0)), (480, 272), 60),
        "far34.png": (far, ((-3.6 * k, 2.0, -3.4 * k), (0.4, 0.45, 0.2)), (1024, 640), 50),
    }
    for fn, ((P, C), (eye, tgt), (w, h), fov) in shots.items():
        ss = 1 if w == 480 else 2
        imgs[fn] = render(P, C, eye, tgt, w, h, fov, ss)
        plt.imsave(os.path.join(out, fn), imgs[fn])
    P, C = to_arrays(mod.build_near(0, 0, 0, 0, shadow=False))
    yc = H / 2 + 0.05
    img, px = ortho(P, C, "side", L / 2 + 0.35, 1100, 460, (0, yc, zc))
    imgs["side.png"] = figure(img, box(zc - L / 2, zc + L / 2, 0, H) + [((zf, 0.02), (zr, 0.02))],
                              [(zf, rf, rf), (zr, rr, rr)], os.path.join(out, "side.png"), px,
                              f"side: real {L:.3f} x {H:.3f} m, wheelbase {R['wheelbase']:.3f}")
    img, px = ortho(P, C, "top", L / 2 + 0.35, 1100, 560, (0, yc, zc))
    imgs["top.png"] = figure(img, box(zc - L / 2, zc + L / 2, -W / 2, W / 2), [],
                             os.path.join(out, "top.png"), px, f"top: real {L:.3f} x {W:.3f} m")
    for view in ("front", "rear"):
        img, px = ortho(P, C, view, W / 2 + 0.4, 640, 480, (0, yc, zc))
        tf, tr = mod.CAR.axles["front"][1], mod.CAR.axles["rear"][1]
        t = tf if view == "front" else tr
        imgs[f"{view}.png"] = figure(img, box(-W / 2, W / 2, 0, H) + [((-t, 0.02), (t, 0.02))], [],
                                     os.path.join(out, f"{view}.png"), px,
                                     f"{view}: real {W:.3f} x {H:.3f} m, track {2 * t:.3f}")
    # contact sheet
    order = ["front34.png", "rear34.png", "side.png", "top.png", "front.png", "rear.png", "far34.png",
             "psp_front34.png", "psp_rear34.png", "psp_side.png", "psp_far40m.png"]
    tiles = []
    for fn in order:
        im = imgs[fn]
        hh, ww = im.shape[:2]
        sc = 360 / hh
        yi = (np.arange(360) / sc).astype(int).clip(0, hh - 1)
        xi = (np.arange(int(ww * sc)) / sc).astype(int).clip(0, ww - 1)
        tiles.append(im[yi][:, xi])
    rows, row, wsum = [], [], 0
    for t in tiles:
        if wsum + t.shape[1] > 2000 and row:
            rows.append(row)
            row, wsum = [], 0
        row.append(t)
        wsum += t.shape[1] + 6
    rows.append(row)
    width = max(sum(t.shape[1] + 6 for t in r) for r in rows)
    sheet = np.ones((len(rows) * 366, width, 3))
    for i, r in enumerate(rows):
        x = 0
        for t in r:
            sheet[i * 366:i * 366 + 360, x:x + t.shape[1]] = t
            x += t.shape[1] + 6
    plt.imsave(os.path.join(out, "sheet.png"), sheet)
    print(f"{name}: near {len(Pn)} tris, far {len(Pf)} tris -> {out}")
    return imgs


def compare(names, out_root=OUT):
    """compare.png: the cars side by side at one scale (orthographic side view, ground line, 1 m grid)
    and compare_psp.png: parked next to each other seen from 7 m at 480x272."""
    mods = [importlib.import_module(f"models.{n}") for n in names]
    s = 160                                    # pixels per metre
    tiles = []
    for mod in mods:
        P, C = to_arrays(mod.build_near(0, 0, 0, 0, shadow=False))
        L = mod.REAL["length"]
        w, h = int((L + 0.6) * s), int(2.0 * s)
        img, px = ortho(P, C, "side", w / (2 * s), w, h, (0, 0.92, 0))
        segs = [((-L / 2 - 0.3, y), (L / 2 + 0.3, y)) for y in (0.0, 1.0, mod.REAL["height"])]
        tiles.append(figure(img, segs, [], os.path.join(out_root, "_tmp.png"), px,
                            f"{mod.MODEL_INFO['name']}: {mod.REAL['height']:.3f} m"))
    os.remove(os.path.join(out_root, "_tmp.png"))
    width = sum(t.shape[1] for t in tiles) + 8 * (len(tiles) - 1)
    sheet = np.ones((tiles[0].shape[0], width, 3))
    x = 0
    for t in tiles:
        sheet[:, x:x + t.shape[1]] = t[:sheet.shape[0]]
        x += t.shape[1] + 8
    plt.imsave(os.path.join(out_root, "compare.png"), sheet)
    # all parked side by side, noses the same way, 2.6 m apart
    Ps, Cs = [ground(16)[0]], [ground(16)[1]]
    for i, mod in enumerate(mods):
        P, C = to_arrays(mod.build_near((i - (len(mods) - 1) / 2) * 2.6, 0, 0, 0))
        Ps.append(P)
        Cs.append(C)
    img = render(np.concatenate(Ps), np.concatenate(Cs), (-5.5, 1.6, -7.5), (0, 0.8, 0), 480, 272, 60, 2)
    plt.imsave(os.path.join(out_root, "compare_psp.png"), img)


def main():
    names = sys.argv[1:] or MODELS
    psp = []
    for n in names:
        imgs = previews(n)
        psp.append(np.concatenate([imgs["psp_front34.png"], np.ones((272, 4, 3)), imgs["psp_rear34.png"]], axis=1))
    if len(psp) > 1:
        sheet = np.concatenate([np.concatenate([p, np.ones((4, p.shape[1], 3))]) for p in psp])
        plt.imsave(os.path.join(OUT, "sheet_all.png"), sheet)
        compare(names)
    return 0


if __name__ == "__main__":
    sys.exit(main())
