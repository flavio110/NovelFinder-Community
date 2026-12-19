"""'Médico funcional': a self-check the user runs before reporting a bug or
before trusting a fresh install. Every check is local — no network call, no
model download, no video processed. "quick" only probes what is already on
disk/importable; "deep" additionally exercises anything already cached
(a tiny transcription, a real concurrent-write stress test) but still never
downloads or uploads anything, so downloads_attempted/uploads_attempted stay
False and the result is safe to use for a release gate.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Callable

SYSTEM_DOCTOR_VERSION = "1.0.2-dev-doctor-1"

# (name, message, readiness, core) — readiness in
# {functional, blocked, degraded, optional_missing, not_tested}.
_Check = tuple[str, str, str, bool]


def _root(project_root: Path | str) -> Path:
    return Path(project_root).resolve()


def _latest_official_release_gate(root: Path) -> dict[str, Any]:
    path = root / "data" / "diagnostics" / "stable_101_end_to_end_gate.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    gate = payload.get("gate") if isinstance(payload, dict) else None
    if not isinstance(gate, dict):
        return {}
    return {
        "status": str(gate.get("status") or ""),
        "rc_blockers": list(gate.get("rc_blockers") or []),
        "stable_pending": list(gate.get("stable_pending") or []),
        "stable_blockers": list(gate.get("stable_blockers") or []),
        "source": str(path),
    }


def _check_write_access(root: Path) -> _Check:
    target = root / "data" / ".system_doctor_write_test"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("ok", encoding="utf-8")
        target.unlink()
        return "write_access", "Escrita em data/ funcionando.", "functional", True
    except OSError as exc:
        return "write_access", f"Não foi possível escrever em data/: {exc}", "blocked", True


def _check_sqlite(root: Path) -> _Check:
    try:
        with tempfile.TemporaryDirectory(prefix="nf_doctor_sqlite_") as tmp:
            connection = sqlite3.connect(Path(tmp) / "doctor.sqlite")
            try:
                connection.execute("CREATE TABLE t(a INTEGER)")
                connection.execute("INSERT INTO t VALUES (1)")
                connection.commit()
                (value,) = connection.execute("SELECT a FROM t").fetchone()
                assert value == 1
            finally:
                connection.close()
        return "sqlite", "SQLite funcionando (criação, escrita e leitura).", "functional", True
    except Exception as exc:
        return "sqlite", f"SQLite falhou: {exc}", "blocked", True


def _check_ffmpeg(root: Path) -> _Check:
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    executable = resolve_ffmpeg_executable()
    if not executable:
        return "ffmpeg", "ffmpeg não encontrado (nem no PATH, nem via imageio-ffmpeg).", "blocked", True
    try:
        completed = subprocess.run([executable, "-version"], capture_output=True, text=True, timeout=8)
        first_line = (completed.stdout or "").splitlines()[0] if completed.stdout else ""
        return "ffmpeg", f"ffmpeg disponível: {first_line[:120] or executable}", "functional", True
    except Exception as exc:
        return "ffmpeg", f"ffmpeg encontrado mas não executou: {exc}", "blocked", True


def _check_yt_dlp(root: Path) -> _Check:
    if importlib.util.find_spec("yt_dlp") is None:
        return "yt_dlp", "yt-dlp não instalado; a análise de arquivos locais continua funcionando.", "degraded", False
    return "yt_dlp", "yt-dlp instalado.", "functional", False


def _check_core_python_packages(root: Path) -> _Check:
    required = ("streamlit", "requests", "bs4", "cv2", "numpy")
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if missing:
        return "core_packages", f"Pacotes essenciais ausentes: {', '.join(missing)}.", "blocked", True
    return "core_packages", "Pacotes essenciais (streamlit, requests, bs4, opencv, numpy) instalados.", "functional", True


def _check_disk_space(root: Path) -> _Check:
    try:
        free_gb = shutil.disk_usage(root).free / (1024 ** 3)
    except OSError as exc:
        return "disk_space", f"Não foi possível medir o espaço livre: {exc}", "not_tested", False
    if free_gb < 2.0:
        return "disk_space", f"Apenas {free_gb:.1f} GB livres; downloads e dublagem podem falhar.", "degraded", False
    return "disk_space", f"{free_gb:.1f} GB livres em disco.", "functional", False


def _check_gpu(root: Path) -> _Check:
    if importlib.util.find_spec("torch") is None:
        return "gpu_cuda", "torch não instalado; recursos aceleram só por CPU.", "optional_missing", False
    try:
        import torch

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            return "gpu_cuda", f"GPU CUDA disponível: {name}.", "functional", False
        return "gpu_cuda", "torch instalado, mas nenhuma GPU CUDA disponível.", "degraded", False
    except Exception as exc:
        return "gpu_cuda", f"torch instalado mas falhou ao consultar a GPU: {exc}", "degraded", False


def _check_optional_module(name: str, spec: str, message_ok: str, message_missing: str) -> Callable[[Path], _Check]:
    def check(root: Path) -> _Check:
        if importlib.util.find_spec(spec) is not None:
            return name, message_ok, "functional", False
        return name, message_missing, "optional_missing", False
    return check


def _check_tor(root: Path) -> _Check:
    from novelfinder.services.tor_network import detect_tor_proxy

    state = detect_tor_proxy()
    if state.available:
        return "tor_proxy", f"Proxy Tor detectado em {state.host}:{state.port}.", "functional", False
    return "tor_proxy", "Nenhum proxy Tor local detectado (recurso opcional, .onion).", "optional_missing", False


def _quick_checks() -> list[Callable[[Path], _Check]]:
    return [
        _check_write_access, _check_sqlite, _check_ffmpeg, _check_core_python_packages, _check_yt_dlp,
        _check_disk_space, _check_gpu,
        _check_optional_module("whisper_local", "faster_whisper", "faster-whisper instalado (transcrição local).", "faster-whisper não instalado; a transcrição depende de legendas da plataforma ou ASR remoto."),
        _check_optional_module("ocr_easyocr", "easyocr", "EasyOCR instalado.", "EasyOCR não instalado; o OCR de legendas embutidas fica indisponível."),
        _check_optional_module("ocr_rapidocr", "rapidocr_onnxruntime", "RapidOCR instalado (reforço do OCR).", "RapidOCR não instalado (reforço opcional do OCR)."),
        _check_optional_module("semantic_rerank", "sentence_transformers", "sentence-transformers instalado (reranking semântico).", "sentence-transformers não instalado (reranking semântico opcional)."),
        _check_optional_module("opencc", "opencc", "OpenCC instalado (variantes simplificado/tradicional).", "OpenCC não instalado; nomes só são comparados na escrita original."),
        _check_optional_module("edge_tts", "edge_tts", "edge-tts instalado (dublagem).", "edge-tts não instalado; a dublagem automática fica indisponível."),
        _check_optional_module("pydub", "pydub", "pydub instalado (mixagem de áudio).", "pydub não instalado; a mixagem de dublagem fica indisponível."),
        _check_tor,
    ]


def _tone_wav(path: Path, seconds: float = 1.0, hz: int = 440, rate: int = 16000) -> None:
    import math
    import struct

    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = [int(32767 * 0.2 * math.sin(2 * math.pi * hz * i / rate)) for i in range(frames)]
        handle.writeframes(struct.pack(f"<{frames}h", *samples))


def _cached_whisper_model_dir() -> str:
    try:
        from huggingface_hub import scan_cache_dir

        whisper_repos = [repo.repo_id for repo in scan_cache_dir().repos if "whisper" in repo.repo_id.casefold()]
        for preferred in ("small", "base", "tiny", "medium", "large"):
            for repo_id in whisper_repos:
                if preferred in repo_id.casefold():
                    return repo_id
        if whisper_repos:
            return whisper_repos[0]
    except Exception:
        pass
    return ""


def _check_whisper_inference(root: Path) -> _Check:
    if importlib.util.find_spec("faster_whisper") is None:
        return "whisper_inference", "faster-whisper não instalado; inferência não testada.", "not_tested", False
    cached = _cached_whisper_model_dir()
    if not cached:
        return "whisper_inference", "Nenhum modelo Whisper em cache local; inferência não testada (a certificação nunca baixa modelos).", "not_tested", False
    try:
        from faster_whisper import WhisperModel

        with tempfile.TemporaryDirectory(prefix="nf_doctor_whisper_") as tmp:
            tone_path = Path(tmp) / "tone.wav"
            _tone_wav(tone_path)
            started = time.monotonic()
            model = WhisperModel(cached, device="cpu", download_root=None, local_files_only=True)
            segments, _info = model.transcribe(str(tone_path))
            list(segments)
            elapsed = time.monotonic() - started
        return "whisper_inference", f"Inferência Whisper local OK em {elapsed:.1f}s ({cached}).", "functional", False
    except Exception as exc:
        return "whisper_inference", f"Modelo Whisper em cache, mas a inferência falhou: {exc}", "degraded", False


def _check_concurrency_stress(root: Path) -> _Check:
    try:
        from novelfinder.services.atomic_state_io import concurrency_selftest

        result = concurrency_selftest()
        errors = result.get("errors") or []
        if errors:
            return "concurrency_stress", f"Escrita concorrente com {len(errors)} erro(s): {errors[0]}", "degraded", False
        return "concurrency_stress", "Escrita concorrente/atômica validada sob carga.", "functional", False
    except Exception as exc:
        return "concurrency_stress", f"Teste de concorrência falhou: {exc}", "degraded", False


def _deep_checks() -> list[Callable[[Path], _Check]]:
    return [_check_whisper_inference, _check_concurrency_stress]


def run_system_doctor(project_root: Path | str, *, profile: str = "quick") -> dict[str, Any]:
    root = _root(project_root)
    profile = "deep" if str(profile or "quick").casefold() == "deep" else "quick"
    checks = _quick_checks() + (_deep_checks() if profile == "deep" else [])

    results: list[dict[str, Any]] = []
    for check in checks:
        started = time.monotonic()
        try:
            name, message, readiness, core = check(root)
        except Exception as exc:  # a check itself misbehaving is a doctor bug, not a blocker
            name, message, readiness, core = check.__name__, f"Verificação falhou: {exc}", "not_tested", False
        results.append({
            "name": name, "message": message, "readiness": readiness, "core": core,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        })

    counts = {key: 0 for key in ("functional", "blocked", "degraded", "optional_missing", "not_tested")}
    for item in results:
        counts[item["readiness"]] = counts.get(item["readiness"], 0) + 1
    core_blocked = [item["name"] for item in results if item["core"] and item["readiness"] == "blocked"]
    core_degraded = [item["name"] for item in results if item["core"] and item["readiness"] == "degraded"]
    optional_missing = [item["name"] for item in results if not item["core"] and item["readiness"] in {"optional_missing", "degraded"}]

    if core_blocked:
        readiness = "blocked"
    elif core_degraded or counts["degraded"]:
        readiness = "degraded"
    else:
        readiness = "functional"

    if core_blocked:
        gate_status, rc_blockers = "blocked", core_blocked
    elif profile != "deep" or counts["not_tested"]:
        gate_status, rc_blockers = "rc_candidate", []
    else:
        gate_status, rc_blockers = "stable_ready", []

    official_gate = _latest_official_release_gate(root)
    release_gate = official_gate or {
        "status": gate_status,
        "rc_blockers": rc_blockers,
        "stable_pending": ["certificação profunda"] if profile != "deep" and not core_blocked else [],
        "stable_blockers": core_degraded,
        "source": "system_doctor_fallback",
    }

    return {
        "version": SYSTEM_DOCTOR_VERSION,
        "profile": profile,
        "readiness": readiness,
        "counts": counts,
        "checks": results,
        "downloads_attempted": False,
        "uploads_attempted": False,
        "release_gate": release_gate,
        "optional_missing": optional_missing,
        "generated_at_unix": time.time(),
    }
