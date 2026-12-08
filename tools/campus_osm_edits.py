"""Per-campus corrections to the cached OSM extract, applied before the region tiles and the zone are built.

tools/campuses/<id>.yaml:

    osm_edits:
      - {retag: w/123, tags: {surface: paving_stones, "roof:shape": null}}   # null removes a tag
      - {remove: w/456}                                                      # drop a feature
      - {area: {"area:highway": pedestrian, surface: paving_stones}, ring: [[lat, lon], ...], note: "Low Plaza"}
      - {line: {highway: footway, surface: brick}, coords: [[lat, lon], ...]}
      - {sidewalks: {width_m: 4.5, surface: concrete, within_m: 650, roads: [primary, secondary, residential]}}
      - {medians: {roads: [primary], max_gap_m: 14, tags: {landuse: grass}}}   # between one-way carriageways
      - {retag_buildings: {outside: "amenity=university", types: [apartments, residential, "yes"],
                           unless: ["building:material"], tags: {"roof:shape": flat},
                           mix: [{weight: 3, tags: {"building:material": brick, "building:colour": "#B39A7C"}},
                                 {weight: 1, tags: {"building:material": stone, "building:colour": "#C9C0AE"}}]}}

`area` and `line` add features OSM doesn't have (a paved quad mapped only as a footway web, a lawn). They use
the zone builder's own tag rules, so `area:highway=pedestrian` + `surface` paints a plaza in that material and
`landuse=grass` a lawn. `retag_buildings` sets
tags on many buildings at once (the Upper West Side apartment blocks around Columbia are buff brick with flat
roofs, not the campus's red brick and copper hips): `inside` / `outside` name an area tag (`key=value`, the union
of those areas), `types` the building values, `unless` tags that keep a building as mapped, `mix` weighted tag
sets picked per building by a stable hash of its id. `retag_where` does the same for any area whose tags
match `match: {key: value | [values]}` (e.g. parks -> landuse=grass so they paint as lawn on a paved campus);
`in: [areas, lines, nodes]` picks the feature kinds (default areas) and `ring: [[lat, lon], ...]` limits it to a
traced area. `remove_where` takes the same filters and drops the features (mapped trees on an open lawn). `sidewalks` paves the strip between the carriageway and the building fronts along the
listed road classes (city campuses: Broadway, College St, Walnut St), which otherwise stays terrain grass.
Facts only: shapes are traced from public aerial imagery and OSM; nothing here comes from another simulator.
"""
import dataclasses
import math

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from osm_common import Feature
from zone_style import ROAD_W

SYNTHETIC_ID = 9_000_000_000_000


def _ref(text):
    kind, _, num = str(text).partition("/")
    kind = {"w": "way", "r": "relation", "n": "node"}.get(kind, kind)
    if kind not in ("way", "relation", "node") or not num.isdigit():
        raise ValueError(f"osm_edits: bad OSM reference {text!r}")
    return kind, int(num)


def _lonlat(points):
    out = [(float(lon), float(lat)) for lat, lon in points]
    for lon, lat in out:
        if not (-85 < lat < 85 and -180 < lon < 180):
            raise ValueError("osm_edits: coordinate out of range")
    return out


class _Local:
    """Equirectangular metres around a point (fine at campus scale)."""

    def __init__(self, lat, lon):
        self.lat0, self.lon0 = lat, lon
        self.kx = 111320.0 * math.cos(math.radians(lat))
        self.kz = 110540.0

    def fwd(self, g):
        from shapely import transform
        return transform(g, lambda c: (c - (self.lon0, self.lat0)) * (self.kx, self.kz))

    def inv(self, g):
        from shapely import transform
        return transform(g, lambda c: c / (self.kx, self.kz) + (self.lon0, self.lat0))


