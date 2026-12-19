from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.13.11.1-resource-runtime-installer-unified-fabric-hotfix-1"
OMNIROUTE_VERSION = "3.8.50"
OMNIROUTE_DOCKER_IMAGE = "diegosouzapw/omniroute:latest"
OMNIROUTE_DOCKER_CONTAINER = "novelfinder-omniroute"
OMNIROUTE_PORT = 20128


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _secure_runtime_env() -> dict[str, str]:
    try:
        from novelfinder.services.api_credentials import apply_api_credentials_to_environment
        apply_api_credentials_to_environment(overwrite=False)
    except Exception:
        pass
    env = dict(os.environ)
    env["PORT"] = str(OMNIROUTE_PORT)
    env["OMNIROUTE_SERVER_HOST"] = "127.0.0.1"
    env["REQUIRE_API_KEY"] = "false"
    env.setdefault("MODELS_DEV_SYNC_ENABLED", "1")
    return env


def _health_ready(timeout: float = 0.5) -> bool:
    try:
        import urllib.request
        req = urllib.request.Request(f"http://127.0.0.1:{OMNIROUTE_PORT}/api/monitoring/health", headers={"Accept":"application/json"})
        with urllib.request.urlopen(req, timeout=max(0.5, float(timeout))) as response:
            return int(getattr(response, "status", 200)) < 500
    except Exception:
        return False


def _node_version() -> dict[str, Any]:
    node = _which("node")
    if not node:
        return {"present": False, "supported_minimum": False, "version": ""}
    try:
        proc = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=8)
        text = str(proc.stdout or proc.stderr or "").strip().lstrip("v")
        parts = []
        for raw in text.split(".")[:3]:
            try: parts.append(int(raw))
            except Exception: parts.append(0)
        while len(parts) < 3: parts.append(0)
        supported = tuple(parts) >= (22, 22, 2) if parts[0] == 22 else parts[0] >= 24
        return {"present": True, "supported_minimum": supported, "version": text}
    except Exception as exc:
        return {"present": True, "supported_minimum": False, "version": "", "error_type": type(exc).__name__}


def _port_open(host: str = "127.0.0.1", port: int = OMNIROUTE_PORT, timeout: float = 0.1) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=max(0.1, float(timeout))):
            return True
    except OSError:
        return False


def _which(name: str) -> str:
    found = shutil.which(name)
    if found:
        return str(found)
    if os.name == "nt":
        for suffix in (".cmd", ".exe", ".bat"):
            found = shutil.which(name + suffix)
            if found:
                return str(found)
    return ""


def _batch_line(executable: str, *args: str) -> str:
    # list2cmdline is safe here because the resulting text is written into a
    # .cmd file and parsed directly by cmd.exe. It is NOT passed as a nested
    # /c argument, which was the A1.13.10 failure on Program Files paths.
    return "call " + subprocess.list2cmdline([str(executable), *[str(x) for x in args]])


def _write_batch_shim(root: Path, executable: str, args: list[str], label: str) -> Path:
    folder = root / "data" / "diagnostics" / "a113_completion" / "runtime_shims"
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in label) or "runtime"
    path = folder / f"{safe}.cmd"
    text = "@echo off\r\n" + _batch_line(executable, *args) + "\r\nexit /b %ERRORLEVEL%\r\n"
    path.write_text(text, encoding="utf-8", newline="")
    return path


