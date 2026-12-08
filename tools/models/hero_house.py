"""Hero houses: a parametric, richly detailed single-family house for the one "hero" house of a zone
(original low-poly model; generic code, the parameters of any real house live in a private file).

    res = build(spec)             -> dict(near, far, eave, ridge, walk_top, blocks, footprint, garage_pt,
                                          door_pt, stoop_pt, tris)
    yard = yard_layout(spec, res) -> dict(paint={class: [Polygon]}, props=[(kind, x, z, yaw, opts)],
                                          trees=[(x, z, height, kind_or_None)])

Local frame (same as models/house.py): metres, +y up, ground at y = 0, the FRONT faces local -z (the
street). Seen from the street the viewer looks along +z, so local +x is on the viewer's LEFT.

The house is a union of rectangular blocks (main two-storey block, garage wing, a projecting wing ...),
which is how real suburban houses are massed and lets a spec follow a photo closely. Each block has
its own storeys, wall material (siding / brick / stucco, optional brick lower storey) and roof (hip,
gable with the ridge along x, gable with the ridge along z = a street-facing gable). Lower roofs simply
run into taller blocks (the depth buffer forms the valleys); walls hidden by a neighbouring block are
skipped, walls rising above a lower neighbour start at its eave.

Openings are tessellated INTO the wall plane (no coplanar overlays, see house.py): windows with
meeting rails, header trim and optional shutters, multi-unit (double/triple) windows with mullions,
a front door with a glass lite, transom and sidelights, panelled garage doors with a header and jambs.
Real 3D detail (proud of the walls by >= 5 cm): window sills, gutters (fascia + soffit) on every eave,
rake boards on the gables, downspouts, street-facing cross gables with a round vent, a covered front
porch (slab, columns, railings with balusters, hipped shed roof) or a stoop, a chimney, coach lights,
barrel-tile ridge caps.

spec keys (all optional except blocks):
  style: midwest | florida
  colors: {siding, brick, stucco, roof, trim, shutter, door, garage_door, window, chimney, porch_floor}
  pitch: roof pitch in degrees (default 32 midwest / 22 florida); tile: barrel-tile stripes + caps
  blocks: [{rect: [x0, x1, z0, z1], storeys: 1|2, roof: hip|gable_x|gable_z|flat, wall: siding|brick|stucco,
            lower: brick (lower storey material on the walls listed in lower_walls, default [front]),
            eave: wall height override, pitch: override,
            front|back|left|right: [opening, ...] or {windows: n} (evenly spaced single windows)}]
     opening: {kind: window|door|garage, at: position along the wall (front/back: local x, left/right:
               local z; the opening centre), w, storey: 1|2, units: 1-3, shutters: bool, panels: 4,
               lites: bool (garage top-row windows), sidelights: bool}
  front_gables: [{block: i, x0, x1, eave: optional}]   (cross gable on that block's front roof slope)
  porch: {block: i, x0, x1, depth, columns, railing: bool, gap: [x0, x1] (stair opening)}
  stoop: {block: i, at: x, w}                        (when there is no porch)
  chimney: {x, z, w, d, above: metres above the highest ridge}
  coach_lights: auto | [[x, y, z, yaw], ...]
  gable_vents: bool
"""
import math

import numpy as np
from shapely.geometry import Polygon, box as sbox
from shapely.ops import unary_union

from zone_common import Mesh, hexrgb, material_id
from models.house import (_quad, _tri, _facade, _glass, _slope, _mean_roof, TRIM_WHITE, WINDOW, GARAGE_DOOR,
                          EAVE_1, WIN_SILL, WIN_HEAD, DOOR_H)

NEAR_MAX = 800          # the hero house's own near model (brief: ~700; its chunk stays far below the 5000 cap)
FAR_MAX = 60

STOREY_H = 2.75         # floor-to-floor
WIN2_SILL, WIN2_HEAD = 3.70, 5.00
GDOOR_H = 2.2
OV = {"midwest": 0.40, "florida": 0.55}

DEFAULT_COLORS = {
    "midwest": dict(siding="#A9B3B8", brick="#9A5444", stucco="#E8DCC4", roof="#6F665E", trim="#F2F0EA",
                    shutter="#26292D", door="#3A2A26", garage_door="#E6E3DA", window="#3C4853", chimney=None,
                    porch_floor="#BDB8AD", stone="#9C8466", awning="#3D3A36"),
    "florida": dict(siding="#E8DCC4", brick="#B98B6A", stucco="#EADCC2", roof="#B8643F", trim="#F4F1EA",
                    shutter="#5B7A86", door="#5A4030", garage_door="#EEEBE3", window="#3E4C57", chimney=None,
                    porch_floor="#D8CDB4", stone="#9C8466", awning="#3D3A36"),
}
STONE_TONES = ("#9C8466", "#B8A184", "#7A6650", "#A89276", "#8E8A80", "#A39C8E", "#6F675C")
LANTERN = hexrgb("#1E2022")
LANTERN_GLASS = hexrgb("#F5D88A")


def _c(v):
    return hexrgb(v) if isinstance(v, str) else np.asarray(v, np.float64)


# ------------------------------------------------------------------ small 3D helpers
def _box(m, x0, x1, y0, y1, z0, z1, col, faces="nesw", top=True, top_col=None):
    """Axis box; faces: subset of n(-z) e(+x) s(+z) w(-x) to emit (hidden faces skipped)."""
    c = np.asarray(col, np.float64)
    if "n" in faces:
        _quad(m, (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), c, (0, 0, -1))
    if "s" in faces:
        _quad(m, (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), c * 0.97, (0, 0, 1))
    if "e" in faces:
        _quad(m, (x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0), c * 0.95, (1, 0, 0))
    if "w" in faces:
        _quad(m, (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), c * 0.95, (-1, 0, 0))
    if top:
        _quad(m, (x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1), top_col if top_col is not None else c, (0, 1, 0))


class _Wall:
    """One wall of a block in 2D: A -> B (x, z), outward normal n, s along A -> B."""

    def __init__(self, A, B, side):
        self.A, self.B = np.asarray(A, np.float64), np.asarray(B, np.float64)
        self.L = float(np.hypot(*(self.B - self.A)))
        self.u = (self.B - self.A) / self.L
        self.n = np.array([self.u[1], -self.u[0]])     # blocks are walked clockwise seen from above (+z south)
        self.side = side

    def s_of(self, at):
        """Opening position (local x on front/back, local z on left/right) -> s along the wall."""
        if self.side in ("front", "back"):
            return (at - self.A[0]) / self.u[0]
        return (at - self.A[1]) / self.u[1]

    def P(self, s, d=0.0, y=0.0):
        q = self.A + self.u * s + self.n * d
        return (float(q[0]), float(y), float(q[1]))


def _walls(x0, x1, z0, z1):
    # front (z0) runs +x, right (x1) runs +z, back (z1) runs -x, left (x0) runs -z: outward = (u.z, -u.x)
    return {"front": _Wall((x0, z0), (x1, z0), "front"), "left": _Wall((x1, z0), (x1, z1), "left"),
            "back": _Wall((x1, z1), (x0, z1), "back"), "right": _Wall((x0, z1), (x0, z0), "right")}
# NB "left"/"right" are as seen from the street (viewer looking +z: +x is on the viewer's left).


