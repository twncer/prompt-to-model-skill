# game-asset-pipeline

A Claude Code skill that turns a text prompt into a game-ready low-poly 3D
model. Everything runs locally:

1. **Concept art**: ComfyUI + Z-Image Turbo. It generates a few numbered
   options and you pick one.
2. **3D shape**: ComfyUI + Hunyuan3D-2.1 (image to 3D).
3. **Cleanup**: Blender. Removes artifacts, makes the mesh closed and
   manifold, decimates it to a triangle budget with a faceted low-poly look,
   and sets the pivot, scale and facing.
4. **Colour**: Blender. Projects the concept's colours onto the faces,
   reduces them to a small palette, and writes them into a shared 512² atlas.
5. **Export**: one GLB (one mesh, one material) whose texture is a separate
   file, `Textures/colormap.png`, shared by every model in the folder. Plus a
   preview render.

For characters and hero weapons there is a second route, `textured`:
**TRELLIS.2** makes the shape and a PBR texture (base colour,
metallic-roughness, normal map) in one pass, so the model is smooth and looks
like the concept art. Characters then get a humanoid rig with animation clips,
and `attach` puts a weapon in their hand.

Ask Claude for an asset ("make a bronze key with a blue gem, 3 options") and
it runs the steps. It shows you the concepts and renders along the way.

## Requirements

| | |
|---|---|
| ComfyUI | Desktop app or portable, recent version (native Hunyuan3D nodes) |
| Blender | 4.2 or newer |
| GPU | 12-16 GB VRAM recommended. NVIDIA (CUDA) or AMD (ROCm) |
| Disk | ~26 GB for the default models |
| Python | 3.9+ (ComfyUI's own Python works) |

Default models (the skill can download them after you agree):

| File | Size | License |
|---|---|---|
| z_image_turbo_bf16.safetensors | 12.3 GB | Apache-2.0 |
| qwen_3_4b_fp8_mixed.safetensors | 5.6 GB | Apache-2.0 |
| ae.safetensors | 0.3 GB | Apache-2.0 |
| hunyuan_3d_v2.1.safetensors | 7.4 GB | Tencent Hunyuan 3D 2.1 Community License: **not valid in the EU, UK and South Korea** |

Optional, for the `textured` route (about 9 GB):

| File | Size | License |
|---|---|---|
| trellis_2_int8_convrot.safetensors | 5.3 GB | MIT |
| trellis_2_shape_vae_bf16.safetensors | 1.1 GB | MIT |
| trellis_2_texture_vae_bf16.safetensors | 0.9 GB | MIT |
| dino_v3_L_naf_fp32.safetensors | 1.2 GB | Meta DINOv3 License (check it for your use) |
| birefnet.safetensors | 0.4 GB | MIT |

Character rigging uses the Universal Animation Library by Quaternius
(Standard, **CC0**), bundled in `skills/game-asset-pipeline/vendor/ual/`.
Source: https://quaternius.itch.io/universal-animation-library

Every model can be swapped through the config file, including whole
custom ComfyUI workflows. See `skills/game-asset-pipeline/references/config.md`.

## Install

As a plugin: in Claude Code, run

```
/plugin marketplace add twncer/prompt-to-model-skill
/plugin install game-asset-pipeline@game-asset-pipeline
```

Without the plugin system, copy `skills/game-asset-pipeline/` to
`~/.claude/skills/game-asset-pipeline/`.

## Check your setup

```
python skills/game-asset-pipeline/scripts/make_asset.py check
python skills/game-asset-pipeline/scripts/make_asset.py check --smoke
python skills/game-asset-pipeline/scripts/make_asset.py check --smoke-gpu
```

- `check` looks for Blender, the ComfyUI server, the GPU it uses, the
  required nodes and models, and known AMD settings.
- `--smoke` runs the Blender stages on a synthetic broken mesh and verifies
  the result. It takes about 1 minute.
- `--smoke-gpu` also generates a small image and a 3D shape on the GPU. It
  takes about 2-4 minutes.

## Which model for which job

```
python skills/game-asset-pipeline/scripts/make_asset.py models --job organic
```

The skill doesn't force one model. `models` ranks the options in
`model_catalog` (config) by fit for the job (character, creature, weapon, prop,
organic, architecture, tile) and shows pros, cons, license and whether each is
installed. Claude shows this and asks before generating or downloading. Add
your own models to the catalog in `asset-pipeline.json`.

## Use without Claude

```
python scripts/make_asset.py concepts key "a bronze key with a clover-shaped head and a blue crystal" --count 3
python scripts/make_asset.py build key asset-out/concepts/key_1001.png --pack items --tris 800
```

The result is `asset-out/items/key.glb` and
`asset-out/items/Textures/colormap.png`, plus a preview render at
`asset-out/items/key.png`.

## Limits

- Characters must be concepted in a strict T-pose for the rig; `revise`
  cannot move arms. The clips are the UAL Standard set (walk, run, sword
  swings, hit, death): no spear thrusts or two-handed holds.
- Very thin or intricate parts (chains, ribbons, filigree) don't survive the
  3D and cleanup steps. Ask for chunky shapes.
- Palette route: colours come from the front view, so objects whose back looks different get
  front colours on the back.
- Tested on Windows 11 with an AMD RX 9070 XT, ComfyUI 0.47 and Blender 5.3.
  Other setups should work but are untested.

## License

Code: MIT (see `LICENSE`). Bundled animation data
(`skills/game-asset-pipeline/vendor/ual/`): CC0 1.0, by Quaternius.
Downloaded models keep their own licenses (table above).
