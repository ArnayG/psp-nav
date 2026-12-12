"""Yale University landmark models (`type: model` landmarks in tools/campuses/yale.yaml).

Our own low-poly geometry from public facts, Google 3D aerials and Street View (visual reference only; nothing
extracted). Colours are sampled from the street-level references (the 3D aerials over-saturate).
  harkness_tower  Harkness Tower (1921, 66 m): a square shaft of warm grey-tan stone with corner buttresses and
                  tall lancets, a clock stage, a pinnacled belfry, an octagonal lantern and a crown of pinnacles.
                  The builder extrudes the shaft (height_m); the model adds everything above and on it.
  sterling        Sterling Memorial Library (1930): a cathedral of books. Perimeter ranges under slate, the nave
                  with its clerestory lancets, the entrance tower on the Women's Table plaza (stepped corner
                  buttresses into pinnacled turrets, the great traceried window, the niche arcade over two deep
                  portals, battlements and the central spirelet, the steps), and the massive stack tower behind
                  the nave with vertical window strips, a setback crown and corner pinnacles. The stone is
                  mottled like the builder's walls.
  beinecke        Beinecke Rare Book & Manuscript Library (1963): the windowless box of translucent marble panels
                  in a grey granite grid (15 x 5 bays on the long sides, 10 x 5 on the short) over a recessed glass
                  ground storey, standing on four corner piers.
  phelps_gate     Phelps Hall / Phelps Gate (1896): the brownstone gate tower on College Street into Old Campus,
                  a pointed carriage arch through it, four octagonal corner turrets with steep green copper spires
                  and a crenellated parapet.
"""
import math

from shapely.geometry import Polygon

from campus_buildings import Roof
from models import prims
from models.campus_kit import CLOCK_GLOW, DARK, GLASS, Frame, col, footprint_windows, glow_from, night, wash_box, wash_frame
from zone_common import Mesh


def _frame(poly, params):
    """The frame on the footprint's outer ring (a courtyard hole would shift the centroid the local plan uses)."""
    return Frame(Polygon(poly.exterior), params)


def _ring_hip(m, poly, eave, rise, roof_col, wall_col, inset=None):
    """A hipped slate ring round the footprint (zone coords) with a flat deck where the ranges are deep."""
    r = Roof(poly, eave - 0.01, eave + rise, {"shape": "hipped", "across": False, "direction": None,
                                               "roof_height": rise, "roof_angle": 40})
    if inset is not None:
        r.run, r.rise, r.eave = max(0.5, min(inset, r.run)), rise, eave
    r.add(m, roof_col, wall_col)


def _pinnacle(m, x, z, r, y0, y1, colour, shaft=0.45):
    """A gothic pinnacle: a square shaft for the lower `shaft` share, then a four-sided needle."""
    ym = y0 + (y1 - y0) * shaft
    prims.box(m, x, z, r * 2, r * 2, y0, ym, colour)
    prims.frustum(m, x, z, r * 1.2, 0.0, ym, y1, 4, colour * 1.04, phase=math.pi / 4)


def _lancets(m, x0, x1, z, y0, y1, n, w, arch, colour, facing):
    """n pointed windows across x0..x1 in the plane z (facing -1 = -z, +1 = +z), local coords."""
    for k in range(n):
        x = x0 + (x1 - x0) * (k + 0.5) / n
        prims.panel_z(m, x - w / 2, x + w / 2, y0, y1, z + 0.05 * facing, colour, facing=facing, arch=arch)


def _lancets_x(m, x, z0, z1, y0, y1, n, w, arch, colour, facing):
    """The same in the plane x (facing -1 = -x, +1 = +x)."""
    nrm = (facing, 0, 0)
    x = x + 0.05 * facing
    for k in range(n):
        z = z0 + (z1 - z0) * (k + 0.5) / n
        a, b = z - w / 2, z + w / 2
        m.quad((x, y0, a), (x, y0, b), (x, y1, b), (x, y1, a), colour, out=nrm)
        if arch:
            m.tri((x, y1, a), (x, y1, b), (x, y1 + arch, z), colour, out=nrm)


