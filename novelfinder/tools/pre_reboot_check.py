from __future__ import annotations
import json
import os
import socket
import sqlite3
import subprocess
from pathlib import Path
from novelfinder.services.local_media_capabilities import registry_status
from novelfinder.services.installation_integrity import verify_integrity_manifest

ROOT = Path(__file__).resolve().parents[2]


def port_open(port: int, host: str = '127.0.0.1', timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


CORE_LOOPBACK_PORTS = {8501, 8642, 8888, 9150, 11434, 20128, 20131, 20132}


def parse_netstat_listeners(text: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or "LISTEN" not in line.upper():
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        local = parts[1]
        if local.startswith("["):
            end = local.rfind("]:")
            if end < 0:
                continue
            host = local[1:end]
            port_text = local[end + 2:]
        else:
            if ":" not in local:
                continue
            host, port_text = local.rsplit(":", 1)
        try:
            port = int(port_text)
        except ValueError:
            continue
        rows.append({"host": host, "port": port})
    return rows


def evaluate_listener_security(rows: list[dict[str, object]]) -> dict[str, object]:
    unsafe: list[dict[str, object]] = []
    observed: dict[str, list[str]] = {}
    loopback = {"127.0.0.1", "::1", "localhost"}
    for row in rows:
        try:
            port = int(row.get("port") or 0)
        except Exception:
            continue
        if port not in CORE_LOOPBACK_PORTS:
            continue
        host = str(row.get("host") or "").strip()
        observed.setdefault(str(port), []).append(host)
        if host not in loopback:
            unsafe.append({"port": port, "host": host})
    return {"ok": not unsafe, "unsafe": unsafe, "observed": observed}


def live_listener_security() -> dict[str, object]:
    try:
        proc = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=5.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        return {"ok": False, "unsafe": [], "observed": {}, "reason": f"netstat_failed:{type(exc).__name__}"}
    result = evaluate_listener_security(parse_netstat_listeners(proc.stdout or ""))
    if proc.returncode not in (0, None):
        result["ok"] = False
        result["reason"] = f"netstat_exit_{proc.returncode}"
    return result


def evaluate_capabilities(caps: dict) -> dict[str, bool]:
    omni = caps.get('omniroute') or {}
    return {
        'omniroute': bool(omni.get('ready') and omni.get('service_running') and omni.get('verified_ready')),
        'codex_local': bool((caps.get('codex_local') or {}).get('ready')),
        'worker': bool((caps.get('worker') or {}).get('ready')),
        'internet': bool((caps.get('internet') or {}).get('ready')),
        'hermes': bool((caps.get('hermes') or {}).get('ready')),
    }


BROAD_WRITE_SIDS = {"S-1-1-0", "S-1-5-11", "S-1-5-32-545"}
CRITICAL_ACL_PATHS = (
    "data/diagnostics/critical_integrity_manifest.json",
    "INICIAR_NOVELFINDER_NO_BOOT.ps1",
    "INICIAR_SEARXNG_AUTOMATICO.ps1",
    "data/work_control/codex_solo_policy.json",
    "data/work_control/codex_solo_runtime_overrides.json",
    "data/settings/shadow_canary_r43.json",
    "data/settings/evolution_promotion_r44.json",
)


def evaluate_acl_rows(rows: list[dict[str, object]]) -> dict[str, object]:
    unsafe: list[dict[str, object]] = []
    for row in rows:
        sid = str(row.get("sid") or "")
        rights = str(row.get("rights") or "").casefold()
        access = str(row.get("access") or "Allow").casefold()
        if access != "allow" or sid not in BROAD_WRITE_SIDS:
            continue
        if any(token in rights for token in ("write", "modify", "fullcontrol", "delete", "changepermissions", "takeownership")):
            unsafe.append(dict(row))
    return {"ok": not unsafe, "unsafe": unsafe}


def live_critical_acl_security(root: Path) -> dict[str, object]:
    all_rows: list[dict[str, object]] = []
    errors: list[str] = []
    for rel in CRITICAL_ACL_PATHS:
        path = root / rel
        if not path.is_file():
            errors.append(f"missing:{rel}")
            continue
        ps = (
            "$p='" + str(path).replace("'", "''") + "'; "
            "$a=Get-Acl $p; "
            "$a.Access | ForEach-Object { "
            "$sid=''; try{$sid=$_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value}catch{}; "
            "[pscustomobject]@{path=$p;sid=$sid;rights=[string]$_.FileSystemRights;access=[string]$_.AccessControlType;inherited=$_.IsInherited} "
            "} | ConvertTo-Json -Compress"
        )
        try:
            proc = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=8.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:
            errors.append(f"query_failed:{rel}:{type(exc).__name__}")
            continue
        if proc.returncode != 0:
            errors.append(f"query_exit:{rel}:{proc.returncode}")
            continue
        raw = (proc.stdout or "").strip()
        if not raw:
            errors.append(f"query_empty:{rel}")
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            errors.append(f"query_json:{rel}")
            continue
        if isinstance(parsed, dict):
            parsed = [parsed]
        if isinstance(parsed, list):
            all_rows.extend(row for row in parsed if isinstance(row, dict))
    result = evaluate_acl_rows(all_rows)
    result["checked_paths"] = len(CRITICAL_ACL_PATHS) - len([e for e in errors if e.startswith("missing:")])
    result["errors"] = errors
    if errors:
        result["ok"] = False
    return result


EXPECTED_TASKS = {
    'NovelFinder-AutoStart': 'INICIAR_NOVELFINDER_NO_BOOT.ps1',
    'NovelFinder-SearXNG-AutoStart': 'INICIAR_SEARXNG_AUTOMATICO.ps1',
}


def evaluate_scheduled_tasks(rows: list[dict[str, object]], *, old_launcher_exists: bool = False) -> dict[str, object]:
    by_name: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        name = str(row.get('task_name') or '')
        if name:
            by_name.setdefault(name, []).append(row)
    errors: list[str] = []
    for name, script in EXPECTED_TASKS.items():
        matches = by_name.get(name) or []
        if len(matches) != 1:
            errors.append(f'task_count:{name}:{len(matches)}')
            continue
        row = matches[0]
        if not bool(row.get('enabled', True)):
            errors.append(f'task_disabled:{name}')
        if str(row.get('trigger') or '') != 'MSFT_TaskLogonTrigger':
            errors.append(f'task_trigger:{name}')
        if script.casefold() not in str(row.get('arguments') or '').casefold():
            errors.append(f'task_action:{name}')
        if str(row.get('run_level') or '').casefold() not in {'limited', ''}:
            errors.append(f'task_privilege:{name}')
    if by_name.get('NovelFinder-Native-Boot'):
        errors.append('obsolete_task:NovelFinder-Native-Boot')
    if old_launcher_exists:
        errors.append('obsolete_startup_launcher')
    unexpected = sorted(name for name in by_name if name.startswith('NovelFinder-') and name not in EXPECTED_TASKS and name != 'NovelFinder-Native-Boot')
    errors.extend(f'unexpected_task:{name}' for name in unexpected)
    return {'ok': not errors, 'errors': errors, 'expected': sorted(EXPECTED_TASKS), 'observed': sorted(by_name)}


def live_scheduled_task_security(root: Path) -> dict[str, object]:
    ps = (
        "$rows=@(); "
        "Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object {$_.TaskName -match '^NovelFinder-'} | ForEach-Object { "
        "$t=$_; $enabled=[bool]$t.Settings.Enabled; $trigger=''; if($t.Triggers){$trigger=[string]$t.Triggers[0].CimClass.CimClassName}; "
        "foreach($a in $t.Actions){ $rows += [pscustomobject]@{task_name=$t.TaskName;enabled=$enabled;trigger=$trigger;execute=[string]$a.Execute;arguments=[string]$a.Arguments;run_level=[string]$t.Principal.RunLevel} } "
        "}; $rows | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(['powershell.exe','-NoProfile','-Command',ps], capture_output=True, text=True, timeout=8.0, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except Exception as exc:
        return {'ok': False, 'errors': [f'task_query_failed:{type(exc).__name__}']}
    if proc.returncode != 0:
        return {'ok': False, 'errors': [f'task_query_exit:{proc.returncode}']}
    raw=(proc.stdout or '').strip()
    rows=[]
    if raw:
        try:
            parsed=json.loads(raw)
            rows=parsed if isinstance(parsed,list) else [parsed]
        except json.JSONDecodeError:
            return {'ok': False, 'errors': ['task_query_json']}
    startup = Path(os.environ.get('APPDATA') or '') / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs' / 'Startup' / 'NovelFinder-User-Boot.cmd'
    result=evaluate_scheduled_tasks([r for r in rows if isinstance(r,dict)], old_launcher_exists=startup.is_file())
    result['old_launcher_path']=str(startup)
    return result


def sqlite_integrity_status(root: Path) -> dict[str, object]:
    data = Path(root) / 'data'
    rows: list[dict[str, object]] = []
    failures: list[dict[str, object]] = []
    suffixes = {'.sqlite', '.db', '.sqlite3'}
    for path in sorted(p for p in data.rglob('*') if p.is_file() and p.suffix.casefold() in suffixes):
        row: dict[str, object] = {'path': str(path.relative_to(root)).replace('\\','/')}
        try:
            uri = f'file:{path.as_posix()}?mode=ro'
            connection = sqlite3.connect(uri, uri=True, timeout=1.0)
            try:
                value = connection.execute('PRAGMA integrity_check').fetchone()
                status = str(value[0] if value else '')
                row['integrity'] = status
                row['page_count'] = int(connection.execute('PRAGMA page_count').fetchone()[0])
                row['freelist_count'] = int(connection.execute('PRAGMA freelist_count').fetchone()[0])
            finally:
                connection.close()
            if status.casefold() != 'ok':
                failures.append(dict(row))
        except Exception as exc:
            row['error'] = type(exc).__name__
            failures.append(dict(row))
        rows.append(row)
    return {'ok': not failures, 'checked': len(rows), 'failures': failures, 'databases': rows}


def critical_integrity_status(root: Path) -> dict[str, object]:
    path = root / "data" / "diagnostics" / "critical_integrity_manifest.json"
    if not path.is_file():
        return {"ok": False, "reason": "manifest_missing", "path": str(path)}
    try:
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"ok": False, "reason": f"manifest_unreadable:{type(exc).__name__}", "path": str(path)}
    result = verify_integrity_manifest(root, manifest)
    result["path"] = str(path)
    return result


def main() -> int:
    deps = {
        'boot_script': ROOT / 'INICIAR_NOVELFINDER_NO_BOOT.ps1',
        'python': ROOT / 'venv' / 'Scripts' / 'python.exe',
        'hermes': ROOT / 'sidecars' / 'hermes' / 'runtime-venv' / 'Scripts' / 'hermes.exe',
        'tor': ROOT / 'tools' / 'tor' / 'tor' / 'tor.exe',
    }
    dep_state = {k: v.is_file() for k, v in deps.items()}
    ports = {str(p): port_open(p) for p in (11434, 8642, 9150, 20128, 8501)}
    caps = registry_status().get('capabilities', {})
    critical = evaluate_capabilities(caps)
    network_security = live_listener_security()
    integrity = critical_integrity_status(ROOT)
    acl_security = live_critical_acl_security(ROOT)
    scheduled_tasks = live_scheduled_task_security(ROOT)
    sqlite_health = sqlite_integrity_status(ROOT)
    ok = all(dep_state.values()) and all(ports.values()) and all(critical.values()) and bool(network_security.get('ok')) and bool(integrity.get('ok')) and bool(acl_security.get('ok')) and bool(scheduled_tasks.get('ok')) and bool(sqlite_health.get('ok'))
    print(json.dumps({'ok': ok, 'dependencies': dep_state, 'ports': ports, 'critical': critical, 'network_security': network_security, 'integrity': integrity, 'acl_security': acl_security, 'scheduled_tasks': scheduled_tasks, 'sqlite_health': sqlite_health}, ensure_ascii=True, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
