from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from novelfinder.services.computer_use_authority_a1131432 import (
    execute as authority_execute,
    list_windows,
    observe,
    status as authority_status,
)

from novelfinder.services.computer_use_intent_router_a1131433 import (
    route_task,
)


ROOT = derive_project_root()

VERSION = "A1.13.14.3.4.2.1"

AUTOMATIC_PAID = False

CURSOR_TOLERANCE_PX = 2

LOCK = threading.RLock()


READ_ONLY_ACTIONS = {
    "status",
    "observe",
    "list_windows",
    "find_control",
}


REVERSIBLE_ACTIONS = {
    "move",
    "focus_window",
}


SIDE_EFFECT_ACTIONS = {
    "click",
    "click_control",
    "type_text",
    "press",
    "hotkey",
}


ALLOWED_ACTIONS = (
    READ_ONLY_ACTIONS
    | REVERSIBLE_ACTIONS
    | SIDE_EFFECT_ACTIONS
)


def _now() -> float:
    return time.time()


def _runtime_root() -> Path:
    path = (
        ROOT
        / "data"
        / "runtime"
        / "computer_use_a1131434"
    )

    path.mkdir(
        parents=True,
        exist_ok=True,
    )

    return path


def _events_path() -> Path:
    return _runtime_root() / "events.jsonl"


