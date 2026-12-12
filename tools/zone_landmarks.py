"""Extra campus landmarks for the 3D zone (original procedural models in tools/models/).

    from zone_landmarks import build_extra_landmarks
    for lm in build_extra_landmarks(polys, T, proj): ...

Each landmark is placed from its real OSM footprint/position and replaces the plain OSM
extrusion of the buildings listed in its "remove_ids". Returned dicts:
    key          short name ("green_library", ...)
    remove_ids   set of OSM building ids whose generic extrusion this landmark replaces
    mesh         zone_common.Mesh in zone coordinates (unbaked)
    colliders    [(shapely Polygon in xz, top_m), ...]; top_m is the walkable roof height in metres
                 relative to y_ref: for hip roofs the plan-area-weighted mean height of the roof
                 surface inside the footprint (facade.roof_mean), the slab for flat roofs, the rim
                 walkway for the stadium, the plinth/slab top for sculptures, the rim for fountains. Polygons may have holes (split them with
                 zone_buildings.collider_rings).
    report       {"x", "z", "lat", "lon", "tris", "osm_id", "top_m"}
    hide_terrain (optional) polygons whose terrain the model replaces (culled by the zone build)
    far          (optional) (footprint, Mesh): the far stand-in, instead of a box over the colliders
Missing OSM features are skipped with a note; this never raises for absent data.
"""
import math

from shapely.geometry import Point, Polygon

from zone_common import Mesh, hexrgb, stable_rand
from models import cantor, clocktower, facade, fountain, serra, stadium, stanford_minor

# key: (osm id, name used as a fallback lookup)
LANDMARK_OSM = {
    "green_library_bing": (232805680, "Bing Wing"),
    "green_library_east": (232805660, "East Wing"),
    "stanford_stadium": (18564360, "Stanford Stadium"),
    "cantor_arts_center": (12236339, "Cantor Arts Center"),
    "rodin_garden": (31711449, "Rodin Sculpture Garden"),
    "the_claw": (9704740, "White Memorial Fountain"),
    "tanner_fountain": (31706081, "Tanner Fountain"),
    "red_hoop_fountain": (676399051, "Shumway Fountain"),     # the Red Hoop Fountain by Green Library (walk-QA)
    "tresidder": (26252222, "Tresidder Memorial Union"),
    "gates": (232841885, "Gates Computer Science"),
    "huang": (81794792, "Huang Engineering Center"),
    "packard": (232841933, "Packard"),
    "spilker": (81794794, "Spilker Engineering and Applied Sciences"),
    "allen": (86355804, "Paul G. Allen"),
    "hewlett": (232841892, "Hewlett Teaching Center"),
    "shriram": (307364465, "Shriram Center for Bioengineering & Chemical Engineering"),
}
# smaller Stanford landmarks (models/stanford_minor.py)
MINOR_OSM = {
    "sunken_diamond": (26250575, "Sunken Diamond"),
    "sunken_diamond_stadium": (232715628, "Sunken Diamond Stadium"),
    "frost_amphitheater": (26250717, "Frost Amphitheatre"),
    "bing_concert_hall": (205182889, "Bing Concert Hall"),
    "stanford_mausoleum": (232715721, "Stanford Mausoleum"),
}
ENG_QUAD = (9701585, "Science and Engineering Quad")
WHITE_PLAZA = (9704737, "White Memorial Plaza")
LOMITA_FALLBACK = (40.0, -610.0)      # a point on Lomita Drive east of the Cantor (zone xz)

