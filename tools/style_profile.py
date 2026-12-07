"""Neighbourhood style profiles (docs/NEIGHBORHOODS.md "Style profile schema").

    prof = load_profile("midwest_2000s_traditional")     # by id, or a path to a .yaml file
    spec = sample_house(prof, seed)                      # one house: type, floors, colours, features

Profiles are looked up in private/style_profiles/<id>.yaml first (gitignored, neighbourhood-specific),
then tools/style_profiles/<id>.yaml (public, generic). A profile may name a `parent`: fields it leaves
out come from the parent (merged one level deep for `materials`, `features` and `lot`).

A private profile may carry an `area` (list of [lat, lon]) where it applies inside a zone; zones list
such profiles under `style_profiles:` in regions.yaml and set the default with `style_profile:`.

Optional fields beyond the documented schema (all have defaults):
  materials.full_brick_share   share of brick houses whose WHOLE front (both storeys) is brick
  materials.door               [[colour, weight], ...] front door colours
  materials.garage_door        colour
  roof_pitch_deg               [lo, hi] main roof pitch (degrees)
  front_gable_pitch_deg        [lo, hi] street-facing gables (degrees, usually steeper)
  front_gables                 [[count, weight], ...] street-facing gables on 2-storey fronts
  house_types[].brick          full | lower | none | any  (overrides the share for that type)
  house_types[].build          builder variant for the style, e.g. Florida: stucco (classic hip-roof
                               stucco house) | craftsman (street gables, shutters, stone accents)
  materials.tile_share         share of houses with a clay barrel-tile roof (colours: materials.roof_tile)
  lot.mature_trees_per_lot     [lo, hi] mature yard trees on an established lot (front + back; they replace
                               the young yard trees; street-lawn trees stay). Unset = young trees only.
  lot.mature_tree_share        share of lots that are established (default 0.85)
  lot.mature_tree_mix          {kind: weight} from models/trees.py (default zone_suburb.MATURE_MIX:
                               shade_maple, shade_oak, tall_spruce, arborvitae)
  lot.layout                   zone_suburb.STYLE overrides inside the profile's area (spacing, setback,
                               w, d, pool, lanai, street_tree, front_tree, car)
In Florida profiles `brick` / `front_brick_share` describe the stone (ledgestone) accent.
"""
import copy
import os
import re
import zlib
from pathlib import Path

import numpy as np
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SEARCH = (os.path.join(ROOT, "private", "style_profiles"), os.path.join(HERE, "style_profiles"))
PROFILES = Path(HERE) / "style_profiles"          # public, generic profiles
DEFAULT = "midwest_2000s_traditional"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
HEX = re.compile(r"#[0-9a-fA-F]{6}")

GARAGES = ("none", "front_load_1", "front_load_2", "front_load_3", "side_load_2", "side_load_3")
PORCHES = ("none", "stoop", "covered_small", "covered_full")
ROOFS = ("gable", "hip", "cross_gable")


def _hex(h):
    h = str(h).lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


def _path(pid, public=False):
    if os.path.sep in str(pid) or str(pid).endswith((".yaml", ".yml")):
        p = str(pid)                        # relative paths (e.g. in regions.yaml) are repo-relative
        return p if os.path.isabs(p) or os.path.exists(p) else os.path.join(ROOT, p)
    roots = (PROFILES,) if public else SEARCH
    for d in roots:
        p = os.path.join(d, f"{pid}.yaml")
        if os.path.exists(p):
            return p
    raise FileNotFoundError(f"style profile {pid!r} not found in {roots}")


def _merge(base, over):
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        else:
            out[k] = v
    return out


def _load(path, public, parents=()):
    path = Path(path).resolve()
    if public and path.parent != PROFILES.resolve():
        raise ValueError("public builds require public style profiles")
    if path in parents:
        raise ValueError("cyclic style profile inheritance")
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    if raw.get("parent"):
        raw = _merge(_load(_path(raw["parent"], public), public, (*parents, path)), {k: v for k, v in raw.items() if k != "parent"})
    return raw


def load_profile(pid=DEFAULT, *, public=False):
    """Profile dict (validated, with parent fields merged) from an id, a .yaml path or a profile dict.
    Raises ValueError on bad weights or unknown enum values."""
    if isinstance(pid, dict):
        p = copy.deepcopy(pid)
        if p.get("parent"):
            p = _merge(_load(_path(p["parent"], public), public), {k: v for k, v in p.items() if k != "parent"})
    else:
        path = _path(pid, public)
        p = _load(path, public)
        p.setdefault("id", Path(path).stem)
    return validate_profile(p)