def _coursed_box(m, cx, cz, sx, sz, y0, y1, colour, course=4.0):
    """prims.box's four walls in horizontal courses `course` m tall (no top): more vertices for the stone mottle."""
    n = max(1, round((y1 - y0) / course))
    for k in range(n):
        prims.box(m, cx, cz, sx, sz, y0 + (y1 - y0) * k / n, y0 + (y1 - y0) * (k + 1) / n, colour, top=False)


def _mottle(m, stones, params):
    """campus_buildings.mottle on the model's own faces in one of the `stones` colours (the warm grey-tan
    rubble varies stone to stone; the builder mottles only the body walls)."""
    import numpy as np
    from campus_buildings import mottle
    P, C, _ = m.arrays()
    if len(P):
        mask = np.zeros(len(P), bool)
        for s_ in stones:
            mask |= np.all(np.abs(C - np.asarray(s_, float)) < 1e-6, axis=(1, 2))
        if mask.any():
            C[mask] = mottle(P[mask], C[mask], params.get("mottle", {"amp": 0.10, "warm": 0.06, "scale_m": 3.0}))
    return m


def _dial(m, x, y, z, r, colour, facing, axis="z", n=10):
    """A round clock face in the plane z (axis "z") or x (axis "x")."""
    pts = prims.ngon(0, 0, r, n)
    for (a0, b0), (a1, b1) in zip(pts, pts[1:] + pts[:1]):
        if axis == "z":
            m.tri((x, y, z), (x + a0, y + b0, z), (x + a1, y + b1, z), colour, out=(0, 0, facing))
        else:
            m.tri((x, y, z), (x, y + b0, z + a0), (x, y + b1, z + a1), colour, out=(facing, 0, 0))


