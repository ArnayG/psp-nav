"""Tunnelled, culverted, covered and underground waterways are neither swimmable water (water.bin) nor painted
as streams on the ground: a buried creek must not draw a blue ribbon across a lawn (Cornell's Wee Stinky Creek)."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import campus_ground  # noqa: E402
import zone_water  # noqa: E402

BURIED = [{"tunnel": "culvert"}, {"tunnel": "yes"}, {"covered": "yes"}, {"location": "underground"}]


@pytest.mark.parametrize("extra", BURIED, ids=lambda t: "=".join(next(iter(t.items()))))
@pytest.mark.parametrize("kind", ["stream", "river", "ditch"])
def test_buried_waterways_dropped(kind, extra):
    tags = {"waterway": kind, "width": "3", **extra}
    assert zone_water.line_kind(tags) is None
    assert campus_ground.stream_width(tags) is None


@pytest.mark.parametrize("kind", ["stream", "river"])
def test_open_waterways_kept(kind):
    tags = {"waterway": kind, "width": "3", "tunnel": "no"}
    assert zone_water.line_kind(tags) is not None
    assert campus_ground.stream_width(tags) == 3.0


OSM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1" lat="42.4462" lon="-76.4854"/><node id="2" lat="42.4460" lon="-76.4859"/>
  <node id="3" lat="42.4470" lon="-76.4854"/><node id="4" lat="42.4468" lon="-76.4859"/>
  <way id="841085879"><nd ref="1"/><nd ref="2"/><tag k="waterway" v="stream"/><tag k="width" v="3"/></way>
  <way id="900000005"><nd ref="3"/><nd ref="4"/><tag k="waterway" v="stream"/></way>
</osm>
"""


def test_campus_osm_edits_reach_water(tmp_path):
    """water.bin reads the cached extract itself, so a campus yaml's culvert retag must apply there too."""
    src = tmp_path / "u_test.osm"
    src.write_text(OSM_XML)
    edits = [{"retag": "w/841085879", "tags": {"tunnel": "culvert", "layer": "-1"}}]
    _, lines, _, _ = zone_water.read_osm(str(src))
    assert len(lines) == 2
    _, lines, _, _ = zone_water.read_osm(str(src), edits=edits, origin=(42.4465, -76.4856))
    assert len(lines) == 1 and "tunnel" not in lines[0][0]
    cornell = zone_water.campus_edits("u_cornell") or []
    assert any(e.get("retag") == "w/841085879" and e["tags"].get("tunnel") == "culvert" for e in cornell)
    assert zone_water.campus_edits("paloalto") is None
