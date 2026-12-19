from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-stable-gate-truth-auto-evidence-r1"
REPORT_RELATIVE = Path("data") / "diagnostics" / "stable_101_auto_evidence.json"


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


def _latest(root: Path, names: tuple[str, ...], *, limit: int = 50) -> Path | None:
    candidates: list[Path] = []
    bases = [root / "data", root / "projects", root / "projetos"]
    wanted = set(names)
    for base in bases:
        if not base.is_dir():
            continue
        try:
            for p in base.rglob("*.json"):
                if p.name in wanted and p.is_file():
                    candidates.append(p)
                    if len(candidates) >= limit:
                        break
        except OSError:
            continue
    if not candidates:
        return None
    try:
        return max(candidates, key=lambda p: p.stat().st_mtime)
    except OSError:
        return candidates[-1]


def _selective_counts(payload: dict[str, Any]) -> dict[str, int]:
    last = payload.get("last_report") if isinstance(payload.get("last_report"), dict) else {}
    total = int(payload.get("total_units") or last.get("total_units") or payload.get("unit_count") or 0)
    reused = int(payload.get("reused_units") or payload.get("reused_count") or last.get("reused_count") or 0)
    regenerated = int(payload.get("regenerated_units") or payload.get("changed_count") or last.get("changed_count") or 0)
    invalid = int(payload.get("invalid_artifacts") or last.get("invalid_artifacts") or 0)
    return {"total_units": total, "reused_units": reused, "regenerated_units": regenerated, "invalid_artifacts": invalid}


def _selective_status(payload: dict[str, Any]) -> str:
    counts = _selective_counts(payload)
    total = counts["total_units"]
    reused = counts["reused_units"]
    regenerated = counts["regenerated_units"]
    invalid = counts["invalid_artifacts"]
    if total > 0 and reused > 0 and regenerated > 0 and reused + regenerated <= total and invalid == 0:
        return "functional"
    return "not_tested"


def _best_selective(root: Path, *, limit: int = 50) -> tuple[Path | None, dict[str, Any]]:
    candidates: list[tuple[Path, dict[str, Any]]] = []
    for base in (root / "data", root / "projects", root / "projetos"):
        if not base.is_dir():
            continue
        try:
            for path in base.rglob("dubbing_selective_resume.json"):
                if path.is_file():
                    payload = _read_json(path)
                    if _selective_status(payload) == "functional":
                        candidates.append((path, payload))
                    if len(candidates) >= limit:
                        break
        except OSError:
            continue
    if not candidates:
        return None, {}
    try:
        return max(candidates, key=lambda item: item[0].stat().st_mtime)
    except OSError:
        return candidates[-1]


