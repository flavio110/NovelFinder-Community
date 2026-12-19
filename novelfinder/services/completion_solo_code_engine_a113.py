from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

"""Policy-authorized candidate builder for the Codex Solo programming lane.

The engine uses the adaptive broker, including an already-authorized RunPod
capacity, and keeps the existing transactional backup/validation/rollback path.
"""

import ast
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path
import py_compile
import subprocess
import sys
from typing import Any

from .adaptive_resource_broker_a113 import AdaptiveResourceBroker
from .completion_code_worker_a113 import CODE_SYSTEM, FocusedCodeWorker, _clip_source, _safe_rel, _write_json
from .completion_priority_rack_a113 import infer_action_kind, runtime_codex_allowed_prefixes
from .completion_solo_contract_a113 import safe_resource_policy


VERSION = "A1.13.13A.11.3.1-codex-solo-authorized-resource-execution"

PLAN_SYSTEM = """You are the local NovelFinder Codex Solo planner.
Return JSON only, without chain-of-thought or secrets. Work only on code.
Choose a small repair that can be backed up, rolled back and tested.
Do not request network, paid APIs, credentials, media execution, publication,
deletion, Stable promotion or changes to release/stable manifests.
Schema:
{"action_kind":"code_fix|inspect","summary":"short","target_files":["relative/path.py"],"validation":["check"],"confidence":0.0}
"""


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def _local_broker(root: Path, store: Any, max_output_tokens: int) -> AdaptiveResourceBroker:
    resource_policy = safe_resource_policy(root)

    paid_enabled = bool(
        resource_policy.get(
            "allow_paid_external",
            False,
        )
        and resource_policy.get(
            "automatic_paid",
            False,
        )
    )

    return AdaptiveResourceBroker(
        root,
        store,
        {
            "allow_local": bool(
                resource_policy.get(
                    "allow_local",
                    True,
                )
            ),
            "allow_free_external": bool(
                resource_policy.get(
                    "allow_free_external",
                    True,
                )
            ),
            "allow_paid_external": paid_enabled,
            "automatic_paid": paid_enabled,
            "allow_unknown_pricing": False,
            "unknown_price_reservation_usd": 0.0,
            "max_cost_per_task_usd": (
                float(
                    resource_policy.get(
                        "max_cost_per_task_usd",
                        0.0,
                    )
                    or 0.0
                )
                if paid_enabled
                else 0.0
            ),
            "max_cost_per_hour_usd": (
                float(
                    resource_policy.get(
                        "max_cost_per_hour_usd",
                        0.0,
                    )
                    or 0.0
                )
                if paid_enabled
                else 0.0
            ),
            "max_cost_per_day_usd": (
                float(
                    resource_policy.get(
                        "max_cost_per_day_usd",
                        0.0,
                    )
                    or 0.0
                )
                if paid_enabled
                else 0.0
            ),
            "existing_paid_capacity_first": paid_enabled,
            "local_first_when_efficient": not paid_enabled,
            "request_timeout_seconds": 60.0,

            # Complete provider/failover transaction budget.
            # This is different from a single-provider socket timeout.
            "total_wall_clock_budget_seconds": 90.0,

            "max_output_tokens": max_output_tokens,
        },
    )


