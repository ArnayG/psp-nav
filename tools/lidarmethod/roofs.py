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


def segment(xz, y):
    """Deterministic RANSAC with a full-support refit and near-coplanar merge."""
    rng = np.random.default_rng(21)
    xy = affine(xz)
    keep = np.arange(len(y))
    planes = []
    minimum = max(8, int(0.065 * len(y)))
    for _ in range(7):
        if len(keep) < minimum:
            break
        sample = keep if len(keep) <= 1200 else rng.choice(keep, 1200, replace=False)
        picks = rng.choice(sample, size=(110, 3))
        fits = xy[picks]
        stable = np.abs(np.linalg.det(fits)) > 0.3
        if not np.any(stable):
            break
        trials = np.linalg.solve(fits[stable], y[picks[stable], None])[..., 0]
        trials = np.vstack(([0, 0, np.median(y[sample])], trials))
        valid = np.linalg.norm(trials[:, :2], axis=1) <= 1.6
        trials = trials[valid]
        residual = np.abs(xy[sample] @ trials.T - y[sample, None])
        inliers = residual < 0.19
        score = inliers.sum(axis=0) - (np.minimum(residual, 0.19) / 0.19).mean(axis=0)
        p = trials[np.argmax(score)]
        ids = keep[np.abs(xy[keep] @ p - y[keep]) < 0.22]
        if len(ids) < minimum:
            break
        p = np.linalg.lstsq(xy[ids], y[ids], rcond=None)[0]
        for j, (q, members) in enumerate(planes):
            if np.linalg.norm(p[:2] - q[:2]) < 0.07 and np.max(np.abs(xy[ids] @ (p - q))) < 0.45:
                ids = np.concatenate((members, ids))
                planes[j] = (np.linalg.lstsq(xy[ids], y[ids], rcond=None)[0], ids)
                break
        else:
            planes.append((p, ids))
        keep = keep[np.abs(xy[keep] @ p - y[keep]) >= 0.22]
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


def _complex(poly, xz, y, planes):
    """Partition by plane intersections, choosing the plane with local return support."""
    if len(planes) < 3:
        return None
    w, s, e, n = poly.bounds
    extent = max(e - w, n - s)
    patches = [poly]
    for (p, _), (q, _) in combinations(planes, 2):
        delta = p - q
        norm = np.linalg.norm(delta[:2])
        if norm < 0.08:
            continue
        centre = np.array([(w + e) / 2, (s + n) / 2])
        normal = delta[:2] / norm
        centre -= (centre @ normal + delta[2] / norm) * normal
        along = np.array([-normal[1], normal[0]]) * extent * 4
        line = LineString([centre - along, centre + along])
        patches = [piece for patch in patches for piece in polygons(split(patch, line))]
        if len(patches) > 65:
            return None
    xy = affine(xz)
    heights = xy @ np.array([p for p, _ in planes]).T
    errors = np.abs(y[:, None] - heights)
    prediction = y.copy()
    groups = {}
    for patch in patches:
        inside = contains_xy(patch, *xz.T)
        point = patch.representative_point()
        near = np.sum((xz - [point.x, point.y]) ** 2, axis=1)
        support = inside if inside.sum() >= 5 else np.argsort(near)[:8]
        j = np.argmin(np.minimum(errors[support], 3).mean(axis=0))
        prediction[inside] = heights[inside, j]
        groups.setdefault(j, []).append(patch)
    from shapely import union_all
    return Roof("complex", [(piece, planes[j][0], 1) for j, group in groups.items()
                            for piece in polygons(union_all(group, grid_size=1e-6))],
                _rms(prediction - y), False)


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
    if len(y) > 2400:
        ids = np.random.default_rng(43).choice(len(y), 2400, replace=False)
        xz, y, xy = xz[ids], y[ids], xy[ids]

    planes = segment(xz, y)
    candidates = []
    median = float(np.median(y))
    if total_h is not None and abs(total_h - median) < 0.40 and np.ptp(y) < 0.85:
        median = total_h
    flat = np.array([0., 0., median])
    if planes and np.linalg.norm(planes[0][0][:2]) < 0.095 and len(planes[0][1]) > 0.48 * len(y):
        flat = np.array([0., 0., np.median(y[planes[0][1]])])
    flat_error = _rms(y - xy @ flat)
    best = Roof("flat", [(poly, flat, 1)], flat_error, False)
    score = flat_error + (0.04 if tagged and tagged != "flat" else 0)
    candidates.append((score, "flat", flat_error, lambda: [(poly, flat, 1)]))
    parapet = _parapet(poly, xz, y, xy, flat)
    if parapet:
        best = Roof("flat", parapet, flat_error * 0.65, False)
        score = best.rms
        candidates.append((score, "flat", score, lambda: parapet))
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
        # More than one roof wing can be supported by intersecting local planes.
        if best.kind != "tiered" and (score > 0.38 or kind == "complex"):
            usable = [(p, ids) for p, ids in planes[:6]
                      if (corners @ p).min() > baseline - 0.5 and (corners @ p).max() < y.max() + 12]
            candidate = _complex(poly, xz, y, usable)
            if candidate:
                consider("complex", candidate.rms, 0.34, lambda: candidate.patches)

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

    if total_h is not None:
        ridge = max(np.max(affine(np.asarray(p.exterior.coords)) @ plane) for p, plane, _ in best.patches)
        delta = total_h - ridge
        if abs(delta) < 0.45 and best.rms < 0.75:
            best.patches = [(p, plane + [0., 0., delta], part) for p, plane, part in best.patches]
    best.fallback = best.rms > 0.85 or len(y) < 24
    best.alternatives = [(kind, error, patches) for merit, kind, error, patches in sorted(candidates, key=lambda c: c[0])
                         if merit != score]
    return best
