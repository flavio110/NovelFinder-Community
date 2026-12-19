from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-stable-gate-truth-windows-certifier-r1"
REPORT_RELATIVE = Path("data") / "diagnostics" / "stable_101_windows_certification.json"
EVIDENCE_RELATIVE = Path("data") / "diagnostics" / "stable_101_rc1_evidence.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".nf11tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _status(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("readiness", "status", "state"):
            raw = str(value.get(key) or "").strip().lower()
            if raw:
                return raw
    if isinstance(value, bool):
        return "functional" if value else "blocked"
    raw = str(value or "").strip().lower()
    return raw or "not_tested"


def _is_windows() -> bool:
    return os.name == "nt"


def _run_handle(root: Path, cycles: int) -> dict[str, Any]:
    from novelfinder.services.stability_certification import handle_release_cycle, record_runtime_evidence

    result = handle_release_cycle(root, cycles=cycles)
    # A real Windows handle proof must be produced on Windows. On other systems the
    # probe may be useful for development, but it is never recorded as real evidence.
    if _is_windows():
        record_runtime_evidence(
            root,
            "handle_release_real_run",
            str(result.get("readiness") or "blocked"),
            cycles_requested=result.get("cycles_requested"),
            cycles_completed=result.get("cycles_completed"),
            base=result.get("base"),
            windows_lock_semantics=True,
            source="foundation_11_windows_certifier",
        )
    return result


def _run_remediation(root: Path) -> dict[str, Any]:
    from novelfinder.services.safe_blocker_remediation import remediate_safe_local_blockers

    return remediate_safe_local_blockers(root, dry_run=False)


def _run_gate(root: Path, profile: str) -> dict[str, Any]:
    from novelfinder.services.end_to_end_stable_gate import collect

    return collect(root, profile=profile)


def _evidence_item(evidence: dict[str, Any], key: str) -> str:
    direct = _status(evidence.get(key))
    if direct != "not_tested":
        return direct
    runtime = evidence.get("runtime_evidence")
    if isinstance(runtime, dict):
        return _status(runtime.get(key))
    return "not_tested"


def _criterion(status: str, *, required: bool = True, source: str = "") -> dict[str, Any]:
    normalized = str(status or "not_tested").lower()
    return {
        "status": normalized,
        "required": bool(required),
        "passed": normalized == "functional",
        "source": source,
    }


def _classify(criteria: dict[str, dict[str, Any]]) -> tuple[str, list[str], list[str]]:
    failed: list[str] = []
    pending: list[str] = []
    for key, item in criteria.items():
        if not item.get("required"):
            continue
        status = str(item.get("status") or "not_tested")
        if status == "functional":
            continue
        if status in {"blocked", "error", "failed"}:
            failed.append(key)
        else:
            pending.append(key)
    if failed:
        return "FAIL", failed, pending
    if pending:
        return "PENDING", failed, pending
    return "PASS", failed, pending


def run_windows_certification(root: str | Path, *, profile: str = "quick", cycles: int = 3) -> dict[str, Any]:
    root_path = Path(root).resolve()
    diag = root_path / "data" / "diagnostics"
    diag.mkdir(parents=True, exist_ok=True)

    platform_is_windows = _is_windows()
    handle = _run_handle(root_path, max(2, min(int(cycles), 5)))
    remediation = _run_remediation(root_path)
    gate_report = _run_gate(root_path, profile)
    evidence = _read_json(root_path / EVIDENCE_RELATIVE)

    gate = gate_report.get("gate") if isinstance(gate_report.get("gate"), dict) else {}
    selective = gate_report.get("selective_workflow_probe") if isinstance(gate_report.get("selective_workflow_probe"), dict) else {}
    installer_passes = int(evidence.get("installer_consecutive_passes") or gate.get("installer_consecutive_passes") or 0)

    handle_status = _evidence_item(evidence, "handle_release_real_run") if platform_is_windows else "not_tested"
    if platform_is_windows and handle.get("readiness") != "functional":
        handle_status = "blocked"

    criteria = {
        "windows_runtime": _criterion("functional" if platform_is_windows else "not_tested", source=("nt" if platform_is_windows else os.name)),
        "installer_consecutive_passes": _criterion("functional" if installer_passes >= 2 else "pending", source=str(installer_passes)),
        "handle_release_real_run": _criterion(handle_status, source=str(handle.get("base") or "")),
        "portuguese_gold_corpus": _criterion(_evidence_item(evidence, "portuguese_gold_corpus"), source="stable_101_rc1_evidence.json"),
        "english_gold_corpus": _criterion(_evidence_item(evidence, "english_gold_corpus"), source="stable_101_rc1_evidence.json"),
        "acoustic_voice_distinctness": _criterion(
            _evidence_item(evidence, "acoustic_voice_distinctness") if _evidence_item(evidence, "acoustic_voice_distinctness") != "not_tested" else _evidence_item(evidence, "voice_distinctness"),
            source="stable_101_rc1_evidence.json",
        ),
        "selective_resume_real": _criterion(_status(selective), source=str(selective.get("source") or "")),
        "end_to_end_gate_rc": _criterion("functional" if bool(gate.get("ready_for_rc")) else "blocked", source=str(gate.get("status") or "")),
        "end_to_end_gate_stable": _criterion(
            "functional"
            if bool(gate.get("ready_for_stable"))
            else ("blocked" if gate.get("stable_blockers") else "pending"),
            source=str(gate.get("status") or ""),
        ),
    }

    status, failed, pending = _classify(criteria)
    actions: list[str] = []
    mapping = {
        "windows_runtime": "execute esta certificacao no Windows da instalacao real",
        "installer_consecutive_passes": "execute o instalador Foundation 5 V2/estado cumulativo duas vezes com sucesso",
        "handle_release_real_run": "feche o NovelFinder e repita a certificacao de handles no Windows",
        "portuguese_gold_corpus": "revise e aprove o corpus ouro PT",
        "english_gold_corpus": "revise e aprove o corpus ouro EN",
        "acoustic_voice_distinctness": "certifique WAVs reais de pelo menos duas vozes distintas",
        "selective_resume_real": "corrija poucas falas reais e confirme unidades reutilizadas + regeneradas",
        "end_to_end_gate_rc": "execute o System Doctor/gate e corrija os bloqueios do nucleo",
        "end_to_end_gate_stable": "conclua somente as evidencias Stable pendentes e execute novamente o gate",
    }
    for key in failed + pending:
        if key in mapping:
            actions.append(mapping[key])

    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "certification_status": status,
        "stable_candidate_ready": status == "PASS" and bool(gate.get("ready_for_stable")),
        "stable_label_changed": False,
        "criteria": criteria,
        "failed": failed,
        "pending": pending,
        "next_actions": actions,
        "handle_probe": handle,
        "safe_remediation": {
            "changes": remediation.get("changes") or [],
            "pending": remediation.get("pending") or [],
        },
        "gate": {
            "status": gate.get("status"),
            "ready_for_rc": bool(gate.get("ready_for_rc")),
            "ready_for_stable": bool(gate.get("ready_for_stable")),
            "stable_blockers": gate.get("stable_blockers") or [],
            "stable_pending": gate.get("stable_pending") or [],
        },
        "policy": {
            "downloads": 0,
            "uploads": 0,
            "model_changes": 0,
            "token_changes": 0,
            "project_mutations": 0,
            "automatic_stable_promotion": 0,
        },
    }
    _atomic_json(root_path / REPORT_RELATIVE, report)
    return report


def concise(report: dict[str, Any]) -> dict[str, Any]:
    criteria = report.get("criteria") if isinstance(report.get("criteria"), dict) else {}
    passed = sum(1 for x in criteria.values() if isinstance(x, dict) and x.get("passed"))
    return {
        "status": report.get("certification_status", "PENDING"),
        "passed": passed,
        "total": len(criteria),
        "failed": list(report.get("failed") or []),
        "pending": list(report.get("pending") or []),
        "stable_candidate_ready": bool(report.get("stable_candidate_ready")),
    }
