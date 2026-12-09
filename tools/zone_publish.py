#!/usr/bin/env python3
"""Serialized, atomic zone builds for the regions.yaml zones (Stanford first).

Several agents rebuild Stanford. This wrapper takes an exclusive lock (tools/cache/locks/zone-<id>.lock, fcntl),
builds into a stage directory next to the pack (data/zones/.<id>.stage), checks the stage is complete and then
swaps it in as a whole directory (build_universities_zones._swap_dir: two renames; files the build doesn't
produce, such as an ambient.json written by its own tool, are carried over). The live pack is never half
written. Waiting agents block on the lock (no pgrep loops); --timeout bounds the wait.

    tools/.venv/bin/python tools/zone_publish.py --zone stanford [--jobs 6] [--timeout 7200] [--no-publish]

Done-file: tools/cache/locks/zone-<id>.done gets one JSON line per finished build (time, ok, pid, report keys).
"""
import argparse
import fcntl
import json
import os
import shutil
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
LOCKS = TOOLS / "cache" / "locks"
REQUIRED = ("chunks.pak", "height.bin", "zone.json", "lights.bin")


def acquire(zone, timeout, log=print):
    LOCKS.mkdir(parents=True, exist_ok=True)
    fh = open(LOCKS / f"zone-{zone}.lock", "a+")
    t0 = time.time()
    waited = False
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if not waited:
                fh.seek(0)
                log(f"zone_publish: waiting for the {zone} build lock (holder: {fh.read().strip() or '?'})")
                waited = True
            if time.time() - t0 > timeout:
                raise TimeoutError(f"{zone} build lock not free after {timeout:.0f} s")
            time.sleep(5)
    fh.seek(0)
    fh.truncate()
    fh.write(f"pid {os.getpid()} since {time.strftime('%H:%M:%S')} {' '.join(sys.argv[1:])}\n")
    fh.flush()
    return fh


def validate(stage):
    missing = [n for n in REQUIRED if not (stage / n).is_file() or not (stage / n).stat().st_size]
    if missing:
        raise ValueError(f"incomplete staged build, not published: missing or empty {', '.join(missing)}")
    json.loads((stage / "zone.json").read_text())


def publish(stage, dest):
    from build_universities_zones import _recover_swap, _swap_dir
    _recover_swap(dest)
    _swap_dir(stage, dest, keep=lambda name: name not in ("report.json",))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=4 * 3600, help="seconds to wait for the lock")
    ap.add_argument("--no-publish", action="store_true", help="build and validate the stage, keep the live pack")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(TOOLS))
    import build_zone

    cfg = build_zone.load_zone_cfg(a.zone)
    if cfg.get("_private"):
        dest = ROOT / "data" / "private" / "zones" / a.zone
    else:
        dest = ROOT / "data" / "zones" / a.zone
    stage = dest.with_name(f".{a.zone}.stage")
    lock = acquire(a.zone, a.timeout)
    record = {"zone": a.zone, "pid": os.getpid(), "start": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False}
    try:
        shutil.rmtree(stage, ignore_errors=True)
        report = build_zone.build(a.zone, out_dir=str(stage), jobs=a.jobs)
        (stage / "report.json").write_text(json.dumps(report, indent=1))
        shutil.copy2(stage / "report.json", TOOLS / "cache" / f"zone_{a.zone}_report.json")
        validate(stage)
        if not a.no_publish:
            publish(stage, dest)
            shutil.rmtree(stage, ignore_errors=True)
        record.update(ok=True, published=not a.no_publish,
                      **{k: report.get(k) for k in ("chunks", "tris_max", "tris_avg", "far_max", "pak_bytes")})
    finally:
        record["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOCKS / f"zone-{a.zone}.done", "a") as f:
            f.write(json.dumps(record) + "\n")
        lock.close()
    print(f"zone_publish: {a.zone} {'published to ' + str(dest) if not a.no_publish else 'staged at ' + str(stage)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