def harkness_tower(poly, ground, body_top, params, stone, roof):
    """Harkness Tower above its builder-extruded square shaft (height_m): corner buttresses with pinnacles,
    paired lancets on the shaft, the clock stage, the belfry, the octagonal lantern and the pinnacle crown."""
    f = Frame(poly, params)
    m = Mesh()
    st = col(params, "wall_colour", "#A8977E")
    hi = st * 1.08
    dial = col(params, "dial_colour", "#8FA39A")
    h = body_top - ground
    top = float(params.get("top_m", 66.0))
    W = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1), 11.0)
    hw = W / 2
    # corner buttresses up the shaft, each ending in a pinnacle above the parapet
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, sx * (hw - 0.4), sz * (hw - 0.4), 1.7, 1.7, 0, h + 1.0, st * 0.97)
            _pinnacle(m, sx * (hw - 0.4), sz * (hw - 0.4), 0.7, h + 1.0, h + 6.5, hi)
    # paired tall lancets on each face of the upper shaft, a pointed doorway at the foot of the Branford face
    lw = W * 0.16
    for s in (-1, 1):
        _lancets(m, -hw + 1.6, hw - 1.6, s * hw, h * 0.52, h - 4.0, 2, lw, 1.6, GLASS, s)
        _lancets_x(m, s * hw, -hw + 1.6, hw - 1.6, h * 0.52, h - 4.0, 2, lw, 1.6, GLASS, s)
    prims.panel_z(m, -1.3, 1.3, 0.0, 4.2, -hw - 0.05, DARK, facing=-1, arch=1.4)
    # clock stage with a dial on every face
    c0, c1 = h, h + 9.0
    cw = W - 1.2
    prims.box(m, 0, 0, W + 0.4, W + 0.4, h - 0.5, h + 0.2, hi)                        # string course
    prims.box(m, 0, 0, cw, cw, c0, c1, st)
    for s in (-1, 1):
        _dial(m, 0, c0 + 4.6, s * (cw / 2 + 0.06), cw * 0.24, dial, s)
        _dial(m, s * (cw / 2 + 0.06), c0 + 4.6, 0, cw * 0.24, dial, s, axis="x")
    # belfry: tall paired openings, pinnacles at its corners
    b0, b1 = c1, c1 + 10.5
    bw = cw - 1.0
    prims.box(m, 0, 0, cw + 0.3, cw + 0.3, c1 - 0.4, c1 + 0.3, hi)
    prims.box(m, 0, 0, bw, bw, b0, b1, st)
    for s in (-1, 1):
        _lancets(m, -bw / 2 + 0.8, bw / 2 - 0.8, s * bw / 2, b0 + 1.4, b1 - 2.6, 2, bw * 0.2, 1.5, DARK, s)
        _lancets_x(m, s * bw / 2, -bw / 2 + 0.8, bw / 2 - 0.8, b0 + 1.4, b1 - 2.6, 2, bw * 0.2, 1.5, DARK, s)
    for sx in (-1, 1):
        for sz in (-1, 1):
            _pinnacle(m, sx * (bw / 2 - 0.2), sz * (bw / 2 - 0.2), 0.55, b1 - 3.0, b1 + 4.0, hi)
    # octagonal lantern with lancets and a ring of pinnacles to the top
    o0 = b1
    o1 = top - 6.0
    r8 = bw * 0.46
    prims.frustum(m, 0, 0, r8, r8 * 0.96, o0, o1, 8, st, phase=math.pi / 8, cap=True)
    for k in range(8):
        a = math.pi / 8 + 2 * math.pi * (k + 0.5) / 8
        nx, nz = math.cos(a), math.sin(a)
        rr = r8 * math.cos(math.pi / 8) + 0.06
        px, pz = nx * rr, nz * rr
        ux, uz = -nz * 0.45, nx * 0.45
        y0, y1 = o0 + 1.0, o1 - 1.4
        m.quad((px - ux, y0, pz - uz), (px + ux, y0, pz + uz), (px + ux, y1, pz + uz), (px - ux, y1, pz - uz), DARK,
               out=(nx, 0, nz))
        m.tri((px - ux, y1, pz - uz), (px + ux, y1, pz + uz), (px, y1 + 0.8, pz), DARK, out=(nx, 0, nz))
    prims.frustum(m, 0, 0, r8 * 1.08, r8 * 1.08, o1 - 0.2, o1 + 0.6, 8, hi, phase=math.pi / 8)
    for k in range(8):
        a = math.pi / 8 + 2 * math.pi * k / 8
        prims.frustum(m, math.cos(a) * r8, math.sin(a) * r8, 0.32, 0.0, o1 + 0.6, top - 0.5, 4, hi)
    prims.frustum(m, 0, 0, r8 * 0.5, 0.0, o1 + 0.6, top, 8, hi, phase=math.pi / 8)
    # night: lit dials and a floodlit wash up each stage (`night_wash` warm / orange / gold)
    glow = Mesh()
    glow_from(glow, m, dial, CLOCK_GLOW)
    kind = params.get("night_wash", "warm")
    wash_frame(glow, f, 0.0, h, kind)                                    # the extruded shaft, at its own faces
    for w_, y0, y1 in ((cw, c0, c1), (bw, b0, b1)):
        wash_box(glow, 0, 0, w_, w_, y0, y1, kind, flood=False)
    return night(f.place(m, ground), f.place(glow, ground))


