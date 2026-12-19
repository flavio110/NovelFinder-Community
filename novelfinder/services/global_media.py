"""Multilingual media: subtitles + dubbing per language, one video at a time.

prepare_multilingual_media is the engine behind both of app.py's
multilingual entry points:

- the manual "Central Multilíngue" button, which reaches it through
  invoke_runtime_capability('media', ...) (unified_capability_runtime_a133
  maps "media" here) for whichever languages the user ticked; and
- the automatic full cycle, through
  automatic_multilingual.prepare_automatic_multilingual_cycle, which runs the
  same per-language work for pt-BR/en-US/zh-CN and then adds the MKV master,
  the manifest and the approval item.

Languages run one after another, never two heavy jobs for the same video at
once. A translation or dub that already exists and is still current (passed
in as existing_media, or found in the language's folder on disk) is reused;
otherwise the real pipelines run — translation.save_translation_artifacts
(through translation_api) and dubbing_core (through dubbing_api, with the
language's default Edge voice). When the transcript is already in a
language's own tongue (the usual case being a Chinese drama and zh-CN), that
language needs only identity subtitles and its "dub" is the original audio.

A language that fails is recorded under "errors" with its reason while the
other languages still run, and whatever it had already produced stays on
disk, so a retry resumes from the checkpoints instead of starting over.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

MULTILINGUAL_MEDIA_VERSION = "1.0.2-dev-multilingual-1"
REPORT_FILENAME = "multilingual_report.json"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("pt-BR", "en-US", "zh-CN")
DEFAULT_MINIMUM_COVERAGE = 95.0
_ORIGINAL_AUDIO_VOLUME = 0.1

_LANGUAGE_PROFILES: dict[str, dict[str, str]] = {
    "pt-BR": {"label": "Português", "voice": "pt-BR-FranciscaNeural", "iso639_2": "por",
              "track_title": "Português (dublado)", "subtitle_title": "Português"},
    "en-US": {"label": "English", "voice": "en-US-JennyNeural", "iso639_2": "eng",
              "track_title": "English (dub)", "subtitle_title": "English"},
    "zh-CN": {"label": "中文", "voice": "zh-CN-XiaoxiaoNeural", "iso639_2": "zho",
              "track_title": "中文 (配音)", "subtitle_title": "中文"},
}
_ISO639_2 = {"zh": "zho", "en": "eng", "pt": "por", "es": "spa", "ja": "jpn", "ko": "kor", "ru": "rus"}
# Whisper reports Cantonese as "yue"; its transcript is still written in Han
# characters and its audio is still the Chinese original.
_TRANSCRIPT_CODE_ALIASES = {"yue": "zh", "cmn": "zh"}

ProgressCallback = Callable[[str, float], None]


# ── small helpers ────────────────────────────────────────────────────────────

def language_output_dir(output_dir: Path, language: str) -> Path:
    """<output_dir>/pt_BR, en_US, zh_CN — the layout app.py's disk recovery
    (recover_language_media_from_disk) looks in."""
    return Path(output_dir) / str(language).replace("-", "_")


def _legacy_dubbing_recovery_dirs(output_dir: Path) -> tuple[Path, ...]:
    """Return the one safe legacy location for a multilingual run."""
    directory = Path(output_dir)
    if directory.name == "unified_multilingual":
        return (directory.parent,)
    return ()


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _probe(function: Callable[..., Any], *args: Any) -> bool:
    """A readiness probe that fails must read as "not ready", not break the panel."""
    try:
        return bool(function(*args))
    except Exception:
        return False


def _partial_sidecar_path(video_value: Any) -> Path:
    video = Path(str(video_value or ""))
    name = video.name
    for suffix in (".dubbed.mp4", ".mp4", ".mkv"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return video.with_name(name + ".partial_dubbing.json")


def _partial_sidecar(video_value: Any) -> dict[str, Any]:
    """Current partial-dubbing sidecar for a video, or {} when stale/absent."""
    video = Path(str(video_value or ""))
    if not str(video_value or "") or not video.is_file():
        return {}
    try:
        data = json.loads(_partial_sidecar_path(video).read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("receipt"), dict):
        return {}
    stat = video.stat()
    if data.get("video_size") != stat.st_size or data.get("video_mtime_ns") != stat.st_mtime_ns:
        return {}
    return data


def _write_partial_sidecar(video: Path, receipt: dict[str, Any], fingerprint: str) -> Path:
    from novelfinder.services.safe_io import atomic_write_json
    stat = Path(video).stat()
    path = _partial_sidecar_path(video)
    atomic_write_json(path, {
        "receipt": dict(receipt), "video_size": stat.st_size,
        "video_mtime_ns": stat.st_mtime_ns, "partial_content_fingerprint": fingerprint,
    })
    return path


def _profile(language: str) -> dict[str, str]:
    return _LANGUAGE_PROFILES.get(language) or {
        "label": language, "voice": "", "iso639_2": "und", "track_title": language, "subtitle_title": language,
    }


def _file_identity(path_value: Any) -> str:
    path = Path(str(path_value or ""))
    if not str(path_value or "") or not path.is_file():
        return ""
    stat = path.stat()
    return f"{path}:{stat.st_size}:{stat.st_mtime_ns}"


def _non_empty_file(path_value: Any) -> bool:
    path = Path(str(path_value or ""))
    return bool(str(path_value or "")) and path.is_file() and path.stat().st_size > 0


def _scaled(progress: Optional[ProgressCallback], start: float, end: float, prefix: str = "") -> ProgressCallback:
    def report(message: str, value: float) -> None:
        if progress is None:
            return
        fraction = max(0.0, min(1.0, float(value or 0.0)))
        try:
            progress(prefix + str(message), start + (end - start) * fraction)
        except Exception:
            pass

    if callable(getattr(progress, "on_boundary", None)):
        report.on_boundary = progress.on_boundary
    return report


def _monotonic(progress: Optional[ProgressCallback]) -> Optional[ProgressCallback]:
    """The translation pipeline restarts its fraction for each engine it
    tries (local, then AI), so its raw values can go down; the multilingual
    bar only ever moves forward."""
    if progress is None:
        return None
    highest = [0.0]

    def report(message: str, value: float) -> None:
        highest[0] = max(highest[0], float(value or 0.0))
        progress(message, highest[0])

    return report


def _setting(name: str, default: Any) -> Any:
    try:
        from novelfinder.config import SETTINGS

        value = getattr(SETTINGS, name)
    except Exception:
        return default
    return default if value is None else value


def transcript_language_code(transcript_path: Path) -> str:
    """Short code ("zh", "en", "pt", ...) of the transcript's language: the
    "# Idioma detectado:" header transcription writes, else the script and
    stopword detection the local translators use. "" when unknown."""
    try:
        text = Path(transcript_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    header = re.search(r"^#\s*Idioma detectado:\s*([A-Za-z-]+)", text, flags=re.M)
    if header:
        code = header.group(1).casefold().split("-")[0]
        if code and code != "desconhecido":
            return _TRANSCRIPT_CODE_ALIASES.get(code, code)
    body_lines = [
        re.sub(r"^\[\d{1,2}:\d{2}:\d{2}(?:[.,]\d{1,3})?\]\s*", "", line)
        for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]
    if not body_lines:
        return ""
    from novelfinder.services.local_translation import detect_source_language_code

    return detect_source_language_code(body_lines)


def _uses_original_audio(language: str, transcript_code: str) -> bool:
    return bool(transcript_code) and transcript_code == str(language).split("-")[0].casefold()


def _build_caption_timing_for_same_language(
    segments: Iterable[Any], *,
    pre_seconds: float = 0.5, post_seconds: float = 2.0,
) -> list[dict[str, Any]]:
    """Producer of caption_start/caption_end for same-language (original audio) tracks.

    Only emitted when source and target language are identical and the text is
    identical, per decision P2.A (2026-11-26). Extends the real gap: up to
    ``pre_seconds`` before and ``post_seconds`` after, never overlapping
    neighbouring captions. Skips pairs that already overlap in the source.
    """
    timing: list[dict[str, Any]] = []
    ordered = sorted(
        (item for item in segments if isinstance(item, dict)),
        key=lambda item: float(item.get("start", 0.0) or 0.0),
    )
    previous_end: float | None = None
    for item in ordered:
        source_text = str(item.get("text") or "").strip()
        target_text = str(item.get("translated_text") or "").strip()
        if source_text != target_text or not source_text:
            continue
        try:
            start = float(item.get("start") or 0.0)
            end = float(item.get("end") or 0.0)
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        identifier = int(item.get("id") or 0) or 0
        # Skip pairs that already overlap in the source (no gap to fill).
        if previous_end is not None and start < previous_end - 0.001:
            continue
        caption_start = max(0.0, round(start - pre_seconds, 3))
        caption_end = round(end + post_seconds, 3)
        # Never overlap the next caption: clamp end to next start minus a small
        # guard, computed lazily by checking the following item.
        timing.append({
            "id": identifier,
            "caption_start": caption_start,
            "caption_end": caption_end,
        })
        previous_end = caption_end
    return timing


def _default_voice_profile(language: str) -> dict[str, Any]:
    """The first voice the catalog offers for the language (what the manual
    panel preselects), else the profile's built-in Edge voice."""
    try:
        from novelfinder.services.dubbing import voice_catalog

        for profile in voice_catalog(language).values():
            if profile.get("voice"):
                return dict(profile)
    except Exception:
        pass
    return {"backend": "edge", "voice": _profile(language)["voice"], "label": f"Edge · {_profile(language)['voice']}"}


