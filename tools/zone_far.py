"""Far-LOD stand-ins (FORMATS.md SubMesh.lod 2) for a zone chunk.

Drawn instead of the lod-1 detail when the chunk is beyond the app's near distance (~90 m), so they
only have to read as the right mass and colour through fog:
  * buildings: footprint simplified to a few metres, plain walls to the roof's mean height and a flat
    top in the roof colour (wall colour pre-mixed with the window colour so the average tone matches);
    suburban house models bring their own 12-triangle far mesh;
  * landmarks: their collider footprints clipped to the chunk, extruded to top_dm, in the mean wall /
    roof colour of the landmark triangles in that chunk (small landmark pieces stay lod 0 instead);
  * trees: merged into grounded canopy masses (one 13-triangle rounded blob per grid cell of trees;
    short of budget on the coarsest cell, the smallest masses go first); palms instead keep an 11-triangle
    pole-and-head each (up to half the tree budget, tallest first), so an avenue reads as a row of palms;
  * props: nothing.
`fit_far()` keeps every chunk under the far cap by simplifying harder, boxing, dropping the smallest
buildings and coarsening the tree grid, in that order.
"""
import math

import numpy as np
import shapely
from shapely.geometry import Polygon

from zone_common import Mesh, earcut_polygon, pack_abgr, shade
from zone_buildings import flat_roof, hidden_wall_mask, walls

FAR_TOLS = (1.5, 3.0, 6.0)
BLOB_CELLS = (36.0, 48.0, 64.0)      # no coarser: a 128 m cell drew one flat canopy sheet over the whole chunk
BLOB_TRIS = 13
LANDMARK_LOD0_MAX = 400       # a chunk's landmark pieces up to this many tris are simply drawn always
FAR_DECORATION_MAX = 360      # a campus landmark's crown (dome, towers, portico) joins its far stand-in, its largest faces up to this many tris
# fit_far: when a chunk's far set is still over its cap with only landmarks left, their crowns step down through
# these caps (largest faces kept) before any landmark is dropped: a trimmed tower beats no tower past the fog
FAR_DECORATION_STEPS = (240, 160, 100, 60, 30, 12)


def _abgr_to_rgb(C):
    C = np.asarray(C, np.uint32)
    return np.stack([(C >> s) & 255 for s in (0, 8, 16)], -1).astype(np.float64) / 255.0


def _extrude(poly, y0, y1, wall, roof):
    m = Mesh()
    poly = shapely.geometry.polygon.orient(poly, 1.0)
    walls(m, poly, y0, y1, np.asarray(wall, float))
    flat_roof(m, poly, y1, np.asarray(roof, float))
    return m


PITCHED = ("gabled", "hipped", "pyramidal", "skillion")


def _pitched(poly, y0, top, wall, roof, shape):
    """Far stand-in with a pitched roof on the footprint's rotated rectangle (walls to the eave, a ridge on top),
    so slate / tile roofs read from the air as roofs, not flat lids. None when the footprint is not boxy."""
    rect = poly.minimum_rotated_rectangle
    if rect.geom_type != "Polygon" or poly.area < 0.7 * rect.area:
        return None
    c = np.asarray(rect.exterior.coords)[:4]
    e0, e1 = c[1] - c[0], c[2] - c[1]
    if np.linalg.norm(e0) < np.linalg.norm(e1):              # c0->c1 along the long side
        c = c[[1, 2, 3, 0]]
        e0, e1 = c[1] - c[0], c[2] - c[1]
    short = float(np.linalg.norm(e1))
    rise = min(0.35 * short, 6.0, 0.45 * (top - y0))
    if rise < 1.0:
        return None
    eave = top - rise
    m = Mesh()
    wall, roof = np.asarray(wall, float), np.asarray(roof, float)
    walls(m, shapely.geometry.polygon.orient(rect, 1.0), y0, eave, wall)
    ctr = c.mean(axis=0)
    P = lambda xz, y: (float(xz[0]), float(y), float(xz[1]))
    lo = [P(q, eave) for q in c]
    if shape == "pyramidal":
        apex = P(ctr, top)
        for i in range(4):
            a, b = c[i], c[(i + 1) % 4]
            mid = (a + b) / 2 - ctr
            m.tri(lo[i], lo[(i + 1) % 4], apex, roof, out=(mid[0], 1.0, mid[1]))
        return m
    inset = 0.5 * short if shape == "hipped" else 0.0
    axis = e0 / np.linalg.norm(e0)
    m0, m1 = (c[0] + c[3]) / 2 + axis * inset, (c[1] + c[2]) / 2 - axis * inset
    r0, r1 = P(m0, top), P(m1, top)
    across = (c[3] - c[0]) / max(short, 1e-6)
    for (a, b), side in (((0, 1), -across), ((2, 3), across)):
        m.quad(lo[a], lo[b], r1 if a == 0 else r0, r0 if a == 0 else r1, roof, out=(side[0], 1.0, side[1]))
    for (a, b), r, end in (((3, 0), r0, -axis), ((1, 2), r1, axis)):
        m.tri(lo[a], lo[b], r, roof if shape == "hipped" else wall, out=(end[0], 1.0 if shape == "hipped" else 0.0, end[1]))
    return m


