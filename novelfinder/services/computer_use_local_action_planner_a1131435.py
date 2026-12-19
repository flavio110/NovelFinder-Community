from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from novelfinder.services.computer_use_execution_loop_a1131434 import (
    dry_run,
)

from novelfinder.services.computer_use_intent_router_a1131433 import (
    route_task,
)


ROOT = derive_project_root()

VERSION = "A1.13.14.3.5"

OLLAMA_BASE = "http://127.0.0.1:11434"

MAX_STEPS = 8

AUTOMATIC_PAID = False


ALLOWED_ACTIONS = {
    "status",
    "observe",
    "list_windows",
    "find_control",
    "focus_window",
    "move",
    "click",
    "click_control",
    "type_text",
    "press",
    "hotkey",
}


ACTION_FIELDS = {
    "status": set(),

    "observe": {
        "save",
    },

    "list_windows": set(),

    "find_control": {
        "window_title",
        "title",
        "control_type",
        "automation_id",
    },

    "focus_window": {
        "title",
    },

    "move": {
        "x",
        "y",
        "duration",
    },

    "click": {
        "x",
        "y",
        "button",
        "clicks",
    },

    "click_control": {
        "window_title",
        "title",
        "control_type",
        "automation_id",
    },

    "type_text": {
        "text",
        "interval",
    },

    "press": {
        "key",
    },

    "hotkey": {
        "keys",
    },
}


SIDE_EFFECT_ACTIONS = {
    "click",
    "click_control",
    "type_text",
    "press",
    "hotkey",
}


def _normalize(
    text: str,
) -> str:
    """Normalize Portuguese input before deterministic command matching."""
    value = unicodedata.normalize(
        "NFKD",
        str(text or "").lower(),
    )
    value = "".join(
        char
        for char in value
        if not unicodedata.combining(char)
    )
    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def _http_json(
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:

    url = (
        OLLAMA_BASE
        + path
    )

    data = None

    headers = {
        "Content-Type":
            "application/json",
    }

    if payload is not None:
        data = json.dumps(
            payload
        ).encode(
            "utf-8"
        )

    request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method=(
            "POST"
            if payload is not None
            else "GET"
        ),
    )

    with urllib.request.urlopen(
        request,
        timeout=timeout,
    ) as response:

        raw = response.read()

    return json.loads(
        raw.decode(
            "utf-8",
            errors="replace",
        )
    )


def ollama_models() -> list[str]:

    try:
        result = _http_json(
            "/api/tags",
            timeout=3.0,
        )

        models = []

        for item in result.get(
            "models",
            [],
        ):
            name = item.get(
                "name"
            )

            if name:
                models.append(
                    str(name)
                )

        return models

    except Exception:
        return []


def _cognitive_role_for_task(task: str) -> str:
    """Choose an installed-router role without invoking a model."""
    intent = route_task(str(task))
    route_name = str(intent.get("route") or "").casefold()
    role = {
        "code": "code",
        "browser": "tools",
        "vision": "tools",
        "computer_use": "tools",
    }.get(route_name, "reasoning")
    normalized_task = _normalize(str(task))
    adult_language_requested = any(marker in normalized_task for marker in (
        "conteudo adulto", "texto adulto", "romance adulto", "ficcao adulta", "+18",
    ))
    return "adult_language" if role == "reasoning" and adult_language_requested else role


def select_model(
    models: list[str] | None = None,
    *,
    task: str = "",
) -> str | None:
    """Use the existing local cognitive ranking when a task is available."""
    if models is None:
        models = ollama_models()

    if not models:
        return None

    if str(task or "").strip():
        try:
            from novelfinder.services.local_cognitive_router_r2 import LocalCognitiveRouterR2
            router = LocalCognitiveRouterR2(ROOT)
            cognitive_role = _cognitive_role_for_task(str(task))
            ranked = router.score_candidates(cognitive_role)
            for candidate in ranked:
                chosen = str(candidate.get("model") or "")
                if chosen in models:
                    return chosen
        except Exception:
            # The local planner remains usable if the cognitive ranking service
            # has not been initialized or has no usable local candidate.
            pass

    preferences = (
        "qwen3",
        "qwen2.5",
        "qwen2",
        "gemma",
        "llama",
        "mistral",
    )

    lower = [
        (
            model,
            model.lower(),
        )
        for model in models
    ]

    for preference in preferences:

        candidates = [
            original
            for original, normalized
            in lower
            if preference
            in normalized
        ]

        if candidates:

            candidates.sort(
                key=lambda value: (
                    0
                    if "latest"
                    in value.lower()
                    else 1,

                    len(value),

                    value.lower(),
                )
            )

            return candidates[0]

    return models[0]


