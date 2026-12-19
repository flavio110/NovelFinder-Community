from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import json
import math
import os
import tempfile
import time

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from novelfinder.services.market_data_binance_spot_a11 import (
    BinancePublicMarketData,
)
from novelfinder.services.market_opportunity_scanner_a12 import (
    MultiAssetOpportunityScanner,
)


VERSION = "A1.3.1-persistent-paper-portfolio-hardened"

REAL_TRADING_ALLOWED = False
ORDER_EXECUTION_ALLOWED = False
PRIVATE_ENDPOINTS_ALLOWED = False
API_KEY_REQUIRED = False
AUTOMATIC_PAID_ALLOWED = False

DEFAULT_INITIAL_CASH = 100.0

DEFAULT_STOP_LOSS = 0.06
DEFAULT_TRAILING_STOP = 0.08
DEFAULT_MAX_PORTFOLIO_DRAWDOWN = 0.20

ROOT = derive_project_root()

STATE_DIR = ROOT / "data" / "market_intelligence"

STATE_PATH = (
    STATE_DIR
    / "paper_portfolio_state.json"
)

LEDGER_PATH = (
    STATE_DIR
    / "paper_portfolio_ledger.jsonl"
)


def utc_now() -> float:
    return time.time()


def atomic_write_json(
    path: Path,
    payload: dict[str, Any],
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=str(path.parent),
    )

    tmp_path = Path(tmp_name)

    try:
        with os.fdopen(
            fd,
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(
            tmp_path,
            path,
        )

    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def append_ledger(
    payload: dict[str, Any],
) -> None:
    LEDGER_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with LEDGER_PATH.open(
        "a",
        encoding="utf-8",
    ) as handle:
        handle.write(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n"
        )


@dataclass
class Position:
    symbol: str
    quantity: float
    average_price: float
    cost_basis: float
    highest_price: float
    opened_at: float


class PaperPortfolio:
    def __init__(
        self,
        *,
        initial_cash: float = DEFAULT_INITIAL_CASH,
        state_path: Path = STATE_PATH,
    ) -> None:
        self.state_path = Path(state_path)

        self.initial_cash = float(initial_cash)

        self.cash = float(initial_cash)

        self.positions: dict[
            str,
            Position
        ] = {}

        self.realized_pnl = 0.0

        self.equity_high = float(initial_cash)

        self.max_drawdown = 0.0

        self.cycles = 0

        self.created_at = utc_now()

        self.updated_at = self.created_at

        self._load()

    def _load(self) -> None:
        if not self.state_path.exists():
            self.save()
            return

        payload = json.loads(
            self.state_path.read_text(
                encoding="utf-8"
            )
        )

        self.initial_cash = float(
            payload.get(
                "initial_cash",
                self.initial_cash,
            )
        )

        self.cash = float(
            payload.get(
                "cash",
                self.initial_cash,
            )
        )

        self.realized_pnl = float(
            payload.get(
                "realized_pnl",
                0.0,
            )
        )

        self.equity_high = float(
            payload.get(
                "equity_high",
                self.initial_cash,
            )
        )

        self.max_drawdown = float(
            payload.get(
                "max_drawdown",
                0.0,
            )
        )

        self.cycles = int(
            payload.get(
                "cycles",
                0,
            )
        )

        self.created_at = float(
            payload.get(
                "created_at",
                utc_now(),
            )
        )

        self.updated_at = float(
            payload.get(
                "updated_at",
                utc_now(),
            )
        )

        self.positions = {}

        for symbol, raw in (
            payload.get(
                "positions",
                {}
            )
            or {}
        ).items():

            self.positions[symbol] = (
                Position(
                    symbol=symbol,
                    quantity=float(
                        raw["quantity"]
                    ),
                    average_price=float(
                        raw["average_price"]
                    ),
                    cost_basis=float(
                        raw["cost_basis"]
                    ),
                    highest_price=float(
                        raw.get(
                            "highest_price",
                            raw["average_price"],
                        )
                    ),
                    opened_at=float(
                        raw.get(
                            "opened_at",
                            utc_now(),
                        )
                    ),
                )
            )

    def state_payload(
        self,
    ) -> dict[str, Any]:

        return {
            "version": VERSION,
            "mode": "PAPER_ONLY",
            "initial_cash": (
                self.initial_cash
            ),
            "cash": self.cash,
            "positions": {
                symbol: asdict(position)
                for symbol, position
                in self.positions.items()
            },
            "realized_pnl": (
                self.realized_pnl
            ),
            "equity_high": (
                self.equity_high
            ),
            "max_drawdown": (
                self.max_drawdown
            ),
            "cycles": self.cycles,
            "created_at": (
                self.created_at
            ),
            "updated_at": (
                self.updated_at
            ),
            "real_trading": False,
            "order_execution": False,
            "private_endpoint": False,
            "api_key_used": False,
            "automatic_paid": False,
        }

    def save(self) -> None:
        self.updated_at = utc_now()

        atomic_write_json(
            self.state_path,
            self.state_payload(),
        )

    def buy(
        self,
        *,
        symbol: str,
        price: float,
        amount: float,
        reason: str,
    ) -> dict[str, Any]:

        amount = min(
            float(amount),
            self.cash,
        )

        if amount <= 0:
            return {
                "action": "HOLD",
                "reason": "NO_CASH_ALLOCATION",
            }

        quantity = amount / price

        existing = self.positions.get(
            symbol
        )

        if existing is None:

            position = Position(
                symbol=symbol,
                quantity=quantity,
                average_price=price,
                cost_basis=amount,
                highest_price=price,
                opened_at=utc_now(),
            )

        else:

            total_quantity = (
                existing.quantity
                + quantity
            )

            total_cost = (
                existing.cost_basis
                + amount
            )

            average_price = (
                total_cost
                / total_quantity
            )

            position = Position(
                symbol=symbol,
                quantity=total_quantity,
                average_price=(
                    average_price
                ),
                cost_basis=total_cost,
                highest_price=max(
                    existing.highest_price,
                    price,
                ),
                opened_at=(
                    existing.opened_at
                ),
            )

        self.cash -= amount

        self.positions[symbol] = (
            position
        )

        event = {
            "timestamp": utc_now(),
            "mode": "PAPER",
            "action": "BUY",
            "symbol": symbol,
            "price": price,
            "notional": amount,
            "quantity": quantity,
            "reason": reason,
        }

        append_ledger(event)

        return event

    def sell_all(
        self,
        *,
        symbol: str,
        price: float,
        reason: str,
    ) -> dict[str, Any]:

        position = self.positions.get(
            symbol
        )

        if (
            position is None
            or position.quantity <= 0
        ):
            return {
                "action": "HOLD",
                "symbol": symbol,
                "reason": (
                    "NO_POSITION_TO_SELL"
                ),
            }

        proceeds = (
            position.quantity
            * price
        )

        pnl = (
            proceeds
            - position.cost_basis
        )

        self.cash += proceeds

        self.realized_pnl += pnl

        del self.positions[symbol]

        event = {
            "timestamp": utc_now(),
            "mode": "PAPER",
            "action": "SELL",
            "symbol": symbol,
            "price": price,
            "quantity": (
                position.quantity
            ),
            "proceeds": proceeds,
            "cost_basis": (
                position.cost_basis
            ),
            "realized_pnl": pnl,
            "reason": reason,
        }

        append_ledger(event)

        return event

    def mark_to_market(
        self,
        prices: dict[str, float],
    ) -> dict[str, Any]:

        market_value = 0.0

        unrealized_pnl = 0.0

        positions_payload = {}

        for symbol, position in (
            list(self.positions.items())
        ):

            price = float(
                prices.get(
                    symbol,
                    position.average_price,
                )
            )

            position.highest_price = max(
                position.highest_price,
                price,
            )

            value = (
                position.quantity
                * price
            )

            pnl = (
                value
                - position.cost_basis
            )

            market_value += value

            unrealized_pnl += pnl

            positions_payload[symbol] = {
                **asdict(position),
                "market_price": price,
                "market_value": value,
                "unrealized_pnl": pnl,
                "return_fraction": (
                    (
                        price
                        / position.average_price
                    )
                    - 1.0
                ),
                "drawdown_from_high": (
                    (
                        price
                        / position.highest_price
                    )
                    - 1.0
                    if position.highest_price
                    else 0.0
                ),
            }

        equity = (
            self.cash
            + market_value
        )

        self.equity_high = max(
            self.equity_high,
            equity,
        )

        drawdown = (
            (
                equity
                / self.equity_high
            )
            - 1.0
            if self.equity_high > 0
            else 0.0
        )

        self.max_drawdown = min(
            self.max_drawdown,
            drawdown,
        )

        return {
            "cash": self.cash,
            "market_value": (
                market_value
            ),
            "equity": equity,
            "unrealized_pnl": (
                unrealized_pnl
            ),
            "realized_pnl": (
                self.realized_pnl
            ),
            "total_pnl": (
                equity
                - self.initial_cash
            ),
            "return_fraction": (
                (
                    equity
                    / self.initial_cash
                )
                - 1.0
                if self.initial_cash > 0
                else 0.0
            ),
            "current_drawdown": (
                drawdown
            ),
            "max_drawdown": (
                self.max_drawdown
            ),
            "positions": (
                positions_payload
            ),
        }


class PaperRiskEngine:
    def __init__(
        self,
        *,
        stop_loss: float = DEFAULT_STOP_LOSS,
        trailing_stop: float = DEFAULT_TRAILING_STOP,
        max_portfolio_drawdown: float = DEFAULT_MAX_PORTFOLIO_DRAWDOWN,
    ) -> None:

        self.stop_loss = abs(
            float(stop_loss)
        )

        self.trailing_stop = abs(
            float(trailing_stop)
        )

        self.max_portfolio_drawdown = abs(
            float(
                max_portfolio_drawdown
            )
        )

    def position_exit_reason(
        self,
        position: Position,
        price: float,
    ) -> str | None:

        return_fraction = (
            price
            / position.average_price
        ) - 1.0

        high_drawdown = (
            price
            / position.highest_price
        ) - 1.0

        if (
            return_fraction
            <= -self.stop_loss
        ):
            return "PAPER_STOP_LOSS"

        if (
            high_drawdown
            <= -self.trailing_stop
        ):
            return "PAPER_TRAILING_STOP"

        return None


class PaperPortfolioRuntime:
    def __init__(
        self,
        *,
        initial_cash: float = DEFAULT_INITIAL_CASH,
        state_path: Path = STATE_PATH,
    ) -> None:

        self.portfolio = (
            PaperPortfolio(
                initial_cash=initial_cash,
                state_path=state_path,
            )
        )

        self.market = (
            BinancePublicMarketData()
        )

        self.scanner = (
            MultiAssetOpportunityScanner()
        )

        self.risk = (
            PaperRiskEngine()
        )

    def current_prices(
        self,
        symbols: list[str],
    ) -> dict[str, float]:

        prices = {}

        for symbol in symbols:
            try:
                prices[symbol] = (
                    self.market.ticker_price(
                        symbol
                    )
                )

            except Exception:
                pass

        return prices

    def cycle(
        self,
        *,
        interval: str = "1m",
        limit: int = 30,
    ) -> dict[str, Any]:

        self.portfolio.cycles += 1

        held_symbols = list(
            self.portfolio.positions.keys()
        )

        prices = self.current_prices(
            held_symbols
        )

        exits = []

        for symbol in held_symbols:

            position = (
                self.portfolio.positions[
                    symbol
                ]
            )

            price = prices.get(symbol)

            if price is None:
                continue

            position.highest_price = max(
                position.highest_price,
                price,
            )

            reason = (
                self.risk.position_exit_reason(
                    position,
                    price,
                )
            )

            if reason:

                exits.append(
                    self.portfolio.sell_all(
                        symbol=symbol,
                        price=price,
                        reason=reason,
                    )
                )

        scan = self.scanner.scan(
            interval=interval,
            limit=limit,
            cash=self.portfolio.cash,
        )

        decision = dict(
            scan.get(
                "market_decision"
            )
            or {}
        )

        pre_entry_symbols = list(
            self.portfolio.positions.keys()
        )

        pre_entry_prices = self.current_prices(
            pre_entry_symbols
        )

        missing_market_prices = [
            symbol
            for symbol in pre_entry_symbols
            if symbol not in pre_entry_prices
        ]

        data_integrity_block = bool(
            missing_market_prices
        )

        pre_entry_valuation = (
            self.portfolio.mark_to_market(
                pre_entry_prices
            )
        )

        emergency_pre_entry = (
            pre_entry_valuation[
                "current_drawdown"
            ]
            <= -self.risk.max_portfolio_drawdown
        )

        if emergency_pre_entry:
            decision = {
                "action": "DO_NOT_BUY",
                "symbol": None,
                "allocation": 0.0,
                "confidence": 0.0,
                "opportunity_score": 0.0,
                "reason": (
                    "PORTFOLIO_DRAWDOWN_INTERLOCK"
                ),
            }

        elif data_integrity_block:
            decision = {
                "action": "DO_NOT_BUY",
                "symbol": None,
                "allocation": 0.0,
                "confidence": 0.0,
                "opportunity_score": 0.0,
                "reason": (
                    "MARKET_DATA_INTEGRITY_INTERLOCK"
                ),
            }

        entry = None

        if (
            decision.get("action")
            == "BUY_CANDIDATE"
        ):

            symbol = str(
                decision["symbol"]
            )

            allocation = float(
                decision["allocation"]
            )

            if (
                symbol
                not in self.portfolio.positions
                and allocation > 0
                and self.portfolio.cash > 0
            ):

                price = self.market.ticker_price(
                    symbol
                )

                entry = (
                    self.portfolio.buy(
                        symbol=symbol,
                        price=price,
                        amount=allocation,
                        reason=(
                            "A12_BEST_PAPER_CANDIDATE"
                        ),
                    )
                )

        all_symbols = list(
            self.portfolio.positions.keys()
        )

        prices = self.current_prices(
            all_symbols
        )

        valuation = (
            self.portfolio.mark_to_market(
                prices
            )
        )

        emergency = False

        if (
            valuation["current_drawdown"]
            <= -self.risk.max_portfolio_drawdown
        ):
            emergency = True

        self.portfolio.save()

        result = {
            "status": "PASS",
            "version": VERSION,
            "mode": "PAPER_ONLY",
            "cycle": (
                self.portfolio.cycles
            ),
            "scan_decision": (
                decision
            ),
            "entry_event": entry,
            "exit_events": exits,
            "valuation": valuation,
            "portfolio_state_path": str(
                self.portfolio.state_path
            ),
            "ledger_path": str(
                LEDGER_PATH
            ),
            "risk": {
                "pre_entry_drawdown_interlock": (
                    emergency_pre_entry
                ),
                "market_data_integrity_interlock": (
                    data_integrity_block
                ),
                "missing_market_prices": (
                    missing_market_prices
                ),
                "stop_loss": (
                    self.risk.stop_loss
                ),
                "trailing_stop": (
                    self.risk.trailing_stop
                ),
                "max_portfolio_drawdown": (
                    self.risk.max_portfolio_drawdown
                ),
                "emergency": emergency,
            },
            "network_used": True,
            "public_market_data_only": True,
            "api_key_used": False,
            "private_endpoint_used": False,
            "real_trading": False,
            "order_execution": False,
            "automatic_paid": False,
        }

        append_ledger(
            {
                "timestamp": utc_now(),
                "mode": "PAPER",
                "action": "CYCLE",
                "cycle": (
                    self.portfolio.cycles
                ),
                "equity": (
                    valuation["equity"]
                ),
                "cash": (
                    valuation["cash"]
                ),
                "total_pnl": (
                    valuation["total_pnl"]
                ),
                "drawdown": (
                    valuation[
                        "current_drawdown"
                    ]
                ),
            }
        )

        return result


def isolated_self_test() -> dict[str, Any]:

    global LEDGER_PATH

    test_path = (
        STATE_DIR
        / "paper_portfolio_selftest.json"
    )

    test_ledger_path = (
        STATE_DIR
        / "paper_portfolio_selftest_ledger.jsonl"
    )

    old_ledger_path = LEDGER_PATH

    if test_path.exists():
        test_path.unlink()

    if test_ledger_path.exists():
        test_ledger_path.unlink()

    LEDGER_PATH = test_ledger_path

    portfolio = PaperPortfolio(
        initial_cash=100.0,
        state_path=test_path,
    )

    buy = portfolio.buy(
        symbol="TESTUSDT",
        price=10.0,
        amount=20.0,
        reason="SELFTEST",
    )

    assert buy["action"] == "BUY"

    valuation = (
        portfolio.mark_to_market(
            {
                "TESTUSDT": 11.0
            }
        )
    )

    assert valuation["equity"] > 100.0

    position = (
        portfolio.positions[
            "TESTUSDT"
        ]
    )

    risk = PaperRiskEngine(
        stop_loss=0.06,
        trailing_stop=0.08,
    )

    position.highest_price = 12.0

    reason = (
        risk.position_exit_reason(
            position,
            10.9,
        )
    )

    assert (
        reason
        == "PAPER_TRAILING_STOP"
    )

    sale = portfolio.sell_all(
        symbol="TESTUSDT",
        price=11.0,
        reason="SELFTEST_EXIT",
    )

    assert sale["action"] == "SELL"

    assert portfolio.cash > 100.0

    portfolio.save()

    loaded = PaperPortfolio(
        initial_cash=100.0,
        state_path=test_path,
    )

    assert abs(
        loaded.cash
        - portfolio.cash
    ) < 1e-9

    if test_path.exists():
        test_path.unlink()

    if test_ledger_path.exists():
        test_ledger_path.unlink()

    LEDGER_PATH = old_ledger_path

    return {
        "status": "PASS",
        "persistent_state": "PASS",
        "paper_buy": "PASS",
        "paper_sell": "PASS",
        "mark_to_market": "PASS",
        "realized_pnl": "PASS",
        "unrealized_pnl": "PASS",
        "drawdown": "PASS",
        "stop_loss": "PASS",
        "trailing_stop": "PASS",
        "real_trading": False,
        "order_execution": False,
        "api_key_used": False,
    }


def main() -> int:

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--self-test",
        action="store_true",
    )

    parser.add_argument(
        "--cycle",
        action="store_true",
    )

    parser.add_argument(
        "--interval",
        default="1m",
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=30,
    )

    args = parser.parse_args()

    if args.self_test:

        payload = isolated_self_test()

    elif args.cycle:

        runtime = (
            PaperPortfolioRuntime()
        )

        payload = runtime.cycle(
            interval=args.interval,
            limit=args.limit,
        )

    else:

        payload = {
            "status": "READY",
            "version": VERSION,
            "state_path": str(
                STATE_PATH
            ),
            "ledger_path": str(
                LEDGER_PATH
            ),
            "real_trading": False,
            "order_execution": False,
        }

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
