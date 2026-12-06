"""American-suburb layer for 3D zones (styles midwest_suburb / florida_suburb).

    plan = zone_suburb.plan(Z, T, S, ways, polys, nodes, bld_polys, cfg)

Everything is procedural from OSM, seeded and deterministic:
  * houses: every OSM house footprint is re-modelled as a cheap suburban house (models/house.py,
    <= 60 tris near / 12 far) facing its street; residential streets without buildings get
    procedural houses on plausible lots (setback, frontage spacing, address points first, radial lots
    around cul-de-sac turning circles), 1-2 storeys, garage + driveway to the street;
  * ground paint: driveways, sidewalks (where OSM has none), pools + decks, roundabout islands with a
    brick truck apron, golf fairways/greens/bunkers/tees, cul-de-sac bulbs;
  * props: mailboxes at the curb, streetlights, stop signs at minor approaches, hydrants, cars in
    driveways and parking lots, wheelie bins, basketball hoops, Florida lanai screen cages, pond
    fountains, foundation shrubs;
  * trees: front/back yard and street trees in the style's species mix.
The house the user lives in (`home` in regions.yaml) gets a subtle wall tint and is reported so
build_zone can derive zone.json `home` and `default_spawn`.
"""
import collections
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.affinity import rotate, translate
from shapely.ops import unary_union, nearest_points

from zone_common import hexrgb, stable_rand
from zone_style import ROAD_W

RES_STREETS = ("residential", "living_street", "unclassified")
ALL_ROADS = ("motorway", "trunk", "primary", "secondary", "tertiary", "primary_link", "secondary_link",
             "tertiary_link", "motorway_link", "trunk_link", "residential", "unclassified", "living_street",
             "service", "road")
COLLECTORS = ("primary", "secondary", "tertiary", "unclassified")
NO_HOUSE_LANDUSE = {"commercial", "retail", "industrial", "farmland", "forest", "meadow", "cemetery",
                    "grass", "recreation_ground", "religious", "education", "construction", "railway",
                    "orchard", "basin", "reservoir", "military", "landfill", "garages", "brownfield", "greenfield",
                    "village_green", "plant_nursery", "farmyard", "allotments"}
NO_HOUSE_LEISURE = {"park", "golf_course", "pitch", "playground", "nature_reserve", "sports_centre", "stadium",
                    "track", "dog_park", "garden", "common", "recreation_ground", "swimming_pool"}
NO_HOUSE_AMENITY = {"school", "parking", "place_of_worship", "university", "college", "kindergarten", "hospital",
                    "grave_yard", "fuel", "library", "townhall", "fire_station", "police"}
NO_HOUSE_NATURAL = {"water", "wetland", "wood", "scrub", "heath", "grassland", "sand", "beach"}
HOME_TINT = hexrgb("#F3D680")          # soft gold, blended into the home's walls

STYLE = {
    "midwest": dict(spacing=(24.0, 31.0), setback=(9.0, 13.0), w=(13.0, 19.0), d=(10.0, 14.0), two_storey=0.42,
                    hip=0.30, pool=0.05, lanai=0.0, car=0.40, hoop=0.08, bin=0.15, street_tree=0.40,
                    front_tree=0.55, back_trees=(0, 2), lamp_variant=1, lamp_spacing=70.0),
    "florida": dict(spacing=(21.0, 27.0), setback=(7.5, 10.5), w=(13.0, 19.0), d=(12.0, 16.0), two_storey=0.14,
                    hip=0.82, pool=0.42, lanai=0.75, car=0.40, hoop=0.03, bin=0.12, street_tree=0.30,
                    front_tree=0.6, back_trees=(0, 2), lamp_variant=0, lamp_spacing=80.0),
}


def _xz_line(proj, coords):
    x, z = proj.fwd([c[0] for c in coords], [c[1] for c in coords])
    if len(x) < 2:
        return None
    return LineString(np.column_stack([x, z]))


def _rect(cx, cz, w, d, yaw_deg):
    """Rectangle polygon centred at (cx, cz): width w along the local x, depth d along local z,
    rotated by compass yaw (local -z = front faces the bearing yaw), as Mesh.transformed does."""
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    pts = [(-w / 2, -d / 2), (w / 2, -d / 2), (w / 2, d / 2), (-w / 2, d / 2)]
    return Polygon([(cx + x * c - z * s, cz + x * s + z * c) for x, z in pts])


def _local_to_world(cx, cz, yaw_deg, x, z):
    th = math.radians(yaw_deg)
    c, s = math.cos(th), math.sin(th)
    return cx + x * c - z * s, cz + x * s + z * c


def _yaw_towards(fx, fz, tx, tz):
    """Compass yaw (deg) of the direction from (fx, fz) to (tx, tz) in zone xz (+z south)."""
    return math.degrees(math.atan2(tx - fx, -(tz - fz))) % 360.0


class Plan:
    def __init__(self):
        self.paint = collections.defaultdict(list)
        self.houses = []          # dicts (see _house_record)
        self.trees = []           # (kind, x, z, height, width_scale, key)
        self.props = []           # (kind, x, z, yaw, variant, prio, scale)
        self.lanais = []          # (cx, cz, w, d, yaw)
        self.fountains = []       # (x, z, r)
        self.corn = []            # LineStrings (field edges)
        self.home = None          # dict(x, z, front_x, front_z, spawn_x, spawn_z, spawn_yaw, osm_id)
        self.poi = collections.defaultdict(list)   # roundabout / pond centres etc. (previews, tests)
        self.home_driveway = None  # (x, z, yaw) driveway centre of the home, nose towards the house
        self.stats = collections.Counter()
        self.pond_banks = []      # retention pond polygons (terrain gets a lush bank colour around them)


