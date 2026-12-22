"""ComfyUI stages: text -> concept images, concept image -> raw 3D shape.

Default graphs are Z-Image Turbo (concept), Hunyuan3D-2.1 (shape) and TRELLIS.2
(textured: shape + PBR texture in one pass), built from config. Set
concept.workflow / shape.workflow / textured.workflow to an API-format JSON file
to use any other model; see references/config.md for the placeholders.
"""
import time
from pathlib import Path

from common import Comfy, fill_workflow, output_files


# ---------------------------------------------------------------- default graphs

def concept_graph(cfg, prompt, seed, prefix):
    m, p = cfg["concept"]["models"], cfg["concept"]["params"]
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": m["clip"], "type": m["clip_type"], "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": m["vae"]}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": p["shift"]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": p["width"], "height": p["height"], "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
            "seed": seed, "steps": p["steps"], "cfg": p["cfg"], "sampler_name": p["sampler"],
            "scheduler": p["scheduler"], "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": prefix}},
    }


def revise_graph(cfg, prompt, seed, prefix, image_name, strength):
    """img2img: encode the chosen concept, re-noise it by `strength`, redraw with the new prompt."""
    g = concept_graph(cfg, prompt, seed, prefix)
    p = cfg["concept"]["params"]
    g["11"] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
    g["12"] = {"class_type": "ImageScale", "inputs": {"image": ["11", 0], "upscale_method": "lanczos",
                                                      "width": p["width"], "height": p["height"], "crop": "center"}}
    g["13"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}}
    del g["7"]
    g["8"]["inputs"]["latent_image"] = ["13", 0]
    g["8"]["inputs"]["denoise"] = strength
    return g


def shape_graph(cfg, image_name, seed, prefix):
    m, p = cfg["shape"]["models"], cfg["shape"]["params"]
    return {
        "1": {"class_type": "ImageOnlyCheckpointLoader", "inputs": {"ckpt_name": m["checkpoint"]}},
        "2": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "3": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": p["shift"]}},
        "4": {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["1", 1], "image": ["2", 0], "crop": "center"}},
        "5": {"class_type": "Hunyuan3Dv2Conditioning", "inputs": {"clip_vision_output": ["4", 0]}},
        "6": {"class_type": "EmptyLatentHunyuan3Dv2", "inputs": {"resolution": p["resolution"], "batch_size": 1}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["3", 0], "positive": ["5", 0], "negative": ["5", 1], "latent_image": ["6", 0],
            "seed": seed, "steps": p["steps"], "cfg": p["cfg"], "sampler_name": "euler", "scheduler": "normal",
            "denoise": 1.0}},
        "8": {"class_type": "VAEDecodeHunyuan3D", "inputs": {"samples": ["7", 0], "vae": ["1", 2],
                                                              "num_chunks": p["num_chunks"], "octree_resolution": p["octree"]}},
        "9": {"class_type": "VoxelToMesh", "inputs": {"voxel": ["8", 0], "algorithm": p["algorithm"], "threshold": p["threshold"]}},
        "10": {"class_type": "SaveGLB", "inputs": {"mesh": ["9", 0], "filename_prefix": prefix}},
    }