# ------------------------------------------------------------------ build
def build(spec, near_max=None, lod_off=()):
    near_max = int(spec.get("near_max", NEAR_MAX)) if near_max is None else int(near_max)
    style = spec.get("style", "midwest")
    style = style if style in DEFAULT_COLORS else "midwest"
    cols = dict(DEFAULT_COLORS[style])
    cols.update({k: v for k, v in (spec.get("colors") or {}).items() if v is not None})
    C = {k: (_c(v) if v is not None else None) for k, v in cols.items()}
    if C["chimney"] is None:
        C["chimney"] = C["brick"]
    trim, glass, shutter = C["trim"], _glass(C["window"]), C["shutter"]
    ov = float(spec.get("overhang", OV[style]))
    pitch0 = float(spec.get("pitch", 22.0 if style == "florida" else 32.0))
    tile = bool(spec.get("tile", style == "florida"))
    lod = {"shutters": True, "sills": True, "rails": True, "balusters": True, "downspouts": True, "lights": True,
           "side_windows": True, "rakes": True, "soffits": True, "caps": True, "vents": True}

    blocks = []
    for i, b in enumerate(spec["blocks"]):
        x0, x1, z0, z1 = (float(v) for v in b["rect"])
        st = 2 if int(b.get("storeys", 1)) >= 2 else 1
        eave = float(b.get("eave", EAVE_1 if st == 1 else EAVE_1 + STOREY_H))
        pitch = float(b.get("pitch", pitch0))
        blocks.append(dict(i=i, x0=x0, x1=x1, z0=z0, z1=z1, st=st, eave=eave, t=math.tan(math.radians(pitch)),
                           roof=b.get("roof", "hip"), wall=b.get("wall", "stucco" if style == "florida" else "siding"),
                           lower=b.get("lower"), lower_walls=b.get("lower_walls", ["front"]), spec=b))

    def mat(name):
        return C.get(name) if C.get(name) is not None else C["siding"]

    def block_poly(b):
        return sbox(b["x0"], b["z0"], b["x1"], b["z1"])

    def ridge_of(b):
        w, d = b["x1"] - b["x0"], b["z1"] - b["z0"]
        if b["roof"] == "flat":
            return b["eave"]
        if b["roof"] == "gable_x":
            half = d / 2 + 0.0
        elif b["roof"] == "gable_z":
            half = w / 2
        else:
            half = min(w, d) / 2
        return b["eave"] + half * b["t"]

    def wall_span(b, wname):
        """Visible vertical range(s) of a block wall: [(s0, s1, y_from)] after neighbours."""
        W = _walls(b["x0"], b["x1"], b["z0"], b["z1"])[wname]
        spans = [(0.0, W.L, 0.0)]
        for o in blocks:
            if o is b:
                continue
            # neighbour flush against this wall plane (its opposite wall on the same line)?
            if wname == "front" and abs(o["z1"] - b["z0"]) < 0.05 or wname == "back" and abs(o["z0"] - b["z1"]) < 0.05:
                lo, hi = max(o["x0"], b["x0"]), min(o["x1"], b["x1"])
            elif wname == "left" and abs(o["x0"] - b["x1"]) < 0.05 or wname == "right" and abs(o["x1"] - b["x0"]) < 0.05:
                lo, hi = max(o["z0"], b["z0"]), min(o["z1"], b["z1"])
            else:
                continue
            if hi - lo < 0.05:
                continue
            s_a, s_b = sorted((W.s_of(lo), W.s_of(hi)))
            ytop = o["eave"]
            out = []
            for s0, s1, yf in spans:
                if s_b <= s0 or s_a >= s1:
                    out.append((s0, s1, yf))
                    continue
                if s_a > s0:
                    out.append((s0, s_a, yf))
                if ytop < b["eave"] - 0.05:
                    out.append((max(s0, s_a), min(s1, s_b), max(yf, ytop)))
                if s_b < s1:
                    out.append((s_b, s1, yf))
            spans = out
        return W, spans

    def openings(b, wname, W):
        """-> (facade columns, 3D detail callbacks)"""
        raw = b["spec"].get(wname)
        if raw is None:
            raw = {"windows": 0}
        if isinstance(raw, dict):
            n = int(raw.get("windows", 0)) if (lod["side_windows"] or wname == "front") else 0
            st_ = b["st"]
            raw = []
            for k in range(n):
                s = W.L * (k + 0.5) / n
                at = W.A[0] + W.u[0] * s if wname in ("front", "back") else W.A[1] + W.u[1] * s
                raw.append({"kind": "window", "at": at, "storey": 1})
                if st_ == 2:
                    raw.append({"kind": "window", "at": at, "storey": 2})
        cols_, details = [], []
        front = wname == "front"
        for op in raw:
            kind = op.get("kind", "window")
            s = W.s_of(float(op["at"]))
            if kind == "window":
                units = int(op.get("units", 1))
                uw = float(op.get("w", 0.95 if units == 1 else 0.85))
                stn = int(op.get("storey", 1))
                sill, head = (WIN_SILL, WIN_HEAD) if stn == 1 else (WIN2_SILL, WIN2_HEAD)
                if op.get("tall"):
                    sill = 0.55 if stn == 1 else sill
                mull = 0.10
                tw = units * uw + (units - 1) * mull
                a = s - tw / 2
                rail = lod["rails"] and (front or op.get("rails"))
                mid = sill + (head - sill) * 0.52
                for k in range(units):
                    u0 = a + k * (uw + mull)
                    if rail:
                        ops = [(sill, mid - 0.03, glass), (mid - 0.03, mid + 0.03, trim), (mid + 0.03, head, glass)]
                    else:
                        ops = [(sill, head, glass)]
                    if front or op.get("header", False):
                        ops.append((head, head + 0.16, trim))
                    cols_.append((u0, u0 + uw, ops))
                    if k < units - 1:
                        cols_.append((u0 + uw, u0 + uw + mull, [(sill, head + 0.16, trim)]))
                if op.get("shutters") and lod["shutters"]:
                    swd = min(0.45, uw * 0.48)
                    for c0, c1 in ((a - swd - 0.04, a - 0.04), (a + tw + 0.04, a + tw + swd + 0.04)):
                        if spec.get("shutter_style") == "board":
                            # board-and-batten: two lighter battens across the boards
                            y0s, y1s = sill - 0.04, head + 0.04
                            bt = np.minimum(shutter * 1.35, 1.0)
                            cols_.append((c0, c1, [(y0s, y0s + 0.22, shutter), (y0s + 0.22, y0s + 0.3, bt), (y0s + 0.3, y1s - 0.3, shutter * 0.94),
                                                   (y1s - 0.3, y1s - 0.22, bt), (y1s - 0.22, y1s, shutter)]))
                        else:
                            cols_.append((c0, c1, [(sill - 0.04, head + 0.04, shutter)]))
                if lod["sills"] and (front or op.get("sill")):
                    details.append(("sill", W, a - 0.08, a + tw + 0.08, sill))
                if op.get("arch_vent"):
                    details.append(("lunette", W, s, tw, head + 0.16))
            elif kind == "door":
                dw = float(op.get("w", 1.0))
                a = s - dw / 2
                lite = [(0.0, 1.0, C["door"]), (1.0, 1.85, glass), (1.85, 2.10, C["door"])]
                cols_ += [(a, a + dw * 0.3, [(0.0, 2.10, C["door"])]), (a + dw * 0.3, a + dw * 0.7, lite),
                          (a + dw * 0.7, a + dw, [(0.0, 2.10, C["door"])])]
                if op.get("arch"):
                    # arched top panel: the middle third rises higher than the sides
                    cols_[-3][2].extend([(2.10, 2.22, C["door"]), (2.22, 2.38, trim)])
                    cols_[-2][2].extend([(2.10, 2.34, C["door"]), (2.34, 2.50, trim)])
                    cols_[-1][2].extend([(2.10, 2.22, C["door"]), (2.22, 2.38, trim)])
                    top = [(2.10, 2.38, trim)]
                else:
                    top = [(2.10, 2.42, glass), (2.42, 2.58, trim)] if op.get("transom", True) else [(2.10, 2.26, trim)]
                    for c in range(3):
                        cols_[-1 - c][2].extend(top)
                lo_, hi_ = a, a + dw
                if op.get("sidelights", False):
                    for c0, c1 in ((a - 0.36, a - 0.06), (a + dw + 0.06, a + dw + 0.36)):
                        cols_.append((c0, c1, [(0.0, 0.35, trim), (0.35, 2.10, glass)] + top))
                    cols_ += [(a - 0.06, a, [(0.0, 2.58, trim)]), (a + dw, a + dw + 0.06, [(0.0, 2.58, trim)])]
                    lo_, hi_ = a - 0.36, a + dw + 0.36
                cols_ += [(lo_ - 0.12, lo_, [(0.0, 2.58, trim)]), (hi_, hi_ + 0.12, [(0.0, 2.58, trim)])]
                details.append(("door", W, s))
            elif kind == "garage":
                gw = float(op.get("w", 4.9))
                a = s - gw / 2
                gd = C["garage_door"]
                groove = gd * 0.80
                npan = int(op.get("panels", 4))
                ops = []
                ph = GDOOR_H / npan
                if op.get("style") == "carriage":
                    gd = _c(op["color"]) if op.get("color") else gd
                    ops = [(0.0, 1.70, gd), (1.70, 1.78, gd * 1.12), (1.78, 2.08, glass, 0.12, gw - 0.12), (2.08, GDOOR_H, gd * 1.12)]
                    npan = 0
                for k in range(npan):
                    y0_ = k * ph + (0.03 if k else 0.0)
                    y1_ = (k + 1) * ph - 0.03 if k < npan - 1 else GDOOR_H
                    if k == npan - 1 and op.get("lites"):
                        ops.append((y0_, y0_ + 0.06, gd))
                        ops.append((y0_ + 0.06, y1_ - 0.08, glass, 0.25, gw - 0.25))
                        ops.append((y1_ - 0.08, y1_, gd))
                    else:
                        ops.append((y0_, y1_, gd * (1.0 + 0.03 * (k % 2))))
                    if k < npan - 1:
                        ops.append(((k + 1) * ph - 0.03, (k + 1) * ph + 0.03, groove))
                ops.append((GDOOR_H, GDOOR_H + 0.18, trim))
                cols_.append((a, a + gw, ops))
                cols_ += [(a - 0.14, a, [(0.0, GDOOR_H + 0.18, trim)]), (a + gw, a + gw + 0.14, [(0.0, GDOOR_H + 0.18, trim)])]
                details.append(("garage", W, s, gw))
                if op.get("style") == "carriage":
                    details.append(("carriage", W, s, gw, int(op.get("leaves", 4))))
        return _merge_cols(cols_), details

    # ----------------------------------------------------------- geometry builder (re-run while trimming)
    info = {}

    def make():
        m = Mesh()
        info.clear()
        info.update(door=None, garage=None, details=[], lights=[])
        top_ridge = 0.0
        for b in blocks:
            lcol = mat(b["lower"]) if b["lower"] else None
            for wname in ("front", "left", "back", "right"):
                wm = (b["spec"].get("walls") or {}).get(wname, b["wall"])
                wcol = mat(wm)
                W, spans = wall_span(b, wname)
                cl, det = openings(b, wname, W)
                info["details"] += det
                sh = (1.0, 0.96, 0.98, 0.95)[("front", "left", "back", "right").index(wname)]
                o3 = (W.n[0], 0.0, W.n[1])
                split = None
                base = wcol
                if lcol is not None and wname in b["lower_walls"]:
                    if b["st"] == 2:
                        base, split = lcol, (2.46 + 0.0, wcol * sh)
                    else:
                        base = lcol
                for s0, s1, yf in spans:
                    if s1 - s0 < 0.05:
                        continue
                    sub = Mesh()
                    # openings only on the fully visible spans (keep the columns inside this span)
                    cc = [(max(a, s0) - s0, min(c, s1) - s0, ops) for a, c, ops in cl if c > s0 + 0.02 and a < s1 - 0.02] if yf < 0.01 else []
                    A2 = W.A + W.u * s0
                    B2 = W.A + W.u * s1
                    if wm == "stone":
                        _stone_facade(sub, A2, B2, yf, b["eave"], cc, o3, sh, seed=b["i"] * 31 + len(wname))
                    else:
                        _facade(sub, A2, B2, yf, b["eave"], cc, base * sh, o3,
                                split=None if split is None or yf >= split[0] else split)
                    m.extend(sub)
            top_ridge = max(top_ridge, ridge_of(b))
        info["ridge"] = top_ridge
        rm = roofs()
        m.extend(rm)
        details(m)
        return m, rm

    def roofs():
        rm = Mesh()
        for b in blocks:
            x0, x1, z0, z1, ye, t = b["x0"], b["x1"], b["z0"], b["z1"], b["eave"], b["t"]
            rc = C["roof"]
            gcol = mat(b["wall"]) * 0.95
            stripes = 6 if tile else 0
            yb = ye - ov * t
            if b["roof"] == "flat":
                _box(rm, x0 - 0.1, x1 + 0.1, ye - 0.25, ye + 0.15, z0 - 0.1, z1 + 0.1, trim, top_col=rc * 0.8)
                continue
            if b["roof"] == "gable_x" or b["roof"] == "gable_z":
                along_x = b["roof"] == "gable_x"
                # frame: ridge along local X' ; map (X', Z') -> (x, z)
                if along_x:
                    fx0, fx1, fz0, fz1 = x0, x1, z0, z1
                    to = lambda X, Z: (X, Z)
                else:
                    fx0, fx1, fz0, fz1 = z0, z1, -x1, -x0
                    to = lambda X, Z: (-Z, X)
                sub = Mesh()
                zm = (fz0 + fz1) / 2
                yr = ye + (fz1 - fz0) / 2 * t
                xa, xb = fx0 - ov, fx1 + ov
                _slope(sub, (xa, yb, fz0 - ov), (xb, yb, fz0 - ov), (xb, yr, zm), (xa, yr, zm), rc, (0, 1, -1), stripes)
                _slope(sub, (xa, yb, fz1 + ov), (xb, yb, fz1 + ov), (xb, yr, zm), (xa, yr, zm), rc * 0.95, (0, 1, 1), stripes)
                gw = b["spec"].get("gable_walls") or {}
                for xe, o in ((fx0, -1), (fx1, 1)):
                    gname = ("left" if o < 0 else "right") if along_x else ("front" if o < 0 else "back")
                    gm = gw.get(gname, b["spec"].get("gable_wall", b["wall"]))
                    if gm == "stone":
                        _stone_gable(sub, xe, ye, yr, fz0, fz1, (o, 0, 0), seed=b["i"] * 7 + (o > 0))
                    else:
                        _tri(sub, (xe, ye, fz0), (xe, ye, fz1), (xe, yr, zm), mat(gm) * 0.95, (o, 0, 0))
                    if lod["rakes"] and gname == "front" and b["spec"].get("frieze", True):
                        fr = 0.07
                        _quad(sub, (xe + o * fr, ye - 0.16, fz0), (xe + o * fr, ye - 0.16, fz1), (xe + o * fr, ye + 0.04, fz1),
                              (xe + o * fr, ye + 0.04, fz0), trim, (o, 0, 0))
                        _quad(sub, (xe, ye + 0.04, fz0), (xe, ye + 0.04, fz1), (xe + o * fr, ye + 0.04, fz1), (xe + o * fr, ye + 0.04, fz0),
                              trim, (0, 1, 0))
                    if lod["vents"] and b["spec"].get("corbels"):
                        for zz, sg in ((fz0, 1), (fz1, -1)):
                            c0 = (xe + o * 0.04, yb - 0.02, zz - sg * (ov - 0.08))
                            sub.tri(c0, (xe + o * 0.04, yb - 0.02, zz + sg * 0.05), (xe + o * 0.04, yb - 0.5, zz + sg * 0.05),
                                    trim, out=(o, 0, 0), two_sided=True)
                    if lod["rakes"]:
                        for zz in (fz0 - ov, fz1 + ov):
                            xr = xe + o * ov
                            _quad(sub, (xr, yb - 0.18, zz), (xr, yr - 0.18, zm), (xr, yr, zm), (xr, yb, zz), trim, (o, 0, 0))
                    vk = b["spec"].get("vent", "round")
                    if lod["vents"] and vk and spec.get("gable_vents", True) and (fz1 - fz0) > 5 and ((o < 0 and not along_x) or b["spec"].get("vent_sides")):
                        if vk == "louver":
                            _louver(sub, (xe + o * 0.04, ye + (yr - ye) * 0.55, zm), (o, 0, 0), trim)
                        else:
                            _vent(sub, (xe + o * 0.05, ye + (yr - ye) * 0.45, zm), (o, 0, 0), 0.32, trim)
                if lod["caps"] and tile:
                    _cap(sub, (xa, yr, zm), (xb, yr, zm), rc)
                _map(sub, lambda X, Z: to(X, Z))
                rm.extend(sub)
                # gutters along the two eaves (in the block frame)
                if lod["soffits"]:
                    gut = Mesh()
                    for zz, o in ((fz0, -1), (fz1, 1)):
                        _gutter(gut, (xa, zz), (xb, zz), o, ov, yb, trim)
                    _map(gut, lambda X, Z: to(X, Z))
                    rm.extend(gut)
            else:
                from models.house import _roof_hip
                yr = _roof_hip(rm, x0, x1, z0, z1, ye, t, ov, rc, stripes=stripes)
                if lod["caps"] and tile:
                    _hip_caps(rm, x0 - ov, x1 + ov, z0 - ov, z1 + ov, yb, yr, rc)
                if lod["soffits"]:
                    for (ax, az), (bx, bz), o in (((x0 - ov, z0), (x1 + ov, z0), (0, -1)), ((x1, z0 - ov), (x1, z1 + ov), (1, 0)),
                                                  ((x0 - ov, z1), (x1 + ov, z1), (0, 1)), ((x0, z0 - ov), (x0, z1 + ov), (-1, 0))):
                        _gutter_xz(rm, (ax, az), (bx, bz), o, ov, yb, trim)
        # street-facing cross gables on a block's front slope
        for g in spec.get("front_gables") or []:
            b = blocks[int(g.get("block", 0))]
            gx0, gx1 = float(g["x0"]), float(g["x1"])
            ye = float(g.get("eave", b["eave"]))
            t = b["t"]
            z0 = b["z0"] - float(g.get("proj", 0.0))
            half = (gx1 - gx0) / 2
            xm = (gx0 + gx1) / 2
            rg = ye + half * t
            yo = ye - ov * t
            zr = z0 + half + 0.6
            rc = C["roof"]
            gcol = mat(g.get("wall", b["wall"]))
            st_ = 6 if tile else 0
            _slope(rm, (gx0 - ov, yo, z0 - ov), (xm, rg, z0 - ov), (xm, rg, zr), (gx0 - ov, yo, zr), rc * 1.02, (-1, 1, 0), 0)
            _slope(rm, (gx1 + ov, yo, z0 - ov), (xm, rg, z0 - ov), (xm, rg, zr), (gx1 + ov, yo, zr), rc * 0.92, (1, 1, 0), 0)
            _tri(rm, (gx0, ye, z0), (gx1, ye, z0), (xm, rg, z0), gcol, (0, 0, -1))
            if g.get("proj", 0.0) > 0.05:      # projecting gable: side cheeks down to the main wall
                pass
            if lod["rakes"]:
                for xa_, sgn in ((gx0 - ov, -1), (gx1 + ov, 1)):
                    _quad(rm, (xa_, yo - 0.18, z0 - ov), (xm, rg - 0.18, z0 - ov), (xm, rg, z0 - ov), (xa_, yo, z0 - ov), trim, (0, 0, -1))
            if lod["vents"] and g.get("vent", True) and half > 1.6:
                _vent(rm, (xm, ye + (rg - ye) * 0.42, z0 - 0.05), (0, 0, -1), min(0.42, half * 0.16), trim)
            if lod["caps"] and tile:
                _cap(rm, (xm, rg, z0 - ov), (xm, rg, zr), rc)
        return rm

    def details(m):
        dm = Mesh()
        for d in info["details"]:
            kind, W = d[0], d[1]
            if kind == "sill":
                _, _, a, c, y = d
                p0, p1 = W.P(a, 0.0, y - 0.07), W.P(c, 0.0, y - 0.07)
                q0, q1 = W.P(a, 0.07, y - 0.07), W.P(c, 0.07, y - 0.07)
                o = (W.n[0], 0.0, W.n[1])
                _quad(dm, q0, q1, (q1[0], y, q1[2]), (q0[0], y, q0[2]), trim, o)
                _quad(dm, p0, p1, (q1[0], y, q1[2]), (q0[0], y, q0[2]), trim, (0, 1, 0))
            elif kind == "lunette":
                _, _, s, tw, y = d
                _vent(dm, W.P(s, 0.05, y + 0.25), (W.n[0], 0, W.n[1]), min(0.45, tw * 0.22), trim, half=True)
            elif kind == "door":
                info["door"] = (W, d[2])
            elif kind == "garage":
                info["garage"] = (W, d[2], d[3])
            elif kind == "carriage":
                _carriage(dm, W, d[2], d[3], d[4], trim, glass)
        for aw in spec.get("awnings") or []:
            b = blocks[int(aw.get("block", 0))]
            W = _walls(b["x0"], b["x1"], b["z0"], b["z1"])[aw.get("wall", "front")]
            _awning(dm, W, W.s_of(float(aw["x0"])), W.s_of(float(aw["x1"])), float(aw.get("y", 2.75)),
                    float(aw.get("depth", 0.85)), C["awning"], trim, seams=lod["caps"])
        # porch or stoop
        p = spec.get("porch")
        if p:
            b = blocks[int(p.get("block", 0))]
            _porch(dm, b, p, C, trim, lod, ov)
            # porch ceiling light (night lights: a warm pool on the porch floor), over the door if it opens here
            Wp = _walls(b["x0"], b["x1"], b["z0"], b["z1"])["front"]
            s0, s1 = sorted((Wp.s_of(float(p["x0"])), Wp.s_of(float(p["x1"]))))
            sl = (s0 + s1) / 2
            dW = info["door"][0] if info["door"] is not None else None
            if dW is not None and np.allclose(dW.A, Wp.A) and np.allclose(dW.u, Wp.u) and s0 <= info["door"][1] <= s1:
                sl = info["door"][1]
            ytop = float(p.get("roof_y", min(b["eave"], EAVE_1 + 0.25)))
            x_, y_, z_ = Wp.P(sl, float(p.get("depth", 2.2)) * 0.45, ytop - 0.35)
            info["lights"].append(("porch", float(x_), float(y_), float(z_), float(p.get("floor", 0.42))))
        elif info["door"] is not None and spec.get("stoop", True) is not False:
            W, s = info["door"]
            st = spec.get("stoop") or {}
            w = float(st.get("w", 2.2)) if isinstance(st, dict) else 2.2
            dep = float(st.get("depth", 1.4)) if isinstance(st, dict) else 1.4
            _slab(dm, W, s - w / 2, s + w / 2, 0.0, dep, 0.0, 0.32, C["porch_floor"])
            _slab(dm, W, s - w / 2 + 0.2, s + w / 2 - 0.2, dep, dep + 0.34, 0.0, 0.16, C["porch_floor"] * 0.96)
            if isinstance(st, dict) and st.get("portico"):
                from models.house import _porch as hp
                hp(dm, W.A, W.B, s - w / 2, s + w / 2, dep, min(b_eave(blocks, W) - 0.2, 2.9), C["porch_floor"], C["roof"], trim, posts=2)
        # chimney
        ch = spec.get("chimney")
        if ch:
            cx, cz = float(ch["x"]), float(ch["z"])
            w, d = float(ch.get("w", 1.5)), float(ch.get("d", 0.9))
            ytop = _roof_max(m, cx - w / 2 - 0.6, cx + w / 2 + 0.6, cz - d / 2 - 0.6, cz + d / 2 + 0.6, info["ridge"]) + float(ch.get("above", 0.9))
            cc = C["chimney"]
            _box(dm, cx - w / 2, cx + w / 2, 0.0, ytop, cz - d / 2, cz + d / 2, cc, top=False)
            _box(dm, cx - w / 2 - 0.08, cx + w / 2 + 0.08, ytop, ytop + 0.22, cz - d / 2 - 0.08, cz + d / 2 + 0.08,
                 hexrgb("#8A8780"), top_col=hexrgb("#3A3A3A"))
        # coach lights beside the front door and the garage door
        if lod["lights"]:
            lights = spec.get("coach_lights", "auto")
            pts = []
            if lights == "auto":
                if info["door"] is not None:
                    W, s = info["door"]
                    if not p:      # under a porch the porch ceiling light is enough
                        pts += [(W, s - 0.95, 1.75), (W, s + 0.95, 1.75)]
                    else:
                        pts += [(W, s + 0.95, 1.75)]
                if info["garage"] is not None:
                    W, s, gw = info["garage"]
                    pts += [(W, s - gw / 2 - 0.45, 1.95), (W, s + gw / 2 + 0.45, 1.95)]
                for W, s, y in pts:
                    q = W.P(s, 0.0, y)
                    _lantern(dm, q, W.n)
                    lq = W.P(s, 0.18, y)
                    info["lights"].append(("coach", float(lq[0]), float(lq[1]), float(lq[2]), 0.0))
            else:
                for x, y, z, yaw in lights:
                    th = math.radians(yaw)
                    _lantern(dm, (x, y, z), np.array([math.sin(th), -math.cos(th)]))
                    info["lights"].append(("coach", x + 0.18 * math.sin(th), y, z - 0.18 * math.cos(th), 0.0))
        # downspouts at the front corners of each block
        if lod["downspouts"]:
            for b in blocks:
                if b["roof"] == "flat":
                    continue
                yb = b["eave"] - ov * b["t"]
                for x in (b["x0"] + 0.12, b["x1"] - 0.12):
                    covered = any(o is not b and o["x0"] - 0.05 <= x <= o["x1"] + 0.05 and o["z1"] >= b["z0"] - 0.05 and o["z0"] < b["z0"]
                                  for o in blocks)
                    if covered:
                        continue
                    z = b["z0"] - 0.05
                    _box(dm, x - 0.05, x + 0.05, 0.05, yb, z - 0.08, z, trim * 0.97, faces="new", top=False)
        m.extend(dm)

    for k in lod_off:
        lod[k] = False
    near, rm = make()
    order = ["caps", "rails", "downspouts", "side_windows", "balusters", "vents", "soffits", "lights", "sills", "rakes", "shutters"]
    for k in order:
        if len(near) <= near_max:
            break
        lod[k] = False
        near, rm = make()

    if TEXTURES:
        _hero_texture(near, C, glass, tile, style)

    # footprint, colliders, walk tops
    polys = [block_poly(b) for b in blocks]
    fp = unary_union(polys)
    if fp.geom_type != "Polygon":
        fp = fp.convex_hull
    roofP, _, _ = near.arrays()
    walk = []
    for b, pb in zip(blocks, polys):
        from shapely import contains_xy
        walk.append(_mean_roof(roofP, lambda X, Z, pb=pb: contains_xy(pb, X, Z), pb.bounds, b["eave"]))
    walk_all = _mean_roof(roofP, lambda X, Z: __import__("shapely").contains_xy(fp, X, Z), fp.bounds, max(b["eave"] for b in blocks))
    far = _far(blocks, C, ov, ridge_of)
    gpt = dpt = stoop = None
    if info["garage"] is not None:
        W, s, gw = info["garage"]
        q = W.P(s, 0.05)
        gpt = (q[0], q[2])
    if info["door"] is not None:
        W, s = info["door"]
        q = W.P(s, 0.05)
        dpt = (q[0], q[2])
        pd = (spec.get("porch") or {}).get("depth", 1.75) if spec.get("porch") else 1.75
        q2 = W.P(s, pd + 0.3)
        stoop = (q2[0], q2[2])
    return dict(near=near, far=far, roof_mesh=rm, block_eaves=[float(b["eave"]) for b in blocks],
                eave=float(max(b["eave"] for b in blocks)), ridge=float(info["ridge"]),
                walk_top=float(walk_all), blocks=[(pb, float(w_)) for pb, w_ in zip(polys, walk)], footprint=fp,
                garage_pt=gpt, door_pt=dpt, stoop_pt=stoop, tris=len(near), lod={k: v for k, v in lod.items()},
                lights=list(info.get("lights", [])))


