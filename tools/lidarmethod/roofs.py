"""Fit height graphs and turn their plane intersections into clipped roof patches."""

from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
from shapely import contains_xy
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.ops import split

ROOF_TYPES = ("flat", "gable", "hip", "shed", "gambrel", "mansard", "dome", "complex", "tiered")
SHAPES = {"flat": "flat", "gabled": "gable", "hipped": "hip", "half-hipped": "hip",
          "side_hipped": "hip", "skillion": "shed", "gambrel": "gambrel",
          "mansard": "mansard", "dome": "dome", "pyramidal": "hip",
          "saltbox": "gable", **{k: k for k in ROOF_TYPES}}


@dataclass
class Roof:
    kind: str
    patches: list
    rms: float
    fallback: bool
    alternatives: list = field(default_factory=list)


def polygons(geom):
    if isinstance(geom, Polygon):
        if not geom.is_empty and geom.area > 1e-8:
            yield geom
    elif hasattr(geom, "geoms"):
        for piece in geom.geoms:
            yield from polygons(piece)


def axes(poly):
    corners = np.asarray(poly.minimum_rotated_rectangle.exterior.coords[:4])
    edges = np.roll(corners, -1, axis=0) - corners
    u = edges[np.linalg.norm(edges, axis=1).argmax()]
    u /= np.linalg.norm(u)
    if u[0] < 0 or (u[0] == 0 and u[1] < 0):
        u = -u
    return np.array([u, [-u[1], u[0]]])


def affine(points):
    return np.column_stack((points, np.ones(len(points))))


def _rms(residual):
    """Bound the influence of outliers while retaining a penalty for missed structure."""
    return float(np.sqrt(np.mean(np.minimum(np.abs(residual), 3.0) ** 2)))


def _cell_planes(xz, y, cell=1.5, min_points=6, flatness=0.07):
    """Least-squares planes of small grid cells. -> (cell planes (k, 3), per-point slope (n, 2), NaN where
    the point's cell is too sparse or not planar: ridges, valleys, chimneys, trees)."""
    keys = np.floor(xz / cell).astype(np.int64)
    _, inverse, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
    inverse = inverse.ravel()
    order = np.argsort(inverse, kind="stable")
    starts = np.r_[0, np.cumsum(counts)]
    xy = affine(xz)
    slopes = np.full((len(counts), 2), np.nan)
    planes = []
    for c in np.flatnonzero(counts >= min_points):
        ids = order[starts[c]:starts[c + 1]]
        local = xy[ids] - [xz[ids, 0].mean(), xz[ids, 1].mean(), 0]
        p, *_ = np.linalg.lstsq(local, y[ids], rcond=None)
        if np.sqrt(np.mean((local @ p - y[ids]) ** 2)) < flatness and np.linalg.norm(p[:2]) <= 1.6:
            slopes[c] = p[:2]
            planes.append([p[0], p[1], p[2] - p[0] * xz[ids, 0].mean() - p[1] * xz[ids, 1].mean()])
    return np.asarray(planes).reshape(-1, 3), slopes[inverse]


def segment(xz, y, *, max_planes=12):
    """Deterministic, normal-consistent RANSAC with a full-support refit and near-coplanar merge.
    Hypotheses are global point triples plus the planes of small planar grid cells; a point only supports a
    plane when its own cell's slope agrees, so a shallow plane slicing across several facets of a hip roof
    cannot collect a band of contour points from each of them."""
    rng = np.random.default_rng(21)
    xy = affine(xz)
    cell_planes, point_slope = _cell_planes(xz, y)
    known = np.isfinite(point_slope[:, 0])
    keep = np.arange(len(y))
    planes = []
    minimum = max(8, int(0.03 * len(y))) if len(y) >= 400 else max(8, int(0.065 * len(y)))

    def support(p, ids, tol):
        ok = np.abs(xy[ids] @ p - y[ids]) < tol
        agree = ~known[ids] | (np.linalg.norm(point_slope[ids] - p[:2], axis=1) < 0.16)
        return ids[ok & agree]

    for _ in range(max_planes):
        if len(keep) < minimum:
            break
        sample = keep if len(keep) <= 1200 else rng.choice(keep, 1200, replace=False)
        picks = rng.choice(sample, size=(110, 3))
        fits = xy[picks]
        stable = np.abs(np.linalg.det(fits)) > 0.3
        trials = [np.array([[0, 0, np.median(y[sample])]])]
        if np.any(stable):
            trials.append(np.linalg.solve(fits[stable], y[picks[stable], None])[..., 0])
        if len(cell_planes):
            pick = cell_planes if len(cell_planes) <= 240 else cell_planes[rng.choice(len(cell_planes), 240, replace=False)]
            trials.append(pick)
        trials = np.vstack(trials)
        trials = trials[np.linalg.norm(trials[:, :2], axis=1) <= 1.6]
        residual = np.abs(xy[sample] @ trials.T - y[sample, None])
        agree = ~known[sample, None] | (np.linalg.norm(point_slope[sample, None, :] - trials[None, :, :2], axis=2) < 0.16)
        inliers = (residual < 0.19) & agree
        score = inliers.sum(axis=0) - (np.minimum(residual, 0.19) / 0.19).mean(axis=0)
        p = trials[np.argmax(score)]
        ids = support(p, keep, 0.22)
        if len(ids) < minimum:
            break
        p = np.linalg.lstsq(xy[ids], y[ids], rcond=None)[0]
        ids = support(p, keep, 0.22)
        if len(ids) < minimum:
            break
        for j, (q, members) in enumerate(planes):
            if np.linalg.norm(p[:2] - q[:2]) < 0.07 and np.max(np.abs(xy[ids] @ (p - q))) < 0.45:
                ids = np.concatenate((members, ids))
                planes[j] = (np.linalg.lstsq(xy[ids], y[ids], rcond=None)[0], ids)
                break
        else:
            planes.append((p, ids))
        keep = np.setdiff1d(keep, ids, assume_unique=True)
    planes.sort(key=lambda entry: -len(entry[1]))
    return planes