def _cmd_for_shim(shim: Path) -> list[str]:
    return [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/c", str(shim)]


def _npm_direct_components(npm_path: str) -> tuple[str, str]:
    npm = Path(str(npm_path))
    node_candidates = [npm.parent / "node.exe"]
    found_node = shutil.which("node.exe") or shutil.which("node")
    if found_node:
        node_candidates.append(Path(found_node))
    cli_candidates = [
        npm.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
        npm.parent.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
    ]
    node = next((p for p in node_candidates if p.is_file()), None)
    cli = next((p for p in cli_candidates if p.is_file()), None)
    return (str(node) if node else "", str(cli) if cli else "")


def _npm_invocation(root: Path, npm_path: str, args: list[str], *, label: str) -> dict[str, Any]:
    npm = str(npm_path)
    lower = npm.casefold()
    if lower.endswith((".cmd", ".bat")):
        node, cli = _npm_direct_components(npm)
        if node and cli:
            return {
                "mode": "node_npm_cli",
                "argv": [node, cli, *[str(x) for x in args]],
                "node": node,
                "npm_cli_js": cli,
                "batch_shim": "",
            }
        shim = _write_batch_shim(root, npm, [str(x) for x in args], label)
        return {
            "mode": "batch_shim_file",
            "argv": _cmd_for_shim(shim),
            "node": "",
            "npm_cli_js": "",
            "batch_shim": str(shim),
        }
    return {
        "mode": "direct_executable",
        "argv": [npm, *[str(x) for x in args]],
        "node": "",
        "npm_cli_js": "",
        "batch_shim": "",
    }


def _run_npm(root: Path, npm_path: str, args: list[str], *, label: str, timeout: float) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    invocation = _npm_invocation(root, npm_path, args, label=label)
    proc = subprocess.run(
        list(invocation["argv"]),
        cwd=str(root),
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    public = {k: v for k, v in invocation.items() if k != "argv"}
    return proc, public


def _discover_omniroute(root: Path, npm_path: str) -> tuple[str, dict[str, Any]]:
    found = _which("omniroute")
    if found:
        return found, {"source": "PATH"}
    try:
        proc, meta = _run_npm(root, npm_path, ["prefix", "-g"], label="npm_prefix_a113101", timeout=45)
        prefix = str(proc.stdout or "").strip().splitlines()
        prefix_value = prefix[-1].strip() if prefix else ""
        if proc.returncode == 0 and prefix_value:
            base = Path(prefix_value)
            candidates = [
                base / "omniroute.cmd",
                base / "omniroute.exe",
                base / "omniroute.bat",
                base / "bin" / "omniroute.cmd",
                base / "bin" / "omniroute.exe",
                base / "bin" / "omniroute",
            ]
            for candidate in candidates:
                if candidate.is_file():
                    return str(candidate), {"source": "npm_prefix", "prefix": prefix_value, "npm_invocation": meta}
        return "", {
            "source": "npm_prefix",
            "returncode": int(proc.returncode),
            "stderr_tail": str(proc.stderr or "")[-800:],
            "npm_invocation": meta,
        }
    except Exception as exc:
        return "", {"source": "npm_prefix", "error_type": type(exc).__name__}


def _start_omniroute(root: Path, command: str) -> dict[str, Any]:
    log = root / "data" / "diagnostics" / "a113_completion" / "omniroute_runtime.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    lower = str(command).casefold()
    if os.name == "nt" and lower.endswith((".cmd", ".bat")):
        shim = _write_batch_shim(root, command, ["--no-open"], "start_omniroute_a113101")
        argv = _cmd_for_shim(shim)
        invocation_mode = "batch_shim_file"
        shim_path = str(shim)
    else:
        argv = [str(command), "--no-open"]
        invocation_mode = "direct_executable"
        shim_path = ""
    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "env": _secure_runtime_env(),
        "stdin": subprocess.DEVNULL,
    }
    handle = log.open("ab", buffering=0)
    try:
        kwargs["stdout"] = handle
        kwargs["stderr"] = subprocess.STDOUT
        if os.name == "nt":
            flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            flags |= int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if flags:
                kwargs["creationflags"] = flags
        proc = subprocess.Popen(argv, **kwargs)
    finally:
        handle.close()
    deadline = time.time() + 150.0
    port_seen = False
    while time.time() < deadline:
        if _port_open():
            port_seen = True
            if _health_ready(timeout=2.0):
                return {
                    "status": "STARTED_HEALTHY", "pid": int(proc.pid), "runtime_log": str(log),
                    "invocation_mode": invocation_mode, "batch_shim": shim_path,
                    "loopback_host_requested": True, "health_ready": True,
                }
        if proc.poll() is not None:
            return {
                "status": "START_FAILED", "returncode": int(proc.returncode or 0), "runtime_log": str(log),
                "invocation_mode": invocation_mode, "batch_shim": shim_path,
            }
        time.sleep(0.5)
    return {
        "status": "STARTED_PORT_HEALTH_PENDING" if port_seen else "START_TIMEOUT",
        "pid": int(proc.pid), "runtime_log": str(log),
        "invocation_mode": invocation_mode, "batch_shim": shim_path,
        "loopback_host_requested": True, "health_ready": False,
    }


def _wait_port(seconds: float = 25.0) -> bool:
    deadline = time.time() + max(1.0, float(seconds))
    while time.time() < deadline:
        if _port_open():
            return True
        time.sleep(0.5)
    return _port_open()


def _listener_pids() -> list[int]:
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=12)
        found: set[int] = set()
        needle = f":{OMNIROUTE_PORT}"
        for line in str(proc.stdout or "").splitlines():
            text = line.strip()
            if needle not in text or "LISTENING" not in text.upper():
                continue
            parts = text.split()
            if parts and parts[-1].isdigit():
                found.add(int(parts[-1]))
        return sorted(found)
    except Exception:
        return []


