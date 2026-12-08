"""RGB colour parsing shared by style validation and geometry baking."""
import re

from PIL import ImageColor


def parse_rgb(value):
    # Model palettes also use six-digit hex without the CSS prefix.
    if re.fullmatch(r"[0-9a-fA-F]{6}", value):
        value = "#" + value
    rgb = ImageColor.getrgb(value)
    if len(rgb) != 3:
        raise ValueError("expected an RGB colour without alpha")
    return rgb
