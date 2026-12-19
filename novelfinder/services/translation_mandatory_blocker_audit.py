"""Consultative-vs-mandatory source-bound triage, without side effects.

Does NOT alter the existing queue or decide machine approval. Source recovery,
explicit deterministic rejection and needs-review remain mandatory. Judge-only
findings are advisory per current AGENTS.md. Inconsistent counts fail closed.
"""
from __future__ import annotations
from typing import Any


def audit_blocker_partition(doc: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise ValueError("DOCUMENT_NOT_MAPPING")
    rows=doc.get("segments")
    if not isinstance(rows, list) or not rows:
        raise ValueError("SEGMENTS_NOT_LIST")
    by_id: dict[int,dict[str,Any]]={}
    for index,row in enumerate(rows):
        if not isinstance(row,dict):
            raise ValueError(f"SEGMENT_NOT_MAPPING:{index}")
        sid=row.get("id")
        if type(sid) is not int or sid<=0:
            raise ValueError(f"SEGMENT_ID_INVALID:{index}")
        if sid in by_id:
            raise ValueError(f"DUPLICATE_ID:{sid}")
        by_id[sid]=row
    if type(doc.get("segment_count")) is not int or doc["segment_count"]!=len(rows):
        raise ValueError("SEGMENT_COUNT_MISMATCH")
    diagnostics=doc.get("translation_diagnostics")
    if not isinstance(diagnostics,dict):
        raise ValueError("DIAGNOSTICS_MISSING")
    explicit=doc.get("blocking_ids") or []
    source=diagnostics.get("source_recovery_remaining_ids") or []
    if not isinstance(explicit,list) or not isinstance(source,list):
        raise ValueError("BLOCKER_ID_LIST_INVALID")
    if any(type(x) is not int for x in [*explicit,*source]):
        raise ValueError("BLOCKER_ID_NOT_INT")
    hard=set(explicit)|set(source)
    hard|={sid for sid,row in by_id.items()
           if row.get("acceptance_status")=="rejected"
           or row.get("translation_status")=="needs_review"}
    if hard-set(by_id):
        raise ValueError("BLOCKER_REFERENCES_MISSING_SEGMENT")
    judge={sid for sid,row in by_id.items()
           if row.get("semantic_judge_status")=="rejected"}
    advisory_only=judge-hard
    declared=doc.get("blocking_review_count")
    repair=doc.get("repair_segment_count")
    if type(declared) is not int or declared<0:
        raise ValueError("DECLARED_BLOCKER_COUNT_INVALID")
    if type(repair) is not int or repair<0:
        raise ValueError("DECLARED_REPAIR_COUNT_INVALID")
    mismatch=(declared!=len(hard) or repair!=len(hard))
    return {
        "protocol":"nppe-judge-advisory-audit-v1",
        "rows":len(rows),
        "declared_blocking_count":declared,
        "declared_repair_count":repair,
        "mandatory_blocker_count":len(hard),
        "judge_rejected_count":len(judge),
        "judge_only_advisory_count":len(advisory_only),
        "source_unresolved_count":len(set(source)),
        "declared_counts_match_explicit_blockers":not mismatch,
        "mandatory_blocker_ids":sorted(hard),
        "judge_only_advisory_ids":sorted(advisory_only),
        "can_approve_translation":False,
        "can_authorize_tts":False,
        "production_modified":False,
        "source_evidence_authenticated":False,
        "warning":"Classification only. Re-run current source and deterministic gates.",
    }
