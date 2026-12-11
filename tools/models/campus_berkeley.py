"""UC Berkeley landmark models (`type: model` in tools/campuses/berkeley.yaml).

Our own low-poly geometry from public facts, Street View and Google 3D aerials (reference only). John Galen
Howard's Beaux-Arts core in white Sierra granite under red clay tile hips.
  campanile   Sather Tower (1914, 93.6 m): a plain square granite shaft with a column of slit windows, clock
              faces just under the belfry, three tall round-arched openings a side behind a balustrade, a
              cornice, then a steep granite pyramid with four corner pinnacles and a copper-green lantern.
  doe         Doe Memorial Library (1911): the long north front to Memorial Glade, a giant order of pilasters with
              tall reading-room windows over a podium and a three-bay entrance pavilion; red tile hips round
              the perimeter ranges, a hipped central block and the green glass skylight lantern.
  wheeler     Wheeler Hall (1917): the south front, a terrace of nine round-arched red doors, ten giant Ionic
              columns over three storeys between end pavilions (the west one with a tall arched window), an
              attic storey, red tile hips round the light court, and the wide flight of steps.
"""
import math

import shapely.affinity
import shapely.geometry

from models import prims
from models.campus_kit import (CLOCK_GLOW, GLASS, DARK, Frame, body_roof, col, footprint_windows, glow_from, night, steps,
                              wall_windows, wash_box)
from zone_common import Mesh, hexrgb

IVORY = hexrgb("#EDE6D2")


def _rect(f, x0, x1, z0, z1):
    """A local-frame rectangle as a zone-coordinate polygon (for body_roof)."""
    r = shapely.geometry.box(x0, z0, x1, z1)
    r = shapely.affinity.rotate(r, f.yaw, origin=(0, 0))
    return shapely.affinity.translate(r, f.cx, f.cz)


def _arch_opening(m, x, y0, spring, hw, z, colour, facing=-1, segs=4):
    """A round-headed opening (door, belfry arch) on the plane z facing -z (facing=-1) or +z."""
    a, b = (x - hw, x + hw) if facing < 0 else (x + hw, x - hw)
    m.quad((a, y0, z), (b, y0, z), (b, spring, z), (a, spring, z), colour, out=(0, 0, facing))
    pts = [(x + hw * math.cos(math.pi * i / segs), spring + hw * math.sin(math.pi * i / segs)) for i in range(segs + 1)]
    if facing > 0:
        pts = pts[::-1]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        m.tri((x, spring, z), (ax, ay, z), (bx, by, z), colour, out=(0, 0, facing))


def _faces(build):
    """Run build(mesh, facing) for the -z face and rotate copies onto the other three faces of a square tower."""
    m = Mesh()
    for yaw in (0, 90, 180, 270):
        mm = Mesh()
        build(mm)
        m.extend(mm.transformed(yaw_deg=yaw))
    return m


