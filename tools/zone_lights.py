"""Night-only overlays for zone geometry. All colours are authored without sun shading."""
import hashlib
from collections import defaultdict
import math
import struct

import numpy as np

from zone_common import Mesh, hexrgb, orient, pack_abgr, tri_normals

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
    _glow_panes(light, [q for q, c in zip(quads, colours) if c[2] is glass], spacing, pane_width)


def _glow_panes(light, panes, spacing=None, pane_width=None):
    if not len(panes):
        return
    panes = np.asarray(panes, dtype=float)
    a, b, _, d = panes.transpose(1, 0, 2)
    edge, side = b - a, d - a
    # Match the scalar path's length and rounding at pane-count and hash boundaries.
    lengths = np.fromiter((math.hypot(x, z) for x, _, z in edge), float, count=len(edge))
    valid = lengths > .12
    a, edge, side, lengths = a[valid], edge[valid], side[valid], lengths[valid]
    counts = np.ones(len(a), dtype=np.intp)
    if spacing:
        ribbons = lengths > pane_width + .05
        counts[ribbons] = np.maximum(1, np.rint(lengths[ribbons] / spacing)).astype(np.intp)
    owners = np.repeat(np.arange(len(a)), counts)
    offsets = np.repeat(np.cumsum(counts) - counts, counts)
    fractions = (np.arange(len(owners)) - offsets + .5) / counts[owners]
    centres = a[owners] + fractions[:, None] * edge[owners]
    keys = centres + .5 * side[owners]
    share, bias, scale = PROFILES.get(getattr(light, "night_profile", "default"), PROFILES["default"])
    cutoff = round(share * 256)
    hashes = [_pane_hash(key) for key in keys]
    lit = [i for i, digest in enumerate(hashes) if digest[0] < cutoff]
    if not lit:
        return
    selected = owners[lit]
    lit_hashes = [hashes[i] for i in lit]
    centres = centres[lit]
    width = np.minimum(lengths / counts - .10, (pane_width or lengths) - .06) / lengths
    normals = np.stack([edge[:, 2], np.zeros(len(edge)), -edge[:, 0]], axis=-1) / lengths[:, None]
    lift = .12 * normals[selected] + .04 * side[selected]
    height = .92 * side[selected]
    half = edge[selected] * (.5 * width[selected, None])
    left, right = centres - half + lift, centres + half + lift
    top_right, top_left = right + height, left + height
    triangles = np.stack([left, right, top_right, left, top_right, top_left], axis=1).reshape(-1, 3, 3)
    orient(triangles, np.repeat(normals[selected], 2, axis=0))
    rgb = np.asarray([colour for _, colour in WINDOW_MIX])
    bins = np.searchsorted([threshold for threshold, _ in WINDOW_MIX], [digest[1] for digest in lit_hashes], side="right")
    light.add_arrays(triangles, np.repeat(rgb[bins], 2, axis=0))
    if hasattr(light, "ranks"):
        ranks = [bias + scale * digest[2] / 255.0 for digest in lit_hashes]
        light.ranks.extend(np.repeat(ranks, 2).tolist())


def house_windows(mesh):
    light = night_mesh("house")
    _glow_panes(light, mesh.window_quads)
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
# PNLT limits checked by nl_parse in src/world3d/nightlights.c.
MAX_LIGHTS = 16384
COORD_LIMITS = (100000, 10000, 100000, 10000)
CAP_AREA_M = 128


def _check_coordinates(coordinates, source):
    if not all(abs(v) < limit and abs(np.float32(v)) < limit for v, limit in zip(coordinates, COORD_LIMITS)):
        raise ValueError(f"{source}: invalid coordinates {coordinates}")


def light_point(kind, x, y, z, ground, radius=0.0):
    point = tuple(map(float, (x, y, z, ground)))
    _check_coordinates(point, f"{kind} night light")
    return (*point, KINDS[kind], int(min(255, max(0, round(radius * 10)))))


def _cap_lights(lights):
    """Give each occupied grid square a share before keeping denser samples."""
    if len(lights) <= MAX_LIGHTS:
        return lights
    areas = defaultdict(list)
    for light in sorted(lights):
        x, _, z = light[:3]
        areas[math.floor(x / CAP_AREA_M), math.floor(z / CAP_AREA_M)].append(light)
    ranked = [(rank, area, light) for area, sampling in areas.items() for rank, light in enumerate(sampling)]
    return [light for _, _, light in sorted(ranked)[:MAX_LIGHTS]]


def write_lights(path, lights, glow_azimuth=-1.0, glow_strength=0.35):
    """Night light points sorted by x: 'PNLT' u16 version 1, u16 0, u32 count, f32 glow azimuth (< 0 = all
    round), f32 glow strength 0..1, then 20-byte records f32 x, y, z, ground, u8 kind, u8 radius (dm), u16 0."""
    lights = list(lights)
    for i, light in enumerate(lights):
        _check_coordinates(light[:4], f"{path}: night light {i}")
        kind, radius = light[4:]
        if kind not in KINDS.values() or not 0 <= radius <= 255:
            raise ValueError(f"{path}: night light {i} has invalid kind/radius {(kind, radius)}")
    lights = sorted(_cap_lights(lights), key=lambda light: light[0])
    if (glow_azimuth is not None and not math.isfinite(glow_azimuth)) or not math.isfinite(glow_strength):
        raise ValueError(f"{path}: non-finite city glow")
    az = -1.0 if glow_azimuth is None or glow_azimuth < 0 else float(glow_azimuth) % 360.0
    # An azimuth just below 360 can round to 360 in the file.
    az32 = np.float32(az)
    out = bytearray(struct.pack("<4sHHIff", b"PNLT", 1, 0, len(lights), az32 if az32 < 360 else 0,
                                float(min(1, max(0, glow_strength)))))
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
