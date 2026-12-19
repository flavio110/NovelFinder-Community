"""Worker fleet defense: the system knows how to defend its "slaves".

Continuously checks the security posture of each registered cloud/remote worker
over read-only SSH and flags anomalies that suggest weakness or compromise:
  - password SSH auth enabled (should be key-only)
  - listening ports other than SSH (unexpected service = possible compromise)
  - a spike of failed SSH logins (brute-force in progress)
  - pending security updates
  - fail2ban absent (defense-in-depth advisory)

It only READS from the workers; it never changes them. Hardening actions (e.g.
enabling auto-updates) are applied deliberately, not by this monitor. The report
feeds the same defensive-awareness surface as the code self-scan.
"""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import base64
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = derive_project_root()
REPORT_DIR = ROOT / "data" / "diagnostics" / "security"
THROTTLE_FILE = REPORT_DIR / "worker_defense_throttle.json"
CHECK_MIN_INTERVAL_SECONDS = 1800.0  # at most once/30min
FAILED_LOGIN_ALERT = 20              # more than this = likely brute-force

_POSTURE_SCRIPT = (
    "echo P_AUTH=$(sudo sshd -T 2>/dev/null | grep -c '^passwordauthentication yes'); "
    "echo PORTS=$(ss -tlnH 2>/dev/null | awk '{print $4}' | sed 's/.*://' | sort -u | tr '\\n' ',' ); "
    "echo FAILED=$(sudo journalctl _COMM=sshd --no-pager 2>/dev/null | grep -c 'Failed password'); "
    "echo FAIL2BAN=$(command -v fail2ban-client >/dev/null && echo 1 || echo 0); "
    "echo SECUPD=$(sudo dnf -q updateinfo list sec 2>/dev/null | grep -c '/'); "
    "echo AUTOUPD=$(systemctl is-active dnf-automatic.timer 2>/dev/null)"
)


def _ssh_run(worker: dict[str, Any], remote_cmd: str, timeout: float = 40.0):
    try:
        from novelfinder.services.cloud_worker_tts import _ssh_argv  # reuse
        argv = _ssh_argv(worker, connect_timeout=20) + [remote_cmd]
    except Exception:
        return None
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except Exception:
        return None


def _parse(out: str) -> dict[str, Any]:
    kv: dict[str, str] = {}
    for line in (out or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            kv[k.strip()] = v.strip()
    return kv


def check_worker(worker: dict[str, Any]) -> dict[str, Any]:
    wid = str(worker.get("id") or worker.get("host") or "?")
    b64 = base64.b64encode(_POSTURE_SCRIPT.encode("utf-8")).decode("ascii")
    proc = _ssh_run(worker, f"echo {b64} | base64 -d | bash")
    if proc is None or not (proc.stdout or "").strip():
        return {"worker_id": wid, "reachable": False, "findings": ["unreachable"], "risk": "unknown"}

    kv = _parse(proc.stdout)
    ports = [p for p in (kv.get("PORTS") or "").split(",") if p and p not in ("22",)]
    findings: list[str] = []
    if kv.get("P_AUTH") not in ("0", "", None):
        findings.append("ssh_password_auth_enabled")
    if ports:
        findings.append("unexpected_listening_ports:" + ",".join(ports))
    try:
        if int(kv.get("FAILED") or 0) > FAILED_LOGIN_ALERT:
            findings.append("ssh_bruteforce_attempts:" + kv.get("FAILED", "?"))
    except ValueError:
        pass
    try:
        if int(kv.get("SECUPD") or 0) > 0 and kv.get("AUTOUPD") != "active":
            findings.append("pending_security_updates:" + kv.get("SECUPD", "?"))
    except ValueError:
        pass
    advisories: list[str] = []
    if kv.get("FAIL2BAN") == "0":
        advisories.append("fail2ban_absent")
    if kv.get("AUTOUPD") != "active":
        advisories.append("auto_updates_inactive")

    risk = "high" if any(f.startswith(("unexpected_listening_ports", "ssh_bruteforce")) for f in findings) \
        else ("medium" if findings else "ok")
    return {
        "worker_id": wid, "reachable": True, "risk": risk,
        "findings": findings, "advisories": advisories, "raw": kv,
    }


def defense_report() -> dict[str, Any]:
    try:
        from novelfinder.services.cloud_worker_tts import list_workers
        workers = list_workers(enabled_only=True)
    except Exception:
        workers = []
    checks = [check_worker(w) for w in workers]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workers_checked": len(checks),
        "high_risk": sum(1 for c in checks if c.get("risk") == "high"),
        "checks": checks,
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / "worker_defense.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    report["report_path"] = str(out)
    return report


def produce_worker_defense_if_due(root: Path | str = ROOT) -> dict[str, Any]:
    """Throttled fleet defense check for the guardian to call periodically."""
    now = time.time()
    try:
        last = json.loads(THROTTLE_FILE.read_text(encoding="utf-8")).get("last", 0.0)
    except Exception:
        last = 0.0
    if now - float(last) < CHECK_MIN_INTERVAL_SECONDS:
        return {"status": "SKIPPED_THROTTLED"}
    rep = defense_report()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    THROTTLE_FILE.write_text(json.dumps({"last": now}), encoding="utf-8")
    return {"status": "CHECKED", "workers_checked": rep["workers_checked"], "high_risk": rep["high_risk"]}


if __name__ == "__main__":
    print(json.dumps(defense_report(), ensure_ascii=False, indent=2, default=str))
