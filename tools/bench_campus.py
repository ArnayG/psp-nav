#!/usr/bin/env python3
"""Campus GE bench (dev tool): build/bench_render's worst yaw over each campus zone's own spots.

    tools/.venv/bin/python tools/bench_campus.py yale                 # one campus (id or u_<id>)
    tools/.venv/bin/python tools/bench_campus.py --all --md out.md    # every data/zones/u_* pack, markdown table
    tools/.venv/bin/python tools/bench_campus.py mit --data build/campus-fidelity-data/zones   # a scratch build
    tools/.venv/bin/python tools/bench_campus.py --fit rice uva       # largest near_triangles cap that passes

bench_render's built-in spots are Stanford's (Main Quad, Palm Drive, ...), so a campus pack benched without
PN_BENCH_SPOTS says nothing about that campus. Here the spots are the campus's own (hillclimb.bench_spots):
the six chunks with the most near-detail triangles (hillclimb.densest_spots), every `street` view of the
campus's reference sets (.orchestrator/ref/{campus-fidelity,hillclimb,worldcraft}/<id>/views.yaml, when they
exist), then the zone's default spawn; at most 16 (bench_render's limit). Each spot is a 16-yaw sweep at eye
level; the budget is GE_LIMIT (24 ms) at the worst one.

--fit searches the campus's `budgets: {near_triangles: N}` (tools/campuses/<id>.yaml) for the largest cap, in
FIT_STEP steps, whose scratch build (hillclimb.build: build/perf-sweep/<id>/c<N>/, never data/) passes. It only
prints the result; the yaml edit and the data/ rebuild (build_universities_zones.py --only <id>) stay manual.
"""
import argparse
import copy
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
import hillclimb as hc  # noqa: E402

REF_ROOTS = ("campus-fidelity", "hillclimb", "worldcraft", "lidar-method")
MAX_SPOTS = 16
DEFAULT_NEAR_TRIANGLES = 5000   # campus_config.budgets' default
FIT_LO, FIT_STEP = 2500, 250
SWEEP = ROOT / "build" / "perf-sweep"


def campus_id(name):
    return name[2:] if name.startswith("u_") else name


def street_views(campus, ref_root=ROOT / ".orchestrator" / "ref"):
    """Every street view of the campus across the reference sets (deduplicated by position)."""
    out, seen = [], set()
    for sub in REF_ROOTS:
        path = Path(ref_root) / sub / campus / "views.yaml"
        if not path.is_file():
            continue
        for v in (yaml.safe_load(path.read_text()) or {}).get("views") or []:
            key = (round(float(v.get("lat", 0)), 6), round(float(v.get("lon", 0)), 6))
            if v.get("type") == "street" and key not in seen:
                seen.add(key)
                out.append(v)
    return out


def campus_spots(campus, zone_dir, ref_root=ROOT / ".orchestrator" / "ref"):
    """Densest chunks + street views (hillclimb.bench_spots) + the default spawn, at most MAX_SPOTS."""
    spots = hc.bench_spots(campus, street_views(campus, ref_root), zone_dir)
    zone = json.loads((Path(zone_dir) / "zone.json").read_text())
    spawn = zone.get("default_spawn")
    if spawn and len(spots) < MAX_SPOTS:
        spots.append((float(spawn[0]), float(spawn[1])))
    return spots[:MAX_SPOTS]


def parse_rows(out):
    """{spot name: (new-path triangles, GE ms)} from bench_render's table (the columns hillclimb.parse_bench reads)."""
    rows = {}
    for line in out.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].startswith("spot "):
            rows[cells[0]] = (int(cells[4]), float(cells[5]))
    return rows


def near_cap(campus, campuses_dir=TOOLS / "campuses"):
    """The campus's near_triangles cap: its tools/campuses yaml's budgets, else the builder default."""
    path = Path(campuses_dir) / f"{campus}.yaml"
    row = yaml.safe_load(path.read_text()) if path.is_file() else {}
    return int(((row or {}).get("budgets") or {}).get("near_triangles", DEFAULT_NEAR_TRIANGLES))