def textured_graph(cfg, image_name, seed, prefix, faces=None, texture=None, upsample=None):
    """TRELLIS.2: image -> shape + PBR texture, decimated, UV-unwrapped and baked.

    Follows ComfyUI's 3d_pixal3d_trellis2_image_to_model template (TRELLIS.2 branch).
    upsample 1536 cut one side off a wide T-pose (all seeds, AMD/ROCm); 1024 keeps it.
    """
    m, p = cfg["textured"]["models"], cfg["textured"]["params"]
    faces = faces or p["faces"]
    texture = texture or p["texture"]
    upsample = upsample or p["upsample"]
    ks = lambda model, pos, lat, s, steps, cfg_, sched="normal": {  # noqa: E731
        "class_type": "KSampler", "inputs": {"model": model, "positive": [pos, 0], "negative": [pos, 1],
                                             "latent_image": lat, "seed": s, "steps": steps, "cfg": cfg_,
                                             "sampler_name": "euler", "scheduler": sched, "denoise": 1}}
    g = {
        "img": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "bgm": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": m["bg_removal"]}},
        "bg": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["bgm", 0], "image": ["img", 0]}},
        "crop": {"class_type": "ImageCropToMask", "inputs": {"images": ["img", 0], "masks": ["bg", 0], "width": 1024,
                                                             "height": 1024, "pad_factor": 1.1, "grow_mask": 0,
                                                             "background": "#000000"}},
        "clipv": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": m["clip_vision"]}},
        "cond": {"class_type": "Trellis2Conditioning", "inputs": {"clip_vision_model": ["clipv", 0], "image": ["crop", 0]}},
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": m["unet"], "weight_dtype": "default"}},
        "svae": {"class_type": "VAELoader", "inputs": {"vae_name": m["shape_vae"]}},
        "tvae": {"class_type": "VAELoader", "inputs": {"vae_name": m["texture_vae"]}},
        # 1. sparse structure
        "m_s1": {"class_type": "CFGOverride", "inputs": {"model": ["unet", 0], "cfg": 1, "start_percent": 0.667, "end_percent": 1}},
        "m_s2": {"class_type": "RescaleCFG", "inputs": {"model": ["m_s1", 0], "multiplier": 0.7}},
        "m_s3": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["m_s2", 0], "shift": 5}},
        "lat0": {"class_type": "EmptyTrellis2LatentStructure", "inputs": {"batch_size": 1}},
        "ks_struct": ks(["m_s3", 0], "cond", ["lat0", 0], seed + 14, p["structure_steps"], 7.5),
        "vox": {"class_type": "VaeDecodeStructureTrellis2", "inputs": {"samples": ["ks_struct", 0], "vae": ["svae", 0],
                                                                       "resolution": "32"}},
        # 2. shape, then upsampled shape
        "m_h1": {"class_type": "CFGOverride", "inputs": {"model": ["unet", 0], "cfg": 1, "start_percent": 0.769, "end_percent": 1}},
        "m_h2": {"class_type": "RescaleCFG", "inputs": {"model": ["m_h1", 0], "multiplier": 0.5}},
        "shp": {"class_type": "Trellis2ShapeStage", "inputs": {"positive": ["cond", 0], "negative": ["cond", 1], "voxel": ["vox", 0]}},
        "ks_shape": ks(["m_h2", 0], "shp", ["shp", 2], seed, p["shape_steps"], 7.5),
        "up": {"class_type": "Trellis2UpsampleStage", "inputs": {"positive": ["shp", 0], "negative": ["shp", 1],
                                                                 "shape_latent": ["ks_shape", 0], "vae": ["svae", 0],
                                                                 "target_resolution": upsample}},
        "ks_up": ks(["m_h2", 0], "up", ["up", 2], seed, p["upsample_steps"], 7.5, "simple"),
        "mesh": {"class_type": "VaeDecodeShapeTrellis", "inputs": {"samples": ["ks_up", 0], "vae": ["svae", 0]}},
        # 3. texture voxels
        "txs": {"class_type": "Trellis2TextureStage", "inputs": {"positive": ["up", 0], "negative": ["up", 1],
                                                                 "shape_latent": ["ks_up", 0]}},
        "ks_tex": ks(["unet", 0], "txs", ["txs", 2], seed + 1, p["texture_steps"], 1),
        "tvox": {"class_type": "VaeDecodeTextureTrellis", "inputs": {"samples": ["ks_tex", 0], "vae": ["tvae", 0],
                                                                     "shape_subdivides": ["mesh", 1]}},
        # 4. game mesh: remesh, decimate, smooth normals, unwrap, bake colour/PBR + normal map
        "rem": {"class_type": "RemeshMesh", "inputs": {"mesh": ["mesh", 0], "resolution": p["remesh"],
                                                       "sign_mode": "solid", "sign_mode.fill": 20.0, "sign_mode.qef": False,
                                                       "band": 1, "project_back": 0, "fix_poles": False, "smooth_iters": 20,
                                                       "drop_small_components": 0.01, "precluster_max_verts": 20000000}},
        "dec": {"class_type": "DecimateMesh", "inputs": {"mesh": ["rem", 0], "target_face_count": faces,
                                                         "placement_mode": "midpoint"}},
        "sm": {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["dec", 0], "crease_angle": 180}},
        "uv": {"class_type": "UnwrapMesh", "inputs": {"mesh": ["sm", 0], "segmenter": "pec", "resolution": texture,
                                                      "padding": 2, "weld_distance": 0.0002}},
        "bake": {"class_type": "BakeTextureFromVoxel", "inputs": {"mesh": ["uv", 0], "voxel_colors": ["tvox", 0],
                                                                  "reference_mesh": ["mesh", 0], "texture_size": texture}},
        "nrm": {"class_type": "BakeNormalMapFromMesh", "inputs": {"low_poly": ["uv", 0], "high_poly": ["rem", 0],
                                                                  "resolution": texture, "cage_distance": 0.05,
                                                                  "ignore_backfaces": True}},
        "app": {"class_type": "ApplyTextureToMesh", "inputs": {"mesh": ["uv", 0], "base_color": ["bake", 0],
                                                               "metallic": ["bake", 1], "roughness": ["bake", 2],
                                                               "normal_map": ["nrm", 0]}},
        "sm2": {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["app", 0], "crease_angle": 180}},
        "save": {"class_type": "SaveGLB", "inputs": {"mesh": ["sm2", 0], "filename_prefix": prefix}},
    }
    return g


