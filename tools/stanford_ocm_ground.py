"""Stanford ground from the Stanford Open Campus Map (HF Alexanderyue/stanford-open-campus-map, ODbL 1.0 / DbCL 1.0).

Two uses, both behind the zone cfg key `ocm_ground` (build_zone.py hooks):

* `adjust_paint(paint, Z, ...)`: the dataset's ground bundle (ground/ground-bundle-png.glb, traced from imagery)
  is more accurate than OSM where it matters most. The Oval: OSM's "The Oval" fills the whole loop, but the real
  lawn is inset inside the loop road's parking lane. We take the lawn from the bundle's `oval_lawn` surface and
  pave the lane between it and OSM's outline as parking.
* `mask_colours(lc, NX, NZ, Z)`: vegetation/lawn-mask.png (2 m cells: R lawn, G dry grass, B mulch, A leaf
  litter) tints the terrain's landcover colours, so unmapped lawns, mulch beds and leaf litter under the trees
  read on the ground. Paint (OSM lawns, paths, roads) still draws over it.

Path widths: we compared the bundle's paths with ours on the Oval and the Main Quad (S5 notes in
.orchestrator/ref/stanford/S5/); OSM's are within a metre there, so the paths stay OSM's.
"""
from pathlib import Path

import numpy as np
import shapely
from shapely.ops import unary_union

import stanford_ocm as O

BUNDLE = O.CACHE / "ground" / "ground-bundle-png.glb"
BUNDLE_NPZ = O.CACHE / "ground" / "ground_tris.npz"
MASK = O.CACHE / "vegetation" / "lawn-mask.png"
MASK_X0, MASK_Z0, MASK_CELL = -2048.0, -2176.0, 2.0          # vegetation/lawn-mask.json
OVAL_BOX = (-20.0, -440.0, 160.0, -150.0)                     # dataset frame, around the Oval loop

# mulch beds are mostly planting seen from eye height (hedges, groundcover): an olive green-brown, not bare bark
MASK_RGB = {"lawn": "#6F9B46", "dry": "#BCA265", "mulch": "#66693F", "litter": "#8F7E52"}
MASK_GAIN = {"lawn": 0.75, "dry": 0.245, "mulch": 0.385, "litter": 0.45}    # dry/mulch olive toned down 30% (walk-QA)
MASK_ALPHA = 0.7                # most of the terrain colour the mask may replace
# dry Lake Lagunita: a golden dry-grass basin, darker and damper (olive brown) in its low centre, mottled
BASIN_GRASS = "#C4A660"
BASIN_GRASS2 = "#A08D50"        # second grass tone for the mottling (greener, darker tussocks)
BASIN_DAMP = "#75683F"
BASIN_LOW_M = 1.5               # the damp centre: ground within this of the basin's low point (5th percentile)
BASIN_EDGE_M = 10.0             # blend into the surrounding ground over this many metres inside the shore
SHORE_PATH_M = 30.0             # footways within this of the basin's shore are its dirt loop trail ...
TRAIL_GROW_M = 0.8              # ... widened to the real ~3 m trail


def bundle_tris(path=BUNDLE, cache=BUNDLE_NPZ):
    """-> (tris (N,3,3) dataset frame, material names (N,)) of the ground bundle (cached as npz)."""
    if cache is not None and Path(cache).is_file() and Path(cache).stat().st_mtime >= Path(path).stat().st_mtime:
        d = np.load(cache)
        return d["tris"], d["names"][d["mat"]]
    g = O.GlbMesh.load(path)
    names = np.array(g.materials)
    if cache is not None:
        np.savez_compressed(cache, tris=g.tris, colour=g.colour, mat=g.mat, names=names)
    return g.tris, names[g.mat]


def surface(tris, names, material, box=None):
    """Union (dataset frame xz) of one bundle material's triangles, optionally inside box (x0, z0, x1, z1)."""
    sel = names == material
    if box is not None:
        c = tris.mean(axis=1)
        sel &= (c[:, 0] >= box[0]) & (c[:, 0] <= box[2]) & (c[:, 2] >= box[1]) & (c[:, 2] <= box[3])
    polys = shapely.polygons(tris[sel][:, :, [0, 2]].astype(np.float64))
    polys = polys[shapely.area(polys) > 1e-4]
    return unary_union(polys).buffer(0.05).buffer(-0.05) if len(polys) else shapely.Polygon()


