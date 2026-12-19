from __future__ import annotations

import argparse
import json
import math
import statistics
import time

from dataclasses import asdict, dataclass
from typing import Any

from novelfinder.services.market_intelligence_foundation_a1 import (
    MarketIntelligenceFoundation,
)
from novelfinder.services.market_data_binance_spot_a11 import (
    BinancePublicMarketData,
)


VERSION = "A1.2-multi-asset-opportunity-scanner"

REAL_TRADING_ALLOWED = False
ORDER_EXECUTION_ALLOWED = False
PRIVATE_ENDPOINTS_ALLOWED = False
API_KEY_REQUIRED = False
AUTOMATIC_PAID_ALLOWED = False

DEFAULT_SYMBOLS = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
)


@dataclass
class Opportunity:
    symbol: str
    price: float
    regime: str
    action: str
    fused_score: float
    confidence: float
    volatility: float
    momentum: float
    acceleration: float
    entropy: float
    spread_ratio: float
    volume_pressure: float
    allocation: float
    vetoes: list[str]
    opportunity_score: float
    rank: int = 0


class OpportunityScorer:
    @staticmethod
    def score(result: dict[str, Any]) -> float:
        state = result["market_state"]
        fused = result["fused"]
        decision = result["capital_decision"]

        fused_score = float(fused["score"])
        confidence = float(fused["confidence"])

        volatility = abs(float(state["volatility"]))
        spread = abs(float(state["spread_ratio"]))
        entropy = float(state["entropy"])
        volume_pressure = float(state["volume_pressure"])

        action = str(decision["action"])

        if action == "BUY":
            direction_weight = 1.0
        elif action == "SELL":
            direction_weight = 0.45
        else:
            direction_weight = 0.15

        edge = abs(fused_score) * confidence

        information_quality = (
            0.55
            + (1.0 - max(0.0, min(1.0, entropy))) * 0.25
            + min(0.20, abs(volume_pressure) * 0.10)
        )

        volatility_penalty = min(0.55, volatility * 12.0)
        spread_penalty = min(0.60, spread * 20.0)

        quality = (
            edge
            * information_quality
            * direction_weight
            * (1.0 - volatility_penalty)
            * (1.0 - spread_penalty)
        )

        if result.get("safety_vetoes"):
            quality *= 0.05

        if action == "HOLD":
            quality *= 0.30

        if not math.isfinite(quality):
            return 0.0

        return max(0.0, quality)


