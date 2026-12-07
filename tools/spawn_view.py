"""Arrival framing helpers shared by the zone builder and place_vehicles.py.

sight_yaw()       picks the spawn yaw with the longest free sightline (so an arrival never stares at a
                  wall), preferring room behind the player for the chase camera and, on ties, the
                  direction of the campus centre.
arrival_keepout() is the area a parked car must stay out of: 6 m around the spawn (and the home
                  point), plus the camera's start line behind it. With face=True it also covers the
                  spot a home arrival starts you at (9 m behind the home point, facing it: world.c
                  WORLD_FACE; app_zone_arrival only does that for home zones) and the view between.

Frame: zone metres, +x east, +z south; compass yaw 0 = north (-z), clockwise; forward = (sin, -cos).
"""
import math

import shapely
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

FACE_BACK_M = 9.0          # world.c: WORLD_FACE steps back this far from the home point
CAR_CLEAR_M = 6.0          # parked cars stay this far from where you appear
CAM_LINE_M = 10.0          # camera start line behind the player
CAM_LINE_HALF = 2.5


def fwd(yaw_deg):
    t = math.radians(yaw_deg)
    return math.sin(t), -math.cos(t)


def ray_free(x, z, yaw_deg, tree, geoms, max_m, offsets=(0.0,)):
    """Free distance from (x, z) along yaw before hitting an obstacle (min over parallel rays
    offset sideways by `offsets` metres, so a ray can't slip past a wall corner)."""
    fx, fz = fwd(yaw_deg)
    best = max_m
    for off in offsets:
        ox, oz = x - fz * off, z + fx * off           # right = (-fz, fx)
        ray = LineString([(ox, oz), (ox + fx * max_m, oz + fz * max_m)])
        o = Point(ox, oz)
        for i in tree.query(ray):
            g = geoms[i]
            if g.contains(o):
                return 0.0
            hit = g.boundary.intersection(ray)
            if not hit.is_empty:
                best = min(best, o.distance(hit))
    return best


def sight_yaw(x, z, obstacles, centre=(0.0, 0.0), step_deg=5, max_m=200.0, back_m=10.0):
    """Spawn yaw (degrees) at (x, z) with the longest free sightline. obstacles: shapely polygons
    (building / prop colliders). The chase camera needs back_m of room behind the player too.
    Returns (yaw, free_m)."""
    geoms = [g for g in obstacles if g is not None and not g.is_empty]
    if not geoms:
        return (_towards(x, z, centre) if math.hypot(centre[0] - x, centre[1] - z) > 5 else 0.0), max_m
    tree = shapely.STRtree(geoms)
    to_c = _towards(x, z, centre) if math.hypot(centre[0] - x, centre[1] - z) > 5 else None
    best = None
    for k in range(int(360 / step_deg)):
        yaw = k * step_deg
        free = ray_free(x, z, yaw, tree, geoms, max_m, offsets=(-1.5, 0.0, 1.5))
        back = ray_free(x, z, yaw + 180, tree, geoms, back_m, offsets=(-1.5, 0.0, 1.5))
        score = free + (30.0 if back >= back_m else back * 1.5 - 80.0)
        if to_c is not None:
            score += 15.0 * math.cos(math.radians(yaw - to_c))
        if best is None or score > best[0] + 1e-9:
            best = (score, yaw, free)
    return float(best[1]), best[2]


def _towards(x, z, p):
    return math.degrees(math.atan2(p[0] - x, -(p[1] - z))) % 360.0


def arrival_points(spawn, home_xz=None, face=False):
    """Where the app can start you: [(x, z, yaw)] — the spawn itself (live GPS, campus arrival), the
    home point when it differs, and with face=True 9 m behind the home point, facing it."""
    sx, sz = float(spawn[0]), float(spawn[1])
    yaw = float(spawn[2]) if len(spawn) > 2 else 0.0
    pts = [(sx, sz, yaw)]
    hx, hz = home_xz if home_xz is not None else (sx, sz)
    if home_xz is not None and math.hypot(hx - sx, hz - sz) > 0.5:
        pts.append((hx, hz, yaw))
    if face:
        fx, fz = fwd(yaw)
        pts.append((hx - fx * FACE_BACK_M, hz - fz * FACE_BACK_M, yaw))
    return pts


def arrival_keepout(spawn, home_xz=None, face=False):
    """Shapely geometry a parked car's footprint must not touch."""
    parts = []
    pts = arrival_points(spawn, home_xz, face)
    for x, z, yaw in pts:
        fx, fz = fwd(yaw)
        parts.append(Point(x, z).buffer(CAR_CLEAR_M))
        parts.append(LineString([(x, z), (x - fx * CAM_LINE_M, z - fz * CAM_LINE_M)]).buffer(CAM_LINE_HALF))
    if face:   # the view from the stepped-back start to the home point
        hx, hz = home_xz if home_xz is not None else pts[0][:2]
        parts.append(LineString([pts[-1][:2], (hx, hz)]).buffer(2.0))
    return unary_union(parts)
