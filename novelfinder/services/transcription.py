from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.universal_cross_system_active_controller_a112042 import active_domain_control

import json
import os
import sys
import threading
import time
import html
import re
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any, Callable

# CTranslate2 on Windows does not automatically search PyTorch's bundled CUDA
# runtime directory.  Keep add_dll_directory handles alive for the entire
# process so cublas/cudnn remain resolvable when Whisper starts encoding.
_WINDOWS_CUDA_DLL_HANDLES: list[object] = []
if os.name == "nt":
    for _dll_dir in (
        Path(sys.prefix) / "Lib" / "site-packages" / "torch" / "lib",
        Path(sys.prefix) / "Lib" / "site-packages" / "ctranslate2",
    ):
        if not _dll_dir.is_dir():
            continue
        try:
            _WINDOWS_CUDA_DLL_HANDLES.append(os.add_dll_directory(str(_dll_dir)))
        except (AttributeError, OSError):
            pass
        os.environ["PATH"] = str(_dll_dir) + os.pathsep + os.environ.get("PATH", "")

from faster_whisper import WhisperModel

from novelfinder.utils import timestamp_hhmmss, timestamp_hhmmss_millis
from novelfinder.services.caption_integrity import CAPTION_INTEGRITY_VERSION, caption_integrity_flags

ProgressCallback = Callable[[str, float], None]


_CUE_TIMING = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*"
    r"(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})"
)


def _caption_seconds(value: str) -> float:
    parts = str(value or "").replace(",", ".").split(":")
    try:
        numbers = [float(item) for item in parts]
    except ValueError:
        return 0.0
    if len(numbers) == 3:
        return numbers[0] * 3600.0 + numbers[1] * 60.0 + numbers[2]
    if len(numbers) == 2:
        return numbers[0] * 60.0 + numbers[1]
    return numbers[0] if numbers else 0.0


def _clean_caption_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    text = html.unescape(text).replace("\u200b", " ").replace("\ufeff", " ")
    return re.sub(r"\s+", " ", text).strip()


def _novel_caption_text(previous: str, current: str) -> str:
    """Remove rolling-caption repetition while keeping newly spoken words."""
    previous_key = previous.casefold().strip()
    current_key = current.casefold().strip()
    if current_key == previous_key or (
        current_key and previous_key.endswith(current_key)
    ):
        return ""
    if previous_key and current_key.startswith(previous_key):
        return current[len(previous):].strip()
    before = previous.split()
    after = current.split()
    if not before or not after:
        return current
    before_key = [item.casefold() for item in before]
    after_key = [item.casefold() for item in after]
    if after_key == before_key or (
        len(after_key) <= len(before_key)
        and before_key[-len(after_key):] == after_key
    ):
        return ""
    maximum = min(len(before_key), len(after_key))
    overlap = 0
    for size in range(maximum, 0, -1):
        if before_key[-size:] == after_key[:size]:
            overlap = size
            break
    if overlap:
        return " ".join(after[overlap:]).strip()
    if len(after_key) > len(before_key) and after_key[: len(before_key)] == before_key:
        return " ".join(after[len(before_key):]).strip()
    return current