def _status_from_evidence(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("readiness", "status", "state"):
            raw = str(value.get(key) or "").strip().lower()
            if raw:
                return raw
    if isinstance(value, bool):
        return "functional" if value else "blocked"
    raw = str(value or "").strip().lower()
    return raw or "not_tested"


def _evidence_value(payload: dict[str, Any], key: str) -> Any:
    """Read current evidence from either the historical top level or the
    canonical runtime_evidence bucket written by stability_certification."""
    if key in payload:
        return payload.get(key)
    runtime = payload.get("runtime_evidence")
    if isinstance(runtime, dict) and key in runtime:
        return runtime.get(key)
    return None


def _safe_temp(root: Path) -> dict[str, Any]:
    options = [Path(r"C:\NFTemp"), root / "data" / "tmp"] if os.name == "nt" else [root / "data" / "tmp"]
    errors: list[str] = []
    for p in options:
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".nf_write_probe.tmp"
            probe.write_bytes(b"nf")
            probe.unlink()
            return {"readiness": "functional", "path": str(p), "created_or_verified": True}
        except OSError as exc:
            errors.append(f"{p}: {exc}")
    return {"readiness": "blocked", "errors": errors}


def collect_local_evidence(root: str | Path) -> dict[str, Any]:
    root_path = Path(root).resolve()
    diag = root_path / "data" / "diagnostics"
    diag.mkdir(parents=True, exist_ok=True)

    evidence_path = diag / "stable_101_rc1_evidence.json"
    gate_path = diag / "stable_101_end_to_end_gate.json"
    gold_path = diag / "translation_gold_corpus_pt_en.json"
    acoustic_path = diag / "acoustic_voice_certification.json"
    if not acoustic_path.is_file():
        candidate = _latest(root_path, ("acoustic_voice_certification.json", "acoustic_voice_report.json"))
        if candidate is not None:
            acoustic_path = candidate
    selective_path, selective = _best_selective(root_path)

    raw_evidence = _read_json(evidence_path)
    gate_report = _read_json(gate_path)
    gold = _read_json(gold_path)
    acoustic = _read_json(acoustic_path) if acoustic_path.is_file() else {}

    installer_passes = int(raw_evidence.get("installer_consecutive_passes") or 0)
    handle_status = _status_from_evidence(_evidence_value(raw_evidence, "handle_release_real_run"))
    pt_status = _status_from_evidence(_evidence_value(raw_evidence, "portuguese_gold_corpus"))
    en_status = _status_from_evidence(_evidence_value(raw_evidence, "english_gold_corpus"))
    voice_value = _evidence_value(raw_evidence, "acoustic_voice_distinctness")
    if voice_value is None:
        voice_value = _evidence_value(raw_evidence, "voice_distinctness")
    voice_status = _status_from_evidence(voice_value)
    selective_status = _status_from_evidence(_evidence_value(raw_evidence, "selective_resume"))

    # A current corpus is authoritative over old counters. It is certified by
    # bound, independent review evidence; the word "approved" alone is never a pass.
    if gold_path.is_file():
        try:
            from novelfinder.services.translation_gold_corpus import certify_corpus

            gold_report = certify_corpus(gold_path)
            pt_status = _status_from_evidence(gold_report.get("portuguese_gold_corpus"))
            en_status = _status_from_evidence(gold_report.get("english_gold_corpus"))
        except Exception:  # noqa: BLE001
            pt_status = "not_tested"
            en_status = "not_tested"
    # The current acoustic certification supersedes a stale runtime snapshot,
    # but only when its own gate explicitly allows Stable evidence.
    if acoustic_path.is_file():
        voice_status = (
            "functional"
            if acoustic.get("readiness") == "functional"
            and acoustic.get("stable_evidence_allowed") is True
            and int(acoustic.get("characters_eligible") or 0) >= 2
            and bool(acoustic.get("pairs"))
            else "blocked"
        )
    if selective:
        selective_status = _selective_status(selective)

    checks = {
        "installer_consecutive_passes": {"readiness": "functional" if installer_passes >= 2 else "pending", "value": installer_passes, "required": 2},
        "handle_release_real_run": {"readiness": handle_status},
        "portuguese_gold_corpus": {"readiness": pt_status},
        "english_gold_corpus": {"readiness": en_status},
        "acoustic_voice_distinctness": {"readiness": voice_status, "source": str(acoustic_path) if acoustic_path.is_file() else None},
        "selective_resume": {"readiness": selective_status, "source": str(selective_path) if selective_path else None},
        "short_temp_path": _safe_temp(root_path),
    }

    actions: list[dict[str, Any]] = []
    if installer_passes < 2:
        actions.append({"priority": 1, "action": "rerun_installer", "why": "São exigidas duas instalações consecutivas aprovadas."})
    if handle_status != "functional":
        actions.append({"priority": 1, "action": "certify_handles_windows", "why": "Liberação real de SQLite/WAV ainda não comprovada."})
    if pt_status != "functional" or en_status != "functional":
        actions.append({"priority": 2, "action": "review_gold_corpus", "why": "Corpus ouro PT/EN ainda não está integralmente aprovado."})
    if voice_status != "functional":
        actions.append({"priority": 2, "action": "certify_acoustic_distinctness", "why": "Diversidade acústica real ainda não foi comprovada."})
    if selective_status != "functional":
        actions.append({"priority": 2, "action": "run_real_selective_resume", "why": "É necessária uma retomada real com unidades preservadas e regeneradas."})
    gate = gate_report.get("gate") if isinstance(gate_report.get("gate"), dict) else {}
    if not gate_report:
        actions.append({"priority": 3, "action": "run_end_to_end_gate", "why": "Relatório do gate end-to-end ainda não existe."})
    elif gate.get("ready_for_stable") is not True:
        actions.append({"priority": 3, "action": "rerun_end_to_end_gate", "why": "Recalcular o gate depois de registrar novas evidências."})

    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "target": "NovelFinder 1.0.1 Stable",
        "checks": checks,
        "actions": sorted(actions, key=lambda x: (int(x.get("priority", 99)), str(x.get("action")))),
        "sources": {
            "evidence": str(evidence_path) if evidence_path.is_file() else None,
            "gate": str(gate_path) if gate_path.is_file() else None,
            "gold_corpus": str(gold_path) if gold_path.is_file() else None,
            "acoustic": str(acoustic_path) if acoustic_path.is_file() else None,
            "selective_resume": str(selective_path) if selective_path else None,
        },
        "policy": {"downloads": 0, "uploads": 0, "destructive_repairs": 0, "automatic_stable_promotion": 0},
    }
    _atomic_json(root_path / REPORT_RELATIVE, report)
    return report


def concise(report: dict[str, Any]) -> dict[str, Any]:
    checks = report.get("checks") or {}
    pending = [name for name, value in checks.items() if _status_from_evidence(value) != "functional"]
    return {
        "functional": len(checks) - len(pending),
        "total": len(checks),
        "pending": pending,
        "actions": list(report.get("actions") or []),
    }