def _listener_bindings() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=12)
        rows: list[dict[str, Any]] = []
        needle = f":{OMNIROUTE_PORT}"
        for line in str(proc.stdout or "").splitlines():
            text = line.strip()
            if needle not in text or "LISTENING" not in text.upper():
                continue
            parts = text.split()
            if len(parts) < 5 or not parts[-1].isdigit():
                continue
            rows.append({"local": parts[1], "pid": int(parts[-1])})
        return rows
    except Exception:
        return []


def _binding_is_loopback(local: str) -> bool:
    text = str(local or "").strip().casefold()
    return text.startswith("127.0.0.1:") or text.startswith("[::1]:") or text.startswith("::1:") or text.startswith("localhost:")


def _loopback_binding_proof() -> dict[str, Any]:
    rows = _listener_bindings()
    if os.name != "nt":
        active = _port_open()
        return {"active": active, "loopback_only": active, "bindings": []}
    return {
        "active": bool(rows),
        "loopback_only": bool(rows) and all(_binding_is_loopback(str(row.get("local") or "")) for row in rows),
        "bindings": rows,
    }


def _omniroute_process_rows() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    powershell = _which("powershell") or _which("pwsh")
    if not powershell:
        return []
    script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "$rows = Get-CimInstance Win32_Process | Where-Object { "
        "$_.ProcessId -ne $PID -and $_.Name -notmatch '^(powershell|pwsh)\\.exe$' -and "
        "(($_.CommandLine -match '(?i)omniroute') -or ($_.ExecutablePath -match '(?i)omniroute')) }; "
        "$rows | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=15)
        raw = str(proc.stdout or "").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        out: list[dict[str, Any]] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                pid = int(item.get("ProcessId") or 0)
            except Exception:
                pid = 0
            if pid > 0:
                out.append({
                    "pid": pid,
                    "parent_pid": int(item.get("ParentProcessId") or 0),
                    "name": str(item.get("Name") or ""),
                    "command_line": str(item.get("CommandLine") or "")[:500],
                })
        return out
    except Exception:
        return []


def _kill_pid_tree(pid: int) -> bool:
    if os.name != "nt" or int(pid) <= 0:
        return False
    try:
        proc = subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, text=True, timeout=20)
        return proc.returncode == 0
    except Exception:
        return False


