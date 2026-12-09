"""Blender: rig a coloured humanoid with the template's skeleton and copy its clips.

The template is a GLB of the game's own rigged characters. Supported: Kenney's
mini-character rig (root, torso, head, arm-left, arm-right, leg-left, leg-right,
identity rest rotations, arms out in a T-pose). Other skeletons need their own
joint finder.

1. Joints are measured from the mesh (T-pose, facing +Z in glTF = -Y here):
     crotch   lowest height where the mesh crosses the centre line
     legs     centroid of each side below the crotch
     arms     axis of the outer quarter of the width; shoulder at `shoulder` x halfwidth
     neck     top of the arm tube
2. Bones are built exactly vertical with roll 0, so they export with identity
   rest rotations like the template (the clips' rotations then copy as is).
3. Weights by region, blended over a band at each joint:
     arm   = beyond the shoulder AND close to the arm axis (so hair hanging
             beside the body stays on the torso)
     leg   = below the crotch AND close to that leg's axis (so a skirt or long
             hair stays on the torso instead of tearing between the legs)
     head  = above the neck
     torso = the rest
4. Export (texture kept external), then gltf_anim copies every template clip.

Usage: blender --background --factory-startup --python rig.py --
       <in.glb> <template.glb> <out.glb> [shoulder=0.35] [blend=0.03]
"""
import os
import sys

import bmesh  # noqa: F401  (keeps parity with the other scripts' imports)
import bpy
import numpy as np
from mathutils import Vector

a = sys.argv[sys.argv.index("--") + 1:]
src, template, dst = (os.path.abspath(p) for p in a[:3])
SHOULDER = float(a[3]) if len(a) > 3 and a[3] else 0.35
BLEND = float(a[4]) if len(a) > 4 and a[4] else 0.03
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from glb_external_tex import strip_embedded_images  # noqa: E402
from gltf_anim import copy_animations, read_glb  # noqa: E402

KENNEY = ["root", "torso", "head", "arm-left", "arm-right", "leg-left", "leg-right"]
tj, _ = read_glb(template)
names = {n.get("name") for n in tj["nodes"]}
missing = [n for n in KENNEY if n not in names]
if missing:
    raise SystemExit("TEMPLATE: not a Kenney mini-character rig, missing bones %s" % missing)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
ob = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
for o in list(bpy.context.scene.objects):
    if o is not ob:
        bpy.data.objects.remove(o)
ob.parent = None
ob.data.transform(ob.matrix_world)
ob.matrix_world.identity()
me = ob.data
name = ob.name

V = np.array([v.co[:] for v in me.vertices], np.float64)
x, y, z = V[:, 0], V[:, 1], V[:, 2]
H = z.max()
half_w = np.abs(x).max()


def smooth(e0, e1, t):
    u = np.clip((t - e0) / (e1 - e0), 0.0, 1.0)
    return u * u * (3 - 2 * u)


# --- joints -----------------------------------------------------------------
crotch = None
for zz in np.arange(0.05 * H, 0.6 * H, 0.005 * H):
    if ((np.abs(z - zz) < 0.01 * H) & (np.abs(x) < 0.02 * half_w)).sum() >= 3:
        crotch = zz
        break
if crotch is None:
    raise SystemExit("JOINTS: no crotch found (legs fused?)")

legs = {}
for side, sgn in (("leg-left", 1), ("leg-right", -1)):
    m = (z < 0.8 * crotch) & (np.sign(x) == sgn)
    cx, cy = x[m].mean(), y[m].mean()
    r = np.percentile(np.hypot(x[m] - cx, y[m] - cy), 95)
    legs[side] = (cx, cy, r)