def _roof_max(m, x0, x1, z0, z1, default):
    """Highest roof surface over a small rectangle (sampled), for the chimney top."""
    P, _, _ = m.arrays()
    P = P[(P[:, :, 1].min(axis=1) > 2.0)]
    best = -1.0
    for x in np.linspace(x0, x1, 4):
        for z in np.linspace(z0, z1, 4):
            for (ax, ay, az), (bx, by, bz), (cx, cy, cz) in P:
                den = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
                if abs(den) < 1e-9:
                    continue
                l0 = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / den
                l1 = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / den
                if l0 >= 0 and l1 >= 0 and l0 + l1 <= 1:
                    best = max(best, l0 * ay + l1 * by + (1 - l0 - l1) * cy)
    return best if best > 0 else default


def _merge_cols(cols):
    """Merge opening columns that overlap along the wall (a ground-floor door under an upper-storey
    window, stacked windows of two storeys): split at every column edge and give each piece the ops of
    every column covering it. Narrow 5-tuple ops become plain ops on the pieces inside their inset."""
    if not cols:
        return cols
    edges = sorted({round(v, 4) for c in cols for v in (c[0], c[1])} |
                   {round(c[0] + op[3], 4) for c in cols for op in c[2] if len(op) == 5} |
                   {round(c[0] + op[4], 4) for c in cols for op in c[2] if len(op) == 5})
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b - a < 0.02:
            continue
        mid = (a + b) / 2
        ops = []
        for s0, s1, cops in cols:
            if s0 <= mid <= s1:
                for op in cops:
                    if len(op) == 5:
                        if s0 + op[3] <= mid <= s0 + op[4]:
                            ops.append(op[:3])
                    else:
                        ops.append(op)
        if ops:
            out.append((a, b, ops))
    # adjacent pieces with identical ops collapse back into one column
    merged = []
    for c in out:
        if merged and abs(merged[-1][1] - c[0]) < 1e-6 and _same_ops(merged[-1][2], c[2]):
            merged[-1] = (merged[-1][0], c[1], merged[-1][2])
        else:
            merged.append(c)
    return merged


