"""Typed, durable stop for bounded remote fit; no automatic ACK reconciliation."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import time
from typing import Any
import uuid

_CONCLUSIVE_PREFLIGHT = frozenset({
    "WORKER_UNAVAILABLE", "WORKER_ADMISSION_REFUSED",
})
_LEGACY_TTS_ADAPTER_SHA256 = "D39601057567D9EF08E19117719D97BE781A16FFA14928D7630335B5A68E2670"
_VERIFIED_TTS_WORKER_EXECUTOR_SHA256 = "5E6544BB8339F94EB710B34CF27D18B9596C34E93B98BCCCDAAC8448F1BD27FF"


@dataclass(frozen=True)
class RemoteFitOutcome:
    state: str
    status: str
    local_fallback_allowed: bool = False
    remote_completion_unknown: bool = False
    reconciliation_required: bool = False
    job_id: str = ""
    receipt_path: str = ""
    pending_path: str = ""
    evidence_kind: str = ""
    error_type: str = ""

    def record(self) -> dict[str, Any]:
        return asdict(self)


class RemoteFitDeferred(Exception):
    """Control flow: preserve the checkpoint; never retry TTS or local FFmpeg."""

    def __init__(self, outcome: RemoteFitOutcome):
        self.outcome = outcome
        self.checkpoint: dict[str, Any] = {}
        self.preserved_audio_paths: list[str] = []
        super().__init__("REMOTE_FIT_DEFERRED:" + outcome.status)


def outcome_from_result(result: dict[str, Any]) -> RemoteFitOutcome:
    dispatch = result.get("dispatch")
    details = dispatch if isinstance(dispatch, dict) else result
    status = str(result.get("status") or "FIT_RESULT_UNCLASSIFIED")[:80]
    unknown = (details.get("remote_completion_unknown", False) is not False
               or status == "WORKER_RECOVERY_REQUIRED")
    allowed = details.get("local_fallback_allowed") is True
    verified = status == "REMOTE_VERIFIED" and not unknown
    fallback = (not verified and not unknown and allowed
                and status in _CONCLUSIVE_PREFLIGHT
                and result.get("local_fallback_verified") is True)
    return RemoteFitOutcome(
        "verified" if verified else "local_fallback" if fallback else "defer",
        status, fallback, unknown,
        reconciliation_required=not verified and (unknown or status not in _CONCLUSIVE_PREFLIGHT),
        job_id=str(details.get("job_id") or "")[:128],
        receipt_path=str(details.get("receipt_path") or "")[:2048],
        evidence_kind="official_no_dispatch_receipt" if fallback else "",
    )


def fit_pending_path(root: Path | str) -> Path:
    return Path(root) / "data" / "runtime" / "worker_offload" / "fit_pending.json"


def _read_record(path: Path) -> dict[str, Any]:
    if path.stat().st_size > 65536:
        raise ValueError("FIT_PENDING_TOO_LARGE")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema") != 1 or not value.get("attempt_id"):
        raise ValueError("FIT_PENDING_INVALID")
    return value


def _inherit_prior_remote_uncertainty(path: Path) -> bool:
    """Preserve an older official uncertainty before any new fit preparation.

    A cooldown timestamp is scheduling metadata, not proof that the original
    process ended. No receipt is reconciled or deleted automatically here.
    """
    cooldown = path.with_name("remote_uncertain.json")
    prior: dict[str, Any] = {}
    digest = ""
    status = "REMOTE_COMPLETION_UNCONFIRMED"
    try:
        size = cooldown.stat().st_size
    except FileNotFoundError:
        return False
    except OSError:
        size = -1
    try:
        if not 0 <= size <= 65536:
            raise ValueError("FIT_PRIOR_UNCERTAINTY_SIZE")
        raw = cooldown.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        prior = json.loads(raw.decode("utf-8"))
        if not isinstance(prior, dict):
            raise ValueError("FIT_PRIOR_UNCERTAINTY_FORMAT")
        until = float(prior["until_epoch"])
        if not math.isfinite(until) or until < 0:
            raise ValueError("FIT_PRIOR_UNCERTAINTY_TIME")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        status = "WORKER_RECOVERY_REQUIRED"
        if not isinstance(prior, dict):
            prior = {}
    token = uuid.uuid4().hex
    record = {
        "schema": 1, "attempt_id": token, "created_epoch": time.time(),
        "status": status, "remote_completion_unknown": True,
        "source": "inherited_offload_uncertainty",
        "current_dispatch_attempted": False, "automatic_reconciliation": False,
        "job_id": str(prior.get("job_id") or "")[:128],
        "receipt_path": str(prior.get("receipt_path") or "")[:2048],
        "blocking_cooldown_path": str(cooldown),
        "blocking_cooldown_sha256": digest,
        "blocking_job_id": str(prior.get("job_id") or "")[:128],
        "blocking_receipt_path": str(prior.get("receipt_path") or "")[:2048],
        "blocking_identity_unreadable": status == "WORKER_RECOVERY_REQUIRED",
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as target:
            json.dump(record, target, ensure_ascii=False, indent=2)
            target.flush()
            os.fsync(target.fileno())
    except FileExistsError:
        # A concurrent fit owner won; its marker remains authoritative.
        return True
    except OSError as exc:
        raise RemoteFitDeferred(RemoteFitOutcome(
            "defer", "FIT_PRIOR_UNCERTAINTY_AUDIT_UNAVAILABLE",
            remote_completion_unknown=True, reconciliation_required=True,
            job_id=record["job_id"], receipt_path=record["receipt_path"],
            pending_path=str(cooldown), error_type=type(exc).__name__,
        )) from exc
    return True


def reconcile_inherited_tts_uncertainty(
    root: Path | str, *,
    expected_attempt_id: str,
    expected_fit_pending_sha256: str,
    expected_remote_uncertain_sha256: str,
    expected_tts_receipt_sha256: str,
    expected_health_receipt_sha256: str,
    worker_scan: dict[str, Any],
) -> dict[str, Any]:
    """Archive this verified, no-synthesis incident without clearing unrelated uncertainty.

    The accepted legacy evidence is intentionally pinned to the production
    adapter and worker executor versions inspected for the 2026-12-03 incident.
    Receipts and marker bytes are copied to an append-only reconciliation folder
    before active blockers are removed. Original receipts are never rewritten.
    """
    from .worker_offload_policy import _atomic_json, _single_slot

    legacy_adapter_sha256 = _LEGACY_TTS_ADAPTER_SHA256
    verified_executor_sha256 = _VERIFIED_TTS_WORKER_EXECUTOR_SHA256
    expected_hashes = (
        expected_fit_pending_sha256, expected_remote_uncertain_sha256,
        expected_tts_receipt_sha256, expected_health_receipt_sha256,
    )
    if any(
        not isinstance(value, str) or len(value) != 64
        or any(char not in "0123456789abcdefABCDEF" for char in value)
        for value in expected_hashes
    ):
        raise ValueError("TTS_RECONCILIATION_EXPECTED_HASH_INVALID")
    if (
        not isinstance(expected_attempt_id, str) or len(expected_attempt_id) != 32
        or any(char not in "0123456789abcdef" for char in expected_attempt_id)
    ):
        raise ValueError("TTS_RECONCILIATION_ATTEMPT_INVALID")
    if not isinstance(worker_scan, dict) or (
        worker_scan.get("computer") != "NF-WORKER01"
        or worker_scan.get("executor_sha256") != verified_executor_sha256
        or worker_scan.get("active_job_ids") != []
    ):
        raise ValueError("TTS_RECONCILIATION_WORKER_SCAN_INVALID")

    root_path = Path(root).resolve()
    runtime = root_path / "data" / "runtime" / "worker_offload"
    pending_path = runtime / "fit_pending.json"
    cooldown_path = runtime / "remote_uncertain.json"
    receipts_dir = runtime / "receipts"
    pending_archive = runtime / "reconciliations" / f"fit_pending.{expected_attempt_id}.json"
    cooldown_archive = runtime / "reconciliations" / f"remote_uncertain.{expected_attempt_id}.json"
    audit_path = runtime / "reconciliations" / f"no_synthesis.{expected_attempt_id}.json"

    def read_exact(path: Path, expected_sha256: str) -> tuple[bytes, dict[str, Any]]:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("TTS_RECONCILIATION_FILE_INVALID")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().casefold() != expected_sha256.casefold():
            raise ValueError("TTS_RECONCILIATION_HASH_CHANGED")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("TTS_RECONCILIATION_JSON_INVALID")
        return raw, value

    with _single_slot(runtime / "dispatch.lock") as acquired:
        if not acquired:
            raise RuntimeError("TTS_RECONCILIATION_WORKER_BUSY")
        pending_raw, pending = read_exact(pending_path, expected_fit_pending_sha256)
        cooldown_raw, cooldown = read_exact(cooldown_path, expected_remote_uncertain_sha256)
        if (
            pending.get("schema") != 1 or pending.get("attempt_id") != expected_attempt_id
            or pending.get("status") != "REMOTE_COMPLETION_UNCONFIRMED"
            or pending.get("source") != "inherited_offload_uncertainty"
            or pending.get("current_dispatch_attempted") is not False
            or pending.get("automatic_reconciliation") is not False
            or pending.get("blocking_identity_unreadable") is True
            or pending.get("job_id") != pending.get("blocking_job_id")
            or pending.get("receipt_path") != pending.get("blocking_receipt_path")
        ):
            raise ValueError("TTS_RECONCILIATION_PENDING_NOT_INHERITED")
        if (
            not isinstance(cooldown.get("until_epoch"), (int, float))
            or not math.isfinite(float(cooldown["until_epoch"]))
            or float(cooldown["until_epoch"]) > time.time()
        ):
            raise ValueError("TTS_RECONCILIATION_COOLDOWN_NOT_EXPIRED")

        tts_job = str(pending.get("blocking_job_id") or "")
        health_job = str(cooldown.get("job_id") or "")
        if (
            len(tts_job) != 64 or any(char not in "0123456789abcdef" for char in tts_job)
            or len(health_job) != 64 or any(char not in "0123456789abcdef" for char in health_job)
            or tts_job == health_job
            or cooldown.get("reason") != "TEST_EXTERNAL_NETWORK_BLOCKED"
        ):
            raise ValueError("TTS_RECONCILIATION_JOB_IDENTITY_INVALID")

        def exact_receipt(job_id: str, raw_path: Any, expected_sha256: str) -> dict[str, Any]:
            candidate = Path(str(raw_path or ""))
            expected_path = receipts_dir / f"{job_id}.{candidate.stem.rsplit('.', 1)[-1]}.json"
            if (
                candidate.is_symlink() or candidate.name != expected_path.name
                or candidate.parent.resolve() != receipts_dir.resolve()
                or candidate.resolve(strict=True) != expected_path.resolve(strict=True)
            ):
                raise ValueError("TTS_RECONCILIATION_RECEIPT_PATH_INVALID")
            _, receipt = read_exact(candidate, expected_sha256)
            if (
                receipt.get("job_id") != job_id or receipt.get("dispatch_attempted") is not True
                or receipt.get("local_inference_performed") is not False
                or receipt.get("remote_completion_unknown") is not True
                or receipt.get("status") != "REMOTE_EXECUTION_FAILED"
                or not receipt.get("finished_utc")
            ):
                raise ValueError("TTS_RECONCILIATION_RECEIPT_NOT_CONCLUSIVE")
            return receipt

        tts_receipt = exact_receipt(
            tts_job, pending.get("blocking_receipt_path"), expected_tts_receipt_sha256,
        )
        health_receipt = exact_receipt(
            health_job, cooldown.get("receipt_path"), expected_health_receipt_sha256,
        )
        if (
            tts_receipt.get("operation") != "tts_local"
            or tts_receipt.get("error_code") != "WORKER_RESOURCE_GATE"
            or dict(tts_receipt.get("admission") or {}).get("allowed") is not True
            or health_receipt.get("operation") != "tts_health"
            or health_receipt.get("error_type") != "ConnectionRefusedError"
            or health_receipt.get("error_code") != "TEST_EXTERNAL_NETWORK_BLOCKED"
        ):
            raise ValueError("TTS_RECONCILIATION_OPERATION_NOT_ALLOWED")

        jobs = worker_scan.get("jobs")
        if not isinstance(jobs, dict) or set(jobs) != {tts_job, health_job}:
            raise ValueError("TTS_RECONCILIATION_JOB_SCAN_INCOMPLETE")
        if any(
            not isinstance(jobs[job_id], dict)
            or jobs[job_id].get("directory") is not False
            or jobs[job_id].get("receipt") is not False
            for job_id in (tts_job, health_job)
        ):
            raise ValueError("TTS_RECONCILIATION_JOB_STILL_PRESENT")

        adapter_backup = root_path / "novelfinder" / "services" / (
            "distributed_worker_adapter_a351.py.pre_tts_reconciliation_20261203.bak"
        )
        if adapter_backup.is_symlink() or not adapter_backup.is_file():
            raise ValueError("TTS_RECONCILIATION_ADAPTER_BACKUP_MISSING")
        adapter_digest = hashlib.sha256(adapter_backup.read_bytes()).hexdigest()
        if adapter_digest.casefold() != legacy_adapter_sha256.casefold():
            raise ValueError("TTS_RECONCILIATION_ADAPTER_VERSION_MISMATCH")

        archive_dir = pending_archive.parent
        archive_dir.mkdir(parents=True, exist_ok=True)
        if pending_archive.exists() or cooldown_archive.exists() or audit_path.exists():
            raise FileExistsError("TTS_RECONCILIATION_ARCHIVE_EXISTS")
        for destination, raw in ((cooldown_archive, cooldown_raw), (pending_archive, pending_raw)):
            with destination.open("xb") as target:
                target.write(raw)
                target.flush()
                os.fsync(target.fileno())
            if hashlib.sha256(destination.read_bytes()).digest() != hashlib.sha256(raw).digest():
                raise OSError("TTS_RECONCILIATION_ARCHIVE_VERIFY_FAILED")

        record: dict[str, Any] = {
            "schema": "tts-no-synthesis-reconciliation-v1",
            "state": "PREPARED",
            "created_epoch": time.time(),
            "classification": "KNOWN_PRE_EXECUTION_RESOURCE_REFUSAL",
            "job_ids": {"tts_local": tts_job, "tts_health": health_job},
            "attempt_id": expected_attempt_id,
            "evidence": {
                "fit_pending_sha256": hashlib.sha256(pending_raw).hexdigest(),
                "remote_uncertain_sha256": hashlib.sha256(cooldown_raw).hexdigest(),
                "tts_receipt_sha256": expected_tts_receipt_sha256.lower(),
                "health_receipt_sha256": expected_health_receipt_sha256.lower(),
                "legacy_adapter_sha256": adapter_digest,
                "worker_executor_sha256": verified_executor_sha256,
                "blocking_cooldown_sha256_in_fit_pending": pending.get("blocking_cooldown_sha256"),
                "cooldown_expired": True,
                "worker_job_directories_present": False,
                "worker_receipts_present": False,
                "worker_active_job_ids": [],
                "tts_resource_gate_precedes_run_bounded": True,
                "health_probe_is_read_only": True,
            },
            "remote_execution_confirmed": False,
            "remote_inference_performed": False,
            "input_or_audio_artifacts_modified": False,
            "archive_paths": {
                "fit_pending": str(pending_archive),
                "remote_uncertain": str(cooldown_archive),
            },
        }
        _atomic_json(audit_path, record)

        for path, original, expected in (
            (cooldown_path, cooldown_raw, expected_remote_uncertain_sha256),
            (pending_path, pending_raw, expected_fit_pending_sha256),
        ):
            current = path.read_bytes()
            if (
                hashlib.sha256(current).hexdigest().casefold() != expected.casefold()
                or current != original
            ):
                raise RuntimeError("TTS_RECONCILIATION_MARKER_CHANGED")
            path.unlink()

        record.update(state="APPLIED", applied_epoch=time.time())
        _atomic_json(audit_path, record)
        return {**record, "audit_path": str(audit_path)}


def raise_if_fit_pending(root: Path | str) -> None:
    path = fit_pending_path(root)
    try:
        record = _read_record(path)
    except FileNotFoundError:
        if _inherit_prior_remote_uncertainty(path):
            return raise_if_fit_pending(root)
        return
    except (OSError, ValueError, TypeError):
        raise RemoteFitDeferred(RemoteFitOutcome(
            "defer", "FIT_PENDING_STATE_UNREADABLE",
            remote_completion_unknown=True, reconciliation_required=True,
            pending_path=str(path),
        )) from None
    raise RemoteFitDeferred(RemoteFitOutcome(
        "defer", str(record.get("status") or "FIT_RECONCILIATION_REQUIRED")[:80],
        remote_completion_unknown=record.get("remote_completion_unknown") is not False,
        reconciliation_required=True,
        job_id=str(record.get("job_id") or "")[:128],
        receipt_path=str(record.get("receipt_path") or "")[:2048],
        pending_path=str(path),
    ))


def begin_fit_pending(root: Path | str, spec: dict[str, Any], source: Path) -> str:
    """Claim before Adapter.execute. A crash leaves a durable, fail-closed marker."""
    raise_if_fit_pending(root)
    path = fit_pending_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    job_id = hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    record = {
        "schema": 1, "attempt_id": token, "created_epoch": time.time(),
        "status": "FIT_DISPATCH_PENDING", "remote_completion_unknown": True,
        "job_id": job_id, "request_spec": spec, "canonical_input": str(source),
        "receipt_path": "", "automatic_reconciliation": False,
    }
    try:
        with path.open("x", encoding="utf-8") as target:
            json.dump(record, target, ensure_ascii=False, indent=2)
            target.flush()
            os.fsync(target.fileno())
    except FileExistsError:
        raise_if_fit_pending(root)
        raise RemoteFitDeferred(RemoteFitOutcome("defer", "FIT_PENDING_CLAIM_RACE"))
    return token


def update_fit_pending(root: Path | str, token: str, dispatch: dict[str, Any]) -> None:
    path = fit_pending_path(root)
    record = _read_record(path)
    if record["attempt_id"] != token:
        raise RuntimeError("FIT_PENDING_OWNER_CHANGED")
    status = str(dispatch.get("status") or "FIT_RESULT_UNCLASSIFIED")[:80]
    record.update(
        status=status, updated_epoch=time.time(),
        remote_completion_unknown=(dispatch.get("remote_completion_unknown", False) is not False
                                   or status == "WORKER_RECOVERY_REQUIRED"),
        receipt_path=str(dispatch.get("receipt_path") or "")[:2048],
        remote_execution_confirmed=dispatch.get("remote_execution_confirmed") is True,
    )
    if status == "REMOTE_COMPLETION_UNCONFIRMED":
        # The current request was not sent; this file identifies the original
        # uncertain dispatch. Only metadata is read, never its input or output.
        cooldown = path.with_name("remote_uncertain.json")
        record["blocking_cooldown_path"] = str(cooldown)
        try:
            if cooldown.stat().st_size <= 65536:
                prior = json.loads(cooldown.read_text(encoding="utf-8"))
                record["blocking_job_id"] = str(prior.get("job_id") or "")[:128]
                record["blocking_receipt_path"] = str(prior.get("receipt_path") or "")[:2048]
        except (OSError, ValueError, TypeError, AttributeError):
            record["blocking_identity_unreadable"] = True
    temporary = path.with_name(path.name + "." + token + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as target:
            json.dump(record, target, ensure_ascii=False, indent=2)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def clear_fit_pending(root: Path | str, token: str) -> None:
    """Only this in-flight owner clears its marker after conclusive evidence."""
    path = fit_pending_path(root)
    if _read_record(path)["attempt_id"] != token:
        raise RuntimeError("FIT_PENDING_OWNER_CHANGED")
    path.unlink()


class FitPreparationFailedBeforeDispatch(Exception):
    """Raised only inside preparation boundaries that cannot call Adapter.execute."""
    def __init__(self, phase: str, error_type: str):
        self.phase, self.error_type = phase, str(error_type)[:80]
        super().__init__("FIT_PREPARATION_NOT_SENT:" + phase + ":" + self.error_type)


def local_preparation_fallback(root: Path | str, exc: FitPreparationFailedBeforeDispatch) -> RemoteFitOutcome:
    """Caller-owned local fallback, with a separate receipt; never an A351 ACK."""
    from .safe_io import atomic_write_json
    # A preparation failure must not hide an older or concurrent uncertain send.
    raise_if_fit_pending(root)
    attempt_id = uuid.uuid4().hex
    path = (Path(root) / "data" / "runtime" / "worker_offload"
            / "fit_preparation_receipts" / (attempt_id + ".json"))
    record = {
        "schema": "fit-local-preparation-v1", "attempt_id": attempt_id,
        "created_epoch": time.time(), "phase": exc.phase,
        "error_type": exc.error_type, "status": "FIT_PREPARATION_NOT_SENT",
        "dispatch_attempted": False, "adapter_execute_called": False,
        "remote_completion_unknown": False, "local_fallback_allowed": True,
    }
    try:
        atomic_write_json(path, record)
    except Exception as audit_error:
        raise RemoteFitDeferred(RemoteFitOutcome(
            "defer", "FIT_PREPARATION_AUDIT_UNAVAILABLE",
            evidence_kind="local_preparation_audit_failure",
            error_type=type(audit_error).__name__,
        )) from audit_error
    return RemoteFitOutcome(
        "local_fallback", "FIT_PREPARATION_NOT_SENT", local_fallback_allowed=True,
        receipt_path=str(path), evidence_kind="local_preparation_boundary",
        error_type=exc.error_type,
    )


def verify_no_dispatch_receipt(
    root: Path | str, spec: dict[str, Any], response: dict[str, Any],
) -> dict[str, Any]:
    """Authenticate the current local policy's no-send result by exact correlation.

    This is an integrity check of the trusted principal's receipt, not a
    cryptographic claim about a remote process. No remote work may have begun.
    """
    from .worker_offload_policy import POLICY_VERSION
    status = response.get("status")
    if (status not in _CONCLUSIVE_PREFLIGHT
        or response.get("eligible") is not False
        or response.get("local_fallback_allowed") is not True
        or response.get("remote_completion_unknown", False) is not False
        or response.get("remote_execution_confirmed", False) is not False):
        raise ValueError("FIT_FALLBACK_NOT_AUTHORIZED")
    expected_job = hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if response.get("job_id") != expected_job:
        raise ValueError("FIT_PREFLIGHT_JOB_MISMATCH")
    directory = (Path(root) / "data" / "runtime" / "worker_offload" / "receipts").resolve()
    path = Path(str(response.get("receipt_path") or "")).resolve()
    if path.parent != directory or path.suffix != ".json" or path.stat().st_size > 65536:
        raise ValueError("FIT_PREFLIGHT_RECEIPT_PATH")
    raw = path.read_bytes()
    receipt = json.loads(raw.decode("utf-8"))
    if not isinstance(receipt, dict):
        raise ValueError("FIT_PREFLIGHT_RECEIPT_FORMAT")
    attempt_id = receipt.get("attempt_id")
    if (not isinstance(attempt_id, str) or len(attempt_id) != 32
        or any(c not in "0123456789abcdef" for c in attempt_id)
        or path.name != expected_job + "." + attempt_id + ".json"):
        raise ValueError("FIT_PREFLIGHT_ATTEMPT_MISMATCH")
    if (receipt.get("schema") != POLICY_VERSION or receipt.get("job_id") != expected_job
        or receipt.get("operation") != "dubbing_fit_v1" or receipt.get("status") != status
        or receipt.get("dispatch_attempted") is not False
        or receipt.get("local_inference_performed") is not False
        or receipt.get("remote_completion_unknown", False) is not False
        or receipt.get("remote_execution_confirmed", False) is not False
        or not receipt.get("finished_utc")):
        raise ValueError("FIT_PREFLIGHT_RECEIPT_NOT_CONCLUSIVE")
    return {"kind": "official_no_dispatch_receipt", "job_id": expected_job,
            "attempt_id": attempt_id, "receipt_path": str(path),
            "receipt_sha256": hashlib.sha256(raw).hexdigest(), "dispatch_attempted": False}
