from __future__ import annotations
from novelfinder.core.config import derive_project_root

import hashlib
import json
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from novelfinder.services.computer_use_local_action_planner_a1131435 import (
    ollama_models,
    select_model,
)

from novelfinder.services.computer_use_plan_execution_policy_a1131436 import (
    plan_and_execute,
)

from novelfinder.services.computer_use_execution_loop_a1131434 import (
    snapshot,
)


ROOT = derive_project_root()

VERSION = "A1.13.14.3.7"

OLLAMA_BASE = "http://127.0.0.1:11434"

AUTOMATIC_PAID = False

DEFAULT_MAX_ROUNDS = 4
ABSOLUTE_MAX_ROUNDS = 8


def _runtime_root() -> Path:
    path = (
        ROOT
        / "data"
        / "runtime"
        / "computer_use_a1131437"
    )

    path.mkdir(
        parents=True,
        exist_ok=True,
    )

    return path


def _events_path() -> Path:
    return _runtime_root() / "events.jsonl"


def _record(
    event: dict[str, Any],
) -> None:

    payload = dict(event)

    payload.setdefault(
        "timestamp",
        time.time(),
    )

    payload.setdefault(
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
                    payload,
                    ensure_ascii=False,
                    default=str,
                )
                + "\n"
            )

    except Exception:
        pass


def _http_json(
    path: str,
    payload: dict[str, Any],
    timeout: float = 45.0,
) -> dict[str, Any]:

    data = json.dumps(
        payload
    ).encode(
        "utf-8"
    )

    request = urllib.request.Request(
        OLLAMA_BASE + path,
        data=data,
        headers={
            "Content-Type":
                "application/json",
        },
        method="POST",
    )

    with urllib.request.urlopen(
        request,
        timeout=timeout,
    ) as response:

        return json.loads(
            response.read().decode(
                "utf-8",
                errors="replace",
            )
        )


def _screen_fingerprint(
    snap: dict[str, Any],
) -> str:

    payload = {
        "screen_sha256":
            snap.get(
                "screen_sha256"
            ),

        "window_count":
            snap.get(
                "windows",
                {},
            ).get(
                "count"
            ),

        "titles":
            snap.get(
                "windows",
                {},
            ).get(
                "titles",
                [],
            )[:30],
    }

    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
    ).encode(
        "utf-8"
    )

    return hashlib.sha256(
        raw
    ).hexdigest()


def evaluate_goal(
    task: str,
    *,
    before: dict[str, Any],
    after: dict[str, Any],
    execution_status: str,
    round_number: int,
) -> dict[str, Any]:

    models = ollama_models()
    model = select_model(models)

    if not model:

        return {
            "done": False,
            "confidence": 0.0,
            "reason":
                "NO_LOCAL_EVALUATOR_MODEL",
            "model": None,
        }

    before_titles = (
        before.get(
            "windows",
            {},
        ).get(
            "titles",
            [],
        )[:30]
    )

    after_titles = (
        after.get(
            "windows",
            {},
        ).get(
            "titles",
            [],
        )[:30]
    )

    prompt = {
        "task":
            task,

        "round":
            round_number,

        "execution_status":
            execution_status,

        "before": {
            "screen_sha256":
                before.get(
                    "screen_sha256"
                ),

            "window_titles":
                before_titles,
        },

        "after": {
            "screen_sha256":
                after.get(
                    "screen_sha256"
                ),

            "window_titles":
                after_titles,
        },
    }

    response = _http_json(
        "/api/chat",
        {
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
                        (
                            "You evaluate whether a Windows "
                            "computer task is complete. "
                            "Return JSON only with: "
                            '{"done":true_or_false,'
                            '"confidence":0_to_1,'
                            '"reason":"short reason"}. '
                            "Do not invent evidence. "
                            "If evidence is insufficient, done=false."
                        ),
                },
                {
                    "role":
                        "user",

                    "content":
                        json.dumps(
                            prompt,
                            ensure_ascii=False,
                        ),
                },
            ],

            "options": {
                "temperature":
                    0,

                "num_predict":
                    250,
            },
        },
        timeout=45.0,
    )

    content = str(
        response.get(
            "message",
            {},
        ).get(
            "content",
            "",
        )
        or ""
    ).strip()

    parsed = json.loads(
        content
    )

    confidence = float(
        parsed.get(
            "confidence",
            0.0,
        )
    )

    confidence = max(
        0.0,
        min(
            confidence,
            1.0,
        ),
    )

    return {
        "done":
            bool(
                parsed.get(
                    "done"
                )
            ),

        "confidence":
            confidence,

        "reason":
            str(
                parsed.get(
                    "reason",
                    ""
                )
            )[:500],

        "model":
            model,
    }


