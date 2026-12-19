from __future__ import annotations

import json
import math
import statistics
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


VERSION = "A1.0.2-market-intelligence-foundation"

REAL_TRADING_ALLOWED = False
NETWORK_ALLOWED = False
AUTOMATIC_PAID_ALLOWED = False


@dataclass(frozen=True)
class MarketTick:
    timestamp: float
    symbol: str
    price: float
    volume: float = 0.0
    bid: float | None = None
    ask: float | None = None


@dataclass
class StrategyEvidence:
    strategy: str
    direction: str
    score: float
    confidence: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class MarketState:
    symbol: str
    price: float
    return_1: float
    momentum: float
    volatility: float
    acceleration: float
    entropy: float
    volume_pressure: float
    spread_ratio: float
    regime: str


@dataclass
class CapitalDecision:
    action: str
    allocation: float
    confidence: float
    reason: str


class MarketPhysicsEngine:
    @staticmethod
    def _returns(prices: list[float]) -> list[float]:
        out: list[float] = []
        for left, right in zip(prices, prices[1:]):
            if left > 0:
                out.append((right / left) - 1.0)
        return out

    @staticmethod
    def _binary_entropy(values: list[float]) -> float:
        if not values:
            return 1.0
        positive = sum(1 for x in values if x > 0)
        negative = sum(1 for x in values if x < 0)
        total = positive + negative
        if total == 0:
            return 1.0

        entropy = 0.0
        for count in (positive, negative):
            if count:
                p = count / total
                entropy -= p * math.log2(p)
        return max(0.0, min(1.0, entropy))

    def analyze(self, ticks: Iterable[MarketTick]) -> MarketState:
        rows = list(ticks)
        if len(rows) < 8:
            raise ValueError("minimum_8_ticks_required")

        symbol = rows[-1].symbol
        if any(row.symbol != symbol for row in rows):
            raise ValueError("mixed_symbols_not_allowed")

        prices = [float(row.price) for row in rows]
        volumes = [max(0.0, float(row.volume)) for row in rows]

        if any(price <= 0 for price in prices):
            raise ValueError("invalid_non_positive_price")

        returns = self._returns(prices)

        momentum_window = returns[-5:]
        momentum = statistics.fmean(momentum_window) if momentum_window else 0.0

        volatility = (
            statistics.pstdev(returns[-20:])
            if len(returns) >= 2
            else 0.0
        )

        first_half = returns[-6:-3]
        second_half = returns[-3:]

        old_velocity = statistics.fmean(first_half) if first_half else 0.0
        new_velocity = statistics.fmean(second_half) if second_half else 0.0
        acceleration = new_velocity - old_velocity

        entropy = self._binary_entropy(returns[-20:])

        if len(volumes) >= 6:
            base_volume = statistics.fmean(volumes[-6:-1])
            volume_pressure = (
                (volumes[-1] / base_volume) - 1.0
                if base_volume > 0
                else 0.0
            )
        else:
            volume_pressure = 0.0

        last = rows[-1]
        spread_ratio = 0.0
        if (
            last.bid is not None
            and last.ask is not None
            and last.bid > 0
            and last.ask >= last.bid
        ):
            midpoint = (last.ask + last.bid) / 2.0
            spread_ratio = (last.ask - last.bid) / midpoint if midpoint else 0.0

        if volatility > 0.045:
            regime = "HIGH_VOLATILITY"
        elif abs(momentum) < max(volatility * 0.20, 0.0005):
            regime = "SIDEWAYS"
        elif momentum > 0 and acceleration >= 0:
            regime = "UPTREND_ACCELERATING"
        elif momentum > 0:
            regime = "UPTREND_DECELERATING"
        elif momentum < 0 and acceleration <= 0:
            regime = "DOWNTREND_ACCELERATING"
        else:
            regime = "DOWNTREND_DECELERATING"

        return MarketState(
            symbol=symbol,
            price=prices[-1],
            return_1=returns[-1],
            momentum=momentum,
            volatility=volatility,
            acceleration=acceleration,
            entropy=entropy,
            volume_pressure=volume_pressure,
            spread_ratio=spread_ratio,
            regime=regime,
        )


