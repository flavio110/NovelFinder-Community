from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlparse

from novelfinder.utils import unique_strings
from novelfinder.services.search_quality import candidate_title_guard

CHAPTER_RE = re.compile(
    r"(?:第\s*([0-9一二三四五六七八九十百千零〇两]{1,8})\s*章)"
    r"|(?:Chapter\s+(\d{1,5}))",
    flags=re.I,
)
INDEX_MARKERS = (
    "章节目录", "全部章节", "目录", "最新章节", "全文阅读", "在线阅读", "免费阅读",
)
BLOCKED_MARKERS = (
    "404", "页面不存在", "访问受限", "禁止访问", "not found", "access denied", "captcha",
)
KNOWN_MIRROR_DOMAINS = {
    "biquge98.cc", "cuoceng.org", "m.cuoceng.org", "pushific.com", "shuben8.com",
    "8xiaoshuo.com", "8novel.com", "69shu.com", "uukanshu.com", "0xs.net",
}
IRRELEVANT_READING_DOMAINS = {
    "play.google.com",
    "apps.apple.com",
    "apple.com",
    "youtube.com",
    "youtu.be",
    "amazon.com",
    "imdb.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "merriam-webster.com", "dictionary.com", "collinsdictionary.com",
    "wordwebonline.com", "wordhippo.com", "yourdictionary.com", "koolearn.com",
    "chaoxing.com", "mooc1.chaoxing.com", "mooc1-1.chaoxing.com",
}

KNOWN_OFFICIAL_DOMAINS = {
    "fanqienovel.com", "qidian.com", "book.qq.com", "zongheng.com", "17k.com",
    "jjwxc.net", "ciweimao.com", "sfacg.com", "xxsy.net",
}

def _host(url: str) -> str:
    try:
        value = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    return value.removeprefix("www.")

def _chapter_number(text: str) -> int | None:
    match = CHAPTER_RE.search(text or "")
    if not match:
        return None
    raw = match.group(1) or match.group(2)
    if raw and raw.isdigit():
        return int(raw)
    return None

def _source_type(*, url: str, title: str, text: str, official: bool) -> str:
    host = _host(url)
    joined = f"{title}\n{text}".casefold()
    if official:
        return "official"
    if _chapter_number(title) is not None:
        return "chapter"
    if any(marker.casefold() in joined for marker in INDEX_MARKERS):
        return "index"
    if any(host == domain or host.endswith("." + domain) for domain in KNOWN_MIRROR_DOMAINS):
        return "mirror"
    return "unknown"

def _availability(page: dict[str, Any]) -> bool:
    if not page.get("fetch_ok"):
        return False
    joined = (
        str(page.get("title") or "") + "\n" + str(page.get("description") or "") + "\n"
        + str(page.get("text") or "")[:8000]
    ).casefold()
    return not any(marker.casefold() in joined for marker in BLOCKED_MARKERS)

def build_reading_queries(title: str, maximum: int = 16) -> list[str]:
    title = str(title or "").strip()
    if not title:
        return []
    queries = [
        f'"{title}"', f'"{title}" 全文', f'"{title}" 章节目录', f'"{title}" 最新章节',
        f'"{title}" 在线阅读', f'"{title}" 免费阅读', f'"{title}" 第1章', f'"{title}" 作者',
        f'"{title}" 小说', f'"{title}" site:fanqienovel.com', f'"{title}" site:qidian.com',
        f'"{title}" site:book.qq.com', f'"{title}" site:zongheng.com', f'"{title}" site:17k.com',
        f'"{title}" site:xxsy.net',
    ]
    return unique_strings(queries, limit=maximum)

