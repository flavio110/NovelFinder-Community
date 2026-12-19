"""Bounded, same-origin discovery of book indexes and their pagination.

Discovery returns evidence, never a completeness claim: every chapter
candidate keeps its real anchor text, the effective page it was found on
and whether it lies inside the work scope.  The scope is explicit when the
caller supplies one, inferred only from a recognized work boundary in the
initial URL (``/book/<id>/``, ``/novel/<slug>/``), and otherwise reported
as unknown instead of being invented.  Pagination is followed only on the
initial origin and inside the index directory, within a hard page budget
that failed fetches also consume.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import unquote, urljoin, urlsplit

from novelfinder.services.books_chapter_fetch_a1 import _http_origin
from novelfinder.services.books_embedded_index_a1 import extract_embedded_numbers

_MAX_PAGES = 50
_MAX_CANDIDATES = 5000
_MAX_CHAPTER_NUMBER = 99999
_WORK_MARKERS = {"book", "books", "novel", "novels", "fiction", "work", "works"}
_INDEX_LEAVES = {
    "index", "index.html", "index.htm", "directory", "catalog", "catalogue",
    "toc", "contents", "chapters", "chapter-list", "list",
}
_CHAPTER_TEXT = re.compile(
    r"(?i)(?:\bchapter|\bcap[ií]tulo|\bcapitulo)\s*(\d+)(?!\d)"
    r"|第\s*(\d+)(?!\d)\s*[章回節节]"
)
_NAV_TERMS = (
    "next", "more", "próxima", "proxima", "seguinte", "下一页", "下頁", "更多",
    "contents", "directory", "catalog", "catalogue", "toc", "índice", "indice",
    "目錄", "目录", "章节列表",
)
_CHAPTER_PATH = re.compile(r"(?i)(?:chapter|cap[ií]tulo|capitulo)[_-]?\d+")


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, Any]] = []
        self._href = ""
        self._rel: list[str] = []
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            values = dict(attrs)
            self._href = values.get("href") or ""
            self._rel = str(values.get("rel") or "").casefold().split()
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href:
            self.rows.append({
                "href": self._href,
                "rel": list(self._rel),
                "text": re.sub(r"\s+([:;,.!?])", r"\1",
                               " ".join(" ".join(self._text).split())),
            })
            self._href = ""
            self._rel = []
            self._text = []


def _chapter_number(text: str) -> int | None:
    """Ordinal claimed by the anchor text itself, or None.

    A filename number never substitutes for the anchor, and an ordinal
    above the supported range is rejected whole instead of truncated.
    """
    hits = [int(a or b) for a, b in _CHAPTER_TEXT.findall(text or "")]
    if not hits:
        return None
    if any(not 1 <= hit <= _MAX_CHAPTER_NUMBER for hit in hits):
        return None
    return hits[0]


def _has_unsupported_ordinal(text: str) -> bool:
    hits = [int(a or b) for a, b in _CHAPTER_TEXT.findall(text or "")]
    return bool(hits) and any(not 1 <= hit <= _MAX_CHAPTER_NUMBER for hit in hits)


def _unsafe_href(href: str) -> bool:
    return (
        not href
        or href != href.strip()
        or "\\" in href
        or any(ord(char) <= 32 or ord(char) == 127 for char in href)
    )


def _decoded_path(path: str) -> str:
    try:
        return unquote(path or "/", errors="strict")
    except (UnicodeDecodeError, ValueError):
        return path or "/"


def _normalized_path(path: str) -> str:
    """Dot-segment-free decoded path, for scope and identity checks."""
    decoded = _decoded_path(path)
    parts: list[str] = []
    for segment in decoded.split("/"):
        if segment in {"", "."}:
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    normalized = "/" + "/".join(parts)
    if decoded.endswith("/") and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def _identity(url: str) -> tuple[Any, str, str] | None:
    try:
        origin = _http_origin(url)
    except ValueError:
        return None
    parts = urlsplit(url)
    return origin, _normalized_path(parts.path), parts.query


def _strip_fragment(url: str) -> str:
    return urlsplit(url)._replace(fragment="").geturl()


def _infer_scope(initial_url: str) -> tuple[str, str | None]:
    parts = urlsplit(initial_url)
    segments = [segment for segment in parts.path.split("/") if segment]
    for index, segment in enumerate(segments[:-1]):
        if segment.casefold() in _WORK_MARKERS:
            prefix_path = "/" + "/".join(segments[:index + 2]) + "/"
            return "inferred", parts._replace(
                path=prefix_path, query="", fragment="").geturl()
    return "unknown", None


def _validate_scope(scope_url: str, initial_url: str) -> str:
    if _unsafe_href(scope_url):
        raise ValueError("BOOKS_SCOPE_INVALID")
    parts = urlsplit(scope_url)
    if parts.query or parts.fragment:
        raise ValueError("BOOKS_SCOPE_INVALID")
    if not parts.path.endswith("/") or parts.path == "/":
        raise ValueError("BOOKS_SCOPE_INVALID")
    if _normalized_path(parts.path) != _decoded_path(parts.path):
        raise ValueError("BOOKS_SCOPE_INVALID")
    if _http_origin(scope_url) != _http_origin(initial_url):
        raise ValueError("BOOKS_SCOPE_INVALID")
    return scope_url


def _index_directory(initial_url: str) -> str | None:
    """Directory pagination may stay in, or None for an ambiguous leaf.

    ``/catalog/foo`` does not authorize the parent catalog: only a
    recognized index leaf, a file leaf, or a directory URL names the
    directory its pagination belongs to.
    """
    path = urlsplit(initial_url).path or "/"
    if path.endswith("/"):
        return _normalized_path(path)
    leaf = path.rsplit("/", 1)[-1]
    if leaf.casefold() in _INDEX_LEAVES or "." in leaf:
        return _normalized_path(path.rsplit("/", 1)[0] + "/")
    return None


def discover_index(*, initial_url: str, initial_html: str,
                   fetcher: Callable[..., tuple[str, str, int]],
                   max_pages: int = 12, work_scope_url: str | None = None,
                   max_candidates: int | None = None) -> dict[str, Any]:
    origin = _http_origin(initial_url)  # unsafe initial URLs fail first
    initial_url = _strip_fragment(initial_url)
    if work_scope_url:
        scope_basis = "explicit"
        scope_prefix: str | None = _validate_scope(work_scope_url, initial_url)
    else:
        scope_basis, scope_prefix = _infer_scope(initial_url)
    scope_path = _normalized_path(urlsplit(scope_prefix).path) if scope_prefix else None
    index_directory = _index_directory(initial_url)
    initial_path = _normalized_path(urlsplit(initial_url).path)

    try:
        page_limit = max(1, min(int(max_pages), _MAX_PAGES))
    except (TypeError, ValueError):
        page_limit = 1
    if max_candidates is None:
        candidate_limit = _MAX_CANDIDATES
    else:
        try:
            candidate_limit = int(max_candidates)
        except (TypeError, ValueError):
            candidate_limit = 0
        if candidate_limit < 1:
            raise ValueError("BOOKS_CANDIDATE_LIMIT_INVALID")
        candidate_limit = min(candidate_limit, _MAX_CANDIDATES)

    def scope_status(url: str) -> str:
        identity = _identity(url)
        if identity is None or identity[0] != origin:
            return "outside"
        if scope_path is None:
            return "unknown"
        return "within" if identity[1].startswith(scope_path) else "outside"

    def pagination_allowed(url: str) -> bool:
        identity = _identity(url)
        if identity is None or identity[0] != origin:
            return False
        if _CHAPTER_PATH.search(urlsplit(url).path.rsplit("/", 1)[-1]):
            return False
        if identity[1] == initial_path:
            return True
        if index_directory and identity[1].startswith(index_directory):
            return True
        return bool(scope_path and identity[1].startswith(scope_path))

    queue: list[tuple[str, str]] = [(initial_url, initial_html)]
    queued = {_identity(initial_url)}
    seen: set[Any] = set()
    pages_visited: list[str] = []
    numbers: set[int] = set()
    errors: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    candidate_keys: set[tuple[int, Any, str]] = set()
    fetch_attempts = 0
    truncated = False

    while queue:
        current_url, body = queue.pop(0)
        identity = _identity(current_url)
        if identity in seen:
            continue
        seen.add(identity)
        pages_visited.append(current_url)
        numbers.update(extract_embedded_numbers(body))
        parser = _Links()
        parser.feed(body)
        frontier: list[str] = []
        for row in parser.rows:
            href = row["href"]
            if _unsafe_href(href):
                continue
            absolute = _strip_fragment(urljoin(current_url, href))
            number = _chapter_number(row["text"])
            if number is not None:
                numbers.add(number)
                key = (number, _identity(absolute) or absolute, current_url)
                if key not in candidate_keys:
                    candidate_keys.add(key)
                    candidates.append({
                        "number": number,
                        "url": absolute,
                        "anchor_text": row["text"],
                        "source_page_url": current_url,
                        "scope_status": scope_status(absolute),
                    })
                continue
            if _has_unsupported_ordinal(row["text"]):
                continue
            is_navigation = (
                "next" in row["rel"]
                or any(term in row["text"].casefold() for term in _NAV_TERMS)
            )
            if not is_navigation or not pagination_allowed(absolute):
                continue
            target = _identity(absolute)
            if target in seen or target in queued:
                continue
            queued.add(target)
            frontier.append(absolute)
        for url in frontier:
            if fetch_attempts >= page_limit - 1 or len(pages_visited) + len(queue) >= page_limit:
                truncated = True
                continue
            fetch_attempts += 1
            try:
                final_url, html, status = fetcher(url, timeout=20, max_bytes=4_000_000)
                if int(status) != 200:
                    raise ValueError(f"HTTP {int(status)}")
                final_url = _strip_fragment(str(final_url or ""))
                if not pagination_allowed(final_url):
                    raise ValueError("BOOKS_INDEX_REDIRECT_OUTSIDE_SCOPE")
            except Exception as exc:
                errors.append({"url": url, "error": type(exc).__name__ + ": " + str(exc)[:200]})
                continue
            # The requested URL and its redirect target are the same page:
            # neither spelling may be requested again from a later page.
            queued.add(_identity(final_url))
            queue.append((final_url, html))

    if queue:
        truncated = True
    candidates_truncated = len(candidates) > candidate_limit
    retained = candidates[:candidate_limit]
    direct: dict[int, str] = {}
    urls_by_number: dict[int, dict[Any, str]] = {}
    for row in retained:
        if row["scope_status"] == "outside":
            continue
        direct.setdefault(row["number"], row["url"])
        identity = _identity(row["url"]) or row["url"]
        urls_by_number.setdefault(row["number"], {}).setdefault(identity, row["url"])
    conflicts = [
        {"number": number, "urls": sorted(urls.values())}
        for number, urls in sorted(urls_by_number.items()) if len(urls) > 1
    ]
    return {
        "numbers": sorted(numbers),
        "direct_links": direct,
        "pages_visited": pages_visited,
        "errors": errors,
        "chapter_candidates": retained,
        "conflicts": conflicts,
        "scope": {"basis": scope_basis, "url_prefix": scope_prefix},
        "truncated": truncated,
        "candidates_truncated": candidates_truncated,
        "candidate_limit": candidate_limit,
        "page_limit": page_limit,
        "fetch_attempts": fetch_attempts,
    }
