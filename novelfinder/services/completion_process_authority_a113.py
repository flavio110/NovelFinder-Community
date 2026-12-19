from __future__ import annotations

"""Read-only process/lock ownership map for NovelFinder background work."""

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


VERSION = "A1.13.12.10.13A-process-authority-read-only-1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _pid_files(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    bases = [root / "data" / "runtime", root / "data" / "work_control", root / "data" / "diagnostics"]
    for base in bases:
        if not base.exists():
            continue
        for path in list(base.rglob("*.pid"))[:500] + list(base.rglob("*.lock"))[:500]:
            try:
                raw = path.read_text(encoding="utf-8-sig", errors="ignore")[:300]
            except Exception:
                raw = ""
            rows.append({"path": str(path), "raw": raw, "mtime_ns": path.stat().st_mtime_ns})
    return rows


def snapshot(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    processes: list[dict[str, Any]] = []
    psutil_available = False
    try:
        import psutil  # type: ignore
        psutil_available = True
        for process in psutil.process_iter(["pid", "ppid", "name", "cmdline", "create_time", "cpu_percent", "memory_info"]):
            try:
                cmdline = " ".join(process.info.get("cmdline") or [])
                low = cmdline.casefold()
                if "novelfinder" not in low and "streamlit" not in low and "ollama" not in low:
                    continue
                memory = process.info.get("memory_info")
                processes.append({
                    "pid": process.info.get("pid"), "ppid": process.info.get("ppid"),
                    "name": process.info.get("name"), "cmdline": cmdline[:2000],
                    "create_time": process.info.get("create_time"),
                    "cpu_percent": process.info.get("cpu_percent"),
                    "rss_bytes": getattr(memory, "rss", None),
                })
            except Exception:
                continue
    except Exception:
        pass

    families: dict[str, list[int]] = {}
    for row in processes:
        command = str(row.get("cmdline") or "").casefold()
        key = "streamlit" if "streamlit" in command else "ollama" if "ollama" in command else "completion_supervisor" if "completion_supervisor" in command else "novelfinder_other"
        families.setdefault(key, []).append(int(row.get("pid") or 0))

    return {
        "version": VERSION, "created_at": utc_now(), "root": str(root),
        "psutil_available": psutil_available, "processes": processes,
        "logical_families": [{"kind": key, "pids": sorted(pid for pid in pids if pid)} for key, pids in sorted(families.items())],
        "pid_and_lock_files": _pid_files(root),
        "suspected_duplicate_families": [key for key, pids in families.items() if len(pids) > 2],
        "process_kill": False, "sqlite_mutation": False, "media_mutation": False,
    }


def write_snapshot(root: Path | str, destination: Path | str) -> dict[str, Any]:
    report = snapshot(root)
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_text
    atomic_write_text(path, json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return report

