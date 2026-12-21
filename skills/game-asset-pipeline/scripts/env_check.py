"""Check that everything the pipeline needs is in place, optionally run a smoke test.

Usage:
  python env_check.py                 programs, server, GPU, nodes, models, settings
  python env_check.py --smoke         + offline Blender test (cleanup, colour, export)
  python env_check.py --smoke-gpu     + a tiny concept image and a small 3D shape on the GPU
  python env_check.py --download      download missing default models (asks nothing: only
                                      run it after the user agreed to the sizes listed)
  python env_check.py --json          machine-readable result

Exit code 0 when there is no FAIL.
"""
import argparse
import json
import os
import platform
import re
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import Comfy, find_blender, load_config, run_blender, stat_line  # noqa: E402
import comfy_stages  # noqa: E402

RESULTS = []


def report(status, check, detail="", fix=""):
    RESULTS.append({"status": status, "check": check, "detail": detail, "fix": fix})
    line = f"[{status:4}] {check}"
    if detail:
        line += f": {detail}"
    print(line, flush=True)
    if fix and status != "PASS":
        for ln in fix.splitlines():
            print(f"         -> {ln}", flush=True)


def gb(n):
    return f"{n / 1e9:.1f} GB"


# ---------------------------------------------------------------- checks

def check_python():
    ok = sys.version_info >= (3, 9)
    report("PASS" if ok else "FAIL", "Python", platform.python_version(), "Python 3.9 or newer is needed.")


def check_blender(cfg):
    exe = find_blender(cfg)
    if not exe:
        report("FAIL", "Blender", "not found",
               "Install Blender 4.2+ (blender.org), or set \"blender\" to blender.exe in asset-pipeline.json.")
        return False
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=120).stdout
    except Exception as e:  # noqa: BLE001
        report("FAIL", "Blender", f"{exe} does not start: {e}")
        return False
    m = re.search(r"Blender (\d+)\.(\d+)", out)
    ver = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    ok = ver >= (4, 2)
    report("PASS" if ok else "FAIL", "Blender", f"{ver[0]}.{ver[1]} at {exe}",
           "Blender 4.2 or newer is needed (glTF exporter options, voxel remesh).")
    return ok


def comfy_install_hint():
    if platform.system() == "Windows":
        cfgp = Path(os.environ.get("APPDATA", "")) / "Comfy Desktop" / "installations.json"
        if cfgp.is_file():
            return "ComfyUI Desktop is installed but not running: start it and wait for the UI to load."
    return "Install ComfyUI (Desktop app or portable, comfy.org) and start it."


def check_comfy(cfg):
    comfy = Comfy(cfg)
    stats = comfy.alive()
    if not stats:
        report("FAIL", "ComfyUI server", f"no answer at {comfy.url}", comfy_install_hint() +
               "\nIf it runs on another port, set comfyui.url in asset-pipeline.json.")
        return None
    s = stats["system"]
    report("PASS", "ComfyUI server", f"v{s.get('comfyui_version')} at {comfy.url}, torch {s.get('pytorch_version')}")
    return stats


def check_gpu(stats):
    devs = stats.get("devices", [])
    if not devs:
        report("FAIL", "GPU", "ComfyUI reports no device")
        return None
    d = devs[0]
    name, vram = d.get("name", ""), d.get("vram_total", 0)
    if d.get("type") == "cpu":
        report("FAIL", "GPU", f"ComfyUI runs on the CPU ({name})",
               "Install the GPU build of ComfyUI (NVIDIA: CUDA, AMD: ROCm/win-amd).")
        return d
    integrated = vram < 6e9 or re.search(r"Radeon\(TM\) Graphics|Intel|UHD|Iris", name)
    if integrated:
        report("FAIL", "GPU", f"ComfyUI uses {name} ({gb(vram)}), which looks like an integrated GPU",
               "Make ComfyUI use the discrete GPU: add --cuda-device <index> to its launch arguments\n"
               "(ComfyUI Desktop: Settings > Server config / installations.json \"launchArgs\").")
    elif vram < 12e9:
        report("WARN", "GPU", f"{name}, {gb(vram)} VRAM",
               "Under 12 GB: lower concept.params width/height and shape.params octree if jobs fail.")
    else:
        report("PASS", "GPU", f"{name}, {gb(vram)} VRAM")
    return d