def sterling(poly, ground, body_top, params, stone, roof):
    """Sterling Memorial Library. Local frame: -z = the entrance front on High Street (ESE); the nave runs back
    from the entrance between the forward wings to the stack tower in the middle of the block."""
    f = _frame(poly, params)
    m = Mesh()
    st = col(params, "wall_colour", "#A8977E")
    hi = st * 1.07
    slate = col(params, "roof_colour", "#5D6268")
    h = body_top - ground
    nx0, nx1 = params.get("nave_x", [3.0, 19.0])
    nz0, nz1 = params.get("nave_z", [-40.0, 2.0])
    n_eave, n_ridge = h + 9.0, h + 18.0
    xm = (nx0 + nx1) / 2
    # nave walls above the ranges, steep slate gable, clerestory lancets on both flanks
    prims.box(m, xm, (nz0 + nz1) / 2, nx1 - nx0, nz1 - nz0, h - 1.0, n_eave, st, top=False)
    prims.gable(m, nx0 - 0.4, nx1 + 0.4, nz0 - 0.3, nz1, n_eave, n_ridge, st, slate, ridge_axis="z")
    for s, x in ((-1, nx0), (1, nx1)):
        _lancets_x(m, x, nz0 + 3.0, nz1 - 2.0, h + 1.6, n_eave - 2.0, 6, 1.9, 1.4, GLASS, s)
    # entrance tower: the front block on the plaza (stone in 6 m courses so the mottle has vertices), stepped
    # corner buttresses rising into pinnacled turrets, the great traceried window between inner buttresses, the
    # niche arcade over the two deep portals, a niche band and battlements at the top, the central spirelet
    zf = nz0
    ew = nx1 - nx0 + 2.0
    e_top = float(params.get("entrance_top_m", h + 15.0))
    _coursed_box(m, xm, zf + 5.0, ew, 10.0, 0.0, e_top, st, course=6.0)
    prims.box(m, xm, zf + 5.0, ew + 0.5, 10.5, e_top - 0.6, e_top, hi)                       # parapet coping
    for k in range(5):                                                                       # battlements
        prims.box(m, xm - ew / 2 + 1.4 + (ew - 2.8) * k / 4, zf - 0.05, 1.0, 0.5, e_top, e_top + 1.1, hi)
    for sx in (-1, 1):                                                  # corner buttresses, three set-back stages
        bx = xm + sx * (ew / 2 - 0.9)
        for k, (d, y1) in enumerate(((2.6, e_top * 0.42), (1.9, e_top * 0.72), (1.2, e_top - 1.0))):
            prims.box(m, bx, zf + 1.0 - d / 2, 1.9 - 0.2 * k, d, 0.0 if k == 0 else e_top * (0.42, 0.72)[k - 1], y1,
                      st if k != 1 else st * 0.97, top=False)
        prims.frustum(m, bx, zf + 0.8, 1.0, 1.0, e_top - 1.0, e_top + 4.0, 8, st, phase=math.pi / 8)
        _pinnacle(m, bx, zf + 0.8, 0.55, e_top + 4.0, e_top + 9.0, hi, shaft=0.15)
        ix = xm + sx * 4.6                                              # inner buttresses flanking the window
        prims.box(m, ix, zf - 0.45, 0.9, 1.0, 0.0, e_top - 5.0, hi * 0.97, top=False)
        prims.box(m, ix, zf - 0.3, 0.7, 0.7, e_top - 5.0, e_top - 1.0, hi * 0.97, top=False)
        _pinnacle(m, ix, zf - 0.3, 0.4, e_top - 1.0, e_top + 4.5, hi, shaft=0.2)
    # the great window: surround, glass, five lights between stone mullions, two transoms, tracery in the head
    wx, wy0, wy1, warch = 3.2, 9.0, e_top - 9.5, 4.2
    prims.panel_z(m, xm - wx - 0.6, xm + wx + 0.6, wy0 - 0.6, wy1, zf - 0.05, hi * 1.03, facing=-1, arch=warch + 0.6)
    prims.panel_z(m, xm - wx, xm + wx, wy0, wy1, zf - 0.1, GLASS * 1.15, facing=-1, arch=warch)
    for k in range(1, 5):
        x = xm - wx + 2 * wx * k / 5
        top = wy1 + warch * (1 - abs(x - xm) / wx) - 0.3
        prims.panel_z(m, x - 0.13, x + 0.13, wy0, top, zf - 0.15, hi, facing=-1)
    for yt in (wy0 + (wy1 - wy0) * 0.36, wy0 + (wy1 - wy0) * 0.7):
        prims.panel_z(m, xm - wx, xm + wx, yt - 0.12, yt + 0.12, zf - 0.15, hi, facing=-1)
    for sx in (-1, 1):                                                  # tracery: two sub-arches and a rosette
        prims.panel_z(m, xm + sx * wx / 2 - 0.12, xm + sx * wx / 2 + 0.12, wy1 - 0.2, wy1 + 1.4, zf - 0.15, hi,
                      facing=-1)
        m.quad((xm + sx * (wx - 0.1), wy1, zf - 0.15), (xm + sx * (wx - 0.4), wy1, zf - 0.15),
               (xm, wy1 + 2.1, zf - 0.15), (xm, wy1 + 2.5, zf - 0.15), hi, out=(0, 0, -1))
    _dial(m, xm, wy1 + warch * 0.58, zf - 0.16, 0.9, hi, -1, n=8)
    # the niche arcade over the portals and the niche band under the parapet
    prims.panel_z(m, xm - ew / 2 + 1.9, xm + ew / 2 - 1.9, 5.4, 8.2, zf - 0.05, hi, facing=-1)
    _lancets(m, xm - ew / 2 + 2.2, xm + ew / 2 - 2.2, zf - 0.05, 5.8, 7.4, 7, 0.6, 0.5, DARK * 1.3, -1)
    prims.panel_z(m, xm - ew / 2 + 1.9, xm + ew / 2 - 1.9, e_top - 4.2, e_top - 0.8, zf - 0.05, hi, facing=-1)
    _lancets(m, xm - ew / 2 + 2.2, xm + ew / 2 - 2.2, zf - 0.05, e_top - 3.7, e_top - 1.6, 5, 0.7, 0.4, DARK * 1.3, -1)
    # two deep pointed portals: a carved surround and two stepped reveals round the dark doors
    for dx in (-1.7, 1.7):
        for k, (pad, c) in enumerate(((0.55, hi * 1.05), (0.3, st * 0.82), (0.0, DARK))):
            prims.panel_z(m, xm + dx - 1.0 - pad, xm + dx + 1.0 + pad, 0.0, 3.6 + pad * 0.6, zf - 0.08 - 0.03 * k,
                          c, facing=-1, arch=1.1 + pad)
    prims.frustum(m, xm, zf + 4.0, 1.3, 1.1, e_top, e_top + 5.0, 8, st, phase=math.pi / 8)     # central lantern
    prims.frustum(m, xm, zf + 4.0, 0.9, 0.0, e_top + 5.0, e_top + 10.0, 8, hi, phase=math.pi / 8)
    for k in range(4):                                                                       # steps to the doors
        prims.box(m, xm, zf - 1.0 - k * 0.8, 9.0 + k * 0.8, 0.8, -0.2, 0.6 - k * 0.15, hi * 0.95)
    # the stack tower
    tx, tz = params.get("tower_at", [11.0, 14.0])
    tw, td = params.get("tower_size", [34.0, 22.0])
    t_top = float(params.get("tower_top_m", 46.0))
    t_mid = t_top - 7.0
    prims.box(m, tx, tz, tw, td, h - 1.0, t_mid, st)
    prims.box(m, tx, tz, tw + 0.6, td + 0.6, t_mid - 0.6, t_mid, hi)
    prims.box(m, tx, tz, tw - 6.0, td - 5.0, t_mid, t_top, st)
    for sx in (-1, 1):
        for sz in (-1, 1):
            cx, cz = tx + sx * (tw / 2 - 0.6), tz + sz * (td / 2 - 0.6)
            prims.box(m, cx, cz, 2.0, 2.0, h + 2.0, t_mid + 1.0, st * 0.96)            # corner buttress piers
            _pinnacle(m, cx, cz, 0.8, t_mid + 1.0, t_mid + 6.0, hi)
            _pinnacle(m, tx + sx * ((tw - 6.0) / 2 - 0.4), tz + sz * ((td - 5.0) / 2 - 0.4), 0.6, t_top - 1.0,
                      t_top + 4.0, hi)
    # vertical window strips between the piers (the stacks' slit windows), full height
    for (y0, y1) in ((h + 1.5, t_mid - 1.5),):
        for s in (-1, 1):
            _lancets(m, tx - tw / 2 + 2.0, tx + tw / 2 - 2.0, tz + s * td / 2, y0, y1, 9, 1.1, 0.6, GLASS, s)
            _lancets_x(m, tx + s * tw / 2, tz - td / 2 + 2.0, tz + td / 2 - 2.0, y0, y1, 6, 1.1, 0.6, GLASS, s)
    for s in (-1, 1):
        _lancets(m, tx - tw / 2 + 4.5, tx + tw / 2 - 4.5, tz + s * (td - 5.0) / 2, t_mid + 1.0, t_top - 1.5, 6, 1.2,
                 0.8, GLASS, s)
    out = f.place(m, ground)
    # the ranges: slate hip ring with a deck behind, gothic windows in two tiers round the block
    _ring_hip(out, poly, body_top, float(params.get("roof_rise_m", 5.0)), slate, st,
              inset=float(params.get("roof_inset_m", 7.0)))
    footprint_windows(out, poly, ground + 1.0, body_top - 1.0, min_edge=6.0, bay=5.0, rows=2, w=1.6, h=3.6,
                      colour=GLASS, margin=1.2, arch=1.0)
    return _mottle(out, (st, st * 0.97), params)


