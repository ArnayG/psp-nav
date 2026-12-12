"""Original parametric campus details fitted to OSM outlines."""
import math

import numpy as np
from shapely.geometry import Point, Polygon

from campus_buildings import axes
from models import prims
from zone_common import Mesh, hexrgb

DARK = hexrgb("#41474B")
IVORY = hexrgb("#F2E5C9")
METAL = hexrgb("#8F713D")

# Fraction of mapped height reserved above the facade for a landmark's crown.
PORTICO_MAX_M = 14.0      # classical_portico: the tallest column order (a tall block keeps a sane portico)

BODY_FRACTION = {
    "clock_tower": 0.74, "bell_tower": 0.75, "gothic_tower": 0.83,
    "dome": 0.58, "chapel": 0.56, "pagoda": 0.47,
    "model": 1.0,      # campus-specific models (tools/models/campus_<id>.py): height_m is the body; the model adds the rest
}


def campus_model(name):
    """`parameters.model: "<campus>.<name>"` -> the builder in tools/models/campus_<campus>.py MODELS."""
    import importlib

    campus, _, key = str(name).partition(".")
    module = importlib.import_module(f"models.campus_{campus.replace('-', '_')}")
    if key not in module.MODELS:
        raise ValueError(f"unknown campus model {name!r}")
    return module.MODELS[key]


def dimensions(poly, params):
    center = poly.representative_point()
    axis, cross = axes(poly)
    yaw = math.degrees(math.atan2(axis[1], axis[0]))
    pts = np.asarray(poly.exterior.coords)
    return (center, float(params.get("width_m", np.ptp(pts @ axis))),
            float(params.get("depth_m", np.ptp(pts @ cross))),
            float(params.get("rotation_deg", yaw)))


def stadium_outline(poly):
    if poly.interiors:
        return poly
    inset = poly.buffer(-max(3, min(18, poly.area / poly.length * 0.55)))
    if inset.geom_type != "Polygon" or inset.is_empty:
        return poly
    return Polygon(poly.exterior, [inset.exterior])



class StadiumRoof:
    def __init__(self, polygon, base, top, parameters):
        self.polygon, self.top = polygon, top
        # rake_start: where the seating starts, as a share of the height (the field wall); the default 0.58 is a
        # raised deck. A low rake (Ohio Stadium 0.12) runs the stands down to the field
        self.eave = base + float(parameters.get("rake_start", 0.58)) * (top - base)
        self.tiers = max(2, min(10, int(parameters.get("tiers", 6))))
        self.rim_wall = bool(parameters.get("rim_wall", False))

    def add(self, mesh, roof_colour, wall_colour):
        stadium_roof(mesh, self.polygon, self.eave, self.top, roof_colour, self.tiers,
                     rim_colour=wall_colour if self.rim_wall else None)

def stadium_roof(mesh, poly, eave, top, colour, tiers, rim_colour=None):
    """Stepped terraces fitted between the field and outer wall. rim_colour: the outer wall above the eave in the
    facade colour (default: the seating colour, darkened)."""
    from zone_buildings import flat_roof, walls
    from zone_osm import iter_polygons

    if not poly.interiors:
        flat_roof(mesh, poly, top, colour)
        return
    field = max((Polygon(ring) for ring in poly.interiors), key=lambda p: p.area)
    lo, hi = 0.0, max(poly.bounds[2] - poly.bounds[0], poly.bounds[3] - poly.bounds[1])
    for _ in range(12):
        mid = (lo + hi) / 2
        if field.buffer(mid).covers(poly):
            hi = mid
        else:
            lo = mid
    cover = field
    for i in range(tiers):
        next_cover = field.buffer(hi * (i + 1) / tiers, quad_segs=3)
        tread = next_cover.difference(cover).intersection(poly)
        y = eave + (top - eave) * i / (tiers - 1)
        for surface in iter_polygons(tread):
            flat_roof(mesh, surface, y, colour * (1 if i % 3 else 0.85))
        if i:
            ring = poly.intersection(cover.boundary)
            lines = [ring] if ring.geom_type == "LineString" else getattr(ring, "geoms", [])
            for line in lines:
                if line.geom_type != "LineString":
                    continue
                for a, b in zip(line.coords[:-1], line.coords[1:]):
                    inside = field.centroid
                    mesh.quad((a[0], y, a[1]), (b[0], y, b[1]),
                              (b[0], y - (top - eave) / (tiers - 1), b[1]),
                              (a[0], y - (top - eave) / (tiers - 1), a[1]), colour * 0.78,
                              out=(inside.x - a[0], 0, inside.y - a[1]))
        cover = next_cover
    for piece in iter_polygons(poly):
        # A narrow upper rim closes the outer silhouette.
        from shapely.geometry.polygon import orient
        outer = Polygon(piece.exterior)
        walls(mesh, orient(outer), eave, top, rim_colour if rim_colour is not None else colour * 0.85)