def classify_slopes(slopes):
    """Classify significant roof normals expressed as horizontal height gradients."""
    slopes = np.asarray(slopes)
    if len(slopes) == 0:
        return "complex"
    lengths = np.linalg.norm(slopes, axis=1)
    pitched = slopes[lengths >= 0.10]
    if not len(pitched):
        return "flat"
    if len(pitched) == 1:
        return "shed"
    directions = []
    for p in pitched:
        d = p / np.linalg.norm(p)
        for group in directions:
            if d @ (group[0] / np.linalg.norm(group[0])) > 0.91:
                group.append(p)
                break
        else:
            directions.append([p])
    dirs = np.array([g[0] / np.linalg.norm(g[0]) for g in directions])
    changes = sum(np.ptp(np.linalg.norm(g, axis=1)) > 0.28 for g in directions)
    if len(dirs) == 2 and dirs[0] @ dirs[1] < -0.80:
        return "gambrel" if changes == 2 else "gable"
    directions_dot = dirs @ dirs.T
    if len(dirs) == 4 and np.all(directions_dot.min(axis=1) < -0.81):
        return "mansard" if changes >= 3 else "hip"
    if len(dirs) == 3 and np.count_nonzero(directions_dot < -0.81) == 2:
        a, b = np.where(directions_dot < -0.81)
        end = next(i for i in range(3) if i not in a)
        if abs(directions_dot[end, a[0]]) < 0.35 and abs(directions_dot[end, b[0]]) < 0.35:
            return "hip"
    if len(dirs) >= 6 and not np.any(np.linalg.norm(dirs.mean(axis=0)) > 0.32):
        return "dome"
    return "complex"


def label_roof(tris):
    """Roof form of a finished shell's upward faces, from projected-area-weighted slope clusters (the rule
    lidarmethod.validate applies to the OCM meshes, so labels describe the geometry the same way)."""
    tris = np.asarray(tris, dtype=float)
    if not len(tris):
        return "flat"
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(n, axis=1)
    up = n[:, 1] > 0.4 * np.maximum(length, 1e-12)
    if not up.any():
        return "flat"
    n, tris = n[up], tris[up]
    weight = n[:, 1] / 2                      # projected (plan) area
    slope = -n[:, (0, 2)] / n[:, 1:2]
    flat = np.linalg.norm(slope, axis=1) < 0.10
    total = weight.sum()
    if weight[flat].sum() > 0.66 * total:
        heights = tris[flat, :, 1].mean(axis=1)
        order = np.argsort(heights)
        h, w = heights[order], weight[flat][order]
        cuts = np.flatnonzero(np.diff(h) > 0.85) + 1
        levels = [part.sum() for part in np.split(w, cuts)]
        return "tiered" if sum(level >= 0.12 * total for level in levels) > 1 else "flat"
    groups = []
    for k in np.argsort(-weight):
        for g in groups:
            if np.linalg.norm(slope[k] - g[0] / g[1]) < 0.13:
                g[0] += slope[k] * weight[k]
                g[1] += weight[k]
                break
        else:
            groups.append([slope[k] * weight[k], weight[k]])
    large = [g[0] / g[1] for g in groups if g[1] >= 0.065 * total]
    kind = classify_slopes(large)
    if kind == "shed" and weight[flat].sum() > 0.16 * total:
        return "complex"
    return kind


def _cut(poly, plane):
    """Keep the nonpositive half-plane of a polygon."""
    norm = np.linalg.norm(plane[:2])
    if norm < 1e-10:
        return poly if plane[2] <= 1e-8 else Polygon()
    w, s, e, n = poly.bounds
    corners = affine(np.array([[w, s], [w, n], [e, s], [e, n]]))
    values = corners @ plane
    if values.max() <= 1e-8:
        return poly
    if values.min() >= -1e-8:
        return Polygon()
    normal = plane[:2] / norm
    along = np.array([-normal[1], normal[0]])
    centre = np.array([(w + e) / 2, (s + n) / 2])
    centre -= (centre @ normal + plane[2] / norm) * normal
    reach = 4 * max(e - w, n - s, 1)
    ends = np.array([centre - reach * along, centre + reach * along])
    return poly.intersection(Polygon([ends[0], ends[1], ends[1] - reach * normal, ends[0] - reach * normal]))


def envelope(poly, planes, lower=True):
    """An analytic min/max of planes, separated at their exact intersections."""
    sign = 1 if lower else -1
    patches = []
    for i, p in enumerate(planes):
        patch = poly
        for j, q in enumerate(planes):
            if i == j:
                continue
            if np.max(np.abs(p - q)) < 1e-9:
                if j < i:
                    break
                continue
            patch = _cut(patch, sign * (p - q))
            if patch.is_empty:
                break
        else:
            patches.extend((part, p, 1) for part in polygons(patch))
    return patches


