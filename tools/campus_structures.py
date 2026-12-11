"""Campus structures OSM has no building for: gates, an amphitheatre's seating, a hillside letter, fountains,
memorials. Listed per campus in tools/campuses/<id>.yaml:

    structures:
      - {name: "Sather Gate", type: gate, at: {lat: 37.87023, lon: -122.25951}, yaw_deg: 0,
         parameters: {width_m: 12, height_m: 9}}

`at` is the centre (an amphitheatre's: the stage front), yaw_deg turns the model (0 = it faces +z, south; for
an amphitheatre the seating rises away from the stage toward -z when yaw is 0). Facts (sizes, colours) come
from public descriptions and the survey notes in .orchestrator/ref/sim-survey/SURVEY.md; the geometry is our
own low-poly build from models/prims.py.
"""
import math

import numpy as np
from shapely.geometry import Point, box as sbox
from shapely import affinity

from models import prims, props
from zone_common import Mesh, hexrgb

TYPES = {"gate", "amphitheatre", "hill_letter", "fountain", "memorial", "statue", "model"}


def _c(params, key, default):
    return hexrgb(params.get(key, default))


def gate(p):
    """Granite piers with a bronze arch between them (Sather Gate: two big piers, two side piers)."""
    m, cols = Mesh(), []
    w, h, d = float(p.get("width_m", 12)), float(p.get("height_m", 9)), float(p.get("depth_m", 2.2))
    stone, metal = _c(p, "stone_colour", "#D8D2C4"), _c(p, "metal_colour", "#4F5A4C")
    span = w * 0.42
    for x, pw, ph in ((-span / 2 - 0.9, 1.8, h * 0.62), (span / 2 + 0.9, 1.8, h * 0.62),
                      (-w / 2 + 0.6, 1.2, h * 0.38), (w / 2 - 0.6, 1.2, h * 0.38)):
        prims.box(m, x, 0, pw, d, 0, ph, stone)
        prims.box(m, x, 0, pw + 0.3, d + 0.3, ph, ph + 0.35, stone * 1.06)
        cols.append((sbox(x - pw / 2, -d / 2, x + pw / 2, d / 2), ph + 0.35))
    # the arch: a bronze frame spanning the central opening, rising to the crown
    n, base = 10, h * 0.62
    pts = [(-span / 2 + span * k / n, base + (h - base) * math.sin(math.pi * k / n)) for k in range(n + 1)]
    for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:]):
        m.quad((xa, ya, -0.15), (xb, yb, -0.15), (xb, yb + 0.45, -0.15), (xa, ya + 0.45, -0.15), metal, out=(0, 0, -1))
        m.quad((xb, yb, 0.15), (xa, ya, 0.15), (xa, ya + 0.45, 0.15), (xb, yb + 0.45, 0.15), metal, out=(0, 0, 1))
        m.quad((xa, ya + 0.45, -0.15), (xb, yb + 0.45, -0.15), (xb, yb + 0.45, 0.15), (xa, ya + 0.45, 0.15), metal, out=(0, 1, 0))
    prims.box(m, 0, 0, span, 0.3, base - 0.5, base, metal)           # the lintel bar with the name panel
    for k in range(1, 6):                                            # open grille uprights
        x = -span / 2 + span * k / 6
        prims.box(m, x, 0, 0.12, 0.12, base, base + (h - base) * math.sin(math.pi * k / 6) * 0.95, metal)
    return m, cols


