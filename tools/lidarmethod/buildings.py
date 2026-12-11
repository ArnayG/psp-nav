"""Build closed, outward-oriented building shells with independent metric UV charts."""

import json
import multiprocessing
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely
from downloads import atomic_path, cache_lock
from shapely.geometry import LineString, Polygon, box
from shapely.ops import polygonize
from zone_common import Proj, earcut_polygon
from zone_style import building_height, parse_len

from .points import TILE_M, PointTiles
from .roofs import Roof, SHAPES, _merge_slivers, axes, fit, label_roof, polygons, sanitize

VERSION = 1
WALL_RGB = [187, 181, 170]
ROOF_RGB = [155, 132, 119]
GRID = 0.0001


def triangle_budget(area, hero=False):
    if hero:
        return int(np.clip(area / 3.5, 1500, 5000))
    return 60 if area < 100 else 150 if area < 300 else 400 if area < 1000 else 800 if area < 4000 else 1500


def _ring_edges(poly):
    for ring in (poly.exterior, *poly.interiors):
        yield from zip(ring.coords, list(ring.coords)[1:])


def _triangulate(poly):
    """Retain collinear boundary nodes even if the earcut ear filter skips them."""
    triangles = earcut_polygon(poly)
    if not len(triangles):
        return triangles
    points = np.unique(np.asarray([a for a, _ in _ring_edges(poly)]), axis=0)
    missing = sorted(set(map(tuple, points)) - set(map(tuple, triangles.reshape(-1, 2))))
    if not missing:
        return triangles
    kept = []
    for triangle in triangles:
        parts = [triangle]
        for point in missing:
            p = np.asarray(point)
            for i, tri in enumerate(parts):
                found = False
                for j in range(3):
                    a, b, c = tri[j], tri[(j + 1) % 3], tri[(j + 2) % 3]
                    delta = b - a
                    length = np.linalg.norm(delta)
                    if length < 1e-10:
                        continue
                    u = (p - a) @ delta / length ** 2
                    normal = np.array([-delta[1], delta[0]])
                    if 1e-7 < u < 1 - 1e-7 and abs((p - a) @ normal) < 1e-8 * length:
                        parts[i] = np.array([a, p, c])
                        parts.append(np.array([p, b, c]))
                        found = True
                        break
                if found:
                    break
        kept.extend(parts)
    return np.asarray(kept)


def _cells(poly, patches):
    # Snap all plane boundaries together and node the seams before making any triangles.
    source = [(p, plane, part) for region, plane, part in patches
              for p in polygons(shapely.set_precision(region, GRID))]
    lines = shapely.union_all([p.boundary for p, _, _ in source] + [poly.boundary], grid_size=GRID)
    result = []
    for cell in polygonize(shapely.get_parts(lines)):
        point = cell.representative_point()
        if not poly.covers(point):
            continue
        patch, plane, part = min(source, key=lambda s: s[0].distance(point))
        result.append((shapely.geometry.polygon.orient(cell, sign=1), plane, part))
    return result


def _height(plane, point):
    return float(plane[:2] @ point + plane[2])


def _orient_slivers(triangles, eps=1e-4):
    """Zero-area ears (three collinear ring points, e.g. a crossing inserted on a seam) have no normal to
    orient by. Give each the winding that closes the edges around it. -> mask of triangles to reverse."""
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    longest = np.max([np.sum((triangles[:, i] - triangles[:, (i + 1) % 3]) ** 2, axis=1) for i in range(3)], axis=0)
    sliver = np.linalg.norm(normals, axis=1) < eps * np.maximum(longest, 1e-6)
    flip = np.zeros(len(triangles), bool)
    if not sliver.any():
        return flip
    points = np.rint(triangles.reshape(-1, 3) / GRID).astype(np.int64)
    _, indexes = np.unique(points, return_inverse=True, axis=0)
    f = indexes.reshape(-1, 3)
    balance = defaultdict(int)
    for a, b in np.column_stack((f[~sliver].ravel(), f[~sliver][:, [1, 2, 0]].ravel())):
        balance[(min(a, b), max(a, b))] += 1 if a < b else -1
    for i in np.flatnonzero(sliver):
        best = None
        for reverse, ring in ((False, f[i]), (True, f[i][::-1])):
            change = {}
            for a, b in zip(ring, np.roll(ring, -1)):
                key = (min(a, b), max(a, b))
                change[key] = change.get(key, 0) + (1 if a < b else -1)
            cost = sum(abs(balance[k] + d) - abs(balance[k]) for k, d in change.items())
            if best is None or cost < best[0]:
                best = (cost, reverse, change)
        flip[i] = best[1]
        for k, d in best[2].items():
            balance[k] += d
    return flip


