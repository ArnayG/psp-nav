"""Duke University landmark models (`type: model` in tools/campuses/duke.yaml).

Our own low-poly geometry from public facts, Commons photos and Google 3D aerials (visual reference only).
West Campus is Collegiate Gothic (Horace Trumbauer / Julian Abele, 1930-35) in Hillsborough bluestone: a dark
grey-brown random ashlar with tan and rust stones, pale limestone trim and mullions, steep dark slate gables.
  chapel    Duke Chapel (1930-35): a long nave under a steep slate gable running NW from the entrance, transepts
            and choir at the NW end, and the 64 m (210 ft) entrance tower over the main portal on the SE front
            (after Canterbury's Bell Harry Tower): octagonal corner buttress-turrets ending in pinnacles above a
            pierced parapet, two tall belfry lancets a face, a deep pointed portal in a limestone surround.
  hall      a Gothic range (Allen Building, Rubenstein Library): steep slate gable along the footprint's long
            axis, pointed and square-headed mullioned windows, and an optional square tower (flat crenellated
            top with corner turrets) at `tower_at_m` [right, back] of the footprint centre in the front frame.
"""
from models import prims
from models.campus_kit import (GLASS, WINDOW_GLOW, Frame, box_windows, col, footprint_windows, glow_from, night,
                              wall_windows)
from zone_common import Mesh, hexrgb

LIME = "#B9AF9C"            # limestone trim, portal surrounds, mullions (Commons photos)


def _lancets(m, x0, x1, z, y0, y1, n, facing, width=None, colour=GLASS):
    """Tall pointed dark windows on a plane at local z (facing -1 = toward -z, +1 = +z)."""
    step = (x1 - x0) / n
    w = width or step * 0.45
    zz = z + facing * 0.06
    for k in range(n):
        x = x0 + step * (k + 0.5)
        a, b = (x - w / 2, x + w / 2) if facing < 0 else (x + w / 2, x - w / 2)
        m.quad((a, y0, zz), (b, y0, zz), (b, y1, zz), (a, y1, zz), colour, out=(0, 0, facing))
        m.tri((a, y1, zz), (b, y1, zz), (x, y1 + w * 0.9, zz), colour, out=(0, 0, facing))


def _four_faces(m, w, d, fn):
    """Call fn(mesh, half_width_along_face, plane_offset, facing) for the four faces of a w x d box at the
    origin, rotating the side faces into place."""
    for face in (-1, 1):
        fn(m, w / 2, face * d / 2, face)
        side = Mesh()
        fn(side, d / 2, face * w / 2, face)
        m.extend(side.transformed(yaw_deg=90))


def _turret_top(m, cx, cz, w, d, y, stone, parapet=1.6, turret_r=1.4, turret_h=4.0, pin_h=5.0, merlons=True,
                sides=8, mid_pins=False):
    """A parapet on a w x d tower top at y (battlemented, or a plain pierced band), octagonal corner turrets
    from 3 m below the parapet with tall pinnacles; mid_pins adds a pinnacle at each side's middle."""
    if merlons:
        prims.box(m, cx, cz, w, d, y - 0.05, y + parapet * 0.45, stone * 0.97)
        n = max(3, int(w / 2.2))
        for side in (-1, 1):
            for k in range(0, n, 2):
                x = cx - w / 2 + w * (k + 0.5) / n
                prims.box(m, x, cz + side * (d / 2 - 0.3), w / n, 0.6, y, y + parapet, stone)
                z = cz - d / 2 + d * (k + 0.5) / n
                prims.box(m, cx + side * (w / 2 - 0.3), z, 0.6, d / n, y, y + parapet, stone)
    else:
        prims.box(m, cx, cz, w + 0.4, d + 0.4, y - 0.05, y + parapet, stone * 0.97)
    for sx in (-1, 1):
        for sz in (-1, 1):
            tx, tz = cx + sx * (w / 2 - turret_r * 0.5), cz + sz * (d / 2 - turret_r * 0.5)
            prims.frustum(m, tx, tz, turret_r, turret_r, y - 3.0, y + turret_h, sides, stone * 1.02, cap=False)
            prims.frustum(m, tx, tz, turret_r * 1.1, 0.0, y + turret_h, y + turret_h + pin_h, sides, stone * 1.06)
    if mid_pins:
        for px, pz in ((cx, cz - d / 2), (cx, cz + d / 2), (cx - w / 2, cz), (cx + w / 2, cz)):
            prims.frustum(m, px, pz, turret_r * 0.55, 0.0, y + parapet, y + parapet + pin_h * 0.8, 4,
                          stone * 1.06, cap=False)


