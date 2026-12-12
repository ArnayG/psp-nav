"""William & Mary landmark models (`type: model` in tools/campuses/william-mary.yaml).

Our own low-poly geometry from public facts, USGS 3DEP LiDAR and Commons photos (reference only). The Ancient
Campus at the head of Duke of Gloucester Street is Virginia Georgian: Flemish-bond orange-red brick, white wood
sash and cornices, grey slate or shingle hipped roofs with dormers and tall brick chimney stacks.
  wren            The Sir Christopher Wren Building (1695-1700, rebuilt 1716 and 1930s): a three-storey main block
                  under a hipped roof with a row of dormers each side, a pedimented centre pavilion over the arched
                  east door and its iron balcony, a white clock cupola on the ridge, and the chapel and Great Hall
                  wings running back west with tall round-headed windows.
  georgian_house  The Brafferton (1723) and the President's House (1732), the twin blocks either side of the Wren
                  yard: two storeys of brick with a rubbed-brick belt course, a white cornice, a hipped roof with
                  dormers and two tall chimneys, a pedimented door case.
"""
import math

from shapely.geometry import Point, Polygon

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, dial, dormers, footprint_windows, outline_parapet
from zone_common import Mesh, hexrgb

WHITE = "#ECE8DE"          # painted sash, cornices, the cupola
DOOR = hexrgb("#2F2A24")
IRON = hexrgb("#1E1E1E")


def _chimney(m, x, z, w, d, y0, y1, brick):
    """A brick stack with a corbelled cap course (local coords)."""
    prims.box(m, x, z, w, d, y0, y1, brick)
    prims.box(m, x, z, w + 0.3, d + 0.3, y1 - 0.5, y1, brick * 0.9)


def _door_case(m, x, z, facing, width, height, wood, arch=False, pediment=True):
    """A white door case on the wall plane z (local), facing -z (-1) or +z (1): surround, dark leaf, and a small
    pediment hood (or a round head)."""
    zz = z + facing * 0.05
    prims.panel_z(m, x - width / 2 - 0.35, x + width / 2 + 0.35, 0.0, height + 0.35, zz, wood, facing=facing,
                  arch=(width / 2 + 0.35) if arch else 0.0)
    prims.panel_z(m, x - width / 2, x + width / 2, 0.0, height, zz + facing * 0.03, DOOR, facing=facing,
                  arch=width / 2 if arch else 0.0)
    if pediment and not arch:
        y = height + 0.45
        w = width / 2 + 0.7
        a, b, c = (x - w, y, zz + facing * 0.08), (x + w, y, zz + facing * 0.08), (x, y + 0.75, zz + facing * 0.08)
        m.tri(*((a, b, c) if facing < 0 else (a, c, b)), wood, out=(0, 0, facing))
        prims.box(m, x, zz + facing * 0.15, 2 * w, 0.3, y - 0.2, y, wood)


def _dormers(m, xs, z_eave, side, eave, rise, run, slate, wood, w=1.7, hf=2.0):
    """Gabled dormers (local coords) on the hipped roof slope rising from the eave line z = z_eave toward the
    ridge, `side` -1 for a front (-z) eave or 1 for a back one: a white front with a sash, slate cheeks buried in
    the slope behind, a little gable roof."""
    d0 = run * 0.3
    y0 = eave + rise * 0.3 - 0.25
    yt = y0 + 0.25 + hf
    d1 = d0 + hf * run / rise
    zf, zb = z_eave - side * d0, z_eave - side * d1
    for x in xs:
        prims.box(m, x, (zf + zb) / 2, w, abs(zb - zf), y0, yt, slate)
        prims.panel_z(m, x - w / 2, x + w / 2, y0, yt, zf + side * 0.02, wood, facing=side)
        prims.panel_z(m, x - w * 0.3, x + w * 0.3, y0 + 0.3, yt - 0.25, zf + side * 0.05, GLASS, facing=side)
        z0, z1 = sorted((zf + side * 0.2, zb))
        prims.gable(m, x - w / 2 - 0.15, x + w / 2 + 0.15, z0, z1, yt, yt + w * 0.45, wood, slate, ridge_axis="z")


