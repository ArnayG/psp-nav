"""University of Maryland landmark models (`type: model` in tools/campuses/maryland.yaml).

Our own low-poly geometry from public facts, USGS 3DEP LiDAR and photos (visual reference only).
  memorial_chapel  Memorial Chapel (1952): Georgian Revival red brick on a cross plan under slate gables (the nave,
                   the transept where the plan is widest, the lower apse), a white cornice, tall round-headed
                   windows, and on its east front the square brick tower carrying the white Wren-Gibbs steeple: a
                   square belfry stage with corner pilasters and arched openings, an octagonal stage, an octagonal
                   lantern and the slender spire, about 47 m (3DEP LiDAR).
"""
from models import prims
from models.campus_kit import GLASS, Frame, col, footprint_windows, outline_parapet
from models.campus_notre_dame import _half_at, _span_half
from zone_common import Mesh, hexrgb

DARK = hexrgb("#41474B")
METAL = hexrgb("#8F713D")


def _openings(m, cx, cz, half, y0, y1, faces=4, w=1.0, arch=0.5):
    """Round-headed dark openings (arch triangle heads) on the faces of a stage `half` from its centre."""
    for k in range(faces):
        mm = Mesh()
        prims.panel_z(mm, -w / 2, w / 2, y0, y1, -half - 0.04, DARK, facing=-1, arch=arch)
        m.extend(mm.transformed(yaw_deg=360.0 * k / faces, tx=cx, tz=cz))


def georgian_steeple(m, z, w, y0, top, white):
    """A white Georgian (Wren-Gibbs) steeple on a square tower (local coords, centre (0, z), from y0 to top): a
    square belfry stage with corner pilasters, a cornice and arched openings; an octagonal stage with arched
    openings; a smaller octagonal lantern; and the slender spire with a finial."""
    s = max(6.0, top - y0)
    w1 = w * 0.92
    a, b = y0, y0 + s * 0.20                       # the square stage
    prims.box(m, 0, z, w1, w1, a, b, white)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (w1 / 2 - 0.15), z + sz * (w1 / 2 - 0.15), 0.5, 0.5, a, b, white * 1.04)
    _openings(m, 0, z, w1 / 2, a + (b - a) * 0.2, a + (b - a) * 0.72, w=w1 * 0.32, arch=w1 * 0.16)
    prims.box(m, 0, z, w1 + 0.5, w1 + 0.5, b, b + 0.5, white * 1.05)
    r2 = w1 * 0.46                                 # the octagonal stage
    c, d = b + 0.5, b + 0.5 + s * 0.15
    prims.frustum(m, 0, z, r2, r2, c, d, 8, white, cap=False)
    _openings(m, 0, z, r2 * 0.92, c + (d - c) * 0.18, c + (d - c) * 0.7, faces=8, w=r2 * 0.5, arch=r2 * 0.25)
    prims.frustum(m, 0, z, r2 + 0.3, r2 + 0.3, d, d + 0.4, 8, white * 1.05)
    r3 = r2 * 0.7                                  # the lantern
    e, g = d + 0.4, d + 0.4 + s * 0.10
    prims.frustum(m, 0, z, r3, r3, e, g, 8, white, cap=False)
    _openings(m, 0, z, r3 * 0.92, e + (g - e) * 0.2, e + (g - e) * 0.75, faces=8, w=r3 * 0.45, arch=r3 * 0.2)
    prims.frustum(m, 0, z, r3 + 0.2, r3 * 0.9, g, g + 0.4, 8, white * 1.05)
    prims.frustum(m, 0, z, r3 * 0.9, 0.0, g + 0.4, top - 1.2, 8, white)            # the spire
    prims.frustum(m, 0, z, 0.25, 0.0, top - 1.4, top, 6, METAL)                     # the finial


def memorial_chapel(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                        # front_deg 90: the steeple front faces east (3DEP LiDAR peak)
    brick = col(params, "wall_colour", "#8E4A3A")
    slate = col(params, "roof_colour", "#4F545A")
    white = col(params, "trim_colour", "#EEEBE6")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 7.0))
    front, back = f.reach(0, -1), f.reach(0, 1)
    tw = float(params.get("tower_w_m", 8.0))
    tz = -front + tw / 2 + float(params.get("tower_from_front_m", 0.5))
    m = Mesh()
    # gables on the cross plan's own walls (the Notre Dame Basilica method): the nave from behind the tower,
    # the transept where the plan is widest, the apse under a lower gable where the plan narrows again
    zs = [-front + 0.5 * k for k in range(int((front + back - 1.0) / 0.5) + 1)]
    hs = [_half_at(f, poly, z) for z in zs]
    wide = max(hs)
    nave_zs = [z for z, hz in zip(zs, hs) if z > tz + tw / 2]
    hn = (_span_half(f, poly, nave_zs[0], nave_zs[-1]) or 8.0) if nave_zs else 8.0
    on = [z for z, hz in zip(zs, hs) if hz >= hn - 0.6 and z > tz - tw / 2]
    n0, n1 = (min(on), max(on)) if on else (tz, back - 1.0)
    prims.gable(m, -hn - 0.2, hn + 0.2, n0 - 0.2, n1 + 0.3, h, h + rise, brick, slate, ridge_axis="z")
    if wide >= hn + 3.0:
        tr = [z for z, hz in zip(zs, hs) if hz >= wide - 0.8]
        prims.gable(m, -wide - 0.2, wide + 0.2, min(tr) - 0.25, max(tr) + 0.25, h, h + rise * 0.95, brick, slate,
                    ridge_axis="x")
    apse = [(z, hz) for z, hz in zip(zs, hs) if z > n1 + 0.3 and hz > 1.0]
    if apse:
        ah = min(hz for _, hz in apse)
        prims.gable(m, -ah - 0.2, ah + 0.2, n1, apse[-1][0] + 0.3, h, h + rise * ah / max(hn, 1.0), brick, slate,
                    ridge_axis="z")
    # the tower: brick to above the ridge, a white cornice, then the white steeple
    t_top = h + rise + 1.5
    prims.box(m, 0, tz, tw, tw, 0.0, t_top, brick)
    prims.box(m, 0, tz, tw + 0.5, tw + 0.5, t_top, t_top + 0.6, white)
    _openings(m, 0, tz, tw / 2, h + 0.5, t_top - 1.2, w=tw * 0.25, arch=tw * 0.12)
    georgian_steeple(m, tz, tw, t_top + 0.6, float(params.get("steeple_m", 47.0)), white)
    dw = 2.4                                       # the white door case on the front
    prims.panel_z(m, -dw / 2 - 0.4, dw / 2 + 0.4, 0.0, 4.4, tz - tw / 2 - 0.05, white, facing=-1, arch=1.2)
    prims.panel_z(m, -dw / 2, dw / 2, 0.0, 3.8, tz - tw / 2 - 0.08, hexrgb("#3B3027"), facing=-1, arch=1.0)
    zm = Mesh()
    outline_parapet(zm, poly, body_top - 0.5, 0.5, white, proud=0.05, inner=False)    # the white cornice
    footprint_windows(zm, poly, ground + 1.8, body_top - 1.2, min_edge=6.0, bay=4.2, storey=30.0, w=1.6, h=5.6,
                      arch=0.8, round_arch=True, rows=1, colour=GLASS)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"memorial_chapel": memorial_chapel}