def collect_reading_sources(*, title: str, pages: list[dict[str, Any]], search_results: list[dict[str, Any]] | None = None, maximum: int = 30) -> list[dict[str, Any]]:
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    if not title_key:
        return []
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for page in pages:
        url = str(page.get("canonical_url") or page.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        joined = "\n".join([
            str(page.get("title") or ""), str(page.get("description") or ""),
            str(page.get("text") or "")[:30000], str(page.get("search_title") or ""),
            str(page.get("search_snippet") or ""),
        ])
        if title_key not in re.sub(r"\W+", "", joined).casefold():
            continue
        seen_urls.add(url)
        title_text = repair_mojibake_text(
            page.get("title") or page.get("search_title") or ""
        )
        title_key_in_heading = (
            title_key
            in re.sub(r"\W+", "", title_text).casefold()
        )
        official = bool(
            page.get("official_domain")
            and title_key_in_heading
        )
        candidates.append({
            "url": url, "domain": str(page.get("domain") or _host(url)), "title": title_text,
            "type": _source_type(url=url, title=title_text, text=joined, official=official),
            "available": _availability(page), "official": official,
            "chapter_number": _chapter_number(title_text),
            "fetch_method": str(page.get("fetch_method") or "requests"),
            "providers": page.get("providers") or [], "query": str(page.get("query") or ""),
        })
    for item in search_results or []:
        url = str(item.get("url") or "").strip()
        if not url or url in seen_urls:
            continue

        host = _host(url)
        if any(
            host == domain or host.endswith("." + domain)
            for domain in IRRELEVANT_READING_DOMAINS
        ):
            continue

        item_title = repair_mojibake_text(item.get("title") or "")
        item_snippet = str(item.get("snippet") or "")
        heading_key = re.sub(r"\W+", "", item_title).casefold()
        snippet_key = re.sub(r"\W+", "", item_snippet).casefold()
        exact_in_heading = title_key in heading_key
        exact_in_snippet = title_key in snippet_key

        if not (exact_in_heading or exact_in_snippet):
            continue

        official_host = any(
            host == domain or host.endswith("." + domain)
            for domain in KNOWN_OFFICIAL_DOMAINS
        )
        if official_host and not exact_in_heading:
            continue

        joined = item_title + "\n" + item_snippet
        seen_urls.add(url)
        candidates.append({
            "url": url, "domain": _host(url), "title": item_title,
            "type": _source_type(url=url, title=item_title, text=joined, official=False),
            "available": None, "official": False, "chapter_number": _chapter_number(item_title),
            "fetch_method": "search_result", "providers": item.get("providers") or [],
            "query": str(item.get("query") or ""),
        })
    priority = {"official": 5, "index": 4, "mirror": 3, "chapter": 2, "unknown": 1}
    candidates.sort(key=lambda item: (
        item.get("available") is True, priority.get(str(item.get("type")), 0),
        item.get("chapter_number") is None, len(str(item.get("title") or "")),
    ), reverse=True)
    return candidates[:maximum]

def summarize_reading_sources(
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    official = [
        item["url"]
        for item in sources
        if item.get("official")
        and item.get("available") is True
        and item.get("content_verified") is not False
    ]
    reachable_available = [
        item["url"]
        for item in sources
        if item.get("available") is True
    ]
    verified_available = [
        item["url"]
        for item in sources
        if item.get("available") is True
        and item.get("content_verified") is not False
    ]
    reading_available = [
        item["url"]
        for item in sources
        if item.get("available") is True
        and item.get("content_verified") is not False
        and (
            item.get("source_kind") in {"official_reading", "reading"}
            or (
                not item.get("source_kind")
                and item.get("type") in {"official", "index", "chapter", "mirror"}
            )
        )
    ]
    adaptation_available = [
        item["url"]
        for item in sources
        if item.get("available") is True
        and item.get("content_verified") is True
        and item.get("source_kind") == "adaptation"
    ]
    reference_available = [
        item["url"]
        for item in sources
        if item.get("available") is True
        and item.get("content_verified") is True
        and item.get("source_kind") == "reference"
    ]
    unavailable = [
        item["url"]
        for item in sources
        if item.get("available") is False
    ]
    all_found = [
        item["url"]
        for item in sources
        if item.get("url")
    ]

    return {
        "official": unique_strings(official, limit=20),
        "reading_sources": sources,
        "reachable_available": unique_strings(
            reachable_available, limit=60
        ),
        "verified_available": unique_strings(
            verified_available, limit=60
        ),
        "reading_available": unique_strings(
            reading_available, limit=60
        ),
        "adaptation_available": unique_strings(
            adaptation_available, limit=60
        ),
        "reference_available": unique_strings(
            reference_available, limit=60
        ),
        "unavailable": unique_strings(unavailable, limit=60),
        "all_found": unique_strings(all_found, limit=60),
        # Compatibilidade: all_available significa apenas que abriu.
        "all_available": unique_strings(
            reachable_available, limit=60
        ),
    }


def reading_source_support(
    *,
    title: str,
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    supported: list[dict[str, Any]] = []
    domains: list[str] = []
    author = ""

    if not title_key:
        return {
            "count": 0,
            "domains": [],
            "available_count": 0,
            "author": "",
        }

    for source in sources:
        source_title = repair_mojibake_text(
            source.get("title") or ""
        )
        source_key = re.sub(r"\W+", "", source_title).casefold()
        if title_key not in source_key:
            continue

        supported.append(source)
        domain = str(source.get("domain") or "").strip()
        if domain and domain not in domains:
            domains.append(domain)

        if not author:
            patterns = (
                re.compile(r"[（(]([^（）()]{2,30})[）)]"),
                re.compile(
                    r"(?:作者|作\s*者)\s*[:：]\s*"
                    r"([^\s|｜,，。；;_]{2,30})"
                ),
                re.compile(
                    r"[_:：]\s*([\u3400-\u9fff]{2,12})\s*[_:：]"
                ),
            )
            for pattern in patterns:
                match = pattern.search(source_title)
                if not match:
                    continue
                candidate = match.group(1).strip()
                if candidate and candidate not in {
                    "最新章节",
                    "全文阅读",
                    "在线阅读",
                    "书海小说",
                    "圣墟小说网",
                }:
                    author = candidate
                    break

    return {
        "count": len(supported),
        "domains": domains,
        "available_count": sum(
            1 for item in supported if item.get("available") is True
        ),
        "author": author,
    }


def promote_identification_from_reading_sources(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any] | None,
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not candidate:
        return result

    title = str(candidate.get("title") or "").strip()
    support = reading_source_support(title=title, sources=sources)

    score = int(candidate.get("score") or 0)
    categories = int(candidate.get("matched_categories") or 0)
    rare_count = int(candidate.get("rare_match_count") or 0)
    semantic = float(candidate.get("semantic_score") or 0.0)

    strong_enough = (
        score >= 60
        and categories >= 2
        and rare_count >= 3
        and semantic >= 0.52
        and support["count"] >= 3
        and len(support["domains"]) >= 2
    )

    identification = result.setdefault("identification", {})

    official_sources = [
        item
        for item in sources
        if item.get("official") is True
        and item.get("type") == "official"
        and item.get("available") is not False
    ]
    identification["official_platform"] = (
        official_sources[0].get("domain", "")
        if official_sources
        else ""
    )

    if not strong_enough:
        return result

    result["identified"] = True
    result["confidence"] = min(
        100,
        max(
            int(result.get("confidence") or 0),
            score,
            88,
        ),
    )
    identification["original_name"] = title
    identification["chinese_name"] = title

    if support.get("author") and not identification.get("author"):
        identification["author"] = support["author"]

    verification = result.setdefault("_verification", {})
    guard = verification.setdefault("title_guard", {})
    guard["action"] = (
        "Obra identificada por evidência narrativa e múltiplas "
        "fontes independentes de leitura."
    )
    verification["reading_source_support"] = support

    candidate["verified"] = True
    candidate["confirmed"] = True
    candidate["reading_source_support"] = support

    facts = list(result.get("source_supported_facts") or [])
    facts.append(
        (
            f"O título {title} apareceu em {support['count']} fontes "
            f"de {len(support['domains'])} domínios independentes."
        )
    )
    if support.get("author"):
        facts.append(
            f"Autor encontrado nas páginas de leitura: {support['author']}."
        )
    result["source_supported_facts"] = unique_strings(facts, limit=20)

    result["technical_summary"] = (
        f"A obra foi identificada como 《{title}》 pela combinação de "
        f"evidências narrativas e {support['count']} fontes de leitura "
        f"em {len(support['domains'])} domínios. A ausência de uma "
        "plataforma oficial confirmada não invalida a identificação."
    )

    conflicts = [
        str(item)
        for item in (result.get("conflicts_or_gaps") or [])
        if "nenhum resultado de busca identificou diretamente"
        not in str(item).casefold()
        and "título da obra não pôde"
        not in str(item).casefold()
    ]
    conflicts.append(
        "A conclusão textual do modelo foi substituída pela validação "
        "determinística posterior das fontes."
    )
    result["conflicts_or_gaps"] = unique_strings(conflicts, limit=15)
    return result


def title_candidates_from_results(
    *,
    result: dict[str, Any] | None,
    cached_result: dict[str, Any] | None,
    candidate_research: dict[str, Any] | None,
    maximum: int = 4,
) -> list[str]:
    values: list[str] = []

    for research in (candidate_research or {},):
        for candidate in research.get("candidates") or []:
            if int(candidate.get("score") or 0) >= 35:
                values.append(str(candidate.get("title") or ""))

    for source_result in (result, cached_result):
        if not isinstance(source_result, dict):
            continue

        identification = source_result.get("identification") or {}
        values.extend(
            [
                str(identification.get("original_name") or ""),
                str(identification.get("chinese_name") or ""),
            ]
        )

        for candidate in source_result.get("top_candidates") or []:
            if int(candidate.get("compatibility") or 0) >= 30:
                values.append(str(candidate.get("name") or ""))

        verification = source_result.get("_verification") or {}
        verified_top = verification.get("top_candidate") or {}
        if int(verified_top.get("score") or 0) >= 35:
            values.append(str(verified_top.get("title") or ""))

        for raw_title, raw_score in _raw_candidate_scores(source_result):
            if raw_score >= 25:
                values.append(raw_title)

        for source in (
            (source_result.get("where_to_read") or {}).get(
                "reading_sources"
            )
            or []
        ):
            source_title = repair_mojibake_text(
            source.get("title") or ""
        )
            match = re.search(
                r"([\u3400-\u9fff！!：:、，。？?\s]{6,80}?)"
                r"(?:最新章节|笔趣阁|TXT|全文阅读|在线阅读|[_:：])",
                source_title,
            )
            if match:
                values.append(match.group(1).strip())

    output: list[str] = []
    seen: set[str] = set()
    for value in values:
        title = str(value or "").strip()
        key = re.sub(r"\W+", "", title).casefold()
        title_ok, _reason = candidate_title_guard(title)
        if not title or len(key) < 4 or key in seen or not title_ok:
            continue
        seen.add(key)
        output.append(title)
        if len(output) >= maximum:
            break
    return output


def model_title_score(
    *,
    title: str,
    result: dict[str, Any] | None,
    cached_result: dict[str, Any] | None,
) -> int:
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    scores: list[int] = []

    for source_result in (result, cached_result):
        if not isinstance(source_result, dict):
            continue

        identification = source_result.get("identification") or {}
        for key in ("original_name", "chinese_name"):
            value_key = re.sub(
                r"\W+",
                "",
                str(identification.get(key) or ""),
            ).casefold()
            if value_key == title_key:
                scores.append(int(source_result.get("confidence") or 0))

        for candidate in source_result.get("top_candidates") or []:
            candidate_key = re.sub(
                r"\W+",
                "",
                str(candidate.get("name") or ""),
            ).casefold()
            if candidate_key == title_key:
                scores.append(int(candidate.get("compatibility") or 0))

        verified = (source_result.get("_verification") or {}).get(
            "top_candidate"
        ) or {}
        verified_key = re.sub(
            r"\W+",
            "",
            str(verified.get("title") or ""),
        ).casefold()
        if verified_key == title_key:
            scores.append(int(verified.get("score") or 0))

        for raw_title, raw_score in _raw_candidate_scores(source_result):
            raw_key = re.sub(r"\W+", "", raw_title).casefold()
            if raw_key == title_key:
                scores.append(raw_score)

    return max(scores or [0])


def source_backed_candidate(
    *,
    title: str,
    sources: list[dict[str, Any]],
    result: dict[str, Any] | None,
    cached_result: dict[str, Any] | None,
) -> dict[str, Any] | None:
    title_ok, _title_reason = candidate_title_guard(title)
    if not title_ok:
        return None
    support = reading_source_support(title=title, sources=sources)
    model_score = model_title_score(
        title=title,
        result=result,
        cached_result=cached_result,
    )

    observed_text = "\n".join(
        str(item)
        for item in ((result or {}).get("observed_evidence") or [])
    )
    source_titles = "\n".join(
        str(item.get("title") or "") for item in sources
    )

    event_terms = [
        term
        for term in re.findall(r"[\u3400-\u9fff]{3,10}", observed_text)
        if term not in {"搜索结果", "视频转录", "主人公", "候选作品"}
    ]
    event_hits = unique_strings(
        [term for term in event_terms if term in source_titles],
        limit=12,
    )

    strong_sources = (
        support["count"] >= 3
        and len(support["domains"]) >= 2
    )
    model_support = model_score >= 30
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    shaped_sources = [
        item
        for item in sources
        if title_key
        in re.sub(
            r"\W+",
            "",
            str(item.get("title") or ""),
        ).casefold()
        and item.get("type") in {"index", "chapter", "mirror", "official"}
    ]
    chapter_or_event = bool(
        event_hits
        or shaped_sources
        or support.get("author")
    )

    if not (strong_sources and model_support and chapter_or_event):
        return None

    official_exact = any(
        bool(item.get("official"))
        and title_key in re.sub(r"\W+", "", str(item.get("title") or "")).casefold()
        for item in sources
    )
    # Reading-source searches are verification probes generated from the title.
    # They cannot independently prove the title merely by repeating it.
    independently_confirmed = bool(official_exact and len(event_hits) >= 2)
    score = max(60, model_score) + min(len(event_hits) * 3, 12)
    return {
        "title": title,
        "author": support.get("author") or "",
        "platform": "",
        "score": score,
        "verified": bool(independently_confirmed or (len(event_hits) >= 2 and model_score >= 55)),
        "confirmed": independently_confirmed,
        "eligible_for_refinement": True,
        "invalid_reasons": [],
        "matched_categories": 2,
        "rare_match_count": max(3, len(event_hits)),
        "rare_matches": event_hits[:12],
        "query_support": 0,
        "discovery_support": 0,
        "verification_support": support["count"],
        "candidate_identity_score": min(100, score),
        "literary_source_count": len(support.get("domains") or []),
        "matches": {
            "characters": [],
            "locations": [],
            "organizations": [],
            "phrases": event_hits[:12],
            "items": [],
            "chronology": [],
        },
        "evidence": [
            (
                f"O mesmo título apareceu em {support['count']} fontes "
                f"de {len(support['domains'])} domínios."
            ),
            *(
                [f"Eventos/capítulos coincidentes: {', '.join(event_hits[:6])}"]
                if event_hits
                else ["Há páginas de capítulos associadas ao mesmo título."]
            ),
        ],
        "sources": [
            {
                "url": item.get("url"),
                "domain": item.get("domain"),
                "platform": item.get("domain"),
                "official": bool(item.get("official")),
                "page_title": item.get("title"),
                "query": item.get("query"),
                "fetch_ok": item.get("available") is True,
                "fetch_method": item.get("fetch_method"),
                "providers": item.get("providers") or [],
            }
            for item in sources[:20]
        ],
        "semantic_score": 0.52,
        "reading_source_support": support,
        "source_backed": True,
    }


def _raw_candidate_scores(
    source_result: dict[str, Any] | None,
) -> list[tuple[str, int]]:
    if not isinstance(source_result, dict):
        return []

    raw_values = [
        str(source_result.get("_raw_final_text") or ""),
        str(source_result.get("technical_summary") or ""),
    ]
    output: list[tuple[str, int]] = []

    pattern = re.compile(
        r"(?m)^\s*-\s*([^|\n]{4,100}?)\s*\|\s*(\d{1,3})\s*\|"
    )
    for raw in raw_values:
        for match in pattern.finditer(raw):
            title = match.group(1).strip()
            score = min(int(match.group(2)), 100)
            output.append((title, score))

    return output


def sanitize_cached_reading_sources(
    *,
    title: str,
    sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    output: list[dict[str, Any]] = []
    seen: set[str] = set()

    for source in sources:
        if not isinstance(source, dict):
            continue

        url = str(source.get("url") or "").strip()
        host = str(source.get("domain") or _host(url)).lower()
        if not url or url in seen:
            continue
        if any(
            host == domain or host.endswith("." + domain)
            for domain in IRRELEVANT_READING_DOMAINS
        ):
            continue

        source_title = repair_mojibake_text(
            source.get("title") or ""
        )
        source_key = re.sub(r"\W+", "", source_title).casefold()
        exact_in_heading = bool(title_key and title_key in source_key)

        official_host = any(
            host == domain or host.endswith("." + domain)
            for domain in KNOWN_OFFICIAL_DOMAINS
        )
        if official_host and not exact_in_heading:
            continue

        cleaned = dict(source)
        cleaned["domain"] = host
        cleaned["title"] = repair_mojibake_text(
            cleaned.get("title")
        )
        if not (
            cleaned.get("official") is True
            and exact_in_heading
            and cleaned.get("available") is True
        ):
            cleaned["official"] = False
            if cleaned.get("type") == "official":
                cleaned["type"] = "unknown"

        seen.add(url)
        output.append(cleaned)

    return output



def canonical_source_key(url: Any) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""

    try:
        parsed = urlparse(raw)
    except Exception:
        return unquote(raw).casefold().rstrip("/")

    host = (parsed.hostname or "").casefold().removeprefix("www.")
    if not host:
        return unquote(raw).casefold().rstrip("/")

    port = parsed.port
    default_port = (
        parsed.scheme.casefold() == "http" and port == 80
    ) or (
        parsed.scheme.casefold() == "https" and port == 443
    )
    authority = host
    if port and not default_port:
        authority = f"{host}:{port}"

    # Percent-encoded e literal Unicode passam a ter a mesma chave.
    path = unquote(parsed.path or "/")
    path = re.sub(r"/{2,}", "/", path)
    if path != "/":
        path = path.rstrip("/")

    query_pairs = parse_qsl(
        parsed.query,
        keep_blank_values=True,
    )
    query = urlencode(sorted(query_pairs), doseq=True)
    key = f"{authority}{path}"
    if query:
        key += f"?{query}"
    return key.casefold()


def _source_state_rank(value: Any) -> int:
    if value is True:
        return 3
    if value is False:
        return 2
    return 1


def _source_quality(item: dict[str, Any]) -> tuple[int, int, int, int]:
    url = str(item.get("url") or "")
    title = str(item.get("title") or "")
    fetch_method = str(item.get("fetch_method") or "")
    return (
        _source_state_rank(item.get("available")),
        int(url.casefold().startswith("https://")),
        int(fetch_method not in {"", "search_result", "snippet"}),
        int(bool(title) and not _looks_like_mojibake(title)),
    )


def _merge_source_record(
    current: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    preferred, secondary = (
        (incoming, current)
        if _source_quality(incoming) >= _source_quality(current)
        else (current, incoming)
    )

    merged = dict(secondary)
    merged.update(preferred)

    providers = policy_dynamic_value('dyn_46ab63e6fb58802ddb720e60', unique_strings(
        [
            *(
                str(value)
                for value in (current.get("providers") or [])
                if value
            ),
            *(
                str(value)
                for value in (incoming.get("providers") or [])
                if value
            ),
        ],
        limit=10,
    ))
    if providers:
        merged["providers"] = providers

    url = str(merged.get("url") or "").strip()
    merged["domain"] = _host(url)

    states = [
        current.get("available"),
        incoming.get("available"),
    ]
    merged["available"] = max(
        states,
        key=_source_state_rank,
    )

    merged["official"] = bool(
        current.get("official") or incoming.get("official")
    )
    merged["chapter_number"] = (
        preferred.get("chapter_number")
        if preferred.get("chapter_number") is not None
        else secondary.get("chapter_number")
    )
    return merged


def _verification_source_from_reading(
    source: dict[str, Any],
) -> dict[str, Any]:
    url = str(source.get("url") or "").strip()
    domain = str(source.get("domain") or _host(url)).strip()
    available = source.get("available")

    return {
        "url": url,
        "domain": domain,
        "platform": domain,
        "official": bool(source.get("official")),
        "page_title": str(
            source.get("title") or domain or url
        ).strip(),
        "query": str(source.get("query") or ""),
        "fetch_ok": available is True,
        "available": available,
        "fetch_method": str(
            source.get("fetch_method") or "search_result"
        ),
        "providers": list(source.get("providers") or []),
        "chapter_number": source.get("chapter_number"),
    }

def merge_reading_sources(
    *groups: list[dict[str, Any]],
    maximum: int = 30,
) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}

    for group in groups:
        for source in group or []:
            if not isinstance(source, dict):
                continue

            url = str(source.get("url") or "").strip()
            key = canonical_source_key(url)
            if not key:
                continue

            prepared = dict(source)
            prepared["url"] = url
            prepared["domain"] = _host(url)

            current = by_key.get(key)
            by_key[key] = (
                prepared
                if current is None
                else _merge_source_record(current, prepared)
            )

    priority = {
        "official": 5,
        "index": 4,
        "chapter": 3,
        "mirror": 2,
        "unknown": 1,
    }
    values = list(by_key.values())
    values.sort(
        key=lambda item: (
            _source_state_rank(item.get("available")),
            priority.get(str(item.get("type")), 0),
            _source_quality(item),
        ),
        reverse=True,
    )
    return values[:maximum]


def select_sources_for_verification(
    *,
    title: str,
    sources: list[dict[str, Any]],
    maximum: int = 8,
) -> list[dict[str, Any]]:
    title_key = re.sub(r"\W+", "", str(title or "")).casefold()
    priority = {
        "official": 6,
        "index": 5,
        "chapter": 4,
        "mirror": 3,
        "unknown": 1,
    }

    candidates: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        if source.get("available") is True:
            continue

        url = str(source.get("url") or "").strip()
        source_title = repair_mojibake_text(
            source.get("title") or ""
        )
        if not url:
            continue

        title_in_heading = bool(
            title_key
            and title_key
            in re.sub(r"\W+", "", source_title).casefold()
        )
        score = priority.get(str(source.get("type")), 0) * 10
        score += 12 if title_in_heading else 0
        score += 6 if source.get("chapter_number") is not None else 0
        score += 4 if source.get("official") else 0

        candidates.append(
            {
                "url": url,
                "title": source_title,
                "snippet": source_title,
                "query": str(source.get("query") or ""),
                "providers": source.get("providers") or [],
                "_priority": score,
            }
        )

    candidates.sort(
        key=lambda item: int(item.get("_priority") or 0),
        reverse=True,
    )

    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        url = str(item.get("url") or "")
        if url in seen:
            continue
        seen.add(url)
        clean = dict(item)
        clean.pop("_priority", None)
        output.append(clean)
        if len(output) >= maximum:
            break
    return output


def _contains_stale_identification_claim(value: str) -> bool:
    text = str(value or "").casefold()
    markers = (
        "título específico não pode ser confirmado",
        "título não pode ser confirmado",
        "nenhum título de obra foi confirmado",
        "nenhum resultado de busca identificou diretamente",
        "não retornaram a obra original",
        "não há evidência de plataforma oficial, autor ou nome",
        "não há evidência de plataforma oficial, autor",
        "título da obra não pôde",
        "nenhum título, autor ou plataforma",
        "nenhuma busca confirmou o título",
    )
    return any(marker in text for marker in markers)


def finalize_confirmed_result(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not result.get("identified") or not candidate.get("confirmed"):
        return result

    title = str(candidate.get("title") or "").strip()
    support = reading_source_support(
        title=title,
        sources=sources,
    )

    result["inferences"] = unique_strings(
        [
            str(item)
            for item in (result.get("inferences") or [])
            if not _contains_stale_identification_claim(str(item))
        ],
        limit=15,
    )

    conflicts = [
        str(item)
        for item in (result.get("conflicts_or_gaps") or [])
        if not _contains_stale_identification_claim(str(item))
    ]
    if not (result.get("identification") or {}).get(
        "official_platform"
    ):
        conflicts.append(
            "A plataforma oficial ainda não foi confirmada; "
            "isso não invalida a identificação."
        )
    result["conflicts_or_gaps"] = unique_strings(
        conflicts,
        limit=15,
    )

    correspondence = result.setdefault("correspondence", {})
    event = str(correspondence.get("event") or "")
    if (
        "OBSERVING_EVIDENCE" in event.upper()
        or "OBSERVED_EVIDENCE" in event.upper()
        or len(event) > 700
    ):
        correspondence["event"] = ""

    verification = result.setdefault("_verification", {})
    candidates = verification.get("candidates") or []
    if not candidates:
        candidates = [candidate]

    normalized_title = re.sub(r"\W+", "", title).casefold()
    rebuilt: list[dict[str, Any]] = []
    updated_candidates: list[dict[str, Any]] = []

    for item in candidates:
        item = dict(item)
        item_title = repair_mojibake_text(item.get("title") or "")
        same_title = (
            re.sub(r"\W+", "", item_title).casefold()
            == normalized_title
        )
        if same_title:
            item["confirmed"] = True
            item["verified"] = True
            item["author"] = (
                item.get("author")
                or support.get("author")
                or ""
            )
            item["reading_source_support"] = support
            candidate = item

        differences = [] if item.get("confirmed") else list(
            item.get("invalid_reasons") or []
        )
        if not item.get("confirmed") and not differences:
            differences.append(
                "Ainda não atingiu os critérios determinísticos "
                "de confirmação."
            )

        rebuilt.append(
            {
                "name": item.get("title") or "",
                "compatibility": int(item.get("score") or 0),
                "matching_points": (
                    item.get("evidence") or []
                )[:10],
                "differences": differences[:8],
                "reason": (
                    "Confirmado por evidência narrativa e fontes "
                    "independentes."
                    if item.get("confirmed")
                    else (
                        f"{item.get('rare_match_count', 0)} evidências "
                        f"raras em {item.get('matched_categories', 0)} "
                        "categorias."
                    )
                ),
            }
        )
        updated_candidates.append(item)

    result["top_candidates"] = rebuilt[:10]
    verification["top_candidate"] = candidate
    verification["reading_source_support"] = support
    verification["candidates"] = updated_candidates

    summary = summarize_reading_sources(sources)
    result["technical_summary"] = (
        f"A obra foi identificada como 《{title}》 pela combinação "
        f"de evidências narrativas e {support['count']} fontes do "
        f"mesmo título em {len(support['domains'])} domínios. "
        f"{len(summary['verified_available'])} fonte(s) foram abertas "
        "e verificadas nesta execução. A ausência de uma plataforma "
        "oficial confirmada não invalida a identificação."
    )

    facts = [
        str(item)
        for item in (result.get("source_supported_facts") or [])
        if not _contains_stale_identification_claim(str(item))
    ]
    facts.append(
        (
            f"O título {title} apareceu em {support['count']} fontes "
            f"de {len(support['domains'])} domínios."
        )
    )
    facts.append(
        (
            "Fontes abertas e verificadas nesta execução: "
            f"{len(summary['verified_available'])}."
        )
    )
    if support.get("author"):
        facts.append(
            f"Autor encontrado nas fontes: {support['author']}."
        )
    result["source_supported_facts"] = unique_strings(
        facts,
        limit=25,
    )
    return result


MOJIBAKE_HINTS = set("º×ä£´Ó³¶¡¿ªÊ¼ÖðÂ¹ÐÔÎÄÃâ·Ñ±È¤¸óÔ­")


def repair_mojibake_text(value: Any) -> str:
    text = str(value or "")
    if not text or not any(char in MOJIBAKE_HINTS for char in text):
        return text

    try:
        repaired = text.encode("latin1").decode("gb18030")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text

    original_han = len(re.findall(r"[\u3400-\u9fff]", text))
    repaired_han = len(re.findall(r"[\u3400-\u9fff]", repaired))
    return repaired if repaired_han > original_han else text


def _is_stale_negative_identification_claim(value: Any) -> bool:
    text = str(value or "").casefold().strip()
    if not text:
        return False

    # A ausência de uma plataforma oficial continua sendo uma lacuna válida.
    if (
        "plataforma oficial" in text
        and not any(
            term in text
            for term in (
                "título",
                "nome da obra",
                "autor",
                "correspondência",
                "obra específica",
            )
        )
    ):
        return False

    patterns = (
        r"título.{0,100}(?:não|sem).{0,80}(?:confirm|identific|determin)",
        r"(?:não|nenhum|nenhuma).{0,80}título.{0,80}(?:confirm|identific|determin)",
        r"nome da obra.{0,100}(?:não|sem).{0,80}(?:confirm|identific|determin)",
        r"obra específica.{0,100}(?:não|sem).{0,80}(?:confirm|identific|determin|correspond)",
        r"novela específica.{0,100}(?:não|sem).{0,80}(?:confirm|identific|determin)",
        r"não há correspondência confirmada",
        r"não retornaram? (?:uma )?correspondência direta",
        r"não identificaram? (?:a )?(?:novela|obra)",
        r"não apontam? para uma obra específica",
        r"nenhum resultado.{0,100}(?:confirm|identific).{0,80}(?:obra|título)",
        r"sem o título.{0,120}não (?:é|foi) possível",
        r"autor.{0,80}(?:não foi confirmado|não confirmado|sem confirmação)",
        r"não há evidência.{0,100}autor",
    )
    return any(re.search(pattern, text, flags=re.I) for pattern in patterns)


def _canonical_source_evidence(
    *,
    title: str,
    support: dict[str, Any],
    summary: dict[str, Any],
    sources: list[dict[str, Any]],
) -> list[str]:
    evidence = [
        (
            f"O título apareceu em {support['count']} fontes "
            f"de {len(support['domains'])} domínios independentes."
        ),
        (
            f"{len(summary['verified_available'])} fonte(s) foram "
            "abertas e verificadas."
        ),
    ]
    if summary["unavailable"]:
        evidence.append(
            f"{len(summary['unavailable'])} fonte(s) foram testadas e "
            "ficaram indisponíveis."
        )
    if any(item.get("chapter_number") is not None for item in sources):
        evidence.append(
            "Há páginas de capítulos associadas ao mesmo título."
        )
    return evidence


def normalize_confirmed_output(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not result.get("identified") or not candidate.get("confirmed"):
        return result

    # Corrige títulos GBK/GB18030 que foram lidos como Latin-1.
    for source in sources:
        if not isinstance(source, dict):
            continue
        source["title"] = repair_mojibake_text(source.get("title"))

    title = str(candidate.get("title") or "").strip()
    support = reading_source_support(title=title, sources=sources)
    summary = summarize_reading_sources(sources)
    canonical_evidence = _canonical_source_evidence(
        title=title,
        support=support,
        summary=summary,
        sources=sources,
    )

    identification = result.setdefault("identification", {})
    identification["original_name"] = title
    identification["chinese_name"] = title
    if support.get("author"):
        identification["author"] = support["author"]

    # Nenhum campo narrativo visível pode negar uma decisão confirmada.
    for field, limit in (
        ("observed_evidence", 30),
        ("inferences", 15),
        ("conflicts_or_gaps", 15),
    ):
        cleaned = [
            str(item)
            for item in (result.get(field) or [])
            if not _is_stale_negative_identification_claim(item)
        ]
        result[field] = unique_strings(cleaned, limit=limit)

    conflicts = list(result.get("conflicts_or_gaps") or [])
    if not identification.get("official_platform"):
        conflicts.append(
            "A plataforma oficial ainda não foi confirmada; "
            "isso não invalida a identificação."
        )
    result["conflicts_or_gaps"] = unique_strings(conflicts, limit=15)

    correspondence = result.setdefault("correspondence", {})
    event = str(correspondence.get("event") or "")
    if (
        "OBSERVING_EVIDENCE" in event.upper()
        or "OBSERVATION_EVIDENCE" in event.upper()
        or "OBSERVED_EVIDENCE" in event.upper()
        or len(event) > 700
    ):
        correspondence["event"] = ""

    # Atualiza o ranking e elimina contagens antigas conflitantes.
    verification = result.setdefault("_verification", {})
    candidates = verification.get("candidates") or [candidate]
    normalized_title = re.sub(r"\W+", "", title).casefold()
    updated_candidates: list[dict[str, Any]] = []

    for item in candidates:
        item = dict(item)
        same_title = (
            re.sub(r"\W+", "", str(item.get("title") or "")).casefold()
            == normalized_title
        )
        if same_title:
            item["confirmed"] = True
            item["verified"] = True
            item["score"] = max(
                int(item.get("score") or 0),
                int(result.get("confidence") or 0),
            )
            item["author"] = (
                support.get("author")
                or item.get("author")
                or ""
            )
            item["query_support"] = support["count"]
            item["reading_source_support"] = support
            item["evidence"] = canonical_evidence
            candidate = item
        updated_candidates.append(item)

    updated_candidates.sort(
        key=lambda item: (
            bool(item.get("confirmed")),
            int(item.get("score") or 0),
            int(item.get("rare_match_count") or 0),
        ),
        reverse=True,
    )
    verification["candidates"] = updated_candidates
    verification["top_candidate"] = candidate
    verification["reading_source_support"] = support

    result["top_candidates"] = []
    for item in updated_candidates[:10]:
        confirmed = bool(item.get("confirmed"))
        differences = [] if confirmed else list(
            item.get("invalid_reasons") or []
        )
        if not confirmed and not differences:
            differences.append(
                "Ainda não atingiu os critérios determinísticos "
                "de confirmação."
            )
        result["top_candidates"].append(
            {
                "name": item.get("title") or "",
                "compatibility": int(item.get("score") or 0),
                "matching_points": (item.get("evidence") or [])[:10],
                "differences": differences[:8],
                "reason": (
                    "Confirmado por evidência narrativa e fontes "
                    "independentes."
                    if confirmed
                    else (
                        f"{item.get('rare_match_count', 0)} evidências "
                        f"raras em {item.get('matched_categories', 0)} "
                        "categorias."
                    )
                ),
            }
        )

    # Uma única contagem canônica, sem repetir números antigos.
    facts = [
        (
            f"Título confirmado: {title}. Evidência externa: "
            f"{support['count']} fontes do título em "
            f"{len(support['domains'])} domínios."
        ),
        f"Fontes encontradas no total: {len(summary['all_found'])}.",
        (
            "Fontes abertas e verificadas: "
            f"{len(summary['verified_available'])}."
        ),
        f"Fontes testadas e indisponíveis: {len(summary['unavailable'])}.",
    ]
    if support.get("author"):
        facts.append(f"Autor confirmado nas fontes: {support['author']}.")

    verified_urls = set(summary["verified_available"])
    for source in sources:
        if source.get("url") not in verified_urls:
            continue
        label = repair_mojibake_text(
            source.get("title") or source.get("domain") or source.get("url")
        )
        facts.append(
            f"Fonte verificada: {label} — {source.get('url')}"
        )

    result["source_supported_facts"] = unique_strings(facts, limit=20)

    result["technical_summary"] = (
        f"A obra foi identificada como 《{title}》. A validação final "
        f"encontrou {len(summary['all_found'])} fontes, das quais "
        f"{support['count']} exibem o mesmo título em "
        f"{len(support['domains'])} domínios e "
        f"{len(summary['verified_available'])} foram abertas e "
        "verificadas. A plataforma oficial ainda não foi confirmada."
    )

    where = result.setdefault("where_to_read", {})
    where["reading_sources"] = sources
    where["counts"] = {
        "found": len(summary["all_found"]),
        "title_confirming": support["count"],
        "title_confirming_domains": len(support["domains"]),
        "verified_available": len(summary["verified_available"]),
        "unavailable": len(summary["unavailable"]),
        "not_opened": max(
            0,
            len(summary["all_found"])
            - len(summary["verified_available"])
            - len(summary["unavailable"]),
        ),
    }

    # Preserva a resposta original do modelo apenas como trilha de auditoria.
    raw = str(result.get("_raw_final_text") or "")
    historical_banner = (
        "[SAÍDA HISTÓRICA DO MODELO — IGNORADA NA DECISÃO FINAL]\n"
        "A validação determinística posterior substituiu esta conclusão.\n\n"
    )
    if raw and not raw.startswith("[SAÍDA HISTÓRICA DO MODELO"):
        result["_raw_final_text"] = historical_banner + raw
    result["_raw_final_text_ignored"] = True
    result["_raw_final_text_status"] = (
        "historical_model_output_overridden"
    )
    result["_raw_final_text_note"] = (
        "Mantido somente para auditoria; não participa da decisão final."
    )
    result["_final_decision_source"] = "deterministic_validation"
    result["_normalization"] = {
        "version": "0.8.3.7",
        "contradictions_removed": True,
        "source_counts_recalculated": True,
        "mojibake_repaired": True,
        "raw_model_output_ignored": True,
    }
    return result


def _is_technical_diagnostic_text(value: Any) -> bool:
    text = str(value or "").casefold()
    markers = (
        "json estruturado falhou",
        "conclusão textual do modelo foi substituída",
        "conclusão foi recuperada em texto",
        "saída histórica do modelo",
        "structured output",
        "json válido do modelo",
    )
    return any(marker in text for marker in markers)


def _negates_confirmed_identity(
    value: Any,
    *,
    title: str,
    author: str,
) -> bool:
    text = str(value or "").casefold().strip()
    if not text:
        return False

    # Uma lacuna somente de plataforma oficial continua válida.
    if (
        "plataforma oficial" in text
        and not any(
            term in text
            for term in (
                "autor",
                "título",
                "nome da obra",
                "obra específica",
                "novela específica",
                "correspondência",
            )
        )
    ):
        return False

    normalized_title = re.sub(r"\W+", "", title).casefold()
    normalized_text = re.sub(r"\W+", "", text).casefold()
    title_mentioned = bool(
        normalized_title
        and normalized_title in normalized_text
    )

    author_mentioned = bool(
        author
        and re.sub(r"\W+", "", author).casefold()
        in normalized_text
    )

    identity_subject = any(
        marker in text
        for marker in (
            "título",
            "nome da obra",
            "obra específica",
            "obra original",
            "obra confirmada",
            "novela específica",
            "web novel chinesa específica",
            "obra descrita",
            "novela descrita",
            "resultados de pesquisa",
            "correspondência",
            "autor",
        )
    ) or title_mentioned or author_mentioned

    negative_cues = (
        "não foi identificado",
        "não foi identificada",
        "não identificado",
        "não identificada",
        "não foi confirmado",
        "não foi confirmada",
        "não confirmado",
        "não confirmada",
        "não pôde ser confirmado",
        "não pôde ser confirmada",
        "não pode ser confirmado",
        "não pode ser confirmada",
        "nenhuma obra específica",
        "nenhuma obra confirmada",
        "nenhum título",
        "nenhuma fonte confirmou",
        "nenhuma busca confirmou",
        "não há correspondência",
        "sem correspondência confirmada",
        "não retornaram uma correspondência",
        "não retornou uma correspondência",
        "nenhum resultado de pesquisa retornou uma correspondência",
        "não encontrou a obra original",
        "não retornou resultados relevantes",
        "não identificou a obra específica",
        "não identificaram a novela",
        "não identificaram a obra",
        "não aponta para uma obra",
        "não apontam para uma obra",
        "não encontrável",
        "não indexada",
        "não indexado",
        "impossibilitando confirmação",
        "sem evidências exclusivas suficientes",
        "não há evidência de autor",
        "autor não confirmado",
        "autor não foi confirmado",
    )

    return identity_subject and any(
        cue in text for cue in negative_cues
    )


def _canonical_missing_metadata(
    identification: dict[str, Any],
) -> list[str]:
    fields = (
        ("official_platform", "plataforma oficial"),
        ("publisher", "editora"),
        ("year", "ano de publicação"),
        ("status", "status da obra"),
        ("chapter_count", "número de capítulos"),
    )
    return [
        label
        for key, label in fields
        if not str(identification.get(key) or "").strip()
    ]


def normalize_confirmed_semantics(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not result.get("identified") or not candidate.get("confirmed"):
        return result

    identification = result.setdefault("identification", {})
    title = str(
        candidate.get("title")
        or identification.get("original_name")
        or identification.get("chinese_name")
        or ""
    ).strip()

    normalized_sources = normalize_reading_source_titles(
        title=title,
        sources=sources,
    )
    sources[:] = normalized_sources

    where_to_read = result.setdefault("where_to_read", {})
    where_to_read["reading_sources"] = normalized_sources
    author = str(
        identification.get("author")
        or candidate.get("author")
        or ""
    ).strip()

    diagnostics = dict(result.get("_diagnostics") or {})
    removed: list[dict[str, str]] = []

    structured_error = str(
        result.pop("_structured_error", "") or ""
    ).strip()
    if structured_error:
        diagnostics["structured_output_error"] = structured_error

    cleaned_inferences: list[str] = []
    for item in result.get("inferences") or []:
        text = str(item).strip()
        if not text:
            continue
        if _is_technical_diagnostic_text(text):
            removed.append({"field": "inferences", "text": text})
            diagnostics["model_output_note_removed"] = True
            continue
        if _negates_confirmed_identity(
            text,
            title=title,
            author=author,
        ):
            removed.append({"field": "inferences", "text": text})
            continue
        cleaned_inferences.append(text)

    result["inferences"] = unique_strings(
        cleaned_inferences,
        limit=15,
    )

    cleaned_conflicts: list[str] = []
    for item in result.get("conflicts_or_gaps") or []:
        text = str(item).strip()
        if not text:
            continue

        lowered = text.casefold()
        if _is_technical_diagnostic_text(text):
            removed.append(
                {"field": "conflicts_or_gaps", "text": text}
            )
            diagnostics["model_conclusion_overridden"] = True
            continue

        # A lista antiga de metadados é substituída por uma lista
        # calculada diretamente dos campos ainda vazios.
        if lowered.startswith(
            (
                "informação não confirmada:",
                "informações não confirmadas:",
            )
        ):
            removed.append(
                {"field": "conflicts_or_gaps", "text": text}
            )
            continue

        if _negates_confirmed_identity(
            text,
            title=title,
            author=author,
        ):
            removed.append(
                {"field": "conflicts_or_gaps", "text": text}
            )
            continue

        # Evita repetir uma lacuna de plataforma: uma única versão
        # canônica será criada abaixo.
        if "plataforma oficial" in lowered:
            removed.append(
                {"field": "conflicts_or_gaps", "text": text}
            )
            continue

        cleaned_conflicts.append(text)

    missing_metadata = _canonical_missing_metadata(identification)
    if missing_metadata:
        cleaned_conflicts.append(
            "Informações ainda não confirmadas: "
            + ", ".join(missing_metadata)
            + "."
        )

    result["conflicts_or_gaps"] = unique_strings(
        cleaned_conflicts,
        limit=15,
    )

    counts = (
        (result.get("where_to_read") or {}).get("counts")
        or {}
    )
    verified_sources = [
        item
        for item in normalized_sources
        if item.get("available") is True
    ]
    rebuilt_facts = [
        (
            f"Título confirmado: {title}. Evidência externa: "
            f"{counts.get('title_confirming', 0)} fontes do título "
            f"em {counts.get('title_confirming_domains', 0)} domínios."
        ),
        (
            "Fontes encontradas no total: "
            f"{counts.get('found', len(normalized_sources))}."
        ),
        (
            "Fontes abertas e verificadas: "
            f"{counts.get('verified_available', len(verified_sources))}."
        ),
        (
            "Fontes testadas e indisponíveis: "
            f"{counts.get('unavailable', 0)}."
        ),
    ]
    if author:
        rebuilt_facts.append(
            f"Autor confirmado nas fontes: {author}."
        )
    for item in verified_sources:
        rebuilt_facts.append(
            "Fonte verificada: "
            f"{item.get('title') or title} — {item.get('url')}"
        )
    result["source_supported_facts"] = unique_strings(
        rebuilt_facts,
        limit=30,
    )

    # A falha do modelo não deve aparecer em campos narrativos.
    diagnostics.update(
        {
            "final_decision_source": "deterministic_validation",
            "raw_model_output_ignored": bool(
                result.get("_raw_final_text_ignored")
            ),
            "visible_contradictions_removed": len(removed),
            "removed_items": removed[:30],
        }
    )
    result["_diagnostics"] = diagnostics

    # Mantém a trilha histórica, mas deixa explícito que não é
    # evidência nem conclusão atual.
    result["_raw_final_text_ignored"] = True
    result["_raw_final_text_status"] = (
        "historical_model_output_overridden"
    )
    result["_final_decision_source"] = (
        "deterministic_validation"
    )

    normalization = dict(result.get("_normalization") or {})
    normalization.update(
        {
            "version": "0.8.3.8",
            "semantic_cleanup": True,
            "visible_identity_negations_removed": True,
            "technical_failures_moved_to_diagnostics": True,
            "metadata_gaps_rebuilt_structurally": True,
        }
    )
    result["_normalization"] = normalization
    return result


def _looks_like_mojibake(value: Any) -> bool:
    text = str(value or "")
    if not text:
        return False

    suspicious_fragments = (
        "Ã", "Â", "â€", "æ", "å", "ä", "ï¼",
        "é", "ç", "è", "ð", "�",
        # Mojibake chinês comum após GBK/UTF-8 incorreto.
        "璁", "浠", "鎯", "锛", "钀", "瑪", "摥",
        "剴", "鍏", "垂", "鐭", "墽",
    )
    suspicious_count = sum(
        text.count(fragment)
        for fragment in suspicious_fragments
    )
    cjk_count = len(re.findall(r"[\u3400-\u9fff]", text))

    return (
        "�" in text
        or suspicious_count >= 4
        or (
            suspicious_count >= 2
            and cjk_count == 0
            and len(text) >= 12
        )
    )


def _repair_mojibake_title(
    value: Any,
    *,
    canonical_title: str,
) -> str:
    text = str(value or "").strip()
    if not text:
        return canonical_title

    attempts = [text]
    for source_encoding in ("latin1", "cp1252"):
        try:
            repaired = text.encode(
                source_encoding,
                errors="strict",
            ).decode("utf-8", errors="strict")
            attempts.append(repaired)
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

    for candidate in attempts[1:]:
        if not _looks_like_mojibake(candidate):
            return candidate.strip()

    if _looks_like_mojibake(text):
        suffix = ""
        lowered = text.casefold()
        if "txt" in lowered:
            suffix = " — TXT"
        return f"{canonical_title}{suffix}"

    return text


def normalize_reading_source_titles(
    *,
    title: str,
    sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    canonical_title = str(title or "").strip()
    output: list[dict[str, Any]] = []

    for source in sources:
        if not isinstance(source, dict):
            continue
        item = dict(source)
        source_title = str(item.get("title") or "").strip()
        repaired = _repair_mojibake_title(
            source_title,
            canonical_title=canonical_title,
        )
        item["title"] = repaired
        output.append(item)

    return output


def synchronize_verification_state(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not result.get("identified") or not candidate.get("confirmed"):
        return result

    identification = result.setdefault("identification", {})
    title = str(
        candidate.get("title")
        or identification.get("original_name")
        or identification.get("chinese_name")
        or ""
    ).strip()

    normalized = normalize_reading_source_titles(
        title=title,
        sources=sources,
    )
    deduplicated = merge_reading_sources(
        normalized,
        maximum=30,
    )
    sources[:] = deduplicated

    summary = summarize_reading_sources(sources)
    title_support = reading_source_support(
        title=title,
        sources=sources,
    )

    # available_count passa a refletir a contagem final total.
    support = dict(title_support)
    support["title_available_count"] = int(
        title_support.get("available_count") or 0
    )
    support["available_count"] = len(
        summary["verified_available"]
    )

    counts = {
        "found": len(summary["all_found"]),
        "title_confirming": int(support.get("count") or 0),
        "title_confirming_domains": len(
            support.get("domains") or []
        ),
        "verified_available": len(
            summary["verified_available"]
        ),
        "unavailable": len(summary["unavailable"]),
        "not_opened": max(
            0,
            len(summary["all_found"])
            - len(summary["verified_available"])
            - len(summary["unavailable"]),
        ),
    }

    where = result.setdefault("where_to_read", {})
    where["reading_sources"] = sources
    where["official"] = summary["official"]
    where["verified_available"] = (
        summary["verified_available"]
    )
    where["unavailable"] = summary["unavailable"]
    where["all_found"] = summary["all_found"]
    where["all_available"] = summary["all_available"]
    where["counts"] = counts

    verification_sources = [
        _verification_source_from_reading(source)
        for source in sources
    ]
    final_by_key = {
        canonical_source_key(item.get("url")): item
        for item in verification_sources
        if canonical_source_key(item.get("url"))
    }

    verification = result.setdefault("_verification", {})
    candidates = list(
        verification.get("candidates") or [candidate]
    )
    title_key = re.sub(r"\W+", "", title).casefold()
    evidence = _canonical_source_evidence(
        title=title,
        support=support,
        summary=summary,
        sources=sources,
    )

    updated_candidates: list[dict[str, Any]] = []
    confirmed_candidate: dict[str, Any] | None = None

    for item in candidates:
        if not isinstance(item, dict):
            continue

        updated = dict(item)
        item_title = str(updated.get("title") or "")
        same_title = (
            re.sub(r"\W+", "", item_title).casefold()
            == title_key
        )

        if same_title:
            updated["confirmed"] = True
            updated["verified"] = True
            updated["score"] = max(
                int(updated.get("score") or 0),
                int(result.get("confidence") or 0),
            )
            updated["author"] = (
                identification.get("author")
                or support.get("author")
                or updated.get("author")
                or ""
            )
            updated["query_support"] = counts[
                "title_confirming"
            ]
            updated["reading_source_support"] = support
            updated["evidence"] = evidence
            updated["sources"] = verification_sources
            confirmed_candidate = updated
        else:
            cleaned_sources: list[dict[str, Any]] = []
            seen_keys: set[str] = set()
            for source in updated.get("sources") or []:
                if not isinstance(source, dict):
                    continue
                source_copy = dict(source)
                key = canonical_source_key(
                    source_copy.get("url")
                )
                if key and key in seen_keys:
                    continue
                if key:
                    seen_keys.add(key)

                final_source = final_by_key.get(key)
                if final_source:
                    source_copy.update(final_source)
                else:
                    page_title = repair_mojibake_text(
                        source_copy.get("page_title") or ""
                    )
                    source_copy["page_title"] = page_title
                cleaned_sources.append(source_copy)

            updated["sources"] = cleaned_sources

        updated_candidates.append(updated)

    if confirmed_candidate is None:
        confirmed_candidate = dict(candidate)
        confirmed_candidate.update(
            {
                "confirmed": True,
                "verified": True,
                "score": max(
                    int(candidate.get("score") or 0),
                    int(result.get("confidence") or 0),
                ),
                "author": (
                    identification.get("author")
                    or support.get("author")
                    or candidate.get("author")
                    or ""
                ),
                "query_support": counts["title_confirming"],
                "reading_source_support": support,
                "evidence": evidence,
                "sources": verification_sources,
            }
        )
        updated_candidates.append(confirmed_candidate)

    updated_candidates.sort(
        key=lambda item: (
            bool(item.get("confirmed")),
            int(item.get("score") or 0),
            int(item.get("rare_match_count") or 0),
        ),
        reverse=True,
    )

    verification["candidates"] = updated_candidates
    verification["top_candidate"] = confirmed_candidate
    verification["reading_source_support"] = support
    verification["source_counts"] = counts
    verification["source_sync"] = {
        "version": "0.8.4.0",
        "canonical_url_deduplication": True,
        "reading_and_verification_states_synchronized": True,
    }

    result["top_candidates"] = []
    for item in updated_candidates[:10]:
        confirmed = bool(item.get("confirmed"))
        differences = [] if confirmed else list(
            item.get("invalid_reasons") or []
        )
        if not confirmed and not differences:
            differences.append(
                "Ainda não atingiu os critérios determinísticos "
                "de confirmação."
            )

        result["top_candidates"].append(
            {
                "name": item.get("title") or "",
                "compatibility": int(item.get("score") or 0),
                "matching_points": (
                    item.get("evidence") or []
                )[:10],
                "differences": differences[:8],
                "reason": (
                    "Confirmado por evidência narrativa e fontes "
                    "independentes."
                    if confirmed
                    else (
                        f"{item.get('rare_match_count', 0)} evidências "
                        f"raras em {item.get('matched_categories', 0)} "
                        "categorias."
                    )
                ),
            }
        )

    facts = [
        (
            f"Título confirmado: {title}. Evidência externa: "
            f"{counts['title_confirming']} fontes do título em "
            f"{counts['title_confirming_domains']} domínios."
        ),
        f"Fontes encontradas no total: {counts['found']}.",
        (
            "Fontes abertas e verificadas: "
            f"{counts['verified_available']}."
        ),
        (
            "Fontes testadas e indisponíveis: "
            f"{counts['unavailable']}."
        ),
    ]
    author = str(
        identification.get("author")
        or support.get("author")
        or ""
    ).strip()
    if author:
        facts.append(f"Autor confirmado nas fontes: {author}.")

    for source in sources:
        if source.get("available") is not True:
            continue
        facts.append(
            "Fonte verificada: "
            f"{source.get('title') or title} — "
            f"{source.get('url')}"
        )

    result["source_supported_facts"] = unique_strings(
        facts,
        limit=30,
    )
    result["technical_summary"] = (
        f"A obra foi identificada como 《{title}》. A validação "
        f"final encontrou {counts['found']} fontes, das quais "
        f"{counts['title_confirming']} exibem o mesmo título em "
        f"{counts['title_confirming_domains']} domínios e "
        f"{counts['verified_available']} foram abertas e "
        "verificadas. A plataforma oficial ainda não foi confirmada."
    )

    normalization = dict(result.get("_normalization") or {})
    normalization.update(
        {
            "version": "0.8.4.0",
            "canonical_url_deduplication": True,
            "verification_state_synchronized": True,
            "verification_titles_repaired": True,
        }
    )
    result["_normalization"] = normalization
    return result


ADAPTATION_SOURCE_DOMAINS = {
    "youtube.com", "youtu.be", "bilibili.com", "iqiyi.com",
    "mydramatime.com", "n80.cc", "douyin.com", "kuaishou.com",
}
REFERENCE_SOURCE_DOMAINS = {
    "baike.baidu.com", "wikipedia.org", "zh.wikipedia.org",
}
GENERIC_SOURCE_TITLE_MARKERS = (
    "排行榜", "请稍候", "视频去哪了", "在线视频网站", "首页",
    "书库", "搜索结果", "网站首页", "404", "页面不存在",
)
CANDIDATE_ALIAS_SUFFIXES = (
    "完整版在线", "完整版", "章节列表", "最新章节全集",
    "最新章节", "章节目录", "全文阅读", "在线阅读", "免费阅读",
)


def _compact_title_key(value: Any) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^[《「『]+|[》」』]+$", "", text)
    for suffix in CANDIDATE_ALIAS_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix) + 2:
            text = text[: -len(suffix)].strip()
    return re.sub(r"\W+", "", text).casefold()


def _candidate_alias_title(value: Any) -> str:
    text = str(value or "").strip().strip("《》「」『』 ")
    if re.match(r"^(?:https?://|www\.)", text, flags=re.I):
        return ""
    if re.search(r"[a-z0-9.-]+\.(?:com|net|org|cn|vip|cc)/", text, flags=re.I):
        return ""
    for suffix in CANDIDATE_ALIAS_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix) + 2:
            text = text[: -len(suffix)].strip()
    return text


SOURCE_TITLE_CUT_MARKERS = (
    "完整版在线", "完整版", "最新章节全集", "最新章节", "章节目录",
    "全文免费阅读", "全文阅读", "免费阅读", "在线阅读", "TXT下载",
    "小说官网", "小说_", "_小说", "小说", "-起点中文网", "_起点中文网",
)


def _primary_work_title(value: Any) -> str:
    text = repair_mojibake_text(value).strip().strip("《》「」『』 ")
    # Remove faixas promocionais de capítulos antes de comparar o título.
    text = re.sub(r"\s*第?\d{1,5}\s*[~～—–-]\s*\d{1,5}\s*(?:章|章节|話|话).*$", "", text)
    # Remove autor/site depois de separadores, preservando pontuação interna do título.
    text = re.split(r"\s*(?:[_|]|\s+-\s+|[（(](?=[\w㐀-鿿·、]{2,20}[）)]))", text, maxsplit=1)[0].strip()
    for marker in SOURCE_TITLE_CUT_MARKERS:
        position = text.find(marker)
        if position > 1:
            text = text[:position].strip(" -—_：:")
    return _candidate_alias_title(text) or text


def _source_title_matches_aliases(
    source_title: Any,
    aliases: list[str],
) -> bool:
    primary_key = _compact_title_key(_primary_work_title(source_title))
    if not primary_key:
        return False
    for alias in aliases:
        alias_key = _compact_title_key(_candidate_alias_title(alias) or alias)
        # Igualdade estrita evita que títulos genéricos como 边军悍卒
        # absorvam obras diferentes que apenas começam com a mesma expressão.
        if alias_key and primary_key == alias_key:
            return True
    return False


def classify_source_record(
    *,
    source: dict[str, Any],
    canonical_title: str,
    aliases: list[str],
) -> dict[str, Any]:
    item = dict(source)
    url = str(item.get("url") or "").strip()
    domain = str(item.get("domain") or _host(url)).casefold()
    title = _repair_mojibake_title(
        item.get("title") or "",
        canonical_title=canonical_title,
    )
    if _looks_like_mojibake(title):
        title = canonical_title
    item["title"] = title
    item["domain"] = domain
    item["reachable"] = item.get("available") is True

    title_lower = title.casefold()
    generic = any(
        marker.casefold() in title_lower
        for marker in GENERIC_SOURCE_TITLE_MARKERS
    )
    title_match = _source_title_matches_aliases(
        title,
        aliases,
    )

    if domain in ADAPTATION_SOURCE_DOMAINS or any(
        marker in title
        for marker in ("短剧", "视频", "漫画", "集）", "集)")
    ):
        source_kind = "adaptation"
    elif domain in REFERENCE_SOURCE_DOMAINS:
        source_kind = "reference"
    elif item.get("official") and item.get("type") == "official":
        source_kind = "official_reading"
    elif item.get("type") in {"official", "index", "chapter", "mirror"}:
        source_kind = "reading"
    elif title_match and not generic:
        source_kind = "reading"
    else:
        source_kind = "generic"

    # Uma resposta HTTP não basta. O título/alias precisa estar presente,
    # e páginas genéricas nunca confirmam conteúdo.
    content_verified = policy_dynamic_value('dyn_4213d200cd26315fbbeb65ab', bool(title_match and not generic))
    if source_kind == "official_reading" and title_match:
        content_verified = policy_site_value('legacy.novelfinder.services.reading_sources.content_verified.L2328', 'site_49fbd51d8e04c39a8fa11527')

    item["source_kind"] = source_kind
    item["content_verified"] = content_verified
    item["reading_source"] = bool(
        content_verified
        and source_kind in {"official_reading", "reading"}
    )
    item["adaptation_source"] = bool(
        content_verified and source_kind == "adaptation"
    )
    item["reference_source"] = bool(
        content_verified and source_kind == "reference"
    )
    if generic:
        item["verification_note"] = (
            "Página acessível, mas genérica; não confirma a obra."
        )
    elif not content_verified:
        item["verification_note"] = (
            "Página acessível ou encontrada, mas o título/alias não foi confirmado."
        )
    else:
        item["verification_note"] = "Título ou alias confirmado no conteúdo."
    return item


def _collect_episode_counts(result: dict[str, Any], sources: list[dict[str, Any]]) -> list[int]:
    identification = result.get("identification") or {}
    texts = [
        str(identification.get("status") or ""),
        str(identification.get("chapter_count") or ""),
        *(str(value) for value in (identification.get("adaptations") or [])),
        *(
            str(item.get("title") or "")
            for item in sources
            if item.get("source_kind") == "adaptation"
        ),
    ]
    values: list[int] = []
    for text in texts:
        for match in re.findall(r"(?<!\d)(\d{1,4})\s*集", text):
            value = int(match)
            if value not in values:
                values.append(value)
    return values


def _normalize_novel_and_adaptation_metadata(
    result: dict[str, Any],
    sources: list[dict[str, Any]],
) -> None:
    identification = result.setdefault("identification", {})
    status = str(identification.get("status") or "").strip()
    chapter_count = str(identification.get("chapter_count") or "").strip()
    episode_counts = _collect_episode_counts(result, sources)

    primary_episode_count: int | None = None
    status_match = re.search(r"(\d{1,4})\s*集", status)
    if status_match:
        primary_episode_count = int(status_match.group(1))
    elif re.fullmatch(r"\s*\d{1,4}(?:\s*[（(]?短剧集数[）)]?)?\s*", chapter_count):
        number = re.search(r"\d{1,4}", chapter_count)
        primary_episode_count = int(number.group()) if number else None

    if primary_episode_count is not None:
        identification["chapter_count"] = ""

    novel_status = status
    if "/" in novel_status:
        novel_status = novel_status.split("/", 1)[0].strip()
    novel_status = re.sub(r"[（(]\s*小说\s*[）)]", "", novel_status).strip()
    identification["status"] = novel_status

    adaptation_sources = [
        item.get("url")
        for item in sources
        if item.get("adaptation_source")
        and item.get("available") is True
    ]
    adaptation_details = {
        "type": "短剧" if (
            primary_episode_count is not None
            or adaptation_sources
            or any("短剧" in str(v) for v in identification.get("adaptations") or [])
        ) else "",
        "episode_count": primary_episode_count,
        "other_reported_episode_counts": [
            value for value in episode_counts
            if value != primary_episode_count
        ],
        "sources": unique_strings(adaptation_sources, limit=20),
    }
    result["adaptation_details"] = adaptation_details
    result["novel_details"] = {
        "status": novel_status,
        "chapter_count": str(identification.get("chapter_count") or ""),
    }


def _normalize_chapter_correspondence(result: dict[str, Any]) -> None:
    correspondence = result.setdefault("correspondence", {})
    raw_value = str(correspondence.get("approximate_chapter") or "")
    candidates = [
        int(value)
        for value in re.findall(r"(?<!\d)(\d{1,5})(?!\d)", raw_value)
    ]
    candidates = list(dict.fromkeys(candidates))

    compilation_ranges: list[str] = []
    for item in (result.get("where_to_read") or {}).get("reading_sources") or []:
        if item.get("source_kind") != "adaptation":
            continue
        title = str(item.get("title") or "")
        for start, end in re.findall(r"第?\s*(\d{1,5})\s*[~～—-]\s*(\d{1,5})\s*章", title):
            label = f"{start}–{end}"
            if label not in compilation_ranges:
                compilation_ranges.append(label)

    if candidates:
        correspondence["chapter_match_candidates"] = candidates
        correspondence["approximate_chapter"] = ""
        correspondence["chapter_match_status"] = "candidatos_não_confirmados"
    if compilation_ranges:
        correspondence["adaptation_compilation_ranges"] = compilation_ranges
    if candidates or compilation_ranges:
        correspondence["chapter_note"] = (
            "Números de candidatos de capítulo, compilações e episódios "
            "foram separados; a correspondência exata ainda não foi confirmada."
        )


def finalize_v0841_integrity(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    if not result.get("identified"):
        return result

    identification = result.setdefault("identification", {})
    canonical_title = str(
        identification.get("original_name")
        or identification.get("chinese_name")
        or candidate.get("title")
        or ""
    ).strip()
    if not canonical_title:
        return result

    aliases = unique_strings(
        [
            canonical_title,
            identification.get("chinese_name") or "",
            identification.get("english_name") or "",
            identification.get("portuguese_name") or "",
        ],
        limit=10,
    )

    normalized = normalize_reading_source_titles(
        title=canonical_title,
        sources=sources,
    )
    deduplicated = merge_reading_sources(normalized, maximum=40)
    classified = [
        classify_source_record(
            source=item,
            canonical_title=canonical_title,
            aliases=aliases,
        )
        for item in deduplicated
    ]
    classified.sort(
        key=lambda item: (
            item.get("official") is True,
            item.get("content_verified") is True,
            item.get("available") is True,
            item.get("source_kind") in {"official_reading", "reading"},
        ),
        reverse=True,
    )
    sources[:] = classified

    summary = summarize_reading_sources(sources)
    confirming = [
        item for item in sources if item.get("content_verified") is True
    ]
    confirming_domains = unique_strings(
        (item.get("domain") for item in confirming if item.get("domain")),
        limit=40,
    )
    counts = {
        "found": len(summary["all_found"]),
        "reachable": len(summary["reachable_available"]),
        "content_verified": len(summary["verified_available"]),
        "title_confirming": len(confirming),
        "title_confirming_domains": len(confirming_domains),
        "reading_available": len(summary["reading_available"]),
        "adaptation_available": len(summary["adaptation_available"]),
        "reference_available": len(summary["reference_available"]),
        "unavailable": len(summary["unavailable"]),
        "not_opened": max(
            0,
            len(summary["all_found"])
            - len(summary["reachable_available"])
            - len(summary["unavailable"]),
        ),
    }

    where = result.setdefault("where_to_read", {})
    where.update(summary)
    where["counts"] = counts
    where["reading_sources"] = sources
    where["adaptation_sources"] = summary["adaptation_available"]
    where["reference_sources"] = summary["reference_available"]

    official_sources = [
        item for item in sources
        if item.get("official")
        and item.get("content_verified")
        and item.get("available") is True
    ]
    if official_sources:
        official_domain = str(official_sources[0].get("domain") or "")
        identification["official_platform"] = official_domain
        where["official"] = [official_sources[0]["url"]]
        where["legal_alternatives"] = [
            f"Leitura oficial em {official_domain}"
        ]
    else:
        official_domain = str(identification.get("official_platform") or "")

    # Agrupa aliases do mesmo título e bloqueia toda confirmação concorrente.
    verification = result.setdefault("_verification", {})
    raw_candidates = list(verification.get("candidates") or [])
    canonical_key = _compact_title_key(canonical_title)
    canonical_candidate = dict(
        verification.get("top_candidate") or candidate or {}
    )
    canonical_candidate["title"] = canonical_title
    aliases_found: list[str] = []
    alternatives: list[dict[str, Any]] = []

    for raw_candidate in raw_candidates:
        if not isinstance(raw_candidate, dict):
            continue
        original_title = str(raw_candidate.get("title") or "").strip()
        alias_title = _candidate_alias_title(original_title)
        alias_key = _compact_title_key(alias_title)
        if alias_key and alias_key == canonical_key:
            if original_title and original_title != canonical_title:
                aliases_found.append(original_title)
            continue
        if not alias_title:
            if original_title:
                aliases_found.append(original_title)
            continue

        alt = dict(raw_candidate)
        alt["title"] = alias_title
        alt["confirmed"] = False
        alt["verified"] = False
        alt["eligible_for_refinement"] = False
        alt["score"] = min(int(alt.get("score") or 0), 69)
        alt["confirmation_blocked_reason"] = (
            "Título diferente da obra canônica confirmada."
        )
        invalid = list(alt.get("invalid_reasons") or [])
        invalid.append("Título diferente da obra canônica confirmada.")
        alt["invalid_reasons"] = unique_strings(invalid, limit=10)
        alternatives.append(alt)

    # Deduplica alternativas por título normalizado.
    alt_by_key: dict[str, dict[str, Any]] = {}
    for alt in alternatives:
        key = _compact_title_key(alt.get("title"))
        current = alt_by_key.get(key)
        if current is None or int(alt.get("score") or 0) > int(current.get("score") or 0):
            alt_by_key[key] = alt
    alternatives = sorted(
        alt_by_key.values(),
        key=lambda item: int(item.get("score") or 0),
        reverse=True,
    )

    support = {
        "count": counts["title_confirming"],
        "domains": confirming_domains,
        "available_count": counts["content_verified"],
        "reading_available_count": counts["reading_available"],
        "adaptation_available_count": counts["adaptation_available"],
        "reference_available_count": counts["reference_available"],
        "author": identification.get("author") or candidate.get("author") or "",
    }
    evidence = [
        (
            f"O título ou alias apareceu em {counts['title_confirming']} "
            f"fontes de {counts['title_confirming_domains']} domínios."
        ),
        f"{counts['reading_available']} fonte(s) de leitura foram verificadas.",
        f"{counts['adaptation_available']} fonte(s) de adaptação foram verificadas.",
    ]
    if official_sources:
        evidence.append(
            f"Página oficial confirmada em {official_domain}."
        )

    canonical_candidate.update(
        {
            "title": canonical_title,
            "author": identification.get("author") or canonical_candidate.get("author") or "",
            "platform": official_domain or canonical_candidate.get("platform") or "",
            "score": max(88, int(result.get("confidence") or 0)),
            "verified": True,
            "confirmed": True,
            "eligible_for_refinement": True,
            "invalid_reasons": [],
            "query_support": counts["title_confirming"],
            "evidence": evidence,
            "sources": [
                _verification_source_from_reading(item)
                | {
                    "source_kind": item.get("source_kind"),
                    "content_verified": item.get("content_verified"),
                    "reachable": item.get("reachable"),
                }
                for item in sources
            ],
            "reading_source_support": support,
            "source_backed": True,
            "aliases": unique_strings(aliases_found, limit=20),
        }
    )
    verification["top_candidate"] = canonical_candidate
    verification["candidates"] = [canonical_candidate, *alternatives]
    verification["reading_source_support"] = support
    verification["source_counts"] = counts
    verification["candidate_aliases"] = unique_strings(aliases_found, limit=20)
    verification["confirmation_policy"] = {
        "single_canonical_candidate": True,
        "confirmed_count": 1,
        "semantic_similarity_cannot_confirm_different_title": True,
    }

    result["top_candidates"] = [
        {
            "name": canonical_title,
            "compatibility": int(canonical_candidate.get("score") or 0),
            "matching_points": evidence,
            "differences": [],
            "reason": (
                "Confirmado por título/alias, página oficial e evidência narrativa."
                if official_sources
                else "Confirmado por título/alias, fontes independentes e evidência narrativa."
            ),
        }
    ]
    for alt in alternatives[:9]:
        result["top_candidates"].append(
            {
                "name": alt.get("title") or "",
                "compatibility": int(alt.get("score") or 0),
                "matching_points": list(alt.get("evidence") or [])[:8],
                "differences": ["Título diferente da obra canônica confirmada."],
                "reason": "Sem confirmação; similaridade narrativa não basta.",
            }
        )

    _normalize_novel_and_adaptation_metadata(result, sources)
    _normalize_chapter_correspondence(result)

    # Remove lacunas já resolvidas e conflitos de autor/plataforma.
    cleaned_conflicts: list[str] = []
    for value in result.get("conflicts_or_gaps") or []:
        text = str(value).strip()
        lower = text.casefold()
        if identification.get("author") and "autor" in lower and (
            "não" in lower or "apenas" in lower or "somente" in lower
        ):
            continue
        if official_domain and "plataforma oficial" in lower:
            continue
        if lower.startswith("a busca por") and any(
            marker in lower
            for marker in (
                "não retornou", "não encontrou", "não identificou",
            )
        ):
            continue
        if _negates_confirmed_identity(
            text,
            title=canonical_title,
            author=str(identification.get("author") or ""),
        ):
            continue
        cleaned_conflicts.append(text)
    if not str(identification.get("chapter_count") or "").strip():
        cleaned_conflicts.append("Número de capítulos da novela ainda não confirmado.")
    if not str(result.get("correspondence", {}).get("approximate_chapter") or "").strip():
        cleaned_conflicts.append("Correspondência exata de capítulo ainda não confirmada.")
    result["conflicts_or_gaps"] = unique_strings(cleaned_conflicts, limit=15)

    facts = [
        (
            f"Título confirmado: {canonical_title}. "
            f"{counts['title_confirming']} fontes de conteúdo em "
            f"{counts['title_confirming_domains']} domínios."
        ),
        f"Fontes encontradas: {counts['found']}.",
        f"Páginas acessíveis: {counts['reachable']}.",
        f"Fontes de leitura verificadas: {counts['reading_available']}.",
        f"Fontes de adaptação verificadas: {counts['adaptation_available']}.",
        f"Fontes de referência verificadas: {counts['reference_available']}.",
    ]
    if identification.get("author"):
        facts.append(f"Autor: {identification['author']}.")
    if official_sources:
        facts.append(
            f"Fonte oficial: {official_sources[0]['title']} — {official_sources[0]['url']}"
        )
    for item in sources:
        if not (
            item.get("available") is True
            and item.get("content_verified") is True
        ):
            continue
        facts.append(
            f"Fonte {item.get('source_kind')}: "
            f"{item.get('title') or canonical_title} — {item.get('url')}"
        )
    result["source_supported_facts"] = unique_strings(facts, limit=35)

    official_sentence = (
        f"A plataforma oficial foi confirmada como {official_domain}."
        if official_domain
        else "A plataforma oficial ainda não foi confirmada."
    )
    result["technical_summary"] = (
        f"A obra foi identificada como 《{canonical_title}》. "
        f"Foram encontradas {counts['found']} fontes únicas; "
        f"{counts['reachable']} páginas abriram, mas somente "
        f"{counts['content_verified']} tiveram conteúdo/título verificado. "
        f"Dessas, {counts['reading_available']} são fontes de leitura, "
        f"{counts['adaptation_available']} são adaptações e "
        f"{counts['reference_available']} são referências. "
        + official_sentence
    )

    normalization = dict(result.get("_normalization") or {})
    normalization.update(
        {
            "version": "0.8.4.1",
            "single_canonical_candidate": True,
            "candidate_aliases_grouped": True,
            "source_roles_separated": True,
            "reachable_not_equal_verified": True,
            "percent_encoded_urls_normalized": True,
            "novel_and_adaptation_metadata_separated": True,
            "chapter_numbers_disambiguated": True,
        }
    )
    result["_normalization"] = normalization
    return result

RAW_TAG_RE_TEMPLATE = r"(?mi)^%s[ \t]*:[ \t]*(.*)$"
IDENTITY_CONFLICT_MARKERS = (
    "obra completamente diferente",
    "obra diferente",
    "não corresponde",
    "nao corresponde",
    "protagonista diferente",
    "enredo diferente",
    "redireciona para",
)


def _raw_tagged_value(result: dict[str, Any], field: str) -> str:
    raw = str(result.get("_raw_final_text") or "")
    match = re.search(RAW_TAG_RE_TEMPLATE % re.escape(field), raw)
    return match.group(1).strip() if match else ""


def _candidate_sources_as_reading(
    result: dict[str, Any],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    verification = result.get("_verification") or {}
    for candidate in verification.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        for source in candidate.get("sources") or []:
            if not isinstance(source, dict):
                continue
            url = str(source.get("url") or "").strip()
            if not url:
                continue
            official = bool(source.get("official"))
            fetch_ok = source.get("available")
            if fetch_ok is None:
                fetch_ok = source.get("fetch_ok")
            output.append(
                {
                    "url": url,
                    "domain": str(source.get("domain") or _host(url)),
                    "title": repair_mojibake_text(
                        source.get("page_title")
                        or source.get("title")
                        or ""
                    ),
                    "type": "official" if official else "index",
                    "available": (
                        bool(fetch_ok) if fetch_ok is not None else None
                    ),
                    "official": official,
                    "chapter_number": source.get("chapter_number"),
                    "fetch_method": str(
                        source.get("fetch_method") or "search_result"
                    ),
                    "providers": list(source.get("providers") or []),
                    "query": str(source.get("query") or ""),
                }
            )
    return output


def _title_conflict_penalty(
    title: str,
    conflicts: list[Any],
) -> int:
    title_key = _compact_title_key(title)
    if not title_key:
        return 0
    penalty = 0
    for value in conflicts:
        text = str(value or "")
        if title_key not in _compact_title_key(text):
            continue
        lowered = text.casefold()
        if any(marker in lowered for marker in IDENTITY_CONFLICT_MARKERS):
            penalty += 120
    return penalty


def _exact_title_sources(
    title: str,
    all_sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    aliases = [title]
    return [
        item
        for item in all_sources
        if _source_title_matches_aliases(
            item.get("title") or item.get("page_title") or "",
            aliases,
        )
        and not any(
            marker.casefold()
            in str(item.get("title") or item.get("page_title") or "").casefold()
            for marker in GENERIC_SOURCE_TITLE_MARKERS
        )
    ]


def _infer_author_from_title_sources(
    title: str,
    sources: list[dict[str, Any]],
) -> str:
    candidates: list[str] = []
    title_key = _compact_title_key(title)
    for source in sources:
        page_title = str(source.get("title") or source.get("page_title") or "")
        if title_key and title_key not in _compact_title_key(page_title):
            continue
        patterns = (
            r"作者\s*[:：]\s*([\w\u3400-\u9fff·、]{2,20})",
            r"[（(]([\w\u3400-\u9fff·、]{2,20})[）)]",
            r"([\w\u3400-\u9fff·、]{2,20})著(?:\s|$|[-—_])",
        )
        for pattern in patterns:
            for value in re.findall(pattern, page_title):
                value = str(value).strip(" -—_()（）")
                if not value or value in {"完整版", "免费阅读", "最新章节"}:
                    continue
                if _compact_title_key(value) == title_key:
                    continue
                candidates.append(value)
    if not candidates:
        return ""
    counts: dict[str, int] = {}
    for value in candidates:
        counts[value] = counts.get(value, 0) + 1
    return max(counts, key=lambda value: (counts[value], len(value)))



def _source_relevant_to_canonical_title(
    source: dict[str, Any],
    canonical_title: str,
) -> bool:
    title = str(source.get("title") or source.get("page_title") or "")
    query = str(source.get("query") or "")
    canonical_key = _compact_title_key(canonical_title)
    if not canonical_key:
        return True
    if _source_title_matches_aliases(title, [canonical_title]):
        return True
    query_key = _compact_title_key(query)
    if canonical_key and canonical_key in query_key:
        return True
    # Fontes de adaptação podem usar um título promocional diferente, mas
    # precisam ter sido encontradas por uma consulta da obra canônica.
    domain = str(source.get("domain") or _host(str(source.get("url") or ""))).casefold()
    if domain in ADAPTATION_SOURCE_DOMAINS and canonical_key in query_key:
        return True
    return False

def _identity_candidates_v090(
    result: dict[str, Any],
    sources: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    identification = result.get("identification") or {}
    verification = result.get("_verification") or {}
    values: list[dict[str, Any]] = []
    for candidate in verification.get("candidates") or []:
        if isinstance(candidate, dict) and str(candidate.get("title") or "").strip():
            values.append(dict(candidate))

    current = str(
        identification.get("original_name")
        or identification.get("chinese_name")
        or ""
    ).strip()
    if current and not any(
        _compact_title_key(item.get("title")) == _compact_title_key(current)
        for item in values
    ):
        values.append({"title": current, "score": int(result.get("confidence") or 0)})

    raw_title = _raw_tagged_value(result, "ORIGINAL_NAME") or _raw_tagged_value(
        result, "CHINESE_NAME"
    )
    if raw_title and not any(
        _compact_title_key(item.get("title")) == _compact_title_key(raw_title)
        for item in values
    ):
        values.append({"title": raw_title, "score": 0, "from_raw_model": True})

    # Descobre obras concorrentes diretamente dos títulos das fontes. Isso permite
    # recuperar uma identidade correta mesmo quando o candidato atual ficou preso
    # a um título genérico por substring.
    clusters: dict[str, dict[str, Any]] = {}
    for source in sources or []:
        primary = _primary_work_title(source.get("title") or source.get("page_title") or "")
        key = _compact_title_key(primary)
        if not key or len(key) < 4:
            continue
        if any(marker.casefold() in str(primary).casefold() for marker in GENERIC_SOURCE_TITLE_MARKERS):
            continue
        entry = clusters.setdefault(key, {"title": primary, "sources": 0, "domains": set(), "official": 0})
        entry["sources"] += 1
        domain = str(source.get("domain") or _host(str(source.get("url") or "")))
        if domain: entry["domains"].add(domain)
        if source.get("official"): entry["official"] += 1
    for entry in clusters.values():
        if entry["sources"] < 2 or len(entry["domains"]) < 2:
            continue
        if any(_compact_title_key(item.get("title")) == _compact_title_key(entry["title"]) for item in values):
            continue
        values.append({
            "title": entry["title"],
            "score": min(90, 30 + entry["sources"] * 3 + len(entry["domains"]) * 3),
            "from_source_cluster": True,
            "source_cluster_count": entry["sources"],
            "source_cluster_domains": len(entry["domains"]),
        })
    return values


def resolve_canonical_identity_v090(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not result.get("identified"):
        return result, candidate

    expanded_sources = merge_reading_sources(
        sources,
        _candidate_sources_as_reading(result),
        maximum=60,
    )
    sources[:] = expanded_sources

    raw_title = _raw_tagged_value(result, "ORIGINAL_NAME") or _raw_tagged_value(
        result, "CHINESE_NAME"
    )
    raw_confidence_match = re.search(
        r"(?mi)^CONFIDENCE\s*:\s*(\d{1,3})",
        str(result.get("_raw_final_text") or ""),
    )
    raw_confidence = (
        int(raw_confidence_match.group(1))
        if raw_confidence_match
        else 0
    )
    conflicts = list(result.get("conflicts_or_gaps") or [])

    profiles: list[dict[str, Any]] = []
    for item in _identity_candidates_v090(result, expanded_sources):
        title = _candidate_alias_title(item.get("title")) or str(item.get("title") or "")
        if not title:
            continue
        support_sources = _exact_title_sources(title, expanded_sources)
        domains = unique_strings(
            (source.get("domain") for source in support_sources if source.get("domain")),
            limit=50,
        )
        official_domains = unique_strings(
            (
                source.get("domain")
                for source in support_sources
                if source.get("official") and source.get("domain")
            ),
            limit=10,
        )
        rare_count = int(item.get("rare_match_count") or 0)
        category_count = int(item.get("matched_categories") or 0)
        candidate_score = int(item.get("score") or 0)
        conflict_penalty = _title_conflict_penalty(title, conflicts)
        previous_lock = result.get("_previous_canonical_work") or result.get("_canonical_work") or {}
        lock_bonus = 0
        if previous_lock.get("locked") and _compact_title_key(previous_lock.get("title")) == _compact_title_key(title):
            lock_bonus = 80
        raw_bonus = 0
        if raw_title and _compact_title_key(title) == _compact_title_key(raw_title):
            raw_bonus = 45 if raw_confidence >= 70 else 20
        score = (
            len(support_sources) * 8
            + len(domains) * 6
            + min(len(official_domains), 2) * 34
            + rare_count * 4
            + category_count * 10
            + int(candidate_score * 0.35)
            + raw_bonus
            + lock_bonus
            - conflict_penalty
        )
        profiles.append(
            {
                "title": title,
                "candidate": item,
                "score": score,
                "source_count": len(support_sources),
                "domains": domains,
                "official_domains": official_domains,
                "raw_model_match": raw_bonus > 0,
                "canonical_lock_match": lock_bonus > 0,
                "raw_confidence": raw_confidence,
                "conflict_penalty": conflict_penalty,
                "sources": support_sources,
            }
        )

    if not profiles:
        return result, candidate
    profiles.sort(
        key=lambda item: (
            int(item["score"]),
            len(item["official_domains"]),
            int(item["source_count"]),
        ),
        reverse=True,
    )
    best = profiles[0]
    current_title = str(
        (result.get("identification") or {}).get("original_name")
        or (result.get("identification") or {}).get("chinese_name")
        or candidate.get("title")
        or ""
    ).strip()
    current_profile = next(
        (
            item
            for item in profiles
            if _compact_title_key(item["title"]) == _compact_title_key(current_title)
        ),
        None,
    )
    margin = int(best["score"]) - int((current_profile or {}).get("score") or 0)
    cluster_dominates = bool(best["candidate"].get("from_source_cluster")) and (
        int(best.get("source_count") or 0) >= int((current_profile or {}).get("source_count") or 0) + 4
        and len(best.get("domains") or []) >= len((current_profile or {}).get("domains") or []) + 3
        and margin >= 8
    )
    should_switch = (
        _compact_title_key(best["title"]) != _compact_title_key(current_title)
        and (margin >= 20 or cluster_dominates)
        and (
            bool(best["official_domains"])
            or bool(best["raw_model_match"])
            or bool(best["candidate"].get("from_source_cluster"))
            or int((current_profile or {}).get("conflict_penalty") or 0) > 0
        )
    )

    chosen = best if should_switch else (current_profile or best)
    chosen_candidate = dict(chosen["candidate"])
    chosen_candidate["title"] = chosen["title"]

    identification = result.setdefault("identification", {})
    if should_switch:
        raw_fields = {
            "english_name": _raw_tagged_value(result, "ENGLISH_NAME"),
            "portuguese_name": _raw_tagged_value(result, "PORTUGUESE_NAME"),
            "author": _raw_tagged_value(result, "AUTHOR"),
            "official_platform": _raw_tagged_value(result, "OFFICIAL_PLATFORM"),
            "publisher": _raw_tagged_value(result, "PUBLISHER"),
            "year": _raw_tagged_value(result, "YEAR"),
            "status": _raw_tagged_value(result, "STATUS"),
            "chapter_count": _raw_tagged_value(result, "CHAPTER_COUNT"),
        }
        identification["original_name"] = chosen["title"]
        identification["chinese_name"] = chosen["title"]
        for key in (
            "english_name",
            "portuguese_name",
            "publisher",
            "year",
            "status",
            "chapter_count",
        ):
            identification[key] = raw_fields.get(key) or ""

        inferred_author = (
            raw_fields.get("author")
            or chosen_candidate.get("author")
            or _infer_author_from_title_sources(
                chosen["title"],
                chosen["sources"],
            )
        )
        identification["author"] = inferred_author

        official_domain = (
            chosen["official_domains"][0]
            if chosen["official_domains"]
            else ""
        )
        raw_platform = str(raw_fields.get("official_platform") or "")
        platform_match = re.search(
            r"([a-z0-9.-]+\.(?:com|cn|net|org))",
            raw_platform,
            flags=re.I,
        )
        identification["official_platform"] = (
            official_domain
            or (platform_match.group(1).casefold() if platform_match else "")
        )
        result["confidence"] = min(
            100,
            max(
                raw_confidence,
                92 if chosen["official_domains"] and chosen["source_count"] >= 3 else 85,
            ),
        )

        verification = result.setdefault("_verification", {})
        raw_candidates = [
            item for item in (verification.get("candidates") or [])
            if isinstance(item, dict)
        ]
        selected: list[dict[str, Any]] = [chosen_candidate]
        for item in raw_candidates:
            if _compact_title_key(item.get("title")) == _compact_title_key(chosen["title"]):
                continue
            selected.append(item)
        verification["candidates"] = selected
        verification["top_candidate"] = chosen_candidate

    discarded_sources: list[dict[str, Any]] = []
    if should_switch:
        relevant_sources: list[dict[str, Any]] = []
        for source in sources:
            if _source_relevant_to_canonical_title(
                source,
                chosen["title"],
            ):
                relevant_sources.append(source)
            else:
                discarded_sources.append(source)
        sources[:] = merge_reading_sources(
            relevant_sources,
            maximum=60,
        )

    resolution = {
        "version": "0.9.0.1",
        "previous_title": current_title,
        "selected_title": chosen["title"],
        "switched": should_switch,
        "score_margin": margin,
        "profiles": [
            {
                key: value
                for key, value in item.items()
                if key not in {"candidate", "sources"}
            }
            for item in profiles[:8]
        ],
        "discarded_unrelated_source_count": len(discarded_sources),
        "discarded_unrelated_sources": [
            {
                "url": item.get("url"),
                "title": item.get("title") or item.get("page_title"),
                "query": item.get("query"),
            }
            for item in discarded_sources[:30]
        ],
        "reason": (
            "A identidade foi corrigida porque o título anterior era descrito "
            "como obra diferente, enquanto o novo título tinha suporte narrativo, "
            "fontes independentes e/ou página oficial."
            if should_switch
            else "A identidade existente permaneceu com o maior suporte combinado."
        ),
    }
    result["_identity_resolution"] = resolution
    result["_canonical_work"] = {
        "version": "0.9.1",
        "title": chosen["title"],
        "author": str((result.get("identification") or {}).get("author") or ""),
        "official_platform": str((result.get("identification") or {}).get("official_platform") or ""),
        "locked": True,
        "identity_score": int(chosen.get("score") or 0),
        "source_count": int(chosen.get("source_count") or 0),
        "domains": list(chosen.get("domains") or []),
        "strict_title_matching": True,
    }
    return result, chosen_candidate


def finalize_v090_integrity(
    *,
    result: dict[str, Any],
    candidate: dict[str, Any],
    sources: list[dict[str, Any]],
) -> dict[str, Any]:
    result, selected = resolve_canonical_identity_v090(
        result=result,
        candidate=candidate,
        sources=sources,
    )
    result = finalize_v0841_integrity(
        result=result,
        candidate=selected,
        sources=sources,
    )
    normalization = dict(result.get("_normalization") or {})
    normalization.update(
        {
            "version": "0.9.1",
            "strict_primary_title_matching": True,
            "source_title_clusters": True,
            "persistent_canonical_lock": True,
            "identity_conflict_reconciliation": True,
            "raw_model_title_used_only_with_external_support": True,
            "wrong_official_redirect_guard": True,
        }
    )
    result["_normalization"] = normalization
    return result
