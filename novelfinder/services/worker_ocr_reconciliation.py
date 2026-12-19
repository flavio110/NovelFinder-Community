"""Explicit reconciliation of one terminated OCR batch's global cooldown.

This does not accept OCR output, reconcile a Fit attempt, or authorize OCR replay.
Only the pinned global marker is archived. OCR fences and native claims remain.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import ctypes
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

OP = "rapidocr_cpu_batch_v1"
SCHEMA = "ocr-terminated-failure-reconciliation-v1"
GiB = 1024 ** 3
RUNTIME = Path("data/runtime/worker_offload")
LOCAL_LEDGER = Path("data/runtime/ocr_worker_batch_v3/ledger.json")
LOCAL_LOCK = Path("data/runtime/ocr_worker_batch_v3/dispatch.lock")
SHA = re.compile(r"[0-9a-f]{64}\Z")


class ReconciliationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ReconciliationRequest:
    root: Path
    share_root: Path
    consumer_root: Path
    archive_dir: Path
    batch_spec: dict
    expected_batch_id: str
    expected_batch_sha256: str
    expected_marker_sha256: str
    expected_receipt_sha256: str
    expected_supervision_sha256: str
    expected_local_fence_sha256: str
    expected_claim_sha256: dict[str, str]


def _need(value, code):
    if not value:
        raise ReconciliationError(code)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            _need(key not in value, "DUPLICATE_PROOF_KEY")
            value[key] = item
        return value
    try:
        value = json.loads(raw, object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ReconciliationError("PROOF_JSON_INVALID") from exc
    _need(type(value) is dict, "PROOF_OBJECT_REQUIRED")
    return value


def _now_utc():
    return datetime.now(timezone.utc).isoformat()


def _stamp(value):
    try:
        _need(type(value) is str and len(value) <= 40, "PROOF_TIMESTAMP_INVALID")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        _need(parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0,
              "PROOF_UTC_REQUIRED")
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError) as exc:
        raise ReconciliationError("PROOF_TIMESTAMP_INVALID") from exc


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _freeze(request):
    try:
        frozen = replace(request, root=Path(request.root).resolve(),
                         share_root=Path(request.share_root).resolve(),
                         consumer_root=Path(request.consumer_root).resolve(),
                         archive_dir=Path(request.archive_dir).resolve(),
                         batch_spec=_json(_canonical(request.batch_spec)),
                         expected_claim_sha256=dict(request.expected_claim_sha256))
        hashes = [frozen.expected_batch_id, frozen.expected_batch_sha256,
                  frozen.expected_marker_sha256, frozen.expected_receipt_sha256,
                  frozen.expected_supervision_sha256, frozen.expected_local_fence_sha256,
                  *frozen.expected_claim_sha256.keys(), *frozen.expected_claim_sha256.values()]
        _need(all(type(value) is str and SHA.fullmatch(value) for value in hashes), "PIN_FORMAT")
        _need(not frozen.archive_dir.is_relative_to(frozen.root) and
              not frozen.archive_dir.is_relative_to(frozen.share_root), "ARCHIVE_INSIDE_OPERATIONAL_ROOT")
        return frozen
    except (TypeError, ValueError, AttributeError) as exc:
        raise ReconciliationError("REQUEST_INVALID") from exc


def _safe(root, relative):
    root = Path(root).resolve()
    path = root / relative
    _need(path.resolve().is_relative_to(root), "PROOF_PATH_ESCAPE")
    for part in (path, *path.parents):
        _need(not part.is_symlink() and not getattr(part, "is_junction", lambda: False)(),
              "PROOF_LINK_REJECTED")
        if part == root:
            break
    return path


def _read(path, expected, limit=65536):
    try:
        before = path.stat()
        _need(not path.is_symlink() and stat.S_ISREG(before.st_mode) and
              0 < before.st_size <= limit, "PROOF_FILE_INVALID")
        with path.open("rb") as source:
            raw = source.read(limit + 1)
        after = path.stat()
        _need((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) ==
              (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns), "PROOF_CHANGED_DURING_READ")
        _need(len(raw) <= limit and _sha(raw) == expected, "PROOF_PIN_CHANGED")
        return raw
    except OSError as exc:
        raise ReconciliationError("PROOF_FILE_UNAVAILABLE") from exc


def _fit_present(request):
    # Presence only: never open another Fit owner's marker.
    path = request.root / RUNTIME / "fit_pending.json"
    return path.exists() or path.is_symlink()


def _fingerprint(request):
    return _sha(_canonical({
        "root": str(request.root), "share_root": str(request.share_root),
        "consumer_root": str(request.consumer_root), "archive_dir": str(request.archive_dir),
        "batch_id": request.expected_batch_id, "batch_sha256": request.expected_batch_sha256,
        "marker_sha256": request.expected_marker_sha256, "receipt_sha256": request.expected_receipt_sha256,
        "supervision_sha256": request.expected_supervision_sha256,
        "local_fence_sha256": request.expected_local_fence_sha256,
        "claim_sha256": request.expected_claim_sha256,
    }))


def _validate_proof(request, marker_raw, receipt_raw, supervision_raw):
    from . import ocr_batch_candidate as batch
    from . import worker_ocr_v1 as ocr
    _need(_sha(_canonical(request.batch_spec)) == request.expected_batch_sha256, "BATCH_PIN_CHANGED")
    try:
        spec = batch.validate_batch(request.batch_spec, validate_frame=ocr.validate_spec)
    except Exception as exc:
        raise ReconciliationError("OCR_BATCH_CONTRACT_INVALID") from exc
    _need(spec["op"] == OP and spec["batch_id"] == request.expected_batch_id, "OCR_BATCH_IDENTITY")
    marker, receipt, supervision = map(_json, (marker_raw, receipt_raw, supervision_raw))
    _need(set(marker) == {"until_epoch", "job_id", "receipt_path", "reason"}, "MARKER_SCHEMA")
    _need(marker["job_id"] == request.expected_batch_id and type(marker["receipt_path"]) is str and
          type(marker["reason"]) is str, "MARKER_IDENTITY")
    receipt_path = Path(marker["receipt_path"])
    receipt_dir = _safe(request.root, RUNTIME / "receipts")
    _need(receipt_path.is_absolute() and receipt_path.resolve().parent == receipt_dir.resolve() and
          re.fullmatch(re.escape(request.expected_batch_id) + r"\.[0-9a-f]{32}\.json", receipt_path.name),
          "RECEIPT_PATH_BINDING")
    _need(type(receipt.get("attempt_id")) is str and
          receipt["attempt_id"] == receipt_path.name.split(".")[1], "RECEIPT_ATTEMPT_BINDING")
    _need(receipt.get("schema") == "a351-offload-20261201-v1" and
          receipt.get("job_id") == request.expected_batch_id and receipt.get("operation") == OP and
          receipt.get("status") == "REMOTE_EXECUTION_FAILED" and
          receipt.get("dispatch_attempted") is True and receipt.get("local_inference_performed") is False and
          receipt.get("remote_completion_unknown") is True and
          receipt.get("remote_execution_confirmed", False) is False and
          receipt.get("error_type") == marker["reason"], "DISPATCH_RECEIPT_NOT_UNCERTAIN_OCR")
    admission = receipt.get("admission")
    _need(type(admission) is dict and admission.get("policy") == "a351-offload-20261201-v1" and
          admission.get("operation") == OP and admission.get("allowed") is True and
          admission.get("reason") == "BUDGET_ADMITTED" and admission.get("is_hard_memory_limit") is False and
          type(admission.get("concurrency_limit")) is int and admission["concurrency_limit"] == 1 and
          all(type(admission.get(key)) is int and admission[key] == expected for key, expected in (
              ("reserve_bytes", 2 * GiB), ("estimated_operation_bytes", GiB),
              ("required_available_bytes", 3 * GiB))) and
          type(admission.get("available_bytes")) is int and admission["available_bytes"] >= 3 * GiB and
          _number(admission.get("heartbeat_age_seconds")) and 0 <= admission["heartbeat_age_seconds"] <= 10,
          "NATIVE_ADMISSION_NOT_PROVEN")
    fields = {"schema", "job_id", "operation", "observed_utc", "process_id", "elapsed_seconds",
              "deadline_seconds", "job_memory_bytes", "job_limits_verified", "timed_out",
              "termination_confirmed", "returncode", "stdout_bytes", "stderr_bytes"}
    _need(set(supervision) == fields and type(supervision["schema"]) is int and supervision["schema"] == 1,
          "SUPERVISION_SCHEMA")
    _need(supervision["job_id"] == request.expected_batch_id and supervision["operation"] == OP,
          "SUPERVISION_IDENTITY")
    _need(type(supervision["returncode"]) is int and supervision["returncode"] == 20 and
          supervision["termination_confirmed"] is True and supervision["job_limits_verified"] is True and
          supervision["timed_out"] is False and _number(supervision["deadline_seconds"]) and
          supervision["deadline_seconds"] == 60 and type(supervision["job_memory_bytes"]) is int and
          supervision["job_memory_bytes"] == GiB and type(supervision["process_id"]) is int and
          supervision["process_id"] > 0 and type(supervision["stdout_bytes"]) is int and
          supervision["stdout_bytes"] == 0 and type(supervision["stderr_bytes"]) is int and
          supervision["stderr_bytes"] > 0 and _number(supervision["elapsed_seconds"]) and
          0 <= supervision["elapsed_seconds"] <= 65, "TERMINATED_OCR_FAILURE_NOT_PROVEN")
    requested, dispatched, finished = (_stamp(receipt.get(key)) for key in
                                       ("requested_utc", "dispatched_utc", "finished_utc"))
    observed, batch_requested, now = (_stamp(supervision["observed_utc"]),
                                      _stamp(spec["requested_utc"]), _stamp(_now_utc()))
    _need(batch_requested - 5 <= requested <= dispatched <= finished and
          dispatched - 5 <= observed <= finished + 5 and observed >= batch_requested - 5 and
          finished <= now + 5 and _number(receipt.get("elapsed_seconds")) and
          abs(receipt["elapsed_seconds"] - (finished - requested)) <= 5 and
          receipt["elapsed_seconds"] >= supervision["elapsed_seconds"] - 5 and
          _number(marker["until_epoch"]) and marker["until_epoch"] <= now and
          abs(marker["until_epoch"] - (finished + 180)) <= 5, "PROOF_TIMELINE_INCONSISTENT")
    request_ids = [ocr.identity(item["spec"]) for item in spec["items"]]
    return {"batch_id": spec["batch_id"], "request_ids": request_ids,
            "receipt_path": str(receipt_path), "observed_utc": supervision["observed_utc"],
            "termination_confirmed": True, "child_returncode": 20}


def _fences(request, proof):
    local_path = _safe(request.consumer_root, LOCAL_LEDGER)
    local = _json(_read(local_path, request.expected_local_fence_sha256, 8 * 1024 * 1024))
    _need(type(local.get("schema")) is int and local["schema"] == 1 and
          type(local.get("entries")) is dict, "LOCAL_FENCE_SCHEMA")
    specs = [item["spec"] for item in request.batch_spec["items"]]
    stable_key = _sha(_canonical([{key: spec[key] for key in (
        "frame_id", "timestamp_ms", "language", "input_sha256", "input_bytes", "width", "height",
        "origin_x", "origin_y", "frame_width", "frame_height")} for spec in specs]))
    entry = local["entries"].get(stable_key)
    _need(type(entry) is dict and entry.get("state") in {"UNCERTAIN", "DISPATCHING"} and
          _canonical(entry.get("batch")) == _canonical(request.batch_spec), "LOCAL_OCR_FENCE_NOT_BOUND")
    ids = [request.expected_batch_id, *proof["request_ids"]]
    _need(set(request.expected_claim_sha256) == set(ids), "NATIVE_CLAIM_PINS_INCOMPLETE")
    for index, job_id in enumerate(ids):
        raw = _read(_safe(request.share_root, Path("compute_jobs") / job_id / "ocr_claim.json"),
                    request.expected_claim_sha256[job_id], 4096)
        expected = {"schema": 1, "kind": "batch", "state": "CLAIMED",
                    "batch_id": request.expected_batch_id, "request_ids": proof["request_ids"]} if index == 0 else {
                        "schema": 1, "kind": "request", "state": "CLAIMED", "batch_id": request.expected_batch_id,
                        "request_id": job_id, "frame_id": specs[index - 1]["frame_id"]}
        _need(_canonical(_json(raw)) == _canonical(expected), "NATIVE_CLAIM_NOT_BOUND")
    batch_dir = _safe(request.share_root, Path("compute_jobs") / request.expected_batch_id)
    _need(not (batch_dir / "receipt.json").exists() and not (batch_dir / "ocr_batch.json").exists(),
          "BATCH_TERMINAL_ARTIFACT_PRESENT")
    return {"local_fence_sha256": request.expected_local_fence_sha256,
            "native_claim_sha256": dict(request.expected_claim_sha256)}


def _observe(request):
    _need(not _fit_present(request), "FIT_PENDING_PRESENT")
    marker_path = _safe(request.root, RUNTIME / "remote_uncertain.json")
    marker_raw = _read(marker_path, request.expected_marker_sha256)
    # Parse a marker only after its externally supplied hash matches.
    marker = _json(marker_raw)
    path_text = marker.get("receipt_path")
    _need(type(path_text) is str, "RECEIPT_PATH_BINDING")
    receipt_path = Path(path_text)
    receipt_dir = _safe(request.root, RUNTIME / "receipts")
    _need(receipt_path.is_absolute() and receipt_path.resolve().parent == receipt_dir.resolve() and
          re.fullmatch(re.escape(request.expected_batch_id) + r"\.[0-9a-f]{32}\.json", receipt_path.name),
          "RECEIPT_PATH_BINDING")
    receipt_path = _safe(request.root, RUNTIME / "receipts" / receipt_path.name)
    receipt_raw = _read(receipt_path, request.expected_receipt_sha256)
    supervision_path = _safe(request.share_root, Path("compute_jobs") / request.expected_batch_id / "ocr_supervision.json")
    supervision_raw = _read(supervision_path, request.expected_supervision_sha256, 16384)
    proof = _validate_proof(request, marker_raw, receipt_raw, supervision_raw)
    fences = _fences(request, proof)
    _need(not _fit_present(request), "FIT_PENDING_PRESENT")
    return {"proof": proof, "fences": fences, "marker_path": marker_path,
            "marker_raw": marker_raw, "receipt_raw": receipt_raw, "supervision_raw": supervision_raw}


def _archive_location(request):
    parent = request.archive_dir.parent
    _need(parent.is_dir() and not parent.is_symlink() and not request.archive_dir.exists(),
          "ARCHIVE_DESTINATION_EXISTS_OR_INVALID")
    _need(parent.stat().st_dev == (request.root / RUNTIME / "remote_uncertain.json").stat().st_dev,
          "ARCHIVE_MUST_SHARE_VOLUME")


def _save_new(path, raw):
    with path.open("xb") as target:
        target.write(raw)
        target.flush()
        os.fsync(target.fileno())


def _rename_no_replace(source, destination):
    """Atomic same-volume move that cannot replace an existing destination."""
    if os.name == "nt":
        os.rename(source, destination)  # Windows fails if destination exists.
        return
    if sys.platform.startswith("linux"):
        library = ctypes.CDLL(None, use_errno=True)
        operation = getattr(library, "renameat2", None)
        _need(operation is not None, "ATOMIC_NOREPLACE_UNAVAILABLE")
        operation.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        operation.restype = ctypes.c_int
        if operation(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
            number = ctypes.get_errno()
            raise OSError(number, os.strerror(number), str(destination))
        return
    raise ReconciliationError("ATOMIC_NOREPLACE_UNAVAILABLE")


@contextmanager
def _native_guards(request):
    from .background_task_guard import shared_inference_lease, pipeline_activity
    from .worker_offload_policy import _single_slot
    from .ocr_worker_batch_v3 import _ledger_lock
    with shared_inference_lease(request.root) as acquired:
        _need(acquired, "INFERENCE_LEASE_BUSY")
        activity = pipeline_activity(request.root)
        _need(activity.get("known") is True and not activity.get("busy"), "PIPELINE_NOT_IDLE")
        with _single_slot(request.root / RUNTIME / "dispatch.lock") as acquired:
            _need(acquired, "NATIVE_DISPATCH_SLOT_BUSY")
            path = _safe(request.consumer_root, LOCAL_LOCK)
            _need(path.is_file() and path.stat().st_size == 1, "LOCAL_OCR_LOCK_MISSING")
            with _ledger_lock(path):
                yield


def _already_done(request):
    if not request.archive_dir.exists():
        return None
    _need(request.archive_dir.is_dir() and not request.archive_dir.is_symlink(), "ARCHIVE_DESTINATION_EXISTS_OR_INVALID")
    result_path = request.archive_dir / "RECONCILIATION_RESULT.json"
    try:
        _need(result_path.is_file() and not result_path.is_symlink() and
              result_path.stat().st_size <= 65536, "ARCHIVE_INCOMPLETE_REQUIRES_REVIEW")
        result = _json(result_path.read_bytes())
        _need(result.get("schema") == SCHEMA and result.get("request_fingerprint") == _fingerprint(request) and
              result.get("marker_sha256") == request.expected_marker_sha256 and
              result.get("archived_marker_path") == str(request.archive_dir / "remote_uncertain.json") and
              result.get("archived") is True, "ARCHIVE_RECEIPT_NOT_BOUND")
        marker = _read(request.archive_dir / "remote_uncertain.json", request.expected_marker_sha256)
        receipt = _read(request.archive_dir / "dispatch_receipt.json", request.expected_receipt_sha256)
        supervision = _read(request.archive_dir / "ocr_supervision.json", request.expected_supervision_sha256, 16384)
        _validate_proof(request, marker, receipt, supervision)
    except OSError as exc:
        raise ReconciliationError("ARCHIVE_INCOMPLETE_REQUIRES_REVIEW") from exc
    return {**result, "status": "already_reconciled", "prior_status": result.get("status"), "idempotent": True,
            "current_global_marker_present": (request.root / RUNTIME / "remote_uncertain.json").exists(),
            "fit_pending_present_after": _fit_present(request), "current_fences_revalidated": False,
            "ocr_replay_authorized": False, "global_fit_readiness_claimed": False}


def plan_reconciliation(request: ReconciliationRequest) -> dict:
    """Read and validate pinned public proofs; creates no files or locks."""
    request = _freeze(request)
    previous = _already_done(request)
    if previous is not None:
        return previous
    observation = _observe(request)
    _archive_location(request)
    return {"schema": SCHEMA, "status": "ready_for_explicit_reconciliation", "observed_utc": _now_utc(),
            "request_fingerprint": _fingerprint(request), "proof": observation["proof"],
            "fences": observation["fences"], "marker_sha256": request.expected_marker_sha256,
            "receipt_sha256": request.expected_receipt_sha256,
            "supervision_sha256": request.expected_supervision_sha256,
            "archived_marker_path": str(request.archive_dir / "remote_uncertain.json"),
            "ocr_replay_authorized": False, "global_fit_readiness_claimed": False}


def reconcile_terminated_ocr_failure(request: ReconciliationRequest) -> dict:
    """Opt-in archive of one proved-terminated OCR cooldown; never retries OCR."""
    request = _freeze(request)
    previous = _already_done(request)
    if previous is not None:
        return previous
    _observe(request)
    _archive_location(request)
    with _native_guards(request):
        # Revalidate all identities and bytes after acquiring the real native locks.
        observation = _observe(request)
        _archive_location(request)
        request.archive_dir.mkdir(exist_ok=False)
        intent = {"schema": SCHEMA, "request_fingerprint": _fingerprint(request),
                  "created_utc": _now_utc(), "batch_id": request.expected_batch_id,
                  "marker_sha256": request.expected_marker_sha256, "ocr_replay_authorized": False}
        _save_new(request.archive_dir / "INTENT.json", _canonical(intent) + b"\n")
        _save_new(request.archive_dir / "dispatch_receipt.json", observation["receipt_raw"])
        _save_new(request.archive_dir / "ocr_supervision.json", observation["supervision_raw"])
        # Last check is still under the native slot and local OCR ledger lock.
        final = _observe(request)
        _need(final["marker_raw"] == observation["marker_raw"], "MARKER_CHANGED_BEFORE_ARCHIVE")
        archived = request.archive_dir / "remote_uncertain.json"
        try:
            _rename_no_replace(final["marker_path"], archived)
        except OSError as exc:
            code = "ARCHIVE_DESTINATION_EXISTS" if exc.errno in (errno.EEXIST, errno.ENOTEMPTY) else "ARCHIVE_MOVE_FAILED"
            raise ReconciliationError(code) from exc
        result = {"schema": SCHEMA, "request_fingerprint": _fingerprint(request),
                  "status": "reconciled_terminated_ocr_failure", "finished_utc": _now_utc(),
                  "batch_id": request.expected_batch_id, "archived": True,
                  "archived_marker_path": str(archived), "marker_sha256": request.expected_marker_sha256,
                  "receipt_sha256": request.expected_receipt_sha256,
                  "supervision_sha256": request.expected_supervision_sha256,
                  "fences": observation["fences"], "both_fences_untouched": False,
                  "native_global_ledger_read_or_written": False, "fit_pending_modified": False,
                  "concurrency_boundary": "native cooperative writers serialized by their existing locks",
                  "ocr_replay_authorized": False, "global_fit_readiness_claimed": False}
        try:
            _read(archived, request.expected_marker_sha256)
            _need(_fences(request, final["proof"]) == observation["fences"], "FENCE_CHANGED_AFTER_ARCHIVE")
            result["both_fences_untouched"] = True
            result["fit_pending_present_after"] = _fit_present(request)
            result["current_global_marker_present"] = (request.root / RUNTIME / "remote_uncertain.json").exists()
            if result["current_global_marker_present"]:
                result["status"] = "reconciled_with_concurrent_state_change"
            elif result["fit_pending_present_after"]:
                result["status"] = "reconciled_but_fit_pending_present"
        except Exception as exc:
            result.update(status="reconciled_with_concurrent_state_change",
                          review_reason=str(exc) if isinstance(exc, ReconciliationError) else type(exc).__name__)
        # A crash after the move leaves the archive/intent for explicit review;
        # no automatic restoration may overwrite a newer global marker.
        _save_new(request.archive_dir / "RECONCILIATION_RESULT.json", _canonical(result) + b"\n")
        return result
