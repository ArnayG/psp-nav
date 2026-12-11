"""Compare cached Stanford shells with the original OCM GLB geometry in one frame."""

import csv
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import stanford_ocm as ocm
from zone_common import Proj

from .roofs import classify_slopes

CELL = 0.5
SAMPLES = 192


def checked_frame(reference, origin, y_ref):
    record = json.loads((reference / "metadata" / "frame.json").read_text())
    o = record["origin"]
    frame = ocm.Frame(Proj(*origin), y_ref)
    expected = np.array([o["easting"], o["northing"], o["ground_navd88_m"]])
    built_in = np.array([ocm.ORIGIN_E, ocm.ORIGIN_N, ocm.ORIGIN_H])
    if (record["horizontal_crs"] != "EPSG:32610" or record["vertical_datum"] != "NAVD88"
            or record["axes"] != {"x": "east", "y": "up", "z": "south"}
            or np.max(np.abs(expected - built_in)) > 0.01):
        raise ValueError("OCM loader origin, axes or datum disagree with frame.json")
    x, z = Proj(*origin).fwd(o["latitude"], o["longitude"])
    offset = frame.points(np.zeros(3))
    if np.max(np.abs(offset - [x, expected[2] - y_ref, z])) > 0.01:
        raise ValueError("OCM zone offset disagrees with frame.json")
    return frame, offset


