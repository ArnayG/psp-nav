#!/usr/bin/env python3
"""Street-level reference photos for campus fidelity work from Wikimedia Commons (dev tool).

    tools/.venv/bin/python tools/campus_refs.py columbia --spot "butler" 40.80637 -73.96320 \
        --match "butler" --radius 220 --count 2

Searches Commons for photos whose *camera* location lies within --radius m of the target, keeps the ones
whose title matches --match (regex, case-insensitive), downloads an 800 px copy into
.orchestrator/ref/campus-fidelity/<id>/ (local, gitignored) and appends a street view to views.yaml with the
heading from the camera to the target, plus the photo's author, licence and page for credit. --list only
prints the candidates. Photos are reference only; nothing is shipped.
"""
import argparse
import json
import math
import re
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / ".orchestrator" / "ref" / "campus-fidelity"
API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "psp-nav-campus-ref/1.0 (reference photos for a game map pipeline)"}


def get(url):
    import time
    import urllib.error
    for attempt in range(6):
        time.sleep(1.0)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 5:
                raise
            time.sleep(10 * (attempt + 1))


def bearing(lat1, lon1, lat2, lon2):
    dx = (lon2 - lon1) * math.cos(math.radians(lat1))
    dz = lat2 - lat1
    return math.degrees(math.atan2(dx, dz)) % 360


def candidates(lat, lon, radius):
    q = dict(action="query", format="json", list="geosearch", gsnamespace=6, gscoord=f"{lat}|{lon}",
             gsradius=int(min(10000, radius)), gslimit=300, gsprop="type")
    hits = json.loads(get(API + "?" + urllib.parse.urlencode(q))).get("query", {}).get("geosearch", [])
    pos = {h["title"]: (float(h["lat"]), float(h["lon"])) for h in hits}
    out = []
    titles = list(pos)
    for i in range(0, min(len(titles), 160), 20):
        q = dict(action="query", format="json", titles="|".join(titles[i:i + 20]), prop="imageinfo|coordinates",
                 iiprop="url|size|extmetadata", iiurlwidth=800, coprop="type", coprimary="all")
        data = json.loads(get(API + "?" + urllib.parse.urlencode(q)))
        for p in data.get("query", {}).get("pages", {}).values():
            ii = (p.get("imageinfo") or [{}])[0]
            if not ii.get("thumburl"):
                continue
            cams = [c for c in p.get("coordinates", []) if c.get("type") == "camera"]
            la, lo = (float(cams[0]["lat"]), float(cams[0]["lon"])) if cams else pos[p["title"]]
            meta = ii.get("extmetadata", {})
            clean = lambda k: re.sub(r"<[^>]+>", "", meta.get(k, {}).get("value", ""))[:120]
            out.append(dict(title=p["title"], lat=la, lon=lo, url=ii["thumburl"], camera=bool(cams),
                            page=ii.get("descriptionurl", ""), author=clean("Artist"), licence=clean("LicenseShortName"),
                            date=clean("DateTimeOriginal")[:10], w=ii.get("width", 0), h=ii.get("height", 0)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("campus")
    ap.add_argument("--spot", required=True, help="short slug for the file name")
    ap.add_argument("lat", type=float)
    ap.add_argument("lon", type=float)
    ap.add_argument("--match", default=".")
    ap.add_argument("--exclude", default=r"interior|inside|lecture|speaking|portrait|panel|seminar|room|night")
    ap.add_argument("--radius", type=float, default=200)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--pick", default=None, help="comma-separated exact titles to take (after --list)")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    ref = REF / a.campus
    ref.mkdir(parents=True, exist_ok=True)
    found = [c for c in candidates(a.lat, a.lon, a.radius)
             if re.search(a.match, c["title"], re.I) and not re.search(a.exclude, c["title"], re.I)
             and c["w"] >= c["h"] * 1.05]          # landscape: comparable with a 16:10 render
    for c in found:
        d = math.hypot((c["lon"] - a.lon) * 111320 * math.cos(math.radians(a.lat)), (c["lat"] - a.lat) * 110540)
        c["dist"] = d
    found.sort(key=lambda c: (c["dist"] < 12, -bool(c["date"] >= "2012"), abs(c["dist"] - 60)))
    if a.list:
        for c in found:
            print(f'{c["dist"]:6.0f} m  {c["date"]:10}  {c["title"][:90]}')
        return
    if a.pick:
        wanted = [t.strip() for t in a.pick.split("|")]
        found = [c for t in wanted for c in found if c["title"] == t]
    views_path = ref / "views.yaml"
    doc = yaml.safe_load(views_path.read_text()) if views_path.is_file() else {"views": []}
    taken = {v["file"].split("_", 1)[0] for v in doc["views"]}
    for c in found[:a.count]:
        nn = next(f"{i:02d}" for i in range(1, 100) if f"{i:02d}" not in taken)
        taken.add(nn)
        head = round(bearing(c["lat"], c["lon"], a.lat, a.lon))
        name = f"{nn}_street_{a.spot}_{c['lat']:.5f}_{c['lon']:.5f}_h{head}.jpg"
        (ref / name).write_bytes(get(c["url"]))
        doc["views"].append(dict(file=name, lat=round(c["lat"], 6), lon=round(c["lon"], 6), heading=head, type="street",
                                 source=c["page"], author=c["author"], licence=c["licence"]))
        print(f"{name}  <- {c['title']}")
    views_path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=200))


if __name__ == "__main__":
    main()
