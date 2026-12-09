#!/usr/bin/env python3
"""Grade-and-hillclimb a campus's style knobs against public references (WORLDCRAFT.md strategy 1; dev tool).

    tools/.venv/bin/python tools/hillclimb.py refs rice              # Commons photos (EXIF, geotag) -> views.yaml
    tools/.venv/bin/python tools/hillclimb.py calibrate rice         # register each photo's camera on the live pack
    tools/.venv/bin/python tools/hillclimb.py run rice --budget 30   # search, logging every trial
    tools/.venv/bin/python tools/hillclimb.py apply rice             # winning params -> tools/campuses, style_profiles
    tools/.venv/bin/python tools/hillclimb.py sbs rice --tag before --data data/zones   # reference | ours sheets

Everything lives in .orchestrator/ref/hillclimb/<id>/ (local): views.yaml, the photos, NAIP crops, log.jsonl
(one JSON line per trial: the knob changes, every view's sub-scores, the guards, accepted or not), best.yaml
(the accepted profile + campus config) and the sheets. Builds go to build/hillclimb/<id>/ (never data/) with a
private cache dir of links to the shared caches, so they never wait on another agent's build lock.

Views: `street` photos from Wikimedia Commons (camera geotag + EXIF focal length; heading = camera -> the
OSM building named in the title, then refined once by `calibrate`), and `ortho` views scored against USGS
NAIP (public domain). Google imagery is never a scoring input.

A trial = one scratch build (tools/build_universities_zones.py --only <id> --force --offline, ~15 s) with
trial copies of the campus yaml and style profile (PN_CAMPUS_STYLE_DIR), renders of every view (campus_sbs
cameras, ~1 s each) and tools/fidelity_score.py. It is accepted when the mean view score rises by more than
MIN_GAIN and every guard passes:
- pack: tiles.pak + chunks.pak <= 30 MB (the builder's report);
- GE: build/bench_render's worst yaw over the campus's densest chunks and street views <= 24 ms (or, when the
  live pack already exceeds that, no worse than it);
- content: the checks of tools/tests/test_campus_content.py plus campus_config validation on the trial files.

Search (bounded, coarse to fine): knob groups in priority order, each proposing one or two candidates. Colour
groups are *guided*: they move the knob's colours toward the reference region's median (street photos for walls,
paths and lawns, NAIP for roofs) by a step that halves on every later pass; tree density follows the NAIP
canopy deficit; categorical and numeric knobs try both directions. The whitelist is KNOB_GROUPS.
"""
import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import yaml

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
import fidelity_score as fs  # noqa: E402

REF_ROOT = ROOT / ".orchestrator" / "ref" / "hillclimb"
WORK_ROOT = ROOT / "build" / "hillclimb"
CACHE = WORK_ROOT / "cache"
PY = sys.executable
PACK_LIMIT = 30_000_000
GE_LIMIT = 24.0
MIN_GAIN = 0.001
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
WALL_PALETTE = ("footway", "path", "plaza", "campus_concrete")
LAWN_PALETTE = ("lawn", "park", "oval_lawn", "lawn_paint", "ground", "pitch")
HEIGHT_KINDS = ("university", "college", "school", "dormitory", "residential", "library")


# ------------------------------------------------------------------ colour helpers
def hex_rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], float) / 255


