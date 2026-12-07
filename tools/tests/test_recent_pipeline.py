"""Synthetic pipeline regressions using only generated layouts and checked-in profiles."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pnfmt as F  # noqa: E402
import prop_colliders as PC  # noqa: E402
import style_profile as SP  # noqa: E402
import walkability as W  # noqa: E402
from build_zone import ChunkData, Zone, enforce_budget  # noqa: E402
from zone_buildings import PathIndex, collider_rings, plan_openings, solid_minus_passages  # noqa: E402


def test_prop_collider_requires_surviving_owner_mesh():
    zone = Zone("synthetic", {"origin": [0, 0], "bbox": [-0.01, -0.01, 0.01, 0.01], "chunk_size": 8})
    owner, neighbor = ChunkData(), ChunkData()
    chunks = {(0, 0): owner, (1, 0): neighbor}
    positions = (3.0, 7.9)  # the second hydrant straddles the chunk seam
    plan = SimpleNamespace(props=[("hydrant", x, 4, 0, 0, 1, None) for x in positions], lanais=[])
    terrain = SimpleNamespace(y_at=lambda x, z: 0.0)

    def mesh(x):
        points = np.array([[[x - 0.2, 0, 3.8], [x + 0.2, 0, 4], [x, 0.8, 4.2]]])
        return points, np.zeros((1, 3, 3))

    assert PC.add_all(chunks, zone, terrain, plan, {}) == {"hydrant": 2}
    owner.props = [(*mesh(x), 1) for x in positions]
    original = PC.surviving(owner, chunks)
    assert len(original) == 2
    assert PC.surviving(neighbor, chunks) == [original[1]]

    assert "props_half" in enforce_budget(owner, cap=1, repaint=None)
    # An overlapping mesh in the neighbor or a mesh of the wrong class cannot rescue the collider.
    neighbor.props = [(*mesh(positions[1]), 1)]
    owner.trees = [mesh(positions[1])]
    assert PC.surviving(owner, chunks) == [original[0]]
    assert PC.surviving(neighbor, chunks) == []


@pytest.mark.parametrize("textured", [
    pytest.param(False, id="pnck-v1"),
    pytest.param(True, id="pnck-v2"),
])
def test_passage_connects_courtyard(tmp_path, monkeypatch, textured):
    walls = [box(8, 8, 10, 24), box(22, 8, 24, 24), box(10, 8, 22, 10), box(10, 22, 22, 24)]
    path = PathIndex([{
        "id": 17,
        "tags": {"highway": "footway", "tunnel": "building_passage"},
        "coords": [(16, 4), (16, 16)],
    }], lambda lat, lon: (lon, lat))
    monkeypatch.setattr(W, "load_paths", lambda _zone_id: path)
    opening = plan_openings(walls[0], path)
    assert len(opening["passages"]) == 1
    cut = solid_minus_passages(walls[0], opening["passages"]) + walls[1:]

    (tmp_path / "zone.json").write_text(json.dumps({
        "pak": "chunks.pak", "chunk_size": 32, "chunk_range": [0, 0, 0, 0], "default_spawn": [4, 16, 0],
    }), encoding="utf-8")
    F.write_heightfield(tmp_path / "height.bin", 0, 0, 32, 2, 2, [0] * 4)

    def analyze(footprints):
        colliders = [(ring, 4.0) for wall in footprints for ring in collider_rings(wall)]
        triangle = [(F.abgr(160, 160, 160), 8, 4, 8), (F.abgr(160, 160, 160), 10, 4, 8),
                    (F.abgr(160, 160, 160), 10, 4, 10)]
        if textured:
            vertices = [(u, v, *vertex) for (u, v), vertex in zip([(0, 0), (1, 0), (1, 1)], triangle)]
            submeshes = [(F.SUB_BUILDING, vertices, 1, 2)]
        else:
            submeshes = [(F.SUB_BUILDING, triangle)]
        F.write_pak(tmp_path / "chunks.pak", F.PAK_KIND_CHUNKS, {
            F.chunk_key(0, 0): F.encode_chunk(0, 0, submeshes, colliders),
        })
        return W.analyze("synthetic", tmp_path, min_area=1)

    closed = analyze(walls)
    opened = analyze(cut)
    assert closed["spawn_free"] and closed["spawn_reaches_edge"]
    assert len(closed["pockets"]) == 1
    assert closed["pockets"][0]["paths"] == [17]
    assert [way["way"] for way in closed["blocked_paths"]] == [17]
    assert opened["spawn_free"] and opened["spawn_reaches_edge"]
    assert opened["pockets"] == opened["blocked_paths"] == []
    assert opened["reachable_m2"] >= closed["reachable_m2"] + closed["pockets"][0]["area_m2"]


@pytest.mark.parametrize("profile_id", ["midwest_2000s_traditional", "florida_2010s_coastal"])
@pytest.mark.parametrize("seed", [0, 1234, 987654])
def test_complete_house_sample_repeats(profile_id, seed):
    expected = SP.sample_house(profile_id, seed)
    profile = SP.load_profile(profile_id)
    # Interleave samples so the result cannot depend on previous RNG calls.
    for other in (seed + 1, seed + 2):
        other_house = SP.sample_house(profile, other)
        assert (other_house["pitch_deg"], other_house["gable_pitch_deg"]) != (
            expected["pitch_deg"], expected["gable_pitch_deg"],
        )
    repeated = SP.sample_house(profile, seed)
    assert repeated.keys() == expected.keys()
    for field, value in expected.items():
        if isinstance(value, np.ndarray):
            np.testing.assert_array_equal(repeated[field], value, err_msg=field)
        else:
            assert repeated[field] == value, field
