from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request

from dataclasses import asdict, dataclass
from typing import Any

from novelfinder.services.market_intelligence_foundation_a1 import (
    MarketIntelligenceFoundation,
    MarketTick,
)


VERSION = "A1.1-binance-spot-public-market-data"

BASE_URL = "https://api.binance.com"

REAL_TRADING_ALLOWED = False
PRIVATE_ENDPOINTS_ALLOWED = False
API_KEY_REQUIRED = False
AUTOMATIC_PAID_ALLOWED = False

DEFAULT_TIMEOUT_SECONDS = 8.0

ALLOWED_INTERVALS = {
    "1m",
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
}


@dataclass
class PublicMarketSnapshot:
    symbol: str
    price: float
    bid: float
    ask: float
    spread_ratio: float
    timestamp: float


class BinancePublicMarketData:
    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        try:
            parsed = urllib.parse.urlsplit(str(base_url or "").strip())
            port = parsed.port
        except (TypeError, ValueError):
            raise ValueError("INVALID_BASE_URL") from None
        if (
            parsed.scheme.casefold() != "https"
            or (parsed.hostname or "").casefold() != "api.binance.com"
            or parsed.username is not None
            or parsed.password is not None
            or port not in (None, 443)
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("INVALID_BASE_URL")
        self.base_url = BASE_URL
        self.timeout_seconds = max(1.0, float(timeout_seconds))

    @staticmethod
    def normalize_symbol(symbol: str) -> str:
        clean = (
            str(symbol)
            .strip()
            .upper()
            .replace("/", "")
            .replace("-", "")
            .replace("_", "")
        )

        if not clean:
            raise ValueError("EMPTY_SYMBOL")

        if not clean.isalnum():
            raise ValueError("INVALID_SYMBOL")

        return clean

    def _get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        query = ""

        if params:
            query = "?" + urllib.parse.urlencode(params)

        url = self.base_url + path + query

        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "NovelFinder-MarketIntelligence/"
                    + VERSION
                ),
                "Accept": "application/json",
            },
            method="GET",
        )

        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout_seconds,
            ) as response:

                if response.status != 200:
                    raise RuntimeError(
                        f"HTTP_STATUS_{response.status}"
                    )

                body = response.read()

        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"HTTP_ERROR_{exc.code}"
            ) from exc

        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"NETWORK_ERROR_{exc.reason}"
            ) from exc

        try:
            return json.loads(body.decode("utf-8"))

        except Exception as exc:
            raise RuntimeError(
                "INVALID_JSON_RESPONSE"
            ) from exc

    def ticker_price(self, symbol: str) -> float:
        symbol = self.normalize_symbol(symbol)

        payload = self._get_json(
            "/api/v3/ticker/price",
            {"symbol": symbol},
        )

        price = float(payload["price"])

        if not math.isfinite(price) or price <= 0:
            raise RuntimeError("INVALID_TICKER_PRICE")

        return price

    def book_ticker(
        self,
        symbol: str,
    ) -> PublicMarketSnapshot:
        symbol = self.normalize_symbol(symbol)

        payload = self._get_json(
            "/api/v3/ticker/bookTicker",
            {"symbol": symbol},
        )

        bid = float(payload["bidPrice"])
        ask = float(payload["askPrice"])

        if (
            not math.isfinite(bid)
            or not math.isfinite(ask)
            or bid <= 0
            or ask <= 0
            or ask < bid
        ):
            raise RuntimeError("INVALID_BOOK_TICKER")

        midpoint = (bid + ask) / 2.0

        spread_ratio = (
            (ask - bid) / midpoint
            if midpoint > 0
            else 0.0
        )

        return PublicMarketSnapshot(
            symbol=symbol,
            price=midpoint,
            bid=bid,
            ask=ask,
            spread_ratio=spread_ratio,
            timestamp=time.time(),
        )

    def klines(
        self,
        symbol: str,
        *,
        interval: str = "1m",
        limit: int = 60,
    ) -> list[list[Any]]:
        symbol = self.normalize_symbol(symbol)

        interval = str(interval).strip()

        if interval not in ALLOWED_INTERVALS:
            raise ValueError(
                f"INTERVAL_NOT_ALLOWED={interval}"
            )

        limit = max(8, min(int(limit), 500))

        payload = self._get_json(
            "/api/v3/klines",
            {
                "symbol": symbol,
                "interval": interval,
                "limit": limit,
            },
        )

        if not isinstance(payload, list):
            raise RuntimeError("INVALID_KLINES_PAYLOAD")

        if len(payload) < 8:
            raise RuntimeError("INSUFFICIENT_KLINES")

        return payload

    def market_ticks(
        self,
        symbol: str,
        *,
        interval: str = "1m",
        limit: int = 60,
    ) -> list[MarketTick]:
        symbol = self.normalize_symbol(symbol)

        candles = self.klines(
            symbol,
            interval=interval,
            limit=limit,
        )

        book = self.book_ticker(symbol)

        ticks: list[MarketTick] = []

        for index, row in enumerate(candles):
            if not isinstance(row, list) or len(row) < 6:
                raise RuntimeError("INVALID_KLINE_ROW")

            open_time_ms = int(row[0])
            close_price = float(row[4])
            volume = float(row[5])

            if (
                not math.isfinite(close_price)
                or close_price <= 0
            ):
                raise RuntimeError(
                    "INVALID_KLINE_CLOSE_PRICE"
                )

            if not math.isfinite(volume) or volume < 0:
                volume = 0.0

            is_last = index == len(candles) - 1

            ticks.append(
                MarketTick(
                    timestamp=open_time_ms / 1000.0,
                    symbol=symbol,
                    price=close_price,
                    volume=volume,
                    bid=book.bid if is_last else None,
                    ask=book.ask if is_last else None,
                )
            )

        return ticks


