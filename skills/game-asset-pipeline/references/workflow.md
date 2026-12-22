# Workflow in detail

## Stages

| Stage | Tool | Input -> output | Time (RX 9070 XT) |
|---|---|---|---|
| concepts | ComfyUI, Z-Image Turbo | prompt -> 1024² PNGs + numbered sheet | ~70 s / image |
| shape | ComfyUI, Hunyuan3D-2.1 | concept PNG -> raw GLB (~0.7-1.3 M tris) | ~3 min |
| clean | Blender `cleanup.py` | raw -> closed low-poly GLB, unit height | 30-90 s |
| color | Blender `colorize.py` | clean GLB + concept -> textured GLB + atlas | ~10 s |
| render | Blender `render.py` | GLB -> front / iso / top PNG + STAT line | ~5 s |
| textured | ComfyUI, TRELLIS.2 + Blender `normalize_textured.py` | concept PNG -> smooth GLB + 3 PBR textures | ~1 min |
| rig | Blender `rig_humanoid.py` | coloured or textured T-pose GLB -> skinned GLB + clips | 1-2 min |
| attach | Blender `attach_weapon.py` | rigged GLB + weapon GLB -> `<name>_armed.glb` | ~10 s |

On a fast NVIDIA card, concepts take a few seconds each and the shape stage
takes under a minute.

## Concept prompts

- Describe one object, front view, upright. The configured `concept.style`
  suffix adds the rest: isolated on white, no shadow, chunky low-poly look.
- Name the materials and colours: "bronze", "dark iron with bronze bands",
  "glowing blue crystal". The colour step copies the concept's colours.
- Bold shapes convert well. Thin or intricate parts don't: ribbons, chains,
  filigree, open lattices, hair, very thin blades. Hunyuan either fills them
  in or makes a thin fin, which the cleanup then removes.
- The model may read "bow" (the head of a key) as a ribbon. Describe the
  shape you want instead of using jargon.
- Seeds are deterministic: `--seed-start` gives repeatable options.

## Revisions (`revise`)

`revise` is img2img on the concept model:

1. The base image is scaled to the concept size and VAE-encoded.
2. The sampler starts from it with `denoise = strength` instead of from
   empty noise.

Low strength keeps almost everything and high strength keeps only the rough
layout. Each revision run saves its base, strength and prompt in
`<name>_prompt.txt`.

What it is not good at:

- **Local edits**, such as freckles only or a different belt only. The whole
  image is redrawn, so small details elsewhere drift too.
- **Keeping identity across big style changes.** At 0.8 and above it is
  close to a fresh generation.

For precise edits, add an instruction-based edit model, such as
Qwen-Image-Edit or FLUX Kontext, as a `concept.revise_workflow` (API format
with `{{image}}`, `{{prompt}}`, `{{seed}}`, `{{prefix}}`, `{{denoise}}`). Check
its size and license with the user first.

## What the 3D stage sees

Hunyuan3D-2.1 takes **only the image**: one front view through a CLIP-vision
encoder, with no text prompt. Anything not visible in the front view is
guessed, such as a backpack on the back or the back of the hair.

ComfyUI also has `Hunyuan3Dv2ConditioningMultiView` (front, left, back and
right images). It needs the separate multi-view weights (Hunyuan3D-2mv, same
license family). With those, a back-view concept can tell the 3D stage what is
behind the character. This is not wired into the pipeline yet.

## Cleanup steps (`scripts/blender/cleanup.py`)

1. **Weld** vertices: Hunyuan writes split triangles.
2. **Island filter.** Drops pieces that span two or more axes of the
   generation volume while being thin. That is the "slab" artifact Hunyuan
   sometimes puts above or behind the object. Also drops pieces under 2% of
   the largest one.
3. **Repair.** Fixes degenerate and duplicate faces, and faces on edges shared
   by more than two faces (surface-net output has many), then fills holes.
4. **Voxel remesh** at `height / voxel_div`. This is the key step. Decimating
   the raw surface-net mesh directly twists necks and tears facets, and
   collapse stalls at a few thousand triangles. After remeshing, the surface
   is closed and manifold, and decimation behaves.