def _fastpath(
    task: str,
) -> dict[str, Any] | None:

    text = _normalize(
        task
    )

    # --------------------------------------------------
    # Read-only observation.
    # --------------------------------------------------

    if any(
        phrase in text
        for phrase in (
            "observe a tela",
            "observe tela",
            "veja a tela",
            "ver a tela",
            "captura da tela",
            "screenshot da tela",
        )
    ):

        return {
            "source":
                "deterministic_fastpath",

            "steps": [
                {
                    "action":
                        "observe",

                    "save":
                        True,
                }
            ],
        }

    if any(
        phrase in text
        for phrase in (
            "liste as janelas",
            "listar janelas",
            "janelas abertas",
            "quais janelas",
        )
    ):

        return {
            "source":
                "deterministic_fastpath",

            "steps": [
                {
                    "action":
                        "list_windows",
                }
            ],
        }

    if (
        "observe"
        in text
        and "janela"
        in text
    ):

        return {
            "source":
                "deterministic_fastpath",

            "steps": [
                {
                    "action":
                        "observe",

                    "save":
                        True,
                },
                {
                    "action":
                        "list_windows",
                },
            ],
        }

    # --------------------------------------------------
    # Simple Windows app fastpath.
    #
    # We don't launch a process here. Planner only
    # returns a plan that existing authority can inspect.
    # --------------------------------------------------

    if (
        "bloco de notas"
        in text
        or "notepad"
        in text
    ):

        if any(
            word in text
            for word in (
                "encontre",
                "ache",
                "localize",
                "verifique",
            )
        ):

            return {
                "source":
                    "deterministic_fastpath",

                "steps": [
                    {
                        "action":
                            "list_windows",
                    }
                ],
            }

    return None


def _system_prompt() -> str:

    return """
You are the local Windows action planner inside NovelFinder.

Convert the user's task into a SMALL JSON plan.

You do NOT execute anything.

Return JSON only.

Schema:
{
  "reason": "short reason",
  "steps": [
    {
      "action": "one allowed action",
      "...": "only parameters required by that action"
    }
  ]
}

Allowed actions:
status
observe
list_windows
find_control
focus_window
move
click
click_control
type_text
press
hotkey

Rules:

1. Maximum 8 steps.
2. Prefer semantic Windows controls:
   find_control / focus_window / click_control
   before coordinate click.
3. Prefer read-only observation before acting.
4. Never invent passwords, credentials or secrets.
5. Never create shell commands.
6. Never use APIs or remote services.
7. Never claim an action already happened.
8. Avoid coordinates unless the task explicitly provides them.
9. If information is missing, return observation steps instead of guessing.
10. Output valid JSON only.
""".strip()


def _ollama_plan(
    task: str,
    *,
    model: str,
) -> dict[str, Any]:

    payload = {
        "model":
            model,

        "stream":
            False,

        "think":
            False,

        "format":
            "json",

        "messages": [
            {
                "role":
                    "system",

                "content":
                    _system_prompt(),
            },
            {
                "role":
                    "user",

                "content":
                    str(task),
            },
        ],

        "options": {
            "temperature":
                0.05,

            "num_predict":
                800,
        },
    }

    started = time.time()

    response = _http_json(
        "/api/chat",
        payload=payload,
        timeout=45.0,
    )

    elapsed = round(
        time.time()
        - started,
        3,
    )

    message = response.get(
        "message",
        {},
    )

    content = str(
        message.get(
            "content",
            ""
        )
        or ""
    ).strip()

    if not content:

        # Some Ollama/model combinations can expose generated
        # reasoning separately. Thinking is disabled above, so an
        # empty final content is a real planner failure.
        raise RuntimeError(
            "OLLAMA_EMPTY_FINAL_CONTENT"
        )

    # Defensive extraction in case a model wraps JSON in prose or
    # markdown despite format=json.
    if content.startswith("```"):

        content = re.sub(
            r"^```(?:json)?\s*",
            "",
            content,
            flags=re.IGNORECASE,
        )

        content = re.sub(
            r"\s*```$",
            "",
            content,
        ).strip()

    try:
        parsed = json.loads(
            content
        )

    except json.JSONDecodeError:

        start = content.find("{")
        end = content.rfind("}")

        if (
            start >= 0
            and end > start
        ):
            parsed = json.loads(
                content[
                    start:end + 1
                ]
            )

        else:
            raise

    if not isinstance(
        parsed,
        dict,
    ):
        raise TypeError(
            "Ollama planner output must be object"
        )

    parsed[
        "_ollama_elapsed_seconds"
    ] = elapsed

    return parsed


def _sanitize_step(
    raw_step: Any,
) -> dict[str, Any] | None:

    if not isinstance(
        raw_step,
        dict,
    ):
        return None

    action = str(
        raw_step.get(
            "action",
            "",
        )
    ).strip().lower()

    if action not in ALLOWED_ACTIONS:
        return None

    allowed_fields = (
        ACTION_FIELDS[
            action
        ]
    )

    clean: dict[str, Any] = {
        "action":
            action,
    }

    for key in allowed_fields:

        if key in raw_step:
            clean[key] = raw_step[
                key
            ]

    return clean


