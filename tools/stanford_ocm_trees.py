"""Stanford's real trees from the Stanford Open Campus Map (HF Alexanderyue/stanford-open-campus-map, ODbL 1.0 /
DbCL 1.0; tools/stanford_ocm.py has the frame and the download cache).

vegetation/trees-instances.csv places 415,972 plants of 149 prototypes (Stanford planting inventory, 3DEP LiDAR
canopy, OSM). We keep the trees (about 54k campus-wide, 44k inside the Stanford zone; the shrubs, hedges,
groundcover and grasses stay out) and map each prototype to one of our low-poly kinds (tools/models/trees.py), at
its real position, height, crown width and yaw:

    coast live oak -> coast_live_oak (oak_lean in dense woods)   valley oak -> valley_oak
    Canary Island / date palm -> canary_palm                     Mexican / California fan palm -> fan_palm
    eucalyptus, ironbark -> eucalyptus                           redwoods, sequoias, incense cedar -> redwood
    olive -> olive    pines, Monterey cypress -> pine    stone pine -> stone_pine    cedars -> conifer
    Italian cypress -> arborvitae    oriental arborvitae (clipped domes) -> dark olive dome
    deciduous street trees -> shade_lean    evergreens -> broadleaf

PSP budget (thin(), per 128 m chunk): woods are far denser than our solid low-poly crowns need, so a tree whose
trunk stands well inside a bigger tree's crown merges into it; past `chunk_tris`, the oaks switch to the lean
model, then the smallest trees go first. Palms and the inventory species are never merged (avenues, rows).

The build hook (build_zone.py, zone cfg `ocm_trees`) replaces every generated, OSM-mapped and LiDAR-guessed tree
inside the dataset's coverage; outside it (the zone's southern edge) our own trees stay.
"""
import csv
import math
from pathlib import Path

import numpy as np
import shapely

import stanford_ocm as O

CSV = O.CACHE / "vegetation" / "trees-instances.csv"
PROTO_GLB = O.CACHE / "vegetation" / "trees-prototypes.glb"
NPZ = O.CACHE / "vegetation" / "trees-zone.npz"          # parsed CSV + prototype sizes (cache)

# prototype families that are not trees
SHRUBS = ("bunchgrass", "groundcover", "shrub_fine", "shrub_native", "shrub_evergreen", "hedge", "perennial",
          "rose_carpet", "strap_grass", "india_hawthorn", "juniper", "agave", "spiky_yucca", "prickly_pear",
          "cereus_column", "vine", "bedding", "topiary", "cycad")