def campanile(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    granite = col(params, "stone_colour", "#D8D5CC")
    spire = col(params, "spire_colour", "#BDBDB4")
    copper = col(params, "lantern_colour", "#6E9A86")
    shaft = body_top - ground                                   # the builder's extruded shaft (height_m)
    # the wider side, just proud of it: on the narrow one the dials and slit windows sat inside the extruded shaft
    w = max(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1)) + 0.04
    hw = w / 2
    top = float(params.get("total_m", 93.6))
    bel0, bel1 = shaft + 1.4, shaft + 13.0                      # belfry storey
    corn = bel1 + 1.6
    m = Mesh()
    prims.box(m, 0, 0, w + 2.4, w + 2.4, -1.0, 2.6, granite * 0.95)          # plinth
    prims.box(m, 0, 0, w + 1.0, w + 1.0, 2.6, 3.4, granite * 1.02)
    prims.box(m, 0, 0, w + 1.0, w + 1.0, shaft - 0.2, bel0, granite * 1.04)  # gallery ledge + balustrade
    prims.box(m, 0, 0, w - 1.6, w - 1.6, bel0, bel1, DARK)                   # the open bell chamber
    for sx in (-1, 1):                                                       # corner piers
        for sz in (-1, 1):
            prims.box(m, sx * (hw - 0.9), sz * (hw - 0.9), 1.8, 1.8, bel0, bel1, granite)
    prims.box(m, 0, 0, w + 1.2, w + 1.2, bel1, corn, granite * 1.05)         # cornice
    prims.box(m, 0, 0, w + 0.4, w + 0.4, corn, corn + 1.2, granite)          # attic band

    def face(mm):
        z = -hw - 0.04
        # slit windows up the shaft and the clock face under the belfry
        for k in range(7):
            y = 9.0 + k * (shaft - 22.0) / 6
            mm.quad((-0.35, y, z), (0.35, y, z), (0.35, y + 1.6, z), (-0.35, y + 1.6, z), GLASS, out=(0, 0, -1))
        cy, cr = shaft - 6.2, min(2.5, hw * 0.48)
        rim = prims.ngon(0, cy, cr, 12)
        for a, b in zip(rim, rim[1:] + rim[:1]):
            mm.tri((0, cy, z - 0.02), (b[0], b[1], z - 0.02), (a[0], a[1], z - 0.02), IVORY, out=(0, 0, -1))
        mm.quad((-0.12, cy, z - 0.05), (0.12, cy, z - 0.05), (0.12, cy + cr * 0.75, z - 0.05),
                (-0.12, cy + cr * 0.75, z - 0.05), DARK, out=(0, 0, -1))
        # three tall round-arched belfry openings: granite mullions, a lintel band, dark half-disc heads
        zb = -(hw - 0.8)
        inner = w - 3.6
        ow = (inner - 2 * 0.7) / 3
        spr = bel1 - 1.2 - ow / 2
        for k in (-1, 1):
            x = k * (ow / 2 + 0.35)
            prims.box(mm, x, zb, 0.7, 0.4, bel0, spr, granite)
        mm.quad((-inner / 2, spr, zb - 0.02), (inner / 2, spr, zb - 0.02), (inner / 2, bel1, zb - 0.02),
                (-inner / 2, bel1, zb - 0.02), granite, out=(0, 0, -1))
        for k in (-1, 0, 1):
            x = k * (ow + 0.7)
            _arch_opening(mm, x, spr - 0.01, spr, ow / 2, zb - 0.05, DARK, segs=4)
        prims.box(mm, 0, -hw + 0.2, w + 0.8, 0.5, bel0, bel0 + 1.1, granite * 1.06)   # balustrade
    m.extend(_faces(face))
    # the pyramid spire, its corner pinnacles and the lantern
    sb = corn + 1.2
    prims.frustum(m, 0, 0, hw * 1.02 * math.sqrt(2), 0.0, sb, top - 3.0, 4, spire, phase=math.pi / 4)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, sx * (hw - 0.4), sz * (hw - 0.4), 0.55, 0.0, sb, sb + 4.2, 4, granite * 1.04,
                          phase=math.pi / 4)
    prims.frustum(m, 0, 0, 0.75, 0.6, top - 4.6, top - 1.6, 6, copper)
    prims.frustum(m, 0, 0, 0.7, 0.0, top - 1.6, top, 6, copper)
    # night: the dials lit (behind the hands) and the shaft floodlit from the plinth (`night_wash` warm / orange)
    glow = Mesh()
    glow_from(glow, m, IVORY, CLOCK_GLOW, lift=0.015)
    wash_box(glow, 0, 0, w, w, 3.4, shaft, params.get("night_wash", "warm"))
    return night(f.place(m, ground), f.place(glow, ground))


