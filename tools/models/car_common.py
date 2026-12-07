"""Shared builder for the modern hero cars (models/tesla_model_3.py, tesla_model_x.py, corvette_c6.py).

The Mercedes 190D (models/mercedes_190d.py) is a boxy 1980s car built from flat panels. Modern cars are
smooth, so these models are LOFTS instead: the body is a set of cross-section profiles swept along the
car's length. Each car module only supplies data (real dimensions, profile tables, colours) and a few
car-specific details; this module turns that data into PNCK triangles the same way the Mercedes does.

Local frame (the same as the Mercedes and suburb_props.parked_car): metres, +y up, ground at y = 0, the
car centred on its footprint, FRONT along local -z, +x the car's right (passenger) side. The compass yaw
given to the builders is the bearing the nose points at.

Body profile
------------
A half cross-section has K = 7 points, from the bottom of the flank up and over to the roof centre:

    0 rocker      bottom edge of the flank; it follows the wheel arch over each axle
    1 flank       lower body side, usually the widest point
    2 belt        top of the flank (shoulder crease / belt line)
    3 sill        bottom of the side glass (top of the shoulder)
    4 roof edge   top of the side glass / roof rail
    5 roof        part-way across the roof
    6 crown       roof centreline (x = 0)

Each point has a table [(z, x, y), ...] (piecewise linear in z, z ascending from nose to tail, every
table starting at the same nose z and ending at the same tail z). Over the hood and the rear deck the
upper points collapse onto the belt/deck surface, which is how a single loft makes a hood, a
windscreen, a roof and a rear deck: zero-area quads are dropped.

The loft uses two sets of stations. Segments 0-1 (rocker to belt) use FINE stations, which include
extra stations round each wheel arch so the arch is round; segments 2-5 use COARSE stations (just the
table breakpoints), which keeps the triangle count down. The belt line is shared, and since every table
is linear between breakpoints the T-junctions along it are exact.

Segments: 0 lower flank, 1 upper flank, 2 shoulder, 3 side glass, 4 outer roof, 5 roof centre.
A car supplies `colour(seg, z0, z1)` to paint them (glass, black pillars, paint).

Decals (lamps, vents, grilles, handles...) are quads laid on the loft surface in (z, s) coordinates,
where s in [0, 6] runs along the profile (s = 2.5 is halfway between the belt and the sill), lifted a
few millimetres along the surface normal. `cap_decal` puts flat shapes on the nose and tail faces.

Runtime model (PNMD)
--------------------
Like the vehicle-core version of the Mercedes, wheels can be left out of the body
(`build_near(..., wheels=False)`) and built one by one with `build_wheel(m, side, zc)` /
`build_far_wheel(m, side, zc)`, so the runtime can spin and steer them; `runtime_parts()` returns the
body and the four wheel meshes, wheel anchors, collision box, seat and exit point in the PNMD frame
(+z forward), ready for pnfmt.encode_model.
"""
import math

import numpy as np
from shapely.geometry import Polygon

from models.mercedes_190d import plate_font, plate_text, text_rects
from zone_common import Mesh, earcut_polygon, hexrgb

K = 7                      # profile points per half section
LOWER_SEGS = 2             # segments 0..1 use the fine (arch) stations
DRIVEWAY = hexrgb("BDB9AE")
SHADOW_IN = hexrgb("3E3C38")
WELL = hexrgb("0D0E0F")
UNDER = hexrgb("1A1B1D")
RUBBER = hexrgb("222326")
TRIM = hexrgb("141517")
GLASS = hexrgb("15202A")
GLASS_SKY = hexrgb("41566C")
PLATE = hexrgb("F2F2EC")
INK = hexrgb("123F2C")     # dark green lettering (generic plate, no state branding)
PLATE_W, PLATE_H = 0.40, 0.20
TEXT_PROUD = 0.004


def _area(a, b, c):
    return 0.5 * np.linalg.norm(np.cross(np.subtract(b, a), np.subtract(c, a)))


