from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json


VERSION = "4.2.0"


def interface_ready(host: str = "127.0.0.1", port: int = 8501) -> bool:
    try:
        url = f"http://{host}:{int(port)}/_stcore/health"
        with urllib.request.urlopen(url, timeout=0.8) as response:
            body = response.read(32).decode("ascii", "ignore").strip().casefold()
            return response.status == 200 and body == "ok"
    except Exception:
        return False


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_status(root: Path, payload: dict[str, Any]) -> None:
    atomic_write_json(
        root / "data" / "runtime" / "windows_autostart_r42_status.json",
        payload,
        indent=2,
        attempts=12,
    )


def start_if_needed(
    root: Path | str = derive_project_root(),
    *,
    launcher: Path | str | None = None,
    startup_delay_seconds: float = 0.0,
) -> dict[str, Any]:
    project_root = Path(root).resolve()
    if launcher is not None:
        selected_launcher = Path(launcher)
    else:
        current_boot = project_root / "INICIAR_NOVELFINDER_NO_BOOT.ps1"
        legacy_cmd = project_root / "INICIAR_NOVELFINDER_R42.cmd"
        selected_launcher = current_boot if current_boot.is_file() else legacy_cmd
    if startup_delay_seconds > 0:
        time.sleep(max(0.0, min(120.0, float(startup_delay_seconds))))

    if interface_ready():
        result = {
            "version": VERSION,
            "state": "already_running",
            "started": False,
            "duplicate_prevented": True,
            "url": "http://localhost:8501",
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result
    if not selected_launcher.is_file():
        result = {
            "version": VERSION,
            "state": "launcher_missing",
            "started": False,
            "launcher": str(selected_launcher),
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result

    runtime = project_root / "data" / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    lock = runtime / "windows_autostart_r42.lock.json"
    previous = _read_json(lock)
    age = time.time() - float(previous.get("created_at_epoch") or 0.0)
    if lock.is_file() and 0.0 <= age < 180.0:
        result = {
            "version": VERSION,
            "state": "startup_already_requested",
            "started": False,
            "duplicate_prevented": True,
            "request_age_seconds": round(age, 3),
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result

    try:
        lock.unlink(missing_ok=True)
    except OSError:
        pass
    descriptor = None
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        payload = json.dumps(
            {
                "version": VERSION,
                "created_at_epoch": time.time(),
                "request_pid": os.getpid(),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        os.write(descriptor, payload)
        os.close(descriptor)
        descriptor = None

        environment = os.environ.copy()
        environment["NOVELFINDER_ROOT"] = str(project_root)
        environment["NOVELFINDER_ENABLE_EVOLUTION_CONTROL_PLANE"] = "1"
        environment["NOVELFINDER_ENABLE_MUTATION_LAB"] = "1"
        environment["NOVELFINDER_ENABLE_AUTONOMOUS_EVALUATOR"] = "1"
        if os.name == "nt":
            if selected_launcher.suffix.casefold() == ".ps1":
                command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(selected_launcher)]
            else:
                command = ["cmd.exe", "/c", str(selected_launcher)]
            flags = int(getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            flags |= int(getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        else:
            command = [str(selected_launcher)]
            flags = 0
        process = subprocess.Popen(
            command,
            cwd=str(project_root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
            env=environment,
        )
        result = {
            "version": VERSION,
            "state": "start_requested",
            "started": True,
            "launcher": str(selected_launcher),
            "launcher_pid": int(process.pid),
            "duplicate_prevented": True,
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result
    except FileExistsError:
        result = {
            "version": VERSION,
            "state": "startup_already_requested",
            "started": False,
            "duplicate_prevented": True,
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result
    except Exception as exc:
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            pass
        result = {
            "version": VERSION,
            "state": "failed",
            "started": False,
            "error_type": type(exc).__name__,
            "error": " ".join(str(exc).split())[:1000],
            "updated_at_epoch": time.time(),
        }
        _write_status(project_root, result)
        return result
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inicializacao automatica segura do NovelFinder")
    parser.add_argument("--root", type=Path, default= derive_project_root())
    parser.add_argument("--delay", type=float, default=20.0)
    args = parser.parse_args(argv)
    result = start_if_needed(args.root, startup_delay_seconds=args.delay)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("state") in {
        "already_running",
        "startup_already_requested",
        "start_requested",
    } else 4


if __name__ == "__main__":
    raise SystemExit(main())