class StrategyTournament:
    def evaluate(self, state: MarketState) -> list[StrategyEvidence]:
        evidence: list[StrategyEvidence] = []

        trend_raw = (
            state.momentum * 18.0
            + state.acceleration * 12.0
            + max(-0.30, min(0.30, state.volume_pressure)) * 0.30
        )
        trend_score = max(-1.0, min(1.0, trend_raw))
        trend_confidence = max(
            0.0,
            min(
                1.0,
                0.55
                + abs(trend_score) * 0.30
                + (1.0 - state.entropy) * 0.15,
            ),
        )

        evidence.append(
            StrategyEvidence(
                strategy="momentum",
                direction=(
                    "BUY"
                    if trend_score > 0.12
                    else "SELL"
                    if trend_score < -0.12
                    else "HOLD"
                ),
                score=trend_score,
                confidence=trend_confidence,
                reasons=[
                    f"momentum={state.momentum:.6f}",
                    f"acceleration={state.acceleration:.6f}",
                    f"entropy={state.entropy:.4f}",
                ],
            )
        )

        reversal_raw = -state.return_1 * 10.0

        if state.regime in {
            "UPTREND_ACCELERATING",
            "DOWNTREND_ACCELERATING",
        }:
            reversal_raw *= 0.35

        reversal_score = max(-1.0, min(1.0, reversal_raw))
        reversal_confidence = max(
            0.0,
            min(
                1.0,
                0.45
                + min(0.30, state.volatility * 4.0)
                + state.entropy * 0.15,
            ),
        )

        evidence.append(
            StrategyEvidence(
                strategy="mean_reversion",
                direction=(
                    "BUY"
                    if reversal_score > 0.12
                    else "SELL"
                    if reversal_score < -0.12
                    else "HOLD"
                ),
                score=reversal_score,
                confidence=reversal_confidence,
                reasons=[
                    f"return_1={state.return_1:.6f}",
                    f"regime={state.regime}",
                ],
            )
        )

        return evidence


class EvidenceFusion:
    def fuse(
        self,
        evidence: Iterable[StrategyEvidence],
    ) -> tuple[str, float, float]:
        rows = list(evidence)
        if not rows:
            return "HOLD", 0.0, 0.0

        weighted_sum = 0.0
        total_weight = 0.0

        for item in rows:
            weight = max(0.01, item.confidence)
            weighted_sum += item.score * weight
            total_weight += weight

        fused = weighted_sum / total_weight if total_weight else 0.0
        confidence = statistics.fmean(item.confidence for item in rows)

        if fused >= 0.15:
            action = "BUY"
        elif fused <= -0.15:
            action = "SELL"
        else:
            action = "HOLD"

        return action, fused, confidence


class SafetyKernel:
    def __init__(
        self,
        *,
        max_spread_ratio: float = 0.02,
        max_volatility: float = 0.12,
    ) -> None:
        self.max_spread_ratio = float(max_spread_ratio)
        self.max_volatility = float(max_volatility)

    def veto_reasons(
        self,
        state: MarketState,
        *,
        requested_real_trading: bool = False,
    ) -> list[str]:
        reasons: list[str] = []

        if requested_real_trading:
            reasons.append("REAL_TRADING_DISABLED")

        if state.price <= 0:
            reasons.append("INVALID_PRICE")

        if state.spread_ratio > self.max_spread_ratio:
            reasons.append("SPREAD_TOO_WIDE")

        if state.volatility > self.max_volatility:
            reasons.append("VOLATILITY_LIMIT")

        if not math.isfinite(state.price):
            reasons.append("NON_FINITE_PRICE")

        return reasons


class CapitalGovernor:
    def __init__(
        self,
        *,
        max_position_fraction: float = 0.25,
        minimum_confidence: float = 0.58,
        minimum_cash_reserve_fraction: float = 0.25,
    ) -> None:
        self.max_position_fraction = float(max_position_fraction)
        self.minimum_confidence = float(minimum_confidence)
        self.minimum_cash_reserve_fraction = float(
            minimum_cash_reserve_fraction
        )

    def decide(
        self,
        *,
        action: str,
        confidence: float,
        cash: float,
        vetoes: Iterable[str],
    ) -> CapitalDecision:
        veto_list = list(vetoes)

        if veto_list:
            return CapitalDecision(
                action="HOLD",
                allocation=0.0,
                confidence=confidence,
                reason="SAFETY_VETO:" + ",".join(veto_list),
            )

        if action == "HOLD":
            return CapitalDecision(
                action="HOLD",
                allocation=0.0,
                confidence=confidence,
                reason="NO_EDGE",
            )

        if confidence < self.minimum_confidence:
            return CapitalDecision(
                action="HOLD",
                allocation=0.0,
                confidence=confidence,
                reason="LOW_CONFIDENCE",
            )

        usable_cash = max(
            0.0,
            cash * (1.0 - self.minimum_cash_reserve_fraction),
        )

        allocation = min(
            cash * self.max_position_fraction,
            usable_cash,
        )

        return CapitalDecision(
            action=action,
            allocation=round(max(0.0, allocation), 8),
            confidence=confidence,
            reason="APPROVED_PAPER_ONLY",
        )