def to_zone(geom, frame):
    return shapely.transform(geom, lambda a: np.column_stack(frame.xz(a[:, 0], a[:, 1])))


def oval_lawn(frame, tris=None, names=None):
    """The Oval's lawn (zone frame), from the bundle's oval_lawn surface, holes (paths, the S bed) filled: the
    paths and the S still come from OSM paint on top."""
    if tris is None:
        tris, names = bundle_tris()
    g = surface(tris, names, "oval_lawn", OVAL_BOX)
    parts = [shapely.Polygon(p.exterior) for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 200]
    return to_zone(unary_union(parts).buffer(2.5).buffer(-2.5), frame) if parts else None   # close the path gaps


def basin_paint(paint, report, log=print):
    """Dry lake basins draw as terrain colour (basin_colours), not flat lakebed paint; the footways round the
    shore become its dirt loop trail ("path" paint)."""
    beds = [g if g.is_valid else g.buffer(0) for g in paint.get("lakebed", [])]
    if not beds:
        return
    bed = unary_union(beds)
    paint["lakebed"] = []
    shore = bed.boundary.buffer(SHORE_PATH_M)
    trail, keep = [], []
    for g in paint.get("footway", []):
        if g.intersects(shore):
            g = g if g.is_valid else g.buffer(0)
            on = g.intersection(shore).buffer(TRAIL_GROW_M, quad_segs=1)
            trail += [p for p in getattr(on, "geoms", [on]) if p.geom_type == "Polygon"]
            rest = g.difference(shore)
            keep += [p for p in getattr(rest, "geoms", [rest]) if p.geom_type == "Polygon" and p.area > 0.5]
        else:
            keep.append(g)
    paint["footway"] = keep
    paint.setdefault("path", []).extend(trail)
    report["ocm_basin"] = {"basin_m2": round(bed.area), "trail_m2": round(sum(p.area for p in trail))}
    log(f"ocm ground: dry basin {report['ocm_basin']}")


def adjust_paint(paint, Z, report, log=print):
    basin_paint(paint, report, log)
    if not BUNDLE.is_file():
        log(f"ocm ground: {BUNDLE} missing (ground/ground-bundle-png.glb from {O.BASE_URL}); keeping OSM paint")
        return
    frame = O.Frame(Z.proj)
    lawn = oval_lawn(frame)
    if lawn is None or lawn.is_empty:
        log("ocm ground: no oval_lawn surface in the bundle; keeping OSM's Oval")
        return
    old = unary_union([g if g.is_valid else g.buffer(0) for g in paint.get("oval_lawn", [])])
    lane = old.difference(lawn.buffer(0.3)) if not old.is_empty else shapely.Polygon()
    paint["oval_lawn"] = [lawn]
    lane_parts = [p for p in getattr(lane, "geoms", [lane]) if p.geom_type == "Polygon" and p.area > 5]
    paint["parking"] += lane_parts
    report["ocm_ground"] = {"oval_lawn_m2": round(lawn.area), "osm_oval_m2": round(old.area),
                            "oval_lane_m2": round(sum(p.area for p in lane_parts))}
    log(f"ocm ground: {report['ocm_ground']}")


class InverseFrame:
    """Zone (x, z) -> dataset (x, z): the quadratic fit of stanford_ocm.Frame, the other way round."""

    def __init__(self, frame):
        g = np.linspace(-3000, 3000, 25)
        X, Z = np.meshgrid(g, g)
        zx, zz = frame.xz(X.ravel(), Z.ravel())
        A = O.Frame._terms(zx, zz)
        self.M, *_ = np.linalg.lstsq(A, np.column_stack([X.ravel(), Z.ravel()]), rcond=None)

    def xz(self, x, z):
        x, z = np.asarray(x, np.float64), np.asarray(z, np.float64)
        out = O.Frame._terms(x.ravel(), z.ravel()) @ self.M
        return out[:, 0].reshape(x.shape), out[:, 1].reshape(x.shape)


