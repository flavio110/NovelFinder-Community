from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import ast
import collections
import importlib
import importlib.util
import inspect
import re
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Deque

VERSION = "A1.7.4-simultaneous-translation-quality-retries"
ROOT = derive_project_root()


def _normalize_text(text: str) -> str:
    return " ".join(str(text or "").replace("\u3000", " ").split()).strip()


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x30FF
        or 0xAC00 <= cp <= 0xD7AF
    )


def _contains_cjk(text: str) -> bool:
    return any(_is_cjk_char(ch) for ch in str(text or ""))


def linguistic_units(text: str) -> list[str]:
    text = _normalize_text(text)
    if not text:
        return []
    out: list[str] = []
    token: list[str] = []
    for ch in text:
        if _is_cjk_char(ch):
            if token:
                word = "".join(token).strip()
                if word:
                    out.append(word)
                token.clear()
            out.append(ch)
        elif ch.isalnum() or ch in "'-_ÀÁÂÃÄÅàáâãäåÈÉÊËèéêëÌÍÎÏìíîïÒÓÔÕÖòóôõöÙÚÛÜùúûüÇçÑñ":
            token.append(ch)
        else:
            if token:
                word = "".join(token).strip()
                if word:
                    out.append(word)
                token.clear()
    if token:
        word = "".join(token).strip()
        if word:
            out.append(word)
    return out


def ends_with_boundary(text: str) -> bool:
    value = str(text or "").rstrip()
    return bool(value) and value[-1] in ".!?;:。！？；：，、"


def estimate_reorder_risk(source_language: str, target_language: str) -> float:
    src = str(source_language or "").casefold()
    tgt = str(target_language or "").casefold()
    src_cjk = src.startswith(("zh", "ja", "ko"))
    tgt_cjk = tgt.startswith(("zh", "ja", "ko"))
    if src.startswith("zh") and tgt.startswith(("pt", "en", "es", "fr")):
        return 0.85
    if src_cjk != tgt_cjk:
        return 0.75
    return 0.35


from novelfinder.services.universal_math_operators_a112042 import op_a811f31f7e79 as _a112042_0_1f7e79
def deadline_slack_seconds(deadline_monotonic: float, now_monotonic: float, estimated_processing_seconds: float) -> float: return _a112042_0_1f7e79(deadline_monotonic, now_monotonic, estimated_processing_seconds)


from novelfinder.services.universal_math_operators_a11204 import ewma as _a11204_ewma_80
def ewma(previous: float | None, value: float, alpha: float=0.2) -> float: return _a11204_ewma_80(previous, value, alpha)


@dataclass(slots=True)
class WaitKDecision:
    k: int
    base_k: int
    confidence: float
    reorder_risk: float
    backlog_units: int
    slack_seconds: float
    final: bool
    boundary: bool
    reasons: list[str] = field(default_factory=list)


class AdaptiveWaitKController:
    def __init__(self, *, base_k: int = 4, min_k: int = 1, max_k: int = 8) -> None:
        self.base_k = max(1, int(base_k))
        self.min_k = max(1, int(min_k))
        self.max_k = max(self.min_k, int(max_k))

    def choose(
        self,
        *,
        source_language: str,
        target_language: str,
        confidence: float = 1.0,
        backlog_units: int = 0,
        slack_seconds: float = 2.0,
        final: bool = False,
        boundary: bool = False,
    ) -> WaitKDecision:
        risk = estimate_reorder_risk(source_language, target_language)
        k = self.base_k
        reasons = [f"base={k}"]

        if risk >= 0.70:
            k += 1
            reasons.append("reorder_risk+1")

        confidence = max(0.0, min(1.0, float(confidence)))
        if confidence >= 0.92:
            k -= 1
            reasons.append("high_confidence-1")
        elif confidence < 0.60:
            k += 2
            reasons.append("low_confidence+2")
        elif confidence < 0.78:
            k += 1
            reasons.append("medium_confidence+1")

        if boundary:
            k -= 1
            reasons.append("boundary-1")

        backlog_units = max(0, int(backlog_units))
        if backlog_units >= 10:
            k -= 2
            reasons.append("large_backlog-2")
        elif backlog_units >= 6:
            k -= 1
            reasons.append("backlog-1")

        slack_seconds = float(slack_seconds)
        if final:
            k = self.min_k
            reasons.append("final=min")
        elif slack_seconds <= 0.35:
            k = self.min_k
            reasons.append("critical_deadline=min")
        elif slack_seconds <= 0.80:
            k = min(k, 2)
            reasons.append("tight_deadline<=2")
        elif slack_seconds <= 1.30:
            k = min(k, 3)
            reasons.append("deadline<=3")

        k = max(self.min_k, min(self.max_k, k))
        return WaitKDecision(
            k=k,
            base_k=self.base_k,
            confidence=confidence,
            reorder_risk=risk,
            backlog_units=backlog_units,
            slack_seconds=slack_seconds,
            final=bool(final),
            boundary=bool(boundary),
            reasons=reasons,
        )