def _welded_closed(triangles):
    points = np.rint(triangles.reshape(-1, 3) / GRID).astype(np.int64)
    _, indexes = np.unique(points, return_inverse=True, axis=0)
    f = indexes.reshape(-1, 3)
    edges = np.column_stack((f.ravel(), f[:, [1, 2, 0]].ravel()))
    undirected = np.sort(edges, axis=1)
    unique, reverse, count = np.unique(undirected, return_counts=True, return_inverse=True, axis=0)
    signs = np.where(edges[:, 0] < edges[:, 1], 1, -1)
    # Closed: every edge is used an even number of times with balanced directions. Four uses happen where
    # two step walls cross at one corner (cells alternating high and low around it); the shell stays closed.
    return (not np.any(unique[:, 0] == unique[:, 1]) and np.all(count % 2 == 0)
            and not np.any(np.bincount(reverse, weights=signs)))


def _wall(a, b, lower, upper, levels, base):
    """Wall strip in an edge chart, with matching vertices at all vertical junctions."""
    a, b = np.array(a), np.array(b)
    width = np.linalg.norm(b - a)
    lo0, lo1 = lower
    hi0, hi1 = upper
    left = [(0, h) for h in levels[0] if lo0 + 0.5 * GRID < h < hi0 - 0.5 * GRID]
    right = [(width, h) for h in levels[1] if lo1 + 0.5 * GRID < h < hi1 - 0.5 * GRID]
    coords = [(0, lo0), (width, lo1), *right, (width, hi1), (0, hi0), *reversed(left)]
    coords = list(dict.fromkeys(coords))
    if len(coords) < 3:
        return np.empty((0, 3, 3)), np.empty((0, 3, 2))
    uv = _triangulate(Polygon(coords))
    xz = a + uv[..., :1] / width * (b - a)
    triangles = np.stack((xz[..., 0], uv[..., 1], xz[..., 1]), axis=-1)
    uv[..., 1] -= base
    # Interior is left of the directed exterior or tier edge in the xz plane.
    orient_out = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normal = [b[1] - a[1], 0, a[0] - b[0]]
    flip = orient_out @ normal < 0
    triangles[flip] = triangles[flip, ::-1]
    uv[flip] = uv[flip, ::-1]
    return triangles, uv


def _roof_chart(tri, plane, basis, origin):
    slope = plane[:2]
    magnitude = np.linalg.norm(slope)
    if magnitude < 0.015:
        u, v = basis
        grade = 1
    else:
        v = slope / magnitude
        u = np.array([v[1], -v[0]])
        if u @ basis[0] < -1e-8:
            u = -u
        grade = np.hypot(1, magnitude)
    offset = tri[..., (0, 2)] - origin
    return np.stack((offset @ u, offset @ v * grade), axis=-1)


def _shell(poly, patches, ground, bottom):
    """Closed shell for a roof partition; a partition with overlaps, gaps or slivers is retried as a clean
    1 cm coverage (roofs.sanitize)."""
    result = _mesh_exact(poly, patches, ground, bottom)
    if result is None and len(patches) > 1:
        clean = sanitize(poly, patches)
        if clean is not None and isinstance(clean[0], Polygon):
            result = _mesh_exact(*clean, ground, bottom)
    return result