def _arcade_base(m, xs, half, zf, depth, y0, y1, colour):
    """A rusticated stone base of round arches under a portico (local coords, front face at zf, from y0 to y1):
    a block across the colonnade, an arch between each pair of columns, rustication joints and a plinth."""
    wdt = 2 * half + 2.0
    prims.box(m, 0, zf + depth / 2, wdt, depth, y0, y1, colour)
    prims.box(m, 0, zf + depth / 2, wdt + 0.3, depth + 0.3, y1 - 0.35, y1, colour * 1.05)   # the band course
    prims.box(m, 0, zf + depth / 2, wdt + 0.2, depth + 0.2, y0, y0 + 0.5, colour * 0.92)    # the plinth
    for k in range(1, 4):                                                                  # rustication joints
        yy = y0 + (y1 - y0) * k / 4
        m.quad((-wdt / 2, yy - 0.05, zf - 0.03), (wdt / 2, yy - 0.05, zf - 0.03), (wdt / 2, yy + 0.05, zf - 0.03),
               (-wdt / 2, yy + 0.05, zf - 0.03), colour * 0.8, out=(0, 0, -1))
    h = y1 - y0
    for xa, xb in zip(xs[:-1], xs[1:]):
        aw = min((xb - xa) * 0.62, h * 0.55)
        cx = (xa + xb) / 2
        ys = y0 + h * 0.86 - aw / 2                 # the springing: jambs below, a semicircular head above
        prims.panel_z(m, cx - aw / 2, cx + aw / 2, y0, ys, zf - 0.06, DARK, facing=-1)
        rim = [(cx + aw / 2 * math.cos(math.pi * k / 8), ys + aw / 2 * math.sin(math.pi * k / 8)) for k in range(9)]
        for (ax, ay), (bx, by) in zip(rim, rim[1:]):
            m.tri((cx, ys, zf - 0.06), (ax, ay, zf - 0.06), (bx, by, zf - 0.06), DARK, out=(0, 0, -1))