def _band(f, poly, z0, z1):
    """The part of the footprint between local depths z0..z1 (behind the front), as a zone-coords polygon."""
    ring = [f.to_world(x, z) for x, z in ((-200, z0), (200, z0), (200, z1), (-200, z1))]
    return poly.intersection(Polygon(ring))


def wren(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg 90: the east front up Duke of Gloucester Street
    brick = col(params, "wall_colour", "#A0573F")
    slate = col(params, "roof_colour", "#50555B")
    wood = col(params, "trim_colour", WHITE)
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 5.5))
    wing_rise = float(params.get("wing_rise_m", 4.5))
    front = f.reach(0, -1)
    depth = float(params.get("main_depth_m", 14.8))
    main = _band(f, poly, -front - 1.0, -front + depth)
    wings = [g for g in getattr(poly.difference(main), "geoms", [poly.difference(main)])
             if g.geom_type == "Polygon" and g.area > 25.0]
    zm = Mesh()
    body_roof(zm, main, body_top, rise, slate, brick, shape="hipped")
    for w in wings:
        body_roof(zm, w, body_top, wing_rise, slate, brick, shape="hipped")
    zm.extend(dormers(main, body_top, body_top + rise, "hipped", slate, wood, GLASS, spacing=4.4, width=1.5))
    storeys = int(params.get("storeys", 3))
    sh = (h - 1.4) / storeys
    near_wing = [w.buffer(0.4) for w in wings]
    in_main = main.buffer(0.4)

    def main_skip(x, z, out):                     # the front door bay is the pavilion's
        return any(g.contains(Point(x + out[0] * 0.5, z + out[1] * 0.5)) for g in near_wing)

    for frame, (ww, hh, colour, proud) in ((True, (1.45, 2.3, wood, 0.03)), (False, (1.1, 1.95, GLASS, 0.06))):
        footprint_windows(zm, main, ground + 1.0, body_top - 0.6, min_edge=6.0, skip=main_skip, bay=3.0,
                          storey=sh, w=ww, h=hh, rows=storeys, colour=colour, proud=proud)
    wing_polys = [w for w in wings]
    for ww, hh, colour, proud in ((1.9, h * 0.5 + 0.3, wood, 0.03), (1.5, h * 0.5, GLASS, 0.06)):
        for w in wing_polys:                      # the chapel and Great Hall: one row of tall round-headed windows
            footprint_windows(zm, w, ground + h * 0.3, ground + h * 0.3 + h * 0.5 + 0.4, min_edge=6.0,
                              skip=lambda x, z, out: in_main.contains(Point(x, z)), bay=3.6, storey=h * 0.55,
                              w=ww, h=hh, rows=1, colour=colour, proud=proud, round_arch=True, arch=ww / 2)
    outline_parapet(zm, poly, body_top - 0.55, 0.55, wood, proud=0.06, inner=False)      # the white cornice
    outline_parapet(zm, poly, ground, 1.0, brick * 0.82, proud=0.08, inner=False)         # the water table
    m = Mesh()
    pw = float(params.get("pavilion_w_m", 9.0))
    zf = -front
    prims.box(m, 0, zf + 0.35, pw, 0.9, 0, h, brick * 1.03)                                # the centre pavilion
    prims.gable(m, -pw / 2 - 0.3, pw / 2 + 0.3, zf - 0.25, zf + 1.6, h, h + pw * 0.24, wood, slate, ridge_axis="z")
    prims.panel_z(m, -0.5, 0.5, h + pw * 0.06, h + pw * 0.15, zf - 0.27, GLASS, facing=-1)  # tympanum oculus
    _door_case(m, 0, zf - 0.1, -1, 2.2, 3.4, wood, arch=True)
    prims.box(m, 0, zf - 0.75, 4.2, 1.4, sh + 0.75, sh + 0.95, IRON)                       # the iron balcony
    prims.panel_z(m, -2.1, 2.1, sh + 0.95, sh + 1.9, zf - 1.45, IRON, facing=-1)
    prims.box(m, 0, zf - 1.4, 4.0, 2.4, 0.0, 0.9, stone)                                   # the front steps
    mid = zf + depth / 2 - 0.5
    ridge = h + rise
    half = min(f.reach(1, 0), f.reach(-1, 0))
    for sx in (-1, 1):                            # the tall stacks near each hip
        for dz in (-2.2, 2.2):
            _chimney(m, sx * (half - 6.5), mid + dz, 2.2, 1.3, h + rise * 0.3, ridge + 2.6, brick * 0.95)
    cw = float(params.get("cupola_w_m", 3.0))     # the clock cupola: square base, octagonal stage, bell cap
    y0 = ridge - 0.8
    prims.box(m, 0, mid, cw, cw, y0, y0 + 2.6, wood)
    for face in range(4):
        dm = Mesh()
        dial(dm, 0, y0 + 1.6, -cw / 2 - 0.01, cw * 0.28, hexrgb("#F4F1E8"), -1, rim_col=hexrgb("#2B2B2B"))
        m.extend(dm.transformed(yaw_deg=90 * face, tx=0, tz=mid))
    prims.box(m, 0, mid, cw + 0.3, cw + 0.3, y0 + 2.6, y0 + 2.85, wood * 1.03)
    top = y0 + 2.85
    prims.frustum(m, 0, mid, cw * 0.42, cw * 0.42, top, top + 2.2, 8, wood, cap=False)
    prims.frustum(m, 0, mid, cw * 0.34, cw * 0.34, top + 0.4, top + 1.9, 8, GLASS * 0.8, cap=False)
    prims.dome(m, 0, mid, cw * 0.47, top + 2.2, cw * 0.45, 8, 3, slate)
    prims.frustum(m, 0, mid, 0.1, 0.0, top + 2.2 + cw * 0.45, top + 3.9 + cw * 0.45, 4, hexrgb("#8F713D"))
    out = f.place(m, ground)
    out.extend(zm)
    return out


