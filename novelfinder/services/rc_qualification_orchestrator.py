from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-rc1-foundation-12-rc-qualification-v1"
REPORT_RELATIVE = Path("data") / "diagnostics" / "stable_101_rc_qualification.json"
PLAN_RELATIVE = Path("data") / "diagnostics" / "stable_101_rc_action_plan.txt"
WIN_REPORT = Path("data") / "diagnostics" / "stable_101_windows_certification.json"
AUTO_REPORT = policy_dynamic_value('dyn_e02c214f7c8c5360e15680be', Path("data") / "diagnostics" / "stable_101_auto_evidence.json")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".nf12tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _status(raw: Any) -> str:
    value = str(raw or "").strip().upper()
    return value or "PENDING"


def _action_for(key: str) -> dict[str, str]:
    mapping = {
        "windows_runtime": ("P1", "EXECUTAR_NO_WINDOWS", "Execute a certificacao na instalacao real do Windows."),
        "installer_consecutive_passes": ("P1", "REPETIR_INSTALADOR", "Execute o instalador cumulativo duas vezes consecutivas com sucesso."),
        "handle_release_real_run": ("P1", "CERTIFICAR_HANDLES", "Feche o NovelFinder e execute a prova real de handles SQLite/WAV."),
        "portuguese_gold_corpus": ("P2", "REVISAR_CORPUS_PT", "Revise e aprove o corpus ouro PT sem retraduzir o projeto inteiro."),
        "english_gold_corpus": ("P2", "REVISAR_CORPUS_EN", "Revise e aprove o corpus ouro EN; priorize falsos positivos de texto identico."),
        "acoustic_voice_distinctness": ("P2", "CERTIFICAR_VOZ", "Use WAVs reais de pelo menos duas vozes e certifique separacao acustica."),
        "selective_resume_real": ("P2", "PROVAR_RETOMADA_SELETIVA", "Altere poucas falas reais e confirme reutilizacao + regeneracao seletiva."),
        "end_to_end_gate_rc": ("P1", "CORRIGIR_NUCLEO", "Execute o gate end-to-end e corrija apenas bloqueios do nucleo."),
    }
    priority, code, text = mapping.get(key, ("P3", "INSPECIONAR", "Inspecione a evidencia e corrija somente a causa identificada."))
    return {"criterion": key, "priority": priority, "code": code, "instruction": text}


def collect(root: str | Path, *, run_certifier: bool = True, profile: str = "quick") -> dict[str, Any]:
    root_path = Path(root).resolve()
    if run_certifier:
        from novelfinder.services.windows_stable_certifier import run_windows_certification
        windows = run_windows_certification(root_path, profile=profile, cycles=3)
    else:
        windows = _read_json(root_path / WIN_REPORT)

    status = _status(windows.get("certification_status"))
    failed = [str(x) for x in (windows.get("failed") or [])]
    pending = [str(x) for x in (windows.get("pending") or [])]
    criteria = windows.get("criteria") if isinstance(windows.get("criteria"), dict) else {}

    actions = [_action_for(key) for key in failed + pending]
    order = {"P1": 1, "P2": 2, "P3": 3}
    actions.sort(key=lambda x: (order.get(x["priority"], 9), x["criterion"]))

    passed = sum(1 for value in criteria.values() if isinstance(value, dict) and bool(value.get("passed")))
    total = len(criteria)
    hard_fail = bool(failed)
    if status == "PASS" and not failed and not pending:
        qualification = "RC_QUALIFIED_FOR_RELEASE_REVIEW"
    elif hard_fail:
        qualification = "BLOCKED"
    else:
        qualification = "RC_CANDIDATE_WITH_PENDING_EVIDENCE"

    auto = _read_json(root_path / AUTO_REPORT)
    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "qualification": qualification,
        "windows_certification": status,
        "criteria_passed": passed,
        "criteria_total": total,
        "failed": failed,
        "pending": pending,
        "actions": actions,
        "auto_evidence_snapshot": {
            "functional": auto.get("functional") or auto.get("evidencias_funcionais"),
            "pending": auto.get("pending") or auto.get("pendentes") or [],
        },
        "release_policy": {
            "automatic_stable_promotion": 0,
            "downloads": 0,
            "uploads": 0,
            "model_changes": 0,
            "token_changes": 0,
            "project_mutations": 0,
            "requires_human_release_review_after_pass": True,
        },
    }
    _atomic_json(root_path / REPORT_RELATIVE, report)

    lines = [
        "NovelFinder 1.0.1 RC Qualification",
        "=" * 44,
        f"QUALIFICATION={qualification}",
        f"WINDOWS_CERTIFICATION={status}",
        f"CRITERIA={passed}/{total}",
        f"FAILED={','.join(failed) if failed else 'nenhum'}",
        f"PENDING={','.join(pending) if pending else 'nenhum'}",
        "",
        "PLANO DE ACAO",
    ]
    if actions:
        for index, action in enumerate(actions, 1):
            lines.append(f"{index}. [{action['priority']}] {action['code']}: {action['instruction']}")
    else:
        lines.append("Nenhum bloqueio tecnico pendente. Fazer revisao humana de release antes de promover para Stable.")
    lines += ["", "AUTO_STABLE_PROMOTION=0", "DOWNLOADS=0", "UPLOADS=0"]
    _atomic_text(root_path / PLAN_RELATIVE, "\n".join(lines) + "\n")
    return report


def concise(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "qualification": report.get("qualification", "RC_CANDIDATE_WITH_PENDING_EVIDENCE"),
        "windows_certification": report.get("windows_certification", "PENDING"),
        "passed": int(report.get("criteria_passed") or 0),
        "total": int(report.get("criteria_total") or 0),
        "failed": list(report.get("failed") or []),
        "pending": list(report.get("pending") or []),
        "actions": list(report.get("actions") or []),
    }
