from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

VERSION = "1.0.1-rc1-foundation-10-safe-remediation-v1"
EVIDENCE_RELATIVE = Path("data") / "diagnostics" / "stable_101_rc1_evidence.json"
REPORT_RELATIVE = Path("data") / "diagnostics" / "stable_101_safe_remediation.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".nf10tmp")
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


def _safe_temp(root: Path) -> dict[str, Any]:
    options = [Path(r"C:\NFTemp"), root / "data" / "tmp"] if os.name == "nt" else [root / "data" / "tmp"]
    errors: list[str] = []
    for path in options:
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".nf10_probe.tmp"
            probe.write_bytes(b"nf10")
            probe.rename(path / ".nf10_probe_renamed.tmp")
            (path / ".nf10_probe_renamed.tmp").unlink()
            return {"readiness": "functional", "path": str(path)}
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    return {"readiness": "blocked", "errors": errors}


def _gold_status(gold: dict[str, Any], language: str) -> str:
    cases = gold.get(language)
    if not isinstance(cases, list) or not cases:
        return "not_tested"
    valid = [x for x in cases if isinstance(x, dict)]
    if len(valid) != len(cases):
        return "blocked"
    if all(str(x.get("manual_review") or "").strip().lower() == "approved" and str(x.get("approved_reference") or x.get("current_translation") or "").strip() for x in valid):
        return "functional"
    return "pending"


def _selective_status(data: dict[str, Any]) -> str:
    if not data:
        return "not_tested"
    try:
        total = int(data.get("total_units") or 0)
        reused = int(data.get("reused_units") or 0)
        regenerated = int(data.get("regenerated_units") or 0)
        invalid = int(data.get("invalid_artifacts") or 0)
    except (TypeError, ValueError):
        return "blocked"
    if total > 0 and reused > 0 and regenerated > 0 and invalid == 0 and reused + regenerated <= total:
        return "functional"
    return "pending"


def _find_latest(root: Path, name: str, limit: int = 50) -> Path | None:
    candidates: list[Path] = []
    for base in (root / "data", root / "projects", root / "projetos"):
        if not base.is_dir():
            continue
        try:
            for p in base.rglob(name):
                if p.is_file():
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


def remediate_safe_local_blockers(root: str | Path, *, dry_run: bool = False) -> dict[str, Any]:
    root_path = Path(root).resolve()
    diag = root_path / "data" / "diagnostics"
    diag.mkdir(parents=True, exist_ok=True)
    evidence_path = root_path / EVIDENCE_RELATIVE
    evidence = _read_json(evidence_path)
    before = json.loads(json.dumps(evidence, ensure_ascii=False)) if evidence else {}
    changes: list[dict[str, Any]] = []
    pending: list[str] = []

    temp = _safe_temp(root_path)
    if _status(temp) == "functional":
        old = evidence.get("short_temp_path")
        new = {"readiness": "functional", "path": temp.get("path"), "verified_at_utc": _now()}
        if old != new:
            evidence["short_temp_path"] = new
            changes.append({"field": "short_temp_path", "reason": "pasta curta gravável comprovada localmente"})
    else:
        pending.append("short_temp_path")

    gold = _read_json(diag / "translation_gold_corpus_pt_en.json")
    for lang, field in (("pt", "portuguese_gold_corpus"), ("en", "english_gold_corpus")):
        gs = _gold_status(gold, lang)
        current = _status(evidence.get(field))
        if gs == "functional" and current != "functional":
            evidence[field] = {"readiness": "functional", "source": str(diag / "translation_gold_corpus_pt_en.json"), "verified_at_utc": _now()}
            changes.append({"field": field, "reason": "corpus ouro integralmente revisado e aprovado"})
        elif current != "functional":
            pending.append(field)

    acoustic_path = diag / "acoustic_voice_certification.json"
    if not acoustic_path.is_file():
        acoustic_path = _find_latest(root_path, "acoustic_voice_certification.json") or acoustic_path
    acoustic = _read_json(acoustic_path) if acoustic_path.is_file() else {}
    ac_status = _status(acoustic.get("readiness") if acoustic else None)
    current_voice = _status(evidence.get("acoustic_voice_distinctness") or evidence.get("voice_distinctness"))
    if ac_status == "functional" and current_voice != "functional":
        evidence["acoustic_voice_distinctness"] = {"readiness": "functional", "source": str(acoustic_path), "verified_at_utc": _now()}
        changes.append({"field": "acoustic_voice_distinctness", "reason": "certificação acústica real já existente"})
    elif current_voice != "functional":
        pending.append("acoustic_voice_distinctness")

    if "voice_distinctness" in evidence and "acoustic_voice_distinctness" not in evidence:
        legacy = evidence.get("voice_distinctness")
        if _status(legacy) == "functional":
            evidence["acoustic_voice_distinctness"] = legacy
            changes.append({"field": "acoustic_voice_distinctness", "reason": "alias legado funcional normalizado sem criar nova evidência"})

    selective_path = _find_latest(root_path, "dubbing_selective_resume.json")
    selective = _read_json(selective_path) if selective_path else {}
    sel_status = _selective_status(selective)
    current_sel = _status(evidence.get("selective_resume"))
    if sel_status == "functional" and current_sel != "functional":
        evidence["selective_resume"] = {"readiness": "functional", "source": str(selective_path), "verified_at_utc": _now()}
        changes.append({"field": "selective_resume", "reason": "relatório real contém unidades preservadas e regeneradas sem artefatos inválidos"})
    elif current_sel != "functional":
        pending.append("selective_resume")

    # Estes dois requisitos nunca são fabricados pelo resolvedor.
    if int(evidence.get("installer_consecutive_passes") or 0) < 2:
        pending.append("installer_consecutive_passes")
    if _status(evidence.get("handle_release_real_run")) != "functional":
        pending.append("handle_release_real_run")

    evidence["safe_remediation"] = {
        "version": VERSION,
        "last_run_utc": _now(),
        "dry_run": bool(dry_run),
        "changes_detected": len(changes),
        "policy": {"downloads": 0, "uploads": 0, "model_changes": 0, "token_changes": 0, "automatic_stable_promotion": 0},
    }

    report = {
        "version": VERSION,
        "created_at_utc": _now(),
        "dry_run": bool(dry_run),
        "changes": changes,
        "pending": sorted(set(pending)),
        "evidence_before": before,
        "evidence_after": evidence,
        "policy": {"downloads": 0, "uploads": 0, "destructive_repairs": 0, "model_changes": 0, "token_changes": 0, "automatic_stable_promotion": 0},
    }
    if not dry_run:
        _atomic_json(evidence_path, evidence)
    _atomic_json(root_path / REPORT_RELATIVE, report)
    return report
