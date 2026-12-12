"""Tufts University landmark models (`type: model` in tools/campuses/tufts.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  cupola_hall  the Georgian Revival brick halls of the Hill (Carmichael Hall, 1954): the builder's brick body under
               a slate hipped roof that follows the footprint, a white cornice along its own outline, and a white
               wood belfry cupola with an octagonal lantern and dome on the central range (`cupola_at_m`, [x, z] in
               the Frame's local metres); opt-in `dormers: true` sets a row of white gabled dormers in the slate
               along every long wall (ref 02).
  eaton_hall   Eaton Hall (1908, Carnegie library, over the Green; ref 01): red brick on a pale stone ground storey
               under a stone cornice and low parapet, tall round-headed windows on the main floor and small ones
               above, and the plan's front bump as an all-stone pavilion: four Ionic columns in antis on the ground
               storey, entablature and pediment with an oculus, steps up to the door.
"""
import math

from models import prims
from models.campus_brown import _cupola
from models.campus_kit import Frame, body_roof, col, footprint_windows, outline_parapet, portico, steps
from zone_common import Mesh


def cupola_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#8C4636")
    slate = col(params, "roof_colour", "#4A4D52")
    white = col(params, "trim_colour", "#F1EFE8")
    dome = col(params, "dome_colour", "#C9CCCF")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 4.0))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape=params.get("roof_shape", "hipped"))
    outline_parapet(zm, poly, body_top - 0.5, 0.5, white, inner=False, proud=0.05)      # the white cornice
    if params.get("dormers") and params.get("roof_shape", "hipped") == "hipped":
        _hip_dormers(zm, poly, body_top, rise, white, slate, float(params.get("dormer_spacing_m", 5.0)))
    m = Mesh()
    cx, cz = (float(v) for v in params.get("cupola_at_m", (0.0, 0.0)))
    w = float(params.get("cupola_w_m", 3.6))
    y0 = h + rise * 0.85
    prims.box(m, cx, cz, w + 0.6, w + 0.6, h + rise * 0.45, y0, white * 0.97)        # its plinth out of the roof
    _cupola(m, cx, cz, w, y0, white, dome)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def _hip_dormers(zm, poly, eave, rise, white, slate, spacing, inset=1.5, end=3.5, w=1.5):
    """Gabled white dormers in a row along every long wall of a hipped roof on any footprint (Carmichael's H plan,
    ref 02; campus_kit.dormers takes boxy footprints only): each one stands `inset` m up the slope from the wall,
    sitting on the roof surface itself (campus_buildings.Roof.height_at, the roof body_roof draws), its front a
    white wall with a dark sash under a small slate gable running back into the slope. 11 triangles each."""
    import numpy as np
    from shapely.geometry import Point
    from shapely.geometry.polygon import orient
    from campus_buildings import Roof
    spec = {"shape": "hipped", "across": False, "direction": None, "roof_height": rise, "roof_angle": 30}
    rf = Roof(poly, eave - 0.01, eave + rise, spec)
    if not rf.rise:
        return
    slope = rf.rise / max(rf.run, 0.05)
    glass = (0.16, 0.18, 0.22)
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            n = int((L - 2 * end) // spacing) + 1
            if L < 2 * end + w or n < 1:
                continue
            tx, tz = (bx - ax) / L, (bz - az) / L
            ox, oz = tz, -tx                                          # outward
            for k in range(n):
                s_ = L / 2 + (k - (n - 1) / 2) * spacing
                qx, qz = ax + tx * s_ - ox * inset, az + tz * s_ - oz * inset
                yr = float(rf.height_at(np.array([qx, qz])))
                if yr > eave + rise * 0.9 or yr < eave + 0.2:          # past the hip or off the slope
                    continue
                yw = yr + 1.7
                yg = yw + 0.65
                dd, dg = (yw - yr) / slope, (yg - yr) / slope
                # only on this wall's own slope: its whole depth nearer this wall than any other (no dormer
                # running into a crossing wing's slope by a re-entrant corner or a hip)
                back = [(qx - ox * dg + tx * e * w / 2, qz - oz * dg + tz * e * w / 2) for e in (-1, 0, 1)]
                if any(abs(p.exterior.distance(Point(bp)) - (inset + dg)) > 0.25 or not p.contains(Point(bp))
                       for bp in back):
                    continue
                lf = (qx - tx * w / 2, qz - tz * w / 2)
                rt = (qx + tx * w / 2, qz + tz * w / 2)
                ins = lambda pt, d: (pt[0] - ox * d, pt[1] - oz * d)
                zm.quad((lf[0], yr - 0.15, lf[1]), (rt[0], yr - 0.15, rt[1]), (rt[0], yw, rt[1]), (lf[0], yw, lf[1]),
                        white, out=(ox, 0.0, oz))
                pl = (qx - tx * 0.42 + ox * 0.03, qz - tz * 0.42 + oz * 0.03)
                pr = (qx + tx * 0.42 + ox * 0.03, qz + tz * 0.42 + oz * 0.03)
                zm.quad((pl[0], yr + 0.3, pl[1]), (pr[0], yr + 0.3, pr[1]), (pr[0], yw - 0.3, pr[1]),
                        (pl[0], yw - 0.3, pl[1]), glass, out=(ox, 0.0, oz))
                gf = (qx + ox * 0.12, qz + oz * 0.12)                 # the gable's apex, a little proud
                zm.tri((lf[0], yw, lf[1]), (rt[0], yw, rt[1]), (gf[0], yg, gf[1]), white, out=(ox, 0.0, oz))
                lb, rb, gb = ins(lf, dd), ins(rt, dd), ins((qx, qz), dg)
                zm.quad((lf[0], yw, lf[1]), (gf[0], yg, gf[1]), (gb[0], yg, gb[1]), (lb[0], yw, lb[1]), slate,
                        out=(-tx, 1.0, -tz))
                zm.quad((gf[0], yg, gf[1]), (rt[0], yw, rt[1]), (rb[0], yw, rb[1]), (gb[0], yg, gb[1]), slate,
                        out=(tx, 1.0, tz))
                zm.tri((lf[0], yr - 0.15, lf[1]), (lf[0], yw, lf[1]), (lb[0], yw, lb[1]), white * 0.9, out=(-tx, 0.0, -tz))
                zm.tri((rt[0], yr - 0.15, rt[1]), (rb[0], yw, rb[1]), (rt[0], yw, rt[1]), white * 0.9, out=(tx, 0.0, tz))


def eaton_hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    white = col(params, "stone_colour", "#ECE8DE")
    glass = (0.16, 0.18, 0.22)
    h = body_top - ground
    gs = float(params.get("ground_storey_m", 3.8))
    px0, px1 = (float(v) for v in params.get("pavilion_x_m", (-7.0, 4.5)))   # the front bump, local metres
    ez = f.world_dir(0, 1)
    ex = f.world_dir(1, 0)

    def local(x, z):
        return (x - f.cx) * ex[0] + (z - f.cz) * ex[1], (x - f.cx) * ez[0] + (z - f.cz) * ez[1]
    zf = -f.reach(0, -1)                                              # the bump's face (the footprint's front)
    zm = Mesh()
    outline_parapet(zm, poly, ground, gs, white * 0.96, proud=0.08, inner=False)          # the stone ground storey
    outline_parapet(zm, poly, body_top - 1.0, 1.6, white, proud=0.3)                     # cornice and low parapet

    def on_pavilion(x, z, o):
        lx, lz = local(x, z)
        return px0 - 0.3 <= lx <= px1 + 0.3 and lz < zf + 2.0
    footprint_windows(zm, poly, ground + 0.9, ground + gs - 0.5, min_edge=6.0, skip=on_pavilion, bay=3.4,
                      storey=3.0, w=1.2, h=1.8, rows=1)
    footprint_windows(zm, poly, ground + gs + 0.9, ground + gs + 4.9, min_edge=6.0, skip=on_pavilion, bay=3.4,
                      storey=4.0, w=1.5, h=3.2, arch=0.75, round_arch=True, rows=1)
    if h - gs > 7.5:
        footprint_windows(zm, poly, body_top - 3.0, body_top - 1.2, min_edge=6.0, skip=on_pavilion, bay=3.4,
                          storey=1.8, w=1.2, h=1.3, rows=1)
    m = Mesh()
    pm = Mesh()
    pw = px1 - px0
    prims.box(pm, 0, zf + 0.6, pw + 0.4, 1.4, 0.0, h - 0.95, white)  # the pavilion's stone face over the brick
    for x in (-pw / 2, pw / 2):                                       # its corner pilasters
        prims.box(pm, x, zf - 0.15, 1.0, 0.5, gs, h - 1.0, white * 1.04)
    depth = float(params.get("portico_depth_m", 2.2))
    ent = max(1.2, (h - gs - 1.0) * 0.16)
    top = portico(pm, pw - 1.2, zf, depth, int(params.get("columns", 4)), h - gs - ent - 0.2, white, roof=white * 0.9,
                  pediment=True, y0=gs)
    rise = (pw - 1.2) * 0.13
    zo = zf - depth - 0.36
    yo, ro = top - rise * 0.55, min(0.5, rise * 0.28)                 # the pediment's oculus
    pts = prims.ngon(0, yo, ro, 10)
    for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
        pm.tri((0, yo, zo), (bx, by, zo), (ax, ay, zo), glass, out=(0, 0, -1))
    prims.panel_z(pm, -1.1, 1.1, 0.0, gs - 0.6, zf - 0.07, (0.30, 0.22, 0.16), arch=0.6)   # the door
    steps(pm, pw * 0.5, zf, 2.4, 0.9, 4, white * 0.92)
    m.extend(pm.transformed(tx=(px0 + px1) / 2))
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"cupola_hall": cupola_hall, "eaton_hall": eaton_hall}
