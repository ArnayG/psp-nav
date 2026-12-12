"""Brown University landmark models (`type: model` in tools/campuses/brown.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only). College Hill's
Front Green is Georgian and Greek Revival: red brick with white wood trim, grey slate hipped roofs.
  university_hall  University Hall (1770): four storeys of red brick under a hipped slate roof, a pedimented
                   central pavilion on both long fronts, and a square white wood belfry cupola on the ridge.
  carrie_tower     Carrie Tower (1904): a square red-brick clock tower with limestone quoins, a clock face a side,
                   an open belfry stage and a green copper cupola dome.
  temple           Manning Hall (1835): a Greek Revival temple, pale stucco, a portico of six Doric columns under
                   a pediment, a low green copper gable.
"""
import math

from models import prims
from models.campus_kit import (GLASS, Frame, body_roof, col, drum_dome, footprint_windows, portico, tower,
                               outline_parapet, wall_windows)
from zone_common import Mesh, hexrgb

WHITE = "#E6E2D6"          # painted wood trim, belfries, cornices
IVORY = hexrgb("#EDE4CC")


def _cupola(m, cx, cz, w, y0, wood, roof, dome=True):
    """A square two-stage wood belfry (louvred openings) with an octagonal lantern and a small dome."""
    prims.box(m, cx, cz, w, w, y0, y0 + w * 0.9, wood)
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        px, pz = cx + sx * (w / 2 + 0.03), cz + sz * (w / 2 + 0.03)
        hw = w * 0.22
        if sz:
            m.quad((px - hw, y0 + w * 0.2, pz), (px + hw, y0 + w * 0.2, pz), (px + hw, y0 + w * 0.75, pz),
                   (px - hw, y0 + w * 0.75, pz), GLASS, out=(0, 0, sz))
        else:
            m.quad((px, y0 + w * 0.2, pz - hw), (px, y0 + w * 0.2, pz + hw), (px, y0 + w * 0.75, pz + hw),
                   (px, y0 + w * 0.75, pz - hw), GLASS, out=(sx, 0, 0))
    prims.box(m, cx, cz, w + 0.4, w + 0.4, y0 + w * 0.9, y0 + w, wood * 1.03)
    top = y0 + w
    prims.frustum(m, cx, cz, w * 0.36, w * 0.36, top, top + w * 0.55, 8, wood, cap=False)
    if dome:
        prims.dome(m, cx, cz, w * 0.38, top + w * 0.55, w * 0.4, 8, 3, roof)
        top += w * 0.95
    prims.frustum(m, cx, cz, 0.12, 0.0, top, top + 1.4, 4, hexrgb("#8F713D"))
    return top + 1.4


