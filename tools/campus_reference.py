"""Plan public campus photo viewpoints and pair supplied photos with built previews."""
import json
import math
from urllib.parse import urlencode

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points, unary_union

from campus_buildings import landmark_type, osm_key
from campus_config import coordinates
from zone_buildings import PathIndex
from zone_osm import from_osm


def spots(row, zone, osm, report=None):
    from build_zone import Zone

    Z = Zone(zone["region"], zone)
    ways, areas, _, _ = from_osm(osm, zone["bbox"])
    paths = PathIndex(ways, Z.proj.fwd)
    for f in areas:
        f["xz"] = Z.to_xz(f["geom"])
    pin_types = {(pin["osm_type"], int(pin["osm_id"])): pin["type"] for pin in row.get("landmarks", [])}
    mapped = []
    quads = []
    buildings = unary_union([f["xz"] for f in areas if "building" in f["tags"]])
    origin = Point(0, 0)
    for f in areas:
        tags = f["tags"]
        geom = f["xz"]
        target = geom.representative_point()
        if target.distance(origin) >= zone["radius_m"]:
            continue
        name = tags.get("name", "")
        lower = name.lower()
        if "quad" in lower or "quadrangle" in lower or tags.get("place") == "square":
            quads.append((0 if "main" in lower else 1, not bool(name), target.distance(origin), name, target))
        key = osm_key(f)
        kind = pin_types.get(key) or landmark_type(tags)
        if kind or tags.get("historic") or (name and "building" in tags):
            rank = 0 if key in pin_types else 1 if kind else 2 if tags.get("historic") else 3
            mapped.append((rank, not bool(name), -geom.area, name or (kind or "Historic feature").replace("_", " ").title(),
                           target, geom))
    if report:
        for lm in report.get("landmarks", {}).values():
            if not isinstance(lm, dict) or not {"x", "z", "type"}.issubset(lm):
                continue
            point = Point(lm["x"], lm["z"])
            if point.distance(origin) >= zone["radius_m"] or any(point.distance(candidate[-2]) < 12 for candidate in mapped):
                continue
            mapped.append((0 if lm.get("pinned") else 1, False, 0, lm["name"], point, point))

    planned = []
    extra = row.get("extra_detail_areas", [])
    main = next((a for a in extra if "quad" in a.get("name", "").lower()), None)
    if main:
        pos = Point(*Z.proj.fwd(*coordinates(main["centre"])))
        planned.append((main["name"], pos, pos))
    elif quads:
        _, _, _, label, pos = min(quads, key=lambda q: q[:3])
        planned.append((label or "Campus quad", pos, pos))
    else:
        planned.append(("Campus centre", origin, origin))
    for _, _, _, name, point, geom in sorted(mapped, key=lambda x: x[:4]):
        if len(planned) >= 6:
            break
        if all(point.distance(pos) > 18 for _, pos, _ in planned):
            planned.append((name, point, geom))
    for area in extra:
        center = Point(*Z.proj.fwd(*coordinates(area["centre"])))
        if len(planned) < 6 and all(center.distance(p) > 18 for _, p, _ in planned):
            planned.append((area.get("name", "Campus detail area"), center, center))
    for line in sorted(paths.lines, key=lambda ln: -ln.length):
        point = line.interpolate(0.5, normalized=True)
        if len(planned) >= 6:
            break
        if point.distance(origin) < zone["radius_m"] * 0.88 and all(point.distance(p) > 45 for _, p, _ in planned):
            planned.append(("Campus walkway", point, point))
    for angle in np.linspace(0, 2 * math.pi, 8, endpoint=False):
        if len(planned) >= 6:
            break
        x, z = np.array([math.cos(angle), math.sin(angle)]) * zone["radius_m"] * 0.45
        point = Point(x, z)
        if all(point.distance(p) > zone["radius_m"] * 0.1 for _, p, _ in planned):
            planned.append(("Campus grounds", point, point))

    result = []
    outdoor = origin.buffer(zone["radius_m"] * 0.98).difference(buildings.buffer(1.8))
    for i, (name, target, footprint) in enumerate(planned, 1):
        candidates = []
        area = target.buffer(65).intersection(outdoor)
        if area.is_empty:
            area = outdoor
        if not area.is_empty:
            for index in paths.near(target.buffer(65)):
                line = paths.lines[index]
                open_line = line.intersection(area).difference(footprint.buffer(7))
                if not open_line.is_empty:
                    eye = nearest_points(target, open_line)[1]
                    sight = LineString([eye, target]).difference(footprint.buffer(0.2))
                    obstruction = sight.intersection(buildings).length if sight.length else 0
                    candidates.append((obstruction * 3 + abs(eye.distance(target) - 24), eye))
        if candidates:
            eye = min(candidates, key=lambda item: item[0])[1]
        elif not area.is_empty:
            ring = area.difference(footprint.buffer(9))
            eye = nearest_points(target, ring if not ring.is_empty else area)[1]
        else:
            eye = target
        lat, lon = Z.proj.inv(eye.x, eye.y)
        target_lat, target_lon = Z.proj.inv(target.x, target.y)
        heading = math.degrees(math.atan2(target.x - eye.x, eye.y - target.y)) % 360
        result.append(dict(id=f"spot_{i:02d}", name=name, lat=float(lat), lon=float(lon),
                           target_lat=float(target_lat), target_lon=float(target_lon), heading=round(heading, 1)))
    return result


