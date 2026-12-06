"""Cheap low-poly trees (<= 16 triangles each): broadleaf, conifer, palm, oak and the suburban
kinds maple, live_oak, slash_pine, sabal, spruce (plus far_blob() cluster stand-ins).

Templates are built once per yaw variant with lighting baked, then instanced by scaling and
translating vertices (instancing keeps the pipeline fast with thousands of trees)."""
import math

import numpy as np

from zone_common import Mesh, hexrgb
from zone_style import PAL

N_YAW = 6


def _trunk(m, r, h, col, sides=3):
    for k in range(sides):
        a0 = 2 * math.pi * k / sides
        a1 = 2 * math.pi * (k + 1) / sides
        p0 = (r * math.cos(a0), 0, r * math.sin(a0)); p1 = (r * math.cos(a1), 0, r * math.sin(a1))
        q0 = (r * 0.7 * math.cos(a0), h, r * 0.7 * math.sin(a0)); q1 = (r * 0.7 * math.cos(a1), h, r * 0.7 * math.sin(a1))
        mid = ((p0[0] + p1[0]) / 2, 0, (p0[2] + p1[2]) / 2)
        m.quad(p0, p1, q1, q0, col, out=mid)


def broadleaf():
    """Unit tree, 1 m tall overall: trunk (6 tris) + skewed octahedron canopy (8 tris) = 14."""
    m = Mesh()
    _trunk(m, 0.035, 0.42, PAL["trunk"])
    cy, r, top, bot = 0.62, 0.30, 1.0, 0.30
    ring = [(r * math.cos(a), cy, r * math.sin(a)) for a in np.arange(4) * math.pi / 2 + math.pi / 4]
    c1, c2 = PAL["leaf"], PAL["leaf2"]
    for k in range(4):
        a, b = ring[k], ring[(k + 1) % 4]
        m.tri(a, b, (0, top, 0), c2 if k % 2 else c1, out=((a[0] + b[0]) / 2, 0.5, (a[2] + b[2]) / 2))
        m.tri(a, b, (0, bot, 0), c1 * 0.92, out=((a[0] + b[0]) / 2, -1.0, (a[2] + b[2]) / 2))
    return m


def conifer():
    """Unit conifer: trunk (6) + lower 4-sided tier with base (6) + upper tier (4) = 16."""
    m = Mesh()
    _trunk(m, 0.03, 0.25, PAL["trunk"])
    col = PAL["conifer"]
    for (y0, y1, r, base) in ((0.18, 0.70, 0.26, True), (0.50, 1.0, 0.18, False)):
        ring = [(r * math.cos(a), y0, r * math.sin(a)) for a in np.arange(4) * math.pi / 2]
        for k in range(4):
            a, b = ring[k], ring[(k + 1) % 4]
            m.tri(a, b, (0, y1, 0), col * (1.0 if y1 == 1.0 else 0.95), out=((a[0] + b[0]) / 2, 0.3, (a[2] + b[2]) / 2))
        if base:
            m.quad(*ring, col * 0.85, out=(0, -1, 0))
    return m


def palm():
    """Unit palm (1 m to the crown top): thin trunk (6) + star of 5 drooping fronds (2 tris each) = 16."""
    m = Mesh()
    _trunk(m, 0.035, 0.86, PAL["palm_trunk"])
    cy = 0.86
    for k in range(5):
        a = 2 * math.pi * k / 5
        dx, dz = math.cos(a), math.sin(a)
        px, pz = -dz, dx
        w, L = 0.07, 0.36
        base = (0, cy, 0)
        mid_l = (dx * L * 0.5 + px * w, cy + 0.10, dz * L * 0.5 + pz * w)
        mid_r = (dx * L * 0.5 - px * w, cy + 0.10, dz * L * 0.5 - pz * w)
        tip = (dx * L, cy - 0.10, dz * L)
        m.tri(base, mid_r, mid_l, PAL["frond"], out=(0, 1, 0), two_sided=True)
        m.tri(mid_l, mid_r, tip, PAL["frond"] * 0.9, out=(0, 1, 0), two_sided=True)
    return m


