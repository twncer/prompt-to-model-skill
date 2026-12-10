"""Blender: turn a raw image-to-3D mesh into a game-ready low-poly mesh.

Steps:
  1. weld vertices
  2. drop artifact islands (thin slabs spanning the generation volume, tiny pieces)
  3. repair (degenerate / duplicate faces, edges shared by >2 faces, fill holes)
  4. voxel remesh -> closed manifold surface (the key step: decimating the raw
     surface-net mesh twists and tears it)
  4b. remove thin fins (< thin_voxels voxels thick), keep big pieces, remesh again
  5. collapse decimate to 3x budget, planar dissolve (keeps the faceted look),
     collapse to the budget
  6. outward normals, flat shading
  7. pivot: base at z=0, centred on x/y, scaled to the target height
  Export GLB (y-up), one mesh named "model", no material.

Usage: blender --background --factory-startup --python cleanup.py --
       <in.glb|obj|ply> <out.glb> [max_tris=800] [planar_angle=5] [voxel_div=120]
       [thin_voxels=3] [height=1.0] [focus_top=0] [focus_strength=0.9]
       [face_concept=] [face_smooth=40] [face_keep=0.8]

  focus_top       top fraction of the height decimated less (a character's head: 0.3); 0 = off
  focus_strength  how strongly that region is protected (0..1)
  face_concept    a character's front concept: find the face in it (skin area) and
                  (a) smooth that part of the dense surface `face_smooth` times, which
                  removes the dents and ridges the 3D stage carves from painted eyes,
                  glasses and mouth (they fold a face decal), and (b) protect it by
                  `face_keep` (0..1) in decimation, so the face gets more triangles
"""
import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
src, dst = args[0], args[1]
max_tris = int(args[2]) if len(args) > 2 else 600
planar_angle = float(args[3]) if len(args) > 3 else 5.0
voxel_div = float(args[4]) if len(args) > 4 else 120.0
thin_voxels = float(args[5]) if len(args) > 5 else 3.0
target_height = float(args[6]) if len(args) > 6 else 1.0
focus_top = float(args[7]) if len(args) > 7 else 0.0
focus_strength = float(args[8]) if len(args) > 8 else 0.9
face_concept = args[9] if len(args) > 9 and args[9] else ""
face_smooth = int(args[10]) if len(args) > 10 else 40
face_keep = float(args[11]) if len(args) > 11 else 0.8

bpy.ops.wm.read_factory_settings(use_empty=True)
ext = src.lower().rsplit(".", 1)[-1]
if ext in ("glb", "gltf"):
    bpy.ops.import_scene.gltf(filepath=src)
elif ext == "obj":
    bpy.ops.wm.obj_import(filepath=src)
elif ext == "ply":
    bpy.ops.wm.ply_import(filepath=src)
else:
    raise SystemExit("unsupported mesh format: " + ext)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
for o in objs:
    o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]
if len(objs) > 1:
    bpy.ops.object.join()
obj = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def tri_count(o):
    return sum(len(p.vertices) - 2 for p in o.data.polygons)


def report(stage):
    print(f"STAGE {stage}: tris={tri_count(obj)} verts={len(obj.data.vertices)}", flush=True)


report("raw")

# 1. weld duplicated vertices so islands are real islands
bm = bmesh.new()
bm.from_mesh(obj.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)

# 2. split into islands; drop slabs touching the volume border and tiny pieces
lo = Vector((min(v.co.x for v in bm.verts), min(v.co.y for v in bm.verts), min(v.co.z for v in bm.verts)))
hi = Vector((max(v.co.x for v in bm.verts), max(v.co.y for v in bm.verts), max(v.co.z for v in bm.verts)))
domain = hi - lo
seen, islands = set(), []
for f in bm.faces:
    if f.index in seen:
        continue
    stack, island = [f], []
    seen.add(f.index)
    while stack:
        cur = stack.pop()
        island.append(cur)
        for e in cur.edges:
            for nb in e.link_faces:
                if nb.index not in seen:
                    seen.add(nb.index)
                    stack.append(nb)
    islands.append(island)

def extent(island):
    vs = {v for f in island for v in f.verts}
    a = Vector((min(v.co.x for v in vs), min(v.co.y for v in vs), min(v.co.z for v in vs)))
    b = Vector((max(v.co.x for v in vs), max(v.co.y for v in vs), max(v.co.z for v in vs)))
    return b - a

largest = max(len(i) for i in islands)
drop = []
for isl in islands:
    ext = extent(isl)
    spans = sum(1 for k in range(3) if ext[k] > 0.9 * domain[k])
    thin = min(ext) < 0.05 * max(domain)
    if (spans >= 2 and thin) or len(isl) < 0.02 * largest:
        drop.extend(isl)
