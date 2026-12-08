#!/usr/bin/env python3
"""Build an indexed PNTX set from PNG material tiles."""
import argparse
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image
import yaml

import pnfmt as F

ROOT = Path(__file__).resolve().parent.parent


def procedural_tile(name, size):
    """Small seamless tiles for exercising material sampling before art is available."""
    w, h = size
    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(h):
        for x in range(w):
            if name == "brick":
                bx = (x + 8 * (y // 8 % 2)) % 16
                c = (194, 179, 162) if bx == 0 or y % 8 == 0 else (174, 92, 72)
            elif name == "siding":
                c = (175, 187, 186) if y % 8 == 0 else (220, 229, 222)
            elif name == "shingles":
                bx = (x + 8 * (y // 8 % 2)) % 16
                c = (88, 80, 76) if bx == 0 or y % 8 == 0 else (132, 122, 113)
            elif name == "windows":
                c = (206, 203, 179) if x % 16 < 2 or y % 16 < 2 else (116, 159, 182)
            else:
                raise ValueError(f"no procedural pattern for {name}")
            n = (x * 17 + y * 13 + x * y) % 9 - 4
            pixels[x, y] = tuple(t + n for t in c)
    return image


def indexed_tile(id_, image, entries, mip_count):
    rgba = image.convert("RGBA")
    quantized = rgba.quantize(colors=entries, method=Image.Quantize.FASTOCTREE)
    raw = quantized.getpalette("RGBA")
    ncolors = max(quantized.tobytes()) + 1
    colors = [tuple(raw[i:i + 4]) for i in range(0, 4 * ncolors, 4)]
    palette = tuple(F.abgr(*color) for color in colors) + (0,) * (entries - ncolors)

    @lru_cache(maxsize=None)
    def nearest(color):
        return min(range(ncolors), key=lambda i: sum((x - y) ** 2 for x, y in zip(color, colors[i])))

    levels = [quantized.tobytes()]
    w, h = rgba.size
    for l in range(1, mip_count):
        mip = rgba.resize((max(1, w >> l), max(1, h >> l)), Image.Resampling.BOX)
        pixels = mip.tobytes()
        levels.append(bytes(nearest(tuple(pixels[i:i + 4])) for i in range(0, len(pixels), 4)))
    return F.TextureTile(id_, w, h, palette, tuple(levels))


def default_mips(size, per_quad=False):
    """Mip chain down to 8 texels for every material. Repeating ones (brick, siding, shingles) shimmer
    badly at 15-30 m without mips, and so do per-quad decals: a 32-texel window on a 1.3 m pane is
    minified 4-8x at 40 m, and the mullions break into dotted moire (user report 2026-12-07)."""
    return max(1, min(size).bit_length() - 3)


def build_set(source, output, procedural=False, include=()):
    """Pack source/materials.yaml (tools/textures/<set>/ schema: id, name, file, size, palette, tile_m,
    per_quad, tint, mean_rgb; `palette_size`/`mip_levels` also accepted) and its PNG tiles into output.
    Material id 0 means untextured; ids are global across sets."""
    spec = yaml.safe_load((source / "materials.yaml").read_text())
    materials = spec.get("materials") if isinstance(spec, dict) else None
    if not isinstance(materials, list) or not 1 <= len(materials) <= F.MAX_MATERIALS:
        raise ValueError("materials.yaml must define a list of 1–64 materials")
    tiles, names = [], set()
    sources = [(m, source) for m in materials]
    ids = {m["id"] for m in materials}
    for other in include:
        for m in yaml.safe_load((other / "materials.yaml").read_text())["materials"]:
            if m["id"] not in ids:
                sources.append((m, other))
                ids.add(m["id"])
    for m, directory in sources:
        id_, name, size = (m[k] for k in ("id", "name", "size"))
        entries = m["palette"] if "palette" in m else m["palette_size"]
        size = (size, size) if isinstance(size, int) else tuple(size)
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or name in names:
            raise ValueError(f"invalid or duplicate material name {name!r}")
        names.add(name)
        if size not in F.TEXTURE_SIZES or entries not in (16, 256):
            raise ValueError(f"{name} requires 32x32, 64x64 or 128x64 and a 16- or 256-entry palette")
        mips = m.get("mip_levels", default_mips(size, bool(m.get("per_quad", False))))
        if type(mips) is not int or not 1 <= mips <= max(size).bit_length():
            raise ValueError(f"{name} has an invalid mip level count")
        if type(id_) is not int or not 1 <= id_ <= F.MAX_MATERIALS:
            raise ValueError(f"{name} has an invalid material ID")
        if procedural:
            image = procedural_tile(name, size)
        else:
            path = directory / m.get("file", name + ".png")
            with Image.open(path, formats=["PNG"]) as png:
                if png.size != size:
                    raise ValueError(f"{path} has size {png.size}, expected {size}")
                image = png.convert("RGBA")
        tiles.append(indexed_tile(id_, image, entries, mips))
    output.parent.mkdir(parents=True, exist_ok=True)
    F.write_textures(output, tiles)
    F.write_texture_means(output, tiles)
    return len(tiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set", help="directory under tools/textures")
    parser.add_argument("--out", type=Path, help="output path (default data/textures/<set>.ptx)")
    parser.add_argument("--include-set", action="append", default=[], help="include missing material IDs from another art set")
    parser.add_argument("--procedural", action="store_true", help="generate placeholder tiles for the default set")
    parser.add_argument("--means-only", action="store_true", help="generate the .mean companion from the existing .ptx")
    args = parser.parse_args()
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]{1,31}", name) for name in [args.set, *args.include_set]):
        parser.error("invalid texture set name")
    output = args.out or ROOT / "data" / "textures" / (args.set + ".ptx")
    try:
        if args.means_only:
            F.write_texture_means(output, F.read_textures(output))
            print(f"{output.with_suffix('.mean')}: generated from {output}")
            return
        # the placeholder set lives outside tools/textures/ (its ids are not the global art ids)
        base = ROOT / "tools" / ("textures_procedural" if args.procedural else "textures")
        count = build_set(base / args.set, output, args.procedural, include=[base / name for name in args.include_set])
    except (OSError, KeyError, TypeError, ValueError, yaml.YAMLError) as err:
        parser.error(str(err))
    print(f"{output}: {count} materials, {output.stat().st_size} bytes")


if __name__ == "__main__":
    main()
