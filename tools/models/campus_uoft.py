"""University of Toronto (St. George) landmark models (`type: model` / structure `type: model` in
tools/campuses/uoft.yaml).

Our own low-poly geometry from public facts and Google 3D / Street View (reference only):
  soldiers_tower     1924 memorial carillon tower west of Hart House: square grey-buff stone shaft (~10 m), a tall
                     belfry stage of paired gothic lancets, pierced parapet and four octagonal corner pinnacles (43.6 m)
  convocation_hall   1907 rotunda on King's College Circle: buff stone ring with a curved two-storey Ionic colonnade
                     on the circle side, an upper drum, the green copper dome and a glazed oculus lantern
  uc_range           University College's ranges: steep slate hips and two storeys of round-headed windows
  uc_tower           University College's Norman Romanesque centre tower (structure): grey-brown rubble shaft over
                     the gabled round-arched portal, paired belfry arches, corbelled parapet with corner turrets
  uc_spire_tower     UC's square corner towers with steep pyramidal slate spires (structures; NE and SE)
  front_campus_memorial  the white stone obelisk with a cross on a plinth at the north edge of Front Campus
                     (structure; placed from the 2023 Commons photo, not mapped in OSM)
"""
import math

from shapely.geometry import Point, box as sbox

from models import prims
from models.campus_kit import DARK, GLASS, Frame, body_roof, col, footprint_windows, wall_windows
from zone_common import Mesh


def _face_windows(m, size, y0, y1, faces="nsew", **kw):
    """campus_kit.wall_windows on the faces of a centred square of side `size` (n = -z front); box_windows
    can't take a pane width (its `w` is the box width)."""
    h = size / 2
    sides = {"n": ((-h, -h), (h, -h), (0, -1)), "s": ((h, h), (-h, h), (0, 1)),
             "w": ((-h, h), (-h, -h), (-1, 0)), "e": ((h, -h), (h, h), (1, 0))}
    return sum(wall_windows(m, a, b, y0, y1, o, **kw) for f, (a, b, o) in sides.items() if f in faces)


def _lancets(m, w, d, y0, y1, n=2, colour=DARK, inset=0.04):
    """Dark pointed openings on all four faces of a square stage (local coords, centred)."""
    for k in range(n):
        off = (k - (n - 1) / 2) * w / (n + 0.4)
        hw = w / (n + 0.4) * 0.30
        top = y1 - 0.2
        for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            if sz:
                z = sz * (d / 2 + inset)
                a, b = (off - hw, y0, z), (off + hw, y0, z)
                c, e = (off + hw, top - hw * 1.6, z), (off - hw, top - hw * 1.6, z)
                m.quad(a, b, c, e, colour, out=(0, 0, sz))
                m.tri(e, c, (off, top, z), colour, out=(0, 0, sz))
            else:
                x = sx * (w / 2 + inset)
                a, b = (x, y0, off - hw), (x, y0, off + hw)
                c, e = (x, top - hw * 1.6, off + hw), (x, top - hw * 1.6, off - hw)
                m.quad(a, b, c, e, colour, out=(sx, 0, 0))
                m.tri(e, c, (x, top, off), colour, out=(sx, 0, 0))


def _parapet(m, w, d, y, h, colour, merlons=5):
    for k in range(merlons):
        t = (k + 0.5) / merlons - 0.5
        for s in (-1, 1):
            prims.box(m, t * w, s * (d / 2 - 0.25), w / merlons * 0.55, 0.5, y, y + h, colour)
            prims.box(m, s * (w / 2 - 0.25), t * d, 0.5, d / merlons * 0.55, y, y + h, colour)


