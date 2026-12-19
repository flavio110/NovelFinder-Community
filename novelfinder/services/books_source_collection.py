"""Explicit index selection, bounded chapter collection and native library import.

Discovery provides candidates, never a claim that a whole work is complete.
Each collection records the requested chapter range and resumes only validated
local source snapshots. Network access occurs only in explicit API calls.
"""
from __future__ import annotations

from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from .books_chapter_fetch_a1 import _http_origin, fetch_chapter
from .books_index_discovery_a1 import discover_index
from .books_metadata_a1 import extract_metadata
from .books_reading_content import collect_reading_pages, reading_page
from .books_translation_validation import source_issues
from . import novel_library

VERSION = "books-source-collection-1"
MAX_RESPONSE_BYTES = 4_000_000
MAX_COLLECTION_BYTES = 12 * 1024 * 1024
MAX_PLAN_BYTES = 8 * 1024 * 1024
MAX_BATCH = 20
_ORDINAL = re.compile(r"(?:chapter|cap[ií]tulo)\s*(\d+)\b|第\s*(\d+)\s*[章回節节]", re.I)
Fetcher = Callable[..., tuple[str, str, int]]


def _encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value: Any) -> str:
    return sha256(_encoded(value)).hexdigest()


def _url(value: str) -> str:
    origin = _http_origin(value)
    parts = urlsplit(value)
    # A decoded path must not cross the declared work directory. Reject
    # encoded separators, dot traversal and ambiguous repeated decoding.
    path = unquote(parts.path or "/", errors="strict")
    if ("\\" in path or any(p in {".", ".."} for p in path.split("/"))
            or re.search(r"%(?:2f|5c|2e|25)", parts.path, re.I)
            or any(ord(c) < 32 or ord(c) == 127 for c in path)):
        raise ValueError("BOOKS_SOURCE_AMBIGUOUS_PATH")
    host = origin[1]
    if ":" in host:
        host = "[" + host + "]"
    default = 443 if origin[0] == "https" else 80
    authority = host if origin[2] == default else f"{host}:{origin[2]}"
    return parts._replace(netloc=authority, path=parts.path or "/", fragment="").geturl()


def _scope(value: str, index_url: str) -> str:
    value = _url(value)
    parts = urlsplit(value)
    if (_http_origin(value) != _http_origin(index_url) or parts.query
            or not parts.path.endswith("/") or parts.path == "/"):
        raise ValueError("Informe a pasta específica da obra, na mesma origem e terminada por /.")
    return value


def _within(url: str, scope: str) -> bool:
    url = _url(url)
    return (_http_origin(url) == _http_origin(scope)
            and unquote(urlsplit(url).path).startswith(unquote(urlsplit(scope).path)))


def _transport(fetcher: Fetcher | None, *, origin_url: str, work_scope: str | None = None) -> Fetcher:
    origin = _http_origin(origin_url)

    def guarded(url: str, *, timeout: float, max_bytes: int) -> tuple[str, str, int]:
        requested = _url(url)
        if _http_origin(requested) != origin or (work_scope and not _within(requested, work_scope)):
            raise ValueError("BOOKS_SOURCE_OUTSIDE_WORK")
        selected = fetcher
        if selected is None:
            from .scrapling_research_assist import fetch_html
            selected = fetch_html
        final, body, status = selected(requested, timeout=timeout, max_bytes=min(max_bytes, MAX_RESPONSE_BYTES))
        final = _url(final)
        if _http_origin(final) != origin or (work_scope and not _within(final, work_scope)):
            raise ValueError("BOOKS_SOURCE_RESPONSE_OUTSIDE_WORK")
        if not isinstance(body, str) or len(body.encode("utf-8")) > min(max_bytes, MAX_RESPONSE_BYTES):
            raise ValueError("BOOKS_SOURCE_RESPONSE_TOO_LARGE")
        return final, body, status

    return guarded


