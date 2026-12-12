"""Michigan State landmark models (`type: model` in tools/campuses/msu.yaml).

Our own low-poly geometry from public facts, USGS 3DEP LiDAR and Commons photos (reference only).
  beaumont  Beaumont Tower (1928): a square Collegiate Gothic carillon tower of red brick with stepped limestone
            corner buttresses and a limestone lower storey, a pointed-arch door, a clock a side under twin
            louvred belfry lancets, and an open traceried parapet with corner pinnacles.
  broad     The Eli and Edythe Broad Art Museum (Zaha Hadid, 2012): a low leaning wedge clad in pleated
            stainless steel and glass fins slanting along every wall, its prow overhanging the lawn.
"""
import math

from models import prims
from models.campus_kit import Frame, col, dial
from zone_common import Mesh, hexrgb

LIME = "#D8D0BE"
LOUVRE = hexrgb("#4D6B5C")        # the weathered green belfry louvres
DOOR = hexrgb("#5A3B24")


def beaumont(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)                       # front_deg: the door face
    brick = col(params, "wall_colour", "#9A5640")
    lime = col(params, "stone_colour", LIME)
    h = body_top - ground
    w = min(f.reach(1, 0) + f.reach(-1, 0), f.reach(0, 1) + f.reach(0, -1))
    if params.get("shaft_w_m"):
        w = float(params["shaft_w_m"])
    hw = w / 2
    base = float(params.get("base_m", 8.0))
    m = Mesh()
    prims.box(m, 0, 0, w + 0.1, w + 0.1, 0, base, lime)                                      # limestone lower storey
    for sx in (-1, 1):                            # stepped corner buttresses, set back as they rise
        for sz in (-1, 1):
            for k, (y0, y1, d) in enumerate(((0, base + 2, 1.1), (base + 2, h * 0.72, 0.8), (h * 0.72, h, 0.5))):
                bx, bz = sx * (hw + d / 2 - 0.4), sz * (hw + d / 2 - 0.4)
                prims.box(m, bx, bz, d + 0.4, d + 0.4, y0, y1, lime if k == 0 else brick * 1.04)
                prims.box(m, bx, bz, d + 0.5, d + 0.5, y1 - 0.6, y1, lime)                    # the sloped stone cap
    for face in range(4):
        fm = Mesh()
        z = -hw - 0.04
        if face == 0:                             # the pointed-arch door
            prims.panel_z(fm, -1.5, 1.5, 0.0, 3.6, z - 0.02, lime * 1.05, facing=-1, arch=1.5)
            prims.panel_z(fm, -1.1, 1.1, 0.0, 3.2, z - 0.05, DOOR, facing=-1, arch=1.1)
        else:
            prims.panel_z(fm, -1.0, 1.0, 2.5, 5.0, z, hexrgb("#2E3438"), facing=-1, arch=0.8)
        for y in (base + 2.5, base + 6.5):        # small lancets up the brick shaft
            prims.panel_z(fm, -0.45, 0.45, y, y + 1.8, z, hexrgb("#2E3438"), facing=-1, arch=0.45)
        cy = h * 0.66
        prims.box(fm, 0, z + 0.1, w * 0.62, 0.3, cy - 1.9, cy - 1.6, lime)                    # the clock sill
        dial(fm, 0, cy, z - 0.02, w * 0.16, hexrgb("#2A2A2A"), -1, rim_col=hexrgb("#B08A3A"),
             hand_col=hexrgb("#C9A43A"))
        y0, y1 = h * 0.73, h - 1.6                # twin louvred belfry lancets in a limestone frame
        prims.panel_z(fm, -w * 0.3, w * 0.3, y0 - 0.4, y1 + 0.6, z, lime, facing=-1, arch=0.0)
        for x in (-w * 0.14, w * 0.14):
            prims.panel_z(fm, x - w * 0.1, x + w * 0.1, y0, y1 - w * 0.1, z - 0.03, LOUVRE, facing=-1,
                          arch=w * 0.1)
        m.extend(fm.transformed(yaw_deg=90 * face))
    prims.box(m, 0, 0, w + 0.6, w + 0.6, h, h + 0.5, lime)                                   # the parapet band
    par = float(params.get("parapet_m", 2.4))
    for face in range(4):                         # open tracery: piers with dark gaps between
        pm = Mesh()
        for k in range(5):
            x = -hw + w * (k + 0.5) / 5
            prims.box(pm, x, -hw + 0.1, w / 10, 0.4, h + 0.5, h + 0.5 + par * 0.6, lime)
        prims.box(pm, 0, -hw + 0.1, w, 0.4, h + 0.5 + par * 0.6, h + 0.5 + par * 0.75, lime)
        prims.frustum(pm, 0, -hw + 0.2, 0.3, 0.0, h + 0.5, h + 0.5 + par * 1.6, 4, lime)       # mid-face pinnacle
        m.extend(pm.transformed(yaw_deg=90 * face))
    pin = float(params.get("pinnacle_m", 4.5))
    for sx in (-1, 1):                            # corner turrets and pinnacles
        for sz in (-1, 1):
            cx, cz = sx * (hw - 0.1), sz * (hw - 0.1)
            prims.box(m, cx, cz, 1.4, 1.4, h, h + par, lime)
            prims.frustum(m, cx, cz, 0.8, 0.0, h + par, h + par + pin * 0.5, 4, lime)
    return f.place(m, ground)