def _same_ops(a, b):
    if len(a) != len(b):
        return False
    for x, y in zip(sorted(a, key=lambda o: o[0]), sorted(b, key=lambda o: o[0])):
        if abs(x[0] - y[0]) > 1e-6 or abs(x[1] - y[1]) > 1e-6 or not np.allclose(np.asarray(x[2]), np.asarray(y[2])):
            return False
    return True


def b_eave(blocks, W):
    return min(b["eave"] for b in blocks)


# ------------------------------------------------------------------ detail pieces
def _map(m, fn):
    for i, P in enumerate(m._P):
        Q = P.copy()
        X, Z = fn(P[..., 0], P[..., 2])
        Q[..., 0], Q[..., 2] = X, Z
        m._P[i] = Q


def _gutter(m, a, b, o, ov, yb, trim):
    """Gutter in a gable frame along X' at Z' = a[1] (wall line), overhang towards o (+-1 in Z')."""
    (xa, z), (xb, _) = a, b
    zf = z + o * (ov - 0.02)
    _quad(m, (xa, yb - 0.17, zf), (xb, yb - 0.17, zf), (xb, yb + 0.01, zf), (xa, yb + 0.01, zf), trim, (0, 0, o))
    _quad(m, (xa, yb - 0.17, z), (xb, yb - 0.17, z), (xb, yb - 0.17, zf), (xa, yb - 0.17, zf), trim * 0.86, (0, -1, 0))


def _gutter_xz(m, a, b, o, ov, yb, trim):
    """Hip-roof gutter: a, b = ends at the wall line (x, z), o = outward (ox, oz)."""
    ox, oz = o
    A0 = (a[0], a[1]); B0 = (b[0], b[1])
    Af = (a[0] + ox * (ov - 0.02), a[1] + oz * (ov - 0.02))
    Bf = (b[0] + ox * (ov - 0.02), b[1] + oz * (ov - 0.02))
    _quad(m, (Af[0], yb - 0.17, Af[1]), (Bf[0], yb - 0.17, Bf[1]), (Bf[0], yb + 0.01, Bf[1]), (Af[0], yb + 0.01, Af[1]), trim, (ox, 0, oz))
    _quad(m, (A0[0], yb - 0.17, A0[1]), (B0[0], yb - 0.17, B0[1]), (Bf[0], yb - 0.17, Bf[1]), (Af[0], yb - 0.17, Af[1]), trim * 0.86, (0, -1, 0))


def _cap(m, a, b, col):
    """Ridge cap: a low triangular roll along a -> b (2 quads)."""
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    d = b - a
    side = np.array([-d[2], 0.0, d[0]])
    side = side / max(np.linalg.norm(side), 1e-9) * 0.13
    up = np.array([0.0, 0.10, 0.0])
    cc = np.minimum(col * 1.12, 1.0)
    _quad(m, a + side - up * 0.6, b + side - up * 0.6, b + up, a + up, cc, side + up)
    _quad(m, a - side - up * 0.6, b - side - up * 0.6, b + up, a + up, cc * 0.94, -side + up)