def rgb_hex(rgb):
    r, g, b = (int(round(float(np.clip(v, 0, 1)) * 255)) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def lab_to_rgb(lab):
    L, a, b = (float(v) for v in lab)
    fy = (L + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200
    finv = lambda t: t ** 3 if t ** 3 > 216 / 24389 else (116 * t - 16) / (24389 / 27)
    xyz = np.array([0.95047 * finv(fx), finv(fy), 1.08883 * finv(fz)])
    m = np.array([[3.2404542, -1.5371385, -0.4985314],
                  [-0.9692660, 1.8760108, 0.0415560],
                  [0.0556434, -0.2040259, 1.0572252]])
    c = np.clip(m @ xyz, 0, 1)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def shift_hex(h, dlab):
    """Move a hex colour by dlab (L, a, b) in CIE Lab, clamped to sRGB."""
    lab = fs.rgb_to_lab(hex_rgb(h)[None, None])[0, 0] + np.asarray(dlab, float)
    return rgb_hex(lab_to_rgb(lab))


# ------------------------------------------------------------------ files
def ref_dir(campus):
    return REF_ROOT / campus


def work_dir(campus):
    return WORK_ROOT / campus


def load_views(campus):
    return yaml.safe_load((ref_dir(campus) / "views.yaml").read_text())["views"]


def save_views(campus, views):
    ref_dir(campus).mkdir(parents=True, exist_ok=True)
    (ref_dir(campus) / "views.yaml").write_text(yaml.safe_dump({"views": views}, sort_keys=False, width=120))


def view_name(v):
    return Path(v["file"]).stem


def load_base(campus):
    """(style profile, campus config) as tracked in tools/."""
    prof = yaml.safe_load((TOOLS / "style_profiles" / f"campus_u_{campus}.yaml").read_text())
    camp = yaml.safe_load((TOOLS / "campuses" / f"{campus}.yaml").read_text())
    return prof, camp


def effective_style(prof):
    import campus_config
    parent = campus_config.load_style(prof["parent"]) if prof.get("parent") else campus_config.STYLE
    return campus_config.merge(parent, prof.get("campus") or {})


def dump_yaml_keep_header(path, data):
    """Rewrite a yaml file from `data`, keeping its leading comment block."""
    head = []
    for line in Path(path).read_text().splitlines():
        if line.startswith("#") or not line.strip():
            head.append(line)
        else:
            break
    body = yaml.safe_dump(data, sort_keys=False, width=120, default_flow_style=None, allow_unicode=True)
    Path(path).write_text("\n".join(head + [body.rstrip()]) + "\n")


def diff_params(a, b, prefix=""):
    """Flat {path: [old, new]} of the leaves that differ between two nested dicts/lists."""
    out = {}
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            out.update(diff_params(a.get(k), b.get(k), f"{prefix}{k}."))
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            out.update(diff_params(x, y, f"{prefix}{i}."))
    elif a != b:
        out[prefix.rstrip(".")] = [a, b]
    return out


# ------------------------------------------------------------------ content guard (test_campus_content rules)
def content_check(campus, prof, camp):
    """Errors (list of str) the trial files would raise in tools/tests/test_campus_content.py or campus_config."""
    import campus_config
    errs = []
    if prof.get("id") != f"campus_u_{campus}":
        errs.append("profile id")
    if prof.get("kind") != "campus_site" or not (TOOLS / "style_profiles" / f"{prof.get('parent')}.yaml").exists():
        errs.append("profile kind/parent")
    block = prof.get("campus") or {}
    for k, v in block.items():
        if k.endswith("_colour") and not HEX.match(str(v)):
            errs.append(f"campus.{k} not #RRGGBB")
    for k, v in (block.get("palette") or {}).items():
        if not HEX.match(str(v)):
            errs.append(f"palette.{k} not #RRGGBB")
    for i, m in enumerate(block.get("wall_mix") or []):
        if m.get("colour") is not None and not HEX.match(str(m["colour"])):
            errs.append(f"wall_mix[{i}].colour")
        if float(m.get("weight", 0)) < 0:
            errs.append(f"wall_mix[{i}].weight < 0")
    try:
        campus_config.validate_style(effective_style(prof), f"trial campus_u_{campus}")
    except ValueError as exc:
        errs.append(str(exc))
    if camp.get("style_profile") != f"campus_u_{campus}":
        errs.append("campus style_profile")
    if not 500 <= camp.get("radius_m", 0) <= 1500:
        errs.append("radius_m")
    n = len(camp.get("landmarks") or []) + len(camp.get("landmarks_pending") or [])
    if not 2 <= n <= 5:
        errs.append("landmark count")
    lc = camp.get("lidar_canopy")
    if lc and not (2 <= float(lc.get("min_m", 4)) <= 15 and 3 <= float(lc.get("spacing_m", 8)) <= 20):
        errs.append("lidar_canopy range")
    return errs


# ------------------------------------------------------------------ build
def setup_cache():
    """build/hillclimb/cache: links to every Overpass extract and DEM in the shared caches (read only)."""
    for sub in ("overpass", "dem"):
        (CACHE / sub).mkdir(parents=True, exist_ok=True)
        for src in (ROOT / "build" / "university-cache" / sub, TOOLS / "cache" / sub):
            if not src.is_dir():
                continue
            for f in src.iterdir():
                link = CACHE / sub / f.name
                if f.suffix == ".lock" or link.exists() or link.is_symlink():
                    continue
                link.symlink_to(f.resolve())


def write_trial_inputs(campus, prof, camp, d):
    """A full copy of tools/style_profiles with the trial profile, and the trial campus yaml."""
    styles, camps = d / "styles", d / "campuses"
    shutil.rmtree(styles, ignore_errors=True)
    shutil.copytree(TOOLS / "style_profiles", styles)
    (styles / f"campus_u_{campus}.yaml").write_text(yaml.safe_dump(prof, sort_keys=False, width=120))
    shutil.rmtree(camps, ignore_errors=True)
    shutil.copytree(TOOLS / "campuses", camps)
    (camps / f"{campus}.yaml").write_text(yaml.safe_dump(camp, sort_keys=False, width=120))
    return styles, camps


def build(campus, prof, camp, data_dir, log_path):
    """Scratch build into data_dir; returns the zone report (dict)."""
    setup_cache()
    styles, camps = write_trial_inputs(campus, prof, camp, data_dir.parent / (data_dir.name + "-inputs"))
    env = {**os.environ, "PN_CAMPUS_STYLE_DIR": str(styles)}
    cmd = [PY, str(TOOLS / "hillclimb.py"), "_build", campus, str(camps), str(data_dir)]
    with open(log_path, "w") as log:
        r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
    if r.returncode:
        raise RuntimeError(f"build failed (see {log_path})")
    return json.loads((data_dir / "zones" / f"u_{campus}" / "report.json").read_text())


def _build_entry(campus, camps, data_dir):
    """Child process: the real campus builder with the trial campus yaml directory (style dir via env)."""
    import build_universities_zones as bz
    import campus_config
    assert os.environ.get("PN_CAMPUS_STYLE_DIR") and campus_config.STYLE_PROFILES == Path(os.environ["PN_CAMPUS_STYLE_DIR"])
    bz.CAMPUSES = Path(camps)
    return bz.main(["--only", campus, "--force", "--offline", "--data-dir", str(data_dir),
                    "--cache-dir", str(CACHE), "--read-cache-dir", str(TOOLS / "cache")])


# ------------------------------------------------------------------ guards
def densest_spots(zone_dir, n=6):
    """Zone-local (x, z) centres of the chunks with the most near-detail (lod 0 + 1) triangles."""
    import preview_zone as pz
    _, zone, blobs = pz.load_zone(None, str(zone_dir))
    cs = zone["chunk_size"]
    counts = []
    for blob in blobs.values():
        cx, cz, subs, _ = pz.decode_np(blob, with_lod=True)
        counts.append((sum(len(P) for _, P, _, lod in subs if lod != 2), cx, cz))
    counts.sort(reverse=True)
    return [((cx + 0.5) * cs, (cz + 0.5) * cs) for _, cx, cz in counts[:n]]


def bench_spots(campus, views, zone_dir):
    from zone_common import Proj
    zone = json.loads((Path(zone_dir) / "zone.json").read_text())
    proj = Proj(*zone["origin"])
    spots = densest_spots(zone_dir)
    for v in views:
        if v.get("type") == "street":
            x, z = proj.fwd(v["lat"], v["lon"])
            spots.append((float(x), float(z)))
    return spots[:16]


def bench(zone_dir, spots):
    """Worst estimated GE ms over the spots (16-yaw sweep each) from build/bench_render."""
    exe = ROOT / "build" / "bench_render"
    env = {**os.environ, "PN_BENCH_SPOTS": ";".join(f"{x:.1f},{z:.1f}" for x, z in spots)}
    out = subprocess.run([str(exe), str(zone_dir)], cwd=ROOT, env=env, capture_output=True, text=True,
                         timeout=600).stdout
    return parse_bench(out)


def parse_bench(out):
    """(worst new-path GE ms, spot name) from bench_render's table rows."""
    ge = {}
    for line in out.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].startswith("spot "):
            ge[cells[0]] = float(cells[5])
    if not ge:
        raise RuntimeError("bench_render printed no spot rows")
    worst = max(ge, key=ge.get)
    return ge[worst], worst


# ------------------------------------------------------------------ render + score
def render_and_score(campus, views, zone_dir, out_dir):
    """Render every view of a build, score it; -> {view name: result}, mean."""
    import campus_sbs
    from PIL import Image
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for v in views:
        name = view_name(v)
        if v.get("type") == "ortho":
            rgb, kind = fs.render_ortho(zone_dir, v["rect"], v.get("res", 1.0))
            naip = fs.naip_grid(campus, v["rect"], v.get("res", 1.0))
            Image.fromarray((rgb * 255 + 0.5).astype(np.uint8)).save(out_dir / f"{name}.png")
            results[name] = fs.score_ortho(naip, rgb, kind)
        else:
            path = out_dir / f"{name}.png"
            campus_sbs.render_view(v, zone_dir, path)
            results[name] = fs.score_images(ref_dir(campus) / v["file"], path, v.get("type", "street"))
    mean = float(np.mean([r["score"] for r in results.values()]))
    return results, mean


# ------------------------------------------------------------------ knob groups (the whitelist)
def _block(prof):
    prof.setdefault("campus", {})
    return prof["campus"]


def _guided_delta(results, views, region, kinds=("street",)):
    """Weighted mean (ref - ours) Lab median of a region over the views of the given kinds (L at half weight)."""
    acc, wsum = np.zeros(3), 0.0
    for v in views:
        if v.get("type", "street") not in kinds:
            continue
        r = results.get(view_name(v)) or {}
        a, b = (r.get("lab_ref") or {}).get(region), (r.get("lab_ours") or {}).get(region)
        share = (r.get("areas_ref") or {}).get(region, 0)
        if a is None or b is None or share < 0.03:
            continue
        acc += share * (np.array(a) - np.array(b))
        wsum += share
    if wsum == 0:
        return None
    d = acc / wsum
    d[0] *= 0.5
    return d


def _ortho(results, views):
    return [results[view_name(v)] for v in views if v.get("type") == "ortho" and view_name(v) in results]


def _lab(h):
    return fs.rgb_to_lab(hex_rgb(h)[None, None])[0, 0]


WALL_MAX_STEP = 8.0      # delta E per trial
WALL_MIN_VIEWS = 2       # an entry moves only when this many street views agree


def g_walls(prof, camp, ctx):
    """Per material: each street view's built-region delta (ref - ours) goes to the wall-mix entry whose colour is
    nearest (in a*, b*) to what that view rendered; an entry moves only when WALL_MIN_VIEWS views agree, by at most
    WALL_MAX_STEP. A single shift for every wall drags the brick toward whatever the photos happen to show."""
    style = effective_style(prof)
    mix = [dict(m) for m in (style.get("wall_mix") or [])]
    if not mix:
        mix = [{"material": style.get("wall_material"), "colour": style.get("wall_colour") or "#BAB5AB", "weight": 1}]
    cols = [np.array(_lab(m["colour"])) if m.get("colour") else None for m in mix]
    votes = {i: [] for i in range(len(mix))}
    for v in ctx["views"]:
        if v.get("type", "street") != "street":
            continue
        r = ctx["results"].get(view_name(v)) or {}
        a, b = (r.get("lab_ref") or {}).get("built"), (r.get("lab_ours") or {}).get("built")
        if a is None or b is None or (r.get("areas_ref") or {}).get("built", 0) < 0.1:
            continue
        b = np.array(b)
        near = min((i for i, c in enumerate(cols) if c is not None), key=lambda i: np.linalg.norm(cols[i][1:] - b[1:]),
                   default=None)
        if near is not None:
            votes[near].append(np.array(a) - b)
    p = copy.deepcopy(prof)
    blk, moved = _block(p), []
    for i, ds in votes.items():
        if len(ds) < WALL_MIN_VIEWS:
            continue
        d = np.mean(ds, axis=0)
        d[0] *= 0.5
        step = d * ctx["step"]
        n = np.linalg.norm(step)
        if n < 2:
            continue
        step *= min(1.0, WALL_MAX_STEP / n)
        mix[i]["colour"] = shift_hex(mix[i]["colour"], step)
        moved.append(f"{mix[i]['material']} {np.round(step, 1).tolist()}")
        if style.get("wall_mix") is None or mix[i]["material"] == style.get("wall_material"):
            blk["wall_colour"] = mix[i]["colour"] if style.get("wall_mix") is None or i == 0 else blk.get("wall_colour", style.get("wall_colour"))
    if not moved:
        return []
    if style.get("wall_mix"):
        blk["wall_mix"] = mix
    return [("walls " + "; ".join(moved), p, camp)]


def _palette_group(prof, camp, ctx, keys, region, label):
    d = _guided_delta(ctx["results"], ctx["views"], region)
    if d is None or np.linalg.norm(d) < 2:
        return []
    step = d * ctx["step"]
    p = copy.deepcopy(prof)
    pal = dict(effective_style(prof).get("palette") or {})
    b = _block(p)
    b["palette"] = dict(b.get("palette") or {})
    changed = False
    for k in keys:
        if k in pal:
            b["palette"][k] = shift_hex(pal[k], step)
            changed = True
    return [(f"{label} dLab {np.round(step, 1).tolist()}", p, camp)] if changed else []


def g_paths(prof, camp, ctx):
    return _palette_group(prof, camp, ctx, WALL_PALETTE, "ground", "paths")


def g_lawn(prof, camp, ctx):
    return _palette_group(prof, camp, ctx, LAWN_PALETTE, "veg", "lawn")


def g_roofs(prof, camp, ctx):
    orth = [o for o in _ortho(ctx["results"], ctx["views"]) if o.get("roof_lab_naip")]
    if not orth:
        return []
    d = np.mean([np.array(o["roof_lab_naip"]) - np.array(o["roof_lab_ours"]) for o in orth], axis=0)
    d[0] *= 0.5
    if np.linalg.norm(d) < 2:
        return []
    step = d * ctx["step"]
    p = copy.deepcopy(prof)
    style, b = effective_style(prof), _block(p)
    for k in ("roof_colour", "flat_roof_colour"):
        if style.get(k):
            b[k] = shift_hex(style[k], step)
    b["palette"] = dict(b.get("palette") or {})
    if "flat_roof" in (style.get("palette") or {}) and b.get("flat_roof_colour"):
        b["palette"]["flat_roof"] = b["flat_roof_colour"]
    return [(f"roofs dLab {np.round(step, 1).tolist()}", p, camp)]


def g_trees(prof, camp, ctx):
    orth = _ortho(ctx["results"], ctx["views"])
    style = effective_style(prof)
    dens = float(style.get("tree_density_per_ha") or 0)
    if not orth or dens <= 0:
        return []
    ratio = np.mean([o["canopy_share_naip"] / max(o["canopy_share_ours"], 1e-3) for o in orth])
    factor = float(np.clip(ratio ** 0.5, 0.6, 1.8))
    factor = 1 + (factor - 1) * min(1.0, ctx["step"] * 1.4)
    if abs(factor - 1) < 0.08:
        return []
    p = copy.deepcopy(prof)
    _block(p)["tree_density_per_ha"] = round(min(2000, dens * factor), 1)
    out = [(f"trees density x{factor:.2f}", p, camp)]
    if ctx.get("has_lidar"):
        lc = dict(camp.get("lidar_canopy") or {"min_m": 4, "spacing_m": 8})
        c = copy.deepcopy(camp)
        sp = float(lc.get("spacing_m", 8)) / factor
        c["lidar_canopy"] = {"min_m": lc.get("min_m", 4), "spacing_m": round(float(np.clip(sp, 3, 20)), 1)}
        out.append((f"lidar_canopy spacing {c['lidar_canopy']['spacing_m']}", prof, c))
    return out


def g_heights(prof, camp, ctx):
    style = effective_style(prof)
    out = []
    for f in (1 + 0.15 * ctx["step"] / 0.7, 1 - 0.15 * ctx["step"] / 0.7):
        p = copy.deepcopy(prof)
        b = _block(p)
        b["default_height_m"] = round(float(style["default_height_m"]) * f, 1)
        hm = dict(style.get("building_heights_m") or {})
        b["building_heights_m"] = {**hm, **{k: round(float(hm[k]) * f, 1) for k in HEIGHT_KINDS if k in hm}}
        out.append((f"heights x{f:.2f}", p, camp))
    return out


def g_roof_shapes(prof, camp, ctx):
    style = effective_style(prof)
    mix = dict(style.get("historic_roof_shapes") or {})
    if not mix or float(mix.get("flat", 0)) >= 1:
        return []
    out = []
    pitched = [k for k in mix if k != "flat"]
    for delta in (0.2 * ctx["step"] / 0.7, -0.2 * ctx["step"] / 0.7):
        p = copy.deepcopy(prof)
        new = {k: round(float(np.clip(float(mix[k]) + delta * (1 if k == "gabled" else 0.5), 0, 1)), 3) for k in pitched}
        if new == {k: mix[k] for k in pitched}:
            continue
        _block(p)["historic_roof_shapes"] = {**mix, **new}
        out.append((f"roof shapes pitched {delta:+.2f}", p, camp))
    return out


def window_materials():
    mats = yaml.safe_load((TOOLS / "textures" / "world" / "materials.yaml").read_text())["materials"]
    return sorted(m["name"] for m in mats if m["name"].startswith("window_"))


def g_windows(prof, camp, ctx):
    cur = effective_style(prof).get("window_material")
    alts = [m for m in window_materials() if m != cur and m not in ctx.get("tried_windows", set())]
    out = []
    for m in alts[:2]:
        ctx.setdefault("tried_windows", set()).add(m)
        p = copy.deepcopy(prof)
        _block(p)["window_material"] = m
        out.append((f"window_material {m}", p, camp))
    return out


def g_wall_mix(prof, camp, ctx):
    mix = effective_style(prof).get("wall_mix") or []
    if len(mix) < 2:
        return []
    i = int(np.argmax([float(m.get("weight", 0)) for m in mix]))
    out = []
    for delta in (0.15 * ctx["step"] / 0.7, -0.15 * ctx["step"] / 0.7):
        p = copy.deepcopy(prof)
        new = [dict(m) for m in mix]
        new[i]["weight"] = round(float(np.clip(float(new[i]["weight"]) + delta, 0.05, 0.95)), 3)
        _block(p)["wall_mix"] = new
        out.append((f"wall_mix[{i}] {mix[i]['material']} weight {delta:+.2f}", p, camp))
    return out


KNOB_GROUPS = {          # the whitelist, in search order
    "trees": g_trees, "walls": g_walls, "roofs": g_roofs, "paths": g_paths, "lawn": g_lawn,
    "heights": g_heights, "roof_shapes": g_roof_shapes, "windows": g_windows, "wall_mix": g_wall_mix,
}
GUIDED = ("trees", "walls", "roofs", "paths", "lawn")


# ------------------------------------------------------------------ the search
OCCLUDE_VEG, OCCLUDE_BUILT, OCCLUDE_REF_BUILT = 0.08, 0.06, 0.25


def occlusion_flags(prev, cur, views):
    """Street views where a tree newly hides the subject building: in the centre of the frame vegetation grew by
    OCCLUDE_VEG while built shrank by OCCLUDE_BUILT, and the reference shows a building there (the UT 06 /
    Toronto 03 failure mode of round 1)."""
    flags = []
    for v in views:
        if v.get("type") != "street":
            continue
        n = view_name(v)
        a, b = (prev.get(n) or {}).get("centre_ours"), (cur.get(n) or {}).get("centre_ours")
        ref = (cur.get(n) or {}).get("centre_ref") or {}
        if not a or not b:
            continue
        if (b["veg"] - a["veg"] >= OCCLUDE_VEG and a["built"] - b["built"] >= OCCLUDE_BUILT
                and ref.get("built", 0) >= OCCLUDE_REF_BUILT):
            flags.append(f"tree_hides_building:{n}")
    return flags


def review_sheet(campus, views, prev_n, cur_n, prev_res, cur_res, out):
    """Eye-check sheet for an accepted trial: per view, reference | previous best | this trial, with scores."""
    import campus_sbs
    from PIL import Image
    wd, rd = work_dir(campus), ref_dir(campus)
    rows = []
    for v in views:
        n = view_name(v)
        pa, pb = wd / "renders" / f"t{prev_n:02d}" / f"{n}.png", wd / "renders" / f"t{cur_n:02d}" / f"{n}.png"
        sa, sb = (prev_res.get(n) or {}).get("score", 0), (cur_res.get(n) or {}).get("score", 0)
        row = Image.new("RGB", (campus_sbs.W * 3, campus_sbs.H + 20))
        for i, (path, label) in enumerate(((rd / v["file"], f"reference {n[:50]}"),
                                           (pa, f"best t{prev_n:02d}: {sa:.3f}"), (pb, f"trial t{cur_n:02d}: {sb:.3f}"))):
            row.paste(campus_sbs.panel(path, label), (campus_sbs.W * i, 0))
        rows.append(row.resize((row.width // 2, row.height // 2)))
    sheet = Image.new("RGB", (rows[0].width, sum(r.height for r in rows)))
    y = 0
    for r in rows:
        sheet.paste(r, (0, y))
        y += r.height
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def read_log(campus):
    p = ref_dir(campus) / "log.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.is_file() else []


def current_best(trials):
    return max((t for t in trials if t.get("accepted") and not t.get("vetoed")), key=lambda t: t["trial"])


def ge_limit_for(live_ge, trials):
    """24 ms hard where the pack already meets it, else no worse than +0.3 ms. The reference is the worse of
    the live pack and the baseline trial: the baseline is the same params rebuilt with the current builder,
    and builder drift since the live pack was built is not the trial's doing (Vanderbilt: live 35.4 ms,
    baseline 35.8 ms, so a live-only limit of 35.7 rejected every geometry-neutral trial)."""
    if live_ge <= GE_LIMIT:
        return GE_LIMIT
    ref = live_ge
    if trials and trials[0].get("group") == "baseline":
        ref = max(ref, float(trials[0].get("guards", {}).get("ge_ms") or 0))
    return GE_LIMIT if ref <= GE_LIMIT else round(ref + 0.3, 2)


def run(campus, budget=30, passes=3, groups=None, resume=False, stop_on_accept=True):
    """Trials for `groups` (default all) over `passes`, until `budget` trials exist in the log. Each group's step
    halves with every earlier attempt of it, so repeated resumed runs go coarse to fine."""
    rd, wd = ref_dir(campus), work_dir(campus)
    wd.mkdir(parents=True, exist_ok=True)
    views = load_views(campus)
    log_path = rd / "log.jsonl"
    trials = read_log(campus) if resume else []
    if not resume:
        log_path.write_text("")
    base_prof, base_camp = load_base(campus)
    live = ROOT / "data" / "zones" / f"u_{campus}"
    report = json.loads((live / "report.json").read_text())
    has_lidar = bool(report.get("building_height_sources", {}).get("lidar"))
    spots = bench_spots(campus, views, live)
    live_ge, _ = bench(live, spots)

    print(f"{campus}: {len(views)} views, bench spots {len(spots)}, live worst GE {live_ge:.1f} ms -> limit "
          f"{ge_limit_for(live_ge, trials):.1f}", flush=True)

    def trial(label, group, p, c, prof, camp):
        n = len(trials)
        t0 = time.time()
        rec = {"trial": n, "group": group, "label": label, "changes": diff_params(
            {"profile": base_prof, "campus": base_camp}, {"profile": p, "campus": c}),
            "step_changes": diff_params({"profile": prof, "campus": camp}, {"profile": p, "campus": c}),
            "params": {"profile": p, "campus": c}}
        errs = content_check(campus, p, c)
        data = wd / "trial"
        if errs:
            rec.update(guards={"content": errs}, accepted=False, mean=None)
        else:
            shutil.rmtree(data, ignore_errors=True)
            try:
                rep = build(campus, p, c, data, wd / f"build_{n:02d}.log")
            except Exception as exc:          # a failing build is a rejected trial, logged
                rec.update(guards={"build": str(exc)}, accepted=False, mean=None)
                rep = None
            if rep is not None:
                zone_dir = data / "zones" / f"u_{campus}"
                results, mean = render_and_score(campus, views, zone_dir, wd / "renders" / f"t{n:02d}")
                ge, ge_spot = bench(zone_dir, spots)
                ge_limit = ge_limit_for(live_ge, trials or [{"group": "baseline", "guards": {"ge_ms": ge}}])
                pack = int(rep.get("combined_pak_bytes", 0))
                trees = rep.get("trees")
                guards = {"pack_bytes": pack, "pack_ok": pack <= PACK_LIMIT, "ge_ms": ge, "ge_spot": ge_spot,
                          "ge_ok": ge <= ge_limit, "ge_limit": ge_limit, "content": [],
                          "budget_steps": rep.get("budget_steps"),
                          "trees": sum(trees.values()) if isinstance(trees, dict) else trees}
                rec.update(views=results, mean=round(mean, 4), guards=guards)
        rec["seconds"] = round(time.time() - t0, 1)
        trials.append(rec)
        return rec

    def log(rec):
        with open(log_path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        g = rec.get("guards", {})
        flags = ",".join(rec.get("flags") or [])
        print(f"  t{rec['trial']:02d} {rec['group']:<11} {rec['label'][:58]:<58} "
              f"mean {rec.get('mean')} {'ACCEPT' if rec['accepted'] else 'reject'} "
              f"(pack {g.get('pack_bytes', 0) / 1e6:.1f} MB, GE {g.get('ge_ms', '-')}, {rec['seconds']} s) {flags}",
              flush=True)

    if not trials:
        base = load_base(campus)
        rec = trial("baseline (tracked params)", "baseline", *base, *base)
        if rec.get("mean") is None:
            raise SystemExit(f"baseline trial failed: {rec.get('guards')}")
        rec["accepted"] = True
        log(rec)
    order = groups or list(KNOB_GROUPS)
    stop = False
    for _ in range(passes):
        if stop:
            break
        tried = lambda g: sum(1 for t in trials if t["group"] == g)
        for g in sorted(order, key=tried):       # least-tried groups first: coarse coverage before refinement
            if stop:
                break
            if len(trials) >= budget:
                break
            best = current_best(trials)
            prof, camp = best["params"]["profile"], best["params"]["campus"]
            tries = sum(1 for t in trials if t["group"] == g)
            step = 0.7 * 0.5 ** min(tries, 3) if g in GUIDED else 0.7 * 0.5 ** (tries // 2)
            ctx = {"results": best["views"], "views": views, "step": step, "has_lidar": has_lidar,
                   "tried_windows": {t["label"].split()[-1] for t in trials if t["group"] == "windows"}}
            for label, p, c in KNOB_GROUPS[g](prof, camp, ctx):
                if len(trials) >= budget:
                    break
                if any(t.get("params") == {"profile": p, "campus": c} for t in trials):
                    continue                     # already tried exactly these params
                rec = trial(label, g, p, c, prof, camp)
                gd = rec.get("guards", {})
                ok = rec.get("mean") is not None and gd.get("pack_ok") and gd.get("ge_ok") and not gd.get("content")
                rec["flags"] = occlusion_flags(best["views"], rec.get("views") or {}, views) if ok else []
                rec["accepted"] = bool(ok and not rec["flags"] and rec["mean"] > best["mean"] + MIN_GAIN)
                rec["best_before"] = {"trial": best["trial"], "mean": best["mean"]}
                if rec["accepted"]:
                    rec["review"] = str(review_sheet(campus, views, best["trial"], rec["trial"], best["views"],
                                                     rec["views"], rd / "review" / f"t{rec['trial']:02d}.png"))
                log(rec)
                if rec["accepted"]:
                    stop = stop_on_accept        # eye check the review sheet before going on (--resume)
                    break                        # the next proposal of this group derives from the new best
    best = current_best(trials)
    rd.joinpath("best.yaml").write_text(yaml.safe_dump({**best["params"], "trial": best["trial"], "mean": best["mean"]},
                                                       sort_keys=False, width=120))
    print(f"{campus}: {len(trials)} trials, mean {trials[0]['mean']} -> {best['mean']} (best t{best['trial']:02d})",
          flush=True)
    return trials


def veto(campus, n, reason):
    """Eye check disagreed with an accepted trial: mark it vetoed (the previous accepted trial is the best again)."""
    trials = read_log(campus)
    t = trials[n]
    if not t.get("accepted") or t["trial"] == 0:
        raise SystemExit(f"t{n:02d} is not an accepted trial")
    t["vetoed"], t["veto_reason"] = True, reason
    (ref_dir(campus) / "log.jsonl").write_text("".join(json.dumps(x, default=str) + "\n" for x in trials))
    best = current_best(trials)
    ref_dir(campus).joinpath("best.yaml").write_text(yaml.safe_dump(
        {**best["params"], "trial": best["trial"], "mean": best["mean"]}, sort_keys=False, width=120))
    print(f"{campus}: vetoed t{n:02d}; best is t{best['trial']:02d} ({best['mean']})")


# ------------------------------------------------------------------ references (Wikimedia Commons)
WINTER = re.compile(r"snow|winter|frozen|freez|ice\b|icy|night|interior|inside|lobby|plaque|sign\b|statue|"
                    r"concert|game\b|match|camp\b|fans|portrait|bird|duck|geese|zoo|car\b|bus\b|police", re.I)
STOP = {"the", "of", "and", "university", "hall", "building", "campus", "college", "center", "centre", "rice",
        "vanderbilt", "northwestern", "houston", "texas", "nashville", "tennessee", "evanston", "illinois", "jpg",
        "png", "jpeg", "for", "at", "in", "a", "on", "from", "view", "with", "usa", "tn", "il", "tx", "s"}


COMMONS_UA = {"User-Agent": "psp-nav-campus-ref/1.0 (reference photos for a game map pipeline; low request rate)"}


def commons_get(url, spacing=2.0, backoff=(60, 120, 240)):
    """GET with a descriptive generic User-Agent, `spacing` s between requests and >= 60 s back-off on HTTP 429."""
    import urllib.error
    import urllib.request
    for attempt in range(len(backoff) + 1):
        time.sleep(spacing)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=COMMONS_UA), timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == len(backoff):
                raise
            retry = e.headers.get("Retry-After")
            wait = max(backoff[attempt], int(retry) if retry and retry.isdigit() else 0)
            print(f"  commons 429: waiting {wait} s", flush=True)
            time.sleep(wait)


def tokens(text):
    return {t for t in re.findall(r"[a-z]+", text.lower()) if len(t) > 2 and t not in STOP}


def osm_buildings(campus):
    """[(name tokens, name, lat, lon)] of the named buildings in the campus's cached Overpass extract."""
    import osm_common as oc
    paths = sorted((CACHE / "overpass").glob(f"u_{campus}_*.osm"), key=lambda p: p.stat().st_size, reverse=True)
    out = []
    for f in paths[:1]:
        osm = oc.load_osm(f)
        for a in osm.areas:
            name = a.tags.get("name")
            if name and ("building" in a.tags or a.tags.get("amenity") in ("place_of_worship", "library")):
                c = a.geom.representative_point()
                out.append((tokens(name), name, c.y, c.x))
    return out


def commons_exif(titles):
    import urllib.parse
    import campus_refs
    meta = {}
    for i in range(0, len(titles), 20):
        q = dict(action="query", format="json", titles="|".join(titles[i:i + 20]), prop="imageinfo",
                 iiprop="commonmetadata|url|size", iiurlwidth=1280)
        data = json.loads(campus_refs.get(campus_refs.API + "?" + urllib.parse.urlencode(q)))
        for p in data.get("query", {}).get("pages", {}).values():
            ii = (p.get("imageinfo") or [{}])[0]
            md = {m["name"]: m["value"] for m in ii.get("commonmetadata", []) if isinstance(m, dict) and "name" in m}
            meta[p["title"]] = {"md": md, "url": ii.get("thumburl"), "w": ii.get("width"), "h": ii.get("height")}
    return meta


def hfov_from_exif(md, w, h):
    f35 = md.get("FocalLengthIn35mmFilm")
    try:
        f35 = float(f35)
    except (TypeError, ValueError):
        return None
    if f35 <= 0:
        return None
    aspect = w / h
    half = 18.0 if abs(aspect - 1.5) < 0.08 else 17.3      # 3:2 frames: 36 mm wide; 4:3: diagonal-equivalent
    hfov = 2 * math.atan(half / f35)
    if aspect > 1.6:                                        # wider than the panel: the sides are cropped
        hfov = 2 * math.atan(math.tan(hfov / 2) * 1.6 / aspect)
    return round(math.degrees(hfov), 1)


def refs(campus, max_views=8, radius=700):
    """Commons photos with a camera geotag, landscape, matched by title to a named OSM building -> views.yaml."""
    import campus_refs
    campus_refs.get = commons_get                 # polite: >= 60 s back-off on 429 for the API calls too
    rd = ref_dir(campus)
    rd.mkdir(parents=True, exist_ok=True)
    setup_cache()
    camp = yaml.safe_load((TOOLS / "campuses" / f"{campus}.yaml").read_text())
    lat0, lon0 = camp["centre"]["lat"], camp["centre"]["lon"]
    blds = osm_buildings(campus)
    seen, cands = set(), []
    zone = json.loads((ROOT / "data" / "zones" / f"u_{campus}" / "report.json").read_text())
    from zone_common import Proj
    zj = json.loads((ROOT / "data" / "zones" / f"u_{campus}" / "zone.json").read_text())
    proj = Proj(*zj["origin"])
    spots = [(lat0, lon0)] + [proj.inv(lm["x"], lm["z"]) for lm in zone.get("landmarks", {}).values()
                              if isinstance(lm, dict) and lm.get("pinned")]
    for la, lo in spots:
        for c in campus_refs.candidates(float(la), float(lo), radius if (la, lo) == (lat0, lon0) else 300):
            if c["title"] in seen:
                continue
            seen.add(c["title"])
            if not c["camera"] or c["w"] <= c["h"] or c["w"] < 900 or WINTER.search(c["title"]):
                continue
            tt = tokens(c["title"])
            best = None
            for bt, name, bla, blo in blds:
                common = len(tt & bt)
                if common == 0:
                    continue
                d = math.hypot((bla - c["lat"]) * 110540, (blo - c["lon"]) * 111320 * math.cos(math.radians(bla)))
                if 12 <= d <= 320 and (best is None or (common, -d) > (best[0], -best[1])):
                    best = (common, d, name, bla, blo)
            if best:
                cands.append((c, best))
    print(f"{campus}: {len(cands)} geotagged landscape photos matched to a named building")
    meta = commons_exif([c["title"] for c, _ in cands])
    views = []
    for c, (_, d, name, bla, blo) in cands:
        m = meta.get(c["title"], {})
        if not m.get("url"):
            continue
        fov = hfov_from_exif(m["md"], m["w"], m["h"])
        date = str(m["md"].get("DateTimeOriginal", c["date"]))[:10]
        month = re.search(r"\d{4}[-:](\d{2})", date)
        if month and int(month.group(1)) in (12, 1, 2):     # leaf-off / snow
            continue
        views.append(dict(c=c, name=name, d=d, fov=fov, url=m["url"], blat=bla, blon=blo, date=date))
    views.sort(key=lambda v: (v["fov"] is None, v["d"]))
    out, used = [], set()
    for v in views:
        if len(out) >= max_views:
            break
        if sum(1 for o in out if o["target"] == v["name"]) >= 2:
            continue
        c = v["c"]
        slug = re.sub(r"[^a-z0-9]+", "_", v["name"].lower()).strip("_")[:28]
        fn = f"{len(out) + 1:02d}_street_{slug}_{c['lat']:.5f}_{c['lon']:.5f}.jpg"
        (rd / fn).write_bytes(commons_get(v["url"]))
        hd = round(campus_refs.bearing(c["lat"], c["lon"], v["blat"], v["blon"]), 1)
        out.append({"file": fn, "lat": round(c["lat"], 6), "lon": round(c["lon"], 6), "heading": hd, "heading_geo": hd,
                    "type": "street", **({"fov": v["fov"]} if v["fov"] else {}), "target": v["name"],
                    "source": "Wikimedia Commons", "page": c["page"], "author": c["author"], "licence": c["licence"],
                    "date": v["date"]})
    existing = [x for x in (load_views(campus) if (rd / "views.yaml").is_file() else []) if x.get("type") == "ortho"]
    save_views(campus, out + existing)
    print(f"{campus}: wrote {len(out)} street views (+{len(existing)} ortho) to {rd / 'views.yaml'}")


def add_ortho(campus, size_m=600, cx=0.0, cz=0.0, name="90_ortho_core"):
    views = load_views(campus) if (ref_dir(campus) / "views.yaml").is_file() else []
    views = [v for v in views if view_name(v) != name]
    h = size_m / 2
    views.append({"file": f"{name}.png", "type": "ortho", "rect": [cx - h, cz - h, cx + h, cz + h], "res": 1.0,
                  "source": "USGS NAIP (public domain)"})
    save_views(campus, views)
    rect = views[-1]["rect"]
    naip = fs.naip_grid(campus, rect, 1.0)
    from PIL import Image
    Image.fromarray(naip[..., :3]).save(ref_dir(campus) / f"{name}.png")


def building_index(campus):
    """Shapely STRtree of the campus's OSM building footprints in zone-local x, z (for camera placement)."""
    import osm_common as oc
    from shapely import STRtree
    from shapely.ops import transform
    from zone_common import Proj
    zone = json.loads((ROOT / "data" / "zones" / f"u_{campus}" / "zone.json").read_text())
    proj = Proj(*zone["origin"])
    path = max((CACHE / "overpass").glob(f"u_{campus}_*.osm"), key=lambda p: p.stat().st_size)
    polys = [transform(lambda lon, lat, z=None: proj.fwd(lat, lon), a.geom) for a in oc.load_osm(path).areas
             if "building" in a.tags and a.geom is not None]
    return STRtree(polys), polys, proj


def calibrate(campus, zone_dir=None, pos_m=10.0):
    """Register each street photo's camera once against the live pack, then freeze it for every trial.
    Commons geotags are off by 10-30 m, so the search covers position (a 3x3 grid, pos_m apart, along and across
    the view; never inside or within 2 m of a footprint), heading (+-15 deg), pitch, and fov when EXIF has none,
    maximising the structure terms (0.5 edges + 0.5 layout)."""
    import campus_sbs
    zone_dir = Path(zone_dir or ROOT / "data" / "zones" / f"u_{campus}")
    views = load_views(campus)
    tmp = work_dir(campus) / "calib"
    tmp.mkdir(parents=True, exist_ok=True)
    tree, polys, proj = building_index(campus)
    from shapely.geometry import Point
    for v in views:
        if v.get("type") != "street":
            continue
        ref = fs.load_panel(ref_dir(campus) / v["file"])
        lat0, lon0 = v.get("lat_geo", v["lat"]), v.get("lon_geo", v["lon"])
        x0, z0 = (float(t) for t in proj.fwd(lat0, lon0))
        h0 = float(v.get("heading_geo", v["heading"]))
        fwd = np.array([math.sin(math.radians(h0)), -math.cos(math.radians(h0))])
        side = np.array([-fwd[1], fwd[0]])
        fovs = [v["fov"]] if v.get("fov") and v.get("fov_exif", True) else [50.0, 62.0, 75.0]
        best = None
        for da in (-pos_m, 0.0, pos_m):
            for ds in (-pos_m, 0.0, pos_m):
                x, z = np.array([x0, z0]) + da * fwd + ds * side
                pt = Point(x, z)
                if any(polys[i].distance(pt) < 2.0 for i in tree.query(pt.buffer(2.0))):
                    continue
                lat, lon = (float(t) for t in proj.inv(x, z))
                for fov in fovs:
                    for pitch in (2.0, 8.0):
                        for dh in range(-15, 16, 5):
                            w = dict(v, lat=lat, lon=lon, heading=(h0 + dh) % 360, pitch=pitch, fov=fov)
                            p = tmp / "c.png"
                            campus_sbs.render_view(w, zone_dir, p)
                            r = fs.score_images(ref, fs.load_panel(p), "street")
                            sc = 0.5 * r["edges"] + 0.5 * r["layout"]
                            if best is None or sc > best[0]:
                                best = (sc, lat, lon, (h0 + dh) % 360, pitch, fov, da, ds)
        if best is None:
            print(f"  {view_name(v)}: no free camera position near the geotag; dropped")
            v["drop"] = True
            continue
        if not v.get("fov"):
            v["fov_exif"] = False
        v.setdefault("lat_geo", lat0)
        v.setdefault("lon_geo", lon0)
        v["lat"], v["lon"], v["heading"], v["pitch"], v["fov"] = (round(best[1], 6), round(best[2], 6),
                                                                  round(best[3], 1), best[4], best[5])
        print(f"  {view_name(v)}: moved {best[6]:+.0f} m along / {best[7]:+.0f} m across, heading {h0:.0f} -> "
              f"{best[3]:.0f}, pitch {best[4]:.0f}, fov {best[5]:.0f} ({best[0]:.3f})", flush=True)
    save_views(campus, [v for v in views if not v.get("drop")])


# ------------------------------------------------------------------ outputs
def sbs(campus, tag, data_root=None, zone_dir=None):
    """Reference | ours sheets for every view of a pack: sbs_<tag>_NN.png (and before | after when both exist)."""
    import campus_sbs
    from PIL import Image
    rd = ref_dir(campus)
    zone_dir = Path(zone_dir) if zone_dir else Path(data_root or ROOT / "data" / "zones") / f"u_{campus}"
    (rd / "renders").mkdir(exist_ok=True)
    scores = {}
    for v in load_views(campus):
        name = view_name(v)
        nn = name.split("_")[0]
        out = rd / "renders" / f"{tag}_{nn}.png"
        if v.get("type") == "ortho":
            rgb, kind = fs.render_ortho(zone_dir, v["rect"], v.get("res", 1.0))
            Image.fromarray((rgb * 255 + 0.5).astype(np.uint8)).save(out)
            scores[name] = fs.score_ortho(fs.naip_grid(campus, v["rect"], v.get("res", 1.0)), rgb, kind)["score"]
        else:
            campus_sbs.render_view(v, zone_dir, out)
            scores[name] = fs.score_images(rd / v["file"], out, v.get("type", "street"))["score"]
        label = f"{v.get('type')} {name[:40]}"
        campus_sbs.combine([campus_sbs.panel(rd / v["file"], f"reference: {name[:60]}"),
                            campus_sbs.panel(out, f"ours ({tag}) score {scores[name]:.3f}")], rd / f"sbs_{tag}_{nn}.png")
        b, a = rd / "renders" / f"before_{nn}.png", rd / "renders" / f"after_{nn}.png"
        if b.is_file() and a.is_file():
            campus_sbs.combine([campus_sbs.panel(rd / v["file"], f"reference: {name[:60]}"),
                                campus_sbs.panel(b, f"before: {label}"), campus_sbs.panel(a, f"after: {label}")],
                               rd / f"sbs_{nn}.png")
    (rd / f"scores_{tag}.json").write_text(json.dumps(scores, indent=1))
    print(json.dumps(scores, indent=1))
    return scores


def apply(campus):
    """Write the accepted params (best.yaml) into tools/style_profiles/campus_u_<id>.yaml and tools/campuses/<id>.yaml."""
    st = yaml.safe_load((ref_dir(campus) / "best.yaml").read_text())
    prof, camp = load_base(campus)
    errs = content_check(campus, st["profile"], st["campus"])  # best.yaml: {profile, campus, trial, mean}
    if errs:
        raise SystemExit(f"best params fail the content checks: {errs}")
    changes = diff_params({"profile": prof, "campus": camp}, {"profile": st["profile"], "campus": st["campus"]})
    if diff_params(prof, st["profile"]):
        dump_yaml_keep_header(TOOLS / "style_profiles" / f"campus_u_{campus}.yaml", st["profile"])
    if diff_params(camp, st["campus"]):
        dump_yaml_keep_header(TOOLS / "campuses" / f"{campus}.yaml", st["campus"])
    print(json.dumps(changes, indent=1, default=str))


def main(argv=None):
    if argv is None and len(sys.argv) > 1 and sys.argv[1] == "_build":
        return _build_entry(*sys.argv[2:5])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("campus")
    r.add_argument("--budget", type=int, default=30, help="maximum trials (builds) including the baseline")
    r.add_argument("--passes", type=int, default=3)
    r.add_argument("--no-stop", action="store_true", help="keep going after an accept (no eye check in between)")
    r.add_argument("--groups", default=None, help=f"comma-separated subset of {','.join(KNOB_GROUPS)}")
    r.add_argument("--resume", action="store_true")
    f = sub.add_parser("refs")
    f.add_argument("campus")
    f.add_argument("--max-views", type=int, default=8)
    o = sub.add_parser("ortho")
    o.add_argument("campus")
    o.add_argument("--size", type=float, default=600)
    o.add_argument("--at", default="0,0", help="zone-local centre x,z")
    o.add_argument("--name", default="90_ortho_core")
    c = sub.add_parser("calibrate")
    c.add_argument("campus")
    s = sub.add_parser("sbs")
    s.add_argument("campus")
    s.add_argument("--tag", default="after")
    s.add_argument("--data", default=None, help="zones root (default data/zones)")
    s.add_argument("--zone-dir", default=None)
    a_ = sub.add_parser("apply")
    a_.add_argument("campus")
    v_ = sub.add_parser("veto")
    v_.add_argument("campus")
    v_.add_argument("trial", type=int)
    v_.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        run(a.campus, a.budget, a.passes, a.groups.split(",") if a.groups else None, a.resume, not a.no_stop)
    elif a.cmd == "refs":
        refs(a.campus, a.max_views)
    elif a.cmd == "ortho":
        x, z = (float(v) for v in a.at.split(","))
        add_ortho(a.campus, a.size, x, z, a.name)
    elif a.cmd == "calibrate":
        calibrate(a.campus)
    elif a.cmd == "sbs":
        sbs(a.campus, a.tag, a.data, a.zone_dir)
    elif a.cmd == "apply":
        apply(a.campus)
    elif a.cmd == "veto":
        veto(a.campus, a.trial, a.reason)


if __name__ == "__main__":
    sys.exit(main())
