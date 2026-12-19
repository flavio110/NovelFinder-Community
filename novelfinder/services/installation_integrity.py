"""Verifies the local install has the expected source files present."""
from __future__ import annotations

import py_compile
import hashlib
import json
from pathlib import Path
from typing import Any

from novelfinder.release import VERSION

_REQUIRED_FILES = ("app.py", "requirements.txt")
_DEFAULT_CRITICAL = (
    "app.py",
    "novelfinder/services/dubbing.py",
    "novelfinder/services/tts_transport_controller.py",
    "novelfinder/services/kokoro_voice.py",
    "requirements.txt",
    "config/voice_backends/production_policy.json",
    "novelfinder/services/installation_integrity.py",
    "novelfinder/services/live_speech_frontend.py",
    "novelfinder/services/hermes_local_sidecar_r453.py",
    "novelfinder/services/api_credentials.py",
    "novelfinder/services/zero_cost_compute_mesh_r451.py",
    "novelfinder/services/multi_platform_source.py",
    "novelfinder/services/original_music_synth.py",
    "novelfinder/services/distributed_worker_adapter_a351.py",
    "novelfinder/services/distributed_dubbing_fit_a152.py",
    "novelfinder/services/sovereign_runtime_bootstrap_a11313a108.py",
    "novelfinder/services/sovereign_runtime_daemon_a11313a108.py",
    "novelfinder/services/completion_bigpack_runtime_a113.py",
    "novelfinder/services/tor_network.py",
    "novelfinder/services/search_providers.py",
    "novelfinder/services/youtube_publish.py",
    "novelfinder/services/voice_backend_policy.py",
    "novelfinder/tools/bootstrap_argos_packages.py",
    "novelfinder/services/omniroute_bridge.py",
    "novelfinder/services/local_codex_bridge.py",
    "novelfinder/services/local_codex_workspace.py",
    "novelfinder/services/local_ai_provider_recovery_router_a5.py",
    "novelfinder/services/ui_recovery_guard.py",
    "novelfinder/tools/pre_reboot_check.py",
    "INICIAR_NOVELFINDER_NO_BOOT.ps1",
    "INICIAR_SEARXNG_AUTOMATICO.ps1",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_integrity_manifest(project_root: Path, paths: tuple[str, ...] = _DEFAULT_CRITICAL) -> dict[str, Any]:
    root = Path(project_root).resolve()
    files: dict[str, str] = {}
    missing: list[str] = []
    for rel in paths:
        p = root / rel
        if not p.is_file():
            missing.append(rel)
            continue
        files[rel] = _sha256(p)
    return {"version": 1, "project_version": VERSION, "files": files, "missing": missing, "ok": not missing}


def verify_integrity_manifest(project_root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    root = Path(project_root).resolve()
    missing: list[str] = []
    changed: list[str] = []
    checked = 0
    for rel, expected in (manifest.get("files") or {}).items():
        p = root / str(rel)
        if not p.is_file():
            missing.append(str(rel))
            continue
        checked += 1
        if _sha256(p) != str(expected):
            changed.append(str(rel))
    return {"ok": not missing and not changed, "checked": checked, "missing": missing, "changed": changed}


def verify_code_installation(project_root: Path, verify_changed_python_syntax: bool = False) -> dict[str, Any]:
    project_root = Path(project_root)
    missing = [name for name in _REQUIRED_FILES if not (project_root / name).exists()]

    changed: list[str] = []
    if verify_changed_python_syntax:
        for py_file in project_root.glob("*.py"):
            try:
                py_compile.compile(str(py_file), doraise=True)
            except py_compile.PyCompileError:
                changed.append(py_file.name)

    return {"ok": not missing and not changed, "missing": missing, "changed": changed, "version": VERSION}
