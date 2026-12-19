"""
novelfinder.core.contracts — versioned, pure-data contract types.

Rules enforced by this module:
  - No service, UI, policy-authority, or I/O imports.
  - All defaults are plain Python literals (no deferred resolution at import time).
  - Each contract class exposes SCHEMA_VERSION: ClassVar[int] for migration tracking.
  - to_dict() / from_dict() provide stable serialization with Path→str coercion.

Policy-driven values (formerly policy_site_value() defaults) are resolved by the
service layer and injected here; contracts never consult the policy subsystem.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

SCHEMA_VERSION: int = 1


# ── primitive IDs ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class VideoId:
    """Opaque, comparable video identifier."""
    value: str

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class ProjectId:
    """Opaque, comparable project identifier."""
    value: str

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class RequestId:
    """Unique ID for a single pipeline invocation."""
    value: str

    def __str__(self) -> str:
        return self.value


# ── entity contracts ───────────────────────────────────────────────────────────

@dataclass
class VideoContract:
    """Immutable description of the source video."""
    SCHEMA_VERSION: ClassVar[int] = 1

    video_id: str
    title: str
    uploader: str
    source_url: str
    video_path: str           # serialised as str; callers convert to Path
    duration_seconds: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "video_id": self.video_id,
            "title": self.title,
            "uploader": self.uploader,
            "source_url": self.source_url,
            "video_path": self.video_path,
            "duration_seconds": self.duration_seconds,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "VideoContract":
        return cls(
            video_id=str(d["video_id"]),
            title=str(d["title"]),
            uploader=str(d.get("uploader", "")),
            source_url=str(d.get("source_url", "")),
            video_path=str(d["video_path"]),
            duration_seconds=d.get("duration_seconds"),
        )


@dataclass
class FrameEvidenceContract:
    """A single extracted frame with its timestamp."""
    SCHEMA_VERSION: ClassVar[int] = 1

    timestamp_seconds: float
    image_path: str           # str for serialisation; callers convert to Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "timestamp_seconds": self.timestamp_seconds,
            "image_path": self.image_path,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "FrameEvidenceContract":
        return cls(
            timestamp_seconds=float(d["timestamp_seconds"]),
            image_path=str(d["image_path"]),
        )


@dataclass
class PipelineOptionsContract:
    """
    Pipeline execution options — plain Python defaults only.

    Policy-driven defaults have been replaced with conservative literal
    fallbacks.  The service layer is responsible for injecting policy-resolved
    values before constructing this object.
    """
    SCHEMA_VERSION: ClassVar[int] = 1

    # ── transcription ──────────────────────────────────────────────────────
    whisper_model: str = "small"
    whisper_mode: str = "balanced"
    # Motor ASR: padrao faster-whisper local. "whisperx" e alternativo de
    # selecao explicita (ambiente isolado .venv_whisperx, palavra-a-palavra).
    asr_engine: str = "faster_whisper"
    # Diarizacao WhisperX: opcional, desligada por padrao (exige token HF).
    whisperx_diarize: bool = False
    use_master_audio: bool = True

    # ── OCR ────────────────────────────────────────────────────────────────
    enable_ocr: bool = False
    ocr_languages: list[str] = field(default_factory=lambda: ["ch_sim", "en"])
    ocr_subtitle_first: bool = True
    use_paddle_ocr: bool = False
    paddle_device: str = "cpu"
    # Motor OCR: "easyocr" (padrao, +RapidOCR opcional) ou "paddleocr"
    # (alternativo real, isolado em .venv_paddleocr; selecao explicita).
    ocr_engine: str = "easyocr"

    # ── frame sampling ─────────────────────────────────────────────────────
    frame_interval_seconds: int = 30
    max_frames: int = 50
    frame_sampling_mode: str = "uniform"

    # ── search ─────────────────────────────────────────────────────────────
    searxng_url: str = ""
    brave_api_key: str = ""
    tavily_api_key: str = ""
    jina_api_key: str = ""
    use_ddgs: bool = True
    use_tavily: bool = False
    use_jina_search: bool = False
    use_jina_reader: bool = False
    search_workers: int = 4
    search_adaptive: bool = True
    search_wave_size: int = 8
    use_global_web_cache: bool = True
    use_playwright: bool = False
    use_commoncrawl: bool = False
    use_semantic_rerank: bool = False
    semantic_model: str = "intfloat/multilingual-e5-small"
    semantic_device: str = "cpu"

    # ── AI / LLM ───────────────────────────────────────────────────────────
    gemini_api_key: str = ""
    gemini_model: str = "auto"
    use_gemini_fallback: bool = False
    ollama_enabled: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434/api"
    ollama_model: str = "qwen3.5:2b"
    ollama_prefer_local: bool = True

    # ── research ───────────────────────────────────────────────────────────
    research_turbo: bool = False
    research_max_queries: int = 20
    research_max_pages: int = 30
    autonomous_research_enabled: bool = False
    autonomous_research_mode: str = "standard"
    autonomous_research_max_rounds: int = 3
    autonomous_research_queries_per_round: int = 5
    autonomous_research_use_ai: bool = False
    fetch_workers: int = 4

    # ── tor / onion ────────────────────────────────────────────────────────
    tor_socks_url: str = ""
    use_duckduckgo_tor: bool = False
    use_tor_pages: bool = False
    use_ahmia: bool = False
    use_onion_index: bool = False
    onion_crawl_depth: int = 1
    onion_crawl_max_pages: int = 12

    # ── pipeline control ───────────────────────────────────────────────────
    force_reanalysis: bool = False
    direct_download_authorized: bool = False
    adaptive_mode: bool = False
    adaptive_profile: str = "balanced"
    adaptive_allow_external: bool = False
    adaptive_service_policies: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = asdict(self)
        d["schema_version"] = self.SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PipelineOptionsContract":
        allowed = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in d.items() if k in allowed}
        return cls(**filtered)


@dataclass
class PipelineArtifactsContract:
    """All paths and the final result produced by a pipeline run."""
    SCHEMA_VERSION: ClassVar[int] = 1

    video: VideoContract
    transcript_path: str
    result_json_path: str
    report_html_path: str
    result: dict[str, Any]
    ocr_path: str | None = None
    search_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "video": self.video.to_dict(),
            "transcript_path": self.transcript_path,
            "ocr_path": self.ocr_path,
            "search_path": self.search_path,
            "result_json_path": self.result_json_path,
            "report_html_path": self.report_html_path,
            "result": self.result,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PipelineArtifactsContract":
        return cls(
            video=VideoContract.from_dict(d["video"]),
            transcript_path=str(d["transcript_path"]),
            ocr_path=d.get("ocr_path"),
            search_path=d.get("search_path"),
            result_json_path=str(d["result_json_path"]),
            report_html_path=str(d["report_html_path"]),
            result=dict(d.get("result") or {}),
        )


# ── error envelope ─────────────────────────────────────────────────────────────

@dataclass
class ErrorEnvelope:
    """
    Serialisable error record for inter-process and API boundaries.

    `code` matches a NovelFinderError.code class attribute; `context` carries
    structured diagnostics without embedding stack traces in persisted data.
    """
    SCHEMA_VERSION: ClassVar[int] = 1

    code: str
    message: str
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "code": self.code,
            "message": self.message,
            "context": self.context,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ErrorEnvelope":
        return cls(
            code=str(d["code"]),
            message=str(d.get("message", "")),
            context=dict(d.get("context") or {}),
        )

    @classmethod
    def from_exception(cls, exc: Exception) -> "ErrorEnvelope":
        code = getattr(exc, "code", "NF_ERROR")
        ctx = dict(getattr(exc, "context", {}))
        return cls(code=code, message=str(exc), context=ctx)


# ── request / result envelopes ─────────────────────────────────────────────────

@dataclass
class PipelineRequest:
    """Everything needed to start a pipeline run."""
    SCHEMA_VERSION: ClassVar[int] = 1

    request_id: str
    video_path: str
    options: PipelineOptionsContract = field(default_factory=PipelineOptionsContract)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "request_id": self.request_id,
            "video_path": self.video_path,
            "options": self.options.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PipelineRequest":
        return cls(
            request_id=str(d["request_id"]),
            video_path=str(d["video_path"]),
            options=PipelineOptionsContract.from_dict(d.get("options") or {}),
        )


@dataclass
class PipelineResult:
    """Outcome of a pipeline run — success or failure, never both."""
    SCHEMA_VERSION: ClassVar[int] = 1

    request_id: str
    success: bool
    artifacts: PipelineArtifactsContract | None = None
    error: ErrorEnvelope | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.SCHEMA_VERSION,
            "request_id": self.request_id,
            "success": self.success,
            "artifacts": self.artifacts.to_dict() if self.artifacts else None,
            "error": self.error.to_dict() if self.error else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PipelineResult":
        arts_d = d.get("artifacts")
        err_d = d.get("error")
        return cls(
            request_id=str(d["request_id"]),
            success=bool(d["success"]),
            artifacts=PipelineArtifactsContract.from_dict(arts_d) if arts_d else None,
            error=ErrorEnvelope.from_dict(err_d) if err_d else None,
        )