class RealMarketPaperAnalyzer:
    def __init__(self) -> None:
        self.market_data = BinancePublicMarketData()
        self.foundation = MarketIntelligenceFoundation()

    def analyze(
        self,
        symbol: str,
        *,
        interval: str = "1m",
        limit: int = 60,
        cash: float = 100.0,
    ) -> dict[str, Any]:

        ticks = self.market_data.market_ticks(
            symbol,
            interval=interval,
            limit=limit,
        )

        result = self.foundation.evaluate(
            ticks,
            cash=float(cash),
            requested_real_trading=False,
        )

        result["market_data"] = {
            "source": "BINANCE_SPOT_PUBLIC",
            "symbol": symbol,
            "interval": interval,
            "samples": len(ticks),
            "network_used": True,
            "private_endpoint_used": False,
            "api_key_used": False,
            "order_execution": False,
        }

        return result


def network_self_test(
    symbol: str = "BTCUSDT",
) -> dict[str, Any]:
    analyzer = RealMarketPaperAnalyzer()

    result = analyzer.analyze(
        symbol,
        interval="1m",
        limit=30,
        cash=100.0,
    )

    state = result["market_state"]

    assert state["price"] > 0

    assert result["real_trading_allowed"] is False

    assert (
        result["market_data"]["private_endpoint_used"]
        is False
    )

    assert (
        result["market_data"]["api_key_used"]
        is False
    )

    assert (
        result["market_data"]["order_execution"]
        is False
    )

    return {
        "status": "PASS",
        "version": VERSION,
        "symbol": symbol,
        "price": state["price"],
        "regime": state["regime"],
        "momentum": state["momentum"],
        "volatility": state["volatility"],
        "entropy": state["entropy"],
        "fused": result["fused"],
        "capital_decision": result["capital_decision"],
        "safety_vetoes": result["safety_vetoes"],
        "network_used": True,
        "api_key_used": False,
        "private_endpoint_used": False,
        "real_trading": False,
        "order_execution": False,
    }


def main() -> int:
    payload = network_self_test()
    print(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