# prototype family -> (our kind, rgb tint or None); families not listed fall back to shade_lean
SPECIES = {
    "coast_live_oak": ("coast_live_oak", None), "valley_oak": ("valley_oak", None),
    "canary_island_date_palm": ("canary_palm", None), "date_palm": ("canary_palm", (1.05, 1.02, 0.92)),
    "mexican_fan_palm": ("fan_palm", None), "california_fan_palm": ("fan_palm", (0.95, 0.98, 0.92)),
    "eucalyptus": ("eucalyptus", None), "ironbark": ("eucalyptus", (0.92, 0.95, 0.92)),
    "coast_redwood": ("redwood", None), "giant_sequoia": ("redwood", (1.06, 1.04, 0.98)),
    "dawn_redwood": ("redwood", (1.15, 1.12, 0.95)), "incense_cedar": ("redwood", (1.12, 1.1, 1.0)),
    "olive": ("olive", None), "pine": ("pine", None), "canary_pine": ("pine", (1.06, 1.06, 1.0)),
    "monterey_cypress": ("pine", (0.92, 0.95, 0.95)), "stone_pine": ("stone_pine", None),
    "deodar_cedar": ("conifer", (1.0, 1.04, 1.06)), "atlas_cedar": ("conifer", (0.95, 1.02, 1.1)),
    "italian_cypress": ("arborvitae", (0.85, 0.9, 0.85)),
    # the dataset's oriental arborvitae (Memorial Court's pair flanking the Quad entrance) are clipped domes 1.3-1.6x
    # wider than tall: the column template stretched that wide is a 10 m dark cone. The olive dome in arborvitae green
    "oriental_arborvitae": ("olive", (0.45, 0.63, 0.42)),
    # evergreen broadleaf: the darker Stanford broadleaf template
    "southern_magnolia": ("broadleaf", (0.85, 0.9, 0.85)), "camphor": ("broadleaf", (1.08, 1.08, 0.95)),
    "privet": ("broadleaf", None), "pepper_tree": ("broadleaf", (1.12, 1.12, 0.92)),
    "acacia": ("broadleaf", (1.1, 1.08, 0.9)), "bottlebrush": ("broadleaf", (0.95, 0.95, 0.9)),
    "cabbage_tree": ("broadleaf", None),
    # deciduous street and lawn trees: rounded shade_lean, tinted per species
    "london_plane": ("shade_lean", None), "sweetgum": ("shade_lean", (0.95, 0.95, 0.9)),
    "ash": ("shade_lean", (1.05, 1.05, 0.95)), "tulip_tree": ("shade_lean", (1.05, 1.08, 0.95)),
    "ginkgo": ("shade_lean", (1.15, 1.15, 0.85)), "birch": ("shade_lean", (1.12, 1.12, 0.95)),
    "chinese_elm": ("shade_lean", (0.95, 1.0, 0.95)), "chinese_pistache": ("shade_lean", (1.02, 0.98, 0.9)),
    "buckeye": ("shade_lean", (1.0, 1.02, 0.95)), "young_tree": ("shade_lean", (1.05, 1.05, 1.0)),
    "flowering_round": ("shade_lean", (1.1, 1.0, 1.0)), "purple_plum": ("shade_lean", (1.05, 0.62, 0.75)),
    "crape_myrtle": ("shade_lean", (1.1, 0.95, 0.95)), "weeping_willow": ("shade_lean", (1.12, 1.15, 0.9)),
    "columnar_deciduous": ("shade_lean", None),
}
LEAN = {"coast_live_oak": "oak_lean", "valley_oak": "oak_lean", "eucalyptus": "euc_lean", "shade_lean": "round_lean"}
PALMS = {"canary_palm", "fan_palm"}
GENERIC = {"coast_live_oak", "eucalyptus", "coast_redwood", "valley_oak"}   # the LiDAR woods' fill species
MERGE_KINDS = {"coast_live_oak", "valley_oak", "eucalyptus", "redwood"}   # the LiDAR-dense woods
MIN_H = 2.5                     # shorter "trees" are shrubs for our purposes
CHUNK_TRIS = 700                # per-chunk tree triangle budget in the core campus (zone cfg ocm_trees.chunk_tris)
OUTER_TRIS = 200                # ... and outside it: hills, Palo Alto streets (ocm_trees.outer_tris)
CORE_FAR_CELL = 64.0            # far canopy blob cell (m) in the core (zone_far.BLOB_CELLS): the dataset's trees
OUTER_FAR_CELL = 64.0           # cover far more ground than ours did, so their far masses are coarser (GE parity)
MAX_CROWN_R = 10.0              # m: a crown overhangs its trunk's chunk by at most this (pnfmt: tree vertices <= 12 m)
MAX_WS = 1.35                   # widest crown / template: the 23 m live oaks at 15 m read as flat umbrellas past it
MIN_ROOM = 300                  # trees always get this many tris in a chunk, however full its buildings are
HOT_FAR_PALMS = 6               # palm far silhouettes in a hot view chunk (ocm_trees.hot_far_palms): the rest are blobs
SPARE_MARGIN = 800              # trees in the last 800 tris of the headroom are spare too: the reserve is a guess
RESERVE = 2300                  # chunk tris still to come after the tree pass: terrain 512, ground paint, props
MERGE_R = 0.42                  # a woods tree within this many crown widths of a bigger one merges into it
KEY0 = 96000000                 # tree keys (yaw variants, colliders) for dataset trees


def family(proto):
    return proto.rsplit("_", 1)[0]


def is_tree(proto):
    return not family(proto).startswith(SHRUBS)


