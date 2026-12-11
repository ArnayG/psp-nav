"""Per-building overrides for campus zones from better sources than OSM tags.

A campus lists its sources in tools/campuses/<id>.yaml, best first:

    sources:
      - cambridge_gis                      # City of Cambridge GIS buildings (PDDL): surveyed top + eave
      - {name: berkeley_sim, colours: roof}  # tools/sim_import.py loaders; colours: none | roof | all

and its data credits under `credits:` ([{name, author, url, data}]); build_zone writes those to zone.json
`credits` (the arrival toast and START > About/Credits).

apply() runs before the building loop. Matched buildings get OSM-style tags (height, min_height, roof:shape,
roof:height, roof:colour, building:colour) plus `_src`, which keeps the coarser LiDAR raster sample from
replacing a surveyed or modelled height. Matching is by OSM id where the source keeps one, otherwise by
footprint overlap (IoU for one-to-one sources, area coverage for the city survey, whose footprints split and
merge differently from OSM's). A Berkeley building whose LiDAR tiers have no OSM parts is split into those
tiers, clipped to the OSM footprint.
"""
import json
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union

import sim_import
from zone_style import parse_len

TOOLS = Path(__file__).resolve().parent
CAMBRIDGE = {
    "dir": "cambridge_gis",
    "url": "https://raw.githubusercontent.com/cambridgegis/cambridgegis_data/main/Basemap/Buildings/BASEMAP_Buildings.geojson",
}
FT = 0.3048
GIS_TYPES = {"BLDG", "OUTBLDG", "MOBILE", "GAS-STATION"}
KEEP_OSM_SHAPES = {"dome", "pyramidal", "skillion", "onion", "round", "mansard", "gambrel", "half-hipped"}
IOU_MIN = 0.5
OSM_PITCHED = {"gabled", "hipped", "gambrel", "mansard", "half-hipped", "saltbox"}


def cambridge_gis(*, offline=False):
    path = sim_import.CACHE / CAMBRIDGE["dir"] / "BASEMAP_Buildings.geojson"
    if not path.is_file():
        if offline:
            raise FileNotFoundError(f"{path} is not cached")
        from downloads import download_file
        path.parent.mkdir(parents=True, exist_ok=True)
        download_file(CAMBRIDGE["url"], path, headers=sim_import.UA, timeout=120)
    records = []
    for f in json.loads(path.read_text())["features"]:
        p = f["properties"]
        if p.get("TYPE") not in GIS_TYPES or not p.get("TOP_GL"):
            continue
        g = f["geometry"]
        polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
        for rings in polys:
            top, eave = float(p["TOP_GL"]) * FT, float(p.get("ELEV_GL") or p["TOP_GL"]) * FT
            if not 1.5 <= top <= 250:
                continue
            records.append({"osm": None, "parts": None, "rings": [[(lat, lon) for lon, lat, *_ in r] for r in rings],
                            "height": top, "eave": min(eave, top), "min_height": None, "roof_shape": None,
                            "roof_height": None, "wall_colour": None, "roof_colour": None})
    return records


def yaml_overrides(cfg):
    """tools/campuses/<id>.yaml `building_overrides`: [{osm: w/123, height, min_height, roof_shape,
    roof_height, wall_colour, roof_colour, note}] -- hand-checked facts that beat every other source."""
    out = []
    for o in cfg.get("building_overrides") or []:
        osm = str(o["osm"])
        if not (osm[:2] in ("w/", "r/") and osm[2:].isdigit()):
            raise ValueError(f"building_overrides: bad OSM reference {osm!r}")
        h = float(o["height"]) if o.get("height") is not None else None     # no height: finish only, and the
        if h is not None and not 1 <= h <= 600:                             # next source still sets the height
            raise ValueError(f"building_overrides: {osm} height {h} out of range")
        out.append({"osm": osm, "rings": None, "parts": None, "height": h, "min_height": o.get("min_height"),
                    "roof_shape": o.get("roof_shape"), "roof_height": o.get("roof_height"),
                    "wall_colour": o.get("wall_colour"), "roof_colour": o.get("roof_colour"),
                    "wall_material": o.get("wall_material"), "finish_only": h is None})
    return out


LOADERS = {"cambridge_gis": cambridge_gis, **sim_import.LOADERS}
MODES = {"cambridge_gis": "coverage"}


def _spec(entry):
    return {"name": entry} if isinstance(entry, str) else dict(entry)


def osm_ref(f):
    return ("w/" if f["kind"] == "way" else "r/") + str(f["id"])