def load_mask(path=MASK):
    from PIL import Image
    with Image.open(path) as im:
        a = np.asarray(im.convert("RGBA"), np.float32) / 255.0
    # 3x3 box blur (6 m): terrain nodes sit 4 m apart
    p = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    return sum(p[i:i + a.shape[0], j:j + a.shape[1]] for i in range(3) for j in range(3)) / 9.0


def basin_colours(lc, NX, NZ, basins, heights):
    """Dry lake basins (zone_style "lakebed" areas: Lake Lagunita): golden dry grass, mottled, with a darker damp
    low centre (by terrain height) and a soft edge into the ground round it. Terrain node colours, no triangles."""
    from zone_common import hexrgb
    import zone_detail
    lc = np.array(lc, copy=True)
    for g in basins:
        g = g if g.is_valid else g.buffer(0)
        x0, z0, x1, z1 = g.bounds
        sel = (NX >= x0) & (NX <= x1) & (NZ >= z0) & (NZ <= z1)
        sel[sel] = shapely.contains_xy(g, NX[sel], NZ[sel])
        if not sel.any():
            continue
        x, z = NX[sel], NZ[sel]
        d = shapely.distance(g.boundary, shapely.points(np.column_stack([x, z])))
        grass = np.where((zone_detail.vnoise(x, z, 16.0, seed=61) + 0.5 * zone_detail.vnoise(x, z, 5.0, seed=67))[:, None] > 0.25,
                         hexrgb(BASIN_GRASS2), hexrgb(BASIN_GRASS))
        col = grass * (1.0 + 0.08 * zone_detail.vnoise(x, z, 30.0, seed=71))[:, None]
        if heights is not None:
            h = np.asarray(heights)[sel]
            low = np.clip(1.0 - (h - np.percentile(h, 5)) / BASIN_LOW_M, 0.0, 1.0)
            low *= np.clip(d / 40.0, 0.0, 1.0) * (0.75 + 0.25 * zone_detail.vnoise(x, z, 24.0, seed=73))
            col = col * (1 - low[:, None]) + hexrgb(BASIN_DAMP) * low[:, None]
        e = np.clip(d / BASIN_EDGE_M, 0.0, 1.0)[:, None]
        lc[sel] = lc[sel] * (1 - e) + np.clip(col, 0, 1) * e
    return lc


def mask_colours(lc, NX, NZ, Z, log=print, basins=(), heights=None):
    """lc (..., 3) landcover rgb at terrain nodes (NX, NZ zone metres) -> tinted by the lawn mask; dry lake
    basins (basins: their polygons, heights: terrain node heights) -> basin_colours."""
    from zone_common import hexrgb
    if basins:
        lc = basin_colours(lc, NX, NZ, basins, heights)
    if not MASK.is_file():
        log(f"ocm ground: {MASK} missing; terrain colours unchanged")
        return lc
    inv = InverseFrame(O.Frame(Z.proj))
    m = load_mask()
    dx, dz = inv.xz(NX, NZ)
    c = np.floor((dx - MASK_X0) / MASK_CELL).astype(np.int64)
    r = np.floor((dz - MASK_Z0) / MASK_CELL).astype(np.int64)
    ok = (c >= 0) & (c < m.shape[1]) & (r >= 0) & (r < m.shape[0])
    f = np.zeros(NX.shape + (4,), np.float32)
    f[ok] = m[r[ok], c[ok]]
    w = f * np.array([MASK_GAIN[k] for k in ("lawn", "dry", "mulch", "litter")], np.float32)
    tot = w.sum(axis=-1, keepdims=True)
    cols = np.array([hexrgb(MASK_RGB[k]) for k in ("lawn", "dry", "mulch", "litter")])
    mix = (w[..., None] * cols).sum(axis=-2) / np.maximum(tot, 1e-6)
    a = np.clip(tot, 0, MASK_ALPHA)
    if basins:                      # the basin keeps its own grass (the mask paints it as bare dry ground)
        inb = np.zeros(NX.shape, bool)
        for g in basins:
            inb |= shapely.contains_xy(g if g.is_valid else g.buffer(0), NX, NZ)
        a = np.where(inb[..., None], 0.0, a)
    return lc * (1 - a) + mix * a
