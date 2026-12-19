from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

from novelfinder.services.chinese import (
    clean_chinese_entity,
    expand_chinese_variants,
    normalize_text_variants,
)
from novelfinder.services.search_quality import (
    candidate_title_guard,
    classify_page,
    collapse_alias_values,
    literary_sources,
    official_book_page,
    page_can_generate_candidate,
    query_support_split,
    term_strength as quality_term_strength,
)
from novelfinder.utils import unique_strings


HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
BOOK_QUOTE_RE = re.compile(r"《([^》]{2,100})》")
AUTHOR_RE = re.compile(
    r"(?:作者|作\s*者|Author)\s*[:：]\s*([^\s|｜,，。；;<>《》]{2,40})",
    flags=re.I,
)
BOOK_NAME_RE = re.compile(
    r"(?:书名|小說名|小说名|作品名|原著名|Title)\s*[:：]\s*([^\n|｜]{2,100})",
    flags=re.I,
)
CHAPTER_RE = re.compile(
    r"(?:第\s*([0-9一二三四五六七八九十百千零〇两]{1,8})\s*章)"
    r"|(?:Chapter\s+(\d{1,5}))",
    flags=re.I,
)

GENERIC_TITLES = {
    "小说", "网络小说", "未知小说", "最新章节", "全文阅读", "目录", "首页",
    "百度百科", "哔哩哔哩", "番茄小说", "起点中文网", "小说在线阅读", "书库",
    "小说小说网最新热门", "相关帖子", "搜索", "作品库", "排行榜", "免费小说",
}
GENERIC_TITLE_MARKERS = (
    "关于", "相关帖子", "最新小说", "全部小说", "小说推荐", "搜索结果",
    "小说网", "书库", "排行榜", "免费阅读网", "热门完结小说",
)
SITE_SUFFIXES = (
    "番茄小说", "起点中文网", "纵横中文网", "QQ阅读", "最新章节", "全文阅读",
    "无弹窗", "小说", "章节目录", "在线阅读", "免费阅读", "哔哩哔哩",
    "百度百科", "笔趣阁", "新书本网", "潇湘书院手机版",
)
GENERIC_TERMS = {
    "王家", "母亲", "父亲", "奶奶", "将军", "县令", "边军", "朝廷", "军营",
    "家人", "士兵", "皇帝", "公子", "少爷", "大人", "小说", "主人公", "主角",
    "大逆不道", "斩立决", "训练", "战争", "乱世", "重生", "穿越", "征兵",
    # Contexto frequente em histórias militares/históricas. Não é evidência rara.
    "边关", "邊關", "边疆", "邊疆", "军屯", "軍屯", "营田", "營田",
    "县衙", "縣衙", "战争爆发", "戰爭爆發", "秋收", "冬藏", "春季",
}
HISTORICAL_GENERAL_MARKERS = (
    "真实历史", "古代中国", "历史事件", "真实的", "制度是", "律法中的",
)


def normalize_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    return "".join(
        char for char in normalized if char.isalnum() or HAN_RE.match(char)
    )


def clean_entity(value: Any) -> str:
    return clean_chinese_entity(value)


def clean_candidate_title(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = text.strip("《》「」『』\"' ")
    quoted = BOOK_QUOTE_RE.search(text)
    if quoted:
        text = quoted.group(1).strip()
    text = re.sub(
        r"^\s*(?:书名|小说名|作品名|原著名)\s*[:：]\s*", "", text, flags=re.I
    )
    text = re.sub(
        r"第\s*[0-9一二三四五六七八九十百千零〇两]+\s*章.*$", "", text
    )
    text = re.sub(
        r"(?:完整版在线|完整版|章节列表|最新章节全集|最新章节|全文阅读|章节目录|在线阅读|免费阅读|章节免费阅读).*$",
        "",
        text,
    )
    text = re.sub(r"\s*[-_|｜—]\s*[^-_|｜—]{1,30}$", "", text)
    for suffix in SITE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix) + 2:
            text = text[: -len(suffix)].strip()
    return text.strip("《》「」『』\"' :-_|｜—")


def _likely_book_title(value: str) -> bool:
    title = clean_candidate_title(value)
    key = normalize_key(title)
    if not 2 <= len(title) <= 90 or not key:
        return False
    if title in GENERIC_TITLES or key in {normalize_key(v) for v in GENERIC_TITLES}:
        return False
    if title.startswith(("第", "Chapter ")) or re.fullmatch(r"[\d\s]+", title):
        return False
    if re.match(r"^(?:https?://|www\.)", title, flags=re.I):
        return False
    if re.search(r"(?:^|\s)[a-z0-9.-]+\.(?:com|net|org|cn|vip|cc)/", title, flags=re.I):
        return False
    if title.count(" ") > 10:
        return False
    if any(marker in title for marker in GENERIC_TITLE_MARKERS) and len(title) < 24:
        return False
    return True


def _term_strength(term: str, category: str = "") -> int:
    cleaned = clean_entity(term)
    if not cleaned or cleaned in GENERIC_TERMS:
        return 0
    return quality_term_strength(cleaned, category=category)


