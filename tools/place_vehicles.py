#!/usr/bin/env python3
"""Place public drivable cars in zones that are already built, without a full rebuild.

New builds get them from build_zone (zone_vehicles.public_vehicles): a zone's `vehicles:` list in
regions.yaml, and the default car near the arrival point of a university campus. This post-pass does
the same for an existing zone using its chunks.pak colliders, height.bin and the cached OSM data, and
writes the public "vehicles" into zone.json (cars are not meshed into chunks, so nothing else changes).
University zones that already list vehicles are left alone; --zone replaces the public entries.
For a university zone it also re-picks the arrival yaw (spawn_view.sight_yaw: the longest free
sightline) and keeps the car clear of the arrival (spawn_view.arrival_keepout).

    python3 tools/place_vehicles.py --all            # every built u_* campus without vehicles
    python3 tools/place_vehicles.py --only mit,yale
    python3 tools/place_vehicles.py --zone stanford  # a regular zone's `vehicles:` list
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import osm_common as oc                     # noqa: E402
import pnfmt as F                           # noqa: E402
import zone_osm                             # noqa: E402
import spawn_view                           # noqa: E402
import zone_vehicles                        # noqa: E402
from build_universities_zones import UNIVERSITIES, OverpassCache, university_configs   # noqa: E402
from build_zone import Zone                 # noqa: E402


class _Chunk:
    def __init__(self, cols):
        self.colliders = [(r, 0.0) for r in cols]


class _Height:
    """y_at from a written height.bin (bilinear; good enough for the slope check)."""
    def __init__(self, path):
        data = path.read_bytes()
        magic, _, _, x0, z0, cell, nx, nz = struct.unpack_from("<4sHHfffII", data, 0)
        assert magic == b"PNHF"
        self.h = np.frombuffer(data, "<i2", nx * nz, struct.calcsize("<4sHHfffII")).reshape(nz, nx) / 10.0
        self.x0, self.z0, self.cell, self.nx, self.nz = x0, z0, cell, nx, nz

    def y_at(self, x, z):
        fx = min(max((x - self.x0) / self.cell, 0), self.nx - 1.001)
        fz = min(max((z - self.z0) / self.cell, 0), self.nz - 1.001)
        i, j = int(fx), int(fz)
        tx, tz = fx - i, fz - j
        h = self.h
        return (h[j, i] * (1 - tx) * (1 - tz) + h[j, i + 1] * tx * (1 - tz) +
                h[j + 1, i] * (1 - tx) * tz + h[j + 1, i + 1] * tx * tz)


def place(row, paloalto, data_dir, cache, force=False):
    rid = f"u_{row['id']}"
    zdir = data_dir / "zones" / rid
    zjp = zdir / "zone.json"
    if row.get("zone") or not zjp.exists():
        return None
    zj = json.loads(zjp.read_text())
    if zj.get("vehicles") and not force:
        print(f"{rid}: already has {len(zj['vehicles'])} vehicle(s)")
        return None
    region, zone, _ = university_configs(row, paloalto)
    Z = Zone(rid, cfg=zone, out_dir=str(zdir))
    osm = cache.load(rid, region["bbox"])
    ways, _, _, _ = zone_osm.from_osm(osm, zone["bbox"])
    chunks = {}
    for key, blob in F.read_chunk_pak(str(zdir / "chunks.pak"))[1].items():
        (cx, cz), _, cols = F.decode_chunk(blob)
        chunks[(cx, cz)] = _Chunk(cols)
    T = _Height(zdir / "height.bin")
    spawn = list(zj.get("default_spawn", [0, 0, 0])) + [0.0] * (3 - len(zj.get("default_spawn", [0, 0, 0])))
    obst = []
    for cd in chunks.values():
        for r, _ in cd.colliders:
            if len(r) >= 3:
                g = Polygon(r)
                obst.append(g if g.is_valid else g.buffer(0))
    yaw, free = spawn_view.sight_yaw(spawn[0], spawn[1], obst)
    if abs((yaw - spawn[2] + 180) % 360 - 180) > 0.5:
        print(f"{rid}: spawn yaw {spawn[2]:.0f} -> {yaw:.0f} (free sightline {free:.0f} m)")
    spawn[2] = yaw
    zj["default_spawn"] = spawn
    home_xz = None
    if zj.get("home"):
        lat0, lon0 = zj["origin"]
        kx = 111320.0 * np.cos(np.radians(lat0))
        home_xz = ((zj["home"][1] - lon0) * kx, -(zj["home"][0] - lat0) * 110574.0)
    v = zone_vehicles.public_vehicles(Z, T, chunks, ways, spawn, True, [], lambda m: print(f"  {m}"), rid,
                                      home_xz=home_xz)
    if not v:
        print(f"{rid}: no spot found")
        zj.pop("vehicles", None)
        zjp.write_text(json.dumps(zj, indent=2, ensure_ascii=False) + "\n")
        return None
    zj["vehicles"] = v
    zjp.write_text(json.dumps(zj, indent=2, ensure_ascii=False) + "\n")
    print(f"{rid}: {v[0]['model']} at ({v[0]['x']}, {v[0]['z']})")
    return v


def place_zone(zone_id, data_dir):
    """A regular (non-university) public zone: its regions.yaml `vehicles:` list."""
    from zone_common import load_zone_cfg
    cfg = load_zone_cfg(zone_id)
    if cfg.get("_private"):
        raise SystemExit("private zones: rebuild them with build_zone.py (hero props need the planner)")
    zdir = data_dir / "zones" / zone_id
    zjp = zdir / "zone.json"
    zj = json.loads(zjp.read_text())
    Z = Zone(zone_id, cfg=cfg, out_dir=str(zdir))
    if cfg.get("osm_source", "overpass") == "region":
        ways, _, _, _ = zone_osm.load_pbf(zone_id, cfg["bbox"], oc.fetch_region(cfg["region"]))
    else:
        ways, _, _ = zone_osm.load(zone_id, cfg["bbox"])
    chunks = {}
    for blob in F.read_chunk_pak(str(zdir / "chunks.pak"))[1].values():
        (cx, cz), _, cols = F.decode_chunk(blob)
        chunks[(cx, cz)] = _Chunk(cols)
    T = _Height(zdir / "height.bin")
    keep = [v for v in zj.get("vehicles", []) if v.get("variant", "default") != "default"]
    v = zone_vehicles.public_vehicles(Z, T, chunks, ways, zj.get("default_spawn", [0, 0, 0]), False, keep,
                                      lambda m: print(f"  {m}"), zone_id)
    zj["vehicles"] = keep + v
    if not zj["vehicles"]:
        zj.pop("vehicles")
    zjp.write_text(json.dumps(zj, indent=2, ensure_ascii=False) + "\n")
    print(f"{zone_id}: {len(v)} public vehicle(s)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sel = ap.add_mutually_exclusive_group(required=True)
    sel.add_argument("--only")
    sel.add_argument("--all", action="store_true")
    sel.add_argument("--zone", help="a regular zone id (its regions.yaml vehicles: list)")
    ap.add_argument("--force", action="store_true", help="replace an existing vehicles list")
    ap.add_argument("--data", type=Path, default=oc.REPO / "data")
    args = ap.parse_args(argv)
    if args.zone:
        place_zone(args.zone, args.data)
        return
    rows = {r["id"]: r for r in oc.load_config(UNIVERSITIES)["universities"]}
    ids = rows if args.all else [s.strip() for s in args.only.split(",")]
    paloalto = oc.load_config()["regions"]["paloalto"]
    cache = OverpassCache(oc.CACHE / "overpass", True)
    for uid in ids:
        try:
            place(rows[uid], paloalto, args.data, cache, args.force)
        except Exception as ex:          # one bad campus must not stop the rest
            print(f"u_{uid}: {ex}")


if __name__ == "__main__":
    main()
