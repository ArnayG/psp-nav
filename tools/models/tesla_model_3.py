"""Hero model: a Tesla Model 3 (2017-2023, Long Range AWD on 18" aero wheels) in Pearl White.

A sleek fastback sedan: a low grille-less nose with swept headlamps on the corners and a black lower
intake, a dark glass roof running from the windscreen header to the rear glass, a short rear deck
with a small lip, chrome-delete (black) window trim, flush handles and 18" aero wheel covers.
No badges or logos: shapes and colours only.

Built with models/car_common.py (a loft of cross-sections; see its docstring for the conventions).
Local frame: metres, +y up, ground at y = 0, the car centred on its footprint, FRONT along local -z,
+x the car's right side. yaw_deg = compass bearing of the nose.

    build_near(x, y, z, yaw_deg, plates=None, wheels=True)  -> <= 900 tris, emit as lod 1
    build_far(x, y, z, yaw_deg, wheels=True)                -> <= 60 tris, emit as lod 2
    build_wheel(m, side, zc) / build_far_wheel(m, side, zc) -> one wheel into Mesh m (PNMD parts)

Plates: `plates={"rear": TEXT, "front": TEXT}`; the rear plate defaults to generic text and there is no
front plate unless one is given (many US states issue rear plates only). Real plate text is private and
only ever passed in from private config.
"""
import math

import numpy as np

from models import car_common as cc
from models.car_common import Car, TRIM, GLASS, GLASS_SKY, emit_quad
from models.mercedes_190d import plate_text
from models.prims import box
from zone_common import Mesh, hexrgb

# ---------------------------------------------------------------- real dimensions
REAL = {"length": 4.694, "width": 1.849, "height": 1.443, "wheelbase": 2.875,
        "track_front": 1.580, "track_rear": 1.580, "tyre": "235/45 R18", "mirrors_width": 2.088}
HL = REAL["length"] / 2
ZF = -HL + 0.841                      # 841 mm front overhang
ZR = ZF + REAL["wheelbase"]           # 978 mm rear overhang
R_TYRE = (18 * 0.0254 + 2 * 0.45 * 0.235) / 2      # 0.334 m
TYRE_W = 0.235
TRACK = REAL["track_front"] / 2
ROOF_Y = REAL["height"]
HW = REAL["width"] / 2
RIM_R = 18 * 0.0254 / 2 + 0.012

# ---------------------------------------------------------------- colours
PAINT = hexrgb("E6E8E5")              # Pearl White Multi-Coat (kept below 1.0 so the sun side doesn't clip flat)
LOWER = hexrgb("232528")              # black lower intake / diffuser
LAMP = hexrgb("EAF2FF") * 1.25
LAMP_DRL = hexrgb("FFFFFF") * 1.4
TAIL = hexrgb("C8141E")
TAIL_DARK = hexrgb("5A0B10")
AERO = hexrgb("4A4E53")               # aero cover, dark grey
AERO_LIGHT = hexrgb("A9AEB3")
REAR_TEXT = "EV 303"
DRIVEWAY = cc.DRIVEWAY
SEAT = (-0.37, 0.55, -0.05)
MIRROR_BOX = (-0.82, -0.58, 0.94, 1.08)  # (z0, z1, y0, y1) of the door mirrors (tests leave them out of the width)           # driver hip point, local frame (left-hand drive)

