"""Arrival framing: spawn yaw with the longest free sightline, and parked cars clear of the arrival."""
import sys
from pathlib import Path

from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spawn_view as SV
import zone_vehicles as ZV


def _ang(a, b):
    return abs((a - b + 180) % 360 - 180)


def test_faces_away_from_a_wall():
    # a long wall 3 m north of the spawn, open everywhere else: never face north
    wall = box(-40, -4, 40, -3)
    yaw, free = SV.sight_yaw(0, 0, [wall], centre=(0, 0))
    assert _ang(yaw, 0) > 60 and free > 100


def test_picks_the_open_corridor():
    # boxed in on three sides close by; the only long view is east (yaw 90)
    walls = [box(-6, -30, -5, 30), box(-6, -6, 200, -5), box(-6, 5, 200, 6)]
    yaw, free = SV.sight_yaw(0, 0, walls, centre=(0, 0))
    assert _ang(yaw, 90) <= 10 and free > 150


def test_prefers_room_behind_and_campus_centre():
    # open field: the centre (north-east) wins the tie
    yaw, _ = SV.sight_yaw(0, 0, [], centre=(50, -50))
    assert _ang(yaw, 45) < 1
    # a wall right behind a north view loses to a view with camera room
    yaw, _ = SV.sight_yaw(0, 0, [box(-30, 2, 30, 3)], centre=(0, 0))
    assert _ang(yaw, 0) > 30


def test_keepout_covers_spawn_and_camera_line():
    spawn = [-4.37, 6.21, 0]
    ko = SV.arrival_keepout(spawn, home_xz=(-4.37, 6.21))
    # the old placement 6 m from the spawn (its body reached within ~3.6 m) is now rejected
    assert ZV.footprint("tesla_model_3", 0.0, 2.09, 229.3, 0.6).intersects(ko)
    # a car across the camera line 8 m behind the spawn (yaw 0: behind = south) is rejected
    assert ZV.footprint("tesla_model_3", -4.37, 6.21 + 8, 90, 0.6).intersects(ko)
    # 20 m to the side is fine
    assert not ZV.footprint("tesla_model_3", 16.0, 6.0, 0, 0.6).intersects(ko)


def test_home_arrival_keepout_follows_world_face():
    pts = SV.arrival_points([10, 20, 90], face=True)
    x, z, _ = pts[-1]                     # 9 m behind, i.e. west of a spawn facing east
    assert abs(x - 1.0) < 1e-6 and abs(z - 20.0) < 1e-6
    ko = SV.arrival_keepout([10, 20, 90], face=True)
    assert ZV.footprint("tesla_model_3", -6.0, 20.0, 0, 0.6).intersects(ko)   # behind the home start


def test_room_for_the_camera_behind():
    # a wall 4 m behind a north view: facing north loses although its sightline is as long
    yaw, _ = SV.sight_yaw(0, 0, [box(-60, 4, 60, 5)], centre=(0, 0))
    assert _ang(yaw, 0) > 45