def _gable_oculus(zm, poly, eave, rise, wood, glass):
    """Pedimented gable ends (zone coords) on body_roof's gabled roof (ridge along the long axis, at the middle of
    the cross span): on each end wall a white horizontal cornice closing the triangle, white raking cornices up
    both slopes to the ridge, and an oculus in the tympanum, a white ring round dark glass with radiating muntins
    (Old Queens, Rutgers ref 01)."""
    import numpy as np
    from campus_buildings import axes
    axis, cross = axes(poly)
    top = eave + rise                              # Roof's own eave: body_roof's base sits 0.8 m under it
    eave, rise = top - max(0.0, min(rise, rise + 0.01 - 0.8)), max(0.0, min(rise, rise + 0.01 - 0.8))
    pts = np.asarray(poly.exterior.coords)
    lo, hi = float((pts @ cross).min()), float((pts @ cross).max())
    mid = (lo + hi) / 2
    along = pts @ axis
    from shapely.geometry import LineString

    def roof_y(c):                                 # the gabled Roof's height along the cross axis
        u = min(1.0, max(0.0, (c - lo) / max(hi - lo, 0.05)))
        return eave + rise * (1 - abs(2 * u - 1))
    for sgn, a_end in ((-1, float(along.min())), (1, float(along.max()))):
        out = (float(axis[0] * sgn), 0.0, float(axis[1] * sgn))
        probe = a_end - sgn * 0.3                  # the end wall's own cross run (a pavilion bump widens lo..hi)
        cut = poly.intersection(LineString([tuple(probe * axis + (lo - 5) * cross), tuple(probe * axis + (hi + 5) * cross)]))
        cs = [float(np.dot(c, cross)) for g in getattr(cut, "geoms", [cut]) if not g.is_empty for c in g.coords]
        e0, e1 = (min(cs), max(cs)) if cs else (lo, hi)
        if not e0 < mid < e1:
            continue

        def P(c, y, off):
            q = a_end * axis + c * cross + sgn * axis * off
            return (float(q[0]), y, float(q[1]))
        zm.quad(P(e0 - 0.2, eave - 0.45, 0.15), P(e1 + 0.2, eave - 0.45, 0.15), P(e1 + 0.2, eave + 0.05, 0.15),
                P(e0 - 0.2, eave + 0.05, 0.15), wood, out=out)                       # the horizontal cornice
        for (c0, y0), (c1, y1) in (((e0 - 0.2, roof_y(e0) + 0.15), (mid, eave + rise + 0.3)),
                                   ((mid, eave + rise + 0.3), (e1 + 0.2, roof_y(e1) + 0.15))):
            zm.quad(P(c0, y0, 0.18), P(c1, y1, 0.18), P(c1, y1 - 0.45, 0.18), P(c0, y0 - 0.45, 0.18), wood,
                    out=out)                                                         # the raking cornices
        r = min(1.2, rise * 0.28, (e1 - e0) * 0.08)
        oy = eave + rise * 0.42
        for rr, off, colour in ((r + 0.22, 0.10, wood), (r, 0.13, glass)):         # the oculus ring and glass
            rim = [(mid + rr * math.cos(2 * math.pi * k / 14), oy + rr * math.sin(2 * math.pi * k / 14))
                   for k in range(14)]
            for (c0, y0), (c1, y1) in zip(rim, rim[1:] + rim[:1]):
                zm.tri(P(mid, oy, off), P(c0, y0, off), P(c1, y1, off), colour, out=out)
        for k in range(6):                                                           # radiating muntins
            t = math.pi * k / 6
            dc, dy = math.cos(t) * r, math.sin(t) * r
            nc, ny = -math.sin(t) * 0.05, math.cos(t) * 0.05
            zm.quad(P(mid - dc - nc, oy - dy - ny, 0.16), P(mid + dc - nc, oy + dy - ny, 0.16),
                    P(mid + dc + nc, oy + dy + ny, 0.16), P(mid - dc + nc, oy - dy + ny, 0.16), wood, out=out)


def university_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 270: the Front Green / Prospect St face (west)
    brick = col(params, "wall_colour", "#8A4B3B")
    slate = col(params, "roof_colour", "#4F545A")
    wood = col(params, "trim_colour", WHITE)
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 4.5))
    zm = Mesh()
    ends = params.get("roof_ends")                 # opt-in "gable_oculus" (Old Queens); default: hips (Brown)
    body_roof(zm, poly, body_top, rise, slate, brick, shape="gabled" if ends == "gable_oculus" else "hipped")
    if ends == "gable_oculus":
        _gable_oculus(zm, poly, body_top, rise, wood, col(params, "window_colour", "#000000")
                      if params.get("window_colour") else GLASS)
    storeys = int(params.get("storeys", 4))
    if params.get("window_frame_colour"):          # white-painted sash frames round the glass (ref 04)
        footprint_windows(zm, poly, ground + 1.0, body_top - 0.6, min_edge=6.0, bay=3.3, storey=(h - 1.6) / storeys,
                          w=1.45, h=2.4, rows=storeys, colour=col(params, "window_frame_colour", WHITE), proud=0.03)
    footprint_windows(zm, poly, ground + 1.0, body_top - 0.6, min_edge=6.0, bay=3.3, storey=(h - 1.6) / storeys,
                      w=1.1, h=2.0, rows=storeys, colour=col(params, "window_colour", "#000000") if params.get("window_colour") else GLASS)
    m = Mesh()
    half = min(f.reach(1, 0), f.reach(-1, 0))
    front, back = f.reach(0, -1), f.reach(0, 1)
    pw = min(float(params.get("pavilion_w_m", 12.0)), half * 0.5)
    for facing, z in ((-1, -front), (1, back)):     # pedimented central pavilions, a white cornice band
        prims.box(m, 0, z - facing * 0.4, pw, 1.2, 0, h, brick * 1.02)
        z0, z1 = (z - 0.4, z + 0.9) if facing < 0 else (z - 0.9, z + 0.4)
        prims.gable(m, -pw / 2 - 0.3, pw / 2 + 0.3, min(z0, z1) - 0.4, max(z0, z1) + 0.4, h, h + pw * 0.2, wood,
                    slate, ridge_axis="z")
        zz = z + facing * 0.85
        prims.panel_z(m, -1.3, 1.3, 0.0, 3.2, zz, wood, facing=facing)                       # the door case
        prims.panel_z(m, -0.9, 0.9, 0.0, 2.7, zz + facing * 0.03, hexrgb("#3B3027"), facing=facing)
    # the white cornice band round the footprint's own outline: a band across the full width at the centre-line
    # front / back reach stood 3 m proud of the wings wherever the pavilion bump set that reach
    outline_parapet(zm, poly, body_top - 0.5, 0.5, wood, proud=0.05, inner=False)
    _cupola(m, 0, (back - front) / 2, float(params.get("cupola_w_m", 4.2)), h + rise - 0.6, wood, slate,
            dome=False)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def carrie_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#8A3F31")
    lime = col(params, "trim_colour", "#C9BFA8")
    copper = col(params, "roof_colour", "#6E9C8A")
    h = body_top - ground                         # the brick shaft to the clock stage
    w = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1))
    m = Mesh()
    for sx in (-1, 1):                            # limestone corner quoins / pilasters
        for sz in (-1, 1):
            prims.box(m, sx * (w / 2 - 0.25), sz * (w / 2 - 0.25), 0.7, 0.7, 0, h, lime)
    # clock faces near the shaft top
    for face in range(4):
        mm = Mesh()
        cy, r = h - 2.2, w * 0.3
        rim = prims.ngon(0, cy, r, 12)
        for a, b in zip(rim, rim[1:] + rim[:1]):
            mm.tri((0, cy, -w / 2 - 0.06), (a[0], a[1], -w / 2 - 0.06), (b[0], b[1], -w / 2 - 0.06), IVORY,
                   out=(0, 0, -1))
        m.extend(mm.transformed(yaw_deg=90 * face))
    prims.box(m, 0, 0, w + 0.6, w + 0.6, h, h + 0.6, lime)
    belfry = float(params.get("belfry_m", 5.0))
    for sx in (-1, 1):                            # open belfry: corner piers, dark openings between
        for sz in (-1, 1):
            prims.box(m, sx * (w / 2 - 0.5), sz * (w / 2 - 0.5), 1.0, 1.0, h + 0.6, h + 0.6 + belfry, lime)
    prims.box(m, 0, 0, w - 1.6, w - 1.6, h + 0.6, h + 0.6 + belfry, hexrgb("#2E3236"))
    top = h + 0.6 + belfry
    prims.box(m, 0, 0, w + 0.5, w + 0.5, top, top + 0.7, lime)
    drum_dome(m, 0, 0, w * 0.36, top + 0.7, 1.6, w * 0.45, lime, copper, n=8, lantern=0.3, lantern_col=lime,
              drum_sides=8)
    return f.place(m, ground)


