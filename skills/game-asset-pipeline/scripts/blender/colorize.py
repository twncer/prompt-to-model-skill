"""Blender: colour a cleaned mesh from its front-view concept image.

Each face's centre is projected onto the concept (front view along the Y axis),
the colour is sampled, the samples are clustered to k palette colours, and the
palette is written into the folder's shared 512 atlas (8x8 cells of 64 px).
Existing atlas cells are kept and reused when a colour is close enough.

Works best for objects whose front view shows their colours (props, items,
weapons, furniture). Without a back image, back faces take the colour of the
front pixel they line up with; pass `back` for characters and other objects
whose back looks different.

Usage: blender --background --factory-startup --python colorize.py --
       <in.glb> <concept.png> <out_dir> <name> [k=5] [atlas_size=512] [grid=8]
       [texture_dir=Textures] [texture_name=colormap.png]
       [smooth=0] [drop_dark=0] [lift=50] [decal=] [decal_cells=4] [back=]

  smooth     passes of a majority filter over neighbouring faces (removes speckle)
  drop_dark  fraction of the darkest pixels ignored in each sample (lineart, 0.3 for anime)
  lift       luminance percentile used as a cluster's colour (50 = typical, 70 = lit side;
             concept art is shaded, the lit tone reads closer to the base colour)
  decal      "face" = find the face in the concept (skin-coloured area in the top of the
             silhouette) and project that crop as a real image onto the model's
             front-facing faces there; "x0,y0,x1,y1" = that region in concept pixels.
             The crop is stored in a free decal_cells x decal_cells block of the atlas, so
             the model still has one material and one texture.
  back       a back-view concept of the same object; faces turned away from the
             front are coloured from it (mirrored), instead of from the front image
Writes <out_dir>/<name>.glb (texture referenced, not embedded) and updates
<out_dir>/<texture_dir>/<texture_name>.
"""
import os
import sys

import bmesh
import bpy
import numpy as np

a = sys.argv[sys.argv.index("--") + 1:]
src, concept, out_dir, name = (os.path.abspath(a[0]), os.path.abspath(a[1]),
                               os.path.abspath(a[2]), a[3])
K = int(a[4]) if len(a) > 4 else 5
N = int(a[5]) if len(a) > 5 else 512
GRID = int(a[6]) if len(a) > 6 else 8
TEX_DIR = a[7] if len(a) > 7 else "Textures"
TEX_NAME = a[8] if len(a) > 8 else "colormap.png"
SMOOTH = int(a[9]) if len(a) > 9 else 0
DROP_DARK = float(a[10]) if len(a) > 10 else 0.0
LIFT = float(a[11]) if len(a) > 11 else 50.0
DECAL = a[12] if len(a) > 12 else ""
DECAL_CELLS = int(a[13]) if len(a) > 13 and a[13] else 4
BACK = os.path.abspath(a[14]) if len(a) > 14 and a[14] else ""
CELL = N // GRID
os.makedirs(os.path.join(out_dir, TEX_DIR), exist_ok=True)
atlas_path = os.path.join(out_dir, TEX_DIR, TEX_NAME)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
ob = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
for o in list(bpy.context.scene.objects):
    if o is not ob:
        bpy.data.objects.remove(o)
ob.parent = None
me = ob.data


def load_rgb(path):
    im = bpy.data.images.load(path)
    w, h = im.size
    px = np.array(im.pixels[:], dtype=np.float32).reshape(h, w, 4)[::-1, :, :3]  # row 0 = top
    bpy.data.images.remove(im)
    return px


def silhouette(im):
    """Object mask = everything except the near-white background connected to the
    image border (so white hair or clothing inside the object counts), + its bbox."""
    near_white = (im.min(axis=2) > 0.93) & (im.max(axis=2) - im.min(axis=2) < 0.05)
    bg = np.zeros_like(near_white)
    bg[0, :], bg[-1, :], bg[:, 0], bg[:, -1] = near_white[0, :], near_white[-1, :], near_white[:, 0], near_white[:, -1]
    while True:
        grow = bg.copy()
        grow[1:, :] |= bg[:-1, :]
        grow[:-1, :] |= bg[1:, :]
        grow[:, 1:] |= bg[:, :-1]
        grow[:, :-1] |= bg[:, 1:]
        grow &= near_white
        if (grow == bg).all():
            break
        bg = grow
    m = ~bg
    yy, xx = np.nonzero(m)
    return m, (xx.min(), xx.max(), yy.min(), yy.max()), (yy, xx)


