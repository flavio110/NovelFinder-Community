"""Build an isolated and source-bound repair queue without modifying translation."""
from __future__ import annotations
from novelfinder.core.config import derive_project_root
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

def _queue_entry(item, src, *, context_before="", context_after=""):
    sid=int(item["segment_id"])
    noisy_ids={544,603,767}
    review_ids={59,224,270,2368,2812}
    category=("verify_source_asr_or_ocr" if sid in noisy_ids
              else "semantic_context_check" if sid in review_ids
              else "translate_targeted")
    return {
        "segment_id":sid,
        "category":category,
        "source":src.get("text",""),
        "current_translation":src.get("translated_text",""),
        "issues":list(item.get("issues") or []),
        "context_before":item.get("before", context_before),
        "context_after":item.get("after", context_after),
        "suggested_translation":None,
        "approval_status":"human_review_required",
        "applied":False
    }


def build_repair_queue(triage_path, translation_path, output_path):
    triage_path=Path(triage_path)
    translation_path=Path(translation_path)
    output_path=Path(output_path)
    if output_path.resolve()==translation_path.resolve():
        raise ValueError("OUTPUT_MUST_BE_ISOLATED")
    raw=translation_path.read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    doc=json.loads(raw.decode("utf-8-sig"))
    segments=doc["segments"]
    by_id={int(row["id"]):row for row in segments}
    if len(by_id)!=len(segments):
        raise ValueError("DUPLICATE_SEGMENT_IDS")
    data=json.loads(triage_path.read_text(encoding="utf-8"))
    entries=list(data.get("entries") or [])
    triage_ids={int(item["segment_id"]) for item in entries}
    if doc.get("blocking_ids") is not None:
        blockers={int(i) for i in doc["blocking_ids"]}
        if blockers != triage_ids:
            raise ValueError("STALE_TRIAGE_OR_BLOCKERS")
    else:
        blockers=set(triage_ids)
    ordered=[int(row["id"]) for row in segments]
    queue=[]
    for item in entries:
        sid=int(item["segment_id"])
        src=by_id.get(sid)
        if src is None:
            raise ValueError("BLOCKER_SEGMENT_MISSING")
        status=src.get("translation_status")
        if status is not None and status!="needs_review":
            raise ValueError("CHANGED_SEGMENT_STATUS")
        index=ordered.index(sid)
        queue.append(_queue_entry(
            item, src,
            context_before=by_id[ordered[index-1]].get("text","") if index>0 else "",
            context_after=by_id[ordered[index+1]].get("text","") if index+1<len(ordered) else "",
        ))
    # The source must be byte-identical to what was hashed before any
    # output is published; a mutation/deletion during entry building
    # fails closed with no queue file.
    if hashlib.sha256(translation_path.read_bytes()).hexdigest()!=digest:
        raise RuntimeError("SOURCE_CHANGED_WHILE_GENERATING_QUEUE")
    result={
        "protocol":"novelfinder_selective_translation_repair_queue_v1",
        "created_at_utc":datetime.now(timezone.utc).isoformat(),
        "source_translation":str(translation_path.resolve()),
        "source_sha256":digest,
        "source_content_fingerprint":doc.get("translation_content_fingerprint"),
        "source_segment_count":len(segments),
        "already_translated_preserved":len(segments)-len(blockers),
        "blocker_count":len(blockers),
        "category_counts":dict(Counter(x["category"] for x in queue)),
        "no_translation_modified":True,
        "no_dubbing_authorized":True,
        "no_publication_authorized":True,
        "automatic_validation_required":True,
        "queue":queue,
    }
    output_path.parent.mkdir(parents=True,exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_json
    atomic_write_json(output_path,result,indent=2)
    if hashlib.sha256(translation_path.read_bytes()).hexdigest()!=digest:
        raise RuntimeError("SOURCE_CHANGED_WHILE_GENERATING_QUEUE")
    return result

def build_repair_queue_from_translation(translation_path, output_path, *, policy_version=None):
    """Derive the repair queue from the translation document itself.

    Blockers are the document's ``blocking_ids`` when present, otherwise the
    rejected / needs-review segments. The source file is never modified.
    """
    translation_path = Path(translation_path)
    output_path = Path(output_path)
    if output_path.resolve() == translation_path.resolve():
        raise ValueError("OUTPUT_MUST_BE_ISOLATED")
    raw = translation_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    doc = json.loads(raw.decode("utf-8-sig"))
    segments = doc["segments"]
    by_id = {int(row["id"]): row for row in segments}
    if len(by_id) != len(segments):
        raise ValueError("DUPLICATE_SEGMENT_IDS")
    if doc.get("blocking_ids") is not None:
        blocker_ids = [int(i) for i in doc["blocking_ids"]]
    else:
        blocker_ids = [
            int(row["id"]) for row in segments
            if str(row.get("acceptance_status") or "") == "rejected"
            or str(row.get("translation_status") or "") == "needs_review"
        ]
    ordered = [int(row["id"]) for row in segments]
    queue = []
    for sid in blocker_ids:
        src = by_id.get(sid)
        if src is None:
            raise ValueError("BLOCKER_SEGMENT_MISSING")
        issues = [str(i) for i in (src.get("quality_issues") or [])]
        if any("source_unresolved" in i or "source_recovery" in i for i in issues):
            category = "verify_source_asr_or_ocr"
        elif issues and all("semantic_judge" in i for i in issues):
            category = "rejudge_current_candidate"
        else:
            category = "translate_targeted"
        index = ordered.index(sid)
        queue.append({
            "segment_id": sid,
            "category": category,
            "source": src.get("text", ""),
            "current_translation": src.get("translated_text", ""),
            "issues": issues,
            "context_before": by_id[ordered[index - 1]].get("text", "") if index > 0 else "",
            "context_after": (
                by_id[ordered[index + 1]].get("text", "")
                if index + 1 < len(ordered) else ""
            ),
            "suggested_translation": None,
            "approval_status": "human_review_required",
            "applied": False,
            "required_policy_version": str(policy_version or "default"),
        })
    result = {
        "protocol": "novelfinder_selective_translation_repair_queue_v1",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_translation": str(translation_path.resolve()),
        "source_sha256": digest,
        "source_content_fingerprint": doc.get("translation_content_fingerprint"),
        "source_segment_count": len(segments),
        "already_translated_preserved": len(segments) - len(queue),
        "blocker_count": len(queue),
        "category_counts": dict(Counter(x["category"] for x in queue)),
        "no_translation_modified": True,
        "no_dubbing_authorized": True,
        "no_publication_authorized": True,
        "automatic_validation_required": True,
        "queue": queue,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_json
    atomic_write_json(output_path, result, indent=2)
    if hashlib.sha256(translation_path.read_bytes()).hexdigest() != digest:
        raise RuntimeError("SOURCE_CHANGED_WHILE_GENERATING_QUEUE")
    return result


if __name__=="__main__":
    root= derive_project_root()
    triage=root/"data/learning/translation_blocker_triage_E522fT8qqkM.json"
    path=Path(json.loads(triage.read_text(encoding="utf-8"))["translation_json"])
    output=root/"data/learning/translation_repair_queue_E522fT8qqkM.json"
    summary=build_repair_queue(triage,path,output)
    print("QUEUE_FILE",output)
    print("CATEGORIES",summary["category_counts"])
    print("SOURCE_HASH",summary["source_sha256"])
    print("SAFE",summary["no_translation_modified"],summary["no_dubbing_authorized"])
