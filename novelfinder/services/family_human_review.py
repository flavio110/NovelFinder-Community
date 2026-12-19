from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json


REQUIRED_CONFIRMATIONS = frozenset({"original_assets_reviewed", "metadata_reviewed", "provenance_reviewed"})


def review_input_fingerprint(plan: dict[str, Any] | None, brief: dict[str, Any] | None, asset_evidence: dict[str, Any] | None) -> str:
    """Fingerprint the exact local package a person is about to review."""
    evidence = dict(asset_evidence or {})
    payload = {
        "plan": dict(plan or {}),
        "brief": dict(brief or {}),
        "asset_evidence": {
            "family": str(evidence.get("family") or ""),
            "assets": list(evidence.get("assets") or []),
        },
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_family_human_review(record: dict[str, Any] | None, *, expected_input_fingerprint: str = "") -> dict[str, Any]:
    """Validate an explicit human sign-off record; never authorizes publication."""
    record = dict(record or {})
    reviewer = " ".join(str(record.get("reviewer") or "").split())
    confirmations = record.get("confirmations") if isinstance(record.get("confirmations"), dict) else {}
    completed = {key for key in REQUIRED_CONFIRMATIONS if confirmations.get(key) is True}
    missing = sorted(REQUIRED_CONFIRMATIONS - completed)
    recorded_fingerprint = str(record.get("reviewed_inputs_fingerprint") or "")
    fingerprint_present = len(recorded_fingerprint) == 64 and all(char in "0123456789abcdef" for char in recorded_fingerprint.casefold())
    fingerprint_matches = fingerprint_present and (not expected_input_fingerprint or recorded_fingerprint == expected_input_fingerprint)
    return {
        "valid": bool(reviewer) and not missing and fingerprint_matches,
        "reviewer": reviewer,
        "missing_confirmations": missing,
        "fingerprint_matches": fingerprint_matches,
        "publication_allowed": False,
        "boundary": "Human sign-off records a local review only; platform authorization and publication remain separate actions.",
    }


def write_family_human_review(root: Path | str, family: str, reviewer: str, confirmations: dict[str, bool], *, reviewed_inputs_fingerprint: str) -> tuple[Path, dict[str, Any]]:
    record = {
        "family": str(family or "").strip(),
        "reviewer": " ".join(str(reviewer or "").split()),
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "confirmations": {key: bool(confirmations.get(key)) for key in REQUIRED_CONFIRMATIONS},
        "reviewed_inputs_fingerprint": str(reviewed_inputs_fingerprint or ""),
    }
    verdict = validate_family_human_review(record)
    if not verdict["valid"]:
        raise ValueError("HUMAN_REVIEW_INCOMPLETE:" + ",".join(verdict["missing_confirmations"] or ["reviewer"]))
    safe_name = "".join(char if char.isalnum() else "_" for char in record["family"]).strip("_") or "unknown_family"
    target = Path(root) / "data" / "youtube_claim_monitor" / "family_human_reviews" / f"{safe_name}.json"
    payload = {**record, "validation": verdict, "boundary": verdict["boundary"]}
    atomic_write_json(target, payload)
    return target, payload
