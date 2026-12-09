"""Material tiles (tools/textures/<set>/): every tile exists, matches materials.yaml, is a
power-of-two palette image within its CLUT size, tiles seamlessly, and ids are stable."""
from pathlib import Path
import sys

import numpy as np
import pytest
import yaml
from PIL import Image

TEX = Path(__file__).resolve().parents[1] / "textures"
sys.path.insert(0, str(TEX))
import make_tiles  # noqa: E402

SETS = sorted(p.parent.name for p in TEX.glob("*/materials.yaml"))


def _load(s):
    return yaml.safe_load((TEX / s / "materials.yaml").read_text())


def test_sets_present():
    assert {"suburb", "campus"} <= set(SETS)


@pytest.mark.parametrize("s", SETS)
def test_materials(s):
    doc = _load(s)
    assert doc["set"] == s
    ids = [m["id"] for m in doc["materials"]]
    assert len(ids) == len(set(ids)) and 0 not in ids
    for m in doc["materials"]:
        for k in ("id", "name", "file", "size", "palette", "tile_m", "tint", "per_quad", "mean_rgb"):
            assert k in m, (s, m.get("name"), k)
        assert make_tiles.IDS[m["name"]] == m["id"]            # one global id per material name
        im = Image.open(TEX / s / m["file"])
        assert im.mode == "P"
        w, h = im.size
        assert [w, h] == m["size"]
        assert w in (16, 32, 64, 128) and h in (16, 32, 64, 128)
        assert m["palette"] in (16, 256)
        a = np.asarray(im.convert("RGB")).reshape(-1, 3)
        assert len(np.unique(a, axis=0)) <= m["palette"]
        assert int(np.asarray(im).max()) < m["palette"]       # indices fit the CLUT
        # the dataset tiles (stanford_ocm) keep the source's own stone sizes: up to 4.5 m a repeat
        assert 0.5 <= m["tile_m"] <= (4.5 if m["name"].startswith("ocm_") else 3.0)
        assert all(0 <= c <= 1 for c in m["mean_rgb"])
        if m["tint"]:
            # tinted tiles are bright, so light * colour / mean stays <= 1 for typical colours
            assert np.mean(m["mean_rgb"]) > 0.6, m["name"]


@pytest.mark.parametrize("s", SETS)
def test_seamless(s):
    """Wrapping edges look like interior neighbours: the edge-to-edge jump is no bigger than the biggest
    interior column/row jump (designed joints such as concrete control joints sit on the edge)."""
    for m in _load(s)["materials"]:
        if m["per_quad"] and not m["name"].startswith("garage"):
            continue
        a = np.asarray(Image.open(TEX / s / m["file"]).convert("L"), dtype=float)
        for b in (a, a.T):
            cols = np.abs(np.diff(b, axis=1)).mean(axis=0)     # mean jump between neighbouring columns
            wrap = np.abs(b[:, 0] - b[:, -1]).mean()
            assert wrap <= cols.max() + 4, (m["name"], wrap, cols.max())


def test_generator_reproducible(tmp_path):
    make_tiles.build(str(tmp_path))
    # world is the generated union (make_world_set.py); stanford_ocm is cut from the cached dataset GLBs
    # (make_ocm_tiles.py, test_stanford_ocm_materials.py)
    for s in (s for s in SETS if s not in ("world", "stanford_ocm")):
        for m in _load(s)["materials"]:
            a = np.asarray(Image.open(tmp_path / s / m["file"]).convert("RGB"))
            b = np.asarray(Image.open(TEX / s / m["file"]).convert("RGB"))
            assert (a == b).all(), m["name"]


def test_world_set_is_the_union():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_world_set", TEX / "make_world_set.py")
    mw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mw)
    want = [(m["id"], m["name"], m["file"]) for m in mw.world_materials()]
    have = [(m["id"], m["name"], m["file"]) for m in _load("world")["materials"]]
    assert want == have
    assert (TEX.parent.parent / "data" / "textures" / "world.ptx").exists()
