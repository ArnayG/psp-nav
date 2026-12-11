"""Overpass mirror selection, retry and timeout-driven bbox splitting."""

import json
import math
import os
import re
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
# Opt-in extra mirror for PUBLIC campus builds only (PN_OVERPASS_CAMPUS_MIRROR=1). On 2026-12-08 VK's public
# instance was the only one answering full campus queries while the others returned 502/504. It is never in
# the default list: private home zones are built through this module too, and their bounding boxes must not go
# to a mirror the user has not approved.
CAMPUS_MIRROR = "https://maps.mail.ru/osm/tools/overpass/api/interpreter"


def default_endpoints(environ=os.environ):
    if environ.get("PN_OVERPASS_CAMPUS_MIRROR") == "1":
        return (CAMPUS_MIRROR,) + ENDPOINTS
    return ENDPOINTS


# Live Overpass is OFF unless this is set: overpass-api.de banned this machine on 2026-12-11 for our campus-build
# volume, and moving that volume to another volunteer instance would repeat it. Campus OSM comes from the cache or
# a local Geofabrik extract (geofabrik.py); anything that still reaches download() without the flag fails loudly.
LIVE_FLAG = "PN_LIVE_OVERPASS"


def live_allowed(environ=os.environ):
    return environ.get(LIVE_FLAG) == "1"


class LiveOverpassDisabled(DownloadError):
    pass


OSM_TYPES = ("node", "way", "relation")
MIN_TILE_EDGE_M = 250


@dataclass
class MirrorHealth:
    score: int = 0
    ready_at: float = 0


class _OverpassFailure(Exception):
    def __init__(self, message, *, timeout=False, delay=0, status=None):
        super().__init__(message)
        self.timeout = timeout
        self.delay = delay
        self.status = status


class _QueryTimeout(DownloadError):
    def __init__(self, message, *, mirror=None):
        super().__init__(message)
        self.mirror = mirror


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
            if element.tag in ("remark", "error"):
                _check_remark("".join(element.itertext()))
            if element.tag in OSM_TYPES:
                if not re.fullmatch(r"-?[0-9]+", element.get("id", "")):
                    raise _OverpassFailure("invalid OSM XML element ID")
                if not re.fullmatch(r"[0-9]+", element.get("version", "0")):
                    raise _OverpassFailure("invalid OSM XML element version")
                yield element
            elif element.tag not in ("remark", "error", "note", "meta", "bounds"):
                raise _OverpassFailure(f"unexpected OSM XML element {element.tag!r}")
            root.remove(element)
        depth -= 1


def _read_json(path):
    with path.open() as src:
        data = json.load(src)
    if not isinstance(data, dict):
        raise _OverpassFailure("expected an Overpass JSON object")
    _check_remark(data.get("remark"))
    _check_remark(data.get("error"))
    if not isinstance(data.get("elements"), list):
        raise _OverpassFailure("expected an Overpass elements list")
    for element in data["elements"]:
        if (not isinstance(element, dict) or element.get("type") not in OSM_TYPES
                or type(element.get("id")) is not int or type(element.get("version", 0)) is not int):
            raise _OverpassFailure("invalid Overpass JSON element")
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
    width = (e - w) * 111320 * math.cos(math.radians((s + n) / 2))
    height = (n - s) * 110574
    if max(width, height) < 2 * MIN_TILE_EDGE_M:
        return ()
    # Round the split points to the precision of the XML query.
    if width >= height:
        middle = round((w + e) / 2, 6)
        if w < middle < e:
            return (w, s, middle, n), (middle, s, e, n)
    else:
        middle = round((s + n) / 2, 6)
        if s < middle < n:
            return (w, s, e, middle), (w, middle, e, n)
    return ()


class Overpass:
    def __init__(self, endpoints=None):
        endpoints = default_endpoints() if endpoints is None else endpoints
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
                                       delay=delay, status=status)
            with out.open("wb") as handle:
                for chunk in response.iter_content(1 << 20):
                    handle.write(chunk)
        if json_output:
            _read_json(out)
        else:
            for _ in _xml_elements(out):
                pass

    def _download(self, query, out, *, headers, before_request, attempts, json_output, log,
                  can_split, preferred_url):
        last = None
        for attempt in range(attempts):
            remaining = set(self.health)
            saw_timeout = False
            while remaining:
                now = time.monotonic()
                url = min((url for url in self.health if url in remaining),
                          key=lambda url: (max(0, self.health[url].ready_at - now),
                                           url != preferred_url, -self.health[url].score))
                preferred_url = None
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
                    last = f"{url}: {exc}"
                    log(f"  {last}")
                    if can_split and getattr(exc, "status", None) in (502, 504):
                        # The gateway may only be overloaded for queries of this size.
                        health.ready_at = time.monotonic() + exc.delay
                        raise _QueryTimeout(last, mirror=url) from exc
                    timed_out = (isinstance(exc, requests.Timeout) or getattr(exc, "timeout", False)
                                 or any(isinstance(arg, ReadTimeoutError) for arg in exc.args))
                    saw_timeout |= timed_out
                    health.score = max(-8, health.score - 2)
                    floor = 30 if str(exc) == "HTTP 429" else 0
                    health.ready_at = time.monotonic() + max(backoff(attempt), floor, getattr(exc, "delay", 0))
                else:
                    health.score = min(8, health.score + 1)
                    health.ready_at = 0
                    return
            if saw_timeout:
                raise _QueryTimeout(f"Overpass query timed out; last response: {last}")
        raise DownloadError(f"all Overpass mirrors failed; last response: {last}")

    def download(self, query, out, *, headers, log, bbox=None, query_for_bbox=None,
                 before_request=None, attempts=3, max_depth=None, json_output=False):
        if not live_allowed():
            msg = (f"!!! live Overpass request refused ({LIVE_FLAG} is not 1): {Path(out).name}, bbox {bbox}. "
                   "Use the cached response or a local Geofabrik extract (tools/geofabrik.py).")
            log(msg)
            raise LiveOverpassDisabled(msg)
        log(f"!!! LIVE OVERPASS request ({LIVE_FLAG}=1): {Path(out).name}")
        def split(bounds, depth):
            if bounds is None or query_for_bbox is None or (max_depth is not None and depth >= max_depth):
                return ()
            return _bisect(bounds)

        def fetch(query, path, bounds, depth, preferred_url=None):
            self._download(query, path, headers=headers, before_request=before_request,
                           attempts=attempts, json_output=json_output, log=log,
                           can_split=bool(split(bounds, depth)), preferred_url=preferred_url)

        def tiles(bounds, depth, failure):
            children = split(bounds, depth)
            if not children:
                raise failure
            log(f"overpass: splitting timed-out bbox {bounds}")
            for child in children:
                path = scratch / f"{len(leaves)}.osm"
                try:
                    fetch(query_for_bbox(child), path, child, depth + 1, failure.mirror)
                except _QueryTimeout as exc:
                    tiles(child, depth + 1, exc)
                else:
                    leaves.append(path)

        out = Path(out)
        with atomic_path(out) as pending:
            try:
                fetch(query, pending, bbox, 0)
            except _QueryTimeout as exc:
                if not split(bbox, 0):
                    raise
                with TemporaryDirectory(prefix=".overpass-", dir=out.parent) as directory:
                    scratch = Path(directory)
                    leaves = []
                    tiles(bbox, 0, exc)
                    merge = _merge_json if json_output else _merge_xml
                    merge(leaves, pending)
        log(f"  saved {out.name} ({out.stat().st_size / 1e6:.1f} MB)")


CLIENT = Overpass()
