#!/usr/bin/env python3
"""Export the drivable cars as runtime models (PNMD) and their handling profiles (JSON).

    python3 tools/build_models.py                 # every public model + data/models/vehicles.json
                                                  # + private plate variants named in private/regions.yaml
    python3 tools/build_models.py --model corvette_c6 --plates FRONT,REAR --out some.pnmd

Public models go to data/models/<model>.pnmd. A drivable hero prop in the private config with
`variant: NAME` and `plates: {...}` becomes data/private/models/<model>_<NAME>.pnmd (git-ignored),
which is the path the runtime builds from the zone.json placement (model_relpath in src/data/model.c).
data/models/vehicles.yaml (handling, documented there) is flattened to data/models/vehicles.json for
the runtime (src/world3d/vprofile.c)."""
import argparse
import importlib
import json
import re
from pathlib import Path

import yaml

from pnfmt import encode_model
from zone_common import Mesh

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("mercedes_190d", "tesla_model_3", "tesla_model_x", "corvette_c6")
HANDLING = ROOT / "data/models/vehicles.yaml"
TOKEN = re.compile(r"^[a-z0-9_]{1,31}$")

# Chase camera and speed effects per model (presentation, not physics): how much the FOV widens
# and the camera shakes towards top speed, and the speed (km/h) where roadside streaks start.
CAMERA = {
    "mercedes_190d": {"fov_kick": 4.0, "shake": 0.0, "streak_kmh": 0, "launch_kick": 0.0},
    "tesla_model_3": {"fov_kick": 7.0, "shake": 0.15, "streak_kmh": 120, "launch_kick": 0.6},
    "tesla_model_x": {"fov_kick": 6.0, "shake": 0.15, "streak_kmh": 120, "launch_kick": 0.6},
    "corvette_c6": {"fov_kick": 12.0, "shake": 1.0, "streak_kmh": 90, "launch_kick": 1.0},
}


def mercedes_model(plates=None):
    from models import mercedes_190d as car

    # Half-turn about Y converts the static builder's -Z forward frame.
    def convert(vertices, centre=(0, 0, 0)):
        cx, cy, cz = centre
        return [(c, cx - x, y - cy, cz - z) for c, x, y, z in vertices]

    meshes = [
        (0, 1, convert(car.build_near(0, 0, 0, shadow=False, plates=plates, wheels=False))),
        (0, 2, convert(car.build_far(0, 0, 0, shadow=False, wheels=False))),
    ]
    anchors = []
    for part, (zc, side) in enumerate(((car.ZF, -1), (car.ZF, 1),
                                       (car.ZR, -1), (car.ZR, 1)), 1):
        centre = (side * car.TRACK, car.R_TYRE, zc)
        anchors.append((-centre[0], centre[1], -centre[2], car.R_TYRE))
        for lod in (1, 2):
            mesh = Mesh()
            car.build_wheel(mesh, side, zc, detail=lod == 1)
            meshes.append((part, lod, convert(car._finish(mesh, 0, 0, 0, 0), centre)))

    return encode_model(meshes, anchors,
                        (-0.87, 0.0, -2.23), (0.87, car.ROOF_Y, 2.23),
                        (0.38, 0.68, 0.18), (1.56, 0.0, 0.25))


def runtime_model(model="mercedes_190d", plates=None):
    if model == "mercedes_190d":
        return mercedes_model(plates)
    from models.car_common import runtime_parts
    parts = runtime_parts(importlib.import_module(f"models.{model}"), plates=plates)
    return encode_model(parts["submeshes"], parts["wheels"], parts["bmin"], parts["bmax"],
                        parts["seat"], parts["exit_point"])


