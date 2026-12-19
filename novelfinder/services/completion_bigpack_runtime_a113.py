from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

"""Fail-closed orchestration layer for Codex Solo in Central de Trabalho AI."""

from datetime import datetime, timezone
from collections import Counter
import json
import math
import os
from pathlib import Path
import tempfile
import time
from typing import Any

from .completion_priority_rack_a113 import actionability_reasons, infer_action_kind, is_programming_item, rank_work_items
from .completion_process_authority_a113 import snapshot as process_snapshot
from .completion_queue_authority_a113 import AtomicHandoffQueue
from .completion_solo_code_engine_a113 import CodexSoloCodeEngine
from .completion_solo_contract_a113 import ensure_policy, evaluate_item, safe_resource_policy


VERSION = "A1.13.12.10.13A.4-codex-solo-runtime-1"
SELECTION_COOLDOWN_SECONDS = policy_dynamic_value('dyn_5870557b037a94a0350006c3', 24 * 60 * 60)
CYCLE_HISTORY_MAX_FILES = 512
CYCLE_HISTORY_MAX_AGE_SECONDS = 14 * 24 * 60 * 60


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


class CodexSoloRuntime:
    """Ranks work and performs only explicitly safe local control-plane actions."""

    def __init__(self, root: Path | str, supervisor: Any) -> None:
        self.root = Path(root).resolve()
        self.supervisor = supervisor
        self.queue = AtomicHandoffQueue(self.root)
        self.code_engine = CodexSoloCodeEngine(self.root, supervisor.store)
        ensure_policy(self.root)

    @property
    def status_path(self) -> Path:
        return self.root / "data" / "diagnostics" / "a11313a_codex_solo" / "latest.json"

    @property
    def status_snapshot_path(self) -> Path:
        return self.root / "data" / "diagnostics" / "a11313a_codex_solo" / "status_snapshot.json"

    @property
    def current_status_path(self) -> Path:
        return self.root / "data" / "diagnostics" / "a11313a_codex_solo" / "current.json"

    @property
    def cycle_history_dir(self) -> Path:
        return self.root / "data" / "diagnostics" / "a11313a_codex_solo" / "cycles"

    @property
    def ledger_path(self) -> Path:
        return self.root / "data" / "work_control" / "codex_solo_selection_ledger.json"

    def _prune_cycle_history(self) -> dict[str, int]:
        directory = self.cycle_history_dir
        if not directory.is_dir():
            return {"removed": 0, "kept": 0}
        now = time.time()
        files = []
        for path in directory.glob("cycle_*.json"):
            try:
                files.append((path.stat().st_mtime, path))
            except OSError:
                continue
        files.sort(reverse=True)
        removed = 0
        for index, (mtime, path) in enumerate(files):
            too_many = index >= CYCLE_HISTORY_MAX_FILES
            too_old = (now - mtime) > CYCLE_HISTORY_MAX_AGE_SECONDS
            if not (too_many or too_old):
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return {"removed": removed, "kept": max(0, len(files) - removed)}


    @staticmethod
    def _selection_key(item: dict[str, Any]) -> str:
        return "|".join(str(item.get(key) or "") for key in (
            "work_id", "input_fingerprint", "error_hash", "source", "stage",
        ))

    def _load_ledger(self) -> dict[str, Any]:
        try:
            value = json.loads(self.ledger_path.read_text(encoding="utf-8-sig"))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _a1531_refactor_alias_key(selection_key):
        """Share cooldown only for exact-content latest/dated refactor mirrors."""
        import re
        parts = str(selection_key).split("|")
        if len(parts) != 5:
            return None
        _, fingerprint, error_hash, source, stage = parts
        if stage != "bounded_continuous_improvement":
            return None
        if not re.fullmatch(r"[0-9a-fA-F]{64}", fingerprint):
            return None
        normalized = source.replace(chr(92), "/").casefold()
        parent, separator, filename = normalized.rpartition("/")
        if not separator or not parent.endswith("/data/engineering_nervous_system/improvement"):
            return None
        if not re.fullmatch(r"bounded_refactor_(?:latest|[0-9]{8}-[0-9]{6}-[0-9]{6})\.json", filename):
            return None
        return (parent, fingerprint.lower(), error_hash, stage)

    @staticmethod
    def _a153611s2c1_parse_dt(
        value: Any,
    ):
        if not value:
            return None

        try:
            parsed = datetime.fromisoformat(
                str(value).replace(
                    "Z",
                    "+00:00",
                )
            )

            if parsed.tzinfo is None:
                parsed = parsed.replace(
                    tzinfo=timezone.utc
                )

            return parsed.astimezone(
                timezone.utc
            )

        except Exception:
            return None

    @staticmethod
    def _a153611s2c1_clamp(
        value: Any,
        low: float = 0.0,
        high: float = 1.0,
    ) -> float:
        try:
            number = float(
                value
            )
        except Exception:
            number = 0.0

        return max(
            low,
            min(
                high,
                number,
            ),
        )

    def _a153611s2c1_fairness_context(
        self,
        items: list[dict[str, Any]],
        ledger: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        """Generic bounded progress debt.

        Fairness identity is work_id only.
        Selection-key fingerprint remains cooldown-only identity.
        """

        entries = (
            ledger.get(
                "entries"
            )
            if isinstance(
                ledger,
                dict,
            )
            and isinstance(
                ledger.get(
                    "entries"
                ),
                dict,
            )
            else {}
        )

        selection_count = Counter()
        latest_selection = {}

        for entry in entries.values():

            if not isinstance(
                entry,
                dict,
            ):
                continue

            work_id = str(
                entry.get(
                    "work_id"
                )
                or ""
            )

            if not work_id:
                continue

            selection_count[
                work_id
            ] += 1

            selected_at = (
                self._a153611s2c1_parse_dt(
                    entry.get(
                        "selected_at"
                    )
                )
            )

            if selected_at is None:
                continue

            prior = latest_selection.get(
                work_id
            )

            if (
                prior is None
                or selected_at > prior
            ):
                latest_selection[
                    work_id
                ] = selected_at

        now = datetime.now(
            timezone.utc
        )

        actionable_states = {
            "ready",
            "retry",
            "review",
            "running",
            "stalled",
        }

        output = {}

        for item in items:

            if not isinstance(
                item,
                dict,
            ):
                continue

            work_id = str(
                item.get(
                    "work_id"
                )
                or ""
            )

            if not work_id:
                continue

            metadata = (
                item.get(
                    "metadata"
                )
                if isinstance(
                    item.get(
                        "metadata"
                    ),
                    dict,
                )
                else {}
            )

            state = str(
                item.get(
                    "state"
                )
                or ""
            ).casefold()

            first_seen = (
                self._a153611s2c1_parse_dt(
                    item.get(
                        "first_seen_at"
                    )
                )
            )

            last_action = (
                self._a153611s2c1_parse_dt(
                    item.get(
                        "last_action_at"
                    )
                )
            )

            updated = (
                self._a153611s2c1_parse_dt(
                    item.get(
                        "updated_at"
                    )
                )
            )

            reference = (
                last_action
                or first_seen
                or updated
            )

            if reference is not None:

                age_hours = max(
                    0.0,
                    (
                        now - reference
                    ).total_seconds()
                    / 3600.0,
                )

            else:

                try:
                    age_hours = max(
                        0.0,
                        float(
                            metadata.get(
                                "source_age_hours"
                            )
                            or 0.0
                        ),
                    )
                except Exception:
                    age_hours = 0.0

            queue_age = (
                self._a153611s2c1_clamp(
                    math.log1p(
                        age_hours
                    )
                    /
                    math.log1p(
                        24.0 * 14.0
                    )
                )
            )

            latest = latest_selection.get(
                work_id
            )

            if latest is None:

                selection_recency = 1.0
                hours_since_selection = None

            else:

                hours_since_selection = max(
                    0.0,
                    (
                        now - latest
                    ).total_seconds()
                    / 3600.0,
                )

                selection_recency = (
                    self._a153611s2c1_clamp(
                        1.0
                        - math.exp(
                            -hours_since_selection
                            / 6.0
                        )
                    )
                )

            count = int(
                selection_count.get(
                    work_id,
                    0,
                )
            )

            frequency = (
                1.0
                /
                math.sqrt(
                    1.0
                    + max(
                        0,
                        count,
                    )
                )
            )

            attempts = max(
                0,
                int(
                    item.get(
                        "attempts"
                    )
                    or 0
                ),
            )

            unacted = (
                1.0
                if last_action is None
                else 0.0
            )

            attempt_debt = (
                1.0
                /
                (
                    1.0
                    + attempts
                )
            )

            actionable = (
                1.0
                if state in actionable_states
                else 0.0
            )

            raw_debt = (
                0.25 * queue_age
                + 0.35 * selection_recency
                + 0.20 * frequency
                + 0.10 * unacted
                + 0.10 * attempt_debt
            )

            if actionable <= 0.0:
                raw_debt *= 0.20

            progress_debt = (
                self._a153611s2c1_clamp(
                    raw_debt
                )
            )

            fairness_multiplier = max(
                1.0,
                min(
                    1.80,
                    1.0
                    + 0.80
                    * progress_debt,
                ),
            )

            output[
                work_id
            ] = {
                "version":
                    "A15.36.1.1S.2C.1H",
                "identity":
                    "work_id",
                "selection_count":
                    count,
                "queue_age_component":
                    queue_age,
                "selection_recency_component":
                    selection_recency,
                "frequency_component":
                    frequency,
                "unacted_component":
                    unacted,
                "attempt_component":
                    attempt_debt,
                "actionable":
                    actionable,
                "progress_debt":
                    progress_debt,
                "fairness_multiplier":
                    fairness_multiplier,
                "hours_since_selection":
                    hours_since_selection,
            }

        return output

    def _a15162_eligible_items_original(
        self,
        items: list[dict[str, Any]],
        ledger_snapshot: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        now = time.time()

        ledger = (
            ledger_snapshot
            if isinstance(
                ledger_snapshot,
                dict,
            )
            else self._load_ledger()
        )
        entries = ledger.get("entries") if isinstance(ledger.get("entries"), dict) else {}
        # Snapshot active alias groups once; retain the existing ledger policy.
        active_aliases = set()
        for selection_key, entry in entries.items():
            alias_key = self._a1531_refactor_alias_key(selection_key)
            if alias_key is not None and self._a1522_prior_blocks(entry, now):
                active_aliases.add(alias_key)
        eligible: list[dict[str, Any]] = []
        historical = 0
        cooling_down = 0
        alias_cooling_down = 0
        for item in items:
            if actionability_reasons(item):
                historical += 1
                continue
            prior = entries.get(
                self._selection_key(item)
            )

            if (
                isinstance(prior, dict)
                and self._a1522_prior_blocks(
                    prior,
                    now,
                )
            ):
                cooling_down += 1
                continue
            alias_key = self._a1531_refactor_alias_key(self._selection_key(item))
            if alias_key is not None and alias_key in active_aliases:
                cooling_down += 1
                alias_cooling_down += 1
                continue
            eligible.append(item)
        return eligible, {
            "historical_filtered": historical,
            "cooldown_filtered": cooling_down,
            "refactor_alias_cooldown_filtered": alias_cooling_down,
        }

    @staticmethod
    def _a1522_int(
        value: Any,
        default: int = 0,
    ) -> int:
        try:
            return int(value)
        except Exception:
            return int(default)

    def _a1522_retry_class(
        self,
        result: dict[str, Any],
    ) -> str:
        """Classify selection result by recoverability."""

        if not isinstance(result, dict):
            return "UNKNOWN"

        status = str(
            result.get("status")
            or ""
        ).strip()

        if status == "SOLO_CODE_PLAN_INSUFFICIENT":
            return "PLAN_INSUFFICIENT"

        if status != "SOLO_CODE_PROPOSAL_REJECTED":
            return "CONCLUSIVE_OR_DEFAULT"

        inspected_raw = result.get(
            "validator_inspected"
        )

        inspected = (
            None
            if inspected_raw is None
            else self._a1522_int(
                inspected_raw,
                0,
            )
        )

        shape = result.get(
            "proposal_shape"
        )

        replacement_count = None

        if isinstance(shape, dict):
            replacement_count = self._a1522_int(
                shape.get(
                    "replacement_count"
                ),
                0,
            )

        counts = result.get(
            "validator_rejection_counts"
        )

        if not isinstance(counts, dict):
            counts = {}

        if (
            inspected == 0
            or replacement_count == 0
        ):
            return "EMPTY_OR_UNSTRUCTURED_PROPOSAL"

        if self._a1522_int(
            counts.get("old_not_found"),
            0,
        ) > 0:
            return "OLD_NOT_FOUND"

        if self._a1522_int(
            counts.get("old_not_unique"),
            0,
        ) > 0:
            return "OLD_NOT_UNIQUE"

        if self._a1522_int(
            counts.get(
                "unsafe_or_unknown_path"
            ),
            0,
        ) > 0:
            return "TARGET_CONTRACT_REJECTED"

        return "PROPOSAL_REJECTED_OTHER"

    def _a1522_selection_cooldown(
        self,
        result: dict[str, Any],
        prior: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return bounded cooldown metadata for a selection result.

        Repeated recoverable failures back off exponentially, but can never
        inherit the legacy 24 hour terminal cooldown.
        """

        prior = (
            prior
            if isinstance(prior, dict)
            else {}
        )

        status = str(
            result.get("status")
            or ""
        ).strip()

        retry_class = (
            self._a1522_retry_class(
                result
            )
        )

        prior_status = str(
            prior.get("result_status")
            or ""
        ).strip()

        prior_class = str(
            prior.get("retry_class")
            or ""
        ).strip()

        prior_streak = self._a1522_int(
            prior.get("rejection_streak"),
            0,
        )

        if (
            status == "SOLO_CODE_PROPOSAL_REJECTED"
            and prior_status == status
            and (
                not prior_class
                or prior_class == retry_class
            )
        ):
            streak = prior_streak + 1
        elif status == "SOLO_CODE_PROPOSAL_REJECTED":
            streak = 1
        else:
            streak = 0

        # Base seconds encode recoverability.
        if retry_class == "EMPTY_OR_UNSTRUCTURED_PROPOSAL":
            base = 90
            cap = 900
        elif retry_class in {
            "OLD_NOT_FOUND",
            "OLD_NOT_UNIQUE",
        }:
            base = 180
            cap = 1200
        elif retry_class == "TARGET_CONTRACT_REJECTED":
            base = 300
            cap = 1800
        elif retry_class == "PROPOSAL_REJECTED_OTHER":
            base = 300
            cap = 1800
        elif retry_class == "PLAN_INSUFFICIENT":
            base = 180
            cap = 900
        else:
            base = int(
                SELECTION_COOLDOWN_SECONDS
            )
            cap = base

        if streak > 0:
            exponent = min(
                max(streak - 1, 0),
                4,
            )

            seconds = min(
                cap,
                base * (2 ** exponent),
            )
        else:
            seconds = base

        return {
            "status": status,
            "retry_class": retry_class,
            "rejection_streak": streak,
            "base_seconds": int(base),
            "cooldown_seconds": int(seconds),
            "cooldown_cap_seconds": int(cap),
            "recoverable": retry_class in {
                "EMPTY_OR_UNSTRUCTURED_PROPOSAL",
                "OLD_NOT_FOUND",
                "OLD_NOT_UNIQUE",
                "TARGET_CONTRACT_REJECTED",
                "PROPOSAL_REJECTED_OTHER",
                "PLAN_INSUFFICIENT",
            },
        }

    def _a1522_prior_blocks(
        self,
        prior: dict[str, Any],
        now: float,
    ) -> bool:
        """Apply compatibility policy to old ledger rows.

        Legacy SOLO_CODE_PROPOSAL_REJECTED rows were assigned 24h blindly.
        Those rows contain no A15.22 cooldown metadata, so they are released
        once after upgrade and receive the new bounded policy on next select.
        """

        if not isinstance(prior, dict):
            return False

        try:
            until = float(
                prior.get(
                    "next_eligible_epoch"
                )
                or 0.0
            )
        except Exception:
            until = 0.0

        if until <= now:
            return False

        status = str(
            prior.get("result_status")
            or ""
        ).strip()

        if (
            status
            == "SOLO_CODE_PROPOSAL_REJECTED"
            and "cooldown_seconds"
            not in prior
        ):
            return False

        return True

    def _record_selection(self, item: dict[str, Any], result: dict[str, Any]) -> None:
        ledger = self._load_ledger()
        entries = (
            ledger.get("entries")
            if isinstance(
                ledger.get("entries"),
                dict,
            )
            else {}
        )

        key = self._selection_key(
            item
        )

        prior = (
            entries.get(key)
            if isinstance(
                entries.get(key),
                dict,
            )
            else {}
        )

        cooldown = (
            self._a1522_selection_cooldown(
                result,
                prior,
            )
        )

        seconds = max(
            1,
            int(
                cooldown.get(
                    "cooldown_seconds"
                )
                or 1
            ),
        )

        entries[key] = {
            "work_id": str(
                item.get("work_id")
                or ""
            ),
            "input_fingerprint": str(
                item.get("input_fingerprint")
                or item.get("error_hash")
                or ""
            ),
            "result_status": str(
                result.get("status")
                or ""
            ),
            "selected_at": utc_now(),
            "next_eligible_epoch": (
                time.time()
                + seconds
            ),
            "cooldown_seconds": seconds,
            "retry_class": cooldown.get(
                "retry_class"
            ),
            "recoverable": bool(
                cooldown.get(
                    "recoverable"
                )
            ),
            "rejection_streak": int(
                cooldown.get(
                    "rejection_streak"
                )
                or 0
            ),
            "cooldown_cap_seconds": int(
                cooldown.get(
                    "cooldown_cap_seconds"
                )
                or seconds
            ),
            "cooldown_policy_version": (
                "A1.13.13A.10.9.15.22"
            ),
        }
        if len(entries) > 4096:
            ordered = sorted(entries.items(), key=lambda pair: float(pair[1].get("next_eligible_epoch") or 0.0), reverse=True)
            entries = dict(ordered[:4096])
        _atomic_json(self.ledger_path, {
            "version": VERSION,
            "updated_at": utc_now(),
            "cooldown_seconds": SELECTION_COOLDOWN_SECONDS,
            "cooldown_policy": (
                "result_aware_bounded_backoff"
            ),
            "cooldown_policy_version": (
                "A1.13.13A.10.9.15.22"
            ),
            "entries": entries,
        })

    def open_items(self, limit: int = 1) -> list[dict[str, Any]]:
        # The limit bounds the eligible selection window, not the raw
        # discovery prefix. Historical/cooling rows must not hide later work.
        page_size = max(1, min(1000, int(limit)))
        store = self.supervisor.store
        iter_pages = getattr(store, "iter_open_pages", None)
        if not callable(iter_pages):
            # Preserve compatibility with older adapters and test stores.
            rows = store.list_open(page_size)
            return [dict(row) for row in rows if isinstance(row, dict)]

        items: list[dict[str, Any]] = []
        eligible_window: list[dict[str, Any]] = []
        ledger_snapshot = self._load_ledger()
        pages = iter_pages(page_size)
        try:
            for page in pages:
                new_items = [dict(row) for row in page if isinstance(row, dict)]
                items.extend(new_items)
                # Keep cross-page deduplication without rechecking every
                # discarded historical row on each successive page. The caller
                # still revalidates all returned rows before selecting work.
                eligible_window, _ = self._eligible_items(
                    eligible_window + new_items, ledger_snapshot=ledger_snapshot,
                )
                if len(eligible_window) >= page_size:
                    break
        finally:
            pages.close()
        # Keep filtered rows so status and cycle retain their existing hygiene
        # counts and distinguish an empty backlog from an ineligible backlog.
        return items

    def status(self, scan_processes: bool = False) -> dict[str, Any]:
        items = self.open_items()

        ledger_snapshot = self._load_ledger()

        eligible, hygiene = self._eligible_items(
            items,
            ledger_snapshot=ledger_snapshot,
        )

        fairness_context = (
            self._a153611s2c1_fairness_context(
                eligible,
                ledger_snapshot,
            )
        )

        report: dict[str, Any] = {
            "version": VERSION,
            "status": "READY" if eligible else "COOLDOWN" if items else "IDLE_REAL",
            "at": utc_now(),
            "ranked": rank_work_items(
                eligible,
                fairness_context=fairness_context,
            ),
            "rack_hygiene": hygiene,
            "queue": self.queue.counts(),
            "resource_policy": safe_resource_policy(self.root),
            "public_identity": "NovelFinder 1.0.1 Stable",
            "automatic_paid": False,
            "media_execution": False,
            "external_publication": False,
        }
        if scan_processes:
            report["process_authority"] = process_snapshot(self.root)
        # A status read must never erase the last execution receipt.
        try:
            previous = json.loads(self.status_path.read_text(encoding="utf-8-sig"))
            if isinstance(previous, dict):
                report["last_cycle"] = {
                    "version": previous.get("version"), "status": previous.get("status"),
                    "at": previous.get("at"), "selected": (previous.get("selected") or {}).get("work_id"),
                    "result_status": (previous.get("result") or {}).get("status"),
                }
        except Exception:
            pass
        _atomic_json(self.status_snapshot_path, report)
        _atomic_json(self.current_status_path, report)
        return report

    def _a15162_cycle_original(self, scan_first: bool = True) -> dict[str, Any]:
        scan: dict[str, Any] | None = None
        if scan_first:
            scan = self.supervisor.scan()
        items = self.open_items()

        ledger_snapshot = self._load_ledger()

        eligible, hygiene = self._eligible_items(
            items,
            ledger_snapshot=ledger_snapshot,
        )

        fairness_context = (
            self._a153611s2c1_fairness_context(
                eligible,
                ledger_snapshot,
            )
        )

        ranked = rank_work_items(
            eligible,
            fairness_context=fairness_context,
        )
        if not ranked:
            return self.status(scan_processes=False)

        by_id = {str(item.get("work_id") or ""): item for item in items}
        selected_rank = ranked[0]
        item = by_id.get(str(selected_rank.get("work_id") or ""), {})
        decision = evaluate_item(item, self.root)
        result: dict[str, Any]
        if decision.lane == "human_gate":
            result = {
                "status": "HUMAN_GATE",
                "work_id": decision.work_id,
                "reasons": list(decision.reasons),
                "next_rule": decision.next_rule,
            }
        else:
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            action = infer_action_kind(item)
            if is_programming_item(item) and action == "code_fix" and decision.lane in {"solo_execute", "solo_prepare"}:
                code_result = self.code_engine.prepare(item)
                result = dict(code_result)
                if code_result.get("status") == "SOLO_CODE_CANDIDATE_PREPARED":
                    review_payload = {
                        "work_id": decision.work_id, "requested_action": "review_validated_candidate",
                        "input_fingerprint": item.get("input_fingerprint") or item.get("error_hash") or "",
                        "source": item.get("source"), "summary": item.get("summary"), "domain": item.get("domain"),
                        "stage": item.get("stage"), "candidate": code_result.get("candidate"),
                        "receipt": code_result.get("receipt"), "resource_policy": safe_resource_policy(self.root),
                        "authority_lane": "solo_prepare", "decision_reasons": list(decision.reasons),
                    }
                    queued = self.queue.enqueue(review_payload)
                    result["queue"] = queued
                    result["handoff_accepted"] = (
                        queued.get("status") in {
                            "QUEUED", "ALREADY_QUEUED", "ALREADY_CLAIMED_OR_COMPLETED",
                        }
                        and queued.get("fingerprint") == self.queue.fingerprint(review_payload)
                    )
                    if not result["handoff_accepted"]:
                        # Candidate generation is not proof that this candidate
                        # reached review. Preserve the result and retry policy.
                        result["preparation_status"] = code_result["status"]
                        result["status"] = "SOLO_CODE_HANDOFF_DEFERRED"
            elif decision.lane == "solo_execute" and action in {"inspect", "verify", "close"}:
                # Reuse the authoritative scan already produced at cycle start.
                # Fall back to a fresh scan only when scan_first=False.
                rescan = scan if scan is not None else self.supervisor.scan()
                result = {"status": "SOLO_VERIFIED_BY_RESCAN", "work_id": decision.work_id, "scan": rescan}
            else:
                handoff = {
                    "work_id": decision.work_id,
                    "requested_action": "prepare_candidate" if decision.lane == "solo_prepare" else action,
                    "input_fingerprint": item.get("input_fingerprint") or item.get("error_hash") or "",
                    "source": item.get("source"),
                    "summary": item.get("summary"),
                    "domain": item.get("domain"),
                    "stage": item.get("stage"),
                    "next_action": metadata.get("ai_next_action") or "",
                    "target_files": metadata.get("ai_target_files") or [],
                    "validation": metadata.get("ai_validation") or [],
                    "resource_policy": safe_resource_policy(self.root),
                    "authority_lane": decision.lane,
                    "decision_reasons": list(decision.reasons),
                }
                queued = self.queue.enqueue(handoff)
                result = {"status": "SOLO_PREPARED", "work_id": decision.work_id, "queue": queued}

        self._record_selection(item, result)

        report = {
            "version": VERSION,
            "status": "WORK_SELECTED",
            "at": utc_now(),
            "selected": selected_rank,
            "decision": decision.to_dict(),
            "result": result,
            "scan": scan,
            "queue": self.queue.counts(),
            "ranked": ranked,
            "rack_hygiene": hygiene,
            "public_identity": "NovelFinder 1.0.1 Stable",
        }
        _atomic_json(self.status_path, report)
        stamp = str(report["at"]).replace(":", "").replace("-", "").replace("+", "_")
        _atomic_json(self.cycle_history_dir / f"cycle_{stamp}_{decision.work_id[:12]}.json", report)
        self._prune_cycle_history()
        return report

    # A15308231_AUTONOMOUS_PROMOTION_BRIDGE

    def _a15308231_extract_promotion_payload(self, value):

        if not isinstance(
            value,
            dict,
        ):

            return None

        # A1.13.13A.10.9.15.30.8.2.31.2.2.5
        #
        # completion_solo_code_engine.prepare() returns a cycle/report
        # envelope whose actionable candidate may live under "result".
        #
        # Preserve full backward compatibility:
        #   1. authoritative flat promotion payload remains unchanged;
        #   2. nested result is used only when the top level does not
        #      already carry a complete promotion identity;
        #   3. nested data is copied, never mutated in-place.
        top_level_complete = bool(
            str(
                value.get(
                    "work_id"
                )
                or ""
            ).strip()
            and (
                value.get(
                    "candidate"
                )
                or value.get(
                    "candidate_root"
                )
            )
            and (
                value.get(
                    "receipt"
                )
                or value.get(
                    "candidate_receipt"
                )
            )
        )

        if not top_level_complete:

            nested_result = value.get(
                "result"
            )

            if isinstance(
                nested_result,
                dict,
            ):

                nested_complete = bool(
                    str(
                        nested_result.get(
                            "work_id"
                        )
                        or ""
                    ).strip()
                    and (
                        nested_result.get(
                            "candidate"
                        )
                        or nested_result.get(
                            "candidate_root"
                        )
                    )
                    and (
                        nested_result.get(
                            "receipt"
                        )
                        or nested_result.get(
                            "candidate_receipt"
                        )
                    )
                )

                if nested_complete:

                    nested_value = dict(
                        nested_result
                    )

                    # Resource policy belongs to the outer cycle envelope
                    # in some producer paths. Preserve it when the nested
                    # result does not already provide one.
                    if (
                        not isinstance(
                            nested_value.get(
                                "resource_policy"
                            ),
                            dict,
                        )
                        and isinstance(
                            value.get(
                                "resource_policy"
                            ),
                            dict,
                        )
                    ):

                        nested_value[
                            "resource_policy"
                        ] = dict(
                            value[
                                "resource_policy"
                            ]
                        )

                    value = nested_value

        work_id = str(
            value.get(
                "work_id"
            )
            or ""
        ).strip()

        candidate = (
            value.get(
                "candidate"
            )
            or
            value.get(
                "candidate_root"
            )
        )

        receipt = (
            value.get(
                "receipt"
            )
            or
            value.get(
                "candidate_receipt"
            )
        )

        requested_action = str(
            value.get(
                "requested_action"
            )
            or ""
        ).strip()

        if not all(
            (
                work_id,
                candidate,
                receipt,
            )
        ):

            return None

        if (
            requested_action
            and
            requested_action
            !=
            "review_validated_candidate"
        ):

            return None

        return {
            "work_id":
                work_id,

            "candidate":
                str(
                    candidate
                ),

            "receipt":
                str(
                    receipt
                ),

            "requested_action":
                "review_validated_candidate",

            "resource_policy":
                (
                    value.get(
                        "resource_policy"
                    )
                    if isinstance(
                        value.get(
                            "resource_policy"
                        ),
                        dict,
                    )
                    else {}
                ),
        }


    def _a15308231_load_receipt(
        self,
        receipt_path,
    ):

        # A15308231222_FAIL_CLOSED_RECEIPT_PATH

        if (
            receipt_path is None
            or
            not str(
                receipt_path
            ).strip()
        ):

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_missing",
            }

        if not isinstance(
            receipt_path,
            (
                str,
                bytes,
                os.PathLike,
            ),
        ):

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_invalid_path_type",
            }

        import json

        from pathlib import Path

        path = Path(
            receipt_path
        ).resolve()

        if not path.is_file():

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_missing",
            }

        try:

            payload = json.loads(
                path.read_text(
                    encoding="utf-8-sig"
                )
            )

        except Exception:

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_invalid_json",
            }

        if not isinstance(
            payload,
            dict,
        ):

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_not_dict",
            }

        return {
            "ok":
                True,

            "payload":
                payload,

            "path":
                str(
                    path
                ),
        }


    def _a15308231_build_authority_request(
        self,
        payload,
    ):

        # A15308231222_FAIL_CLOSED_PROMOTION_PREFLIGHT

        if not isinstance(
            payload,
            dict,
        ):

            return {
                "ok":
                    False,

                "reason":
                    "promotion_payload_not_dict",
            }

        preflight_work_id = str(
            payload.get(
                "work_id"
            )
            or ""
        ).strip()

        if not preflight_work_id:

            return {
                "ok":
                    False,

                "reason":
                    "work_id_missing",
            }

        preflight_candidate = (
            payload.get(
                "candidate"
            )
            or
            payload.get(
                "candidate_root"
            )
        )

        if not preflight_candidate:

            return {
                "ok":
                    False,

                "reason":
                    "candidate_missing",
            }

        preflight_receipt = (
            payload.get(
                "receipt"
            )
            or
            payload.get(
                "candidate_receipt"
            )
        )

        if not preflight_receipt:

            return {
                "ok":
                    False,

                "reason":
                    "candidate_receipt_missing",
            }

        loaded = self._a15308231_load_receipt(
            payload.get(
                "receipt"
            )
        )

        if not loaded.get(
            "ok"
        ):

            return {
                "ok":
                    False,

                "reason":
                    loaded.get(
                        "reason"
                    ),
            }

        receipt = loaded[
            "payload"
        ]

        work_id = str(
            payload.get(
                "work_id"
            )
            or ""
        )

        receipt_work_id = str(
            receipt.get(
                "work_id"
            )
            or ""
        )

        if (
            not work_id
            or
            receipt_work_id
            !=
            work_id
        ):

            return {
                "ok":
                    False,

                "reason":
                    "work_id_mismatch",
            }

        targets = list(
            receipt.get(
                "target_files"
            )
            or []
        )

        baseline = (
            receipt.get(
                "generation_baseline_sha256"
            )
            if isinstance(
                receipt.get(
                    "generation_baseline_sha256"
                ),
                dict,
            )
            else {}
        )

        candidate_hashes = (
            receipt.get(
                "candidate_sha256"
            )
            if isinstance(
                receipt.get(
                    "candidate_sha256"
                ),
                dict,
            )
            else {}
        )

        if not targets:

            return {
                "ok":
                    False,

                "reason":
                    "target_files_missing",
            }

        for target in targets:

            if target not in baseline:

                return {
                    "ok":
                        False,

                    "reason":
                        "generation_baseline_missing",
                }

            if target not in candidate_hashes:

                return {
                    "ok":
                        False,

                    "reason":
                        "candidate_hash_missing",
                }

        incoming_policy = (
            payload.get(
                "resource_policy"
            )
            if isinstance(
                payload.get(
                    "resource_policy"
                ),
                dict,
            )
            else {}
        )

        resource_policy = dict(
            incoming_policy
        )

        # Absolute local authority rule:
        # paid execution is never inferred automatically.

        resource_policy[
            "automatic_paid"
        ] = False

        return {
            "ok":
                True,

            "receipt":
                receipt,

            "authority_request": {
                "work_id":
                    work_id,

                "target_files":
                    targets,

                "generation_baseline_sha256":
                    baseline,

                "candidate_sha256":
                    candidate_hashes,

                "ttl_seconds":
                    120,

                "generator_direct_apply":
                    False,

                "automatic_paid":
                    False,

                "resource_policy":
                    resource_policy,
            },

            "review_payload": {
                "work_id":
                    work_id,

                "candidate":
                    str(
                        payload.get(
                            "candidate"
                        )
                    ),

                "receipt":
                    str(
                        payload.get(
                            "receipt"
                        )
                    ),

                "requested_action":
                    "review_validated_candidate",

                "resource_policy":
                    resource_policy,
            },
        }


    def _a15308231_promote_validated_candidate(
        self,
        payload,
        *,
        issuer_module=None,
        autorun_module=None,
        root=None,
    ):

        import importlib

        from pathlib import Path

        prepared = (
            self._a15308231_build_authority_request(
                payload
            )
        )

        if not prepared.get(
            "ok"
        ):

            return {
                "status":
                    "AUTONOMOUS_PROMOTION_BLOCKED",

                "committed":
                    False,

                "reason":
                    prepared.get(
                        "reason"
                    ),

                "production_mutation":
                    False,
            }

        if issuer_module is None:

            issuer_module = (
                importlib.import_module(
                    "novelfinder.services."
                    "autonomous_authority_issuer_a15308227"
                )
            )

        if autorun_module is None:

            autorun_module = (
                importlib.import_module(
                    "novelfinder.services."
                    "codex_solo_autorun_a15182"
                )
            )

        issue_authority = getattr(
            issuer_module,
            "issue_authority",
            None,
        )

        revoke_authority = getattr(
            issuer_module,
            "revoke_authority",
            None,
        )

        recover_issuer_state = getattr(
            issuer_module,
            "recover_issuer_state",
            None,
        )

        review_candidate = getattr(
            autorun_module,
            "_review_candidate",
            None,
        )

        project_root_fn = getattr(
            autorun_module,
            "_a15308223_project_root",
            None,
        )

        if not all(
            (
                callable(
                    issue_authority
                ),
                callable(
                    revoke_authority
                ),
                callable(
                    recover_issuer_state
                ),
                callable(
                    review_candidate
                ),
            )
        ):

            return {
                "status":
                    "AUTONOMOUS_PROMOTION_BLOCKED",

                "committed":
                    False,

                "reason":
                    "promotion_authority_api_missing",

                "production_mutation":
                    False,
            }

        if root is None:

            if not callable(
                project_root_fn
            ):

                return {
                    "status":
                        "AUTONOMOUS_PROMOTION_BLOCKED",

                    "committed":
                        False,

                    "reason":
                        "project_root_authority_missing",

                    "production_mutation":
                        False,
                }

            root = (
                project_root_fn()
                .resolve()
            )

        else:

            root = Path(
                root
            ).resolve()

        recovery = recover_issuer_state(
            root
        )

        issue = issue_authority(
            root,
            prepared[
                "authority_request"
            ],
        )

        if issue.get(
            "issued"
        ) is not True:

            return {
                "status":
                    "AUTONOMOUS_PROMOTION_BLOCKED",

                "committed":
                    False,

                "reason":
                    "authority_not_issued",

                "issuer":
                    issue,

                "recovery":
                    recovery,

                "production_mutation":
                    False,
            }

        review = {}

        revoke = {}

        try:

            review = review_candidate(
                prepared[
                    "review_payload"
                ]
            )

        finally:

            revoke = revoke_authority(
                root,
                work_id=(
                    prepared[
                        "authority_request"
                    ][
                        "work_id"
                    ]
                ),
            )

        transaction = (
            review.get(
                "transactional_apply"
            )
            or {}
        )

        committed = (
            review.get(
                "status"
            )
            ==
            "CANDIDATE_REVIEW_VALIDATED"

            and

            transaction.get(
                "status"
            )
            ==
            "TRANSACTIONAL_APPLY_COMMITTED"
        )

        return {
            "status":
                (
                    "AUTONOMOUS_PROMOTION_COMMITTED"
                    if committed
                    else
                    "AUTONOMOUS_PROMOTION_NOT_COMMITTED"
                ),

            "committed":
                committed,

            "work_id":
                prepared[
                    "authority_request"
                ][
                    "work_id"
                ],

            "issuer":
                issue,

            "review":
                review,

            "revoke":
                revoke,

            "recovery":
                recovery,

            "generator_direct_apply":
                False,

            "automatic_paid":
                False,

            "production_mutation":
                committed,
        }


    _a15308231_cycle_before_promotion_bridge = (
        _a15162_cycle_original
    )


    def _a15162_cycle_original(self, *args, **kwargs):
        # Preparation already enqueues the candidate. Only the queue consumer
        # may issue/consume single-use authority and apply it before ACK.
        # Promoting here used the same authority a second time in _consume_one.
        return self._a15308231_cycle_before_promotion_bridge(*args, **kwargs)


    # A11313A10915162_QUEUE_STARVATION_BREAKER
    def _a15162_value(self, item, key, default=None):
        if isinstance(item, dict):
            return item.get(key, default)
        return getattr(item, key, default)

    def _a15162_cooldown_path(self):
        return derive_project_root() / "data" / "work_control" / "a11313a_codex_solo" / "starvation_cooldown_a15162.json"

    def _a15162_load_cooldown(self):
        path = self._a15162_cooldown_path()
        try:
            if not path.is_file():
                return {}
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _a15162_save_cooldown(self, data):
        path = self._a15162_cooldown_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + f".{os.getpid()}.{time.time_ns()}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            pass

    def _a15162_defer(self, work_id, seconds=180):
        if not work_id:
            return
        now = time.time()
        data = self._a15162_load_cooldown()
        data[str(work_id)] = {
            "until_epoch": now + float(seconds),
            "reason": "SOLO_CODE_PLAN_INSUFFICIENT",
            "created_epoch": now,
        }
        keep = {}
        for key, value in data.items():
            try:
                until = float((value or {}).get("until_epoch") or 0)
            except Exception:
                until = 0
            if until > now - 3600:
                keep[str(key)] = value
        self._a15162_save_cooldown(keep)

    def _a15162_result_status(self, result):
        if not isinstance(result, dict):
            return ""

        candidates = [
            result.get("result_status"),
            result.get("status"),
        ]

        nested_result = result.get("result")
        if isinstance(nested_result, dict):
            candidates.extend([
                nested_result.get("result_status"),
                nested_result.get("status"),
            ])

        engine_result = result.get("engine_result")
        if isinstance(engine_result, dict):
            candidates.extend([
                engine_result.get("result_status"),
                engine_result.get("status"),
            ])

        texts = [
            str(value or "").strip()
            for value in candidates
            if value
        ]

        if "SOLO_CODE_PLAN_INSUFFICIENT" in texts:
            return "SOLO_CODE_PLAN_INSUFFICIENT"

        return texts[0] if texts else ""

    def _a15162_selected_work_id(self, result):
        if not isinstance(result, dict):
            return ""

        nested_result = result.get("result")
        if isinstance(nested_result, dict):
            value = nested_result.get("work_id") or nested_result.get("selected")
            if value:
                return str(value)

        engine_result = result.get("engine_result")
        if isinstance(engine_result, dict):
            value = engine_result.get("work_id") or engine_result.get("selected")
            if value:
                return str(value)

        decision = result.get("decision")
        if isinstance(decision, dict):
            value = decision.get("work_id") or decision.get("selected")
            if value:
                return str(value)

        value = result.get("work_id") or result.get("selected")
        return str(value or "")

    def _eligible_items(self, *args, **kwargs):
        # A1.13.13A.10.9.15.18: preserve the original (eligible, hygiene) contract.
        original = self._a15162_eligible_items_original(*args, **kwargs)
        if not (isinstance(original, tuple) and len(original) == 2):
            return original

        base_items, hygiene = original
        try:
            seq = list(base_items)
        except TypeError:
            return original

        hygiene_out = dict(hygiene) if isinstance(hygiene, dict) else {}
        now = time.time()
        cooldown = self._a15162_load_cooldown()
        seen = set()
        filtered = []
        local_cooldown_filtered = 0
        dedupe_filtered = 0

        for item in seq:
            work_id = str(self._a15162_value(item, "work_id", "") or "")
            summary = str(self._a15162_value(item, "summary", "") or "")
            lane = str(self._a15162_value(item, "lane", "") or "")
            next_rule = str(self._a15162_value(item, "next_rule", "") or "")

            entry = cooldown.get(work_id) or {}
            try:
                until = float(entry.get("until_epoch") or 0)
            except Exception:
                until = 0

            if work_id and until > now:
                local_cooldown_filtered += 1
                continue

            dedupe_key = (summary.strip().lower(), lane, next_rule)
            if summary and dedupe_key in seen:
                dedupe_filtered += 1
                continue
            if summary:
                seen.add(dedupe_key)

            filtered.append(item)

        hygiene_out["cooldown_filtered"] = int(hygiene_out.get("cooldown_filtered") or 0) + local_cooldown_filtered
        hygiene_out["dedupe_filtered"] = int(hygiene_out.get("dedupe_filtered") or 0) + dedupe_filtered
        return filtered, hygiene_out

    def _a1517_cycle_original(self, *args, **kwargs):
        attempted = []
        last_result = None

        for _attempt in range(4):
            result = self._a15162_cycle_original(*args, **kwargs)
            last_result = result

            status = self._a15162_result_status(result)
            selected = self._a15162_selected_work_id(result)

            if status != "SOLO_CODE_PLAN_INSUFFICIENT":
                if attempted and isinstance(result, dict):
                    enriched = dict(result)
                    enriched["starvation_breaker"] = {
                        "version": "A1.13.13A.10.9.15.16.2",
                        "status": "ADVANCED",
                        "deferred_work_ids": attempted,
                        "attempt_limit": 4,
                    }
                    return enriched
                return result

            attempted.append(selected)
            self._a15162_defer(selected, seconds=180)

        if isinstance(last_result, dict):
            enriched = dict(last_result)
            enriched["starvation_breaker"] = {
                "version": "A1.13.13A.10.9.15.16.2",
                "status": "ATTEMPT_LIMIT_REACHED",
                "deferred_work_ids": attempted,
                "attempt_limit": 4,
            }
            return enriched

        return last_result

    # A11313A1091517_QUEUE_MATERIALIZATION_BRIDGE
    def _a1517_value(self, item, key, default=None):
        if isinstance(item, dict):
            return item.get(key, default)
        return getattr(item, key, default)

    def _a1517_atomic_state(self, payload):
        path = derive_project_root() / "data" / "work_control" / "a11313a_codex_solo" / "queue_materialization_a1517.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = json.dumps(payload, ensure_ascii=False, indent=2)
            for attempt in range(6):
                tmp = path.with_name(
                    path.name + f".{os.getpid()}.{time.time_ns()}.tmp"
                )
                try:
                    tmp.write_text(raw, encoding="utf-8")
                    os.replace(tmp, path)
                    return True
                except (PermissionError, OSError):
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    if attempt < 5:
                        time.sleep(0.03 * (2 ** attempt))
        except Exception:
            pass
        return False

    def _a1517_queue_object(self):
        # Do not assume the attribute name. Reuse the live queue authority object
        # already constructed by CodexSoloRuntime.
        for name, value in vars(self).items():
            if value is None:
                continue
            if (
                callable(getattr(value, "enqueue", None))
                and callable(getattr(value, "counts", None))
            ):
                return name, value
        return "", None

    def _a1517_queue_counts(self, queue_obj):
        try:
            value = queue_obj.counts()
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def _a1517_extract_work_id(self, result):
        if not isinstance(result, dict):
            return ""

        nested = result.get("result")
        if isinstance(nested, dict):
            value = nested.get("work_id") or nested.get("selected")
            if value:
                return str(value)

        engine = result.get("engine_result")
        if isinstance(engine, dict):
            value = engine.get("work_id") or engine.get("selected")
            if value:
                return str(value)

        decision = result.get("decision")
        if isinstance(decision, dict):
            value = decision.get("work_id") or decision.get("selected")
            if value:
                return str(value)

        return str(result.get("work_id") or result.get("selected") or "")

    def _a1517_find_item(self, work_id):
        if not work_id:
            return None

        # open_items is the non-cooldown source of truth. Avoid _eligible_items here
        # because the starvation breaker may intentionally hide the just-deferred id.
        try:
            items = self.open_items()
        except Exception:
            return None

        try:
            seq = list(items)
        except TypeError:
            return None

        for item in seq:
            if str(self._a1517_value(item, "work_id", "") or "") == str(work_id):
                return item
        return None

    def _a1517_item_payload(self, item):
        if isinstance(item, dict):
            payload = dict(item)
        else:
            payload = {}
            for key in (
                "work_id", "summary", "lane", "next_rule", "reasons",
                "score", "version", "source", "path", "target_files",
            ):
                value = getattr(item, key, None)
                if value is not None:
                    payload[key] = value

        payload.setdefault("materialized_by", "A1.13.13A.10.9.15.17")
        payload.setdefault("materialized_at_epoch", time.time())
        return payload

    def _a1517_enqueue_adaptive(self, queue_obj, item):
        import inspect

        payload = self._a1517_item_payload(item)
        work_id = str(payload.get("work_id") or "")
        if not work_id:
            return {
                "ok": False,
                "status": "MISSING_WORK_ID",
                "signature": "",
            }

        enqueue = getattr(queue_obj, "enqueue")
        try:
            signature = inspect.signature(enqueue)
            parameters = [
                p for p in signature.parameters.values()
                if p.name != "self"
            ]
        except Exception as exc:
            return {
                "ok": False,
                "status": "SIGNATURE_INSPECTION_FAILED",
                "error": f"{type(exc).__name__}:{exc}",
                "signature": "",
            }

        signature_text = str(signature)
        names = [p.name for p in parameters]
        required = [
            p for p in parameters
            if p.default is inspect._empty
            and p.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
        ]

        try:
            # Most conservative supported forms first.
            if len(required) == 1:
                name = required[0].name.lower()
                if name in ("item", "payload", "work", "record", "task", "handoff", "data"):
                    result = enqueue(payload)
                    return {
                        "ok": True,
                        "status": "ENQUEUED_ONE_PAYLOAD",
                        "signature": signature_text,
                        "result": result,
                    }

            if "payload" in names and "work_id" in names:
                result = enqueue(work_id=work_id, payload=payload)
                return {
                    "ok": True,
                    "status": "ENQUEUED_WORK_ID_PAYLOAD",
                    "signature": signature_text,
                    "result": result,
                }

            if "item" in names and "work_id" in names:
                result = enqueue(work_id=work_id, item=payload)
                return {
                    "ok": True,
                    "status": "ENQUEUED_WORK_ID_ITEM",
                    "signature": signature_text,
                    "result": result,
                }

            if len(required) == 2:
                first = required[0].name.lower()
                second = required[1].name.lower()
                if first in ("work_id", "id") and second in (
                    "payload", "item", "work", "record", "task", "data"
                ):
                    result = enqueue(work_id, payload)
                    return {
                        "ok": True,
                        "status": "ENQUEUED_POSITIONAL_ID_PAYLOAD",
                        "signature": signature_text,
                        "result": result,
                    }

            return {
                "ok": False,
                "status": "UNSUPPORTED_ENQUEUE_SIGNATURE",
                "signature": signature_text,
                "parameter_names": names,
            }

        except Exception as exc:
            return {
                "ok": False,
                "status": "ENQUEUE_EXCEPTION",
                "signature": signature_text,
                "error": f"{type(exc).__name__}:{exc}",
            }

    def _a1517_should_materialize(self, result, counts, item):
        if item is None:
            return False, "ITEM_NOT_FOUND"

        # A1.13.13A.10.9.15.18: authority belongs to the decision produced by
        # this cycle. Raw discovery rows do not reliably persist lane/next_rule.
        decision = result.get("decision") if isinstance(result, dict) else None
        if not isinstance(decision, dict):
            decision = {}
        lane = str(decision.get("lane") or self._a1517_value(item, "lane", "") or "")
        next_rule = str(decision.get("next_rule") or self._a1517_value(item, "next_rule", "") or "")

        if lane != "solo_execute":
            return False, "LANE_NOT_SOLO_EXECUTE"

        if "pause_and_request_explicit_authority" in next_rule:
            return False, "HUMAN_GATE_RULE"

        queued = int(counts.get("queued") or 0)
        claimed = int(counts.get("claimed") or 0)

        if queued > 0 or claimed > 0:
            return False, "QUEUE_ALREADY_ACTIVE"

        return True, "SAFE_EMPTY_QUEUE"


    def cycle(self, *args, **kwargs):
        # A1.13.13A.10.9.15.19
        #
        # The original runtime is the queue producer authority.
        # The old .15.17 generic bridge incorrectly converted successful
        # read-only verification into handoff work. Reconcile only those
        # legacy artifacts, then execute the normal cycle.
        try:
            reconciliation = self.queue.reconcile_invalid_legacy_materializations()
        except Exception as exc:
            reconciliation = {
                "status": "RECONCILIATION_ERROR",
                "error": f"{type(exc).__name__}:{exc}",
            }

        result = self._a1517_cycle_original(*args, **kwargs)

        try:
            self._a1517_atomic_state({
                "version": "A1.13.13A.10.9.15.19",
                "status": "GENERIC_MATERIALIZATION_DISABLED",
                "reason": "ORIGINAL_RUNTIME_IS_QUEUE_PRODUCER_AUTHORITY",
                "at_epoch": time.time(),
                "queue_reconciliation": reconciliation,
                "queue_counts": self.queue.counts(),
            })
        except Exception:
            pass

        if isinstance(result, dict):
            enriched = dict(result)
            enriched["queue_reconciliation"] = reconciliation
            enriched["queue_materialization"] = {
                "version": "A1.13.13A.10.9.15.19",
                "status": "DISABLED",
                "reason": "ORIGINAL_RUNTIME_IS_QUEUE_PRODUCER_AUTHORITY",
            }
            enriched["queue"] = self.queue.counts()
            return enriched

        return result