5. **Thin-fin removal.** Casts a ray inward from every face. Faces whose
   opposite side is closer than `thin_voxels` voxels are fins. Those faces
   plus two rings around them are deleted (the rim, otherwise hole filling
   rebuilds the fin). Small loose pieces are dropped, holes are filled, and
   the mesh is remeshed again. This removed needle spikes on top of a key.
6. **Decimate.** Collapse to 3x the budget, then planar dissolve at
   `planar_angle`, which merges near-flat areas into large facets for the
   low-poly look. Then collapse to the budget.
7. Outward normals, flat shading.
8. **Pivot**: base at 0, centred, scaled to `target.height`. The GLB is y-up,
   facing +Z.

### Tuning knobs

| Symptom | Fix |
|---|---|
| Blobby, details lost | `--tris` higher (e.g. 800 -> 1200), or `--voxel-div 160` |
| Too many triangles for what it is | `--tris` lower, planar dissolve does most of the look |
| Spikes / needles remain | `--thin-voxels 4` |
| A real thin part (blade, handle) got eaten | `--thin-voxels 2` or `0` (off), and maybe `--voxel-div 200` |
| Shape itself wrong (missing part, extra blob) | new `shape --seed N`, or a clearer concept |
| Slab or plate stuck to the model | It touches the model, so the island filter can't drop it: try another seed |

`clean` reuses `work/<name>/raw.glb`, so re-running it costs under a minute.

### Characters

Characters are full of thin parts: hair strands, glasses, skirts, sleeves.
The prop defaults destroy them. The fin removal deletes hair and clothing,
the mesh tears, and the decimation collapses (a torso turned into a pyramid
at 1200 tris).

Start with these settings:

    clean <name> --tris 2500 --voxel-div 160 --thin-voxels 0

- **Don't raise `voxel_div` above about 160 on character raws.** The raw
  surface has thousands of open edges, and a too-fine remesh can't close
  them. At 220 it left about 1300 open edges, and the collapse stalled at
  28k tris.
- Expect the silhouette, limbs, skirt, boots and hair masses to survive.
  Small facial details (glasses, eyes) end up as a few faces and come back
  through the colour step only.
- Things the front view doesn't show (a backpack, the back of the hair) are
  guessed, usually wrongly. See "What the 3D stage sees" above.

## Colour step (`scripts/blender/colorize.py`)

- Projects each face centre onto the concept image, front view along the
  depth axis, with the object's bounding box fitted to the image's object
  mask. It samples a 7x7 median, clusters all samples into `k` colours
  (area-weighted k-means), and gives each face one palette cell.
- The atlas is `atlas_size`² in a `grid`x`grid` layout of flat-colour cells.
  The default is 512² and 8x8, which gives 64 cells of 64 px. UVs point at
  the cell centres, and filtering is nearest.
- **Shared atlas.** If the pack folder already has an atlas, its cells are
  kept. A new colour reuses a cell when every channel is within 0.03,
  otherwise it takes the next empty (pure white) cell. If no cell is left,
  the step stops with ATLAS FULL.
- Back faces get the colour of the front pixel they line up with. This works
  for props, which are mostly symmetric front to back. It fails for objects
  whose back looks different.
- The concept's painted light and shade turn into colour variation across
  faces, which gives a hand-painted look. For flatter colours, use a lower
  `--k`, e.g. 3.
- Material: base colour texture only, metallic 0, roughness 1, backface
  culling on (`doubleSided: false`).
- The exporter embeds the image *and* writes its uri. three.js would load
  the embedded copy and ignore the shared file, so `glb_external_tex.py`
  strips the embedded copy and keeps only the uri.

### Colour options

| Option | Default | Use |
|---|---|---|
| `--k` | 5 | Number of colours. Props use 3-6, characters 8-10 |
| `--smooth N` | 0 | Majority filter over neighbouring faces. Removes the speckle that busy concepts cause. Use 2 for characters |
| `--drop-dark F` | 0 | Ignores the darkest F of each sample so lineart doesn't turn edges black. Use 0.3 for anime or outlined art |
| `--lift P` | 50 | Luminance percentile of a cluster used as its colour. 70 picks the lit tone, because shaded concepts otherwise come out greyish |