def _mesh_exact(poly, patches, ground, bottom):
    cells = _cells(poly, patches)
    basis = axes(poly)
    origin = np.asarray(poly.exterior.coords).mean(axis=0)
    edges, heights = defaultdict(list), defaultdict(set)
    roof_min = bottom + 0.18
    def _height(plane, point):
        # A facet extended to the footprint edge may dip under the eaves: it is held at the lowest roof
        # height (the shell stays closed; the facet folds flat there).
        return max(float(plane[:2] @ point + plane[2]), roof_min)

    for cell, plane, part in cells:
        for a, b in _ring_edges(cell):
            # ...but only a little: a facet far below the eaves is a wrong partition, not a fold.
            if min(float(plane[:2] @ q + plane[2]) for q in (a, b)) < roof_min - 1.2:
                return None
            ya, yb = (_height(plane, p) for p in (a, b))
            for p, y in ((a, ya), (b, yb)):
                heights[p].update((round(y / GRID) * GRID, bottom))
            edges[tuple(sorted((a, b)))].append((a, b, plane, part))

    def snapped(point, y):
        return min(heights[point], key=lambda h: (abs(h - y), h))

    for point, samples in heights.items():
        merged = []
        for y in sorted(samples):
            if not merged or y - merged[-1] > 0.002:
                merged.append(y)
        heights[point] = merged

    # Split edges where two roofs cross, including the crossing in both roof rings.
    crossings = {}
    for edge, owners in edges.items():
        if len(owners) != 2:
            continue
        a, b = edge
        p, q = (owner[2] for owner in owners)
        da, db = (float((p - q)[:2] @ point + (p - q)[2]) for point in (a, b))
        if da * db < -0.002 ** 2 and min(abs(da), abs(db)) > 0.002:
            c = tuple(np.array(a) + da / (da - db) * (np.array(b) - a))
            heights[c] = [bottom, round(_height(p, c) / GRID) * GRID]
            crossings[edge] = c

    chunks, uv_parts, labels = [], [], []
    eaves = []

    def emit(tri, uv, part):
        if len(tri):
            chunks.append(tri)
            uv_parts.append(uv)
            labels.append(np.full(len(tri), part, dtype=np.uint8))

    def with_crossings(ring):
        points = []
        for a, b in zip(ring.coords, list(ring.coords)[1:]):
            points.append(a)
            middle = crossings.get(tuple(sorted((a, b))))
            if middle is not None:
                points.append(middle)
        return points

    for cell, plane, part in cells:
        if crossings:
            cell = Polygon(with_crossings(cell.exterior), [with_crossings(ring) for ring in cell.interiors])
        tri_xz = _triangulate(cell)
        y = np.array([snapped(tuple(point), _height(plane, point)) for point in tri_xz.reshape(-1, 2)])
        y = y.reshape(tri_xz.shape[:2])
        tri = np.stack((tri_xz[..., 0], y, tri_xz[..., 1]), axis=-1)
        flip = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 1] < 0
        tri[flip] = tri[flip, ::-1]
        emit(tri, _roof_chart(tri, plane, basis, origin), part)

    outer_edges = []
    for edge, owners in edges.items():
        a, b, plane, part = owners[0]
        if len(owners) == 1:
            outer_edges.append(LineString([a, b]))
            upper = tuple(snapped(point, _height(plane, point)) for point in (a, b))
            eaves.append((sum(upper) * 0.5, np.linalg.norm(np.subtract(b, a))))
            tri, uv = _wall(a, b, (bottom, bottom), upper,
                            (sorted(heights[a]), sorted(heights[b])), ground)
            emit(tri, uv, 0)
        elif len(owners) == 2:
            _, _, other, other_part = owners[1]
            spans = [(a, b)] if edge not in crossings else [(a, crossings[edge]), (crossings[edge], b)]
            for c, d in spans:
                high = tuple(snapped(point, _height(plane, point)) for point in (c, d))
                low = tuple(snapped(point, _height(other, point)) for point in (c, d))
                if high == low:
                    continue
                if sum(high) < sum(low):
                    c, d = d, c
                    high, low = low[::-1], high[::-1]
                tri, uv = _wall(c, d, low, high, (sorted(heights[c]), sorted(heights[d])), ground)
                emit(tri, uv, 2 if 2 in (part, other_part) else 0)
        else:
            return None

    for cell in polygonize(outer_edges):
        if not poly.covers(cell.representative_point()):
            continue
        floor = _triangulate(cell)
        tri = np.stack((floor[..., 0], np.full(floor.shape[:2], bottom), floor[..., 1]), axis=-1)
        flip = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 1] > 0
        tri[flip] = tri[flip, ::-1]
        emit(tri, tri[..., (0, 2)] - origin, 3)

    if not chunks or not eaves:
        return None
    tris = np.concatenate(chunks).astype(np.float32)
    parts = np.concatenate(labels)
    uv = np.concatenate(uv_parts).astype(np.float32)
    flip = _orient_slivers(tris)
    tris[flip], uv[flip] = tris[flip][:, ::-1], uv[flip][:, ::-1]
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    # A sliver where three roof planes nearly meet can come out on edge after height snapping: harmless
    # while it has no visible area (the shell stays closed), fatal when it does.
    visible = np.linalg.norm(normals, axis=1) > 0.02
    if (not np.all(np.any(normals != 0, axis=1)) or np.any((normals[:, 1] <= 0) & visible & (parts == 1))
            or np.any((normals[:, 1] >= 0) & visible & (parts == 3)) or not _welded_closed(tris)):
        return None
    eave, lengths = np.asarray(sorted(eaves)).T
    edge_height = float(eave[np.searchsorted(np.cumsum(lengths), 0.2 * lengths.sum())])
    xyuv = np.column_stack((tris.reshape(-1, 3), uv.reshape(-1, 2)))
    unique, faces = np.unique(xyuv, axis=0, return_inverse=True)
    return {"verts": unique[:, :3], "faces": faces.reshape(-1, 3).astype(np.int32),
            "part": parts, "uv": unique[:, 3:]}, edge_height


