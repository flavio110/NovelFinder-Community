"""Read-only holdout regression readiness gate; never activates a candidate."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from novelfinder.services.safe_io import atomic_write_json
from novelfinder.services.study_reviewed_evaluation import compile_study_feedback


def assess_translation_candidate(root, *, min_reviewed=5, min_distinct_sources=5):
    base = Path(root).resolve()
    current = compile_study_feedback(base)
    blockers = []
    if current.get("state") != "complete":
        blockers.append("HUMAN_COMPARISONS_INCOMPLETE")
    if int(current.get("pending", 0)) > 0 or int(current.get("quarantined", 0)) > 0:
        blockers.append("PENDING_OR_INVALID_REVIEW_RECEIPTS")
    reviewed = int(current.get("reviewed", 0))
    if reviewed < max(5, int(min_reviewed)):
        blockers.append("INSUFFICIENT_REVIEWED_EXAMPLES")
    dataset_path = Path(current["output"]) if current.get("output") else None
    dataset = json.loads(dataset_path.read_text(encoding="utf-8")) if dataset_path and dataset_path.is_file() else {}
    entries = dataset.get("source_evidence", [])
    unique_sources = {str(row.get("source") or "") for row in entries if isinstance(row, dict)}
    if len(unique_sources) < max(5, int(min_distinct_sources)):
        blockers.append("INSUFFICIENT_DISTINCT_SOURCES")
    if any(not isinstance(row, dict) or row.get("semantically_certified") is not True for row in entries):
        blockers.append("SEMANTIC_GOLD_VALIDATION_MISSING")
    if not entries:
        blockers.append("NO_HUMAN_PREFERENCE_EVIDENCE")
    blockers.append("INDEPENDENT_MULTI_RUN_BENCHMARK_MISSING")
    # Future evaluation can remove blockers only after independent, versioned
    # evidence exists. A preference snapshot can never authorize promotion.
    root_report = base / "data/diagnostics/study_ab_holdout"
    identity = hashlib.sha256(
        (str(dataset.get("audit_sha256") or "") + "|" + str(dataset.get("reviewed")) +
         "|" + str(dataset.get("pending")) + "|" + str(dataset.get("quarantined"))).encode("utf-8")
    ).hexdigest()[:16]
    report = {
        "protocol": "translation_evaluation_readiness_v1",
        "state": "blocked", "eligible_for_promotion": False,
        "automatic_model_training": False, "production_modified": False,
        "reviewed": reviewed, "pending": int(current.get("pending", 0)),
        "quarantined": int(current.get("quarantined", 0)),
        "distinct_sources": len(unique_sources),
        "source_dataset": str(dataset_path) if dataset_path else None,
        "blockers": sorted(set(blockers)),
        "note": "Standalone diagnostic only; existing promotion engine unchanged.",
    }
    dest = root_report / f"translation_evaluation_readiness_{identity}.json"
    if dest.exists():
        old = json.loads(dest.read_text(encoding="utf-8"))
        if old != report:
            raise ValueError("READINESS_SNAPSHOT_CHANGED")
    else:
        atomic_write_json(dest, report)
    return {"state": report["state"], "output": str(dest), "blockers": report["blockers"],
            "promotion_allowed": False}


if __name__ == "__main__":
    print(json.dumps(assess_translation_candidate(Path(__file__).resolve().parents[2]), ensure_ascii=False))
