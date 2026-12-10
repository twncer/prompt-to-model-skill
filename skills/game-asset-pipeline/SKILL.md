---
name: game-asset-pipeline
description: Make game-ready low-poly 3D models (GLB + shared palette texture atlas) from a text prompt, locally, with ComfyUI (Z-Image Turbo concept art, Hunyuan3D-2.1 image-to-3D) and Blender (cleanup, decimation, palette colouring, export). Use when the user asks to create, generate or model a 3D prop/item/asset for a game, wants concept options for one, asks to check or set up the asset pipeline environment, or to test whether it works.
---

# Game asset pipeline

Prompt -> concept images -> user picks one -> 3D shape -> Blender cleanup ->
palette colouring -> GLB with an external shared texture atlas -> preview render.

Everything runs locally: ComfyUI's HTTP API and Blender in background mode.
All scripts are in `scripts/` next to this file. Paths below are relative to
this skill's folder; run the scripts with an absolute path.

## Before anything: environment check

Run once per session before the first job (it takes seconds):

```
python scripts/make_asset.py check
```

Python: any 3.9+. On Windows, `python` may be the Microsoft Store stub; if so,
use ComfyUI's own interpreter (ComfyUI Desktop:
`%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Installs\<name>\ComfyUI\.venv\Scripts\python.exe`).

Read every FAIL/WARN line and its `->` hint. Then:

- **Blender / ComfyUI missing**: tell the user what to install. Don't install
  software yourself unless they ask.
- **ComfyUI not running**: ask the user to start it.
- **Integrated GPU selected**: ComfyUI needs `--cuda-device <n>`. Changing
  launch args is a settings change: explain it and ask first.
- **Models missing**: show the list with sizes and licenses from the output.
  Ask before downloading. Hunyuan3D-2.1's license excludes the EU, UK and
  South Korea, so ask where the user is if you don't know. On a yes, run
  `python scripts/env_check.py --download` in the background (tens of GB).
- **AMD hipBLASLt WARN**: only matters if generation crashes with
  0xC0000005. The fix sets user environment variables. Ask first, and
  restart ComfyUI afterwards.

To prove the whole chain works:

- `check --smoke`: offline Blender test, about 1 minute. It builds a synthetic
  broken mesh and runs cleanup, colour and export on it, then verifies the
  result.
- `check --smoke-gpu`: also runs a small concept image and a 3D shape on the
  GPU, about 2-4 minutes.

Run these after setup, after updating ComfyUI or Blender, or when the user
asks for a test.

## Project format

Read the project's rules before the first job. They go in
`asset-pipeline.json` in the project root (see `references/config.md`).

The defaults match a three.js game:

- GLB with one mesh and one material.
- Base colour from a shared 512² palette atlas at `Textures/colormap.png`,
  next to the GLBs.
- Base at y=0, centred on X/Z, facing +Z, height 1.

If the user's game has its own rules (texture path, height, triangle budget),
write them into `asset-pipeline.json`. Don't pass them as one-off flags.

## The workflow

Show the user every image and render you produce. Wait for their choice
wherever a step below says so.

1. **Concepts.** Run
   `python scripts/make_asset.py concepts <name> "<description>" --count 3`.
   - Write the description as a single object, front view. The configured
     style suffix is appended to it.
   - Ask for chunky, readable shapes. Thin parts (chains, wires, hair-thin
     blades, ribbons) don't survive the 3D and cleanup steps.
   - For several designs, run one `concepts` call per design with its own
     name (`key_a`, `key_b`), 2 options each. Then make one sheet of all of
     them with `scripts/sheet.py`.
   - Send `<name>_sheet.png` to the user. Give a short opinion on which
     options will convert well to 3D, then **wait for their pick.**
   - Each image takes about 10-70 s depending on the GPU. Run long batches in
     the background.
   - **Revisions.** When the user likes a concept but wants changes, run
     `python scripts/make_asset.py revise <name> <base.png> "<full new prompt>" --strength S --count 2`.
     This redraws the base image with the new prompt, keeping its pose,
     layout and colours.
     - Write the full description again with the changes in it. A prompt
       with only the change loses the rest.
     - Pick the strength by how big the change is:
       - 0.3-0.45: small touch-ups (expression, a colour)
       - 0.5-0.65: outfit parts or hair
       - 0.7-0.85: art-style changes (the layout starts to drift)
     - The sheet shows the base as option 1. If the change can't be reached
       without losing what the user liked, say so, and offer a fresh
       `concepts` run with the reworded prompt.
     - Revisions can't make a precise local edit ("only add freckles"). That
       would need an instruction-based edit model (see `references/workflow.md`).
   - Say the gender, age and art style explicitly. Anything not stated is
     the model's choice and can change between runs.
