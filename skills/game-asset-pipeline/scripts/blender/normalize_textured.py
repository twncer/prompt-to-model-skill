"""Blender: put a textured GLB (from the `textured` stage) into the game format.

One mesh, base at y=0, centred on X/Z, scaled to `height`. Its embedded textures
are written to <pack>/<texture_dir>/<name>_<kind>.png (kind: basecolor, mr =
metallic-roughness, normal) and the GLB refers to them by uri only.

Usage: blender --background --factory-startup --python normalize_textured.py --
       <in.glb> <pack_dir> <name> [height=1] [texture_dir=Textures]
"""
import os
import sys

import bpy
from mathutils import Matrix, Vector

a = sys.argv[sys.argv.index("--") + 1:]
src, pack, name = os.path.abspath(a[0]), os.path.abspath(a[1]), a[2]
height = float(a[3]) if len(a) > 3 and a[3] else 1.0
tex_dir_name = a[4] if len(a) > 4 and a[4] else "Textures"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from glb_external_tex import strip_embedded_images  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if len(meshes) != 1:
    raise SystemExit(f"expected one mesh, got {len(meshes)}")
ob = meshes[0]
for o in list(bpy.context.scene.objects):
    if o is not ob:
        bpy.data.objects.remove(o)
ob.parent = None
ob.data.transform(ob.matrix_world)
ob.matrix_world.identity()

vs = [v.co for v in ob.data.vertices]
mn = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
mx = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
s = height / (mx.z - mn.z)
ob.data.transform(Matrix.Scale(s, 4) @ Matrix.Translation(-Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))))
ob.data.update()
ob.name = ob.data.name = name

tex_dir = os.path.join(pack, tex_dir_name)
os.makedirs(tex_dir, exist_ok=True)
seen = {}
for mat in ob.data.materials:
    for node in mat.node_tree.nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        to_nodes = [l.to_node.type for out in node.outputs for l in out.links]
        to_sockets = " ".join(l.to_socket.name for out in node.outputs for l in out.links).lower()
        kind = "normal" if "NORMAL_MAP" in to_nodes else "basecolor" if "base color" in to_sockets else "mr"
        n = seen.get(kind, 0)
        seen[kind] = n + 1
        path = os.path.join(tex_dir, f"{name}_{kind}{n or ''}.png")
        img = node.image
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
        img.filepath = path
        print(f"TEXTURE {kind} {img.size[0]}x{img.size[1]} -> {tex_dir_name}/{os.path.basename(path)}", flush=True)

out = os.path.join(pack, f"{name}.glb")
bpy.ops.object.select_all(action="SELECT")
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_yup=True, export_apply=False,
                          export_normals=True, export_materials="EXPORT", export_keep_originals=True)
strip_embedded_images(out)
print("EXPORT %s tris=%d height=%.3f" % (out, sum(len(p.vertices) - 2 for p in ob.data.polygons), height), flush=True)
