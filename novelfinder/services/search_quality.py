from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlparse

from novelfinder.services.chinese import expand_chinese_variants
from novelfinder.utils import unique_strings

HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
PDF_NAME_RE = re.compile(r"(?:^|[\s:_-])(?:doc[_-]?)?[a-f0-9]{8,}|\.pdf$", re.I)

# Tokens produced by generic HTML, reader proxies, dictionaries and weak local
# extraction. They must never become identity evidence for a Chinese novel.
GENERIC_PLACEHOLDERS = {
    "title", "untitled", "home", "index", "search", "results", "result",
    "finish", "finishes", "definition", "dictionary", "thesaurus", "chapter",
    "book", "novel", "item", "items", "family", "organization", "organisation",
    "town", "mountain", "frontier", "village", "author", "page", "content",
    "作品", "小说", "小說", "书名", "書名", "章节", "章節", "目录", "目錄",
    "首页", "首頁", "搜索", "结果", "結果", "未知", "无标题", "無標題",
}

GENERIC_TITLE_PATTERNS = (
    re.compile(r"^definition\s+of\b", re.I),
    re.compile(r"^title\s*:?$", re.I),
    re.compile(r"^untitled\b", re.I),
    re.compile(r"^请稍候[.…]*$"),
    re.compile(r"^請稍候[.…]*$"),
    re.compile(r"^搜索(?:结果|結果)?$"),
    re.compile(r"^第?\s*\d+\s*(?:页|頁)$"),
)

IRRELEVANT_DOMAINS = {
    "merriam-webster.com", "dictionary.com", "collinsdictionary.com",
    "wordwebonline.com", "wordhippo.com", "yourdictionary.com", "koolearn.com",
    "thefreedictionary.com", "vocabulary.com", "cambridge.org", "oxfordlearnersdictionaries.com",
}
COURSE_DOMAINS = {"chaoxing.com", "mooc1.chaoxing.com", "mooc1-1.chaoxing.com"}
KNOWN_NOVEL_DOMAINS = {
    "fanqienovel.com", "qidian.com", "book.qq.com", "zongheng.com", "17k.com",
    "jjwxc.net", "ciweimao.com", "sfacg.com", "xxsy.net", "69shu.com",
    "uukanshu.com", "biquge98.cc", "shuben8.com", "novelupdates.com",
}
NOVEL_MARKERS = (
    "小说", "小說", "网文", "網文", "原著", "作者", "书名", "書名",
    "作品", "章节", "章節", "目录", "目錄", "全文", "番茄", "起点", "起點",
)
GENERIC_PATH_MARKERS = (
    "/search", "book-search", "/sitemap", "/tag/", "/category/",
    "/keyword/", "/keywords/", "/rank/", "/ranking/", "/subject/",
)


def _generic_page_path(value: Any) -> bool:
    try:
        path = (urlparse(str(value or "")).path or "").casefold()
    except Exception:
        return True
    return path in {"", "/"} or any(marker in path for marker in GENERIC_PATH_MARKERS)


def normalize_token(value: Any) -> str:
    text = str(value or "").strip().casefold()
    return re.sub(r"[^\w\u3400-\u9fff]+", "", text)



COMMON_TRADITIONAL_FOLD = str.maketrans({
    "蕭": "萧", "陸": "陆", "寧": "宁", "徵": "征", "蘭": "兰", "衛": "卫",
    "軍": "军", "營": "营", "關": "关", "邊": "边", "縣": "县", "鎮": "镇",
    "門": "门", "國": "国", "戰": "战", "異": "异", "種": "种", "書": "书",
    "網": "网", "讀": "读", "頁": "页", "體": "体", "會": "会", "東": "东",
})

def _alias_key(value: Any) -> str:
    return normalize_token(str(value or "").translate(COMMON_TRADITIONAL_FOLD))

def host_of(value: Any) -> str:
    try:
        return (urlparse(str(value or "")).hostname or "").casefold().removeprefix("www.")
    except Exception:
        return ""