def _hip_caps(m, X0, X1, Z0, Z1, yb, yr, col):
    W, D = X1 - X0, Z1 - Z0
    h = min(W, D) / 2
    xm, zm = (X0 + X1) / 2, (Z0 + Z1) / 2
    if W >= D:
        ra, rb = (X0 + h, zm), (X1 - h, zm)
    else:
        ra, rb = (xm, Z0 + h), (xm, Z1 - h)
    if math.hypot(rb[0] - ra[0], rb[1] - ra[1]) > 0.1:
        _cap(m, (ra[0], yr, ra[1]), (rb[0], yr, rb[1]), col)
    for (cx, cz) in ((X0, Z0), (X1, Z0), (X1, Z1), (X0, Z1)):
        r = ra if math.hypot(cx - ra[0], cz - ra[1]) < math.hypot(cx - rb[0], cz - rb[1]) else rb
        _cap(m, (cx, yb, cz), (r[0], yr, r[1]), col)


def _vent(m, c, n, r, col, half=False):
    """Round (octagonal) gable vent / half-round lunette, 4-5 cm proud of the wall: 6 or 3 tris + rim."""
    c = np.asarray(c, np.float64)
    n = np.asarray(n, np.float64)
    u = np.array([-n[2], 0.0, n[0]])
    u = u / max(np.linalg.norm(u), 1e-9)
    up = np.array([0.0, 1.0, 0.0])
    k = 8
    a0, a1 = (0.0, math.pi) if half else (0.0, 2 * math.pi)
    steps = 4 if half else k
    pts = [c + u * r * math.cos(a0 + (a1 - a0) * i / steps) + up * r * math.sin(a0 + (a1 - a0) * i / steps) for i in range(steps + (1 if half else 0))]
    for i in range(1, len(pts) - 1):
        m.tri(pts[0], pts[i], pts[i + 1], col, out=n)
    if not half:
        dark = col * 0.55
        q = [c + (p - c) * 0.62 + n * 0.012 for p in pts]
        for i in range(1, len(q) - 1, 2):
            m.tri(q[0], q[i], q[min(i + 1, len(q) - 1)], dark, out=n)


def _lantern(m, q, n):
    """Coach light on the wall at q (x, y, z), facing n (2D): wall plate, glass box, dark cap (12 tris)."""
    x, y, z = q
    nx, nz = float(n[0]), float(n[1])
    ux, uz = -nz, nx
    def P(s, d, h):
        return (x + ux * s + nx * d, y + h, z + uz * s + nz * d)
    w, d0, d1 = 0.11, 0.06, 0.26
    out = (nx, 0.0, nz)
    _quad(m, P(-w, d1, -0.2), P(w, d1, -0.2), P(w, d1, 0.14), P(-w, d1, 0.14), LANTERN_GLASS, out)
    _quad(m, P(-w, d0, -0.2), P(-w, d1, -0.2), P(-w, d1, 0.14), P(-w, d0, 0.14), LANTERN_GLASS * 0.85, (-ux, 0, -uz))
    _quad(m, P(w, d0, -0.2), P(w, d1, -0.2), P(w, d1, 0.14), P(w, d0, 0.14), LANTERN_GLASS * 0.85, (ux, 0, uz))
    apex = P(0, (d0 + d1) / 2, 0.30)
    _tri(m, P(-w - 0.02, d1 + 0.02, 0.14), P(w + 0.02, d1 + 0.02, 0.14), apex, LANTERN, (nx, 0.7, nz))
    _tri(m, P(-w - 0.02, d0, 0.14), P(-w - 0.02, d1 + 0.02, 0.14), apex, LANTERN, (-ux, 0.7, -uz))
    _tri(m, P(w + 0.02, d0, 0.14), P(w + 0.02, d1 + 0.02, 0.14), apex, LANTERN, (ux, 0.7, uz))
    _quad(m, P(-w, d0, -0.2), P(w, d0, -0.2), P(w, d1, -0.2), P(-w, d1, -0.2), LANTERN, (0, -1, 0))


def _slab(m, W, s0, s1, d0, d1, y0, y1, col):
    """Concrete slab / step in front of wall W between s0..s1, from depth d0 to d1 (top + 3 sides)."""
    o = (W.n[0], 0.0, W.n[1])
    u = (W.u[0], 0.0, W.u[1])
    _quad(m, W.P(s0, d0, y1), W.P(s1, d0, y1), W.P(s1, d1, y1), W.P(s0, d1, y1), col, (0, 1, 0))
    _quad(m, W.P(s0, d1, y0), W.P(s1, d1, y0), W.P(s1, d1, y1), W.P(s0, d1, y1), col * 0.9, o)
    _quad(m, W.P(s0, d0, y0), W.P(s0, d1, y0), W.P(s0, d1, y1), W.P(s0, d0, y1), col * 0.85, (-u[0], 0, -u[2]))
    _quad(m, W.P(s1, d0, y0), W.P(s1, d1, y0), W.P(s1, d1, y1), W.P(s1, d0, y1), col * 0.85, u)


def _porch(m, b, p, C, trim, lod, ov):
    """Covered front porch on block b's front wall: slab with steps, square columns, railings with
    balusters (leaving the stair gap), a hipped shed roof with fascia and a white ceiling."""
    W = _walls(b["x0"], b["x1"], b["z0"], b["z1"])["front"]
    s0, s1 = W.s_of(float(p["x0"])), W.s_of(float(p["x1"]))
    s0, s1 = min(s0, s1), max(s0, s1)
    dep = float(p.get("depth", 2.2))
    fy = float(p.get("floor", 0.42))
    floor = C["porch_floor"]
    _slab(m, W, s0, s1, 0.0, dep, 0.0, fy, floor)
    gap = p.get("gap")
    if gap:
        g0, g1 = sorted((W.s_of(float(gap[0])), W.s_of(float(gap[1]))))
    else:
        mid = (s0 + s1) / 2
        g0, g1 = mid - 0.8, mid + 0.8
    # two steps down in the gap
    _slab(m, W, g0, g1, dep, dep + 0.32, 0.0, fy * 0.5, floor * 0.95)
    # roof: low-slope shed from the wall to the front, hipped ends
    ytop = float(p.get("roof_y", min(b["eave"], EAVE_1 + 0.25)))
    ylo = ytop - 0.55
    rc = C["roof"]
    o = (W.n[0], 0.0, W.n[1])
    po = 0.3
    A, B = W.P(s0 - po, -0.02, ytop), W.P(s1 + po, -0.02, ytop)
    Af, Bf = W.P(s0 - po, dep + po, ylo), W.P(s1 + po, dep + po, ylo)
    Ai, Bi = W.P(s0 + 0.4, dep * 0.45, ytop - 0.1), W.P(s1 - 0.4, dep * 0.45, ytop - 0.1)
    _quad(m, Af, Bf, Bi, Ai, rc, (W.n[0] * 0.4, 1.0, W.n[1] * 0.4))
    _quad(m, A, Ai, Bi, B, rc * 0.96, (W.n[0] * 0.1, 1.0, W.n[1] * 0.1))
    _tri(m, A, Af, Ai, rc * 0.92, (-W.u[0], 1.0, -W.u[1]))
    _tri(m, B, Bf, Bi, rc * 0.92, (W.u[0], 1.0, W.u[1]))
    # fascia (front + ends) and ceiling
    _quad(m, W.P(s0 - po, dep + po, ylo - 0.28), W.P(s1 + po, dep + po, ylo - 0.28), Bf, Af, trim, o)
    _quad(m, W.P(s0 - po, 0, ylo - 0.28), W.P(s0 - po, dep + po, ylo - 0.28), Af, W.P(s0 - po, 0, ytop), trim * 0.95, (-W.u[0], 0, -W.u[1]))
    _quad(m, W.P(s1 + po, 0, ylo - 0.28), W.P(s1 + po, dep + po, ylo - 0.28), Bf, W.P(s1 + po, 0, ytop), trim * 0.95, (W.u[0], 0, W.u[1]))
    _quad(m, W.P(s0 - po, 0, ylo - 0.28), W.P(s1 + po, 0, ylo - 0.28), W.P(s1 + po, dep + po, ylo - 0.28),
          W.P(s0 - po, dep + po, ylo - 0.28), trim * 0.9, (0, -1, 0))
    # columns
    ncol = int(p.get("columns", 4))
    cw = 0.13
    taper = float(p.get("taper", 0.0))
    ss = [s0 + 0.2 + (s1 - s0 - 0.4) * k / max(ncol - 1, 1) for k in range(ncol)]
    dcol = dep - 0.22
    for s in ss:
        P = lambda ds, dd, y: W.P(s + ds, dcol + dd, y)
        yc0, yc1 = fy, ylo - 0.28
        if taper > 0:          # Craftsman: a wider base box, tapered shaft
            cb = cw + taper
            yb_ = fy + 0.9
            for (a1, a2), on in ((((-cb, cb), (cb, cb)), o), (((cb, -cb), (cb, cb)), (W.u[0], 0, W.u[1])),
                                 (((-cb, -cb), (-cb, cb)), (-W.u[0], 0, -W.u[1]))):
                _quad(m, P(a1[0], a1[1], yc0), P(a2[0], a2[1], yc0), P(a2[0], a2[1], yb_), P(a1[0], a1[1], yb_), trim * 0.95, on)
            _quad(m, P(-cb, -cb, yb_), P(cb, -cb, yb_), P(cb, cb, yb_), P(-cb, cb, yb_), trim, (0, 1, 0))
            yc0 = yb_
        k_ = 1.0 + taper / cw * 0.6 if taper > 0 else 1.0
        for (a1, a2), on in ((((-cw, cw), (cw, cw)), o), (((cw, -cw), (cw, cw)), (W.u[0], 0, W.u[1])),
                             (((-cw, -cw), (-cw, cw)), (-W.u[0], 0, -W.u[1]))):
            _quad(m, P(a1[0] * k_, a1[1] * k_, yc0), P(a2[0] * k_, a2[1] * k_, yc0), P(a2[0], a2[1], yc1), P(a1[0], a1[1], yc1), trim, on)
    # railings between columns, skipping the stair gap
    if p.get("railing", True):
        for sa, sb in zip(ss[:-1], ss[1:]):
            a, c = sa + cw, sb - cw
            if a < g1 and c > g0:          # this bay holds the stairs
                continue
            y0, y1 = fy + 0.08, fy + 0.92
            d_ = dcol
            _quad(m, W.P(a, d_ + 0.05, y1 - 0.08), W.P(c, d_ + 0.05, y1 - 0.08), W.P(c, d_ + 0.05, y1), W.P(a, d_ + 0.05, y1), trim, o)
            _quad(m, W.P(a, d_ - 0.05, y1), W.P(c, d_ - 0.05, y1), W.P(c, d_ + 0.05, y1), W.P(a, d_ + 0.05, y1), trim, (0, 1, 0))
            _quad(m, W.P(a, d_, y0), W.P(c, d_, y0), W.P(c, d_, y0 + 0.07), W.P(a, d_, y0 + 0.07), trim, o)
            if lod["balusters"]:
                n = max(2, int((c - a) / 0.22))
                for k in range(1, n):
                    s = a + (c - a) * k / n
                    m.quad(W.P(s - 0.025, d_, y0 + 0.07), W.P(s + 0.025, d_, y0 + 0.07), W.P(s + 0.025, d_, y1 - 0.08),
                           W.P(s - 0.025, d_, y1 - 0.08), trim * 0.97, out=o, two_sided=True)
            else:
                # one translucent-looking panel instead of balusters
                m.quad(W.P(a, d_, y0 + 0.07), W.P(c, d_, y0 + 0.07), W.P(c, d_, y1 - 0.08), W.P(a, d_, y1 - 0.08),
                       trim * 0.9, out=o, two_sided=True)


