"""Street furniture and small props (original low-poly models, a handful of triangles each).

Each template is a zone_common.Mesh in local metres, base at y=0, "front" facing local -z.
instance() rotates by an arbitrary compass yaw, translates and bakes lighting, so props can face
the path they stand beside. Triangle counts (see tests): lamp 12, bench 10, picnic table 12,
bike rack 4, bike 11, bin 10, bollard 6, bush 8, flagpole 6, artwork 10, statue 50.
"""
import math

import numpy as np

from zone_common import Mesh, hexrgb, pack_abgr, shade
from models.prims import box, frustum

POLE = hexrgb("#2F3A33")          # dark green-black lamp posts / racks
LAMP = hexrgb("#F4EBC8")
WOOD = hexrgb("#8A6440")
WOOD_DARK = hexrgb("#6A4A30")
METAL = hexrgb("#6F7377")
BIN = hexrgb("#3E5240")
BUSH = hexrgb("#4E7A38")
BUSH2 = hexrgb("#5E8A3E")
HEDGE = hexrgb("#47703A")
BRONZE = hexrgb("#6E5233")
STATUE_BRONZE = hexrgb("#4F4A3A")   # weathered statue bronze
STATUE_STONE = hexrgb("#D4CEC2")
STONE_MATERIALS = {"stone", "marble", "granite", "limestone", "sandstone", "concrete"}
BIKE_FRAMES = [hexrgb(h) for h in ("#B8322A", "#2A5DA8", "#2E2E2E", "#DADADA", "#3E8A4E", "#D9A83A", "#7A4A9A", "#5A6A78")]
TIRE = hexrgb("#262626")


def lamp():
    """3.8 m post with a lantern head: 6 (post) + 6 (lantern, open pyramid + cap)."""
    m = Mesh()
    frustum(m, 0, 0, 0.09, 0.06, 0.0, 3.4, 3, POLE, cap=False)
    frustum(m, 0, 0, 0.12, 0.26, 3.3, 3.75, 3, LAMP, cap=False)
    frustum(m, 0, 0, 0.30, 0.0, 3.75, 3.95, 3, POLE)
    return m


def bench():
    """1.8 m slatted bench: seat (2) + back (2) + front skirt (2) + two end legs (4)."""
    m = Mesh()
    w, d = 0.9, 0.22
    m.quad((-w, 0.45, -d), (w, 0.45, -d), (w, 0.45, d), (-w, 0.45, d), WOOD, out=(0, 1, 0))
    m.quad((-w, 0.48, d), (w, 0.48, d), (w, 0.92, d + 0.08), (-w, 0.92, d + 0.08), WOOD, out=(0, 0.3, -1), two_sided=True)
    m.quad((-w, 0.30, -d), (w, 0.30, -d), (w, 0.45, -d), (-w, 0.45, -d), WOOD_DARK, out=(0, 0, -1))
    for sx in (-1, 1):
        x = sx * (w - 0.08)
        m.quad((x, 0, -d), (x, 0, d), (x, 0.45, d), (x, 0.45, -d), METAL, out=(sx, 0, 0), two_sided=True)
        m.tri((x, 0.45, d), (x, 0.92, d + 0.08), (x, 0.45, d - 0.1), METAL, out=(sx, 0, 0), two_sided=True)
    return m


def picnic_table():
    """Table top (2) + two benches (4) + two A-frame legs (4) + top front edge (2)."""
    m = Mesh()
    w = 0.9
    m.quad((-w, 0.75, -0.38), (w, 0.75, -0.38), (w, 0.75, 0.38), (-w, 0.75, 0.38), WOOD, out=(0, 1, 0))
    m.quad((-w, 0.68, -0.38), (w, 0.68, -0.38), (w, 0.75, -0.38), (-w, 0.75, -0.38), WOOD_DARK, out=(0, 0, -1))
    for sz in (-1, 1):
        z0, z1 = sz * 0.55, sz * 0.80
        m.quad((-w, 0.45, min(z0, z1)), (w, 0.45, min(z0, z1)), (w, 0.45, max(z0, z1)), (-w, 0.45, max(z0, z1)), WOOD, out=(0, 1, 0))
    for sx in (-1, 1):
        x = sx * (w - 0.15)
        m.quad((x, 0, -0.75), (x, 0, 0.75), (x, 0.72, 0.15), (x, 0.72, -0.15), WOOD_DARK, out=(sx, 0, 0), two_sided=True)
    return m


