"""Street-level facade detail for near-LOD campus buildings, by style class (docs/CAMPUS_STYLES.md).

Cheap geometry on top of the in-plane facade of zone_buildings.detailed_building:

  gothic      pointed-arch (window_gothic) casements in a tight rhythm, buttress strips with sloped caps between
              bays, a drip course over the ground floor; flat roofs and towers get a crenellated parapet and corner
              pinnacles
  georgian    regular sash rhythm with white lintels, a white cornice band, a pedimented portico on the main
              entrance of big halls (door case and steps on the others)
  beaux_arts  rusticated ground storey under a string course, pilasters between the upper bays of the entrance
              front, a heavy cornice, a columned portico on the main entrance
  modern      continuous ribbon windows (window_ribbon), a parapet coping, a flat entrance canopy
  brutalist   deep window reveals (0.45 m), a heavy fascia band
  curtain     glass curtain wall: coping and a dark base band

Entrances (doors, steps, porticos) go on the side facing the nearest path: OSM `entrance=*` nodes on the outline
first, then walkways that end at the building, then the closest walkway or road. Every surface is a quad or a
triangle fan; nothing is coplanar with the wall it sits on (>= 0.12 m proud), so the PSP's 16-bit depth buffer
does not fight. Extras are only built at facade level 2 (near buildings); the budget code drops them first when
it lowers a building's level.
"""
import collections
import math

import numpy as np
import shapely
import shapely.ops
from shapely.geometry import Point
from shapely.geometry.polygon import orient as shp_orient

import campus_config
from zone_common import Mesh, earcut_polygon, hexrgb

CLASSES = ("gothic", "georgian", "beaux_arts", "modern", "brutalist", "curtain", "plain")
FAMILY_CLASS = {
    "campus_collegiate_gothic": "gothic", "campus_pacific_nw": "gothic",
    "campus_georgian_red_brick": "georgian", "campus_southern_red_brick": "georgian",
    "campus_big_ten_brick_limestone": "georgian", "campus_british_red_brick_portland_stone": "georgian",
    "campus_beaux_arts_buff_brick": "beaux_arts", "campus_neoclassical_limestone": "beaux_arts",
    "campus_spanish_colonial": "beaux_arts", "campus_texas_limestone_red_tile": "beaux_arts",
    "campus_indian_campus": "beaux_arts",
    "campus_midcentury_modern_concrete": "brutalist", "campus_urban_modern": "modern",
    "campus_chinese_campus": "plain",
}
BRICK = {"brick_red", "brick_buff", "brick_flemish"}
STONE = {"limestone_ashlar", "sandstone_ashlar", "rusticated_stone", "marble_panel"}
CONCRETE = {"concrete", "concrete_board", "precast_panel"}
MODERN_TYPES = {"parking", "garage", "garages", "industrial", "warehouse", "hospital", "sports_hall",
                "sports_centre", "retail", "commercial", "office", "greenhouse", "service", "transportation"}

# FacadeStyle overrides per class (window size / rhythm / plinth); spacing is the bay width
PARAMS = {
    "gothic": dict(win_w=1.1, win_h=2.2, spacing=3.3, cornice=0.3, win_frac=0.66),
    "georgian": dict(win_w=1.1, win_h=1.95, spacing=3.1, cornice=0.3, win_frac=0.6),
    "beaux_arts": dict(win_w=1.3, win_h=2.35, spacing=3.7, cornice=0.4, plinth_h=1.0, first_sill=1.3, win_frac=0.64),
    "modern": dict(cornice=0.3, ribbon_rows=99, ribbon_min=3.0),
    "brutalist": dict(win_w=1.8, win_h=1.7, spacing=3.4, cornice=0.25, reveal=0.5, win_frac=0.6),
    "curtain": {}, "plain": {},
}
DOOR_OAK = hexrgb("#4E3A2A")
DOOR_PAINT = hexrgb("#2E3B33")          # Georgian painted doors (dark green-black)
DOOR_GLASS = hexrgb("#3A4650")
WHITE_TRIM = hexrgb("#ECE9E1")
STEP_STONE = hexrgb("#B9B4AA")
PLAIN_COLOURS = (DOOR_OAK, DOOR_PAINT, DOOR_GLASS)      # untextured near faces (finish_mesh plain_colours)
DOOR_ROADS = {"residential", "service", "unclassified", "tertiary", "secondary", "primary", "living_street", "pedestrian"}
NEAR_EVERYWHERE = {"modern"}            # ribbon facades are as cheap as level-1 ribbons: level 2 campus-wide
TRIM_MATERIAL = {"gothic": "limestone_ashlar", "georgian": "stucco", "beaux_arts": "limestone_ashlar",
                 "modern": "concrete", "brutalist": "concrete_board", "curtain": "concrete", "plain": "stucco"}
