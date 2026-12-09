"""tools/fidelity_score.py and tools/hillclimb.py: the numeric reference-vs-render score and the hillclimb
harness's pure parts (offline; synthetic images, no builds)."""
import io
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml
from PIL import Image

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import fidelity_score as fs  # noqa: E402
import hillclimb as hc  # noqa: E402


def scene(wall=(0.75, 0.68, 0.55), sky=(0.55, 0.72, 0.9), lawn=(0.35, 0.5, 0.22), wall_top=0.3, windows=True):
    """A synthetic 640x400 street view: sky, a facade with a window grid, a lawn and a path."""
    h, w = 400, 640
    img = np.zeros((h, w, 3))
    img[:] = sky
    top, hz = int(wall_top * h), int(0.6 * h)
    img[top:hz] = wall
    if windows:
        for y in range(top + 20, hz - 30, 45):
            for x in range(40, w - 40, 60):
                img[y:y + 25, x:x + 22] = (0.2, 0.24, 0.28)
    img[hz:] = lawn
    img[int(0.8 * h):, 260:380] = (0.62, 0.6, 0.57)
    return img


def test_identical_images_score_one():
    a = scene()
    r = fs.score_images(a, a)
    assert r["layout"] == pytest.approx(1.0)
    assert r["edges"] == pytest.approx(1.0)
    assert r["ssim"] == pytest.approx(1.0, abs=1e-6)
    assert r["colour"] > 0.98
    assert r["score"] > 0.98


def test_segmentation_finds_sky_vegetation_and_built():
    lab = fs.segment(fs.resize(scene(), fs.WORK))
    h = lab.shape[0]
    assert (lab[:int(0.2 * h)] == fs.SKY).mean() > 0.9
    assert (lab[int(0.85 * h):, :50] == fs.VEG).mean() > 0.9
    assert (lab[int(0.35 * h):int(0.5 * h)] == fs.BUILT).mean() > 0.9


def test_closer_wall_colour_scores_higher():
    ref = scene(wall=(0.62, 0.32, 0.25))                  # red brick
    right = scene(wall=(0.66, 0.36, 0.28))
    wrong = scene(wall=(0.75, 0.75, 0.73))                # pale grey
    assert fs.score_images(ref, right)["colour"] > fs.score_images(ref, wrong)["colour"]
    assert fs.score_images(ref, right)["score"] > fs.score_images(ref, wrong)["score"]


def test_missing_building_loses_layout_and_edges():
    ref = scene()
    empty = scene(wall_top=0.6, windows=False)            # no facade: sky down to the lawn
    r = fs.score_images(ref, empty)
    assert r["layout"] < 0.8 and r["edges"] < fs.score_images(ref, scene(wall_top=0.33))["edges"]


def test_multimodal_region_palette_distance():
    rng = np.random.default_rng(1)
    brick = np.tile([45.0, 25.0, 20.0], (300, 1)) + rng.normal(0, 1, (300, 3))
    slate = np.tile([40.0, 0.0, -3.0], (300, 1)) + rng.normal(0, 1, (300, 3))
    mix = np.concatenate([brick, slate])
    assert fs.palette_distance(fs.palette(mix), fs.palette(mix[::-1])) < 2
    assert fs.palette_distance(fs.palette(mix), fs.palette(slate)) > 5


def test_lab_round_trip_and_shift():
    for h in ("#C6B596", "#8E4E40", "#5E8040", "#D7D9D8"):
        lab = fs.rgb_to_lab(hc.hex_rgb(h)[None, None])[0, 0]
        assert hc.rgb_hex(hc.lab_to_rgb(lab)) == h
    redder = hc.shift_hex("#C6B596", (0, 10, 0))
    assert fs.rgb_to_lab(hc.hex_rgb(redder)[None, None])[0, 0][1] > fs.rgb_to_lab(hc.hex_rgb("#C6B596")[None, None])[0, 0][1] + 8