def beinecke(poly, ground, body_top, params, stone, roof):
    """The marble-panel box above the builder's dark glass ground storey (height_m), on four granite piers
    (`recess_piers_m` square). With the builder's `recess_m` the glass storey stands in under the box and the box
    gets its underside."""
    f = Frame(poly, params)
    m = Mesh()
    granite = col(params, "granite_colour", "#B9B7AF")
    marble = col(params, "marble_colour", "#F4EEDD")
    h = body_top - ground
    top = float(params.get("top_m", 18.5))
    X, Z = f.reach(1, 0), f.reach(0, 1)
    X2, Z2 = f.reach(-1, 0), f.reach(0, -1)
    hx, hz = (X + X2) / 2, (Z + Z2) / 2
    cx, cz = (X - X2) / 2, (Z - Z2) / 2
    prims.box(m, cx, cz, 2 * hx, 2 * hz, h, top, granite, top_col=granite * 1.12)
    rows = int(params.get("rows", 5))
    cols_long, cols_short = int(params.get("bays_long", 15)), int(params.get("bays_short", 10))
    if hz > hx:
        cols_long, cols_short = cols_short, cols_long
    rim = 0.5
    y_lo, y_hi = h + rim, top - rim
    ph = (y_hi - y_lo) / rows
    for s in (-1, 1):
        # long faces (planes z = +-hz)
        bay = (2 * hx - 2 * rim) / cols_long
        for i in range(cols_long):
            for r in range(rows):
                x0 = cx - hx + rim + i * bay + 0.22
                y0 = y_lo + r * ph + 0.22
                c = marble * (1.0 + 0.035 * (((i + r) % 3) - 1))
                prims.panel_z(m, x0, x0 + bay - 0.44, y0, y0 + ph - 0.44, cz + s * (hz + 0.05), c, facing=s)
        # short faces (planes x = +-hx)
        bay = (2 * hz - 2 * rim) / cols_short
        x = cx + s * (hx + 0.05)
        for i in range(cols_short):
            for r in range(rows):
                z0 = cz - hz + rim + i * bay + 0.22
                y0 = y_lo + r * ph + 0.22
                c = marble * (1.0 + 0.035 * (((i + r + 1) % 3) - 1))
                z1, y1 = z0 + bay - 0.44, y0 + ph - 0.44
                m.quad((x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0), c, out=(s, 0, 0))
    pier = float(params.get("recess_piers_m", 1.9))
    for sx in (-1, 1):
        for sz in (-1, 1):
            prims.box(m, cx + sx * (hx - pier / 2), cz + sz * (hz - pier / 2), pier, pier, 0, h + 0.1, granite * 0.92,
                      top=False)
    if params.get("recess_m"):
        # the builder sets the glass storey in by recess_m: the box's granite underside shows over the walk
        y = h - 0.02
        m.quad((cx - hx, y, cz - hz), (cx - hx, y, cz + hz), (cx + hx, y, cz + hz), (cx + hx, y, cz - hz),
               granite * 0.7, out=(0, -1, 0))
    return f.place(m, ground)