def portable_neighborhood(profile):
    """Serialize the neighborhood style schema without profile-selection or place metadata."""
    def fields(mapping, keys):
        return {key: mapping[key] for key in keys.split() if key in mapping}

    result = fields(profile, "base_style roof_pitch_deg front_gable_pitch_deg front_gables")
    result["house_types"] = [fields(row, "type weight floors roof garage porch brick build")
                             for row in profile["house_types"]]
    sections = {
        "materials": "brick door front_brick_share full_brick_share garage_door roof roof_tile shutters "
                     "siding stucco tile_share trim",
        "features": "chimney_share coach_lights dormer_share window_grids",
        "lot": "curb driveway_width_m fences_share mailbox mature_tree_mix mature_tree_share "
               "mature_trees_per_lot sidewalk street_tree_kind street_tree_share street_tree_spacing_m",
    }
    for section, keys in sections.items():
        if profile.get(section):
            result[section] = fields(profile[section], keys)
    if (profile.get("lot") or {}).get("layout"):
        result["lot"]["layout"] = fields(profile["lot"]["layout"],
            "back_trees bin car d front_tree hip hoop lamp_spacing lamp_variant lanai pack pool pool_in_woods "
            "setback side_yard spacing street_tree two_storey w")
    return result


def validate_profile(p):
    """Check a profile dict (house type weights and enums, colour palettes); returns it."""
    p.setdefault("id", "profile")
    ht = p.get("house_types") or []
    if not ht:
        raise ValueError(f"profile {p['id']}: no house_types")
    tot = sum(float(t.get("weight", 0)) for t in ht)
    if tot <= 0:
        raise ValueError(f"profile {p['id']}: house_types weights sum to 0")
    for t in ht:
        if t.get("garage", "front_load_2") not in GARAGES:
            raise ValueError(f"profile {p['id']}: unknown garage {t.get('garage')!r}")
        if t.get("porch", "stoop") not in PORCHES:
            raise ValueError(f"profile {p['id']}: unknown porch {t.get('porch')!r}")
        if t.get("roof", "gable") not in ROOFS:
            raise ValueError(f"profile {p['id']}: unknown roof {t.get('roof')!r}")
    mat = p.get("materials") or {}
    for kind, pairs in mat.items():
        if not isinstance(pairs, list) or kind in ("trim", "garage_door"):
            continue
        for ent in pairs:
            if not (isinstance(ent, (list, tuple)) and len(ent) == 2 and float(ent[1]) >= 0
                    and (HEX.fullmatch(str(ent[0])) or str(ent[0]) == "none")):
                raise ValueError(f"profile {p['id']}: bad {kind} palette entry {ent!r}")
    for key in ("trim", "garage_door"):
        if key in mat and not HEX.fullmatch(str(mat[key])):
            raise ValueError(f"profile {p['id']}: bad {key} colour")
    return p


def _pick(pairs, u):
    """[[value, weight], ...] -> value at cumulative fraction u."""
    pairs = [(v, float(w)) for v, w in pairs if float(w) > 0]
    if not pairs:
        return None
    tot = sum(w for _, w in pairs)
    acc = 0.0
    for v, w in pairs:
        acc += w / tot
        if u < acc:
            return v
    return pairs[-1][0]


def _col(pairs, u, jitter_u, amt):
    v = _pick(pairs, u)
    if v is None or str(v).lower() == "none":
        return None
    c = _hex(v)
    return np.clip(c * (1.0 + (jitter_u - 0.5) * amt), 0.0, 1.0)


