"""Find a character's face in its front concept image (Blender side, no PIL).

face_ellipse(path) -> dict(x0, x1, y0, y1, cx, cy, rx, ry): the silhouette bbox
and an ellipse around the skin-coloured face (same skin test as colorize's
`decal face`), see face_box.
to_img(p, lo, hi, e) maps a model point (Blender coords, front = -Y) into the
concept, given the model's bbox lo/hi, with the same front projection colorize uses.
"""
import os

import bpy
import numpy as np


def face_box(sy, sx, H):
    """(x0, x1, y0, y1) of the face among skin pixels (sy, sx): the topmost run of
    rows with skin. Lower runs (neck below a collar, a bare midriff, hands) are a
    gap of empty rows away and are left out."""
    if len(sy) < 50:
        return None
    rows = np.bincount(sy, minlength=H)
    on = rows >= max(3, 0.1 * rows.max())
    top = int(np.argmax(on))
    gap, bot = 0, top
    for y in range(top, H):
        if on[y]:
            bot, gap = y, 0
        else:
            gap += 1
            if gap > 0.015 * H:
                break
    sel = (sy >= top) & (sy <= bot)
    if sel.sum() < 50:
        return None
    sy, sx = sy[sel], sx[sel]
    return (np.percentile(sx, 2), np.percentile(sx, 98), np.percentile(sy, 2), np.percentile(sy, 98))


def face_ellipse(path):
    im = bpy.data.images.load(os.path.abspath(path))
    W, H = im.size
    img = np.array(im.pixels[:], np.float32).reshape(H, W, 4)[::-1, :, :3]
    bpy.data.images.remove(im)
    near_white = (img.min(2) > 0.93) & (img.max(2) - img.min(2) < 0.05)
    bg = np.zeros_like(near_white)
    bg[0, :], bg[-1, :], bg[:, 0], bg[:, -1] = near_white[0, :], near_white[-1, :], near_white[:, 0], near_white[:, -1]
    while True:
        g = bg.copy()
        g[1:, :] |= bg[:-1, :]; g[:-1, :] |= bg[1:, :]; g[:, 1:] |= bg[:, :-1]; g[:, :-1] |= bg[:, 1:]
        g &= near_white
        if (g == bg).all():
            break
        bg = g
    mask = ~bg
    yy, xx = np.nonzero(mask)
    x0, x1, y0, y1 = xx.min(), xx.max(), yy.min(), yy.max()
    r, gr, b = img[..., 0], img[..., 1], img[..., 2]
    skin = mask & (r > 0.8) & (r >= gr) & (gr >= b) & (r - b > 0.08) & (r - b < 0.45)
    gy, gx = np.mgrid[0:H, 0:W]
    band = (gy < y0 + 0.45 * (y1 - y0)) & (np.abs(gx - (x0 + x1) / 2) < 0.22 * (x1 - x0))
    sy, sx = np.nonzero(skin & band)
    box = face_box(sy, sx, H)
    if box is None:
        return None
    fx0, fx1, fy0, fy1 = box
    return dict(x0=x0, x1=x1, y0=y0, y1=y1, cx=(fx0 + fx1) / 2, cy=(fy0 + fy1) / 2,
                rx=(fx1 - fx0) / 2, ry=(fy1 - fy0) / 2, box=box)


def to_img(p, lo, hi, e):
    return (e["x0"] + (p[0] - lo[0]) / (hi[0] - lo[0]) * (e["x1"] - e["x0"]),
            e["y0"] + (hi[2] - p[2]) / (hi[2] - lo[2]) * (e["y1"] - e["y0"]))


def ellipse_r(p, lo, hi, e):
    """0 at the face centre, 1 on the ellipse"""
    px, py = to_img(p, lo, hi, e)
    return (((px - e["cx"]) / e["rx"]) ** 2 + ((py - e["cy"]) / e["ry"]) ** 2) ** 0.5
