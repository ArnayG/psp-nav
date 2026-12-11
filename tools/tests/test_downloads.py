"""Offline coverage for map download recovery paths."""

import io
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
import requests
import tifffile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_universities_zones as universities
import downloads
import fetch_dem
import osm_common
import overpass
import university_dem
import zone_osm


MIRRORS = overpass.ENDPOINTS


@pytest.fixture(autouse=True)
def _live_overpass(monkeypatch):
    """These tests drive the Overpass client itself against fake sessions, so it must be allowed to 'download'."""
    monkeypatch.setenv(overpass.LIVE_FLAG, "1")


def test_live_overpass_is_off_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv(overpass.LIVE_FLAG)
    calls = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: calls.append(a))
    with pytest.raises(overpass.LiveOverpassDisabled, match="live Overpass request refused"):
        overpass.CLIENT.download("query", tmp_path / "x.osm", headers={}, log=lambda _: None)
    assert not calls and not overpass.live_allowed({}) and overpass.live_allowed({overpass.LIVE_FLAG: "1"})
EMPTY_XML = b'<osm version="0.6"/>'
BBOX = (0, 0, 4, 2)


class Reply:
    def __init__(self, status=200, body=b"", headers=None, interrupted=False):
        self.status_code = status
        self.body = body
        self.headers = headers or {}
        self.interrupted = interrupted

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size):
        yield self.body
        if self.interrupted:
            raise requests.exceptions.ChunkedEncodingError("interrupted")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected network request")

    monkeypatch.setattr(requests.sessions.Session, "request", unexpected)
    monkeypatch.setattr(downloads, "_RETRY_AT", {})
    monkeypatch.setattr(overpass, "CLIENT", overpass.Overpass())


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    waits = []

    def sleep(delay):
        waits.append(delay)
        now[0] += delay

    monkeypatch.setattr(downloads.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(downloads.time, "sleep", sleep)
    monkeypatch.setattr(downloads.time, "time", lambda: 1_700_000_000 + now[0])
    monkeypatch.setattr(downloads.random, "uniform", lambda low, high: (low + high) / 2)
    return now, waits


def test_backoff_jitter_and_retry_after(tmp_path, monkeypatch, clock):
    _, waits = clock
    replies = iter([Reply(504), Reply(503), Reply(429, headers={
        "Retry-After": "Tue, 14 Nov 2023 22:13:27 GMT",
    }), Reply(body=b"complete")])
    monkeypatch.setattr(requests, "get", lambda *a, **kw: next(replies))
    out = tmp_path / "download"
    downloads.download_file("https://example.invalid", out, headers={}, timeout=1, attempts=4)
    assert out.read_bytes() == b"complete"
    assert waits == pytest.approx([0.75, 1.5, 4.75])


def test_mirror_rotation_and_cooldown(tmp_path, monkeypatch, clock):
    now, _ = clock
    monkeypatch.setattr(overpass, "CLIENT", overpass.Overpass(MIRRORS[:3]))     # the rotation is for three mirrors
    calls = []
    replies = iter([Reply(429, headers={"Retry-After": "90"}), Reply(504, headers={"Retry-After": "60"}),
                    Reply(body=EMPTY_XML), Reply(body=EMPTY_XML), Reply(503), Reply(body=EMPTY_XML)])

    def post(url, **kwargs):
        calls.append((url, now[0]))
        return next(replies)

    monkeypatch.setattr(requests, "post", post)
    out = tmp_path / "osm"
    for _ in range(3):
        osm_common._download_overpass("query", out)
    assert [url for url, _ in calls] == [*MIRRORS[:3], MIRRORS[2], MIRRORS[2], MIRRORS[1]]
    assert calls[-1][1] >= 60
    assert all(url != MIRRORS[0] or at == 0 for url, at in calls)
    assert overpass.CLIENT.health[MIRRORS[2]].score > overpass.CLIENT.health[MIRRORS[0]].score


@pytest.mark.parametrize(("body", "json_output"), [
    (b"<html><body>runtime error: open64 osm3s_osm_base</body></html>", False),
    (b"runtime error: open64 osm3s_osm_base", True),
    (b"<html><body>Service unavailable</body></html>", False),
    (b"Service unavailable", True),
    (b'{"message": "Service unavailable"}', True),
    (b"<osm><error>Runtime Error: database unavailable</error></osm>", False),
    (b'{"elements": [], "error": "Runtime Error: database unavailable"}', True),
    (b"<osm><remark>Runtime Error: database unavailable</remark></osm>", False),
    (b'{"elements": [], "remark": "Runtime Error: database unavailable"}', True),
    (b"<osm><node lat='0' lon='0'/></osm>", False),
    (b"<osm><way id='bad'/></osm>", False),
    (b'{"elements": [null]}', True),
    (b'{"elements": [{"type": "node"}]}', True),
    (b'{"elements": [{"type": "node", "id": true}]}', True),
    (b'{"elements": [{"type": "unexpected", "id": 17}]}', True),
])
def test_http_200_error_penalizes_mirror_without_caching(tmp_path, monkeypatch, clock, body, json_output):
    out = tmp_path / "osm"
    valid = b'{"elements": []}' if json_output else EMPTY_XML
    calls = []

    class ChunkedReply(Reply):
        def iter_content(self, chunk_size):
            # Break the error phrase across chunks regardless of its position.
            for index in range(0, len(self.body), 5):
                yield self.body[index:index + 5]

    def post(url, **kwargs):
        calls.append(url)
        assert not out.exists()
        return ChunkedReply(body=body if url == MIRRORS[0] else valid)

    monkeypatch.setattr(requests, "post", post)
    overpass.CLIENT.download("query", out, headers={}, log=lambda _: None, json_output=json_output)

    assert calls == list(MIRRORS[:2])
    failed_mirror = overpass.CLIENT.health[MIRRORS[0]]
    assert failed_mirror.score < 0
    assert failed_mirror.ready_at > clock[0][0]
    assert out.read_bytes() == valid
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize(("body", "json_output"), [
    (b'<osm><node id="1" lat="0" lon="0"><tag k="name" v="Runtime Error Cafe"/></node></osm>', False),
    (b'{"elements": [{"type": "node", "id": 1, "tags": {"name": "Runtime Error Cafe"}}]}', True),
])
def test_overpass_feature_name_is_not_a_diagnostic(tmp_path, monkeypatch, clock, body, json_output):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: calls.append(url) or Reply(body=body))
    out = tmp_path / "osm"
    overpass.CLIENT.download("query", out, headers={}, log=lambda _: None, json_output=json_output)
    assert calls == [MIRRORS[0]] and out.read_bytes() == body


