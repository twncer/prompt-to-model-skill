"""Blender: contact sheet of a rigged GLB's clips, one row per clip.

Each row shows `frames` evenly spaced poses of one clip from a 3/4 front view,
textured. Used to check a rig before it goes into the game.

Usage: blender --background --factory-startup --python render_clips.py --
       <in.glb> <out.png> [clips=idle,walk,die,attack-melee-right,attack-melee-left,holding-both-shoot]
       [frames=4] [size=260] [view=three4|side|back]

With a humanoid rig (hair_03 bone) it also prints, per clip, the range of the hair
tip's angle from vertical over the whole clip: HAIR <clip> tip=min..max deg.
"""
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

a = sys.argv[sys.argv.index("--") + 1:]
src, dst = os.path.abspath(a[0]), os.path.abspath(a[1])
clips = (a[2] if len(a) > 2 and a[2] else "idle,walk,die,attack-melee-right,attack-melee-left,holding-both-shoot").split(",")
NF = int(a[3]) if len(a) > 3 and a[3] else 4
SIZE = int(a[4]) if len(a) > 4 and a[4] else 260
VIEW = a[5] if len(a) > 5 and a[5] else "three4"

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
scene = bpy.context.scene
arm = next(o for o in scene.objects if o.type == "ARMATURE")
# skinned meshes, plus meshes parented to a bone (a weapon from `attach`)
meshes = [o for o in scene.objects if o.type == "MESH" and (o.find_armature() is arm
                                                            or (o.parent is arm and o.parent_type == "BONE"))]
for o in list(scene.objects):
    if o.type == "MESH" and o not in meshes:
        o.hide_render = True          # the importer's bone-shape helpers

scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE"
scene.render.resolution_x = scene.render.resolution_y = SIZE
scene.world = bpy.data.worlds.new("w")
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
cam.data.type = "ORTHO"
scene.collection.objects.link(cam)
scene.camera = cam

# frame the rest pose generously: clips reach outside it (die lies down)
pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
lo = Vector([min(p[i] for p in pts) for i in range(3)])
hi = Vector([max(p[i] for p in pts) for i in range(3)])
H = hi.z - lo.z
center = Vector((0, 0, lo.z + 0.45 * H))
cam.data.ortho_scale = 1.6 * H
az, el = {"three4": (30, 15), "side": (90, 0), "back": (180, 10)}[VIEW]
az, el = math.radians(az), math.radians(el)
cam.location = center + 4 * H * Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()

acts = {act.name: act for act in bpy.data.actions}
rows, found = [], []
tmp = os.path.splitext(dst)[0] + "_tmp.png"
for clip in clips:
    act = next((v for k, v in acts.items() if k == clip or k.startswith(clip + "_") or k.split("|")[-1] == clip), None)
    if act is None:
        print("CLIPS missing", clip, flush=True)
        continue
    found.append(clip)
    # bones a clip does not key keep the previous clip's pose in Blender
    # (three.js restores them); start every clip from the rest pose
    for pb in arm.pose.bones:
        pb.location = (0, 0, 0)
        pb.rotation_quaternion = (1, 0, 0, 0)
        pb.rotation_euler = (0, 0, 0)
        pb.scale = (1, 1, 1)
    arm.animation_data_create()
    arm.animation_data.action = act
    if hasattr(arm.animation_data, "action_slot") and getattr(act, "slots", None):
        arm.animation_data.action_slot = act.slots[0]
    f0, f1 = act.frame_range
    if "hair_03" in arm.pose.bones:
        tip = []
        for fr in range(int(f0), int(f1) + 1):
            scene.frame_set(fr)
            pb = arm.pose.bones["hair_03"]
            d = (arm.matrix_world @ pb.tail) - (arm.matrix_world @ pb.head)
            tip.append(math.degrees(d.angle(Vector((0, 0, -1)))))
        print(f"HAIR {clip} tip={min(tip):.0f}..{max(tip):.0f} deg", flush=True)
        if os.environ.get("HAIR_DEBUG"): print("HAIRSERIES", clip, [round(x) for x in tip], flush=True)
    row = []
    for t in np.linspace(f0, f1, NF):
        scene.frame_set(int(round(t)))
        scene.render.filepath = tmp
        bpy.ops.render.render(write_still=True)
        im = bpy.data.images.load(tmp)
        row.append(np.array(im.pixels[:], np.float32).reshape(SIZE, SIZE, 4))
        bpy.data.images.remove(im)
    rows.append(np.concatenate(row, axis=1))
os.remove(tmp)
sheet = np.concatenate(rows[::-1], axis=0)       # Blender pixels start at the bottom
img = bpy.data.images.new("sheet", sheet.shape[1], sheet.shape[0])
img.pixels = sheet.ravel().tolist()
img.filepath_raw = dst
img.file_format = "PNG"
img.save()
print("RENDER", dst, "rows=" + ",".join(found), flush=True)
