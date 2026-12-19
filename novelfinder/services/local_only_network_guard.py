from __future__ import annotations

import errno
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_INSTALLED = False
_NATIVE_SOCKET = socket.socket


def _local_host(host: Any) -> bool:
    if isinstance(host, bytes):
        try:
            host = host.decode("ascii")
        except UnicodeDecodeError:
            return False
    if not isinstance(host, (str, int)):
        return False
    value = str(host).strip().rstrip(".").casefold()
    if value == "localhost":
        return True
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None) is not None:
        address = address.ipv4_mapped
    return bool(address.is_loopback)


def _is_unix_address(address: Any, family: Any) -> bool:
    return family == getattr(socket, "AF_UNIX", object()) and isinstance(address, (str, bytes))


def _target(address: Any) -> str:
    if isinstance(address, tuple) and address:
        value = f"{address[0]}:{address[1] if len(address) > 1 else ''}"
    else:
        value = str(address)
    return value[:300]


def _record(operation: str, address: Any, reason: str) -> None:
    log_path = os.environ.get("NOVELFINDER_LOCAL_ONLY_GUARD_LOG", "")
    if not log_path:
        return
    try:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.stat().st_size >= 1_000_000:
                return
        except FileNotFoundError:
            pass
        stack = [
            {"file": frame.filename[-240:], "line": frame.lineno, "function": frame.name}
            for frame in traceback.extract_stack(limit=14)[:-1]
            if "local_only_network_guard.py" not in frame.filename
        ][-10:]
        row = {
            "time_unix": time.time(),
            "pid": os.getpid(),
            "stage": os.environ.get("NOVELFINDER_LOCAL_ONLY_GUARD_STAGE", "translation"),
            "operation": operation,
            "target": _target(address),
            "reason": reason,
            "stack": stack,
        }
        data = (json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
        descriptor = os.open(str(path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            os.write(descriptor, data)
        finally:
            os.close(descriptor)
    except Exception:
        # The deny decision must remain effective even if diagnostic storage fails.
        return


def _deny(operation: str, address: Any, reason: str = "non_loopback") -> None:
    _record(operation, address, reason)
    raise PermissionError("LOCAL_ONLY_EGRESS_BLOCKED")


def _check_address(operation: str, address: Any, family: Any) -> None:
    if _is_unix_address(address, family):
        return
    if not isinstance(address, tuple) or not address or not _local_host(address[0]):
        _deny(operation, address)


def _loopback_address(address: Any, family: Any) -> Any:
    if _is_unix_address(address, family) or not isinstance(address, tuple) or not address:
        return address
    host = address[0]
    if isinstance(host, str) and host.strip().rstrip(".").casefold() == "localhost":
        results = socket.getaddrinfo(host, address[1], family, 0, 0, 0)
        if results:
            return results[0][4]
        _deny("resolve_localhost", address, "no_loopback_resolution")
    return address


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if event in {"socket.connect", "socket.connect_ex", "socket.bind"}:
        if len(args) < 2:
            _deny(event, "<missing-address>", "invalid_socket_event")
        sock, address = args[0], args[1]
        family = getattr(sock, "family", None)
        _check_address(event, address, family)
    elif event == "socket.sendto":
        if len(args) < 3:
            _deny(event, "<missing-address>", "invalid_socket_event")
        sock, address = args[0], args[-1]
        _check_address(event, address, getattr(sock, "family", None))
    elif event in {
        "socket.getaddrinfo", "socket.gethostbyname",
        "socket.gethostbyname_ex", "socket.gethostbyaddr",
    }:
        host = args[0] if args else None
        if not _local_host(host):
            _deny(event, host, "external_name_resolution")
    elif event == "socket.getnameinfo":
        address = args[0] if args else None
        _check_address(event, address, socket.AF_INET6 if isinstance(address, tuple) and len(address) > 2 else socket.AF_INET)


class _GuardedSocket(_NATIVE_SOCKET):
    def connect(self, address: Any) -> Any:
        address = _loopback_address(address, self.family)
        _check_address("connect", address, self.family)
        return super().connect(address)

    def connect_ex(self, address: Any) -> int:
        try:
            address = _loopback_address(address, self.family)
            _check_address("connect_ex", address, self.family)
        except PermissionError:
            return errno.EPERM
        return super().connect_ex(address)

    def bind(self, address: Any) -> Any:
        address = _loopback_address(address, self.family)
        _check_address("bind", address, self.family)
        return super().bind(address)

    def sendto(self, data: Any, *args: Any, **kwargs: Any) -> int:
        address = kwargs.get("address") if "address" in kwargs else (args[-1] if args else None)
        if address is not None:
            address = _loopback_address(address, self.family)
            _check_address("sendto", address, self.family)
            if "address" in kwargs:
                kwargs["address"] = address
            else:
                args = (*args[:-1], address)
        return super().sendto(data, *args, **kwargs)

    def sendmsg(self, buffers: Any, ancdata: Any = (), flags: int = 0, address: Any = None) -> int:
        if address is not None:
            address = _loopback_address(address, self.family)
            _check_address("sendmsg", address, self.family)
            return super().sendmsg(buffers, ancdata, flags, address)
        return super().sendmsg(buffers, ancdata, flags)


def install_from_environment(stage: str | None = None) -> None:
    global _INSTALLED
    with _LOCK:
        if _INSTALLED:
            return
        if os.environ.get("NOVELFINDER_LOCAL_ONLY_NETWORK_GUARD") != "1":
            raise RuntimeError("LOCAL_ONLY_GUARD_ENV_MISSING")
        if stage:
            os.environ["NOVELFINDER_LOCAL_ONLY_GUARD_STAGE"] = stage

        original_getaddrinfo = socket.getaddrinfo

        def guarded_getaddrinfo(host: Any, port: Any, family: int = 0, type: int = 0,
                                proto: int = 0, flags: int = 0) -> list[tuple[Any, ...]]:
            if not _local_host(host):
                _deny("getaddrinfo", host, "external_name_resolution")
            if isinstance(host, str) and host.strip().rstrip(".").casefold() == "localhost":
                numeric_hosts = []
                if family in (0, socket.AF_UNSPEC, socket.AF_INET):
                    numeric_hosts.append("127.0.0.1")
                if family in (0, socket.AF_UNSPEC, socket.AF_INET6):
                    numeric_hosts.append("::1")
                results = []
                for numeric_host in numeric_hosts:
                    try:
                        results.extend(original_getaddrinfo(numeric_host, port, family, type, proto, flags))
                    except OSError:
                        continue
            else:
                results = original_getaddrinfo(host, port, family, type, proto, flags)
            local_results = []
            for result in results:
                sockaddr = result[4] if len(result) > 4 else None
                if isinstance(sockaddr, tuple) and sockaddr and _local_host(sockaddr[0]):
                    local_results.append(result)
            if not local_results:
                _deny("getaddrinfo", host, "no_loopback_resolution")
            return local_results

        socket.getaddrinfo = guarded_getaddrinfo
        socket.socket = _GuardedSocket
        socket.SocketType = _GuardedSocket
        for name in ("gethostbyname", "gethostbyname_ex"):
            original = getattr(socket, name, None)
            if original is not None:
                def guarded_lookup(host: Any, _original: Any = original, _name: str = name) -> Any:
                    if not _local_host(host):
                        _deny(_name, host, "external_name_resolution")
                    if isinstance(host, str) and host.strip().rstrip(".").casefold() == "localhost":
                        return ("localhost", [], ["127.0.0.1"]) if _name.endswith("_ex") else "127.0.0.1"
                    result = _original(host)
                    address = result[2][0] if isinstance(result, tuple) and len(result) > 2 and isinstance(result[2], list) else result
                    if not _local_host(address):
                        _deny(_name, address, "non_loopback_resolution")
                    return result
                setattr(socket, name, guarded_lookup)
        original_gethostbyaddr = getattr(socket, "gethostbyaddr", None)
        if original_gethostbyaddr is not None:
            def guarded_gethostbyaddr(address: Any) -> tuple[str, list[str], list[str]]:
                if not _local_host(address):
                    _deny("gethostbyaddr", address, "external_name_resolution")
                return ("localhost", [], [str(address)])
            socket.gethostbyaddr = guarded_gethostbyaddr
        original_getnameinfo = getattr(socket, "getnameinfo", None)
        if original_getnameinfo is not None:
            def guarded_getnameinfo(address: Any, flags: int) -> tuple[str, str]:
                _check_address("getnameinfo", address, socket.AF_INET6 if isinstance(address, tuple) and len(address) > 2 else socket.AF_INET)
                return (str(address[0]), str(address[1]))
            socket.getnameinfo = guarded_getnameinfo
        sys.addaudithook(_audit)
        _INSTALLED = True


def install_local_only_guard(root: Path, job_id: str) -> Path:
    root = Path(root).resolve()
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(job_id))[:120] or "job"
    base = root / "data" / "job_server" / "local_only_guard" / safe_id
    site_dir = base / "python"
    log_path = root / "data" / "job_server" / "logs" / f"local_only_egress_{safe_id}.jsonl"
    site_dir.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    site_code = (
        "import os, sys\n"
        "try:\n"
        "    root = os.environ.get('NOVELFINDER_LOCAL_ONLY_GUARD_ROOT', '')\n"
        "    if root:\n"
        "        sys.path.insert(0, root)\n"
        "    from novelfinder.services.local_only_network_guard import install_from_environment\n"
        "    install_from_environment(stage='translation-subprocess')\n"
        "except BaseException:\n"
        "    os._exit(78)\n"
    )
    (site_dir / "sitecustomize.py").write_text(site_code, encoding="utf-8")

    os.environ["NOVELFINDER_LOCAL_ONLY_NETWORK_GUARD"] = "1"
    os.environ["NOVELFINDER_LOCAL_ONLY_GUARD_ROOT"] = str(root)
    os.environ["NOVELFINDER_LOCAL_ONLY_GUARD_JOB"] = safe_id
    os.environ["NOVELFINDER_LOCAL_ONLY_GUARD_LOG"] = str(log_path)
    os.environ["NOVELFINDER_LOCAL_ONLY_GUARD_STAGE"] = "translation-worker"
    existing = [part for part in os.environ.get("PYTHONPATH", "").split(os.pathsep) if part]
    paths = [str(site_dir), str(root), *[part for part in existing if part not in {str(site_dir), str(root)}]]
    os.environ["PYTHONPATH"] = os.pathsep.join(paths)

    install_from_environment(stage="translation-worker")
    return log_path