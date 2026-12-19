from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-stable-gate-truth-release-review-r1"
QUAL_REPORT = Path("data") / "diagnostics" / "stable_101_rc_qualification.json"
WIN_REPORT = Path("data") / "diagnostics" / "stable_101_windows_certification.json"
E2E_REPORT = Path("data") / "diagnostics" / "stable_101_end_to_end_gate.json"
EVIDENCE_REPORT = Path("data") / "diagnostics" / "stable_101_rc_release_review.json"
CHECKLIST_REPORT = Path("data") / "diagnostics" / "stable_101_rc_release_checklist.txt"

REQUIRED_CRITERIA = (
    "windows_runtime",
    "installer_consecutive_passes",
    "handle_release_real_run",
    "portuguese_gold_corpus",
    "english_gold_corpus",
    "acoustic_voice_distinctness",
    "selective_resume_real",
    "end_to_end_gate_rc",
    "end_to_end_gate_stable",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".nf13tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _criterion_passed(criteria: dict[str, Any], name: str) -> bool:
    value = criteria.get(name)
    if isinstance(value, dict):
        if "passed" in value:
            return bool(value.get("passed"))
        status = str(value.get("status") or value.get("readiness") or "").strip().upper()
        return status in {"PASS", "FUNCTIONAL", "OK", "READY", "STABLE_READY"}
    if isinstance(value, bool):
        return value
    return str(value or "").strip().upper() in {"PASS", "FUNCTIONAL", "OK", "READY", "STABLE_READY"}


def _evidence_hashes(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for rel in (QUAL_REPORT, WIN_REPORT, E2E_REPORT):
        path = root / rel
        if path.is_file():
            result[str(rel).replace("\\", "/")] = _sha256(path)
    return result


def review(root: str | Path) -> dict[str, Any]:
    root_path = Path(root).resolve()
    qualification = _read_json(root_path / QUAL_REPORT)
    windows = _read_json(root_path / WIN_REPORT)
    e2e = _read_json(root_path / E2E_REPORT)

    qual_state = str(qualification.get("qualification") or "MISSING").strip().upper()
    win_state = str(windows.get("certification_status") or "MISSING").strip().upper()
    criteria = windows.get("criteria") if isinstance(windows.get("criteria"), dict) else {}

    checks: dict[str, dict[str, Any]] = {}
    for name in REQUIRED_CRITERIA:
        passed = _criterion_passed(criteria, name)
        checks[name] = {"passed": passed, "source": "stable_101_windows_certification.json"}

    missing = [name for name in REQUIRED_CRITERIA if not checks[name]["passed"]]
    hard_failed = [str(x) for x in (windows.get("failed") or [])]
    pending = [str(x) for x in (windows.get("pending") or [])]

    qualification_ok = qual_state == "RC_QUALIFIED_FOR_RELEASE_REVIEW"
    windows_ok = win_state == "PASS" and windows.get("stable_candidate_ready") is True
    e2e_gate = e2e.get("gate") if isinstance(e2e.get("gate"), dict) else {}
    e2e_state = str(
        e2e.get("status") or e2e.get("gate_status") or e2e_gate.get("status") or ""
    ).strip().upper()
    e2e_ready_for_stable = bool(
        e2e.get("stable_label_allowed") is True
        or e2e_gate.get("ready_for_stable") is True
        or e2e_state in {"PASS", "STABLE_READY"}
    )
    e2e_ok = e2e_ready_for_stable and checks["end_to_end_gate_stable"]["passed"]

    technical_ready = qualification_ok and windows_ok and e2e_ok and not missing and not hard_failed and not pending
    if hard_failed:
        state = "BLOCKED"
    elif technical_ready:
        state = "READY_FOR_HUMAN_RELEASE_REVIEW"
    else:
        state = "PENDING_EVIDENCE"

    hashes = _evidence_hashes(root_path)
    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "release_review_state": state,
        "technical_ready": technical_ready,
        "qualification_state": qual_state,
        "windows_certification": win_state,
        "end_to_end_state": e2e_state or "MISSING",
        "criteria": checks,
        "missing": missing,
        "failed": hard_failed,
        "pending": pending,
        "evidence_sha256": hashes,
        "promotion_guard": {
            "automatic_stable_promotion": 0,
            "stable_label_allowed_by_this_pack": False,
            "human_release_review_required": True,
            "evidence_snapshot_required": True,
        },
        "safety": {
            "downloads": 0,
            "uploads": 0,
            "model_changes": 0,
            "token_changes": 0,
            "project_mutations": 0,
        },
    }
    _atomic_json(root_path / EVIDENCE_REPORT, report)

    lines = [
        "NovelFinder 1.0.1 RC1 - Release Review Checklist",
        "=" * 54,
        f"RELEASE_REVIEW_STATE={state}",
        f"TECHNICAL_READY={'SIM' if technical_ready else 'NAO'}",
        f"QUALIFICATION={qual_state}",
        f"WINDOWS_CERTIFICATION={win_state}",
        f"END_TO_END={e2e_state or 'MISSING'}",
        f"FAILED={','.join(hard_failed) if hard_failed else 'nenhum'}",
        f"PENDING={','.join(pending) if pending else 'nenhum'}",
        f"MISSING={','.join(missing) if missing else 'nenhum'}",
        "",
        "CRITERIOS",
    ]
    for name in REQUIRED_CRITERIA:
        lines.append(f"[{'PASS' if checks[name]['passed'] else 'PENDING'}] {name}")
    lines += [
        "",
        "POLITICA_DE_PROMOCAO",
        "AUTO_STABLE_PROMOTION=0",
        "HUMAN_RELEASE_REVIEW_REQUIRED=1",
        "STABLE_LABEL_ALLOWED_BY_THIS_PACK=0",
        "DOWNLOADS=0",
        "UPLOADS=0",
    ]
    _atomic_text(root_path / CHECKLIST_REPORT, "\n".join(lines) + "\n")
    return report


def promotion_decision(root: str | Path, *, human_approved: bool = False) -> dict[str, Any]:
    """Return a decision only. This function never edits the product version or manifest."""
    report = review(root)
    technical = bool(report.get("technical_ready"))
    if not technical:
        decision = "DENY_TECHNICAL_BLOCKERS"
    elif not human_approved:
        decision = "DENY_HUMAN_REVIEW_REQUIRED"
    else:
        decision = "ELIGIBLE_FOR_SEPARATE_PROMOTION_PACKAGE"
    return {
        "decision": decision,
        "technical_ready": technical,
        "human_approved": bool(human_approved),
        "manifest_changed": False,
        "version_changed": False,
        "automatic_stable_promotion": 0,
    }
