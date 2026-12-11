"""Campus near_cap_areas: hot-spot disks from a full-zone GE sweep lower the near cap only in the chunks they
touch (build_universities_zones passes the key through; build_zone.fit_campus_chunks honours it)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_universities_zones as U  # noqa: E402
import build_zone as bz  # noqa: E402
import osm_common as oc  # noqa: E402
from build_zone import ChunkData  # noqa: E402


def test_campus_yaml_near_cap_areas_reach_the_zone():
    disks = [{"centre": [42.1001, -71.1002], "radius_m": 100, "cap": 2600}]
    row = {"id": "demo", "name": "Demo", "where": "MA", "lat": 42.1, "lon": -71.1, "near_cap_areas": disks}
    _, zone, _ = U.university_configs(row, oc.load_config(private=False)["regions"]["paloalto"])
    assert zone["near_cap_areas"] == disks
    row.pop("near_cap_areas")
    assert "near_cap_areas" not in U.university_configs(row, oc.load_config(private=False)["regions"]["paloalto"])[1]


def test_fit_campus_chunks_keeps_disk_caps(monkeypatch):
    seen = {}

    def fit(cd, cap, plain):
        seen[id(cd)] = cap
        return [], []
    monkeypatch.setattr(bz, "fit_campus_near", fit)
    chunks = {(0, 0): ChunkData(), (1, 0): ChunkData()}
    _, caps = bz.fit_campus_chunks(chunks, set(), 3250, None, {}, chunk_cap={(1, 0): 2400, (9, 9): 100})
    assert caps == {(0, 0): 3250, (1, 0): 2400}
    assert seen[id(chunks[(1, 0)])] == 2400 and seen[id(chunks[(0, 0)])] == 3250
    # a disk cap above the zone cap changes nothing
    _, caps = bz.fit_campus_chunks(chunks, set(), 3250, None, {}, chunk_cap={(0, 0): 5000})
    assert caps[(0, 0)] == 3250


def test_disk_cap_never_drops_whole_buildings(monkeypatch):
    """A disk below what the chunk's buildings need takes the lowest cap that keeps them all (50-tri steps)."""
    need = 2900                     # below this the fit would drop a building

    def fit(cd, cap, plain):
        if cap < 2200:
            raise ValueError("terrain and pinned landmarks")
        return ["campus_trim"], (["a building"] if cap < need else [])
    monkeypatch.setattr(bz, "fit_campus_near", fit)
    monkeypatch.setattr(bz, "_fit_snapshot", lambda cd: None)
    monkeypatch.setattr(bz, "_fit_restore", lambda cd, snap: None)
    chunks = {(0, 0): ChunkData(), (1, 0): ChunkData()}
    res, caps = bz.fit_campus_chunks(chunks, set(), 3250, None, {}, chunk_cap={(0, 0): 2000, (1, 0): 3000})
    assert need <= caps[(0, 0)] < need + 50 and res[(0, 0)][1] == []
    assert caps[(1, 0)] == 3000
