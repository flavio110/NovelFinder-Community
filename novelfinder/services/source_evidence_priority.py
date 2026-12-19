"""Deterministic, read-only triage of hash-bound source disagreements.

Evidence determines the next verification action, never source approval.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any


def prioritize_source_evidence(
    source_rows: list[dict[str, Any]],
    multimodal: dict[str, Any],
    asr_diagnosis: dict[str, Any],
) -> dict[str, Any]:
    expected_hash=multimodal.get("source_sha256")
    if asr_diagnosis.get("source_sha256")!=expected_hash:
        raise ValueError("SOURCE_HASH_CONFLICT")
    if multimodal.get("source_approved") is not False:
        raise ValueError("VISUAL_REPORT_MUST_BE_UNAPPROVED")
    source_by_id={int(row["id"]):row for row in source_rows}
    report_rows=multimodal.get("results")
    if not isinstance(report_rows,list) or not report_rows:
        raise ValueError("VISUAL_ROWS_MISSING")
    asr_by_id={int(row["id"]):row for row in asr_diagnosis.get("rows") or []}
    if len(asr_by_id)!=len(asr_diagnosis.get("rows") or []):
        raise ValueError("ASR_DUPLICATE_IDS")
    output=[]
    seen=set()
    for row in report_rows:
        sid=row.get("id")
        if type(sid) is not int or sid not in source_by_id or sid in seen:
            raise ValueError("INVALID_OR_DUPLICATE_SOURCE_ID")
        seen.add(sid)
        statuses=row.get("visual_statuses")
        if type(statuses) is not list or not statuses:
            raise ValueError("VISUAL_STATUSES_MISSING")
        asr=asr_by_id.get(sid)
        if not asr:
            raise ValueError("ASR_DIAGNOSIS_MISSING")
        current=source_by_id[sid]
        if current.get("text")!=asr.get("source"):
            raise ValueError("SOURCE_TEXT_CHANGED")
        if "visual_disagreement" in statuses:
            category="ocr_audio_conflict"
            priority=1
            next_action="compare_complete_source_audio_with_frame_text_and_adjacent_dialogue"
        elif any(x in statuses for x in ("visual_partial","ocr_no_text")):
            category="incomplete_temporal_visual_evidence"
            priority=2
            next_action="sample_adjacent_timestamps_and_align_audio_boundaries"
        elif all(x=="visual_exact_source" for x in statuses):
            category="visual_text_matches_source"
            priority=3
            next_action="verify_audio_lineage_without_replacing_matching_source"
        else:
            raise ValueError("UNKNOWN_VISUAL_CLASSIFICATION")
        output.append({
            "id":sid,
            "priority":priority,
            "category":category,
            "next_action":next_action,
            "asr_candidate_count":len(asr.get("model_candidates") or []),
            "source_start":current["start"],
            "source_end":current["end"],
            "approved":False,
            "allow_source_rewrite":False,
            "allow_tts":False,
        })
    output.sort(key=lambda item:(item["priority"],item["id"]))
    return {
        "protocol":"source_evidence_priority_v1",
        "status":"investigation_only",
        "source_sha256":expected_hash,
        "media_sha256":multimodal.get("media_sha256"),
        "total_ids":len(output),
        "by_priority":{
            str(p):sum(row["priority"]==p for row in output) for p in (1,2,3)
        },
        "items":output,
        "machine_accepted":False,
        "automatic_quality_accepted":False,
        "automatic_dubbing_authorized":False,
        "production_modified":False,
    }
