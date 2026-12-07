"""Night-only overlays for zone geometry. All colours are authored without sun shading."""
import hashlib
import math
import struct

import numpy as np

from zone_common import Mesh, hexrgb, pack_abgr, tri_normals

WINDOW_GLOW = hexrgb("#FFE1A1")
LAMP_GLOW = hexrgb("#FFF0BC")
# docs/ART.md 3.2: warm windows #FFC774. A deterministic mix: mostly tungsten, some soft warm white,
# a few cool white (LED / office) and TV blue panes. Thresholds out of 256.
WINDOW_MIX = ((150, hexrgb("#FFC774")), (200, hexrgb("#FFDDA8")), (228, hexrgb("#E6EEF6")), (256, hexrgb("#8FB0F0")))
# Lit share and how late the panes stay on (rank: 0 = last to go dark). Dorms and homes are busier at night
# than academic buildings and offices.
PROFILES = {"default": (0.40, 0.0, 1.0), "dorm": (0.55, 0.0, 0.6), "academic": (0.30, 0.3, 0.7),
            "house": (0.40, 0.0, 0.8)}

LAMP_RANK = -1.0


def _pane_hash(centre):
    key = struct.pack("<3i", *(round(float(v) * 100) for v in centre))
    return hashlib.blake2s(key, digest_size=4).digest()


def window_is_lit(centre, share=0.40):
    """`share` of the panes on average (40% by default), keyed by their zone-space centres."""
    return _pane_hash(centre)[0] < round(share * 256)


def window_colour(centre):
    h = _pane_hash(centre)[1]
    return next(c for t, c in WINDOW_MIX if h < t)


def window_rank(centre, profile="default"):
    """0..1: a pane with a lower rank stays lit later into the night (the runtime trims the tail)."""
    _, bias, scale = PROFILES.get(profile, PROFILES["default"])
    return bias + scale * _pane_hash(centre)[2] / 255.0


def night_mesh(profile="default"):
    """An overlay mesh that remembers its building profile and a rank per triangle."""
    m = Mesh()
    m.night_profile = profile
    m.ranks = []
    return m


def window_overlays(light, quads, colours, glass, spacing, pane_width):
    for q, c in zip(quads, colours):
        if c[2] is not glass:
            continue
        _glow_panes(light, q, spacing, pane_width)


def _glow_panes(light, q, spacing=None, pane_width=None):
    a, b, _, d = np.asarray(q)
    edge = b - a
    length = math.hypot(edge[0], edge[2])
    if length <= .12:
        return
    # Ribbons use the same pitch as individual bays, with unlit glass in between.
    count = max(1, round(length / spacing)) if spacing and length > pane_width + .05 else 1
    width = min(length / count - .10, (pane_width or length) - .06) / length
    normal = np.array([edge[2], 0, -edge[0]]) / length
    lift = .12 * normal + .04 * (d - a)
    height = .92 * (d - a)
    profile = getattr(light, "night_profile", "default")
    share = PROFILES.get(profile, PROFILES["default"])[0]
    for i in range(count):
        centre = a + (i + .5) / count * edge
        key = centre + .5 * (d - a)
        if not window_is_lit(key, share):
            continue
        left = centre - edge * (.5 * width) + lift
        right = centre + edge * (.5 * width) + lift
        n0 = len(light)
        light.quad(left, right, right + height, left + height, window_colour(key), out=normal)
        if hasattr(light, "ranks"):
            light.ranks += [window_rank(key, profile)] * (len(light) - n0)


def house_windows(mesh):
    light = night_mesh("house")
    for pane in mesh.window_quads:
        _glow_panes(light, pane)
    return unlit(light)


def unlit(mesh):
    """-> (P, C) or, for a night_mesh(), (P, C, ranks)."""
    P, C, _ = mesh.arrays()
    if hasattr(mesh, "ranks"):
        return P, pack_abgr(C), np.asarray(mesh.ranks, np.float32).reshape(len(P))
    return P, pack_abgr(C)


def sort_windows(items):
    """[(P, C) or (P, C, ranks)] -> (P, C) ordered by rank in whole panes (two consecutive triangles
    each, PNCK kind 9), so that any prefix of a cell (the runtime's window_share) keeps the panes that
    stay lit longest and never half of one."""
    P = np.concatenate([it[0] for it in items])
    C = np.concatenate([it[1] for it in items])
    R = np.concatenate([it[2] if len(it) > 2 else np.full(len(it[0]), .5, np.float32) for it in items])
    if len(P) % 2:
        raise ValueError("window overlays must be whole panes (triangle pairs)")
    order = np.argsort(R[0::2], kind="stable")
    tri = (2 * order[:, None] + np.arange(2)[None, :]).ravel()
    return P[tri], C[tri]


# ---------------------------------------------------------------- lights.bin (docs/FORMATS.md)
KINDS = {"street": 0, "lantern": 1, "coach": 2, "porch": 3, "flood": 4, "pool": 5}


def light_point(kind, x, y, z, ground, radius=0.0):
    return (float(x), float(y), float(z), float(ground), KINDS[kind], int(min(255, max(0, round(radius * 10)))))


def write_lights(path, lights, glow_azimuth=-1.0, glow_strength=0.35):
    """Night light points sorted by x: 'PNLT' u16 version 1, u16 0, u32 count, f32 glow azimuth (< 0 = all
    round), f32 glow strength 0..1, then 20-byte records f32 x, y, z, ground, u8 kind, u8 radius (dm), u16 0."""
    lights = sorted(lights, key=lambda l: l[0])
    az = -1.0 if glow_azimuth is None or glow_azimuth < 0 else float(glow_azimuth) % 360.0
    out = bytearray(struct.pack("<4sHHIff", b"PNLT", 1, 0, len(lights), az, float(min(1, max(0, glow_strength)))))
    for x, y, z, g, kind, r in lights:
        out += struct.pack("<ffffBBH", x, y, z, g, kind, r, 0)
    with open(path, "wb") as f:
        f.write(out)
    return len(lights)


def flood_points(P):
    """Floodlit surfaces (overlay triangles) -> one 'flood' light at the foot of each wash: the lowest
    vertex of each triangle, merged within 4 m, pushed 1.5 m out along the face."""
    if not len(P):
        return []
    N = tri_normals(P)
    pts = {}
    for tri_, n in zip(P, N):
        lo = tri_[np.argmin(tri_[:, 1])]
        h = math.hypot(n[0], n[2]) or 1.0
        x, z = lo[0] + 1.5 * n[0] / h, lo[2] + 1.5 * n[2] / h
        key = (round(x / 4), round(z / 4))
        pts.setdefault(key, []).append((x, lo[1], z))
    out = []
    for v in pts.values():
        a = np.mean(np.asarray(v), axis=0)
        out.append(light_point("flood", a[0], a[1] + 0.6, a[2], a[1], 7.0))
    return out


def lamp_overlay(triangles):
    normal = tri_normals(triangles)
    positions = triangles + .035 * normal[:, None, :]
    return positions, np.full((len(positions), 3), pack_abgr(LAMP_GLOW), dtype=np.uint32)