def temple(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the portico face
    wall = col(params, "wall_colour", "#D8D2C2")
    copper = col(params, "roof_colour", "#7FA592")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    m = Mesh()
    width = half * 2
    depth = float(params.get("portico_depth_m", 4.5))
    n = int(params.get("columns", 6))
    # the portico is in antis within the OSM footprint, but the builder extrudes the body over the whole footprint
    # (it buried the columns: view 05). The columns stand just proud of that front wall, where Manning's line up
    # with the side walls (ref 05), before a dark recess panel that reads as the porch's depth
    r = min(0.9, max(0.3, width / n / 4.2))                 # portico()'s column radius
    top = portico(m, width, -front + depth - 2.5 * r, depth, n, h - 1.6, wall, roof=copper, pediment=False)
    m.quad((-width / 2 + 0.6, 0.5, -front - 0.04), (width / 2 - 0.6, 0.5, -front - 0.04),
           (width / 2 - 0.6, h - 1.6, -front - 0.04), (-width / 2 + 0.6, h - 1.6, -front - 0.04), wall * 0.58,
           out=(0, 0, -1))
    dw = min(2.0, width * 0.14)
    m.quad((-dw / 2, 0.5, -front - 0.06), (dw / 2, 0.5, -front - 0.06), (dw / 2, 0.5 + 3.4, -front - 0.06),
           (-dw / 2, 0.5 + 3.4, -front - 0.06), hexrgb("#3A3530"), out=(0, 0, -1))
    rise = width * 0.16
    prims.gable(m, -half - 0.3, half + 0.3, -front - 0.3, back + 0.3, top - 0.05, top + rise, wall * 1.04, copper,
                ridge_axis="z")
    zm = Mesh()
    footprint_windows(zm, poly, ground + 1.2, body_top - 1.6, min_edge=8.0, bay=4.0, storey=6.0, w=1.3, h=3.2,
                      rows=1, colour=GLASS,
                      skip=lambda x, z, o: (o[0] * f.world_dir(0, -1)[0] + o[1] * f.world_dir(0, -1)[1]) > 0.7)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"university_hall": university_hall, "carrie_tower": carrie_tower, "temple": temple}