def amphitheatre(p, ground):
    """Concentric stepped seating on the hillside, opening toward the stage (+z at yaw 0 is the stage)."""
    m, cols = Mesh(), []
    r0, r1 = float(p.get("inner_radius_m", 14)), float(p.get("outer_radius_m", 46))
    arc = math.radians(float(p.get("arc_deg", 200)))
    tiers = max(3, min(24, int(p.get("tiers", 16))))
    rise = float(p.get("rise_m", 14))
    seat, aisle = _c(p, "colour", "#CFC8B8"), _c(p, "riser_colour", "#B8B0A0")
    seg = 18
    a0 = math.pi / 2 + arc / 2         # centred on -z (away from the stage)
    for t in range(tiers):
        ra, rb = r0 + (r1 - r0) * t / tiers, r0 + (r1 - r0) * (t + 1) / tiers
        ya, yb = rise * t / tiers, rise * (t + 1) / tiers
        for k in range(seg):
            u0, u1 = a0 + arc * k / seg, a0 + arc * (k + 1) / seg
            pa = (math.cos(u0), -math.sin(u0))
            pb = (math.cos(u1), -math.sin(u1))
            # tread at yb from ra to rb, riser at ra from ya to yb
            m.quad((pa[0] * ra, yb, pa[1] * ra), (pa[0] * rb, yb, pa[1] * rb), (pb[0] * rb, yb, pb[1] * rb),
                   (pb[0] * ra, yb, pb[1] * ra), seat, out=(0, 1, 0))
            m.quad((pa[0] * ra, ya, pa[1] * ra), (pa[0] * ra, yb, pa[1] * ra), (pb[0] * ra, yb, pb[1] * ra),
                   (pb[0] * ra, ya, pb[1] * ra), aisle, out=(-(pa[0] + pb[0]), 0, -(pa[1] + pb[1])))
    ring = [(math.cos(a0 + arc * k / seg) * r, -math.sin(a0 + arc * k / seg) * r) for r in (r1,) for k in range(seg + 1)]
    inner = [(math.cos(a0 + arc * k / seg) * r0, -math.sin(a0 + arc * k / seg) * r0) for k in range(seg, -1, -1)]
    # the back wall closes the top tier against the slope
    for (xa, za), (xb, zb) in zip(ring[:-1], ring[1:]):
        m.quad((xa, rise, za), (xb, rise, zb), (xb, rise + 1.1, zb), (xa, rise + 1.1, za), aisle, out=(xa + xb, 0, za + zb))
        m.quad((xa, rise + 1.1, za), (xb, rise + 1.1, zb), (xb * 1.02, rise + 1.1, zb * 1.02), (xa * 1.02, rise + 1.1, za * 1.02), seat, out=(0, 1, 0))
    return m, []                       # walkable treads: no blocking collider


def hill_letter(p, ground, ox, oz, yaw):
    """A letter laid on the hillside (the Big C): a thick open arc draped on the terrain."""
    m = Mesh()
    size, thick = float(p.get("size_m", 20)), float(p.get("stroke_m", 4.5))
    col = _c(p, "colour", "#E8C24A")
    ro, ri = size / 2, size / 2 - thick
    gap = math.radians(float(p.get("gap_deg", 70)))
    n = 20
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def y_at(x, z):
        return float(ground(ox + x * c - z * s, oz + x * s + z * c)) + 0.35

    for k in range(n):
        u0 = gap / 2 + (2 * math.pi - gap) * k / n
        u1 = gap / 2 + (2 * math.pi - gap) * (k + 1) / n
        pts = [(math.cos(u) * r, math.sin(u) * r) for u, r in ((u0, ri), (u0, ro), (u1, ro), (u1, ri))]
        m.quad(*[(x, y_at(x, z), z) for x, z in pts], col, out=(0, 1, 0), two_sided=True)
    return m, []


def fountain(p):
    """A round (or long) basin with a central pedestal and tiers (Littlefield Fountain: tiered basins)."""
    m, cols = Mesh(), []
    r = float(p.get("radius_m", 10))
    stone, water = _c(p, "colour", "#D9D1C1"), _c(p, "water_colour", "#5E93A8")
    prims.frustum(m, 0, 0, r, r, 0, 0.7, 24, stone, cap=False)
    prims.frustum(m, 0, 0, r - 0.5, r - 0.5, 0.0, 0.55, 24, water, cap=True, cap_col=water)
    tiers = max(1, min(4, int(p.get("tiers", 2))))
    y = 0.55
    for t in range(tiers):
        rr = r * (0.42 - 0.12 * t)
        prims.frustum(m, 0, 0, rr * 0.3, rr * 0.25, y, y + 1.4, 8, stone)
        prims.frustum(m, 0, 0, rr, rr * 0.9, y + 1.4, y + 1.8, 16, stone, cap=True, cap_col=water)
        y += 1.8
    if p.get("sculpture_m"):
        prims.frustum(m, 0, 0, r * 0.12, r * 0.05, y, y + float(p["sculpture_m"]), 6, _c(p, "bronze_colour", "#5C6450"))
    cols.append((Point(0, 0).buffer(r, quad_segs=6), 0.7))
    return m, cols


