from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any
import zipfile

VERSION = "1.0.1-stable-gate-truth-promotion-guard-r1"
RELEASE_REVIEW = Path("data") / "diagnostics" / "stable_101_rc_release_review.json"
RELEASE_CHECKLIST = Path("data") / "diagnostics" / "stable_101_rc_release_checklist.txt"
QUAL_REPORT = Path("data") / "diagnostics" / "stable_101_rc_qualification.json"
WIN_REPORT = Path("data") / "diagnostics" / "stable_101_windows_certification.json"
E2E_REPORT = Path("data") / "diagnostics" / "stable_101_end_to_end_gate.json"
HUMAN_APPROVAL = Path("data") / "diagnostics" / "stable_101_human_release_approval.json"
SEAL_REPORT = Path("data") / "diagnostics" / "stable_101_final_evidence_seal.json"
PROMOTION_PLAN = Path("data") / "diagnostics" / "stable_101_promotion_plan.txt"
EVIDENCE_BUNDLE = Path("data") / "diagnostics" / "NovelFinder_1_0_1_STABLE_PROMOTION_EVIDENCE.zip"

SOURCE_REPORTS = (QUAL_REPORT, WIN_REPORT, E2E_REPORT)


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
    tmp = path.with_suffix(path.suffix + ".nf14tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _normalize_rel(value: str) -> str:
    return value.replace("\\", "/").strip("/")


def _expected_hashes(review: dict[str, Any]) -> dict[str, str]:
    raw = review.get("evidence_sha256")
    if not isinstance(raw, dict):
        return {}
    return {_normalize_rel(str(k)): str(v).lower() for k, v in raw.items() if str(v).strip()}


def _verify_snapshot(root: Path, review: dict[str, Any]) -> tuple[bool, list[str], dict[str, str]]:
    expected = _expected_hashes(review)
    problems: list[str] = []
    current: dict[str, str] = {}
    for rel in SOURCE_REPORTS:
        key = _normalize_rel(str(rel))
        path = root / rel
        if not path.is_file():
            problems.append("missing:" + key)
            continue
        digest = _sha256(path)
        current[key] = digest
        wanted = expected.get(key)
        if not wanted:
            problems.append("snapshot_missing_hash:" + key)
        elif wanted != digest:
            problems.append("snapshot_changed:" + key)
    return not problems, problems, current


def technical_evaluation(root: str | Path) -> dict[str, Any]:
    root_path = Path(root).resolve()
    review_path = root_path / RELEASE_REVIEW
    review = _read_json(review_path)
    state = str(review.get("release_review_state") or "MISSING").strip().upper()
    technical_ready = bool(review.get("technical_ready")) and state == "READY_FOR_HUMAN_RELEASE_REVIEW"
    semantic_problems: list[str] = []
    windows = _read_json(root_path / WIN_REPORT)
    e2e = _read_json(root_path / E2E_REPORT)
    e2e_gate = e2e.get("gate") if isinstance(e2e.get("gate"), dict) else {}
    e2e_state = str(e2e.get("status") or e2e_gate.get("status") or "").strip().upper()
    if windows.get("certification_status") != "PASS":
        semantic_problems.append("windows_certification_not_pass")
    if windows.get("stable_candidate_ready") is not True:
        semantic_problems.append("windows_stable_candidate_not_ready")
    if not (
        e2e.get("stable_label_allowed") is True
        or e2e_gate.get("ready_for_stable") is True
        or e2e_state in {"PASS", "STABLE_READY"}
    ):
        semantic_problems.append("end_to_end_not_ready_for_stable")
    if semantic_problems:
        technical_ready = False
    snapshot_ok, snapshot_problems, current_hashes = _verify_snapshot(root_path, review) if review else (False, ["release_review_missing"], {})
    review_hash = _sha256(review_path) if review_path.is_file() else ""
    eligible = technical_ready and snapshot_ok and not semantic_problems
    return {
        "version": VERSION,
        "checked_at_utc": _now(),
        "release_review_state": state,
        "technical_ready": technical_ready,
        "evidence_snapshot_intact": snapshot_ok,
        "snapshot_problems": snapshot_problems,
        "semantic_problems": semantic_problems,
        "current_evidence_sha256": current_hashes,
        "release_review_sha256": review_hash,
        "eligible_for_human_approval": eligible,
        "stable_promoted": False,
        "manifest_changed": False,
        "version_changed": False,
    }


def record_human_approval(root: str | Path, *, confirmed: bool) -> dict[str, Any]:
    root_path = Path(root).resolve()
    technical = technical_evaluation(root_path)
    if not confirmed:
        return {"recorded": False, "reason": "explicit_confirmation_required", "technical": technical}
    if not technical.get("eligible_for_human_approval"):
        return {"recorded": False, "reason": "technical_or_snapshot_gate_not_ready", "technical": technical}
    approval = {
        "version": VERSION,
        "approved": True,
        "reviewer_confirmed": True,
        "target": "NovelFinder 1.0.1 Stable",
        "approved_at_utc": _now(),
        "release_review_sha256": technical["release_review_sha256"],
        "evidence_sha256": technical["current_evidence_sha256"],
        "statement": "Revisao humana registrada. Isto nao promove a aplicacao nem altera o manifesto.",
        "automatic_stable_promotion": 0,
    }
    _atomic_json(root_path / HUMAN_APPROVAL, approval)
    return {"recorded": True, "approval": approval}


def _verify_approval(root: Path, technical: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    approval = _read_json(root / HUMAN_APPROVAL)
    problems: list[str] = []
    if not approval:
        return False, ["human_approval_missing"], {}
    if approval.get("approved") is not True or approval.get("reviewer_confirmed") is not True:
        problems.append("human_approval_not_confirmed")
    if str(approval.get("target") or "") != "NovelFinder 1.0.1 Stable":
        problems.append("human_approval_wrong_target")
    if str(approval.get("release_review_sha256") or "").lower() != str(technical.get("release_review_sha256") or "").lower():
        problems.append("release_review_changed_after_human_approval")
    approved_hashes = approval.get("evidence_sha256") if isinstance(approval.get("evidence_sha256"), dict) else {}
    if approved_hashes != technical.get("current_evidence_sha256"):
        problems.append("evidence_changed_after_human_approval")
    return not problems, problems, approval


def promotion_authorization(root: str | Path, *, write_bundle: bool = False) -> dict[str, Any]:
    root_path = Path(root).resolve()
    technical = technical_evaluation(root_path)
    approval_ok, approval_problems, approval = _verify_approval(root_path, technical)
    authorized = bool(technical.get("eligible_for_human_approval")) and approval_ok
    if not technical.get("eligible_for_human_approval"):
        decision = "DENY_TECHNICAL_OR_EVIDENCE_GATE"
    elif not approval_ok:
        decision = "DENY_HUMAN_APPROVAL_OR_SNAPSHOT_GATE"
    else:
        decision = "AUTHORIZED_FOR_SEPARATE_STABLE_PROMOTION_PACKAGE"
    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "decision": decision,
        "authorized": authorized,
        "technical": technical,
        "human_approval_valid": approval_ok,
        "human_approval_problems": approval_problems,
        "human_approval": approval if approval_ok else {},
        "safety": {
            "automatic_stable_promotion": 0,
            "manifest_changed": False,
            "version_changed": False,
            "downloads": 0,
            "uploads": 0,
            "model_changes": 0,
            "token_changes": 0,
            "project_mutations": 0,
        },
    }
    _atomic_json(root_path / SEAL_REPORT, report)
    lines = [
        "NovelFinder 1.0.1 Stable - Promotion Authorization",
        "=" * 56,
        "DECISION=" + decision,
        "AUTHORIZED=" + ("SIM" if authorized else "NAO"),
        "TECHNICAL_READY=" + ("SIM" if technical.get("technical_ready") else "NAO"),
        "EVIDENCE_SNAPSHOT_INTACT=" + ("SIM" if technical.get("evidence_snapshot_intact") else "NAO"),
        "HUMAN_APPROVAL_VALID=" + ("SIM" if approval_ok else "NAO"),
        "PROBLEMS=" + (",".join(technical.get("snapshot_problems") or []) + ("," if technical.get("snapshot_problems") and approval_problems else "") + ",".join(approval_problems) if (technical.get("snapshot_problems") or approval_problems) else "nenhum"),
        "AUTO_STABLE_PROMOTION=0",
        "MANIFEST_CHANGED=0",
        "VERSION_CHANGED=0",
    ]
    _atomic_text(root_path / PROMOTION_PLAN, "\n".join(lines) + "\n")
    if write_bundle and authorized:
        bundle = root_path / EVIDENCE_BUNDLE
        bundle.parent.mkdir(parents=True, exist_ok=True)
        tmp = bundle.with_suffix(bundle.suffix + ".nf14tmp")
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in (RELEASE_REVIEW, RELEASE_CHECKLIST, QUAL_REPORT, WIN_REPORT, E2E_REPORT, HUMAN_APPROVAL, SEAL_REPORT, PROMOTION_PLAN):
                path = root_path / rel
                if path.is_file():
                    zf.write(path, arcname=str(rel).replace("\\", "/"))
        os.replace(tmp, bundle)
        report["evidence_bundle"] = str(bundle)
        _atomic_json(root_path / SEAL_REPORT, report)
    return report
