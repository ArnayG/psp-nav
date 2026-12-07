"""Hero model: a Tesla Model X (2016-2021, Long Range on 20" turbine wheels) in Pearl White.

A tall, rounded crossover: a smooth grille-less nose with slim LED headlamps, a one-piece panoramic
windscreen that sweeps from the hood far back into the roof (to above the front seats), falcon-wing
rear doors hinged on the roof spine (their seams are drawn on the roof and the flanks), a high
tail with a spoiler lip over the rear glass, a full-width tail-lamp bar and 20" turbine wheels.
No badges or logos: shapes and colours only.

Built with models/car_common.py (a loft of cross-sections; see its docstring for the conventions).
Local frame: metres, +y up, ground at y = 0, the car centred on its footprint, FRONT along local -z,
+x the car's right side. yaw_deg = compass bearing of the nose.

    build_near(x, y, z, yaw_deg, plates=None, wheels=True)  -> <= 900 tris, emit as lod 1
    build_far(x, y, z, yaw_deg, wheels=True)                -> <= 60 tris, emit as lod 2
    build_wheel(m, side, zc) / build_far_wheel(m, side, zc) -> one wheel into Mesh m (PNMD parts)

The falcon-wing doors are static in the mesh, but MODEL_INFO["falcon_wings"] gives each door's hinge
line (on the roof spine) and outline in the local frame, so a runtime could split and open them later.

Plates: `plates={"rear": TEXT, "front": TEXT}`; the rear plate defaults to generic text and there is no
front plate unless one is given (many US states issue rear plates only). Real plate text is private and
only ever passed in from private config.
"""
import math

import numpy as np

from models import car_common as cc
from models.car_common import Car, TRIM, GLASS, GLASS_SKY
from models.mercedes_190d import plate_text
from models.prims import box
from zone_common import Mesh, hexrgb

# ---------------------------------------------------------------- real dimensions
REAL = {"length": 5.036, "width": 1.999, "height": 1.684, "wheelbase": 2.965,
        "track_front": 1.662, "track_rear": 1.700, "tyre": "265/45 R20", "mirrors_width": 2.271}
HL = REAL["length"] / 2
ZF = -HL + 0.990                      # 990 mm front overhang
ZR = ZF + REAL["wheelbase"]           # 1081 mm rear overhang
R_TYRE = (20 * 0.0254 + 2 * 0.45 * 0.265) / 2      # 0.373 m
TYRE_W = 0.265
TRACK = REAL["track_front"] / 2
TRACK_R = REAL["track_rear"] / 2
ROOF_Y = REAL["height"]
HW = REAL["width"] / 2
RIM_R = 20 * 0.0254 / 2 + 0.012

# ---------------------------------------------------------------- colours
PAINT = hexrgb("E6E8E5")              # Pearl White Multi-Coat
LOWER = hexrgb("232528")              # black lower intake / diffuser / cladding
LAMP = hexrgb("EAF2FF") * 1.25
LAMP_DRL = hexrgb("FFFFFF") * 1.4
TAIL = hexrgb("C8141E")
TURBINE = hexrgb("C4C8CC")            # silver turbine wheel
BLADE = hexrgb("2A2D31")
SEAM = TRIM * 2.0
REAR_TEXT = "EV 505"
DRIVEWAY = cc.DRIVEWAY
SEAT = (-0.40, 0.80, -0.35)           # driver hip point, local frame (left-hand drive)
MIRROR_BOX = (-1.31, -1.05, 1.19, 1.37)  # (z0, z1, y0, y1) of the door mirrors (tests leave them out of the width)

