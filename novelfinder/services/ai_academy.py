from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
from typing import Any


AI_ACADEMY_VERSION = "1.0.0-hf2"


def lesson_fingerprint(kind: str, input_value: str, output_value: str) -> str:
    value = "\n".join((str(kind), str(input_value), str(output_value)))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AIAcademy:
    """Stores only approved compact lessons; it never trains automatically."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record_verified_lesson(
        self,
        *,
        kind: str,
        input_value: str,
        output_value: str,
        approved: bool,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        if not approved or not str(input_value).strip() or not str(output_value).strip():
            return False
        payload = {
            "version": AI_ACADEMY_VERSION,
            "fingerprint": lesson_fingerprint(kind, input_value, output_value),
            "created_at": time.time(),
            "kind": str(kind)[:80],
            "input": str(input_value)[:8000],
            "output": str(output_value)[:8000],
            "metadata": dict(metadata or {}),
            "approved": True,
        }
        existing = self.path.read_text(encoding="utf-8").splitlines() if self.path.is_file() else []
        if any(payload["fingerprint"] in line for line in existing[-5000:]):
            return False
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return True

    def summary(self) -> dict[str, Any]:
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.is_file() else []
        return {"version": AI_ACADEMY_VERSION, "verified_lessons": len(lines), "path": str(self.path)}

