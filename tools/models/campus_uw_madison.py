"""University of Wisconsin-Madison landmark models (`type: model` / model structures in tools/campuses/uw-madison.yaml).

Our own low-poly geometry from public facts and Google 3D aerials / Street View / campusmapper views (reference
only):
  bascom          Bascom Hall (1859) atop Bascom Hill: buff sandstone wings under flat roofs behind a white
                  balustrade, a raised centre pavilion with a grey hip roof, and the white portico facing down the
                  hill: four columns on an arcaded base, an entablature and pediment, the red banners between the
                  columns. (Its dome burned in 1916 and was never rebuilt; the photos show the hip.)
  memorial_union  Memorial Union (1928) on Lake Mendota: buff stone Italian Renaissance under green copper hips, the
                  semicircular lake bay of Tripp Commons, and the white Union Theater block on the west.
  terrace_chairs  structure: the Terrace's sunburst chairs (orange, yellow, green) round small tables.
  pier            structure: a timber pier deck on posts running out from the shore, optional T head.
"""
import math

import shapely.affinity
from shapely.geometry import Polygon, box as sbox
from shapely.geometry.polygon import orient

from models import prims
from models.campus_kit import DARK, GLASS, Frame, body_roof, col, footprint_windows, portico, steps
from zone_common import Mesh, earcut_polygon, hexrgb, stable_rand

PANE = GLASS * 0.85


def _local(f, poly):
    return shapely.affinity.rotate(shapely.affinity.translate(poly, -f.cx, -f.cz), -f.yaw, origin=(0, 0))


def _zone(f, lpoly):
    return shapely.affinity.translate(shapely.affinity.rotate(lpoly, f.yaw, origin=(0, 0)), f.cx, f.cz)


def _parts(g):
    if g.is_empty:
        return []
    return [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and p.area > 4.0]


def _shell(g):
    """Exterior rings only (a pitched roof over a courtyard building)."""
    return [Polygon(p.exterior) for p in _parts(g)]


def _prism(m, poly, y0, y1, wall, top):
    for p in _parts(poly):
        pts = list(orient(p, sign=1.0).exterior.coords)
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < 0.3:
                continue
            m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), wall, out=((bz - az) / L, 0, -(bx - ax) / L))
        for a, b, c in earcut_polygon(p):
            m.tri((a[0], y1, a[1]), (b[0], y1, b[1]), (c[0], y1, c[1]), top, out=(0, 1, 0))


def _bands(m, poly, specs):
    """Horizontal mouldings round a footprint (zone coords): specs [(y0, y1, proud_m, colour)]."""
    for p in _parts(poly):
        rings = [p.exterior] + list(p.interiors)
        for k, ring in enumerate(rings):
            pts = list(orient(Polygon(ring), sign=1.0).exterior.coords)
            if k:                                   # a courtyard wall faces into the hole
                pts = pts[::-1]
            for (ax, az), (bx, bz) in zip(pts, pts[1:]):
                L = math.hypot(bx - ax, bz - az)
                if L < 1.0:
                    continue
                dx, dz = (bx - ax) / L, (bz - az) / L
                nx, nz = dz, -dx
                for y0, y1, o, c in specs:
                    p0 = (ax + nx * o - dx * o, az + nz * o - dz * o)
                    p1 = (bx + nx * o + dx * o, bz + nz * o + dz * o)
                    m.quad((p0[0], y0, p0[1]), (p1[0], y0, p1[1]), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), c,
                           out=(nx, 0, nz))
                    m.quad((ax, y1, az), (bx, y1, bz), (p1[0], y1, p1[1]), (p0[0], y1, p0[1]), c * 1.04,
                           out=(0, 1, 0))


def _front_skip(f, half_w):
    fx, fz = f.world_dir(0, -1)
    rx, rz = f.world_dir(1, 0)

    def skip(x, z, out):
        dx, dz = x - f.cx, z - f.cz
        return out[0] * fx + out[1] * fz > 0.7 and abs(dx * rx + dz * rz) < half_w
    return skip


# ---- Bascom Hall ------------------------------------------------------------------------------------------------

