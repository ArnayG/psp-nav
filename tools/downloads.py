"""Retry and atomic cache helpers shared by the map data downloaders."""

import fcntl
import json
import random
import re
import time
from contextlib import contextmanager
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import requests


_RETRY_AT = {}


class DownloadError(RuntimeError):
    pass


def backoff(attempt):
    ceiling = min(2 ** attempt, 60)
    return random.uniform(ceiling / 2, ceiling)


def retry_after(value):
    """Parse Retry-After as either delay seconds or an HTTP date."""
    if not value:
        return 0
    if value.strip().isascii() and value.strip().isdigit():
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, date.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0


def transient(status):
    return status in (408, 429, 500, 502, 503, 504)


@contextmanager
def atomic_path(path):
    """Publish a complete file with a same-directory rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        yield pending
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


@contextmanager
def cache_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _validator(response):
    etag = response.headers.get("ETag")
    if etag and not etag.startswith("W/"):
        return ["ETag", etag]
    if modified := response.headers.get("Last-Modified"):
        return ["Last-Modified", modified]
    return None


def _read_partial(part, info, resource):
    if part.is_file() and info.is_file():
        try:
            saved = json.loads(info.read_text())
            header, value = saved["validator"]
            if saved["resource"] == resource and header in ("ETag", "Last-Modified") and isinstance(value, str):
                return part.stat().st_size, (header, value)
        except (ValueError, KeyError, TypeError):
            pass
    return 0, None


class _RetryDownload(Exception):
    def __init__(self, message, delay=0):
        super().__init__(message)
        self.delay = delay


def _receive(response, part, info, resource, offset, validator):
    status = response.status_code
    if status == 416 and offset:
        part.unlink(missing_ok=True)
        info.unlink(missing_ok=True)
        raise _RetryDownload("server rejected saved byte range", retry_after(response.headers.get("Retry-After")))
    if transient(status):
        raise _RetryDownload(f"HTTP {status}", retry_after(response.headers.get("Retry-After")))
    response.raise_for_status()
    if status == 206:
        content_range = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
        returned_validator = response.headers.get(validator[0]) if validator else None
        if content_range:
            start, end, total = map(int, content_range.groups())
        if (not offset or not content_range or start != offset or not start <= end < total
                or (returned_validator is not None and returned_validator != validator[1])
                or response.headers.get("Content-Encoding", "identity").lower() != "identity"):
            part.unlink(missing_ok=True)
            info.unlink(missing_ok=True)
            raise _RetryDownload("invalid Content-Range or changed representation")
        mode, expected = "ab", end + 1
    elif status == 200:
        mode = "wb"
        length = response.headers.get("Content-Length", "")
        identity = response.headers.get("Content-Encoding", "identity").lower() == "identity"
        expected = total = int(length) if length.isdigit() and identity else None
        # Drop old bytes before recording validators for a replacement representation.
        info.unlink(missing_ok=True)
        part.write_bytes(b"")
        validator = _validator(response) if identity else None
        if validator:
            with atomic_path(info) as pending:
                pending.write_text(json.dumps({"resource": resource, "validator": validator}))
    else:
        raise DownloadError(f"unexpected HTTP {status}")

    with part.open(mode) as handle:
        for chunk in response.iter_content(1 << 16):
            handle.write(chunk)
    size = part.stat().st_size
    if (expected is not None and size > expected) or not size:
        part.unlink(missing_ok=True)
        info.unlink(missing_ok=True)
        raise _RetryDownload("invalid response length")
    if total is not None and size != total:
        raise _RetryDownload("incomplete response")


def download_file(url, out, *, headers, timeout, params=None, attempts=3, validate=None, force=False):
    """Download a file, preserving resumable bytes on transport errors.

    A server must provide a validator and honor Range/If-Range to reuse saved bytes.
    If it responds with a full representation, that body replaces the partial file.
    """
    out = Path(out)
    part = out.with_name(out.name + ".part")
    info = part.with_name(part.name + ".json")
    resource = requests.Request("GET", url, params=params).prepare().url
    origin = urlsplit(resource).netloc
    with cache_lock(out):
        if out.is_file() and not force:
            return
        for attempt in range(attempts):
            cooldown = _RETRY_AT.get(origin, 0) - time.monotonic()
            if cooldown > 0:
                time.sleep(cooldown)
            offset, validator = _read_partial(part, info, resource)
            request_headers = {**headers, "Accept-Encoding": "identity"}
            if offset:
                request_headers.update({"Range": f"bytes={offset}-", "If-Range": validator[1]})
            try:
                with requests.get(url, params=params, headers=request_headers, timeout=timeout, stream=True) as response:
                    _receive(response, part, info, resource, offset, validator)
            except (_RetryDownload, requests.ConnectionError, requests.Timeout,
                    requests.exceptions.ChunkedEncodingError, requests.exceptions.ContentDecodingError) as exc:
                retry_delay = getattr(exc, "delay", 0)
                if retry_delay:
                    _RETRY_AT[origin] = time.monotonic() + retry_delay
                if attempt + 1 == attempts:
                    raise DownloadError(f"download failed after {attempts} attempts: {exc}") from exc
                delay = max(backoff(attempt), retry_delay)
                _RETRY_AT[origin] = max(_RETRY_AT.get(origin, 0), time.monotonic() + delay)
                print(f"download retry in {delay:.1f} s ({exc})", flush=True)
                continue
            if validate is not None:
                try:
                    validate(part)
                except Exception:
                    part.unlink(missing_ok=True)
                    info.unlink(missing_ok=True)
                    raise
            part.replace(out)
            info.unlink(missing_ok=True)
            return