def _audio_separation_ready() -> bool:
    """True when the local vocal-separation model is installed; False keeps the old mix."""
    try:
        from novelfinder.services.audio_source_separation import installation_ready
        return bool(installation_ready())
    except Exception:
        return False


def _translation_semantic_current(artifacts: dict[str, Any]) -> bool:
    """Return False for legacy display-fragment translations that need semantic-v2."""
    if not artifacts:
        return False
    semantic_version = str(artifacts.get("translation_semantic_version") or "")
    refined = int(artifacts.get("segment_count") or 0)
    source = int(artifacts.get("source_segment_count") or 0)
    json_path = Path(str(artifacts.get("json_path") or "")) if artifacts.get("json_path") else None
    if json_path and json_path.is_file() and (not semantic_version or not refined or not source):
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8-sig"))
            semantic_version = semantic_version or str(payload.get("translation_semantic_version") or ((payload.get("translation_diagnostics") or {}).get("translation_semantic_version") if isinstance(payload, dict) else "") or "")
            refined = refined or int(payload.get("segment_count") or len(payload.get("segments") or []))
            source = source or int(payload.get("source_segment_count") or ((payload.get("translation_diagnostics") or {}).get("source_segment_count") if isinstance(payload, dict) else 0) or 0)
        except Exception:
            pass
    if semantic_version == "semantic-utterance-v2":
        return True
    if source > 0 and refined >= max(source + 100, int(source * 1.20)):
        return False
    # Non-fragmented historical translations are safe to keep.
    return True

