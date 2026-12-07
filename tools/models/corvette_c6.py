"""Hero model: a Chevrolet Corvette C6 coupe (2005-2013, 6.2 L LS3 era) in Torch Red.

Low, wide and cab-rearward: a long hood between raised front fenders that carry the C6's fixed,
exposed headlamps (clear swept lenses on the fender tops; the C6 dropped the pop-ups), a black front
splitter under an oval mouth, gills behind the front wheels, a removable body-colour targa roof panel
(seams at the windscreen header and over the targa bar), a fastback with a big wrap-round rear glass
hatch, wide rear haunches over staggered wheels (245/40 R18 front, 285/35 R19 rear), a short Kamm
tail with quad round tail lamps and quad centre exhaust tips in a black diffuser.
No badges or emblems: shapes and colours only.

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
from models.car_common import Car, TRIM, GLASS, GLASS_SKY
from models.mercedes_190d import plate_text
from models.prims import box
from zone_common import Mesh, hexrgb

# ---------------------------------------------------------------- real dimensions
REAL = {"length": 4.435, "width": 1.844, "height": 1.244, "wheelbase": 2.686,
        "track_front": 1.572, "track_rear": 1.542, "tyre": "245/40 ZR18 front, 285/35 ZR19 rear"}
HL = REAL["length"] / 2
ZF = -HL + 0.93                        # ~0.93 m front overhang
ZR = ZF + REAL["wheelbase"]            # ~0.82 m rear overhang
R_TYRE = (18 * 0.0254 + 2 * 0.40 * 0.245) / 2        # 0.327 m front
R_TYRE_REAR = (19 * 0.0254 + 2 * 0.35 * 0.285) / 2   # 0.341 m rear
TYRE_W, TYRE_W_REAR = 0.245, 0.285
TRACK = REAL["track_front"] / 2
TRACK_REAR = REAL["track_rear"] / 2
RIM_R = 18 * 0.0254 / 2 + 0.012
RIM_R_REAR = 19 * 0.0254 / 2 + 0.012
ROOF_Y = REAL["height"]
HW = REAL["width"] / 2

# ---------------------------------------------------------------- colours
PAINT = hexrgb("B8141C")               # Torch / Victory Red: deep and saturated
LOWER = hexrgb("1C1D20")               # splitter, mouth, diffuser
LAMP = hexrgb("E8F0FA") * 1.25         # clear headlamp lenses
LAMP_INNER = hexrgb("9AA6B4")
TAIL = hexrgb("FF3A36")                # lit-looking round tail lamps (brighter / oranger than the paint)
TAIL_RIM = hexrgb("2A0C0E")
CHROME = hexrgb("D6DADF") * 1.08
SILVER = hexrgb("BFC4CA")
REAR_TEXT = "V8 C6"
DRIVEWAY = cc.DRIVEWAY
SEAT = (-0.37, 0.40, 0.58)             # driver hip point, local frame (left-hand drive, cab-rearward)
MIRROR_BOX = (-0.38, -0.12, 0.85, 1.00)  # (z0, z1, y0, y1) of the door mirrors

S = HL
WS = (-0.45, 0.45)          # windscreen base / header
TARGA = (0.45, 1.10)        # removable roof panel, header to the targa bar
HATCH = (1.10, 1.95)        # rear glass hatch
UP_Z = (-S, -2.10, -1.85, ZF, WS[0], WS[1], 0.75, HATCH[0], 1.60, HATCH[1], 2.15, S)
PROFILE = [
    # 0 rocker / splitter line
    [(-S, 0.66, 0.15), (-2.10, 0.80, 0.13), (-1.85, 0.86, 0.15), (WS[0], 0.86, 0.17), (HATCH[0], 0.87, 0.17),
     (HATCH[1], 0.88, 0.24), (2.15, 0.84, 0.25), (S, 0.72, 0.22)],
    # 1 flank (coke bottle: front fender, waist, wide rear haunch)
    [(-S, 0.72, 0.36), (-2.10, 0.85, 0.40), (-1.85, 0.895, 0.44), (ZF, 0.906, 0.50), (WS[0], 0.872, 0.48),
     (WS[1], 0.88, 0.50), (HATCH[0], 0.91, 0.55), (1.60, 0.922, 0.60), (HATCH[1], 0.915, 0.62),
     (2.15, 0.87, 0.62), (S, 0.79, 0.60)],
    # 2 belt / fender top
    list(zip(UP_Z, (0.62, 0.80, 0.86, 0.875, 0.84, 0.84, 0.86, 0.885, 0.895, 0.87, 0.80, 0.70),
             (0.50, 0.60, 0.68, 0.76, 0.80, 0.84, 0.86, 0.89, 0.93, 0.95, 0.96, 0.92))),
    # 3 fender crest over the hood / glass base along the cabin
    list(zip(UP_Z, (0.52, 0.70, 0.76, 0.76, 0.74, 0.74, 0.75, 0.76, 0.74, 0.72, 0.66, 0.58),
             (0.53, 0.635, 0.71, 0.785, 0.85, 0.865, 0.875, 0.905, 0.95, 0.975, 0.98, 0.95))),
    # 4 hood edge (between the fender crests) / roof edge
    list(zip(UP_Z, (0.36, 0.48, 0.52, 0.52, 0.62, 0.56, 0.55, 0.55, 0.56, 0.58, 0.52, 0.44),
             (0.52, 0.615, 0.68, 0.74, 0.86, 1.20, 1.215, 1.19, 1.08, 0.985, 0.99, 0.955))),
    # 5 roof
    list(zip(UP_Z, (0.18, 0.24, 0.26, 0.26, 0.31, 0.29, 0.28, 0.28, 0.28, 0.29, 0.26, 0.22),
             (0.525, 0.625, 0.695, 0.76, 0.875, 1.235, 1.242, 1.215, 1.10, 0.995, 0.995, 0.958))),
    # 6 crown
    list(zip(UP_Z, (0.0,) * 12,
             (0.528, 0.628, 0.70, 0.765, 0.88, 1.238, 1.244, 1.218, 1.105, 0.998, 0.998, 0.96))),
]


def colour(seg, z0, z1):
    zm = (z0 + z1) / 2
    if seg >= 4:
        if WS[0] <= zm <= WS[1]:
            return GLASS * 0.3 + GLASS_SKY * 0.8         # windscreen catches the sky
        if HATCH[0] <= zm <= HATCH[1]:
            return GLASS                                  # big rear glass hatch
        return PAINT                                      # hood, body-colour targa roof, deck
    if seg == 3 and WS[0] <= zm <= HATCH[0]:
        return GLASS                                      # door glass (A-pillar painted on below)
    return PAINT


CAR = Car({"name": "Corvette C6", "paint": PAINT, "profile": PROFILE, "colour": colour,
           "axles": {"front": (ZF, TRACK, R_TYRE, TYRE_W), "rear": (ZR, TRACK_REAR, R_TYRE_REAR, TYRE_W_REAR)},
           "arch_r": (R_TYRE + 0.06, R_TYRE_REAR + 0.06)})


def _round(m, cx, cy, r, n, col, rear, off, mirror=True):
    CAR.cap_decal(m, cc.ngon(cx, cy, r, n, math.pi / n), col, rear=rear, off=off, mirror=mirror)


# ---------------------------------------------------------------- details
def _details(m, rear_text, front_text):
    c = CAR
    # glasshouse: body-colour A-pillar, black window line, the targa seams
    c.decal(m, WS[0], WS[1], 3.6, 4.0, PAINT * 0.96, off=0.004)
    c.decal(m, WS[0] + 0.1, HATCH[0], 2.93, 3.0, TRIM, off=0.003)
    c.decal(m, 0.92, HATCH[0], 3.0, 4.0, PAINT * 0.96, off=0.004)     # B-pillar / targa bar side
    c.decal(m, TARGA[0], TARGA[0] + 0.025, 4.0, 6.0, TRIM, off=0.004)
    c.decal(m, TARGA[1] - 0.05, TARGA[1] - 0.025, 4.0, 6.0, TRIM, off=0.004)
    # fixed exposed headlamps: clear swept lenses on the fender tops
    c.decal(m, -S + 0.03, -1.82, 2.2, 3.7, LAMP, off=0.005)
    # door shut line, side gills behind the front wheels
    c.decal(m, 0.74, 0.752, 1.0, 1.97, TRIM * 2.0, off=0.002)
    c.decal(m, -0.86, -0.64, 1.15, 1.85, LOWER, off=0.003)
    c.decal(m, -0.84, -0.66, 1.46, 1.54, PAINT * 0.9, off=0.005)
    # front: oval mouth, splitter, parking lamps in the corners
    c.cap_decal(m, [(-0.42, 0.20), (0.42, 0.20), (0.50, 0.26), (0.44, 0.34), (-0.44, 0.34), (-0.50, 0.26)],
                LOWER, rear=False)
    c.cap_decal(m, [(0.56, 0.30), (0.66, 0.30), (0.67, 0.36), (0.57, 0.36)], LAMP_INNER, rear=False, mirror=True)
    c.decal(m, -S, -2.0, 0.0, 0.25, LOWER, off=0.003)
    m.quad((-0.76, 0.13, -S - 0.012), (0.76, 0.13, -S - 0.012), (0.80, 0.13, -S + 0.25), (-0.80, 0.13, -S + 0.25),
           LOWER, out=(0, 1, 0), two_sided=True)                          # splitter lip
    # rear: quad round tail lamps, black diffuser with quad centre exhaust, plate
    for x in (0.40, 0.615):
        _round(m, x, 0.80, 0.088, 8, TAIL_RIM, True, 0.004)
        _round(m, x, 0.80, 0.070, 8, TAIL, True, 0.007)
    c.cap_decal(m, [(-0.72, 0.23), (0.72, 0.23), (0.74, 0.37), (-0.74, 0.37)], LOWER, rear=True)
    for x in (0.075, 0.195):
        _round(m, x, 0.30, 0.048, 6, CHROME, True, 0.010)
        _round(m, x, 0.30, 0.032, 6, LOWER * 0.5, True, 0.013)
    c.decal(m, HATCH[1], S, 0.0, 0.45, LOWER, off=0.003)
    c.plate(m, 0.0, 0.56, S + 0.004, 1, rear_text)
    if front_text:
        c.plate(m, 0.0, 0.40, -S - 0.004, -1, front_text)
    # body-colour mirrors on the doors
    for side in (-1, 1):
        box(m, side * 0.915, -0.25, 0.13, 0.18, 0.88, 0.97, PAINT, top_col=PAINT * 1.05)


def build_wheel(m, side, zc):
    """One wheel (18" front / 19" rear, silver five-spoke), centred at (side * track, R, zc)."""
    rear = zc > 0
    rim = RIM_R_REAR if rear else RIM_R
    xo, r = CAR.tyre(m, side, zc, n=12, rim_r=rim)
    x = xo + side * 0.004
    CAR.disc(m, x, side, r, zc, rim, 8, SILVER, phase=math.pi / 8)
    x2 = x + side * 0.003
    for k in range(5):                       # dark openings between five spokes
        t = k * math.tau / 5 + math.pi / 5
        CAR.wheel_quad(m, x2, side, r, zc, [(0.075, t - 0.30), (0.075, t + 0.30), (rim * 0.86, t + 0.40),
                                             (rim * 0.86, t - 0.40)], LOWER)


def build_far_wheel(m, side, zc):
    CAR.far_wheel(m, side, zc)


def _far_glass(k, za, zb):
    zm = (za + zb) / 2
    if k >= 1 and WS[0] <= zm <= WS[1]:
        return GLASS * 0.5 + GLASS_SKY * 0.4
    if k >= 1 and WS[1] <= zm <= HATCH[1]:
        return GLASS * 1.3
    return None


FAR_Z = (-S, WS[0], WS[1], HATCH[1], S)


def _drop_degenerate(m):
    """Remove zero-area slivers (the shared well panels can make some where the arch meets the sill)."""
    P, C, T = m.arrays()
    keep = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1) > 1e-9
    m._P, m._C, m._two = [P[keep]], [C[keep]], [T[keep]]
    return m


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
    return cc.finish(_drop_degenerate(m), x, y, z, yaw_deg)


def build_far(x, y, z, yaw_deg=0.0, *, shadow=True, ground_rgb=DRIVEWAY, wheels=True):
    """<= 60-triangle stand-in (emit as lod 2)."""
    m = Mesh()
    if shadow:
        CAR.shadow(m, np.asarray(ground_rgb, float), far=True)
    CAR.far_body(m, FAR_Z, pts=(0, 2, 5), glass=_far_glass)
    CAR.rect_z(m, -0.70, 0.70, 0.73, 0.87, S + 0.006, TAIL, 1)
    if wheels:
        for side in (-1, 1):
            for zc in (ZF, ZR):
                build_far_wheel(m, side, zc)
    return cc.finish(m, x, y, z, yaw_deg)


MODEL_INFO = {
    "name": "Corvette C6 coupe (2005-2013), Torch Red",
    "length_m": REAL["length"], "width_m": REAL["width"], "height_m": REAL["height"],
    "wheelbase_m": ZR - ZF, "track_m": (2 * TRACK, 2 * TRACK_REAR),
    "tyre_diameter_m": (2 * R_TYRE, 2 * R_TYRE_REAR),
    "front": "local -z (yaw_deg = compass bearing of the nose)",
    "origin": "centre of the footprint, on the ground",
    "plates": {"rear": REAR_TEXT, "front": None},
    "lod": {"near": 1, "far": 2},
    "docs": __doc__,
}
MODEL_INFO["tris_near"] = len(build_near(0, 0, 0)) // 3
MODEL_INFO["tris_far"] = len(build_far(0, 0, 0)) // 3
