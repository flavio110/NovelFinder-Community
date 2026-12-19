"""Reconcile only the pinned, failed, health-only A351 TTS probe.

This never retries, synthesizes speech, or removes arbitrary worker markers. It
archives the exact production evidence before removing the two stale blockers.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid
from typing import Any

from .worker_offload_policy import _single_slot

JOB_ID = "d99ad0089df1584e59de2b21b50571bc2f4d8be864afb0d8176dc9979b50a477"
ATTEMPT_ID = "4013bac0ea0248b09916a677659d888c"
RECEIPT_ATTEMPT_ID = "875d2b8eabf94e92a6df7bc905bf338f"
FIT_PENDING_SHA256 = "16E8CE17593DD354CA56F91C0B825E4195C0548109534774C72E029F5CB35FF7"
REMOTE_UNCERTAIN_SHA256 = "8736C21E46EA897EC9A0FC3B2E16A395578FAC4E879637EAA0212F8158C5DC25"
RECEIPT_NAME = JOB_ID + ".875d2b8eabf94e92a6df7bc905bf338f.json"
RECEIPT_SHA256 = "A05C6D4F3D7FF8787326522C903C8C03450CF81F4C211133C0C64ED8D53796D6"
WORKER_EXECUTOR_SHA256 = "8F9DD738F3B818BD97BB0B577ABBD60BB005A1A4415B9C920DA721F83F9B4C11"


class ReconciliationRefused(RuntimeError):
    """Stable fail-closed reason without exposing account or file contents."""


def _read_pinned(path: Path, digest: str, *, maximum: int = 65536) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ReconciliationRefused("PROOF_FILE_MISSING_OR_LINKED")
    if path.stat().st_size <= 0 or path.stat().st_size > maximum:
        raise ReconciliationRefused("PROOF_FILE_SIZE_INVALID")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest().upper() != digest.upper():
        raise ReconciliationRefused("PROOF_HASH_CHANGED")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise ReconciliationRefused("PROOF_JSON_INVALID") from None
    if not isinstance(value, dict):
        raise ReconciliationRefused("PROOF_JSON_INVALID")
    return raw, value


def _write_new(path: Path, raw: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _write_record(path: Path, value: dict[str, Any]) -> None:
    raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    _write_new(path, raw)


def diagnose(root: Path | str, share_root: Path | str) -> dict[str, Any]:
    """Check exact incident evidence without changing any file."""
    root_path = Path(root).resolve()
    share = Path(share_root).resolve()
    runtime = root_path / "data" / "runtime" / "worker_offload"
    pending_path = runtime / "fit_pending.json"
    uncertain_path = runtime / "remote_uncertain.json"
    receipt_path = runtime / "receipts" / RECEIPT_NAME
    pending_raw, pending = _read_pinned(pending_path, FIT_PENDING_SHA256)
    uncertain_raw, uncertain = _read_pinned(uncertain_path, REMOTE_UNCERTAIN_SHA256)
    receipt_raw, receipt = _read_pinned(receipt_path, RECEIPT_SHA256)

    expected_receipt = (runtime / "receipts" / RECEIPT_NAME).resolve()
    recorded = Path(str(pending.get("receipt_path") or "")).resolve()
    cooldown_receipt = Path(str(uncertain.get("receipt_path") or "")).resolve()
    if recorded != expected_receipt or cooldown_receipt != expected_receipt:
        raise ReconciliationRefused("RECEIPT_IDENTITY_MISMATCH")
    if (
        pending.get("schema") != 1
        or pending.get("attempt_id") != ATTEMPT_ID
        or pending.get("status") != "REMOTE_COMPLETION_UNCONFIRMED"
        or pending.get("source") != "inherited_offload_uncertainty"
        or pending.get("current_dispatch_attempted") is not False
        or pending.get("automatic_reconciliation") is not False
        or pending.get("blocking_identity_unreadable") is not False
        or pending.get("job_id") != JOB_ID
        or pending.get("blocking_job_id") != JOB_ID
        or pending.get("receipt_path") != pending.get("blocking_receipt_path")
        or pending.get("blocking_cooldown_sha256", "").upper() != REMOTE_UNCERTAIN_SHA256
    ):
        raise ReconciliationRefused("PENDING_MARKER_NOT_PINNED_HEALTH_INCIDENT")
    until = uncertain.get("until_epoch")
    if (
        uncertain.get("job_id") != JOB_ID
        or uncertain.get("reason") != "TEST_EXTERNAL_NETWORK_BLOCKED"
        or isinstance(until, bool)
        or not isinstance(until, (int, float))
        or not math.isfinite(float(until))
        or float(until) > time.time()
    ):
        raise ReconciliationRefused("UNCERTAINTY_COOLDOWN_NOT_EXPIRED_OR_MISMATCHED")
    if (
        receipt.get("job_id") != JOB_ID
        or receipt.get("attempt_id") != RECEIPT_ATTEMPT_ID
        or receipt.get("operation") != "tts_health"
        or receipt.get("status") != "REMOTE_EXECUTION_FAILED"
        or receipt.get("dispatch_attempted") is not True
        or receipt.get("local_inference_performed") is not False
        or receipt.get("remote_completion_unknown") is not True
        or receipt.get("error_type") != "ConnectionRefusedError"
        or receipt.get("error_code") != "TEST_EXTERNAL_NETWORK_BLOCKED"
    ):
        raise ReconciliationRefused("RECEIPT_NOT_HEALTH_ONLY_FAILURE")
    executor = share / "agent" / "a351" / "worker_executor.py"
    if executor.is_symlink() or not executor.is_file():
        raise ReconciliationRefused("WORKER_EXECUTOR_MISSING_OR_LINKED")
    executor_hash = hashlib.sha256(executor.read_bytes()).hexdigest().upper()
    if executor_hash != WORKER_EXECUTOR_SHA256:
        raise ReconciliationRefused("WORKER_EXECUTOR_HASH_CHANGED")
    job_directory = share / "compute_jobs" / JOB_ID
    if job_directory.exists():
        raise ReconciliationRefused("REMOTE_JOB_DIRECTORY_PRESENT")
    return {
        "status": "eligible_health_only_reconciliation",
        "job_id": JOB_ID,
        "operation": "tts_health",
        "remote_synthesis_confirmed": False,
        "audio_payload_present": False,
        "worker_executor_sha256": executor_hash,
        "worker_job_directory_present": False,
        "cooldown_expired": True,
        "fit_pending_sha256": hashlib.sha256(pending_raw).hexdigest().upper(),
        "remote_uncertain_sha256": hashlib.sha256(uncertain_raw).hexdigest().upper(),
        "receipt_sha256": hashlib.sha256(receipt_raw).hexdigest().upper(),
        "will_archive_before_clear": True,
        "will_dispatch_or_synthesize": False,
    }


def reconcile(root: Path | str, share_root: Path | str) -> dict[str, Any]:
    """Archive exact markers, then clear only those two verified blockers."""
    root_path = Path(root).resolve()
    runtime = root_path / "data" / "runtime" / "worker_offload"
    pending_path = runtime / "fit_pending.json"
    uncertain_path = runtime / "remote_uncertain.json"
    reconciliation_id = uuid.uuid4().hex
    archives = runtime / "reconciliations"
    pending_archive = archives / f"tts_health_fit_pending.{reconciliation_id}.json"
    uncertain_archive = archives / f"tts_health_remote_uncertain.{reconciliation_id}.json"
    prepared_path = archives / f"tts_health_reconciliation.{reconciliation_id}.prepared.json"
    applied_path = archives / f"tts_health_reconciliation.{reconciliation_id}.applied.json"

    with _single_slot(runtime / "dispatch.lock") as acquired:
        if not acquired:
            raise ReconciliationRefused("WORKER_DISPATCH_LOCK_BUSY")
        proof = diagnose(root_path, share_root)
        pending_raw = pending_path.read_bytes()
        uncertain_raw = uncertain_path.read_bytes()
        archives.mkdir(parents=True, exist_ok=True)
        _write_new(uncertain_archive, uncertain_raw)
        _write_new(pending_archive, pending_raw)
        if (
            hashlib.sha256(uncertain_archive.read_bytes()).hexdigest().upper() != REMOTE_UNCERTAIN_SHA256
            or hashlib.sha256(pending_archive.read_bytes()).hexdigest().upper() != FIT_PENDING_SHA256
        ):
            raise ReconciliationRefused("ARCHIVE_HASH_VERIFY_FAILED")
        record = {
            "schema": "tts-health-only-reconciliation-v1",
            "state": "PREPARED",
            "created_epoch": time.time(),
            "classification": "FAILED_HEALTH_PROBE_NO_SYNTHESIS_PAYLOAD",
            "evidence": proof,
            "remote_synthesis_confirmed": False,
            "audio_artifacts_modified": False,
            "archived_markers": {
                "fit_pending": str(pending_archive),
                "remote_uncertain": str(uncertain_archive),
            },
            "original_receipt_preserved": True,
        }
        _write_record(prepared_path, record)
        for path, expected in (
            (uncertain_path, REMOTE_UNCERTAIN_SHA256),
            (pending_path, FIT_PENDING_SHA256),
        ):
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest().upper() != expected:
                raise ReconciliationRefused("MARKER_CHANGED_DURING_RECONCILIATION")
            path.unlink()
        record.update(state="APPLIED", applied_epoch=time.time())
        _write_record(applied_path, record)
        return {**record, "prepared_audit_path": str(prepared_path), "audit_path": str(applied_path)}
