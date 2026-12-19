"""Idle translation quality sentinel and deferred repair proposals.

The sentinel only audits a small synthetic regression corpus while the local
pipeline reports a fresh, verified idle state. Failures are retained in a
feature-owned append-only journal outside the project data/log directories.
An injected model may propose a candidate later; the proposal remains separate
from the translation and all original approval gates stay closed.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, Callable

POLICY_VERSION = "translation-quality-idle-agent-v1"
MAX_BATCH_ITEMS = 40
MAX_TOTAL_ISSUE_ITEMS = 10_000
MAX_TEXT_CHARS = 8192
MAX_EVIDENCE_CHARS = 1200
MAX_PROPOSAL_ATTEMPTS = 2
MAX_PROPOSAL_OUTPUT_TOKENS = 900
DEFAULT_PAID_PROPOSAL_DAILY_BUDGET_USD = 0.25
PAID_PROPOSAL_PRICE_OVERRIDES = {
    # Listed OpenRouter rates checked on 2026-10-22. Existing GPT-5.6 rates
    # come from the shared token-economy registry.
    "gpt-6-luna": {"input": 0.10, "cached": 0.01, "output": 0.50, "cache_write": 0.125},
    "anthropic/claude-opus-5": {"input": 5.00, "cached": 0.50, "output": 25.00, "cache_write": 6.25},
}
DEFAULT_SLA_SECONDS = 1.0
DEFAULT_INTERVAL_SECONDS = 300.0
MAX_IDLE_RESULT_HISTORY = 20
ACTIVE_JOB_STATES = ("queued", "running", "waiting_resource", "paused")
TERMINAL_RUN_STATES = ("complete", "completed", "done", "success", "passed", "cancelled", "obsolete")
GATE_FIELDS = (
    "machine_accepted",
    "automatic_quality_accepted",
    "automatic_dubbing_authorized",
    "allow_publication",
)
IDLE_COUNT_FIELDS = (
    "active_jobs",
    "active_full_cycle_runs",
    "active_translations",
    "active_dubbing",
    "active_tts",
    "active_workers",
    "pending_queue",
)

# Deterministic synthetic probes. They test validators and judge inputs without
# reading user projects, starting an engine, or contacting a provider.
DEFAULT_PROBE_CASES = (
    {"id": "num-million-wrong", "source": "他每季分红六千万。", "candidate": "Ele recebe seis milhões por trimestre.", "target_language": "pt-BR", "should_flag": True},
    {"id": "num-million-correct", "source": "他每季分红六千万。", "candidate": "Ele recebe sessenta milhões por trimestre.", "target_language": "pt-BR", "should_flag": False},
    {"id": "num-billion-wrong", "source": "身價兩百八十億。", "candidate": "A fortuna é de 2,8 bilhões.", "target_language": "pt-BR", "should_flag": True},
    {"id": "negation-wrong", "source": "我不能去", "candidate": "Posso ir.", "target_language": "pt-BR", "should_flag": True},
    {"id": "negation-correct", "source": "我不能去", "candidate": "Não posso ir.", "target_language": "pt-BR", "should_flag": False},
    {"id": "missing", "source": "你今天为什么来这里？", "candidate": "", "target_language": "pt-BR", "should_flag": True},
    {"id": "kinship-wrong", "source": "娘，我才是你亲生的", "candidate": "Mãe, sou a filha que você realmente tem.", "target_language": "pt-BR", "should_flag": True},
    {"id": "kinship-correct", "source": "娘，我才是你亲生的", "candidate": "Mãe, sou sua filha biológica.", "target_language": "pt-BR", "should_flag": False},
    {"id": "date-wrong", "source": "二零二六年", "candidate": "Ano de 2025", "target_language": "pt-BR", "should_flag": True},
    {"id": "date-correct", "source": "二零二六年", "candidate": "Ano de 2026", "target_language": "pt-BR", "should_flag": False},
    {"id": "currency-wrong", "source": "六千万元", "candidate": "Seis milhões de reais", "target_language": "pt-BR", "should_flag": True},
    {"id": "currency-correct", "source": "六千万元", "candidate": "Sessenta milhões de yuans", "target_language": "pt-BR", "should_flag": False},
    {"id": "decimal-wrong", "source": "三點五億", "candidate": "35 milhões", "target_language": "pt-BR", "should_flag": True},
    {"id": "decimal-correct", "source": "三點五億", "candidate": "350 milhões", "target_language": "pt-BR", "should_flag": False},
    {"id": "lexicalized-correct", "source": "千万别告诉他。", "candidate": "Não conte a ele de jeito nenhum.", "target_language": "pt-BR", "should_flag": False},
)

_JOURNAL_LOCK = threading.RLock()
_START_LOCK = threading.Lock()
_AGENT_THREAD: threading.Thread | None = None
_AGENT_STOP = threading.Event()
_AGENT_WAKE = threading.Event()
_AGENT_ROOT: Path | None = None
_AGENT_PROPOSER: Callable[[dict[str, Any]], Any] | None = None
_AGENT_LAST_ERROR = ""
_ACTIVE_TRANSLATIONS_LOCK = threading.Lock()
_ACTIVE_TRANSLATIONS = 0


class ProviderUnavailable(RuntimeError):
    """Transient provider failure; keep the issue queued for a later retry."""


def track_translation_activity(function: Callable[..., Any]) -> Callable[..., Any]:
    """Expose in-process translations to the idle gate without changing behavior."""
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        global _ACTIVE_TRANSLATIONS
        with _ACTIVE_TRANSLATIONS_LOCK:
            _ACTIVE_TRANSLATIONS += 1
        try:
            return function(*args, **kwargs)
        finally:
            with _ACTIVE_TRANSLATIONS_LOCK:
                _ACTIVE_TRANSLATIONS = max(0, _ACTIVE_TRANSLATIONS - 1)
    return wrapped


def active_translation_count() -> int:
    """Return the number of in-process translations without exposing mutable state."""
    with _ACTIVE_TRANSLATIONS_LOCK:
        return max(0, int(_ACTIVE_TRANSLATIONS))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_json_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha(payload)


def _closed_gates() -> dict[str, bool]:
    return {name: False for name in GATE_FIELDS}


def default_journal_directory() -> Path:
    """Return the feature-owned journal path, never under project data/logs."""
    configured = os.environ.get("NOVELFINDER_TRANSLATION_QUALITY_JOURNAL_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "NovelFinder" / "translation_quality_agent"
    return Path.home() / ".novelfinder" / "translation_quality_agent"


def _journal_path(directory: str | Path) -> Path:
    path = Path(directory).expanduser().resolve()
    forbidden = {"data", "logs", "log", ".git"}
    if any(part.casefold() in forbidden for part in path.parts):
        raise ValueError("journal_path_must_be_feature_owned")
    return path / "events.jsonl"


def _append_events(directory: str | Path, events: list[dict[str, Any]]) -> Path:
    path = _journal_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for event in events:
        packed = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(packed.encode("utf-8")) > 64 * 1024:
            raise ValueError("journal_event_too_large")
        lines.append(packed + "\n")
    if lines:
        with _journal_write_lock(path.parent):
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.writelines(lines)
                stream.flush()
                os.fsync(stream.fileno())
    return path


@contextmanager
def _journal_write_lock(directory: str | Path, *, timeout_seconds: float = 5.0):
    """Serialize journal writes and paid-budget reservations across processes."""
    folder = Path(directory).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    lock_path = folder / ".events.lock"
    with _JOURNAL_LOCK:
        with lock_path.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
                    stream.write(b"\0")
                    stream.flush()
                deadline = time.monotonic() + max(0.1, float(timeout_seconds))
                while True:
                    try:
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError("journal_lock_timeout")
                        time.sleep(0.01)
                try:
                    yield
                finally:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _paid_proposal_rates(model: str) -> tuple[str, dict[str, float]] | None:
    """Return known per-million-token rates; unknown/suffixed models fail closed."""
    raw_model = str(model or "").strip().casefold()
    # Suffix modes can enable online search or provider variants with extra
    # charges. Free routes are handled before this function.
    if not raw_model or ":" in raw_model:
        return None
    try:
        from novelfinder.services.token_economy_telemetry_a1 import PRICE, canonical_model

        canonical = canonical_model(raw_model).casefold()
        rates = PRICE.get(canonical) or PAID_PROPOSAL_PRICE_OVERRIDES.get(canonical)
    except Exception:
        return None
    if not isinstance(rates, dict):
        return None
    try:
        input_rate = float(rates["input"])
        output_rate = float(rates["output"])
        cache_write_rate = float(rates.get("cache_write", input_rate))
    except (KeyError, TypeError, ValueError):
        return None
    if min(input_rate, output_rate, cache_write_rate) < 0:
        return None
    return canonical, {
        "input": input_rate,
        "output": output_rate,
        "input_reserved": max(input_rate, cache_write_rate),
    }


def reserve_paid_proposal_budget(
    directory: str | Path,
    *,
    model: str,
    system: str,
    user: str,
    max_tokens: int = MAX_PROPOSAL_OUTPUT_TOKENS,
    daily_budget_usd: float = DEFAULT_PAID_PROPOSAL_DAILY_BUDGET_USD,
) -> dict[str, Any]:
    """Atomically reserve a conservative worst-case amount in the feature journal."""
    priced = _paid_proposal_rates(model)
    if priced is None:
        return {"allowed": False, "reason": "unknown_model_cost"}
    canonical, rates = priced
    budget = max(0.0, float(daily_budget_usd or 0.0))
    if budget <= 0:
        return {"allowed": False, "reason": "paid_budget_not_authorized", "budget_usd": budget}
    # UTF-8 bytes conservatively bound tokenizer input units. Reserve before
    # calling the provider so a crash cannot hide an already-billed request.
    input_units = len(str(system).encode("utf-8")) + len(str(user).encode("utf-8"))
    output_units = max(0, min(MAX_PROPOSAL_OUTPUT_TOKENS, int(max_tokens)))
    estimate = (
        input_units * rates["input_reserved"] + output_units * rates["output"]
    ) / 1_000_000.0
    worst_case = round(estimate * 1.5, 10)
    day = datetime.now().astimezone().date().isoformat()
    journal = _journal_path(directory)
    try:
        with _journal_write_lock(journal.parent):
            events = _read_events(directory)
            reserved = sum(
                max(0.0, float(event.get("worst_case_usd") or 0.0))
                for event in events
                if event.get("event_type") == "paid_proposal_budget_reserved"
                and event.get("budget_day") == day
            )
            projected = round(reserved + worst_case, 10)
            if projected > budget:
                return {
                    "allowed": False,
                    "reason": "daily_paid_proposal_budget_exceeded",
                    "budget_usd": budget,
                    "reserved_usd": round(reserved, 10),
                    "worst_case_usd": worst_case,
                    "projected_usd": projected,
                }
            reservation_id = uuid.uuid4().hex
            event = {
                "schema_version": 1,
                "policy_version": POLICY_VERSION,
                "event_type": "paid_proposal_budget_reserved",
                "reservation_id": reservation_id,
                "budget_day": day,
                "observed_at": _utc_now(),
                "model": canonical[:160],
                "input_units": input_units,
                "max_output_tokens": output_units,
                "worst_case_usd": worst_case,
                "daily_budget_usd": budget,
                "fix_applied": False,
                **_closed_gates(),
            }
            packed = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            with journal.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(packed + "\n")
                stream.flush()
                os.fsync(stream.fileno())
    except (OSError, TimeoutError, ValueError, TypeError) as exc:
        return {"allowed": False, "reason": type(exc).__name__}
    return {
        "allowed": True,
        "reservation_id": reservation_id,
        "model": canonical,
        "worst_case_usd": worst_case,
        "reserved_usd": projected,
        "budget_usd": budget,
    }


def _clean_evidence(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    clean: dict[str, Any] = {}
    for key in ("reason", "omissions", "additions", "uncertainties", "source_facts", "candidate_facts"):
        item = value.get(key)
        if isinstance(item, str) and item.strip():
            clean[key] = item.strip()[:MAX_EVIDENCE_CHARS]
        elif isinstance(item, (list, tuple)):
            clean[key] = [str(part).strip()[:MAX_EVIDENCE_CHARS] for part in item[:12] if str(part).strip()]
    return clean


def make_issue_event(case: dict[str, Any], *, observed_at: str | None = None) -> dict[str, Any]:
    if not isinstance(case, dict):
        raise ValueError("invalid_case")
    source = case.get("source", "")
    candidate = case.get("candidate", case.get("current_translation", ""))
    if not isinstance(source, str) or not isinstance(candidate, str):
        raise ValueError("invalid_case_text")
    issues = case.get("issue_codes", case.get("issues", []))
    if isinstance(issues, str):
        issues = [issues]
    if not isinstance(issues, (list, tuple)):
        raise ValueError("invalid_issue_codes")
    codes = list(dict.fromkeys(str(code).strip()[:120] for code in issues if str(code).strip()))[:20]
    if not codes:
        raise ValueError("issue_required")
    source_hash, candidate_hash = _sha(source), _sha(candidate)
    case_id = str(case.get("case_id", case.get("id", ""))).strip()[:200]
    if not case_id:
        case_id = _stable_json_hash([source_hash, candidate_hash, codes])[:32]
    event_id = _stable_json_hash([POLICY_VERSION, case_id, source_hash, candidate_hash, codes])
    source_complete = len(source) <= MAX_TEXT_CHARS
    candidate_complete = len(candidate) <= MAX_TEXT_CHARS
    source_text = source if source_complete else source[:MAX_TEXT_CHARS]
    candidate_text = candidate if candidate_complete else candidate[:MAX_TEXT_CHARS]
    event = {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "event_type": "issue_observed",
        "event_id": event_id,
        "observed_at": observed_at or _utc_now(),
        "case_id": case_id,
        "domain": "translation",
        "source_sha256": source_hash,
        "candidate_sha256": candidate_hash,
        "source_text": source_text,
        "candidate_text": candidate_text,
        "source_complete": source_complete,
        "candidate_complete": candidate_complete,
        "issue_codes": codes,
        "target_language": str(case.get("target_language") or "")[:80],
        "evidence": _clean_evidence(case.get("judge_evidence", case.get("evidence"))),
        "state": "proposal_pending",
        "attempt_count": 0,
        "fix_applied": False,
        **_closed_gates(),
    }
    return event


def record_translation_issues(
    cases: list[dict[str, Any]], *, directory: str | Path | None = None,
) -> dict[str, Any]:
    """Persist every rejected/inconclusive case in append-only batches of 40."""
    if not isinstance(cases, list) or len(cases) > MAX_TOTAL_ISSUE_ITEMS:
        raise ValueError("translation_issue_limit_exceeded")
    events = []
    invalid = 0
    for case in cases:
        try:
            events.append(make_issue_event(case))
        except (TypeError, ValueError):
            invalid += 1
    journal_directory = directory or default_journal_directory()
    path = _journal_path(journal_directory)
    recorded = 0
    batch_count = 0
    batch_failures: list[dict[str, Any]] = []
    for offset in range(0, len(events), MAX_BATCH_ITEMS):
        batch = events[offset:offset + MAX_BATCH_ITEMS]
        try:
            _append_events(journal_directory, batch)
        except Exception as exc:
            failed_items = len(events) - recorded
            failure = {
                "batch_index": batch_count,
                "batch_items": len(batch),
                "failed_items": failed_items,
                "error_type": type(exc).__name__,
            }
            batch_failures.append(failure)
            try:
                record_agent_fault(
                    journal_directory,
                    error=exc,
                    cycle=batch_count + 1,
                    phase="translation_issue_journal_batch",
                )
            except Exception:
                pass
            break
        recorded += len(batch)
        batch_count += 1
    return {
        "journal_path": str(path),
        "recorded": recorded,
        "invalid": invalid,
        "batch_count": batch_count,
        "batch_failures": batch_failures,
        "failed_items": sum(int(item["failed_items"]) for item in batch_failures),
        "append_only": True,
        "gates_opened": False,
    }


def segment_issue_cases(segments: list[Any]) -> list[dict[str, Any]]:
    """Convert rejected segments to bounded issue cases without changing them."""
    cases = []
    for index, segment in enumerate(segments):
        source = str(getattr(segment, "text", "") or "")
        candidate = str(getattr(segment, "translated_text", "") or "")
        acceptance = str(getattr(segment, "acceptance_status", "") or "").casefold()
        judge_status = str(getattr(segment, "semantic_judge_status", "") or "").casefold()
        issues = [str(issue).strip()[:120] for issue in (getattr(segment, "quality_issues", []) or []) if str(issue).strip()]
        if acceptance == "excluded":
            continue
        if not candidate:
            issues.append("missing_translation")
        if judge_status in {"rejected", "unavailable", "pending"}:
            issues.append("semantic_judge_" + judge_status)
        if acceptance not in {"accepted", "excluded"} and not issues:
            issues.append("translation_not_accepted")
        if not issues:
            continue
        evidence = getattr(segment, "semantic_judge_evidence", {})
        cases.append({
            "case_id": str(getattr(segment, "id", index + 1)),
            "source": source,
            "candidate": candidate,
            "issue_codes": list(dict.fromkeys(issues)),
            "target_language": str(getattr(segment, "target_language", "") or ""),
            "judge_evidence": evidence,
        })
        if len(cases) >= MAX_TOTAL_ISSUE_ITEMS:
            break
    return cases


def _read_events(directory: str | Path) -> list[dict[str, Any]]:
    path = _journal_path(directory)
    if not path.exists():
        return []
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("journal_read_limit_exceeded")
    result = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if len(line) > 70 * 1024:
                continue
            try:
                value = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(value, dict):
                result.append(value)
    return result


def pending_issue_events(directory: str | Path) -> list[dict[str, Any]]:
    """Return unresolved issues while keeping every journal record intact."""
    latest_observation: dict[str, dict[str, Any]] = {}
    latest_resolution: dict[str, dict[str, Any]] = {}
    for event in _read_events(directory):
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            continue
        if event.get("event_type") == "issue_observed":
            latest_observation[event_id] = event
        elif event.get("event_type") in {"repair_proposed", "repair_attempt_failed", "repair_escalated"}:
            latest_resolution[event_id] = event
    pending = []
    now = time.time()
    for event_id, event in latest_observation.items():
        resolution = latest_resolution.get(event_id)
        if resolution is None:
            pending.append(event)
            continue
        state = resolution.get("state")
        attempts = resolution.get("attempt_count", 0)
        retry_after = resolution.get("retry_after_epoch", 0)
        if state in {"proposal_pending_official_gates", "proposal_failed_escalated", "case_content_incomplete_escalated"}:
            continue
        if state != "provider_unavailable" and type(attempts) is int and attempts >= MAX_PROPOSAL_ATTEMPTS:
            continue
        if isinstance(retry_after, (int, float)) and float(retry_after) > now:
            continue
        pending.append(event)
    return pending


def learned_regression_cases(
    directory: str | Path, *, max_items: int = MAX_BATCH_ITEMS,
) -> list[dict[str, Any]]:
    """Replay locally verified proposals as signal-only probes, never approvals."""
    limit = max(0, min(MAX_BATCH_ITEMS, int(max_items)))
    if limit == 0:
        return []
    observations: dict[str, dict[str, Any]] = {}
    resolutions: dict[str, dict[str, Any]] = {}
    for event in _read_events(directory):
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            continue
        if event.get("event_type") == "issue_observed":
            observations[event_id] = event
        elif event.get("event_type") in {"repair_proposed", "repair_attempt_failed", "repair_escalated"}:
            resolutions[event_id] = event
    cases = []
    for event_id, resolution in resolutions.items():
        observation = observations.get(event_id, {})
        verification = resolution.get("verification")
        if (
            resolution.get("event_type") != "repair_proposed"
            or resolution.get("state") != "proposal_pending_official_gates"
            or not isinstance(verification, dict)
            or verification.get("passed") is not True
            or verification.get("validator") != "translation_review_signals"
            or observation.get("source_complete") is not True
            or not isinstance(observation.get("source_text"), str)
            or not isinstance(resolution.get("proposed_translation"), str)
        ):
            continue
        candidate = resolution["proposed_translation"].strip()
        source = observation["source_text"]
        if not candidate or len(candidate) > MAX_TEXT_CHARS or not source:
            continue
        cases.append({
            "id": "learned-repair-" + event_id[:24],
            "source": source,
            "candidate": candidate,
            "target_language": observation.get("target_language", ""),
            "should_flag": False,
            "probe_scope": "deterministic_signals_only",
        })
    return cases[-limit:]


def resolve_pending_once(
    directory: str | Path,
    *,
    proposer: Callable[[dict[str, Any]], Any] | None,
    verifier: Callable[[str, str, dict[str, Any]], Any],
    max_items: int = 5,
) -> dict[str, Any]:
    """Ask an available GPT/Claude-compatible client for proposals, then verify.

    The result is stored as a candidate only. It never replaces source files,
    accepted translations, queues, or approval flags.
    """
    limit = max(0, min(MAX_BATCH_ITEMS, int(max_items)))
    pending = pending_issue_events(directory)
    if proposer is None:
        return {"status": "waiting_for_provider", "pending": len(pending), "processed": 0, **_closed_gates()}
    events_by_id = {
        str(event.get("event_id")): event for event in _read_events(directory)
        if event.get("event_type") in {"repair_proposed", "repair_attempt_failed", "repair_escalated"}
    }
    outcomes = []
    for issue in pending[:limit]:
        event_id = str(issue.get("event_id") or "")
        previous = events_by_id.get(event_id, {})
        previous_attempts = previous.get("attempt_count", 0)
        attempts = (previous_attempts if type(previous_attempts) is int and previous_attempts >= 0 else 0) + 1
        common = {
            "schema_version": 1,
            "policy_version": POLICY_VERSION,
            "event_type": "repair_attempt_failed",
            "event_id": event_id,
            "observed_at": _utc_now(),
            "case_id": issue.get("case_id", ""),
            "attempt_count": attempts,
            "fix_applied": False,
            **_closed_gates(),
        }
        if issue.get("source_complete") is not True or issue.get("candidate_complete") is not True:
            outcome = {
                **common,
                "event_type": "repair_escalated",
                "state": "case_content_incomplete_escalated",
                "retry_after_epoch": 0,
            }
            _append_events(directory, [outcome])
            outcomes.append(outcome)
            continue
        try:
            proposed = proposer(issue)
            if not isinstance(proposed, dict):
                raise ValueError("proposal_must_be_object")
            candidate = proposed.get("proposed_translation", proposed.get("candidate"))
            diagnosis = proposed.get("diagnosis", "")
            tests = proposed.get("regression_tests", [])
            if not isinstance(candidate, str) or not candidate.strip() or len(candidate) > MAX_TEXT_CHARS:
                raise ValueError("proposal_translation_invalid")
            if candidate.strip() == str(issue.get("candidate_text") or "").strip():
                raise ValueError("proposal_unchanged")
            if not isinstance(diagnosis, str) or not isinstance(tests, list) or len(tests) > 10:
                raise ValueError("proposal_metadata_invalid")
            check = verifier(str(issue["source_text"]), candidate.strip(), issue)
            verified = check is True or (isinstance(check, dict) and check.get("passed") is True)
            if not isinstance(check, (bool, dict)):
                check = {"passed": False, "reason": "verifier_output_invalid"}
                verified = False
            state = "proposal_pending_official_gates" if verified else "proposal_failed_retryable"
            outcome = {
                **common,
                "event_type": "repair_proposed" if verified else (
                    "repair_escalated" if attempts >= MAX_PROPOSAL_ATTEMPTS else "repair_attempt_failed"
                ),
                "state": state,
                "diagnosis": diagnosis[:2000],
                "proposed_translation": candidate.strip(),
                "proposed_sha256": _sha(candidate.strip()),
                "regression_tests": [str(test)[:500] for test in tests if isinstance(test, str)][:10],
                "verification": check if isinstance(check, dict) else {"passed": bool(check)},
                "retry_after_epoch": 0 if verified or attempts >= MAX_PROPOSAL_ATTEMPTS else time.time() + 300,
            }
        except Exception as exc:  # independent cases continue after one provider/validator failure
            provider_unavailable = isinstance(exc, ProviderUnavailable)
            escalated = attempts >= MAX_PROPOSAL_ATTEMPTS and not provider_unavailable
            outcome = {
                **common,
                "event_type": "repair_attempt_failed" if provider_unavailable or not escalated else "repair_escalated",
                "state": "provider_unavailable" if provider_unavailable else (
                    "proposal_failed_escalated" if escalated else "proposal_failed_retryable"
                ),
                "error_type": type(exc).__name__,
                "error_code": str(exc)[:120] if provider_unavailable else "",
                "retry_after_epoch": (
                    time.time() + DEFAULT_INTERVAL_SECONDS
                    if provider_unavailable else (0 if escalated else time.time() + 300)
                ),
            }
        _append_events(directory, [outcome])
        outcomes.append(outcome)
    return {
        "status": "processed" if outcomes else "no_pending_cases",
        "pending": len(pending),
        "processed": len(outcomes),
        "outcomes": outcomes,
        **_closed_gates(),
    }


def chat_proposer(
    client: Any,
    *,
    paid_authorized: bool = False,
    journal_directory: str | Path | None = None,
    daily_budget_usd: float = DEFAULT_PAID_PROPOSAL_DAILY_BUDGET_USD,
) -> Callable[[dict[str, Any]], dict[str, Any]] | None:
    """Adapt a free model or an explicitly authorized, budgeted paid model."""
    if client is None or not callable(getattr(client, "chat_text", None)):
        return None
    model = str(getattr(client, "model", "")).strip()
    normalized_model = model.casefold()
    is_free = normalized_model == "openrouter/free" or normalized_model.endswith(":free")
    if not is_free and (not paid_authorized or _paid_proposal_rates(model) is None):
        return None

    def propose(issue: dict[str, Any]) -> dict[str, Any]:
        context = {
            "source": issue.get("source_text", ""),
            "current_translation": issue.get("candidate_text", ""),
            "target_language": issue.get("target_language", ""),
            "issue_codes": issue.get("issue_codes", []),
            "judge_evidence": issue.get("evidence", {}),
        }
        prompt = (
            "Diagnostique esta falha de tradução e proponha uma correção separada. "
            "Não afirme que a correção foi aprovada ou aplicada. Preserve números, moeda, "
            "negação, relações e conteúdo sustentados pela fonte. Se faltar evidência, responda "
            "com proposed_translation vazio. Retorne somente JSON com diagnosis, "
            "proposed_translation e regression_tests (lista de strings).\n"
            + json.dumps(context, ensure_ascii=False, sort_keys=True)
        )
        if not is_free:
            budget = reserve_paid_proposal_budget(
                journal_directory or default_journal_directory(),
                model=model,
                system="Agente de reparo de tradução. Você propõe; um verificador independente decide.",
                user=prompt,
                max_tokens=MAX_PROPOSAL_OUTPUT_TOKENS,
                daily_budget_usd=daily_budget_usd,
            )
            if budget.get("allowed") is not True:
                raise ProviderUnavailable(str(budget.get("reason") or "paid_budget_unavailable"))
        try:
            response, _metadata = client.chat_text(
                system="Agente de reparo de tradução. Você propõe; um verificador independente decide.",
                user=prompt,
                max_tokens=MAX_PROPOSAL_OUTPUT_TOKENS,
                temperature=0,
            )
        except Exception as exc:
            raise ProviderUnavailable(type(exc).__name__) from exc
        payload = str(response or "").strip()
        if not payload:
            raise ProviderUnavailable("empty_provider_response")
        if payload.startswith("```"):
            payload = payload.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        parsed = json.loads(payload)
        if not isinstance(parsed, dict):
            raise ValueError("proposal_json_not_object")
        return parsed

    return propose


def default_verifier(source: str, candidate: str, issue: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic translation signals only; official judge remains separate."""
    try:
        from novelfinder.services.translation_review_signals import review_signals
        signals = review_signals(source, candidate, target_language=str(issue.get("target_language") or ""))
    except Exception as exc:
        return {"passed": False, "reason": "local_validator_unavailable", "error_type": type(exc).__name__}
    return {"passed": not bool(signals), "remaining_signals": list(signals)[:20], "validator": "translation_review_signals"}


