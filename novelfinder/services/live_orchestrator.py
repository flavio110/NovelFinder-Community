from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.translation_rejection_ledger import TranslationRejectionLedger

import collections
import hashlib
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Callable, Deque
import queue
import threading

VERSION = "A1.7.8-live-persistent-rejection-ledger"
_LIVE_JUDGE_ADVISORY_QUEUE: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=128)
_LIVE_JUDGE_ADVISORY_LOCK = threading.RLock()
_LIVE_JUDGE_ADVISORY_WORKER: threading.Thread | None = None


def _live_judge_advisory_worker() -> None:
    """Run live semantic opinions off the translation/TTS delivery thread."""
    while True:
        task = _LIVE_JUDGE_ADVISORY_QUEUE.get()
        started = time.perf_counter()
        queue_wait = max(0.0, started - float(task.get("queued_monotonic") or started))
        try:
            review = task["run"]()
        except Exception as exc:
            review = {
                "decision": "unavailable",
                "reason": f"semantic_judge_unavailable:{type(exc).__name__}",
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
                "model": "", "reviewer": "ollama_local",
            }
        active_seconds = max(0.0, time.perf_counter() - started)
        try:
            task["complete"](review, queue_wait, active_seconds)
        except Exception:
            # Losing a diagnostic callback cannot undo an already delivered line.
            pass
        finally:
            _LIVE_JUDGE_ADVISORY_QUEUE.task_done()


def _queue_live_judge_advisory(run: Callable[[], dict[str, Any]], complete: Callable[..., None]) -> bool:
    global _LIVE_JUDGE_ADVISORY_WORKER
    with _LIVE_JUDGE_ADVISORY_LOCK:
        if _LIVE_JUDGE_ADVISORY_WORKER is None or not _LIVE_JUDGE_ADVISORY_WORKER.is_alive():
            worker = threading.Thread(
                target=_live_judge_advisory_worker,
                daemon=True,
                name="novelfinder-live-semantic-judge-advisory",
            )
            try:
                worker.start()
            except Exception:
                return False
            _LIVE_JUDGE_ADVISORY_WORKER = worker
        try:
            _LIVE_JUDGE_ADVISORY_QUEUE.put_nowait({
                "run": run,
                "complete": complete,
                "queued_monotonic": time.perf_counter(),
            })
        except queue.Full:
            return False
    return True


def _semantic_review_is_temporarily_unavailable(review: Any) -> bool:
    from novelfinder.services.translation_auto_judge import (
        is_semantic_review_temporarily_unavailable,
    )

    return is_semantic_review_temporarily_unavailable(review)


def _normalize_live_judge_advisory(
    review: Any, *, source: str, candidate: str, target_language: str,
) -> dict[str, Any]:
    try:
        from novelfinder.services.translation_auto_judge import (
            SEMANTIC_JUDGE_POLICY_VERSION,
            is_semantic_review_temporarily_unavailable,
        )
    except Exception as exc:
        return {
            "decision": "unavailable",
            "deterministic_decision": "accepted",
            "reason": f"semantic_judge_unavailable:{type(exc).__name__}"[:600],
            "source_facts": [], "candidate_facts": [], "omissions": [],
            "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
            "model": "", "reviewer": "advisory_only",
            "semantic_policy_version": "", "advisory_only": True,
        }

    if not isinstance(review, dict):
        review = {}
    normalized = dict(review)
    if normalized.get("semantic_policy_version") != SEMANTIC_JUDGE_POLICY_VERSION:
        if not is_semantic_review_temporarily_unavailable(normalized):
            normalized = {
                **normalized,
                "decision": "unavailable",
                "reason": "semantic_judge_policy_version_missing",
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": ["evidencia_semantica_invalida"],
                "model": "", "reviewer": "fail_closed",
            }

    try:
        from novelfinder.services.translation_semantic_constraints import rhetorical_palace_semantic_override
        override = None
        if normalized.get("semantic_policy_version") == SEMANTIC_JUDGE_POLICY_VERSION:
            override = rhetorical_palace_semantic_override(
                source, candidate, normalized, target_language=target_language,
            )
        if override is not None:
            normalized = dict(override)
            normalized["semantic_policy_version"] = SEMANTIC_JUDGE_POLICY_VERSION
    except Exception:
        # A specialized note can fail without changing deterministic acceptance.
        pass

    arrays = ("source_facts", "candidate_facts", "omissions", "additions", "uncertainties")
    if any(not isinstance(normalized.get(key), list) for key in arrays):
        normalized.update(
            decision="rejected",
            reason="semantic_judge_invalid_evidence",
            source_facts=[], candidate_facts=[], omissions=[], additions=[],
            uncertainties=["evidencia_semantica_invalida"],
        )
    unavailable = is_semantic_review_temporarily_unavailable(normalized)
    if not unavailable:
        if (
            str(normalized.get("decision") or "").casefold() != "accepted"
            or not str(normalized.get("reason") or "").strip()
            or not normalized.get("source_facts")
            or not normalized.get("candidate_facts")
            or normalized.get("omissions")
            or normalized.get("additions")
            or normalized.get("uncertainties")
        ):
            normalized["decision"] = "rejected"
        else:
            normalized["decision"] = "accepted"
    else:
        normalized["decision"] = "unavailable"
    normalized["reason"] = str(normalized.get("reason") or "semantic_judge_unavailable")[:600]
    normalized.setdefault("reviewer", "ollama_local")
    normalized["semantic_policy_version"] = SEMANTIC_JUDGE_POLICY_VERSION
    normalized["advisory_only"] = True
    return normalized


class LiveState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    ASR_PENDING = "asr_pending"
    TRANSLATION_PENDING = "translation_pending"
    TTS_PENDING = "tts_pending"
    PLAYOUT = "playout"
    DEGRADED = "degraded"


@dataclass(slots=True)
class OrchestratorConfig:
    sample_rate: int = 24000
    channels: int = 1
    input_frame_ms: int = 20
    audio_bus_capacity_ms: int = 3000
    target_buffer_ms: int = 2200
    translation_latency_target_ms: int = 1800
    tts_latency_target_ms: int = 1800
    asr_queue_limit: int = 4
    translation_queue_limit: int = 4
    tts_queue_limit: int = 4
    semantic_review_timeout_seconds: float = 20.0
    max_translation_quality_retries: int = 2


