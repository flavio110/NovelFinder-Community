from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from novelfinder.services.safe_io import atomic_write_json


VERSION = "4.0.1"
STAGES = ("r40_observe", "r40_decide", "r40_act", "r40_measure", "r40_learn")
ACTIVE_STATES = {
    "completed",
    "complete",
    "installed",
    "promoted",
    "failed",
    "error",
    "partial",
    "ready",
}
FAILURE_STATES = {"failed", "error", "unavailable", "blocked"}
SECRET_MARKERS = ("token", "secret", "password", "cookie", "api_key", "credential")


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _clean(value: Any, maximum: int = 1200) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _safe_number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _redact(value: Any, *, key: str = "", depth: int = 0) -> Any:
    """Keep the control-plane ledger compact and free of credentials/media."""

    if any(marker in str(key).casefold() for marker in SECRET_MARKERS):
        return "[REDACTED]"
    if depth >= 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            _clean(name, 120): _redact(item, key=str(name), depth=depth + 1)
            for name, item in list(value.items())[:80]
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in list(value)[:80]]
    if isinstance(value, str):
        return _clean(value, 1600)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _clean(value, 400)


@dataclass(frozen=True)
class ControlPlanePolicy:
    enabled: bool = False
    learning_interval_seconds: int = 1800
    maximum_learning_lessons: int = 8
    maximum_actions_per_cycle: int = 4
    stale_stage_seconds: int = 900
    automatic_local_learning: bool = False
    automatic_tuning_candidate: bool = False
    wake_continuous_learning: bool = True
    stable_code_mutation: bool = False
    automatic_external_spending: bool = False

    def normalized(self) -> "ControlPlanePolicy":
        return ControlPlanePolicy(
            enabled=bool(self.enabled),
            learning_interval_seconds=max(300, min(86400, int(self.learning_interval_seconds))),
            maximum_learning_lessons=max(1, min(40, int(self.maximum_learning_lessons))),
            maximum_actions_per_cycle=max(1, min(12, int(self.maximum_actions_per_cycle))),
            stale_stage_seconds=max(60, min(86400, int(self.stale_stage_seconds))),
            automatic_local_learning=bool(self.automatic_local_learning),
            automatic_tuning_candidate=bool(self.automatic_tuning_candidate),
            wake_continuous_learning=bool(self.wake_continuous_learning),
            # These two boundaries are deliberately not configurable by a JSON edit.
            stable_code_mutation=False,
            automatic_external_spending=False,
        )