def test_ortho_identical_masks():
    rng = np.random.default_rng(0)
    h = w = 120
    kind = np.ones((h, w), np.int16)
    kind[20:60, 20:60] = 2                                # a building
    kind[70:110, 70:110] = 4                              # a tree crown
    rgb = np.zeros((h, w, 3)) + (0.4, 0.55, 0.25)
    rgb[20:60, 20:60] = 0.8
    rgb[70:110, 70:110] = (0.2, 0.35, 0.15)
    naip = np.zeros((h, w, 4), np.uint8)
    naip[..., :3] = (rgb * 255).astype(np.uint8) + rng.integers(0, 3, (h, w, 3)).astype(np.uint8)
    naip[..., 3] = 200                                     # NIR: vegetation everywhere ...
    naip[20:60, 20:60, 3] = 120                            # ... except the roof
    r = fs.score_ortho(naip, rgb, kind)
    assert r["building_iou"] > 0.8
    assert r["canopy_iou"] > 0.5
    assert r["canopy_share_naip"] > r["canopy_share_ours"] * 0.5


def test_naip_export_requests_square_degree_pixels(monkeypatch):
    """The ImageServer widens the extent unless pixels are square in degrees (the naip.py tiling bug)."""
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(req.full_url).query)
        seen.update(q)
        w, h = (int(v) for v in q["size"][0].split(","))
        buf = io.BytesIO()
        Image.fromarray(np.zeros((h, w, 4), np.uint8), "RGBA").save(buf, "TIFF")
        return Resp(buf.getvalue())

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    bbox = [-87.6785, 42.0510, -87.6725, 42.0550]
    a = fs.naip_export(bbox, 600)
    w, h = (int(v) for v in seen["size"][0].split(","))
    assert (bbox[2] - bbox[0]) / w == pytest.approx((bbox[3] - bbox[1]) / h, rel=0.01)
    assert a.shape == (h, w, 4)


def test_naip_grid_refuses_private_zones(monkeypatch, tmp_path):
    import worldcraft
    monkeypatch.setattr(worldcraft, "zone_row", lambda c: {"home": True})
    with pytest.raises(Exception):
        fs.naip_grid("northwestern", (-10, -10, 10, 10), cache_dir=tmp_path)


def test_parse_bench():
    out = ("| view (worst yaw) | old tri | GE ms | chk | new tri | GE ms | cells |\n|---|\n"
           "| spot 10,20 | 40000 | 80.0 | 9 | 9000 | 18.0 | 60 |\n"
           "| spot -5,7 | 41000 | 82.0 | 9 | 11000 | 22.5 | 61 |\n")
    assert hc.parse_bench(out) == (22.5, "spot -5,7")


def test_hfov_from_exif():
    assert hc.hfov_from_exif({"FocalLengthIn35mmFilm": 24}, 6000, 4000) == pytest.approx(73.7, abs=0.2)
    assert hc.hfov_from_exif({}, 6000, 4000) is None
    wide = hc.hfov_from_exif({"FocalLengthIn35mmFilm": 24}, 4000, 2000)    # 2:1 -> cropped to 1.6
    assert wide < 73.7


def test_diff_params():
    a = {"campus": {"wall_colour": "#111111", "wall_mix": [{"w": 1}, {"w": 2}]}, "x": 1}
    b = {"campus": {"wall_colour": "#222222", "wall_mix": [{"w": 1}, {"w": 3}]}, "x": 1}
    assert hc.diff_params(a, b) == {"campus.wall_colour": ["#111111", "#222222"], "campus.wall_mix.1.w": [2, 3]}


def test_content_check_on_tracked_and_broken_profiles():
    prof, camp = hc.load_base("northwestern")
    assert hc.content_check("northwestern", prof, camp) == []
    bad = json.loads(json.dumps(prof))
    bad["campus"]["wall_colour"] = "#XYZ"
    assert hc.content_check("northwestern", bad, camp)
    bad = json.loads(json.dumps(prof))
    bad["campus"]["tree_density_per_ha"] = -3
    assert hc.content_check("northwestern", bad, camp)


