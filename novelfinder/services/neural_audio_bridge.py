"""Availability probe for the optional speaker-diarization/voice-cast
engines Neural Cast Intelligence can use. A missing engine is never fatal —
the caller always falls back to the local acoustic clustering path."""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ModuleNotFoundError, ImportError, AttributeError, ValueError):
        return False


def neural_cast_engine_status(project_root: Path) -> dict[str, Any]:
    root = Path(project_root)
    isolated_python = root / ".venv_diarization_r72333" / "Scripts" / "python.exe"
    isolated_marker = root / ".venv_diarization_r72333" / ".novelfinder_pyannote_ready.json"
    main_pyannote = _module_available("pyannote.audio")
    isolated_pyannote = bool(isolated_python.is_file() and isolated_marker.is_file())
    pyannote_installed = bool(main_pyannote or isolated_pyannote)
    pyannote_token = bool(os.environ.get("HF_TOKEN", "").strip())
    speechbrain_installed = _module_available("speechbrain")
    ecapa_python = root / ".venv_ecapa" / "Scripts" / "python.exe"
    ecapa_model = root / "models" / "ecapa_voxceleb"
    ecapa_canary_path = root / "data" / "diagnostics" / "ecapa_canary.json"
    ecapa_canary: dict[str, Any] = {}
    try:
        ecapa_canary = json.loads(ecapa_canary_path.read_text(encoding="utf-8-sig"))
        if not isinstance(ecapa_canary, dict):
            ecapa_canary = {}
    except (OSError, ValueError, TypeError):
        ecapa_canary = {}
    isolated_ecapa = bool(
        ecapa_python.is_file()
        and (ecapa_model / "hyperparams.yaml").is_file()
        and (ecapa_model / "embedding_model.ckpt").is_file()
    )
    ecapa_canary_ok = bool(
        isolated_ecapa
        and ecapa_canary.get("ok") is True
        and int(ecapa_canary.get("embedding_dim") or 0) > 0
    )
    sortformer_python_installed = _module_available("nemo")
    sortformer_exe = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "NeMoSpeech" / "bin" / "nemo-speech.exe"
    sortformer_model = root / "models" / "sortformer" / "diar_streaming_sortformer_4spk-v2.q8_0.gguf"
    sortformer_report = root / "data" / "canaries" / "sortformer_cpp" / "benchmark.json"
    sortformer_canary = False
    sortformer_license = ""
    try:
        report = json.loads(sortformer_report.read_text(encoding="utf-8-sig"))
        sortformer_canary = bool(
            report.get("status") == "complete"
            and report.get("backend") == "nemo-speech-cpp"
            and sortformer_exe.is_file()
            and sortformer_model.is_file()
        )
        sortformer_license = str(report.get("license") or "")
    except (OSError, ValueError, TypeError):
        pass
    sortformer_installed = bool(sortformer_python_installed or (sortformer_exe.is_file() and sortformer_model.is_file()))
    return {
        "pyannote": {
            "available": pyannote_installed,
            "installed": pyannote_installed,
            "functional": bool(pyannote_installed and pyannote_token),
            "authorization_pending": bool(pyannote_installed and not pyannote_token),
            "main_environment": bool(main_pyannote),
            "isolated_environment": bool(isolated_pyannote),
            "token": pyannote_token,
        },
        "speechbrain_ecapa": {
            "available": bool(speechbrain_installed or isolated_ecapa),
            "installed": bool(speechbrain_installed or isolated_ecapa),
            "functional": bool(speechbrain_installed or ecapa_canary_ok),
            "main_environment": bool(speechbrain_installed),
            "isolated_environment": bool(isolated_ecapa),
            "python": str(ecapa_python) if ecapa_python.is_file() else "",
            "model": str(ecapa_model) if isolated_ecapa else "",
            "canary": str(ecapa_canary_path) if ecapa_canary_path.is_file() else "",
            "canary_passed": bool(ecapa_canary_ok),
            "embedding_dim": int(ecapa_canary.get("embedding_dim") or 0),
        },
        "sortformer": {
            "available": sortformer_installed,
            "installed": sortformer_installed,
            "functional": bool(sortformer_canary or sortformer_python_installed),
            "backend": "nemo-speech-cpp" if sortformer_canary else ("nemo-python" if sortformer_python_installed else ""),
            "canary_passed": sortformer_canary,
            "executable": str(sortformer_exe) if sortformer_exe.is_file() else "",
            "model": str(sortformer_model) if sortformer_model.is_file() else "",
            "license": sortformer_license or "CC-BY-4.0",
        },
        "precision2": {
            "available": False,
            "installed": False,
            "functional": False,
        },
        "fallback": "acoustic_local",
        "fallback_ready": True,
    }


def _directory_accepts_voice_temp(path: Path) -> bool:
    """Return whether an existing directory accepts a short-lived probe."""

    if not path.is_absolute() or not path.is_dir():
        return False
    probe = path / f".voice_runtime_probe.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    created = False
    try:
        with probe.open("xb") as handle:
            created = True
            handle.write(b"nf")
            handle.flush()
        writable = True
    except OSError:
        writable = False
    if created:
        try:
            probe.unlink()
        except OSError:
            return False
    return writable


def _short_temp_candidates(root: Path) -> tuple[Path, ...]:
    system_temp = Path(tempfile.gettempdir()).resolve()
    project_temp = (root / "data" / "tmp" / "NFTemp").resolve()
    if os.name == "nt":
        return (
            Path(r"C:\NFTemp"),
            system_temp / "NovelFinder" / "NFTemp",
            system_temp,
            project_temp,
        )
    return (project_temp, system_temp / "NovelFinder" / "NFTemp", system_temp)


def _select_short_temp(root: Path) -> Path | None:
    for candidate in _short_temp_candidates(root):
        if _directory_accepts_voice_temp(candidate):
            return candidate
    return None


def voice_runtime_status(project_root: Path | str) -> dict[str, Any]:
    """Compatibility/runtime matrix consumed by ``voice_stability``.

    ``ready`` is intentionally stricter than ``installed``/``available``: an
    engine is advertised ready only after its own functional prerequisites are
    satisfied.  This prevents an installed-but-unauthorized diarization engine
    from being exposed as production-ready.
    """
    root = Path(project_root).resolve()
    raw = neural_cast_engine_status(root)
    engines: dict[str, dict[str, Any]] = {}
    for name in ("pyannote", "speechbrain_ecapa", "sortformer", "precision2"):
        source = dict(raw.get(name) or {})
        functional = bool(source.get("functional"))
        engines[name] = {
            **source,
            "ready": functional,
            "functional": functional,
            "available": bool(source.get("available")),
            "installed": bool(source.get("installed")),
        }
    short_temp = _select_short_temp(root)
    short_temp_ready = short_temp is not None
    return {
        "engines": engines,
        "fallback": str(raw.get("fallback") or "acoustic_local"),
        "fallback_ready": bool(raw.get("fallback_ready", True)),
        "short_temp": str(short_temp) if short_temp is not None else "",
        "short_temp_ready": short_temp_ready,
    }