def doe(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                      # front_deg ~344: local -z = the Memorial Glade front
    granite = col(params, "stone_colour", "#D6D2C6")
    tile = col(params, "roof_colour", "#A5553E")
    skylight = col(params, "skylight_colour", "#6F8577")
    h = body_top - ground
    half = min(f.reach(1, 0), f.reach(-1, 0))
    front, back = f.reach(0, -1), f.reach(0, 1)
    world = Mesh()
    # red tile hips: perimeter ranges round a hipped central block with a glass lantern (Google 3D)
    rn, rs, rw = float(params.get("north_range_m", 20.0)), 15.0, 14.0
    for (x0, x1, z0, z1, rise) in ((-half, half, -front, -front + rn, 6.5), (-half, half, back - rs, back, 5.0),
                                   (-half, -half + rw, -front + rn - 3, back - rs + 3, 5.0),
                                   (half - rw, half, -front + rn - 3, back - rs + 3, 5.0)):
        body_roof(world, _rect(f, x0, x1, z0, z1), body_top, rise, tile, granite)
    cz = (-front + rn + back - rs) / 2
    cs = min(2 * half - 2 * rw, back - rs - (-front + rn)) + 6.0
    body_roof(world, _rect(f, -cs / 2, cs / 2, cz - cs / 2, cz + cs / 2), body_top, 8.0, tile, granite)
    m = Mesh()
    # the north range's glazed ridge strip and the central lantern
    prims.gable(m, -half + 8, half - 8, -front + rn / 2 - 1.6, -front + rn / 2 + 1.6, h + 5.6, h + 7.2, skylight,
                skylight, ridge_axis="x")
    prims.frustum(m, 0, cz, cs * 0.24 * math.sqrt(2), cs * 0.04, h + 6.4, h + 10.5, 4, skylight, phase=math.pi / 4)
    # the Glade front: podium, giant pilasters with tall windows, a projecting entrance pavilion, attic
    zf = -front
    pod, cap = float(params.get("podium_m", 5.0)), h - 3.2
    prims.box(m, 0, zf + 0.3, 2 * half + 0.6, 1.0, cap, cap + 1.0, granite * 1.06)            # entablature
    prims.box(m, 0, zf + 0.3, 2 * half + 0.8, 1.2, h - 0.6, h + 0.6, granite * 1.02)          # parapet
    prims.box(m, 0, zf + 0.3, 2 * half + 0.4, 1.0, pod - 0.6, pod, granite * 1.05)            # sill course
    bays = int(params.get("bays", 13))
    span = 2 * half - 2.0
    step = span / bays
    for k in range(bays + 1):
        x = -span / 2 + k * step
        prims.box(m, x, zf - 0.25, 1.3, 0.7, pod, cap, granite * 1.03)                       # pilaster
    for k in range(bays):
        x = -span / 2 + (k + 0.5) * step
        ww = step * 0.56
        m.quad((x - ww / 2, pod + 1.4, zf - 0.06), (x + ww / 2, pod + 1.4, zf - 0.06),
               (x + ww / 2, cap - 1.2, zf - 0.06), (x - ww / 2, cap - 1.2, zf - 0.06), GLASS, out=(0, 0, -1))
        m.quad((x - ww * 0.35, 1.2, zf - 0.06), (x + ww * 0.35, 1.2, zf - 0.06),                # podium lights
               (x + ww * 0.35, pod - 1.6, zf - 0.06), (x - ww * 0.35, pod - 1.6, zf - 0.06), GLASS, out=(0, 0, -1))
    # the three-bay entrance pavilion stands 1.5 m proud, paired columns, door at the terrace
    pw = 3 * step
    prims.box(m, 0, zf - 0.75, pw, 1.5, 0, h + 0.4, granite * 0.99)
    for x in (-pw / 2 + 0.8, -pw / 2 + 2.0, pw / 2 - 2.0, pw / 2 - 0.8, -step / 2, step / 2):
        prims.frustum(m, x, zf - 1.9, 0.5, 0.44, pod, cap, 8, granite * 1.05, cap=False)
    for k in (-1, 0, 1):
        x = k * step
        m.quad((x - step * 0.28, pod + 1.4, zf - 1.52), (x + step * 0.28, pod + 1.4, zf - 1.52),
               (x + step * 0.28, cap - 1.2, zf - 1.52), (x - step * 0.28, cap - 1.2, zf - 1.52), GLASS, out=(0, 0, -1))
    m.quad((-1.6, 0.0, zf - 1.52), (1.6, 0.0, zf - 1.52), (1.6, 4.4, zf - 1.52), (-1.6, 4.4, zf - 1.52), DARK,
           out=(0, 0, -1))
    # the terrace wall along the front
    prims.box(m, 0, zf - 4.0, 2 * half - 6, 0.8, -0.5, 1.2, granite * 0.97)
    world.extend(f.place(m, ground))
    # the other three sides: tall round-headed windows over a podium row (zone coords, the extruded body)
    fx, fz = f.world_dir(0, -1)

    def is_front(x, z, out):
        return out[0] * fx + out[1] * fz > 0.8

    footprint_windows(world, poly, ground + 1.2, ground + pod - 1.2, skip=is_front, rows=1, bay=5.0, w=1.6, h=2.0)
    footprint_windows(world, poly, ground + pod + 1.0, ground + cap - 1.0, skip=is_front, rows=1, bay=5.0, w=2.4,
                      h=7.0, arch=1.2, round_arch=True)
    return world


def wheeler(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                      # front_deg ~164: local -z = the south front
    granite = col(params, "stone_colour", "#E2DACB")
    tile = col(params, "roof_colour", "#A5553E")
    door = col(params, "door_colour", "#6E2A22")
    h = body_top - ground
    half = min(f.reach(1, 0), f.reach(-1, 0))
    front, back = f.reach(0, -1), f.reach(0, 1)
    world = Mesh()
    d = float(params.get("range_m", 14.0))       # red tile hips round the light court
    for (x0, x1, z0, z1) in ((-half, half, -front, -front + d), (-half, half, back - d, back),
                             (-half, -half + d, -front + d - 3, back - d + 3), (half - d, half, -front + d - 3, back - d + 3)):
        body_roof(world, _rect(f, x0, x1, z0, z1), body_top, 5.5, tile, granite)
    m = Mesh()
    zf = -front
    pod = float(params.get("podium_m", 6.0))
    att = h - 4.2
    pav = float(params.get("pavilion_m", 11.0))  # end pavilion width
    cx0, cx1 = -half + pav, half - pav
    # attic storey, cornice and the podium course
    prims.box(m, 0, zf + 0.2, 2 * half + 0.8, 1.2, att - 0.8, att, granite * 1.05)
    prims.box(m, 0, zf + 0.2, 2 * half + 1.0, 1.4, h - 0.6, h + 0.4, granite * 1.04)
    prims.box(m, 0, zf - 0.1, 2 * half, 0.8, pod - 0.5, pod + 0.3, granite * 1.06)
    for x in (-half + pav / 2, half - pav / 2):  # end pavilions stand forward
        prims.box(m, x, zf - 0.6, pav, 1.2, 0, h + 0.4, granite * 0.99)
    # ten giant Ionic columns over three storeys, with windows between
    n = int(params.get("columns", 10))
    span = cx1 - cx0 - 2.0
    for k in range(n):
        x = cx0 + 1.0 + span * k / (n - 1)
        prims.frustum(m, x, zf - 1.3, 0.55, 0.48, pod + 0.3, att - 0.8, 8, granite * 1.05, cap=False)
        prims.box(m, x, zf - 1.3, 1.5, 1.5, att - 1.4, att - 0.8, granite * 1.08)
    for k in range(n - 1):
        x = cx0 + 1.0 + span * (k + 0.5) / (n - 1)
        wall_windows(m, (x - 1.6, zf - 0.06), (x + 1.6, zf - 0.06), pod + 1.0, att - 1.4, (0, -1), bay=3.2, rows=3,
                     w=1.5, h=2.5, margin=0.0)
    m.quad((cx0, att + 0.6, zf - 0.06), (cx1, att + 0.6, zf - 0.06), (cx1, h - 1.2, zf - 0.06),
           (cx0, h - 1.2, zf - 0.06), granite * 0.97, out=(0, 0, -1))
    wall_windows(m, (cx0, zf - 0.08), (cx1, zf - 0.08), att + 0.6, h - 1.0, (0, -1), bay=4.0, rows=1, w=1.2, h=1.2)
    # the terrace arcade: nine round-arched red doors under fanlights
    for k in range(9):
        x = cx0 + 2.0 + (cx1 - cx0 - 4.0) * (k + 0.5) / 9
        _arch_opening(m, x, 0.0, 3.4, 1.0, zf - 0.08, door)
        _arch_opening(m, x, 3.4, 3.42, 1.0, zf - 0.1, GLASS * 0.9, segs=4)
    # pavilions: the west one's tall arched window (local +x), square sashes in both, arched ground door
    for sgn in (-1, 1):
        xc = sgn * (half - pav / 2)
        zp = zf - 1.26
        if sgn > 0:                              # local +x is west with the front to the south
            _arch_opening(m, xc, pod + 1.2, att - 4.0, 2.0, zp, GLASS)
        else:
            wall_windows(m, (xc - pav / 2, zp), (xc + pav / 2, zp), pod + 1.0, att - 1.0, (0, -1), bay=pav / 2,
                         rows=3, w=1.6, h=2.4, margin=0.6)
        _arch_opening(m, xc, 0.0, 3.4, 1.1, zp, door)
        wall_windows(m, (xc - pav / 2, zp), (xc + pav / 2, zp), att + 0.6, h - 1.0, (0, -1), bay=pav / 2, rows=1,
                     w=1.3, h=1.4, margin=0.6)
    # the wide flight of steps down from the terrace
    steps(m, cx1 - cx0 + 6.0, zf - 1.6, 5.0, 1.4, 5, granite * 0.93)
    world.extend(f.place(m, ground))
    fx, fz = f.world_dir(0, -1)

    def is_front(x, z, out):
        return out[0] * fx + out[1] * fz > 0.8

    footprint_windows(world, poly, ground + 1.2, ground + att - 0.8, skip=is_front, bay=3.8, storey=3.9, w=1.4,
                      h=2.3)
    return world


MODELS = {"campanile": campanile, "doe": doe, "wheeler": wheeler}