def proto_sizes(path=PROTO_GLB):
    """Prototype name -> (height m, crown diameter m) at scale 1, from trees-prototypes.glb (accessor bounds)."""
    js, _ = O.read_glb(path)
    out = {}
    for node in js["nodes"]:
        if "mesh" not in node:
            continue
        lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
        for prim in js["meshes"][node["mesh"]]["primitives"]:
            a = js["accessors"][prim["attributes"]["POSITION"]]
            lo, hi = np.minimum(lo, a["min"]), np.maximum(hi, a["max"])
        out[node["name"]] = (float(hi[1]), float(((hi[0] - lo[0]) + (hi[2] - lo[2])) / 2))
    return out


def load_trees(csv_path=CSV, proto_path=PROTO_GLB, cache=NPZ):
    """-> dict of arrays for the tree rows only: proto (str), x, z (dataset frame), yaw, h, w (metres), tint."""
    src = [Path(csv_path), Path(proto_path)]
    if cache is not None and Path(cache).is_file() and all(Path(cache).stat().st_mtime >= p.stat().st_mtime for p in src):
        d = np.load(cache, allow_pickle=False)
        return {k: d[k] for k in d.files}
    sizes = proto_sizes(proto_path)
    rows = []
    with open(csv_path, newline="") as f:
        for r in csv.DictReader(f):
            if is_tree(r["prototype"]):
                rows.append(r)
    ph = np.array([sizes[r["prototype"]][0] for r in rows])
    pw = np.array([sizes[r["prototype"]][1] for r in rows])
    out = {"proto": np.array([r["prototype"] for r in rows]),
           "x": np.array([float(r["x"]) for r in rows]), "z": np.array([float(r["z"]) for r in rows]),
           "yaw": np.array([float(r["yaw_rad"]) for r in rows]),
           "h": ph * np.array([float(r["scale_y"]) for r in rows]),
           "w": pw * np.array([float(r["scale_xz"]) for r in rows]),
           "tint": np.array([float(r["tint"]) for r in rows])}
    if cache is not None:
        np.savez_compressed(cache, **out)
    return out


def coverage(frame, data):
    """Zone-frame polygon of the dataset's tree cover: its tree bounding box, 15 m in from the edge."""
    x0, x1, z0, z1 = data["x"].min(), data["x"].max(), data["z"].min(), data["z"].max()
    ring = np.array([(x0, z0), (x1, z0), (x1, z1), (x0, z1)])
    zx, zz = frame.xz(ring[:, 0], ring[:, 1])
    return shapely.Polygon(np.column_stack([zx, zz])).buffer(-15.0)


_DIAM = {}


def template_diam(kind):
    """Crown diameter of a kind's template at unit height and width_scale 1."""
    if kind not in _DIAM:
        from models import trees
        P, _ = trees.templates(kind)[0]
        _DIAM[kind] = float(max(np.ptp(P[..., 0]), np.ptp(P[..., 2])))
    return _DIAM[kind]


def tris_of(kind):
    from models import trees
    return len(trees.templates(kind)[0][0])


def zone_trees(frame, data, keep=None):
    """Dataset trees in zone coordinates -> list of dicts {kind, x, z, h, w (crown m), variant, tint, proto, key}.
    keep(x, z) -> bool mask limits them (e.g. to the zone's chunks)."""
    from models import trees
    zx, zz = frame.xz(data["x"], data["z"])
    ok = data["h"] >= MIN_H
    if keep is not None:
        ok &= keep(zx, zz)
    out = []
    step = 2 * math.pi / trees.N_YAW
    for i in np.nonzero(ok)[0]:
        fam = family(str(data["proto"][i]))
        kind, rgb = SPECIES.get(fam, ("shade_lean", None))
        t = float(data["tint"][i])
        tint = None
        if rgb is not None or abs(t - 1.0) > 0.01:
            tint = tuple(round(c * t, 3) for c in (rgb or (1.0, 1.0, 1.0)))
        # glTF yaw is about +Y; our yaw variants are 60 deg apart (the sign only mirrors a random variant)
        out.append({"kind": kind, "x": float(zx[i]), "z": float(zz[i]), "h": float(data["h"][i]),
                    "w": float(data["w"][i]), "variant": int(round(float(data["yaw"][i]) / step)) % trees.N_YAW,
                    "tint": tint, "proto": str(data["proto"][i])})
        out[-1]["key"] = (KEY0 + int(i)) * trees.N_YAW + out[-1]["variant"]     # instance() picks key % N_YAW
    return out


