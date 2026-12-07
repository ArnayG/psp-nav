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
    assert positions.shape == (len(night), 3, 3) and np.unique(colours).size == 1
