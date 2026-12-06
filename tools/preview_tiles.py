#!/usr/bin/env python3
"""Render PNG previews of a region's tiles.pak (decoded with pnfmt.decode_tile) for sanity checks.

    tools/.venv/bin/python tools/preview_tiles.py paloalto            # default preview set
    tools/.venv/bin/python tools/preview_tiles.py paloalto --zoom 16 --bbox -122.18 37.42 -122.16 37.44 --px 512

Outputs go to tools/cache/previews/.
"""
import argparse
import json
import math

from PIL import Image, ImageDraw, ImageFont

import osm_common as oc
import pnfmt as F

BG = (242, 239, 233)
WATER = (160, 196, 232)
LANDUSE = {1: (200, 230, 180), 2: (215, 235, 195), 3: (160, 205, 150), 4: (232, 228, 222), 5: (240, 218, 218),
           6: (228, 220, 232), 7: (245, 236, 200), 8: (170, 220, 190), 9: (190, 215, 190), 10: (225, 225, 225),
           11: (236, 238, 200), 12: (185, 230, 170)}
BUILDING = (200, 188, 176)
WATERWAY = {1: ((120, 165, 220), 4.0), 2: ((120, 165, 220), 2.0)}
ROAD = {1: ((230, 120, 100), 6), 2: ((240, 160, 110), 5.5), 3: ((250, 200, 120), 5), 4: ((250, 225, 140), 4.5),
        5: ((255, 255, 255), 4), 6: ((255, 255, 255), 3), 7: ((255, 255, 255), 1.6), 8: ((235, 120, 110), 0.8),
        9: ((170, 130, 90), 0.8), 10: ((90, 90, 230), 0.9), 11: ((90, 90, 90), 2.2), 12: ((240, 160, 110), 3)}
PLACE = {1: 16, 2: 14, 3: 12, 4: 10, 5: 10}

PRESETS = {
    # name: (zoom, bbox or None for the whole region, px per tile)
    "stanford_downtown_z16": (16, (-122.1850, 37.4190, -122.1500, 37.4500), 256),
    "quad_oval_z16": (16, (-122.1760, 37.4250, -122.1640, 37.4340), 512),
    "region_z14": (14, None, 256),
    "region_z12": (12, None, 512),
}


def font(size):
    for p in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def render(blobs, z, bbox, px, out_path, road_scale=1.0):
    x0, y0 = oc.lonlat_to_tile(bbox[0], bbox[3], z)
    x1, y1 = oc.lonlat_to_tile(bbox[2], bbox[1], z)
    tx0, ty0, tx1, ty1 = int(x0), int(y0), int(x1), int(y1)
    W, H = (tx1 - tx0 + 1) * px, (ty1 - ty0 + 1) * px
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    s = px / F.VT_EXTENT
    decoded = {}
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            b = blobs.get((z, tx, ty))
            if b is not None:
                decoded[(tx, ty)] = F.decode_tile(b)[1]
            else:
                d.rectangle([(tx - tx0) * px, (ty - ty0) * px, (tx - tx0 + 1) * px - 1, (ty - ty0 + 1) * px - 1],
                            fill=(255, 220, 255))
    labels = []
    # draw pass per layer kind across all tiles so lines aren't overdrawn by neighbour tiles' polygons
    for kind in (F.LAYER_WATER, F.LAYER_LANDUSE, F.LAYER_WATERWAY, F.LAYER_BUILDING, F.LAYER_ROAD, F.LAYER_PLACE):
        for (tx, ty), layers in decoded.items():
            ox, oy = (tx - tx0) * px, (ty - ty0) * px
            for k, geom, feats in layers:
                if k != kind:
                    continue
                for cls, name, parts in feats:
                    if geom == F.GEOM_TRI:
                        col = WATER if k == F.LAYER_WATER else BUILDING if k == F.LAYER_BUILDING else LANDUSE[cls]
                        for part in parts:
                            for i in range(0, len(part), 3):
                                d.polygon([(ox + x * s, oy + y * s) for x, y in part[i:i + 3]], fill=col)
                    elif geom == F.GEOM_LINE:
                        col, w = (WATERWAY if k == F.LAYER_WATERWAY else ROAD)[cls]
                        w = max(1, int(round(w * road_scale * px / 256)))
                        for part in parts:
                            d.line([(ox + x * s, oy + y * s) for x, y in part], fill=col, width=w, joint="curve")
                    else:
                        for part in parts:
                            (x, y), = part
                            labels.append((cls, name, ox + x * s, oy + y * s))
    for cls, name, x, y in labels:
        f = font(int(PLACE.get(cls, 10) * max(1.0, px / 256)))
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(0, 0, 0))
        d.text((x + 4, y - 6), name, fill=(20, 20, 60), font=f, stroke_width=2, stroke_fill=(255, 255, 255))
    # tile grid
    for i in range(tx1 - tx0 + 2):
        d.line([(i * px, 0), (i * px, H)], fill=(210, 210, 210), width=1)
    for j in range(ty1 - ty0 + 2):
        d.line([(0, j * px), (W, j * px)], fill=(210, 210, 210), width=1)
    d.text((6, H - 18), f"z{z} tiles x{tx0}-{tx1} y{ty0}-{ty1}  (c) OpenStreetMap contributors",
           fill=(0, 0, 0), font=font(12))
    img.save(out_path)
    return out_path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("region")
    ap.add_argument("--zoom", type=int)
    ap.add_argument("--bbox", type=float, nargs=4, metavar=("MINLON", "MINLAT", "MAXLON", "MAXLAT"))
    ap.add_argument("--px", type=int, default=256, help="pixels per tile")
    ap.add_argument("--name", default="custom")
    a = ap.parse_args()
    rdir = oc.find_built("regions", a.region)
    region = json.load(open(rdir / "region.json"))
    _, blobs = F.read_pak(rdir / region["pak"])
    out = oc.CACHE / "previews"
    out.mkdir(parents=True, exist_ok=True)
    jobs = {a.name: (a.zoom, tuple(a.bbox) if a.bbox else None, a.px)} if a.zoom else PRESETS
    for name, (z, bbox, px) in jobs.items():
        p = render(blobs, z, bbox or tuple(region["bbox"]), px, out / f"{a.region}_{name}.png")
        print(p)


if __name__ == "__main__":
    main()
