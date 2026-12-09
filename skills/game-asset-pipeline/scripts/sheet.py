"""Numbered contact sheet of images (needs Pillow).

Usage: python sheet.py <out.png> <img1> <img2> ...
"""
import math
import sys

from PIL import Image, ImageDraw, ImageFont

out, paths = sys.argv[1], sys.argv[2:]
T = 400
cols = min(3, len(paths))
rows = math.ceil(len(paths) / cols)
sheet = Image.new("RGB", (T * cols, T * rows), "white")
d = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype("arial.ttf", 36)
except OSError:
    font = ImageFont.load_default()
for i, p in enumerate(paths):
    im = Image.open(p).convert("RGB").resize((T, T))
    x, y = (i % cols) * T, (i // cols) * T
    sheet.paste(im, (x, y))
    d.text((x + 12, y + 8), str(i + 1), fill="black", font=font)
sheet.save(out)
print("SHEET", out)