print(f"ISLANDS total={len(islands)} dropped_faces={len(drop)}", flush=True)
bmesh.ops.delete(bm, geom=drop, context="FACES")
bm.to_mesh(obj.data)
bm.free()
report("islands")

def collapse_to(target):
    """Edge-collapse decimate; repeat because one pass can stop short of the ratio."""
    for _ in range(6):
        n = tri_count(obj)
        if n <= target:
            return
        mod = obj.modifiers.new("collapse", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = target / n
        mod.use_collapse_triangulate = True
        if "detail" in obj.vertex_groups:
            mod.vertex_group = "detail"
            mod.invert_vertex_group = True
            mod.vertex_group_factor = focus_strength
        bpy.ops.object.modifier_apply(modifier=mod.name)
        if tri_count(obj) > 0.95 * n:
            return


def planar(angle_deg):
    mod = obj.modifiers.new("planar", "DECIMATE")
    mod.decimate_type = "DISSOLVE"
    mod.angle_limit = math.radians(angle_deg)
    mod.use_dissolve_boundaries = False
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.quads_convert_to_tris(quad_method="BEAUTY", ngon_method="BEAUTY")
    bpy.ops.object.mode_set(mode="OBJECT")


def non_manifold():
    b = bmesh.new()
    b.from_mesh(obj.data)
    n = sum(1 for e in b.edges if not e.is_manifold)
    b.free()
    return n


# 3. repair: drop duplicate / degenerate faces, then the faces around edges
#    shared by more than two faces, then close the holes that leaves
print(f"NONMANIFOLD before_fill={non_manifold()}", flush=True)
bm = bmesh.new()
bm.from_mesh(obj.data)
bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-6)
seen_keys, dupes = set(), []
for f in bm.faces:
    key = tuple(sorted(v.index for v in f.verts))
    if key in seen_keys:
        dupes.append(f)
    seen_keys.add(key)
bmesh.ops.delete(bm, geom=dupes, context="FACES_ONLY")
bad = {f for e in bm.edges if len(e.link_faces) > 2 for f in e.link_faces}
bmesh.ops.delete(bm, geom=list(bad), context="FACES")
loose = [v for v in bm.verts if not v.link_faces]
bmesh.ops.delete(bm, geom=loose, context="VERTS")
print(f"REPAIR duplicate_faces={len(dupes)} faces_on_overshared_edges={len(bad)}", flush=True)
bm.to_mesh(obj.data)
bm.free()
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.fill_holes(sides=0)
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.object.mode_set(mode="OBJECT")
print(f"NONMANIFOLD after_fill={non_manifold()}", flush=True)

# 4. voxel remesh: rebuilds a closed, manifold surface (fixes what repair could not)
height = max(v.co.z for v in obj.data.vertices) - min(v.co.z for v in obj.data.vertices)
obj.data.remesh_voxel_size = height / voxel_div
obj.data.use_remesh_fix_poles = True
bpy.ops.object.voxel_remesh()
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.object.mode_set(mode="OBJECT")
print(f"NONMANIFOLD after_remesh={non_manifold()}", flush=True)
report("remesh")

# 4b. thin fins: on the closed surface, measure local thickness by casting a ray
#     inward from each face; fins thinner than ~3 voxels are artifacts. Delete
#     them (and their rim), keep the big pieces, close the holes, remesh again.
from mathutils.bvhtree import BVHTree
bm = bmesh.new()
bm.from_mesh(obj.data)
bm.faces.ensure_lookup_table()
bvh = BVHTree.FromBMesh(bm)
eps = height * 1e-4
min_thick = thin_voxels * height / voxel_div
thin_faces = []
for f in (bm.faces if thin_voxels > 0 else []):
    c = f.calc_center_median(); n = f.normal
    hit = bvh.ray_cast(c - n * eps, -n, min_thick)
    if hit[0] is not None:
        thin_faces.append(f)
# a fin's rim faces look sideways, so their own ray sees the fin's full width;
# grow the selection two rings so the rim goes too (otherwise fill_holes
# rebuilds the fin from it)
sel = set(thin_faces)
for _ in range(2 if sel else 0):
    sel |= {g for f in sel for v in f.verts for g in v.link_faces}
thin_faces = list(sel)
bmesh.ops.delete(bm, geom=thin_faces, context="FACES")
bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
# largest connected piece only
bm.verts.ensure_lookup_table()
left, pieces = set(bm.verts), []
while left:
    st = [left.pop()]; comp = set(st)
    while st:
        v = st.pop()
        for e in v.link_edges:
            o = e.other_vert(v)
            if o in left:
                left.discard(o); comp.add(o); st.append(o)
    pieces.append(comp)
