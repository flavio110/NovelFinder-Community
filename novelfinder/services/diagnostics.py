"""Lightweight local tracing/diagnostics: checkpoints, spans, exceptions.

All state is in-memory + persisted as JSONL, no network — this is purely a
debugging aid for the running process.

Exception messages and tracebacks can carry secrets (a request URL with an
API key, for instance), so before anything is kept or written the exact
values of the secrets this process holds (the api_credentials SECRET_ENV_KEYS
names present in the environment, raw and URL-encoded) are replaced. Values
are matched exactly; nothing is guessed from patterns.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

_installed_controller: Optional["DiagnosticsController"] = None
_REDACTED = "[segredo omitido]"


def _secret_values() -> list[str]:
    try:
        from novelfinder.services.api_credentials import SECRET_ENV_KEYS
    except Exception:
        return []
    values: set[str] = set()
    for name in SECRET_ENV_KEYS:
        value = os.environ.get(name, "")
        if len(value) >= 8:  # never replace short, common strings
            values.update({value, quote(value, safe="")})
    return sorted(values, key=len, reverse=True)


def cleanup_stale_function_stats_temps(project_root: Path, *, min_age_hours: float = 24.0, now: float | None = None, dry_run: bool = True) -> dict[str, Any]:
    root = Path(project_root)
    logs = root / "data" / "logs"
    current = float(now or time.time())
    candidates: list[str] = []
    removed: list[str] = []
    failed: list[dict[str, str]] = []
    if not logs.is_dir():
        return {"ok": True, "candidates": [], "removed": [], "failed": [], "dry_run": dry_run}
    for path in logs.glob(".function_stats.json.*.tmp"):
        try:
            stat = path.stat()
        except OSError:
            continue
        age_hours = max(0.0, (current - stat.st_mtime) / 3600.0)
        if stat.st_size != 0 or age_hours < float(min_age_hours):
            continue
        candidates.append(str(path))
        if dry_run:
            continue
        try:
            path.unlink()
            removed.append(str(path))
        except OSError as exc:
            failed.append({"path": str(path), "error": type(exc).__name__})
    return {"ok": not failed, "candidates": candidates, "removed": removed, "failed": failed, "dry_run": dry_run}


def redact_known_secrets(text: str) -> str:
    """text with the exact values of the secrets this process holds replaced."""
    for value in _secret_values():
        if value in text:
            text = text.replace(value, _REDACTED)
    return text


class DiagnosticsController:
    MAX_LOG_BYTES = 5 * 1024 * 1024
    LOG_BACKUP_COUNT = 3

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root)
        self.log_path = self.project_root / "data" / "logs" / "diagnostics.jsonl"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = ""
        self.events: list[dict[str, Any]] = []

    def begin_run(self, kind: str) -> str:
        self.run_id = uuid.uuid4().hex[:12]
        self._emit({"type": "run_begin", "kind": kind, "run_id": self.run_id})
        return self.run_id

    def _rotate_log_if_needed(self, incoming_bytes: int = 0) -> None:
        try:
            current = self.log_path.stat().st_size if self.log_path.is_file() else 0
            if current + max(0, int(incoming_bytes)) <= self.MAX_LOG_BYTES:
                return
            oldest = self.log_path.with_name(self.log_path.name + f".{self.LOG_BACKUP_COUNT}")
            try:
                if oldest.exists():
                    oldest.unlink()
            except OSError:
                pass
            for idx in range(self.LOG_BACKUP_COUNT - 1, 0, -1):
                src = self.log_path.with_name(self.log_path.name + f".{idx}")
                dst = self.log_path.with_name(self.log_path.name + f".{idx + 1}")
                if src.exists():
                    try:
                        os.replace(src, dst)
                    except OSError:
                        pass
            if self.log_path.exists():
                try:
                    os.replace(self.log_path, self.log_path.with_name(self.log_path.name + ".1"))
                except OSError:
                    pass
        except OSError:
            pass

    def _emit(self, event: dict[str, Any]) -> None:
        event.setdefault("at", time.time())
        event.setdefault("run_id", self.run_id)
        line = redact_known_secrets(json.dumps(event, default=str))
        self.events.append(json.loads(line))
        try:
            self._rotate_log_if_needed(len((line + "\n").encode("utf-8")))
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except Exception:
            pass

    def checkpoint(self, name: str, **fields: Any) -> None:
        self._emit({"type": "checkpoint", "name": name, "fields": fields})

    def record_exception(self, stage: str, exc: BaseException) -> None:
        self._emit({
            "type": "exception",
            "stage": stage,
            "error": str(exc),
            "traceback": traceback.format_exc(),
        })

    def summary(self) -> dict[str, Any]:
        exceptions = [e for e in self.events if e["type"] == "exception"]
        return {"run_id": self.run_id, "event_count": len(self.events), "exception_count": len(exceptions)}

    def build_bundle(self) -> Path:
        bundle_path = self.project_root / "data" / "logs" / f"diagnostic_bundle_{self.run_id}.json"
        bundle_path.write_text(json.dumps(self.events, default=str, indent=2), encoding="utf-8")
        return bundle_path


def install_diagnostics(project_root: Path) -> DiagnosticsController:
    global _installed_controller
    _installed_controller = DiagnosticsController(project_root)
    return _installed_controller


def diagnostic_checkpoint(name: str, **fields: Any) -> None:
    if _installed_controller is not None:
        _installed_controller.checkpoint(name, **fields)


def record_exception(stage: str, exc: BaseException) -> None:
    if _installed_controller is not None:
        _installed_controller.record_exception(stage, exc)


@contextlib.contextmanager
def diagnostic_span(name: str):
    start = time.monotonic()
    diagnostic_checkpoint(f"{name}.start")
    try:
        yield
    except BaseException as exc:
        record_exception(name, exc)
        raise
    finally:
        diagnostic_checkpoint(f"{name}.end", duration_seconds=time.monotonic() - start)