# What the default graphs need from ComfyUI: (node class, input name, model file key)
DEFAULT_REQUIREMENTS = {
    "concept": [("UNETLoader", "unet_name", "unet"), ("CLIPLoader", "clip_name", "clip"), ("VAELoader", "vae_name", "vae")],
    "shape": [("ImageOnlyCheckpointLoader", "ckpt_name", "checkpoint")],
    "textured": [("UNETLoader", "unet_name", "unet"), ("VAELoader", "vae_name", "shape_vae"),
                 ("VAELoader", "vae_name", "texture_vae"), ("CLIPVisionLoader", "clip_name", "clip_vision"),
                 ("LoadBackgroundRemovalModel", "bg_removal_name", "bg_removal")],
}
# Stages that are optional: missing nodes or models only WARN in `check`.
OPTIONAL_STAGES = {"textured"}


def required_nodes(cfg, stage):
    """Node classes a stage's graph uses (default or custom workflow)."""
    if stage == "revise":
        if cfg["concept"].get("revise_workflow"):
            g = fill_workflow(cfg["concept"]["revise_workflow"], {})
        else:
            g = revise_graph(cfg, "x", 0, "x", "x.png", 0.5)
    elif cfg[stage].get("workflow"):
        g = fill_workflow(cfg[stage]["workflow"], {})
    elif stage == "concept":
        g = concept_graph(cfg, "x", 0, "x")
    elif stage == "textured":
        g = textured_graph(cfg, "x.png", 0, "x")
    else:
        g = shape_graph(cfg, "x.png", 0, "x")
    return sorted({n["class_type"] for n in g.values() if isinstance(n, dict) and "class_type" in n})


# ---------------------------------------------------------------- stages

def make_concepts(cfg, out_dir, name, prompt, count=None, seed_start=None, style=True):
    comfy = Comfy(cfg)
    c = cfg["concept"]
    count = count or c["count"]
    seed_start = c["seed_start"] if seed_start is None else seed_start
    full = f"{prompt.strip().rstrip('.')}. {c['style']}" if style and c.get("style") else prompt
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}_prompt.txt").write_text(full, encoding="utf-8")
    paths = []
    for i in range(count):
        seed = seed_start + i
        t = time.time()
        prefix = f"asset-pipeline/{name}"
        if c.get("workflow"):
            p = c["params"]
            graph = fill_workflow(c["workflow"], {"prompt": full, "seed": seed, "prefix": prefix,
                                                  "width": p["width"], "height": p["height"]})
        else:
            graph = concept_graph(cfg, full, seed, prefix)
        files = [f for f in output_files(comfy.run(graph)) if f["filename"].lower().endswith((".png", ".jpg", ".webp"))]
        if not files:
            raise RuntimeError("concept graph produced no image")
        dst = comfy.download(files[0], out_dir / f"{name}_{seed}.png")
        print(f"CONCEPT {dst}  {time.time() - t:.0f}s", flush=True)
        paths.append(dst)
    return paths