def georgian_house(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    brick = col(params, "wall_colour", "#9C5A44")
    slate = col(params, "roof_colour", "#55534F")
    wood = col(params, "trim_colour", WHITE)
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 4.2))
    storeys = int(params.get("storeys", 2))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, brick, shape="hipped")
    sh = (h - 1.2) / storeys
    for ww, hh, colour, proud in ((1.3, 2.3, wood, 0.03), (1.0, 1.95, GLASS, 0.06)):
        footprint_windows(zm, poly, ground + 1.0, body_top - 0.4, min_edge=6.0, bay=2.9, storey=sh, w=ww, h=hh,
                          rows=storeys, colour=colour, proud=proud)
    outline_parapet(zm, poly, ground + 1.0 + sh - 0.15, 0.35, brick * 1.12, proud=0.04, inner=False)   # belt course
    outline_parapet(zm, poly, body_top - 0.45, 0.45, wood, proud=0.06, inner=False)                      # cornice
    outline_parapet(zm, poly, ground, 0.9, brick * 0.82, proud=0.06, inner=False)                       # water table
    m = Mesh()
    front, back = f.reach(0, -1), f.reach(0, 1)
    half = min(f.reach(1, 0), f.reach(-1, 0))
    for z, facing in ((-front, -1), (back, 1)):
        _door_case(m, 0, z, facing, 1.5, 2.9, wood)
        prims.box(m, 0, z + facing * 0.7, 2.6, 1.4, 0.0, 0.8, stone)                       # the stoop
    run = min(half, (front + back) / 2)
    n = int(params.get("dormers", 3))
    xs = [half * 0.45 * (2 * k / (n - 1) - 1) for k in range(n)] if n > 1 else [0.0]
    for z, side in ((-front, -1), (back, 1)):
        _dormers(m, xs, z, side, h, rise, run, slate, wood)
    ridge_half = max(0.5, half - run)
    for sx in (-1, 1):                            # two tall stacks rising through the roof near its ends
        _chimney(m, sx * max(ridge_half, half - 4.0), (back - front) / 2, 1.9, 1.1, h + rise * 0.3,
                 h + rise + float(params.get("chimney_m", 2.2)), brick * 0.95)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"wren": wren, "georgian_house": georgian_house}
