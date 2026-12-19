from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable
import base64
import json
import os
import subprocess
import time

VERSION = "1.0.1-installer-process-guard-r1.5.4"


@dataclass(frozen=True)
class ProcessRecord:
    pid: int
    parent_pid: int
    name: str
    executable: str
    commandline: str


def _norm(value: str) -> str:
    return str(value or "").replace("/", "\\").casefold()


def process_is_novelfinder(record: ProcessRecord, root: Path | str, protected_pids: Iterable[int] = ()) -> bool:
    protected = {int(value) for value in protected_pids}
    if int(record.pid) <= 0 or int(record.pid) in protected:
        return False
    root_text = _norm(str(Path(root)))
    command = _norm(record.commandline)
    executable = _norm(record.executable)
    joined = command + " " + executable
    if root_text not in joined:
        return False
    signatures = (
        "-m streamlit run app.py",
        "streamlit run app.py",
        "novelfinder.services.windows_launcher",
        "novelfinder.services.continuous_learning",
        "novelfinder.services.resource_intelligence_autopilot",
        "novelfinder.services.maintenance_autopilot",
        "iniciar_cerebro_continuo",
        "abrir_app.bat",
        "cerebro_continuo",
    )
    return any(signature in joined for signature in signatures)


def selected_tree(records: Iterable[ProcessRecord], root: Path | str, protected_pids: Iterable[int] = ()) -> set[int]:
    rows = list(records)
    protected = {int(value) for value in protected_pids}
    selected = {int(row.pid) for row in rows if process_is_novelfinder(row, root, protected)}
    changed = True
    while changed:
        changed = False
        for row in rows:
            pid = int(row.pid)
            if pid <= 0 or pid in protected or pid in selected:
                continue
            if int(row.parent_pid) in selected:
                selected.add(pid)
                changed = True
    return selected


def launcher_semantically_valid(text: str) -> bool:
    low = str(text or "").casefold()
    return "python_exe" in low and "-m streamlit run app.py" in low and "app.py" in low


def patch_launcher_text(text: str) -> tuple[str, bool]:
    original = str(text or "")
    if not launcher_semantically_valid(original):
        raise RuntimeError("ABRIR_APP.bat nao possui o contrato minimo esperado")
    if "novelfinder.services.resource_intelligence_autopilot" in original.casefold():
        return original, False
    newline = "\r\n" if "\r\n" in original else "\n"
    lines = original.splitlines()
    anchor = next((i for i, line in enumerate(lines) if "-m streamlit run app.py" in line.casefold()), -1)
    if anchor < 0:
        raise RuntimeError("ancora do Streamlit nao encontrada em ABRIR_APP.bat")
    block = [
        "REM NOVELFINDER_RESOURCE_INTELLIGENCE_AUTOPILOT_R15",
        "echo.",
        "echo [AUTOPILOT] Iniciando Resource Intelligence Autopilot...",
        '"%PYTHON_EXE%" -m novelfinder.services.resource_intelligence_autopilot --root "%CD%" --ensure-background >nul 2>nul',
        'if "%ERRORLEVEL%"=="0" (',
        "  echo [OK] Resource Intelligence Autopilot ativo em segundo plano.",
        ") else (",
        "  echo [AVISO] Autopilot nao confirmou a inicializacao; a interface continuara normalmente.",
        ")",
        "echo.",
    ]
    suffix = newline if original.endswith(("\n", "\r")) else ""
    return newline.join(lines[:anchor] + block + lines[anchor:]) + suffix, True


