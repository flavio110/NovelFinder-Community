
from __future__ import annotations

import time
from typing import Any


VERSION = "A1.13.14.3.9.3"

AUTOMATIC_PAID = False


from novelfinder.services.computer_use_grounded_action_loop_a1131439 import (
    ground_plan,
    prepare_task,
)

from novelfinder.services.computer_use_stale_screen_guard_a11314392 import (
    capture_grounding_state,
    validate_before_action,
)

from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
    authorize_plan,
    classify_plan,
)

from novelfinder.services.computer_use_execution_loop_a1131434 import (
    execute_plan,
    snapshot,
)


SIDE_EFFECT_ACTIONS = {
    "click",
    "click_control",
    "type_text",
    "press",
    "hotkey",
}


REVERSIBLE_ACTIONS = {
    "move",
    "focus_window",
}


def _first_grounded_coordinate(
    grounding_result: dict[str, Any],
) -> dict[str, Any] | None:

    for result in grounding_result.get(
        "grounding_results",
        [],
    ):

        step = result.get(
            "step",
            {},
        )

        if (
            isinstance(
                step.get("x"),
                (int, float),
            )
            and isinstance(
                step.get("y"),
                (int, float),
            )
        ):

            return {
                "ok":
                    True,

                "x":
                    int(
                        step["x"]
                    ),

                "y":
                    int(
                        step["y"]
                    ),

                "backend":
                    step.get(
                        "_grounding_backend",
                        result.get(
                            "backend"
                        ),
                    ),

                "confidence":
                    step.get(
                        "_grounding_confidence"
                    ),
            }

    return None


def _plan_has_side_effect(
    plan: dict[str, Any],
) -> bool:

    return any(
        str(
            step.get(
                "action",
                "",
            )
        ).lower()
        in SIDE_EFFECT_ACTIONS

        for step in plan.get(
            "steps",
            [],
        )

        if isinstance(
            step,
            dict,
        )
    )


def _plan_has_reversible(
    plan: dict[str, Any],
) -> bool:

    return any(
        str(
            step.get(
                "action",
                "",
            )
        ).lower()
        in REVERSIBLE_ACTIONS

        for step in plan.get(
            "steps",
            [],
        )

        if isinstance(
            step,
            dict,
        )
    )