def plan(Z, T, S, ways, polys, nodes, bld_feats, cfg, seed=20261205):
    """bld_feats: list of OSM building feature dicts (with 'xz') that build_zone will build.
    Returns a Plan; OSM houses are reported via plan.osm_house_ids (to be modelled here instead of the
    generic extrusion)."""
    P = Plan()
    st = STYLE[S.house_style]
    proj = Z.proj
    rng = np.random.default_rng(seed)
    grid = box(Z.chunk_range[0] * Z.cs, Z.chunk_range[1] * Z.cs, (Z.chunk_range[2] + 1) * Z.cs, (Z.chunk_range[3] + 1) * Z.cs)
    bbox_poly = box(*Z.bbox_xz)

    # ------------------------------------------------------------ streets
    roads = []        # (line, half_width, highway, name, way id)
    paths = []
    for wy in ways:
        t = wy["tags"]
        hw = t.get("highway")
        if hw is None or t.get("tunnel") or t.get("area") == "yes":
            continue
        ln = _xz_line(proj, wy["coords"])
        if ln is None or ln.length < 1.0 or not ln.intersects(grid):
            continue
        if hw in ALL_ROADS:
            roads.append((ln, ROAD_W.get(hw, 6) / 2.0, hw, t.get("name", ""), wy["id"], t))
        elif hw in ("footway", "cycleway", "path", "pedestrian", "steps", "track", "bridleway"):
            paths.append(ln)
    road_lines = [r[0] for r in roads]
    road_tree = shapely.STRtree(road_lines) if road_lines else None
    res = [r for r in roads if r[2] in RES_STREETS and r[5].get("service") is None]
    res_lines = [r[0] for r in res]
    res_tree = shapely.STRtree(res_lines) if res_lines else None
    road_surf = unary_union([ln.buffer(hw_ + 0.2, quad_segs=2) for ln, hw_, *_ in roads]) if roads else Polygon()
    shapely.prepare(road_surf)
    path_surf = unary_union([ln.buffer(1.6, quad_segs=2) for ln in paths]) if paths else Polygon()
    shapely.prepare(path_surf)

    # ------------------------------------------------------------ where houses may (not) go
    blocked, resid = [], []
    for f in polys:
        t = f["tags"]
        g = f["xz"]
        if t.get("landuse") == "residential":
            resid.append(g)
        if t.get("landuse") in NO_HOUSE_LANDUSE or t.get("leisure") in NO_HOUSE_LEISURE or \
                t.get("amenity") in NO_HOUSE_AMENITY or t.get("natural") in NO_HOUSE_NATURAL or \
                "water" in t or t.get("golf") or t.get("man_made") in ("wastewater_plant", "works", "reservoir_covered"):
            blocked.append(g)
    blocked_u = unary_union([g if g.is_valid else g.buffer(0) for g in blocked]) if blocked else Polygon()
    shapely.prepare(blocked_u)
    resid_u = unary_union([g if g.is_valid else g.buffer(0) for g in resid]) if resid else None
    if resid_u is not None:
        shapely.prepare(resid_u)
    bld_polys = [f["xz"] for f in bld_feats]
    bld_tree = shapely.STRtree(bld_polys) if bld_polys else None
    placed = []                       # polygons of everything placed (houses, pools, lanais)
    placed_tree = [None]

    def occupied(poly, bld_margin=3.0):
        if bld_tree is not None and len(bld_tree.query(poly.buffer(bld_margin), predicate="intersects")):
            return True
        if road_surf.intersects(poly) or path_surf.intersects(poly) or blocked_u.intersects(poly):
            return True
        if placed:
            if placed_tree[0] is None or len(placed_tree[0].geometries) != len(placed):
                placed_tree[0] = shapely.STRtree(placed)
            if len(placed_tree[0].query(poly.buffer(2.5), predicate="intersects")):
                return True
        return not grid.contains(poly)

    def in_resid(x, z):
        if resid_u is not None and resid_u.contains(Point(x, z)):
            return True
        # unmapped residential landuse: a residential street within 70 m and nothing blocking
        return resid_u is None or (res_tree is not None and
                                   len(res_tree.query(Point(x, z), predicate="dwithin", distance=70.0)) > 0
                                   and not blocked_u.contains(Point(x, z)))

    def nearest_road(x, z, maxd=80.0, res_only=False):
        tree, lines, recs = (res_tree, res_lines, res) if res_only else (road_tree, road_lines, roads)
        if tree is None:
            return None
        i = tree.nearest(Point(x, z))
        if i is None:
            return None
        ln = lines[int(i)]
        d = ln.distance(Point(x, z))
        if d > maxd:
            return None
        s = ln.project(Point(x, z))
        q = ln.interpolate(s)
        return recs[int(i)], q, d

    # ------------------------------------------------------------ house records
    def colours(r, florida):
        """-> (siding / stucco wall, brick colour or None-candidate, roof, door); the brick is used
        or not by add_house depending on the storeys."""
        from models import house as H
        if florida:
            wall = H.FLORIDA_WALLS[int(r[0] * len(H.FLORIDA_WALLS))]
            tile = r[1] < 0.62
            roof = (H.FLORIDA_ROOFS_TILE[int(r[2] * len(H.FLORIDA_ROOFS_TILE))] if tile
                    else H.FLORIDA_ROOFS_SHINGLE[int(r[2] * len(H.FLORIDA_ROOFS_SHINGLE))])
            brick = None
        else:
            tile = False
            wall = H.MIDWEST_SIDING[int(r[0] * len(H.MIDWEST_SIDING))]
            brick = H.MIDWEST_BRICK[int(r[1] * len(H.MIDWEST_BRICK))]
            roof = H.MIDWEST_ROOFS[int(r[2] * len(H.MIDWEST_ROOFS))]
        door = H.DOOR_COLS[int(r[3] * len(H.DOOR_COLS))]
        # small per-house jitter so neighbours with the same palette entry still differ
        j = 1.0 + (r[8] - 0.5) * 0.08
        wall = np.clip(wall * j, 0, 1)
        if brick is not None:
            brick = np.clip(brick * (1.0 + (r[9] - 0.5) * 0.10), 0, 1)
        roof = np.clip(roof * (1.0 + (r[10] - 0.5) * 0.10), 0, 1)
        return wall, brick, roof, door, tile

    def add_house(cx, cz, w, d, yaw, key, osm_id=None, poly=None, storeys=None, src="proc"):
        """Register a house (front = local -z faces yaw). Adds driveway, mailbox, yard details."""
        r = stable_rand(key, 12)
        florida = S.house_style == "florida"
        wall, brick, roof_col, door, tile = colours(r, florida)
        if storeys is None:
            storeys = 2 if r[4] < st["two_storey"] and w >= 11 else 1
        roof = "hip" if r[5] < st["hip"] else "gable"
        garage = None if (w < 11 or r[6] < 0.06) else ("left" if r[7] < 0.5 else "right")
        rp = stable_rand(key + 5151, 3)
        if brick is not None and rp[0] > (0.72 if storeys == 2 else 0.45):
            brick = None                              # all-siding house
        if florida:
            porch = "door" if rp[1] < 0.30 else None   # entry portico
        elif storeys == 2:
            porch = ("full" if rp[2] < 0.3 else "door") if rp[1] < 0.6 else None
        else:
            porch = "door" if rp[1] < 0.35 else None
        rec = dict(cx=cx, cz=cz, w=w, d=d, yaw=yaw, storeys=storeys, roof=roof, garage=garage, wall=wall,
                   brick=brick, porch=porch, tile=tile, roof_col=roof_col, door=door, key=key, osm_id=osm_id, poly=poly,
                   home=False, src=src)
        P.houses.append(rec)
        P.stats["houses_" + src] += 1
        return rec

    def driveway_and_yard(rec, garage_x):
        """Driveway from the garage door (or the front door side) to the street, mailbox at the curb,
        yard trees, shrubs, a car, pool/lanai behind."""
        cx, cz, w, d, yaw, key = rec["cx"], rec["cz"], rec["w"], rec["d"], rec["yaw"], rec["key"]
        florida = S.house_style == "florida"
        r = stable_rand(key + 77, 16)
        gx = garage_x if garage_x is not None else (w / 2 - 2.0) * (1 if r[0] < 0.5 else -1)
        ax, az = _local_to_world(cx, cz, yaw, gx, -d / 2)
        if rec.get("garage_world") is not None:
            ax, az = rec["garage_world"]                 # footprint house: its attached garage door
            th_ = math.radians(yaw)
            gx = (ax - cx) * math.cos(th_) + (az - cz) * math.sin(th_)
        elif rec["poly"] is not None:
            # footprint house without a garage: a single driveway beside the house, from its front corner
            fp = rec["fp"]
            th = math.radians(yaw)
            fx_, fz_ = math.sin(th), -math.cos(th)
            ux_, uz_ = math.cos(th), math.sin(th)
            pts = np.asarray(fp.exterior.coords)
            along = (pts[:, 0] - cx) * ux_ + (pts[:, 1] - cz) * uz_
            fwd_ = (pts[:, 0] - cx) * fx_ + (pts[:, 1] - cz) * fz_
            side_ = 1 if r[0] < 0.5 else -1
            ext = along.max() if side_ > 0 else along.min()
            off_ = ext - side_ * 1.8
            ax, az = cx + ux_ * off_ + fx_ * fwd_.max(), cz + uz_ * off_ + fz_ * fwd_.max()
            gx = off_
        nr = None
        if rec.get("street") is not None:
            # the street the house faces (corner lots must not run their driveway to the side street)
            srec = rec["street"]
            pt = Point(ax, az)
            dd = srec[0].distance(pt)
            if dd < 40.0:
                nr = (srec, srec[0].interpolate(srec[0].project(pt)), dd)
        if nr is None:
            nr = nearest_road(ax, az, maxd=40.0)
        if nr is not None:
            (ln, hw_, hw, nm, wid, tg), q, dist = nr
            # driveway: 5.4 m wide quad from the house front to the street centre line (the road cuts it)
            th = math.radians(yaw)
            fx, fz = math.sin(th), -math.cos(th)                 # front unit vector (world)
            ux, uz = math.cos(th), math.sin(th)                  # local +x (world)
            ex, ez = q.x, q.y
            hwid = 2.7 if rec["garage"] else 1.6
            dw = Polygon([(ax - ux * hwid, az - uz * hwid), (ax + ux * hwid, az + uz * hwid),
                          (ex + ux * hwid, ez + uz * hwid), (ex - ux * hwid, ez - uz * hwid)])
            if dw.is_valid and dist < 36 and not (bld_tree is not None and len(bld_tree.query(dw.buffer(-0.6), predicate="intersects")) > 1):
                P.paint["driveway"].append(dw)
                P.stats["driveways"] += 1
                # mailbox at the curb beside the driveway (street side of the sidewalk)
                curb = dist - hw_ - 0.7
                mx, mz = ax + (ex - ax) * (curb / max(dist, 1e-6)) + ux * (hwid + 0.9), az + (ez - az) * (curb / max(dist, 1e-6)) + uz * (hwid + 0.9)
                if curb > 2:
                    P.props.append(("mailbox", mx, mz, _yaw_towards(mx, mz, ex, ez), int(r[1] * 4), 1, None))
                    P.stats["mailboxes"] += 1
                if rec["home"]:
                    # hero-prop slot: centred on the driveway between the garage and the sidewalk,
                    # nose towards the house; no procedural car here
                    # 5.5 m from the garage door, but keep the car's rear (2.21 m behind the
                    # centre) 0.3 m short of the sidewalk on short driveways
                    sd = min(5.5, dist - (hw_ + 2.9) - 0.3 - 2.21)
                    t = max(2.8, sd) / max(dist, 1e-6)
                    P.home_driveway = (ax + (ex - ax) * t, az + (ez - az) * t, _yaw_towards(ex, ez, ax, az))
                elif r[2] < st["car"] and rec["garage"] and dist > 9:
                    t = min(0.45, 6.5 / max(dist, 1e-6))
                    kx, kz = ax + (ex - ax) * t, az + (ez - az) * t
                    P.props.append(("car", kx, kz, (yaw + 180.0 + (r[3] - 0.5) * 6) % 360, int(r[4] * 8), 1, None))
                    P.stats["cars"] += 1
                if r[5] < st["hoop"] and rec["garage"]:
                    hx, hz = ax + ux * (hwid + 0.3), az + uz * (hwid + 0.3)
                    P.props.append(("basketball_hoop", hx, hz, (yaw + 180) % 360, 0, 1, None))
                if r[6] < st["bin"]:
                    P.props.append(("trash_bin", ax + ux * (hwid + 0.6) - fx * 1.5, az + uz * (hwid + 0.6) - fz * 1.5, yaw, 0, 1, None))
                # street tree in the tree lawn between curb and sidewalk
                if r[7] < st["street_tree"] and dist > hw_ + 4:
                    off = hw_ + 1.1
                    tx = ex + (ax - ex) * off / dist - ux * (hwid + 4.5)
                    tz = ez + (az - ez) * off / dist - uz * (hwid + 4.5)
                    P.trees.append(_tree(_pick(S.trees, r[8]), tx, tz, 6.5 + 4 * r[9], key * 10 + 1))
        # front yard tree on the side opposite the driveway
        side = -1 if gx > 0 else 1
        if r[10] < st["front_tree"]:
            tx, tz = _local_to_world(cx, cz, yaw, side * (w * 0.25 + 1.5 * r[11]), -d / 2 - 4.5 - 2 * r[12])
            P.trees.append(_tree(_pick(S.trees, r[13]), tx, tz, 7.0 + 5 * r[14], key * 10 + 2))
        # foundation shrubs along the front
        for k in range(1 + int(r[15] * 2)):
            sx = (k - 0.5) * (w / 3.0)
            if gx is not None and abs(sx - gx) < 3.2:
                continue
            bx, bz = _local_to_world(cx, cz, yaw, sx, -d / 2 - 0.9)
            P.props.append(("bush", bx, bz, 37.0 * k, k % 2, 1, (1.1, 0.9, 1.1)))
        # back yard: trees, pool + deck (+ lanai cage)
        rb = stable_rand(key + 991, 12)
        nb = st["back_trees"][0] + int(rb[0] * (st["back_trees"][1] - st["back_trees"][0] + 1))
        for k in range(nb):
            tx, tz = _local_to_world(cx, cz, yaw, (rb[1 + k] - 0.5) * w, d / 2 + 7 + 6 * rb[4 + k])
            P.trees.append(_tree(_pick(S.trees, rb[7 + k % 3]), tx, tz, 7.5 + 6 * rb[10], key * 10 + 3 + k))
        if rb[11] < st["pool"]:
            pw, pl = 4.2 + 1.0 * rb[1], 8.0 + 2.0 * rb[2]
            gap = 3.2
            pc_z = d / 2 + gap + pl / 2 * 0 + 2.5
            pool = _rect(*_local_to_world(cx, cz, yaw, (rb[3] - 0.5) * 2, d / 2 + gap + pw / 2), pl, pw, yaw)
            deck = pool.buffer(1.6, join_style="mitre")
            lan = None
            if florida and rb[5] < st["lanai"]:
                lw, ld = pl + 4.5, pw + gap + 2.2
                lcx, lcz = _local_to_world(cx, cz, yaw, (rb[3] - 0.5) * 2, d / 2 + ld / 2)
                lan = _rect(lcx, lcz, lw, ld, yaw)
            test = (lan if lan is not None else deck).buffer(0.3)
            own = (rec["poly"] if rec["poly"] is not None else _rect(cx, cz, w, d, yaw)).buffer(2.0)
            if not occupied(test.difference(own).difference(_rect(cx, cz, w + 1.0, d + 1.0, yaw)), bld_margin=0.0):
                P.paint["pool"].append(pool)
                P.paint["pool_deck"].append(deck)
                placed.append(test)
                P.stats["pools"] += 1
                if lan is not None:
                    P.lanais.append((lcx, lcz, lw, ld, yaw))
                    P.stats["lanais"] += 1

    def _poly_layout(rec):
        """Footprint houses: simplified footprint, opening layout (door / attached garage) and the
        garage door's world position for the driveway (models/house.poly_layout)."""
        from models import house as H
        fp = rec["poly"].simplify(0.6, preserve_topology=True)
        c = fp.centroid
        th = math.radians(rec["yaw"])
        lay = H.poly_layout(translate(fp, -c.x, -c.y), (math.sin(th), -math.cos(th)), seed=int(rec["key"]) % 2 ** 31)
        rec["fp"], rec["layout"] = fp, lay
        rec["garage"] = "poly" if lay["garage"] is not None else None
        rec["garage_world"] = None if lay["garage_pt"] is None else (c.x + lay["garage_pt"][0], c.y + lay["garage_pt"][1])

    # ------------------------------------------------------------ 1. OSM house footprints -> house models
    osm_house_ids = set()
    HOUSEISH = {"house", "detached", "semidetached_house", "bungalow", "residential", "yes", "terrace"}
    for f in bld_feats:
        t = f["tags"]
        bt = t.get("building")
        g = f["xz"]
        if bt not in HOUSEISH or g.geom_type != "Polygon" or g.area > 600 or g.area < 45:
            continue
        if bt in ("yes", "residential") and (g.area > 420 or t.get("shop") or t.get("amenity") or t.get("name")):
            continue
        c = g.centroid
        if blocked_u.contains(c) and bt == "yes":
            continue
        nr = nearest_road(c.x, c.y, maxd=70.0)
        if nr is None:
            continue
        q = nr[1]
        street = nr[0]
        mrr = g.minimum_rotated_rectangle
        rect_like = g.area / max(mrr.area, 1e-6) > 0.80
        yaw = _yaw_towards(c.x, c.y, q.x, q.y)
        if rect_like:
            cc = list(mrr.exterior.coords)[:4]
            e1 = (cc[1][0] - cc[0][0], cc[1][1] - cc[0][1]); e2 = (cc[2][0] - cc[1][0], cc[2][1] - cc[1][1])
            # snap the yaw to the rectangle axis closest to "towards the street"
            cands = []
            for ex, ez in (e1, e2, (-e1[0], -e1[1]), (-e2[0], -e2[1])):
                yy = math.degrees(math.atan2(ex, -ez)) % 360.0
                cands.append((abs((yy - yaw + 180) % 360 - 180), yy, ex, ez))
            _, yaw, ex, ez = min(cands)
            L1, L2 = math.hypot(*e1), math.hypot(*e2)
            # depth = the side parallel to the facing direction
            d_ = L1 if abs(e1[0] * ex + e1[1] * ez) > abs(e2[0] * ex + e2[1] * ez) else L2
            w_ = L2 if d_ == L1 else L1
            mc = mrr.centroid
            lv = t.get("building:levels")
            storeys = int(float(lv)) if lv and lv.replace(".", "").isdigit() and 0 < float(lv) < 4 else None
            rec = add_house(mc.x, mc.y, w_, d_, yaw, f["id"], osm_id=f["id"], storeys=storeys, src="osm")
            rec["street"] = street
        else:
            rec = add_house(c.x, c.y, math.sqrt(g.area), math.sqrt(g.area), yaw, f["id"], osm_id=f["id"], poly=g, src="osm_poly")
            rec["street"] = street
            _poly_layout(rec)
        osm_house_ids.add(f["id"])
    P.osm_house_ids = osm_house_ids

    # ------------------------------------------------------------ 2. home (forced, before procedural fill)
    home_ll = cfg.get("home")
    if home_ll:
        hx, hz = (float(v) for v in proj.fwd(*home_ll))
        best = None
        for rec in P.houses:
            poly = rec["poly"] if rec["poly"] is not None else _rect(rec["cx"], rec["cz"], rec["w"], rec["d"], rec["yaw"])
            dd = poly.distance(Point(hx, hz))
            if dd < 25 and (best is None or dd < best[0]):
                best = (dd, rec)
        if best is None:
            nr = nearest_road(hx, hz, maxd=120.0, res_only=True) or nearest_road(hx, hz, maxd=200.0)
            yaw = _yaw_towards(hx, hz, nr[1].x, nr[1].y) if nr else 0.0
            if nr is not None:
                # no footprint mapped: a typical lot on that side of the street (setback + half depth)
                (_, hw_, *_), q, dist = nr
                want = hw_ + sum(st["setback"]) / 2 + 6.0
                ux, uz = (hx - q.x) / max(dist, 1e-6), (hz - q.y) / max(dist, 1e-6)
                hx, hz = q.x + ux * want, q.y + uz * want
            rec = add_house(hx, hz, 16.0, 12.0, yaw, 4242, src="home")
            placed.append(_rect(hx, hz, 16.0, 12.0, yaw))
        else:
            rec = best[1]
        rec["home"] = True
        rec["wall"] = np.clip(rec["wall"] * 0.7 + HOME_TINT * 0.3, 0, 1)
        if rec["porch"] is None:
            rec["porch"] = "door"

    # ------------------------------------------------------------ 3. procedural houses
    proc = []
    def try_lot(cx, cz, yaw, key, w=None, d=None):
        r = stable_rand(key, 4)
        w = w or st["w"][0] + (st["w"][1] - st["w"][0]) * r[0]
        d = d or st["d"][0] + (st["d"][1] - st["d"][0]) * r[1]
        poly = _rect(cx, cz, w, d, yaw)
        if not in_resid(cx, cz):
            return False
        lot = _rect(*_local_to_world(cx, cz, yaw, 0, 3.0), w + 5.0, d + 9.0, yaw)    # side yards + back yard
        if occupied(lot.difference(_front_strip(cx, cz, w + 5, d, yaw)), bld_margin=2.0) or occupied(poly, bld_margin=5.0):
            return False
        placed.append(poly.buffer(1.5))
        proc.append(add_house(cx, cz, w, d, yaw, key))
        return True

    # 3a. address points without a building
    addr = [n for n in nodes if "addr:housenumber" in n["tags"] and not n["tags"].get("shop") and not n["tags"].get("amenity")]
    if addr:
        ax_, az_ = proj.fwd([n["lat"] for n in addr], [n["lon"] for n in addr])
        for n, x, z in zip(addr, ax_, az_):
            x, z = float(x), float(z)
            if bld_tree is not None and len(bld_tree.query(Point(x, z).buffer(6.0), predicate="intersects")):
                continue
            nr = nearest_road(x, z, maxd=60.0, res_only=True)
            if nr is None:
                continue
            (ln, hw_, *_), q, dist = nr
            sb = st["setback"][0] + 1.5
            d = (st["d"][0] + st["d"][1]) / 2
            k = (hw_ + sb + d / 2) / max(dist, 1e-6)
            cx, cz = q.x + (x - q.x) * k, q.y + (z - q.y) * k
            if try_lot(cx, cz, _yaw_towards(cx, cz, q.x, q.y), int(n["id"]) % 10 ** 9):
                P.stats["houses_from_addr"] += 1

    # 3b. along both sides of residential streets
    for li, (ln, hw_, hw, nm, wid, tg) in enumerate(res):
        L = ln.length
        if L < 25:
            continue
        r0 = stable_rand(wid, 3)
        sp = st["spacing"][0] + (st["spacing"][1] - st["spacing"][0]) * r0[0]
        for side in (-1, 1):
            s = 8.0 + sp * 0.5 * r0[1 if side < 0 else 2]
            k = 0
            while s < L - 8.0:
                p = ln.interpolate(s)
                q = ln.interpolate(min(L, s + 1.0))
                dx, dz = q.x - p.x, q.y - p.y
                n_ = math.hypot(dx, dz) or 1.0
                ux, uz = dx / n_, dz / n_
                nx, nz = -uz * side, ux * side                       # normal towards this side
                rr = stable_rand(wid * 31 + k * 2 + (side > 0), 3)
                sb = st["setback"][0] + (st["setback"][1] - st["setback"][0]) * rr[0]
                d = st["d"][0] + (st["d"][1] - st["d"][0]) * rr[1]
                off = hw_ + sb + d / 2
                cx, cz = p.x + nx * off, p.y + nz * off
                # corner lots: keep clear of other streets
                ok = True
                if road_tree is not None:
                    for j in road_tree.query(Point(cx, cz), predicate="dwithin", distance=off + 4.0):
                        if road_lines[int(j)] is not ln and road_lines[int(j)].distance(Point(cx, cz)) < d / 2 + 9.0:
                            ok = False
                            break
                if ok:
                    yaw = _yaw_towards(cx, cz, p.x, p.y)
                    try_lot(cx, cz, yaw, wid * 1000 + k * 2 + (side > 0), d=d)
                s += sp * (0.92 + 0.16 * rr[2])
                k += 1
    # 3c. radial lots around cul-de-sac turning circles
    tc = [n for n in nodes if n["tags"].get("highway") in ("turning_circle", "turning_loop")]
    if tc:
        tx_, tz_ = proj.fwd([n["lat"] for n in tc], [n["lon"] for n in tc])
        for n, x, z in zip(tc, tx_, tz_):
            x, z = float(x), float(z)
            if not grid.contains(Point(x, z)):
                continue
            R = 11.0 if n["tags"].get("highway") == "turning_circle" else 14.0
            P.paint["road_minor"].append(Point(x, z).buffer(R, quad_segs=4))
            rr = stable_rand(n["id"], 2)
            ring = R + st["setback"][0] + 7.0
            nlots = max(3, int(2 * math.pi * ring / (st["spacing"][0] * 0.8)))
            for k in range(nlots):
                a = 2 * math.pi * (k + rr[0]) / nlots
                cx, cz = x + math.cos(a) * ring, z + math.sin(a) * ring
                if try_lot(cx, cz, _yaw_towards(cx, cz, x, z), int(n["id"]) % 10 ** 8 * 100 + k, w=st["w"][0] + 1.5):
                    P.stats["houses_culdesac"] += 1

    # driveways / yards for every house (OSM + procedural), home included
    for rec in P.houses:
        rec["garage_x"] = None
        if rec["poly"] is None and rec["garage"]:
            gw = 6.0
            rec["garage_x"] = (rec["w"] / 2 - gw / 2 - 0.4) * (-1 if rec["garage"] == "left" else 1)
        driveway_and_yard(rec, rec["garage_x"])

    # ------------------------------------------------------------ home + spawn
    for rec in P.houses:
        if not rec["home"]:
            continue
        cx, cz, yaw = rec["cx"], rec["cz"], rec["yaw"]
        nr = nearest_road(cx, cz, maxd=150.0, res_only=True) or nearest_road(cx, cz, maxd=300.0)
        if nr is not None:
            (ln, hw_, *_), q, dist = nr
            fx, fz = _local_to_world(cx, cz, yaw, 0, -rec["d"] / 2)
            # front yard: halfway between the front wall and the road edge, on the line to the road
            t = (dist - rec["d"] / 2 - hw_) * 0.5 + rec["d"] / 2
            ux, uz = (q.x - cx) / max(dist, 1e-6), (q.y - cz) / max(dist, 1e-6)
            yx, yz = cx + ux * t, cz + uz * t
            sx, sz = q.x + ux * -1.2, q.y + uz * -1.2          # in the street, 1.2 m towards the house side
            P.home = dict(x=cx, z=cz, front_x=float(yx), front_z=float(yz), spawn_x=float(sx), spawn_z=float(sz),
                          spawn_yaw=round(_yaw_towards(sx, sz, cx, cz), 1), osm_id=rec["osm_id"],
                          street_way=nr[0][4])
        else:
            P.home = dict(x=cx, z=cz, front_x=cx, front_z=cz, spawn_x=cx, spawn_z=cz + 15, spawn_yaw=0.0,
                          osm_id=rec["osm_id"], street_way=None)

    # ------------------------------------------------------------ sidewalks (where OSM has none)
    walks = []
    for ln, hw_, hw, nm, wid, tg in roads:
        if hw in ("service", "motorway", "motorway_link", "trunk", "trunk_link") or tg.get("sidewalk") == "no":
            continue
        o0, o1 = hw_ + 2.0, hw_ + 3.5           # 2 m grass tree lawn, 1.5 m walk
        walks.append(ln.buffer(o1, cap_style="flat", quad_segs=2).difference(ln.buffer(o0, cap_style="flat", quad_segs=2)))
    if walks:
        sw = unary_union(walks).difference(road_surf.buffer(0.6))
        if paths:
            sw = sw.difference(unary_union([ln.buffer(4.0, quad_segs=2) for ln in paths]))
        sw = sw.difference(blocked_u.buffer(-0.5)) if not blocked_u.is_empty else sw
        P.paint["sidewalk"].append(sw.intersection(grid))

    # ------------------------------------------------------------ streetlights, hydrants, stop signs
    lamps_osm = [n for n in nodes if n["tags"].get("highway") == "street_lamp"]
    if len(lamps_osm) < 50:
        for li, (ln, hw_, hw, nm, wid, tg) in enumerate(res):
            L = ln.length
            for k, s in enumerate(np.arange(15.0, L - 5.0, st["lamp_spacing"])):
                p = ln.interpolate(s); q = ln.interpolate(min(L, s + 1.0))
                dx, dz = q.x - p.x, q.y - p.y
                n_ = math.hypot(dx, dz) or 1.0
                side = 1 if (k + li) % 2 else -1
                off = hw_ + 1.0
                x, z = p.x - dz / n_ * off * side, p.y + dx / n_ * off * side
                P.props.append(("streetlight", x, z, _yaw_towards(x, z, p.x, p.y), st["lamp_variant"], 1, None))
                P.stats["streetlights"] += 1
                if k % 2 == 1:
                    hx, hz = x + dx / n_ * 6, z + dz / n_ * 6
                    P.props.append(("hydrant", hx, hz, 0.0, 0, 1, None))
    # stop signs: where a residential street ends on another road, on the right of the approach
    ends = collections.defaultdict(list)
    for ln, hw_, hw, nm, wid, tg in roads:
        c = list(ln.coords)
        for pt in (c[0], c[-1]):
            ends[(round(pt[0], 1), round(pt[1], 1))].append((hw, nm, ln))
    rank = {h: i for i, h in enumerate(("service", "living_street", "residential", "unclassified", "tertiary_link", "tertiary",
                                        "secondary_link", "secondary", "primary_link", "primary", "trunk", "motorway"))}
    seen_stop, seen_names = [], []
    for ln, hw_, hw, nm, wid, tg in res:
        c = list(ln.coords)
        for end, nxt in ((c[0], c[1]), (c[-1], c[-2])):
            # the other road at this end: any road line passing within 1 m that is not this street
            pt = Point(end)
            others = [road_lines[int(j)] for j in road_tree.query(pt, predicate="dwithin", distance=1.0)] if road_tree else []
            others = [o for o in others if o is not ln]
            if not others:
                continue
            ohw = max((rr for rr in roads if rr[0] in others), key=lambda rr: rank.get(rr[2], 0))
            if ohw[3] == nm and nm:
                continue                     # same street continuing
            if tg.get("junction") == "roundabout" or ohw[5].get("junction") == "roundabout":
                continue
            dx, dz = end[0] - nxt[0], end[1] - nxt[1]
            n_ = math.hypot(dx, dz) or 1.0
            ux, uz = dx / n_, dz / n_
            back = ohw[1] + 2.5
            x, z = end[0] - ux * back - uz * (hw_ + 0.9), end[1] - uz * back + ux * (hw_ + 0.9)
            stop = not (rank.get(ohw[2], 0) < rank.get(hw, 0) or ohw[0].distance(pt) > 1.0)
            stop = stop and not any(math.hypot(x - a, z - b) < 6 for a, b in seen_stop)
            yw = _yaw_towards(x, z, x - ux, z - uz)
            # green street-name blades at every corner where a named street meets another one
            if (nm or ohw[3]) and not any(math.hypot(x - a, z - b) < 20 for a, b in seen_names):
                seen_names.append((x, z))
                P.props.append(("street_sign", x, z, yw, 1 if stop else 0, 0, None))
                P.stats["street_signs"] += 1
            if not stop:
                continue
            seen_stop.append((x, z))
            P.props.append(("stop_sign", x, z, yw, 0, 0, None))
            P.stats["stop_signs"] += 1

    # ------------------------------------------------------------ roundabouts: island, truck apron, planting
    for ln, hw_, hw, nm, wid, tg in roads:
        if tg.get("junction") != "roundabout" or not ln.is_ring:
            continue
        ring = Polygon(ln.coords)
        if not ring.is_valid:
            ring = ring.buffer(0)
        isl = ring.buffer(-(hw_ + 0.15))
        if isl.is_empty or isl.area < 12:
            continue
        P.poi["roundabout"].append((round(isl.centroid.x, 1), round(isl.centroid.y, 1), round(math.sqrt(isl.area / math.pi), 1)))
        apron = isl.difference(isl.buffer(-2.2))
        inner = isl.buffer(-2.2)
        P.paint["apron"].append(apron)
        if not inner.is_empty:
            P.paint["island"].append(inner)
            bed = inner.buffer(-1.0).difference(inner.buffer(-2.6)) if inner.area > 60 else None
            if bed is not None and not bed.is_empty:
                P.paint["mulch"].append(bed)
            c = inner.centroid
            rad = math.sqrt(inner.area / math.pi)
            rr = stable_rand(wid, 6)
            if rad > 6:
                P.trees.append(("maple" if S.house_style == "midwest" else "sabal", c.x, c.y, 7.5 + 3 * rr[0], None, wid * 7 + 1))
                for k in range(3 if rad < 12 else 5):
                    a = 2 * math.pi * (k + rr[1]) / (3 if rad < 12 else 5)
                    tx, tz = c.x + math.cos(a) * rad * 0.55, c.y + math.sin(a) * rad * 0.55
                    if S.house_style == "florida":
                        P.trees.append(("sabal", tx, tz, 6 + 3 * rr[2], None, wid * 7 + 2 + k))
                    else:
                        P.props.append(("bush", tx, tz, 30.0 * k, k % 2, 1, (1.8, 1.2, 1.8)))
            for k in range(8 if rad > 8 else 5):
                a = 2 * math.pi * (k + 0.5) / (8 if rad > 8 else 5)
                bx, bz = c.x + math.cos(a) * (rad - 1.6), c.y + math.sin(a) * (rad - 1.6)
                P.props.append(("bush", bx, bz, 45.0 * k, (k + 1) % 2, 1, (1.3, 0.9, 1.3)))
            if rad > 9 and S.house_style == "midwest" and rr[3] < 0.6:
                P.props.append(("artwork", c.x + rad * 0.2, c.y, 360 * rr[4], 0, 0, (1.4, 1.6, 1.4)))
        P.stats["roundabouts"] += 1

    # ------------------------------------------------------------ golf, ponds, parking lots, farmland edges
    for f in polys:
        t = f["tags"]
        g = f["xz"]
        if not g.intersects(grid):
            continue
        golf = t.get("golf")
        if golf in ("fairway", "rough", "green", "tee", "bunker", "driving_range"):
            key = {"fairway": "golf_fairway", "rough": "golf_rough", "green": "golf_green", "tee": "golf_tee",
                   "bunker": "bunker", "driving_range": "golf_fairway"}[golf]
            P.paint[key].append(g.intersection(grid))
        if (t.get("natural") == "water" or t.get("water") in ("pond", "basin", "lake")) and 600 < g.area < 80000:
            rp = g.representative_point()
            P.poi["pond"].append((round(rp.x, 1), round(rp.y, 1), round(g.area)))
            # retention pond: a darker shallow rim inside the water line and a lush grassy bank around it
            gv = g if g.is_valid else g.buffer(0)
            rim = gv.difference(gv.buffer(-1.8, quad_segs=1)).simplify(0.8)
            if not rim.is_empty:
                P.paint["water_edge"].append(rim.intersection(grid))
            P.pond_banks.append(gv)          # lush bank: baked into the terrain colour (no extra triangles)
            r = stable_rand(f["id"], 3)
            if r[0] < (0.35 if S.house_style == "florida" else 0.15):
                c = g.representative_point()
                if g.buffer(-6).contains(c):
                    P.fountains.append((c.x, c.y, 1.2 + 0.8 * r[1]))
        if t.get("amenity") == "parking" and t.get("parking", "surface") == "surface" and 300 < g.area < 40000:
            _parked_cars(P, g, f["id"])
        if t.get("landuse") == "farmland" and t.get("crop", "maize") in ("maize", "corn", "soy", "yes") and S.house_style == "midwest":
            if g.area > 20000:
                gi = g.intersection(bbox_poly).buffer(-1.5)
                for p in (gi.geoms if hasattr(gi, "geoms") else [gi]):
                    if p.geom_type == "Polygon" and p.area > 5000:
                        P.corn.append(shapely.geometry.polygon.orient(p, 1.0).exterior)
    return P