def _decode_windows_output(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    raw = bytes(data)
    if not raw:
        return ""
    if len(raw) >= 4 and raw.count(b"\x00") >= max(2, len(raw) // 5):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                pass
    for encoding in ("utf-8-sig", "cp850", "cp437", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="replace")


def _decode_b64_utf8(value: bytes | str | None) -> str:
    text = _decode_windows_output(value).strip()
    if not text:
        return ""
    for candidate in reversed([line.strip() for line in text.splitlines() if line.strip()]):
        try:
            return base64.b64decode(candidate.encode("ascii"), validate=True).decode("utf-8", errors="replace")
        except Exception:
            continue
    return ""


def _run_powershell_b64(script: str, *, timeout: int) -> tuple[int, str, str]:
    wrapper = "$ErrorActionPreference='Stop';\n" + (
        "try {\n"
        "  $value = & {\n" + script + "\n  }\n"
        "  if ($null -eq $value) { $value = '' }\n"
        "  $text = [string]$value\n"
        "  $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)\n"
        "  [Console]::Out.WriteLine([Convert]::ToBase64String($bytes))\n"
        "  exit 0\n"
        "} catch {\n"
        "  $msg = [string]$_.Exception.Message\n"
        "  $bytes = [System.Text.Encoding]::UTF8.GetBytes($msg)\n"
        "  [Console]::Error.WriteLine([Convert]::ToBase64String($bytes))\n"
        "  exit 1\n"
        "}\n"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapper],
        capture_output=True,
        text=False,
        timeout=timeout,
        check=False,
    )
    return int(completed.returncode), _decode_b64_utf8(completed.stdout), _decode_b64_utf8(completed.stderr)


def _record_from_mapping(item: dict[str, Any]) -> ProcessRecord:
    return ProcessRecord(
        pid=int(item.get("pid") or 0),
        parent_pid=int(item.get("parent_pid") or 0),
        name=str(item.get("name") or ""),
        executable=str(item.get("executable") or ""),
        commandline=str(item.get("commandline") or ""),
    )


def _json_value(script: str, *, timeout: int) -> Any:
    code, raw, error = _run_powershell_b64(script, timeout=timeout)
    if code != 0:
        raise RuntimeError(error or "consulta PowerShell falhou")
    if not raw.strip():
        return None
    try:
        return json.loads(raw.lstrip("\ufeff"))
    except Exception as exc:
        raise RuntimeError("consulta PowerShell retornou JSON invalido") from exc


def _powershell_processes() -> list[ProcessRecord]:
    script = r'''$rows = Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object {
  [PSCustomObject]@{
    pid=[int]$_.ProcessId
    parent_pid=[int]$_.ParentProcessId
    name=[string]$_.Name
    executable=[string]$_.ExecutablePath
    commandline=[string]$_.CommandLine
  }
}
$rows | ConvertTo-Json -Compress -Depth 3'''
    value = _json_value(script, timeout=35)
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    return [_record_from_mapping(item) for item in items if isinstance(item, dict)]


def _process_by_pid(pid: int) -> ProcessRecord | None:
    pid = int(pid)
    if pid <= 0:
        return None
    script = rf'''$p = Get-CimInstance Win32_Process -Filter "ProcessId={pid}" -ErrorAction Stop
if ($null -eq $p) {{ 'null' }} else {{
  [PSCustomObject]@{{
    pid=[int]$p.ProcessId
    parent_pid=[int]$p.ParentProcessId
    name=[string]$p.Name
    executable=[string]$p.ExecutablePath
    commandline=[string]$p.CommandLine
  }} | ConvertTo-Json -Compress -Depth 3
}}'''
    try:
        value = _json_value(script, timeout=15)
    except Exception:
        return None
    return _record_from_mapping(value) if isinstance(value, dict) else None


def _ancestor_chain(records: Iterable[ProcessRecord], pid: int) -> set[int]:
    mapping = {int(row.pid): int(row.parent_pid) for row in records}
    protected: set[int] = set()
    current = int(pid)
    while current > 0 and current not in protected:
        protected.add(current)
        current = int(mapping.get(current) or 0)
    return protected


def _port_8501_owners() -> set[int]:
    script = r'''$v = @(Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
$v | ConvertTo-Json -Compress'''
    try:
        value = _json_value(script, timeout=20)
    except Exception:
        return set()
    if value is None:
        return set()
    values = value if isinstance(value, list) else [value]
    result: set[int] = set()
    for item in values:
        try:
            pid = int(item or 0)
        except (TypeError, ValueError):
            continue
        if pid > 0:
            result.add(pid)
    return result


def _stop_pid_tree(pid: int) -> None:
    if int(pid) <= 0:
        return
    subprocess.run(
        ["taskkill.exe", "/PID", str(int(pid)), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=20,
    )


def quiesce_novelfinder(root: Path | str, *, rounds: int = 6, wait_seconds: float = 1.0) -> dict[str, Any]:
    root = Path(root).resolve()
    if os.name != "nt":
        return {
            "version": VERSION,
            "platform": os.name,
            "killed_pids": [],
            "port_8501_free": True,
            "status": "not_windows_simulation",
            "encoding_safe": True,
            "transport": "base64_utf8",
        }

    killed: list[int] = []
    inventory_warning = ""
    for _ in range(max(1, int(rounds))):
        try:
            records = _powershell_processes()
        except Exception as exc:
            records = []
            inventory_warning = f"inventario_completo_indisponivel:{type(exc).__name__}"

        protected = _ancestor_chain(records, os.getpid()) if records else {os.getpid()}
        selected = selected_tree(records, root, protected) if records else set()
        owners = _port_8501_owners()
        by_pid = {int(row.pid): row for row in records}
        foreign: list[str] = []

        for pid in sorted(owners):
            if pid in protected:
                foreign.append(f"{pid}:processo_do_instalador")
                continue
            row = by_pid.get(pid) or _process_by_pid(pid)
            if row is None:
                foreign.append(f"{pid}:desconhecido")
                continue
            if process_is_novelfinder(row, root, protected):
                selected.add(pid)
            elif pid not in selected:
                foreign.append(f"{pid}:{row.name or 'desconhecido'}")

        if foreign:
            raise RuntimeError(
                "porta 8501 pertence a processo que nao foi confirmado como NovelFinder: " + ", ".join(foreign)
            )

        if not selected and not owners:
            break

        parent_map = {int(row.pid): int(row.parent_pid) for row in records}
        selected_roots = [pid for pid in selected if parent_map.get(pid, 0) not in selected]
        for pid in sorted(set(selected_roots or selected)):
            if pid in protected:
                continue
            _stop_pid_tree(pid)
            killed.append(pid)
        time.sleep(max(0.25, float(wait_seconds)))

    final_owners = _port_8501_owners()
    if final_owners:
        details: list[str] = []
        for pid in sorted(final_owners):
            row = _process_by_pid(pid)
            details.append(f"{pid}:{row.name if row else 'desconhecido'}")
        raise RuntimeError("porta 8501 permaneceu ativa apos encerramento padrao: " + ",".join(details))

    remaining: list[int] = []
    try:
        final_records = _powershell_processes()
        protected = _ancestor_chain(final_records, os.getpid())
        remaining = sorted(selected_tree(final_records, root, protected))
    except Exception:
        pass

    return {
        "version": VERSION,
        "platform": "windows",
        "killed_pids": sorted(set(killed)),
        "remaining_background_pids": remaining,
        "port_8501_free": True,
        "status": "ok",
        "encoding_safe": True,
        "transport": "base64_utf8",
        "inventory_warning": inventory_warning,
    }


__all__ = [
    "ProcessRecord",
    "VERSION",
    "launcher_semantically_valid",
    "patch_launcher_text",
    "process_is_novelfinder",
    "quiesce_novelfinder",
    "selected_tree",
]
