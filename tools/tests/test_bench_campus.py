"""tools/bench_campus.py: campus GE spots (densest chunks + street views + spawn, never Stanford's built-in
spots), bench_render row parsing, the campus's near_triangles cap and the cap search (offline; no builds)."""
import json
import sys
from pathlib import Path

import yaml

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import bench_campus as bc  # noqa: E402
import hillclimb as hc  # noqa: E402


def _zone(tmp_path, origin=(41.31, -72.93), spawn=(7.0, 4.0, 210.0)):
    zd = tmp_path / "zones" / "u_demo"
    zd.mkdir(parents=True)
    (zd / "zone.json").write_text(json.dumps({"origin": list(origin), "chunk_size": 128, "default_spawn": list(spawn)}))
    return zd


def test_campus_spots_are_the_campus_own(tmp_path, monkeypatch):
    zd = _zone(tmp_path)
    dense = [(64.0 + 128 * i, 64.0) for i in range(6)]
    monkeypatch.setattr(hc, "densest_spots", lambda zone_dir, n=6: list(dense))
    ref = tmp_path / "ref"
    for sub, views in (("campus-fidelity", [{"file": "01.jpg", "type": "street", "lat": 41.3101, "lon": -72.9301},
                                            {"file": "02.jpg", "type": "aerial", "lat": 41.3102, "lon": -72.9302}]),
                       ("hillclimb", [{"file": "01.jpg", "type": "street", "lat": 41.3101, "lon": -72.9301},
                                      {"file": "03.jpg", "type": "street", "lat": 41.3095, "lon": -72.9290}])):
        (ref / sub / "demo").mkdir(parents=True)
        (ref / sub / "demo" / "views.yaml").write_text(yaml.safe_dump({"views": views}))
    views = bc.street_views("demo", ref)
    assert [v["file"] for v in views] == ["01.jpg", "03.jpg"]          # street only, one per position
    spots = bc.campus_spots("demo", zd, ref)
    assert spots[:6] == dense                                         # hillclimb.densest_spots first
    assert len(spots) == 6 + 2 + 1 and spots[-1] == (7.0, 4.0)        # then views, then the spawn
    from zone_common import Proj
    x, z = Proj(41.31, -72.93).fwd(41.3101, -72.9301)
    assert abs(spots[6][0] - x) < 1e-6 and abs(spots[6][1] - z) < 1e-6
    stanford = {(-15, -35), (10, -190), (290, -22), (182, -705), (-380, -110), (245, 120)}
    assert not stanford & {(round(a), round(b)) for a, b in spots}


def test_campus_spots_cap_at_bench_render_limit(tmp_path, monkeypatch):
    zd = _zone(tmp_path)
    monkeypatch.setattr(hc, "densest_spots", lambda zone_dir, n=6: [(float(i), 0.0) for i in range(6)])
    monkeypatch.setattr(bc, "street_views", lambda campus, ref_root=None: [
        {"type": "street", "lat": 41.31 + i * 1e-4, "lon": -72.93} for i in range(20)])
    assert len(bc.campus_spots("demo", zd)) == bc.MAX_SPOTS == 16


def test_parse_rows_matches_parse_bench():
    out = ("| view (worst yaw) | old tri | GE ms | chk | new tri | GE ms | cells |\n|---|\n"
           "| spot 10,20 | 40000 | 80.0 | 9 | 9000 | 18.0 | 60 |\n"
           "| spot -5,7 | 41000 | 82.0 | 9 | 11000 | 22.5 | 61 |\n")
    rows = bc.parse_rows(out)
    assert rows == {"spot 10,20": (9000, 18.0), "spot -5,7": (11000, 22.5)}
    worst = max(rows, key=lambda k: rows[k][1])
    assert (rows[worst][1], worst) == hc.parse_bench(out)


def test_near_cap(tmp_path):
    (tmp_path / "a.yaml").write_text("budgets: {near_triangles: 4300}\n")
    (tmp_path / "b.yaml").write_text("centre: {lat: 1, lon: 2}\n")
    assert bc.near_cap("a", tmp_path) == 4300
    assert bc.near_cap("b", tmp_path) == bc.near_cap("missing", tmp_path) == 5000


def test_fit_cap_largest_passing():
    calls = []

    def trial(cap):
        calls.append(cap)
        return 10 + cap / 200            # passes up to 2800
    cap, seen = bc.fit_cap(trial, hi=5000, lo=2500, step=250, limit=24.0)
    assert cap == 2750 and len(calls) <= 5 and all(c % 250 == 0 for c in calls)
    assert bc.fit_cap(lambda c: 20.0, hi=5000)[0] == 5000
    assert bc.fit_cap(lambda c: 30.0, hi=5000)[0] is None
    # the live pack's number seeds the top: no rebuild at the current cap
    calls.clear()
    cap, _ = bc.fit_cap(trial, hi=4000, lo=2500, step=250, limit=24.0, known={4000: 31.0})
    assert cap == 2750 and 4000 not in calls


def test_fit_cap_climbs_over_infeasible_caps():
    # below 3600 the builder refuses the cap (terrain + pinned landmarks); GE passes up to 3800
    def trial(cap):
        return None if cap < 3600 else 10 + cap / 275
    cap, seen = bc.fit_cap(trial, hi=5000, lo=2500, step=250, limit=24.0, known={5000: 29.4})
    assert cap == 3750
    assert bc.fit_cap(lambda c: None if c < 4000 else 30.0, hi=5000, known={5000: 30.0})[0] is None


def test_pinned_spots_join_every_bench(tmp_path, monkeypatch):
    """A measured worst spot stays in the bench set even when the densest-6 choice moves (Ohio State -64,-448)."""
    zd = _zone(tmp_path)
    monkeypatch.setattr(hc, "densest_spots", lambda zone_dir, n=6: [(64.0, 64.0), (192.0, 64.0)])
    monkeypatch.setattr(bc, "street_views", lambda campus, ref_root=None: [])
    pins = tmp_path / "pins"
    assert bc.pinned_spots("demo", pins) == []
    bc.pin("demo", {"spot -64,-448": (11905, 23.8), "spot 64,64": (9000, 18.0)}, "sweep", pins)
    spots = bc.bench_set("demo", zd, pins=pins)
    assert (-64.0, -448.0) in spots
    assert spots.count((64.0, 64.0)) == 1                         # a pinned densest chunk is not benched twice
    # the newest number replaces a spot's old one; only the worst PIN_MAX stay
    rows = {f"spot {x},0": (1, 10.0 + x / 100) for x in range(0, 1000, 100)}
    kept = bc.pin("demo", {**rows, "spot -64,-448": (11000, 22.0)}, "bench", pins)
    assert len(kept) == bc.PIN_MAX
    assert [r["ms"] for r in kept] == sorted((r["ms"] for r in kept), reverse=True)
    assert next(r for r in kept if (r["x"], r["z"]) == (-64.0, -448.0))["ms"] == 22.0


def test_bench_zone_batches_past_the_bench_render_limit(monkeypatch):
    calls = []

    class R:
        def __init__(self, n):
            self.stdout = f"run {n}\n"

    def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
        calls.append(env["PN_BENCH_SPOTS"].count(";") + 1)
        return R(len(calls))
    monkeypatch.setattr(bc.subprocess, "run", fake_run)
    out = bc.bench_zone(Path("."), [(float(i), 0.0) for i in range(40)])
    assert calls == [16, 16, 8] and out.count("run") == 3
