from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .resource_catalog_r30 import project_root, sanitize_mapping

VERSION = "3.0"


class ResourceAccessManagerR30:
    """Credential-aware access manager that never persists secret values."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = Path(config_path or (project_root() / "config" / "resource_providers_r30.json"))

    def load_manifests(self) -> List[Dict[str, Any]]:
        if not self.config_path.exists():
            return []
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if isinstance(data, dict):
            data = data.get("providers", [])
        if not isinstance(data, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in data:
            if isinstance(item, dict):
                out.append(sanitize_mapping(item))
        return out

    def credential_status(self, env_name: Optional[str]) -> Dict[str, Any]:
        if not env_name:
            return {"required": False, "available": True, "env": None}
        name = str(env_name).strip()
        return {"required": True, "available": bool(os.environ.get(name)), "env": name}

    def provider_access(self, manifest: Dict[str, Any]) -> Dict[str, Any]:
        env_name = manifest.get("credential_env") or manifest.get("api_key_env")
        cred = self.credential_status(str(env_name) if env_name else None)
        return {
            "provider": manifest.get("id") or manifest.get("name"),
            "credential": cred,
            "list_models_url": manifest.get("list_models_url"),
            "base_url": manifest.get("base_url"),
            "capabilities": list(manifest.get("capabilities") or []),
        }

    @staticmethod
    def safe_headers(manifest: Dict[str, Any]) -> Dict[str, str]:
        headers: Dict[str, str] = {"User-Agent": "NovelFinder-ResourceIntelligence-R3.0"}
        env_name = manifest.get("credential_env") or manifest.get("api_key_env")
        if env_name:
            value = os.environ.get(str(env_name), "")
            if value:
                scheme = str(manifest.get("auth_scheme") or "Bearer")
                headers["Authorization"] = f"{scheme} {value}".strip()
        for key, value in (manifest.get("headers") or {}).items():
            if isinstance(key, str) and isinstance(value, str) and "${" not in value:
                headers[key] = value
        return headers