@dataclass(slots=True)
class TranslationRequest:
    request_id: int
    utterance_id: int
    source_language: str
    target_language: str
    source_text: str
    source_units: int
    wait_k: int
    final: bool
    reason: str
    created_monotonic: float
    deadline_monotonic: float
    estimated_translation_seconds: float
    slack_seconds: float
    source_confidence: float
    context_before: str = ""
    context_after: str = ""
    retry_attempt: int = 0
    rejected_candidates: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class TranslationUpdate:
    request_id: int
    utterance_id: int
    source_text: str
    translated_hypothesis: str
    committed_translation: str
    committed_delta: str
    revisable_translation_tail: str
    final: bool
    stale_result: bool
    correction_required: bool
    translation_seconds: float
    translation_rtf_like: float
    quality_decision: str = "pending"
    quality_reason: str = ""
    quality_candidate_sha256: str = ""
    quality_cache_hit: bool = False


@dataclass(slots=True)
class TranslationMetrics:
    source_updates: int = 0
    requests_emitted: int = 0
    requests_coalesced: int = 0
    results_received: int = 0
    stale_results_ignored: int = 0
    committed_updates: int = 0
    corrections_required: int = 0
    final_translations: int = 0
    first_request_latency_ms: float | None = None
    first_translation_latency_ms: float | None = None
    first_stable_target_latency_ms: float | None = None
    translation_latency_ewma_ms: float | None = None


def _longest_common_prefix(values: list[str]) -> str:
    if not values:
        return ""
    prefix = values[0]
    for item in values[1:]:
        n = min(len(prefix), len(item))
        i = 0
        while i < n and prefix[i] == item[i]:
            i += 1
        prefix = prefix[:i]
        if not prefix:
            break
    return prefix


def _safe_target_boundary(prefix: str) -> str:
    raw = str(prefix or "")
    if not raw.strip():
        return ""
    if _contains_cjk(raw):
        return raw.rstrip()
    if raw[-1].isspace():
        return raw.rstrip()
    candidate = raw.rstrip()
    boundary = -1
    for i, ch in enumerate(candidate):
        if ch.isspace() or ch in ".,!?;:。！？；：，、":
            boundary = i + 1
    if boundary <= 0:
        return ""
    return candidate[:boundary].rstrip()


class StableTargetTracker:
    def __init__(self, agreement_hypotheses: int = 2) -> None:
        self.agreement_hypotheses = max(2, int(agreement_hypotheses))
        self.history: Deque[str] = collections.deque(
            maxlen=self.agreement_hypotheses
        )
        self.committed = ""
        self.latest = ""

    def update(
        self,
        text: str,
        *,
        final: bool = False,
    ) -> tuple[str, str, str, bool]:
        text = _normalize_text(text)
        self.latest = text
        self.history.append(text)
        correction = bool(
            self.committed
            and text
            and not text.startswith(self.committed)
        )
        delta = ""

        if final:
            if not self.committed:
                self.committed = text
                delta = text
            elif text.startswith(self.committed):
                rest = text[len(self.committed):].lstrip()
                if rest:
                    sep = "" if self.committed.endswith(
                        (" ", ".", "!", "?", "。", "！", "？")
                    ) else " "
                    self.committed = (self.committed + sep + rest).strip()
                    delta = rest
            tail = text if correction else ""
            return self.committed, delta, tail, correction

        if len(self.history) >= self.agreement_hypotheses and not correction:
            prefix = _safe_target_boundary(
                _longest_common_prefix(list(self.history))
            )
            if prefix.startswith(self.committed) and len(prefix) > len(self.committed):
                delta = prefix[len(self.committed):].lstrip()
                self.committed = prefix

        if text.startswith(self.committed):
            tail = text[len(self.committed):].lstrip()
        else:
            tail = text
        return self.committed, delta, tail, correction