def run_closed_loop(
    task: str,
    *,
    external_authorization: bool = False,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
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

    max_rounds = max(
        1,
        min(
            int(max_rounds),
            ABSOLUTE_MAX_ROUNDS,
        ),
    )

    run_id = uuid.uuid4().hex

    rounds: list[dict[str, Any]] = []

    initial_snapshot = snapshot(
        save_screen=True
    )

    previous_snapshot = initial_snapshot

    previous_fingerprint = (
        _screen_fingerprint(
            initial_snapshot
        )
    )

    repeated_state_count = 0

    final_status = "MAX_ROUNDS"

    for round_number in range(
        1,
        max_rounds + 1,
    ):

        execution = plan_and_execute(
            task,
            external_authorization=
                external_authorization,
            prefer_fastpath=
                prefer_fastpath,
            allow_llm=
                allow_llm,
        )

        status = str(
            execution.get(
                "status",
                "",
            )
        )

        if status == "AUTHORIZATION_REQUIRED":

            final_status = (
                "AUTHORIZATION_REQUIRED"
            )

            rounds.append(
                {
                    "round":
                        round_number,

                    "execution":
                        execution,

                    "evaluation":
                        None,
                }
            )

            break

        if not execution.get(
            "executed"
        ):

            final_status = (
                status
                or "NOT_EXECUTED"
            )

            rounds.append(
                {
                    "round":
                        round_number,

                    "execution":
                        execution,

                    "evaluation":
                        None,
                }
            )

            break

        after_snapshot = snapshot(
            save_screen=True
        )

        fingerprint = (
            _screen_fingerprint(
                after_snapshot
            )
        )

        if (
            fingerprint
            == previous_fingerprint
        ):

            repeated_state_count += 1

        else:

            repeated_state_count = 0

        evaluation = evaluate_goal(
            task,
            before=
                previous_snapshot,
            after=
                after_snapshot,
            execution_status=
                status,
            round_number=
                round_number,
        )

        round_result = {
            "round":
                round_number,

            "execution":
                execution,

            "evaluation":
                evaluation,

            "state_changed":
                fingerprint
                != previous_fingerprint,

            "repeated_state_count":
                repeated_state_count,
        }

        rounds.append(
            round_result
        )

        _record(
            {
                "run_id":
                    run_id,

                "round":
                    round_number,

                "execution_status":
                    status,

                "goal_done":
                    evaluation.get(
                        "done"
                    ),

                "confidence":
                    evaluation.get(
                        "confidence"
                    ),

                "state_changed":
                    round_result[
                        "state_changed"
                    ],
            }
        )

        if (
            evaluation.get(
                "done"
            )

            and float(
                evaluation.get(
                    "confidence",
                    0.0,
                )
            )
            >= 0.70
        ):

            final_status = "SUCCESS"
            break

        # Avoid infinite no-progress loops.
        if repeated_state_count >= 2:

            final_status = (
                "STALLED_NO_STATE_CHANGE"
            )

            break

        previous_snapshot = (
            after_snapshot
        )

        previous_fingerprint = (
            fingerprint
        )

        # Force a new Qwen plan after first round.
        prefer_fastpath = False

    result = {
        "version":
            VERSION,

        "run_id":
            run_id,

        "task":
            task,

        "status":
            final_status,

        "round_count":
            len(rounds),

        "max_rounds":
            max_rounds,

        "external_authorization":
            bool(
                external_authorization
            ),

        "rounds":
            rounds,

        "automatic_paid":
            False,
    }

    _record(
        {
            "run_id":
                run_id,

            "task":
                task,

            "status":
                final_status,

            "round_count":
                len(rounds),
        }
    )

    return result


def capability() -> dict[str, Any]:

    models = ollama_models()

    return {
        "version":
            VERSION,

        "capability":
            "closed_loop_computer_agent",

        "ready":
            bool(
                models
            ),

        "local_evaluator":
            bool(
                models
            ),

        "selected_model":
            select_model(
                models
            ),

        "max_rounds":
            ABSOLUTE_MAX_ROUNDS,

        "side_effect_authority_preserved":
            True,

        "stagnation_detection":
            True,

        "goal_evaluation":
            True,

        "automatic_paid":
            False,
    }
