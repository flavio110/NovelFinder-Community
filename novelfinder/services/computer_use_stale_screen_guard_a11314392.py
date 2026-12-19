
from __future__ import annotations

import hashlib
import math
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageChops, ImageStat


VERSION = "A1.13.14.3.9.2"

AUTOMATIC_CLICK = False
AUTOMATIC_SIDE_EFFECTS = False
AUTOMATIC_PAID = False


def _observe():
    from novelfinder.services import (
        computer_use_authority_a1131432
        as authority
    )

    try:
        try:
            result = authority.observe(
                save=True
            )
        except TypeError:
            result = authority.observe()

    except Exception as exc:
        return {
            "ok": False,
            "reason": "OBSERVE_FAILED",
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }

    if not isinstance(
        result,
        dict,
    ):
        return {
            "ok": False,
            "reason": "INVALID_OBSERVATION",
        }

    path = (
        result.get("path")
        or result.get("image_path")
        or result.get("screenshot_path")
    )

    if not path:
        return {
            "ok": False,
            "reason": "SCREENSHOT_PATH_MISSING",
            "observation": result,
        }

    path = Path(path)

    if not path.exists():
        return {
            "ok": False,
            "reason": "SCREENSHOT_FILE_MISSING",
            "path": str(path),
        }

    return {
        "ok": True,
        "path": str(path),
        "observation": result,
    }


def _clamp(
    value: int,
    low: int,
    high: int,
) -> int:
    return max(
        low,
        min(
            value,
            high,
        ),
    )


def _crop_box(
    image_width: int,
    image_height: int,
    x: int,
    y: int,
    radius: int = 110,
) -> Tuple[int, int, int, int]:

    left = _clamp(
        int(x) - radius,
        0,
        image_width,
    )

    top = _clamp(
        int(y) - radius,
        0,
        image_height,
    )

    right = _clamp(
        int(x) + radius,
        0,
        image_width,
    )

    bottom = _clamp(
        int(y) + radius,
        0,
        image_height,
    )

    if right <= left:
        right = min(
            image_width,
            left + 1,
        )

    if bottom <= top:
        bottom = min(
            image_height,
            top + 1,
        )

    return (
        left,
        top,
        right,
        bottom,
    )


def _perceptual_signature(
    image: Image.Image,
) -> str:
    """
    Small perceptual signature.

    Deliberately ignores tiny pixel-level noise better
    than a raw screenshot SHA.
    """

    small = (
        image
        .convert("L")
        .resize((16, 16))
    )

    pixels = list(
        small.getdata()
    )

    mean = (
        sum(pixels)
        / max(
            len(pixels),
            1,
        )
    )

    bits = [
        "1" if px >= mean else "0"
        for px in pixels
    ]

    value = int(
        "".join(bits),
        2,
    )

    return f"{value:064x}"


def _hamming_hex(
    a: str,
    b: str,
) -> int:

    if not a or not b:
        return 256

    try:
        va = int(a, 16)
        vb = int(b, 16)

    except Exception:
        return 256

    return (
        va ^ vb
    ).bit_count()


def fingerprint(
    image_path: str,
    x: int,
    y: int,
    radius: int = 110,
) -> Dict[str, Any]:

    path = Path(
        image_path
    )

    with Image.open(path) as image:

        image = image.convert(
            "RGB"
        )

        width, height = image.size

        box = _crop_box(
            width,
            height,
            int(x),
            int(y),
            radius,
        )

        region = image.crop(
            box
        )

        signature = (
            _perceptual_signature(
                region
            )
        )

        # Raw region hash retained only for diagnostics.
        raw_sha = hashlib.sha256(
            region.tobytes()
        ).hexdigest()

        return {
            "ok": True,
            "image_path": str(path),
            "screen_width": width,
            "screen_height": height,
            "x": int(x),
            "y": int(y),
            "radius": int(radius),
            "box": {
                "left": box[0],
                "top": box[1],
                "right": box[2],
                "bottom": box[3],
            },
            "perceptual_signature": signature,
            "raw_region_sha256": raw_sha,
        }


