"""Stanford texture materials: which world-set tile (tools/textures/world/materials.yaml) a Stanford surface gets.

Two users:
- the dataset importer (tools/stanford_ocm.py, S2): `ocm_material(gltf_material_name, srgb)` maps a Stanford Open
  Campus Map glTF material to one of our tiles (the stanford_ocm set cut from the dataset's own textures,
  tools/textures/make_ocm_tiles.py, or an older generic tile), or None for vertex colour only (glass, metal, wood,
  trim: small or dark parts a 64-texel repeat would not help);
- the hand models (tools/models/quad.py, memchu.py, hoover.py via build_zone.campus_tex): HERO gives each
  landmark's wall / roof / plinth tiles, switched on by the zone's `hero_materials` config.

UVs are not taken from the glTF: Mesh.bake_tex() lays planar world UVs at each tile's `tile_m`, so a tile repeats at
the dataset's own stone / tile size (make_ocm_tiles measured it from the GLB's UV density).
"""
import re

import numpy as np

# (pattern on the lower-case glTF material name, our material, or a callable(name, srgb) -> material)
# First match wins. None = vertex colour only.
_NO_TEX = r"glass|glazing|glaz|window|sash|transom|mullion|frame|door|metal|bronze|brass|steel|iron|ironwork|grille|vent|" \
          r"lamp|light|opal|globe|pendant|trellis|rail|bench|wood|timber|oak|board|beam|ceiling|soffit|eave|shadow|" \
          r"depth|slot|recess|bell|lettering|sign|art|sculpture|fountain|duct|louver|flashing|membrane|solar|" \
          r"mortar|joint|step|tread|mesh|blind|cool_|doorglass"


def _clay(name, srgb):
    if "quad" in name:
        return "ocm_barrel_clay"
    if "church" in name:
        return "ocm_church_tile"
    return "ocm_clay_field"


def _brick(name, srgb):
    """Buff / tan brick -> the Green Library buff brick tile, red-brown brick -> brick_red."""
    if srgb is not None:
        r, g, b = (float(c) for c in srgb)
        if r - b > 0.22 and r > 1.25 * g:
            return "brick_red"
    return "ocm_buff_brick"


RULES = [
    (r"walk_tile|walk_border", "ocm_walk_tiles"),
    (r"rock_?fac|rockfaced|rock_field|rock_face|rusticat", "ocm_rockface"),
    (r"rubble", "ocm_rubble"),
    (r"church_(tile|clay)", "ocm_church_tile"),
    (r"clay|terracotta|tile_field|red_tile|roof_tile|_tile$|tile_roof|fishscale|pantile", _clay),
    (r"hoover_(wall|inset_wall|portal|reveal|arch_inset)", "ocm_buff_brick"),
    (r"hoover_(trim|rooftop_stone|plinth)|limestone", "limestone_ashlar"),
    (r"brick", _brick),
    (r"church_(stone|dressed|warm_dress|plinth)", "ocm_church_stone"),
    (r"slate", "slate_roof"),
    (r"shingle|shake", "shingle_arch"),
    (r"copper|patina", "copper_roof"),
    (r"sandstone|dressed|ashlar|voussoir|moulding|molding|stone|masonry|quoin|cornice|parapet|plinth", "ocm_quad_sandstone"),
    (r"stucco|plaster|render|dash", "stucco"),
    (r"precast", "precast_panel"),
    (r"concrete", "concrete"),
    (r"siding|_lap\b|lap_", "siding_lap"),
    (_NO_TEX, None),
]
_COMPILED = [(re.compile(p), m) for p, m in RULES]


def ocm_material(name, srgb=None):
    """glTF material name (+ its baked sRGB colour, 0..1) -> (our material name or None, tile_m or None)."""
    from zone_common import materials
    n = (name or "").lower()
    for pat, mat in _COMPILED:
        if pat.search(n):
            if callable(mat):
                mat = mat(n, srgb)
            if mat is None:
                return None, None
            return mat, float(materials()[mat]["tile_m"])
    return None, None


# Hand-model landmarks: (wall, roof, plinth) tiles; build_zone.campus_tex(hero=...) uses them when the zone config
# lists the hero in `hero_materials` (tools/regions.yaml, Stanford). Plinth None = same as the wall.
HERO = {
    "quad": ("ocm_quad_sandstone", "ocm_barrel_clay", "ocm_rockface"),        # Main Quad ranges and arcades
    "memchu": ("ocm_church_stone", "ocm_church_tile", None),                  # Memorial Church
    "hoover": ("ocm_buff_brick", "ocm_clay_field", "limestone_ashlar"),       # Hoover Tower and its base wings
}


def hero_tiles(hero, enabled):
    """-> (wall, roof, plinth) material names; the generic campus tiles unless `hero` is in `enabled`."""
    if hero in (enabled or ()) and hero in HERO:
        return HERO[hero]
    return ("sandstone_ashlar", "clay_tile_roof", None)


def mosaic_facade(m, x0, x1, y0, y1, z, peak, normal_z=-1.0):
    """Memorial Church facade mosaic as two textured elements in the facade plane z: the loggia band over the
    rectangle [x0, x1] x [y0, y1] (ocm_memchu_loggia) and the gable mosaic over the triangle from y1 to `peak`
    (ocm_memchu_gable). Per-quad tiles: each element's uv spans its own bounding box, so the art lands on the
    rectangle and on the gable triangle. Vertex colour = the tile mean, so the baked vertex colour is plain light
    and an untextured far view shows the mosaic's average gold."""
    from zone_common import materials
    out = (0, 0, normal_z)
    xm = (x0 + x1) / 2
    with m.material("ocm_memchu_loggia"):
        m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), np.asarray(materials()["ocm_memchu_loggia"]["mean_rgb"]), out=out)
    with m.material("ocm_memchu_gable"):
        m.tri((x0, y1, z), (x1, y1, z), (xm, peak, z), np.asarray(materials()["ocm_memchu_gable"]["mean_rgb"]), out=out)
    return m
