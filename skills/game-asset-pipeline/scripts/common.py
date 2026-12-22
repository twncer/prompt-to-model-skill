"""Shared helpers: config loading, ComfyUI HTTP API, Blender lookup.

Standard library only, so any Python 3.9+ can run the pipeline scripts.
"""
import copy
import glob
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_DIR / "scripts"
BLENDER_SCRIPTS = SCRIPTS / "blender"


# ---------------------------------------------------------------- config

def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def config_paths():
    """Override files, lowest priority first."""
    paths = [Path.home() / ".game-asset-pipeline.json", Path.cwd() / "asset-pipeline.json"]
    if os.environ.get("ASSET_PIPELINE_CONFIG"):
        paths.append(Path(os.environ["ASSET_PIPELINE_CONFIG"]))
    return paths


def load_config():
    cfg = json.loads((SKILL_DIR / "config.default.json").read_text(encoding="utf-8"))
    cfg["_sources"] = ["config.default.json"]
    for p in config_paths():
        if p.is_file():
            _merge(cfg, json.loads(p.read_text(encoding="utf-8")))
            cfg["_sources"].append(str(p))
    return cfg


# ---------------------------------------------------------------- ComfyUI

class Comfy:
    def __init__(self, cfg):
        self.url = cfg["comfyui"]["url"].rstrip("/")

    def get(self, path, timeout=30):
        return urllib.request.urlopen(self.url + path, timeout=timeout).read()

    def get_json(self, path, timeout=30):
        return json.loads(self.get(path, timeout))

    def post_json(self, path, data, timeout=60):
        req = urllib.request.Request(self.url + path, data=json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req, timeout=timeout))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"ComfyUI rejected the graph ({e.code}): {e.read().decode(errors='replace')[:3000]}")

    def alive(self):
        try:
            return self.get_json("/system_stats", timeout=5)
        except Exception:
            return None

    def upload_image(self, path):
        path = Path(path)
        b = uuid.uuid4().hex
        body = (f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{path.name}\"\r\n"
                f"Content-Type: image/png\r\n\r\n").encode() + path.read_bytes() + (
                f"\r\n--{b}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{b}--\r\n").encode()
        req = urllib.request.Request(self.url + "/upload/image", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={b}"})
        return json.load(urllib.request.urlopen(req, timeout=120))["name"]

    def run(self, graph, poll=1.0, timeout=3600):
        """Queue an API-format graph, wait, return the history entry's outputs."""
        pid = self.post_json("/prompt", {"prompt": graph})["prompt_id"]
        t0 = time.time()
        while True:
            hist = self.get_json(f"/history/{pid}")
            if pid in hist:
                entry = hist[pid]
                if entry.get("status", {}).get("status_str") == "error":
                    raise RuntimeError("ComfyUI error: " + json.dumps(entry["status"], indent=1)[:3000])
                return entry["outputs"]
            if time.time() - t0 > timeout:
                raise TimeoutError(f"ComfyUI job {pid} did not finish in {timeout}s")
            time.sleep(poll)

    def download(self, fileinfo, dst):
        q = urllib.parse.urlencode({"filename": fileinfo["filename"], "subfolder": fileinfo.get("subfolder", ""),
                                    "type": fileinfo.get("type", "output")})
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_bytes(self.get(f"/view?{q}", timeout=300))
        return Path(dst)

    def models_dir(self, cfg):
        """Where ComfyUI looks for models: config, else its --extra-model-paths-config default, else <base>/models."""
        if cfg["comfyui"].get("models_dir"):
            return Path(cfg["comfyui"]["models_dir"])
        stats = self.alive()
        if not stats:
            # ComfyUI is down: ComfyUI Desktop's default shared models folder, if there is one
            local = os.environ.get("LOCALAPPDATA")
            guess = Path(local) / "Comfy-Desktop" / "ComfyUI-Shared" / "models" if local else None
            return guess if guess and guess.is_dir() else None
        argv = stats["system"].get("argv", [])
        if "--extra-model-paths-config" in argv:
            yml = Path(argv[argv.index("--extra-model-paths-config") + 1])
            if yml.is_file():
                base, default = None, False
                for line in yml.read_text(encoding="utf-8").splitlines():
                    s = line.strip()
                    if s.startswith("base_path:"):
                        base = s.split(":", 1)[1].strip().strip("'\"")
                    if s.startswith("is_default:") and "true" in s:
                        default = True
                    if base and default:
                        return Path(base)
        main = Path(argv[0]) if argv else None
        if main and main.is_absolute():
            return main.parent / "models"
        return None


def output_files(outputs):
    """Every file entry in a ComfyUI outputs dict (images, 3d, ...)."""
    files = []
    for out in outputs.values():
        for key, val in out.items():
            if isinstance(val, list):
                files += [f for f in val if isinstance(f, dict) and "filename" in f]
    return files


def fill_workflow(path, values):
    """Load a user API-format workflow and replace {{placeholders}}.

    A string that is exactly "{{name}}" becomes the raw value (keeps ints/floats);
    placeholders inside longer strings are replaced as text.
    """
    graph = json.loads(Path(path).read_text(encoding="utf-8"))

    def sub(v):
        if isinstance(v, str):
            for k, val in values.items():
                tok = "{{" + k + "}}"
                if v == tok:
                    return val
                v = v.replace(tok, str(val))
            return v
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x) for x in v]
        return v

    return sub(graph)