def domain_matches(host: str, domains: Iterable[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def classify_page(page: dict[str, Any]) -> dict[str, Any]:
    url = str(page.get("canonical_url") or page.get("url") or "")
    host = str(page.get("domain") or host_of(url)).casefold().removeprefix("www.")
    title = str(page.get("title") or page.get("search_title") or "").strip()
    description = str(page.get("description") or page.get("search_snippet") or "")
    text = str(page.get("text") or "")[:12000]
    blob = f"{title}\n{description}\n{text}"
    path = ""
    try:
        path = (urlparse(url).path or "").casefold()
    except Exception:
        pass

    reasons: list[str] = []
    if domain_matches(host, IRRELEVANT_DOMAINS):
        return {"type": "dictionary", "literary_score": 0, "reasons": ["dictionary_domain"]}
    if domain_matches(host, COURSE_DOMAINS):
        return {"type": "course", "literary_score": 2, "reasons": ["course_domain"]}
    if url.casefold().endswith(".pdf") or title.casefold().endswith(".pdf"):
        return {"type": "document", "literary_score": 8, "reasons": ["pdf_document"]}

    marker_hits = sum(1 for marker in NOVEL_MARKERS if marker in blob)
    quoted_book = bool(re.search(r"《[^》]{2,80}》", blob))
    known_novel = domain_matches(host, KNOWN_NOVEL_DOMAINS)
    generic_path = _generic_page_path(url)
    specific_path = bool(path.strip("/")) and not generic_path

    score = 8
    page_type = "general"
    if known_novel:
        score = 58 if generic_path else 82
        page_type = "novel_portal" if generic_path else "novel_page"
        reasons.append("known_novel_domain")
    if marker_hits:
        score += min(18, marker_hits * 3)
        reasons.append(f"novel_markers:{marker_hits}")
    if quoted_book:
        score += 12
        reasons.append("book_quotes")
    if specific_path:
        score += 4
    if page.get("official_domain") and known_novel:
        score += 4
    if title.casefold() in {"title", "title:", "home", "index"}:
        score = min(score, 15)
        reasons.append("generic_heading")
    if generic_path:
        # Portais, rankings e páginas /keyword/ podem conter dezenas de livros.
        # Eles ajudam a descobrir URLs, mas não podem fingir que o cabeçalho é o
        # título exato de uma obra.
        score = min(score, 68 if known_novel else 35)
        reasons.append("generic_path")
    score = max(0, min(100, score))
    if known_novel and generic_path:
        page_type = "novel_portal"
    elif score >= 72:
        page_type = "novel_page"
    elif score >= 42 and page_type == "general":
        page_type = "literary"
    return {"type": page_type, "literary_score": score, "reasons": reasons}


def candidate_title_guard(title: str, pages: list[dict[str, Any]] | None = None) -> tuple[bool, str]:
    value = re.sub(r"\s+", " ", str(title or "")).strip(" 《》「」『』\"'_-:|")
    key = normalize_token(value)
    if not value or len(value) < 2 or len(value) > 90:
        return False, "Título vazio ou fora do tamanho esperado."
    if key in GENERIC_PLACEHOLDERS:
        return False, "Marcador genérico de página, não título de obra."
    if any(pattern.search(value) for pattern in GENERIC_TITLE_PATTERNS):
        return False, "Cabeçalho genérico de página, não título de obra."
    if PDF_NAME_RE.search(value) or re.search(r"\.(?:pdf|docx?|txt|html?)$", value, re.I):
        return False, "Nome de arquivo/documento, não título de obra."
    if value.count("/") >= 2 or value.startswith(("http://", "https://", "www.")):
        return False, "URL ou caminho, não título de obra."

    pages = pages or []
    qualities = [classify_page(page) for page in pages]
    if pages and all(
        _generic_page_path(page.get("canonical_url") or page.get("url"))
        for page in pages
    ):
        return False, "O título veio somente de página de busca, palavra-chave ou ranking."
    best_literary = max((int(item["literary_score"]) for item in qualities), default=0)
    has_han = bool(HAN_RE.search(value))
    if not has_han:
        # Romanized/English titles are allowed only when the source is clearly a
        # literary/book page. This blocks words such as "Finishes".
        if best_literary < 72:
            return False, "Título sem chinês vindo de página não literária."
        if len(value.split()) <= 1 and len(value) < 9:
            return False, "Palavra latina isolada é evidência fraca de título."
    return True, ""


def page_can_generate_candidate(page: dict[str, Any], title: str) -> bool:
    ok, _ = candidate_title_guard(title, [page])
    if not ok:
        return False
    quality = classify_page(page)
    if quality["type"] in {"dictionary", "course"}:
        return False
    if int(quality["literary_score"]) >= 35:
        return True
    # A quoted Chinese book title is useful even on a discussion/news page.
    blob = f"{page.get('title','')} {page.get('description','')} {str(page.get('text') or '')[:6000]}"
    return bool(HAN_RE.search(title) and f"《{title}》" in blob)


def official_book_page(page: dict[str, Any], title: str) -> bool:
    if not page.get("official_domain"):
        return False
    quality = classify_page(page)
    if int(quality["literary_score"]) < 70:
        return False
    url = str(page.get("canonical_url") or page.get("url") or "")
    try:
        path = (urlparse(url).path or "").casefold()
    except Exception:
        path = ""
    if not path.strip("/") or any(marker in path for marker in GENERIC_PATH_MARKERS):
        return False
    title_key = normalize_token(title)
    head = normalize_token(
        str(page.get("title") or "") + " " + " ".join(page.get("h1") or [])
    )
    return bool(title_key and title_key in head)


def term_strength(term: Any, *, category: str = "") -> int:
    value = re.sub(r"\s+", " ", str(term or "")).strip()
    key = normalize_token(value)
    if not key or key in GENERIC_PLACEHOLDERS:
        return 0
    # Search identity is anchored in the Chinese source. Pure translations such
    # as "family", "frontier" and "A Lan" cannot be rare evidence by themselves.
    if not HAN_RE.search(value):
        return 0
    if value in {"边关", "邊關", "京城", "军营", "軍營", "军屯", "軍屯", "战争", "戰爭", "重生", "穿越"}:
        return 0 if category in {"phrases", "chronology"} else 1
    if len(key) >= 10:
        return 6
    if len(key) >= 7:
        return 5
    if len(key) >= 5:
        return 4
    if len(key) >= 3:
        return 3
    if len(key) == 2:
        return 1
    return 0


def collapse_alias_values(values: Iterable[str], *, maximum: int = 20) -> list[str]:
    """Collapse simplified/traditional/OCR variants into one evidence item."""
    clusters: list[tuple[set[str], str]] = []
    ranked = sorted(
        unique_strings((str(v).strip() for v in values if str(v).strip()), limit=100),
        key=lambda value: (term_strength(value), len(value)),
        reverse=True,
    )
    for value in ranked:
        variants = {_alias_key(v) for v in expand_chinese_variants(value, maximum=40)}
        variants.add(_alias_key(value))
        variants.discard("")
        if not variants:
            continue
        matched = False
        for keys, _representative in clusters:
            if keys.intersection(variants):
                keys.update(variants)
                matched = True
                break
        if not matched:
            clusters.append((set(variants), value))
    return [representative for _keys, representative in clusters[:maximum]]


def query_support_split(
    *,
    candidate_title: str,
    sources: list[dict[str, Any]],
    rare_matches: list[str],
) -> tuple[int, int]:
    title_key = normalize_token(candidate_title)
    rare_keys = [normalize_token(term) for term in rare_matches if normalize_token(term)]
    discovery = 0
    verification = 0
    for source in sources:
        query_key = normalize_token(source.get("query"))
        if not query_key:
            continue
        supports = any(key in query_key for key in rare_keys)
        if not supports:
            continue
        if title_key and title_key in query_key:
            verification += 1
        else:
            discovery += 1
    return discovery, verification


def literary_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for source in sources:
        score = int(source.get("literary_score") or 0)
        if score >= 28 and source.get("page_type") not in {"dictionary", "course"}:
            output.append(source)
    return output


def search_quality_sufficient(research: dict[str, Any]) -> bool:
    top = research.get("top_candidate") or {}
    if not top or top.get("invalid_reasons"):
        return False
    identity_score = int(top.get("candidate_identity_score") or top.get("score") or 0)
    discovery = int(top.get("discovery_support") or 0)
    literary = int(top.get("literary_source_count") or 0)
    domains = int(top.get("source_domain_count") or 0)
    rare = int(top.get("rare_match_count") or 0)
    return bool(
        top.get("confirmed")
        or (
        identity_score >= 72
        and literary >= 2
        and rare >= 3
        and (
            discovery >= 2
            or domains >= 2
            or (top.get("official_exact_title") and discovery >= 1)
        )
        and int(top.get("matched_categories") or 0) >= 2
        )
    )

def reading_search_allowed(research: dict[str, Any]) -> bool:
    top = research.get("top_candidate") or {}
    if not top or top.get("invalid_reasons"):
        return False
    score = int(top.get("candidate_identity_score") or top.get("score") or 0)
    return bool(
        top.get("eligible_for_refinement")
        and score >= 48
        and int(top.get("literary_source_count") or 0) >= 1
        and (int(top.get("discovery_support") or 0) >= 1 or top.get("official_exact_title"))
    )
