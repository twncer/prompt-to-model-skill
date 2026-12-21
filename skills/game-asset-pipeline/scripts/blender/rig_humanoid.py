"""Blender: full humanoid rig + retargeted mocap-style clips + baked hair/skirt sway.

Input is a coloured, T-posed humanoid (one mesh, one material, external atlas).
The skeleton is the Universal Animation Library (Quaternius, CC0) body without
fingers, plus spring chains for hair and skirt:

  root > pelvis > spine_01 > spine_02 > spine_03 > neck_01 > Head > hair_*
                                               > clavicle_* > upperarm_* > lowerarm_* > hand_*
                > thigh_* > calf_* > foot_* > ball_*
                > skirt_f / skirt_b / skirt_l / skirt_r

1. Source: every clip of the UAL GLB is sampled at `fps`. For each body bone
   the *world-space rotation change* from the source T-pose (A_TPose) is
   recorded, plus the pelvis offset.
2. Target: joints are measured from the mesh (same measurements as rig.py),
   bones are built, the body is skinned with Blender's automatic (heat) weights,
   then hair and skirt regions are re-weighted to their own bones.
3. Retarget: target bone world rotation = source change x target rest; the
   positions follow the target's own bone lengths, the pelvis offset is scaled
   by the hip-height ratio. Mirrored clips swap left and right.
4. Hair and skirt: a damped spring per chain bone follows the animated parent
   with lag and overshoot, clamped to a max angle so it never folds into the
   body. Looping clips are simulated twice and the second pass is kept, so the
   loop seam does not jump.
5. Export the skinned mesh, then write every clip straight into the glTF:
   node TRS from the deformation (independent of how the exporter orients
   bones), LINEAR keys at `fps`.

Usage: blender --background --factory-startup --python rig_humanoid.py --
       <in.glb> <ual.glb> <out.glb> <clips.json> [fps=30] [shoulder=0.22] [hair_max_x=0.2] [fill_nearest=1]
  shoulder     shoulder joint x as a fraction of the half width (arm tip to tip / 2). Too far out
               and the T-posed upper arm stays with the clavicle: "wings" when the arms drop.
  hair_max_x   the "hair hangs behind the body" region only reaches this fraction of the half
               width; without it the back of T-posed arms counts as hair. 0 = no limit.
  fill_nearest 1: vertices the heat solve leaves unweighted copy their nearest weighted vertex
               (0: they go to spine_02 and stretch into spikes when the hands move).
clips.json: [{"name": "walk", "src": "Jog_Fwd_Loop", "loop": true, "mirror": false}, ...]
"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

a = sys.argv[sys.argv.index("--") + 1:]
src_glb, ual_glb, dst = (os.path.abspath(p) for p in a[:3])
CLIPS = json.load(open(a[3], encoding="utf-8"))
FPS = int(a[4]) if len(a) > 4 and a[4] else 30
SHOULDER = float(a[5]) if len(a) > 5 and a[5] != "" else 0.22
HAIR_MAX_X = float(a[6]) if len(a) > 6 and a[6] != "" else 0.2
FILL_NEAREST = (a[7] not in ("0", "false", "False")) if len(a) > 7 and a[7] != "" else True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from glb_external_tex import strip_embedded_images  # noqa: E402
from gltf_anim import add_accessor, read_glb, write_glb  # noqa: E402

BODY = ["pelvis", "spine_01", "spine_02", "spine_03", "neck_01", "Head",
        "clavicle_l", "upperarm_l", "lowerarm_l", "hand_l", "clavicle_r", "upperarm_r", "lowerarm_r", "hand_r",
        "thigh_l", "calf_l", "foot_l", "ball_l", "thigh_r", "calf_r", "foot_r", "ball_r"]
PARENT = {"pelvis": "root", "spine_01": "pelvis", "spine_02": "spine_01", "spine_03": "spine_02",
          "neck_01": "spine_03", "Head": "neck_01",
          "clavicle_l": "spine_03", "upperarm_l": "clavicle_l", "lowerarm_l": "upperarm_l", "hand_l": "lowerarm_l",
          "clavicle_r": "spine_03", "upperarm_r": "clavicle_r", "lowerarm_r": "upperarm_r", "hand_r": "lowerarm_r",
          "thigh_l": "pelvis", "calf_l": "thigh_l", "foot_l": "calf_l", "ball_l": "foot_l",
          "thigh_r": "pelvis", "calf_r": "thigh_r", "foot_r": "calf_r", "ball_r": "foot_r",
          "hair_01": "Head", "hair_02": "hair_01", "hair_03": "hair_02",
          "hairL_01": "Head", "hairL_02": "hairL_01", "hairR_01": "Head", "hairR_02": "hairR_01",
          "skirt_f": "pelvis", "skirt_b": "pelvis", "skirt_l": "pelvis", "skirt_r": "pelvis"}
SPRING = {  # bone: (stiffness, damping, max angle deg, gravity, hang)
    # hang: how much the rest direction (hanging down) wins over following the
    # parent - hair stays down along the back when the body leans or turns
    "hair_01": (0.22, 0.20, 15, 1.0, 0.35), "hair_02": (0.18, 0.20, 20, 1.0, 0.5), "hair_03": (0.14, 0.20, 25, 1.0, 0.6),
    "hairL_01": (0.25, 0.22, 12, 1.0, 0.3), "hairL_02": (0.2, 0.22, 18, 1.0, 0.5),
    "hairR_01": (0.25, 0.22, 12, 1.0, 0.3), "hairR_02": (0.2, 0.22, 18, 1.0, 0.5),
    "skirt_f": (0.3, 0.3, 18, 0.5, 0.2), "skirt_b": (0.3, 0.3, 18, 0.5, 0.2),
    "skirt_l": (0.3, 0.3, 18, 0.5, 0.2), "skirt_r": (0.3, 0.3, 18, 0.5, 0.2),
}
ALL = ["root"] + BODY + list(SPRING)


def mirror_name(n):
    return n[:-2] + ("_r" if n.endswith("_l") else "_l") if n.endswith(("_l", "_r")) else n


# --------------------------------------------------------------------------
# 1. source: world rotation change from the T-pose, per clip and frame
# --------------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=ual_glb)
sc = bpy.context.scene
sarm = next(o for o in sc.objects if o.type == "ARMATURE")
sfps = sc.render.fps / sc.render.fps_base
acts = {x.name: x for x in bpy.data.actions}


def use_action(name):
    act = acts.get(name) or next((v for k, v in acts.items() if k.startswith(name)), None)
    if act is None:
        raise SystemExit("UAL: no clip named %s" % name)
    sarm.animation_data_create()
    sarm.animation_data.action = act
    if hasattr(sarm.animation_data, "action_slot") and getattr(act, "slots", None):
        sarm.animation_data.action_slot = act.slots[0]
    return act


def sample(t_frame):
    sc.frame_set(int(math.floor(t_frame)), subframe=t_frame - math.floor(t_frame))
    out = {}
    for b in BODY:
        m = sarm.matrix_world @ sarm.pose.bones[b].matrix
        out[b] = (m.to_3x3().normalized(), m.translation.copy())
    return out


use_action("A_TPose")
ref = sample(0.0)
up = ref["upperarm_l"][0].col[1]
if abs(up.x) < 0.9:
    raise SystemExit("UAL: A_TPose is not a T-pose (upperarm_l dir %s)" % tuple(up))
src_hip = ref["pelvis"][1].z
src = {}
for c in CLIPS:
    act = use_action(c["src"])
    f0, f1 = act.frame_range
    n = max(2, int(round((f1 - f0) / sfps * FPS)) + 1)
    frames = []
    for i in range(n):
        s = sample(f0 + (f1 - f0) * i / (n - 1))
        fr = {}
        for b in BODY:
            sb = mirror_name(b) if c.get("mirror") else b
            D = s[sb][0] @ ref[sb][0].transposed()
            if c.get("mirror"):
                Mx = Matrix.Diagonal((-1, 1, 1))
                D = Mx @ D @ Mx
            fr[b] = D
        dp = s["pelvis"][1] - ref["pelvis"][1]
        if c.get("mirror"):
            dp.x = -dp.x
        fr["_dp"] = dp
        frames.append(fr)
    src[c["name"]] = frames
    print("SOURCE %s <- %s%s frames=%d" % (c["name"], c["src"], " (mirrored)" if c.get("mirror") else "", n), flush=True)

# --------------------------------------------------------------------------
# 2. target: measure, build bones, weights
# --------------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src_glb)
sc = bpy.context.scene
ob = next(o for o in sc.objects if o.type == "MESH")
for o in list(sc.objects):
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

crotch = None
for zz in np.arange(0.05 * H, 0.6 * H, 0.005 * H):
    if ((np.abs(z - zz) < 0.01 * H) & (np.abs(x) < 0.02 * half_w)).sum() >= 3:
        crotch = zz
        break
if crotch is None:
    raise SystemExit("JOINTS: no crotch found (legs fused?)")
legs = {}
for side, sgn in (("l", 1), ("r", -1)):
    m = (z < 0.8 * crotch) & (np.sign(x) == sgn)
    legs[side] = (x[m].mean(), y[m].mean(), np.percentile(np.hypot(x[m] - x[m].mean(), y[m] - y[m].mean()), 95))
outer = np.abs(x) > 0.75 * half_w
arm_y, arm_z = np.median(y[outer]), np.median(z[outer])
arm_r = np.percentile(np.hypot(y[outer] - arm_y, z[outer] - arm_z), 95)
shoulder_x = SHOULDER * half_w
neck = arm_z + arm_r
hip_z = crotch + 0.04 * H
body_y = (legs["l"][1] + legs["r"][1]) / 2
ankle_z = 0.35 * crotch
knee_z = (hip_z + ankle_z) / 2
tip_x = half_w
wrist_x = tip_x - 0.22 * (tip_x - shoulder_x)
elbow_x = (shoulder_x + wrist_x) / 2
toe_y = {s: y[(z < 0.05 * H) & (np.sign(x) == sg)].min() for s, sg in (("l", 1), ("r", -1))}
print("JOINTS height=%.3f crotch=%.3f hip=%.3f knee=%.3f ankle=%.3f arm_z=%.3f shoulder_x=%.3f elbow_x=%.3f "
      "wrist_x=%.3f neck=%.3f body_y=%.3f arm_y=%.3f" % (H, crotch, hip_z, knee_z, ankle_z, arm_z, shoulder_x,
                                                        elbow_x, wrist_x, neck, body_y, arm_y), flush=True)

# hair: the back sheet hangs behind the body; side strands hang beside it
back_y = np.percentile(y[(z > hip_z) & (z < arm_z - arm_r) & (np.abs(x) < 0.05 * half_w)], 90)
body_back = body_y + 0.6 * (back_y - body_y)
hair_bottom = max(crotch, z[(y > body_back) & (z < arm_z)].min()) if ((y > body_back) & (z < arm_z)).any() else crotch
side_x = 0.42 * half_w
print("HAIR back_y=%.3f split_y=%.3f bottom=%.3f side_x=%.3f" % (back_y, body_back, hair_bottom, side_x), flush=True)


def lerp(p, q, t):
    return Vector(p).lerp(Vector(q), t)


sp = lambda t: (0, body_y + (arm_y - body_y) * t, hip_z + (arm_z - hip_z) * t)  # noqa: E731
heads = {
    "root": (0, 0, 0), "pelvis": (0, body_y, hip_z),
    "spine_01": sp(0.25), "spine_02": sp(0.5), "spine_03": sp(0.75),
    "neck_01": (0, arm_y, arm_z + 0.25 * arm_r), "Head": (0, arm_y, neck),
}
tails = {"root": (0, 0.05 * H, 0), "pelvis": heads["spine_01"], "spine_01": heads["spine_02"],
         "spine_02": heads["spine_03"], "spine_03": heads["neck_01"], "neck_01": heads["Head"],
         "Head": (0, arm_y, H)}
for s, sg in (("l", 1), ("r", -1)):
    lx, ly, _ = legs[s]
    heads.update({f"clavicle_{s}": (sg * 0.25 * shoulder_x, arm_y, arm_z), f"upperarm_{s}": (sg * shoulder_x, arm_y, arm_z),
                  f"lowerarm_{s}": (sg * elbow_x, arm_y, arm_z), f"hand_{s}": (sg * wrist_x, arm_y, arm_z),
                  f"thigh_{s}": (lx, ly, hip_z), f"calf_{s}": (lx, ly, knee_z), f"foot_{s}": (lx, ly, ankle_z),
                  f"ball_{s}": (lx, (ly + toe_y[s]) / 2, 0.02 * H)})
    tails.update({f"clavicle_{s}": heads[f"upperarm_{s}"], f"upperarm_{s}": heads[f"lowerarm_{s}"],
                  f"lowerarm_{s}": heads[f"hand_{s}"], f"hand_{s}": (sg * tip_x, arm_y, arm_z),
                  f"thigh_{s}": heads[f"calf_{s}"], f"calf_{s}": heads[f"foot_{s}"], f"foot_{s}": heads[f"ball_{s}"],
                  f"ball_{s}": (lx, toe_y[s], 0.02 * H)})
hb = [(0, body_back + 0.3 * (back_y - body_back), neck + 0.02 * H)]
for t in (1 / 3, 2 / 3, 1.0):
    hb.append((0, back_y, neck + (hair_bottom - neck) * t))
for i in range(3):
    heads[f"hair_0{i + 1}"], tails[f"hair_0{i + 1}"] = hb[i], hb[i + 1]
for s, sg in (("L", 1), ("R", -1)):
    sy = (body_y + body_back) / 2
    p0, p1, p2 = (sg * side_x, sy, neck + 0.04 * H), (sg * side_x * 1.05, sy, (neck + hair_bottom) / 2), \
        (sg * side_x * 1.1, sy, hair_bottom + 0.04 * H)
    heads[f"hair{s}_01"], tails[f"hair{s}_01"] = p0, p1
    heads[f"hair{s}_02"], tails[f"hair{s}_02"] = p1, p2
skirt_top, skirt_bot = hip_z + 0.06 * H, crotch - 0.03 * H
skirt_r = 0.9 * (abs(legs["l"][0]) + legs["l"][2])
for nm, (dx, dy) in {"skirt_f": (0, -1), "skirt_b": (0, 1), "skirt_l": (1, 0), "skirt_r": (-1, 0)}.items():
    heads[nm] = (dx * 0.5 * skirt_r, body_y + dy * 0.5 * skirt_r, skirt_top)
    tails[nm] = (dx * skirt_r, body_y + dy * skirt_r, skirt_bot)

arm_ob = bpy.data.objects.new(name + "-rig", bpy.data.armatures.new(name + "-rig"))
sc.collection.objects.link(arm_ob)
bpy.context.view_layer.objects.active = arm_ob
bpy.ops.object.mode_set(mode="EDIT")
eb = arm_ob.data.edit_bones
for n in ALL:
    b = eb.new(n)
    b.head, b.tail = Vector(heads[n]), Vector(tails[n])
    if (b.tail - b.head).length < 1e-4:
        b.tail = b.head + Vector((0, 0, 0.03 * H))
for n in ALL:
    if n in PARENT:
        eb[n].parent = eb[PARENT[n]]
        eb[n].use_connect = False
bpy.ops.object.mode_set(mode="OBJECT")
for b in arm_ob.data.bones:
    b.use_deform = b.name in BODY            # heat weights for the body only

# Heat weights do not solve on a decimated mesh (thin triangles). Solve them on a
# dense voxel-remeshed proxy, 10x larger (the solver also fails on small models),
# then transfer to the real mesh by nearest surface.
proxy = ob.copy()
proxy.data = ob.data.copy()
sc.collection.objects.link(proxy)
rm = proxy.modifiers.new("remesh", "REMESH")
rm.mode = "VOXEL"
rm.voxel_size = 0.008 * H
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = proxy
proxy.select_set(True)
bpy.ops.object.modifier_apply(modifier="remesh")
proxy.scale = arm_ob.scale = (10, 10, 10)
bpy.context.view_layer.update()
bpy.ops.object.select_all(action="DESELECT")
proxy.select_set(True)
arm_ob.select_set(True)
bpy.context.view_layer.objects.active = arm_ob
bpy.ops.object.parent_set(type="ARMATURE_AUTO")
proxy.scale = arm_ob.scale = (1, 1, 1)
proxy.parent = None
proxy.matrix_world.identity()
bpy.context.view_layer.update()
print("WEIGHTS proxy verts=%d groups=%d" % (len(proxy.data.vertices), len(proxy.vertex_groups)), flush=True)
for g in proxy.vertex_groups:
    ob.vertex_groups.new(name=g.name)
dtm = ob.modifiers.new("dt", "DATA_TRANSFER")
dtm.object = proxy
dtm.use_vert_data = True
dtm.data_types_verts = {"VGROUP_WEIGHTS"}
dtm.vert_mapping = "POLYINTERP_NEAREST"
dtm.layers_vgroup_select_src = "ALL"
dtm.layers_vgroup_select_dst = "NAME"
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = ob
ob.select_set(True)
bpy.ops.object.modifier_apply(modifier="dt")
bpy.data.objects.remove(proxy)
for b in arm_ob.data.bones:
    b.use_deform = b.name != "root"

# weights as an array, then region overrides
gi = {g.name: g.index for g in ob.vertex_groups}
W = np.zeros((len(me.vertices), len(ALL)))
col = {n: i for i, n in enumerate(ALL)}
inv = {g.index: g.name for g in ob.vertex_groups}
for v in me.vertices:
    for g in v.groups:
        n = inv[g.group]
        if n in col:
            W[v.index, col[n]] = g.weight
empty = W.sum(1) < 1e-6
print("WEIGHTS heat_unweighted=%d" % empty.sum(), flush=True)
if FILL_NEAREST and empty.any() and (~empty).any():
    # small islands the heat solve missed: copy the nearest weighted vertex, so they move with it
    from mathutils.kdtree import KDTree
    ok = np.nonzero(~empty)[0]
    kd = KDTree(len(ok))
    for k, i in enumerate(ok):
        kd.insert(me.vertices[i].co, k)
    kd.balance()
    for i in np.nonzero(empty)[0]:
        W[i] = W[ok[kd.find(me.vertices[i].co)[1]]]
else:
    W[empty, col["spine_02"]] = 1.0


def smooth(e0, e1, t):
    u = np.clip((t - e0) / (e1 - e0), 0.0, 1.0)
    return u * u * (3 - 2 * u)


def chain_weights(zv, joints):
    """split a hanging strand between bones by height; joints = [(bone, z_top, z_bottom), ...]"""
    out = np.zeros((len(zv), len(joints)))
    for k, (_, zt, zb) in enumerate(joints):
        mid = (zt + zb) / 2
        span = max(zt - zb, 1e-3)
        out[:, k] = np.clip(1 - np.abs(zv - mid) / span, 0, 1)
    out[zv >= joints[0][1], 0] = 1
    out[zv <= joints[-1][2], -1] = 1
    return out / np.maximum(out.sum(1, keepdims=True), 1e-6)


bw = 0.04 * H
below_neck = smooth(neck + bw, neck - bw, z)                 # 1 under the head
behind = smooth(body_back - 0.02 * H, body_back + 0.02 * H, y)
if HAIR_MAX_X > 0:                                           # keep the backs of the arms out of the hair
    behind = behind * smooth(HAIR_MAX_X * half_w, 0.8 * HAIR_MAX_X * half_w, np.abs(x))
beside = smooth(side_x - 0.03 * H, side_x + 0.03 * H, np.abs(x)) * smooth(arm_z - arm_r, arm_z - 2 * arm_r, z)
hair_w = np.clip(np.maximum(behind, beside) * below_neck * (z > hair_bottom - 0.03 * H), 0, 1)
back_part = behind >= beside
chain = [(f"hair_0{i + 1}", hb[i][2], hb[i + 1][2]) for i in range(3)]
cw = chain_weights(z, chain)
sideL = [("hairL_01", heads["hairL_01"][2], heads["hairL_02"][2]), ("hairL_02", heads["hairL_02"][2], tails["hairL_02"][2])]
sw = chain_weights(z, sideL)
for i in np.nonzero(hair_w > 1e-3)[0]:
    W[i] *= 1 - hair_w[i]
    if back_part[i]:
        for k, (bn, _, _) in enumerate(chain):
            W[i, col[bn]] += hair_w[i] * cw[i, k]
    else:
        s = "L" if x[i] > 0 else "R"
        for k in range(2):
            W[i, col[f"hair{s}_0{k + 1}"]] += hair_w[i] * sw[i, k]

# skirt: the ring between the hips and the hem, outside the legs' cores
leg_core = np.zeros(len(z), bool)
for s in ("l", "r"):
    lx, ly, lr = legs[s]
    leg_core |= np.hypot(x - lx, y - ly) < 0.9 * lr
skirt_w = smooth(skirt_top, skirt_top - 0.05 * H, z) * (z > skirt_bot - 0.03 * H) * ~leg_core * (1 - hair_w)
ang = np.arctan2(x, -(y - body_y))           # 0 = front, +90 = left
dirs = {"skirt_f": 0, "skirt_l": 90, "skirt_b": 180, "skirt_r": -90}
for i in np.nonzero(skirt_w > 1e-3)[0]:
    W[i] *= 1 - skirt_w[i]
    wsum = 0
    tmp = {}
    for nm, d in dirs.items():
        diff = abs((math.degrees(ang[i]) - d + 180) % 360 - 180)
        tmp[nm] = max(0.0, 1 - diff / 90)
        wsum += tmp[nm]
    for nm in tmp:
        W[i, col[nm]] += skirt_w[i] * tmp[nm] / wsum

# keep the 4 largest, normalise, write back
for i in range(len(W)):
    row = W[i]
    if (row > 0).sum() > 4:
        row[np.argsort(row)[:-4]] = 0
    W[i] = row / row.sum()
for g in list(ob.vertex_groups):
    ob.vertex_groups.remove(g)
for n in ALL:
    g = ob.vertex_groups.new(name=n)
    for i in np.nonzero(W[:, col[n]] > 1e-3)[0]:
        g.add([int(i)], float(W[i, col[n]]), "REPLACE")
ob.parent = arm_ob
ob.matrix_parent_inverse.identity()
ob.modifiers.new("Armature", "ARMATURE").object = arm_ob
dom = np.argmax(W, 1)
print("WEIGHTS " + " ".join("%s=%d" % (n, (dom == col[n]).sum()) for n in ALL if (dom == col[n]).sum()), flush=True)

# --------------------------------------------------------------------------
# 3+4. retarget + springs -> armature-space matrices per clip/frame
# --------------------------------------------------------------------------
rest = {b.name: b.matrix_local.copy() for b in arm_ob.data.bones}
local = {n: rest[PARENT[n]].inverted() @ rest[n] for n in PARENT}
hip_k = hip_z / src_hip
GRAV = Vector((0, 0, -9.81 / 1.57))         # model units: the body is ~1 unit tall


# Running in place has no air: a clip can ask for the hair to stream back as if the
# body moved forward. "hair": {"lift": deg, "flutter": deg, "steps": n} in clips.json
# tilts the hanging direction of each spring bone backwards by lift x its share
# below (more at the tips), plus a wave of +-flutter, `steps` times per loop,
# travelling down the chain. Angles are from vertical, i.e. the upright body.
LIFT_SHARE = {"hair_01": 0.45, "hair_02": 0.8, "hair_03": 1.0,
              "hairL_01": 0.3, "hairL_02": 0.55, "hairR_01": 0.3, "hairR_02": 0.55,
              "skirt_f": 0.0, "skirt_b": 0.25, "skirt_l": 0.12, "skirt_r": 0.12}
LIFT_PHASE = {"hair_01": 0.0, "hair_02": 0.9, "hair_03": 1.8, "hairL_01": 0.5, "hairL_02": 1.4,
              "hairR_01": 0.5, "hairR_02": 1.4, "skirt_f": 0.0, "skirt_b": 0.3, "skirt_l": 0.2, "skirt_r": 0.2}


def solve(frames, loop, hair=None):
    out = [dict() for _ in frames]
    for f, fr in enumerate(frames):
        M = out[f]
        M["root"] = rest["root"]
        for n in BODY:
            R = fr[n] @ rest[n].to_3x3()
            if n == "pelvis":
                pos = rest[n].translation + fr["_dp"] * hip_k
            else:
                pos = (M[PARENT[n]] @ local[n]).translation
            m = R.to_4x4()
            m.translation = pos
            M[n] = m
    dt = 1.0 / FPS
    state = {}
    passes = 2 if loop else 1
    for p in range(passes):
        for f in range(len(frames)):
            M = out[f]
            for n in SPRING:
                kst, dmp, amax, gk, hang = SPRING[n]
                kin = M[PARENT[n]] @ local[n]
                head = kin.translation
                length = (Vector(tails[n]) - Vector(heads[n])).length
                kdir = kin.to_3x3().col[1].normalized()
                rdir = rest[n].to_3x3().col[1].normalized()
                if hair and LIFT_SHARE.get(n):
                    t = f / max(1, len(frames))
                    ang = LIFT_SHARE[n] * (hair.get("lift", 0) + hair.get("flutter", 0)
                          * math.sin(2 * math.pi * hair.get("steps", 2) * t - LIFT_PHASE[n]))
                    # tilt the hanging direction back (+Y) about the body's left-right axis
                    rdir = Matrix.Rotation(math.radians(ang), 3, "X") @ rdir
                    hang = max(hang, 0.85)
                    amax = max(amax, 75)
                    # the run's bounce is near the spring's own frequency: stiffer and
                    # more damped, so the swing stays the flutter asked for
                    kst, dmp = max(kst, hair.get("stiffness", 0.35)), max(dmp, hair.get("damping", 0.45))
                if kdir.dot(rdir) > -0.2:           # lying down etc.: just follow
                    kdir = (kdir * (1 - hang) + rdir * hang).normalized()
                target = head + kdir * length
                if n not in state:
                    state[n] = (target.copy(), target.copy())
                pcur, pprev = state[n]
                pnew = pcur + (pcur - pprev) * (1 - dmp) + (target - pcur) * kst + GRAV * gk * dt * dt
                d = (pnew - head)
                if d.length < 1e-6:
                    d = kdir.copy()
                d.normalize()
                angle = kdir.angle(d)
                if angle > math.radians(amax):
                    axis = kdir.cross(d)
                    if axis.length > 1e-6:
                        d = Quaternion(axis.normalized(), math.radians(amax)) @ kdir
                pnew = head + d * length
                state[n] = (pnew, pcur)
                q = kin.to_3x3().col[1].normalized().rotation_difference(d)
                m = (q.to_matrix() @ kin.to_3x3()).to_4x4()
                m.translation = head
                M[n] = m
    return out


poses = {c["name"]: solve(src[c["name"]], c.get("loop", True), c.get("hair")) for c in CLIPS}

# --------------------------------------------------------------------------
# 5. export the skinned mesh, then write the clips into the glTF
# --------------------------------------------------------------------------
os.makedirs(os.path.dirname(dst), exist_ok=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", export_yup=True, export_apply=False,
                          export_normals=True, export_materials="EXPORT", export_keep_originals=True,
                          export_skins=True, export_animations=False)
strip_embedded_images(dst)

j, buf = read_glb(dst)
nodes = j["nodes"]
parent_of = {}
for i, nd in enumerate(nodes):
    for c in nd.get("children", []):
        parent_of[c] = i


def node_local(nd):
    t = Vector(nd.get("translation", (0, 0, 0)))
    r = nd.get("rotation", (0, 0, 0, 1))
    q = Quaternion((r[3], r[0], r[1], r[2]))
    s = nd.get("scale", (1, 1, 1))
    return Matrix.LocRotScale(t, q, Vector(s))


def node_world(i):
    m = node_local(nodes[i])
    while i in parent_of:
        i = parent_of[i]
        m = node_local(nodes[i]) @ m
    return m


C = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))   # Blender -> glTF axes
Ci = C.inverted()
idx = {nd.get("name"): i for i, nd in enumerate(nodes)}
missing = [n for n in ALL if n not in idx]
if missing:
    raise SystemExit("EXPORT: bones missing in glTF: %s" % missing)
Wrest = {n: node_world(idx[n]) for n in ALL}
restinv = {n: rest[n].inverted() for n in ALL}
# parents of the root joint that are not bones (armature node): static
order = ALL  # parents come first in ALL
j.setdefault("animations", [])
for c in CLIPS:
    frames = poses[c["name"]]
    nf = len(frames)
    times = np.arange(nf, dtype=np.float32) / FPS
    tin = add_accessor(j, buf, times, "SCALAR")
    chans, samps = [], []
    Tr = {n: np.zeros((nf, 3), np.float32) for n in ALL}
    Ro = {n: np.zeros((nf, 4), np.float32) for n in ALL}
    for f, M in enumerate(frames):
        Wt = {}
        for n in order:
            G = C @ (M[n] @ restinv[n]) @ Ci
            Wt[n] = G @ Wrest[n]
            pi = parent_of.get(idx[n])
            pw = Wt[nodes[pi]["name"]] if pi is not None and nodes[pi].get("name") in Wt else \
                (node_world(pi) if pi is not None else Matrix.Identity(4))
            L = pw.inverted() @ Wt[n]
            t, q, _ = L.decompose()
            if f and Quaternion(Ro[n][f - 1][[3, 0, 1, 2]]).dot(q) < 0:
                q.negate()
            Tr[n][f] = t[:]
            Ro[n][f] = (q.x, q.y, q.z, q.w)
    for n in ALL:
        rest_t = np.array(nodes[idx[n]].get("translation", (0, 0, 0)), np.float32)
        rest_r = np.array(nodes[idx[n]].get("rotation", (0, 0, 0, 1)), np.float32)
        for path, arr, typ, rv in (("translation", Tr[n], "VEC3", rest_t), ("rotation", Ro[n], "VEC4", rest_r)):
            # a track that never leaves the rest value is what three.js shows anyway
            if np.abs(arr - rv).max() < 1e-5 or (path == "rotation" and np.abs(np.abs(arr @ rv) - 1).max() < 1e-7):
                continue
            o = add_accessor(j, buf, arr, typ)
            samps.append({"input": tin, "output": o, "interpolation": "LINEAR"})
            chans.append({"sampler": len(samps) - 1, "target": {"node": idx[n], "path": path}})
    j["animations"].append({"name": c["name"], "channels": chans, "samplers": samps})
    print("CLIP %s frames=%d %.2fs" % (c["name"], nf, (nf - 1) / FPS), flush=True)
write_glb(dst, j, buf)
print("EXPORT", dst, "bones=%d clips=%d" % (len(ALL), len(CLIPS)), flush=True)
