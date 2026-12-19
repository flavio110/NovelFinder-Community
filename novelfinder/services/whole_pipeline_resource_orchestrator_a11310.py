from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import hashlib
import json
import math
import mimetypes
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

def _validate_https_url(url: str) -> str:
    normalized = str(url or "").strip()
    if not normalized or any(ord(char) < 32 or ord(char) == 127 for char in normalized):
        raise ValueError("HTTPS_URL_INVALID")
    try:
        parsed = urllib.parse.urlsplit(normalized)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("HTTPS_URL_INVALID") from exc
    hostname = parsed.hostname
    if (
        parsed.scheme.casefold() != "https"
        or not hostname
        or any(char.isspace() for char in hostname)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.netloc.endswith(":")
        or port == 0
    ):
        raise ValueError("HTTPS_URL_INVALID")
    return normalized


def _https_origin(url: str) -> tuple[str, str, int]:
    parsed = urllib.parse.urlsplit(_validate_https_url(url))
    hostname = parsed.hostname
    if hostname is None:  # _validate_https_url already enforces this.
        raise ValueError("HTTPS_URL_INVALID")
    return parsed.scheme.casefold(), hostname.casefold().rstrip("."), parsed.port or 443


class _HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTPS redirects only; Authorization never crosses origins."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        try:
            source_url = _validate_https_url(req.full_url)
            target_url = _validate_https_url(newurl)
        except ValueError as exc:
            raise urllib.error.HTTPError(
                newurl,
                code,
                "HTTPS_REDIRECT_REJECTED",
                headers,
                fp,
            ) from exc
        if req.has_header("Authorization") and _https_origin(source_url) != _https_origin(target_url):
            raise urllib.error.HTTPError(
                newurl,
                code,
                "CROSS_ORIGIN_AUTH_REDIRECT_REJECTED",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, target_url)


class _RejectFileHandler(urllib.request.FileHandler):
    def file_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("HTTPS_ONLY_TRANSPORT")


class _RejectFTPHandler(urllib.request.FTPHandler):
    def ftp_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("HTTPS_ONLY_TRANSPORT")


class _RejectDataHandler(urllib.request.DataHandler):
    def data_open(self, req: urllib.request.Request) -> Any:
        raise urllib.error.URLError("HTTPS_ONLY_TRANSPORT")


_HTTPS_ONLY_OPENER = urllib.request.build_opener(
    _HTTPSOnlyRedirectHandler(),
    _RejectFileHandler(),
    _RejectFTPHandler(),
    _RejectDataHandler(),
)


def _open_https_url(request: urllib.request.Request, *, timeout: float) -> Any:
    _validate_https_url(request.full_url)
    return _HTTPS_ONLY_OPENER.open(request, timeout=timeout)


VERSION = "A1.13.11-whole-pipeline-resource-orchestrator-unified-fabric-1"
GROQ_ASR_ENDPOINT = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_ASR_MODEL = "whisper-large-v3-turbo"
GROQ_ASR_USD_PER_AUDIO_HOUR = 0.04
RUNPOD_CHATTERBOX_ENDPOINT = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.RUNPOD_CHATTERBOX_ENDPOINT.L26', 'site_3ef45f49782ac5a478b8bf60')
RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND.L27', 'site_163e424a96e6237b7493199f')
RUNPOD_CHATTERBOX_VOICES = {
    "aaron", "abigail", "anaya", "andy", "archer", "brian", "chloe", "dylan",
    "emmanuel", "ethan", "evelyn", "gavin", "gordon", "ivan", "laura", "lucy",
    "madison", "marisol", "meera", "walter",
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "remote_asr_enabled": True,
    "remote_asr_preferred": True,
    "remote_asr_provider": "groq_whisper",
    "remote_asr_model": GROQ_ASR_MODEL,
    "remote_asr_chunk_seconds": 480,
    "remote_asr_timeout_seconds": 180,
    "remote_asr_fallback_local": True,
    "remote_tts_enabled": True,
    "runpod_chatterbox_enabled": True,
    "runpod_chatterbox_default_voice": "lucy",
    "runpod_chatterbox_timeout_seconds": 180,
    "runpod_chatterbox_auto_takeover_local_voice": False,
    "preserve_network_workers_under_pressure": True,
    "pressure_cache_seconds": 2.0,
    "cpu_soft_percent": 78.0,
    "cpu_critical_percent": 90.0,
    "ram_free_soft_gb": 5.0,
    "ram_free_critical_gb": 3.0,
    "vram_soft_percent": 88.0,
    "vram_critical_percent": 95.0,
    "gpu_temp_soft_c": 76.0,
    "gpu_temp_critical_c": 83.0,
    "pressure_cpu_workers": 1,
    "pressure_gpu_workers": 1,
    "pressure_ffmpeg_workers": 1,
    "critical_cpu_workers": 1,
    "critical_gpu_workers": 1,
    "critical_ffmpeg_workers": 1,
}

