"""Test-wide guards."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _no_geofabrik_network(monkeypatch, tmp_path_factory):
    """Tests never download Geofabrik extracts: the module's cache points at an empty temp dir and _fetch is
    offline-only. A test that wants the real cache (the parity test) restores both explicitly."""
    import geofabrik
    monkeypatch.setattr(geofabrik, "CACHE", tmp_path_factory.mktemp("geofabrik"))
    real = geofabrik._fetch
    monkeypatch.setattr(geofabrik, "_fetch", lambda url, out, **kw: real(url, out, **{**kw, "offline": True}))