def sample_house(prof, seed):
    """One house drawn from the profile, deterministic in (profile id, seed). -> dict:
    type, floors (1|2), roof ('gable'|'hip'|'cross_gable'), garage (GARAGES), porch (PORCHES),
    brick (rgb or None), brick_mode ('full'|'lower'|None), siding, roof_col, trim, shutters (rgb or None),
    door, garage_door (rgb), pitch_deg, gable_pitch_deg, front_gables (int), window_grids (bool),
    chimney (bool), dormer (bool) (not built yet), garage_left (bool), mailbox (lot style),
    mature_trees ([lo, hi] or None), mature_share, mature_mix (lot.mature_* fields),
    tile (bool, barrel-tile roof), build (house_types[].build or None)."""
    if isinstance(prof, str):
        prof = load_profile(prof)
    rng = np.random.default_rng([abs(int(seed)) % (2 ** 31), zlib.crc32(str(prof.get("id", "")).encode())])
    r = rng.random(24)
    types = prof["house_types"]
    t = _pick([(i, ty.get("weight", 0)) for i, ty in enumerate(types)], r[0])
    ty = types[t]
    mat = prof.get("materials") or {}
    feat = prof.get("features") or {}
    floors = 2 if int(ty.get("floors", 1)) >= 2 else 1
    bmode = ty.get("brick", "any")
    if bmode == "any":
        has_brick = r[1] < float(mat.get("front_brick_share", 0.5))
        full = r[2] < float(mat.get("full_brick_share", 0.0 if floors == 2 else 1.0))
        bmode = ("full" if full else "lower") if has_brick else "none"
    if floors == 1 and bmode == "lower":
        bmode = "full"                      # a 1-storey brick front is brick to the eave
    brick = _col(mat.get("brick") or [["#8E4A3A", 1]], r[3], r[4], 0.10) if bmode != "none" else None
    siding = _col(mat.get("siding") or [["#D6CDB6", 1]], r[5], r[6], 0.06)
    roof_col = _col(mat.get("roof") or [["#5A5652", 1]], r[7], r[8], 0.10)
    tile = bool(mat.get("roof_tile")) and bool(r[17] < float(mat.get("tile_share", 0.0))) and ty.get("build") != "craftsman"
    if tile:                                # Florida clay barrel tile instead of shingle
        roof_col = _col(mat["roof_tile"], r[7], r[8], 0.10)
    shutters = _col(mat.get("shutters") or [["none", 1]], r[9], 0.5, 0.0)
    door = _col(mat.get("door") or [["#7A2E2A", 1], ["#2F3B4C", 1], ["#2B2B2B", 1]], r[10], 0.5, 0.0)
    trim = _hex(mat.get("trim", "#F1EFE8"))
    gdoor = _hex(mat.get("garage_door", "#E6E3DA"))
    lo, hi = prof.get("roof_pitch_deg", [30, 37])
    pitch = float(lo) + (float(hi) - float(lo)) * r[11]
    glo, ghi = prof.get("front_gable_pitch_deg", [lo, hi])
    gpitch = float(glo) + (float(ghi) - float(glo)) * r[12]
    roof = ty.get("roof", "gable")
    if roof == "cross_gable":
        fg = _pick(prof.get("front_gables") or [[1, 0.6], [2, 0.4]], r[13])
        fg = max(1, int(fg))
    else:
        fg = int(_pick(prof.get("front_gables") or [[0, 1]], r[13]) or 0) if roof == "gable" else 0
    return dict(type=ty.get("type", f"type{t}"), floors=floors, roof=roof, garage=ty.get("garage", "front_load_2"),
                porch=ty.get("porch", "stoop"), brick=brick, brick_mode=None if bmode == "none" else bmode,
                siding=siding, roof_col=roof_col, trim=trim, shutters=shutters, door=door, garage_door=gdoor,
                pitch_deg=pitch, gable_pitch_deg=gpitch, front_gables=fg,
                window_grids=bool(feat.get("window_grids", False)),
                chimney=r[14] < float(feat.get("chimney_share", 0.0)),
                dormer=r[15] < float(feat.get("dormer_share", 0.0)),
                garage_left=r[16] < 0.5,
                mailbox=(prof.get("lot") or {}).get("mailbox", "classic"),
                street_tree=float((prof.get("lot") or {}).get("street_tree_share", 0.4)),
                street_tree_kind=(prof.get("lot") or {}).get("street_tree_kind"),
                mature_trees=(prof.get("lot") or {}).get("mature_trees_per_lot"),
                mature_share=float((prof.get("lot") or {}).get("mature_tree_share", 0.85)),
                mature_mix=(prof.get("lot") or {}).get("mature_tree_mix"),
                tile=tile, build=ty.get("build"))


def image_regions(image):
    """Return RGB pixels and masks for likely materials in a street-facing image."""
    image = image.convert("RGB")
    image.thumbnail((192, 120))
    rgb = np.asarray(image, dtype=float)
    y, x = np.ogrid[:rgb.shape[0], :rgb.shape[1]]
    y, x = y / rgb.shape[0], x / rgb.shape[1]
    r, g, b = np.moveaxis(rgb, -1, 0)
    value = rgb.mean(axis=2)
    spread = rgb.max(axis=2) - rgb.min(axis=2)
    sky = (y < 0.54) & ((b > r + 13) & (b >= g) | ((value > 218) & (spread < 21)))
    grass = (g > r + 6) & (g > b + 13)
    brick = (r > g + 18) & (r > b + 24) & (value < 170)
    center = (x > 0.09) & (x < 0.91)
    building = center & ~sky & ~grass & (value > 24)
    roof = building & (y > 0.14) & (y < 0.52) & (value < 153)
    wall = building & ~roof & (y > 0.28) & (y < 0.73) & (value > 63)
    stucco = wall & ~brick & (value > 147) & (r >= b + 9) & (spread < 48)
    masks = {"sky": sky, "grass": grass, "roof": roof, "brick": wall & brick,
             "siding": wall & ~brick & ~stucco, "stucco": stucco,
             "trim": wall & (value > 206) & (spread < 24)}
    return rgb, masks