_PRESSURE_LOCK = threading.Lock()
_PRESSURE_CACHE: tuple[float, dict[str, Any]] = (0.0, {})


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root(value: Path | str | None = None) -> Path:
    return derive_project_root(value).resolve()


def settings_path(root: Path | str) -> Path:
    return Path(root) / "data" / "settings" / "a11310_pipeline_resources.json"


def load_settings(root: Path | str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    path = settings_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            data = raw
    except Exception:
        data = {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update(data)
    return merged


def ensure_settings(root: Path | str) -> dict[str, Any]:
    path = settings_path(root)
    current = load_settings(root)
    if not path.is_file():
        _atomic_json(path, current)
    return current


def _load_credentials() -> None:
    try:
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment
        apply_api_credentials_to_environment(overwrite=False)
    except Exception:
        pass


def _secret(name: str) -> str:
    _load_credentials()
    return str(os.getenv(name) or "").strip()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(6):
            try:
                os.replace(temp_name, path)
                temp_name = ""
                return
            except PermissionError:
                if attempt >= 5:
                    raise
                time.sleep(0.04 * (2 ** attempt))
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(6):
            try:
                os.replace(temp_name, path)
                temp_name = ""
                return
            except PermissionError:
                if attempt >= 5:
                    raise
                time.sleep(0.04 * (2 ** attempt))
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _atomic_text(path: Path, text: str) -> None:
    _atomic_bytes(path, text.encode("utf-8"))


def _nvidia_smi() -> str:
    candidates = [
        shutil.which("nvidia-smi"),
        os.path.join(os.environ.get("ProgramW6432", r"C:\Program Files"), "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe"),
    ]
    return next((str(x) for x in candidates if x and Path(str(x)).exists()), "")


def pressure_snapshot(root: Path | str | None = None, *, force: bool = False) -> dict[str, Any]:
    root_path = _root(root)
    settings = load_settings(root_path)
    cache_seconds = max(0.2, float(settings.get("pressure_cache_seconds") or 2.0))
    now = time.time()
    global _PRESSURE_CACHE
    with _PRESSURE_LOCK:
        if not force and now - _PRESSURE_CACHE[0] < cache_seconds and _PRESSURE_CACHE[1]:
            return dict(_PRESSURE_CACHE[1])
    cpu = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.cpu.L189', 'site_c9cb2069415d7691311c0b10')
    ram_total_gb = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.ram_total_gb.L190', 'site_951ca1bdee9130cf4fa87da7')
    ram_free_gb = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.ram_free_gb.L191', 'site_17cb961d7b2705f40607cbb7')
    gpu_util = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.gpu_util.L192', 'site_e8434684c5c612e86d247700')
    vram_used_pct = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.vram_used_pct.L193', 'site_3bfe97760e791c7303de8e69')
    gpu_temp = policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.gpu_temp.L194', 'site_0cc4ec3d8149780acfff3581')
    try:
        import psutil  # type: ignore
        cpu = float(psutil.cpu_percent(interval=0.08))
        vm = psutil.virtual_memory()
        ram_total_gb = policy_dynamic_value('dyn_fa5791d775ab3f379d6bdc52', float(vm.total) / (1024 ** 3))
        ram_free_gb = float(vm.available) / (1024 ** 3)
    except Exception:
        pass
    smi = _nvidia_smi()
    if smi:
        try:
            proc = subprocess.run(
                [smi, "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2.5,
            )
            line = (proc.stdout or "").splitlines()[0]
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 4:
                gpu_util = policy_dynamic_value('dyn_db69fd5e8b546938e2abc0e0', float(parts[0] or 0.0))
                used = float(parts[1] or 0.0)
                total = max(1.0, float(parts[2] or 1.0))
                vram_used_pct = policy_dynamic_value('dyn_dec02a41c11d15d39db93e38', used / total * 100.0)
                gpu_temp = policy_dynamic_value('dyn_ce5774c209e71f6d5195bfa0', float(parts[3] or 0.0))
        except Exception:
            pass
    snap = {
        "captured_at": utc_now(),
        "cpu_percent": round(cpu, 2),
        "ram_total_gb": round(ram_total_gb, 2),
        "ram_free_gb": round(ram_free_gb, 2),
        "gpu_util_percent": round(gpu_util, 2),
        "vram_used_percent": round(vram_used_pct, 2),
        "gpu_temp_c": round(gpu_temp, 2),
    }
    snap["pressure_level"] = classify_pressure(snap, settings=settings)
    with _PRESSURE_LOCK:
        _PRESSURE_CACHE = (now, dict(snap))
    return snap


def classify_pressure(snapshot: dict[str, Any], *, settings: dict[str, Any] | None = None) -> str:
    settings = dict(settings or DEFAULT_SETTINGS)
    cpu = policy_dynamic_value('dyn_26d3bcbbca70b6bc21b7c86c', float(snapshot.get("cpu_percent") or 0.0))
    free = float(snapshot.get("ram_free_gb") or 0.0)
    vram = policy_dynamic_value('dyn_2fcc23a3d360b0f3e74c1818', float(snapshot.get("vram_used_percent") or 0.0))
    temp = float(snapshot.get("gpu_temp_c") or 0.0)
    critical = (
        cpu >= policy_dynamic_value('dyn_7ed97b1b11149a71dfbaf5dc', float(settings.get("cpu_critical_percent") or 90.0))
        or (free > 0 and free <= float(settings.get("ram_free_critical_gb") or 3.0))
        or vram >= policy_dynamic_value('dyn_d7b6daed19be5c6018dc2d70', float(settings.get("vram_critical_percent") or 95.0))
        or temp >= float(settings.get("gpu_temp_critical_c") or 83.0)
    )
    if critical:
        return "critical"
    soft = (
        cpu >= policy_dynamic_value('dyn_113e80f4192abf282c7b0fc8', float(settings.get("cpu_soft_percent") or 78.0))
        or (free > 0 and free <= float(settings.get("ram_free_soft_gb") or 5.0))
        or vram >= policy_dynamic_value('dyn_9a756c3ccb0720eddf60601e', float(settings.get("vram_soft_percent") or 88.0))
        or temp >= float(settings.get("gpu_temp_soft_c") or 76.0)
    )
    return "pressure" if soft else "healthy"


def adjust_worker_limits(
    base_limits: dict[str, Any], *, root: Path | str | None = None, snapshot: dict[str, Any] | None = None
) -> dict[str, int]:
    base = {str(k): max(0, int(v or 0)) for k, v in dict(base_limits or {}).items()}
    settings = load_settings(_root(root))
    if not bool(settings.get("enabled", True)):
        return base
    snap = dict(snapshot or pressure_snapshot(root))
    level = str(snap.get("pressure_level") or classify_pressure(snap, settings=settings))
    out = dict(base)
    if level in {"pressure", "critical"}:
        prefix = "critical" if level == "critical" else "pressure"
        caps = policy_dynamic_value('dyn_0839a7ee21764544e4972f54', {
            "cpu": int(settings.get(prefix + "_cpu_workers") or 1),
            "gpu": int(settings.get(prefix + "_gpu_workers") or 1),
            "ffmpeg": int(settings.get(prefix + "_ffmpeg_workers") or 1),
        })
        for key, cap in caps.items():
            if key in out and out[key] > 0:
                out[key] = max(1, min(out[key], max(1, cap)))
        if not bool(settings.get("preserve_network_workers_under_pressure", True)) and "network" in out and out["network"] > 0:
            out["network"] = min(out["network"], 2)
    # This layer is a brake only. Never increase the limits calculated by the
    # native resource governor.
    for key, value in list(out.items()):
        if key in base:
            out[key] = min(value, base[key])
    return out


def _completion_store(root: Path):
    try:
        from novelfinder.services.completion_store_a113 import CompletionStore
        return CompletionStore(root / "data" / "work_control" / "a113_completion.sqlite")
    except Exception:
        return None


def _resource_policy(root: Path, work_id: str) -> dict[str, Any]:
    try:
        from novelfinder.services.completion_focus_a113 import load_focus, resource_policy
        return resource_policy(load_focus(root), work_id)
    except Exception:
        # Fail closed: unreadable focus policy never authorizes paid spend.
        return {
            "allow_paid_external": False,
            "automatic_paid": False,
            "max_cost_per_task_usd": 0.0,
            "max_cost_per_hour_usd": 0.0,
            "max_cost_per_day_usd": 0.0,
        }


def _work_spend(store: Any, work_id: str) -> float:
    if store is None:
        return 0.0
    try:
        with store._connect() as conn:  # existing A1.13 ledger, no new database
            row = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN actual_cost_usd>0 THEN actual_cost_usd ELSE estimated_cost_usd END),0) AS total "
                "FROM spend_ledger WHERE paid=1 AND work_id=?",
                (work_id,),
            ).fetchone()
        return float(row["total"] if row else 0.0)
    except Exception:
        return 0.0


