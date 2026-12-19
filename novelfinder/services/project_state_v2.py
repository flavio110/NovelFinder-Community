from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
from typing import Any, Iterable

from novelfinder.services.safe_io_policy import validated_json_write

FOUNDATION_STATE_VERSION = "1.1-foundation-1"

DEFAULT_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "source": (),
    "analysis": ("source",),
    "research": ("analysis",),
    "translation": ("analysis",),
    "voice_cast": ("analysis", "translation"),
    "tts": ("translation", "voice_cast"),
    "dubbing": ("tts",),
    "audio_mix": ("dubbing",),
    "master_video": ("audio_mix",),
    "metadata": ("research",),
    "publication": ("master_video", "metadata"),
}


def stable_fingerprint(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def file_fingerprint(path: Path | str) -> str:
    target = Path(path)
    if not target.is_file():
        return ""
    h = hashlib.sha256()
    with target.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


class UniversalProjectState:
    def __init__(self, path: Path | str, dependencies: dict[str, Iterable[str]] | None = None) -> None:
        self.path = Path(path)
        self.dependencies = {
            key: tuple(value)
            for key, value in (dependencies or DEFAULT_DEPENDENCIES).items()
        }
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("stages", {})
                    data.setdefault("version", FOUNDATION_STATE_VERSION)
                    return data
            except Exception:
                pass
        return {"version": FOUNDATION_STATE_VERSION, "created_at": time.time(), "updated_at": time.time(), "stages": {}}

    def save(self) -> None:
        self.data["updated_at"] = time.time()
        validated_json_write(self.path, self.data)

    def stage(self, name: str) -> dict[str, Any]:
        return dict((self.data.get("stages") or {}).get(name) or {})

    def mark_complete(self, name: str, *, input_value: Any, artifacts: Iterable[Path | str] = (), details: dict[str, Any] | None = None) -> None:
        artifact_list = [str(Path(x)) for x in artifacts]
        artifact_hashes = {item: file_fingerprint(item) for item in artifact_list}
        self.data.setdefault("stages", {})[name] = {
            "status": "complete",
            "input_fingerprint": stable_fingerprint(input_value),
            "artifacts": artifact_list,
            "artifact_hashes": artifact_hashes,
            "details": dict(details or {}),
            "completed_at": time.time(),
        }
        self.save()

    def reusable(self, name: str, *, input_value: Any) -> bool:
        state = self.stage(name)
        if state.get("status") != "complete":
            return False
        if state.get("input_fingerprint") != stable_fingerprint(input_value):
            return False
        artifacts = [Path(x) for x in state.get("artifacts") or []]
        hashes = dict(state.get("artifact_hashes") or {})
        for artifact in artifacts:
            if not artifact.is_file() or artifact.stat().st_size <= 0:
                return False
            expected = str(hashes.get(str(artifact)) or "")
            if expected and file_fingerprint(artifact) != expected:
                return False
        return True

    def _dependents(self, changed: set[str]) -> set[str]:
        affected: set[str] = set()
        progress = True
        while progress:
            progress = False
            for stage, deps in self.dependencies.items():
                if stage in changed or stage in affected:
                    continue
                if any(dep in changed or dep in affected for dep in deps):
                    affected.add(stage)
                    progress = True
        return affected

    def invalidate(self, changed_stages: Iterable[str], *, reason: str = "input_changed") -> list[str]:
        changed = {str(x) for x in changed_stages}
        affected = changed | self._dependents(changed)
        stages = self.data.setdefault("stages", {})
        invalidated: list[str] = []
        for name in sorted(affected):
            state = stages.get(name)
            if not isinstance(state, dict) or state.get("status") == "invalidated":
                continue
            state["status"] = "invalidated"
            state["invalidated_at"] = time.time()
            state["invalidation_reason"] = reason
            invalidated.append(name)
        if invalidated:
            self.save()
        return invalidated

    def invalidate_metadata_only(self) -> list[str]:
        # Metadata changes must never force translation, TTS, dubbing or master recreation.
        return self.invalidate(["metadata"], reason="metadata_changed")

    def invalidate_voice(self) -> list[str]:
        # Voice changes begin at voice_cast and flow only through voice-dependent outputs.
        return self.invalidate(["voice_cast"], reason="voice_changed")

    def resume_plan(self) -> list[str]:
        stages = self.data.get("stages") or {}
        ordered = list(self.dependencies)
        return [name for name in ordered if (stages.get(name) or {}).get("status") != "complete"]


    def invalidation_preview(self, changed_stages: Iterable[str]) -> list[str]:
        changed={str(x) for x in changed_stages}
        return sorted(changed | self._dependents(changed))

    def invalidate_translation_unit(self, unit_id: str) -> dict[str, Any]:
        return {"unit_id":str(unit_id),"unit_stages":["translation","tts","dubbing","audio_mix"],"aggregate_stages":["master_video","publication"],"preserved":["source","analysis","research","metadata"]}
