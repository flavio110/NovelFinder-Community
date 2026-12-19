from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import re
import urllib.request
from pathlib import Path
from typing import Any


ROOT = derive_project_root()
VERSION = "A1.13.14.3.8"
OLLAMA = "http://127.0.0.1:11434"

AUTOMATIC_PAID = False
AUTOMATIC_CLICK = False


VISION_HINTS = (
    "qwen3-vl",
    "qwen2.5-vl",
    "qwen2-vl",
    "llava",
    "minicpm-v",
    "minicpmv",
    "moondream",
    "gemma3",
    "vision",
)


def _normalize(value: str) -> str:

    value = str(
        value or ""
    ).lower().strip()

    return re.sub(
        r"\s+",
        " ",
        value,
    )


def _http(
    path: str,
    payload: dict | None = None,
    timeout: float = 8,
) -> dict:

    data = None

    if payload is not None:
        data = json.dumps(
            payload
        ).encode("utf-8")

    request = urllib.request.Request(
        OLLAMA + path,
        data=data,
        headers={
            "Content-Type":
                "application/json"
        },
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

        return json.loads(
            response.read().decode(
                "utf-8",
                errors="replace",
            )
        )


def ollama_models() -> list[str]:

    try:
        result = _http(
            "/api/tags",
            timeout=3,
        )

        return [
            str(item["name"])
            for item in result.get(
                "models",
                [],
            )
            if item.get("name")
        ]

    except Exception:
        return []


def inspect_model(
    model: str,
) -> dict[str, Any]:

    try:
        result = _http(
            "/api/show",
            {
                "model":
                    model
            },
            timeout=8,
        )

        capabilities = result.get(
            "capabilities",
            [],
        )

        if not isinstance(
            capabilities,
            list,
        ):
            capabilities = []

        return {
            "model":
                model,

            "capabilities": [
                str(x).lower()
                for x in capabilities
            ],

            "family":
                result.get(
                    "details",
                    {},
                ).get(
                    "family"
                ),

            "parameter_size":
                result.get(
                    "details",
                    {},
                ).get(
                    "parameter_size"
                ),

            "quantization":
                result.get(
                    "details",
                    {},
                ).get(
                    "quantization_level"
                ),
        }

    except Exception as exc:

        return {
            "model":
                model,

            "capabilities":
                [],

            "error":
                f"{type(exc).__name__}: {exc}",
        }


def discover_vision_models() -> dict[str, Any]:

    models = ollama_models()

    inspected = [
        inspect_model(model)
        for model in models
    ]

    vision = []

    for item in inspected:

        name = str(
            item["model"]
        ).lower()

        explicit = (
            "vision"
            in item.get(
                "capabilities",
                [],
            )
        )

        hinted = any(
            hint in name
            for hint in VISION_HINTS
        )

        if explicit or hinted:

            candidate = dict(item)

            candidate[
                "vision_explicit"
            ] = explicit

            vision.append(
                candidate
            )

    vision.sort(
        key=lambda item: (
            0
            if item.get(
                "vision_explicit"
            )
            else 1,

            0
            if "qwen"
            in item[
                "model"
            ].lower()
            else 1,

            item[
                "model"
            ].lower(),
        )
    )

    return {
        "ollama_ready":
            bool(models),

        "models":
            models,

        "inspected":
            inspected,

        "vision_models":
            vision,

        "selected_vision_model": (
            vision[0][
                "model"
            ]
            if vision
            else None
        ),
    }


def _rectangle(rect) -> dict | None:

    try:
        left = int(
            rect.left
        )

        top = int(
            rect.top
        )

        right = int(
            rect.right
        )

        bottom = int(
            rect.bottom
        )

    except Exception:
        return None

    if (
        right <= left
        or bottom <= top
    ):
        return None

    return {
        "left":
            left,

        "top":
            top,

        "right":
            right,

        "bottom":
            bottom,

        "center_x":
            int(
                (
                    left + right
                )
                / 2
            ),

        "center_y":
            int(
                (
                    top + bottom
                )
                / 2
            ),
    }


def accessible_controls(
    *,
    max_windows: int = 20,
    max_controls_per_window: int = 150,
) -> dict[str, Any]:

    from pywinauto import Desktop

    desktop = Desktop(
        backend="uia"
    )

    items = []

    window_count = 0
    control_count = 0

    for window in desktop.windows():

        if window_count >= max_windows:
            break

        try:
            title = str(
                window.window_text()
                or ""
            ).strip()

            if not title:
                continue

            rect = _rectangle(
                window.rectangle()
            )

            if not rect:
                continue

            window_count += 1

            items.append(
                {
                    "source":
                        "uia_window",

                    "window_title":
                        title,

                    "name":
                        title,

                    "control_type":
                        "Window",

                    "automation_id":
                        None,

                    "rectangle":
                        rect,
                }
            )

            local = 0

            for control in window.descendants():

                if local >= max_controls_per_window:
                    break

                try:
                    info = control.element_info

                    name = str(
                        info.name
                        or ""
                    ).strip()

                    auto_id = str(
                        info.automation_id
                        or ""
                    ).strip()

                    if not (
                        name
                        or auto_id
                    ):
                        continue

                    rect = _rectangle(
                        control.rectangle()
                    )

                    if not rect:
                        continue

                    items.append(
                        {
                            "source":
                                "uia_control",

                            "window_title":
                                title,

                            "name":
                                name,

                            "control_type":
                                str(
                                    info.control_type
                                    or ""
                                ),

                            "automation_id":
                                auto_id or None,

                            "rectangle":
                                rect,
                        }
                    )

                    local += 1
                    control_count += 1

                except Exception:
                    continue

        except Exception:
            continue

    return {
        "ok":
            True,

        "window_count":
            window_count,

        "control_count":
            control_count,

        "items":
            items,
    }


def _score(
    query: str,
    candidate: str,
) -> float:

    q = _normalize(
        query
    )

    c = _normalize(
        candidate
    )

    if not q or not c:
        return 0.0

    if q == c:
        return 1.0

    if q in c:
        return 0.92

    if c in q:
        return 0.82

    qt = set(
        q.split()
    )

    ct = set(
        c.split()
    )

    if not qt or not ct:
        return 0.0

    overlap = len(
        qt & ct
    )

    union = len(
        qt | ct
    )

    if not union:
        return 0.0

    return overlap / union


def ground_accessibility(
    target: str,
) -> dict[str, Any]:

    inventory = (
        accessible_controls()
    )

    candidates = []

    for item in inventory[
        "items"
    ]:

        score = max(
            _score(
                target,
                item.get(
                    "name",
                    "",
                ),
            ),

            _score(
                target,
                item.get(
                    "automation_id",
                    "",
                ),
            )
            * 0.95,

            _score(
                target,
                item.get(
                    "window_title",
                    "",
                ),
            )
            * 0.85,
        )

        if score <= 0:
            continue

        candidate = dict(
            item
        )

        candidate[
            "score"
        ] = round(
            score,
            4,
        )

        candidates.append(
            candidate
        )

    candidates.sort(
        key=lambda x:
            x["score"],
        reverse=True,
    )

    best = (
        candidates[0]
        if candidates
        else None
    )

    return {
        "ok":
            best is not None,

        "backend":
            "uia",

        "target":
            target,

        "best":
            best,

        "candidates":
            candidates[:20],
    }


def ground_target(
    target: str,
) -> dict[str, Any]:

    result = ground_accessibility(
        target
    )

    best = result.get(
        "best"
    )

    if (
        best
        and best.get(
            "score",
            0,
        )
        >= 0.72
        and best.get(
            "rectangle"
        )
    ):

        rect = best[
            "rectangle"
        ]

        return {
            "ok":
                True,

            "backend":
                "uia",

            "target":
                target,

            "confidence":
                best[
                    "score"
                ],

            "x":
                rect[
                    "center_x"
                ],

            "y":
                rect[
                    "center_y"
                ],

            "candidate":
                best,

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }

    return {
        "ok":
            False,

        "backend":
            None,

        "target":
            target,

        "reason":
            "SEMANTIC_GROUNDING_NOT_CONFIDENT",

        "automatic_click":
            False,

        "automatic_paid":
            False,
    }


def capability() -> dict[str, Any]:

    discovery = (
        discover_vision_models()
    )

    return {
        "version":
            VERSION,

        "capability":
            "hybrid_visual_grounding",

        "ready":
            True,

        "uia_grounding":
            True,

        "vision_model_ready":
            bool(
                discovery[
                    "selected_vision_model"
                ]
            ),

        "selected_vision_model":
            discovery[
                "selected_vision_model"
            ],

        "vision_models": [
            item[
                "model"
            ]
            for item
            in discovery[
                "vision_models"
            ]
        ],

        "automatic_click":
            False,

        "automatic_paid":
            False,
    }


# BEGIN NOVELFINDER A1.13.14.3.8.1.3 BBOX GROUNDING

import base64 as _a113143813_b64
import json as _a113143813_json
import urllib.request as _a113143813_url
from pathlib import Path as _A113143813Path

A113143813_MODEL = "qwen3-vl:2b-instruct"
A113143813_MIN_CONFIDENCE = 0.70
A113143813_NORMALIZATION = 1000.0


def _a113143813_bbox_visual_ground(image_path, target):
    """
    Visual localization only.
    Never clicks, types, moves the pointer, authorizes an action,
    or selects a paid resource.
    """
    from PIL import Image

    image_path = _A113143813Path(image_path)

    if not image_path.exists():
        return {
            "ok": False,
            "reason": "IMAGE_NOT_FOUND",
            "automatic_click": False,
            "automatic_paid": False,
        }

    with Image.open(image_path) as image:
        width = int(image.width)
        height = int(image.height)

    with image_path.open("rb") as handle:
        encoded = _a113143813_b64.b64encode(
            handle.read()
        ).decode("ascii")

    payload = {
        "model": A113143813_MODEL,
        "stream": False,
        "think": False,
        "format": "json",
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a visual GUI grounding engine. "
                    "The image coordinate space is normalized from 0 to 1000 "
                    "on BOTH axes independently. "
                    "Locate the COMPLETE rectangular border of the requested "
                    "GUI target. Return JSON only with "
                    "found,left,top,right,bottom,confidence. "
                    "Every coordinate must be between 0 and 1000. "
                    "Do not return pixel coordinates. "
                    "If the target is not visible, return found=false."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Locate the GUI target: "
                    + str(target)
                    + ". Return its bounding box."
                ),
                "images": [encoded],
            },
        ],
        "options": {
            "temperature": 0,
            "num_predict": 160,
        },
    }

    request = _a113143813_url.Request(
        "http://127.0.0.1:11434/api/chat",
        data=_a113143813_json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with _a113143813_url.urlopen(
            request,
            timeout=120,
        ) as response:
            outer = _a113143813_json.loads(
                response.read().decode("utf-8", errors="replace")
            )

        raw = _a113143813_json.loads(
            str(
                outer.get("message", {}).get("content", "")
            ).strip()
        )

    except Exception as exc:
        return {
            "ok": False,
            "backend": "qwen3_vl_bbox",
            "error": f"{type(exc).__name__}: {exc}",
            "automatic_click": False,
            "automatic_paid": False,
        }

    if not raw.get("found"):
        return {
            "ok": False,
            "backend": "qwen3_vl_bbox",
            "model": A113143813_MODEL,
            "reason": "TARGET_NOT_FOUND",
            "automatic_click": False,
            "automatic_paid": False,
        }

    try:
        left = float(raw["left"])
        top = float(raw["top"])
        right = float(raw["right"])
        bottom = float(raw["bottom"])
        confidence = float(raw.get("confidence", 0.0))
    except Exception:
        return {
            "ok": False,
            "backend": "qwen3_vl_bbox",
            "reason": "INVALID_MODEL_OUTPUT",
            "raw": raw,
            "automatic_click": False,
            "automatic_paid": False,
        }

    normalized_valid = (
        0.0 <= left <= 1000.0
        and 0.0 <= top <= 1000.0
        and 0.0 <= right <= 1000.0
        and 0.0 <= bottom <= 1000.0
        and right > left
        and bottom > top
    )

    if not normalized_valid:
        return {
            "ok": False,
            "backend": "qwen3_vl_bbox",
            "reason": "INVALID_BBOX",
            "raw": raw,
            "automatic_click": False,
            "automatic_paid": False,
        }

    pixel_left = left * width / A113143813_NORMALIZATION
    pixel_right = right * width / A113143813_NORMALIZATION
    pixel_top = top * height / A113143813_NORMALIZATION
    pixel_bottom = bottom * height / A113143813_NORMALIZATION

    center_x = int(round((pixel_left + pixel_right) / 2.0))
    center_y = int(round((pixel_top + pixel_bottom) / 2.0))

    coordinate_valid = (
        0 <= center_x < width
        and 0 <= center_y < height
    )

    confidence = max(0.0, min(confidence, 1.0))

    return {
        "ok": bool(
            coordinate_valid
            and confidence >= A113143813_MIN_CONFIDENCE
        ),
        "backend": "qwen3_vl_bbox",
        "model": A113143813_MODEL,
        "target": str(target),
        "x": center_x,
        "y": center_y,
        "bbox": {
            "left": pixel_left,
            "top": pixel_top,
            "right": pixel_right,
            "bottom": pixel_bottom,
        },
        "normalized_bbox": {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
        },
        "confidence": confidence,
        "coordinate_valid": coordinate_valid,
        "coordinate_system": "normalized_1000_bbox",
        "automatic_click": False,
        "automatic_paid": False,
    }


_a113143813_previous_capability = capability


def capability():
    result = dict(_a113143813_previous_capability())

    result["version"] = "A1.13.14.3.8.1.3"
    result["ready"] = True
    result["visual_grounding_ready"] = True
    result["vision_model_ready"] = True
    result["vision_grounding"] = True
    result["selected_vision_model"] = A113143813_MODEL
    result["vision_grounding_strategy"] = "normalized_1000_bbox"
    result["grounding_priority"] = [
        "uia",
        "qwen3_vl_bbox",
    ]

    result["automatic_click"] = False
    result["automatic_side_effects"] = False
    result["automatic_paid"] = False

    return result


_a113143813_previous_ground_target = ground_target


def ground_target(target: str):
    """
    Native accessibility first.
    Qwen3-VL bbox is fallback only.
    No GUI action is executed here.
    """

    try:
        semantic = ground_accessibility(target)
    except Exception:
        semantic = {}

    best = semantic.get("best")

    if best:
        score = float(best.get("score", 0.0))
        rectangle = best.get("rectangle")

        if score >= 0.72 and rectangle:
            return {
                "ok": True,
                "backend": "uia",
                "target": str(target),
                "confidence": score,
                "x": rectangle["center_x"],
                "y": rectangle["center_y"],
                "candidate": best,
                "automatic_click": False,
                "automatic_paid": False,
            }

    from novelfinder.services import (
        computer_use_authority_a1131432 as authority
    )

    try:
        try:
            observation = authority.observe(save=True)
        except TypeError:
            observation = authority.observe()
    except Exception as exc:
        return {
            "ok": False,
            "reason": "OBSERVE_FAILED",
            "error": f"{type(exc).__name__}: {exc}",
            "automatic_click": False,
            "automatic_paid": False,
        }

    if not isinstance(observation, dict):
        return {
            "ok": False,
            "reason": "INVALID_OBSERVATION",
            "automatic_click": False,
            "automatic_paid": False,
        }

    path = (
        observation.get("path")
        or observation.get("image_path")
        or observation.get("screenshot_path")
    )

    if not path:
        return {
            "ok": False,
            "reason": "SCREENSHOT_PATH_MISSING",
            "automatic_click": False,
            "automatic_paid": False,
        }

    return _a113143813_bbox_visual_ground(
        path,
        target,
    )

# END NOVELFINDER A1.13.14.3.8.1.3 BBOX GROUNDING


# BEGIN NOVELFINDER A1.13.14.3.9.1.1 UIA FALSE POSITIVE GUARD

_a113143911_previous_score = _score


def _score(
    query: str,
    candidate: str,
) -> float:
    """
    Stricter asymmetric semantic matcher.

    Important distinction:

      query inside candidate:
          useful strong match

      candidate inside query:
          weak evidence only

    This prevents generic fragments such as
    'visual', 'button', 'window', etc. from
    claiming a long visual target token.
    """

    q = _normalize(
        query
    )

    c = _normalize(
        candidate
    )

    if not q or not c:
        return 0.0

    if q == c:
        return 1.0

    # Full requested target appears inside UI label.
    if q in c:
        return 0.94

    # UI label is only a fragment of requested target.
    # This used to return 0.82 and created false positives.
    if c in q:

        # Very long fragment may still be useful,
        # but never strong enough to bypass vision alone.
        ratio = (
            len(c)
            / max(
                len(q),
                1,
            )
        )

        return min(
            0.68,
            0.40
            + 0.28 * ratio,
        )

    q_tokens = set(
        q.split()
    )

    c_tokens = set(
        c.split()
    )

    if not q_tokens or not c_tokens:
        return 0.0

    overlap = len(
        q_tokens
        & c_tokens
    )

    union = len(
        q_tokens
        | c_tokens
    )

    if not union:
        return 0.0

    jaccard = (
        overlap
        / union
    )

    # Token overlap alone is supporting evidence,
    # not enough to authorize coordinate grounding.
    return min(
        0.70,
        jaccard,
    )


def _a113143911_screen_size():
    try:
        import pyautogui

        size = pyautogui.size()

        return (
            int(size.width),
            int(size.height),
        )

    except Exception:
        return (
            None,
            None,
        )


def _a113143911_rectangle_valid(
    rectangle,
):
    if not isinstance(
        rectangle,
        dict,
    ):
        return False

    try:
        left = int(
            rectangle["left"]
        )

        top = int(
            rectangle["top"]
        )

        right = int(
            rectangle["right"]
        )

        bottom = int(
            rectangle["bottom"]
        )

        center_x = int(
            rectangle["center_x"]
        )

        center_y = int(
            rectangle["center_y"]
        )

    except Exception:
        return False

    if (
        right <= left
        or bottom <= top
    ):
        return False

    width, height = (
        _a113143911_screen_size()
    )

    if (
        width is None
        or height is None
    ):
        return True

    # Require the center itself to be physically on-screen.
    if not (
        0 <= center_x < width
        and 0 <= center_y < height
    ):
        return False

    # Require at least part of rectangle on-screen.
    if (
        right <= 0
        or bottom <= 0
        or left >= width
        or top >= height
    ):
        return False

    return True


_a113143911_previous_ground_accessibility = (
    ground_accessibility
)


def ground_accessibility(
    target: str,
):
    """
    Re-run accessibility ranking with strict score rules
    and physical geometry validation.
    """

    inventory = accessible_controls()

    candidates = []

    for item in inventory.get(
        "items",
        [],
    ):

        name = str(
            item.get(
                "name",
                "",
            )
            or ""
        )

        automation_id = str(
            item.get(
                "automation_id",
                "",
            )
            or ""
        )

        window_title = str(
            item.get(
                "window_title",
                "",
            )
            or ""
        )

        score = max(
            _score(
                target,
                name,
            ),

            _score(
                target,
                automation_id,
            )
            * 0.95,

            _score(
                target,
                window_title,
            )
            * 0.85,
        )

        if score <= 0:
            continue

        candidate = dict(
            item
        )

        candidate[
            "score"
        ] = round(
            float(score),
            4,
        )

        candidate[
            "geometry_valid"
        ] = (
            _a113143911_rectangle_valid(
                candidate.get(
                    "rectangle"
                )
            )
        )

        candidates.append(
            candidate
        )

    candidates.sort(
        key=lambda item: (
            bool(
                item.get(
                    "geometry_valid"
                )
            ),
            float(
                item.get(
                    "score",
                    0.0,
                )
            ),
        ),
        reverse=True,
    )

    best = None

    for candidate in candidates:

        if not candidate.get(
            "geometry_valid"
        ):
            continue

        best = candidate
        break

    return {
        "ok":
            best is not None,

        "backend":
            "uia",

        "target":
            target,

        "best":
            best,

        "candidates":
            candidates[:20],
    }


_a113143911_previous_ground_target = (
    ground_target
)


def ground_target(
    target: str,
):
    """
    Strict UIA first.

    UIA is accepted only for strong semantic evidence
    AND valid screen geometry.

    Otherwise fall back to Qwen3-VL bbox.
    """

    try:
        semantic = ground_accessibility(
            target
        )

    except Exception:
        semantic = {}

    best = semantic.get(
        "best"
    )

    if best:

        score = float(
            best.get(
                "score",
                0.0,
            )
        )

        rectangle = best.get(
            "rectangle"
        )

        geometry_valid = bool(
            best.get(
                "geometry_valid"
            )
        )

        # 0.90+ means exact/near-exact semantic match.
        if (
            score >= 0.90
            and rectangle
            and geometry_valid
        ):

            return {
                "ok":
                    True,

                "backend":
                    "uia",

                "target":
                    str(target),

                "confidence":
                    score,

                "x":
                    int(
                        rectangle[
                            "center_x"
                        ]
                    ),

                "y":
                    int(
                        rectangle[
                            "center_y"
                        ]
                    ),

                "candidate":
                    best,

                "automatic_click":
                    False,

                "automatic_paid":
                    False,
            }

    # UIA was insufficient.
    # Use the already-validated bbox visual engine.

    from novelfinder.services import (
        computer_use_authority_a1131432
        as authority
    )

    try:

        try:
            observation = (
                authority.observe(
                    save=True
                )
            )

        except TypeError:
            observation = (
                authority.observe()
            )

    except Exception as exc:

        return {
            "ok":
                False,

            "backend":
                None,

            "reason":
                "OBSERVE_FAILED",

            "error":
                (
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }

    if not isinstance(
        observation,
        dict,
    ):

        return {
            "ok":
                False,

            "backend":
                None,

            "reason":
                "INVALID_OBSERVATION",

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }

    path = (
        observation.get(
            "path"
        )
        or observation.get(
            "image_path"
        )
        or observation.get(
            "screenshot_path"
        )
    )

    if not path:

        return {
            "ok":
                False,

            "backend":
                None,

            "reason":
                "SCREENSHOT_PATH_MISSING",

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }

    return (
        _a113143813_bbox_visual_ground(
            path,
            target,
        )
    )


_a113143911_previous_capability = (
    capability
)


def capability():

    result = dict(
        _a113143911_previous_capability()
    )

    result[
        "version"
    ] = "A1.13.14.3.9.1.1"

    result[
        "uia_semantic_threshold"
    ] = 0.90

    result[
        "uia_screen_geometry_guard"
    ] = True

    result[
        "uia_fragment_false_positive_guard"
    ] = True

    result[
        "grounding_priority"
    ] = [
        "strict_uia",
        "qwen3_vl_bbox",
    ]

    result[
        "automatic_click"
    ] = False

    result[
        "automatic_side_effects"
    ] = False

    result[
        "automatic_paid"
    ] = False

    return result

# END NOVELFINDER A1.13.14.3.9.1.1 UIA FALSE POSITIVE GUARD


# BEGIN NOVELFINDER A1.13.14.3.9.4.2 VISUAL CONSENSUS

import math as _a113143942_math
import statistics as _a113143942_statistics


A113143942_MAX_SAMPLES = 3
A113143942_REQUIRED_VALID = 2
A113143942_MAX_PAIR_DISTANCE = 140.0


def _a113143942_distance(a, b):

    return _a113143942_math.sqrt(
        (
            float(a["x"])
            - float(b["x"])
        ) ** 2
        +
        (
            float(a["y"])
            - float(b["y"])
        ) ** 2
    )


def _a113143942_visual_consensus(
    image_path,
    target,
):
    """
    Run several independent Qwen3-VL grounding samples
    over the SAME screenshot.

    No mouse/keyboard action occurs here.
    """

    samples = []

    for sample_index in range(
        A113143942_MAX_SAMPLES
    ):

        result = (
            _a113143813_bbox_visual_ground(
                image_path,
                target,
            )
        )

        result = dict(
            result
        )

        result[
            "sample_index"
        ] = (
            sample_index
            + 1
        )

        samples.append(
            result
        )

        valid = [
            item
            for item in samples
            if (
                item.get("ok") is True
                and isinstance(
                    item.get("x"),
                    (int, float),
                )
                and isinstance(
                    item.get("y"),
                    (int, float),
                )
            )
        ]

        # As soon as two valid results agree spatially,
        # further inference is unnecessary.
        if len(valid) >= 2:

            best_pair = None
            best_distance = None

            for i in range(len(valid)):

                for j in range(
                    i + 1,
                    len(valid),
                ):

                    distance = (
                        _a113143942_distance(
                            valid[i],
                            valid[j],
                        )
                    )

                    if (
                        best_distance is None
                        or distance
                        < best_distance
                    ):

                        best_distance = distance

                        best_pair = (
                            valid[i],
                            valid[j],
                        )

            if (
                best_pair is not None
                and best_distance
                <= A113143942_MAX_PAIR_DISTANCE
            ):

                pair = list(
                    best_pair
                )

                center_x = int(
                    round(
                        _a113143942_statistics.median(
                            [
                                item["x"]
                                for item
                                in pair
                            ]
                        )
                    )
                )

                center_y = int(
                    round(
                        _a113143942_statistics.median(
                            [
                                item["y"]
                                for item
                                in pair
                            ]
                        )
                    )
                )

                confidence = float(
                    _a113143942_statistics.median(
                        [
                            float(
                                item.get(
                                    "confidence",
                                    0.0,
                                )
                            )
                            for item
                            in pair
                        ]
                    )
                )

                return {
                    "ok":
                        True,

                    "backend":
                        "qwen3_vl_bbox",

                    "model":
                        A113143813_MODEL,

                    "target":
                        str(target),

                    "x":
                        center_x,

                    "y":
                        center_y,

                    "confidence":
                        confidence,

                    "coordinate_valid":
                        True,

                    "coordinate_system":
                        "normalized_1000_bbox_consensus",

                    "vision_samples":
                        samples,

                    "valid_sample_count":
                        len(valid),

                    "consensus_pair_distance":
                        float(
                            best_distance
                        ),

                    "consensus_required":
                        A113143942_REQUIRED_VALID,

                    "automatic_click":
                        False,

                    "automatic_paid":
                        False,
                }


    valid = [
        item
        for item in samples
        if item.get("ok") is True
    ]


    return {
        "ok":
            False,

        "backend":
            "qwen3_vl_bbox",

        "model":
            A113143813_MODEL,

        "target":
            str(target),

        "reason":
            "VISION_CONSENSUS_NOT_REACHED",

        "vision_samples":
            samples,

        "valid_sample_count":
            len(valid),

        "required_valid":
            A113143942_REQUIRED_VALID,

        "max_pair_distance":
            A113143942_MAX_PAIR_DISTANCE,

        "automatic_click":
            False,

        "automatic_paid":
            False,
    }


_a113143942_previous_ground_target = (
    ground_target
)


def ground_target(target: str):

    # ------------------------------------------------------
    # Layer 1:
    # strict UIA remains first.
    # ------------------------------------------------------

    try:

        semantic = ground_accessibility(
            target
        )

    except Exception:

        semantic = {}


    best = semantic.get(
        "best"
    )


    if best:

        score = float(
            best.get(
                "score",
                0.0,
            )
        )

        rectangle = best.get(
            "rectangle"
        )

        geometry_valid = bool(
            best.get(
                "geometry_valid"
            )
        )

        if (
            score >= 0.90
            and rectangle
            and geometry_valid
        ):

            return {
                "ok":
                    True,

                "backend":
                    "uia",

                "target":
                    str(target),

                "confidence":
                    score,

                "x":
                    int(
                        rectangle[
                            "center_x"
                        ]
                    ),

                "y":
                    int(
                        rectangle[
                            "center_y"
                        ]
                    ),

                "candidate":
                    best,

                "vision_samples":
                    0,

                "automatic_click":
                    False,

                "automatic_paid":
                    False,
            }


    # ------------------------------------------------------
    # Layer 2:
    # capture ONCE, then vision consensus on same pixels.
    # ------------------------------------------------------

    from novelfinder.services import (
        computer_use_authority_a1131432
        as authority
    )


    try:

        try:

            observation = (
                authority.observe(
                    save=True
                )
            )

        except TypeError:

            observation = (
                authority.observe()
            )


    except Exception as exc:

        return {
            "ok":
                False,

            "backend":
                None,

            "reason":
                "OBSERVE_FAILED",

            "error":
                (
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }


    if not isinstance(
        observation,
        dict,
    ):

        return {
            "ok":
                False,

            "reason":
                "INVALID_OBSERVATION",

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }


    image_path = (
        observation.get("path")
        or observation.get(
            "image_path"
        )
        or observation.get(
            "screenshot_path"
        )
    )


    if not image_path:

        return {
            "ok":
                False,

            "reason":
                "SCREENSHOT_PATH_MISSING",

            "automatic_click":
                False,

            "automatic_paid":
                False,
        }


    return (
        _a113143942_visual_consensus(
            image_path,
            target,
        )
    )


_a113143942_previous_capability = (
    capability
)


def capability():

    result = dict(
        _a113143942_previous_capability()
    )

    result[
        "version"
    ] = "A1.13.14.3.9.4.2"

    result[
        "vision_consensus"
    ] = True

    result[
        "vision_consensus_max_samples"
    ] = (
        A113143942_MAX_SAMPLES
    )

    result[
        "vision_consensus_required_valid"
    ] = (
        A113143942_REQUIRED_VALID
    )

    result[
        "vision_consensus_max_pair_distance"
    ] = (
        A113143942_MAX_PAIR_DISTANCE
    )

    result[
        "single_screenshot_consensus"
    ] = True

    result[
        "grounding_priority"
    ] = [
        "strict_uia",
        "qwen3_vl_bbox_consensus",
    ]

    result[
        "automatic_click"
    ] = False

    result[
        "automatic_side_effects"
    ] = False

    result[
        "automatic_paid"
    ] = False

    return result

# END NOVELFINDER A1.13.14.3.9.4.2 VISUAL CONSENSUS

