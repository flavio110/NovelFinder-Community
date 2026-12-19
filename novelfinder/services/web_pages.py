from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import gzip
import hashlib
import json
import re
import subprocess
import sys
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup

from novelfinder.services.research_cache import read_json_cache, write_json_cache
from novelfinder.services.tor_network import detect_tor_proxy, tor_requests_proxies
from novelfinder.services.onion_research import (
    OnionIndex,
    is_onion_url,
    is_valid_v3_onion_url,
    normalize_onion_url,
)
from novelfinder.utils import unique_strings, write_json
from novelfinder.services.resource_evidence_resolver import (
    _validate_public_url,
    open_public_http_request,
)


ProgressCallback = Callable[[str, float], None]

_HTTP_LOCAL = threading.local()
_PLAYWRIGHT_SUBPROCESS_LIMIT = threading.BoundedSemaphore(1)
_PLAYWRIGHT_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="nf-playwright",
)
_PLAYWRIGHT_LOCAL = threading.local()
_PLAYWRIGHT_IDLE_SECONDS = 120.0
_JINA_READER_LIMIT = policy_dynamic_value('dyn_4385e22f74608bdab6a9a99e', threading.BoundedSemaphore(3))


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


def _cache_fresh(path: Path, ttl_hours: float) -> bool:
    if not path.is_file():
        return False
    if ttl_hours <= 0:
        return True
    try:
        return (time.time() - path.stat().st_mtime) <= ttl_hours * 3600.0
    except OSError:
        return False


KNOWN_BOOK_DOMAINS = {
    "fanqienovel.com": ("番茄小说", True),
    "qidian.com": ("起点中文网", True),
    "book.qq.com": ("QQ阅读", True),
    "zongheng.com": ("纵横中文网", True),
    "17k.com": ("17K小说网", True),
    "jjwxc.net": ("晋江文学城", True),
    "ciweimao.com": ("刺猬猫", True),
    "sfacg.com": ("SF轻小说", True),
    "xxsy.net": ("潇湘书院", True),
    "bilibili.com": ("哔哩哔哩", False),
    "novelupdates.com": ("NovelUpdates", False),
    "8novel.com": ("8Novel", False),
    "8xiaoshuo.com": ("八小说", False),
    "69shu.com": ("69书吧", False),
    "uukanshu.com": ("UU看书", False),
    "zhuxianwang.com": ("诛仙网", False),
    "biquge98.cc": ("笔趣阁", False),
    "shuben8.com": ("新书本网", False),
    "baidu.com": ("百度", False),
}


def domain_info(url: str) -> tuple[str, str, bool]:
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return "", "", False
    for domain, (platform, official) in KNOWN_BOOK_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return host, platform, official
    return host, host, False


def _priority(item: dict[str, Any]) -> tuple[int, int, int, int]:
    url = str(item.get("url") or "")
    _, _, official = domain_info(url)
    title = str(item.get("title") or "")
    providers = policy_dynamic_value('dyn_329f83a12ef6df6a9f24eeae', item.get("providers") or [item.get("provider")])
    markers = ("小说", "原著", "全文", "章节", "目录", "作者", "番茄", "起点")
    try:
        path = (urlparse(url).path or "").strip("/").casefold()
    except Exception:
        path = ""
    generic_path = (
        not path
        or "search" in path
        or "book-search" in path
        or path in {"book", "books", "novel", "novels"}
    )
    # Página específica > homepage/página de busca, mesmo quando o domínio é
    # oficial. Isso reduz candidatos aleatórios extraídos de vitrines genéricas.
    specificity = 0 if generic_path else 2
    return (
        specificity,
        3 if official else 2 if any(marker in title for marker in markers) else 1,
        len([value for value in providers if value]),
        len(str(item.get("snippet") or "")),
    )