def stop_omniroute_listener() -> dict[str, Any]:
    rounds: list[dict[str, Any]] = []
    stopped: set[int] = set()
    failed: set[int] = set()
    for round_index in range(4):
        listener_pids = _listener_pids()
        process_rows = _omniroute_process_rows()
        candidate_pids = set(listener_pids) | {int(row.get("pid") or 0) for row in process_rows if int(row.get("pid") or 0) > 0}
        round_stopped: list[int] = []
        round_failed: list[int] = []
        for pid in sorted(candidate_pids, reverse=True):
            if _kill_pid_tree(pid):
                stopped.add(pid)
                round_stopped.append(pid)
            else:
                failed.add(pid)
                round_failed.append(pid)
        deadline = time.time() + 5.0
        while time.time() < deadline and _port_open():
            time.sleep(0.25)
        rounds.append({
            "round": round_index + 1,
            "listener_pids": listener_pids,
            "omniroute_process_pids": [int(row.get("pid") or 0) for row in process_rows],
            "stopped": round_stopped,
            "failed": round_failed,
            "port_active_after": _port_open(),
        })
        if not _port_open():
            break
        time.sleep(0.5)
    return {
        "status": "PASS" if not _port_open() else "PORT_STILL_ACTIVE",
        "listener_pids": _listener_pids(),
        "stopped": sorted(stopped),
        "failed": sorted(failed),
        "rounds": rounds,
        "port_active_after": _port_open(),
    }


def ensure_omniroute_healthy(root: Path | str, *, repair: bool = False) -> dict[str, Any]:
    root = Path(root).resolve()
    proof = _loopback_binding_proof()
    active = bool(proof.get("active"))
    loopback = bool(proof.get("loopback_only"))
    healthy = bool(_health_ready(timeout=2.0)) if active else False
    if active and loopback and healthy:
        return {
            "status": "HEALTHY_NO_ACTION",
            "runtime_active": True,
            "health_ready": True,
            "loopback_bound": True,
            "repair_requested": bool(repair),
            "repair_performed": False,
            "binding_proof": proof,
        }
    if not repair:
        return {
            "status": "REPAIR_NEEDED",
            "runtime_active": bool(active and loopback),
            "health_ready": healthy,
            "loopback_bound": loopback,
            "repair_requested": False,
            "repair_performed": False,
            "binding_proof": proof,
        }
    result = restart_omniroute_secure(root)
    return {
        **result,
        "repair_requested": True,
        "repair_performed": True,
    }


def restart_omniroute_secure(root: Path | str) -> dict[str, Any]:
    root = Path(root).resolve()
    npm = _which("npm")
    command = _which("omniroute")
    discovery: dict[str, Any] = {"source": "PATH"} if command else {}
    if not command and npm:
        command, discovery = _discover_omniroute(root, npm)
    if not command:
        proof = _loopback_binding_proof()
        return {"status": "COMMAND_NOT_FOUND", "runtime_active": bool(proof.get("active")), "loopback_bound": bool(proof.get("loopback_only")), "binding_proof": proof, "loopback_host_requested": True}
    before = {
        "port_active": _port_open(),
        "health_ready": _health_ready(timeout=2.0),
        "listener_pids": _listener_pids(),
        "binding_proof": _loopback_binding_proof(),
        "omniroute_processes": _omniroute_process_rows(),
    }
    stopped = stop_omniroute_listener() if before["port_active"] or before["omniroute_processes"] else {"status": "NOT_RUNNING", "listener_pids": [], "rounds": []}
    if _port_open():
        proof = _loopback_binding_proof()
        return {
            "status": "STOP_FAILED_RESPAWN_DETECTED",
            "runtime_active": True,
            "loopback_bound": bool(proof.get("loopback_only")),
            "binding_proof": proof,
            "before": before,
            "stop": stopped,
            "command_discovery": discovery,
        }
    started = _start_omniroute(root, command)
    active = _port_open()
    healthy = _health_ready(timeout=6.0) if active else False
    proof = _loopback_binding_proof()
    loopback_bound = bool(proof.get("loopback_only"))
    if active and not loopback_bound:
        insecure_stop = stop_omniroute_listener()
        return {
            "status": "ACTIVE_NON_LOOPBACK_REJECTED",
            "runtime_active": False,
            "health_ready": False,
            "loopback_bound": False,
            "loopback_host_requested": True,
            "binding_proof": proof,
            "insecure_runtime_stop": insecure_stop,
            "before": before,
            "stop": stopped,
            "start": started,
            "command_discovery": discovery,
            "node": _node_version(),
        }
    return {
        "status": "ACTIVE_HEALTHY_LOOPBACK" if active and healthy and loopback_bound else "ACTIVE_HEALTH_PENDING_LOOPBACK" if active and loopback_bound else "START_FAILED",
        "runtime_active": bool(active and loopback_bound),
        "health_ready": healthy,
        "loopback_bound": loopback_bound,
        "loopback_host_requested": True,
        "binding_proof": proof,
        "before": before,
        "stop": stopped,
        "start": started,
        "command_discovery": discovery,
        "node": _node_version(),
    }


