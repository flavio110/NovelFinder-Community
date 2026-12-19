from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import re
from collections import Counter
import os
from pathlib import Path
from typing import Any, Callable, Iterable

from novelfinder.services.chinese import (
    clean_chinese_entity,
    expand_chinese_variants,
)
from novelfinder.services.search_providers import multi_provider_search
from novelfinder.utils import unique_strings


ProgressCallback = Callable[[str, float], None]
SEARCH_ENGINE_VERSION = "0.9.11.4-continuous-r1"
HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,80}")
TIMESTAMP_RE = re.compile(r"^\s*\[[0-9:]+\]\s*")
QUOTED_RE = re.compile(r'["“”「」『』《》]([^"“”「」『』《》]{2,50})["“”「」『』《》]')

# Generic terms that carry little identifying power by themselves.
STOP_TERMS = {
    "这个", "那个", "什么", "怎么", "现在", "自己", "他们", "我们",
    "你们", "因为", "所以", "然后", "就是", "可以", "没有", "已经",
    "还是", "一个", "不是", "不要", "知道", "时候", "视频", "完成",
    "现实", "母亲", "父亲", "奶奶", "将军", "朝廷", "家族", "军队",
    "男人", "女人", "孩子", "今天", "明天", "昨天", "这里", "那里",
    # Marcadores muito comuns em web novels históricas/militares. Eles podem
    # ajudar como contexto, mas não devem dominar o ranking de consultas.
    "边关", "邊關", "边疆", "邊疆", "军营", "軍營", "军屯", "軍屯",
    "县衙", "縣衙", "营田", "營田", "战争", "戰爭", "穿越", "重生",
}

ENTITY_SUFFIXES = (
    "县", "村", "寨", "城", "关", "府", "郡", "州", "镇", "山",
    "谷", "岛", "宗", "派", "门", "宫", "阁", "院", "军", "团",
    "营", "卫", "司", "帮", "盟", "会", "族", "国", "朝", "帝国",
    "王朝", "学院", "书院", "矿洞", "草原", "森林", "沙漠",
)

GENERIC_STORY_MARKERS = (
    "重生", "穿越", "前世", "转世", "系统", "修炼", "境界", "功法",
    "武技", "法术", "魔法", "异能", "末世", "战争", "征兵", "征丁",
    "造反", "谋反", "通敌", "叛国", "科举", "学院", "宗门", "家族",
    "皇帝", "王爷", "太子", "公主", "将军", "县令", "县尉", "军营",
)

NAME_PATTERNS = (
    re.compile(r"(?:我叫|名叫|名字叫|叫做)([\u3400-\u9fff]{2,4})"),
    re.compile(r"我([\u3400-\u9fff]{2,4})(?:在|是|要|来|去|从|被|把)"),
    re.compile(r"([\u3400-\u9fff]{2,4})(?:公子|少爷|姑娘|小姐|大人|将军|师兄|师姐)"),
)

LOW_VALUE_CLUES = {
    "item", "family", "organization", "organisation", "town", "mountain",
    "frontier", "village", "book", "novel", "chapter", "title", "finish", "finishes",
}

MODEL_QUERY_ANNOTATION_RE = re.compile(
    r"\s*\|\s*[A-Za-z][^\"”「」『』]{0,90}"
)
PSEUDO_TITLE_QUERY_RE = re.compile(
    r"^[\"“”「」『』]?(?:类似|類似|相似|同类|同類)[^\"“”「」『』]{2,50}"
    r"[\"“”「」『』]?(?:\s+(?:小说|小說|作者|章节目录|章節目錄))?$"
)


