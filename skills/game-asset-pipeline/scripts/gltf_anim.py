"""Copy animation clips from a template GLB onto a GLB with the same bone names.

Both skeletons must have identity rest rotations (Kenney's mini-character rig
does, and blender/rig.py builds its bones so that they do). Then a rotation
key means the same thing on both rigs and is copied as is. Translation keys
are rest offsets, so they are re-based on the target's rest position and
scaled by the height ratio of the two models (a jump is as high, relative to
the body, on both). Scale keys are copied as is.

Pure Python + numpy, so it runs inside Blender and outside it.
Usage: python gltf_anim.py <target.glb> <template.glb>
"""
import json
import struct
import sys

import numpy as np

NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    b = open(path, "rb").read()
    jl = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + jl])
    off = 20 + jl
    bl = struct.unpack("<I", b[off:off + 4])[0] if len(b) > off else 0
    return j, bytearray(b[off + 8:off + 8 + bl])


def write_glb(path, j, binbuf):
    while len(binbuf) % 4:
        binbuf += b"\0"
    j["buffers"][0]["byteLength"] = len(binbuf)
    js = json.dumps(j, separators=(",", ":")).encode()
    while len(js) % 4:
        js += b" "
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(binbuf))
    out += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(binbuf), 0x004E4942) + bytes(binbuf)
    open(path, "wb").write(out)


def read_accessor(j, binbuf, i):
    a = j["accessors"][i]
    if a["componentType"] != 5126:
        raise ValueError("accessor %d is not float32" % i)
    v = j["bufferViews"][a["bufferView"]]
    n = NCOMP[a["type"]]
    stride = v.get("byteStride", 4 * n)
    off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    raw = np.frombuffer(bytes(binbuf), np.uint8)
    rows = [np.frombuffer(raw[off + r * stride: off + r * stride + 4 * n].tobytes(), np.float32) for r in range(a["count"])]
    return np.array(rows, np.float32).reshape(a["count"], n)


def add_accessor(j, binbuf, arr, typ):
    arr = np.ascontiguousarray(arr, np.float32)
    while len(binbuf) % 4:
        binbuf += b"\0"
    j["bufferViews"].append({"buffer": 0, "byteOffset": len(binbuf), "byteLength": arr.nbytes})
    binbuf += arr.tobytes()
    acc = {"bufferView": len(j["bufferViews"]) - 1, "componentType": 5126, "count": int(arr.shape[0]), "type": typ}
    if typ == "SCALAR":
        acc["min"], acc["max"] = [float(arr.min())], [float(arr.max())]
    j["accessors"].append(acc)
    return len(j["accessors"]) - 1


def model_height(j):
    """Tallest POSITION max y over the skinned meshes (bind space)."""
    h = 0.0
    for m in j.get("meshes", []):
        for p in m["primitives"]:
            a = j["accessors"][p["attributes"]["POSITION"]]
            if "max" in a:
                h = max(h, a["max"][1])
    return h


def copy_animations(target, template, clips=None):
    tj, tb = read_glb(template)
    j, b = read_glb(target)
    nodes = {n.get("name"): i for i, n in enumerate(j["nodes"])}
    tnames = [n.get("name") for n in tj["nodes"]]
    for name in set(tnames) & set(nodes):
        r = j["nodes"][nodes[name]].get("rotation")
        if r and np.abs(np.array(r) - [0, 0, 0, 1]).max() > 1e-4:
            raise SystemExit("bone %s has a rest rotation %s; rebuild it with identity rest" % (name, r))
    s = model_height(j) / model_height(tj)
    rest = {name: np.array(j["nodes"][i].get("translation", [0, 0, 0]), np.float32) for name, i in nodes.items()}
    trest = {name: np.array(tj["nodes"][i].get("translation", [0, 0, 0]), np.float32) for i, name in enumerate(tnames)}
    j.setdefault("animations", [])
    done, skipped = [], set()
    for an in tj.get("animations", []):
        if clips and an["name"] not in clips:
            continue
        new = {"name": an["name"], "channels": [], "samplers": []}
        inputs = {}
        for c in an["channels"]:
            name = tnames[c["target"]["node"]]
            if name not in nodes:
                skipped.add(name)
                continue
            smp = an["samplers"][c["sampler"]]
            if smp.get("interpolation", "LINEAR") == "CUBICSPLINE":
                raise SystemExit("CUBICSPLINE keys are not supported (%s)" % an["name"])
            path = c["target"]["path"]
            out = read_accessor(tj, tb, smp["output"])
            if path == "translation":
                out = rest[name] + (out - trest[name]) * s
            if smp["input"] not in inputs:
                inputs[smp["input"]] = add_accessor(j, b, read_accessor(tj, tb, smp["input"]), "SCALAR")
            oi = add_accessor(j, b, out, tj["accessors"][smp["output"]]["type"])
            new["samplers"].append({"input": inputs[smp["input"]], "output": oi,
                                    "interpolation": smp.get("interpolation", "LINEAR")})
            new["channels"].append({"sampler": len(new["samplers"]) - 1,
                                    "target": {"node": nodes[name], "path": path}})
        if new["channels"]:
            j["animations"].append(new)
            done.append(an["name"])
    write_glb(target, j, b)
    return done, sorted(n for n in skipped if n), s


if __name__ == "__main__":
    d, sk, sc = copy_animations(sys.argv[1], sys.argv[2])
    print("CLIPS %d scale=%.3f skipped_nodes=%s" % (len(d), sc, sk))
