"""Reuse of verified local ASR windows across source-recovery runs.

Each run may transcribe at most RECOVERY_WINDOWS_COVERAGE_MAX windows. On long
videos that cap was spent again on the same early ids every run, so late ids
never got any evidence. This cache keeps the windows a verified run already
transcribed, bound to the media (name, size, mtime, SHA-256) and the local
model, so the next run spends its budget only on ids no window covers yet.

Invariants (each one fails closed: the id is simply planned fresh, or left
without evidence exactly as a run without cache would leave it):
- Cache and merged evidence never hold overlapping windows, so the same audio
  is never transcribed twice in one report.
- A cached window is reused only if it measured (audio activity) every pending
  interval it contains; an id is served by the cache only if one reused window
  contains and measured it and reused windows cover its whole context with no
  internal gap (the consumer's _evidence_covers is strict).
- Every window records the transcript intervals it measured (all intervals it
  contains, not only the ids pending in that call).
- Reuse is bounded in serialized bytes; ids whose windows do not fit are
  planned fresh in the same run.
- Reused windows reach the plan only when this run re-verified the media and
  its SHA-256 and model equal the ones the windows were recorded with.
- Edge rule (relaxed, user decision 2026-11-27): an id may be served by the
  window that was cut for it even when that cut does not hold its whole
  context. Such an id may have less audio-activity measurement than a fresh
  cut would give it, so translation.py never lets it be excluded or resolved
  without a recovery from a reused cut. The affected cut and connected groups
  stay pending; independent requests are rebuilt against the complete evidence.
  Unsafe edge ids are recorded in ``retry_fresh``, which later runs serve only
  strictly and plan fresh first. Failure to isolate retains the whole-run stop.
- If a report would exceed the reader's size limit, the run applies nothing
  and the reuse budget stored in the cache is halved, so it does not repeat.
The cache never decides anything: the plan builder still judges the evidence.
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Callable, Iterable

CACHE_SCHEMA_VERSION = 4
CACHE_FILE_NAME = ".source_recovery_asr_windows.json"
CACHE_MAX_WINDOWS = 20_000
CACHE_MAX_BYTES = 96_000_000
# Compact UTF-8 bytes of reused windows per report. The report carries the
# evidence twice (evidence and plan.asr_evidence) and is written without
# indentation (about 1.12x the compact size); with fresh windows and the plan it
# stays below the 4 MB the semantic review reads. translation.py measures the
# report exactly as written and applies nothing if it would not fit.
REUSE_MAX_BYTES = 1_200_000
REUSE_MIN_BYTES = 100_000
RETRY_MAX_ENTRIES = 5_000
EDGE_TOLERANCE = 0.002
INTERVAL_TOLERANCE = 0.001
MAX_PLANNING_ROUNDS = 8
STRICT_EDGE = False  # relaxed edge rule, guarded (see module docstring)
_SHA_RE = re.compile(r"[0-9a-f]{64}")


def cache_path(media_path: Path | str) -> Path:
    """One cache per source media, shared by every target language."""
    return Path(media_path).parent / CACHE_FILE_NAME


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _media_identity(media: Path) -> tuple[int, int] | None:
    try:
        stat = media.stat()
    except OSError:
        return None
    return int(stat.st_size), int(stat.st_mtime_ns)


def _span(window: dict[str, Any]) -> tuple[float, float]:
    return float(window["start"]), float(window["end"])


def _overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return min(a[1], b[1]) - max(a[0], b[0]) > EDGE_TOLERANCE


def _compact_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _valid_considered(value: Any) -> bool:
    if not isinstance(value, list):
        return False
    for item in value:
        if not (isinstance(item, list) and len(item) == 3 and type(item[0]) is int):
            return False
        start, end = _finite(item[1]), _finite(item[2])
        if start is None or end is None or end <= start:
            return False
    return True


def _valid_window(window: Any, *, with_considered: bool = True) -> bool:
    if not isinstance(window, dict) or window.get("status") != "complete":
        return False
    start, end = _finite(window.get("start")), _finite(window.get("end"))
    if start is None or end is None or start < 0 or end <= start or end - start > 60.0:
        return False
    segments = window.get("segments")
    if not isinstance(segments, list):
        return False
    for row in segments:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            return False
        left, right = _finite(row.get("start")), _finite(row.get("end"))
        if left is None or right is None or right <= left:
            return False
        if left < start - 0.5 or right > end + 0.5:
            return False
        if "words" in row and not isinstance(row["words"], list):
            return False
    activity = window.get("audio_activity")
    if activity is not None and not (
        isinstance(activity, list) and all(isinstance(item, dict) for item in activity)
    ):
        return False
    cut = _finite(window.get("cut_context_seconds"))
    return not with_considered or (
        _valid_considered(window.get("considered_intervals"))
        and _valid_considered(window.get("planned_intervals"))
        and cut is not None and cut >= 0
    )


def _disjoint(windows: list[dict[str, Any]]) -> bool:
    spans = sorted(_span(w) for w in windows)
    return all(not _overlaps(spans[i], spans[i + 1]) for i in range(len(spans) - 1))


def _read_cache(media: Path) -> dict[str, Any] | None:
    path = cache_path(media)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > CACHE_MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def _usable(data: dict[str, Any] | None, media: Path, model_path: str) -> list[dict[str, Any]] | None:
    identity = _media_identity(media)
    if (
        data is None
        or identity is None
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != CACHE_SCHEMA_VERSION
        or data.get("engine") != "faster_whisper"
        or data.get("media_name") != media.name
        or data.get("media_size") != identity[0]
        or data.get("media_mtime_ns") != identity[1]
        or data.get("model_path") != model_path
        or not isinstance(data.get("media_sha256"), str)
        or not _SHA_RE.fullmatch(data["media_sha256"])
        or not isinstance(data.get("windows"), list)
        or len(data["windows"]) > CACHE_MAX_WINDOWS
    ):
        return None
    windows = data["windows"]
    if not all(_valid_window(item) for item in windows) or not _disjoint(windows):
        return None  # any malformed entry invalidates the whole cache
    return [copy.deepcopy(item) for item in windows]


def load_cached_windows(media_path: Path | str, model_path: Path | str | None) -> dict[str, Any]:
    """Return {"media_sha256", "model_path", "windows"} usable for this media/model."""
    empty: dict[str, Any] = {
        "media_sha256": "", "model_path": "", "windows": [],
        "retry_fresh": [], "reuse_max_bytes": REUSE_MAX_BYTES,
    }
    if not model_path:
        return empty
    media = Path(media_path)
    data = _read_cache(media)
    windows = _usable(data, media, str(model_path))
    if windows is None or data is None:
        return empty
    return {
        "media_sha256": data["media_sha256"], "model_path": str(model_path), "windows": windows,
        "retry_fresh": _retry_entries(data), "reuse_max_bytes": _reuse_budget(data),
    }


def _retry_entries(data: dict[str, Any] | None) -> list[list[Any]]:
    value = (data or {}).get("retry_fresh")
    if not _valid_considered(value) or len(value) > RETRY_MAX_ENTRIES:
        return []  # malformed feedback is dropped; it only ever restricts reuse
    return [[int(item[0]), float(item[1]), float(item[2])] for item in value]


def _reuse_budget(data: dict[str, Any] | None) -> int:
    value = (data or {}).get("reuse_max_bytes")
    if type(value) is not int or not REUSE_MIN_BYTES <= value <= REUSE_MAX_BYTES:
        return REUSE_MAX_BYTES
    return value


def interval_rows(items: Iterable[Any]) -> list[dict[str, Any]]:
    """(id, start, end) of transcript items, skipping malformed ones."""
    rows = []
    for item in items:
        if isinstance(item, dict):
            identifier, start, end = item.get("id"), item.get("start"), item.get("end")
        else:
            identifier = getattr(item, "id", None)
            start, end = getattr(item, "start", None), getattr(item, "end", None)
        try:
            identifier = int(identifier)
        except (TypeError, ValueError):
            continue
        left, right = _finite(start), _finite(end)
        if identifier <= 0 or left is None or right is None or right <= left:
            continue
        rows.append({"id": identifier, "start": left, "end": right})
    return rows


def _contains(window: dict[str, Any] | tuple[float, float], row: dict[str, Any]) -> bool:
    start, end = _span(window) if isinstance(window, dict) else window
    return start <= row["start"] and row["end"] <= end


def _measured(window: dict[str, Any], row: dict[str, Any], *, key: str = "considered_intervals") -> bool:
    return any(
        item[0] == row["id"]
        and abs(float(item[1]) - row["start"]) <= INTERVAL_TOLERANCE
        and abs(float(item[2]) - row["end"]) <= INTERVAL_TOLERANCE
        for item in window.get(key) or []
    )


def _context(row: dict[str, Any], context_seconds: float) -> tuple[float, float]:
    return max(0.0, row["start"] - context_seconds), row["end"] + context_seconds


def _strictly_covers(spans: list[tuple[float, float]], start: float, end: float) -> bool:
    """No internal gap (like the consumer); tolerance only at the outer ends."""
    cursor = start + EDGE_TOLERANCE
    target = end - EDGE_TOLERANCE
    for left, right in sorted(spans):
        if right <= cursor:
            continue
        if left > cursor:
            return False
        cursor = right
        if cursor >= target:
            return True
    return cursor >= target


def fully_measured(window: dict[str, Any], rows: list[dict[str, Any]]) -> bool:
    return all(_measured(window, row) for row in rows if _contains(window, row))


def _in_retry(row: dict[str, Any], retry: list[list[Any]]) -> bool:
    return _measured({"r": retry}, row, key="r")


def _servable(row: dict[str, Any], usable: list[dict[str, Any]], context_seconds: float) -> bool:
    holders = [w for w in usable if _contains(w, row)]
    return len(holders) == 1 and _strictly_covers([_span(holders[0])], *_context(row, context_seconds))


def _reuse_plan(
    windows: list[dict[str, Any]], rows: list[dict[str, Any]], context_seconds: float,
    *, strict: bool, budget: int = REUSE_MAX_BYTES, retry: list[list[Any]] | None = None,
) -> tuple[set[int], list[dict[str, Any]]]:
    retry = retry or []
    usable = [w for w in windows if fully_measured(w, rows)]
    # A reused window must not carry a pending id it cannot serve (the plan
    # would judge that id on a cut that lacks its whole context): every id in
    # strict mode, ids recorded for a fresh retry in relaxed mode.
    servable = {row["id"] for row in rows if _servable(row, usable, context_seconds)}
    usable = [
        w for w in usable
        if all(
            row["id"] in servable
            for row in rows
            if _contains(w, row) and (strict or _in_retry(row, retry))
        )
    ]
    covered: set[int] = set()
    chosen: dict[tuple[float, float], dict[str, Any]] = {}
    used = 0
    for row in sorted(rows, key=lambda r: (r["start"], r["id"])):
        holders = [w for w in usable if _contains(w, row)]
        if len(holders) != 1 or not _measured(holders[0], row):
            continue
        ctx = _context(row, context_seconds)
        # The collector measures audio activity only with speech on both sides
        # inside the same window. Strictly, an id is served only if its window
        # holds its whole context. Relaxed, also by the window that was cut for
        # it with the same context; translation.py then refuses any exclusion
        # of such an id from the reused cut (see edge_only_ids).
        if not _strictly_covers([_span(holders[0])], *ctx) and (
            strict
            or _in_retry(row, retry)
            or not (
                _measured(holders[0], row, key="planned_intervals")
                and float(holders[0]["cut_context_seconds"]) >= context_seconds
            )
        ):
            continue
        needed = [w for w in usable if _overlaps(_span(w), ctx)]
        extra = [w for w in needed if _span(w) not in chosen]
        cost = sum(_compact_bytes(w) for w in extra)
        if used + cost > budget:
            continue  # planned fresh in this run instead
        used += cost
        for w in extra:
            chosen[_span(w)] = w
        covered.add(row["id"])
    return covered, sorted(chosen.values(), key=_span)


def plan_fresh_windows(
    windows: list[dict[str, Any]],
    pending: list[Any],
    *,
    context_seconds: float,
    build_windows: Callable[[list[int]], list[tuple[float, float]]],
    strict: bool | None = None,
    budget: int = REUSE_MAX_BYTES,
    retry: list[list[Any]] | None = None,
) -> tuple[list[tuple[float, float]], set[int], list[dict[str, Any]]]:
    """(fresh windows to transcribe, ids served by the cache, cached windows to reuse).

    A fresh window replaces every cached window it touches; ids that relied on
    a replaced window are planned again, to a fixpoint. Without a fixpoint the
    cache is not used at all in this run.
    """
    rows = interval_rows(pending)
    strict = STRICT_EDGE if strict is None else strict
    retry = retry or []
    kept = list(windows)
    for _ in range(MAX_PLANNING_ROUNDS):
        covered, reused = _reuse_plan(
            kept, rows, context_seconds, strict=strict, budget=budget, retry=retry,
        )
        uncovered = [row["id"] for row in rows if row["id"] not in covered]
        if not uncovered and reused:
            # Fully served: re-transcribe one reused window with the identical
            # cut, so the collector re-verifies the media the cache is bound to.
            check = reused[0]
            return [_span(check)], covered, reused[1:]
        # Ids no cached window ever held come first, so ids that keep landing
        # at a cut edge do not spend the bounded budget again on every run;
        # ids recorded for a fresh retry share that priority.
        held = {row["id"] for row in rows for w in kept if _contains(w, row)}
        again = {row["id"] for row in rows if _in_retry(row, retry)}
        unseen = [i for i in uncovered if i not in held or i in again]
        fresh = list(build_windows(unseen or uncovered)) if uncovered else []
        touched = [w for w in kept if any(_overlaps(_span(w), f) for f in fresh)]
        if not any(w in reused for w in touched):
            return fresh, covered, reused
        kept = [w for w in kept if w not in touched]
    return list(build_windows([row["id"] for row in rows])), set(), []


def merge_evidence(
    evidence: dict[str, Any], cached: dict[str, Any], reused: list[dict[str, Any]]
) -> dict[str, Any]:
    """Add the planned reused windows to a freshly verified evidence report.

    Only when this run verified the media and its SHA-256 and model equal the
    cache's; otherwise ``evidence`` is returned unchanged.
    """
    if (
        not reused
        or not isinstance(evidence, dict)
        or evidence.get("verified") is not True
        or evidence.get("status") != "complete"
        or not cached.get("media_sha256")
        or evidence.get("media_sha256") != cached["media_sha256"]
        or str(evidence.get("model_path") or "") != cached.get("model_path")
    ):
        return evidence
    fresh = [w for w in evidence.get("windows") or [] if isinstance(w, dict)]
    try:
        fresh_spans = [_span(w) for w in fresh]
    except (KeyError, TypeError, ValueError):
        return evidence
    extra = []
    for window in reused:
        if any(_overlaps(_span(window), span) for span in fresh_spans):
            continue  # never two transcriptions of the same audio
        plain = copy.deepcopy(window)
        plain.pop("considered_intervals", None)
        plain.pop("planned_intervals", None)
        plain.pop("cut_context_seconds", None)
        plain["reused_from_cache"] = True
        extra.append(plain)
    merged = copy.deepcopy(evidence)
    merged["windows"] = sorted([*fresh, *extra], key=_span)
    merged["completed_windows"] = merged["requested_windows"] = len(merged["windows"])
    merged["reused_cache_windows"] = len(extra)
    merged["fresh_windows"] = len(fresh)
    return merged


def store_windows(
    media_path: Path | str,
    evidence: dict[str, Any],
    measured_intervals: Iterable[Any],
    planned_intervals: Iterable[Any] = (),
    *,
    context_seconds: float = 0.0,
) -> bool:
    """Persist this run's fresh, verified windows. Never raises.

    ``measured_intervals`` are the intervals given to the collector and
    ``planned_intervals`` the pending ones the windows were cut for; each
    window records the ones it contains. The cache is re-read under a lock at
    write time, so concurrent runs for other languages keep each other's work.
    """
    try:
        media = Path(media_path)
        model_path = str(evidence.get("model_path") or "") if isinstance(evidence, dict) else ""
        if (
            not isinstance(evidence, dict)
            or evidence.get("verified") is not True
            or evidence.get("status") != "complete"
            or evidence.get("engine") != "faster_whisper"
            or not isinstance(evidence.get("media_sha256"), str)
            or not _SHA_RE.fullmatch(evidence["media_sha256"])
            or not model_path
        ):
            return False
        rows = sorted(interval_rows(measured_intervals), key=lambda r: (r["start"], r["id"]))
        planned = sorted(interval_rows(planned_intervals), key=lambda r: (r["start"], r["id"]))
        fresh = []
        for window in evidence.get("windows") or []:
            if not isinstance(window, dict) or window.get("reused_from_cache"):
                continue
            entry = copy.deepcopy(window)
            try:
                entry["considered_intervals"] = [
                    [row["id"], round(row["start"], 3), round(row["end"], 3)]
                    for row in rows if _contains(entry, row)
                ]
                entry["planned_intervals"] = [
                    [row["id"], round(row["start"], 3), round(row["end"], 3)]
                    for row in planned if _contains(entry, row)
                ]
                entry["cut_context_seconds"] = float(context_seconds)
            except (KeyError, TypeError, ValueError):
                continue
            if _valid_window(entry):
                fresh.append(entry)  # an invalid window is skipped alone
        if not fresh or not _disjoint(fresh):
            return False
        from novelfinder.services.atomic_state_io import named_file_lock
        from novelfinder.services.safe_io import atomic_write_json

        path = cache_path(media)
        with named_file_lock(f"source-recovery-asr-cache:{path}", timeout=5.0, fail_soft=True) as acquired:
            if not acquired:
                return False
            identity = _media_identity(media)
            if identity is None or identity[0] != evidence.get("media_size"):
                return False
            data = _read_cache(media)
            existing = _usable(data, media, model_path) or []
            if data is None or data.get("media_sha256") != evidence["media_sha256"]:
                existing = []
            fresh_spans = [_span(f) for f in fresh]
            kept = [w for w in existing if not any(_overlaps(_span(w), s) for s in fresh_spans)]
            windows = sorted([*kept, *fresh], key=_span)
            if len(windows) > CACHE_MAX_WINDOWS:
                return False
            same = bool(existing)
            retry_fresh = _retry_entries(data) if same else []
            freshly_measured = [
                row for row in planned
                if any(_contains(window, row) for window in fresh)
            ]
            retry_fresh = [
                item for item in retry_fresh
                if not any(
                    row["id"] == item[0]
                    and abs(row["start"] - float(item[1])) <= INTERVAL_TOLERANCE
                    and abs(row["end"] - float(item[2])) <= INTERVAL_TOLERANCE
                    for row in freshly_measured
                )
            ]
            payload = {
                "schema_version": CACHE_SCHEMA_VERSION,
                "engine": "faster_whisper",
                "media_name": media.name,
                "media_size": identity[0],
                "media_mtime_ns": identity[1],
                "media_sha256": evidence["media_sha256"],
                "model_path": model_path,
                "windows": windows,
                "retry_fresh": retry_fresh,
                "reuse_max_bytes": _reuse_budget(data) if same else REUSE_MAX_BYTES,
            }
            atomic_write_json(path, payload, indent=None, attempts=5)
        return True
    except Exception:  # the cache is an optimization; recovery is unaffected
        return False


def record_feedback(
    media_path: Path | str,
    media_sha256: str,
    model_path: str,
    *,
    retry_add: Iterable[Any] = (),
    reuse_max_bytes: int | None = None,
) -> bool:
    """Record ids to retry fresh and/or a smaller reuse budget. Never raises.

    Both only ever restrict later reuse, so a lost update costs time, never
    evidence.
    """
    try:
        media = Path(media_path)
        add = [[r["id"], round(r["start"], 3), round(r["end"], 3)] for r in interval_rows(retry_add)]
        if (not add and reuse_max_bytes is None) or not model_path:
            return False
        from novelfinder.services.atomic_state_io import named_file_lock
        from novelfinder.services.safe_io import atomic_write_json

        path = cache_path(media)
        with named_file_lock(f"source-recovery-asr-cache:{path}", timeout=5.0, fail_soft=True) as acquired:
            if not acquired:
                return False
            data = _read_cache(media)
            if data is None or _usable(data, media, str(model_path)) is None:
                return False
            if data.get("media_sha256") != media_sha256:
                return False
            retry = _retry_entries(data)
            for entry in add:
                if not _in_retry({"id": entry[0], "start": entry[1], "end": entry[2]}, retry):
                    retry.append(entry)
            data["retry_fresh"] = retry[-RETRY_MAX_ENTRIES:]
            if reuse_max_bytes is not None:
                data["reuse_max_bytes"] = max(REUSE_MIN_BYTES, min(REUSE_MAX_BYTES, int(reuse_max_bytes)))
            atomic_write_json(path, data, indent=None, attempts=5)
        return True
    except Exception:
        return False


def edge_only_ids(evidence: Any, pending: list[Any], context_seconds: float) -> set[int]:
    """Pending ids inside a reused cut that does not hold their whole context."""
    if not isinstance(evidence, dict):
        return set()
    reused = []
    for window in evidence.get("windows") or []:
        if isinstance(window, dict) and window.get("reused_from_cache"):
            try:
                reused.append(_span(window))
            except (KeyError, TypeError, ValueError):
                continue
    out = set()
    for row in interval_rows(pending):
        for span in reused:
            if _contains(span, row) and not _strictly_covers([span], *_context(row, context_seconds)):
                out.add(row["id"])
    return out


def resolved_without_recovery(plan: Any) -> set[int]:
    """Requested ids the plan excludes or resolves without a recovery action."""
    if not isinstance(plan, dict):
        return set()
    requested = {v for v in plan.get("requested_ids") or [] if type(v) is int}
    recovered = {
        v for item in plan.get("recoveries") or [] if isinstance(item, dict)
        for v in item.get("source_ids") or [] if type(v) is int
    }
    unresolved = {v for v in plan.get("unresolved_ids") or [] if type(v) is int}
    return requested - recovered - unresolved
