"""Materializa retomadas de mídia como plano, sem iniciar execução automaticamente."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from pathlib import Path
import hashlib, json, time

@dataclass(frozen=True)
class ResumePlan:
    project_id: str
    stage: str
    operation: str
    input_fingerprint: str
    next_action: str
    reason: str
    total_units: int

def materialize_resume_plan(*, project_id: str, stage: str, input_fingerprint: str,
                            total_units: int, active: bool = False) -> dict:
    """Return one deduplicated native plan; never acquires a lease or spawns a process."""
    if stage not in {"dubbing", "multilingual_media"}:
        raise ValueError("stage_not_media")
    if not project_id or not input_fingerprint or int(total_units) <= 0:
        raise ValueError("invalid_resume_identity")
    operation = "media.create_or_resume"
    key = hashlib.sha256(json.dumps({"project_id": project_id, "stage": stage,
                                     "operation": operation, "input_fingerprint": input_fingerprint},
                                    sort_keys=True).encode()).hexdigest()[:32]
    plan = ResumePlan(project_id, stage, operation, input_fingerprint,
                      "observe_native_progress" if active else "acquire_new_lease",
                      "native_media_active" if active else "resume_plan_materialized",
                      int(total_units))
    return {"work_id": key, **asdict(plan), "created_at": time.time(), "execution_started": False}