EXTRA_TRIS_MAX = 900
STATS = collections.Counter()           # build log: extra triangles by class, doors placed                    # per building part, a guard against huge outlines


# ------------------------------------------------------------------ classification
def campus_class(profile_id, style=None):
    """Facade class of a campus profile: an explicit `facade_class` in the style block, else the family's."""
    if style and style.get("facade_class") in CLASSES:
        return style["facade_class"]
    seen = 0
    while profile_id and seen < 8:
        if profile_id in FAMILY_CLASS:
            return FAMILY_CLASS[profile_id]
        profile_id, _ = campus_config._read_profile(profile_id)
        seen += 1
    return "plain"


def building_class(campus_cls, finish, tags, style):
    wall = finish["wall"]["name"]
    if tags.get("_facade") in PARAMS:       # the building's archetype (tools/building_class.py) picked it
        return "curtain" if wall == "glass_curtain" else tags["_facade"]
    if wall == "glass_curtain":
        return "curtain"
    year = str(tags.get("start_date", tags.get("building:start_date", ""))).strip()[:4]
    modern = (tags.get("building") in MODERN_TYPES or (year.isdigit() and int(year) >= int(style.get("modern_after", 1950)))
              or wall in CONCRETE or wall == "metal_roof")
    if wall == "concrete_board" or (modern and campus_cls == "brutalist" and wall in CONCRETE):
        return "brutalist"
    if modern:
        return "modern"
    if campus_cls in ("modern", "brutalist"):
        return "modern"
    if campus_cls == "gothic" and wall in BRICK:
        return "georgian"
    if campus_cls == "georgian" and wall in STONE:
        return "beaux_arts"
    if campus_cls in ("georgian", "beaux_arts") and wall == "gothic_rubble":
        return "gothic"
    return campus_cls


# level-1 bay tiles (tools/textures/make_facade_tiles.py) per class; curtain walls stay glass, plain keeps ribbons
BAY_MATERIAL = {"gothic": "bay_gothic", "georgian": "bay_georgian", "beaux_arts": "bay_classical",
                "modern": "bay_modern", "brutalist": "bay_brutalist"}


def bay_colour(wall):
    """The wall colour nudged by 0.004 in blue: a key finish_mesh can tell from the plain wall (atol 1e-3)."""
    c = np.array(wall, float)
    c[2] += -0.004 if c[2] > 0.5 else 0.004
    return c


FACADE_PARAM_KEYS = {"win_w", "win_h", "spacing", "win_frac", "cornice"}


def apply_style(st, cls, overrides=None):
    """Restyle st for its facade class; a campus style's `facade_params: {<class>: {win_w, win_h, spacing,
    win_frac, cornice, bay}}` adjusts the class's window proportions (Boston College's tall Gothic lights); `bay`
    (the level-1 bay tile) is picked in prepare."""
    params = dict(PARAMS.get(cls, {}))
    params.update({k: float(v) for k, v in ((overrides or {}).get(cls) or {}).items() if k in FACADE_PARAM_KEYS})
    for key, value in params.items():
        setattr(st, key, value)
    if cls == "georgian":
        st.trim = WHITE_TRIM.copy() if st.trim.mean() > 0.6 else st.trim
    st.flat_sink = [] if cls == "brutalist" else None
    return st


def prepare(st, cls, finish, tags, footprint, height, roof_col, landmark, entrances, y_at):
    """Set up one campus building for facade detail: restyle st, pick its window/trim/base tiles -> facade info
    for build_zone.make_building (None for landmarks, which carry their own parametric detail)."""
    import campus_buildings
    mats = campus_buildings.materials()
    apply_style(st, cls, finish.get("facade_params"))
    if cls == "modern":
        st.ribbon = True
        finish["window"] = mats["window_ribbon"]
        # opt-in vertical glazing: tall window strips between piers instead of storey ribbons (OSM / osm_edits
        # `facade:glazing=vertical` on the building, or the campus's facade_params.modern.vertical)
        if tags.get("facade:glazing") == "vertical" or ((finish.get("facade_params") or {}).get("modern") or {}).get("vertical"):
            st.vertical = True
    finish["trim"] = mats[TRIM_MATERIAL[cls]]
    finish["base"] = mats["rusticated_stone"] if cls == "beaux_arts" else None
    # a campus can pick its own bay tile for a class (facade_params.gothic.bay: bay_gothic_tracery, the tall
    # traceried lancet of Boston College, Yale and Princeton); the rest keep the class's default tile
    bay = ((finish.get("facade_params") or {}).get(cls) or {}).get("bay") or BAY_MATERIAL.get(cls)
    if getattr(st, "vertical", False) and not ((finish.get("facade_params") or {}).get(cls) or {}).get("bay"):
        bay = "bay_modern_vertical"     # level 1 and the last budget step keep the tall strips (id 61)
    if bay in mats:         # level 1 (mid distance): one bay-tiled quad per wall (zone_buildings._edge_quads)
        finish["bay"] = mats[bay]
        st.bay = bay_colour(st.wall)
    if landmark is not None or entrances is None:
        return None
    info = {"cls": cls, "index": entrances, "doors": {}, "y_at": y_at, "roof_col": np.asarray(roof_col, float),
            "base_col": None,
            "portico": (cls in ("georgian", "beaux_arts") and footprint.area >= 450 and height >= 8.5
                        and (bool(tags.get("name")) or tags.get("building") in ("university", "college", "library",
                                                                                 "public", "civic", "church")))}
    if cls == "beaux_arts" and height > 7:
        info["base_col"] = np.clip(st.wall * 0.95 + 0.03, 0, 1)
    return info


