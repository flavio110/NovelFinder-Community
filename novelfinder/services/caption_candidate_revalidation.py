"""Independent, fail-closed audit of Chinese source edits against Portuguese.

A source-caption preview is NOT a translated artifact and cannot inherit
approval, dubbing permissions, timestamps or the old source fingerprint.
Pure report computation; no API calls, file writes or voice generation.
"""
from __future__ import annotations

from typing import Any

PROTOCOL = "caption_candidate_pt_revalidation_audit_v1"


def _by_id(rows: Any, *, kind: str, translated: bool = False) -> dict[int, dict]:
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"AUDIT_{kind}_ROWS_MISSING")
    result: dict[int, dict] = {}
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError(f"AUDIT_{kind}_ROW_INVALID")
        try:
            sid = int(item.get("source_segment_id") or item["id"]) if translated else int(item["id"])
        except (TypeError, KeyError, ValueError, OverflowError) as exc:
            raise ValueError(f"AUDIT_{kind}_ID_INVALID") from exc
        if sid <= 0 or sid in result:
            raise ValueError(f"AUDIT_{kind}_ID_DUPLICATE")
        result[sid] = item
    return result


def _triple(row: dict) -> dict:
    try:
        return {
            "text": str(row["text"]),
            "start": float(row["start"]),
            "end": float(row["end"]),
        }
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("AUDIT_SEGMENT_FIELDS_INVALID") from exc


def audit_pt_revalidation(
    *,
    source: dict,
    candidate: dict,
    portuguese: dict,
    changed: list[dict],
    project_id: str,
    source_sha256: str,
    candidate_sha256: str,
    translation_sha256: str,
    source_fingerprint: str,
    video_fingerprint: str,
) -> dict:
    """Prove precisely what changed and name mandatory translation reviews."""
    if not all(isinstance(x, dict) for x in (source, candidate, portuguese)):
        raise ValueError("AUDIT_INVALID_DOCUMENT")
    if (
        candidate.get("protocol") != "caption_source_candidate_preview_v1"
        or candidate.get("shadow_only") is not True
        or candidate.get("ready_for_automatic_application") is not False
        or candidate.get("full_dubbing_authorized") is not False
        or candidate.get("publication_authorized") is not False
        or candidate.get("project_id") != project_id
    ):
        raise ValueError("AUDIT_CANDIDATE_NOT_UNAPPROVED_SHADOW")
    if (
        str(portuguese.get("target_language") or "").casefold() != "pt-br"
        or portuguese.get("source_transcript_fingerprint") != source_fingerprint
        or not all(isinstance(s, str) and len(s) == 64 for s in (
            source_sha256, candidate_sha256, translation_sha256, source_fingerprint
        ))
        or not video_fingerprint
    ):
        raise ValueError("AUDIT_BASELINE_IDENTITY_INVALID")
    original_list = source.get("segments")
    candidate_list = candidate.get("segments")
    source_ids = _by_id(original_list, kind="ORIGINAL")
    new_ids = _by_id(candidate_list, kind="CANDIDATE")
    translated_ids = _by_id(portuguese.get("segments"), kind="PT", translated=True)
    if (list(source_ids) != list(new_ids)
            or set(source_ids) != set(translated_ids)):
        raise ValueError("AUDIT_MISSING_EXTRA_OR_REORDERED_IDS")
    if not isinstance(changed, list) or not changed:
        raise ValueError("AUDIT_NO_REVIEWED_CHANGES")
    changed_by_id: dict[int, dict] = {}
    for record in changed:
        if not isinstance(record, dict):
            raise ValueError("AUDIT_INVALID_CHANGE_RECORD")
        try:
            sid = int(record["id"])
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            raise ValueError("AUDIT_INVALID_CHANGE_ID") from exc
        if sid <= 0 or sid in changed_by_id or sid not in source_ids:
            raise ValueError("AUDIT_UNKNOWN_OR_DUPLICATE_CHANGE")
        if record.get("human_audio_text_and_timing_checked") is not True:
            raise ValueError("AUDIT_CORRECTION_NOT_HUMAN_CHECKED")
        changed_by_id[sid] = record
    if set(candidate.get("reviewed_corrected_ids") or ()) != set(changed_by_id):
        raise ValueError("AUDIT_CANDIDATE_CHANGE_LIST_MISMATCH")
    for sid, original in source_ids.items():
        new = new_ids[sid]
        translation = translated_ids[sid]
        if str(translation.get("text") or "") != str(original.get("text") or ""):
            raise ValueError(f"AUDIT_EXISTING_PT_SOURCE_MISMATCH_{sid}")
        old_triple, new_triple = _triple(original), _triple(new)
        if sid in changed_by_id:
            record = changed_by_id[sid]
            if (record.get("before") != old_triple
                    or record.get("after") != new_triple
                    or old_triple == new_triple):
                raise ValueError(f"AUDIT_UNRECORDED_OR_MISREPORTED_CHANGE_{sid}")
        elif original != new:
            raise ValueError(f"AUDIT_UNREVIEWED_CHANGE_{sid}")

    ids_in_order = list(source_ids)
    changed_order = [sid for sid in ids_in_order if sid in changed_by_id]
    context_ids = set(changed_order)
    for sid in changed_order:
        pos = ids_in_order.index(sid)
        context_ids.update(ids_in_order[max(0, pos - 2):min(len(ids_in_order), pos + 3)])
    affected = []
    for sid in changed_order:
        before = source_ids[sid]
        after = new_ids[sid]
        pt = translated_ids[sid]
        affected.append({
            "segment_id": sid,
            "previous_source": _triple(before),
            "proposed_source": _triple(after),
            "previous_pt_text_for_comparison_only": str(pt.get("translated_text") or ""),
            "previous_pt_status": str(pt.get("translation_status") or ""),
            "text_changed": str(before["text"]) != str(after["text"]),
            "timing_changed": (
                float(before["start"]) != float(after["start"])
                or float(before["end"]) != float(after["end"])
            ),
            "actions_required": [
                "retranslate_or_human_validate_against_corrected_chinese",
                "revalidate_voice_duration_and_subtitle_timing",
                "recompute_translation_content_fingerprint",
                "obtain_new_explicit_semantic_approval",
            ],
            "prior_approval_reusable": False,
        })
    return {
        "protocol": PROTOCOL,
        "project_id": project_id,
        "audit_state": "BLOCKED_PENDING_SOURCE_AND_PT_REVALIDATION",
        "source_sha256": source_sha256,
        "candidate_sha256": candidate_sha256,
        "baseline_translation_sha256": translation_sha256,
        "original_source_transcript_fingerprint": source_fingerprint,
        "candidate_source_transcript_fingerprint": None,
        "source_video_fingerprint": video_fingerprint,
        "original_source": str(source.get("source") or ""),
        "target_language": "pt-BR",
        "source_segment_count": len(source_ids),
        "baseline_pt_segment_count": len(translated_ids),
        "corrected_count": len(affected),
        "affected_pt_segments": affected,
        "required_pt_retranslation_ids": changed_order,
        "context_recheck_ids": [sid for sid in ids_in_order if sid in context_ids],
        "full_translation_quality_revalidation_required": True,
        "full_caption_timing_revalidation_required": True,
        "new_transcript_text_and_fingerprint_required": True,
        "old_translation_content_fingerprint_reusable": False,
        "old_semantic_approval_reusable": False,
        "old_dubbing_jobs_reusable": False,
        "automatic_translation_approved": False,
        "production_modified": False,
        "dubbing_authorized": False,
        "publication_authorized": False,
    }