def _record(
    payload: dict[str, Any],
) -> None:

    data = dict(payload)

    data.setdefault(
        "timestamp",
        _now(),
    )

    data.setdefault(
        "version",
        VERSION,
    )

    try:
        with _events_path().open(
            "a",
            encoding="utf-8",
        ) as handle:

            handle.write(
                json.dumps(
                    data,
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )

    except Exception:
        pass


def _cursor() -> tuple[int, int] | None:

    try:
        import pyautogui

        point = pyautogui.position()

        return (
            int(point.x),
            int(point.y),
        )

    except Exception:
        return None


def _cursor_delta(
    expected: tuple[int, int],
    actual: tuple[int, int],
) -> tuple[int, int]:

    return (
        abs(
            expected[0]
            - actual[0]
        ),
        abs(
            expected[1]
            - actual[1]
        ),
    )


def _cursor_within(
    expected: tuple[int, int],
    actual: tuple[int, int],
) -> bool:

    dx, dy = _cursor_delta(
        expected,
        actual,
    )

    return bool(
        dx <= CURSOR_TOLERANCE_PX
        and dy <= CURSOR_TOLERANCE_PX
    )


def _restore_cursor(
    origin: tuple[int, int] | None,
) -> dict[str, Any]:

    if origin is None:

        return {
            "attempted": False,
            "verified": False,
            "reason":
                "CURSOR_ORIGIN_UNAVAILABLE",
        }

    try:
        result = authority_execute(
            {
                "action":
                    "move",

                "x":
                    origin[0],

                "y":
                    origin[1],

                "duration":
                    0.08,
            }
        )

        time.sleep(0.12)

        actual = _cursor()

        if actual is None:

            return {
                "attempted": True,
                "verified": False,
                "origin": origin,
                "result": result,
                "reason":
                    "CURSOR_VERIFY_UNAVAILABLE",
            }

        dx, dy = _cursor_delta(
            origin,
            actual,
        )

        verified = _cursor_within(
            origin,
            actual,
        )

        return {
            "attempted": True,
            "verified": verified,
            "origin": origin,
            "actual": actual,
            "dx": dx,
            "dy": dy,
            "result": result,
        }

    except Exception as exc:

        return {
            "attempted": True,
            "verified": False,
            "origin": origin,
            "error":
                f"{type(exc).__name__}: {exc}",
        }


def _sha256(
    path: str | Path | None,
) -> str | None:

    if not path:
        return None

    path = Path(path)

    if not path.exists():
        return None

    digest = hashlib.sha256()

    try:
        with path.open(
            "rb"
        ) as handle:

            while True:
                block = handle.read(
                    1024 * 1024
                )

                if not block:
                    break

                digest.update(block)

        return digest.hexdigest()

    except Exception:
        return None


def snapshot(
    *,
    save_screen: bool = True,
) -> dict[str, Any]:

    screen = observe(
        save=save_screen
    )

    windows = list_windows()

    return {
        "timestamp":
            _now(),

        "cursor":
            _cursor(),

        "screen":
            screen,

        "screen_sha256":
            _sha256(
                screen.get("path")
            ),

        "windows": {
            "ok":
                windows.get("ok"),

            "count":
                windows.get("count"),

            "titles": [
                item.get("title")
                for item
                in windows.get(
                    "windows",
                    [],
                )[:50]
            ],
        },
    }


def _action_class(
    action: str,
) -> str:

    if action in READ_ONLY_ACTIONS:
        return "read_only"

    if action in REVERSIBLE_ACTIONS:
        return "reversible"

    if action in SIDE_EFFECT_ACTIONS:
        return "side_effect"

    return "unsupported"


def validate_step(
    step: dict[str, Any],
) -> dict[str, Any]:

    if not isinstance(
        step,
        dict,
    ):

        return {
            "valid": False,
            "reason":
                "STEP_NOT_DICT",
        }

    action = str(
        step.get(
            "action",
            "",
        )
    ).strip().lower()

    if action not in ALLOWED_ACTIONS:

        return {
            "valid": False,
            "action": action,
            "reason":
                "ACTION_NOT_ALLOWED",
        }

    return {
        "valid": True,
        "action": action,
        "action_class":
            _action_class(
                action
            ),
    }


def dry_run(
    plan: dict[str, Any],
) -> dict[str, Any]:

    steps = plan.get(
        "steps",
        [],
    )

    if not isinstance(
        steps,
        list,
    ):

        raise TypeError(
            "plan.steps must be list"
        )

    checks = []

    for index, step in enumerate(
        steps
    ):

        check = validate_step(
            step
        )

        check["index"] = index

        checks.append(
            check
        )

    valid = bool(
        checks
        and all(
            item.get("valid")
            for item in checks
        )
    )

    side_effect_count = sum(
        1
        for item in checks
        if item.get(
            "action_class"
        )
        == "side_effect"
    )

    return {
        "version":
            VERSION,

        "valid":
            valid,

        "step_count":
            len(checks),

        "side_effect_count":
            side_effect_count,

        "requires_authorization":
            side_effect_count > 0,

        "steps":
            checks,

        "automatic_paid":
            False,
    }


def execute_plan(
    plan: dict[str, Any],
) -> dict[str, Any]:

    if not isinstance(
        plan,
        dict,
    ):

        raise TypeError(
            "plan must be dict"
        )

    run_id = uuid.uuid4().hex

    task = str(
        plan.get(
            "task",
            "",
        )
    )

    authorized = bool(
        plan.get(
            "authorized",
            False,
        )
    )

    allow_side_effects = bool(
        plan.get(
            "allow_side_effects",
            False,
        )
    )

    rollback_on_fail = bool(
        plan.get(
            "rollback_on_fail",
            True,
        )
    )

    validation = dry_run(
        plan
    )

    if not validation[
        "valid"
    ]:

        return {
            "version":
                VERSION,

            "run_id":
                run_id,

            "status":
                "REJECTED",

            "reason":
                "PLAN_VALIDATION_FAILED",

            "validation":
                validation,

            "automatic_paid":
                False,
        }

    if (
        validation[
            "side_effect_count"
        ]
        > 0

        and not (
            authorized
            and allow_side_effects
        )
    ):

        result = {
            "version":
                VERSION,

            "run_id":
                run_id,

            "status":
                "AUTHORIZATION_REQUIRED",

            "reason":
                "SIDE_EFFECT_ACTION_PRESENT",

            "validation":
                validation,

            "automatic_paid":
                False,
        }

        _record(result)

        return result

    authority = authority_status()

    if not authority.get(
        "ready"
    ):

        return {
            "version":
                VERSION,

            "run_id":
                run_id,

            "status":
                "BLOCKED",

            "reason":
                "COMPUTER_AUTHORITY_NOT_READY",

            "automatic_paid":
                False,
        }

    routing = route_task(
        task
    )

    with LOCK:

        # --------------------------------------------------
        # Canonical physical origin.
        # Captured ONCE for the entire plan.
        # --------------------------------------------------

        plan_cursor_origin = _cursor()

        before = snapshot(
            save_screen=True
        )

        results = []

        failed = False

        failure_index = None

        for index, raw_step in enumerate(
            plan.get(
                "steps",
                [],
            )
        ):

            step = dict(
                raw_step
            )

            action = str(
                step.get(
                    "action",
                    "",
                )
            ).strip().lower()

            started = _now()

            try:
                response = authority_execute(
                    step
                )

                ok = bool(
                    response.get(
                        "ok",
                        True,
                    )
                )

                item = {
                    "index":
                        index,

                    "action":
                        action,

                    "action_class":
                        _action_class(
                            action
                        ),

                    "ok":
                        ok,

                    "elapsed_seconds":
                        round(
                            _now()
                            - started,
                            4,
                        ),

                    "result":
                        response,
                }

            except Exception as exc:

                ok = False

                item = {
                    "index":
                        index,

                    "action":
                        action,

                    "action_class":
                        _action_class(
                            action
                        ),

                    "ok":
                        False,

                    "elapsed_seconds":
                        round(
                            _now()
                            - started,
                            4,
                        ),

                    "error":
                        f"{type(exc).__name__}: {exc}",
                }

            results.append(
                item
            )

            if not ok:

                failed = True

                failure_index = index

                break

        rollback = {
            "attempted": False,
            "verified": False,
        }

        if (
            failed
            and rollback_on_fail
        ):

            rollback = _restore_cursor(
                plan_cursor_origin
            )

        after = snapshot(
            save_screen=True
        )

        before_hash = before.get(
            "screen_sha256"
        )

        after_hash = after.get(
            "screen_sha256"
        )

        screen_changed = bool(
            before_hash
            and after_hash
            and before_hash
            != after_hash
        )

        steps_ok = bool(
            results
            and all(
                item.get("ok")
                for item in results
            )
        )

        # If execution failed, FAIL remains FAIL.
        # Successful physical rollback is recorded
        # separately; it does not turn the failed
        # operation into PASS.
        status = (
            "PASS"
            if steps_ok
            else "FAIL"
        )

        result = {
            "version":
                VERSION,

            "run_id":
                run_id,

            "status":
                status,

            "task":
                task,

            "routing":
                routing,

            "validation":
                validation,

            "plan_cursor_origin":
                plan_cursor_origin,

            "before":
                before,

            "steps":
                results,

            "failed":
                failed,

            "failure_index":
                failure_index,

            "rollback":
                rollback,

            "rollback_attempted":
                bool(
                    rollback.get(
                        "attempted"
                    )
                ),

            "rollback_verified":
                bool(
                    rollback.get(
                        "verified"
                    )
                ),

            "after":
                after,

            "screen_changed":
                screen_changed,

            "automatic_paid":
                False,

            "completed_at":
                _now(),
        }

        _record(
            {
                "run_id":
                    run_id,

                "status":
                    status,

                "failed":
                    failed,

                "failure_index":
                    failure_index,

                "rollback_attempted":
                    result[
                        "rollback_attempted"
                    ],

                "rollback_verified":
                    result[
                        "rollback_verified"
                    ],

                "screen_changed":
                    screen_changed,
            }
        )

        return result


def capability() -> dict[str, Any]:

    return {
        "version":
            VERSION,

        "capability":
            "guarded_computer_execution_loop",

        "ready":
            bool(
                authority_status().get(
                    "ready"
                )
            ),

        "automatic_paid":
            False,

        "cursor_tolerance_px":
            CURSOR_TOLERANCE_PX,

        "rollback_model":
            "canonical_plan_cursor_origin",

        "read_only_actions":
            sorted(
                READ_ONLY_ACTIONS
            ),

        "reversible_actions":
            sorted(
                REVERSIBLE_ACTIONS
            ),

        "side_effect_actions":
            sorted(
                SIDE_EFFECT_ACTIONS
            ),

        "features": [
            "plan_origin_cursor_snapshot",
            "pre_action_snapshot",
            "post_action_snapshot",
            "screen_hash_verification",
            "step_validation",
            "action_risk_classification",
            "canonical_cursor_rollback",
            "physical_rollback_verification",
            "event_telemetry",
            "intent_router_binding",
        ],
    }
