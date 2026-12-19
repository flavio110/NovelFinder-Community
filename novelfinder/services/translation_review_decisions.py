"""Persist human decisions about locally proposed translations without modifying media."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

from novelfinder.services.safe_io import atomic_write_json


def record_decision(*, translation_path: str | Path, proposal_path: str | Path,
                    decision_path: str | Path, decision: str,
                    expected_translation_hash: str) -> dict:
    if decision not in {"approved_for_manual_edit", "rejected"}:
        raise ValueError("INVALID_DECISION")
    source = Path(translation_path)
    proposal = Path(proposal_path)
    record = json.loads(proposal.read_text(encoding="utf-8-sig"))
    if record.get("human_approved") is True or record.get("automatic_application") is True:
        raise ValueError("UNSAFE_PROPOSAL")
    proposal_segment = record.get("segment_id")
    if not isinstance(proposal_segment, int):
        raise ValueError("MISSING_SEGMENT_ID")
    actual_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    if actual_hash != str(expected_translation_hash or ""):
        raise ValueError("TRANSLATION_HASH_CHANGED")
    data = json.loads(source.read_text(encoding="utf-8-sig"))
    rows = data.get("segments") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not any(isinstance(row, dict) and row.get("id") == proposal_segment for row in rows):
        raise ValueError("SEGMENT_NOT_FOUND")
    recorded = {"decision": decision, "segment_id": proposal_segment,
                "translation_sha256": actual_hash, "proposal_path": str(proposal),
                "applied": False, "dubbing_authorized": False}
    dest = Path(decision_path)
    if dest.resolve() == source.resolve() or dest.resolve() == proposal.resolve():
        raise ValueError("DECISION_DESTINATION_COLLISION")
    atomic_write_json(dest, recorded, indent=2)
    return recorded
