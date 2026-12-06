#!/usr/bin/env python3
"""Generate assets/ICON0.PNG (144x80 XMB icon): cardinal red, white 'PSP Nav', a map pin.
Usage: tools/.venv/bin/python tools/make_icon.py"""
import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = 144, 80
img = Image.new("RGB", (W, H), (140, 21, 21))
d = ImageDraw.Draw(img)
for x in range(0, W, 16):                       # subtle map grid
    d.line([(x, 0), (x, H)], fill=(156, 40, 40))
for y in range(0, H, 16):
    d.line([(0, y), (W, y)], fill=(156, 40, 40))
d.line([(0, 66), (W, 44)], fill=(190, 80, 70), width=4)   # a "road"
cx, cy, r = 26, 28, 13                           # map pin
d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255))
d.polygon([(cx - 10, cy + 8), (cx + 10, cy + 8), (cx, cy + 30)], fill=(255, 255, 255))
d.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(140, 21, 21))
try:
    font = ImageFont.load_default(size=26)      # Pillow >= 10.1 ships a scalable default font
except TypeError:
    font = ImageFont.load_default()
d.text((50, 10), "PSP", fill=(255, 255, 255), font=font)
d.text((50, 40), "Nav", fill=(255, 255, 255), font=font)
os.makedirs(os.path.join(ROOT, "assets"), exist_ok=True)
img.save(os.path.join(ROOT, "assets", "ICON0.PNG"))
print("wrote assets/ICON0.PNG")