def handling_json(path=HANDLING):
    """The runtime subset of vehicles.yaml, one flat object per model (units as in the YAML)."""
    src = yaml.safe_load(path.read_text())["vehicles"]
    out = {}
    for mid, v in src.items():
        e, t, st, b, h = v["engine"], v["tyres"], v["steering"], v["body"], v["handling"]
        out[mid] = {
            "mass_kg": v["mass_kg"], "weight_front": v["weight_front"], "com_height_m": v["com_height_m"],
            "drive": v["drive"], "awd_front_share": v.get("awd_front_share", 0.0),
            "electric": e["kind"] == "electric",
            "idle_rpm": e["idle_rpm"], "redline_rpm": e["redline_rpm"],
            "torque_curve": e["torque_curve"],
            "gears": v["gears"], "final_drive": v["final_drive"], "shift_s": v["shift_s"],
            "driveline_eff": v["driveline_eff"], "top_speed_kmh": v["top_speed_kmh"],
            "cd": v["aero"]["cd"], "area_m2": v["aero"]["area_m2"], "crr": v["rolling_resistance"],
            "tyre_radius_m": t["rear"]["radius_m"],
            "grip_front": t["front"]["grip_mu"], "grip_rear": t["rear"]["grip_mu"],
            "brake_decel": v["brakes"]["decel_mps2"], "handbrake_grip": v["handbrake"]["rear_grip"],
            "lock_deg": st["lock_deg"], "high_speed_lock_deg": st["high_speed_lock_deg"],
            "roll_deg_per_g": b["roll_deg_per_g"], "pitch_deg_per_g": b["pitch_deg_per_g"],
            "power_oversteer": h["power_oversteer"], "drift_grip": h["drift_grip"],
            "countersteer_assist": h["countersteer_assist"], "yaw_damping": h["yaw_damping"],
            "sound": v["sound"]["kind"], "idle_volume": v["sound"]["idle_volume"],
            "max_volume": v["sound"]["max_volume"],
            **CAMERA.get(mid, {}),
        }
    return {"version": 1, "vehicles": out}


def private_variants():
    """(model, variant, plates) for drivable hero props with their own plates in the private config."""
    try:
        from osm_common import load_config
        cfg = load_config()
    except Exception:
        return []
    seen, out = set(), []
    for kind in ("regions", "zones"):
        for entry in (cfg.get(kind) or {}).values():
            if not (entry or {}).get("_private"):
                continue
            for spec in entry.get("hero_props") or []:
                model, variant = spec.get("model"), spec.get("variant", "default")
                if (spec.get("drivable") is True and variant != "default" and spec.get("plates")
                        and model in MODELS and TOKEN.match(variant) and (model, variant) not in seen):
                    seen.add((model, variant))
                    out.append((model, variant, spec["plates"]))
    return out


def parse_plates(value):
    pair = value.split(",")
    if len(pair) != 2:
        raise argparse.ArgumentTypeError("expected FRONT,REAR")
    return dict(zip(("front", "rear"), pair))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    print(f"wrote {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} ({len(data)} bytes)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", choices=MODELS, help="build just this model (default: all)")
    parser.add_argument("--out", type=Path, help="single-model output path (defaults to Mercedes if --model is omitted)")
    parser.add_argument("--plates", type=parse_plates, metavar="FRONT,REAR")
    parser.add_argument("--no-private", action="store_true", help="skip private plate variants")
    args = parser.parse_args()
    if args.plates is not None and (args.out is None or args.out.resolve().is_relative_to(ROOT / "data/models")):
        parser.error("--plates requires --out outside the public data/models directory")
    if args.model or args.out:
        model = args.model or "mercedes_190d"
        write(args.out or ROOT / f"data/models/{model}.pnmd", runtime_model(model, args.plates))
        return
    for model in MODELS:
        write(ROOT / f"data/models/{model}.pnmd", runtime_model(model))
    js = json.dumps(handling_json(), indent=1, separators=(",", ": ")) + "\n"
    (ROOT / "data/models/vehicles.json").write_text(js)
    print("wrote data/models/vehicles.json")
    if not args.no_private:
        for model, variant, plates in private_variants():
            write(ROOT / f"data/private/models/{model}_{variant}.pnmd", runtime_model(model, plates))


if __name__ == "__main__":
    main()