def _hipped_any(poly, y0, top, wall, roof):
    """Far stand-in for a pitched roof on a footprint that is not boxy (an L, U or courtyard range, which
    _pitched leaves flat): walls to the eave, then slopes rising from every eave to the footprint's inset by
    half its wing width and a flat cap there, like zone_buildings.hip_roof but with the record's own rise, so
    Princeton's and Yale's Gothic ranges keep their slate from the air. None when it is too thin or too low."""
    thick = 2.0 * poly.area / max(poly.length, 1e-6)       # ~ the narrow width of a wing
    run = min(7.0, 0.48 * thick)
    rise = min(run * 1.2, 6.0, 0.45 * (top - y0))
    if run < 1.5 or rise < 1.0:
        return None
    inner = poly.buffer(-run, join_style="mitre", mitre_limit=2.5)
    band = poly.difference(inner) if not inner.is_empty else poly
    eave = top - rise
    m = Mesh()
    wall, roof = np.asarray(wall, float), np.asarray(roof, float)
    walls(m, shapely.geometry.polygon.orient(poly, 1.0), y0, eave, wall)
    bound = poly.boundary
    for p in getattr(band, "geoms", [band]):
        if p.geom_type != "Polygon" or p.area < 0.05:
            continue
        T = earcut_polygon(p)
        if not len(T):
            continue
        d = shapely.distance(bound, shapely.points(T.reshape(-1, 2))).reshape(T.shape[:2])
        P = np.stack([T[..., 0], eave + rise * np.clip(d / run, 0, 1), T[..., 1]], -1)
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
        bad = n[:, 1] < 0
        P[bad] = P[bad][:, [0, 2, 1]]
        m.add_arrays(P, roof)
    for p in getattr(inner, "geoms", [inner]):
        if p.geom_type == "Polygon" and not p.is_empty:
            flat_roof(m, shapely.geometry.polygon.orient(p, 1.0), top, roof * 0.97)
    return m


def _simplify(p, tol, box_it):
    if box_it:
        q = p.minimum_rotated_rectangle
        return q if q.geom_type == "Polygon" else None
    q = p.simplify(tol, preserve_topology=False)
    if q.is_empty or not q.is_valid or q.geom_type != "Polygon" or q.area < 0.6 * p.area:
        q = p.minimum_rotated_rectangle
    if len(q.interiors) and tol >= 3.0:
        q = Polygon(q.exterior)
    return q if q.geom_type == "Polygon" else None


def roof_landmark(rec):
    """A landmark whose decoration is only a front piece (a classical portico), not its crown: its far stand-in keeps
    the body's own pitched roof to the crown height (USC's Shrine Auditorium hip, 23 -> 31 m, was a flat 23 m box)."""
    return ((rec.get("landmark") or {}).get("type") == "classical_portico" and rec.get("finish") is not None
            and rec.get("roof") in PITCHED)