img = load_rgb(concept)
H, Wd = img.shape[:2]
mask, (x0, x1, y0, y1), (mys, mxs) = silhouette(img)
views = {"front": (img, mask, (x0, x1, y0, y1), (mys, mxs))}
if BACK:
    bimg = load_rgb(BACK)
    bm_, bb_, bp_ = silhouette(bimg)
    views["back"] = (bimg, bm_, bb_, bp_)

vs = np.array([v.co[:] for v in me.vertices])
lo, hi = vs.min(axis=0), vs.max(axis=0)


def sample(view, c):
    im, m, (vx0, vx1, vy0, vy1), (my_, mx_) = views[view]
    h_, w_ = im.shape[:2]
    u = (c.x - lo[0]) / (hi[0] - lo[0])
    if view == "back":
        u = 1.0 - u                  # seen from behind, left and right swap
    w = (hi[2] - c.z) / (hi[2] - lo[2])
    px, py = int(vx0 + u * (vx1 - vx0)), int(vy0 + w * (vy1 - vy0))
    if not m[min(max(py, 0), h_ - 1), min(max(px, 0), w_ - 1)]:
        i = np.argmin((mx_ - px) ** 2 + (my_ - py) ** 2)   # nearest object pixel
        px, py = mx_[i], my_[i]
    r = 3
    patch = im[max(py - r, 0):py + r + 1, max(px - r, 0):px + r + 1]
    pm = m[max(py - r, 0):py + r + 1, max(px - r, 0):px + r + 1]
    pix = patch[pm]
    if DROP_DARK > 0 and len(pix) > 4:
        lum_p = pix @ np.array([0.3, 0.59, 0.11])
        pix = pix[lum_p >= np.quantile(lum_p, DROP_DARK)]
    return np.median(pix, axis=0)


bm = bmesh.new()
bm.from_mesh(me)
cols, areas = [], []
n_back = 0
for f in bm.faces:
    # Blender: front = -Y. With a back image, faces turned away use it.
    view = "back" if BACK and f.normal.y > 0.05 else "front"
    n_back += view == "back"
    cols.append(sample(view, f.calc_center_median()))
    areas.append(f.calc_area())
cols, areas = np.array(cols), np.array(areas)
if BACK:
    print("BACKVIEW faces=%d of %d" % (n_back, len(bm.faces)), flush=True)

# k-means (area weighted, deterministic init along luminance). Clustered on rgb plus
# extra warm/cool and green/magenta axes, so a skin shadow and a grey of the same
# brightness do not share a cluster (the lift step would then pick one for both).
def feat(c):
    return np.concatenate([c, 2.0 * (c[:, :1] - c[:, 2:3]), 1.0 * (c[:, 1:2] - (c[:, :1] + c[:, 2:3]) / 2)], axis=1)


F = feat(cols)
lum = cols @ np.array([0.3, 0.59, 0.11])
fc = np.array([F[np.argsort(lum)[int(q * (len(cols) - 1))]] for q in np.linspace(0.05, 0.95, K)])
for _ in range(30):
    lab = np.argmin(((F[:, None] - fc[None]) ** 2).sum(-1), axis=1)
    for k in range(K):
        if (lab == k).any():
            fc[k] = (F[lab == k] * areas[lab == k, None]).sum(0) / areas[lab == k].sum()
lab = np.argmin(((F[:, None] - fc[None]) ** 2).sum(-1), axis=1)
cent = fc[:, :3].copy()

# majority filter over edge-neighbour faces
bm.faces.ensure_lookup_table()
for _ in range(SMOOTH):
    new = lab.copy()
    for f in bm.faces:
        votes = {}
        for e in f.edges:
            for g in e.link_faces:
                votes[lab[g.index]] = votes.get(lab[g.index], 0) + g.calc_area()
        new[f.index] = max(votes, key=votes.get)
    lab = new

