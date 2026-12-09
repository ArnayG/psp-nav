"""Stanford Open Campus Map tiles (tools/textures/stanford_ocm, make_ocm_tiles.py) and their mapping
(tools/stanford_ocm_materials.py): ids are registered, every mapped tile is in the world set, the dataset
material names land on the right tiles, and the MemChu mosaic spans its facade elements."""
from pathlib import Path
import sys

import numpy as np
import pytest
import yaml
from PIL import Image

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "textures"))
import make_ocm_tiles  # noqa: E402
import make_tiles  # noqa: E402
import stanford_ocm_materials as SOM  # noqa: E402
from zone_common import Mesh, materials  # noqa: E402

SET = TOOLS / "textures" / "stanford_ocm"


def test_ids_registered_and_free_of_other_sets():
    for name, id_ in make_ocm_tiles.IDS.items():
        assert make_tiles.IDS[name] == id_
        assert 46 <= id_ <= 64
    others = {v: k for k, v in make_tiles.IDS.items() if not k.startswith("ocm_")}
    assert not set(make_ocm_tiles.IDS.values()) & set(others)


def test_set_matches_specs():
    doc = yaml.safe_load((SET / "materials.yaml").read_text())
    have = {m["name"]: m for m in doc["materials"]}
    assert set(have) == set(make_ocm_tiles.SPECS)
    for name, (id_, glb, mat, size, pal, per_quad, _, _) in make_ocm_tiles.SPECS.items():
        m = have[name]
        assert m["id"] == id_ and m["palette"] == pal and m["per_quad"] == per_quad
        assert glb in m["source"] and mat in m["source"]               # credit: where it was cut from
        assert m["tint"] == (not per_quad)


def test_world_set_carries_the_tiles():
    mats = materials()
    for name, id_ in make_ocm_tiles.IDS.items():
        assert mats[name]["id"] == id_


@pytest.mark.parametrize("name,want", [
    ("quad_rough_sandstone", "ocm_quad_sandstone"), ("quad_oval_coursed_sandstone", "ocm_quad_sandstone"),
    ("quad_oval_rockfaced_sandstone", "ocm_rockface"), ("encina_rock_face", "ocm_rockface"),
    ("quad_barrel_clay", "ocm_clay_field"), ("red_clay_tile", "ocm_clay_field"), ("wp_red_clay_field", "ocm_clay_field"),
    ("hoover_clay_hip", "ocm_clay_field"), ("sol_church_tile", "ocm_church_tile"), ("sol_church_clay_edge", "ocm_church_tile"),
    ("sol_church_dressed", "ocm_church_stone"), ("hoover_wall", "ocm_buff_brick"), ("hoover_trim", "limestone_ashlar"),
    ("bing_sol_brick", "ocm_buff_brick"), ("bing_sol_rubble", "ocm_rubble"), ("quad_walk_tiles", "ocm_walk_tiles"),
    ("Dressed sandstone | recessed mason joints", "ocm_quad_sandstone"),
    ("quad_recess_glass", None), ("hoover_bronze", None), ("quad_arcade_gallery_timber", None), ("sol_church_art", None),
    ("quad_arcade_mortar", None), ("", None),
])
def test_dataset_names(name, want):
    mat, tile_m = SOM.ocm_material(name, (0.62, 0.5, 0.33))
    assert mat == want
    if mat:
        assert tile_m == materials()[mat]["tile_m"]


def test_brick_colour_picks_red_or_buff():
    assert SOM.ocm_material("x_brick", (0.62, 0.3, 0.24))[0] == "brick_red"
    assert SOM.ocm_material("x_brick", (0.75, 0.66, 0.5))[0] == "ocm_buff_brick"


def test_every_mapped_tile_exists():
    mats = materials()
    for _, m in SOM.RULES:
        if isinstance(m, str):
            assert m in mats
    for tiles in SOM.HERO.values():
        assert all(t is None or t in mats for t in tiles)