def sanitize_search_query(value: object) -> str:
    """Remove rótulos de prompt e consultas que descrevem, mas não identificam."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    text = MODEL_QUERY_ANNOTATION_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if PSEUDO_TITLE_QUERY_RE.fullmatch(text):
        return ""
    return text

def _clue_strength(value: object) -> int:
    text = clean_chinese_entity(value)
    if not text or text.casefold() in LOW_VALUE_CLUES or text in STOP_TERMS:
        return 0
    # The project identifies Chinese originals. Pure translated placeholders do
    # not have enough identity value for search fingerprints.
    if not re.search(r"[\u3400-\u9fff]", text):
        return 0
    if len(text) >= 8:
        return 6
    if len(text) >= 5:
        return 5
    if len(text) >= 3:
        return 4
    return 2

def _story_fingerprint_queries(
    *,
    names: list[str],
    locations: list[str],
    organizations: list[str],
    items: list[str],
    phrases: list[str],
    maximum: int,
) -> list[str]:
    names = [v for v in names if _clue_strength(v) >= 2]
    locations = [v for v in locations if _clue_strength(v) >= 2]
    organizations = [v for v in organizations if _clue_strength(v) >= 2]
    items = [v for v in items if _clue_strength(v) >= 3]
    phrases = [v for v in phrases if _clue_strength(v) >= 4]
    output: list[str] = []

    # Most discriminative: identity + unusual ability/item/location.
    for name in names[:6]:
        for item in items[:6]:
            output.append(f'"{name}" "{item}" 小说')
        for location in locations[:5]:
            output.append(f'"{name}" "{location}" 原著')
        for org in organizations[:4]:
            output.append(f'"{name}" "{org}" 小说')
    for item in items[:8]:
        for location in locations[:6]:
            output.append(f'"{item}" "{location}" 小说')
        for org in organizations[:5]:
            output.append(f'"{item}" "{org}" 网文')
    # Three-clue fingerprints are slower but dramatically reduce ambiguous hits.
    for name in names[:4]:
        for item in items[:4]:
            for location in locations[:3]:
                output.append(f'"{name}" "{item}" "{location}" 小说')
    for phrase in phrases[:8]:
        compact = "".join(HAN_RE.findall(phrase))
        if 8 <= len(compact) <= 56:
            output.append(f'"{compact}" 小说 书名')
    return rank_queries(output, maximum=maximum)


def _character_names(analysis: dict[str, Any]) -> list[str]:
    output: list[str] = []
    for item in analysis.get("characters") or []:
        if isinstance(item, dict):
            values = [item.get("name"), *(item.get("aliases") or [])]
        else:
            values = [item]
        for value in values:
            cleaned = clean_chinese_entity(value)
            if cleaned:
                output.append(cleaned)
    return output


def _variants(value: object) -> list[str]:
    return expand_chinese_variants(value, maximum=24)


def _query_pairs(
    names: list[str],
    locations: list[str],
    organizations: list[str],
    phrases: list[str],
    maximum: int,
) -> list[str]:
    candidates: list[str] = []
    for name in names[:6]:
        for variant in _variants(name)[:8]:
            for location in locations[:4]:
                candidates.append(f'"{variant}" "{location}" 小说')
            for org in organizations[:4]:
                candidates.append(f'"{variant}" "{org}" 原著')

    for location in locations[:5]:
        for org in organizations[:5]:
            candidates.append(f'"{location}" "{org}" 小说')

    for phrase in phrases[:10]:
        compact = "".join(HAN_RE.findall(phrase))
        if 6 <= len(compact) <= 56:
            candidates.append(f'"{compact}" 小说')

    return unique_strings(candidates, limit=maximum)


def _query_score(query: str) -> float:
    text = str(query or "").strip()
    if not text:
        return -999.0
    han_terms = [clean_chinese_entity(v) for v in HAN_RE.findall(text)]
    han_terms = [v for v in han_terms if v]
    quoted = QUOTED_RE.findall(text)
    score = 0.0
    score += min(12.0, len(quoted) * 3.0)
    score += min(10.0, len(set(han_terms)) * 1.8)
    score += min(8.0, sum(min(len(term), 8) for term in han_terms) * 0.18)
    if len(set(han_terms)) >= 2:
        score += 5.0
    if len(set(han_terms)) >= 3:
        score += 4.0
    if any(term.endswith(ENTITY_SUFFIXES) for term in han_terms):
        score += 3.0
    marker_hits = sum(1 for marker in GENERIC_STORY_MARKERS if marker in text)
    # Marcadores de gênero como 穿越/重生 são comuns demais para receber grande
    # bônus. Só ajudam levemente quando há outras pistas na mesma consulta.
    if marker_hits and len(set(han_terms)) >= 2:
        score += min(1.0, marker_hits * 0.35)
    generic_hits = sum(1 for term in han_terms if term in STOP_TERMS)
    score -= generic_hits * 4.0
    if han_terms and generic_hits >= len(han_terms):
        score -= 8.0
    if len(text) > 120:
        score -= 3.0
    return score


def rank_queries(
    queries: Iterable[str],
    *,
    maximum: int | None = None,
) -> list[str]:
    unique = unique_strings(
        clean
        for item in queries
        if (clean := sanitize_search_query(item))
    )
    ranked = sorted(
        enumerate(unique),
        key=lambda pair: (_query_score(pair[1]), -pair[0]),
        reverse=True,
    )
    values = [query for _, query in ranked]
    return values[:maximum] if maximum else values


def _query_kind(query: str) -> str:
    if "site:" in query.casefold():
        return "site"
    quoted = QUOTED_RE.findall(query)
    longest_han = max(
        (len("".join(HAN_RE.findall(value))) for value in quoted),
        default=0,
    )
    if longest_han >= 12:
        return "exact_phrase"
    if len(quoted) >= 3:
        return "strict_fingerprint"
    if len(quoted) >= 2:
        return "balanced_fingerprint"
    return "relaxed"


def diversify_queries(
    queries: Iterable[str],
    *,
    maximum: int | None = None,
) -> list[str]:
    """Intercala consultas exatas, relaxadas e por plataforma.

    Motores diferentes respondem melhor a formatos diferentes. Manter apenas
    as consultas com maior pontuação costuma produzir várias buscas rigorosas
    demais e zero resultados úteis.
    """
    ranked = rank_queries(queries)
    buckets: dict[str, list[str]] = {
        "balanced_fingerprint": [],
        "exact_phrase": [],
        "relaxed": [],
        "site": [],
        "strict_fingerprint": [],
    }
    for query in ranked:
        buckets[_query_kind(query)].append(query)

    output: list[str] = []
    order = tuple(buckets)
    index = 0
    target = maximum if maximum is not None else len(ranked)
    while len(output) < target:
        progressed = False
        for name in order:
            values = buckets[name]
            if index >= len(values):
                continue
            output.append(values[index])
            progressed = True
            if len(output) >= target:
                break
        if not progressed:
            break
        index += 1
    return output


def build_queries(
    chunk_analyses: Iterable[dict[str, Any]],
    maximum: int = 24,
) -> list[str]:
    names: list[str] = []
    locations: list[str] = []
    organizations: list[str] = []
    phrases: list[str] = []
    items: list[str] = []
    direct: list[str] = []

    for analysis in chunk_analyses:
        direct.extend(str(item) for item in (analysis.get("search_queries") or []))
        names.extend(_character_names(analysis))
        locations.extend(
            clean_chinese_entity(item)
            for item in (analysis.get("locations") or [])
        )
        organizations.extend(
            clean_chinese_entity(item)
            for item in (analysis.get("organizations") or [])
        )
        phrases.extend(
            clean_chinese_entity(item)
            for item in (analysis.get("unique_phrases") or [])
        )
        items.extend(
            clean_chinese_entity(item)
            for item in (analysis.get("techniques_powers_items") or [])
        )

    names = unique_strings(names, limit=18)
    locations = unique_strings(locations, limit=18)
    organizations = unique_strings(organizations, limit=18)
    phrases = unique_strings(phrases, limit=14)
    items = unique_strings(items, limit=18)

    return diversify_queries(
        [
            *_story_fingerprint_queries(
                names=names,
                locations=locations,
                organizations=organizations,
                items=items,
                phrases=phrases,
                maximum=maximum * 2,
            ),
            *direct,
            *_query_pairs(
                names,
                locations,
                organizations,
                phrases,
                maximum=maximum * 2,
            ),
        ],
        maximum=maximum,
    )


def _suffix_terms(text: str) -> list[str]:
    counts: Counter[str] = Counter()
    for sequence in HAN_RE.findall(text):
        sequence = clean_chinese_entity(sequence)
        if not sequence:
            continue
        max_len = min(8, len(sequence))
        for end in range(2, len(sequence) + 1):
            for size in range(2, max_len + 1):
                start = end - size
                if start < 0:
                    continue
                token = sequence[start:end]
                if token.endswith(ENTITY_SUFFIXES) and token not in STOP_TERMS:
                    counts[token] += 1 + min(size, 6)
    return [term for term, _ in counts.most_common(40)]


def _interesting_han_terms(text: str) -> list[str]:
    counts: Counter[str] = Counter()
    for term in _suffix_terms(text):
        counts[term] += 8

    for match in HAN_RE.findall(text):
        term = clean_chinese_entity(match)
        if not term or term in STOP_TERMS or len(term) > 20:
            continue
        if any(marker in term for marker in GENERIC_STORY_MARKERS):
            counts[term] += 6
        if term.endswith(ENTITY_SUFFIXES):
            counts[term] += 4
        if 2 <= len(term) <= 8:
            counts[term] += 1
    return [term for term, _ in counts.most_common(50)]


def _keyword_windows(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = TIMESTAMP_RE.sub("", raw).strip()
        if not line:
            continue
        compact = "".join(HAN_RE.findall(line))
        if not (8 <= len(compact) <= 90):
            continue
        entity_hits = sum(compact.count(suffix) for suffix in ENTITY_SUFFIXES)
        marker_hits = sum(1 for marker in GENERIC_STORY_MARKERS if marker in compact)
        if entity_hits >= 2 or marker_hits >= 1:
            lines.append(compact)
    return unique_strings(lines, limit=18)


def _dynamic_name_candidates(
    text: str,
    chunk_analyses: list[dict[str, Any]],
) -> list[str]:
    values: list[str] = []
    for analysis in chunk_analyses:
        values.extend(_character_names(analysis))
    for pattern in NAME_PATTERNS:
        values.extend(match.group(1) for match in pattern.finditer(text))
    cleaned = [
        clean_chinese_entity(value)
        for value in values
        if 2 <= len(clean_chinese_entity(value)) <= 6
    ]
    return unique_strings(cleaned, limit=20)


def _dynamic_clue_queries(
    *,
    names: list[str],
    terms: list[str],
    windows: list[str],
    maximum: int,
) -> list[str]:
    candidates: list[str] = []
    high_value = [term for term in terms if term not in STOP_TERMS][:18]
    for name in names[:8]:
        variants = _variants(name)[:6] or [name]
        for variant in variants:
            for term in high_value[:8]:
                if variant == term or variant in term:
                    continue
                candidates.append(f'"{variant}" "{term}" 小说')
    for index, left in enumerate(high_value[:10]):
        for right in high_value[index + 1 : index + 5]:
            if left == right or left in right or right in left:
                continue
            candidates.append(f'"{left}" "{right}" 小说')
    for window in windows[:10]:
        candidates.append(f'"{window[:56]}"')
    return diversify_queries(candidates, maximum=maximum)


def extract_local_chunk_evidence(
    text: str,
    *,
    maximum_queries: int = 12,
) -> dict[str, Any]:
    """Extrai pistas locais quando o modelo remoto não consegue analisar um bloco.

    O objetivo não é substituir o modelo, e sim impedir que um bloco degradado
    vire uma lista vazia. A extração usa apenas o próprio texto e mantém o
    resultado conservador.
    """
    raw = str(text or "")
    terms = _interesting_han_terms(raw)
    windows = _keyword_windows(raw)
    names = _dynamic_name_candidates(raw, [])
    locations = [
        term for term in terms
        if term.endswith((
            "县", "村", "寨", "城", "关", "府", "郡", "州", "镇", "山",
            "谷", "岛", "矿洞", "草原",
        )) and term not in STOP_TERMS
    ]
    organizations = [
        term for term in terms
        if term.endswith((
            "军", "团", "营", "卫", "司", "帮", "盟", "会", "宗", "派",
            "门", "宫", "阁", "院", "族",
        )) and term not in STOP_TERMS
    ]
    high_value_terms = [
        term for term in terms
        if term not in STOP_TERMS
        and term not in locations
        and term not in organizations
        and len(term) >= 3
    ]
    queries = _dynamic_clue_queries(
        names=names,
        terms=[*locations, *organizations, *high_value_terms],
        windows=windows,
        maximum=maximum_queries,
    )
    return {
        "observed_facts": windows[:8],
        "characters": names[:8],
        "relationships": [],
        "locations": unique_strings(locations, limit=10),
        "organizations": unique_strings(organizations, limit=10),
        "techniques_powers_items": unique_strings(high_value_terms, limit=10),
        "systems": [],
        "chronology": [],
        "unique_phrases": windows[:10],
        "languages_detected": ["zh-CN"] if HAN_RE.search(raw) else [],
        "search_queries": queries[:maximum_queries],
    }


def build_local_fallback_queries(
    *,
    transcript: str,
    ocr_records: list[dict[str, Any]],
    chunk_analyses: list[dict[str, Any]],
    maximum: int = 32,
) -> list[str]:
    candidates = build_queries(chunk_analyses, maximum=maximum)
    ocr_text = "\n".join(
        "\n".join(
            [
                str(item.get("text") or ""),
                str(item.get("easyocr_text") or ""),
                str(item.get("paddleocr_text") or ""),
                *[str(value) for value in (item.get("alternatives") or [])],
            ]
        )
        for item in ocr_records
        if isinstance(item, dict)
    )
    combined = transcript + "\n" + ocr_text
    terms = _interesting_han_terms(combined)
    windows = _keyword_windows(combined)
    names = _dynamic_name_candidates(combined, chunk_analyses)

    places = [
        term for term in terms
        if term.endswith(("县", "村", "寨", "城", "关", "府", "郡", "州", "镇", "山", "谷", "岛", "矿洞", "草原"))
    ]
    orgs = [
        term for term in terms
        if term.endswith(("军", "团", "营", "卫", "司", "帮", "盟", "会", "宗", "派", "门", "宫", "阁", "院", "族"))
    ]

    candidates.extend(
        _query_pairs(names, places, orgs, windows, maximum=maximum * 2)
    )
    candidates.extend(
        _dynamic_clue_queries(
            names=names,
            terms=terms,
            windows=windows,
            maximum=maximum * 2,
        )
    )
    return diversify_queries(candidates, maximum=maximum)


def build_queries_from_final_result(
    result: dict[str, Any],
    maximum: int = 28,
) -> list[str]:
    entities = result.get("entities") or {}
    names = [
        clean_chinese_entity(item)
        for item in (entities.get("characters") or [])
    ]
    locations = [
        clean_chinese_entity(item)
        for item in (entities.get("locations") or [])
    ]
    organizations = [
        clean_chinese_entity(item)
        for item in (entities.get("organizations") or [])
    ]
    phrases = [
        clean_chinese_entity(item)
        for item in (result.get("observed_evidence") or [])
    ]
    items = [
        clean_chinese_entity(item)
        for item in (entities.get("techniques_powers_items") or [])
    ]
    names_u = unique_strings(names, 12)
    locations_u = unique_strings(locations, 12)
    organizations_u = unique_strings(organizations, 12)
    phrases_u = unique_strings(phrases, 8)
    items_u = unique_strings(items, 12)
    return diversify_queries(
        [
            *_story_fingerprint_queries(
                names=names_u, locations=locations_u, organizations=organizations_u,
                items=items_u, phrases=phrases_u, maximum=maximum * 2,
            ),
            *_query_pairs(
                names_u, locations_u, organizations_u, phrases_u, maximum * 2,
            ),
        ],
        maximum=maximum,
    )



SEARCH_PLATFORM_DOMAINS = (
    "qidian.com",
    "fanqienovel.com",
    "book.qq.com",
    "zongheng.com",
    "17k.com",
    "jjwxc.net",
)


def expand_research_queries(
    queries: Iterable[str],
    *,
    maximum: int = 60,
) -> list[str]:
    """Create broader + platform-targeted variants without trusting generic clues."""
    base = rank_queries(queries, maximum=max(12, maximum // 2))
    expanded: list[str] = list(base)
    for query in base[:14]:
        core = re.sub(r"\b(?:小说|原著|网文|书名|作者)\b", " ", query).strip()
        core = re.sub(r"\s+", " ", core)
        if not core:
            continue
        expanded.extend([
            f"{core} 小说 书名",
            f"{core} 原著 作者",
            f"{core} 网文",
        ])
        # Site-scoped probes are particularly useful when a generic engine
        # returns portal homepages instead of the actual book page.
        for domain in SEARCH_PLATFORM_DOMAINS[:4]:
            expanded.append(f"{core} site:{domain}")
    return diversify_queries(expanded, maximum=maximum)

def _rebalance_provider_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Interleave provider-heavy result sets instead of letting one API occupy the front."""
    if len(results) < 8:
        return results
    buckets: dict[str, list[dict[str, Any]]] = {}
    for item in results:
        providers = policy_dynamic_value('dyn_48bd2634f92851fe222aa938', item.get("providers") or [item.get("provider") or "unknown"])
        provider = policy_dynamic_value('dyn_74fd0e94016562f590633e94', str(next((p for p in providers if p), "unknown")))
        buckets.setdefault(provider, []).append(item)
    if len(buckets) <= 1:
        return results
    ordered_names = sorted(buckets, key=lambda key: len(buckets[key]), reverse=True)
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    index = 0
    while len(output) < len(results):
        progressed = False
        for name in ordered_names:
            bucket = buckets[name]
            if index >= len(bucket):
                continue
            item = bucket[index]
            url = str(item.get("url") or "")
            if url and url not in seen:
                seen.add(url)
                output.append(item)
            progressed = True
        if not progressed:
            break
        index += 1
    # Preserve any merged/multi-provider items skipped by primary-bucket dedupe.
    for item in results:
        url = str(item.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        output.append(item)
    return output


def web_search(
    queries: list[str],
    results_per_query: int = 5,
    progress: ProgressCallback | None = None,
    *,
    searxng_url: str = "",
    brave_api_key: str = "",
    tavily_api_key: str = "",
    jina_api_key: str = "",
    exa_api_key: str = "",
    use_ddgs: bool = True,
    use_tavily: bool = True,
    use_jina_search: bool = True,
    use_exa: bool = True,
    use_duckduckgo_tor: bool = False,
    tor_proxy_url: str = "",
    use_ahmia: bool = False,
    use_onion_index: bool = False,
    onion_index_path: Path | None = None,
    timeout: int = policy_site_value('legacy.novelfinder.services.search.web_search.timeout.L689', 'site_4d566188d51661123205547d'),
    turbo: bool = True,
    workers: int = policy_site_value('legacy.novelfinder.services.search.web_search.workers.L691', 'site_2877a150bfcf74d6752571c5'),
    adaptive: bool = True,
    wave_size: int = 6,
    cache_dir: Path | None = None,
    cache_ttl_hours: float = 168.0,
) -> list[dict[str, Any]]:
    if not searxng_url:
        searxng_url = str(os.getenv("SEARXNG_URL") or "http://127.0.0.1:8888").strip()
    if not exa_api_key:
        try:
            from novelfinder.services.api_credentials import load_api_credentials
            exa_api_key = str(load_api_credentials().get("EXA_API_KEY") or "")
        except Exception:
            exa_api_key = ""
    ranked_queries = diversify_queries(queries)
    results, diagnostics = multi_provider_search(
        queries=ranked_queries,
        results_per_query=results_per_query,
        searxng_url=searxng_url,
        brave_api_key=brave_api_key,
        tavily_api_key=tavily_api_key,
        jina_api_key=jina_api_key,
        exa_api_key=exa_api_key,
        use_ddgs=use_ddgs,
        use_tavily=use_tavily,
        use_jina_search=use_jina_search,
        use_exa=use_exa,
        use_duckduckgo_tor=use_duckduckgo_tor,
        tor_proxy_url=tor_proxy_url,
        use_ahmia=use_ahmia,
        use_onion_index=use_onion_index,
        onion_index_path=onion_index_path,
        timeout=timeout,
        progress=progress,
        workers=workers if turbo else 1,
        adaptive=adaptive if turbo else False,
        wave_size=wave_size if turbo else max(1, len(ranked_queries)),
        cache_dir=cache_dir,
        cache_ttl_hours=cache_ttl_hours,
    )
    results = _rebalance_provider_results(results)
    diagnostics["query_ranking"] = True
    diagnostics["story_fingerprint"] = True
    diagnostics["provider_rebalanced"] = True
    diagnostics["turbo"] = bool(turbo)
    for item in results:
        item.setdefault("search_diagnostics", diagnostics)
    return results
