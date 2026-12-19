from __future__ import annotations

from pathlib import Path
from typing import Any
import hashlib
import json

from novelfinder.services.execution_semantics import WorkIR, ResourceEnvelope
from novelfinder.services.execution_truth_store import TruthStore


STAGE_ORDER = (
    "research_analysis",
    "visual_scene_analysis",
    "translation",
    "translation_quality",
    "dubbing",
    "multilingual_media",
    "final_validation",
    "learning",
    "publication",
)
TERMINAL = {"complete", "complete_with_warning", "skipped"}


def _fingerprint(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def compile_stage_work(*, run: dict[str, Any], stage: dict[str, Any], db_path: Path, controller_epoch: int) -> WorkIR:
    run_id = str(run.get("run_id") or stage.get("run_id") or "")
    video_id = str(run.get("video_id") or "")
    stage_name = str(stage.get("stage") or "")
    details = stage.get("details") if isinstance(stage.get("details"), dict) else {}
    if not details:
        raw = stage.get("details_json")
        if raw:
            try:
                details = json.loads(raw)
            except Exception:
                details = {"raw_details": str(raw)}
    source = {
        "run_id": run_id,
        "video_id": video_id,
        "stage": stage_name,
        "status": stage.get("status"),
        "details": details,
        "db": str(db_path),
    }
    work_id = TruthStore.stable_id("full_cycle", run_id, stage_name)
    return WorkIR(
        work_id=work_id,
        run_id=run_id,
        stage=stage_name,
        goal=f"complete full-cycle stage {stage_name} for {video_id or run_id}",
        observed_state="pending",
        committed_state="none",
        next_action="emit_native_create_or_resume",
        controller_epoch=int(controller_epoch),
        input_fingerprint=_fingerprint(source),
        effects=["DISK_WRITE", "PROCESS_WAKE"],
        resource=ResourceEnvelope(cpu_fraction=0.01, ram_mib=32, disk_mib=1, estimated_seconds=1),
        metadata={"source": source, "video_id": video_id, "full_cycle_db": str(db_path)},
    )