TEXTURES = True        # tag the near mesh with texture materials (tools/textures, PNCK v2)


def _hero_texture(m, C, glass, tile, style="midwest"):
    """Materials by colour (models/texmap.py): windows, shutters, brick, siding / stucco, shingles or
    clay tile, porch floor concrete. The garage door keeps its modelled panels; stone courses are
    tagged ledgestone where they are built."""
    from models import texmap
    g = np.asarray(glass, np.float64)
    table = [(C["trim"], "", (1.0, 0.97, 0.96)),
             (C["garage_door"], "", texmap.SHADES),
             ([g[0], g[1]] if g.ndim == 2 else [g], "window_colonial", texmap.SHADES + (1.18,)),
             (C["shutter"], "shutter"),
             (C["brick"], texmap.brick_material(C["brick"]) if C.get("brick") is not None else None),
             (C["siding"], "siding_lap"),
             (C["stucco"], "stucco")]
    if style == "florida":
        table[-2], table[-1] = table[-1], table[-2]
    table += [
             (C["roof"], "clay_tile_roof" if tile else "shingle_arch"),
             (C["porch_floor"], "concrete")]
    texmap.assign(m, table)


def _stone_facade(m, A, B, y0, y1, cols, out, sh, seed=0):
    """Stacked ledgestone wall: the facade drawn in 0.3-0.45 m courses of varied stone tones (each
    course its own _facade pass, so openings cut through every course)."""
    rng = np.random.default_rng(seed + 991)
    y = y0
    while y < y1 - 0.05:
        h = 0.42 + 0.2 * rng.random()
        yb = min(y1, y + h)
        if y1 - yb < 0.12:
            yb = y1
        tone = hexrgb(STONE_TONES[int(rng.random() * len(STONE_TONES))]) * (0.93 + 0.12 * rng.random())
        lo, hi = tone * 0.9, np.minimum(tone * 1.06, 1.0)
        tmp = Mesh()
        _facade(tmp, A, B, y, yb, cols, np.stack([lo, hi]) * sh, out)
        if TEXTURES:
            from models import texmap
            texmap.assign(tmp, [(list(np.stack([lo, hi]) * sh), "ledgestone", (1.0,))])
        _mottle(tmp, seed)
        m.extend(tmp)
        y = yb


def _mottle(m, seed=0, amp=0.22):
    """Per-vertex colour noise (no extra triangles): stone courses read as individual stones."""
    for i, (P, Cc) in enumerate(zip(m._P, m._C)):
        h = np.sin(P[..., 0] * 12.9898 + P[..., 1] * 78.233 + P[..., 2] * 37.719 + seed) * 43758.5453
        f = 1.0 + amp * (2.0 * (h - np.floor(h)) - 1.0)
        m._C[i] = np.clip(np.asarray(Cc) * f[..., None], 0, 1)


def _stone_gable(m, xe, ye, yr, z0, z1, out, seed=0):
    """Gable triangle (in the gable frame: plane X' = xe, base z0..z1 at ye, apex at yr) in stone courses."""
    rng = np.random.default_rng(seed + 313)
    zm = (z0 + z1) / 2
    y = ye
    while y < yr - 0.05:
        yb = min(yr, y + 0.4 + 0.15 * rng.random())
        if yr - yb < 0.15:
            yb = yr
        f0, f1 = (y - ye) / (yr - ye), (yb - ye) / (yr - ye)
        a0, a1 = z0 + (zm - z0) * f0, z1 - (z1 - zm) * f0
        b0, b1 = z0 + (zm - z0) * f1, z1 - (z1 - zm) * f1
        tone = hexrgb(STONE_TONES[int(rng.random() * len(STONE_TONES))]) * (0.9 + 0.12 * rng.random())
        tmp = Mesh()
        tmp.mat = material_id("ledgestone") if TEXTURES else 0
        if yb >= yr - 1e-6:
            _tri(tmp, (xe, y, a0), (xe, y, a1), (xe, yb, zm), tone, out)
        else:
            am, bm = (a0 + a1) / 2 + (rng.random() - 0.5) * 0.6, (b0 + b1) / 2
            _quad(tmp, (xe, y, a0), (xe, y, am), (xe, yb, bm), (xe, yb, b0), tone, out)
            _quad(tmp, (xe, y, am), (xe, y, a1), (xe, yb, b1), (xe, yb, bm), tone * (0.9 + 0.2 * rng.random()), out)
        _mottle(tmp, seed)
        m.extend(tmp)
        y = yb


def _louver(m, c, n, col):
    """Tall louvered gable vent (0.34 x 0.7 m), 4 cm proud, with three dark slats."""
    c = np.asarray(c, np.float64)
    n = np.asarray(n, np.float64)
    u = np.array([-n[2], 0.0, n[0]])
    w, h = 0.17, 0.35
    P = lambda a, b, d=0.0: c + u * a + np.array([0, b, 0]) + n * d
    _quad(m, P(-w, -h), P(w, -h), P(w, h), P(-w, h), col, n)
    for k in range(3):
        yy = -h + 0.14 + k * 0.2
        _quad(m, P(-w + 0.05, yy, 0.01), P(w - 0.05, yy, 0.01), P(w - 0.05, yy + 0.09, 0.01), P(-w + 0.05, yy + 0.09, 0.01), col * 0.45, n)


def _carriage(m, W, s, gw, leaves, trim, glass):
    """Carriage-house garage door details, 4 cm proud of the door: leaf stiles, a mid rail, a diagonal
    brace per leaf (mirrored pairs, the classic X), top-lite muntins and black strap hinges + handles."""
    o = (W.n[0], 0.0, W.n[1])
    d = 0.04
    a = s - gw / 2
    lw = gw / leaves
    def strip(s0, s1, y0, y1, col, dd=d):
        _quad(m, W.P(s0, dd, y0), W.P(s1, dd, y0), W.P(s1, dd, y1), W.P(s0, dd, y1), col, o)
    strip(a, a + gw, 0.0, 0.09, trim)                     # bottom rail
    strip(a, a + gw, 1.62, 1.72, trim)                    # lock rail under the lites
    for k in range(leaves + 1):
        x = a + k * lw
        strip(x - (0.05 if k else 0), x + (0.05 if k < leaves else 0), 0.0, 1.72, trim)
        if 0 < k < leaves:
            strip(x - 0.025, x + 0.025, 1.78, 2.08, trim, d * 0.5)   # lite muntins between leaves
    for k in range(leaves):
        x0, x1 = a + k * lw + 0.06, a + (k + 1) * lw - 0.06
        if (k % 2 == 0) == (k < leaves / 2):
            p0, p1 = (x0, 0.09), (x1, 1.62)
        else:
            p0, p1 = (x1, 0.09), (x0, 1.62)
        bw = 0.045
        _quad(m, W.P(p0[0] - bw, d, p0[1]), W.P(p0[0] + bw, d, p0[1]), W.P(p1[0] + bw, d, p1[1]), W.P(p1[0] - bw, d, p1[1]), trim, o)
    blk = hexrgb("#1A1B1D")
    for k in (0, leaves):
        x = a + k * lw
        sg = 1 if k == 0 else -1
        for y in (0.35, 1.35):
            strip(min(x, x + sg * 0.42), max(x, x + sg * 0.42), y, y + 0.05, blk, d + 0.01)
    mid = a + gw / 2
    for x in (a + lw, a + gw - lw):
        strip(x - 0.06, x - 0.03, 0.85, 1.1, blk, d + 0.01)
        strip(x + 0.03, x + 0.06, 0.85, 1.1, blk, d + 0.01)


def _awning(m, W, s0, s1, y, depth, col, trim, seams=True):
    """Standing-seam metal awning on wall W between s0..s1: sloped sheet with seam stripes, a fascia
    and two angled brackets (two-sided)."""
    s0, s1 = min(s0, s1), max(s0, s1)
    o = (W.n[0], 0.0, W.n[1])
    drop = depth * 0.35
    n = max(1, int((s1 - s0) / 0.45)) if seams else 1
    for k in range(n):
        a = s0 + (s1 - s0) * k / n
        b = s0 + (s1 - s0) * (k + 1) / n
        cc = col * (1.08 if k % 2 == 0 else 0.92)
        _quad(m, W.P(a, 0.0, y), W.P(b, 0.0, y), W.P(b, depth, y - drop), W.P(a, depth, y - drop), cc, (W.n[0] * 0.35, 1.0, W.n[1] * 0.35))
    _quad(m, W.P(s0, depth, y - drop - 0.07), W.P(s1, depth, y - drop - 0.07), W.P(s1, depth, y - drop), W.P(s0, depth, y - drop), col * 0.8, o)
    _quad(m, W.P(s0, 0.0, y - drop - 0.07), W.P(s1, 0.0, y - drop - 0.07), W.P(s1, depth, y - drop - 0.07), W.P(s0, depth, y - drop - 0.07),
          col * 0.6, (0, -1, 0))
    for s in (s0 + 0.25, s1 - 0.25):
        m.tri(W.P(s, 0.01, y - drop - 0.07), W.P(s, depth - 0.08, y - drop - 0.07), W.P(s, 0.01, y - drop - 0.6), trim * 0.92,
              out=(W.u[0], 0, W.u[1]), two_sided=True)


