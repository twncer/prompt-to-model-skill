# Best result, few tokens

Rules learned from real sessions. Most token waste comes from three things:
big outputs printed into the conversation, images looked at too often or too
large, and slow GPU runs that end in a broken model. Fix those first.

## Decide before you generate

- **Pick the model for the job first** (`make_asset.py models --job ...`, see
  SKILL.md). A wrong route costs a whole concept → 3D → inspect loop.
- **Concept art decides the 3D quality.** Image-to-3D models need a shaded,
  volumetric concept: one object, front or 3/4 view, plain background, soft
  lighting, clear silhouette. Flat vector or cel-shaded art (common with
  "stylized", "cartoon", "illustration") gives flat sheets or garbage in every
  3D model. Put "3D render, soft shading, volumetric" in the prompt and check
  the sheet for flat fills before going on.
- **Concept cheap, 3D once.** Concepts take about 1 min; 3D takes 2-10 min plus
  inspection. Make the user choose on a sheet (2-4 options, one image), then
  run 3D on the chosen one only.
- **Know the model's limits before you run it** (the catalog's `cons`). On
  AMD/ROCm, TRELLIS.2 cuts large-volume models; don't send a whole tree there
  and hope.

## ComfyUI

- **Use the scripts, not hand-built graphs.** `comfy_stages.py` already holds
  tested graphs. Build a graph by hand only for a model the skill doesn't
  wire; then save it as API JSON and point `<stage>.workflow` at it so the
  next run is one command.
- **Never print `/object_info`.** It is megabytes. Query one node:
  `GET /object_info/<NodeType>`, or filter it in a script and print only the
  part you need (an input's range, a model list).
- **Don't print `/history` either.** Pull just the output file names (as
  `common.output_files` does).
- **Long runs in the background.** Run anything over about 2 minutes with
  `run_in_background` and wait for the notification. Don't poll with sleeps or
  repeated reads of the log.
- **Read the log with grep, never whole.** For progress or errors:
  `grep -E "it/s|s/it|Error|Traceback|Fatal" comfyui.log | tail -5`.
- **Kill doomed runs early.** If a step is far slower than usual (TRELLIS
  upsample > 10 s/it where 1-2 s/it is normal), `POST /interrupt`: the result
  will be broken or the server will crash. A watcher loop that greps the log
  and interrupts costs fewer tokens than a 10-minute run plus a restart.
- **Check the raw output before the expensive steps.** Save the raw mesh, look
  at one render, then texture/rig. A broken shape found after texturing wastes
  the whole texture stage.
- **Change one thing per retry** (seed, resolution, concept), and say which.
  Several changes at once tell you nothing when it fails again.
- **Same seed, same input = same result.** Keep seeds in the run notes so a good
  result can be redone at higher quality.
- **Model memory.** ComfyUI keeps the last model loaded. Batch jobs of the same
  model together (all concepts, then all 3D) instead of alternating, which
  reloads gigabytes each time.

## Blender

- **Always** `blender --background --factory-startup --python script.py -- args`.
  `--factory-startup` keeps the user's add-ons and preferences out (a reproducible
  result); `--background` has no UI to wait for.
- **Set every exporter option explicitly** (glTF export options default to the
  user's last export otherwise). Export images as separate files
  (`export_image_format`, `keep_originals`) when the game expects a shared
  `Textures/` folder.
- **One script call per stage, with all the work inside it.** Don't run Blender
  once per small question; each start costs seconds and a log.
- **Scripts print one STAT line**, not the Blender log. `run_blender` keeps only
  STAT/STAGE/FINAL lines; do the same in new scripts (print a summary:
  tris, open edges, size, min_y). Blender's own log is noise.
- **Measure with numbers, look with one image.** The STAT line answers most
  questions (holes, size, budget, floor). Render a preview only to judge looks.
- **Cycles CPU for bakes, few samples.** Emission bakes need 1-4 samples.
  Never render final-quality frames for an inspection.

## Looking at results

- **One contact sheet, not many images.** `sheet.py` and `render.py` put the
  options or views in one image. Each image costs tokens; four separate
  renders cost four times as much.
- **Small previews.** 512-768 px is enough to judge shape and texture. Zoom
  into one region only when something looks wrong.
- **Send the user the same sheet you looked at.** Don't render a second copy
  for them.
- **Ask early.** When the first result is wrong in a way tuning won't fix
  (wrong silhouette, wrong style), show it and ask, instead of trying five
  variations alone.

## Debugging a broken model

- Find which stage breaks it by saving each stage's output (raw shape, remesh,
  texture) and looking at the STAT line of each, before reading library code.
- Test a suspect GPU op in a small standalone script against a CPU or float32
  reference; print one line per test (max error, first bad row). On AMD with an
  iGPU, set `CUDA_VISIBLE_DEVICES`/`HIP_VISIBLE_DEVICES` to the dGPU and use
  `cuda:0`.
- Stop after two or three ruled-out suspects and tell the user what you know,
  what is left, and what a test would cost. Don't sink an hour silently.
