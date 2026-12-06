#!/usr/bin/env python3
"""Render the suburban prop contact sheet with tools/.venv/bin/python tools/preview_props.py."""
from pathlib import Path
from random import Random
import os

import numpy as np

from models import suburb_props as props

OUT = Path(__file__).resolve().parent / "cache" / "previews" / "props"
BACKGROUND = (178, 189, 194)
PANEL_WIDTH, PANEL_HEIGHT = 272, 232

PROPS = [
    ("Stop sign", props.stop_sign, {}, 9),
    ("Mailbox", props.mailbox, {}, 9),
    ("Fire hydrant", props.fire_hydrant, {}, 9),
    ("Street name sign", props.street_name_sign, {}, 9),
    ("Basketball hoop", props.basketball_hoop, {}, 9),
    ("Trash and recycling", props.curbside_bins, {}, 9),
    ("Sedan", props.parked_car, {"variant": "sedan"}, 0),
    ("SUV", props.parked_car, {"variant": "suv"}, 5),
    ("Pickup", props.parked_car, {"variant": "pickup"}, 1),
    ("Golf cart", props.golf_cart, {}, 9),
    ("Playground set", props.playground_set, {}, 9),
    ("Park bench", props.park_bench, {}, 9),
    ("Picnic shelter", props.picnic_shelter, {}, 9),
    ("Swimming pool", props.swimming_pool, {}, 9),
    ("Screened lanai", props.screened_lanai, {}, 9),
    ("Wood privacy fence", props.backyard_fence, {"variant": "wood"}, 9),
    ("White vinyl fence", props.backyard_fence, {"variant": "vinyl"}, 9),
    ("Sprinkler lawn", props.sprinkler_lawn, {}, 9),
    ("US flag", props.us_flag, {}, 9),
]


def project(vertices):
    """Orthographic view from the south-west, with screen y increasing down."""
    xyz = np.array([v[1:] for v in vertices]).reshape(-1, 3, 3)
    towards_eye = np.array([-0.66, 0.48, 0.91])
    towards_eye /= np.linalg.norm(towards_eye)
    right = np.cross((0, 1, 0), towards_eye)
    right /= np.linalg.norm(right)
    up = np.cross(towards_eye, right)
    return xyz @ np.array([right, -up, towards_eye]).T


def rasterize(vertices, projected, limits):
    """Use the baked RGB at each corner and a depth buffer for intersecting parts."""
    centre, scale = limits
    points = projected.copy()
    points[..., :2] = (points[..., :2] - centre) * scale + [PANEL_WIDTH / 2, PANEL_HEIGHT / 2]
    packed = np.array([v[0] for v in vertices], dtype=np.uint32)
    colours = np.stack([(packed >> shift) & 255 for shift in (0, 8, 16)], axis=-1)
    image = np.full((PANEL_HEIGHT, PANEL_WIDTH, 3), BACKGROUND, dtype=np.uint8)
    depth = np.full((PANEL_HEIGHT, PANEL_WIDTH), -np.inf)
    for triangle, colour in zip(points, colours.reshape(-1, 3, 3)):
        xy = triangle[:, :2]
        x0, y0 = np.maximum(np.floor(xy.min(axis=0)).astype(int), 0)
        x1, y1 = np.minimum(np.ceil(xy.max(axis=0)).astype(int), (PANEL_WIDTH, PANEL_HEIGHT))
        if x0 >= x1 or y0 >= y1:
            continue
        a, b, c = xy
        edges = np.column_stack((b - a, c - a))
        if abs(np.linalg.det(edges)) < 1e-8:
            continue
        row, col = np.mgrid[y0:y1, x0:x1]
        samples = np.stack((col + 0.5, row + 0.5), axis=-1)
        wb, wc = ((samples - a) @ np.linalg.inv(edges).T).transpose(2, 0, 1)
        weights = np.stack((1 - wb - wc, wb, wc), axis=-1)
        distance = weights @ triangle[:, 2]
        depth_patch = depth[y0:y1, x0:x1]
        visible = (weights >= -1e-9).all(axis=-1) & (distance > depth_patch)
        depth_patch[visible] = distance[visible]
        image[y0:y1, x0:x1][visible] = np.rint(weights[visible] @ colour).astype(np.uint8)
    return image


def render_contact_sheet(destination):
    """Save the contact sheet to a path or a binary file-like object."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    columns = 4
    rows = (len(PROPS) + columns - 1) // columns
    fig, axes = plt.subplots(rows, columns, figsize=(14, 9.6), layout="constrained")
    fig.patch.set_facecolor("#e7ecee")
    fig.suptitle("Suburban props", fontsize=19, fontweight="bold")
    for ax in axes.flat:
        ax.set_axis_off()
    for ax, (label, builder, kwargs, seed) in zip(axes.flat, PROPS):
        variants = [builder(0, 0, 0, yaw_deg=180, rng=Random(seed), far=far, **kwargs)
                    for far in (False, True)]
        projected = [project(vertices) for vertices in variants]
        points = np.concatenate(projected)[..., :2].reshape(-1, 2)
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        scale = min((PANEL_WIDTH - 34, PANEL_HEIGHT - 29) / np.ptp(points, axis=0))
        panels = [rasterize(vertices, screen, (centre, scale))
                  for vertices, screen in zip(variants, projected)]
        divider = np.full((PANEL_HEIGHT, 4, 3), (231, 236, 238), dtype=np.uint8)
        ax.imshow(np.concatenate((panels[0], divider, panels[1]), axis=1))
        ax.set_title(label, fontsize=11, fontweight="semibold", pad=5)
        for location, lod, vertices in zip((0.25, 0.75), ("Near", "Far"), variants):
            ax.text(location, -0.07, f"{lod} · {len(vertices) // 3} tris",
                    ha="center", va="top", fontsize=8, transform=ax.transAxes)
    fig.savefig(destination, format="png", dpi=160)
    plt.close(fig)


def main():
    OUT.mkdir(exist_ok=True)
    os.environ["MPLCONFIGDIR"] = str(OUT / ".matplotlib")
    path = OUT / "suburb_props.png"
    render_contact_sheet(path)
    print(path)


if __name__ == "__main__":
    main()
