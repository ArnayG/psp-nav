#!/usr/bin/env python3
"""Build a walkable PSP Nav neighbourhood from a US street address."""
import argparse
import configparser
import fcntl
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlencode

import numpy as np
from PIL import Image, ImageOps
import requests
from shapely.geometry import LineString, Point, box, mapping
import yaml

import osm_common as oc
import style_profile as styles
from downloads import DownloadError
from zone_common import Proj

STAGES = ("geocode", "osm", "streetview", "style", "build", "preview")
PAK_LIMIT = 160_000_000
STATE_URL = "https://download.geofabrik.de/north-america/us/{}-latest.osm.pbf"
STREETVIEW_URL = "https://maps.googleapis.com/maps/api/streetview"
STATES = dict(item.split(":") for item in """
AL:alabama AK:alaska AZ:arizona AR:arkansas CA:california CO:colorado CT:connecticut
DE:delaware DC:district-of-columbia FL:florida GA:georgia HI:hawaii ID:idaho IL:illinois
IN:indiana IA:iowa KS:kansas KY:kentucky LA:louisiana ME:maine MD:maryland
MA:massachusetts MI:michigan MN:minnesota MS:mississippi MO:missouri MT:montana
NE:nebraska NV:nevada NH:new-hampshire NJ:new-jersey NM:new-mexico NY:new-york
NC:north-carolina ND:north-dakota OH:ohio OK:oklahoma OR:oregon PA:pennsylvania
RI:rhode-island SC:south-carolina SD:south-dakota TN:tennessee TX:texas UT:utah
VT:vermont VA:virginia WA:washington WV:west-virginia WI:wisconsin WY:wyoming
""".split())


def read_yaml(path):
    return yaml.safe_load(path.read_text())


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(content.encode() if isinstance(content, str) else content)
            tmp.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def write_yaml(path, data):
    atomic_write(path, yaml.safe_dump(data, sort_keys=False))


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def file_stamp(path):
    if path.is_file():
        stat = path.stat()
        return (stat.st_size, stat.st_mtime_ns)
    return None


def state_code(value):
    value = value.strip().lower().replace(" ", "-")
    code = value.upper()
    if code in STATES:
        return code
    return next((code for code, name in STATES.items() if name == value), None)


def split_address(address, state=None, city=None):
    parts = [part.strip() for part in address.split(",")]
    street = re.fullmatch(r"(\d+)\s+(.+)", parts[0])
    zip_code = None
    if len(parts) > 1:
        tail = re.fullmatch(r"(.+?)(?:\s+(\d{5})(?:-\d{4})?)?", parts[-1])
        if tail and (code := state_code(tail[1])):
            state, zip_code = state or code, tail[2]
            parts.pop()
        elif tail:
            city_state = re.fullmatch(r"(.+?)\s+([A-Za-z]{2})", tail[1])
            if city_state and (code := state_code(city_state[2])):
                city, state, zip_code = city or city_state[1], state or code, tail[2]
            elif tail[2]:
                parts[-1], zip_code = tail.groups()
    city = city or (parts[1] if len(parts) > 1 else None)
    if not street:
        raise ValueError("enter a street number followed by a street name")
    return int(street[1]), street[2], city, state_code(state) if state else None, zip_code


def bounds(place, radius_m):
    proj = Proj(place["lat"], place["lon"])
    lat, lon = place["lat"], place["lon"]
    return [lon - radius_m / proj.kx, lat - radius_m / proj.kz,
            lon + radius_m / proj.kx, lat + radius_m / proj.kz]


def online_geocode(address):
    """Explicit opt-in US Census address lookup."""
    url = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
    try:
        response = requests.get(url, params={"address": address, "benchmark": "Public_AR_Current",
                                             "format": "json"}, timeout=35)
        response.raise_for_status()
        matches = response.json()["result"]["addressMatches"]
    except (requests.RequestException, ValueError, KeyError):
        raise ValueError("online geocoding failed") from None
    if not matches:
        return None
    match = matches[0]
    return {"lat": match["coordinates"]["y"], "lon": match["coordinates"]["x"],
            "state": match["addressComponents"]["state"], "method": "Census online"}


def photo_map(directory):
    return {p.stem: p for p in sorted(directory.glob("*")) if p.suffix.lower() in styles.IMAGE_SUFFIXES}


