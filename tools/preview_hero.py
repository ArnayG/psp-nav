#!/usr/bin/env python3
"""Preview renders of a hero house spec on its own (tools/models/hero_house.py), for fast iteration.

    tools/.venv/bin/python tools/preview_hero.py SPEC.yaml --out tools/cache/previews/<zone>/hero/model

SPEC.yaml is a hero_house spec (usually private, e.g. private/hero/<zone>.yaml). Writes front34.png,
front.png, right34.png, back34.png, aerial.png, far.png and psp_eye.png (480x272, 60 deg like the game)
and prints the triangle counts. Nothing leaves the machine; the output dir should be git-ignored.
"""
import argparse
import os
import sys

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from models import hero_house as HH  # noqa: E402
from preview_mercedes import render, save  # noqa: E402
from zone_common import Mesh, hexrgb  # noqa: E402


def rgb_of(P, C):
    return P, np.stack([(C >> s) & 255 for s in (0, 8, 16)], -1).astype(float) / 255.0


def pnck(verts):
    a = np.array([v[1:] for v in verts], float).reshape(-1, 3, 3)
    c = np.array([v[0] for v in verts], np.uint32).reshape(-1, 3)
    return a, c


def lawn(x0, x1, z0, z1, paint):
    m = Mesh()
    g = hexrgb("#6E9A45")
    for i in np.arange(x0, x1, 2.0):
        for j in np.arange(z0, z1, 2.0):
            m.quad((i, 0, j), (i + 2, 0, j), (i + 2, 0, j + 2), (i, 0, j + 2), g * (0.97 + 0.03 * ((int(i + j) % 3))), out=(0, 1, 0))
    from zone_common import earcut_polygon
    cols = {"mulch": "#6B4A33", "apron": "#9A6650", "pool": "#4FA6D0", "pool_deck": "#D8CDB4", "sidewalk": "#CCC8BE",
            "driveway": "#BDB9AE", "pavers": "#8D8A85"}
    for lift, (k, polys) in enumerate(paint.items()):
        for p in polys:
            for g_ in getattr(p, "geoms", [p]):
                if g_.is_empty or g_.geom_type != "Polygon":
                    continue
                for t in earcut_polygon(g_):
                    y = 0.02 + 0.01 * lift
                    m.tri((t[0][0], y, t[0][1]), (t[1][0], y, t[1][1]), (t[2][0], y, t[2][1]), hexrgb(cols.get(k, "#888888")), out=(0, 1, 0))
    return m.bake()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--out", required=True)
    ap.add_argument("--views", default=None)
    a = ap.parse_args()
    spec = yaml.safe_load(open(a.spec))
    os.makedirs(a.out, exist_ok=True)
    res = HH.build(spec)
    yard = HH.yard_layout(spec, res)
    print(f"near {len(res['near'])} tris, far {len(res['far'])}, ridge {res['ridge']:.2f}, lod {res['lod']}")
    Pn, Cn = res["near"].bake()
    Pf, Cf = res["far"].bake()
    x0, z0, x1, z1 = res["footprint"].bounds
    paint = dict(yard["paint"])
    dw = spec.get("driveway") or {}
    if dw.get("apron"):
        from shapely.geometry import box, LineString
        ax0, ax1, az0, az1 = dw["apron"]
        polys = [box(ax0, az0, ax1, az1)]
        if dw.get("path"):
            polys.append(LineString(dw["path"]).buffer(dw.get("w", 5.5) / 2, cap_style="flat"))
        paint[dw.get("paint", "driveway")] = polys
    Pg, Cg = lawn(x0 - 14, x1 + 14, z0 - 22, z1 + 14, paint)
    props = []
    yard_n = 0
    for kind, x, z, yaw, opt in yard["props"]:
        if kind in ("hero_shrub", "hero_flower"):
            v = HH.shrub(x, 0, z, yaw, s=opt.get("s", 1.0), flowers=kind == "hero_flower", seed=int(x * 100 + z))
        elif kind == "ac_unit":
            v = HH.ac_unit(x, 0, z, yaw)
        elif kind == "fence":
            v = HH.fence_segment(x, 0, z, yaw, opt.get("len", 2.4), opt.get("variant", "vinyl"))
        else:
            continue
        P, C = pnck(v)
        yard_n += len(P)
        props.append((P, C))
    if spec.get("mailbox"):
        P, C = pnck(HH.numbered_mailbox((x0 + x1) / 2 + 4, 0, z0 - 12, 0.0, spec["mailbox"].get("number", "")))
        yard_n += len(P)
        props.append((P, C))
    print(f"yard props {yard_n} tris; paint classes {sorted(paint)}")
    allP = np.concatenate([Pg, Pn] + [p for p, _ in props])
    allC = np.concatenate([Cg, Cn] + [c for _, c in props])
    P, C = rgb_of(allP, allC)
    Pfar, Cfar = rgb_of(np.concatenate([Pg, Pf]), np.concatenate([Cg, Cf]))
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    W_, D_ = x1 - x0, z1 - z0
    shots = {
        "front34.png": ((P, C), ((cx + W_ * 0.9, 3.0, z0 - W_ * 1.1), (cx, 3.0, cz)), (1024, 640), 45),
        "front.png": ((P, C), ((cx, 1.7, z0 - 20), (cx, 3.2, cz)), (1024, 640), 45),
        "right34.png": ((P, C), ((cx - W_ * 0.9, 3.0, z0 - W_ * 1.0), (cx, 3.0, cz)), (1024, 640), 45),
        "back34.png": ((P, C), ((cx + W_ * 0.8, 6.0, z1 + W_ * 1.1), (cx, 2.5, cz)), (1024, 640), 45),
        "aerial.png": ((P, C), ((cx + 18, 26, z0 - 22), (cx, 0, cz)), (1024, 640), 45),
        "far.png": ((Pfar, Cfar), ((cx + W_ * 0.9, 3.0, z0 - W_ * 1.1), (cx, 3.0, cz)), (1024, 640), 45),
        "psp_eye.png": ((P, C), ((cx + 3, 1.7, z0 - 16), (cx, 3.0, cz)), (480, 272), 60),
    }
    for name, ((PP, CC), (eye, tgt), (w, h), fov) in shots.items():
        if a.views and not any(k in name for k in a.views.split(",")):
            continue
        save(render(PP, CC, eye, tgt, w, h, fov=fov, ss=2 if w > 500 else 1), name, a.out)
        print("wrote", os.path.join(a.out, name))


if __name__ == "__main__":
    sys.exit(main())
