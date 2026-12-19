from __future__ import annotations
import importlib.util, json, os, shutil, subprocess, sys, time
from pathlib import Path
from typing import Any, Iterable

VERSION = "1.2-optimization-12-dependency-environment-doctor"

def executable_status(name: str) -> dict[str, Any]:
    path = shutil.which(name)
    return {"name": name, "found": bool(path), "path": path or ""}

def python_status(expected_prefix: str | Path | None = None) -> dict[str, Any]:
    exe = Path(sys.executable)
    prefix = Path(sys.prefix)
    ok = exe.is_file()
    if expected_prefix:
        try:
            ok = ok and prefix.resolve() == Path(expected_prefix).resolve()
        except Exception:
            ok = False
    return {
        "ok": ok,
        "executable": str(exe),
        "prefix": str(prefix),
        "version": sys.version.split()[0],
        "is_venv": sys.prefix != getattr(sys, "base_prefix", sys.prefix),
    }

def module_status(names: Iterable[str]) -> dict[str, Any]:
    rows=[]
    for name in names:
        found = importlib.util.find_spec(name) is not None
        rows.append({"module": name, "found": found})
    return {"ok": all(x["found"] for x in rows), "rows": rows,
            "missing": [x["module"] for x in rows if not x["found"]]}

def ffmpeg_status() -> dict[str, Any]:
    ffmpeg = executable_status("ffmpeg")
    ffprobe = executable_status("ffprobe")
    return {"ok": ffmpeg["found"] and ffprobe["found"], "ffmpeg": ffmpeg, "ffprobe": ffprobe}

def torch_cuda_status() -> dict[str, Any]:
    try:
        import torch
        available = bool(torch.cuda.is_available())
        devices = []
        if available:
            for i in range(torch.cuda.device_count()):
                props = torch.cuda.get_device_properties(i)
                devices.append({
                    "index": i,
                    "name": props.name,
                    "total_memory_mb": round(props.total_memory / 1024 / 1024, 1),
                })
        return {
            "ok": True,
            "torch_version": str(torch.__version__),
            "cuda_available": available,
            "torch_cuda_version": str(getattr(torch.version, "cuda", "") or ""),
            "devices": devices,
        }
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "cuda_available": False, "devices": []}

def model_paths_status(paths: Iterable[str | Path]) -> dict[str, Any]:
    rows=[]
    for raw in paths:
        p=Path(raw)
        rows.append({
            "path": str(p),
            "exists": p.exists(),
            "kind": "dir" if p.is_dir() else "file" if p.is_file() else "missing",
        })
    return {"ok": all(x["exists"] for x in rows), "rows": rows,
            "missing": [x["path"] for x in rows if not x["exists"]]}

def environment_report(*, required_modules: Iterable[str] | None = None,
                       model_paths: Iterable[str | Path] | None = None,
                       expected_prefix: str | Path | None = None) -> dict[str, Any]:
    modules = module_status(required_modules or ("streamlit","googleapiclient","yt_dlp","psutil"))
    py = python_status(expected_prefix)
    ff = ffmpeg_status()
    cuda = torch_cuda_status()
    models = model_paths_status(model_paths or ())
    return {
        "version": VERSION,
        "timestamp": time.time(),
        "python": py,
        "modules": modules,
        "ffmpeg": ff,
        "cuda": cuda,
        "models": models,
        "ok": py["ok"] and modules["ok"] and ff["ok"] and models["ok"],
    }

def repair_plan(report: dict[str, Any]) -> dict[str, Any]:
    actions=[]
    if not (report.get("python") or {}).get("ok"):
        actions.append({"component":"python","action":"repair_venv"})
    for mod in (report.get("modules") or {}).get("missing") or []:
        actions.append({"component":f"python:{mod}","action":"install_missing_package"})
    ff = report.get("ffmpeg") or {}
    if not ff.get("ok"):
        if not (ff.get("ffmpeg") or {}).get("found"):
            actions.append({"component":"ffmpeg","action":"install_or_repair"})
        if not (ff.get("ffprobe") or {}).get("found"):
            actions.append({"component":"ffprobe","action":"install_or_repair"})
    for path in (report.get("models") or {}).get("missing") or []:
        actions.append({"component":f"model:{path}","action":"restore_or_download_if_authorized"})
    cuda = report.get("cuda") or {}
    if cuda.get("ok") and not cuda.get("cuda_available"):
        actions.append({"component":"cuda","action":"use_cpu_or_repair_cuda_stack"})
    return {
        "version": VERSION,
        "needs_repair": bool(actions),
        "actions": actions,
        "count": len(actions),
    }

def risk_gate(report: dict[str, Any]) -> dict[str, Any]:
    blockers=[]
    warnings=[]
    if not (report.get("python") or {}).get("ok"):
        blockers.append("python_environment_invalid")
    if not (report.get("ffmpeg") or {}).get("ok"):
        blockers.append("ffmpeg_stack_invalid")
    if not (report.get("modules") or {}).get("ok"):
        blockers.append("required_python_modules_missing")
    if not (report.get("models") or {}).get("ok"):
        warnings.append("model_assets_missing")
    cuda = report.get("cuda") or {}
    if cuda.get("ok") and not cuda.get("cuda_available"):
        warnings.append("cuda_unavailable_cpu_fallback")
    return {"ready": not blockers, "blockers": blockers, "warnings": warnings}

def selective_install_commands(plan: dict[str, Any]) -> list[dict[str, str]]:
    commands=[]
    for item in plan.get("actions") or []:
        comp=str(item.get("component") or "")
        if comp.startswith("python:"):
            pkg=comp.split(":",1)[1]
            commands.append({"component":comp,"command":f'python -m pip install "{pkg}"'})
        elif comp in {"ffmpeg","ffprobe"}:
            commands.append({"component":comp,"command":"winget install --id Gyan.FFmpeg -e"})
        elif comp=="cuda":
            commands.append({"component":comp,"command":"manual_cuda_stack_review"})
        elif comp=="python":
            commands.append({"component":comp,"command":"rebuild_venv_preserving_data"})
        elif comp.startswith("model:"):
            commands.append({"component":comp,"command":"restore_or_download_model_if_authorized"})
    return commands

def save_report(path: str | Path, data: dict[str, Any]) -> Path:
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp,p)
    return p