def _far(blocks, C, ov, ridge_of):
    """Far stand-in: per block 4 walls + a 4-tri roof (pyramid for hip, gable prism otherwise)."""
    from models.house import _far_box
    m = Mesh()
    for b in blocks:
        wall = C.get(b["wall"]) if C.get(b["wall"]) is not None else C["siding"]
        if b["lower"] and C.get(b["lower"]) is not None:
            wall = wall * 0.5 + C[b["lower"]] * 0.5
        fb = _far_box(b["x0"], b["x1"], b["z0"], b["z1"], b["eave"], ridge_of(b), b["t"], ov, wall, C["roof"], C["window"])
        m.extend(fb)
    return m


# ------------------------------------------------------------------ yard
def yard_layout(spec, res):
    """Landscaping around a hero house in its local frame. spec['yard'] keys (all optional):
        beds: auto | false | [[[x, z], ...], ...]   mulch beds (auto: along the front walls, 1.6 m deep,
                                                    skipping garage doors), with a brick edging ring
        shrubs: auto | false (foundation shrubs spaced along the beds, every third one flowering)
        tree: [x, z, height, kind]                  front-yard ornamental tree (kind None = style default)
        back_trees: [[x, z, height, kind], ...]
        ac: [x, z, yaw]   bins: [x, z, yaw]   patio: [x0, x1, z0, z1]
        fence: [x0, x1, z0, z1] (backyard fence along the three sides away from the house; gaps by the house)
        pool: [x0, x1, z0, z1]  lanai: bool (screened cage over the pool deck)
        deck: [[x, z], ...]  free-form pool deck / patio ring (painted pool_deck, the pool cut out)
        pool_fence: {ring: [[x, z], ...], closed, kind: models/yard_props FENCE_KINDS, gates: [[x, z, w]],
                     open: [[x, z, w]]}  fence bays along a ring (ring_fence_props)
        features: [{kind: models/yard_props kind, at: [x, z], yaw, ...options}]  slide, loungers, shed ...
    -> dict(paint, props, trees, lanai=(cx, cz, w, d) | None)"""
    y = spec.get("yard") or {}
    paint = {"mulch": [], "apron": [], "pool": [], "pool_deck": [], "sidewalk": []}
    props, trees = [], []
    fp = res["footprint"]
    if y.get("beds", "auto") == "auto":
        beds = []
        for pb, _ in res["blocks"]:
            x0, z0, x1, z1 = pb.bounds
            beds.append(sbox(x0 - 0.3, z0 - 1.7, x1 + 0.3, z0))
        bed = unary_union(beds).difference(fp)
        if res["garage_pt"] is not None:
            gx, gz = res["garage_pt"]
            bed = bed.difference(sbox(gx - 3.4, gz - 6, gx + 3.4, gz + 0.5))
        if res["stoop_pt"] is not None and not spec.get("porch"):
            sx, sz = res["stoop_pt"]
            bed = bed.difference(sbox(sx - 1.2, sz - 3, sx + 1.2, sz + 3))
        elif spec.get("porch"):
            p = spec["porch"]
            gap = p.get("gap") or [(p["x0"] + p["x1"]) / 2 - 0.8, (p["x0"] + p["x1"]) / 2 + 0.8]
            b = spec["blocks"][int(p.get("block", 0))]
            z0 = b["rect"][2]
            dep = float(p.get("depth", 2.2))
            porch_box = sbox(min(p["x0"], p["x1"]) - 0.3, z0 - dep - 0.1, max(p["x0"], p["x1"]) + 0.3, z0)
            bed = unary_union([bed.difference(porch_box), porch_box.buffer(1.4, join_style="mitre").difference(porch_box)
                               .intersection(sbox(-1e3, -1e3, 1e3, z0))])
            bed = bed.difference(sbox(min(gap) - 0.2, z0 - dep - 6, max(gap) + 0.2, z0 - dep + 0.1))
            bed = bed.difference(fp)
        beds_geom = [g for g in getattr(bed, "geoms", [bed]) if g.geom_type == "Polygon" and g.area > 0.8]
    elif y.get("beds"):
        beds_geom = [Polygon(r) for r in y["beds"]]
    else:
        beds_geom = []
    for r in y.get("small_beds") or []:
        beds_geom.append(sbox(r[0], r[2], r[1], r[3]))
    for g in beds_geom:
        paint["mulch"].append(g)
        paint["apron"].append(g.buffer(0.16, join_style="mitre").difference(g).difference(fp))
    if y.get("shrubs", "auto") == "auto":
        k = 0
        for g in beds_geom:
            ring = g.exterior
            # shrubs along the bed's mid line: sample inside points every ~1.6 m
            L = ring.length
            for s_ in np.arange(0.8, L, 1.7):
                pt = ring.interpolate(s_)
                inner = g.buffer(-0.55)
                if inner.is_empty:
                    continue
                from shapely.ops import nearest_points
                q = nearest_points(inner, pt)[0]
                if fp.distance(q) < 0.35:
                    continue
                if any(math.hypot(q.x - a, q.y - b_) < 1.2 for _, a, b_, _, _ in props):
                    continue
                props.append(("hero_shrub" if k % 3 else "hero_flower", q.x, q.y, (k * 47.0) % 360, {"s": 0.9 + 0.25 * ((k * 7) % 3) / 2}))
                k += 1
    if y.get("tree"):
        t = y["tree"]
        trees.append((float(t[0]), float(t[1]), float(t[2]) if len(t) > 2 else 6.0, t[3] if len(t) > 3 else None))
    for t in y.get("back_trees") or []:
        trees.append((float(t[0]), float(t[1]), float(t[2]) if len(t) > 2 else 9.0, t[3] if len(t) > 3 else None))
    if y.get("ac"):
        a = y["ac"]
        props.append(("ac_unit", float(a[0]), float(a[1]), float(a[2]) if len(a) > 2 else 0.0, {}))
    if y.get("bins"):
        a = y["bins"]
        props.append(("trash_bin", float(a[0]), float(a[1]), float(a[2]) if len(a) > 2 else 0.0, {}))
    if y.get("patio"):
        x0, x1, z0, z1 = y["patio"]
        paint["pool_deck"].append(sbox(x0, z0, x1, z1).difference(fp))
    lanai = None
    if y.get("pool"):
        x0, x1, z0, z1 = y["pool"]
        pool = sbox(x0, z0, x1, z1)
        deck = pool.buffer(1.6, join_style="mitre")
        paint["pool"].append(pool)
        paint["pool_deck"].append(deck.difference(fp))
        if isinstance(y.get("lanai"), (list, tuple)):
            lx0, lx1, lz0, lz1 = (float(v) for v in y["lanai"])
            lanai = ((lx0 + lx1) / 2, (lz0 + lz1) / 2, lx1 - lx0, lz1 - lz0)
            paint["pool_deck"].append(sbox(lx0, lz0, lx1, lz1).difference(fp))
        elif y.get("lanai"):
            dx0, dz0, dx1, dz1 = deck.bounds
            hz0 = min(dz0, fp.bounds[3])
            lanai = ((dx0 + dx1) / 2, (hz0 + dz1) / 2, dx1 - dx0, dz1 - hz0)
    if y.get("fence"):
        x0, x1, z0, z1 = y["fence"]
        segs = [((x0, z0), (x0, z1)), ((x0, z1), (x1, z1)), ((x1, z1), (x1, z0))]
        for (ax, az), (bx, bz) in segs:
            L = math.hypot(bx - ax, bz - az)
            n = max(1, int(round(L / 2.4)))
            for i in range(n):
                t0 = (i + 0.5) / n
                px, pz = ax + (bx - ax) * t0, az + (bz - az) * t0
                yaw = math.degrees(math.atan2(bz - az, bx - ax))   # local x along the run
                props.append(("fence", px, pz, (-yaw) % 360, {"len": L / n, "variant": y.get("fence_kind", "vinyl")}))
    if y.get("deck"):                      # free-form pool deck / patio ring (pavers or concrete)
        dg = Polygon(y["deck"]).buffer(0)
        paint["pool_deck"].append(dg.difference(fp))
        if y.get("pool"):
            paint["pool_deck"][-1] = paint["pool_deck"][-1].difference(sbox(*_xzbox(y["pool"])))
    if y.get("pool_fence"):
        props += ring_fence_props(y["pool_fence"])
    for f in y.get("features") or []:      # [{kind: models/yard_props kind, at: [x, z], yaw: local deg, ...}]
        fx, fz = (float(v) for v in f["at"])
        opt = {k: v for k, v in f.items() if k not in ("kind", "at", "yaw")}
        props.append((f["kind"], fx, fz, float(f.get("yaw", 0.0)) % 360, opt))
    return dict(paint={k: v for k, v in paint.items() if v}, props=props, trees=trees, lanai=lanai)


def _xzbox(r):
    x0, x1, z0, z1 = (float(v) for v in r)
    return x0, z0, x1, z1