def glb_triangles(path):
    """Traverse OCM's GLB loader primitives without decoding material textures."""
    js, binary = ocm.read_glb(path)
    meshes = []

    def visit(index, parent):
        node = js["nodes"][index]
        mat = parent @ ocm._node_matrix(node)
        if "mesh" in node:
            for prim in js["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4:
                    continue
                vertices = ocm._accessor(js, binary, prim["attributes"]["POSITION"])
                indexes = (ocm._accessor(js, binary, prim["indices"]).ravel()
                           if "indices" in prim else np.arange(len(vertices)))
                faces = indexes[:len(indexes) // 3 * 3].reshape(-1, 3)
                if np.linalg.det(mat[:3, :3]) < 0:
                    faces = faces[:, ::-1]
                meshes.append((vertices @ mat[:3, :3].T + mat[:3, 3])[faces])
        for child in node.get("children", ()):
            visit(child, mat)

    for root in js["scenes"][js.get("scene", 0)].get("nodes", ()):
        visit(root, np.eye(4))
    return np.concatenate(meshes) if meshes else np.empty((0, 3, 3))


def _column_hits(tris, lo_xz, nx):
    """Triangle IDs, horizontal cells and crossing heights for vertical voxel-centre rays."""
    xz = tris[..., (0, 2)] / CELL - 0.5
    low = np.ceil(xz.min(axis=1)).astype(int)
    high = np.floor(xz.max(axis=1)).astype(int)
    span = np.maximum(high - low + 1, 0)
    a, b, c = xz.transpose(1, 0, 2)
    e1, e2 = b - a, c - a
    cross = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    counts = np.prod(span, axis=1)
    counts[np.abs(cross) < 1e-10] = 0
    offsets = counts.cumsum() - counts
    ids = np.repeat(np.arange(len(tris)), counts)
    group = np.arange(len(ids)) - offsets[ids]
    xx = low[ids, 0] + group % span[ids, 0]
    zz = low[ids, 1] + group // span[ids, 0]
    # A common infinitesimal shift resolves shared triangle edges without double hits.
    x = xx + 1.7e-7 - a[ids, 0]
    z = zz + 2.3e-7 - a[ids, 1]
    u = (x * e2[ids, 1] - z * e2[ids, 0]) / cross[ids]
    v = (z * e1[ids, 0] - x * e1[ids, 1]) / cross[ids]
    keep = (u >= 0) & (v >= 0) & (u + v <= 1)
    ids, u, v = ids[keep], u[keep], v[keep]
    base = tris[ids, 0, 1]
    y = base + u * (tris[ids, 1, 1] - base) + v * (tris[ids, 2, 1] - base)
    column = (zz[keep] - lo_xz[1]) * nx + xx[keep] - lo_xz[0]
    return ids, column, y, np.where(cross[ids] < 0, 1, -1)


def _occupancy(column, y, sign, count, ymin, ny):
    events = np.zeros((count, ny + 1), np.int16)
    heights = np.clip(np.ceil(y / CELL - 0.5).astype(int) - ymin, 0, ny)
    np.add.at(events, (column, heights), sign)
    # Winding from the top also closes open-bottom reference columns at the common DEM floor.
    return np.cumsum(events[:, :0:-1], axis=1, dtype=np.int16) != 0


def _roof_summary(tris, ids, column, y, sign, ground):
    if not len(y):
        return np.nan, np.nan, "unresolved"
    upper = np.lexsort((-y, column))
    _, j = np.unique(column[upper], return_index=True)
    top = upper[j]
    floor = ground + max(0.9, 0.12 * (np.percentile(y[top], 98) - ground))
    top = top[(y[top] > floor) & (sign[top] > 0)]
    if not len(top):
        return np.nan, np.nan, "unresolved"
    normal, _ = ocm.tri_normals(tris)
    top = top[normal[ids[top], 1] > 0.4]
    if not len(top):
        return np.nan, np.nan, "unresolved"
    y_top = y[top]
    n = normal[ids[top]]
    slope = -n[:, (0, 2)] / n[:, 1:2]
    # Cluster normals by gradient and weight each cluster by visible projected roof area.
    bins = np.round(slope / 0.09).astype(int)
    _, inverses, counts = np.unique(bins, axis=0, return_inverse=True, return_counts=True)
    groups = []
    for index in np.argsort(counts)[::-1]:
        if counts[index] < max(2, 0.018 * len(top)):
            break
        members = inverses == index
        grad = slope[members].mean(axis=0)
        for g in groups:
            if np.linalg.norm(grad - g[0]) < 0.13:
                g[2][members] = True
                g[1] += counts[index]
                break
        else:
            groups.append([grad, counts[index], members.copy()])
    large = [g for g in groups if g[1] >= 0.065 * len(top)]
    flat = np.linalg.norm(slope, axis=1) < 0.10
    kind = classify_slopes([g[0] for g in large])
    if flat.mean() > 0.66:
        h = y_top[flat]
        levels = np.sort(h)
        edges = np.flatnonzero(np.diff(levels) > 0.85) + 1
        parts = [group for group in np.split(levels, edges) if len(group) >= 0.12 * len(top)]
        kind = "tiered" if len(parts) > 1 else "flat"
    elif kind == "shed" and flat.mean() > 0.16:
        kind = "complex"
    eave = np.percentile(y_top, 12)
    # Use the upper vertices of visible roof faces. Discard unobserved rooftop detail and finials.
    ridge = np.percentile(tris[np.unique(ids[top]), :, 1].max(axis=1), 99.5)
    return float(eave), float(max(ridge, np.percentile(y_top, 99))), kind


def voxel_metrics(ours, reference, ground):
    xz = np.concatenate((ours[:, :, (0, 2)], reference[:, :, (0, 2)]))
    lo = np.floor(xz.min(axis=(0, 1)) / CELL).astype(int)
    hi = np.ceil(xz.max(axis=(0, 1)) / CELL).astype(int)
    nx, nz = hi - lo
    ymin = int(np.floor(ground / CELL))
    ny = int(np.ceil(max(ours[..., 1].max(), reference[..., 1].max()) / CELL)) - ymin + 1
    us = _column_hits(ours, lo, nx)
    them = _column_hits(reference, lo, nx)
    common, either = 0, 0
    columns = nx * nz
    # Keep allocations small even for the stadium.
    stride = max(1, 600_000 // max(ny, 1))
    for start in range(0, columns, stride):
        end = min(columns, start + stride)
        occupied = []
        for _, column, y, sign in (us, them):
            selected = (start <= column) & (column < end)
            occupied.append(_occupancy(column[selected] - start, y[selected], sign[selected], end - start, ymin, ny))
        common += np.count_nonzero(occupied[0] & occupied[1])
        either += np.count_nonzero(occupied[0] | occupied[1])
    # The same geometric labeller reads both shells, so type agreement compares roof forms, not label policies.
    return (common / either if either else 0.), _roof_summary(reference, *them, ground), _roof_summary(ours, *us, ground)


def _surface_samples(tris, rng, count):
    area = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    indices = rng.choice(len(tris), count, p=area / area.sum())
    weights = rng.random((count, 2))
    weights[weights.sum(axis=1) > 1.] = 1. - weights[weights.sum(axis=1) > 1.]
    p = tris[indices]
    return p[:, 0] + weights[:, :1] * (p[:, 1] - p[:, 0]) + weights[:, 1:] * (p[:, 2] - p[:, 0])


def _distances2(points, tris):
    """Exact squared distance to every triangle for a small leaf of the box tree."""
    a, b, c = tris.transpose(1, 0, 2)
    p = points[:, None, :]
    u, v = b - a, c - a
    n = np.cross(u, v)
    n2 = (n * n).sum(axis=1)
    h = np.einsum("pti,ti->pt", p - a, n)
    det = np.maximum(n2, 1e-30)
    s = np.einsum("pti,ti->pt", np.cross(p - a, v), n) / det
    t = np.einsum("pti,ti->pt", np.cross(u, p - a), n) / det
    face = np.where((s >= 0) & (t >= 0) & (s + t <= 1) & (n2 > 1e-20), h * h / det, np.inf)
    for start, end in ((a, b), (b, c), (c, a)):
        d = end - start
        length2 = np.maximum((d * d).sum(axis=1), 1e-30)
        along = np.einsum("pti,ti->pt", p - start, d) / length2
        far = p - start - np.clip(along, 0., 1.)[..., None] * d
        face = np.minimum(face, (far * far).sum(axis=2))
    return face.min(axis=1)


def _nearest(points, tris, initial):
    """Prune exact point-to-triangle queries by the lower bound of each AABB."""
    low, high = tris.min(axis=1), tris.max(axis=1)
    centre = tris.mean(axis=1)
    best = np.min(((points[:, None] - initial) ** 2).sum(axis=2), axis=1)

    def search(candidate, ids):
        lo, hi = low[ids].min(axis=0), high[ids].max(axis=0)
        delta = np.maximum(0., np.maximum(lo - points[candidate], points[candidate] - hi))
        candidate = candidate[(delta ** 2).sum(axis=1) <= best[candidate] + 1e-10]
        if not len(candidate):
            return
        if len(ids) <= 24:
            best[candidate] = np.minimum(best[candidate], _distances2(points[candidate], tris[ids]))
        else:
            axis = np.argmax(hi - lo)
            k = len(ids) // 2
            ids = ids[np.argpartition(centre[ids, axis], k)]
            search(candidate, ids[:k])
            search(candidate, ids[k:])

    search(np.arange(len(points)), np.arange(len(tris)))
    return np.sqrt(best)


def symmetric_distance(ours, reference, samples=SAMPLES):
    rng = np.random.default_rng(127)
    ours_points = _surface_samples(ours, rng, samples)
    ref_points = _surface_samples(reference, rng, samples)
    return float(0.5 * (_nearest(ours_points, reference, ref_points).mean() +
                        _nearest(ref_points, ours, ours_points).mean()))


def _score(args):
    zone_root, ref_path, entry, row, origin, y_ref = args
    with np.load(zone_root / "buildings" / f"{entry['id']}.npz") as data:
        ours = data["verts"][data["faces"]].astype(float)
    frame = ocm.Frame(Proj(*origin), y_ref)
    reference = frame.points(glb_triangles(ref_path / row["file"]))
    if not len(reference):
        return None
    ground = entry["ground_y"]
    iou, (eave, ridge, kind), (_, _, ours_kind) = voxel_metrics(ours, reference, ground)
    ours_eave = ground + entry["eave_h"]
    ours_ridge = ground + entry["ridge_h"]
    ridge_error = abs(ours_ridge - ridge)
    eave_error = abs(ours_eave - eave)
    distance = symmetric_distance(ours, reference)
    extent = np.ptp(ours[..., (0, 2)], axis=(0, 1))
    ref_extent = np.ptp(reference[..., (0, 2)], axis=(0, 1))
    floor_ratio = np.prod(extent) / np.prod(ref_extent)
    if not entry["pts_per_m2"]:
        cause = "No usable returns inside the inset footprint. The height came from OSM or the building-type default."
    elif entry["fallback"] and entry["pts_per_m2"] < 0.5:
        cause = "Sparse roof returns forced a fallback height or simplified fit."
    elif floor_ratio < 0.7 or floor_ratio > 1.45:
        cause = f"Plan extents differ. Our xz bounding area is {floor_ratio:.2f} times the OCM extent."
    elif ridge_error > 2 and ours_ridge < ridge:
        cause = "The fitted surface missed higher roof or tower geometry visible in OCM."
    elif ridge_error > 2:
        cause = "The fitted roof extends above the OCM roof surface."
    elif iou < 0.55:
        cause = "The shells overlap poorly despite similar ridge heights. Footprint, openings or tier coverage differ."
    elif kind != entry["roof_type"]:
        cause = "The significant roof normal clusters imply different roof forms."
    else:
        cause = "Surface detail or eave heights differ within a similar overall shell."
    return {
        "id": entry["id"], "name": row["name"] or entry["id"], "area_m2": entry["area_m2"],
        "ours_type": entry["roof_type"], "ours_shape": ours_kind, "ocm_type": kind, "eave_error_m": eave_error,
        "ridge_error_m": ridge_error, "voxel_iou": iou, "surface_distance_m": distance,
        "ours_eave_y": ours_eave, "ours_ridge_y": ours_ridge, "ocm_eave_y": eave, "ocm_ridge_y": ridge,
        "pts_per_m2": entry["pts_per_m2"], "fallback": entry["fallback"], "cause": cause,
    }


REPRESENTATIVES = [
    ("house_1", "House 1", "w232668404", None), ("house_2", "House 2", "w232668408", None),
    ("quad_north", "Main Quad north range", "r35820", "north"),
    ("quad_west", "Main Quad west range", "r35820", "west"),
    ("quad_east", "Main Quad east court", "r35820", "east"),
    ("hoover", "Hoover Tower", "w232805688", None),
    ("memorial_church", "Memorial Church", "w836474103", None),
    ("green_east", "Green Library East Wing", "w232805660", None),
    ("green_bing", "Green Library Bing Wing", "w232805680", None),
    ("dorm", "Barnes Midrise residence", "w131355193", None),
    ("lab", "Gates Computer Science", "w232841885", None),
    ("stadium", "Stanford Stadium", "r18564360", None),
]


def _draw_pair(path, name, meshes, crop):
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection

    if crop:
        vertices = meshes[1].reshape(-1, 3)
        lo, hi = np.percentile(vertices[:, (0, 2)], [2, 98], axis=0)
        axis = 1 if crop == "north" else 0
        level = lo[axis] + (hi[axis] - lo[axis]) * 0.36
        if crop == "east":
            level = hi[axis] - (hi[axis] - lo[axis]) * 0.34
        direction = -1 if crop == "east" else 1
        meshes = [t[direction * t.mean(axis=1)[:, 2 * axis] <= direction * level] for t in meshes]
    all_pts = np.concatenate([t.reshape(-1, 3) for t in meshes])
    centre = (all_pts.min(axis=0) + all_pts.max(axis=0)) / 2
    right = np.array([0.819, 0., -0.574])
    vertical = np.array([-0.323, 0.826, -0.462])
    view = np.cross(right, vertical)
    fig, panels = plt.subplots(1, 2, figsize=(9.6, 4.35), layout="constrained")
    extents = np.column_stack(((all_pts - centre) @ right, (all_pts - centre) @ vertical))
    lo, hi = extents.min(axis=0), extents.max(axis=0)
    pad = max(hi - lo) * 0.08 + 0.1
    for t, ax, title in zip(meshes, panels, ("LiDAR method", "Stanford OCM")):
        if len(t):
            normal, _ = ocm.tri_normals(t)
            front = normal @ view > 0.
            t, normal = t[front], normal[front]
            depth = t.mean(axis=1) @ view
            order = np.argsort(depth)
            shade = np.clip(0.55 + normal @ [-0.25, 0.36, 0.43], 0.30, 1.0)
            colours = np.where(normal[:, 1:2] > 0.32, [0.80, 0.43, 0.28], [0.86, 0.80, 0.68])
            display = np.stack(((t - centre) @ right, (t - centre) @ vertical), axis=-1)
            ax.add_collection(PolyCollection(display[order], facecolors=(colours * shade[:, None])[order],
                                             edgecolors="face", linewidths=0.15))
        ax.set_xlim(lo[0] - pad, hi[0] + pad)
        ax.set_ylim(lo[1] - pad, hi[1] + pad)
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=10)
        ax.axis("off")
    fig.suptitle(name, fontsize=12)
    fig.savefig(path, dpi=145)
    plt.close(fig)


def _renders(out, zone, reference, matches, frame):
    import matplotlib
    matplotlib.use("Agg")
    images = out / "stanford_validation_renders"
    images.mkdir(parents=True, exist_ok=True)
    refs = {}
    completed = []
    for ident, name, bid, crop in REPRESENTATIVES:
        if bid not in matches:
            completed.append(f"- {name} ({bid}) had no matched geometry.")
            continue
        with np.load(zone / "buildings" / f"{bid}.npz") as our:
            tri = our["verts"][our["faces"]]
        if bid not in refs:
            refs[bid] = frame.points(glb_triangles(reference / matches[bid]["file"]))
        path = images / f"{ident}.png"
        _draw_pair(path, name, [tri, refs[bid]], crop)
        completed.append(f"- [{name}]({images.name}/{path.name})")
    return completed


def _agreement(group, key="ours_type"):
    kinds = [r[key] == r["ocm_type"] for r in group if r["ocm_type"] != "unresolved"]
    return np.mean(kinds) if kinds else np.nan


def _stats(group):
    def pair(key):
        data = [r[key] for r in group if np.isfinite(r[key])]
        return " / ".join(f"{item:.3f}" for item in np.percentile(data, [50, 90])) if data else "—"
    agreement = _agreement(group)
    shape = _agreement(group, "ours_shape")
    return [str(len(group)), *(pair(k) for k in ("eave_error_m", "ridge_error_m", "voxel_iou", "surface_distance_m")),
            f"{agreement:.1%}" if np.isfinite(agreement) else "—", f"{shape:.1%}" if np.isfinite(shape) else "—"]


def _report(out, manifest, results, offset, frame, historic, renders):
    groups = {"All matches": results, "<100 m²": [r for r in results if r["area_m2"] < 100],
              "100–299 m²": [r for r in results if 100 <= r["area_m2"] < 300],
              "300–999 m²": [r for r in results if 300 <= r["area_m2"] < 1000],
              "≥1,000 m²": [r for r in results if r["area_m2"] >= 1000],
              ">100 m²": [r for r in results if r["area_m2"] > 100],
              "LiDAR returns used": [r for r in results if r["pts_per_m2"] > 0],
              "No usable returns": [r for r in results if r["pts_per_m2"] == 0]}
    xyz = ", ".join(f"{v:+.3f}" for v in offset)
    scope = "Partial cached EPT coverage" if manifest["partial_points"] else "Requested EPT coverage"
    body = ["# Stanford LiDAR building validation", "",
            f"{scope}. The zone bbox averaged {manifest['point_density_m2']:.3f} classified returns/m². "
            f"The OCM workspace's historical OSM match report lists {historic['matched']} matches. "
            f"This run matched {len(results)} current cache entries by exact OSM way or relation ID.", "",
            f"OCM origin in zone XYZ is ({xyz}) m, verified against OCM `metadata/frame.json`. "
            f"The zone DEM reference is {manifest['y_ref_m']:.3f} m NAVD88. "
            f"The OCM quadratic projection residual is {frame.residual:.6f} m.", "",
            "Roof heights come from roof surfaces. OCM eaves use the 12th percentile of visible roof sample "
            "heights and ridges use the 99.5th percentile of the contributing triangle maxima. Roof types "
            "come from projected-area-weighted normal clusters. 0.5 m voxel centers are evaluated through "
            "vertical winding on a common grid, with open-bottom reference columns closed at the DEM floor. "
            f"Surface distance averages both directions using {SAMPLES} area-weighted samples per mesh "
            "and exact closest-triangle distances. Roof errors and agreement exclude unresolved reference roofs.", "",
            "Type agreement compares our fitter's own label with the OCM label. Shape agreement runs the same "
            "geometric labeller on both shells.", "",
            "| Size (OSM area) | N | Eave error p50 / p90 (m) | Ridge error p50 / p90 (m) | IoU p50 / p90 | Surface distance p50 / p90 (m) | Type agreement | Shape agreement |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, group in groups.items():
        body.append("| " + " | ".join([name] + _stats(group)) + " |")
    large = groups[">100 m²"]
    ridge_values = [r["ridge_error_m"] for r in results if np.isfinite(r["ridge_error_m"])]
    median_ridge = np.median(ridge_values) if ridge_values else np.nan
    median_iou = np.median([r["voxel_iou"] for r in results])
    agreement = _agreement(large)
    shape = _agreement(large, "ours_shape")
    body += ["", "## Targets", "",
             f"- Ridge median ≤0.75 m — {median_ridge:.3f} m ({'met' if median_ridge <= 0.75 else 'missed'}).",
             f"- Type agreement >100 m² ≥70% — {agreement:.1%} ({'met' if agreement >= 0.7 else 'missed'}); "
             f"same-labeller shape agreement {shape:.1%} ({'met' if shape >= 0.7 else 'missed'}).",
             f"- Voxel IoU median ≥0.60 — {median_iou:.3f} ({'met' if median_iou >= 0.6 else 'missed'}).", "",
             "## 25 worst matches", "",
             "Ranked by normalized ridge error, surface distance and missing occupied volume. "
             "Causes are inferred from the inputs and differences measured for each mesh.", "",
             "| Building | Ridge error (m) | IoU | Mean distance (m) | Likely cause |", "| --- | ---: | ---: | ---: | --- |"]
    def severity(r):
        ridge = r["ridge_error_m"] if np.isfinite(r["ridge_error_m"]) else 0.
        return ridge / 0.75 + r["surface_distance_m"] / 1.5 + 4 * (1 - r["voxel_iou"])
    for r in sorted(results, key=severity, reverse=True)[:25]:
        name = r["name"].replace("|", "/")
        body.append(f"| {name} (`{r['id']}`) | {r['ridge_error_m']:.2f} | {r['voxel_iou']:.3f} | "
                    f"{r['surface_distance_m']:.2f} | {r['cause']} |")
    body += ["", "## Side-by-side renders", "",
             "LiDAR geometry is on the left and OCM is on the right. Each pair shares the camera, scale and shading. "
             "The three Main Quad images crop the same matched relation.", "", *renders, "",
             "[Per-building measurements](stanford_validation.csv)", ""]
    (out / "stanford_validation.md").write_text("\n".join(body))


def run_validation(zone, out, *, reference=None, jobs=4):
    reference = Path(reference) if reference is not None else ocm.CACHE
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((zone / "manifest.json").read_text())
    historic = json.loads((reference / "match.json").read_text())
    origin, y_ref = manifest["origin"], manifest["y_ref_m"]
    frame, offset = checked_frame(reference, origin, y_ref)
    rows = {("w" if key[0] == "way" else "r") + str(key[1]): row
            for row in ocm.buildings_meta(reference) if (key := ocm.osm_key(row)) is not None}
    args = [(zone, reference, entry, rows[entry["id"]], origin, y_ref) for entry in manifest["buildings"]
            if entry["id"] in rows and (reference / rows[entry["id"]]["file"]).is_file()]
    results = []
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for result in pool.map(_score, args, chunksize=4):
            if result is not None:
                results.append(result)
            if len(results) and len(results) % 250 == 0:
                print(f"  {len(results)} OCM comparisons", flush=True)
    if not results:
        raise ValueError("No OCM matches to validate")
    with (out / "stanford_validation.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=results[0])
        writer.writeheader()
        writer.writerows(results)
    renders = _renders(out, zone, reference, {entry["id"]: row for _, _, entry, row, _, _ in args}, frame)
    _report(out, manifest, results, offset, frame, historic, renders)
    print(f"{len(results)} matched buildings. Validation: {out / 'stanford_validation.md'}")
