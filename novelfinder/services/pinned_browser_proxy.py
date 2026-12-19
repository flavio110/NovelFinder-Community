"""Ephemeral, loopback-only egress proxy for untrusted browser pages.

Every HTTP request and HTTPS CONNECT is resolved through the public-address
policy. The resulting literal address is used for the socket, so Chromium
cannot re-resolve a hostname after the policy check.
"""
from __future__ import annotations

import select
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from typing import Any


_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_CONNECT_TIMEOUT_SECONDS = 10
_TUNNEL_IDLE_TIMEOUT_SECONDS = 30
_MAX_PROXY_WORKERS = 12
_FORWARDED_REQUEST_HEADERS = frozenset({"accept", "accept-language", "user-agent"})
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


class _PinnedProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self) -> None:
        self._slots = threading.BoundedSemaphore(_MAX_PROXY_WORKERS)
        super().__init__(("127.0.0.1", 0), _PinnedProxyHandler)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _PinnedProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NovelFinderEgress"
    sys_version = ""

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:
        self._forward_read_request()

    def do_HEAD(self) -> None:
        self._forward_read_request(head_only=True)

    def do_CONNECT(self) -> None:
        upstream: socket.socket | None = None
        tunnel_established = False
        try:
            authority = urlsplit(f"//{self.path}")
            hostname = authority.hostname
            parsed_port = authority.port
            port = 443 if parsed_port is None else parsed_port
            if (
                not hostname
                or authority.username is not None
                or authority.password is not None
                or authority.path
                or authority.query
                or authority.fragment
            ):
                self._send_error(400, "invalid CONNECT authority")
                return
            if not 1 <= port <= 65535:
                self._send_error(400, "invalid CONNECT port")
                return

            from novelfinder.services.resource_evidence_resolver import _validate_public_https_url

            address_host = f"[{hostname}]" if ":" in hostname else hostname
            pinned_address = _validate_public_https_url(f"https://{address_host}:{port}/")
            upstream = socket.create_connection(
                (pinned_address, port),
                timeout=_CONNECT_TIMEOUT_SECONDS,
            )
            upstream.settimeout(_TUNNEL_IDLE_TIMEOUT_SECONDS)
            self.connection.settimeout(_TUNNEL_IDLE_TIMEOUT_SECONDS)
            self.send_response(200, "Connection established")
            self.end_headers()
            tunnel_established = True
            self._tunnel(upstream)
        except (OSError, ValueError, UnicodeError):
            if not tunnel_established and not self.wfile.closed:
                self._send_error(403, "destination rejected")
        finally:
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass

    def _forward_read_request(self, *, head_only: bool = False) -> None:
        response: Any = None
        try:
            content_lengths = self.headers.get_all("Content-Length", [])
            transfer_encodings = self.headers.get_all("Transfer-Encoding", [])
            if (
                len(content_lengths) > 1
                or transfer_encodings
                or any(value.strip() != "0" for value in content_lengths)
            ):
                self._send_error(400, "request bodies are not supported")
                return

            parsed = urlsplit(self.path)
            if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
                self._send_error(400, "absolute HTTP URL required")
                return
            if parsed.username is not None or parsed.password is not None:
                self._send_error(403, "credentials in URL are rejected")
                return

            from novelfinder.services.resource_evidence_resolver import open_public_http_request

            headers = {
                name: value
                for name, value in self.headers.items()
                if name.casefold() in _FORWARDED_REQUEST_HEADERS
            }
            request = Request(self.path, headers=headers, method="HEAD" if head_only else "GET")
            try:
                response = open_public_http_request(
                    request,
                    timeout=_CONNECT_TIMEOUT_SECONDS,
                    source_url=self.path,
                    require_https=parsed.scheme.casefold() == "https",
                )
            except HTTPError as exc:
                response = exc

            final_url = str(response.geturl() or self.path)
            if final_url != self.path:
                # Let Chromium navigate to the validated final origin itself;
                # its next request is independently checked by this proxy.
                self.send_response(302, "Found")
                self.send_header("Location", final_url)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            body = b"" if head_only else response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES:
                self._send_error(502, "upstream response exceeds size limit")
                return
            self.send_response(int(response.getcode() or 502))
            response_headers = getattr(response, "headers", {})
            get_all = getattr(response_headers, "get_all", None)
            connection_values = (
                get_all("Connection", [])
                if callable(get_all)
                else [response_headers.get("Connection", "")]
            )
            connection_tokens = {
                token.strip().casefold()
                for value in connection_values
                for token in str(value).split(",")
                if token.strip()
            }
            for name, value in response_headers.items():
                lowered = name.casefold()
                if (
                    lowered in _HOP_BY_HOP_HEADERS
                    or lowered in connection_tokens
                    or lowered in {"content-length", "set-cookie"}
                ):
                    continue
                self.send_header(name, value)
            content_length = str(len(body))
            if head_only:
                upstream_length = str(response_headers.get("Content-Length", ""))
                content_length = upstream_length if upstream_length.isdecimal() else "0"
            self.send_header("Content-Length", content_length)
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (OSError, ValueError, UnicodeError):
            self._send_error(403, "destination rejected")
        except Exception:
            self._send_error(502, "upstream request failed")
        finally:
            if response is not None:
                try:
                    response.close()
                except OSError:
                    pass

    def _send_error(self, status: int, message: str) -> None:
        body = message.encode("ascii", errors="replace")
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _tunnel(self, upstream: socket.socket) -> None:
        client = self.connection
        peers = (client, upstream)
        while True:
            readable, _writable, _exceptional = select.select(
                peers,
                (),
                (),
                _TUNNEL_IDLE_TIMEOUT_SECONDS,
            )
            if not readable:
                return
            for source in readable:
                payload = source.recv(65536)
                if not payload:
                    return
                target = upstream if source is client else client
                target.sendall(payload)


class PinnedBrowserProxy:
    """Start a short-lived loopback proxy and expose Playwright proxy settings."""

    def __init__(self) -> None:
        self._server: _PinnedProxyServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> PinnedBrowserProxy:
        server = _PinnedProxyServer()
        thread = threading.Thread(
            target=server.serve_forever,
            name="nf-pinned-browser-proxy",
            daemon=True,
        )
        try:
            thread.start()
        except BaseException:
            server.server_close()
            raise
        self._server = server
        self._thread = thread
        return self

    @property
    def settings(self) -> dict[str, str]:
        if self._server is None:
            raise RuntimeError("pinned browser proxy is not running")
        port = int(self._server.server_address[1])
        return {"server": f"http://127.0.0.1:{port}", "bypass": ""}

    def __exit__(self, *_exc: object) -> None:
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is None:
            return
        try:
            server.shutdown()
        finally:
            server.server_close()
        if thread is not None:
            thread.join(timeout=2.0)
