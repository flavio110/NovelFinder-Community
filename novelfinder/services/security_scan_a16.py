"""Defensive security self-scan: NovelFinder learns its OWN vulnerabilities.

The autonomous system should defend itself. The safe, high-value core of that
is self-awareness: continuously scan the project's own Python for real security
weaknesses (via bandit), filter out the style noise, exclude protected/spine
files, and keep a ranked report. From that report the loop can, when explicitly
enabled, produce test-gated code_fix work -- but surfacing the findings is
already defense.

Deliberately conservative:
- Only ACTIONABLE findings survive (HIGH severity, or security-relevant MEDIUM
  at MEDIUM+ confidence). Style/robustness noise (assert_used, try/except pass,
  bare subprocess-import flags) is dropped.
- Spine/protected files (is_protected_target) and tests/data are never targeted
  for auto-fix -- their findings are reported but not turned into work.
- Resource-aware + throttled: heavy scans only run on an idle machine.

This module does NOT auto-apply anything. It reports, and optionally builds
WorkItems; applying still flows through the loop's test gate + review + backups.
"""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = derive_project_root()
SCAN_TARGET = ROOT / "novelfinder"
REPORT_DIR = ROOT / "data" / "diagnostics" / "security"
THROTTLE_FILE = REPORT_DIR / "security_scan_throttle.json"
SCAN_MIN_INTERVAL_SECONDS = 3600.0  # at most once/hour

# bandit test_ids that are style/robustness noise here, not vulnerabilities.
NOISE_TEST_IDS = {
    "B101",  # assert_used
    "B110",  # try_except_pass
    "B112",  # try_except_continue
    "B404",  # import subprocess (flag only)
    "B603",  # subprocess without shell=True (used legitimately across the code)
    "B607",  # start process with partial path
    "B311",  # random (not crypto here)
    "B322", "B404",
}


def _venv_python() -> str:
    p = ROOT / "venv" / "Scripts" / "python.exe"
    return str(p) if p.is_file() else sys.executable


