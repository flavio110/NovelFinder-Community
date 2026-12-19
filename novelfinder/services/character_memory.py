from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any

from novelfinder.services.safe_io import atomic_write_json


CHARACTER_MEMORY_VERSION = "1.0.0-hf2"


def _normalize(value: str) -> str:
    return re.sub(r"[^\w\u3400-\u9fff]+", " ", str(value or "").casefold()).strip()


class CharacterMemory:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
        payload.setdefault("characters", {})
        payload["version"] = CHARACTER_MEMORY_VERSION
        return payload

    def match_character(self, name: str, aliases: list[str] | None = None) -> dict[str, Any] | None:
        wanted = {_normalize(name), *(_normalize(value) for value in (aliases or []))}
        wanted.discard("")
        for item in self._load()["characters"].values():
            names = {_normalize(item.get("name", "")), *(_normalize(v) for v in item.get("aliases", []))}
            if wanted & names:
                return dict(item)
        return None

    def remember(self, name: str, *, aliases: list[str] | None = None, approved: bool, **metadata: Any) -> bool:
        if not approved or not _normalize(name):
            return False
        payload = self._load()
        key = _normalize(name)
        previous = payload["characters"].get(key, {})
        payload["characters"][key] = {
            **previous,
            "name": str(name),
            "aliases": sorted({str(v) for v in (aliases or []) if str(v).strip()}),
            "metadata": {**dict(previous.get("metadata") or {}), **metadata},
            "approved": True,
            "updated_at": time.time(),
        }
        atomic_write_json(self.path, payload)
        return True

