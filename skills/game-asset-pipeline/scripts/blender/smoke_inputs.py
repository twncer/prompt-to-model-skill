"""Blender: write synthetic inputs for the offline smoke test.

raw.glb     a dense "generated" mesh with the artifacts the cleanup must handle:
            a body (sphere + neck), a thin fin on top, a detached slab spanning
            the volume, and a tiny floating speck.
concept.png a white-background front view: blue top half, red bottom half.

Usage: blender --background --factory-startup --python smoke_inputs.py -- <out_dir>
"""
import os
import sys

import bpy

out = os.path.abspath(sys.argv[sys.argv.index("--") + 1])
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)

bpy.ops.mesh.primitive_uv_sphere_add(segments=96, ring_count=48, radius=0.35, location=(0, 0, 0.35))
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=0.12, depth=0.4, location=(0, 0, 0.85))
# thin fin on top, overlapping the neck so the remesh fuses it to the body;
# dense enough that the island filter keeps it: the thin-fin step must remove it
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 1.10))
bpy.context.object.scale = (0.12, 0.02, 0.12)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.subdivide(number_cuts=12)
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0.6, 0.6))         # slab across the volume
bpy.context.object.scale = (1.4, 0.01, 1.3)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.01, location=(0.5, 0, 0.1))  # speck
for o in bpy.context.scene.objects:
    o.select_set(True)
bpy.context.view_layer.objects.active = bpy.context.scene.objects[0]
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
bpy.ops.object.join()
bpy.ops.object.modifier_add(type="SUBSURF")
bpy.context.object.modifiers[-1].levels = 1
bpy.ops.object.modifier_apply(modifier=bpy.context.object.modifiers[-1].name)
bpy.ops.export_scene.gltf(filepath=os.path.join(out, "raw.glb"), export_format="GLB",
                          export_yup=True, export_materials="NONE")

N = 256
img = bpy.data.images.new("concept", N, N, alpha=False)
px = []
for y in range(N):          # Blender rows start at the bottom
    for x in range(N):
        inside = abs(x - N / 2) < N * 0.3 and N * 0.1 < y < N * 0.9
        if not inside:
            c = (1.0, 1.0, 1.0)
        elif y > N / 2:
            c = (0.1, 0.3, 0.9)
        else:
            c = (0.85, 0.1, 0.1)
        px += [c[0], c[1], c[2], 1.0]
img.pixels = px
img.filepath_raw = os.path.join(out, "concept.png")
img.file_format = "PNG"
img.save()
print("SMOKE inputs", out, flush=True)