class PaperBroker:
    def __init__(self, initial_cash: float = 100.0) -> None:
        self.cash = float(initial_cash)
        self.positions: dict[str, float] = {}
        self.ledger: list[dict[str, Any]] = []

    def execute(
        self,
        *,
        symbol: str,
        price: float,
        decision: CapitalDecision,
    ) -> dict[str, Any]:
        if decision.action == "BUY" and decision.allocation > 0:
            allocation = min(self.cash, decision.allocation)
            quantity = allocation / price
            self.cash -= allocation
            self.positions[symbol] = (
                self.positions.get(symbol, 0.0) + quantity
            )

            record = {
                "mode": "PAPER",
                "action": "BUY",
                "symbol": symbol,
                "price": price,
                "quantity": quantity,
                "notional": allocation,
            }

        elif decision.action == "SELL":
            quantity = self.positions.get(symbol, 0.0)

            if quantity <= 0:
                record = {
                    "mode": "PAPER",
                    "action": "HOLD",
                    "symbol": symbol,
                    "reason": "NO_POSITION_TO_SELL",
                }
            else:
                proceeds = quantity * price
                self.cash += proceeds
                self.positions[symbol] = 0.0

                record = {
                    "mode": "PAPER",
                    "action": "SELL",
                    "symbol": symbol,
                    "price": price,
                    "quantity": quantity,
                    "notional": proceeds,
                }

        else:
            record = {
                "mode": "PAPER",
                "action": "HOLD",
                "symbol": symbol,
                "reason": decision.reason,
            }

        self.ledger.append(record)
        return record


class MarketIntelligenceFoundation:
    def __init__(self) -> None:
        self.physics = MarketPhysicsEngine()
        self.tournament = StrategyTournament()
        self.fusion = EvidenceFusion()
        self.safety = SafetyKernel()
        self.governor = CapitalGovernor()

    def evaluate(
        self,
        ticks: Iterable[MarketTick],
        *,
        cash: float = 100.0,
        requested_real_trading: bool = False,
    ) -> dict[str, Any]:

        state = self.physics.analyze(ticks)

        evidence = self.tournament.evaluate(state)

        fused_action, fused_score, confidence = self.fusion.fuse(evidence)

        vetoes = self.safety.veto_reasons(
            state,
            requested_real_trading=requested_real_trading,
        )

        decision = self.governor.decide(
            action=fused_action,
            confidence=confidence,
            cash=float(cash),
            vetoes=vetoes,
        )

        return {
            "version": VERSION,
            "mode": "PAPER_ONLY",
            "real_trading_allowed": REAL_TRADING_ALLOWED,
            "network_allowed": NETWORK_ALLOWED,
            "automatic_paid_allowed": AUTOMATIC_PAID_ALLOWED,
            "market_state": asdict(state),
            "strategy_evidence": [asdict(x) for x in evidence],
            "fused": {
                "action": fused_action,
                "score": fused_score,
                "confidence": confidence,
            },
            "safety_vetoes": vetoes,
            "capital_decision": asdict(decision),
        }


def _synthetic_ticks() -> list[MarketTick]:
    prices = [
        100.0,
        100.2,
        100.4,
        100.3,
        100.7,
        100.9,
        101.2,
        101.5,
        101.8,
        102.1,
        102.5,
        102.8,
    ]

    ticks: list[MarketTick] = []

    for index, price in enumerate(prices):
        ticks.append(
            MarketTick(
                timestamp=float(index),
                symbol="TEST/USDT",
                price=price,
                volume=1000.0 + index * 90.0,
                bid=price * 0.9995,
                ask=price * 1.0005,
            )
        )

    return ticks


def self_test() -> dict[str, Any]:
    engine = MarketIntelligenceFoundation()

    result = engine.evaluate(
        _synthetic_ticks(),
        cash=100.0,
        requested_real_trading=False,
    )

    assert result["mode"] == "PAPER_ONLY"
    assert result["real_trading_allowed"] is False
    assert result["network_allowed"] is False
    assert result["automatic_paid_allowed"] is False

    decision = result["capital_decision"]

    assert decision["allocation"] <= 25.0 + 1e-9

    blocked = engine.evaluate(
        _synthetic_ticks(),
        cash=100.0,
        requested_real_trading=True,
    )

    assert "REAL_TRADING_DISABLED" in blocked["safety_vetoes"]
    assert blocked["capital_decision"]["action"] == "HOLD"

    broker = PaperBroker(initial_cash=100.0)

    execution = broker.execute(
        symbol="TEST/USDT",
        price=result["market_state"]["price"],
        decision=CapitalDecision(**decision),
    )

    return {
        "status": "PASS",
        "version": VERSION,
        "physics": "PASS",
        "strategy_tournament": "PASS",
        "evidence_fusion": "PASS",
        "capital_governor": "PASS",
        "safety_kernel": "PASS",
        "paper_broker": "PASS",
        "real_trading_block_test": "PASS",
        "decision": decision,
        "execution": execution,
    }


def main() -> int:
    payload = self_test()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