def compare_fingerprints(
    before: Dict[str, Any],
    after: Dict[str, Any],
    max_hamming: int = 28,
) -> Dict[str, Any]:

    if not before.get("ok"):
        return {
            "ok": False,
            "reason": "BEFORE_INVALID",
        }

    if not after.get("ok"):
        return {
            "ok": False,
            "reason": "AFTER_INVALID",
        }

    geometry_same = bool(
        before.get("screen_width")
        == after.get("screen_width")
        and before.get("screen_height")
        == after.get("screen_height")
    )

    distance = _hamming_hex(
        str(
            before.get(
                "perceptual_signature",
                "",
            )
        ),
        str(
            after.get(
                "perceptual_signature",
                "",
            )
        ),
    )

    unchanged = bool(
        geometry_same
        and distance <= max_hamming
    )

    return {
        "ok": True,
        "geometry_same": geometry_same,
        "hamming_distance": distance,
        "max_hamming": max_hamming,
        "unchanged": unchanged,
        "stale": not unchanged,
    }


def capture_grounding_state(
    grounding: Dict[str, Any],
    radius: int = 110,
) -> Dict[str, Any]:

    if not grounding.get("ok"):
        return {
            "ok": False,
            "reason": "GROUNDING_INVALID",
        }

    if grounding.get("x") is None:
        return {
            "ok": False,
            "reason": "GROUNDING_X_MISSING",
        }

    if grounding.get("y") is None:
        return {
            "ok": False,
            "reason": "GROUNDING_Y_MISSING",
        }

    observation = _observe()

    if not observation.get("ok"):
        return observation

    fp = fingerprint(
        observation["path"],
        int(grounding["x"]),
        int(grounding["y"]),
        radius=radius,
    )

    return {
        "ok": True,
        "grounding": dict(
            grounding
        ),
        "observation": observation,
        "fingerprint": fp,
        "captured_at": time.time(),
        "automatic_click": False,
        "automatic_side_effects": False,
        "automatic_paid": False,
    }


def validate_before_action(
    state: Dict[str, Any],
    max_hamming: int = 28,
) -> Dict[str, Any]:
    """
    Mandatory immediate re-observation before a GUI side effect.

    This function NEVER performs the side effect.
    """

    if not state.get("ok"):
        return {
            "ok": False,
            "decision": "REJECT",
            "reason": "STATE_INVALID",
        }

    before = state.get(
        "fingerprint"
    )

    grounding = state.get(
        "grounding",
        {},
    )

    observation = _observe()

    if not observation.get("ok"):
        return {
            "ok": False,
            "decision": "REJECT",
            "reason": "REOBSERVE_FAILED",
            "observation": observation,
        }

    after = fingerprint(
        observation["path"],
        int(grounding["x"]),
        int(grounding["y"]),
        radius=int(
            before.get(
                "radius",
                110,
            )
        ),
    )

    comparison = compare_fingerprints(
        before,
        after,
        max_hamming=max_hamming,
    )

    if not comparison.get(
        "ok"
    ):
        return {
            "ok": False,
            "decision": "REJECT",
            "comparison": comparison,
        }

    if comparison.get(
        "stale"
    ):
        return {
            "ok": True,
            "decision": "REGROUND",
            "safe_to_execute": False,
            "comparison": comparison,
            "new_observation": observation,
            "automatic_click": False,
            "automatic_side_effects": False,
            "automatic_paid": False,
        }

    return {
        "ok": True,
        "decision": "PROCEED_TO_POLICY",
        "safe_to_execute": False,
        "comparison": comparison,
        "new_observation": observation,
        "automatic_click": False,
        "automatic_side_effects": False,
        "automatic_paid": False,
    }


def capability() -> Dict[str, Any]:

    return {
        "version": VERSION,
        "ready": True,
        "local_region_fingerprint": True,
        "perceptual_hash": True,
        "screen_geometry_guard": True,
        "mandatory_reobserve_before_side_effect": True,
        "stale_decision": "REGROUND",
        "unchanged_decision": "PROCEED_TO_POLICY",
        "automatic_click": False,
        "automatic_side_effects": False,
        "automatic_paid": False,
    }
