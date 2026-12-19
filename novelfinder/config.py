"""Flat compatibility facade over novelfinder.core.config.AppSettings.

app.py (1.0.1 Stable) reads ~60 settings as flat attributes (SETTINGS.use_ddgs,
SETTINGS.searxng_url, ...). AppSettings groups them under sub-settings
(search.use_ddgs, search.searxng_url, ...) with only a handful of deprecated
compat properties. Rather than triggering a DeprecationWarning on every one of
the hundreds of per-render SETTINGS.* accesses, FlatSettings exposes every
field app.py needs directly, delegating to the real AppSettings underneath.
"""
from __future__ import annotations

from pathlib import Path

from novelfinder.core.config import AppSettings, load_settings

# Kept for services still importing the old URL constants directly.
DEFAULT_SEARXNG_LOCAL_URL = "http://127.0.0.1:8888/"
DEFAULT_SEARXNG_PLACEHOLDER_URL = "http://localhost:8888"
DEFAULT_YOUTUBE_EXAMPLE_URL = "https://www.youtube.com/watch?v=..."


class APIConfig:
    SEARXNG_LOCAL_URL = DEFAULT_SEARXNG_LOCAL_URL
    SEARXNG_FALLBACK_URL = DEFAULT_SEARXNG_PLACEHOLDER_URL

    @classmethod
    def get_searxng_url(cls, custom_url: str | None = None) -> str:
        return custom_url or cls.SEARXNG_LOCAL_URL


