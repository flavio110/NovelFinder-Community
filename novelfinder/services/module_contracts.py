from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
import time
from typing import Any, Mapping

FOUNDATION_VERSION = "1.1-foundation-1"


class ModuleStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    FAILED = "failed"
    PAUSED = "paused"
    SKIPPED = "skipped"


@dataclass(slots=True)
class ModuleResult:
    module: str
    status: ModuleStatus
    reusable: bool = False
    artifact_paths: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def finish(self, status: ModuleStatus = ModuleStatus.COMPLETE) -> "ModuleResult":
        self.status = status
        self.finished_at = time.time()
        return self

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data


def normalized_result(module: str, value: Any) -> ModuleResult:
    if isinstance(value, ModuleResult):
        return value
    if isinstance(value, Mapping):
        raw_status = str(value.get("status") or "complete")
        try:
            status = ModuleStatus(raw_status)
        except ValueError:
            status = ModuleStatus.COMPLETE
        return ModuleResult(
            module=module,
            status=status,
            reusable=bool(value.get("reusable", False)),
            artifact_paths=[str(x) for x in value.get("artifact_paths") or []],
            metrics={str(k): float(v) for k, v in (value.get("metrics") or {}).items()},
            details=dict(value.get("details") or {}),
            error=str(value.get("error") or ""),
        )
    return ModuleResult(module=module, status=ModuleStatus.COMPLETE, details={"value": value})