class EvolutionActionBus:
    """Persistent, fail-closed dispatcher for a small allow-list of R4 actions."""

    def __init__(self, root: Path | str, database: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.database = database or (
            self.root / "data" / "evolution_control_plane_r40" / "actions.sqlite"
        )
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=20000")
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS evolution_actions(
                    action_id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    trace_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    action_class TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    policy_json TEXT NOT NULL DEFAULT '{}',
                    outcome_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_evolution_actions_status
                ON evolution_actions(status, updated_at DESC);
                """
            )

    def register(self, kind: str, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self._handlers[_clean(kind, 120)] = handler

    @staticmethod
    def _serialized(value: Any) -> str:
        return json.dumps(_redact(value), ensure_ascii=False, default=str)[:30000]

    def enqueue(
        self,
        *,
        trace_id: str,
        kind: str,
        action_class: str,
        payload: dict[str, Any] | None = None,
        dedupe_key: str = "",
    ) -> dict[str, Any]:
        selected_kind = _clean(kind, 120)
        safe_payload = _redact(payload or {})
        identity = dedupe_key or json.dumps(
            [selected_kind, action_class, safe_payload], ensure_ascii=False, sort_keys=True
        )
        fingerprint = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        action_id = fingerprint[:24]
        now = time.time()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO evolution_actions(
                    action_id, fingerprint, trace_id, kind, action_class,
                    status, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    trace_id=excluded.trace_id,
                    updated_at=excluded.updated_at
                """,
                (
                    action_id,
                    fingerprint,
                    _clean(trace_id, 80),
                    selected_kind,
                    _clean(action_class, 80),
                    self._serialized(safe_payload),
                    now,
                    now,
                ),
            )
        return self.get(action_id)

    def get(self, action_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM evolution_actions WHERE action_id=?", (str(action_id),)
            ).fetchone()
        return self._row(row)

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {}
        item = dict(row)
        for name in ("payload_json", "policy_json", "outcome_json"):
            try:
                item[name[:-5]] = json.loads(str(item.pop(name) or "{}"))
            except (TypeError, ValueError):
                item[name[:-5]] = {}
        return item

    def _update(
        self,
        action_id: str,
        *,
        status: str,
        policy: dict[str, Any] | None = None,
        outcome: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE evolution_actions SET status=?, policy_json=?, outcome_json=?,
                    updated_at=? WHERE action_id=?
                """,
                (
                    _clean(status, 64),
                    self._serialized(policy or {}),
                    self._serialized(outcome or {}),
                    time.time(),
                    str(action_id),
                ),
            )
        return self.get(action_id)

    def _request_human_gate(self, action: dict[str, Any], decision: dict[str, Any]) -> str:
        try:
            from novelfinder.services.review_queue import ReviewQueueStore

            action_class = str(action.get("action_class") or "verification_gate")
            item = ReviewQueueStore(
                self.root / "data" / "learning" / "user_review_queue.sqlite"
            ).enqueue(
                category=f"evolution_action_{action_class}",
                reference=str(action.get("action_id") or ""),
                title=f"Aprovar ação do R4.0.1: {action.get('kind')}",
                summary=(
                    "A ação ultrapassa a fronteira automática local e só será executada "
                    "se você aprovar explicitamente."
                ),
                reason=str(decision.get("reason") or "human_gate"),
                payload={
                    "action_id": action.get("action_id"),
                    "kind": action.get("kind"),
                    "action_class": action_class,
                },
            )
            return str(item.get("item_id") or "")
        except Exception:
            return ""

    def _approved_context(self, action: dict[str, Any]) -> dict[str, bool] | None:
        outcome = dict(action.get("outcome") or {})
        request_id = str(outcome.get("request_id") or "")
        if not request_id:
            return None
        try:
            from novelfinder.services.review_queue import ReviewQueueStore

            item = ReviewQueueStore(
                self.root / "data" / "learning" / "user_review_queue.sqlite"
            ).get(request_id)
        except Exception:
            return None
        status = str(item.get("status") or "pending")
        if status == "rejected":
            return {"rejected": True}
        if status != "approved":
            return None
        action_class = str(action.get("action_class") or "")
        return {
            "legal_approved": action_class == "legal_gate",
            "verification_complete": action_class == "verification_gate",
            "payment_authorized": action_class == "financial_gate",
            "destructive_authorized": action_class == "destructive_gate",
        }

    def dispatch(self, action_id: str) -> dict[str, Any]:
        action = self.get(action_id)
        if not action:
            return {}
        if action.get("status") in {"completed", "blocked", "unsupported"}:
            return action
        from novelfinder.services.operational_autonomy_governor import OperationalAutonomyGovernor

        approval_context: dict[str, bool] = {}
        if action.get("status") == "waiting_human":
            approved = self._approved_context(action)
            if approved is None:
                return action
            if approved.get("rejected"):
                return self._update(
                    action_id,
                    status="blocked",
                    policy={"decision": "blocked", "reason": "human_rejected"},
                    outcome={"request_id": (action.get("outcome") or {}).get("request_id")},
                )
            approval_context = approved
        decision = OperationalAutonomyGovernor(self.root).decide(
            str(action.get("action_class") or "observe"), **approval_context
        )
        if decision.get("decision") == "blocked":
            return self._update(action_id, status="blocked", policy=decision)
        if decision.get("human_required"):
            request_id = self._request_human_gate(action, decision)
            return self._update(
                action_id,
                status="waiting_human",
                policy=decision,
                outcome={"request_id": request_id},
            )
        handler = self._handlers.get(str(action.get("kind") or ""))
        if handler is None:
            return self._update(
                action_id,
                status="unsupported",
                policy=decision,
                outcome={"reason": "action_not_in_r40_allowlist"},
            )
        try:
            outcome = handler(dict(action.get("payload") or {}))
        except Exception as exc:
            return self._update(
                action_id,
                status="failed",
                policy=decision,
                outcome={"error_type": type(exc).__name__, "error": _clean(exc, 1200)},
            )
        return self._update(
            action_id,
            status="completed",
            policy=decision,
            outcome=outcome,
        )

    def summary(self, *, limit: int = 1) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM evolution_actions ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(200, int(limit))),),
            ).fetchall()
            counts = connection.execute(
                "SELECT status, COUNT(*) AS total FROM evolution_actions GROUP BY status"
            ).fetchall()
        return {
            "database": str(self.database),
            "counts": {str(row["status"]): int(row["total"]) for row in counts},
            "actions": [self._row(row) for row in rows],
        }


class EvolutionControlPlane:
    """Connect existing NovelFinder intelligence into one measured R4 cycle.

    R4.0.1 coordinates existing engines; it does not rewrite Stable source code.
    Any failure in this layer is isolated from the original resource autopilot.
    """

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()
        self.base = self.root / "data" / "evolution_control_plane_r40"
        self.base.mkdir(parents=True, exist_ok=True)
        self.policy_path = policy_dynamic_value('dyn_154606ff5425ced836343425', self.root / "data" / "settings" / "evolution_control_plane_r40.json")
        self.state_path = self.base / "state.json"
        self.candidate_path = self.base / "tuning_candidate.json"
        from novelfinder.services.pipeline_state import PipelineStateStore

        self.pipeline = PipelineStateStore(self.base / "pipeline.sqlite")
        self.bus = EvolutionActionBus(self.root, self.base / "actions.sqlite")
        self.bus.register("consolidate_verified_learning", self._consolidate_learning)
        self.bus.register("prepare_tuning_canary", self._prepare_tuning_candidate)

    def policy(self) -> ControlPlanePolicy:
        raw = _read_json(self.policy_path)
        # enabled/automatic_local_learning/automatic_tuning_candidate default
        # to an unresolved policy id (refuses on use); normalized() already
        # forces stable_code_mutation/automatic_external_spending off
        # regardless, but these three are read for real. Unresolved means
        # off here, same as everywhere else in this boundary.
        safe_when_unresolved = {"enabled": False, "automatic_local_learning": False,
                                 "automatic_tuning_candidate": False, "automatic_external_spending": False}
        defaults = asdict(ControlPlanePolicy())
        selected = {key: raw[key] if key in raw else safe_when_unresolved.get(key, value)
                    for key, value in defaults.items()}
        try:
            return ControlPlanePolicy(**selected).normalized()
        except (TypeError, ValueError):
            return ControlPlanePolicy(**{**selected, **safe_when_unresolved}).normalized()

    def _emit(self, kind: str, operation: str, **details: Any) -> None:
        try:
            from novelfinder.services.unified_observability import emit

            emit(kind, "evolution_control_plane_r40", operation, self.root, **_redact(details))
        except Exception:
            pass

    def _snapshot(self) -> dict[str, Any]:
        try:
            from novelfinder.services.runtime_resource_governor import resource_snapshot

            return _redact(resource_snapshot(self.root, force=True))
        except Exception as exc:
            return {"error_type": type(exc).__name__, "error": _clean(exc, 500)}

    def begin_cycle(self) -> dict[str, Any]:
        trace_id = "r40-" + uuid4().hex[:16]
        policy = policy_dynamic_value('dyn_88ba348beed850e95bb5cc6d', self.policy())
        recovered = self.pipeline.recover_stale_running(policy.stale_stage_seconds)
        before = self._snapshot()
        self.pipeline.start("r40_observe", {"trace_id": trace_id})
        self._emit("start", "resource_cycle", trace_id=trace_id, recovered_stages=recovered)
        return {
            "trace_id": trace_id,
            "started_at": time.time(),
            "resources_before": before,
            "recovered_stages": recovered,
        }

    @staticmethod
    def _lane_results(result: dict[str, Any]) -> list[dict[str, Any]]:
        ignored = {
            "config",
            "state",
            "learning",
            "pending_decision_items",
            "evolution_control_plane_r40",
        }
        lanes: list[dict[str, Any]] = []
        for name, payload in result.items():
            if name in ignored or not isinstance(payload, dict):
                continue
            state = str(payload.get("state") or "").strip().casefold()
            promoted = bool(payload.get("promoted"))
            if state not in ACTIVE_STATES and not promoted:
                continue
            gain = 0.0
            for key in ("gain", "fitness_gain", "best_gain", "improvement"):
                if payload.get(key) is not None:
                    gain = _safe_number(payload.get(key))
                    break
            lanes.append(
                {
                    "lane": _clean(name, 120),
                    "state": state or ("promoted" if promoted else "observed"),
                    "successful": state not in FAILURE_STATES,
                    "promoted": promoted,
                    "gain": round(gain, 6),
                    "network": bool(payload.get("network")),
                    "error_type": _clean(payload.get("error_type"), 160),
                }
            )
        return lanes

    def _tuning_plan(self, result: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        gpu = policy_dynamic_value('dyn_c26cc4c6eb349fcf25beb9b4', dict(snapshot.get("gpu") or {}))
        total = _safe_number(gpu.get("memory_total_mb"))
        used = _safe_number(gpu.get("memory_used_mb"))
        tuner_snapshot = {
            "cpu_percent": _safe_number(
                snapshot.get("cpu_ewma_percent", snapshot.get("cpu_percent"))
            ),
            "gpu_percent": _safe_number(
                gpu.get("utilization_ewma_percent", gpu.get("utilization_percent"))
            ),
            "ram_percent": _safe_number(snapshot.get("ram_percent")),
            "vram_percent": (used / total * 100.0) if total > 0 else 0.0,
            "gpu_temp_c": _safe_number(
                gpu.get("temperature_ewma_c", gpu.get("temperature_c"))
            ),
            "free_disk_gb": _safe_number(snapshot.get("free_disk_gb")),
            "errors": sum(
                1 for item in self._lane_results(result) if not item.get("successful")
            ),
        }
        state = _read_json(self.state_path)
        settings = dict(state.get("tuning_settings") or {})
        settings = {
            "workers": int(settings.get("workers") or 1),
            "batch_size": int(settings.get("batch_size") or 4),
            "ffmpeg_threads": int(settings.get("ffmpeg_threads") or 2),
            "chunk_seconds": int(settings.get("chunk_seconds") or 300),
            "lane": str(settings.get("lane") or "hold"),
        }
        try:
            from novelfinder.services.safe_auto_tuning_v2 import bounded_canary, tuning_plan

            plan = tuning_plan(settings, tuner_snapshot, gpu_capable=bool(gpu.get("available")))
            plan["canary"] = bounded_canary(plan, max_changes=2)
            plan["settings"] = settings
            plan["telemetry"] = tuner_snapshot
            return _redact(plan)
        except Exception as exc:
            return {"safe": False, "changed": [], "error_type": type(exc).__name__}

    def _plan_actions(
        self,
        *,
        trace_id: str,
        result: dict[str, Any],
        snapshot: dict[str, Any],
    ) -> list[dict[str, Any]]:
        policy = policy_dynamic_value('dyn_4a267009e5c6d0b7767f9b51', self.policy())
        state = _read_json(self.state_path)
        actions: list[dict[str, Any]] = []
        now = time.time()
        last_learning = _safe_number(state.get("last_learning_epoch"))
        if policy.automatic_local_learning and now - last_learning >= policy.learning_interval_seconds:
            bucket = int(now // policy.learning_interval_seconds)
            actions.append(
                self.bus.enqueue(
                    trace_id=trace_id,
                    kind="consolidate_verified_learning",
                    action_class="observe",
                    payload={"maximum": policy.maximum_learning_lessons},
                    dedupe_key=f"r40-learning:{bucket}",
                )
            )
        tuning = self._tuning_plan(result, snapshot)
        canary = dict(tuning.get("canary") or {})
        if policy.automatic_tuning_candidate and tuning.get("safe") and canary.get("enabled"):
            digest = hashlib.sha256(
                json.dumps(canary, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:20]
            actions.append(
                self.bus.enqueue(
                    trace_id=trace_id,
                    kind="prepare_tuning_canary",
                    action_class="configure",
                    payload={"plan": tuning, "trace_id": trace_id},
                    dedupe_key=f"r40-canary:{digest}",
                )
            )
        return actions[: policy.maximum_actions_per_cycle]

    def _consolidate_learning(self, payload: dict[str, Any]) -> dict[str, Any]:
        maximum = max(1, min(40, int(payload.get("maximum") or 8)))
        from novelfinder.services.continuous_learning import ContinuousLearningEngine

        result = ContinuousLearningEngine(self.root).consolidate_local_learning(maximum=maximum)
        if (
            self.policy().wake_continuous_learning
            and result.get("worker_wake_supported") is True
            and int(result.get("new_lessons") or 0) > 0
        ):
            try:
                from novelfinder.services.continuous_learning import install_continuous_learning

                install_continuous_learning(self.root).wake()
                result["continuous_worker_woken"] = True
            except Exception:
                result["continuous_worker_woken"] = False
        else:
            result.setdefault("continuous_worker_woken", False)
        return _redact(result)

    def _prepare_tuning_candidate(self, payload: dict[str, Any]) -> dict[str, Any]:
        plan = dict(payload.get("plan") or {})
        candidate = {
            "version": VERSION,
            "created_at": utc_now(),
            "trace_id": _clean(payload.get("trace_id"), 80),
            "state": "shadow_candidate",
            "applied_to_stable": False,
            "requires_real_canary_measurement": True,
            "canary": plan.get("canary") or {},
            "telemetry": plan.get("telemetry") or {},
            "settings_before": plan.get("settings") or {},
        }
        atomic_write_json(self.candidate_path, _redact(candidate), indent=2, attempts=12)
        return {
            "state": "candidate_prepared",
            "path": str(self.candidate_path),
            "applied_to_stable": False,
        }

    def _remember_outcomes(
        self,
        *,
        trace_id: str,
        result: dict[str, Any],
        elapsed_seconds: float,
    ) -> dict[str, Any]:
        lanes = self._lane_results(result)
        active = [item for item in lanes if item.get("state") in ACTIVE_STATES]
        failed = [item for item in active if not item.get("successful")]
        successful = bool(not failed and str(result.get("last_cycle_state") or "").casefold() != "failed")
        quality = (sum(1 for item in active if item.get("successful")) / len(active)) if active else 1.0
        try:
            from novelfinder.services.evolutionary_memory import EvolutionaryMemory

            memory = EvolutionaryMemory(
                self.root / "data" / "learning" / "evolutionary_memory.sqlite"
            )
            memory.record_service_outcome(
                service="evolution_control_plane_r40",
                used=True,
                successful=successful,
                context_key=trace_id,
                confidence_before=0.0,
                confidence_after=quality,
                elapsed_seconds=elapsed_seconds,
                details={
                    "lane_count": len(active),
                    "failure_count": len(failed),
                    "promoted_count": sum(1 for item in active if item.get("promoted")),
                    "network_used": bool(result.get("network_used_last_cycle")),
                },
            )
            for item in active:
                memory.record_service_outcome(
                    service=f"resource:{item['lane']}",
                    used=True,
                    successful=bool(item.get("successful")),
                    context_key=trace_id,
                    confidence_before=0.0,
                    confidence_after=max(0.0, min(1.0, 0.5 + _safe_number(item.get("gain")))),
                    details=item,
                )
        except Exception as exc:
            return {
                "recorded": False,
                "lane_count": len(active),
                "error_type": type(exc).__name__,
            }
        return {
            "recorded": True,
            "lane_count": len(active),
            "failure_count": len(failed),
            "promoted_count": sum(1 for item in active if item.get("promoted")),
        }

    def integrate_cycle(self, context: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        trace_id = str(context.get("trace_id") or ("r40-" + uuid4().hex[:16]))
        started = _safe_number(context.get("started_at"), time.time())
        stage = "r40_observe"
        try:
            lanes = self._lane_results(result)
            self.pipeline.complete(stage, {"trace_id": trace_id, "lanes": len(lanes)})

            stage = "r40_decide"
            self.pipeline.start(stage, {"trace_id": trace_id})
            resources_after = policy_dynamic_value('dyn_f5bbf2e5d943078df9d2545d', self._snapshot())
            actions = self._plan_actions(
                trace_id=trace_id, result=result, snapshot=resources_after
            )
            self.pipeline.complete(stage, {"trace_id": trace_id, "actions": len(actions)})

            stage = "r40_act"
            self.pipeline.start(stage, {"trace_id": trace_id})
            dispatched = [self.bus.dispatch(str(action.get("action_id"))) for action in actions]
            self.pipeline.complete(
                stage,
                {
                    "trace_id": trace_id,
                    "completed": sum(1 for item in dispatched if item.get("status") == "completed"),
                    "waiting_human": sum(1 for item in dispatched if item.get("status") == "waiting_human"),
                },
            )

            stage = "r40_measure"
            self.pipeline.start(stage, {"trace_id": trace_id})
            elapsed = max(0.0, time.time() - started)
            measurement = {
                "elapsed_seconds": round(elapsed, 3),
                "resource_lanes": len(lanes),
                "failures": sum(1 for item in lanes if not item.get("successful")),
                "promotions": sum(1 for item in lanes if item.get("promoted")),
                "network_used": bool(result.get("network_used_last_cycle")),
                "resources_before": context.get("resources_before") or {},
                "resources_after": resources_after,
            }
            self.pipeline.complete(stage, {"trace_id": trace_id, **measurement})

            stage = "r40_learn"
            self.pipeline.start(stage, {"trace_id": trace_id})
            memory = self._remember_outcomes(
                trace_id=trace_id, result=result, elapsed_seconds=elapsed
            )
            learning_action = next(
                (item for item in dispatched if item.get("kind") == "consolidate_verified_learning"),
                {},
            )
            learning = dict(learning_action.get("outcome") or {})
            self.pipeline.complete(
                stage,
                {
                    "trace_id": trace_id,
                    "memory_recorded": bool(memory.get("recorded")),
                    "new_lessons": int(learning.get("new_lessons") or 0),
                },
            )

            previous = _read_json(self.state_path)
            if learning_action.get("status") == "completed":
                previous["last_learning_epoch"] = time.time()
            state = {
                **previous,
                "version": VERSION,
                "enabled": self.policy().enabled,
                "last_trace_id": trace_id,
                "last_cycle_started_at": context.get("started_at"),
                "last_cycle_finished_at": time.time(),
                "last_cycle_state": "completed",
                "measurement": _redact(measurement),
                "memory": _redact(memory),
                "learning": _redact(learning),
                "actions": {
                    "planned": len(actions),
                    "completed": sum(1 for item in dispatched if item.get("status") == "completed"),
                    "waiting_human": sum(1 for item in dispatched if item.get("status") == "waiting_human"),
                    "blocked": sum(1 for item in dispatched if item.get("status") == "blocked"),
                    "failed": sum(1 for item in dispatched if item.get("status") == "failed"),
                },
                "stable_code_mutation": False,
                "automatic_external_spending": False,
                "updated_at": utc_now(),
            }
            atomic_write_json(self.state_path, state, indent=2, attempts=12)
            self._emit(
                "finish",
                "resource_cycle",
                trace_id=trace_id,
                elapsed_seconds=elapsed,
                actions=state["actions"],
                memory=memory,
            )
            return {
                "version": VERSION,
                "state": "completed",
                "trace_id": trace_id,
                "stages": {name: "complete" for name in STAGES},
                "measurement": state["measurement"],
                "memory": state["memory"],
                "learning": state["learning"],
                "actions": state["actions"],
                "stable_code_mutation": False,
                "automatic_external_spending": False,
            }
        except Exception as exc:
            try:
                self.pipeline.fail(stage, exc, {"trace_id": trace_id})
            except Exception:
                pass
            degraded = {
                "version": VERSION,
                "state": "degraded",
                "trace_id": trace_id,
                "error_type": type(exc).__name__,
                "error": _clean(exc, 1200),
                "original_cycle_preserved": True,
                "stable_code_mutation": False,
                "updated_at": utc_now(),
            }
            try:
                atomic_write_json(self.state_path, degraded, indent=2, attempts=12)
            except Exception:
                pass
            self._emit("error", "resource_cycle", **degraded)
            return degraded

    def record_original_failure(self, context: dict[str, Any], error: Exception) -> None:
        trace_id = str(context.get("trace_id") or "r40-unknown")
        try:
            self.pipeline.fail("r40_observe", error, {"trace_id": trace_id})
        except Exception:
            pass
        self._emit(
            "error",
            "resource_cycle_original",
            trace_id=trace_id,
            error_type=type(error).__name__,
            error=_clean(error, 1200),
        )

    def status(self) -> dict[str, Any]:
        state = _read_json(self.state_path)
        try:
            pipeline = self.pipeline.summary()
        except Exception as exc:
            pipeline = {"error_type": type(exc).__name__}
        try:
            actions = self.bus.summary(limit=30)
        except Exception as exc:
            actions = {"counts": {}, "actions": [], "error_type": type(exc).__name__}
        return {
            "version": VERSION,
            "public_identity": "NovelFinder 1.0.1 Stable",
            "enabled": self.policy().enabled,
            "policy": asdict(self.policy()),
            "state": state,
            "pipeline": pipeline,
            "action_bus": actions,
            "tuning_candidate": _read_json(self.candidate_path),
            "stable_code_mutation": False,
            "automatic_external_spending": False,
        }


def integration_status(root: Path | str) -> dict[str, Any]:
    return EvolutionControlPlane(root).status()