def phelps_gate(poly, ground, body_top, params, stone, roof):
    """Phelps Gate tower: four octagonal corner turrets with copper caps, crenellated parapet, the pointed
    carriage arch through the tower (College Street front = -z, the Old Campus side = +z) and pointed windows."""
    f = Frame(poly, params)
    m = Mesh()
    st = col(params, "wall_colour", "#8C5646")
    trim = col(params, "trim_colour", "#A07A64")
    copper = col(params, "copper_colour", "#7FA39B")
    h = body_top - ground
    X, X2 = f.reach(1, 0), f.reach(-1, 0)
    zf, zb = -f.reach(0, -1), f.reach(0, 1)
    tr = float(params.get("turret_r", 1.9))
    t_top = h + 4.5
    tx0, tx1 = params.get("turret_x", [-min(X2, X + 1.0) + tr * 0.9, X - tr * 0.9])
    for x in (tx0, tx1):
        for z in (zf + tr * 0.85, zb - tr * 0.85):
            prims.frustum(m, x, z, tr, tr, 0, t_top, 8, st, phase=math.pi / 8, cap=False)
            prims.frustum(m, x, z, tr * 1.12, tr * 1.12, t_top - 0.6, t_top + 0.2, 8, trim, phase=math.pi / 8)
            # a steep octagonal copper spire (the Street View turrets are needle cones, not domes) on a short
            # flared eave, with its finial
            prims.frustum(m, x, z, tr * 1.22, tr * 1.05, t_top + 0.2, t_top + 0.7, 8, copper * 0.92, phase=math.pi / 8,
                          cap=False)
            prims.frustum(m, x, z, tr * 1.05, 0.0, t_top + 0.7, t_top + 0.7 + tr * 3.4, 8, copper, phase=math.pi / 8)
            prims.box(m, x, z, 0.12, 0.12, t_top + 0.5 + tr * 3.4, t_top + tr * 3.4 + 1.6, DARK)
    # crenellated parapet along the front and back between the turrets
    x0, x1 = tx0 + tr, tx1 - tr
    n = max(3, int((x1 - x0) / 1.8))
    for z in (zf + 0.25, zb - 0.25):
        prims.box(m, (x0 + x1) / 2, z, x1 - x0, 0.5, h - 0.6, h + 0.5, trim)
        for k in range(n):
            x = x0 + (x1 - x0) * (k + 0.5) / n
            prims.box(m, x, z, 0.9, 0.5, h + 0.5, h + 1.4, st)
    # the carriage arch through the tower, front and back, with a stone surround
    aw, ah = float(params.get("arch_w", 5.0)), float(params.get("arch_h", 5.4))
    xa = (tx0 + tx1) / 2
    for z, s in ((zf, -1), (zb, 1)):
        prims.panel_z(m, xa - aw / 2 - 0.6, xa + aw / 2 + 0.6, 0.0, ah + 0.4, z + s * 0.05, trim, facing=s,
                      arch=aw * 0.5 + 0.6)
        prims.panel_z(m, xa - aw / 2, xa + aw / 2, 0.0, ah, z + s * 0.1, DARK, facing=s, arch=aw * 0.5)
        # paired pointed windows over the arch, three storeys
        a_top = ah + aw * 0.5
        for y0, y1 in ((a_top + 1.6, a_top + 4.0), (h - 8.0, h - 5.6), (h - 4.4, h - 2.0)):
            if y1 > h - 1.0 or y0 < ah + aw * 0.5 + 1.0:
                continue
            _lancets(m, xa - 3.6, xa + 3.6, z, y0, y1, 3, 1.1, 0.5, GLASS, s)
    out = f.place(m, ground)
    # windows on the side walls (the Old Campus and College Street faces carry the arch and turrets)
    fx, fz = f.world_dir(0, -1)

    def side_only(x, z, o):
        return abs(o[0] * fx + o[1] * fz) > 0.7
    footprint_windows(out, poly, ground + 1.5, body_top - 1.5, min_edge=5.0, skip=side_only, bay=3.0, rows=4,
                      w=1.1, h=2.0, colour=GLASS, margin=1.0, arch=0.5)
    return out


MODELS = {"harkness_tower": harkness_tower, "sterling": sterling, "beinecke": beinecke, "phelps_gate": phelps_gate}