Character starting point:

    color <name> <concept> --k 9 --smooth 2 --drop-dark 0.3 --lift 70

The object mask is the image minus the near-white background connected to
the border. White hair or clothing inside the silhouette still counts as
the object. White highlights inside a gem now count too, so a gem can come
out lighter than with a plain "not white" mask.

### Faces: use a decal, not more triangles

With one flat colour per triangle, a face is unreadable at any sensible
budget. At 5000 tris the head had about 1200 triangles and still looked
broken. More triangles even made it worse, because thin geometry such as
glasses rims turns into spikes.

`--decal face` fixes this:

- It finds the face in the concept: skin-coloured pixels in the top of the
  silhouette, central band.
- It copies a square crop of that area into a free 4x4-cell block of the
  atlas (256 px at 512²).
- It UV-projects that block onto the model's front-facing triangles in the
  same area.

The eyes, glasses and mouth come straight from the concept art. The model
still has one material and one texture.

Character starting point:

    clean <name> --tris 3500 --voxel-div 160 --thin-voxels 0 --face <concept>
    color <name> <concept> --atlas-size 1024 --k 13 --smooth 2 --drop-dark 0.3 --lift 70 \
          --decal face --back <back concept>

To judge the face, use `render <glb> --texture --head` (front, 3/4 and back
close-ups).

**`clean --face <concept>`: a smooth face under the decal.** Hunyuan3D carves
painted anime eyes, glasses and mouth into the surface as dents, and the nose
as a ridge. A decal on that surface folds: round glasses come out broken. With
`--face`:
- the face is found in the concept (the topmost run of skin-coloured rows; a
  bare midriff or neck further down is left out);
- on the dense voxel surface, the vertices there that look forward are
  smoothed `--face-smooth` times (default 40; 60 for a chibi face). The weight
  fades out at the ellipse's edge and on the back of the head;
- the same weights protect the face in decimation (`--face-keep`, 0..1), so it
  keeps more triangles.
Do not smooth the sparse, decimated mesh instead: the triangles there are
folded sideways too, and the dents stay.

**Decal size.** The decal block is 4x4 atlas cells: 256 px with the default
512 atlas, 512 px with `--atlas-size 1024`. `--decal face` crops the face only.
To also carry a collar or chest detail (runes, a tie), pass the region in
concept pixels, `--decal x0,y0,x1,y1`, and use the 1024 atlas so the face stays
sharp. The crop is resampled bilinearly. Every model in a pack shares one atlas,
so pick the size per pack.

A `--focus-top` option (protect the whole top of the model during decimation)
exists, but it stalled the collapse at about 10k tris and distorted the limbs
on a character raw. Use `--face`.

### The back: a back-view concept made from the mesh

Without help, the back is coloured from the front projection, so skin and
outline colours land on the back of the head. Pass a back-view image with
`--back`: faces turned away from the front are then coloured from it
(mirrored left to right).

Do not generate the back view from text alone. A fresh image does not match
the mesh. In one test it drew a backpack the mesh does not have, which
painted brown over the hair. Make it from the mesh instead:

    render <work>/clean.glb --backbase          # light grey back view on white, 1024²
    revise <name>_back <work>/clean_backbase.png "<anime back view prompt>" --strength 0.7 --no-style
    color <name> <front concept> --k 13 --smooth 2 --drop-dark 0.3 --lift 70 --decal face --back <chosen back>

The base has to be light. img2img keeps the base's values, so a grey base
gives grey hair.

Colours are clustered with extra weight on hue (warm/cool and green/magenta).
This keeps a skin shadow and a grey of the same brightness apart. Two views
need more colours: use `--k 12` or `--k 13` for a character.

## Textured route (`textured`, TRELLIS.2)

    textured <name> <concept.png> --pack <folder> [--faces 20000] [--texture 2048] [--height 1] [--head]

Why it exists: on the palette route a character comes out faceted, lumpy at
the neck and collar (the Hunyuan raw is stair-stepped there and front hair
strands fuse with the collar) and one flat colour per triangle cannot carry
anime line art, faces or motifs. More triangles or tuning did not fix it.

