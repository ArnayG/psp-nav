"""ODbL credit for the Stanford Open Campus Map (licence requirement): any OCM layer a zone draws (dataset buildings,
trees, ground, hero meshes, hero tiles, ocm_ material remaps) puts stanford_ocm.CREDIT in zone.json, not only the
ocm_buildings importer (parked with `enabled: false` while trees, ground and heroes ship)."""
import json
from pathlib import Path
import sys

import pytest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

import build_zone  # noqa: E402
import stanford_ocm  # noqa: E402

LIVE = TOOLS.parent / "data" / "zones" / "stanford" / "zone.json"


def test_no_layers_no_credit():
    assert build_zone.ocm_layers({}) == []
    assert build_zone.ocm_layers({"material_remap": {"brick": "sandstone_ashlar"}, "ocm_trees": None}) == []


@pytest.mark.parametrize("cfg, layer", [
    ({"ocm_trees": {"hot_r_m": 150}}, "ocm_trees"),
    ({"ocm_ground": True}, "ocm_ground"),
    ({"ocm_heroes": {"hoover": {"near": 1500}}}, "ocm_heroes"),
    ({"hero_materials": ["quad"]}, "hero_materials"),
    ({"material_remap": {"clay_tile_roof": "ocm_clay_field"}}, "material_remap"),
])
def test_each_layer_needs_the_credit(cfg, layer):
    assert build_zone.ocm_layers(cfg) == [layer]


def test_buildings_importer_counts():
    assert build_zone.ocm_layers({}, buildings=True) == ["ocm_buildings"]


def test_stanford_credited_with_buildings_parked():
    cfg = build_zone.load_zone_cfg("stanford")
    if (cfg.get("ocm_buildings") or {}).get("enabled", True) is False:
        assert build_zone.ocm_layers(cfg), "Stanford draws OCM trees / ground / heroes: the ODbL credit must ship"


@pytest.mark.skipif(not LIVE.is_file(), reason="no published Stanford pack")
def test_live_stanford_pack_carries_the_credit():
    zj = json.loads(LIVE.read_text(encoding="utf-8"))
    assert stanford_ocm.CREDIT in zj["attribution"]
    assert stanford_ocm.CREDIT in zj["credits"]["lines"]