def test_hero_tiles_opt_in():
    assert SOM.hero_tiles("quad", ()) == ("sandstone_ashlar", "clay_tile_roof", None)
    assert SOM.hero_tiles("quad", ("quad",))[0] == "ocm_quad_sandstone"
    assert SOM.hero_tiles("nope", ("nope",))[0] == "sandstone_ashlar"


def test_mosaic_facade_spans_each_element():
    m = Mesh()
    SOM.mosaic_facade(m, -8.0, 8.0, 8.0, 15.6, -30.0, 22.8)
    P, C, UV, M = m.bake_tex()
    gable, loggia = materials()["ocm_memchu_gable"]["id"], materials()["ocm_memchu_loggia"]["id"]
    assert sorted(M.tolist()) == sorted([loggia, loggia, gable])
    for mid in (gable, loggia):
        uv = UV[M == mid].reshape(-1, 2)
        assert np.allclose(uv.min(axis=0), 0) and np.allclose(uv.max(axis=0), 1)
    tri = UV[M == gable][0]
    apex = int(np.argmax(P[M == gable][0][:, 1]))
    assert np.isclose(tri[apex, 1], 0) and np.isclose(tri[apex, 0], 0.5)      # v = 0 (the art's top row) at the apex
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    assert (n[:, 2] < 0).all()                                               # faces -z like the facade


@pytest.mark.skipif(not (make_ocm_tiles.BUILDINGS / "r35820-main-quad.glb").is_file(), reason="dataset GLBs not cached")
def test_generator_reproducible(tmp_path):
    make_ocm_tiles.build(tmp_path)
    for name in make_ocm_tiles.SPECS:
        a = np.asarray(Image.open(tmp_path / "stanford_ocm" / f"{name}.png").convert("RGB"))
        b = np.asarray(Image.open(SET / f"{name}.png").convert("RGB"))
        assert (a == b).all(), name


def _bz():
    import build_zone
    return build_zone


def test_campus_tex_hero_tiles(monkeypatch):
    """campus_tex(hero=...) swaps in the hero's OCM tiles only when the zone opts in (`hero_materials`)."""
    bz = _bz()
    from models import quad
    wall, roof = quad.STONE, quad.ROOF
    for enabled, want_wall, want_roof in (((), "sandstone_ashlar", "clay_tile_roof"),
                                          (("quad",), "ocm_quad_sandstone", "ocm_clay_field")):
        monkeypatch.setattr(bz, "TEXTURED", True)
        monkeypatch.setattr(bz, "HERO_TEX", enabled)
        m = Mesh()
        m.quad((0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0), wall, out=(0, 0, -1))
        m.quad((0, 4, 0), (4, 4, 0), (4, 5, 2), (0, 5, 2), roof, out=(0, 1, -1))
        bz.campus_tex(m, wall, roof, hero="quad")
        M, _ = m.mats()
        ids = materials()
        assert M[:2].tolist() == [ids[want_wall]["id"]] * 2 and M[2:].tolist() == [ids[want_roof]["id"]] * 2


def test_split_tex_remap_and_wide_fallback(monkeypatch):
    """`material_remap` swaps tiles zone-wide; a triangle wider than the int16 UV range stays plain."""
    bz = _bz()
    ids = materials()
    monkeypatch.setattr(bz, "MAT_REMAP", {ids["sandstone_ashlar"]["id"]: ids["ocm_quad_sandstone"]["id"]})
    monkeypatch.setattr(bz, "UV_WIDE", {})
    m = Mesh()
    with m.material("sandstone_ashlar"):
        m.tri((0, 0, 0), (3, 0, 0), (0, 3, 0), np.array([0.8, 0.7, 0.5]), out=(0, 0, -1))
        m.tri((0, 0, 5), (900, 0, 5), (0, 3, 5), np.array([0.8, 0.7, 0.5]), out=(0, 0, -1))   # 900 m: > 120 repeats
    P, C, tex = bz.split_tex(m)
    assert len(P) == 1 and tex is not None and len(tex[0]) == 1
    assert tex[3].tolist() == [ids["ocm_quad_sandstone"]["id"]]
    assert bz.UV_WIDE == {ids["ocm_quad_sandstone"]["id"]: 1}