def broad(poly, ground, body_top, params, stone, roof):
    steel = col(params, "wall_colour", "#B9BDC1")
    dark = steel * 0.62
    h = body_top - ground
    lean = float(params.get("lean", 0.45))       # top of each pleat shifted along the wall by lean x height
    step = float(params.get("pleat_m", 1.7))
    m = Mesh()
    from shapely.geometry.polygon import orient
    for p in getattr(poly, "geoms", [poly]):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 3.0:
                continue
            ux, uz = (bx - ax) / L, (bz - az) / L
            ox, oz = uz, -ux
            n = int(L // step)
            for k in range(n):                    # alternating bright and shadowed slanted fins
                t0, t1 = k * step, k * step + step * 0.55
                sh = min(lean * h, L - t1 - 0.1) if k % 2 == 0 else min(lean * h, L - t1 - 0.1)
                if sh < 0:
                    continue
                out = 0.35 if k % 2 == 0 else 0.15
                c = steel if k % 2 == 0 else dark
                a = (ax + ux * t0 + ox * out, ground + 0.6, az + uz * t0 + oz * out)
                b = (ax + ux * t1 + ox * out, ground + 0.6, az + uz * t1 + oz * out)
                cc = (ax + ux * (t1 + sh) + ox * out, body_top - 0.4, az + uz * (t1 + sh) + oz * out)
                d = (ax + ux * (t0 + sh) + ox * out, body_top - 0.4, az + uz * (t0 + sh) + oz * out)
                m.quad(a, b, cc, d, c, out=(ox, 0.0, oz))
    if params.get("prow_at_m") is None:          # opt-in: a steel wedge cantilevered past the footprint's end
        return m
    c = poly.centroid
    pe, pn = params.get("prow_at_m", [0.0, 0.0])
    px, pz = c.x + float(pe), c.y - float(pn)
    yaw = float(params.get("prow_deg", 0.0))
    pw = float(params.get("prow_m", 9.0))
    wm = Mesh()
    top, bot = body_top + 0.6, body_top - h * 0.55
    A, B = (-pw / 2, top, 0.0), (pw / 2, top, 0.0)
    C, D = (pw / 2, top, -pw * 0.9), (-pw / 2, top, -pw * 0.9)
    E, F = (-pw / 2, bot, 0.0), (pw / 2, bot, 0.0)
    wm.quad(D, C, B, A, steel * 1.05, out=(0, 1, 0))
    wm.quad(E, F, C, D, dark, out=(0, -0.6, -1))
    wm.tri(A, E, D, steel * 0.85, out=(-1, 0, 0))
    wm.tri(F, B, C, steel * 0.85, out=(1, 0, 0))
    m.extend(wm.transformed(yaw_deg=yaw, tx=px, ty=0.0, tz=pz))
    return m


MODELS = {"beaumont": beaumont, "broad": broad}