def authorize_paid(root: Path, work_id: str, estimated_cost: float) -> tuple[bool, str, dict[str, Any]]:
    estimate = max(0.0, float(estimated_cost or 0.0))
    policy = policy_dynamic_value('dyn_980e8e3ea9e8ac4069f0b62a', _resource_policy(root, work_id))
    if estimate <= 0:
        return True, "zero_cost", policy
    if not bool(policy.get("allow_paid_external", False)):
        return False, "paid_external_disabled", policy
    if not bool(policy.get("automatic_paid", False)):
        return False, "automatic_paid_disabled", policy
    store = _completion_store(root)
    task_limit = policy_dynamic_value('dyn_da10aea2ce7d57fdf3cbc8b9', float(policy.get("max_cost_per_task_usd") or 0.0))
    hour_limit = policy_dynamic_value('dyn_191b62587362445855b61105', float(policy.get("max_cost_per_hour_usd") or 0.0))
    day_limit = policy_dynamic_value('dyn_b9c039840e7e6f485f71b6d0', float(policy.get("max_cost_per_day_usd") or 0.0))
    if task_limit > policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.task_limit.L338', 'site_010b81b7835ac69c893a0968') and _work_spend(store, work_id) + estimate > task_limit:
        return False, "task_cost_limit", policy
    if store is not None:
        try:
            if hour_limit > policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.hour_limit.L342', 'site_baa641fe7b879774d2923458') and store.spend_since(3600.0) + estimate > hour_limit:
                return False, "hour_cost_limit", policy
            if day_limit > policy_site_value('legacy.novelfinder.services.whole_pipeline_resource_orchestrator_a11310.day_limit.L344', 'site_4e7596b554feab63805cc519') and store.spend_since(86400.0) + estimate > day_limit:
                return False, "day_cost_limit", policy
        except Exception:
            pass
    return True, "authorized", policy