def thin(tr, cs, chunk_tris=CHUNK_TRIS, outer_tris=OUTER_TRIS, core=None, room=None, hot=None, hot_tris=None,
         avenue=None, exact_room=None, boost=None):
    """Fit the trees to the PSP budget per chunk: merge the woods crowns, then switch to the lean models (smallest
    first; always outside `core`, the zone's core-campus polygon), then drop the smallest trees. Palms (avenues and
    rows) go first and keep the whole row past the chunk budget, up to the chunk's headroom.
    room(ck) -> the chunk's tri headroom left by its buildings and landmarks: the trees never take more than that
    (at least MIN_ROOM; the trees past the headroom come out procedural, so enforce_budget halves them before it
    touches the chunk's facades or decals).
    hot: polygon of the GE-critical views (the bench spots): chunks touching it get hot_tris (or hot_tris(chunk box))
    and keep the planted inventory species before the generic woods (oaks, eucalyptus, redwoods), so those views
    stay within budget.
    avenue: the part of `hot` whose palms still stay whole (Palm Drive: the woods thin harder, the avenue stays).
    exact_room(ck) -> tris the chunk keeps for its palms over its cap (build_zone near_cap_areas `room`, the Inner
    Quad's planter palms), or None: only its palms stay (never spare: build_zone re-adds them in order after the
    budget); its other trees feed the far blobs only.
    boost(chunk box) -> a bigger tree budget for the chunk, or None (Lake Lagunita's rim: the woods round the open
    basin are the view there); still capped by room.
    Mutates kinds; returns (kept, stats, dropped): the dropped trees still feed the far canopy blobs."""
    stats = {"merged": 0, "lean": 0, "dropped": 0}
    dropped = []
    by_chunk = {}
    for t in tr:
        by_chunk.setdefault((math.floor(t["x"] / cs), math.floor(t["z"] / cs)), []).append(t)
    kept = []
    for ck, ts in sorted(by_chunk.items()):
        inner = core is None or core.intersects(shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs))
        budget = chunk_tris if inner else outer_tris
        is_hot = hot is not None and hot.intersects(shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs))
        for t in ts:
            t["hot"] = is_hot
        box = shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs)
        if is_hot and hot_tris is not None:
            budget = min(budget, hot_tris(box) if callable(hot_tris) else hot_tris)
        if not is_hot or (avenue is not None and avenue.intersects(box)):
            # avenues (Palm Drive): the palms stay whole, past the chunk budget
            budget = max(budget, sum(tris_of(t["kind"]) for t in ts if t["kind"] in PALMS))
        if boost is not None and not is_hot and boost(box):
            budget = max(budget, int(boost(box)))
        spare_from = None
        fixed = exact_room(ck) if exact_room is not None else None
        if fixed is not None:           # the room was granted for these trees: it overrides the hot view budget
            budget = int(fixed)
        elif room is not None:
            r = int(room(ck))
            budget = min(budget, max(MIN_ROOM, r))
            spare_from = max(r - SPARE_MARGIN, 0)
        for t in ts:
            t["core"] = inner
        # palms first (rows and avenues, never thinned before the woods); hot views: then the planted inventory
        if is_hot:
            ts.sort(key=lambda t: (t["kind"] not in PALMS, family(t["proto"]) in GENERIC, -(t["h"] * t["w"])))
        else:
            ts.sort(key=lambda t: (t["kind"] not in PALMS, -(t["h"] * t["w"])))
        if fixed is not None:           # the granted room is for the planter palms: the rest only feed the far blobs
            dropped += [t for t in ts if t["kind"] not in PALMS]
            stats["dropped"] += sum(t["kind"] not in PALMS for t in ts)
            ts = [t for t in ts if t["kind"] in PALMS]
        if len(ts) > 1:
            pts = shapely.points([(t["x"], t["z"]) for t in ts])
            idx = shapely.STRtree(pts)
            gone = np.zeros(len(ts), bool)
            for i, t in enumerate(ts):          # biggest first: absorb the smaller woods trees under its crown
                if gone[i] or t["kind"] not in MERGE_KINDS:
                    continue
                for j in idx.query(pts[i], predicate="dwithin", distance=MERGE_R * t["w"]):
                    if j > i and not gone[j] and ts[j]["kind"] in MERGE_KINDS and ts[j]["h"] <= t["h"] * 1.1:
                        gone[j] = True
                        stats["merged"] += 1
            ts = [t for t, g in zip(ts, gone) if not g]
        n = sum(tris_of(t["kind"]) for t in ts)
        for t in reversed(ts):                   # lean models, smallest first (every tree outside the core)
            if inner and n <= budget:
                break
            lean = LEAN.get(t["kind"])
            if lean:
                n -= tris_of(t["kind"]) - tris_of(lean)
                t["kind"] = lean
                stats["lean"] += 1
        while n > budget and ts:                 # the smallest trees go first
            t = ts.pop()
            n -= tris_of(t["kind"])
            stats["dropped"] += 1
            dropped.append(t)
        if spare_from is not None:               # past the headroom (the MIN_ROOM floor): cut before the facades
            acc = 0
            for t in ts:
                acc += tris_of(t["kind"])
                t["spare"] = acc > spare_from
        kept += ts
    return kept, stats, dropped