def audit_probe_cases(
    cases: list[dict[str, Any]] | tuple[dict[str, Any], ...] = DEFAULT_PROBE_CASES,
    *,
    signals_fn: Callable[[str, str, str], list[str]] | None = None,
    sla_seconds: float = DEFAULT_SLA_SECONDS,
) -> dict[str, Any]:
    """Audit synthetic source/candidate pairs without model or network access."""
    if not isinstance(cases, (list, tuple)) or len(cases) > MAX_BATCH_ITEMS:
        raise ValueError("batch_limit_40")
    if signals_fn is None:
        from novelfinder.services.translation_review_signals import review_signals
        signals_fn = lambda source, candidate, target: review_signals(source, candidate, target_language=target)
    started = time.perf_counter()
    rows = []
    for index, case in enumerate(cases):
        try:
            issues = list(signals_fn(str(case["source"]), str(case["candidate"]), str(case.get("target_language") or "")))
            observed = bool(issues)
            expected = bool(case["should_flag"])
            state = "pass" if observed == expected else "fail"
            error_type = ""
        except Exception as exc:
            issues, state, error_type = [], "inconclusive", type(exc).__name__
            observed = None
        rows.append({
            "case_id": str(case.get("id") or f"probe-{index}"),
            "expected_issue": bool(case.get("should_flag")),
            "observed_issue": observed,
            "issues": issues[:20],
            "status": state,
            "error_type": error_type,
        })
    elapsed = time.perf_counter() - started
    return {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "items": len(rows),
        "elapsed_seconds": elapsed,
        "sla_seconds": max(0.001, float(sla_seconds)),
        "within_budget": elapsed < max(0.001, float(sla_seconds)),
        "passed": sum(row["status"] == "pass" for row in rows),
        "failed": sum(row["status"] == "fail" for row in rows),
        "inconclusive": sum(row["status"] == "inconclusive" for row in rows),
        "rows": rows,
        **_closed_gates(),
    }


