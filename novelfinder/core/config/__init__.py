"""
novelfinder.core.config — typed, domain-separated configuration.

Public API:
  AppSettings   — aggregate root with all domain sub-settings
  load_settings — build AppSettings from environment variables

No I/O at import time; call load_settings() explicitly from the bootstrap layer.
"""
from .settings import (
    AISettings,
    AppSettings,
    LearningSettings,
    PathSettings,
    ResearchSettings,
    SearchSettings,
    SovereignSettings,
    TranscriptionSettings,
    SettingOrigin,
)
from .loader import derive_project_root, load_settings

__all__ = [
    "AISettings",
    "AppSettings",
    "LearningSettings",
    "PathSettings",
    "ResearchSettings",
    "SearchSettings",
    "SovereignSettings",
    "TranscriptionSettings",
    "SettingOrigin",
    "derive_project_root",
    "load_settings",
]
