"""Attach a weapon GLB to a bone of a rigged character GLB, at the glTF level.

The weapon mesh becomes a child node of the bone, so it follows every clip. The
character's nodes, skin and animations are left as they are. Image uris are kept,
so the character, the weapon and their Textures/ folder must share one folder.

Placement, in the T-pose rest frame (glTF: Y up, the character faces +Z):
  - grip point: bone head + `along` x `hand_len` along the bone axis (the palm)
  - the weapon's own +Y axis (its length) points forward (+Z), `tilt` degrees up
  - the weapon is held at `grip` (fraction of its height, from its base)
With the arm down the hand's grip axis still points forward, so a spear rests
pointing forward; clips swing it with the hand.

Runs in Blender (needs numpy):
blender --background --factory-startup --python attach_weapon.py --
        <character.glb> <weapon.glb> <out.glb> [bone=hand_r] [grip=0.4] [tilt=15] [along=0.5] [hand_len=0.07]
"""
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gltf_anim import read_glb, write_glb  # noqa: E402

a = sys.argv[sys.argv.index("--") + 1:]
char, weapon, out = a[:3]


def arg(i, default, cast=float):
    return cast(a[i]) if len(a) > i and a[i] != "" else default


BONE = arg(3, "hand_r", str)
GRIP, TILT, ALONG, HAND_LEN = arg(4, 0.4), arg(5, 15.0), arg(6, 0.5), arg(7, 0.07)


def q2m(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def m2q(m):
    t = np.trace(m)
    if t > 0:
        s = math.sqrt(t + 1) * 2
        return [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    i = int(np.argmax(np.diag(m)))
    if i == 0:
        s = math.sqrt(1 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        return [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    if i == 1:
        s = math.sqrt(1 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        return [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    s = math.sqrt(1 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
    return [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]


def local(nd):
    if "matrix" in nd:
        return np.array(nd["matrix"], float).reshape(4, 4).T
    m = np.eye(4)
    m[:3, :3] = q2m(nd.get("rotation", [0, 0, 0, 1])) @ np.diag(nd.get("scale", [1, 1, 1]))
    m[:3, 3] = nd.get("translation", [0, 0, 0])
    return m


def world_of(j, idx):
    parent = {c: i for i, n in enumerate(j["nodes"]) for c in n.get("children", [])}
    m = local(j["nodes"][idx])
    while idx in parent:
        idx = parent[idx]
        m = local(j["nodes"][idx]) @ m
    return m


j, binc = read_glb(char)
w, wbin = read_glb(weapon)
names = [n.get("name") for n in j["nodes"]]
if BONE not in names:
    raise SystemExit(f"bone {BONE} not in {os.path.basename(char)}")
bone = names.index(BONE)
wname = os.path.splitext(os.path.basename(weapon))[0]
if j["nodes"][bone].get("children"):
    raise SystemExit(f"{BONE} already has child nodes; attach to the unarmed character GLB")

# weapon height from the first primitive's POSITION bounds
acc = w["accessors"][w["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
y0, y1 = acc["min"][1], acc["max"][1]
grip_y = y0 + GRIP * (y1 - y0)

Wb = world_of(j, bone)
axis = Wb[:3, :3] @ np.array([0, 1.0, 0])
axis /= np.linalg.norm(axis)
grip_world = Wb[:3, 3] + axis * ALONG * HAND_LEN
ang = math.radians(90 - TILT)                    # +Y -> (0, sin tilt, cos tilt)
R = np.array([[1, 0, 0], [0, math.cos(ang), -math.sin(ang)], [0, math.sin(ang), math.cos(ang)]])
Mw = np.eye(4)
Mw[:3, :3] = R
Mw[:3, 3] = grip_world - R @ np.array([0, grip_y, 0])
L = np.linalg.inv(Wb) @ Mw
sc = np.linalg.norm(L[:3, :3], axis=0)

# ---- merge the weapon's data ----
while len(binc) % 4:
    binc += b"\0"
boff = len(binc)
binc += wbin
off = {k: len(j.get(k, [])) for k in ("bufferViews", "accessors", "images", "samplers", "textures", "materials", "meshes")}
for v in w.get("bufferViews", []):
    v = dict(v, buffer=0, byteOffset=v.get("byteOffset", 0) + boff)
    j.setdefault("bufferViews", []).append(v)
for ac in w.get("accessors", []):
    ac = dict(ac)
    if "bufferView" in ac:
        ac["bufferView"] += off["bufferViews"]
    j["accessors"].append(ac)
for im in w.get("images", []):
    im = dict(im)
    if "bufferView" in im:
        im["bufferView"] += off["bufferViews"]
    j.setdefault("images", []).append(im)
j.setdefault("samplers", []).extend(w.get("samplers", []))
for t in w.get("textures", []):
    t = dict(t)
    if "source" in t:
        t["source"] += off["images"]
    if "sampler" in t:
        t["sampler"] += off["samplers"]
    j.setdefault("textures", []).append(t)


def fix_tex(d):
    if isinstance(d, dict):
        for k, v in d.items():
            if k.endswith("Texture") and isinstance(v, dict) and "index" in v:
                v["index"] += off["textures"]
            else:
                fix_tex(v)


for m in w.get("materials", []):
    m = json.loads(json.dumps(m))
    fix_tex(m)
    j.setdefault("materials", []).append(m)
for me in w["meshes"]:
    me = json.loads(json.dumps(me))
    for p in me["primitives"]:
        p["attributes"] = {k: v + off["accessors"] for k, v in p["attributes"].items()}
        if "indices" in p:
            p["indices"] += off["accessors"]
        if "material" in p:
            p["material"] += off["materials"]
    j["meshes"].append(me)

j["nodes"].append({"name": "weapon_" + wname, "mesh": off["meshes"],
                   "translation": [float(x) for x in L[:3, 3]],
                   "rotation": [float(x) for x in m2q(L[:3, :3] / sc)],
                   "scale": [float(x) for x in sc]})
j["nodes"][bone]["children"] = [len(j["nodes"]) - 1]
write_glb(out, j, binc)
print("ATTACH weapon=%s bone=%s grip=%.2f tilt=%.0f grip_world=%s" % (
    wname, BONE, GRIP, TILT, ",".join("%.3f" % v for v in grip_world)), flush=True)