def memorial(p):
    """Stepped podium, a canopy on corner piers and a tall spire (the Albert Memorial)."""
    m, cols = Mesh(), []
    w, h = float(p.get("podium_m", 40)), float(p.get("height_m", 54))
    stone, gilt, dark = _c(p, "colour", "#CFC6B2"), _c(p, "gilt_colour", "#C9A24A"), _c(p, "roof_colour", "#5A5F66")
    steps = 5
    for k in range(steps):
        s = w * (1 - 0.09 * k)
        prims.box(m, 0, 0, s, s, 0.6 * k, 0.6 * (k + 1), stone * (1 - 0.02 * k))
    y0 = 0.6 * steps
    cw = w * 0.32
    ch = y0 + h * 0.30
    for x in (-cw / 2, cw / 2):
        for z in (-cw / 2, cw / 2):
            prims.box(m, x, z, cw * 0.18, cw * 0.18, y0, ch, stone)
    prims.box(m, 0, 0, cw * 1.08, cw * 1.08, ch, ch + h * 0.08, stone)
    prims.gable(m, -cw * 0.54, cw * 0.54, -cw * 0.54, cw * 0.54, ch + h * 0.08, ch + h * 0.17, stone, dark)
    prims.gable(m, -cw * 0.54, cw * 0.54, -cw * 0.54, cw * 0.54, ch + h * 0.08, ch + h * 0.17, stone, dark, ridge_axis="x")
    prims.frustum(m, 0, 0, cw * 0.30, cw * 0.18, ch + h * 0.17, h * 0.80, 8, dark)
    prims.frustum(m, 0, 0, cw * 0.18, 0.0, h * 0.80, h, 8, gilt)
    prims.box(m, 0, 0, cw * 0.30, cw * 0.30, y0, y0 + 4.2, gilt)       # the seated figure, as a gilt block
    cols.append((sbox(-w / 2, -w / 2, w / 2, w / 2), y0))
    return m, cols

def statue(p):
    """A figure on a stepped plinth (Alma Mater, a founder's statue): bronze figure as a tapered block + head."""
    m, cols = Mesh(), []
    pw, ph = float(p.get("plinth_w_m", 2.4)), float(p.get("plinth_m", 1.8))
    fh = float(p.get("figure_m", 2.6))
    stone, bronze = _c(p, "plinth_colour", "#BDB5A6"), _c(p, "colour", "#5E5C46")
    prims.box(m, 0, 0, pw * 1.5, pw * 1.5, 0, 0.4, stone * 0.95)
    prims.box(m, 0, 0, pw, pw, 0.4, ph, stone)
    if p.get("seated", True):
        prims.box(m, 0, 0.1, pw * 0.7, pw * 0.75, ph, ph + fh * 0.45, bronze)                 # throne + lap
        prims.frustum(m, 0, 0.2, pw * 0.26, pw * 0.18, ph + fh * 0.45, ph + fh * 0.85, 6, bronze)
    else:
        props.standing_figure(m, ph, fh, bronze)
        cols.append((sbox(-pw * 0.75, -pw * 0.75, pw * 0.75, pw * 0.75), ph))
        return m, cols
    prims.frustum(m, 0, 0.2, pw * 0.11, pw * 0.08, ph + fh * 0.85, ph + fh, 6, bronze)
    cols.append((sbox(-pw * 0.75, -pw * 0.75, pw * 0.75, pw * 0.75), ph))
    return m, cols


