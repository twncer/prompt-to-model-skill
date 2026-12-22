"""Prompt -> game-ready low-poly GLB. One entry point for every stage.

  python make_asset.py check [--smoke] [--smoke-gpu]
  python make_asset.py concepts <name> "<prompt>" [--count N] [--seed-start S] [--no-style]
  python make_asset.py revise <name> <base.png> "<prompt>" [--strength 0.6] [--count 2] [--no-style]
  python make_asset.py build <name> <concept.png> [--pack DIR] [--tris N] [--k N] [--seed S] [--reshape]
  python make_asset.py shape  <name> <concept.png> [--seed S]
  python make_asset.py clean  <name> [--tris N] [--voxel-div V] [--thin-voxels T] [--face concept.png]
  python make_asset.py color  <name> <concept.png> [--pack DIR] [--k N]
  python make_asset.py models [--job character|creature|weapon|prop|organic|architecture|tile]
  python make_asset.py textured <name> <concept.png> [--pack DIR] [--faces N] [--texture PX] [--height H] [--seed S] [--reshape]
  python make_asset.py rig    <name> --pack DIR [--ual UAL1_Standard.glb] [--clips-file clips.json]
  python make_asset.py rig    <name> --pack DIR --mode kenney --template game_char.glb [--shoulder 0.35]
  python make_asset.py attach <name> <weapon> --pack DIR [--bone hand_r] [--grip 0.4] [--tilt 15]
  python make_asset.py render <file.glb> [--texture] [--head] [--backbase]

Files:
  <output_dir>/concepts/<name>_<seed>.png, <name>_sheet.png
  <output_dir>/work/<name>/raw.glb, clean.glb, clean.png
  <output_dir>/<pack>/<name>.glb + <pack>/<texture_dir>/<texture_name>   (the deliverable)
  <output_dir>/<pack>/<name>.png                                          (preview render)

`rig` replaces <pack>/<name>.glb with a skinned, animated version (the static
one is kept as work/<name>/static.glb) and writes <pack>/<name>_clips.png.

`textured` (TRELLIS.2) is the other route: shape + PBR texture in one pass, smooth
shading, its own textures <pack>/<texture_dir>/<name>_{basecolor,mr,normal}.png
instead of a cell of the shared atlas. Use it for characters; `rig` and `attach`
work on its output the same way. `attach` writes <pack>/<name>_armed.glb.

`build` reuses work/<name>/raw.glb when it exists (the 3D stage is the slow one);
pass --reshape to generate it again.
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SCRIPTS, load_config, py_with_pil, run_blender, stat_line, ual_path  # noqa: E402
import comfy_stages  # noqa: E402


def out_root(cfg):
    return Path(cfg["output_dir"]).resolve()


def work(cfg, name):
    d = out_root(cfg) / "work" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def cmd_concepts(cfg, a):
    d = out_root(cfg) / "concepts"
    paths = comfy_stages.make_concepts(cfg, d, a.name, a.prompt, count=a.count, seed_start=a.seed_start,
                                       style=not a.no_style)
    py = py_with_pil()
    if py and len(paths) > 1:
        sheet = d / f"{a.name}_sheet.png"
        subprocess.run([py, str(SCRIPTS / "sheet.py"), str(sheet)] + [str(p) for p in paths], check=True)
    for i, p in enumerate(paths, 1):
        print(f"OPTION {i} {p}")


def cmd_revise(cfg, a):
    d = out_root(cfg) / "concepts"
    paths = comfy_stages.make_revisions(cfg, Path(a.base).resolve(), d, a.name, a.prompt, strength=a.strength,
                                        count=a.count, seed_start=a.seed_start, style=not a.no_style)
    py = py_with_pil()
    if py:
        sheet = d / f"{a.name}_sheet.png"
        subprocess.run([py, str(SCRIPTS / "sheet.py"), str(sheet), str(Path(a.base).resolve())] + [str(p) for p in paths],
                       check=True)
        print(f"SHEET {sheet}  (1 = base, then the revisions)")
    for i, p in enumerate(paths, 2):
        print(f"OPTION {i} {p}")


def cmd_shape(cfg, a):
    return comfy_stages.make_shape(cfg, a.concept, work(cfg, a.name) / "raw.glb", seed=a.seed)


def cmd_clean(cfg, a):
    c, t = cfg["cleanup"], cfg["target"]
    w = work(cfg, a.name)
    raw = next((p for p in (w / "raw.glb", w / "raw.obj", w / "raw.ply") if p.exists()), None)
    if not raw:
        raise SystemExit(f"no raw mesh in {w}; run the shape stage first")
    lines = run_blender(cfg, "cleanup.py", [raw, w / "clean.glb", a.tris or c["max_tris"], c["planar_angle"],
                                            a.voxel_div or c["voxel_div"],
                                            c["thin_voxels"] if a.thin_voxels is None else a.thin_voxels,
                                            t["height"],
                                            c.get("focus_top", 0) if a.focus_top is None else a.focus_top,
                                            c.get("focus_strength", 0.9) if a.focus_strength is None else a.focus_strength,
                                            Path(a.face).resolve() if getattr(a, "face", None) else "",
                                            c.get("face_smooth", 40) if a.face_smooth is None else a.face_smooth,
                                            c.get("face_keep", 0.8) if a.face_keep is None else a.face_keep])
    run_blender(cfg, "render.py", [w / "clean.glb", w / "clean.png"])
    print(f"PREVIEW {w / 'clean.png'}")
    return stat_line(lines, "FINAL")


def cmd_color(cfg, a):
    t = cfg["target"]
    w = work(cfg, a.name)
    pack = out_root(cfg) / (a.pack or "assets")
    run_blender(cfg, "colorize.py", [w / "clean.glb", Path(a.concept).resolve(), pack, a.name,
                                     a.k or cfg["color"]["palette_k"], a.atlas_size or t["atlas_size"], t["atlas_grid"],
                                     t["texture_dir"], t["texture_name"],
                                     cfg["color"].get("smooth", 0) if a.smooth is None else a.smooth,
                                     cfg["color"].get("drop_dark", 0) if a.drop_dark is None else a.drop_dark,
                                     cfg["color"].get("lift", 50) if a.lift is None else a.lift,
                                     a.decal or "", a.decal_cells or "",
                                     Path(a.back).resolve() if a.back else ""])
    glb = pack / f"{a.name}.glb"
    run_blender(cfg, "render.py", [glb, pack / f"{a.name}.png", "texture"])
    print(f"RESULT {glb}")
    print(f"PREVIEW {pack / (a.name + '.png')}")


def cmd_build(cfg, a):
    raw = work(cfg, a.name) / "raw.glb"
    if a.reshape or not raw.exists():
        cmd_shape(cfg, a)
    else:
        print(f"SHAPE reusing {raw} (pass --reshape to regenerate)")
    cmd_clean(cfg, a)
    cmd_color(cfg, a)


def cmd_models(cfg, a):
    import model_catalog
    model_catalog.report(cfg, a.job, a.stage)


def cmd_textured(cfg, a):
    t = cfg["target"]
    w = work(cfg, a.name)
    pack = out_root(cfg) / (a.pack or "assets")
    raw = w / "textured.glb"
    if a.reshape or not raw.exists():
        comfy_stages.make_textured(cfg, a.concept, raw, seed=a.seed, faces=a.faces, texture=a.texture,
                                   upsample=a.upsample)
    else:
        print(f"TEXTURED reusing {raw} (pass --reshape to regenerate)")
    run_blender(cfg, "normalize_textured.py", [raw, pack, a.name, a.height or t["height"], t["texture_dir"]],
                echo_prefixes=("TEXTURE", "EXPORT"))
    glb = pack / f"{a.name}.glb"
    (w / "static.glb").write_bytes(glb.read_bytes())    # `rig` starts from this unrigged copy
    run_blender(cfg, "render.py", [glb, pack / f"{a.name}.png", "texture"])
    print(f"RESULT {glb}")
    print(f"PREVIEW {pack / (a.name + '.png')}")
    if a.head:
        run_blender(cfg, "render.py", [glb, pack / f"{a.name}_head.png", "texture", "head"])
        print(f"PREVIEW {pack / (a.name + '_head.png')}")


def cmd_attach(cfg, a):
    pack = out_root(cfg) / (a.pack or "assets")
    char, weapon = pack / f"{a.name}.glb", pack / f"{a.weapon}.glb"
    for f in (char, weapon):
        if not f.exists():
            raise SystemExit(f"attach: {f} not found (both models must be in the same pack)")
    out = pack / f"{a.out or a.name + '_armed'}.glb"
    run_blender(cfg, "attach_weapon.py", [char, weapon, out, a.bone, a.grip, a.tilt, a.along, a.hand_len],
                echo_prefixes=("ATTACH",))
    sheet = out.with_name(out.stem + "_clips.png")
    run_blender(cfg, "render_clips.py", [out, sheet, a.clips or ""], echo_prefixes=("RENDER", "CLIPS"))
    print(f"RESULT {out}")
    print(f"PREVIEW {sheet}")


def cmd_render(cfg, a):
    src = Path(a.glb).resolve()
    dst = src.with_suffix(".png")
    if a.head:
        dst = src.with_name(src.stem + "_head.png")
    if a.backbase:
        dst = src.with_name(src.stem + "_backbase.png")
    run_blender(cfg, "render.py", [src, dst] + (["texture"] if a.texture else []) + (["head"] if a.head else [])
                + (["backbase"] if a.backbase else []))
    print(f"PREVIEW {dst}")


def cmd_rig(cfg, a):
    rc = cfg.get("rig", {})
    pack = out_root(cfg) / (a.pack or "assets")
    glb = pack / f"{a.name}.glb"
    mode = a.mode or ("kenney" if a.template else rc.get("mode", "humanoid"))
    static = work(cfg, a.name) / "static.glb"
    static.parent.mkdir(parents=True, exist_ok=True)
    if not static.exists():
        static.write_bytes(glb.read_bytes())       # first run: keep the unrigged colour pass
    # rig from the kept static copy, placed beside Textures/ so its texture uri resolves
    src = pack / f".{a.name}.static.glb"
    src.write_bytes(static.read_bytes())
    echo = ("JOINTS", "WEIGHTS", "CLIPS", "CLIP", "EXPORT", "TEMPLATE", "SOURCE", "HAIR", "UAL")
    try:
        if mode == "kenney":
            template = a.template or rc.get("template")
            if not template:
                raise SystemExit("rig: kenney mode needs --template <a rigged character .glb from the game>")
            template = Path(template).expanduser().resolve()
            if not template.exists():
                raise SystemExit(f"rig: template not found: {template}")
            run_blender(cfg, "rig.py", [src, template, glb,
                                        a.shoulder if a.shoulder is not None else rc.get("shoulder", 0.35),
                                        rc.get("blend", 0.03)], echo_prefixes=echo)
        else:
            ual = ual_path(cfg, a.ual)
            if not ual:
                raise SystemExit(
                    "rig: humanoid mode needs the Universal Animation Library GLB (Quaternius, CC0).\n"
                    "  Download 'Universal Animation Library[Standard].zip' (free) from\n"
                    "  https://quaternius.itch.io/universal-animation-library, unzip it and pass\n"
                    "  --ual <...>/Unreal-Godot/UAL1_Standard.glb or set rig.ual in asset-pipeline.json.")
            clips = Path(a.clips_file or rc.get("clips", "clips.humanoid.json"))
            if not clips.is_absolute():
                clips = SCRIPTS.parent / clips
            h = rc.get("humanoid", {})
            run_blender(cfg, "rig_humanoid.py", [src, ual, glb, clips.resolve(), rc.get("fps", 30),
                                                 a.shoulder if a.shoulder is not None else h.get("shoulder", 0.22),
                                                 a.hair_max_x if a.hair_max_x is not None else h.get("hair_max_x", 0.2),
                                                 int(h.get("fill_nearest", True) and not a.no_fill)],
                        echo_prefixes=echo)
    finally:
        src.unlink(missing_ok=True)
    sheet = pack / f"{a.name}_clips.png"
    run_blender(cfg, "render_clips.py", [glb, sheet, a.clips or ""], echo_prefixes=("RENDER", "CLIPS", "HAIR"))
    print(f"RESULT {glb}")
    print(f"PREVIEW {sheet}")


def cmd_check(cfg, a):
    args = [sys.executable, str(SCRIPTS / "env_check.py")]
    if a.smoke:
        args.append("--smoke")
    if a.smoke_gpu:
        args.append("--smoke-gpu")
    sys.exit(subprocess.run(args).returncode)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check")
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--smoke-gpu", action="store_true")

    p = sub.add_parser("concepts")
    p.add_argument("name")
    p.add_argument("prompt")
    p.add_argument("--count", type=int)
    p.add_argument("--seed-start", type=int)
    p.add_argument("--no-style", action="store_true", help="do not append concept.style to the prompt")

    p = sub.add_parser("revise")
    p.add_argument("name")
    p.add_argument("base")
    p.add_argument("prompt")
    p.add_argument("--strength", type=float, default=0.6)
    p.add_argument("--count", type=int, default=2)
    p.add_argument("--seed-start", type=int)
    p.add_argument("--no-style", action="store_true")

    for name in ("build", "shape", "clean", "color"):
        p = sub.add_parser(name)
        p.add_argument("name")
        if name != "clean":
            p.add_argument("concept")
        p.add_argument("--pack")
        p.add_argument("--tris", type=int)
        p.add_argument("--k", type=int)
        p.add_argument("--seed", type=int)
        p.add_argument("--voxel-div", type=float)
        p.add_argument("--thin-voxels", type=float)
        p.add_argument("--reshape", action="store_true")
        p.add_argument("--focus-top", type=float, help="clean: top fraction kept denser (0.3 = a character's head)")
        p.add_argument("--focus-strength", type=float, help="clean: protection of that region, 0..1")
        p.add_argument("--face", help="clean: a character's front concept; smooth and densify the face found in it")
        p.add_argument("--face-smooth", type=int, help="clean: smoothing passes on the dense face (default 40)")
        p.add_argument("--face-keep", type=float, help="clean: face protection in decimation, 0..1 (default 0.8)")
        p.add_argument("--smooth", type=int, help="colour: majority-filter passes (2 for characters)")
        p.add_argument("--drop-dark", type=float, help="colour: ignore darkest pixel fraction (0.3 for lineart)")
        p.add_argument("--decal", help="colour: 'face' or x0,y0,x1,y1 (concept px): project that crop as an image")
        p.add_argument("--back", help="colour: back-view concept; faces turned away are coloured from it")
        p.add_argument("--decal-cells", type=int, help="colour: atlas block size for the decal, in cells (default 4)")
        p.add_argument("--atlas-size", type=int, help="colour: atlas pixels (default 512; 1024 doubles the decal's sharpness)")
        p.add_argument("--lift", type=float, help="colour: cluster tone percentile (70 = lit side)")

    p = sub.add_parser("rig", help="skin a coloured humanoid to the game's skeleton and copy its clips")
    p.add_argument("name")
    p.add_argument("--pack")
    p.add_argument("--mode", choices=("humanoid", "kenney"),
                   help="humanoid: full skeleton + UAL clips + hair/skirt sway (default); kenney: the game's 7-bone rig")
    p.add_argument("--ual", help="humanoid: another UAL1_Standard.glb (default: the one in vendor/ual/)")
    p.add_argument("--clips-file", help="humanoid: clip map json (default clips.humanoid.json)")
    p.add_argument("--template", help="kenney: a rigged character .glb of the game (Kenney mini-character rig)")
    p.add_argument("--shoulder", type=float,
                   help="shoulder joint, fraction of the half width (humanoid default 0.22, kenney 0.35); "
                        "arms that fold into 'wings' when lowered want it smaller")
    p.add_argument("--hair-max-x", type=float,
                   help="humanoid: hair region's x limit, fraction of the half width (default 0.2, 0 = none)")
    p.add_argument("--no-fill", action="store_true",
                   help="humanoid: leave heat-unweighted vertices on spine_02 (old behaviour)")
    p.add_argument("--clips", help="clips in the preview sheet, comma separated")

    p = sub.add_parser("models", help="options for a job: fit, pros/cons, license, installed or not")
    p.add_argument("--job", help="character, creature, weapon, prop, organic, architecture, tile (no value: list jobs)")
    p.add_argument("--stage", default="3d", choices=["3d", "concept"])

    p = sub.add_parser("textured", help="TRELLIS.2: concept -> smooth, PBR-textured GLB in the pack (characters)")
    p.add_argument("name")
    p.add_argument("concept")
    p.add_argument("--pack")
    p.add_argument("--faces", type=int, help="triangle target (default textured.params.faces, 20000)")
    p.add_argument("--texture", type=int, help="texture size in px (default 2048)")
    p.add_argument("--height", type=float, help="model height (default target.height)")
    p.add_argument("--seed", type=int)
    p.add_argument("--reshape", action="store_true", help="run TRELLIS.2 again instead of reusing work/<name>/textured.glb")
    p.add_argument("--head", action="store_true", help="also render a head close-up (characters)")
    p.add_argument("--upsample", type=int, help="shape detail resolution, 1024-2048 in steps of 128 (default textured.params.upsample, 1024)")

    p = sub.add_parser("attach", help="put a weapon from the same pack into a rigged character's hand")
    p.add_argument("name", help="the rigged character")
    p.add_argument("weapon", help="the weapon model's name in the pack")
    p.add_argument("--pack")
    p.add_argument("--bone", default="hand_r")
    p.add_argument("--grip", type=float, default=0.4, help="where the hand holds it, fraction of its height from the base")
    p.add_argument("--tilt", type=float, default=15, help="degrees the tip points up from straight forward (T-pose)")
    p.add_argument("--along", type=float, default=0.5, help="grip point along the hand, fraction of --hand-len")
    p.add_argument("--hand-len", type=float, default=0.07, help="hand length in model units (height 1)")
    p.add_argument("--out", help="output name (default <name>_armed)")
    p.add_argument("--clips", help="clips in the preview sheet, comma separated")

    p = sub.add_parser("render")
    p.add_argument("glb")
    p.add_argument("--texture", action="store_true")
    p.add_argument("--head", action="store_true", help="close-up of the top third: front, 3/4, back")
    p.add_argument("--backbase", action="store_true",
                   help="one 1024² grey back view on white: `revise` it into a back-view concept that matches the mesh")

    a = ap.parse_args()
    cfg = load_config()
    {"check": cmd_check, "concepts": cmd_concepts, "revise": cmd_revise, "build": cmd_build, "shape": cmd_shape,
     "clean": cmd_clean, "color": cmd_color, "rig": cmd_rig, "render": cmd_render, "textured": cmd_textured, "models": cmd_models,
     "attach": cmd_attach}[a.cmd](cfg, a)


if __name__ == "__main__":
    main()