def discover_source(index_url: str, *, work_scope_url: str = "", max_pages: int = 12,
                    fetcher: Fetcher | None = None) -> dict[str, Any]:
    """Fetch an explicit public index; return provenance-bearing candidates."""
    index_url = _url(index_url)
    explicit_scope = _scope(work_scope_url, index_url) if work_scope_url else None
    guarded = _transport(fetcher, origin_url=index_url)
    final, html, _, attempts = fetch_chapter(url=index_url, fetcher=guarded, max_attempts=2)
    result = discover_index(initial_url=final, initial_html=html, fetcher=guarded,
                            max_pages=max_pages, work_scope_url=explicit_scope)
    metadata = extract_metadata(html, final)
    return {"version": VERSION, "requested_index_url": index_url, "index_url": final,
            "title": unescape(metadata.get("title", ""))[:300],
            "author": unescape(metadata.get("author", ""))[:300],
            "discovery": result, "initial_fetch_attempts": len(attempts)}


def prepare_collection(discovered: dict[str, Any], *, title: str, source_language: str,
                       first_chapter: int, last_chapter: int,
                       license_authorized: bool, authorization_basis: str) -> dict[str, Any]:
    """Freeze an explicit selection; missing, ambiguous or unscoped entries fail."""
    if license_authorized is not True or not isinstance(authorization_basis, str) or not authorization_basis.strip():
        raise ValueError("Confirme a autorização da fonte e descreva sua base antes de coletar.")
    if source_language not in novel_library.LANGUAGES:
        raise ValueError("Idioma original não suportado.")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise ValueError("Informe um título de até 300 caracteres.")
    if (type(first_chapter) is not int or type(last_chapter) is not int
            or not 1 <= first_chapter <= last_chapter <= 99999
            or last_chapter - first_chapter + 1 > novel_library.MAX_CHAPTERS):
        raise ValueError("Intervalo de capítulos inválido ou acima do limite de 5.000 capítulos.")
    if not isinstance(discovered, dict) or discovered.get("version") != VERSION:
        raise ValueError("Confira novamente o índice antes de coletar.")
    index_url = _url(discovered["index_url"])
    discovery = discovered["discovery"]
    if discovery.get("candidates_truncated"):
        raise ValueError("O limite de candidatos foi atingido; use um índice menor para conferir possíveis conflitos.")
    scope = _scope(str((discovery.get("scope") or {}).get("url_prefix") or ""), index_url)
    numbers = list(range(first_chapter, last_chapter + 1))
    requested = set(numbers)
    ambiguous = {row.get("number") for row in discovery.get("conflicts", []) if isinstance(row, dict)}
    if requested & ambiguous:
        raise ValueError("O índice contém URLs conflitantes para capítulos selecionados.")
    entries: dict[int, dict[str, Any]] = {}
    for row in discovery.get("chapter_candidates", []):
        if (not isinstance(row, dict) or type(row.get("number")) is not int
                or row["number"] not in requested or row.get("scope_status") != "within"):
            continue
        number = row["number"]
        url = _url(row["url"])
        page = _url(row["source_page_url"])
        if not _within(url, scope) or _http_origin(page) != _http_origin(index_url):
            raise ValueError("Candidato de capítulo fora da obra.")
        if number in entries and entries[number]["url"] != url:
            raise ValueError("O índice contém URLs conflitantes para um capítulo.")
        anchor = row.get("anchor_text")
        if not isinstance(anchor, str) or not anchor.strip() or len(anchor) > 1000:
            raise ValueError("Capítulo sem título rastreável no índice.")
        entries.setdefault(number, {"number": number, "url": url,
                                    "anchor_text": anchor, "source_page_url": page})
    missing = [n for n in numbers if n not in entries]
    if missing:
        raise ValueError("Capítulos solicitados ausentes ou sem escopo confirmado: " + ", ".join(map(str, missing[:30])))
    if len({row["url"] for row in entries.values()}) != len(entries):
        raise ValueError("A mesma URL foi associada a capítulos diferentes.")
    plan = {"version": VERSION, "title": title.strip(), "author": str(discovered.get("author") or "")[:300],
            "index_url": index_url, "work_scope_url": scope, "source_language": source_language,
            "license_authorized": True, "authorization_basis": authorization_basis.strip()[:2000],
            "required_chapters": numbers, "entries": [entries[n] for n in numbers],
            "coverage": "requested_chapters_only",
            "discovery_limited": bool(discovery.get("truncated") or discovery.get("candidates_truncated") or discovery.get("errors"))}
    if len(_encoded(plan)) > MAX_PLAN_BYTES:
        raise ValueError("Índice selecionado acima do limite de armazenamento.")
    return plan