@dataclass(slots=True)
class _UtteranceState:
    utterance_id: int
    source_language: str
    target_language: str
    source_started_monotonic: float
    source_text: str = ""
    source_confidence: float = 1.0
    last_requested_text: str = ""
    last_requested_units: int = 0
    last_request_id: int = 0
    last_applied_request_id: int = 0
    tracker: StableTargetTracker = field(default_factory=StableTargetTracker)


class SimultaneousTranslationEngine:
    def __init__(
        self,
        *,
        source_language: str,
        target_language: str,
        latency_target_ms: int = 1800,
        agreement_hypotheses: int = 2,
        base_wait_k: int = 4,
        max_source_chars: int = 480,
    ) -> None:
        self.source_language = str(source_language)
        self.target_language = str(target_language)
        self.latency_target_ms = max(400, int(latency_target_ms))
        self.max_source_chars = max(80, int(max_source_chars))
        self.wait_k = AdaptiveWaitKController(base_k=base_wait_k)
        self.agreement_hypotheses = max(2, int(agreement_hypotheses))
        self.metrics = TranslationMetrics()
        self._states: dict[int, _UtteranceState] = {}
        self._requests: dict[int, TranslationRequest] = {}
        self._next_request_id = 0
        self._translation_ewma_seconds: float | None = 0.25

    def _state(self, utterance_id: int) -> _UtteranceState:
        utterance_id = int(utterance_id)
        if utterance_id not in self._states:
            self._states[utterance_id] = _UtteranceState(
                utterance_id=utterance_id,
                source_language=self.source_language,
                target_language=self.target_language,
                source_started_monotonic=time.monotonic(),
                tracker=StableTargetTracker(self.agreement_hypotheses),
            )
        return self._states[utterance_id]

    def ingest_source_update(
        self,
        *,
        utterance_id: int,
        stable_source_text: str,
        source_confidence: float = 1.0,
        context_before: str = "",
        context_after: str = "",
        final: bool = False,
        now_monotonic: float | None = None,
    ) -> TranslationRequest | None:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        state = self._state(utterance_id)
        self.metrics.source_updates += 1
        source_text = _normalize_text(stable_source_text)
        if not source_text:
            return None

        if state.source_text and not source_text.startswith(state.source_text):
            if len(source_text) < len(state.source_text):
                return None
        state.source_text = source_text
        state.source_confidence = max(0.0, min(1.0, float(source_confidence)))
        preceding_states = sorted(
            (
                previous for previous_id, previous in self._states.items()
                if previous_id < int(utterance_id) and previous.source_text
            ),
            key=lambda previous: previous.utterance_id,
        )
        inferred_context_before = " ".join(
            previous.source_text for previous in preceding_states[-2:]
        )
        resolved_context_before = _normalize_text(context_before or inferred_context_before)[-360:]
        resolved_context_after = _normalize_text(context_after)[-180:]

        total_units = len(linguistic_units(source_text))
        backlog = max(0, total_units - state.last_requested_units)
        estimated = max(0.03, float(self._translation_ewma_seconds or 0.25))
        deadline = now + self.latency_target_ms / 1000.0
        slack = deadline_slack_seconds(deadline, now, estimated)
        boundary = ends_with_boundary(source_text)

        decision = self.wait_k.choose(
            source_language=state.source_language,
            target_language=state.target_language,
            confidence=state.source_confidence,
            backlog_units=backlog,
            slack_seconds=slack,
            final=final,
            boundary=boundary,
        )

        should_emit = (
            final
            or boundary
            or backlog >= decision.k
            or (slack <= 0.80 and backlog > 0)
        )
        if not should_emit:
            return None
        if source_text == state.last_requested_text and not final:
            self.metrics.requests_coalesced += 1
            return None

        request_text = source_text[-self.max_source_chars:]
        self._next_request_id += 1
        request = TranslationRequest(
            request_id=self._next_request_id,
            utterance_id=int(utterance_id),
            source_language=state.source_language,
            target_language=state.target_language,
            source_text=request_text,
            source_units=total_units,
            wait_k=decision.k,
            final=bool(final),
            reason="|".join(decision.reasons),
            created_monotonic=now,
            deadline_monotonic=deadline,
            estimated_translation_seconds=estimated,
            slack_seconds=slack,
            source_confidence=state.source_confidence,
            context_before=resolved_context_before,
            context_after=resolved_context_after,
        )
        self._requests[request.request_id] = request
        state.last_requested_text = source_text
        state.last_requested_units = total_units
        state.last_request_id = request.request_id
        self.metrics.requests_emitted += 1
        if self.metrics.first_request_latency_ms is None:
            self.metrics.first_request_latency_ms = max(
                0.0, (now - state.source_started_monotonic) * 1000.0
            )
        return request

    def ingest_frontend_event(
        self,
        event: Any,
        *,
        source_confidence: float = 1.0,
    ) -> TranslationRequest | None:
        kind = str(getattr(event, "kind", "") or "")
        if kind not in {"stable_text", "partial_text"}:
            return None
        payload = getattr(event, "payload", {}) or {}
        stable = str(payload.get("committed_text") or "")
        if not stable:
            return None
        return self.ingest_source_update(
            utterance_id=int(getattr(event, "utterance_id", 0) or 0),
            stable_source_text=stable,
            source_confidence=source_confidence,
            context_before=str(payload.get("context_before") or ""),
            context_after=str(payload.get("context_after") or ""),
            final=bool(payload.get("final")),
        )

    def request_for(self, request_id: int) -> TranslationRequest | None:
        return self._requests.get(int(request_id))

    def request_is_stale(self, request_id: int) -> bool:
        request = self._requests.get(int(request_id))
        if request is None:
            raise KeyError(f"unknown translation request_id={request_id}")
        state = self._state(request.utterance_id)
        return request.request_id < state.last_applied_request_id

    def reject_translation_result(
        self,
        request_id: int,
        translated_text: str,
        *,
        translation_seconds: float,
        quality_reason: str,
        quality_candidate_sha256: str,
        quality_cache_hit: bool = False,
        received_monotonic: float | None = None,
    ) -> TranslationUpdate:
        now = time.monotonic() if received_monotonic is None else float(received_monotonic)
        request = self._requests.get(int(request_id))
        if request is None:
            raise KeyError(f"unknown translation request_id={request_id}")
        state = self._state(request.utterance_id)
        self.metrics.results_received += 1
        elapsed = max(0.0, float(translation_seconds))
        budget = policy_dynamic_value(
            "dyn_98904a1a74ff72476cb90d5a",
            max(0.001, self.latency_target_ms / 1000.0),
        )
        return TranslationUpdate(
            request_id=request.request_id,
            utterance_id=request.utterance_id,
            source_text=request.source_text,
            translated_hypothesis=_normalize_text(translated_text),
            committed_translation=state.tracker.committed,
            committed_delta="",
            revisable_translation_tail=state.tracker.latest,
            final=request.final,
            stale_result=False,
            correction_required=False,
            translation_seconds=elapsed,
            translation_rtf_like=elapsed / budget,
            quality_decision="rejected",
            quality_reason=str(quality_reason or "semantic_judge_rejected")[:600],
            quality_candidate_sha256=str(quality_candidate_sha256 or ""),
            quality_cache_hit=bool(quality_cache_hit),
        )

    def retry_rejected_request(
        self,
        request_id: int,
        rejection: dict[str, Any],
        *,
        max_retries: int = 2,
        now_monotonic: float | None = None,
        remember_rejection: bool = True,
    ) -> TranslationRequest | None:
        request = self._requests.get(int(request_id))
        if request is None:
            raise KeyError(f"unknown translation request_id={request_id}")
        if int(request.retry_attempt) >= max(0, int(max_retries)):
            return None

        history = [dict(row) for row in request.rejected_candidates if isinstance(row, dict)]
        candidate_hash = str(rejection.get("candidate_sha256") or "")
        context_hash = str(rejection.get("context_sha256") or "")
        if remember_rejection and candidate_hash and not any(
            str(row.get("candidate_sha256") or "") == candidate_hash
            and str(row.get("context_sha256") or "") == context_hash
            for row in history
        ):
            history.append({
                "candidate_sha256": candidate_hash,
                "candidate": str(rejection.get("candidate") or "")[:2000],
                "reason": str(rejection.get("reason") or "semantic_judge_rejected")[:600],
                "review": dict(rejection.get("review")) if isinstance(rejection.get("review"), dict) else {},
                "context_sha256": context_hash,
            })
        history = history[-8:]

        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._next_request_id += 1
        estimated = max(0.03, float(self._translation_ewma_seconds or 0.25))
        deadline = now + self.latency_target_ms / 1000.0
        retry = replace(
            request,
            request_id=self._next_request_id,
            wait_k=1,
            reason=(request.reason + "|semantic_retry")[:240],
            created_monotonic=now,
            deadline_monotonic=deadline,
            estimated_translation_seconds=estimated,
            slack_seconds=max(0.0, deadline - now - estimated),
            retry_attempt=int(request.retry_attempt) + 1,
            rejected_candidates=history,
        )
        self._requests[retry.request_id] = retry
        state = self._state(request.utterance_id)
        state.last_request_id = retry.request_id
        self.metrics.requests_emitted += 1
        return retry

    def apply_translation_result(
        self,
        request_id: int,
        translated_text: str,
        *,
        translation_seconds: float,
        received_monotonic: float | None = None,
    ) -> TranslationUpdate:
        now = time.monotonic() if received_monotonic is None else float(received_monotonic)
        request = self._requests.get(int(request_id))
        if request is None:
            raise KeyError(f"unknown translation request_id={request_id}")
        state = self._state(request.utterance_id)
        self.metrics.results_received += 1

        stale = request.request_id < state.last_applied_request_id
        if stale:
            self.metrics.stale_results_ignored += 1
            return TranslationUpdate(
                request_id=request.request_id,
                utterance_id=request.utterance_id,
                source_text=request.source_text,
                translated_hypothesis=_normalize_text(translated_text),
                committed_translation=state.tracker.committed,
                committed_delta="",
                revisable_translation_tail=state.tracker.latest,
                final=request.final,
                stale_result=True,
                correction_required=False,
                translation_seconds=float(translation_seconds),
                translation_rtf_like=0.0,
            )

        state.last_applied_request_id = request.request_id
        elapsed = max(0.0, float(translation_seconds))
        self._translation_ewma_seconds = ewma(
            self._translation_ewma_seconds,
            elapsed,
            0.20,
        )
        self.metrics.translation_latency_ewma_ms = (
            self._translation_ewma_seconds * 1000.0
        )

        committed, delta, tail, correction = state.tracker.update(
            translated_text,
            final=request.final,
        )
        if delta:
            self.metrics.committed_updates += 1
        if correction:
            self.metrics.corrections_required += 1
        if request.final:
            self.metrics.final_translations += 1

        if self.metrics.first_translation_latency_ms is None:
            self.metrics.first_translation_latency_ms = max(
                0.0, (now - state.source_started_monotonic) * 1000.0
            )
        if delta and self.metrics.first_stable_target_latency_ms is None:
            self.metrics.first_stable_target_latency_ms = max(
                0.0, (now - state.source_started_monotonic) * 1000.0
            )

        budget = policy_dynamic_value('dyn_98904a1a74ff72476cb90d5a', max(0.001, self.latency_target_ms / 1000.0))
        return TranslationUpdate(
            request_id=request.request_id,
            utterance_id=request.utterance_id,
            source_text=request.source_text,
            translated_hypothesis=_normalize_text(translated_text),
            committed_translation=committed,
            committed_delta=delta,
            revisable_translation_tail=tail,
            final=request.final,
            stale_result=False,
            correction_required=correction,
            translation_seconds=elapsed,
            translation_rtf_like=elapsed / budget,
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "latency_target_ms": self.latency_target_ms,
            "translation_ewma_seconds": self._translation_ewma_seconds,
            "metrics": asdict(self.metrics),
        }