def select_pages(
    search_results: list[dict[str, Any]],
    maximum: int,
) -> list[dict[str, Any]]:
    usable = [
        item
        for item in search_results
        if isinstance(item, dict)
        and str(item.get("url") or "").startswith(("http://", "https://"))
    ]
    usable.sort(key=_priority, reverse=True)
    seen: set[str] = set()
    output: list[dict[str, Any]] = []
    per_domain_limit = policy_dynamic_value('dyn_49b8e125d8485d9c0bb0133c', max(2, min(5, max(1, maximum // 5))))
    domain_counts: dict[str, int] = {}

    # Primeira passagem: diversidade de domínios. Um único portal não pode
    # ocupar as 20 páginas e contaminar todos os candidatos.
    deferred: list[dict[str, Any]] = []
    for item in usable:
        url = str(item["url"]).strip()
        if url in seen:
            continue
        host, _, _ = domain_info(url)
        if domain_counts.get(host, 0) >= per_domain_limit:
            deferred.append(item)
            continue
        seen.add(url)
        domain_counts[host] = domain_counts.get(host, 0) + 1
        output.append(item)
        if len(output) >= maximum:
            return output

    # Segunda passagem: complete a cota se não houver domínios suficientes.
    for item in deferred:
        url = str(item["url"]).strip()
        if url in seen:
            continue
        seen.add(url)
        output.append(item)
        if len(output) >= maximum:
            break
    return output


def _cache_path(cache_dir: Path, url: str) -> Path:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    bucket = cache_dir / "tor" if is_onion_url(url) else cache_dir
    bucket.mkdir(parents=True, exist_ok=True)
    return bucket / f"{digest}.json"


def _extract_document(
    *,
    url: str,
    query: str,
    search_title: str,
    search_snippet: str,
    html_text: str,
    status_code: int | None,
    fetch_method: str,
) -> dict[str, Any]:
    soup = BeautifulSoup(html_text, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "canvas", "form"]):
        tag.decompose()

    def meta(*names: str) -> str:
        for name in names:
            found = soup.find("meta", attrs={"property": name}) or soup.find(
                "meta", attrs={"name": name}
            )
            if found and found.get("content"):
                return str(found["content"]).strip()
        return ""

    title = (
        meta("og:title", "twitter:title")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
        or search_title
    )
    description = meta(
        "description", "og:description", "twitter:description"
    ) or search_snippet
    h1_values = unique_strings(
        (tag.get_text(" ", strip=True) for tag in soup.find_all("h1")[:8]),
        limit=8,
    )
    canonical = soup.find(
        "link", attrs={"rel": lambda value: value and "canonical" in value}
    )
    canonical_url = (
        str(canonical.get("href")).strip()
        if canonical and canonical.get("href")
        else url
    )

    raw_text = soup.get_text("\n", strip=True)
    lines = unique_strings(
        (
            re.sub(r"\s+", " ", line).strip()
            for line in raw_text.splitlines()
            if len(line.strip()) >= 2
        ),
        limit=1400,
    )
    text = "\n".join(lines)[:160000]
    onion_links: list[str] = []
    seen_onion: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        absolute = urljoin(url, str(anchor.get("href") or "").strip())
        if not is_valid_v3_onion_url(absolute):
            continue
        normalized = normalize_onion_url(absolute)
        if normalized and normalized not in seen_onion:
            seen_onion.add(normalized)
            onion_links.append(normalized)
            if len(onion_links) >= 80:
                break
    host, platform, official = domain_info(url)
    return {
        "url": url,
        "canonical_url": canonical_url,
        "domain": host,
        "platform": platform,
        "official_domain": official,
        "query": query,
        "search_title": search_title,
        "search_snippet": search_snippet,
        "title": title[:700],
        "description": description[:2400],
        "h1": h1_values,
        "text": text,
        "status_code": status_code,
        "fetch_ok": bool(text or title),
        "fetch_method": fetch_method,
        "content_chars": len(text),
        "onion_v3": bool(is_valid_v3_onion_url(url)),
        "onion_links": onion_links,
    }


def _adequate(page: dict[str, Any]) -> bool:
    text = str(page.get("text") or "")
    title = str(page.get("title") or "")
    return len(text) >= 900 and len(title) >= 2


def _requests_html(
    *,
    url: str,
    timeout: int,
    max_bytes: int,
    proxy_url: str = "",
) -> tuple[str, str, int]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/131 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
    }
    if proxy_url:
        # Tor path: the proxy resolves the name (.onion included), so the
        # pinned public transport cannot apply. Callers only reach this for
        # onion targets or already-validated public URLs.
        response = _http_session().get(
            url,
            headers=headers,
            timeout=timeout,
            allow_redirects=True,
            stream=True,
            proxies=tor_requests_proxies(proxy_url),
        )
        response.raise_for_status()
        content_type = policy_dynamic_value('dyn_daa6a670a5ffa13017b68d32', str(response.headers.get("Content-Type") or ""))
        if "html" not in content_type.casefold():
            raise ValueError(f"Conte?do n?o HTML: {content_type or 'desconhecido'}")
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=65536):
            if not chunk:
                continue
            remaining = max_bytes - total
            if remaining <= 0:
                break
            part = chunk[:remaining]
            chunks.append(part)
            total += len(part)
        raw = b"".join(chunks)
        encoding = response.encoding or response.apparent_encoding or "utf-8"
        return str(response.url), raw.decode(encoding, errors="replace"), response.status_code

    # Direct path: validate + pin the public address (anti-SSRF, no DNS
    # rebinding window); every redirect is re-validated and re-pinned by
    # the transport. Private/mixed/ambiguous destinations fail closed.
    from urllib.request import Request

    request = Request(url, headers=headers)
    with open_public_http_request(request, timeout=timeout) as response:
        status = int(getattr(response, "status", None) or response.getcode() or 200)
        if status >= 400:
            raise ValueError(f"HTTP {status} ao buscar a p?gina")
        content_type = policy_dynamic_value(
            'dyn_daa6a670a5ffa13017b68d32',
            str(response.headers.get("Content-Type") or ""),
        )
        if "html" not in content_type.casefold():
            raise ValueError(f"Conte?do n?o HTML: {content_type or 'desconhecido'}")
        raw = response.read(max(0, int(max_bytes)) + 1)[: max(0, int(max_bytes))]
        final_url = str(response.geturl() or url)
        charset = ""
        try:
            charset = str(response.headers.get_content_charset() or "")
        except Exception:
            charset = ""
    for encoding in (charset, "utf-8", "gb18030", "big5"):
        if not encoding:
            continue
        try:
            return final_url, raw.decode(encoding), status
        except (UnicodeDecodeError, LookupError):
            continue
    return final_url, raw.decode("utf-8", errors="replace"), status


def _close_playwright_state(state: dict[str, Any]) -> None:
    """Close the warm browser and Playwright driver from their owning thread."""
    try:
        state.get("browser").close()
    except Exception:
        pass
    try:
        state.get("playwright").stop()
    except Exception:
        pass


def _playwright_shutdown_if_idle(expected_last_used: float) -> bool:
    """Run on the dedicated Playwright thread; release only the matching idle state."""
    state = getattr(_PLAYWRIGHT_LOCAL, "state", None)
    if not isinstance(state, dict):
        return False
    last_used = float(state.get("last_used_monotonic") or 0.0)
    if last_used != expected_last_used or time.monotonic() - last_used < _PLAYWRIGHT_IDLE_SECONDS:
        return False
    _close_playwright_state(state)
    try:
        delattr(_PLAYWRIGHT_LOCAL, "state")
    except AttributeError:
        pass
    return True


def _schedule_playwright_idle_shutdown(state: dict[str, Any]) -> None:
    """Schedule a low-cost cleanup without blocking the next research request."""
    previous = state.get("idle_timer")
    if previous is not None:
        try:
            previous.cancel()
        except Exception:
            pass
    expected_last_used = float(state["last_used_monotonic"])

    def enqueue_shutdown() -> None:
        _PLAYWRIGHT_EXECUTOR.submit(_playwright_shutdown_if_idle, expected_last_used)

    timer = threading.Timer(_PLAYWRIGHT_IDLE_SECONDS, enqueue_shutdown)
    timer.daemon = True
    state["idle_timer"] = timer
    timer.start()


def _playwright_html_worker(url: str, timeout: int) -> tuple[str, str, int]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright não instalado. Execute INSTALAR_PESQUISA_AVANCADA.bat."
        ) from exc

    state = getattr(_PLAYWRIGHT_LOCAL, "state", None)
    if not state:
        playwright = sync_playwright().start()
        browser = playwright.chromium.launch(headless=True)
        state = {"playwright": playwright, "browser": browser, "last_used_monotonic": time.monotonic()}
        _PLAYWRIGHT_LOCAL.state = state
    _validate_public_url(url)
    from novelfinder.services.pinned_browser_proxy import PinnedBrowserProxy

    browser = state["browser"]
    proxy = PinnedBrowserProxy()
    proxy.__enter__()
    context = browser.new_context(
        locale="zh-CN",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/131 Safari/537.36"
        ),
        proxy=proxy.settings,
    )
    page = context.new_page()
    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=max(timeout, 10) * 1000,
        )
        try:
            page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        html_text = page.content()
        final_url = page.url
        status = response.status if response else 200
        return final_url, html_text, status
    finally:
        try:
            page.close()
        except Exception:
            pass
        try:
            context.close()
        except Exception:
            pass
        try:
            proxy.__exit__(None, None, None)
        except Exception:
            pass
        state["last_used_monotonic"] = time.monotonic()
        _schedule_playwright_idle_shutdown(state)


