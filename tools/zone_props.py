"""Street furniture, bike racks with parked bikes, hedges and bushes for a 3D zone.

OSM-tagged furniture (highway=street_lamp, amenity=bench / bicycle_parking / waste_basket /
fountain / drinking_water, leisure=picnic_table, man_made=flagpole, tourism=artwork) is always
placed (priority 0). Procedural furniture along campus footways, hedges and foundation bushes
are priority 1 and get thinned first when a chunk is over its triangle cap. Density follows
zone_detail.walk_density (most detail where people walk)."""
import collections
import math

import numpy as np
import shapely
from shapely.geometry import LineString, Point

import pnfmt as F
from models import fountain, props
from zone_detail import walk_density
from zone_lights import lamp_overlay

PATH_KINDS = ("footway", "pedestrian", "path", "cycleway")
LAMP_SPACING = 26.0
BENCH_SPACING = 38.0
HEDGE_SEG = 7.0
BUSH_STEP = 4.2


def _line_xz(wy, proj):
    x, z = proj.fwd([c[0] for c in wy["coords"]], [c[1] for c in wy["coords"]])
    if len(x) < 2:
        return None
    return LineString(np.column_stack([x, z]))


class _Paths:
    """Nearest footway lookup: direction of the path nearest to a point."""

    def __init__(self, lines):
        self.lines = lines
        self.tree = shapely.STRtree(lines) if lines else None

    def nearest(self, x, z, maxd=25.0):
        if self.tree is None:
            return None
        p = Point(x, z)
        i = self.tree.nearest(p)
        if i is None:
            return None
        ln = self.lines[int(i)]
        d = ln.distance(p)
        if d > maxd:
            return None
        s = ln.project(p)
        a = ln.interpolate(max(0.0, s - 1.0))
        b = ln.interpolate(min(ln.length, s + 1.0))
        q = ln.interpolate(s)
        dx, dz = b.x - a.x, b.y - a.y
        n = math.hypot(dx, dz) or 1.0
        return dx / n, dz / n, q.x, q.y, d


def _add(chunks, Z, x, z, P, C, prio, lamp=False):
    ck = Z.chunk_of(x, z)
    if ck in chunks and len(P):
        chunks[ck].props.append((P, C, prio))
        if lamp:
            chunks[ck].prop_lights[id(P)] = lamp_overlay(P[6:12])  # lens follows the six pole triangles
        return True
    return False


def is_statue(t):
    """An OSM statue node: a figure on a plinth (props 'statue'), not an abstract sculpture or a plaque."""
    return (t.get("tourism") == "artwork" and t.get("artwork_type") == "statue") or \
        (t.get("historic") == "memorial" and t.get("memorial") == "statue")