def chapel(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                        # front_deg 120: local -z = the SE entrance front
    wall = col(params, "wall_colour", "#857B6E")
    lime = col(params, "trim_colour", LIME)
    slate = col(params, "roof_colour", "#566069")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    nave_half = float(params.get("nave_half_m", 8.0))
    rise = float(params.get("roof_rise_m", 9.0))
    tw = float(params.get("tower_w_m", 15.0))
    top = float(params.get("tower_m", 64.0))       # to the pinnacle tips
    parapet_y = top - 9.0
    t0, t1 = params.get("transept_m", (5.0, 36.0))  # transept span along the axis (local +z from the centre)
    t_half = float(params.get("transept_half_m", 18.0))
    tz = -front + tw / 2                           # the tower stands on the front
    m = Mesh()
    # nave: a steep slate gable from the tower to the choir end, a cross gable over the transepts
    prims.gable(m, -nave_half, nave_half, tz + tw / 2 - 0.5, back - 1.0, h, h + rise, wall, slate, ridge_axis="z")
    prims.gable(m, -t_half, t_half, t0 + 1.0, t1 - 1.0, h, h + rise * 0.95, wall, slate, ridge_axis="x")
    # a ridge row of small pinnacles along the clerestory (the nave's skyline in the street photos)
    for z in range(int(tz + tw / 2 + 4), int(t0), 6):
        for x in (-nave_half - 0.2, nave_half + 0.2):
            prims.frustum(m, x, z, 0.55, 0.0, h - 0.5, h + 3.2, 4, wall * 1.05, cap=False)
    # great windows: the transept ends and the choir end
    for facing, x in ((-1, -t_half), (1, t_half)):
        mm = Mesh()
        _lancets(mm, t0 + 6, t1 - 6, x * facing, h * 0.35, h * 0.9, 1, facing, width=min(9.0, (t1 - t0) * 0.35))
        m.extend(mm.transformed(yaw_deg=-90 * facing * facing))
    _lancets(m, -4, 4, back - 0.9, h * 0.35, h * 0.9, 1, 1, width=6.0)
    glow = Mesh()                                  # night: the great windows lit from inside (not the tower's)
    glow_from(glow, m, GLASS, WINDOW_GLOW)
    # the entrance tower
    prims.box(m, 0, tz, tw, tw, 0, parapet_y, wall)
    for sx in (-1, 1):                             # stepped octagonal corner buttresses
        for sz in (-1, 1):
            prims.frustum(m, sx * (tw / 2 + 0.5), tz + sz * (tw / 2 + 0.5), 1.9, 1.5, 0, parapet_y - 3.0, 8,
                          wall * 0.98, cap=False)
    tower = Mesh()

    def belfry(mm, half, off, facing):
        _lancets(mm, -half + 2.4, half - 2.4, off, parapet_y - 16.0, parapet_y - 4.5, 2, facing, width=2.1)
        _lancets(mm, -half + 3.5, half - 3.5, off, h + 3.0, h + 10.0, 2, facing, width=1.4)     # mid stage

    _four_faces(tower, tw, tw, belfry)
    # string courses where the stages step (limestone)
    for y in (h + 1.0, parapet_y - 18.0):
        prims.box(tower, 0, 0, tw + 0.5, tw + 0.5, y, y + 0.5, lime)
    _turret_top(tower, 0, 0, tw, tw, parapet_y, wall, parapet=2.0, turret_r=1.8, turret_h=3.5,
                pin_h=top - parapet_y - 3.5, merlons=False, sides=8, mid_pins=True)
    m.extend(tower.transformed(tz=tz))
    # the main portal: a deep pointed arch in a limestone surround, dark oak doors
    fz = -front - 0.08
    pw = float(params.get("portal_w_m", 5.5))
    prims.panel_z(m, -pw / 2 - 1.2, pw / 2 + 1.2, 0.0, 9.5, fz - 0.05, lime, facing=-1, arch=4.0)
    prims.panel_z(m, -pw / 2, pw / 2, 0.0, 7.5, fz - 0.12, hexrgb("#4A3A2C"), facing=-1, arch=3.2)
    # nave aisle and clerestory windows round the extruded body, but not behind the tower
    wx, wz = f.to_world(0, tz)
    zm = Mesh()
    footprint_windows(zm, poly, ground + 4.0, body_top - 2.0, min_edge=5.0, bay=5.5, storey=30.0, w=2.0, h=9.0,
                      arch=1.8, rows=1,
                      skip=lambda x, z, o: abs(x - wx) < tw / 2 + 3 and abs(z - wz) < tw / 2 + 3)
    out = f.place(m, ground)
    out.extend(zm)
    glow = f.place(glow, ground)
    glow_from(glow, zm, GLASS, WINDOW_GLOW)
    return night(out, glow)


def hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#857B6E")
    lime = col(params, "trim_colour", LIME)
    slate = col(params, "roof_colour", "#525860")
    h = body_top - ground
    m = Mesh()
    zm = Mesh()
    rise = float(params.get("roof_rise_m", 7.0))
    # steep slate roof over the whole range (follows the outline; ridge along each wing)
    from models.campus_kit import body_roof
    body_roof(zm, poly, body_top, rise, slate, wall, shape=params.get("roof_shape", "gabled"))
    storeys = int(params.get("storeys", 3))
    footprint_windows(zm, poly, ground + 1.2, body_top - 0.8, min_edge=5.0, bay=3.6, storey=(h - 2) / storeys,
                      w=1.8, h=2.2, rows=storeys, colour=GLASS)
    if params.get("tower_at_m") is not None:
        tx, tzb = params["tower_at_m"]
        tw = float(params.get("tower_w_m", 9.0))
        top = float(params.get("tower_m", 30.0))
        t = Mesh()
        prims.box(t, 0, 0, tw, tw, 0, top - 1.5, wall)

        def belfry(mm, half, off, facing):
            _lancets(mm, -half + 1.4, half - 1.4, off, top - 9.0, top - 3.0, 2, facing, width=1.3)

        _four_faces(t, tw, tw, belfry)
        box_windows(t, 0, 0, tw, tw, 2.0, top - 10.0, bay=3.5, storey=4.0, w=1.3, h=2.3, arch=0.8)
        _turret_top(t, 0, 0, tw, tw, top - 1.5, wall, parapet=1.5, turret_r=0.9, turret_h=2.5, pin_h=2.5,
                    merlons=True, sides=6)
        m.extend(t.transformed(tx=tx, tz=tzb))
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"chapel": chapel, "hall": hall}