pieces.sort(key=len, reverse=True)
small = [v for c in pieces[1:] if len(c) < 0.05 * len(pieces[0]) for v in c]
bmesh.ops.delete(bm, geom=small, context="VERTS")
print(f"THIN faces={len(thin_faces)} pieces={len(pieces)} dropped_verts={len(small)}", flush=True)
bm.to_mesh(obj.data)
bm.free()
if thin_faces and thin_voxels > 0:
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.fill_holes(sides=0)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.voxel_remesh()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.quads_convert_to_tris()
    bpy.ops.object.mode_set(mode="OBJECT")
    print(f"NONMANIFOLD after_thin={non_manifold()}", flush=True)

# 5. collapse on the clean surface down to a few times the budget, planar
#    dissolve to merge flat facets, then collapse to the budget
# 5a. optional detail region: the top `focus_top` of the height keeps more triangles
if focus_top > 0:
    zs = [v.co.z for v in obj.data.vertices]
    zmax, zmin = max(zs), min(zs)
    cut = zmax - focus_top * (zmax - zmin)
    soft = 0.05 * (zmax - zmin)
    vg = obj.vertex_groups.new(name="detail")
    for v in obj.data.vertices:
        w = min(1.0, max(0.0, (v.co.z - cut) / soft + 0.5))
        if w > 0:
            vg.add([v.index], w, "REPLACE")

if face_concept:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from faceregion import ellipse_r, face_ellipse
    e = face_ellipse(face_concept)
    if not e:
        print("FACE not found in the concept; skipped", flush=True)
    else:
        cos = [v.co.copy() for v in obj.data.vertices]
        lo = Vector((min(c.x for c in cos), min(c.y for c in cos), min(c.z for c in cos)))
        hi = Vector((max(c.x for c in cos), max(c.y for c in cos), max(c.z for c in cos)))
        vg = obj.vertex_groups.get("detail") or obj.vertex_groups.new(name="detail")
        fg = obj.vertex_groups.new(name="face")
        n = 0
        for v in obj.data.vertices:
            if v.normal.y > 0.1:                      # back of the head
                continue
            r = ellipse_r(v.co, lo, hi, e)
            w = min(1.0, max(0.0, (1.15 - r) / 0.35))   # 1 inside 0.8, 0 beyond 1.15
            if w > 0:
                fg.add([v.index], w, "REPLACE"); vg.add([v.index], w, "REPLACE")
                n += 1
        mod = obj.modifiers.new("face_smooth", "SMOOTH")
        mod.factor, mod.iterations, mod.vertex_group = 1.0, face_smooth, "face"
        bpy.ops.object.modifier_apply(modifier=mod.name)
        focus_strength = face_keep
        print(f"FACE verts={n} smooth={face_smooth} keep={face_keep}", flush=True)

collapse_to(max_tris * 3)
report("collapse-coarse")
planar(planar_angle)
report("planar")
collapse_to(max_tris)
report("collapse-final")


def head_share():
    if focus_top <= 0:
        return ""
    zs = [v.co.z for v in obj.data.vertices]
    cut = max(zs) - focus_top * (max(zs) - min(zs))
    n = sum(1 for p in obj.data.polygons if p.center.z >= cut)
    return f" focus_region_tris={n}"


print("FOCUS" + (head_share() or " off"), flush=True)

# 6. tidy: recompute normals outward, flat shading
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.normals_make_consistent(inside=False)
bpy.ops.object.mode_set(mode="OBJECT")
for p in obj.data.polygons:
    p.use_smooth = False

# 7. pivot: base at z=0, centred on x/y, target height
vs = [obj.matrix_world @ v.co for v in obj.data.vertices]
lo = Vector((min(v.x for v in vs), min(v.y for v in vs), min(v.z for v in vs)))
hi = Vector((max(v.x for v in vs), max(v.y for v in vs), max(v.z for v in vs)))
offset = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
scale = target_height / (hi.z - lo.z)
for v in obj.data.vertices:
    v.co = (v.co - offset) * scale
obj.name = obj.data.name = "model"

bm = bmesh.new()
bm.from_mesh(obj.data)
nm = sum(1 for e in bm.edges if not e.is_manifold)
bm.free()
size = (hi - lo) * scale
print(f"FINAL tris={tri_count(obj)} non_manifold_edges={nm} size=({size.x:.2f},{size.y:.2f},{size.z:.2f}) materials={len(obj.data.materials)}", flush=True)

bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", use_selection=False, export_yup=True,
                          export_apply=True, export_normals=True, export_materials="EXPORT")
print("EXPORT", dst)