def check_amd_settings(gpu):
    """Known issue: ROCm 7 PyTorch on Windows + RDNA4 crashes inside hipBLASLt."""
    if not gpu or platform.system() != "Windows":
        return
    if not re.search(r"AMD|Radeon", gpu.get("name", "")):
        return
    need = {"TORCH_BLAS_PREFER_HIPBLASLT": "0", "ROCBLAS_USE_HIPBLASLT": "0"}
    user_env = {}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for var in need:
                try:
                    user_env[var] = winreg.QueryValueEx(k, var)[0]
                except FileNotFoundError:
                    pass
    except Exception:  # noqa: BLE001
        pass
    missing = [v for v, val in need.items() if user_env.get(v, os.environ.get(v)) != val]
    if missing:
        report("WARN", "AMD hipBLASLt workaround", "not set: " + ", ".join(missing),
               "Only needed if ComfyUI crashes with an access violation (0xC0000005) during generation.\n"
               "Fix: set user environment variables TORCH_BLAS_PREFER_HIPBLASLT=0 and ROCBLAS_USE_HIPBLASLT=0,\n"
               "then restart ComfyUI. Ask the user before changing environment variables.")
    else:
        report("PASS", "AMD hipBLASLt workaround", "set")


def check_launch_args(stats):
    argv = stats["system"].get("argv", [])
    if "--cuda-device" in argv:
        report("INFO", "ComfyUI launch args", "--cuda-device " + argv[argv.index("--cuda-device") + 1])


def check_nodes(cfg):
    comfy = Comfy(cfg)
    try:
        info = comfy.get_json("/object_info", timeout=60)
    except Exception as e:  # noqa: BLE001
        report("FAIL", "ComfyUI nodes", f"/object_info failed: {e}")
        return None
    for stage in ("concept", "revise", "shape", "textured"):
        bad = "WARN" if stage in comfy_stages.OPTIONAL_STAGES else "FAIL"
        try:
            need = comfy_stages.required_nodes(cfg, stage)
        except Exception as e:  # noqa: BLE001
            report(bad, f"{stage} workflow", f"cannot read: {e}")
            continue
        missing = [n for n in need if n not in info]
        src = (cfg["concept"].get("revise_workflow") if stage == "revise" else cfg[stage].get("workflow")) or "built-in graph"
        if missing:
            report(bad, f"{stage} nodes", f"missing {', '.join(missing)} ({src})",
                   "Update ComfyUI, or install the custom node pack that provides them."
                   + (" Only `textured` needs them." if stage == "textured" else ""))
        else:
            report("PASS", f"{stage} nodes", f"{len(need)} node types available ({src})")
    return info


def check_models(cfg, info, download=False):
    """Default graphs: check each configured model file is visible to ComfyUI."""
    comfy = Comfy(cfg)
    known = {m["file"]: m for m in cfg.get("model_files", [])}
    missing = []
    for stage, reqs in comfy_stages.DEFAULT_REQUIREMENTS.items():
        if cfg[stage].get("workflow"):
            report("INFO", f"{stage} models", "custom workflow: model files are not checked, "
                   "the --smoke-gpu test will show whether it runs")
            continue
        bad = "WARN" if stage in comfy_stages.OPTIONAL_STAGES else "FAIL"
        for node, inp, key in reqs:
            want = cfg[stage]["models"][key]
            options = []
            if info and node in info:
                spec = info[node]["input"]["required"].get(inp, [[]])
                options = spec[0] if isinstance(spec[0], list) else spec[1].get("options", []) if len(spec) > 1 else []
            if want in options:
                report("PASS", f"model {want}", f"{stage}, found by {node}")
            else:
                m = known.get(want)
                if m:
                    report(bad, f"model {want}", f"{stage}, missing ({gb(m['bytes'])}, license: {m['license']})",
                           f"Download to <models>/{m['folder']}/ from {m['url']}\n"
                           "or rerun with --download after the user agrees.")
                    missing.append(m)
                else:
                    report(bad, f"model {want}", f"{stage}, missing and no download URL in config",
                           "Put the file in the ComfyUI models folder it belongs to, or fix the name in config.")
    if missing:
        total = sum(m["bytes"] for m in missing)
        report("INFO", "missing download size", gb(total))
        if download:
            dl_models(cfg, comfy, missing)
    return missing


