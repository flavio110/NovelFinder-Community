from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

"""Dynamic official-source policy intelligence for zero-cost providers.

R4.5.2 does not trust a static free-tier table. Before a remote provider is
considered zero-cost, public official pricing/limits/terms pages are fetched,
hashed, parsed deterministically, and persisted with freshness metadata.

The module never logs credentials, never signs in, never accepts terms, never
adds payment methods, and never performs inference while studying provider
rules. Only public GET requests to allowlisted official domains are allowed.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from typing import Any, Iterable, Mapping
from urllib.parse import urlparse

import requests

_NF_ROOT: Path = Path(__file__).resolve().parents[2]

VERSION = "1.0.1-provider-policy-intelligence-r4.5.2"
DEFAULT_MAX_AGE_HOURS = 12.0
MAX_RESPONSE_BYTES = 1_500_000


@dataclass(frozen=True)
class PolicySource:
    url: str
    kind: str = "official_policy"


@dataclass(frozen=True)
class ProviderRuleSpec:
    provider_id: str
    label: str
    domains: tuple[str, ...]
    sources: tuple[PolicySource, ...] = ()
    category: str = "llm"
    capabilities: tuple[str, ...] = ()
    priority: int = 50
    local_free: bool = False
    development_scope: bool = False
    positive_patterns: tuple[str, ...] = ()
    hard_stop_patterns: tuple[str, ...] = ()
    no_card_patterns: tuple[str, ...] = ()
    paid_risk_patterns: tuple[str, ...] = ()
    data_reuse_patterns: tuple[str, ...] = ()
    notes: str = ""


PROVIDERS: tuple[ProviderRuleSpec, ...] = (
    ProviderRuleSpec(
        "ollama", "Ollama local", ("ollama.com",), category="llm",
        capabilities=("research_llm", "translation", "local_fallback"),
        priority=100, local_free=True,
    ),
    ProviderRuleSpec(
        "hermes", "Hermes Agent local", ("github.com", "hermes-agent.nousresearch.com"),
        category="agent", capabilities=("research_agent", "web_search", "tools"),
        priority=99, local_free=True,
    ),
    ProviderRuleSpec(
        "searxng", "SearXNG local", ("docs.searxng.org",), category="web_search",
        capabilities=("web_search",), priority=98, local_free=True,
    ),
    ProviderRuleSpec(
        "ddgs", "DuckDuckGo/DDGS", ("github.com", "pypi.org"), category="web_search",
        capabilities=("web_search",), priority=97, local_free=True,
    ),
    ProviderRuleSpec(
        "groq", "GroqCloud", ("console.groq.com", "groq.com"),
        sources=(PolicySource("https://console.groq.com/docs/rate-limits", "official_limits"),),
        capabilities=("research_llm", "fast_inference", "speech_to_text", "web_tools"),
        priority=95,
        positive_patterns=(r"free plan limits", r"\bfree plan\b"),
        hard_stop_patterns=(r"429 too many requests", r"rate limits"),
    ),
    ProviderRuleSpec(
        "nvidia_nim", "NVIDIA NIM", ("docs.api.nvidia.com", "developer.nvidia.com", "nvidia.com", "build.nvidia.com"),
        sources=(
            PolicySource("https://docs.api.nvidia.com/nim/docs/run-anywhere", "official_pricing"),
            PolicySource("https://developer.nvidia.com/nim", "official_program"),
        ),
        capabilities=("research_llm", "vision", "embeddings", "translation", "multimodal"),
        priority=94, development_scope=True,
        positive_patterns=(r"free access to nim api endpoints", r"free access.*prototyp"),
        paid_risk_patterns=(r"production.*license", r"ai enterprise license"),
    ),
    ProviderRuleSpec(
        "mistral", "Mistral API", ("docs.mistral.ai", "mistral.ai"),
        sources=(
            PolicySource("https://docs.mistral.ai/getting-started/quickstarts/studio/activate-and-generate-api-key", "official_access"),
            PolicySource("https://docs.mistral.ai/admin/billing-usage/usage-limits", "official_limits"),
        ),
        capabilities=("research_llm", "agents", "documents", "embeddings", "ocr"),
        priority=93,
        positive_patterns=(r"free mode", r"included monthly usage"),
        no_card_patterns=(r"no credit card required",),
        paid_risk_patterns=(r"pay-as-you-go",),
    ),
    ProviderRuleSpec(
        "cloudflare", "Cloudflare Workers AI", ("developers.cloudflare.com", "cloudflare.com"),
        sources=(
            PolicySource("https://developers.cloudflare.com/workers-ai/platform/pricing/", "official_pricing"),
            PolicySource("https://developers.cloudflare.com/workers-ai/platform/errors/", "official_errors"),
            PolicySource("https://developers.cloudflare.com/changelog/product/workers-ai/", "official_changelog"),
        ),
        capabilities=("research_llm", "embeddings", "reranking", "speech", "vision", "translation"),
        priority=92,
        positive_patterns=(r"10,?000 neurons per day", r"free allocation"),
        hard_stop_patterns=(r"further operations will fail", r"used up your daily free allocation", r"account limited"),
        paid_risk_patterns=(r"workers paid", r"will be charged"),
    ),
    ProviderRuleSpec(
        "gemini", "Google Gemini API", ("ai.google.dev",),
        sources=(PolicySource("https://ai.google.dev/gemini-api/docs/pricing", "official_pricing"),),
        capabilities=("research_llm", "vision", "documents", "multimodal"), priority=89,
        positive_patterns=(r"free tier", r"no cost", r"sem custo"),
        data_reuse_patterns=(r"used to improve our products", r"usado para melhorar nossos produtos"),
    ),
    ProviderRuleSpec(
        "openrouter", "OpenRouter", ("openrouter.ai",),
        sources=(
            PolicySource("https://openrouter.ai/pricing", "official_pricing"),
            PolicySource("https://openrouter.ai/support", "official_support"),
        ),
        capabilities=("research_llm", "fallback_router", "multimodel"), priority=87,
        positive_patterns=(r"25\+ free models", r"free models only", r"rate limits.*50 reqs/day"),
        hard_stop_patterns=(r"rate limits",),
    ),
    ProviderRuleSpec(
        "cohere", "Cohere", ("docs.cohere.com", "cohere.com"),
        sources=(PolicySource("https://docs.cohere.com/v1/docs/rate-limits", "official_limits"),),
        capabilities=("embeddings", "reranking", "classification", "research_llm", "translation"), priority=84,
        positive_patterns=(r"evaluation keys \(free", r"trial keys", r"1,?000 api calls a month"),
        paid_risk_patterns=(r"production keys \(paid",),
    ),
    ProviderRuleSpec(
        "tavily", "Tavily", ("tavily.com", "help.tavily.com", "docs.tavily.com"),
        sources=(PolicySource("https://www.tavily.com/pricing", "official_pricing"),),
        category="web_search", capabilities=("web_search", "extract", "crawl", "research"), priority=96,
        positive_patterns=(r"1,?000 api credits / month", r"researcher.*free"),
        no_card_patterns=(r"no credit card required",),
        hard_stop_patterns=(r"requests will stop until", r"credits reset or you upgrade"),
        paid_risk_patterns=(r"pay as you go",),
    ),
    ProviderRuleSpec(
        "exa", "Exa", ("exa.ai", "docs.exa.ai"),
        sources=(PolicySource("https://exa.ai/pricing", "official_pricing"),),
        category="web_search", capabilities=("web_search", "semantic_search", "extract"), priority=94,
        positive_patterns=(r"free", r"credits"),
        no_card_patterns=(r"no credit card", r"no payment method"),
    ),
    ProviderRuleSpec(
        "jina", "Jina AI", ("jina.ai", "api.jina.ai"),
        sources=(PolicySource("https://jina.ai/api-dashboard/", "official_pricing"),),
        category="web_search", capabilities=("web_search", "reader", "embeddings", "reranking"), priority=93,
        positive_patterns=(r"free", r"tokens"),
    ),
    ProviderRuleSpec(
        "firecrawl", "Firecrawl", ("firecrawl.dev", "docs.firecrawl.dev"),
        sources=(PolicySource("https://www.firecrawl.dev/pricing", "official_pricing"),),
        category="web_search", capabilities=("web_search", "scrape", "crawl", "extract"), priority=92,
        positive_patterns=(r"free", r"credits"),
    ),
    ProviderRuleSpec(
        "parallel", "Parallel", ("parallel.ai", "docs.parallel.ai"),
        sources=(PolicySource("https://parallel.ai/pricing", "official_pricing"),),
        category="web_search", capabilities=("web_search", "research", "extract"), priority=91,
        positive_patterns=(r"free", r"requests"),
    ),
    ProviderRuleSpec(
        "brave", "Brave Search API", ("brave.com", "api.search.brave.com"),
        sources=(PolicySource("https://brave.com/search/api/", "official_pricing"),),
        category="web_search", capabilities=("web_search", "news", "images"), priority=88,
        positive_patterns=(r"free", r"credit"),
        paid_risk_patterns=(r"credit card", r"payment"),
    ),
    ProviderRuleSpec(
        "huggingface", "Hugging Face", ("huggingface.co",),
        sources=(PolicySource("https://huggingface.co/docs/inference-providers/pricing", "official_pricing"),),
        capabilities=("models", "datasets", "embeddings", "inference_gateway"), priority=72,
        positive_patterns=(r"free", r"credits"),
        paid_risk_patterns=(r"pay-as-you-go", r"pay as you go"),
    ),
    ProviderRuleSpec(
        "cerebras", "Cerebras", ("cerebras.ai", "inference-docs.cerebras.ai"),
        sources=(PolicySource("https://www.cerebras.ai/pricing", "official_pricing"),),
        capabilities=("research_llm", "fast_inference"), priority=70,
        positive_patterns=(r"free", r"credit"), paid_risk_patterns=(r"paid", r"purchase"),
    ),
    ProviderRuleSpec(
        "siliconflow", "SiliconFlow", ("siliconflow.com", "docs.siliconflow.com"),
        sources=(PolicySource("https://www.siliconflow.com/pricing", "official_pricing"),),
        capabilities=("research_llm", "multimodel"), priority=68,
        positive_patterns=(r"free", r"credit"), paid_risk_patterns=(r"paid", r"recharge"),
    ),
    ProviderRuleSpec(
        "together", "Together AI", ("together.ai", "support.together.ai"),
        sources=(PolicySource("https://support.together.ai/articles/1862638756-changes-to-free-tier-and-billing-july-2025", "official_billing"),),
        capabilities=("research_llm", "multimodel"), priority=40,
        positive_patterns=(r"free",), paid_risk_patterns=(r"minimum \$?5", r"does not currently offer free trials"),
    ),
    ProviderRuleSpec(
        "runpod", "RunPod", ("runpod.io", "docs.runpod.io"),
        sources=(PolicySource("https://www.runpod.io/pricing", "official_pricing"),),
        category="compute_gpu", capabilities=("remote_gpu",), priority=20,
        positive_patterns=(r"free",), paid_risk_patterns=(r"per hour", r"pricing", r"billing"),
    ),
)

PROVIDER_MAP = policy_dynamic_value('dyn_590757cb6fe4248ccda65ddd', {item.provider_id: item for item in PROVIDERS})


@dataclass(frozen=True)
class PolicyConfig:
    enabled: bool = False
    automatic_official_policy_refresh: bool = False
    auto_use_verified_zero_cost: bool = False
    automatic_spend: bool = False
    automatic_plan_upgrade: bool = False
    automatic_payment_method: bool = False
    automatic_signup: bool = False
    refresh_hours: float = DEFAULT_MAX_AGE_HOURS
    request_timeout_seconds: float = 2.0
    max_sources_per_provider: int = 1
    allow_development_scope_free: bool = False
    allow_data_reuse_routes_for_public_research: bool = False

    def normalized(self) -> "PolicyConfig":
        return PolicyConfig(
            enabled=bool(self.enabled),
            automatic_official_policy_refresh=bool(self.automatic_official_policy_refresh),
            auto_use_verified_zero_cost=bool(self.auto_use_verified_zero_cost),
            automatic_spend=False,
            automatic_plan_upgrade=False,
            automatic_payment_method=False,
            automatic_signup=False,
            refresh_hours=max(1.0, min(float(self.refresh_hours or DEFAULT_MAX_AGE_HOURS), 168.0)),
            request_timeout_seconds=max(2.0, min(float(self.request_timeout_seconds or 8.0), 20.0)),
            max_sources_per_provider=max(1, min(int(self.max_sources_per_provider or 3), 5)),
            allow_development_scope_free=bool(self.allow_development_scope_free),
            allow_data_reuse_routes_for_public_research=bool(self.allow_data_reuse_routes_for_public_research),
        )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def project_root() -> Path:
    return _NF_ROOT


def config_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "settings" / "provider_policy_intelligence_r452.json"


def db_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "learning" / "provider_policy_intelligence_r452.sqlite"


def report_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "diagnostics" / "provider_policy_intelligence_r452.json"


def handoff_path(root: Path | str | None = None) -> Path:
    base = Path(root).resolve() if root is not None else project_root()
    return base / "data" / "evolution" / "provider_policy_intelligence_r452_handoff.json"


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix=path.name + ".", suffix=".tmp", dir=path.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(dict(value), handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_config(root: Path | str | None = None) -> PolicyConfig:
    # enabled/automatic_official_policy_refresh/auto_use_verified_zero_cost/
    # request_timeout_seconds/max_sources_per_provider/allow_development_scope_free/
    # allow_data_reuse_routes_for_public_research default to an unresolved
    # policy id when no override sets them; automatic_spend/plan_upgrade/
    # payment_method/signup are forced off regardless in normalized().
    safe_when_unresolved = {
        "enabled": False, "automatic_official_policy_refresh": False, "auto_use_verified_zero_cost": False,
        "request_timeout_seconds": 2.0, "max_sources_per_provider": 1,
        "allow_development_scope_free": False, "allow_data_reuse_routes_for_public_research": False,
    }
    try:
        raw = json.loads(config_path(root).read_text(encoding="utf-8"))
    except Exception:
        return PolicyConfig(**safe_when_unresolved).normalized()
    if not isinstance(raw, dict):
        return PolicyConfig(**safe_when_unresolved).normalized()
    selected = {**safe_when_unresolved, **{k: v for k, v in raw.items() if k in PolicyConfig.__dataclass_fields__}}
    try:
        return PolicyConfig(**selected).normalized()
    except Exception:
        return PolicyConfig(**safe_when_unresolved).normalized()


def save_config(changes: Mapping[str, Any], root: Path | str | None = None) -> PolicyConfig:
    current = asdict(load_config(root))
    current.update(dict(changes or {}))
    selected = PolicyConfig(**{k: v for k, v in current.items() if k in PolicyConfig.__dataclass_fields__}).normalized()
    payload = asdict(selected)
    payload.update({"version": VERSION, "updated_at": utc_now()})
    _atomic_json(config_path(root), payload)
    return selected


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() in {"script", "style", "svg", "noscript"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in {"script", "style", "svg", "noscript"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            clean = " ".join(str(data or "").split())
            if clean:
                self.parts.append(clean)

    def text(self) -> str:
        return "\n".join(self.parts)


def html_to_text(raw: bytes, content_type: str = "") -> str:
    text = raw.decode("utf-8", errors="replace")
    if "html" not in str(content_type).casefold() and "<html" not in text[:1000].casefold():
        return "\n".join(line.strip() for line in text.splitlines() if line.strip())[:1_000_000]
    parser = _TextExtractor()
    parser.feed(text)
    return parser.text()[:1_000_000]


def _match_any(patterns: Iterable[str], text: str) -> list[str]:
    found: list[str] = []
    for pattern in patterns:
        try:
            match = re.search(pattern, text, flags=re.I | re.S)
        except re.error:
            match = None
        if match:
            found.append(match.group(0)[:220])
    return found


def _quota_candidates(text: str) -> list[str]:
    patterns = (
        r"\b\d[\d,.]*\s*(?:requests?|reqs?|api credits?|credits?|neurons?|tokens?|calls?|audio seconds?|pages?)\s*(?:per|/)\s*(?:day|month|minute|hour|week)\b",
        r"\b\d[\d,.]*\s*(?:requests?|reqs?|credits?|calls?)\s*(?:a|per)\s*(?:day|month|minute|hour|week)\b",
        r"\$\s*\d+(?:\.\d+)?\s*(?:in\s*)?(?:free\s*)?credits?\b",
    )
    values: list[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.I):
            value = " ".join(match.group(0).split())[:160]
            if value and value.casefold() not in {x.casefold() for x in values}:
                values.append(value)
            if len(values) >= 12:
                return values
    return values


def _safe_url_for_spec(spec: ProviderRuleSpec, url: str) -> bool:
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    for allowed in spec.domains:
        allowed = policy_dynamic_value('dyn_42a3e11f811cf39f5aff04ea', allowed.casefold().removeprefix("www."))
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


class ProviderPolicyIntelligenceR452:
    def __init__(self, root: Path | str, *, session: requests.Session | None = None) -> None:
        self.root = Path(root).resolve()
        self.db = db_path(self.root)
        self._session = session or requests.Session()
        self._lock = threading.RLock()
        self._initialize()

    @contextmanager
    def _connection(self):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS source_observations(
                    provider TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_kind TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    http_status INTEGER NOT NULL DEFAULT 0,
                    ok INTEGER NOT NULL DEFAULT 0,
                    final_url TEXT NOT NULL DEFAULT '',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    text_size INTEGER NOT NULL DEFAULT 0,
                    excerpt TEXT NOT NULL DEFAULT '',
                    error_class TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(provider,url)
                );
                CREATE TABLE IF NOT EXISTS provider_policy(
                    provider TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    auto_use_safe INTEGER NOT NULL DEFAULT 0,
                    fresh INTEGER NOT NULL DEFAULT 0,
                    free_signal INTEGER NOT NULL DEFAULT 0,
                    hard_stop_signal INTEGER NOT NULL DEFAULT 0,
                    no_card_signal INTEGER NOT NULL DEFAULT 0,
                    paid_risk_signal INTEGER NOT NULL DEFAULT 0,
                    data_reuse_signal INTEGER NOT NULL DEFAULT 0,
                    development_scope INTEGER NOT NULL DEFAULT 0,
                    quota_json TEXT NOT NULL DEFAULT '[]',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    policy_fingerprint TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL DEFAULT '',
                    expires_at_epoch REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS policy_changes(
                    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    old_fingerprint TEXT NOT NULL DEFAULT '',
                    new_fingerprint TEXT NOT NULL DEFAULT '',
                    old_classification TEXT NOT NULL DEFAULT '',
                    new_classification TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    def _fetch_source(self, spec: ProviderRuleSpec, source: PolicySource, timeout: float) -> dict[str, Any]:
        if not _safe_url_for_spec(spec, source.url):
            raise RuntimeError("source_not_allowlisted")
        started = time.perf_counter()
        response = self._session.get(
            source.url,
            headers={
                "User-Agent": f"NovelFinder/{VERSION} provider-policy-audit",
                "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.5",
            },
            timeout=timeout,
            allow_redirects=True,
            stream=True,
        )
        final_url = str(getattr(response, "url", source.url) or source.url)
        if not _safe_url_for_spec(spec, final_url):
            try:
                response.close()
            finally:
                raise RuntimeError("redirect_outside_official_domain")
        chunks: list[bytes] = []
        total = 0
        iterator = response.iter_content(chunk_size=65536) if hasattr(response, "iter_content") else [getattr(response, "content", b"")]
        for chunk in iterator:
            if not chunk:
                continue
            remaining = MAX_RESPONSE_BYTES - total
            if remaining <= 0:
                break
            part = bytes(chunk[:remaining])
            chunks.append(part)
            total += len(part)
            if total >= MAX_RESPONSE_BYTES:
                break
        raw = b"".join(chunks)
        status = int(getattr(response, "status_code", 0) or 0)
        content_type = policy_dynamic_value('dyn_b1aa6aeec5512a405e17dff4', str(getattr(response, "headers", {}).get("Content-Type", "")))
        try:
            response.close()
        except Exception:
            pass
        if status < 200 or status >= 400:
            raise RuntimeError(f"http_{status}")
        text = html_to_text(raw, content_type)
        return {
            "provider": spec.provider_id,
            "url": source.url,
            "kind": source.kind,
            "final_url": final_url,
            "http_status": status,
            "text": text,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }

    def _classify(self, spec: ProviderRuleSpec, texts: list[str], *, fresh: bool) -> dict[str, Any]:
        if spec.local_free:
            return {
                "classification": "local_open_source_free",
                "auto_use_safe": True,
                "fresh": True,
                "free_signal": True,
                "hard_stop_signal": True,
                "no_card_signal": True,
                "paid_risk_signal": False,
                "data_reuse_signal": False,
                "development_scope": False,
                "quota": ["local/no provider usage fee"],
                "matches": {},
            }
        joined = "\n".join(texts)
        positives = _match_any(spec.positive_patterns, joined)
        hard_stops = _match_any(spec.hard_stop_patterns, joined)
        no_card = _match_any(spec.no_card_patterns, joined)
        paid_risk = policy_dynamic_value('dyn_80e3932fe9b17be01adefc34', _match_any(spec.paid_risk_patterns, joined))
        data_reuse = _match_any(spec.data_reuse_patterns, joined)
        free_signal = bool(positives)
        hard_stop_signal = bool(hard_stops)
        no_card_signal = bool(no_card)
        paid_risk_signal = policy_dynamic_value('dyn_4b46761bdab30414988330b9', bool(paid_risk))
        data_reuse_signal = bool(data_reuse)
        safe_guard = hard_stop_signal or no_card_signal or spec.provider_id in {"groq", "openrouter", "cohere", "gemini", "nvidia_nim"}
        auto_use_safe = policy_dynamic_value('dyn_e1c6525cdf6a72d8589feed9', bool(fresh and free_signal and safe_guard))
        if spec.development_scope and not load_config(self.root).allow_development_scope_free:
            auto_use_safe = False
        if data_reuse_signal and not load_config(self.root).allow_data_reuse_routes_for_public_research:
            auto_use_safe = False
        if not fresh:
            classification = "stale_policy"
        elif not free_signal:
            classification = "free_not_proven"
        elif auto_use_safe and spec.development_scope:
            classification = "verified_free_development_scope"
        elif auto_use_safe and data_reuse_signal:
            classification = "verified_free_public_data_scope"
        elif auto_use_safe and paid_risk_signal:
            classification = "verified_free_with_guarded_limit"
        elif auto_use_safe:
            classification = "verified_free"
        elif paid_risk_signal:
            classification = "free_signal_but_billing_risk"
        else:
            classification = "free_signal_needs_guard"
        return {
            "classification": classification,
            "auto_use_safe": auto_use_safe,
            "fresh": fresh,
            "free_signal": free_signal,
            "hard_stop_signal": hard_stop_signal,
            "no_card_signal": no_card_signal,
            "paid_risk_signal": paid_risk_signal,
            "data_reuse_signal": data_reuse_signal,
            "development_scope": bool(spec.development_scope),
            "quota": _quota_candidates(joined),
            "matches": {
                "positive": positives[:8],
                "hard_stop": hard_stops[:8],
                "no_card": no_card[:8],
                "paid_risk": paid_risk[:8],
                "data_reuse": data_reuse[:8],
            },
        }

    def _store_source(self, row: Mapping[str, Any], *, ok: bool, error_class: str = "") -> None:
        excerpt = " ".join(str(row.get("text") or "").split())[:3000]
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO source_observations(provider,url,source_kind,fetched_at,http_status,ok,final_url,
                    content_sha256,text_size,excerpt,error_class)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(provider,url) DO UPDATE SET source_kind=excluded.source_kind,fetched_at=excluded.fetched_at,
                    http_status=excluded.http_status,ok=excluded.ok,final_url=excluded.final_url,
                    content_sha256=excluded.content_sha256,text_size=excluded.text_size,excerpt=excluded.excerpt,
                    error_class=excluded.error_class
                """,
                (
                    str(row.get("provider") or ""), str(row.get("url") or ""), str(row.get("kind") or ""), utc_now(),
                    int(row.get("http_status") or 0), int(bool(ok)), str(row.get("final_url") or ""),
                    str(row.get("sha256") or ""), len(str(row.get("text") or "")), excerpt, str(error_class or "")[:120],
                ),
            )

    def _previous_policy(self, provider_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM provider_policy WHERE provider=?", (provider_id,)).fetchone()
        return dict(row) if row else {}

    def _persist_policy(self, spec: ProviderRuleSpec, result: Mapping[str, Any], sources: list[Mapping[str, Any]]) -> dict[str, Any]:
        config = load_config(self.root)
        now_epoch = time.time()
        fingerprint_payload = {
            "provider": spec.provider_id,
            "classification": result.get("classification"),
            "auto_use_safe": bool(result.get("auto_use_safe")),
            "source_hashes": sorted(str(item.get("sha256") or "") for item in sources if item.get("sha256")),
            "quota": list(result.get("quota") or []),
        }
        fingerprint = hashlib.sha256(json.dumps(fingerprint_payload, sort_keys=True).encode("utf-8")).hexdigest()
        previous = self._previous_policy(spec.provider_id)
        evidence = {
            "official_sources": [
                {
                    "url": str(item.get("url") or ""),
                    "final_url": str(item.get("final_url") or ""),
                    "sha256": str(item.get("sha256") or ""),
                    "http_status": int(item.get("http_status") or 0),
                }
                for item in sources
            ],
            "matches": dict(result.get("matches") or {}),
            "notes": spec.notes,
        }
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO provider_policy(provider,label,classification,auto_use_safe,fresh,free_signal,hard_stop_signal,
                    no_card_signal,paid_risk_signal,data_reuse_signal,development_scope,quota_json,evidence_json,
                    policy_fingerprint,checked_at,expires_at_epoch)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(provider) DO UPDATE SET label=excluded.label,classification=excluded.classification,
                    auto_use_safe=excluded.auto_use_safe,fresh=excluded.fresh,free_signal=excluded.free_signal,
                    hard_stop_signal=excluded.hard_stop_signal,no_card_signal=excluded.no_card_signal,
                    paid_risk_signal=excluded.paid_risk_signal,data_reuse_signal=excluded.data_reuse_signal,
                    development_scope=excluded.development_scope,quota_json=excluded.quota_json,
                    evidence_json=excluded.evidence_json,policy_fingerprint=excluded.policy_fingerprint,
                    checked_at=excluded.checked_at,expires_at_epoch=excluded.expires_at_epoch
                """,
                (
                    spec.provider_id, spec.label, str(result.get("classification") or "unknown"),
                    int(bool(result.get("auto_use_safe"))), int(bool(result.get("fresh"))),
                    int(bool(result.get("free_signal"))), int(bool(result.get("hard_stop_signal"))),
                    int(bool(result.get("no_card_signal"))), int(bool(result.get("paid_risk_signal"))),
                    int(bool(result.get("data_reuse_signal"))), int(bool(result.get("development_scope"))),
                    json.dumps(list(result.get("quota") or []), ensure_ascii=False),
                    json.dumps(evidence, ensure_ascii=False, sort_keys=True), fingerprint, utc_now(),
                    now_epoch + config.refresh_hours * 3600.0,
                ),
            )
            old_fingerprint = str(previous.get("policy_fingerprint") or "")
            if old_fingerprint and old_fingerprint != fingerprint:
                connection.execute(
                    "INSERT INTO policy_changes(provider,old_fingerprint,new_fingerprint,old_classification,new_classification,created_at) VALUES(?,?,?,?,?,?)",
                    (
                        spec.provider_id, old_fingerprint, fingerprint,
                        str(previous.get("classification") or ""), str(result.get("classification") or ""), utc_now(),
                    ),
                )
        return self.policy_status(spec.provider_id)

    def refresh_provider(self, provider_id: str, *, force: bool = False) -> dict[str, Any]:
        provider_id = policy_dynamic_value('dyn_1973193eec861cf5e87dbeb0', str(provider_id or "").strip().casefold())
        spec = PROVIDER_MAP.get(provider_id)
        if spec is None:
            raise KeyError(provider_id)
        config = load_config(self.root)
        if not config.enabled:
            return {"provider": provider_id, "classification": "policy_engine_disabled", "auto_use_safe": False}
        current = self.policy_status(provider_id)
        if not force and current.get("fresh"):
            return {**current, "cache_hit": True}
        if spec.local_free:
            result = self._classify(spec, [], fresh=True)
            return {**self._persist_policy(spec, result, []), "cache_hit": False}
        texts: list[str] = []
        sources: list[dict[str, Any]] = []
        errors: list[str] = []
        for source in spec.sources[: config.max_sources_per_provider]:
            try:
                row = self._fetch_source(spec, source, config.request_timeout_seconds)
                self._store_source(row, ok=True)
                texts.append(str(row.get("text") or ""))
                sources.append(row)
            except Exception as exc:
                error = type(exc).__name__ + ":" + str(exc)[:180]
                errors.append(error)
                self._store_source(
                    {"provider": spec.provider_id, "url": source.url, "kind": source.kind, "http_status": 0, "text": ""},
                    ok=False, error_class=type(exc).__name__,
                )
        fresh = bool(texts)
        result = self._classify(spec, texts, fresh=fresh)
        stored = self._persist_policy(spec, result, sources)
        self.publish_resource_evidence(provider_id)
        return {**stored, "errors": errors, "cache_hit": False}

    def policy_status(self, provider_id: str) -> dict[str, Any]:
        provider_id = policy_dynamic_value('dyn_2c2e4eb45ba9551b0ef43176', str(provider_id or "").strip().casefold())
        spec = PROVIDER_MAP.get(provider_id)
        if spec is None:
            raise KeyError(provider_id)
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM provider_policy WHERE provider=?", (provider_id,)).fetchone()
        if not row:
            return {
                "provider": provider_id, "label": spec.label, "classification": "not_checked",
                "auto_use_safe": bool(spec.local_free), "fresh": bool(spec.local_free), "quota": [],
                "checked_at": "", "expires_at_epoch": 0.0,
            }
        value = dict(row)
        expires = float(value.get("expires_at_epoch") or 0.0)
        value["fresh"] = bool(value.get("fresh") and expires > time.time())
        value["auto_use_safe"] = bool(value.get("auto_use_safe") and value["fresh"])
        try:
            value["quota"] = json.loads(value.get("quota_json") or "[]")
        except Exception:
            value["quota"] = []
        try:
            value["evidence"] = json.loads(value.get("evidence_json") or "{}")
        except Exception:
            value["evidence"] = {}
        return value

    def ensure_provider_current(self, provider_id: str) -> dict[str, Any]:
        status = self.policy_status(provider_id)
        if status.get("fresh"):
            return status
        return self.refresh_provider(provider_id, force=True)

    def refresh_stale(self, *, maximum: int = 4) -> dict[str, Any]:
        maximum = max(1, min(int(maximum), len(PROVIDERS)))
        outcomes = []
        for spec in PROVIDERS:
            if len(outcomes) >= maximum:
                break
            status = self.policy_status(spec.provider_id)
            if status.get("fresh"):
                continue
            outcomes.append(self.refresh_provider(spec.provider_id, force=True))
        return self.write_reports(outcomes)

    def refresh_all(self) -> dict[str, Any]:
        outcomes = [self.refresh_provider(spec.provider_id, force=True) for spec in PROVIDERS]
        return self.write_reports(outcomes)

    def publish_resource_evidence(self, provider_id: str) -> dict[str, Any]:
        provider_id = policy_dynamic_value('dyn_f46557f1a3dd8f11d02dcf0b', str(provider_id or "").strip().casefold())
        spec = PROVIDER_MAP.get(provider_id)
        if spec is None:
            return {"ok": False, "reason": "unknown_provider"}
        status = self.policy_status(provider_id)
        resource_db = policy_dynamic_value('dyn_83b9feb872504e07cb20abd6', self.root / "data" / "free_resource_hunter" / "resources.sqlite")
        if not resource_db.is_file():
            return {"ok": False, "reason": "resource_db_missing"}
        connection = sqlite3.connect(resource_db, timeout=20.0)
        try:
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(resources)").fetchall()}
            required = {"resource_id", "name", "provider", "domain", "category", "free_type", "verification_status", "score", "active"}
            if not required.issubset(columns):
                return {"ok": False, "reason": "resource_schema_incompatible"}
            safe = bool(status.get("auto_use_safe"))
            classification = str(status.get("classification") or "unknown")
            free_type = "free_tier" if safe else "unknown"
            if "credits" in " ".join(status.get("quota") or []).casefold():
                free_type = "free_credits" if safe else "unknown"
            verification = "verified" if safe else "review_required"
            primary = spec.sources[0].url if spec.sources else "local://" + provider_id
            domain = spec.domains[0] if spec.domains else "local"
            resource_id = hashlib.sha256(("policy_r452|" + provider_id).encode("utf-8")).hexdigest()
            values: dict[str, Any] = {
                "resource_id": resource_id,
                "name": spec.label + " policy-verified route",
                "provider": spec.label,
                "url": primary,
                "domain": domain,
                "category": spec.category,
                "free_type": free_type,
                "description": "Dynamic official-source zero-cost policy evidence",
                "license_name": "provider_terms",
                "commercial_use": "unknown",
                "adult_content_policy": "provider_terms_apply",
                "api_available": 1,
                "api_key_required": 0 if spec.local_free else 1,
                "registration_required": 0 if spec.local_free else 1,
                "local_capable": 1 if spec.local_free else 0,
                "open_source": 1 if spec.local_free else 0,
                "free_limit": " | ".join(str(x) for x in status.get("quota") or [])[:1000],
                "verification_status": verification,
                "signup_state": "ready" if safe else "human_required",
                "score": float(spec.priority if safe else min(spec.priority, 49)),
                "source_query": "official provider free-tier policy",
                "source_engine": "provider_policy_intelligence_r452",
                "evidence_url": primary,
                "discovered_at": utc_now(),
                "last_verified_at": utc_now(),
                "last_used_at": None,
                "use_count": 0,
                "active": 1,
                "notes": classification,
            }
            selected = [name for name in values if name in columns]
            placeholders = ",".join("?" for _ in selected)
            update = ",".join(f"{name}=excluded.{name}" for name in selected if name != "resource_id")
            connection.execute(
                f"INSERT INTO resources({','.join(selected)}) VALUES({placeholders}) ON CONFLICT(resource_id) DO UPDATE SET {update}",
                [values[name] for name in selected],
            )
            if "resource_capabilities" in {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}:
                for capability in spec.capabilities:
                    connection.execute(
                        "INSERT INTO resource_capabilities(resource_id,capability,confidence,verified) VALUES(?,?,?,?) "
                        "ON CONFLICT(resource_id,capability) DO UPDATE SET confidence=excluded.confidence,verified=excluded.verified",
                        (resource_id, capability, 0.99 if safe else 0.50, int(safe)),
                    )
            connection.commit()
            return {"ok": True, "resource_id": resource_id, "verified_free": safe, "classification": classification}
        finally:
            connection.close()

    def publish_all_resource_evidence(self) -> list[dict[str, Any]]:
        return [self.publish_resource_evidence(spec.provider_id) for spec in PROVIDERS]

    def provider_rows(self) -> list[dict[str, Any]]:
        output = []
        for spec in PROVIDERS:
            status = self.policy_status(spec.provider_id)
            output.append({
                "provider": spec.provider_id,
                "label": spec.label,
                "category": spec.category,
                "classification": status.get("classification"),
                "auto_use_safe": bool(status.get("auto_use_safe")),
                "fresh": bool(status.get("fresh")),
                "quota": list(status.get("quota") or []),
                "checked_at": status.get("checked_at") or "",
                "development_scope": bool(status.get("development_scope")),
                "data_reuse_signal": bool(status.get("data_reuse_signal")),
                "official_sources": [source.url for source in spec.sources],
                "capabilities": list(spec.capabilities),
            })
        return output

    def write_reports(self, outcomes: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
        rows = self.provider_rows()
        config = load_config(self.root)
        changes = []
        with self._connection() as connection:
            for row in connection.execute("SELECT * FROM policy_changes ORDER BY change_id DESC LIMIT 50").fetchall():
                changes.append(dict(row))
        payload = {
            "version": VERSION,
            "generated_at": utc_now(),
            "provider_count": len(rows),
            "fresh_count": sum(1 for row in rows if row["fresh"]),
            "auto_use_safe_count": sum(1 for row in rows if row["auto_use_safe"]),
            "providers": rows,
            "recent_changes": changes,
            "refresh_outcomes": list(outcomes or []),
            "policy": asdict(config),
            "contracts": {
                "official_public_get_only": True,
                "login_performed": False,
                "credentials_sent_to_policy_pages": False,
                "terms_accepted_automatically": False,
                "automatic_spend": False,
                "automatic_plan_upgrade": False,
                "automatic_payment_method": False,
                "auto_use_verified_zero_cost": True,
            },
        }
        _atomic_json(report_path(self.root), payload)
        handoff = {
            "version": VERSION,
            "generated_at": payload["generated_at"],
            "state": "zero_cost_policy_ready_for_broker",
            "auto_use_safe_providers": [row["provider"] for row in rows if row["auto_use_safe"]],
            "blocked_or_unproven_providers": [row["provider"] for row in rows if not row["auto_use_safe"]],
            "provider_policy": rows,
            "automatic_spend": False,
            "automatic_plan_upgrade": False,
        }
        _atomic_json(handoff_path(self.root), handoff)
        return payload

    def summary(self) -> dict[str, Any]:
        rows = self.provider_rows()
        return {
            "version": VERSION,
            "providers": rows,
            "provider_count": len(rows),
            "fresh_count": sum(1 for row in rows if row["fresh"]),
            "auto_use_safe_count": sum(1 for row in rows if row["auto_use_safe"]),
            "config": asdict(load_config(self.root)),
        }