class FlatSettings:
    """Read-only flat view over an AppSettings instance."""

    def __init__(self, app_settings: AppSettings) -> None:
        self._app = app_settings

    # ── paths ──────────────────────────────────────────────────────────
    @property
    def project_root(self) -> Path:
        return self._app.paths.project_root

    @property
    def data_dir(self) -> Path:
        return self._app.paths.data_dir

    @property
    def reports_dir(self) -> Path:
        return self._app.paths.reports_dir

    @property
    def database_path(self) -> Path:
        return self._app.paths.database_path

    @property
    def evolutionary_memory_path(self) -> Path:
        return self._app.paths.evolutionary_memory_path

    @property
    def continuous_learning_path(self) -> Path:
        return self._app.paths.continuous_learning_path

    # ── ai ─────────────────────────────────────────────────────────────
    @property
    def openrouter_api_key(self) -> str:
        return self._app.ai.openrouter_api_key

    @property
    def openrouter_model(self) -> str:
        return self._app.ai.openrouter_model

    @property
    def openrouter_timeout(self) -> int:
        return self._app.ai.openrouter_timeout

    @property
    def gemini_api_key(self) -> str:
        return self._app.ai.gemini_api_key

    @property
    def gemini_model(self) -> str:
        return self._app.ai.gemini_model

    @property
    def use_gemini_fallback(self) -> bool:
        return self._app.ai.use_gemini_fallback

    @property
    def ollama_enabled(self) -> bool:
        return self._app.ai.ollama_enabled

    @property
    def ollama_base_url(self) -> str:
        return self._app.ai.ollama_base_url

    @property
    def ollama_model(self) -> str:
        return self._app.ai.ollama_model

    @property
    def ollama_prefer_local(self) -> bool:
        return self._app.ai.ollama_prefer_local

    # ── sovereign ──────────────────────────────────────────────────────
    @property
    def sovereign_ai_mode(self) -> str:
        return self._app.sovereign.sovereign_ai_mode

    @property
    def allow_lawful_adult_content(self) -> bool:
        return self._app.sovereign.allow_lawful_adult_content

    @property
    def adult_project_mode(self) -> bool:
        return self._app.sovereign.adult_project_mode

    @property
    def allow_external_fallback(self) -> bool:
        return self._app.sovereign.allow_external_fallback

    @property
    def allow_external_for_adult_content(self) -> bool:
        return self._app.sovereign.allow_external_for_adult_content

    # ── search ─────────────────────────────────────────────────────────
    @property
    def searxng_url(self) -> str:
        return self._app.search.searxng_url

    @property
    def brave_api_key(self) -> str:
        return self._app.search.brave_api_key

    @property
    def tavily_api_key(self) -> str:
        return self._app.search.tavily_api_key

    @property
    def jina_api_key(self) -> str:
        return self._app.search.jina_api_key

    @property
    def use_ddgs(self) -> bool:
        return self._app.search.use_ddgs

    @property
    def use_tavily(self) -> bool:
        return self._app.search.use_tavily

    @property
    def use_jina_search(self) -> bool:
        return self._app.search.use_jina_search

    @property
    def use_jina_reader(self) -> bool:
        return self._app.search.use_jina_reader

    @property
    def tor_socks_url(self) -> str:
        return self._app.search.tor_socks_url

    @property
    def use_duckduckgo_tor(self) -> bool:
        return self._app.search.use_duckduckgo_tor

    @property
    def use_tor_pages(self) -> bool:
        return self._app.search.use_tor_pages

    @property
    def use_ahmia(self) -> bool:
        return self._app.search.use_ahmia

    @property
    def use_onion_index(self) -> bool:
        return self._app.search.use_onion_index

    @property
    def onion_crawl_depth(self) -> int:
        return self._app.search.onion_crawl_depth

    @property
    def onion_crawl_max_pages(self) -> int:
        return self._app.search.onion_crawl_max_pages

    @property
    def use_playwright(self) -> bool:
        return self._app.search.use_playwright

    @property
    def use_commoncrawl(self) -> bool:
        return self._app.search.use_commoncrawl

    @property
    def use_semantic_rerank(self) -> bool:
        return self._app.search.use_semantic_rerank

    @property
    def semantic_model(self) -> str:
        return self._app.search.semantic_model

    @property
    def semantic_device(self) -> str:
        return self._app.search.semantic_device

    @property
    def fetch_max_pages(self) -> int:
        return self._app.search.fetch_max_pages

    @property
    def fetch_workers(self) -> int:
        return self._app.search.fetch_workers

    # ── research ───────────────────────────────────────────────────────
    @property
    def research_turbo(self) -> bool:
        return self._app.research.research_turbo

    @property
    def search_workers(self) -> int:
        return self._app.research.search_workers

    @property
    def search_adaptive(self) -> bool:
        return self._app.research.search_adaptive

    @property
    def search_wave_size(self) -> int:
        return self._app.research.search_wave_size

    @property
    def search_max_queries(self) -> int:
        return self._app.search.search_max_queries

    @property
    def autonomous_research_enabled(self) -> bool:
        return self._app.research.autonomous_research_enabled

    @property
    def autonomous_research_mode(self) -> str:
        return self._app.research.autonomous_research_mode

    @property
    def autonomous_research_max_rounds(self) -> int:
        return self._app.research.autonomous_research_max_rounds

    @property
    def autonomous_research_use_ai(self) -> bool:
        return self._app.research.autonomous_research_use_ai

    # ── transcription ──────────────────────────────────────────────────
    @property
    def use_master_audio(self) -> bool:
        return self._app.transcription.use_master_audio

    @property
    def ocr_subtitle_first(self) -> bool:
        return self._app.transcription.ocr_subtitle_first

    @property
    def use_paddle_ocr(self) -> bool:
        return self._app.transcription.use_paddle_ocr

    @property
    def ocr_engine(self) -> str:
        return self._app.transcription.ocr_engine

    @property
    def smart_subtitles(self) -> bool:
        return self._app.transcription.smart_subtitles

    @property
    def subtitle_max_seconds(self) -> float:
        return self._app.transcription.subtitle_max_seconds

    @property
    def subtitle_max_source_chars(self) -> int:
        return self._app.transcription.subtitle_max_source_chars

    @property
    def scene_aware_subtitles(self) -> bool:
        return self._app.transcription.scene_aware_subtitles

    @property
    def scene_aware_dubbing(self) -> bool:
        return self._app.transcription.scene_aware_dubbing

    @property
    def visual_scene_mode(self) -> str:
        return self._app.transcription.visual_scene_mode

    @property
    def visual_ai_model(self) -> str:
        return self._app.transcription.visual_ai_model

    @property
    def visual_ai_max_scenes(self) -> int:
        return self._app.transcription.visual_ai_max_scenes

    # ── learning ───────────────────────────────────────────────────────
    @property
    def evolutionary_memory_enabled(self) -> bool:
        return self._app.learning.evolutionary_memory_enabled

    @property
    def continuous_learning_enabled(self) -> bool:
        return self._app.learning.continuous_learning_enabled

    @property
    def continuous_learning_profile(self) -> str:
        return self._app.learning.continuous_learning_profile

    @property
    def continuous_learning_check_seconds(self) -> int:
        return self._app.learning.continuous_learning_check_seconds

    @property
    def continuous_learning_max_cpu_percent(self) -> float:
        return self._app.learning.continuous_learning_max_cpu_percent

    @property
    def continuous_learning_max_gpu_utilization(self) -> float:
        return self._app.learning.continuous_learning_max_gpu_utilization

    @property
    def continuous_learning_max_gpu_temperature_c(self) -> float:
        return self._app.learning.continuous_learning_max_gpu_temperature_c

    @property
    def continuous_learning_use_gpu(self) -> bool:
        return self._app.learning.continuous_learning_use_gpu

    @property
    def continuous_learning_use_local_ai(self) -> bool:
        return self._app.learning.continuous_learning_use_local_ai

    @property
    def continuous_learning_allow_public_web(self) -> bool:
        return self._app.learning.continuous_learning_allow_public_web

    @property
    def continuous_learning_allow_api_quotas(self) -> bool:
        return self._app.learning.continuous_learning_allow_api_quotas

    @property
    def adaptive_mode(self) -> bool:
        return self._app.learning.adaptive_mode

    @property
    def adaptive_profile(self) -> str:
        return self._app.learning.adaptive_profile

    @property
    def adaptive_allow_external(self) -> bool:
        return self._app.learning.adaptive_allow_external


SETTINGS = FlatSettings(load_settings())
