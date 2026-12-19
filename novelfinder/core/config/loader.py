"""
novelfinder.core.config.loader — build AppSettings from environment.

Call load_settings() from the application bootstrap layer.
This is the ONLY place that reads os.getenv() and dotenv.

Security rules:
  - Keys are read but never logged; only presence/absence is observable.
  - Invalid values fall back to the most-restrictive safe default (never expand).
  - Dotenv is loaded with override=False so externally set vars always win.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from .settings import (
    AISettings,
    AppSettings,
    LearningSettings,
    PathSettings,
    ResearchSettings,
    SearchSettings,
    SovereignSettings,
    TranscriptionSettings,
)


# novelfinder/core/config/loader.py -> parents[3] is the project root, i.e.
# the directory that contains the novelfinder package, wherever this
# installation lives.
_PACKAGE_ROOT = Path(__file__).resolve().parents[3]


def derive_project_root(explicit: Path | str | None = None) -> Path:
    """Derive the project root; never fall back to a fixed install path.

    Precedence: explicit argument, NOVELFINDER_ROOT, NOVELFINDER_HOME, then
    the location of this package. A fixed fallback (the old C:\\NovelFinder)
    is dangerous on the worker machine, where that path exists only as a
    data stub: state and locks written there are silently split from the
    real installation. Deriving from the package location always points at
    the code that is actually running.

    Explicit/environment values are trusted as given (tests point them at
    temporary roots without a package tree); they are only expanded and
    resolved, never validated against a marker.
    """
    if explicit:
        return Path(explicit).expanduser().resolve()
    for name in ("NOVELFINDER_ROOT", "NOVELFINDER_HOME"):
        value = os.getenv(name, "").strip()
        if value:
            return Path(value).expanduser().resolve()
    return _PACKAGE_ROOT


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().casefold() in {"1", "true", "yes", "sim", "on"}


def _int(name: str, default: int) -> int:
    v = os.getenv(name)
    if v is None:
        return default
    try:
        return int(v.strip())
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    v = os.getenv(name)
    if v is None:
        return default
    try:
        return float(v.strip())
    except ValueError:
        return default


def _str(name: str, default: str) -> str:
    v = os.getenv(name)
    return v.strip() if v is not None else default


def _load_dotenv_if_available(project_root: Path) -> None:
    """Load .env with override=False — external vars always win."""
    try:
        from dotenv import load_dotenv  # type: ignore[import-untyped]
        load_dotenv(dotenv_path=project_root / ".env", override=False)
    except ImportError:
        pass  # python-dotenv not installed; rely on process env


def _apply_db_credentials_if_available() -> None:
    """Fills missing env vars from the credentials DB; external vars win."""
    try:
        from novelfinder.services.api_credentials import (  # type: ignore[import-not-found]
            apply_api_credentials_to_environment,
        )
        apply_api_credentials_to_environment(overwrite=False)
    except Exception:
        pass  # credentials DB unavailable; skip silently


def _build_paths(project_root: Path) -> PathSettings:
    data_dir = project_root / "data"
    return PathSettings(
        project_root=project_root,
        data_dir=data_dir,
        reports_dir=project_root / "reports",
        database_path=data_dir / "novelfinder.db",
        global_web_cache_dir=data_dir / "global_web_cache",
        onion_index_path=data_dir / "onion_index.sqlite",
        evolutionary_memory_path=data_dir / "learning" / "evolutionary_memory.sqlite",
        continuous_learning_path=data_dir / "learning" / "continuous_learning.sqlite",
    )


def load_settings(
    project_root: Optional[Path] = None,
    *,
    load_dotenv: bool = True,
    load_db_credentials: bool = True,
) -> AppSettings:
    """
    Build AppSettings from environment variables.

    Args:
        project_root: override the inferred project root (tests use this).
        load_dotenv: read .env file if found (default True; False in unit tests).
        load_db_credentials: fill missing env from credentials DB (default True).
    """
    if project_root is None:
        # NOVELFINDER_ROOT / NOVELFINDER_HOME win; otherwise derive from the
        # package location. Never a fixed install path (worker stub).
        project_root = derive_project_root()

    if load_db_credentials:
        _apply_db_credentials_if_available()

    if load_dotenv:
        _load_dotenv_if_available(project_root)

    paths = _build_paths(project_root)

    ai = AISettings(
        openrouter_api_key=_str("OPENROUTER_API_KEY", ""),
        openrouter_model=_str("OPENROUTER_MODEL", "openrouter/free"),
        openrouter_timeout=_int("OPENROUTER_TIMEOUT", 180),
        gemini_api_key=_str("GEMINI_API_KEY", ""),
        gemini_model=_str("GEMINI_MODEL", "auto"),
        use_gemini_fallback=_bool("USE_GEMINI_FALLBACK", False),
        ollama_enabled=_bool("NOVELFINDER_OLLAMA_ENABLED", False),
        ollama_base_url=_str("NOVELFINDER_OLLAMA_URL", "http://127.0.0.1:11434/api"),
        ollama_model=_str("NOVELFINDER_OLLAMA_MODEL", "qwen3.5:2b"),
        ollama_prefer_local=_bool("NOVELFINDER_OLLAMA_PREFER_LOCAL", True),
    )

    raw_mode = _str("NOVELFINDER_SOVEREIGN_AI_MODE", "local_only").casefold()
    # Safe fallback: if unrecognised value, use most restrictive mode
    sovereign = SovereignSettings(
        sovereign_ai_mode=raw_mode,
        allow_lawful_adult_content=_bool("NOVELFINDER_ALLOW_LAWFUL_ADULT_CONTENT", False),
        adult_project_mode=_bool("NOVELFINDER_ADULT_PROJECT_MODE", False),
        allow_external_fallback=_bool("NOVELFINDER_SOVEREIGN_EXTERNAL_FALLBACK", False),
        allow_external_for_adult_content=_bool("NOVELFINDER_EXTERNAL_AI_FOR_ADULT_CONTENT", False),
    )
    if sovereign.validate():
        # Invalid mode → most restrictive fallback, never expand
        sovereign = SovereignSettings(sovereign_ai_mode="local_only")

    search = SearchSettings(
        searxng_url=_str("SEARXNG_URL", ""),
        brave_api_key=_str("BRAVE_API_KEY", ""),
        tavily_api_key=_str("TAVILY_API_KEY", ""),
        jina_api_key=_str("JINA_API_KEY", ""),
        use_ddgs=_bool("USE_DDGS", True),
        use_tavily=_bool("USE_TAVILY", False),
        use_jina_search=_bool("USE_JINA_SEARCH", False),
        use_jina_reader=_bool("USE_JINA_READER", False),
        tor_socks_url=_str("TOR_SOCKS_URL", ""),
        use_duckduckgo_tor=_bool("USE_DUCKDUCKGO_TOR", False),
        use_tor_pages=_bool("USE_TOR_PAGES", False),
        use_ahmia=_bool("USE_AHMIA", False),
        use_onion_index=_bool("USE_ONION_INDEX", False),
        onion_crawl_depth=_int("ONION_CRAWL_DEPTH", 1),
        onion_crawl_max_pages=_int("ONION_CRAWL_MAX_PAGES", 12),
        use_playwright=_bool("USE_PLAYWRIGHT", False),
        use_commoncrawl=_bool("USE_COMMONCRAWL", False),
        use_semantic_rerank=_bool("USE_SEMANTIC_RERANK", False),
        semantic_model=_str("SEMANTIC_MODEL", "intfloat/multilingual-e5-small"),
        semantic_device=_str("SEMANTIC_DEVICE", "cpu"),
        web_cache_ttl_hours=_float("WEB_CACHE_TTL_HOURS", 168.0),
        fetch_max_pages=_int("FETCH_MAX_PAGES", 45),
        fetch_timeout=_int("FETCH_TIMEOUT", 20),
        fetch_max_bytes=_int("FETCH_MAX_BYTES", 2_600_000),
        fetch_workers=_int("FETCH_WORKERS", 4),
        search_timeout=_int("SEARCH_TIMEOUT", 18),
        search_max_queries=_int("SEARCH_MAX_QUERIES", 48),
        search_results_per_query=_int("SEARCH_RESULTS_PER_QUERY", 6),
    )

    research = ResearchSettings(
        research_turbo=_bool("RESEARCH_TURBO", False),
        search_workers=_int("SEARCH_WORKERS", 4),
        search_adaptive=_bool("SEARCH_ADAPTIVE", True),
        search_wave_size=_int("SEARCH_WAVE_SIZE", 8),
        autonomous_research_enabled=_bool("NOVELFINDER_AUTONOMOUS_RESEARCH", False),
        autonomous_research_mode=_str("NOVELFINDER_AUTONOMOUS_RESEARCH_MODE", "standard").casefold(),
        autonomous_research_max_rounds=_int("NOVELFINDER_AUTONOMOUS_RESEARCH_MAX_ROUNDS", 3),
        autonomous_research_queries_per_round=_int("NOVELFINDER_AUTONOMOUS_RESEARCH_QUERIES_PER_ROUND", 5),
        autonomous_research_use_ai=_bool("NOVELFINDER_AUTONOMOUS_RESEARCH_USE_AI", False),
        candidate_verified_score=_int("CANDIDATE_VERIFIED_SCORE", 58),
        candidate_confirmed_score=_int("CANDIDATE_CONFIRMED_SCORE", 78),
        chapter_search_queries=_int("CHAPTER_SEARCH_QUERIES", 10),
    )

    transcription = TranscriptionSettings(
        whisper_model=_str("WHISPER_MODEL", "small"),
        whisper_mode=_str("WHISPER_MODE", "balanced").casefold(),
        max_analysis_chunks=_int("MAX_ANALYSIS_CHUNKS", 6),
        chunk_size_chars=_int("CHUNK_SIZE_CHARS", 14_000),
        frame_interval_seconds=_int("FRAME_INTERVAL_SECONDS", 30),
        max_frames=_int("MAX_FRAMES", 50),
        frame_sampling_mode=_str("FRAME_SAMPLING_MODE", "uniform").casefold(),
        use_master_audio=_bool("USE_MASTER_AUDIO", True),
        enable_ocr=_bool("ENABLE_OCR", False),
        ocr_subtitle_first=_bool("OCR_SUBTITLE_FIRST", True),
        use_paddle_ocr=_bool("USE_PADDLE_OCR", False),
        paddle_device=_str("PADDLE_DEVICE", "cpu"),
        ocr_engine=_str("OCR_ENGINE", "easyocr").casefold(),
        smart_subtitles=_bool("NOVELFINDER_SMART_SUBTITLES", True),
        subtitle_max_seconds=_float("NOVELFINDER_SUBTITLE_MAX_SECONDS", 8.0),
        subtitle_max_source_chars=_int("NOVELFINDER_SUBTITLE_MAX_SOURCE_CHARS", 52),
        scene_aware_subtitles=_bool("NOVELFINDER_SCENE_AWARE_SUBTITLES", True),
        scene_aware_dubbing=_bool("NOVELFINDER_SCENE_AWARE_DUBBING", True),
        visual_scene_mode=_str("NOVELFINDER_VISUAL_SCENE_MODE", "adaptive").casefold(),
        visual_ai_model=_str(
            "NOVELFINDER_VISUAL_AI_MODEL",
            "HuggingFaceTB/SmolVLM2-500M-Video-Instruct",
        ),
        visual_ai_max_scenes=_int("NOVELFINDER_VISUAL_AI_MAX_SCENES", 12),
    )

    learning = LearningSettings(
        evolutionary_memory_enabled=_bool("NOVELFINDER_EVOLUTIONARY_MEMORY", False),
        continuous_learning_enabled=_bool("NOVELFINDER_CONTINUOUS_LEARNING", False),
        continuous_learning_profile=_str("NOVELFINDER_CONTINUOUS_LEARNING_PROFILE", "balanced").casefold(),
        continuous_learning_check_seconds=_int("NOVELFINDER_CONTINUOUS_LEARNING_CHECK_SECONDS", 45),
        continuous_learning_max_cpu_percent=_float("NOVELFINDER_CONTINUOUS_LEARNING_MAX_CPU", 70.0),
        continuous_learning_max_gpu_utilization=_float("NOVELFINDER_CONTINUOUS_LEARNING_MAX_GPU", 65.0),
        continuous_learning_max_gpu_temperature_c=_float("NOVELFINDER_CONTINUOUS_LEARNING_MAX_GPU_TEMP", 74.0),
        continuous_learning_use_gpu=_bool("NOVELFINDER_CONTINUOUS_LEARNING_USE_GPU", False),
        continuous_learning_use_local_ai=_bool("NOVELFINDER_CONTINUOUS_LEARNING_USE_LOCAL_AI", True),
        continuous_learning_allow_public_web=_bool("NOVELFINDER_CONTINUOUS_LEARNING_PUBLIC_WEB", False),
        continuous_learning_allow_api_quotas=_bool("NOVELFINDER_CONTINUOUS_LEARNING_API_QUOTAS", False),
        adaptive_mode=_bool("NOVELFINDER_ADAPTIVE_MODE", False),
        adaptive_profile=_str("NOVELFINDER_ADAPTIVE_PROFILE", "balanced").casefold(),
        adaptive_allow_external=_bool("NOVELFINDER_ADAPTIVE_ALLOW_EXTERNAL", False),
    )

    return AppSettings(
        paths=paths,
        ai=ai,
        sovereign=sovereign,
        search=search,
        research=research,
        transcription=transcription,
        learning=learning,
    )