def far_building(rec, tol=1.5, box_it=False, deco_cap=None):
    """-> (P, C) far stand-in for a build_zone building record. deco_cap: a landmark's crown faces kept, in place of
    its `far_decoration_max` (fit_far, a chunk over its far cap)."""
    if rec.get("far") is not None:
        return rec["far"]
    st = rec["st"]
    mix = 0.15 if rec["level"] >= 1 else 0.0
    wall = st.wall * (1 - mix) + st.window * mix
    m = Mesh()
    decoration = rec.get("decoration") if rec.get("landmark") else None
    lm_params = (rec.get("landmark") or {}).get("parameters") or {}
    far_cap = int(lm_params.get("far_decoration_max", FAR_DECORATION_MAX))
    if deco_cap is not None:
        far_cap = min(far_cap, int(deco_cap))
    if decoration is not None and not len(decoration[0]):
        decoration = None
    elif decoration is not None and len(decoration[0]) > far_cap:
        # too detailed for the far set: keep its largest faces (dome bands, attic, porch slabs, steps); small
        # facets (column sides, capitals) vanish in the fog anyway
        P0 = np.asarray(decoration[0], float).reshape(-1, 3, 3)
        area = np.linalg.norm(np.cross(P0[:, 1] - P0[:, 0], P0[:, 2] - P0[:, 0]), axis=1)
        above = lm_params.get("far_keep_above_m")
        if above is not None:
            # opt-in: a small crown on the skyline (Nassau Hall's cupola: many small faces, the landmark's
            # silhouette from across the green) is kept whole first, then the largest of the rest
            area = area + 1e9 * (P0[:, :, 1].min(axis=1) >= rec["base_y"] + float(above))
        keep = np.sort(np.argsort(-area, kind="stable")[:far_cap])
        decoration = (decoration[0][keep], decoration[1][keep])
    hidden = rec.get("hidden_far") or {}
    for pi, (p, top) in enumerate(zip(rec["parts"], rec.get("walks") or [rec["top_y"]] * len(rec["parts"]))):
        q = _simplify(p, tol, box_it)
        if q is None:
            continue
        keeps_roof = roof_landmark(rec)
        y1 = max(top if decoration is not None and not keeps_roof else rec.get("crown_top", top), rec["base_y"] + 2.5)
        pitched = rec.get("finish") is not None and rec.get("roof") in PITCHED and (not rec.get("landmark") or keeps_roof)
        pm = _pitched(q, rec["base_y"], y1, wall, rec["roof_col"], rec.get("roof")) if pitched else None
        shell = q if pm is None else q.minimum_rotated_rectangle
        if pm is None and pitched and rec.get("roof") in ("gabled", "hipped") and not box_it:
            pm = _hipped_any(q, rec["base_y"], y1, wall, rec["roof_col"])
        pm = pm if pm is not None else _extrude(q, rec["base_y"], y1, wall, rec["roof_col"])
        if hidden.get(pi) is not None:          # party walls (build_zone.party_walls)
            P0, C0, T0 = pm.arrays()
            # the stand-ins are simplified (tol), so a shared wall can sit up to ~tol off the neighbour's outline
            keep = ~hidden_wall_mask(P0, shell, hidden[pi].buffer(min(1.5, max(tol, 0.5)) if not box_it else 1.5))
            pm = Mesh()
            pm.add_arrays(P0[keep], C0[keep], T0[keep])
        m.extend(pm)
    P, C = m.bake()
    if decoration is not None:   # the body stops at its eave and keeps the real crown (dome, towers), not a box to the top
        P, C = np.concatenate([P, decoration[0]]), np.concatenate([C, decoration[1]])
    return P, C