def _playwright_worker_environment() -> dict[str, str]:
    """Pass only OS/runtime paths to the isolated browser worker, never API keys."""
    allowed = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "PLAYWRIGHT_BROWSERS_PATH",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD",
    }
    return {
        str(key): str(value)
        for key, value in os.environ.items()
        if str(key).upper() in allowed
    }


def _terminate_playwright_worker_tree(pid: int) -> None:
    """Stop only a timed-out Playwright subprocess and its own browser children."""
    try:
        import psutil

        parent = psutil.Process(int(pid))
        children = parent.children(recursive=True)
        for process in reversed(children):
            try:
                process.terminate()
            except psutil.Error:
                pass
        try:
            parent.terminate()
        except psutil.Error:
            pass
        _gone, alive = psutil.wait_procs([*children, parent], timeout=3.0)
        for process in alive:
            try:
                process.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=2.0)
    except ImportError as exc:
        raise RuntimeError("PLAYWRIGHT_TIMEOUT_PROCESS_TREE_GUARD_UNAVAILABLE") from exc
    except psutil.NoSuchProcess:
        return


def _playwright_html(url: str, timeout: int, max_bytes: int) -> tuple[str, str, int]:
    """Fetch one page in a killable process with a finite wall-clock deadline."""
    root = Path(__file__).resolve().parents[2]
    worker = Path(__file__).with_name("playwright_page_worker.py")
    command = [sys.executable, "-I", str(worker)]
    request = json.dumps(
        {"url": url, "timeout": max(1, int(timeout)), "max_bytes": max(1, int(max_bytes))},
        ensure_ascii=False,
    )
    deadline = max(10, int(timeout)) + 15
    with _PLAYWRIGHT_SUBPROCESS_LIMIT:
        process = subprocess.Popen(
            command,
            cwd=str(root),
            env=_playwright_worker_environment(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            stdout, _stderr = process.communicate(request, timeout=deadline)
        except subprocess.TimeoutExpired as exc:
            _terminate_playwright_worker_tree(process.pid)
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
            raise TimeoutError("PLAYWRIGHT_WORKER_TIMEOUT") from exc
        if process.returncode != 0:
            try:
                failure = json.loads(stdout or "")
                error = str(failure.get("error") or "UNKNOWN")
            except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
                error = "UNKNOWN"
            raise RuntimeError(f"PLAYWRIGHT_WORKER_FAILED:{error}")
    try:
        result = json.loads(stdout or "")
        final_url = str(result["url"])
        html_text = str(result["html"])
        status = int(result["status"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("PLAYWRIGHT_WORKER_RESULT_INVALID") from exc
    raw = html_text.encode("utf-8", errors="replace")[: max(1, int(max_bytes))]
    return final_url, raw.decode("utf-8", errors="ignore"), status


def _jina_reader_document(
    url: str,
    *,
    timeout: int,
    api_key: str = "",
) -> dict[str, Any]:
    headers = {
        "Accept": "text/plain",
        "X-Return-Format": "markdown",
        "X-Retain-Images": "none",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    with _JINA_READER_LIMIT:
        response = _http_session().get(
            "https://r.jina.ai/" + url,
            headers=headers,
            timeout=max(timeout, 20),
        )
    response.raise_for_status()
    text = response.text.strip()
    if not text:
        raise RuntimeError("Jina Reader não retornou conteúdo.")
    host, platform, official = domain_info(url)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = lines[0].lstrip("# ").strip() if lines else ""
    return {
        "url": url,
        "query": "",
        "search_title": title,
        "search_snippet": "",
        "domain": host,
        "platform": platform,
        "official_domain": official,
        "title": title,
        "description": "",
        "h1": [],
        "text": text[:450000],
        "status_code": response.status_code,
        "fetch_ok": True,
        "fetch_method": "jina_reader",
        "content_chars": min(len(text), 450000),
    }


@lru_cache(maxsize=4)
def _commoncrawl_collection(timeout: int) -> dict[str, Any]:
    response = _http_session().get(
        "https://index.commoncrawl.org/collinfo.json",
        timeout=timeout,
    )
    response.raise_for_status()
    values = response.json()
    if not isinstance(values, list) or not values:
        raise RuntimeError("Common Crawl não retornou coleções.")
    return values[0]

def _decode_warc_payload(raw: bytes) -> str:
    try:
        decompressed = gzip.decompress(raw)
    except OSError:
        decompressed = raw
    # WARC headers, then embedded HTTP headers, then HTML body.
    parts = decompressed.split(b"\r\n\r\n", 2)
    body = parts[2] if len(parts) >= 3 else parts[-1]
    for encoding in ("utf-8", "gb18030", "big5"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


def _commoncrawl_html(url: str, timeout: int) -> tuple[str, str, int]:
    collection = _commoncrawl_collection(timeout)
    cdx_api = str(collection.get("cdx-api") or "")
    if not cdx_api:
        raise RuntimeError("Coleção Common Crawl sem endpoint de índice.")

    response = _http_session().get(
        cdx_api,
        params=[
            ("url", url),
            ("output", "json"),
            ("matchType", "exact"),
            ("filter", "status:200"),
            ("filter", "mime:text/html"),
            ("limit", "3"),
        ],
        timeout=timeout,
    )
    response.raise_for_status()
    records = [
        json.loads(line)
        for line in response.text.splitlines()
        if line.strip().startswith("{")
    ]
    if not records:
        raise RuntimeError("URL não encontrada no Common Crawl.")

    record = records[-1]
    filename = str(record.get("filename") or "")
    offset = int(record.get("offset") or 0)
    length = int(record.get("length") or 0)
    if not filename or length <= 0:
        raise RuntimeError("Registro Common Crawl incompleto.")

    data_response = _http_session().get(
        "https://data.commoncrawl.org/" + filename,
        headers={"Range": f"bytes={offset}-{offset + length - 1}"},
        timeout=max(timeout, 25),
    )
    data_response.raise_for_status()
    html_text = _decode_warc_payload(data_response.content)
    return url, html_text, 200


def _read_page_cache(path: Path, ttl_hours: float) -> dict[str, Any] | None:
    if not _cache_fresh(path, ttl_hours):
        return None
    data = read_json_cache(path, ttl_seconds=None)
    return data if isinstance(data, dict) else None


def fetch_page(
    item: dict[str, Any],
    *,
    cache_dir: Path,
    timeout: int,
    max_bytes: int,
    force: bool = False,
    use_playwright: bool = False,
    use_commoncrawl: bool = True,
    use_jina_reader: bool = False,
    jina_api_key: str = "",
    use_tor_pages: bool = False,
    tor_proxy_url: str = "",
    onion_index_path: Path | None = None,
    global_cache_dir: Path | None = None,
    cache_ttl_hours: float = 168.0,
) -> dict[str, Any]:
    started = time.monotonic()
    url = str(item.get("url") or "").strip()
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_path = _cache_path(cache_dir, url)
    global_path = (
        _cache_path(global_cache_dir, url)
        if global_cache_dir is not None
        else None
    )

    if not force:
        for source, path in (("global", global_path), ("local", local_path)):
            if path is None:
                continue
            data = _read_page_cache(path, cache_ttl_hours)
            if data is not None:
                data = dict(data)
                data["cache_hit"] = True
                data["cache_source"] = source
                data["fetch_elapsed_seconds"] = round(time.monotonic() - started, 4)
                if source == "global" and not local_path.exists():
                    try:
                        write_json_cache(local_path, data)
                    except OSError:
                        pass
                return data

    base = {
        "url": url,
        "query": str(item.get("query") or ""),
        "search_title": str(item.get("title") or ""),
        "search_snippet": str(item.get("snippet") or ""),
        "providers": item.get("providers") or [item.get("provider")],
    }
    attempts: list[dict[str, str]] = []
    page: dict[str, Any] | None = None

    onion_target = is_onion_url(url)
    # Anti-SSRF gate: a non-onion target must resolve only to public
    # addresses before ANY acquisition path runs (direct, scrapling,
    # Playwright, Jina, Common Crawl or Tor fallback). Private, mixed or
    # ambiguous destinations fail closed with a clear attempt record.
    public_target = onion_target
    if not onion_target:
        try:
            _validate_public_url(url)
            public_target = True
        except Exception as exc:
            attempts.append(
                {"method": "ssrf_guard", "error": f"Destino recusado ({exc}): apenas p?ginas p?blicas s?o buscadas."}
            )
    # Never try a .onion host directly on the public network. Onion services
    # are fetched through the configured Tor SOCKS proxy from the first attempt.
    if public_target and not onion_target:
        try:
            final_url, html_text, status = _requests_html(
                url=url,
                timeout=timeout,
                max_bytes=max_bytes,
            )
            page = _extract_document(
                url=final_url,
                query=base["query"],
                search_title=base["search_title"],
                search_snippet=base["search_snippet"],
                html_text=html_text,
                status_code=status,
                fetch_method="requests",
            )
        except Exception as exc:  # noqa: BLE001
            attempts.append({"method": "requests", "error": str(exc)[:800]})

    # Native First: use the installed isolated helper only after native acquisition
    # fails or yields insufficient text; the native extractor still selects evidence.
    if public_target and not onion_target and (page is None or not _adequate(page)):
        try:
            from novelfinder.services.scrapling_research_assist import available, fetch_html
            if available():
                final_url, html_text, status = fetch_html(url, timeout=timeout, max_bytes=max_bytes)
                candidate = _extract_document(
                    url=final_url, query=base["query"], search_title=base["search_title"],
                    search_snippet=base["search_snippet"], html_text=html_text,
                    status_code=status, fetch_method="scrapling_static",
                )
                if page is None or len(candidate.get("text") or "") > len(page.get("text") or ""):
                    page = candidate
        except Exception as exc:
            attempts.append({"method": "scrapling_static", "error": type(exc).__name__ + ":" + str(exc)[:200]})

    if use_tor_pages and (onion_target or (public_target and (page is None or not _adequate(page)))):
        try:
            tor_status = detect_tor_proxy(tor_proxy_url)
            if not tor_status.available:
                raise RuntimeError(
                    "Tor local indisponível; abra o Tor Browser ou inicie o serviço Tor."
                )
            final_url, html_text, status = _requests_html(
                url=url,
                timeout=max(timeout, 24),
                max_bytes=max_bytes,
                proxy_url=tor_status.proxy_url,
            )
            candidate = _extract_document(
                url=final_url,
                query=base["query"],
                search_title=base["search_title"],
                search_snippet=base["search_snippet"],
                html_text=html_text,
                status_code=status,
                fetch_method="tor_requests",
            )
            candidate["tor_proxy"] = tor_status.proxy_url
            if page is None or len(candidate.get("text") or "") > len(page.get("text") or ""):
                page = candidate
        except Exception as exc:  # noqa: BLE001
            attempts.append({"method": "tor_requests", "error": str(exc)[:800]})

    if use_jina_reader and public_target and not onion_target and (page is None or not _adequate(page)):
        try:
            candidate = _jina_reader_document(
                url,
                timeout=timeout,
                api_key=jina_api_key,
            )
            candidate["query"] = base["query"]
            candidate["search_title"] = base["search_title"]
            candidate["search_snippet"] = base["search_snippet"]
            candidate["providers"] = base["providers"]
            if page is None or len(candidate.get("text") or "") > len(page.get("text") or ""):
                page = candidate
        except Exception as exc:  # noqa: BLE001
            attempts.append({"method": "jina_reader", "error": str(exc)[:800]})

    if use_playwright and public_target and not onion_target and (page is None or not _adequate(page)):
        try:
            final_url, html_text, status = _playwright_html(url, timeout, max_bytes)
            candidate = _extract_document(
                url=final_url,
                query=base["query"],
                search_title=base["search_title"],
                search_snippet=base["search_snippet"],
                html_text=html_text,
                status_code=status,
                fetch_method="playwright",
            )
            if page is None or len(candidate.get("text") or "") > len(page.get("text") or ""):
                page = candidate
        except Exception as exc:  # noqa: BLE001
            attempts.append({"method": "playwright", "error": str(exc)[:800]})

    if use_commoncrawl and public_target and not onion_target and (page is None or not _adequate(page)):
        try:
            final_url, html_text, status = _commoncrawl_html(url, timeout)
            candidate = _extract_document(
                url=final_url,
                query=base["query"],
                search_title=base["search_title"],
                search_snippet=base["search_snippet"],
                html_text=html_text,
                status_code=status,
                fetch_method="commoncrawl",
            )
            if page is None or len(candidate.get("text") or "") > len(page.get("text") or ""):
                page = candidate
        except Exception as exc:  # noqa: BLE001
            attempts.append({"method": "commoncrawl", "error": str(exc)[:800]})

    if page is None:
        host, platform, official = domain_info(url)
        page = {
            **base,
            "domain": host,
            "platform": platform,
            "official_domain": official,
            "title": base["search_title"],
            "description": base["search_snippet"],
            "h1": [],
            "text": (base["search_title"] + "\n" + base["search_snippet"]).strip(),
            "status_code": None,
            "fetch_ok": False,
            "fetch_method": "snippet",
            "content_chars": len(base["search_snippet"]),
        }

    page["attempts"] = attempts
    page["providers"] = base["providers"]
    page["cache_hit"] = False
    page["cache_source"] = "network"
    page["fetch_elapsed_seconds"] = round(time.monotonic() - started, 4)
    if onion_index_path is not None and is_valid_v3_onion_url(url):
        try:
            index = OnionIndex(onion_index_path)
            index.upsert(
                url=url,
                title=str(page.get("title") or base["search_title"]),
                snippet=str(page.get("description") or base["search_snippet"]),
                source=str((base.get("providers") or ["crawler"])[0] or "crawler"),
                query=base["query"],
            )
            index.mark_fetch(
                url=url,
                success=bool(page.get("fetch_ok")),
                latency_ms=float(page.get("fetch_elapsed_seconds") or 0.0) * 1000.0,
            )
        except Exception:
            pass
    try:
        write_json_cache(local_path, page)
    except OSError:
        write_json(local_path, page)
    if global_path is not None:
        try:
            write_json_cache(global_path, page)
        except OSError:
            pass
    return page


def fetch_research_pages(
    *,
    search_results: list[dict[str, Any]],
    cache_dir: Path,
    maximum: int,
    timeout: int,
    max_bytes: int,
    progress: ProgressCallback | None = None,
    force: bool = False,
    use_playwright: bool = False,
    use_commoncrawl: bool = True,
    use_jina_reader: bool = False,
    jina_api_key: str = "",
    use_tor_pages: bool = False,
    tor_proxy_url: str = "",
    onion_index_path: Path | None = None,
    onion_crawl_depth: int = 0,
    onion_crawl_max_pages: int = 0,
    workers: int = policy_site_value('legacy.novelfinder.services.web_pages.fetch_research_pages.workers.L715', 'site_2699cb088b8c55e5f760a857'),
    global_cache_dir: Path | None = None,
    cache_ttl_hours: float = 168.0,
) -> list[dict[str, Any]]:
    selected = select_pages(search_results, maximum)
    if not selected:
        return []

    effective_use_tor_pages = bool(use_tor_pages)
    effective_tor_proxy = str(tor_proxy_url or "").strip()
    if effective_use_tor_pages:
        tor_status = detect_tor_proxy(effective_tor_proxy)
        if tor_status.available:
            effective_tor_proxy = tor_status.proxy_url
        else:
            effective_use_tor_pages = False

    pages_by_index: dict[int, dict[str, Any]] = {}
    worker_count = policy_dynamic_value('dyn_0eaab36767dd7544b91b70bf', max(1, min(int(workers), 16)))

    def fetch(index: int, item: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return index, fetch_page(
            item,
            cache_dir=cache_dir,
            timeout=timeout,
            max_bytes=max_bytes,
            force=force,
            use_playwright=use_playwright,
            use_commoncrawl=use_commoncrawl,
            use_jina_reader=use_jina_reader,
            jina_api_key=jina_api_key,
            use_tor_pages=effective_use_tor_pages,
            tor_proxy_url=effective_tor_proxy,
            onion_index_path=onion_index_path,
            global_cache_dir=global_cache_dir,
            cache_ttl_hours=cache_ttl_hours,
        )

    progress_lock = threading.Lock()
    completed_count = 0
    active_pages: dict[int, tuple[str, float]] = {}
    _inner_fetch = fetch

    def fetch(index: int, item: dict[str, Any]) -> tuple[int, dict[str, Any]]:  # noqa: F811
        host = urlparse(str(item.get("url") or "")).hostname or "origem desconhecida"
        with progress_lock:
            active_pages[index] = (host, time.monotonic())
            done = completed_count
            if progress:
                progress(
                    f"Pesquisa Turbo: captura da p\u00e1gina {index + 1}/{len(selected)} \u2014 {host}; "
                    f"{done} conclu\u00eddas",
                    0.82 + (done / max(len(selected), 1)) * 0.05,
                )
        return _inner_fetch(index, item)

    with ThreadPoolExecutor(
        max_workers=worker_count,
        thread_name_prefix="nf-pages",
    ) as executor:
        futures = {
            executor.submit(fetch, index, item): index
            for index, item in enumerate(selected)
        }
        completed = 0
        for future in as_completed(futures):
            completed += 1
            try:
                index, page = future.result()
            except BaseException:
                with progress_lock:
                    active_pages.pop(futures[future], None)
                    completed_count = completed
                raise
            pages_by_index[index] = page
            with progress_lock:
                active_pages.pop(index, None)
                completed_count = completed
                cached = "cache" if page.get("cache_hit") else page.get("fetch_method")
                active = sorted(host for host, _started in active_pages.values())
                if progress:
                    active_note = f"; capturando: {', '.join(active[:4])}" if active else ""
                    progress(
                        f"Pesquisa Turbo: p\u00e1ginas {completed}/{len(selected)} \u2014 {cached}{active_note}",
                        0.82 + (completed / max(len(selected), 1)) * 0.05,
                    )
    pages = [pages_by_index[index] for index in range(len(selected))]

    # Controlled onion crawl: depth is intentionally capped at 2 and the total
    # number of extra pages is bounded. This is discovery, not an unbounded crawler.
    crawl_depth = max(0, min(int(onion_crawl_depth), 2))
    crawl_budget = policy_dynamic_value('dyn_57eb819a5a4e36f8941302ee', max(0, min(int(onion_crawl_max_pages), 40)))
    if effective_use_tor_pages and crawl_depth > 0 and crawl_budget > policy_site_value('legacy.novelfinder.services.web_pages.crawl_budget.L779', 'site_dad3b5224f963673bc00e0b5'):
        seen_urls = {str(page.get("url") or "").strip() for page in pages}
        frontier: list[tuple[str, str, int]] = []
        for page in pages:
            origin_query = str(page.get("query") or "")
            for link in page.get("onion_links") or []:
                normalized = normalize_onion_url(str(link or ""))
                if normalized and normalized not in seen_urls:
                    frontier.append((normalized, origin_query, 1))
        added = 0
        cursor = 0
        while cursor < len(frontier) and added < crawl_budget:
            url, origin_query, depth = frontier[cursor]
            cursor += 1
            if url in seen_urls or depth > crawl_depth:
                continue
            seen_urls.add(url)
            crawled = fetch_page(
                {
                    "url": url,
                    "query": origin_query,
                    "title": urlparse(url).hostname or url,
                    "snippet": "Descoberto por crawler onion controlado.",
                    "providers": ["onion_crawler"],
                },
                cache_dir=cache_dir / "tor_crawl",
                timeout=max(timeout, 24),
                max_bytes=max_bytes,
                force=force,
                use_playwright=False,
                use_commoncrawl=False,
                use_jina_reader=False,
                use_tor_pages=True,
                tor_proxy_url=effective_tor_proxy,
                onion_index_path=onion_index_path,
                global_cache_dir=(global_cache_dir / "tor_crawl" if global_cache_dir is not None else None),
                cache_ttl_hours=max(cache_ttl_hours, 336.0),
            )
            crawled["crawl_depth"] = depth
            crawled["crawl_source"] = "onion_crawler"
            pages.append(crawled)
            added += 1
            if depth < crawl_depth:
                for link in crawled.get("onion_links") or []:
                    normalized = normalize_onion_url(str(link or ""))
                    if normalized and normalized not in seen_urls:
                        frontier.append((normalized, origin_query, depth + 1))
            if progress:
                progress(
                    f"Pesquisa Tor: onion {added}/{crawl_budget} (profundidade {depth})",
                    0.87,
                )

    return pages