def _cluster(pixels, maximum=4):
    """Deterministic RGB k-means with farthest-point seeding and frequency weights."""
    unique, counts = np.unique(pixels, axis=0, return_counts=True)
    centers = [unique[counts.argmax()]]
    for _ in range(min(maximum, len(unique)) - 1):
        distance = ((unique[:, None] - centers) ** 2).sum(axis=2).min(axis=1)
        if distance.max() < 12 ** 2:
            break
        centers.append(unique[distance.argmax()])
    centers = np.asarray(centers)
    for _ in range(15):
        labels = ((unique[:, None] - centers) ** 2).sum(axis=2).argmin(axis=1)
        updated = centers.copy()
        for i in range(len(centers)):
            members = labels == i
            if members.any():
                updated[i] = np.average(unique[members], weights=counts[members], axis=0)
        if np.allclose(centers, updated):
            break
        centers = updated
    sizes = np.bincount(labels, weights=counts, minlength=len(centers))
    return [["#" + "".join(f"{v:02x}" for v in np.rint(centers[i]).astype(int)), sizes[i] / sizes.sum()]
            for i in np.argsort(-sizes, kind="stable") if sizes[i]]


def fit_profile(images, base_profile):
    """Fit the material palettes and preserve fields that require qualitative observations."""
    from PIL import Image, UnidentifiedImageError
    profile = load_profile(base_profile)
    profile.setdefault("materials", {})
    samples = {kind: [] for kind in ("brick", "siding", "stucco", "roof", "trim")}
    if isinstance(images, (str, Path)):
        images = sorted(p for p in Path(images).glob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
    for image in images:
        try:
            if isinstance(image, Image.Image):
                rgb, masks = image_regions(image)
            else:
                with Image.open(image) as photo:
                    rgb, masks = image_regions(photo)
        except (OSError, UnidentifiedImageError):
            continue
        for kind, values in samples.items():
            pixels = rgb[masks[kind]]
            if len(pixels) >= 12:
                values.append(pixels[::max(1, len(pixels) // 300)])
    for kind, values in samples.items():
        if values:
            palette = _cluster(np.concatenate(values), maximum=1 if kind == "trim" else 4)
            profile["materials"][kind] = palette[0][0] if kind == "trim" else palette
    for kind in ("brick", "siding", "stucco", "roof"):        # plain floats for YAML
        if isinstance(profile["materials"].get(kind), list):
            profile["materials"][kind] = [[str(c), float(w)] for c, w in profile["materials"][kind]]
    return validate_profile(profile)


def area_polygon(prof):
    """The profile's `area` as a list of (lat, lon), or None."""
    a = prof.get("area")
    return [(float(p[0]), float(p[1])) for p in a] if a else None


def zone_profiles(cfg, default=None):
    """(default profile or None, [(profile, [(lat, lon), ...]), ...]) for a zone config dict:
    `style_profile:` (id) and `style_profiles:` (ids or {id:, area:} entries; the area falls back to
    the profile's own `area`). Missing profiles are skipped with a warning."""
    dflt = None
    pid = cfg.get("style_profile", default)
    if pid:
        try:
            dflt = load_profile(pid)
        except FileNotFoundError as e:
            print("warning:", e)
    areas = []
    for ent in cfg.get("style_profiles") or []:
        pid, area = (ent, None) if isinstance(ent, str) else (ent.get("id"), ent.get("area"))
        try:
            p = load_profile(pid)
        except FileNotFoundError as e:
            print("warning:", e)
            continue
        area = [(float(a), float(b)) for a, b in area] if area else area_polygon(p)
        if area and len(area) >= 3:
            areas.append((p, area))
    return dflt, areas


def lot(prof, key, default=None):
    return (prof.get("lot") or {}).get(key, default)


if __name__ == "__main__":
    import sys
    pr = load_profile(sys.argv[1] if len(sys.argv) > 1 else "midwest_2000s_traditional")
    import collections
    cnt = collections.Counter()
    for s in range(400):
        h = sample_house(pr, s)
        cnt[(h["type"], h["brick_mode"], h["garage"])] += 1
    for k, v in cnt.most_common():
        print(f"{v:4d}  {k}")
