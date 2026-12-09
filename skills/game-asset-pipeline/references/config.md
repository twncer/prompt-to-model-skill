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
| `cleanup.max_tris` | 800 | Triangle budget |
| `cleanup.planar_angle` | 5 | Planar dissolve angle (degrees) |
| `cleanup.voxel_div` | 120 | Remesh voxel = height / this |
| `cleanup.thin_voxels` | 3 | Fin removal threshold in voxels, 0 = off |
| `color.palette_k` | 5 | Colours per model |
| `target.height` | 1.0 | Model height after scaling |
| `target.texture_dir`, `texture_name` | `Textures`, `colormap.png` | Atlas path relative to the GLB (written into the GLB as its uri) |
| `target.atlas_size`, `atlas_grid` | 512, 8 | Atlas pixels and cells per side |
| `model_files` | the 4 default files | Name, folder, size, URL and license used by `check` / `--download` |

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
for concepts, or TRELLIS.2 for shapes.

1. Build the workflow in the ComfyUI UI and make sure it runs there.
2. Export it with *Workflow > Export (API)*.
3. Put placeholders in the JSON where the pipeline must inject values:

   | Placeholder | Stage | Value |
   |---|---|---|
   | `{{prompt}}` | concept | full prompt (style suffix included) |
   | `{{seed}}` | both | integer seed |
   | `{{width}}`, `{{height}}` | concept | from `concept.params` |
   | `{{image}}` | shape, revise | uploaded image name (for LoadImage) |
   | `{{denoise}}` | revise | the `--strength` value |
   | `{{prefix}}` | both | output filename prefix (for SaveImage / SaveGLB) |

   A value that is exactly `"{{seed}}"` becomes a number. Inside longer
   strings, placeholders are replaced as text.
4. Set `concept.workflow` or `shape.workflow` to the file path.
5. Run `make_asset.py check` (nodes) and `check --smoke-gpu` (it really runs).

The concept workflow must save one image. The shape workflow must save one
mesh file (GLB/OBJ/PLY). The pipeline takes the first image or mesh in the
job's outputs. Check every new model's license before using it for a game.
