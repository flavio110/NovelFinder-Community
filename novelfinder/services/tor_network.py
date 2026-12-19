"""Local Tor SOCKS proxy detection."""
from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

_DEFAULT_CANDIDATES = (("127.0.0.1", 9150), ("127.0.0.1", 9050))


@dataclass
class TorProxyState:
    available: bool
    host: str = ""
    port: int = 0
    latency_ms: float = 0.0
    error: str = ""

    @property
    def proxy_url(self) -> str:
        return f"socks5h://{self.host}:{self.port}" if self.available and self.host and self.port else ""


def normalize_tor_proxy(tor_proxy_url: str = "") -> str:
    """Return a requests-ready SOCKS URL. Plain socks5 becomes socks5h so DNS
    is resolved through Tor too (no DNS leak, and required for .onion)."""
    value = str(tor_proxy_url or "").strip() or "127.0.0.1:9150"
    if "://" not in value:
        value = f"socks5h://{value}"
    parsed = urlparse(value)
    scheme = (parsed.scheme or "socks5h").casefold()
    if scheme in {"socks", "socks5"}:
        scheme = "socks5h"
    auth = f"{parsed.username}:{parsed.password or ''}@" if parsed.username else ""
    return f"{scheme}://{auth}{parsed.hostname or '127.0.0.1'}:{parsed.port or 9150}"


def tor_requests_proxies(proxy_url: str) -> dict[str, str]:
    proxy = normalize_tor_proxy(proxy_url)
    return {"http": proxy, "https": proxy}


def detect_tor_proxy(tor_socks_url: str = "", timeout: float = 0.8) -> TorProxyState:
    """Probe for a locally reachable Tor SOCKS proxy.

    Tries the explicit tor_socks_url first (if given), then the standard
    Tor Browser (9150) and system tor daemon (9050) ports.
    """
    candidates: list[tuple[str, int]] = []
    if tor_socks_url:
        parsed = urlparse(tor_socks_url if "://" in tor_socks_url else f"socks5://{tor_socks_url}")
        if parsed.hostname and parsed.port:
            candidates.append((parsed.hostname, parsed.port))
    candidates.extend(_DEFAULT_CANDIDATES)

    last_error = ""
    for host, port in candidates:
        start = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                latency_ms = (time.monotonic() - start) * 1000.0
                return TorProxyState(available=True, host=host, port=port, latency_ms=latency_ms)
        except OSError as exc:
            last_error = str(exc)
            continue
    return TorProxyState(available=False, error=last_error)