def _docker_fallback(root: Path) -> dict[str, Any]:
    docker = _which("docker")
    if not docker:
        return {"status": "DOCKER_NOT_FOUND", "runtime_active": False}
    try:
        inspected = subprocess.run(
            [docker, "ps", "-a", "--filter", f"name=^/{OMNIROUTE_DOCKER_CONTAINER}$", "--format", "{{.Names}}"],
            cwd=str(root), capture_output=True, text=True, timeout=20,
        )
        exists = OMNIROUTE_DOCKER_CONTAINER in str(inspected.stdout or "").splitlines()
        if exists:
            cmd = [docker, "start", OMNIROUTE_DOCKER_CONTAINER]
        else:
            cmd = [
                docker, "run", "-d", "--name", OMNIROUTE_DOCKER_CONTAINER,
                "--restart", "unless-stopped", "-p", f"{OMNIROUTE_PORT}:{OMNIROUTE_PORT}",
                OMNIROUTE_DOCKER_IMAGE,
            ]
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=420)
        if proc.returncode != 0:
            return {
                "status": "DOCKER_START_FAILED", "runtime_active": False,
                "returncode": int(proc.returncode), "stderr_tail": str(proc.stderr or "")[-1200:],
            }
        active = _wait_port(30.0)
        return {
            "status": "ACTIVE" if active else "DOCKER_PORT_TIMEOUT",
            "runtime_active": active, "install_method": "docker",
            "container_name": OMNIROUTE_DOCKER_CONTAINER, "image": OMNIROUTE_DOCKER_IMAGE,
            "container_existed_before": bool(exists),
            "container_created": bool(not exists and proc.returncode == 0),
            "container_started_existing": bool(exists and proc.returncode == 0),
        }
    except Exception as exc:
        return {"status": "DOCKER_EXCEPTION", "runtime_active": False, "error_type": type(exc).__name__}


def uninstall_omniroute(root: Path | str) -> dict[str, Any]:
    root = Path(root).resolve()
    npm = _which("npm")
    if not npm:
        return {"version": VERSION, "status": "NPM_NOT_FOUND", "uninstalled": False}
    try:
        proc, meta = _run_npm(root, npm, ["uninstall", "-g", "omniroute"], label="npm_uninstall_omniroute_a113101", timeout=180)
        return {
            "version": VERSION,
            "status": "UNINSTALLED" if proc.returncode == 0 else "UNINSTALL_FAILED",
            "uninstalled": proc.returncode == 0,
            "returncode": int(proc.returncode),
            "npm_invocation": meta,
            "stderr_tail": str(proc.stderr or "")[-1200:],
            "stdout_tail": str(proc.stdout or "")[-1200:],
        }
    except Exception as exc:
        return {"version": VERSION, "status": "UNINSTALL_EXCEPTION", "uninstalled": False, "error_type": type(exc).__name__}