@dataclass(slots=True)
class LiveOrchestratorMetrics:
    source_bytes: int = 0
    source_audio_ms: float = 0.0
    frontend_events: int = 0
    asr_requests_emitted: int = 0
    asr_results_received: int = 0
    stable_source_updates: int = 0
    translation_requests_emitted: int = 0
    translation_results_received: int = 0
    translation_quality_accepted: int = 0
    translation_quality_rejected: int = 0
    translation_quality_cache_hits: int = 0
    translation_quality_review_seconds: float = 0.0
    semantic_judge_advisories_queued: int = 0
    semantic_judge_advisories_completed: int = 0
    semantic_judge_advisories_rejected: int = 0
    semantic_judge_advisories_unavailable: int = 0
    semantic_judge_queue_full: int = 0
    semantic_judge_queue_wait_seconds: float = 0.0
    semantic_judge_active_seconds: float = 0.0
    translation_retry_requests_emitted: int = 0
    stable_translation_updates: int = 0
    tts_jobs_emitted: int = 0
    tts_results_received: int = 0
    tts_results_accepted: int = 0
    stale_tts_results: int = 0
    audio_bytes_written: int = 0
    audio_bytes_played: int = 0
    playout_ms: float = 0.0
    hard_resync_events: int = 0
    queue_drops: int = 0
    first_speech_monotonic: float | None = None
    first_stable_source_monotonic: float | None = None
    first_stable_translation_monotonic: float | None = None
    first_audio_monotonic: float | None = None


class BoundedFIFO:
    def __init__(self, limit: int) -> None:
        self.limit = policy_dynamic_value('dyn_f74eecf0dfd544c66a9475d3', max(4, int(limit)))
        self._items: Deque[Any] = collections.deque()
        self.dropped = 0

    def push(self, value: Any) -> None:
        while len(self._items) >= self.limit:
            self._items.popleft()
            self.dropped += 1
        self._items.append(value)

    def pop(self) -> Any | None:
        return self._items.popleft() if self._items else None

    def drain(self) -> list[Any]:
        out = list(self._items)
        self._items.clear()
        return out

    def __len__(self) -> int:
        return len(self._items)


@dataclass(slots=True)
class TTSPlan:
    job: Any
    decision: Any