def sanitize_plan(
    task: str,
    raw: dict[str, Any],
    *,
    source: str,
    model: str | None = None,
) -> dict[str, Any]:

    raw_steps = raw.get(
        "steps",
        [],
    )

    if not isinstance(
        raw_steps,
        list,
    ):
        raw_steps = []

    steps = []
    previous_step_fingerprint = None
    observed_fingerprints: set[str] = set()
    read_only_actions = {"status", "observe", "list_windows"}

    for raw_step in raw_steps:

        step = _sanitize_step(
            raw_step
        )

        if step is None:
            continue

        fingerprint = json.dumps(step, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        action = str(step.get("action") or "")
        if fingerprint == previous_step_fingerprint:
            continue
        if action in read_only_actions and fingerprint in observed_fingerprints:
            continue
        if action in read_only_actions:
            observed_fingerprints.add(fingerprint)
        else:
            # A state-changing action can make a later observation meaningful.
            observed_fingerprints.clear()
        steps.append(step)
        previous_step_fingerprint = fingerprint
        if len(steps) >= MAX_STEPS:
            break

    plan = {
        "version":
            VERSION,

        "task":
            task,

        "source":
            source,

        "model":
            model,

        # Explicitly default to non-authorized.
        "authorized":
            False,

        "allow_side_effects":
            False,

        "rollback_on_fail":
            True,

        "steps":
            steps,

        "planner_reason":
            str(
                raw.get(
                    "reason",
                    ""
                )
            )[:500],

        "automatic_paid":
            False,
    }

    return plan


def plan_task(
    task: str,
    *,
    prefer_fastpath: bool = True,
    allow_llm: bool = True,
) -> dict[str, Any]:

    task = str(
        task or ""
    ).strip()

    if not task:
        raise ValueError(
            "task cannot be empty"
        )

    routing = route_task(
        task
    )
    cognitive_role = _cognitive_role_for_task(task)

    fastpath = (
        _fastpath(task)
        if prefer_fastpath
        else None
    )

    model = None

    if fastpath is not None:

        plan = sanitize_plan(
            task,
            fastpath,
            source=
                "deterministic_fastpath",
        )

    elif allow_llm:

        models = ollama_models()

        model = select_model(
            models,
            task=task,
        )

        if not model:

            return {
                "version":
                    VERSION,

                "status":
                    "NO_LOCAL_MODEL",

                "task":
                    task,

                "routing":
                    routing,

                "automatic_paid":
                    False,

                "plan":
                    None,
            }

        try:
            raw = _ollama_plan(
                task,
                model=model,
            )

            plan = sanitize_plan(
                task,
                raw,
                source=
                    "ollama_local",

                model=
                    model,
            )

        except Exception as exc:

            return {
                "version":
                    VERSION,

                "status":
                    "PLANNER_ERROR",

                "task":
                    task,

                "routing":
                    routing,

                "model":
                    model,

                "error":
                    f"{type(exc).__name__}: {exc}",

                "automatic_paid":
                    False,

                "plan":
                    None,
            }

    else:

        return {
            "version":
                VERSION,

            "status":
                "NO_PLAN",

            "task":
                task,

            "routing":
                routing,

            "automatic_paid":
                False,

            "plan":
                None,
        }

    validation = dry_run(
        plan
    )

    side_effects = [
        step["action"]
        for step in plan[
            "steps"
        ]
        if step[
            "action"
        ]
        in SIDE_EFFECT_ACTIONS
    ]

    ready = bool(
        validation.get(
            "valid"
        )
    )

    return {
        "version":
            VERSION,

        "status": (
            "PLAN_READY"
            if ready
            else "PLAN_REJECTED"
        ),

        "task":
            task,

        "routing":
            routing,

        "cognitive_role":
            cognitive_role,

        "source":
            plan.get(
                "source"
            ),

        "model":
            plan.get(
                "model"
            ),

        "plan":
            plan,

        "validation":
            validation,

        "contains_side_effects":
            bool(
                side_effects
            ),

        "side_effect_actions":
            side_effects,

        "execution_authorized":
            False,

        "automatic_paid":
            False,
    }


def capability() -> dict[str, Any]:

    models = ollama_models()

    model = select_model(
        models
    )

    return {
        "version":
            VERSION,

        "capability":
            "local_action_planner",

        "ready":
            True,

        "ollama_ready":
            bool(models),

        "installed_models":
            models,

        "selected_model":
            model,

        "task_aware_model_routing": True,

        "task_specialists": {
            "reasoning": "qwen3.5:2b",
            "adult_language": "qwen3.5:2b",
            "code": "qwen3.5:2b",
            "tools": "qwen3.5:2b",
            "fallback": model,
        },

        "deterministic_fastpath":
            True,

        "llm_fallback":
            bool(model),

        "automatic_execution":
            False,

        "automatic_side_effects":
            False,

        "automatic_paid":
            False,

        "max_steps":
            MAX_STEPS,
    }
