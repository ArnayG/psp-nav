#!/usr/bin/env python3
"""Inspect a PSP Nav EBOOT and stage or verify the Memory Stick folder ms0:/PSP/GAME/PSPNAV/.

  scripts/psp_package.py EBOOT.PBP                          check the EBOOT only
  scripts/psp_package.py EBOOT.PBP --size                   package sizes, every option, nothing copied
  scripts/psp_package.py EBOOT.PBP --stick /Volumes/PSP     stage the release package onto a Memory Stick
  scripts/psp_package.py EBOOT.PBP --stick DIR --verify-only

Release defaults (docs/INSTALL.md):
  --campuses listed  only the campuses listed in data/universities.json (Stanford until another is declared
                     perfected), every non-campus zone, the private home overlay, the 2D-map regions those
                     zones need and the flight world. Unlisted campuses are hidden by the app anyway, so their
                     packs would only fill the stick. The staged manifest.json lists just what was copied.
  --campuses all     every campus pack (what the agents' PPSSPP sandboxes see with PN_SHOW_UNLISTED=1).
  --public           leave out data/private/ (the home overlay). Use it for any package that leaves your hands:
                     the home data belongs on your own Memory Stick only.
  --preview FILE     personal packages only (default private/preview_campuses.txt, gitignored, one
                     universities.json id per line, # comments): those campuses are packed as if listed and the
                     installed config.ini gets "[campuses] preview = ..." so the app shows them. --public never
                     reads it, and refuses an explicit --preview.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess

REPO = Path(__file__).resolve().parent.parent
GAME = PurePosixPath("PSP", "GAME", "PSPNAV")
FAT32_MAX = (1 << 32) - 1
CLUSTER = 32 * 1024   # the PSP formats Memory Sticks over 2 GB with 32 KB FAT32 clusters
KEEP_ON_STICK = ("data/user/", "log.txt")   # the player's favourites and the app log: never pruned
PREVIEW_FILE = REPO / "private" / "preview_campuses.txt"
PREVIEW_MAX, PREVIEW_ID = 64, 40              # src/core/config.h CONFIG_PREVIEW_MAX / CONFIG_PREVIEW_ID
PREVIEW_RE = re.compile(r"[a-z0-9_-]+")

EXPECTED_SFO = {
    "TITLE": "PSP Nav",
    "BOOTABLE": 1,
    "CATEGORY": "MG",
    "MEMSIZE": 1,
    "DISC_ID": "PSPNV0001",
    "PSP_SYSTEM_VER": "6.60",
}


def check_eboot(path):
    with path.open("rb") as f:
        header = f.read(40)
        magic, _, *offsets = struct.unpack("<4s9I", header)
        if magic != b"\0PBP" or offsets != sorted(offsets) or not 40 <= offsets[0] < offsets[1]:
            raise ValueError("invalid PBP offsets")
        if offsets[-1] > path.stat().st_size or offsets[1] - offsets[0] > 64 * 1024:
            raise ValueError("invalid PBP size")
        f.seek(offsets[0])
        sfo = f.read(offsets[1] - offsets[0])
    magic, _, key_base, value_base, count = struct.unpack_from("<4s4I", sfo)
    if magic != b"\0PSF" or not 20 + count * 16 <= key_base <= value_base <= len(sfo):
        raise ValueError("invalid PARAM.SFO table")
    values = {}
    for i in range(count):
        key_off, kind, length, capacity, value_off = struct.unpack_from("<HHIII", sfo, 20 + i * 16)
        key = sfo[key_base + key_off:sfo.index(0, key_base + key_off, value_base)].decode("ascii")
        start = value_base + value_off
        if length > capacity or start + capacity > len(sfo) or key in values:
            raise ValueError("invalid PARAM.SFO entry")
        if kind == 0x0404 and length == 4:
            values[key], = struct.unpack_from("<I", sfo, start)
        elif kind == 0x0204 and length > 0 and sfo[start + length - 1] == 0:
            values[key] = sfo[start:start + length - 1].decode("utf-8")
        else:
            values[key] = None
    for key, expected in EXPECTED_SFO.items():
        actual = values.get(key)
        if actual != expected:
            raise ValueError(f"PARAM.SFO {key}={actual!r}, expected {expected!r}")
    print("PARAM.SFO " + " ".join(f"{key}={values[key]}" for key in EXPECTED_SFO))


def read_json(path):
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def filename(name):
    if not isinstance(name, str) or name in {"", ".", ".."} or "/" in name or "\\" in name or ":" in name:
        raise ValueError("invalid manifest filename")
    return name


def read_manifest(path):
    manifest = read_json(path)
    if manifest.get("format") != 1:
        raise ValueError(f"expected format 1 in {path.name}")
    manifest.setdefault("regions", [])
    manifest.setdefault("zones", [])
    return manifest


def zone_region(zone, regions):
    """The region a zone links to, as the app decides (app.c link_zone_regions): zone.json "region", else
    the first region whose bbox holds the zone origin. regions: {id: path of its region.json}."""
    if zone.get("region") in regions:
        return zone["region"]
    origin = zone.get("origin") or []
    if len(origin) >= 2:
        lat, lon = origin[0], origin[1]
        for rid, path in regions.items():
            if path.is_file():
                w, s, e, n = read_json(path).get("bbox", [0, 0, 0, 0])
                if w <= lon <= e and s <= lat <= n:
                    return rid
    return None


def read_preview(path):
    """Campus ids of a preview file (one per line, # comments, blanks ignored), as the app accepts them
    (config.c config_preview_parse): [a-z0-9_-], shorter than PREVIEW_ID, at most PREVIEW_MAX, no repeats.
    A missing file is an empty list; a bad line is an error (better than a campus silently missing)."""
    if path is None or not Path(path).is_file():
        return []
    ids = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        cid = line.split("#", 1)[0].strip()
        if not cid:
            continue
        if not PREVIEW_RE.fullmatch(cid) or len(cid) >= PREVIEW_ID:
            raise ValueError(f"{path}:{n}: bad campus id {cid!r} (use universities.json ids: a-z 0-9 _ -)")
        if cid not in ids:
            ids.append(cid)
    if len(ids) > PREVIEW_MAX:
        raise ValueError(f"{path}: {len(ids)} preview campuses, the app reads at most {PREVIEW_MAX}")
    return ids


def preview_config(data, ids):
    """data/config.ini with the [campuses] preview line appended (the app takes the last preview line)."""
    text = (data / "config.ini").read_bytes().decode("utf-8")
    return (text.rstrip("\n") + "\n\n[campuses]\npreview = " + ",".join(ids) + "\n").encode("utf-8")


def unlisted_drops(data, manifest, kept_private_zones, regions, preview=()):
    """Zones and regions the app's listing gate (app.c hide_unlisted) hides: the public lite campus zones
    (category "university") of rows with "listed": false, and their regions unless a kept zone uses them.
    Rows whose id is in preview (the personal preview tier) count as listed."""
    try:
        rows = read_json(data / "universities.json").get("universities", [])
    except FileNotFoundError:
        return set(), set()
    dropz, dropr = set(), set()
    for row in rows:
        if not isinstance(row, dict) or not row.get("id") or row.get("listed", True) or row["id"] in preview:
            continue
        for cand in (f"u_{row['id']}", row.get("zone"), row.get("region")):
            if not cand:
                continue
            if cand in manifest["zones"]:
                zjson = data / "zones" / cand / "zone.json"
                if zjson.is_file() and read_json(zjson).get("category") == "university":
                    dropz.add(cand)
            if cand in manifest["regions"]:
                dropr.add(cand)
    used = set()
    kept = [(data / "zones" / z / "zone.json") for z in manifest["zones"] if z not in dropz]
    kept += kept_private_zones
    for path in kept:
        if path.is_file():
            rid = zone_region(read_json(path), regions)
            if rid:
                used.add(rid)
    return dropz, dropr - used


def overlay_files(data, prefix, manifest):
    """Files of one manifest (public: prefix "", the private overlay: prefix "private/")."""
    files = set()
    root = PurePosixPath(prefix) if prefix else PurePosixPath()
    for kind, metadata, assets in (
        ("regions", "region.json", (("pak", "tiles.pak"),)),
        ("zones", "zone.json", (("pak", "chunks.pak"), ("height", "height.bin"))),
    ):
        for entry in manifest[kind]:
            folder = root / kind / filename(entry)
            path = folder / metadata
            files.add(path)
            if not (data / path).is_file():
                continue  # Report this missing metadata with the other missing files.
            item = read_json(data / path)
            for field, default in assets:
                files.add(folder / filename(item.get(field, default)))
            if kind == "zones":
                for optional in ("lights.bin", "ambient.json", "nav.bin", "water.bin", "skyline.bin"):  # night lights, ambient life, paths, water, hero skyline
                    if (data / folder / optional).is_file():
                        files.add(folder / optional)
                for vehicle in item.get("vehicles", []):
                    if "model" not in vehicle:
                        continue
                    variant = vehicle.get("variant", "default")
                    if variant == "default":
                        files.add(PurePosixPath("models", filename(vehicle["model"]) + ".pnmd"))
                    else:   # model.c: a variant lives in the private overlay
                        files.add(PurePosixPath("private", "models",
                                                f"{filename(vehicle['model'])}_{filename(variant)}.pnmd"))
                lm = root / "landmarks" / f"{entry}.json"
                if (data / lm).is_file():
                    files.add(lm)
                sim = root / "sim" / f"{entry}.gpx"
                if (data / sim).is_file():
                    files.add(sim)
    return files


class Plan:
    def __init__(self, files, manifest_bytes, dropped_zones, dropped_regions, private, preview=(), config_bytes=None):
        self.files = files                    # sorted PurePosixPath under data/
        self.manifest_bytes = manifest_bytes  # the staged manifest.json when it differs from data/'s, else None
        self.dropped_zones = dropped_zones
        self.dropped_regions = dropped_regions
        self.private = private
        self.preview = list(preview)          # campus ids packed and shown as if listed (personal only)
        self.config_bytes = config_bytes      # the staged config.ini (with the preview line), else None

    def staged(self, name):
        """The bytes to write for data/<name> when the package changes the file, else None."""
        if name == PurePosixPath("manifest.json"):
            return self.manifest_bytes
        if name == PurePosixPath("config.ini"):
            return self.config_bytes
        return None


def preview_only_zone(path):
    return path.is_file() and read_json(path).get("listed", True) is False


def install_files(data, campuses="listed", private=True, preview=()):
    """Plan the data/ part of the package (see the module docstring). preview: campus ids of the personal
    preview tier (read_preview); a public package must not get any."""
    preview = list(preview)
    if preview and not private:
        raise ValueError("a --public package never includes the personal preview campuses")
    manifest = read_manifest(data / "manifest.json")
    priv_manifest = None
    if private and (data / "private" / "manifest.json").is_file():
        priv_manifest = read_manifest(data / "private" / "manifest.json")
    regions = {r: data / "regions" / r / "region.json" for r in manifest["regions"]}
    priv_zones = []
    if priv_manifest:
        regions.update({r: data / "private" / "regions" / r / "region.json" for r in priv_manifest["regions"]
                        if r not in regions})
        priv_zones = [data / "private" / "zones" / z / "zone.json" for z in priv_manifest["zones"]]
    dropz, dropr = (unlisted_drops(data, manifest, priv_zones, regions, preview) if campuses == "listed"
                    else (set(), set()))
    for zid in manifest["zones"]:
        path = data / "zones" / zid / "zone.json"
        if zid not in preview and preview_only_zone(path):
            dropz.add(zid)
    public = dict(manifest, regions=[r for r in manifest["regions"] if r not in dropr],
                  zones=[z for z in manifest["zones"] if z not in dropz])

    files = {
        PurePosixPath(name) for name in (
            "manifest.json", "config.ini", "world/world.bin", "textures/default.ptx",
            "textures/world.ptx", "models/vehicles.json", "models/mercedes_190d.pnmd",
        )
    }
    for name in ("world/biomes.bin", "world/places.bin", "landmarks.json", "universities.json", "sim/walk.gpx"):
        if (data / name).is_file():
            files.add(PurePosixPath(name))
    for pattern in ("textures/*.ptx", "textures/*.mean", "models/*.pnmd"):
        files.update(PurePosixPath(p.relative_to(data).as_posix()) for p in data.glob(pattern))
    files |= overlay_files(data, "", public)
    if "stanford" in public["zones"]:
        files.add(PurePosixPath("sim/stanford.gpx"))
    if priv_manifest:
        files.add(PurePosixPath("private/manifest.json"))
        if (data / "private" / "landmarks.json").is_file():
            files.add(PurePosixPath("private/landmarks.json"))
        files |= overlay_files(data, "private/", priv_manifest)
        files.update(PurePosixPath(p.relative_to(data).as_posix()) for p in (data / "private").glob("models/*.pnmd"))
    elif not private:
        files = {f for f in files if f.parts[0] != "private"}   # variant models referenced by public zones
    missing = [name.as_posix() for name in sorted(files) if not (data / name).is_file()]
    if missing:
        raise ValueError("missing install files:\n  " + "\n  ".join(missing))
    big = [name.as_posix() for name in files if (data / name).stat().st_size > FAT32_MAX]
    if big:
        raise ValueError("files over the FAT32 4 GB limit: " + ", ".join(big))
    staged = None
    if dropz or dropr:
        staged = (json.dumps(public, indent=2) + "\n").encode("utf-8")
    config = preview_config(data, preview) if preview else None
    return Plan(sorted(files), staged, sorted(dropz), sorted(dropr), bool(priv_manifest), preview, config)


def digest_bytes(blob):
    return hashlib.sha256(blob).hexdigest()


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def sizes(eboot, data, plan):
    """(file count, bytes, bytes allocated on a 32 KB-cluster FAT32 stick) for EBOOT + data/ + SHA256SUMS."""
    lengths = [eboot.stat().st_size]
    for name in plan.files:
        blob = plan.staged(name)
        lengths.append(len(blob) if blob is not None else (data / name).stat().st_size)
    lengths.append(len(plan.files) * 100)   # SHA256SUMS.txt, about one 100-byte line per file
    alloc = sum(-(-n // CLUSTER) * CLUSTER for n in lengths)
    return len(lengths), sum(lengths), alloc


def fmt_bytes(n):
    return f"{n:,} B = {n / 1e6:,.1f} MB ({n / 2**20:,.1f} MiB)"


def report_sizes(eboot, data, preview=()):
    print("PSP Nav package size (EBOOT.PBP + data/ + SHA256SUMS.txt):")
    rows = []
    if preview:
        rows.append(("listed", True, preview, f"--campuses listed + {len(preview)} preview", " (your personal default)"))
    rows += [("listed", True, (), "--campuses listed" + (" (no preview)" if preview else ""),
              "" if preview else " (personal default)"),
             ("listed", False, (), "--campuses listed --public", " (public release)"),
             ("all", True, preview, "--campuses all", ""), ("all", False, (), "--campuses all --public", "")]
    for campuses, private, pv, label, note in rows:
        plan = install_files(data, campuses, private, pv)
        count, total, alloc = sizes(eboot, data, plan)
        print(f"  {label:<34} {count:>4} files  {fmt_bytes(total)}  on a 32 KB-cluster stick "
              f"{alloc / 1e6:,.1f} MB{note}")
    plan = install_files(data, "listed", True, preview)
    if preview:
        print(f"  preview campuses (private/preview_campuses.txt, personal only): {', '.join(preview)}")
    if plan.dropped_zones:
        print(f"  listed leaves out {len(plan.dropped_zones)} unlisted campus zone(s) and "
              f"{len(plan.dropped_regions)} region(s) the app hides anyway")


def inside_repo_unignored(path):
    """True when path lies in this git checkout and git would track it (a private package must never be
    somewhere it can be committed and published)."""
    try:
        path.resolve().relative_to(REPO)
    except ValueError:
        return False
    probe = path.resolve() / "pspnav-package-probe.txt"   # any file there: is the whole folder ignored?
    result = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", str(probe)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return result.returncode != 0


def stage(eboot, data, stick, verify_only, campuses="listed", private=True, prune=False, preview=()):
    if not stick.is_dir():
        raise ValueError(f"Memory Stick mount does not exist: {stick}")
    target = stick / GAME
    plan = install_files(data, campuses, private, preview)
    if plan.private and inside_repo_unignored(target):
        raise ValueError(f"{target} is inside the git checkout and not ignored: the private home overlay "
                         "must never land where it can be committed (use --public or a path outside the repo)")
    entries = [(eboot, None, PurePosixPath("EBOOT.PBP"))]
    for name in plan.files:
        blob = plan.staged(name)
        entries.append((data / name, blob, PurePosixPath("data") / name))
    inventory = []
    for source, blob, relative in entries:
        output = target / relative
        sha = digest_bytes(blob) if blob is not None else digest(source)
        if not verify_only:
            output.parent.mkdir(parents=True, exist_ok=True)
            if blob is not None:
                output.write_bytes(blob)
            elif not (output.is_file() and output.stat().st_size == source.stat().st_size and digest(output) == sha):
                shutil.copyfile(source, output)
        if not output.is_file() or digest(output) != sha:
            raise ValueError(f"checksum mismatch: {relative}")
        inventory.append(f"{sha}  {relative.as_posix()}\n")
    if not verify_only:
        (target / "SHA256SUMS.txt").write_text("".join(inventory), encoding="ascii")
    wanted = {relative.as_posix() for _, _, relative in entries} | {"SHA256SUMS.txt"}
    stale = sorted(p for p in target.rglob("*") if p.is_file()
                   and (rel := p.relative_to(target).as_posix()) not in wanted
                   and not rel.startswith(KEEP_ON_STICK) and p.name != ".DS_Store")
    if not private:
        leaked = [p for p in stale if p.relative_to(target).as_posix().startswith("data/private/")]
        if leaked and not prune:
            raise ValueError(f"{target} still holds the private overlay from an earlier package; rerun with --prune")
        preview_prefixes = tuple(f"data/zones/{zid}/" for zid in plan.dropped_zones
                                 if preview_only_zone(data / "zones" / zid / "zone.json"))
        if not prune and any(p.relative_to(target).as_posix().startswith(preview_prefixes) for p in stale):
            raise ValueError(f"{target} still holds a preview-only zone from an earlier package; rerun with --prune")
    if stale and prune and not verify_only:
        for p in stale:
            p.unlink()
        for d in sorted((p for p in target.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
            if not any(d.iterdir()):
                d.rmdir()
        print(f"Pruned {len(stale)} stale file(s) left by an earlier package")
    elif stale:
        print(f"Note: {len(stale)} file(s) from an earlier package are not part of this one (--prune removes them)")
    count, total, _ = sizes(eboot, data, plan)
    print(f"Verified {len(entries)} files in {target}: {fmt_bytes(total)}"
          f" [campuses {campuses}, {'with' if plan.private else 'without'} the private overlay]")
    if plan.preview:
        print(f"Preview campuses (personal, shown as listed): {', '.join(plan.preview)}")
    if plan.dropped_zones:
        print(f"Left out {len(plan.dropped_zones)} unlisted campus zone(s): {', '.join(plan.dropped_zones)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("eboot", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--stick", type=Path, help="Memory Stick root (or any folder): writes PSP/GAME/PSPNAV/")
    parser.add_argument("--campuses", choices=("listed", "all"), default="listed",
                        help="listed (default): only the campuses the player can see; all: every campus pack")
    parser.add_argument("--public", action="store_true", help="leave out the private home overlay (data/private/)")
    parser.add_argument("--preview", type=Path, default=None,
                        help="personal preview campus list (default private/preview_campuses.txt); never with --public")
    parser.add_argument("--size", action="store_true", help="print the package size of every option and exit")
    parser.add_argument("--prune", action="store_true", help="delete files an earlier package left on the stick")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only and not args.stick:
        parser.error("--verify-only requires --stick")
    if args.public and args.preview is not None:
        parser.error("--public never includes the personal preview campuses (drop --preview)")
    try:
        check_eboot(args.eboot)
        preview = [] if args.public else read_preview(PREVIEW_FILE if args.preview is None else args.preview)
        if args.size:
            report_sizes(args.eboot, args.data, preview)
        if args.stick:
            stage(args.eboot, args.data, args.stick, args.verify_only, args.campuses, not args.public, args.prune,
                  preview)
    except (OSError, KeyError, ValueError, struct.error) as error:
        parser.exit(1, f"PSP packaging: {error}\n")


if __name__ == "__main__":
    main()
