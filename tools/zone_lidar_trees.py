"""Individual tree crowns from 3DEP DSM–DTM and optional NAIP imagery."""
import heapq

import numpy as np
import shapely


def aerial_pixels(mosaic, proj, x, z):
    """Sample NAIP, leaving coordinates outside the mosaic invalid."""
    lat, lon = proj.inv(x, z)
    col, row = mosaic.to_px(lat, lon)
    valid = (col >= 0) & (col < mosaic.w) & (row >= 0) & (row < mosaic.h)
    pixel = mosaic.image[row.clip(0, mosaic.h - 1).astype(int), col.clip(0, mosaic.w - 1).astype(int)]
    return pixel.astype(np.float32) / 255, valid & (pixel[..., :3].max(axis=-1) > 0)


def ndvi(pixel):
    return (pixel[..., 3] - pixel[..., 0]) / np.maximum(pixel[..., 3] + pixel[..., 0], 1e-5)


def smooth(values):
    """Binomial smoothing, renormalized over available raster samples."""
    valid = np.isfinite(values)
    data = np.stack((np.where(valid, values, 0), valid)).astype(np.float32)
    for axis in (1, 2):
        pad = [(0, 0)] * 3
        pad[axis] = (1, 1)
        padded = np.moveaxis(np.pad(data, pad, mode="edge"), axis, -1)
        data = np.moveaxis(0.25 * (padded[..., :-2] + padded[..., 2:]) + 0.5 * padded[..., 1:-1], -1, axis)
    return np.divide(data[0], data[1], out=np.zeros_like(values), where=data[1] > 0)


def watershed(heights, mask, seeds):
    """Flood downhill from fixed maxima, assigning every reachable canopy cell to one seed."""
    nr, nc = heights.shape
    levels = np.rint(heights * 20).astype(int).ravel()
    active = mask.ravel()
    labels = np.zeros(nr * nc, dtype=np.int32)
    queue = []
    for label, (r, c) in enumerate(seeds, 1):
        i = r * nc + c
        labels[i] = label
        heapq.heappush(queue, (-levels[i], 0, i, label))
    while queue:
        cost, distance, i, label = heapq.heappop(queue)
        if labels[i] == 0:
            labels[i] = label
        elif labels[i] != label or distance:
            continue
        row, col = divmod(i, nc)
        for j, exists in ((i - 1, col > 0), (i + 1, col < nc - 1),
                          (i - nc, row > 0), (i + nc, row < nr - 1)):
            if exists and active[j] and not labels[j]:
                heapq.heappush(queue, (max(cost, -levels[j]), distance + 1, j, label))
    return labels.reshape(nr, nc)


def crowns(surface, exclusion, *, mosaic=None, proj=None, min_height=4.0, bounds=None, peak_m=1.5):
    """Return (x, z, height, crown radius, kind) for each usable crown. peak_m: the local-maximum radius of a
    crown top (wider on a sparse survey, where canopy noise makes extra peaks)."""
    xs, zs = surface.x, surface.z
    raw = surface.values
    if bounds is not None:
        w, s, e, n = bounds
        i, j = xs.searchsorted([w - 10, e + 10])
        k, l = zs.searchsorted([s - 10, n + 10])
        xs, zs, raw = xs[i:j], zs[k:l], raw[k:l, i:j]
    if min(raw.shape) < 2:
        return []
    dx, dz = float(np.diff(xs).mean()), float(np.diff(zs).mean())
    peaks = smooth(np.where((raw >= 0) & (raw <= 65), raw, np.nan))
    # Include crown margins below the marker threshold, while keeping canopy detached from terrain.
    active = (peaks >= min_height * 0.70) & (raw >= 1.5) & (raw <= 65)
    rows, cols = np.nonzero(active)
    active[rows, cols] &= ~shapely.intersects_xy(exclusion, xs[cols], zs[rows])
    levels = np.where(active, peaks, -np.inf)
    candidates = active & (levels >= min_height)
    ry, rx = max(1, round(peak_m / dz)), max(1, round(peak_m / dx))
    nr, nc = raw.shape
    padded = np.pad(levels, ((ry, ry), (rx, rx)), constant_values=-np.inf)
    for y in range(2 * ry + 1):
        for x in range(2 * rx + 1):
            if (y, x) != (ry, rx):
                neighbor = padded[y:y + nr, x:x + nc]
                candidates &= levels > neighbor if (y, x) < (ry, rx) else levels >= neighbor
    seeds = np.column_stack(np.nonzero(candidates))
    if not len(seeds):
        return []
    labels = watershed(peaks, active, seeds)
    rr, cc = np.nonzero(labels)
    idx = np.argsort(labels[rr, cc], kind="stable")
    rr, cc = rr[idx], cc[idx]
    split = np.r_[0, np.cumsum(np.bincount(labels[rr, cc], minlength=len(seeds) + 1)[1:])]
    result = []
    for (r, c), start, end in zip(seeds, split, split[1:]):
        if (end - start) * dx * dz < 3:
            continue
        iy, ix = rr[start:end], cc[start:end]
        h = float(np.percentile(raw[iy, ix], 95))
        if h < min_height:
            continue
        radius = float(np.sqrt((end - start) * dx * dz / np.pi))
        sharpness = (peaks[r, c] - np.median(peaks[iy, ix])) / h
        score = 0.30 * (h / radius - 3.5) + 2.0 * (sharpness - 0.22)
        if mosaic is not None and mosaic.image.shape[-1] >= 4:
            px, valid = aerial_pixels(mosaic, proj, xs[ix], zs[iy])
            if valid.any():
                vegetation = px[valid]
                score += 0.6 * (0.4 - np.median(ndvi(vegetation)))
                score += 0.4 * (0.35 - np.median(vegetation[:, :3].mean(axis=1)))
        kind = "conifer" if score > 0 else "broadleaf"
        result.append((float(xs[c]), float(zs[r]), h, radius, kind))
    return result


LAWN = {"lawn_paint", "oval_lawn", "pitch", "golf_fairway", "golf_green", "golf_rough"}
PAVING = {"road", "road_minor", "parking", "driveway", "footway", "sidewalk", "plaza", "pavers"}


def surface_colour(mosaic, proj, key, p, palette):
    base = palette[key]
    if mosaic is None or key not in LAWN | PAVING:
        return base
    # A shared 4 m lattice gives neighbouring triangles the same colour and averages several aerial pixels.
    xz = np.round(p[..., [0, 2]] / 4) * 4
    total = np.zeros_like(p, dtype=np.float32)
    count = np.zeros(p.shape[:-1], dtype=int)
    for dx, dz in ((0, 0), (-1, 0), (1, 0), (0, 1), (0, -1)):
        px, keep = aerial_pixels(mosaic, proj, xz[..., 0] + dx, xz[..., 1] + dz)
        keep &= px[..., :3].mean(axis=-1) > 0.10
        if px.shape[-1] >= 4 and key in PAVING:
            keep &= ndvi(px) < 0.25
        total += px[..., :3] * keep[..., None]
        count += keep
    mean = total / np.maximum(count[..., None], 1)
    return np.where((count >= 2)[..., None], base * 0.55 + mean * 0.45, base)