def emit_quad(m, a, b, c, d, col, out=None, two_sided=False, eps=1e-7):
    """Quad (a b c d already wound outward unless `out` is given), dropping degenerate triangles."""
    for t in ((a, b, c), (a, c, d)):
        if _area(*t) > eps:
            m.tri(*t, col, out=out, two_sided=two_sided)


def finish(mesh, x, y, z, yaw_deg):
    points, colours = mesh.transformed(yaw_deg=yaw_deg, tx=x, ty=y, tz=z).bake()
    return [(colour, *point)
            for colour, point in zip(colours.ravel().tolist(), points.reshape(-1, 3).tolist())]


def ngon(cx, cy, r, n, phase=0.0, rx=None):
    rx = r if rx is None else rx
    return [(cx + rx * math.cos(phase + math.tau * k / n), cy + r * math.sin(phase + math.tau * k / n))
            for k in range(n)]


class Car:
    """Data-driven loft car. See the module docstring for the conventions.

    spec keys:
      name, front_z, rear_z (body ends), roof_y (overall height)
      axles: {"front": (zc, track_half, tyre_r, tyre_w), "rear": (...)}
      arch_r: (front, rear) arch radius; arch_lift: how far the arch top clears the tyre
      profile: list of K tables [(z, x, y), ...]
      colour: f(seg, z0, z1) -> rgb or None
      paint: body colour (used by caps and the far LOD)
      far_profile: indices of the profile points the far LOD keeps (default (0, 2, 4))
      far_stations: z stations for the far LOD (default: chosen from the tables)
    """

    def __init__(self, spec):
        self.s = spec
        self.paint = np.asarray(spec["paint"], float)
        self.tables = [sorted(t) for t in spec["profile"]]
        assert len(self.tables) == K
        self.front_z = self.tables[0][0][0]
        self.rear_z = self.tables[0][-1][0]
        for t in self.tables:
            assert abs(t[0][0] - self.front_z) < 1e-9 and abs(t[-1][0] - self.rear_z) < 1e-9, t
        self.axles = spec["axles"]
        self.arch_r = spec["arch_r"]
        coarse = sorted({z for t in self.tables[2:] for z, _, _ in t})
        fine = set(coarse) | {z for t in self.tables[:3] for z, _, _ in t}
        self._arch_pts, self._arch_t0 = {}, []
        for (zc, _, r, _), ar in zip((self.axles["front"], self.axles["rear"]), self.arch_r):
            # the opening is a circle round the hub, down to the sill on both sides
            sill = self.raw(0, zc)[1]
            t0 = math.asin(max(-0.9, min(0.9, (sill - r) / ar)))
            self._arch_t0.append(t0)
            for t in np.linspace(t0, math.pi - t0, 5):
                z = round(zc - ar * math.cos(t), 6)
                fine.add(z)
                self._arch_pts[z] = r + ar * math.sin(t)
        self.coarse = np.array(coarse)
        self.fine = np.array(sorted(fine))

    # ---------------------------------------------------------- geometry
    def arch_y(self, z):
        """Height of the arch opening at z (0 outside the arches)."""
        hit = self._arch_pts.get(round(float(z), 6))
        if hit is not None:
            return hit
        best = 0.0
        for (zc, _, r, _), ar, t0 in zip((self.axles["front"], self.axles["rear"]), self.arch_r, self._arch_t0):
            dz = z - zc
            if abs(dz) < ar * math.cos(t0):
                best = max(best, r + math.sqrt(ar * ar - dz * dz))
        return best

    def raw(self, j, z):
        t = self.tables[j]
        zs, xs, ys = zip(*t)
        return float(np.interp(z, zs, xs)), float(np.interp(z, zs, ys))

    def point(self, j, z):
        x, y = self.raw(j, z)
        if j <= 1:
            ay = self.arch_y(z)
            if ay > 0:
                x0, y0 = self.raw(0, z)
                x1, y1 = self.raw(1, z)
                if j == 0:
                    if ay > y0:
                        f = (ay - y0) / max(y1 - y0, 1e-6)
                        x = x0 + (x1 - x0) * min(f, 1.0)
                        y = ay
                else:
                    y = max(y1, ay + 0.035)
        return x, y

    def section(self, z):
        return [self.point(j, z) for j in range(K)]

    def stations(self, seg):
        return self.fine if seg < LOWER_SEGS else self.coarse

    def surf(self, z, s, side):
        j = min(int(math.floor(s)), K - 2)
        f = s - j
        xa, ya = self.point(j, z)
        xb, yb = self.point(j + 1, z)
        return np.array([side * (xa + (xb - xa) * f), ya + (yb - ya) * f, z])

    def quad_pts(self, seg, za, zb, side):
        """The four loft corners of segment `seg` between stations za < zb, wound outward."""
        a = (side * self.point(seg, za)[0], self.point(seg, za)[1], za)
        b = (side * self.point(seg, zb)[0], self.point(seg, zb)[1], zb)
        c = (side * self.point(seg + 1, zb)[0], self.point(seg + 1, zb)[1], zb)
        d = (side * self.point(seg + 1, za)[0], self.point(seg + 1, za)[1], za)
        return (a, b, c, d) if side < 0 else (a, d, c, b)

    def normal(self, seg, za, zb, side):
        a, b, c, d = map(np.array, self.quad_pts(seg, za, zb, side))
        n = np.cross(c - a, d - b)
        ln = np.linalg.norm(n)
        if ln < 1e-12:
            return np.array([side, 0.0, 0.0])
        return n / ln

    # ---------------------------------------------------------- body
    def loft(self, m):
        for seg in range(K - 1):
            st = self.stations(seg)
            for za, zb in zip(st[:-1], st[1:]):
                col = self.s["colour"](seg, za, zb)
                if col is None:
                    continue
                for side in (-1, 1):
                    emit_quad(m, *self.quad_pts(seg, za, zb, side), col)

    def cap_outline(self, z):
        sec = self.section(z)
        right = [(x, y) for x, y in sec]
        left = [(-x, y) for x, y in reversed(sec)]
        pts = []
        for p in right + left:
            if not pts or abs(p[0] - pts[-1][0]) + abs(p[1] - pts[-1][1]) > 1e-6:
                pts.append(p)
        if abs(pts[0][0] - pts[-1][0]) + abs(pts[0][1] - pts[-1][1]) < 1e-6:
            pts.pop()
        return pts

    def caps(self, m, col_front=None, col_rear=None):
        for z, facing, col in ((self.front_z, -1, col_front), (self.rear_z, 1, col_rear)):
            col = self.paint * 0.96 if col is None else col
            pts = self.cap_outline(z)
            poly = Polygon(pts).buffer(0)
            if poly.is_empty:
                continue
            for t in earcut_polygon(poly):
                m.tri(*[(x, y, z) for x, y in t], col, out=(0, 0, facing))

    def underside(self, m):
        x = min(self.point(0, z)[0] for z in self.coarse) - 0.02
        y = 0.9 * min(self.raw(0, z)[1] for z in self.coarse)
        z0, z1 = self.front_z + 0.15, self.rear_z - 0.15
        m.quad((-x, y, z0), (x, y, z0), (x, y, z1), (-x, y, z1), UNDER, out=(0, -1, 0))

    def wells(self, m):
        """Dark wheel wells: a back panel behind each wheel plus a liner round the arch."""
        for (zc, track, r, tw), ar in zip((self.axles["front"], self.axles["rear"]), self.arch_r):
            zs = [z for z in self.fine if abs(z - zc) < ar]
            for side in (-1, 1):
                xin = side * (track - tw / 2 - 0.06)
                arch = [(z, self.point(0, z)) for z in zs]
                pts = [(z, y) for z, (_, y) in arch]
                y_lo = max(0.12, r * 0.45)
                poly = [(zs[0], y_lo)] + pts + [(zs[-1], y_lo)]
                for t in earcut_polygon(Polygon(poly).buffer(0)):
                    tri = [(xin, y, z) for z, y in t]
                    if _area(*tri) > 1e-7:
                        m.tri(*tri, WELL, out=(side, 0, 0))
                for (za, (xa, ya)), (zb, (xb, yb)) in zip(arch[:-1], arch[1:]):
                    q = ((xin, ya, za), (xin, yb, zb), (side * xb, yb, zb), (side * xa, ya, za))
                    emit_quad(m, *q, WELL, out=(0, zc - (za + zb) / 2, r - (ya + yb) / 2))

    # ---------------------------------------------------------- decals
    def decal(self, m, z0, z1, s0, s1, col, sides=(-1, 1), off=0.004, two_sided=False):
        """A patch of the loft between z0..z1 and profile coordinate s0..s1, lifted `off` metres."""
        z0, z1 = sorted((z0, z1))
        s0, s1 = sorted((s0, s1))
        scuts = [s0] + [float(k) for k in range(1, K - 1) if s0 < k < s1] + [s1]
        for side in sides:
            for sa, sb in zip(scuts[:-1], scuts[1:]):
                seg = min(int(math.floor((sa + sb) / 2)), K - 2)
                st = self.stations(seg)
                zcuts = [z0] + [float(z) for z in st if z0 < z < z1] + [z1]
                for za, zb in zip(zcuts[:-1], zcuts[1:]):
                    i = int(np.clip(np.searchsorted(st, (za + zb) / 2) - 1, 0, len(st) - 2))
                    n = self.normal(seg, st[i], st[i + 1], side)
                    q = [self.surf(z, s, side) + n * off for z, s in ((za, sa), (zb, sa), (zb, sb), (za, sb))]
                    emit_quad(m, *map(tuple, q), col, out=tuple(n), two_sided=two_sided)

    def decal_q(self, m, corners, col, sides=(-1, 1), off=0.004):
        """A quad on the loft from four (z, s) corners (in order round the quad). No subdivision: keep
        it inside one loft quad (one segment between two stations of that segment) so it lies flat."""
        zm = sum(z for z, _ in corners) / 4
        sm = sum(s for _, s in corners) / 4
        seg = min(int(math.floor(sm)), K - 2)
        st = self.stations(seg)
        i = int(np.clip(np.searchsorted(st, zm) - 1, 0, len(st) - 2))
        for side in sides:
            n = self.normal(seg, st[i], st[i + 1], side)
            q = [tuple(self.surf(z, s_, side) + n * off) for z, s_ in corners]
            emit_quad(m, *q, col, out=tuple(n))

    def cap_decal(self, m, pts_xy, col, rear, off=0.004, mirror=False):
        """Flat polygon on the nose (rear=False) or tail face; mirror=True also draws it at -x."""
        z = (self.rear_z + off) if rear else (self.front_z - off)
        facing = 1 if rear else -1
        for sgn in ((1, -1) if mirror else (1,)):
            poly = Polygon([(sgn * x, y) for x, y in pts_xy]).buffer(0)
            for t in earcut_polygon(poly):
                m.tri(*[(x, y, z) for x, y in t], col, out=(0, 0, facing))

    def rect_z(self, m, x0, x1, y0, y1, z, col, facing):
        x0, x1 = sorted((x0, x1))
        m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), col, out=(0, 0, facing))

    def plate(self, m, cx, cy, z, facing, text, ink=INK):
        """Plate holder, white plate and pixel-font letters, each layer `facing`-ward of the last."""
        hw, hh = PLATE_W / 2, PLATE_H / 2
        self.rect_z(m, cx - hw - 0.012, cx + hw + 0.012, cy - hh - 0.012, cy + hh + 0.012, z, TRIM, facing)
        zp = z + facing * 0.003
        self.rect_z(m, cx - hw, cx + hw, cy - hh, cy + hh, zp, PLATE, facing)
        zt = zp + facing * TEXT_PROUD
        for x0, x1, y0, y1 in text_rects(text, PLATE_W * 0.90, PLATE_H * 0.62, plate_font(text)):
            if facing < 0:
                x0, x1 = -x1, -x0
            self.rect_z(m, cx + x0, cx + x1, cy + y0, cy + y1, zt, ink, facing)

    # ---------------------------------------------------------- wheels
    def axle(self, zc):
        f, r = self.axles["front"], self.axles["rear"]
        return f if abs(zc - f[0]) <= abs(zc - r[0]) else r

    def tyre(self, m, side, zc, n=12, rim_r=None, rim_col=None, outer_col=None):
        """Tread + outer sidewall; returns (x of the outer face, tyre radius)."""
        _, track, r, tw = self.axle(zc)
        ang = [i * math.tau / n + math.pi / n for i in range(n)]
        rv = r * (1.12 if n == 4 else 1.0 / math.cos(math.pi / n))   # a square a bit smaller than the tyre's box             # the flats (and contact patch) sit at r
        xo, xi = side * (track + tw / 2), side * (track - tw / 2)
        ring = [(r + rv * math.cos(a), zc + rv * math.sin(a)) for a in ang]
        for i in range(n):
            (ya, za), (yb, zb) = ring[i], ring[(i + 1) % n]
            m.quad((xi, ya, za), (xi, yb, zb), (xo, yb, zb), (xo, ya, za), RUBBER,
                   out=(0, (ya + yb) / 2 - r, (za + zb) / 2 - zc))
        # outer sidewall: a disc (the rim is drawn on top of it)
        for i in range(1, n - 1):
            m.tri((xo, *ring[0]), (xo, *ring[i]), (xo, *ring[i + 1]),
                  RUBBER * 1.08 if outer_col is None else outer_col, out=(side, 0, 0))
        return xo, r

    def disc(self, m, x, side, yc, zc, r, n, col, phase=0.0):
        pts = [(yc + r * math.cos(phase + math.tau * k / n), zc + r * math.sin(phase + math.tau * k / n))
               for k in range(n)]
        for i in range(1, n - 1):
            m.tri((x, *pts[0]), (x, *pts[i]), (x, *pts[i + 1]), col, out=(side, 0, 0))

    def wheel_quad(self, m, x, side, yc, zc, pts_rt, col):
        """Polygon on the wheel face given in polar (r, theta) coordinates, fan-triangulated."""
        P = [(x, yc + r * math.cos(t), zc + r * math.sin(t)) for r, t in pts_rt]
        for i in range(1, len(P) - 1):
            if _area(P[0], P[i], P[i + 1]) > 1e-8:
                m.tri(P[0], P[i], P[i + 1], col, out=(side, 0, 0))

    def far_wheel(self, m, side, zc, col=RUBBER, n=4):
        """Far LOD wheel on the outer tyre face: an n-gon (n - 2 triangles; n = 4 is a square)."""
        _, track, r, tw = self.axle(zc)
        x = side * (track + tw / 2 + 0.01)
        rv = r * (1.12 if n == 4 else 1.0 / math.cos(math.pi / n))   # a square a bit smaller than the tyre's box
        pts = [(x, r + rv * math.cos(a), zc + rv * math.sin(a)) for a in np.arange(n) * math.tau / n + math.pi / n]
        for i in range(1, n - 1):
            m.tri(pts[0], pts[i], pts[i + 1], col, out=(side, 0, 0))

    # ---------------------------------------------------------- far LOD body
    def far_body(self, m, stations, pts=(0, 2, 4), roof_col=None, glass=None):
        """Coarse loft through profile points `pts` at `stations`, a flat lid between the last points,
        and the two end caps. glass(seg, za, zb) -> colour or None picks glass panels."""
        sel = list(pts)
        roof_col = self.paint if roof_col is None else roof_col

        def P(j, z, side):
            x, y = self.raw(sel[j], z)
            if sel[j] == 0:
                y = max(y, 0.9 * self.raw(0, z)[1])
            return (side * x, y, z)

        for k in range(len(sel) - 1):
            for za, zb in zip(stations[:-1], stations[1:]):
                col = (glass(k, za, zb) if glass else None)
                col = self.paint if col is None else col
                for side in (-1, 1):
                    a, b, c, d = P(k, za, side), P(k, zb, side), P(k + 1, zb, side), P(k + 1, za, side)
                    emit_quad(m, *((a, b, c, d) if side < 0 else (a, d, c, b)), col)
        top = len(sel) - 1
        for za, zb in zip(stations[:-1], stations[1:]):
            col = glass(top, za, zb) if glass else None
            col = roof_col if col is None else col
            a, b, c, d = P(top, za, -1), P(top, za, 1), P(top, zb, 1), P(top, zb, -1)
            emit_quad(m, a, b, c, d, col, out=(0, 1, 0))
        for z, facing in ((stations[0], -1), (stations[-1], 1)):
            right = [P(j, z, 1)[:2] for j in range(len(sel))]
            outline = right + [(-x, y) for x, y in reversed(right)]
            poly = Polygon(outline).buffer(0)
            for t in earcut_polygon(poly):
                m.tri(*[(x, y, z) for x, y in t], self.paint * 0.96, out=(0, 0, facing))

    # ---------------------------------------------------------- shadow
    def shadow(self, m, ground, far=False):
        """Soft contact shadow 1 cm above the ground: dark core fading to the ground colour."""
        hw = max(self.point(1, z)[0] for z in self.coarse)
        ix, iz = hw - 0.02, (self.rear_z - self.front_z) / 2 - 0.08
        ox, oz = ix + 0.22, iz + 0.28
        zc = (self.rear_z + self.front_z) / 2
        y = 0.01
        core = SHADOW_IN * 0.5 + ground * 0.5
        ic = [(-ix, y, zc - iz), (ix, y, zc - iz), (ix, y, zc + iz), (-ix, y, zc + iz)]
        if far:
            m.quad(*ic, core * 1.15, out=(0, 1, 0))
            return
        oc = [(-ox, y, zc - oz), (ox, y, zc - oz), (ox, y, zc + oz), (-ox, y, zc + oz)]
        m.quad(*ic, core, out=(0, 1, 0))
        for i in range(4):
            j = (i + 1) % 4
            cols = np.array([ground, ground, core, core])
            m.quad(oc[i], oc[j], ic[j], ic[i], cols, out=(0, 1, 0))