def min_ground(poly, dem, proj, y_ref):
    """Minimum of the DEM samples under the footprint and along its boundary."""
    w, s, e, n = poly.bounds
    dx = (dem.lon1 - dem.lon0) * proj.kx / dem.w
    dz = (dem.lat1 - dem.lat0) * proj.kz / dem.h
    x0, z0 = proj.fwd(dem.lat1, dem.lon0)
    lons = x0 + (np.arange(np.ceil((w - x0) / dx - 0.5), np.floor((e - x0) / dx - 0.5) + 1) + 0.5) * dx
    lats = z0 + (np.arange(np.ceil((s - z0) / dz - 0.5), np.floor((n - z0) / dz - 0.5) + 1) + 0.5) * dz
    x, z = np.meshgrid(lons, lats)
    mask = shapely.contains_xy(poly, x, z)
    border = shapely.get_coordinates(shapely.segmentize(poly.boundary, min(dx, dz)))
    x, z = np.column_stack((x[mask], z[mask])).T
    lat, lon = proj.inv(np.r_[x, border[:, 0]], np.r_[z, border[:, 1]])
    return float(np.min(dem.sample(lat, lon)) - y_ref)


def select_returns(poly, xyz, cls, ground):
    inner = poly.buffer(-0.4)
    if inner.is_empty or inner.area < 0.25 * poly.area:
        inner = poly
    inside = shapely.contains_xy(inner, xyz[:, 0], xyz[:, 2])
    elevation = xyz[:, 1] > ground + 2
    structural = inside & (cls == 6) & (xyz[:, 1] > ground + 0.15)
    fallback = structural.sum() < 12
    if fallback:
        structural |= inside & (cls == 1) & elevation
    returns = xyz[structural]
    if len(returns) >= 40:
        # Vertical facade returns can be assigned building class. Work from exposed local surfaces.
        cells = np.floor(returns[:, (0, 2)] / 1.2).astype(np.int32)
        _, inverse = np.unique(cells, axis=0, return_inverse=True)
        top = np.full(int(inverse.max()) + 1, -np.inf)
        np.maximum.at(top, inverse, returns[:, 1])
        returns = returns[returns[:, 1] >= top[inverse] - 0.85]
    return returns, float(len(returns) / inner.area), fallback


