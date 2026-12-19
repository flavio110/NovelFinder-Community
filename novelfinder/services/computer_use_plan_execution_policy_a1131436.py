from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import time
from pathlib import Path
from typing import Any

from novelfinder.services.computer_use_local_action_planner_a1131435 import (
    plan_task,
)

from novelfinder.services.computer_use_execution_loop_a1131434 import (
    dry_run,
    execute_plan,
)


ROOT = derive_project_root()

VERSION = "A1.13.14.3.6"

AUTOMATIC_PAID = False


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


def classify_plan(
    plan: dict[str, Any],
) -> dict[str, Any]:

    validation = dry_run(
        plan
    )

    steps = plan.get(
        "steps",
        [],
    )

    actions = [
        str(
            step.get(
                "action",
                "",
            )
        ).lower()
        for step in steps
        if isinstance(
            step,
            dict,
        )
    ]

    side_effects = [
        action
        for action in actions
        if action
        in SIDE_EFFECT_ACTIONS
    ]

    reversible = [
        action
        for action in actions
        if action
        in REVERSIBLE_ACTIONS
    ]

    read_only = [
        action
        for action in actions
        if action
        in READ_ONLY_ACTIONS
    ]

    if side_effects:

        risk_class = (
            "SIDE_EFFECT"
        )

        automatic_allowed = False

        authorization_required = True

    elif reversible:

        risk_class = (
            "REVERSIBLE"
        )

        automatic_allowed = True

        authorization_required = False

    else:

        risk_class = (
            "READ_ONLY"
        )

        automatic_allowed = True

        authorization_required = False

    return {
        "version":
            VERSION,

        "valid":
            bool(
                validation.get(
                    "valid"
                )
            ),

        "risk_class":
            risk_class,

        "actions":
            actions,

        "read_only_actions":
            read_only,

        "reversible_actions":
            reversible,

        "side_effect_actions":
            side_effects,

        "automatic_allowed":
            automatic_allowed,

        "authorization_required":
            authorization_required,

        "automatic_paid":
            False,

        "validation":
            validation,
    }


def authorize_plan(
    plan: dict[str, Any],
    *,
    external_authorization: bool = False,
) -> dict[str, Any]:

    policy = classify_plan(
        plan
    )

    prepared = dict(
        plan
    )

    # Planner output never counts as external authority.
    prepared[
        "authorized"
    ] = False

    prepared[
        "allow_side_effects"
    ] = False

    prepared[
        "rollback_on_fail"
    ] = True

    if not policy[
        "valid"
    ]:

        return {
            "status":
                "REJECTED",

            "reason":
                "INVALID_PLAN",

            "policy":
                policy,

            "plan":
                prepared,

            "automatic_paid":
                False,
        }

    if policy[
        "authorization_required"
    ]:

        if not external_authorization:

            return {
                "status":
                    "AUTHORIZATION_REQUIRED",

                "reason":
                    "SIDE_EFFECT_ACTION",

                "policy":
                    policy,

                "plan":
                    prepared,

                "automatic_paid":
                    False,
            }

        # Only external/caller authority may set these.
        prepared[
            "authorized"
        ] = True

        prepared[
            "allow_side_effects"
        ] = True

        return {
            "status":
                "AUTHORIZED",

            "policy":
                policy,

            "plan":
                prepared,

            "automatic_paid":
                False,
        }

    # Read-only and reversible local work.
    prepared[
        "authorized"
    ] = True

    prepared[
        "allow_side_effects"
    ] = False

    return {
        "status":
            "AUTO_AUTHORIZED",

        "policy":
            policy,

        "plan":
            prepared,

        "automatic_paid":
            False,
    }


def execute_prepared(
    prepared: dict[str, Any],
) -> dict[str, Any]:

    status = prepared.get(
        "status"
    )

    if status not in {
        "AUTO_AUTHORIZED",
        "AUTHORIZED",
    }:

        return {
            "status":
                status,

            "executed":
                False,

            "reason":
                prepared.get(
                    "reason"
                ),

            "policy":
                prepared.get(
                    "policy"
                ),

            "automatic_paid":
                False,
        }

    result = execute_plan(
        prepared[
            "plan"
        ]
    )

    return {
        "status":
            result.get(
                "status"
            ),

        "executed":
            True,

        "policy":
            prepared.get(
                "policy"
            ),

        "execution":
            result,

        "automatic_paid":
            False,
    }


def plan_and_execute(
    task: str,
    *,
    external_authorization: bool = False,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:

    planned = plan_task(
        task,
        prefer_fastpath=
            prefer_fastpath,
        allow_llm=
            allow_llm,
    )

    if planned.get(
        "status"
    ) != "PLAN_READY":

        return {
            "version":
                VERSION,

            "status":
                planned.get(
                    "status"
                ),

            "executed":
                False,

            "planner":
                planned,

            "automatic_paid":
                False,
        }

    plan = planned[
        "plan"
    ]

    prepared = authorize_plan(
        plan,
        external_authorization=
            external_authorization,
    )

    executed = execute_prepared(
        prepared
    )

    return {
        "version":
            VERSION,

        "status":
            executed.get(
                "status"
            ),

        "executed":
            executed.get(
                "executed"
            ),

        "planner":
            planned,

        "prepared":
            prepared,

        "execution":
            executed.get(
                "execution"
            ),

        "automatic_paid":
            False,
    }


def capability() -> dict[str, Any]:

    return {
        "version":
            VERSION,

        "capability":
            "computer_use_plan_execution_policy",

        "ready":
            True,

        "read_only_auto":
            True,

        "reversible_auto":
            True,

        "side_effect_requires_external_authorization":
            True,

        "planner_self_authorization":
            False,

        "automatic_paid":
            False,
    }