S = HL                                 # nose / tail planes at -S / +S
WS = (-1.30, 0.20)          # windscreen base / header (the panoramic glass ends above the front seats)
FALCON = (0.22, 1.30)       # falcon-wing door front / rear edges
REAR_GLASS = (1.95, 2.42)   # rear roof glass + the steep hatch glass, down to the spoiler lip
UP_Z = (-S, -2.40, -2.18, ZF, WS[0], -0.40, WS[1], FALCON[1], REAR_GLASS[0], 2.25, REAR_GLASS[1], S)
PROFILE = [
    # 0 rocker (~0.2 m ground clearance under the sills)
    [(-S, 0.74, 0.40), (-2.40, 0.86, 0.33), (-2.18, 0.93, 0.30), (WS[0], 0.95, 0.29), (REAR_GLASS[0], 0.95, 0.29),
     (2.25, 0.94, 0.32), (REAR_GLASS[1], 0.88, 0.38), (S, 0.80, 0.45)],
    # 1 flank
    [(-S, 0.84, 0.66), (-2.40, 0.95, 0.70), (-2.18, 0.99, 0.73), (ZF, 0.9995, 0.77), (WS[1], 0.99, 0.76),
     (FALCON[1], 0.9995, 0.80), (2.25, 0.99, 0.82), (REAR_GLASS[1], 0.95, 0.82), (S, 0.87, 0.80)],
    # 2 belt / shoulder: high and level, a tall upright body side
    list(zip(UP_Z, (0.74, 0.90, 0.955, 0.97, 0.965, 0.96, 0.955, 0.96, 0.955, 0.93, 0.86, 0.78),
             (0.95, 1.02, 1.08, 1.13, 1.16, 1.18, 1.19, 1.21, 1.22, 1.23, 1.22, 1.18))),
    # 3 glass base
    list(zip(UP_Z, (0.62, 0.78, 0.86, 0.87, 0.865, 0.865, 0.86, 0.865, 0.86, 0.83, 0.76, 0.68),
             (0.98, 1.05, 1.11, 1.16, 1.19, 1.21, 1.22, 1.24, 1.25, 1.26, 1.245, 1.20))),
    # 4 roof edge (over the hood / tail: part-way across the panel)
    list(zip(UP_Z, (0.44, 0.56, 0.61, 0.64, 0.77, 0.75, 0.73, 0.72, 0.71, 0.68, 0.60, 0.50),
             (1.00, 1.07, 1.13, 1.18, 1.21, 1.46, 1.63, 1.625, 1.60, 1.52, 1.27, 1.21))),
    # 5 roof
    list(zip(UP_Z, (0.22, 0.28, 0.31, 0.32, 0.39, 0.40, 0.39, 0.385, 0.38, 0.36, 0.32, 0.26),
             (1.02, 1.09, 1.15, 1.20, 1.225, 1.49, 1.672, 1.665, 1.64, 1.565, 1.285, 1.22))),
    # 6 crown: a bulbous high hood; the roof stays high to the rear glass, then a short rounded drop
    list(zip(UP_Z, (0.0,) * 12,
             (1.03, 1.10, 1.16, 1.205, 1.23, 1.495, 1.684, 1.678, 1.655, 1.58, 1.295, 1.225))),
]


def colour(seg, z0, z1):
    zm = (z0 + z1) / 2
    if seg >= 4:
        if WS[0] <= zm <= WS[1]:
            return GLASS * 0.3 + GLASS_SKY * 0.8         # the panoramic windscreen catches the sky
        if REAR_GLASS[0] <= zm <= REAR_GLASS[1]:
            return GLASS
        return PAINT                                      # body-colour roof / falcon wings
    if seg == 3:
        if WS[0] <= zm <= 2.25:
            return GLASS                                  # black DLO (gloss-black pillars read as glass)
        return PAINT
    return PAINT


CAR = Car({"name": "Tesla Model X", "paint": PAINT, "profile": PROFILE, "colour": colour,
           "axles": {"front": (ZF, TRACK, R_TYRE, TYRE_W), "rear": (ZR, TRACK_R, R_TYRE, TYRE_W)},
           "arch_r": (0.455, 0.455)})


def _falcon_wings():
    """Hinge line (on the roof spine) and outline of each falcon-wing door, local frame."""
    doors = []
    for side in (-1, 1):
        hinge = [tuple(CAR.surf(z, 5.85, side).round(4)) for z in FALCON]
        outline = ([tuple(CAR.surf(FALCON[0], s, side).round(4)) for s in (5.85, 4.0, 3.0, 2.0, 1.0, 0.5)] +
                   [tuple(CAR.surf(FALCON[1], s, side).round(4)) for s in (0.5, 1.0, 2.0, 3.0, 4.0, 5.85)])
        doors.append({"side": "right" if side > 0 else "left", "hinge": hinge, "outline": outline,
                      "open_deg": 90.0})
    return doors