2. **Build.** Run
   `python scripts/make_asset.py build <name> <chosen.png> --pack <folder> [--tris N]`.
   - The shape stage takes about 3 min.
   - Pick a triangle budget from the object's complexity. Simple props need
     300-500 triangles. Detailed ones need 600-900.
   - Use one pack folder per family of assets. All models in a folder share
     one atlas.
3. **Inspect.** Look at `work/<name>/clean.png` (grey shape) and
   `<pack>/<name>.png` (coloured), then send them to the user.
   - Check for torn or twisted parts, spikes, lost features, and wrong
     colours.
   - Check the STAT line: `open_edges=0`, triangles within budget, `min_y=0`.
   - For tuning (`clean --tris`, `--voxel-div`, `--thin-voxels`,
     `shape --seed`, `color --k`), see `references/workflow.md`.
     Re-running `clean`/`color` is cheap. Only `shape` is slow.
   - Characters: see "Characters" in `references/workflow.md`. That covers
     the budget, a smooth face (`clean --face <concept>`), the face decal
     (`--decal face`, `--atlas-size 1024`) and the back view
     (`render --backbase` → `revise` → `color --back`).
4. **Rig (characters).** Run
   `python scripts/make_asset.py rig <name> --pack <folder>`.
   - The concept must be a T-pose: arms straight out, legs apart.
   - Default (humanoid) mode:
     - Builds a 34-bone skeleton: body without fingers, hair chains, skirt
       bones.
     - Skins the model.
     - Retargets clips from Quaternius' Universal Animation Library (CC0).
     - Bakes a spring sway into the hair and the skirt.
     - The clips and the names they get come from `clips.humanoid.json`.
       Match those names to the clip names the game plays.
   - The UAL file ships with the skill (`vendor/ual/`, CC0). `--ual` points
     to another copy.
   - `--mode kenney --template <game_character.glb>` reuses a Kenney
     mini-character game's own 7-bone rig and clips. It is quick, but the
     motion is blocky: arms float half raised while walking.
   - Hair streaming back in run clips is set per clip in `clips.humanoid.json`
     (`"hair"`); the command prints the tip angle range (`HAIR walk tip=..`).
   - Send `<pack>/<name>_clips.png` to the user. Check for:
     - hair flaring out like a cape
     - torn skirts
     - limbs pulling the body along
   - Tuning: `SPRING` in `scripts/blender/rig_humanoid.py`. See
     `references/workflow.md`.
5. **Deliver.**
   - The deliverable is `<pack>/<name>.glb` plus
     `<pack>/<texture_dir>/<texture_name>`.
   - When copying into the game, copy the whole pack folder. Never let it
     overwrite a different atlas that other models already use. If the
     target folder already has one, colour into a copy of that folder so the
     colours are appended (see "Shared atlas" below).
   - Registering the model in the game's code is the user's call. Offer it,
     don't just do it.

## Rules

- **Shared atlas.** The colour step keeps existing atlas cells and only fills
  empty ones. Never delete or regenerate an atlas other models use. Back it up
  before colouring into an existing game folder.
- **Ask before downloads, installs and settings changes.** This covers model
  files, software, ComfyUI launch args, and environment variables.
- **Licenses.** Before using a model the user swaps in, check its license
  with them.
- **Don't pass a bad model off as done.** Some things the pipeline can't
  produce well: thin or intricate parts, characters needing a rig,
  multi-material objects whose back differs from the front. Say so, and
  suggest a simpler concept, a kit model, or a manual fix.
- **Swapping models.** The user can change any model or parameter in
  `asset-pipeline.json`, or point `concept.workflow` / `shape.workflow` at
  their own ComfyUI API-format workflow (`references/config.md`). After a
  change, run `check` and `check --smoke-gpu`.

## References

- `references/workflow.md`: what each stage does and why, tuning knobs,
  known failure modes and their fixes.
- `references/config.md`: every config key, custom workflows and
  placeholders, per-project overrides.
- `references/troubleshooting.md`: GPU and ComfyUI problems (iGPU selection,
  the AMD hipBLASLt crash, slow generation), Blender issues.
