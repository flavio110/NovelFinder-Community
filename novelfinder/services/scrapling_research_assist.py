"""Optional static acquisition for the native research pipeline.

The native fetch and extractor remain authoritative. No browser, provider API,
package installation or model download is started by this adapter.
"""
from __future__ import annotations

import importlib
import ipaddress
import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_LIMIT = threading.BoundedSemaphore(2)
_NF_SELF: Path = Path(__file__).resolve()


class ScraplingHTTPError(RuntimeError):
    def __init__(self, status_code: int, url: str):
        self.status_code = int(status_code)
        self.url = str(url)
        super().__init__(f"SCRAPLING_HTTP_STATUS_REJECTED:{self.status_code}")


def runtime_python(root: Path | None = None) -> Path:
    root = Path(root) if root is not None else Path(__file__).resolve().parents[2]
    return root / "sidecars" / "scrapling" / "venv" / "Scripts" / "python.exe"


def available() -> bool:
    return runtime_python().is_file()


def _curl_resolve_entry(url: str, pinned_address: str) -> str | None:
    """curl --resolve entry pinning hostname to the validated address."""
    parsed = urlparse(url)
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("PUBLIC_INTERNET_URL_REQUIRED")
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        try:
            hostname = hostname.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("PUBLIC_INTERNET_URL_REQUIRED") from exc
        port = parsed.port or (443 if parsed.scheme.casefold() == "https" else 80)
        address = ipaddress.ip_address(pinned_address)
        curl_address = (
            f"[{address}]" if isinstance(address, ipaddress.IPv6Address) else str(address)
        )
        return f"{hostname}:{port}:{curl_address}"
    return None


def fetch_html(url: str, *, timeout: float, max_bytes: int) -> tuple[str, str, int]:
    from novelfinder.services.resource_evidence_resolver import _validate_public_http_url
    from novelfinder.services.unified_policy_authority_a11313a109 import policy_value

    if policy_value("master.network") is not True:
        raise PermissionError("NETWORK_DISABLED_BY_NATIVE_POLICY")
    parsed = urlparse(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.hostname.endswith(".onion")
    ):
        raise ValueError("PUBLIC_INTERNET_URL_REQUIRED")
    # Shared anti-SSRF validator resolves and pins one public address;
    # the isolated fetcher must connect to that address (curl_resolve),
    # never re-resolve the hostname on its own.
    pinned_address = _validate_public_http_url(url)
    curl_resolve = _curl_resolve_entry(url, pinned_address)
    if not available():
        raise RuntimeError("SCRAPLING_RUNTIME_UNAVAILABLE")
    timeout = max(0.1, min(float(timeout), 30.0))
    maximum = max(1, min(int(max_bytes), 10 * 1024 * 1024))
    # Do not forward credentials or proxy settings to the acquisition process.
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if not _LIMIT.acquire(blocking=False):
        raise RuntimeError("SCRAPLING_BUSY_NATIVE_FALLBACK_CONTINUES")
    try:
        result = subprocess.run(
            [str(runtime_python()), "-I", str(_NF_SELF)],
            input=json.dumps(
                {"url": url, "timeout": timeout, "max_bytes": maximum, "curl_resolve": curl_resolve}
            ),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout + 5, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    finally:
        _LIMIT.release()
    if result.returncode:
        raise RuntimeError("SCRAPLING_FETCH_FAILED")
    payload = json.loads(result.stdout)
    if payload.get("error") == "SCRAPLING_HTTP_STATUS_REJECTED" and payload.get("status") is not None:
        raise ScraplingHTTPError(int(payload["status"]), str(payload.get("url") or url))
    if payload.get("error"):
        raise RuntimeError(payload["error"])
    if not 200 <= int(payload["status"]) < 300:
        raise ScraplingHTTPError(int(payload["status"]), str(payload.get("url") or url))
    return str(payload["url"]), str(payload["html"]), int(payload["status"])


def _worker(request: dict[str, Any]) -> dict[str, Any]:
    """Static Fetcher, one request, no redirects, bounded decoded body."""
    fetcher = importlib.import_module("scrapling.fetchers").Fetcher
    chunks = bytearray()
    overflow = False

    def receive(chunk: bytes) -> int:
        nonlocal overflow
        if len(chunks) + len(chunk) > int(request["max_bytes"]):
            overflow = True
            return 0  # libcurl aborts a write when fewer bytes are accepted.
        chunks.extend(chunk)
        return len(chunk)

    try:
        fetch_options: dict[str, Any] = {}
        curl_resolve = request.get("curl_resolve")
        if isinstance(curl_resolve, str):
            curl_opt = importlib.import_module("curl_cffi").CurlOpt

            fetch_options["curl_options"] = {curl_opt.RESOLVE: [curl_resolve]}
        page = fetcher.get(
            request["url"],
            timeout=request["timeout"],
            retries=1,
            follow_redirects=False,
            stealthy_headers=False,
            headers={"User-Agent": "NovelFinder/1.0 NativeResearch ExternalAssist"},
            content_callback=receive,
            **fetch_options,
        )
    except Exception:
        return {"error": "RESPONSE_TOO_LARGE" if overflow else "SCRAPLING_REQUEST_FAILED"}
    if overflow:
        return {"error": "RESPONSE_TOO_LARGE"}
    if not 200 <= page.status < 300:
        return {"error": "SCRAPLING_HTTP_STATUS_REJECTED", "status": int(page.status), "url": str(page.url)}
    content_type = str(page.headers.get("content-type", "")).lower()
    if content_type and not any(x in content_type for x in ("text/html", "text/plain", "application/xhtml+xml")):
        return {"error": "SCRAPLING_CONTENT_TYPE_REJECTED"}
    # Scrapling's response parser determines encoding from the HTTP response.
    return {"url": str(page.url), "status": page.status,
            "html": bytes(chunks).decode(page.encoding or "utf-8", errors="replace")}


if __name__ == "__main__":
    import sys
    # ASCII wire format also works with Windows code pages under Python -I.
    print(json.dumps(_worker(json.loads(sys.stdin.read(16384))), ensure_ascii=True))