def _poly(rings, proj, origin_r):
    out = []
    for ring in rings:
        lat, lon = np.asarray(ring, float).T
        x, z = proj.fwd(lat, lon)
        out.append(np.column_stack([x, z]))
    if not len(out[0]) >= 3 or np.hypot(*out[0].mean(axis=0)) > origin_r:
        return None
    g = Polygon(out[0], out[1:])
    if not g.is_valid:
        g = g.buffer(0)
    return g if not g.is_empty and g.area >= 2 else None


def _iou(a, b):
    inter = a.intersection(b).area
    return inter / max(a.union(b).area, 1e-6)


def _tags(f, rec, source, colours):
    tags = dict(f["tags"])
    if rec.get("finish_only"):                 # colours / material / roof facts; the height comes later
        for key, tag in (("wall_colour", "building:colour"), ("roof_colour", "roof:colour"),
                         ("wall_material", "building:material"), ("roof_shape", "roof:shape")):
            if rec.get(key):
                tags[tag] = rec[key]
        return tags
    tags["height"] = f"{rec['height']:.2f}"
    if rec.get("min_height"):
        tags["min_height"] = f"{rec['min_height']:.2f}"
    shape = rec.get("roof_shape")
    if shape and tags.get("roof:shape") not in KEEP_OSM_SHAPES:
        tags["roof:shape"] = shape
        if shape == "flat":
            tags.pop("roof:height", None)
        elif rec.get("roof_height"):
            tags["roof:height"] = f"{rec['roof_height']:.2f}"
    if colours in ("roof", "all") and rec.get("roof_colour") and "roof:colour" not in f["tags"]:
        tags["roof:colour"] = rec["roof_colour"]
    if colours == "all" and rec.get("wall_colour") and "building:colour" not in f["tags"]:
        tags["building:colour"] = rec["wall_colour"]
        if rec.get("wall_material") and "building:material" not in f["tags"]:
            tags["building:material"] = rec["wall_material"]     # the texture that goes with that colour
    tags["_src"] = source
    return tags


def _survey(f, g, recs, polys, tree):
    """City survey (top + eave) over an OSM footprint: area-weighted over the survey footprints it covers."""
    hits, area = [], g.area
    for i in tree.query(g, predicate="intersects"):
        inter = g.intersection(polys[i]).area
        if inter >= 0.2 * area or inter >= 0.5 * polys[i].area:
            hits.append((inter, recs[i]))
    covered = sum(w for w, _ in hits)
    if covered < 0.5 * area:
        return None
    levels = parse_len(f["tags"].get("building:levels"))
    top_max = max(r["height"] for _, r in hits)
    if levels and not 1.8 * levels - 2 <= top_max <= 5.5 * levels + 8:
        return None                                  # the survey disagrees with OSM's storey count: keep OSM
    if f["tags"].get("building") in ("parking", "garage", "garages", "carport") and top_max > 35:
        return None                                  # survey attribute errors (Green Street Garage: 63 m)
    top = sum(w * r["height"] for w, r in hits) / covered
    eave = sum(w * r["eave"] for w, r in hits) / covered
    rise = top - eave
    mrr = np.asarray(g.minimum_rotated_rectangle.exterior.coords[:4])
    half = min(np.linalg.norm(mrr[1] - mrr[0]), np.linalg.norm(mrr[2] - mrr[1])) / 2   # half the short side
    rec = {"height": top, "min_height": None, "roof_shape": None, "roof_height": None}
    if rise < 1.2 or f["tags"].get("roof:shape") == "flat":
        rec.update(height=top if rise < 1.2 else eave + 0.6, roof_shape="flat")
    elif rise <= min(half * 1.2 + 0.5, 10.0) or (f["tags"].get("roof:shape") in OSM_PITCHED
                                                  and rise <= min(half * 1.75 + 0.5, 12.0)):
        # a pitched roof (<= ~50 degrees) over the whole footprint; up to ~60 degrees where OSM maps it pitched
        # (Harvard's Georgian dorms: Straus Hall's steep slate with dormers read as a penthouse on a flat box)
        rec.update(roof_shape=f["tags"].get("roof:shape") or ("hipped" if g.area > 900 else "gabled"), roof_height=rise)
    else:                                            # a tower, cupola or penthouse over part of the roof
        rec.update(height=eave + min(0.4 * rise, 6.0), roof_shape="flat")   # part of the mass is taller
    return rec