def _fit_quality(roof, returns, scale):
    if not len(returns):
        return 0.
    x, y, z = returns.T
    residual = []
    for patch, plane, _ in roof.patches:
        keep = shapely.contains_xy(patch, x, z)
        if keep.any():
            residual.extend(y[keep] - (plane[0] * x[keep] + plane[1] * z[keep] + plane[2]))
    return float(np.clip(1. - np.sqrt(np.mean(np.square(residual))) / scale, 0., 1.)) if residual else 0.


def fit_building(footprint, xyz, cls, ground, tags, *, hero=False, building_class=True):
    area = footprint.area
    budget = triangle_budget(area, hero)
    tagged = SHAPES.get(tags.get("roof:shape", "").lower())
    roof_h = parse_len(tags.get("roof:height"))
    height = parse_len(tags.get("height"))
    total = ground + height if height else None
    minimum = parse_len(tags.get("min_height")) or 0.
    default_h, height_source = building_height(tags)
    if height_source == "default" and tags.get("building", tags.get("building:part")) == "yes":
        # Untagged small footprints include sheds and garages as well as houses.
        default_h = min(default_h, float(np.interp(area, [0., 30., 65., 130., 250.], [2.8, 3.5, 4.6, 6.2, 9.])))
    fallback_top = ground + default_h
    data, density, unclassified = select_returns(footprint, xyz, cls, ground)
    if unclassified and building_class and density < 2:
        # A survey with a building class that saw almost none here (a shed under trees, a newer building):
        # the remaining elevated returns are canopy, so the default height is the better guess.
        data, density = data[:0], 0.
    if minimum and minimum < (np.percentile(data[:, 1], 10) - ground if len(data) else fallback_top - ground) - 0.3:
        bottom = ground + minimum
    else:
        bottom = ground
    bottom = round(bottom / GRID) * GRID

    def _mesh(poly, patches, ground_y, bottom_y):
        # A partition that pushes the shell well above every return (a facet extended over a merged
        # neighbour) is rejected like one that cannot be closed.
        result = _shell(poly, patches, ground_y, bottom_y)
        if result is not None and len(data) >= 24:
            limit = float(np.percentile(data[:, 1], 99.5))
            mesh = result[0]
            if float(mesh["verts"][:, 1].max()) > limit + 1.5:
                # Planes run up into a corner without returns. Lowering vertices keeps the shell closed
                # and every roof face upward (plan coordinates are unchanged), so cap at the measured top.
                over = mesh["verts"][:, 1] > limit + 0.3
                if over.mean() > 0.25:
                    return None
                mesh["verts"][over, 1] = limit + 0.3
        return result

    for tolerance in (0.08, 0.28, 0.65, 1.4, 3, 6, 12, 24):
        geom = shapely.set_precision(footprint.simplify(tolerance, preserve_topology=True), GRID)
        components = list(polygons(geom))
        if not components:
            continue
        # A highly detailed outline can exceed the budget before any pitched facets.
        if sum(4 * len(p.exterior.coords) - 8 + sum(4 * len(r.coords) for r in p.interiors)
               for p in components) > budget * 1.3:
            continue
        fitted, meshes, samples = [], [], []
        degraded = False
        for p in components:
            inside = shapely.contains_xy(p, data[:, 0], data[:, 2])
            pts = data[inside]
            roof = fit(p, pts[:, (0, 2)], pts[:, 1], baseline=bottom,
                       fallback_top=fallback_top, tagged=tagged, roof_h=roof_h, total_h=total)
            mesh = _mesh(p, roof.patches, ground, bottom)
            if mesh is None or len(mesh[0]["faces"]) > budget:
                # 1. a near-equivalent candidate that fits (a hip template for a clean L-shaped hip);
                # 2. the measured planes with their smaller facets folded into neighbours.
                for kind, error, patches in roof.alternatives:
                    if error > roof.rms + 0.05:
                        continue
                    alternative = patches()
                    trial = _mesh(p, alternative, ground, bottom) if alternative else None
                    if trial is not None and len(trial[0]["faces"]) <= budget:
                        roof, mesh = Roof(kind, alternative, error, roof.fallback, roof.alternatives), trial
                        break
            if (mesh is None or len(mesh[0]["faces"]) > budget) and roof.kind == "complex" and len(roof.patches) > 2:
                # Straighter seams first (fewer wall and roof vertices), then fewer facets.
                for share, seam in ((0.0, 0.25), (0.01, 0.5), (0.04, 0.5), (0.04, 1.0), (0.07, 1.0), (0.1, 0.5), (0.2, 0.8)):
                    coarse = _merge_slivers(roof.patches, max(0.3, share * p.area), simplify=seam, outline=p)
                    trial = _mesh(p, coarse, ground, bottom)
                    if trial is not None and len(trial[0]["faces"]) <= budget:
                        roof = Roof(roof.kind, coarse, roof.rms, roof.fallback, roof.alternatives)
                        mesh = trial
                        break
            if mesh is None or len(mesh[0]["faces"]) > budget:
                degraded = True
                for kind, error, patches in roof.alternatives:
                    alternative = patches()
                    if not alternative:
                        continue
                    mesh = _mesh(p, alternative, ground, bottom)
                    if mesh is not None and len(mesh[0]["faces"]) <= budget:
                        roof = Roof(kind, alternative, error, True)
                        break
                else:
                    top = max(bottom + 0.25, fallback_top if not len(pts) else float(np.percentile(pts[:, 1], 88)))
                    roof = Roof("flat", [(p, np.array([0., 0., top]), 1)], 3., True)
                    mesh = _mesh(p, roof.patches, ground, bottom)
                    if mesh is None:
                        break
            fitted.append(roof)
            samples.append(pts)
            meshes.append(mesh)
        if len(meshes) != len(components) or sum(len(m["faces"]) for m, _ in meshes) > budget:
            continue
        offsets = np.cumsum([0] + [len(m["verts"]) for m, _ in meshes[:-1]])
        mesh = {name: np.concatenate([m[name] for m, _ in meshes]) for name in ("verts", "uv", "part")}
        mesh["faces"] = np.concatenate([m["faces"] + offset for (m, _), offset in zip(meshes, offsets)]).astype(np.int32)
        eave = min(h for _, h in meshes)
        ridge = float(mesh["verts"][:, 1].max())
        tris = mesh["verts"][mesh["faces"]]
        kind = label_roof(tris[np.isin(mesh["part"], (1, 2))])
        fitted_kind = fitted[0].kind if all(r.kind == fitted[0].kind for r in fitted) else None
        if (kind, fitted_kind) in (("hip", "mansard"), ("gable", "gambrel")):
            kind = fitted_kind          # the two-pitch template, which the slope clusters can under-read
        scale = max(0.8, 0.22 * (ridge - ground))
        quality = np.average([_fit_quality(r, pts, scale) for r, pts in zip(fitted, samples)],
                             weights=[p.area for p in components])
        planes = {tuple(np.round(plane, 4)) for r in fitted for _, plane, _ in r.patches}
        return mesh, {"area_m2": area, "ground_y": ground, "eave_h": max(0., eave - ground),
                      "ridge_h": max(0., ridge - ground), "roof_type": kind, "n_planes": len(planes),
                      "pts_per_m2": density, "quality": float(quality),
                      # fallback: the roof is not measured (no class-6 returns, too few or a poor fit);
                      # simplified: a measured roof that had to drop to a simpler candidate for the budget
                      "fallback": bool(unclassified or any(r.fallback for r in fitted)),
                      "simplified": bool(degraded), "tris": len(mesh["faces"])}
    raise ValueError("footprint could not be closed within its triangle budget")