# ---------------------------------------------------------------- details
def _details(m, rear_text, front_text):
    c = CAR
    # black window line and gloss-black B-pillar, D-pillar taper
    c.decal(m, WS[0] + 0.05, 2.25, 2.92, 3.0, TRIM, off=0.003)
    c.decal(m, 2.25, 2.38, 3.0, 3.5, GLASS, off=0.003)
    # falcon-wing seams: front and rear edges down the flank, across the roof, and the roof spine
    # (seams sit just behind a loft station so each stays inside one quad per segment)
    c.decal(m, FALCON[0] - 0.007, FALCON[0] + 0.007, 0.4, 2.98, SEAM, off=0.002)
    c.decal(m, FALCON[1] + 0.001, FALCON[1] + 0.015, 0.4, 2.98, SEAM, off=0.002)
    c.decal(m, FALCON[1] + 0.001, FALCON[1] + 0.017, 4.0, 5.88, SEAM, off=0.003)
    c.decal(m, FALCON[0], FALCON[1], 5.82, 5.88, SEAM, off=0.003)
    c.decal(m, WS[1] + 0.001, FALCON[0] + 0.006, 4.0, 6.0, TRIM, off=0.003)   # windscreen header + front wing seam
    c.decal(m, -1.10, -1.088, 1.0, 2.98, SEAM, off=0.002)                    # front door shut line
    for zh in (-0.30, 0.55):                                                 # flush handles
        c.decal(m, zh, zh + 0.17, 1.86, 1.92, TRIM * 1.6, off=0.003)
    # slim LED headlamps on the front corners with a bright DRL strip along the top
    c.decal(m, -2.399, -2.181, 1.80, 2.45, TRIM, off=0.003)
    c.decal(m, -2.39, -2.19, 1.88, 2.38, LAMP, off=0.006)
    c.decal(m, -2.385, -2.20, 2.30, 2.40, LAMP_DRL, off=0.008)
    # smooth nose: only a slim black lower intake and corner vents
    c.cap_decal(m, [(-0.55, 0.43), (0.55, 0.43), (0.50, 0.51), (-0.50, 0.51)], LOWER, rear=False)
    c.decal(m, -S + 0.01, -2.40, 0.1, 0.5, LOWER, off=0.003)
    # rear: full-width lamp bar wrapping round the corners, black diffuser, plate
    c.cap_decal(m, [(-0.72, 1.09), (0.72, 1.09), (0.70, 1.16), (-0.70, 1.16)], TAIL, rear=True)
    c.decal(m, 2.28, S, 1.80, 2.45, TAIL, off=0.004)
    c.cap_decal(m, [(-0.74, 0.48), (0.74, 0.48), (0.72, 0.58), (-0.72, 0.58)], LOWER, rear=True)
    c.decal(m, 2.30, S, 0.1, 0.5, LOWER, off=0.003)
    c.plate(m, 0.0, 0.84, S + 0.004, 1, rear_text)
    if front_text:
        c.plate(m, 0.0, 0.62, -S - 0.004, -1, front_text)
    # mirrors: body-colour caps at the A-pillar base
    for side in (-1, 1):
        box(m, side * 1.03, -1.18, 0.21, 0.22, 1.22, 1.34, PAINT, top_col=PAINT * 1.02)


def build_wheel(m, side, zc):
    """One 20" turbine wheel, centred at (side * track, R, zc) in the local frame."""
    xo, r = CAR.tyre(m, side, zc, n=12, rim_r=RIM_R)
    x = xo + side * 0.004
    CAR.disc(m, x, side, r, zc, RIM_R, 10, TURBINE, phase=math.pi / 10)
    x2 = x + side * 0.003
    for k in range(6):                       # curved dark turbine slots
        t = k * math.tau / 6
        CAR.wheel_quad(m, x2, side, r, zc, [(0.085, t), (0.085, t + 0.16), (RIM_R * 0.90, t + 0.62),
                                             (RIM_R * 0.90, t + 0.42)], BLADE)
    CAR.disc(m, x2 + side * 0.002, side, r, zc, 0.055, 6, TURBINE * 0.75)


def build_far_wheel(m, side, zc):
    CAR.far_wheel(m, side, zc)


def _far_glass(k, za, zb):
    zm = (za + zb) / 2
    if k >= 1 and WS[0] <= zm <= WS[1]:
        return GLASS * 0.5 + GLASS_SKY * 0.4
    if k == 1 and WS[1] <= zm <= REAR_GLASS[0]:
        return GLASS
    if k >= 1 and zm > REAR_GLASS[0]:
        return GLASS
    return None


FAR_Z = (-S, WS[0], WS[1], REAR_GLASS[0], S)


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
    CAR.rect_z(m, -0.72, 0.72, 1.09, 1.16, S + 0.006, TAIL, 1)
    if wheels:
        for side in (-1, 1):
            for zc in (ZF, ZR):
                build_far_wheel(m, side, zc)
    return cc.finish(m, x, y, z, yaw_deg)


MODEL_INFO = {
    "name": "Tesla Model X (2016-2021), Pearl White",
    "length_m": REAL["length"], "width_m": REAL["width"], "height_m": REAL["height"],
    "wheelbase_m": ZR - ZF, "track_m": (2 * TRACK, 2 * TRACK_R), "tyre_diameter_m": 2 * R_TYRE,
    "front": "local -z (yaw_deg = compass bearing of the nose)",
    "origin": "centre of the footprint, on the ground",
    "plates": {"rear": REAR_TEXT, "front": None},
    "lod": {"near": 1, "far": 2},
    "falcon_wings": _falcon_wings(),
    "docs": __doc__,
}
MODEL_INFO["tris_near"] = len(build_near(0, 0, 0)) // 3
MODEL_INFO["tris_far"] = len(build_far(0, 0, 0)) // 3