def test_split_child_uses_ready_alternate(tmp_path, monkeypatch, clock):
    calls = []

    def post(url, data, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return Reply(504, headers={"Retry-After": "60"})
        return Reply(body=EMPTY_XML)

    monkeypatch.setattr(requests, "post", post)
    query = str
    out = tmp_path / "osm"
    overpass.CLIENT.download(query(BBOX), out, headers={}, log=lambda _: None, bbox=BBOX, query_for_bbox=query)
    assert calls == [MIRRORS[0], MIRRORS[1], MIRRORS[1]]
    assert not clock[1]
    assert ET.parse(out).getroot().tag == "osm"


@pytest.mark.parametrize("status", [502, 504])
def test_xml_split_merge_and_legacy_cache_key(tmp_path, monkeypatch, clock, status):
    monkeypatch.setattr(osm_common, "CACHE", tmp_path)
    requested = []

    def post(url, data, **kwargs):
        bounds = tuple(map(float, re.search(r"\(([0-9.,]+)\)", data["data"])[1].split(",")))
        assert url == MIRRORS[0]
        requested.append(bounds)
        if bounds == (0, 0, 2, 4):
            return Reply(status)
        left = bounds == (0, 0, 2, 2)
        body = ('<node id="1" lat="0" lon="0" version="1"/>'
                '<way id="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="path"/></way>'
                '<relation id="1"><member type="way" ref="1" role="outer"/></relation>') if left else (
                    '<node id="1" lat="0" lon="0.5" version="2"/><node id="2" lat="0" lon="3"/>')
        return Reply(body=f'<osm version="0.6">{body}</osm>'.encode())

    monkeypatch.setattr(requests, "post", post)
    out = osm_common.fetch_bbox(BBOX)
    assert out.name == f"bbox_{osm_common._bbox_tag(BBOX)}.osm"
    assert requested == [(0, 0, 2, 4), (0, 0, 2, 2), (0, 2, 2, 4)]
    root = ET.parse(out).getroot()
    assert [(obj.tag, obj.attrib["id"]) for obj in root] == [
        ("node", "1"), ("node", "2"), ("way", "1"), ("relation", "1"),
    ]
    assert root[0].attrib["version"] == "2"
    assert len(osm_common.load_osm(out).lines) == 1
    assert osm_common.fetch_bbox(BBOX) == out
    assert len(requested) == 3


@pytest.mark.parametrize("status", [502, 504])
@pytest.mark.parametrize("fail_at_floor", [False, True])
def test_gateway_errors_split_recursively_to_minimum_tile_size(tmp_path, monkeypatch, clock, status, fail_at_floor):
    bbox = (0, 0, 0.036, 0.0025)
    requested = []
    leaves = []

    def post(url, data, **kwargs):
        bounds = tuple(map(float, data["data"].split(",")))
        w, _, e, _ = bounds
        width = (e - w) * 111320
        requested.append((url, bounds))
        assert width >= 250
        if width >= 500:
            return Reply(status)
        leaves.append((url, bounds))
        if fail_at_floor and url == MIRRORS[0]:
            return Reply(status)
        return Reply(body=EMPTY_XML)

    def query(bounds):
        return ",".join(map(str, bounds))

    monkeypatch.setattr(requests, "post", post)
    out = tmp_path / "osm"
    overpass.CLIENT.download(query(bbox), out, headers={}, log=lambda _: None,
                             bbox=bbox, query_for_bbox=query)

    assert requested[0] == (MIRRORS[0], bbox)
    successful_leaves = []
    for index in range(16):
        tile = (round(index * 0.00225, 6), 0, round((index + 1) * 0.00225, 6), 0.0025)
        if fail_at_floor and index == 0:
            successful_leaves.append((MIRRORS[0], tile))
        successful_leaves.append((MIRRORS[int(fail_at_floor)], tile))
    assert leaves == successful_leaves
    assert len(requested) == 15 + len(leaves)
    assert ET.parse(out).getroot().tag == "osm"


def test_json_split_from_overpass_runtime_remark(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(zone_osm, "CACHE", tmp_path)

    def post(url, data, **kwargs):
        query = data["data"]
        if zone_osm._query(BBOX) == query:
            return Reply(body=b'{"elements": [], "remark": "runtime error: Query timed out"}')
        left = zone_osm._query((0, 0, 2.0, 2)) == query
        return Reply(body=json.dumps({"elements": [
            {"type": "node", "id": 5},
            {"type": "way", "id": 1 if left else 2, "geometry": [{"lat": 1, "lon": 2}]},
        ]}).encode())

    monkeypatch.setattr(requests, "post", post)
    result = zone_osm.fetch_raw("sample", BBOX)
    assert [(element["type"], element["id"]) for element in result["elements"]] == [
        ("node", 5), ("way", 1), ("way", 2),
    ]
    assert (tmp_path / "osm_zone_sample.json").is_file()


def test_furniture_caches_only_clean_merged_leaves(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(zone_osm, "CACHE", tmp_path)
    client = overpass.Overpass(MIRRORS[:1])
    monkeypatch.setattr(overpass, "CLIENT", client)
    calls = []

    def post(url, data, **kwargs):
        query = data["data"]
        calls.append(query)
        parent = query == zone_osm._furniture_query(BBOX)
        ident = 99 if parent else len(calls)
        payload = {"elements": [{"type": "node", "id": ident, "lat": 1.0, "lon": 2.0}]}
        if parent:
            payload["remark"] = "runtime error: Query timed out"
        return Reply(body=json.dumps(payload).encode())

    monkeypatch.setattr(requests, "post", post)
    result = zone_osm.load_nodes("test", BBOX)
    assert [n["id"] for n in result] == [2, 3]
    cached, = tmp_path.glob("*.json")
    published = json.loads(cached.read_text())
    assert "remark" not in published and [n["id"] for n in published["elements"]] == [2, 3]
    assert zone_osm.load_nodes("test", BBOX) == result
    assert len(calls) == 3
    zone_osm.load_nodes("test", (4, 0, 8, 2))
    assert len(calls) == 4 and len(list(tmp_path.glob("*.json"))) == 2


def test_furniture_adopts_clean_legacy_cache_only(tmp_path, monkeypatch, clock):
    """Offline builds keep a pre-review-5 furniture cache that validates; a partial one is fetched again."""
    monkeypatch.setattr(zone_osm, "CACHE", tmp_path)
    monkeypatch.setattr(overpass, "CLIENT", overpass.Overpass(MIRRORS[:1]))
    calls = []
    fresh = {"elements": [{"type": "node", "id": 7, "lat": 1.0, "lon": 2.0}]}
    monkeypatch.setattr(requests, "post", lambda url, **kw: calls.append(url) or Reply(body=json.dumps(fresh).encode()))
    legacy = tmp_path / "osm_zone_test_nodes.json"
    legacy.write_text(json.dumps({"elements": [{"type": "node", "id": 5, "lat": 1.0, "lon": 2.0}]}))
    assert [n["id"] for n in zone_osm.load_nodes("test", BBOX)] == [5] and not calls
    for cached in tmp_path.glob("osm_zone_test_nodes_*.json"):
        cached.unlink()
    legacy.write_text(json.dumps({"remark": "runtime error: Query timed out", "elements": [
        {"type": "node", "id": 5, "lat": 1.0, "lon": 2.0}]}))
    assert [n["id"] for n in zone_osm.load_nodes("test", BBOX)] == [7] and len(calls) == 1


def test_zone_dem_keeps_matching_legacy_pair(tmp_path, monkeypatch):
    """A DEM pair from before request records stays in use while it covers the request (no refetch)."""
    zone = {"bbox": [-5.3, 52.4, -5.299, 52.401]}
    monkeypatch.setattr(fetch_dem, "CACHE", tmp_path)
    monkeypatch.setattr(fetch_dem, "load_zone", lambda zone_id: zone)
    exports = []
    monkeypatch.setattr(fetch_dem, "fetch_export", lambda bbox, res_m, **kw: exports.append(res_m) or np.ones((3, 4), np.float32))
    tif, meta = map(Path, fetch_dem.dem_paths("sample"))
    request = fetch_dem._dem_request("sample", 2.0)
    tifffile.imwrite(tif, np.full((3, 4), 5, np.float32))
    meta.write_text(json.dumps({"bbox": request["bbox"], "width": 4, "height": 3, "res_m": 2.0,
                                "source": "USGS 3DEP Bare Earth DEM (exportImage)"}))
    fetch_dem.fetch("sample")
    assert not exports and np.all(fetch_dem.Dem("sample").a == 5)
    fetch_dem.fetch("sample", 4)                                  # another resolution: refetched
    assert exports == [4]
    meta.write_text(json.dumps({"bbox": request["bbox"], "width": 4, "height": 3, "res_m": 2.0,
                                "source": "USGS 3DEP Bare Earth DEM (exportImage)"}))
    zone["bbox"] = [-5.2, 52.4, -5.199, 52.401]                   # moved zone: the legacy box no longer covers it
    fetch_dem.fetch("sample")
    assert exports == [4, 2.0]


def test_failed_refresh_preserves_cache_and_query_marker(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(osm_common, "CACHE", tmp_path)
    out = tmp_path / "sample.osm"
    marker = tmp_path / "sample.osm.query"
    out.write_bytes(EMPTY_XML)
    marker.write_text(osm_common.overpass_query(BBOX))

    def post(url, data, **kwargs):
        assert out.read_bytes() == EMPTY_XML
        if data["data"] == osm_common.overpass_query((0, 0, 2, 2)):
            return Reply(body=EMPTY_XML)
        if data["data"] == osm_common.overpass_query(BBOX):
            return Reply(504)
        return Reply(body=b'<osm version="0.6"><node')

    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(downloads.DownloadError):
        osm_common.fetch_bbox(BBOX, name="sample", force=True)
    assert out.read_bytes() == EMPTY_XML
    assert marker.read_text() == osm_common.overpass_query(BBOX)
    assert {p.name for p in tmp_path.iterdir()} == {"sample.osm", "sample.osm.query", "sample.osm.lock"}


def _tiff_bytes():
    data = io.BytesIO()
    tifffile.imwrite(data, np.full((4, 4), 21, dtype=np.float32), extratags=[
        (33550, 'd', 3, (0.25, 0.25, 0), False),
        (33922, 'd', 6, (0, 0, 0, -6, 53, 0), False),
    ])
    return data.getvalue()


@pytest.mark.parametrize("resume_status", [200, 206, 416])
def test_dem_partial_resume_across_download_calls(tmp_path, monkeypatch, clock, resume_status):
    tile = _tiff_bytes()
    etag = '"v1"'
    path = tmp_path / "dem.tif"
    path.write_bytes(b"old")
    base = {"headers": {}, "timeout": 1, "validate": fetch_dem.validate_geotiff, "force": True}
    url = "https://example.invalid/dem"
    cutoff = 128

    def broken(url, headers, **kwargs):
        assert "Range" not in headers
        return Reply(body=tile[:cutoff], headers={"ETag": etag, "Content-Length": str(len(tile))}, interrupted=True)

    monkeypatch.setattr(requests, "get", broken)
    with pytest.raises(downloads.DownloadError):
        downloads.download_file(url, path, attempts=1, **base)
    assert path.read_bytes() == b"old"
    assert path.with_suffix(".tif.part").read_bytes() == tile[:cutoff]

    calls = []

    def recovered(url, headers, **kwargs):
        calls.append(headers)
        assert path.read_bytes() == b"old"
        if len(calls) > 1 or resume_status == 200:
            return Reply(body=tile, headers={"ETag": '"v2"', "Content-Length": str(len(tile))})
        if resume_status == 416:
            return Reply(416)
        return Reply(206, tile[cutoff:], {"ETag": etag, "Content-Range": f"bytes {cutoff}-{len(tile)-1}/{len(tile)}"})

    monkeypatch.setattr(requests, "get", recovered)
    downloads.download_file(url, path, **base)
    assert calls[0]["Range"] == f"bytes={cutoff}-" and calls[0]["If-Range"] == etag
    if resume_status == 416:
        assert "Range" not in calls[1]
    assert path.read_bytes() == tile
    assert not path.with_suffix(".tif.part").exists()


def test_dem_timeout_fallback_in_both_pipelines(tmp_path, monkeypatch, clock):
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        if url.startswith(university_dem.GLO30):
            return Reply(body=_tiff_bytes())
        raise requests.ReadTimeout("timed out")

    monkeypatch.setattr(requests, "get", get)
    bbox = (-5.3, 52.4, -5.299, 52.401)
    cache = tmp_path / "dem"
    dem = university_dem.load_dem("sample", bbox, "US", cache)
    assert dem.source == university_dem.COPERNICUS_SOURCE
    assert calls[:3] == [fetch_dem.URL] * 3 and calls[3].startswith(university_dem.GLO30)
    calls.clear()
    paths = (tmp_path / "dem.tif", tmp_path / "dem.json")
    fetch_dem.fetch_from_tiles("sample", bbox, paths=paths, tile_dir=tmp_path / "dem3dep")
    assert len(calls) == 3 and all(url.startswith("https://prd-tnm.s3.amazonaws.com/") for url in calls)
    assert json.loads(paths[1].read_text())["source"] == university_dem.COPERNICUS_SOURCE
    assert float(fetch_dem.Dem("sample", paths=paths).sample(52.4005, -5.2995)) == pytest.approx(21)


def test_3dep_export_reuses_campus_cache_key(tmp_path, monkeypatch, clock):
    calls = []

    def get(url, params, **kwargs):
        calls.append(url)
        width, height = map(int, params["size"].split(","))
        data = io.BytesIO()
        tifffile.imwrite(data, np.full((height, width), 12, dtype=np.float32))
        body = data.getvalue()
        return Reply(body=body, headers={"Content-Length": str(len(body))})

    monkeypatch.setattr(requests, "get", get)
    bbox = (-5.3, 52.4, -5.299, 52.401)
    for _ in range(2):
        dem = university_dem.load_dem("sample", bbox, "US", tmp_path)
        assert float(dem.sample(52.4005, -5.2995)) == pytest.approx(12)
    assert calls == [fetch_dem.URL]
    assert (tmp_path / f"3dep_sample_{osm_common._bbox_tag(bbox)}.tif").is_file()


def test_zone_dem_cache_tracks_request_and_recovers_corrupt_tiff(tmp_path, monkeypatch):
    zone = {"bbox": [-5.3, 52.4, -5.299, 52.401]}
    monkeypatch.setattr(fetch_dem, "CACHE", tmp_path)
    monkeypatch.setattr(fetch_dem, "load_zone", lambda zone_id: zone)
    exports = []

    def export(bbox, res_m, **kwargs):
        exports.append((bbox, res_m))
        return np.full((3, 4), len(exports), dtype=np.float32)

    monkeypatch.setattr(fetch_dem, "fetch_export", export)
    tif, meta = map(Path, fetch_dem.fetch("sample"))
    assert json.loads(meta.read_text())["request"]["bbox"] != json.loads(meta.read_text())["bbox"]
    fetch_dem.fetch("sample")
    assert len(exports) == 1
    zone["bbox"] = [-5.2, 52.4, -5.199, 52.401]
    fetch_dem.fetch("sample")
    assert len(exports) == 2 and exports[1][0] != exports[0][0]
    fetch_dem.fetch("sample", 4)
    assert len(exports) == 3 and exports[2] == (exports[1][0], 4)
    tif.write_bytes(tif.read_bytes()[:-20])
    dem = fetch_dem.Dem("sample")
    assert len(exports) == 4 and np.all(dem.a == 4)
    fetch_dem.fetch("sample", 4)
    assert len(exports) == 4

    zone["dem_source"] = "tiles"
    monkeypatch.setattr(fetch_dem, "_read_tile", lambda path: (np.ones((100, 100)), -6, 53, .01, .01))
    monkeypatch.setattr(fetch_dem, "fetch_tile", lambda name, **kwargs: name)
    fetch_dem.fetch("sample", 4)
    assert json.loads(meta.read_text())["request"]["source"] == "tiles"
    assert np.all(fetch_dem.Dem("sample").a == 1)


def test_retry_failed_only_and_keeps_failures_outside_partial_run(tmp_path, monkeypatch, capsys):
    config = tmp_path / "universities.yaml"
    config.write_text(json.dumps({"universities": [{"id": uid} for uid in ("alpha", "bravo", "charlie")]}))
    monkeypatch.setattr(universities, "UNIVERSITIES", config)
    monkeypatch.setattr(universities.campus_config, "campus_row", lambda row, directory: row)
    monkeypatch.setattr(universities, "publish_indexes", lambda *a: None)
    monkeypatch.setattr(universities, "publish_staged", lambda *a: None)
    monkeypatch.setattr(universities, "campus_pack_totals", lambda *a: {"available": 0, "total_pak_bytes": 0})
    calls = []
    failure = {"bravo", "charlie"}

    original_preflight = universities.pending_fingerprint

    def preflight(row, *args, force, **kwargs):
        calls.append((row["id"], force))
        return original_preflight(row, *args, force=force, **kwargs)

    def build(row, *args, **kwargs):
        uid = row["id"]
        if uid in failure:
            if uid == "charlie":
                return "flat", True, uid
            raise downloads.DownloadError("download unavailable")
        return "3DEP", False, uid

    monkeypatch.setattr(universities, "pending_fingerprint", preflight)
    monkeypatch.setattr(universities, "build_one", build)
    path = tmp_path / "cache" / "failures.json"
    args = ["--jobs", "1", "--cache-dir", str(path.parent), "--data-dir", str(tmp_path / "data")]
    assert universities.main(["--all", *args]) == 1
    assert json.loads(path.read_text()) == {"failed": ["bravo", "charlie"]}
    assert "1 succeeded, 0 skipped, 2 failed" in capsys.readouterr().out
    assert universities.main(["--only", "alpha", *args]) == 0
    assert json.loads(path.read_text()) == {"failed": ["bravo", "charlie"]}
    failure.clear()
    calls.clear()
    assert universities.main(["--retry-failed", *args]) == 0
    assert calls == [("bravo", True), ("charlie", True)]
    assert json.loads(path.read_text()) == {"failed": []}
    calls.clear()
    assert universities.main(["--retry-failed", *args]) == 0
    assert not calls


def test_default_mirrors_never_include_campus_only_mirror():
    # Private home builds use the default client: their bboxes must not reach the opt-in campus mirror.
    assert overpass.CAMPUS_MIRROR not in overpass.ENDPOINTS
    assert overpass.CAMPUS_MIRROR not in overpass.default_endpoints({})
    assert overpass.CAMPUS_MIRROR not in overpass.Overpass(None).health or os.environ.get("PN_OVERPASS_CAMPUS_MIRROR") == "1"
    assert overpass.default_endpoints({"PN_OVERPASS_CAMPUS_MIRROR": "1"})[0] == overpass.CAMPUS_MIRROR