def _profile_values(
    chunk_analyses: list[dict[str, Any]],
    final_result: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    profile: dict[str, list[str]] = {
        "characters": [], "locations": [], "organizations": [],
        "phrases": [], "items": [], "chronology": [],
    }
    for analysis in chunk_analyses:
        for character in analysis.get("characters") or []:
            if isinstance(character, dict):
                values = [character.get("name"), *(character.get("aliases") or [])]
            else:
                values = [character]
            profile["characters"].extend(normalize_text_variants(values, maximum=30))
        for key, source_key in (
            ("locations", "locations"),
            ("organizations", "organizations"),
            ("items", "techniques_powers_items"),
            ("chronology", "chronology"),
            ("phrases", "unique_phrases"),
        ):
            profile[key].extend(
                normalize_text_variants(analysis.get(source_key) or [], maximum=40)
            )

    if final_result:
        entities = final_result.get("entities") or {}
        for key, source_key in (
            ("characters", "characters"),
            ("locations", "locations"),
            ("organizations", "organizations"),
            ("items", "techniques_powers_items"),
            ("chronology", "chronology"),
        ):
            profile[key].extend(
                normalize_text_variants(entities.get(source_key) or [], maximum=50)
            )
        profile["phrases"].extend(
            normalize_text_variants(
                final_result.get("observed_evidence") or [], maximum=40
            )
        )

    limits = policy_site_value('legacy.novelfinder.candidate_verifier.limits.L175', 'site_04336769a2a640d4bcd1e385')
    for key, values in profile.items():
        profile[key] = [
            value for value in unique_strings(values, limit=limits[key])
            if _term_strength(value, key) > 0
        ]
    return profile


def _title_candidates(page: dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    values = [page.get("title"), page.get("search_title"), *(page.get("h1") or [])]
    body = str(page.get("description") or "") + "\n" + str(page.get("text") or "")[:40000]
    for value in values:
        text = str(value or "")
        candidates.extend(BOOK_QUOTE_RE.findall(text))
        candidates.append(text)
    candidates.extend(BOOK_QUOTE_RE.findall(body))
    candidates.extend(BOOK_NAME_RE.findall(body))
    output = []
    for value in candidates:
        title = clean_candidate_title(value)
        if _likely_book_title(title) and candidate_title_guard(title, [page])[0]:
            output.append(title)
    return unique_strings(output, limit=16)


def _extract_author(page: dict[str, Any]) -> str:
    text = "\n".join(
        [str(page.get("title") or ""), str(page.get("description") or ""), str(page.get("text") or "")[:30000]]
    )
    match = AUTHOR_RE.search(text)
    return match.group(1).strip() if match else ""


def _contains(text_key: str, term: str) -> bool:
    key = normalize_key(term)
    return bool(key and key in text_key)


def _category_matches(text_key: str, values: list[str], maximum: int) -> list[str]:
    matches = [value for value in values if _contains(text_key, value)]
    matches.sort(key=lambda value: (_term_strength(value), len(value)), reverse=True)
    return unique_strings(matches, limit=maximum)


def _same_as_character(title: str, characters: list[str]) -> bool:
    title_key = normalize_key(title)
    if not title_key:
        return False
    for character in characters:
        char_key = normalize_key(character)
        if not char_key:
            continue
        if title_key == char_key:
            return True
        if len(title_key) <= 5 and (title_key in char_key or char_key in title_key):
            return True
    return False


def _source_domains(sources: list[dict[str, Any]]) -> list[str]:
    return unique_strings(
        (str(source.get("domain") or "") for source in sources if source.get("domain")),
        limit=20,
    )


def _query_support(candidate: dict[str, Any], rare_matches: list[str]) -> tuple[int, int]:
    return query_support_split(
        candidate_title=str(candidate.get("title") or ""),
        sources=candidate.get("sources") or [],
        rare_matches=rare_matches,
    )


def refresh_candidate_flags(
    research: dict[str, Any],
    *,
    verified_score: int = 58,
    confirmed_score: int = 78,
) -> dict[str, Any]:
    candidates = research.get("candidates") or []
    confirmation_eligible: list[dict[str, Any]] = []

    for candidate in candidates:
        score = int(candidate.get("score") or 0)
        rare_count = int(candidate.get("rare_match_count") or 0)
        category_count = int(candidate.get("matched_categories") or 0)
        sources = candidate.get("sources") or []
        relevant_sources = literary_sources(sources)
        domains = _source_domains(relevant_sources)
        has_current_source_flags = any(
            isinstance(source, dict) and "official_book_page" in source
            for source in sources
        )
        official = (
            any(
                bool(source.get("official_book_page"))
                for source in sources
                if isinstance(source, dict)
            )
            and bool(candidate.get("title_in_head"))
            if has_current_source_flags
            else bool(candidate.get("official_exact_title"))
        )
        candidate["official_exact_title"] = official
        candidate["source_domain_count"] = max(
            int(candidate.get("source_domain_count") or 0),
            len(domains),
        )
        candidate["literary_source_count"] = max(
            int(candidate.get("literary_source_count") or 0),
            len(relevant_sources),
        )
        discovery_support = int(candidate.get("discovery_support") or candidate.get("query_support") or 0)
        literary_count = int(candidate.get("literary_source_count") or 0)
        invalid = bool(candidate.get("invalid_reasons"))
        candidate["candidate_identity_score"] = score
        candidate["eligible_for_refinement"] = bool(
            not invalid
            and rare_count >= 2
            and category_count >= 2
            and score >= 40
            and literary_count >= 1
            and (discovery_support >= 1 or official)
        )
        candidate["verified"] = bool(
            not invalid
            and score >= verified_score
            and rare_count >= 3
            and category_count >= 2
            and literary_count >= 1
            and (discovery_support >= 1 or official)
        )
        candidate["_confirmation_eligible"] = bool(
            not invalid
            and score >= confirmed_score
            and rare_count >= 5
            and category_count >= 3
            and (
                official
                or len(domains) >= 2
                or candidate.get("chapter_evidence")
            )
        )
        candidate["confirmed"] = False
        if candidate["_confirmation_eligible"]:
            confirmation_eligible.append(candidate)

    # Nunca confirma duas obras diferentes na mesma análise.
    # Páginas oficiais com o título no cabeçalho e maior suporte
    # independente vencem similaridade semântica isolada.
    primary: dict[str, Any] | None = None
    if confirmation_eligible:
        primary = max(
            confirmation_eligible,
            key=lambda item: (
                int(item.get("score") or 0),
                int(item.get("source_domain_count") or 0),
                int(item.get("discovery_support") or item.get("query_support") or 0),
                bool(item.get("official_exact_title")),
                int(item.get("rare_match_count") or 0),
            ),
        )
        primary["confirmed"] = True
        # "confirmed" is the stronger state; keep the public flags monotonic
        # even when chapter evidence supplied the independent corroboration.
        primary["verified"] = True

    for candidate in confirmation_eligible:
        if candidate is primary:
            candidate.pop("confirmation_blocked_reason", None)
            continue
        candidate["confirmation_blocked_reason"] = (
            "Outra obra com suporte de título mais forte foi escolhida "
            "como identidade canônica."
        )

    candidates.sort(
        key=lambda item: (
            bool(item.get("confirmed")),
            bool(item.get("verified")),
            int(item.get("score") or 0),
            int(item.get("source_domain_count") or 0),
            int(item.get("discovery_support") or item.get("query_support") or 0),
            bool(item.get("official_exact_title")),
            int(item.get("rare_match_count") or 0),
        ),
        reverse=True,
    )
    research["candidates"] = policy_dynamic_value('dyn_7849f44aea7692a941285b48', candidates)
    research["top_candidate"] = policy_dynamic_value('dyn_1e8f636afec1a1032e6d1802', candidates[0] if candidates else None)
    research["refinement_candidates"] = policy_dynamic_value('dyn_e475c8efd855341b5ad5b87e', [
        item for item in candidates if item.get("eligible_for_refinement")
    ][:3])
    research["confirmation_policy"] = policy_dynamic_value('dyn_4ac0d6c8a1bc252b7ab08c2e', {
        "single_canonical_candidate": True,
        "confirmed_count": sum(
            1 for item in candidates if item.get("confirmed")
        ),
    })
    return research


def extract_and_score_candidates(
    *,
    pages: list[dict[str, Any]],
    chunk_analyses: list[dict[str, Any]],
    preliminary_result: dict[str, Any] | None = None,
    verified_score: int = 58,
    confirmed_score: int = 78,
) -> dict[str, Any]:
    profile = _profile_values(chunk_analyses, preliminary_result)
    grouped: dict[str, dict[str, Any]] = {}

    for page in pages:
        for title in _title_candidates(page):
            key = normalize_key(title)
            if not key:
                continue
            candidate = grouped.setdefault(
                key,
                {"title": title, "author": "", "platform": "", "sources": [], "_documents": []},
            )
            author = _extract_author(page)
            if author and not candidate["author"]:
                candidate["author"] = author
            if page.get("platform") and not candidate["platform"]:
                candidate["platform"] = str(page["platform"])
            url = str(page.get("canonical_url") or page.get("url") or "")
            quality = classify_page(page)
            source = {
                "url": url,
                "domain": str(page.get("domain") or ""),
                "platform": str(page.get("platform") or ""),
                "official": bool(page.get("official_domain")),
                "official_book_page": bool(official_book_page(page, title)),
                "page_type": str(quality.get("type") or "general"),
                "literary_score": int(quality.get("literary_score") or 0),
                "page_title": str(page.get("title") or ""),
                "query": str(page.get("query") or ""),
                "fetch_ok": bool(page.get("fetch_ok")),
                "fetch_method": str(page.get("fetch_method") or ""),
                "providers": page.get("providers") or [],
            }
            if url and not any(item.get("url") == url for item in candidate["sources"]):
                candidate["sources"].append(source)
            candidate["_documents"].append(page)

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for candidate in grouped.values():
        quality_documents = [
            page for page in candidate["_documents"]
            if int(classify_page(page).get("literary_score") or 0) >= 20
        ] or list(candidate["_documents"])
        combined = "\n".join(
            "\n".join(
                [str(page.get("title") or ""), str(page.get("description") or ""),
                 str(page.get("text") or ""), str(page.get("search_snippet") or "")]
            )
            for page in quality_documents
        )
        text_key = normalize_key(combined)
        raw_matches = {
            "characters": _category_matches(text_key, profile["characters"], 12),
            "locations": _category_matches(text_key, profile["locations"], 12),
            "organizations": _category_matches(text_key, profile["organizations"], 12),
            "phrases": _category_matches(text_key, profile["phrases"], 10),
            "items": _category_matches(text_key, profile["items"], 12),
            "chronology": _category_matches(text_key, profile["chronology"], 10),
        }
        matches = {
            category: collapse_alias_values(
                [value for value in values if _term_strength(value, category) > 0],
                maximum=10,
            )
            for category, values in raw_matches.items()
        }
        rare_matches = unique_strings(
            (
                value for category, values in matches.items() for value in values
                if _term_strength(value, category) >= 2
            ),
            limit=30,
        )
        category_count = sum(
            1 for category, values in matches.items()
            if any(_term_strength(value, category) >= 2 for value in values)
        )
        rare_count = len(rare_matches)
        official_sources = [s for s in candidate["sources"] if s.get("official_book_page")]
        relevant_sources = literary_sources(candidate["sources"])
        domains = _source_domains(relevant_sources)
        title_key = normalize_key(candidate["title"])
        title_in_head = any(
            title_key and title_key in normalize_key(
                str(page.get("title") or "") + " " + " ".join(page.get("h1") or [])
            )
            for page in candidate["_documents"]
        )
        invalid_reasons: list[str] = []
        if _same_as_character(candidate["title"], profile["characters"]):
            invalid_reasons.append("O candidato coincide com o nome de um personagem.")
        title_ok, title_reason = candidate_title_guard(candidate["title"], candidate["_documents"])
        if not _likely_book_title(candidate["title"]) or not title_ok:
            invalid_reasons.append(title_reason or "Título genérico ou página de busca, não uma obra.")
        if not relevant_sources:
            invalid_reasons.append("Nenhuma fonte literária adequada para este título.")
        if rare_count == 0:
            invalid_reasons.append("Nenhuma evidência narrativa específica")
        elif rare_count == 1 and category_count == 1:
            strongest = max((_term_strength(value) for value in rare_matches), default=0)
            # Um único termo de força baixa/média numa página cujo título nem
            # corresponde à obra é insuficiente. Isso evita que páginas de busca
            # genéricas promovam livros aleatórios por palavras como 边关.
            if strongest < 4 and not title_in_head:
                invalid_reasons.append(
                    "Somente uma pista fraca isolada; candidato não promovido."
                )

        score = 0
        if rare_count > 0:
            score += 8 if title_in_head else 2
            score += min(len(domains) * 3, 9)
            score += 4 if official_sources and rare_count >= 2 else 0
            if official_sources and title_in_head and rare_count >= 5 and category_count >= 3:
                score += 10
            weights = {
                "characters": 3, "locations": 3, "organizations": 3,
                "phrases": 4, "items": 2, "chronology": 2,
            }
            for category, values in matches.items():
                score += min(
                    sum(_term_strength(value, category) * weights[category] for value in values),
                    30 if category == "phrases" else 24,
                )
            discovery_support, verification_support = _query_support(candidate, rare_matches)
            # Only independent discovery can materially increase identity score.
            # Searches generated *after* learning the candidate are diagnostic,
            # not independent corroboration.
            score += min(discovery_support * 4, 12)
            score += min(verification_support, 2)
            query_support = discovery_support
        else:
            discovery_support = 0
            verification_support = 0
            query_support = 0
        score = max(0, min(score, 100))

        evidence: list[str] = []
        if title_in_head:
            evidence.append("O título aparece no cabeçalho da página.")
        if official_sources and rare_count >= 2:
            evidence.append("Há fonte editorial conhecida com evidências narrativas.")
        for category, values in matches.items():
            strong = [value for value in values if _term_strength(value, category) >= 2]
            if strong:
                evidence.append(f"{category}: {', '.join(strong[:6])}")

        output = {
            "title": candidate["title"],
            "author": candidate.get("author") or "",
            "platform": candidate.get("platform") or "",
            "score": score,
            "verified": False,
            "confirmed": False,
            "eligible_for_refinement": False,
            "invalid_reasons": invalid_reasons,
            "matched_categories": category_count,
            "rare_match_count": rare_count,
            "rare_matches": rare_matches,
            "query_support": query_support,
            "discovery_support": discovery_support,
            "verification_support": verification_support,
            "title_in_head": title_in_head,
            "official_exact_title": bool(official_sources and title_in_head),
            "source_domain_count": len(domains),
            "literary_source_count": len(relevant_sources),
            "page_types": unique_strings((str(s.get("page_type") or "") for s in candidate["sources"]), limit=8),
            "candidate_identity_score": score,
            "matches": matches,
            "evidence": evidence,
            "sources": candidate["sources"][:12],
        }
        if invalid_reasons:
            rejected.append(output)
        else:
            accepted.append(output)

    research = {
        "profile": profile,
        "candidates": accepted,
        "rejected_candidates": sorted(
            rejected, key=lambda item: int(item.get("score") or 0), reverse=True
        )[:20],
        "pages_analyzed": len(pages),
        "pages_fetched": sum(1 for page in pages if page.get("fetch_ok")),
        "fetch_methods": {
            method: sum(1 for page in pages if page.get("fetch_method") == method)
            for method in ("requests", "playwright", "commoncrawl", "snippet")
        },
    }
    return refresh_candidate_flags(
        research, verified_score=verified_score, confirmed_score=confirmed_score
    )


def candidate_packet_for_model(research: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule": (
            "Candidatos sem evidência narrativa rara foram rejeitados. "
            "Página oficial sem coincidência não identifica a obra."
        ),
        "pages_analyzed": research.get("pages_analyzed", 0),
        "pages_fetched": research.get("pages_fetched", 0),
        "semantic": research.get("semantic") or {},
        "candidates": [
            {
                key: candidate.get(key)
                for key in (
                    "title", "author", "platform", "score", "verified", "confirmed",
                    "rare_match_count", "rare_matches", "semantic_score", "candidate_identity_score",
                    "discovery_support", "verification_support", "literary_source_count", "evidence", "sources",
                )
            }
            for candidate in (research.get("candidates") or [])[:8]
        ],
        "rejected_candidates": [
            {"title": item.get("title"), "reason": item.get("invalid_reasons")}
            for item in (research.get("rejected_candidates") or [])[:8]
        ],
    }


def _candidate_to_report(candidate: dict[str, Any]) -> dict[str, Any]:
    confirmed = bool(candidate.get("confirmed"))
    differences = [] if confirmed else list(
        candidate.get("invalid_reasons") or []
    )
    if not confirmed and not differences:
        differences.append(
            "Ainda não atingiu os critérios determinísticos de confirmação."
        )

    reason = (
        "Confirmado por evidência narrativa e fontes independentes."
        if confirmed
        else (
            f"{candidate.get('rare_match_count', 0)} evidências raras em "
            f"{candidate.get('matched_categories', 0)} categorias."
        )
    )

    return {
        "name": candidate.get("title") or "",
        "compatibility": int(candidate.get("score") or 0),
        "matching_points": (candidate.get("evidence") or [])[:12],
        "differences": differences[:8],
        "reason": reason,
    }


def is_identified_by_evidence(candidate: dict[str, Any] | None) -> bool:
    if not candidate or candidate.get("invalid_reasons"):
        return False
    score = int(candidate.get("score") or 0)
    categories = int(candidate.get("matched_categories") or 0)
    rare_count = int(candidate.get("rare_match_count") or 0)
    sources = candidate.get("sources") or []
    semantic = float(candidate.get("semantic_score") or 0.0)
    chapter_evidence = candidate.get("chapter_evidence") or {}
    chapter_matches = int(chapter_evidence.get("matches") or 0)
    strong_narrative = score >= 75 and categories >= 2 and rare_count >= 3
    support = len(sources) >= 2 or chapter_matches >= 1 or semantic >= 0.56
    return bool(strong_narrative and support)

_IDENTITY_TEXT_FIELDS = (
    "original_name", "chinese_name", "english_name", "portuguese_name",
    "author", "official_platform", "publisher", "year", "status", "chapter_count",
)


def _clear_unsupported_identity(result: dict[str, Any], identification: dict[str, Any]) -> None:
    """Drop what the model claimed about a work the evidence did not support:
    its names and everything that only describes that work (author, platform,
    chapter/episode correspondence, reading links). Genres and tags stay — they
    describe the video's content, not which work it is."""
    for key in _IDENTITY_TEXT_FIELDS:
        identification[key] = ""
    identification["adaptations"] = []
    correspondence = result.get("correspondence")
    if isinstance(correspondence, dict):
        for key in ("approximate_chapter", "volume", "arc", "event"):
            correspondence[key] = ""
    where = result.get("where_to_read")
    if isinstance(where, dict):
        where["legal_alternatives"] = []


def apply_verification(
    *,
    result: dict[str, Any],
    research: dict[str, Any],
    chapter_matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    chapter_matches = chapter_matches or []
    candidates = research.get("candidates") or []
    top = candidates[0] if candidates else None
    profile = research.get("profile") or {}
    characters = profile.get("characters") or []
    identification = result.setdefault("identification", {})
    model_titles = [
        identification.get("original_name", ""), identification.get("chinese_name", ""),
        identification.get("english_name", ""), identification.get("portuguese_name", ""),
    ]
    character_title_detected = any(
        title and _same_as_character(str(title), characters) for title in model_titles
    )

    old_source_facts = list(result.get("source_supported_facts") or [])
    contextual = [
        item for item in old_source_facts
        if any(marker in str(item) for marker in HISTORICAL_GENERAL_MARKERS)
    ]
    verified_facts: list[str] = []
    official_urls: list[str] = []
    if top and (top.get("verified") or top.get("confirmed")):
        for evidence in top.get("evidence") or []:
            verified_facts.append(f"{top.get('title')}: {evidence}")
        for source in top.get("sources") or []:
            url = str(source.get("url") or "")
            if not url:
                continue
            verified_facts.append(
                f"Fonte: {source.get('page_title') or top.get('title')} — {url}"
            )
            if source.get("official"):
                official_urls.append(url)

    result["contextual_facts"] = unique_strings(contextual, limit=15)
    result["source_supported_facts"] = unique_strings(verified_facts, limit=24)
    title_guard = {
        "character_name_detected_as_title": character_title_detected,
        "action": "none",
    }

    evidence_identified = is_identified_by_evidence(top)

    if top and (top.get("confirmed") or evidence_identified):
        title = str(top.get("title") or "").strip()
        identification["original_name"] = title
        if HAN_RE.search(title):
            identification["chinese_name"] = title
        if top.get("author"):
            identification["author"] = top["author"]
        official_sources = [source for source in (top.get("sources") or []) if source.get("official")]
        if official_sources:
            identification["official_platform"] = (
                official_sources[0].get("platform") or official_sources[0].get("domain") or ""
            )
        else:
            identification["official_platform"] = ""
        result["identified"] = True
        result["confidence"] = min(100, max(
            int(result.get("confidence") or 0), int(top.get("score") or 0),
            85 if evidence_identified else 0,
        ))
        title_guard["action"] = (
            "Obra identificada por evidência narrativa forte; fonte oficial não é obrigatória."
        )
    elif top and top.get("verified"):
        if character_title_detected:
            _clear_unsupported_identity(result, identification)
        result["identified"] = False
        result["confidence"] = min(79, max(
            int(result.get("confidence") or 0), int(top.get("score") or 0)
        ))
        title_guard["action"] = (
            "Candidato provável, mas ainda sem evidência narrativa suficiente."
        )
    else:
        # Sem candidato verificado, nenhum título produzido pela IA é exibido
        # como identificação. Ele permanece apenas no JSON bruto, se necessário.
        _clear_unsupported_identity(result, identification)
        result["identified"] = False
        result["confidence"] = min(
            int(result.get("confidence") or 0),
            39 if character_title_detected else 49,
        )
        if character_title_detected:
            title_guard["action"] = "Nome de personagem removido do campo de título."
        elif top:
            title_guard["action"] = "Candidato insuficiente; título não promovido."
        else:
            title_guard["action"] = "Nenhum candidato passou pelo filtro mínimo."

    result["top_candidates"] = [_candidate_to_report(candidate) for candidate in candidates[:10]]
    where = result.setdefault("where_to_read", {})
    where["official"] = unique_strings(
        [*official_urls, *(where.get("official") or [])], limit=10
    ) if official_urls else []

    if chapter_matches:
        correspondence = result.setdefault("correspondence", {})
        numbers = sorted({
            item.get("chapter_number") for item in chapter_matches
            if isinstance(item.get("chapter_number"), int)
        })
        if numbers:
            correspondence["approximate_chapter"] = (
                f"Capítulo aproximado: {numbers[0]}" if len(numbers) == 1
                else "Correspondências entre capítulos " + ", ".join(map(str, numbers[:10]))
            )

    result["_verification"] = {
        "title_guard": title_guard,
        "top_candidate": top,
        "candidates": candidates[:10],
        "rejected_candidates": (research.get("rejected_candidates") or [])[:12],
        "pages_analyzed": research.get("pages_analyzed", 0),
        "pages_fetched": research.get("pages_fetched", 0),
        "fetch_methods": research.get("fetch_methods") or {},
        "semantic": research.get("semantic") or {},
        "chapter_matches": chapter_matches[:16],
    }
    return result


def build_candidate_refinement_queries(
    *,
    candidate: dict[str, Any],
    profile: dict[str, list[str]],
    maximum: int = 18,
) -> list[str]:
    title = str(candidate.get("title") or "").strip()
    if not title:
        return []
    terms: list[tuple[int, str]] = []
    for category in ("characters", "locations", "organizations", "phrases", "items", "chronology"):
        for value in profile.get(category) or []:
            strength = _term_strength(value)
            if strength >= 2:
                terms.append((strength, clean_entity(value)))
    terms.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
    selected = unique_strings((term for _, term in terms), limit=14)
    queries = [
        f'"{title}"', f'"{title}" 作者', f'"{title}" 章节目录',
        f'"{title}" site:fanqienovel.com', f'"{title}" site:qidian.com',
        f'"{title}" site:book.qq.com',
    ]
    for term in selected:
        queries.append(f'"{title}" "{term}"')
    return unique_strings(queries, limit=maximum)


def build_chapter_queries(
    *,
    candidate: dict[str, Any],
    profile: dict[str, list[str]],
    maximum: int = 10,
) -> list[str]:
    title = str(candidate.get("title") or "").strip()
    if not title:
        return []
    terms: list[tuple[int, str]] = []
    for category in ("phrases", "locations", "organizations", "items", "characters"):
        for value in profile.get(category) or []:
            strength = _term_strength(value)
            if strength >= 2:
                terms.append((strength, clean_entity(value)))
    terms.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
    queries = [f'"{title}" 章节目录']
    for _, term in terms[:12]:
        queries.append(f'"{title}" "{term}" 第 章')
    return unique_strings(queries, limit=maximum)


def _chinese_number(value: str) -> int | None:
    if value.isdigit():
        return int(value)
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    units = {"十": 10, "百": 100, "千": 1000}
    total = 0
    current = 0
    try:
        for char in value:
            if char in digits:
                current = digits[char]
            elif char in units:
                total += (current or 1) * units[char]
                current = 0
            else:
                return None
        return total + current
    except Exception:
        return None


def _credible_chapter_reference(page: dict[str, Any]) -> tuple[int | None, str]:
    title = str(page.get("title") or "")
    description = str(page.get("description") or "")[:800]
    url = str(page.get("canonical_url") or page.get("url") or "")

    index_markers = (
        "全文免费阅读", "章节目录", "最新章节", "小说首页",
        "全部章节", "chapter list", "table of contents",
    )
    for source, value in (("page_title", title), ("description", description)):
        if source == "description" and any(marker in title.casefold() for marker in index_markers):
            continue
        for match in CHAPTER_RE.finditer(value):
            raw = match.group(1) or match.group(2)
            number = _chinese_number(raw) if raw else None
            if number is not None and number > 0:
                return number, source

    # Números soltos em URLs de páginas de índice não são capítulos. A URL
    # precisa conter um marcador explícito de capítulo.
    url_match = re.search(
        r"(?:chapter|chap|chapterid|chapter_id)[/_=-]?(\d{1,5})(?:\D|$)",
        url,
        flags=re.I,
    )
    if url_match:
        return int(url_match.group(1)), "chapter_url"
    return None, ""


def extract_chapter_matches(
    *,
    candidate: dict[str, Any],
    pages: list[dict[str, Any]],
    profile: dict[str, list[str]],
) -> list[dict[str, Any]]:
    title_key = normalize_key(str(candidate.get("title") or ""))
    terms = unique_strings(
        [
            *(profile.get("phrases") or []),
            *(profile.get("locations") or []),
            *(profile.get("organizations") or []),
            *(profile.get("items") or []),
            *(profile.get("characters") or []),
        ],
        limit=80,
    )
    matches: list[dict[str, Any]] = []
    for page in pages:
        text = "\n".join(
            [
                str(page.get("title") or ""),
                str(page.get("description") or ""),
                str(page.get("text") or "")[:60000],
            ]
        )
        text_key = normalize_key(text)
        if title_key and title_key not in text_key:
            continue

        chapter_number, number_source = _credible_chapter_reference(page)
        if chapter_number is None:
            # Uma página de índice pode citar dezenas ou centenas de capítulos.
            # Sem número no cabeçalho/URL, ela não serve para localizar o vídeo.
            continue

        matched_terms = [
            term
            for term in terms
            if _term_strength(term) >= 2 and _contains(text_key, term)
        ]
        rare = unique_strings(matched_terms, limit=15)
        if not rare:
            continue

        score = min(sum(_term_strength(term) * 4 for term in rare), 70)
        score += 10 if page.get("official_domain") else 0
        score += 15
        matches.append(
            {
                "chapter_number": chapter_number,
                "chapter_number_source": number_source,
                "page_title": str(page.get("title") or ""),
                "url": str(page.get("canonical_url") or page.get("url") or ""),
                "score": min(score, 100),
                "matched_terms": rare,
                "official": bool(page.get("official_domain")),
                "fetch_method": page.get("fetch_method"),
            }
        )

    matches.sort(key=lambda item: int(item.get("score") or 0), reverse=True)
    seen: set[tuple[Any, str]] = set()
    output: list[dict[str, Any]] = []
    for item in matches:
        key = (item.get("chapter_number"), item.get("url", ""))
        if key in seen:
            continue
        seen.add(key)
        output.append(item)
        if len(output) >= 16:
            break
    return output


def apply_chapter_evidence_boost(
    *,
    research: dict[str, Any],
    chapter_matches: list[dict[str, Any]],
    verified_score: int = 58,
    confirmed_score: int = 78,
) -> dict[str, Any]:
    candidates = research.get("candidates") or []
    if not candidates or not chapter_matches:
        return refresh_candidate_flags(
            research, verified_score=verified_score, confirmed_score=confirmed_score
        )
    top = candidates[0]
    valid = [item for item in chapter_matches if int(item.get("score") or 0) >= 28]
    if not valid:
        return research
    domains = unique_strings(
        ((urlparse(str(item.get("url") or "")).hostname or "").removeprefix("www.") for item in valid),
        limit=20,
    )
    numbers = sorted({
        item.get("chapter_number") for item in valid
        if isinstance(item.get("chapter_number"), int)
    })
    rare_terms = unique_strings(
        (term for item in valid for term in (item.get("matched_terms") or []) if _term_strength(term) >= 2),
        limit=30,
    )
    boost = min(len(valid) * 4, 20) + min(len(domains) * 4, 12) + min(len(numbers) * 3, 12) + min(len(rare_terms) * 2, 20)
    top["score_before_chapters"] = int(top.get("score") or 0)
    top["score"] = min(100, top["score_before_chapters"] + boost)
    top["chapter_evidence"] = {
        "matches": len(valid), "domains": domains, "chapter_numbers": numbers,
        "rare_terms": rare_terms, "boost": boost,
    }
    top["rare_match_count"] = max(
        int(top.get("rare_match_count") or 0),
        len(rare_terms),
    )
    top["matched_categories"] = max(
        int(top.get("matched_categories") or 0),
        3 if len(rare_terms) >= 3 else 2,
    )
    top.setdefault("evidence", []).append(
        f"Capítulos: {len(valid)} páginas, termos raros: {', '.join(rare_terms[:8])}."
    )
    return refresh_candidate_flags(
        research, verified_score=verified_score, confirmed_score=confirmed_score
    )


def merge_candidate_research(
    researches: list[dict[str, Any]],
    *,
    verified_score: int = 58,
    confirmed_score: int = 78,
) -> dict[str, Any]:
    valid = [item for item in researches if isinstance(item, dict)]
    if not valid:
        return {
            "profile": {},
            "candidates": [],
            "rejected_candidates": [],
            "top_candidate": None,
            "refinement_candidates": [],
        }

    merged: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, Any]] = []
    profile: dict[str, list[str]] = {}

    for research in valid:
        for key, values in (research.get("profile") or {}).items():
            profile[key] = unique_strings(
                [*(profile.get(key) or []), *(values or [])],
                limit=80,
            )

        rejected.extend(research.get("rejected_candidates") or [])

        for candidate in research.get("candidates") or []:
            title = str(candidate.get("title") or "").strip()
            key = normalize_key(title)
            if not key:
                continue

            current = merged.get(key)
            if current is None:
                merged[key] = dict(candidate)
                continue

            # Keep the strongest numerical values from every pass.
            for field in (
                "score",
                "rare_match_count",
                "matched_categories",
                "semantic_score",
                "semantic_bonus",
                "query_support",
                "discovery_support",
                "verification_support",
                "literary_source_count",
                "candidate_identity_score",
            ):
                if float(candidate.get(field) or 0) > float(current.get(field) or 0):
                    current[field] = candidate.get(field)

            if candidate.get("author") and not current.get("author"):
                current["author"] = candidate.get("author")
            if candidate.get("platform") and not current.get("platform"):
                current["platform"] = candidate.get("platform")

            all_sources = [
                *(
                    source
                    for source in (current.get("sources") or [])
                    if isinstance(source, dict)
                ),
                *(
                    source
                    for source in (candidate.get("sources") or [])
                    if isinstance(source, dict)
                ),
            ]
            by_url: dict[str, dict[str, Any]] = {}
            for source in all_sources:
                if not isinstance(source, dict):
                    continue
                url = str(source.get("url") or "")
                if url:
                    by_url[url] = source
            current["sources"] = list(by_url.values())[:30]

            current["evidence"] = unique_strings(
                [
                    *(current.get("evidence") or []),
                    *(candidate.get("evidence") or []),
                ],
                limit=30,
            )
            current["rare_matches"] = unique_strings(
                [
                    *(current.get("rare_matches") or []),
                    *(candidate.get("rare_matches") or []),
                ],
                limit=40,
            )

            merged_matches = dict(current.get("matches") or {})
            for category, values in (candidate.get("matches") or {}).items():
                merged_matches[category] = unique_strings(
                    [
                        *(merged_matches.get(category) or []),
                        *(values or []),
                    ],
                    limit=20,
                )
            current["matches"] = merged_matches

    result = {
        "profile": profile,
        "candidates": list(merged.values()),
        "rejected_candidates": rejected[:30],
        "pages_analyzed": max(
            int(item.get("pages_analyzed") or 0) for item in valid
        ),
        "pages_fetched": max(
            int(item.get("pages_fetched") or 0) for item in valid
        ),
        "fetch_methods": next(
            (
                item.get("fetch_methods")
                for item in reversed(valid)
                if item.get("fetch_methods")
            ),
            {},
        ),
        "semantic": next(
            (
                item.get("semantic")
                for item in reversed(valid)
                if item.get("semantic")
            ),
            {},
        ),
    }
    return refresh_candidate_flags(
        result,
        verified_score=verified_score,
        confirmed_score=confirmed_score,
    )