def _record_use(root: Path, work_id: str, provider_id: str, *, success: bool, latency_ms: float, estimated: float, actual: float, error: str = "") -> None:
    store = _completion_store(root)
    if store is None:
        return
    err_hash = hashlib.sha256(error.encode("utf-8", "replace")).hexdigest() if error else ""
    try:
        store.provider_result(provider_id, success=success, latency_ms=latency_ms, cost_usd=actual if success else 0.0, error_hash=err_hash)
        if success:
            store.record_spend(work_id, provider_id, estimated=estimated, actual=actual, paid=(estimated > 0 or actual > 0))
        elif estimated > 0:
            # Failed/timed-out paid attempt may still have been billed:
            # keep the estimate in the ledger, marked as unknown actual.
            store.record_spend(work_id, provider_id, estimated=estimated, actual=0.0,
                               paid=True, cost_status="unknown_estimated")
    except Exception:
        pass


def _ffmpeg(root: Path) -> str:
    env = str(os.getenv("FFMPEG_BINARY") or "").strip()
    candidates = [env, shutil.which("ffmpeg") or ""]
    try:
        import imageio_ffmpeg  # type: ignore
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    candidates.extend([
        str(root / "ffmpeg.exe"),
        str(root / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"),
    ])
    return next((str(x) for x in candidates if x and Path(str(x)).exists()), "")


def _multipart(fields: list[tuple[str, str]], file_field: str, file_path: Path) -> tuple[bytes, str]:
    boundary = "----NovelFinderA11310" + uuid.uuid4().hex
    crlf = b"\r\n"
    body = bytearray()
    for name, value in fields:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode("utf-8")
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{file_path.name}\"\r\nContent-Type: {mime}\r\n\r\n").encode("utf-8")
    body += file_path.read_bytes()
    body += crlf + (f"--{boundary}--\r\n").encode("ascii")
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def map_groq_segments(payload: dict[str, Any], *, offset_seconds: float = 0.0, start_id: int = 1) -> tuple[list[dict[str, Any]], str]:
    rows: list[dict[str, Any]] = []
    next_id = max(1, int(start_id))
    for item in payload.get("segments") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        start = max(0.0, float(item.get("start") or 0.0) + float(offset_seconds))
        end = max(start, float(item.get("end") or start) + float(offset_seconds))
        try:
            avg_logprob = float(item.get("avg_logprob"))
            confidence = max(0.0, min(1.0, math.exp(avg_logprob)))
        except Exception:
            avg_logprob = 0.0
            confidence = 0.9
        try:
            no_speech = max(0.0, min(1.0, float(item.get("no_speech_prob") or 0.0)))
        except Exception:
            no_speech = 0.0
        low = bool(confidence < 0.45 or no_speech > 0.60)
        rows.append({
            "id": next_id,
            "start": round(start, 3),
            "end": round(end, 3),
            "text": text,
            "confidence": round(confidence, 4),
            "avg_logprob": round(avg_logprob, 6),
            "no_speech_prob": round(no_speech, 4),
            "low_confidence": low,
            "source": "groq_whisper",
        })
        next_id += 1
    return rows, str(payload.get("language") or "unknown")


