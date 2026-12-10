"""Cheap low-poly trees (<= 18 triangles each): broadleaf, conifer, palm, oak and the suburban
kinds maple, live_oak, slash_pine, sabal, spruce, tall_spruce, arborvitae, plus the mature yard
shade trees shade_maple / shade_oak (45 tris, two-lobed) and their lean stand-in shade_lean (19),
and far_blob() cluster stand-ins.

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
    """Unit palm (1 m to the crown top): thin trunk (6) + a skirt of dead fronds round the crown shaft (3) +
    8 arching fronds in two tiers, upper ones lifted and brighter, lower ones drooping and older (2 tris each,
    a creased blade: base, a raised wide middle, a dropped tip) = 25. Reads as a crown with volume from chase
    height instead of a flat disc on a pole (visual-glitches 2026-12-07)."""
    m = Mesh()
    _trunk(m, 0.035, 0.86, PAL["palm_trunk"])
    cy = 0.86
    skirt = PAL["palm_trunk"] * 0.62 + PAL["frond"] * 0.25
    ring = [(0.075 * math.cos(a), cy - 0.02, 0.075 * math.sin(a)) for a in (0.4 + k * 2 * math.pi / 3 for k in range(3))]
    for k in range(3):
        a, b = ring[k], ring[(k + 1) % 3]
        m.tri(a, b, (0, cy - 0.13, 0), skirt, out=((a[0] + b[0]) / 2, -0.3, (a[2] + b[2]) / 2), two_sided=True)
    for k in range(8):
        upper = k % 2 == 0
        a = 2 * math.pi * k / 8 + (0.0 if upper else 0.2)
        dx, dz = math.cos(a), math.sin(a)
        px, pz = -dz, dx
        L = 0.40 if upper else 0.44
        w = 0.085 if upper else 0.075
        lift, drop = (0.13, 0.02) if upper else (0.06, -0.15)
        col = PAL["frond"] * (1.08 if upper else 0.86)
        base = (0, cy + 0.02, 0)
        mid_l = (dx * L * 0.48 + px * w, cy + lift, dz * L * 0.48 + pz * w)
        mid_r = (dx * L * 0.48 - px * w, cy + lift, dz * L * 0.48 - pz * w)
        tip = (dx * L, cy + drop, dz * L)
        m.tri(base, mid_r, mid_l, col, out=(0, 1, 0), two_sided=True)
        m.tri(mid_l, mid_r, tip, col * 0.92, out=(0, 1, 0), two_sided=True)
    return m


def oak():
    """Unit valley/coast live oak (width_scale ~1.6): short trunk (6) + a broad rounded crown in two lobes, a
    4-sided cushion dome (16) and a lower offset side lobe (8) = 30. The old single flat cone read as a dark
    umbrella from chase height (visual-glitches 2026-12-07)."""
    m = Mesh()
    _trunk(m, 0.05, 0.42, PAL["trunk"] * 0.85)
    c1, c2 = PAL["oak"], PAL["oak"] * 1.14
    _dome(m, 0.03, -0.02, 0.56, 0.34, 0.40, 4, [c1, c2, c1 * 1.05], c1 * 0.8, c2 * 1.08, under=0.45, phase=0.3,
          lumps=0.1, seed=0.9)
    side = Mesh()
    _crown(side, 0.53, 0.22, 0.80, 0.40, 4, [c2, c1 * 1.08], c1 * 0.78, phase=0.6, lumps=0.12, seed=2.1)
    m.extend(side.transformed(tx=-0.17, tz=0.09))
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
    """Unit live oak (Florida / Texas; use width_scale ~1.75): a low 3-sided trunk (3) under a broad rounded crown
    in two lobes, a 4-sided cushion dome (16) and a lower offset side lobe (8), with a pale Spanish-moss underside
    and two moss strands (2, two-sided) = 29. The old single flat hexagonal disc read as a dark umbrella on a pole
    (UT Austin South Mall, campus-fidelity 2026-12-08)."""
    m = Mesh()
    _spike_trunk(m, 0.04, 0.50, PAL["trunk"] * 0.75)
    c1, c2 = LIVE_OAK2, LIVE_OAK2 * 1.12
    _dome(m, 0.04, -0.03, 0.50, 0.36, 0.44, 4, [c1, c2, c1 * 1.06], MOSS * 0.9, c2 * 1.08, under=0.45, phase=0.3,
          lumps=0.1, seed=2.1)
    side = Mesh()
    ring = _crown(side, 0.46, 0.27, 0.78, 0.34, 4, [c2, c1 * 1.04], MOSS * 0.86, phase=0.6, lumps=0.12, seed=0.8)
    m.extend(side.transformed(tx=-0.22, tz=0.10))
    for k in (0, 2):
        a = ring[k]
        x, y, z = a[0] * 0.8 - 0.22, a[1] - 0.04, a[2] * 0.8 + 0.10
        px, pz = -a[2] * 0.12, a[0] * 0.12
        m.tri((x - px, y, z - pz), (x + px, y, z + pz), (x * 0.97, y - 0.15, z * 0.97), MOSS * 0.86, out=(a[0], 0, a[2]),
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



# ---------------------------------------------------------------- mature yard trees (established lots)
# Established Midwest lots have big shade trees (10-16 m tall, 10-14 m wide) with rounded, multi-lobed
# crowns on a visible trunk, plus tall spruces and arborvitae columns. Each template is a few
# low-poly lobes; colour variation comes from per-variant tints (templates()).
SHADE = hexrgb("#52803A")
SHADE2 = hexrgb("#659342")
SHADE_OAK = hexrgb("#42662D")
SHADE_OAK2 = hexrgb("#517636")
BARK = hexrgb("#5E5045")
TALL_SPRUCE = hexrgb("#2E4A30")
ARBORVITAE = hexrgb("#3E5F32")


def _limb(m, base, tip, r, col):
    """Branch: 3-sided spike from a small ring around base to tip (3 tris)."""
    ring = [(base[0] + r * math.cos(a), base[1], base[2] + r * math.sin(a)) for a in (0.5 + k * 2 * math.pi / 3 for k in range(3))]
    for k in range(3):
        a, b = ring[k], ring[(k + 1) % 3]
        o = ((a[0] + b[0]) / 2 - base[0], 0.0, (a[2] + b[2]) / 2 - base[2])
        m.tri(a, b, tip, col, out=o)


def _dome(m, cx, cz, cy, r, h, n, cols, c_bot, c_cap, under=0.3, phase=0.0, lumps=0.06, seed=1.3):
    """Rounded crown lobe: a flat underside cone (n tris, 'under' * r below the ring), the widest
    ring at cy, a band up to a narrower half-step-rotated shoulder ring (2n) and a low cap (n) = 4n.
    Two rings make it read as a round cushion instead of a diamond."""
    ring, sh = [], []
    for k in range(n):
        a = phase + 2 * math.pi * k / n
        rr = r * (1.0 + lumps * math.sin(2.7 * k + seed))
        ring.append((cx + rr * math.cos(a), cy + lumps * 0.6 * r * math.sin(1.9 * k + seed), cz + rr * math.sin(a)))
        a2 = a + math.pi / n
        r2 = 0.74 * r * (1.0 + lumps * math.cos(2.1 * k + seed))
        sh.append((cx + r2 * math.cos(a2), cy + 0.62 * h, cz + r2 * math.sin(a2)))
    apex = (cx, cy + h, cz)
    bot = (cx, cy - under * r, cz)
    for k in range(n):
        a, b = ring[k], ring[(k + 1) % n]
        s0, s1 = sh[k - 1], sh[k]
        o = ((a[0] + b[0]) / 2 - cx, 0.0, (a[2] + b[2]) / 2 - cz)
        m.tri(a, b, bot, c_bot, out=(o[0], -1.0, o[2]))
        m.tri(a, b, s1, cols[k % len(cols)], out=(o[0], 0.2, o[2]))
        so = ((s0[0] + s1[0]) / 2 - cx, 0.0, (s0[2] + s1[2]) / 2 - cz)
        m.tri(s0, s1, a, cols[(k + 1) % len(cols)] * 0.97, out=(so[0], 0.35, so[2]))
        m.tri(s0, s1, apex, c_cap, out=(so[0], 0.8, so[2]))


def shade_maple():
    """Unit mature shade tree (sugar/red maple, ash, linden; use width_scale ~1.0 at 10-16 m): a
    tapered 3-sided trunk (6) with a forked limb (3) into two overlapping rounded domes, 5-sided
    (20) and a lower 4-sided one (16): a round, two-lobed crown from ~0.3 up = 45 tris."""
    m = Mesh()
    _trunk(m, 0.024, 0.50, BARK)
    _limb(m, (0.0, 0.30, 0.0), (0.15, 0.50, 0.06), 0.013, BARK * 0.95)
    _dome(m, -0.07, -0.03, 0.60, 0.31, 0.40, 5, [SHADE, SHADE2, SHADE * 1.05], SHADE * 0.84, SHADE2 * 1.06, under=0.6,
          seed=0.7)
    _dome(m, 0.17, 0.08, 0.50, 0.25, 0.33, 4, [SHADE2, SHADE * 1.03], SHADE * 0.82, SHADE2 * 1.02, under=0.65,
          phase=0.4, lumps=0.08, seed=2.2)
    return m


def shade_oak():
    """Unit mature oak / elm / sycamore (width_scale ~1.15): heavier trunk (6) and limb (3), a broad
    flatter 5-sided dome (20) and a wide 4-sided side dome (16), darker green = 45."""
    m = Mesh()
    _trunk(m, 0.030, 0.48, BARK * 0.92)
    _limb(m, (0.0, 0.28, 0.0), (-0.16, 0.47, -0.05), 0.016, BARK * 0.9)
    _dome(m, 0.07, 0.02, 0.60, 0.32, 0.36, 5, [SHADE_OAK, SHADE_OAK2], SHADE_OAK * 0.82, SHADE_OAK2 * 1.05, under=0.55,
          phase=0.4, seed=0.3)
    _dome(m, -0.18, -0.07, 0.50, 0.26, 0.30, 4, [SHADE_OAK2, SHADE_OAK * 1.05], SHADE_OAK * 0.8, SHADE_OAK2,
          under=0.6, phase=0.1, lumps=0.08, seed=1.7)
    return m


def shade_lean():
    """Unit mature shade tree for lots far from home (pak budget): spike trunk (3) + one rounded
    4-sided dome low on the trunk (16) = 19. Same size and silhouette scale as shade_maple."""
    m = Mesh()
    _spike_trunk(m, 0.03, 0.62, BARK)
    _dome(m, 0.0, 0.0, 0.56, 0.40, 0.42, 4, [SHADE, SHADE2, SHADE_OAK2], SHADE * 0.84, SHADE2 * 1.04, under=0.6,
          phase=0.3, lumps=0.1, seed=0.9)
    return m


def tall_spruce():
    """Unit tall Colorado/Norway spruce (width_scale ~0.8 at 11-17 m): spike trunk (3) + three
    stacked cones, 6-, 5- and 4-sided (6 + 5 + 4), skirts touching the lawn = 18."""
    m = Mesh()
    _spike_trunk(m, 0.02, 0.3, BARK * 0.85)
    _bicone(m, 0.05, 0.24, 0.62, None, 6, [TALL_SPRUCE, TALL_SPRUCE * 1.08], None, wobble=0.05)
    _bicone(m, 0.36, 0.17, 0.84, None, 5, [TALL_SPRUCE * 1.04, TALL_SPRUCE * 0.96], None, phase=0.3, wobble=0.05)
    _bicone(m, 0.62, 0.10, 1.0, None, 4, TALL_SPRUCE * 1.06, None, phase=0.7)
    return m


def arborvitae():
    """Unit arborvitae / juniper column (width_scale ~0.32 at 4-7 m): 5-sided column bulging at 0.45
    (10) to a rounded point (5) = 15; no trunk (foliage to the ground)."""
    m = Mesh()
    lo = [(0.36 * math.cos(a), 0.0, 0.36 * math.sin(a)) for a in np.arange(5) * 2 * math.pi / 5]
    mid = [(0.5 * math.cos(a + 0.3), 0.45, 0.5 * math.sin(a + 0.3)) for a in np.arange(5) * 2 * math.pi / 5]
    for k in range(5):
        a, b, c, d = lo[k], lo[(k + 1) % 5], mid[(k + 1) % 5], mid[k]
        o = ((a[0] + b[0]) / 2, 0.0, (a[2] + b[2]) / 2)
        m.quad(a, b, c, d, ARBORVITAE * (0.92 if k % 2 else 0.86), out=o)
        m.tri(d, c, (0.0, 1.0, 0.0), ARBORVITAE * (1.05 if k % 2 else 1.0), out=(o[0], 0.4, o[2]))
    return m


# ---------------------------------------------------------------- Stanford species (Stanford Open Campus Map)
# The dataset (HF Alexanderyue/stanford-open-campus-map, ODbL/DbCL) places every campus tree with a species
# prototype, height and crown width (tools/stanford_ocm_trees.py). These are its main species at PSP cost: each
# reads by its silhouette (broad dome, umbrella, cone, a tall pole with a head) and colour, at unit height.
CLO = hexrgb("#3E5A2F")            # coast live oak: dark, dense olive green
CLO2 = hexrgb("#4B6A37")
VOAK = hexrgb("#5D7B3C")           # valley oak: lighter, yellower, open
VOAK2 = hexrgb("#6C8B45")
OAK_BARK = hexrgb("#5A4C40")
CIDP_FROND = hexrgb("#557F36")     # Canary Island date palm: heavy dark crown on a thick trunk
CIDP_TRUNK = hexrgb("#8A7354")
CIDP_KNOB = hexrgb("#9C8458")      # the pineapple-cut stubs under the crown
WASH_FROND = hexrgb("#6A8F42")     # Mexican fan palm: small bright fan head on a very slim pole
WASH_TRUNK = hexrgb("#8E7E68")
WASH_SKIRT = hexrgb("#7C6648")     # the dead-frond skirt
EUC = hexrgb("#6B8262")            # eucalyptus: blue-grey green, open, on a pale trunk
EUC2 = hexrgb("#7A9070")
EUC_BARK = hexrgb("#C4B9A2")
REDWOOD = hexrgb("#2F4B2D")        # coast redwood: very dark narrow spire, red-brown trunk
REDWOOD_BARK = hexrgb("#7B4A35")
OLIVE = hexrgb("#8A9677")          # olive: silvery grey-green
OLIVE2 = hexrgb("#97A283")
PINE = hexrgb("#3B5832")           # Monterey / Aleppo pine: dark irregular crown high on a bare trunk
PINE2 = hexrgb("#47663A")
STONE_PINE = hexrgb("#466335")     # Italian stone pine: flat umbrella


def coast_live_oak():
    """Unit coast live oak (as wide as tall): spike trunk (3) + one broad lumpy cushion dome, low on the trunk,
    darker underneath (16) = 19. The commonest Stanford tree, so it stays cheap."""
    m = Mesh()
    _spike_trunk(m, 0.05, 0.45, OAK_BARK * 0.8)
    _dome(m, 0.0, 0.0, 0.42, 0.50, 0.55, 4, [CLO, CLO2, CLO * 1.05], CLO * 0.74, CLO2 * 1.06, under=0.34, phase=0.3,
          lumps=0.12, seed=1.1)
    return m


def oak_lean():
    """Unit coast live oak for dense woods (the hills, the Arboretum interior): spike trunk (3) + a lumpy
    4-gon crown with a domed top (8) = 11. Same size and colour as coast_live_oak."""
    m = Mesh()
    _spike_trunk(m, 0.05, 0.42, OAK_BARK * 0.8)
    _crown(m, 0.50, 0.50, 0.97, 0.25, 4, [CLO, CLO2 * 1.03], CLO * 0.74, phase=0.4, lumps=0.1, seed=0.7)
    return m


def euc_lean():
    """Unit eucalyptus for woods and far-off groves: pale spike trunk (3) + one loose crown high up (8) = 11."""
    m = Mesh()
    _spike_trunk(m, 0.02, 0.7, EUC_BARK)
    _crown(m, 0.74, 0.25, 1.0, 0.50, 4, [EUC, EUC2], EUC * 0.72, phase=0.3, lumps=0.16, top_off=(0.03, -0.03), seed=0.6)
    return m


def round_lean():
    """Unit rounded deciduous tree for far-off streets (shade_lean's colours): spike trunk (3) + a lumpy 4-gon
    crown with a domed top (8) = 11."""
    m = Mesh()
    _spike_trunk(m, 0.03, 0.55, BARK)
    _crown(m, 0.58, 0.40, 0.98, 0.28, 4, [SHADE, SHADE2], SHADE * 0.84, phase=0.3, lumps=0.1, seed=0.9)
    return m


def valley_oak():
    """Unit valley oak (wider than tall): a grey trunk (3) under a broad, open, lighter crown: a 4-sided dome
    (16) and a lower offset side lobe (6) = 25."""
    m = Mesh()
    _spike_trunk(m, 0.045, 0.55, OAK_BARK)
    _dome(m, 0.04, 0.02, 0.50, 0.46, 0.46, 4, [VOAK, VOAK2, VOAK * 1.04], VOAK * 0.76, VOAK2 * 1.06, under=0.3,
          phase=0.2, lumps=0.14, seed=2.3)
    side = Mesh()
    _crown(side, 0.44, 0.26, 0.70, 0.30, 3, [VOAK2, VOAK * 1.06], VOAK * 0.74, phase=0.5, lumps=0.1, seed=1.4)
    m.extend(side.transformed(tx=-0.25, tz=0.14))
    return m


def _palm_head(m, cy, n, L, w, col, lift_up, drop_lo, phase=0.0):
    """n arching fronds round a crown at cy in two tiers (2 tris each, creased blades)."""
    for k in range(n):
        upper = k % 2 == 0
        a = phase + 2 * math.pi * k / n + (0.0 if upper else 0.25)
        dx, dz = math.cos(a), math.sin(a)
        px, pz = -dz, dx
        LL = L * (0.92 if upper else 1.0)
        lift, drop = lift_up if upper else drop_lo
        c = col * (1.08 if upper else 0.86)
        base = (0, cy + 0.02, 0)
        mid_l = (dx * LL * 0.48 + px * w, cy + lift, dz * LL * 0.48 + pz * w)
        mid_r = (dx * LL * 0.48 - px * w, cy + lift, dz * LL * 0.48 - pz * w)
        tip = (dx * LL, cy + drop, dz * LL)
        m.tri(base, mid_r, mid_l, c, out=(0, 1, 0), two_sided=True)
        m.tri(mid_l, mid_r, tip, c * 0.92, out=(0, 1, 0), two_sided=True)


def canary_palm():
    """Unit Canary Island date palm (Palm Drive; crown ~0.8 of the height across): a thick trunk (6), the
    pineapple knob of frond stubs under the crown (3) and 8 long, wide, arching fronds (16) = 25."""
    m = Mesh()
    _trunk(m, 0.034, 0.80, CIDP_TRUNK)
    cy = 0.80
    ring = [(0.06 * math.cos(a), cy - 0.01, 0.06 * math.sin(a)) for a in (0.4 + k * 2 * math.pi / 3 for k in range(3))]
    for k in range(3):
        a, b = ring[k], ring[(k + 1) % 3]
        m.tri(a, b, (0, cy - 0.09, 0), CIDP_KNOB, out=((a[0] + b[0]) / 2, -0.3, (a[2] + b[2]) / 2), two_sided=True)
    _palm_head(m, cy, 8, 0.42, 0.10, CIDP_FROND, (0.15, 0.04), (0.07, -0.13))
    return m


def fan_palm():
    """Unit Mexican fan palm (a tall slim pole, the head ~0.18 of the height across): a slim trunk (6), the
    brown dead-frond skirt (3) and 6 short stiff fans (12) = 21."""
    m = Mesh()
    _trunk(m, 0.013, 0.90, WASH_TRUNK)
    cy = 0.91
    ring = [(0.030 * math.cos(a), cy - 0.005, 0.030 * math.sin(a)) for a in (0.2 + k * 2 * math.pi / 3 for k in range(3))]
    for k in range(3):
        a, b = ring[k], ring[(k + 1) % 3]
        m.tri(a, b, (0, cy - 0.07, 0), WASH_SKIRT, out=((a[0] + b[0]) / 2, -0.3, (a[2] + b[2]) / 2), two_sided=True)
    _palm_head(m, cy, 6, 0.10, 0.035, WASH_FROND, (0.07, 0.06), (0.03, -0.02), phase=0.3)
    return m


def palm_far():
    """Far stand-in for one palm (zone_far): spike trunk (3) + a 4-gon crown mass with apex and drooping point
    (8) = 11. A palm reads by its pole and head, so palms never merge into round canopy blobs."""
    m = Mesh()
    _spike_trunk(m, 0.03, 0.86, CIDP_TRUNK)
    _bicone(m, 0.86, 0.30, 0.98, 0.74, 4, [CIDP_FROND * 1.05, CIDP_FROND * 0.95], CIDP_FROND * 0.7, phase=0.4)
    return m


def eucalyptus():
    """Unit eucalyptus (blue gum, ironbark; crown ~0.5 of the height across): a pale trunk (6) and a fork (3) into
    two loose, flat-bottomed lumpy crowns at different heights (10 + 8) = 27."""
    m = Mesh()
    _trunk(m, 0.018, 0.62, EUC_BARK)
    _limb(m, (0.0, 0.40, 0.0), (0.12, 0.62, 0.05), 0.010, EUC_BARK * 0.92)
    _crown(m, 0.82, 0.26, 1.0, 0.68, 5, [EUC, EUC2], EUC * 0.72, phase=0.3, lumps=0.16, top_off=(0.03, -0.03), seed=0.6)
    lo = Mesh()
    _crown(lo, 0.62, 0.20, 0.76, 0.50, 4, [EUC2, EUC * 1.04], EUC * 0.7, phase=0.7, lumps=0.15, seed=2.0)
    m.extend(lo.transformed(tx=0.13, tz=0.06))
    return m


def redwood():
    """Unit coast redwood (crown ~0.45 of the height across): a red-brown spike trunk (3) + three stacked dark
    cones, 6-, 5- and 4-sided, skirts starting at a fifth of the height (6 + 5 + 4) = 18."""
    m = Mesh()
    _spike_trunk(m, 0.022, 0.4, REDWOOD_BARK)
    _bicone(m, 0.18, 0.23, 0.62, None, 6, [REDWOOD, REDWOOD * 1.08], None, wobble=0.06)
    _bicone(m, 0.44, 0.16, 0.83, None, 5, [REDWOOD * 1.05, REDWOOD * 0.95], None, phase=0.3, wobble=0.05)
    _bicone(m, 0.68, 0.10, 1.0, None, 4, REDWOOD * 1.08, None, phase=0.7)
    return m


def olive():
    """Unit olive (wider than tall, silvery): a short dark trunk (3) + one lumpy grey-green dome (16) = 19."""
    m = Mesh()
    _spike_trunk(m, 0.05, 0.40, OAK_BARK * 0.9)
    _dome(m, 0.0, 0.0, 0.46, 0.52, 0.50, 4, [OLIVE, OLIVE2, OLIVE * 1.04], OLIVE * 0.74, OLIVE2 * 1.05, under=0.4,
          phase=0.1, lumps=0.16, seed=0.4)
    return m


def pine():
    """Unit Monterey / Aleppo pine: a bare trunk (6) to an irregular dark crown in two lumps, one high and one
    lower to the side (10 + 8) = 24."""
    m = Mesh()
    _trunk(m, 0.022, 0.70, PINE_TRUNK)
    _crown(m, 0.80, 0.32, 0.98, 0.66, 5, [PINE, PINE2], PINE * 0.72, phase=0.2, lumps=0.18, top_off=(0.04, 0.02), seed=1.6)
    lo = Mesh()
    _crown(lo, 0.62, 0.22, 0.76, 0.52, 4, [PINE2, PINE * 1.05], PINE * 0.7, phase=0.6, lumps=0.15, seed=0.3)
    m.extend(lo.transformed(tx=-0.15, tz=0.10))
    return m


def stone_pine():
    """Unit Italian stone pine (an umbrella ~1.1 of the height across): a bare trunk (3) + a wide flat-topped
    5-gon crown high up (10) = 13."""
    m = Mesh()
    _spike_trunk(m, 0.03, 0.80, PINE_TRUNK)
    _crown(m, 0.80, 0.55, 1.0, 0.66, 5, [STONE_PINE, STONE_PINE * 1.1], STONE_PINE * 0.7, phase=0.3, lumps=0.08,
           seed=1.2)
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
    "shade_maple": (SHADE + SHADE2) / 2 * 0.95,
    "shade_oak": (SHADE_OAK + SHADE_OAK2) / 2 * 0.95,
    "shade_lean": (SHADE + SHADE2) / 2 * 0.95,
    "tall_spruce": TALL_SPRUCE,
    "arborvitae": ARBORVITAE,
    "coast_live_oak": (CLO + CLO2) / 2 * 0.95,
    "oak_lean": (CLO + CLO2) / 2 * 0.95,
    "valley_oak": (VOAK + VOAK2) / 2 * 0.95,
    "canary_palm": CIDP_FROND * 0.85 + CIDP_TRUNK * 0.15,
    "fan_palm": WASH_FROND * 0.7 + WASH_TRUNK * 0.3,
    "palm_far": CIDP_FROND * 0.85 + CIDP_TRUNK * 0.15,
    "eucalyptus": (EUC + EUC2) / 2 * 0.95,
    "redwood": REDWOOD,
    "olive": (OLIVE + OLIVE2) / 2 * 0.95,
    "euc_lean": (EUC + EUC2) / 2 * 0.95,
    "round_lean": (SHADE + SHADE2) / 2 * 0.95,
    "pine": (PINE + PINE2) / 2 * 0.95,
    "stone_pine": STONE_PINE,
}
# recommended width_scale for instance() per kind
WIDTH_SCALE = {"broadleaf": 1.0, "conifer": 1.0, "palm": 1.0, "oak": 1.6, "maple": 1.0, "live_oak": 1.75,
               "slash_pine": 1.0, "sabal": 1.0, "spruce": 0.9, "midwest_oak": 1.25,
               "shade_maple": 1.0, "shade_oak": 1.15, "shade_lean": 1.0, "tall_spruce": 0.8, "arborvitae": 0.32,
               "coast_live_oak": 1.0, "oak_lean": 1.0, "valley_oak": 1.0, "canary_palm": 1.0, "fan_palm": 1.0,
               "palm_far": 1.0, "eucalyptus": 1.0, "redwood": 1.0, "olive": 1.0, "pine": 1.0, "stone_pine": 1.0, "euc_lean": 1.0,
               "round_lean": 1.0}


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
          "live_oak": live_oak, "slash_pine": slash_pine, "sabal": sabal, "spruce": spruce, "midwest_oak": midwest_oak,
          "shade_maple": shade_maple, "shade_oak": shade_oak, "shade_lean": shade_lean, "tall_spruce": tall_spruce,
          "arborvitae": arborvitae, "coast_live_oak": coast_live_oak, "oak_lean": oak_lean, "valley_oak": valley_oak,
          "canary_palm": canary_palm, "fan_palm": fan_palm, "palm_far": palm_far, "eucalyptus": eucalyptus,
          "redwood": redwood, "olive": olive, "pine": pine, "stone_pine": stone_pine, "euc_lean": euc_lean,
          "round_lean": round_lean}
# per-variant colour tints (rgb multipliers) for kinds whose instances should differ in colour; the
# older kinds stay untinted so existing zones (Stanford near content) are unchanged
TINTS = {k: [(1.0, 1.0, 1.0), (0.92, 0.95, 0.9), (1.05, 1.06, 0.98), (0.97, 0.92, 0.86), (1.03, 1.0, 1.06),
             (0.9, 0.93, 0.95)] for k in ("shade_maple", "shade_oak", "shade_lean", "tall_spruce", "arborvitae")}


def templates(kind):
    if kind not in _TEMPLATES:
        base = _KINDS[kind]()
        out = []
        for k in range(N_YAW):
            t = base.transformed(yaw_deg=360.0 * k / N_YAW)
            if kind in TINTS:
                t._C = [c * np.asarray(TINTS[kind][k % len(TINTS[kind])]) for c in t._C]
            out.append(t.bake())
        _TEMPLATES[kind] = out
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