def _tiered(poly, planes, xz, y, basis):
    flat = [(p, i) for p, i in planes if np.linalg.norm(p[:2]) < 0.10]
    if len(flat) < 2 or sum(len(i) for _, i in flat) < 0.58 * len(y):
        return None
    flat.sort(key=lambda entry: np.median(y[entry[1]]))
    bottom, low_indices = flat[0]
    if len(low_indices) < 0.18 * len(y):
        return None
    remaining = poly
    patches = []
    prediction = affine(xz) @ bottom
    for p, ids in reversed(flat[1:]):
        if np.median(y[ids]) - np.median(y[low_indices]) < 0.9:
            continue
        pts = xz[ids]
        packing = np.clip(0.72 * np.sqrt(poly.area / len(y)), 0.18, 0.8)
        rect = pts @ basis.T
        lo, hi = rect.min(axis=0) - packing, rect.max(axis=0) + packing
        corners = np.array([lo, [hi[0], lo[1]], hi, [lo[0], hi[1]]]) @ basis
        hull = MultiPoint(pts).convex_hull.buffer(packing, join_style=2)
        shape = Polygon(corners) if hull.area >= 0.73 * Polygon(corners).area else hull.simplify(packing)
        footprint = remaining.intersection(shape)
        if footprint.area < max(3, 0.025 * poly.area):
            continue
        covered = contains_xy(footprint, *xz.T)
        if np.count_nonzero(covered[low_indices]) > max(4, 0.12 * len(low_indices)):
            continue
        prediction[covered] = affine(xz[covered]) @ p
        patches.extend((part, p, 1) for part in polygons(footprint))
        remaining = remaining.difference(footprint)
    if patches:
        patches.extend((part, bottom, 1) for part in polygons(remaining))
        return Roof("tiered", patches, _rms(prediction - y), False)
    return None


def _tower(poly, xz, y, baseline, fallback_top):
    """Reconstruct a tall compact roof above a lower, broader footprint."""
    lo, hi = np.percentile(y, [12, 98])
    short = min(np.linalg.norm(v) for v in np.diff(
        np.asarray(poly.minimum_rotated_rectangle.exterior.coords), axis=0))
    if hi - lo < max(11., 0.48 * short):
        return None
    top = y > lo + 0.58 * (hi - lo)
    if top.sum() < 18 or (~top).sum() < 18:
        return None
    hull = MultiPoint(xz[top]).convex_hull
    margin = min(1., max(0.28, 0.55 * np.sqrt(poly.area / len(y))))
    hull = hull.buffer(margin, join_style=2).simplify(margin * 0.3, preserve_topology=True)
    if hull.area > 0.65 * hull.minimum_rotated_rectangle.area:
        hull = hull.minimum_rotated_rectangle
    upper = poly.intersection(hull)
    if not isinstance(upper, Polygon) or not 0.018 * poly.area < upper.area < 0.55 * poly.area:
        return None
    covered = contains_xy(upper, *xz.T)
    if np.median(y[covered]) - np.median(y[~covered]) < 7.:
        return None
    cap_cut = np.percentile(y[covered], 35)
    fit_upper = covered & (y >= cap_cut)
    upper_roof = fit(upper, xz[fit_upper], y[fit_upper], baseline=cap_cut - 4,
                     fallback_top=hi, allow_tower=False, allow_wings=False)
    # A gappy vertical scan may miss parts of the crown. Preserve its supported upper height.
    if max(np.max(affine(np.asarray(p.exterior.coords)) @ plane) for p, plane, _ in upper_roof.patches) < hi - 1.5:
        upper_roof = Roof("flat", [(upper, np.array([0., 0., hi]), 1)], upper_roof.rms, True)
    patches = list(upper_roof.patches)
    errors = [upper_roof.rms]
    for region in polygons(poly.difference(upper)):
        mask = contains_xy(region, *xz.T)
        if mask.any():
            region_top = np.percentile(y[mask], 85)
        else:
            region_top = fallback_top
        roof = fit(region, xz[mask], y[mask], baseline=baseline,
                   fallback_top=region_top, allow_tower=False, allow_wings=False)
        patches.extend(roof.patches)
        errors.append(roof.rms)
    if len(patches) <= len(upper_roof.patches):
        return None
    return Roof("tiered", patches, float(np.mean(errors)), upper_roof.fallback)


