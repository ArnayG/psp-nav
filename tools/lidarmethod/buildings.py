"""Build closed, outward-oriented building shells with independent metric UV charts."""

import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely
from downloads import atomic_path, cache_lock
from shapely.geometry import LineString, Polygon, box
from shapely.ops import polygonize
from zone_common import Proj, earcut_polygon
from zone_style import building_height, parse_len

from .roofs import Roof, SHAPES, axes, fit, polygons

VERSION = 1
WALL_RGB = [187, 181, 170]
ROOF_RGB = [155, 132, 119]
GRID = 0.0001


def triangle_budget(area, hero=False):
    return 1500 if hero else 60 if area < 300 else 400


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


def _welded_closed(triangles):
    points = np.rint(triangles.reshape(-1, 3) / GRID).astype(np.int64)
    _, indexes = np.unique(points, return_inverse=True, axis=0)
    f = indexes.reshape(-1, 3)
    edges = np.column_stack((f.ravel(), f[:, [1, 2, 0]].ravel()))
    undirected = np.sort(edges, axis=1)
    unique, reverse, count = np.unique(undirected, return_counts=True, return_inverse=True, axis=0)
    signs = np.where(edges[:, 0] < edges[:, 1], 1, -1)
    return (not np.any(unique[:, 0] == unique[:, 1]) and np.all(count == 2)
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


def _mesh(poly, patches, ground, bottom):
    cells = _cells(poly, patches)
    basis = axes(poly)
    origin = np.asarray(poly.exterior.coords).mean(axis=0)
    edges, heights = defaultdict(list), defaultdict(set)
    roof_min = bottom + 0.18
    for cell, plane, part in cells:
        for a, b in _ring_edges(cell):
            # All fitted roofs must have room for a closed lower shell.
            ya, yb = (_height(plane, p) for p in (a, b))
            if min(ya, yb) < roof_min:
                return None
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
        da, db = (_height(p - q, point) for point in (a, b))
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
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    if (not np.all(np.any(normals != 0, axis=1)) or np.any(normals[parts == 1, 1] <= 0)
            or np.any(normals[parts == 3, 1] >= 0) or not _welded_closed(tris)):
        return None
    eave, lengths = np.asarray(sorted(eaves)).T
    edge_height = float(eave[np.searchsorted(np.cumsum(lengths), 0.2 * lengths.sum())])
    uv = np.concatenate(uv_parts).astype(np.float32)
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


def fit_building(footprint, xyz, cls, ground, tags, *, hero=False):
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
    if minimum and minimum < (np.percentile(data[:, 1], 10) - ground if len(data) else fallback_top - ground) - 0.3:
        bottom = ground + minimum
    else:
        bottom = ground
    bottom = round(bottom / GRID) * GRID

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
        kind = fitted[0].kind if all(r.kind == fitted[0].kind for r in fitted) else "complex"
        scale = max(0.8, 0.22 * (ridge - ground))
        quality = np.average([_fit_quality(r, pts, scale) for r, pts in zip(fitted, samples)],
                             weights=[p.area for p in components])
        planes = {tuple(np.round(plane, 4)) for r in fitted for _, plane, _ in r.patches}
        return mesh, {"area_m2": area, "ground_y": ground, "eave_h": max(0., eave - ground),
                      "ridge_h": max(0., ridge - ground), "roof_type": kind, "n_planes": len(planes),
                      "pts_per_m2": density, "quality": float(quality),
                      "fallback": bool(unclassified or degraded or any(r.fallback for r in fitted)),
                      "tris": len(mesh["faces"])}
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


def build_zone_cache(root, cfg, features, dem, tiles, mosaic=None, log=print):
    root = Path(root)
    proj = Proj(*cfg["origin"])
    y_ref = float(dem.sample(proj.lat0, proj.lon0))
    if (tiles.meta["origin"] != list(cfg["origin"]) or tiles.meta["bbox"] != list(cfg["bbox"])
            or abs(tiles.meta["y_ref_m"] - y_ref) > 0.005):
        raise ValueError("Building inputs do not share the point cache's zone frame")
    w, s, e, n = cfg["bbox"]
    extent = box(w, s, e, n)
    heroes = set((cfg.get("lidar_method") or {}).get("hero_buildings") or ())
    manifest = root / "manifest.json"
    with cache_lock(manifest), TemporaryDirectory(dir=root, prefix=".buildings-") as staging:
        pending_dir = Path(staging)
        entries = []
        failures = []
        for f in sorted(features, key=lambda f: (f["kind"], f["id"])):
            tags = f["tags"]
            building = tags.get("building", tags.get("building:part"))
            if (building in (None, "no", "construction")
                    or tags.get("location") == "underground" or tags.get("layer", "0").startswith("-")):
                continue
            if not f["geom"].intersects(extent):
                continue
            bid = ("w" if f["kind"] == "way" else "r") + str(f["id"])
            geom = shapely.transform(f["geom"], lambda a: np.column_stack(proj.fwd(a[:, 1], a[:, 0])))
            geom = shapely.union_all(list(polygons(shapely.make_valid(geom))))
            if not geom.area > 0.5:
                continue
            ground = min_ground(geom, dem, proj, y_ref)
            xyz, classes = tiles.query(geom.bounds)
            try:
                mesh, entry = fit_building(geom, xyz, classes, ground, tags,
                                           hero=bid in heroes or tags.get("hero") in ("yes", "true", "1"))
            except (ValueError, shapely.errors.GEOSException) as error:
                failures.append({"id": bid, "cause": str(error)})
                continue
            entry.update(id=bid, osm_id=int(f["id"]), roof_rgb=median_roof_rgb(mosaic, geom, proj),
                         wall_rgb=WALL_RGB.copy())
            np.savez_compressed(pending_dir / f"{bid}.npz", **mesh)
            entries.append(entry)
            if len(entries) % 250 == 0:
                log(f"  {len(entries)} building meshes")
        result = {"version": VERSION, "origin": list(cfg["origin"]), "y_ref_m": y_ref,
                  "bbox": list(cfg["bbox"]), "point_density_m2": tiles.meta["points_per_m2"],
                  "partial_points": bool(tiles.meta.get("partial")),
                  "roof_colour_source": "NAIP" if mosaic else "neutral default",
                  "buildings": entries, "failures": failures}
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
        f"{sum(e['fallback'] for e in entries)} fallbacks, {len(failures)} failed")
    return result