def idle_snapshot_allows_run(snapshot: Any, *, now_epoch: float | None = None, max_age_seconds: float = 45.0) -> bool:
    if not isinstance(snapshot, dict) or snapshot.get("status") != "verified":
        return False
    try:
        observed_at = float(snapshot["observed_at_epoch"])
        now = time.time() if now_epoch is None else float(now_epoch)
    except (KeyError, TypeError, ValueError):
        return False
    if observed_at > now + 1.0 or now - observed_at > max(1.0, max_age_seconds):
        return False
    counts = snapshot.get("active_counts")
    if not isinstance(counts, dict):
        return False
    for field in IDLE_COUNT_FIELDS:
        value = counts.get(field)
        if type(value) is not int or value < 0 or value != 0:
            return False
    return True


def _readonly_query(database: Path, sql: str) -> list[tuple[Any, ...]]:
    uri = f"file:{database.resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=1.0)
    try:
        connection.execute("PRAGMA query_only=ON")
        return list(connection.execute(sql))
    finally:
        connection.close()


def read_only_activity_snapshot(project_root: str | Path, *, now_epoch: float | None = None) -> dict[str, Any]:
    """Check durable jobs and full-cycle runs using read-only SQLite connections."""
    root = Path(project_root).resolve()
    stamp = time.time() if now_epoch is None else float(now_epoch)
    jobs_db = root / "data" / "job_server" / "jobs.sqlite"
    if not jobs_db.is_file():
        return {"status": "unknown", "reason": "job_state_database_missing", "active_counts": {}}
    try:
        rows = _readonly_query(jobs_db, "SELECT lower(state), lower(kind), COUNT(*) FROM jobs GROUP BY lower(state), lower(kind)")
        active_rows = [row for row in rows if str(row[0]) in ACTIVE_JOB_STATES]
        active_jobs = sum(int(row[2]) for row in active_rows)
        by_kind = {str(row[1]): int(row[2]) for row in active_rows}
        active_translations = sum(count for kind, count in by_kind.items() if "translat" in kind)
        active_dubbing = sum(count for kind, count in by_kind.items() if "dub" in kind)
        active_tts = sum(count for kind, count in by_kind.items() if "tts" in kind or "voice" in kind)
        active_workers = sum(int(row[2]) for row in active_rows if str(row[0]) == "running")
        pending_queue = sum(int(row[2]) for row in active_rows if str(row[0]) in {"queued", "waiting_resource", "paused"})
        active_full_cycle_runs = 0
        analysis_dir = root / "data" / "analyses"
        if analysis_dir.is_dir():
            for database in analysis_dir.glob("*/full_cycle.sqlite"):
                try:
                    run_rows = _readonly_query(database,
                        "SELECT lower(status), COUNT(*) FROM full_cycle_runs GROUP BY lower(status)")
                except sqlite3.Error:
                    return {"status": "unknown", "reason": "full_cycle_state_unreadable", "active_counts": {}}
                active_full_cycle_runs += sum(
                    int(count) for state, count in run_rows if str(state) not in TERMINAL_RUN_STATES
                )
        with _ACTIVE_TRANSLATIONS_LOCK:
            in_process_translations = _ACTIVE_TRANSLATIONS
        counts = {
            "active_jobs": active_jobs,
            "active_full_cycle_runs": active_full_cycle_runs,
            "active_translations": max(active_translations, in_process_translations),
            "active_dubbing": active_dubbing,
            "active_tts": active_tts,
            "active_workers": active_workers,
            "pending_queue": pending_queue,
        }
        return {"status": "verified", "reason": "read_only_job_and_cycle_snapshot", "observed_at_epoch": stamp, "active_counts": counts}
    except (OSError, sqlite3.Error, TypeError, ValueError) as exc:
        return {"status": "unknown", "reason": type(exc).__name__, "observed_at_epoch": stamp, "active_counts": {}}


