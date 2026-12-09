"""ComfyUI stages: text -> concept images, concept image -> raw 3D shape.

Default graphs are Z-Image Turbo (concept) and Hunyuan3D-2.1 (shape), built from
config. Set concept.workflow / shape.workflow to an API-format JSON file to use
any other model; see references/config.md for the placeholders.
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


# What the default graphs need from ComfyUI: (node class, input name, model file key)
DEFAULT_REQUIREMENTS = {
    "concept": [("UNETLoader", "unet_name", "unet"), ("CLIPLoader", "clip_name", "clip"), ("VAELoader", "vae_name", "vae")],
    "shape": [("ImageOnlyCheckpointLoader", "ckpt_name", "checkpoint")],
}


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