def test_guided_groups_move_toward_the_reference():
    prof, camp = hc.load_base("northwestern")
    views = [{"file": "01_street_x.jpg", "type": "street"}, {"file": "02_street_y.jpg", "type": "street"},
             {"file": "90_ortho_core.png", "type": "ortho"}]
    street = {"lab_ref": {"built": [60, 20, 20]}, "lab_ours": {"built": [60, 2, 12]}, "areas_ref": {"built": 0.4}}
    results = {"01_street_x": street, "02_street_y": street,
               "90_ortho_core": {"canopy_share_naip": 0.30, "canopy_share_ours": 0.08,
                                 "roof_lab_naip": [70, 0, 4], "roof_lab_ours": [70, 0, 4]}}
    ctx = {"results": results, "views": views, "step": 0.7, "has_lidar": False}
    (label, p, _), = hc.g_walls(prof, camp, ctx)
    old = fs.rgb_to_lab(hc.hex_rgb(hc.effective_style(prof)["wall_colour"])[None, None])[0, 0]
    new = fs.rgb_to_lab(hc.hex_rgb(p["campus"]["wall_colour"])[None, None])[0, 0]
    assert new[1] > old[1] + 4                               # redder, toward the reference brick
    assert np.linalg.norm(new - old) <= hc.WALL_MAX_STEP + 1    # bounded step
    one = dict(ctx, views=views[:1] + views[2:])
    assert hc.g_walls(prof, camp, one) == []                 # a single photo never moves a material
    (label, p, _), = hc.g_trees(prof, camp, ctx)
    assert p["campus"]["tree_density_per_ha"] > hc.effective_style(prof)["tree_density_per_ha"]
    assert hc.g_roofs(prof, camp, ctx) == []                 # roofs already match NAIP
    for g in hc.KNOB_GROUPS.values():                        # every proposal stays within the content rules
        for _, p, c in g(prof, camp, ctx):
            assert hc.content_check("northwestern", p, c) == [], g.__name__


def test_campus_style_dir_env(tmp_path):
    import subprocess
    code = "import campus_config; print(campus_config.STYLE_PROFILES)"
    out = subprocess.run([sys.executable, "-c", code], cwd=TOOLS, capture_output=True, text=True,
                         env={"PN_CAMPUS_STYLE_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}).stdout.strip()
    assert out == str(tmp_path)


def test_occlusion_flag_catches_a_tree_hiding_the_building():
    views = [{"file": "01_street_x.jpg", "type": "street"}]
    ref = scene()
    clear = fs.score_images(ref, scene())
    hidden_img = scene()
    hidden_img[60:260, 160:480] = (0.22, 0.4, 0.15)          # a big crown over the facade
    hidden = fs.score_images(ref, hidden_img)
    assert hc.occlusion_flags({"01_street_x": clear}, {"01_street_x": hidden}, views) == ["tree_hides_building:01_street_x"]
    assert hc.occlusion_flags({"01_street_x": clear}, {"01_street_x": clear}, views) == []


def test_commons_get_backs_off_at_least_60s_on_429(monkeypatch):
    import urllib.error
    import urllib.request
    calls, sleeps = [], []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        calls.append(req.get_header("User-agent"))
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "Too many requests", {}, None)
        return Resp(b"ok")

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(hc.time, "sleep", sleeps.append)
    assert hc.commons_get("https://commons.wikimedia.org/w/api.php?x=1") == b"ok"
    assert max(sleeps) >= 60 and "psp-nav" in calls[0]


def test_ge_limit_uses_the_worse_of_live_and_baseline():
    import hillclimb as hc
    base = [{"group": "baseline", "guards": {"ge_ms": 35.8}}]
    assert hc.ge_limit_for(35.4, base) == 36.1           # builder drift: baseline rebuild is slower than live
    assert hc.ge_limit_for(35.4, []) == 35.7
    assert hc.ge_limit_for(22.0, [{"group": "baseline", "guards": {"ge_ms": 23.5}}]) == hc.GE_LIMIT
    assert hc.ge_limit_for(22.0, [{"group": "baseline", "guards": {"ge_ms": 25.0}}]) == hc.GE_LIMIT  # live meets 24: hard