class LiveOrchestrator:
    """A1.7.1-A1.7.5 integration surface.

    Important: this class never calls ASR, translation or TTS providers by
    itself. It emits requests and accepts results. That keeps the audio ingest
    non-blocking and lets later workers execute inference under deadlines.
    """

    def __init__(
        self,
        *,
        source_language: str = "zh-CN",
        target_language: str = "pt-BR",
        config: OrchestratorConfig | None = None,
        semantic_judge: Callable[..., Any] | None = None,
        translation_rejection_ledger: TranslationRejectionLedger | None = None,
    ) -> None:
        from novelfinder.services.live_audio_bus import PCMFormat, PCMRingBuffer
        from novelfinder.services.live_speech_frontend import StreamingSpeechFrontend
        from novelfinder.services.live_simultaneous_translation import SimultaneousTranslationEngine
        from novelfinder.services.live_deadline_tts import DeadlineTTSScheduler
        from novelfinder.services.live_dsp_timing import LiveTimingController

        self.config = config or OrchestratorConfig()
        self.source_language = str(source_language)
        self.target_language = str(target_language)
        self.state = LiveState.IDLE
        self.metrics = LiveOrchestratorMetrics()
        self._semantic_judge = semantic_judge
        self._translation_review_cache: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
        self._quality_state_lock = threading.RLock()
        self._translation_rejections: dict[int, list[dict[str, Any]]] = {}
        self._translation_rejection_ledger = translation_rejection_ledger or TranslationRejectionLedger(scope="live")
        self._translation_rejection_memory_status = {
            "enabled": True,
            "last_read_error": "",
            "last_write_error": "",
        }
        self._last_translation_quality: dict[str, Any] | None = None

        self.audio_format = PCMFormat(
            sample_rate=self.config.sample_rate,
            channels=self.config.channels,
            sample_width=2,
        )
        self.audio_bus = PCMRingBuffer(
            fmt=self.audio_format,
            capacity_ms=self.config.audio_bus_capacity_ms,
            overflow_policy="drop_oldest",
        )

        # ASR is kept at 16 kHz because Faster-Whisper's live adapter is 16 kHz.
        self.frontend = StreamingSpeechFrontend(
            sample_rate=16000,
            channels=1,
            frame_ms=self.config.input_frame_ms,
            latency_target_ms=self.config.translation_latency_target_ms,
        )
        self.translation = SimultaneousTranslationEngine(
            source_language=self.source_language,
            target_language=self.target_language,
            latency_target_ms=self.config.translation_latency_target_ms,
            base_wait_k=4,
        )
        self.tts = DeadlineTTSScheduler(
            latency_target_ms=self.config.tts_latency_target_ms,
        )
        self.timing = LiveTimingController(
            target_buffer_ms=self.config.target_buffer_ms,
        )

        self.asr_requests = BoundedFIFO(self.config.asr_queue_limit)
        self.translation_requests = BoundedFIFO(
            self.config.translation_queue_limit
        )
        self._tts_ready = BoundedFIFO(self.config.tts_queue_limit)

        self.source_clock_ms = 0.0
        self.playout_clock_ms = 0.0
        self._speech_started_by_utterance: dict[int, float] = {}

    @property
    def buffered_ms(self) -> float:
        return float(self.audio_bus.buffered_ms)

    def _recount_drops(self) -> None:
        self.metrics.queue_drops = (
            self.asr_requests.dropped
            + self.translation_requests.dropped
            + self._tts_ready.dropped
            + int(self.tts.queue.dropped_stale)
            + int(self.tts.queue.dropped_capacity)
        )

    def _remember_translation_quality(
        self,
        *,
        request_id: int,
        decision: str,
        reason: str = "",
        candidate_sha256: str = "",
        cache_hit: bool = False,
        provider: str = "",
        reviewer: str = "",
        model: str = "",
        review_seconds: float = 0.0,
        semantic_judge_status: str = "pending",
        semantic_judge_reason: str = "",
        blocking_authority: str = "deterministic_quality_gate",
    ) -> None:
        with self._quality_state_lock:
            self._last_translation_quality = {
                "request_id": int(request_id),
                "decision": str(decision)[:32],
                "reason": str(reason or "")[:600],
                "candidate_sha256": str(candidate_sha256 or "")[:64],
                "cache_hit": bool(cache_hit),
                "provider": str(provider or "")[:120],
                "reviewer": str(reviewer or "")[:80],
                "model": str(model or "")[:120],
                "review_seconds": round(max(0.0, float(review_seconds)), 3),
                "semantic_judge_status": str(semantic_judge_status or "pending")[:32],
                "semantic_judge_reason": str(semantic_judge_reason or "")[:600],
                "blocking_authority": str(blocking_authority or "deterministic_quality_gate")[:80],
            }
            # The single-item worker can finish before this synchronous status
            # write. Reconcile its cached result so diagnostics do not regress
            # from a completed verdict back to pending.
            digest = str(candidate_sha256 or "")
            if digest:
                cached = next(
                    (
                        value for key, value in reversed(tuple(self._translation_review_cache.items()))
                        if len(key) > 2 and str(key[2] or "") == digest
                    ),
                    None,
                )
                if isinstance(cached, dict) and cached.get("semantic_judge_status") not in {None, "pending"}:
                    self._last_translation_quality["semantic_judge_status"] = str(
                        cached.get("semantic_judge_status") or cached.get("decision") or "unavailable"
                    )[:32]
                    self._last_translation_quality["semantic_judge_reason"] = str(cached.get("reason") or "")[:600]
                    self._last_translation_quality["semantic_judge_model"] = str(cached.get("model") or "")[:120]
                    self._last_translation_quality["semantic_judge_queue_wait_seconds"] = cached.get("judge_queue_wait_seconds")
                    self._last_translation_quality["semantic_judge_active_seconds"] = cached.get("judge_active_seconds")

    def feed_input_pcm16_16khz(
        self,
        pcm: bytes,
    ) -> list[Any]:
        """Feed source speech PCM16 mono at 16 kHz."""
        self.state = LiveState.LISTENING
        self.metrics.source_bytes += len(pcm)
        added_ms = len(pcm) / max(1, 16000 * 2) * 1000.0
        self.metrics.source_audio_ms += added_ms
        self.source_clock_ms += added_ms

        events, requests = self.frontend.feed_pcm(pcm)
        self.metrics.frontend_events += len(events)

        now = time.monotonic()
        for event in events:
            if str(getattr(event, "kind", "")) == "speech_start":
                uid = int(getattr(event, "utterance_id", 0) or 0)
                self._speech_started_by_utterance[uid] = now
                if self.metrics.first_speech_monotonic is None:
                    self.metrics.first_speech_monotonic = now

        for request in requests:
            self.asr_requests.push(request)
            self.metrics.asr_requests_emitted += 1

        if requests:
            self.state = LiveState.ASR_PENDING
        self._recount_drops()
        return events

    def next_asr_request(self) -> Any | None:
        return self.asr_requests.pop()

    def accept_asr_result(
        self,
        request_id: int,
        text: str,
        *,
        received_monotonic: float | None = None,
        source_confidence: float = 1.0,
    ) -> Any:
        now = (
            time.monotonic()
            if received_monotonic is None
            else float(received_monotonic)
        )
        event = self.frontend.apply_asr_hypothesis(
            int(request_id),
            str(text),
            received_monotonic=now,
        )
        self.metrics.asr_results_received += 1

        payload = getattr(event, "payload", {}) or {}
        committed = str(payload.get("committed_delta") or "")
        if committed:
            self.metrics.stable_source_updates += 1
            if self.metrics.first_stable_source_monotonic is None:
                self.metrics.first_stable_source_monotonic = now

        translation_request = self.translation.ingest_frontend_event(
            event,
            source_confidence=source_confidence,
        )
        if translation_request is not None:
            self.translation_requests.push(translation_request)
            self.metrics.translation_requests_emitted += 1
            self.state = LiveState.TRANSLATION_PENDING

        self._recount_drops()
        return event

    @staticmethod
    def _translation_context(request: Any) -> str:
        before = " ".join(str(getattr(request, "context_before", "") or "").split())[:360]
        after = " ".join(str(getattr(request, "context_after", "") or "").split())[:180]
        parts = []
        if before:
            parts.append("before: " + before)
        if after:
            parts.append("after: " + after)
        return "\n".join(parts)

    @classmethod
    def _translation_context_hash(cls, request: Any) -> str:
        normalized = " ".join(cls._translation_context(request).split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def next_translation_request(self) -> Any | None:
        request = self.translation_requests.pop()
        if request is not None:
            request_source_hash = hashlib.sha256(
                str(getattr(request, "source_text", "") or "").strip().encode("utf-8")
            ).hexdigest()
            request_context_hash = self._translation_context_hash(request)
            request.rejected_candidates = [
                dict(row)
                for row in getattr(request, "rejected_candidates", [])
                if isinstance(row, dict)
                and not _semantic_review_is_temporarily_unavailable(row)
            ]
            previous = [
                row
                for row in self._translation_rejections.get(
                    int(getattr(request, "utterance_id", 0) or 0),
                    [],
                )
                if str(row.get("source_sha256") or "") == request_source_hash
                and str(row.get("context_sha256") or "") == request_context_hash
            ]
            try:
                previous.extend(
                    self._translation_rejection_ledger.get_rejections(
                        source=str(getattr(request, "source_text", "") or ""),
                        source_language=str(getattr(request, "source_language", self.source_language) or self.source_language),
                        target_language=str(getattr(request, "target_language", self.target_language) or self.target_language),
                        context=self._translation_context(request),
                    )
                )
                self._translation_rejection_memory_status["last_read_error"] = ""
            except Exception as exc:
                self._translation_rejection_memory_status["last_read_error"] = type(exc).__name__
            known = {
                (
                    str(row.get("candidate_sha256") or ""),
                    str(row.get("context_sha256") or ""),
                )
                for row in getattr(request, "rejected_candidates", [])
                if isinstance(row, dict)
            }
            for row in previous:
                key = (
                    str(row.get("candidate_sha256") or ""),
                    str(row.get("context_sha256") or ""),
                )
                if (
                    key[0]
                    and key not in known
                    and not _semantic_review_is_temporarily_unavailable(row)
                ):
                    request.rejected_candidates.append(dict(row))
                    known.add(key)
        return request

    def _cache_translation_review(
        self,
        key: tuple[str, str, str, str, str],
        review: dict[str, Any],
    ) -> None:
        with self._quality_state_lock:
            self._translation_review_cache[key] = dict(review)
            while len(self._translation_review_cache) > 512:
                self._translation_review_cache.pop(next(iter(self._translation_review_cache)))

    def _review_translation_candidate(
        self,
        request: Any,
        candidate: str,
    ) -> tuple[dict[str, Any], str, bool]:
        source = str(getattr(request, "source_text", "") or "").strip()
        target = str(getattr(request, "target_language", self.target_language) or self.target_language)
        normalized_candidate = " ".join(str(candidate or "").split()).strip()
        candidate_hash = hashlib.sha256(
            (source + "\0" + normalized_candidate + "\0" + target).encode("utf-8")
        ).hexdigest()
        source_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        context_hash = self._translation_context_hash(request)
        try:
            from novelfinder.services.translation_auto_judge import SEMANTIC_JUDGE_POLICY_VERSION
        except Exception:
            SEMANTIC_JUDGE_POLICY_VERSION = ""
        cache_key = (
            source_hash, target, candidate_hash, context_hash,
            SEMANTIC_JUDGE_POLICY_VERSION or "judge-unavailable",
        )
        with self._quality_state_lock:
            cached = self._translation_review_cache.get(cache_key)
            cached = dict(cached) if isinstance(cached, dict) else None

        def deterministic_rejection(reason: str, issues: list[str] | None = None) -> tuple[dict[str, Any], str, bool]:
            review = {
                "decision": "rejected",
                "deterministic_decision": "rejected",
                "reason": str(reason or "deterministic_gate_rejected")[:600],
                "source_facts": [source[:120]],
                "candidate_facts": [normalized_candidate[:120]],
                "omissions": list(issues or [])[:8],
                "additions": [], "uncertainties": [], "model": "",
                "reviewer": "shared_deterministic_gate",
                "advisory_only": True,
                "semantic_judge_status": "not_run",
            }
            self._cache_translation_review(cache_key, review)
            return review, candidate_hash, False

        if not source or not normalized_candidate or len(source) > 1200 or len(normalized_candidate) > 1200:
            return deterministic_rejection("empty_or_oversized_source_or_translation")

        from novelfinder.services.subtitle_quality import has_blocking_quality_issue
        from novelfinder.services.translation_review_signals import review_signals
        deterministic_issues = review_signals(
            source,
            normalized_candidate,
            target_language=target,
            context_before=str(getattr(request, "context_before", "") or ""),
            context_after=str(getattr(request, "context_after", "") or ""),
        )
        if has_blocking_quality_issue(deterministic_issues):
            return deterministic_rejection(
                "deterministic_gate_rejected: " + "; ".join(deterministic_issues[:5]),
                deterministic_issues,
            )

        if (
            isinstance(cached, dict)
            and bool(SEMANTIC_JUDGE_POLICY_VERSION)
            and cached.get("semantic_policy_version") == SEMANTIC_JUDGE_POLICY_VERSION
        ):
            cached["deterministic_decision"] = "accepted"
            cached["advisory_only"] = True
            cached.setdefault("semantic_judge_status", str(cached.get("decision") or "pending"))
            return cached, candidate_hash, True

        if not SEMANTIC_JUDGE_POLICY_VERSION:
            return {
                "decision": "unavailable", "deterministic_decision": "accepted",
                "reason": "semantic_judge_unavailable:policy_import_failed",
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
                "model": "", "reviewer": "advisory_only",
                "semantic_policy_version": "", "semantic_judge_status": "unavailable",
                "advisory_only": True,
            }, candidate_hash, False

        try:
            from novelfinder.services.translation_semantic_constraints import source_semantic_constraints
            from novelfinder.services.translation_auto_judge import judge_candidates, rejection_evidence_context
            history = []
            for prior in getattr(request, "rejected_candidates", [])[-8:]:
                if not isinstance(prior, dict) or not (
                    str(prior.get("context_sha256") or "") == context_hash
                    or (not prior.get("context_sha256") and not self._translation_context(request))
                ):
                    continue
                evidence = rejection_evidence_context(prior.get("review"))
                history_row = {
                    "candidate": str(prior.get("candidate") or "")[:240],
                    "reason": str(prior.get("reason") or evidence.pop("reason", "") or "")[:240],
                }
                history_row.update({
                    key: value for key, value in evidence.items()
                    if key in {"omissions", "additions", "uncertainties"}
                })
                history.append(history_row)
            row = {
                "id": int(getattr(request, "request_id")),
                "source": source[:1200],
                "candidate": normalized_candidate[:1200],
                "target_language": target,
                "context_before": str(getattr(request, "context_before", "") or "")[:360],
                "context_after": str(getattr(request, "context_after", "") or "")[:180],
                "semantic_constraints": source_semantic_constraints(source, target_language=target)[:16],
                "previous_rejections": history,
            }
            judge = self._semantic_judge or judge_candidates
            timeout = max(2.0, min(90.0, float(self.config.semantic_review_timeout_seconds)))
        except Exception as exc:
            return {
                "decision": "unavailable", "deterministic_decision": "accepted",
                "reason": f"semantic_judge_unavailable:preparation_{type(exc).__name__}"[:600],
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
                "model": "", "reviewer": "advisory_only",
                "semantic_policy_version": SEMANTIC_JUDGE_POLICY_VERSION,
                "semantic_judge_status": "unavailable", "advisory_only": True,
            }, candidate_hash, False

        def run_judge() -> dict[str, Any]:
            judged, _stats = judge([row], timeout=timeout)
            raw = judged.get(int(row["id"])) if isinstance(judged, dict) else None
            if not isinstance(raw, dict):
                raw = {
                    "decision": "unavailable",
                    "reason": "semantic_judge_unavailable:missing_row_result",
                    "source_facts": [], "candidate_facts": [], "omissions": [],
                    "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
                    "model": "", "reviewer": "ollama_local",
                }
            return _normalize_live_judge_advisory(
                raw, source=source, candidate=normalized_candidate, target_language=target,
            )

        def complete_judge(raw_review: dict[str, Any], queue_wait: float, active_seconds: float) -> None:
            try:
                review = _normalize_live_judge_advisory(
                    raw_review, source=source, candidate=normalized_candidate, target_language=target,
                )
            except Exception as exc:
                review = {
                    "decision": "unavailable",
                    "reason": f"semantic_judge_unavailable:normalization_{type(exc).__name__}"[:600],
                    "source_facts": [], "candidate_facts": [], "omissions": [],
                    "additions": [], "uncertainties": ["avaliacao_local_indisponivel"],
                    "model": "", "reviewer": "advisory_only",
                }
            review.update(
                deterministic_decision="accepted",
                advisory_only=True,
                semantic_judge_status=str(review.get("decision") or "unavailable")[:32],
                judge_queue_wait_seconds=round(max(0.0, queue_wait), 3),
                judge_active_seconds=round(max(0.0, active_seconds), 3),
            )
            self._cache_translation_review(cache_key, review)
            try:
                self._translation_rejection_ledger.record_advisory(
                    source=source,
                    source_language=str(getattr(request, "source_language", self.source_language) or self.source_language),
                    target_language=target,
                    candidate=normalized_candidate,
                    reason=str(review.get("reason") or ""),
                    provider="live_semantic_judge",
                    context=self._translation_context(request),
                    review=review,
                )
                with self._quality_state_lock:
                    self._translation_rejection_memory_status["last_write_error"] = ""
            except Exception as exc:
                with self._quality_state_lock:
                    self._translation_rejection_memory_status["last_write_error"] = type(exc).__name__
            with self._quality_state_lock:
                self.metrics.semantic_judge_advisories_completed += 1
                self.metrics.semantic_judge_queue_wait_seconds += max(0.0, queue_wait)
                self.metrics.semantic_judge_active_seconds += max(0.0, active_seconds)
                if review.get("decision") == "rejected":
                    self.metrics.semantic_judge_advisories_rejected += 1
                elif review.get("decision") == "unavailable":
                    self.metrics.semantic_judge_advisories_unavailable += 1
                last = self._last_translation_quality
                if isinstance(last, dict) and last.get("candidate_sha256") == candidate_hash:
                    last["semantic_judge_status"] = str(review.get("decision") or "unavailable")[:32]
                    last["semantic_judge_reason"] = str(review.get("reason") or "")[:600]
                    last["semantic_judge_model"] = str(review.get("model") or "")[:120]
                    last["semantic_judge_queue_wait_seconds"] = round(max(0.0, queue_wait), 3)
                    last["semantic_judge_active_seconds"] = round(max(0.0, active_seconds), 3)
                    last["semantic_judge_persisted"] = not bool(self._translation_rejection_memory_status["last_write_error"])

        queued = _queue_live_judge_advisory(run_judge, complete_judge)
        if queued:
            review = {
                "decision": "pending",
                "deterministic_decision": "accepted",
                "reason": "semantic_judge_queued_advisory",
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": [], "model": "",
                "reviewer": "advisory_queue",
                "semantic_policy_version": SEMANTIC_JUDGE_POLICY_VERSION,
                "semantic_judge_status": "pending",
                "advisory_only": True,
            }
            self._cache_translation_review(cache_key, review)
            with self._quality_state_lock:
                self.metrics.semantic_judge_advisories_queued += 1
        else:
            review = {
                "decision": "unavailable",
                "deterministic_decision": "accepted",
                "reason": "semantic_judge_queue_full_advisory_not_run",
                "source_facts": [], "candidate_facts": [], "omissions": [],
                "additions": [], "uncertainties": ["fila_consultiva_cheia"],
                "model": "", "reviewer": "advisory_queue",
                "semantic_policy_version": SEMANTIC_JUDGE_POLICY_VERSION,
                "semantic_judge_status": "unavailable",
                "advisory_only": True,
            }
            with self._quality_state_lock:
                self.metrics.semantic_judge_queue_full += 1
        return review, candidate_hash, False

    def _record_translation_rejection(
        self,
        request: Any,
        candidate: str,
        candidate_hash: str,
        reason: str,
        provider: str = "",
        review: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            from novelfinder.services.translation_auto_judge import (
                rejection_evidence_context, rejection_evidence_summary,
            )
            review_context = rejection_evidence_context(review)
            persisted_reason = rejection_evidence_summary(review) or str(reason or "deterministic_gate_rejected")
        except Exception:
            review_context = dict(review) if isinstance(review, dict) else {}
            persisted_reason = str(reason or "deterministic_gate_rejected")
        utterance_id = int(getattr(request, "utterance_id", 0) or 0)
        history = self._translation_rejections.setdefault(utterance_id, [])
        record = {
            "source_sha256": hashlib.sha256(
                str(getattr(request, "source_text", "") or "").strip().encode("utf-8")
            ).hexdigest(),
            "candidate_sha256": candidate_hash,
            "candidate": str(candidate or "")[:2000],
            "provider": str(provider or "")[:120],
            "reason": persisted_reason[:600],
            "review": review_context,
            "context_sha256": self._translation_context_hash(request),
        }
        if not any(
            row.get("candidate_sha256") == candidate_hash
            and row.get("context_sha256") == record["context_sha256"]
            for row in history
        ):
            history.append(record)
        try:
            stored = self._translation_rejection_ledger.record_rejection(
                source=str(getattr(request, "source_text", "") or ""),
                source_language=str(getattr(request, "source_language", self.source_language) or self.source_language),
                target_language=str(getattr(request, "target_language", self.target_language) or self.target_language),
                candidate=str(candidate or ""),
                reason=record["reason"],
                provider=record["provider"],
                context=self._translation_context(request),
            )
            record.update(stored)
            record["persistent"] = True
            self._translation_rejection_memory_status["last_write_error"] = ""
        except Exception as exc:
            record["persistent"] = False
            record["persistence_error"] = type(exc).__name__
            self._translation_rejection_memory_status["last_write_error"] = type(exc).__name__
        return record

    def accept_translation_result(
        self,
        request_id: int,
        translated_text: str,
        *,
        translation_seconds: float,
        received_monotonic: float | None = None,
        voice: str = "",
        translation_provider: str = "",
    ) -> Any:
        now = (
            time.monotonic()
            if received_monotonic is None
            else float(received_monotonic)
        )
        request = self.translation.request_for(int(request_id))
        if request is None:
            raise KeyError(f"unknown translation request_id={request_id}")
        self.metrics.translation_results_received += 1

        if self.translation.request_is_stale(int(request_id)):
            update = self.translation.apply_translation_result(
                int(request_id),
                str(translated_text),
                translation_seconds=float(translation_seconds),
                received_monotonic=now,
            )
            update.quality_decision = "ignored_stale"
            update.quality_reason = "stale_before_deterministic_review"
            self._remember_translation_quality(
                request_id=request_id,
                decision="ignored_stale",
                reason=update.quality_reason,
            )
            return update

        review_started = time.perf_counter()
        review, candidate_hash, cache_hit = self._review_translation_candidate(
            request,
            str(translated_text),
        )
        review_seconds = max(0.0, time.perf_counter() - review_started)
        self.metrics.translation_quality_review_seconds += review_seconds
        if received_monotonic is None:
            now = time.monotonic()
        if self.translation.request_is_stale(int(request_id)):
            update = self.translation.apply_translation_result(
                int(request_id),
                str(translated_text),
                translation_seconds=float(translation_seconds),
                received_monotonic=now,
            )
            update.quality_decision = "ignored_stale"
            update.quality_reason = "stale_after_deterministic_review"
            self._remember_translation_quality(
                request_id=request_id,
                decision=update.quality_decision,
                reason=update.quality_reason,
                candidate_sha256=candidate_hash,
                cache_hit=cache_hit,
                review_seconds=review_seconds,
            )
            return update
        if cache_hit:
            self.metrics.translation_quality_cache_hits += 1
        if review.get("deterministic_decision") != "accepted":
            reason = str(review.get("reason") or "deterministic_gate_rejected")
            # Only this deterministic gate reaches the retry path. The semantic
            # judge is diagnostic and cannot suppress or trigger retries.
            record = self._record_translation_rejection(
                request,
                str(translated_text),
                candidate_hash,
                reason,
                provider=translation_provider,
                review=review,
            )
            update = self.translation.reject_translation_result(
                int(request_id),
                str(translated_text),
                translation_seconds=float(translation_seconds),
                quality_reason=reason,
                quality_candidate_sha256=candidate_hash,
                quality_cache_hit=cache_hit,
                received_monotonic=now,
            )
            self.metrics.translation_quality_rejected += 1
            self._remember_translation_quality(
                request_id=request_id,
                decision="rejected",
                reason=reason,
                candidate_sha256=candidate_hash,
                cache_hit=cache_hit,
                provider=translation_provider,
                reviewer=str(review.get("reviewer") or ""),
                model=str(review.get("model") or ""),
                review_seconds=review_seconds,
                semantic_judge_status=str(review.get("semantic_judge_status") or "not_run"),
                semantic_judge_reason=str(review.get("reason") or ""),
                blocking_authority="deterministic_quality_gate",
            )
            retry = self.translation.retry_rejected_request(
                int(request_id),
                record,
                max_retries=self.config.max_translation_quality_retries,
                now_monotonic=now,
                remember_rejection=True,
            )
            if retry is not None:
                request_source_hash = hashlib.sha256(
                    str(request.source_text or "").strip().encode("utf-8")
                ).hexdigest()
                retry.rejected_candidates = [
                    dict(row)
                    for row in self._translation_rejections.get(request.utterance_id, [])
                    if str(row.get("source_sha256") or "") == request_source_hash
                ]
                self.translation_requests.push(retry)
                self.metrics.translation_requests_emitted += 1
                self.metrics.translation_retry_requests_emitted += 1
                self.state = LiveState.TRANSLATION_PENDING
            else:
                self.state = LiveState.DEGRADED
            self._recount_drops()
            return update

        update = self.translation.apply_translation_result(
            int(request_id),
            str(translated_text),
            translation_seconds=float(translation_seconds),
            received_monotonic=now,
        )
        update.quality_decision = "accepted"
        judge_status = str(review.get("decision") or "pending").casefold()
        update.quality_reason = (
            "deterministic_quality_passed; semantic_judge_advisory_" + judge_status
        )[:600]
        update.quality_candidate_sha256 = candidate_hash
        update.quality_cache_hit = cache_hit
        self.metrics.translation_quality_accepted += 1
        self._remember_translation_quality(
            request_id=request_id,
            decision="accepted",
            reason=update.quality_reason,
            candidate_sha256=candidate_hash,
            cache_hit=cache_hit,
            provider=translation_provider,
            reviewer=str(review.get("reviewer") or ""),
            model=str(review.get("model") or ""),
            review_seconds=review_seconds,
            semantic_judge_status=judge_status,
            semantic_judge_reason=str(review.get("reason") or ""),
            blocking_authority="deterministic_quality_gate",
        )

        if str(getattr(update, "committed_delta", "") or ""):
            self.metrics.stable_translation_updates += 1
            if self.metrics.first_stable_translation_monotonic is None:
                self.metrics.first_stable_translation_monotonic = now

        job = self.tts.submit_translation_update(
            update,
            language=self.target_language,
            voice=voice,
            deadline_monotonic=(
                time.monotonic() + self.config.tts_latency_target_ms / 1000.0
            ),
        )
        if job is not None:
            self._tts_ready.push(job)
            self.metrics.tts_jobs_emitted += 1
            self.state = LiveState.TTS_PENDING

        self._recount_drops()
        return update

    def next_tts_plan(
        self,
        *,
        now_monotonic: float | None = None,
    ) -> TTSPlan | None:
        # The scheduler's own EDF queue is authoritative. _tts_ready is only a
        # bounded observability mirror; drain one matching mirror entry.
        job = self.tts.queue.pop(
            time.monotonic()
            if now_monotonic is None
            else float(now_monotonic)
        )
        if job is None:
            return None

        mirror = self._tts_ready.pop()
        if mirror is not None and getattr(mirror, "sequence", None) != job.sequence:
            # Mirror order can differ after EDF coalescing. This is harmless;
            # scheduler job remains authoritative.
            pass

        decision = self.tts.choose_backend(
            job,
            now_monotonic=now_monotonic,
        )
        self._recount_drops()
        return TTSPlan(job=job, decision=decision)

    def accept_tts_audio(
        self,
        plan: TTSPlan,
        pcm24k_mono: bytes,
        *,
        backend: str | None = None,
        total_seconds: float,
        audio_seconds: float,
        ttfa_seconds: float | None = None,
        success: bool = True,
        error: str = "",
        completed_monotonic: float | None = None,
    ) -> dict[str, Any]:
        from novelfinder.services.live_deadline_tts import SynthesisResult
        from novelfinder.services.live_dsp_timing import (
            WSOLAConfig,
            wsola_time_stretch_pcm16_mono,
        )

        now = (
            time.monotonic()
            if completed_monotonic is None
            else float(completed_monotonic)
        )
        selected_backend = str(
            backend or getattr(plan.decision, "backend", "")
        )
        result = SynthesisResult(
            job_sequence=int(plan.job.sequence),
            utterance_id=int(plan.job.utterance_id),
            backend=selected_backend,
            success=bool(success),
            total_seconds=float(total_seconds),
            audio_seconds=float(audio_seconds),
            ttfa_seconds=(
                None if ttfa_seconds is None else float(ttfa_seconds)
            ),
            completed_monotonic=now,
            error=str(error or ""),
        )

        self.metrics.tts_results_received += 1
        learning = self.tts.record_result(result)
        accepted = self.tts.accept_result(result)

        if not accepted or not success:
            if not accepted:
                self.metrics.stale_tts_results += 1
            self._recount_drops()
            return {
                "accepted": False,
                "learning": learning,
                "written_bytes": 0,
            }

        self.metrics.tts_results_accepted += 1

        # source_clock - dubbed timeline > 0 means dubbing is behind.
        dubbed_clock_ms = self.playout_clock_ms + self.buffered_ms
        drift_ms = self.source_clock_ms - dubbed_clock_ms

        timing = self.timing.update(
            buffered_ms=self.buffered_ms,
            drift_ms=drift_ms,
            available_pause_ms=0.0,
            speech_active=True,
            now_monotonic=now,
        )
        if timing.hard_resync:
            self.metrics.hard_resync_events += 1
            self.state = LiveState.DEGRADED

        stretched = wsola_time_stretch_pcm16_mono(
            bytes(pcm24k_mono),
            playback_ratio=timing.combined_ratio,
            config=WSOLAConfig(
                sample_rate=self.config.sample_rate,
                min_ratio=0.94,
                max_ratio=1.06,
            ),
        )
        written = self.audio_bus.write(stretched)
        self.metrics.audio_bytes_written += written

        if written > 0 and self.metrics.first_audio_monotonic is None:
            self.metrics.first_audio_monotonic = now
        if self.state != LiveState.DEGRADED:
            self.state = LiveState.PLAYOUT

        self._recount_drops()
        return {
            "accepted": True,
            "learning": learning,
            "timing": asdict(timing),
            "written_bytes": written,
            "buffered_ms": self.buffered_ms,
        }

    def playout(self, milliseconds: float) -> bytes:
        data = self.audio_bus.read_ms(
            float(milliseconds),
            timeout=0.001,
        )
        played_ms = (
            len(data)
            / max(1, self.audio_format.bytes_per_second)
            * 1000.0
        )
        self.playout_clock_ms += played_ms
        self.metrics.playout_ms += played_ms
        self.metrics.audio_bytes_played += len(data)
        if self.buffered_ms <= 0.01 and self.state == LiveState.PLAYOUT:
            self.state = LiveState.LISTENING
        return data

    def latency_metrics(self) -> dict[str, float | None]:
        m = self.metrics
        speech = m.first_speech_monotonic
        return {
            "speech_to_stable_source_ms": (
                None
                if speech is None or m.first_stable_source_monotonic is None
                else (
                    m.first_stable_source_monotonic - speech
                ) * 1000.0
            ),
            "speech_to_stable_translation_ms": (
                None
                if speech is None
                or m.first_stable_translation_monotonic is None
                else (
                    m.first_stable_translation_monotonic - speech
                ) * 1000.0
            ),
            "speech_to_first_audio_ms": (
                None
                if speech is None or m.first_audio_monotonic is None
                else (m.first_audio_monotonic - speech) * 1000.0
            ),
        }

    def snapshot(self) -> dict[str, Any]:
        self._recount_drops()
        return {
            "version": VERSION,
            "state": self.state.value,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "source_clock_ms": self.source_clock_ms,
            "playout_clock_ms": self.playout_clock_ms,
            "buffered_ms": self.buffered_ms,
            "metrics": asdict(self.metrics),
            "translation_quality": {
                "last_result": (
                    dict(self._last_translation_quality)
                    if self._last_translation_quality is not None
                    else None
                ),
                "review_cache_entries": len(self._translation_review_cache),
                "rejection_memory": dict(self._translation_rejection_memory_status),
                "semantic_judge_queue": {
                    "pending": _LIVE_JUDGE_ADVISORY_QUEUE.qsize(),
                    "worker_running": bool(
                        _LIVE_JUDGE_ADVISORY_WORKER is not None
                        and _LIVE_JUDGE_ADVISORY_WORKER.is_alive()
                    ),
                },
            },
            "latency": self.latency_metrics(),
            "queues": {
                "asr": len(self.asr_requests),
                "translation": len(self.translation_requests),
                "tts_mirror": len(self._tts_ready),
                "tts_scheduler": len(self.tts.queue),
            },
            "frontend": self.frontend.snapshot(),
            "translation": self.translation.snapshot(),
            "tts": self.tts.snapshot(),
            "timing": self.timing.snapshot(),
            "audio_bus": self.audio_bus.snapshot(),
        }


def structural_probe() -> dict[str, Any]:
    import importlib.util

    modules = (
        "novelfinder.services.live_audio_bus",
        "novelfinder.services.live_speech_frontend",
        "novelfinder.services.live_simultaneous_translation",
        "novelfinder.services.live_deadline_tts",
        "novelfinder.services.live_dsp_timing",
    )
    result = {}
    for name in modules:
        try:
            result[name] = importlib.util.find_spec(name) is not None
        except Exception:
            result[name] = False
    return result


def _sine_pcm16(
    seconds: float,
    *,
    sample_rate: int,
    frequency: float = 220.0,
    amplitude: float = 0.30,
) -> bytes:
    import array
    import math

    count = max(1, int(round(seconds * sample_rate)))
    out = array.array("h")
    for i in range(count):
        t = i / sample_rate
        env = min(
            1.0,
            i / max(1, int(sample_rate * 0.025)),
            (count - i) / max(1, int(sample_rate * 0.025)),
        )
        value = amplitude * env * math.sin(
            2 * math.pi * frequency * t
        )
        out.append(
            max(-32768, min(32767, int(value * 32767)))
        )
    return out.tobytes()


def _scripted_translation(source: str) -> str:
    value = str(source or "")
    if "很好" in value:
        return "Olá mundo, hoje está ótimo."
    if "今天" in value:
        return "Olá mundo, hoje"
    if "世界" in value:
        return "Olá mundo"
    return "Olá"


def synthetic_end_to_end_selftest() -> dict[str, Any]:
    required = structural_probe()
    assert all(required.values()), required

    def synthetic_judge(rows: list[dict[str, Any]], **_kwargs: Any):
        return (
            {
                int(row["id"]): {
                    "decision": "accepted",
                    "reason": "synthetic_fixture_verdict",
                    "source_facts": [str(row.get("source") or "")[:120]],
                    "candidate_facts": [str(row.get("candidate") or "")[:120]],
                    "omissions": [],
                    "additions": [],
                    "uncertainties": [],
                    "model": "synthetic",
                    "reviewer": "selftest",
                }
                for row in rows
            },
            {"status": "ok", "batches": 1, "fallback_single_count": 0, "error_count": 0},
        )

    orchestrator = LiveOrchestrator(
        source_language="zh-CN",
        target_language="pt-BR",
        semantic_judge=synthetic_judge,
        config=OrchestratorConfig(
            target_buffer_ms=900,
            translation_latency_target_ms=1200,
            tts_latency_target_ms=1200,
        ),
    )

    silence = b"\x00\x00" * int(16000 * 0.30)
    speech = _sine_pcm16(
        1.80,
        sample_rate=16000,
        amplitude=0.35,
    )
    tail = b"\x00\x00" * int(16000 * 0.60)

    base = time.monotonic()
    orchestrator.feed_input_pcm16_16khz(silence)
    orchestrator.feed_input_pcm16_16khz(speech)
    orchestrator.feed_input_pcm16_16khz(tail)

    asr_requests = orchestrator.asr_requests.drain()
    assert len(asr_requests) >= 2

    hypotheses = [
        "你好世界",
        "你好世界。今天",
        "你好世界。今天很好",
        "你好世界。今天很好。",
    ]

    translation_requests = []
    for i, request in enumerate(asr_requests):
        text = hypotheses[min(i, len(hypotheses) - 1)]
        if bool(getattr(request, "final", False)):
            text = hypotheses[-1]
        orchestrator.accept_asr_result(
            request.request_id,
            text,
            received_monotonic=base + 0.10 + i * 0.05,
            source_confidence=0.97,
        )
        translation_requests.extend(
            orchestrator.translation_requests.drain()
        )

    assert translation_requests

    translation_updates = []
    for i, request in enumerate(translation_requests):
        update = orchestrator.accept_translation_result(
            request.request_id,
            _scripted_translation(request.source_text),
            translation_seconds=0.08,
            received_monotonic=base + 0.50 + i * 0.05,
        )
        translation_updates.append(update)

    # At least one stable translated piece must have become a TTS job.
    assert orchestrator.metrics.tts_jobs_emitted >= 1

    plans = []
    while True:
        plan = orchestrator.next_tts_plan(
            now_monotonic=base + 0.80
        )
        if plan is None:
            break
        plans.append(plan)

    assert plans

    first_result = None
    for i, plan in enumerate(plans):
        spoken_seconds = max(
            0.35,
            float(plan.decision.estimated_audio_seconds),
        )
        pcm = _sine_pcm16(
            spoken_seconds,
            sample_rate=24000,
            frequency=220 + i * 20,
            amplitude=0.22,
        )
        result = orchestrator.accept_tts_audio(
            plan,
            pcm,
            backend=plan.decision.backend,
            total_seconds=max(0.05, spoken_seconds * 0.35),
            audio_seconds=spoken_seconds,
            ttfa_seconds=0.08,
            success=True,
            completed_monotonic=base + 0.90 + i * 0.05,
        )
        if first_result is None:
            first_result = result

    assert first_result and first_result["accepted"]
    assert orchestrator.buffered_ms > 0
    assert orchestrator.metrics.tts_results_accepted >= 1

    before = orchestrator.buffered_ms
    played = orchestrator.playout(min(250.0, before))
    after = orchestrator.buffered_ms
    assert played
    assert after < before

    snap = orchestrator.snapshot()
    assert snap["metrics"]["asr_requests_emitted"] >= 2
    assert snap["metrics"]["translation_requests_emitted"] >= 1
    assert snap["metrics"]["tts_jobs_emitted"] >= 1
    assert snap["metrics"]["audio_bytes_written"] > 0

    return {
        "version": VERSION,
        "prerequisites": required,
        "pcm_to_frontend": True,
        "asr_request_boundary": True,
        "stable_source_to_translation": True,
        "translation_to_deadline_tts": True,
        "tts_to_dsp_timing": True,
        "dsp_to_audio_bus": True,
        "playout": True,
        "bounded_queues": True,
        "stale_and_coalescing_compatible": True,
        "snapshot": snap,
    }