def dl_models(cfg, comfy, items):
    base = comfy.models_dir(cfg)
    if not base:
        report("FAIL", "download", "cannot tell where ComfyUI keeps models",
               "Set comfyui.models_dir in asset-pipeline.json.")
        return
    for m in items:
        dst = Path(base) / m["folder"] / m["file"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_suffix(dst.suffix + ".part")
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(m["url"], headers={"Range": f"bytes={have}-"} if have else {})
        print(f"downloading {m['file']} ({gb(m['bytes'])}) -> {dst}", flush=True)
        t0, last = time.time(), 0
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have else "wb") as f:
            while True:
                chunk = r.read(8 << 20)
                if not chunk:
                    break
                f.write(chunk)
                have += len(chunk)
                if time.time() - last > 15:
                    last = time.time()
                    print(f"  {gb(have)} / {gb(m['bytes'])}  {have / 1e6 / (time.time() - t0 + 1e-9):.1f} MB/s", flush=True)
        if m.get("bytes") and part.stat().st_size != m["bytes"]:
            report("FAIL", f"download {m['file']}", f"size {part.stat().st_size} != {m['bytes']}; rerun to resume")
            continue
        part.replace(dst)
        report("PASS", f"download {m['file']}", str(dst))
    report("INFO", "downloads", "ComfyUI may need a refresh (or restart) to list new models")


# ---------------------------------------------------------------- smoke tests

def glb_json(path):
    b = Path(path).read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    return json.loads(b[20:20 + n])


def smoke_offline(cfg):
    tmp = Path(tempfile.mkdtemp(prefix="asset-smoke-"))
    c, t = cfg["cleanup"], cfg["target"]
    budget = 300
    try:
        run_blender(cfg, "smoke_inputs.py", [tmp])
        lines = run_blender(cfg, "cleanup.py", [tmp / "raw.glb", tmp / "clean.glb", budget, c["planar_angle"],
                                                c["voxel_div"], c["thin_voxels"], t["height"]])
        fin = stat_line(lines, "FINAL")
        thin = stat_line(lines, "THIN")
        isl = stat_line(lines, "ISLANDS")
        lines = run_blender(cfg, "render.py", [tmp / "clean.glb", tmp / "clean.png"])
        st = stat_line(lines, "STAT")
        sx, sy, sz = (float(v) for v in st["size_xyz"].split(","))
        tris = int(st["tris"])
        problems = []
        if int(st["open_edges"]) != 0:
            problems.append(f"{st['open_edges']} open edges")
        if not (budget * 0.5 <= tris <= budget):
            problems.append(f"{tris} tris for a budget of {budget}")
        if abs(sy - t["height"]) > 0.01 or abs(float(st["min_y"])) > 0.01:
            problems.append(f"height {sy} / base {st['min_y']}")
        if int(isl.get("dropped_faces", 0)) == 0:
            problems.append("the slab and speck islands were not dropped")
        if int(thin.get("faces", 0)) == 0 or abs(sx / sy - 0.667) > 0.04:
            problems.append(f"thin fin not removed (width/height {sx / sy:.3f}, expected ~0.667)")
        report("FAIL" if problems else "PASS", "smoke: cleanup",
               "; ".join(problems) or f"{tris} tris, closed, base at 0, slab/speck/fin removed")

        pack = tmp / "pack"
        lines = run_blender(cfg, "colorize.py", [tmp / "clean.glb", tmp / "concept.png", pack, "smoke-a", 2,
                                                 t["atlas_size"], t["atlas_grid"], t["texture_dir"], t["texture_name"]])
        pal = [ln for ln in lines if ln.startswith("PALETTE")]
        run_blender(cfg, "colorize.py", [tmp / "clean.glb", tmp / "concept.png", pack, "smoke-b", 2,
                                         t["atlas_size"], t["atlas_grid"], t["texture_dir"], t["texture_name"]])
        j = glb_json(pack / "smoke-a.glb")
        problems = []
        uri = f"{t['texture_dir']}/{t['texture_name']}"
        imgs = j.get("images", [])
        if len(imgs) != 1 or imgs[0].get("uri") != uri or "bufferView" in imgs[0]:
            problems.append(f"image not referenced externally as {uri}: {imgs}")
        if len(j.get("materials", [])) != 1 or len(j.get("meshes", [])) != 1:
            problems.append("expected one mesh and one material")
        if not (pack / t["texture_dir"] / t["texture_name"]).is_file():
            problems.append("atlas file missing")
        blues = [p for p in pal if re.search(r"rgb=\[\s*0\.\d+\s+0\.[0-4]\d*\s+0\.[89]", p)]
        reds = [p for p in pal if re.search(r"rgb=\[\s*0\.[89]\d*\s+0\.[0-2]", p)]
        if not (blues and reds):
            problems.append("projected colours wrong: " + " | ".join(pal))
        lines_b = (pack / "smoke-b.glb").is_file()
        if not lines_b:
            problems.append("second model export missing")
        report("FAIL" if problems else "PASS", "smoke: colour + export",
               "; ".join(problems) or "2 palette colours, shared atlas reused, texture external")
        run_blender(cfg, "render.py", [pack / "smoke-a.glb", tmp / "colored.png", "texture"])
        report("INFO", "smoke files", str(tmp))
    except SystemExit as e:
        report("FAIL", "smoke: blender", str(e)[:1500])


