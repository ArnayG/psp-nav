"""Offline coverage for map download recovery paths."""

import io
import json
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
    assert [url for url, _ in calls] == [*MIRRORS, MIRRORS[2], MIRRORS[2], MIRRORS[1]]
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
            assert url == MIRRORS[0]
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
        successful_leaves.append((MIRRORS[0], tile))
        if fail_at_floor:
            successful_leaves.append((MIRRORS[1], tile))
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