# ---------------------------------------------------------------- runtime (PNMD) helpers
def wheel_layout(car):
    """The four wheels in PNMD part order 1..4: (zc, side) = FL, FR, RL, RR (side -1 = left)."""
    f, r = car.axles["front"][0], car.axles["rear"][0]
    return [(f, -1), (f, 1), (r, -1), (r, 1)]


def runtime_parts(mod, plates=None):
    """Body + wheel meshes and metadata in the PNMD frame (+z forward, x mirrored: a half turn about
    y), matching vehicle-core's tools/build_models.py for the Mercedes. Returns a dict with the
    arguments of pnfmt.encode_model: submeshes, wheels, bmin, bmax, seat, exit_point."""
    car = mod.CAR

    def convert(vertices, centre=(0, 0, 0)):
        cx, cy, cz = centre
        return [(c, cx - x, y - cy, cz - z) for c, x, y, z in vertices]

    body_near = mod.build_near(0, 0, 0, shadow=False, plates=plates, wheels=False)
    body_far = mod.build_far(0, 0, 0, shadow=False, wheels=False)
    meshes = [(0, 1, convert(body_near)), (0, 2, convert(body_far))]
    anchors = []
    for part, (zc, side) in enumerate(wheel_layout(car), 1):
        _, track, r, _ = car.axle(zc)
        centre = (side * track, r, zc)
        anchors.append((-centre[0], centre[1], -centre[2], r))
        for lod, builder in ((1, mod.build_wheel), (2, mod.build_far_wheel)):
            mesh = Mesh()
            builder(mesh, side, zc)
            meshes.append((part, lod, convert(finish(mesh, 0, 0, 0, 0), centre)))
    p = np.array([v[1:] for v in body_near])
    hw = float(np.abs(p[:, 0]).max())
    lo = (-hw, 0.0, float(-car.rear_z))
    hi = (hw, float(p[:, 1].max()), float(-car.front_z))
    sx, sy, sz = mod.SEAT                    # local frame: driver on the left (-x)
    seat = (-sx, sy, -sz)
    exit_point = (-sx + 1.25, 0.0, -sz)
    return {"submeshes": meshes, "wheels": anchors, "bmin": lo, "bmax": hi, "seat": seat, "exit_point": exit_point}
