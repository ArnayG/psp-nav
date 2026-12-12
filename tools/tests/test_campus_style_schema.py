"""Review 4 #17: the effective (merged) campus style is validated at load time, naming profile and field."""
import sys
from pathlib import Path

import pytest
import yaml

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import campus_config as C  # noqa: E402


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "STYLE_PROFILES", tmp_path)

    def write(name, text):
        (tmp_path / f"{name}.yaml").write_text(text)
    write("family", "id: family\nkind: campus\ncampus:\n  wall_material: brick_red\n  roof_shape: gabled\n"
                    "  palette: {lawn: '#5E8040'}\n")
    return write


@pytest.mark.parametrize("path", sorted((TOOLS / "style_profiles").glob("*.yaml")), ids=lambda p: p.stem)
def test_shipped_profiles_validate(path):
    style = C.load_style(path.stem)
    assert C.validate_style(style) is style


@pytest.mark.parametrize("path", sorted((TOOLS / "campuses").glob("*.yaml")), ids=lambda p: p.stem)
def test_shipped_campus_overrides_validate(path):
    row = C.campus_row({"id": path.stem}, TOOLS / "campuses")
    C.load_style(row.get("style_profile"))


def test_valid_child_inherits_parent(profiles):
    profiles("site", "parent: family\ncampus:\n  palette: {path: '#9A9184'}\n  wall_mix:\n"
                     "  - {material: concrete, weight: 0.2}\n  - {material: brick_red, colour: '#9B5745', weight: 0.8}\n")
    style = C.load_style("site")
    assert style["palette"] == {"lawn": "#5E8040", "path": "#9A9184"}
    assert style["roof_shape"] == "gabled" and style["window_material"] == "window_casement"


@pytest.mark.parametrize("text, field", [
    ("campus:\n  wall_material: brick_rde\n", "wall_material"),
    ("campus:\n  flat_roof_material: membrane\n", "flat_roof_material"),
    ("campus:\n  roof_shape: mansard\n", "roof_shape"),
    ("campus:\n  wall_colour: '#12345'\n", "wall_colour"),
    ("campus:\n  roof_colour: 7\n", "roof_colour"),
    ("campus:\n  palette: {lawn: notacolour}\n", "palette.lawn"),
    ("campus:\n  palette: '#5E8040'\n", "palette"),
    ("campus:\n  trees: [shade_oak]\n", "trees"),
    ("campus:\n  trees: {shade_okk: 0.5}\n", "trees.shade_okk"),
    ("campus:\n  ground_materials: {lawn: grass_lushh}\n", "ground_materials.lawn"),
    ("campus:\n  wall_aliases: {stone: granite}\n", "wall_aliases.stone"),
    ("campus:\n  wall_mix:\n  - {material: brik, weight: 1}\n", "wall_mix[0].material"),
    ("campus:\n  wall_mix:\n  - {material: brick_red, colour: reddish, weight: 1}\n", "wall_mix[0].colour"),
    ("campus:\n  wall_mix: {material: brick_red}\n", "wall_mix"),
    ("campus:\n  historic_roof_shapes: {gabled: -1}\n", "historic_roof_shapes.gabled"),
    ("campus:\n  historic_roof_shapes: {gambrel: 0.5}\n", "historic_roof_shapes.gambrel"),
    ("campus:\n  roof_angle: 95\n", "roof_angle"),
    ("campus:\n  default_height_m: '14'\n", "default_height_m"),
    ("campus:\n  building_heights_m: {library: 0}\n", "building_heights_m.library"),
    ("campus:\n  tree_density_per_ha: -3\n", "tree_density_per_ha"),
    ("campus:\n  tree_cap: 9.5\n", "tree_cap"),
    ("campus:\n  wall_colur: '#9B5745'\n", "wall_colur"),
    ("campus: [wall_material]\n", "campus"),
    ("parent: [family]\n", "parent"),
])
def test_bad_values_name_profile_and_field(profiles, text, field):
    profiles("site", "parent: family\n" + text if not text.startswith("parent") else text)
    with pytest.raises(ValueError) as error:
        C.load_style("site")
    assert "'site'" in str(error.value) and field in str(error.value)


def test_malformed_yaml_and_missing_profile(profiles):
    profiles("site", "parent: family\ncampus: {wall_material: brick_red\n")
    with pytest.raises(ValueError, match=r"'site'.*malformed YAML"):
        C.load_style("site")
    profiles("site", "- just\n- a list\n")
    with pytest.raises(ValueError, match="'site'.*mapping"):
        C.load_style("site")
    profiles("site", "parent: nowhere\n")
    with pytest.raises(ValueError, match="'nowhere'"):
        C.load_style("site")


def test_invalid_inherited_value_names_the_parent(profiles):
    profiles("family", "campus:\n  palette: {lawn: '#5E8040', path: 'not a colour'}\n")
    profiles("site", "parent: family\ncampus:\n  wall_colour: '#9B5745'\n")
    with pytest.raises(ValueError) as error:
        C.load_style("site")
    message = str(error.value)
    assert "'family' (inherited by site)" in message and "palette.path" in message


def test_inheritance_cycle(profiles):
    profiles("a", "parent: b\n")
    profiles("b", "parent: a\n")
    with pytest.raises(ValueError, match="inheritance"):
        C.load_style("a")


def test_profile_files_unchanged_by_validation():
    """validate_style checks the merged block only; the descriptive family blocks (walls, roofs...) are free-form."""
    data = yaml.safe_load((TOOLS / "style_profiles" / "campus_collegiate_gothic.yaml").read_text())
    assert "walls" in data and "mansard" in data["roof_shapes"]
    C.load_style("campus_collegiate_gothic")


@pytest.mark.parametrize("wall", ["metal", "metal_panel", "brick_rde"])
def test_unknown_landmark_wall_material_fails_loudly(tmp_path, wall):
    """A landmark wall_material that is not a texture name used to leave the campus brick on silently."""
    (tmp_path / "x.yaml").write_text(
        "landmarks:\n  - {name: Museum, osm_type: way, osm_id: 1, type: model,\n"
        f"     parameters: {{model: x.y, wall_material: {wall}}}}}\n")
    with pytest.raises(ValueError) as err:
        C.campus_row({"id": "x"}, tmp_path)
    message = str(err.value)
    assert repr(wall) in message and "'Museum'" in message and "metal_roof" in message and "brick_red" in message


def test_texture_landmark_wall_material_loads(tmp_path):
    (tmp_path / "x.yaml").write_text(
        "landmarks:\n  - {name: Museum, osm_type: way, osm_id: 1, type: model,\n"
        "     parameters: {model: x.y, wall_material: metal_roof}}\n")
    assert C.campus_row({"id": "x"}, tmp_path)["landmarks"][0]["parameters"]["wall_material"] == "metal_roof"