def prepare_transaction(
    task: str,
    *,
    plan: dict[str, Any] | None = None,
    external_authorization: bool = False,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:

    if plan is None:

        prepared_task = prepare_task(
            task,
            prefer_fastpath=
                prefer_fastpath,
            allow_llm=
                allow_llm,
            external_authorization=
                external_authorization,
        )

        grounding = prepared_task.get(
            "grounding"
        )

        if not isinstance(
            grounding,
            dict,
        ):

            return {
                "version":
                    VERSION,

                "status":
                    prepared_task.get(
                        "status"
                    ),

                "ready":
                    False,

                "reason":
                    "GROUNDING_RESULT_MISSING",

                "prepared_task":
                    prepared_task,

                "automatic_paid":
                    False,
            }

        if not grounding.get(
            "ok"
        ):

            return {
                "version":
                    VERSION,

                "status":
                    "GROUNDING_FAILED",

                "ready":
                    False,

                "prepared_task":
                    prepared_task,

                "automatic_paid":
                    False,
            }

        grounded_plan = grounding[
            "plan"
        ]

    else:

        grounding = ground_plan(
            plan
        )

        if not grounding.get(
            "ok"
        ):

            return {
                "version":
                    VERSION,

                "status":
                    "GROUNDING_FAILED",

                "ready":
                    False,

                "grounding":
                    grounding,

                "automatic_paid":
                    False,
            }

        grounded_plan = grounding[
            "plan"
        ]

        prepared_task = None


    policy = classify_plan(
        grounded_plan
    )


    coordinate = (
        _first_grounded_coordinate(
            grounding
        )
    )


    stale_state = None


    # Stale-screen guard is mandatory for any
    # side-effect or coordinate-based reversible work.
    stale_required = bool(
        _plan_has_side_effect(
            grounded_plan
        )
        or (
            coordinate is not None
            and _plan_has_reversible(
                grounded_plan
            )
        )
    )


    if stale_required:

        if coordinate is None:

            return {
                "version":
                    VERSION,

                "status":
                    "COORDINATE_REQUIRED",

                "ready":
                    False,

                "grounding":
                    grounding,

                "policy":
                    policy,

                "automatic_paid":
                    False,
            }

        stale_state = (
            capture_grounding_state(
                {
                    "ok":
                        True,

                    "x":
                        coordinate["x"],

                    "y":
                        coordinate["y"],

                    "backend":
                        coordinate.get(
                            "backend"
                        ),
                }
            )
        )

        if not stale_state.get(
            "ok"
        ):

            return {
                "version":
                    VERSION,

                "status":
                    "STALE_STATE_CAPTURE_FAILED",

                "ready":
                    False,

                "stale_state":
                    stale_state,

                "automatic_paid":
                    False,
            }


    authorized = authorize_plan(
        grounded_plan,
        external_authorization=
            external_authorization,
    )


    return {
        "version":
            VERSION,

        "status":
            authorized.get(
                "status"
            ),

        "ready":
            authorized.get(
                "status"
            )
            in {
                "AUTO_AUTHORIZED",
                "AUTHORIZED",
                "AUTHORIZATION_REQUIRED",
            },

        "task":
            task,

        "prepared_task":
            prepared_task,

        "grounding":
            grounding,

        "grounded_plan":
            grounded_plan,

        "policy":
            policy,

        "authorization":
            authorized,

        "stale_required":
            stale_required,

        "stale_state":
            stale_state,

        "coordinate":
            coordinate,

        "automatic_paid":
            False,
    }


def execute_transaction(
    transaction: dict[str, Any],
) -> dict[str, Any]:

    if not transaction.get(
        "ready"
    ):

        return {
            "version":
                VERSION,

            "status":
                transaction.get(
                    "status",
                    "NOT_READY",
                ),

            "executed":
                False,

            "automatic_paid":
                False,
        }


    authorization = (
        transaction.get(
            "authorization",
            {},
        )
    )


    authorization_status = (
        authorization.get(
            "status"
        )
    )


    if authorization_status == (
        "AUTHORIZATION_REQUIRED"
    ):

        return {
            "version":
                VERSION,

            "status":
                "AUTHORIZATION_REQUIRED",

            "executed":
                False,

            "stale_checked":
                False,

            "automatic_paid":
                False,
        }


    if authorization_status not in {
        "AUTO_AUTHORIZED",
        "AUTHORIZED",
    }:

        return {
            "version":
                VERSION,

            "status":
                authorization_status
                or "NOT_AUTHORIZED",

            "executed":
                False,

            "automatic_paid":
                False,
        }


    stale_validation = None


    if transaction.get(
        "stale_required"
    ):

        stale_validation = (
            validate_before_action(
                transaction[
                    "stale_state"
                ]
            )
        )

        decision = (
            stale_validation.get(
                "decision"
            )
        )

        if decision == "REGROUND":

            return {
                "version":
                    VERSION,

                "status":
                    "REGROUND_REQUIRED",

                "executed":
                    False,

                "stale_checked":
                    True,

                "stale_validation":
                    stale_validation,

                "automatic_paid":
                    False,
            }


        if decision != (
            "PROCEED_TO_POLICY"
        ):

            return {
                "version":
                    VERSION,

                "status":
                    "STALE_GUARD_REJECTED",

                "executed":
                    False,

                "stale_checked":
                    True,

                "stale_validation":
                    stale_validation,

                "automatic_paid":
                    False,
            }


    before = snapshot(
        save_screen=True
    )


    started = time.time()


    execution = execute_plan(
        authorization[
            "plan"
        ]
    )


    elapsed = (
        time.time()
        - started
    )


    after = snapshot(
        save_screen=True
    )


    execution_ok = bool(
        execution.get(
            "status"
        )
        == "PASS"
    )


    return {
        "version":
            VERSION,

        "status":
            execution.get(
                "status"
        ),

        "executed":
            True,

        "execution_ok":
            execution_ok,

        "stale_checked":
            bool(
                transaction.get(
                    "stale_required"
                )
            ),

        "stale_validation":
            stale_validation,

        "before":
            before,

        "after":
            after,

        "execution":
            execution,

        "elapsed_seconds":
            round(
                elapsed,
                4,
            ),

        "rollback_attempted":
            execution.get(
                "rollback_attempted"
            ),

        "rollback_verified":
            execution.get(
                "rollback_verified"
            ),

        "automatic_paid":
            False,
    }


def run_transaction(
    task: str,
    *,
    plan: dict[str, Any] | None = None,
    external_authorization: bool = False,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:

    transaction = prepare_transaction(
        task,
        plan=plan,
        external_authorization=
            external_authorization,
        prefer_fastpath=
            prefer_fastpath,
        allow_llm=
            allow_llm,
    )

    result = execute_transaction(
        transaction
    )

    return {
        "version":
            VERSION,

        "task":
            task,

        "status":
            result.get(
                "status"
            ),

        "executed":
            result.get(
                "executed"
            ),

        "transaction":
            transaction,

        "result":
            result,

        "automatic_paid":
            False,
    }


def capability() -> dict[str, Any]:

    return {
        "version":
            VERSION,

        "capability":
            "grounded_action_transaction",

        "ready":
            True,

        "grounding":
            True,

        "stale_guard":
            True,

        "authorization_policy":
            True,

        "execution":
            True,

        "post_action_snapshot":
            True,

        "rollback_passthrough":
            True,

        "side_effect_external_authority":
            True,

        "automatic_paid":
            False,
    }