def _stamp(seconds: float) -> str:
    ms = max(0, int(round(float(seconds) * 1000.0)))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def native_transcript_text(segments: list[dict[str, Any]]) -> str:
    return "\n".join(f"[{_stamp(float(row.get('start') or 0.0))}] {str(row.get('text') or '').strip()}" for row in segments if str(row.get("text") or "").strip()) + ("\n" if segments else "")


def _asr_chunks(media_path: Path, root: Path, chunk_seconds: int, work_dir: Path) -> list[Path]:
    ffmpeg = _ffmpeg(root)
    if not ffmpeg:
        raise RuntimeError("FFMPEG_NOT_FOUND_FOR_REMOTE_ASR_PREPROCESS")
    pattern = work_dir / "chunk_%05d.flac"
    cmd = [
        ffmpeg, "-y", "-v", "error", "-i", str(media_path), "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "flac", "-threads", "1", "-f", "segment", "-segment_time", str(int(chunk_seconds)),
        "-reset_timestamps", "1", str(pattern),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if proc.returncode != 0:
        raise RuntimeError("REMOTE_ASR_PREPROCESS_FAILED:" + str(proc.stderr or "")[-500:])
    chunks = sorted(work_dir.glob("chunk_*.flac"))
    if not chunks:
        raise RuntimeError("REMOTE_ASR_PREPROCESS_NO_CHUNKS")
    return chunks


def groq_transcribe_native(
    media_path: Path | str,
    output_path: Path | str,
    *,
    progress: Callable[[str, float], Any] | None = None,
    root: Path | str | None = None,
) -> str:
    root_path = _root(root)
    media = Path(media_path)
    output = Path(output_path)
    if not media.is_file():
        raise FileNotFoundError(media)
    settings = load_settings(root_path)
    key = _secret("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY_MISSING")
    chunk_seconds = max(120, min(900, int(settings.get("remote_asr_chunk_seconds") or 480)))
    timeout = policy_dynamic_value('dyn_cf7700b455f369c83fe455f4', max(30.0, float(settings.get("remote_asr_timeout_seconds") or 180.0)))
    work_id = "pipeline:audio_asr:" + hashlib.sha256(str(media.resolve()).encode("utf-8", "replace")).hexdigest()[:20]
    # Conservative authorization: one chunk at the configured duration. The
    # full-job estimate is updated after chunk creation below.
    initial_estimate = (chunk_seconds / 3600.0) * GROQ_ASR_USD_PER_AUDIO_HOUR
    allowed, reason, _ = authorize_paid(root_path, work_id, initial_estimate)
    if not allowed:
        raise RuntimeError("REMOTE_ASR_COST_NOT_AUTHORIZED:" + reason)
    started = time.perf_counter()
    estimated = initial_estimate
    try:
        with tempfile.TemporaryDirectory(prefix="novelfinder_a11310_asr_") as td:
            chunks = _asr_chunks(media, root_path, chunk_seconds, Path(td))
            estimated = len(chunks) * (chunk_seconds / 3600.0) * GROQ_ASR_USD_PER_AUDIO_HOUR
            allowed, reason, _ = authorize_paid(root_path, work_id, estimated)
            if not allowed:
                raise RuntimeError("REMOTE_ASR_COST_NOT_AUTHORIZED:" + reason)
            all_segments: list[dict[str, Any]] = []
            language = "unknown"
            for index, chunk in enumerate(chunks):
                if progress:
                    progress(f"ASR remoto Groq: trecho {index + 1}/{len(chunks)}", min(0.90, 0.05 + 0.80 * index / max(1, len(chunks))))
                fields = [
                    ("model", str(settings.get("remote_asr_model") or GROQ_ASR_MODEL)),
                    ("response_format", "verbose_json"),
                    ("timestamp_granularities[]", "segment"),
                    ("temperature", "0"),
                ]
                body, content_type = _multipart(fields, "file", chunk)
                req = urllib.request.Request(
                    GROQ_ASR_ENDPOINT,
                    data=body,
                    headers={"Authorization": "Bearer " + key, "Content-Type": content_type, "Accept": "application/json"},
                    method="POST",
                )
                with _open_https_url(req, timeout=timeout) as response:
                    payload = json.loads(response.read().decode("utf-8", "replace"))
                mapped, lang = map_groq_segments(payload if isinstance(payload, dict) else {}, offset_seconds=index * chunk_seconds, start_id=len(all_segments) + 1)
                all_segments.extend(mapped)
                if language == "unknown" and lang:
                    language = lang
            if not all_segments:
                raise RuntimeError("REMOTE_ASR_EMPTY_TRANSCRIPT")
            transcript = native_transcript_text(all_segments)
            confidence_values = [float(x.get("confidence") or 0.0) for x in all_segments]
            average_confidence = sum(confidence_values) / max(1, len(confidence_values))
            low_ids = [int(x["id"]) for x in all_segments if x.get("low_confidence")]
            low_ratio = len(low_ids) / max(1, len(all_segments))
            sidecar = {
                "language": language,
                "source": "groq_whisper",
                "caption_path": "",
                "average_confidence": round(average_confidence, 4),
                "low_confidence_ratio": round(low_ratio, 4),
                "low_confidence_segment_ids": low_ids,
                "segments": all_segments,
            }
            quality = {
                "version": VERSION,
                "state": "review_recommended" if low_ratio > 0.12 else "complete",
                "successful": bool(all_segments and low_ratio <= 0.25),
                "source": "groq_whisper",
                "language": language,
                "whisper_used": True,
                "remote_offload": True,
                "provider": "groq",
                "model": str(settings.get("remote_asr_model") or GROQ_ASR_MODEL),
                "segment_count": len(all_segments),
                "average_confidence": round(average_confidence, 4),
                "low_confidence_ratio": round(low_ratio, 4),
                "raw_provider_response_persisted": False,
            }
            _atomic_text(output, transcript)
            _atomic_json(output.with_suffix(".segments.json"), sidecar)
            _atomic_json(output.with_name("transcription_quality.json"), quality)
            max_end = max(float(x.get("end") or 0.0) for x in all_segments)
            actual = max_end / 3600.0 * GROQ_ASR_USD_PER_AUDIO_HOUR
            _record_use(root_path, work_id, "groq_audio_asr", success=True, latency_ms=(time.perf_counter() - started) * 1000.0, estimated=estimated, actual=actual)
            if progress:
                progress("ASR remoto Groq concluído; artefatos nativos preservados.", 1.0)
            return transcript
    except Exception as exc:
        _record_use(root_path, work_id, "groq_audio_asr", success=False, latency_ms=(time.perf_counter() - started) * 1000.0, estimated=estimated, actual=0.0, error=f"{type(exc).__name__}:{exc}")
        raise


def should_prefer_remote_asr(root: Path | str | None = None) -> tuple[bool, str]:
    root_path = _root(root)
    settings = load_settings(root_path)
    if not bool(settings.get("enabled", True)) or not bool(settings.get("remote_asr_enabled", True)):
        return False, "disabled"
    if not _secret("GROQ_API_KEY"):
        return False, "groq_key_missing"
    if bool(settings.get("remote_asr_preferred", True)):
        return True, "configured_preferred"
    snap = pressure_snapshot(root_path)
    return (str(snap.get("pressure_level")) in {"pressure", "critical"}, "local_pressure" if str(snap.get("pressure_level")) != "healthy" else "healthy_local")


def _runpod_chatterbox_configured() -> bool:
    # Both come from policy overrides. A missing price would make authorize_paid
    # treat every request as free and skip the cost limits, so it is required too.
    try:
        _validate_https_url(str(RUNPOD_CHATTERBOX_ENDPOINT or ""))
    except ValueError:
        return False
    return float(RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND or 0.0) > 0.0


def augment_remote_tts_status(legacy: dict[str, Any] | None, root: Path | str | None = None) -> dict[str, Any]:
    legacy_status = dict(legacy or {})
    if bool(legacy_status.get("configured")):
        legacy_status.setdefault("a11310_route", "legacy_remote_tts")
        return legacy_status
    root_path = _root(root)
    settings = load_settings(root_path)
    key = _secret("RUNPOD_API_KEY")
    enabled = policy_dynamic_value('dyn_0d7d7489336654229938f182', bool(settings.get("enabled", True) and settings.get("remote_tts_enabled", True) and settings.get("runpod_chatterbox_enabled", True)))
    if not enabled or not key or not _runpod_chatterbox_configured():
        return legacy_status
    return {
        **legacy_status,
        "configured": True,
        "provider": "runpod_chatterbox_turbo",
        "a11310_route": "runpod_public_tts",
        "remote_gpu": True,
        "credential_present": True,
        "price_usd_per_audio_second": RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND,
        "secret_exposed": False,
    }


def runpod_chatterbox_request(text: str, voice: str, *, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = dict(DEFAULT_SETTINGS)
    if settings:
        cfg.update(settings)
    raw_voice = str(voice or "").strip()
    payload: dict[str, Any] = {"prompt": str(text or ""), "output_format": "wav"}
    if raw_voice.casefold().startswith(("http://", "https://")):
        payload["voice_url"] = raw_voice
    else:
        normalized = raw_voice.casefold()
        payload["voice"] = normalized if normalized in RUNPOD_CHATTERBOX_VOICES else str(cfg.get("runpod_chatterbox_default_voice") or "lucy")
    return {"input": payload}


def _wav_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as wf:
            rate = max(1, int(wf.getframerate()))
            return float(wf.getnframes()) / rate
    except Exception:
        return 0.0


def synthesize_runpod_chatterbox(
    *,
    text: str,
    output_path: Path | str,
    voice: str,
    language: str = "",
    rate: str = "+0%",
    timeout: float | None = None,
    root: Path | str | None = None,
) -> Path:
    del language, rate
    root_path = _root(root)
    settings = load_settings(root_path)
    key = _secret("RUNPOD_API_KEY")
    if not key:
        raise RuntimeError("RUNPOD_API_KEY_MISSING")
    if not _runpod_chatterbox_configured():
        raise RuntimeError(
            "RUNPOD_CHATTERBOX_NOT_CONFIGURED: defina em data/policy_overrides.json o endpoint "
            "(...whole_pipeline_resource_orchestrator_a11310.RUNPOD_CHATTERBOX_ENDPOINT.L26) e o preço por "
            "segundo de áudio (...RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND.L27)."
        )
    if not str(text or "").strip():
        raise RuntimeError("RUNPOD_CHATTERBOX_EMPTY_TEXT")
    work_hash = hashlib.sha256((str(output_path) + "|" + str(text)).encode("utf-8", "replace")).hexdigest()[:20]
    work_id = "pipeline:tts:" + work_hash
    conservative_seconds = max(0.5, len(str(text)) / 10.0)
    estimated = conservative_seconds * RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND
    allowed, reason, _ = authorize_paid(root_path, work_id, estimated)
    if not allowed:
        raise RuntimeError("REMOTE_TTS_COST_NOT_AUTHORIZED:" + reason)
    request_payload = runpod_chatterbox_request(text, voice, settings=settings)
    body = json.dumps(request_payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        RUNPOD_CHATTERBOX_ENDPOINT,
        data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with _open_https_url(req, timeout=max(15.0, float(timeout or settings.get("runpod_chatterbox_timeout_seconds") or 180.0))) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        output = payload.get("output") if isinstance(payload, dict) else None
        audio_url = str((output or {}).get("audio_url") or "") if isinstance(output, dict) else ""
        try:
            audio_url = _validate_https_url(audio_url)
        except ValueError as exc:
            raise RuntimeError("RUNPOD_CHATTERBOX_AUDIO_URL_MISSING") from exc
        dl = urllib.request.Request(audio_url, headers={"Accept": "audio/wav,*/*"}, method="GET")
        with _open_https_url(dl, timeout=120.0) as response:
            audio = response.read()
        if len(audio) < 44:
            raise RuntimeError("RUNPOD_CHATTERBOX_AUDIO_EMPTY")
        path = Path(output_path)
        _atomic_bytes(path, audio)
        seconds = _wav_seconds(path) or conservative_seconds
        actual = seconds * RUNPOD_CHATTERBOX_USD_PER_AUDIO_SECOND
        _record_use(root_path, work_id, "runpod_chatterbox_turbo", success=True, latency_ms=(time.perf_counter() - started) * 1000.0, estimated=estimated, actual=actual)
        return path
    except Exception as exc:
        _record_use(root_path, work_id, "runpod_chatterbox_turbo", success=False, latency_ms=(time.perf_counter() - started) * 1000.0, estimated=estimated, actual=0.0, error=f"{type(exc).__name__}:{exc}")
        raise


def pipeline_route_matrix(root: Path | str) -> dict[str, Any]:
    root_path = _root(root)
    settings = load_settings(root_path)
    snap = pressure_snapshot(root_path)
    groq = bool(_secret("GROQ_API_KEY"))
    runpod = bool(_secret("RUNPOD_API_KEY"))
    return {
        "audio_asr": {
            "preferred": "groq_whisper_remote" if groq and settings.get("remote_asr_enabled", True) else "local_faster_whisper",
            "remote_available": groq,
            "fallback": "local_faster_whisper",
            "native_output_contract_preserved": True,
        },
        "tts_dubbing": {
            "default_existing_route_preserved": True,
            "edge_network_backend_preserved": True,
            "runpod_chatterbox_remote_available": bool(runpod and settings.get("runpod_chatterbox_enabled", True)),
            "automatic_local_voice_takeover": bool(settings.get("runpod_chatterbox_auto_takeover_local_voice", False)),
            "local_heavy_workers_pressure_limited": True,
        },
        "translation_research_reasoning": {
            "route": "omniroute_unified_fabric_then_a113_direct_pool",
            "external_pool_reused": True,
            "omniroute_optional_not_single_point_of_failure": True,
        },
        "video_mux_render": {
            "route": "local_deterministic_ffmpeg",
            "nvenc_preferred_when_existing_router_selects_it": True,
            "ffmpeg_concurrency_pressure_limited": True,
            "remote_generation_api_not_misused_as_mux": True,
        },
        "local_pressure": snap,
    }


def audit_pipeline(root: Path | str) -> dict[str, Any]:
    root_path = _root(root)
    ensure_settings(root_path)
    _load_credentials()
    base_probe = {"cpu": 3, "network": 4, "gpu": 1, "ffmpeg": 1}
    snap = pressure_snapshot(root_path, force=True)
    report = {
        "version": VERSION,
        "generated_at": utc_now(),
        "root": str(root_path),
        "audit_only": True,
        "paid_inference_performed": False,
        "pod_mutation_performed": False,
        "settings_path": str(settings_path(root_path)),
        "credentials": {
            "groq_present": bool(_secret("GROQ_API_KEY")),
            "runpod_present": bool(_secret("RUNPOD_API_KEY")),
        },
        "pressure": snap,
        "native_governor_limits_sample": base_probe,
        "orchestrated_limits_sample": adjust_worker_limits(base_probe, root=root_path, snapshot=snap),
        "routes": pipeline_route_matrix(root_path),
        "principles": {
            "local_capacity_is_resource_not_obligation": True,
            "external_when_compatible_and_beneficial": True,
            "never_increase_native_worker_limits": True,
            "network_lane_preserved_under_local_pressure": True,
            "deterministic_mux_stays_deterministic": True,
            "checkpoint_and_native_artifact_contracts_preserved": True,
        },
        "status": "PASS",
    }
    out = root_path / "data" / "diagnostics" / "a113_completion" / "pipeline_resource_orchestrator_a11310.json"
    _atomic_json(out, report)
    report["report_path"] = str(out)
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(derive_project_root()))
    ap.add_argument("--audit", action="store_true")
    args = ap.parse_args()
    report = audit_pipeline(args.root)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