def bascom(poly, ground, body_top, params, stone, roof):
    """height_m is the sandstone wings to the cornice; the centre pavilion rises pavilion_m above it under a hip,
    the portico stands on the front (front_deg: east, down Bascom Hill)."""
    f = Frame(poly, params)
    sand = col(params, "wall_colour", "#CBB892")
    white = col(params, "stone_colour", "#E7E3D8")
    hip = col(params, "roof_colour", "#9A958C")
    banner = col(params, "banner_colour", "#B02A30")
    h = body_top - ground
    zm = Mesh()
    _bands(zm, poly, [(ground - 0.4, ground + 1.3, 0.15, sand * 0.88), (body_top - 1.4, body_top - 0.8, 0.3, white),
                      (body_top - 0.8, body_top + 0.9, 0.08, white * 0.97)])            # cornice + balustrade
    pw, pd = float(params.get("pavilion_w_m", 26.0)), float(params.get("pavilion_d_m", 24.0))
    zf = -f.reach(0, -1)
    # four storeys of windows (Street View up Bascom Hill: the ground arcade storey and three above)
    # (only the walls behind the portico go without: the pavilion's own front follows the footprint's real walls)
    pw2 = float(params.get("portico_w_m", 13.0))
    footprint_windows(zm, poly, ground + 1.5, body_top - 1.6, min_edge=6.0, bay=3.3, storey=3.7, w=1.2, h=2.2,
                      colour=PANE, skip=_front_skip(f, pw2 / 2 + 0.5))
    # the pavilion box clipped to the footprint: a centre-line front reach on a portico bump would push a full-width
    # box (and its hip) 8 m out past the recessed front walls, floating over the lawn
    pav = max(_parts(_zone(f, sbox(-pw / 2, zf, pw / 2, zf + pd)).intersection(poly)), key=lambda p: p.area)
    ph = body_top + float(params.get("pavilion_m", 3.2))
    _prism(zm, pav, body_top - 0.2, ph, sand * 1.02, hip)
    _bands(zm, pav, [(ph - 1.0, ph - 0.4, 0.25, white)])
    body_roof(zm, pav.buffer(0.6, join_style=2), ph, float(params.get("roof_rise_m", 5.0)), hip, sand * 0.9)
    m = Mesh()
    # the portico: an arcaded base storey, four columns, entablature and pediment
    pd2, base = float(params.get("portico_d_m", 6.5)), 5.0
    prims.box(m, 0, zf - pd2 / 2, pw2 + 0.4, pd2, -0.6, base, white * 0.95)
    for k in (-1, 0, 1):
        x = k * pw2 * 0.29
        m.quad((x - 1.3, 0.0, zf - pd2 - 0.03), (x + 1.3, 0.0, zf - pd2 - 0.03), (x + 1.3, 3.0, zf - pd2 - 0.03),
               (x - 1.3, 3.0, zf - pd2 - 0.03), DARK, out=(0, 0, -1))
        pts = [(x + 1.3 * math.cos(t), 3.0 + 1.3 * math.sin(t)) for t in (0, math.pi / 3, 2 * math.pi / 3, math.pi)]
        for a, b in zip(pts, pts[1:]):
            m.tri((x, 3.0, zf - pd2 - 0.03), a + (zf - pd2 - 0.03,), b + (zf - pd2 - 0.03,), DARK, out=(0, 0, -1))
    col_h = h + 2.2 - base
    portico(m, pw2, zf, pd2, int(params.get("columns", 4)), col_h, white, roof=hip, pediment=True, y0=base,
            col_r=float(params.get("column_r_m", 0.6)))
    for k in (-1, 0, 1):                                                                # the banners
        x = k * (pw2 - 2.6) / 3
        m.quad((x - 0.9, base + 1.8, zf - 0.6), (x + 0.9, base + 1.8, zf - 0.6), (x + 0.9, base + col_h - 1.6, zf - 0.6),
               (x - 0.9, base + col_h - 1.6, zf - 0.6), banner, out=(0, 0, -1))
    steps(m, pw2 * 0.6, zf - pd2, 3.0, 1.0, 3, white * 0.9)
    out = f.place(m, ground)
    out.extend(zm)
    return out