# ------------------------------------------------------------------ entrances
class EntranceIndex:
    """OSM entrance nodes and walkway lines in zone xz, for choosing door sides."""

    def __init__(self, nodes, proj, path_index, road_lines=()):
        pts, main = [], []
        for n in nodes:
            e = n["tags"].get("entrance") or ("yes" if n["tags"].get("door") else None)
            if not e or e in ("no", "emergency", "service", "garage"):
                continue
            x, z = proj.fwd(n["lat"], n["lon"])
            pts.append(Point(float(x), float(z)))
            main.append(e == "main")
        self.pts, self.main = pts, main
        self.pt_tree = shapely.STRtree(pts) if pts else None
        self.paths = path_index
        lines = [ln for ln, t in zip(path_index.lines, path_index.tags)
                 if t.get("covered") not in ("yes", "arcade") and t.get("tunnel") != "building_passage"]
        self.lines = lines + list(road_lines)
        self.n_walk = len(lines)
        self.line_tree = shapely.STRtree(self.lines) if self.lines else None

    def doors(self, poly, classical):
        """-> [(x, z, nx, nz, main)] door points on the exterior and their outward normals (at most 3)."""
        ring = poly.exterior
        out = []
        if self.pt_tree is not None:
            for i in self.pt_tree.query(poly, predicate="dwithin", distance=2.5):
                p = self.pts[int(i)]
                if ring.distance(p) <= 2.5:
                    out.append((p, self.main[int(i)]))
            out.sort(key=lambda t: not t[1])
        if not out and self.line_tree is not None:
            for i in self.line_tree.query(poly, predicate="dwithin", distance=3.0):
                if int(i) >= self.n_walk:
                    continue
                ln = self.lines[int(i)]
                for end in (Point(ln.coords[0]), Point(ln.coords[-1])):
                    if ring.distance(end) <= 3.0 and not poly.buffer(-1.0).contains(end):
                        out.append((end, False))
        if not out and self.line_tree is not None:
            idx = self.line_tree.query(poly, predicate="dwithin", distance=45.0)
            if len(idx):
                best = min((self.lines[int(i)] for i in idx), key=lambda ln: ln.distance(poly))
                out.append((best, True))
        doors = []
        for geom, main in out[:6]:
            target = geom if isinstance(geom, Point) else None
            edge = _facing_edge(poly, geom, classical and (main or not isinstance(geom, Point)))
            if edge is None:
                continue
            (a, b), s = edge
            if target is not None and not (classical and main):
                s = _project(a, b, target)
            L = math.dist(a, b)
            s = min(max(s, 1.6), L - 1.6)
            ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            x, z = a[0] + ux * s, a[1] + uz * s
            if any(math.hypot(x - d[0], z - d[1]) < 8.0 for d in doors):
                continue
            doors.append((x, z, uz, -ux, bool(main) or not doors))
            if len(doors) >= 3:
                break
        return doors


def _project(a, b, p):
    ux, uz = b[0] - a[0], b[1] - a[1]
    L2 = ux * ux + uz * uz
    return ((p.x - a[0]) * ux + (p.y - a[1]) * uz) / math.sqrt(max(L2, 1e-9))


def _facing_edge(poly, target, centred):
    """The exterior edge (>= 4 m) nearest `target` whose outside faces it -> ((a, b), s along the edge)."""
    c = np.asarray(shp_orient(poly, 1.0).exterior.coords)
    best, best_d = None, 1e18
    for a, b in zip(c[:-1], c[1:]):
        L = math.dist(a, b)
        if L < 4.0:
            continue
        mid = Point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        nx, nz = (b[1] - a[1]) / L, -(b[0] - a[0]) / L
        q = shapely.ops.nearest_points(target, mid)[0]
        facing = (q.x - mid.x) * nx + (q.y - mid.y) * nz
        d = target.distance(mid) - 0.1 * L + (0.0 if facing > 0 else 1e4)
        if d < best_d:
            best_d = d
            best = ((tuple(a), tuple(b)), L / 2 if centred else _project(a, b, q))
    return best


