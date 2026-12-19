"""Per-stage state machine for a "full cycle" run (research -> translation ->
dubbing -> multilingual media -> final validation -> learning), with atomic
per-stage claiming (try_stage_start) so two workers can never race to start
the same stage.
"""
from __future__ import annotations

import json
import math
import time
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from novelfinder.core.db.connection import open_connection, transaction
from novelfinder.services.cycle_error_display import format_cycle_error_for_display
from novelfinder.services.safe_io import atomic_write_json

TERMINAL_STATUSES = frozenset({"complete", "cancelled"})
RUN_TERMINAL_STATUSES = frozenset({"complete", "cancelled", "ready_for_publication"})

_STAGE_ORDER: tuple[str, ...] = (
    "research_analysis",
    "visual_scene_analysis",
    "translation",
    "translation_quality",
    "dubbing",
    "multilingual_media",
    "final_validation",
    "learning",
    "publication",
)

_STARTABLE_STATUSES: tuple[str, ...] = ("pending", "blocked", "failed")

_COVERAGE_BY_PROFILE = {"fast": 90.0, "balanced": 95.0, "quality": 98.0}

STALE_DUBBING_CLAIM_SECONDS = 180.0


def stale_dubbing_claim_recovery_due(stage_status: str, age_seconds: float, *, worker_active: bool,
                                     explicitly_paused: bool, claim_details: dict[str, Any] | None = None) -> bool:
    """Return whether a stale running claim or early preflight can be woken."""
    try:
        age = float(age_seconds)
    except (TypeError, ValueError, OverflowError):
        return False
    status = str(stage_status or '').casefold()
    details = claim_details if isinstance(claim_details, dict) else {}
    stale_preflight = (status == 'pending'
                       and str(details.get('claim') or '') == 'automatic_singleflight_early'
                       and str(details.get('phase') or '') == 'self_healing_preflight')
    return ((status == 'running' or stale_preflight)
            and math.isfinite(age) and age >= STALE_DUBBING_CLAIM_SECONDS
            and not bool(worker_active) and not bool(explicitly_paused))