def campus_model(p):
    """`parameters.model: "<campus>.<name>"` -> STRUCTURES[name](parameters) in tools/models/campus_<campus>.py,
    returning (Mesh in local metres, [(shapely polygon, top_m)])."""
    import importlib

    campus, _, key = str(p["model"]).partition(".")
    module = importlib.import_module(f"models.campus_{campus.replace('-', '_')}")
    return module.STRUCTURES[key](p)


# ------------------------------------------------------------ far stand-ins (lod 2)
# A structure's far mesh keeps its silhouette in a few dozen triangles: a gate's posts and lintel, the Big C's
# slab, a fountain's basin and jet, a memorial's spire to its full height. build() places it with the near model
# and build_zone draws it past the near range in place of the old box over the colliders (which a gate, a hill
# letter or a fountain jet left empty or a stub: the Albert Memorial stood 21.6 of its 54 m).
FAR_MAX_TRIS = 72


def _pyramid(m, cx, cz, r, y0, y1, n, colour):
    """n-sided pyramid: n triangles, no degenerate halves."""
    pts = prims.ngon(cx, cz, r, n, math.pi / n)
    for k in range(n):
        (ax, az), (bx, bz) = pts[k], pts[(k + 1) % n]
        m.tri((ax, y0, az), (bx, y0, bz), (cx, y1, cz), colour, out=((ax + bx) / 2 - cx, 0.3, (az + bz) / 2 - cz))


def _disc(m, cx, cz, r, y, n, colour):
    pts = prims.ngon(cx, cz, r, n, math.pi / n)
    for k in range(1, n - 1):
        m.tri((pts[0][0], y, pts[0][1]), (pts[k][0], y, pts[k][1]), (pts[k + 1][0], y, pts[k + 1][1]), colour,
              out=(0, 1, 0))


def posts_lintel_far(posts, lintel=None, arch=None, stone=None, metal=None):
    """Far gate: posts [(x, width, depth, top)], a lintel (x0, x1, y0, y1, depth) and an arch band
    (x0, x1, y_spring, y_crown, thickness), all in the gate's local frame (gate line along x)."""
    m = Mesh()
    for x, w, d, top in posts:
        prims.box(m, x, 0, w, d, 0, top, stone)
    if lintel is not None:
        x0, x1, y0, y1, d = lintel
        prims.box(m, (x0 + x1) / 2, 0, x1 - x0, d, y0, y1, metal if metal is not None else stone)
    if arch is not None:
        x0, x1, ys, yc, t = arch
        n = 4
        pts = [(x0 + (x1 - x0) * k / n, ys + (yc - ys) * math.sin(math.pi * k / n)) for k in range(n + 1)]
        for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:]):
            m.quad((xa, ya, 0), (xb, yb, 0), (xb, yb + t, 0), (xa, ya + t, 0), metal if metal is not None else stone,
                   two_sided=True)
    return m


def gate_far(p):
    """The gate() piers to their cap tops, the lintel bar and the arch's crown line (58 tris)."""
    w, h, d = float(p.get("width_m", 12)), float(p.get("height_m", 9)), float(p.get("depth_m", 2.2))
    stone, metal = _c(p, "stone_colour", "#D8D2C4"), _c(p, "metal_colour", "#4F5A4C")
    span, base = w * 0.42, h * 0.62
    posts = [(-span / 2 - 0.9, 1.8, d, h * 0.62 + 0.35), (span / 2 + 0.9, 1.8, d, h * 0.62 + 0.35),
             (-w / 2 + 0.6, 1.2, d, h * 0.38 + 0.35), (w / 2 - 0.6, 1.2, d, h * 0.38 + 0.35)]
    return posts_lintel_far(posts, (-span / 2, span / 2, base - 0.5, base, 0.3), (-span / 2, span / 2, base, h, 0.45),
                            stone, metal)