def soldiers_tower(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    m = Mesh()
    st = col(params, "stone_colour", "#A39886")
    trim = col(params, "trim_colour", "#C2B69E")
    h = body_top - ground
    w = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1)) * 0.98
    top = float(params.get("top_m", 43.6))
    bel = float(params.get("belfry_m", 6.5))
    prims.box(m, 0, 0, w * 0.94, w * 0.94, h - 0.1, h + bel, st)                    # belfry stage, slightly set in
    _lancets(m, w * 0.94, w * 0.94, h + 0.8, h + bel - 0.6, n=2)
    prims.box(m, 0, 0, w + 0.5, w + 0.5, h + bel, h + bel + 0.6, trim)             # string course
    _parapet(m, w, w, h + bel + 0.6, 1.3, st, merlons=4)
    pin_base = h + bel + 0.6
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = sx * (w / 2 - 0.6), sz * (w / 2 - 0.6)
            prims.frustum(m, x, z, 0.95, 0.95, h - 4.0, pin_base + 2.2, 8, st, cap=False)     # corner turrets
            prims.frustum(m, x, z, 1.0, 0.0, pin_base + 2.2, top, 8, trim)                  # pinnacles
    for k in (-1, 1):                                                                  # buttress faces
        prims.box(m, k * (w / 2 + 0.25), 0, 0.5, w * 0.36, 0, h - 2, st * 0.96)
        prims.box(m, 0, k * (w / 2 + 0.25), w * 0.36, 0.5, 0, h - 2, st * 0.96)
    # tall gothic lancets up the shaft, either side of the face buttresses (the body is the builder's extrusion)
    # on the real faces of the builder's body (w above is set 2 % inside them)
    _face_windows(m, w / 0.98 + 0.02, 6.0, h - 3.0, bay=w * 0.42, storey=7.5, w=0.7, h=3.2, margin=w * 0.08, arch=0.8,
                colour=GLASS)
    return f.place(m, ground)


def _to_local(f, x, z):
    th = math.radians(f.yaw)
    dx, dz = x - f.cx, z - f.cz
    return dx * math.cos(th) + dz * math.sin(th), -dx * math.sin(th) + dz * math.cos(th)


def _extrude_local(m, f, geom, y0, y1, wall, top, min_area=25.0):
    """Extrude zone-coord polygon(s) into the local mesh `m` of Frame `f` (walls + flat top)."""
    from shapely.geometry import Polygon
    from shapely.ops import triangulate
    polys = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", []))
    for g in polys:
        if g.geom_type != "Polygon" or g.area < min_area:
            continue
        g = g.simplify(1.5)
        ring = [_to_local(f, x, z) for x, z in g.exterior.coords]
        lp = Polygon(ring)
        if not lp.is_valid or lp.area < min_area:
            continue
        cw = not lp.exterior.is_ccw
        for (ax, az), (bx, bz) in zip(ring[:-1], ring[1:]):
            ex, ez = bx - ax, bz - az
            n = math.hypot(ex, ez)
            if n < 1e-3:
                continue
            nx, nz = (ez / n, -ex / n) if not cw else (-ez / n, ex / n)
            # outward normal: test against the polygon
            if lp.contains(Point(ax + ex / 2 + nx * 0.2, az + ez / 2 + nz * 0.2)):
                nx, nz = -nx, -nz
            m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), wall, out=(nx, 0, nz))
        for t in triangulate(lp):
            if lp.contains(t.representative_point()):
                (ax, az), (bx, bz), (cx, cz) = list(t.exterior.coords)[:3]
                m.tri((ax, y1, az), (bx, y1, bz), (cx, y1, cz), top, out=(0, 1, 0))