def make_revisions(cfg, image, out_dir, name, prompt, strength=0.6, count=2, seed_start=None, style=True):
    """Redraw an existing concept with a new prompt, keeping its layout and colours.

    strength (denoise) 0.3-0.45: small touch-ups (expression, colour, a detail)
                       0.5-0.65: clear changes (outfit parts, hair) with pose kept
                       0.7-0.85: big changes (art style); the layout loosens
    """
    comfy = Comfy(cfg)
    c = cfg["concept"]
    seed_start = c["seed_start"] if seed_start is None else seed_start
    full = f"{prompt.strip().rstrip('.')}. {c['style']}" if style and c.get("style") else prompt
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}_prompt.txt").write_text(f"base: {image}\nstrength: {strength}\n{full}", encoding="utf-8")
    uploaded = comfy.upload_image(image)
    paths = []
    for i in range(count):
        seed = seed_start + i
        t = time.time()
        prefix = f"asset-pipeline/{name}"
        if c.get("revise_workflow"):
            graph = fill_workflow(c["revise_workflow"], {"prompt": full, "seed": seed, "prefix": prefix,
                                                         "image": uploaded, "denoise": strength,
                                                         "width": c["params"]["width"], "height": c["params"]["height"]})
        else:
            graph = revise_graph(cfg, full, seed, prefix, uploaded, strength)
        files = [f for f in output_files(comfy.run(graph)) if f["filename"].lower().endswith((".png", ".jpg", ".webp"))]
        if not files:
            raise RuntimeError("revise graph produced no image")
        dst = comfy.download(files[0], out_dir / f"{name}_{seed}.png")
        print(f"REVISION {dst}  {time.time() - t:.0f}s", flush=True)
        paths.append(dst)
    return paths


def make_shape(cfg, image, out_glb, seed=None):
    comfy = Comfy(cfg)
    s = cfg["shape"]
    seed = s["params"]["seed"] if seed is None else seed
    t = time.time()
    name = comfy.upload_image(image)
    prefix = "asset-pipeline/" + Path(out_glb).stem
    if s.get("workflow"):
        graph = fill_workflow(s["workflow"], {"image": name, "seed": seed, "prefix": prefix})
    else:
        graph = shape_graph(cfg, name, seed, prefix)
    files = [f for f in output_files(comfy.run(graph, poll=2)) if f["filename"].lower().endswith((".glb", ".gltf", ".obj", ".ply"))]
    if not files:
        raise RuntimeError("shape graph produced no mesh file")
    dst = comfy.download(files[0], out_glb)
    print(f"SHAPE {dst}  {dst.stat().st_size / 1e6:.1f} MB  {time.time() - t:.0f}s", flush=True)
    return dst


def make_textured(cfg, image, out_glb, seed=None, faces=None, texture=None, upsample=None):
    """Concept image -> textured, game-sized GLB (TRELLIS.2 by default). Textures are embedded;
    normalize_textured.py moves them out and puts the model in the game format."""
    comfy = Comfy(cfg)
    t_cfg = cfg["textured"]
    seed = t_cfg["params"]["seed"] if seed is None else seed
    t = time.time()
    name = comfy.upload_image(image)
    prefix = "asset-pipeline/" + Path(out_glb).stem
    if t_cfg.get("workflow"):
        graph = fill_workflow(t_cfg["workflow"], {"image": name, "seed": seed, "prefix": prefix,
                                                  "faces": faces or t_cfg["params"]["faces"],
                                                  "texture": texture or t_cfg["params"]["texture"]})
    else:
        graph = textured_graph(cfg, name, seed, prefix, faces, texture, upsample)
    files = [f for f in output_files(comfy.run(graph, poll=2)) if f["filename"].lower().endswith((".glb", ".gltf"))]
    if not files:
        raise RuntimeError("textured graph produced no GLB")
    dst = comfy.download(files[0], out_glb)
    print(f"TEXTURED {dst}  {dst.stat().st_size / 1e6:.1f} MB  {time.time() - t:.0f}s", flush=True)
    return dst
