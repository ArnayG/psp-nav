#!/usr/bin/env python3
"""Inspect a PSP Nav EBOOT and stage or verify its public data files."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import struct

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


def install_files(data):
    manifest = read_json(data / "manifest.json")
    if manifest.get("format") != 1:
        raise ValueError("expected data manifest format 1")
    files = {
        PurePosixPath(name) for name in (
            "manifest.json", "config.ini", "world/world.bin", "textures/default.ptx",
            "textures/world.ptx", "models/vehicles.json", "models/mercedes_190d.pnmd",
        )
    }
    for name in ("world/biomes.bin", "world/places.bin"):
        if (data / name).is_file():
            files.add(PurePosixPath(name))
    for kind, metadata, assets in (
        ("regions", "region.json", (("pak", "tiles.pak"),)),
        ("zones", "zone.json", (("pak", "chunks.pak"), ("height", "height.bin"))),
    ):
        for entry in manifest[kind]:
            name = filename(entry)
            folder = PurePosixPath(kind, name)
            path = folder / metadata
            files.add(path)
            if not (data / path).is_file():
                continue  # Report this missing metadata with the other missing files.
            item = read_json(data / path)
            for field, default in assets:
                files.add(folder / filename(item.get(field, default)))
            if kind == "zones":
                for optional in ("lights.bin", "ambient.json", "nav.bin", "water.bin"):  # night lights, ambient life, paths, water
                    if (data / folder / optional).is_file():
                        files.add(folder / optional)
                for vehicle in item.get("vehicles", []):
                    if vehicle.get("variant", "default") == "default" and "model" in vehicle:
                        files.add(PurePosixPath("models", filename(vehicle["model"]) + ".pnmd"))
    if "stanford" in manifest["zones"]:
        files.add(PurePosixPath("sim/stanford.gpx"))
    for pattern in ("landmarks.json", "universities.json", "landmarks/*.json", "sim/*.gpx",
                    "textures/*.ptx", "textures/*.mean", "models/*.pnmd"):
        files.update(PurePosixPath(p.relative_to(data).as_posix()) for p in data.glob(pattern))
    missing = [name.as_posix() for name in sorted(files) if not (data / name).is_file()]
    if missing:
        raise ValueError("missing install files:\n  " + "\n  ".join(missing))
    return sorted(files)


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def stage(eboot, data, stick, verify_only):
    if not stick.is_dir():
        raise ValueError(f"Memory Stick mount does not exist: {stick}")
    pairs = [(eboot, PurePosixPath("EBOOT.PBP"))]
    pairs.extend((data / name, PurePosixPath("data") / name) for name in install_files(data))
    target = stick / "PSP" / "GAME" / "PSPNAV"
    inventory = []
    for source, relative in pairs:
        output = target / relative
        sha = digest(source)
        if not verify_only:
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, output)
        if digest(output) != sha:
            raise ValueError(f"checksum mismatch: {relative}")
        inventory.append(f"{sha}  {relative.as_posix()}\n")
    if not verify_only:
        (target / "SHA256SUMS.txt").write_text("".join(inventory), encoding="ascii")
    print(f"Verified {len(pairs)} files in {target}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("eboot", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--stick", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only and not args.stick:
        parser.error("--verify-only requires --stick")
    try:
        check_eboot(args.eboot)
        if args.stick:
            stage(args.eboot, args.data, args.stick, args.verify_only)
    except (OSError, KeyError, ValueError, struct.error) as error:
        parser.exit(1, f"PSP packaging: {error}\n")


if __name__ == "__main__":
    main()