def median_roof_rgb(mosaic, geom, proj):
    if mosaic is None:
        return ROOF_RGB.copy()
    w, s, e, n = geom.bounds
    lat, lon = proj.inv([w, e], [s, n])
    x, y = mosaic.to_px(lat, lon)
    left, right = max(0, int(np.floor(x[0]))), min(mosaic.w, int(np.ceil(x[1])))
    top, bottom = max(0, int(np.floor(y[0]))), min(mosaic.h, int(np.ceil(y[1])))
    if left >= right or top >= bottom:
        return ROOF_RGB.copy()
    rows, cols = np.mgrid[top:bottom, left:right]
    west, south, east, north = mosaic.bbox
    x, z = proj.fwd(north - (rows + 0.5) * (north - south) / mosaic.h,
                    west + (cols + 0.5) * (east - west) / mosaic.w)
    core = geom.buffer(-0.4)
    if core.is_empty:
        core = geom
    mask = shapely.contains_xy(core, x, z)
    rgb = mosaic.image[top:bottom, left:right, :3][mask]
    return np.rint(np.median(rgb, axis=0)).astype(int).tolist() if len(rgb) else ROOF_RGB.copy()


_WORKER = {}


def _init_worker(points_root):
    _WORKER["tiles"] = PointTiles(points_root)


