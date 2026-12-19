"""Read-only source-recovery report versus translation artifact lineage diagnostics.

This module NEVER grants machine acceptance or writes to production data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def _integer_id_set(values: Any) -> set[int] | None:
    if not isinstance(values, list):
        return None
    result: set[int] = set()
    for value in values:
        if type(value) is not int or value <= 0 or value in result:
            return None
        result.add(value)
    return result


def inspect_recovery_lineage(
    report: Any,
    artifact: Any,
    *,
    report_sha256: str = "",
) -> dict[str, Any]:
    """Compare pending sets; matching sets alone never authenticate ASR evidence."""
    result: dict[str, Any] = {
        "status": "UNKNOWN",
        "machine_accepted": False,
        "publication_authorized": False,
        "report_bound": False,
        "report_unresolved_count": None,
        "artifact_remaining_count": None,
    }
    if not isinstance(report, dict) or not isinstance(artifact, dict):
        result["status"] = "INVALID_DOCUMENT"
        return result
    plan = report.get("plan")
    diagnostics = artifact.get("translation_diagnostics")
    if not isinstance(plan, dict) or not isinstance(diagnostics, dict):
        result["status"] = "MISSING_LINEAGE_FIELDS"
        return result
    original = _integer_id_set(plan.get("unresolved_ids"))
    remaining = _integer_id_set(diagnostics.get("source_recovery_remaining_ids"))
    if original is None or remaining is None:
        result["status"] = "INVALID_OR_MISSING_PENDING_IDS"
        return result
    result["report_unresolved_count"] = len(original)
    result["artifact_remaining_count"] = len(remaining)
    result["missing_from_artifact"] = sorted(original - remaining)
    result["added_in_artifact"] = sorted(remaining - original)
    reported_digest = artifact.get("source_recovery_report_sha256")
    if reported_digest is not None:
        digest = str(reported_digest).lower()
        if not (len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)):
            result["status"] = "INVALID_REPORT_DIGEST"
            return result
        if not report_sha256 or digest != report_sha256.lower():
            result["status"] = "REPORT_HASH_MISMATCH"
            return result
        result["report_bound"] = True
    if original != remaining:
        result["status"] = (
            "BOUND_REPORT_UNEXPLAINED_PENDING_TRANSITION" if result["report_bound"]
            else "UNBOUND_PRIOR_REPORT_WITH_UNRESOLVED_MISMATCH"
        )
    elif result["report_bound"]:
        result["status"] = "BOUND_REPORT_SAME_PENDING_SET"
    else:
        result["status"] = "UNBOUND_REPORT_SAME_PENDING_SET"
    return result


def inspect_lineage_files(translation: Path, report: Path) -> dict[str, Any]:
    """Read two existing JSON files without modifying either."""
    raw = report.read_bytes()
    return inspect_recovery_lineage(
        json.loads(raw.decode("utf-8-sig")),
        json.loads(translation.read_text(encoding="utf-8-sig")),
        report_sha256=hashlib.sha256(raw).hexdigest(),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit pending-source lineage, read-only")
    parser.add_argument("--translation", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect_lineage_files(args.translation, args.report), indent=2))


if __name__ == "__main__":
    main()
