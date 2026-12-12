"""University of Notre Dame landmark models (`type: model` in tools/campuses/notre-dame.yaml).

Our own low-poly geometry from public facts and Google 3D aerials (visual reference only). The old campus is
cream "Notre Dame brick" (St. Joseph's Lake clay) under blue-grey slate.
  main_building  the Main Building (1879): a cross-plan Second Empire hall with steep slate mansard roofs and, over
                 the crossing, a square base, a windowed drum and the gilded dome with a lantern and the statue of
                 Mary, about 57 m (187 ft).
  basilica       the Basilica of the Sacred Heart (1888): a French Gothic Revival nave under a steep slate gable
                 and the front tower with an octagonal belfry and a tall slate spire, about 70 m (230 ft): stepped
                 corner buttresses, the great lancet and clock on its front, pinnacles and gablets round the
                 octagon, lucarnes on the spire.
"""
import math

from models import prims
from models.campus_kit import GLASS, Frame, body_roof, col, drum_dome, footprint_windows
from zone_common import Mesh, hexrgb

GOLD = "#C9A24A"


def _half_at(f, poly, z):
    """The footprint's half width across local x at local z (the piece of the cross line through x = 0, else the
    nearest piece): min of its left and right reach; 0 where the line misses the footprint."""
    from shapely.geometry import LineString
    rx, rz = f.world_dir(1, 0)
    hit = poly.intersection(LineString([f.to_world(-400.0, z), f.to_world(400.0, z)]))
    best = None
    for g in getattr(hit, "geoms", [hit]):
        if g.is_empty or g.geom_type != "LineString":
            continue
        xs = sorted((px - f.cx) * rx + (pz - f.cz) * rz for px, pz in g.coords)
        a, b = xs[0], xs[-1]
        gap = 0.0 if a <= 0.0 <= b else min(abs(a), abs(b))
        if best is None or gap < best[0]:
            best = (gap, min(-a, b))
    return max(0.0, best[1]) if best else 0.0


def _span_half(f, poly, z0, z1, n=9):
    """The shallowest half width across local z0..z1 (the uchicago _span_reach idea along x): the outermost of the
    near-equal narrowest wall runs, so a gable over that span stays on its walls."""
    hs = [_half_at(f, poly, z0 + 0.5 + (z1 - z0 - 1.0) * k / (n - 1)) for k in range(n)]
    hs = [h for h in hs if h > 0]
    return max(h for h in hs if h <= min(hs) + 0.6) if hs else None