What the graph does (`comfy_stages.textured_graph`, after ComfyUI's
`3d_pixal3d_trellis2_image_to_model` template, TRELLIS.2 branch):
1. BiRefNet removes the background; the object is cropped to 1024² on black.
2. DINOv3 conditions TRELLIS.2: sparse structure (32³) -> shape -> upsampled
   shape -> texture voxels.
3. Remesh (512, solid) -> decimate to `faces` -> smooth normals -> UV unwrap ->
   bake base colour + metallic/roughness from the voxels and a normal map
   from the remeshed surface -> GLB.
4. `normalize_textured.py` scales it to `--height`, puts the base at 0,
   writes `Textures/<name>_basecolor.png`, `_mr.png`, `_normal.png` and
   strips the embedded copies (three.js would load those instead).

Notes:
- Runs on AMD/ROCm with the int8 model (RX 9070 XT, about 1 min).
- `upsample` 1536 cut everything past one x value off a wide T-pose (one arm,
  half a leg; same on three seeds, the raw mesh already cut). 1024 keeps the
  whole body. Lower it again if a flat cut shows up.
- The back is made up by the model; no back-view concept is needed.
- **AMD/ROCm (ComfyUI 0.47.5): large models come out cut.** Full trees (bushy or
  tall and branchy), big canopies and similar large volumes come out with one
  side and the trunk missing, and a black texture. The cut is already in the raw
  shape decode; the structure stage (32³ voxels) is complete. The lancer at 1024
  was fine, at 1536 it was cut too: thin models stay under the limit. The single
  GPU ops tested (attention, unique, sort/searchsorted, int8 and fp16 matmul)
  match their references, so the cause is not found yet; next test is ComfyUI
  with `--cpu-vae`. Until then: use the palette route for organic/large assets,
  or split them into smaller parts. Bulky concepts also make the upsample crawl
  (about 25 s per step instead of 1-2 s) and can abort ComfyUI in
  `VaeDecodeShapeTrellis`: if a step is >10 s/it, `POST /interrupt`.
- Eye colour can drift from the concept (gold came out teal).
- Weapons: `--faces 4000 --texture 1024`, `--height` relative to the
  character (1.15 for a spear a bit taller than him).

## Weapon in hand (`attach`)

    attach <character> <weapon> --pack <folder> [--bone hand_r] [--grip 0.4] [--tilt 15]

Works on the glTF directly: the weapon's mesh, material and textures are
appended and a node holding it becomes the child of the bone, so clips need
no change. In the T-pose the grip point is half a hand (`--along 0.5` of
`--hand-len 0.07`) past the wrist, and the weapon's length axis points
forward, `--tilt` degrees up. With the arm down the fist still points forward,
so a spear rests pointing ahead in idle, stands upright in walk, and swings
with the sword clips. There is no thrust or two-handed clip in the UAL set.

## Rig step, humanoid mode (`scripts/blender/rig_humanoid.py`, default)

    rig <name> --pack <folder> [--ual <UAL1_Standard.glb>] [--clips-file clips.json]

**Source:** Universal Animation Library by Quaternius, CC0 1.0.
- The free "Standard" zip (15 MB, 45 animations) has 43 clips on one
  65-bone rig.
- Bundled as `vendor/ual/UAL1_Standard.glb` with its `License.txt`. The
  original is at https://quaternius.itch.io/universal-animation-library
  (`Unreal-Godot/UAL1_Standard.glb` in the zip).

**Skeleton (34 bones):**
- `root`
- UAL body bones without fingers: pelvis, spine_01-03, neck_01, Head,
  clavicle/upperarm/lowerarm/hand, thigh/calf/foot/ball
- `hair_01-03` down the back, `hairL_01-02` and `hairR_01-02` at the
  sides
- `skirt_f/b/l/r`

**Settings found on a T-posed anime character** (`rig.humanoid.*`):
- `shoulder` 0.22 (was 0.35): at 0.35 the joint sat a third of the way down
  the upper arm, the part inside it stayed with the clavicle, and lowered arms
  grew flat "wings".
- `hair_max_x` 0.2: the "hangs behind the body" hair test had no x limit, so
  the back half of the T-posed arms was weighted to hair bones and stayed up.
