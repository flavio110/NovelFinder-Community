from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "A1.0-token-telemetry"

# USD per 1M tokens. Keep this data isolated so prices can be updated without router edits.
PRICE = {
    "gpt-5.6-luna": {"input": 0.20, "cached": 0.02, "output": 1.20, "cache_write": 0.25},
    "gpt-5.6-terra": {"input": 2.00, "cached": 0.20, "output": 12.00, "cache_write": 2.50},
    "gpt-5.6-sol": {"input": 4.00, "cached": 0.40, "output": 20.00, "cache_write": 5.00},
}


def canonical_model(model: str) -> str:
    value = str(model or "")
    if value.startswith("openai/"):
        value = value.split("/", 1)[1]
    return value.split(":", 1)[0]


def estimate_cost_usd(*, model: str, input_tokens: int = 0, cached_tokens: int = 0, cache_write_tokens: int = 0, output_tokens: int = 0, provider_multiplier: float = 1.0) -> float | None:
    rates = PRICE.get(canonical_model(model))
    if not rates:
        return None
    total_in = max(0, int(input_tokens))
    cached = min(total_in, max(0, int(cached_tokens)))
    writes = min(max(0, total_in - cached), max(0, int(cache_write_tokens)))
    uncached = max(0, total_in - cached - writes)
    cost = (
        uncached * rates["input"]
        + cached * rates["cached"]
        + writes * rates["cache_write"]
        + max(0, int(output_tokens)) * rates["output"]
    ) / 1_000_000.0
    return round(cost * max(1.0, float(provider_multiplier)), 10)


def worst_case_cost_usd(*, model: str, estimated_input_tokens: int, max_output_tokens: int, provider_multiplier: float = 1.0) -> float | None:
    return estimate_cost_usd(
        model=model,
        input_tokens=max(0, int(estimated_input_tokens)),
        output_tokens=max(0, int(max_output_tokens)),
        provider_multiplier=provider_multiplier,
    )


def _root(root: Path | None = None) -> Path:
    return root or derive_project_root()


def telemetry_dir(root: Path | None = None) -> Path:
    # Daily spending resets with the machine's local calendar day. On the
    # user's Brazilian Windows host this matches the expected local day.
    now = datetime.now().astimezone()
    return _root(root) / "data" / "diagnostics" / "token_economy_a1" / now.strftime("%Y%m%d")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


def record_receipt(*, provider: str, model: str, task_type: str, status: str, latency_ms: float | None, usage: dict[str, Any] | None, estimated_cost: float | None, system: str = "", user: str = "", root: Path | None = None, extra: dict[str, Any] | None = None) -> Path:
    usage = dict(usage or {})
    now = datetime.now(timezone.utc)
    payload = {
        "version": VERSION,
        "receipt_id": uuid.uuid4().hex,
        "created_at": now.isoformat(),
        "provider": provider,
        "model": model,
        "task_type": task_type,
        "status": status,
        "latency_ms": None if latency_ms is None else round(float(latency_ms), 3),
        "usage": usage,
        "estimated_cost_usd": estimated_cost,
        "prompt_persisted": False,
        "response_persisted": False,
        "system_sha256": hashlib.sha256(str(system or "").encode("utf-8", "ignore")).hexdigest(),
        "user_sha256": hashlib.sha256(str(user or "").encode("utf-8", "ignore")).hexdigest(),
        "extra": dict(extra or {}),
    }
    folder = telemetry_dir(root)
    path = folder / f"{now.strftime('%H%M%S-%f')}_{payload['receipt_id']}.json"
    _atomic_json(path, payload)
    _atomic_json(_root(root) / "data" / "diagnostics" / "token_economy_a1" / "latest.json", payload)
    return path


def spent_today_usd(root: Path | None = None) -> float:
    folder = telemetry_dir(root)
    if not folder.exists():
        return 0.0
    total = 0.0
    for path in folder.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            value = data.get("estimated_cost_usd")
            if value is not None:
                total += max(0.0, float(value))
        except Exception:
            continue
    return round(total, 10)


def budget_allows(*, daily_budget_usd: float, worst_case_usd: float | None, root: Path | None = None) -> tuple[bool, dict[str, Any]]:
    budget = max(0.0, float(daily_budget_usd or 0.0))
    spent = spent_today_usd(root)
    if budget <= 0.0:
        return False, {"reason": "paid_budget_not_authorized", "budget_usd": budget, "spent_usd": spent}
    if worst_case_usd is None:
        return False, {"reason": "unknown_model_cost", "budget_usd": budget, "spent_usd": spent}
    projected = spent + max(0.0, float(worst_case_usd))
    return projected <= budget, {
        "reason": "within_budget" if projected <= budget else "daily_budget_would_be_exceeded",
        "budget_usd": budget,
        "spent_usd": spent,
        "worst_case_usd": worst_case_usd,
        "projected_usd": round(projected, 10),
    }