def landmark_standin(chunk_box, cols, P, C):
    """Landmark footprints (ring, top_m) clipped to the chunk, coloured from the landmark tris P/C."""
    if not len(P):
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ln = np.linalg.norm(n, axis=1) + 1e-12
    ny = n[:, 1] / ln
    rgb = _abgr_to_rgb(C).mean(axis=1)
    area = 0.5 * ln
    up, side = ny > 0.5, np.abs(ny) < 0.3
    roof = (rgb[up] * area[up, None]).sum(0) / max(area[up].sum(), 1e-9) if up.any() else rgb.mean(0)
    wall = (rgb[side] * area[side, None]).sum(0) / max(area[side].sum(), 1e-9) if side.any() else rgb.mean(0)
    # undo the baked shading roughly (stand-ins get re-lit)
    roof, wall = np.clip(roof / 0.9, 0, 1), np.clip(wall / 0.8, 0, 1)
    ymin = float(P[..., 1].min())
    m = Mesh()
    for ring, top in cols:
        poly = ring if isinstance(ring, Polygon) else Polygon(ring)
        if not poly.is_valid:
            poly = poly.buffer(0)
        g = poly.intersection(chunk_box)
        for p in (g.geoms if hasattr(g, "geoms") else [g]):
            if p.geom_type != "Polygon" or p.area < 4:
                continue
            q = p.simplify(1.0, preserve_topology=True)
            if q.is_empty or q.geom_type != "Polygon":
                continue
            t = top if top > ymin + 1.0 else ymin + 6.0
            m.extend(_extrude(q, ymin - 0.3, t, wall, roof))
    return m.bake()


_KIND_RGB = {}


def kind_rgb(kind):
    """Average canopy colour (lit) of a tree template, for its far blobs."""
    if kind not in _KIND_RGB:
        from models import trees
        try:
            P, C = trees.templates(kind)[0]
        except Exception:
            P, C = trees.templates("broadleaf")[0]
        cen = P.mean(axis=1)
        sel = cen[:, 1] > 0.45
        rgb = _abgr_to_rgb(C).mean(axis=1)
        _KIND_RGB[kind] = (rgb[sel] if sel.any() else rgb).mean(0)
    return _KIND_RGB[kind]


def _blob(x, y, z, r, h0, h1, rgb, phase=0.0):
    """Grounded, rounded canopy mass from y=h0 to h1, radius r: three triangular rings alternating by
    60 deg (0.8 r just above the ground, r at 52%, 0.6 r at 90%) and a flat cap = 6 + 6 + 1 = 13 tris.
    Its silhouette is a rounded hexagon from every side (no diamond tips); darker underneath, lit
    from the top. It never floats."""
    H = h1 - h0

    N = 3

    def ring(rr, yy, ph):
        return [(x + rr * math.cos(a), h0 + yy * H, z + rr * math.sin(a)) for a in np.arange(N) * 2 * math.pi / N + ph]
    lo, mid, hi = ring(0.8 * r, 0.06, phase), ring(r, 0.52, phase + math.pi / N), ring(0.6 * r, 0.9, phase)
    dark, midc, lit = rgb * 0.68, rgb * 0.92, rgb * 1.05
    tris, cols = [], []

    def band(A, B, ca, cb):
        # A ring at 0 deg offset, B ring at +45: B[k] sits between A[k] and A[k+1]
        for k in range(N):
            tris.append([A[k], A[(k + 1) % N], B[k]]); cols.append([ca, ca, cb])
            tris.append([B[(k - 1) % N], A[k], B[k]]); cols.append([cb, ca, cb])
    band(lo, mid, dark, midc)
    band(hi, mid, lit, midc)
    tris.append([hi[0], hi[1], hi[2]]); cols.append([lit] * 3)
    P = np.asarray(tris, float)
    Cc = np.asarray(cols, float)
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    cen = P.mean(axis=1) - np.array([x, h0 + 0.45 * H, z])
    bad = np.einsum("ij,ij->i", n, cen) < 0
    P[bad] = P[bad][:, [0, 2, 1]]
    Cc[bad] = Cc[bad][:, [0, 2, 1]]
    s = shade(P)
    return P, pack_abgr(np.clip(Cc * s[:, None, None], 0, 1))


