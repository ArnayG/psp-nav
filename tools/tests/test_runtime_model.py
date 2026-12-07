import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_models
import pnfmt
from build_zone import ChunkData, Zone, hero_props


def inspect_model(data):
    assert struct.unpack_from("<4sHH", data) == (b"PNMD", 1, 10)
    assert data[120:128] == bytes(8)
    meshes = {}
    offset = 128
    while offset < len(data):
        assert offset % 16 == 0
        part, prim, lod, count = struct.unpack_from("<BBHI", data, offset)
        assert prim == 3 and count % 3 == 0
        assert data[offset + 8:offset + 16] == bytes(8)
        offset += 16
        end = offset + 16 * count
        assert (part, lod) not in meshes
        meshes[part, lod] = list(struct.iter_unpack("<I3f", data[offset:end]))
        offset = end
    assert offset == len(data)
    assert set(meshes) == {(part, lod) for part in range(5) for lod in (1, 2)}
    return meshes


def test_runtime_model_layout_and_pose():
    data = build_models.runtime_model()
    assert data == build_models.runtime_model()
    meshes = inspect_model(data)
    assert len(meshes[0, 1]) > len(meshes[0, 2])
    assert len(meshes[1, 1]) > len(meshes[1, 2])
    xmin, ymin, zmin, xmax, ymax, zmax = struct.unpack_from("<6f", data, 8)
    assert (xmax - xmin, ymin, ymax, zmax - zmin) == pytest.approx((1.74, 0, 1.4, 4.46))
    fl, fr, rl, rr = [struct.unpack_from("<4f", data, 32 + i * 16) for i in range(4)]
    assert fl == pytest.approx((0.715, 0.31, 1.42, 0.31))
    assert fr[0] == -fl[0]
    assert rl[2] == rr[2] and fl[2] - rl[2] == pytest.approx(2.665)
    assert struct.unpack_from("<f", data, 108)[0] > xmax  # driver exit on the left
    for part in range(1, 5):
        wheel = meshes[part, 1]
        assert min(p[2] for p in wheel) == pytest.approx(-0.31)
        assert max(abs(p[3]) for p in wheel) < 0.33  # wheel-local, not axle-relative


def test_exporter_cli_generic_and_named_variant(tmp_path, monkeypatch):
    path = tmp_path / "data" / "private" / "models" / "mercedes_190d_fixture.pnmd"
    monkeypatch.setattr(sys, "argv", ["build_models.py", "--out", str(path), "--plates", "TEST,QA123"])
    build_models.main()
    private = inspect_model(path.read_bytes())
    generic = inspect_model(build_models.runtime_model())
    assert private[0, 1] != generic[0, 1]
    assert all(private[key] == generic[key] for key in generic if key != (0, 1))


def test_model_writer_validates_geometry():
    args = ([(part, lod, [(0xFFFFFFFF, 0, 0, 0)] * 3) for part in range(5) for lod in (1, 2)],
            [(1, 0.3, 1, 0.3), (-1, 0.3, 1, 0.3), (1, 0.3, -1, 0.3), (-1, 0.3, -1, 0.3)],
            (-1, 0, -2), (1, 1, 2), (0, 0.5, 0), (1.7, 0, 0))
    inspect_model(pnfmt.encode_model(*args))
    with pytest.raises(ValueError, match="geometry"):
        pnfmt.encode_model(*args[:-1], (float("nan"), 0, 0))
    with pytest.raises(ValueError, match="near and far"):
        pnfmt.encode_model(args[0][1:], *args[1:])


def test_drivable_hero_prop_routes_to_placements_only():
    spec = {"model": "mercedes_190d", "at": "home_driveway"}
    zone = Zone("synthetic", {"origin": [0, 0], "chunk_size": 16, "bbox": [-0.01, -0.01, 0.01, 0.01],
                              "hero_props": [dict(spec, drivable=True, variant="fixture",
                                                  plates={"front": "SYNTH", "rear": "TEST"})]})
    driveway = SimpleNamespace(home_driveway=(4.25, -8.5, 35))
    chunk = ChunkData()
    chunks = {zone.chunk_of(*driveway.home_driveway[:2]): chunk}
    report = {}
    placements = hero_props(zone, None, driveway, chunks, report)
    assert json.loads(json.dumps(placements)) == [
        {"model": "mercedes_190d", "x": 4.25, "z": -8.5, "yaw_deg": 35, "variant": "fixture"}
    ]
    assert chunk.props == chunk.far_extra == report["hero_props"] == []

    zone.cfg["hero_props"] = [spec, dict(spec, drivable=True)]
    terrain = SimpleNamespace(y_at=lambda x, z: 0)
    placements = hero_props(zone, terrain, driveway, chunks, report)
    assert placements[0]["variant"] == "default"
    assert len(chunk.props) == len(chunk.far_extra) == len(report["hero_props"]) == 1

    assert hero_props(zone, terrain, driveway, {}, {}) == []
    assert hero_props(zone, terrain, None, chunks, {}) == []

def test_plates_require_explicit_non_public_output(monkeypatch):
    def unexpected_write(*args):
        pytest.fail("invalid plate export must fail before writing")

    monkeypatch.setattr(build_models, "write", unexpected_write)
    for args in (["--model", "mercedes_190d"],
                 ["--out", str(build_models.ROOT / "data/models/mercedes_190d.pnmd")]):
        monkeypatch.setattr(sys, "argv", ["build_models.py", "--plates", "TEST,QA123", *args])
        with pytest.raises(SystemExit) as error:
            build_models.main()
        assert error.value.code == 2