def convocation_hall(poly, ground, body_top, params, stone, roof):
    params = {**params, "snap_front": False}
    f = Frame(poly, params)
    m = Mesh()
    buff = col(params, "stone_colour", "#C9B590")
    copper = col(params, "dome_colour", "#78A596")
    # the builder only lays a low plinth (height_m); the model raises the ring wall, so the colonnade in front of
    # it is not swallowed by the extruded outline
    h = float(params.get("wall_m", 12.0))
    R = float(params.get("radius_m", min(f.reach(1, 0), f.reach(-1, 0), f.reach(0, 1), f.reach(0, -1), 22.0)))
    prims.frustum(m, 0, 0, R, R, 0, h, 18, buff, cap=True, cap_col=buff * 0.82)
    prims.frustum(m, 0, 0, R + 0.6, R + 0.6, h - 0.8, h, 18, buff * 1.06, cap=False)
    ring = prims.ngon(0, 0, R, 18, math.pi / 18)
    for k in range(18):
        a, b = ring[k], ring[(k + 1) % 18]
        mx, mz = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        wall_windows(m, a, b, 1.2, h - 1.6, (mx, mz), bay=7.0, storey=4.5, w=1.2, h=2.4, margin=1.2, arch=0.6,
                     colour=GLASS, rows=2)
    # (kept near 300 triangles: the far stand-in keeps up to 360 and shares its chunk with the circle's trees)
    # upper drum with a band of dark windows, then the copper dome and the oculus lantern
    r2 = R * 0.80
    d1 = h + float(params.get("drum_m", 7.5))
    prims.frustum(m, 0, 0, r2, r2, h, d1, 16, buff * 0.97, cap=False)
    for k in range(8):
        a = 2 * math.pi * (k + 0.5) / 8
        x, z = math.cos(a) * (r2 + 0.03), math.sin(a) * (r2 + 0.03)
        tx, tz = -math.sin(a), math.cos(a)
        hw = 1.1
        m.quad((x - tx * hw, h + 1.8, z - tz * hw), (x + tx * hw, h + 1.8, z + tz * hw),
               (x + tx * hw, d1 - 1.6, z + tz * hw), (x - tx * hw, d1 - 1.6, z - tz * hw), DARK * 1.3,
               out=(math.cos(a), 0, math.sin(a)))
    rise = float(params.get("dome_rise_m", 8.5))
    prims.dome(m, 0, 0, r2 + 0.2, d1, rise, 16, 3, copper)
    lr = r2 * 0.16
    prims.frustum(m, 0, 0, lr, lr, d1 + rise - 0.6, d1 + rise + 1.4, 6, buff, cap=True,
                  cap_col=copper * 0.9)
    # the curved Ionic colonnade on the circle side: two storeys, ~110 degrees of the ring
    n = int(params.get("columns", 8))
    span = math.radians(float(params.get("colonnade_deg", 110)))
    rc = R + 3.2
    for k in range(n):
        a = -math.pi / 2 - span / 2 + span * k / (n - 1)                              # centred on local -z (front)
        x, z = math.cos(a) * rc, math.sin(a) * rc
        prims.frustum(m, x, z, 0.62, 0.54, 0.6, h - 1.4, 4, buff * 1.04, cap=False)
    segs = 5
    for k in range(segs):
        a0 = -math.pi / 2 - span / 2 - 0.05 + (span + 0.1) * k / segs
        a1 = a0 + (span + 0.1) / segs
        for y0, y1, rr in ((h - 1.4, h - 0.2, rc + 0.6), (0.0, 0.6, rc + 0.8)):
            p0 = (math.cos(a0) * rr, math.sin(a0) * rr)
            p1 = (math.cos(a1) * rr, math.sin(a1) * rr)
            q0 = (math.cos(a0) * (R - 0.2), math.sin(a0) * (R - 0.2))
            q1 = (math.cos(a1) * (R - 0.2), math.sin(a1) * (R - 0.2))
            mid = (math.cos((a0 + a1) / 2), math.sin((a0 + a1) / 2))
            m.quad((p0[0], y0, p0[1]), (p1[0], y0, p1[1]), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), buff * 1.06,
                   out=(mid[0], 0, mid[1]))
            m.quad((q0[0], y1, q0[1]), (q1[0], y1, q1[1]), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), buff * 1.02,
                   out=(0, 1, 0))
    # the stage / service range on the west side of the outline, lower than the ring
    annex = poly.difference(Point(f.cx, f.cz).buffer(R + 3.9, 32))
    _extrude_local(m, f, annex, 0.0, float(params.get("annex_m", 10.0)), buff * 0.93, buff * 0.78, min_area=80.0)
    return f.place(m, ground)


def uc_range(poly, ground, body_top, params, stone, roof):
    """University College's ranges: the builder extrudes the outline to the eave (height_m); this adds the steep
    slate hip roofs and two storeys of round-headed windows (~3.5 m bays) on every outer wall. The centre tower
    is the uc_tower structure."""
    m = Mesh()
    slate = col(params, "roof_colour", "#5E646B")
    wall = col(params, "wall_colour", "#8C8475")
    with m.material("slate_roof"):
        body_roof(m, poly, body_top, float(params.get("roof_rise_m", 7.0)), slate, wall)
    footprint_windows(m, poly, ground + 1.4, body_top - 1.2, min_edge=4.0, bay=float(params.get("bay_m", 3.5)),
                      rows=2, w=1.25, h=2.5, arch=0.62, round_arch=True, colour=GLASS)
    return m