def tree_blobs(pts, cell, tint=None):
    """pts: [(x, y, z, height, width, kind)] -> (P, C) one blob per occupied grid cell. tint: rgb multiplier on
    every canopy colour (campus style `canopy_tint`, as on its near trees)."""
    if not pts:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    A = np.array([(p[0], p[1], p[2], p[3], p[4]) for p in pts], float)
    kinds = [p[5] for p in pts]
    key = np.floor(A[:, 0] / cell).astype(np.int64) * 100003 + np.floor(A[:, 2] / cell).astype(np.int64)
    Ps, Cs = [], []
    for k in np.unique(key):
        sel = np.nonzero(key == k)[0]
        a = A[sel]
        x, z = a[:, 0].mean(), a[:, 2].mean()
        spread = math.sqrt(((a[:, 0] - x) ** 2 + (a[:, 2] - z) ** 2).mean()) if len(a) > 1 else 0.0
        crown = (a[:, 3] * a[:, 4]).mean() * 0.35
        r = min(cell * 0.75, spread + crown)
        if len(a) >= 3:
            r = max(r, cell * 0.6)               # neighbouring cluster masses overlap into a tree line
        # ... but a mass never reaches more than 8 m past its trunks (stays near its own chunk)
        r = min(r, min(x - a[:, 0].min(), a[:, 0].max() - x, z - a[:, 2].min(), a[:, 2].max() - z) + 8.0)
        y = a[:, 1].min()
        h = a[:, 3].mean()
        rgb = np.mean([kind_rgb(kinds[i]) for i in sel], axis=0)
        if tint is not None:
            rgb = rgb * np.asarray(tint, float)
        # a cluster spread over a big cell reads as a wide, not a tall, mass
        P, C = _blob(x, y - 0.3, z, r, y - 0.3, y + h * 0.88, rgb, phase=(k % 7) * 0.2)
        Ps.append(P); Cs.append(C)
    return np.concatenate(Ps), np.concatenate(Cs)


