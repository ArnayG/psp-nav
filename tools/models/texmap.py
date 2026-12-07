"""Assign texture materials (tools/textures, PNCK v2) to a finished model mesh by base colour.

The house builders colour every surface from a handful of per-house colours (brick, siding, roof,
glass, shutters, garage door...). Instead of threading a material through every quad call, the
builder lists which of its colours is which material, and assign() tags the triangles whose vertex
base colours are exactly (within a small tolerance) one of those colours or a known variant of it
(glass gradient corners, barrel-tile stripe shades). Untagged triangles stay plain vertex colour.
"""
import numpy as np


def variants(col, scales=(1.0,)):
    """Colour times each scale (clipped): shade variants a builder derives from one colour."""
    col = np.asarray(col, np.float64)
    return [np.minimum(col * s, 1.0) for s in scales]


SHADES = tuple(np.round(np.arange(0.78, 1.111, 0.01), 2))      # the builders' shade factors (0.8 .. 1.1)


def assign(mesh, table, tol=0.006):
    """table: [(colour or [colours], material name or "" (claim, stay plain)[, scales])], earlier
    entries win. Each colour also matches colour * scale for the entry's scales (default SHADES, the
    builders' shade variants; pass (1.0,) for an exact match). Tags triangles whose three vertex base
    colours all match one entry. -> number of triangles tagged."""
    from zone_common import material_id
    P, C, _ = mesh.arrays()
    if not len(P):
        return 0
    M, _ = mesh.mats()
    done = M > 0
    n = 0
    for ent in table:
        cols, name = ent[0], ent[1]
        scales = ent[2] if len(ent) > 2 else SHADES
        if cols is None or name is None:
            continue
        cols = [np.asarray(c, np.float64) for c in (cols if isinstance(cols, (list, tuple)) else [cols]) if c is not None]
        cols = [np.minimum(c * k, 1.0) for c in cols if c.shape == (3,) for k in scales]
        if not cols:
            continue
        ref = np.stack(cols)                                       # (k, 3)
        d = np.abs(C[:, :, None, :] - ref[None, None]).max(axis=-1)  # (n, 3, k)
        hit = (d <= tol).any(axis=-1).all(axis=-1) & ~done
        if hit.any():
            M[hit] = material_id(name) if name else 0
            done |= hit
            n += int(hit.sum())
    return n


def brick_material(brick):
    """Red-brown bricks use brick_red, light tan / buff ones brick_buff."""
    b = np.asarray(brick, np.float64)
    return "brick_buff" if (b.mean() > 0.55 and b[0] - b[2] < 0.22) else "brick_red"