def _fit_task(task):
    bid, wkb, ground, tags, hero = task
    geom = shapely.from_wkb(wkb)
    tiles = _WORKER["tiles"]
    xyz, classes = tiles.query(geom.bounds)
    try:
        mesh, entry = fit_building(geom, xyz, classes, ground, tags, hero=hero,
                                   building_class=bool((tiles.meta.get("classes") or {}).get("6", 1)))
    except (ValueError, shapely.errors.GEOSException) as error:
        return bid, None, str(error)
    return bid, mesh, entry


def _without_parts(features, proj):
    """An outline whose building:parts are fitted on their own keeps only the rest of its footprint (the Main
    Quad's arcades and ranges around its corner buildings and Memorial Church), so the shells do not overlap."""
    def xz(f):
        geom = shapely.transform(f["geom"], lambda a: np.column_stack(proj.fwd(a[:, 1], a[:, 0])))
        return shapely.union_all(list(polygons(shapely.make_valid(geom))))

    parts = [f for f in features if "building:part" in f["tags"] and "building" not in f["tags"]
             and f["tags"]["building:part"] != "no"]
    if not parts:
        return features
    part_geoms = [xz(f) for f in parts]
    part_ids = {id(f) for f in parts}
    tree = shapely.STRtree(part_geoms)
    out = []
    for f in features:
        tags = f["tags"]
        if tags.get("building") in (None, "no") or id(f) in part_ids:
            out.append(f)
            continue
        outline = xz(f)
        inside = [part_geoms[i] for i in tree.query(outline, predicate="intersects")
                  if part_geoms[i].intersection(outline).area >= 0.8 * part_geoms[i].area]
        if inside and sum(g.area for g in inside) >= 0.1 * outline.area:
            rest = shapely.union_all(list(polygons(
                outline.difference(shapely.union_all(inside).buffer(0.05)))), grid_size=GRID)
            rest = shapely.union_all([p for p in polygons(rest) if p.area >= 4.0])
            f = dict(f, xz_minus_parts=rest)
        out.append(f)
    return out