class MultiAssetOpportunityScanner:
    def __init__(
        self,
        *,
        symbols: tuple[str, ...] = DEFAULT_SYMBOLS,
    ) -> None:
        self.symbols = tuple(symbols)
        self.market = BinancePublicMarketData()
        self.foundation = MarketIntelligenceFoundation()
        self.scorer = OpportunityScorer()

    def analyze_symbol(
        self,
        symbol: str,
        *,
        interval: str,
        limit: int,
        cash: float,
    ) -> Opportunity:

        ticks = self.market.market_ticks(
            symbol,
            interval=interval,
            limit=limit,
        )

        result = self.foundation.evaluate(
            ticks,
            cash=cash,
            requested_real_trading=False,
        )

        state = result["market_state"]
        fused = result["fused"]
        decision = result["capital_decision"]

        return Opportunity(
            symbol=symbol,
            price=float(state["price"]),
            regime=str(state["regime"]),
            action=str(decision["action"]),
            fused_score=float(fused["score"]),
            confidence=float(fused["confidence"]),
            volatility=float(state["volatility"]),
            momentum=float(state["momentum"]),
            acceleration=float(state["acceleration"]),
            entropy=float(state["entropy"]),
            spread_ratio=float(state["spread_ratio"]),
            volume_pressure=float(state["volume_pressure"]),
            allocation=float(decision["allocation"]),
            vetoes=list(result.get("safety_vetoes") or []),
            opportunity_score=float(
                self.scorer.score(result)
            ),
        )

    def scan(
        self,
        *,
        interval: str = "1m",
        limit: int = 45,
        cash: float = 100.0,
    ) -> dict[str, Any]:

        opportunities: list[Opportunity] = []
        failures: list[dict[str, str]] = []

        started = time.time()

        for symbol in self.symbols:
            try:
                item = self.analyze_symbol(
                    symbol,
                    interval=interval,
                    limit=limit,
                    cash=cash,
                )
                opportunities.append(item)

            except Exception as exc:
                failures.append(
                    {
                        "symbol": symbol,
                        "error": (
                            f"{type(exc).__name__}: {exc}"
                        ),
                    }
                )

        opportunities.sort(
            key=lambda item: item.opportunity_score,
            reverse=True,
        )

        for index, item in enumerate(
            opportunities,
            start=1,
        ):
            item.rank = index

        buy_candidates = [
            item
            for item in opportunities
            if (
                item.action == "BUY"
                and item.allocation > 0
                and not item.vetoes
            )
        ]

        if buy_candidates:
            best = buy_candidates[0]

            market_decision = {
                "action": "BUY_CANDIDATE",
                "symbol": best.symbol,
                "allocation": best.allocation,
                "confidence": best.confidence,
                "opportunity_score": (
                    best.opportunity_score
                ),
                "reason": (
                    "BEST_APPROVED_PAPER_CANDIDATE"
                ),
            }

        else:
            best = opportunities[0] if opportunities else None

            market_decision = {
                "action": "DO_NOT_BUY",
                "symbol": (
                    best.symbol if best else None
                ),
                "allocation": 0.0,
                "confidence": (
                    best.confidence if best else 0.0
                ),
                "opportunity_score": (
                    best.opportunity_score
                    if best
                    else 0.0
                ),
                "reason": "NO_APPROVED_BUY_EDGE",
            }

        regimes: dict[str, int] = {}

        for item in opportunities:
            regimes[item.regime] = (
                regimes.get(item.regime, 0) + 1
            )

        scores = [
            item.opportunity_score
            for item in opportunities
        ]

        return {
            "status": (
                "PASS"
                if opportunities
                else "NO_MARKET_DATA"
            ),
            "version": VERSION,
            "mode": "REAL_DATA_PAPER_DECISION_ONLY",
            "symbols_requested": list(self.symbols),
            "symbols_analyzed": len(opportunities),
            "failures": failures,
            "interval": interval,
            "samples_per_symbol": limit,
            "scan_seconds": round(
                time.time() - started,
                6,
            ),
            "market_regimes": regimes,
            "score_statistics": {
                "maximum": (
                    max(scores)
                    if scores
                    else 0.0
                ),
                "minimum": (
                    min(scores)
                    if scores
                    else 0.0
                ),
                "mean": (
                    statistics.fmean(scores)
                    if scores
                    else 0.0
                ),
            },
            "ranking": [
                asdict(item)
                for item in opportunities
            ],
            "market_decision": market_decision,
            "network_used": True,
            "public_market_data_only": True,
            "api_key_used": False,
            "private_endpoint_used": False,
            "real_trading": False,
            "order_execution": False,
            "automatic_paid": False,
        }


def self_test() -> dict[str, Any]:
    scanner = MultiAssetOpportunityScanner()

    result = scanner.scan(
        interval="1m",
        limit=30,
        cash=100.0,
    )

    assert result["symbols_analyzed"] >= 1
    assert result["ranking"]

    ranks = [
        int(item["rank"])
        for item in result["ranking"]
    ]

    assert ranks == list(
        range(1, len(ranks) + 1)
    )

    scores = [
        float(item["opportunity_score"])
        for item in result["ranking"]
    ]

    assert scores == sorted(
        scores,
        reverse=True,
    )

    assert result["real_trading"] is False
    assert result["order_execution"] is False
    assert result["api_key_used"] is False
    assert result["private_endpoint_used"] is False
    assert result["automatic_paid"] is False

    decision = result["market_decision"]

    if decision["action"] == "BUY_CANDIDATE":
        assert decision["allocation"] <= 25.0 + 1e-9
    else:
        assert decision["allocation"] == 0.0

    return result


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--interval",
        default="1m",
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=30,
    )

    parser.add_argument(
        "--cash",
        type=float,
        default=100.0,
    )

    args = parser.parse_args()

    scanner = MultiAssetOpportunityScanner()

    payload = scanner.scan(
        interval=args.interval,
        limit=args.limit,
        cash=args.cash,
    )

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
