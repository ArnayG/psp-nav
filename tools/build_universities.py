"""Generate public university destinations and assign the nearest curated airport."""
import argparse
import json
import math
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def read_yaml(path, key):
    with path.open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)[key]


def haversine(lat, lon, airport):
    # The haversine alone orders distances on a sphere and wraps across ±180°.
    la, lo = map(math.radians, airport)
    lat, lon = math.radians(lat), math.radians(lon)
    return math.sin((lat - la) / 2)**2 + math.cos(lat) * math.cos(la) * math.sin((lon - lo) / 2)**2


def nearest_airport(lat, lon, airports):
    """(code, [lat, lon]) of the closest curated airport."""
    if not airports:
        raise ValueError("the airport table is empty")
    code = min(airports, key=lambda code: (haversine(lat, lon, airports[code]), code))
    return code, airports[code]


def load_airports(path=HERE / "airports.yaml"):
    return read_yaml(path, "airports")


def build(universities, airports, data_dir):
    if not airports:
        raise ValueError("the airport table is empty")
    entries = []
    for school in universities:
        entry = {key: school[key] for key in ("id", "name", "where", "abbr", "lat", "lon", "colors")}
        code, ll = nearest_airport(entry["lat"], entry["lon"], airports)
        entry.update(airport=code, airport_ll=ll)
        asset_id = f"u_{entry['id']}"
        for kind in ("region", "zone"):
            if school.get(kind):                  # an existing full zone/region (e.g. Stanford)
                entry[kind] = school[kind]
            elif (data_dir / f"{kind}s" / asset_id / f"{kind}.json").is_file():
                entry[kind] = asset_id
        entries.append(entry)
    return {"format": 1, "universities": entries}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universities", type=Path, default=HERE / "universities.yaml")
    parser.add_argument("--airports", type=Path, default=HERE / "airports.yaml")
    parser.add_argument("--data", type=Path, default=HERE.parent / "data")
    args = parser.parse_args(argv)
    data = build(read_yaml(args.universities, "universities"), read_yaml(args.airports, "airports"), args.data)
    args.data.mkdir(parents=True, exist_ok=True)
    out = args.data / "universities.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(data['universities'])} destinations)")


if __name__ == "__main__":
    main()
