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

    def mesh(x, wide=False):
        points = np.array([[[x - 0.2, 0, 3.8], [8 if wide else x + 0.2, 0, 4], [x, 0.8, 4.2]]])
        return points, np.zeros((1, 3, 3))

    owner.props = [(*mesh(x, wide=index == 0), 1) for index, x in enumerate(positions)]
    report = {}
    for x, (vertices, _, _) in zip(positions, owner.props):
        ring, top = PC.prop_box("hydrant", x, 4, 0)
        PC.add(chunks, zone, vertices, (0, 0), ring, top, "hydrant", report)
    assert report["prop_colliders"] == {"hydrant": 2}
    original = list(owner.prop_cols)
    assert len(original) == 2 and neighbor.prop_cols == [original[1]]

    assert "props_half" in enforce_budget(owner, cap=1, repaint=None)
    # Same-class bounds of the surviving mesh still contain the removed hydrant.
    PC.prune(chunks)
    assert owner.prop_cols == [original[0]]
    assert neighbor.prop_cols == []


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
    monkeypatch.setattr(W, "load_paths", lambda *_args: path)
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

def test_baked_colliders_reject_authored_parked_overlap():
    from zone_vehicles import public_vehicles, validate_placements

    model = "mercedes_190d"
    zone = Zone("synthetic", {"origin": [0, 0], "bbox": [-0.01, -0.01, 0.01, 0.01], "chunk_size": 16,
                              "vehicles": [{"model": model, "at": [8, 8, 0]}, {"model": model, "at": [12, 8, 0]}]})
    chunk = ChunkData()
    chunk.colliders = [([(7, 6), (9, 6), (9, 10), (7, 10)], 4)]
    chunks = {(0, 0): chunk}
    terrain = SimpleNamespace(y_at=lambda *_: 0)
    out = public_vehicles(zone, terrain, chunks, [], [1, 1, 0], False, [], lambda _: None)
    assert [car["x"] for car in out] == [12]
    hero = {"model": model, "x": 8, "z": 8, "yaw_deg": 0, "variant": "default"}
    assert validate_placements(zone, chunks, [hero], lambda _: None) == []
