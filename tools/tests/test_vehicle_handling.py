"""Consistency checks for the drivable-car handling profiles (data/models/vehicles.yaml).

A small longitudinal model (torque curve -> gears -> traction limit with load transfer -> drag and
rolling resistance, time lost per upshift) must reproduce each car's published 0-60 mph time and reach
its top speed, so the profile numbers can't drift apart from the cars they describe. The relative
character the game wants (the Corvette is the exciting one, the Model X rolls most, the 190D is slow)
is checked too.
"""
import math
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
G = 9.81
RHO = 1.2
MPH60 = 60 * 0.44704


@pytest.fixture(scope="module")
def profiles():
    with open(ROOT / "data" / "models" / "vehicles.yaml") as f:
        return yaml.safe_load(f)["vehicles"]


def torque(curve, rpm):
    if rpm <= curve[0][0]:
        return curve[0][1]
    for (r0, t0), (r1, t1) in zip(curve[:-1], curve[1:]):
        if rpm <= r1:
            return t0 + (t1 - t0) * (rpm - r0) / (r1 - r0)
    return 0.0                                     # past the redline: fuel cut


def simulate(p, t_max=120.0, dt=0.01):
    """Full-throttle run from rest. Returns (0-60 mph time or None, top speed km/h reached)."""
    e = p["engine"]
    curve = e["torque_curve"]
    gears, fd = p["gears"], p["final_drive"]
    driven = p["drive"]
    r = p["tyres"]["rear" if driven != "fwd" else "front"]["radius_m"]
    mu_f, mu_r = p["tyres"]["front"]["grip_mu"], p["tyres"]["rear"]["grip_mu"]
    m, h = p["mass_kg"], p["com_height_m"]
    wb = 2.7                                       # load transfer only needs a typical wheelbase
    cda = p["aero"]["cd"] * p["aero"]["area_m2"]
    crr = p["rolling_resistance"]
    vmax = p["top_speed_kmh"] / 3.6
    v, t, gear, shift_left, a = 0.0, 0.0, 0, 0.0, 0.0
    t60 = None
    launch_rpm = max(e["idle_rpm"], e["torque_rpm"] * 0.6) if e["kind"] != "electric" else 0.0
    while t < t_max:
        ratio = gears[gear] * fd
        rpm = v / r * ratio * 60 / math.tau
        if e["kind"] != "electric":
            rpm = max(rpm, launch_rpm)             # slipping the clutch off the line
            if rpm > e["redline_rpm"] * 0.98 and gear < len(gears) - 1:
                gear += 1
                shift_left = p["shift_s"]
                continue
        f_drive = 0.0 if shift_left > 0 else torque(curve, rpm) * ratio * p["driveline_eff"] / r
        # traction limit with longitudinal load transfer
        wf = m * G * p["weight_front"] - m * a * h / wb
        wr = m * G - wf
        if driven == "rwd":
            limit = mu_r * wr
        elif driven == "fwd":
            limit = mu_f * wf
        else:
            share = p.get("awd_front_share", 0.5)
            limit = min(mu_f * wf / max(share, 1e-6), mu_r * wr / max(1 - share, 1e-6))
        f = min(f_drive, limit) - 0.5 * RHO * cda * v * v - crr * m * G
        a = f / m
        v = min(max(v + a * dt, 0.0), vmax)
        t += dt
        shift_left = max(0.0, shift_left - dt)
        if t60 is None and v >= MPH60:
            t60 = t
        if t60 is not None and v >= vmax - 1e-6:
            break
    return t60, v * 3.6


IDS = ("mercedes_190d", "tesla_model_3", "tesla_model_x", "corvette_c6")


def test_every_model_has_a_profile(profiles):
    assert set(IDS) <= set(profiles)
    keys = {"name", "mass_kg", "weight_front", "com_height_m", "drive", "engine", "gears", "final_drive",
            "top_speed_kmh", "zero_to_60_s", "aero", "tyres", "brakes", "handbrake", "steering", "body",
            "handling", "sound"}
    for name in IDS:
        assert keys <= set(profiles[name]), name