def ring_fence_props(spec):
    """Fence bays along a ring or polyline in the local frame (props for models/yard_props).
    spec: {ring: [[x, z], ...], closed: true, kind: FENCE_KINDS key, gates: [[x, z, width], ...],
           open: [[x, z, width], ...]} (or a bare point list). A gate is centred on the run nearest
    its point; `open` leaves a gap (where the fence meets a wall). -> [(kind, x, z, yaw, opts)]"""
    if not isinstance(spec, dict):
        spec = {"ring": spec}
    pts = [tuple(float(v) for v in p) for p in spec["ring"]]
    closed = spec.get("closed", True)
    kind = spec.get("kind", "wood")
    segs = list(zip(pts, pts[1:] + ([pts[0]] if closed else [])))
    cuts = []                                       # (segment index, s0, s1, is_gate)
    for lst, gate in ((spec.get("gates") or [], True), (spec.get("open") or [], False)):
        for g in lst:
            gx, gz, gw = (float(v) for v in g)
            best = None
            for i, ((ax, az), (bx, bz)) in enumerate(segs):
                L = math.hypot(bx - ax, bz - az) or 1e-9
                t = max(0.0, min(1.0, ((gx - ax) * (bx - ax) + (gz - az) * (bz - az)) / L ** 2))
                d = math.hypot(ax + (bx - ax) * t - gx, az + (bz - az) * t - gz)
                if best is None or d < best[0]:
                    best = (d, i, t * L, L)
            _, i, s, L = best
            cuts.append((i, max(0.0, s - gw / 2), min(L, s + gw / 2), gate))
    out = []
    for i, ((ax, az), (bx, bz)) in enumerate(segs):
        L = math.hypot(bx - ax, bz - az)
        if L < 0.05:
            continue
        ux, uz = (bx - ax) / L, (bz - az) / L
        yaw = math.degrees(math.atan2(uz, ux)) % 360        # local +x along the run (Mesh.transformed)
        mine = sorted(c for c in cuts if c[0] == i)
        spans, s = [], 0.0
        for _, s0, s1, gate in [(c[0], c[1], c[2], c[3]) for c in mine]:
            if s0 > s:
                spans.append((s, s0, None))
            if gate:
                spans.append((s0, s1, "gate"))
            s = max(s, s1)
        if s < L:
            spans.append((s, L, None))
        for s0, s1, what in spans:
            sl = s1 - s0
            if sl < 0.1:
                continue
            if what == "gate":
                m_ = (s0 + s1) / 2
                out.append(("yard_gate", ax + ux * m_, az + uz * m_, yaw, {"len": sl, "kind": kind}))
                continue
            n = max(1, int(round(sl / 2.4)))
            for k in range(n):
                m_ = s0 + sl * (k + 0.5) / n
                out.append(("yard_fence", ax + ux * m_, az + uz * m_, yaw, {"len": sl / n, "kind": kind}))
    return out


# ------------------------------------------------------------------ yard props (PNCK vertex lists like suburb_props)
def _finish(m, x, y, z, yaw):
    P, C = m.transformed(yaw_deg=yaw, tx=x, ty=y, tz=z).bake()
    return [(c, *p) for c, p in zip(C.ravel().tolist(), P.reshape(-1, 3).tolist())]


def shrub(x, y, z, yaw=0.0, s=1.0, flowers=False, seed=0):
    """Rounded foundation shrub (12 tris): an 6-sided lower ring and a domed top, darker underneath;
    flowering ones get red-pink blossom tops."""
    m = Mesh()
    rng = np.random.default_rng(abs(int(seed)) % 2 ** 31)
    g = hexrgb("#3F6B2E") * (0.9 + 0.2 * rng.random())
    top = hexrgb("#C8344A") * (0.9 + 0.15 * rng.random()) if flowers else g * 1.18
    r, h = 0.55 * s, 0.85 * s
    n = 6
    lo = [(r * 0.8 * math.cos(2 * math.pi * k / n), 0.0, r * 0.8 * math.sin(2 * math.pi * k / n)) for k in range(n)]
    mid = [(r * 1.08 * math.cos(2 * math.pi * (k + 0.5) / n), h * 0.5, r * 1.08 * math.sin(2 * math.pi * (k + 0.5) / n)) for k in range(n)]
    apex = (0.0, h * 0.88, 0.0)
    for k in range(n):
        a, b = lo[k], lo[(k + 1) % n]
        c = mid[k]
        m.tri(a, b, c, g * 0.75, out=(c[0], 0.2, c[2]))
        m.tri(mid[k], mid[(k + 1) % n], apex, top if k % 2 == 0 or not flowers else g * 1.1, out=((mid[k][0] + mid[(k + 1) % n][0]), 0.8, (mid[k][2] + mid[(k + 1) % n][2])))
    return _finish(m, x, y, z, yaw)


def ac_unit(x, y, z, yaw=0.0):
    """Condenser on a pad: beige box with a dark fan grille on top (14 tris)."""
    m = Mesh()
    pad = hexrgb("#B9B4A8")
    body = hexrgb("#D9D5C8")
    _box(m, -0.55, 0.55, 0.0, 0.08, -0.5, 0.5, pad, faces="nesw")
    _box(m, -0.42, 0.42, 0.08, 0.86, -0.38, 0.38, body, faces="nesw", top=False)
    grill = hexrgb("#3A3D40")
    from models.prims import ngon
    ring = ngon(0, 0, 0.32, 6)
    for k in range(1, 5):
        m.tri((ring[0][0], 0.87, ring[0][1]), (ring[k][0], 0.87, ring[k][1]), (ring[k + 1][0], 0.87, ring[k + 1][1]), grill, out=(0, 1, 0))
    _quad(m, (-0.42, 0.86, -0.38), (0.42, 0.86, -0.38), (0.42, 0.86, 0.38), (-0.42, 0.86, 0.38), body * 1.05, (0, 1, 0))
    return _finish(m, x, y, z, yaw)


SEG = {"0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd", "6": "afgedc", "7": "abc",
       "8": "abcdefg", "9": "abcdfg"}


def _digits(m, text, x0, y0, z, h, col, facing):
    """Seven-segment digits in the plane z (facing -z if facing < 0), left edge x0, bottom y0."""
    w = h * 0.55
    t = h * 0.13
    gap = h * 0.25
    x = x0
    for ch in text:
        segs = SEG.get(ch)
        if segs is None:
            x += w + gap
            continue
        r = {"a": (x, y0 + h - t, x + w, y0 + h), "g": (x, y0 + h / 2 - t / 2, x + w, y0 + h / 2 + t / 2), "d": (x, y0, x + w, y0 + t),
             "f": (x, y0 + h / 2, x + t, y0 + h), "b": (x + w - t, y0 + h / 2, x + w, y0 + h),
             "e": (x, y0, x + t, y0 + h / 2), "c": (x + w - t, y0, x + w, y0 + h / 2)}
        for sg in segs:
            a0, b0, a1, b1 = r[sg]
            m.quad((a0, b0, z), (a1, b0, z), (a1, b1, z), (a0, b1, z), col, out=(0, 0, facing))
        x += w + gap
    return x - gap - x0


def numbered_mailbox(x, y, z, yaw=0.0, number="", post="#F0EDE1"):
    """Curbside mailbox (black box on a white post with a cross arm) and a white number plate on both
    sides showing `number` in seven-segment digits (front = local -z faces the street)."""
    m = Mesh()
    pc = hexrgb(post)
    box_c = hexrgb("#1F2224")
    _box(m, -0.06, 0.06, 0.0, 1.22, -0.06, 0.06, pc, top=True)
    _box(m, -0.06, 0.06, 1.0, 1.1, -0.42, 0.06, pc, faces="nesw")       # arm towards the street
    prof = [(-0.13, 1.1), (0.13, 1.1), (0.13, 1.26), (0.0, 1.36), (-0.13, 1.26)]
    zf, zb = -0.62, -0.08
    for i in range(len(prof)):
        j = (i + 1) % len(prof)
        (ax, ay), (bx, by) = prof[i], prof[j]
        _quad(m, (ax, ay, zf), (bx, by, zf), (bx, by, zb), (ax, ay, zb), box_c, (by - ay, ax - bx, 0))
    for i in range(1, len(prof) - 1):
        m.tri((prof[0][0], prof[0][1], zf), (prof[i][0], prof[i][1], zf), (prof[i + 1][0], prof[i + 1][1], zf), box_c * 1.1, out=(0, 0, -1))
        m.tri((prof[0][0], prof[0][1], zb), (prof[i][0], prof[i][1], zb), (prof[i + 1][0], prof[i + 1][1], zb), box_c, out=(0, 0, 1))
    # red flag
    m.quad((0.135, 1.15, -0.2), (0.135, 1.15, -0.15), (0.135, 1.42, -0.15), (0.135, 1.42, -0.2), hexrgb("#C82930"), out=(1, 0, 0), two_sided=True)
    num = str(number or "")
    if num:
        hgt = 0.075
        wtxt = len(num) * hgt * 0.8 - hgt * 0.25
        pw = wtxt + 0.06
        for sx, facing in ((0.064, 1), (-0.064, -1)):
            # plate on the side of the post below the box, both sides (x = +-0.064)
            zc = 0.0
            m.quad((sx, 0.80, zc - pw / 2), (sx, 0.80, zc + pw / 2), (sx, 0.94, zc + pw / 2), (sx, 0.94, zc - pw / 2), hexrgb("#F6F4EE"),
                   out=(facing, 0, 0))
            dm = Mesh()
            _digits(dm, num, -wtxt / 2, 0.83, 0.0, hgt, hexrgb("#15181A"), -1)
            # rotate the digit plane (z = 0, facing -z) to face +-x at x = sx +- 0.008
            yaw_d = 90.0 if facing > 0 else -90.0
            for P_, C_, T_ in zip(*dm.arrays()):
                pass
            dm2 = dm.transformed(yaw_deg=-yaw_d, tx=sx + facing * 0.008)
            m.extend(dm2)
    return _finish(m, x, y, z, yaw)


def fence_segment(x, y, z, yaw=0.0, length=2.4, variant="vinyl"):
    """Privacy fence panel of the given length along local x (white vinyl or wood): 2 boards faces,
    rails, a post with cap (~14 tris)."""
    m = Mesh()
    col = hexrgb("#F0EDE1") if variant == "vinyl" else hexrgb("#A77950")
    h = 1.8
    L = length / 2
    for zz, o in ((-0.03, -1), (0.03, 1)):
        m.quad((-L, 0.05, zz), (L, 0.05, zz), (L, h, zz), (-L, h, zz), col * (1.0 if o < 0 else 0.94), out=(0, 0, o))
    _quad(m, (-L, h, -0.03), (L, h, -0.03), (L, h, 0.03), (-L, h, 0.03), col, (0, 1, 0))
    _box(m, L - 0.06, L + 0.06, 0.0, h + 0.08, -0.06, 0.06, col * 0.96, top=True)
    return _finish(m, x, y, z, yaw)
