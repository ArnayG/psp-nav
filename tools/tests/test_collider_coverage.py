"""Collider coverage (tools/collider_coverage.py): every building drawn in the published Stanford pack can't be
walked into. Fails on any OSM building / building:part footprint whose collider is missing (NONE) or covers less
than MIN_PARTIAL of it, unless a known build rule explains it: open structures (building=roof / carport ...),
sheds under MIN_CHECK_M2 the build drops, footprints crossed by a mapped covered passage (cut on purpose), and the
Main Quad relation (walkable courts and arcades). Runs on data/zones/stanford, so it guards every publish."""
import json
import math
import os
import sys

import pytest
from shapely.geometry import Polygon

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import collider_coverage as CC  # noqa: E402
from zone_common import Proj  # noqa: E402

ZDIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "data", "zones", "stanford")
HAVE = os.path.exists(os.path.join(ZDIR, "chunks.pak")) and os.path.exists(CC.default_osm(ZDIR, "stanford"))


def _row(**kw):
    r = {"osm": "w1", "status": "NONE", "covered": 0.0, "open_type": False, "area_m2": 200.0, "passage": False}
    r.update(kw)
    return r


def test_unexplained_rules():
    assert CC.unexplained([_row()])                                      # a building with no collider
    assert CC.unexplained([_row(status="PARTIAL", covered=0.4)])
    assert not CC.unexplained([_row(status="PARTIAL", covered=0.75)])   # passages / arcades / eaves
    assert not CC.unexplained([_row(open_type=True)])                    # building=roof canopy
    assert not CC.unexplained([_row(area_m2=5.0)])                       # shed the build drops
    assert not CC.unexplained([_row(passage=True)])                      # mapped covered passage
    assert not CC.unexplained([_row(osm="r35820")])                      # Main Quad relation


def test_multipolygon_courtyard_is_not_footprint(tmp_path):
    proj = Proj(37.0, -122.0)

    def ring(x0, z0, x1, z1):
        pts = [(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)]
        return [{"lat": float(la), "lon": float(lo)} for la, lo in (proj.inv(x, z) for x, z in pts)]

    osm = {"elements": [{"type": "relation", "id": 7, "tags": {"type": "multipolygon", "building": "yes"},
                         "members": [{"type": "way", "role": "outer", "geometry": ring(0, 0, 40, 40)},
                                     {"type": "way", "role": "inner", "geometry": ring(10, 10, 30, 30)}]}]}
    p = tmp_path / "osm.json"
    p.write_text(json.dumps(osm))
    (oid, _, poly), = CC.osm_buildings(str(p), proj)
    assert oid == "r7"
    assert abs(poly.area - (1600 - 400)) < 5
    assert not poly.contains(Polygon([(15, 15), (25, 15), (25, 25)]).centroid)


@pytest.fixture(scope="module")
def stanford():
    if not HAVE:
        pytest.skip("Stanford zone or its OSM cache not available")
    return CC.analyze("stanford", ZDIR)


def test_every_drawn_building_has_a_collider(stanford):
    summary, rows, _ = stanford
    bad = CC.unexplained(rows)
    assert not bad, "\n".join(f"{r['osm']} {r['name']!r} {r['status']} covered {r['covered']:.0%} "
                              f"({r['lat']},{r['lon']}) {r['area_m2']:.0f} m2" for r in bad[:30])


def test_landmarks_are_solid(stanford):
    _, rows, _ = stanford
    by = {r["osm"]: r for r in rows}
    for oid, name in (("w232805688", "Hoover Tower"), ("w836474103", "Memorial Church"), ("w232805680", "Bing Wing"),
                      ("w232805660", "Green Library east wing"), ("w26252222", "Tresidder")):
        assert oid in by, name
        assert by[oid]["status"] == "OK", (name, by[oid])


def test_drawn_roof_mostly_on_colliders(stanford):
    summary, _, _ = stanford
    # the remainder is arcades, porches, eaves and canopies (8.4 % on the 2026-12-09 pack)
    assert summary["drawn_roof_covered_pct"] >= 88.0, summary


STADIUM_FIX = 1796842200   # 2026-12-09 18:50 UTC (10:50 PST): 8f46f90 tops the stadium collider above its berm


def test_no_walkable_lids(stanford):
    """No big collider topped below the ground beside it (an invisible floor you walk out onto)."""
    summary, _, _ = stanford
    lids = summary["lids"]
    stadium = [b for b in lids if math.hypot(b["x"] - 804.8, b["z"] + 786.4) < 150]
    if lids and len(stadium) == len(lids) and os.path.getmtime(os.path.join(ZDIR, "chunks.pak")) < STADIUM_FIX:
        pytest.xfail("Stanford Stadium lid: fixed in 8f46f90, waiting for the next Stanford publish")
    assert not lids, lids
