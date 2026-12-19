"""'Perfil de conteúdo licenciado' (app.py): a local, per-install declaration
that the user holds license/authorization for the videos they publish or dub
with NovelFinder. Purely a stored attestation — it pre-fills the rights
confirmation checkbox elsewhere in the publish flow, never a legal
verification of an actual license.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

_DEFAULT_ATTESTATION = "Conteúdo licenciado/autorizado pelo usuário."


def _path(project_root: Path | str) -> Path:
    return Path(project_root).resolve() / "data" / "settings" / "licensed_content_profile.json"


def load_profile(project_root: Path | str) -> dict[str, Any]:
    path = _path(project_root)
    try:
        import json

        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enabled": False, "attestation": "", "updated_at": ""}
    if not isinstance(payload, dict):
        return {"enabled": False, "attestation": "", "updated_at": ""}
    return {
        "enabled": bool(payload.get("enabled")),
        "attestation": str(payload.get("attestation") or ""),
        "updated_at": str(payload.get("updated_at") or ""),
    }


def save_profile(project_root: Path | str, *, enabled: bool, attestation: str = "") -> dict[str, Any]:
    profile = {
        "enabled": bool(enabled),
        "attestation": str(attestation or "").strip() or _DEFAULT_ATTESTATION,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
    }
    atomic_write_json(_path(project_root), profile, indent=2)
    return profile


def rights_preconfirmed(project_root: Path | str) -> bool:
    profile = load_profile(project_root)
    return bool(profile.get("enabled")) and bool(str(profile.get("attestation") or "").strip())