def place_all(chunks, Z, T, ways, polys, nodes, free, campus_xy, hard_u, road_free, bld_u, buildings, univ_u, *, procedural=True,
              bike_occupancy=None, structure_xz=()):
    """structure_xz: [(x, z)] of the campus yaml structures (statues, memorials); an OSM statue within 15 m of one
    is the same monument and is left to the structure."""
    cnt = collections.Counter()
    proj = Z.proj
    rng = np.random.default_rng(4242)
    path_lines, path_w = [], []
    for wy in ways:
        t = wy["tags"]
        if t.get("highway") not in PATH_KINDS or t.get("footway") == "crossing" or t.get("tunnel") \
                or t.get("indoor") == "yes" or t.get("area") == "yes":
            continue
        ln = _line_xz(wy, proj)
        if ln is not None and ln.length > 1.0:
            path_lines.append(ln)
            path_w.append(2.0 if t.get("footway") == "sidewalk" else (5.0 if t["highway"] == "pedestrian" else 2.4))
    paths = _Paths(path_lines)
    y_at = lambda x, z: float(T.y_at(x, z))

    fountain_polys = [f["xz"] for f in polys if f["tags"].get("amenity") == "fountain"]
    fountain_u = shapely.union_all(fountain_polys).buffer(6.0) if fountain_polys else None
    rodin = [f["xz"] for f in polys if "Rodin" in f["tags"].get("name", "")]
    rodin_u = shapely.union_all(rodin).buffer(2.0) if rodin else None

    # ------------------------------------------------------------ OSM-tagged furniture
    lamp_pts = []
    if nodes:
        nx, nz = proj.fwd([n["lat"] for n in nodes], [n["lon"] for n in nodes])
    for n, x, z in zip(nodes, nx if nodes else [], nz if nodes else []):
        x, z = float(x), float(z)
        t = n["tags"]
        if Z.chunk_of(x, z) not in chunks:
            continue
        if bld_u is not None and bld_u.contains(Point(x, z)):
            continue                                           # indoor furniture
        y = y_at(x, z)
        r = (n["id"] * 2654435761) % 1000 / 1000.0
        near = paths.nearest(x, z)
        if t.get("highway") == "street_lamp":
            P, C = props.instance("lamp", x, y, z, 0.0)
            if _add(chunks, Z, x, z, P, C, 0, lamp=True):
                cnt["lamp_osm"] += 1
                lamp_pts.append((x, z))
        elif t.get("amenity") == "bench" or t.get("leisure") == "picnic_table":
            kind = "bench" if t.get("amenity") == "bench" else "picnic"
            yaw = math.degrees(math.atan2(near[2] - x, -(near[3] - z))) if near and near[4] > 0.3 else 360 * r
            P, C = props.instance(kind, x, y, z, yaw)
            if _add(chunks, Z, x, z, P, C, 0):
                cnt[kind + "_osm"] += 1
        elif t.get("amenity") == "bicycle_parking":
            try:
                cap = int(str(t.get("capacity", "8")).split(";")[0])
            except ValueError:
                cap = 8
            cap = max(4, min(cap, 24))
            yaw = math.degrees(math.atan2(near[1], near[0])) if near else 360 * r
            nb = _rack_row(chunks, Z, x, z, y, yaw, cap, n["id"], rng, occ=bike_occupancy)
            cnt["rack_osm"] += 1
            cnt["bikes"] += nb
        elif t.get("amenity") in ("waste_basket", "recycling"):
            P, C = props.instance("bin", x, y, z, 360 * r)
            if _add(chunks, Z, x, z, P, C, 0):
                cnt["bin_osm"] += 1
        elif t.get("amenity") == "fountain":
            if fountain_u is not None and fountain_u.contains(Point(x, z)):
                continue                                       # mapped as an area (Claw, Tanner, ...)
            P, C = fountain.basin(2.2).transformed(yaw_deg=0, tx=x, ty=y - 0.05, tz=z).bake()
            if _add(chunks, Z, x, z, P, C, 0):
                cnt["fountain_osm"] += 1
        elif t.get("amenity") == "drinking_water":
            P, C = props.instance("bollard", x, y, z, 0.0)
            if _add(chunks, Z, x, z, P, C, 0):
                cnt["drinking_water"] += 1
        elif t.get("man_made") == "flagpole":
            P, C = props.instance("flagpole", x, y, z, 0.0)
            if _add(chunks, Z, x, z, P, C, 0):
                cnt["flagpole"] += 1
        elif t.get("tourism") == "artwork" or is_statue(t):
            if rodin_u is not None and rodin_u.contains(Point(x, z)):
                continue
            if t.get("name") == "The Burghers of Calais":
                continue                                       # a landmark model (zone_landmarks)
            if any(math.hypot(x - sx, z - sz) < 15.0 for sx, sz in structure_xz):
                continue                                       # modelled as a campus structure
            if is_statue(t):
                yaw = math.degrees(math.atan2(near[2] - x, -(near[3] - z))) if near and near[4] > 0.3 else 360 * r
                stone = str(t.get("material", "")).lower() in props.STONE_MATERIALS
                P, C = props.instance("statue", x, y, z, yaw, variant=int(stone))
                kind = "statue"
            else:
                P, C = props.instance("artwork", x, y, z, 360 * r)
                kind = "artwork"
            if _add(chunks, Z, x, z, P, C, 0):
                cnt[kind] += 1

    # bicycle parking areas: rows of racks along the area's long axis
    for f in polys:
        if f["tags"].get("amenity") != "bicycle_parking":
            continue
        g = f["xz"]
        if g.area < 4 or g.area > 3000:
            continue
        mrr = g.minimum_rotated_rectangle
        c = list(mrr.exterior.coords)[:4]
        e1 = (c[1][0] - c[0][0], c[1][1] - c[0][1])
        e2 = (c[2][0] - c[1][0], c[2][1] - c[1][1])
        (lx, lz), (sx, sz) = (e1, e2) if math.hypot(*e1) >= math.hypot(*e2) else (e2, e1)
        L, W = math.hypot(lx, lz), math.hypot(sx, sz)
        ux, uz, vx, vz = lx / L, lz / L, sx / max(W, 1e-6), sz / max(W, 1e-6)
        yaw = math.degrees(math.atan2(uz, ux))
        cen = g.centroid
        rows = max(1, min(3, int(W // RACK_ROW_PITCH)))
        per = max(1, min(6, int(L // 3.3)))
        for i in range(rows):
            for j in range(per):
                s = (j - (per - 1) / 2) * 3.3
                d = (i - (rows - 1) / 2) * RACK_ROW_PITCH
                x, z = cen.x + ux * s + vx * d, cen.y + uz * s + vz * d
                cnt["bikes"] += _rack_row(chunks, Z, x, z, y_at(x, z), yaw, 8, f["id"] * 31 + i * 7 + j, rng,
                                             occ=bike_occupancy)
                cnt["rack_area"] += 1

    if not procedural:
        for f in polys:
            if f["tags"].get("amenity") != "fountain" or f["xz"].area < 5:
                continue
            mesh, (x, z), _ = fountain.from_footprint("basin", f["xz"], lambda x, z: y_at(x, z) + 0.1)
            P, C = mesh.bake()
            if _add(chunks, Z, x, z, P, C, 0):
                cnt["fountain_area"] += 1
        return cnt

    # ------------------------------------------------------------ procedural, along campus footways
    lamp_tree = shapely.STRtree(shapely.points(lamp_pts)) if lamp_pts else None
    for li, (ln, w) in enumerate(zip(path_lines, path_w)):
        L = ln.length
        if L < 8:
            continue
        mid = ln.interpolate(0.5, normalized=True)
        if not campus_xy(np.array([mid.x]), np.array([mid.y]))[0]:
            continue
        ss = np.arange(LAMP_SPACING * 0.5, L, LAMP_SPACING / 2.0)       # candidate stations
        for k, s in enumerate(ss):
            p = ln.interpolate(s)
            q = ln.interpolate(min(L, s + 0.8))
            dx, dz = q.x - p.x, q.y - p.y
            nrm = math.hypot(dx, dz)
            if nrm < 1e-6:
                continue
            ux, uz = dx / nrm, dz / nrm
            side = 1 if (k + li) % 2 else -1
            dens = float(walk_density(np.array([p.x]), np.array([p.y]), np.array([True]))[0])
            u = rng.random(4)
            # lamp every LAMP_SPACING (alternating sides)
            if k % 2 == 0 and u[0] < min(1.0, dens * 1.5):
                off = w / 2 + 0.6
                x, z = p.x - uz * off * side, p.y + ux * off * side
                if free(np.array([x]), np.array([z]), margin_bld=False)[0] and \
                        (lamp_tree is None or len(lamp_tree.query(Point(x, z), predicate="dwithin", distance=12.0)) == 0):
                    P, C = props.instance("lamp", x, y_at(x, z), z, 0.0)
                    if _add(chunks, Z, x, z, P, C, 1, lamp=True):
                        cnt["lamp"] += 1
            # benches facing the path, some with a bin
            if k % 3 == 1 and u[1] < dens * 0.75:
                off = w / 2 + 0.75
                x, z = p.x + uz * off * side, p.y - ux * off * side
                if free(np.array([x]), np.array([z]), margin_bld=False)[0]:
                    yaw = math.degrees(math.atan2(p.x - x, -(p.y - z)))
                    P, C = props.instance("bench", x, y_at(x, z), z, yaw)
                    if _add(chunks, Z, x, z, P, C, 1):
                        cnt["bench"] += 1
                    if u[2] < 0.4:
                        bx, bz = x + ux * 1.6, z + uz * 1.6
                        P, C = props.instance("bin", bx, y_at(bx, bz), bz, yaw)
                        if _add(chunks, Z, bx, bz, P, C, 1):
                            cnt["bin"] += 1
            # low box hedges along the busiest paths
            if dens > 0.7 and u[3] < 0.22 and s + HEDGE_SEG < L:
                off = w / 2 + 0.9
                e = ln.interpolate(s + HEDGE_SEG)
                hs = -side
                x0, z0 = p.x - uz * off * hs, p.y + ux * off * hs
                x1, z1 = e.x - uz * off * hs, e.y + ux * off * hs
                xm, zm = (x0 + x1) / 2, (z0 + z1) / 2
                if free(np.array([x0, xm, x1]), np.array([z0, zm, z1]), margin_bld=False).all():
                    P, C = props.hedge(x0, z0, x1, z1, min(y_at(x0, z0), y_at(x1, z1)))
                    if _add(chunks, Z, xm, zm, P, C, 1):
                        cnt["hedge"] += 1

    # ------------------------------------------------------------ foundation bushes
    for f in buildings:
        g = f["xz"]
        c = g.centroid
        if Z.chunk_of(c.x, c.y) not in chunks:
            continue
        campus = bool(campus_xy(np.array([c.x]), np.array([c.y]))[0])
        dens = float(walk_density(np.array([c.x]), np.array([c.y]), np.array([campus]))[0])
        keep = dens * 0.75 if campus else 0.12
        if keep < 0.05 or g.area < 40:
            continue
        for p in (g.geoms if hasattr(g, "geoms") else [g]):
            ring = shapely.geometry.polygon.orient(p, 1.0).exterior
            L = ring.length
            if L < 10:
                continue
            ss = np.arange(1.5, L - 1.0, BUSH_STEP)
            pts = [ring.interpolate(s) for s in ss]
            nxt = [ring.interpolate(min(L, s + 0.5)) for s in ss]
            xs, zs = [], []
            for a, b in zip(pts, nxt):
                dx, dz = b.x - a.x, b.y - a.y
                n = math.hypot(dx, dz) or 1.0
                # CCW exterior: outside is to the right of the direction of travel
                xs.append(a.x + dz / n * 1.15); zs.append(a.y - dx / n * 1.15)
            xs, zs = np.array(xs), np.array(zs)
            ok = free(xs, zs, margin_bld=False) & (rng.random(len(xs)) < keep)
            for i in np.nonzero(ok)[0]:
                wsc = 1.0 + 0.8 * rng.random()
                P, C = props.instance("bush", xs[i], y_at(xs[i], zs[i]) - 0.1, zs[i], 360 * rng.random(),
                                      scale=(wsc, 0.8 + 0.6 * rng.random(), wsc), variant=int(rng.random() * 2))
                if _add(chunks, Z, xs[i], zs[i], P, C, 1):
                    cnt["bush"] += 1
    return cnt


BIKE_OFFSET = 0.62          # rail -> parked bike centre (m): the front hub (0.52 m ahead of the centre) at the rail
RACK_ROW_PITCH = 3.4        # parallel double-sided racks in a bike-parking area: 2 x 1.5 m of bikes + an aisle


def _rack_row(chunks, Z, x, z, y, yaw, cap, key, rng, occ=None):
    """One 3 m rack (or several along the yaw axis for big capacities) with parked bikes on both
    sides at ~75% occupancy (occ(chunk) -> occupancy overrides it: the densest views' PSP budget).
    Returns the number of bikes placed."""
    keep = 0.75 if occ is None else float(occ(Z.chunk_of(x, z)))
    n_racks = max(1, int(math.ceil(cap / 8.0)))
    th = math.radians(yaw)
    ux, uz = math.cos(th), math.sin(th)
    nb = 0
    for k in range(n_racks):
        s = (k - (n_racks - 1) / 2) * 3.4
        rx, rz = x + ux * s, z + uz * s
        P, C = props.instance("rack", rx, y, rz, yaw)
        _add(chunks, Z, rx, rz, P, C, 0)
        for j, t in enumerate(np.arange(-1.2, 1.25, 0.8)):
            for side in (-1, 1):
                if rng.random() > keep:
                    continue
                # front wheel in the rail, the bike standing out from it on its own side (the old 0.25 m offset
                # put the 1.7 m bikes of both sides through each other: walk-QA's "fields of shards")
                bx, bz = rx + ux * (t + 0.2 * side), rz + uz * (t + 0.2 * side)
                bx += -uz * BIKE_OFFSET * side
                bz += ux * BIKE_OFFSET * side
                P, C = props.instance("bike", bx, y, bz, yaw + (180.0 if side > 0 else 0.0) + (rng.random() - 0.5) * 6.0,
                                      variant=int(rng.random() * 8))
                if _add(chunks, Z, bx, bz, P, C, 0):
                    nb += 1
    return nb