def google_links(point):
    maps = urlencode({"api": 1, "query": f'{point["target_lat"]:.7f},{point["target_lon"]:.7f}'}, safe=",")
    pano = urlencode({"api": 1, "map_action": "pano",
                      "viewpoint": f'{point["lat"]:.7f},{point["lon"]:.7f}',
                      "heading": point["heading"]}, safe=",")
    return (f"https://www.google.com/maps/search/?{maps}", f"https://www.google.com/maps/@?{pano}")


def write_todo(root, planned, failures):
    rows = ["# Campus reference screenshots", "",
            "Save one eye-level image per viewpoint at the indicated path under this directory.",
            "Keep the view aimed at the named feature. Avoid captures containing identifiable people.",
            "Record missing panoramas by leaving the corresponding filename absent.", "",
            "| Campus | Spot | Screenshot | View |",
            "| --- | --- | --- | --- |"]
    for uid, entry in planned.items():
        for point in entry["spots"]:
            maps, pano = google_links(point)
            label = point["name"].replace("|", "&#124;").replace("\n", " ")
            rows.append(f"| {uid} | {label} | `screenshots/{uid}/{point['id']}.jpg` | "
                        f"[Google Maps]({maps}) · [Street View]({pano}) |")
    if failures:
        rows.extend(["", "## Missing OSM coverage", "", *[f"- {uid}" for uid in failures]])
    (root / "reference_todo.md").write_text("\n".join(rows) + "\n")


def compare(root, uid, entry, data_dir):
    from preview_zone import HeightField, gather, load_zone, zbuffer, load_preview_textures
    import pnfmt
    from zone_common import Proj

    zone_id = entry["zone"]
    directory, zone, blobs = load_zone(zone_id, data_dir / "zones" / zone_id)
    hf = HeightField(directory)
    proj = Proj(*zone["origin"])
    textures = load_preview_textures() if zone.get("style") == "campus" else {}
    chunk_size = zone["chunk_size"]
    out = root / "compare" / uid
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for p in entry["spots"]:
        x, z = map(float, proj.fwd(p["lat"], p["lon"]))
        eye = (x, hf.sample(x, z) + 1.7, z)
        heading = math.radians(p["heading"])
        target = (x + math.sin(heading), eye[1], z - math.cos(heading))
        far = zone["fog_end"] + 20
        rect = (x - far, z - far, x + far, z + far)
        keys = (pnfmt.chunk_key(cx, cz)
                for cx in range(math.floor(rect[0] / chunk_size), math.floor(rect[2] / chunk_size) + 1)
                for cz in range(math.floor(rect[1] / chunk_size), math.floor(rect[3] / chunk_size) + 1))
        nearby = {key: blobs[key] for key in keys if key in blobs}
        P, C, _, materials, uv = gather(nearby, rect=rect, eye=eye, cs=chunk_size, textured=True)
        render = out / f'{p["id"]}_render.png'
        zbuffer(P, C, render, eye, target, zone, fov=85, w=640, h=400, material_ids=materials,
                texcoords=uv, textures=textures)
        pair = Image.new("RGB", (1280, 400), (30, 34, 42))
        photo = next((path for extension in ("jpg", "jpeg", "png")
                      if (path := root / "screenshots" / uid / f'{p["id"]}.{extension}').is_file()), None)
        image_ok = False
        if photo is not None:
            try:
                with Image.open(photo) as source:
                    pair.paste(ImageOps.fit(source.convert("RGB"), (640, 400)), (0, 0))
                    image_ok = True
            except OSError:
                print(f"{uid}/{p['id']}: screenshot could not be opened")
        if not image_ok:
            label = "Street View screenshot pending" if photo is None else "Street View screenshot unreadable"
            ImageDraw.Draw(pair).text((30, 35), label, fill="white")
        with Image.open(render) as source:
            pair.paste(source.convert("RGB"), (640, 0))
        pair.save(out / f'{p["id"]}.png')
        results.append(dict(id=p["id"], screenshot=image_ok))
    return results


def run(stage, rows, paloalto, data_dir, cache, root):
    from build_universities_zones import university_configs
    from pack import write_json

    root.mkdir(parents=True, exist_ok=True)
    views_path = root / "views.json"
    planned = json.loads(views_path.read_text()) if views_path.is_file() else {}
    failed = []
    if stage == "reference":
        for row in rows:
            uid = row["id"]
            region, zone, _ = university_configs(row, paloalto)
            zone_id = row.get("zone", zone["region"])
            zone_dir = data_dir / "zones" / zone_id
            report_path = zone_dir / "report.json"
            report = json.loads(report_path.read_text()) if report_path.is_file() else None
            try:
                osm = cache.load(zone["region"], region["bbox"])
                planned[uid] = dict(zone=zone_id, spots=spots(row, zone, osm, report))
            except (FileNotFoundError, RuntimeError, ValueError, OSError) as exc:
                print(f"{uid}: {exc}")
                failed.append(uid)
        write_json(views_path, planned)
        write_todo(root, planned, failed)
    else:
        results = {}
        for row in rows:
            uid = row["id"]
            if uid not in planned:
                print(f"{uid}: no saved viewpoints in {views_path}")
                failed.append(uid)
                continue
            try:
                results[uid] = compare(root, uid, planned[uid], data_dir)
            except (FileNotFoundError, KeyError, ValueError, OSError) as exc:
                print(f"{uid}: {exc}")
                failed.append(uid)
        write_json(root / "compare.json", results)
    return int(bool(failed))
