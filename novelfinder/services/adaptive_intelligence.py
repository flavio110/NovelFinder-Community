"""Adaptive local decision-making: per-domain "should we use this optional,
possibly expensive feature right now" calls, learning from past outcomes.

AdaptiveDecisionEngine deliberately stays a simple, explainable policy rather
than a black-box model: a per-domain policy string ('auto'/'light'/'maximum'
from app.py's own policy_labels) can force the decision outright; otherwise
it falls back to the recent success rate for that domain (persisted for real
via EvolutionaryMemory.record_service_outcome/recent_service_success_rate),
and only when there is no history yet does the user's adaptive_profile
('fast'/'balanced'/'quality') break the tie.

GPUResourceManager is a thin facade over runtime_resource_governor's already
real, semaphore-based resource_lease — no separate GPU bookkeeping needed.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class Decision:
    domain: str
    use: bool
    signals: dict[str, Any]
    confidence_before: float
    available: bool
    policy: str


class AdaptiveDecisionEngine:
    def __init__(
        self, *, output_dir: Path, memory: Any = None, policies: Optional[dict[str, str]] = None,
        allow_external_services: bool = False, profile: str = "balanced",
    ) -> None:
        self.output_dir = Path(output_dir)
        self.memory = memory
        self.policies = policies or {}
        self.allow_external_services = bool(allow_external_services)
        self.profile = str(profile or "balanced")
        self.decision_path = self.output_dir / "adaptive_decisions.json"

    def decide(self, domain: str, signals: dict[str, Any], *, available: bool = True) -> Decision:
        policy = str(self.policies.get(domain) or "auto")
        history_rate: Optional[float] = None
        if self.memory is not None:
            try:
                history_rate = self.memory.recent_service_success_rate(domain)
            except Exception:
                history_rate = None

        if not available or policy == "light":
            use = False
        elif policy == "maximum":
            use = True
        elif history_rate is not None:
            use = history_rate >= 0.5
        else:
            use = self.profile != "fast"

        confidence_before = history_rate if history_rate is not None else 0.5
        decision = Decision(
            domain=domain, use=bool(use), signals=dict(signals or {}), confidence_before=confidence_before,
            available=bool(available), policy=policy,
        )
        self._append_decision_record(decision)
        return decision

    def record_outcome(
        self, decision: Decision, *, successful: bool, confidence_after: float, details: Optional[dict[str, Any]] = None,
    ) -> None:
        if self.memory is not None:
            try:
                self.memory.record_service_outcome(
                    service=decision.domain, used=decision.use, successful=bool(successful),
                    context_key=self.profile, confidence_before=decision.confidence_before,
                    confidence_after=float(confidence_after), details=details,
                )
            except Exception:
                pass

    def _append_decision_record(self, decision: Decision) -> None:
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            existing: list[dict[str, Any]] = []
            if self.decision_path.is_file():
                try:
                    existing = json.loads(self.decision_path.read_text(encoding="utf-8"))
                    if not isinstance(existing, list):
                        existing = []
                except Exception:
                    existing = []
            existing.append({
                "domain": decision.domain, "use": decision.use, "policy": decision.policy,
                "confidence_before": decision.confidence_before, "signals": decision.signals,
                "at": time.time(),
            })
            from novelfinder.services.safe_io import atomic_write_text
            atomic_write_text(self.decision_path, json.dumps(existing[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


class GPUResourceManager:
    """Facade so callers can write `GPUResourceManager().reserve(name)` without
    importing runtime_resource_governor directly."""

    def reserve(self, owner: str, *, timeout_seconds: float = 90.0):
        from novelfinder.services.runtime_resource_governor import resource_lease

        return resource_lease(resource="gpu", owner=owner, timeout=timeout_seconds)