# Footprint buildings: key -> parameters for facade.footprint_building
# eave = wall height above ground (m); arcade = ground-floor arcade on the edge facing the Eng Quad
TERRACOTTA = hexrgb("#C98F6A")
BUILDINGS = {
    "green_library_bing": dict(eave=15.0, floors=3, windows="arch", bay=4.2, win_w=1.7, arcade_to="lasuen", wall=facade.SANDSTONE,
                               win_col=hexrgb("#6E6C66")),
    "green_library_east": dict(eave=15.0, floors=4, windows="grid", bay=3.6, wall=hexrgb("#D4BE9A")),
    "gates": dict(eave=19.0, floors=5, windows="grid", bay=3.2, arcade_to="engquad", wall=hexrgb("#D6BF98")),
    "huang": dict(eave=16.0, floors=4, windows="grid", bay=3.4, arcade_to="engquad", wall=hexrgb("#DCC6A2")),
    "packard": dict(eave=13.0, floors=3, windows="grid", bay=3.4, wall=hexrgb("#D2BB95")),
    "spilker": dict(eave=13.0, floors=3, windows="grid", bay=3.0, arcade_to="engquad", wall=hexrgb("#DAC29C")),
    "allen": dict(eave=16.0, floors=4, windows="grid", bay=3.4, wall=TERRACOTTA * 0.35 + facade.SANDSTONE * 0.65),
    "hewlett": dict(eave=8.5, floors=2, windows="band", roof="flat", wall=facade.CONCRETE, roof_col=facade.FLAT_ROOF),
    "shriram": dict(eave=14.0, floors=3, windows="grid", bay=3.4, arcade_to="engquad", wall=hexrgb("#D8C09A")),
}


def _log(*a):
    print("landmarks:", *a, flush=True)


def _find(polys, osm_id, name):
    for f in polys:
        if f["id"] == osm_id:
            return f
    for f in polys:
        if f["tags"].get("name") == name:
            return f
    return None


def _main_poly(g):
    if g.geom_type == "Polygon":
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]
    return max(parts, key=lambda p: p.area) if parts else None


def _report(proj, x, z, mesh, osm_id, top):
    lat, lon = proj.inv(x, z)
    return {"x": round(float(x), 2), "z": round(float(z), 2), "lat": float(lat), "lon": float(lon),
            "tris": len(mesh), "osm_id": osm_id, "top_m": round(float(top), 2)}


def _footprint_landmark(key, f, T, proj, targets):
    p = BUILDINGS[key]
    g = _main_poly(f["xz"])
    if g is None or g.area < 20:
        return None
    g = g.simplify(0.4, preserve_topology=True)
    base = T.min_under(g) - 0.4
    eave = base + 0.4 + p["eave"]
    jitter = 0.97 + 0.06 * stable_rand(f["id"], 1)[0]
    arc = set()
    if p.get("arcade_to") in targets:
        arc = facade.edges_facing(g, targets[p["arcade_to"]], min_len=14.0)
    mesh, walk = facade.footprint_building(
        g, base, eave, wall=p["wall"] * jitter, roof_col=p.get("roof_col", facade.TILE * (0.96 + 0.06 * jitter - 0.03)),
        roof=p.get("roof", "hip"), floors=p["floors"], windows=p["windows"], bay=p.get("bay", 3.4),
        win_w=p.get("win_w", 1.4), win_col=p.get("win_col", facade.GLASS), arcade_edges=arc, ground_y=T.y_at)
    c = g.centroid
    return {"key": key, "remove_ids": {f["id"]}, "mesh": mesh, "colliders": [(g, walk)],
            "report": _report(proj, c.x, c.y, mesh, f["id"], walk)}


