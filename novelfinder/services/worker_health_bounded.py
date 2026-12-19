"""Bounded, shared NF-WORKER01 health observations for UI readers.

A probe still has an eight-second caller budget. Only one probe runs at a
time; completed evidence is retained for at most 30 seconds from its start
(and never beyond the configured heartbeat budget). Inconclusive failures
retry five seconds after completion. A slow completion can therefore be observed by the
next render without repeating SSH/SMB work or keeping a timeout cached in UI.
Hung probes retain the existing capped abandonment policy.
"""
from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable

DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_STALE_AFTER_SECONDS = 300.0
DEFAULT_RESULT_TTL_SECONDS = 30.0
INCONCLUSIVE_RETRY_SECONDS = 5.0
MAX_ABANDONED_PROBES = 3

_lock = threading.Lock()
_inflight: dict[str, Any] = {"thread": None, "started": 0.0, "box": None}
_abandoned: list[threading.Thread] = []


def _timeout_result(seconds: float, *, still_running: bool, abandoned_limit: bool = False) -> dict[str, Any]:
    if abandoned_limit:
        reason = (
            f"CHECK_TIMEOUT: {MAX_ABANDONED_PROBES} verificacoes do worker seguem presas; "
            f"nova tentativa so quando uma delas terminar (atual ha {seconds:.0f}s)"
        )
    elif still_running:
        reason = f"CHECK_TIMEOUT: verificacao anterior do worker ainda sem resposta ha {seconds:.0f}s"
    else:
        reason = f"CHECK_TIMEOUT: verificacao do worker passou de {seconds:.0f}s"
    return {
        "eligible": False, "checked": False, "timed_out": True,
        "reasons": [reason],
        "error": "A checagem de saude do NF-WORKER01 nao respondeu a tempo; a interface seguiu sem ela.",
        "storage_path": "",
    }


def _default_status(root: Path) -> dict[str, Any]:
    from novelfinder.services.distributed_worker_adapter_a351 import DistributedWorkerAdapter
    return dict(DistributedWorkerAdapter(root).status())


def _root_key(root: Path) -> str:
    # No resolve/stat: an identity check must not itself touch a remote share.
    return str(root.absolute()).casefold()


def _start_probe(probe: Callable[[Path], dict[str, Any]], root_path: Path) -> tuple[threading.Thread, dict[str, Any]]:
    box: dict[str, Any] = {"started": time.monotonic()}

    def _run() -> None:
        try:
            box["result"] = dict(probe(root_path))
        except Exception as exc:
            box["result"] = {
                "eligible": False, "checked": False,
                "reasons": [f"CHECK_FAILED:{type(exc).__name__}"],
                "error": str(exc)[:200],
            }
        finally:
            box["finished"] = time.monotonic()

    thread = threading.Thread(target=_run, name="nf-worker-health", daemon=True)
    _inflight.update(thread=thread, started=box["started"], box=box,
                     root=_root_key(root_path), probe=probe)
    thread.start()
    return thread, box


def _fresh(box: dict[str, Any], now: float, ttl: float) -> bool:
    result = box.get("result")
    if not isinstance(result, dict) or "finished" not in box:
        return False
    age = max(0.0, now - float(box["started"]))
    budget = min(ttl, INCONCLUSIVE_RETRY_SECONDS) if result.get("checked") is False else ttl
    budget_age = max(0.0, now - float(box["finished"])) if result.get("checked") is False else age
    if budget_age >= max(0.0, budget):
        return False
    if result.get("eligible") and "heartbeat_age_seconds" in result:
        remaining = result.get("heartbeat_valid_for_seconds")
        if (isinstance(remaining, bool) or not isinstance(remaining, (int, float))
                or not math.isfinite(remaining) or remaining < 0 or age > remaining):
            return False
    return True


def _observation(box: dict[str, Any], now: float, *, cached: bool) -> dict[str, Any]:
    result = copy.deepcopy(box["result"])
    result.update(
        status_age_seconds=round(max(0.0, now - float(box["started"])), 3),
        check_duration_seconds=round(max(0.0, float(box["finished"]) - float(box["started"])), 3),
        status_cached=cached,
    )
    return result


def bounded_worker_status(
    root: Path | str, *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    status_fn: Callable[[Path], dict[str, Any]] | None = None,
    stale_after: float = DEFAULT_STALE_AFTER_SECONDS,
    result_ttl: float = DEFAULT_RESULT_TTL_SECONDS,
) -> dict[str, Any]:
    """Return one fresh observation or explicit non-eligibility within the caller budget."""
    root_path = Path(root)
    key = _root_key(root_path)
    probe = status_fn or _default_status
    with _lock:
        _abandoned[:] = [item for item in _abandoned if item.is_alive()]
        thread = _inflight.get("thread")
        box = _inflight.get("box")
        now = time.monotonic()
        same_scope = _inflight.get("root") == key and _inflight.get("probe") is probe
        if thread is not None and thread.is_alive():
            waited = max(0.0, now - float(_inflight.get("started") or now))
            if waited >= float(stale_after):
                if len(_abandoned) >= MAX_ABANDONED_PROBES:
                    return _timeout_result(waited, still_running=True, abandoned_limit=True)
                _abandoned.append(thread)
                thread, box = _start_probe(probe, root_path)
                waited = 0.0
            elif not same_scope:
                # Never return another root/probe's result to this caller.
                return _timeout_result(waited, still_running=True)
        else:
            if same_scope and isinstance(box, dict) and _fresh(box, now, float(result_ttl)):
                return _observation(box, now, cached=True)
            thread, box = _start_probe(probe, root_path)
            waited = 0.0
    thread.join(max(0.0, float(timeout) - waited))
    now = time.monotonic()
    if not thread.is_alive() and isinstance(box, dict) and "result" in box:
        if _fresh(box, now, float(result_ttl)):
            return _observation(box, now, cached=False)
        return {
            "eligible": False, "checked": False, "timed_out": False,
            "reasons": ["CHECK_STALE: a evidencia de saude expirou durante a verificacao"],
            "error": "Uma nova checagem e necessaria; a evidencia anterior nao confirma elegibilidade.",
            "storage_path": "",
        }
    elapsed = max(0.0, now - float(box["started"]))
    return _timeout_result(elapsed, still_running=waited > 0.0)
