#!/usr/bin/env python3
"""Building data from the campus simulators linked on stanfordsimulator.com/world.

Each loader turns one simulator's published data file into source records for campus_sources.apply():

    {"osm": "w/123" | None,           # the OSM element the record describes, when the sim keeps the id
     "rings": [[(lat, lon), ...], ...] | None,   # outer ring then holes; None = use the OSM footprint
     "height": m, "min_height": m | None, "roof_shape": "hipped" | ... | None, "roof_height": m | None,
     "wall_colour": "#rrggbb" | None, "roof_colour": "#rrggbb" | None,
     "parts": [record, ...] | None}   # LiDAR tiers of one OSM building (Berkeley)

The files are cached under tools/cache/sims/<sim>/ (gitignored) and fetched once. The user decided
(2026-12-07) that this data may be imported and published; every campus that uses it credits the author in
tools/campuses/<id>.yaml `credits:` and the zone shows it on arrival (zone.json `credits`).
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

import numpy as np

TOOLS = Path(__file__).resolve().parent
CACHE = TOOLS / "cache" / "sims"

SIMS = {
    "berkeley_sim": {
        "dir": "berkeley", "base": "https://berkeley-simulator.pages.dev/data/",
        "files": ["buildings.json.gz", "roofs.json.gz", "landmarks/manifest.json"],
        "origin": (37.87208, -122.25784),
    },
    "princeton_sim": {
        "dir": "princeton", "base": "https://www.princetonsimulator.com/data/environment/",
        "files": ["play-buildings.json"],
    },
    "imperial_sim": {
        "dir": "imperial", "base": "https://imperial-simulator.pages.dev/data/",
        "files": ["world.json"],
    },
}
UA = {"User-Agent": "psp-nav-pipeline/1.0 (campus data import)"}


def fetch(sim, *, offline=False):
    """Cached copies of the sim's data files -> {name: Path}. Downloads what is missing unless offline."""
    spec = SIMS[sim]
    root = CACHE / spec["dir"]
    out = {}
    for name in spec["files"]:
        path = root / Path(name).name
        if not path.is_file():
            if offline:
                raise FileNotFoundError(f"{sim}: {path} is not cached (run tools/sim_import.py --fetch {sim})")
            from downloads import download_file
            root.mkdir(parents=True, exist_ok=True)
            download_file(spec["base"] + name, path, headers=UA, timeout=60)
        out[Path(name).name] = path
    return out


def _hex(value):
    if not value:
        return None
    value = str(value).lstrip("#")
    return f"#{value.lower()}" if len(value) == 6 else None


def _to_ll(origin, xz):
    """Sim-local metres (x east, z south of the origin) -> [(lat, lon)] with the zone projection's maths."""
    from zone_common import Proj
    proj = Proj(*origin)
    xz = np.asarray(xz, float).reshape(-1, 2)
    lat, lon = proj.inv(xz[:, 0], xz[:, 1])
    return list(zip(lat.tolist(), lon.tolist()))


# Berkeley Simulator (rikh1l): OSM footprints + USGS 3DEP LiDAR heights, roof fits and colours.
# fmt: [osmid, style, baseY, wallHex, roofHex, nameIdx, levels, parts:[[h, roof, ridge, pitch, axis, outer, holes]]]
# h = eave above the base, ridge = ridge above the base, roof 0 flat 1 hip 2 gable 3 slab; the roof axis is
# always the footprint's long axis (checked over all 2,000 pitched parts), which is what Roof assumes.
BERKELEY_ROOF = {0: "flat", 1: "hipped", 2: "gabled", 3: "flat"}
# the sim's 12 style classes -> OSM building:material (campus_buildings.WALL_MATERIAL), None = leave to the style
BERKELEY_MATERIAL = {"classical": "stone", "brick": "brick", "stucco": "stucco", "concrete": "concrete",
                     "glass": "glass", "brutal": "concrete", "shingle": "wood", "church": "stone",
                     "industrial": "concrete", "apartment": "stucco"}


def berkeley(*, offline=False):
    files = fetch("berkeley_sim", offline=offline)
    data = json.load(gzip.open(files["buildings.json.gz"]))
    origin = SIMS["berkeley_sim"]["origin"]
    styles = data.get("styles", [])
    records = []
    for osm, style, _base, wall, roof, _name, _levels, parts in data["b"]:
        material = BERKELEY_MATERIAL.get(styles[style] if 0 <= style < len(styles) else None)
        recs = []
        for h, shape, ridge, _pitch, _axis, outer, holes in parts:
            if len(outer) < 6:
                continue
            shape = BERKELEY_ROOF.get(shape, "flat")
            top = float(ridge) if shape != "flat" and ridge and ridge > h else float(h)
            recs.append({
                "rings": [_to_ll(origin, np.asarray(outer) / 10)] + [_to_ll(origin, np.asarray(r) / 10) for r in holes if len(r) >= 6],
                "height": round(top, 2), "min_height": None,
                "roof_shape": shape, "roof_height": round(top - h, 2) if shape != "flat" else None,
                "wall_colour": _hex(wall), "roof_colour": _hex(roof), "wall_material": material,
            })
        if not recs:
            continue
        if len(recs) == 1:
            records.append(dict(recs[0], osm=osm, parts=None))
        else:
            tallest = max(recs, key=lambda r: r["height"])
            records.append(dict(tallest, osm=osm, rings=None, parts=recs))
    return records


