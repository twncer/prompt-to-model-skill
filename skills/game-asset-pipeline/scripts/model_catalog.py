"""Which model suits a job, and is it installed? Used by `make_asset.py models`.

Nothing is chosen for the user: this lists the options for a job from
config `model_catalog`, best fit first, with what each needs and whether it is
here (model files on disk or visible to ComfyUI, node types in ComfyUI). The
agent shows that to the user and asks which to use before generating anything.
"""
from pathlib import Path

from common import Comfy

FIT = {0: "no", 1: "with caveats", 2: "good", 3: "best"}


def _gb(n):
    return f"{n / 1e9:.1f} GB"


def comfy_state(cfg):
    """(object_info or None, models dir or None). One /object_info call; it is large, never print it."""
    comfy = Comfy(cfg)
    info = None
    if comfy.alive():
        try:
            info = comfy.get_json("/object_info", timeout=60)
        except Exception:  # noqa: BLE001
            info = None
    return info, comfy.models_dir(cfg)


def _visible_files(info):
    """Every model file name a loader node offers (ComfyUI's own view, extra paths included)."""
    seen = set()
    for spec in (info or {}).values():
        for inp in spec.get("input", {}).get("required", {}).values():
            opts = inp[0] if inp and isinstance(inp[0], list) else []
            seen.update(o for o in opts if isinstance(o, str) and o.endswith((".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf")))
    return seen


def status(cfg, opt, info, models_dir):
    """dict: files_missing (model_files entries), nodes_missing (None = unknown: ComfyUI is down), ready."""
    known = {m["file"]: m for m in cfg.get("model_files", [])}
    visible = _visible_files(info)
    missing = []
    for f in opt.get("files", []):
        if f in visible:
            continue
        m = known.get(f, {"file": f, "folder": "?", "bytes": 0, "url": "", "license": "?"})
        on_disk = models_dir and m.get("folder") != "?" and (Path(models_dir) / m["folder"] / f).is_file()
        if not on_disk:
            missing.append(m)
    nodes_missing = None if info is None else [n for n in opt.get("nodes", []) if n not in info]
    ready = not missing and nodes_missing == [] and bool(opt.get("route"))
    return {"files_missing": missing, "nodes_missing": nodes_missing, "ready": ready}


def rank(cfg, job, stage="3d"):
    opts = [o for o in cfg["model_catalog"]["options"] if o.get("stage") == stage]
    return sorted(opts, key=lambda o: (-o.get("fit", {}).get(job, 0), not o.get("route")))


def report(cfg, job=None, stage="3d"):
    cat = cfg["model_catalog"]
    jobs = cat["jobs"]
    if job is None or job not in jobs:
        print("JOBS " + ", ".join(jobs))
        for k, v in jobs.items():
            print(f"  {k}: {v}")
        if job is not None:
            print(f"unknown job {job!r}; pick the closest one above")
        return
    info, models_dir = comfy_state(cfg)
    print(f"JOB {job}: {jobs[job]}")
    if info is None:
        print("  (ComfyUI is not running: node types not checked; files checked on disk"
              + (f" in {models_dir}" if models_dir else ", models folder unknown") + ")")
    for i, o in enumerate(rank(cfg, job, stage), 1):
        fit = o.get("fit", {}).get(job, 0)
        st = status(cfg, o, info, models_dir)
        if st["ready"]:
            here = "READY"
        elif not o.get("route"):
            here = "NOT WIRED (needs a custom workflow)"
        else:
            parts = []
            if st["files_missing"]:
                size = sum(m.get("bytes", 0) for m in st["files_missing"])
                parts.append(f"missing {len(st['files_missing'])} file(s), {_gb(size)}")
            if st["nodes_missing"]:
                parts.append("missing nodes " + ", ".join(st["nodes_missing"]))
            if st["nodes_missing"] is None and not st["files_missing"]:
                parts.append("files here, nodes unchecked")
            here = "; ".join(parts) or "?"
        cmd = f"make_asset.py {o['route']}" if o.get("route") else "-"
        print(f"{i}. {o['name']}  [fit: {FIT.get(fit, fit)}]  [{here}]  cmd: {cmd}")
        print(f"   + {o.get('pros', '')}")
        print(f"   - {o.get('cons', '')}")
        print(f"   license: {o.get('license', '?')}")
        for m in st["files_missing"]:
            print(f"   get: {m['folder']}/{m['file']}  {_gb(m.get('bytes', 0))}  {m.get('url', '')}")
    print("ASK the user which option to use (and before any download). Do not pick silently.")
