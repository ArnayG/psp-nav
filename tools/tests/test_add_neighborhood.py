"""Offline end-to-end coverage for the neighbourhood pipeline."""
from io import BytesIO
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest
import tifffile
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import add_neighborhood as neighborhood
import fetch_dem
import pnfmt
import style_profile


ADDRESS = "100 Example St, Exampleton, IN"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def network(*args, **kwargs):
        pytest.fail("fixture unexpectedly attempted a network request")

    monkeypatch.setattr(neighborhood.requests, "get", network)
    cache = tmp_path / "tools/cache"
    cache.mkdir(parents=True)
    xml = """<osm version="0.6" generator="pytest">
      <node id="1" lat="40.0000" lon="-86.0020"/>
      <node id="2" lat="40.0000" lon="-86.0010"/>
      <node id="3" lat="40.0000" lon="-86.0000"/>
      <node id="4" lat="40.0000" lon="-85.9990"/>
      <node id="5" lat="40.0000" lon="-85.9980"/>
      <node id="6" lat="40.00015" lon="-86.00008"/>
      <node id="7" lat="40.00015" lon="-85.99992"/>
      <node id="8" lat="40.00025" lon="-85.99992"/>
      <node id="9" lat="40.00025" lon="-86.00008"/>
      <way id="10">
        <nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="5"/>
        <tag k="highway" v="residential"/><tag k="name" v="Example Street"/>
      </way>
      <way id="11">
        <nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="6"/>
        <tag k="building" v="house"/><tag k="addr:housenumber" v="100"/>
        <tag k="addr:street" v="Example Street"/><tag k="addr:city" v="Exampleton"/>
        <tag k="start_date" v="1964"/><tag k="building:levels" v="1"/>
      </way>
    </osm>"""
    source = cache / "synthetic.osm"
    source.write_text(xml)
    neighborhood.oc._clip_pbf(source, (-87, 39, -85, 41), cache / "indiana-latest.osm.pbf")
    public_config = tmp_path / "tools/regions.yaml"
    public_config.write_text("# Keep this comment\nregions:\n  original: {name: Public region}\nzones:\n  original: {name: Public zone}\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/manifest.json").write_text('{"format":1,"regions":["original"],"zones":["original"]}\n')

    def local_dem(zone_id, bbox, *, paths, tile_dir):
        assert tile_dir == cache / "dem3dep"
        image = np.full((48, 48), 101, dtype=np.float32)
        tifffile.imwrite(paths[0], image)
        paths[1].write_text(json.dumps({"bbox": bbox}))
        return paths

    monkeypatch.setattr(fetch_dem, "fetch_from_tiles", local_dem)
    return tmp_path


@pytest.fixture
def facade():
    image = Image.new("RGB", (640, 400), "#95bcdf")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 288, 640, 400), fill="#427836")
    draw.polygon([(105, 177), (270, 82), (532, 176)], fill="#554a45")
    draw.rectangle((110, 177, 530, 290), fill="#c9bba3")
    draw.rectangle((110, 252, 530, 290), fill="#985a42")
    draw.rectangle((199, 203, 252, 224), fill="#f4f1ea")
    return image


def run(repo, *argv):
    pipeline = neighborhood.Pipeline(neighborhood.parse_args(["--id", "example", *argv]), repo)
    pipeline.run()
    return pipeline


def test_stages_cache_and_resume(repo, facade, capsys):
    p = run(repo, ADDRESS, "--radius-mi", "0.07", "--streetview", "api", "--stage", "streetview")
    assert p.place_dir == repo / "private/places/example"
    assert p.data == repo / "data/private"
    place = neighborhood.read_yaml(p.place_path)
    assert place["state"] == "IN"
    assert place["footprint"]["type"] == "Polygon"
    assert ADDRESS not in p.place_path.read_text()
    points = neighborhood.read_yaml(p.views_path)
    assert sum(point["target"] for point in points) == 4
    for first, second in zip(points[4::2], points[5::2]):
        assert (first["heading"] - second["heading"]) % 360 == pytest.approx(180)
    todo = p.todo.read_text()
    assert "https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=" in todo
    assert f'{points[0]["id"]}.jpg' in todo
    before = p.views_path.stat().st_mtime_ns

    run(repo, "--stage", "style")
    assert neighborhood.read_yaml(p.profile_path)["source_profile"] == "midwest_postwar_ranch"
    p.profile_path.unlink()
    run(repo, "--stage", "style")
    facade.save(p.private_place / "streetview" / f'{points[0]["id"]}.jpg')
    run(repo, "--stage", "style")
    assert p.views_path.stat().st_mtime_ns == before
    result = capsys.readouterr()
    assert "geocode cached" in result.out
    assert "osm cached" in result.out
    assert "streetview cached" in result.out
    assert result.out.count("style running") == 3
    assert ADDRESS not in result.out + result.err
    assert not (repo / "tools/places").exists()