def parse_caption_file(path: Path) -> list[dict]:
    """Parse VTT/SRT captions into clean, non-repeating timed segments."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cues: list[dict] = []
    index = 0
    previous_text = ""
    while index < len(lines):
        match = _CUE_TIMING.search(lines[index])
        if not match:
            index += 1
            continue
        start = _caption_seconds(match.group("start"))
        end = max(start + 0.08, _caption_seconds(match.group("end")))
        index += 1
        text_lines: list[str] = []
        while index < len(lines) and lines[index].strip():
            text_lines.append(lines[index])
            index += 1
        cleaned = _clean_caption_text(" ".join(text_lines))
        novel = _novel_caption_text(previous_text, cleaned)
        if novel:
            cues.append(
                {
                    "id": len(cues) + 1,
                    "start": start,
                    "end": end,
                    "text": novel,
                }
            )
        # A rolling-caption repeat only extends the text's display lifetime,
        # not the spoken utterance. Never inflate the segment's audio end time.
        if cleaned:
            previous_text = cleaned
        index += 1
    return cues


def _caption_transcript(
    *,
    caption_path: Path,
    caption_diagnostic_path: Path,
    output_path: Path,
    progress: ProgressCallback | None,
) -> str | None:
    try:
        diagnostic = json.loads(caption_diagnostic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        diagnostic = {}
    try:
        segments = parse_caption_file(caption_path)
    except OSError:
        return None
    useful_characters = sum(len(re.sub(r"\s+", "", item["text"])) for item in segments)
    if not segments or useful_characters < 20:
        return None
    source = str(diagnostic.get("selected_source") or "youtube_caption")
    language = str(diagnostic.get("selected_language") or "unknown")
    base_confidence = 0.98 if source.endswith("_manual") else 0.86
    lines = [f"# Idioma detectado: {language}", f"# Fonte: {source}", ""]
    sidecar: list[dict] = []
    suspect_segment_ids: list[int] = []
    for item in segments:
        flags = caption_integrity_flags(
            item["text"], duration_seconds=float(item["end"]) - float(item["start"]),
        )
        if flags:
            suspect_segment_ids.append(int(item["id"]))
        lines.append(f"[{timestamp_hhmmss_millis(float(item['start']))}] {item['text']}")
        sidecar.append(
            {
                **item,
                "confidence": base_confidence,
                "confidence_is_source_prior": True,
                "low_confidence": bool(flags),
                "caption_integrity_flags": flags,
                "caption_integrity_review_required": bool(flags),
                "caption_source": source,
                "words": [],
            }
        )
    low_confidence_ratio = len(suspect_segment_ids) / max(1, len(sidecar))
    needs_integrity_review = bool(suspect_segment_ids)
    transcript = "\n".join(lines).strip() + "\n"
    from novelfinder.services.safe_io import atomic_write_json, atomic_write_text

    atomic_write_text(output_path, transcript)
    atomic_write_json(
        output_path.with_suffix(".segments.json"),
        {
            "language": language,
            "source": source,
            "caption_path": str(caption_path),
            "average_confidence": base_confidence,
            "confidence_is_source_prior": True,
            "low_confidence_ratio": round(low_confidence_ratio, 4),
            "low_confidence_segment_ids": suspect_segment_ids,
            "caption_integrity_version": CAPTION_INTEGRITY_VERSION,
            "caption_integrity_anomaly_count": len(suspect_segment_ids),
            "caption_integrity_review_required": needs_integrity_review,
            "segments": sidecar,
        },
    )
    quality_path = (
        output_path.with_name("transcription_quality.json")
        if output_path.name == "transcript.txt"
        else output_path.with_suffix(".quality.json")
    )
    atomic_write_json(
        quality_path,
        {
            "version": "0.9.11.4-r3.2.1",
            "state": "review_recommended" if needs_integrity_review else "complete",
            "successful": True,
            "source": source,
            "language": language,
            "caption_path": str(caption_path),
            "segment_count": len(sidecar),
            "character_count": useful_characters,
            "average_confidence": base_confidence,
            "confidence_is_source_prior": True,
            "low_confidence_ratio": round(low_confidence_ratio, 4),
            "low_confidence_segment_ids": suspect_segment_ids,
            "caption_integrity_version": CAPTION_INTEGRITY_VERSION,
            "caption_integrity_anomaly_count": len(suspect_segment_ids),
            "caption_integrity_review_required": needs_integrity_review,
            "whisper_used": False,
        },
    )
    if progress:
        if source == "local_subtitle":
            message = f"Usando a legenda que acompanha o vídeo: {len(sidecar)} trechos úteis."
        else:
            label = "manual" if source.endswith("_manual") else "automática"
            origin = "do YouTube" if source.startswith("youtube") else "da plataforma"
            message = f"Usando legenda {label} {origin}: {len(sidecar)} trechos úteis."
        progress(message, 0.38)
    return transcript


def _cached_transcript_has_gap_audit(output_path: Path) -> bool:
    """Old Whisper caches are incomplete until the missed-speech pass is recorded."""
    sidecar_path = output_path.with_suffix(".segments.json")
    try:
        payload = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    source = str(payload.get("source") or "whisper").casefold()
    if source != "whisper" and not payload.get("device"):
        return True
    recovery = payload.get("gap_recovery")
    return isinstance(recovery, dict) and str(recovery.get("status") or "") in {"complete", "not_needed"}


def _cuda_available() -> bool:
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        return False


# --- Local Whisper retention -------------------------------------------------
# The loaded model (especially on CUDA) is kept only while transcription
# sessions are active or recently finished. After _WHISPER_IDLE_SECONDS
# without a session that actually loaded the model, the cache is dropped
# so the process releases the model's RAM/VRAM instead of holding it for
# the app's whole lifetime. Caption-only sessions never load or schedule.
_WHISPER_CACHE_LOCK = threading.RLock()
_WHISPER_ACTIVE = 0
_WHISPER_IDLE_TIMER: threading.Timer | None = None
_WHISPER_IDLE_DEADLINE: float | None = None
_WHISPER_IDLE_SECONDS = 300.0
_WHISPER_IDLE_GENERATION = 0
_WHISPER_SESSION_STATE = threading.local()


@lru_cache(maxsize=1)
def _load_model_cached(model_name: str, device: str, compute_type: str) -> WhisperModel:
    return WhisperModel(
        model_name, device=device, compute_type=compute_type,
        cpu_threads=max(2, min(8, os.cpu_count() or 4)),
    )


def _load_model(model_name: str, device: str, compute_type: str) -> WhisperModel:
    stack = getattr(_WHISPER_SESSION_STATE, "stack", None)
    if stack:
        stack[-1] = True
    # Serialize the cold load so concurrent sessions share one model
    # instead of racing two constructions into the single cache slot.
    with _WHISPER_CACHE_LOCK:
        return _load_model_cached(model_name, device, compute_type)


def _schedule_whisper_idle_locked(delay: float) -> None:
    """Arm the idle timer; caller holds _WHISPER_CACHE_LOCK.

    Timer failures must never replace a finished transcription result,
    so construction/start errors leave no timer armed.
    """
    global _WHISPER_IDLE_TIMER, _WHISPER_IDLE_GENERATION
    _WHISPER_IDLE_GENERATION += 1
    generation = _WHISPER_IDLE_GENERATION
    try:
        timer = threading.Timer(
            max(0.0, float(delay)), _expire_whisper_idle, args=(generation,),
        )
        timer.daemon = True
        _WHISPER_IDLE_TIMER = timer
        timer.start()
    except Exception:
        _WHISPER_IDLE_TIMER = None


def _expire_whisper_idle(generation: int) -> None:
    global _WHISPER_IDLE_TIMER, _WHISPER_IDLE_DEADLINE, _WHISPER_IDLE_GENERATION
    with _WHISPER_CACHE_LOCK:
        if generation != _WHISPER_IDLE_GENERATION or _WHISPER_IDLE_TIMER is None:
            return  # stale callback from an already-replaced timer
        _WHISPER_IDLE_TIMER = None
        if _WHISPER_ACTIVE > 0:
            _WHISPER_IDLE_DEADLINE = None
            return  # sessions in flight block eviction; they re-arm on exit
        deadline = _WHISPER_IDLE_DEADLINE
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining > 0:
                # A later session extended the deadline after this timer
                # was armed; wait out the remainder instead of evicting.
                _schedule_whisper_idle_locked(remaining)
                return
        _WHISPER_IDLE_DEADLINE = None
        _WHISPER_IDLE_GENERATION += 1
        _load_model_cached.cache_clear()


def _whisper_session(function):
    """Hold the Whisper model for one transcription session.

    Sessions that load the model re-arm the idle deadline on exit
    (success or failure); sessions that never touch it (captions, cached
    transcripts) neither load nor schedule anything.
    """

    @wraps(function)
    def wrapper(*args, **kwargs):
        global _WHISPER_ACTIVE, _WHISPER_IDLE_DEADLINE
        stack = getattr(_WHISPER_SESSION_STATE, "stack", None)
        if stack is None:
            stack = _WHISPER_SESSION_STATE.stack = []
        stack.append(False)
        with _WHISPER_CACHE_LOCK:
            _WHISPER_ACTIVE += 1
        try:
            return function(*args, **kwargs)
        finally:
            used = stack.pop()
            if used and stack:
                stack[-1] = True
            with _WHISPER_CACHE_LOCK:
                _WHISPER_ACTIVE -= 1
                if (
                    used
                    and _WHISPER_ACTIVE == 0
                    and _load_model_cached.cache_info().currsize > 0
                ):
                    idle = max(0.0, float(_WHISPER_IDLE_SECONDS))
                    _WHISPER_IDLE_DEADLINE = time.monotonic() + idle
                    if _WHISPER_IDLE_TIMER is None:
                        _schedule_whisper_idle_locked(idle)

    return wrapper


def _model_with_fallback(model_name: str) -> tuple[WhisperModel, str, str]:
    requested = os.getenv("NOVELFINDER_WHISPER_DEVICE", "auto").strip().casefold()
    use_cuda = requested == "cuda" or (requested == "auto" and _cuda_available())
    if use_cuda:
        try:
            return _load_model(model_name, "cuda", "int8_float16"), "cuda", "int8_float16"
        except Exception:
            pass
    return _load_model(model_name, "cpu", "int8"), "cpu", "int8"


def _transcription_gap_windows(
    segments: list[dict], *, minimum_seconds: float = 2.5, maximum_seconds: float = 30.0
) -> list[tuple[float, float]]:
    """Return bounded holes between recognized segments for a conservative second pass."""
    ordered = sorted(segments, key=lambda item: float(item.get("start") or 0.0))
    windows: list[tuple[float, float]] = []
    for before, after in zip(ordered, ordered[1:]):
        start = float(before.get("end") or 0.0)
        end = float(after.get("start") or 0.0)
        if minimum_seconds <= end - start <= maximum_seconds:
            windows.append((round(start, 3), round(end, 3)))
    return windows


def _merge_gap_recovery(existing: list[dict], recovered: list[dict]) -> tuple[list[dict], int]:
    """Merge credible gap speech without duplicating the primary Whisper timeline."""
    merged = [dict(item) for item in existing]
    accepted = 0
    for candidate in recovered:
        start = float(candidate.get("start") or 0.0)
        end = float(candidate.get("end") or 0.0)
        text = str(candidate.get("text") or "").strip()
        if not text or end - start < 0.22:
            continue
        avg_logprob = float(candidate.get("avg_logprob") or 0.0)
        no_speech_prob = float(candidate.get("no_speech_prob") or 0.0)
        if avg_logprob < -0.72 or no_speech_prob > 0.82:
            continue
        overlaps = any(
            min(end, float(item.get("end") or 0.0)) - max(start, float(item.get("start") or 0.0)) > 0.18
            for item in merged
        )
        nearby_duplicate = any(
            str(item.get("text") or "").strip().casefold() == text.casefold()
            and abs(float(item.get("start") or 0.0) - start) < 2.0
            for item in merged
        )
        if overlaps or nearby_duplicate:
            continue
        candidate = dict(candidate)
        candidate["recovered_gap"] = True
        merged.append(candidate)
        accepted += 1
    merged.sort(key=lambda item: (float(item.get("start") or 0.0), float(item.get("end") or 0.0)))
    for index, item in enumerate(merged, start=1):
        item["id"] = index
    return merged, accepted


def _recover_transcription_gaps(
    *, model: WhisperModel, media_path: Path, segments: list[dict], language: str, progress: ProgressCallback | None
) -> tuple[list[dict], dict]:
    windows = _transcription_gap_windows(segments)
    report = {"enabled": True, "window_count": len(windows), "recovered_count": 0, "status": "not_needed"}
    if not windows:
        return segments, report
    if progress:
        progress(f"Conferindo {len(windows)} intervalo(s) sem transcrição...", 0.34)
    clips = [value for start, end in windows for value in (start, end)]
    try:
        recovered_iterator, _ = model.transcribe(
            str(media_path),
            language=language or None,
            beam_size=3,
            vad_filter=False,
            condition_on_previous_text=False,
            word_timestamps=True,
            clip_timestamps=clips,
            repetition_penalty=1.08,
            no_repeat_ngram_size=3,
        )
        recovered: list[dict] = []
        for segment in recovered_iterator:
            text = str(segment.text or "").strip()
            if not text or _asr_is_non_dialogue_credit(text):
                continue
            words = list(getattr(segment, "words", None) or [])
            probabilities = [float(word.probability or 0.0) for word in words if getattr(word, "probability", None) is not None]
            avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
            no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
            confidence = sum(probabilities) / len(probabilities) if probabilities else max(0.0, min(1.0, 1.0 + avg_logprob / 2.5))
            confidence = max(0.0, min(1.0, confidence * (1.0 - min(0.75, no_speech_prob))))
            recovered.append({
                "start": float(segment.start), "end": float(segment.end), "text": text,
                "avg_logprob": avg_logprob, "no_speech_prob": no_speech_prob,
                "average_word_probability": (sum(probabilities) / len(probabilities)) if probabilities else None,
                "confidence": round(confidence, 4),
                "low_confidence": _asr_low_confidence(
                    confidence=confidence, avg_logprob=avg_logprob,
                    no_speech_prob=no_speech_prob, language=language,
                ),
                "words": [{"start": float(word.start or 0), "end": float(word.end or 0), "word": str(word.word or ""), "probability": float(word.probability or 0)} for word in words],
            })
            if progress and len(recovered) % 25 == 0:
                last_target = float(windows[-1][1]) if windows else 0.0
                fraction = max(0.0, min(1.0, float(segment.end or 0.0) / last_target)) if last_target > 0 else 0.0
                progress(f"Recuperando lacunas... {len(recovered)} trecho(s) candidato(s)", 0.34 + 0.12 * fraction)
        merged, accepted = _merge_gap_recovery(segments, recovered)
        report.update({"status": "complete", "candidate_count": len(recovered), "recovered_count": accepted})
        return merged, report
    except Exception as exc:
        report.update({"status": "failed_open", "error": f"{type(exc).__name__}: {exc}"})
        return segments, report


def _language_family(value: str) -> str:
    code = str(value or "").strip().casefold().replace("_", "-").split("-", 1)[0]
    aliases = {"cmn": "zh", "yue": "zh", "zho": "zh", "eng": "en", "por": "pt"}
    return aliases.get(code, code)

_ASR_CREDIT_RE = re.compile(r"(?i)(?:\u5b57\u5e55\s*(?:by|\u5236\u4f5c|\u7ffb\u8bd1)|subtitles?\s+by|captions?\s+by)")

def _asr_is_non_dialogue_credit(text: str) -> bool:
    return bool(_ASR_CREDIT_RE.search(str(text or "").strip()))

def _asr_low_confidence(*, confidence: float, avg_logprob: float, no_speech_prob: float, language: str) -> bool:
    family = _language_family(language)
    if family in {"zh", "ja", "ko"}:
        # CJK word probabilities are materially lower than Latin-script ASR in
        # faster-whisper.  Use decoder quality + extreme silence instead of a
        # Latin-calibrated 0.56 word-confidence cutoff.
        return bool(avg_logprob < -0.70 or (no_speech_prob > 0.85 and confidence < 0.18))
    return bool(confidence < 0.56 or avg_logprob < -1.10 or no_speech_prob > 0.68)


CAPTION_AUDIO_LANGUAGE_GATE_VERSION = "caption-audio-language-gate-2"

def _caption_audio_language_gate(media_path: Path, diagnostic_path: Path, *, probe_model: str = "small") -> dict[str, Any]:
    """Detect translated/manual captions being mistaken for original-language ASR.

    The 30-second Whisper probe is cached next to the caption diagnostic and is
    invalidated automatically when either the media or diagnostic file changes.
    """
    media_path = Path(media_path)
    diagnostic_path = Path(diagnostic_path)
    try:
        diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8-sig"))
    except Exception:
        diagnostic = {}
    try:
        media_stat = media_path.stat()
        diagnostic_stat = diagnostic_path.stat()
        signature = {
            "version": CAPTION_AUDIO_LANGUAGE_GATE_VERSION,
            "media_size": int(media_stat.st_size),
            "media_mtime_ns": int(media_stat.st_mtime_ns),
            "diagnostic_size": int(diagnostic_stat.st_size),
            "diagnostic_mtime_ns": int(diagnostic_stat.st_mtime_ns),
        }
    except Exception:
        signature = {"version": CAPTION_AUDIO_LANGUAGE_GATE_VERSION}
    cache_path = diagnostic_path.with_name("caption_audio_language_gate.json")
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8-sig"))
        if isinstance(cached, dict) and all(cached.get(key) == value for key, value in signature.items()):
            cached["cache_hit"] = True
            return cached
    except Exception:
        pass
    caption_language = _language_family(str(diagnostic.get("selected_language") or ""))
    source = str(diagnostic.get("selected_source") or "")
    report = {"checked": False, "compatible": True, "caption_language": caption_language, "audio_language": "", "audio_language_probability": 0.0, "caption_source": source, **signature}
    is_platform_caption = source.endswith(("_manual", "_automatic")) or source.startswith(("youtube_", "youtu.be_"))
    if not is_platform_caption or not caption_language:
        return report
    try:
        import subprocess
        import tempfile
        from faster_whisper import WhisperModel
        with tempfile.TemporaryDirectory(prefix="nf_lang_probe_") as temp_dir:
            sample_path = Path(temp_dir) / "probe.wav"
            subprocess.run(["ffmpeg", "-y", "-ss", "0", "-t", "30", "-i", str(media_path), "-vn", "-ac", "1", "-ar", "16000", str(sample_path), "-loglevel", "error"], check=True, timeout=45)
            model = WhisperModel(probe_model, device="cpu", compute_type="int8")
            iterator, info = model.transcribe(str(sample_path), beam_size=1, vad_filter=True)
            for index, _segment in enumerate(iterator):
                if index >= 2:
                    break
        audio_language = _language_family(str(getattr(info, "language", "") or ""))
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        compatible = not (audio_language and probability >= 0.70 and audio_language != caption_language)
        report.update({"checked": True, "compatible": compatible, "audio_language": audio_language, "audio_language_probability": round(probability, 4), "cache_hit": False})
        try:
            from novelfinder.services.safe_io import atomic_write_json
            atomic_write_json(cache_path, report)
        except Exception:
            pass
        return report
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        try:
            from novelfinder.services.safe_io import atomic_write_json
            atomic_write_json(cache_path, report)
        except Exception:
            pass
        return report


@active_domain_control("audio_asr")
@_whisper_session
def _a11312110b_pre_supersession_transcribe_video(
    media_path: Path,
    output_path: Path,
    model_name: str = "small",
    progress: ProgressCallback | None = None,
    *,
    mode: str = "balanced",
    caption_path: Path | None = None,
    caption_diagnostic_path: Path | None = None,
    force: bool = False,
) -> str:
    selected_caption = policy_dynamic_value('dyn_d6148a750df08b90fa5aeb5b', Path(caption_path) if caption_path else None)
    selected_diagnostic = (
        Path(caption_diagnostic_path)
        if caption_diagnostic_path
        else None
    )
    caption_incompatible = False
    if (
        selected_caption is not None
        and selected_caption.is_file()
        and selected_diagnostic is not None
        and selected_diagnostic.is_file()
    ):
        language_gate = _caption_audio_language_gate(media_path, selected_diagnostic)
        if language_gate.get("compatible", True):
            caption_transcript = _caption_transcript(
                caption_path=selected_caption,
                caption_diagnostic_path=selected_diagnostic,
                output_path=output_path,
                progress=progress,
            )
            if caption_transcript:
                return caption_transcript
        else:
            caption_incompatible = True
            gate_path = output_path.with_name("caption_audio_language_gate.json")
            from novelfinder.services.safe_io import atomic_write_json
            atomic_write_json(gate_path, language_gate)
            if progress:
                progress(
                    f"Legenda manual em {language_gate.get('caption_language')} difere do audio em {language_gate.get('audio_language')}; usando ASR do audio original.",
                    0.20,
                )
    if not caption_incompatible and not force and output_path.exists() and output_path.stat().st_size > 20 and _cached_transcript_has_gap_audit(output_path):
        if progress: progress("Usando transcrição já existente.", 0.35)
        return output_path.read_text(encoding="utf-8")
    if progress: progress(f"Carregando Whisper local ({model_name})...", 0.22)
    model, device, compute_type = _model_with_fallback(model_name)
    if progress: progress(f"Transcrevendo no {device} ({compute_type})...", 0.25)

    batch_size = max(1, int(os.getenv("NOVELFINDER_WHISPER_BATCH", "4" if device == "cuda" else "2")))
    profile = str(mode or "balanced").casefold()
    transcriber = model
    batched = False
    # Precise mode must stream segments so durable checkpoints are written while
    # long videos are still being decoded. BatchedInferencePipeline can buffer a
    # very large portion of the media before yielding the first segment, which
    # defeats interruption-safe resume on multi-hour projects. Fast/balanced keep
    # batching for throughput; precise prioritizes quality + resumability.
    if profile != "precise":
        try:
            from faster_whisper import BatchedInferencePipeline
            transcriber = BatchedInferencePipeline(model=model)
            batched = True
        except Exception:
            pass
    if profile == "fast":
        beam_size = 1
        word_timestamps = False
        condition_previous = False
    elif profile == "precise":
        beam_size = 5
        word_timestamps = True
        condition_previous = True
    else:
        beam_size = 3
        word_timestamps = True
        # Em vídeos longos, carregar o texto anterior entre janelas pode propagar
        # uma frase errada por dezenas de segundos. O modo equilibrado prioriza
        # janelas independentes; o modo preciso continua disponível para contexto.
        condition_previous = False

    kwargs = dict(
        beam_size=beam_size,
        vad_filter=True,
        vad_parameters={
            "min_silence_duration_ms": 450 if profile != "precise" else 320,
            "speech_pad_ms": 240,
        },
        condition_on_previous_text=condition_previous,
        word_timestamps=word_timestamps,
        repetition_penalty=1.08,
        no_repeat_ngram_size=3,
        hallucination_silence_threshold=2.0,
    )
    if batched:
        kwargs["batch_size"] = batch_size
        kwargs["chunk_length"] = 12 if profile == "fast" else 15 if profile == "balanced" else 20

    checkpoint_path = output_path.with_suffix(".asr_checkpoint.json")
    try:
        media_stat = Path(media_path).stat()
        checkpoint_signature = {
            "version": "asr-checkpoint-1",
            "media_size": int(media_stat.st_size),
            "media_mtime_ns": int(media_stat.st_mtime_ns),
            "model": str(model_name), "mode": str(profile),
            "beam_size": int(beam_size), "word_timestamps": bool(word_timestamps),
        }
    except Exception:
        checkpoint_signature = {"version": "asr-checkpoint-1", "model": str(model_name), "mode": str(profile)}
    resume_sidecar: list[dict] = []
    resume_last_end = 0.0
    try:
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8-sig"))
        if isinstance(checkpoint, dict) and all(checkpoint.get(k) == v for k, v in checkpoint_signature.items()):
            resume_sidecar = [item for item in checkpoint.get("segments") or [] if isinstance(item, dict)]
            resume_last_end = float(checkpoint.get("last_end") or 0.0)
            if resume_sidecar and resume_last_end > 0.05:
                kwargs["clip_timestamps"] = [resume_last_end]
                if progress:
                    progress(f"Retomando ASR do checkpoint em {timestamp_hhmmss(resume_last_end)} ({len(resume_sidecar)} trechos preservados)...", 0.25)
    except Exception:
        resume_sidecar = []
        resume_last_end = 0.0
    try:
        segments, info = transcriber.transcribe(str(media_path), **kwargs)
    except Exception:
        # Em caso de falta de VRAM, volta para o modelo CPU sem perder a execução.
        if device == "cuda":
            model = _load_model(model_name, "cpu", "int8")
            segments, info = model.transcribe(str(media_path), **{k:v for k,v in kwargs.items() if k != "batch_size"})
            device, compute_type, batched = "cpu", "int8", False
        else:
            raise

    language_value = str(getattr(info, "language", "") or "unknown")
    sidecar: list[dict] = list(resume_sidecar)
    low_confidence_segments: list[int] = [int(item.get("id") or 0) for item in sidecar if item.get("low_confidence")]
    confidence_values: list[float] = [float(item.get("confidence") or 0.0) for item in sidecar]
    count = len(sidecar)
    lines = [f"# Idioma detectado: {language_value}", ""]
    lines.extend(f"[{timestamp_hhmmss_millis(float(item.get('start') or 0.0))}] {str(item.get('text') or '').strip()}" for item in sidecar if str(item.get('text') or '').strip())
    media_duration = float(getattr(info, "duration", 0.0) or 0.0)
    for segment in segments:
        if resume_last_end > 0.0 and float(getattr(segment, "end", 0.0) or 0.0) <= resume_last_end + 0.02:
            continue
        text = segment.text.strip()
        if text and _asr_is_non_dialogue_credit(text):
            continue
        if text:
            count += 1
            words = list(getattr(segment, "words", None) or [])
            word_probabilities = [
                float(word.probability or 0.0)
                for word in words
                if getattr(word, "probability", None) is not None
            ]
            average_word_probability = (
                sum(word_probabilities) / len(word_probabilities)
                if word_probabilities
                else None
            )
            avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
            no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
            confidence = (
                average_word_probability
                if average_word_probability is not None
                else max(0.0, min(1.0, 1.0 + avg_logprob / 2.5))
            )
            confidence = max(0.0, min(1.0, confidence * (1.0 - min(0.75, no_speech_prob))))
            low_confidence = _asr_low_confidence(
                confidence=confidence, avg_logprob=avg_logprob,
                no_speech_prob=no_speech_prob, language=language_value,
            )
            confidence_values.append(confidence)
            if low_confidence:
                low_confidence_segments.append(count)
            lines.append(f"[{timestamp_hhmmss_millis(segment.start)}] {text}")
            sidecar.append({
                "id": count, "start": float(segment.start), "end": float(segment.end),
                "text": text,
                "avg_logprob": avg_logprob,
                "no_speech_prob": no_speech_prob,
                "average_word_probability": average_word_probability,
                "confidence": round(confidence, 4),
                "low_confidence": low_confidence,
                "words": [
                    {"start": float(word.start or 0), "end": float(word.end or 0),
                     "word": str(word.word or ""), "probability": float(word.probability or 0)}
                    for word in words
                ],
            })
            if count % 80 == 0:
                try:
                    from novelfinder.services.safe_io import atomic_write_json
                    atomic_write_json(checkpoint_path, {
                        **checkpoint_signature,
                        "language": language_value,
                        "last_end": float(segment.end),
                        "segment_count": len(sidecar),
                        "segments": sidecar,
                    })
                except Exception:
                    pass
        if progress and count % 40 == 0:
            if media_duration > 0:
                fraction = max(0.0, min(1.0, float(getattr(segment, "end", 0.0) or 0.0) / media_duration))
                progress(f"Transcrevendo... {count} trechos processados", 0.25 + 0.45 * fraction)
            else:
                progress(f"Transcrevendo... {count} trechos processados", 0.25)
    gap_recovery = {"enabled": False, "window_count": 0, "recovered_count": 0, "status": "disabled"}
    if profile in {"balanced", "precise"} and os.getenv("NOVELFINDER_WHISPER_GAP_RECOVERY", "1").strip().casefold() not in {"0", "false", "no"}:
        sidecar, gap_recovery = _recover_transcription_gaps(
            model=model,
            media_path=media_path,
            segments=sidecar,
            language=str(getattr(info, "language", "") or ""),
            progress=progress,
        )
        confidence_values = [float(item.get("confidence") or 0.0) for item in sidecar]
        low_confidence_segments = [int(item["id"]) for item in sidecar if item.get("low_confidence")]
        lines = [f"# Idioma detectado: {getattr(info, 'language', 'desconhecido')}", ""]
        lines.extend(f"[{timestamp_hhmmss_millis(float(item['start']))}] {item['text']}" for item in sidecar)
        count = len(sidecar)
    transcript = "\n".join(lines).strip() + "\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_json, atomic_write_text

    atomic_write_text(output_path, transcript)
    average_confidence = (
        sum(confidence_values) / len(confidence_values)
        if confidence_values
        else 0.0
    )
    low_confidence_ratio = len(low_confidence_segments) / max(1, len(sidecar))
    segment_payload = {
        "language": getattr(info, "language", "unknown"), "device": device,
        "compute_type": compute_type, "batched": batched, "batch_size": batch_size,
        "mode": profile, "beam_size": beam_size,
        "word_timestamps": word_timestamps,
        "chunk_length": kwargs.get("chunk_length"),
        "condition_on_previous_text": condition_previous,
        "repetition_penalty": 1.08,
        "no_repeat_ngram_size": 3,
        "vad_parameters": kwargs.get("vad_parameters"),
        "hallucination_silence_threshold": 2.0,
        "gap_recovery": gap_recovery,
        "average_confidence": round(average_confidence, 4),
        "low_confidence_ratio": round(low_confidence_ratio, 4),
        "low_confidence_segment_ids": low_confidence_segments,
        "segments": sidecar,
    }
    atomic_write_json(output_path.with_suffix(".segments.json"), segment_payload)
    quality_path = output_path.with_name("transcription_quality.json") if output_path.name == "transcript.txt" else output_path.with_suffix(".quality.json")
    atomic_write_json(
        quality_path,
        {
            "version": "0.9.11.4-r3.2.2",
            "state": "review_recommended" if low_confidence_ratio > 0.12 else "complete",
            "successful": bool(sidecar and low_confidence_ratio <= 0.25),
            "source": "whisper",
            "language": getattr(info, "language", "unknown"),
            "whisper_used": True,
            "segment_count": len(sidecar),
            "average_confidence": round(average_confidence, 4),
            "low_confidence_ratio": round(low_confidence_ratio, 4),
            "low_confidence_segment_ids": low_confidence_segments,
            "device": device,
            "model": model_name,
            "mode": profile,
            "gap_recovery": gap_recovery,
        },
    )
    if progress: progress(f"Transcricao concluida ({count} trechos, {device}).", 0.70)
    try:
        checkpoint_path.unlink(missing_ok=True)
    except Exception:
        pass
    return transcript

# === A1.13.10 WHOLE PIPELINE RESOURCE ORCHESTRATOR BEGIN ===
# Prefer remote Groq Whisper for new ASR work, while preserving captions,
# cached transcripts and the exact native transcript/segments/quality surfaces.
import inspect as _a11310_inspect
import os as _a11310_os
from pathlib import Path as _A11310Path
_a11310_native_transcribe_video = _a11312110b_pre_supersession_transcribe_video
_a11310_native_transcribe_video_signature = _a11310_inspect.signature(_a11310_native_transcribe_video)

def transcribe_video(*args, **kwargs):
    _engine_explicit = kwargs.pop("engine", None)
    if _engine_explicit is None:
        _engine_explicit = kwargs.pop("asr_engine", None)
    else:
        kwargs.pop("asr_engine", None)
    _diarize = bool(kwargs.pop("diarize", False))
    _language = kwargs.pop("language", None)
    try:
        from novelfinder.services.whisperx_engine import (
            ENGINE_WHISPERX as _WX_ENGINE,
            resolve_asr_engine as _resolve_asr_engine,
            transcribe_with_whisperx as _transcribe_whisperx,
        )
        if _resolve_asr_engine(_engine_explicit) == _WX_ENGINE:
            _bound_wx = _a11310_native_transcribe_video_signature.bind_partial(*args, **kwargs)
            _values_wx = dict(_bound_wx.arguments)
            return _transcribe_whisperx(
                _values_wx.get("media_path"),
                _values_wx.get("output_path"),
                str(_values_wx.get("model_name") or "small"),
                _values_wx.get("progress"),
                language=_language,
                diarize=_diarize,
                force=bool(_values_wx.get("force", False)),
            )
    except ValueError:
        raise
    except RuntimeError:
        raise
    except Exception:
        # Falha ao resolver o motor nao pode virar fallback silencioso quando
        # o WhisperX foi pedido explicitamente.
        if str(_engine_explicit or "").strip().casefold() in {"whisperx", "whisper-x", "whisper_x"}:
            raise
    try:
        _bound = _a11310_native_transcribe_video_signature.bind_partial(*args, **kwargs)
        _values = dict(_bound.arguments)
        _media = _values.get("media_path")
        _output = _values.get("output_path")
        _progress = _values.get("progress")
        _force = bool(_values.get("force", False))
        _caption = policy_dynamic_value('dyn_2a58a0f88caccc310a027784', _values.get("caption_path"))
        _mode = str(_values.get("mode") or "").casefold()
        if _caption and _A11310Path(str(_caption)).is_file():
            return _a11310_native_transcribe_video(*args, **kwargs)
        if _output and _A11310Path(str(_output)).is_file() and not _force:
            return _a11310_native_transcribe_video(*args, **kwargs)
        if _mode in {"caption", "captions", "subtitle", "subtitles", "reuse", "existing"}:
            return _a11310_native_transcribe_video(*args, **kwargs)
        from novelfinder.services.whole_pipeline_resource_orchestrator_a11310 import (
            groq_transcribe_native as _a11310_remote_asr,
            load_settings as _a11310_load_settings,
            should_prefer_remote_asr as _a11310_prefer_remote_asr,
        )
        _root = derive_project_root()
        _prefer, _reason = _a11310_prefer_remote_asr(_root)
        if _prefer and _media and _output:
            try:
                return _a11310_remote_asr(_media, _output, progress=_progress, root=_root)
            except Exception as _remote_exc:
                _settings = _a11310_load_settings(_root)
                if not bool(_settings.get("remote_asr_fallback_local", True)):
                    raise
                # Local fallback remains available, but its worker count is
                # now constrained by the shared pressure governor.
                return _a11310_native_transcribe_video(*args, **kwargs)
    except Exception:
        return _a11310_native_transcribe_video(*args, **kwargs)
    return _a11310_native_transcribe_video(*args, **kwargs)

transcribe_video.__signature__ = _a11310_native_transcribe_video_signature
transcribe_video.__name__ = _a11310_native_transcribe_video.__name__
# === A1.13.10 WHOLE PIPELINE RESOURCE ORCHESTRATOR END ===