def bench_zone(zone_dir, spots):
    """Raw bench_render stdout over the spots (hillclimb.bench's command, all rows kept)."""
    import os
    env = {**os.environ, "PN_BENCH_SPOTS": ";".join(f"{x:.1f},{z:.1f}" for x, z in spots)}
    return subprocess.run([str(ROOT / "build" / "bench_render"), str(zone_dir)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=900, check=True).stdout


def measure(zone_dir):
    """{zone, ms, spot, tris, cap, spots, rows} for one campus pack."""
    zone_dir = Path(zone_dir)
    campus = campus_id(zone_dir.name)
    spots = campus_spots(campus, zone_dir)
    rows = parse_rows(bench_zone(zone_dir, spots))
    if not rows:
        raise RuntimeError(f"{zone_dir}: bench_render printed no spot rows")
    worst = max(rows, key=lambda k: rows[k][1])
    zone = json.loads((zone_dir / "zone.json").read_text())
    return {"zone": zone_dir.name, "ms": rows[worst][1], "spot": worst, "tris": rows[worst][0],
            "cap": zone.get("tri_cap", near_cap(campus)), "spots": len(spots), "views": len(street_views(campus)),
            "rows": {k: list(v) for k, v in rows.items()}}


def fit_cap(trial, hi=DEFAULT_NEAR_TRIANGLES, lo=FIT_LO, step=FIT_STEP, limit=hc.GE_LIMIT, known=None):
    """Largest cap in lo, lo + step, ..., hi with trial(cap) <= limit, by bisection (GE falls with the cap, though
    not strictly). trial(cap) is None when the cap is infeasible (the build refuses it: every lower cap is too).
    -> (cap, or None when no cap passes; {cap: ms or None} of every trial). `known` seeds trial results."""
    seen = dict(known or {})

    def ms(cap):
        if cap not in seen:
            seen[cap] = trial(cap)
        return seen[cap]

    caps = list(range(lo, hi, step)) + [hi]
    if ms(caps[-1]) is not None and ms(caps[-1]) <= limit:
        return caps[-1], seen
    i, j, best = -1, len(caps) - 1, None    # caps[..i] pass or are infeasible, caps[j] is over the limit
    while j - i > 1:
        m = (i + j) // 2
        v = ms(caps[m])
        if v is None or v <= limit:
            i = m
            best = caps[m] if v is not None else best
        else:
            j = m
    return best, seen


def private_cache(dest):
    """dest/{overpass,dem}: links to the shared caches' extracts. The builder holds its cache dir's failures lock
    for a whole build, so every trial gets its own (hillclimb's build/hillclimb/cache would serialize them)."""
    for sub in ("overpass", "dem"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
        for src in (ROOT / "build" / "university-cache" / sub, TOOLS / "cache" / sub):
            for f in (src.iterdir() if src.is_dir() else ()):
                link = dest / sub / f.name
                if f.suffix != ".lock" and not (link.exists() or link.is_symlink()):
                    link.symlink_to(f.resolve())
    return dest


def _build_entry(campus, camps, data_dir, cache_dir):
    """Child process: the real campus builder with the trial campus yaml directory (style dir via env)."""
    import build_universities_zones as bz
    bz.CAMPUSES = Path(camps)
    return bz.main(["--only", campus, "--force", "--offline", "--data-dir", str(data_dir),
                    "--cache-dir", str(cache_dir), "--read-cache-dir", str(TOOLS / "cache")])


def scratch_trial(campus, cap):
    """Scratch build of the campus with near_triangles = cap (other config as tracked); -> measure() result."""
    prof, camp = hc.load_base(campus)
    camp = copy.deepcopy(camp or {})
    camp.setdefault("budgets", {})["near_triangles"] = int(cap)
    d = SWEEP / campus / f"c{cap}"
    d.mkdir(parents=True, exist_ok=True)
    styles, camps = hc.write_trial_inputs(campus, prof, camp, d / "inputs")
    cmd = [sys.executable, str(Path(__file__).resolve()), "_build", campus, str(camps), str(d / "data"),
           str(private_cache(d / "cache"))]
    import os
    with open(d / "build.log", "w") as log:
        r = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PN_CAMPUS_STYLE_DIR": str(styles)}, stdout=log,
                           stderr=subprocess.STDOUT, timeout=3600)
    if r.returncode:
        raise RuntimeError(f"{campus} c{cap}: build failed (see {d / 'build.log'})")
    report = json.loads((d / "data" / "zones" / f"u_{campus}" / "report.json").read_text())
    r = measure(d / "data" / "zones" / f"u_{campus}")
    r["pack_bytes"] = report.get("combined_pak_bytes")
    return r


def fit(campus, live_ms=None, window=None):
    """{campus, cap, trials: {cap: measure()}}; the live pack's ms stands in for the current cap when given.
    window: search current cap +- window instead (no live seed: after a builder change the live pack is stale);
    a result at the top of the window may go higher."""
    trials = {}

    def trial(cap):
        try:
            trials[cap] = scratch_trial(campus, cap)
        except RuntimeError as exc:     # e.g. terrain + pinned landmarks exceed the cap: every lower cap fails too
            print(f"  {campus} near_triangles {cap}: {exc}", flush=True)
            trials[cap] = {"ms": None, "error": str(exc)}
            return None
        print(f"  {campus} near_triangles {cap}: {trials[cap]['ms']:.1f} ms at {trials[cap]['spot']} "
              f"({trials[cap]['tris']} tris, pack {trials[cap]['pack_bytes'] / 1e6:.2f} MB)", flush=True)
        return trials[cap]["ms"]

    hi, lo = near_cap(campus), FIT_LO
    if window:
        hi, lo = min(6000, hi + window), max(FIT_STEP, hi - window)
        live_ms = None
    try:
        cap, _ = fit_cap(trial, hi=hi, lo=lo, known={hi: live_ms} if live_ms is not None else None)
    except Exception as exc:            # one campus's failed build never stops the others
        print(f"  {campus}: {exc}", flush=True)
        return {"campus": campus, "cap": None, "trials": trials, "error": str(exc)}
    return {"campus": campus, "cap": cap, "trials": trials, "top": cap == hi}


def markdown(results, limit=hc.GE_LIMIT):
    lines = [f"| zone | worst ms | spot | tris | near_triangles | spots (views) | ≤ {limit:.0f} ms |",
             "|---|---|---|---|---|---|---|"]
    for r in sorted(results, key=lambda r: -r["ms"]):
        lines.append(f"| {r['zone']} | {r['ms']:.1f} | {r['spot']} | {r['tris']} | {r['cap']} | "
                     f"{r['spots']} ({r['views']}) | {'ok' if r['ms'] <= limit else 'OVER'} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "_build":
        return _build_entry(*sys.argv[2:6])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zones", nargs="*", help="zone ids (e.g. yale, u_yale or stanford_lidar)")
    ap.add_argument("--all", action="store_true", help="every u_* pack under --data")
    ap.add_argument("--data", default=str(ROOT / "data" / "zones"), help="zones root (default data/zones)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--md", default=None, help="also write the markdown table here")
    ap.add_argument("--json", default=None, help="also write every spot's numbers here")
    ap.add_argument("--fit-window", type=int, default=None, help="with --fit: search the current cap +- this "
                    "(multiples of 250), rebuilding the current cap too (use after a builder change)")
    ap.add_argument("--fit", action="store_true", help="search each named campus's largest passing near_triangles "
                    "on scratch builds (build/perf-sweep/; the live pack's number stands in for its current cap)")
    a = ap.parse_args(argv)
    data = Path(a.data)
    if a.all:
        dirs = sorted(p for p in data.glob("u_*") if (p / "zone.json").is_file())
    else:
        dirs = [data / z if (data / z / "zone.json").is_file() else data / f"u_{campus_id(z)}" for z in a.zones]
    if not dirs:
        ap.error("name a campus or pass --all")
    if a.fit:
        live = {r["zone"]: r["ms"] for r in ThreadPoolExecutor(max(1, a.jobs)).map(measure, dirs)}
        with ThreadPoolExecutor(max(1, a.jobs)) as pool:
            fits = list(pool.map(lambda d: fit(campus_id(d.name), live[d.name], a.fit_window), dirs))
        for f in fits:
            print(f"{f['campus']}: near_triangles {f['cap'] if f['cap'] else 'none passes'}"
                  f"{' (top of the window)' if f.get('top') else ''} "
                  "(" + ", ".join(f"{c}: " + (f"{t['ms']:.1f}" if t["ms"] is not None else "refused")
                                 for c, t in sorted(f["trials"].items())) + ")")
        if a.json:
            Path(a.json).write_text(json.dumps(fits, indent=1))
        return 0 if all(f["cap"] for f in fits) else 1
    with ThreadPoolExecutor(max(1, a.jobs)) as pool:
        results = list(pool.map(measure, dirs))
    for r in results:
        print(f"{r['zone']}: {r['ms']:.1f} ms at {r['spot']} ({r['tris']} tris, near_triangles {r['cap']})", flush=True)
    table = markdown(results)
    print("\n" + table)
    if a.md:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(table)
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1))
    return 1 if any(r["ms"] > hc.GE_LIMIT for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