def build_zone_cache(root, cfg, features, dem, tiles, mosaic=None, log=print, jobs=None):
    root = Path(root)
    proj = Proj(*cfg["origin"])
    y_ref = float(dem.sample(proj.lat0, proj.lon0))
    if (tiles.meta["origin"] != list(cfg["origin"]) or tiles.meta["bbox"] != list(cfg["bbox"])
            or abs(tiles.meta["y_ref_m"] - y_ref) > 0.005):
        raise ValueError("Building inputs do not share the point cache's zone frame")
    w, s, e, n = cfg["bbox"]
    extent = box(w, s, e, n)
    heroes = set((cfg.get("lidar_method") or {}).get("hero_buildings") or ())
    if jobs is None:
        jobs = max(1, min(12, (os.cpu_count() or 2) - 2))
    manifest = root / "manifest.json"
    with cache_lock(manifest), TemporaryDirectory(dir=root, prefix=".buildings-") as staging:
        pending_dir = Path(staging)
        tasks, extra = [], {}
        features, covered = _without_parts(features, proj), []
        for f in sorted(features, key=lambda f: (f["kind"], f["id"])):
            tags = f["tags"]
            building = tags.get("building", tags.get("building:part"))
            if (building in (None, "no", "construction")
                    or tags.get("location") == "underground" or tags.get("layer", "0").startswith("-")):
                continue
            if not f["geom"].intersects(extent):
                continue
            bid = ("w" if f["kind"] == "way" else "r") + str(f["id"])
            geom = f.get("xz_minus_parts")
            if geom is not None and geom.is_empty:
                covered.append(("w" if f["kind"] == "way" else "r") + str(f["id"]))
                continue
            if geom is None:
                geom = shapely.transform(f["geom"], lambda a: np.column_stack(proj.fwd(a[:, 1], a[:, 0])))
                geom = shapely.union_all(list(polygons(shapely.make_valid(geom))))
            if not geom.area > 0.5:
                continue
            ground = min_ground(geom, dem, proj, y_ref)
            hero = bid in heroes or tags.get("hero") in ("yes", "true", "1")
            tasks.append((bid, shapely.to_wkb(geom), ground, tags, hero))
            extra[bid] = dict(osm_id=int(f["id"]), roof_rgb=median_roof_rgb(mosaic, geom, proj),
                              wall_rgb=WALL_RGB.copy())
        # Spatial order keeps each worker on a few cached point tiles.
        tasks.sort(key=lambda t: tuple(np.floor(np.asarray(shapely.from_wkb(t[1]).centroid.coords[0])
                                                / TILE_M).astype(int)))
        entries, failures = [], []

        def collect(results):
            for bid, mesh, entry in results:
                if mesh is None:
                    failures.append({"id": bid, "cause": entry})
                    continue
                entry.update(id=bid, **extra[bid])
                np.savez_compressed(pending_dir / f"{bid}.npz", **mesh)
                entries.append(entry)
                if len(entries) % 500 == 0:
                    log(f"  {len(entries)} building meshes")

        if jobs > 1 and len(tasks) > 64:
            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(jobs, mp_context=ctx, initializer=_init_worker,
                                     initargs=(str(tiles.root),)) as pool:
                collect(pool.map(_fit_task, tasks, chunksize=8))
        else:
            _WORKER["tiles"] = tiles
            collect(map(_fit_task, tasks))
        entries.sort(key=lambda e: e["id"])
        result = {"version": VERSION, "origin": list(cfg["origin"]), "y_ref_m": y_ref,
                  "bbox": list(cfg["bbox"]), "point_density_m2": tiles.meta["points_per_m2"],
                  "partial_points": bool(tiles.meta.get("partial")),
                  # False for surveys without a building class (fits use elevated unclassified returns).
                  "building_class": bool((tiles.meta.get("classes") or {}).get("6", 1)),
                  "roof_colour_source": "NAIP" if mosaic else "neutral default",
                  "buildings": entries, "failures": failures,
                  # Outlines drawn entirely by their building:parts: not extruded either.
                  "covered_by_parts": sorted(covered)}
        building_dir = root / "buildings"
        building_dir.mkdir(exist_ok=True)
        with atomic_path(manifest) as pending:
            pending.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
            for path in pending_dir.glob("*.npz"):
                path.replace(building_dir / path.name)
        # Old cache files are unreferenced after the manifest is published.
        active = {e["id"] for e in entries}
        for path in building_dir.glob("*.npz"):
            if path.stem not in active:
                path.unlink()
    log(f"{len(entries)} buildings, {sum(e['tris'] for e in entries):,} triangles, "
        f"{sum(e['fallback'] for e in entries)} fallbacks, {sum(e['simplified'] for e in entries)} simplified, "
        f"{len(failures)} failed")
    return result
