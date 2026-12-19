
from __future__ import annotations

from typing import Any


VERSION = "A1.13.14.3.9"

AUTOMATIC_PAID = False


from novelfinder.services.computer_use_visual_grounding_a1131438 import (
    ground_target,
)

from novelfinder.services.computer_use_local_action_planner_a1131435 import (
    plan_task,
)

from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
    authorize_plan,
    classify_plan,
)

from novelfinder.services.computer_use_execution_loop_a1131434 import (
    execute_plan,
)


GROUNDABLE_ACTIONS = {
    "click",
    "move",
}


SEMANTIC_ACTIONS = {
    "click_control",
    "find_control",
    "focus_window",
}


def _extract_target(
    task: str,
    step: dict[str, Any],
) -> str | None:

    for key in (
        "target",
        "title",
        "name",
        "label",
        "control",
    ):

        value = step.get(
            key
        )

        if value:

            return str(
                value
            ).strip()

    text = str(
        task or ""
    ).strip()

    return (
        text
        if text
        else None
    )


def ground_step(
    task: str,
    step: dict[str, Any],
) -> dict[str, Any]:

    if not isinstance(
        step,
        dict,
    ):

        return {
            "ok": False,
            "reason":
                "STEP_NOT_DICT",
        }

    action = str(
        step.get(
            "action",
            "",
        )
    ).strip().lower()

    # Actions that already use semantic UI controls
    # are preserved. No visual grounding needed.
    if action in SEMANTIC_ACTIONS:

        return {
            "ok": True,
            "grounded": False,
            "backend":
                "semantic_action",
            "step":
                dict(step),
        }

    # Read-only / non-coordinate actions pass through.
    if action not in GROUNDABLE_ACTIONS:

        return {
            "ok": True,
            "grounded": False,
            "backend":
                "passthrough",
            "step":
                dict(step),
        }

    # Already grounded coordinates are accepted
    # only if both coordinates exist.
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

        result = dict(step)

        result["x"] = int(
            result["x"]
        )

        result["y"] = int(
            result["y"]
        )

        return {
            "ok": True,
            "grounded": True,
            "backend":
                "existing_coordinates",
            "step":
                result,
        }

    target = _extract_target(
        task,
        step,
    )

    if not target:

        return {
            "ok": False,
            "reason":
                "GROUNDING_TARGET_MISSING",
            "step":
                dict(step),
        }

    grounding = ground_target(
        target
    )

    if not grounding.get(
        "ok"
    ):

        return {
            "ok": False,
            "reason":
                "GROUNDING_FAILED",
            "target":
                target,
            "grounding":
                grounding,
            "step":
                dict(step),
        }

    grounded = dict(
        step
    )

    grounded[
        "x"
    ] = int(
        grounding["x"]
    )

    grounded[
        "y"
    ] = int(
        grounding["y"]
    )

    grounded[
        "_grounding_backend"
    ] = grounding.get(
        "backend"
    )

    grounded[
        "_grounding_confidence"
    ] = grounding.get(
        "confidence"
    )

    return {
        "ok": True,
        "grounded": True,
        "backend":
            grounding.get(
                "backend"
            ),
        "target":
            target,
        "grounding":
            grounding,
        "step":
            grounded,
    }


def ground_plan(
    plan: dict[str, Any],
) -> dict[str, Any]:

    if not isinstance(
        plan,
        dict,
    ):

        raise TypeError(
            "plan must be dict"
        )

    task = str(
        plan.get(
            "task",
            "",
        )
    )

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

    grounded_steps = []
    grounding_results = []

    for index, step in enumerate(
        steps
    ):

        result = ground_step(
            task,
            step,
        )

        result["index"] = index

        grounding_results.append(
            result
        )

        if not result.get(
            "ok"
        ):

            return {
                "version":
                    VERSION,
                "status":
                    "GROUNDING_FAILED",
                "ok":
                    False,
                "failed_index":
                    index,
                "grounding_results":
                    grounding_results,
                "plan":
                    None,
                "automatic_paid":
                    False,
            }

        grounded_steps.append(
            result[
                "step"
            ]
        )

    grounded_plan = dict(
        plan
    )

    grounded_plan[
        "steps"
    ] = grounded_steps

    return {
        "version":
            VERSION,
        "status":
            "GROUNDED",
        "ok":
            True,
        "grounding_results":
            grounding_results,
        "plan":
            grounded_plan,
        "automatic_paid":
            False,
    }


def prepare_task(
    task: str,
    *,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
    external_authorization: bool = False,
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
            "planner":
                planned,
            "executed":
                False,
            "automatic_paid":
                False,
        }

    grounding = ground_plan(
        planned[
            "plan"
        ]
    )

    if not grounding.get(
        "ok"
    ):

        return {
            "version":
                VERSION,
            "status":
                "GROUNDING_FAILED",
            "planner":
                planned,
            "grounding":
                grounding,
            "executed":
                False,
            "automatic_paid":
                False,
        }

    grounded_plan = grounding[
        "plan"
    ]

    policy = classify_plan(
        grounded_plan
    )

    prepared = authorize_plan(
        grounded_plan,
        external_authorization=
            external_authorization,
    )

    return {
        "version":
            VERSION,
        "status":
            prepared.get(
                "status"
            ),
        "planner":
            planned,
        "grounding":
            grounding,
        "policy":
            policy,
        "prepared":
            prepared,
        "executed":
            False,
        "automatic_paid":
            False,
    }


def execute_prepared_task(
    prepared_task: dict[str, Any],
) -> dict[str, Any]:

    prepared = prepared_task.get(
        "prepared"
    )

    if not isinstance(
        prepared,
        dict,
    ):

        return {
            "version":
                VERSION,
            "status":
                prepared_task.get(
                    "status"
                ),
            "executed":
                False,
            "reason":
                "NO_PREPARED_PLAN",
            "automatic_paid":
                False,
        }

    status = prepared.get(
        "status"
    )

    if status not in {
        "AUTO_AUTHORIZED",
        "AUTHORIZED",
    }:

        return {
            "version":
                VERSION,
            "status":
                status,
            "executed":
                False,
            "policy":
                prepared.get(
                    "policy"
                ),
            "automatic_paid":
                False,
        }

    execution = execute_plan(
        prepared[
            "plan"
        ]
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
        "execution":
            execution,
        "automatic_paid":
            False,
    }


def run_grounded_task(
    task: str,
    *,
    external_authorization: bool = False,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:

    prepared = prepare_task(
        task,
        prefer_fastpath=
            prefer_fastpath,
        allow_llm=
            allow_llm,
        external_authorization=
            external_authorization,
    )

    execution = execute_prepared_task(
        prepared
    )

    return {
        "version":
            VERSION,
        "task":
            task,
        "status":
            execution.get(
                "status"
            ),
        "executed":
            execution.get(
                "executed"
            ),
        "prepared":
            prepared,
        "execution":
            execution.get(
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
            "grounded_action_loop",
        "ready":
            True,
        "planner_bound":
            True,
        "grounding_bound":
            True,
        "policy_bound":
            True,
        "executor_bound":
            True,
        "uia_first":
            True,
        "vision_fallback":
            True,
        "side_effect_authority_preserved":
            True,
        "automatic_paid":
            False,
    }