def sample_streets(osm, place, bbox):
    proj = Proj(place["lat"], place["lon"])
    west, south, east, north = bbox
    xmin, zmax = proj.fwd(south, west)
    xmax, zmin = proj.fwd(north, east)
    extent = box(xmin, zmin, xmax, zmax)
    lines = []
    for way in osm.lines:
        if way.tags.get("highway") not in ("residential", "living_street", "unclassified"):
            continue
        lon, lat = way.geom.xy
        x, z = proj.fwd(lat, lon)
        clipped = LineString(zip(x, z)).intersection(extent)
        parts = [clipped] if clipped.geom_type == "LineString" else getattr(clipped, "geoms", [])
        lines.extend(part for part in parts if part.geom_type == "LineString" and part.length > 1)
    def sample(point, heading, target=False):
        lat, lon = proj.inv(point.x, point.y)
        return {"lat": float(lat), "lon": float(lon), "heading": round(heading % 360, 1), "target": target}

    target = Point(0, 0)
    nearest = min(lines, key=lambda line: line.distance(target), default=None)
    points = []
    if nearest is not None and nearest.distance(target) < 100:
        distance = nearest.project(target)
        span = min(36, nearest.length)
        start = min(max(distance - span / 2, 0), nearest.length - span)
        for i in range(4):
            point = nearest.interpolate(start + span * i / 3)
            points.append(sample(point, math.degrees(math.atan2(-point.x, point.y)), True))
    else:
        # The metadata lookup can snap these four approaches to a nearby road.
        for heading in (0, 90, 180, 270):
            angle = math.radians(heading)
            points.append(sample(Point(-12 * math.sin(angle), 12 * math.cos(angle)), heading, True))
    pairs = []
    for line in lines:
        count = max(1, round(line.length / 60))
        for i in range(count):
            distance = (i + 0.5) * line.length / count
            point = line.interpolate(distance)
            before, after = line.interpolate(distance - 0.5), line.interpolate(distance + 0.5)
            bearing = math.degrees(math.atan2(after.x - before.x, before.y - after.y))
            pairs.append([sample(point, bearing - 90), sample(point, bearing + 90)])
    if len(pairs) > 98:
        pairs = [pairs[i * len(pairs) // 98] for i in range(98)]
    return [dict(point, id=f"view_{i:03d}_{fingerprint(point)[:8]}")
            for i, point in enumerate(points + [p for pair in pairs for p in pair])]


def fetch_photos(points, image_dir, key, place=None):
    """Resume individual API lookups and fetch at most one image per panorama."""
    image_dir.mkdir(parents=True, exist_ok=True)
    progress_path = image_dir / "api.yaml"
    progress = (read_yaml(progress_path) or {}) if progress_path.exists() else {}
    progress = {p["id"]: progress[p["id"]] for p in points if p["id"] in progress
                and progress[p["id"]]["point"] == p
                and (not progress[p["id"]].get("image") or (image_dir / progress[p["id"]]["image"]).is_file())}
    seen = {p["pano"] for p in progress.values() if p.get("image")}
    for point in points:
        ident = point["id"]
        if ident in progress:
            continue
        location = f'{point["lat"]:.7f},{point["lon"]:.7f}'
        try:
            response = requests.get(f"{STREETVIEW_URL}/metadata",
                                    params={"location": location, "key": key}, timeout=30)
            response.raise_for_status()
            meta = response.json()
            status = meta.get("status")
            if status not in ("OK", "ZERO_RESULTS", "NOT_FOUND"):
                raise ValueError("Street View metadata request was rejected")
            record = {"point": point}
            if status == "OK":
                pano = meta["pano_id"]
                record["pano"] = pano
                if pano not in seen:
                    heading = point["heading"]
                    location = meta.get("location")
                    if place and point.get("target") and location and {"lat", "lng"} <= location.keys():
                        proj = Proj(location["lat"], location["lng"])
                        x, z = proj.fwd(place["lat"], place["lon"])
                        if math.hypot(x, z) > 0.5:
                            heading = round(math.degrees(math.atan2(x, -z)) % 360, 1)
                    response = requests.get(STREETVIEW_URL, params={"pano": pano, "key": key, "size": "640x400",
                                            "fov": 90, "heading": heading, "return_error_code": "true"}, timeout=40)
                    response.raise_for_status()
                    with Image.open(BytesIO(response.content)) as image:
                        image.verify()
                    record["image"] = f"{ident}.jpg"
                    atomic_write(image_dir / record["image"], response.content)
                    record.update(location=location, heading=heading)
                    seen.add(pano)
        except (requests.RequestException, OSError, KeyError, ValueError):
            raise ValueError("Street View request failed") from None
        progress[ident] = record
        write_yaml(progress_path, progress)
    return progress


def write_todo(path, image_dir, points):
    rows = ["# Street View screenshots", "", f"Save screenshots in `{image_dir}`.", "",
            "| Filename | Google Maps |", "| --- | --- |"]
    for p in points:
        query = urlencode({"api": 1, "map_action": "pano", "viewpoint": f'{p["lat"]:.7f},{p["lon"]:.7f}',
                           "heading": p["heading"]}, safe=",")
        rows.append(f'| `{p["id"]}.jpg` | [Open panorama](https://www.google.com/maps/@?{query}) |')
    atomic_write(path, "\n".join(rows) + "\n")


def nearest_profile(profiles, state, osm, place):
    houses = [f for f in osm.areas if f.tags.get("building") in
              {"house", "detached", "semidetached_house", "residential", "bungalow", "yes", "terrace"}]
    proj = Proj(place["lat"], place["lon"])
    years = [int(match[0]) for f in houses if (match := re.search(r"\b(?:18|19|20)\d\d\b", f.tags.get("start_date", "")))]
    areas = [f.geom.area * proj.kx * proj.kz for f in houses]
    era = float(np.median(years)) if years else None
    area = float(np.median(areas)) if areas else None
    region = "southeast" if state in {"FL", "GA", "AL", "SC", "MS", "LA"} else "midwest"
    def distance(profile):
        return ((3 if profile.get("region") != region else 0)
                + (abs(era - profile["era"]) / 30 if era is not None and "era" in profile else 0)
                + (abs(math.log(area / profile["footprint_m2"])) if area and profile.get("footprint_m2") else 0))
    return min(profiles, key=lambda profile: (distance(profile), profile["id"] != styles.DEFAULT, profile["id"]))


def vision_profile(profile, command, image_dir):
    try:
        proc = subprocess.run([*shlex.split(command), str(image_dir)], capture_output=True,
                              text=True, timeout=180, check=True)
        result = yaml.safe_load(proc.stdout)
        if not isinstance(result, dict):
            raise ValueError("expected a mapping")
        for key in ("house_types", "features", "lot"):
            if key in result:
                profile[key] = ({**profile[key], **result[key]} if isinstance(profile[key], dict) else result[key])
        if "front_brick_share" in result.get("materials", {}):
            profile["materials"]["front_brick_share"] = result["materials"]["front_brick_share"]
        return styles.validate_profile(profile)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, yaml.YAMLError):
        raise ValueError("vision_cmd failed or returned invalid profile YAML") from None


def edit_config(path, ident, entries, known):
    """Update just the generated YAML entries, preserving existing text and comments."""
    source = path.read_text() if path.exists() else ""
    if not source.strip():
        return yaml.safe_dump({kind: {ident: entry} for kind, entry in entries.items()}, sort_keys=False)
    tree = yaml.compose(source)
    current = yaml.safe_load(source)
    changes = []
    append = ""
    def line_end(node):
        if isinstance(node, yaml.MappingNode) and node.value and not node.flow_style:
            return line_end(node.value[-1][1])
        if isinstance(node, yaml.SequenceNode) and node.value and not node.flow_style:
            return line_end(node.value[-1])
        end = source.find("\n", node.end_mark.index)
        return len(source) if end == -1 else end + 1

    for kind, entry in entries.items():
        group = (current.get(kind) or {})
        if ident in group and group[ident] not in (known.get(kind), entry):
            raise ValueError(f"the ID already exists in {kind}; choose a new ID")
        existing = next((node for key, node in tree.value if key.value == kind), None)
        block = yaml.safe_dump({ident: entry}, sort_keys=False)
        indent = existing.value[0][0].start_mark.column if group and not existing.flow_style else 2
        block = "".join(" " * indent + line for line in block.splitlines(keepends=True))
        if existing is None:
            append += f"{kind}:\n{block}"
        elif not group:
            key = next(key for key, node in tree.value if node is existing)
            start = key.start_mark.index
            stop = line_end(existing)
            changes.append((start, stop, f"{kind}:\n{block}"))
        elif existing.flow_style:
            replacement = yaml.safe_dump({kind: {**group, ident: entry}}, sort_keys=False)
            key = next(key for key, node in tree.value if node is existing)
            changes.append((key.start_mark.index, existing.end_mark.index, replacement.rstrip()))
        else:
            row = next(((key, val) for key, val in existing.value if key.value == ident), None)
            if row is None:
                start = stop = line_end(existing.value[-1][1])
            else:
                key, val = row
                start = key.start_mark.index - key.start_mark.column
                stop = line_end(val)
            if start and source[start - 1] != "\n":
                block = "\n" + block
            changes.append((start, stop, block))
    for start, stop, replacement in sorted(changes, reverse=True):
        source = source[:start] + replacement + source[stop:]
    updated = source + ("\n" if not source.endswith("\n") else "") + append
    parsed = yaml.safe_load(updated)
    for kind, entry in entries.items():
        if parsed[kind].get(ident) != entry or {k: v for k, v in parsed[kind].items() if k != ident} != {
                k: v for k, v in (current.get(kind) or {}).items() if k != ident}:
            raise ValueError("could not safely append neighbourhood config")
    return updated


class Pipeline:
    def __init__(self, args, repo=oc.REPO):
        self.args = args
        self.repo = Path(repo)
        self.ident = args.id
        self.private = self.repo / "private"
        self.root = self.private if args.private else self.repo / "tools"
        self.place_dir = self.root / "places" / self.ident
        self.private_place = self.private / "places" / self.ident
        self.data = self.repo / "data"
        if args.private:
            self.data /= "private"
        self.cache = self.repo / "tools" / "cache"
        self.source_options = self.private_place / "sources.yaml"
        self.config = self.root / "regions.yaml"
        self.place_path = self.place_dir / "place.yaml"
        self.osm_path = self.place_dir / "neighborhood.osm.pbf"
        self.views_path = self.place_dir / "views.yaml"
        self.todo = self.place_dir / "streetview_todo.md"
        self.profile_path = self.place_dir / "style_profiles" / f"{self.ident}.yaml"
        self.budget_path = self.place_dir / "budget.yaml"
        self.compare = self.private_place / "compare"
        self.state_path = self.place_dir / "stages.yaml"
        self.keys = configparser.ConfigParser(interpolation=None)
        self.keys.read(self.private / "keys.ini")
        self.key = self.keys.get("google", "streetview_key", fallback="").strip()
        self.vision = self.keys.get("style", "vision_cmd", fallback="").strip()

    def cached(self, stage, inputs, products, action, valid=True):
        signature = fingerprint([1, inputs() if callable(inputs) else inputs])
        if valid and self.state.get(stage) == signature and all(path.is_file() for path in products):
            print(f"{stage} cached")
            return
        print(f"{stage} running")
        action()
        if not all(path.is_file() for path in products):
            raise ValueError(f"{stage} did not produce all of its artifacts")
        self.state[stage] = fingerprint([1, inputs()]) if callable(inputs) else signature
        write_yaml(self.state_path, self.state)

    def state_pbf(self, state):
        if self.args.pbf:
            return self.args.pbf
        return self.cache / f"{STATES[state]}-latest.osm.pbf"

    def tiger_sources(self, zip_code):
        if self.args.tiger:
            return [self.args.tiger]
        return sorted(self.cache.glob("**/*addrfeat.zip")) if zip_code else []

    def geocode_inputs(self):
        args = self.args
        _, _, _, state, zip_code = split_address(args.address, args.state, args.city)
        sources = {self.state_pbf(state) if state else args.pbf}
        if args.online_geocode and self.place_path.is_file():
            sources.add(self.state_pbf(read_yaml(self.place_path)["state"]))
        files = sorted(p for p in sources if p is not None) + self.tiger_sources(zip_code)
        return [args.address, args.state, args.city, args.online_geocode, args.tiger,
                [(p, file_stamp(p)) for p in files]]

    def geocode(self):
        from find_address import locate, snap_to_building, tiger_locate

        args = self.args
        if args.address is None:
            raise ValueError("an address is required for the geocode stage")
        number, street, city, state, zip_code = split_address(args.address, args.state, args.city)
        if state is None and not args.online_geocode:
            raise ValueError("include a US state in the address or pass --state")
        src = self.state_pbf(state) if state else args.pbf
        local = locate(str(src), number, street, city) if src and src.is_file() else None
        if local is None or not local["method"].startswith(("exact", "interpolated")):
            if args.tiger and not args.tiger.is_file():
                raise ValueError("the supplied TIGER archive does not exist")
            for tiger in self.tiger_sources(zip_code):
                hit = tiger_locate(tiger, number, street, zip_code=zip_code if not args.tiger else None)
                if hit is not None:
                    local = hit
                    break
        if args.online_geocode and (local is None or local["method"].startswith(("nearest", "street midpoint"))):
            online = online_geocode(args.address)
            if online is not None:
                local = online
                state = state_code(online["state"])
                if state is None:
                    raise ValueError("online geocoder returned an unsupported state")
                src = self.state_pbf(state)
        if local is None:
            raise ValueError("address not found offline; provide the cached state extract or a county TIGER archive")
        if state is None:
            raise ValueError("a US state is required")
        if src and src.is_file():
            # Crop before matching so even the largest state extract is parsed locally at small scale.
            with TemporaryDirectory(dir=self.place_dir) as scratch:
                nearby = Path(scratch) / "nearby.osm.pbf"
                oc._clip_pbf(src, bounds(local, 160), nearby)
                if local.get("building"):
                    osm = oc.load_osm(nearby)
                    footprint = next((f.geom for f in osm.areas if f"way/{f.osm_id}" == local["osm"]
                                      and f.osm_type == "way" and "building" in f.tags), None)
                    if footprint is not None:
                        local["footprint"] = mapping(footprint)
                else:
                    local = snap_to_building(nearby, local)
        place = {"lat": float(local["lat"]), "lon": float(local["lon"]), "state": state,
                 "footprint": local.get("footprint")}
        write_yaml(self.place_path, place)
        if local["method"].startswith(("street midpoint", "nearest")):
            print("geocode used an approximate street match")

    def clip_osm(self, place, bbox):
        src = self.state_pbf(place["state"])
        if not src.is_file():
            if self.args.pbf:
                raise ValueError("the supplied state extract does not exist")
            src.parent.mkdir(parents=True, exist_ok=True)
            oc._download_file(STATE_URL.format(STATES[place["state"]]), src)
        oc._clip_pbf(src, bbox, self.osm_path)

    def streetview(self, place, bbox, mode, image_dir):
        if mode == "off":
            write_yaml(self.views_path, [])
            self.todo.unlink(missing_ok=True)
            return
        points = sample_streets(oc.load_osm(self.osm_path, bbox=bbox), place, bbox)
        image_dir.mkdir(parents=True, exist_ok=True)
        if mode == "browser":
            write_todo(self.todo, image_dir.relative_to(self.repo), points)
        else:
            progress = fetch_photos(points, image_dir, self.key, place)
            for point in points:
                record = progress[point["id"]]
                location = record.get("location")
                if location and "lat" in location and "lng" in location:
                    point.update(lat=location["lat"], lon=location["lng"], heading=record["heading"])
            self.todo.unlink(missing_ok=True)
        write_yaml(self.views_path, points)

    def style_candidates(self):
        profiles = {p.stem: p for p in styles.PROFILES.glob("*.yaml") if not p.stem.startswith("campus_")}
        if self.args.private:
            profiles.update({p.stem: p for p in (self.private / "style_profiles").glob("*.yaml")})
        requested = self.state["profile_choice"]
        if requested != "auto" and requested not in profiles:
            raise ValueError("unknown style profile ID")
        paths = [profiles[requested]] if requested != "auto" else sorted(profiles.values())
        return [styles.load_profile(p, public=not self.args.private) for p in paths]

    def fit_style(self, place, photos, profiles):
        requested = self.state["profile_choice"]
        if requested == "auto":
            base = nearest_profile(profiles, place["state"],
                                   oc.load_osm(self.osm_path), place)
        else:
            base = profiles[0]
        fitted = styles.fit_profile(photos, base) if photos else base
        if photos and self.vision:
            fitted = vision_profile(fitted, self.vision, photos[0].parent)
        if not self.args.private:
            fitted = styles.portable_neighborhood(fitted)
        else:
            fitted = dict(fitted, source_profile=base["id"])
        write_yaml(self.profile_path, dict(fitted, id=self.ident))

    def build_paths(self, data):
        return [data / "regions" / self.ident / f for f in ("tiles.pak", "region.json")] + [
            data / "zones" / self.ident / f for f in ("chunks.pak", "height.bin", "zone.json")] + [
            data / "sim" / f"{self.ident}.gpx"]

    def check_id(self):
        other = (self.repo / "tools" if self.args.private else self.private) / "regions.yaml"
        if other.exists():
            config = read_yaml(other) or {}
            if any(self.ident in (config.get(kind) or {}) for kind in ("regions", "zones")):
                raise ValueError("the ID exists in the other overlay; choose a new ID")

    def build(self, place, radius_m):
        import build_tiles
        import build_zone
        from fetch_dem import Dem, fetch_from_tiles, PAD_DEG
        import make_sim_route
        import pack
        from zone_osm import SOURCE_RECORD

        profile = styles.load_profile(self.profile_path)
        self.check_id()
        known_path = self.place_dir / "published.yaml"
        pending_path = self.place_dir / "pending_build.yaml"
        known = read_yaml(known_path) if known_path.exists() else {}
        if pending_path.exists() and self.config.exists():
            pending = read_yaml(pending_path)
            config = read_yaml(self.config)
            for kind, entry in pending.items():
                if (config.get(kind) or {}).get(self.ident) == entry:
                    known[kind] = entry
        entries = self.entries(place, radius_m, profile["base_style"])
        edit_config(self.config, self.ident, entries, known)
        attempts = []
        failed = self.place_dir / "budget_failed.yaml"
        with TemporaryDirectory(dir=self.place_dir) as scratch:
            work = Path(scratch)
            for _ in range(10):
                entries = self.entries(place, radius_m, profile["base_style"])
                region, zone = entries["regions"], entries["zones"]
                bbox = tuple(zone["bbox"])
                src = self.osm_path
                if attempts:
                    src = work / "reduced.osm.pbf"
                    oc._clip_pbf(self.osm_path, bbox, src)
                dem_paths = (self.place_dir / "dem.tif", self.place_dir / "dem.json")
                dem_tag = self.place_dir / "dem_bbox.yaml"
                dem_bbox = [v + sign * PAD_DEG * 3 for v, sign in zip(bbox, (-1, -1, 1, 1))]
                if not all(p.is_file() for p in (*dem_paths, dem_tag)) or read_yaml(dem_tag) != dem_bbox:
                    fetch_from_tiles(self.ident, dem_bbox, paths=dem_paths, tile_dir=self.cache / "dem3dep")
                    write_yaml(dem_tag, dem_bbox)
                # one local parse of the clipped extract feeds both builders (nothing goes to Overpass)
                osm = oc.load_osm(src, bbox=tuple(region["bbox"]))
                osm.source = self.osm_path.absolute()
                tiles, _ = build_tiles.build_region(self.ident, cfg=region, osm=osm,
                                                    out_dir=work / "regions" / self.ident)
                zone_report = work / "zone_report.json"
                report = build_zone.build(self.ident, cfg=zone, osm=osm, dem=Dem(self.ident, paths=dem_paths),
                                          out_dir=str(work / "zones" / self.ident))
                zone_report.write_text(json.dumps(report, indent=1, default=float))
                attempt = {"radius_m": round(radius_m, 2), "tiles_bytes": tiles.stat().st_size,
                           "chunks_bytes": (work / "zones" / self.ident / "chunks.pak").stat().st_size}
                total = attempt["tiles_bytes"] + attempt["chunks_bytes"]
                attempts.append(attempt)
                if total <= PAK_LIMIT:
                    break
                factor = min(0.85, 0.92 * math.sqrt(PAK_LIMIT / total))
                print(f"build paks total {total / 1e6:.1f} MB; reducing radius to {radius_m * factor:.0f} m")
                radius_m *= factor
                if radius_m < 60:
                    write_yaml(failed, {"limit_bytes": PAK_LIMIT, "attempts": attempts})
                    raise ValueError("neighbourhood exceeds the pak budget at the minimum retry radius")
            else:
                write_yaml(failed, {"limit_bytes": PAK_LIMIT, "attempts": attempts})
                raise ValueError("neighbourhood exceeds the pak budget after radius reductions")
            make_sim_route.make(self.ident, osm=src, out=self.build_paths(work)[-1], meta=zone,
                                radius=min(320, radius_m * 0.7))
            config = edit_config(self.config, self.ident, entries, known)
            write_yaml(pending_path, entries)
            for source, target in zip(self.build_paths(work), self.build_paths(self.data)):
                target.parent.mkdir(parents=True, exist_ok=True)
                source.replace(target)
            (work / "zones" / self.ident / SOURCE_RECORD).replace(self.data / "zones" / self.ident / SOURCE_RECORD)
            zone_report.replace(self.place_dir / "zone_report.json")
            atomic_write(self.config, config)
            manifest = pack.build_manifest(self.data, yaml.safe_load(config))
            atomic_write(self.data / "manifest.json", json.dumps(manifest) + "\n")
            write_yaml(known_path, entries)
            write_yaml(self.budget_path, {"limit_bytes": PAK_LIMIT, "attempts": attempts})
            pending_path.unlink()
            failed.unlink(missing_ok=True)
            print(f"build paks total {total / 1e6:.2f} MB at a radius of {radius_m:.0f} m")

    def entries(self, place, radius_m, base_style):
        bbox = bounds(place, radius_m)
        w, s, e, n = bbox
        center = [place["lat"], place["lon"]]
        return {
            "regions": {"name": self.ident, "bbox": bbox, "data_zooms": [12, 14, 16],
                        "min_view_zoom": 11, "max_view_zoom": 19, "source": "pbf",
                        "pbf_url": STATE_URL.format(STATES[place["state"]])},
            "zones": {"name": self.ident, "style": base_style, "region": self.ident, "category": "home",
                      # the fitted profile drives the houses (zone_suburb via style_profile.zone_profiles);
                      # repo-relative so a public config never records a local absolute path
                      "style_profile": str(self.profile_path.relative_to(self.repo)),
                      "origin": center, "home": center, "bbox": bbox, "polygon": [[n, w], [n, e], [s, e], [s, w]],
                      "chunk_size": 128, "terrain_cell_m": 8, "terrain_mesh_m": 16, "tri_cap": 5000,
                      "osm_source": "region", "dem_source": "tiles"},
        }

    def run(self):
        self.private.mkdir(parents=True, exist_ok=True)
        with (self.private / ".neighborhood.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.place_dir.mkdir(parents=True, exist_ok=True)
            self.run_stages()
            if read_yaml(self.state_path) != self.state:
                write_yaml(self.state_path, self.state)

    def run_stages(self):
        args = self.args
        self.state = read_yaml(self.state_path) if self.state_path.exists() else {}
        if args.pbf:
            args.pbf = args.pbf.resolve()
            if not args.pbf.is_file():
                raise ValueError("the supplied state extract does not exist")
            write_yaml(self.source_options, {"pbf": str(args.pbf)})
        elif self.source_options.is_file():
            args.pbf = Path(read_yaml(self.source_options)["pbf"])
        state = self.state
        state["radius_mi"] = args.radius_mi if args.radius_mi is not None else state.get("radius_mi", 2)
        state["streetview_mode"] = args.streetview or state.get("streetview_mode", "auto")
        state["profile_choice"] = args.profile or state.get("profile_choice", "auto")
        radius_m = state["radius_mi"] * 1609.344
        end = len(STAGES) - 1 if args.stage == "all" else STAGES.index(args.stage)

        if args.address is None and self.place_path.exists() and "geocode" in state:
            print("geocode cached")
        else:
            self.cached("geocode", self.geocode_inputs,
                        [self.place_path], self.geocode)
        if end == 0:
            return
        place = read_yaml(self.place_path)
        bbox = bounds(place, radius_m)
        source = self.state_pbf(place["state"])
        self.cached("osm", lambda: [bbox, place["state"], source, file_stamp(source)],
                    [self.osm_path], lambda: self.clip_osm(place, bbox))
        if end == 1:
            return

        mode = state["streetview_mode"]
        if mode == "auto":
            mode = "api" if self.key else "browser"
        if mode == "api" and not self.key:
            print("streetview has no API key; using browser mode")
            mode = "browser"
        image_dir = self.private_place / "streetview"
        if mode == "api":
            image_dir /= "api"
        views_products = [self.views_path]
        if mode == "browser":
            views_products.append(self.todo)
        api_progress = image_dir / "api.yaml"
        api_valid = mode != "api" or (api_progress.is_file() and all(
            not rec.get("image") or (image_dir / rec["image"]).exists()
            for rec in read_yaml(api_progress).values()))
        self.cached("streetview", [mode, place, file_stamp(self.osm_path), fingerprint(self.key) if mode == "api" else None],
                    views_products, lambda: self.streetview(place, bbox, mode, image_dir), valid=api_valid)
        if end == 2:
            return

        points = read_yaml(self.views_path)
        active = {p["id"] for p in points}
        photos = {} if mode == "off" else {
            name: path for name, path in photo_map(image_dir).items()
            if name in active or not re.fullmatch(r"view_\d+_[a-f0-9]{8}", name)}
        profiles = self.style_candidates()
        self.cached("style", [place, file_stamp(self.osm_path), state["profile_choice"], self.vision if photos else "",
                              profiles, [(p.name, file_stamp(p)) for p in photos.values()]],
                    [self.profile_path], lambda: self.fit_style(place, list(photos.values()), profiles))
        if end == 3:
            return

        manifest = self.data / "manifest.json"
        known_path = self.place_dir / "published.yaml"
        known = read_yaml(known_path) if known_path.exists() else {}
        config = read_yaml(self.config) if self.config.exists() else {}
        valid = (bool(known) and not (self.place_dir / "pending_build.yaml").exists()
                 and all((config.get(kind) or {}).get(self.ident) == entry for kind, entry in known.items()))
        if valid and manifest.is_file():
            content = json.loads(manifest.read_text())
            valid = all(self.ident in content.get(kind, []) for kind in ("regions", "zones"))
        self.cached("build", [place, state["osm"], file_stamp(self.osm_path), fingerprint(self.profile_path.read_text()), PAK_LIMIT],
                    [*self.build_paths(self.data), manifest, self.budget_path, self.place_dir / "zone_report.json"],
                    lambda: self.build(place, radius_m), valid=valid)
        if end == 4:
            return

        scores_path = self.compare / "scores.yaml"
        preview_ok = scores_path.is_file() and all(
            not row.get("image") or (self.compare / row["image"]).is_file() for row in read_yaml(scores_path))
        self.cached("preview", [state["streetview"], file_stamp(self.views_path), state["style"], state["build"],
                                [file_stamp(p) for p in self.build_paths(self.data)]],
                    [scores_path], lambda: self.preview(points, photos), valid=preview_ok)
        for result in read_yaml(scores_path):
            print(f'{result["id"]} score {result["score"] if result.get("score") is not None else "unavailable"}')

    def preview(self, points, photos):
        self.private_place.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.private_place) as scratch:
            generated = Path(scratch)
            scores = self.render_previews(points, photos, generated)
            self.compare.mkdir(parents=True, exist_ok=True)
            retained = {row["image"] for row in scores if "image" in row}
            for filename in retained:
                (generated / filename).replace(self.compare / filename)
            for old in self.compare.glob("view_*.png"):
                if old.name not in retained:
                    old.unlink()
            write_yaml(self.compare / "scores.yaml", scores)

    def render_previews(self, points, photos, output):
        from preview_zone import HeightField, gather, load_zone, zbuffer
        import pnfmt

        scores = []
        if points:
            directory, zone, blobs = load_zone(self.ident, self.data / "zones" / self.ident)
            hf = HeightField(directory)
            proj = Proj(*zone["origin"])
            extent = box(*read_yaml(self.place_dir / "published.yaml")["zones"]["bbox"])
            chunk = zone["chunk_size"]
            for point in points:
                ident, lat, lon = point["id"], point["lat"], point["lon"]
                if not extent.covers(Point(lon, lat)):
                    scores.append({"id": ident, "status": "outside built area", "score": None})
                    continue
                x, z = map(float, proj.fwd(lat, lon))
                eye = (x, hf.sample(x, z) + 1.7, z)
                heading = math.radians(point["heading"])
                target = (x + math.sin(heading), eye[1], z - math.cos(heading))
                far = zone["fog_end"] + 20
                rect = (x - far, z - far, x + far, z + far)
                nearby = {}
                for cz in range(math.floor(rect[1] / chunk), math.floor(rect[3] / chunk) + 1):
                    for cx in range(math.floor(rect[0] / chunk), math.floor(rect[2] / chunk) + 1):
                        key = pnfmt.chunk_key(cx, cz)
                        if key in blobs:
                            nearby[key] = blobs[key]
                positions, colors, _ = gather(nearby, rect=rect, eye=eye, cs=chunk)
                rendered = output / f"{ident}_render.png"
                zbuffer(positions, colors, rendered, eye, target, zone, fov=90, w=640, h=400)
                result = {"id": ident, "score": None, "image": rendered.name}
                if ident in photos:
                    try:
                        with Image.open(photos[ident]) as source:
                            photo = ImageOps.fit(source.convert("RGB"), (640, 400))
                    except OSError:
                        result["status"] = "photo unreadable"
                    else:
                        with Image.open(rendered) as render:
                            compare = Image.new("RGB", (1280, 400))
                            compare.paste(photo, (0, 0))
                            compare.paste(render, (640, 0))
                            result.update(compare_score(photo, render), image=f"{ident}.png")
                            compare.save(output / result["image"])
                else:
                    result["status"] = "photo unavailable"
                scores.append(result)
        return scores


def compare_score(photo, render):
    """Compare palette and silhouette proxies for apparent height and roof shape."""
    def features(image):
        rgb, masks = styles.image_regions(image)
        wall = masks["siding"] | masks["stucco"] | masks["brick"]
        roof = masks["roof"]
        palette = [np.median(rgb[mask], axis=0) if mask.any() else None for mask in (wall, roof)]
        ys = np.nonzero(wall | roof)[0]
        height = float((np.quantile(ys, 0.9) - np.quantile(ys, 0.1)) / rgb.shape[0]) if len(ys) > 25 else None
        columns = np.flatnonzero(roof.sum(axis=0) >= 3)
        shape = None
        if len(columns) >= rgb.shape[1] / 5:
            top = roof[:, columns].argmax(axis=0)
            shoulders = np.concatenate((top[:len(top) // 4], top[-len(top) // 4:]))
            peak = float(np.median(shoulders) - np.quantile(top, 0.25))
            shape = "pitched" if peak >= 0.045 * rgb.shape[0] else "low_profile"
        return palette, height, shape

    a, ah, ar = features(photo)
    b, bh, br = features(render)
    distances = [float(np.linalg.norm(x - y) / (255 * math.sqrt(3)))
                 for x, y in zip(a, b) if x is not None and y is not None]
    palette = float(np.mean(distances)) if distances else None
    height = max(0, 1 - abs(ah - bh) / max(ah, bh, 0.01)) if ah is not None and bh is not None else None
    roof = float(ar == br) if ar is not None and br is not None else None
    parts = [v for v in (1 - palette if palette is not None else None, height, roof) if v is not None]
    return {"palette_distance": round(palette, 3) if palette is not None else None,
            "height_agreement": round(height, 3) if height is not None else None,
            "roof_type_agreement": roof, "score": round(100 * float(np.mean(parts)), 1) if parts else None}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address", nargs="?", help='e.g. "100 Example St, Exampleton, IN" (omit on resume)')
    parser.add_argument("--id", required=True, help="short non-sensitive region/zone ID")
    parser.add_argument("--radius-mi", type=float, help="radius in miles (default 2 for a new place)")
    privacy = parser.add_mutually_exclusive_group()
    privacy.add_argument("--private", dest="private", action="store_true", default=True)
    privacy.add_argument("--public", dest="private", action="store_false")
    parser.add_argument("--online-geocode", action="store_true", help="allow a US Census lookup if offline matching fails")
    parser.add_argument("--state", help="US state name or abbreviation when missing from the address")
    parser.add_argument("--city", help="city when missing from the address")
    parser.add_argument("--tiger", type=Path, help="cached county TIGER ADDRFEAT ZIP")
    parser.add_argument("--pbf", type=Path, help="alternate local state OSM extract")
    parser.add_argument("--streetview", choices=("auto", "api", "browser", "off"))
    parser.add_argument("--profile", help="auto or an existing profile ID")
    parser.add_argument("--stage", choices=("all", *STAGES), default="all",
                        help="run through this stage, reusing cached prerequisites")
    args = parser.parse_args(argv)
    if not oc.valid_asset_id(args.id):
        parser.error("--id must be at most 31 lowercase letters, digits, hyphens or underscores and start with a letter or digit")
    if args.radius_mi is not None and (not math.isfinite(args.radius_mi) or args.radius_mi <= 0):
        parser.error("--radius-mi must be a positive finite number")
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        Pipeline(args).run()
    except (ValueError, OSError, DownloadError, requests.RequestException, yaml.YAMLError) as exc:
        if isinstance(exc, (DownloadError, requests.RequestException)):
            message = "a data download failed"
        elif isinstance(exc, yaml.YAMLError):
            message = "invalid YAML in pipeline configuration"
        else:
            message = str(exc)
        print(f"add_neighborhood: {message}", file=sys.stderr)
        return 1
    print(f"Neighbourhood pipeline complete (stage: {args.stage}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