def uc_tower(p):
    """University College centre tower as a free-standing structure (local: front = -z, ground at y=0)."""
    m, cols = Mesh(), []
    st = col(p, "stone_colour", "#857B6C")
    trim = col(p, "trim_colour", "#B7A788")
    slate = col(p, "roof_colour", "#5C6064")
    w = float(p.get("width_m", 11.0))
    hgt = float(p.get("height_m", 36.0))
    prims.box(m, 0, 0, w, w, -0.5, hgt - 7.5, st)
    prims.box(m, 0, 0, w + 0.4, w + 0.4, hgt - 7.5, hgt - 7.0, trim)                 # string course
    prims.box(m, 0, 0, w * 0.96, w * 0.96, hgt - 7.0, hgt - 1.2, st)                # belfry stage
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):                                # paired round arches
        for k in (-1, 1):
            off = k * w * 0.2
            hw = w * 0.085
            y0, y1 = hgt - 6.4, hgt - 2.6
            if sz:
                z = sz * (w * 0.48 + 0.04)
                m.quad((off - hw, y0, z), (off + hw, y0, z), (off + hw, y1, z), (off - hw, y1, z), DARK, out=(0, 0, sz))
            else:
                x = sx * (w * 0.48 + 0.04)
                m.quad((x, y0, off - hw), (x, y0, off + hw), (x, y1, off + hw), (x, y1, off - hw), DARK, out=(sx, 0, 0))
    prims.box(m, 0, 0, w + 0.8, w + 0.8, hgt - 1.2, hgt - 0.6, trim)                  # corbel table
    _parapet(m, w + 0.6, w + 0.6, hgt - 0.6, 1.1, st, merlons=5)
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = sx * (w / 2 - 0.2), sz * (w / 2 - 0.2)
            prims.frustum(m, x, z, 0.9, 0.9, hgt - 9.0, hgt + 1.0, 8, st, cap=False)    # corner turrets
            prims.frustum(m, x, z, 1.0, 0.0, hgt + 1.0, hgt + 4.2, 8, slate)          # their slate spirelets
    prims.frustum(m, 0, 0, w * 0.32, 0.0, hgt - 0.6, hgt + 5.5, 4, slate, phase=math.pi / 4)  # low pyramid roof
    # the portal: a gabled porch projecting from the tower foot with the round-arched door
    pw, pd, ph = w * 0.72, 3.2, 9.0
    prims.box(m, 0, -w / 2 - pd / 2, pw, pd, 0, ph, st)
    prims.gable(m, -pw / 2 - 0.2, pw / 2 + 0.2, -w / 2 - pd - 0.2, -w / 2, ph, ph + 3.0, st, slate, ridge_axis="z")
    hw = pw * 0.24
    z = -w / 2 - pd - 0.04
    m.quad((-hw, 0.0, z), (hw, 0.0, z), (hw, 5.4, z), (-hw, 5.4, z), DARK * 1.4, out=(0, 0, -1))
    for k in range(6):                                                                 # the round arch head
        a0, a1 = math.pi * k / 6, math.pi * (k + 1) / 6
        m.tri((0, 5.4, z), (hw * math.cos(a0), 5.4 + hw * math.sin(a0), z), (hw * math.cos(a1), 5.4 + hw * math.sin(a1), z),
              DARK * 1.4, out=(0, 0, -1))
    for k in (-1, 1):                                                                  # flanking pinnacled piers
        prims.frustum(m, k * (pw / 2 + 0.5), -w / 2 - pd, 0.6, 0.6, 0, ph + 1.5, 8, trim, cap=False)
        prims.frustum(m, k * (pw / 2 + 0.5), -w / 2 - pd, 0.7, 0.0, ph + 1.5, ph + 3.8, 8, slate)
    _face_windows(m, w, 4.0, hgt - 8.0, faces="sew", bay=w / 2.2, storey=7.0, w=1.1, h=2.6, arch=0.55,
                round_arch=True, colour=GLASS)
    _face_windows(m, w, 13.0, hgt - 8.0, faces="n", bay=w / 2.2, storey=7.0, w=1.1, h=2.6, arch=0.55,
                round_arch=True, colour=GLASS)
    cols.append((sbox(-w / 2, -w / 2, w / 2, w / 2), hgt - 0.6))
    return m, cols