S = HL                                 # nose / tail planes at -S / +S
# (z, x, y) tables for the 7 profile points; see car_common
UP_Z = (-S, -2.24, -2.05, -1.506, -0.90, 0.05, 0.45, 1.00, 1.55, 1.95, 2.25, S)
PROFILE = [
    # 0 rocker
    [(-S, 0.66, 0.30), (-2.24, 0.80, 0.22), (-2.05, 0.86, 0.19), (-0.90, 0.875, 0.18), (1.00, 0.875, 0.18),
     (1.95, 0.865, 0.22), (2.25, 0.80, 0.30), (S, 0.72, 0.36)],
    # 1 flank
    [(-S, 0.72, 0.47), (-2.24, 0.865, 0.49), (-2.05, 0.912, 0.51), (-1.506, 0.924, 0.54), (0.05, 0.912, 0.52),
     (1.55, 0.9245, 0.58), (1.95, 0.915, 0.60), (2.25, 0.86, 0.60), (S, 0.76, 0.58)],
    # 2 belt / shoulder
    list(zip(UP_Z, (0.62, 0.80, 0.87, 0.885, 0.88, 0.87, 0.875, 0.88, 0.885, 0.87, 0.80, 0.70),
             (0.62, 0.71, 0.765, 0.805, 0.855, 0.90, 0.915, 0.94, 0.965, 0.99, 1.00, 0.97))),
    # 3 glass base
    list(zip(UP_Z, (0.52, 0.70, 0.78, 0.80, 0.80, 0.80, 0.805, 0.815, 0.82, 0.80, 0.72, 0.62),
             (0.645, 0.73, 0.787, 0.832, 0.888, 0.935, 0.945, 0.958, 0.978, 1.003, 1.015, 0.985))),
    # 4 roof edge (over the hood / deck: part-way across the panel)
    list(zip(UP_Z, (0.36, 0.48, 0.52, 0.53, 0.66, 0.645, 0.645, 0.63, 0.60, 0.60, 0.52, 0.42),
             (0.66, 0.742, 0.80, 0.852, 0.912, 1.372, 1.388, 1.335, 1.205, 1.028, 1.03, 0.995))),
    # 5 roof
    list(zip(UP_Z, (0.19, 0.25, 0.27, 0.27, 0.33, 0.36, 0.36, 0.35, 0.33, 0.32, 0.27, 0.22),
             (0.668, 0.75, 0.806, 0.858, 0.928, 1.424, 1.435, 1.388, 1.25, 1.043, 1.042, 1.003))),
    # 6 crown
    list(zip(UP_Z, (0.0,) * 12,
             (0.67, 0.752, 0.808, 0.861, 0.934, 1.436, 1.443, 1.40, 1.262, 1.048, 1.046, 1.005))),
]
WS = (-0.90, 0.05)          # windscreen base / header
REAR_GLASS = (1.00, 1.95)   # glass roof ends, rear glass to the deck


def colour(seg, z0, z1):
    zm = (z0 + z1) / 2
    if seg >= 4:
        if WS[0] <= zm <= WS[1]:
            return GLASS * 0.3 + GLASS_SKY * 0.8         # windscreen catches the sky
        if WS[1] <= zm <= REAR_GLASS[1]:
            return GLASS                                  # dark glass roof + rear glass
        return PAINT
    if seg == 3:
        if WS[0] <= zm <= REAR_GLASS[1]:
            return GLASS            # the side glass runs back to a point at the deck
        return PAINT
    return PAINT


CAR = Car({"name": "Tesla Model 3", "paint": PAINT, "profile": PROFILE, "colour": colour,
           "axles": {"front": (ZF, TRACK, R_TYRE, TYRE_W), "rear": (ZR, REAL["track_rear"] / 2, R_TYRE, TYRE_W)},
           "arch_r": (0.395, 0.395)})


# ---------------------------------------------------------------- details
def _details(m, rear_text, front_text):
    c = CAR
    # window trim (chrome delete): black line along the glass base and the A-pillar painted in
    c.decal(m, WS[0] + 0.05, 1.55, 2.92, 3.0, TRIM, off=0.003)
    c.decal_q(m, [(WS[0], 3.80), (WS[0], 4.0), (WS[1], 4.0), (WS[1], 3.86)], PAINT * 0.97)   # A-pillar (body colour)
    c.decal(m, 0.18, 0.30, 3.0, 4.0, TRIM, off=0.004)                 # B-pillar (black)
    c.decal(m, 1.40, 1.45, 3.0, 4.0, TRIM, off=0.004)                 # quarter-glass divider
    c.decal(m, 1.00, 1.07, 4.0, 6.0, TRIM * 1.6, off=0.004)           # glass roof / rear glass crossbar
    # door shut lines and flush handles
    for zl in (-0.88, 0.27, 1.17):
        c.decal(m, zl - 0.006, zl + 0.006, 1.0, 1.97, TRIM * 2.2, off=0.002)
    for zh in (-0.05, 1.02):
        c.decal(m, zh, zh + 0.16, 1.80, 1.86, TRIM * 2.0, off=0.003)
    # headlamps: swept along the front corners, a thin bright DRL along the top edge
    c.decal(m, -2.33, -1.97, 1.55, 2.55, TRIM, off=0.003)
    c.decal(m, -2.31, -2.00, 1.65, 2.45, LAMP, off=0.006)
    c.decal(m, -2.30, -2.02, 2.35, 2.48, LAMP_DRL, off=0.008)
    # front fascia: black lower intake, fog-lamp corners
    c.cap_decal(m, [(-0.50, 0.33), (0.50, 0.33), (0.46, 0.41), (-0.46, 0.41)], LOWER, rear=False)
    c.cap_decal(m, [(0.56, 0.36), (0.66, 0.36), (0.66, 0.42), (0.56, 0.42)], LOWER, rear=False, mirror=True)
    c.decal(m, -S + 0.01, -2.24, 0.15, 0.55, LOWER, off=0.003)        # intake wraps round the corners
    # rear: L-shaped lamps (quarter panel + boot lid), black diffuser, plate
    c.decal(m, 2.12, S, 1.75, 2.60, TAIL, off=0.004)
    c.cap_decal(m, [(0.40, 0.84), (0.66, 0.84), (0.66, 0.94), (0.40, 0.93)], TAIL, rear=True, mirror=True)
    c.cap_decal(m, [(0.62, 0.86), (0.66, 0.86), (0.66, 0.92), (0.62, 0.92)], TAIL_DARK, rear=True, off=0.006, mirror=True)
    c.cap_decal(m, [(-0.70, 0.37), (0.70, 0.37), (0.68, 0.45), (-0.68, 0.45)], LOWER, rear=True)
    c.decal(m, 2.25, S, 0.2, 0.6, LOWER, off=0.003)
    c.plate(m, 0.0, 0.62, S + 0.004, 1, rear_text)
    if front_text:
        c.plate(m, 0.0, 0.42, -S - 0.004, -1, front_text)
    # mirrors: body-colour caps on black stalks at the A-pillar base
    for side in (-1, 1):
        box(m, side * 0.90, -0.70, 0.20, 0.20, 0.96, 1.06, PAINT, top_col=PAINT * 1.02)