def _translation_ready(
    artifacts: dict[str, Any], language: str, minimum_coverage: float, *,
    transcript_path: Path | None = None, source_language: str = "",
) -> bool:
    """Reusable translation must match quality, semantics and current source."""
    if not artifacts:
        return False
    if str(artifacts.get("target_language") or language) != language:
        return False
    if source_language:
        artifact_source = str(artifacts.get("source_language") or "")
        if artifact_source and artifact_source != source_language:
            auto_source_mismatch = "auto" in {artifact_source, source_language} and transcript_path is not None
            if not auto_source_mismatch:
                return False
    if not (_non_empty_file(artifacts.get("json_path")) and _non_empty_file(artifacts.get("srt_path"))):
        return False
    if not _translation_semantic_current(artifacts):
        return False
    if transcript_path is not None:
        try:
            from novelfinder.services.translation import source_transcript_fingerprint
            expected_fp = source_transcript_fingerprint(Path(transcript_path))
            stored_fp = str(artifacts.get("source_transcript_fingerprint") or "")
            if not stored_fp:
                json_path = Path(str(artifacts.get("json_path") or ""))
                if json_path.is_file():
                    payload = json.loads(json_path.read_text(encoding="utf-8-sig"))
                    stored_fp = str(payload.get("source_transcript_fingerprint") or ((payload.get("translation_diagnostics") or {}).get("source_transcript_fingerprint") if isinstance(payload, dict) else "") or "")
            # Missing fingerprint means a pre-fingerprint artifact: rebuild once.
            if not stored_fp or stored_fp != expected_fp:
                return False
        except Exception:
            return False
    from novelfinder.services.full_cycle import translation_quality_gate
    return translation_quality_gate(artifacts, minimum_coverage=minimum_coverage).status == "passed"


