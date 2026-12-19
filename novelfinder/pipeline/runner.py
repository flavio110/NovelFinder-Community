"""Video identification pipeline — the orchestrator app.py loads lazily as
`novelfinder.pipeline.run_pipeline` / `rerun_conclusion_only`.

Every stage delegates to an existing module; this file only sequences them:
source (yt-dlp download, or a local file with an optional sidecar subtitle)
→ transcript (services.transcription: platform captions first, Whisper
otherwise) → optional OCR (in Piloto Automático a frame sample and the
AdaptiveDecisionEngine decide whether full OCR runs) → per-chunk evidence (AI in the tagged format,
services.search.extract_local_chunk_evidence when the AI is absent or fails)
→ evidence dossier and query plan (services.research_brain) → search and page
fetch → candidate scoring (candidate_verifier) → optional autonomous rounds
and a refinement round for the top candidate → conclusion (AI, or a
deterministic result that never invents a title) → verification, reading
sources, chapter coverage → result.json and report.html.

Rules this file enforces (docs/revisao_haiku_4_5_2026-09-24, pipeline spec):
the video's title/description are never sent to the AI as evidence; an AI
failure and a lack of evidence are reported distinctly in _metadata; a
network failure never turns into "work not found"; and rerun_conclusion_only
reuses saved evidence without downloading, transcribing or searching again.
"""
from __future__ import annotations

import logging

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from novelfinder.models import PipelineArtifacts, PipelineOptions, VideoInfo
from novelfinder.pipeline.errors import SourceUnreachableError

PIPELINE_VERSION = "1.0.2-dev"
ProgressCallback = Callable[[str, float], None]

_CHUNK_CHARS = 3200
_MAX_AI_CHUNKS = 16
_SEARCH_TIMEOUT = 20
_RESULTS_PER_QUERY = 6
_PAGE_TIMEOUT = 20
_PAGE_MAX_BYTES = 2_000_000
_CACHE_TTL_HOURS = 168.0
_OCR_SAMPLE_FRAMES = 6
_CAPTION_PREFERENCE = ("zh-Hans", "zh-CN", "zh", "zh-Hant", "zh-TW", "zh-HK", "en", "en-US", "en-GB", "ja", "ko")
_VIDEO_FORMAT = "bv*[height<=1080]+ba/b[height<=1080]/b"


class SourceDownloadError(SourceUnreachableError, RuntimeError):
    """A RuntimeError on purpose: app.py's removed-by-uploader recovery
    (_nf_run_pipeline_with_removed_source_resume_a11312106) only catches
    RuntimeError, keyed on the "[classe=...]" marker in the message."""


# ── small helpers ───────────────────────────────────────────────────────────


def _emit(progress: Optional[ProgressCallback], message: str, value: float) -> None:
    if progress:
        progress(message, max(0.0, min(1.0, float(value))))


def _stage(progress: Optional[ProgressCallback], start: float, end: float) -> Optional[ProgressCallback]:
    if not progress:
        return None

    def scaled(message: str, value: float) -> None:
        fraction = max(0.0, min(1.0, float(value or 0.0)))
        progress(message, start + (end - start) * fraction)

    return scaled


def _write_json(path: Path, data: Any) -> None:
    from novelfinder.services.safe_io import atomic_write_json

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, data)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _unique(values: Iterable[Any], limit: int) -> list[str]:
    from novelfinder.utils import unique_strings

    return unique_strings((str(value) for value in values if value), limit=limit)


def _analyses_root() -> Path:
    from novelfinder.config import SETTINGS

    return SETTINGS.data_dir / "analyses"


# ── identity ────────────────────────────────────────────────────────────────


def _is_local_path(value: str) -> bool:
    return bool(value) and not re.match(r"^[a-z][a-z0-9+.-]*://", value, re.IGNORECASE) and Path(value).is_file()