def _tresidder(f, T, proj, plaza_xz):
    g = _main_poly(f["xz"]).simplify(0.4, preserve_topology=True)
    base = T.min_under(g) - 0.4
    gy = base + 0.4
    eave = gy + 9.0
    mesh, _ = facade.footprint_building(g, base, eave, wall=hexrgb("#E2D6C0"), roof_col=facade.FLAT_ROOF, roof="flat",
                                        floors=2, windows="band", win_col=facade.GLASS_LIGHT, trim=hexrgb("#F0E8D8"),
                                        ground_y=T.y_at)
    e = facade.edges_facing(g, plaza_xz, min_len=15.0)
    if e:   # terrace canopy over the patio, on slim columns
        a, b, L, u, n = facade.edge_info(g, next(iter(e)))
        depth, y = 4.5, gy + 4.3

        def P(s, d, yy):
            return (a[0] + u[0] * s + n[0] * d, yy, a[1] + u[1] * s + n[1] * d)
        slab = hexrgb("#ECE4D4")
        mesh.quad(P(0.5, 0, y + 0.45), P(L - 0.5, 0, y + 0.45), P(L - 0.5, depth, y + 0.45), P(0.5, depth, y + 0.45), slab, out=(0, 1, 0))
        mesh.quad(P(0.5, 0, y), P(L - 0.5, 0, y), P(L - 0.5, depth, y), P(0.5, depth, y), slab * 0.8, out=(0, -1, 0))
        mesh.quad(P(0.5, depth, y), P(L - 0.5, depth, y), P(L - 0.5, depth, y + 0.45), P(0.5, depth, y + 0.45), slab, out=(n[0], 0, n[1]))
        from models.prims import box
        ncol = max(2, int(L // 7))
        for k in range(ncol + 1):
            x, _, z = P(0.8 + (L - 1.6) * k / ncol, depth - 0.4, 0)
            box(mesh, x, z, 0.35, 0.35, gy - 0.3, y, slab, top=False)
    c = g.centroid
    return {"key": "tresidder", "remove_ids": {f["id"]}, "mesh": mesh, "colliders": [(g, eave)],
            "report": _report(proj, c.x, c.y, mesh, f["id"], eave)}


def _minor_landmarks(polys, T, proj):
    """Sunken Diamond, Frost Amphitheater, Bing Concert Hall and the Mausoleum, when their OSM
    outlines are in the data (quietly absent elsewhere)."""
    f = {k: _find(polys, oid, name) for k, (oid, name) in MINOR_OSM.items()}
    f = {k: v for k, v in f.items() if v is not None and v.get("xz") is not None and not v["xz"].is_empty}
    out = []

    def add(key, fn, remove, at=None):
        try:
            mesh, cols, top = fn()
        except Exception as ex:      # never break the zone build over one model
            _log(f"NOTE: {key} failed: {ex}")
            return
        ref = f[at or key]
        c = ref["xz"].centroid
        out.append({"key": key, "remove_ids": remove, "mesh": mesh, "colliders": cols,
                    "report": _report(proj, c.x, c.y, mesh, ref["id"], top)})
    if "sunken_diamond" in f and "sunken_diamond_stadium" in f:
        st = f["sunken_diamond_stadium"]
        sg = _main_poly(st["xz"])
        # the grandstand OSM draws as a building=stadium block behind home plate: our tiers replace it
        stands = {p["id"] for p in polys if p["tags"].get("building") in ("stadium", "grandstand")
                  and p.get("xz") is not None and not p["xz"].is_empty and sg.buffer(5.0).contains(p["xz"].centroid)}
        add("sunken_diamond", lambda: stanford_minor.sunken_diamond(_main_poly(f["sunken_diamond"]["xz"]), sg, T),
            stands, at="sunken_diamond_stadium")
    if "frost_amphitheater" in f:
        fr = _main_poly(f["frost_amphitheater"]["xz"])
        # the stage canopy OSM maps as building=roof inside the bowl: our grey canopy takes its outline (and
        # replaces it: its dataset model drew a low brown slab there, r20)
        roofs = sorted((p for p in polys if p["tags"].get("building") == "roof" and p.get("xz") is not None
                        and not p["xz"].is_empty and fr.contains(p["xz"].centroid)), key=lambda p: -p["xz"].area)
        canopy = _main_poly(roofs[0]["xz"]) if roofs and roofs[0]["xz"].area >= 150.0 else None
        add("frost_amphitheater", lambda: stanford_minor.frost(fr, T, roof=canopy),
            {roofs[0]["id"]} if canopy is not None else set())
    if "bing_concert_hall" in f:
        b = f["bing_concert_hall"]
        add("bing_concert_hall", lambda: stanford_minor.bing_concert(_main_poly(b["xz"]), T), {b["id"]})
    if "stanford_mausoleum" in f:
        mz = f["stanford_mausoleum"]
        add("stanford_mausoleum", lambda: stanford_minor.mausoleum(_main_poly(mz["xz"]), T), {mz["id"]})
    return out


def build_extra_landmarks(polys, T, proj, nodes=None):
    out = []
    arts = []
    for nd in nodes or []:
        t = nd.get("tags", {})
        if t.get("tourism") == "artwork" and t.get("name"):
            x, z = proj.fwd(nd["lat"], nd["lon"])
            arts.append((float(x), float(z), t["name"]))
    feats = {}
    for key, (oid, name) in LANDMARK_OSM.items():
        f = _find(polys, oid, name)
        if f is None or f.get("xz") is None or f["xz"].is_empty:
            _log(f"NOTE: {key} ({oid} '{name}') not in OSM data; skipped")
            continue
        if f["id"] != oid:
            _log(f"NOTE: {key} found by name as {f['id']} (expected {oid})")
        feats[key] = f
    eq = _find(polys, *ENG_QUAD)
    wp = _find(polys, *WHITE_PLAZA)
    targets = {"engquad": (eq["xz"].centroid.x, eq["xz"].centroid.y) if eq is not None else (-380.0, -110.0)}
    if "green_library_bing" in feats:
        b = feats["green_library_bing"]["xz"].centroid
        targets["lasuen"] = (b.x - 80.0, b.y)          # Lasuen Mall runs N-S along the west side
    for key in BUILDINGS:
        if key in feats:
            try:
                lm = _footprint_landmark(key, feats[key], T, proj, targets)
            except Exception as ex:      # never break the zone build over one model
                _log(f"NOTE: {key} failed: {ex}")
                lm = None
            if lm:
                out.append(lm)
    if "tresidder" in feats:
        plaza = (wp["xz"].centroid.x, wp["xz"].centroid.y) if wp is not None else (55.0, 290.0)
        out.append(_tresidder(feats["tresidder"], T, proj, plaza))
    if "stanford_stadium" in feats:
        f = feats["stanford_stadium"]
        g = _main_poly(f["xz"])
        outer, hole = stadium.bowl_footprint(g)
        field_y = float(T.y_at(hole.centroid.x, hole.centroid.y))
        mesh, rim = stadium.build(g, field_y, T.y_at)
        ring = Polygon(outer.exterior.coords, [hole.exterior.coords])
        # the bowl is sunk into the DEM's berm: the terrain just outside the outer wall stands up to ~6 m above
        # the rim, so a collider topped at the rim was a walkable lid over the stands (walk QA 2026-12-09).
        # Top it a wall's height above the highest ground around it: the field stays closed.
        edge = outer.buffer(1.0).exterior
        berm = max(float(T.y_at(*edge.interpolate(s).coords[0])) for s in range(0, int(edge.length), 2))
        top = max(rim, berm + 3.0)
        out.append({"key": "stanford_stadium", "remove_ids": {f["id"]}, "mesh": mesh, "colliders": [(ring, top)],
                    "hide_terrain": [stadium.hidden_ring(g)],
                    "far": (outer, stadium.build(g, field_y, T.y_at, far=True)[0]),
                    "report": _report(proj, hole.centroid.x, hole.centroid.y, mesh, f["id"], rim)})
    if "cantor_arts_center" in feats:
        f = feats["cantor_arts_center"]
        g = _main_poly(f["xz"])
        base = T.min_under(Polygon(g.exterior)) - 0.4
        mesh, eave = cantor.build_cantor(g, base, LOMITA_FALLBACK)
        c = g.centroid
        out.append({"key": "cantor_arts_center", "remove_ids": {f["id"]}, "mesh": mesh, "colliders": [(g, eave)],
                    "report": _report(proj, c.x, c.y, mesh, f["id"], eave)})
    if "rodin_garden" in feats:
        f = feats["rodin_garden"]
        g = _main_poly(f["xz"])
        cc = feats["cantor_arts_center"]["xz"].centroid if "cantor_arts_center" in feats else g.centroid
        inside = [a for a in arts if g.buffer(1.0).contains(Point(a[0], a[1]))]
        mesh, cols = cantor.build_rodin(g, T.y_at, (cc.x, cc.y), inside)
        c = g.centroid
        out.append({"key": "rodin_garden", "remove_ids": set(), "mesh": mesh, "colliders": cols,
                    "report": _report(proj, c.x, c.y, mesh, f["id"], max(t for _, t in cols) if cols else 0.0)})
    burghers = [a for a in arts if a[2] == "The Burghers of Calais"]
    if burghers:
        x, z, _ = burghers[0]
        mq = _find(polys, 35820, "Main Quad")
        yaw = 0.0
        if mq is not None:              # square to the Quad (its long axis)
            r = list(_main_poly(mq["xz"]).minimum_rotated_rectangle.exterior.coords)
            e = max(((r[i], r[i + 1]) for i in range(4)), key=lambda ab: math.dist(ab[0], ab[1]))
            yaw = math.atan2(e[1][1] - e[0][1], e[1][0] - e[0][0])
        mesh, col = cantor.build_burghers(x, z, T.y_at, yaw)
        out.append({"key": "burghers_of_calais", "remove_ids": set(), "mesh": mesh, "colliders": [col],
                    "report": _report(proj, x, z, mesh, 5648594207, col[1])})
    cantor_f = feats.get("cantor_arts_center")
    sequence = [a for a in arts if a[2] == "Sequence" and cantor_f is not None
                and cantor_f["xz"].distance(Point(a[0], a[1])) < 150.0]
    if sequence:                        # Richard Serra's steel spirals on the Cantor's north lawn (r21 view 101b)
        x, z, _ = sequence[0]
        mesh, cols = serra.build(x, z, T.y_at, yaw=0.0)
        out.append({"key": "serra_sequence", "remove_ids": set(), "mesh": mesh, "colliders": cols,
                    "report": _report(proj, x, z, mesh, 8363994411, max(t for _, t in cols))})
    if cantor_f is not None:            # the dataset Cantor's rotunda and gallery octagons (build_zone: only then)
        g = _main_poly(cantor_f["xz"])
        mesh, cols = cantor.build_drums(g, T, proj)
        c = g.centroid
        out.append({"key": "cantor_drums", "remove_ids": set(), "mesh": mesh, "colliders": cols,
                    "report": _report(proj, c.x, c.y, mesh, cantor_f["id"], max(t for _, t in cols))})
    for nd in nodes or []:
        t = nd.get("tags", {})
        if t.get("amenity") == "clock" and t.get("support") == "tower":
            x, z = (float(v) for v in proj.fwd(nd["lat"], nd["lon"]))
            gy = float(T.y_at(x, z))
            mesh = clocktower.build().transformed(yaw_deg=8.0, tx=x, ty=gy, tz=z)
            h = clocktower.W / 2 + 0.2
            ring = Polygon([(x - h, z - h), (x + h, z - h), (x + h, z + h), (x - h, z + h)])
            out.append({"key": "clock_tower", "remove_ids": set(), "mesh": mesh,
                        "colliders": [(ring, gy + clocktower.HEIGHT - 2.2)],
                        "report": _report(proj, x, z, mesh, nd["id"], gy + clocktower.HEIGHT)})
            break
    out += _minor_landmarks(polys, T, proj)
    for key, kind in (("the_claw", "claw"), ("tanner_fountain", "tanner"), ("red_hoop_fountain", "red_hoop")):
        if key in feats:
            f = feats[key]
            g = _main_poly(f["xz"])
            mesh, (x, z), r = fountain.from_footprint(kind, g, T.y_at)
            gy = float(T.y_at(x, z))
            rim = gy + (0.45 if kind == "red_hoop" else 0.5)
            out.append({"key": key, "remove_ids": set(), "mesh": mesh,
                        "colliders": [(Polygon(g.exterior).buffer(-0.2) if kind == "claw" else Polygon(g.exterior), rim)],
                        "report": _report(proj, x, z, mesh, f["id"], rim)})
    for lm in out:
        _log(f"{lm['key']}: {lm['report']['tris']} tris, top {lm['report']['top_m']} m")
    return out
