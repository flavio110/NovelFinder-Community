"""Error classification and self-healing coordination for stage failures."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

_TRANSIENT_PATTERNS = (
    r"timeout", r"timed out", r"connection", r"network", r"temporarily unavailable",
    r"reset by peer", r"broken pipe", r"429", r"rate limit", r"503", r"502", r"504",
    r"resource_guard_pause", r"recursos insuficientes para",
    r"gpu.*unavailable", r"cuda.*out of memory", r"lock",
)
_PERMANENT_PATTERNS = (
    r"permission denied", r"not found", r"invalid.*credential", r"unauthorized",
    r"401", r"403", r"syntax", r"validation",
)

TRANSLATION_REPAIR_STRATEGY_VERSION = "4-checkpointed-semantic-review"
SELF_HEALING_RESOURCE_PAUSED_REPAIR_REVISION = 1


def classify_recoverable_error(error: Union[str, BaseException]) -> dict[str, Any]:
    """Classify an error as recoverable (worth an automatic retry) or not."""
    text = str(error).lower()
    for pattern in _PERMANENT_PATTERNS:
        if re.search(pattern, text):
            return {"recoverable": False, "action": "manual_review", "reason": pattern}
    for pattern in _TRANSIENT_PATTERNS:
        if re.search(pattern, text):
            return {"recoverable": True, "action": "retry", "reason": pattern}
    return {"recoverable": False, "action": "manual_review", "reason": "unclassified"}


@dataclass
class RepairPlan:
    problem_count: int = 0
    started_at: float = field(default_factory=time.time)
    details: dict[str, Any] = field(default_factory=dict)
    finished: bool = False
    remaining_problem_count: int = 0
    required: bool = False
    can_continue_partially: bool = False


def translation_repair_plan(artifacts: Optional[dict], minimum_coverage: float = 0.85) -> RepairPlan:
    """Build a repair plan from a translation-artifacts dict.

    Existing quality counters and the current machine verdict both contribute
    to the plan. A saved translation without a current machine acceptance is
    queued for automatic re-evaluation; it cannot silently count as complete.
    """
    artifacts = artifacts or {}
    blockers = int(artifacts.get("blocking_review_count") or artifacts.get("repair_segment_count") or 0)
    needs_review = int(artifacts.get("needs_review_count") or 0)
    coverage = float(artifacts.get("coverage_percent") or 0.0)
    semantic_status = ""
    semantic_rejected_count = 0
    json_path = str(artifacts.get("json_path") or "").strip()
    if artifacts:
        try:
            from novelfinder.services.translation_semantic_review import translation_semantic_review_status
            semantic_review = translation_semantic_review_status(json_path or None)
            semantic_status = str(semantic_review.get("semantic_review_status") or "machine_rejected")
            semantic_rejected_count = int(semantic_review.get("machine_rejected_count") or 0)
        except Exception:
            semantic_status = "machine_rejected"
            semantic_rejected_count = 1
        if semantic_status != "machine_accepted":
            semantic_rejected_count = max(1, semantic_rejected_count)
    problem_count = max(
        blockers + (needs_review if coverage < minimum_coverage * 100 else 0),
        semantic_rejected_count,
    )
    return RepairPlan(
        problem_count=problem_count,
        details={
            "coverage_percent": coverage,
            "strategy_version": TRANSLATION_REPAIR_STRATEGY_VERSION,
            "semantic_review_status": semantic_status,
            "semantic_rejected_count": semantic_rejected_count,
        },
        required=problem_count > 0,
        can_continue_partially=bool(artifacts.get("dubbable_count")),
    )


class SelfHealingController:
    """Tracks repair attempts per project, persisted as JSON at *path*."""

    def __init__(self, path: Path, maximum_attempts: int = 3) -> None:
        self.path = Path(path)
        self.maximum_attempts = maximum_attempts
        self._state: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"attempts": 0, "history": []}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.path, json.dumps(self._state, indent=2, ensure_ascii=False), encoding="utf-8")

    @property
    def attempts(self) -> int:
        return max(0, int(self._state.get("attempts", 0)))

    @staticmethod
    def _strategy_version(plan: RepairPlan) -> str:
        return str((plan.details or {}).get("strategy_version") or "").strip()

    def attempts_for(self, plan: RepairPlan) -> int:
        """Return attempts spent by the repair strategy represented by *plan*."""
        strategy_version = self._strategy_version(plan)
        saved_version = str(self._state.get("strategy_version") or "").strip()
        if strategy_version and strategy_version != saved_version:
            return 0
        return self.attempts

    def can_begin(self, plan: RepairPlan) -> bool:
        """Return whether a required repair still has a bounded attempt available."""
        return bool(plan.required and self.attempts_for(plan) < self.maximum_attempts)

    def begin(self, plan: RepairPlan) -> dict[str, Any]:
        """Record a repair attempt; "allowed" is False once maximum_attempts is spent."""
        strategy_version = self._strategy_version(plan)
        saved_version = str(self._state.get("strategy_version") or "").strip()
        if strategy_version and strategy_version != saved_version:
            previous_attempts = self.attempts
            if previous_attempts or saved_version:
                self._state.setdefault("attempt_windows", []).append({
                    "strategy_version": saved_version or "legacy",
                    "attempts": previous_attempts,
                    "closed_at": time.time(),
                })
            self._state["strategy_version"] = strategy_version
            self._state["attempts"] = 0
        attempts_so_far = self.attempts
        if not plan.required or attempts_so_far >= self.maximum_attempts:
            return {"allowed": False, "attempts": attempts_so_far, "maximum_attempts": self.maximum_attempts}
        self._state["attempts"] = attempts_so_far + 1
        # Persist the lease before expensive work starts. A process exit between
        # begin() and finish() must not reopen an unbounded automatic retry loop.
        self._save()
        return {"allowed": True, "attempts": self._state["attempts"], "maximum_attempts": self.maximum_attempts}

    def finish(
        self, plan: RepairPlan, remaining_problem_count: int = 0, details: Optional[dict] = None,
        error: Optional[BaseException] = None,
    ) -> None:
        plan.finished = True
        plan.remaining_problem_count = remaining_problem_count
        entry = {
            "attempt": self._state.get("attempts", 0),
            "strategy_version": self._strategy_version(plan) or str(self._state.get("strategy_version") or "legacy"),
            "remaining_problem_count": remaining_problem_count,
            "details": details or {},
            "at": time.time(),
        }
        if error is not None:
            entry["error"] = str(error)
        self._state.setdefault("history", []).append(entry)
        self._save()

    def write_report(self, path: Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(Path(path), json.dumps(self._state, indent=2, ensure_ascii=False), encoding="utf-8")


def automatic_translation_repair_ready(
    *,
    controller: SelfHealingController,
    plan: RepairPlan,
    full_cycle_active: bool,
    generate_dubbing: bool,
    translation_stage_terminal: bool,
    translation_quality_status: str,
    dubbing_stage_status: str,
    has_translation: bool,
    review_saved_this_rerun: bool,
    same_language_dubbing_active: bool,
    explicit_dubbing_pause: bool,
    allow_text_repair_while_dubbing_paused: bool = False,
) -> bool:
    """Gate one bounded text-only repair pass in the automatic full cycle.

    A user pause blocks voice generation, but an explicit opt-in can still run
    the text-only correction requested for the current translation checkpoint.
    """
    return bool(
        full_cycle_active
        and generate_dubbing
        and translation_stage_terminal
        and translation_quality_status == "blocked"
        and dubbing_stage_status in {"pending", "blocked", "paused"}
        and has_translation
        and not review_saved_this_rerun
        and not same_language_dubbing_active
        and (not explicit_dubbing_pause or allow_text_repair_while_dubbing_paused)
        and controller.can_begin(plan)
    )