# ---------------------------------------------------------------- Blender

def find_blender(cfg):
    if cfg.get("blender"):
        return cfg["blender"] if Path(cfg["blender"]).is_file() else None
    exe = shutil.which("blender")
    if exe:
        return exe
    cands = []
    if platform.system() == "Windows":
        for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            cands += glob.glob(os.path.join(root, "Blender Foundation", "Blender *", "blender.exe"))
        cands += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Blender*", "blender.exe"))
    elif platform.system() == "Darwin":
        cands += ["/Applications/Blender.app/Contents/MacOS/Blender"]
    else:
        cands += glob.glob("/opt/blender*/blender") + glob.glob(str(Path.home() / "blender*" / "blender"))
    cands = [c for c in cands if Path(c).is_file()]

    def ver(p):
        import re
        m = re.search(r"(\d+)\.(\d+)", p)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)

    return max(cands, key=ver) if cands else None


def run_blender(cfg, script, args, check=True, echo_prefixes=("STAT", "STAGE", "FINAL", "PALETTE", "THIN", "FOCUS", "FACE", "DECAL", "BACKVIEW",
                                                                 "ISLANDS", "REPAIR", "NONMANIFOLD", "RENDER", "EXPORT", "SMOKE")):
    exe = find_blender(cfg)
    if not exe:
        raise SystemExit("Blender not found. Set \"blender\" in asset-pipeline.json.")
    cmd = [exe, "--background", "--factory-startup", "--python", str(BLENDER_SCRIPTS / script), "--"] + [str(a) for a in args]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = p.stdout.splitlines()
    for ln in lines:
        if ln.startswith(echo_prefixes):
            print("  " + ln, flush=True)
    failed = p.returncode != 0 or any(l.startswith("Traceback") for l in (p.stdout + p.stderr).splitlines())
    if failed and check:
        tail = "\n".join((p.stdout + "\n" + p.stderr).splitlines()[-40:])
        raise SystemExit(f"Blender script {script} failed:\n{tail}")
    return lines


def stat_line(lines, prefix):
    """Parse 'PREFIX k=v k=v' into a dict (first matching line)."""
    for ln in lines:
        if ln.startswith(prefix + " "):
            out = {}
            for part in ln[len(prefix) + 1:].split():
                if "=" in part:
                    k, v = part.split("=", 1)
                    out[k] = v
            return out
    return {}


def deepcopy(x):
    return copy.deepcopy(x)


def py_with_pil():
    """A Python that can import PIL: this one, else ComfyUI's own venv."""
    try:
        import PIL  # noqa: F401
        return sys.executable
    except ImportError:
        pass
    for pat in (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Comfy-Desktop", "ComfyUI-Installs", "*",
                             "ComfyUI", ".venv", "Scripts", "python.exe"),
                str(Path.home() / "ComfyUI" / "venv" / "bin" / "python")):
        for c in glob.glob(pat):
            return c
    return None


def ual_path(cfg, override=None):
    """The Universal Animation Library GLB: --ual, else rig.ual (relative paths are
    relative to the skill folder; the skill ships it in vendor/ual/). None if missing."""
    p = override or cfg.get("rig", {}).get("ual")
    if not p:
        return None
    p = Path(p).expanduser()
    if not p.is_absolute():
        p = SCRIPTS.parent / p
    return p.resolve() if p.exists() else None