def run_idle_cycle(
    snapshot: dict[str, Any],
    *,
    project_root: str | Path,
    journal_directory: str | Path | None = None,
    cases: list[dict[str, Any]] | tuple[dict[str, Any], ...] = DEFAULT_PROBE_CASES,
    audit_fn: Callable[[Any], dict[str, Any]] = audit_probe_cases,
    proposer: Callable[[dict[str, Any]], Any] | None = None,
    verifier: Callable[[str, str, dict[str, Any]], Any] = default_verifier,
) -> dict[str, Any]:
    if not idle_snapshot_allows_run(snapshot):
        return {"status": "skipped_not_verified_idle", "audited": 0, "recorded": 0, **_closed_gates()}
    started = time.perf_counter()
    directory = Path(journal_directory) if journal_directory else default_journal_directory()
    batch = list(cases[:MAX_BATCH_ITEMS])
    learned_cases = learned_regression_cases(
        directory, max_items=max(0, MAX_BATCH_ITEMS - len(batch))
    )
    existing_ids = {str(case.get("id")) for case in batch if isinstance(case, dict)}
    batch.extend(case for case in learned_cases if str(case.get("id")) not in existing_ids)
    report = audit_fn(batch)
    if not isinstance(report, dict) or not isinstance(report.get("rows"), list):
        return {"status": "audit_contract_invalid", "audited": 0, "recorded": 0, **_closed_gates()}
    issue_cases = []
    by_id = {str(case.get("id")): case for case in batch if isinstance(case, dict)}
    for row in report["rows"]:
        if not isinstance(row, dict) or row.get("status") == "pass":
            continue
        source_case = by_id.get(str(row.get("case_id")), {})
        code = "translation_probe_inconclusive" if row.get("status") == "inconclusive" else "translation_probe_regression"
        issue_cases.append({
            "case_id": str(row.get("case_id") or "unknown"),
            "source": str(source_case.get("source") or ""),
            "candidate": str(source_case.get("candidate") or ""),
            "target_language": str(source_case.get("target_language") or ""),
            "issue_codes": [code, *[str(issue) for issue in row.get("issues", [])[:10]]],
            "evidence": {"expected_issue": row.get("expected_issue"), "observed_issue": row.get("observed_issue"), "error_type": row.get("error_type", "")},
        })
    recorded = record_translation_issues(issue_cases, directory=directory) if issue_cases else {"recorded": 0}
    if report.get("within_budget") is not True:
        resolution = {"status": "not_run_audit_inconclusive", "processed": 0, **_closed_gates()}
    elif proposer:
        # A new job may have arrived while the local synthetic scan was running.
        fresh = read_only_activity_snapshot(project_root)
        if idle_snapshot_allows_run(fresh):
            resolution = resolve_pending_once(directory, proposer=proposer, verifier=verifier, max_items=1)
        else:
            resolution = {"status": "skipped_became_busy", "processed": 0, **_closed_gates()}
    else:
        resolution = {"status": "waiting_for_provider", "processed": 0, **_closed_gates()}
    elapsed = time.perf_counter() - started
    return {
        "status": "completed" if report.get("within_budget") is True else "audit_over_budget_inconclusive",
        "audited": len(report.get("rows") or []),
        "learned_probes": len(learned_cases),
        "audit_scope": "local_deterministic_signals_only",
        "audit_passed": report.get("passed", 0),
        "audit_failed": report.get("failed", 0),
        "audit_inconclusive": report.get("inconclusive", 0),
        "audit_seconds": report.get("elapsed_seconds"),
        "recorded": recorded.get("recorded", 0),
        "resolver": resolution,
        "elapsed_seconds": elapsed,
        "workflow_continues": True,
        **_closed_gates(),
    }