def _validated_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Revalidate persisted/UI input instead of trusting a prior preparation."""
    if not isinstance(plan, dict) or plan.get("version") != VERSION or plan.get("coverage") != "requested_chapters_only":
        raise ValueError("Plano de coleta inválido.")
    numbers, entries = plan.get("required_chapters"), plan.get("entries")
    if not isinstance(numbers, list) or not numbers or not isinstance(entries, list):
        raise ValueError("Plano de coleta sem capítulos.")
    if (len(numbers) > novel_library.MAX_CHAPTERS or any(type(n) is not int for n in numbers)
            or not 1 <= numbers[0] <= numbers[-1] <= 99999
            or numbers[-1] - numbers[0] + 1 != len(numbers)
            or numbers != list(range(numbers[0], numbers[-1] + 1))):
        raise ValueError("Sequência de coleta inválida.")
    discovered = {"version": VERSION, "index_url": plan.get("index_url"), "author": plan.get("author"),
                  "discovery": {"scope": {"url_prefix": plan.get("work_scope_url")},
                                "chapter_candidates": [dict(row, scope_status="within") for row in entries],
                                "truncated": plan.get("discovery_limited", False)}}
    checked = prepare_collection(discovered, title=plan.get("title"), source_language=plan.get("source_language"),
                                  first_chapter=numbers[0], last_chapter=numbers[-1],
                                  license_authorized=plan.get("license_authorized"),
                                  authorization_basis=plan.get("authorization_basis"))
    if checked != plan:
        raise ValueError("Plano de coleta alterado ou com campos inesperados.")
    return checked


def _identity(number: int, anchor: str, heading: str) -> bool:
    hits = [int(a or b) for a, b in _ORDINAL.findall(heading)]
    if hits:
        return set(hits) == {number}
    # No invented chapter label: when a heading omits its ordinal, the real
    # index title must match that heading exactly after whitespace/case folding.
    norm = lambda value: " ".join(value.split()).casefold()
    return bool(heading.strip()) and norm(anchor) == norm(heading)


def _safe_path(root: Path, *parts: str) -> Path:
    path = root.joinpath(*parts)
    if path.resolve() != path.absolute() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Pasta de coleta contém um redirecionamento de caminho.")
    return path


def _load_cache(path: Path, entry: dict[str, Any], plan: dict[str, Any], plan_id: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        if path.stat().st_size > novel_library.MAX_CHAPTER_BYTES + 65536:
            return None
        record = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(record, dict) or not isinstance(record.get("chapter"), dict):
            return None
        chapter = record["chapter"]
        pages = chapter.get("source_pages")
        if (record.get("plan_id") != plan_id or record.get("sha256") != _digest(chapter)
                or type(chapter.get("chapter_number")) is not int or chapter["chapter_number"] != entry["number"]
                or chapter.get("index_anchor_text") != entry["anchor_text"]
                or chapter.get("index_page_url") != entry["source_page_url"]
                or not isinstance(chapter.get("text"), str)
                or len(chapter["text"].encode("utf-8")) > novel_library.MAX_CHAPTER_BYTES
                or chapter.get("text_sha256") != sha256(chapter["text"].encode("utf-8")).hexdigest()
                or source_issues(chapter) or chapter.get("parts_validated") is not True
                or not _identity(entry["number"], entry["anchor_text"], chapter.get("source_title", ""))
                or not isinstance(pages, list) or not 1 <= len(pages) <= 12
                or not all(_within(page, plan["work_scope_url"]) for page in pages)
                or chapter.get("url") != entry["url"]):
            return None
        return chapter
    except (ValueError, KeyError, TypeError, UnicodeError, OSError):
        return None


def collect_source_book(data_dir: Path | str, plan: dict[str, Any], *, max_chapters: int = 10,
                        fetcher: Fetcher | None = None) -> dict[str, Any]:
    """Collect one bounded batch, resume verified snapshots and import once ready.