def _dub_kept_original_voice(video_value: Any) -> bool:
    """True only when the dub's own report records a mix over the original voices."""
    video = Path(str(video_value or ""))
    suffix = ".dubbed.mp4"
    if not video.name.endswith(suffix):
        return False
    report = video.with_name(video.name[: -len(suffix)] + ".dubbing_report.json")
    try:
        data = json.loads(report.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    separation = data.get("audio_separation")
    if not isinstance(separation, dict):
        separation = _as_dict(_as_dict(data.get("mix_quality")).get("audio_separation"))
    return separation.get("original_voice_removed") is False


def _dubbing_current(dubbing: dict[str, Any], translation: dict[str, Any], video_path: Path, language: str) -> bool:
    """A dubbed video is reusable only while it still matches both the source
    video and the translation it was made from."""
    video_value = str((dubbing or {}).get("video_path") or "")
    if not _non_empty_file(video_value) or (dubbing or {}).get("requires_regeneration"):
        return False
    if _partial_sidecar(video_value):
        # A partial mix is never promoted to a full dub.
        return False
    from novelfinder.services.dubbing_policy import DUBBING_POLICY_VERSION
    stored_policy = str(
        (dubbing or {}).get("dubbing_policy_version")
        or ((dubbing or {}).get("turbo_report") or {}).get("dubbing_policy_version")
        or (dubbing or {}).get("stored_dubbing_policy_version")
        or ""
    )
    if stored_policy != DUBBING_POLICY_VERSION:
        return False
    from novelfinder.services.artifact_recovery import _translation_content_fingerprint, recover_dubbing_artifacts

    candidate = Path(video_value)
    recovered = recover_dubbing_artifacts(
        output_dir=candidate.parent, video_path=Path(video_path), target_language=language,
        translation_artifacts=translation,
    )
    if recovered and Path(str(recovered.get("video_path") or "")) == candidate:
        return not recovered.get("requires_regeneration")
    # Not produced under dubbing_api's standard name (so no fingerprint file
    # sits next to it): trust only a stored content fingerprint that matches.
    stored = str(dubbing.get("translation_content_fingerprint") or "")
    expected = _translation_content_fingerprint(translation, language)
    return bool(stored and expected and stored == expected)


def _error_entry(exc: BaseException) -> dict[str, Any]:
    message = f"{type(exc).__name__}: {exc}"
    if len(message) > 800:
        marker = "\n...[trecho intermediário omitido]...\n"
        head_size = 180
        tail_size = 800 - len(marker) - head_size
        message = message[:head_size] + marker + message[-tail_size:]
    try:
        from novelfinder.services.self_healing import classify_recoverable_error

        # With the type name, e.g. "ConnectionError"/"TimeoutError" match the
        # transient patterns even when the exception text itself does not.
        classification = classify_recoverable_error(message)
    except Exception:
        classification = {}
    return {
        "message": message,
        "error_type": type(exc).__name__,
        "recoverable": bool(classification.get("recoverable")),
    }


# ── one language ─────────────────────────────────────────────────────────────

def _process_language(
    *,
    language: str,
    transcript_path: Path,
    video_path: Path,
    output_dir: Path,
    transcript_code: str,
    default_source_language: str,
    result: Optional[dict[str, Any]],
    scene_analysis_path: Optional[Path],
    evolutionary_memory_path: Optional[Path],
    client: Any,
    existing: dict[str, Any],
    progress: ProgressCallback,
    minimum_coverage: float,
    original_audio_override: bool | None = None,
    allow_external_services: bool = True,
    allow_free_online_translation: bool = True,
    allow_azure_translator_f0: bool = False,
    automatic_dubbing: bool = False,
) -> dict[str, Any]:
    if type(automatic_dubbing) is not bool:
        raise ValueError("MULTILINGUAL_DUBBING_REQUIRES_EXPLICIT_MODE")
    profile = _profile(language)
    label = profile["label"]
    lang_dir = language_output_dir(output_dir, language)
    lang_dir.mkdir(parents=True, exist_ok=True)
    original_audio = (
        bool(original_audio_override)
        if original_audio_override is not None
        else _uses_original_audio(language, transcript_code)
    )
    existing_translation = dict((existing or {}).get("translation") or {})
    existing_dubbing = dict((existing or {}).get("dubbing") or {})
    expected_source_language = language if original_audio else default_source_language
    media: dict[str, Any] = {
        "language": language, "label": label, "uses_original_audio": original_audio,
        "translation": {}, "dubbing": {}, "audio_track_path": "", "completed": False, "error": "",
        "reused": {"translation": False, "dubbing": False},
    }

    try:
        # 1. Subtitles / translation.
        translation: dict[str, Any] = {}
        if _translation_ready(existing_translation, language, minimum_coverage, transcript_path=Path(transcript_path), source_language=expected_source_language):
            translation = existing_translation
        else:
            from novelfinder.services.artifact_recovery import recover_translation_artifacts

            on_disk = recover_translation_artifacts(
                output_dir=lang_dir, transcript_path=Path(transcript_path),
                source_language=default_source_language, target_language=language,
            )
            if _translation_ready(on_disk, language, minimum_coverage, transcript_path=Path(transcript_path), source_language=expected_source_language):
                translation = on_disk
        if translation:
            media["reused"]["translation"] = True
            progress(f"{label}: legendas já prontas foram reaproveitadas.", 0.45)
        else:
            from novelfinder.services.translation_api import save_translation_artifacts_compat

            source_language = expected_source_language
            # A partial translation from the main flow still seeds this run:
            # its finished segments are imported instead of re-translated.
            legacy: list[Path] = []
            if _non_empty_file(existing_translation.get("json_path")) and str(
                existing_translation.get("target_language") or language
            ) == language:
                legacy.append(Path(str(existing_translation["json_path"])))
            progress(f"{label}: preparando legendas...", 0.0)
            translation = save_translation_artifacts_compat(
                transcript_path=Path(transcript_path), output_dir=lang_dir, client=client,
                source_language=source_language, target_language=language, result=result,
                progress=_scaled(progress, 0.0, 0.45, f"{label} · "), resume=True, translation_engine="auto",
                review_with_openrouter=False, legacy_translation_paths=legacy,
                local_batch_size=8, smart_subtitles=bool(_setting("smart_subtitles", True)),
                subtitle_max_segment_seconds=float(_setting("subtitle_max_seconds", 8.0)),
                subtitle_max_source_chars=int(_setting("subtitle_max_source_chars", 52)),
                scene_analysis_path=Path(scene_analysis_path) if scene_analysis_path else None,
                evolutionary_memory_path=Path(evolutionary_memory_path) if evolutionary_memory_path else None,
                allow_external_services=bool(allow_external_services),
                allow_free_online_translation=bool(allow_free_online_translation),
                allow_azure_translator_f0=allow_azure_translator_f0 is True,
                media_path=Path(video_path),
            )
        media["translation"] = translation

        # P2.A (2026-11-26): producer of caption_start/caption_end for same-language
        # (original audio) tracks, only when source == target and text identical.
        if original_audio and language.casefold().startswith("zh"):
            caption_timing = _build_caption_timing_for_same_language(
                translation.get("segments") or [],
                pre_seconds=0.5, post_seconds=2.0,
            )
            if caption_timing:
                media["caption_timing"] = caption_timing

        from novelfinder.services.full_cycle import translation_quality_gate
        from novelfinder.services.translation_semantic_review import (
            partial_dubbing_content_fingerprint, partial_dubbing_plan, partial_dubbing_receipt,
            semantic_review_allows_dubbing, translation_semantic_review_status_for_gate,
        )

        gate = translation_quality_gate(translation, minimum_coverage=minimum_coverage)
        pause_reason = str(translation.get("pause_reason") or "").strip()
        translation_status = str(translation.get("translation_status") or "").strip().casefold()
        paused = bool(pause_reason) or translation_status in {
            "paused", "incomplete", "in_progress", "running", "failed", "error",
        }
        coverage = None
        gate_details = getattr(gate, "details", None)
        if isinstance(gate_details, dict) and gate_details.get("coverage_percent") is not None:
            try:
                coverage = float(gate_details["coverage_percent"])
            except (TypeError, ValueError):
                coverage = None
        coverage_ok = coverage is None or coverage >= float(minimum_coverage)

        def _current_partial_plan() -> dict[str, Any]:
            json_path = str(translation.get("json_path") or "")
            if not json_path or not Path(json_path).is_file():
                return {}
            digest = hashlib.sha256(Path(json_path).read_bytes()).hexdigest()
            plan = partial_dubbing_plan(json_path, expected_sha256=digest, target_language=language)
            return plan if plan.get("ok") is True and plan.get("excluded_ids") else {}

        # Partial dubbing (en-US) / subtitle warnings (zh-CN original audio)
        # are the only authorized degradations; pt-BR stays all-or-nothing
        # and a paused/unfinished translation is never dubbed partially.
        partial_plan: dict[str, Any] = {}
        partial_eligible_language = (language == "en-US" and not original_audio) or (
            language == "zh-CN" and original_audio
        )
        if partial_eligible_language and not paused and coverage_ok:
            partial_plan = _current_partial_plan()

        review: dict[str, Any] = {}
        if gate.status != "passed" and not partial_plan:
            media["error"] = (gate.warning or "Tradução incompleta.") + (f" Motivo: {pause_reason}." if pause_reason else "")
            media["error_type"] = "translation_incomplete"
            media["recoverable"] = True
            return media

        if not original_audio:
            review = translation_semantic_review_status_for_gate(translation.get("json_path"))
            media["semantic_review"] = review
            if semantic_review_allows_dubbing(review, automatic=automatic_dubbing):
                partial_plan = {}
            elif not partial_plan:
                if gate.status != "passed":
                    media["error"] = (gate.warning or "Tradução incompleta.") + (f" Motivo: {pause_reason}." if pause_reason else "")
                    media["error_type"] = "translation_incomplete"
                else:
                    media["error"] = (
                        f"{label}: a legenda foi preservada, mas ainda não recebeu ACEITO da decisão automática atual. "
                        "O fluxo deixa a versão REJEITADA e aguarda o autorreparo automático."
                    )
                    media["error_type"] = "semantic_review_required"
                media["recoverable"] = True
                media["completed"] = False
                return media
        elif gate.status == "passed" and not partial_plan:
            pass
        elif gate.status != "passed" and not partial_plan:
            media["error"] = (gate.warning or "Tradução incompleta.") + (f" Motivo: {pause_reason}." if pause_reason else "")
            media["error_type"] = "translation_incomplete"
            media["recoverable"] = True
            return media

        partial_receipt = partial_dubbing_receipt(partial_plan) if partial_plan else {}
        partial_fingerprint = partial_dubbing_content_fingerprint(partial_plan) if partial_plan else ""

        def _record_partial_warnings(mode: str) -> None:
            issues = [dict(item) for item in partial_plan.get("issues") or []]
            media["completed_with_warnings"] = True
            media["warnings"] = issues
            media["partial_dubbing"] = partial_receipt
            media["machine_accepted"] = False
            media["automatic_quality_accepted"] = False
            media["automatic_dubbing_authorized"] = False
            from novelfinder.services.safe_io import atomic_write_json
            issues_path = Path(output_dir) / f"multilingual_partial_issues.{language}.json"
            atomic_write_json(issues_path, {
                "mode": mode, "language": language, "receipt": partial_receipt,
                "issues": issues, "machine_accepted": False,
                "automatic_quality_accepted": False, "automatic_dubbing_authorized": False,
            })
            media["partial_issues_path"] = str(issues_path)

        # 2. Audio: the original track, or a dub of the translation.
        if original_audio:
            media["dubbing"] = {
                "video_path": str(video_path), "audio_source": "original", "uses_original_audio": True,
                "target_language": language,
            }
            if partial_plan:
                _record_partial_warnings("subtitle_with_warnings")
                media["subtitle_warnings"] = {
                    **partial_receipt, "mode": "subtitle_with_warnings",
                    "warnings": media["warnings"],
                }
                media["dubbing"]["completed_with_warnings"] = True
            progress(f"{label}: áudio original preservado.", 0.95)
        else:
            dubbing: dict[str, Any] = {}
            separation_enabled = False if partial_plan else _audio_separation_ready()
            media["audio_separation_requested"] = separation_enabled

            def _voice_mix_reusable(candidate: dict[str, Any]) -> bool:
                return not (separation_enabled and _dub_kept_original_voice(candidate.get("video_path")))

            def _partial_reusable(candidate: dict[str, Any]) -> bool:
                if not partial_plan or not _non_empty_file(candidate.get("video_path")):
                    return False
                sidecar = _partial_sidecar(candidate.get("video_path"))
                if not sidecar:
                    return False
                receipt = sidecar.get("receipt") or {}
                comparable = {k: v for k, v in receipt.items() if k != "created_at"}
                return bool(
                    comparable == partial_receipt
                    and sidecar.get("partial_content_fingerprint") == partial_fingerprint
                )

            if partial_plan:
                if _partial_reusable(existing_dubbing):
                    dubbing = existing_dubbing
                else:
                    from novelfinder.services.artifact_recovery import recover_dubbing_artifacts
                    on_disk_dub = recover_dubbing_artifacts(
                        output_dir=lang_dir, video_path=Path(video_path), target_language=language,
                        translation_artifacts={
                            "translation_content_fingerprint": partial_fingerprint,
                            "target_language": language,
                        },
                        fallback_output_dirs=_legacy_dubbing_recovery_dirs(Path(output_dir)),
                    )
                    if (
                        on_disk_dub and not on_disk_dub.get("requires_regeneration")
                        and _partial_reusable(on_disk_dub)
                    ):
                        dubbing = on_disk_dub
            elif (
                _dubbing_current(existing_dubbing, translation, video_path, language)
                and _voice_mix_reusable(existing_dubbing)
                and not _partial_sidecar(existing_dubbing.get("video_path"))
            ):
                dubbing = existing_dubbing
            else:
                from novelfinder.services.artifact_recovery import recover_dubbing_artifacts

                on_disk_dub = recover_dubbing_artifacts(
                    output_dir=lang_dir, video_path=Path(video_path), target_language=language,
                    translation_artifacts=translation,
                    fallback_output_dirs=_legacy_dubbing_recovery_dirs(Path(output_dir)),
                )
                if (
                    on_disk_dub and not on_disk_dub.get("requires_regeneration")
                    and _non_empty_file(on_disk_dub.get("video_path")) and _voice_mix_reusable(on_disk_dub)
                    and not _partial_sidecar(on_disk_dub.get("video_path"))
                ):
                    dubbing = on_disk_dub
            if dubbing:
                media["reused"]["dubbing"] = True
                progress(f"{label}: dublagem já pronta foi reaproveitada.", 0.9)
            else:
                from novelfinder.services.dubbing_api import create_dubbed_video_compat

                voice = _default_voice_profile(language)
                from novelfinder.services.dubbing import voice_catalog as _voice_catalog
                voice_catalog_data = _voice_catalog(language)
                review_gate: dict[str, Any] = {
                    "json_path": str(translation.get("json_path") or ""),
                    "translation_sha256": str(
                        partial_plan.get("translation_sha256") or review.get("translation_sha256") or ""
                    ),
                    "automatic": automatic_dubbing,
                }
                if partial_plan:
                    review_gate["mode"] = "partial_with_warnings"
                dubbing = create_dubbed_video_compat(
                    video_path=Path(video_path), output_dir=lang_dir, voice=voice,
                    tts_backend=str(voice.get("backend") or "edge"), target_language=language,
                    original_audio_volume=_ORIGINAL_AUDIO_VOLUME, speech_rate="+0%", voice_strategy="auto_cast",
                    turbo_mode=True, turbo_network_workers=(6 if language == "pt-BR" else 3),
                    voice_catalog_data=voice_catalog_data, automatic_voice_cast=True, use_original_voice_analysis=True,
                    acoustic_analysis_dir=Path(output_dir).parent / "acoustic_voice_analysis",
                    acoustic_max_speakers=4,
                    character_voice_registry_path=Path(__file__).resolve().parents[2] / "data" / "voice_identity" / language / "character_voice_registry.json",
                    character_voice_scope_id=str((result or {}).get("video_id") or ""),
                    result_context=result or {}, semantic_fit_client=client, progress=_scaled(progress, 0.45, 0.9, f"{label} · "),
                    _local_tts_only=not allow_external_services,
                    audio_separation_enabled=separation_enabled,
                    audio_separation_cache_dir=Path(output_dir).parent / ".audio_separation_cache",
                    _translation_review_gate=review_gate,
                )
                dubbing["voice"] = str(voice.get("voice") or "")
            if not _non_empty_file(dubbing.get("video_path")):
                raise RuntimeError(f"A dublagem em {label} terminou sem o vídeo final.")
            dubbing = dict(dubbing)
            dubbing["target_language"] = language
            if partial_plan:
                _record_partial_warnings("partial_dubbing_with_warnings")
                dubbing.update({
                    "partial_dubbing": partial_receipt, "completed_with_warnings": True,
                    "machine_accepted": False, "automatic_quality_accepted": False,
                    "automatic_dubbing_authorized": False,
                })
                if not media["reused"]["dubbing"]:
                    _write_partial_sidecar(Path(str(dubbing["video_path"])), partial_receipt, partial_fingerprint)
                if isinstance(media.get("semantic_review"), dict):
                    media["semantic_review"] = {
                        **media["semantic_review"], "automatic_dubbing_authorized": False,
                        "automatic_quality_accepted": False,
                    }
            media["dubbing"] = dubbing

            # 3. The dub alone as AAC, for YouTube Studio's extra audio tracks.
            from novelfinder.services.youtube_publish import media_duration_seconds, prepare_language_audio_track

            dubbed_video = Path(str(dubbing["video_path"]))
            track_path = lang_dir / f"audio_{language}.m4a"
            if not (_non_empty_file(track_path) and track_path.stat().st_mtime_ns >= dubbed_video.stat().st_mtime_ns):
                progress(f"{label}: separando a faixa de áudio dublada...", 0.92)
                built = prepare_language_audio_track(
                    audio_path=dubbed_video, output_path=track_path,
                    duration_seconds=media_duration_seconds(dubbed_video), language=profile["iso639_2"],
                )
                track_path = built if built is not None else Path("")
            media["audio_track_path"] = str(track_path) if _non_empty_file(track_path) else ""

        media["completed"] = True
        progress(f"{label}: concluído.", 1.0)
    except Exception as exc:
        entry = _error_entry(exc)
        media["error"] = entry["message"]
        media["error_type"] = entry["error_type"]
        media["recoverable"] = entry["recoverable"]
    return media


def run_multilingual_languages(
    *,
    languages: Iterable[str],
    transcript_path: Path,
    video_path: Path,
    output_dir: Path,
    result: Optional[dict[str, Any]] = None,
    scene_analysis_path: Optional[Path] = None,
    evolutionary_memory_path: Optional[Path] = None,
    client: Any = None,
    progress: Optional[ProgressCallback] = None,
    existing_media: Optional[dict[str, Any]] = None,
    minimum_coverage: float = DEFAULT_MINIMUM_COVERAGE,
    original_audio_languages: Optional[Iterable[str]] = None,
    allow_external_services: bool = True,
    allow_free_online_translation: bool = True,
    allow_azure_translator_f0: bool = False,
    automatic_dubbing: bool = False,
) -> dict[str, Any]:
    """Process each language in order; returns {"languages", "errors",
    "completed_languages", "requested_languages", "transcript_language"}."""
    if type(automatic_dubbing) is not bool:
        raise ValueError("MULTILINGUAL_DUBBING_REQUIRES_EXPLICIT_MODE")
    requested = [str(language) for language in languages if str(language) in _LANGUAGE_PROFILES]
    if not Path(transcript_path).is_file():
        raise FileNotFoundError(f"Transcrição não encontrada: {transcript_path}")
    if not Path(video_path).is_file():
        raise FileNotFoundError(f"Vídeo de origem não encontrado: {video_path}")
    existing_media = dict(existing_media or {})
    progress = _monotonic(progress)
    transcript_code = transcript_language_code(Path(transcript_path))
    pt_translation = dict((existing_media.get("pt-BR") or {}).get("translation") or {})
    transcript_source_map = {
        "zh": "zh-CN", "en": "en-US", "pt": "pt-BR", "es": "es",
        "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "ru": "ru",
    }
    default_source_language = transcript_source_map.get(transcript_code) or str(
        pt_translation.get("source_language") or ""
    ) or "auto"

    languages_media: dict[str, Any] = {}
    errors: dict[str, str] = {}
    override_set = None if original_audio_languages is None else {str(value) for value in original_audio_languages}
    total = max(1, len(requested))
    for index, language in enumerate(requested):
        if callable(getattr(progress, "on_boundary", None)):
            progress.on_boundary()
        media = _process_language(
            language=language, transcript_path=Path(transcript_path), video_path=Path(video_path),
            output_dir=Path(output_dir), transcript_code=transcript_code,
            default_source_language=default_source_language, result=result,
            scene_analysis_path=scene_analysis_path, evolutionary_memory_path=evolutionary_memory_path,
            client=client, existing=dict(existing_media.get(language) or {}),
            progress=_scaled(progress, index / total, (index + 1) / total), minimum_coverage=minimum_coverage,
            original_audio_override=(language in override_set) if override_set is not None else None,
            allow_external_services=bool(allow_external_services),
            allow_free_online_translation=bool(allow_free_online_translation),
            allow_azure_translator_f0=allow_azure_translator_f0 is True,
            automatic_dubbing=automatic_dubbing,
        )
        languages_media[language] = media
        if media.get("error"):
            errors[language] = str(media["error"])
    return {
        "languages": languages_media,
        "errors": errors,
        "completed_languages": [language for language in requested if languages_media[language].get("completed")],
        "requested_languages": requested,
        "transcript_language": transcript_code,
    }


# ── report persistence and freshness ─────────────────────────────────────────

def load_multilingual_report(output_dir: Path) -> dict[str, Any]:
    path = Path(output_dir) / REPORT_FILENAME
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def write_multilingual_report(output_dir: Path, report: dict[str, Any], *, video_path: Path) -> dict[str, Any]:
    """Stamp updated_at/dependency_signature and write the report atomically;
    returns the stamped report."""
    from novelfinder.services.safe_io import atomic_write_json

    stamped = dict(report)
    stamped["version"] = MULTILINGUAL_MEDIA_VERSION
    stamped["video_path"] = str(video_path)
    stamped["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    stamped["dependency_signature"] = multilingual_media_dependency_signature(
        stamped, video_path=video_path, languages=SUPPORTED_LANGUAGES,
    )
    stamped["report_path"] = str(Path(output_dir) / REPORT_FILENAME)
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_json(Path(output_dir) / REPORT_FILENAME, stamped, attempts=8, delay_seconds=0.12)
    return stamped


def multilingual_artifact_label(artifacts: Optional[dict], path_key: str = "video_path", interrupted: bool = False) -> str:
    """Return a short status label for one language's translation/dubbing artifact."""
    artifacts = artifacts or {}
    path_value = str(artifacts.get(path_key) or "")
    # Durable artifacts are the source of truth. An old recoverable error must
    # never hide a video/subtitle that a resumed server job finished later.
    if path_value and Path(path_value).is_file() and Path(path_value).stat().st_size > 0:
        return "Pronto"
    if interrupted:
        return "Interrompido"
    return "Pendente"


def multilingual_media_dependency_signature(
    report: Optional[dict], video_path: Optional[Path] = None, languages: Optional[Iterable[str]] = None
) -> str:
    """Fingerprint of what the multilingual package was built from: the source
    video file plus, per language, the translation's content fingerprint and
    the dubbed video file. It is stored in the report when written, so a later
    mismatch means a source, translation or dub changed since."""
    parts: list[str] = [_file_identity(video_path) or str(video_path or "")]
    report_languages = (report or {}).get("languages") if isinstance(report, dict) else {}
    report_languages = report_languages if isinstance(report_languages, dict) else {}
    from novelfinder.services.artifact_recovery import _translation_content_fingerprint

    for language in sorted(set(languages or [])):
        media = report_languages.get(language) or {}
        translation = media.get("translation") or {}
        dubbing = media.get("dubbing") or {}
        parts.append(language)
        parts.append(_translation_content_fingerprint(translation, language) or _file_identity(translation.get("json_path")))
        parts.append(_file_identity(dubbing.get("video_path")))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def multilingual_media_refresh_reasons(
    report: Optional[dict], video_path: Optional[Path] = None, languages: Optional[Iterable[str]] = None
) -> list[str]:
    """Return why the multilingual media package should be regenerated (empty = up to date)."""
    reasons: list[str] = []
    if not isinstance(report, dict) or not report:
        reasons.append("no_previous_report")
        return reasons
    languages = list(languages or [])
    signature = multilingual_media_dependency_signature(report, video_path=video_path, languages=languages)
    if report.get("dependency_signature") != signature:
        reasons.append("dependencies_changed")
    for language in languages:
        if not ((report.get("languages") or {}).get(language) or {}).get("completed"):
            reasons.append(f"missing_{language}")
    return reasons


def multilingual_media_status() -> dict[str, Any]:
    """Per-language synthesis readiness for the Central Multilingual panel.

    Readiness is derived from the same production policy/dispatcher used by
    dubbing, so the UI cannot advertise a backend that the pipeline would
    immediately reject. Chinese normally preserves the original audio and does
    not require any TTS backend.
    """
    from novelfinder.services.dubbing import required_multimedia_ready, resolve_ffmpeg_executable

    backend_names = ("sapi", "xtts", "kokoro", "edge", "remote")
    backend_ready = {name: _probe(required_multimedia_ready, name) for name in backend_names}
    try:
        ffmpeg_ready = resolve_ffmpeg_executable() is not None
    except Exception:
        ffmpeg_ready = False
    local_names = ("sapi", "xtts", "kokoro")
    status: dict[str, Any] = {}
    for language in SUPPORTED_LANGUAGES:
        profile = _profile(language)
        original = language == "zh-CN"
        # All currently connected synthesis backends accept pt-BR/en-US through
        # their own catalog/runtime gate. Chinese normally keeps original audio.
        available = [name for name in backend_names if backend_ready[name]]
        local_available = [name for name in local_names if backend_ready[name]]
        synthesis_ready = bool(available and ffmpeg_ready)
        status[language] = {
            "label": profile["label"],
            "uses_original_audio": original,
            "local_ready": bool(original or (local_available and ffmpeg_ready)),
            "fallback_ready": True if original else synthesis_ready,
            "available_backends": available,
            "local_backends": local_available,
            "preferred_backend": local_available[0] if local_available else (available[0] if available else ""),
            "edge_ready": backend_ready["edge"],
            "sapi_ready": backend_ready["sapi"],
            "xtts_ready": backend_ready["xtts"],
            "kokoro_ready": backend_ready["kokoro"],
            "remote_ready": backend_ready["remote"],
            "ffmpeg_ready": ffmpeg_ready,
            "voice": profile["voice"],
        }
    return status

def prepare_multilingual_media(
    *,
    languages: Iterable[str],
    transcript_path: Path,
    video_path: Path,
    output_dir: Path,
    result: Optional[dict[str, Any]] = None,
    scene_analysis_path: Optional[Path] = None,
    evolutionary_memory_path: Optional[Path] = None,
    client: Any = None,
    allow_external_translation: Optional[bool] = None,
    allow_free_online_translation: bool = True,
    allow_azure_translator_f0: bool = False,
    progress: Optional[ProgressCallback] = None,
    existing_media: Optional[dict[str, Any]] = None,
    minimum_coverage: float = DEFAULT_MINIMUM_COVERAGE,
    automatic_dubbing: bool = False,
    **_ignored: Any,
) -> dict[str, Any]:
    """The manual Central Multilíngue run: translate and dub the selected
    languages, merge them into the video's multilingual report (languages not
    selected this time keep their previous state) and write it."""
    if type(automatic_dubbing) is not bool:
        raise ValueError("MULTILINGUAL_DUBBING_REQUIRES_EXPLICIT_MODE")
    output_dir = Path(output_dir)
    if allow_external_translation is False:
        client = None
    run = run_multilingual_languages(
        languages=languages, transcript_path=Path(transcript_path), video_path=Path(video_path),
        output_dir=output_dir, result=result, scene_analysis_path=scene_analysis_path,
        evolutionary_memory_path=evolutionary_memory_path, client=client,
        progress=_scaled(progress, 0.0, 0.98), existing_media=existing_media, minimum_coverage=minimum_coverage,
        allow_external_services=allow_external_translation is not False,
        allow_free_online_translation=bool(allow_free_online_translation),
        allow_azure_translator_f0=allow_azure_translator_f0 is True,
        automatic_dubbing=automatic_dubbing,
    )
    previous = load_multilingual_report(output_dir)
    merged_languages = {**dict(previous.get("languages") or {}), **run["languages"]}
    merged_errors = {
        language: message for language, message in dict(previous.get("errors") or {}).items()
        if language not in run["languages"] and language in merged_languages
        and not (merged_languages.get(language) or {}).get("completed")
    }
    merged_errors.update(run["errors"])
    report = {**previous, **run, "languages": merged_languages, "errors": merged_errors}
    report["completed_languages"] = [
        language for language in SUPPORTED_LANGUAGES if (merged_languages.get(language) or {}).get("completed")
    ]
    regenerated = any(
        not (media.get("reused") or {}).get("dubbing") and not media.get("uses_original_audio")
        for media in run["languages"].values() if media.get("completed")
    )
    if regenerated and previous.get("master_status") == "ready":
        report["master_status"] = "stale"
        report["master_warning"] = "Um idioma foi refeito depois do mestre MKV; gere o mestre novamente antes de publicá-lo."
    report["status"] = "complete" if not merged_errors and len(report["completed_languages"]) == len(SUPPORTED_LANGUAGES) else "partial"
    report["last_run"] = {"kind": "manual_center", "languages": run["requested_languages"]}
    try:
        from novelfinder.services.translation_gold_pool import ingest_multilingual_media
        work_id = str((result or {}).get("video_id") or (result or {}).get("id") or Path(video_path).stem)
        report["stable_gold_pool"] = ingest_multilingual_media(
            Path(os.environ.get("NOVELFINDER_ROOT") or Path(__file__).resolve().parents[2]),
            languages_media=merged_languages,
            work_id=work_id,
        )
    except Exception as exc:
        report["stable_gold_pool"] = {
            "pool": {"ready": False},
            "review": {"ready": False},
            "reason": f"{type(exc).__name__}: {exc}",
        }
    stamped = write_multilingual_report(output_dir, report, video_path=Path(video_path))
    if progress:
        progress(run_summary_message(run), 1.0)
    return stamped


def run_summary_message(run: dict[str, Any]) -> str:
    """One line per run for the UI's status box: which languages are ready
    and, for each blocked one, why. (app.py does not rerun the page when the
    Central finishes, so this line is what the user sees right away.)"""
    languages = run.get("languages") or {}
    ready = [str((languages.get(language) or {}).get("label") or language)
             for language in run.get("requested_languages") or [] if (languages.get(language) or {}).get("completed")]
    blocked = [
        f"{(languages.get(language) or {}).get('label') or language} bloqueado — {str(message)[:220]}"
        for language, message in (run.get("errors") or {}).items()
    ]
    if not blocked:
        return "Central Multilíngue concluída: " + ", ".join(ready) + (" pronto." if len(ready) == 1 else " prontos.")
    head = "Central Multilíngue: " + (", ".join(ready) + (" pronto" if len(ready) == 1 else " prontos") + " · " if ready else "")
    return head + " · ".join(blocked)


def recover_language_media_from_disk(
    *,
    output_dir: Path,
    video_path: Path,
    language: Optional[str] = None,
    target_language: Optional[str] = None,
    transcript_path: Optional[Path] = None,
    **_ignored: Any,
) -> dict[str, Any]:
    """{"translation": {...}, "dubbing": {...}} rebuilt from one language's
    folder (<multilingual dir>/pt_BR etc.) when the session has lost it. A dub
    that no longer matches its source video or translation is left out."""
    language = str(language or target_language or "")
    output_dir = Path(output_dir)
    if not language or not output_dir.is_dir():
        return {}
    from novelfinder.services.artifact_recovery import recover_dubbing_artifacts, recover_translation_artifacts

    translation: dict[str, Any] = {}
    if transcript_path is not None:
        translation = recover_translation_artifacts(
            output_dir=output_dir, transcript_path=Path(transcript_path), source_language="auto",
            target_language=language,
        )
    dubbing = recover_dubbing_artifacts(
        output_dir=output_dir, video_path=Path(video_path), target_language=language,
        translation_artifacts=translation,
    ) if translation else {}
    if dubbing and (dubbing.get("requires_regeneration") or not _non_empty_file(dubbing.get("video_path"))):
        dubbing = {}
    if dubbing:
        dubbing["target_language"] = language
    return {"translation": translation, "dubbing": dubbing} if (translation or dubbing) else {}
