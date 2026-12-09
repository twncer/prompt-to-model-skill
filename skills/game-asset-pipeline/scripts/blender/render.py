"""Blender: import a GLB, print stats, render front / iso / top views into one PNG.

Usage: blender --background --factory-startup --python render.py -- <in.glb> <out.png> [texture]
Pass "texture" as the third argument to show the base-colour texture
(otherwise the mesh renders grey, to judge the shape).

STAT lines: tris, size, min_z, materials, and open (non-manifold) edges counted
after welding, since flat-shaded exports split every vertex.
"""
import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector

a = sys.argv[sys.argv.index("--") + 1:]
src, dst = os.path.abspath(a[0]), os.path.abspath(a[1])
textured = "texture" in a[2:]
head = "head" in a[2:]   # close-up of the top third, front + 3/4 views
backbase = "backbase" in a[2:]   # one 1024² back view on white: base image for a back-view concept

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if any(o.type == "ARMATURE" for o in bpy.context.scene.objects):
    # rigged file: the importer adds bone-shape helper meshes; only skinned meshes count
    for o in meshes:
        if not o.find_armature():
            bpy.data.objects.remove(o)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]

tris = open_edges = 0
mats = set()
for o in meshes:
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5)
    tris += sum(len(f.verts) - 2 for f in bm.faces)
    open_edges += sum(1 for e in bm.edges if not e.is_manifold)
    mats.update(m.name for m in o.data.materials if m)
    bm.free()

pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
size = hi - lo
center = (hi + lo) / 2
# Blender z-up here; glTF/three.js y-up: size reported as (x, y=height, z=depth)
print(f"STAT meshes={len(meshes)} tris={tris} open_edges={open_edges} materials={len(mats)} "
      f"size_xyz={size.x:.3f},{size.z:.3f},{size.y:.3f} min_y={lo.z:.3f} "
      f"center_xz={center.x:.3f},{-center.y:.3f}", flush=True)

if src.lower().endswith(".glb"):
    import json
    import struct
    raw = open(src, "rb").read()
    gj = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
    for im in gj.get("images", []):
        where = im.get("uri") or "embedded"
        ok = (not im.get("uri")) or os.path.isfile(os.path.join(os.path.dirname(src), im["uri"]))
        print(f"STAT texture={where} {'found' if ok else 'MISSING'}", flush=True)

scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE" if textured else "MATERIAL"
scene.display.shading.show_cavity = True
scene.render.resolution_x = scene.render.resolution_y = 600
scene.world = bpy.data.worlds.new("w")
if backbase:
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.world.color = (1.0, 1.0, 1.0)
    scene.view_settings.view_transform = "Standard"
    # light base: img2img keeps the base's values, so a grey base gives grey hair
    scene.display.shading.color_type = "SINGLE"
    scene.display.shading.single_color = (0.93, 0.93, 0.93)

cam_data = bpy.data.cameras.new("cam")
cam_data.type = "ORTHO"
cam_data.ortho_scale = max(size) * 1.3
if head:
    hz = size.z * 0.36
    center = Vector((center.x, center.y, hi.z - hz / 2))
    cam_data.ortho_scale = hz * 1.15
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam

base, ext = os.path.splitext(dst)
paths = []
# front = looking at the model's face (+Z in glTF = -Y in Blender)
views = (("back", 180, 0),) if backbase else (("front", 0, 0), ("three4", 35, 10), ("back", 180, 0)) if head else (("front", 0, 0), ("iso", 45, 30), ("back", 180, 10), ("top", 0, 89))
for name, az, el in views:
    r = max(size) * 3
    az_r, el_r = math.radians(az), math.radians(el)
    cam.location = center + Vector((r * math.sin(az_r) * math.cos(el_r), -r * math.cos(az_r) * math.cos(el_r),
                                    r * math.sin(el_r)))
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    p = f"{base}_{name}{ext}"
    scene.render.filepath = p
    bpy.ops.render.render(write_still=True)
    paths.append(p)

imgs = [bpy.data.images.load(p) for p in paths]
w, h = imgs[0].size
sheet = bpy.data.images.new("sheet", w * len(imgs), h)
px = [0.0] * (w * len(imgs) * h * 4)
for i, im in enumerate(imgs):
    src_px = list(im.pixels)
    for y in range(h):
        start = (y * w * len(imgs) + i * w) * 4
        px[start:start + w * 4] = src_px[y * w * 4:(y + 1) * w * 4]
sheet.pixels = px
sheet.filepath_raw = dst
sheet.file_format = "PNG"
sheet.save()
for p in paths:
    os.remove(p)
print("RENDER", dst, flush=True)