class IncrementalTranslationCache:
    def __init__(self, max_entries: int = 256) -> None:
        self.max_entries = max(8, int(max_entries))
        self._items: collections.OrderedDict[
            tuple[str, str, str], str
        ] = collections.OrderedDict()

    def get(
        self,
        source: str,
        source_language: str,
        target_language: str,
    ) -> str | None:
        key = (_normalize_text(source), str(source_language), str(target_language))
        value = self._items.get(key)
        if value is not None:
            self._items.move_to_end(key)
        return value

    def put(
        self,
        source: str,
        source_language: str,
        target_language: str,
        translated: str,
    ) -> None:
        key = (_normalize_text(source), str(source_language), str(target_language))
        self._items[key] = _normalize_text(translated)
        self._items.move_to_end(key)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)


def _extract_translation(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return _normalize_text(value)
    if isinstance(value, (list, tuple)):
        return _extract_translation(value[0]) if value else ""
    if isinstance(value, dict):
        for key in ("translated_text", "translation", "text", "output", "result"):
            if key in value:
                return _extract_translation(value[key])
    return _normalize_text(str(value))


def _safe_find_spec(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


class LocalTranslationAdapter:
    CANDIDATES = (
        "translate_m2m100_batch",
        "translate_argos_batch",
        "translate_opus_pivot_batch",
    )

    def __init__(
        self,
        cache: IncrementalTranslationCache | None = None,
        *,
        allow_free_online_translation: bool = True,
    ) -> None:
        self.cache = cache or IncrementalTranslationCache()
        self.backend_name = ""
        self.allow_free_online_translation = bool(allow_free_online_translation)
        self.online_requests_made = 0
        self.online_characters_sent = 0

    @classmethod
    def source_probe(cls) -> dict[str, Any]:
        path = ROOT / "novelfinder" / "services" / "local_translation.py"
        functions: dict[str, str] = {}
        parse_error = ""
        if path.is_file():
            try:
                tree = ast.parse(path.read_text(encoding="utf-8-sig"))
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if node.name in cls.CANDIDATES:
                            functions[node.name] = "present"
            except Exception as exc:
                parse_error = f"{type(exc).__name__}: {exc}"
        return {
            "source": str(path),
            "source_exists": path.is_file(),
            "functions": functions,
            "parse_error": parse_error,
            "transformers_package": _safe_find_spec("transformers"),
            "ctranslate2_package": _safe_find_spec("ctranslate2"),
            "argos_package": _safe_find_spec("argostranslate"),
        }

    def _function(self):
        module = importlib.import_module("novelfinder.services.local_translation")
        for name in self.CANDIDATES:
            fn = getattr(module, name, None)
            if callable(fn):
                self.backend_name = name
                return fn
        raise RuntimeError("No compatible local translation function found")

    def translate(
        self,
        text: str,
        *,
        source_language: str,
        target_language: str,
        rejected_candidates: list[dict[str, Any]] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        source = _normalize_text(text)
        from novelfinder.services.translation_rejection_ledger import candidate_sha256
        rejected_texts = {
            _normalize_text(row.get("candidate", ""))
            for row in (rejected_candidates or [])
            if isinstance(row, dict) and row.get("candidate")
        }
        rejected_hashes = {
            digest
            for row in (rejected_candidates or []) if isinstance(row, dict)
            for digest in (
                str(row.get("candidate_sha256") or ""),
                candidate_sha256(source, row.get("candidate"), target_language)
                if row.get("candidate") else "",
            )
            if digest
        }

        def already_rejected(candidate: str) -> bool:
            value = _normalize_text(candidate)
            return value in rejected_texts or candidate_sha256(source, value, target_language) in rejected_hashes

        rejected_backends = {
            str(row.get("provider") or "").strip()
            for row in (rejected_candidates or [])
            if isinstance(row, dict) and row.get("provider")
        }
        cached = self.cache.get(source, source_language, target_language)
        if cached is not None and not already_rejected(cached):
            return cached, {
                "backend": self.backend_name or "cache",
                "cache_hit": True,
                "elapsed_seconds": 0.0,
            }

        module = importlib.import_module("novelfinder.services.local_translation")
        errors: list[str] = []
        started = time.perf_counter()
        for name in self.CANDIDATES:
            if name in rejected_backends:
                errors.append(f"{name}: skipped previously rejected backend")
                continue
            fn = getattr(module, name, None)
            if not callable(fn):
                continue
            self.backend_name = name
            sig = inspect.signature(fn)
            kwargs: dict[str, Any] = {}
            if "source_language" in sig.parameters:
                kwargs["source_language"] = source_language
            if "target_language" in sig.parameters:
                kwargs["target_language"] = target_language
            if "beam_size" in sig.parameters:
                kwargs["beam_size"] = 1
            try:
                translated = _extract_translation(fn([source], **kwargs))
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}")
                continue
            if not translated:
                errors.append(f"{name}: empty output")
                continue
            if already_rejected(translated):
                errors.append(f"{name}: repeated rejected candidate")
                continue
            elapsed = time.perf_counter() - started
            self.cache.put(source, source_language, target_language, translated)
            return translated, {
                "backend": name,
                "cache_hit": False,
                "elapsed_seconds": elapsed,
                "rejected_candidates_skipped": len(rejected_texts),
            }

        if self.allow_free_online_translation:
            translation_free_online = importlib.import_module(
                "novelfinder.services.translation_free_online",
            )
            online_providers = (
                ("mymemory_free_anonymous", "mymemory"),
                ("libretranslate_public_free", "libretranslate"),
                ("microsoft_translator_free_f0", "azure_translator"),
                ("deepl_api_free_existing", "deepl_api_free"),
            )
            for online_provider, provider_code in online_providers:
                if online_provider in rejected_backends:
                    errors.append(f"{online_provider}: skipped previously rejected backend")
                    continue
                if len(source) > 600:
                    errors.append(f"{online_provider}: source exceeds 600 characters")
                    continue
                max_attempts_fn = getattr(translation_free_online, "max_provider_attempts", None)
                max_attempts = max(0, int(max_attempts_fn(provider_code) or 0)) if callable(max_attempts_fn) else 1
                if max_attempts <= 0:
                    errors.append(f"{online_provider}: disabled or not configured")
                    continue
                if (
                    self.online_requests_made + max_attempts > 8
                    or self.online_characters_sent + len(source) * max_attempts > 1500
                ):
                    errors.append(f"{online_provider}: per-adapter budget reached")
                    continue
                try:
                    translate_with_provider = getattr(
                        translation_free_online, "translate_candidate_with_provider", None,
                    )
                    if callable(translate_with_provider):
                        online_candidate, online_status, attempts = translate_with_provider(
                            source,
                            provider=provider_code,
                            source_language=source_language,
                            target_language=target_language,
                            timeout=5.0,
                        )
                    else:
                        online_candidate, online_status = translation_free_online.translate_candidate(
                            source,
                            source_language=source_language,
                            target_language=target_language,
                            timeout=5.0,
                        )
                        attempts = 1
                except Exception as exc:
                    online_candidate, online_status, attempts = "", f"provider_error:{type(exc).__name__}", 0
                attempts = max(0, int(attempts or 0))
                self.online_requests_made += attempts
                self.online_characters_sent += len(source) * attempts
                online_candidate = _normalize_text(online_candidate)
                if online_candidate and not already_rejected(online_candidate):
                    self.backend_name = online_provider
                    elapsed = time.perf_counter() - started
                    self.cache.put(source, source_language, target_language, online_candidate)
                    return online_candidate, {
                        "backend": online_provider,
                        "cache_hit": False,
                        "elapsed_seconds": elapsed,
                        "online": True,
                        "online_requests_made": self.online_requests_made,
                        "online_characters_sent": self.online_characters_sent,
                        "rejected_candidates_skipped": len(rejected_texts),
                    }
                if online_candidate:
                    errors.append(f"{online_provider}: repeated rejected candidate")
                else:
                    errors.append(f"{online_provider}: {str(online_status or 'no candidate')[:120]}")

        elapsed = time.perf_counter() - started
        detail = " | ".join(errors[-8:])
        if errors and all(
            "repeated rejected candidate" in item
            or "skipped previously rejected backend" in item
            or "disabled or not configured" in item
            for item in errors
        ):
            if self.allow_free_online_translation:
                raise RuntimeError("All translation providers repeated rejected candidates")
            raise RuntimeError("All local translation engines repeated rejected candidates")
        raise RuntimeError("No translation provider produced a new candidate. " + detail)


def optional_translation_probe() -> dict[str, Any]:
    probe = LocalTranslationAdapter.source_probe()
    probe.update(
        {
            "preferred_order": list(LocalTranslationAdapter.CANDIDATES),
            "selected_static": next(
                (
                    name
                    for name in LocalTranslationAdapter.CANDIDATES
                    if name in probe["functions"]
                ),
                "",
            ),
            "network_required_by_adapter": False,
            "model_loaded_by_probe": False,
        }
    )
    return probe


def synthetic_selftest() -> dict[str, Any]:
    assert linguistic_units("olá mundo") == ["olá", "mundo"]
    assert linguistic_units("你好世界") == ["你", "好", "世", "界"]
    assert estimate_reorder_risk("zh-CN", "pt-BR") >= 0.7

    controller = AdaptiveWaitKController(base_k=4)
    normal = controller.choose(
        source_language="zh-CN",
        target_language="pt-BR",
        confidence=0.85,
        backlog_units=4,
        slack_seconds=2.0,
    )
    critical = controller.choose(
        source_language="zh-CN",
        target_language="pt-BR",
        confidence=0.85,
        backlog_units=12,
        slack_seconds=0.2,
    )
    assert critical.k == 1
    assert critical.k <= normal.k

    tracker = StableTargetTracker(2)
    tracker.update("olá mundo bonito")
    committed, _, _, correction = tracker.update("olá mundo real")
    assert committed == "olá mundo"
    assert not correction

    engine = SimultaneousTranslationEngine(
        source_language="zh-CN",
        target_language="pt-BR",
        latency_target_ms=1800,
        base_wait_k=2,
    )
    r2 = engine.ingest_source_update(
        utterance_id=1,
        stable_source_text="你好世界。",
        source_confidence=0.96,
    )
    assert r2 is not None
    u1 = engine.apply_translation_result(
        r2.request_id,
        "Olá mundo",
        translation_seconds=0.15,
    )
    assert not u1.stale_result

    r3 = engine.ingest_source_update(
        utterance_id=1,
        stable_source_text="你好世界。今天",
        source_confidence=0.96,
    )
    assert r3 is not None
    u2 = engine.apply_translation_result(
        r3.request_id,
        "Olá mundo, hoje",
        translation_seconds=0.12,
    )
    assert not u2.stale_result

    r4 = engine.ingest_source_update(
        utterance_id=1,
        stable_source_text="你好世界。今天很好。",
        source_confidence=0.99,
        final=True,
    )
    assert r4 is not None and r4.final and r4.wait_k == 1
    u3 = engine.apply_translation_result(
        r4.request_id,
        "Olá mundo, hoje está ótimo.",
        translation_seconds=0.10,
    )
    assert u3.final
    assert engine.metrics.final_translations == 1

    stale = engine.apply_translation_result(
        r2.request_id,
        "resultado antigo",
        translation_seconds=0.30,
    )
    assert stale.stale_result

    cache = IncrementalTranslationCache(8)
    cache.put("abc", "en", "pt", "xyz")
    assert cache.get("abc", "en", "pt") == "xyz"

    return {
        "version": VERSION,
        "linguistic_units": True,
        "adaptive_wait_k": True,
        "deadline_pressure": True,
        "reorder_risk": True,
        "target_local_agreement": True,
        "revisable_translation_tail": True,
        "request_coalescing": True,
        "stale_result_protection": True,
        "translation_latency_ewma": True,
        "incremental_cache": True,
        "native_translation_probe": optional_translation_probe(),
        "snapshot": engine.snapshot(),
    }