- `fill_nearest` on: the heat solve left 115 vertices unweighted on a TRELLIS
  mesh (small islands at the hands); on `spine_02` they stayed at the T-pose
  hands and stretched into long spikes.
Both the palette and the textured lancer rig cleanly with these.

**Joints:** measured from the mesh, the same way as Kenney mode. Elbow and
wrist sit at fixed fractions of the arm. Knee and ankle use fractions of the
crotch height. Toes come from the front of the feet. The `JOINTS` and `HAIR`
lines print what was found.

**Weights:**
- Blender's heat weights don't solve on a decimated mesh (thin triangles), or
  on a model about 1 unit tall. They are solved on a voxel-remeshed proxy
  (voxel 0.008 x height) at 10x scale, then transferred to the real mesh by
  nearest surface.
- Hair is then re-weighted to its own bones:
  - vertices behind the body ("split_y")
  - vertices beside it under the arms ("side_x")
- Skirt: the ring between hip and hem, outside the leg cores, goes to the
  skirt bones by angle.
- Each vertex keeps its 4 largest weights.

**Retarget:**
- For every body bone, the world-space rotation change from UAL's
  `A_TPose` is applied to our bone's rest rotation.
- Positions follow our own bone lengths. The pelvis offset is scaled by the
  hip-height ratio.
- `"mirror": true` swaps left and right; the left attack is the mirrored
  sword swing.
- This works because both rigs face the same way and are both in a T-pose.
  The script checks that `A_TPose` really is a T-pose.

**Hair and skirt sway:**
- Each spring bone's tail is a damped particle pulled toward where the
  animated parent would put it.
- That target is blended with the rest direction (`hang`). Hair keeps
  hanging along the back when the body leans, instead of swinging out like
  a cape.
- The angle from the kinematic direction is clamped (`max angle`), so it
  never folds into the body.
- Looping clips are simulated twice and the second pass is kept, so the
  loop seam does not jump.

| SPRING value | Effect |
|---|---|
| stiffness | higher = follows faster, less lag |
| damping | higher = less overshoot and wobble |
| max angle | how far it may swing |
| hang | how much it prefers hanging down |

**Hair while running.** A run clip runs in place, so no air pushes the hair
back. A clip in `clips.humanoid.json` can carry
`"hair": {"lift": 59, "flutter": 7, "steps": 2, "stiffness": 0.5, "damping": 0.55}`:
- the hanging direction of the spring bones tilts back by `lift` degrees from
  vertical (most at the tips, less at the roots, the side locks and the skirt);
- a wave of +-`flutter` degrees runs down the chain, `steps` times per loop;
- `stiffness` and `damping` override the springs for that clip. The run's
  bounce is close to the springs' own frequency, and with the idle values the
  hair swings 11-64 degrees instead of the asked range.
