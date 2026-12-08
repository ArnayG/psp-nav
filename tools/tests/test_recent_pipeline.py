"""Synthetic pipeline regressions using only generated layouts and checked-in profiles."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import MultiPolygon, box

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


def test_lanai_collider_is_a_hollow_cage_with_a_door():
    from shapely.geometry import Point, Polygon
    zone = Zone("synthetic", {"origin": [0, 0], "bbox": [-0.01, -0.01, 0.01, 0.01], "chunk_size": 64})
    cd = ChunkData()
    chunks = {(0, 0): cd}
    for yaw in (0, 37):
        cd.prop_cols = []
        ring = PC.rect(20, 30, 10, 7, yaw)
        report = {}
        PC.add(chunks, zone, np.zeros((1, 3, 3)), (0, 0), ring, 3.2, "lanai", report)
        assert report["prop_colliders"] == {"lanai": 1}
        walls = [Polygon(r) for r, *_ in cd.prop_cols]
        assert len(walls) == 4 and all(w.area < 1.5 for w in walls)
        outer = Polygon(ring)
        assert all(outer.buffer(1e-6).contains(w) for w in walls)
        th = np.radians(yaw)

        def at(lx, lz):  # cage-local -> world, as PC.rect
            return Point(20 + lx * np.cos(th) - lz * np.sin(th), 30 + lx * np.sin(th) + lz * np.cos(th))

        assert not any(w.contains(at(0, 0)) for w in walls)              # the pool inside is open
        assert not any(w.intersects(at(0, 3.45)) for w in walls)         # screen door, back wall middle
        assert not any(w.intersects(at(0, -3.45)) for w in walls)        # house side left to the house
        assert any(w.contains(at(4.95, 0)) for w in walls)               # side screens
        assert any(w.contains(at(-4.95, 0)) for w in walls)
        assert any(w.contains(at(3.0, 3.45)) for w in walls)             # back wall beside the door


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


def test_campus_keepout_filters_explicit_and_preplanned_vehicles():
    from zone_vehicles import public_vehicles

    model = "mercedes_190d"
    zone = Zone("synthetic", {"origin": [0, 0], "bbox": [-0.01, -0.01, 0.01, 0.01], "chunk_size": 32,
                              "vehicles": [{"model": model, "at": p} for p in
                                           ([16, 25, 90], [20, 16, 0], [24, 16, 0])]})
    existing = [{"model": model, "x": 16, "z": 12, "yaw_deg": 0, "variant": "default"}]
    out = public_vehicles(zone, None, {(0, 0): ChunkData()}, [], [16, 16, 0], True, existing, lambda _: None)
    assert not existing
    assert [(car["x"], car["z"]) for car in out] == [(24, 16)]


def test_campus_palette_validation_matches_baked_colours():
    import campus_config
    from zone_style import Style

    overrides = {"lawn": "navy", "footway": "#abc"}
    style = campus_config.validate_style({**campus_config.STYLE, "palette": overrides})
    palette = Style("campus", pal_over=style["palette"]).pal
    np.testing.assert_array_equal(palette["lawn"] * 255, [0, 0, 128])
    np.testing.assert_array_equal(palette["footway"] * 255, [170, 187, 204])
    for invalid in ("#notrgb", "#abcd"):
        with pytest.raises(ValueError, match=r"palette\.lawn"):
            campus_config.validate_style({**campus_config.STYLE, "palette": {"lawn": invalid}})
        with pytest.raises(ValueError):
            Style("campus", pal_over={"lawn": invalid})


def test_night_light_writer_caps_overflow_and_rejects_invalid_points_before_export(tmp_path):
    from struct import unpack_from
    from zone_lights import MAX_LIGHTS, light_point, write_lights

    path = tmp_path / "lights.bin"
    valid = light_point("street", 50, 4, -5, 0)
    distant = light_point("street", 500, 4, -5, 0)
    assert write_lights(path, [valid] * MAX_LIGHTS + [distant]) == MAX_LIGHTS
    before = path.read_bytes()
    assert unpack_from("<I", before, 8) == (MAX_LIGHTS,)
    assert unpack_from("<f", before, len(before) - 20) == (500.0,)
    write_lights(path, [distant] + [valid] * MAX_LIGHTS)
    assert path.read_bytes() == before
    for x in (float("nan"), 100000, 99999.9999):
        with pytest.raises(ValueError, match="street night light"):
            light_point("street", x, 4, -5, 0)
        with pytest.raises(ValueError, match="night light 1"):
            write_lights(path, [valid, (x, *valid[1:])])
        assert path.read_bytes() == before


def test_decal_caps_charge_pieces_to_all_destination_chunks():
    """Review 5 #21: caps count the clipped pieces in the chunks that render them, whole patches only."""
    from collections import Counter
    import zone_decals as D

    chunks = {(0, 0), (0, 1), (1, 0), (1, 1)}
    walk = box(5, 5, 15, 15)
    hotspots = [("Plaza", x, z, 1.5) for x in (9.5, 10.5) for z in (9.5, 10.5)]
    chalk = D.chalk(walk, hotspots)
    leaves = D.leaf_litter([("oak", x, z, 9) for x in np.linspace(8, 12, 8) for z in np.linspace(8, 12, 8)])
    crossing = box(9.7, 9.7, 10.3, 10.3)                 # one patch, a piece in each of four chunks
    groups = {"chalk": {**chalk, "chalk_blue": chalk["chalk_blue"] + [crossing]},
              "leaf_litter": {"leaf_litter": leaves + [crossing]}}
    for kind, group in groups.items():
        capped = D.cap_by_chunk(group, 10, chunks)
        pieces = [(ck, key, q) for key, gs in capped.items() for g in gs for ck, q in D.split_by_chunk(g, 10)]
        counts = Counter(ck for ck, _, _ in pieces)
        assert set(counts) == chunks and max(counts.values()) == D.CAP[kind]
        assert all(q.equals(q.intersection(box(10 * x, 10 * z, 10 * x + 10, 10 * z + 10))) for (x, z), _, q in pieces)
        reversed_group = {k: list(reversed(v)) for k, v in reversed(list(group.items()))}
        assert D.cap_by_chunk(reversed_group, 10, chunks) == capped          # input order does not matter
    assert all(isinstance(row, MultiPolygon) for rows in chalk.values() for row in rows)   # rows stay whole

    # A patch that would overflow one of its chunks is dropped whole, even where the other chunk has room.
    full = [box(1 + i, 1, 1.6 + i, 1.6) for i in range(D.CAP["leaf_litter"])]
    seam, east = box(9.5, 3, 10.5, 3.6), box(12, 3, 12.6, 3.6)
    capped = D.cap_by_chunk({"leaf_litter": full + [seam, east]}, 10, chunks)["leaf_litter"]
    assert seam not in capped and east in capped and len(capped) == len(full) + 1
    # Pieces in chunks that are not built cost nothing.
    assert seam in D.cap_by_chunk({"leaf_litter": full + [seam]}, 10, {(1, 0)})["leaf_litter"]
    assert D.polygons([MultiPolygon([full[0], full[1]]), full[2]]) == full[:3]