def record_agent_fault(
    directory: str | Path | None, *, error: BaseException, cycle: int, phase: str = "idle_cycle",
) -> dict[str, Any]:
    """Append a separate, redacted agent fault record without touching issue states."""
    observed_at = _utc_now()
    event = {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "event_type": "agent_fault",
        "fault_id": _stable_json_hash([POLICY_VERSION, observed_at, int(cycle), str(phase)])[:32],
        "observed_at": observed_at,
        "cycle": max(0, int(cycle)),
        "phase": str(phase)[:80],
        "error_type": type(error).__name__[:120],
        **_closed_gates(),
    }
    path = _append_events(directory or default_journal_directory(), [event])
    return {"recorded": True, "fault_id": event["fault_id"], "journal_path": str(path)}


def run_idle_loop(
    stop_event: threading.Event,
    *,
    project_root: str | Path,
    journal_directory: str | Path | None = None,
    snapshot_fn: Callable[[], dict[str, Any]] | None = None,
    cases: list[dict[str, Any]] | tuple[dict[str, Any], ...] = DEFAULT_PROBE_CASES,
    proposer_fn: Callable[[], Callable[[dict[str, Any]], Any] | None] | None = None,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    max_cycles: int | None = None,
    wait_fn: Callable[[float], Any] | None = None,
    wake_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Poll safely until stopped and retain only the latest cycle results.

    Long-lived app threads must not grow their in-memory result history without
    bound. Fault details remain in the append-only journal. With a wake event,
    stop and wake signals are checked at most one second apart.
    """
    wait = wait_fn or stop_event.wait
    snapshot_reader = snapshot_fn or (lambda: read_only_activity_snapshot(project_root))
    results = []
    cycles = 0
    first_cycle = True
    while not stop_event.is_set() and (max_cycles is None or cycles < max_cycles):
        if not first_cycle:
            timeout = max(0.0, float(interval_seconds))
            if wake_event is None:
                if wait(timeout) and stop_event.is_set():
                    break
            else:
                deadline = time.monotonic() + timeout
                while not stop_event.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    slice_timeout = min(remaining, 1.0)
                    if wait_fn is None:
                        awakened = wake_event.wait(slice_timeout)
                    elif remaining <= 0.01:
                        # Windows event waits can return a few milliseconds
                        # early. Finish only that small tail on the event so
                        # the scheduler is not called twice at one boundary.
                        awakened = wake_event.wait(remaining)
                    else:
                        wait_started = time.monotonic()
                        wait_signaled = bool(wait_fn(slice_timeout))
                        wait_elapsed = time.monotonic() - wait_started
                        awakened = wait_signaled or wake_event.is_set()
                        if not awakened:
                            remaining_slice = max(0.0, slice_timeout - wait_elapsed)
                            if remaining_slice > 0:
                                awakened = wake_event.wait(remaining_slice)
                    if stop_event.is_set():
                        break
                    if awakened:
                        # Serialize wake clearing with provider refreshes. If a
                        # refresh lands after this point, its signal remains set.
                        with _START_LOCK:
                            wake_event.clear()
                        break
                if stop_event.is_set():
                    break
        first_cycle = False
        cycles += 1
        try:
            snapshot = snapshot_reader()
            if stop_event.is_set():
                break
            proposer = proposer_fn() if proposer_fn else None
            if stop_event.is_set():
                break
            result = run_idle_cycle(
                snapshot,
                project_root=project_root,
                journal_directory=journal_directory,
                cases=cases,
                proposer=proposer,
            )
            results.append(result)
        except Exception as exc:
            try:
                fault = record_agent_fault(journal_directory, error=exc, cycle=cycles)
            except Exception as journal_exc:
                fault = {"recorded": False, "journal_error_type": type(journal_exc).__name__}
            results.append({
                "status": "cycle_failed",
                "error_type": type(exc).__name__,
                "fault_recorded": fault.get("recorded", False),
                **_closed_gates(),
            })
        if len(results) > MAX_IDLE_RESULT_HISTORY:
            del results[:-MAX_IDLE_RESULT_HISTORY]
    return results


_PROPOSER_UNSET = object()


def start_idle_agent(
    project_root: str | Path,
    *,
    proposer_client: Any = _PROPOSER_UNSET,
    paid_authorized: bool = False,
    paid_proposal_daily_budget_usd: float = DEFAULT_PAID_PROPOSAL_DAILY_BUDGET_USD,
    journal_directory: str | Path | None = None,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
) -> bool:
    """Start one daemon thread per process; callers may refresh the provider later."""
    global _AGENT_THREAD, _AGENT_ROOT, _AGENT_PROPOSER
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    root = Path(project_root).resolve()
    with _START_LOCK:
        _AGENT_ROOT = root
        if proposer_client is not _PROPOSER_UNSET:
            _AGENT_PROPOSER = chat_proposer(
                proposer_client,
                paid_authorized=paid_authorized,
                journal_directory=journal_directory,
                daily_budget_usd=paid_proposal_daily_budget_usd,
            )
        if _AGENT_THREAD is not None and _AGENT_THREAD.is_alive():
            if proposer_client is not _PROPOSER_UNSET:
                _AGENT_WAKE.set()
            return False
        _AGENT_STOP.clear()
        _AGENT_WAKE.clear()
        thread = threading.Thread(
            target=run_idle_loop,
            kwargs={
                "stop_event": _AGENT_STOP,
                "project_root": root,
                "journal_directory": journal_directory,
                "proposer_fn": lambda: _AGENT_PROPOSER,
                "interval_seconds": interval_seconds,
                "wake_event": _AGENT_WAKE,
            },
            name="novelfinder-translation-quality-idle-agent",
            daemon=True,
        )
        _AGENT_THREAD = thread
        thread.start()
        return True


def stop_idle_agent_for_tests(timeout: float = 1.0) -> None:
    """Test hook; production callers must not use it to stop application work."""
    global _AGENT_THREAD
    _AGENT_STOP.set()
    _AGENT_WAKE.set()
    thread = _AGENT_THREAD
    if thread is not None and thread.is_alive():
        thread.join(max(0.0, timeout))
    if thread is None or not thread.is_alive():
        _AGENT_THREAD = None