@dataclass(frozen=True)
class FullCycleProfile:
    name: str
    target_language: str
    target_languages: tuple[str, ...]
    source_language: str
    generate_dubbing: bool
    generate_multilingual_media: bool
    allow_external_services: bool
    minimum_translation_coverage: float

    @classmethod
    def preset(
        cls,
        name: str,
        *,
        target_language: str,
        target_languages: Any,
        source_language: str,
        generate_dubbing: bool,
        generate_multilingual_media: bool,
        allow_external_services: bool,
    ) -> "FullCycleProfile":
        return cls(
            name=str(name),
            target_language=str(target_language),
            target_languages=tuple(target_languages or ()),
            source_language=str(source_language),
            generate_dubbing=bool(generate_dubbing),
            generate_multilingual_media=bool(generate_multilingual_media),
            allow_external_services=bool(allow_external_services),
            minimum_translation_coverage=_COVERAGE_BY_PROFILE.get(str(name), 95.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target_language": self.target_language,
            "target_languages": list(self.target_languages),
            "source_language": self.source_language,
            "generate_dubbing": self.generate_dubbing,
            "generate_multilingual_media": self.generate_multilingual_media,
            "allow_external_services": self.allow_external_services,
            "minimum_translation_coverage": self.minimum_translation_coverage,
        }


@dataclass
class QualityResult:
    status: str
    details: dict[str, Any]
    warning: str


QUALITY_RUNTIME_REVISION = 1

def translation_quality_gate(translated_artifacts: dict[str, Any], *, minimum_coverage: float) -> QualityResult:
    from novelfinder.services.workflow_coordinator import normalize_translation_artifacts

    artifacts = normalize_translation_artifacts(translated_artifacts)
    semantic_status = ""
    semantic_rejected_count = 0
    json_path = str(artifacts.get("json_path") or "").strip()
    try:
        from novelfinder.services.translation_semantic_review import translation_semantic_review_status
        semantic_review = translation_semantic_review_status(json_path or None)
    except Exception as exc:
        semantic_review = {
            "semantic_review_status": "machine_rejected",
            "machine_rejected_count": 1,
            "semantic_review_reason": f"{type(exc).__name__}: {exc}",
        }
    semantic_status = str(semantic_review.get("semantic_review_status") or "machine_rejected")
    semantic_rejected_count = int(semantic_review.get("machine_rejected_count") or 0)
    saved_quality_blocker_count = max(
        int(artifacts.get(field) or 0) for field in (
            "blocker_count", "blocking_review_count", "repair_segment_count", "rejected_count",
        )
    )
    from novelfinder.services.translation_semantic_review import semantic_review_allows_dubbing
    if semantic_status == "machine_accepted" and (
        not semantic_review_allows_dubbing(semantic_review, automatic=True)
        or semantic_rejected_count != 0
        or int(semantic_review.get("machine_accepted_count") or 0) <= 0
    ):
        semantic_status = "machine_rejected"
    reason = str(semantic_review.get("semantic_review_reason") or "")
    source_pending = reason.startswith("TRANSLATION_SOURCE_")
    media_pending = reason == "TRANSLATION_SOURCE_MEDIA_VERIFICATION_REQUIRED"
    diagnostics = artifacts.get("translation_diagnostics")
    checked = (diagnostics.get("saved_quality_revalidation") or {}) if isinstance(diagnostics, dict) else {}
    current_digest = checked.get("content_sha256") if isinstance(checked, dict) else None
    changed = bool(current_digest and current_digest != semantic_review.get("translation_sha256"))
    if source_pending or changed:
        # Missing source evidence and a file replacement are global holds. The
        # recorded segment counts stay intact, and no runtime approval survives.
        artifacts.update(
            source_media_verification_required=media_pending,
            source_evidence_verification_required=source_pending,
            runtime_safe_for_full_dubbing=False,
            runtime_translation_decision="rejected",
            semantic_review_status="machine_rejected",
            semantic_review_required=True,
        )
        if isinstance(translated_artifacts, dict):
            translated_artifacts.update(artifacts)
        return QualityResult(
            status="blocked", details={
                "coverage_percent": float(artifacts.get("coverage_percent") or 0.0),
                "minimum_coverage": minimum_coverage, "safe_for_full_dubbing": False,
                "semantic_review_status": "machine_rejected",
                "source_media_verification_required": media_pending,
                "source_evidence_verification_required": source_pending,
                "translation_changed": changed,
                "saved_quality_blocker_count": saved_quality_blocker_count,
                "blocker_count": max(1, int(artifacts.get("blocking_review_count") or 0)),
                "accepted_count": int(artifacts.get("accepted_count") or 0),
                "rejected_count": int(artifacts.get("rejected_count") or 0),
            },
            warning=("A tradução mudou durante a leitura. Revalide a versão atual antes de dublar."
                     if changed else "Dublagem bloqueada. Falta confirmar a origem da mídia ou da legenda."),
        )
    artifacts["source_media_verification_required"] = False
    artifacts["source_evidence_verification_required"] = False
    if semantic_status != "machine_accepted":
        semantic_rejected_count = max(1, semantic_rejected_count)
        artifacts["translation_decision"] = "rejected"
        artifacts["semantic_review_required"] = True
        artifacts["safe_for_full_dubbing"] = False
        artifacts["accepted_count"] = int(semantic_review.get("machine_accepted_count") or 0)
        artifacts["rejected_count"] = max(
            int(artifacts.get("rejected_count") or 0),
            semantic_rejected_count,
        )
        artifacts["blocking_review_count"] = max(
            int(artifacts.get("blocking_review_count") or 0),
            semantic_rejected_count,
        )
        artifacts["repair_segment_count"] = max(
            int(artifacts.get("repair_segment_count") or 0),
            semantic_rejected_count,
        )
        artifacts["needs_review_count"] = max(
            int(artifacts.get("needs_review_count") or 0),
            semantic_rejected_count,
        )
    else:
        artifacts["translation_decision"] = "accepted"
        artifacts["semantic_review_required"] = False
        artifacts["accepted_count"] = int(semantic_review.get("machine_accepted_count") or 0)
        artifacts["rejected_count"] = semantic_rejected_count
    artifacts["semantic_review_status"] = semantic_status
    artifacts["machine_rejected_count"] = semantic_rejected_count
    coverage = float(artifacts.get("coverage_percent") or 0.0)
    safe_for_dubbing = artifacts.get("safe_for_full_dubbing") is True
    blocker_count = max(
        int(artifacts.get("blocking_review_count") or 0),
        int(artifacts.get("repair_segment_count") or 0),
        int(artifacts.get("rejected_count") or 0),
        # blocker_count summarizes an older result. Keep all specific holds,
        # including deterministic blockers and explicit IDs, on the current file.
        len(artifacts.get("blocking_ids") or []),
        semantic_rejected_count,
    )
    runtime_ok = bool(
        coverage >= minimum_coverage and safe_for_dubbing and blocker_count == 0
        and semantic_status == "machine_accepted"
    )
    artifacts.update(blocker_count=blocker_count, runtime_safe_for_full_dubbing=runtime_ok,
                     runtime_translation_decision="accepted" if runtime_ok else "rejected")
    if isinstance(translated_artifacts, dict):
        translated_artifacts.update(artifacts)
    details = {
        "coverage_percent": coverage,
        "minimum_coverage": minimum_coverage,
        "safe_for_full_dubbing": runtime_ok,
        "accepted_count": int(artifacts.get("accepted_count") or 0),
        "rejected_count": int(artifacts.get("rejected_count") or 0),
        "saved_quality_blocker_count": saved_quality_blocker_count,
        "blocker_count": blocker_count,
        "semantic_review_status": semantic_status,
    }
    if not runtime_ok:
        if coverage < minimum_coverage:
            warning = (
                f"Cobertura de tradução {coverage:.1f}% abaixo do mínimo {minimum_coverage:.1f}% "
                "exigido para dublar com segurança."
            )
        elif blocker_count:
            warning = (
                f"Dublagem bloqueada: {blocker_count} segmentos foram rejeitados pelas regras automáticas atuais; "
                "a tradução salva foi preservada."
            )
        else:
            warning = "Dublagem bloqueada: a tradução não está marcada como segura pelas regras atuais."
        return QualityResult(status="blocked", details=details, warning=warning)
    return QualityResult(status="passed", details=details, warning="")


def translation_quality_checkpoint_matches(
    status: str, current: dict[str, Any], result: QualityResult,
    evidence: dict[str, Any],
) -> bool:
    """True only when status, validator receipt, decision and evidence agree."""
    if str(status or "") != "complete" or result.status == "blocked":
        return False
    from novelfinder.services.autonomous_accept_reject import decision_for, validator_receipt
    receipt = validator_receipt(
        "translation_quality_gate", passed=True, evidence=evidence,
    )
    if current.get("validation_receipt") != receipt:
        return False
    expected_decision = decision_for(
        "translation_quality", passed=True,
        evidence_sha256=receipt["evidence_sha256"],
    )
    if current.get("automatic_decision") != expected_decision:
        return False
    return all(current.get(key) == value for key, value in evidence.items())


def reconcile_translation_quality_checkpoint(
    store: Any,
    run_id: str,
    translated_artifacts: dict[str, Any],
    *,
    minimum_coverage: float,
    transcript_path: Any = None,
    translation_job_id: str = "",
) -> tuple[QualityResult, bool]:
    """Make the persisted quality stage agree with the current saved artifact.

    Idempotent: an identical receipt/decision is never rewritten. A source
    rejection (transcript fingerprint mismatch) stays blocked until the
    current source is revalidated; a bare reconcile cannot override it.
    """
    from novelfinder.services.autonomous_accept_reject import decision_for, validator_receipt
    result = translation_quality_gate(
        translated_artifacts,
        minimum_coverage=minimum_coverage,
    )
    current_status = str(store.stage_status(run_id, "translation_quality") or "pending")
    current = store.stage_details(run_id, "translation_quality") or {}
    evidence = dict(result.details)
    # Job binding survives only for the same artifact; a different artifact
    # never inherits the old job binding.
    if translation_job_id:
        evidence["translation_job_id"] = str(translation_job_id)
    elif current.get("translation_job_id") and (
        current.get("translation_content_fingerprint")
        == evidence.get("translation_content_fingerprint")
    ):
        evidence["translation_job_id"] = current["translation_job_id"]

    warning = result.warning
    if transcript_path is not None:
        from novelfinder.services import translation as _translation_module
        current_fingerprint = str(
            _translation_module.source_transcript_fingerprint(Path(transcript_path)) or ""
        )
        expected_fingerprint = str(
            translated_artifacts.get("source_transcript_fingerprint")
            or evidence.get("source_transcript_fingerprint") or ""
        )
        if not expected_fingerprint or current_fingerprint != expected_fingerprint:
            evidence = {
                **evidence,
                "safe_for_full_dubbing": False,
                "blocker_count": max(1, int(evidence.get("blocker_count") or 0)),
                "source_evidence_verification_required": True,
                "semantic_review_reason": "TRANSLATION_SOURCE_TRANSCRIPT_FINGERPRINT_MISMATCH",
                "current_source_transcript_fingerprint": current_fingerprint,
            }
            warning = "translation_source_transcript_fingerprint_mismatch"
            result = QualityResult(status="blocked", details=evidence, warning=warning)
    elif (
        current_status in {"blocked", "failed"}
        and current.get("source_evidence_verification_required")
        and result.status != "blocked"
    ):
        # Without revalidating the current source, the rejection stands.
        kept = {k: v for k, v in current.items() if k != "automatic_decision"}
        return QualityResult(
            status="blocked", details=kept,
            warning="translation_source_transcript_fingerprint_mismatch",
        ), False

    if result.status != "blocked":
        if translation_quality_checkpoint_matches(current_status, current, result, evidence):
            return result, False
    else:
        current_wo_decision = {
            k: v for k, v in current.items() if k != "automatic_decision"
        }
        expected_decision = decision_for(
            "translation_quality", passed=False,
            reason=warning or "translation_quality_blocked",
        )
        if (
            current_status == "blocked"
            and current_wo_decision == evidence
            and current.get("automatic_decision") == expected_decision
        ):
            return result, False

    if current_status != "pending":
        store.reset_stage(run_id, "translation_quality")
    store.stage_start(run_id, "translation_quality", evidence)
    if result.status == "blocked":
        store.stage_fail(
            run_id,
            "translation_quality",
            warning or "translation_quality_blocked",
            blocked=True,
            details=evidence,
        )
    else:
        store.stage_complete(
            run_id,
            "translation_quality",
            details=evidence,
            warning=warning,
            receipt=validator_receipt(
                "translation_quality_gate", passed=True, evidence=evidence,
            ),
        )
    store.write_report(run_id)
    return result, True


class FullCycleStore:
    @property
    def _conn(self):
        # Streamlit resumes a retained generator on a new script thread.
        # Each thread owns its connection and transaction; never share SQLite
        # connections by merely disabling check_same_thread.
        local = self.__dict__.setdefault('_thread_connections', threading.local())
        connection = getattr(local, 'connection', None)
        if connection is None:
            connection = local.connection = open_connection(self.path)
        return connection

    @_conn.setter
    def _conn(self, connection):
        local = self.__dict__.setdefault('_thread_connections', threading.local())
        local.connection = connection

    def __init__(self, database_path: Path) -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = open_connection(self.path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS full_cycle_runs ("
            "run_id TEXT PRIMARY KEY, video_id TEXT, status TEXT, profile_json TEXT, "
            "created_at REAL, updated_at REAL)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS full_cycle_stages ("
            "run_id TEXT, stage TEXT, stage_order INTEGER, status TEXT, error TEXT, "
            "details_json TEXT, artifacts_json TEXT, attempts INTEGER DEFAULT 0, "
            "started_at REAL, updated_at REAL, PRIMARY KEY (run_id, stage))"
        )
        self._conn.commit()

    # -- run lifecycle ----------------------------------------------------

    def _ensure_stages_locked(self, run_id: str, now: float) -> None:
        for index, stage in enumerate(_STAGE_ORDER):
            self._conn.execute(
                "INSERT OR IGNORE INTO full_cycle_stages (run_id, stage, stage_order, status, error, details_json, "
                "artifacts_json, attempts, started_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (run_id, stage, index, "pending", "", "{}", "{}", 0, None, now),
            )

    def create_or_resume(self, *, video_id: str, profile: FullCycleProfile, run_id: Optional[str] = None) -> str:
        now = time.time()
        conn = self._conn
        # BEGIN IMMEDIATE serializes check-then-insert across connections,
        # so concurrent creators converge on one active run.
        own_transaction = not conn.in_transaction
        if own_transaction:
            conn.execute("BEGIN IMMEDIATE")
        try:
            if run_id:
                row = conn.execute("SELECT run_id FROM full_cycle_runs WHERE run_id=?", (run_id,)).fetchone()
                if row is not None:
                    self._ensure_stages_locked(run_id, now)
                    if own_transaction:
                        conn.execute("COMMIT")
                    return run_id
            existing = conn.execute(
                "SELECT run_id FROM full_cycle_runs WHERE video_id=? AND status NOT IN ('complete','cancelled','obsolete') "
                "ORDER BY created_at DESC LIMIT 1",
                (video_id,),
            ).fetchone()
            if existing is not None:
                self._ensure_stages_locked(existing["run_id"], now)
                if own_transaction:
                    conn.execute("COMMIT")
                return existing["run_id"]
            new_run_id = run_id or f"fc_{video_id}_{uuid.uuid4().hex}"
            conn.execute(
                "INSERT INTO full_cycle_runs (run_id, video_id, status, profile_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (new_run_id, video_id, "running", json.dumps(profile.to_dict()), now, now),
            )
            self._ensure_stages_locked(new_run_id, now)
            if own_transaction:
                conn.execute("COMMIT")
            return new_run_id
        except Exception:
            if own_transaction and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def ensure_stages(self, run_id: str) -> None:
        conn = self._conn
        own_transaction = not conn.in_transaction
        if own_transaction:
            conn.execute("BEGIN IMMEDIATE")
        try:
            self._ensure_stages_locked(run_id, time.time())
            if own_transaction:
                conn.execute("COMMIT")
        except Exception:
            if own_transaction and conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _touch_run(self, run_id: str, *, reactivate: bool = False) -> None:
        now = time.time()
        if reactivate:
            self._conn.execute(
                "UPDATE full_cycle_runs SET status=CASE WHEN status IN ('complete','cancelled','obsolete') THEN status ELSE 'running' END, updated_at=? WHERE run_id=?",
                (now, run_id),
            )
        else:
            self._conn.execute("UPDATE full_cycle_runs SET updated_at=? WHERE run_id=?", (now, run_id))

    # -- stage reads --------------------------------------------------------

    def stage_status(self, run_id: str, stage: str) -> str:
        row = self._conn.execute(
            "SELECT status FROM full_cycle_stages WHERE run_id=? AND stage=?", (run_id, stage)
        ).fetchone()
        return str(row["status"]) if row is not None else "pending"

    def stage_age_seconds(self, run_id: str, stage: str) -> float:
        row = self._conn.execute(
            "SELECT updated_at FROM full_cycle_stages WHERE run_id=? AND stage=?", (run_id, stage)
        ).fetchone()
        stamp = float(row["updated_at"] or 0.0) if row is not None else 0.0
        return max(0.0, time.time() - stamp) if stamp > 0.0 else 1.0e9

    def stage_details(self, run_id: str, stage: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT details_json FROM full_cycle_stages WHERE run_id=? AND stage=?", (run_id, stage)
        ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["details_json"] or "{}")
        except Exception:
            value = {}
        return value if isinstance(value, dict) else {}

    # -- stage writes -------------------------------------------------------

    def stage_start(self, run_id: str, stage: str, details: dict[str, Any]) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE full_cycle_stages SET status='running', details_json=?, started_at=?, updated_at=?, "
                "attempts=attempts+1 WHERE run_id=? AND stage=?",
                (json.dumps(details or {}, default=str), now, now, run_id, stage),
            )
            self._touch_run(run_id, reactivate=True)

    def try_stage_start(
        self,
        run_id: str,
        stage: str,
        details: dict[str, Any],
        *,
        allowed_statuses: tuple[str, ...] = _STARTABLE_STATUSES,
    ) -> bool:
        now = time.time()
        placeholders = ",".join("?" for _ in allowed_statuses)
        with transaction(self._conn):
            cursor = self._conn.execute(
                f"UPDATE full_cycle_stages SET status='running', details_json=?, started_at=?, updated_at=?, "
                f"attempts=attempts+1 WHERE run_id=? AND stage=? AND status IN ({placeholders})",
                (json.dumps(details or {}, default=str), now, now, run_id, stage, *allowed_statuses),
            )
            claimed = cursor.rowcount == 1
            if claimed:
                self._touch_run(run_id, reactivate=True)
        return claimed

    def stage_complete(
        self,
        run_id: str,
        stage: str,
        *,
        artifacts: Optional[dict[str, Any]] = None,
        details: Optional[dict[str, Any]] = None,
        warning: str = "",
        receipt: Optional[dict[str, Any]] = None,
    ) -> None:
        from novelfinder.services.autonomous_accept_reject import (
            checked_receipt, decision_for, missing_receipt,
        )
        details = dict(details or {})
        # Finishing a stage is not acceptance: ACEITO only on a validator receipt.
        details.pop("automatic_decision", None)
        if receipt is None:
            details["validation_receipt"] = missing_receipt(
                stage, reason="skipped" if details.get("skipped") is True else "no_validator_receipt",
            )
        else:
            checked = checked_receipt(receipt)
            if not checked["passed"]:
                raise ValueError("STAGE_COMPLETE_REQUIRES_PASSING_RECEIPT")
            details["validation_receipt"] = checked
            details["automatic_decision"] = decision_for(
                stage, passed=True, evidence_sha256=checked["evidence_sha256"],
            )
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE full_cycle_stages SET status='complete', error=?, details_json=?, artifacts_json=?, "
                "updated_at=? WHERE run_id=? AND stage=?",
                (
                    warning or "",
                    json.dumps(details or {}, default=str),
                    json.dumps(artifacts or {}, default=str),
                    now,
                    run_id,
                    stage,
                ),
            )
            self._touch_run(run_id)

    def stage_fail(
        self,
        run_id: str,
        stage: str,
        message: Any,
        *,
        blocked: bool = False,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        from novelfinder.services.autonomous_accept_reject import decision_for
        details = dict(details or {})
        details["automatic_decision"] = decision_for(stage, passed=False, reason=str(message))
        now = time.time()
        status = "blocked" if blocked else "failed"
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE full_cycle_stages SET status=?, error=?, details_json=?, updated_at=? "
                "WHERE run_id=? AND stage=?",
                (status, str(message), json.dumps(details or {}, default=str), now, run_id, stage),
            )
            self._touch_run(run_id, reactivate=True)

    def stage_skip(self, run_id: str, stage: str, reason: str) -> None:
        self.stage_complete(run_id, stage, details={"skipped": True, "reason": reason})

    def reset_stage(self, run_id: str, stage: str) -> None:
        now = time.time()
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE full_cycle_stages SET status='pending', error='', updated_at=? WHERE run_id=? AND stage=?",
                (now, run_id, stage),
            )
            self._touch_run(run_id, reactivate=True)

    def reset_from_stage(self, run_id: str, stage: str, *, reason: str,
                         clear_evidence: bool = False) -> None:
        downstream = _STAGE_ORDER[_STAGE_ORDER.index(stage):] if stage in _STAGE_ORDER else (stage,)
        now = time.time()
        with transaction(self._conn):
            for downstream_stage in downstream:
                if clear_evidence:
                    # Stale stage evidence (receipts/decisions/artifacts) must
                    # not survive into the explicit rerun.
                    self._conn.execute(
                        "UPDATE full_cycle_stages SET status='pending', error=?, "
                        "details_json='{}', artifacts_json='{}', updated_at=? "
                        "WHERE run_id=? AND stage=?",
                        (reason, now, run_id, downstream_stage),
                    )
                else:
                    self._conn.execute(
                        "UPDATE full_cycle_stages SET status='pending', error=?, updated_at=? "
                        "WHERE run_id=? AND stage=?",
                        (reason, now, run_id, downstream_stage),
                    )
            self._touch_run(run_id, reactivate=True)

    # -- aggregate reads ------------------------------------------------------

    def next_stage(self, run_id: str) -> str:
        rows = self._conn.execute(
            "SELECT stage, status FROM full_cycle_stages WHERE run_id=? ORDER BY stage_order", (run_id,)
        ).fetchall()
        for row in rows:
            if row["status"] not in TERMINAL_STATUSES:
                return str(row["stage"])
        return ""

    def summary(self, run_id: str) -> dict[str, Any]:
        run_row = self._conn.execute("SELECT status FROM full_cycle_runs WHERE run_id=?", (run_id,)).fetchone()
        stage_rows = self._conn.execute(
            "SELECT stage, status, error, details_json, started_at, updated_at, attempts FROM full_cycle_stages "
            "WHERE run_id=? ORDER BY stage_order",
            (run_id,),
        ).fetchall()
        stages = []
        for row in stage_rows:
            started_at = row["started_at"]
            elapsed = max(0.0, (row["updated_at"] or 0) - started_at) if started_at else 0.0
            try:
                details = json.loads(row["details_json"] or "{}") if "details_json" in row.keys() else {}
            except (ValueError, TypeError):
                details = {}
            verdict = details.get("automatic_decision") if isinstance(details, dict) else None
            receipt = details.get("validation_receipt") if isinstance(details, dict) else None
            pause_reason_display = (
                format_cycle_error_for_display(details.get("pause_reason"))
                if isinstance(details, dict)
                else ""
            )
            stages.append(
                {
                    "stage": row["stage"],
                    "status": row["status"],
                    "error": row["error"] or "",
                    "pause_reason_display": pause_reason_display,
                    "attempts": int(row["attempts"] or 0),
                    "elapsed_seconds": elapsed,
                    "decision": verdict if isinstance(verdict, dict) else None,
                    "validation": receipt if isinstance(receipt, dict) else None,
                }
            )
        next_stage_name = self.next_stage(run_id)
        run_status = str(run_row["status"]) if run_row is not None else "unknown"
        if not next_stage_name and run_status not in RUN_TERMINAL_STATUSES:
            run_status = "complete"
            self._conn.execute("UPDATE full_cycle_runs SET status='complete' WHERE run_id=?", (run_id,))
            self._conn.commit()
        terminal_count = sum(1 for item in stages if item["status"] in TERMINAL_STATUSES)
        progress_percent = round(100.0 * terminal_count / max(1, len(stages)), 1)
        return {
            "run_id": run_id,
            "status": run_status,
            "stages": stages,
            "next_stage": next_stage_name,
            "progress_percent": progress_percent,
        }

    def run_info(self, run_id: str) -> Optional[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT run_id, video_id, status, profile_json, created_at, updated_at FROM full_cycle_runs WHERE run_id=?",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            profile = json.loads(row["profile_json"] or "{}")
        except Exception:
            profile = {}
        return {
            "run_id": str(row["run_id"]),
            "video_id": str(row["video_id"] or ""),
            "status": str(row["status"] or ""),
            "profile": profile if isinstance(profile, dict) else {},
            "created_at": float(row["created_at"] or 0.0),
            "updated_at": float(row["updated_at"] or 0.0),
        }

    def stage_artifacts(self, run_id: str, stage: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT artifacts_json FROM full_cycle_stages WHERE run_id=? AND stage=?",
            (run_id, stage),
        ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["artifacts_json"] or "{}")
        except Exception:
            value = {}
        return value if isinstance(value, dict) else {}

    def latest_resumable_run(self, video_id: str) -> Optional[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT run_id, profile_json FROM full_cycle_runs WHERE video_id=? "
            "AND status NOT IN ('complete','cancelled','obsolete') ORDER BY created_at DESC LIMIT 1",
            (video_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            profile = json.loads(row["profile_json"] or "{}")
        except Exception:
            profile = {}
        return {"run_id": row["run_id"], "profile": profile}

    def write_report(self, run_id: str, report_path: Optional[Path] = None) -> None:
        path = Path(report_path) if report_path else self.path.parent / "full_cycle_report.json"
        atomic_write_json(path, self.summary(run_id), indent=2)