def detail(poly, ground, body_top, top, spec, stone, roof, y_at=None):
    """Return the elements above and around the facade. The shared shell owns walkable openings.
    y_at: the rendered terrain height (x, z) -> y, when known: a classical_portico stands on the ground at its own
    front, not on the footprint's lowest ground (UVA Old Cabell's colonnade faces the higher Lawn)."""
    kind, params = spec["type"], spec.get("parameters", {})
    if kind == "model":
        # fn(poly, ground, body_top, params, stone, roof) -> Mesh in zone coordinates (everything above or
        # around the flat-roofed body the builder extrudes to height_m); `_y_at` hands a model the terrain (a gate
        # passage's floor where the walk runs through it, Blair Arch)
        return campus_model(params["model"])(poly, ground, body_top, {**params, "_y_at": y_at} if y_at else params,
                                             stone, roof)
    if params.get("stone_colour"):      # trim stone apart from the walls (Hill Auditorium's limestone colonnade on brick)
        stone = hexrgb(params["stone_colour"])
    p, w, d, yaw = dimensions(poly, params)
    if min(w, d) <= 0:
        raise ValueError("landmark dimensions must be positive")
    m = Mesh()
    y = body_top
    rise = max(0.4, top - y)
    r = min(w, d) * 0.43
    if kind in ("clock_tower", "bell_tower", "gothic_tower"):
        width, depth = w * 0.82, d * 0.82
        ring_top, crown_base = y + rise * 0.12, y + rise * 0.69
        prims.box(m, 0, 0, w, d, y, ring_top, stone * 1.1)
        prims.box(m, 0, 0, width * 0.88, depth * 0.88, ring_top, crown_base, DARK)
        for x in (-width * 0.43, width * 0.43):
            for z in (-depth * 0.43, depth * 0.43):
                prims.box(m, x, z, width * 0.17, depth * 0.17, ring_top, crown_base, stone)
                if kind == "gothic_tower":
                    prims.frustum(m, x, z, r * 0.19, 0, crown_base, top, 4, roof)
        if kind == "clock_tower":
            for sign in (-1, 1):
                clock_y = ring_top + (crown_base - ring_top) * 0.5
                clock_r = min(width * 0.19, (crown_base - ring_top) * 0.39)
                z = sign * depth * 0.46
                rim = prims.ngon(0, clock_y, clock_r, 12)
                for a, b in zip(rim, rim[1:] + rim[:1]):
                    m.tri((0, clock_y, z), (*a, z), (*b, z), IVORY, out=(0, 0, sign))
                tick = clock_r * 0.06
                m.quad((-tick, clock_y, z + sign * 0.02), (tick, clock_y, z + sign * 0.02),
                       (tick, clock_y + clock_r * 0.72, z + sign * 0.02),
                       (-tick, clock_y + clock_r * 0.72, z + sign * 0.02), DARK, out=(0, 0, sign))
        elif kind == "bell_tower":
            prims.frustum(m, 0, 0, r * 0.41, r * 0.22, ring_top, crown_base - rise * 0.12, 10, METAL)
        prims.box(m, 0, 0, w, d, crown_base - rise * 0.05, crown_base, stone * 1.07)
        if kind != "gothic_tower":
            prims.gable(m, -w / 2, w / 2, -d / 2, d / 2, crown_base, top, stone, roof)
    elif kind == "dome":
        drum_top = y + rise * 0.33
        prims.frustum(m, 0, 0, r, r, y, drum_top, 20, stone, cap=False)
        if params.get("colonnade"):
            n = min(20, max(4, int(params.get("columns", 12))))
            for x, z in prims.ngon(0, 0, r * 1.04, n):
                prims.frustum(m, x, z, r * 0.065, r * 0.055, y, drum_top, 6, stone * 1.1, cap=False)
        prims.dome(m, 0, 0, r, drum_top, top - drum_top, 20, 5, roof)
    elif kind == "chapel":
        gable_top = y + rise * 0.22
        prims.gable(m, -w / 2, w / 2, -d / 2, d / 2, y, gable_top, stone, roof)
        z = -d * 0.30
        prims.box(m, 0, z, r * 0.85, r * 0.85, y, gable_top + rise * 0.18, stone)
        prims.frustum(m, 0, z, r * 0.56, 0, gable_top + rise * 0.18, top, 8, roof)
    elif kind == "pagoda":
        tiers = min(7, max(2, int(params.get("tiers", 4))))
        for i in range(tiers):
            u = 1 - i * 0.64 / tiers
            lower, upper = y + i * rise / tiers, y + (i + 1) * rise / tiers
            mid = lower + (upper - lower) * 0.35
            prims.box(m, 0, 0, w * u * 0.75, d * u * 0.75, lower, mid, stone)
            prims.gable(m, -w * u / 2, w * u / 2, -d * u / 2, d * u / 2, mid, upper, roof, roof)
    elif kind == "classical_portico":
        # classical proportions: the order rises ~0.65 of the eave height (a `roof_height_m` pitched roof sits above
        # the eave), capped so a tall block doesn't get a giant order; a shaft is ~1/10 of its height across
        eave = y - float(params.get("roof_height_m") or 0)
        half = w * 0.38
        if params.get("portico_w_m"):          # a centred portico narrower than the front (Tufts' Eaton Hall)
            half = min(half, max(1.0, float(params["portico_w_m"]) / 2 - 0.5))
        # the anchor is the footprint's representative point, off centre on an irregular outline: stand the
        # colonnade past the footprint's furthest reach on its front side (Hill Auditorium's sat 2 m inside)
        t = math.radians(yaw)
        xy = np.asarray(poly.exterior.coords)
        reach = float(((xy[:, 0] - p.x) * math.sin(t) - (xy[:, 1] - p.y) * math.cos(t)).max())
        columns = min(12, max(2, int(params.get("columns", 6))))
        xs = np.linspace(-half, half, columns)
        base = 0.0             # the colonnade's footing above `ground`: the terrain at its own front on a slope
        if y_at is not None:
            fz = -max(d * 0.52, reach + 0.6)
            gx, gz = xs * math.cos(t) - fz * math.sin(t) + p.x, xs * math.sin(t) + fz * math.cos(t) + p.y
            base = float(np.clip(np.min(y_at(gx, gz)) - ground, -3.0, max(0.0, eave - ground - 3.0)))
        arcade = float(params.get("arcade_base_m") or 0)   # opt-in: the order on an arcaded stone base (McKeldin)
        base0, base = base, base + arcade
        col_h = min(PORTICO_MAX_M, max(1.0, (eave - ground - base) * 0.65))
        col_r = min(0.9, max(0.18, col_h / 20))
        front = -max(d * 0.52, reach + col_r + 0.1)
        if arcade:
            _arcade_base(m, xs, half, front - col_r - 0.9, max(1.5, min(6, d * 0.2)), base0, base,
                         hexrgb(params.get("base_colour", "#E4DFD4")))
        # A roof and pediment above the entrance without a ground-level cross wall.
        for x in xs:
            prims.frustum(m, x, front, col_r, col_r * 0.8, base, base + col_h, 8, stone, cap=False)
        span = max(1.5, min(6, d * 0.2))
        ent_h = max(0.45, col_h * 0.14)        # the entablature band (architrave, frieze, cornice) across the portico
        top_c = base + col_h
        prims.box(m, 0, front + span * 0.22, 2 * half + 1, span, top_c, top_c + ent_h, stone * 1.06)
        ped_h = max(1.1, min((2 * half + 1) * 0.11, col_h * 0.3))   # a low classical pediment, <= ~12 degrees
        prims.gable(m, -half - 0.5, half + 0.5, front - span * 0.28, front + span * 0.72,
                    top_c + ent_h, top_c + ent_h + ped_h, stone, roof)
        return m.transformed(yaw_deg=yaw, tx=p.x, ty=ground, tz=p.y)
    elif kind == "collegiate_gothic_quad":
        # Crenellated parapets follow the range and keep the courtyard open.
        for ring in [poly.exterior, *poly.interiors]:
            for s in np.arange(1.4, ring.length, 3.6):
                a, b = ring.interpolate(s), ring.interpolate(min(s + 0.5, ring.length))
                prims.box(m, a.x, a.y, 1.5, 0.55, y - 0.05, y + 0.75, stone,
                          yaw=math.atan2(b.y - a.y, b.x - a.x))
        return m
    elif kind == "modern_glass_box":
        prims.box(m, 0, 0, w * 0.55, d * 0.55, y - 0.05, y + 0.7, roof)
    return m.transformed(yaw_deg=yaw, tx=p.x, tz=p.y)