def berkeley_landmarks(*, offline=False):
    """The sim's landmark manifest: [{name, replaces: ["w/1"], anchor: (lat, lon), radius}]."""
    files = fetch("berkeley_sim", offline=offline)
    origin = SIMS["berkeley_sim"]["origin"]
    out = []
    for lm in json.loads(files["manifest.json"].read_text())["landmarks"]:
        a = lm.get("anchor") or {}
        if "x" not in a:
            continue
        (lat, lon), = _to_ll(origin, [a["x"], a["z"]])
        out.append({"name": lm.get("name"), "replaces": lm.get("replaces", []), "anchor": (lat, lon), "radius": lm.get("r")})
    return out


# Princeton Simulator (Lester Yu): OSM elements with modelled heights (2015 NJ LiDAR, photographs).
def princeton(*, offline=False):
    files = fetch("princeton_sim", offline=offline)
    data = json.loads(files["play-buildings.json"].read_text())
    records = []
    for el in data["elements"]:
        model = el.get("model") or {}
        h = model.get("height")
        if not h or not 2 <= float(h) <= 200:
            continue
        osm = ("w/" if el["type"] == "way" else "r/") + str(el["id"])
        src = str(model.get("source", "")).lower()
        if "lidar" not in src and "pitched" not in src:
            continue            # plain "estimated" heights (often a 9.5 m default) lose to our own 3DEP fit
        records.append({"osm": osm, "rings": None, "parts": None, "height": float(h), "min_height": None,
                        "roof_shape": "gabled" if "pitched" in src else None, "roof_height": None,
                        "wall_colour": None, "roof_colour": None, "note": model.get("source")})
    return records


# Imperial Simulator (Kailun Li): OSM footprints (no ids) + Environment Agency LiDAR heights, colours,
# mansard roofs on the terraces. Local metres x east, z south of the origin (Queen's Tower).
# rs: 1 gable, 2 hip, 3 pyramid, 4 dome, 5 mansard (drawn as a steep hip here); m = min height.
IMPERIAL_ROOF = {1: "gabled", 2: "hipped", 3: "pyramidal", 4: "dome", 5: "hipped"}


def _material(wall):
    """London walls from the sim's colour: red/brown brick, else pale stucco or Portland stone."""
    if not wall:
        return None
    r, g, b = (int(wall.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    if r > g + 22 and r > b + 30:
        return "brick"
    return "stucco" if (r + g + b) / 3 > 200 else "stone"


def imperial(*, offline=False):
    files = fetch("imperial_sim", offline=offline)
    data = json.loads(files["world.json"].read_text())
    origin = tuple(data["origin"])
    records = []
    for b in data["buildings"]:
        rings = [_to_ll(origin, r) for r in b["r"] if len(r) >= 6]
        if not rings or not 1 <= float(b["h"]) <= 200:
            continue
        shape = IMPERIAL_ROOF.get(b.get("rs"))
        rh = b.get("rh")
        records.append({
            "osm": None, "rings": rings, "parts": None, "height": float(b["h"]),
            "min_height": float(b["m"]) if b.get("m") else None,
            "roof_shape": shape or "flat", "roof_height": float(rh) if shape and rh else None,
            "wall_colour": _hex(b.get("c")), "roof_colour": _hex(b.get("rc")), "wall_material": _material(b.get("c")),
        })
    return records


def imperial_extras(*, offline=False):
    """Landmark parameters and the named facade specs (for the style profile / landmark config)."""
    files = fetch("imperial_sim", offline=offline)
    data = json.loads(files["world.json"].read_text())
    origin = tuple(data["origin"])
    marks = {}
    for name, lm in data["landmarks"].items():
        (lat, lon), = _to_ll(origin, [lm["x"], lm["z"]])
        marks[name] = dict(lm, lat=lat, lon=lon)
    return {"landmarks": marks, "facades": data.get("facades", [])}


LOADERS = {"berkeley_sim": berkeley, "princeton_sim": princeton, "imperial_sim": imperial}


def _plugins():
    """More sims as one file each: tools/sim_loaders/<name>.py with SIMS = {...} (as above) and LOADERS =
    {"<name>_sim": fn(*, offline=False) -> records}; fetch() and the loaders share the cache layout."""
    import importlib
    root = TOOLS / "sim_loaders"
    for path in sorted(root.glob("*.py")) if root.is_dir() else []:
        if path.stem.startswith("_"):
            continue
        module = importlib.import_module(f"sim_loaders.{path.stem}")
        SIMS.update(getattr(module, "SIMS", {}))
        LOADERS.update(getattr(module, "LOADERS", {}))


_plugins()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fetch", nargs="*", metavar="SIM", help=f"download (one of {', '.join(SIMS)}; default all)")
    ap.add_argument("--summary", action="store_true", help="print record counts per sim")
    args = ap.parse_args(argv)
    if args.fetch is not None:
        for sim in args.fetch or SIMS:
            print(sim, {k: str(v) for k, v in fetch(sim).items()})
    if args.summary:
        for sim, load in LOADERS.items():
            try:
                recs = load(offline=True)
            except FileNotFoundError as e:
                print(e)
                continue
            pitched = sum(1 for r in recs if (r.get("roof_shape") or "flat") != "flat")
            print(f"{sim}: {len(recs)} records, {sum(1 for r in recs if r['osm'])} with OSM ids, "
                  f"{sum(1 for r in recs if r.get('parts'))} multi-part, {pitched} pitched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