class CodexSoloCodeEngine:
    def __init__(self, root: Path | str, store: Any) -> None:
        self.root = Path(root).resolve()
        self.store = store
        self.worker = policy_dynamic_value('dyn_5d9dd0d209f72b6af3bd8f3f', FocusedCodeWorker(self.root, store))

    def _safe_targets(self, values: list[Any]) -> list[str]:
        """Return only existing authoritative Python source targets.

        Evidence, diagnostics, candidate manifests and generated state files may
        be read as context, but they can never become production code targets.
        """
        targets: list[str] = []
        allowed_prefixes = runtime_codex_allowed_prefixes('legacy.novelfinder.services.completion_solo_code_engine_a113.allowed_prefixes.L74', 'site_98c5db345a1ddb485549b375', self.root)
        blocked_prefixes = (
            "data/", "backups/", "venv/", ".venv/", ".venv_", "sidecars/",
            "tests/", "releases/", "dist/", "build/", "__pycache__/",
        )
        for raw in values[:12]:
            path = _safe_rel(self.root, str(raw or ""))
            if not path or not path.is_file() or path.suffix.casefold() != ".py":
                continue
            rel = str(path.relative_to(self.root)).replace("\\", "/")
            rel_cf = rel.casefold()
            if rel_cf.startswith(blocked_prefixes):
                continue
            if rel_cf != "app.py" and not rel_cf.startswith(allowed_prefixes):
                continue
            if rel not in targets:
                targets.append(rel)
        return targets[:3]

    def _source_context(self, item: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
        """Resolve local code targets and bounded context from the discovery source.

        Discovery rows often point at a candidate JSON while exposing only a tiny
        raw_excerpt.  This resolver reads only a local file under ROOT, never
        follows URLs, and only accepts existing .py files under ROOT as targets.
        """
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        candidates: list[str] = []
        context: dict[str, Any] = {}

        def add_text(value: Any) -> None:
            if value is None:
                return
            if isinstance(value, (dict, list, tuple)):
                try:
                    text = json.dumps(value, ensure_ascii=False, default=str)
                except Exception:
                    text = str(value)
            else:
                text = str(value)
            for match in re.findall(r"(?i)(?:[A-Za-z]:[\\/])?[^\s\"'<>|]+?\.py", text):
                candidates.append(match.rstrip(".,;:)]}"))

        for key in ("ai_target_files", "ai_next_action", "ai_diagnosis", "raw_excerpt", "validation_evidence"):
            add_text(metadata.get(key))

        # A1.13.13A.10.9.15.19:
        # real engineering work may expose its authoritative Python target
        # directly in summary/stage rather than ai_target_files.
        add_text(item.get("summary"))
        add_text(item.get("stage"))

        source_raw = str(item.get("source") or "").strip()
        if source_raw:
            try:
                source = Path(source_raw)
                if not source.is_absolute():
                    source = self.root / source
                source = source.resolve()
                source.relative_to(self.root)
                if source.is_file() and source.stat().st_size <= 2_000_000:
                    context["source_path"] = str(source.relative_to(self.root)).replace("\\", "/")
                    text = source.read_text(encoding="utf-8-sig", errors="replace")
                    if source.suffix.casefold() == ".json":
                        try:
                            parsed = json.loads(text)
                            context["source_json"] = parsed
                            add_text(parsed)
                        except Exception:
                            context["source_excerpt"] = text[:16000]
                            add_text(text[:16000])
                    else:
                        context["source_excerpt"] = text[:16000]
                        add_text(text[:16000])
            except Exception:
                pass

        targets = self._safe_targets(candidates)
        context["resolved_local_targets"] = targets
        return targets, context

    def _plan(self, item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        direct_targets = self._safe_targets(list(metadata.get("ai_target_files") or []))
        source_targets, source_context = self._source_context(item)
        existing_targets = list(dict.fromkeys([*direct_targets, *source_targets]))[:3]
        if infer_action_kind(item) == "code_fix" and existing_targets:
            confidence = float(metadata.get("ai_confidence") or (0.85 if direct_targets else 0.80))
            return {
                "action_kind": "code_fix", "summary": str(item.get("summary") or "")[:500],
                "target_files": existing_targets, "validation": list(metadata.get("ai_validation") or [])[:8],
                "confidence": max(0.0, min(1.0, confidence)),
            }, {
                "status": "DETERMINISTIC_SOURCE_RESOLUTION", "paid": False, "actual_cost_usd": 0.0,
                "resolved_from_source": bool(source_targets),
            }

        source_document = source_context.get("source_json")
        if (
            not existing_targets
            and isinstance(source_document, dict)
            and source_document.get("kind") == "configuration_shadow"
        ):
            # A configuration experiment cannot supply a Python replacement.
            # Leave its measurement/promotion decision to the existing workflow.
            return {
                "action_kind": "inspect",
                "summary": "Configuration shadow has no authoritative Python target; retain pending measurement/review.",
                "target_files": [], "validation": [], "confidence": 1.0,
            }, {
                "status": "CONFIGURATION_SHADOW_NO_CODE_TARGET",
                "paid": False, "actual_cost_usd": 0.0,
                "resolved_from_source": True,
            }

        context = {
            "work_id": item.get("work_id"), "summary": item.get("summary"), "domain": item.get("domain"),
            "stage": item.get("stage"), "state": item.get("state"), "error": str(item.get("error_text") or "")[:1800],
            "source": item.get("source"), "raw_excerpt": metadata.get("raw_excerpt"),
            "ai_next_action": metadata.get("ai_next_action"), "ai_diagnosis": metadata.get("ai_diagnosis"),
            "existing_target_files": existing_targets, "source_context": source_context,
            "requested_mode": "programming_only_local",
        }
        answer, provider = _local_broker(self.root, self.store, 768).ask_json(
            str(item.get("work_id") or ""), system=PLAN_SYSTEM,
            user=json.dumps(context, ensure_ascii=False, indent=2, default=str), role="code",
            task_priority=max(90.0, float(item.get("priority") or 0.0)), temperature=0.05,
        )
        action = str(answer.get("action_kind") or "inspect").casefold()
        confidence = max(0.0, min(1.0, float(answer.get("confidence") or 0.0)))
        return {
            "action_kind": "code_fix" if action == "code_fix" else "inspect",
            "summary": str(answer.get("summary") or item.get("summary") or "")[:500],
            "target_files": self._safe_targets(list(answer.get("target_files") or existing_targets)),
            "validation": [str(value)[:500] for value in list(answer.get("validation") or [])[:8]],
            "confidence": confidence,
        }, provider

    def _a1529_single_causal_targets(
        self,
        targets: list[str],
        item: dict[str, Any],
    ) -> tuple[list[str], dict[str, Any]]:
        """Bound structural work to one authoritative code target."""

        targets = list(
            dict.fromkeys(
                str(value)
                for value in targets
                if str(value or "").strip()
            )
        )

        summary = str(
            item.get(
                "summary"
            )
            or ""
        )

        summary_cf = (
            summary.casefold()
        )

        structural_tokens = (
            "simplify",
            "refactor",
            "micro refactor",
            "micro-refactor",
            "large_module",
            "branch_complexity",
            "many_functions",
            "large_source_bytes",
        )

        structural = any(
            token in summary_cf
            for token in structural_tokens
        )

        telemetry: dict[str, Any] = {
            "version": (
                "A1.13.13A.10.9.15.29"
            ),
            "structural": structural,
            "input_target_count": len(
                targets
            ),
            "input_targets": list(
                targets
            ),
            "single_causal_region": (
                structural
            ),
            "selection_reason": "",
        }

        if (
            not structural
            or len(targets) <= 1
        ):
            telemetry[
                "output_targets"
            ] = list(
                targets
            )

            telemetry[
                "output_target_count"
            ] = len(
                targets
            )

            telemetry[
                "selection_reason"
            ] = (
                "non_structural_or_single_target"
            )

            return (
                targets,
                telemetry,
            )

        summary_paths = re.findall(
            r"(?i)(?:[A-Za-z]:[\\/])?"
            r"[^\s\"'<>|]+?\.py",
            summary,
        )

        normalized_summary_paths = []

        for raw in summary_paths:
            value = raw.rstrip(
                ".,;:)]}"
            )

            value = value.replace(
                "\\",
                "/",
            )

            if (
                len(value) >= 3
                and value[1:3] == ":/"
            ):
                try:
                    candidate = Path(
                        value
                    ).resolve()

                    value = str(
                        candidate.relative_to(
                            self.root
                        )
                    ).replace(
                        "\\",
                        "/",
                    )

                except Exception:
                    pass

            normalized_summary_paths.append(
                value.casefold()
            )

        chosen = None

        for target in targets:
            target_cf = (
                target.casefold()
                .replace(
                    "\\",
                    "/",
                )
            )

            if target_cf in (
                normalized_summary_paths
            ):
                chosen = target
                telemetry[
                    "selection_reason"
                ] = (
                    "explicit_summary_python_target"
                )
                break

        if chosen is None:
            chosen = targets[0]

            telemetry[
                "selection_reason"
            ] = (
                "first_resolved_structural_target"
            )

        output = [
            chosen
        ]

        telemetry[
            "output_targets"
        ] = list(
            output
        )

        telemetry[
            "output_target_count"
        ] = 1

        telemetry[
            "discarded_targets"
        ] = [
            target
            for target in targets
            if target != chosen
        ]

        return (
            output,
            telemetry,
        )

    def _a1535_structural_capacity(
        self,
    ) -> dict[str, Any]:
        """Convert learned temporal pressure into bounded AST capacity.

        This controller does not truncate source text and does not alter
        validator authority. It only changes the target sizes used while
        constructing exact contiguous AST statement windows.
        """

        defaults = {
            "version": "A15.35",
            "adaptive": False,
            "reason": "no_saturation_evidence",
            "segment_min_chars": 3200,
            "segment_target_chars": 4200,
            "segment_max_chars": 6500,
            "scale": 1.0,
            "success_samples": 0,
            "timeout_samples": 0,
            "censored_lower_bound_seconds": 0.0,
            "next_learned_floor_seconds": 0.0,
            "timeout_ceiling_seconds": 75.0,
        }

        recovery_path = (
            Path(self.root)
            / "data"
            / "work_control"
            / "provider_recovery_a113.json"
        )

        try:
            state = json.loads(
                recovery_path.read_text(
                    encoding="utf-8"
                )
            )
        except Exception:
            return dict(defaults)

        learning = (
            state.get("runtime_learning")
            if isinstance(
                state,
                dict,
            )
            and isinstance(
                state.get("runtime_learning"),
                dict,
            )
            else {}
        )

        # Do not bind structural control to one particular model name.
        # Select the freshest learned medium-code row.
        code_rows = []

        for key, row in learning.items():

            if not isinstance(
                row,
                dict,
            ):
                continue

            if str(
                row.get("provider_id")
                or ""
            ) != "ollama_code":
                continue

            if str(
                row.get("workload_bucket")
                or ""
            ).casefold() != "medium":
                continue

            code_rows.append(
                (
                    str(
                        row.get("updated_at")
                        or ""
                    ),
                    str(key),
                    row,
                )
            )

        if not code_rows:
            return dict(defaults)

        code_rows.sort(
            key=lambda value: (
                value[0],
                value[1],
            ),
            reverse=True,
        )

        _updated_at, learning_key, row = (
            code_rows[0]
        )

        success_samples = max(
            0,
            int(
                row.get("success_samples")
                or 0
            ),
        )

        timeout_samples = max(
            0,
            int(
                row.get("timeout_samples")
                or 0
            ),
        )

        censored_floor = max(
            0.0,
            float(
                row.get(
                    "censored_lower_bound_seconds"
                )
                or 0.0
            ),
        )

        timeout_margin = max(
            3.0,
            censored_floor
            * 0.10,
        )

        next_learned_floor = (
            censored_floor
            + timeout_margin
            if censored_floor > 0.0
            else 0.0
        )

        timeout_ceiling = 75.0

        saturated = (
            success_samples == 0
            and timeout_samples >= 2
            and next_learned_floor
            > timeout_ceiling
        )

        if not saturated:

            result = dict(defaults)

            result.update({
                "reason":
                    "learning_present_not_saturated",
                "learning_key":
                    learning_key,
                "success_samples":
                    success_samples,
                "timeout_samples":
                    timeout_samples,
                "censored_lower_bound_seconds":
                    round(
                        censored_floor,
                        6,
                    ),
                "next_learned_floor_seconds":
                    round(
                        next_learned_floor,
                        6,
                    ),
            })

            return result

        # Physical pressure:
        #
        # If learned runtime requires 82.5 s but the bounded provider
        # can receive only 75 s, the source workload must contract.
        temporal_ratio = max(
            0.50,
            min(
                1.0,
                timeout_ceiling
                / max(
                    timeout_ceiling,
                    next_learned_floor,
                ),
            ),
        )

        # Repeated censored timeouts with zero successes add evidence
        # that merely shaving a few percent is unlikely to cross the
        # completion boundary.
        failure_factor = max(
            0.65,
            1.0
            - min(
                0.35,
                timeout_samples
                * 0.05,
            ),
        )

        scale = max(
            0.60,
            min(
                1.0,
                temporal_ratio
                * failure_factor,
            ),
        )

        segment_min_chars = max(
            1600,
            int(
                round(
                    3200
                    * scale
                )
            ),
        )

        segment_target_chars = max(
            2400,
            segment_min_chars + 400,
            int(
                round(
                    4200
                    * scale
                )
            ),
        )

        segment_max_chars = max(
            3600,
            segment_target_chars + 800,
            int(
                round(
                    6500
                    * scale
                )
            ),
        )

        segment_max_chars = min(
            6500,
            segment_max_chars,
        )

        return {
            "version": "A15.35",
            "adaptive": True,
            "reason":
                "temporal_ceiling_saturated_without_success",
            "learning_key":
                learning_key,
            "success_samples":
                success_samples,
            "timeout_samples":
                timeout_samples,
            "censored_lower_bound_seconds":
                round(
                    censored_floor,
                    6,
                ),
            "next_learned_floor_seconds":
                round(
                    next_learned_floor,
                    6,
                ),
            "timeout_ceiling_seconds":
                timeout_ceiling,
            "temporal_ratio":
                round(
                    temporal_ratio,
                    6,
                ),
            "failure_factor":
                round(
                    failure_factor,
                    6,
                ),
            "scale":
                round(
                    scale,
                    6,
                ),
            "segment_min_chars":
                segment_min_chars,
            "segment_target_chars":
                segment_target_chars,
            "segment_max_chars":
                segment_max_chars,
            "source_boundary":
                "ast_statement_only",
            "validator_changed":
                False,
            "raw_response_persisted":
                False,
        }

    def _micro_refactor_context(
        self,
        rel: str,
        text: str,
        item: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        """Select one complete bounded AST unit for structural refactoring.

        Large-module SIMPLIFY/REFACTOR work must operate on one exact source
        region at a time.  The validator remains authoritative and still
        requires OLD text to occur exactly once in the live file.
        """

        summary = str(
            item.get("summary") or ""
        ).casefold()

        structural_tokens = (
            "simplify",
            "refactor",
            "micro refactor",
            "micro-refactor",
            "large_module",
            "branch_complexity",
            "many_functions",
            "large_source_bytes",
        )

        structural = any(
            token in summary
            for token in structural_tokens
        )

        # A15.31:
        #
        # Structural work frequently carries an already resolved causal
        # identity in its summary, for example:
        #
        #   symbol create_dubbed_video lines 2773-3120
        #
        # Preserve that evidence as ranking authority. Previously the AST
        # selector ignored it and could choose an unrelated high-complexity
        # function elsewhere in the same module.
        summary_symbol = ""

        symbol_match = re.search(
            r"\bsymbol\s+([A-Za-z_][A-Za-z0-9_]*)",
            summary,
            flags=re.IGNORECASE,
        )

        if symbol_match:
            summary_symbol = str(
                symbol_match.group(1)
                or ""
            ).casefold()

        summary_line_start = 0
        summary_line_end = 0

        line_match = re.search(
            r"\blines?\s+(\d+)\s*[-:]\s*(\d+)",
            summary,
            flags=re.IGNORECASE,
        )

        if line_match:
            try:
                summary_line_start = int(
                    line_match.group(1)
                )
                summary_line_end = int(
                    line_match.group(2)
                )
            except Exception:
                summary_line_start = 0
                summary_line_end = 0

        # A15.29:
        #
        # Structural work always enters AST micro-refactor selection,
        # regardless of total file size.  Previously a Python file at
        # or below 60k characters bypassed AST selection and could send
        # a 36k source clip, violating the micro-refactor workload model.
        if (
            not structural
            or not rel.casefold().endswith(".py")
        ):
            return (
                _clip_source(
                    text,
                    str(item.get("error_text") or ""),
                    limit=36000,
                ),
                {
                    "mode": "bounded_clip",
                    "target": rel,
                },
            )

        try:
            tree = ast.parse(
                text,
                filename=rel,
            )
        except Exception:
            return (
                _clip_source(
                    text,
                    str(item.get("error_text") or ""),
                    limit=12000,
                ),
                {
                    "mode": "bounded_clip_ast_failed",
                    "target": rel,
                },
            )

        lines = text.splitlines(
            keepends=True
        )

        branch_types = (
            ast.If,
            ast.For,
            ast.AsyncFor,
            ast.While,
            ast.Try,
            ast.With,
            ast.AsyncWith,
            ast.BoolOp,
            ast.IfExp,
        )

        match_type = getattr(
            ast,
            "Match",
            None,
        )

        structural_capacity = (
            self._a1535_structural_capacity()
        )

        candidates = []

        for node in ast.walk(tree):

            if not isinstance(
                node,
                (
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                ),
            ):
                continue

            start = int(
                getattr(node, "lineno", 0)
                or 0
            )

            end = int(
                getattr(node, "end_lineno", start)
                or start
            )

            decorators = list(
                getattr(node, "decorator_list", [])
                or []
            )

            if decorators:
                decorator_lines = [
                    int(
                        getattr(d, "lineno", start)
                        or start
                    )
                    for d in decorators
                ]

                if decorator_lines:
                    start = min(
                        [start]
                        + decorator_lines
                    )

            if start < 1 or end < start:
                continue

            span = end - start + 1

            # Tiny helpers offer little structural gain.
            if span < 12:
                continue

            region = "".join(
                lines[start - 1:end]
            )

            # Keep enough output budget for a precise replacement.
            # A15.26 workload physics:
            #
            # A local code model must solve one small causal region,
            # not a large fraction of the module.  Twelve thousand
            # source characters is deliberately below the previous
            # 30k ceiling and leaves enough generation budget for an
            # exact OLD/NEW replacement.
            if len(region) > 12000:

                # A15.31 - Oversized Function Structural Segmentation
                #
                # Do not discard a causal function merely because the whole
                # function is too large for a local model. Construct exact,
                # contiguous AST statement windows from the live source.
                #
                # Every candidate remains a verbatim substring of the live
                # file, therefore the existing exact OLD / unique OLD
                # validator retains full authority.

                statement_units = []

                for statement_index, statement in enumerate(
                    list(
                        getattr(
                            node,
                            "body",
                            [],
                        )
                        or []
                    )
                ):

                    statement_start = int(
                        getattr(
                            statement,
                            "lineno",
                            0,
                        )
                        or 0
                    )

                    statement_end = int(
                        getattr(
                            statement,
                            "end_lineno",
                            statement_start,
                        )
                        or statement_start
                    )

                    if (
                        statement_start < start
                        or statement_end > end
                        or statement_end < statement_start
                    ):
                        continue

                    statement_text = "".join(
                        lines[
                            statement_start - 1:
                            statement_end
                        ]
                    )

                    statement_branches = 0

                    for child in ast.walk(
                        statement
                    ):

                        if isinstance(
                            child,
                            branch_types,
                        ):
                            statement_branches += 1
                            continue

                        if (
                            match_type is not None
                            and isinstance(
                                child,
                                match_type,
                            )
                        ):
                            statement_branches += 1

                    statement_calls = sum(
                        1
                        for child in ast.walk(
                            statement
                        )
                        if isinstance(
                            child,
                            ast.Call,
                        )
                    )

                    statement_returns = sum(
                        1
                        for child in ast.walk(
                            statement
                        )
                        if isinstance(
                            child,
                            ast.Return,
                        )
                    )

                    nested_defs = sum(
                        1
                        for child in ast.walk(
                            statement
                        )
                        if isinstance(
                            child,
                            (
                                ast.FunctionDef,
                                ast.AsyncFunctionDef,
                            ),
                        )
                    )

                    statement_units.append({
                        "statement_index":
                            statement_index,

                        "start_line":
                            statement_start,

                        "end_line":
                            statement_end,

                        "chars":
                            len(
                                statement_text
                            ),

                        "branches":
                            statement_branches,

                        "calls":
                            statement_calls,

                        "returns":
                            statement_returns,

                        "nested_defs":
                            nested_defs,
                    })

                # Physical target:
                #
                # Prefer about 3.5k characters of source. Allow growth to
                # 6.5k only when a natural AST boundary requires it.
                #
                # Sliding starts preserve causal alternatives while avoiding
                # arbitrary character chopping through Python statements.

                segment_min_chars = int(
                    structural_capacity.get(
                        "segment_min_chars"
                    )
                    or 3200
                )

                segment_target_chars = int(
                    structural_capacity.get(
                        "segment_target_chars"
                    )
                    or 4200
                )

                segment_max_chars = int(
                    structural_capacity.get(
                        "segment_max_chars"
                    )
                    or 6500
                )

                segment_count = 0

                for unit_start_index in range(
                    len(
                        statement_units
                    )
                ):

                    window_end_index = None
                    window_chars = 0

                    for unit_end_index in range(
                        unit_start_index,
                        len(
                            statement_units
                        ),
                    ):

                        first_unit = statement_units[
                            unit_start_index
                        ]

                        last_unit = statement_units[
                            unit_end_index
                        ]

                        candidate_region = "".join(
                            lines[
                                int(
                                    first_unit[
                                        "start_line"
                                    ]
                                ) - 1:
                                int(
                                    last_unit[
                                        "end_line"
                                    ]
                                )
                            ]
                        )

                        candidate_chars = len(
                            candidate_region
                        )

                        if (
                            candidate_chars
                            > segment_max_chars
                        ):
                            break

                        window_end_index = (
                            unit_end_index
                        )
                        window_chars = (
                            candidate_chars
                        )

                        if (
                            candidate_chars
                            >= segment_target_chars
                        ):
                            break

                    if window_end_index is None:
                        continue

                    first_unit = statement_units[
                        unit_start_index
                    ]

                    last_unit = statement_units[
                        window_end_index
                    ]

                    segment_start = int(
                        first_unit[
                            "start_line"
                        ]
                    )

                    segment_end = int(
                        last_unit[
                            "end_line"
                        ]
                    )

                    segment_region = "".join(
                        lines[
                            segment_start - 1:
                            segment_end
                        ]
                    )

                    segment_chars = len(
                        segment_region
                    )

                    # Permit a naturally smaller tail or one large,
                    # self-contained statement, but reject trivial windows.
                    if (
                        segment_chars
                        < 900
                    ):
                        continue

                    segment_branches = sum(
                        int(
                            row.get(
                                "branches"
                            )
                            or 0
                        )
                        for row in statement_units[
                            unit_start_index:
                            window_end_index + 1
                        ]
                    )

                    segment_calls = sum(
                        int(
                            row.get(
                                "calls"
                            )
                            or 0
                        )
                        for row in statement_units[
                            unit_start_index:
                            window_end_index + 1
                        ]
                    )

                    segment_returns = sum(
                        int(
                            row.get(
                                "returns"
                            )
                            or 0
                        )
                        for row in statement_units[
                            unit_start_index:
                            window_end_index + 1
                        ]
                    )

                    segment_nested_defs = sum(
                        int(
                            row.get(
                                "nested_defs"
                            )
                            or 0
                        )
                        for row in statement_units[
                            unit_start_index:
                            window_end_index + 1
                        ]
                    )

                    segment_span = (
                        segment_end
                        - segment_start
                        + 1
                    )

                    summary_affinity = 0

                    if (
                        summary_symbol
                        and str(
                            getattr(
                                node,
                                "name",
                                "",
                            )
                        ).casefold()
                        == summary_symbol
                    ):
                        summary_affinity += 1000

                    if (
                        summary_line_start > 0
                        and summary_line_end > 0
                        and segment_end
                        >= summary_line_start
                        and segment_start
                        <= summary_line_end
                    ):
                        summary_affinity += 500

                    segment_score = (
                        summary_affinity
                        + min(
                            segment_span,
                            180,
                        )
                        + segment_branches * 15
                        + min(
                            segment_calls,
                            30,
                        ) * 2
                        + min(
                            segment_returns,
                            12,
                        )
                        + segment_nested_defs * 20
                        + min(
                            segment_chars / 200.0,
                            30.0,
                        )
                    )

                    candidates.append({
                        "score":
                            segment_score,

                        "summary_affinity":
                            summary_affinity,

                        "name":
                            str(
                                getattr(
                                    node,
                                    "name",
                                    "",
                                )
                            ),

                        "parent_name":
                            str(
                                getattr(
                                    node,
                                    "name",
                                    "",
                                )
                            ),

                        "segment_index":
                            segment_count,

                        "segment_statement_start":
                            unit_start_index,

                        "segment_statement_end":
                            window_end_index,

                        "segment_target_chars":
                            segment_target_chars,

                        "segment_max_chars":
                            segment_max_chars,

                        "start_line":
                            segment_start,

                        "end_line":
                            segment_end,

                        "span_lines":
                            segment_span,

                        "branches":
                            segment_branches,

                        "calls":
                            segment_calls,

                        "returns":
                            segment_returns,

                        "nested_defs":
                            segment_nested_defs,

                        "oversized_parent_chars":
                            len(
                                region
                            ),

                        "selection_mode":
                            "oversized_function_ast_segment",

                        "content":
                            segment_region,
                    })

                    segment_count += 1

                # The parent function itself is intentionally not emitted.
                # Its bounded children/windows now represent it.
                continue

            branches = 0

            for child in ast.walk(node):

                if isinstance(
                    child,
                    branch_types,
                ):
                    branches += 1
                    continue

                if (
                    match_type is not None
                    and isinstance(
                        child,
                        match_type,
                    )
                ):
                    branches += 1

            call_count = sum(
                1
                for child in ast.walk(node)
                if isinstance(child, ast.Call)
            )

            return_count = sum(
                1
                for child in ast.walk(node)
                if isinstance(child, ast.Return)
            )

            summary_affinity = 0

            if (
                summary_symbol
                and str(
                    getattr(
                        node,
                        "name",
                        "",
                    )
                ).casefold()
                == summary_symbol
            ):
                summary_affinity += 1000

            if (
                summary_line_start > 0
                and summary_line_end > 0
                and end >= summary_line_start
                and start <= summary_line_end
            ):
                summary_affinity += 500

            # Structural opportunity score:
            # explicit causal identity dominates generic complexity.
            score = (
                summary_affinity
                + min(span, 300)
                + branches * 12
                + min(call_count, 30) * 2
                + min(return_count, 12)
            )

            candidates.append({
                "score": score,
                "summary_affinity": summary_affinity,
                "selection_mode": "complete_ast_function",
                "name": str(
                    getattr(node, "name", "")
                ),
                "start_line": start,
                "end_line": end,
                "span_lines": span,
                "branches": branches,
                "calls": call_count,
                "returns": return_count,
                "content": region,
            })

        if not candidates:

            return (
                _clip_source(
                    text,
                    str(item.get("error_text") or ""),
                    limit=12000,
                ),
                {
                    "mode": "bounded_clip_no_ast_unit",
                    "target": rel,
                },
            )

        candidates.sort(
            key=lambda row: (
                -int(
                    row.get(
                        "summary_affinity"
                    )
                    or 0
                ),
                -float(row["score"]),
                -int(row["branches"]),
                -int(row["span_lines"]),
                int(row["start_line"]),
                str(row["name"]),
            )
        )

        chosen = candidates[0]

        content = str(
            chosen.pop("content")
        )

        return (
            content,
            {
                "mode": "ast_micro_refactor",
                "target": rel,
                **chosen,
                "candidate_count": len(candidates),
                "live_file_chars": len(text),
                "context_chars": len(content),
                "a1535_structural_capacity": (
                    structural_capacity
                ),
                "require_exact_old": True,
                "require_unique_old": True,
            },
        )

    @staticmethod
    def _extract_balanced_json_object(
        value: Any,
        max_chars: int = 50000,
    ) -> tuple[str, dict[str, Any]]:
        """Extract the first balanced JSON object from model text.

        Braces inside JSON strings do not affect nesting depth.
        Raw model text is never persisted by this helper.
        """

        raw = str(
            value
            or ""
        )

        limit = max(
            1,
            min(
                int(max_chars),
                100000,
            ),
        )

        text = raw[:limit]

        telemetry: dict[str, Any] = {
            "found": False,
            "input_chars": len(raw),
            "scanned_chars": len(text),
            "start": None,
            "end": None,
            "object_chars": 0,
            "leading_text": False,
            "trailing_text": False,
            "unterminated_object": False,
            "raw_response_persisted": False,
        }

        start = None
        depth = 0
        in_string = False
        escaped = False

        for index, char in enumerate(
            text
        ):
            if start is None:
                if char == "{":
                    start = index
                    depth = 1

                continue

            if in_string:
                if escaped:
                    escaped = False
                    continue

                if char == "\\":
                    escaped = True
                    continue

                if char == '"':
                    in_string = False

                continue

            if char == '"':
                in_string = True
                continue

            if char == "{":
                depth += 1
                continue

            if char == "}":
                depth -= 1

                if depth == 0:
                    end = index + 1

                    candidate = text[
                        start:end
                    ]

                    telemetry.update({
                        "found": True,
                        "start": start,
                        "end": end,
                        "object_chars": len(
                            candidate
                        ),
                        "leading_text": bool(
                            text[:start].strip()
                        ),
                        "trailing_text": bool(
                            text[end:].strip()
                        ),
                    })

                    return (
                        candidate,
                        telemetry,
                    )

        if start is not None:
            telemetry[
                "unterminated_object"
            ] = True

        return (
            "",
            telemetry,
        )

    def _normalize_code_proposal(
        self,
        value: Any,
        max_depth: int = 4,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Unwrap structured provider envelopes without weakening validation.

        Some local provider adapters return:
            {"response": "{...json...}"}

        or:
            {"response": {...}}

        The code proposal contract expects the inner object.  This method only
        performs bounded structural normalization.  The existing exact/unique
        source validator remains authoritative for every replacement.
        """

        telemetry: dict[str, Any] = {
            "normalized": False,
            "unwrap_depth": 0,
            "source_types": [],
            "envelope_keys": [],
            "json_string_decodes": 0,
            "parse_mode": None,
            "strict_json_failed": False,
            "strict_json_error_type": None,
            "balanced_json_found": False,
            "balanced_json_extracted": False,
            "balanced_json_error_type": None,
            "parse_failure": None,
            "leading_text_present": False,
            "trailing_text_present": False,
            "raw_response_persisted": False,
        }

        current: Any = value

        for depth in range(
            max(
                1,
                min(
                    int(max_depth),
                    8,
                ),
            )
        ):
            telemetry[
                "source_types"
            ].append(
                type(current).__name__
            )

            if isinstance(
                current,
                dict,
            ):
                keys = sorted(
                    str(key)
                    for key in current.keys()
                )

                telemetry[
                    "envelope_keys"
                ].append(
                    keys[:32]
                )

                replacements = current.get(
                    "replacements"
                )

                if isinstance(
                    replacements,
                    list,
                ):
                    telemetry[
                        "unwrap_depth"
                    ] = depth

                    return (
                        current,
                        telemetry,
                    )

                # Known broker/provider envelope.
                # Some providers return the single replacement itself. Only
                # accept the exact fragment contract; source grounding and
                # the existing code validator still decide whether it is safe.
                if (
                    set(current) == {"fragment_id", "new"}
                    and isinstance(current["fragment_id"], str)
                    and current["fragment_id"].strip()
                    and isinstance(current["new"], str)
                    and current["new"].strip()
                ):
                    telemetry["normalized"] = True
                    telemetry["single_fragment_wrapped"] = True
                    telemetry["unwrap_depth"] = depth
                    return {"replacements": [dict(current)]}, telemetry

                # Known broker/provider envelope.
                if (
                    len(current) == 1
                    and "response" in current
                ):
                    current = current[
                        "response"
                    ]

                    telemetry[
                        "normalized"
                    ] = True

                    telemetry[
                        "unwrap_depth"
                    ] = depth + 1

                    continue

                # A few provider adapters may attach metadata next to response.
                if (
                    "response" in current
                    and not any(
                        key in current
                        for key in (
                            "replacements",
                            "old",
                            "new",
                            "path",
                        )
                    )
                ):
                    candidate = current.get(
                        "response"
                    )

                    if isinstance(
                        candidate,
                        (
                            dict,
                            str,
                        ),
                    ):
                        current = candidate

                        telemetry[
                            "normalized"
                        ] = True

                        telemetry[
                            "unwrap_depth"
                        ] = depth + 1

                        continue

                # Already a dict, but not a recognized code proposal.
                return (
                    current,
                    telemetry,
                )

            if isinstance(
                current,
                str,
            ):
                raw = current.strip()

                if not raw:
                    return (
                        {},
                        telemetry,
                    )

                # Remove common fenced JSON wrapper only.
                if (
                    raw.startswith("```")
                    and raw.endswith("```")
                ):
                    lines = raw.splitlines()

                    if len(lines) >= 3:
                        raw = "\n".join(
                            lines[1:-1]
                        ).strip()

                        if raw.casefold().startswith(
                            "json\n"
                        ):
                            raw = raw[5:].lstrip()

                try:
                    decoded = json.loads(
                        raw
                    )

                    telemetry[
                        "json_string_decodes"
                    ] += 1

                    telemetry[
                        "parse_mode"
                    ] = "strict_json"

                except Exception as strict_exc:
                    telemetry[
                        "strict_json_failed"
                    ] = True

                    telemetry[
                        "strict_json_error_type"
                    ] = type(
                        strict_exc
                    ).__name__

                    (
                        candidate,
                        extraction,
                    ) = self._extract_balanced_json_object(
                        raw
                    )

                    telemetry[
                        "balanced_json_found"
                    ] = bool(
                        extraction.get(
                            "found"
                        )
                    )

                    telemetry[
                        "leading_text_present"
                    ] = bool(
                        extraction.get(
                            "leading_text"
                        )
                    )

                    telemetry[
                        "trailing_text_present"
                    ] = bool(
                        extraction.get(
                            "trailing_text"
                        )
                    )

                    telemetry[
                        "balanced_json"
                    ] = {
                        "found": bool(
                            extraction.get(
                                "found"
                            )
                        ),
                        "object_chars": int(
                            extraction.get(
                                "object_chars"
                            )
                            or 0
                        ),
                        "leading_text": bool(
                            extraction.get(
                                "leading_text"
                            )
                        ),
                        "trailing_text": bool(
                            extraction.get(
                                "trailing_text"
                            )
                        ),
                        "unterminated_object": bool(
                            extraction.get(
                                "unterminated_object"
                            )
                        ),
                    }

                    if not candidate:
                        telemetry[
                            "parse_failure"
                        ] = (
                            "no_balanced_json_object"
                        )

                        return (
                            {},
                            telemetry,
                        )

                    try:
                        decoded = json.loads(
                            candidate
                        )

                    except Exception as extracted_exc:
                        telemetry[
                            "parse_failure"
                        ] = (
                            "balanced_object_invalid_json"
                        )

                        telemetry[
                            "balanced_json_error_type"
                        ] = type(
                            extracted_exc
                        ).__name__

                        return (
                            {},
                            telemetry,
                        )

                    telemetry[
                        "json_string_decodes"
                    ] += 1

                    telemetry[
                        "balanced_json_extracted"
                    ] = True

                    telemetry[
                        "parse_mode"
                    ] = (
                        "balanced_json_object"
                    )

                telemetry[
                    "normalized"
                ] = True

                current = decoded

                continue

            return (
                {},
                telemetry,
            )

        if isinstance(
            current,
            dict,
        ):
            (
                current,
                replacement_item_meta,
            ) = self._a1527_normalize_replacement_items(
                current
            )

            telemetry[
                "replacement_items"
            ] = replacement_item_meta

            return (
                current,
                telemetry,
            )

        return (
            {},
            telemetry,
        )

    @staticmethod
    def _a1527_normalize_replacement_items(
        proposal: Any,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Normalize replacement elements without inventing source code.

        Allowed recovery:
        - already-a-dict
        - JSON string whose decoded value is a dict
        - explicit {"replacement": {...}} envelope

        Everything else is rejected from the normalized list.
        """

        telemetry: dict[str, Any] = {
            "version": "A1.13.13A.10.9.15.27",
            "items_seen": 0,
            "dict_items": 0,
            "json_string_items": 0,
            "replacement_envelopes": 0,
            "rejected_items": 0,
            "final_items": 0,
            "invented_replacements": False,
            "raw_response_persisted": False,
        }

        if not isinstance(
            proposal,
            dict,
        ):
            return (
                {},
                telemetry,
            )

        output = dict(
            proposal
        )

        raw_items = output.get(
            "replacements"
        )

        if not isinstance(
            raw_items,
            list,
        ):
            return (
                output,
                telemetry,
            )

        normalized: list[dict[str, Any]] = []

        for raw_item in raw_items:
            telemetry[
                "items_seen"
            ] += 1

            candidate: Any = raw_item

            if isinstance(
                candidate,
                str,
            ):
                try:
                    decoded = json.loads(
                        candidate
                    )
                except Exception:
                    decoded = None

                if isinstance(
                    decoded,
                    dict,
                ):
                    candidate = decoded

                    telemetry[
                        "json_string_items"
                    ] += 1

            if (
                isinstance(
                    candidate,
                    dict,
                )
                and not (
                    "path" in candidate
                    or "old" in candidate
                    or "new" in candidate
                )
                and isinstance(
                    candidate.get(
                        "replacement"
                    ),
                    dict,
                )
            ):
                candidate = candidate[
                    "replacement"
                ]

                telemetry[
                    "replacement_envelopes"
                ] += 1

            if not isinstance(
                candidate,
                dict,
            ):
                telemetry[
                    "rejected_items"
                ] += 1

                continue

            telemetry[
                "dict_items"
            ] += 1

            normalized.append(
                dict(
                    candidate
                )
            )

        output[
            "replacements"
        ] = normalized

        telemetry[
            "final_items"
        ] = len(
            normalized
        )

        return (
            output,
            telemetry,
        )

    def _proposal_shape(
        self,
        proposal: Any,
    ) -> dict[str, Any]:
        """Describe proposal structure without persisting generated code."""

        if not isinstance(proposal, dict):
            return {
                "proposal_type": type(proposal).__name__,
                "proposal_keys": [],
                "replacements_type": None,
                "replacement_count": 0,
            }

        replacements = proposal.get(
            "replacements"
        )

        count = (
            len(replacements)
            if isinstance(replacements, list)
            else 0
        )

        return {
            "proposal_type": "dict",
            "proposal_keys": sorted(
                str(key)
                for key in proposal.keys()
            )[:32],
            "replacements_type": (
                type(replacements).__name__
                if replacements is not None
                else None
            ),
            "replacement_count": count,
        }

    def _a1536_fragment_sources(
        self,
        *,
        rel: str,
        live_text: str,
        context_text: str,
        context_meta: dict[str, Any],
        source_sha256: str,
    ) -> list[dict[str, Any]]:
        """Construct exact unique fragments from whole live-file AST.

        A15.35 owns the bounded causal region.

        A15.36.1.1 parses the complete live file and selects AST statements
        fully contained inside that region.  This avoids reparsing an
        arbitrary mid-function slice.

        Model authority:
            fragment_id
            NEW

        NovelFinder authority:
            PATH
            exact OLD

        Existing exact/unique validator remains authoritative.
        """

        try:
            tree = ast.parse(
                live_text,
                filename=rel,
            )
        except Exception:
            return []

        live_lines = live_text.splitlines(
            keepends=True
        )

        if not live_lines:
            return []

        meta = (
            context_meta
            if isinstance(
                context_meta,
                dict,
            )
            else {}
        )

        try:
            region_start = int(
                meta.get(
                    "start_line"
                )
                or meta.get(
                    "segment_statement_start"
                )
                or 1
            )
        except Exception:
            region_start = 1

        try:
            region_end = int(
                meta.get(
                    "end_line"
                )
                or meta.get(
                    "segment_statement_end"
                )
                or len(
                    live_lines
                )
            )
        except Exception:
            region_end = len(
                live_lines
            )

        region_start = max(
            1,
            min(
                region_start,
                len(live_lines),
            ),
        )

        region_end = max(
            region_start,
            min(
                region_end,
                len(live_lines),
            ),
        )

        candidates: list[
            dict[str, Any]
        ] = []

        seen_ranges: set[
            tuple[int, int]
        ] = set()

        for node in ast.walk(
            tree
        ):

            if not isinstance(
                node,
                ast.stmt,
            ):
                continue

            start = int(
                getattr(
                    node,
                    "lineno",
                    0,
                )
                or 0
            )

            end = int(
                getattr(
                    node,
                    "end_lineno",
                    start,
                )
                or start
            )

            if (
                start < region_start
                or end > region_end
                or start < 1
                or end < start
                or end > len(
                    live_lines
                )
            ):
                continue

            range_key = (
                start,
                end,
            )

            if range_key in seen_ranges:
                continue

            seen_ranges.add(
                range_key
            )

            fragment = "".join(
                live_lines[
                    start - 1:
                    end
                ]
            )

            chars = len(
                fragment
            )

            if (
                chars < 120
                or chars > 1800
            ):
                continue

            occurrences = live_text.count(
                fragment
            )

            if occurrences != 1:
                continue

            branches = 0
            calls = 0

            for child in ast.walk(
                node
            ):

                if isinstance(
                    child,
                    (
                        ast.If,
                        ast.For,
                        ast.AsyncFor,
                        ast.While,
                        ast.Try,
                        ast.With,
                        ast.AsyncWith,
                    ),
                ):
                    branches += 1

                if isinstance(
                    child,
                    ast.Call,
                ):
                    calls += 1

            identity_material = (
                "A15.36.1.1\n"
                + rel
                + "\n"
                + source_sha256
                + "\n"
                + str(start)
                + ":"
                + str(end)
                + "\n"
                + fragment
            )

            fragment_id = (
                "f_"
                + hashlib.sha256(
                    identity_material.encode(
                        "utf-8",
                        "replace",
                    )
                ).hexdigest()[:24]
            )

            size_distance = abs(
                chars - 700
            )

            score = (
                1000.0
                - min(
                    float(
                        size_distance
                    ),
                    700.0,
                )
                + min(
                    branches,
                    20,
                ) * 18.0
                + min(
                    calls,
                    30,
                ) * 3.0
            )

            fragment_context = dict(
                meta
            )

            fragment_context.update({
                "a1536_fragment":
                    True,
                "a1536_version":
                    "A15.36.1.1",
                "fragment_id":
                    fragment_id,
                "fragment_absolute_start_line":
                    start,
                "fragment_absolute_end_line":
                    end,
                "fragment_chars":
                    chars,
                "fragment_source":
                    "whole_live_file_ast_statement",
                "live_occurrences":
                    occurrences,
                "region_start_line":
                    region_start,
                "region_end_line":
                    region_end,
            })

            candidates.append({
                "score":
                    score,
                "fragment_id":
                    fragment_id,
                "path":
                    rel,
                "sha256":
                    source_sha256,
                "content":
                    fragment,
                "context":
                    fragment_context,
            })

        candidates.sort(
            key=lambda row: (
                -float(
                    row.get(
                        "score"
                    )
                    or 0.0
                ),
                int(
                    (
                        row.get(
                            "context"
                        )
                        or {}
                    ).get(
                        "fragment_absolute_start_line"
                    )
                    or 0
                ),
                str(
                    row.get(
                        "fragment_id"
                    )
                    or ""
                ),
            )
        )

        output: list[
            dict[str, Any]
        ] = []

        used_ids: set[str] = set()

        for row in candidates:

            fragment_id = str(
                row.get(
                    "fragment_id"
                )
                or ""
            )

            if (
                not fragment_id
                or fragment_id
                in used_ids
            ):
                continue

            used_ids.add(
                fragment_id
            )

            clean = dict(
                row
            )

            clean.pop(
                "score",
                None,
            )

            output.append(
                clean
            )

            if len(
                output
            ) >= 8:
                break

        return output

    @staticmethod
    def _a1536_ground_proposal(
        proposal: Any,
        sources: list[dict[str, Any]],
    ) -> tuple[
        dict[str, Any],
        dict[str, Any],
    ]:
        """Resolve fragment_id to deterministic PATH + exact OLD."""

        telemetry: dict[str, Any] = {
            "version":
                "A15.36.1.1",
            "grounding_attempted":
                False,
            "input_replacement_count":
                0,
            "grounded_replacement_count":
                0,
            "unknown_fragment_count":
                0,
            "duplicate_fragment_id_count":
                0,
            "missing_fragment_id_count":
                0,
            "missing_new_count":
                0,
            "model_old_used":
                False,
            "model_path_used":
                False,
            "old_authority":
                "whole_live_file_ast_fragment",
            "path_authority":
                "whole_live_file_ast_fragment",
            "raw_response_persisted":
                False,
        }

        if not isinstance(
            proposal,
            dict,
        ):
            return (
                {},
                telemetry,
            )

        result = dict(
            proposal
        )

        replacements = proposal.get(
            "replacements"
        )

        if not isinstance(
            replacements,
            list,
        ):
            return (
                result,
                telemetry,
            )

        telemetry[
            "grounding_attempted"
        ] = True

        telemetry[
            "input_replacement_count"
        ] = len(
            replacements
        )

        fragment_map: dict[
            str,
            dict[str, Any],
        ] = {}

        duplicates: set[str] = set()

        for source in sources:

            if not isinstance(
                source,
                dict,
            ):
                continue

            fragment_id = str(
                source.get(
                    "fragment_id"
                )
                or ""
            )

            if not fragment_id:
                continue

            if fragment_id in fragment_map:

                duplicates.add(
                    fragment_id
                )

                continue

            fragment_map[
                fragment_id
            ] = source

        for fragment_id in duplicates:

            fragment_map.pop(
                fragment_id,
                None,
            )

        telemetry[
            "duplicate_fragment_id_count"
        ] = len(
            duplicates
        )

        grounded: list[
            dict[str, str]
        ] = []

        for change in replacements[:6]:

            if not isinstance(
                change,
                dict,
            ):
                continue

            fragment_id = str(
                change.get(
                    "fragment_id"
                )
                or ""
            )

            if not fragment_id:

                telemetry[
                    "missing_fragment_id_count"
                ] += 1

                continue

            new = str(
                change.get(
                    "new"
                )
                or ""
            )

            if not new:

                telemetry[
                    "missing_new_count"
                ] += 1

                continue

            source = fragment_map.get(
                fragment_id
            )

            if source is None:

                telemetry[
                    "unknown_fragment_count"
                ] += 1

                continue

            rel = str(
                source.get(
                    "path"
                )
                or ""
            ).replace(
                "\\",
                "/",
            )

            old = str(
                source.get(
                    "content"
                )
                or ""
            )

            if (
                not rel
                or not old
            ):
                continue

            grounded.append({
                "path":
                    rel,
                "old":
                    old,
                "new":
                    new,
                "fragment_id":
                    fragment_id,
            })

        result[
            "replacements"
        ] = grounded

        telemetry[
            "grounded_replacement_count"
        ] = len(
            grounded
        )

        return (
            result,
            telemetry,
        )

    def _proposal_has_replacements(
        self,
        proposal: Any,
    ) -> bool:
        if not isinstance(proposal, dict):
            return False

        replacements = proposal.get(
            "replacements"
        )

        if not isinstance(
            replacements,
            list,
        ):
            return False

        return any(
            isinstance(change, dict)
            for change in replacements
        )

    def _local_retry_broker(
        self,
        max_output_tokens: int = 800,
    ) -> AdaptiveResourceBroker:
        """Local-only retry authority.

        This retry cannot use paid or external providers.
        """

        return AdaptiveResourceBroker(
            self.root,
            self.store,
            {
                "allow_local": True,
                "allow_free_external": False,
                "allow_paid_external": False,
                "automatic_paid": False,
                "allow_unknown_pricing": False,
                "unknown_price_reservation_usd": 0.0,
                "max_cost_per_task_usd": 0.0,
                "max_cost_per_hour_usd": 0.0,
                "max_cost_per_day_usd": 0.0,
                "existing_paid_capacity_first": False,
                "local_first_when_efficient": True,
                "request_timeout_seconds": 75.0,

                # Recovery must never become another independent
                # multi-minute provider chain.
                "total_wall_clock_budget_seconds": 90.0,

                "max_output_tokens": max_output_tokens,
            },
        )

    @staticmethod
    def _a1531_attempt_diagnostics(system, request, provider):
        """Counts and allowlisted transport metadata only; no prompt/response text."""
        serialized = json.dumps(request, ensure_ascii=False, indent=2)
        fields = (
            "provider_id", "model", "status", "skipped", "failure_class",
            "latency_ms", "timeout_seconds", "prompt_chars", "paid",
            "cooldown_seconds", "consecutive_failures", "error_hash",
        )
        def safe_fields(value):
            if not isinstance(value, dict):
                return {}
            return {
                key: value[key] for key in fields
                if key in value and isinstance(value[key], (str, int, float, bool, type(None)))
            }
        provider = provider if isinstance(provider, dict) else {}
        tried = provider.get("tried")
        return {
            "version": "A15.31-attempt-diagnostics-1",
            "system_chars": len(system),
            "user_json_chars": len(serialized),
            "prompt_chars": len(system) + len(serialized),
            "component_json_chars_nonadditive": {
                key: len(json.dumps(request[key], ensure_ascii=False, indent=2))
                for key in ("work", "sources", "resource_policy", "workload_policy",
                            "replacement_contract", "proposal_recovery")
                if key in request
            },
            "source_content_chars": [
                len(value.get("content", ""))
                for value in request.get("sources", [])
                if isinstance(value, dict) and isinstance(value.get("content", ""), str)
            ],
            "provider": safe_fields(provider),
            "tried": [safe_fields(value) for value in tried] if isinstance(tried, list) else [],
            "raw_response_persisted": False,
        }

    def _ask_code_proposal(
        self,
        work_id: str,
        request: dict[str, Any],
        priority: float,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Ask once normally, then one local-only structured retry.

        The retry occurs only when the first response contains no usable
        replacement object.  No generated source text is persisted here.
        """

        proposal, provider = _local_broker(
            self.root,
            self.store,
            700,
        ).ask_json(
            work_id,
            system=CODE_SYSTEM,
            user=json.dumps(
                request,
                ensure_ascii=False,
                indent=2,
            ),
            role="code",
            task_priority=priority,
            temperature=0.05,
        )

        proposal, first_normalization = self._normalize_code_proposal(proposal)
        (
            proposal,
            first_grounding,
        ) = self._a1536_ground_proposal(
            proposal,
            list(
                request.get(
                    "sources"
                )
                or []
            ),
        )

        first_shape = self._proposal_shape(
            proposal
        )

        first_attempt = self._a1531_attempt_diagnostics(CODE_SYSTEM, request, provider)
        telemetry = {
            "attempt_diagnostics": [first_attempt],
            "retry_used": False,
            "first_response_shape": first_shape,
            "first_normalization": first_normalization,
            "first_grounding": first_grounding,
        }

        if self._proposal_has_replacements(
            proposal
        ):
            return (
                proposal,
                provider,
                telemetry,
            )

        retry_request = dict(request)

        retry_request[
            "proposal_recovery"
        ] = {
            "reason": (
                "previous response contained no usable "
                "replacement objects"
            ),
            "previous_response_shape": first_shape,
            "required_output": {
                "summary": "short string",
                "replacements": [
                    {
                        "fragment_id": (
                            "exact fragment_id copied "
                            "from supplied sources"
                        ),
                        "new": (
                            "complete replacement text "
                            "for that exact fragment"
                        ),
                    }
                ],
                "expected_effect": "short string",
                "confidence": 0.0,
            },
            "rules": [
                "Return JSON object only.",
                "replacements must be a non-empty JSON list.",
                "Produce exactly one replacement if possible.",
                "Copy fragment_id exactly from supplied sources.",
                "Return fragment_id and new only.",
                "Do not generate or approximate OLD.",
                "Do not generate PATH.",
                "Preserve Python indentation in NEW.",
                "Do not use markdown fences.",
                "Do not return explanation outside JSON.",
                "Do not rewrite the whole file.",
                "Prefer OLD shorter than 4000 characters.",
            ],
        }

        retry_system = (
            CODE_SYSTEM
            + "\n\nCRITICAL RECOVERY PASS:\n"
            + "Your previous structured answer contained no usable "
              "replacement object.\n"
            + "Return exactly one JSON object matching the requested "
              "schema.\n"
            + "The replacements field MUST be a non-empty JSON array.\n"
            + "Choose one supplied fragment_id and generate NEW only.\n"
            + "NovelFinder owns OLD and PATH grounding.\n"
            + "Preserve Python indentation in NEW.\n"
            + "Do not return markdown, commentary, diff syntax, or "
              "an empty replacements array.\n"
        )

        retry_proposal, retry_provider = (
            self._local_retry_broker(
                max_output_tokens=800,
            ).ask_json(
                work_id,
                system=retry_system,
                user=json.dumps(
                    retry_request,
                    ensure_ascii=False,
                    indent=2,
                ),
                role="code",
                task_priority=priority,
                temperature=0.01,
            )
        )

        retry_proposal, second_normalization = self._normalize_code_proposal(retry_proposal)
        (
            retry_proposal,
            second_grounding,
        ) = self._a1536_ground_proposal(
            retry_proposal,
            list(
                retry_request.get(
                    "sources"
                )
                or []
            ),
        )

        second_shape = self._proposal_shape(
            retry_proposal
        )

        telemetry = {
            "attempt_diagnostics": [
                first_attempt,
                self._a1531_attempt_diagnostics(retry_system, retry_request, retry_provider),
            ],
            "retry_used": True,
            "retry_mode": "local_only_zero_cost",
            "first_response_shape": first_shape,
            "second_response_shape": second_shape,
            "first_normalization": first_normalization,
            "second_normalization": second_normalization,
            "first_grounding": first_grounding,
            "second_grounding": second_grounding,
            "first_provider_id": str(
                provider.get(
                    "provider_id"
                )
                or provider.get(
                    "provider"
                )
                or ""
            ),
            "second_provider_id": str(
                retry_provider.get(
                    "provider_id"
                )
                or retry_provider.get(
                    "provider"
                )
                or ""
            ),
            "automatic_paid_retry": False,
            "external_retry": False,
            "raw_response_persisted": False,
        }

        merged_provider = dict(
            retry_provider
            if isinstance(
                retry_provider,
                dict,
            )
            else {}
        )

        merged_provider[
            "proposal_retry"
        ] = telemetry

        return (
            retry_proposal
            if isinstance(
                retry_proposal,
                dict,
            )
            else {},
            merged_provider,
            telemetry,
        )

    def _a1527_validator_repair(
        self,
        *,
        work_id: str,
        request: dict[str, Any],
        sources: list[dict[str, Any]],
        priority: float,
        validated: dict[str, Any],
    ) -> tuple[
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
    ]:
        """One bounded local repair pass using validator feedback."""

        rejection_counts = (
            validated.get(
                "rejection_counts"
            )
            if isinstance(
                validated.get(
                    "rejection_counts"
                ),
                dict,
            )
            else {}
        )

        recoverable_keys = {
            "not_dict",
            "old_not_found",
            "missing_old",
            "missing_new",
            "missing_path",
            "wrong_path",
            "path_not_supplied",
            "empty_old",
            "empty_new",
        }

        active_keys = {
            str(key)
            for key, count
            in rejection_counts.items()
            if int(
                count
                or 0
            ) > 0
        }

        telemetry: dict[str, Any] = {
            "version": "A1.13.13A.10.9.15.27",
            "attempted": False,
            "eligible": False,
            "rejection_counts": dict(
                rejection_counts
            ),
            "raw_response_persisted": False,
            "automatic_paid": False,
            "external_used": False,
        }

        inspected = int(
            validated.get(
                "inspected"
            )
            or 0
        )

        if (
            inspected <= 0
            or not active_keys
            or not active_keys.issubset(
                recoverable_keys
            )
        ):
            telemetry[
                "reason"
            ] = (
                "non_recoverable_validator_result"
            )

            return (
                {},
                {},
                telemetry,
            )

        telemetry[
            "eligible"
        ] = True

        compact_sources: list[
            dict[str, Any]
        ] = []

        for source in sources[:6]:
            if not isinstance(
                source,
                dict,
            ):
                continue

            compact_sources.append({
                "fragment_id": source.get(
                    "fragment_id"
                ),
                "path": source.get(
                    "path"
                ),
                "sha256": source.get(
                    "sha256"
                ),
                "content": source.get(
                    "content"
                ),
                "context": source.get(
                    "context"
                ),
            })

        repair_request = {
            "work": {
                "summary": (
                    (
                        request.get(
                            "work"
                        )
                        or {}
                    ).get(
                        "summary"
                    )
                ),
            },
            "sources": compact_sources,
            "validator_feedback": {
                "inspected": inspected,
                "rejection_counts": dict(
                    rejection_counts
                ),
                "meaning": {
                    "not_dict": (
                        "replacement element was not a JSON object"
                    ),
                    "old_not_found": (
                        "OLD was not copied verbatim from supplied content"
                    ),
                },
            },
            "repair_contract": {
                "return_json_object_only": True,
                "replacement_count": 1,
                "replacement_element_must_be_object": True,
                "required_keys": [
                    "fragment_id",
                    "new",
                ],
                "fragment_id_must_be_supplied": True,
                "model_must_not_generate_old": True,
                "model_must_not_generate_path": True,
                "old_grounding_authority":
                    "novelfinder",
                "path_grounding_authority":
                    "novelfinder",
                "old_must_be_unique_in_live_file": True,
                "do_not_guess_old": True,
                "do_not_use_diff_syntax": True,
                "do_not_use_markdown": True,
                "whole_file_rewrite_forbidden": True,
                "prefer_old_under_chars": 4000,
            },
        }

        system = (
            "You are repairing a previously rejected local code "
            "proposal.\n"
            "Return exactly one JSON object and nothing else.\n"
            "The object must contain a non-empty replacements array "
            "with exactly one JSON object.\n"
            "That replacement object must contain fragment_id and new.\n"
            "fragment_id must be copied exactly from supplied sources.\n"
            "Do not generate OLD or PATH. NovelFinder reconstructs both "
            "from the selected live-source fragment.\n"
            "Do not return markdown, diff syntax, prose outside JSON, "
            "or a whole-file rewrite."
        )

        telemetry[
            "attempted"
        ] = True

        telemetry[
            "repair_prompt_chars"
        ] = (
            len(system)
            + len(
                json.dumps(
                    repair_request,
                    ensure_ascii=False,
                    separators=(
                        ",",
                        ":",
                    ),
                )
            )
        )

        proposal, provider = (
            self._local_retry_broker(
                max_output_tokens=700,
            ).ask_json(
                work_id,
                system=system,
                user=json.dumps(
                    repair_request,
                    ensure_ascii=False,
                    separators=(
                        ",",
                        ":",
                    ),
                ),
                role="code",
                task_priority=priority,
                temperature=0.0,
            )
        )

        proposal, normalization = self._normalize_code_proposal(proposal)
        (
            proposal,
            grounding,
        ) = self._a1536_ground_proposal(
            proposal,
            compact_sources,
        )

        telemetry[
            "a1536_grounding"
        ] = grounding

        telemetry[
            "provider_status"
        ] = (
            provider.get(
                "status"
            )
            if isinstance(
                provider,
                dict,
            )
            else None
        )

        telemetry[
            "provider_id"
        ] = (
            provider.get(
                "provider_id"
            )
            if isinstance(
                provider,
                dict,
            )
            else None
        )

        telemetry[
            "proposal_shape"
        ] = self._proposal_shape(
            proposal
        )

        telemetry[
            "normalization"
        ] = normalization

        return (
            proposal,
            provider
            if isinstance(
                provider,
                dict,
            )
            else {},
            telemetry,
        )

    def prepare(self, item: dict[str, Any]) -> dict[str, Any]:
        work_id = str(item.get("work_id") or "")
        plan, planner_provider = self._plan(item)
        targets = self._safe_targets(
            list(
                plan.get(
                    "target_files"
                )
                or []
            )
        )

        (
            targets,
            causal_target_meta,
        ) = self._a1529_single_causal_targets(
            targets,
            item,
        )

        if plan.get("action_kind") != "code_fix" or not targets or float(plan.get("confidence") or 0.0) < 0.70:
            return {"status": "SOLO_CODE_PLAN_INSUFFICIENT", "work_id": work_id, "plan": plan, "provider": planner_provider}

        sources: list[dict[str, Any]] = []
        for rel in targets:
            path = _safe_rel(self.root, rel)
            if not path:
                continue

            text = path.read_text(
                encoding="utf-8-sig"
            )

            context_text, context_meta = (
                self._micro_refactor_context(
                    rel,
                    text,
                    item,
                )
            )

            source_sha256 = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()

            fragment_sources = (
                self._a1536_fragment_sources(
                    rel=rel,
                    live_text=text,
                    context_text=context_text,
                    context_meta=context_meta,
                    source_sha256=source_sha256,
                )
            )

            sources.extend(
                fragment_sources
            )

        if not sources:
            return {
                "status":
                    "SOLO_CODE_FRAGMENT_SOURCE_UNAVAILABLE",
                "work_id":
                    work_id,
                "reason":
                    "No exact unique AST fragment exists "
                    "inside the selected causal region.",
                "provider":
                    {},
            }

        request = {
            "work": {
                "summary": plan.get("summary"),
                "stage": item.get("stage"),
                "state": item.get("state"),
                "error": str(
                    item.get("error_text") or ""
                )[:2400],
                "validation": plan.get(
                    "validation"
                ),
            },
            "sources": sources,
            "resource_policy": safe_resource_policy(
                self.root
            ),
            "workload_policy": {
                "version": "A1.13.13A.10.9.15.26",
                "mode": "micro_refactor_load_control",
                "max_structural_source_chars": 6500,
                "first_output_token_budget": 900,
                "retry_output_token_budget": 1100,
                "single_causal_region": True,
                "whole_file_reasoning_forbidden": True,
                "causal_target_selection": (
                    causal_target_meta
                ),
            },
            "replacement_contract": {
                "version":
                    "A15.36.1.1",
                "scope":
                    "exact supplied AST fragments only",
                "model_required_output": [
                    "fragment_id",
                    "new",
                ],
                "model_must_not_generate_old":
                    True,
                "model_must_not_generate_path":
                    True,
                "fragment_id_must_be_supplied":
                    True,
                "old_authority":
                    "novelfinder_deterministic_fragment_grounding",
                "path_authority":
                    "novelfinder_deterministic_fragment_grounding",
                "old_live_occurrences_required":
                    1,
                "approximate_old_forbidden":
                    True,
                "whole_file_rewrite_forbidden":
                    True,
                "prefer_one_small_replacement":
                    True,
            },
        }
        priority = max(
            95.0,
            float(
                item.get("priority")
                or 0.0
            ),
        )

        (
            proposal,
            provider,
            proposal_telemetry,
        ) = self._ask_code_proposal(
            work_id,
            request,
            priority,
        )

        validated = (
            self.worker._validate_proposal(
                proposal,
                sources,
            )
        )

        if not validated.get("ok"):
            (
                repair_proposal,
                repair_provider,
                repair_telemetry,
            ) = self._a1527_validator_repair(
                work_id=work_id,
                request=request,
                sources=sources,
                priority=priority,
                validated=validated,
            )

            proposal_telemetry[
                "validator_repair"
            ] = repair_telemetry

            if repair_proposal:
                repair_validated = (
                    self.worker._validate_proposal(
                        repair_proposal,
                        sources,
                    )
                )

                proposal_telemetry[
                    "validator_repair"
                ][
                    "validator_inspected"
                ] = repair_validated.get(
                    "inspected"
                )

                proposal_telemetry[
                    "validator_repair"
                ][
                    "validator_rejection_counts"
                ] = (
                    repair_validated.get(
                        "rejection_counts"
                    )
                    or {}
                )

                proposal_telemetry[
                    "validator_repair"
                ][
                    "validator_ok"
                ] = bool(
                    repair_validated.get(
                        "ok"
                    )
                )

                if repair_validated.get(
                    "ok"
                ):
                    proposal = repair_proposal
                    validated = repair_validated
                    provider = repair_provider

            if not validated.get("ok"):
                return {
                    "status": "SOLO_CODE_PROPOSAL_REJECTED",
                    "work_id": work_id,
                    "reason": validated.get("reason"),
                    "provider": provider,
                    "proposal_shape": self._proposal_shape(
                        proposal
                    ),
                    "proposal_retry": proposal_telemetry,
                    "validator_inspected": validated.get(
                        "inspected"
                    ),
                    "validator_rejection_counts": (
                        validated.get(
                            "rejection_counts"
                        )
                        or {}
                    ),
                    "raw_ai_response_persisted": False,
                }

        stamp = utc_stamp()
        candidate_root = self.root / "data" / "work_control" / "codex_solo_candidates" / work_id / stamp
        live_paths: list[Path] = []
        candidate_hashes: dict[str, str] = {}
        generation_baseline_sha256: dict[str, str] = {}
        grouped: dict[str, list[dict[str, str]]] = {}
        for change in validated["replacements"]:
            grouped.setdefault(change["path"], []).append(change)
        for rel, changes in grouped.items():
            live = _safe_rel(self.root, rel)
            if not live:
                continue

            generation_baseline_sha256[
                rel
            ] = hashlib.sha256(
                live.read_bytes()
            ).hexdigest()

            text = live.read_text(encoding="utf-8-sig")
            for change in changes:
                if text.count(change["old"]) != 1:
                    return {"status": "SOLO_CODE_PROPOSAL_STALE", "work_id": work_id, "path": rel}
                text = text.replace(change["old"], change["new"], 1)
            if live.suffix.casefold() == ".py":
                try:
                    # Compile without executing or writing: AST parsing alone
                    # accepts constructs such as a module-level return.
                    compile(text, rel, "exec")
                except SyntaxError as exc:
                    return {
                        "status": "SOLO_CODE_PROPOSAL_REJECTED",
                        "work_id": work_id,
                        "reason": "candidate_python_syntax_invalid",
                        "path": rel,
                        "syntax_error": {"type": type(exc).__name__, "line": exc.lineno,
                                         "offset": exc.offset},
                        "provider": provider,
                        "validator_rejection_counts": {"candidate_python_syntax_invalid": 1},
                        "raw_ai_response_persisted": False,
                    }
            candidate = candidate_root / rel
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_text(text, encoding="utf-8")
            if candidate.suffix.casefold() == ".py":
                py_compile.compile(str(candidate), doraise=True)
            live_paths.append(live)
            candidate_hashes[rel] = hashlib.sha256(candidate.read_bytes()).hexdigest()

        related_tests = self.worker._target_tests(live_paths)
        pytest_available = False
        if related_tests:
            try:
                probe = subprocess.run([sys.executable, "-c", "import pytest"], cwd=str(self.root), capture_output=True, text=True, timeout=30)
                pytest_available = probe.returncode == 0
            except Exception:
                pytest_available = False

        receipt = {
            "version": VERSION, "status": "CANDIDATE_PREPARED", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "work_id": work_id, "candidate_root": str(candidate_root), "candidate_sha256": candidate_hashes,
            "generation_baseline_sha256": generation_baseline_sha256,
            "target_files": targets, "related_tests": [str(path.relative_to(self.root)).replace("\\", "/") for path in related_tests[:6]],
            "pytest_available": pytest_available, "planner_provider": planner_provider,
            "code_provider": {key: value for key, value in provider.items() if key != "tried"},
            "automatic_paid": bool(provider.get("paid")),
            "resource_policy": safe_resource_policy(self.root),
            "external_used": str(provider.get("provider") or "").casefold() not in {"", "local"},
            "raw_ai_response_persisted": False,
        }
        receipt_path = candidate_root / "candidate_receipt.json"
        _write_json(receipt_path, receipt)

        return {
            "status": "SOLO_CODE_CANDIDATE_PREPARED",
            "work_id": work_id,
            "candidate": str(candidate_root),
            "receipt": str(receipt_path),
            "reason": "authoritative_transactional_review_required",
            "related_test_count": len(related_tests),
            "pytest_available": pytest_available,
            "generation_baseline_present": bool(
                generation_baseline_sha256
            ),
            "direct_apply_allowed": False,
            "apply_authority": "a15182_transactional_review_chain",
        }


# BEGIN NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING
try:
    from novelfinder.services.computer_use_authority_a1131432 import (
        broker_capability as computer_use_broker_capability_a1131432,
        execute as computer_use_execute_a1131432,
        status as computer_use_status_a1131432,
        supervisor_capability as computer_use_supervisor_capability_a1131432,
    )
    COMPUTER_USE_A1131432_AVAILABLE = True
except Exception:
    COMPUTER_USE_A1131432_AVAILABLE = False

    def computer_use_status_a1131432():
        return {
            "version": "A1.13.14.3.2",
            "ready": False,
        }

    def computer_use_execute_a1131432(request):
        raise RuntimeError(
            "A1.13.14.3.2 Computer Use authority unavailable"
        )

    def computer_use_broker_capability_a1131432():
        return {
            "kind": "computer_use",
            "available": False,
        }

    def computer_use_supervisor_capability_a1131432():
        return {
            "capability": "computer_use",
            "ready": False,
        }
# END NOVELFINDER A1.13.14.3.2 COMPUTER USE BINDING


# BEGIN NOVELFINDER A1.13.14.3.3 INTENT ROUTER
try:
    from novelfinder.services.computer_use_intent_router_a1131433 import (
        capability as computer_use_intent_capability_a1131433,
        classify as computer_use_classify_a1131433,
        route_task as computer_use_route_task_a1131433,
    )
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = True
except Exception:
    COMPUTER_USE_INTENT_ROUTER_A1131433_AVAILABLE = False

    def computer_use_classify_a1131433(task, **kwargs):
        return {
            "version": "A1.13.14.3.3",
            "route": "general",
            "needs_computer": False,
            "automatic_paid": False,
        }

    def computer_use_route_task_a1131433(task, **kwargs):
        return computer_use_classify_a1131433(
            task,
            **kwargs,
        )

    def computer_use_intent_capability_a1131433():
        return {
            "capability": "computer_use_intent_router",
            "ready": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.3 INTENT ROUTER


# BEGIN NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP
try:
    from novelfinder.services.computer_use_execution_loop_a1131434 import (
        capability as computer_use_execution_capability_a1131434,
        dry_run as computer_use_dry_run_a1131434,
        execute_plan as computer_use_execute_plan_a1131434,
        snapshot as computer_use_snapshot_a1131434,
    )
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_LOOP_A1131434_AVAILABLE = False

    def computer_use_execution_capability_a1131434():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_dry_run_a1131434(plan):
        return {
            "valid": False,
        }

    def computer_use_execute_plan_a1131434(plan):
        raise RuntimeError(
            "Computer Use execution loop unavailable"
        )

    def computer_use_snapshot_a1131434(**kwargs):
        return {
            "ok": False,
        }
# END NOVELFINDER A1.13.14.3.4 GUARDED EXECUTION LOOP


# BEGIN NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER
try:
    from novelfinder.services.computer_use_local_action_planner_a1131435 import (
        capability as computer_use_local_planner_capability_a1131435,
        plan_task as computer_use_plan_task_a1131435,
        select_model as computer_use_select_model_a1131435,
    )
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = True
except Exception:
    COMPUTER_USE_LOCAL_ACTION_PLANNER_A1131435_AVAILABLE = False

    def computer_use_plan_task_a1131435(task, **kwargs):
        return {
            "version": "A1.13.14.3.5",
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
            "plan": None,
        }

    def computer_use_local_planner_capability_a1131435():
        return {
            "capability": "local_action_planner",
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_select_model_a1131435(models=None):
        return None
# END NOVELFINDER A1.13.14.3.5 LOCAL ACTION PLANNER


# BEGIN NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY
try:
    from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
        authorize_plan as computer_use_authorize_plan_a1131436,
        capability as computer_use_execution_policy_capability_a1131436,
        classify_plan as computer_use_classify_plan_a1131436,
        plan_and_execute as computer_use_plan_and_execute_a1131436,
    )
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = True
except Exception:
    COMPUTER_USE_EXECUTION_POLICY_A1131436_AVAILABLE = False

    def computer_use_execution_policy_capability_a1131436():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_classify_plan_a1131436(plan):
        return {
            "valid": False,
            "automatic_paid": False,
        }

    def computer_use_authorize_plan_a1131436(plan, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "automatic_paid": False,
        }

    def computer_use_plan_and_execute_a1131436(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "executed": False,
            "automatic_paid": False,
        }
# END NOVELFINDER A1.13.14.3.6 PLAN EXECUTION POLICY


# BEGIN NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT
try:
    from novelfinder.services.computer_use_closed_loop_agent_a1131437 import (
        capability as computer_use_closed_loop_capability_a1131437,
        evaluate_goal as computer_use_evaluate_goal_a1131437,
        run_closed_loop as computer_use_run_closed_loop_a1131437,
    )
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = True
except Exception:
    COMPUTER_USE_CLOSED_LOOP_A1131437_AVAILABLE = False

    def computer_use_closed_loop_capability_a1131437():
        return {
            "ready": False,
            "automatic_paid": False,
        }

    def computer_use_run_closed_loop_a1131437(task, **kwargs):
        return {
            "status": "UNAVAILABLE",
            "task": task,
            "automatic_paid": False,
        }

    def computer_use_evaluate_goal_a1131437(*args, **kwargs):
        return {
            "done": False,
            "confidence": 0.0,
        }
# END NOVELFINDER A1.13.14.3.7 CLOSED LOOP AGENT


# BEGIN NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
try:
    from novelfinder.services.computer_use_visual_grounding_a1131438 import (
        accessible_controls as computer_use_accessible_controls_a1131438,
        capability as computer_use_visual_grounding_capability_a1131438,
        discover_vision_models as computer_use_discover_vision_models_a1131438,
        ground_accessibility as computer_use_ground_accessibility_a1131438,
        ground_target as computer_use_ground_target_a1131438,
    )
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = True
except Exception:
    COMPUTER_USE_VISUAL_GROUNDING_A1131438_AVAILABLE = False

    def computer_use_visual_grounding_capability_a1131438():
        return {
            "ready": False,
            "automatic_click": False,
            "automatic_paid": False,
        }

    def computer_use_discover_vision_models_a1131438():
        return {
            "vision_models": [],
            "selected_vision_model": None,
        }

    def computer_use_ground_accessibility_a1131438(target):
        return {
            "ok": False,
            "target": target,
        }

    def computer_use_ground_target_a1131438(target):
        return {
            "ok": False,
            "target": target,
            "automatic_paid": False,
        }

    def computer_use_accessible_controls_a1131438(**kwargs):
        return {
            "ok": False,
            "items": [],
        }
# END NOVELFINDER A1.13.14.3.8 VISUAL GROUNDING
