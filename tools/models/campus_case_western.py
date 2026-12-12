"""Case Western Reserve University landmark models (`type: model` in tools/campuses/case-western.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  lewis_building  The Peter B. Lewis Building (Frank Gehry, 2002): red-brick office blocks on the north and west whose
        east and south fronts are a nearly continuous mass of stainless steel, overlapping sheets that peel off the
        walls, bulge out and roll back over the roofs or flare outward at the top, split only by tall glass
        slots at their seams; highest over the south-west corner (3DEP LiDAR: about 35 m).
"""
import math

from zone_common import Mesh, hexrgb

STEEL = "#C9CDD2"
GLASS = "#8FA2AA"


def _sheet(m, p, e, n, width, y0, y1, bulge, back, flare, twist, colour, seg=7):
    """One steel sheet on a wall (zone coords): its foot centred on the wall point p (x, z), spanning `width` along
    the wall direction e (wide enough to overlap its neighbours), rising straight from the wall's foot to y0, then
    bulging `bulge` m out along the outward normal n and either rolling `back` m in over the roof or, with `flare`,
    curling that far outward at the top (y1); `twist` (radians) turns the upper edge about the vertical."""
    rows = []
    for k in range(seg + 1):
        t = k / seg
        if flare:
            out = bulge * 0.6 * math.sin(math.pi * t * 0.6) + flare * t ** 3
        else:
            out = bulge * math.sin(math.pi * t * 0.85) - back * t * t
        y = y0 + (y1 - y0) * (1 - (1 - t) ** 2)
        a = twist * t * t
        ex, ez = e[0] * math.cos(a) - n[0] * math.sin(a), e[1] * math.cos(a) - n[1] * math.sin(a)
        cx, cz = p[0] + n[0] * (0.25 + out), p[1] + n[1] * (0.25 + out)
        hw = width / 2 * (1 - 0.08 * t)
        rows.append(((cx - ex * hw, y, cz - ez * hw), (cx + ex * hw, y, cz + ez * hw)))
    base = [((p[0] - e[0] * width / 2 + n[0] * 0.25, 0.3, p[1] - e[1] * width / 2 + n[1] * 0.25),
             (p[0] + e[0] * width / 2 + n[0] * 0.25, 0.3, p[1] + e[1] * width / 2 + n[1] * 0.25))]
    for k, ((a0, a1), (b0, b1)) in enumerate(zip(base + rows, rows)):
        shade = colour * (0.84 + 0.18 * math.cos(k * 0.9 + width))
        m.quad(a0, a1, b1, b0, shade, out=(n[0], 0.4, n[1]), two_sided=True)


def lewis_building(poly, ground, body_top, params, stone, roof):
    """The Lewis Building (ref 03, from Bellflower Road): the builder's brick body stays bare on the walls facing
    away from `steel_faces` (compass bearings, +-70 degrees); every wall facing one of them is clad in steel sheets
    every `sheet_m`, each 1.6 x as wide as its run so neighbours interpenetrate, rising from the ground and peeling
    off; a tall glass curtain slot stands in some seams. The sheets climb toward `peak_at_m` ([east, north] m from
    the centroid) where they reach `peak_m`; about a quarter flare outward at the top, the rest roll over the roof."""
    steel = hexrgb(params.get("steel_colour", STEEL))
    glass = hexrgb(params.get("glass_colour", GLASS))
    h = body_top - ground
    peak = float(params.get("peak_m", 35.0))
    run = float(params.get("sheet_m", 9.0))
    faces = [float(b) for b in params.get("steel_faces", [90, 180])]
    c = poly.centroid
    pe, pn = params.get("peak_at_m", [0.0, 0.0])
    px, pz = c.x + float(pe), c.y - float(pn)                # zone x east, z south
    reach = max(math.hypot(x - px, z - pz) for x, z in poly.exterior.coords)
    m = Mesh()
    coords = list(poly.exterior.coords)
    k = 0
    for (ax, az), (bx, bz) in zip(coords, coords[1:]):
        L = math.hypot(bx - ax, bz - az)
        if L < 1.0:
            continue
        ex, ez = (bx - ax) / L, (bz - az) / L
        nx, nz = ez, -ex
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        if poly.contains(type(c)(mx + nx * 0.5, mz + nz * 0.5)):
            nx, nz = -nx, -nz                                # point the normal out of the footprint
        brg = math.degrees(math.atan2(nx, -nz)) % 360
        if not any(abs((brg - f + 180) % 360 - 180) <= 70 for f in faces):
            continue
        n_r = max(1, int(round(L / run)))
        step = L / n_r
        for i in range(n_r):
            t = (i + 0.5) / n_r
            x, z = ax + (bx - ax) * t, az + (bz - az) * t
            near = 1 - min(1.0, math.hypot(x - px, z - pz) / max(reach, 1.0))
            r = (math.sin(k * 12.9898 + 4.1) * 43758.5453) % 1.0         # a fixed per-sheet jitter
            r2 = (math.sin(k * 78.233 + 1.7) * 12543.1234) % 1.0
            top = h + 2.0 + (peak - h - 2.0) * near ** 1.3 * (0.7 + 0.3 * r)
            flare = (3.0 + 4.0 * r2) if r2 > 0.74 else 0.0
            _sheet(m, (x, z), (ex, ez), (nx, nz), step * (1.6 + 0.3 * r), h * (0.15 + 0.25 * r2), top,
                   4.0 + 5.0 * r, 4.0 + 6.0 * near, flare, (r - 0.5) * 0.6, steel * (0.96 + 0.08 * r))
            if i and r2 < 0.45:                              # a tall glass slot in the seam, before the sheets' feet
                sx, sz = ax + (bx - ax) * i / n_r + nx * 0.4, az + (bz - az) * i / n_r + nz * 0.4
                w = 0.9 + 0.6 * r
                m.quad((sx - ex * w, 0.4, sz - ez * w), (sx + ex * w, 0.4, sz + ez * w),
                       (sx + ex * w, h * 0.92, sz + ez * w), (sx - ex * w, h * 0.92, sz - ez * w), glass,
                       out=(nx, 0, nz))
            k += 1
    return m.transformed(ty=ground)


MODELS = {"lewis_building": lewis_building}
