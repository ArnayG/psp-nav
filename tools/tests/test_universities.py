import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_universities as universities  # noqa: E402


def test_airport_and_optional_assets(tmp_path):
    source = tmp_path / "schools.yaml"
    source.write_text('''universities:
  - {id: demo, name: Demo University, where: Demo, abbr: D, lat: 30, lon: 179,
     colors: ["#123456", "#FFFFFF"]}
''', encoding="utf-8")
    airports = tmp_path / "airports.yaml"
    airports.write_text("airports:\n  FAR: [30, 170]\n  NER: [30, -179]\n", encoding="utf-8")
    data = tmp_path / "data"

    def run():
        universities.main(["--universities", str(source), "--airports", str(airports), "--data", str(data)])
        out = json.loads((data / "universities.json").read_text(encoding="utf-8"))
        assert out["format"] == 1 and len(out["universities"]) == 1
        return out["universities"][0]

    base = {"id": "demo", "name": "Demo University", "where": "Demo", "abbr": "D", "lat": 30, "lon": 179,
            "colors": ["#123456", "#FFFFFF"], "listed": False, "airport": "NER", "airport_ll": [30, -179]}
    assert run() == base
    region = data / "regions/u_demo/region.json"
    zone = data / "zones/u_demo/zone.json"
    for file in (region, zone):
        file.parent.mkdir(parents=True)
        file.write_text("{}", encoding="utf-8")
    assert run() == base
    (region.parent / "tiles.pak").write_bytes(b"tiles")
    (zone.parent / "chunks.pak").write_bytes(b"chunks")
    (zone.parent / "height.bin").write_bytes(b"heights")
    assert run() == dict(base, region="u_demo", zone="u_demo")
    region.unlink()
    assert run() == base


def test_empty_airport_table(tmp_path):
    with pytest.raises(ValueError, match="empty"):
        universities.build([], {}, tmp_path)


def test_shipped_universities():
    tools = Path(__file__).resolve().parents[1]
    schools = universities.read_yaml(tools / "universities.yaml", "universities")
    airports = universities.read_yaml(tools / "airports.yaml", "airports")
    data = tools.parent / "data"
    expected = universities.build(schools, airports, data)
    assert len(expected["universities"]) == len({s["id"] for s in schools}) == 64
    actual = json.loads((data / "universities.json").read_text(encoding="utf-8"))
    # Asset references can change as additional regions and zones are built.
    assert [{k: v for k, v in entry.items() if k not in {"region", "zone"}} for entry in actual["universities"]] == [
        {k: v for k, v in entry.items() if k not in {"region", "zone"}} for entry in expected["universities"]
    ]


def test_university_id_boundaries(tmp_path):
    universities.validate_ids([{"id": "a" * 23, "zone": "z" * 31}])
    with pytest.raises(ValueError, match="university ID"):
        universities.validate_ids([{"id": "a" * 24}])
    with pytest.raises(ValueError, match="asset link"):
        universities.validate_ids([{"id": "a", "region": "r" * 32}])


def test_listed_gate(tmp_path):
    """`listed` (the campus listing gate) defaults to false, must be a boolean, and is copied through."""
    airports = {"AAA": [0, 0]}
    rows = [{"id": "a", "name": "A", "where": "", "abbr": "", "lat": 1, "lon": 1, "colors": ["#000000", "#FFFFFF"]}]
    assert universities.build(rows, airports, tmp_path)["universities"][0]["listed"] is False
    rows[0]["listed"] = True
    assert universities.build(rows, airports, tmp_path)["universities"][0]["listed"] is True
    rows[0]["listed"] = "yes"
    with pytest.raises(ValueError, match="listed"):
        universities.build(rows, airports, tmp_path)


def test_shipped_listing():
    """Stanford is listed; every other campus stays hidden until the user declares it perfected
    (scripts/list-campus.sh <id> on). Update the expected set here when you list one."""
    tools = Path(__file__).resolve().parents[1]
    schools = universities.read_yaml(tools / "universities.yaml", "universities")
    assert all(isinstance(s.get("listed"), bool) for s in schools), "every catalogue row says listed: true|false"
    shown = {s["id"] for s in schools if s["listed"]}
    assert "stanford" in shown
    actual = json.loads((tools.parent / "data" / "universities.json").read_text(encoding="utf-8"))
    assert {row["id"] for row in actual["universities"] if row.get("listed")} == shown


def test_listing_never_rebuilds_a_campus():
    """Flipping `listed` must not change a campus pack's build fingerprint (no rebuild on listing)."""
    import build_universities_zones as zones
    paloalto = {"data_zooms": [14], "min_view_zoom": 11, "max_view_zoom": 19}
    row = {"id": "demo", "name": "Demo", "lat": 1, "lon": 2}
    base = zones.build_fingerprint(row, paloalto)["sha256"]
    assert zones.build_fingerprint({**row, "listed": True}, paloalto)["sha256"] == base
    assert zones.build_fingerprint({**row, "listed": False}, paloalto)["sha256"] == base