def fit_far(recs, fixed, tree_pts, cap, min_cell=0.0, max_cell=None, max_palms=None, canopy_tint=None):
    """Choose stand-ins for one chunk under `cap` triangles. min_cell: smallest tree-blob cell (m)
    to try (zone `far_tree_cell_m`, a pak-size lever). max_palms: most palm silhouettes (the rest join the blobs;
    the GE-critical bench views keep their far tree triangles down).
    recs: building records; fixed: [(P, C)] that must stay (landmark stand-ins).
    -> (building (P, C) list, tree (P, C), steps)"""
    nfix = sum(len(P) for P, _ in fixed)
    steps = []
    best = None
    for tol, box_it in [(t, False) for t in FAR_TOLS] + [(0, True)]:
        parts = [(r, far_building(r, tol, box_it)) for r in recs]
        n = nfix + sum(len(P) for _, (P, _) in parts)
        best = parts
        if n <= cap:
            break
        steps.append(f"tol{tol}" if not box_it else "box")
    parts = best
    n = nfix + sum(len(P) for _, (P, _) in parts)
    if n > cap:
        # drop the smallest buildings from the far set (never the home)
        def size(i):
            rec, (P, _) = parts[i]
            area = sum(p.area for p in rec["parts"])
            if rec.get("lidar") and len(P):
                # a LiDAR shell is ranked by its silhouette, so a slender tower (Hoover) outlasts low sheds
                return math.sqrt(area) * float(np.ptp(P[..., 1]))
            return area
        order = sorted(range(len(parts)), key=lambda i: (bool(parts[i][0].get("landmark")), size(i)))
        keep = set(range(len(parts)))
        for i in order:
            if n <= cap:
                break
            if parts[i][0].get("home") or parts[i][0].get("landmark"):
                continue
            keep.discard(i)
            n -= len(parts[i][1][0])
        # only landmarks left: trim their crowns together (largest faces kept) before dropping any of them. One
        # crown at the default far_decoration_max (360) plus its body can be the whole chunk's far budget, and the
        # landmark then vanished past the near range (Ohio State's Thompson Library, Columbia's St. Paul's)
        crowned = [i for i in sorted(keep) if parts[i][0].get("landmark") and parts[i][0].get("far") is None
                   and parts[i][0].get("decoration") is not None and len(parts[i][0]["decoration"][0])]
        for k in FAR_DECORATION_STEPS if n > cap and crowned else ():
            for i in crowned:
                rec, (P, _) = parts[i]
                P2, C2 = far_building(rec, tol, box_it, deco_cap=k)
                if len(P2) < len(P):
                    parts[i] = (rec, (P2, C2))
                    n += len(P2) - len(P)
            steps.append(f"crown{k}")
            if n <= cap:
                break
        for i in order:
            if n <= cap:
                break
            if parts[i][0].get("home") or i not in keep:
                continue
            keep.discard(i)
            n -= len(parts[i][1][0])
        parts = [parts[i] for i in sorted(keep)]
        steps.append("drop_small")
    bld = [pc for _, pc in parts]
    budget = cap - n
    tp = (np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32))
    palms_far = None
    if tree_pts and any(p[5] in PALM_KINDS for p in tree_pts):
        # palms keep their own pole-and-head silhouette (Palm Drive from the arrival view), tallest first, within
        # half the tree budget; the rest join the canopy blobs
        palms = sorted((p for p in tree_pts if p[5] in PALM_KINDS), key=lambda p: -p[3])
        k = min(len(palms), max(0, budget // 2) // PALM_FAR_TRIS)
        if max_palms is not None:
            k = min(k, int(max_palms))
        if k:
            palms_far = palm_stand_ins(palms[:k])
            budget -= len(palms_far[0])
            tree_pts = [p for p in tree_pts if p[5] not in PALM_KINDS] + palms[k:]
            if len(palms) > k:
                steps.append("palms_cut")
    if tree_pts and budget >= BLOB_TRIS:
        cells = [c for c in BLOB_CELLS if c >= min_cell and (max_cell is None or c <= max_cell)]
        for cell in cells or BLOB_CELLS[-1:]:
            tp = tree_blobs(tree_pts, cell, canopy_tint)
            if len(tp[0]) <= budget:
                break
        if len(tp[0]) > budget:
            # keep the biggest masses (max_cell: campuses never merge into one 128 m canopy sheet)
            n = len(tp[0]) // BLOB_TRIS
            B = tp[0].reshape(n, BLOB_TRIS, 3, 3)
            size = np.ptp(B[..., 0].reshape(n, -1), axis=1) * np.ptp(B[..., 2].reshape(n, -1), axis=1)
            keep = np.sort(np.argsort(-size, kind="stable")[:budget // BLOB_TRIS])
            tp = (B[keep].reshape(-1, 3, 3), tp[1].reshape(n, BLOB_TRIS, *tp[1].shape[1:])[keep].reshape(-1, *tp[1].shape[1:]))
            steps.append("blobs_cut")
    if palms_far is not None:
        tp = (np.concatenate([tp[0], palms_far[0]]), np.concatenate([tp[1], palms_far[1]]))
    return bld, tp, steps


PALM_KINDS = {"palm", "canary_palm", "fan_palm"}
PALM_FAR_TRIS = 11


def palm_stand_ins(pts):
    """[(x, y, z, height, width, kind)] palms -> (P, C): one 11-tri pole-and-head (trees.palm_far) each; width is
    the tree_pts blob width (crown radius = h * width * 0.35)."""
    from models import trees
    Ps, Cs = [], []
    for i, (x, y, z, h, w, kind) in enumerate(pts):
        ws = min(1.4, max(0.3, w * 0.7 / 0.55))
        P, C = trees.instance("palm_far", x, y - 0.2, z, h, ws, i)
        Ps.append(P)
        Cs.append(C)
    return np.concatenate(Ps), np.concatenate(Cs)