def canonical_video_id(source: str) -> str:
    """The id a source resolves to without any network call: the 11-char id
    for YouTube, a path hash for local files, "" when only the platform can
    tell (then run_pipeline asks yt-dlp and records it in the source index)."""
    value = str(source or "").strip()
    if _is_local_path(value):
        return "local_" + hashlib.sha1(str(Path(value).resolve()).encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
    from novelfinder.services.youtube import extract_video_id

    return extract_video_id(value)


def _safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")[:80] or "video"


def _source_index_path() -> Path:
    return _analyses_root() / "_source_index.json"


def _remember_source(source: str, video_id: str) -> None:
    index = _read_json(_source_index_path(), {})
    if not isinstance(index, dict):
        index = {}
    index[str(source).strip()] = video_id
    _write_json(_source_index_path(), index)


def _resolve_known_video_id(source: str) -> str:
    known = canonical_video_id(source)
    if known:
        return known
    index = _read_json(_source_index_path(), {})
    return str(index.get(str(source).strip()) or "") if isinstance(index, dict) else ""


# ── stage 1: source ─────────────────────────────────────────────────────────


def _ffmpeg_duration_seconds(video_path: Path) -> Optional[int]:
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    if not ffmpeg:
        return None
    try:
        probe = subprocess.run([ffmpeg, "-i", str(video_path)], capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(int(hours) * 3600 + int(minutes) * 60 + float(seconds))


def _write_caption_diagnostic(work_dir: Path, caption_path: Path, source: str, language: str) -> Path:
    diagnostic_path = work_dir / "caption_diagnostic.json"
    _write_json(diagnostic_path, {
        "selected_source": source,
        "selected_language": language,
        "caption_path": str(caption_path),
    })
    return diagnostic_path


def _local_source(path: Path, work_dir: Path, video_id: str) -> tuple[VideoInfo, Optional[Path], Optional[Path]]:
    """Local files are referenced in place (never copied). A sidecar
    `<stem>[.<lang>].vtt|srt` next to the video is used like a platform
    caption, so Whisper only runs when no subtitle exists."""
    path = path.resolve()
    video = VideoInfo(
        video_id=video_id, title=path.stem, uploader="", source_url=str(path),
        video_path=str(path), duration_seconds=_ffmpeg_duration_seconds(path),
    )
    sidecars = sorted(
        candidate for pattern in (f"{path.stem}*.vtt", f"{path.stem}*.srt")
        for candidate in path.parent.glob(pattern)
    )
    if not sidecars:
        return video, None, None
    caption = sidecars[0]
    parts = caption.name[len(path.stem):].strip(".").split(".")
    language = parts[0] if len(parts) >= 2 else "unknown"
    return video, caption, _write_caption_diagnostic(work_dir, caption, "local_subtitle", language)


def _ytdlp_base_options() -> dict[str, Any]:
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    options: dict[str, Any] = {
        "quiet": True, "no_warnings": True, "noprogress": True,
        "socket_timeout": 30, "retries": 3, "fragment_retries": 3,
    }
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg:
        options["ffmpeg_location"] = ffmpeg
    cookies_file = os.getenv("NOVELFINDER_YTDLP_COOKIES_FILE", "").strip()
    cookies_browser = os.getenv("NOVELFINDER_YTDLP_COOKIES_BROWSER", "").strip()
    if cookies_file and Path(cookies_file).is_file():
        options["cookiefile"] = cookies_file
    elif cookies_browser:
        options["cookiesfrombrowser"] = (cookies_browser,)
    return options


def _download_error(source: str, exc: BaseException) -> SourceDownloadError:
    from novelfinder.services.network_download_resilience_v2 import classify_network_error

    message = str(exc).strip() or type(exc).__name__
    lowered = message.casefold()
    error_class = classify_network_error(message)["class"]
    if error_class == "unsupported_source":
        return SourceDownloadError(
            "Fonte sem extrator compativel [classe=unsupported_source]. "
            "Use o link direto HTTPS autorizado ou o arquivo local. "
            "Uma pagina com player nao equivale a um arquivo baixavel."
        )
    marker = "remote_removed_by_uploader" if "removed by the uploader" in lowered else error_class
    if error_class == "access_or_auth" and "youtu" in source.casefold():
        return SourceDownloadError(
            f"YouTube recusou todas as estratégias automáticas de download [classe={marker}]: {message}. "
            "Se o vídeo exigir login ou verificação anti-robô, defina NOVELFINDER_YTDLP_COOKIES_BROWSER "
            "(ex.: chrome, firefox, edge) ou NOVELFINDER_YTDLP_COOKIES_FILE (arquivo cookies.txt) e tente novamente."
        )
    return SourceDownloadError(f"Não foi possível baixar a fonte [classe={marker}]: {message}")


def _require_single_video_info(info: Any) -> dict[str, Any]:
    if not isinstance(info, dict) or not info:
        raise SourceDownloadError("Metadados individuais de video indisponiveis.")
    if str(info.get("_type") or "").casefold() in {"playlist","multi_video"} or info.get("entries") is not None:
        raise SourceDownloadError("A fonte contem varios videos; selecione um episodio individual.")
    return info


def _probe_source(source: str) -> dict[str, Any]:
    import yt_dlp

    from novelfinder.services.network_download_resilience_v2 import backoff_seconds, metadata_probe_retry_allowed

    last: Optional[BaseException] = None
    for attempt in range(2):
        try:
            with yt_dlp.YoutubeDL({**_ytdlp_base_options(), "skip_download": True, "noplaylist": True}) as ydl:
                info = ydl.extract_info(source, download=False)
            return _require_single_video_info(info)
        except SourceDownloadError:
            raise
        except Exception as exc:
            last = exc
            # No sleep after the final attempt, and no short retry for
            # access restrictions, certificate failures, or rate limiting.
            if attempt + 1 >= 2 or not metadata_probe_retry_allowed(str(exc)):
                break
            time.sleep(backoff_seconds(attempt, base=3.0, cap=20.0))
    raise _download_error(source, last or RuntimeError("falha desconhecida"))


def _platform_video_id(source: str, info: dict[str, Any]) -> str:
    youtube_id = canonical_video_id(source)
    if youtube_id:
        return youtube_id
    extractor = str(info.get("extractor_key") or info.get("extractor") or "web").casefold()
    return _safe_id(f"{extractor}_{info.get('id') or hashlib.sha1(source.encode('utf-8'), usedforsecurity=False).hexdigest()[:12]}")


def _caption_rows_are_asr(rows: Any) -> bool:
    """yt-dlp may expose ASR tracks in both subtitles and automatic_captions."""
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").casefold()
        name = str(row.get("name") or "").casefold()
        if "caps=asr" in url or "caps%3dasr" in url or "automatic" in name:
            return True
    return False

def _choose_caption(info: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Prefer genuine manual subtitles; ASR tracks are never mislabeled manual.

    Any automatic caption selected here is later verified against the spoken
    audio language before it can become the authoritative transcript.
    """
    subtitles = info.get("subtitles") or {}
    manual = [
        lang for lang, rows in subtitles.items()
        if lang not in {"live_chat", "danmaku"} and not _caption_rows_are_asr(rows)
    ]
    for language in _CAPTION_PREFERENCE:
        if language in manual:
            return language, "manual"
    if manual:
        return manual[0], "manual"

    automatic = info.get("automatic_captions") or {}
    original = [lang for lang in automatic if lang.endswith("-orig")]
    if original:
        return original[0], "automatic"
    spoken = str(info.get("language") or "")
    if spoken and spoken in automatic:
        return spoken, "automatic"
    # yt-dlp/YouTube sometimes omit info.language. Choose a base ASR track as
    # a candidate only; the audio-language gate will accept or reject it.
    for language in _CAPTION_PREFERENCE:
        if language in automatic and not language.endswith("-orig"):
            return language, "automatic"
    base = [lang for lang in automatic if lang not in {"live_chat", "danmaku"} and "-" not in lang]
    if base:
        return base[0], "automatic"
    return None, None


def _download_source(
    source: str, info: dict[str, Any], work_dir: Path, video_id: str, progress: Optional[ProgressCallback],
) -> tuple[VideoInfo, Optional[Path], Optional[Path]]:
    import yt_dlp

    info = _require_single_video_info(info)
    work_dir.mkdir(parents=True, exist_ok=True)
    language, kind = _choose_caption(info)

    def hook(status: dict[str, Any]) -> None:
        # The hook may omit total_bytes for fragmented videos. Never infer
        # overall completion from a single fragment or a partial file size.
        if status.get("status") != "downloading":
            return
        total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
        downloaded = float(status.get("downloaded_bytes") or 0)
        if total and float(total) > 0:
            fraction = max(0.0, min(0.999, downloaded / float(total)))
            _emit(progress, "Baixando o vídeo...", fraction)
        else:
            # Keep the source stage visible even when the server has no total.
            _emit(progress, f"Baixando o vídeo... {downloaded / 1048576:.1f} MiB recebidos (total desconhecido)", 0.0)

    download_options = {
        **_ytdlp_base_options(),
        "noplaylist": True,
        "outtmpl": str(work_dir / "source.%(ext)s"),
        "format": _VIDEO_FORMAT,
        "merge_output_format": "mp4",
        "progress_hooks": [hook],
        "writesubtitles": kind == "manual",
        "writeautomaticsub": kind == "automatic",
        "subtitleslangs": [language] if language else [],
        "subtitlesformat": "vtt/srt/best",
    }
    try:
        with yt_dlp.YoutubeDL(download_options) as ydl:
            downloaded = ydl.extract_info(source, download=True)
    except Exception as exc:
        raise _download_error(source, exc) from exc

    requested = downloaded.get("requested_downloads") or []
    video_file = Path(str(requested[0].get("filepath") or "")) if requested else Path()
    if not video_file.is_file():
        candidates = [path for path in work_dir.glob("source.*") if path.suffix.casefold() in {".mp4", ".mkv", ".webm", ".mov"}]
        video_file = candidates[0] if candidates else Path()
    if not video_file.is_file():
        raise SourceDownloadError(f"O download terminou sem arquivo de vídeo [classe=unknown]: {source}")

    video = VideoInfo(
        video_id=video_id,
        title=str(downloaded.get("title") or info.get("title") or ""),
        uploader=str(downloaded.get("uploader") or downloaded.get("channel") or ""),
        source_url=source,
        video_path=str(video_file),
        duration_seconds=int(downloaded.get("duration") or 0) or None,
    )
    subtitle = ((downloaded.get("requested_subtitles") or {}).get(language) or {}) if language else {}
    caption = Path(str(subtitle.get("filepath") or "")) if subtitle.get("filepath") else None
    if caption is None or not caption.is_file():
        return video, None, None
    platform = str(downloaded.get("extractor_key") or "platform").casefold()
    return video, caption, _write_caption_diagnostic(work_dir, caption, f"{platform}_{kind}", str(language))


# ── stage 2: transcript ─────────────────────────────────────────────────────


def _transcription_quality_gate(transcript_path: Path, transcript: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Recheck the saved ASR/caption evidence before analysis or cache reuse."""
    quality_path = transcript_path.with_name("transcription_quality.json")
    sidecar_path = transcript_path.with_suffix(".segments.json")
    reasons: list[str] = []
    try:
        quality = json.loads(quality_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        quality = {}
        reasons.append("quality_report_missing_or_invalid")
    if not isinstance(quality, dict):
        quality = {}
        reasons.append("quality_report_invalid_type")
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        sidecar = {}
        reasons.append("segment_sidecar_missing_or_invalid")
    if not isinstance(sidecar, dict):
        sidecar = {}
        reasons.append("segment_sidecar_invalid_type")

    state = str(quality.get("state") or "").casefold()
    source = str(quality.get("source") or "").casefold()
    count = quality.get("segment_count")
    if quality.get("successful") is not True:
        reasons.append("quality_success_not_proven")
    if state not in {"complete", "review_recommended"}:
        reasons.append("quality_state_not_accepted")
    if not source:
        reasons.append("quality_source_missing")
    if type(count) is not int or count <= 0:
        reasons.append("quality_segment_count_invalid")
    rows = sidecar.get("segments")
    if not isinstance(rows, list) or not rows:
        reasons.append("segment_sidecar_empty_or_invalid")
    elif type(count) is int and len(rows) != count:
        reasons.append("quality_segment_count_mismatch")
    if isinstance(rows, list) and rows:
        if any(not isinstance(row, dict) or not str(row.get("text") or "").strip() for row in rows):
            reasons.append("segment_sidecar_has_empty_rows")
        sidecar_source = str(sidecar.get("source") or "").casefold()
        if sidecar_source and source and sidecar_source != source:
            reasons.append("transcription_source_mismatch")
        timed_texts = [
            line.split("]", 1)[1].strip()
            for line in str(transcript or "").splitlines()
            if re.match(r"^\[\d{2}:\d{2}:\d{2}(?:\.\d+)?\]", line)
        ]
        if timed_texts != [str(row.get("text") or "").strip() for row in rows if isinstance(row, dict)]:
            reasons.append("transcript_segment_content_mismatch")
    try:
        if transcript_path.read_text(encoding="utf-8-sig") != str(transcript or ""):
            reasons.append("transcript_output_mismatch")
    except (OSError, UnicodeError):
        reasons.append("transcript_output_missing_or_unreadable")

    for label, payload in (("quality", quality), ("sidecar", sidecar)):
        gap = payload.get("gap_recovery")
        if isinstance(gap, dict) and str(gap.get("status") or "").casefold() == "failed_open":
            reasons.append(f"{label}_gap_recovery_failed_open")
    if source == "whisper":
        gap = quality.get("gap_recovery")
        if not isinstance(gap, dict) or str(gap.get("status") or "").casefold() not in {
            "complete", "not_needed", "disabled",
        }:
            reasons.append("whisper_gap_audit_not_proven")
    decision = {
        "decision": "REJEITADO" if reasons else "ACEITO",
        "reason_codes": list(dict.fromkeys(reasons)),
        "quality_path": str(quality_path),
        "sidecar_path": str(sidecar_path),
        "state": state,
        "source": source,
        "segment_count": count if type(count) is int else 0,
    }
    return quality, decision


def _transcribe(
    video: VideoInfo, work_dir: Path, options: PipelineOptions,
    caption: Optional[Path], diagnostic: Optional[Path], progress: Optional[ProgressCallback],
) -> tuple[str, Path, dict[str, Any]]:
    from novelfinder.services.transcription import transcribe_video

    transcript_path = work_dir / "transcript.txt"
    media = Path(video.video_path)
    effective_caption = caption
    effective_diagnostic = diagnostic
    caption_incompatible = False
    if caption and caption.is_file() and diagnostic and diagnostic.is_file():
        try:
            from novelfinder.services.transcription import _caption_audio_language_gate
            language_gate = _caption_audio_language_gate(media, diagnostic)
            caption_incompatible = not bool(language_gate.get("compatible", True))
            if caption_incompatible:
                from novelfinder.services.safe_io import atomic_write_json
                atomic_write_json(work_dir / "caption_audio_language_gate.json", language_gate)
                effective_caption = None
                effective_diagnostic = None
        except Exception:
            caption_incompatible = False
    needs_asr = caption_incompatible or (not (effective_caption and effective_caption.is_file()) and (options.force_reanalysis or not transcript_path.is_file()))
    # The master track is written next to the video, so only for downloads that
    # live in the work folder — never into the folder of a user's local file.
    if options.use_master_audio and needs_asr and media.parent == work_dir:
        from novelfinder.services.media_cache import prepare_master_audio

        try:
            media = prepare_master_audio(media, progress=progress, force=options.force_reanalysis)
        except Exception:
            media = Path(video.video_path)
    try:
        transcript = transcribe_video(
            media, transcript_path, options.whisper_model, progress,
            mode=options.whisper_mode, caption_path=effective_caption, caption_diagnostic_path=effective_diagnostic,
            force=bool(options.force_reanalysis or caption_incompatible),
            engine=str(getattr(options, "asr_engine", "faster_whisper") or "faster_whisper"),
            diarize=bool(getattr(options, "whisperx_diarize", False)),
        )
    except Exception as exc:
        raise RuntimeError(f"A transcrição falhou: {exc}") from exc
    quality, quality_decision = _transcription_quality_gate(transcript_path, str(transcript or ""))
    if quality_decision["decision"] != "ACEITO":
        raise RuntimeError(
            "TRANSCRIPTION_QUALITY_REJEITADO:"
            + ",".join(quality_decision["reason_codes"])
            + f";quality_path={quality_decision['quality_path']}"
        )
    transcription = {
        "quality_decision": quality_decision,
        "source": str(quality.get("source") or "whisper"),
        "language": str(quality.get("language") or ""),
        "segment_count": int(quality.get("segment_count") or 0),
        "average_confidence": quality.get("average_confidence"),
        "state": quality.get("state"),
    }
    return str(transcript or ""), transcript_path, transcription


# ── stage 3: OCR ────────────────────────────────────────────────────────────


def _adaptive_engine(options: PipelineOptions, work_dir: Path) -> Any:
    from novelfinder.config import SETTINGS
    from novelfinder.services.adaptive_intelligence import AdaptiveDecisionEngine

    memory = None
    if SETTINGS.evolutionary_memory_enabled:
        try:
            from novelfinder.services.evolutionary_memory import EvolutionaryMemory

            memory = EvolutionaryMemory(SETTINGS.evolutionary_memory_path)
        except Exception:
            memory = None
    return AdaptiveDecisionEngine(
        output_dir=work_dir, memory=memory, policies=dict(options.adaptive_service_policies or {}),
        allow_external_services=bool(options.adaptive_allow_external), profile=options.adaptive_profile,
    )


def _has_text(record: dict[str, Any]) -> bool:
    return len(re.sub(r"\s+", "", str(record.get("text") or ""))) >= 2


def _ocr_sample_decision(
    video: VideoInfo, work_dir: Path, options: PipelineOptions, progress: Optional[ProgressCallback],
) -> tuple[Any, Any, dict[str, Any]]:
    """Piloto Automático: OCR a few frames spread over the video first. Text in
    the sample means OCR can add evidence; the engine then applies the user's
    per-service policy (Leve skips, Máximo forces), past outcomes and profile."""
    from novelfinder.services.frames import extract_frames
    from novelfinder.services.ocr import run_ocr

    _emit(progress, "Piloto Automático: testando uma amostra de frames para decidir o OCR...", 0.0)
    sample = extract_frames(
        Path(video.video_path), work_dir / "frames_sample", interval_seconds=int(options.frame_interval_seconds),
        max_frames=_OCR_SAMPLE_FRAMES, progress=None, sampling_mode="coverage",
    )
    records = run_ocr(sample, list(options.ocr_languages), None, subtitle_first=bool(options.ocr_subtitle_first), ocr_engine=getattr(options, "ocr_engine", "easyocr"))
    signals = {"sample_frames": len(sample), "sample_text_frames": sum(1 for record in records if _has_text(record))}
    engine = _adaptive_engine(options, work_dir)
    decision = engine.decide("ocr", signals, available=signals["sample_text_frames"] > 0)
    return engine, decision, {"mode": "adaptive", "policy": decision.policy, **signals, "used": bool(decision.use)}


def _run_ocr_stage(
    video: VideoInfo, work_dir: Path, options: PipelineOptions, progress: Optional[ProgressCallback], warnings: list[str],
) -> tuple[list[dict[str, Any]], Optional[Path], dict[str, Any]]:
    if not options.enable_ocr:
        return [], None, {"mode": "off", "used": False}
    engine = decision = None
    status: dict[str, Any] = {"mode": "manual", "used": True}
    try:
        from novelfinder.services.frames import extract_frames
        from novelfinder.services.ocr import run_ocr

        if options.adaptive_mode:
            engine, decision, status = _ocr_sample_decision(video, work_dir, options, _stage(progress, 0.0, 0.2))
            if not decision.use:
                reason = "sem texto na imagem" if not status["sample_text_frames"] else f"política {decision.policy}"
                _emit(progress, f"Piloto Automático: OCR completo dispensado ({reason}).", 1.0)
                return [], None, status
        frames = extract_frames(
            Path(video.video_path), work_dir / "frames", interval_seconds=int(options.frame_interval_seconds),
            max_frames=int(options.max_frames), progress=_stage(progress, 0.2, 0.45),
            sampling_mode=options.frame_sampling_mode,
        )
        records = run_ocr(
            frames, list(options.ocr_languages), _stage(progress, 0.45, 1.0),
            use_paddle=bool(options.use_paddle_ocr), paddle_device=options.paddle_device,
            subtitle_first=bool(options.ocr_subtitle_first),
            ocr_engine=getattr(options, "ocr_engine", "easyocr"),
        )
    except Exception as exc:
        warnings.append(f"OCR indisponível nesta execução: {exc}")
        return [], None, {**status, "used": False, "error": str(exc)[:300]}
    text_records = sum(1 for record in records if _has_text(record))
    if engine is not None and decision is not None:
        engine.record_outcome(
            decision, successful=text_records > 0, confidence_after=min(1.0, text_records / 10.0),
            details={"records": len(records), "text_records": text_records},
        )
    ocr_path = work_dir / "ocr.json"
    _write_json(ocr_path, records)
    return list(records), ocr_path, {**status, "records": len(records), "text_records": text_records}


# ── AI client ───────────────────────────────────────────────────────────────


def _provider_allowed(name: str) -> bool:
    try:
        from novelfinder.services.sovereign_ai import load_sovereign_policy

        return bool(load_sovereign_policy().external_provider_allowed(name))
    except Exception as exc:
        # Fail closed: an unreadable provider policy must never release
        # paid external providers (OpenRouter/Gemini) silently.
        logging.getLogger(__name__).warning(
            "provider policy unreadable; blocking %s: %s: %s",
            name, type(exc).__name__, exc,
        )
        return False


def _build_client(
    *, api_key: str, model: str, gemini_api_key: str, gemini_model: str, use_gemini_fallback: bool,
    ollama_enabled: bool, ollama_base_url: str, ollama_model: str, prefer_local: bool, allow_external: bool,
) -> Any:
    from novelfinder.config import SETTINGS

    openrouter_key = str(api_key or "").strip() if allow_external and _provider_allowed("openrouter") else ""
    gemini_key = str(gemini_api_key or "").strip() if allow_external and _provider_allowed("gemini") else ""
    try:
        from novelfinder.services.omniroute_bridge import omniroute_status
        omniroute_ready = bool(omniroute_status(timeout=1.5).get("ready"))
    except Exception:
        omniroute_ready = False
    if not (openrouter_key or gemini_key or ollama_enabled or omniroute_ready):
        return None
    from novelfinder.services.research_ai import ResearchAIClient

    return ResearchAIClient(
        openrouter_api_key=openrouter_key, openrouter_model=str(model or "").strip() or "openrouter/free",
        timeout=SETTINGS.openrouter_timeout, gemini_api_key=gemini_key, gemini_model=gemini_model or "auto",
        use_gemini_fallback=bool(use_gemini_fallback and gemini_key), ollama_enabled=True,
        ollama_base_url=ollama_base_url, ollama_model=ollama_model, prefer_local=bool(prefer_local),
    )


# ── stage 4: per-chunk evidence ─────────────────────────────────────────────


def _transcript_chunks(transcript: str) -> list[str]:
    lines = [line for line in transcript.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > _CHUNK_CHARS:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def _sample_evenly(items: list[str], maximum: int) -> list[tuple[int, str]]:
    """Keep beginning, middle and end represented when a long video has more
    chunks than the AI budget allows."""
    if len(items) <= maximum:
        return list(enumerate(items))
    step = (len(items) - 1) / (maximum - 1)
    indices = sorted({round(position * step) for position in range(maximum)})
    return [(index, items[index]) for index in indices]


def _chunk_is_empty(analysis: dict[str, Any]) -> bool:
    keys = ("observed_facts", "characters", "locations", "organizations", "techniques_powers_items", "unique_phrases", "search_queries")
    return not any(analysis.get(key) for key in keys)


def _analyze_chunks(
    transcript: str, client: Any, progress: Optional[ProgressCallback], warnings: list[str],
) -> list[dict[str, Any]]:
    from novelfinder.chunk_parser import parse_tagged_chunk
    from novelfinder.prompts import INVESTIGATOR_SYSTEM, build_chunk_tagged_prompt
    from novelfinder.services.search import extract_local_chunk_evidence

    chunks = _sample_evenly(_transcript_chunks(transcript), _MAX_AI_CHUNKS)
    analyses: list[dict[str, Any]] = []
    degraded = 0
    first_error = ""
    for position, (index, chunk) in enumerate(chunks, start=1):
        _emit(progress, f"Analisando o trecho {position}/{len(chunks)} da transcrição...", position / max(1, len(chunks)))
        analysis: Optional[dict[str, Any]] = None
        if client is not None:
            try:
                text, _ = client.chat_text(
                    system=INVESTIGATOR_SYSTEM, user=build_chunk_tagged_prompt(chunk, position, len(chunks)),
                    max_tokens=1400, temperature=0.1,
                )
                analysis = parse_tagged_chunk(str(text or ""))
                if _chunk_is_empty(analysis):
                    analysis = None
                    first_error = first_error or "resposta sem os marcadores esperados"
            except Exception as exc:
                first_error = first_error or str(exc)
            if analysis is None:
                degraded += 1
        if analysis is None:
            analysis = dict(extract_local_chunk_evidence(chunk))
            analysis["_chunk_mode"] = "local_fallback"
        analysis["_chunk_index"] = index
        analyses.append(analysis)
    if degraded:
        warnings.append(
            f"A IA não analisou {degraded} de {len(chunks)} trecho(s) da transcrição ({first_error[:200]}); "
            "pistas locais foram usadas nesses trechos."
        )
    return analyses


# ── stage 5: research ───────────────────────────────────────────────────────


def _search(
    queries: list[str], options: PipelineOptions, cache_dir: Path, progress: Optional[ProgressCallback],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """services.search.web_search, minus the step that drops diagnostics when
    nothing comes back — provider errors are what tell a network failure
    apart from a genuine absence of results."""
    from novelfinder.config import SETTINGS
    from novelfinder.services import search as search_module
    from novelfinder.services.search_providers import multi_provider_search

    queries = _unique(queries, limit=max(1, len(queries)))
    if not queries:
        return [], {"executed_queries": 0, "providers": {}, "errors": {}}
    try:
        from novelfinder.services.api_credentials import load_api_credentials

        exa_api_key = str(load_api_credentials().get("EXA_API_KEY") or "")
    except Exception:
        exa_api_key = ""
    turbo = bool(options.research_turbo)
    ranked = search_module.diversify_queries(queries)
    results, diagnostics = multi_provider_search(
        queries=ranked, results_per_query=_RESULTS_PER_QUERY, searxng_url=options.searxng_url,
        brave_api_key=options.brave_api_key, tavily_api_key=options.tavily_api_key, jina_api_key=options.jina_api_key,
        exa_api_key=exa_api_key, use_ddgs=bool(options.use_ddgs), use_tavily=bool(options.use_tavily),
        use_jina_search=bool(options.use_jina_search), use_exa=bool(exa_api_key),
        use_duckduckgo_tor=bool(options.use_duckduckgo_tor), tor_proxy_url=options.tor_socks_url,
        use_ahmia=bool(options.use_ahmia), use_onion_index=bool(options.use_onion_index),
        onion_index_path=(SETTINGS.data_dir / "onion_index.sqlite") if options.use_onion_index else None,
        timeout=_SEARCH_TIMEOUT, progress=progress,
        workers=int(options.search_workers) if turbo else 1, adaptive=bool(options.search_adaptive) if turbo else False,
        wave_size=int(options.search_wave_size) if turbo else max(1, len(ranked)),
        cache_dir=(SETTINGS.data_dir / "web_cache") if options.use_global_web_cache else cache_dir,
        cache_ttl_hours=_CACHE_TTL_HOURS,
    )
    rebalance = getattr(search_module, "_rebalance_provider_results", None)
    if callable(rebalance):
        results = rebalance(results)
    return list(results), dict(diagnostics)


def _fetch_pages(
    results: list[dict[str, Any]], options: PipelineOptions, work_dir: Path, progress: Optional[ProgressCallback],
) -> list[dict[str, Any]]:
    from novelfinder.config import SETTINGS
    from novelfinder.services.web_pages import fetch_research_pages

    if not results:
        return []
    return list(fetch_research_pages(
        search_results=results, cache_dir=work_dir / "pages", maximum=int(options.research_max_pages),
        timeout=_PAGE_TIMEOUT, max_bytes=_PAGE_MAX_BYTES, progress=progress, force=bool(options.force_reanalysis),
        use_playwright=bool(options.use_playwright), use_commoncrawl=bool(options.use_commoncrawl),
        use_jina_reader=bool(options.use_jina_reader), jina_api_key=options.jina_api_key,
        use_tor_pages=bool(options.use_tor_pages), tor_proxy_url=options.tor_socks_url,
        onion_index_path=(SETTINGS.data_dir / "onion_index.sqlite") if options.use_onion_index else None,
        onion_crawl_depth=int(options.onion_crawl_depth), onion_crawl_max_pages=int(options.onion_crawl_max_pages),
        workers=int(options.fetch_workers),
        global_cache_dir=(SETTINGS.data_dir / "web_cache") if options.use_global_web_cache else None,
        cache_ttl_hours=_CACHE_TTL_HOURS,
    ))


def _plan_queries(
    transcript: str, ocr_records: list[dict[str, Any]], chunk_analyses: list[dict[str, Any]],
    video: VideoInfo, options: PipelineOptions, work_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    from novelfinder.services.research_brain import build_explainable_research_plan, build_video_evidence_dossier
    from novelfinder.services.search import build_local_fallback_queries, build_queries

    dossier = build_video_evidence_dossier(
        transcript=transcript, ocr_records=ocr_records, chunk_analyses=chunk_analyses,
        video={"video_id": video.video_id, "duration_seconds": video.duration_seconds},
    )
    base_queries = _unique(
        [*build_queries(chunk_analyses), *build_local_fallback_queries(
            transcript=transcript, ocr_records=ocr_records, chunk_analyses=chunk_analyses,
        )],
        limit=80,
    )
    plan = build_explainable_research_plan(
        dossier=dossier, base_queries=base_queries, memory_queries=None, maximum=int(options.research_max_queries),
    )
    _write_json(work_dir / "video_evidence_dossier.json", dossier)
    _write_json(work_dir / "research_query_plan.json", plan)
    queries = [str(item.get("query") or "") if isinstance(item, dict) else str(item) for item in plan.get("queries") or []]
    return dossier, plan, [query for query in queries if query]


def _research(
    *, queries: list[str], dossier: dict[str, Any], chunk_analyses: list[dict[str, Any]], client: Any,
    options: PipelineOptions, work_dir: Path, progress: Optional[ProgressCallback], warnings: list[str],
) -> dict[str, Any]:
    from novelfinder.candidate_verifier import (
        apply_chapter_evidence_boost, build_candidate_refinement_queries, build_chapter_queries,
        extract_and_score_candidates, extract_chapter_matches, merge_candidate_research,
    )

    search_cache = work_dir / "search_cache"
    _emit(progress, "Pesquisando fontes externas...", 0.0)
    results, diagnostics = _search(queries, options, search_cache, _stage(progress, 0.0, 0.35))
    _emit(progress, f"Abrindo páginas encontradas ({len(results)} resultados)...", 0.35)
    pages = _fetch_pages(results, options, work_dir, _stage(progress, 0.35, 0.65))
    research = extract_and_score_candidates(pages=pages, chunk_analyses=chunk_analyses, preliminary_result=None)
    executed = list(queries)
    autonomous_report: dict[str, Any] = {}

    # In Piloto Automático the "research" service policy governs only these
    # optional extra rounds (Leve skips them); the base search always runs.
    run_autonomous = bool(options.autonomous_research_enabled)
    engine = research_decision = None
    if options.adaptive_mode:
        engine = _adaptive_engine(options, work_dir)
        first_top = research.get("top_candidate") or {}
        research_decision = engine.decide(
            "research",
            {"candidates": len(research.get("candidates") or []), "top_score": int(first_top.get("score") or 0)},
            available=run_autonomous,
        )
        run_autonomous = bool(research_decision.use)
    score_before = int((research.get("top_candidate") or {}).get("score") or 0)

    if run_autonomous:
        from novelfinder.services.autonomous_research import AutonomousResearchAgent

        agent = AutonomousResearchAgent(
            client=client if options.autonomous_research_use_ai else None, mode=options.autonomous_research_mode,
            max_rounds=int(options.autonomous_research_max_rounds),
            queries_per_round=int(options.autonomous_research_queries_per_round),
            use_ai_planner=bool(options.autonomous_research_use_ai),
        )
        budget = int(options.autonomous_research_max_rounds) * int(options.autonomous_research_queries_per_round)
        for round_number in range(1, int(options.autonomous_research_max_rounds) + 1):
            decision = agent.plan_round(
                dossier=dossier, research=research, executed_queries=executed,
                round_number=round_number, remaining_budget=budget,
            )
            seen = {query.casefold() for query in executed}
            new_queries = [query for query in decision.get("queries") or [] if str(query).casefold() not in seen]
            if not decision.get("continue_research") or not new_queries:
                break
            _emit(progress, f"Pesquisa autônoma: rodada {round_number}...", 0.65)
            new_results, _ = _search(new_queries, options, search_cache, None)
            new_pages = _fetch_pages(new_results, options, work_dir, None)
            pages = [*pages, *new_pages]
            results = [*results, *new_results]
            research_after = merge_candidate_research(
                [research, extract_and_score_candidates(pages=pages, chunk_analyses=chunk_analyses, preliminary_result=None)]
            )
            agent.observe_round(
                decision=decision, research_before=research, research_after=research_after,
                new_result_count=len(new_results), page_count=len(new_pages),
            )
            research = research_after
            executed = [*executed, *new_queries]
            budget -= len(new_queries)
            if budget <= 0:
                break
        autonomous_report = agent.report(research=research, executed_queries=executed)
        _write_json(work_dir / "autonomous_research_report.json", autonomous_report)
        if engine is not None and research_decision is not None:
            score_after = int((research.get("top_candidate") or {}).get("score") or 0)
            engine.record_outcome(
                research_decision, successful=score_after > score_before, confidence_after=min(1.0, score_after / 100.0),
                details={"score_before": score_before, "score_after": score_after, "queries": len(executed)},
            )

    chapter_matches: list[dict[str, Any]] = []
    top = research.get("top_candidate") or ((research.get("candidates") or [None])[0])
    if top and (top.get("eligible_for_refinement") or top.get("verified")) and not top.get("invalid_reasons"):
        profile = {key: [] for key in ("characters", "locations", "organizations", "phrases", "items", "chronology")}
        profile.update(research.get("profile") or {})
        _emit(progress, f"Confirmando o candidato {top.get('title')}...", 0.7)
        refinement_queries = [
            *build_chapter_queries(candidate=top, profile=profile, maximum=8),
            *build_candidate_refinement_queries(candidate=top, profile=profile, maximum=10),
        ]
        extra_results, _ = _search(refinement_queries, options, search_cache, None)
        extra_pages = _fetch_pages(extra_results, options, work_dir, None)
        if extra_pages:
            chapter_matches = extract_chapter_matches(candidate=top, pages=extra_pages, profile=profile)
            pages = [*pages, *extra_pages]
            results = [*results, *extra_results]
            research = merge_candidate_research(
                [research, extract_and_score_candidates(pages=pages, chunk_analyses=chunk_analyses, preliminary_result=None)]
            )
            if chapter_matches:
                research = apply_chapter_evidence_boost(research=research, chapter_matches=chapter_matches)
        executed = [*executed, *refinement_queries]

    provider_errors = {key: value for key, value in (diagnostics.get("errors") or {}).items() if value}
    if not results:
        if provider_errors:
            warnings.append(
                "A pesquisa externa não obteve resposta dos provedores (rede ou provedores indisponíveis); "
                "isso não indica que a obra não exista."
            )
        else:
            warnings.append("A pesquisa externa não encontrou resultados para as pistas do vídeo.")
    return {
        "research": research, "search_results": results, "pages": pages, "chapter_matches": chapter_matches,
        "diagnostics": diagnostics, "provider_errors": provider_errors, "executed_queries": executed,
        "autonomous_report": autonomous_report,
    }


# ── stage 6: conclusion ─────────────────────────────────────────────────────


def _compact_chunks(chunk_analyses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact = []
    for analysis in chunk_analyses:
        characters = [
            character.get("name") if isinstance(character, dict) else character
            for character in analysis.get("characters") or []
        ]
        compact.append({
            "facts": list(analysis.get("observed_facts") or [])[:6],
            "characters": [name for name in characters if name][:8],
            "locations": list(analysis.get("locations") or [])[:6],
            "organizations": list(analysis.get("organizations") or [])[:6],
            "techniques_powers_items": list(analysis.get("techniques_powers_items") or [])[:6],
            "chronology": list(analysis.get("chronology") or [])[:5],
            "unique_phrases": list(analysis.get("unique_phrases") or [])[:6],
        })
    return compact


def _compact_ocr(ocr_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    compact = []
    for record in ocr_records[:30]:
        text = str(record.get("text") or record.get("chosen_text") or "").strip()
        if text:
            compact.append({"t": record.get("timestamp_seconds") or record.get("timestamp"), "text": text[:200]})
    return compact


def _compact_research(research: dict[str, Any], search_results: list[dict[str, Any]]) -> dict[str, Any]:
    from novelfinder.candidate_verifier import candidate_packet_for_model

    return {
        "verification": candidate_packet_for_model(research),
        "results": [
            {"title": str(item.get("title") or "")[:160], "url": item.get("url"), "snippet": str(item.get("snippet") or "")[:240]}
            for item in search_results[:24]
        ],
    }


def _observed_facts(chunk_analyses: list[dict[str, Any]]) -> list[str]:
    return _unique((fact for analysis in chunk_analyses for fact in analysis.get("observed_facts") or []), limit=15)


def _aggregate_entities(chunk_analyses: list[dict[str, Any]]) -> dict[str, list[str]]:
    def collect(key: str, limit: int) -> list[str]:
        values: list[Any] = []
        for analysis in chunk_analyses:
            for value in analysis.get(key) or []:
                values.append(value.get("name") if isinstance(value, dict) else value)
        return _unique(values, limit=limit)

    return {
        "characters": collect("characters", 30), "relationships": collect("relationships", 20),
        "locations": collect("locations", 20), "organizations": collect("organizations", 20),
        "techniques_powers_items": collect("techniques_powers_items", 20), "systems": collect("systems", 15),
        "chronology": collect("chronology", 20),
    }


def _deterministic_final_result(chunk_analyses: list[dict[str, Any]], gap: str) -> dict[str, Any]:
    """Nothing here names a work. apply_verification may still identify one,
    but only from the deterministic evidence thresholds in candidate_verifier."""
    return {
        "identified": False,
        "confidence": 0,
        "identification": {
            "original_name": "", "chinese_name": "", "english_name": "", "portuguese_name": "", "author": "",
            "official_platform": "", "publisher": "", "year": "", "status": "", "chapter_count": "",
            "genres": [], "tags": [], "adaptations": [],
        },
        "correspondence": {"approximate_chapter": "", "volume": "", "arc": "", "event": ""},
        "observed_evidence": _observed_facts(chunk_analyses),
        "source_supported_facts": [],
        "inferences": [],
        "conflicts_or_gaps": [gap],
        "top_candidates": [],
        "entities": _aggregate_entities(chunk_analyses),
        "where_to_read": {"official": [], "legal_alternatives": []},
        "technical_summary": "",
        "_final_mode": "deterministic",
    }


def _sanitize_conclusion_error(error: str) -> str:
    """Keep provider failure shape, never credential values."""
    import re as _re
    text = str(error or "")[:500]
    text = _re.sub(
        r"(?i)\b(token|api[_-]?key|authorization|secret|password)\s*=\s*[^\s&;]+",
        r"\1=[redacted]", text,
    )
    text = _re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted]", text)
    return text


def _conclude(
    *, client: Any, chunk_analyses: list[dict[str, Any]], ocr_records: list[dict[str, Any]],
    research: dict[str, Any], search_results: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    from novelfinder.final_parser import parse_tagged_final_report
    from novelfinder.prompts import INVESTIGATOR_SYSTEM, build_final_tagged_prompt

    if client is None:
        gap = "Nenhuma IA configurada: conclusão feita somente pelos filtros determinísticos."
        return _deterministic_final_result(chunk_analyses, gap), {"available": False, "status": "not_configured", "error": ""}
    prompt = build_final_tagged_prompt(
        json.dumps(_compact_chunks(chunk_analyses), ensure_ascii=False),
        json.dumps(_compact_ocr(ocr_records), ensure_ascii=False),
        json.dumps(_compact_research(research, search_results), ensure_ascii=False),
    )
    try:
        text, meta = client.chat_text(system=INVESTIGATOR_SYSTEM, user=prompt, max_tokens=2600, temperature=0.1)
    except Exception as exc:
        gap = f"A IA não respondeu à conclusão ({exc}); conclusão feita somente pelos filtros determinísticos."
        return _deterministic_final_result(chunk_analyses, gap), {"available": False, "status": "failed", "error": str(exc)[:500]}
    if not str(text or "").strip():
        meta = meta if isinstance(meta, dict) else {}
        provider = str(meta.get("provider") or "")
        model = str(meta.get("model") or "")
        error = _sanitize_conclusion_error(str(meta.get("error") or ""))
        detail = provider or "provedor desconhecido"
        if error:
            detail = f"{detail}: {error}"
        gap = (
            f"A IA devolveu uma conclusão vazia ({detail}); "
            "conclusão feita somente pelos filtros determinísticos."
        )
        return _deterministic_final_result(chunk_analyses, gap), {
            "available": False, "status": "empty", "error": error,
            "provider": provider, "model": model,
        }
    result = parse_tagged_final_report(str(text), fallback_evidence=_observed_facts(chunk_analyses))
    provider = meta.get("provider") if isinstance(meta, dict) else None
    return result, {"available": True, "status": "ok", "error": "", "provider": provider}


def _deterministic_summary(result: dict[str, Any], research: dict[str, Any], warnings: list[str]) -> str:
    top = (result.get("_verification") or {}).get("top_candidate") or research.get("top_candidate") or {}
    if result.get("identified"):
        head = (
            f"Identificação por evidência determinística: {top.get('title')} — {top.get('score')} pontos, "
            f"{top.get('rare_match_count')} evidências raras em {top.get('matched_categories')} categorias."
        )
    elif top.get("title"):
        head = (
            f"Melhor candidato ainda insuficiente: {top.get('title')} ({top.get('score')} pontos, "
            f"{top.get('rare_match_count', 0)} evidências raras). Não foi declarado como identificado."
        )
    else:
        head = "Nenhum candidato passou pelo filtro mínimo de evidências."
    return " ".join([head, *warnings])


# ── stage 7: finalization ───────────────────────────────────────────────────


def _reading_counts(summary: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "found": len(summary.get("all_found") or sources),
        "reachable": len(summary.get("reachable_available") or []),
        "reading_available": len(summary.get("reading_available") or []),
        "adaptation_available": len(summary.get("adaptation_available") or []),
        "unavailable": len(summary.get("unavailable") or []),
    }


def _apply_reading_sources(
    result: dict[str, Any], research: dict[str, Any], sources: list[dict[str, Any]],
) -> dict[str, Any]:
    from novelfinder.services.reading_sources import finalize_v090_integrity, summarize_reading_sources

    summary = summarize_reading_sources(sources)
    where = dict(result.get("where_to_read") or {})
    where.update(summary)
    where["counts"] = _reading_counts(summary, sources)
    result["where_to_read"] = where
    top = research.get("top_candidate") or {}
    if sources and top and (top.get("confirmed") or top.get("verified")):
        result = finalize_v090_integrity(result=result, candidate=top, sources=sources)
    return result


def _collect_reading_sources(
    result: dict[str, Any], research: dict[str, Any], pages: list[dict[str, Any]],
    search_results: list[dict[str, Any]], options: PipelineOptions, work_dir: Path,
) -> list[dict[str, Any]]:
    from novelfinder.services.reading_sources import build_reading_queries, collect_reading_sources
    from novelfinder.services.search_quality import reading_search_allowed

    identification = result.get("identification") or {}
    title = str(identification.get("original_name") or identification.get("chinese_name") or "").strip()
    if not title or not reading_search_allowed(research):
        return []
    reading_results, _ = _search(build_reading_queries(title, maximum=8), options, work_dir / "search_cache", None)
    return list(collect_reading_sources(
        title=title, pages=pages, search_results=[*search_results, *reading_results], maximum=30,
    ))


def _page_statistics(pages: list[dict[str, Any]]) -> dict[str, Any]:
    methods: dict[str, int] = {}
    for page in pages:
        method = "cache" if page.get("cache_hit") else str(page.get("fetch_method") or "unknown")
        methods[method] = methods.get(method, 0) + 1
    return {
        "requested": len(pages),
        "fetched": sum(1 for page in pages if page.get("fetch_ok")),
        "cache_hits": sum(1 for page in pages if page.get("cache_hit")),
        "methods": methods,
    }


def _evidence_status(
    result: dict[str, Any], research: dict[str, Any], search_result_count: int, provider_errors: dict[str, Any],
) -> str:
    """Kept distinct from ai_status so the report never conflates "the AI was
    unavailable" with "the evidence was insufficient" or "the network failed"."""
    if result.get("identified"):
        return "identified"
    if research.get("candidates"):
        return "candidates_insufficient"
    if not search_result_count:
        return "search_unreachable" if provider_errors else "no_search_results"
    return "no_candidates"


def _strip_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_private(item) for key, item in value.items() if not str(key).startswith("_")}
    if isinstance(value, list):
        return [_strip_private(item) for item in value]
    return value


def _verify(result: dict[str, Any], research: dict[str, Any], chapter_matches: list[dict[str, Any]]) -> dict[str, Any]:
    from novelfinder.candidate_verifier import apply_verification

    return apply_verification(result=result, research=research, chapter_matches=chapter_matches)


def _research_metadata(
    *, stage: dict[str, Any], research: dict[str, Any], work_dir: Path,
    transcription: dict[str, Any], warnings: list[str],
) -> dict[str, Any]:
    diagnostics = stage["diagnostics"]
    page_stats = _page_statistics(stage["pages"])
    turbo_report_path = work_dir / "research_turbo_report.json"
    _write_json(turbo_report_path, {
        "search": {
            "executed_queries": diagnostics.get("executed_queries", 0),
            "cache_hits": diagnostics.get("cache_hits", 0),
            "stopped_early": diagnostics.get("stopped_early", False),
            "providers": diagnostics.get("providers") or {},
            "errors": stage["provider_errors"],
            "elapsed_seconds": diagnostics.get("elapsed_seconds"),
        },
        "pages": page_stats,
    })
    autonomous_path = work_dir / "autonomous_research_report.json"
    return {
        "transcription": transcription,
        "pages_analyzed": int(research.get("pages_analyzed") or page_stats["fetched"]),
        "search_results": len(stage["search_results"]),
        "search_providers": diagnostics.get("providers") or {},
        "search_errors": stage["provider_errors"],
        "fetch_methods": research.get("fetch_methods") or page_stats["methods"],
        "rejected_candidate_count": len(research.get("rejected_candidates") or []),
        "chapter_matches": len(stage["chapter_matches"]),
        "executed_queries": len(stage["executed_queries"]),
        "video_evidence_dossier": str(work_dir / "video_evidence_dossier.json"),
        "research_query_plan": str(work_dir / "research_query_plan.json"),
        "research_turbo_report": str(turbo_report_path),
        "autonomous_research_report": str(autonomous_path) if autonomous_path.is_file() else "",
        "warnings": list(warnings),
    }


def _finish(
    *, result: dict[str, Any], conclusion: dict[str, Any], research: dict[str, Any],
    chapter_matches: list[dict[str, Any]], sources: list[dict[str, Any]], warnings: list[str],
    metadata: dict[str, Any], model: str,
) -> dict[str, Any]:
    from novelfinder.services.chapter_alignment import estimate_chapter_coverage

    result = _apply_reading_sources(result, research, sources)
    estimate_chapter_coverage(result=result, chapter_matches=chapter_matches, sources=sources)
    if warnings:
        result["conflicts_or_gaps"] = _unique([*(result.get("conflicts_or_gaps") or []), *warnings], limit=20)
    if not conclusion["available"]:
        result["technical_summary"] = _deterministic_summary(result, research, warnings)
    metadata = dict(metadata)
    metadata.update({
        "pipeline_version": PIPELINE_VERSION,
        "generated_at_unix": time.time(),
        "model": model,
        "model_conclusion_available": bool(conclusion["available"]),
        "conclusion_mode": "ai" if conclusion["available"] else "deterministic",
        "ai_status": conclusion["status"],
        "ai_error": conclusion.get("error") or "",
        "evidence_status": _evidence_status(
            result, research, int(metadata.get("search_results") or 0), metadata.get("search_errors") or {},
        ),
    })
    result["_metadata"] = metadata
    return result


def _write_report(result: dict[str, Any], video: VideoInfo, report_path: Path) -> None:
    from novelfinder.report import generate_html_report

    try:
        generate_html_report(result=result, video_title=video.title, source_url=video.source_url, output_path=report_path)
    except Exception as exc:
        import html

        report_path.write_text(
            "<!doctype html><meta charset='utf-8'><title>NovelFinder</title>"
            f"<p>O relatório completo não pôde ser gerado ({html.escape(str(exc))}).</p>"
            f"<pre>{html.escape(str(result.get('technical_summary') or ''))}</pre>",
            encoding="utf-8",
        )


def _write_outputs(
    *, result: dict[str, Any], video: VideoInfo, work_dir: Path, transcript_path: Path,
    ocr_path: Optional[Path], search_path: Path,
) -> PipelineArtifacts:
    result_path = work_dir / "result.json"
    report_path = work_dir / "report.html"
    _write_json(result_path, result)
    _write_report(result, video, report_path)
    return PipelineArtifacts(
        video=video, transcript_path=str(transcript_path), result_json_path=str(result_path),
        report_html_path=str(report_path), result=result,
        ocr_path=str(ocr_path) if ocr_path else None, search_path=str(search_path),
    )


def _cached_artifacts(work_dir: Path) -> Optional[PipelineArtifacts]:
    saved = _read_json(work_dir / "artifacts.json", None)
    if not isinstance(saved, dict):
        return None
    try:
        artifacts = PipelineArtifacts.from_dict(saved)
    except (KeyError, TypeError, ValueError):
        return None
    if not Path(artifacts.transcript_path).is_file() or not Path(artifacts.result_json_path).is_file():
        return None
    # A report alone is not a complete saved project: a missing source video
    # would otherwise be treated as a reusable pipeline result.
    media_path = str(getattr(artifacts.video, "video_path", "") or "").strip()
    if not media_path or not Path(media_path).is_file():
        return None
    try:
        transcript_text = Path(artifacts.transcript_path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return None
    _quality, quality_decision = _transcription_quality_gate(
        Path(artifacts.transcript_path), transcript_text,
    )
    if quality_decision["decision"] != "ACEITO":
        return None
    artifacts.result = _read_json(Path(artifacts.result_json_path), artifacts.result)
    return artifacts


# ── public entry points ─────────────────────────────────────────────────────


def _download_direct_authorized(source: str, root: Path, progress: Optional[ProgressCallback]):
    from urllib.parse import urlsplit
    from tools.import_authorized_video import download_authorized, is_direct_video_url
    import shutil
    import uuid
    if not is_direct_video_url(source):
        raise SourceDownloadError("Baixador direto exige URL HTTPS de arquivo sem credenciais ou parametros.")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise SourceDownloadError("FFprobe indisponivel para validar o download direto.")
    video_id = "direct_" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]
    work_dir = root / video_id
    work_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(urlsplit(source).path).suffix.lower()
    target = work_dir / ("source.direct-" + uuid.uuid4().hex + suffix)
    _emit(progress, "Baixando arquivo HTTPS autorizado e verificando midia...", 0.0)
    try:
        def transfer_progress(received, total):
            fraction = min(0.99, received / total) if total else 0.0
            _emit(progress, f"Download HTTPS: {received / 1048576:.1f} MiB recebidos.", fraction)
        proof = download_authorized(source, target, rights_confirmed=True, ffprobe=ffprobe,
                                    progress=transfer_progress)
    except Exception as exc:
        raise SourceDownloadError("Download direto falhou [classe=direct_download_failed]: " + type(exc).__name__) from exc
    video = VideoInfo(video_id=video_id, title=Path(urlsplit(source).path).stem, uploader="",
                      source_url=source, video_path=str(target),
                      duration_seconds=max(1,int(proof["duration_seconds"])))
    _emit(progress, "Download direto validado com FFprobe.", 1.0)
    return video_id, work_dir, video, None, None


def run_pipeline(
    *, url: str, api_key: str = "", model: str = "openrouter/free",
    options: Optional[PipelineOptions] = None, progress: Optional[ProgressCallback] = None,
) -> PipelineArtifacts:
    options = options or PipelineOptions()
    source = str(url or "").strip()
    if not source:
        raise ValueError("Informe a URL do vídeo ou o caminho de um arquivo local.")
    warnings: list[str] = []
    root = _analyses_root()

    known_id = _resolve_known_video_id(source)
    if known_id and not options.force_reanalysis:
        cached = _cached_artifacts(root / known_id)
        if cached is not None:
            _emit(progress, "Análise anterior encontrada; reaproveitando os resultados salvos.", 1.0)
            return cached

    _emit(progress, "Preparando a fonte do vídeo...", 0.02)
    if _is_local_path(source):
        video_id = canonical_video_id(source)
        work_dir = root / video_id
        work_dir.mkdir(parents=True, exist_ok=True)
        video, caption, caption_diagnostic = _local_source(Path(source), work_dir, video_id)
    elif options.direct_download_authorized is True:
        video_id, work_dir, video, caption, caption_diagnostic = _download_direct_authorized(
            source, root, _stage(progress, 0.03, 0.2))
    else:
        info = _probe_source(source)
        video_id = _platform_video_id(source, info)
        work_dir = root / video_id
        video, caption, caption_diagnostic = _download_source(source, info, work_dir, video_id, _stage(progress, 0.03, 0.2))
    _remember_source(source, video_id)
    _write_json(work_dir / "video.json", video.to_dict())
    if callable(getattr(progress, "on_boundary", None)):
        progress.on_boundary()

    _emit(progress, "Preparando a transcrição...", 0.2)
    transcript, transcript_path, transcription = _transcribe(video, work_dir, options, caption, caption_diagnostic, progress)
    if not transcript.strip():
        raise RuntimeError("A transcrição ficou vazia; não há falas para analisar.")

    if options.enable_ocr:
        _emit(progress, "Lendo textos na imagem (OCR)...", 0.4)
    ocr_records, ocr_path, ocr_status = _run_ocr_stage(video, work_dir, options, _stage(progress, 0.4, 0.46), warnings)

    client = _build_client(
        api_key=api_key, model=model, gemini_api_key=options.gemini_api_key, gemini_model=options.gemini_model,
        use_gemini_fallback=options.use_gemini_fallback, ollama_enabled=options.ollama_enabled,
        ollama_base_url=options.ollama_base_url, ollama_model=options.ollama_model,
        prefer_local=options.ollama_prefer_local,
        allow_external=(not options.adaptive_mode) or bool(options.adaptive_allow_external),
    )
    chunk_analyses = _analyze_chunks(transcript, client, _stage(progress, 0.46, 0.6), warnings)
    _write_json(work_dir / "chunk_analyses.json", chunk_analyses)
    if callable(getattr(progress, "on_boundary", None)):
        progress.on_boundary()

    dossier, _plan, queries = _plan_queries(transcript, ocr_records, chunk_analyses, video, options, work_dir)
    stage = _research(
        queries=queries, dossier=dossier, chunk_analyses=chunk_analyses, client=client, options=options,
        work_dir=work_dir, progress=_stage(progress, 0.6, 0.84), warnings=warnings,
    )
    research = stage["research"]
    search_path = work_dir / "search_results.json"
    _write_json(search_path, stage["search_results"])
    _write_json(work_dir / "research.json", _strip_private(research))
    _write_json(work_dir / "chapter_matches.json", stage["chapter_matches"])
    if callable(getattr(progress, "on_boundary", None)):
        progress.on_boundary()

    _emit(progress, "Montando a conclusão...", 0.86)
    result, conclusion = _conclude(
        client=client, chunk_analyses=chunk_analyses, ocr_records=ocr_records,
        research=research, search_results=stage["search_results"],
    )
    _emit(progress, "Verificando a conclusão contra as evidências...", 0.92)
    result = _verify(result, research, stage["chapter_matches"])
    sources = _collect_reading_sources(result, research, stage["pages"], stage["search_results"], options, work_dir)
    _write_json(work_dir / "reading_sources.json", sources)
    if callable(getattr(progress, "on_boundary", None)):
        progress.on_boundary()
    metadata = _research_metadata(
        stage=stage, research=research, work_dir=work_dir, transcription=transcription, warnings=warnings,
    )
    metadata["ocr"] = ocr_status
    result = _finish(
        result=result, conclusion=conclusion, research=research, chapter_matches=stage["chapter_matches"],
        sources=sources, warnings=warnings, metadata=metadata, model=model,
    )
    _emit(progress, "Gravando o relatório...", 0.97)
    artifacts = _write_outputs(
        result=result, video=video, work_dir=work_dir, transcript_path=transcript_path,
        ocr_path=ocr_path, search_path=search_path,
    )
    _write_json(work_dir / "artifacts.json", artifacts.to_dict())
    _emit(progress, "Análise concluída.", 1.0)
    return artifacts


def rerun_conclusion_only(
    *, url: str, api_key: str = "", model: str = "openrouter/free", gemini_api_key: str = "",
    gemini_model: str = "auto", use_gemini_fallback: bool = False, ollama_enabled: bool = False,
    ollama_base_url: str = "http://127.0.0.1:11434/api", ollama_model: str = "qwen3.5:2b",
    ollama_prefer_local: bool = True, progress: Optional[ProgressCallback] = None,
) -> PipelineArtifacts:
    """Redo only the conclusion from the evidence saved by run_pipeline. Never
    downloads, transcribes or searches; when the AI fails again the previous
    result is left untouched and the error is raised instead."""
    video_id = _resolve_known_video_id(str(url or ""))
    work_dir = _analyses_root() / video_id if video_id else Path()
    saved_video = _read_json(work_dir / "video.json", None) if video_id else None
    previous = _read_json(work_dir / "result.json", None) if video_id else None
    if not isinstance(saved_video, dict) or not isinstance(previous, dict):
        raise RuntimeError("Não há análise salva para esta URL. Execute a análise completa primeiro.")
    client = _build_client(
        api_key=api_key, model=model, gemini_api_key=gemini_api_key, gemini_model=gemini_model,
        use_gemini_fallback=use_gemini_fallback, ollama_enabled=ollama_enabled, ollama_base_url=ollama_base_url,
        ollama_model=ollama_model, prefer_local=ollama_prefer_local, allow_external=True,
    )
    if client is None:
        raise RuntimeError("Configure uma IA (OpenRouter, Gemini ou Ollama) para refazer a conclusão.")

    _emit(progress, "Reabrindo as evidências salvas...", 0.1)
    video = VideoInfo.from_dict(saved_video)
    chunk_analyses = _read_json(work_dir / "chunk_analyses.json", [])
    ocr_records = _read_json(work_dir / "ocr.json", [])
    research = _read_json(work_dir / "research.json", {})
    search_results = _read_json(work_dir / "search_results.json", [])
    previous_metadata = dict(previous.get("_metadata") or {})
    chapter_matches = _read_json(work_dir / "chapter_matches.json", [])

    _emit(progress, "Pedindo uma nova conclusão à IA...", 0.4)
    result, conclusion = _conclude(
        client=client, chunk_analyses=chunk_analyses, ocr_records=ocr_records,
        research=research, search_results=search_results,
    )
    if not conclusion["available"]:
        raise RuntimeError(
            "A IA não produziu uma nova conclusão; o resultado anterior foi mantido. "
            + (conclusion.get("error") or conclusion["status"])
        )
    _emit(progress, "Verificando a nova conclusão contra as evidências...", 0.8)
    result = _verify(result, research, chapter_matches)
    result = _finish(
        result=result, conclusion=conclusion, research=research, chapter_matches=chapter_matches,
        sources=_read_json(work_dir / "reading_sources.json", []),
        warnings=list(previous_metadata.get("warnings") or []), metadata=previous_metadata, model=model,
    )
    artifacts = _write_outputs(
        result=result, video=video, work_dir=work_dir, transcript_path=work_dir / "transcript.txt",
        ocr_path=(work_dir / "ocr.json") if (work_dir / "ocr.json").is_file() else None,
        search_path=work_dir / "search_results.json",
    )
    _write_json(work_dir / "artifacts.json", artifacts.to_dict())
    _emit(progress, "Conclusão refeita.", 1.0)
    return artifacts