# ---- Memorial Union ---------------------------------------------------------------------------------------------

def memorial_union(poly, ground, body_top, params, stone, roof):
    """height_m is the stone body; local x <= theater_x_m (west) is the Union Theater block, flat-roofed to
    theater_m; the rest takes green copper hips, its lake bay a half drum."""
    f = Frame(poly, params)
    buff = col(params, "wall_colour", "#CDBB9A")
    copper = col(params, "roof_colour", "#73957F")
    white = col(params, "theater_colour", "#E2DCCF")
    h = body_top - ground
    lp = _local(f, poly)
    x0, z0, x1, z1 = lp.bounds
    tx = float(params.get("theater_x_m", x0 + 32.0))
    west = lp.intersection(sbox(x0 - 1, z0 - 1, tx, z1 + 1))
    rest = lp.difference(sbox(x0 - 1, z0 - 1, tx, z1 + 1))
    zm = Mesh()
    th = ground + float(params.get("theater_m", 24.0))
    _prism(zm, _zone(f, west), body_top - 0.2, th, white, white * 0.8)
    _bands(zm, _zone(f, west), [(th - 1.2, th, 0.12, white * 1.04)])
    for p in _shell(_zone(f, rest)):
        body_roof(zm, p.buffer(0.5, join_style=2), body_top, float(params.get("roof_rise_m", 5.0)), copper, buff * 0.88)
    _bands(zm, _zone(f, rest), [(ground - 0.4, ground + 1.2, 0.15, buff * 0.9), (body_top - 1.0, body_top - 0.3, 0.25, buff * 1.06)])
    footprint_windows(zm, _zone(f, rest), ground + 1.6, ground + 5.8, min_edge=6.0, bay=4.0, rows=1, w=2.2, h=3.0,
                      arch=1.0, round_arch=True, colour=PANE)                         # round-arched ground storey
    footprint_windows(zm, _zone(f, rest), ground + 6.8, body_top - 1.4, min_edge=6.0, bay=3.4, storey=3.8, w=1.2,
                      h=2.0, colour=PANE)
    footprint_windows(zm, _zone(f, west), ground + 2.0, th - 2.0, min_edge=8.0, bay=5.0, storey=5.0, w=1.0, h=2.6,
                      colour=PANE)
    m = Mesh()
    if params.get("bay_at_m"):                                                          # Tripp Commons' lake bay
        bx, bz = params["bay_at_m"]
        r = float(params.get("bay_r_m", 8.0))
        prims.frustum(m, bx, bz, r, r, -0.5, h - 4.0, 12, buff, cap=True, cap_col=copper)
        for k in range(7):
            a = math.pi + k * math.pi / 6
            px, pz = bx + math.cos(a) * (r + 0.05), bz + math.sin(a) * (r + 0.05)
            m.quad((px - math.sin(a) * 0.9, 1.6, pz + math.cos(a) * 0.9), (px + math.sin(a) * 0.9, 1.6, pz - math.cos(a) * 0.9),
                   (px + math.sin(a) * 0.9, h - 6.0, pz - math.cos(a) * 0.9), (px - math.sin(a) * 0.9, h - 6.0, pz + math.cos(a) * 0.9),
                   PANE, out=(math.cos(a), 0, math.sin(a)))
    out = f.place(m, ground)
    out.extend(zm)
    return out


MODELS = {"bascom": bascom, "memorial_union": memorial_union}


# ---- structures -------------------------------------------------------------------------------------------------

