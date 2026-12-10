"""OSM surface tags -> campus ground paint (tools/campus_ground.py)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import campus_config  # noqa: E402
import campus_ground  # noqa: E402
from zone_common import hexrgb  # noqa: E402


def test_brick_paints_as_brick_not_grey_pavers():
    for value in ("brick", "bricks"):
        assert campus_ground.surface({"surface": value}, "plaza") == "campus_brick"
    r, g, b = hexrgb(campus_ground.SURFACE_PALETTE["campus_brick"])
    assert r > g * 1.3 and r > b * 1.3, "campus_brick must be a red brick colour"


def test_stone_paving_stays_pavers_and_untagged_keeps_default():
    for value in ("paving_stones", "sett", "cobblestone"):
        assert campus_ground.surface({"surface": value}, "plaza") == "pavers"
    assert campus_ground.surface({}, "plaza") == "plaza"


def test_campus_brick_is_wired_into_the_builder():
    src = (Path(__file__).resolve().parents[1] / "build_zone.py").read_text()
    assert re.search(r'"campus_brick":\s*gm\.get\("brick", "brick_paving"\)', src), "ground material for campus_brick"
    assert src.count('"campus_brick"') >= 3, "paint priority, material and hard-surface lists"
    assert "brick" in campus_config.GROUND_KEYS