def uc_spire_tower(p):
    """A square stone tower of University College with a steep pyramidal slate spire (structure; local: front = -z,
    ground at y=0): plain shaft with arched windows, a belfry stage of paired round arches under a string course and
    the spire with four small corner spirelets. The NE tower on the east range is 7 m square, 24 m to the eaves and
    10 m of spire (OSM part w/1039490552: 33 m, pyramidal; ref 03)."""
    m, cols = Mesh(), []
    st = col(p, "stone_colour", "#8C8475")
    trim = col(p, "trim_colour", "#A99D86")
    slate = col(p, "roof_colour", "#5E646B")
    w = float(p.get("width_m", 7.0))
    hgt = float(p.get("height_m", 24.0))
    spire = float(p.get("spire_m", 10.0))
    prims.box(m, 0, 0, w, w, -0.5, hgt, st)
    prims.box(m, 0, 0, w + 0.4, w + 0.4, hgt - 5.6, hgt - 5.2, trim)                  # string course
    prims.box(m, 0, 0, w + 0.5, w + 0.5, hgt - 0.5, hgt, trim)                        # eaves course
    for sx, sz in ((0, -1), (0, 1), (-1, 0), (1, 0)):                                # paired belfry arches
        for k in (-1, 1):
            off, hw, y0, y1 = k * w * 0.2, w * 0.09, hgt - 4.6, hgt - 1.6
            if sz:
                z = sz * (w / 2 + 0.04)
                a, b, c, d = (off - hw, y0, z), (off + hw, y0, z), (off + hw, y1, z), (off - hw, y1, z)
                m.quad(a, b, c, d, DARK, out=(0, 0, sz))
                m.tri(d, c, (off, y1 + hw, z), DARK, out=(0, 0, sz))
            else:
                x = sx * (w / 2 + 0.04)
                a, b, c, d = (x, y0, off - hw), (x, y0, off + hw), (x, y1, off + hw), (x, y1, off - hw)
                m.quad(a, b, c, d, DARK, out=(sx, 0, 0))
                m.tri(d, c, (x, y1 + hw, off), DARK, out=(sx, 0, 0))
    _face_windows(m, w, 3.0, hgt - 6.5, bay=w, storey=6.0, w=0.9, h=2.2, margin=w * 0.3, arch=0.45, round_arch=True, colour=GLASS)
    with m.material("slate_roof"):
        prims.frustum(m, 0, 0, w * 0.74, 0.0, hgt, hgt + spire, 4, slate, phase=math.pi / 4)
    for sx in (-1, 1):                                                                 # corner spirelets
        for sz in (-1, 1):
            prims.frustum(m, sx * w * 0.45, sz * w * 0.45, 0.45, 0.0, hgt, hgt + 2.4, 4, slate, phase=math.pi / 4)
    cols.append((sbox(-w / 2, -w / 2, w / 2, w / 2), hgt))
    return m, cols


def front_campus_memorial(p):
    """The white stone memorial obelisk on Front Campus (local: front = -z, ground at y=0): a low plinth with dark
    inscription panels, a tapering square shaft with a dark cross cut in the front face and a pyramid cap."""
    m, cols = Mesh(), []
    st = col(p, "stone_colour", "#D9D7D0")
    dark = col(p, "inscription_colour", "#45474A")
    pw, ph = float(p.get("plinth_m", 2.8)), float(p.get("plinth_h_m", 0.6))
    sw, sh = float(p.get("shaft_m", 1.25)), float(p.get("height_m", 3.4))
    prims.box(m, 0, 0, pw, pw * 0.72, 0, ph, st * 0.97)
    for sx in (-1, 1):                                                                 # inscription panels
        x = sx * pw * 0.28
        z = -pw * 0.36 - 0.03
        m.quad((x - 0.35, 0.12, z), (x + 0.35, 0.12, z), (x + 0.35, ph - 0.12, z), (x - 0.35, ph - 0.12, z), dark,
               out=(0, 0, -1))
    top = sh - sw * 0.45
    prims.frustum(m, 0, 0, sw * 0.71, sw * 0.62, ph, top, 4, st, phase=math.pi / 4, cap=False)
    prims.frustum(m, 0, 0, sw * 0.62, 0.0, top, sh, 4, st * 1.03, phase=math.pi / 4)
    def face(y):                                                                       # the tapering front face
        t = (y - ph) / (top - ph)
        return -(sw * (0.71 + (0.62 - 0.71) * t) * math.sqrt(0.5) + 0.03)
    cy = ph + (top - ph) * 0.55                                                        # the cross on the front face
    for (x0, x1, y0, y1) in ((-0.07, 0.07, ph + 0.35, top - 0.25), (-0.30, 0.30, cy + 0.10, cy + 0.24)):
        m.quad((x0, y0, face(y0)), (x1, y0, face(y0)), (x1, y1, face(y1)), (x0, y1, face(y1)), dark, out=(0, 0, -1))
    cols.append((sbox(-pw / 2, -pw * 0.36, pw / 2, pw * 0.36), ph))
    return m, cols


MODELS = {"soldiers_tower": soldiers_tower, "convocation_hall": convocation_hall, "uc_range": uc_range}
STRUCTURES = {"uc_tower": uc_tower, "uc_spire_tower": uc_spire_tower, "front_campus_memorial": front_campus_memorial}