# ------------------------------------------------------------------ geometry helpers
class _Edges:
    def __init__(self, poly):
        self.poly = shp_orient(poly, 1.0)
        c = np.asarray(self.poly.exterior.coords)
        self.items = []
        for a, b in zip(c[:-1], c[1:]):
            L = math.dist(a, b)
            if L >= 0.3:
                ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                self.items.append((a, b, L, ux, uz, uz, -ux))      # n = right of the edge = outside

    def convex_corners(self):
        """Convex outline corners -> [(x, z, out_x, out_z)] (CCW ring: interior on the left, convex = left turn)."""
        out = []
        for i in range(len(self.items)):
            _, b0, _, ux0, uz0, nx0, nz0 = self.items[i - 1]
            _, _, _, ux1, uz1, nx1, nz1 = self.items[i]
            if ux0 * uz1 - uz0 * ux1 < 0.2:
                continue
            ox, oz = nx0 + nx1, nz0 + nz1
            k = math.hypot(ox, oz) or 1.0
            out.append((b0[0], b0[1], ox / k, oz / k))
        return out


def _wp(a, ux, uz, nx, nz, s, d, y):
    return (a[0] + ux * s + nx * d, y, a[1] + uz * s + nz * d)


def _box_on_wall(m, e, s0, s1, y0, y1, depth, col, *, top=True, bottom=False, slope=0.0, side_col=None, sides=True):
    """A block standing proud of edge e from s0..s1 along it. slope > 0 lowers the front top edge (buttress cap)."""
    a, _, _, ux, uz, nx, nz = e
    yf = y1 - slope
    f0, f1 = _wp(a, ux, uz, nx, nz, s0, depth, y0), _wp(a, ux, uz, nx, nz, s1, depth, y0)
    f2, f3 = _wp(a, ux, uz, nx, nz, s1, depth, yf), _wp(a, ux, uz, nx, nz, s0, depth, yf)
    w0, w1 = _wp(a, ux, uz, nx, nz, s0, 0.0, y0), _wp(a, ux, uz, nx, nz, s1, 0.0, y0)
    w2, w3 = _wp(a, ux, uz, nx, nz, s1, 0.0, y1), _wp(a, ux, uz, nx, nz, s0, 0.0, y1)
    sc = col if side_col is None else side_col
    m.quad(f0, f1, f2, f3, col, out=(nx, 0, nz))
    if sides:
        m.quad(w0, f0, f3, w3, sc, out=(-ux, 0, -uz))
        m.quad(f1, w1, w2, f2, sc, out=(ux, 0, uz))
    if top:
        up = (nx * slope, depth, nz * slope) if slope else (0, 1, 0)
        m.quad(f3, f2, w2, w3, col, out=up)
    if bottom:
        m.quad(w0, w1, f1, f0, col * 0.7, out=(0, -1, 0))


def _band(m, poly, y0, y1, depth, col, *, top=True, bottom=True):
    """A horizontal moulding all round the outline: vertical faces on the outline grown by `depth`, plus the
    top/bottom ledges (the annulus between outline and grown outline)."""
    outer = poly.buffer(depth, join_style="mitre", mitre_limit=2.0)
    if outer.geom_type != "Polygon" or not outer.is_valid:
        return
    outer = shp_orient(outer, 1.0)
    for ring in [outer.exterior]:
        c = np.asarray(ring.coords)
        for a, b in zip(c[:-1], c[1:]):
            L = math.dist(a, b)
            if L < 0.05:
                continue
            nx, nz = (b[1] - a[1]) / L, -(b[0] - a[0]) / L
            m.quad((a[0], y0, a[1]), (b[0], y0, b[1]), (b[0], y1, b[1]), (a[0], y1, a[1]), col, out=(nx, 0, nz))
    ann = outer.difference(poly.buffer(0))
    for part in getattr(ann, "geoms", [ann]):
        if part.geom_type != "Polygon" or part.is_empty:
            continue
        T = earcut_polygon(part)
        if not len(T):
            continue
        for y, sign, cc in ((y1, 1, col), (y0, -1, col * 0.72)) if bottom else ((y1, 1, col),):
            if sign > 0 and not top:
                continue
            P = np.stack([T[..., 0], np.full(T.shape[:2], y), T[..., 1]], -1)
            n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
            bad = n[:, 1] * sign < 0
            P[bad] = P[bad][:, [0, 2, 1]]
            m.add_arrays(P, cc)