def main_building(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                           # front_deg 180: the south front on the Main Quad
    brick = col(params, "wall_colour", "#CDB98F")
    slate = col(params, "roof_colour", "#5A6470")
    gold = col(params, "dome_colour", GOLD)
    h = body_top - ground
    zm = Mesh()
    body_roof(zm, poly, body_top, float(params.get("roof_rise_m", 6.0)), slate, brick, shape="hipped")
    storeys = int(params.get("storeys", 5))
    footprint_windows(zm, poly, ground + 1.4, body_top - 0.6, min_edge=5.0, bay=3.0, storey=(h - 2) / storeys,
                      w=1.1, h=2.2, rows=storeys, colour=GLASS, arch=0.45, round_arch=True)
    m = Mesh()
    bw = float(params.get("rotunda_w_m", 16.0))
    base_top = h + float(params.get("base_m", 9.0))
    prims.box(m, 0, 0, bw, bw, 0, base_top, brick)
    for sx in (-1, 1):                                # corner pavilions of the base, slate caps
        for sz in (-1, 1):
            prims.box(m, sx * (bw / 2 - 1.2), sz * (bw / 2 - 1.2), 2.6, 2.6, base_top - 0.5, base_top + 2.0, brick)
    r = bw * 0.42
    top = drum_dome(m, 0, 0, r, base_top, float(params.get("drum_m", 8.0)), float(params.get("dome_m", 11.0)),
                    brick, gold, n=16, lantern=0.22, lantern_col=gold)
    prims.frustum(m, 0, 0, 0.45, 0.35, top, top + 4.5, 6, gold)                     # the statue of Mary
    # drum windows
    for k in range(8):
        mm = Mesh()
        prims.panel_z(mm, -0.8, 0.8, base_top + 2.0, base_top + 5.6, -r - 0.05, GLASS, facing=-1, arch=0.7)
        m.extend(mm.transformed(yaw_deg=45 * k))
    out = f.place(m, ground)
    out.extend(zm)
    return out


def basilica(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                           # front_deg 180: the tower front faces south
    brick = col(params, "wall_colour", "#CDB98F")
    slate = col(params, "roof_colour", "#56606B")
    h = body_top - ground
    front, back = f.reach(0, -1), f.reach(0, 1)
    half = float(params.get("nave_half_m", 11.0))
    tw = float(params.get("tower_w_m", 9.0))
    top = float(params.get("tower_m", 70.0))
    m = Mesh()
    tz = -front + tw / 2
    rise = float(params.get("roof_rise_m", 10.0))
    # the gables sit on the cross plan's own walls (the parapet audit, 2026-12-11: a fixed transept span and the
    # nave gable run on to the back overhung the plan's inner corners by up to 6.2 m): the transept where the plan
    # is widest, the nave/choir gable on the nave's walls ending where the plan narrows to the apse, and the apse
    # under its own narrower gable
    nave0 = tz + tw / 2 - 0.3
    zs = [nave0 + 0.5 * k for k in range(int((back - 0.5 - nave0) / 0.5) + 1)]
    hs = [_half_at(f, poly, z) for z in zs]
    wide = max(hs) if hs else 0.0
    t0 = t1 = None
    if "transept_m" in params:
        t0, t1 = params["transept_m"]
    elif wide >= half + 3.0:
        k = hs.index(wide)
        a = b = k
        while a > 0 and hs[a - 1] >= wide - 0.8:
            a -= 1
        while b < len(hs) - 1 and hs[b + 1] >= wide - 0.8:
            b += 1
        t0, t1 = zs[a] - 0.25, zs[b] + 0.25
    hn = min(half, (_span_half(f, poly, nave0, t0 if t0 is not None else back * 0.5) or half) + 0.3)
    end = back - 0.5
    for z, hz in zip(zs, hs):           # the choir gable stops where the plan narrows to the apse
        if z > (t1 if t1 is not None else nave0 + 5.0) and hz < hn - 1.3:
            end = z - 0.5
            break
    prims.gable(m, -hn, hn, nave0, end, h, h + rise, brick, slate, ridge_axis="z")
    if t0 is not None:
        th = min(float(params.get("transept_half_m", 99.0)), (_span_half(f, poly, t0, t1) or wide) + 0.3)
        prims.gable(m, -th, th, t0, t1, h, h + rise * 0.95, brick, slate, ridge_axis="x")
    if back - end > 3.0:                # the apse: its own walls, a lower gable
        ah = _half_at(f, poly, end + 1.5)
        a_end = end + 1.5
        while a_end + 0.5 < back and _half_at(f, poly, a_end + 0.5) >= ah - 0.6:
            a_end += 0.5
        if ah > 1.5:
            prims.gable(m, -ah - 0.2, ah + 0.2, end - 0.3, a_end, h, h + rise * ah / hn, brick, slate, ridge_axis="z")
    sq_top = top * 0.45                               # the square tower, an octagonal belfry, the spire
    prims.box(m, 0, tz, tw, tw, 0, sq_top, brick)
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.frustum(m, sx * tw / 2, tz + sz * tw / 2, 0.9, 0.0, sq_top - 1.0, sq_top + 4.0, 4, brick * 1.04)
    oct_top = top * 0.6
    prims.frustum(m, 0, tz, tw * 0.48, tw * 0.46, sq_top, oct_top, 8, brick, cap=False)
    for k in range(8):
        mm = Mesh()
        prims.panel_z(mm, -0.9, 0.9, sq_top + 2.0, oct_top - 2.5, -tw * 0.47 - 0.05, GLASS, facing=-1, arch=1.0)
        m.extend(mm.transformed(yaw_deg=45 * k, tz=tz))
    prims.frustum(m, 0, tz, tw * 0.5, 0.0, oct_top, top, 8, slate)
    prims.frustum(m, 0, tz, 0.12, 0.0, top, top + 2.5, 4, hexrgb(GOLD))              # the cross
    # the tower's Gothic detail (ref 04): stepped corner buttresses, the great lancet and the clock on the
    # front, pinnacles round the octagon with a gablet over each belfry lancet, lucarnes on the spire
    pale = brick * 1.06
    for sx in (-1, 1):
        for sz in (-1, 1):
            bx, bz = sx * (tw / 2 + 0.25), tz + sz * (tw / 2 + 0.25)
            prims.box(m, bx, bz, 1.5, 1.5, 0.0, sq_top * 0.55, brick * 0.97)
            prims.box(m, bx - sx * 0.2, bz - sz * 0.2, 1.1, 1.1, sq_top * 0.55, sq_top - 1.0, brick * 0.97)
    lw = tw * 0.3
    prims.panel_z(m, -lw / 2 - 0.3, lw / 2 + 0.3, sq_top * 0.3 - 0.3, sq_top * 0.62, tz - tw / 2 - 0.06, pale,
                  facing=-1, arch=lw * 0.75 + 0.3)
    prims.panel_z(m, -lw / 2, lw / 2, sq_top * 0.3, sq_top * 0.62, tz - tw / 2 - 0.1, GLASS, facing=-1,
                  arch=lw * 0.75)
    cy, cr = sq_top * 0.82, tw * 0.2
    for rr, dz, colour in ((cr + 0.3, 0.06, pale), (cr, 0.1, hexrgb("#F2EEE4"))):    # the clock
        rim = prims.ngon(0, cy, rr, 12)
        z = tz - tw / 2 - dz
        for p0, p1 in zip(rim, rim[1:] + rim[:1]):
            m.tri((0, cy, z), (p0[0], p0[1], z), (p1[0], p1[1], z), colour, out=(0, 0, -1))
    prims.box(m, 0.0, tz - tw / 2 - 0.14, 0.14, 0.05, cy - 0.1, cy + cr * 0.8, hexrgb("#2A2A2A"))
    ro = tw * 0.47
    for k in range(8):                                                       # octagon pinnacles and gablets
        a = math.radians(22.5 + 45 * k)
        px, pz = math.sin(a) * ro, tz - math.cos(a) * ro
        prims.box(m, px, pz, 0.7, 0.7, sq_top, oct_top + 1.0, pale)
        prims.frustum(m, px, pz, 0.45, 0.0, oct_top + 1.0, oct_top + 6.0, 4, pale, phase=math.pi / 4)
        mm = Mesh()
        gw = tw * 0.36
        mm.tri((-gw / 2, oct_top - 1.0, -tw * 0.47 - 0.08), (gw / 2, oct_top - 1.0, -tw * 0.47 - 0.08),
               (0, oct_top + 2.4, -tw * 0.47 - 0.08), pale, out=(0, 0, -1))
        m.extend(mm.transformed(yaw_deg=45 * k, tz=tz))
    ly = oct_top + (top - oct_top) * 0.3                                     # spire lucarnes
    lr = tw * 0.5 * (1 - (ly - oct_top) / (top - oct_top))
    for k in range(4):
        mm = Mesh()
        prims.box(mm, 0, -lr + 0.2, 1.4, 1.2, ly, ly + 2.0, pale)
        mm.tri((-0.8, ly + 2.0, -lr - 0.41), (0.8, ly + 2.0, -lr - 0.41), (0, ly + 3.2, -lr - 0.41), pale,
               out=(0, 0, -1))
        prims.panel_z(mm, -0.35, 0.35, ly + 0.3, ly + 1.6, -lr - 0.42, GLASS, facing=-1)
        m.extend(mm.transformed(yaw_deg=90 * k, tz=tz))
    prims.panel_z(m, -2.2, 2.2, 0.0, 6.5, -front - 0.08, hexrgb("#4A3A2C"), facing=-1, arch=2.6)   # portal
    zm = Mesh()
    footprint_windows(zm, poly, ground + 3.0, body_top - 1.5, min_edge=5.0, bay=5.0, storey=30.0, w=1.8, h=7.0,
                      arch=1.4, rows=1, colour=GLASS)
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"main_building": main_building, "basilica": basilica}