def _sidewalks(osm, spec, centre, new_id):
    width = float(spec.get("width_m", 4.0))
    if not 0.5 <= width <= 15:
        raise ValueError("osm_edits: sidewalks width_m out of range")
    classes = set(spec.get("roads", ["primary", "secondary", "tertiary", "residential", "unclassified"]))
    loc = _Local(*centre)
    reach = Point(0, 0).buffer(float(spec.get("within_m", 700)))
    strips = []
    for f in osm.lines:
        hw = f.tags.get("highway")
        if hw not in classes or f.tags.get("tunnel") not in (None, "no") or f.tags.get("bridge") not in (None, "no"):
            continue
        line = loc.fwd(f.geom)
        if not line.intersects(reach):
            continue
        half = ROAD_W.get(hw, 7) / 2
        strips.append(line.buffer(half + width, cap_style="flat").difference(line.buffer(half - 0.3, cap_style="flat")))
    if not strips:
        return []
    keep_out = [loc.fwd(f.geom) for f in osm.areas
                if "building" in f.tags or f.tags.get("leisure") in ("park", "garden", "pitch")
                or f.tags.get("landuse") in ("grass",)]
    pave = unary_union(strips).intersection(reach)
    if keep_out:
        pave = pave.difference(unary_union([g.buffer(0) for g in keep_out]))
    pave = pave.simplify(0.4)
    tags = {"area:highway": "footway", "area": "yes", "surface": spec.get("surface", "concrete"), "_edit": "sidewalks"}
    parts = [p for p in getattr(pave, "geoms", [pave]) if p.geom_type == "Polygon" and p.area > 4]
    return [Feature("way", new_id(), dict(tags), loc.inv(p)) for p in parts]


def _medians(osm, spec, centre, new_id):
    """Planted (or paved) medians between the two one-way carriageways of a named road (Broadway's malls)."""
    gap = float(spec.get("max_gap_m", 14))
    classes = set(spec.get("roads", ["primary", "secondary"]))
    loc = _Local(*centre)
    reach = Point(0, 0).buffer(float(spec.get("within_m", 700)))
    by_name = {}
    for f in osm.lines:
        hw = f.tags.get("highway")
        if hw in classes and f.tags.get("oneway") in ("yes", "-1") and f.tags.get("name"):
            line = loc.fwd(f.geom)
            if line.intersects(reach):
                by_name.setdefault(f.tags["name"], []).append((line, ROAD_W.get(hw, 8) / 2))
    out = []
    tags = {"area": "yes", **{k: str(v) for k, v in (spec.get("tags") or {"landuse": "grass"}).items()}, "_edit": "median"}
    for parts in by_name.values():
        if len(parts) < 2:
            continue
        half = max(h for _, h in parts)
        lines = unary_union([ln for ln, _ in parts])
        closed = lines.buffer(half + gap / 2, cap_style="flat").buffer(-gap / 2, cap_style="flat")
        mid = closed.difference(lines.buffer(half + 0.6, cap_style="flat")).intersection(reach)
        for p in getattr(mid, "geoms", [mid]):
            if p.geom_type == "Polygon" and p.area > 20 and p.area / max(p.length, 1) < gap / 2:
                out.append(Feature("way", new_id(), dict(tags), loc.inv(p.simplify(0.3))))
    return out


def _retag_buildings(areas, spec, match=None, group=None, remove=False):
    """Retag (or with remove=True drop) the features of `group` (default: areas) chosen by building type or
    `match`, inside/outside an area tag zone and inside the optional `ring` ([[lat, lon], ...])."""
    import zlib

    from shapely.prepared import prep

    def zone_of(text):
        if not text:
            return None
        k, _, v = str(text).partition("=")
        gs = [f.geom for f in areas if f.tags.get(k) == v and "building" not in f.tags]
        return prep(unary_union([g if g.is_valid else g.buffer(0) for g in gs])) if gs else None

    ring = prep(Polygon(_lonlat(spec["ring"]))) if spec.get("ring") else None
    group = areas if group is None else group
    inside, outside = zone_of(spec.get("inside")), zone_of(spec.get("outside"))
    types = set(str(t) for t in spec.get("types", [])) or None
    unless = list(spec.get("unless", []))
    mix = spec.get("mix") or [{"weight": 1, "tags": {}}]
    total = sum(float(m.get("weight", 1)) for m in mix)
    count = 0
    for i, f in enumerate(group):
        if match is not None:
            if any(f.tags.get(k) not in (v if isinstance(v, list) else [v]) for k, v in match.items()) \
                    or any(k in f.tags for k in unless):
                continue
        else:
            b = f.tags.get("building")
            if b is None or (types and b not in types) or any(k in f.tags for k in unless):
                continue
        p = f.geom.representative_point()
        if (inside is not None and not inside.contains(p)) or (outside is not None and outside.contains(p)) \
                or (ring is not None and not ring.contains(p)):
            continue
        if remove:
            group[i] = None
            count += 1
            continue
        u = (zlib.crc32(f"{f.osm_type}{f.osm_id}".encode()) % 10007) / 10007 * total
        acc, pick = 0.0, mix[-1]
        for m in mix:
            acc += float(m.get("weight", 1))
            if u < acc:
                pick = m
                break
        tags = dict(f.tags)
        tags.update({k: str(v) for k, v in (spec.get("tags") or {}).items()})
        tags.update({k: str(v) for k, v in (pick.get("tags") or {}).items()})
        group[i] = dataclasses.replace(f, tags=tags)
        count += 1
    group[:] = [f for f in group if f is not None]
    return count