def _overlap(g, recs, polys, tree):
    """One-to-one source footprints over an OSM footprint: the best IoU match, else the record that contains
    it (a house of a terrace the source draws as one block), else the area-weighted records that tile it
    (a block the source splits house by house)."""
    best, score, inside, depth, hits = None, IOU_MIN, None, 0.85, []
    for i in tree.query(g, predicate="intersects"):
        inter = g.intersection(polys[i]).area
        iou = inter / max(g.area + polys[i].area - inter, 1e-6)
        if iou > score:
            best, score = recs[i], iou
        if inter / g.area > depth:
            inside, depth = recs[i], inter / g.area
        if inter >= 0.5 * polys[i].area:
            hits.append((inter, recs[i]))
    if best is not None or inside is not None:
        return best or inside
    covered = sum(w for w, _ in hits)
    if covered < 0.7 * g.area:
        return None
    main = max(hits, key=lambda it: it[0])[1]
    return dict(main, height=sum(w * r["height"] for w, r in hits) / covered)


def _split(f, g, parts, proj, radius):
    """Clip a building's LiDAR tiers to its OSM footprint -> part features (None if they do not tile it)."""
    geoms = [_poly(p["rings"], proj, radius) for p in parts]
    pairs = [(p, pg) for p, pg in zip(parts, geoms) if pg is not None]
    if len(pairs) < 2:
        return None
    union = unary_union([pg for _, pg in pairs])
    if _iou(union, g) < 0.8:
        return None
    out, taken = [], None
    for p, pg in sorted(pairs, key=lambda it: -it[0]["height"]):
        piece = g.intersection(pg.buffer(0.6, join_style="mitre"))
        if taken is not None:
            piece = piece.difference(taken)
        if piece.is_empty or piece.area < 6:
            continue
        taken = piece if taken is None else taken.union(piece)
        out.append((p, piece))
    if len(out) < 2:
        return None
    rest = g.difference(taken)
    if rest.area >= 6:                               # unclaimed slivers join the largest tier
        i = max(range(len(out)), key=lambda k: out[k][1].area)
        out[i] = (out[i][0], out[i][1].union(rest))
    return out


def lidar_records(features, lidar, claimed, pinned):
    """Height + fitted roof per building from the 3DEP surface (campus_lidar.ProjectedSurface.roof)."""
    out = {}
    for f in features:
        tg = f["tags"]
        if not ("building" in tg or "building:part" in tg) or (f["kind"], f["id"]) in claimed or tg.get("_src"):
            continue
        if tg.get("building") in ("no", "construction", "roof", "carport") or "parent" in f:
            continue                         # parts carry their own OSM heights; canopies are not solid
        g = f["xz"] if f["xz"].is_valid else f["xz"].buffer(0)
        fit = lidar.roof(g)
        if fit is None or not 2.0 <= fit["height"] <= 250:
            continue
        shape = fit["shape"] if not tg.get("roof:shape") else None      # OSM's mapped shape wins
        out[id(f)] = {"height": fit["height"], "min_height": None, "roof_shape": shape,
                      "roof_height": fit["roof_height"] if shape and shape != "flat" else None}
    return out


