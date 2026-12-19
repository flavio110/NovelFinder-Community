"""Public read-only market queries for NovelFinder GSI."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
import json
import requests

BINANCE_MARKET_DATA_BASE = "https://data-api.binance.vision"
CVM_DATASTORE_BASE = "https://dados.cvm.gov.br/api/3/action"
B3_PUBLIC_DATA_URL = "https://www.b3.com.br/en_us/data/hub-de-dados-publicos/"
_HTTP_TIMEOUT_SECONDS = 8
_MAX_SYMBOLS = 12

@dataclass(frozen=True)
class MarketSource:
    key: str
    label: str
    purpose: str
    url: str
    access: str

SOURCES = (
    MarketSource("binance", "Binance Spot", "Cotações e candles públicos de cripto", "https://data-api.binance.vision", "Público, sem chave"),
    MarketSource("b3", "B3 Dados Públicos", "Séries e arquivos públicos de mercado brasileiro", B3_PUBLIC_DATA_URL, "Público; dados em tempo real possuem licença"),
    MarketSource("cvm", "CVM Dados Abertos", "Documentos e informes regulatórios de FIIs", "https://dados.cvm.gov.br/dataset/", "Público, sem chave"),
)

def market_sources() -> list[dict[str, str]]:
    return [source.__dict__.copy() for source in SOURCES]

def _clean_symbol(value: str, *, allowed: str) -> str:
    return "".join(char for char in str(value or "").upper().strip() if char in allowed)[:24]

def _get_json(url: str, *, params: dict[str, Any] | None = None, http_get: Callable[..., Any] = requests.get) -> Any:
    response = http_get(url, params=params, headers={"Accept": "application/json", "User-Agent": "NovelFinder-GSI-Market/1.0"}, timeout=_HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()

def _error(source: str, code: str, detail: str = "") -> dict[str, Any]:
    return {"ok": False, "source": source, "error": code, "detail": detail[:240]}

def binance_quote(symbol: str, *, http_get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    """Public 24h Binance Spot stats. It never calls account or trade endpoints."""
    pair = _clean_symbol(symbol, allowed="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    if not pair: return _error("Binance Spot", "INVALID_SYMBOL", "Informe um par como BTCUSDT ou ETHUSDT.")
    try:
        raw = _get_json(BINANCE_MARKET_DATA_BASE + "/api/v3/ticker/24hr", params={"symbol": pair}, http_get=http_get)
        return {"ok": True, "source": "Binance Spot (dados públicos)", "symbol": pair, "price": float(raw["lastPrice"]), "change_percent_24h": float(raw["priceChangePercent"]), "high_24h": float(raw["highPrice"]), "low_24h": float(raw["lowPrice"]), "volume_base_24h": float(raw["volume"]), "volume_quote_24h": float(raw["quoteVolume"]), "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "execution": "read_only"}
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        return _error("Binance Spot", type(exc).__name__, str(exc))

def binance_candles(symbol: str, *, interval: str = "1d", limit: int = 30, http_get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    pair = _clean_symbol(symbol, allowed="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
    safe_interval = interval if interval in {"1h", "4h", "1d", "1w"} else "1d"
    safe_limit = max(2, min(int(limit), 90))
    if not pair: return _error("Binance Spot", "INVALID_SYMBOL")
    try:
        raw = _get_json(BINANCE_MARKET_DATA_BASE + "/api/v3/klines", params={"symbol": pair, "interval": safe_interval, "limit": safe_limit}, http_get=http_get)
        rows = [{"data": datetime.fromtimestamp(int(item[0]) / 1000, tz=timezone.utc).date().isoformat(), "fechamento": float(item[4])} for item in raw if isinstance(item, list) and len(item) > 4]
        return {"ok": True, "source": "Binance Spot (dados públicos)", "symbol": pair, "interval": safe_interval, "rows": rows, "execution": "read_only"}
    except (requests.RequestException, ValueError, TypeError, IndexError) as exc:
        return _error("Binance Spot", type(exc).__name__, str(exc))

def binance_watchlist_quotes(entries: list[dict[str, str]], *, http_get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    """Refresh only crypto symbols from the local list after an explicit user action."""
    pairs = [str(item.get("symbol") or "") for item in entries if str(item.get("market") or "").casefold() == "crypto"][:_MAX_SYMBOLS]
    quotes = [binance_quote(pair, http_get=http_get) for pair in pairs]
    rows = [{"par": item.get("symbol"), "último preço": item.get("price"), "variação 24h (%)": item.get("change_percent_24h"), "fonte": item.get("source")} for item in quotes if item.get("ok")]
    failures = [{"par": item.get("symbol"), "erro": item.get("error")} for item in quotes if not item.get("ok")]
    return {"ok": not failures, "rows": rows, "failures": failures, "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "execution": "read_only"}

def cvm_search_fii(query: str, *, http_get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    search = str(query or "").strip()[:100]
    if not search: return _error("CVM Dados Abertos", "EMPTY_QUERY", "Informe um termo, por exemplo: informe mensal FII.")
    try:
        raw = _get_json(CVM_DATASTORE_BASE + "/package_search", params={"q": f"FII {search}", "rows": 8}, http_get=http_get)
        datasets = [{"titulo": str(item.get("title") or item.get("name") or "Conjunto CVM"), "url": "https://dados.cvm.gov.br/dataset/" + str(item.get("name") or ""), "descricao": str(item.get("notes") or "")[:260]} for item in ((raw.get("result") or {}).get("results") or [])[:8]]
        return {"ok": True, "source": "CVM Dados Abertos", "query": search, "datasets": datasets, "execution": "read_only"}
    except (requests.RequestException, ValueError, TypeError) as exc:
        return _error("CVM Dados Abertos", type(exc).__name__, str(exc))

def normalize_b3_symbol(value: str) -> str:
    return _clean_symbol(value, allowed="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def cvm_watchlist_documents(entries: list[dict[str, str]], *, http_get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    """Search CVM's catalog for FII codes from the local list after an explicit user action."""
    symbols = [str(item.get("symbol") or "") for item in entries if str(item.get("market") or "").casefold() == "fii"][:_MAX_SYMBOLS]
    results = [cvm_search_fii(symbol, http_get=http_get) for symbol in symbols]
    rows: list[dict[str, str]] = []
    failures: list[dict[str, str]] = []
    for symbol, result in zip(symbols, results):
        if not result.get("ok"):
            failures.append({"código": symbol, "erro": str(result.get("error") or "erro desconhecido")})
            continue
        for dataset in result.get("datasets") or []:
            rows.append({"código": symbol, "documento": str(dataset.get("titulo") or "Conjunto CVM"), "url": str(dataset.get("url") or ""), "descrição": str(dataset.get("descricao") or "")})
    return {"ok": not failures, "rows": rows, "failures": failures, "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "execution": "read_only"}

def _clean_watchlist_entries(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    clean: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in entries[:_MAX_SYMBOLS]:
        market = str(item.get("market") or "").strip().casefold()
        symbol = normalize_b3_symbol(str(item.get("symbol") or ""))
        identity = (market, symbol)
        if market in {"b3", "fii", "crypto"} and symbol and identity not in seen:
            clean.append({"market": market, "symbol": symbol})
            seen.add(identity)
    return clean


def read_watchlist(path: str) -> dict[str, Any]:
    """Load only the local observation list. Missing or invalid files fail closed."""
    try:
        with open(path, encoding="utf-8") as source:
            raw = json.load(source)
        entries = raw.get("entries") if isinstance(raw, dict) else []
        return {"ok": True, "entries": _clean_watchlist_entries(entries if isinstance(entries, list) else []), "execution": "local_preference_only"}
    except FileNotFoundError:
        return {"ok": True, "entries": [], "execution": "local_preference_only"}
    except (OSError, ValueError, TypeError) as exc:
        return _error("Lista local", type(exc).__name__, str(exc))


def write_watchlist(path: str, entries: list[dict[str, str]]) -> dict[str, Any]:
    """Save ticker symbols only; never stores holdings, balances, credentials, or orders."""
    clean = _clean_watchlist_entries(entries)
    from novelfinder.services.safe_io import atomic_write_text

    atomic_write_text(
        path,
        json.dumps({"version": 1, "entries": clean}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"ok": True, "entries": clean, "execution": "local_preference_only"}

def remove_watchlist_entry(path: str, *, market: str, symbol: str) -> dict[str, Any]:
    """Remove one normalized observation entry from the local list."""
    current = read_watchlist(path)
    if not current.get("ok"):
        return current
    target = (str(market or "").casefold(), normalize_b3_symbol(symbol))
    retained = [item for item in current.get("entries") or [] if (item.get("market"), item.get("symbol")) != target]
    if len(retained) == len(current.get("entries") or []):
        return {"ok": False, "error": "ENTRY_NOT_FOUND", "entries": retained, "execution": "local_preference_only"}
    return write_watchlist(path, retained)
