from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object, is_unresolved

"""Fail-closed execution contract for the Central de Trabalho AI.

The module is deliberately deterministic.  It never calls a model, starts a
process, spends money, publishes content, deletes data or mutates media.
"""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from .completion_priority_rack_a113 import classify_lane, score_item


VERSION = "A1.13.12.10.13A-codex-solo-contract-1"

DEFAULT_POLICY: dict[str, Any] = policy_site_value('legacy.novelfinder.services.completion_solo_contract_a113.DEFAULT_POLICY.L22', 'site_ee1569a8a4467a11032c5f4a', expected_type=dict)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def policy_path(root: Path | str) -> Path:
    return Path(root) / "data" / "work_control" / "codex_solo_policy.json"


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


_LOCAL_POLICY_KEYS = {
    "enabled", "max_solo_risk", "raw_prompt_persistence", "raw_response_persistence",
}


def _validated_local_policy(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("codex_solo_policy_must_be_object")
    missing = sorted(_LOCAL_POLICY_KEYS - set(raw))
    if missing:
        raise ValueError("codex_solo_policy_missing:" + ",".join(missing))
    if type(raw.get("enabled")) is not bool:
        raise ValueError("codex_solo_enabled_must_be_bool")
    if type(raw.get("raw_prompt_persistence")) is not bool or type(raw.get("raw_response_persistence")) is not bool:
        raise ValueError("codex_solo_persistence_flags_must_be_bool")
    risk = float(raw.get("max_solo_risk"))
    if not 0.0 <= risk <= 1.0:
        raise ValueError("codex_solo_max_solo_risk_out_of_range")
    return {
        "enabled": raw["enabled"],
        "max_solo_risk": risk,
        "raw_prompt_persistence": raw["raw_prompt_persistence"],
        "raw_response_persistence": raw["raw_response_persistence"],
    }


def load_policy(root: Path | str) -> dict[str, Any]:
    path = policy_path(root)
    raw = None
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        raw = None
    if is_unresolved(DEFAULT_POLICY):
        if raw is None:
            # Preserve the global fail-closed boundary when no explicit local
            # policy exists. Any attempted use names the unresolved legacy key.
            return dict(DEFAULT_POLICY)
        policy = _validated_local_policy(raw)
    else:
        policy = policy_dynamic_value('dyn_2bf1a3bdebb717b51c678ae1', dict(DEFAULT_POLICY))
        if isinstance(raw, dict):
            policy.update({key: raw[key] for key in DEFAULT_POLICY if key in raw})
    policy["max_solo_risk"] = policy_dynamic_value('dyn_89d16d43e7effe47cb894a0f', max(0.0, min(1.0, float(policy.get("max_solo_risk") or 0.35))))
    return policy


def ensure_policy(root: Path | str) -> dict[str, Any]:
    path = policy_path(root)
    policy = policy_dynamic_value('dyn_35b115762c85a562b2054285', load_policy(root))
    if not path.exists():
        _atomic_json(path, {**policy, "version": VERSION, "created_at": utc_now()})
    return policy


@dataclass(frozen=True)
class SoloDecision:
    work_id: str
    lane: str
    allowed: bool
    reasons: tuple[str, ...]
    next_rule: str
    score: float
    version: str = VERSION

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["reasons"] = list(self.reasons)
        return value


def evaluate_item(item: dict[str, Any], root: Path | str | None = None) -> SoloDecision:
    policy = policy_dynamic_value('dyn_9a2f14235dc746ab53e05f36', load_policy(root) if root is not None else dict(DEFAULT_POLICY))
    rack = score_item(item)
    lane, reasons, next_rule = classify_lane(item)
    reasons_set = set(reasons)

    if not policy.get("enabled", True):
        reasons_set.add("codex_solo_disabled")
        lane = "human_gate"
        next_rule = "enable_codex_solo_explicitly"

    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    risk = float(metadata.get("risk_score") or 0.25)
    if risk > float(policy.get("max_solo_risk") or 0.35):
        reasons_set.add("risk_above_solo_threshold")
        lane = "human_gate"
        next_rule = "pause_and_request_explicit_authority"

    allowed = policy_dynamic_value('dyn_0b84ecee0b9f8b26ab90fb88', lane == "solo_execute" and not reasons_set)
    return SoloDecision(
        work_id=str(item.get("work_id") or ""), lane=lane, allowed=allowed,
        reasons=tuple(sorted(reasons_set)), next_rule=next_rule, score=rack.score,
    )


def safe_resource_policy(root: Path | str) -> dict[str, Any]:
    """Return the single serialized resource authority for Codex Solo.

    Paid capacity is enabled only when the resource authorization authority
    reports both enabled=True and explicit_user_consent=True.  Queue receipts
    and provider selection therefore observe the same limits.
    """

    policy = policy_dynamic_value(
        'dyn_bee88dbb438418eb30b9bebb',
        load_policy(root),
    )

    paid_enabled = False
    max_task = 0.0
    max_hour = 0.0
    max_day = 0.0

    try:
        from .resource_orchestrator_a11313a11 import (
            load_authorization,
        )

        authorization = load_authorization(root)

        paid_enabled = bool(
            authorization.enabled
            and authorization.explicit_user_consent
        )

        if paid_enabled:
            max_task = max(
                0.0,
                float(
                    authorization.max_usd_per_task
                    or 0.0
                ),
            )
            max_hour = max(
                0.0,
                float(
                    authorization.max_usd_per_hour
                    or 0.0
                ),
            )
            max_day = max(
                0.0,
                float(
                    authorization.max_usd_per_day
                    or 0.0
                ),
            )

    except Exception:
        paid_enabled = False
        max_task = 0.0
        max_hour = 0.0
        max_day = 0.0

    return {
        "codex_solo": True,
        "allow_local": True,
        "allow_free_external": True,
        "allow_paid_external": paid_enabled,
        "automatic_paid": paid_enabled,
        "max_cost_per_task_usd": max_task,
        "max_cost_per_hour_usd": max_hour,
        "max_cost_per_day_usd": max_day,
        "prefer_external_when_faster": False,
        "raw_prompt_persistence": bool(
            policy.get(
                "raw_prompt_persistence",
                False,
            )
        ),
        "raw_response_persistence": bool(
            policy.get(
                "raw_response_persistence",
                False,
            )
        ),
        "authority_version": "A1.13.13A.10.9.15.30.7",
    }