def apply(cfg, features, proj, log=print, pinned=(), lidar=None):
    """Patch campus building features in place from cfg['sources'] -> (features, stats). Pinned landmarks
    (osm_key tuples) keep their configured geometry."""
    specs = [_spec(e) for e in cfg.get("sources") or []]
    if cfg.get("building_overrides"):
        specs.insert(0, {"name": "overrides", "colours": "all"})
    stats = {}
    radius = float(cfg.get("radius_m", 1000)) + 400
    claimed = set()
    for spec in specs:
        name = spec["name"]
        if name not in LOADERS and name != "overrides":
            raise ValueError(f"unknown building source {name!r}")
        try:
            recs = yaml_overrides(cfg) if name == "overrides" else LOADERS[name](offline=bool(cfg.get("offline_sources")))
        except (OSError, ValueError) as e:
            log(f"sources: {name} unavailable ({e}); skipped")
            stats[name] = {"error": str(e)}
            continue
        colours = spec.get("colours", "roof")
        mode = MODES.get(name, "iou")
        by_osm = {r["osm"]: r for r in recs if r.get("osm")}
        ring_recs = [r for r in recs if r.get("rings")]
        polys, keep = [], []
        for r in ring_recs:
            pg = _poly(r["rings"], proj, radius)
            if pg is not None:
                polys.append(pg)
                keep.append(r)
        tree = shapely.STRtree(polys) if polys else None
        st = {"records": len(recs), "by_id": 0, "by_overlap": 0, "split": 0, "pitched": 0}
        out = []
        for f in features:
            tg = f["tags"]
            fid = (f["kind"], f["id"])
            pin = {("relation" if f["kind"] == "rel" else "way", f["id"]), *f.get("aliases", [])} & set(pinned)
            if fid in claimed or not ("building" in tg or "building:part" in tg) \
                    or tg.get("building") in ("no", "construction"):
                out.append(f)
                continue
            g = f["xz"] if f["xz"].is_valid else f["xz"].buffer(0)
            refs = [osm_ref(f)] + [("w/" if t == "way" else "r/") + str(i) for t, i in f.get("aliases", [])]
            rec = next((by_osm[k] for k in refs if k in by_osm), None)
            if rec is not None and "outline" in f and rec.get("parts"):
                rec = None                       # OSM's own parts carry the tiers: match those by overlap
            if rec is not None and rec.get("parts") and "parent" not in f and not pin:
                pieces = _split(f, g, rec["parts"], proj, radius)
                if pieces:
                    for k, (p, piece) in enumerate(pieces):
                        nf = dict(f, xz=piece, tags=_tags(f, p, name, colours), outline=g)
                        nf.setdefault("base_outline", g)
                        out.append(nf)
                        st["pitched"] += (p.get("roof_shape") or "flat") != "flat"
                    claimed.add(fid)
                    st["split"] += 1
                    continue
            if rec is not None:
                st["by_id"] += 1
            elif mode == "coverage" and tree is not None:
                if tg.get("height"):             # OSM already has a mapped (often survey-derived) height
                    out.append(f)
                    continue
                rec = _survey(f, g, keep, polys, tree)
                st["by_overlap"] += rec is not None
            elif tree is not None:
                rec = _overlap(g, keep, polys, tree)
                st["by_overlap"] += rec is not None
            if rec is None:
                out.append(f)
                continue
            f["tags"] = _tags(f, rec, name, colours)
            st["pitched"] += (rec.get("roof_shape") or "flat") != "flat"
            if not rec.get("finish_only"):
                claimed.add(fid)
            out.append(f)
        stats[name] = st
        features = out
        log(f"sources: {name}: {st}")
    if lidar is not None and cfg.get("lidar_roofs", True):
        recs = lidar_records(features, lidar, claimed, pinned)
        st = {"buildings": len(recs), "pitched": 0, "osm_height_kept": 0}
        for f in features:
            rec = recs.get(id(f))
            if rec is None:
                continue
            if f["tags"].get("height"):          # OSM has a mapped height: take only the fitted roof
                st["osm_height_kept"] += 1
                if not rec["roof_shape"] or rec["roof_shape"] == "flat":
                    continue
                rec = dict(rec, height=float(parse_len(f["tags"]["height"]) or rec["height"]))
            f["tags"] = _tags(f, rec, "lidar", "none")
            st["pitched"] += (rec["roof_shape"] or "flat") != "flat"
        stats["lidar"] = st
        log(f"sources: lidar: {st}")
    import worldcraft           # Overture gap-fill, NAIP roofs, building archetypes: per-campus flags, default off
    if worldcraft.any_enabled(cfg):
        features, stats["worldcraft"] = worldcraft.apply(cfg, features, proj, pinned=pinned, lidar=lidar, log=log)
    return features, stats


AUTO = {
    "osm": "OpenStreetMap contributors (ODbL)",
}


def credits(cfg, attribution=None):
    """zone.json `credits`: {toast, lines}. OpenStreetMap first, then the campus yaml `credits:` entries."""
    entries = cfg.get("credits") or []
    short = ["OpenStreetMap"]
    lines = ["Map data: OpenStreetMap contributors (ODbL)"]
    if attribution and "3DEP" in attribution:
        short.append("USGS 3DEP")
        lines.append("Elevation: USGS 3DEP (public domain)")
    import worldcraft
    for e in [*entries, *worldcraft.credits(cfg)]:
        label = e["name"] + (f" by {e['author']}" if e.get("author") else "")
        if e.get("short", True) and e.get("toast", label) not in short:
            short.append(e.get("toast", label))
        line = label + (f" ({e['url']})" if e.get("url") else "") + (f": {e['data']}" if e.get("data") else "")
        lines.append(line)
    return {"toast": "Data: " + ", ".join(short), "lines": lines}   # the 8x8 font draws a middle dot as "."