def oak():
    """Unit valley/coast live oak: short trunk (6) + broad, flat-topped dark canopy: 5-sided ring
    to an apex (5) and to a low underside point (5) = 16. Wider than tall (width_scale ~1.6)."""
    m = Mesh()
    _trunk(m, 0.05, 0.40, PAL["trunk"] * 0.85)
    cy, r = 0.55, 0.36
    ring = [(r * math.cos(a), cy + 0.05 * math.sin(3 * a), r * math.sin(a)) for a in np.arange(5) * 2 * math.pi / 5]
    c1, c2 = PAL["oak"], PAL["oak"] * 1.12
    for k in range(5):
        a, b = ring[k], ring[(k + 1) % 5]
        m.tri(a, b, (0.04, 1.0, -0.03), c2 if k % 2 else c1, out=((a[0] + b[0]) / 2, 0.5, (a[2] + b[2]) / 2))
        m.tri(a, b, (0, 0.34, 0), c1 * 0.85, out=((a[0] + b[0]) / 2, -1.0, (a[2] + b[2]) / 2))
    return m


# ---------------------------------------------------------------- suburban kinds (Midwest / Florida)
MAPLE = hexrgb("#4F7D35")
MAPLE2 = hexrgb("#62903F")
LIVE_OAK = hexrgb("#3B5530")
LIVE_OAK2 = hexrgb("#466238")
MOSS = hexrgb("#8E9A82")             # Spanish moss grey-green under live oak canopies
PINE_TRUNK = hexrgb("#6E5A48")
PINE_CROWN = hexrgb("#34522C")
SABAL_TRUNK = hexrgb("#7D7262")
SABAL_FROND = hexrgb("#5A7F3C")
SPRUCE = hexrgb("#2F4A31")


def _bicone(m, cy, r, top, bot, n, c_top, c_bot, phase=0.0, wobble=0.0, top_off=(0.0, 0.0)):
    """n-gon ring at cy (radius r, optional per-vertex wobble) to an apex at top and a point at bot."""
    ring = []
    for k in range(n):
        a = phase + 2 * math.pi * k / n
        rr = r * (1.0 + wobble * math.sin(3.7 * k + 1.3))
        ring.append((rr * math.cos(a), cy + wobble * 0.3 * r * math.cos(2.3 * k), rr * math.sin(a)))
    for k in range(n):
        a, b = ring[k], ring[(k + 1) % n]
        o = ((a[0] + b[0]) / 2, 0.0, (a[2] + b[2]) / 2)
        ct = c_top[k % len(c_top)] if isinstance(c_top, list) else c_top
        m.tri(a, b, (top_off[0], top, top_off[1]), ct, out=(o[0], 0.5, o[2]))
        if bot is not None:
            m.tri(a, b, (0, bot, 0), c_bot, out=(o[0], -1.0, o[2]))


def _spike_trunk(m, r, h, col):
    """Cheap trunk: 3-sided pyramid from the ground to a point hidden inside the canopy (3 tris)."""
    ring = [(r * math.cos(a), 0.0, r * math.sin(a)) for a in (0.3 + k * 2 * math.pi / 3 for k in range(3))]
    for k in range(3):
        a, b = ring[k], ring[(k + 1) % 3]
        m.tri(a, b, (0, h, 0), col, out=((a[0] + b[0]) / 2, 0.0, (a[2] + b[2]) / 2))


def _crown(m, cy, r, top, bot, n, cols, c_bot, phase=0.0, lumps=0.0, top_off=(0.0, 0.0), seed=1.3):
    """Rounded deciduous crown: an n-gon ring whose vertices alternate up/down and in/out (a lumpy
    silhouette instead of a clean diamond), a low domed apex and a shallow underside. 2n tris."""
    ring = []
    for k in range(n):
        a = phase + 2 * math.pi * k / n
        rr = r * (1.0 + lumps * math.sin(2.7 * k + seed))
        yy = cy + lumps * 0.9 * r * (1 if k % 2 else -1)
        ring.append((rr * math.cos(a), yy, rr * math.sin(a)))
    for k in range(n):
        a, b = ring[k], ring[(k + 1) % n]
        o = ((a[0] + b[0]) / 2, 0.0, (a[2] + b[2]) / 2)
        m.tri(a, b, (top_off[0], top, top_off[1]), cols[k % len(cols)], out=(o[0], 0.45, o[2]))
        m.tri(a, b, (0, bot, 0), c_bot, out=(o[0], -1.0, o[2]))
    return ring


