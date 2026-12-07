"""Overpass mirror selection, retry and timeout-driven bbox splitting."""

import json
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import requests
from urllib3.exceptions import ReadTimeoutError

from downloads import DownloadError, atomic_path, backoff, retry_after

ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)
OSM_TYPES = ("node", "way", "relation")


@dataclass
class MirrorHealth:
    score: int = 0
    ready_at: float = 0


class _OverpassFailure(Exception):
    def __init__(self, message, *, timeout=False, delay=0):
        super().__init__(message)
        self.timeout = timeout
        self.delay = delay


class _QueryTimeout(DownloadError):
    pass


def _check_remark(remark):
    if remark:
        message = str(remark).lower()
        raise _OverpassFailure(remark, timeout=any(term in message for term in (
            "timed out", "timeout", "out of memory", "ran out of memory",
        )))


def _xml_elements(path):
    events = iter(ET.iterparse(path, events=("start", "end")))
    _, root = next(events)
    if root.tag != "osm":
        raise _OverpassFailure("expected an OSM XML response")
    depth = 1
    for event, element in events:
        if event == "start":
            depth += 1
            continue
        if depth == 2:
            if element.tag == "remark":
                _check_remark(element.text)
            if element.tag in OSM_TYPES:
                yield element
            root.remove(element)
        depth -= 1


def _read_json(path):
    with path.open() as src:
        data = json.load(src)
    if not isinstance(data, dict):
        raise _OverpassFailure("expected an Overpass JSON object")
    _check_remark(data.get("remark"))
    if not isinstance(data.get("elements"), list):
        raise _OverpassFailure("expected an Overpass elements list")
    return data


def _merge_xml(leaves, out):
    objects = {}
    for path in leaves:
        for element in _xml_elements(path):
            key = (OSM_TYPES.index(element.tag), int(element.attrib["id"]))
            version = int(element.get("version", 0))
            if key not in objects or version > objects[key][0]:
                objects[key] = (version, ET.tostring(element, encoding="utf-8"))
    with out.open("wb") as handle:
        handle.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6" generator="psp-nav">\n')
        for key in sorted(objects):
            handle.write(objects[key][1])
            handle.write(b"\n")
        handle.write(b"</osm>\n")


def _merge_json(leaves, out):
    data, objects = None, {}
    for path in leaves:
        tile = _read_json(path)
        if data is None:
            data = tile
        for element in tile["elements"]:
            key = (element["type"], element["id"])
            if key not in objects or element.get("version", 0) > objects[key].get("version", 0):
                objects[key] = element
    data["elements"] = list(objects.values())
    with out.open("w") as handle:
        json.dump(data, handle)


def _bisect(bbox):
    w, s, e, n = bbox
    # Round the split points to the precision of the XML query.
    if (e - w) >= (n - s):
        middle = round((w + e) / 2, 6)
        if w < middle < e:
            return (w, s, middle, n), (middle, s, e, n)
    else:
        middle = round((s + n) / 2, 6)
        if s < middle < n:
            return (w, s, e, middle), (w, middle, e, n)
    return ()


class Overpass:
    def __init__(self, endpoints=ENDPOINTS):
        self.health = {url: MirrorHealth() for url in endpoints}

    def _request(self, url, query, out, headers, json_output):
        with requests.post(url, data={"data": query}, headers=headers, timeout=(20, 330), stream=True) as response:
            status = response.status_code
            if status != 200:
                # A bad query is independent of mirror health.
                if status == 400:
                    raise DownloadError(f"{url}: Overpass rejected the query (HTTP 400)")
                delay = retry_after(response.headers.get("Retry-After"))
                raise _OverpassFailure(f"HTTP {status}", timeout=status in (408, 504),
                                       delay=delay)
            with out.open("wb") as handle:
                for chunk in response.iter_content(1 << 20):
                    handle.write(chunk)
        if json_output:
            _read_json(out)
        else:
            for _ in _xml_elements(out):
                pass

    def _download(self, query, out, *, headers, before_request, attempts, json_output, log):
        last = None
        for attempt in range(attempts):
            remaining = set(self.health)
            saw_timeout = False
            while remaining:
                now = time.monotonic()
                url = min((url for url in self.health if url in remaining),
                          key=lambda url: (max(0, self.health[url].ready_at - now), -self.health[url].score))
                health = self.health[url]
                delay = health.ready_at - now
                if delay > 0:
                    # A demonstrated query timeout can be split without waiting on a throttled mirror.
                    if saw_timeout:
                        break
                    log(f"overpass: waiting {delay:.1f} s for {url}")
                    time.sleep(delay)
                remaining.remove(url)
                if before_request is not None:
                    before_request()
                log(f"overpass: POST {url}")
                try:
                    self._request(url, query, out, headers, json_output)
                except (requests.RequestException, _OverpassFailure, ET.ParseError, ValueError) as exc:
                    timed_out = (isinstance(exc, requests.Timeout) or getattr(exc, "timeout", False)
                                 or any(isinstance(arg, ReadTimeoutError) for arg in exc.args))
                    saw_timeout |= timed_out
                    health.score = max(-8, health.score - 2)
                    floor = 30 if str(exc) == "HTTP 429" else 0
                    health.ready_at = time.monotonic() + max(backoff(attempt), floor, getattr(exc, "delay", 0))
                    last = f"{url}: {exc}"
                    log(f"  {last}")
                else:
                    health.score = min(8, health.score + 1)
                    health.ready_at = 0
                    return
            if saw_timeout:
                raise _QueryTimeout(f"Overpass query timed out; last response: {last}")
            if attempt + 1 < attempts:
                delay = backoff(attempt)
                log(f"overpass: retrying in {delay:.1f} s")
                time.sleep(delay)
        raise DownloadError(f"all Overpass mirrors failed; last response: {last}")

    def download(self, query, out, *, headers, log, bbox=None, query_for_bbox=None,
                 before_request=None, attempts=3, max_depth=3, json_output=False):
        def fetch(query, path):
            self._download(query, path, headers=headers, before_request=before_request,
                           attempts=attempts, json_output=json_output, log=log)

        def tiles(bounds, depth, failure):
            children = _bisect(bounds) if depth < max_depth else ()
            if not children:
                raise failure
            log(f"overpass: splitting timed-out bbox {bounds}")
            for child in children:
                path = scratch / f"{len(leaves)}.osm"
                try:
                    fetch(query_for_bbox(child), path)
                except _QueryTimeout as exc:
                    tiles(child, depth + 1, exc)
                else:
                    leaves.append(path)

        out = Path(out)
        with atomic_path(out) as pending:
            try:
                fetch(query, pending)
            except _QueryTimeout as exc:
                if bbox is None or query_for_bbox is None:
                    raise
                with TemporaryDirectory(prefix=".overpass-", dir=out.parent) as directory:
                    scratch = Path(directory)
                    leaves = []
                    tiles(bbox, 0, exc)
                    merge = _merge_json if json_output else _merge_xml
                    merge(leaves, pending)
        log(f"  saved {out.name} ({out.stat().st_size / 1e6:.1f} MB)")


CLIENT = Overpass()
