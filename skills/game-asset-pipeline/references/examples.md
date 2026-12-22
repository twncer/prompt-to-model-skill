# Good and bad jobs

Real jobs from this skill's use, what made them work or fail, and what to do
instead. Read the bad ones before a job of the same kind. Add new cases at the
end with the same headings; keep each one short and concrete.

---

## GOOD: anime lancer character (TRELLIS.2, rigged)

**Asked:** a playable anime spear fighter for a three.js game, same quality as
the concept art.

**Result:** smooth 20k-triangle mesh, 2048 base colour + normal map close to the
concept, 34-bone rig with clips, spear attached to the hand. User: "very good
work".

**Why it worked**
- Right model for the job: a character needs face and outfit detail, so the
  textured route (TRELLIS.2), not the palette route. The palette route was tried
  first and rejected ("faceted, texture bad in every way").
- Concept made for 3D: shaded, volumetric anime render, strict T-pose, plain
  background, one figure. Revisions kept to small strength steps.
- Thin model: a T-posed figure stays under the size where TRELLIS.2 breaks on
  AMD (upsample 1024; at 1536 one side got cut).
- Raw shape checked before rigging; rig problems (arm "wings", hand spikes)
  fixed with config knobs (`rig.humanoid`), not by redoing the model.
- The user picked at each step from one contact sheet.

---

## BAD: glowing magical tree (world asset)

**Asked:** a tree for a dark, glowing elf-forest world (green/purple, runes,
everything glows), same quality as the lancer.

**Result:** short, blob-shaped tree; muddy texture with orange smears; no glow
at all. User: "the trees are very bad". Hours spent, no usable model.

**What went wrong, in order**
1. **Flat concept art.** The chosen concept was flat vector art (clean fills, no
   shading). Image-to-3D models read shading as depth: Hunyuan3D built the
   canopy out of flat sheets, TRELLIS.2 gave garbage. Should have been caught on
   the concept sheet, before any 3D run.
2. **Proportions never asked for.** The prompt said "tree", so the model drew a
   short, bushy mushroom-like tree. The game wanted tall and branchy (and scales
   trees 1.5x in height). Say the shape: height to width, trunk, how many
   branches, open or dense canopy.
3. **Wrong model for the job on this machine.** A whole tree is a large closed
   volume. TRELLIS.2 on AMD/ROCm cuts such models (one side and trunk missing,
   black texture). The skill had no warning then; several 5-10 minute runs were
   spent, one crashed ComfyUI. `models --job organic` now says so.
4. **Debugging alone too long.** Many GPU tests ran before the user heard what
   was going on. Stop after two or three ruled-out causes and report.
5. **A makeshift texture passed off as a model.** Fallback: Hunyuan shape plus
   the concept image projected from front and side, then baked.
   - Smart UV project cut the mesh into thousands of tiny islands, so the bake
     looks smeared and noisy.
   - The side projection dragged the red mushrooms at the roots across trunk
     and leaves: the "orange smears".
   - Back and top had no image at all: stretched colour.
   It was shown as "the tree" instead of as an experiment with known flaws.
6. **Glow never built.** Glow needs an emissive map in the GLB (bright parts lit
   regardless of scene light). Only base colour was baked, and under the game's
   ACES tone mapping the cyan/green bits looked dull. The game has no bloom, so
   even emissive parts won't get a halo without a renderer change; this wasn't
   said up front.

**How to do it better (next time)**
- Concept: "3D render, soft shading, volumetric", tall trunk, open canopy with
  branches visible, glowing parts as separate clear shapes (runes, lanterns,
  vines) in 2-3 colours. Reject flat sheets before 3D.
- Run `models --job organic` and tell the user the trade-offs. Options for large
  organic assets, best first while the AMD cut bug stands:
  - Build it in parts that each stay small: trunk + 3-5 canopy clumps (or
    lanterns, vines) made one by one with TRELLIS.2, assembled in Blender.
  - Procedural tree in Blender (geometry nodes or the Sapling add-on) for shape
    and branches, with generated bark/leaf textures. Trees are the classic case
    where procedural beats image-to-3D.
  - Hunyuan3D shape with a proper UV unwrap (few large islands) and a texture
    projected from several generated views (front, back, sides, top), not two.
  - TRELLIS.2 whole, once the cut bug is fixed (test: ComfyUI `--cpu-vae`).
- Glow: make an emissive map from the bright saturated pixels of the base
  colour (or from a mask of the glowing parts) and set `emissiveTexture` +
  `emissiveFactor`. Tell the user a halo needs bloom in the game.
- Show the raw shape first (one grey render), then texture, then glow. Each
  step is a point to stop.

---

## Quick red flags

Stop and fix before going on when you see these:

| Sign | Meaning | Do |
|---|---|---|
| Concept has flat fills, hard outlines, no shading | 3D will be flat sheets | Redraw with "3D render, soft shading" |
| Object fills the frame edge to edge, very bulky | Large-volume risk on TRELLIS.2/AMD | Split into parts or use another route |
| TRELLIS upsample > 10 s/it | Result will be cut or ComfyUI will crash | `POST /interrupt` |
| Raw mesh STAT size much smaller on one axis than the concept | Cut model | Don't texture it |
| UV map with thousands of islands | Smeared bake | Unwrap with seams / fewer islands |
| "Glowing" asset with no emissive texture | Will look dull in game | Build the emissive map |
| Third failed retry | Wrong approach, not wrong seed | Report to the user, propose another route |
