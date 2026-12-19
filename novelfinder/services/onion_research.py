from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import re
from contextlib import closing
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter


# Onion v3 service ids are 56 base32 characters (a-z, 2-7).
_ONION_ID_RE = re.compile(r"^[a-z2-7]{56}$", re.IGNORECASE)
_ONION_IN_TEXT_RE = re.compile(
    r"(?i)(?:https?://)?(?:[a-z0-9-]+\.)*([a-z2-7]{56}\.onion)(?::\d+)?(?:/[^\s<>\"']*)?"
)
_HTTP_LOCAL = threading.local()


def _http_session() -> requests.Session:
    session = getattr(_HTTP_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        _HTTP_LOCAL.session = session
    return session


def onion_service_id(url_or_host: str) -> str:
    value = str(url_or_host or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    try:
        host = (urlparse(value).hostname or "").casefold().rstrip(".")
    except Exception:
        return ""
    if not host.endswith(".onion"):
        return ""
    labels = host.split(".")
    if len(labels) < 2:
        return ""
    service_id = labels[-2]
    return service_id if _ONION_ID_RE.fullmatch(service_id) else ""


def is_valid_v3_onion_url(url_or_host: str) -> bool:
    return bool(onion_service_id(url_or_host))


def is_onion_url(url_or_host: str) -> bool:
    value = str(url_or_host or "").strip()
    if not value:
        return False
    if "://" not in value:
        value = "http://" + value
    try:
        return (urlparse(value).hostname or "").casefold().endswith(".onion")
    except Exception:
        return False


def normalize_onion_url(url_or_host: str) -> str:
    value = str(url_or_host or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    try:
        parsed = urlparse(value)
    except Exception:
        return ""
    if not is_valid_v3_onion_url(value):
        return ""
    # Onion services are end-to-end authenticated by Tor itself. Keep the
    # original http/https scheme but reject non-web schemes.
    scheme = parsed.scheme.casefold()
    if scheme not in {"http", "https"}:
        return ""
    return value


def extract_onion_urls(text: str, *, limit: int = policy_site_value('legacy.novelfinder.services.onion_research.extract_onion_urls.limit.L91', 'site_7827907d4c1ebd7917351b8f')) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for match in _ONION_IN_TEXT_RE.finditer(str(text or "")):
        raw = match.group(0).rstrip(".,;:)]}>")
        url = normalize_onion_url(raw)
        if not url:
            # Regex can start directly at the hostname.
            url = normalize_onion_url("http://" + raw)
        if url and url not in seen:
            seen.add(url)
            output.append(url)
            if len(output) >= max(1, int(limit)):
                break
    return output


def _onion_from_href(href: str) -> str:
    raw = unquote(str(href or "").strip())
    if not raw:
        return ""
    candidates = [raw]
    try:
        parsed = urlparse(raw if "://" in raw else "https://ahmia.fi" + raw)
        for values in parse_qs(parsed.query).values():
            candidates.extend(unquote(value) for value in values)
    except Exception:
        pass
    for candidate in candidates:
        urls = extract_onion_urls(candidate, limit=1)
        if urls:
            return urls[0]
    return ""


def search_ahmia(*, query: str, count: int, timeout: int = policy_site_value('legacy.novelfinder.services.onion_research.search_ahmia.timeout.L126', 'site_9e3e773068a844680ebe3cd6')) -> list[dict[str, Any]]:
    """Search Ahmia's public index and return only valid onion v3 results.

    Ahmia itself is clearnet, so this discovery step does not require a local
    Tor listener. Fetching the resulting .onion pages still goes through Tor.
    """
    response = _http_session().get(
        "https://ahmia.fi/search/",
        params={"q": query},
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
        },
        timeout=max(10, int(timeout)),
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")
    output: list[dict[str, Any]] = []
    seen: set[str] = set()

    # Ahmia markup changes occasionally, so avoid depending on one CSS class.
    # Any anchor that contains a valid v3 onion address is eligible.
    for anchor in soup.find_all("a", href=True):
        url = _onion_from_href(str(anchor.get("href") or ""))
        if not url or url in seen:
            continue
        seen.add(url)
        container = anchor.find_parent(["li", "article", "div"])
        snippet = ""
        if container is not None:
            snippet = container.get_text(" ", strip=True)
        title = anchor.get_text(" ", strip=True) or urlparse(url).hostname or url
        output.append(
            {
                "query": query,
                "provider": "ahmia",
                "network": "tor_index",
                "title": title[:700],
                "url": url,
                "snippet": snippet[:1800],
                "onion_v3": True,
            }
        )
        if len(output) >= max(1, int(count)):
            break
    return output


class OnionIndex:
    """Small persistent index of onion pages discovered by NovelFinder."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        with self._lock, closing(self._connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS onion_pages (
                    url TEXT PRIMARY KEY,
                    service_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    snippet TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    query_text TEXT NOT NULL DEFAULT '',
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    last_success REAL,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    avg_latency_ms REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_onion_pages_last_seen
                    ON onion_pages(last_seen DESC);
                CREATE INDEX IF NOT EXISTS idx_onion_pages_service_id
                    ON onion_pages(service_id);
                """
            )

    def upsert(
        self,
        *,
        url: str,
        title: str = "",
        snippet: str = "",
        source: str = "",
        query: str = "",
    ) -> bool:
        normalized = normalize_onion_url(url)
        service_id = onion_service_id(normalized)
        if not normalized or not service_id:
            return False
        now = time.time()
        with self._lock, closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO onion_pages(
                    url, service_id, title, snippet, source, query_text,
                    first_seen, last_seen
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title=CASE WHEN length(excluded.title) > length(title)
                               THEN excluded.title ELSE title END,
                    snippet=CASE WHEN length(excluded.snippet) > length(snippet)
                                 THEN excluded.snippet ELSE snippet END,
                    source=CASE WHEN excluded.source <> '' THEN excluded.source ELSE source END,
                    query_text=CASE WHEN excluded.query_text <> '' THEN excluded.query_text ELSE query_text END,
                    last_seen=excluded.last_seen
                """,
                (
                    normalized,
                    service_id,
                    str(title or "")[:1000],
                    str(snippet or "")[:5000],
                    str(source or "")[:120],
                    str(query or "")[:2000],
                    now,
                    now,
                ),
            )
        return True

    def mark_fetch(self, *, url: str, success: bool, latency_ms: float = 0.0) -> None:
        normalized = normalize_onion_url(url)
        if not normalized:
            return
        now = time.time()
        with self._lock, closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT success_count, avg_latency_ms FROM onion_pages WHERE url=?",
                (normalized,),
            ).fetchone()
            if row is None:
                self.upsert(url=normalized, source="crawler")
                row = connection.execute(
                    "SELECT success_count, avg_latency_ms FROM onion_pages WHERE url=?",
                    (normalized,),
                ).fetchone()
            if success:
                old_count = int(row["success_count"] or 0) if row else 0
                old_avg = float(row["avg_latency_ms"] or 0.0) if row else 0.0
                new_avg = (
                    ((old_avg * old_count) + max(0.0, float(latency_ms))) / (old_count + 1)
                    if latency_ms > 0
                    else old_avg
                )
                connection.execute(
                    """
                    UPDATE onion_pages
                    SET last_seen=?, last_success=?, success_count=success_count+1,
                        avg_latency_ms=?
                    WHERE url=?
                    """,
                    (now, now, new_avg, normalized),
                )
            else:
                connection.execute(
                    """
                    UPDATE onion_pages
                    SET last_seen=?, failure_count=failure_count+1
                    WHERE url=?
                    """,
                    (now, normalized),
                )

    def search(self, query: str, *, limit: int = policy_site_value('legacy.novelfinder.services.onion_research.search.limit.L302', 'site_e1c9a45c6e478a6953b58ab5')) -> list[dict[str, Any]]:
        clean = " ".join(str(query or "").split())[:1000]
        # Prefer distinctive tokens. Chinese phrases are often unspaced, so
        # also retain the full query as a LIKE probe.
        tokens = [token.strip('"\'()[]{}') for token in clean.split()]
        tokens = [token for token in tokens if len(token) >= 2][:6]
        probes = tokens or ([clean] if len(clean) >= 2 else [])
        if not probes:
            return []
        clauses = []
        args: list[Any] = []
        for probe in probes:
            clauses.append("(title LIKE ? OR snippet LIKE ? OR query_text LIKE ?)")
            like = "%" + probe + "%"
            args.extend([like, like, like])
        sql = (
            "SELECT * FROM onion_pages WHERE "
            + " OR ".join(clauses)
            + " ORDER BY success_count DESC, last_success DESC, last_seen DESC LIMIT ?"
        )
        args.append(max(1, int(limit)))
        with self._lock, closing(self._connect()) as connection, connection:
            rows = connection.execute(sql, args).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            output.append(
                {
                    "query": query,
                    "provider": "onion_index",
                    "network": "tor_index",
                    "title": str(row["title"] or row["url"]),
                    "url": str(row["url"]),
                    "snippet": str(row["snippet"] or "")[:1800],
                    "onion_v3": True,
                    "success_count": int(row["success_count"] or 0),
                    "failure_count": int(row["failure_count"] or 0),
                    "avg_latency_ms": round(float(row["avg_latency_ms"] or 0.0), 2),
                }
            )
        return output

    def stats(self) -> dict[str, Any]:
        with self._lock, closing(self._connect()) as connection, connection:
            row = connection.execute(
                """
                SELECT count(*) AS total,
                       sum(CASE WHEN success_count > 0 THEN 1 ELSE 0 END) AS reachable,
                       sum(success_count) AS successes,
                       sum(failure_count) AS failures
                FROM onion_pages
                """
            ).fetchone()
        return {
            "total": int(row["total"] or 0) if row else 0,
            "reachable": int(row["reachable"] or 0) if row else 0,
            "successes": int(row["successes"] or 0) if row else 0,
            "failures": int(row["failures"] or 0) if row else 0,
            "path": str(self.path),
        }