def _rect_templates(poly, basis):
    bounds = np.asarray(poly.exterior.coords) @ basis.T
    lo, hi = bounds.min(axis=0), bounds.max(axis=0)
    span = hi - lo
    # Four planes increasing from the perimeter to the centre, in long/short axis order.
    edges = [np.r_[v, c] for v, c in zip(
        [basis[0], -basis[0], basis[1], -basis[1]], [-lo[0], hi[0], -lo[1], hi[1]])]
    edges = np.array(edges)
    for side in (0, 2):
        pair = edges[side:side + 2] / max(span[side // 2] / 2, 0.1)
        yield "gable", pair
        yield "gambrel", np.vstack((1.55 * pair, 0.56 * pair + [0, 0, 0.44]))
        for p in pair:
            yield "shed", p[None] / 2
    for end_pitch in (1.0, 1.7):
        hip = edges / max(span.min() / 2, 0.1)
        hip[:2] *= end_pitch
        yield "hip", hip
        yield "mansard", np.vstack((1.75 * hip, 0.43 * hip + [0, 0, 0.57]))
    centre = (lo + hi) / 2
    theta = np.arange(8) * np.pi / 4
    radial = (np.array([np.cos(theta), np.sin(theta)]).T / (span / 2)) @ basis
    dome = [np.r_[slope * d, h - slope * (d @ (centre @ basis))]
            for slope, h in ((0.40, 1.035), (1.56, 1.57)) for d in radial]
    yield "dome", np.asarray(dome)


def _concave_hip(poly, basis, xy, y, tagged, roof_h):
    """Orthogonal setback roof. The rise is the L-infinity distance to the boundary."""
    if poly.convex_hull.area <= 1.03 * poly.area:
        return None
    pieces = []
    for ring in (poly.exterior, *poly.interiors):
        coords = np.asarray(ring.coords) @ basis.T
        for a, b in zip(coords, coords[1:]):
            k = np.argmax(np.abs(b - a))
            j = 1 - k
            if abs(b[j] - a[j]) > 0.04 * abs(b[k] - a[k]):
                return None
            p = (a[j] + b[j]) / 2
            lo, hi = sorted([a[k], b[k]])
            pieces.append(np.array([np.r_[basis[j], -p], np.r_[-basis[j], p],
                                    np.r_[basis[k], -hi], np.r_[-basis[k], lo]]))
    if len(pieces) > 12:
        return None
    height = np.minimum.reduce([(xy @ p.T).max(axis=1) for p in pieces])
    norm = max(float(height.max()), 0.2)
    shift, rise, error = _fit_profile(height / norm, y, roof_h if tagged == "hip" else None)
    if rise <= 0.30:
        return None
    return shift, rise / norm, error, pieces


def _concave_patches(poly, pieces, shift, slope):
    caps = [envelope(poly, segment, lower=False) for segment in pieces]
    result = caps[0]
    for cap in caps[1:]:
        next_patches = []
        for a, p, _ in result:
            for b, q, _ in cap:
                if not a.intersects(b):
                    continue
                joint = a.intersection(b)
                if np.allclose(p, q, atol=1e-8):
                    next_patches.extend((s, p, 1) for s in polygons(joint))
                    continue
                for component in polygons(joint):
                    next_patches.extend(envelope(component, [p, q]))
        result = next_patches
    # Dissolve artificial boundaries between pieces lying on the same plane.
    from shapely import union_all
    groups = {}
    for piece, p, _ in result:
        groups.setdefault(tuple(np.round(p, 8)), []).append(piece)
    return [(piece.simplify(1e-5, preserve_topology=True), slope * np.array(p) + [0, 0, shift], 1)
            for p, parts in groups.items() for piece in polygons(union_all(parts, grid_size=1e-6))]


def _fit_profile(profile, y, roof_h=None):
    design = np.column_stack((np.ones(len(y)), profile))
    keep = np.ones(len(y), bool)
    for _ in range(3):
        shift, rise = np.linalg.lstsq(design[keep], y[keep], rcond=None)[0]
        res = y - (shift + rise * profile)
        limit = max(0.25, 3.0 * np.median(np.abs(res)))
        keep = np.abs(res) <= limit
    if roof_h and abs(roof_h - rise) < max(0.5, 0.25 * roof_h):
        rise = roof_h
        shift = np.median(y - rise * profile)
    return shift, rise, _rms(y - (shift + rise * profile))


def _parapet(poly, xz, y, xy, flat):
    from shapely import distance, points
    edge_dist = distance(poly.boundary, points(xz))
    residual = y - xy @ flat
    raised = (residual >= 0.22) & (residual <= 1.55) & (edge_dist < 1.0)
    typical = (np.abs(residual) < 0.16) & (edge_dist > 1.0)
    if (raised.sum() < max(6, 0.07 * len(y)) or typical.sum() < len(y) * 0.35
            or MultiPoint(xz[raised]).convex_hull.area < 0.35 * poly.area):
        return None
    setback = poly.buffer(-np.clip(np.median(edge_dist[raised]) + 0.07, 0.22, 0.85), join_style=2)
    if setback.is_empty:
        return None
    top = flat + [0, 0, np.median(residual[raised])]
    return [(piece, top, 2) for piece in polygons(poly.difference(setback))] + [
        (piece, flat, 1) for piece in polygons(setback)]


def _coverage(outline, pieces, grid=None):
    """Pieces made into a coverage of `outline`: overlaps go to the larger piece, gaps to the neighbour
    sharing most border (the nearest when they only touch at a corner)."""
    from shapely import union_all
    taken, out = None, []
    for patch, plane, part in sorted(pieces, key=lambda e: -e[0].area):
        cell = patch.intersection(outline) if grid is None else patch.intersection(outline, grid_size=grid)
        if taken is not None and not cell.is_empty:
            cell = cell.difference(taken) if grid is None else cell.difference(taken, grid_size=grid)
        found = list(polygons(cell))
        if not found:
            continue
        out.extend((piece, plane, part) for piece in found)
        taken = union_all([taken, *found] if taken is not None else found, grid_size=grid)
    if not out:
        return []
    rest = outline.difference(taken) if grid is None else outline.difference(taken, grid_size=grid)
    for hole in polygons(rest):
        shared = [hole.boundary.intersection(p.boundary).length for p, _, _ in out]
        j = int(np.argmax(shared)) if max(shared) > 0 else int(np.argmin([hole.distance(p) for p, _, _ in out]))
        out.append((hole, out[j][1], out[j][2]))
    return out


def _merge_slivers(patches, min_area, simplify=0.05, outline=None):
    """Hand pieces smaller than min_area (or thinner than ~0.6 m) to the neighbour sharing most of their
    border (the nearest one when they only touch at a corner), dissolve pieces that share a plane, and
    repeat until stable. Slivers between plane intersections otherwise leave T-junctions and inverted
    triangles in the closed shell."""
    from shapely import union_all
    from shapely.geometry import MultiPolygon

    def dissolve(pieces):
        groups = {}
        for piece, plane, part in pieces:
            groups.setdefault((tuple(np.round(plane, 8)), part), []).append(piece)
        return [[cell, np.asarray(key[0]), key[1]]
                for key, group in groups.items()
                for cell in polygons(union_all([q for g in group for q in polygons(g)], grid_size=1e-6))]

    pieces = dissolve(patches)
    for _ in range(64):
        small = [i for i, (piece, _, _) in enumerate(pieces)
                 if len(pieces) > 1 and (piece.area < min_area or piece.area < 0.3 * piece.length)]
        if not small:
            break
        i = min(small, key=lambda k: pieces[k][0].area)
        piece = pieces[i][0]
        others = [j for j in range(len(pieces)) if j != i]
        shared = [piece.boundary.intersection(pieces[j][0].boundary).length for j in others]
        if max(shared) > 1e-6:
            target = others[int(np.argmax(shared))]
        else:
            target = others[int(np.argmin([piece.distance(pieces[j][0]) for j in others]))]
        merged = [q for q in polygons(union_all([pieces[target][0], piece], grid_size=1e-6))]
        pieces[target][0] = merged[0] if len(merged) == 1 else MultiPolygon(merged)
        del pieces[i]
        pieces = dissolve(pieces)
    if not simplify:
        return [(cell, plane, part) for cell, plane, part in pieces]
    # Seams are simplified as one coverage, so neighbouring pieces stay watertight; the outline is kept.
    import shapely
    try:
        outline = outline if outline is not None else union_all([cell for cell, _, _ in pieces])
        cells = shapely.coverage_simplify([cell for cell, _, _ in pieces], simplify)
        # Clip back to the exact footprint: seams meet it only where they cross it, so split nodes left
        # along the outline (each one a wall subdivision) are gone. Pin-holes are filled; overlaps and
        # slivers of outline are resolved as one coverage.
        out = []
        for (_, plane, part), simple in zip(pieces, cells):
            for cell in polygons(simple):
                cell = Polygon(cell.exterior, [r for r in cell.interiors if Polygon(r).area >= min_area])
                out.extend((c, plane, part) for c in polygons(cell.intersection(outline)))
        clean = _coverage(outline, out)
        return clean if clean else [(cell, plane, part) for cell, plane, part in pieces]
    except (shapely.GEOSException, ValueError):
        return [(cell, plane, part) for cell, plane, part in pieces]


def sanitize(poly, patches, min_area=0.3):
    """-> (footprint, patches) on a 1 cm grid, or None. A clean coverage of the footprint: patches clipped and snapped to 1 cm, overlaps given to the larger
    patch, gaps and slivers handed to the neighbour sharing most border, same-plane pieces dissolved.
    Snapping can collapse a sliver to a line, so only polygonal parts are ever carried forward."""
    from shapely import GEOSException, set_precision, union_all
    from shapely.geometry import MultiPolygon

    def area_only(geom):
        return MultiPolygon(list(polygons(geom))) if not isinstance(geom, Polygon) else geom

    try:
        poly = area_only(set_precision(poly, 0.01))
        taken, pieces = None, []
        for patch, plane, part in sorted(patches, key=lambda e: -e[0].area):
            cell = area_only(area_only(set_precision(patch, 0.01)).intersection(poly))
            if taken is not None and not cell.is_empty:
                cell = area_only(cell.difference(taken, grid_size=0.01))
            found = list(polygons(cell))
            if not found:
                continue
            pieces.extend((piece, plane, part) for piece in found)
            taken = cell if taken is None else area_only(union_all([taken, cell], grid_size=0.01))
        if not pieces:
            return None
        for hole in polygons(poly.difference(taken, grid_size=0.01)):
            shared = [hole.boundary.intersection(p.boundary).length for p, _, _ in pieces]
            j = int(np.argmax(shared)) if max(shared) > 0 else int(np.argmin([hole.distance(p) for p, _, _ in pieces]))
            pieces.append((hole, pieces[j][1], pieces[j][2]))
        return poly, _merge_slivers(pieces, min_area, simplify=0)
    except (GEOSException, ValueError):
        return None


def _complex(poly, xz, y, planes):
    """Partition by the intersections of neighbouring planes, choosing the plane with local return support."""
    if len(planes) < 2:
        return None
    w, s, e, n = poly.bounds
    extent = max(e - w, n - s)
    # Planes only meet where their returns do: skip the lines of facets on opposite wings.
    reach = []
    for p, ids in planes:
        pts = xz[ids]
        hull = MultiPoint(pts[:: max(1, len(pts) // 400)]).convex_hull.buffer(1.2)
        reach.append(hull)
    patches = [poly]
    for (i, (p, _)), (j, (q, _)) in combinations(enumerate(planes), 2):
        if not reach[i].intersects(reach[j]):
            continue
        delta = p - q
        norm = np.linalg.norm(delta[:2])
        if norm < 0.08:
            continue
        centre = np.array([(w + e) / 2, (s + n) / 2])
        normal = delta[:2] / norm
        centre -= (centre @ normal + delta[2] / norm) * normal
        along = np.array([-normal[1], normal[0]]) * extent * 4
        line = LineString([centre - along, centre + along])
        overlap = reach[i].intersection(reach[j])
        if overlap.area < 0.5 or not line.intersects(overlap.buffer(0.5)):
            continue
        patches = [piece for patch in patches for piece in polygons(split(patch, line))]
        if len(patches) > 320:
            return None
    xy = affine(xz)
    heights = xy @ np.array([p for p, _ in planes]).T
    errors = np.abs(y[:, None] - heights)
    prediction = y.copy()
    chosen = []
    for patch in patches:
        inside = contains_xy(patch, *xz.T)
        point = patch.representative_point()
        near = np.sum((xz - [point.x, point.y]) ** 2, axis=1)
        support = inside if inside.sum() >= 5 else np.argsort(near)[:8]
        j = np.argmin(np.minimum(errors[support], 3).mean(axis=0))
        chosen.append((patch, planes[j][0], 1))
    cleaned = _merge_slivers(chosen, max(1.5, 0.01 * poly.area), simplify=0.15, outline=poly)
    for patch, plane, _ in cleaned:
        inside = contains_xy(patch, *xz.T)
        prediction[inside] = xy[inside] @ plane
    return Roof("complex", cleaned, _rms(prediction - y), False)


def _label_partition(poly, xz, y, planes):
    """Partition a large roof by a smoothed raster of each return's best plane.

    Pairwise plane intersections shatter courtyard and multi-wing footprints whose wings share slopes;
    a label map keeps parallel wings apart because their returns sit in different places."""
    if len(planes) < 2:
        return None
    import shapely
    cell = 1.0 if poly.area < 2500 else 1.5 if poly.area < 12000 else 2.0
    w, s, e, n = poly.bounds
    nx, nz = int(np.ceil((e - w) / cell)) + 1, int(np.ceil((n - s) / cell)) + 1
    xy = affine(xz)
    stack = np.array([p for p, _ in planes])
    errors = np.abs(y[:, None] - xy @ stack.T)
    best = np.argmin(errors, axis=1)
    good = errors[np.arange(len(y)), best] < 0.45
    ix = np.clip(((xz[:, 0] - w) / cell).astype(int), 0, nx - 1)
    iz = np.clip(((xz[:, 1] - s) / cell).astype(int), 0, nz - 1)
    k = len(planes)
    votes = np.zeros((nz, nx, k))
    np.add.at(votes, (iz[good], ix[good], best[good]), 1.)
    for _ in range(2):
        padded = np.pad(votes, ((1, 1), (1, 1), (0, 0)))
        votes = sum(padded[dz:dz + nz, dx:dx + nx] for dz in range(3) for dx in range(3)) + votes
    labels = np.where(votes.sum(axis=2) > 0, np.argmax(votes, axis=2), -1)
    for _ in range(max(nx, nz)):
        empty = labels < 0
        if not empty.any():
            break
        padded = np.pad(labels, 1, constant_values=-1)
        for dz, dx in ((0, 1), (2, 1), (1, 0), (1, 2)):
            shifted = padded[dz:dz + nz, dx:dx + nx]
            take = empty & (shifted >= 0)
            labels[take] = shifted[take]
            empty &= ~take
    if (labels < 0).any():
        return None
    gz, gx = np.mgrid[0:nz, 0:nx]
    chosen = []
    for j in np.unique(labels):
        mask = labels == j
        boxes = shapely.box(w + gx[mask] * cell, s + gz[mask] * cell,
                            w + (gx[mask] + 1) * cell, s + (gz[mask] + 1) * cell)
        region = shapely.union_all(boxes, grid_size=1e-3).intersection(poly)
        for piece in polygons(region):
            chosen.append((piece, planes[j][0], 1))
    if len(chosen) < 2:
        return None
    try:
        cleaned = _merge_slivers(chosen, max(2.0, 0.006 * poly.area), simplify=1.2 * cell, outline=poly)
    except Exception:
        return None
    if not cleaned:
        return None
    prediction = y.copy()
    for patch, plane, _ in cleaned:
        inside = contains_xy(patch, *xz.T)
        prediction[inside] = xy[inside] @ plane
    return Roof("complex", cleaned, _rms(prediction - y), False)


def _tiles(poly, xz, y, baseline, fallback_top, tagged, size=40.):
    """Very large footprints (the Main Quad's ring of buildings) carry more facets than one segmentation
    resolves: fit footprint-aligned tiles independently and keep their patches side by side."""
    import shapely
    basis = axes(poly)
    coords = shapely.get_coordinates(poly.boundary)
    local = coords @ basis.T
    lo, hi = local.min(axis=0), local.max(axis=0)
    n = np.maximum(1, np.round((hi - lo) / size)).astype(int)
    step = (hi - lo) / n
    patches, kinds, squares, count = [], {}, 0., 0
    for i in range(n[0]):
        for j in range(n[1]):
            a, b = lo + step * [i, j], lo + step * [i + 1, j + 1]
            corners = np.array([[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]]) @ basis
            for region in polygons(poly.intersection(Polygon(corners))):
                if region.area < 4:
                    continue
                own = contains_xy(region, *xz.T)
                if own.sum() < 12:
                    default = fallback_top if not len(y) else float(np.percentile(y, 50))
                    patches.append((region, np.array([0., 0., default]), 1))
                    kinds["flat"] = kinds.get("flat", 0.) + region.area
                    continue
                local_roof = fit(region, xz[own], y[own], baseline=baseline, fallback_top=fallback_top,
                                 tagged=tagged, allow_wings=False, allow_tower=False)
                patches.extend(local_roof.patches)
                kinds[local_roof.kind] = kinds.get(local_roof.kind, 0.) + region.area
                squares += local_roof.rms ** 2 * own.sum()
                count += own.sum()
    if count < 0.8 * len(y) or len(patches) < 2:
        return None
    kind = max(kinds, key=kinds.get)
    return Roof(kind if kinds[kind] >= 0.68 * poly.area else "complex", patches,
                float(np.sqrt(squares / count)), False)


def _wings(poly, xz, y, baseline, fallback_top, tagged):
    """Resolve large concave footprints into a few roof wings with independent fits."""
    if poly.area < 480 or poly.area / poly.minimum_rotated_rectangle.area > 0.76:
        return None

    def rectangularity(shape):
        return shape.area / shape.minimum_rotated_rectangle.area

    def partition(shape, depth):
        score = rectangularity(shape) + 0.045
        if depth == 0 or shape.area < 220 or score >= 0.88:
            return [shape]
        rings = (shape.exterior, *shape.interiors)
        coords = np.concatenate([np.asarray(ring.coords) for ring in rings])
        axes_xz = axes(shape)
        bounds = coords @ axes_xz.T
        radius = np.ptp(bounds, axis=0).max() * 3.
        centre = bounds.mean(axis=0)
        best = None
        for k in range(2):
            lo, hi = bounds[:, k].min(), bounds[:, k].max()
            candidates = np.unique(np.round(bounds[:, k], 1))
            candidates = candidates[(lo + 3 < candidates) & (candidates < hi - 3)]
            if len(candidates) > 16:
                candidates = candidates[np.linspace(0, len(candidates) - 1, 16).astype(int)]
            for offset in candidates:
                coord = centre.copy()
                coord[k] = offset
                a, b = coord @ axes_xz + np.array([-radius, radius])[:, None] * axes_xz[1 - k]
                parts = list(polygons(split(shape, LineString([a, b]))))
                if not 2 <= len(parts) <= 4 or min(p.area for p in parts) < max(28., 0.035 * shape.area):
                    continue
                gain = sum(p.area * rectangularity(p) for p in parts) / shape.area - 0.02 * (len(parts) - 1)
                if gain > score:
                    score, best = gain, parts
        if best is None:
            return [shape]
        return [piece for part in best for piece in partition(part, depth - 1)]

    regions = partition(poly, 2)
    if not 2 <= len(regions) <= 10:
        return None
    patches = []
    kinds = {}
    squares = 0.
    count = 0
    for region in regions:
        own = contains_xy(region, *xz.T)
        rg = region.representative_point()
        default = fallback_top
        if own.sum() < 5:
            dist = np.sum((xz - [rg.x, rg.y]) ** 2, axis=1)
            default = float(np.median(y[np.argsort(dist)[:8]]))
        local = fit(region, xz[own], y[own], baseline=baseline, fallback_top=default,
                    tagged=tagged, allow_wings=False, allow_tower=False)
        patches.extend(local.patches)
        kinds[local.kind] = kinds.get(local.kind, 0.) + region.area
        squares += local.rms ** 2 * own.sum()
        count += own.sum()
    if count < 0.8 * len(y):
        return None
    kind = max(kinds, key=kinds.get)
    return Roof(kind if kinds[kind] >= 0.68 * poly.area else "complex", patches,
                float(np.sqrt(squares / count)), False)


def fit(poly, xz, y, *, baseline, fallback_top, tagged=None, roof_h=None, total_h=None, allow_tower=True, allow_wings=True):
    """Compare segmented planes, supported height tiers and footprint-aligned templates."""
    basis = axes(poly)
    xy = affine(xz)
    if len(y) < 9:
        top = float(np.percentile(y, 80)) if len(y) >= 3 else fallback_top
        if total_h is not None and (len(y) < 3 or abs(total_h - top) < 1.25):
            top = total_h
        top = max(baseline + 0.25, top)
        if tagged and roof_h and roof_h < top - baseline:
            options = [p for k, p in _rect_templates(poly, basis) if k == tagged]
            if options:
                return Roof(tagged, envelope(poly, roof_h * options[0] + [0, 0, top - roof_h]), 3.0, True)
        return Roof("flat", [(poly, np.array([0, 0, top]), 1)], 3.0, True)

    # Bound fitting cost on unusually dense footprints while sampling all scan lines.
    # Large footprints keep ~3 returns/m² (up to 6000) so each wing's facets stay resolvable.
    cap = int(np.clip(3 * poly.area, 2400, 6000))
    xz_all, y_all = xz, y
    if len(y) > cap:
        ids = np.random.default_rng(43).choice(len(y), cap, replace=False)
        xz, y, xy = xz[ids], y[ids], xy[ids]

    planes = segment(xz, y, max_planes=12 if poly.area < 800 else 20)
    candidates = []
    median = float(np.median(y))
    if total_h is not None and abs(total_h - median) < 0.40 and np.ptp(y) < 0.85:
        median = total_h
    flat = np.array([0., 0., median])
    if planes and np.linalg.norm(planes[0][0][:2]) < 0.095 and len(planes[0][1]) > 0.48 * len(y):
        flat = np.array([0., 0., np.median(y[planes[0][1]])])
    flat_error = _rms(y - xy @ flat)
    best = Roof("flat", [(poly, flat, 1)], flat_error, False)
    # Most returns on clearly pitched planes: a flat roof is the wrong form even when the rise is small
    # and its height error looks modest.
    pitched_share = sum(len(ids) for p, ids in planes if np.linalg.norm(p[:2]) >= 0.12) / max(len(y), 1)
    flat_penalty = 0.15 if pitched_share > 0.45 else 0.
    score = flat_error + flat_penalty + (0.04 if tagged and tagged != "flat" else 0)
    candidates.append((score, "flat", flat_error, lambda: [(poly, flat, 1)]))
    parapet = _parapet(poly, xz, y, xy, flat)
    if parapet:
        best = Roof("flat", parapet, flat_error * 0.65, False)
        score = best.rms + flat_penalty
        candidates.append((score, "flat", best.rms, lambda: parapet))
    tier = _tiered(poly, planes, xz, y, basis)
    if tier:
        candidates.append((tier.rms + 0.13, "tiered", tier.rms, lambda: tier.patches))
        if tier.rms + 0.13 < score:
            best, score = tier, tier.rms + 0.13

    if allow_tower and len(y) >= 65:
        tower = _tower(poly, xz, y, baseline, fallback_top)
        if tower is not None:
            candidates.append((score + 0.01, best.kind, best.rms, lambda picked=best: picked.patches))
            best, score = tower, tower.rms - 0.25

    def consider(kind, error, cost, patches):
        nonlocal best, score
        merit = error + cost - (0.09 if kind == tagged else 0)
        candidates.append((merit, kind, error, patches))
        if merit < score:
            p = patches()
            if p:
                best = Roof(kind, p, error, False)
                score = merit

    corners = affine(np.asarray(poly.exterior.coords))
    if planes:
        substantial = [p for p, ids in planes if len(ids) > 0.10 * len(y)
                       and np.linalg.norm(p[:2]) >= 0.085]
        kind = classify_slopes([p[:2] for p in substantial])
        if kind in ("shed", "gable", "hip", "gambrel", "mansard"):
            p = np.array(substantial)
            est = (xy @ p.T).min(axis=1)
            if (corners @ p.T).min() >= baseline - 0.2:
                consider(kind, _rms(est - y), 0.12, lambda: envelope(poly, p))
        # More than one roof wing can be supported by intersecting local planes. A wing's plane may run
        # below the eaves at the far corners of an L or a T, so planes are judged where the data put them.
        pitched = [p for p, ids in planes if np.linalg.norm(p[:2]) >= 0.085 and len(ids) > 0.04 * len(y)]
        if best.kind != "tiered" and (score > 0.18 or kind == "complex") and pitched:
            usable = [(p, ids) for p, ids in planes[:8 if poly.area < 800 else 14]
                      if (corners @ p).max() < y.max() + 12]
            candidate = _complex(poly, xz, y, usable)
            if candidate:
                consider("complex", candidate.rms, 0.05 + 0.008 * len(usable), lambda: candidate.patches)
        if poly.area >= 600 and len(y) >= 400 and score > 0.30:
            labelled = _label_partition(poly, xz, y, planes[:16])
            if labelled:
                consider("complex", labelled.rms, 0.08 + 0.008 * min(len(labelled.patches), 30),
                         lambda: labelled.patches)

    for kind, p in _rect_templates(poly, basis):
        profile = (xy @ p.T).min(axis=1)
        shift, rise, error = _fit_profile(profile, y, roof_h if tagged == kind else None)
        if rise < (0.25 if kind == tagged else 0.38) or shift < baseline - 0.1:
            continue
        cost = {"shed": 0.11, "gable": 0.11, "hip": 0.13, "gambrel": 0.21,
                "mansard": 0.22, "dome": 0.25}[kind]
        consider(kind, error, cost, lambda p=p, rise=rise, shift=shift: envelope(poly, p * rise + [0, 0, shift]))

    hip = _concave_hip(poly, basis, xy, y, tagged, roof_h)
    if hip:
        h, slope, error, pieces = hip
        consider("hip", error, 0.17, lambda: _concave_patches(poly, pieces, h, slope))
    if allow_wings and len(y) >= 60 and score > 0.40:
        wing_roof = _wings(poly, xz, y, baseline, fallback_top, tagged)
        if wing_roof:
            consider(wing_roof.kind, wing_roof.rms, 0.23, lambda: wing_roof.patches)
    if allow_wings and poly.area >= 8000 and len(y) >= 2000 and score > 0.45:
        tiled = _tiles(poly, xz_all, y_all, baseline, fallback_top, tagged)
        if tiled:
            consider(tiled.kind, tiled.rms, 0.20, lambda: tiled.patches)

    if total_h is not None:
        ridge = max(np.max(affine(np.asarray(p.exterior.coords)) @ plane) for p, plane, _ in best.patches)
        delta = total_h - ridge
        if abs(delta) < 0.45 and best.rms < 0.75:
            best.patches = [(p, plane + [0., 0., delta], part) for p, plane, part in best.patches]
    best.fallback = best.rms > 0.85 or len(y) < 24
    best.alternatives = [(kind, error, patches) for merit, kind, error, patches in sorted(candidates, key=lambda c: c[0])
                         if merit != score]
    return best
