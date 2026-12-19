from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

from novelfinder.services.tor_network import detect_tor_proxy, normalize_tor_proxy, tor_requests_proxies
from novelfinder.services.onion_research import (
    OnionIndex,
    is_onion_url,
    is_valid_v3_onion_url,
    search_ahmia,
)
from novelfinder.services.research_cache import (
    cache_path,
    read_json_cache,
    write_json_cache,
)
from novelfinder.utils import unique_strings


ProgressCallback = Callable[[str, float], None]
SEARCH_PROVIDER_CACHE_VERSION = policy_site_value('legacy.novelfinder.services.search_providers.SEARCH_PROVIDER_CACHE_VERSION.L31', 'site_63256cc3e12ec3bb407034d2')
_HTTP_LOCAL = threading.local()


def _http_session() -> requests.Session:
    session = getattr(_HTTP_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(
            pool_connections=16,
            pool_maxsize=16,
            max_retries=0,
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        _HTTP_LOCAL.session = session
    return session


def _safe_url(value: object) -> str:
    url = str(value or "").strip()
    return url if url.startswith(("http://", "https://")) else ""


def parse_searxng_results(
    data: dict[str, Any],
    *,
    query: str,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        output.append(
            {
                "query": query,
                "provider": "searxng",
                "title": str(item.get("title") or ""),
                "url": url,
                "snippet": str(item.get("content") or "")[:1400],
                "engine": str(item.get("engine") or ""),
                "score": item.get("score"),
            }
        )
    return output


def search_searxng(
    *,
    endpoint: str,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_searxng.timeout.L86', 'site_9fdc839e53531be7adf32eda'),
) -> list[dict[str, Any]]:
    base = endpoint.strip().rstrip("/")
    if not base:
        return []
    url = base if base.endswith("/search") else base + "/search"
    response = _http_session().get(
        url,
        params={
            "q": query,
            "format": "json",
            "language": "zh-CN",
            "categories": "general",
            "safesearch": 0,
        },
        headers={"Accept": "application/json"},
        timeout=timeout,
    )
    response.raise_for_status()
    return parse_searxng_results(response.json(), query=query)[:count]


def parse_brave_results(
    data: dict[str, Any],
    *,
    query: str,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    web = data.get("web") or {}
    for item in web.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        snippets = unique_strings(
            [
                item.get("description") or "",
                *(item.get("extra_snippets") or []),
            ],
            limit=6,
        )
        output.append(
            {
                "query": query,
                "provider": "brave",
                "title": str(item.get("title") or ""),
                "url": url,
                "snippet": "\n".join(snippets)[:3200],
                "age": str(item.get("age") or ""),
            }
        )
    return output


def search_brave(
    *,
    api_key: str,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_brave.timeout.L146', 'site_5cd53a13f92e93e9bb5dae3a'),
) -> list[dict[str, Any]]:
    if not api_key.strip():
        return []
    response = _http_session().get(
        "https://api.search.brave.com/res/v1/web/search",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key.strip(),
        },
        params={
            "q": query,
            "count": max(1, min(count, 20)),
            "country": "cn",
            "search_lang": "zh-hans",
            "safesearch": "off",
            "spellcheck": "1",
            "extra_snippets": "true",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    return parse_brave_results(response.json(), query=query)[:count]


def search_ddgs(
    *,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_ddgs.timeout.L175', 'site_94bda72b7b64ee059ba03b37'),
) -> list[dict[str, Any]]:
    try:
        from ddgs import DDGS
    except ImportError as exc:
        raise RuntimeError(
            "Biblioteca DDGS ausente. Execute ATUALIZAR_V08.bat."
        ) from exc

    output: list[dict[str, Any]] = []
    errors: list[str] = []
    for region in ("cn-zh", "wt-wt"):
        try:
            with DDGS(timeout=timeout) as client:
                values = client.text(
                    query,
                    region=region,
                    safesearch="off",
                    max_results=count,
                )
                for item in values or []:
                    if not isinstance(item, dict):
                        continue
                    url = _safe_url(item.get("href") or item.get("url"))
                    if not url:
                        continue
                    output.append(
                        {
                            "query": query,
                            "provider": "ddgs",
                            "region": region,
                            "title": str(item.get("title") or ""),
                            "url": url,
                            "snippet": str(
                                item.get("body")
                                or item.get("description")
                                or ""
                            )[:1400],
                        }
                    )
            if output:
                break
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{region}: {exc}")
    if not output and errors:
        raise RuntimeError(" | ".join(errors))
    return output[:count]


def _duckduckgo_result_url(href: str) -> str:
    clean = str(href or "").strip()
    if not clean:
        return ""
    if clean.startswith("//"):
        clean = "https:" + clean
    if clean.startswith("/l/") or "duckduckgo.com/l/" in clean:
        try:
            parsed = urlparse(clean if "://" in clean else "https://duckduckgo.com" + clean)
            value = (parse_qs(parsed.query).get("uddg") or [""])[0]
            if value:
                clean = unquote(value)
        except Exception:
            pass
    return _safe_url(clean)


def search_duckduckgo_tor(
    *,
    query: str,
    count: int,
    tor_proxy_url: str = "",
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_duckduckgo_tor.timeout.L246', 'site_0f470bddfad8aa77572b5e0a'),
) -> list[dict[str, Any]]:
    if str(tor_proxy_url or "").strip():
        proxy_url = normalize_tor_proxy(tor_proxy_url)
    else:
        status = detect_tor_proxy("")
        if not status.available:
            raise RuntimeError(
                "Tor não está disponível. Abra o Tor Browser ou inicie um serviço "
                "Tor local (portas usuais 9150/9050)."
            )
        proxy_url = status.proxy_url
    response = requests.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query, "kl": "cn-zh"},
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
        },
        proxies=tor_requests_proxies(proxy_url),
        timeout=max(timeout, 20),
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")
    output: list[dict[str, Any]] = []
    for result in soup.select(".result"):
        anchor = result.select_one("a.result__a")
        if anchor is None:
            continue
        url = _duckduckgo_result_url(str(anchor.get("href") or ""))
        if not url:
            continue
        snippet_node = result.select_one(".result__snippet")
        output.append(
            {
                "query": query,
                "provider": "duckduckgo_tor",
                "network": "tor",
                "title": anchor.get_text(" ", strip=True),
                "url": url,
                "snippet": (
                    snippet_node.get_text(" ", strip=True) if snippet_node else ""
                )[:1400],
                "tor_proxy": proxy_url,
            }
        )
        if len(output) >= count:
            break
    return output


def parse_tavily_results(
    data: dict[str, Any],
    *,
    query: str,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        output.append({
            "query": query,
            "provider": "tavily",
            "title": str(item.get("title") or ""),
            "url": url,
            "snippet": str(item.get("content") or item.get("raw_content") or "")[:1800],
            "score": item.get("score"),
        })
    return output


def search_tavily(
    *,
    api_key: str,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_tavily.timeout.L328', 'site_b5ba7838350323c69373189c'),
) -> list[dict[str, Any]]:
    if not api_key.strip():
        return []
    response = _http_session().post(
        "https://api.tavily.com/search",
        json={
            "api_key": api_key.strip(),
            "query": query,
            "topic": "general",
            "search_depth": "advanced",
            "max_results": max(1, min(int(count), 20)),
            "include_answer": False,
            "include_raw_content": False,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return parse_tavily_results(data if isinstance(data, dict) else {}, query=query)[:count]


def parse_exa_results(
    data: object,
    *,
    query: str,
) -> list[dict[str, Any]]:
    values = data.get("results") if isinstance(data, dict) else []
    output: list[dict[str, Any]] = []
    for item in values or []:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        highlights = item.get("highlights") or []
        highlight_text = " ".join(str(value) for value in highlights if value)
        output.append({
            "query": query,
            "provider": "exa",
            "title": str(item.get("title") or ""),
            "url": url,
            "snippet": str(
                item.get("summary")
                or item.get("text")
                or highlight_text
                or ""
            )[:1800],
            "score": item.get("score"),
        })
    return output


def search_exa(
    *,
    api_key: str,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_exa.timeout.L386', 'site_1e1787648dc44e846e2fa66d'),
) -> list[dict[str, Any]]:
    if not api_key.strip():
        return []
    response = _http_session().post(
        "https://api.exa.ai/search",
        headers={
            "x-api-key": api_key.strip(),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json={
            "query": query,
            "numResults": max(1, min(int(count), 20)),
            "contents": {"text": {"maxCharacters": 1800}},
        },
        timeout=timeout,
    )
    response.raise_for_status()
    try:
        data: object = response.json()
    except ValueError:
        data = {}
    return parse_exa_results(data, query=query)[:count]


def parse_jina_results(
    data: object,
    *,
    query: str,
) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        values = data.get("data") or data.get("results") or []
    elif isinstance(data, list):
        values = data
    else:
        values = []
    output: list[dict[str, Any]] = []
    for item in values:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url") or item.get("link"))
        if not url:
            continue
        output.append({
            "query": query,
            "provider": "jina",
            "title": str(item.get("title") or ""),
            "url": url,
            "snippet": str(
                item.get("description")
                or item.get("content")
                or item.get("text")
                or ""
            )[:1800],
        })
    return output


def search_jina(
    *,
    api_key: str,
    query: str,
    count: int,
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.search_jina.timeout.L450', 'site_cd377b8d5e3202c931316d1a'),
) -> list[dict[str, Any]]:
    if not api_key.strip():
        return []
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key.strip()}",
        "X-Retain-Images": "none",
    }
    response = _http_session().get(
        "https://s.jina.ai/",
        params={"q": query},
        headers=headers,
        timeout=timeout,
    )
    response.raise_for_status()
    try:
        data: object = response.json()
    except ValueError:
        data = {}
    return parse_jina_results(data, query=query)[:count]

def _canonical_url(url: str) -> str:
    try:
        parsed = urlparse(url)
    except Exception:
        return url
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    # Keep query parameters that identify a work/chapter. Dropping every query
    # string collapsed distinct reader pages into one URL in earlier releases.
    meaningful_names = {
        "id", "bookid", "book_id", "novelid", "novel_id", "workid", "work_id",
        "chapter", "chapterid", "chapter_id", "cid", "aid", "tid", "courseid",
        "knowledgeid", "articleid", "article_id",
    }
    kept = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        if key.casefold() in meaningful_names and value:
            kept.append((key.casefold(), value))
    if kept:
        kept.sort()
        return f"{host}{path}?{urlencode(kept)}"
    return f"{host}{path}"


def merge_search_results(
    results: list[dict[str, Any]],
    *,
    maximum: int | None = None,
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        if is_onion_url(url) and not is_valid_v3_onion_url(url):
            continue
        key = _canonical_url(url)
        try:
            provider_rank = policy_dynamic_value('dyn_d69802d9c58908ec147771de', max(1, int(item.get("provider_rank") or 100)))
        except (TypeError, ValueError):
            provider_rank = policy_site_value('legacy.novelfinder.services.search_providers.provider_rank.L514', 'site_b2ce7efdb73e286a16814d50')
        rrf_contribution = 1.0 / (60.0 + provider_rank)
        current = grouped.get(key)
        if current is None:
            current = dict(item)
            current["_rrf_score"] = rrf_contribution
            current["providers"] = unique_strings(
                [item.get("provider", "unknown")],
                limit=8,
            )
            current["queries"] = unique_strings(
                [item.get("query", "")],
                limit=8,
            )
            grouped[key] = current
            continue

        current["_rrf_score"] = float(
            current.get("_rrf_score") or 0.0
        ) + rrf_contribution

        current["providers"] = unique_strings(
            [
                *(current.get("providers") or []),
                item.get("provider", "unknown"),
            ],
            limit=8,
        )
        current["queries"] = unique_strings(
            [
                *(current.get("queries") or []),
                item.get("query", ""),
            ],
            limit=8,
        )
        if len(str(item.get("snippet") or "")) > len(
            str(current.get("snippet") or "")
        ):
            current["snippet"] = item.get("snippet")
        if len(str(item.get("title") or "")) > len(
            str(current.get("title") or "")
        ):
            current["title"] = item.get("title")

    output = list(grouped.values())
    for item in output:
        item["rank_fusion_score"] = round(
            float(item.pop("_rrf_score", 0.0)),
            8,
        )
    output.sort(
        key=lambda item: (
            float(item.get("rank_fusion_score") or 0.0),
            len(item.get("providers") or []),
            len(item.get("queries") or []),
            len(str(item.get("snippet") or "")),
        ),
        reverse=True,
    )
    return output[:maximum] if maximum else output


def provider_counts(results: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for item in results:
        providers = policy_dynamic_value('dyn_28820eb8888de6aa16fd61f7', item.get("providers") or [item.get("provider", "unknown")])
        for provider in providers:
            if provider:
                counts[str(provider)] += 1
    return dict(counts)


def _cached_provider_call(
    *,
    provider: str,
    query: str,
    count: int,
    timeout: int,
    searxng_url: str,
    brave_api_key: str,
    tavily_api_key: str,
    jina_api_key: str,
    exa_api_key: str,
    tor_proxy_url: str,
    onion_index_path: Path | None,
    cache_dir: Path | None,
    cache_ttl_seconds: float,
) -> tuple[list[dict[str, Any]], bool]:
    cache_file: Path | None = None
    if cache_dir is not None:
        cache_file = cache_path(
            cache_dir,
            "search",
            SEARCH_PROVIDER_CACHE_VERSION,
            provider,
            query,
            count,
            searxng_url if provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L611', 'site_3f5533e386ac4fece9d864f1') else "",
            tor_proxy_url if provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L612', 'site_2c36f01a12b43a545f0f6fdc') else "",
            str(onion_index_path or "") if provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L613', 'site_f658944a38a48220c83bd25c') else "",
        )
        cached = read_json_cache(
            cache_file,
            ttl_seconds=cache_ttl_seconds,
        )
        if isinstance(cached, list):
            cached_values = [
                dict(item) for item in cached if isinstance(item, dict)
            ]
            for rank, item in enumerate(cached_values, start=1):
                item["provider_rank"] = rank
            return cached_values, True

    if provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L627', 'site_883a995f3dc26a326b645674'):
        values = search_searxng(
            endpoint=searxng_url,
            query=query,
            count=count,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L634', 'site_5f6250a8fe28d2692299b3d4'):
        values = search_brave(
            api_key=brave_api_key,
            query=query,
            count=count,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L641', 'site_e4b65f4fa8a98afca577fff0'):
        values = search_tavily(
            api_key=tavily_api_key,
            query=query,
            count=count,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L648', 'site_b71a7bd96da04c33aecc2998'):
        values = search_jina(
            api_key=jina_api_key,
            query=query,
            count=count,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L655', 'site_8aaab1350e6de88b1384a948'):
        values = search_exa(
            api_key=exa_api_key,
            query=query,
            count=count,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L662', 'site_054cf45d7bef58cd7caac493'):
        values = search_duckduckgo_tor(
            query=query,
            count=count,
            tor_proxy_url=tor_proxy_url,
            timeout=timeout,
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L669', 'site_860e0a55a4741d1bf212914a'):
        values = search_ahmia(query=query, count=count, timeout=timeout)
        if onion_index_path is not None:
            index = OnionIndex(onion_index_path)
            for item in values:
                index.upsert(
                    url=str(item.get("url") or ""),
                    title=str(item.get("title") or ""),
                    snippet=str(item.get("snippet") or ""),
                    source="ahmia",
                    query=query,
                )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L681', 'site_586b28d04dae5e451859d981'):
        values = (
            OnionIndex(onion_index_path).search(query, limit=count)
            if onion_index_path is not None
            else []
        )
    elif provider == policy_site_value('legacy.novelfinder.services.search_providers.provider.L687', 'site_96b239e36ae8e6eb851967e6'):
        values = search_ddgs(
            query=query,
            count=count,
            timeout=timeout,
        )
    else:
        values = []

    values = [dict(item) for item in values if isinstance(item, dict)]
    for rank, item in enumerate(values, start=1):
        item["provider_rank"] = rank

    if cache_file is not None:
        write_json_cache(cache_file, values)
    return values, False


def _enough_results_for_early_stop(
    merged: list[dict[str, Any]],
    *,
    active_providers: int,
    results_per_query: int,
    wave_size: int,
) -> bool:
    if not merged:
        return False
    productive_providers = policy_dynamic_value('dyn_50556c024ca7a62ab8e3ff56', len(
        [count for count in provider_counts(merged).values() if count > 0]
    ))
    required_productive = min(2, max(1, active_providers))
    if productive_providers < policy_dynamic_value('dyn_b9e8ba260646ece083a3a623', required_productive):
        return False
    consensus = sum(
        1
        for item in merged
        if len(item.get("providers") or []) >= 2
    )
    if active_providers >= policy_site_value('legacy.novelfinder.services.search_providers.active_providers.L725', 'site_f776565c87138a9b967f851d') and consensus >= 3 and len(merged) >= 12:
        return True
    floor = max(18, min(36, wave_size * max(2, results_per_query // 2)))
    if active_providers == policy_site_value('legacy.novelfinder.services.search_providers.active_providers.L728', 'site_5c52f77fa351782947ed63df'):
        return len(merged) >= floor
    domains = {
        (urlparse(str(item.get("url") or "")).hostname or "").casefold()
        for item in merged
        if item.get("url")
    }
    domains.discard("")
    return (
        productive_providers >= policy_site_value('legacy.novelfinder.services.search_providers.productive_providers.L737', 'site_6c4da713d3e375c0f259444e')
        and len(domains) >= min(8, max(4, floor // 4))
        and len(merged) >= floor
    )


def multi_provider_search(
    *,
    queries: list[str],
    results_per_query: int,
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
    timeout: int = policy_site_value('legacy.novelfinder.services.search_providers.multi_provider_search.timeout.L761', 'site_84bfa948cbc31c229dba2717'),
    progress: ProgressCallback | None = None,
    workers: int = policy_site_value('legacy.novelfinder.services.search_providers.multi_provider_search.workers.L763', 'site_e5216245f588547d24a28c0f'),
    adaptive: bool = True,
    wave_size: int = 6,
    cache_dir: Path | None = None,
    cache_ttl_hours: float = 168.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    started = time.monotonic()
    clean_queries = unique_strings(queries, limit=max(1, len(queries)))
    active_providers: list[str] = policy_site_value('legacy.novelfinder.services.search_providers.active_providers.L771', 'site_1ff108f300fd9b35e2f30d87')
    tor_preflight_error = ""
    effective_tor_proxy = str(tor_proxy_url or "").strip()
    if use_duckduckgo_tor:
        tor_status = detect_tor_proxy(effective_tor_proxy)
        if tor_status.available:
            effective_tor_proxy = tor_status.proxy_url
        else:
            tor_preflight_error = (
                tor_status.error
                or "Tor local indisponível nas portas 9150/9050."
            )
    if searxng_url.strip():
        active_providers.append("searxng")
    if brave_api_key.strip():
        active_providers.append("brave")
    if use_tavily and tavily_api_key.strip():
        active_providers.append("tavily")
    if use_jina_search and jina_api_key.strip():
        active_providers.append("jina")
    if use_exa and exa_api_key.strip():
        active_providers.append("exa")
    if use_ddgs:
        active_providers.append("ddgs")
    if use_duckduckgo_tor and not tor_preflight_error:
        active_providers.append("duckduckgo_tor")
    if use_ahmia:
        active_providers.append("ahmia")
    if use_onion_index and onion_index_path is not None:
        active_providers.append("onion_index")

    if not clean_queries or not active_providers:
        return [], {
            "providers": {},
            "errors": ({"duckduckgo_tor": [tor_preflight_error]} if tor_preflight_error else {}),
            "queries": len(clean_queries),
            "executed_queries": 0,
            "raw_results": 0,
            "merged_results": 0,
            "cache_hits": 0,
            "stopped_early": False,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    provider_errors: dict[str, list[str]] = policy_dynamic_value('dyn_db76f4b66722c57f2a25c59b', {
        provider: [] for provider in active_providers
    })
    if tor_preflight_error:
        provider_errors["duckduckgo_tor"] = policy_dynamic_value('dyn_41790b3023168dec69b6e89a', [tor_preflight_error])
    all_results: list[dict[str, Any]] = []
    cache_hits = 0
    executed_queries = 0
    stopped_early = False
    worker_count = policy_dynamic_value('dyn_2bbdeca5d54346363922b1e6', max(1, min(int(workers), 24)))
    wave = max(1, int(wave_size))
    ttl_seconds = max(0.0, float(cache_ttl_hours) * 3600.0)

    provider_limits = policy_dynamic_value('dyn_78c0fe07153504204114f1df', {
        "searxng": threading.BoundedSemaphore(min(worker_count, 6)),
        "brave": threading.BoundedSemaphore(min(worker_count, 3)),
        "tavily": threading.BoundedSemaphore(min(worker_count, 4)),
        "jina": threading.BoundedSemaphore(min(worker_count, 4)),
        "exa": threading.BoundedSemaphore(min(worker_count, 4)),
        "ddgs": threading.BoundedSemaphore(min(worker_count, 4)),
        "duckduckgo_tor": threading.BoundedSemaphore(min(worker_count, 2)),
        "ahmia": threading.BoundedSemaphore(min(worker_count, 2)),
        "onion_index": threading.BoundedSemaphore(min(worker_count, 2)),
    })

    def task(provider: str, query: str):
        semaphore = provider_limits[provider]
        with semaphore:
            return _cached_provider_call(
                provider=provider,
                query=query,
                count=results_per_query,
                timeout=timeout,
                searxng_url=searxng_url,
                brave_api_key=brave_api_key,
                tavily_api_key=tavily_api_key,
                jina_api_key=jina_api_key,
                exa_api_key=exa_api_key,
                tor_proxy_url=effective_tor_proxy,
                onion_index_path=onion_index_path,
                cache_dir=cache_dir,
                cache_ttl_seconds=ttl_seconds,
            )

    for offset in range(0, len(clean_queries), wave):
        batch = clean_queries[offset : offset + wave]
        if not batch:
            break
        executed_queries += len(batch)
        futures: dict[Any, tuple[str, str]] = {}
        with ThreadPoolExecutor(
            max_workers=worker_count,
            thread_name_prefix="nf-search",
        ) as executor:
            for query in batch:
                for provider in active_providers:
                    futures[executor.submit(task, provider, query)] = (
                        provider,
                        query,
                    )

            completed = 0
            for future in as_completed(futures):
                provider, _query = futures[future]
                completed += 1
                try:
                    values, cached = future.result()
                    all_results.extend(values)
                    if cached:
                        cache_hits += 1
                except Exception as exc:  # noqa: BLE001
                    provider_errors[provider].append(str(exc)[:500])
                if progress:
                    done_tasks = offset * len(active_providers) + completed
                    total_tasks = len(clean_queries) * len(active_providers)
                    progress(
                        (
                            "Pesquisa Turbo: "
                            f"{min(done_tasks, total_tasks)}/{total_tasks} tarefas"
                        ),
                        0.72
                        + min(done_tasks / max(total_tasks, 1), 1.0) * 0.10,
                    )

        merged_now = merge_search_results(all_results)
        if (
            adaptive
            and offset + len(batch) < len(clean_queries)
            and _enough_results_for_early_stop(
                merged_now,
                active_providers=len(active_providers),
                results_per_query=results_per_query,
                wave_size=len(batch),
            )
        ):
            stopped_early = True
            break

    merged = merge_search_results(all_results)
    diagnostics = {
        "providers": provider_counts(merged),
        "errors": {
            key: unique_strings(values, limit=5)
            for key, values in provider_errors.items()
            if values
        },
        "queries": len(clean_queries),
        "executed_queries": executed_queries,
        "raw_results": len(all_results),
        "merged_results": len(merged),
        "active_providers": active_providers,
        "workers": worker_count,
        "wave_size": wave,
        "adaptive": bool(adaptive),
        "stopped_early": stopped_early,
        "cache_hits": cache_hits,
        "tor_search_enabled": bool(use_duckduckgo_tor),
        "ahmia_enabled": bool(use_ahmia),
        "onion_index_enabled": bool(use_onion_index and onion_index_path is not None),
        "onion_index_path": str(onion_index_path or ""),
        "tor_proxy_url": (effective_tor_proxy if use_duckduckgo_tor and not tor_preflight_error else ""),
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    return merged, diagnostics