The request is explicit and rights-checked before any network or filesystem
mutation. Production writes occur only through this native service.
"""
    plan = _validated_plan(plan)
    if type(max_chapters) is not int or not 1 <= max_chapters <= MAX_BATCH:
        raise ValueError("Tamanho do lote de coleta inválido.")
    from .atomic_state_io import named_file_lock
    from .safe_io import atomic_write_json
    root = Path(data_dir).resolve()
    plan_id = _digest(plan)
    folder = _safe_path(root, "books_imports", plan_id)
    with named_file_lock("books_source_" + sha256(str(folder).encode()).hexdigest(), timeout=0):
        folder.mkdir(parents=True, exist_ok=True)
        plan_path = _safe_path(folder, "plan.json")
        if plan_path.exists():
            if plan_path.stat().st_size > MAX_PLAN_BYTES or json.loads(plan_path.read_bytes()) != plan:
                raise ValueError("O plano de coleta salvo mudou; confira novamente o índice.")
        else:
            atomic_write_json(plan_path, plan)
        chapters: dict[int, dict[str, Any]] = {}
        total_bytes = 0
        for entry in plan["entries"]:
            path = _safe_path(folder, f"chapter_{entry['number']}.json")
            chapter = _load_cache(path, entry, plan, plan_id)
            if chapter is not None:
                total_bytes += len(_encoded(chapter))
                if total_bytes > MAX_COLLECTION_BYTES:
                    raise ValueError("A seleção excede o limite de tamanho; escolha um intervalo menor.")
                chapters[entry["number"]] = chapter
        reused = len(chapters)
        guarded = _transport(fetcher, origin_url=plan["index_url"], work_scope=plan["work_scope_url"])
        processed = 0
        errors = []
        for entry in plan["entries"]:
            number = entry["number"]
            if number in chapters:
                continue
            if processed >= max_chapters:
                break
            processed += 1
            try:
                final, html, _, _ = fetch_chapter(url=entry["url"], fetcher=guarded, max_attempts=2)
                heading = reading_page(html)["title"]
                if not _identity(number, entry["anchor_text"], heading):
                    raise ValueError("O título da página não confirma o capítulo selecionado.")
                extracted = collect_reading_pages(final, html, guarded)
                text = extracted["text"]
                chapter = {"chapter_number": number, "text": text,
                           "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
                           "url": entry["url"], "source_title": heading,
                           "index_anchor_text": entry["anchor_text"], "index_page_url": entry["source_page_url"],
                           "source_pages": extracted["source_pages"], "parts_validated": True,
                           "extraction_version": extracted["extraction_version"]}
                if source_issues(chapter) or len(text.encode("utf-8")) > novel_library.MAX_CHAPTER_BYTES:
                    raise ValueError("O texto extraído não passou na validação de origem.")
                if any(c["text_sha256"] == chapter["text_sha256"] for c in chapters.values()):
                    raise ValueError("O capítulo repete integralmente o texto de outro capítulo.")
                size = len(_encoded(chapter))
                if total_bytes + size > MAX_COLLECTION_BYTES:
                    raise ValueError("A seleção excede o limite de tamanho; escolha um intervalo menor.")
                atomic_write_json(_safe_path(folder, f"chapter_{number}.json"),
                                  {"plan_id": plan_id, "sha256": _digest(chapter), "chapter": chapter})
                total_bytes += size
                chapters[number] = chapter
            except Exception as exc:
                errors.append({"chapter_number": number, "error": str(exc)[:300]})
                break
        missing = [n for n in plan["required_chapters"] if n not in chapters]
        result = {"version": VERSION, "plan_id": plan_id, "status": "blocked" if errors else "collecting",
                  "total_chapters": len(plan["required_chapters"]), "completed_chapters": len(chapters),
                  "pending_chapters": missing, "reused_chapters": reused, "processed_chapters": processed,
                  "errors": errors, "coverage": "requested_chapters_only"}
        if not missing:
            manifest = {"title": plan["title"], "author": plan["author"], "source_url": plan["index_url"],
                        "source_language": plan["source_language"], "license_authorized": True,
                        "authorization_basis": plan["authorization_basis"],
                        "required_chapters": plan["required_chapters"],
                        "source_collection": {key: plan[key] for key in (
                            "version", "index_url", "work_scope_url", "required_chapters", "coverage", "discovery_limited")},
                        "chapters": [chapters[n] for n in plan["required_chapters"]]}
            try:
                outcome = novel_library.import_book(root, _encoded(manifest))
                result.update(status="imported", reference=outcome["reference"], created=outcome["created"])
            except Exception as exc:
                result.update(status="blocked", errors=[{"chapter_number": None, "error": str(exc)[:300]}])
        atomic_write_json(_safe_path(folder, "state.json"), result)
        return result