def test_profile_fit_weights(facade):
    base = style_profile.load_profile()
    fit = style_profile.fit_profile([facade], base)
    for key in ("brick", "siding", "stucco", "roof", "shutters"):
        palette = fit["materials"][key]
        assert sum(weight for _, weight in palette) == pytest.approx(1)
        assert all(weight >= 0 and (color.startswith("#") or color == "none") for color, weight in palette)
    assert fit["materials"]["roof"][0][0] == "#554a45"
    one = style_profile.sample_house(fit, 42)          # main's API: (profile, seed) -> rgb colours
    assert repr(one) == repr(style_profile.sample_house(fit, 42))
    assert one["roof"] in style_profile.ROOFS
    assert len(one["roof_col"]) == 3 and all(0 <= v <= 1 for v in one["roof_col"])
    assert style_profile.fit_profile([], base) == base


def test_private_build_and_preview(repo, facade, monkeypatch, capsys):
    config = repo / "tools/regions.yaml"
    manifest = repo / "data/manifest.json"
    public_config, public_manifest = config.read_bytes(), manifest.read_bytes()
    p = run(repo, ADDRESS, "--radius-mi", "0.12", "--streetview", "browser", "--stage", "streetview")
    points = neighborhood.read_yaml(p.views_path)
    facade.save(p.private_place / "streetview" / f'{points[0]["id"]}.jpg')
    p = run(repo, "--stage", "build")
    overlay = yaml.safe_load((repo / "private/regions.yaml").read_text())
    zone = overlay["zones"]["example"]
    assert zone["style"] == "midwest_suburb"
    assert zone["region"] == "example" and zone["category"] == "home"
    assert zone["origin"] == zone["home"]
    assert overlay["regions"]["example"]["source"] == "pbf"
    assert overlay["regions"]["example"]["bbox"] == zone["bbox"]
    assert config.read_bytes() == public_config
    assert manifest.read_bytes() == public_manifest
    assert not (repo / "data/zones/example").exists()
    assert json.loads((p.data / "manifest.json").read_text()) == {"format": 1, "regions": ["example"], "zones": ["example"]}
    tiles, _, chunks, _, _, route = p.build_paths(p.data)
    assert pnfmt.read_pak(tiles)[0] == pnfmt.PAK_KIND_TILES
    assert pnfmt.read_pak(chunks)[0] == pnfmt.PAK_KIND_CHUNKS
    assert "<trkpt" in route.read_text()
    assert neighborhood.read_yaml(p.budget_path)["attempts"][-1]["chunks_bytes"] == chunks.stat().st_size

    # Exercise a real over-budget retry against the same tiny extract.
    total = tiles.stat().st_size + chunks.stat().st_size
    monkeypatch.setattr(neighborhood, "PAK_LIMIT", total * 3 // 4)
    p = run(repo, "--stage", "preview")
    attempts = neighborhood.read_yaml(p.budget_path)["attempts"]
    assert len(attempts) > 1
    assert attempts[-1]["chunks_bytes"] + attempts[-1]["tiles_bytes"] <= neighborhood.PAK_LIMIT
    scores = neighborhood.read_yaml(p.compare / "scores.yaml")
    with Image.open(p.compare / scores[0]["image"]) as result:
        assert result.size == (1280, 400)
    assert scores[0]["score"] is not None
    capsys.readouterr()
    run(repo, "--stage", "preview")
    assert "build cached" in capsys.readouterr().out
    assert config.read_bytes() == public_config


def test_public_configs_preserve_existing_entries(repo):
    config = repo / "tools/regions.yaml"
    initial = config.read_text()
    p = run(repo, ADDRESS, "--public", "--radius-mi", "0.07", "--streetview", "off", "--stage", "build")
    assert p.place_dir == repo / "tools/places/example"
    assert p.data == repo / "data"
    edited = config.read_text()
    for line in initial.splitlines():
        assert line in edited.splitlines()
    assert neighborhood.read_yaml(config)["zones"]["original"] == {"name": "Public zone"}
    assert not (repo / "private/regions.yaml").exists()


def test_api_checks_metadata_and_dedupes_panoramas(tmp_path, facade, monkeypatch):
    image = BytesIO()
    facade.save(image, format="JPEG")
    calls = []
    panoramas = iter([{"status": "ZERO_RESULTS"}, {"status": "OK", "pano_id": "same"},
                      {"status": "OK", "pano_id": "same"}])

    class Response:
        content = image.getvalue()

        def raise_for_status(self):
            pass

        def json(self):
            return next(panoramas)

    def get(url, *, params, timeout):
        calls.append((url, params))
        return Response()

    monkeypatch.setattr(neighborhood.requests, "get", get)
    points = [{"id": f"view_{i}", "lat": 40, "lon": -86, "heading": heading}
              for i, heading in enumerate((0, 90, 270))]
    neighborhood.fetch_photos(points, tmp_path, "fixture")
    assert [url.endswith("/metadata") for url, _ in calls] == [True, True, False, True]
    assert calls[2][1]["size"] == "640x400"
    assert calls[2][1]["heading"] == 90 and calls[2][1]["fov"] == 90
    assert [p.name for p in tmp_path.glob("*.jpg")] == ["view_1.jpg"]
    calls.clear()
    neighborhood.fetch_photos(points, tmp_path, "fixture")
    assert not calls