def install_omniroute(root: Path | str, *, allow_network: bool = False) -> dict[str, Any]:
    root = Path(root).resolve()
    result: dict[str, Any] = {
        "version": VERSION,
        "requested_version": OMNIROUTE_VERSION,
        "port": OMNIROUTE_PORT,
        "network_install_allowed": bool(allow_network),
        "installed_now": False,
        "resident_runtime_requested": True,
        "a11310_nested_cmd_quoting_removed": True,
        "loopback_host_required": True,
        "node": _node_version(),
    }
    if _port_open():
        result.update({
            "status": "ALREADY_ACTIVE_HEALTHY" if _health_ready(timeout=3.0) else "ALREADY_ACTIVE_PORT_HEALTH_PENDING",
            "runtime_active": True,
            "health_ready": _health_ready(timeout=3.0),
            "configuration_state": "ACTIVE_EXISTING_RESTART_RECOMMENDED_FOR_LOOPBACK_ENV",
        })
        return result

    omni = _which("omniroute")
    result["command_preexisting"] = bool(omni)
    npm = _which("npm")
    if not omni:
        if not allow_network:
            result.update({"status": "NOT_INSTALLED_NETWORK_DISABLED", "runtime_active": False})
            return result
        if not npm:
            docker = _docker_fallback(root)
            result["npm_status"] = "NODE_NPM_MISSING"
            result["docker_fallback"] = docker
            result["runtime_active"] = bool(docker.get("runtime_active"))
            result["installed_now"] = bool(docker.get("runtime_active"))
            result["status"] = "ACTIVE" if result["runtime_active"] else "NODE_NPM_MISSING_AND_DOCKER_UNAVAILABLE"
            result["install_method"] = str(docker.get("install_method") or "")
            return result
        try:
            proc, invocation = _run_npm(
                root, npm, ["install", "-g", f"omniroute@{OMNIROUTE_VERSION}"],
                label="npm_install_omniroute_a113101", timeout=360,
            )
        except Exception as exc:
            result.update({"status": "INSTALL_FAILED", "runtime_active": False, "error_type": type(exc).__name__})
            return result
        result["npm_invocation"] = invocation
        result["npm_returncode"] = int(proc.returncode)
        result["npm_stdout_tail"] = str(proc.stdout or "")[-1200:]
        result["npm_stderr_tail"] = str(proc.stderr or "")[-1200:]
        if proc.returncode != 0:
            docker = _docker_fallback(root)
            result["docker_fallback"] = docker
            result["runtime_active"] = bool(docker.get("runtime_active"))
            result["installed_now"] = bool(docker.get("runtime_active"))
            result["status"] = "ACTIVE" if result["runtime_active"] else "NPM_INSTALL_FAILED_AND_DOCKER_UNAVAILABLE"
            result["install_method"] = str(docker.get("install_method") or "")
            return result
        result["installed_now"] = True
        result["install_method"] = "npm_global"
        omni, discovery = _discover_omniroute(root, npm)
        result["command_discovery"] = discovery
        if not omni:
            result.update({"status": "INSTALLED_COMMAND_NOT_FOUND", "runtime_active": False})
            return result

    result["command_found"] = True
    if not result.get("install_method"):
        result["install_method"] = "existing_command"
    started = _start_omniroute(root, omni)
    result["start"] = started
    result["runtime_active"] = _port_open()
    result["status"] = "ACTIVE" if result["runtime_active"] else str(started.get("status") or "START_FAILED")
    result["configured_api_key_present"] = bool(os.getenv("OMNIROUTE_API_KEY", "").strip())
    result["health_ready"] = _health_ready(timeout=3.0) if result["runtime_active"] else False
    result["configuration_state"] = (
        "READY_FOR_A113_UNIFIED_FABRIC" if result["runtime_active"] and result["health_ready"]
        else "ACTIVE_HEALTH_PENDING" if result["runtime_active"]
        else "RUNTIME_NOT_ACTIVE"
    )
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(derive_project_root()))
    ap.add_argument("--no-network", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()
    if args.uninstall:
        report = uninstall_omniroute(Path(args.root))
        filename = "runtime_uninstall_a11310_1.json"
    else:
        report = install_omniroute(Path(args.root), allow_network=not args.no_network)
        filename = "runtime_install_a11310_1.json"
    report["generated_at"] = utc_now()
    out = Path(args.root) / "data" / "diagnostics" / "a113_completion" / filename
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    report["report_path"] = str(out)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
