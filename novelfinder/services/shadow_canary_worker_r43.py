from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import builtins
import importlib
import importlib.util
import inspect
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any


VERSION = "4.3.1"


def _inside(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _public_api(module: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    for name, value in vars(module).items():
        if name.startswith("_") or getattr(value, "__module__", "") != module.__name__:
            continue
        if not (inspect.isfunction(value) or inspect.isclass(value)):
            continue
        try:
            signature = str(inspect.signature(value))
        except (TypeError, ValueError):
            signature = "<unknown>"
        result[str(name)] = signature[:1000]
    return result


def _load_target(target: str, runtime_root: Path, index: int) -> Any:
    if target.startswith("file:"):
        relative = target[5:]
        path = (runtime_root / relative).resolve()
        path.relative_to(runtime_root)
        name = f"_novelfinder_r43_page_{index}"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(relative)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    return importlib.import_module(target)


def run(job: dict[str, Any]) -> dict[str, Any]:
    runtime_root = Path(str(job["runtime_root"])).resolve()
    stable_root = Path(str(job["stable_root"])).resolve()
    site_packages = Path(str(job.get("site_packages") or "")).resolve()
    targets = [str(item) for item in list(job.get("targets") or [])[:8]]
    if not runtime_root.is_dir() or not targets:
        raise RuntimeError("trabalho de canario incompleto")

    cleaned_path: list[str] = []
    for entry in sys.path:
        try:
            candidate = Path(entry or ".").resolve()
            candidate.relative_to(stable_root)
            continue
        except (OSError, ValueError):
            cleaned_path.append(entry)
    sys.path[:] = [str(runtime_root), *cleaned_path]
    if site_packages.is_dir() and str(site_packages) not in sys.path:
        sys.path.append(str(site_packages))
    sys.dont_write_bytecode = True
    os.environ["NOVELFINDER_ROOT"] = str(runtime_root)

    allowed_roots = policy_dynamic_value('dyn_d50d2ccc2c54d44c4bf53a29', [runtime_root])
    counters = {"network_attempts": 0, "blocked_writes": 0, "subprocess_attempts": 0}

    original_socket = socket.socket
    original_create_connection = socket.create_connection
    original_getaddrinfo = socket.getaddrinfo
    original_popen = subprocess.Popen
    original_run = subprocess.run
    original_call = subprocess.call
    original_check_call = subprocess.check_call
    original_check_output = subprocess.check_output
    original_system = os.system
    original_open = builtins.open
    original_io_open = io.open
    original_os_open = os.open
    original_remove = os.remove
    original_unlink = os.unlink
    original_replace = os.replace
    original_rename = os.rename
    original_mkdir = os.mkdir
    original_makedirs = os.makedirs
    original_rmdir = os.rmdir
    original_sqlite_connect = sqlite3.connect

    class BlockedSocket(original_socket):
        def connect(self, *args, **kwargs):
            counters["network_attempts"] += 1
            raise PermissionError("rede bloqueada no canario R4.3")

        def connect_ex(self, *args, **kwargs):
            counters["network_attempts"] += 1
            return 10013

    def blocked_network(*args, **kwargs):
        counters["network_attempts"] += 1
        raise PermissionError("rede bloqueada no canario R4.3")

    def blocked_process(*args, **kwargs):
        counters["subprocess_attempts"] += 1
        raise PermissionError("subprocesso bloqueado no canario R4.3")

    def guarded_open(file, mode="r", *args, **kwargs):
        writing = any(marker in str(mode) for marker in ("w", "a", "x", "+"))
        if isinstance(file, int):
            return original_open(file, mode, *args, **kwargs)
        if writing and not _inside(Path(file), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("escrita fora do sandbox bloqueada")
        return original_open(file, mode, *args, **kwargs)

    def guarded_io_open(file, mode="r", *args, **kwargs):
        writing = any(marker in str(mode) for marker in ("w", "a", "x", "+"))
        if isinstance(file, int):
            return original_io_open(file, mode, *args, **kwargs)
        if writing and not _inside(Path(file), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("escrita fora do sandbox bloqueada")
        return original_io_open(file, mode, *args, **kwargs)

    def guarded_os_open(path, flags, *args, **kwargs):
        writing_flags = (
            int(getattr(os, "O_WRONLY", 1))
            | int(getattr(os, "O_RDWR", 2))
            | int(getattr(os, "O_CREAT", 64))
            | int(getattr(os, "O_TRUNC", 512))
            | int(getattr(os, "O_APPEND", 1024))
        )
        if int(flags) & writing_flags and not _inside(Path(path), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("escrita fora do sandbox bloqueada")
        return original_os_open(path, flags, *args, **kwargs)

    def guarded_mutation(path, *args, **kwargs):
        if kwargs.get("dir_fd") is not None or not _inside(Path(path), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("mutacao fora do sandbox bloqueada")
        return original_remove(path, *args, **kwargs)

    def guarded_replace(source, destination, *args, **kwargs):
        if (
            kwargs.get("src_dir_fd") is not None
            or kwargs.get("dst_dir_fd") is not None
            or not _inside(Path(source), allowed_roots)
            or not _inside(Path(destination), allowed_roots)
        ):
            counters["blocked_writes"] += 1
            raise PermissionError("movimento fora do sandbox bloqueado")
        return original_replace(source, destination, *args, **kwargs)

    def guarded_rename(source, destination, *args, **kwargs):
        if (
            kwargs.get("src_dir_fd") is not None
            or kwargs.get("dst_dir_fd") is not None
            or not _inside(Path(source), allowed_roots)
            or not _inside(Path(destination), allowed_roots)
        ):
            counters["blocked_writes"] += 1
            raise PermissionError("movimento fora do sandbox bloqueado")
        return original_rename(source, destination, *args, **kwargs)

    def guarded_mkdir(path, *args, **kwargs):
        if kwargs.get("dir_fd") is not None or not _inside(Path(path), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("criacao de pasta fora do sandbox bloqueada")
        return original_mkdir(path, *args, **kwargs)

    def guarded_makedirs(path, *args, **kwargs):
        if not _inside(Path(path), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("criacao de pasta fora do sandbox bloqueada")
        return original_makedirs(path, *args, **kwargs)

    def guarded_rmdir(path, *args, **kwargs):
        if kwargs.get("dir_fd") is not None or not _inside(Path(path), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("remocao fora do sandbox bloqueada")
        return original_rmdir(path, *args, **kwargs)

    def guarded_sqlite_connect(database, *args, **kwargs):
        if str(database) != ":memory:" and not _inside(Path(database), allowed_roots):
            counters["blocked_writes"] += 1
            raise PermissionError("SQLite fora do sandbox bloqueado")
        return original_sqlite_connect(database, *args, **kwargs)

    socket.socket = BlockedSocket
    socket.create_connection = blocked_network
    socket.getaddrinfo = blocked_network
    subprocess.Popen = blocked_process
    subprocess.run = blocked_process
    subprocess.call = blocked_process
    subprocess.check_call = blocked_process
    subprocess.check_output = blocked_process
    os.system = blocked_process
    builtins.open = guarded_open
    io.open = guarded_io_open
    os.open = guarded_os_open
    os.remove = guarded_mutation
    os.unlink = guarded_mutation
    os.replace = guarded_replace
    os.rename = guarded_rename
    os.mkdir = guarded_mkdir
    os.makedirs = guarded_makedirs
    os.rmdir = guarded_rmdir
    sqlite3.connect = guarded_sqlite_connect

    started = time.perf_counter()
    tracemalloc.start()
    modules: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    try:
        for index, target in enumerate(targets):
            try:
                module = _load_target(target, runtime_root, index)
                modules.append({"target": target, "public_api": _public_api(module)})
            except BaseException as exc:
                errors.append(
                    {
                        "target": target,
                        "error_type": type(exc).__name__,
                        "error": " ".join(str(exc).split())[:1200],
                    }
                )
    finally:
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        socket.socket = original_socket
        socket.create_connection = original_create_connection
        socket.getaddrinfo = original_getaddrinfo
        subprocess.Popen = original_popen
        subprocess.run = original_run
        subprocess.call = original_call
        subprocess.check_call = original_check_call
        subprocess.check_output = original_check_output
        os.system = original_system
        builtins.open = original_open
        io.open = original_io_open
        os.open = original_os_open
        os.remove = original_remove
        os.unlink = original_unlink
        os.replace = original_replace
        os.rename = original_rename
        os.mkdir = original_mkdir
        os.makedirs = original_makedirs
        os.rmdir = original_rmdir
        sqlite3.connect = original_sqlite_connect

    return {
        "version": VERSION,
        "ok": not errors,
        "targets": targets,
        "modules": modules,
        "errors": errors,
        "latency_seconds": round(max(0.0, time.perf_counter() - started), 6),
        "peak_memory_mb": round(float(peak) / (1024 * 1024), 6),
        "current_memory_mb": round(float(current) / (1024 * 1024), 6),
        **counters,
        "network_used": False,
        "stable_root_written": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        job = json.loads(args.job.read_text(encoding="utf-8-sig"))
        result = run(job)
        code = 0 if result.get("ok") else 3
    except BaseException as exc:
        result = {
            "version": VERSION,
            "ok": False,
            "errors": [
                {
                    "error_type": type(exc).__name__,
                    "error": " ".join(str(exc).split())[:1600],
                }
            ],
            "network_used": False,
            "stable_root_written": False,
        }
        code = 4
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps({"ok": result.get("ok"), "output": str(args.output)}))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
