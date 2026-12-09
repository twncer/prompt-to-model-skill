"""Drop embedded image data from a GLB so images load from their uri only.

Blender's exporter with export_keep_originals writes both a uri and a bufferView;
three.js prefers the bufferView, which would ignore the shared atlas file.
Usage: python glb_external_tex.py <file.glb>
"""
import json
import struct
import sys


def strip_embedded_images(path):
    b = open(path, "rb").read()
    jl = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20+jl])
    bin_off = 20 + jl
    bl = struct.unpack("<I", b[bin_off:bin_off+4])[0]
    binc = b[bin_off+8:bin_off+8+bl]
    drop = set()
    for im in j.get("images", []):
        if "uri" in im and "bufferView" in im:
            drop.add(im.pop("bufferView")); im.pop("mimeType", None)
    views = j["bufferViews"]; remap = {}; new_bin = bytearray(); new_views = []
    for i, v in enumerate(views):
        if i in drop: continue
        while len(new_bin) % 4: new_bin += b"\0"
        data = binc[v.get("byteOffset", 0): v.get("byteOffset", 0) + v["byteLength"]]
        v = dict(v); v["byteOffset"] = len(new_bin); new_bin += data
        remap[i] = len(new_views); new_views.append(v)
    while len(new_bin) % 4: new_bin += b"\0"
    j["bufferViews"] = new_views
    for a in j.get("accessors", []):
        if "bufferView" in a: a["bufferView"] = remap[a["bufferView"]]
    for im in j.get("images", []):
        if "bufferView" in im: im["bufferView"] = remap[im["bufferView"]]
    j["buffers"][0]["byteLength"] = len(new_bin)
    js = json.dumps(j, separators=(",", ":")).encode()
    while len(js) % 4: js += b" "
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(new_bin))
    out += struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(new_bin), 0x004E4942) + new_bin
    open(path, "wb").write(out)
    return drop, len(out)


if __name__ == "__main__":
    dropped, size = strip_embedded_images(sys.argv[1])
    print("dropped bufferViews", sorted(dropped), "size", size)
