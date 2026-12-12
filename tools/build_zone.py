#!/usr/bin/env python3
"""Build a walkable low-poly 3D zone (FORMATS.md: zone.json, chunks.pak, height.bin).

    tools/.venv/bin/python tools/fetch_dem.py --zone stanford     # once (cached)
    tools/.venv/bin/python tools/build_zone.py --zone stanford

Inputs: tools/regions.yaml (zone origin/polygon/bbox/chunk_size/style), USGS 3DEP DEM (fetch_dem.py),
OpenStreetMap via Overpass (zone_osm.py) or, for private places (osm_source: region), the zone's 2D
region .osm.pbf clipped from a state extract. Outputs go to data/zones/<zone>/.

Every chunk gets LOD classes (FORMATS.md SubMesh.lod): lod 0 terrain + area paint + water, lod 1
near-only detail (buildings with facades, decals, props, trees, big landmarks), lod 2 far-only
stand-ins (buildings as plain boxes, landmark footprints, merged tree blobs; <= FAR_CAP tris).
"""
import argparse
import collections
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
import multiprocessing
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import linemerge, nearest_points, unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import prop_colliders  # noqa: E402
import roof_colliders  # noqa: E402
import pnfmt as F                                   # noqa: E402
import zone_osm                                     # noqa: E402
from fetch_dem import Dem                           # noqa: E402
import zone_detail                                  # noqa: E402
import zone_decals                                  # noqa: E402
import zone_lights                                   # noqa: E402
import zone_bake                                    # noqa: E402
import zone_landmarks                               # noqa: E402
import stanford_heroes                              # noqa: E402
import zone_props                                   # noqa: E402
from build_workers import DEFAULT_JOBS, positive_jobs, worker_limit
import campus_buildings
import campus_config
import campus_facade
import campus_ground
import campus_landmarks
import zone_suburb                                  # noqa: E402
import zone_lidar_trees
import zone_far                                     # noqa: E402
from zone_style import get_style                    # noqa: E402
from zone_buildings import (PASSAGE_OPEN_H, PathIndex, building_mesh, collider_rings, detailed_building,   # noqa: E402
                            plan_openings, solid_minus_passages)
from zone_common import ROOT, Mesh, Proj, load_zone_cfg, pack_abgr, shade, stable_rand   # noqa: E402
from zone_common import material_id, materials   # noqa: E402
import zone_common   # noqa: E402
import zone_buildings   # noqa: E402
from zone_style import (DECAL_KEYS, NEUTRAL_ROOFS, NEUTRAL_WALLS, PAINT_PRIORITY, PAL, HOUSEY,   # noqa: E402
                        area_paint, building_height, landcover, line_paint, parse_len, water_kind)
from zone_terrain import Terrain                    # noqa: E402
from models import hoover, memchu, oval, quad, trees   # noqa: E402

TRI_TARGET_AVG = 3000
TRI_CAP = 6000            # hard cap on near triangles (lod 0 + lod 1) per chunk; styles may lower it
FAR_CAP = 700             # far stand-ins (lod 2) per chunk, not counting the coarse far ground
FAR_TERRAIN_M = 32.0      # far ground: terrain grid (m) and draped major paint
FAR_DROP = 0.25           # far ground sits this much lower, so it never pokes through a near neighbour
FAR_PAINT_KEYS = ("road", "road_minor", "parking", "water", "pitch", "track", "oval_lawn", "lakebed", "plaza",
                  "golf_fairway", "golf_green", "golf_rough", "bunker", "island", "dirt", "court", "court_play")
COURT_SURFACES = {"decoturf", "acrylic", "hard", "plexipave", "laykold"}
TENNIS_COURT = (23.77, 10.97)       # the doubles court, m