def _rel(path: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")
    except (ValueError, OSError):
        return str(path).replace("\\", "/")


def _run_bandit(target: Path, timeout: float = 240.0) -> list[dict[str, Any]]:
    try:
        proc = subprocess.run(
            [_venv_python(), "-m", "bandit", "-r", str(target), "-f", "json", "-q"],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return []
    return list(data.get("results") or [])


_SEV_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


def _actionable(finding: dict[str, Any]) -> bool:
    tid = str(finding.get("test_id") or "")
    if tid in NOISE_TEST_IDS:
        return False
    sev = str(finding.get("issue_severity") or "LOW").upper()
    conf = str(finding.get("issue_confidence") or "LOW").upper()
    if sev == "HIGH":
        return True
    if sev == "MEDIUM" and _SEV_RANK.get(conf, 0) >= 1:  # MEDIUM+ confidence
        return True
    return False


def scan(*, target: Path | None = None) -> dict[str, Any]:
    """Return {generated_at, total, actionable, findings[...]} (filtered)."""
    results = _run_bandit(target or SCAN_TARGET)
    actionable: list[dict[str, Any]] = []
    for r in results:
        if not _actionable(r):
            continue
        rel = _rel(str(r.get("filename") or ""))
        actionable.append({
            "test_id": r.get("test_id"),
            "test_name": r.get("test_name"),
            "severity": r.get("issue_severity"),
            "confidence": r.get("issue_confidence"),
            "file": rel,
            "line": r.get("line_number"),
            "issue_text": str(r.get("issue_text") or "")[:400],
            "cwe": (r.get("issue_cwe") or {}).get("id"),
        })
    # Highest severity + confidence first.
    actionable.sort(key=lambda f: (_SEV_RANK.get(str(f["severity"]).upper(), 0),
                                   _SEV_RANK.get(str(f["confidence"]).upper(), 0)), reverse=True)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_raw": len(results),
        "actionable": len(actionable),
        "findings": actionable,
    }


def write_report(report: dict[str, Any]) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / "security_self_scan.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    tmp.replace(out)
    return out


def _fixable_findings(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Findings whose file may become autonomous code_fix work: a real project
    .py that is NOT spine/protected and NOT under tests/ or data/."""
    try:
        from novelfinder.services.completion_code_worker_a113 import is_protected_target
    except Exception:
        def is_protected_target(rel: str) -> bool:  # fail-closed: protect everything
            return True
    out = []
    for f in report.get("findings") or []:
        rel = str(f.get("file") or "")
        low = rel.casefold()
        if not low.endswith(".py"):
            continue
        if low.startswith(("tests/", "data/")):
            continue
        if is_protected_target(rel):
            continue
        out.append(f)
    return out


def build_security_workitems(report: dict[str, Any]) -> list[Any]:
    """Build code_fix WorkItems for fixable security findings. Returned but NOT
    enqueued here -- the caller decides whether to feed them to the loop."""
    try:
        from novelfinder.services.completion_signal_bridge_a113 import WorkItem
    except Exception:
        return []
    import hashlib
    items = []
    for f in _fixable_findings(report):
        rel = str(f["file"])
        node = f"{f.get('test_id')}::{rel}:{f.get('line')}"
        fp = hashlib.sha256(node.encode("utf-8", "replace")).hexdigest()
        items.append(WorkItem(
            work_id="secfix_" + hashlib.sha256(node.encode()).hexdigest()[:20],
            domain="code", project_id="", stage="code_fix", state="failed",
            priority=88.0 if str(f.get("severity")).upper() == "HIGH" else 70.0,
            source=rel,
            summary=(f"security_fix: {f.get('test_id')} {f.get('test_name')} em {rel}:{f.get('line')} "
                     f"symbol lines {f.get('line')}-{f.get('line')} — corrigir"),
            error_hash=hashlib.sha256(fp.encode()).hexdigest()[:32],
            error_text=str(f.get("issue_text") or "")[:2000],
            attempts=0, input_fingerprint=fp,
            metadata={
                "ai_action_kind": "code_fix",
                "ai_target_files": [rel],
                "ai_next_action": "corrigir a vulnerabilidade de seguranca preservando o comportamento",
                "signal_source": "security_self_scan",
                "security_test_id": f.get("test_id"),
                "security_severity": f.get("severity"),
                "risk_score": 0.3,
            },
        ))
    return items


def produce_security_scan_if_due(root: Path | str = ROOT) -> dict[str, Any]:
    """Resource-aware, throttled self-scan. Runs bandit only on an idle machine
    and at most once/hour, writing the filtered report. Returns a small status."""
    try:
        from novelfinder.services.completion_signal_bridge_a113 import resources_are_free
        free, reason = resources_are_free(root)
    except Exception:
        free, reason = True, "resource_check_unavailable"
    if not free:
        return {"status": "SKIPPED_RESOURCES_BUSY", "reason": reason}

    now = time.time()
    try:
        last = json.loads(THROTTLE_FILE.read_text(encoding="utf-8")).get("last", 0.0)
    except Exception:
        last = 0.0
    if now - float(last) < SCAN_MIN_INTERVAL_SECONDS:
        return {"status": "SKIPPED_THROTTLED", "next_in_seconds": round(SCAN_MIN_INTERVAL_SECONDS - (now - last))}

    report = scan()
    out = write_report(report)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    THROTTLE_FILE.write_text(json.dumps({"last": now}), encoding="utf-8")
    fixable = _fixable_findings(report)
    return {
        "status": "SCANNED",
        "actionable": report["actionable"],
        "fixable_non_spine": len(fixable),
        "report_path": str(out),
    }


if __name__ == "__main__":
    rep = scan()
    write_report(rep)
    print(json.dumps({
        "actionable": rep["actionable"],
        "total_raw": rep["total_raw"],
        "fixable_non_spine": len(_fixable_findings(rep)),
        "top": rep["findings"][:8],
    }, ensure_ascii=False, indent=2, default=str))
