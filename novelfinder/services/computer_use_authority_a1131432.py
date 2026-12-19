from __future__ import annotations
from novelfinder.core.config import derive_project_root

import json
import threading
import time
from pathlib import Path
from typing import Any

ROOT = derive_project_root()

VERSION = "A1.13.14.3.2"

LOCK = threading.RLock()

# UI Automation is preferred over coordinate-based interaction.
BACKEND_PRIORITY = (
    "uiautomation",
    "pywinauto",
    "vision",
    "pyautogui",
)

# Actions that can execute immediately through this local authority.
SUPPORTED_ACTIONS = {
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

# This bridge is not allowed to silently turn a free/local request
# into a paid remote request.
AUTOMATIC_PAID = False


def _now() -> float:
    return time.time()


def _event_path() -> Path:
    path = (
        ROOT
        / "data"
        / "runtime"
        / "computer_use_a1131432"
        / "events.jsonl"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _record(event: dict[str, Any]) -> None:
    payload = dict(event)
    payload.setdefault("timestamp", _now())
    payload.setdefault("version", VERSION)

    try:
        with _event_path().open(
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


def _dependencies() -> dict[str, bool]:
    result: dict[str, bool] = {}

    for name in (
        "mss",
        "PIL",
        "pyautogui",
        "pywinauto",
        "uiautomation",
    ):
        try:
            __import__(name)
            result[name] = True
        except Exception:
            result[name] = False

    return result


def status() -> dict[str, Any]:
    deps = _dependencies()

    ready = bool(
        (deps["mss"] or deps["PIL"])
        and deps["pyautogui"]
        and deps["pywinauto"]
        and deps["uiautomation"]
    )

    return {
        "version": VERSION,
        "ready": ready,
        "automatic_paid": AUTOMATIC_PAID,
        "backend_priority": list(BACKEND_PRIORITY),
        "supported_actions": sorted(SUPPORTED_ACTIONS),
        "dependencies": deps,
    }


def observe(
    *,
    save: bool = False,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "action": "observe",
        "backend": None,
        "ok": False,
    }

    # MSS first.
    try:
        import mss

        mss_class = getattr(mss, "MSS", None)

        if mss_class is not None:
            ctx = mss_class()
        else:
            ctx = mss.mss()

        with ctx as sct:
            monitor = sct.monitors[0]
            shot = sct.grab(monitor)

            result.update(
                {
                    "ok": True,
                    "backend": "mss",
                    "width": shot.width,
                    "height": shot.height,
                    "monitor_count":
                        len(sct.monitors) - 1,
                }
            )

            if save:
                from PIL import Image

                folder = (
                    ROOT
                    / "data"
                    / "runtime"
                    / "computer_use_a1131432"
                    / "screens"
                )
                folder.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                target = (
                    folder
                    / (
                        "screen_"
                        + str(int(_now() * 1000))
                        + ".png"
                    )
                )

                image = Image.frombytes(
                    "RGB",
                    shot.size,
                    shot.rgb,
                )

                image.save(target)

                result["path"] = str(target)

    except Exception as first_error:
        result["mss_error"] = repr(first_error)

        try:
            from PIL import ImageGrab

            image = ImageGrab.grab(
                all_screens=True
            )

            result.update(
                {
                    "ok": True,
                    "backend": "pil",
                    "width": image.width,
                    "height": image.height,
                }
            )

            if save:
                folder = (
                    ROOT
                    / "data"
                    / "runtime"
                    / "computer_use_a1131432"
                    / "screens"
                )

                folder.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                target = (
                    folder
                    / (
                        "screen_"
                        + str(int(_now() * 1000))
                        + ".png"
                    )
                )

                image.save(target)
                result["path"] = str(target)

        except Exception as second_error:
            result["pil_error"] = repr(
                second_error
            )

    _record(result)
    return result


def list_windows() -> dict[str, Any]:
    from pywinauto import Desktop

    items: list[dict[str, Any]] = []

    for window in Desktop(
        backend="uia"
    ).windows():
        try:
            title = window.window_text()

            if not title:
                continue

            rectangle = window.rectangle()

            items.append(
                {
                    "title": title,
                    "left": rectangle.left,
                    "top": rectangle.top,
                    "right": rectangle.right,
                    "bottom": rectangle.bottom,
                }
            )
        except Exception:
            continue

    result = {
        "ok": True,
        "action": "list_windows",
        "backend": "pywinauto",
        "count": len(items),
        "windows": items,
    }

    _record(
        {
            "action": "list_windows",
            "ok": True,
            "count": len(items),
        }
    )

    return result


def _window(
    title: str,
):
    from pywinauto import Desktop

    desktop = Desktop(
        backend="uia"
    )

    try:
        return desktop.window(
            title=title
        )
    except Exception:
        return desktop.window(
            title_re=title
        )


def focus_window(
    title: str,
) -> dict[str, Any]:
    window = _window(title)

    window.wait(
        "exists enabled visible",
        timeout=5,
    )

    window.set_focus()

    result = {
        "ok": True,
        "action": "focus_window",
        "backend": "pywinauto",
        "title": title,
    }

    _record(result)
    return result


def find_control(
    *,
    window_title: str,
    title: str | None = None,
    control_type: str | None = None,
    automation_id: str | None = None,
) -> dict[str, Any]:
    window = _window(window_title)

    kwargs: dict[str, Any] = {}

    if title:
        kwargs["title"] = title

    if control_type:
        kwargs["control_type"] = control_type

    if automation_id:
        kwargs["auto_id"] = automation_id

    control = window.child_window(
        **kwargs
    )

    control.wait(
        "exists",
        timeout=5,
    )

    rectangle = control.rectangle()

    result = {
        "ok": True,
        "action": "find_control",
        "backend": "pywinauto",
        "window_title": window_title,
        "title": title,
        "control_type": control_type,
        "automation_id": automation_id,
        "rectangle": {
            "left": rectangle.left,
            "top": rectangle.top,
            "right": rectangle.right,
            "bottom": rectangle.bottom,
        },
    }

    _record(result)
    return result


def click_control(
    *,
    window_title: str,
    title: str | None = None,
    control_type: str | None = None,
    automation_id: str | None = None,
) -> dict[str, Any]:
    window = _window(window_title)

    kwargs: dict[str, Any] = {}

    if title:
        kwargs["title"] = title

    if control_type:
        kwargs["control_type"] = control_type

    if automation_id:
        kwargs["auto_id"] = automation_id

    control = window.child_window(
        **kwargs
    )

    control.wait(
        "exists enabled visible",
        timeout=5,
    )

    # Prefer semantic invocation.
    try:
        control.invoke()

        backend = "uia_invoke"

    except Exception:
        control.click_input()

        backend = "pywinauto_click_input"

    result = {
        "ok": True,
        "action": "click_control",
        "backend": backend,
        "window_title": window_title,
        "title": title,
        "control_type": control_type,
        "automation_id": automation_id,
    }

    _record(result)
    return result


def _pyautogui():
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05

    return pyautogui


def move(
    *,
    x: int,
    y: int,
    duration: float = 0.10,
) -> dict[str, Any]:
    pg = _pyautogui()

    pg.moveTo(
        int(x),
        int(y),
        duration=max(
            0.0,
            min(float(duration), 3.0),
        ),
    )

    result = {
        "ok": True,
        "action": "move",
        "backend": "pyautogui",
        "x": int(x),
        "y": int(y),
    }

    _record(result)
    return result


def click(
    *,
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
) -> dict[str, Any]:
    pg = _pyautogui()

    clicks = max(
        1,
        min(int(clicks), 3),
    )

    pg.click(
        int(x),
        int(y),
        clicks=clicks,
        button=str(button),
    )

    result = {
        "ok": True,
        "action": "click",
        "backend": "pyautogui",
        "x": int(x),
        "y": int(y),
        "button": button,
        "clicks": clicks,
    }

    _record(result)
    return result


def type_text(
    *,
    text: str,
    interval: float = 0.01,
) -> dict[str, Any]:
    pg = _pyautogui()

    pg.write(
        str(text),
        interval=max(
            0.0,
            min(float(interval), 0.25),
        ),
    )

    result = {
        "ok": True,
        "action": "type_text",
        "backend": "pyautogui",
        "length": len(str(text)),
    }

    # Do not persist typed text in telemetry.
    _record(result)

    return result


def press(
    *,
    key: str,
) -> dict[str, Any]:
    pg = _pyautogui()

    pg.press(str(key))

    result = {
        "ok": True,
        "action": "press",
        "backend": "pyautogui",
        "key": str(key),
    }

    _record(result)
    return result


def hotkey(
    *,
    keys: list[str],
) -> dict[str, Any]:
    pg = _pyautogui()

    normalized = [
        str(key)
        for key in keys
        if str(key).strip()
    ][:5]

    if not normalized:
        raise ValueError(
            "hotkey requires at least one key"
        )

    pg.hotkey(*normalized)

    result = {
        "ok": True,
        "action": "hotkey",
        "backend": "pyautogui",
        "keys": normalized,
    }

    _record(result)
    return result


def execute(
    request: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(request, dict):
        raise TypeError(
            "Computer Use request must be a dict"
        )

    action = str(
        request.get("action", "")
    ).strip().lower()

    if action not in SUPPORTED_ACTIONS:
        raise ValueError(
            "Unsupported Computer Use action: "
            + repr(action)
        )

    payload = dict(request)
    payload.pop("action", None)

    with LOCK:
        if action == "status":
            return status()

        if action == "observe":
            return observe(**payload)

        if action == "list_windows":
            return list_windows()

        if action == "find_control":
            return find_control(**payload)

        if action == "focus_window":
            return focus_window(**payload)

        if action == "click_control":
            return click_control(**payload)

        if action == "move":
            return move(**payload)

        if action == "click":
            return click(**payload)

        if action == "type_text":
            return type_text(**payload)

        if action == "press":
            return press(**payload)

        if action == "hotkey":
            return hotkey(**payload)

    raise RuntimeError(
        "Computer Use dispatch failure"
    )


def broker_capability() -> dict[str, Any]:
    current = status()

    return {
        "kind": "computer_use",
        "provider": "local_windows",
        "available": current["ready"],
        "cost_class": "local_free",
        "automatic_paid": False,
        "supports": sorted(
            SUPPORTED_ACTIONS
        ),
        "backend_priority": list(
            BACKEND_PRIORITY
        ),
    }


def supervisor_capability() -> dict[str, Any]:
    return {
        "capability": "computer_use",
        "authority": "local",
        "ready": status()["ready"],
        "telemetry": str(
            _event_path()
        ),
        "automatic_paid": False,
    }
