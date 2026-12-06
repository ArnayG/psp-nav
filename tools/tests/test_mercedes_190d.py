"""Checks for the Mercedes 190D hero model (tools/models/mercedes_190d.py)."""
import math
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pnfmt
from models import mercedes_190d as car

REAL = {"length": 4.42, "width": 1.68, "height": 1.38}


def xyz(verts):
    return np.array([v[1:] for v in verts], float)


def rgb(verts):
    c = np.array([v[0] for v in verts], np.uint32)
    return np.stack([(c >> s) & 255 for s in (0, 8, 16)], -1).astype(int)


@pytest.fixture(scope="module")
def near():
    return car.build_near(0, 0, 0, 0)


@pytest.fixture(scope="module")
def far():
    return car.build_far(0, 0, 0, 0)


@pytest.mark.parametrize("which", ("near", "far"))
def test_triangle_lists_valid(which, near, far):
    verts = near if which == "near" else far
    assert isinstance(verts, list) and len(verts) > 0 and len(verts) % 3 == 0
    assert all(isinstance(v, tuple) and len(v) == 4 for v in verts)
    assert all(isinstance(c, int) and c >> 24 == 255 for c, *_ in verts)
    p = xyz(verts)
    assert np.isfinite(p).all()
    assert p[:, 1].min() >= -1e-9
    a, b, c = p.reshape(-1, 3, 3).transpose(1, 0, 2)
    assert (np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-10).all()


@pytest.mark.parametrize("which", ("near", "far"))
def test_bounding_box_matches_real_w201(which, near, far):
    p = xyz(near if which == "near" else far)
    body = p[p[:, 1] > 0.02]                       # leave out the contact shadow on the ground
    length, width = np.ptp(body[:, 2]), np.ptp(body[:, 0])
    height = body[:, 1].max()                      # the car stands on y = 0
    for got, key in ((length, "length"), (width, "width"), (height, "height")):
        assert got == pytest.approx(REAL[key], rel=0.03), key
    assert abs(body[:, 0].mean()) < 0.05           # centred and symmetric-ish


def test_wheels_touch_the_ground(near):
    p = xyz(near)
    tyre = p[(p[:, 1] < 0.005) & (np.abs(p[:, 0]) > 0.6)]
    assert len(tyre) > 0


def test_contact_shadow_is_just_above_ground(near):
    p = xyz(near).reshape(-1, 3, 3)
    flat = np.all(np.abs(p[:, :, 1] - 0.01) < 1e-9, axis=1)
    assert flat.sum() >= 2
    s = p[flat].reshape(-1, 3)
    assert np.ptp(s[:, 0]) > REAL["width"] and np.ptp(s[:, 2]) > REAL["length"]


def test_triangle_budgets(near, far):
    assert len(near) // 3 <= 900
    assert len(far) // 3 <= 60
    assert car.MODEL_INFO["tris_near"] == len(near) // 3
    assert car.MODEL_INFO["tris_far"] == len(far) // 3


@pytest.mark.parametrize("builder", (car.build_near, car.build_far))
def test_deterministic(builder):
    assert builder(12.5, 3, -49, 33) == builder(12.5, 3, -49, 33)


@pytest.mark.parametrize("builder", (car.build_near, car.build_far))
def test_yaw_and_translation(builder):
    local = xyz(builder(0, 0, 0, 0))
    placed = xyz(builder(12, 3, -49, 90))
    # compass yaw 90: the nose (local -z) turns to face east (+x)
    expected = np.stack([12 - local[:, 2], 3 + local[:, 1], -49 + local[:, 0]], -1)
    np.testing.assert_allclose(placed, expected, atol=1e-9)


def test_front_moves_with_yaw():
    def nose(yaw):
        p = xyz(car.build_near(0, 0, 0, yaw))
        body = p[p[:, 1] > 0.02]
        heading = np.array([math.sin(math.radians(yaw)), -math.cos(math.radians(yaw))])  # compass -> (x, z)
        d = body[:, [0, 2]] @ heading
        return body[d > d.max() - 0.1][:, [0, 2]].mean(axis=0)
    n0, n90, n180 = nose(0), nose(90), nose(180)
    assert n0[1] < -2.0 and abs(n0[0]) < 0.15         # facing north: nose at -z (plate is off-centre)
    assert n90[0] > 2.0 and abs(n90[1]) < 0.15        # facing east: nose at +x
    assert n180[1] > 2.0                              # facing south
    # the grille chrome (brightest front-facing vertices) is at the nose
    p = xyz(car.build_near(0, 0, 0, 90))
    c = rgb(car.build_near(0, 0, 0, 90))
    bright = p[(c.min(axis=1) > 200) & (p[:, 1] > 0.45)]
    assert bright[:, 0].mean() > 1.5


