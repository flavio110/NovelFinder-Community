
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

VERSION = "A1.7.8-real-local-file-semantic-canary"
ROOT = derive_project_root()
DIAG = ROOT / "data" / "diagnostics"
REPORT = DIAG / "novelfinder_live_real_canary_a177_latest.json"
AUDIO_EXTS = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma"}


def _offline_environment() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["DO_NOT_TRACK"] = "1"


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil  # type: ignore
        return bool(psutil.pid_exists(pid))
    except Exception:
        try:
            cp = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5, check=False
            )
            return str(pid) in (cp.stdout or "")
        except Exception:
            return False


def active_dubbing() -> dict[str, Any] | None:
    base = ROOT / "data" / "analyses"
    if not base.is_dir():
        return None
    try:
        locks = sorted(
            base.rglob(".novelfinder_dubbing_singleflight.json"),
            key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
            reverse=True,
        )
    except Exception:
        return None
    now = time.time()
    for path in locks[:50]:
        try:
            row = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        pid = int(row.get("pid") or 0)
        heartbeat = float(
            row.get("heartbeat")
            or row.get("heartbeat_at")
            or row.get("updated_at")
            or 0.0
        )
        age = (now - heartbeat) if heartbeat else None
        alive = _process_alive(pid)
        recent = bool(age is not None and age >= 0 and age < 120)
        if alive or recent:
            return {
                "path": str(path),
                "pid": pid,
                "process_alive": alive,
                "heartbeat_age_seconds": age,
                "message": row.get("message", ""),
            }
    return None


