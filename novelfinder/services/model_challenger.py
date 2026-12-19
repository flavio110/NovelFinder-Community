from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
import json
from typing import Any, Iterable

from novelfinder.services.safe_io import atomic_write_json


MODEL_CHALLENGER_VERSION = "1.0.0-hf2"


@dataclass(frozen=True)
class ModelScore:
    model: str
    quality: float
    latency: float
    failures: int = 0

    @property
    def utility(self) -> float:
        return max(0.0, self.quality) - min(1.0, self.latency / 120.0) * 0.15 - self.failures * 0.1


def best_model(scores: Iterable[ModelScore]) -> ModelScore | None:
    return max(scores, key=lambda score: (score.utility, score.quality), default=None)


class ModelChallenger:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, score: ModelScore, *, approved: bool = True) -> None:
        if not approved:
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {"version": MODEL_CHALLENGER_VERSION, "scores": []}
        payload.setdefault("scores", []).append({**asdict(score), "utility": score.utility})
        payload["scores"] = payload["scores"][-500:]
        atomic_write_json(self.path, payload)

    def report(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {"scores": []}
        return {"version": MODEL_CHALLENGER_VERSION, **payload}