def bike_rack():
    """Rack rail 3 m long along local x, 4 tris: a top rail and a low rail (two-sided strips), so the rack reads
    as rails the wheels stand in, not as a wall panel."""
    m = Mesh()
    m.quad((-1.5, 0.70, 0), (1.5, 0.70, 0), (1.5, 0.82, 0), (-1.5, 0.82, 0), METAL, out=(0, 0, -1), two_sided=True)
    m.quad((-1.5, 0.22, 0), (1.5, 0.22, 0), (1.5, 0.32, 0), (-1.5, 0.32, 0), METAL * 0.95, out=(0, 0, -1), two_sided=True)
    return m


def bike(frame_col):
    """Parked bicycle along local z (front wheel at +z, 1.7 m long), 11 tris, no slivers or spikes: two
    flat-bottomed hexagon wheels (4 tris each), the frame's front triangle (bottom bracket, saddle, head tube; 1)
    and a handlebar bar facing forward (2), which keeps a bike visible end-on. (A filled 4-point frame panel read
    as a coloured gem from above.)
    (The old 10-tri silhouette of pentagon fans and long stay / fork slivers read as shards in rack rows.)"""
    m = Mesh()
    r = 0.33
    hub = r * math.sin(math.pi / 3)                  # flat-bottomed hexagon: the bottom edge sits on the ground
    for zc in (-0.52, 0.52):
        pts = [(0, hub + r * math.sin(a), zc + r * math.cos(a)) for a in np.arange(6) * math.pi / 3]
        for k in (1, 2, 3, 4):
            m.tri(pts[0], pts[k], pts[k + 1], TIRE, out=(1, 0, 0), two_sided=True)
    m.tri((0, 0.36, -0.02), (0, 0.80, -0.20), (0, 0.82, 0.34), frame_col, out=(1, 0, 0), two_sided=True)   # front triangle
    m.quad((-0.28, 0.80, 0.40), (0.28, 0.80, 0.40), (0.28, 0.93, 0.40), (-0.28, 0.93, 0.40), TIRE * 1.4,
           out=(0, 0, 1), two_sided=True)
    return m


def bin_():
    """Waste basket: 4-sided slightly tapered prism with lid (10)."""
    m = Mesh()
    frustum(m, 0, 0, 0.32, 0.36, 0.0, 0.95, 4, BIN, phase=math.pi / 4, cap=True, cap_col=BIN * 0.7)
    return m


def bollard():
    m = Mesh()
    frustum(m, 0, 0, 0.12, 0.10, 0.0, 0.9, 3, hexrgb("#C9BFAE"), cap=False)
    return m


def bush(col):
    """Rounded shrub: squashed octahedron (8 tris), 1 m wide / 1 m tall unit."""
    m = Mesh()
    ring = [(0.5 * math.cos(a), 0.45, 0.5 * math.sin(a)) for a in np.arange(4) * math.pi / 2 + math.pi / 4]
    for k in range(4):
        a, b = ring[k], ring[(k + 1) % 4]
        o = ((a[0] + b[0]) / 2, 0, (a[2] + b[2]) / 2)
        m.tri(a, b, (0, 1.0, 0), col if k % 2 else col * 1.08, out=(o[0], 0.6, o[2]))
        m.tri(a, b, (0, 0.0, 0), col * 0.8, out=(o[0], -0.5, o[2]))
    return m


def flagpole():
    m = Mesh()
    frustum(m, 0, 0, 0.08, 0.04, 0.0, 9.0, 3, hexrgb("#D8D8D8"), cap=False)
    return m


