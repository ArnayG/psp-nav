"""Boston University landmark models (`type: model` in tools/campuses/bu.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  cds   the Center for Computing & Data Sciences (KPMB, 2022): 19 storeys, about 93 m, a stack of glass blocks
        of three to four floors each, every block shifted off the one below (the "Jenga" tower), wrapped in
        close-set pale vertical fins, one block clad in terracotta, over a brick and glass podium.
  marsh_chapel  Marsh Chapel (Cram and Ferguson, 1950): limestone Gothic under a steep slate gable; its south bay's
        great pointed arch round a traceried window, the portal and steps, a coped gable and pinnacled turrets.
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, col, footprint_windows, steps
from zone_common import Mesh, hexrgb

# (bottom, top) as fractions of the tower height, (dx, dz) shift as fractions of the block size, clad
BLOCKS = (((0.10, 0.30), (0.00, 0.00), "glass"), ((0.30, 0.48), (0.10, -0.06), "glass"),
          ((0.48, 0.64), (-0.08, 0.08), "terracotta"), ((0.64, 0.82), (0.08, 0.04), "glass"),
          ((0.82, 1.00), (-0.04, -0.08), "glass"))


def _fins(m, cx, cz, bw, bd, y0, y1, colour, bay):
    for lx, lz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        span = bw if lz else bd
        n = max(2, int(span // bay))
        for i in range(1, n):
            t = -span / 2 + span * i / n
            if lz:
                x, z = cx + t, cz + lz * (bd / 2 + 0.06)
                m.quad((x - 0.2, y0, z), (x + 0.2, y0, z), (x + 0.2, y1, z), (x - 0.2, y1, z), colour, out=(0, 0, lz))
            else:
                x, z = cx + lx * (bw / 2 + 0.06), cz + t
                m.quad((x, y0, z - 0.2), (x, y0, z + 0.2), (x, y1, z + 0.2), (x, y1, z - 0.2), colour, out=(lx, 0, 0))


def cds(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    glass = col(params, "glass_colour", "#7F98A6")
    fin = col(params, "trim_colour", "#E4E7E6")
    terra = col(params, "terracotta_colour", "#9C5A44")
    brick = col(params, "wall_colour", "#8E4E3E")
    top = float(params.get("tower_m", 93.0))
    W = min(f.reach(1, 0), f.reach(-1, 0)) * 2 * float(params.get("block_scale", 0.78))
    D = min(f.reach(0, 1), f.reach(0, -1)) * 2 * float(params.get("block_scale", 0.78))
    m = Mesh()
    prims.box(m, 0, 0, W * 1.15, D * 1.15, 0.0, BLOCKS[0][0][0] * top, brick)          # the podium
    for (b, t), (dx, dz), clad in BLOCKS:
        y0, y1 = b * top, t * top
        cx, cz = dx * W, dz * D
        prims.box(m, cx, cz, W, D, y0, y1, terra if clad == "terracotta" else glass, top_col=fin * 0.9)
        prims.box(m, cx, cz, W + 0.3, D + 0.3, y0, y0 + 0.6, fin * 0.92)                # the block's floor edge
        _fins(m, cx, cz, W, D, y0 + 0.6, y1, terra * 1.1 if clad == "terracotta" else fin,
              float(params.get("fin_bay_m", 2.6)))
    return f.place(m, ground)


def _pointed(m, x0, x1, y0, ys, z, colour, facing=-1, seg=5):
    """A pointed (equilateral) arch opening in the plane z: the jambs from y0 to the springing ys and a head of two
    arcs of radius = width, each centred on the opposite springing point. -> apex y."""
    w = x1 - x0
    m.quad((x0, y0, z), (x1, y0, z), (x1, ys, z), (x0, ys, z), colour, out=(0, 0, facing))
    apex = ys + w * math.sqrt(3) / 2
    cx = (x0 + x1) / 2
    left = [(x1 - w * math.cos(math.radians(60 * k / seg)), ys + w * math.sin(math.radians(60 * k / seg)))
            for k in range(seg + 1)]
    right = [(x0 + w * math.cos(math.radians(60 * k / seg)), ys + w * math.sin(math.radians(60 * k / seg)))
             for k in range(seg + 1)]
    for pts in (left, right):
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            m.tri((cx, ys, z), (ax, ay, z), (bx, by, z), colour, out=(0, 0, facing))
    return apex


def marsh_chapel(poly, ground, body_top, params, stone, roof):
    """Marsh Chapel (Cram and Ferguson, 1950): Indiana limestone under a steep slate gable. Its south front is a
    projecting bay on Marsh Plaza: a deep pointed arch with moulded rings round the great traceried window
    (mullions, a transom and a rose in the head) over the portal and its steps, a raised coped gable with a
    cross, and two slender pinnacled turrets at the bay's corners rising past the gable (ref 01)."""
    f = Frame(poly, params)
    lime = col(params, "wall_colour", "#D2C8B4")
    slate = col(params, "roof_colour", "#5A5E62")
    trim = col(params, "trim_colour", "#E2DACA")
    glass = col(params, "glass_colour", "#3C4650")
    h = body_top - ground
    rise = float(params.get("roof_rise_m", 6.0))
    zm = Mesh()
    body_roof(zm, poly, body_top, rise, slate, lime, shape="gabled")
    rf = f.reach(0, -1)
    # the projecting front bay: the x run whose front reach is the centre line's (OSM: 12 m, 2.4 m proud)
    xs = [k * 0.5 for k in range(-40, 41)]
    on = [x for x in xs if _front_reach(f, poly, x) >= rf - 0.3]
    bx0, bx1 = (min(on), max(on)) if on else (-4.0, 4.0)
    bc, bw = (bx0 + bx1) / 2, bx1 - bx0
    m = Mesh()
    z = -rf
    apex = h + rise + 0.8
    m.tri((bx0 - 0.2, h - 0.3, z - 0.04), (bx1 + 0.2, h - 0.3, z - 0.04), (bc, apex, z - 0.04), lime * 1.02,
          out=(0, 0, -1))                                                      # the raised gable
    for a, b in (((bx0 - 0.4, h - 0.3), (bc, apex + 0.5)), ((bc, apex + 0.5), (bx1 + 0.4, h - 0.3))):
        m.quad((a[0], a[1], z - 0.1), (b[0], b[1], z - 0.1), (b[0], b[1] - 0.6, z - 0.1), (a[0], a[1] - 0.6, z - 0.1),
               trim, out=(0, 0, -1))                                           # its coping
    prims.box(m, bc, z + 0.2, 0.3, 0.3, apex + 0.3, apex + 2.2, trim)          # the cross
    prims.box(m, bc, z + 0.2, 1.3, 0.3, apex + 1.3, apex + 1.6, trim)
    W = bw * 0.72                                                              # the great arch
    ys = h * 0.52
    _pointed(m, bc - W / 2 - 0.7, bc + W / 2 + 0.7, 0.6, ys, z - 0.06, trim)               # outer moulding
    _pointed(m, bc - W / 2, bc + W / 2, 0.6, ys, z - 0.12, lime * 0.62)                     # the deep reveal
    ww = W * 0.62
    wy0 = h * 0.33
    top = _pointed(m, bc - ww / 2 - 0.25, bc + ww / 2 + 0.25, wy0 - 0.25, ys, z - 0.16, trim * 0.96)
    top = _pointed(m, bc - ww / 2, bc + ww / 2, wy0, ys, z - 0.2, glass)                   # the window
    for k in (1, 2, 3):                                                        # mullions, transom, rose
        x = bc - ww / 2 + ww * k / 4
        prims.box(m, x, z - 0.26, 0.22, 0.1, wy0, ys + 0.8, trim)
    prims.box(m, bc, z - 0.26, ww, 0.1, wy0 + (ys - wy0) * 0.5, wy0 + (ys - wy0) * 0.5 + 0.22, trim)
    rr = ww * 0.24
    ry = ys + (top - ys) * 0.42
    prims.frustum(m, bc, z - 0.22, rr + 0.25, rr + 0.25, ry - 0.02, ry + 0.02, 12, trim)
    for k in range(6):
        a = math.radians(60 * k)
        prims.box(m, bc + math.cos(a) * rr * 0.5, z - 0.28, 0.16, 0.08, ry + math.sin(a) * rr * 0.5 - 0.08,
                  ry + math.sin(a) * rr * 0.5 + 0.08, trim)
    dw = min(2.8, bw * 0.24)
    prims.panel_z(m, bc - dw / 2, bc + dw / 2, 1.0, 4.2, z - 0.2, hexrgb("#4A3A2C"), facing=-1, arch=1.3)   # portal
    steps(m, min(bw, W + 2.0), z, 2.4, 1.0, 4, trim * 0.94)
    tall = float(params.get("turret_m", h + rise + 4.0))
    for i, tx in enumerate((bx0 + 0.6, bx1 - 0.6)):                            # the turrets
        tz = z + 0.6
        t1 = tall + (2.0 if i == 1 else 0.0)                                   # the east one taller (ref 01)
        prims.frustum(m, tx, tz, 0.95, 0.85, 0.0, t1, 8, lime * 1.03)
        prims.frustum(m, tx, tz, 1.1, 1.1, t1, t1 + 0.6, 8, trim)
        prims.frustum(m, tx, tz, 0.85, 0.0, t1 + 0.6, t1 + 5.5, 8, trim * 0.98)
    # the sides: tall traceried lancets in the extruded body (zone coords), none on the front
    fx, fz = f.world_dir(0, -1)
    footprint_windows(zm, poly, ground + 2.4, body_top - 1.4, min_edge=6.0, bay=4.6, storey=30.0, w=1.6, h=7.2,
                      arch=1.6, rows=1, colour=glass, skip=lambda x_, z_, o: o[0] * fx + o[1] * fz > 0.7)
    out = f.place(m, ground)
    out.extend(zm)
    return out


def _front_reach(f, poly, x):
    """The footprint's reach toward local -z along the line local x (0 where the line misses it)."""
    from shapely.geometry import LineString
    hit = poly.intersection(LineString([f.to_world(x, 0.0), f.to_world(x, -400.0)]))
    fx, fz = f.world_dir(0, -1)
    pts = [c for g in getattr(hit, "geoms", [hit]) if not g.is_empty for c in g.coords]
    return max(((px - f.cx) * fx + (pz - f.cz) * fz) for px, pz in pts) if pts else 0.0


MODELS = {"cds": cds, "marsh_chapel": marsh_chapel}