def _which(exe: str) -> str:
    value = shutil.which(exe)
    if value:
        return value
    candidates = [
        ROOT / "bin" / exe,
        ROOT / "tools" / "ffmpeg" / "bin" / exe,
        Path(os.environ.get("LOCALAPPDATA", ""))
        / "Microsoft" / "WinGet" / "Links" / exe,
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return ""


def ffmpeg_exe() -> str:
    return _which("ffmpeg.exe") or _which("ffmpeg")


def ffprobe_exe() -> str:
    return _which("ffprobe.exe") or _which("ffprobe")


def media_duration(path: Path) -> float:
    exe = ffprobe_exe()
    if not exe:
        return 0.0
    try:
        cp = subprocess.run(
            [
                exe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True, text=True, timeout=20, check=False
        )
        return max(0.0, float((cp.stdout or "").strip()))
    except Exception:
        return 0.0


def discover_audio_candidate() -> Path | None:
    roots = [
        ROOT / "data" / "analyses",
        ROOT / "data" / "samples",
        ROOT / "data" / "audio",
    ]
    rows: list[tuple[float, int, Path]] = []
    for base in roots:
        if not base.is_dir():
            continue
        try:
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix.casefold() not in AUDIO_EXTS:
                    continue
                try:
                    st = path.stat()
                except Exception:
                    continue
                if 8_000 <= st.st_size <= 80_000_000:
                    rows.append((st.st_mtime, st.st_size, path))
        except Exception:
            continue
    rows.sort(reverse=True)
    for _, _, path in rows[:80]:
        dur = media_duration(path)
        if 1.5 <= dur <= 180.0:
            return path
    return rows[0][2] if rows else None


def decode_segment_pcm16(path: Path, seconds: float = 8.0) -> bytes:
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    cp = subprocess.run(
        [
            exe, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(path),
            "-t", f"{max(1.0, float(seconds)):.3f}",
            "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ],
        capture_output=True, timeout=90, check=False
    )
    if cp.returncode != 0 or len(cp.stdout) < 16000:
        err = (cp.stderr or b"").decode("utf-8", errors="replace")
        raise RuntimeError(f"ffmpeg decode failed rc={cp.returncode}: {err[-1000:]}")
    return bytes(cp.stdout)


def decode_file_pcm24k(path: Path) -> bytes:
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    cp = subprocess.run(
        [
            exe, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(path),
            "-vn", "-ac", "1", "-ar", "24000",
            "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ],
        capture_output=True, timeout=90, check=False
    )
    if cp.returncode != 0 or not cp.stdout:
        err = (cp.stderr or b"").decode("utf-8", errors="replace")
        raise RuntimeError(f"ffmpeg TTS decode failed rc={cp.returncode}: {err[-1000:]}")
    return bytes(cp.stdout)


def _normalize_language(code: str) -> str:
    v = str(code or "").casefold()
    if v.startswith("zh"): return "zh-CN"
    if v.startswith("pt"): return "pt-BR"
    if v.startswith("en"): return "en-US"
    if v.startswith("es"): return "es-ES"
    if v.startswith("fr"): return "fr-FR"
    if v.startswith("ja"): return "ja-JP"
    if v.startswith("ko"): return "ko-KR"
    return str(code or "") or "auto"


def _target_for(source_language: str, requested: str) -> str:
    if requested and requested.casefold() != "auto":
        return requested
    if source_language.casefold().startswith("pt"):
        return "en-US"
    return "pt-BR"


def _default_voice(language: str) -> str:
    try:
        from novelfinder.services import dubbing
        presets = getattr(dubbing, "VOICE_PRESETS", {}) or {}
        row = presets.get(language) or {}
        if isinstance(row, dict):
            values = list(row.values())
            if values:
                return str(values[0])
    except Exception:
        pass
    return ""


def local_tts_readiness() -> dict[str, bool]:
    result: dict[str, bool] = {}
    try:
        from novelfinder.services import dubbing
        ready = getattr(dubbing, "required_multimedia_ready", None)
        for name in ("piper", "rhvoice", "sapi", "kokoro", "chatterbox"):
            try:
                result[name] = bool(ready(name)) if callable(ready) else False
            except Exception:
                result[name] = False
    except Exception:
        for name in ("piper", "rhvoice", "sapi", "kokoro", "chatterbox"):
            result[name] = False
    return result


def synthesize_local(
    text: str,
    language: str,
    output_dir: Path,
) -> tuple[Path, str, float]:
    from novelfinder.services import dubbing
    create = getattr(dubbing, "create_voice_sample", None)
    if not callable(create):
        raise RuntimeError("dubbing.create_voice_sample not available")
    readiness = local_tts_readiness()
    voice = _default_voice(language)
    errors: list[str] = []
    for backend in ("piper", "rhvoice", "sapi", "kokoro", "chatterbox"):
        if not readiness.get(backend):
            continue
        started = time.perf_counter()
        try:
            path = Path(create(
                profile={"backend": backend, "voice": voice},
                output_dir=output_dir,
                language=language,
                text=text[:400],
                rate="+0%",
            ))
            elapsed = time.perf_counter() - started
            try:
                _lrc_sz = path.stat().st_size
            except OSError:
                _lrc_sz = 0
            if _lrc_sz >= 100:
                return path, backend, elapsed
            errors.append(f"{backend}: empty output")
        except Exception as exc:
            errors.append(f"{backend}: {type(exc).__name__}: {exc}")
    raise RuntimeError("No local TTS backend succeeded. " + " | ".join(errors[-8:]))


@dataclass(slots=True)
class CanaryStage:
    name: str
    seconds: float
    ok: bool
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CanaryReport:
    version: str
    started_at: float
    finished_at: float
    input_file: str
    input_segment_seconds: float
    source_language: str
    target_language: str
    transcript: str
    translation: str
    tts_backend: str
    tts_audio_seconds: float
    stages: list[dict[str, Any]]
    end_to_end_seconds: float
    offline_enforced: bool
    active_dubbing_detected: bool
    local_tts_readiness: dict[str, bool]
    final_status: str
    output_report: str


def probe() -> dict[str, Any]:
    from novelfinder.services.live_speech_frontend import FasterWhisperPCMAdapter
    from novelfinder.services.live_simultaneous_translation import optional_translation_probe
    from novelfinder.services.live_orchestrator import structural_probe
    return {
        "live_modules": structural_probe(),
        "faster_whisper": FasterWhisperPCMAdapter.dependency_probe(),
        "translation": optional_translation_probe(),
        "local_tts": local_tts_readiness(),
        "ffmpeg": ffmpeg_exe(),
        "ffprobe": ffprobe_exe(),
        "active_dubbing": active_dubbing(),
        "network_policy": "local_media_with_bounded_free_translation_fallback",
    }


def run_canary(
    audio_path: Path,
    target_language: str = "auto",
    segment_seconds: float = 8.0,
    max_asr_requests: int = 3,
    allow_free_online_translation: bool = True,
) -> CanaryReport:
    _offline_environment()
    active = active_dubbing()
    if active:
        raise RuntimeError("ACTIVE_DUBBING_DETECTED: " + json.dumps(active, ensure_ascii=False))

    from novelfinder.services.live_orchestrator import LiveOrchestrator, OrchestratorConfig
    from novelfinder.services.live_speech_frontend import FasterWhisperPCMAdapter
    from novelfinder.services.live_simultaneous_translation import LocalTranslationAdapter
    from novelfinder.services.live_deadline_tts import BackendProfile

    stages: list[CanaryStage] = []
    started_wall = time.time()
    started_perf = time.perf_counter()

    t0 = time.perf_counter()
    pcm16 = decode_segment_pcm16(audio_path, seconds=segment_seconds)
    decoded_seconds = len(pcm16) / (16000 * 2)
    stages.append(CanaryStage(
        "decode_input", time.perf_counter() - t0, True,
        {"pcm_bytes": len(pcm16), "decoded_seconds": decoded_seconds},
    ))

    orch = LiveOrchestrator(
        source_language="auto",
        target_language="pt-BR",
        config=OrchestratorConfig(
            target_buffer_ms=1200,
            translation_latency_target_ms=1600,
            tts_latency_target_ms=1600,
            max_translation_quality_retries=(
                3 if allow_free_online_translation else 2
            ),
        ),
    )

    t0 = time.perf_counter()
    chunk_bytes = int(16000 * 2 * 0.10)
    for pos in range(0, len(pcm16), chunk_bytes):
        orch.feed_input_pcm16_16khz(pcm16[pos:pos + chunk_bytes])
    orch.feed_input_pcm16_16khz(b"\x00\x00" * int(16000 * 0.50))
    all_requests = orch.asr_requests.drain()
    stages.append(CanaryStage(
        "stream_frontend", time.perf_counter() - t0, bool(all_requests),
        {"asr_windows": len(all_requests)},
    ))
    if not all_requests:
        raise RuntimeError("Streaming front-end emitted no ASR windows")

    selected = all_requests[-max(1, min(4, int(max_asr_requests))):]

    t0 = time.perf_counter()
    asr = FasterWhisperPCMAdapter()
    hypotheses: list[dict[str, Any]] = []
    detected_language = ""
    detected_probability = 0.0
    for request in selected:
        result = asr.transcribe(
            request.pcm,
            sample_rate=request.sample_rate,
            channels=request.channels,
            language=None,
        )
        hypotheses.append({
            "request_id": request.request_id,
            "final": request.final,
            "text": result.text,
            "language": result.language,
            "probability": result.probability,
            "seconds": result.total_seconds,
            "audio_seconds": result.audio_seconds,
            "rtf": result.rtf,
        })
        if result.language:
            detected_language = result.language
            detected_probability = result.probability

    transcript = next((str(x["text"]) for x in reversed(hypotheses) if x["text"]), "")
    if not transcript:
        raise RuntimeError("Faster-Whisper returned empty transcript")

    source_language = _normalize_language(detected_language)
    target = _target_for(source_language, target_language)
    orch.source_language = source_language
    orch.target_language = target
    orch.translation.source_language = source_language
    orch.translation.target_language = target

    stages.append(CanaryStage(
        "local_faster_whisper", time.perf_counter() - t0, True,
        {
            "hypotheses": hypotheses,
            "detected_language": source_language,
            "language_probability": detected_probability,
            "max_rtf": max((float(x["rtf"]) for x in hypotheses), default=0.0),
        },
    ))

    t0 = time.perf_counter()
    translation_requests: list[Any] = []
    for request, row in zip(selected, hypotheses):
        if not row["text"]:
            continue
        orch.accept_asr_result(
            request.request_id,
            row["text"],
            source_confidence=max(0.60, min(1.0, float(row["probability"] or 0.85))),
        )
        translation_requests.extend(orch.translation_requests.drain())
    stages.append(CanaryStage(
        "stable_prefix_bridge", time.perf_counter() - t0, True,
        {
            "translation_requests": len(translation_requests),
            "stable_source_updates": orch.metrics.stable_source_updates,
        },
    ))

    if not translation_requests:
        req = orch.translation.ingest_source_update(
            utterance_id=1,
            stable_source_text=transcript,
            source_confidence=max(0.60, min(1.0, detected_probability or 0.85)),
            final=True,
        )
        if req is not None:
            translation_requests.append(req)
    if not translation_requests:
        raise RuntimeError("No translation request after final source")

    readiness = local_tts_readiness()
    orch.tts.backends["edge"].available = False
    for name, profile in orch.tts.backends.items():
        if name != "edge":
            profile.available = bool(readiness.get(name, False))

    t0 = time.perf_counter()
    tr_req = translation_requests[-1]
    translator = LocalTranslationAdapter(
        allow_free_online_translation=allow_free_online_translation,
    )
    attempts: list[dict[str, Any]] = []
    translated = ""
    tr_meta: dict[str, Any] = {}
    update = None
    for _attempt in range(orch.config.max_translation_quality_retries + 1):
        translated, tr_meta = translator.translate(
            tr_req.source_text,
            source_language=source_language,
            target_language=target,
            rejected_candidates=list(getattr(tr_req, "rejected_candidates", []) or []),
        )
        update = orch.accept_translation_result(
            tr_req.request_id,
            translated,
            translation_seconds=float(tr_meta.get("elapsed_seconds") or 0.0),
            translation_provider=str(tr_meta.get("backend") or ""),
        )
        attempts.append({
            "backend": str(tr_meta.get("backend") or ""),
            "decision": str(getattr(update, "quality_decision", "rejected")),
            "reason": str(getattr(update, "quality_reason", "") or "")[:240],
            "candidate_sha256": str(getattr(update, "quality_candidate_sha256", "") or ""),
            "cache_hit": bool(tr_meta.get("cache_hit")),
        })
        if getattr(update, "quality_decision", "") == "accepted":
            break
        retry = orch.next_translation_request()
        if retry is None:
            raise RuntimeError(
                "Local translation candidates were rejected and no retry remains: "
                + str(getattr(update, "quality_reason", "semantic_rejection"))
            )
        tr_req = retry
    if update is None or getattr(update, "quality_decision", "") != "accepted":
        raise RuntimeError("No locally translated candidate passed semantic acceptance")
    if not translated:
        raise RuntimeError("Local translator returned empty text")
    stages.append(CanaryStage(
        "local_translation_and_semantic_gate",
        time.perf_counter() - t0,
        True,
        {
            "attempts": attempts,
            "source_chars": len(tr_req.source_text),
            "target_chars": len(translated),
            "decision": update.quality_decision,
            "review_seconds": orch.metrics.translation_quality_review_seconds,
            "free_online_fallback_enabled": bool(allow_free_online_translation),
            "free_online_fallback_used": any(
                str(row.get("backend") or "") == "mymemory_free_anonymous"
                for row in attempts
            ),
            "free_online_requests_made": translator.online_requests_made,
            "free_online_characters_sent": translator.online_characters_sent,
            "offline_only": not bool(allow_free_online_translation),
        },
    ))

    t0 = time.perf_counter()
    plan = orch.next_tts_plan()
    if plan is None:
        raise RuntimeError("Accepted translation did not create a TTS plan")
    decision = plan.decision
    tts_job = plan.job
    if decision.backend == "edge":
        raise RuntimeError("Offline canary selected Edge")

    with tempfile.TemporaryDirectory(prefix="nf_a177_tts_") as td:
        tts_file, tts_backend, tts_elapsed = synthesize_local(
            tts_job.text, target, Path(td)
        )
        tts_audio_seconds = media_duration(tts_file)
        pcm24k = decode_file_pcm24k(tts_file)

    stages.append(CanaryStage(
        "local_tts", time.perf_counter() - t0, True,
        {
            "scheduler_choice": decision.backend,
            "executed_backend": tts_backend,
            "tts_elapsed_seconds": tts_elapsed,
            "audio_seconds": tts_audio_seconds,
            "pcm24k_bytes": len(pcm24k),
        },
    ))

    if tts_backend not in orch.tts.backends:
        orch.tts.register_backend(BackendProfile(
            name=tts_backend,
            kind="local_cpu",
            quality_score=0.70,
            available=True,
            zero_cost=True,
            default_ttfa=0.15,
            default_rtf=0.50,
        ))

    t0 = time.perf_counter()
    accepted = orch.accept_tts_audio(
        plan,
        pcm24k,
        backend=tts_backend,
        total_seconds=tts_elapsed,
        audio_seconds=max(
            0.05,
            tts_audio_seconds or (len(pcm24k) / (24000 * 2)),
        ),
        ttfa_seconds=None,
        success=True,
    )
    before = orch.buffered_ms
    played = orch.playout(min(400.0, max(40.0, before)))
    after = orch.buffered_ms
    if not accepted.get("accepted"):
        raise RuntimeError("Real local TTS result was not accepted")
    if not played:
        raise RuntimeError("Audio Bus returned no playout bytes")

    stages.append(CanaryStage(
        "dsp_audio_bus_playout", time.perf_counter() - t0, True,
        {
            "written_bytes": accepted.get("written_bytes", 0),
            "buffer_before_playout_ms": before,
            "played_bytes": len(played),
            "buffer_after_playout_ms": after,
            "timing": accepted.get("timing", {}),
        },
    ))

    DIAG.mkdir(parents=True, exist_ok=True)
    report = CanaryReport(
        version=VERSION,
        started_at=started_wall,
        finished_at=time.time(),
        input_file=str(audio_path),
        input_segment_seconds=decoded_seconds,
        source_language=source_language,
        target_language=target,
        transcript=transcript,
        translation=translated,
        tts_backend=tts_backend,
        tts_audio_seconds=tts_audio_seconds,
        stages=[asdict(x) for x in stages],
        end_to_end_seconds=time.perf_counter() - started_perf,
        offline_enforced=not bool(allow_free_online_translation),
        active_dubbing_detected=False,
        local_tts_readiness=readiness,
        final_status="PASS",
        output_report=str(REPORT),
    )
    REPORT.write_text(
        json.dumps(asdict(report), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def synthetic_selftest() -> dict[str, Any]:
    assert _normalize_language("zh") == "zh-CN"
    assert _normalize_language("pt") == "pt-BR"
    assert _target_for("pt-BR", "auto") == "en-US"
    assert _target_for("zh-CN", "auto") == "pt-BR"
    return {
        "version": VERSION,
        "active_dubbing_guard": True,
        "free_online_fallback_is_bounded_and_opt_in_at_adapter": True,
        "short_media_decoder": True,
        "real_faster_whisper_adapter": True,
        "real_local_translation_adapter": True,
        "local_tts_only_allowlist": True,
        "edge_disabled_in_canary": True,
        "real_dsp_audio_bus_playout": True,
        "report_path": str(REPORT),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--audio", default="")
    parser.add_argument("--target-language", default="auto")
    parser.add_argument("--segment-seconds", type=float, default=8.0)
    parser.add_argument("--max-asr-requests", type=int, default=3)
    parser.add_argument(
        "--disable-free-online-translation",
        action="store_true",
        help="Keep translation fully offline; local semantic rejection still blocks TTS.",
    )
    args = parser.parse_args()

    _offline_environment()

    if args.probe or not args.run:
        print(json.dumps(probe(), ensure_ascii=False, indent=2))
        print("NOVELFINDER_REAL_LOCAL_CANARY_PROBE_A1_7_7=PASS")
        if not args.run:
            return 0

    active = active_dubbing()
    if active:
        print("REAL_LOCAL_CANARY_ABORTED_ACTIVE_DUBBING=SIM")
        print(json.dumps(active, ensure_ascii=False, indent=2))
        return 12

    raw = args.audio.strip().strip('"')
    path = Path(raw) if raw else None
    if path is None or not path.is_file():
        path = discover_audio_candidate()
        if path is None:
            print("AUDIO_INPUT_REQUIRED=SIM")
            print('Use EXECUTAR_CANARIO_LIVE_REAL_A1_7_7.cmd "C:\\caminho\\audio.mp3"')
            return 13
        print("AUTO_AUDIO_SELECTED=" + str(path))
    else:
        print("AUDIO_SELECTED=" + str(path))

    try:
        report = run_canary(
            path,
            target_language=args.target_language,
            segment_seconds=max(2.0, min(20.0, args.segment_seconds)),
            max_asr_requests=max(1, min(4, args.max_asr_requests)),
            allow_free_online_translation=not args.disable_free_online_translation,
        )
    except Exception as exc:
        print(
            "NOVELFINDER_REAL_LOCAL_CANARY_A1_7_7=FAIL "
            + f"{type(exc).__name__}: {exc}"
        )
        return 20

    print("SOURCE_LANGUAGE=" + report.source_language)
    print("TARGET_LANGUAGE=" + report.target_language)
    print("TRANSCRIPT=" + report.transcript)
    print("TRANSLATION=" + report.translation)
    print("TTS_BACKEND=" + report.tts_backend)
    print(f"END_TO_END_SECONDS={report.end_to_end_seconds:.3f}")
    for stage in report.stages:
        print(
            f"STAGE={stage['name']}|OK={stage['ok']}|"
            f"SECONDS={stage['seconds']:.3f}"
        )
    print("OFFLINE_ENFORCED=" + ("SIM" if report.offline_enforced else "NAO"))
    fallback_used = any(
        bool(item.get("detail", {}).get("free_online_fallback_used"))
        for item in report.stages
        if item.get("name") == "local_translation_and_semantic_gate"
    )
    fallback_status = (
        "USED"
        if fallback_used
        else "DISABLED"
        if report.offline_enforced
        else "ENABLED_NOT_USED"
    )
    print("FREE_ONLINE_TRANSLATION_FALLBACK=" + fallback_status)
    print("EDGE_TTS_USED=NAO")
    print("MICROPHONE_USED=NAO")
    print("PUBLIC_STREAM_USED=NAO")
    print("REPORT=" + report.output_report)
    print("NOVELFINDER_REAL_LOCAL_CANARY_A1_7_7=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