def apply(osm, edits, centre, log=print):
    """-> a copy of OsmData with the edits applied (the cache's object is left alone)."""
    if not edits:
        return osm
    nodes, lines, areas = list(osm.nodes), list(osm.lines), list(osm.areas)
    counter = [0]

    def new_id():
        counter[0] += 1
        return SYNTHETIC_ID + counter[0]

    stats = dict(retag=0, remove=0, area=0, line=0, sidewalks=0, retag_buildings=0)
    for e in edits:
        if "retag" in e or "remove" in e:
            key = _ref(e.get("retag") or e.get("remove"))
            hit = 0
            for group in (nodes, lines, areas):
                for i, f in enumerate(group):
                    if (f.osm_type, f.osm_id) != key:
                        continue
                    hit += 1
                    if "remove" in e:
                        group[i] = None
                    else:
                        tags = dict(f.tags)
                        for k, v in (e.get("tags") or {}).items():
                            if v is None:
                                tags.pop(k, None)
                            else:
                                tags[k] = str(v)
                        group[i] = dataclasses.replace(f, tags=tags)
                group[:] = [f for f in group if f is not None]
            if not hit:
                log(f"osm_edits: {e.get('retag') or e.get('remove')} not in the extract; skipped")
            stats["remove" if "remove" in e else "retag"] += bool(hit)
        elif "area" in e:
            ring = _lonlat(e["ring"])
            poly = Polygon(ring)
            if not poly.is_valid:
                poly = poly.buffer(0)
            tags = {"area": "yes", **{k: str(v) for k, v in e["area"].items()}}
            areas.append(Feature("way", new_id(), tags, poly))
            stats["area"] += 1
        elif "line" in e:
            lines.append(Feature("way", new_id(), {k: str(v) for k, v in e["line"].items()}, LineString(_lonlat(e["coords"]))))
            stats["line"] += 1
        elif "retag_where" in e or "remove_where" in e:
            spec = e.get("retag_where") or e.get("remove_where")
            match = {k: ([str(x) for x in v] if isinstance(v, list) else str(v)) for k, v in spec["match"].items()}
            for kind in spec.get("in", ["areas"]):
                group = {"areas": areas, "lines": lines, "nodes": nodes}[kind]
                n = _retag_buildings(areas, spec, match, group=group, remove="remove_where" in e)
                stats["remove_where" if "remove_where" in e else "retag_buildings"] = \
                    stats.get("remove_where" if "remove_where" in e else "retag_buildings", 0) + n
        elif "retag_buildings" in e:
            stats["retag_buildings"] += _retag_buildings(areas, e["retag_buildings"])
        elif "medians" in e:
            made = _medians(dataclasses.replace(osm, lines=lines), e["medians"], centre, new_id)
            areas.extend(made)
            stats["medians"] = stats.get("medians", 0) + len(made)
        elif "sidewalks" in e:
            made = _sidewalks(dataclasses.replace(osm, lines=lines, areas=areas), e["sidewalks"], centre, new_id)
            areas.extend(made)
            stats["sidewalks"] += len(made)
        else:
            raise ValueError(f"osm_edits: unknown edit {e!r}")
    log(f"osm_edits: {stats}")
    return dataclasses.replace(osm, nodes=nodes, lines=lines, areas=areas)
