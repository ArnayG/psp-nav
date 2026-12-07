import struct
from pathlib import Path
import sys

import numpy as np
import pytest
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pnfmt as F
from zone_buildings import FacadeStyle, detailed_building
from zone_common import Mesh
from zone_lights import unlit, window_is_lit

TRIANGLE = [(F.abgr(255, 220, 100), 0, 0, 0),
            (F.abgr(255, 220, 100), 1, 0, 0),
            (F.abgr(255, 220, 100), 0, 1, 0)]


@pytest.mark.parametrize("lod", [0, 1, 2])
def test_emissive_chunk_writers(lod):
    p = np.asarray([v[1:] for v in TRIANGLE]).reshape(1, 3, 3)
    c = np.asarray([v[0] for v in TRIANGLE]).reshape(1, 3)
    written = F.encode_chunk(0, 0, [(F.SUB_EMISSIVE, TRIANGLE, lod)])
    assert written == F.encode_chunk_np(0, 0, [(F.SUB_EMISSIVE, p, c, lod)])
    assert struct.unpack_from("<BBHI", written, 40) == (8, F.TRI, lod, 3)
    assert F.decode_chunk(written, with_lod=True)[1] == [(F.SUB_EMISSIVE, TRIANGLE, lod)]
    textured = [(0, 0, *v) for v in TRIANGLE]
    mixed = F.encode_chunk(0, 0, [(F.SUB_EMISSIVE, TRIANGLE, lod),
                                 (F.SUB_BUILDING, textured, 1, 64)])
    assert struct.unpack_from("<H", mixed, 4) == (2,)
    assert F.decode_chunk(mixed, with_lod=True)[1][0] == (F.SUB_EMISSIVE, TRIANGLE, lod)
    with pytest.raises(ValueError):
        F.encode_chunk(0, 0, [(F.SUB_EMISSIVE, textured, 1, 64)])
    with pytest.raises(ValueError):
        F.encode_chunk_np(0, 0, [(F.SUB_EMISSIVE, p, c, 3)])


def test_vehicle_emissive_material_flag():
    samples = [(part, lod, TRIANGLE) for part in range(5) for lod in (1, 2)]
    wheels = [(1, 0, 1, .3), (-1, 0, 1, .3), (1, 0, -1, .3), (-1, 0, -1, .3)]
    args = (samples, wheels, (-2, 0, -2), (2, 2, 2), (0, 1, 0), (2, 0, 0))
    legacy = F.encode_model(*args)
    model = F.encode_model(*args, emissive={1: TRIANGLE})
    assert struct.unpack_from("<4sHH", model) == (b"PNMD", 1, 11)
    assert model[8:len(legacy)] == legacy[8:]
    assert struct.unpack_from("<BBHIII", model, len(legacy)) == (0, F.GEOM_TRI, 1, 3, 1, 0)
    with pytest.raises(ValueError):
        F.encode_model(*args, emissive={0: TRIANGLE})


def test_window_sampling_and_daytime_geometry():
    samples = [window_is_lit((i, 7.5, -10)) for i in range(1000)]
    assert .30 < np.mean(samples) < .50
    assert samples == [window_is_lit((i, 7.5, -10)) for i in range(1000)]
    style = FacadeStyle([.8, .7, .5], [.3, .4, .5], [.9, .8, .7])
    geom = box(0, 0, 50, 60)
    night = Mesh()
    day, *_ = detailed_building(geom, 0, 16, style, [.4, .3, .2], night=night)
    original, *_ = detailed_building(geom, 0, 16, style, [.4, .3, .2])
    assert 30 < len(night)
    assert all(np.array_equal(a, b) for a, b in zip(day.bake(), original.bake()))
    positions, colours = unlit(night)
    assert positions.shape == (len(night), 3, 3) and 2 <= np.unique(colours).size <= 4   # warm mix
    assert np.all(colours[:, 0] == colours[:, 1]) and np.all(colours[:, 1] == colours[:, 2])


def test_window_profiles_ranks_and_sorting():
    import zone_lights as L
    style = FacadeStyle([.8, .7, .5], [.3, .4, .5], [.9, .8, .7])
    geom = box(0, 0, 50, 60)
    meshes = {}
    for prof in ("dorm", "academic"):
        meshes[prof] = L.night_mesh(prof)
        detailed_building(geom, 0, 16, style, [.4, .3, .2], night=meshes[prof])
    assert len(meshes["dorm"]) > len(meshes["academic"])              # dorms are busier after dark
    P, C, R = L.unlit(meshes["dorm"])
    assert len(R) == len(P) and R.min() >= 0 and R.max() <= .6
    _, _, Ra = L.unlit(meshes["academic"])
    assert Ra.min() >= .3                                              # offices empty out first
    SP, SC = L.sort_windows([L.unlit(meshes["academic"]), L.unlit(meshes["dorm"])])
    Rs = np.concatenate([Ra, R])[np.argsort(np.concatenate([Ra, R]), kind="stable")]
    assert len(SP) == len(P) + len(Ra) and np.all(np.diff(Rs) >= 0)
    # whole panes stay together after sorting (review 4 #21): each consecutive pair shares an edge
    for i in range(0, len(SP), 2):
        a_, b_ = {tuple(np.round(v, 4)) for v in SP[i]}, {tuple(np.round(v, 4)) for v in SP[i + 1]}
        assert len(a_ & b_) == 2
    with pytest.raises(ValueError):
        L.sort_windows([(SP[:3], SC[:3])])                              # half a pane
    with pytest.raises(ValueError):
        F.encode_chunk(0, 0, [(F.SUB_WINDOW, [(0, 0, 0, 0)] * 3, 1)])


def test_lights_bin(tmp_path):
    import struct as st
    import zone_lights as L
    pts = [L.light_point("street", 5, 6, 1, 0), L.light_point("pool", -3, 1, 2, .5, 4.2), L.light_point("porch", 1, 3, 0, .4)]
    path = tmp_path / "lights.bin"
    assert L.write_lights(str(path), pts, 365, 2.0) == 3
    b = path.read_bytes()
    magic, ver, _, n, az, k = st.unpack_from("<4sHHIff", b)
    assert (magic, ver, n, round(az), k) == (b"PNLT", 1, 3, 5, 1.0) and len(b) == 20 + 3 * 20
    xs = [st.unpack_from("<f", b, 20 + 20 * i)[0] for i in range(3)]
    assert xs == sorted(xs)
    assert st.unpack_from("<ffffBBH", b, 20) == (-3.0, 1.0, 2.0, .5, L.KINDS["pool"], 42, 0)