`render_clips.py` prints the result for each clip: `HAIR walk tip=42..61 deg`
(the tip bone's angle from vertical over the clip). `[view=side]` renders the
contact sheet from the side. The defaults: walk 42-61, sprint 45-67,
walk-slow 22-34, idle 0-2.

**Clip map:** `clips.humanoid.json` lists, for each clip, the game clip
name, the UAL source clip, whether it loops, whether it is mirrored and
optional `hair` settings (see above).

Defaults for a three.js game that plays idle, walk, die and one attack per
class:
- idle ← Idle_Loop
- walk ← Jog_Fwd_Loop (characters move about 4 body heights/s; Walk_Loop
  would slide)
- die ← Death01
- attack-melee-right ← Sword_Attack
- attack-melee-left ← Sword_Attack, mirrored
- holding-both-shoot ← Spell_Simple_Shoot
- extras: hit, sprint, walk-slow

**Output:**
- `<pack>/<name>.glb`: 1 skinned mesh, 1 material, external atlas.
- Clips are written straight into the glTF:
  - Node TRS comes from the deformation, so it does not depend on how
    Blender's exporter orients bones.
  - LINEAR keys at 30 fps.
  - Tracks that never leave the rest value are dropped. Only the pelvis
    keeps a translation track.
- The mage's file is about 670 KB with 9 clips.

**Performance:** GPU skinning still uses at most 4 bones per vertex.
34 bones means 34 matrices per character per frame, about 2 KB, which is
negligible. The mixer evaluates about 32 tracks per clip.

**Limits:**
- The sway is baked. It follows each clip's own motion, not the player's
  real turns and stops; that needs a runtime spring in the game's renderer.
- Chibi proportions: the arms are short, so hands come close to the head in
  some poses.
- The attack clips are 1.5 s long. If the game's attack is shorter, trim
  the clip or play it faster in the game.

## Rig step, Kenney mode (`--mode kenney`, `scripts/blender/rig.py`, `scripts/gltf_anim.py`)

    rig <name> --pack <folder> --template <game_character.glb>

The rig step uses the game's own skeleton, not a generic one. The template
is a rigged character GLB from the game. The supported rig is Kenney's
mini-character rig:

- bones `root`, `torso`, `head`, `arm-left`, `arm-right`, `leg-left`,
  `leg-right`
- no rest rotations, arms out (T-pose)
- 32 clips at 24 fps: idle, walk, die, attack-melee-left/right,
  holding-both-shoot and more

The step works like this:

1. **Joints are measured from the mesh:**
   - crotch: the lowest height where the mesh crosses the centre line
   - legs: the centroid of each side below the crotch
   - arms: the axis of the outer quarter of the width
   - shoulder: `--shoulder` × half width
   - neck: the top of the arm tube
   - The `JOINTS` line prints all of them.
2. **The bones are built exactly vertical with roll 0.** They then export
   with identity rest rotations, the same as the template.
3. **Weights are set by region and blended over a band at each joint:**
   - A vertex belongs to an arm only if it is beyond the shoulder *and*
     close to the arm's axis. Hair hanging beside the body stays on the
     torso.
   - A vertex belongs to a leg only if it is below the crotch *and* close to
     that leg's axis. A skirt or long hair stays on the torso and does not
     tear between the legs.
   - Above the neck it goes to the head; everything else goes to the torso.
4. **Export, then copy the clips with `gltf_anim.copy_animations`:**
   - Rotation keys are copied as they are; with identity rests on both
     sides they mean the same thing.
   - Translation keys are re-based on our rest positions and scaled by the
     height ratio, so a jump or a fall is the same size relative to the
     body.

Outputs:

- `<pack>/<name>.glb`: the rigged model. It replaces the coloured static
  file, which is kept as `work/<name>/static.glb`. Re-running `rig` starts
  from that kept copy.
- `<pack>/<name>_clips.png`: one row per clip.

Notes:

- The rigged GLB has 1 skinned mesh, 1 material, the same atlas, and
  `Textures/colormap.png` external.
- Blender's importer adds bone-shape helper meshes. `render.py` ignores
  them, and they are not in the file.
- Bones that a clip does not key keep the previous clip's pose in Blender's
  preview. three.js resets them. The preview script resets the pose before
  each clip.
- **Game scale.** If the game scales characters by width (a common
  "hitbox = drawn body" rule), a T-pose character that is narrower than the
  template, relative to its height, is drawn taller. Compare the width to
  height ratio with the template's before delivering. Example: Kenney is
  about 1.06, the chibi mage 0.79, which makes her about 35 % taller in the
  game.

### Colouring into an existing game folder

To make a new model share an atlas the game already has, point `--pack` at
the game's folder (an absolute path works), or at a copy of it. Back up the
atlas first. The existing colours stay where they are, and new ones go into
free cells.

## Checks before delivering

The `render` STAT line:

- `open_edges=0`
- `tris` at or under the budget
- `min_y=0.000`
- `center_xz` about 0
- `size_xyz` with y equal to the target height
- `materials=1` after colouring
- textured route: `materials=1` and the three `Textures/<name>_*.png` reported `found`

Also look at the renders: front for the silhouette, iso for depth, top for
the footprint.

## Known limits

- **Animation set.** Clips come from the UAL "Standard" set: walking,
  running, sword swings, hits, death. Weapon-specific moves (spear thrusts,
  two-handed holds, bows) need another clip source or Mixamo.
- **Multi-part objects that must stay separate.** Voxel remesh fuses parts
  that touch, and the thin and small-piece filters drop floating parts under
  5% of the main body.
- **Hard-surface precision** (exact bevels, perfect symmetry) is better made
  by hand.
