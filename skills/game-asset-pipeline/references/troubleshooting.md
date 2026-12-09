# Troubleshooting

## ComfyUI runs on the integrated GPU

`check` FAILs with an integrated-looking device (small VRAM, "Radeon(TM)
Graphics", Intel).

- Fix: add `--cuda-device <index>` to ComfyUI's launch arguments. The index
  is the discrete GPU's position in PyTorch's device list, often 1 when an
  iGPU exists.
  - ComfyUI Desktop keeps the arguments in
    `%APPDATA%\Comfy Desktop\installations.json` under `"launchArgs"`. Back up
    the file, and close the app before editing it.
- On some AMD systems a job crashes when both GPUs are visible, even if the
  discrete one is chosen. `--cuda-device` hides the other one and fixes that
  too.

## AMD (ROCm on Windows): crash 0xC0000005 during generation

- **Symptom:** ComfyUI dies with a memory access violation on the first
  matrix multiply of a job. The log points into hipBLASLt
  (`hipblasLtMatmulAlgoGetHeuristic`). This was seen with an RX 9070 XT
  (gfx1201), torch 2.12 + ROCm 7.14.
- **Fix:** set the user environment variables `TORCH_BLAS_PREFER_HIPBLASLT=0`
  and `ROCBLAS_USE_HIPBLASLT=0`, then restart ComfyUI. rocBLAS also calls
  hipBLASLt, so both are needed.
- **Cost:** generation gets slower, about 70 s per 1024² Z-Image image on
  that card. Re-test without the variables after ROCm or driver updates.

## Generation is slow

| Cause | Fix |
|---|---|
| The workaround above (AMD) | Re-test without it on newer ROCm versions |
| Not enough VRAM, models swapping | Close other GPU apps, lower the resolution |
| Wrong device | See the iGPU section above |

For a quick test, `--smoke-gpu` uses 512² images and octree 128.

## "ComfyUI rejected the graph"

The server answered 400 because a node or input name doesn't match this
ComfyUI version, or a model file is missing.

- The error body lists the node and the input.
- Update ComfyUI, or fix the names in the config or workflow.
- Then run `check`.

## Models downloaded but `check` says missing

ComfyUI caches its model lists. Refresh the browser UI (press R in the
ComfyUI canvas), or restart ComfyUI.

## Downloads are slow or stop

`env_check.py --download` resumes from `.part` files, so run it again to
continue. Large files from Hugging Face can be slow on a single connection.

## Blender

| Problem | Fix |
|---|---|
| Not found | Set `"blender"` in `~/.game-asset-pipeline.json` |
| Script errors after a Blender update | Run `check --smoke`; it exercises every Blender script |
| Many deprecation warnings | Harmless |

## Output problems

| Problem | Fix |
|---|---|
| Model loads untextured in the game | The atlas must sit at `<glb folder>/<texture_dir>/<texture_name>`, and the uri inside the GLB must match (render.py / check prints it) |
| Model looks dark or black on one side | Backface culling is on and normals point outward. If a face shows inside-out, report the model: the cleanup recomputes normals, so this should not happen |
| Colours shifted on old models after adding a new one | The atlas was regenerated instead of appended. Restore the backup, then colour into the folder that holds the real atlas |