def artwork():
    """Generic outdoor sculpture: stone plinth (box, 10 incl. top) + bronze block on top is left to
    the plinth top colour; cheap and reads as 'statue on a plinth'."""
    m = Mesh()
    box(m, 0, 0, 0.9, 0.9, 0.0, 1.0, hexrgb("#BDB4A6"))
    frustum(m, 0, 0, 0.30, 0.18, 1.0, 2.6, 3, BRONZE, cap=False)
    return m


def standing_figure(m, y0, h, col, x=0.0, z=0.0):
    """A generic standing figure (coat or robe, torso, arms at the sides, head) of height h on y0, facing -z:
    40 tris. Shared by the OSM statue prop and campus_structures.statue."""
    frustum(m, x, z, 0.12 * h, 0.095 * h, y0, y0 + 0.50 * h, 4, col, cap=False)              # legs under a long coat
    frustum(m, x, z, 0.095 * h, 0.125 * h, y0 + 0.50 * h, y0 + 0.82 * h, 4, col * 1.04)      # torso, square shoulders
    for side in (-1, 1):
        frustum(m, x + side * 0.16 * h, z, 0.035 * h, 0.042 * h, y0 + 0.46 * h, y0 + 0.81 * h, 3, col * 0.96,
                phase=0.0, cap=False)                                                     # arms
    frustum(m, x, z, 0.055 * h, 0.048 * h, y0 + 0.83 * h, y0 + h, 4, col * 1.08)          # head


def statue(col):
    """tourism=artwork artwork_type=statue / historic=memorial memorial=statue: plinth (10) + figure (40) = 50 tris."""
    m = Mesh()
    box(m, 0, 0, 0.9, 0.9, 0.0, 1.1, hexrgb("#BDB4A6"))
    standing_figure(m, 1.1, 1.9, col)
    return m


_T = {}


def template(kind, variant=0):
    key = (kind, variant)
    if key not in _T:
        if kind == "bike":
            mesh = bike(BIKE_FRAMES[variant % len(BIKE_FRAMES)])
        elif kind == "bush":
            mesh = bush(BUSH if variant % 2 else BUSH2)
        elif kind == "statue":
            mesh = statue(STATUE_STONE if variant % 2 else STATUE_BRONZE)
        else:
            mesh = {"lamp": lamp, "bench": bench, "picnic": picnic_table, "rack": bike_rack, "bin": bin_,
                    "bollard": bollard, "flagpole": flagpole, "artwork": artwork}[kind]()
        _T[key] = mesh.arrays()
    return _T[key]


def instance(kind, x, y, z, yaw_deg=0.0, scale=(1.0, 1.0, 1.0), variant=0):
    """-> (P (n,3,3), abgr (n,3)) for one prop with lighting baked after rotation."""
    P, C, two = template(kind, variant)
    sx, sy, sz = scale
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    X, Y, Zl = P[..., 0] * sx, P[..., 1] * sy, P[..., 2] * sz
    Q = np.stack([X * c - Zl * s + x, Y + y, X * s + Zl * c + z], axis=-1)
    sh = np.empty(len(Q))
    if (~two).any():
        sh[~two] = shade(Q[~two])
    if two.any():
        sh[two] = shade(Q[two], two_sided=True)
    return Q, pack_abgr(C * sh[:, None, None])


def hedge(x0, z0, x1, z1, y0, height=0.9, width=0.8):
    """Box hedge along a segment (sides + top + ends = 10 tris), y0 = ground at the segment."""
    m = Mesh()
    L = math.hypot(x1 - x0, z1 - z0)
    if L < 0.5:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    yaw = math.atan2(z1 - z0, x1 - x0)
    box(m, (x0 + x1) / 2, (z0 + z1) / 2, L, width, y0 - 0.1, y0 + height, HEDGE, top_col=HEDGE * 1.12, yaw=yaw)
    return m.bake()
