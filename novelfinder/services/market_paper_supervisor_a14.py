from __future__ import annotations
from novelfinder.core.config import derive_project_root

import argparse
import ctypes
import json
import os
import signal
import tempfile
import time
import traceback

from pathlib import Path
from typing import Any

from novelfinder.services.market_paper_portfolio_a13 import (
    PaperPortfolioRuntime,
)


VERSION = "A1.4-continuous-paper-supervisor"

REAL_TRADING_ALLOWED = False
ORDER_EXECUTION_ALLOWED = False
PRIVATE_ENDPOINTS_ALLOWED = False
API_KEY_REQUIRED = False
AUTOMATIC_PAID_ALLOWED = False


ROOT = derive_project_root()

DATA_DIR = (
    ROOT
    / "data"
    / "market_intelligence"
)

RUNTIME_DIR = (
    DATA_DIR
    / "runtime_a14"
)

LOCK_PATH = (
    RUNTIME_DIR
    / "supervisor.pid"
)

HEARTBEAT_PATH = (
    RUNTIME_DIR
    / "heartbeat.json"
)

LATEST_CYCLE_PATH = (
    RUNTIME_DIR
    / "latest_cycle.json"
)

STATUS_PATH = (
    RUNTIME_DIR
    / "status.json"
)

ERROR_LOG_PATH = (
    RUNTIME_DIR
    / "errors.jsonl"
)


DEFAULT_LOOP_SECONDS = 60.0
MINIMUM_LOOP_SECONDS = 15.0

MAX_CONSECUTIVE_FAILURES = 3
FAILURE_COOLDOWN_SECONDS = 300.0


STOP_REQUESTED = False


def now() -> float:
    return time.time()


def atomic_json(
    path: Path,
    payload: dict[str, Any],
) -> None:

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=path.name + ".",
        suffix=".tmp",
    )

    tmp = Path(tmp_name)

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
            os.fsync(
                handle.fileno()
            )

        os.replace(
            tmp,
            path,
        )

    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def append_error(
    payload: dict[str, Any],
) -> None:

    ERROR_LOG_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with ERROR_LOG_PATH.open(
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


def windows_pid_alive(
    pid: int,
) -> bool:

    if pid <= 0:
        return False

    if pid == os.getpid():
        return True

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    kernel32 = ctypes.windll.kernel32

    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION,
        False,
        int(pid),
    )

    if not handle:
        return False

    try:
        exit_code = ctypes.c_ulong()

        if not kernel32.GetExitCodeProcess(
            handle,
            ctypes.byref(exit_code),
        ):
            return False

        STILL_ACTIVE = 259

        return int(
            exit_code.value
        ) == STILL_ACTIVE

    finally:
        kernel32.CloseHandle(
            handle
        )


def read_lock_pid() -> int | None:

    if not LOCK_PATH.exists():
        return None

    try:
        payload = json.loads(
            LOCK_PATH.read_text(
                encoding="utf-8"
            )
        )

        return int(
            payload.get("pid")
            or 0
        )

    except Exception:
        return None


def acquire_lock() -> None:

    RUNTIME_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    existing_pid = read_lock_pid()

    if (
        existing_pid
        and windows_pid_alive(
            existing_pid
        )
        and existing_pid != os.getpid()
    ):
        raise RuntimeError(
            "MARKET_SUPERVISOR_ALREADY_RUNNING:"
            f"PID={existing_pid}"
        )

    atomic_json(
        LOCK_PATH,
        {
            "version": VERSION,
            "pid": os.getpid(),
            "started_at": now(),
            "real_trading": False,
            "order_execution": False,
        },
    )


def release_lock() -> None:

    try:
        current = read_lock_pid()

        if current == os.getpid():
            LOCK_PATH.unlink(
                missing_ok=True
            )

    except Exception:
        pass