# cluster colour: the `lift` luminance percentile of its members
lum = cols @ np.array([0.3, 0.59, 0.11])
for k in range(K):
    m = lab == k
    if m.any() and LIFT != 50:
        target = np.percentile(lum[m], LIFT)
        idx = np.where(m)[0]
        near = idx[np.argsort(np.abs(lum[idx] - target))[:max(3, len(idx) // 10)]]
        cent[k] = np.median(cols[near], axis=0)

# atlas: keep existing cells; a cell whose centre is pure white is free
atlas = load_rgb(atlas_path) if os.path.exists(atlas_path) else np.ones((N, N, 3), np.float32)
cells = {}
for i in range(GRID * GRID):
    cx, cy = i % GRID, i // GRID
    c = atlas[cy * CELL + CELL // 2, cx * CELL + CELL // 2]
    cells[i] = None if (c > 0.999).all() else c


def to_img(p):
    """model-space point -> concept pixel (x, y), same front projection as the sampling"""
    return (x0 + (p.x - lo[0]) / (hi[0] - lo[0]) * (x1 - x0), y0 + (hi[2] - p.z) / (hi[2] - lo[2]) * (y1 - y0))


decal_faces = {}
if DECAL:
    if DECAL == "face":
        # skin-coloured pixels in the top 45% of the silhouette, central band
        r_, g_, b_ = img[..., 0], img[..., 1], img[..., 2]
        skin = mask & (r_ > 0.8) & (r_ >= g_) & (g_ >= b_) & (r_ - b_ > 0.08) & (r_ - b_ < 0.45)
        yy, xx = np.mgrid[0:H, 0:Wd]
        cxm = (x0 + x1) / 2
        band = (yy < y0 + 0.45 * (y1 - y0)) & (np.abs(xx - cxm) < 0.22 * (x1 - x0))
        sy, sx = np.nonzero(skin & band)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from faceregion import face_box
        box = face_box(sy, sx, H)
        if box is None:
            raise SystemExit("DECAL: no face found in the concept; pass the region as x0,y0,x1,y1")
        fx0, fx1, fy0, fy1 = box
        wpad, hgt = 0.12 * (fx1 - fx0), fy1 - fy0
        dx0, dx1, dy0, dy1 = fx0 - wpad, fx1 + wpad, fy0 - 0.25 * hgt, fy1 + 0.05 * hgt
    else:
        dx0, dy0, dx1, dy1 = (float(v) for v in DECAL.split(","))
    # square it so the crop is not stretched
    side = max(dx1 - dx0, dy1 - dy0)
    mx, my = (dx0 + dx1) / 2, (dy0 + dy1) / 2
    dx0, dx1, dy0, dy1 = mx - side / 2, mx + side / 2, my - side / 2, my + side / 2
    print("DECAL region px=%d,%d,%d,%d" % (dx0, dy0, dx1, dy1), flush=True)

    B = DECAL_CELLS
    block = None
    for by in range(GRID - B, -1, -1):
        for bx in range(GRID - B, -1, -1):
            if all(cells[(by + j) * GRID + bx + i] is None for j in range(B) for i in range(B)):
                block = (bx, by)
                break
        if block:
            break
    if not block:
        raise SystemExit("ATLAS FULL: no free %dx%d block for the decal" % (B, B))
    bx, by = block
    S = B * CELL
    # bilinear resample of the crop (nearest made the glasses' thin lines stair-step)
    fy = np.clip(dy0 + (np.arange(S) + 0.5) / S * side - 0.5, 0, H - 1)
    fx = np.clip(dx0 + (np.arange(S) + 0.5) / S * side - 0.5, 0, Wd - 1)
    iy, ix = np.minimum(fy.astype(int), H - 2), np.minimum(fx.astype(int), Wd - 2)
    ty, tx = (fy - iy)[:, None, None], (fx - ix)[None, :, None]
    crop = ((img[iy][:, ix] * (1 - tx) + img[iy][:, ix + 1] * tx) * (1 - ty)
            + (img[iy + 1][:, ix] * (1 - tx) + img[iy + 1][:, ix + 1] * tx) * ty)
    crop = np.minimum(crop, 0.995)                    # never pure white: keeps the cells "used"
    atlas[by * CELL:by * CELL + S, bx * CELL:bx * CELL + S] = crop
    for j in range(B):
        for i in range(B):
            cells[(by + j) * GRID + bx + i] = crop[j * CELL + CELL // 2, i * CELL + CELL // 2]

    m = 1.0 / N   # one-pixel inset
    for f in bm.faces:
        if f.normal.y > -0.3:          # front = -Y in Blender (the concept's view)
            continue
        cx_, cy_ = to_img(f.calc_center_median())
        if not (dx0 <= cx_ <= dx1 and dy0 <= cy_ <= dy1):
            continue
        uvs = []
        for l in f.loops:
            px_, py_ = to_img(l.vert.co)
            rx = min(max((px_ - dx0) / side, 0.0), 1.0)
            ry = min(max((py_ - dy0) / side, 0.0), 1.0)
            U = (bx * CELL + rx * S) / N
            V = 1 - (by * CELL + ry * S) / N
            uvs.append((min(max(U, bx * CELL / N + m), (bx * CELL + S) / N - m),
                        min(max(V, 1 - (by * CELL + S) / N + m), 1 - by * CELL / N - m)))
        decal_faces[f.index] = uvs
    print("DECAL faces=%d block=%d,%d size=%dpx" % (len(decal_faces), bx, by, S), flush=True)
cell_of = {}
for k in range(K):
    if not (lab == k).any():
        continue
    best = min((i for i in cells if cells[i] is not None),
               key=lambda i: np.abs(cells[i] - cent[k]).max(), default=None)
    if best is not None and np.abs(cells[best] - cent[k]).max() < 0.03:
        cell_of[k] = best
        continue
    free = next((i for i in cells if cells[i] is None), None)
    if free is None:
        raise SystemExit("ATLAS FULL: no free cell left in " + atlas_path)
    cells[free] = cent[k]
    cell_of[k] = free
    cx, cy = free % GRID, free // GRID
    atlas[cy * CELL:(cy + 1) * CELL, cx * CELL:(cx + 1) * CELL] = cent[k]

im = bpy.data.images.new("colormap", N, N, alpha=False)
rgba = np.concatenate([atlas[::-1], np.ones((N, N, 1), np.float32)], axis=2)
im.pixels = rgba.ravel().tolist()
im.filepath_raw = atlas_path
im.file_format = "PNG"
im.save()
im.filepath = atlas_path

uv = bm.loops.layers.uv.verify()
for f, k in zip(bm.faces, lab):
    if f.index in decal_faces:
        for l, t in zip(f.loops, decal_faces[f.index]):
            l[uv].uv = t
        continue
    i = cell_of[k]
    u, v = ((i % GRID) + 0.5) / GRID, 1 - ((i // GRID) + 0.5) / GRID
    for l in f.loops:
        l[uv].uv = (u, v)
bm.to_mesh(me)
bm.free()
while len(me.uv_layers) > 1:
    me.uv_layers.remove(me.uv_layers[1])

mat = bpy.data.materials.new("colormap")
mat.use_nodes = True
nt = mat.node_tree
bsdf = nt.nodes["Principled BSDF"]
tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = im
tex.interpolation = "Closest"
nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
bsdf.inputs["Metallic"].default_value = 0.0
bsdf.inputs["Roughness"].default_value = 1.0
mat.use_backface_culling = True
me.materials.clear()
me.materials.append(mat)
for p in me.polygons:
    p.use_smooth = False
ob.name = me.name = name

for k in range(K):
    if k in cell_of:
        print("PALETTE cell=%d rgb=%s faces=%d" % (cell_of[k], np.round(cent[k], 2), (lab == k).sum()))
used = sum(1 for i in cells if cells[i] is not None)
print("FINAL tris=%d atlas_cells_used=%d/%d" % (len(me.polygons), used, GRID * GRID))
glb = os.path.join(out_dir, name + ".glb")
bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB",
                          export_yup=True, export_apply=True, export_normals=True,
                          export_materials="EXPORT", export_keep_originals=True)
# the exporter embeds the image AND writes its uri; keep only the uri
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from glb_external_tex import strip_embedded_images  # noqa: E402
strip_embedded_images(glb)
print("EXPORT", glb)
