"""Read, check and update small JSON settings files that this copy's
reconstructed modules share with the owner's installation
(data/config/*.json: sovereign policy, cloud spending authorization,
resource guard).

Rules (corrective brief of 2026-09-25: preserve data; a string never grants
a permission):
- a value is used only when its type matches the field's default: a switch
  only from a JSON true/false (never "False", "0" or 1), a number only from a
  number, text only from non-empty text; anything else falls back to the
  field's default and is reported;
- an existing file that cannot be read, or whose root is not an object, is
  never replaced;
- keys a module does not know are kept; the file is written only when its
  content changes, and atomically.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


class SettingsFileError(RuntimeError):
    """The existing settings file could not be read, so it was preserved and
    nothing was written."""


def read_object(path: Path) -> tuple[dict[str, Any] | None, str]:
    """({} when absent | the object | None when it cannot be used), problem."""
    path = Path(path)
    if not path.is_file():
        return {}, ""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return None, f"{path.name}: arquivo ilegível ({type(exc).__name__})"
    if not isinstance(data, dict):
        return None, f"{path.name}: a raiz não é um objeto JSON ({type(data).__name__})"
    return data, ""


def _matches(value: Any, default: Any) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str) and bool(value.strip())
    return isinstance(value, type(default))


def typed_values(raw: Mapping[str, Any], defaults: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The raw values whose type matches the default, and the names of the
    known fields whose value was refused."""
    good: dict[str, Any] = {}
    bad: list[str] = []
    for name, default in defaults.items():
        if name in raw:
            if _matches(raw[name], default):
                value = raw[name]
                good[name] = float(value) if isinstance(default, float) else value
            else:
                bad.append(name)
    return good, bad


def write_merged(path: Path, raw: Mapping[str, Any], values: Mapping[str, Any]) -> bool:
    """Write raw updated with values (other keys kept) when that changes the
    content; returns whether the file was written."""
    merged = {**raw, **values}
    if merged == dict(raw) and Path(path).is_file():
        return False
    from novelfinder.services.safe_io import atomic_write_json

    atomic_write_json(Path(path), merged, attempts=5)
    return True


def update_or_refuse(path: Path, defaults: Mapping[str, Any], updates: Mapping[str, Any]) -> dict[str, Any]:
    """For an explicit save: the resulting typed values after applying the
    updates (typed like the defaults) to the file. An unreadable file raises
    SettingsFileError and is left untouched."""
    raw, problem = read_object(path)
    if raw is None:
        raise SettingsFileError(problem + "; foi preservado e nada foi salvo.")
    changes, refused = typed_values(updates, defaults)
    if refused:
        raise SettingsFileError("valor com tipo inesperado em " + ", ".join(refused) + "; nada foi salvo.")
    current, _bad = typed_values(raw, defaults)
    result = {**dict(defaults), **current, **changes}
    # Known fields missing from the file get their value; a value of an
    # unexpected type already in the file is not this save's to replace.
    missing = {name: result[name] for name in defaults if name not in raw}
    write_merged(path, raw, {**missing, **changes})
    return result
