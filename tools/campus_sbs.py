#!/usr/bin/env python3
"""Reference-vs-render side-by-sides for campus fidelity work (dev tool; reads data/zones/u_<id>/ only).

    tools/.venv/bin/python tools/campus_sbs.py columbia --tag before --data data/zones   # the live pack
    tools/.venv/bin/python tools/build_universities_zones.py --only columbia --force --offline \
        --data-dir build/campus-fidelity-data                                             # scratch build
    tools/.venv/bin/python tools/campus_sbs.py columbia --tag after      # scratch; also sbs_NN (ref|before|after)
    tools/.venv/bin/python tools/campus_sbs.py columbia --publish        # checked scratch build -> data/

The reference set lives in .orchestrator/ref/campus-fidelity/<id>/ (local only, gitignored) with a views.yaml:

    views:
      - {file: 01_street_low_steps.jpg, lat: 40.80740, lon: -73.96215, heading: 0, type: street}
      - {file: 06_aerial_low_from_north.jpg, lat: 40.8116, lon: -73.9621, heading: 180, type: aerial,
         alt_m: 250, tilt: 60}

`street`: eye 1.7 m above the terrain at lat/lon looking along heading (compass, 0 = north), optional `pitch`
(degrees up) and `fov`. `aerial`: a Google-3D-style camera alt_m above the terrain, tilted `tilt` degrees from
straight down. Renders use the app's LOD rule (detail within ~90 m of the eye, far stand-ins beyond) and its
fog for street views; aerials drop the fog so roofs can be judged.

`fov` is horizontal across the 640x400 panel, after the reference is centre-cropped to that 1.6 aspect. Google
Maps 3D captures (URL zoom `35y` = 35 deg vertical) match fov 53.5, the aerial default. For a photo use its EXIF
FocalLengthIn35mmFilm f: hfov = 2*atan(18/f) for 3:2 and 2*atan(17.3/f) for 4:3 frames; a reference wider than
1.6 loses its sides to the crop, so then hfov_panel = 2*atan(tan(hfov/2) * 1.6 / aspect). Street default 85.
"""
import argparse
import math
import sys
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageOps

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
ROOT = TOOLS.parent
REF = ROOT / ".orchestrator" / "ref" / "campus-fidelity"
W, H = 640, 400


def render_view(v, zone_dir, out_path, near_m=None):
    import pnfmt
    import preview_zone as pz
    from zone_common import Proj

    _, zone, blobs = pz.load_zone(None, str(zone_dir))
    hf = pz.HeightField(str(zone_dir))
    proj = Proj(*zone["origin"])
    cs = zone["chunk_size"]
    x, z = map(float, proj.fwd(v["lat"], v["lon"]))
    ground = hf.sample(x, z)
    head = math.radians(float(v["heading"]))
    fx, fz = math.sin(head), -math.cos(head)
    aerial = v.get("type") == "aerial"
    if aerial:
        alt = float(v.get("alt_m", 250))
        down = math.radians(90 - float(v.get("tilt", 60)))
        eye = (x, ground + alt, z)
        target = (x + fx * math.cos(down), eye[1] - math.sin(down), z + fz * math.cos(down))
        reach = alt / max(math.tan(down), 0.2) * 2.2 + 300
        rect = (x + min(0, fx * reach) - 450, z + min(0, fz * reach) - 450,
                x + max(0, fx * reach) + 450, z + max(0, fz * reach) + 450)
        fog_scale, far, fov = 50.0, 4000.0, float(v.get("fov", 53.5))
    else:
        eye = (x, ground + float(v.get("eye_m", 1.7)), z)
        pitch = math.radians(float(v.get("pitch", 4)))
        target = (x + fx * math.cos(pitch), eye[1] + math.sin(pitch), z + fz * math.cos(pitch))
        far_d = zone["fog_end"] + 20
        rect = (x - far_d, z - far_d, x + far_d, z + far_d)
        fog_scale, far, fov = 1.0, None, float(v.get("fov", 85))
    keys = (pnfmt.chunk_key(cx, cz)
            for cx in range(math.floor(rect[0] / cs), math.floor(rect[2] / cs) + 1)
            for cz in range(math.floor(rect[1] / cs), math.floor(rect[3] / cs) + 1))
    nearby = {k: blobs[k] for k in keys if k in blobs}
    old = pz.NEAR_M
    if near_m is not None:
        pz.NEAR_M = near_m
    try:
        # the day panels leave out the night layers (emissive washes and dials, lit panes): the app adds them only
        # after dusk, and drawn opaque they painted floodlight fans over Harkness Tower's stages
        day = tuple(k for k in range(1, 10) if k not in (pnfmt.SUB_EMISSIVE, pnfmt.SUB_WINDOW))
        P, C, _, mats, uv = pz.gather(nearby, rect=rect, eye=eye, cs=cs, textured=True, kinds=day)
    finally:
        pz.NEAR_M = old
    textures = pz.load_preview_textures()
    pz.zbuffer(P, C, str(out_path), eye, target, zone, fov=fov, w=W, h=H, far=far, fog_scale=fog_scale,
               material_ids=mats, texcoords=uv, textures=textures)