def maple():
    """Unit Midwest maple / ash: spike trunk (3) + broad lumpy hexagonal crown with a domed top and a
    shallow, darker underside (12) = 15 (no pale diamond tip under the crown)."""
    m = Mesh()
    _spike_trunk(m, 0.045, 0.62, PAL["trunk"] * 0.9)
    _crown(m, 0.57, 0.40, 0.97, 0.30, 6, [MAPLE, MAPLE2, MAPLE * 1.05], MAPLE * 0.84, lumps=0.08)
    return m


MW_OAK = hexrgb("#43692F")
MW_OAK2 = hexrgb("#557A38")


def midwest_oak():
    """Unit Midwest oak / elm (width_scale ~1.25): spike trunk (3) + wide, flat-bottomed heptagonal
    crown, darker than the maples (14) = 17."""
    m = Mesh()
    _spike_trunk(m, 0.05, 0.58, PAL["trunk"] * 0.8)
    _crown(m, 0.54, 0.44, 0.95, 0.30, 6, [MW_OAK, MW_OAK2], MW_OAK * 0.82, phase=0.2, lumps=0.09, top_off=(0.03, -0.02),
           seed=0.4)
    return m


def live_oak():
    """Unit Florida live oak (use width_scale ~2.2): low trunk (3) + very wide, flat, spreading crown
    (12) whose underside is pale Spanish-moss grey-green, with two moss strands hanging under the
    limbs (2, two-sided) = 17."""
    m = Mesh()
    _spike_trunk(m, 0.035, 0.55, PAL["trunk"] * 0.75)
    ring = _crown(m, 0.52, 0.48, 0.88, 0.44, 6, [LIVE_OAK, LIVE_OAK2, LIVE_OAK * 1.06], MOSS * 0.92, phase=0.3,
                  lumps=0.06, top_off=(0.05, -0.03), seed=2.1)
    for k in (1, 4):
        a = ring[k]
        x, y, z = a[0] * 0.8, a[1] - 0.02, a[2] * 0.8
        px, pz = -a[2] * 0.12, a[0] * 0.12
        m.tri((x - px, y, z - pz), (x + px, y, z + pz), (x * 0.97, y - 0.17, z * 0.97), MOSS * 0.86, out=(a[0], 0, a[2]),
              two_sided=True)
    return m


def slash_pine():
    """Unit slash pine: tall straight bare trunk to 0.72 (6) + small, flat-topped irregular dark crown
    high up (8) = 14."""
    m = Mesh()
    _trunk(m, 0.016, 0.80, PINE_TRUNK)
    _crown(m, 0.87, 0.19, 0.985, 0.78, 4, [PINE_CROWN, PINE_CROWN * 1.12], PINE_CROWN * 0.78, phase=0.4,
           lumps=0.16, top_off=(0.03, 0.02), seed=0.9)
    return m


def sabal():
    """Unit sabal (cabbage) palm: rough trunk to 0.74 (6) + round head of 5 fan fronds (10) = 16."""
    m = Mesh()
    _trunk(m, 0.045, 0.76, SABAL_TRUNK)
    cy = 0.76
    for k in range(5):
        a = 2 * math.pi * k / 5 + 0.2
        dx, dz = math.cos(a), math.sin(a)
        px, pz = -dz, dx
        lift = (0.20, -0.04, 0.12, 0.0, 0.16)[k]     # some fans up, some level: a round head
        L, w = 0.24, 0.13
        base = (0, cy, 0)
        tip = (dx * L, cy + lift + 0.06, dz * L)
        l = (dx * L * 0.7 + px * w, cy + lift * 0.7 + 0.10, dz * L * 0.7 + pz * w)
        r = (dx * L * 0.7 - px * w, cy + lift * 0.7 + 0.10, dz * L * 0.7 - pz * w)
        c = SABAL_FROND * (1.0 if k % 2 else 0.9)
        m.tri(base, r, tip, c, out=(0, 1, 0), two_sided=True)
        m.tri(base, tip, l, c * 0.94, out=(0, 1, 0), two_sided=True)
    return m


