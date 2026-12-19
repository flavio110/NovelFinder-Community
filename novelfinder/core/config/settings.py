"""
novelfinder.core.config.settings — pure data containers for configuration.

Rules enforced by this module:
  - No I/O at module import time or in dataclass defaults.
  - No policy_dynamic_value / policy_site_value calls.
  - No os.getenv() in defaults — all env reads live in loader.py.
  - validate() checks invariants without touching disk or network.
  - Secrets (API keys) are stored as str; validate() only checks presence,
    never logs or prints the values.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


class SettingOrigin(enum.Enum):
    """Where a value came from — useful for diagnostics without revealing secrets."""
    DEFAULT = "default"
    DOTENV = "dotenv"
    ENV = "env"
    CREDENTIALS_DB = "credentials_db"
    OVERRIDE = "override"


# ── path settings ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PathSettings:
    """Filesystem paths — all required, derived from project_root by default."""
    project_root: Path
    data_dir: Path
    reports_dir: Path
    database_path: Path
    global_web_cache_dir: Path
    onion_index_path: Path
    evolutionary_memory_path: Path
    continuous_learning_path: Path

    def validate(self) -> list[str]:
        """Return a list of validation error messages; empty == valid."""
        errors: list[str] = []
        if not self.project_root.is_absolute():
            errors.append(f"PathSettings.project_root must be absolute: {self.project_root}")
        return errors


# ── AI / LLM settings ─────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AISettings:
    """LLM provider credentials and model selection."""
    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"
    openrouter_timeout: int = 180

    gemini_api_key: str = ""
    gemini_model: str = "auto"
    use_gemini_fallback: bool = False

    ollama_enabled: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434/api"
    ollama_model: str = "qwen3.5:2b"
    ollama_prefer_local: bool = True

    def has_external_provider(self) -> bool:
        return bool(self.openrouter_api_key or self.gemini_api_key)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.openrouter_timeout < 1:
            errors.append("AISettings.openrouter_timeout must be >= 1")
        return errors


# ── sovereign / policy settings ────────────────────────────────────────────────

@dataclass(frozen=True)
class SovereignSettings:
    """
    Content and access policy flags.

    Critical rule: an invalid or missing config value must NEVER expand
    permissions.  All defaults are the most restrictive option.
    """
    sovereign_ai_mode: str = "local_only"
    allow_lawful_adult_content: bool = False
    adult_project_mode: bool = False
    allow_external_fallback: bool = False
    allow_external_for_adult_content: bool = False

    _VALID_MODES: frozenset[str] = frozenset({"local_only", "prefer_local", "allow_external"})

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.sovereign_ai_mode not in self._VALID_MODES:
            errors.append(
                f"SovereignSettings.sovereign_ai_mode invalid: '{self.sovereign_ai_mode}'. "
                f"Must be one of {sorted(self._VALID_MODES)}"
            )
        if self.allow_external_for_adult_content and not self.allow_external_fallback:
            errors.append(
                "SovereignSettings: allow_external_for_adult_content requires allow_external_fallback"
            )
        return errors


# ── search settings ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SearchSettings:
    """Web search and retrieval configuration."""
    searxng_url: str = ""
    brave_api_key: str = ""
    tavily_api_key: str = ""
    jina_api_key: str = ""

    use_ddgs: bool = True
    use_tavily: bool = False
    use_jina_search: bool = False
    use_jina_reader: bool = False

    tor_socks_url: str = ""
    use_duckduckgo_tor: bool = False
    use_tor_pages: bool = False
    use_ahmia: bool = False
    use_onion_index: bool = False
    onion_crawl_depth: int = 1
    onion_crawl_max_pages: int = 12

    use_playwright: bool = False
    use_commoncrawl: bool = False
    use_semantic_rerank: bool = False
    semantic_model: str = "intfloat/multilingual-e5-small"
    semantic_device: str = "cpu"

    web_cache_ttl_hours: float = 168.0
    fetch_max_pages: int = 45
    fetch_timeout: int = 20
    fetch_max_bytes: int = 2_600_000
    fetch_workers: int = 4

    search_timeout: int = 18
    search_max_queries: int = 48
    search_results_per_query: int = 6

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.use_tavily and not self.tavily_api_key:
            errors.append("SearchSettings: use_tavily requires tavily_api_key")
        if self.use_jina_search and not self.jina_api_key:
            errors.append("SearchSettings: use_jina_search requires jina_api_key")
        if self.use_duckduckgo_tor and not self.tor_socks_url:
            errors.append("SearchSettings: use_duckduckgo_tor requires tor_socks_url")
        if self.onion_crawl_depth < 1:
            errors.append("SearchSettings.onion_crawl_depth must be >= 1")
        if self.fetch_workers < 1:
            errors.append("SearchSettings.fetch_workers must be >= 1")
        return errors


# ── research settings ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResearchSettings:
    """Autonomous research and search-worker tuning."""
    research_turbo: bool = False
    search_workers: int = 4
    search_adaptive: bool = True
    search_wave_size: int = 8

    autonomous_research_enabled: bool = False
    autonomous_research_mode: str = "standard"
    autonomous_research_max_rounds: int = 3
    autonomous_research_queries_per_round: int = 5
    autonomous_research_use_ai: bool = False

    candidate_verified_score: int = 58
    candidate_confirmed_score: int = 78
    chapter_search_queries: int = 10

    _VALID_RESEARCH_MODES: frozenset[str] = frozenset({"standard", "balanced", "turbo", "deep"})

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.search_workers < 1:
            errors.append("ResearchSettings.search_workers must be >= 1")
        if self.autonomous_research_mode not in self._VALID_RESEARCH_MODES:
            errors.append(
                f"ResearchSettings.autonomous_research_mode invalid: "
                f"'{self.autonomous_research_mode}'"
            )
        if self.candidate_confirmed_score <= self.candidate_verified_score:
            errors.append(
                "ResearchSettings.candidate_confirmed_score must be > candidate_verified_score"
            )
        return errors


# ── transcription settings ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class TranscriptionSettings:
    """Whisper, OCR, frame extraction and subtitle configuration."""
    whisper_model: str = "small"
    whisper_mode: str = "balanced"
    max_analysis_chunks: int = 6
    chunk_size_chars: int = 14_000

    frame_interval_seconds: int = 30
    max_frames: int = 50
    frame_sampling_mode: str = "uniform"
    use_master_audio: bool = True

    enable_ocr: bool = False
    ocr_subtitle_first: bool = True
    use_paddle_ocr: bool = False
    paddle_device: str = "cpu"
    ocr_engine: str = "easyocr"  # ou "paddleocr" (isolado, opt-in)

    smart_subtitles: bool = True
    subtitle_max_seconds: float = 8.0
    subtitle_max_source_chars: int = 52
    scene_aware_subtitles: bool = True
    scene_aware_dubbing: bool = True
    visual_scene_mode: str = "adaptive"
    visual_ai_model: str = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
    visual_ai_max_scenes: int = 12

    _VALID_WHISPER_MODELS: frozenset[str] = frozenset(
        {"tiny", "base", "small", "medium", "large", "large-v2", "large-v3"}
    )
    _VALID_WHISPER_MODES: frozenset[str] = frozenset({"fast", "balanced", "accurate"})

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.whisper_model not in self._VALID_WHISPER_MODELS:
            errors.append(
                f"TranscriptionSettings.whisper_model invalid: '{self.whisper_model}'"
            )
        if self.whisper_mode not in self._VALID_WHISPER_MODES:
            errors.append(
                f"TranscriptionSettings.whisper_mode invalid: '{self.whisper_mode}'"
            )
        if self.frame_interval_seconds < 1:
            errors.append("TranscriptionSettings.frame_interval_seconds must be >= 1")
        if self.max_frames < 1:
            errors.append("TranscriptionSettings.max_frames must be >= 1")
        return errors


# ── learning settings ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class LearningSettings:
    """Evolutionary memory and continuous learning."""
    evolutionary_memory_enabled: bool = False
    continuous_learning_enabled: bool = False
    continuous_learning_profile: str = "balanced"
    continuous_learning_check_seconds: int = 45
    continuous_learning_max_cpu_percent: float = 70.0
    continuous_learning_max_gpu_utilization: float = 65.0
    continuous_learning_max_gpu_temperature_c: float = 74.0
    continuous_learning_use_gpu: bool = False
    continuous_learning_use_local_ai: bool = True
    continuous_learning_allow_public_web: bool = False
    continuous_learning_allow_api_quotas: bool = False

    adaptive_mode: bool = False
    adaptive_profile: str = "balanced"
    adaptive_allow_external: bool = False

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not 0 < self.continuous_learning_max_cpu_percent <= 100:
            errors.append(
                "LearningSettings.continuous_learning_max_cpu_percent must be in (0, 100]"
            )
        return errors


# ── aggregate root ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AppSettings:
    """
    Aggregate root — all domain sub-settings.

    Construct via novelfinder.core.config.load_settings() to get
    environment-resolved values.  Direct construction is for tests.
    """
    paths: PathSettings
    ai: AISettings = field(default_factory=AISettings)
    sovereign: SovereignSettings = field(default_factory=SovereignSettings)
    search: SearchSettings = field(default_factory=SearchSettings)
    research: ResearchSettings = field(default_factory=ResearchSettings)
    transcription: TranscriptionSettings = field(default_factory=TranscriptionSettings)
    learning: LearningSettings = field(default_factory=LearningSettings)

    def validate(self) -> list[str]:
        """Aggregate validation — returns all errors; empty list == valid."""
        errors: list[str] = []
        errors.extend(self.paths.validate())
        errors.extend(self.ai.validate())
        errors.extend(self.sovereign.validate())
        errors.extend(self.search.validate())
        errors.extend(self.research.validate())
        errors.extend(self.transcription.validate())
        errors.extend(self.learning.validate())
        return errors

    def is_valid(self) -> bool:
        return len(self.validate()) == 0

    # ── backward-compat property aliases (deprecated) ──────────────────────
    # These allow code that imported from novelfinder.config.SETTINGS to
    # access values from AppSettings without immediate refactoring.
    # Each property emits a DeprecationWarning on first use.

    @property
    def project_root(self) -> Path:
        _warn("project_root", "paths.project_root")
        return self.paths.project_root

    @property
    def data_dir(self) -> Path:
        _warn("data_dir", "paths.data_dir")
        return self.paths.data_dir

    @property
    def database_path(self) -> Path:
        _warn("database_path", "paths.database_path")
        return self.paths.database_path

    @property
    def openrouter_api_key(self) -> str:
        _warn("openrouter_api_key", "ai.openrouter_api_key")
        return self.ai.openrouter_api_key

    @property
    def openrouter_model(self) -> str:
        _warn("openrouter_model", "ai.openrouter_model")
        return self.ai.openrouter_model

    @property
    def gemini_api_key(self) -> str:
        _warn("gemini_api_key", "ai.gemini_api_key")
        return self.ai.gemini_api_key

    @property
    def gemini_model(self) -> str:
        _warn("gemini_model", "ai.gemini_model")
        return self.ai.gemini_model

    @property
    def ollama_enabled(self) -> bool:
        _warn("ollama_enabled", "ai.ollama_enabled")
        return self.ai.ollama_enabled

    @property
    def ollama_base_url(self) -> str:
        _warn("ollama_base_url", "ai.ollama_base_url")
        return self.ai.ollama_base_url

    @property
    def whisper_model(self) -> str:
        _warn("whisper_model", "transcription.whisper_model")
        return self.transcription.whisper_model

    @property
    def searxng_url(self) -> str:
        _warn("searxng_url", "search.searxng_url")
        return self.search.searxng_url

    @property
    def sovereign_ai_mode(self) -> str:
        _warn("sovereign_ai_mode", "sovereign.sovereign_ai_mode")
        return self.sovereign.sovereign_ai_mode

    @property
    def research_turbo(self) -> bool:
        _warn("research_turbo", "research.research_turbo")
        return self.research.research_turbo

    @property
    def search_workers(self) -> int:
        _warn("search_workers", "research.search_workers")
        return self.research.search_workers

    @property
    def frame_interval_seconds(self) -> int:
        _warn("frame_interval_seconds", "transcription.frame_interval_seconds")
        return self.transcription.frame_interval_seconds

    @property
    def max_frames(self) -> int:
        _warn("max_frames", "transcription.max_frames")
        return self.transcription.max_frames

    @property
    def use_ddgs(self) -> bool:
        _warn("use_ddgs", "search.use_ddgs")
        return self.search.use_ddgs

    @property
    def use_gemini_fallback(self) -> bool:
        _warn("use_gemini_fallback", "ai.use_gemini_fallback")
        return self.ai.use_gemini_fallback


def _warn(old: str, new: str) -> None:
    import warnings
    warnings.warn(
        f"AppSettings.{old} is deprecated — use AppSettings.{new}",
        DeprecationWarning,
        stacklevel=3,
    )