def smoke_gpu(cfg):
    tmp = Path(tempfile.mkdtemp(prefix="asset-smoke-gpu-"))
    small = json.loads(json.dumps(cfg))
    small["concept"]["params"].update({"width": 512, "height": 512})
    small["shape"]["params"].update({"steps": 15, "octree": 128})
    try:
        t0 = time.time()
        img = comfy_stages.make_concepts(small, tmp, "smoke", "a simple red wooden crate", count=1)[0]
        report("PASS", "smoke: concept image", f"{img.name} in {time.time() - t0:.0f}s")
    except Exception as e:  # noqa: BLE001
        report("FAIL", "smoke: concept image", str(e)[:1500],
               "An access violation on AMD: see the hipBLASLt check above.")
        return
    try:
        t0 = time.time()
        glb = comfy_stages.make_shape(small, img, tmp / "smoke_shape.glb")
        report("PASS", "smoke: 3D shape", f"{glb.stat().st_size / 1e6:.1f} MB in {time.time() - t0:.0f}s")
    except Exception as e:  # noqa: BLE001
        report("FAIL", "smoke: 3D shape", str(e)[:1500])
        return
    if find_blender(cfg):
        try:
            c = cfg["cleanup"]
            lines = run_blender(cfg, "cleanup.py", [glb, tmp / "smoke_clean.glb", 300, c["planar_angle"],
                                                    c["voxel_div"], c["thin_voxels"], cfg["target"]["height"]])
            report("PASS", "smoke: GPU shape through cleanup", " ".join(f"{k}={v}" for k, v in stat_line(lines, "FINAL").items()))
        except SystemExit as e:
            report("FAIL", "smoke: GPU shape through cleanup", str(e)[:1500])
    report("INFO", "smoke files", str(tmp))


def check_rig_data(cfg):
    from common import ual_path
    p = ual_path(cfg)
    if p:
        report("OK", "rig: animation library", str(p))
    else:
        report("WARN", "rig: animation library", "UAL1_Standard.glb not found; `rig` (humanoid) will not run",
               "get it free (CC0) from https://quaternius.itch.io/universal-animation-library, set rig.ual")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--smoke-gpu", action="store_true")
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    report("INFO", "config", " + ".join(cfg["_sources"]))
    check_python()
    blender_ok = check_blender(cfg)
    check_rig_data(cfg)
    stats = check_comfy(cfg)
    if stats:
        gpu = check_gpu(stats)
        check_amd_settings(gpu)
        check_launch_args(stats)
        info = check_nodes(cfg)
        check_models(cfg, info, download=args.download)
    if args.smoke or args.smoke_gpu:
        if blender_ok:
            smoke_offline(cfg)
        else:
            report("SKIP", "smoke: blender", "Blender missing")
    if args.smoke_gpu:
        if stats and not any(r["status"] == "FAIL" and r["check"].startswith(("model", "GPU", "concept", "shape"))
                             for r in RESULTS):
            smoke_gpu(cfg)
        else:
            report("SKIP", "smoke: GPU", "fix the FAIL lines above first")

    fails = sum(r["status"] == "FAIL" for r in RESULTS)
    warns = sum(r["status"] == "WARN" for r in RESULTS)
    print(f"\nSUMMARY {'READY' if not fails else 'NOT READY'}: {fails} fail, {warns} warn", flush=True)
    if args.json:
        print(json.dumps(RESULTS, indent=1))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
