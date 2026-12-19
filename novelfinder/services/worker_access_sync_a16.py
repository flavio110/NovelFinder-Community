"""Keep worker SSH access locked to the CURRENT public IP as it changes.

The cloud worker's security group allows SSH only from the operator's public IP
(a /32). On a dynamic ISP address that IP changes and access breaks. This module
detects the current public IP and updates the security group so exactly the
current IP is allowed on port 22 -- secure (never opens to the world) AND
resilient (survives IP changes). Meant to be called periodically (the guardian
does this) and/or right before connecting.

Only touches SSH (port 22) /32 rules it manages; leaves any other rules alone,
and always ADDS the current IP before removing stale ones (never locks out).
"""
from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

ROOT = derive_project_root()
AWS_EXE = Path(r"C:\Users\User\AppData\Local\Programs\Amazon\AWSCLIV2\aws.exe")
SGID_FILE = ROOT / "config" / "cloud_workers" / "_aws_sgid.txt"
DEFAULT_PROFILE = "novelfinder"
DEFAULT_REGION = "us-east-1"


def current_public_ip(timeout: float = 12.0) -> str:
    for url in ("https://api.ipify.org", "https://checkip.amazonaws.com"):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                ip = r.read().decode("ascii", "replace").strip()
            # basic sanity: 4 dotted octets
            parts = ip.split(".")
            if len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
                return ip
        except Exception:
            continue
    return ""


def _aws(args: list[str], region: str, profile: str, timeout: float = 30.0) -> tuple[int, str, str]:
    exe = str(AWS_EXE) if AWS_EXE.is_file() else "aws"
    try:
        proc = subprocess.run(
            [exe, *args, "--region", region, "--profile", profile, "--output", "json"],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except Exception as exc:  # noqa: BLE001
        return 1, "", f"{type(exc).__name__}: {exc}"


def _read_sgid() -> str:
    try:
        raw = SGID_FILE.read_text(encoding="utf-8-sig")  # utf-8-sig strips any BOM
        line = raw.strip().splitlines()[-1].replace("SGID=", "").strip()
        return line.lstrip("﻿").strip()
    except Exception:
        return ""


def _ssh_cidrs(sg_id: str, region: str, profile: str) -> list[str]:
    code, out, _ = _aws(
        ["ec2", "describe-security-groups", "--group-ids", sg_id,
         "--query", "SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[].CidrIp"],
        region, profile,
    )
    if code != 0:
        return []
    try:
        return [str(c) for c in (json.loads(out) or [])]
    except json.JSONDecodeError:
        return []


def sync_ssh_access(sg_id: str = "", *, region: str = DEFAULT_REGION, profile: str = DEFAULT_PROFILE) -> dict[str, Any]:
    sg_id = sg_id or _read_sgid()
    if not sg_id:
        return {"status": "NO_SG", "changed": False}
    ip = current_public_ip()
    if not ip:
        return {"status": "NO_PUBLIC_IP", "changed": False}
    want = f"{ip}/32"

    existing = _ssh_cidrs(sg_id, region, profile)
    added = False
    removed: list[str] = []

    if want not in existing:
        code, _, err = _aws(
            ["ec2", "authorize-security-group-ingress", "--group-id", sg_id,
             "--protocol", "tcp", "--port", "22", "--cidr", want],
            region, profile,
        )
        if code != 0 and "Duplicate" not in err:
            return {"status": "AUTHORIZE_FAILED", "changed": False, "error": err.strip()[:200], "current_ip": ip}
        added = True

    # Only after the current IP is allowed, retire stale single-host rules.
    for cidr in existing:
        if cidr == want:
            continue
        if cidr.endswith("/32"):  # only revoke single-host rules we manage
            code, _, _ = _aws(
                ["ec2", "revoke-security-group-ingress", "--group-id", sg_id,
                 "--protocol", "tcp", "--port", "22", "--cidr", cidr],
                region, profile,
            )
            if code == 0:
                removed.append(cidr)

    return {
        "status": "SYNCED", "changed": bool(added or removed),
        "current_ip": ip, "allowed": want, "added": added, "removed": removed, "sg_id": sg_id,
    }


_THROTTLE_FILE = ROOT / "data" / "diagnostics" / "security" / "access_sync_throttle.json"
_SYNC_MIN_INTERVAL_SECONDS = 300.0  # at most once/5min


def produce_access_sync_if_due() -> dict[str, Any]:
    """Throttled IP-sync for the guardian to call periodically. Fails soft when
    AWS credentials are expired (the guardian keeps running regardless)."""
    import time
    now = time.time()
    try:
        last = json.loads(_THROTTLE_FILE.read_text(encoding="utf-8")).get("last", 0.0)
    except Exception:
        last = 0.0
    if now - float(last) < _SYNC_MIN_INTERVAL_SECONDS:
        return {"status": "SKIPPED_THROTTLED"}
    result = sync_ssh_access()
    try:
        _THROTTLE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _THROTTLE_FILE.write_text(json.dumps({"last": now}), encoding="utf-8")
    except OSError:
        pass
    return result


if __name__ == "__main__":
    print(json.dumps(sync_ssh_access(), ensure_ascii=False, indent=2, default=str))