def _prism(m, x, z, r, y0, y1, sides, col, r_top=None):
    r_top = r if r_top is None else r_top
    for k in range(sides):
        t0, t1 = 2 * math.pi * k / sides, 2 * math.pi * (k + 1) / sides
        tm = (t0 + t1) / 2
        a0, a1 = (x + r * math.cos(t0), y0, z + r * math.sin(t0)), (x + r * math.cos(t1), y0, z + r * math.sin(t1))
        b1, b0 = (x + r_top * math.cos(t1), y1, z + r_top * math.sin(t1)), (x + r_top * math.cos(t0), y1, z + r_top * math.sin(t0))
        m.quad(a0, a1, b1, b0, col, out=(math.cos(tm), 0, math.sin(tm)))


def _pyramid(m, x, z, r, y0, h, col):
    pts = [(x + r * math.cos(t), y0, z + r * math.sin(t)) for t in (math.pi / 4 + k * math.pi / 2 for k in range(4))]
    apex = (x, y0 + h, z)
    for k in range(4):
        p, q = pts[k], pts[(k + 1) % 4]
        mx, mz = (p[0] + q[0]) / 2 - x, (p[2] + q[2]) / 2 - z
        m.tri(p, q, apex, col, out=(mx, r * 0.5, mz))


def window_columns(L, st):
    """Window spans along an edge at level 2, as zone_buildings._edge_quads lays them out."""
    n = int((L - 1.6 + (st.spacing - st.win_w)) // st.spacing)
    if n < 1 or L < 2.2:
        return [], 0.0
    pier = st.spacing - st.win_w
    s = (L - (n * st.win_w + (n - 1) * pier)) / 2
    return [(s + k * st.spacing, s + k * st.spacing + st.win_w) for k in range(n)], pier


def window_rows(ground, eave, st):
    top_free = eave - st.cornice
    floors = int(st.levels) if st.levels else int(round((top_free - ground) / st.floor_h))
    floors = max(1, min(floors, 20))
    fh = (top_free - ground) / floors
    wh = min(st.win_h, fh * getattr(st, "win_frac", 0.55))
    rows, cur = [], max(ground, ground + getattr(st, "plinth_h", 0.75))
    for i in range(floors):
        sill = ground + i * fh + (st.first_sill if i == 0 else 0.9 * fh / 3.6 + 0.3)
        head = sill + wh
        if head > top_free - 0.15 or sill <= cur + 0.05:
            continue
        rows.append((sill, head))
        cur = head
    return rows, fh


# ------------------------------------------------------------------ per building
def door_spans(poly, doors, cls):
    """{edge key: [(s0, s1)]} ground-floor spans kept free of windows for the doors of this part."""
    if not doors:
        return {}
    gaps = {}
    E = _Edges(poly)
    for x, z, *_ in doors:
        best = None
        for e in E.items:
            a, b, L, ux, uz, nx, nz = e
            s = (x - a[0]) * ux + (z - a[1]) * uz
            d = abs((x - a[0]) * nx + (z - a[1]) * nz)
            if -0.5 <= s <= L + 0.5 and d < 1.0 and (best is None or d < best[0]):
                best = (d, e, s)
        if best is not None:
            _, (a, b, *_), s = best
            half = door_width(cls) / 2 + 0.6
            gaps.setdefault((round(a[0], 2), round(a[1], 2), round(b[0], 2), round(b[1], 2)), []).append((s - half, s + half))
    return gaps


def door_width(cls):
    return {"gothic": 1.5, "georgian": 1.3, "beaux_arts": 1.8, "modern": 2.2, "brutalist": 2.2, "curtain": 2.4}.get(cls, 1.4)


def extras(poly, base_y, eave, st, info, *, y_at=None, roof="flat", wall_h=None, entrances_only=False):
    """Extra near-LOD geometry for one building part -> Mesh (unlit; colours keyed for campus_buildings.finish_mesh:
    st.wall -> wall tile, st.trim -> trim tile, info['base_col'] -> base tile, door colours stay untextured).
    entrances_only: just the doors, steps and porticos (a level-2 building the budget stripped of its trim)."""
    m = Mesh()
    cls = info["cls"]
    ground = base_y + 0.4
    h = eave - ground
    if h < 2.5 or poly.area < 30:
        return m
    E = _Edges(poly)
    wall, trim = st.wall, st.trim
    flat = roof == "flat"
    rows, fh = window_rows(ground, eave, st)
    tower = h > 1.8 * math.sqrt(poly.area) and poly.area < 650
    long_edges = [e for e in E.items if e[2] >= 6.0]
    door_at = {}                        # id(edge) -> [s] door stations, kept clear of buttresses and pilasters
    for x, z, *_ in info.get("doors") or []:
        e = _edge_at(E, (x, z))
        if e is not None:
            door_at.setdefault(id(e), []).append((x - e[0][0]) * e[3] + (z - e[0][1]) * e[4])
    clear = lambda e, s_, half: all(abs(s_ - d) > half + door_width(cls) / 2 + 0.9 for d in door_at.get(id(e), ()))

    if entrances_only:
        pass
    elif cls == "gothic":
        # drip course over the ground floor and a plain coping/cornice line
        if h > 6.5 and rows:
            y = rows[0][1] + 0.18           # drip course just over the ground-floor heads
            if y + 0.22 < eave - 0.8:
                _band(m, E.poly, y, y + 0.22, 0.14, trim, bottom=False)
        for e in long_edges:
            cols, pier = window_columns(e[2], st)
            if len(cols) < 2 or pier < 0.9:
                continue
            ytop = ground + min(h * 0.72, fh * 2.6)
            for k in range(0, len(cols) - 1, 2)[:8]:
                mid = (cols[k][1] + cols[k + 1][0]) / 2
                w = min(0.85, pier - 0.3)
                if not clear(e, mid, w / 2):
                    continue
                _box_on_wall(m, e, mid - w / 2, mid + w / 2, base_y, ytop, 0.7, wall, slope=0.75)
        if flat or tower:
            _crenellate(m, E, eave, wall)
            for x, z, ox, oz in E.convex_corners()[:6]:
                _pinnacle(m, x + ox * 0.15, z + oz * 0.15, eave, wall, trim, tall=tower)
    elif cls == "georgian":
        _band(m, E.poly, eave - 0.42, eave, 0.32, trim)
        n = 0
        for e in long_edges:
            cols, _ = window_columns(e[2], st)
            for sill, head in rows[:4]:
                for s0, s1 in cols:
                    if n >= 70:
                        break
                    _box_on_wall(m, e, s0 - 0.12, s1 + 0.12, head + 0.03, head + 0.3, 0.16, trim, top=False, bottom=True,
                                 sides=False)
                    n += 1
    elif cls == "beaux_arts":
        y_s = string_course_y(base_y, eave, st)
        if y_s is not None:
            _band(m, E.poly, y_s, y_s + 0.35, 0.2, trim)
        _band(m, E.poly, eave - 0.85, eave - 0.3, 0.22, trim, top=False)
        _band(m, E.poly, eave - 0.3, eave + 0.25, 0.65, trim)
        if y_s is not None and info.get("doors"):
            e = _edge_at(E, info["doors"][0][:2])
            if e is not None:
                cols, pier = window_columns(e[2], st)
                for k in range(len(cols) - 1)[:12]:
                    mid = (cols[k][1] + cols[k + 1][0]) / 2
                    w = min(0.6, pier - 0.25)
                    if w > 0.25 and clear(e, mid, w / 2):
                        _box_on_wall(m, e, mid - w / 2, mid + w / 2, y_s + 0.35, eave - 0.85, 0.2, trim, top=False)
    elif cls == "modern":
        if flat:
            _band(m, E.poly, eave - 0.1, eave + 0.55, 0.12, trim)
    elif cls == "brutalist":
        if h > 5:
            _band(m, E.poly, eave - 1.3, eave, 0.4, wall)
    elif cls == "curtain":
        if flat:
            _band(m, E.poly, eave - 0.1, eave + 0.45, 0.12, hexrgb("#7C8285"))
        _band(m, E.poly, base_y, ground + 0.55, 0.12, hexrgb("#55595C"), bottom=False)
    else:
        _band(m, E.poly, eave - 0.35, eave, 0.2, trim)

    for k, (x, z, nx, nz, main) in enumerate(info.get("doors") or []):
        e = _edge_at(E, (x, z))
        if e is None:
            continue
        s = (x - e[0][0]) * e[3] + (z - e[0][1]) * e[4]
        gy = float(y_at(x + nx * 1.5, z + nz * 1.5)) if y_at is not None else ground
        if main and k == 0 and info.get("portico") and cls in ("georgian", "beaux_arts"):
            _portico(m, e, s, gy, ground, eave, st, cls, info)
        else:
            _door(m, e, s, gy, ground, eave, st, cls)
    if len(m) > EXTRA_TRIS_MAX:
        return Mesh()
    return m


def _edge_at(E, xz):
    x, z = xz
    best = None
    for e in E.items:
        a, b, L, ux, uz, nx, nz = e
        s = (x - a[0]) * ux + (z - a[1]) * uz
        d = abs((x - a[0]) * nx + (z - a[1]) * nz)
        if -0.5 <= s <= L + 0.5 and d < 1.0 and (best is None or d < best[0]):
            best = (d, e)
    return None if best is None else best[1]


def _crenellate(m, E, eave, col, low=0.55, high=1.05, merlon=0.9, gap=0.8):
    """Battlements: a parapet in the wall plane (the PSP draws both sides) with merlons every merlon+gap metres."""
    for a, b, L, ux, uz, nx, nz in E.items:
        if L < 1.0:
            m.quad(_wp(a, ux, uz, nx, nz, 0, 0.02, eave), _wp(a, ux, uz, nx, nz, L, 0.02, eave),
                   _wp(a, ux, uz, nx, nz, L, 0.02, eave + low), _wp(a, ux, uz, nx, nz, 0, 0.02, eave + low), col, out=(nx, 0, nz))
            continue
        m.quad(_wp(a, ux, uz, nx, nz, 0, 0.02, eave), _wp(a, ux, uz, nx, nz, L, 0.02, eave),
               _wp(a, ux, uz, nx, nz, L, 0.02, eave + low), _wp(a, ux, uz, nx, nz, 0, 0.02, eave + low), col, out=(nx, 0, nz))
        n = max(1, int((L + gap) // (merlon + gap)))
        pad = (L - (n * merlon + (n - 1) * gap)) / 2
        for k in range(n):
            s0 = pad + k * (merlon + gap)
            s1 = s0 + merlon
            m.quad(_wp(a, ux, uz, nx, nz, s0, 0.02, eave + low), _wp(a, ux, uz, nx, nz, s1, 0.02, eave + low),
                   _wp(a, ux, uz, nx, nz, s1, 0.02, eave + high), _wp(a, ux, uz, nx, nz, s0, 0.02, eave + high), col, out=(nx, 0, nz))


def _pinnacle(m, x, z, eave, wall, trim, tall=False):
    r = 0.42 if tall else 0.32
    y1 = eave + (2.2 if tall else 1.5)
    _prism(m, x, z, r, eave - 0.6, y1, 4, wall)
    _pyramid(m, x, z, r * 1.25, y1, 1.6 if tall else 1.1, trim)


def _steps(m, e, s, w, gy, top, depth=0.42, n=2):
    """n steps from the ground in front of the wall up to `top` (above the local ground)."""
    rise = max(0.12, (top - gy) / n)
    for k in range(n):
        ext = (n - k) * depth
        y1 = gy + rise * (k + 1)
        half = w / 2 + 0.25 * (n - k)
        _box_on_wall(m, e, s - half, s + half, gy - 0.25, y1, ext, STEP_STONE, top=True)


def _door(m, e, s, gy, ground, eave, st, cls):
    w = door_width(cls)
    sill = max(gy + 0.3, ground + 0.1)
    if cls in ("modern", "brutalist", "curtain"):
        hgt = 2.6
        top = min(sill + hgt, eave - 0.3)
        _box_on_wall(m, e, s - w / 2, s + w / 2, sill, top, 0.13, DOOR_GLASS, top=False)
        # flat canopy slab over the doors
        _box_on_wall(m, e, s - w / 2 - 0.9, s + w / 2 + 0.9, top + 0.15, top + 0.45, 2.2, st.trim, top=True, bottom=True)
        _steps(m, e, s, w + 1.0, gy, sill, n=1, depth=1.2)
        return
    hgt = 2.7 if cls != "beaux_arts" else 3.4
    top = min(sill + hgt, eave - 0.6)
    leaf = DOOR_PAINT if cls == "georgian" else DOOR_OAK
    _box_on_wall(m, e, s - w / 2, s + w / 2, sill, top, 0.13, leaf, top=False)
    a, _, _, ux, uz, nx, nz = e
    if cls == "gothic":         # pointed head over the leaf
        p0 = _wp(a, ux, uz, nx, nz, s - w / 2, 0.13, top)
        p1 = _wp(a, ux, uz, nx, nz, s + w / 2, 0.13, top)
        p2 = _wp(a, ux, uz, nx, nz, s, 0.13, top + w * 0.55)
        m.tri(p0, p1, p2, leaf, out=(nx, 0, nz))
        top += w * 0.55
    jw = 0.26
    _box_on_wall(m, e, s - w / 2 - jw, s - w / 2, sill - 0.05, top + 0.05, 0.3, st.trim)
    _box_on_wall(m, e, s + w / 2, s + w / 2 + jw, sill - 0.05, top + 0.05, 0.3, st.trim)
    _box_on_wall(m, e, s - w / 2 - jw - 0.1, s + w / 2 + jw + 0.1, top + 0.05, top + 0.4, 0.36, st.trim, bottom=True)
    if cls == "georgian":       # small pediment over the door case
        y0 = top + 0.4
        half = w / 2 + jw + 0.1
        p0 = _wp(a, ux, uz, nx, nz, s - half, 0.36, y0)
        p1 = _wp(a, ux, uz, nx, nz, s + half, 0.36, y0)
        p2 = _wp(a, ux, uz, nx, nz, s, 0.36, y0 + 0.55)
        m.tri(p0, p1, p2, st.trim, out=(nx, 0, nz))
        w0, w1, w2 = (_wp(a, ux, uz, nx, nz, s - half, 0.0, y0), _wp(a, ux, uz, nx, nz, s + half, 0.0, y0),
                      _wp(a, ux, uz, nx, nz, s, 0.0, y0 + 0.55))
        m.quad(p0, p2, w2, w0, st.trim * 0.9, out=(-ux * 0.5, 1, -uz * 0.5))
        m.quad(p2, p1, w1, w2, st.trim * 0.9, out=(ux * 0.5, 1, uz * 0.5))
    _steps(m, e, s, w + 2 * jw, gy, sill)


def _portico(m, e, s, gy, ground, eave, st, cls, info):
    """Pedimented / columned entrance porch: columns on a stepped stylobate, entablature, pediment."""
    a, _, L, ux, uz, nx, nz = e
    beaux = cls == "beaux_arts"
    ncol = 6 if beaux and L >= 24 else 4
    width = min(L - 2.0, (3.0 if beaux else 2.6) * (ncol - 1) + 1.6)
    if width < 7.0:
        _door(m, e, s, gy, ground, eave, st, cls)
        return
    s = min(max(s, width / 2 + 0.6), L - width / 2 - 0.6)
    depth = 3.2 if beaux else 2.7
    floor_y = max(gy + 0.45, ground + 0.2)
    col_top = min(eave - 0.9, ground + (8.5 if beaux else 7.2))
    if col_top - floor_y < 3.5:
        _door(m, e, s, gy, ground, eave, st, cls)
        return
    stone = st.trim
    # stylobate (two steps) across the porch
    for k, (ext, y1) in enumerate(((depth + 0.9, floor_y - 0.22), (depth + 0.45, floor_y))):
        _box_on_wall(m, e, s - width / 2 - 0.9 + 0.45 * k, s + width / 2 + 0.9 - 0.45 * k, gy - 0.3, y1, ext, STEP_STONE)
    r = 0.42 if beaux else 0.33
    span = width - 2 * r - 0.4
    for k in range(ncol):
        sc = s - span / 2 + span * k / (ncol - 1)
        x, _, z = _wp(a, ux, uz, nx, nz, sc, depth - r - 0.2, 0)
        _prism(m, x, z, r, floor_y, col_top, 6, stone, r_top=r * 0.88)
    # entablature over the columns, back to the wall
    _box_on_wall(m, e, s - width / 2, s + width / 2, col_top, col_top + 0.95, depth, stone, top=True, bottom=True)
    # pediment (low gable) with sloped cornices
    y0, rise = col_top + 0.95, width * (0.13 if beaux else 0.2)
    p0 = _wp(a, ux, uz, nx, nz, s - width / 2, depth, y0)
    p1 = _wp(a, ux, uz, nx, nz, s + width / 2, depth, y0)
    p2 = _wp(a, ux, uz, nx, nz, s, depth, y0 + rise)
    m.tri(p0, p1, p2, stone, out=(nx, 0, nz))
    w0, w1, w2 = (_wp(a, ux, uz, nx, nz, s - width / 2, 0.0, y0), _wp(a, ux, uz, nx, nz, s + width / 2, 0.0, y0),
                  _wp(a, ux, uz, nx, nz, s, 0.0, y0 + rise))
    roof = info.get("roof_col", stone * 0.8)
    m.quad(p0, p2, w2, w0, roof, out=(-ux * rise, width / 2, -uz * rise))
    m.quad(p2, p1, w1, w2, roof, out=(ux * rise, width / 2, uz * rise))
    # the doors at the back of the porch
    w = door_width(cls)
    _box_on_wall(m, e, s - w / 2, s + w / 2, floor_y, min(floor_y + 3.2, col_top - 0.5), 0.13,
                 DOOR_PAINT if cls == "georgian" else DOOR_OAK, top=False)


def string_course_y(base_y, eave, st):
    """Top of the Beaux-Arts rusticated ground storey (None on low buildings)."""
    ground = base_y + 0.4
    if eave - ground <= 7:
        return None
    _, fh = window_rows(ground, eave, st)
    return ground + max(fh, 3.4) - 0.1


def recolour_base(m, st, y_split, base_col):
    """Beaux-Arts rusticated ground storey: wall-coloured faces below y_split take the base colour."""
    P, C, _ = m.arrays()
    if not len(P) or y_split is None:
        return
    sel = np.all(np.isclose(C, st.wall), axis=(1, 2))
    low = P[..., 1].max(axis=1) <= y_split + 1e-3
    C[sel & low] = base_col


def emit_flat_sink(m, st):
    """Sills and heads of the deep reveals collected by zone_buildings._edge_quads."""
    sink = getattr(st, "flat_sink", None)
    if not sink:
        return
    for quad, up, col in sink:
        m.quad(*quad, col, out=up)
    sink.clear()