def _front_strip(cx, cz, w, d, yaw):
    """Front yard strip between the house front and the street (excluded from the lot overlap test,
    since the sidewalk and driveway live there)."""
    return _rect(*_local_to_world(cx, cz, yaw, 0, -d / 2 - 8.0), w, 16.0, yaw)


TREE_H = {"slash_pine": 1.85, "live_oak": 1.05, "sabal": 0.95, "palm": 1.0, "maple": 1.05, "midwest_oak": 1.15,
          "spruce": 1.0}


def _tree(kind, x, z, h, key):
    """Yard / street tree record with a species-typical height (slash pines tower over the houses)."""
    return (kind, x, z, h * TREE_H.get(kind, 1.0), None, key)


def _pick(mix, u):
    acc = 0.0
    tot = sum(mix.values()) or 1.0
    for k, v in mix.items():
        acc += v / tot
        if u < acc:
            return k
    return next(iter(mix)) if mix else "broadleaf"


def _parked_cars(P, g, key):
    """~35% of the stalls of a surface lot get a car (same 17 m module layout as the stall lines)."""
    mrr = g.minimum_rotated_rectangle
    c = list(mrr.exterior.coords)[:4]
    e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1]); e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
    long_ = e1 if math.hypot(*e1) >= math.hypot(*e2) else e2
    ang = math.degrees(math.atan2(long_[1], long_[0]))
    cen = g.centroid
    gl = rotate(g, -ang, origin=cen)
    minx, minz, maxx, maxz = gl.bounds
    inner = gl.buffer(-1.5)
    rng = np.random.default_rng(key % 2 ** 32)
    th = math.radians(ang)
    cs, sn = math.cos(th), math.sin(th)
    n = 0
    z = minz + 1.0
    while z + 5.0 < maxz and n < 60:
        for row in (0, 1):
            z0 = z + row * 12.0 + 2.5
            if z0 + 2.5 > maxz:
                break
            for xx in np.arange(minx + 2.35, maxx - 1.0, 2.7):
                if rng.random() > 0.35 or not inner.contains(Point(xx, z0)):
                    continue
                dx, dz = xx - cen.x, z0 - cen.y
                wx, wz = cen.x + dx * cs - dz * sn, cen.y + dx * sn + dz * cs
                # car long axis across the stall row (along local z of the lot frame)
                yaw = (math.degrees(math.atan2(-sn, -cs)) + (0 if row else 180) + 90) % 360
                P.props.append(("car", wx, wz, yaw, int(rng.random() * 8), 1, "lot"))
                n += 1
        z += 17.0
    P.stats["cars_parking"] += n
