"""Persisted, capped authorization for opt-in external (Runpod) compute.

The user must explicitly opt in and set hard USD ceilings before any
external GPU is ever considered. This module only stores and returns that
authorization — it makes no network calls itself; the actual market lookup
lives in novelfinder/services/runpod.py (Fase 2).

The file is shared with the owner's installation and gates paid execution
(Codex Solo's safe_resource_policy reads enabled/explicit_user_consent), so
values are strictly typed — "False" or "0" never turn a switch on — an
unreadable file is never replaced and unknown keys are kept
(settings_file_guard).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class CloudAuthorization:
    enabled: bool = False
    explicit_user_consent: bool = False
    max_usd_per_hour: float = 0.50
    max_usd_per_task: float = 2.00
    max_usd_per_day: float = 5.00
    idle_terminate_seconds: int = 300
    minimum_vram_gb: int = 12
    free_first: bool = True


def _path(project_root: Path) -> Path:
    return Path(project_root) / "data" / "config" / "cloud_authorization.json"


def load_authorization(project_root: Path) -> CloudAuthorization:
    from novelfinder.services.settings_file_guard import read_object, typed_values

    raw, _problem = read_object(_path(project_root))
    good, _refused = typed_values(raw or {}, asdict(CloudAuthorization()))
    return CloudAuthorization(**good)


def save_authorization(project_root: Path, **updates: Any) -> CloudAuthorization:
    """Explicit save: raises SettingsFileError (the file is left untouched)
    when the existing file cannot be read or an update has the wrong type."""
    from novelfinder.services.settings_file_guard import update_or_refuse

    allowed = asdict(CloudAuthorization())
    values = update_or_refuse(_path(project_root), allowed, {k: v for k, v in updates.items() if k in allowed})
    return CloudAuthorization(**values)