outer = np.abs(x) > 0.75 * half_w
arm_y, arm_z = np.median(y[outer]), np.median(z[outer])
arm_r = np.percentile(np.hypot(y[outer] - arm_y, z[outer] - arm_z), 95)
shoulder_x = SHOULDER * half_w
neck = arm_z + arm_r
print("JOINTS height=%.3f crotch=%.3f arm_z=%.3f arm_r=%.3f shoulder_x=%.3f neck=%.3f legs=%s" % (
    H, crotch, arm_z, arm_r, shoulder_x, neck,
    {k: tuple(round(float(v), 3) for v in t) for k, t in legs.items()}), flush=True)

# --- armature: every bone vertical, roll 0 -> identity rest rotation in glTF ---
arm_ob = bpy.data.objects.new(name + "-rig", bpy.data.armatures.new(name + "-rig"))
bpy.context.scene.collection.objects.link(arm_ob)
bpy.context.view_layer.objects.active = arm_ob
bpy.ops.object.mode_set(mode="EDIT")
eb = arm_ob.data.edit_bones
heads = {
    "root": (0, 0, 0),
    "torso": (0, (legs["leg-left"][1] + legs["leg-right"][1]) / 2, crotch),
    "head": (0, arm_y, neck),
    "arm-left": (shoulder_x, arm_y, arm_z),
    "arm-right": (-shoulder_x, arm_y, arm_z),
    "leg-left": (legs["leg-left"][0], legs["leg-left"][1], crotch),
    "leg-right": (legs["leg-right"][0], legs["leg-right"][1], crotch),
}
parent = {"torso": "root", "leg-left": "root", "leg-right": "root",
          "head": "torso", "arm-left": "torso", "arm-right": "torso"}
for n in KENNEY:
    b = eb.new(n)
    b.head = Vector(heads[n])
    b.tail = Vector(heads[n]) + Vector((0, 0, 0.1 * H))
    b.roll = 0.0
for n, p in parent.items():
    eb[n].parent = eb[p]
bpy.ops.object.mode_set(mode="OBJECT")

# --- weights ----------------------------------------------------------------
bw = BLEND * H
w = {}
w["arm-left"] = smooth(shoulder_x - bw, shoulder_x + bw, x) * smooth(1.8 * arm_r, 1.3 * arm_r, np.hypot(y - arm_y, z - arm_z))
w["arm-right"] = smooth(shoulder_x - bw, shoulder_x + bw, -x) * smooth(1.8 * arm_r, 1.3 * arm_r, np.hypot(y - arm_y, z - arm_z))
for side in ("leg-left", "leg-right"):
    cx, cy, r = legs[side]
    w[side] = smooth(crotch + bw, crotch - bw, z) * smooth(1.6 * r, 1.2 * r, np.hypot(x - cx, y - cy))
arms = np.maximum(w["arm-left"], w["arm-right"])
w["head"] = smooth(neck - bw, neck + bw, z) * (1 - arms)
w["torso"] = np.clip(1 - arms - w["leg-left"] - w["leg-right"] - w["head"], 0, 1)
total = sum(w.values())
total[total == 0] = 1
for n in w:
    w[n] = w[n] / total
for n in KENNEY:
    g = ob.vertex_groups.new(name=n)
    if n in w:
        for i in np.nonzero(w[n] > 1e-3)[0]:
            g.add([int(i)], float(w[n][i]), "REPLACE")
print("WEIGHTS " + " ".join("%s=%d" % (n, int((w[n] > 0.5).sum())) for n in w), flush=True)

ob.parent = arm_ob
mod = ob.modifiers.new("Armature", "ARMATURE")
mod.object = arm_ob

os.makedirs(os.path.dirname(dst), exist_ok=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", export_yup=True, export_apply=False,
                          export_normals=True, export_materials="EXPORT", export_keep_originals=True,
                          export_skins=True, export_animations=False)
strip_embedded_images(dst)
clips, skipped, scale = copy_animations(dst, template)
print("CLIPS %d scale=%.3f skipped_nodes=%s names=%s" % (len(clips), scale, skipped, ",".join(clips)), flush=True)
print("EXPORT", dst, flush=True)