def heartbeat(
    *,
    phase: str,
    cycle_count: int,
    failures: int,
    last_result: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:

    payload = {
        "version": VERSION,
        "pid": os.getpid(),
        "timestamp": now(),
        "phase": phase,
        "cycle_count": cycle_count,
        "consecutive_failures": failures,
        "real_trading": False,
        "order_execution": False,
        "api_key_used": False,
        "private_endpoint_used": False,
        "automatic_paid": False,
    }

    if last_result:

        valuation = dict(
            last_result.get(
                "valuation"
            )
            or {}
        )

        decision = dict(
            last_result.get(
                "scan_decision"
            )
            or {}
        )

        payload["equity"] = (
            valuation.get("equity")
        )

        payload["cash"] = (
            valuation.get("cash")
        )

        payload["total_pnl"] = (
            valuation.get("total_pnl")
        )

        payload["drawdown"] = (
            valuation.get(
                "current_drawdown"
            )
        )

        payload["market_decision"] = (
            decision.get("action")
        )

        payload["candidate_symbol"] = (
            decision.get("symbol")
        )

    if extra:
        payload.update(extra)

    atomic_json(
        HEARTBEAT_PATH,
        payload,
    )


def write_status(
    *,
    state: str,
    reason: str = "",
    extra: dict[str, Any] | None = None,
) -> None:

    payload = {
        "version": VERSION,
        "timestamp": now(),
        "pid": os.getpid(),
        "state": state,
        "reason": reason,
        "real_trading": False,
        "order_execution": False,
    }

    if extra:
        payload.update(extra)

    atomic_json(
        STATUS_PATH,
        payload,
    )


def stop_handler(
    signum: int,
    frame: Any,
) -> None:

    del signum
    del frame

    global STOP_REQUESTED

    STOP_REQUESTED = True


def run_cycle(
    *,
    interval: str,
    limit: int,
) -> dict[str, Any]:

    runtime = (
        PaperPortfolioRuntime()
    )

    result = runtime.cycle(
        interval=interval,
        limit=limit,
    )

    if (
        result.get("real_trading")
        is not False
    ):
        raise RuntimeError(
            "REAL_TRADING_INVARIANT_BROKEN"
        )

    if (
        result.get("order_execution")
        is not False
    ):
        raise RuntimeError(
            "ORDER_EXECUTION_INVARIANT_BROKEN"
        )

    atomic_json(
        LATEST_CYCLE_PATH,
        result,
    )

    return result


def run_once(
    *,
    interval: str,
    limit: int,
) -> dict[str, Any]:

    acquire_lock()

    try:

        heartbeat(
            phase="RUNNING_ONCE",
            cycle_count=0,
            failures=0,
        )

        result = run_cycle(
            interval=interval,
            limit=limit,
        )

        heartbeat(
            phase="ONCE_COMPLETE",
            cycle_count=1,
            failures=0,
            last_result=result,
        )

        write_status(
            state="PASS",
            reason="ONE_SHOT_COMPLETE",
            extra={
                "cycle": (
                    result.get("cycle")
                ),
            },
        )

        return result

    finally:
        release_lock()


def run_loop(
    *,
    loop_seconds: float,
    interval: str,
    limit: int,
) -> int:

    global STOP_REQUESTED

    loop_seconds = max(
        MINIMUM_LOOP_SECONDS,
        float(loop_seconds),
    )

    acquire_lock()

    signal.signal(
        signal.SIGINT,
        stop_handler,
    )

    try:
        signal.signal(
            signal.SIGTERM,
            stop_handler,
        )
    except Exception:
        pass

    cycle_count = 0
    consecutive_failures = 0
    cooldown_until = 0.0
    last_result = None

    write_status(
        state="RUNNING",
        reason="CONTINUOUS_PAPER_SUPERVISOR",
        extra={
            "loop_seconds": loop_seconds,
            "interval": interval,
            "limit": limit,
        },
    )

    try:

        while not STOP_REQUESTED:

            if now() < cooldown_until:

                remaining = max(
                    0.0,
                    cooldown_until - now(),
                )

                heartbeat(
                    phase="CIRCUIT_BREAKER_COOLDOWN",
                    cycle_count=cycle_count,
                    failures=consecutive_failures,
                    last_result=last_result,
                    extra={
                        "cooldown_remaining_seconds": (
                            round(
                                remaining,
                                3,
                            )
                        ),
                    },
                )

                time.sleep(
                    min(
                        loop_seconds,
                        max(1.0, remaining),
                    )
                )

                continue

            heartbeat(
                phase="STARTING_CYCLE",
                cycle_count=cycle_count,
                failures=consecutive_failures,
                last_result=last_result,
            )

            started = now()

            try:

                result = run_cycle(
                    interval=interval,
                    limit=limit,
                )

                cycle_count += 1
                consecutive_failures = 0
                last_result = result

                elapsed = now() - started

                heartbeat(
                    phase="CYCLE_COMPLETE",
                    cycle_count=cycle_count,
                    failures=0,
                    last_result=result,
                    extra={
                        "cycle_seconds": (
                            round(
                                elapsed,
                                6,
                            )
                        ),
                    },
                )

            except Exception as exc:

                consecutive_failures += 1

                append_error(
                    {
                        "timestamp": now(),
                        "cycle_count": cycle_count,
                        "failure_count": (
                            consecutive_failures
                        ),
                        "error_type": (
                            type(exc).__name__
                        ),
                        "error": str(exc),
                        "traceback": (
                            traceback.format_exc()
                        ),
                    }
                )

                heartbeat(
                    phase="CYCLE_FAILED",
                    cycle_count=cycle_count,
                    failures=consecutive_failures,
                    last_result=last_result,
                    extra={
                        "error": (
                            f"{type(exc).__name__}: {exc}"
                        ),
                    },
                )

                if (
                    consecutive_failures
                    >= MAX_CONSECUTIVE_FAILURES
                ):

                    cooldown_until = (
                        now()
                        + FAILURE_COOLDOWN_SECONDS
                    )

                    write_status(
                        state="DEGRADED",
                        reason=(
                            "CIRCUIT_BREAKER_ACTIVE"
                        ),
                        extra={
                            "failures": (
                                consecutive_failures
                            ),
                            "cooldown_until": (
                                cooldown_until
                            ),
                        },
                    )

            remaining_sleep = max(
                1.0,
                loop_seconds
                - (now() - started),
            )

            deadline = (
                now()
                + remaining_sleep
            )

            while (
                not STOP_REQUESTED
                and now() < deadline
            ):

                heartbeat(
                    phase="WAITING_NEXT_CYCLE",
                    cycle_count=cycle_count,
                    failures=consecutive_failures,
                    last_result=last_result,
                )

                time.sleep(
                    min(
                        5.0,
                        max(
                            0.5,
                            deadline - now(),
                        ),
                    )
                )

        write_status(
            state="STOPPED",
            reason="STOP_REQUESTED",
            extra={
                "cycles_completed": (
                    cycle_count
                ),
            },
        )

        heartbeat(
            phase="STOPPED",
            cycle_count=cycle_count,
            failures=consecutive_failures,
            last_result=last_result,
        )

        return 0

    finally:
        release_lock()


def main() -> int:

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--once",
        action="store_true",
    )

    parser.add_argument(
        "--loop",
        action="store_true",
    )

    parser.add_argument(
        "--loop-seconds",
        type=float,
        default=DEFAULT_LOOP_SECONDS,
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

    if args.loop:

        return run_loop(
            loop_seconds=(
                args.loop_seconds
            ),
            interval=args.interval,
            limit=args.limit,
        )

    payload = run_once(
        interval=args.interval,
        limit=args.limit,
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