def terrace_chairs(p):
    """The Terrace's sunburst chairs round small tables, scattered over a w x d lot (local, yaw = the lot axis),
    clear of `clear` rectangles [x0, z0, x1, z1]. No colliders (the chairs are knee-high and walkable round)."""
    m = Mesh()
    w, d = float(p.get("width_m", 60.0)), float(p.get("depth_m", 30.0))
    n = int(p.get("tables", 10))
    cols_ = [hexrgb(c) for c in p.get("colours", ["#E8792B", "#F1C43B", "#6AA84E"])]
    table = col(p, "table_colour", "#5B5F5E")
    clear = [tuple(c) for c in p.get("clear", [])]
    placed = 0
    for i in range(n * 4):
        if placed >= n:
            break
        u, v, a = stable_rand(9100 + i, 3)
        x, z = (u - 0.5) * (w - 4), (v - 0.5) * (d - 4)
        if any(c[0] <= x <= c[2] and c[1] <= z <= c[3] for c in clear):
            continue
        placed += 1
        top_ = prims.ngon(x, z, 0.5, 6)
        for a_, b_ in zip(top_, top_[1:] + top_[:1]):
            m.tri((x, 0.74, z), (a_[0], 0.74, a_[1]), (b_[0], 0.74, b_[1]), table, out=(0, 1, 0))
        for k in range(3):
            t = a * 6.28 + k * 2.09
            cx, cz = x + math.cos(t) * 1.05, z + math.sin(t) * 1.05
            c = cols_[(i + k) % len(cols_)]
            ox, oz = math.cos(t), math.sin(t)                     # outward from the table
            rx, rz = -oz, ox
            hw = 0.32
            s0 = (cx - rx * hw - ox * 0.25, 0.42, cz - rz * hw - oz * 0.25)
            s1 = (cx + rx * hw - ox * 0.25, 0.42, cz + rz * hw - oz * 0.25)
            s2 = (cx + rx * hw + ox * 0.25, 0.42, cz + rz * hw + oz * 0.25)
            s3 = (cx - rx * hw + ox * 0.25, 0.42, cz - rz * hw + oz * 0.25)
            m.quad(s0, s1, s2, s3, c, out=(0, 1, 0), two_sided=True)                   # seat
            b0, b1 = s3, s2                                                            # the sunburst back (a fan)
            top = (cx + ox * 0.45, 1.05, cz + oz * 0.45)
            m.quad(b0, b1, (cx + rx * 0.42 + ox * 0.4, 0.95, cz + rz * 0.42 + oz * 0.4),
                   (cx - rx * 0.42 + ox * 0.4, 0.95, cz - rz * 0.42 + oz * 0.4), c * 0.95, two_sided=True)
            m.tri((cx - rx * 0.42 + ox * 0.4, 0.95, cz - rz * 0.42 + oz * 0.4),
                  (cx + rx * 0.42 + ox * 0.4, 0.95, cz + rz * 0.42 + oz * 0.4), top, c * 0.95, two_sided=True)
    return m, []


def pier(p):
    """A timber pier from the shore along local -z (yaw = its compass bearing): a deck length_m x width_m at deck_m,
    posts every 10 m, an optional T head head_w_m x head_d_m at the far end (head_side: -1 left, 0 centred, 1 right).
    Colliders on the deck so it can be walked."""
    m, cols_ = Mesh(), []
    L, W = float(p.get("length_m", 30.0)), float(p.get("width_m", 2.4))
    y = float(p.get("deck_m", 0.5))
    deck = col(p, "colour", "#8C7A62")
    post = deck * 0.6
    prims.box(m, 0, -L / 2, W, L, y - 0.25, y, deck)
    cols_.append((sbox(-W / 2, -L, W / 2, 0), y))
    for k in range(int(L // 10) + 1):
        for s in (-1, 1):
            prims.box(m, s * (W / 2 - 0.15), -k * 10.0 - 0.2, 0.25, 0.25, y - 2.2, y - 0.25, post, top=False)
    if p.get("head_w_m"):
        hw, hd = float(p["head_w_m"]), float(p.get("head_d_m", 4.0))
        side = float(p.get("head_side", 0))
        hx = side * (hw / 2 - W / 2)
        prims.box(m, hx, -L - hd / 2 + W / 2, hw, hd, y - 0.25, y, deck)
        cols_.append((sbox(hx - hw / 2, -L - hd + W / 2, hx + hw / 2, -L + W / 2), y))
    return m, cols_


STRUCTURES = {"terrace_chairs": terrace_chairs, "pier": pier}
