"""The Stanford Dish (SRI's 150 ft / 46 m radio telescope in the foothills, 37.4086 -122.1786): a white parabolic
reflector on an alt-azimuth mount (a tapered steel pedestal, a turning platform and a two-arm yoke), with the feed on
four struts at the focus. Local frame: pedestal base centre at (0, 0, 0); the dish looks towards +z (azimuth 0) and
`elev` degrees above the horizon; Mesh.transformed(yaw) turns it to its real azimuth.

Shape from photos (reference only): the reflector is about as wide as the mount is tall, the elevation axis sits a
little over half the dish's width up, and the bowl is shallow (f/D ~ 0.4)."""
import math

import numpy as np

from zone_common import Mesh, hexrgb
from models.prims import box, frustum

WHITE = hexrgb("#E9E9E4")       # reflector face
BACK = hexrgb("#BFC1BE")        # the reflector's back structure, in its own shade
STEEL = hexrgb("#F2F2EE")       # painted mount (white; its shaded faces read light grey)
DARK = hexrgb("#6F716E")        # feed cabin, platform underside

D = 45.7                        # reflector diameter (150 ft)
F = 0.4 * D                     # focal length
AXIS_Y = 26.0                   # elevation axis height above the pedestal base
PED_H = 15.0                    # pedestal top (the azimuth platform)
HEIGHT = AXIS_Y + D / 2 + 2.0   # top of the rim when pointed up at 60 degrees, for the collider/report


def _bowl(m, rings, segs, elev, cy, col, back_col):
    """Paraboloid z = r^2 / 4F about the dish axis, vertex at the elevation axis; rotated up by `elev` degrees
    about the x axis and lifted to cy. The face is one-sided (no culling on the PSP: its back shows as the
    structure colour via a second, slightly offset shell only at the rim band)."""
    R = D / 2
    th = math.radians(90.0 - elev)               # axis tilt from the vertical
    ct, st = math.cos(th), math.sin(th)

    def P(r, a, off=0.0):
        x, z = r * math.cos(a), r * math.sin(a)
        y = r * r / (4 * F) - off                 # height along the axis
        # axis frame -> local: rotate the +y axis towards +z by th (about x)
        return (x, cy + y * ct - z * st, y * st + z * ct)

    rs = [R * (k + 1) / rings for k in range(rings)]
    for j in range(segs):
        a0, a1 = 2 * math.pi * j / segs, 2 * math.pi * (j + 1) / segs
        m.tri(P(0.0, 0.0), P(rs[0], a1), P(rs[0], a0), col, two_sided=True)
        for k in range(1, rings):
            m.quad(P(rs[k - 1], a0), P(rs[k - 1], a1), P(rs[k], a1), P(rs[k], a0), col, two_sided=True)
        # back ribs: a shallow shell 1.2 m behind the outer ring reads as the truss from behind and below
        m.quad(P(rs[-1], a0, 1.2), P(rs[-1], a1, 1.2), P(rs[-2] if rings > 1 else 0.0, a1, 1.6),
               P(rs[-2] if rings > 1 else 0.0, a0, 1.6), back_col, two_sided=True)
    return P


def build(elev=58.0, *, rings=4, segs=20, far=False):
    """-> Mesh in the local frame. far: the reflector as two rings of 10, the mount as one frustum (~50 tris)."""
    m = Mesh()
    if far:
        rings, segs = 2, 10
    frustum(m, 0, 0, 7.5, 4.5, 0, PED_H, 4, STEEL, phase=math.pi / 4, cap=True, cap_col=DARK)
    if not far:
        box(m, 0, 0, 13.0, 13.0, PED_H, PED_H + 1.0, STEEL, top_col=STEEL * 0.95)     # azimuth platform
        for sx in (-1, 1):                                                           # yoke arms
            box(m, sx * 5.2, 0, 1.6, 3.2, PED_H + 1.0, AXIS_Y + 1.0, STEEL)
    else:
        box(m, 0, 0, 11.0, 3.0, PED_H, AXIS_Y, STEEL)
    P = _bowl(m, rings, segs, elev, AXIS_Y + 1.5, WHITE, BACK)
    if not far:
        # feed: four struts from the rim to a cabin at the focus
        th = math.radians(90.0 - elev)
        ct, st = math.cos(th), math.sin(th)
        cy = AXIS_Y + 1.5
        focus = np.array((0.0, cy + F * ct, F * st))
        for a in (0.25, 0.75, 1.25, 1.75):
            rim = np.array(P(D / 2 * 0.92, a * math.pi))
            w = np.array((0.0, 0.35, 0.0)) if abs(math.cos(a * math.pi)) > 0.5 else np.array((0.35, 0.0, 0.0))
            m.quad(tuple(rim - w), tuple(rim + w), tuple(focus + w), tuple(focus - w), STEEL, two_sided=True)
        box(m, float(focus[0]), float(focus[2]), 2.4, 2.4, float(focus[1]) - 1.2, float(focus[1]) + 1.2, DARK)
    return m


def footprint_m():
    """Half-size of the pedestal base (collider), m."""
    return 7.5