def panel(path, label):
    img = Image.new("RGB", (W, H + 20), (24, 28, 36))
    if path is not None and Path(path).is_file():
        with Image.open(path) as src:
            img.paste(ImageOps.fit(src.convert("RGB"), (W, H)), (0, 20))
    else:
        ImageDraw.Draw(img).text((20, 40), "missing", fill="white")
    ImageDraw.Draw(img).text((6, 4), label[:100], fill=(235, 235, 235))
    return img


def combine(panels, out):
    sheet = Image.new("RGB", (W * len(panels), H + 20))
    for i, p in enumerate(panels):
        sheet.paste(p, (W * i, 0))
    sheet.save(out)


SCRATCH = ROOT / "build" / "campus-fidelity-data"
ZONE_FILES = ("chunks.pak", "height.bin", "lights.bin", "nav.bin", "water.bin", "report.json", "build_fingerprint.json")


def publish(campus, src=SCRATCH, dest=ROOT / "data"):
    """Copy a complete scratch build (build_universities_zones --data-dir build/campus-fidelity-data) into data/:
    zone.json is removed first and written last, like build_universities_zones.publish_staged."""
    import shutil

    rid = f"u_{campus}"
    zs, rs = src / "zones" / rid, src / "regions" / rid
    need = [zs / f for f in ("zone.json", "chunks.pak", "height.bin", "lights.bin", "report.json")] + \
           [rs / f for f in ("tiles.pak", "region.json")]
    missing = [str(p) for p in need if not p.is_file()]
    if missing:
        raise SystemExit(f"{rid}: scratch build incomplete, not publishing: {missing}")
    zd, rd = dest / "zones" / rid, dest / "regions" / rid
    zd.mkdir(parents=True, exist_ok=True)
    rd.mkdir(parents=True, exist_ok=True)
    (zd / "zone.json").unlink(missing_ok=True)
    for f in ("tiles.pak", "region.json"):
        shutil.copy2(rs / f, rd / f)
    for f in ZONE_FILES:
        if (zs / f).is_file():
            shutil.copy2(zs / f, zd / f)
    shutil.copy2(zs / "zone.json", zd / "zone.json")
    print(f"{rid}: published {zs} -> {zd}")


GAME_DATA = ROOT / "build" / "campus-fidelity-game-data"


def game_data(time_of_day="day"):
    """A data dir for desktop captures: links to every entry of data/ plus a config.ini forced to `time_of_day`
    (day unless the view sets `game_time: night` / `evening`; the user's own data/config.ini is never touched)."""
    import re as _re

    GAME_DATA.mkdir(parents=True, exist_ok=True)
    for entry in (ROOT / "data").iterdir():
        link = GAME_DATA / entry.name
        if entry.name == "config.ini" or link.exists() or link.is_symlink():
            continue
        link.symlink_to(entry)
    cfg = (ROOT / "data" / "config.ini").read_text() if (ROOT / "data" / "config.ini").is_file() else "[gfx]\n"
    cfg = _re.sub(r"(?m)^time_of_day\s*=.*\n?", "", cfg)
    tod = f"time_of_day = {time_of_day}"
    cfg = cfg.replace("[gfx]", f"[gfx]\n{tod}", 1) if "[gfx]" in cfg else cfg + f"\n[gfx]\n{tod}\n"
    cfg += "\n[debug]\nshow_unlisted_campuses = 1\n"   # captures cover campuses not yet listed (docs/UNIVERSITIES.md)
    (GAME_DATA / "config.ini").write_text(cfg)
    return GAME_DATA