def _glyphs(verts, rear):
    """Letters on a plate, in reading order: ink (strong blue) quads at one end of the car,
    grouped by the blank column between glyphs. Returns the quad count of each glyph."""
    p = xyz(verts).reshape(-1, 3, 3)
    c = rgb(verts).reshape(-1, 3, 3)[:, 0]
    ink = (c[:, 2] - c[:, 0] > 40) & (c[:, 2] > c[:, 1] + 25)
    cz = p[:, :, 2].mean(axis=1)
    end = cz > car.HL - 0.1 if rear else cz < -car.HL + 0.1
    sel = p[ink & end]
    assert len(sel) > 0, "no plate ink"
    tops = sel[:, :, 1].max(axis=1)
    sel = sel[tops < tops.max() - 0.005]          # drop the header band along the top
    spans = sorted(((t[:, 0].min(), t[:, 0].max()) for t in sel), reverse=not rear)
    groups, edge = [], None                       # viewer's right: +x from behind, -x from in front
    for x0, x1 in spans:
        lead, trail = (x0, x1) if rear else (x1, x0)
        if edge is None or (lead > edge + 1e-4 if rear else lead < edge - 1e-4):
            groups.append(0)
            edge = trail
        groups[-1] += 1
        edge = max(edge, trail) if rear else min(edge, trail)
    return [n // 2 for n in groups]               # two triangles per quad


# Synthetic plate text (the real plates are a private parameter from private/regions.yaml).
PLATES = {"rear": "QWERTYU", "front": "XK42"}


@pytest.fixture(scope="module")
def near_custom():
    return car.build_near(0, 0, 0, 0, plates=PLATES)


def test_plates_present_with_right_letter_count(near, near_custom):
    assert car.MODEL_INFO["plates"] == {"rear": car.REAR_TEXT, "front": car.FRONT_TEXT}
    assert len(_glyphs(near, rear=True)) == len(car.REAR_TEXT)
    assert len(_glyphs(near, rear=False)) == len(car.FRONT_TEXT)
    assert len(_glyphs(near_custom, rear=True)) == 7
    assert len(_glyphs(near_custom, rear=False)) == 4


@pytest.mark.parametrize("rear, which", ((True, "rear"), (False, "front")))
@pytest.mark.parametrize("custom", (False, True))
def test_plates_read_left_to_right(near, near_custom, rear, which, custom):
    """Each glyph's quad count, in the order a viewer reads them, matches the text."""
    text = PLATES[which] if custom else (car.REAR_TEXT if rear else car.FRONT_TEXT)
    verts = near_custom if custom else near
    assert _glyphs(verts, rear) == [len(car._glyph_rects(ch, car.PLATE_FONTS[text])) for ch in text]


def test_every_font_glyph_is_well_formed():
    for font in (car.FONT, car.FONT_SMALL):
        rows = len(font["A"])
        for ch, g in font.items():
            assert len(g) == rows and len({len(r) for r in g}) == 1, ch
            assert set("".join(g)) <= {"#", "."}, ch
    assert set(car.FONT) == set(car.FONT_SMALL)


def test_plate_text_normalised():
    assert car.plate_text("ab-1 2") == "AB1 2"
    assert car.plate_text("--") == ""
    assert len(car.build_near(0, 0, 0, 0, plates={"rear": "", "front": "!"})) > 0   # blank plates still build


def test_plate_text_proud_of_plate(near):
    p = xyz(near).reshape(-1, 3, 3)
    c = rgb(near).reshape(-1, 3, 3)[:, 0]
    ink = (c[:, 2] - c[:, 0] > 40)
    white = (c.min(axis=1) > 120) & (np.ptp(c, axis=1) < 25)
    for rear in (True, False):
        zc = p[:, :, 2].mean(axis=1)
        end = zc > car.HL - 0.1 if rear else zc < -car.HL + 0.1
        yc, xc = p[:, :, 1].mean(axis=1), p[:, :, 0].mean(axis=1)
        y0 = 0.66 if rear else 0.335
        x0 = 0.0 if rear else car.FRONT_PLATE_X
        end &= (np.abs(xc - x0) < car.PLATE_W / 2) & (np.abs(yc - y0) < car.PLATE_H / 2)
        zi = zc[ink & end].mean()
        zw = zc[white & end].mean()
        gap = (zi - zw) if rear else (zw - zi)
        assert 0.002 <= gap <= 0.006


def test_chunk_round_trip(near, far):
    chunk = pnfmt.encode_chunk(0, 0, [(pnfmt.SUB_PROP, near, 1), (pnfmt.SUB_PROP, far, 2)])
    _, decoded, _ = pnfmt.decode_chunk(chunk)
    assert [len(v) for _, v in decoded] == [len(near), len(far)]