def hill_letter_far(p, ground, ox, oz, yaw, far_ground=None):
    """The Big C as a 6-segment slab on the slope (12 tris), lifted over both the near terrain and the 32 m far
    terrain it is drawn with (the coarse grid cuts under a convex hillside)."""
    m = Mesh()
    size, thick = float(p.get("size_m", 20)), float(p.get("stroke_m", 4.5))
    col = _c(p, "colour", "#E8C24A")
    ro, ri = size / 2, size / 2 - thick
    gap = math.radians(float(p.get("gap_deg", 70)))
    n = 6
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def y_at(x, z):
        wx, wz = ox + x * c - z * s, oz + x * s + z * c
        y = float(ground(wx, wz))
        if far_ground is not None:
            y = max(y, float(far_ground(wx, wz)))
        return y + 0.4

    for k in range(n):
        u0 = gap / 2 + (2 * math.pi - gap) * k / n
        u1 = gap / 2 + (2 * math.pi - gap) * (k + 1) / n
        pts = [(math.cos(u) * r, math.sin(u) * r) for u, r in ((u0, ri), (u0, ro), (u1, ro), (u1, ri))]
        m.quad(*[(x, y_at(x, z), z) for x, z in pts], col, out=(0, 1, 0), two_sided=True)
    return m


def fountain_far(p):
    """Basin wall and water (22 tris) and the tiered column to its top as one jet (8 tris)."""
    m = Mesh()
    r = float(p.get("radius_m", 10))
    stone, water = _c(p, "colour", "#D9D1C1"), _c(p, "water_colour", "#5E93A8")
    prims.frustum(m, 0, 0, r, r, 0, 0.7, 8, stone, cap=False)
    _disc(m, 0, 0, r - 0.4, 0.55, 8, water)
    tiers = max(1, min(4, int(p.get("tiers", 2))))
    top = 0.55 + 1.8 * tiers + float(p.get("sculpture_m") or 0.0)
    prims.frustum(m, 0, 0, r * 0.14, r * 0.06, 0.55, top - 0.4, 4, stone, cap=False)
    _pyramid(m, 0, 0, r * 0.06, top - 0.4, top, 4, stone)
    return m


def memorial_far(p):
    """Podium, canopy block, crossed gables and the spire to the full height_m (48 tris)."""
    m = Mesh()
    w, h = float(p.get("podium_m", 40)), float(p.get("height_m", 54))
    stone, gilt, dark = _c(p, "colour", "#CFC6B2"), _c(p, "gilt_colour", "#C9A24A"), _c(p, "roof_colour", "#5A5F66")
    y0 = 0.6 * 5
    cw = w * 0.32
    ch = y0 + h * 0.30
    prims.box(m, 0, 0, w * 0.82, w * 0.82, 0, y0, stone)
    prims.box(m, 0, 0, cw * 1.08, cw * 1.08, y0, ch + h * 0.08, stone)
    for axis in ("z", "x"):
        prims.gable(m, -cw * 0.54, cw * 0.54, -cw * 0.54, cw * 0.54, ch + h * 0.08, ch + h * 0.17, stone, dark,
                    ridge_axis=axis, gable_ends=False)
    prims.frustum(m, 0, 0, cw * 0.30, cw * 0.18, ch + h * 0.17, h * 0.80, 6, dark, cap=False)
    _pyramid(m, 0, 0, cw * 0.18, h * 0.80, h, 6, gilt)
    return m


