"""Minimal textured building panel with an untextured far stand-in."""

from pnfmt import SUB_BUILDING, abgr


def submeshes(width=4.0, height=3.0, tile_m=1.0, material=1):
    """Panel at z=0 facing +z, with its bottom-left corner at the origin."""
    c = abgr(220, 220, 220)  # baked light × tint
    points = [(0, 0), (width, 0), (width, height), (0, height)]
    near = [(x / tile_m, (height - y) / tile_m, c, x, y, 0.0) for x, y in points]
    far = [(c, x, y, 0.0) for x, y in points]
    indices = (0, 1, 2, 0, 2, 3)
    return [
        (SUB_BUILDING, [near[i] for i in indices], 1, material),
        (SUB_BUILDING, [far[i] for i in indices], 2),
    ]
