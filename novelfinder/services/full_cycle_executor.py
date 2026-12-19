from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from novelfinder.services.full_cycle import FullCycleStore

StageHandler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass
class FullCycleExecutionContext:
    run_id: str
    video_id: str
    profile: dict[str, Any]
    stage: str
    prior_artifacts: dict[str, dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "video_id": self.video_id,
            "profile": self.profile,
            "stage": self.stage,
            "prior_artifacts": self.prior_artifacts,
        }


class FullCycleExecutor:
    """Advance one FullCycleStore stage at a time.

    The executor owns state transitions; domain work stays in explicit handlers.
    This keeps the state machine authoritative while allowing the existing
    translation/dubbing/media/publishing services to remain reusable.
    """

    def __init__(self, store: FullCycleStore, *, handlers: Optional[dict[str, StageHandler]] = None) -> None:
        self.store = store
        self.handlers: dict[str, StageHandler] = dict(handlers or {})

    def register(self, stage: str, handler: StageHandler) -> None:
        self.handlers[str(stage)] = handler

    def _context(self, run_id: str, stage: str) -> FullCycleExecutionContext:
        run = self.store.run_info(run_id)
        if run is None:
            raise KeyError(f"FULL_CYCLE_RUN_NOT_FOUND:{run_id}")
        summary = self.store.summary(run_id)
        prior: dict[str, dict[str, Any]] = {}
        for item in summary.get("stages") or []:
            name = str(item.get("stage") or "")
            if not name or name == stage:
                break
            prior[name] = self.store.stage_artifacts(run_id, name)
        return FullCycleExecutionContext(
            run_id=run_id,
            video_id=str(run.get("video_id") or ""),
            profile=dict(run.get("profile") or {}),
            stage=stage,
            prior_artifacts=prior,
        )

    def advance_once(self, run_id: str) -> dict[str, Any]:
        from novelfinder.services.project_pause import pause_requested
        if pause_requested(self.store.path.parent):
            return {"status": "PAUSED", "run_id": run_id}
        stage = self.store.next_stage(run_id)
        if not stage:
            return {"status": "COMPLETE", "run_id": run_id, "summary": self.store.summary(run_id)}
        handler = self.handlers.get(stage)
        if handler is None:
            return {"status": "HANDLER_MISSING", "run_id": run_id, "stage": stage}
        context = self._context(run_id, stage)
        if not self.store.try_stage_start(run_id, stage, {"executor": "FullCycleExecutor"}):
            return {"status": "NOT_CLAIMED", "run_id": run_id, "stage": stage}
        try:
            result = dict(handler(context.as_dict()) or {})
        except Exception as exc:
            self.store.stage_fail(run_id, stage, f"{type(exc).__name__}: {exc}")
            return {"status": "FAILED", "run_id": run_id, "stage": stage, "error": f"{type(exc).__name__}: {exc}"}
        status = str(result.get("status") or "complete").casefold()
        artifacts = dict(result.get("artifacts") or {})
        details = dict(result.get("details") or {})
        if status in {"blocked", "pending"}:
            reason = str(result.get("reason") or details.get("reason") or "stage blocked")
            self.store.stage_fail(run_id, stage, reason, blocked=True, details=details)
            return {"status": "BLOCKED", "run_id": run_id, "stage": stage, "reason": reason, "details": details}
        if status in {"failed", "error"}:
            reason = str(result.get("reason") or details.get("reason") or "stage failed")
            self.store.stage_fail(run_id, stage, reason, details=details)
            return {"status": "FAILED", "run_id": run_id, "stage": stage, "reason": reason, "details": details}
        try:
            # A handler may hand over its validator's receipt; without one the
            # stage completes but is recorded as not validated.
            self.store.stage_complete(
                run_id, stage, artifacts=artifacts, details=details,
                warning=str(result.get("warning") or ""), receipt=result.get("receipt"),
            )
        except (TypeError, ValueError) as exc:
            reason = f"STAGE_RECEIPT_INVALID: {exc}"
            self.store.stage_fail(run_id, stage, reason, details=details)
            return {"status": "FAILED", "run_id": run_id, "stage": stage, "reason": reason, "details": details}
        return {"status": "COMPLETE_STAGE", "run_id": run_id, "stage": stage, "artifacts": artifacts, "details": details}

    def run_until_blocked(self, run_id: str, *, max_steps: int = 32) -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        for _ in range(max(1, int(max_steps))):
            result = self.advance_once(run_id)
            steps.append(result)
            if result.get("status") in {"COMPLETE", "BLOCKED", "FAILED", "HANDLER_MISSING", "NOT_CLAIMED", "PAUSED"}:
                break
        return {"run_id": run_id, "steps": steps, "summary": self.store.summary(run_id)}


def publication_handler(
    *,
    store: FullCycleStore,
    review_store: Any,
    publish: Callable[..., dict[str, Any]],
    publication_config: Callable[[dict[str, Any]], dict[str, Any]],
) -> StageHandler:
    """Build a publication handler gated by the multilingual review decision.

    ``publication_config`` is intentionally injected: UI/account/OAuth choices
    remain outside the state machine, while the executor enforces approval and
    idempotent state transitions.
    """
    def handle(context: dict[str, Any]) -> dict[str, Any]:
        video_id = str(context.get("video_id") or "")
        item_id = f"multilingual_media_{video_id}"
        decision = review_store.status(item_id) if review_store is not None else None
        if decision != "approved":
            return {
                "status": "blocked",
                "reason": "PUBLICATION_REQUIRES_APPROVED_MULTILINGUAL_REVIEW",
                "details": {"review_item_id": item_id, "review_status": decision or "missing"},
            }
        config = dict(publication_config(context) or {})
        if not config:
            return {"status": "blocked", "reason": "PUBLICATION_CONFIG_MISSING"}
        try:
            result = publish(**config)
        except Exception as exc:
            from novelfinder.services.youtube_publish import YouTubeQuotaPaused
            if isinstance(exc, YouTubeQuotaPaused):
                return {
                    "status": "blocked",
                    "reason": "YOUTUBE_QUOTA_PAUSED",
                    "details": {
                        "stage": exc.stage,
                        "video_url": exc.video_url,
                        "retry_after_epoch": exc.retry_after_epoch,
                    },
                }
            if isinstance(exc, PermissionError):
                return {"status": "blocked", "reason": str(exc), "details": {"error_type": "PermissionError"}}
            raise
        return {"status": "complete", "artifacts": dict(result or {}), "details": {"review_item_id": item_id, "review_status": decision}}
    return handle


__all__ = ["FullCycleExecutionContext", "FullCycleExecutor", "publication_handler"]