@pytest.mark.parametrize("name", IDS)
def test_power_matches_torque_curve(profiles, name):
    e = profiles[name]["engine"]
    p_peak = max(torque(e["torque_curve"], rpm) * rpm * math.tau / 60 for rpm in range(0, e["redline_rpm"] + 1, 50))
    assert p_peak / 1000 == pytest.approx(e["power_kw"], rel=0.05)
    assert max(t for _, t in e["torque_curve"]) == pytest.approx(e["torque_nm"], rel=0.01)


@pytest.mark.parametrize("name", IDS)
def test_zero_to_sixty_and_top_speed(profiles, name):
    p = profiles[name]
    t60, vtop = simulate(p)
    assert t60 is not None
    assert t60 == pytest.approx(p["zero_to_60_s"], rel=0.15), f"{name}: {t60:.2f} s"
    assert vtop >= 0.97 * p["top_speed_kmh"], f"{name}: {vtop:.0f} km/h"


@pytest.mark.parametrize("name", IDS)
def test_steering_lock_matches_turning_circle(profiles, name):
    """Bicycle model: turning radius ~ wheelbase / sin(lock) plus half a track at the kerb."""
    s = profiles[name]["steering"]
    wheelbase = {"mercedes_190d": 2.665, "tesla_model_3": 2.875, "tesla_model_x": 2.965, "corvette_c6": 2.686}[name]
    radius = wheelbase / math.sin(math.radians(s["lock_deg"])) + 0.8
    assert 2 * radius == pytest.approx(s["turning_circle_m"], rel=0.15)
    assert 0 < s["high_speed_lock_deg"] < s["lock_deg"]


def test_character(profiles):
    p = profiles
    pw = {n: p[n]["engine"]["power_kw"] / p[n]["mass_kg"] for n in IDS}
    assert max(pw, key=pw.get) == "corvette_c6"                       # best power to weight
    assert min(pw, key=pw.get) == "mercedes_190d"
    assert min(IDS, key=lambda n: p[n]["handbrake"]["rear_grip"]) == "corvette_c6"
    assert max(IDS, key=lambda n: p[n]["handling"]["power_oversteer"]) == "corvette_c6"
    assert p["corvette_c6"]["drive"] == "rwd" and p["corvette_c6"]["sound"]["kind"] == "v8"
    assert p["corvette_c6"]["sound"]["max_volume"] == max(p[n]["sound"]["max_volume"] for n in IDS)
    teslas = ("tesla_model_3", "tesla_model_x")
    assert all(p[n]["sound"]["kind"] == "electric" for n in teslas)
    assert max(IDS, key=lambda n: p[n]["body"]["roll_deg_per_g"]) in ("tesla_model_x", "mercedes_190d")
    assert p["tesla_model_x"]["body"]["roll_deg_per_g"] > p["tesla_model_3"]["body"]["roll_deg_per_g"]
    assert p["tesla_model_x"]["com_height_m"] > p["tesla_model_3"]["com_height_m"]
    assert p["tesla_model_3"]["handling"]["yaw_damping"] == max(p[n]["handling"]["yaw_damping"] for n in IDS)
    assert max(IDS, key=lambda n: p[n]["zero_to_60_s"]) == "mercedes_190d"


def test_tyre_radii_match_the_models(profiles):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    import importlib
    for name in IDS:
        mod = importlib.import_module(f"models.{name}")
        car = getattr(mod, "CAR", None)
        if car is None:                                   # the 190D is not a car_common model
            rf = rr = mod.R_TYRE
        else:
            rf, rr = car.axles["front"][2], car.axles["rear"][2]
        t = profiles[name]["tyres"]
        assert t["front"]["radius_m"] == pytest.approx(rf, abs=0.006), name
        assert t["rear"]["radius_m"] == pytest.approx(rr, abs=0.006), name