def build_wheel(m, side, zc):
    """One 18" wheel with an aero cover, centred at (side * track, R, zc) in the local frame."""
    xo, r = CAR.tyre(m, side, zc, n=12, rim_r=RIM_R)
    x = xo + side * 0.004
    CAR.disc(m, x, side, r, zc, RIM_R, 10, AERO, phase=math.pi / 10)
    x2 = x + side * 0.003
    for k in range(5):                       # five lighter spokes curving out to the rim
        t = k * math.tau / 5
        CAR.wheel_quad(m, x2, side, r, zc, [(0.06, t - 0.25), (0.06, t + 0.25), (RIM_R * 0.92, t + 0.42),
                                             (RIM_R * 0.92, t + 0.10)], AERO_LIGHT)
    CAR.disc(m, x2 + side * 0.002, side, r, zc, 0.05, 6, AERO * 0.6)


def build_far_wheel(m, side, zc):
    CAR.far_wheel(m, side, zc)


def _far_glass(k, za, zb):
    zm = (za + zb) / 2
    if k >= 1 and WS[0] <= zm <= REAR_GLASS[1]:
        return GLASS * 0.5 + GLASS_SKY * 0.4 if zm < WS[1] else GLASS
    return None


FAR_Z = (-S, WS[0], WS[1], REAR_GLASS[1], S)


def build_near(x, y, z, yaw_deg=0.0, *, shadow=True, ground_rgb=DRIVEWAY, plates=None, wheels=True):
    """Full-detail mesh (emit as lod 1). plates = {"rear": TEXT, "front": TEXT} (front optional)."""
    plates = plates or {}
    rear_text = plate_text(plates.get("rear", REAR_TEXT))
    front_text = plate_text(plates["front"]) if plates.get("front") else ""
    m = Mesh()
    if shadow:
        CAR.shadow(m, np.asarray(ground_rgb, float))
    if wheels:
        for side in (-1, 1):
            for zc in (ZF, ZR):
                build_wheel(m, side, zc)
    CAR.loft(m)
    CAR.caps(m)
    CAR.wells(m)
    CAR.underside(m)
    _details(m, rear_text, front_text)
    return cc.finish(m, x, y, z, yaw_deg)


def build_far(x, y, z, yaw_deg=0.0, *, shadow=True, ground_rgb=DRIVEWAY, wheels=True):
    """<= 60-triangle stand-in (emit as lod 2)."""
    m = Mesh()
    if shadow:
        CAR.shadow(m, np.asarray(ground_rgb, float), far=True)
    CAR.far_body(m, FAR_Z, pts=(0, 2, 5), glass=_far_glass)
    CAR.rect_z(m, -0.66, 0.66, 0.84, 0.94, S + 0.006, TAIL, 1)
    if wheels:
        for side in (-1, 1):
            for zc in (ZF, ZR):
                build_far_wheel(m, side, zc)
    return cc.finish(m, x, y, z, yaw_deg)


MODEL_INFO = {
    "name": "Tesla Model 3 (2017-2023), Pearl White",
    "length_m": REAL["length"], "width_m": REAL["width"], "height_m": REAL["height"],
    "wheelbase_m": ZR - ZF, "track_m": 2 * TRACK, "tyre_diameter_m": 2 * R_TYRE,
    "front": "local -z (yaw_deg = compass bearing of the nose)",
    "origin": "centre of the footprint, on the ground",
    "plates": {"rear": REAR_TEXT, "front": None},
    "lod": {"near": 1, "far": 2},
    "docs": __doc__,
}
MODEL_INFO["tris_near"] = len(build_near(0, 0, 0)) // 3
MODEL_INFO["tris_far"] = len(build_far(0, 0, 0)) // 3