def tint_abgr(C, rgb):
    """Multiply packed abgr colours by an rgb factor."""
    from zone_common import pack_abgr
    C = np.asarray(C, np.uint32)
    f = np.stack([(C >> s) & 255 for s in (0, 8, 16)], -1).astype(np.float64) / 255.0
    return pack_abgr(np.clip(f * np.asarray(rgb, float), 0, 1))


def replace(tree_pts, Z, report, log=print, used=None, cap=None, exact_room=None, blocked=None):
    """build_zone hook: tree_pts [(kind, x, z, h, key, procedural, ...)] -> ours outside the dataset cover plus the
    dataset's trees, as (kind, x, z, h, key, spare, {"w": width_scale, "blob_w": far-blob width, "tint": rgb}); trees
    thin() dropped come as (..., {"far_only": True, "blob_w": ...}): far blobs only, no near mesh or collider."""
    opts = Z.cfg.get("ocm_trees") or {}
    opts = opts if isinstance(opts, dict) else {}
    if not CSV.is_file() or not PROTO_GLB.is_file():
        log(f"ocm trees: {CSV} or {PROTO_GLB} missing (download vegetation/ from {O.BASE_URL}); keeping ours")
        return tree_pts
    frame = O.Frame(Z.proj)
    data = load_trees()
    cov = coverage(frame, data)
    cx0, cz0, cx1, cz1 = Z.chunk_range
    cs = Z.cs

    def keep(x, z):
        return (x >= cx0 * cs) & (x < (cx1 + 1) * cs) & (z >= cz0 * cs) & (z < (cz1 + 1) * cs)
    tr = zone_trees(frame, data, keep)
    n_blocked = 0
    if blocked is not None and tr:      # build_zone drops trees inside buildings: thin only the ones that stand
        inside = shapely.contains_xy(blocked, [t["x"] for t in tr], [t["z"] for t in tr])
        n_blocked = int(inside.sum())
        tr = [t for t, b in zip(tr, inside) if not b]
    core = shapely.Polygon([Z.proj.fwd(lat, lon) for lat, lon in Z.cfg["polygon"]]) if Z.cfg.get("polygon") else None
    room = None
    if used is not None and cap is not None:      # used(ck): tris already in the chunk (buildings, landmarks)
        cap_of = cap if callable(cap) else (lambda ck: cap)     # cap(ck): the chunk's near cap (near_cap_areas)
        room = lambda ck: cap_of(ck) - used(ck) - int(opts.get("reserve", RESERVE))
    hot = avenue = None
    hot_tris = int(opts.get("hot_tris", CHUNK_TRIS))
    # hot spots (zone metres): [x, z] or {at: [x, z], r_m, tris, far_palms}; far_palms: palm far silhouettes in
    # its chunks (0 for the GE-critical views; null = an avenue whose palms stay whole, near and far)
    spots = []
    for p in opts.get("hot") or ():
        p = p if isinstance(p, dict) else {"at": p}
        spots.append((shapely.Point(*p["at"][:2]).buffer(float(p.get("r_m", opts.get("hot_r_m", 150.0)))),
                      p.get("far_palms", opts.get("hot_far_palms", HOT_FAR_PALMS)), int(p.get("tris", hot_tris))))
    if spots:
        hot = shapely.union_all([g for g, _, _ in spots])
        if any(n is None for _, n, _ in spots):
            avenue = shapely.union_all([g for g, n, _ in spots if n is None])
        hot_tris = lambda box: min(b for g, _, b in spots if g.intersects(box))
    # boost spots: {at: [x, z], r_m, tris}: chunks touching them get at least tris (never the hot views)
    boosts = [(shapely.Point(*p["at"][:2]).buffer(float(p.get("r_m", 150.0))), int(p["tris"])) for p in opts.get("boost") or ()]
    boost = (lambda box: max([b for g, b in boosts if g.intersects(box)], default=None)) if boosts else None

    def palms_of(t):                     # far palm silhouettes allowed in a hot tree's chunk (fewest of its spots)
        if not t.get("hot"):
            return None
        ck = (math.floor(t["x"] / cs), math.floor(t["z"] / cs))
        box = shapely.box(ck[0] * cs, ck[1] * cs, (ck[0] + 1) * cs, (ck[1] + 1) * cs)
        ns = [n for g, n, _ in spots if g.intersects(box) and n is not None]
        return int(min(ns)) if ns else None
    kept, st, dropped = thin(tr, cs, int(opts.get("chunk_tris", CHUNK_TRIS)), int(opts.get("outer_tris", OUTER_TRIS)),
                             core, room, hot, hot_tris, avenue,
                             None if exact_room is None else
                             (lambda ck: None if exact_room(ck) is None else
                              min(int(exact_room(ck)), int(opts.get("room_max", 10 ** 6)))), boost)
    far_cell = float(opts.get("outer_far_cell_m", OUTER_FAR_CELL))
    core_cell = float(opts.get("core_far_cell_m", CORE_FAR_CELL))
    ours = [p for p in tree_pts if not shapely.contains_xy(cov, p[1], p[2])]
    out = list(ours)
    kinds = {}
    for t in kept:
        d = max(t["h"] * template_diam(t["kind"]), 0.1)
        ws = max(0.45, min(MAX_WS, 2 * MAX_CROWN_R / d, t["w"] / d))
        # zone_far blobs use crown radius = h * width * 0.35
        out.append((t["kind"], t["x"], t["z"], t["h"], t["key"], bool(t.get("spare")),
                    {"w": ws, "blob_w": min(t["w"], 2 * MAX_CROWN_R) / (0.7 * t["h"]), "tint": t["tint"],
                     "far_cell": core_cell if t.get("core", True) else far_cell,
                     "far_palm_max": palms_of(t)}))
        kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
    for t in dropped:          # no near mesh, but the far canopy keeps their mass
        out.append((t["kind"], t["x"], t["z"], t["h"], t["key"], False,
                    {"far_only": True, "blob_w": min(t["w"], 2 * MAX_CROWN_R) / (0.7 * t["h"]), "far_cell": core_cell if t.get("core", True) else far_cell,
                     "far_palm_max": palms_of(t)}))
    report["ocm_trees"] = {"dataset_trees": len(tr), "in_buildings": n_blocked, "placed": len(kept), "kept_ours_outside": len(ours),
                           "replaced_ours": len(tree_pts) - len(ours), **st, "kinds": kinds,
                           "tris": int(sum(tris_of(t["kind"]) for t in kept))}
    if exact_room is not None:          # the room chunks (Inner Quad planters): what they keep, for the log
        rc = {}
        for t in kept:
            ck = (math.floor(t["x"] / cs), math.floor(t["z"] / cs))
            if exact_room(ck) is not None:
                rc.setdefault(f"{ck[0]},{ck[1]}", {}).setdefault(t["kind"], 0)
                rc[f"{ck[0]},{ck[1]}"][t["kind"]] += 1
        report["ocm_trees"]["room_chunks"] = rc
    log(f"ocm trees: {report['ocm_trees']}")
    return out