def spruce():
    """Unit dark narrow spruce: short trunk (6) + 6-sided lower cone (6) + 4-sided top cone (4) = 16."""
    m = Mesh()
    _trunk(m, 0.025, 0.12, PAL["trunk"])
    _bicone(m, 0.08, 0.19, 0.80, None, 6, [SPRUCE, SPRUCE * 1.08], None)
    _bicone(m, 0.48, 0.12, 1.0, None, 4, SPRUCE * 1.04, None, phase=0.4)
    return m


# average canopy colour per kind (far cluster blobs, minimaps)
FAR_COLOURS = {
    "broadleaf": (PAL["leaf"] + PAL["leaf2"]) / 2 * 0.95,
    "conifer": PAL["conifer"] * 0.95,
    "palm": PAL["frond"] * 0.85 + PAL["palm_trunk"] * 0.15,
    "oak": PAL["oak"] * 0.98,
    "maple": (MAPLE + MAPLE2) / 2 * 0.95,
    "midwest_oak": (MW_OAK + MW_OAK2) / 2 * 0.95,
    "live_oak": (LIVE_OAK + LIVE_OAK2) / 2 * 0.85 + MOSS * 0.15,
    "slash_pine": PINE_CROWN * 0.8 + PINE_TRUNK * 0.2,
    "sabal": SABAL_FROND * 0.85 + SABAL_TRUNK * 0.15,
    "spruce": SPRUCE,
}
# recommended width_scale for instance() per kind
WIDTH_SCALE = {"broadleaf": 1.0, "conifer": 1.0, "palm": 1.0, "oak": 1.6, "maple": 1.0, "live_oak": 1.75,
               "slash_pine": 1.0, "sabal": 1.0, "spruce": 0.9, "midwest_oak": 1.25}


def blob_colour(kind_or_colour):
    """Tree kind name -> its FAR_COLOURS entry; an rgb triple passes through."""
    if isinstance(kind_or_colour, str):
        return FAR_COLOURS[kind_or_colour]
    return np.asarray(kind_or_colour, dtype=np.float64)


def far_blob(x, y, z, radius, height, rgb, yaw_deg=0.0, rz=None):
    """Canopy blob standing in for a CLUSTER of trees from 90+ m: squashed octahedron, 8 tris,
    lighting baked. (x, y, z) = ground point under the centre; radius in xz (rz = optional second
    radius along local z, rotated by yaw); canopy spans y + 0.2*height .. y + height.
    rgb may be a tree kind name. -> (P (8,3,3), abgr (8,3))"""
    col = blob_colour(rgb)
    rz = radius if rz is None else rz
    m = Mesh()
    cy = y + 0.55 * height
    ring = [(radius * math.cos(a), cy, rz * math.sin(a)) for a in np.arange(4) * math.pi / 2]
    for k in range(4):
        a, b = ring[k], ring[(k + 1) % 4]
        o = ((a[0] + b[0]) / 2, 0.0, (a[2] + b[2]) / 2)
        m.tri(a, b, (0, y + height, 0), col * (1.0 if k % 2 else 1.05), out=(o[0], 0.6, o[2]))
        m.tri(a, b, (0, y + 0.2 * height, 0), col * 0.85, out=(o[0], -0.6, o[2]))
    return m.transformed(yaw_deg=yaw_deg, tx=x, tz=z).bake()


_TEMPLATES = {}
_KINDS = {"broadleaf": broadleaf, "conifer": conifer, "palm": palm, "oak": oak, "maple": maple,
          "live_oak": live_oak, "slash_pine": slash_pine, "sabal": sabal, "spruce": spruce, "midwest_oak": midwest_oak}


def templates(kind):
    if kind not in _TEMPLATES:
        base = _KINDS[kind]()
        _TEMPLATES[kind] = [base.transformed(yaw_deg=360.0 * k / N_YAW).bake() for k in range(N_YAW)]
    return _TEMPLATES[kind]


def instance(kind, x, y, z, height, width_scale, variant):
    """-> (P (n,3,3), abgr (n,3)) for one tree. width_scale scales the canopy radius vs height."""
    P, C = templates(kind)[variant % N_YAW]
    Q = P.copy()
    Q[..., 0] *= height * width_scale
    Q[..., 2] *= height * width_scale
    Q[..., 1] *= height
    Q += (x, y, z)
    return Q, C