def build(specs, T, proj, log=print):
    """-> [{key, mesh, colliders, remove_ids, report}] placed in zone coordinates (build_zone landmark list)."""
    out = []
    try:                       # the 32 m far terrain the far stand-ins stand on (build_zone FAR_TERRAIN_M)
        far_ground = T.with_mesh_cell(32.0).y_at if specs else None
    except Exception:
        far_ground = None
    for spec in specs or []:
        kind = spec["type"]
        if kind not in TYPES:
            raise ValueError(f"unknown structure type {kind!r}")
        at = spec["at"]
        ox, oz = (float(v) for v in proj.fwd(float(at["lat"]), float(at["lon"])))
        p = dict(spec.get("parameters") or {})
        gy = float(T.y_at(ox, oz))
        if kind == "amphitheatre" and spec.get("yaw_deg", "uphill") == "uphill":
            r = float(p.get("outer_radius_m", 46)) * 0.8     # the seating climbs the slope behind the stage
            yaw = max(range(0, 360, 10), key=lambda a: float(T.y_at(ox + math.sin(math.radians(a)) * r,
                                                                   oz - math.cos(math.radians(a)) * r)))
            back = float(T.y_at(ox + math.sin(math.radians(yaw)) * r / 0.8, oz - math.cos(math.radians(yaw)) * r / 0.8))
            p.setdefault("rise_m", max(4.0, back - gy + 0.8))
        else:
            yaw = float(spec.get("yaw_deg", 0))
        if kind == "gate":
            m, cols = gate(p)
        elif kind == "amphitheatre":
            m, cols = amphitheatre(p, T.y_at)
            gy -= float(p.get("sink_m", 0.4))
        elif kind == "hill_letter":
            m, cols = hill_letter(p, T.y_at, ox, oz, yaw)
            fm = hill_letter_far(p, T.y_at, ox, oz, yaw, far_ground).transformed(yaw_deg=yaw, tx=ox, tz=oz)
            out.append({"key": spec.get("key") or spec["name"], "mesh": m.transformed(yaw_deg=yaw, tx=ox, tz=oz),
                        "colliders": [], "remove_ids": [], "far": _far_item(fm, []),
                        "report": {"name": spec["name"], "type": kind, "x": round(ox, 1), "z": round(oz, 1),
                                   "far_tris": len(fm.arrays()[0])}})
            continue
        elif kind == "fountain":
            m, cols = fountain(p)
        elif kind == "statue":
            m, cols = statue(p)
        elif kind == "model":
            m, cols = campus_model(p)
        else:
            m, cols = memorial(p)
        placed = [(affinity.translate(affinity.rotate(g, yaw, origin=(0, 0)), ox, oz), gy + top)
                  for g, top in cols if top is not None]
        item = {"key": spec.get("key") or spec["name"], "mesh": m.transformed(yaw_deg=yaw, tx=ox, ty=gy, tz=oz),
                "colliders": placed, "remove_ids": [],
                "report": {"name": spec["name"], "type": kind, "x": round(ox, 1), "z": round(oz, 1),
                           "tris": len(m.arrays()[0])}}
        far_local = FAR_BUILDERS[kind](p) if kind in FAR_BUILDERS else getattr(m, "far", None)
        if far_local is not None and len(far_local.arrays()[0]):
            fm = far_local.transformed(yaw_deg=yaw, tx=ox, ty=gy, tz=oz)
            item["far"] = _far_item(fm, placed)
            item["report"]["far_tris"] = len(fm.arrays()[0])
        glow = getattr(m, "night_glow", None)        # models.campus_kit.night(): emissive overlay + light points
        if glow is not None:
            item["glow"] = glow.transformed(yaw_deg=yaw, tx=ox, ty=gy, tz=oz)
        if getattr(m, "night_lights", None):
            c, s_ = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
            item["lights"] = [(k, ox + x * c - z * s_, gy + y, oz + x * s_ + z * c, gy) for k, x, y, z in m.night_lights]
        out.append(item)
        log(f"structure {spec['name']} ({kind}) at {ox:.0f},{oz:.0f}")
    return out


FAR_BUILDERS = {"gate": gate_far, "fountain": fountain_far, "memorial": memorial_far}


def _far_item(fm, placed):
    """(footprint, far Mesh) for build_zone's HERO_FAR: the footprint covers the far mesh and the colliders, so
    landmark_standin leaves out the old collider boxes there."""
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union

    P = fm.arrays()[0]
    hull = MultiPoint([tuple(v) for v in P.reshape(-1, 3)[:, [0, 2]]]).convex_hull.buffer(0.5)
    return unary_union([hull] + [g.buffer(0.3) for g, _ in placed]), fm
