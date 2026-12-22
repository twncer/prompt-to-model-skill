# Configuration

Defaults live in `config.default.json` (next to SKILL.md). Overrides are
merged on top, key by key, in this order (later wins):

1. `~/.game-asset-pipeline.json`: per machine (paths, ComfyUI URL)
2. `./asset-pipeline.json`: per project (output folder, format rules, budgets)
3. the file named by the `ASSET_PIPELINE_CONFIG` environment variable

Only write the keys you change. `make_asset.py check` prints which files were
loaded.

## Keys

| Key | Default | Meaning |
|---|---|---|
| `comfyui.url` | `http://127.0.0.1:8188` | ComfyUI server |
| `comfyui.models_dir` | auto | Where `--download` puts models. Auto: the ComfyUI Desktop default model path, else `<ComfyUI>/models` |
| `blender` | auto | blender executable. Auto: PATH, then the standard install folders |
| `output_dir` | `asset-out` | Root for concepts/, work/, packs (relative to the current folder) |
| `concept.models.*` | Z-Image Turbo files | `unet`, `clip`, `clip_type`, `vae` for the built-in graph |
| `concept.params.*` | 1024², 8 steps, cfg 1 | Sampler settings for the built-in graph |
| `concept.style` | stylized low-poly, white bg | Appended to every prompt (`--no-style` skips it) |
| `concept.count`, `seed_start` | 3, 1000 | Options per run |
| `concept.workflow` | "" | Path to your own API-format workflow (below) |
| `concept.revise_workflow` | "" | Own workflow for `revise` (`{{image}}`, `{{denoise}}` + the concept placeholders) |
| `shape.models.checkpoint` | Hunyuan3D-2.1 | For the built-in graph |
| `shape.params.*` | 30 steps, cfg 5, octree 256 | `octree` = mesh resolution (128 is faster but coarser) |
| `shape.workflow` | "" | Path to your own API-format workflow |
| `textured.models.*` | TRELLIS.2 files | `unet`, `shape_vae`, `texture_vae`, `clip_vision` (DINOv3), `bg_removal` (BiRefNet) |
| `textured.params.faces`, `texture` | 20000, 2048 | Triangle target and texture size of the `textured` output |
| `textured.params.upsample` | 1024 | Detail resolution of the shape. 1536 is ComfyUI's template value, but it cut a wide T-pose flat on one side |
| `textured.params.remesh` | 512 | Remesh grid before decimation |
| `textured.params.*_steps`, `seed` | 12/20/12/12, 42 | Sampler steps per stage (structure, shape, upsample, texture) |
| `textured.workflow` | "" | Own API-format workflow for `textured` (must save one textured GLB) |
| `cleanup.max_tris` | 800 | Triangle budget |
| `cleanup.planar_angle` | 5 | Planar dissolve angle (degrees) |
| `cleanup.voxel_div` | 120 | Remesh voxel = height / this |
| `cleanup.thin_voxels` | 3 | Fin removal threshold in voxels, 0 = off |
| `color.palette_k` | 5 | Colours per model |
| `target.height` | 1.0 | Model height after scaling |
| `target.texture_dir`, `texture_name` | `Textures`, `colormap.png` | Atlas path relative to the GLB (written into the GLB as its uri) |
| `target.atlas_size`, `atlas_grid` | 512, 8 | Atlas pixels and cells per side |
| `rig.humanoid.shoulder` | 0.22 | Shoulder joint x, fraction of the half width (arm tip to tip / 2). `--shoulder` |
| `rig.humanoid.hair_max_x` | 0.2 | Hair region's x limit, same unit; 0 = none. `--hair-max-x` |
| `rig.humanoid.fill_nearest` | true | Heat-unweighted vertices copy their nearest weighted vertex. `--no-fill` turns it off |
| `rig.shoulder` | 0.35 | Shoulder joint for `--mode kenney` |
| `model_files` | 9 files (4 default + 5 `textured`) | Name, folder, size, URL and license used by `check` / `--download` |
| `model_catalog.jobs` | 7 jobs | Job names and what they mean, for `make_asset.py models --job` |
| `model_catalog.options` | TRELLIS.2, Hunyuan3D-2.1, Pixal3D, Z-Image Turbo | Per model: `stage` (3d/concept), `route` (make_asset command, or "" if not wired), `fit` per job (0-3), `pros`, `cons`, `license`, `files` (names from `model_files`), `nodes` (ComfyUI node types). A project file replaces the whole `options` list, so copy the defaults you keep. |

## Example: a project file

```json
{
  "output_dir": "C:/work/mygame-assets",
  "cleanup": { "max_tris": 600 },
  "target": { "height": 1.0, "texture_dir": "Textures", "texture_name": "colormap.png" },
  "concept": { "style": "hand-painted fantasy prop, chunky proportions, front view, isolated on white background, no shadow" }
}
```

## Swapping models

**Same node types, other files.** This covers, for example, a different
Z-Image checkpoint or an fp8 Hunyuan. Change the `models` names, then add
entries to `model_files` if you want `check` to offer downloads for them.

**A different model family.** This covers, for example, Flux or Qwen-Image
for concepts, or another image-to-3D model for shapes.

1. Build the workflow in the ComfyUI UI and make sure it runs there.
2. Export it with *Workflow > Export (API)*.
3. Put placeholders in the JSON where the pipeline must inject values:

   | Placeholder | Stage | Value |
   |---|---|---|
   | `{{prompt}}` | concept | full prompt (style suffix included) |
   | `{{seed}}` | all | integer seed |
   | `{{width}}`, `{{height}}` | concept | from `concept.params` |
   | `{{image}}` | shape, revise, textured | uploaded image name (for LoadImage) |
   | `{{denoise}}` | revise | the `--strength` value |
   | `{{prefix}}` | all | output filename prefix (for SaveImage / SaveGLB) |
   | `{{faces}}`, `{{texture}}` | textured | triangle target and texture size |

   A value that is exactly `"{{seed}}"` becomes a number. Inside longer
   strings, placeholders are replaced as text.
4. Set `concept.workflow`, `shape.workflow` or `textured.workflow` to the file path.
5. Run `make_asset.py check` (nodes) and `check --smoke-gpu` (it really runs).

The concept workflow must save one image. The shape workflow must save one
mesh file (GLB/OBJ/PLY). The pipeline takes the first image or mesh in the
job's outputs. Check every new model's license before using it for a game.
