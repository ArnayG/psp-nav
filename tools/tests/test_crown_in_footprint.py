"""Campus model crowns stay on their footprint: a cornice, parapet or pavilion placed from a centre-line Frame
reach overhung any footprint with a pavilion, bay or portico bump on that line and floated past the real walls
(Brown/Dartmouth/UNC University Hall's cornice 3 m, Harper's back battlements 2.5 m, Bascom's pavilion 9 m;
the floating-parapet triage, 2026-12-11). Synthetic footprints in the shapes of the real OSM ones."""
from pathlib import Path
import sys

import numpy as np
import pytest
import shapely
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import campus_landmarks as CL  # noqa: E402
from zone_common import hexrgb  # noqa: E402

TOL = 1.5

# a long range with 3 m central pavilion bumps front and back (Brown University Hall / Dartmouth Hall / South Building)
ROW_HALL = [(5.2, -10.4), (-5.2, -10.4), (-5.2, -7.3), (-22.9, -7.3), (-22.9, 7.4), (-5.1, 7.4), (-5.1, 10.4),
            (5.1, 10.4), (5.1, 7.3), (22.9, 7.3), (22.9, -7.4), (5.2, -7.3)]
# a reading-room range between towers whose back wall has a bay bump on the centre line (Harper)
HARPER = [(39.7, -10.4), (21.9, -10.3), (-38.6, -10.3), (-38.5, 13.1), (-26.9, 13.2), (-26.9, 9.9), (-1.3, 9.8),
          (-1.4, 12.5), (5.3, 12.4), (5.3, 9.9), (31.5, 9.9), (31.5, 13.2), (38.8, 13.2), (38.9, -9.6)]
# wings with a narrow portico bump at the centre of the front (Bascom)
BASCOM = [(37.1, 38.1), (39.2, -25.0), (38.6, -30.0), (8.5, -28.3), (2.5, -28.3), (2.5, -36.3), (-11.1, -36.3),
          (-11.1, -28.1), (-34.5, -30.3), (-47.5, -30.2), (-49.4, -10.3), (-47.9, 9.5), (-14.6, 39.4)]


def floating(model, pts, h, front_deg, **params):
    poly = Polygon(pts)
    m = CL.campus_model(model)(poly, 0.0, h, {"height_m": h, "front_deg": front_deg, **params},
                               hexrgb("#C8C0B0"), hexrgb("#605850"))
    V = m.bake()[0].reshape(-1, 3)
    band = V[(V[:, 1] >= h - 0.5) & (V[:, 1] <= h + 2.0)]
    d = shapely.distance(poly, shapely.points(band[:, [0, 2]]))
    out = band[d > TOL][:, [0, 2]]
    low = V[V[:, 1] < h - 2.0][:, [0, 2]]       # a portico's columns or a tower's walls stand under it
    if len(out) and len(low):
        idx = shapely.STRtree(shapely.points(low)).query(shapely.points(out), predicate="dwithin", distance=1.0)
        out = np.delete(out, np.unique(idx[0]), axis=0)
    return float(shapely.distance(poly, shapely.points(out)).max()) if len(out) else 0.0


@pytest.mark.parametrize("model", ["brown.university_hall", "dartmouth.row_hall", "unc.south"])
def test_row_hall_cornice_follows_the_outline(model):
    assert floating(model, ROW_HALL, 15.0, 0.0) <= TOL


def test_harper_range_and_towers_on_their_own_walls():
    assert floating("uchicago.harper", HARPER, 21.0, 0.0, tower_m=38) <= TOL


def test_bascom_pavilion_clipped_to_the_footprint():
    assert floating("uw-madison.bascom", BASCOM, 18.0, 0.0) <= TOL


# a Gothic cross plan, front (tower) at -z: nave, a transept forward of the centre, a chapel ring and a narrow apse
# (Notre Dame's Basilica: a fixed transept span and the nave gable run on to the back overhung it by 6.2 m)
BASILICA = [(16.9, 3.6), (16.9, -7.2), (10.1, -7.3), (10.4, -32.9), (4.5, -33.0), (4.5, -39.5), (-4.0, -39.4),
            (-3.8, -33.0), (-10.3, -32.9), (-10.2, -7.0), (-17.5, -6.9), (-17.5, 3.7), (-10.0, 3.8), (-9.9, 9.5),
            (-12.5, 9.5), (-14.6, 11.4), (-14.6, 14.4), (-12.8, 16.0), (-14.4, 17.6), (-14.4, 20.6), (-12.5, 22.2),
            (-12.5, 25.1), (-10.2, 27.2), (-5.4, 27.1), (-5.4, 35.4), (-2.4, 38.5), (2.3, 38.7), (5.7, 35.5),
            (5.9, 27.3), (10.3, 27.4), (12.7, 25.3), (12.7, 22.2), (14.4, 20.8), (14.6, 17.6), (12.7, 15.7),
            (14.5, 14.1), (14.6, 11.3), (12.6, 9.0), (10.4, 9.1), (10.4, 3.6)]


def test_basilica_gables_on_the_cross_plan():
    assert floating("notre-dame.basilica", BASILICA, 17.0, 0.0, nave_half_m=11, tower_w_m=9, tower_m=70,
                    roof_rise_m=10) <= TOL
