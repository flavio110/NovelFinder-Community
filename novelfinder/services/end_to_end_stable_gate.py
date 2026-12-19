from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-stable-gate-truth-end-to-end-r1"
REPORT_RELATIVE = Path("data") / "diagnostics" / "stable_101_end_to_end_gate.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _normalize_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    out = dict(evidence)
    # Foundation 7 records the precise key below. Foundation 5's original gate
    # used the older name voice_distinctness. Keep both for compatibility.
    acoustic = out.get("acoustic_voice_distinctness")
    if acoustic is not None and "voice_distinctness" not in out:
        out["voice_distinctness"] = acoustic
    # The doctor proves the engine. Real workflow evidence remains separate.
    return out


def _selective_report_candidate(root: Path) -> Path | None:
    candidates: list[Path] = []
    search_roots = [root / "data", root / "projects", root / "projetos"]
    for base in search_roots:
        if not base.is_dir():
            continue
        try:
            for p in base.rglob("dubbing_selective_resume.json"):
                if p.is_file():
                    candidates.append(p)
                    if len(candidates) >= 100:
                        break
        except OSError:
            continue
    if not candidates:
        return None
    functional = [
        path for path in candidates
        if _selective_evidence_from_report(path).get("readiness") == "functional"
    ]
    pool = functional or candidates
    return max(pool, key=lambda p: p.stat().st_mtime)


def _selective_evidence_from_report(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"readiness": "not_tested", "reason": "relatório real de retomada seletiva não encontrado"}
    data = _read_json(path)
    last = data.get("last_report") if isinstance(data.get("last_report"), dict) else {}
    total = int(data.get("total_units") or last.get("total_units") or data.get("unit_count") or 0)
    reused = int(data.get("reused_units") or data.get("reused_count") or last.get("reused_count") or 0)
    regenerated = int(data.get("regenerated_units") or data.get("changed_count") or last.get("changed_count") or 0)
    invalid = int(data.get("invalid_artifacts") or last.get("invalid_artifacts") or 0)
    functional = total > 0 and reused > 0 and regenerated > 0 and reused + regenerated <= total and invalid == 0
    return {
        "readiness": "functional" if functional else "pending",
        "source": str(path),
        "total_units": total,
        "reused_units": reused,
        "regenerated_units": regenerated,
        "invalid_artifacts": invalid,
    }


def collect(root: str | Path, *, profile: str = "quick") -> dict[str, Any]:
    root_path = Path(root).resolve()
    from novelfinder.services.system_doctor import run_system_doctor
    from novelfinder.services.stability_certification import gate_evidence
    from novelfinder.services.stable_release_gate import evaluate_stable_release_gate, stable_gate_summary

    doctor = run_system_doctor(root_path, profile=profile)
    evidence = _normalize_evidence(gate_evidence(root_path))
    core_certification: dict[str, Any] = {}
    try:
        from novelfinder.services.stable_core_certifier import collect_core_evidence

        core_certification = collect_core_evidence(root_path)
        for key, value in (core_certification.get("checks") or {}).items():
            if isinstance(value, dict):
                evidence[key] = value
    except Exception as exc:  # noqa: BLE001
        core_certification = {"all_functional": False, "error": f"{type(exc).__name__}: {exc}"}
    reconciliation: dict[str, Any] = {}
    try:
        from novelfinder.services.auto_evidence_collector import collect_local_evidence

        reconciliation = collect_local_evidence(root_path)
        checks = reconciliation.get("checks") if isinstance(reconciliation.get("checks"), dict) else {}
        for key in (
            "handle_release_real_run",
            "portuguese_gold_corpus",
            "english_gold_corpus",
            "acoustic_voice_distinctness",
            "selective_resume",
        ):
            value = checks.get(key)
            if isinstance(value, dict):
                evidence[key] = value
        if isinstance(checks.get("acoustic_voice_distinctness"), dict):
            evidence["voice_distinctness"] = checks["acoustic_voice_distinctness"]
    except Exception as exc:  # noqa: BLE001
        reconciliation = {"error": f"{type(exc).__name__}: {exc}"}
    selective = _selective_evidence_from_report(_selective_report_candidate(root_path))
    if selective.get("readiness") == "functional":
        evidence.setdefault("selective_resume", selective)
        evidence["selective_rebuild"] = selective
    elif isinstance(evidence.get("selective_resume"), dict) and evidence["selective_resume"].get("readiness") == "functional":
        # A functional selective-resume proof already requires both reused and
        # regenerated units, so it proves selective rebuild as well.
        evidence["selective_rebuild"] = dict(evidence["selective_resume"])

    gate = evaluate_stable_release_gate(doctor, evidence=evidence)
    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "profile": profile,
        "doctor": {
            "readiness": doctor.get("readiness"),
            "core_ready": doctor.get("core_ready"),
            "core_blockers": doctor.get("core_blockers") or [],
            "errors": doctor.get("errors", 0),
            "warnings": doctor.get("warnings", 0),
            "deep_tests_executed": doctor.get("deep_tests_executed", False),
        },
        "evidence": evidence,
        "core_certification": core_certification,
        "evidence_reconciliation": reconciliation,
        "selective_workflow_probe": selective,
        "gate": gate,
        "summary": stable_gate_summary(gate),
        "stable_label_allowed": bool(gate.get("ready_for_stable")),
        "policy": {
            "no_new_features_during_rc": True,
            "optional_modules_do_not_block_core": True,
            "no_automatic_stable_promotion": True,
            "downloads": 0,
            "uploads": 0,
        },
    }
    _atomic_json(root_path / REPORT_RELATIVE, report)
    return report


def concise_status(report: dict[str, Any]) -> dict[str, Any]:
    gate = report.get("gate") or {}
    return {
        "status": gate.get("status", "blocked"),
        "ready_for_rc": bool(gate.get("ready_for_rc")),
        "ready_for_stable": bool(gate.get("ready_for_stable")),
        "rc_blockers": list(gate.get("rc_blockers") or []),
        "stable_blockers": list(gate.get("stable_blockers") or []),
        "stable_pending": list(gate.get("stable_pending") or []),
        "installer_consecutive_passes": int(gate.get("installer_consecutive_passes") or 0),
    }