def court_paint(geom, tags, paint):
    """Stanford's pitches by surface: a hard tennis court is a green surround (the outline, -> "court") with its blue
    playing area added to paint["court_play"] (the doubles court centred on a single court's outline), sand is
    "pitch_sand"; None keeps the grass pitch (r21 view 103: Taube's courts read as lawn). A block of courts
    mapped as one outline is listed in paint["court_block"] for court_blocks()."""
    surf, sport = tags.get("surface"), (tags.get("sport") or "").split(";")[0]
    if surf == "sand":
        return "pitch_sand"
    if surf not in COURT_SURFACES or sport not in ("tennis", ""):
        return None
    for p in zone_osm.iter_polygons(geom):
        c = np.asarray(p.minimum_rotated_rectangle.exterior.coords)[:4]
        e1, e2 = c[1] - c[0], c[2] - c[1]
        if np.hypot(*e1) < np.hypot(*e2):
            e1, e2 = e2, e1
        L, W = np.hypot(*e1), np.hypot(*e2)
        if TENNIS_COURT[0] + 1.5 <= L <= 45.0 and TENNIS_COURT[1] + 1.5 <= W:
            u, v, m = e1 / L, e2 / W, c.mean(axis=0)
            hl, hw = TENNIS_COURT[0] / 2, TENNIS_COURT[1] / 2
            play = Polygon([tuple(m + a * hl * u + b * hw * v) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
        else:
            paint["court_block"].append(p)
            continue
        play = play.intersection(p)
        if not play.is_empty and play.area > 20.0:
            paint["court_play"].append(play)
    return "court"


def court_blocks(paint):
    """A block of courts mapped as one outline: its courts side by side across the block (a doubles court every
    ~18 m, long sides across it) in blue on its green, or, too narrow for that, blue inside a 2.5 m surround; none
    where its single courts are mapped too (they draw on its green). Pops paint["court_block"]."""
    blocks = paint.pop("court_block", [])
    singles = shapely.STRtree(paint["court_play"]) if paint.get("court_play") else None
    for p in blocks:
        if singles is not None and len(singles.query(p, predicate="intersects")):
            continue
        c = np.asarray(p.minimum_rotated_rectangle.exterior.coords)[:4]
        e1, e2 = c[1] - c[0], c[2] - c[1]
        if np.hypot(*e1) < np.hypot(*e2):
            e1, e2 = e2, e1
        L, W = np.hypot(*e1), np.hypot(*e2)
        if W >= TENNIS_COURT[0] + 3.0:
            u, v, m0 = e1 / L, e2 / W, c.mean(axis=0)
            n = max(1, int(round(L / 18.3)))
            hl, hw = TENNIS_COURT[1] / 2, TENNIS_COURT[0] / 2
            for i in range(n):
                m = m0 + u * (-L / 2 + L * (i + 0.5) / n)
                play = Polygon([tuple(m + a * hl * u + b * hw * v) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
                play = play.intersection(p)
                if not play.is_empty and play.area > 20.0:
                    paint["court_play"].append(play)
            continue
        play = p.buffer(-2.5, join_style="mitre")
        if not play.is_empty and play.area > 20.0:
            paint["court_play"].append(play)
PAINT_LIFT = 0.15
WATER_KINDS = {"water", "pool", "water_edge"}
SKY_RGB = [140, 196, 242]
FOG_RGB = [206, 224, 240]
FOG_START, FOG_END = 120, 220

# Landmark OSM ids (looked up by name as a fallback, so OSM edits don't silently drop them)
HOOVER = {"id": 232805688, "name": "Hoover Tower"}
MEMCHU = {"id": 836474103, "name": "Memorial Church"}
MAINQUAD = {"id": 35820, "name": "Main Quad"}
BIKES_HOT = 0.35                  # rack occupancy in near_cap_areas chunks (the Quad front view, S1 2026-12-09)
# the Quad's sandstone in a baked desktop capture read #DECA9C in sun against the photos' #D4B994 (S4, S1 2026-12-09):
# a touch darker and more orange
QUAD_WALL_TINT = np.array((0.95, 0.912, 0.94))
MAIN_QUAD_EAVE_M = 10.5           # OSM says 5 levels (incl. basement/roof); the real quad is ~2-3 storeys


def log(*a):
    print(*a, flush=True)


class Zone:
    def __init__(self, zone_id, cfg=None, out_dir=None):
        self.id = zone_id
        self.cfg = load_zone_cfg(zone_id) if cfg is None else cfg
        lat0, lon0 = self.cfg["origin"]
        self.proj = Proj(lat0, lon0)
        self.cs = float(self.cfg["chunk_size"])
        w, s, e, n = self.cfg["bbox"]
        x0, z1 = self.proj.fwd(s, w)
        x1, z0 = self.proj.fwd(n, e)
        self.bbox_xz = (float(x0), float(z0), float(x1), float(z1))
        self.chunk_range = (int(math.floor(x0 / self.cs)), int(math.floor(z0 / self.cs)),
                            int(math.floor(x1 / self.cs)), int(math.floor(z1 / self.cs)))
        if "radius_m" in self.cfg:
            edge = math.ceil(self.cfg["radius_m"] / self.cs)
            self.chunk_range = (-edge, -edge, edge - 1, edge - 1)
        # private zones (private/regions.yaml) build into data/private/zones/<id>
        self.out_dir = out_dir if out_dir is not None else os.path.join(
            ROOT, "data", "private" if self.cfg.get("_private") else "", "zones", zone_id)
        self.dev = False
        dev = os.environ.get("PSPNAV_DEV_CHUNKS")
        if dev and out_dir is None:
            # quick look-dev builds: only the chunks within N of the origin, written to tools/cache/dev_zones
            r = int(dev)
            c0, c1, c2, c3 = self.chunk_range
            self.chunk_range = (max(c0, -r), max(c1, -r), min(c2, r - 1), min(c3, r - 1))
            self.out_dir = os.path.join(HERE, "cache", "dev_zones", zone_id)
            self.dev = True

    def to_xz(self, geom):
        kx, kz, lon0, lat0 = self.proj.kx, self.proj.kz, self.proj.lon0, self.proj.lat0
        return shapely.transform(geom, lambda a: np.column_stack([(a[:, 0] - lon0) * kx, -(a[:, 1] - lat0) * kz]))

    def chunk_of(self, x, z):
        return int(math.floor(x / self.cs)), int(math.floor(z / self.cs))

    def chunk_box(self, cx, cz):
        return box(cx * self.cs, cz * self.cs, (cx + 1) * self.cs, (cz + 1) * self.cs)

    def chunk_cuts(self):
        """`bbox_cut` rectangles ([minLon, minLat, maxLon, maxLat], like bbox) in zone xz: chunks whose
        centre falls inside one are not built, so a bbox can reach out to a landmark along one edge
        without a whole new row of chunks."""
        cuts = []
        for w, s, e, n in self.cfg.get("bbox_cut") or ():
            x0, z1 = self.proj.fwd(s, w)
            x1, z0 = self.proj.fwd(n, e)
            cuts.append((float(x0), float(z0), float(x1), float(z1)))
        return cuts

    def chunks(self):
        cx0, cz0, cx1, cz1 = self.chunk_range
        radius = self.cfg.get("radius_m")
        cuts = self.chunk_cuts()
        for cz in range(cz0, cz1 + 1):
            for cx in range(cx0, cx1 + 1):
                mx, mz = (cx + 0.5) * self.cs, (cz + 0.5) * self.cs
                if any(x0 <= mx <= x1 and z0 <= mz <= z1 for x0, z0, x1, z1 in cuts):
                    continue
                if radius is None or self.chunk_box(cx, cz).distance(Point(0, 0)) < radius:
                    yield cx, cz


class ChunkData:
    """Everything that ends up in one chunk, kept by budget tier so enforce_budget() can thin it:
    parts (terrain, landmarks: always kept), paint (draped ground + water, decals droppable),
    bld (building records, re-meshable at a lower facade level), trees (mapped), trees_proc
    (procedural groves / oak savanna), props ((P, C, prio): 0 = OSM-tagged, 1 = procedural)."""

    def __init__(self):
        self.parts = collections.defaultdict(list)
        self.paint = []
        self.bld = []
        self.trees = []
        self.trees_proc = []
        self.props = []
        self.prop_cols = []
        self.prop_lights = {}                         # id of daytime triangle array -> night overlay
        self.night_extra = []                         # [(P, C)] emissive overlays that are always kept (lit pools)
        self.colliders = []                           # (ring, top_m)
        self.roof_records = {}                        # building identity -> packed facets
        self.roof_eaves = {}                          # collider identity -> eave metres
        self.tree_pts = []                            # (x, y, z, height, width, kind) for far blobs
        self.far_extra = []                           # [(P, C)] extra lod-2 props (hero props)
        self.tex = []                                 # [(kind, P, C, UV, material)] textured near (landmarks)

    def add(self, kind, P, C):
        if len(P):
            self.parts[kind].append((P, C))

    def items(self, kind, lod=None):
        if kind in (F.SUB_GROUND, F.SUB_WATER):
            return [(P, C) for k, P, C, l in self.paint if k == kind and (lod is None or l == lod)] + \
                (self.parts.get(kind, []) if lod in (None, 0) else [])
        if kind == F.SUB_BUILDING:
            return [(r["P"], r["C"]) for r in self.bld if len(r["P"])] + self.parts.get(kind, [])
        if kind == F.SUB_TREE:
            return self.trees + self.trees_proc
        if kind == F.SUB_PROP:
            return [(P, C) for P, C, _ in self.props]
        return self.parts.get(kind, [])

    def tri_count(self):
        return (sum(len(P) for v in self.parts.values() for P, _ in v) + sum(len(P) for _, P, _, _ in self.paint)
                + sum(len(r["P"]) + (len(r["T"][0]) if r.get("T") else 0) for r in self.bld)
                + sum(len(P) for P, _ in self.trees + self.trees_proc)
                + sum(len(P) for P, _, _ in self.props) + sum(len(t[1]) for t in self.tex))


def flat_roof_slab(m, poly, y0, y1, col):
    """Thin flat slab (top, underside, edge band) over poly."""
    from zone_buildings import flat_roof, walls
    p = shapely.geometry.polygon.orient(poly, 1.0)
    flat_roof(m, p, y1, col)
    n0 = len(m)
    flat_roof(m, p, y0, col * 0.7)
    P, C, T_ = m.arrays()
    P[n0:] = P[n0:][:, [0, 2, 1]]
    walls(m, p, y0, y1, col * 0.9)


NIGHT_POINTS = []            # night light points of the zone being built (lights.bin)
DORM_TYPES = {"dormitory", "residential", "apartments", "hotel"}
HOUSE_TYPES = {"house", "detached", "semidetached_house", "terrace", "bungalow"}
ACADEMIC_TYPES = {"university", "college", "school", "office", "commercial", "public", "civic", "government",
                  "library", "retail", "industrial", "hospital"}


def night_profile(tags, house=False):
    """Which windows are busy after dark: dorms and homes stay lit late, academic and office buildings
    empty out (zone_lights.PROFILES)."""
    b = tags.get("building")
    if house or b in HOUSE_TYPES:
        return "house"          # homes keep the 40% share their pak budgets were sized for
    if b in DORM_TYPES or tags.get("residential") or tags.get("amenity") == "dormitory":
        return "dorm"
    if b in ACADEMIC_TYPES or tags.get("amenity") in ("university", "college", "school", "library"):
        return "academic"
    return "default"


def make_building(rec, roof_parts=None):
    """Mesh a building record at rec['level'] -> (P, C baked, walk_top per part)."""
    ocm = rec.get("ocm")                       # Stanford Open Campus Map mesh (tools/stanford_ocm.py)
    if ocm is not None:
        import stanford_ocm
        if not ocm["hybrid"] or rec.get("ocm_piece"):
            return stanford_ocm.make(rec, roof_parts, split_tex=split_tex)
    m, walks, night = Mesh(), [], zone_lights.night_mesh(rec.get("night_profile", "default"))
    rec.pop("night", None)
    finish = rec.get("finish")
    roof_factory = stanford_ocm.roof_factory(rec) if ocm is not None else None     # hybrid: the dataset's roof
    if finish is not None:
        base, top = rec["base_y"], rec["top_y"]
        landmark = rec.get("landmark")

        def roof_factory(poly):
            if landmark and landmark["type"] == "stadium_bowl":
                return campus_landmarks.StadiumRoof(poly, base, top, landmark.get("parameters", {}))
            spec = finish
            if landmark and landmark["type"] in campus_landmarks.BODY_FRACTION:
                spec = {**finish, "shape": "flat"}
            return campus_buildings.Roof(poly, base, top, spec)

    # building=roof / carport: slab on corner posts, no walls. Not under a campus landmark: pavilions, gazebos,
    # well-houses and bandstands are often mapped building=roof, and their model (decoration) must stay (UNC Old Well)
    if rec.get("canopy") and not rec.get("landmark"):
        from models.prims import box as _box
        for p in rec["parts"]:
            y1 = min(rec["top_y"], rec["base_y"] + 4.4)
            flat_roof_slab(m, p, y1 - 0.35, y1, rec["roof_col"])
            for x, z in list(p.minimum_rotated_rectangle.exterior.coords)[:4]:
                c = p.centroid
                k = 0.6 / max(1e-6, math.hypot(x - c.x, z - c.y))
                _box(m, x + (c.x - x) * k, z + (c.y - z) * k, 0.3, 0.3, rec["base_y"], y1 - 0.35, rec["st"].wall)
            walks.append(y1)
        P, C = m.bake()
        return P, C, walks
    fac = rec.get("facade")
    eaves = rec["eaves"] = []
    for pi, p in enumerate(rec["parts"]):
        roof_triangles = [] if roof_parts is not None else None
        near = fac is not None and (rec["level"] >= 3 or (fac["cls"] == "curtain" and rec["level"] == 0))
        # a campus chunk over budget strips level 3 down to 2 but keeps the entrances (doors, porticos)
        entrances = fac is not None and not near and rec["level"] == 2 and rec.get("keep_entrances")
        doors = []
        if near or entrances:   # street-level facade detail (tools/campus_facade.py): doors on the path side
            doors = fac["doors"].get(pi)
            if doors is None:
                doors = fac["doors"][pi] = fac["index"].doors(p, fac["cls"] in ("georgian", "beaux_arts")) if p.area >= 60 else []
        hidden = (rec.get("hidden") or {}).get(pi)
        blocked = ([hidden] if hidden is not None else []) + [g_ for g_, ylo, _ in (rec.get("hidden_y") or {}).get(pi, [])
                                                              if ylo <= rec["base_y"] + 1.0]
        for g_ in blocked if doors else ():   # no door into a party wall
            doors = [d for d in doors if not shapely.contains_xy(g_, d[0] + d[2] * 0.6, d[1] + d[3] * 0.6)]
        rec["st"].door_gaps = campus_facade.door_spans(p, doors, fac["cls"]) if near or entrances else None
        rec["st"].hidden = hidden
        rec["st"].hidden_y = (rec.get("hidden_y") or {}).get(pi)
        rec["st"].passage_open = rec.get("passage_open")
        if rec.get("bay0"):         # campus_budget's last facade step: level 0 with the bay tile (zone_buildings)
            rec["st"].bay_level0 = True
        bm, walk, eave = detailed_building(p, rec["base_y"], rec["top_y"], rec["st"], rec["roof_col"], rec["roof"],
                                           level=rec["level"], rooftop_box=rec["boxes"], passages=rec.get("passages"), night=night,
                                           roof_factory=roof_factory, roof_triangles=roof_triangles,
                                           ground_y=rec.get("floor_y"))
        rec["st"].hidden = rec["st"].hidden_y = rec["st"].passage_open = None
        eaves.append(eave)
        if finish is not None and finish.get("gable_end") == "stepped" and finish.get("shape") == "gabled" \
                and rec["level"] >= 1 and eave is not None and rec["top_y"] - eave > 0.5:
            # Jacobean / Flemish ranges (the Penn Quad): crow-stepped parapets on the free gable ends only
            from models.campus_kit import stepped_gables
            bm.extend(stepped_gables(p, eave, rec["top_y"], rec["st"].wall, across=finish.get("across", False),
                                     steps=4 if rec["level"] >= 2 else 2, skip=blocked))
        if finish is not None and finish.get("wall_gables") and finish.get("shape") == "gabled" \
                and rec["level"] >= 1 and eave is not None and rec["top_y"] - eave > 2.0:
            # roof:wall_gables (the Penn Quad): brick cross gables out of the long walls every `spacing` m
            from models.campus_kit import wall_gables
            bm.extend(wall_gables(p, eave, rec["top_y"], rec["st"].wall, rec["roof_col"], rec["st"].window,
                                  spacing=float(finish["wall_gables"]), across=finish.get("across", False), skip=blocked))
        if finish is not None and finish.get("dormers") and finish.get("shape") in ("gabled", "hipped") \
                and rec["level"] >= 3 and eave is not None \
                and rec["top_y"] - eave >= float(finish["dormers"].get("min_rise_m", 3.0)) and not rec.get("landmark"):
            # campus roof_dormers (Harvard's Georgian dorms): a row of dormers in the slate, near detail only
            from models.campus_kit import dormers
            dm = finish["dormers"]
            bm.extend(dormers(p, eave, rec["top_y"], finish["shape"], rec["roof_col"], rec["st"].trim, rec["st"].window,
                              spacing=float(dm.get("spacing_m", 5.5)), width=float(dm.get("width_m", 1.6)),
                              across=finish.get("across", False), skip=blocked))
        if fac is not None:
            campus_facade.emit_flat_sink(bm, rec["st"])
        if near:
            if fac.get("base_col") is not None:
                campus_facade.recolour_base(bm, rec["st"], campus_facade.string_course_y(rec["base_y"], eave, rec["st"]),
                                            fac["base_col"])
            em = campus_facade.extras(p, rec["base_y"], eave, rec["st"], dict(fac, doors=doors),
                                      y_at=fac["y_at"], roof=rec["roof"])
            campus_facade.STATS[fac["cls"]] += len(em)
            campus_facade.STATS["doors"] += len(doors)
            bm.extend(em)
        elif entrances and doors:
            bm.extend(campus_facade.extras(p, rec["base_y"], eave, rec["st"], dict(fac, doors=doors),
                                           y_at=fac["y_at"], roof=rec["roof"], entrances_only=True))
        if roof_parts is not None:
            roof_parts.append(roof_triangles)
        m.extend(bm)
        walks.append(walk)
    if len(night):
        rec["night"] = zone_lights.unlit(night)
    if finish is not None:
        _, colours, _ = m.arrays()
        roof_faces = np.all(np.isclose(colours, rec["roof_col"]), axis=(1, 2))
        spacing = rec["st"].spacing if rec["level"] == 1 or getattr(rec["st"], "ribbon", False) else None
        P, C, used, textured = campus_buildings.finish_mesh(
            m, finish, rec["st"].window, roof_faces, window_spacing=spacing,
            trim_colour=rec["st"].trim if fac is not None else None,
            base_colour=fac.get("base_col") if fac is not None else None,
            plain_colours=campus_facade.PLAIN_COLOURS if fac is not None else (),
            bay_colour=getattr(rec["st"], "bay", None) if rec["level"] == 1 or rec.get("bay0") else None,
            bay_spacing=rec["st"].spacing, bay_floor=rec["st"].floor_h)
        rec["textured"], rec["textured_mask"] = textured, used
    elif ocm is not None:
        if TEXTURED:
            stanford_ocm.wall_tex(m, rec)      # the shell walls wear the dataset wall material's tile and window bays
        P, C, rec["T"] = split_tex(m)          # the dataset roof keeps its tiles (stanford_ocm_materials)
        stanford_ocm.bay_uv(rec)
        walks = stanford_ocm.part_walks(rec, walks)
    else:
        P, C = m.bake()
    if rec.get("decoration") is not None:
        # a model's `with m.material(...)` faces (deco_split: its plain part + PNCK v2 textured part); the far
        # stand-in keeps the whole baked decoration
        split = rec.get("deco_split")
        positions, colours = rec["decoration"] if split is None else split[:2]
        courts = landmark_courts(rec)
        if courts is not None and len(positions):
            # landmark crowns (chapel gable, pagoda tiers, clock tower ...) mass on the footprint's extent: keep
            # its courts open
            positions, colours = cut_courts(positions, colours, courts, rec["base_y"] + 1.0)
        P, C = np.concatenate([P.reshape(-1, 3, 3), positions]), np.concatenate([C, colours])
        if split is not None:
            dT = split[2]
            if courts is not None:          # textured faces over a court go whole (their UVs don't re-cut)
                cen = dT[0][:, :, [0, 2]].mean(axis=1)
                keep = ~((dT[0][:, :, 1].min(axis=1) > rec["base_y"] + 1.0)
                         & shapely.contains_xy(courts, cen[:, 0], cen[:, 1]))
                dT = tuple(a[keep] for a in dT)
            own = rec.get("T") if ocm is not None else None
            rec["T"] = dT if own is None else tuple(np.concatenate([a, b]) for a, b in zip(own, dT))
    if rec.get("arcade") is not None and len(rec["arcade"][0]):
        aP, aC = rec["arcade"]
        if rec.get("hidden"):           # the facade over an arcade on a party wall goes with the wall
            keep = ~zone_buildings.hidden_wall_mask(aP, unary_union(rec["parts"]), unary_union(list(rec["hidden"].values())))
            aP, aC = aP[keep], aC[keep]
        P = np.concatenate([P.reshape(-1, 3, 3), aP])
        C = np.concatenate([C, aC])
    return P, C, walks


def landmark_courts(rec, min_area=25.0):
    """Courtyards (inner rings >= min_area m2) of a landmark record's footprint, shrunk clear of the court walls'
    trim and prepared, or None. The stadium bowl and the gothic quad (parapets along the rings) keep theirs open."""
    kind = (rec.get("landmark") or {}).get("type") if isinstance(rec.get("landmark"), dict) else None
    if not rec.get("landmark") or kind in ("stadium_bowl", "collegiate_gothic_quad"):
        return None
    # the holes of the parts' union: a court ring of one footprint, a court enclosed by several building:parts, or
    # (a pin on one building:part, whose crown spans its building) the courts of the part's building outline
    whole = unary_union([p for p in [*rec["parts"], rec.get("base_outline")] if p is not None and p.is_valid
                         and p.geom_type in ("Polygon", "MultiPolygon")])
    # a landmark's `court_inset_m` (default 0.6) holds the cut further off the court walls, so detail proud of a
    # wall on the ring survives (East Pyne's gate-tower oriel and arch over its courtyard)
    inset = float(((rec.get("landmark") or {}).get("parameters") or {}).get("court_inset_m", 0.6))
    courts = [Polygon(r).buffer(-inset) for p in getattr(whole, "geoms", [whole]) if p.geom_type == "Polygon"
              for r in p.interiors if Polygon(r).area >= min_area]
    courts = [c for c in courts if not c.is_empty]
    if not courts:
        return None
    u = unary_union(courts)
    shapely.prepare(u)
    return u


def cut_courts(P, C, courts, y_min):
    """Triangles (n,3,3) with colours (n,3) less what floats over a courtyard above y_min: sloped and flat
    triangles are clipped to the court outline in plan (re-triangulated on their own plane), upright ones over
    the court are dropped. -> (P, C)."""
    P = np.asarray(P, float).reshape(-1, 3, 3)
    if not len(P):
        return P, C
    above = P[:, :, 1].min(axis=1) > y_min
    xz = P[:, :, [0, 2]]
    area2 = np.abs((xz[:, 1, 0] - xz[:, 0, 0]) * (xz[:, 2, 1] - xz[:, 0, 1])
                   - (xz[:, 2, 0] - xz[:, 0, 0]) * (xz[:, 1, 1] - xz[:, 0, 1]))
    flat = area2 > 1e-4
    tris = shapely.polygons(xz)
    hit = above & shapely.intersects(courts, tris)
    if not hit.any():
        return P, C
    upright = hit & ~flat
    cen = xz.mean(axis=1)
    drop = upright & shapely.contains_xy(courts, cen[:, 0], cen[:, 1])
    clip = np.nonzero(hit & flat)[0]
    keep = ~(drop | (hit & flat))
    outP, outC = [P[keep]], [C[keep]]
    for i in clip:
        rest = tris[i].difference(courts)
        if rest.is_empty:
            continue
        a, b, c = P[i]
        n = np.cross(b - a, c - a)
        if abs(n[1]) < 1e-9:
            continue
        for g in getattr(rest, "geoms", [rest]):
            if g.geom_type != "Polygon" or g.area < 1e-4:
                continue
            T = zone_common.earcut_polygon(g)
            if not len(T):
                continue
            Y = a[1] - (n[0] * (T[:, :, 0] - a[0]) + n[2] * (T[:, :, 1] - a[2])) / n[1]
            Q = np.stack([T[:, :, 0], Y, T[:, :, 1]], axis=2)
            # keep the source winding (the face's facing)
            qn = np.cross(Q[:, 1] - Q[:, 0], Q[:, 2] - Q[:, 0])[:, 1]
            Q[qn * n[1] < 0] = Q[qn * n[1] < 0][:, ::-1]
            outP.append(Q)
            outC.append(np.repeat(C[i][None], len(Q), axis=0))
    return np.concatenate(outP), np.concatenate(outC).astype(C.dtype)


def passage_soffits(T, footprint, passages, ways, heights):
    """[(passage polygon, soffit y)]: each passage's soffit PASSAGE_OPEN_H (or the campus yaml passage_heights entry
    for its path's way) over the highest ground of the walk inside the footprint, so a passage up a slope keeps
    its headroom at the top end (zone_buildings._passage_walls)."""
    out = []
    for pp, way in zip(passages, ways):
        inside = pp.intersection(footprint)
        if inside.is_empty:
            continue
        xz = shapely.get_coordinates(shapely.segmentize(inside.boundary, 2.0))
        floor = max(float(T.y_at(float(x), float(z))) for x, z in xz)
        out.append((pp, floor + float(heights.get(way, PASSAGE_OPEN_H))))
    return out


def clean_footprint(g, w=0.02):
    """Footprint polygons without zero-width slits, spikes and slivers (< 2w wide): a ring that runs out along an
    edge and back (OSM, or a footprint split) draws two coincident opposite walls that z-fight. -> [Polygon]."""
    if not g.is_valid:
        g = shapely.make_valid(g)
    g = g.buffer(w, join_style="mitre", mitre_limit=10.0).buffer(-2 * w, join_style="mitre", mitre_limit=10.0)
    g = g.buffer(w, join_style="mitre", mitre_limit=10.0)       # closing (slits) then opening (spikes)
    return [p for p in zone_osm.iter_polygons(g) if p.area > 0.5]


PARTY_Y_TOL = 0.3       # m: a neighbour covers a wall when it starts no higher and reaches at least this close to its eave


def party_walls(chunks):
    """Drop the walls that face into a neighbouring building (zone_buildings.visible_pieces): terraces, college
    ranges and building:part splits otherwise draw two coincident opposite faces per shared wall, which z-fight in
    the 16-bit depth buffer, and walls buried inside a taller neighbour cost triangles nobody sees. Sets
    rec['hidden'][part] for every part with a covered stretch and re-meshes those records.
    -> (records re-meshed, triangles saved)."""
    items = []
    for cd in chunks.values():
        for rec in cd.bld:
            if rec.get("canopy") or not rec.get("eaves") or len(rec["eaves"]) != len(rec["parts"]):
                continue
            bowl = (rec.get("landmark") or {}).get("type") == "stadium_bowl"
            deco = rec.get("landmark") and rec.get("decoration") is not None and len(rec["decoration"][0])
            for pi, (p, e, wk) in enumerate(zip(rec["parts"], rec["eaves"], rec.get("walks") or rec["eaves"])):
                if p.geom_type == "Polygon" and p.is_valid and p.area > 1.0:
                    far_top = max(wk if deco and not zone_far.roof_landmark(rec) else rec.get("crown_top", wk),
                                  rec["base_y"] + 2.5)   # zone_far.far_building
                    # a grounded neighbour starts at the lowest terrain under it, so below the terrain along the
                    # shared wall: only a raised part (building:part min_height) must start below this wall
                    # a dataset tower (stanford_ocm mass_records) starts under its podium's eave, not on the ground:
                    # counted as grounded it hid the podium's walls under it (the Alumni Center's floating storey)
                    base = -1e9 if rec.get("min_h", 0) < 0.5 and rec.get("ocm_mass") is None else rec["base_y"]
                    # a stadium bowl is hollow: it covers only the walls on its own outline (a 0.35 m rim strip)
                    cover = p.intersection(p.boundary.buffer(zone_buildings.PARTY_PROBE + 0.1)) if bowl else p
                    items.append((p, rec["base_y"], e, rec, pi, far_top, base, cover))
    if len(items) < 2:
        return 0, 0
    tree = shapely.STRtree([it[0] for it in items])
    todo = {}
    for i, (p, base, eave, rec, pi, far_top, _, _) in enumerate(items):
        ring = p.boundary.buffer(zone_buildings.PARTY_PROBE + 0.05)        # courtyard rings too
        allc = [j for j in tree.query(ring) if j != i]
        cand = [j for j in allc if items[j][6] <= base + PARTY_Y_TOL]
        near = [items[j][7] for j in cand if items[j][2] >= eave - PARTY_Y_TOL]
        # neighbours covering only part of this wall's height (a raised building:part over a lower range, a lower
        # neighbour against a taller one): cut that band out of the wall (zone_buildings.cut_covered)
        part_cov = []
        for j in allc:
            if items[j][6] <= base + PARTY_Y_TOL and items[j][2] >= eave - PARTY_Y_TOL:
                continue
            ylo, yhi = max(items[j][6], base), min(items[j][2], eave)
            # a dataset tower's walls start 0.5 m under its podium's eave: that band leaves the podium wall
            tower = items[j][3].get("ocm_mass") is not None and items[j][3] is not rec
            if (yhi - ylo > 0.5 or tower and yhi - ylo > 0.1) and items[j][7].intersection(ring).area >= 0.5:
                part_cov.append((items[j][7], ylo, yhi))
        if part_cov:
            for g_, _, _ in part_cov:
                shapely.prepare(g_)
            rec.setdefault("hidden_y", {})[pi] = part_cov
            todo[id(rec)] = rec
        far = [items[j][7] for j in cand if items[j][5] >= far_top - PARTY_Y_TOL]
        if far:              # the far stand-in (zone_far) has its own wall tops
            hf = unary_union(far)
            if hf.intersection(ring).area >= 0.5:
                shapely.prepare(hf)
                rec.setdefault("hidden_far", {})[pi] = hf
        if not near:
            continue
        hidden = unary_union(near)
        if hidden.intersection(ring).area < 0.5:
            continue
        shapely.prepare(hidden)
        rec.setdefault("hidden", {})[pi] = hidden
        todo[id(rec)] = rec
    saved = 0
    for rec in todo.values():
        n0 = len(rec["P"])
        rec["P"], rec["C"], rec["walks"] = make_building(rec)
        saved += n0 - len(rec["P"])
    return len(todo), saved


def courtyard_pin(spec, tags):
    """A collegiate_gothic_quad pin on an area that is not a building (the quad's lawn): the open court."""
    return spec.get("type") == "collegiate_gothic_quad" and "building" not in tags and "building:part" not in tags


def enforce_budget(cd, cap, repaint, *, simplify_fixed=False, campus=False):
    """Thin a chunk until it fits the hard triangle cap. Order: half the procedural props,
    procedural trees, ground decals, facade windows -> ribbons, remaining procedural props,
    facade ribbons -> plain, mapped trees, OSM furniture. Returns the steps taken.
    campus: near building facades are the last thing cut (campus_budget)."""
    if campus:
        return campus_budget(cd, cap, repaint, simplify_fixed=simplify_fixed)
    steps = []
    over = lambda: cd.tri_count() > cap

    def halve(lst):
        return lst[::2] if len(lst) > 1 else []

    orig = {}

    def facades(target):
        changed = False
        for rec in sorted(cd.bld, key=lambda r: (r.get("detail_priority", 0), -len(r["P"]))):
            if rec["level"] > target and (simplify_fixed or not rec.get("fixed")):
                changed = True
                orig.setdefault(id(rec), rec["level"])
                rec["level"] = target
                rec["P"], rec["C"], _ = make_building(rec)
                if not over():
                    break
        if changed:
            steps.append(f"facade_{target}")
    if over() and any(p[2] > 0 for p in cd.props):
        proc = [p for p in cd.props if p[2] > 0]
        cd.props = [p for p in cd.props if p[2] == 0] + proc[::2]
        steps.append("props_half")
    while over() and cd.trees_proc:
        cd.trees_proc = halve(cd.trees_proc)
        steps.append("trees_proc")
    if over() and repaint is not None:
        cd.paint = repaint()
        steps.append("decals")
    hero = any(r.get("detail_priority", 0) >= 1 for r in cd.bld)    # S2: a dataset-replaced landmark's chunk
    for target in (2, 1, None, 0):        # 3 -> 2 drops campus street-level extras (tools/campus_facade.py)
        if not over():
            break
        if target is None:
            if any(p[2] > 0 for p in cd.props):
                cd.props = [p for p in cd.props if p[2] == 0]
                steps.append("props_proc_all")
            continue
        if target == 0 and hero:          # its windows outrank mapped props (the campus facades-last order)
            while over() and cd.props:
                cd.props = cd.props[::2] if len(cd.props) > 1 else []
                steps.append("props_hero")
            if not over():
                break
        facades(target)
    while over() and cd.trees_proc:
        cd.trees_proc = halve(cd.trees_proc)
        steps.append("trees_proc")
    while over() and cd.trees:
        cd.trees = halve(cd.trees)
        steps.append("trees")
    while over() and cd.props:
        cd.props = halve(cd.props)
        steps.append("props")
    return steps


CAMPUS_TRIM = False       # _build: the zone's `campus_trim` (non-university zones thinned in the campus_budget order)
SMALL_PAINT_M2 = 30.0     # campus_budget: ground-paint pieces smaller than this go before any facade detail
TREE_KEEP = 0.5           # campus_budget: near trees keep this share (the tallest) until the facades are spent
CAMPUS_TREE_FLOOR = 160   # zone `campus_trim`: a full chunk keeps this many tris of its tallest trees (paint pays)
CAMPUS_TREE_PAINT_KEEP = 0.6    # ... while at least this share of its ground paint triangles stays


class PinnedTree(tuple):
    """A chunk's (P, C) tree whose trunk stands inside a strict tree_keep_areas disk (`pin: trunk`; the default
    disk is the whole chunk): campus_budget never cuts it (the chunk's other trees are thinned as anywhere else)."""
    __slots__ = ()


def pin_tree(cd, x, z, tree):
    """(P, C) -> PinnedTree when the trunk (x, z) is inside one of the chunk's strict disks (cd.tree_pin_disks)."""
    disks = getattr(cd, "tree_pin_disks", None)
    if disks and any((x - dx) ** 2 + (z - dz) ** 2 <= r * r for dx, dz, r in disks):
        return PinnedTree(tree)
    return tree


def _tree_pinned(cd):
    """campus_budget: tree -> pinned? A strict chunk pins the trees inside its disks (pin_tree); one with no disk
    record (a hand-made chunk) pins every tree, the old whole-chunk rule."""
    if not getattr(cd, "tree_strict", False):
        return lambda t: False
    if getattr(cd, "tree_pin_disks", None) is None:
        return lambda t: True
    return lambda t: isinstance(t, PinnedTree)


def _paint_area(entry):
    P = entry[1]
    a = P[:, 1, [0, 2]] - P[:, 0, [0, 2]]
    b = P[:, 2, [0, 2]] - P[:, 0, [0, 2]]
    return 0.5 * float(np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum())


def _thin_smallest(items, size, excess, keep_share):
    """[(P, C)] meshes: drop the smallest until `excess` triangles are freed or only keep_share of them is left.
    -> (kept items in their original order, triangles freed)."""
    floor = int(np.ceil(len(items) * keep_share))
    gone, freed = set(), 0
    for i in sorted(range(len(items)), key=lambda i: size(items[i])):
        if freed >= excess or len(items) - len(gone) <= floor:
            break
        gone.add(i)
        freed += len(items[i][0])
    return [it for i, it in enumerate(items) if i not in gone], freed


def campus_budget(cd, cap, repaint=None, *, simplify_fixed=True):
    """Campus chunks (fit_campus_near): near building facades are the LAST thing cut. Order:
    procedural props, ground decals (repaint without them), the smallest near trees down to TREE_KEEP of
    each kind (procedural first), half the OSM props, ground-paint pieces under SMALL_PAINT_M2 (smallest
    first); only then facades 3 -> 2 (entrances kept, 862283f) -> 1 -> 0, with the greedy overshoot
    re-raised (b098233); then whatever trees and props are left, and the facades re-raised again into what those
    freed under the cap. Returns the steps taken."""
    steps, orig = [], {}
    over = lambda: cd.tri_count() > cap
    excess = lambda: cd.tri_count() - cap
    height = lambda t: float(np.ptp(t[0][..., 1])) if len(t[0]) else 0.0

    if over() and any(p[2] > 0 for p in cd.props):
        cd.props = [p for p in cd.props if p[2] == 0]
        steps.append("props_proc_all")
    if over() and repaint is not None:
        cd.paint = repaint()
        steps.append("decals")
    keep_share = getattr(cd, "tree_keep", TREE_KEEP)      # campus yaml `tree_keep_areas`: greens keep more trees
    strict = getattr(cd, "tree_strict", False)            # ... `strict: true`: no tree inside its disk is ever cut
    pinned = _tree_pinned(cd)                             # ... (pin_tree: the trunk in the disk, not the whole chunk)
    paint_share = getattr(cd, "tree_paint_share", 0.0)    # ... and up to this share of its ground paint pays instead
    paid, floor = 0, None
    for attr in ("trees_proc", "trees"):
        items = getattr(cd, attr)
        free = [t for t in items if not pinned(t)]
        if over() and len(free) > 1:      # unpinned trees: thinned as in any chunk
            kept, freed = _thin_smallest(free, height, excess(), keep_share)
            if freed:
                keep = {id(t) for t in kept}
                items = [t for t in items if pinned(t) or id(t) in keep]
                setattr(cd, attr, items)
                steps.append(f"{attr}_small")
        pins = [t for t in items if pinned(t)]
        if over() and len(pins) > 1:      # pinned trees stay: the ground paint pays what thinning them would have freed
            _, freed = _thin_smallest(pins, height, excess(), min(keep_share, TREE_KEEP))
            if freed:
                floor = _paint_floor(cd, paint_share) if floor is None else floor
                got = _paint_pays(cd, freed, floor)
                if got:
                    paid += got
                    steps.append(f"{attr}_small_paid")
    if over() and len(cd.props) > 1:
        cd.props = cd.props[::2]
        steps.append("props_half")
    if over():
        small = [i for i, e in enumerate(cd.paint) if _paint_area(e) < SMALL_PAINT_M2]
        small.sort(key=_paint_key(cd) if strict else (lambda i: _paint_area(cd.paint[i])))   # strict: roads last
        gone, freed, need = set(), 0, excess()
        for i in small:
            if freed >= need:
                break
            gone.add(i)
            freed += len(cd.paint[i][1])
        if gone:
            cd.paint = [e for i, e in enumerate(cd.paint) if i not in gone]
            steps.append("paint_small")
    for kept, target in [(False, t) for t in (2, 1, 0)] + [(True, t) for t in (2, 1, 0)]:
        if not over():
            break
        changed = False
        for rec in sorted(cd.bld, key=lambda r: (r.get("detail_priority", 0), -len(r["P"]))):
            if bool(rec.get("keep_facade")) != kept:     # keep_facade buildings only once the rest are spent
                continue
            if rec["level"] > target and (simplify_fixed or not rec.get("fixed")):
                changed = True
                orig.setdefault(id(rec), rec["level"])
                if target == 2:
                    rec["keep_entrances"] = True      # 3 -> 2 drops reveals and trim, not doors and porticos
                if target == 0:
                    rec["bay0"] = True    # 1 -> 0 keeps the bay tile on the long walls: same quads as plain
                rec["level"] = target
                rec["P"], rec["C"], _ = make_building(rec)
                if not over():
                    break
        if changed:
            steps.append(f"facade_{target}" + ("_kept" if kept else ""))
    if orig and not over():
        reraise(cd, cap, orig, steps)
    # zone `campus_trim` (Stanford): the last OSM props (benches, racks, bins) go before the last trees, and then only
    # the smallest trees, until the chunk fits. Trees went first and were halved past the cap, so 44 core chunks
    # (round Hoover, Green, Tresidder, the Law School) kept their benches and no near tree of their ~100 dataset trees
    while CAMPUS_TRIM and over() and cd.props:
        cd.props = cd.props[::2] if len(cd.props) > 1 else []
        steps.append("props_before_trees")
    for attr in ("trees_proc", "trees"):    # unpinned trees (all of a plain chunk's) halved away
        free = [t for t in getattr(cd, attr) if not pinned(t)]
        if CAMPUS_TRIM and over() and free:
            kept, _ = _thin_smallest(free, height, excess(), 0.0)
            keep = {id(t) for t in kept}
            have = sum(len(t[0]) for t in kept)
            # a chunk whose buildings, terrain and paint fill the cap still keeps its tallest trees, up to
            # CAMPUS_TREE_FLOOR triangles: ground paint pays for them (lawn paint over the lawn-tinted terrain
            # first, roads last; at least CAMPUS_TREE_PAINT_KEEP of the paint stays)
            back, n = [], have
            for t in sorted((t for t in free if id(t) not in keep), key=height, reverse=True):
                if n + len(t[0]) <= CAMPUS_TREE_FLOOR:
                    back.append(t)
                    n += len(t[0])
            setattr(cd, attr, [t for t in getattr(cd, attr) if pinned(t) or id(t) in keep])
            steps.append(attr + "_fit")
            if back:        # the paint also pays what the chunk is still over without any tree
                over_by = max(0, excess())
                got = _paint_pays(cd, sum(len(t[0]) for t in back) + over_by,
                                  _paint_floor(cd, 1.0 - CAMPUS_TREE_PAINT_KEEP)) - over_by
                while back and sum(len(t[0]) for t in back) > got:
                    back.pop()
                if back:
                    getattr(cd, attr).extend(back)
                    steps.append(attr + "_floor_paid")
        while over() and any(not pinned(t) for t in getattr(cd, attr)):
            free = [t for t in getattr(cd, attr) if not pinned(t)]
            gone = {id(t) for t in (free[1::2] if len(free) > 1 else free)}
            setattr(cd, attr, [t for t in getattr(cd, attr) if id(t) not in gone])
            steps.append(attr)
    if strict and over():       # pinned trees stay: paint pays up to what halving them away would have freed
        floor = _paint_floor(cd, paint_share) if floor is None else floor
        if _paint_pays(cd, min(excess(), sum(len(t[0]) for t in cd.trees_proc + cd.trees if pinned(t)) - paid), floor):
            steps.append("trees_paid")
        if over():
            steps.append("trees_kept")      # over the cap by trees the paint did not pay for (GE checked by sweep)
    while over() and cd.props:
        cd.props = cd.props[::2] if len(cd.props) > 1 else []
        steps.append("props")
    if orig and not over() and steps[-1] != "facade_reraise":
        # the facade cut ran the chunk to level 0 and it was still over, so the trees went too: what their halving
        # freed beyond the cap goes back to the facades (Princeton's Buyers Hall: level 0 -> 1, its bays, 60 tris)
        reraise(cd, cap, orig, steps)
    return steps


def _paint_floor(cd, share):
    """tree_keep_areas `strict`: ground paint triangles that must stay (all but `paint_share` of them)."""
    return (1.0 - min(1.0, max(0.0, share))) * sum(len(e[1]) for e in cd.paint if e[0] == F.SUB_GROUND)


def _mean_rgb(C, mat=0):
    """Packed abgr colours -> mean rgb 0..1 (times the material's mean texel when textured)."""
    c = np.asarray(C, np.uint32).reshape(-1)
    rgb = np.array([((c >> s_) & 255).mean() for s_ in (0, 8, 16)]) / 255.0 if len(c) else np.zeros(3)
    return rgb * materials()[mat]["mean_rgb"] if mat else rgb


def _paint_key(cd):
    """tree_keep_areas `strict`: cd.paint index -> sort key. Lawn paint (over the lawn terrain: hardly seen to go)
    first, then paving and paths, the roads and lots (asphalt, or a dark neutral grey) last; smallest first."""
    def key(i):
        e = cd.paint[i]
        mid = e[3] // PAINT_TEX_LOD
        mat = materials()[mid]["name"] if mid else None
        rank = 1
        if mat == "grass":
            rank = 0
        elif mat == "asphalt":
            rank = 2
        elif mat is None and e[2] is not None and len(e[2]):
            r, g, b = _mean_rgb(e[2])
            if g > r + 0.03 and g > b + 0.03:
                rank = 0
            elif max(r, g, b) - min(r, g, b) < 0.08 and (r + g + b) / 3 < 0.45:
                rank = 2
        return (rank, _paint_area(e))
    return key


def _paint_pays(cd, need, floor=0.0):
    """tree_keep_areas `strict`: drop ground paint (water stays; by _paint_key) until `need` triangles are freed or
    only `floor` ground triangles are left. -> triangles freed."""
    order = sorted((i for i, e in enumerate(cd.paint) if e[0] == F.SUB_GROUND), key=_paint_key(cd))
    gone, freed = set(), 0
    left = sum(len(cd.paint[i][1]) for i in order)
    for i in order:
        if freed >= need or left - len(cd.paint[i][1]) < floor:
            break
        left -= len(cd.paint[i][1])
        gone.add(i)
        freed += len(cd.paint[i][1])
    if gone:
        cd.paint = [e for i, e in enumerate(cd.paint) if i not in gone]
    return freed


# "T": a dataset record's textured triangles (stanford_ocm.make: shell bay walls, roof tiles) belong to its level as
# much as P does; left out, a raise that did not fit kept level-1 walls with the level-2 attempt's (empty) T, so the
# Alumni Center's shell walls vanished under its dataset storey (r18)
_RERAISE_KEYS = ("level", "P", "C", "T", "eaves", "night", "textured", "textured_mask")


def reraise(cd, cap, orig, steps, max_misses=4):
    """The greedy facade cut overshoots: buildings stepped down early stay down after a later, bigger one
    brought the chunk under the cap. Raise them back a level at a time (highest detail_priority first, then
    the smallest) while the chunk still fits; stop after max_misses buildings in a row that do not."""
    raised, misses = False, 0
    for rec in sorted((r for r in cd.bld if id(r) in orig and r["level"] < orig[id(r)]),
                      key=lambda r: (not r.get("keep_facade"), -r.get("detail_priority", 0), len(r["P"]))):
        fitted = False
        while rec["level"] < orig[id(rec)]:
            keep = {k: rec[k] for k in _RERAISE_KEYS if k in rec}
            rec["level"] += 1
            rec["P"], rec["C"], _ = make_building(rec)
            if cd.tri_count() > cap:
                for k in _RERAISE_KEYS:     # back as it was: keys the attempt added go too
                    if k in keep:
                        rec[k] = keep[k]
                    else:
                        rec.pop(k, None)
                break
            fitted = raised = True
        misses = 0 if fitted else misses + 1
        if misses >= max_misses:
            break
    if raised:
        steps.append("facade_reraise")


def fit_campus_near(cd, cap, repaint=None):
    # Rebuild only the detail layers. Opening plans and collision rings stay with each record.
    steps = enforce_budget(cd, cap, repaint, simplify_fixed=True, campus=True)
    for rec in sorted(cd.bld, key=lambda r: (bool(r.get("keep_facade")), bool(r.get("landmark")), -len(r["P"]))):
        if cd.tri_count() <= cap:
            return steps, []
        if rec["level"] == -2:
            continue
        rec["level"] = -2
        rec["P"], rec["C"], _ = make_building(rec)
    while cd.tri_count() > cap and cd.paint:
        cd.paint.pop()
    dropped = []
    if cd.tri_count() > cap:
        cd.bld.sort(key=lambda r: (bool(r.get("fixed")), bool(r.get("landmark")), sum(p.area for p in r["parts"])),
                    reverse=True)
        while cd.bld and cd.tri_count() > cap and not cd.bld[-1].get("fixed"):
            dropped.append(cd.bld.pop())
    if cd.tri_count() > cap:
        raise ValueError(f"Campus terrain and pinned landmarks exceed the {cap}-triangle near budget")
    return steps + ["campus_trim"], dropped


def campus_near_bytes(cd):
    """Upper estimate of a fitted chunk's near bytes: 60 per triangle, 48 for the ones known to be untextured
    (trees, props, the plain part of buildings)."""
    plain = sum(len(P) for P, _ in cd.trees + cd.trees_proc) + sum(len(P) for P, _, _ in cd.props)
    for r in cd.bld:
        mask = r.get("textured_mask")
        plain += len(r["P"]) - (int(np.count_nonzero(mask)) if mask is not None and len(mask) == len(r["P"]) else 0)
    return 60 * cd.tri_count() - 12 * plain


def _fit_snapshot(cd):
    return (list(cd.props), list(cd.trees_proc), list(cd.trees), list(cd.paint), list(cd.bld),
            [(r, r["level"], r["P"], r["C"], r.get("textured"), r.get("textured_mask"), r.get("night"), r.get("T"))
             for r in cd.bld])


def _fit_restore(cd, snap):
    cd.props, cd.trees_proc, cd.trees, cd.paint, cd.bld = (list(v) for v in snap[:5])
    for r, level, P, C, tex, mask, night, T in snap[5]:
        r.update(level=level, P=P, C=C)
        for key, value in (("textured", tex), ("textured_mask", mask), ("night", night), ("T", T)):
            if value is None:
                r.pop(key, None)
            else:
                r[key] = value


def wood_points(g, spacing, rr, clear=None, clear_m=3.0):
    """Tree spots for a wood polygon g: a `spacing` grid jittered by up to a third of it (5 m at most, the 15 m
    default's jitter), inside g. A dense wood (osm_edits `wood_spacing_m`, 6..30 m) passes `clear`, the walk lines,
    and keeps its trunks clear_m off them. rr: the area's rng (its jitter draws come first). -> (x array, z array)"""
    if not 6.0 <= spacing <= 30.0:
        raise ValueError(f"wood spacing {spacing} m outside 6..30")
    minx, minz, maxx, maxz = g.bounds
    gx, gz = np.meshgrid(np.arange(minx, maxx, spacing), np.arange(minz, maxz, spacing))
    j = min(5.0, spacing / 3.0)
    gx = gx.ravel() + rr.uniform(-j, j, gx.size); gz = gz.ravel() + rr.uniform(-j, j, gz.size)
    ins = shapely.contains_xy(g, gx, gz)
    gx, gz = gx[ins], gz[ins]
    if clear is not None and not clear.is_empty and gx.size:
        keep = shapely.distance(clear, shapely.points(np.column_stack([gx, gz]))) >= clear_m
        gx, gz = gx[keep], gz[keep]
    return gx, gz


def night_bytes(ck, cd, cap, extra_windows=None, extra_lights=None):
    """Bytes the encoder adds for a chunk's night overlays: the always-kept emissive pools and floodlights, plus the
    lamp heads and window panes it packs into the spare near triangles up to `cap` (48 bytes per plain triangle)."""
    always = sum(len(P) for P, _ in cd.night_extra) + len((extra_lights or {}).get(ck, ((),))[0])
    optional = sum(len(cd.prop_lights[id(P)][0]) for P, _, _ in cd.props if id(P) in cd.prop_lights)
    optional += sum(len(r["night"][0]) for r in cd.bld if "night" in r)
    optional += len((extra_windows or {}).get(ck, ((),))[0])
    return 48 * (always + min(optional, max(0, cap - cd.tri_count())))


def fit_campus_chunks(chunks, hot_chunks, cap, pak_limit, far_sizes, extra_windows=None, extra_lights=None,
                      repaint=None, chunk_cap=None):
    """Fit every campus chunk to its share of the pack allowance. The first pass allocates at a conservative 60
    bytes per near triangle and trims by rebuilding whole buildings, so it lands well under the allowance; a second
    pass hands the measured slack to the chunks that were trimmed and refits them from their untrimmed state.
    repaint: chunk -> its near paint without decals (campus_budget drops decals before any facade detail).
    chunk_cap: {chunk: cap} from the campus yaml's near_cap_areas (hot-spot disks a full-zone GE sweep found): the
    chunk's cap never goes above it, slack hand-back included.
    -> ({chunk: (actions, dropped)}, {chunk: near cap})"""
    memo = {}
    chunk_cap = chunk_cap or {}

    def plain(ck):
        if repaint is None:
            return None
        def again():
            if ck not in memo:
                memo[ck] = repaint(ck)
            return list(memo[ck])
        return again

    caps = campus_near_caps(chunks, hot_chunks, cap, pak_limit, far_sizes)
    zone_caps = dict(caps)
    for ck, c_ in chunk_cap.items():
        if ck in caps:
            caps[ck] = min(caps[ck], c_)
    snaps = {ck: _fit_snapshot(cd) for ck, cd in chunks.items()} if pak_limit is not None or chunk_cap else {}
    demand = {ck: cd.tri_count() for ck, cd in chunks.items()}

    def fit_one(ck, cd):
        if caps[ck] >= zone_caps[ck]:
            return fit_campus_near(cd, caps[ck], plain(ck))
        # a near_cap_areas disk only trims detail: where its cap would drop whole buildings (or cannot hold the
        # terrain and pinned landmarks), the chunk takes the lowest cap (50-triangle steps) that keeps them

        def holds(c_):
            try:
                res_ = fit_campus_near(cd, c_, plain(ck))
            except ValueError:
                return False, None
            return not res_[1], res_
        ok, res = holds(caps[ck])
        if ok:
            return res
        _fit_restore(cd, snaps[ck])
        lo, hi = caps[ck], zone_caps[ck]
        while hi - lo > 50:
            mid = (lo + hi) // 2
            ok, _ = holds(mid)
            _fit_restore(cd, snaps[ck])
            lo, hi = (lo, mid) if ok else (mid, hi)
        caps[ck] = hi
        return fit_campus_near(cd, hi, plain(ck))
    result = {ck: fit_one(ck, cd) for ck, cd in chunks.items()}
    if pak_limit is None:
        return result, caps
    budget = campus_near_caps.available_bytes
    margin = int(0.015 * pak_limit)
    for _ in range(3):
        # the slack must leave room for what the encoder adds later (night overlays fill the spare cap)
        used = sum(campus_near_bytes(cd) + night_bytes(ck, cd, caps[ck], extra_windows, extra_lights)
                   for ck, cd in chunks.items())
        slack = budget - used - margin
        trimmed = {ck: demand[ck] - chunks[ck].tri_count() for ck in chunks
                   if demand[ck] > chunks[ck].tri_count() and caps[ck] < min(cap, chunk_cap.get(ck, cap))}
        if slack < 0.01 * pak_limit or not trimmed:
            break
        per_tri = used / max(1, sum(cd.tri_count() for cd in chunks.values()))
        k = min(1.0, slack / per_tri / max(1, sum(trimmed.values())))
        for ck, short in trimmed.items():
            cd = chunks[ck]
            _fit_restore(cd, snaps[ck])
            caps[ck] = min(cap, chunk_cap.get(ck, cap), caps[ck] + max(1, int(short * k)))
            result[ck] = fit_campus_near(cd, caps[ck], plain(ck))
    return result, caps


CAMPUS_CHUNK_M = 128.0


def campus_near_caps(chunks, hot_chunks, limit, byte_limit, far_counts):
    if byte_limit is None:
        return dict.fromkeys(chunks, limit)
    # Each textured triangle is at most 60 bytes. Include the far view, collision records,
    # submesh headers, index and alignment before allocating the remaining near triangles.
    reserved = 32
    for ck, cd in chunks.items():
        fixed = sum(4 + 8 * len(ring) for ring, _ in cd.colliders)
        prop_bytes = sum(4 + 8 * len(ring) for ring, *_ in cd.prop_cols)
        roof_bytes = sum(len(r) for records in cd.roof_records.values() for r in records)
        if roof_bytes or cd.roof_eaves:
            # Pack index, alignment, companion header and footprint overrides.
            roof_bytes += 20 + 15 + 12 + 4 * len(cd.roof_eaves)
        reserved += 640 + 48 * far_counts[ck] + fixed + prop_bytes + roof_bytes
    available = (byte_limit - reserved) // 60
    campus_near_caps.available_bytes = byte_limit - reserved
    if available <= 0:
        raise ValueError("Campus chunk allowance cannot hold the reserved far view and colliders")

    # Water-fill by actual demand. Give detail areas a greater share of the byte budget.
    demand = {ck: min(limit, max(128, cd.tri_count())) for ck, cd in chunks.items()}
    # Outlying chunks (beyond 600 m of the campus core, usually town or fields) get a smaller share.
    def weight(ck):
        if ck in hot_chunks:
            return 1.35
        d = math.hypot((ck[0] + 0.5) * CAMPUS_CHUNK_M, (ck[1] + 0.5) * CAMPUS_CHUNK_M)
        return 1.0 if d < 600 else 0.75
    w = {ck: weight(ck) for ck in chunks}
    lo, hi = 0, limit
    while lo < hi:
        mid = (lo + hi + 1) // 2
        total = sum(min(want, mid * w[ck]) for ck, want in demand.items())
        if total <= available:
            lo = mid
        else:
            hi = mid - 1
    return {ck: min(limit, int(lo * w[ck])) for ck in chunks}


def university_spawn(Z, ways, building_union, water):
    """Snap to the closest outdoor path, with a public local street as a fallback."""
    paths = {"footway", "pedestrian", "path", "steps", "cycleway", "track", "bridleway"}
    streets = {"residential", "living_street", "unclassified", "service", "tertiary", "secondary", "primary"}
    origin = Point(0, 0)
    boundary = origin.buffer(Z.cfg["radius_m"]) if "radius_m" in Z.cfg else box(*Z.bbox_xz)
    area = boundary.difference(building_union.buffer(1.5)).difference(water)
    best = {}
    for way in ways:
        tags = way["tags"]
        highway = tags.get("highway")
        if (highway not in paths | streets or tags.get("area") == "yes" or tags.get("indoor") == "yes"
                or tags.get("tunnel") not in (None, "no") or tags.get("layer", "0").startswith("-")
                or tags.get("foot", tags.get("access")) in ("no", "private")):
            continue
        line = LineString([(lon, lat) for lat, lon in way["coords"]])
        walkable = Z.to_xz(line).intersection(area)
        if walkable.is_empty:
            continue
        point = nearest_points(origin, walkable)[1]
        key = highway in paths
        dist = point.distance(origin)
        if key not in best or dist < best[key][0]:
            best[key] = dist, point
    if best:
        return best[True if True in best else False][1]
    if area.is_empty:
        raise ValueError(f"{Z.id} has no walkable arrival point")
    log("NOTE: no mapped walkable path or local street; using the closest open ground")
    return nearest_points(origin, area)[1]


def box_mean(grid, k):
    """Mean of each node's k x k neighbourhood (edge-clamped), for sampling every k-th node: point-sampling the
    landcover at the 32 m far grid aliased lawn/dirt boundaries into hard diagonal colour edges (visual-glitches,
    user report 2026-12-07)."""
    if k <= 1:
        return grid
    r = k // 2
    g = np.pad(grid, ((r, r), (r, r), (0, 0)), mode="edge")
    c = np.cumsum(np.cumsum(g, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0), (0, 0)))
    n = 2 * r + 1
    out = c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]
    return out / (n * n)


def skirts(TF, cx, cz, node_abgr, depth=2.0):
    """Vertical skirts hanging from the four edges of a coarse far-terrain chunk, so the seam to a
    finer (near) neighbour never shows a crack. -> (P, C)."""
    k = int(TF.cs // TF.mc)
    i0 = int(round((cx * TF.cs - TF.x0) / TF.mc)); j0 = int(round((cz * TF.cs - TF.z0) / TF.mc))
    P, C = [], []
    edges = [[(j0, i0 + t) for t in range(k + 1)], [(j0 + k, i0 + t) for t in range(k + 1)],
             [(j0 + t, i0) for t in range(k + 1)], [(j0 + t, i0 + k) for t in range(k + 1)]]
    for e in edges:
        for (ja, ia), (jb, ib) in zip(e[:-1], e[1:]):
            a = (TF.x0 + ia * TF.mc, TF.mh[ja, ia] - FAR_DROP, TF.z0 + ja * TF.mc)
            b = (TF.x0 + ib * TF.mc, TF.mh[jb, ib] - FAR_DROP, TF.z0 + jb * TF.mc)
            a2, b2 = (a[0], a[1] - depth, a[2]), (b[0], b[1] - depth, b[2])
            ca, cb_ = node_abgr[ja, ia], node_abgr[jb, ib]
            P += [[a, b, b2], [a, b2, a2]]
            C += [[ca, cb_, cb_], [ca, cb_, ca]]
    return np.asarray(P, float), np.asarray(C, np.uint32)


def building_ok(f, removed_ids, bbox_poly):
    """The OSM building filter used by the building pass (and the suburb planner)."""
    tg = f["tags"]
    if "building" not in tg or f["id"] in removed_ids:
        return False
    if tg.get("building") in ("no", "construction") or tg.get("location") == "underground" \
            or tg.get("layer", "0").startswith("-"):
        return False
    return f["xz"].intersects(bbox_poly)


def _pc(verts):
    """PNCK vertex list [(abgr, x, y, z), ...] -> (P (n,3,3), C (n,3))."""
    if not verts:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    a = np.asarray(verts, dtype=np.float64)
    return a[:, 1:].reshape(-1, 3, 3), a[:, 0].astype(np.uint32).reshape(-1, 3)


def _as_pc(obj):
    """Accept a Mesh, a (P, C) pair or a PNCK vertex list."""
    if obj is None:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
    if isinstance(obj, Mesh):
        return obj.bake()
    if isinstance(obj, tuple) and len(obj) == 2 and hasattr(obj[0], "shape"):
        return obj
    return _pc(list(obj))


SUBURB_KIND = {("midwest", "broadleaf"): "midwest_oak", ("midwest", "oak"): "midwest_oak", ("midwest", "conifer"): "spruce",
               ("florida", "broadleaf"): "live_oak", ("florida", "oak"): "live_oak", ("florida", "conifer"): "slash_pine"}


MAT_REMAP = {}               # zone `material_remap` {from id: to id}: swap tiles zone-wide (Stanford: the OCM tiles)
HERO_TEX = ()                # zone `hero_materials`: hand-model landmarks that get their own tiles (stanford_ocm_materials.HERO)
UV_MAX_REPEATS = 120         # below pnfmt's 127-repeat int16 UV range, with margin for the per-triangle shift
UV_WIDE = {}                 # material id -> triangles left plain because they span more than UV_MAX_REPEATS


def split_tex(mesh):
    """Bake a mesh with texture materials -> (P, C) of its plain triangles and (P, C, UV, M) of its
    textured ones (None when it has none). Textured triangles become PNCK v2 near submeshes."""
    if MAT_REMAP:
        M0, _ = mesh.mats()
        if len(M0):
            M0[:] = np.vectorize(lambda v: MAT_REMAP.get(int(v), int(v)), otypes=[M0.dtype])(M0)
    P, C, UV, M = mesh.bake_tex()
    t = M > 0
    if not t.any():
        return P, C, None
    span = UV.max(axis=1) - UV.min(axis=1)                 # PNCK v2 int16 UVs: at most 127 repeats per triangle
    wide = t & (span.max(axis=-1) > UV_MAX_REPEATS)
    if wide.any():                                         # a huge triangle (e.g. a decimated dataset roof) stays plain
        C = C.copy()
        C[wide] = mesh.bake()[1][wide]
        t &= ~wide
        for mid, n in zip(*np.unique(M[wide], return_counts=True)):
            UV_WIDE[int(mid)] = UV_WIDE.get(int(mid), 0) + int(n)
    return P[~t], C[~t], (P[t], C[t], UV[t], M[t]) if t.any() else None


def landmark_decoration(deco):
    """A landmark detail mesh -> its record keys: `decoration` (P, C) baked plain (the far stand-in's crown, and
    the near mesh of an untextured model, byte for byte as before), plus `deco_split` (plain P, C and the PNCK v2
    textured (P, C, UV, M)) when the model drew faces inside `with m.material(...)`: make_building then puts the
    textured ones in rec["T"], encoded as textured near submeshes like a dataset building's."""
    out = {"decoration": deco.bake()}
    M, _ = deco.mats()
    if len(M) and (M > 0).any():
        split = split_tex(deco)
        if split[2] is not None:
            out["deco_split"] = split
    return out


# ground paint classes drawn with a texture material when near (PNCK v2); the paint colour still
# tints it (vertex colour = light * colour / material mean). Keys missing here stay plain.
PAINT_MAT = {"road": "asphalt", "road_minor": "asphalt", "parking": "asphalt", "driveway": "concrete",
             "sidewalk": "concrete", "footway": "concrete", "pavers": "pavers", "plaza": "pavers",
             "pool_deck": "concrete", "lawn_paint": "grass", "mulch": "mulch", "apron": "concrete",
             "golf_fairway": "grass", "golf_rough": "grass", "golf_tee": "grass", "golf_green": "grass"}
TEXTURED = True
TEX_AREA = None              # (x, z, r): textures only within r of the home (zone `texture_radius_m`; pak size)


def tex_here(x, z):
    """True when near detail at (x, z) gets texture materials."""
    if not TEXTURED:
        return False
    return TEX_AREA is None or math.hypot(x - TEX_AREA[0], z - TEX_AREA[1]) <= TEX_AREA[2]


def campus_tex(mesh, wall, roof, window=None, walls=(), hero=None):
    """Campus materials by colour (Stanford Quad style): sandstone ashlar walls (and their shade /
    plinth variants), red clay tile roofs, casement windows. wall may be a FacadeStyle.
    hero ("quad" | "memchu" | "hoover"): when the zone lists it in `hero_materials`, the landmark's own
    wall / roof / plinth tiles (stanford_ocm_materials.HERO, cut from the Stanford Open Campus Map)."""
    if not TEXTURED:
        return mesh
    from models import texmap
    from stanford_ocm_materials import hero_tiles
    wall_m, roof_m, plinth_m = hero_tiles(hero, HERO_TEX)
    plinth = None
    if hasattr(wall, "wall"):
        window = wall.window if window is None else window
        plinth = wall.plinth
        walls = tuple(walls) + (() if plinth_m else (plinth,))
        wall = wall.wall
    sh = tuple(np.round(np.arange(0.70, 1.13, 0.01), 2))
    table = [(window, "window_casement")]
    if plinth_m and plinth is not None:
        table.append((plinth, plinth_m, (1.0,)))          # exact: plinth = wall * 0.74 sits inside the wall shades
    texmap.assign(mesh, table + [([wall, *walls], wall_m, sh), (roof, roof_m, sh)])
    return mesh


PAINT_TEX_LOD = 256          # cd.paint lod field: lod | material_id * 256 for textured paint


def hero_night(h, res, ox, oz, yaw, ty, T, Z, chunks):
    """Porch and coach lights of a hero house, and its pool lit turquoise (an emissive water overlay plus
    a soft pool of light on the deck). Positions come from models/hero_house.py in house-local metres."""
    th = math.radians(yaw)
    c, s = math.cos(th), math.sin(th)
    to = lambda x, z: (ox + x * c - z * s, oz + x * s + z * c)       # Mesh.transformed(yaw_deg=yaw)
    for kind, x, y, z, floor in res.get("lights", []):
        wx, wz = to(x, z)
        g = ty + floor if kind == "porch" else float(T.y_at(wx, wz)) + PAINT_LIFT
        NIGHT_POINTS.append(zone_lights.light_point(kind, wx, ty + y, wz, g))
    pool = ((h.get("hero") or {}).get("yard") or {}).get("pool")
    if pool:
        x0, x1, z0, z1 = (float(v) for v in pool)
        corners = [to(x0, z0), to(x1, z0), to(x1, z1), to(x0, z1)]
        cx, cz = to((x0 + x1) / 2, (z0 + z1) / 2)
        y = float(T.y_at(cx, cz)) + PAINT_LIFT + 0.06
        m = Mesh()
        rim, core = zone_common.hexrgb("#2AA6BE"), zone_common.hexrgb("#8AF0F4")
        for i in range(4):
            (ax, az), (bx, bz) = corners[i], corners[(i + 1) % 4]
            m.tri((cx, y, cz), (bx, y, bz), (ax, y, az), (core, rim, rim), out=(0, 1, 0))
        ck = Z.chunk_of(cx, cz)
        if ck in chunks:
            chunks[ck].night_extra.append(zone_lights.unlit(m))
        NIGHT_POINTS.append(zone_lights.light_point("pool", cx, y + 0.4, cz, y,
                                                    0.5 * math.hypot(x1 - x0, z1 - z0) + 1.5))


def suburb_buildings(sub, S, T, Z, chunks, bfps, landmark_mesh, landmark_cols, churches, polys, report,
                     measured_ids=()):
    """House models for every planned house (OSM footprints + procedural), plus the suburb props:
    mailboxes, cars, streetlights, stop signs, lanai cages, pond fountains, corn edges, steeples."""
    from models import house as H, suburb_props as SP, suburb_extra as SX, props as PR
    n = 0
    for h in sub.houses:
        if h.get("osm_id") in measured_ids:
            continue
        if h.get("hero") is not None:
            # hero house (zone_hero / models/hero_house.py): built once by the planner, placed here
            res = h["hero_res"]
            ox, oz, hyaw = h["hero_origin"]
            fp = h["hero_fp"]
            ty = T.min_under(fp)
            placement = dict(yaw_deg=hyaw, tx=ox, ty=ty, tz=oz)
            hero_night(h, res, ox, oz, hyaw, ty, T, Z, chunks)
        elif h["poly"] is None:
            fp = zone_suburb._rect(h["cx"], h["cz"], h["w"], h["d"], h["yaw"])
            res = H.house(h["w"], h["d"], h["storeys"], h["roof"], wall=h["wall"], roof_col=h["roof_col"], trim=H.TRIM_WHITE,
                          window=H.WINDOW, door=h["door"], garage=h["garage"], style=S.house_style, seed=int(h["key"]) % 2 ** 31,
                          brick=h.get("brick"), porch=h.get("porch"), tile=h.get("tile", False), spec=h.get("spec"),
                          near_max=H.HOME_NEAR_MAX if h["home"] else H.budget(h["src"], S.house_style, h["storeys"],
                                                                              h.get("spec") is not None))
            ty = T.min_under(fp)
            placement = dict(yaw_deg=h["yaw"], tx=h["cx"], ty=ty, tz=h["cz"])
            h["garage_x"] = res.get("garage_door_x")
        else:
            fp = h.get("fp") or h["poly"].simplify(0.6, preserve_topology=True)
            c = fp.centroid
            loc = shapely.affinity.translate(fp, -c.x, -c.y)
            ty = T.min_under(fp)
            th = math.radians(h["yaw"])
            res = H.footprint_house(loc, h["storeys"] or 1, h["roof"], wall=h["wall"], roof_col=h["roof_col"], trim=H.TRIM_WHITE,
                                    window=H.WINDOW, door=h["door"], front=(math.sin(th), -math.cos(th)), brick=h.get("brick"),
                                    porch=bool(h.get("porch")), style=S.house_style, seed=int(h["key"]) % 2 ** 31,
                                    tile=h.get("tile", False),
                                    layout=h.get("layout"), spec=h.get("spec"),
                                    near_max=H.HOME_NEAR_MAX if h["home"] else H.budget("osm_poly", S.house_style, h["storeys"] or 1,
                                                                                        h.get("spec") is not None))
            placement = dict(tx=c.x, ty=ty, tz=c.y)
        near = res["near"].transformed(**placement)
        far = res["far"].transformed(**placement)
        if tex_here(fp.centroid.x, fp.centroid.y):
            P, C, TX = split_tex(near)
        else:
            (P, C), TX = near.bake(), None
        FP, FC = far.bake()
        ck = Z.chunk_of(fp.centroid.x, fp.centroid.y)
        if ck not in chunks:
            continue
        rec = {"parts": [fp], "base_y": ty, "top_y": ty + res["ridge"], "walks": [ty + res["walk_top"]], "level": 0,
               "fixed": True, "P": P, "C": C, "T": TX, "far": (FP, FC), "id": h["key"], "home": h["home"]}
        if near.window_quads:
            rec["night"] = zone_lights.house_windows(near)
        chunks[ck].bld.append(rec)
        wall_sections = []
        if h.get("hero") is not None:      # one collider per block, each at its own roof height
            import zone_hero
            for (bp, wt), eave in zip(res["blocks"], res["block_eaves"]):
                refs = []
                colliders_for(chunks, Z, zone_hero._poly_world(h, bp), ty + wt, owner=ck, track=refs)
                wall_sections.append((refs, ty + eave))
        else:
            refs = []
            colliders_for(chunks, Z, fp, ty + res["walk_top"], owner=ck, track=refs)
            wall_sections.append((refs, ty + res.get("wall_eave", res["eave"])))
        roof = res["roof_mesh"].transformed(**placement).arrays()[0]
        add_roof_colliders(chunks, Z, roof, wall_sections, rec)
        bfps.append(fp)
        n += 1

    def put(x, z, pc, prio=1):
        ck = Z.chunk_of(x, z)
        if ck in chunks and len(pc[0]):
            chunks[ck].props.append((pc[0], pc[1], prio))
            return True
        return False
    import zone_hero
    rng = np.random.default_rng(777)
    cnt = collections.Counter()
    for kind, x, z, yaw, var, prio, scale in sub.props:
        y = float(T.y_at(x, z))
        r = np.random.default_rng(int(abs(x * 131 + z * 7919)) % 2 ** 32)
        if kind == "mailbox":
            pc = _pc(SP.mailbox(x, y, z, yaw, r, far=True,          # 7-tri version: thousands of these
                                style=scale if scale in SP.MAILBOX_STYLES else "classic"))
        elif kind == "stop_sign":
            pc = _pc(SP.stop_sign(x, y, z, yaw, r))
        elif kind == "street_sign":
            pc = _pc(SP.street_name_sign(x, y, z, yaw, r, on_stop_post=bool(var)))
        elif kind == "hydrant":
            pc = _pc(SP.fire_hydrant(x, y, z, yaw, r))
        elif kind == "car":
            # driveway cars (prio 1 from the plan) get the full model, parking-lot rows the 12-tri one
            pc = _pc(SP.parked_car(x, y, z, yaw, r, variant=("sedan", "suv", "pickup", "sedan", "suv")[var % 5],
                                   far=scale == "lot"))
        elif kind == "basketball_hoop":
            pc = _pc(SP.basketball_hoop(x, y, z, yaw, r))
            if Z.chunk_of(x, z) in chunks:          # zone.json "hoops": the app's hoops minigame
                report.setdefault("hoops", []).append([round(x, 2), round(y + PAINT_LIFT, 2), round(z, 2), round(yaw, 1)])
        elif kind == "trash_bin":
            pc = _pc(SP.curbside_bins(x, y, z, yaw, r, far=True))
        elif kind == "streetlight":
            pc = SX.instance("streetlight", x, y, z, yaw, variant=var)
        elif kind in ("bush", "artwork"):
            pc = PR.instance(kind, x, y - (0.1 if kind == "bush" else 0), z, yaw, scale=scale or (1, 1, 1), variant=var)
        elif kind in zone_hero.HERO_KINDS:
            pc = _pc(zone_hero.prop_pc(kind, x, y, z, yaw, scale))
        else:
            continue
        if put(x, z, pc, prio):
            box_ = prop_colliders.prop_box(kind, x, z, yaw, var, scale)
            if box_ is not None:
                ring, height = box_
                prop_colliders.add(chunks, Z, pc[0], Z.chunk_of(x, z), ring, y + height, kind, report)
            if kind == "streetlight":
                # Cobra head is the last pair. Post-top lens is the three faces before the cap.
                lens = pc[0][-2:] if var % 2 == 0 else pc[0][-4:-1]
                chunks[Z.chunk_of(x, z)].prop_lights[id(pc[0])] = zone_lights.lamp_overlay(lens)
            cnt[kind] += 1
    for cx, cz, w, d, yaw in sub.lanais:
        y = float(T.y_at(cx, cz))
        pc = SX.lanai(w, d, bronze=int(abs(cx * 7.0 + cz * 13.0)) % 3 == 0).transformed(yaw_deg=yaw, tx=cx, ty=y, tz=cz).bake()
        if put(cx, cz, pc):
            ring = prop_colliders.rect(cx, cz, w, d, yaw)
            prop_colliders.add(chunks, Z, pc[0], Z.chunk_of(cx, cz), ring, y + prop_colliders.LANAI_H, "lanai", report)
            cnt["lanai"] += 1
    from models import entry_props as EP
    for x, z, r_ in sub.fountains:
        if put(x, z, EP.pond_fountain(r_).transformed(tx=x, ty=float(T.y_at(x, z)) + 0.1, tz=z).bake()):
            cnt["pond_fountain"] += 1
    for x, z, yaw, wd in getattr(sub, "gates", []):          # gated-community gates and entry monuments
        if put(x, z, EP.gate(wd).transformed(yaw_deg=yaw, tx=x, ty=float(T.y_at(x, z)), tz=z).bake()):
            cnt["gate"] += 1
    for x, z, yaw in getattr(sub, "entries", []):
        if put(x, z, EP.entry_sign().transformed(yaw_deg=yaw, tx=x, ty=float(T.y_at(x, z)), tz=z).bake()):
            cnt["entry_sign"] += 1
    corn_lo, corn_hi = np.array([0.30, 0.45, 0.17]), np.array([0.50, 0.62, 0.26])
    for ring in sub.corn:
        L = ring.length
        pts = [ring.interpolate(s_) for s_ in np.arange(0, L, 9.0)] + [ring.interpolate(L)]
        for a, b in zip(pts[:-1], pts[1:]):
            ya, yb = float(T.y_at(a.x, a.y)) - 0.1, float(T.y_at(b.x, b.y)) - 0.1
            m = Mesh()
            dx, dz = b.x - a.x, b.y - a.y
            m.quad((a.x, ya, a.y), (b.x, yb, b.y), (b.x, yb + 2.5, b.y), (a.x, ya + 2.5, a.y),
                   np.array([corn_lo, corn_lo, corn_hi, corn_hi]), out=(dz, 0, -dx))
            if put((a.x + b.x) / 2, (a.y + b.y) / 2, m.bake()):
                cnt["corn_edge"] += 1
    # church steeples at the street end of the church footprint
    for f, g in churches:
        mrr = g.minimum_rotated_rectangle
        cc = list(mrr.exterior.coords)[:4]
        e1 = (cc[1][0] - cc[0][0], cc[1][1] - cc[0][1]); e2 = (cc[2][0] - cc[1][0], cc[2][1] - cc[1][1])
        L1, L2 = math.hypot(*e1), math.hypot(*e2)
        ax_ = e1 if L1 >= L2 else e2
        Lm = max(L1, L2)
        c = g.centroid
        ux, uz = ax_[0] / Lm, ax_[1] / Lm
        sx_, sz_ = c.x + ux * (Lm / 2 - 3.0), c.y + uz * (Lm / 2 - 3.0)
        if not g.contains(Point(sx_, sz_)):
            sx_, sz_ = c.x, c.y
        y = T.min_under(g)
        bw = min(6.0, max(3.5, min(L1, L2) * 0.3))
        hgt = building_height(f["tags"])[0]
        stp = SX.steeple(bw, hgt + 6.0, 10.0 + bw, brick=S.house_style == "midwest").transformed(
            yaw_deg=math.degrees(math.atan2(ux, -uz)), tx=sx_, ty=y, tz=sz_)
        landmark_mesh.extend(stp)
        cnt["steeple"] += 1
    # water towers (man_made=water_tower areas or nodes)
    for f in polys:
        if f["tags"].get("man_made") == "water_tower":
            c = f["xz"].centroid
            ht = parse_len(f["tags"].get("height")) or 38.0
            landmark_mesh.extend(SX.water_tower(ht).transformed(tx=c.x, ty=float(T.y_at(c.x, c.y)), tz=c.y))
            landmark_cols.append((Point(c.x, c.y).buffer(4.0, quad_segs=3), float(T.y_at(c.x, c.y)) + ht * 0.8))
            cnt["water_tower"] += 1
    report["suburb_objects"] = dict(cnt)
    log(f"suburb houses {n}, objects {dict(cnt)}")
    return n


def hero_props(Z, T, sub, chunks, report):
    """regions.yaml `hero_props: [{model: NAME, at: home_driveway, plates: {...}}]`: a hand-made model from
    tools/models/NAME.py (build_near(x, y, z, yaw_deg) -> lod 1, build_far(...) -> lod 2) centred on the
    home's driveway, nose (local -z) towards the house along the driveway axis. Missing modules are
    skipped with a warning so builds keep working. Drivable props return zone placements."""
    import importlib
    specs = Z.cfg.get("hero_props") or []
    out = []
    vehicles = []
    for spec in specs:
        name = spec.get("model")
        if spec.get("drivable") is True:
            variant = spec.get("variant", "default")
            if not F.model_token(name) or not F.model_token(variant):
                log("WARNING: drivable hero prop has an invalid model or variant ID")
                continue
            if spec.get("at") == "hero_local":
                import zone_vehicles
                rec = zone_vehicles.hero_local(spec, sub, Z, chunks, log)
                if rec is not None:
                    vehicles.append(rec)
                continue
            if spec.get("at") != "home_driveway" or sub is None or sub.home_driveway is None:
                log(f"WARNING: hero prop {name!r}: no home driveway in this zone; skipped")
                continue
            x, z, yaw = sub.home_driveway
            if Z.chunk_of(x, z) in chunks:
                vehicles.append({"model": name, "x": round(x, 2), "z": round(z, 2), "yaw_deg": round(yaw, 1),
                                 "variant": variant})
            continue
        try:
            mod = importlib.import_module(f"models.{name}")
        except ImportError as ex:
            log(f"WARNING: hero prop {name!r} skipped (tools/models/{name}.py not importable: {ex})")
            continue
        if spec.get("at") != "home_driveway" or sub is None or sub.home_driveway is None:
            log(f"WARNING: hero prop {name!r}: no home driveway in this zone; skipped")
            continue
        x, z, yaw = sub.home_driveway
        y = float(T.y_at(x, z)) + PAINT_LIFT          # stands on the driveway paint
        kw = {k: spec[k] for k in ("plates",) if k in spec}     # e.g. plate text from private/regions.yaml
        near = _as_pc(mod.build_near(x, y, z, yaw, **kw))
        far = _as_pc(mod.build_far(x, y, z, yaw)) if hasattr(mod, "build_far") else None
        ck = Z.chunk_of(x, z)
        if ck in chunks:
            chunks[ck].props.append((near[0], near[1], 0))
            if name in prop_colliders.HERO_CAR:
                w, d, height = prop_colliders.HERO_CAR[name]
                ring = prop_colliders.rect(x, z, w, d, yaw)
                prop_colliders.add(chunks, Z, near[0], ck, ring, y - PAINT_LIFT + height, name, report)
            if far is not None and len(far[0]):
                chunks[ck].far_extra.append(far)
            out.append({"model": name, "x": round(x, 2), "z": round(z, 2), "yaw": round(yaw, 1),
                        "near_tris": int(len(near[0])), "far_tris": int(len(far[0])) if far is not None else 0})
            log(f"hero prop {name}: at ({x:.1f}, {z:.1f}) yaw {yaw:.0f}, {len(near[0])} / {0 if far is None else len(far[0])} tris")
    report["hero_props"] = out
    return vehicles


def find_feature(polys, spec):
    for f in polys:
        if f["id"] == spec["id"]:
            return f
    for f in polys:
        if f["tags"].get("name") == spec["name"]:
            return f
    return None


# ---------------------------------------------------------------------------------------- build
def colliders_for(chunks, Z, poly, top, owner=None, track=None):
    """Split poly into hole-free collider rings and add (ring, top_m) to every chunk it overlaps
    (and to `owner`, the chunk that holds the building's mesh)."""
    for p in zone_osm.iter_polygons(poly):
        for ring in collider_rings(p):
            rb = Polygon(ring)
            xs = [q[0] for q in ring]; zs = [q[1] for q in ring]
            for kx in range(Z.chunk_of(min(xs), 0)[0], Z.chunk_of(max(xs), 0)[0] + 1):
                for kz in range(Z.chunk_of(0, min(zs))[1], Z.chunk_of(0, max(zs))[1] + 1):
                    if (kx, kz) in chunks and ((kx, kz) == owner or rb.intersects(Z.chunk_box(kx, kz))):
                        ck = (kx, kz)
                        value = (ring, top_value(top))
                        chunks[ck].colliders.append(value)
                        if track is not None:
                            track.append((ck, value))


def add_roof_colliders(chunks, zone, triangles, wall_sections, owner, *, include_flat=False):
    by_chunk = roof_colliders.bucket(roof_colliders.facets(triangles, include_flat=include_flat), chunks, zone)
    if not by_chunk:
        return
    for refs, eave in wall_sections:
        for ck, value in refs:
            chunks[ck].roof_eaves[id(value)] = eave
    for ck, records in by_chunk.items():
        chunks[ck].roof_records.setdefault(id(owner), []).extend(records)
        owner.setdefault("roof_chunks", set()).add(ck)


def add_detailed_roof(chunks, zone, roof_meshes, refs, owner):
    if roof_meshes:
        triangles = np.concatenate([p for p, _ in roof_meshes])
        eave = min(y for _, y in roof_meshes)
        add_roof_colliders(chunks, zone, triangles, [(refs, eave)], owner)


def top_value(top):
    """Roof height in metres for the collider; a real roof that rounds to 0 dm would read as
    'unknown', so nudge it to +-0.1 m."""
    t = round(float(top), 1)
    if t == 0.0:
        t = 0.1
    return t



class GroundFit:
    """Build-time ground check: every ground-standing building's base must sit on the rendered terrain mesh under it
    (within GROUND_TOL_M; the 0.4 m footing below the lowest point is the foundation skirt), and the report counts
    buildings whose eaves end below the highest terrain under them (sunk into a slope)."""
    TOL_M = 0.5

    def __init__(self):
        self.rows = []

    def add(self, ident, base_off, relief, height):
        self.rows.append((ident, float(base_off), float(relief), float(height)))

    def check(self, log=print):
        if not self.rows:
            return {"buildings": 0}
        off = np.array([r[1] for r in self.rows]); rel = np.array([r[2] for r in self.rows])
        h = np.array([r[3] for r in self.rows])
        bad = [r[0] for r in self.rows if abs(r[1]) > self.TOL_M]
        sunk = rel > h
        out = {"buildings": len(self.rows), "base_off_terrain_gt_0_5m": len(bad),
               "base_off_max_m": round(float(np.abs(off).max()), 2),
               "relief_under_footprint_p50_m": round(float(np.percentile(rel, 50)), 2),
               "relief_under_footprint_p95_m": round(float(np.percentile(rel, 95)), 2),
               "eaves_below_uphill_ground": int(sunk.sum()),
               "half_buried": int((rel > 0.5 * h).sum())}
        log(f"ground fit: {out}")
        if bad:
            raise AssertionError(f"{len(bad)} building bases are off the rendered terrain by more than "
                                 f"{self.TOL_M} m (first: {bad[:5]})")
        return out


PAINT_AMP = {"pond_bank": 0.08, "oval_lawn": 0.08, "pitch": 0.06, "lakebed": 0.10, "lawn_paint": 0.08, "dirt": 0.06, "path": 0.05,
                 "road": 0.035, "road_minor": 0.035, "parking": 0.04, "plaza": 0.06, "footway": 0.035, "cycleway": 0.035,
                 "golf_fairway": 0.07, "golf_rough": 0.08, "golf_green": 0.04, "bunker": 0.05, "island": 0.08,
                 "mulch": 0.10, "driveway": 0.03, "pavers": 0.07, "sidewalk": 0.03, "apron": 0.08, "pool_deck": 0.03}


class ChunkPainter:
    """Read-only inputs shared by the near and far ground passes of each chunk."""

    def __init__(self, terrain, coarse, coarse_colours, palette, university, far_limit,
                 near_layers, near_order, overlay_keys, far_layers, far_order, paint_materials, aerial=None, proj=None, bounded=False):
        self.terrain, self.coarse, self.coarse_colours = terrain, coarse, coarse_colours
        self.palette, self.university, self.far_limit = palette, university, far_limit
        self.near_layers = {key: tree for key, (_, tree) in near_layers.items()}
        self.far_layers = {key: tree for key, (_, tree) in far_layers.items()}
        self.near_order = [key for key in near_order if key not in overlay_keys]
        self.overlay_keys = [key for key in overlay_keys if key in near_layers]
        self.far_order = far_order
        self.paint_materials = paint_materials
        self.aerial, self.proj = aerial, proj
        self.bounded = university or bounded

    def chunk_box(self, cx, cz):
        cs = self.terrain.cs
        return box(cx * cs, cz * cs, (cx + 1) * cs, (cz + 1) * cs)

    @staticmethod
    def _clip(tree, cb, clips):
        if tree not in clips:
            idx = tree.query(cb, predicate="intersects")
            clips[tree] = unary_union(shapely.intersection(tree.geometries[idx], cb)) if len(idx) else None
        return clips[tree]

    def _surfaces(self, cb, layers, order, clips):
        # Higher-priority paint cuts away the lower layers to avoid z-fighting.
        taken = None
        for key in order:
            geom = self._clip(layers[key], cb, clips)
            if geom is None:
                continue
            if taken is not None:
                geom = geom.difference(taken)
            if geom.is_empty:
                continue
            taken = geom if taken is None else unary_union([taken, geom])
            surfaces = sorted(zone_osm.iter_polygons(geom), key=lambda p: -p.area) if self.bounded else [geom]
            yield key, surfaces

    def near(self, cx, cz, textured, clips, with_decals=True):
        cb = self.chunk_box(cx, cz)
        out, counts = [], collections.Counter()

        def emit(key, geom, lift, lod=0):
            P = self.terrain.drape(geom, lift)
            if not len(P):
                return
            counts[key] += len(P)
            base = np.broadcast_to(zone_lidar_trees.surface_colour(self.aerial, self.proj, key, P, self.palette) * shade(P)[:, None, None], (len(P), 3, 3))
            amp = PAINT_AMP.get(key, 0.0)
            if amp:
                base = base * zone_detail.tint(P[..., 0], P[..., 2], amp, seed=5)[..., None]
            if key == "crosswalk":
                base = zone_decals.crosswalk_wear(P, base, self.palette["road_minor"] * shade(P).mean())
            mat = self.paint_materials.get(key) if textured else None
            if mat:
                base = np.clip(base / np.maximum(materials()[mat]["mean_rgb"], 0.05), 0.0, 1.0)
                lod = 1 + PAINT_TEX_LOD * material_id(mat)
            out.append((F.SUB_WATER if key in WATER_KINDS else F.SUB_GROUND, P, pack_abgr(base), lod))

        order = self.near_order if with_decals else [key for key in self.near_order if key not in DECAL_KEYS]
        for key, surfaces in self._surfaces(cb, self.near_layers, order, clips):
            for surface in surfaces:
                emit(key, surface, PAINT_LIFT)
        if with_decals:
            # Thin decals sit above the paint and are visible only at near LOD.
            for key in self.overlay_keys:
                geom = self._clip(self.near_layers[key], cb, clips)
                if geom is not None and not geom.is_empty:
                    emit(key, geom, PAINT_LIFT + zone_decals.LIFT.get(key, 0.06), lod=1)
        return out, counts

    def far(self, cx, cz, clips):
        V, Cv = self.coarse.chunk_mesh(cx, cz, self.coarse_colours)
        P = V.reshape(-1, 3, 3).copy()
        P[..., 1] -= FAR_DROP
        sk = skirts(self.coarse, cx, cz, self.coarse_colours)
        out = [(F.SUB_TERRAIN, np.concatenate([P, sk[0]]), np.concatenate([Cv.reshape(-1, 3), sk[1]]))]
        for key, surfaces in self._surfaces(self.chunk_box(cx, cz), self.far_layers, self.far_order, clips):
            meshes = [self.coarse.drape(p, PAINT_LIFT) for p in surfaces]
            if self.bounded:
                remaining = self.far_limit // 2 - sum(len(mesh) for _, mesh, _ in out)
                kept = []
                for mesh in meshes:
                    if 0 < len(mesh) <= remaining:
                        kept.append(mesh)
                        remaining -= len(mesh)
                meshes = kept
            if meshes:
                Pp = np.concatenate(meshes)
                if len(Pp):
                    Pp[..., 1] -= FAR_DROP
                    base = np.broadcast_to(zone_lidar_trees.surface_colour(self.aerial, self.proj, key, Pp, self.palette) * shade(Pp)[:, None, None], (len(Pp), 3, 3))
                    if self.university and key not in WATER_KINDS:     # the far terrain's broad colour drift
                        base = base * (1.0 + 0.08 * zone_detail.vnoise(Pp[..., 0], Pp[..., 2], 70.0, seed=41))[..., None]
                    out.append((F.SUB_WATER if key in WATER_KINDS else F.SUB_GROUND, Pp, pack_abgr(np.clip(base, 0, 1))))
        return out

    def build_chunk(self, task):
        (cx, cz), textured = task
        # Some far layers reuse the original near polygons, clipped to the same chunk.
        clips = {}
        paint, counts = self.near(cx, cz, textured, clips)
        return paint, counts, self.far(cx, cz, clips)


def _init_paint_worker(painter):
    global _worker_painter
    _worker_painter = painter


def _paint_worker(task):
    return _worker_painter.build_chunk(task)


def ocm_layers(cfg, buildings=False):
    """The Stanford Open Campus Map layers a zone draws (ODbL 1.0): dataset buildings (`buildings`: the
    ocm_buildings importer ran), trees, ground, hero meshes, hero tiles, LiDAR shell looks (ocm_looks) and tiles
    swapped in by material_remap.
    Any of them puts the dataset credit in zone.json (attribution + credits) and NOTICE-ODbL.txt in the pack."""
    layers = ["ocm_buildings"] if buildings else []
    layers += [k for k in ("ocm_trees", "ocm_ground", "ocm_heroes", "hero_materials", "ocm_looks") if cfg.get(k)]
    if any(str(v).startswith("ocm_") for v in (cfg.get("material_remap") or {}).values()):
        layers.append("material_remap")
    return layers


def build(zone_id, *, cfg=None, osm=None, dem=None, out_dir=None, pak_limit=None, height_surface=None, jobs=1,
          plan_hook=None):
    """plan_hook(Z, T, sub): called after the suburb planner (sub None for non-suburb zones); build returns
    its result there and writes nothing more (tools/zone_ambient.py reads the plan of a home zone)."""
    with ExitStack() as stack:
        return _build(zone_id, cfg, osm, dem, out_dir, pak_limit, height_surface, jobs, stack, plan_hook)


def _build(zone_id, cfg, osm, dem, out_dir, pak_limit, height_surface, jobs, stack, plan_hook=None):
    t0 = time.time()
    Z = Zone(zone_id, cfg, out_dir)
    lidar_buildings = Z.cfg.get("buildings_source") == "lidarmethod"
    lidar_trees = Z.cfg.get("trees_source") == "lidar_crowns"
    university = Z.cfg.get("category") == "university" and not lidar_buildings
    if lidar_buildings:
        import zone_lidar_buildings as cache_buildings
        building_cache = cache_buildings.BuildingCache(zone_id, log)
    if Z.cfg.get("pak_cap_mb") is not None:
        cap_mb = float(Z.cfg["pak_cap_mb"])
        if not 0 < cap_mb <= 300:
            raise ValueError("pak_cap_mb must be greater than zero and at most 300")
        configured_limit = int(cap_mb * 1_000_000)
        pak_limit = configured_limit if pak_limit is None else min(pak_limit, configured_limit)
    global TEXTURED
    # textured near detail (PNCK v2 materials, data/textures/world.ptx); `textures: false` in the zone
    # config (or a university zone) keeps the plain v1 look
    TEXTURED = bool(Z.cfg.get("textures", not university))
    from models import house as _H, hero_house as _HH
    _H.TEXTURES = _HH.TEXTURES = TEXTURED
    global TEX_AREA, MAT_REMAP, HERO_TEX
    MAT_REMAP = {zone_common.material_id(a): zone_common.material_id(b) for a, b in (Z.cfg.get("material_remap") or {}).items()}
    HERO_TEX = tuple(Z.cfg.get("hero_materials") or ())
    UV_WIDE.clear()
    tr = float(Z.cfg.get("texture_radius_m") or 0.0)
    TEX_AREA = None
    if tr and Z.cfg.get("home"):
        hx_, hz_ = Z.proj.fwd(*Z.cfg["home"])
        TEX_AREA = (float(hx_), float(hz_), tr)
    os.makedirs(Z.out_dir, exist_ok=True)
    log(f"zone {zone_id}: chunks {Z.chunk_range} bbox_xz {[round(v, 1) for v in Z.bbox_xz]}")

    S = get_style(Z.cfg.get("style", "stanford"))
    PAL = S.pal
    if lidar_buildings or lidar_trees:
        PAL = {**PAL, "lawn_paint": PAL["lawn"]}
    campus_style, lidar = None, None
    CAMPUS_PAINT_MAT, CAMPUS_LAWN, CAMPUS_TREES = None, None, {}
    CANOPY_TINT = None
    # A university zone built by the LiDAR method keeps the campus ground: OSM `surface` paving and the campus
    # paving / lawn tiles (its buildings and trees stay the LiDAR shells and crowns).
    campus_paint = university or (lidar_buildings and Z.cfg.get("category") == "university")
    if campus_paint:
        campus_style = campus_config.load_style(Z.cfg.get("style_profile"))
        over = {k: campus_buildings.colour(v, "#BDB8AE") for k, v in
                {**campus_ground.SURFACE_PALETTE, **campus_style["palette"]}.items()}
        PAL = {**PAL, **over}
        # per-campus ground textures (docs/CAMPUS_STYLES.md `ground_materials`): lawn on the terrain,
        # paving by paint kind; names are world-set materials (tools/textures/make_campus_tiles.py)
        # zone `ground_materials` / `paint_palette` (stanford_lidar: warm, low-contrast Quad paving) over the profile's
        gm = {**(campus_style.get("ground_materials") or {}), **(Z.cfg.get("ground_materials") or {})}
        PAL = {**PAL, **{k: campus_buildings.colour(v, "#BDB8AE") for k, v in (Z.cfg.get("paint_palette") or {}).items()}}
        CAMPUS_PAINT_MAT = {**PAINT_MAT, "campus_asphalt": "asphalt", "campus_concrete": "concrete",
                            "campus_gravel": gm.get("gravel", "decomposed_granite"),
                            "campus_brick": gm.get("brick", "brick_paving")}
        for key in ("footway", "path", "plaza", "pavers", "sidewalk", "campus_concrete"):
            if gm.get(key):
                CAMPUS_PAINT_MAT[key] = gm[key]
        CAMPUS_PAINT_MAT["lawn_paint"] = gm.get("lawn", "grass")
        CAMPUS_LAWN = gm.get("terrain", gm.get("lawn", "grass"))     # bare terrain (city campuses: paving)
    if university:
        from campus_lidar import ProjectedSurface
        lidar = ProjectedSurface(height_surface, Z.proj) if height_surface is not None else None
        CAMPUS_TREES = dict(campus_style.get("trees") or {})
        # campus style `canopy_tint: [r, g, b]`: a multiplier on every tree colour, near meshes and far blobs (UNC's
        # deep oak green from the air; the species templates are shared with every other zone)
        CANOPY_TINT = campus_style.get("canopy_tint")
        from stanford_ocm_trees import tint_abgr as canopy_tint_abgr
        FACADE_CLASS = campus_facade.campus_class(Z.cfg.get("style_profile"), campus_style)
    zone_detail.set_hotspots(zone_detail.STANFORD_HOTSPOTS if S.campus else [])
    cap = int(Z.cfg.get("tri_cap", S.tri_cap))
    # zone `campus_trim: true` (Stanford, S1 2026-12-10): over-cap chunks thin in the campus order (campus_budget:
    # props, decals, small trees, small paint first; facades last) instead of the suburb order (facades early)
    global CAMPUS_TRIM
    CAMPUS_TRIM = bool(Z.cfg.get("campus_trim", False))
    far_limit = int(Z.cfg.get("far_cap", FAR_CAP))
    if university:
        cap = min(TRI_CAP, cap)
    if dem is None:
        dem = Dem(zone_id)
    aerial = None
    if lidar_buildings or lidar_trees:
        import naip
        try:
            aerial = naip.fetch(zone_id, Z.cfg["bbox"], offline=True)
        except FileNotFoundError as exc:
            log(f"NAIP: {exc}; using surface palette")
    if lidar_trees and height_surface is None:
        from campus_lidar import HeightSurface
        height_surface = HeightSurface.load(Path(HERE) / "cache" / "dem", zone_id, dem)
        if height_surface is None:
            log(f"{zone_id}: no LiDAR DSM; using existing tree sources")
    T = Terrain(dem, Z.proj, Z.chunk_range, Z.cs, Z.cfg.get("terrain_cell_m", 4), Z.cfg.get("terrain_mesh_m", 8))
    fine = float(Z.cfg.get("terrain_mesh_hilly_m", 0))
    if fine and fine < T.mc:
        # Hilly campus: a coarse mesh cuts across slopes (CMU, Cornell), leaving lots and paths metres off the DEM
        # and buildings dug into the hill. Use the finer mesh where the coarse one strays from the heightfield.
        ys = np.arange(T.nz) * T.cell + T.z0
        xs = np.arange(T.nx) * T.cell + T.x0
        X, Zg = np.meshgrid(xs, ys)
        stray = float(np.percentile(np.abs(T.y_at(X, Zg) - T.hf), 99))
        if stray > float(Z.cfg.get("terrain_mesh_stray_m", 1.5)):
            log(f"terrain: {T.mc:g} m mesh strays {stray:.1f} m (p99) from the heightfield; using {fine:g} m")
            T = T.with_mesh_cell(fine)
    log(f"terrain: y_ref {T.y_ref:.2f} m, hf {T.nx}x{T.nz}, rel {T.hf.min():.1f}..{T.hf.max():.1f} m, style {S.name}, cap {cap}")

    if osm is not None:
        osm_source = getattr(osm, "source", None)
        ways, polys, osm_trees, nodes = zone_osm.from_osm(osm, Z.cfg["bbox"])
    elif Z.cfg.get("osm_source", "overpass") == "region":
        # private place: clip the zone out of the 2D region's local pbf (never Overpass)
        import osm_common as oc
        osm_source = zone_osm.pbf_cache(zone_id)
        ways, polys, osm_trees, nodes = zone_osm.load_pbf(zone_id, Z.cfg["bbox"], oc.fetch_region(Z.cfg["region"]))
    else:
        osm_source = zone_osm.json_cache(zone_id)
        ways, polys, osm_trees = zone_osm.load(zone_id, Z.cfg["bbox"])
        nodes = zone_osm.load_nodes(zone_id, Z.cfg["bbox"])
    log(f"osm: {len(ways)} ways, {len(polys)} areas, {len(osm_trees)} trees, {len(nodes)} nodes")
    paths = PathIndex(ways, Z.proj.fwd)       # walkable paths: passage / arcade cuts through buildings
    building_paths = paths.with_joined_passages() if university else paths
    ENTRANCES = None
    if university:      # door sides: OSM entrances, walkways ending at buildings, else the nearest walk or road
        roads = [LineString([Z.proj.fwd(la, lo) for la, lo in w["coords"]]) for w in ways
                 if len(w["coords"]) >= 2 and w["tags"].get("highway") in campus_facade.DOOR_ROADS]
        ENTRANCES = campus_facade.EntranceIndex(nodes, Z.proj, paths, roads)
    for f in polys:
        f["xz"] = Z.to_xz(f["geom"])
    bbox_poly = box(*Z.bbox_xz)
    grid_poly = box(Z.chunk_range[0] * Z.cs, Z.chunk_range[1] * Z.cs,
                    (Z.chunk_range[2] + 1) * Z.cs, (Z.chunk_range[3] + 1) * Z.cs)
    chunks = {c: ChunkData() for c in Z.chunks()}
    detail_areas = []
    for area in Z.cfg.get("extra_detail_areas", []):
        x, z = Z.proj.fwd(*campus_config.coordinates(area["centre"]))
        detail_areas.append(Point(float(x), float(z)).buffer(float(area["radius_m"])))
    hot_chunks = {ck for ck in chunks if any(Z.chunk_box(*ck).intersects(g) for g in detail_areas)}
    # zone `near_cap_areas` [{centre: [lat, lon], radius_m, cap}]: a lower near cap where views are densest (the GE
    # sums every near chunk in a 90 m view: the Main Quad and Hoover views must stay <= 24 ms by bench_render)
    chunk_cap, chunk_room = {}, {}
    for area in Z.cfg.get("near_cap_areas", []):
        x, z = Z.proj.fwd(*campus_config.coordinates(area["centre"]))
        disk = Point(float(x), float(z)).buffer(float(area["radius_m"]))
        for ck in chunks:
            # `outside: true`: the cap is for the chunks beyond the disk (a big private zone's outer ring: pak size)
            if Z.chunk_box(*ck).intersects(disk) != bool(area.get("outside")):
                if "cap" in area:
                    chunk_cap[ck] = min(chunk_cap.get(ck, 10 ** 9), int(area["cap"]))
                if "room" in area:      # S1: a landmark-bound chunk keeps `room` triangles over its fixed geometry
                    chunk_room[ck] = max(chunk_room.get(ck, 0), int(area["room"]))

    # campus yaml `tree_keep_areas` [{centre, radius_m, keep}]: tree-canopied greens (Brown's Main Green) keep this
    # share of their near trees (default TREE_KEEP) before campus_budget cuts any facade there
    for area in Z.cfg.get("tree_keep_areas", []):
        x, z = Z.proj.fwd(*campus_config.coordinates(area["centre"]))
        disk = Point(float(x), float(z)).buffer(float(area["radius_m"]))
        for ck, cd in chunks.items():
            if Z.chunk_box(*ck).intersects(disk):
                cd.tree_keep = max(getattr(cd, "tree_keep", TREE_KEEP), min(1.0, float(area.get("keep", 1.0))))
                cd.tree_strict = getattr(cd, "tree_strict", False) or bool(area.get("strict", False))
                if area.get("strict"):      # pin_tree. `pin: trunk`: only the trees whose trunk is in the disk are
                    # pinned (the rest thinned as anywhere); the default pins every tree of each chunk the disk
                    # touches (Stanford's areas: trunk pinning cut 1.2% of its near tree triangles, in 12 chunks)
                    r_pin = float(area["radius_m"]) if area.get("pin") == "trunk" else math.inf
                    cd.tree_pin_disks = getattr(cd, "tree_pin_disks", []) + [(float(x), float(z), r_pin)]
                cd.tree_paint_share = max(getattr(cd, "tree_paint_share", 0.0), float(area.get("paint_share", 0.0)))

    # ------------------------------------------------------------ landmarks (first: they remove OSM buildings)
    removed_ids, footprint_cut, paint_suppress = set(), [], set()
    landmark_mesh = Mesh()
    landmark_lights, landmark_windows = Mesh(), zone_lights.night_mesh("academic")

    campus_glow = Mesh()               # lit dials / windows / signs: the overlay, but no flood light of their own

    def campus_night(glow, lights=()):
        """A campus model's night extras (models.campus_kit.night): its emissive glow joins the floodlight
        overlay; its washes (triangles with a black rim vertex, campus_kit.wash) get a flood light at the foot,
        its dials, windows and signs none (a light high on a tower only reads as a halo); its points go
        straight to lights.bin."""
        if glow is not None:
            P, C, _ = glow.arrays()
            plain = C.min(axis=2).min(axis=1) > 0.02 if len(P) else np.zeros(0, bool)
            if plain.any():
                campus_glow.add_arrays(P[plain], C[plain])
            if (~plain).any():
                landmark_lights.add_arrays(P[~plain], C[~plain])
        for kind, x, y, z, g in lights:
            NIGHT_POINTS.append(zone_lights.light_point(kind, x, y, z, g))
    del NIGHT_POINTS[:]
    landmark_cols = []                 # (polygon, top_m)
    landmark_roofs = {}                # footprint identity -> (roof meshes, collider refs)
    landmark_roof_owner = {}
    planter_polys = []                 # low planter rims: colliders, but trees still grow inside
    open_fps = []                      # full footprints whose arcades/passages are walkable (prop exclusion)
    report = {"landmarks": {}}

    hand_landmarks = S.campus and not lidar_buildings
    OCM_HEROES = dict(Z.cfg.get("ocm_heroes") or {}) if hand_landmarks else {}    # S1 dataset heroes (tools/stanford_heroes.py)
    HERO_FAR = []                      # (footprint, far Mesh): dataset far stand-ins of the hero landmarks
    quad_solid = []                    # the Main Quad's closed building pieces: the terrain under them is never seen
    paint_hidden = []                  # polygons over the ground paint (the Quad's arcade walk floors): no paint drawn under them
    hv = find_feature(polys, HOOVER) if hand_landmarks else None
    hoover_fp = None
    if hv is not None:
        fp = hoover_fp = hv["xz"]
        c = fp.centroid
        mrr = fp.minimum_rotated_rectangle.exterior.coords
        e = (mrr[1][0] - mrr[0][0], mrr[1][1] - mrr[0][1])
        yaw = math.degrees(math.atan2(e[0], -e[1])) % 90.0
        gy = T.min_under(fp)
        ds_hoover = "hoover" in OCM_HEROES and stanford_heroes.available("hoover")
        if ds_hoover:       # Open Campus Map tower + base wings (S1: more accurate than models/hoover.py)
            tower = stanford_heroes.mesh("hoover", OCM_HEROES["hoover"].get("near", 1500), Z.proj, gy, T.y_ref,
                                         textured=TEXTURED)
            HERO_FAR.append((fp, stanford_heroes.mesh("hoover", OCM_HEROES["hoover"].get("far", 160), Z.proj, gy,
                                                      T.y_ref, textured=False)))
        else:
            tower = hoover.build().transformed(yaw_deg=yaw, tx=c.x, ty=gy - 0.3, tz=c.y)
            campus_tex(tower, hoover.STONE, hoover.DOME, walls=(hoover.STONE_LIGHT,), hero="hoover")
        landmark_mesh.extend(tower)
        fit = hoover.shaft_fit(tower.arrays()[0], c.x, c.y, gy) if ds_hoover else None
        if fit is not None:     # the dataset shaft is offset from the OSM centroid and slimmer: wash its own faces
            fx, fz, fyaw, half, y0 = fit
            landmark_lights.extend(hoover.floodlights(half, y0, 57.0).transformed(yaw_deg=fyaw, tx=fx, ty=gy, tz=fz))
        else:
            landmark_lights.extend(hoover.floodlights().transformed(yaw_deg=yaw, tx=c.x, ty=gy - 0.3, tz=c.y))
        removed_ids.add(hv["id"])
        # shaft collider: the 17 m square, top = the cornice ledge at the shaft top
        th = math.radians(yaw)
        cs_, sn_ = math.cos(th), math.sin(th)
        hs = hoover.SHAFT / 2
        shaft = Polygon([(c.x + x * cs_ - z * sn_, c.y + x * sn_ + z * cs_) for x, z in ((-hs, -hs), (hs, -hs), (hs, hs), (-hs, hs))])
        shaft_top = gy - 0.3 + hoover.SHAFT_TOP
        landmark_cols.append((shaft, shaft_top))
        # low sandstone base wings around the shaft, from the real footprint
        st = zone_detail.facade_style("campus", PAL["sandstone"], hv["id"], levels=2)
        roof_meshes = []
        if ds_hoover:       # the dataset mesh has the wings; their collider tops at the wing eaves
            base, base_walk = Mesh(), gy + 10.5
        else:
            base, base_walk, _ = detailed_building(fp.simplify(0.5), gy - 0.4, gy + 12.0, st, PAL["tile_roof"], roof="hip",
                                                   level=2, night=landmark_windows, roof_triangles=roof_meshes)
            campus_tex(base, st, PAL["tile_roof"], hero="hoover")
        landmark_mesh.extend(base)
        wings = fp.difference(shaft)
        if not wings.is_empty:
            landmark_cols.append((wings, base_walk))
            landmark_roofs[id(wings)] = (roof_meshes, [])
        lat, lon = Z.proj.inv(c.x, c.y)
        report["landmarks"]["hoover_tower"] = {"x": round(c.x, 2), "z": round(c.y, 2), "yaw": round(yaw, 1),
                                               "lat": float(lat), "lon": float(lon), "tris": len(tower) + len(base),
                                               "top_y": round(gy - 0.3 + hoover.HEIGHT, 1), "shaft_top_m": round(shaft_top, 1),
                                               "source": "open_campus_map" if ds_hoover else "hand"}

    mq = find_feature(polys, MAINQUAD) if hand_landmarks else None
    quad_center = (0.0, 0.0)
    court = None
    mq_poly = None
    if mq is not None:
        mq_poly = shapely.geometry.polygon.orient(mq["xz"], 1.0)
        court = quad.courtyard_ring(mq_poly)
        if court is not None:
            quad_center = (court.centroid.x, court.centroid.y)

    mc = find_feature(polys, MEMCHU) if hand_landmarks else None
    memchu_fp = None
    if mc is not None:
        memchu_fp = mc["xz"]
        cx_, cz_, yaw, L, W = memchu.fit_from_footprint(memchu_fp, quad_center)
        gy = T.min_under(memchu_fp)
        ds_memchu = "memchu" in OCM_HEROES and stanford_heroes.available("memchu")
        # hybrid (S1): our facade and porch (+ S4's mosaic art) in front of the Open Campus Map body
        church = memchu.build(L, W, facade_only=ds_memchu, mosaic_tex=TEXTURED and "memchu" in HERO_TEX,
                              peak=22.5 if ds_memchu else 24.0).transformed(yaw_deg=yaw, tx=cx_, ty=gy - 0.3, tz=cz_)
        campus_tex(church, memchu.STONE, memchu.ROOF, walls=(memchu.STONE_LIGHT,), hero="memchu")
        if ds_memchu:
            mcfg = OCM_HEROES["memchu"]
            church.extend(stanford_heroes.mesh("memchu", mcfg.get("near", 1400), Z.proj, gy, T.y_ref, textured=TEXTURED,
                                               keep=stanford_heroes.memchu_body_keep(cx_, cz_, yaw, L)))
            HERO_FAR.append((memchu_fp, stanford_heroes.mesh("memchu", mcfg.get("far", 140), Z.proj, gy, T.y_ref,
                                                             textured=False)))
        landmark_mesh.extend(church)
        landmark_lights.extend(memchu.floodlights(L, W, peak=22.5 if ds_memchu else 24.0).transformed(yaw_deg=yaw, tx=cx_, ty=gy - 0.3, tz=cz_))
        footprint_cut.append(memchu_fp.buffer(0.5))
        # collider: the outline minus the arched porch across the front (the arcade walk passes
        # through it), plus the porch piers
        th = math.radians(yaw)
        cs_, sn_ = math.cos(th), math.sin(th)
        to_z = lambda pts: Polygon([(cx_ + x * cs_ - z * sn_, cz_ + x * sn_ + z * cs_) for x, z in pts])
        strip, piers = memchu.porch_layout(L, W)
        for cp in zone_osm.iter_polygons(memchu_fp.difference(to_z(strip))):
            if cp.area > 5.0:
                landmark_cols.append((cp, gy - 0.3 + memchu.WALK_TOP))
        for pr in piers:
            landmark_cols.append((to_z(pr), gy - 0.3 + 7.4))
        lat, lon = Z.proj.inv(cx_, cz_)
        report["landmarks"]["memorial_church"] = {"x": round(cx_, 2), "z": round(cz_, 2), "yaw": round(yaw, 1),
                                                  "L": round(L, 1), "W": round(W, 1), "lat": float(lat), "lon": float(lon),
                                                  "tris": len(church), "source": "hybrid" if ds_memchu else "hand"}
    if mq_poly is not None:
        # The Quad buildings: a landmark (split across chunks by triangle, never downgraded by the
        # chunk budget). OSM's footprint includes the arcades and the arched passages; the paths
        # mapped through it (zone_buildings.plan_openings) open them up: arcade strips with piers
        # and lean-to roofs along the courts and the outside, and passages cut through the ground
        # floor (the north, west and east arches of the Inner Quad; the Memorial Church side has none).
        g = mq["xz"]
        if memchu_fp is not None:
            g = g.difference(memchu_fp.buffer(0.5))
        g = g.simplify(0.5, preserve_topology=True)
        base_y = T.min_under(g) - 0.4
        # floors and roofs from the court level, not the lowest point: the ground falls ~3.5 m
        # towards the Oval along the front, and keying the floors to that dropped every window row
        # 3.3 m (ground-floor windows underground, upper ones half under the arcade roofs)
        quad_ground = max(base_y + 0.4, float(np.median(T.heights_under(g))))
        st = zone_detail.facade_style("campus", PAL["sandstone"], mq["id"], levels=2)
        st.wall, st.plinth, st.trim = st.wall * QUAD_WALL_TINT, st.plinth * QUAD_WALL_TINT, st.trim * QUAD_WALL_TINT
        st.spacing, st.win_w, st.win_h = quad.BAY, 1.6, 2.1     # one upper window per arcade bay
        qminz = mq_poly.bounds[1]
        qcx = quad_center[0]
        big_courts = [Polygon(r).buffer(6.5) for r in mq_poly.interiors if Polygon(r).area > 2000]
        front_band = box(qcx - 140, qminz - 5, qcx + 140, qminz + 30)

        def arcade_backed(strips):
            """plain_ground for the walls behind this footprint's arcades: their ground floor stands in the arcade's
            shade behind the piers, so it is drawn without windows (PSP budget, S1 2026-12-09: the Inner Quad view)"""
            su = unary_union([sg for sg, _ in strips]) if strips else None
            if su is None or su.is_empty:
                return None
            shapely.prepare(su)

            def plain(ax, az, bx, bz):
                L = math.hypot(bx - ax, bz - az)
                if L < 1e-6:
                    return False
                ux, uz = (bx - ax) / L, (bz - az) / L
                return bool(su.contains(Point((ax + bx) / 2 + uz * 0.8, (az + bz) / 2 - ux * 0.8)))
            return plain

        def quad_edge_level(ri, a, b):
            """windows on the courts and the Memorial Court front, ribbons on the back/sides,
            plain walls in the small light wells (keeps the Quad under 6k triangles)"""
            pt = Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if any(c_.contains(pt) for c_ in big_courts) or front_band.contains(pt):
                return 2
            return 0 if ri > 0 else 1
        n_q, n_arc, n_pass, n_posts = 0, 0, 0, 0
        quad_tops = []
        arc_segs = []
        # the Inner Quad is arcaded all the way round, but OSM maps the arcade walk on only part of
        # it: add the walk 3.5 m inside the court ring (outside Memorial Church) as a virtual path
        walks = []
        if court is not None:
            ring = LineString(court.buffer(3.5, join_style="mitre").exterior.coords)
            if memchu_fp is not None:
                ring = ring.difference(memchu_fp.buffer(6.0))
            walks = [ln for ln in getattr(ring, "geoms", [ring]) if ln.length > 10.0]
        qpaths = paths.with_extra(walks)
        for p in zone_osm.iter_polygons(g):
            if p.area < 6.0:
                continue
            plan = plan_openings(p, qpaths)
            st.plain_ground = arcade_backed(plan["strips"])
            for sp in plan["solid"]:
                if sp.area < 20.0:
                    continue
                if memchu_fp is not None and sp.area < 400.0 and sp.distance(memchu_fp) < 1.5:
                    continue          # sliver between the court and the church facade: its porch
                roof_meshes, refs = [], []
                q_top = quad_ground + MAIN_QUAD_EAVE_M + 3.0
                if "quad" in OCM_HEROES:      # S1: each range's ridge from the Open Campus Map Quad (front 17-20 m, court 12 m)
                    ridge = stanford_heroes.quad_ridges([sp], Z.proj, T.y_ref, q=float(OCM_HEROES["quad"].get("ridge_q", 99.5)))[0]
                    if ridge is not None:
                        q_top = float(np.clip(ridge, quad_ground + 11.0, quad_ground + 20.0))
                        quad_tops.append(round(q_top - quad_ground, 1))
                qm, walk, _ = detailed_building(sp, base_y, q_top, st, PAL["tile_roof"], roof="hip",
                                                level=2, edge_level=quad_edge_level, passages=plan["passages"], night=landmark_windows,
                                                roof_triangles=roof_meshes, ground_y=quad_ground)
                campus_tex(qm, st, PAL["tile_roof"], hero="quad")
                landmark_mesh.extend(qm)
                n_q += len(qm)
                for cp in solid_minus_passages(sp, plan["passages"]):
                    landmark_cols.append((cp, walk))
                    quad_solid.append(cp)
                    landmark_roofs[id(cp)] = (roof_meshes, refs)
            arc_segs += plan["arcade_segs"]
            n_pass += len(plan["passages"])
        arc, posts = quad.arcade_runs(arc_segs, T.y_at, stone=quad.STONE * QUAD_WALL_TINT)
        for (ax, az), (bx, bz), (nx, nz), depth in arc_segs:     # the walk floors (quad.arcade_runs), over the paint
            if math.hypot(bx - ax, bz - az) >= 2.5:
                fo, fd = quad.FLOOR_OUT, -float(depth)
                floor_ = Polygon([(ax + nx * fo, az + nz * fo), (bx + nx * fo, bz + nz * fo),
                                  (bx + nx * fd, bz + nz * fd), (ax + nx * fd, az + nz * fd)])
                paint_hidden.append(floor_)
        for (ax, az), (bx, bz), (nx, nz), depth in arc_segs:       # a lantern hanging in every arch bay
            L = math.hypot(bx - ax, bz - az)
            if L < 2.5:
                continue
            nb = max(1, int(round(L / quad.BAY)))
            for k in range(nb):
                sm = (k + .5) * L / nb
                x_ = ax + (bx - ax) / L * sm - nx * float(depth) * 0.45
                z_ = az + (bz - az) / L * sm - nz * float(depth) * 0.45
                gy_ = float(T.y_at(x_, z_))
                NIGHT_POINTS.append(zone_lights.light_point("lantern", x_, gy_ + quad.SPRING + 0.3, z_, gy_ + PAINT_LIFT))
        campus_tex(arc, quad.STONE * QUAD_WALL_TINT, quad.ROOF, walls=(quad.STONE_SHADE * QUAD_WALL_TINT,), hero="quad")
        landmark_mesh.extend(arc)
        solid_u = unary_union([pc for pc, _ in landmark_cols])
        for ring in posts:
            pp = Polygon(ring)
            if pp.distance(solid_u) < 1.6:
                continue      # a pier next to a wall: a slot narrower than a bike would only snag
            landmark_cols.append((pp, float(T.y_at(*ring[0])) + quad.POST_TOP))
        # the Inner Quad's eight planting circles (OSM natural=wood rings): low sandstone rims
        n_pl = 0
        if court is not None:
            for f in polys:
                if f["tags"].get("natural") in ("wood", "scrub") or f["tags"].get("leisure") == "garden" or f["tags"].get("landuse") == "grass":
                    pg = f["xz"]
                    if pg.geom_type == "Polygon" and 60 < pg.area < 900 and court.contains(pg.centroid):
                        rim, top = quad.planter_rim(pg, T.y_at)
                        landmark_mesh.extend(rim)
                        landmark_cols.append((pg, top))
                        planter_polys.append(pg)
                        n_pl += 1
        removed_ids.add(mq["id"])
        open_fps.append(g)                    # arcades and passages: no trees or props in them
        report["landmarks"]["main_quad"] = {"building_tris": n_q, "ridges_m": quad_tops, "arcade_tris": len(arc), "arcade_runs": len(arc_segs),
                                            "passages": n_pass, "piers": len(posts), "planters": n_pl,
                                            "courtyard_area_m2": round(court.area) if court is not None else 0,
                                            "x": round(quad_center[0], 2), "z": round(quad_center[1], 2)}

    # the Stanford Dish (zone `dish: {at: [lat, lon], yaw, elev}`): SRI's 46 m radio telescope on the foothills trail
    dcfg = Z.cfg.get("dish") if S.campus else None
    if dcfg:
        from models import dish as dish_m
        dx_, dz_ = (float(v) for v in Z.proj.fwd(*dcfg["at"]))
        if Z.chunk_of(dx_, dz_) in chunks:
            half = dish_m.footprint_m()
            dyaw = float(dcfg.get("yaw", 0.0))
            ped = shapely.affinity.rotate(box(dx_ - half, dz_ - half, dx_ + half, dz_ + half), -dyaw, origin=(dx_, dz_))
            gy = T.min_under(ped)
            elev = float(dcfg.get("elev", 58.0))
            landmark_mesh.extend(dish_m.build(elev).transformed(yaw_deg=dyaw, tx=dx_, ty=gy - 0.3, tz=dz_))
            HERO_FAR.append((ped, dish_m.build(elev, far=True).transformed(yaw_deg=dyaw, tx=dx_, ty=gy - 0.3, tz=dz_)))
            landmark_cols.append((ped, gy - 0.3 + dish_m.PED_H))
            footprint_cut.append(ped.buffer(0.5))
            report["landmarks"]["stanford_dish"] = {"x": round(dx_, 1), "z": round(dz_, 1), "yaw": dyaw, "elev": elev,
                                                    "ground_y": round(gy, 1), "tris": len(dish_m.build(elev))}

    # new campus landmarks (tools/zone_landmarks.py)
    ocm_cfg = Z.cfg.get("ocm_buildings") or {}       # S2 dataset buildings: opt-in per zone, `enabled: false` parks them
    ocm_on = bool(ocm_cfg) and bool(ocm_cfg.get("enabled", True)) and not university and not lidar_buildings
    ocm_replace = set(ocm_cfg.get("replace_landmarks") or ()) if ocm_on else set()
    ocm_hero_ids = set()                # their buildings keep their facades longest when a chunk is over its cap
    for lm in (zone_landmarks.build_extra_landmarks(polys, T, Z.proj, nodes) if hand_landmarks else []):
        if lm["key"] in ocm_replace:        # the Stanford Open Campus Map mesh stands in (tools/stanford_ocm.py)
            report.setdefault("ocm_replaced_landmarks", []).append(lm["key"])
            ocm_hero_ids |= set(lm["remove_ids"])
            # ... and its seating bowl stands in for the berm as the model's did: the DEM's grass otherwise climbs
            # over the stadium's lower rows from the field (r19 view 89)
            quad_solid.extend(lm.get("hide_terrain", ()))
            continue
        if lm["key"] == "cantor_drums" and "cantor_arts_center" not in ocm_replace:
            continue                # an overlay for the dataset Cantor's lid: the procedural one has its own roof
        removed_ids |= set(lm["remove_ids"])
        quad_solid.extend(lm.get("hide_terrain", ()))     # e.g. the stadium's seating ring stands in for the berm
        if lm.get("far") is not None:                       # its own far stand-in, not a box over its colliders
            HERO_FAR.append(lm["far"])
        landmark_mesh.extend(lm["mesh"])
        landmark_cols += list(lm["colliders"])
        report["landmarks"][lm["key"]] = lm["report"]
        if lm["key"] in ("the_claw", "tanner_fountain", "red_hoop_fountain"):
            paint_suppress.add(lm["report"]["osm_id"])       # the model has its own water
    structure_xz = []           # yaml statues and memorials: the OSM statue node at the same spot is left out
    if "serra_sequence" in report["landmarks"]:      # ... and Stanford's Sequence, now a model (zone_landmarks)
        structure_xz.append((report["landmarks"]["serra_sequence"]["x"], report["landmarks"]["serra_sequence"]["z"]))
    if university and Z.cfg.get("structures"):   # gates, seating, fountains OSM has no building for
        import campus_structures
        for lm in campus_structures.build(Z.cfg["structures"], T, Z.proj, log):
            structure_xz.append((lm["report"]["x"], lm["report"]["z"]))
            if lm.get("far") is not None:      # its silhouette far mesh (campus_structures), not boxes over colliders
                HERO_FAR.append(lm["far"])
            landmark_mesh.extend(lm["mesh"])
            landmark_cols += list(lm["colliders"])
            report["landmarks"][lm["key"]] = lm["report"]
            campus_night(lm.get("glow"), lm.get("lights", ()))

    # ------------------------------------------------------------ terrain colours (landcover)
    NX, NZ = T.node_xz()
    lc = np.empty(NX.shape + (3,))
    lc[:] = PAL["ground"]
    if S.dry_hills:
        hills = np.clip((T.mh - 12.0) / 15.0, 0, 1)[..., None]       # golden dry grass higher up
        lc = lc * (1 - hills) + PAL["dry_grass"] * hills
    lcs = [(f["xz"].area, landcover(f["tags"]), f) for f in polys if landcover(f["tags"])]
    lcs.sort(key=lambda t: -t[0])
    flat_x, flat_z = NX.ravel(), NZ.ravel()
    lc_flat = lc.reshape(-1, 3)
    for _, key, f in lcs:
        g = f["xz"]
        minx, minz, maxx, maxz = g.bounds
        sel = np.nonzero((flat_x >= minx) & (flat_x <= maxx) & (flat_z >= minz) & (flat_z <= maxz))[0]
        if len(sel) == 0:
            continue
        inside = shapely.contains_xy(g, flat_x[sel], flat_z[sel])
        lc_flat[sel[inside]] = PAL[key]
    if Z.cfg.get("ocm_ground"):     # Stanford Open Campus Map lawn mask: lawn, dry grass, mulch, leaf litter
        import stanford_ocm_ground
        lc = stanford_ocm_ground.mask_colours(lc, NX, NZ, Z, log, basins=[f["xz"] for _, k, f in lcs if k == "lakebed"],
                                              heights=T.mh)
    # mottled lawns / grass: two octaves of value noise baked into the node colours
    lc = lc * zone_detail.tint(NX, NZ, 0.075, seed=3)[..., None]
    if university:
        # far ground: broad light/dark and green/yellow drift (60-180 m) so the 32 m far terrain is not one flat
        # colour; baked into the shared node colours, so near and far agree at the LOD switch
        lo = 0.6 * zone_detail.vnoise(NX, NZ, 70.0, seed=41) + 0.4 * zone_detail.vnoise(NX, NZ, 180.0, seed=43)
        hue = zone_detail.vnoise(NX, NZ, 110.0, seed=47)
        lc = np.clip(lc * (1.0 + 0.11 * lo)[..., None] * (1.0 + 0.07 * hue[..., None] * np.array([0.8, 0.3, -0.6])), 0, 1)
    if S.suburb:
        # lot-to-lot lawn colour: some yards greener and lusher, some drier and yellower
        hue = zone_detail.vnoise(NX, NZ, 29.0, seed=9)
        lc = np.clip(lc * (1.0 + 0.09 * hue[..., None] * np.array([0.9, 0.25, -0.7])), 0, 1)
    node_abgr = T.node_colors(lc)

    # ------------------------------------------------------------ suburb plan (houses, driveways, props ...)
    bbox_poly = box(*Z.bbox_xz)
    bld_feats = [f for f in polys if building_ok(f, removed_ids, bbox_poly)]
    OCM = None
    if ocm_on:                     # dataset building meshes (tools/stanford_ocm.py, S2)
        import stanford_ocm
        OCM = stanford_ocm.Importer(Z.cfg, Z.proj, Z.cs, log)
        report["ocm_buildings"] = OCM.prepare(bld_feats, jobs=jobs)
    OCM_FAR = OCM.landmark_far_meshes(T, polys) if OCM is not None else {}
    cached_meshes = {}
    if lidar_buildings:
        # building:parts in the LiDAR cache are drawn (their outline's shell leaves their footprint out):
        # their fitted shell, or an extrusion where the fit was not usable.
        part_feats = [f for f in polys if "building" not in f["tags"] and f["tags"].get("building:part", "no") != "no"
                      and f["id"] not in removed_ids and f["xz"].intersects(bbox_poly)]
        if building_cache.ocm:
            report["ocm_looks_parts"] = building_cache.inherit_looks(part_feats, bld_feats)
        if building_cache.profiles is not None:      # suburb houses: a brick front faces the nearest street
            streets = []
            for wy in ways:
                if wy["tags"].get("highway") in ("residential", "living_street", "unclassified", "tertiary",
                                                 "secondary", "primary") and len(wy["coords"]) >= 2:
                    sx, sz = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
                    streets.append(LineString(np.column_stack([sx, sz])))
            building_cache.set_roads(streets)
        for f in bld_feats + part_feats:
            if f["tags"].get("building") in ("roof", "carport"):
                continue
            mesh = building_cache.load(f)
            if mesh is not None:
                cached_meshes[building_cache.key(f)] = mesh
    sub = None
    if S.suburb:
        sub = zone_suburb.plan(Z, T, S, ways, polys, nodes, bld_feats, Z.cfg)
        log(f"suburb plan: {dict(sub.stats)}  ({time.time() - t0:.0f}s)")
        if plan_hook is not None:
            return plan_hook(Z, T, sub)
        report["suburb"] = dict(sub.stats)
        report["poi"] = {k: v for k, v in sub.poi.items()}
        report["poi"]["lanai"] = [(round(a, 1), round(b, 1), round(y, 1)) for a, b, w_, d_, y in sub.lanais]
        if sub.pond_banks:
            # lush mown banks around retention ponds, baked into the terrain node colours
            banks = unary_union([g.buffer(7.0, quad_segs=2) for g in sub.pond_banks])
            fx, fz = NX.ravel(), NZ.ravel()
            minx, minz, maxx, maxz = banks.bounds
            sel = np.nonzero((fx >= minx) & (fx <= maxx) & (fz >= minz) & (fz <= maxz))[0]
            ins = sel[shapely.contains_xy(banks, fx[sel], fz[sel])]
            lcf = lc.reshape(-1, 3)
            lcf[ins] = lcf[ins] * 0.35 + PAL["pond_bank"] * 0.65
            node_abgr = T.node_colors(lc)

    # ------------------------------------------------------------ ground paint + water + decals
    paint = collections.defaultdict(list)
    if university and osm is not None:
        coast = osm.coastline_water(Z.cfg["bbox"])
        if coast is not None:
            paint["water"].append(Z.to_xz(coast))
    if sub is not None:
        for k, gs in sub.paint.items():
            paint[k] += [g for g in gs if not g.is_empty]
    for wy in ways:
        lp = line_paint(wy["tags"])
        if lp is None:
            stream_width = campus_ground.stream_width(wy["tags"]) if university else None
            if stream_width is None:
                continue
            lp = ("water", stream_width)
        key, width = lp
        if campus_paint:
            key, width = campus_ground.path(wy["tags"], key, width)
        lat = [c[0] for c in wy["coords"]]; lon = [c[1] for c in wy["coords"]]
        x, z = Z.proj.fwd(lat, lon)
        if len(x) < 2:
            continue
        line = LineString(np.column_stack([x, z]))
        if university:
            line = line.simplify(0.5)
        paint[key].append(line.buffer(width / 2, quad_segs=1 if university else 2))
    parking_polys = []
    for f in polys:
        if f["id"] in paint_suppress:
            continue
        k = area_paint(f["tags"])
        tags = f["tags"]
        if k is None and (university or (lidar_buildings or lidar_trees) and not tags.get("building")):
            if tags.get("landuse") == "grass" or tags.get("landcover") == "grass":
                k = "lawn_paint"
        if k == "pitch" and not university and not campus_paint:
            k = court_paint(f["xz"], tags, paint) or k
        if k is None and not university and not campus_paint and tags.get("landuse") == "flowerbed":
            k = "mulch"             # planted beds (Meyer Green's formal garden, r22 view 117), not more lawn
        if campus_paint:
            if k == "plaza":
                k = campus_ground.surface(tags, k)
            if k == "pitch" and tags.get("indoor") != "yes":
                for pitch in zone_osm.iter_polygons(f["xz"]):
                    paint["pitch_line"] += campus_ground.field_markings(pitch, tags.get("sport", "").split(";")[0])
        wk = water_kind(f["tags"])
        if wk:
            k = wk
        if k:
            paint[k].append(f["xz"])
        if k == "parking":
            parking_polys.append(f["xz"])
    court_blocks(paint)
    # The Oval landmark: OSM lawn + red S, with procedural fallbacks
    if S.campus:
        has_oval = any(f["tags"].get("name") == "The Oval" for f in polys)
        has_s = any(f["tags"].get("landuse") == "flowerbed" and f["tags"].get("colour") == "red" for f in polys)
        ox, oz = Z.proj.fwd(*oval.OVAL_LATLON)
        if not has_oval:
            paint["oval_lawn"].append(oval.fallback_ellipse(float(ox), float(oz)))
        if not has_s:
            paint["flowers"].append(oval.s_shape(float(ox), float(oz)))
        report["landmarks"]["oval"] = {"osm_lawn": has_oval, "osm_s_bed": has_s}
    if Z.cfg.get("ocm_ground"):     # Stanford Open Campus Map ground bundle: the Oval's real inset lawn
        import stanford_ocm_ground
        stanford_ocm_ground.adjust_paint(paint, Z, report, log)

    univ = [f["xz"] for f in polys if f["tags"].get("amenity") in ("university", "college")]
    univ_u = unary_union(univ) if univ else None
    if univ_u is not None:
        shapely.prepare(univ_u)

    def clean_union(geoms):
        geoms = [g if g.is_valid else g.buffer(0) for g in geoms]
        return unary_union(geoms).intersection(grid_poly)

    if not university and not lidar_buildings:
        road_u = clean_union(paint["road"] + paint["road_minor"]) if (paint["road"] or paint["road_minor"]) else None
        yellow, white = zone_detail.centre_lines(ways, Z.proj, None if S.campus else S.centre_line_classes)
        paint["road_line"] += yellow
        paint["lane_line"] += white
        if S.campus:
            paint["lane_line"] += zone_detail.cycle_dashes(ways, Z.proj)
        paint["crosswalk"] += zone_detail.crosswalks(ways, nodes, Z.proj, road_u)
        if S.curbs_everywhere:
            # suburbs: curbs along collectors and arterials (residential streets get sidewalks instead)
            major = clean_union(paint["road"]) if paint["road"] else None
            paint["curb"] += zone_detail.curbs(major, grid_poly)
        else:
            hot = unary_union([Point(hx, hz).buffer(r * 0.8) for _, hx, hz, r in zone_detail.HOTSPOTS])
            paint["curb"] += zone_detail.curbs(road_u, hot.intersection(univ_u) if univ_u is not None else hot)
        paint["stall_line"] += zone_detail.stall_lines(parking_polys, road_u)
        oil = {"oil_stain": zone_decals.oil_stains(parking_polys, paint["driveway"], suburb=S.suburb)}
        paint["oil_stain"] += zone_decals.cap_by_chunk(oil, Z.cs, chunks, suburb=S.suburb)["oil_stain"]

    paint_trees = {}
    walk_floors = unary_union(paint_hidden) if paint_hidden else None
    for key, geoms in paint.items():
        if not geoms:
            continue
        u = clean_union(geoms)
        if walk_floors is not None and key not in WATER_KINDS:
            # the Quad's arcade walks have their own paved floor over the paint (quad.arcade_runs): the footways
            # under the roofs were ~300 dark-baked triangles a Quad chunk (bench_render core spots, S1 2026-12-11)
            u = u.difference(walk_floors)
        u = u.simplify(0.2 if key not in DECAL_KEYS else 0.03)
        parts = [p for p in zone_osm.iter_polygons(u) if p.area > (0.2 if key not in DECAL_KEYS else 0.05)]
        if parts:
            paint_trees[key] = (parts, shapely.STRtree(parts))
    if S.campus and not university:              # sidewalk chalk on the busiest plazas and walks
        walk_ = [p for k in ("plaza", "footway") if k in paint_trees for p in paint_trees[k][0]]
        chalk = zone_decals.chalk(unary_union(walk_) if walk_ else None, zone_detail.HOTSPOTS)
        for key, gs in zone_decals.cap_by_chunk(chalk, Z.cs, chunks).items():
            gs = zone_decals.polygons(gs)
            if gs:
                paint_trees[key] = (gs, shapely.STRtree(gs))
    log(f"paint classes: {sorted(paint_trees)}  ({time.time() - t0:.0f}s)")

    priority = list(PAINT_PRIORITY)
    if campus_paint:
        priority[priority.index("footway"):priority.index("footway")] = ("campus_gravel", "campus_brick", "campus_concrete",
                                                                          "campus_asphalt")
    order_all = [k for k in reversed(priority + ["pool", "water", "water_edge"]) if k in paint_trees]
    order_all = sorted(order_all, key=lambda k: 0 if k in WATER_KINDS else 1)        # water on top of all

    OVERLAY_KEYS = ("stall_line", "lane_line", "road_line", "crosswalk") + (("curb",) if S.suburb else ()) + (("pitch_line",) if campus_paint else ())
    OVERLAY_KEYS += tuple(k for k in zone_decals.LIFT if k != "leaf_litter")     # oil, chalk (zone_decals)

    # coarse far ground (lod 2): 32 m terrain grid with edge skirts + major paint only; the full
    # terrain and paint become lod 1 (near)
    TF = T.with_mesh_cell(FAR_TERRAIN_M)
    kf = int(FAR_TERRAIN_M // T.mc)
    node_abgr_far = TF.node_colors(box_mean(lc, kf)[::kf, ::kf][:TF.mnz, :TF.mnx])
    far_paint = {}
    for key in FAR_PAINT_KEYS:
        if key in paint_trees:
            u = unary_union(paint_trees[key][0]).simplify(1.0)
            parts = [p for p in zone_osm.iter_polygons(u) if p.area > 25.0]
            if parts:
                far_paint[key] = (parts, shapely.STRtree(parts))
    if "oval_lawn" in far_paint and not university:
        # the Oval (Stanford): its mapped paths and the S bed cross the far lawn too, not only the near one (the
        # far ground drew one unbroken green ellipse from the Palm Drive arrival, r19)
        oval_u = unary_union(far_paint["oval_lawn"][0]).buffer(1.0)
        for key in ("footway", "path", "flowers"):
            if key in paint_trees:
                on = unary_union([g for g in paint_trees[key][0] if g.intersects(oval_u)]).intersection(oval_u)
                parts = [p for p in zone_osm.iter_polygons(on.simplify(0.5)) if p.area > 4.0]
                if parts:
                    far_paint[key] = (parts, shapely.STRtree(parts))
    far_order = [k for k in order_all if k in far_paint]
    if university:
        far_order += [k for k in ("footway", "cycleway", "path") if k in paint_trees]
        for k in far_order:
            if k not in far_paint:
                far_paint[k] = paint_trees[k]

    painter = ChunkPainter(T, TF, node_abgr_far, PAL, university, far_limit,
                           paint_trees, order_all, OVERLAY_KEYS, far_paint, far_order,
                           CAMPUS_PAINT_MAT if campus_paint else PAINT_MAT if S.suburb else {}, aerial, Z.proj, bounded=lidar_buildings)
    # The parent continues with buildings and props while independent chunk surfaces are draped.
    paint_tasks = [(ck, tex_here((ck[0] + 0.5) * Z.cs, (ck[1] + 0.5) * Z.cs)) for ck in chunks]
    processes = worker_limit(jobs, len(paint_tasks))
    if processes > 1:
        workers = processes - 1   # Include this process in the memory and CPU budget.
        pool = stack.enter_context(ProcessPoolExecutor(
            max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
            initializer=_init_paint_worker, initargs=(painter,),
        ))
        chunksize = max(1, min(4, len(paint_tasks) // (workers * 8)))
        paint_results = pool.map(_paint_worker, paint_tasks, chunksize=chunksize)
    else:
        paint_results = map(painter.build_chunk, paint_tasks)

    # surfaces where nothing may stand (props, procedural trees, bushes)
    hard_keys = [k for k in ("road", "road_minor", "parking", "track", "pitch", "court", "court_play", "pitch_sand",
                             "oval_lawn", "water", "pool",
                             "footway", "cycleway", "path", "plaza", "flowers", "driveway", "pavers", "sidewalk", "pool_deck", "apron",
                             "golf_green", "bunker", "golf_tee", "campus_gravel", "campus_brick", "campus_concrete", "campus_asphalt", "pavers") if k in paint_trees]
    hard_u = unary_union([unary_union(paint_trees[k][0]) for k in hard_keys])
    shapely.prepare(hard_u)
    road_free = unary_union([unary_union(paint_trees[k][0]) for k in ("road", "road_minor", "parking", "water", "pool", "track")
                             if k in paint_trees])
    shapely.prepare(road_free)

    # ------------------------------------------------------------ buildings
    cut_u = unary_union(footprint_cut) if footprint_cut else None
    nb, hsrc, BTRIS = 0, collections.Counter(), collections.Counter()
    GROUND_FIT = GroundFit()
    N_OPEN = collections.Counter()           # passages / arcade runs cut into OSM buildings
    bfps = []                                # footprints (for tree/prop exclusion)
    ctx = {}
    if not S.campus:
        for name, test in (("commercial", lambda t: t.get("landuse") in ("commercial", "retail") or t.get("shop")),
                           ("school", lambda t: t.get("amenity") in ("school", "college", "kindergarten")),
                           ("church", lambda t: t.get("amenity") == "place_of_worship")):
            gs = [f["xz"] for f in polys if test(f["tags"]) and "building" not in f["tags"]]
            ctx[name] = unary_union([g if g.is_valid else g.buffer(0) for g in gs]) if gs else None
            if ctx[name] is not None:
                shapely.prepare(ctx[name])
    churches = []
    building_features = list(campus_buildings.collect_buildings(polys, getattr(osm, "building_relations", ()))) if university else polys
    pins = {(p["osm_type"], int(p["osm_id"])): p for p in Z.cfg.get("landmarks", [])}
    if university:      # a landmark model draws its whole building: its OSM building:parts would bury it.
        # Procedural landmarks opt in per entry (`drop_parts: true`) where an sbs shows the parts hiding the decoration
        building_features, merged_parts = campus_buildings.merge_model_parts(
            building_features, {k for k, p in pins.items() if p.get("type") == "model" or p.get("drop_parts")})
        if merged_parts:
            report["model_parts_dropped"] = [list(k) for k in merged_parts]
            log(f"landmark models: {len(merged_parts)} building:parts of their buildings dropped")
    landmark_owners = campus_buildings.landmark_owners(building_features, pins) if university else {}
    keep_facade = campus_config.keep_facade_keys(Z.cfg) if university else set()
    passage_heights = campus_config.passage_heights(Z.cfg) if university else {}
    if university:      # surveyed / sim heights, roofs, colours; LiDAR roof fits (tools/campus_sources.py)
        import campus_sources
        building_features, report["building_sources"] = campus_sources.apply(Z.cfg, building_features, Z.proj, log,
                                                                             pins, lidar=lidar)
    built_pins = set()
    building_stats = []
    imported_osm_ids = set()
    cache_used = 0
    for f in building_features:
        tg = f["tags"]
        spec, measured, key, outline = None, None, None, f.get("outline", f["xz"])
        if university:
            key = campus_buildings.osm_key(f)
            spec = next((pins[k] for k in [key, *f.get("aliases", [])] if k in pins), None)
            landmark_tags = f.get("landmark_tags", tg)
            if spec is None and ("parent" not in f or "landmark_tags" in f):
                measured = lidar.building(outline) if lidar and "building" in tg and "_src" not in tg else None
                kind = campus_buildings.landmark_type(landmark_tags, measured)
                if kind and kind not in ("classical_portico", "collegiate_gothic_quad") and outline.area < 16:
                    kind = None
                if kind:
                    spec = {"type": kind}
            if "building" not in tg and "building:part" not in tg and spec is None:
                continue
            if spec is not None and courtyard_pin(spec, tg):
                # a quad pin on the lawn itself (Yale Old Campus, UVA The Lawn: leisure=park): its ranges
                # are the OSM buildings around it, so extruding the lawn would roof the whole quad over
                log(f"landmark pin {key} ({spec.get('name', '?')}): {spec['type']} on a non-building area "
                    f"is the open courtyard; not extruded")
                report.setdefault("courtyard_pins", []).append(list(key))
                built_pins.add(key)
                continue
        elif ("building" not in tg and not (lidar_buildings and building_cache.key(f) in building_cache.entries)) \
                or f["id"] in removed_ids:
            continue
        cache_mesh = cached_meshes.get(building_cache.key(f)) if lidar_buildings else None
        if lidar_buildings and building_cache.key(f) in building_cache.covered:
            continue
        modelled_house = sub is not None and f["id"] in sub.osm_house_ids
        if modelled_house and cache_mesh is None:
            continue
        if tg.get("building") in ("no", "construction") or tg.get("location") == "underground" \
                or tg.get("layer", "0").startswith("-"):
            continue
        g = f["xz"]
        if not g.intersects(bbox_poly):
            continue
        if cut_u is not None and g.intersects(cut_u):
            inter = g.intersection(cut_u).area
            if inter > 0.5 * g.area:
                continue
            g = g.difference(cut_u)
        g = g.simplify(0.9 if tg.get("building") in HOUSEY or (tg.get("building") == "yes" and g.area < 350) else 0.5, preserve_topology=True)
        if g.is_empty or g.area < 6.0:
            continue
        if university:
            if lidar is not None and (measured is None or "outline" in f) and "_src" not in tg:
                measured = lidar.building(g)
            total_h, src = campus_buildings.height(tg, campus_style, measured)
            if spec and spec.get("parameters", {}).get("height_m") is not None:
                total_h = float(spec["parameters"]["height_m"])
                if not math.isfinite(total_h) or not 0.5 <= total_h <= 600:
                    raise ValueError(f"Invalid landmark height for {key}")
                src = "landmark_override"
        else:
            total_h, src = building_height(tg)
        btype = tg.get("building")
        c = g.centroid
        campus = btype in ("university", "college") or (
            univ_u is not None and btype not in HOUSEY and univ_u.contains(c))
        house = btype in HOUSEY or (btype == "yes" and not campus and g.area < 350 and src == "default")
        r = stable_rand(f["id"], 4)
        levels = parse_len(tg.get("building:levels"))
        levels = int(levels) if levels and 0 < levels < 40 else None
        thick = 2.0 * g.area / max(g.length, 1e-6)
        finish = facade = None
        if university:
            kind = spec["type"] if spec else None
            finish = campus_buildings.finish(tg, campus_style, kind, key=f["id"], height=total_h, area=g.area)
            lp = (spec or {}).get("parameters") or campus_buildings.part_finish(f, landmark_owners)
            if lp.get("wall_material") in campus_buildings.materials():     # landmark finishes from its config
                finish["wall"] = campus_buildings.materials()[lp["wall_material"]]
            if lp.get("wall_colour"):
                finish["wall_col"], finish["wall_tint"] = campus_buildings.colour(lp["wall_colour"], "#A05040"), True
            if lp.get("roof_colour"):
                finish["roof_col"], finish["roof_tint"] = campus_buildings.colour(lp["roof_colour"], "#8A9096"), True
            if lp.get("roof_shape") in campus_buildings.ROOF_SHAPES:     # a landmark's own roof: shape and rise
                finish["shape"] = lp["roof_shape"]                       # (the eave sits roof_height_m below height_m)
                if lp.get("roof_height_m") is not None:
                    finish["roof_height"] = float(lp["roof_height_m"])
            total_h += campus_buildings.levels_roof_rise(g, finish, src)    # levels count the walls: the roof on top
            st = zone_detail.facade_style("campus", finish["wall_col"], f["id"], levels)
            trim = finish.get("trim_colour") or campus_style.get("trim_colour")   # archetype trim (building_class)
            if trim:                                     # campus trim stone (not Stanford's sandstone)
                st.trim = campus_buildings.colour(trim, "#C9C1AF")
            st.floor_h = 3.2
            if lp.get("windows") == "sparse":    # an auditorium / hall: a few tall windows in a mostly blank wall
                st.spacing, st.floor_h = st.spacing * 6.0, st.floor_h * 2.5
            roof, roof_col = finish["shape"], finish["roof_col"]
            fcls = campus_facade.building_class(FACADE_CLASS, finish, tg, campus_style)
            facade = campus_facade.prepare(st, fcls, finish, tg, g, total_h, roof_col, spec, ENTRANCES, T.y_at)
            if kind == "stadium_bowl":
                g = unary_union([campus_landmarks.stadium_outline(p) for p in zone_osm.iter_polygons(g)])
        elif campus:
            wall = PAL["stucco"] if r[0] < 0.3 else PAL["sandstone"]
            modern = (levels or 0) >= 4 or total_h > 16 or (thick > 28 and r[3] < 0.6)
            if tg.get("roof:shape") in ("flat",) or (modern and tg.get("roof:shape") is None):
                roof, roof_col = "flat", zone_detail.FLAT_ROOFS[int(r[1] * 4)]
            else:
                roof = "hip"
                roof_col = zone_detail.COPPER if r[1] < 0.035 else zone_detail.TILE_ROOFS[int(r[2] * 5)]
            st = zone_detail.facade_style("campus", wall, f["id"], levels)
        elif S.suburb and not (house and g.area < 600):
            # suburb non-house buildings: strip malls, schools, churches, offices, apartments
            inside = lambda k: ctx.get(k) is not None and ctx[k].contains(c)
            kind = ("church" if btype in ("church", "chapel", "cathedral") or tg.get("amenity") == "place_of_worship" or inside("church")
                    else "school" if btype in ("school", "kindergarten") or inside("school")
                    else "commercial" if btype in ("retail", "commercial", "supermarket", "office") or tg.get("shop") or inside("commercial")
                    else "other")
            pal_ = S.school_walls if kind in ("school", "church") else S.commercial_walls if kind == "commercial" else S.walls
            wall = pal_[int(r[0] * len(pal_))]
            if kind == "church" or (btype in ("apartments", "residential") and g.area < 2500):
                roof, roof_col = "hip", S.roofs[int(r[2] * len(S.roofs))]
            else:
                roof, roof_col = "flat", zone_detail.FLAT_ROOFS[int(r[1] * 4)]
            st = zone_detail.facade_style("other", wall, f["id"], levels)
            suburb_plain = kind == "other" and g.area < 900          # townhouses, sheds, outbuildings: plain
            if kind == "church" and g.area > 200:
                churches.append((f, g))
        else:
            wall = NEUTRAL_WALLS[int(r[0] * len(NEUTRAL_WALLS))]
            if house and btype not in ("garage", "garages", "carport", "shed") and g.area > 30:
                roof = "hip"
                roof_col = zone_detail.HOUSE_TILE[int(r[2] * 3)] if r[1] < 0.45 else NEUTRAL_ROOFS[int(r[1] * len(NEUTRAL_ROOFS))]
            else:
                roof, roof_col = "flat", NEUTRAL_ROOFS[int(r[1] * len(NEUTRAL_ROOFS))]
            st = zone_detail.facade_style("house" if house else "other", wall, f["id"], levels)
        if tg.get("roof:shape") == "flat":
            roof = "flat"
        if not university:
            roof_col = zone_detail.jitter(roof_col, f["id"] + 7, 0.04)
        footing = f.get("base_outline", outline) if university else g
        under = T.heights_under(footing)                 # the rendered terrain mesh, the surface the app draws
        ground_y = float(under.min())
        minimum = campus_buildings.minimum_height(tg, total_h) if university else 0
        base_y = ground_y + minimum - (0 if minimum else 0.4)
        top_y = ground_y + total_h
        relief = float(under.max()) - ground_y
        if not minimum and spec is None and relief > 0.25 * total_h:
            # Hillside: a height is the building's own, but standing on the lowest corner the uphill side sank into
            # the slope. Real hillside buildings show their storeys uphill and gain a basement downhill, so keep at
            # least 3/4 of the height above the highest ground under the footprint.
            top_y = max(top_y, ground_y + relief + 0.75 * total_h)
        # floor datum (window rows, doors): the median terrain under the footprint, not its lowest corner, so on a
        # slope the rows don't sink into the uphill side; the walls still run down to base_y (visual-glitches)
        floor_y = float(np.median(under)) if not minimum and relief > 0.6 else None
        if not minimum:     # ground fit (GroundFit): base on the lowest terrain, eaves vs the highest
            GROUND_FIT.add(f["id"], base_y + 0.4 - ground_y, relief, top_y - ground_y)
        crown_top = top_y
        if spec:
            fraction = campus_landmarks.BODY_FRACTION.get(spec["type"], 1.0)
            top_y = base_y + (crown_top - base_y) * fraction
        cxk, czk = Z.chunk_of(c.x, c.y)
        if (cxk, czk) not in chunks:
            continue
        parts, passages, arc_segs, passage_ways = [], [], [], []
        for p0 in (q for g0 in zone_osm.iter_polygons(g) for q in clean_footprint(g0)):
            if p0.area < 6.0:
                continue
            plan = {"solid": [p0], "strips": [], "passages": [], "arcade_segs": []}
            if minimum < 2.6:
                plan = plan_openings(p0, building_paths, arcades=not house and not lidar_buildings, connect_passages=university)
            parts += [q for q0 in plan["solid"] for q in clean_footprint(q0) if q.area >= (6.0 if not plan["strips"] else 20.0)]
            passages += plan["passages"]
            passage_ways += plan.get("passage_ways", [-1] * len(plan["passages"]))
            arc_segs += plan["arcade_segs"]
        if not parts:
            continue
        deco_parts = parts
        recess = float(((spec or {}).get("parameters") or {}).get("recess_m") or 0) if university else 0.0
        if recess > 0:
            # opt-in landmark `recess_m`: the ground storey (height_m) stands that far in under the model's
            # overhanging body, which keeps the full footprint (Beinecke's glass storey under the marble box); the
            # shell and its colliders take the recessed outline, so the walk under the overhang stays open
            parts = [q for p0 in parts for q in clean_footprint(p0.buffer(-recess, join_style=2)) if q.area >= 6.0] or parts
        if cache_mesh is not None:
            tris, uv, faces, rgb, eave = cache_mesh
            pieces = list(cache_buildings.chunk_meshes(tris, uv, faces, Z, chunks))
            if pieces:
                refs, owner = [], {}
                # Walls collide to the eave, but at least a storey above the highest ground at the outline
                # (a low eave on a slope, a building cut into a hill), never above the drawn ridge.
                edge = shapely.get_coordinates(shapely.segmentize(g.buffer(0.8).boundary, 2.0))
                uphill = max(float(T.y_at(float(x), float(z))) for x, z in edge)
                ridge_y = float(tris[..., 1].max())
                # A shed lower than a step above the ground keeps a low wall so it still blocks the player.
                wall_top = max(eave, min(ridge_y, uphill + 2.5) if ridge_y >= uphill + 2.2 else uphill + 2.2)
                for p in parts:
                    for cp in solid_minus_passages(p, passages):
                        colliders_for(chunks, Z, cp, wall_top, track=refs)
                add_roof_colliders(chunks, Z, tris[faces == 1], [(refs, eave)], owner, include_flat=True)
                for ck, pts, piece_uv, labels in pieces:
                    P, C, tex = cache_buildings.near(pts, piece_uv, labels, rgb)
                    cd = chunks[ck]
                    cd.bld.append(dict(P=P, C=C, T=tex, level=0, parts=parts, id=f["id"],
                                       far=cache_buildings.far(pts, labels, rgb), lidar=True))
                imported_osm_ids.add(f["id"])
                cache_used += 1
                nb += 1
                hsrc["lidarmethod"] += 1
                bfps.append(g)
                continue
        if modelled_house:
            continue
        # facade detail level: individual windows on campus and where people walk, ribbons on
        # ordinary off-campus buildings, plain walls on garages/sheds
        dens = float(zone_detail.walk_density(np.array([c.x]), np.array([c.y]), np.array([campus]))[0])
        if university:
            level = 2 if campus or (cxk, czk) in hot_chunks or spec or c.distance(Point(0, 0)) < 400 else 1
            if facade is not None and facade["cls"] in campus_facade.NEAR_EVERYWHERE:
                level = 2           # ribbon / reveal facades cost no more than level 1 ribbons
            if facade is not None and level == 2:
                level = 3           # level 3: facade extras, doors, porticos (the budget strips them first)
            if g.area < 24 or finish["wall"]["name"] == "glass_curtain":
                level = 0
            sp_par = (spec.get("parameters") or {}) if spec else {}
            if spec and (sp_par.get("body_windows") is False or sp_par.get("windows") == "none"):
                level = 0   # the model draws the body's windows (footprint_windows), or a blank-walled landmark
            elif spec and sp_par.get("windows") == "sparse":
                level = min(level, 2)    # plain sparse windows, none of the facade extras' window grid
        elif btype in ("garage", "garages", "carport", "shed", "hut", "roof") or g.area < 25:
            level = 0
        elif not S.campus and locals().get("suburb_plain"):
            level = 0
        elif campus or dens > 0.5:
            level = 2
        else:
            level = 1
        rec = {"parts": parts, "base_y": base_y, "top_y": top_y, "st": st, "roof_col": roof_col, "roof": roof,
               "boxes": roof == "flat" and campus and not university, "level": level, "id": f["id"], "passages": passages,
               "canopy": btype in ("roof", "carport"), "night_profile": night_profile(tg, house), "min_h": minimum,
               "floor_y": floor_y, "passage_open": passage_soffits(T, g, passages, passage_ways, passage_heights)}
        if university:
            pinned = spec is not None and "osm_id" in spec
            rec.update(finish=finish, landmark=spec, fixed=pinned, collider_refs=[], crown_top=crown_top, facade=facade,
                       detail_priority=3 if pinned else 2 if spec else 1 if (cxk, czk) in hot_chunks else 0)
            if keep_facade and {key, *map(tuple, f.get("aliases", [])),
                                *([tuple(f["parent"])] if "parent" in f else [])} & keep_facade:
                rec["keep_facade"] = True        # campus yaml keep_facade: its facade is cut last
            if spec is not None:
                if f.get("base_outline") is not None:
                    rec["base_outline"] = f["base_outline"]     # a pinned building:part: its building's courts
                major = max(deco_parts, key=lambda p: p.area)
                if spec["type"] != "stadium_bowl":
                    deco = campus_landmarks.detail(major, ground_y, top_y, crown_top, spec, st.wall, roof_col,
                                                   y_at=T.y_at)     # a portico stands on the ground at its front
                    rec.update(landmark_decoration(deco))
                    campus_night(getattr(deco, "night_glow", None),
                                 [(k, x, y, z, ground_y) for k, x, y, z in getattr(deco, "night_lights", ())])
                ref_type, ref_id = (spec["osm_type"], int(spec["osm_id"])) if pinned else key
                ident = f"{ref_type}/{ref_id}"
                report["landmarks"][ident] = {
                    "type": spec["type"], "name": landmark_tags.get("name", spec["type"].replace("_", " ")),
                    "x": c.x, "z": c.y, "pinned": pinned,
                }
                if pinned:
                    built_pins.add((spec["osm_type"], int(spec["osm_id"])))
            stats = dict(osm_type=key[0], osm_id=key[1], height_m=round(total_h, 2), source=src,
                         min_height_m=round(minimum, 2), roof=roof,
                         wall_material=finish["wall"]["name"], roof_material=finish["roof"]["name"])
            if "parent" in f:
                stats["part_of"] = list(f["parent"])
            rec["stats"] = stats
            building_stats.append(stats)
        ocm = OCM.records(f, g, ground_y, Z.chunk_box, T.y_at) if OCM is not None and not university else []
        if ocm:     # the dataset mesh replaces the extrusion; one record per chunk piece, colliders stay on rec
            main = next((e for ck_, e in ocm if ck_ == (cxk, czk)), None)
            if main is None:
                main = max(ocm, key=lambda t: len((t[1]["lods"].get("2") or t[1]["lods"]["r2"])["P"]))[1]
            for ck_, e in ocm:
                e["importer"] = OCM
                if e is main:
                    rec["ocm"] = e
                    if f["id"] in ocm_hero_ids:
                        rec["detail_priority"] = 1
                    if e["hybrid"]:     # our facade walls to the dataset's measured eave, its roof above
                        rec["top_y"] = max(base_y + 2.5, e["eave_y"])
                        rec["roof"], rec["boxes"] = "flat", False
                        rec["st"].wall = np.clip(e["wall"], 0, 1)
                        stanford_ocm.storey_ribbons(rec, textured=TEXTURED)   # wall-toned window bays on every storey
                        for mr, mw in stanford_ocm.mass_records(rec, e, make_building):   # towers over a podium
                            rec["detail_priority"] = max(rec.get("detail_priority", 0), 1)   # podium keeps windows
                            chunks[(cxk, czk)].bld.append(mr)
                            for q, wk in zip(mr["parts"], mw):
                                # a mapped path through the building stays open under its towers too (walkability)
                                for q0 in (solid_minus_passages(q, passages) if minimum < 2.6 else [q]):
                                    for q_, t_ in stanford_ocm.ring_colliders(mr, q0, wk):
                                        colliders_for(chunks, Z, q_, t_, owner=(cxk, czk))
                        rec["far"] = OCM.hybrid_far(e, rec["parts"], base_y)
                    continue
                if ck_ not in chunks:
                    continue
                xr = {"parts": [q for q in zone_osm.iter_polygons(e["fp"])] or parts[:1], "base_y": base_y,
                      "top_y": top_y, "st": st, "roof_col": roof_col, "roof": roof, "level": level, "id": f["id"],
                      "ocm": e, "ocm_piece": True, "boxes": False, "passages": [], "canopy": False,
                      "min_h": minimum}
                xr["P"], xr["C"], xr["walks"] = make_building(xr)
                chunks[ck_].bld.append(xr)
            if not main["hybrid"]:
                arc_segs = []       # the dataset models its own arcades
        posts = []
        if arc_segs:
            am, posts = quad.arcade_runs(arc_segs, T.y_at, roof_col=roof_col, stone=st.wall, wall_h=top_y - base_y - 0.4)
            rec["arcade"] = am.bake()
            N_OPEN["arcade_runs"] += len(arc_segs)
        N_OPEN["passages"] += len(passages)
        roof_parts = []
        P, C, walks = make_building(rec, roof_parts)
        rec["P"], rec["C"], rec["walks"] = P, C, walks
        BTRIS[("campus" if campus else "house" if house else "other", rec["level"])] += len(P)
        BTRIS[("n", "campus" if campus else "house" if house else "other")] += 1
        if lidar_buildings and len(P) > cap // 2 and not Z.chunk_box(cxk, czk).covers(g):
            # Spread oversized fallback extrusions over the chunks that actually show them.
            rec["level"] = -2
            P, C, _ = make_building(rec)
            P, C = P.reshape(-1, 3, 3), C.reshape(-1, 3)
            for ck, pts, _, labels in cache_buildings.chunk_meshes(P, np.empty((*P.shape[:2], 0)),
                                                                  np.arange(len(P)), Z, chunks):
                far_p, keep = cache_buildings.coarsen(pts, np.zeros(len(pts), dtype=int), cell=2.0)
                chunks[ck].bld.append(dict(P=pts, C=C[labels], level=0, parts=parts, id=f["id"],
                                           far=(far_p, C[labels[keep]]), lidar=True))
            rec["level"] = 0
        else:
            chunks[(cxk, czk)].bld.append(rec)
        nb += 1
        hsrc[src] += 1
        bfps.append(g)
        for p, wk, roof_meshes in zip(parts, walks, roof_parts):
            refs = []
            if minimum < 2.6:
                cps = solid_minus_passages(p, passages)
                if rec.get("ocm") is not None:
                    cps = stanford_ocm.collider_parts(rec, cps)     # towers over a podium collide on their own
                for cp in cps:
                    for q_, t_ in (stanford_ocm.ring_colliders(rec, cp, wk) if rec.get("ocm") is not None else [(cp, wk)]):
                        colliders_for(chunks, Z, q_, t_, owner=(cxk, czk), track=refs)
            if university:
                rec["collider_refs"].extend(refs)
            add_detailed_roof(chunks, Z, roof_meshes, refs, rec)
        piers = float(((spec or {}).get("parameters") or {}).get("recess_piers_m") or 0) if recess > 0 else 0.0
        if piers > 0:
            # the overhang's corner piers (`recess_piers_m` square, flush with the footprint's rectangle corners, as
            # the model draws them): they collide to the storey's top
            for p0 in deco_parts:
                rc = np.asarray(p0.minimum_rotated_rectangle.exterior.coords[:4])
                for k in range(4):
                    u, v = rc[(k + 1) % 4] - rc[k], rc[k - 1] - rc[k]
                    u, v = u / np.linalg.norm(u) * piers, v / np.linalg.norm(v) * piers
                    sq = Polygon([rc[k], rc[k] + u, rc[k] + u + v, rc[k] + v])
                    if sq.area > 0.5:
                        colliders_for(chunks, Z, sq, top_y, owner=(cxk, czk), track=rec.get("collider_refs"))
        posts = [r for r in posts if all(Polygon(r).distance(p_) >= 1.6 for p_ in parts)]
        for ring in posts:
            colliders_for(chunks, Z, Polygon(ring), float(T.y_at(*ring[0])) + quad.POST_TOP * min(1.0, (top_y - base_y) / 7.0), owner=(cxk, czk), track=rec.get("collider_refs"))
    n_party, party_saved = party_walls(chunks)
    log(f"party walls: {n_party} buildings lost {party_saved} tris of walls facing into a neighbour")
    report["party_walls"] = {"buildings": n_party, "tris_saved": party_saved}
    if sub is not None:
        nh = suburb_buildings(sub, S, T, Z, chunks, bfps, landmark_mesh, landmark_cols, churches, polys, report,
                             measured_ids=imported_osm_ids)
        BTRIS[("n", "suburb_house")] += nh
    if lidar_buildings:
        report["lidarmethod_buildings"] = dict(imported=cache_used, extrusion=nb - cache_used + (nh if sub is not None else 0),
                                               invalid=building_cache.invalid, manifest_entries=len(building_cache.entries))
    if university:
        report["unresolved_landmark_pins"] = [list(key) for key in sorted(pins.keys() - built_pins)]
    vehicles = hero_props(Z, T, sub, chunks, report)
    n_lm_cut = 0
    for poly, top in landmark_cols:
        cps = [poly]
        if poly.area > 50.0:
            # paths clipping a landmark's corner (Cantor's north bay): cut the collider (<= 12 m)
            cps = []
            for pp in zone_osm.iter_polygons(poly):
                pl = plan_openings(pp, paths, arcades=False, max_len=12.0)
                n_lm_cut += len(pl["passages"])
                cps += solid_minus_passages(pp, pl["passages"])
        roof = landmark_roofs.get(id(poly))
        for cp in cps:
            colliders_for(chunks, Z, cp, top, track=roof[1] if roof else None)
        if not any(poly is pp for pp in planter_polys):
            bfps.append(poly)
    seen_roofs = set()
    for meshes, refs in landmark_roofs.values():
        if id(meshes) not in seen_roofs:
            add_detailed_roof(chunks, Z, meshes, refs, landmark_roof_owner)
            seen_roofs.add(id(meshes))
    N_OPEN["landmark_cuts"] += n_lm_cut
    log(f"buildings: {nb}, heights from {dict(hsrc)}, tris by (kind, level) {dict(BTRIS)}  ({time.time() - t0:.0f}s)")
    log(f"openings: {dict(N_OPEN)}")
    if university:
        log(f"facade extras (tris by class, doors): {dict(campus_facade.STATS)}")
        report["facade_extras"] = dict(campus_facade.STATS)
        campus_facade.STATS.clear()
    report["openings"] = dict(N_OPEN)
    bld_u = unary_union([b for b in bfps + open_fps if b.is_valid] + ([memchu_fp] if memchu_fp is not None else []))
    shapely.prepare(bld_u)
    bld_near = bld_u.buffer(2.5)
    shapely.prepare(bld_near)

    def free(xs, zs, margin_bld=True):
        xs, zs = np.asarray(xs, float), np.asarray(zs, float)
        ok = ~shapely.contains_xy(hard_u, xs, zs)
        ok &= ~shapely.contains_xy(bld_near if margin_bld else bld_u, xs, zs)
        return ok

    campus_xy = (lambda xs, zs: shapely.contains_xy(univ_u, xs, zs)) if univ_u is not None else (lambda xs, zs: np.zeros(len(xs), bool))

    # ------------------------------------------------------------ trees
    tree_pts = []      # (kind, x, z, height, key, procedural)
    added_palms = n_oak = n_ct = 0
    def tree_kind(tags):
        lt, sp, ge = tags.get("leaf_type"), tags.get("species", ""), tags.get("genus", "")
        if lt == "palm" or ge in ("Phoenix", "Washingtonia", "Syagrus", "Trachycarpus") or sp.startswith(("Phoenix", "Washingtonia")):
            return "palm"
        if lt == "needleleaved" or ge in ("Pinus", "Cedrus", "Sequoia", "Cupressus"):
            return "conifer"
        if ge == "Quercus" or sp.startswith("Quercus"):
            return "oak"
        return "broadleaf"
    otx, otz = Z.proj.fwd([t["lat"] for t in osm_trees], [t["lon"] for t in osm_trees])
    for t_, x, z in zip(osm_trees, otx, otz):
        k = tree_kind(t_["tags"])
        r = stable_rand(t_["id"], 2)
        h = {"palm": 14.0, "conifer": 13.0, "broadleaf": 9.0, "oak": 9.0}[k] * (0.8 + 0.4 * r[0])
        hh = parse_len(t_["tags"].get("height"))
        if hh and 2 < hh < 60:
            h = hh
        tree_pts.append((k, float(x), float(z), h, t_["id"], False))
    if S.campus:
        # Palm Drive palms to fill any gaps in the mapped avenue
        pd_lines = []
        for wy in ways:
            if wy["tags"].get("name") == "Palm Drive" and wy["tags"].get("highway") in ("secondary", "tertiary", "unclassified"):
                x, z = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
                pd_lines.append(LineString(np.column_stack([x, z])))
        if pd_lines:
            merged = linemerge(pd_lines)
            lines = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
            ex = np.array([(p[1], p[2]) for p in tree_pts]) if tree_pts else np.zeros((0, 2))
            for ln in lines:
                if ln.length < 30:
                    continue
                for i, (x, z) in enumerate(oval.palm_drive_palms(ln, ex)):
                    if box(*Z.bbox_xz).contains(Point(x, z)):
                        tree_pts.append(("palm", x, z, 13.0 + 2.0 * stable_rand(int(x * 1000 + z), 1)[0], int(abs(x * 7919 + z * 104729)), False))
                        added_palms += 1
    # tree rows + woods
    for wy in ways:
        if wy["tags"].get("natural") == "tree_row":
            x, z = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
            ln = LineString(np.column_stack([x, z]))
            for s in np.arange(4.0, ln.length, 8.0):
                p = ln.interpolate(s)
                tree_pts.append(("broadleaf", p.x, p.y, 8.0 + 3 * stable_rand(wy["id"] + int(s), 1)[0], wy["id"] * 1000 + int(s), False))
    n_wood = 0
    WOOD_SP = 15.0 if S.campus else (19.0 if S.house_style == "midwest" else 28.0)
    wood_paths = None       # walk lines that a dense (`wood_spacing_m`) wood keeps clear, built on first use
    wet_ok = S.house_style == "florida"
    for f in polys:
        tg_ = f["tags"]
        is_wood = tg_.get("natural") == "wood" or tg_.get("landuse") == "forest"
        is_swamp = wet_ok and tg_.get("natural") == "wetland" and tg_.get("wetland") in (None, "swamp", "mangrove", "bog")
        if not (is_wood or is_swamp):
            continue
        g = f["xz"].intersection(bbox_poly)
        if g.is_empty:
            continue
        rr = np.random.default_rng(f["id"] % 2 ** 32)
        spacing, clear = WOOD_SP, None
        if tg_.get("wood_spacing_m"):       # osm_edits area: a closed-canopy wood (UW-Madison's lakeshore slope)
            spacing = float(tg_["wood_spacing_m"])
            if wood_paths is None:
                wood_paths = unary_union([LineString(np.column_stack(Z.proj.fwd([c[0] for c in w["coords"]],
                                                                                   [c[1] for c in w["coords"]])))
                                          for w in ways if len(w["coords"]) >= 2 and w["tags"].get("highway")])
            clear = wood_paths
        for i, (x, z) in enumerate(zip(*wood_points(g, spacing, rr, clear))):
            if S.wood_mix:
                k = zone_suburb._pick(S.wood_mix, rr.random())
                tree_pts.append((k, float(x), float(z), (9.0 if k != "slash_pine" else 15.0) + 6.0 * rr.random(), f["id"] * 10000 + i, True))
                n_wood += 1
                continue
            hill = float(np.clip((T.y_at(x, z) - 12.0) / 15.0, 0, 1))
            k = "conifer" if rr.random() < 0.12 else ("oak" if rr.random() < 0.3 + 0.6 * hill else "broadleaf")
            tree_pts.append((k, float(x), float(z), 8.0 + 5.0 * rr.random(), f["id"] * 10000 + i, True))
            n_wood += 1
    n_cg = 0
    if university and float(campus_style.get("tree_density_per_ha") or 0) > 0:
        # campus canopy: groves on mapped lawns/parks and trees lining footpaths, at the campus's density
        # (`tree_density_per_ha` in its style profile); species come from its `trees` mix below
        dens = float(campus_style["tree_density_per_ha"])
        rr = np.random.default_rng(4321)
        circle = Point(0, 0).buffer(float(Z.cfg.get("radius_m", 900)) + 150.0)
        green = [f["xz"] for f in polys if (f["tags"].get("landuse") in ("grass", "village_green", "recreation_ground", "meadow")
                 or f["tags"].get("leisure") in ("park", "garden")) and f["tags"].get("leisure") not in ("pitch", "track", "golf_course")]
        green = unary_union([g_ if g_.is_valid else g_.buffer(0) for g_ in green]).intersection(circle) if green else None
        cand = []
        if green is not None and not green.is_empty:
            sp = max(7.0, 100.0 / math.sqrt(dens))                # mean spacing for dens trees per hectare
            minx, minz, maxx, maxz = green.bounds
            gx, gz = np.meshgrid(np.arange(minx, maxx, sp), np.arange(minz, maxz, sp))
            gx = gx.ravel() + rr.uniform(-sp * 0.4, sp * 0.4, gx.size); gz = gz.ravel() + rr.uniform(-sp * 0.4, sp * 0.4, gz.size)
            keep = shapely.contains_xy(green, gx, gz) & (zone_detail.vnoise(gx, gz, 45.0, seed=31) > 0.15)
            cand += list(zip(gx[keep], gz[keep]))
        step = max(9.0, 160.0 / math.sqrt(dens))                   # street-tree spacing along footways
        for wy in ways:
            if wy["tags"].get("highway") not in ("footway", "pedestrian", "path", "cycleway", "residential", "service"):
                continue
            x, z = Z.proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
            if len(x) < 2:
                continue
            ln = LineString(np.column_stack([x, z]))
            if not ln.intersects(circle):
                continue
            off = 4.0 if wy["tags"]["highway"] in ("footway", "path", "cycleway") else 6.5
            for side in (-off, off):
                try:
                    par = ln.offset_curve(side)
                except Exception:
                    continue
                for d_ in np.arange(step * 0.5, par.length, step):
                    if rr.random() < 0.6:
                        p_ = par.interpolate(d_)
                        cand.append((p_.x, p_.y))
        if cand:
            cx_, cz_ = np.array([c[0] for c in cand]), np.array([c[1] for c in cand])
            ok = free(cx_, cz_) & shapely.contains_xy(circle, cx_, cz_)
            if tree_pts:
                ex = shapely.STRtree(shapely.points([(p[1], p[2]) for p in tree_pts]))
                near_ = ex.query(shapely.points(np.column_stack([cx_, cz_])), predicate="dwithin", distance=5.0)
                ok[near_[0]] = False
            cap_n = int(float(campus_style.get("tree_cap", 9000)))
            for i, (x, z) in enumerate(zip(cx_[ok][:cap_n], cz_[ok][:cap_n])):
                tree_pts.append(("broadleaf", float(x), float(z), 9.0 + 7.0 * rr.random(), 79000000 + i, True))
                n_cg += 1
        log(f"campus canopy: {n_cg} trees at {dens:g}/ha")
    if S.campus:
        # oak savanna: dark oak clumps scattered over the golden foothills (value-noise clumps)
        OAK_SP = 9.0
        gx, gz = np.meshgrid(np.arange(Z.bbox_xz[0], Z.bbox_xz[2], OAK_SP), np.arange(Z.bbox_xz[1], Z.bbox_xz[3], OAK_SP))
        gx, gz = gx.ravel(), gz.ravel()
        rr = np.random.default_rng(1234)
        gx = gx + rr.uniform(-3.5, 3.5, gx.size); gz = gz + rr.uniform(-3.5, 3.5, gz.size)
        hillv = np.clip((T.y_at(gx, gz) - 12.0) / 15.0, 0, 1)
        clump = zone_detail.vnoise(gx, gz, 55.0, seed=11) + 0.35 * zone_detail.vnoise(gx, gz, 17.0, seed=12)
        sel = (hillv > 0.5) & (clump > 0.55) & ~campus_xy(gx, gz)
        sel[sel] &= free(gx[sel], gz[sel])
        n_oak = 0
        for i, (x, z) in enumerate(zip(gx[sel], gz[sel])):
            tree_pts.append(("oak", float(x), float(z), 6.5 + 4.0 * rr.random(), 77000000 + i, True))
            n_oak += 1
        # extra campus trees: sparse groves on open campus ground (away from paths, buildings, the Oval)
        CT_SP = 13.0
        gx, gz = np.meshgrid(np.arange(Z.bbox_xz[0], Z.bbox_xz[2], CT_SP), np.arange(Z.bbox_xz[1], Z.bbox_xz[3], CT_SP))
        gx, gz = gx.ravel() + rr.uniform(-4, 4, gx.size), gz.ravel() + rr.uniform(-4, 4, gx.size)
        grove = zone_detail.vnoise(gx, gz, 40.0, seed=21)
        sel = campus_xy(gx, gz) & (grove > 0.25)
        if court is not None:
            sel &= ~shapely.contains_xy(court.buffer(-3), gx, gz)
        sel[sel] &= free(gx[sel], gz[sel])
        if len(tree_pts):
            ex = shapely.STRtree(shapely.points([(p[1], p[2]) for p in tree_pts]))
            near = ex.query(shapely.points(np.column_stack([gx[sel], gz[sel]])), predicate="dwithin", distance=6.0)
            bad = np.zeros(sel.sum(), bool)
            bad[near[0]] = True
            idx = np.nonzero(sel)[0]
            sel[idx[bad]] = False
        n_ct = 0
        for i, (x, z) in enumerate(zip(gx[sel], gz[sel])):
            k = "oak" if rr.random() < 0.45 else ("conifer" if rr.random() < 0.1 else "broadleaf")
            tree_pts.append((k, float(x), float(z), 7.5 + 5.0 * rr.random(), 78000000 + i, True))
            n_ct += 1
    # suburb yard, street and roundabout trees (clear of houses, driveways, pools, roads)
    if sub is not None and sub.trees:
        sx_ = np.array([t[1] for t in sub.trees]); sz_ = np.array([t[2] for t in sub.trees])
        ok_ = free(sx_, sz_, margin_bld=False) & ~shapely.contains_xy(bld_u.buffer(2.0), sx_, sz_)
        for (k, x, z, h, wsc, key), ok1 in zip(sub.trees, ok_):
            if ok1:
                tree_pts.append((k, float(x), float(z), h, key, True))
    if lidar is not None and not lidar_trees:
        report["lidar_canopy_candidates"] = 0
        mapped = [(x, z) for _, x, z, _, _, procedural in tree_pts if not procedural]
        for i, (x, z, h) in enumerate(lidar.canopy(bld_u, hard_u, mapped, Z.cfg["radius_m"])):
            tree_pts.append(("broadleaf", x, z, h, i + 99000000, True))
            report["lidar_canopy_candidates"] = i + 1
    crown_radii = {}
    if lidar_trees and height_surface is not None:
        from campus_lidar import ProjectedSurface
        surface = ProjectedSurface(height_surface, Z.proj)
        rings = [Polygon([Z.proj.fwd(lat, lon) for lat, lon in (r["ring"] if isinstance(r, dict) else r)])
                 for r in Z.cfg.get("tree_free", [])]
        exclusion = unary_union([bld_u.buffer(1.0), road_free, *rings])
        shapely.prepare(exclusion)
        w, s, e, n = Z.bbox_xz
        crowns = zone_lidar_trees.crowns(surface, exclusion, mosaic=aerial, proj=Z.proj, bounds=(w, s, e, n),
                                         min_height=float(Z.cfg.get("lidar_crown_min_m", 4.0)),
                                         peak_m=float(Z.cfg.get("lidar_crown_peak_m", 1.5)))
        # The rectangle can include chunks omitted by a radial zone.
        crowns = [t for t in crowns if w <= t[0] <= e and s <= t[1] <= n and Z.chunk_of(*t[:2]) in chunks]
        thin_m = float(Z.cfg.get("lidar_crown_thin_m") or 0.0)
        if thin_m and Z.cfg.get("detail_radius_m") and Z.cfg.get("home") and crowns:
            # Beyond detail_radius_m from home: the tallest crown per thin_m cell (pak size).
            hx, hz = Z.proj.fwd(*Z.cfg["home"])
            far = np.hypot(np.array([t[0] for t in crowns]) - hx, np.array([t[1] for t in crowns]) - hz) \
                > float(Z.cfg["detail_radius_m"])
            tallest = {}
            for i in np.flatnonzero(far):
                cell = (int(crowns[i][0] // thin_m), int(crowns[i][1] // thin_m))
                if cell not in tallest or crowns[i][2] > crowns[tallest[cell]][2]:
                    tallest[cell] = i
            keep = set(tallest.values())
            crowns = [t for i, t in enumerate(crowns) if not far[i] or i in keep]
        report["lidar_crowns"] = {"source": surface.source, "count": len(crowns), "naip": aerial is not None}
        # OSM-mapped trees the canopy model misses (slim palms in planters, young street trees) stay where no
        # crown stands within 3 m; procedural fill does not.
        mapped = [p for p in tree_pts if not p[5]] if Z.cfg.get("lidar_keep_mapped_trees", True) else []
        if mapped and crowns:
            near_crown = shapely.STRtree(shapely.points([t[:2] for t in crowns])).query(
                shapely.points([p[1:3] for p in mapped]), predicate="dwithin", distance=3.0)[0]
            mapped = [p for i, p in enumerate(mapped) if i not in set(near_crown.tolist())]
        report["lidar_crowns"]["mapped_kept"] = len(mapped)
        tree_pts = []
        far_only_m = float(Z.cfg.get("lidar_crown_far_only_m") or 0.0)
        if far_only_m and Z.cfg.get("home"):
            hx, hz = Z.proj.fwd(*Z.cfg["home"])
        for key, (x, z, h, radius, kind) in enumerate(crowns):
            if far_only_m and Z.cfg.get("home") and math.hypot(x - hx, z - hz) > far_only_m:
                # the outer ring of a big private zone: canopy in the far blobs only, no near mesh (pak size)
                tree_pts.append((kind, x, z, h, key, False, {"far_only": True, "blob_w": radius / (0.35 * max(h, 1.0))}))
                continue
            crown_radii[key] = radius
            tree_pts.append((kind, x, z, h, key, False))
        tree_pts += [(k, x, z, h, key + 50000000, False) for k, x, z, h, key, _ in mapped]
        if not Z.cfg.get("_private"):
            report["lidar_crowns"]["detections"] = crowns
    # campus yaml `tree_free` rings (open lawns such as Columbia's South Lawn panels): no procedural tree inside;
    # mapped OSM trees stay (the yaml removes those itself with osm_edits). LiDAR canopy already honours the rings.
    if Z.cfg.get("tree_free") and tree_pts:
        tf_u = unary_union([shapely.Polygon([Z.proj.fwd(lat, lon) for lat, lon in (r["ring"] if isinstance(r, dict) else r)])
                            for r in Z.cfg["tree_free"]])
        drop = shapely.contains_xy(tf_u, [p[1] for p in tree_pts], [p[2] for p in tree_pts])
        tree_pts = [p for p, d in zip(tree_pts, drop) if not (d and p[5])]
    if Z.cfg.get("ocm_trees"):      # Stanford Open Campus Map: its real trees replace ours inside its cover
        import stanford_ocm_trees
        # a strict tree_keep_areas chunk is not thinned to the cap's headroom (White Plaza fell to MIN_ROOM there):
        # only to the dataset's own chunk / hot-view budgets, as under the old 6000 cap; its paint pays (campus_budget)
        tree_cap = lambda ck: 10 ** 6 if getattr(chunks.get(ck), "tree_strict", False) else min(cap, chunk_cap.get(ck, cap))
        tree_pts = stanford_ocm_trees.replace(tree_pts, Z, report, log, cap=tree_cap,
                                              used=lambda ck: chunks[ck].tri_count() if ck in chunks else 0,
                                              exact_room=chunk_room.get, blocked=bld_u)
    # drop trees that stand inside buildings
    inside = shapely.contains_xy(bld_u, [p[1] for p in tree_pts], [p[2] for p in tree_pts])
    nt = collections.Counter()
    WIDTH = collections.defaultdict(lambda: 1.2, {**getattr(trees, "WIDTH_SCALE", {}),       # new kinds
                                                  "broadleaf": 1.25, "conifer": 1.0, "palm": 1.0, "oak": 1.55})
    for (k, x, z, h, key, procedural, *ex), bad in zip(tree_pts, inside):
        if bad:
            continue
        ck = Z.chunk_of(x, z)
        if ck not in chunks:
            continue
        y = float(T.y_at(x, z)) - 0.2
        ex = ex[0] if ex else {}      # per-tree width / tint / far-only / far blob cell (stanford_ocm_trees)
        if ex.get("far_cell"):
            chunks[ck].far_tree_cell = max(getattr(chunks[ck], "far_tree_cell", 0.0), ex["far_cell"])
        if ex.get("far_palm_max") is not None:
            chunks[ck].far_palm_max = ex["far_palm_max"]
        if ex.get("far_only"):
            chunks[ck].tree_pts.append((x, y, z, h, ex["blob_w"], k))
            continue
        measured_crown = key in crown_radii
        if S.suburb and not measured_crown:
            # suburbs use their own species instead of the campus templates
            k = SUBURB_KIND.get((S.house_style, k), k)
        elif CAMPUS_TREES and not measured_crown and k in ("broadleaf", "oak", "conifer"):
            # university zones: the campus's signature species (`trees` in its style profile) replace the
            # generic Stanford templates; mapped conifers stay conifers where the mix has one
            conif = {n: w for n, w in CAMPUS_TREES.items() if n in ("tall_spruce", "spruce", "conifer", "slash_pine", "arborvitae")}
            mix = conif if (k == "conifer" and conif) else CAMPUS_TREES
            k = zone_suburb._pick(mix, stable_rand(int(key) % 2 ** 31, 1)[0])
        width = ex.get("w", WIDTH[k])
        if measured_crown:
            template = trees.templates(k)[key % trees.N_YAW][0]
            unit_radius = float(np.linalg.norm(template[..., [0, 2]], axis=-1).max())
            width = crown_radii[key] / (h * unit_radius)
        P, C = trees.instance(k, x, y, z, h, width, key)
        if ex.get("tint"):
            C = stanford_ocm_trees.tint_abgr(C, ex["tint"])
        if CANOPY_TINT:
            C = canopy_tint_abgr(C, CANOPY_TINT)
        (chunks[ck].trees_proc if procedural else chunks[ck].trees).append(pin_tree(chunks[ck], x, z, (P, C)))
        chunks[ck].tree_pts.append((x, y, z, h, ex.get("blob_w", width), k))
        trunk = prop_colliders.rect(x, z, prop_colliders.TRUNK, prop_colliders.TRUNK, 0)
        prop_colliders.add(chunks, Z, P, ck, trunk, y + h, "tree", report)
        nt[k] += 1
    log(f"trees: {dict(nt)} (wood {n_wood}, oak savanna {n_oak}, campus groves {n_ct}, Palm Drive palms {added_palms})  ({time.time() - t0:.0f}s)")
    if not university and not crown_radii:     # leaf litter under mapped broadleaf trees (droppable decal tier)
        litter = zone_decals.leaf_litter([(k, x, z, h) for (k, x, z, h, _, proc, *ex), bad in zip(tree_pts, inside)
                                          if not bad and not proc and not (ex and ex[0].get("far_only"))],
                                         unary_union([road_free, bld_u]),
                                          suburb=S.suburb)
        litter = zone_decals.cap_by_chunk({"leaf_litter": litter}, Z.cs, chunks, suburb=S.suburb)["leaf_litter"]
        for ck, g in (piece for g0 in litter for piece in zone_decals.split_by_chunk(g0, Z.cs)):
            P_ = T.drape(g, PAINT_LIFT + zone_decals.LIFT["leaf_litter"]) if ck in chunks else ()   # clipped per chunk
            if len(P_):
                C_ = PAL["leaf_litter"][None, None, :] * shade(P_)[:, None, None] \
                    * zone_detail.tint(P_[..., 0], P_[..., 2], 0.10, seed=7)[..., None]
                chunks[ck].paint.append((F.SUB_GROUND, P_, pack_abgr(C_), 1))
        log(f"leaf litter: {len(litter)} patches")

    # ------------------------------------------------------------ street furniture, bikes, hedges, bushes
    prop_buildings = [f for f in polys if "building" in f["tags"] and f["id"] not in removed_ids
                          and not (sub is not None and f["id"] in sub.osm_house_ids)]
    nprops = zone_props.place_all(chunks, Z, T, ways, polys, nodes, free, campus_xy, hard_u,
                                 road_free, bld_u, prop_buildings, univ_u, procedural=not university,
                                 bike_occupancy=(lambda ck: BIKES_HOT if ck in chunk_cap else 0.75) if chunk_cap else None,
                                 structure_xz=structure_xz)
    log(f"props: {dict(nprops)}  ({time.time() - t0:.0f}s)")
    if university:      # street level: campus-style lamps, hedges along the busy walks, raised kerbs (campus_ground)
        roads_ = [p_ for k in ("road", "road_minor") if k in paint_trees for p_ in paint_trees[k][0]]
        lamp_cls = FACADE_CLASS if FACADE_CLASS in campus_ground.LAMP_STYLES else "georgian"
        restyled = campus_ground.restyle_lamps(chunks, lamp_cls)
        street = campus_ground.street_detail(
            chunks, Z, T, ways, nodes, free, campus_xy, unary_union(roads_) if roads_ else None, lamp_cls, zone_props._add,
            hot=lambda x, z: Z.chunk_of(x, z) in hot_chunks or math.hypot(x, z) < 350.0)
        log(f"street detail: {street}, {restyled} OSM lamps restyled ({lamp_cls})")
        report["street_detail"] = street

    # ------------------------------------------------------------ landmark triangles -> chunks by centroid
    P, C, LTX = split_tex(landmark_mesh)
    cen = P.mean(axis=1)
    kx = np.floor(cen[:, 0] / Z.cs).astype(int)
    kz = np.floor(cen[:, 2] / Z.cs).astype(int)
    for ck in set(zip(kx.tolist(), kz.tolist())):
        sel = (kx == ck[0]) & (kz == ck[1])
        if ck in chunks:
            chunks[ck].add(F.SUB_LANDMARK, P[sel], C[sel])
    if LTX is not None:                      # textured landmark surfaces: near-only v2 submeshes
        TP, TC, TUV, TM = LTX
        tk = np.floor(TP.mean(axis=1)[:, [0, 2]] / Z.cs).astype(int)
        for ck in set(map(tuple, tk.tolist())):
            if ck not in chunks:
                continue
            sel = (tk[:, 0] == ck[0]) & (tk[:, 1] == ck[1])
            for mid in np.unique(TM[sel]):
                s2 = sel & (TM == mid)
                chunks[ck].tex.append((F.SUB_LANDMARK, TP[s2], TC[s2], TUV[s2], int(mid)))
    report["landmark_tris"] = int(len(P)) + (len(LTX[0]) if LTX is not None else 0)
    if university:
        report["landmark_tris"] += sum(len(rec["decoration"][0]) for cd in chunks.values()
                                       for rec in cd.bld if "decoration" in rec)

    def split_landmark(P, C, R=None):
        if not len(P):
            return
        cen = P.mean(axis=1)
        if R is not None:       # lit window panes: both triangles go to the chunk of the pane's centre
            cen = np.repeat((cen[0::2] + cen[1::2]) / 2, 2, axis=0)
        kx = np.floor(cen[:, 0] / Z.cs).astype(int)
        kz = np.floor(cen[:, 2] / Z.cs).astype(int)
        for ck in set(zip(kx.tolist(), kz.tolist())):
            if ck in chunks:
                sel = (kx == ck[0]) & (kz == ck[1])
                yield (ck, P[sel], C[sel]) + (() if R is None else (R[sel],))

    NIGHT_POINTS.extend(zone_lights.flood_points(zone_lights.unlit(landmark_lights)[0]))
    landmark_lights.extend(campus_glow)
    floodlights = {ck: (p, c) for ck, p, c in split_landmark(*zone_lights.unlit(landmark_lights))}
    campus_windows = {it[0]: it[1:] for it in split_landmark(*zone_lights.unlit(landmark_windows))}

    # ------------------------------------------------------------ terrain + budget + encode
    blobs, counts, steps = {}, {}, collections.Counter()
    far_counts, far_steps, ground_far_counts = {}, collections.Counter(), {}
    textured_counts = collections.Counter()
    PAINT_TRIS = collections.Counter()
    far_ground = {}
    for ck, (paint_meshes, paint_counts, coarse_ground) in zip(chunks, paint_results, strict=True):
        chunks[ck].paint = paint_meshes
        PAINT_TRIS.update(paint_counts)
        far_ground[ck] = coarse_ground
    stack.close()
    log(f"paint draped: tris by class {dict(PAINT_TRIS.most_common())} ({time.time() - t0:.0f}s)")

    lm_polys = [(p if p.geom_type == "Polygon" else p, t) for poly, t in landmark_cols for p in zone_osm.iter_polygons(poly)]
    lm_tree = shapely.STRtree([p for p, _ in lm_polys]) if lm_polys else None
    # Glow bodies: past the night fog the runtime draws only the glow, so a lit landmark's far body rides along in
    # the emissive overlay as alpha-0 triangles (additively invisible; drawn opaque and night-shaded in the
    # glow-only cells, docs/FORMATS.md). Lit = a landmark or building footprint within 3 m of a glow triangle;
    # glow off every footprint (hero towers built from a dataset) lights the 8 m around it.
    glow_region = None
    glow_P = zone_lights.unlit(landmark_lights)[0]
    if len(glow_P):
        gpts = shapely.points(glow_P.mean(axis=1)[:, [0, 2]])
        fps_ = [p_ for p_, _ in lm_polys] + [shapely.union_all(rec["parts"]) for cd_ in chunks.values()
                                              for rec in cd_.bld if rec.get("parts")]
        fps_ = [f_ for f_ in fps_ if f_ is not None and not f_.is_empty]
        parts_, covered_ = [], np.zeros(len(gpts), bool)
        if fps_:
            pi_, fi_ = shapely.STRtree(fps_).query(gpts, predicate="dwithin", distance=3.0)
            parts_ = [fps_[int(i)].buffer(1.0) for i in np.unique(fi_)]
            covered_[pi_] = True
        if (~covered_).any():
            parts_.append(shapely.union_all(shapely.buffer(gpts[~covered_], 8.0)))
        glow_region = shapely.union_all(parts_)
        shapely.prepare(glow_region)

    def glow_body(lmP, lmC, lm_lod, fixed, bfar=()):
        """(P, C alpha 0) of the chunk's far landmark / building geometry under a lit landmark, or None (campus
        models are building records: their far body is in bfar)."""
        if glow_region is None:
            return None
        src = [(p_.reshape(-1, 3, 3), c_.reshape(-1, 3)) for p_, c_ in list(fixed) + list(bfar) if len(p_)]
        if lm_lod == 0 and len(lmP):
            src.append((lmP, lmC))
        if not src:
            return None
        P_ = np.concatenate([p_ for p_, _ in src])
        C_ = np.concatenate([c_ for _, c_ in src])
        cen_ = P_.mean(axis=1)
        sel_ = shapely.contains_xy(glow_region, cen_[:, 0], cen_[:, 2])
        if not sel_.any():
            return None
        return P_[sel_], (C_[sel_] & np.uint32(0x00FFFFFF)).astype(np.uint32)
    log(f"prop colliders: {report.setdefault('prop_colliders', {})}")
    hero_far, hero_far_fps = {}, None
    for fp_, fm_ in HERO_FAR:             # split each hero far mesh by triangle centroid into its chunks
        P_, C_ = fm_.bake()
        cen_ = P_.mean(axis=1)
        kx_, kz_ = np.floor(cen_[:, 0] / Z.cs).astype(int), np.floor(cen_[:, 2] / Z.cs).astype(int)
        for k_ in set(zip(kx_.tolist(), kz_.tolist())):
            sel_ = (kx_ == k_[0]) & (kz_ == k_[1])
            hero_far.setdefault(k_, []).append((P_[sel_], C_[sel_]))
        hero_far_fps = fp_ if hero_far_fps is None else hero_far_fps.union(fp_)

    def far_geometry(ck, cd, limit=None):
        cx, cz = ck
        lm = cd.parts.get(F.SUB_LANDMARK, [])
        lmP = np.concatenate([p.reshape(-1, 3, 3) for p, _ in lm]) if lm else np.zeros((0, 3, 3))
        lmC = np.concatenate([c.reshape(-1, 3) for _, c in lm]) if lm else np.zeros((0, 3), np.uint32)
        n_lm_tex = sum(len(t_[1]) for t_ in cd.tex if t_[0] == F.SUB_LANDMARK)
        # textured landmark parts are near-only, so such chunks always get the far stand-in
        lm_lod = 0 if (not university and len(lmP) <= zone_far.LANDMARK_LOD0_MAX and not n_lm_tex) else 1
        fixed = []
        if lm_lod == 1 and ck in OCM_FAR:      # dataset stand-ins of the hero landmarks (tools/stanford_ocm.py)
            fixed.extend(OCM_FAR[ck])
        elif lm_lod == 1 and lm_tree is not None:
            cb = Z.chunk_box(cx, cz)
            cols_ = [lm_polys[int(i)] for i in lm_tree.query(cb, predicate="intersects")]
            lt_ = [t for t in cd.tex if t[0] == F.SUB_LANDMARK]
            sP = np.concatenate([lmP] + [t[1] for t in lt_]) if lt_ else lmP
            # textured vertex colours are lit / tile mean (zone_common.Mesh.bake): multiply the mean back in, or the
            # stand-in comes out ~25% brighter and more saturated than the near model (Stanford's orange far roofs)
            sC = np.concatenate([lmC] + [pack_abgr(np.clip(zone_far._abgr_to_rgb(t[2])
                                                           * materials()[int(t[4])]["mean_rgb"], 0, 1))
                                         for t in lt_]) if lt_ else lmC
            if hero_far_fps:          # hero footprints get their dataset far mesh below, not a box
                cols_ = [(p_, t_) for p_, t_ in cols_ if p_.intersection(hero_far_fps).area < 0.5 * p_.area]
            fixed.append(zone_far.landmark_standin(cb, cols_, sP, sC))
        if lm_lod == 1 and ck in hero_far:
            fixed.extend(hero_far[ck])
        gfar = far_ground[ck]
        ground_count = sum(len(P_) for _, P_, _ in gfar)
        budget = far_limit - ground_count if university or lidar_buildings else FAR_CAP
        if limit is not None:
            budget = min(budget, limit - ground_count)
        bfar, tfar, fst = zone_far.fit_far(cd.bld, fixed + cd.far_extra, cd.tree_pts, budget,
                                           min_cell=max(float(Z.cfg.get("far_tree_cell_m") or 0.0),
                                                        getattr(cd, "far_tree_cell", 0.0)),
                                           max_cell=64.0 if university else None,
                                           max_palms=getattr(cd, "far_palm_max", None), canopy_tint=CANOPY_TINT)
        count = ground_count + len(tfar[0]) + sum(len(p) for p, _ in bfar + fixed + cd.far_extra)
        return (lmP, lmC, lm_lod, fixed, gfar, ground_count, bfar, tfar, fst, count)

    campus_far = {ck: far_geometry(ck, cd) for ck, cd in chunks.items()} if university else {}
    dropped_buildings = []
    dropped_chunks = set()
    hidden_ground = unary_union(quad_solid + paint_hidden).buffer(-0.6) if quad_solid or paint_hidden else None
    if hidden_ground is not None:
        shapely.prepare(hidden_ground)
    for (cx, cz), cd in chunks.items():
        V, Cv = T.chunk_mesh(cx, cz, node_abgr)
        if hidden_ground is not None and Z.chunk_box(cx, cz).intersects(hidden_ground):
            # terrain wholly inside the Main Quad's closed ranges (walls down to base, roofs over): never seen
            V3, C3 = V.reshape(-1, 3, 3), Cv.reshape(-1, 3)
            vis = ~shapely.contains_xy(hidden_ground, V3[..., 0], V3[..., 2]).all(axis=1)
            V, Cv = V3[vis].reshape(-1, 3), C3[vis].reshape(-1)
            report.setdefault("terrain_hidden_tris", 0)
            report["terrain_hidden_tris"] += int((~vis).sum())
        if (S.suburb or CAMPUS_LAWN) and tex_here((cx + 0.5) * Z.cs, (cz + 0.5) * Z.cs):
            # suburban lawns are mostly bare terrain: grass detail texture near home (PNCK v2);
            # university zones use their campus lawn material (`ground_materials.lawn`)
            lawn_ = CAMPUS_LAWN or "grass"
            TPg = V.reshape(-1, 3, 3)
            TCg = Cv.reshape(-1, 3)
            rgb_ = np.stack([(TCg >> s_) & 255 for s_ in (0, 8, 16)], -1).astype(np.float64) / 255.0
            rgb_ = np.clip(rgb_ / np.maximum(materials()[lawn_]["mean_rgb"], 0.05), 0, 1)
            cd.tex.insert(0, (F.SUB_TERRAIN, TPg, pack_abgr(rgb_),
                              zone_common.planar_uv(TPg, np.zeros(len(TPg), np.int64), float(materials()[lawn_]["tile_m"])),
                              material_id(lawn_)))
        else:
            cd.parts[F.SUB_TERRAIN].insert(0, (V.reshape(-1, 3, 3), Cv.reshape(-1, 3)))
    campus_fits, near_caps = {}, {}
    if university:
        far_sizes = {ck: geom[-1] for ck, geom in campus_far.items()}
        always_lights = dict(floodlights)      # the glow bodies are always-kept overlay bytes too
        for ck_, geom_ in campus_far.items():
            gb_ = glow_body(geom_[0], geom_[1], geom_[2], geom_[3], geom_[6])
            if gb_ is not None:
                prev_ = always_lights.get(ck_, (np.zeros((0, 3, 3)),))[0]
                always_lights[ck_] = (np.concatenate([prev_.reshape(-1, 3, 3), gb_[0]]),)
        campus_fits, near_caps = fit_campus_chunks(
            chunks, hot_chunks, cap, pak_limit, far_sizes, extra_windows=campus_windows, extra_lights=always_lights,
            repaint=lambda ck: painter.near(ck[0], ck[1], tex_here((ck[0] + 0.5) * Z.cs, (ck[1] + 0.5) * Z.cs), {},
                                            with_decals=False)[0], chunk_cap=chunk_cap)
    for (cx, cz), cd in chunks.items():
        if university:
            actions, dropped = campus_fits[(cx, cz)]
            if dropped:
                dropped_chunks.add((cx, cz))
                dropped_buildings.extend(dropped)
        else:
            cap_ck = min(cap, chunk_cap.get((cx, cz), cap))
            trees_ = list(cd.trees) if (cx, cz) in chunk_room else None
            actions = enforce_budget(cd, cap_ck, lambda: painter.near(
                cx, cz, tex_here((cx + 0.5) * Z.cs, (cz + 0.5) * Z.cs), {}, with_decals=False
            )[0], campus=CAMPUS_TRIM)
            if lidar_buildings and cd.tri_count() > cap_ck:
                for rec in cd.bld:
                    if rec.get("lidar") or "st" not in rec:     # suburb lot houses have no facade levels
                        continue
                    rec["level"] = -2
                    rec["P"], rec["C"], _ = make_building(rec)
                    if cd.tri_count() <= cap_ck:
                        break
                while cd.tri_count() > cap_ck and cd.paint:
                    # Ground paint is optional; keep the terrain and collision-bearing buildings.
                    smallest = min(range(len(cd.paint)), key=lambda i: _paint_area(cd.paint[i]))
                    cd.paint.pop(smallest)
                actions.append("lidar_near_trim")
            if trees_ is not None:
                # the Inner Quad: the hero landmark alone is over the area cap, which left no room for its planter
                # palms; the chunk keeps up to `room` triangles of its mapped trees (in their order) over the cap
                room_ = min(cap, max(cap_ck, cd.tri_count()) + chunk_room[(cx, cz)]) - cd.tri_count()
                kept_ = {id(t) for t in cd.trees}
                for t in trees_:
                    if id(t) not in kept_ and len(t[0]) <= room_:
                        cd.trees.append(t)
                        room_ -= len(t[0])
        steps.update(actions)
    if Z.cfg.get("paint_hides_terrain") and not university:
        # zone `paint_hides_terrain: true` (Stanford, S1 2026-12-10): near terrain triangles wholly under the chunk's
        # opaque ground paint (plazas, courts, paths, parking, roads: draped 0.15 m over that very terrain, near LOD
        # both) are never seen. In the Main Quad they were ~2.8 ms of a 27 ms view (bench_render).
        # Together with the Main Quad's closed ranges (walls down to base): a terrain triangle half under a range,
        # half under the court paving is hidden too.
        hid = 0
        solid_all = unary_union(quad_solid + ([unary_union(paint_hidden).buffer(-0.6)] if paint_hidden else [])) \
            if quad_solid else None
        for (cx, cz), cd in chunks.items():
            terr = cd.parts.get(F.SUB_TERRAIN)
            paint_ = [P_[:, :, [0, 2]] for k_, P_, _, l_ in cd.paint
                      if k_ == F.SUB_GROUND and l_ % PAINT_TEX_LOD != 2 and len(P_)]
            if not terr or not paint_:
                continue
            cover = shapely.union_all(shapely.make_valid(shapely.polygons(np.concatenate(paint_))))
            if solid_all is not None and Z.chunk_box(cx, cz).intersects(solid_all):
                cover = cover.union(solid_all.intersection(Z.chunk_box(cx, cz).buffer(1.0)))
            if cover.is_empty:
                continue
            cover = cover.buffer(-0.02)
            shapely.prepare(cover)
            V_, C_ = terr[0]
            under = shapely.contains(cover, shapely.polygons(V_[:, :, [0, 2]]))
            if under.any():
                terr[0] = (V_[~under], C_[~under])
                hid += int(under.sum())
        report["terrain_under_paint_tris"] = hid
        log(f"terrain under ground paint: {hid} near triangles hidden")
    if dropped_buildings:
        stale = collections.defaultdict(set)
        for rec in dropped_buildings:
            rec["stats"]["budget_dropped"] = True
            for ck in rec.get("roof_chunks", ()):
                chunks[ck].roof_records.pop(id(rec))
            for ck, value in rec["collider_refs"]:
                stale[ck].add(id(value))
                chunks[ck].roof_eaves.pop(id(value), None)
        for ck, ids in stale.items():
            chunks[ck].colliders = [col for col in chunks[ck].colliders if id(col) not in ids]

    if university:
        final_levels = collections.Counter(r["level"] for cd in chunks.values() for r in cd.bld if r.get("facade"))
        log(f"campus facade levels after the budget fit: {dict(sorted(final_levels.items()))}")
        report["facade_levels"] = {str(k): v for k, v in sorted(final_levels.items())}
        report["facade_level0_bays"] = sum(1 for cd in chunks.values() for r in cd.bld      # level 0 with windows
                                           if r.get("facade") and r["level"] == 0 and r.get("bay0"))
    prop_colliders.prune(chunks)
    pending, spare = {}, {}                 # encoded after the lighting bake
    for (cx, cz), cd in chunks.items():
        ck = (cx, cz)
        if university and ck not in dropped_chunks:
            far_meshes = campus_far.pop(ck)
        else:
            limit = campus_far.pop(ck)[-1] if university else None
            far_meshes = far_geometry(ck, cd, limit)
        del far_ground[ck]
        lmP, lmC, lm_lod, fixed, gfar, ground_count, bfar, tfar, fst, _ = far_meshes
        ground_far_counts[ck] = ground_count
        far_steps.update(fst)
        if "blobs_cut" in fst:
            log(f"WARNING far chunk {ck}: tree masses over budget: kept the {len(tfar[0]) // zone_far.BLOB_TRIS} biggest "
                f"for {len(cd.tree_pts)} trees, the smallest dropped")

        def cat(items):
            items = [(p, c) for p, c in items if len(p)]
            if not items:
                return np.zeros((0, 3, 3)), np.zeros((0, 3), np.uint32)
            return (np.concatenate([p.reshape(-1, 3, 3) for p, _ in items]),
                    np.concatenate([c.reshape(-1, 3) for _, c in items]))
        if university:
            # Group far paint into a single submesh per kind to bound the chunk header.
            gfar = [(kind, *cat([(P_, C_) for k, P_, C_ in gfar if k == kind]))
                    for kind in (F.SUB_TERRAIN, F.SUB_GROUND, F.SUB_WATER)]
        building_subs = []
        if university:
            by_material = collections.defaultdict(list)
            plain = list(cd.parts.get(F.SUB_BUILDING, []))
            for rec in cd.bld:
                mask = np.zeros(len(rec["P"]), dtype=bool)
                selected = rec.get("textured_mask")
                if selected is not None:
                    mask[:len(selected)] = selected
                plain.append((rec["P"][~mask], rec["C"][~mask]))
                for material, P, C, uv in rec.get("textured", []):
                    by_material[material].append((P, C, uv))
            building_subs.append((F.SUB_BUILDING, *cat(plain), 1))
            for material, groups in sorted(by_material.items()):
                P, C = cat([(p, c) for p, c, _ in groups])
                uv = np.concatenate([uv for _, _, uv in groups])
                building_subs.append((F.SUB_BUILDING, P, C, 1, material, uv))
                textured_counts[material] += len(P)
        else:
            building_subs.append((F.SUB_BUILDING, *cat(cd.items(F.SUB_BUILDING)), 1))
        subs = [(F.SUB_TERRAIN, *cat(cd.items(F.SUB_TERRAIN)), 1),
                (F.SUB_GROUND, *cat(cd.items(F.SUB_GROUND, 0)), 1),
                (F.SUB_GROUND, *cat(cd.items(F.SUB_GROUND, 1)), 1),
                (F.SUB_WATER, *cat(cd.items(F.SUB_WATER)), 1)] + [(k, P_, C_, 2) for k, P_, C_ in gfar] + building_subs + [
                (F.SUB_BUILDING, *cat(bfar), 2),
                (F.SUB_LANDMARK, lmP, lmC, lm_lod),
                (F.SUB_LANDMARK, *cat(fixed), 2),
                (F.SUB_TREE, *cat(cd.items(F.SUB_TREE)), 1),
                (F.SUB_TREE, *tfar, 2),
                (F.SUB_PROP, *cat(cd.items(F.SUB_PROP)), 1),
                (F.SUB_PROP, *cat(cd.far_extra), 2)]
        lamps = [cd.prop_lights[id(P)] for P, _, _ in cd.props if id(P) in cd.prop_lights]
        windows = [r["night"] for r in cd.bld if "night" in r]
        if (cx, cz) in campus_windows:
            windows.append(campus_windows[(cx, cz)])
        # Use spare near-budget triangles. Retain complete panes instead of truncating a triangle list.
        near_count = cd.tri_count()
        remaining = max(0, (near_caps[(cx, cz)] if university else min(cap, chunk_cap.get((cx, cz), cap))) - near_count)
        light_items, window_items = list(cd.night_extra), []
        for it in lamps + windows:
            if len(it[0]) <= remaining:
                (window_items if len(it) > 2 else light_items).append(it)
                remaining -= len(it[0])
        if light_items:
            subs.append((F.SUB_EMISSIVE, *cat(light_items), 1))
        if window_items:   # ranked: the runtime draws a prefix of each cell late at night
            subs.append((F.SUB_WINDOW, *zone_lights.sort_windows(window_items), 1))
        for P_, _ in lamps:     # every surviving lamp prop gets a light pool, whatever the overlay budget
            head = P_.reshape(-1, 3).mean(axis=0)
            NIGHT_POINTS.append(zone_lights.light_point("street", head[0], head[1], head[2],
                                                        float(T.y_at(head[0], head[2])) + PAINT_LIFT))
        if (cx, cz) in floodlights:   # lod 0: lit dials and washes read past near_m (a campus tower's are lod 1
            subs.append((F.SUB_EMISSIVE, *floodlights[(cx, cz)], 0))   # otherwise: gone beyond ~90 m)
        gbody = glow_body(lmP, lmC, lm_lod, fixed, bfar)
        if gbody is not None:
            subs.append((F.SUB_EMISSIVE, *gbody, 0))
            report["glow_body_tris"] = report.get("glow_body_tris", 0) + len(gbody[0])
        counts[(cx, cz)] = near_count
        far_counts[(cx, cz)] = sum(len(sm[1]) for sm in subs if sm[3] == 2) - ground_far_counts[(cx, cz)]
        if university or lidar_buildings:
            near_limit = near_caps[(cx, cz)] if university else min(cap, chunk_cap.get((cx, cz), cap))
            if near_count > near_limit or far_counts[(cx, cz)] + ground_count > far_limit:
                raise ValueError(f"{zone_id} chunk {(cx, cz)} exceeds its triangle budget "
                                 f"(near {near_count}/{near_limit}, far {far_counts[(cx, cz)] + ground_count}/{far_limit})")
        tex = []                                     # PNCK v2 textured near submeshes (kind, P, C, UV, material)
        for k_, P_, C_, l_ in cd.paint:
            if l_ >= PAINT_TEX_LOD and len(P_):
                tex.append((k_, P_, C_, zone_common.planar_uv(P_, np.zeros(len(P_), np.int64),
                                                              float(materials()[l_ // PAINT_TEX_LOD]["tile_m"])),
                            l_ // PAINT_TEX_LOD))
        tex += cd.tex
        lidar_materials = collections.defaultdict(list)
        for r_ in cd.bld:
            if r_.get("T"):
                TP, TC, TUV, TM = r_["T"]
                for mid in np.unique(TM):
                    sel = TM == mid
                    if lidar_buildings and mid in cache_buildings.MATERIALS:
                        lidar_materials[int(mid)].append((TP[sel], TC[sel], TUV[sel]))
                    else:
                        tex.append((F.SUB_BUILDING, TP[sel], TC[sel], TUV[sel], int(mid)))
        for mid, groups in sorted(lidar_materials.items()):
            tex.append((F.SUB_BUILDING, *(np.concatenate(a) for a in zip(*groups)), mid))
        roof_records = [r for records in cd.roof_records.values() for r in records]
        roof_rings = [(i, cd.roof_eaves[id(col)]) for i, col in enumerate(cd.colliders) if id(col) in cd.roof_eaves]
        has_roof = bool(roof_records or roof_rings)
        key = F.chunk_key(cx, cz)
        if has_roof:
            blobs[(*key[:2], F.ROOF_KEY)] = roof_colliders.encode(roof_records, roof_rings)
        pending[key] = (cx, cz, subs, cd.colliders + [(r, t) for r, t, *_ in cd.prop_cols], tex,
                        F.ROOF_MINOR if has_roof else 0)
        spare[key] = remaining
    bake_cfg = zone_bake.config(Z.cfg)          # S3 baked AO + sun shadows on the finished chunks (opt-in per zone)
    if bake_cfg is not None:
        report["baked_lighting"] = zone_bake.Baker(bake_cfg, log=log).run(
            {k: (v[2], v[4]) for k, v in pending.items()}, spare, T, Z.cs, jobs=max(1, jobs))
    for key, (cx, cz, subs, cols, tex, minor) in pending.items():
        blobs[key] = F.encode_chunk_np(cx, cz, subs, cols, textured=tex, collider_minor=minor)
    pending.clear()
    if UV_WIDE:
        log(f"textures: triangles too wide for int16 UVs drawn plain, by material: {dict(sorted(UV_WIDE.items()))}")
        report["uv_wide_plain"] = {str(k): v for k, v in sorted(UV_WIDE.items())}
    pak = os.path.join(Z.out_dir, "chunks.pak")
    index_padding = (-20 * len(blobs)) % 16
    pak_bytes = 16 + 20 * len(blobs) + index_padding + sum(len(b) + (-len(b)) % 16 for b in blobs.values())
    if blobs:
        pak_bytes -= (-len(blobs[max(blobs)])) % 16
    if pak_limit is not None and pak_bytes > pak_limit:
        raise ValueError(f"{zone_id} chunk pack needs {pak_bytes:,} bytes; allowance is {pak_limit:,}")
    F.write_pak(pak, F.PAK_KIND_CHUNKS, blobs)
    hfp = os.path.join(Z.out_dir, "height.bin")
    F.write_heightfield(hfp, T.x0, T.z0, T.cell, T.nx, T.nz, T.hf.ravel().tolist())
    log(f"encoded ({time.time() - t0:.0f}s)")

    # ------------------------------------------------------------ zone.json
    spawn = list(Z.cfg.get("default_spawn", [0, 0, 0]))
    home_ll = None
    if university:
        water = unary_union([p for key in WATER_KINDS if key in paint_trees for p in paint_trees[key][0]])
        point = university_spawn(Z, ways, bld_u, water)
        spawn = [point.x, point.y, 0]
        home_ll = [float(v) for v in Z.proj.inv(point.x, point.y)]
    if sub is not None and sub.home is not None:
        h = sub.home
        spawn = [round(h["spawn_x"], 1), round(h["spawn_z"], 1), h["spawn_yaw"]]
        lat, lon = Z.proj.inv(h["front_x"], h["front_z"])
        home_ll = [round(float(lat), 7), round(float(lon), 7)]
        report["home"] = {"house_xz": [round(h["x"], 1), round(h["z"], 1)], "front_xz": [round(h["front_x"], 1), round(h["front_z"], 1)],
                          "osm_id": h["osm_id"], "street_way": h["street_way"]}
    # regions.yaml's spawn must be walkable; otherwise fall back to the Quad courtyard / origin
    def walkable(x, z):
        ck = Z.chunk_of(x, z)
        if ck not in chunks:
            return False
        return not any(len(r) >= 3 and Polygon(r).buffer(1.5).contains(Point(x, z)) for r, _ in chunks[ck].colliders)
    cands = [] if university else [tuple(spawn[:2])] + ([(round(court.centroid.x, 1), round(court.centroid.y, 1))] if court is not None else []) + [(0.0, 0.0)]
    for x, z in cands:
        if walkable(x, z):
            if (x, z) != tuple(spawn[:2]):
                log(f"NOTE: default_spawn {spawn[:2]} is inside a building; using {[x, z]}")
            spawn = [x, z, spawn[2]]
            break
    else:
        if lidar_buildings:
            water = unary_union([p for key in WATER_KINDS if key in paint_trees for p in paint_trees[key][0]])
            point = university_spawn(Z, ways, bld_u, water)
            spawn = [point.x, point.y, spawn[2]]
    if university or (len(Z.cfg.get("default_spawn", [])) < 3 and (sub is None or sub.home is None)):
        # face open space: the yaw with the longest free sightline (spawn_view), not a wall
        import spawn_view
        sx, sz = spawn[0], spawn[1]
        obst = [Polygon(r) for cd in chunks.values() for r, *_ in list(cd.colliders) + list(getattr(cd, "prop_cols", []))
                if len(r) >= 3 and Polygon(r).distance(Point(sx, sz)) < 220]
        yaw, free = spawn_view.sight_yaw(sx, sz, [g if g.is_valid else g.buffer(0) for g in obst])
        spawn = [spawn[0], spawn[1], yaw]
        log(f"spawn yaw {yaw:.0f} (free sightline {free:.0f} m)")
    report["default_spawn"] = spawn
    import zone_vehicles
    vehicles = zone_vehicles.validate_placements(Z, chunks, vehicles, log)
    vehicles += zone_vehicles.public_vehicles(Z, T, chunks, ways, spawn, university, vehicles, log, zone_id,
                                              home_xz=tuple(spawn[:2]) if university else None)
    report["vehicles"] = vehicles
    zj = {
        "id": zone_id, "name": Z.cfg.get("name", zone_id), "format": 1,
        "origin": [Z.proj.lat0, Z.proj.lon0], "y_ref_m": round(T.y_ref, 2),
        "terrain_mesh_m": T.mc, "paint_lift_m": PAINT_LIFT,      # the app stands on the drawn surface
        "polygon": Z.cfg["polygon"],
        "chunk_size": int(Z.cs), "chunk_range": list(Z.chunk_range),
        "pak": "chunks.pak", "height": "height.bin",
        "sky_rgb": S.sky, "fog_rgb": S.fog, "fog_start": S.fog_range[0], "fog_end": S.fog_range[1],
        "default_spawn": spawn,
        "attribution": "© OpenStreetMap contributors (ODbL); elevation: USGS 3DEP (public domain)",
        "style": S.name,
    }
    if vehicles:
        zj["vehicles"] = vehicles
    if report.get("hoops"):
        zj["hoops"] = report["hoops"]       # [x, ground y, z, yaw]: pole foot, backboard facing yaw
    if lidar_buildings:
        zj.update(tri_cap=cap, far_cap=far_limit)
    for k in ("listed", "travel_only"):
        if k in Z.cfg:
            zj[k] = bool(Z.cfg[k])
    for k in ("region", "airport", "category", "where", "airport_ll"):
        if Z.cfg.get(k):
            zj[k] = Z.cfg[k]
    if home_ll is not None:
        zj["home"] = home_ll
    elif Z.cfg.get("home"):
        zj["home"] = list(Z.cfg["home"])
    if getattr(dem, "source", None):
        zj["attribution"] = f"© OpenStreetMap contributors (ODbL); elevation: {dem.source}"
    if university:
        zj.update(Z.cfg["atmosphere"])
        if lidar is not None:
            zj["attribution"] += "; USGS 3DEP surface heights (public domain)"
        import campus_sources                    # arrival toast + START > About/Credits (docs/FORMATS.md)
        zj["credits"] = campus_sources.credits(Z.cfg, zj["attribution"])
    report["ocm_layers"] = ocm_layers(Z.cfg, buildings=OCM is not None)
    if report["ocm_layers"]:                    # ODbL: the dataset credit on load and the licence with the data
        import stanford_ocm
        zj["attribution"] = stanford_ocm.CREDIT + " Elevation: USGS 3DEP (public domain)."
        zj["credits"] = stanford_ocm.credits()
        stanford_ocm.write_notice(Z.out_dir)
    with open(os.path.join(Z.out_dir, "zone.json"), "w") as f:
        json.dump(zj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    glow = Z.cfg.get("night_glow") or {}
    report["night_lights"] = zone_lights.write_lights(os.path.join(Z.out_dir, "lights.bin"), NIGHT_POINTS,
                                                      glow.get("azimuth", -1), glow.get("strength", 0.35))
    log(f"night lights: {report['night_lights']} points")

    source_record = os.path.join(Z.out_dir, zone_osm.SOURCE_RECORD)
    if osm_source is not None:
        with open(source_record, "w", encoding="utf-8") as f:
            json.dump({"path": os.path.abspath(osm_source), "bbox": Z.cfg["bbox"]}, f)
    elif os.path.exists(source_record):
        os.unlink(source_record)
    if osm_source is not None:          # ambient walkers/cyclists path network (tools/zone_nav.py, FORMATS.md nav.bin)
        import zone_nav
        zone_nav.build(zone_id, Z.out_dir, log=log)
        try:                            # swimmable water (tools/zone_water.py, FORMATS.md water.bin)
            import zone_water
            report["water"] = {k: v for k, v in zone_water.build(zone_id, Z.out_dir, log=log).items()
                               if k in ("bodies", "chunks", "bytes", "kinds")}
        except Exception as e:          # gameplay extra: never fail a zone build on it
            log(f"WARNING: water.bin not written: {e}")
        try:                            # ambient life points (tools/zone_ambient.py, FORMATS.md ambient.json)
            import zone_ambient
            zone_ambient.build(zone_id, Z.out_dir, suburb=zone_ambient.suburb_of(Z, sub), log=log)
        except Exception as e:          # decoration only: never fail a zone build on it
            log(f"WARNING: ambient.json not written: {e}")

    # ------------------------------------------------------------ report
    vals = np.array(list(counts.values()))
    bins = [0, 600, 1000, 2000, 3000, 4000, 5000, 6000, 8000, 10 ** 9]
    hist, _ = np.histogram(vals, bins=bins)
    ncol = sum(len(cd.colliders) for cd in chunks.values())
    ntop = sum(1 for cd in chunks.values() for _, t in cd.colliders if round(t * 10) != 0)
    report.update({
        "chunks": len(counts), "tris_total": int(vals.sum()), "tris_avg": round(float(vals.mean()), 1),
        "tris_max": int(vals.max()), "tris_max_chunk": list(max(counts, key=counts.get)),
        "chunks_over_4k": int((vals > 4000).sum()),
        "histogram": {f"{bins[i]}-{bins[i + 1] - 1 if bins[i + 1] < 10 ** 9 else 'inf'}": int(h) for i, h in enumerate(hist)},
        "budget_steps": dict(steps), "pak_bytes": os.path.getsize(pak), "height_bytes": os.path.getsize(hfp),
        "colliders": ncol, "colliders_with_top": ntop,
        "y_ref_m": round(T.y_ref, 2), "buildings": nb, "building_height_sources": dict(hsrc), "trees": dict(nt),
        "props": dict(nprops), "seconds": round(time.time() - t0, 1),
        "far_total": int(sum(far_counts.values())), "far_avg": round(float(np.mean(list(far_counts.values()))), 1),
        "far_max": int(max(far_counts.values())), "far_steps": dict(far_steps), "tri_cap": cap,
        "far_ground_avg": round(float(np.mean(list(ground_far_counts.values()))), 1),
        "far_ground_max": int(max(ground_far_counts.values())),
        "far_view_max": max(far_counts[ck] + ground_far_counts[ck] for ck in chunks),
    })
    report["ground_fit"] = GROUND_FIT.check(log)
    import zone_skyline                 # hero skyline past the fog (tools/zone_skyline.py, FORMATS.md skyline.bin)
    report["skyline"] = zone_skyline.write(Z.out_dir, zone_id, report, log=log, cfg=Z.cfg)
    if university:
        from walkability import analyze
        report["style_profile"] = Z.cfg.get("style_profile")
        report["building_heights"] = building_stats
        report["textured_triangles"] = dict(textured_counts)
        report["mapped_surface_triangles"] = dict(PAINT_TRIS)
        report["walkability"] = analyze(zone_id, Z.out_dir, paths=paths)
    if out_dir is None:
        os.makedirs(os.path.join(HERE, "cache"), exist_ok=True)
        with open(os.path.join(Z.out_dir, "report.json") if Z.dev else os.path.join(HERE, "cache", f"zone_{zone_id}_report.json"), "w") as f:
            json.dump(report, f, indent=1)
    log(json.dumps({k: report[k] for k in ("chunks", "tris_total", "tris_avg", "tris_max", "tris_max_chunk", "chunks_over_4k",
                                           "histogram", "budget_steps", "colliders", "colliders_with_top",
                                           "pak_bytes", "height_bytes", "far_avg", "far_max", "far_steps",
                                           "far_ground_avg", "far_ground_max")}, indent=1))
    if report["tris_avg"] > TRI_TARGET_AVG:
        log(f"WARNING: average {report['tris_avg']} tris/chunk exceeds target {TRI_TARGET_AVG}")
    assert report["tris_max"] <= max(cap, TRI_CAP if S.campus else cap), "chunk over hard triangle cap"
    assert report["far_max"] <= FAR_CAP, "chunk over far cap"
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zone", default="stanford")
    ap.add_argument("--jobs", type=positive_jobs, default=DEFAULT_JOBS, help="maximum build processes (default %(default)s)")
    a = ap.parse_args()
    build(a.zone, jobs=a.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