def game_capture(campus, v, out, zone_id=None):
    """The real desktop build (build/pspnav-desktop) at the view's lat/lon facing its heading, muted, by day (or at the
    view's `game_time`: night / evening, e.g. to check a campus model's night glow):
    the chase camera stands a few metres behind the player; `game_first: true` captures in first person at `pitch`."""
    import os
    import subprocess
    from zone_common import Proj
    import json as _json

    zone_id = zone_id or f"u_{campus}"
    zone = _json.loads((ROOT / "data" / "zones" / zone_id / "zone.json").read_text())
    # `game_lat` / `game_lon` / `game_heading`: where the player stands when the photographer's own spot is not
    # walkable in the game (on a roof terrace, inside a footprint), aimed back at the same subject
    heading = float(v.get("game_heading", v["heading"]))
    x, z = Proj(*zone["origin"]).fwd(v.get("game_lat", v["lat"]), v.get("game_lon", v["lon"]))
    fwd = float(v.get("game_forward_m", 0))           # a telephoto photo: step the player toward the subject
    x, z = x + fwd * math.sin(math.radians(heading)), z - fwd * math.cos(math.radians(heading))
    cmd = [str(ROOT / "build" / "pspnav-desktop"), "--data", str(game_data(v.get("game_time", "day"))), "--gps", "fixed", "--zone", zone_id,
           "--mode", "campus", "--spawn", f"{float(x):.2f},{float(z):.2f},{heading:.1f}", "--frames", "90",
           "--screenshot", str(out), "--hidden"]
    if v.get("game_first"):   # stand where the photographer stood: first person (triangle), tilted up to `pitch`
        # with d-pad up held (the view starts 16 deg down and tilts 45 deg/s; captures step 1/60 s per frame)
        up = max(0, round((16.0 + float(v.get("pitch", 4))) / 45.0 * 60))
        cmd += ["--hold", "triangle:10:12"] + (["--hold", f"up:20:{20 + up}"] if up else [])
    subprocess.run(cmd, check=True, cwd=ROOT, env={**os.environ, "PN_MUTE": "1", "PN_SHOW_UNLISTED": "1"}, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=180)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("campus")
    ap.add_argument("--tag", default="after", help="before | after | any label")
    ap.add_argument("--only", default=None, help="comma-separated view file prefixes (e.g. 01,04)")
    ap.add_argument("--near-m", type=float, default=None, help="override the near-LOD distance (inspection only)")
    ap.add_argument("--data", default=str(SCRATCH / "zones"),
                    help="zones root to render (default: the scratch build; data/zones for the live packs)")
    ap.add_argument("--publish", action="store_true", help="copy the checked scratch build into data/ and exit")
    ap.add_argument("--game", action="store_true",
                    help="street views only: capture the published pack with the real desktop build (sbs_game_NN.png)")
    ap.add_argument("--ref-root", default=str(REF),
                    help="reference sets root (default .orchestrator/ref/campus-fidelity; e.g. .orchestrator/ref/worldcraft)")
    ap.add_argument("--zone", default=None,
                    help="zone id when it is not u_<campus> (e.g. --zone stanford with --ref-root .orchestrator/ref/stanford "
                         "and campus S1: the reference set is <ref-root>/<campus>, the pack data/zones/<zone>)")
    a = ap.parse_args(argv)
    if a.publish:
        return publish(a.campus)
    ref = Path(a.ref_root) / a.campus
    views = yaml.safe_load((ref / "views.yaml").read_text())["views"]
    zone_dir = Path(a.data) / (a.zone or f"u_{a.campus}")
    (ref / "renders").mkdir(parents=True, exist_ok=True)
    only = a.only.split(",") if a.only else None
    for v in views:
        stem = Path(v["file"]).stem
        nn = stem.split("_")[0]
        if only and nn not in only:
            continue
        if a.game:
            if v.get("type") == "aerial":
                continue
            out = ref / "renders" / f"game_{a.tag}_{nn}.png"
            game_capture(a.campus, v, out, a.zone)
            combine([panel(ref / v["file"], f"reference: {stem[:70]}"), panel(out, f"game ({a.tag}): h{v['heading']}")],
                    ref / f"sbs_game_{a.tag}_{nn}.png")
            print(f"{a.campus} {nn}: {out}", flush=True)
            continue
        out = ref / "renders" / f"{a.tag}_{nn}.png"
        render_view(v, zone_dir, out, a.near_m)
        title = f"{v['type']} {v['lat']:.5f},{v['lon']:.5f} h{v['heading']}"
        combine([panel(ref / v["file"], f"reference: {stem[:70]}"), panel(out, f"ours ({a.tag}): {title}")],
                ref / f"sbs_{a.tag}_{nn}.png")
        before, after = ref / "renders" / f"before_{nn}.png", ref / "renders" / f"after_{nn}.png"
        if before.is_file() and after.is_file():
            combine([panel(ref / v["file"], f"reference: {stem[:70]}"), panel(before, f"before: {title}"),
                     panel(after, f"after: {title}")], ref / f"sbs_{nn}.png")
        print(f"{a.campus} {nn}: {out}", flush=True)


if __name__ == "__main__":
    main()
