"""Admission and receipts for the existing, CPU-only A351 contract.

These are conservative preflight estimates, not an OS memory quota.  The
worker's own resource gate, package validation and execution lock still apply.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid

MiB = 1024 ** 2
GiB = 1024 ** 3
RESERVE_BYTES = 2 * GiB
POLICY_VERSION = "a351-offload-20261201-v1"
# Covers the pinned CPU-only Qwen 0.5B worker route plus runtime overhead.
ESTIMATED_BYTES = {
    "hash": 256 * MiB, "storage": 256 * MiB, "download": 256 * MiB,
    # Fixed text ops materialize Python string/list copies from up to 64 MiB.
    "python": 2560 * MiB, "preprocess": 2560 * MiB, "ffmpeg": GiB,
    "dubbing_fit_v1": GiB, "tts_health": 256 * MiB, "tts_local": GiB,
    "audio_batch": 2 * GiB, "ollama": 3584 * MiB,
    "rapidocr_cpu_v1": GiB, "rapidocr_cpu_batch_v1": GiB,
}
OLLAMA_PACKAGE_SHA256 = "8f9dd738f3b818bd97bb0b577abbd60bb005a1a4415b9c920da721f83f9b4c11"
OLLAMA_MODELS = frozenset({"qwen2.5:0.5b-instruct", "qwen3.5:2b"})
# Only the exact, verified streaming executor may use the smaller text estimate.
# 64 MiB supervised fixtures: observed process peak <= 68.547 MiB.
# Keep substantial headroom, the existing 2 GiB reserve, and the single slot.
STREAM_TEXT_V4_SHA256 = "46a9e7573265e44489c0bdd5f24ebd7be422bb624a1af2abaa1da25b181a6cb5"
STREAM_TEXT_V4_ESTIMATED_BYTES = 512 * MiB
HEARTBEAT_MAX_AGE = 10.0
# Reduce repeated process probes during speech batches. Admission still adds the
# cached result age and refuses once the same 10-second heartbeat bound is met.
TTS_HEALTH_RESULT_TTL_SECONDS = 7.5
_LOCAL_SLOT = threading.Lock()
_TTS_HEALTH_REFRESH_INTERVAL_SECONDS = 2.0
_TTS_HEALTH_REFRESH_LOCK = threading.Lock()
_TTS_HEALTH_REFRESH_AT: dict[str, float] = {}


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_dispatch_fence(path: Path) -> bytes | None:
    # Missing is the only state in which a new dispatch may be considered.
    # Corrupt, unreadable, or oversized markers require reconciliation.
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
    except FileNotFoundError:
        return None
    if len(raw) > 4096:
        raise ValueError("DISPATCH_FENCE_OVERSIZED")
    value = _unique_json(raw)
    if not isinstance(value, dict) or value.get("schema") != "a351-dispatch-fence-v1":
        raise ValueError("DISPATCH_FENCE_INVALID")
    for key, size in (("attempt_id", 32), ("job_id", 64)):
        item = value.get(key)
        if not isinstance(item, str) or len(item) != size or any(c not in "0123456789abcdef" for c in item):
            raise ValueError("DISPATCH_FENCE_ID_INVALID")
    if value.get("operation") not in ESTIMATED_BYTES:
        raise ValueError("DISPATCH_FENCE_OPERATION_INVALID")
    return raw


def _create_dispatch_fence(path: Path, receipt: dict[str, Any]) -> bytes:
    raw = json.dumps({
        "schema": "a351-dispatch-fence-v1",
        "attempt_id": receipt["attempt_id"], "job_id": receipt["job_id"],
        "operation": receipt["operation"], "created_utc": _utc(),
    }, sort_keys=True, ensure_ascii=True).encode("ascii")
    # Exclusive creation under the same dispatch slot. A partial write
    # deliberately remains a blocker, not permission to dispatch again.
    with path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return raw


def _unique_json(raw: bytes) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def constant(value):
        raise ValueError("NONFINITE_JSON")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _read_terminal_ack(runtime: Path, pending: bytes) -> tuple[Path, bytes] | None:
    """Recover only our own durable local ACK, not a remote status assertion.

    Trust boundary: the protected principal runtime directory and its existing
    verifier. No timeout, arbitrary path, external receipt, or synthetic
    success is accepted. Unresolved remote work remains fenced.
    """
    fence = _unique_json(pending)
    if set(fence) != {"schema", "attempt_id", "job_id", "operation", "created_utc"}:
        return None
    path = runtime / "receipts" / (fence["job_id"] + "." + fence["attempt_id"] + ".json")
    try:
        with path.open("rb") as stream:
            raw = stream.read(65537)
    except FileNotFoundError:
        return None
    if len(raw) > 65536:
        return None
    value = _unique_json(raw)
    if not isinstance(value, dict):
        return None
    if not (
        value.get("schema") == POLICY_VERSION
        and all(value.get(k) == fence[k] for k in ("job_id", "attempt_id", "operation"))
        and value.get("status") == "ACK_COMPLETE"
        and value.get("eligible") is True
        and value.get("dispatch_attempted") is True
        and value.get("local_inference_performed") is False
        and value.get("remote_execution_confirmed") is True
        and value.get("execution_location") == "remote"
        and value.get("remote_completion_unknown") in (None, False)
    ):
        return None
    admission = value.get("admission")
    result = value.get("remote_receipt")
    if not isinstance(admission, dict) or not isinstance(result, dict):
        return None
    if not (
        admission.get("allowed") is True
        and admission.get("operation") == fence["operation"]
        and result.get("ok") is True
        and result.get("job_id") == fence["job_id"]
        and result.get("op") == fence["operation"]
        and result.get("node") == "NF-WORKER01"
        and result.get("paid") is False
        and result.get("gpu") is False
    ):
        return None
    try:
        created = datetime.fromisoformat(fence["created_utc"])
        dispatched = datetime.fromisoformat(value["dispatched_utc"])
        finished = datetime.fromisoformat(value["finished_utc"])
        if any(t.tzinfo is None for t in (created, dispatched, finished)) or not created <= dispatched <= finished:
            return None
    except (ValueError, TypeError, KeyError):
        return None
    return path, raw


@contextmanager
def _single_slot(path: Path):
    """One caller per principal process and root, with no queue of model loads."""
    if not _LOCAL_SLOT.acquire(blocking=False):
        yield False
        return
    handle = None
    locked = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+b")
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            pass
        yield locked
    finally:
        try:
            if handle is not None:
                try:
                    if locked:
                        handle.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                finally:
                    handle.close()
        finally:
            _LOCAL_SLOT.release()


def _claim_tts_health_refresh(root_key: str, now: float) -> bool:
    """Rate-limit optional read-only heartbeat refreshes for the worker route."""
    with _TTS_HEALTH_REFRESH_LOCK:
        previous = _TTS_HEALTH_REFRESH_AT.get(root_key)
        if previous is not None and now - previous < _TTS_HEALTH_REFRESH_INTERVAL_SECONDS:
            return False
        _TTS_HEALTH_REFRESH_AT[root_key] = now
        if len(_TTS_HEALTH_REFRESH_AT) > 32:
            oldest = sorted(_TTS_HEALTH_REFRESH_AT, key=_TTS_HEALTH_REFRESH_AT.get)
            for stale_key in oldest[:-32]:
                _TTS_HEALTH_REFRESH_AT.pop(stale_key, None)
        return True


def _prefetch_tts_health(adapter: Any) -> None:
    """Refresh read-only resource proof while the current TTS request runs."""
    try:
        root_key = str(Path(adapter.root).resolve()).casefold()
        passive_status = adapter.passive_status
    except Exception:
        return
    if not callable(passive_status) or not _claim_tts_health_refresh(root_key, time.monotonic()):
        return

    def refresh() -> None:
        try:
            passive_status(wait_timeout=4.0, result_ttl=0.0)
        except Exception:
            # The next dispatch still performs its normal bounded preflight.
            return

    try:
        threading.Thread(
            target=refresh, name="nf-worker-tts-health-prefetch", daemon=True,
        ).start()
    except Exception:
        with _TTS_HEALTH_REFRESH_LOCK:
            _TTS_HEALTH_REFRESH_AT.pop(root_key, None)


def resource_admission(spec: dict[str, Any], health: dict[str, Any], *, probe_seconds: float = 0.0,
                       direct_probe_started_monotonic: float | None = None) -> dict[str, Any]:
    op = str(spec.get("op") or "")
    budget = ESTIMATED_BYTES.get(op)
    package = dict(health.get("executor_package") or {})
    if (
        op in {"python", "preprocess"}
        and package.get("package_ready") is True
        and package.get("installed_matches_package") is True
        and package.get("installation_evidence_success") is True
        and str(package.get("installed_executor_sha256") or "").lower() == STREAM_TEXT_V4_SHA256
        and str(package.get("expected_executor_sha256") or "").lower() == STREAM_TEXT_V4_SHA256
    ):
        budget = STREAM_TEXT_V4_ESTIMATED_BYTES
    base = {
        "policy": POLICY_VERSION, "operation": op, "reserve_bytes": RESERVE_BYTES,
        "estimated_operation_bytes": budget, "concurrency_limit": 1,
        "is_hard_memory_limit": False,
    }
    if budget is None:
        return {**base, "allowed": False, "reason": "UNBUDGETED_OPERATION"}
    if not package.get("installed_matches_package"):
        return {**base, "allowed": False, "reason": "A351_PACKAGE_NOT_VERIFIED"}
    if op == "ollama" and str(package.get("installed_executor_sha256") or "").lower() != OLLAMA_PACKAGE_SHA256:
        return {**base, "allowed": False, "reason": "OLLAMA_PACKAGE_BUDGET_UNVERIFIED"}
    memory = dict(health.get("memory") or {})
    try:
        # A concurrent caller can join an already-running health process.
        # Account for the complete probe, not just this caller's shorter wait.
        full_probe = float(health.get("health_probe_seconds", 0.0))
        result_age = float(health.get("health_probe_result_age_seconds", 0.0))
        if not all(math.isfinite(value) and value >= 0 for value in (full_probe, result_age)):
            raise ValueError("invalid probe age")
        age = float(health["heartbeat_age_seconds"]) + max(0.0, float(probe_seconds), full_probe + result_age)
        # Only a synchronous direct probe, explicitly identified by our caller,
        # may use the local monotonic observation. Cached/child results keep
        # the previous conservative computation. Legacy snapshots are unchanged.
        sample_keys = ("heartbeat_sample_monotonic", "heartbeat_sample_age_seconds")
        if direct_probe_started_monotonic is not None and any(k in health for k in sample_keys):
            started = direct_probe_started_monotonic
            observed = health.get(sample_keys[0])
            measured = health.get(sample_keys[1])
            now = time.monotonic()
            if (any(type(v) not in (float, int) or not math.isfinite(v) or v < 0
                    for v in (started, observed, measured, now))
                    or not started <= observed <= now
                    or full_probe != 0 or result_age != 0
                    or round(measured, 1) != health.get("heartbeat_age_seconds")):
                raise ValueError("invalid direct heartbeat observation")
            age = measured + (now - observed)
        if "available_bytes" in memory:
            available = float(memory["available_bytes"])
        else:
            # Heartbeat GiB values are rounded to two decimals. Deduct a margin.
            available = float(memory["available_gb"]) * GiB - 8 * MiB
        if not math.isfinite(age) or age < 0 or not math.isfinite(available) or available < 0:
            raise ValueError("invalid resource values")
    except (KeyError, TypeError, ValueError, OverflowError):
        return {**base, "allowed": False, "reason": "WORKER_RESOURCE_STATE_MISSING"}
    base.update(available_bytes=int(available), heartbeat_age_seconds=round(age, 3),
                required_available_bytes=budget + RESERVE_BYTES)
    if age > HEARTBEAT_MAX_AGE:
        return {**base, "allowed": False, "reason": "WORKER_RESOURCE_STATE_STALE"}
    if available < budget + RESERVE_BYTES:
        return {**base, "allowed": False, "reason": "WORKER_RAM_BUDGET_EXCEEDED"}
    return {**base, "allowed": True, "reason": "BUDGET_ADMITTED"}


def _receipt_result(result: dict[str, Any]) -> dict[str, Any]:
    fields = ("ok", "node", "op", "job_id", "paid", "gpu", "model", "eval_count",
              "output", "sha256", "bytes", "reused", "characters", "words", "lines",
              "supervised_child_seconds")
    return {key: result[key] for key in fields if key in result}


def execute_guarded(
    adapter: Any, spec: dict[str, Any], *, allow_local_fallback: bool = False,
    artifact_destination: Path | None = None,
) -> dict[str, Any]:
    """Dispatch exactly once; never performs local inference as a fallback."""
    from .distributed_worker_executor_a351 import identity

    start = time.monotonic()
    job_id = identity(spec)
    runtime = Path(adapter.root) / "data" / "runtime" / "worker_offload"
    attempt_id = uuid.uuid4().hex
    receipt_path = runtime / "receipts" / (job_id + "." + attempt_id + ".json")
    receipt = {
        "schema": POLICY_VERSION, "attempt_id": attempt_id, "job_id": job_id,
        "operation": spec["op"], "requested_utc": _utc(), "pid": os.getpid(),
        "dispatch_attempted": False, "local_inference_performed": False,
    }
    # Store identities and outcomes, never prompts, credentials or input content.
    try:
        _atomic_json(receipt_path, {**receipt, "status": "PREFLIGHT"})
    except OSError as exc:
        return {"status": "WORKER_AUDIT_UNAVAILABLE", "eligible": False,
                "error_type": type(exc).__name__, "local_fallback_allowed": False}

    def finish(response: dict[str, Any]) -> dict[str, Any]:
        safe = {key: response[key] for key in (
            "status", "eligible", "reasons", "admission", "execution_location",
            "dispatch_attempted", "remote_execution_confirmed", "remote_work_started", "worker_response_correlated",
            "model_used", "fallback_used", "retry_after_seconds", "remote_completion_unknown",
            "error_type", "error_code",
        ) if key in response}
        if isinstance(response.get("result"), dict):
            safe["remote_receipt"] = _receipt_result(response["result"])
        receipt.update(safe)
        receipt.update(finished_utc=_utc(), elapsed_seconds=round(time.monotonic() - start, 3))
        response["job_id"] = job_id
        response["receipt_path"] = str(receipt_path)
        try:
            _atomic_json(receipt_path, receipt)
        except OSError as exc:
            # Do not report a clean completed job whose final audit was lost.
            response.update(status="WORKER_RECEIPT_FINALIZATION_FAILED",
                            error_type=type(exc).__name__, local_fallback_allowed=False)
        return response

    try:
        with _single_slot(runtime / "dispatch.lock") as acquired:
            if not acquired:
                return finish({"status": "WORKER_BUSY", "eligible": False,
                               "reasons": ["WORKER_CONCURRENCY_LIMIT_1"], "local_fallback_allowed": False})
            fence = runtime / "remote_dispatch.pending.json"
            try:
                pending = _read_dispatch_fence(fence)
            except (OSError, ValueError, TypeError, RecursionError):
                return finish({"status": "WORKER_RECOVERY_REQUIRED", "eligible": False,
                               "reasons": ["DISPATCH_FENCE_INVALID_OR_UNREADABLE"],
                               "remote_completion_unknown": True, "local_fallback_allowed": False})
            if pending is not None:
                # A local verified terminal ACK can close the previous slot.
                # Do not automatically retry the same content-addressed job:
                # the consumer may not yet have received its result.
                try:
                    confirmed = _read_terminal_ack(runtime, pending)
                    previous = _unique_json(pending)
                    if confirmed is not None and previous["job_id"] != job_id:
                        previous_path, previous_raw = confirmed
                        receipt["recovered_previous_attempt_id"] = previous["attempt_id"]
                        receipt["recovered_previous_job_id"] = previous["job_id"]
                        # Record the recovery before removing the exact fence.
                        _atomic_json(receipt_path, {**receipt, "status": "PREFLIGHT"})
                        if _read_dispatch_fence(fence) != pending or _read_terminal_ack(runtime, pending) != (previous_path, previous_raw):
                            raise ValueError("DISPATCH_RECOVERY_STATE_CHANGED")
                        fence.unlink()
                    else:
                        return finish({"status": "REMOTE_COMPLETION_UNCONFIRMED", "eligible": False,
                                       "reasons": ["PREVIOUS_TERMINAL_ACK_AVAILABLE" if confirmed is not None
                                                   else "DISPATCH_FENCE_RECONCILIATION_REQUIRED"],
                                       "remote_completion_unknown": True, "local_fallback_allowed": False})
                except (OSError, ValueError, TypeError, RecursionError):
                    return finish({"status": "WORKER_RECOVERY_REQUIRED", "eligible": False,
                                   "reasons": ["DISPATCH_TERMINAL_RECOVERY_FAILED"],
                                   "remote_completion_unknown": True, "local_fallback_allowed": False})
            cooldown = runtime / "remote_uncertain.json"
            if cooldown.is_file():
                try:
                    until = float(json.loads(cooldown.read_text(encoding="utf-8"))["until_epoch"])
                    if not math.isfinite(until) or until < 0:
                        raise ValueError("invalid cooldown timestamp")
                except (ValueError, KeyError, TypeError, OSError):
                    return finish({"status": "WORKER_RECOVERY_REQUIRED", "eligible": False,
                                   "reasons": ["REMOTE_UNCERTAINTY_STATE_INVALID"], "local_fallback_allowed": False})
                remaining = until - time.time()
                if remaining > 0:
                    return finish({"status": "REMOTE_COMPLETION_UNCONFIRMED", "eligible": False,
                                   "remote_completion_unknown": True, "retry_after_seconds": math.ceil(remaining),
                                   "local_fallback_allowed": False})
            probe_started = time.monotonic()
            # TTS uses the fresh read-only heartbeat here; the fixed A351 SSH
            # command and worker-side resource gate still verify the live host.
            health = (
                adapter.passive_status(wait_timeout=4.0, result_ttl=TTS_HEALTH_RESULT_TTL_SECONDS)
                if spec.get("op") in {"tts_health", "tts_local"}
                else adapter.status()
            )
            probe_seconds = time.monotonic() - probe_started
            if not health.get("eligible"):
                return finish({"status": "WORKER_UNAVAILABLE", "eligible": False,
                               "reasons": list(health.get("reasons") or ["A351_NOT_READY"]),
                               "dispatch_attempted": False,
                               "remote_execution_confirmed": False,
                               "remote_work_started": False,
                               "remote_completion_unknown": False,
                               "local_fallback_allowed": bool(allow_local_fallback)})
            admission = resource_admission(
                spec, health, probe_seconds=probe_seconds,
                direct_probe_started_monotonic=(None if spec.get("op") in {"tts_health", "tts_local"} else probe_started),
            )
            receipt["admission"] = admission
            if not admission["allowed"]:
                return finish({"status": "WORKER_ADMISSION_REFUSED", "eligible": False,
                               "reasons": [admission["reason"]], "admission": admission,
                               "local_fallback_allowed": bool(allow_local_fallback)})
            # Persist the fence before any call capable of starting remote work.
            try:
                token = _create_dispatch_fence(fence, receipt)
            except (OSError, ValueError):
                return finish({"status": "WORKER_RECOVERY_REQUIRED", "eligible": False,
                               "reasons": ["DISPATCH_FENCE_WRITE_FAILED"],
                               "dispatch_attempted": False, "local_fallback_allowed": False})
            receipt.update(status="DISPATCHING", dispatch_attempted=True, dispatched_utc=_utc())
            _atomic_json(receipt_path, receipt)

            def finish_confirmed(response: dict[str, Any]) -> dict[str, Any]:
                # A verified terminal result (or correlated pre-execution
                # refusal) must be recorded successfully before clearing.
                expected_status = response["status"]
                result = finish(response)
                if result.get("status") != expected_status:
                    return result
                try:
                    if _read_dispatch_fence(fence) != token:
                        raise ValueError("DISPATCH_FENCE_CHANGED")
                    fence.unlink()
                except (OSError, ValueError, TypeError) as exc:
                    result.update(status="WORKER_RECOVERY_REQUIRED",
                                  error_type=type(exc).__name__,
                                  error_code="DISPATCH_FENCE_CLEAR_FAILED",
                                  local_fallback_allowed=False)
                    return finish(result)
                return result

            if spec.get("op") == "tts_local":
                _prefetch_tts_health(adapter)
            try:
                remote = adapter._remote(spec)
            except Exception as exc:
                # Only the exact, request-correlated worker gate response proves
                # that TTS inference did not start. All transport and other
                # worker failures retain the conservative uncertainty cooldown.
                from .distributed_worker_adapter_a351 import RemotePreExecutionRejection
                if (
                    isinstance(exc, RemotePreExecutionRejection)
                    and spec.get("op") in {"tts_health", "tts_local"}
                    and exc.operation == spec.get("op")
                    and exc.error_code == "WORKER_RESOURCE_GATE"
                    and exc.expected_job_id == job_id
                    and len(exc.request_id) == 32
                    and all(char in "0123456789abcdef" for char in exc.request_id)
                ):
                    return finish_confirmed({
                        "status": "REMOTE_REJECTED_BEFORE_EXECUTION", "eligible": True,
                        "admission": admission, "remote_completion_unknown": False,
                        "remote_execution_confirmed": False, "remote_work_started": False,
                        "worker_response_correlated": True,
                        "error_type": type(exc).__name__, "error_code": exc.error_code,
                        "local_fallback_allowed": False,
                    })
                # SSH failure does not prove that the remote model stopped.
                raw_code = str(exc).strip()
                code = raw_code.split(":", 1)[0].strip()
                if code == "REMOTE_TTS_OPERATION_FAILED" and ":" in raw_code:
                    code = raw_code.split(":", 1)[1].split(":", 1)[0].strip()
                if not (
                    3 <= len(code) <= 80
                    and code.isascii()
                    and code.isupper()
                    and code[0].isalpha()
                    and code.replace("_", "").isalnum()
                ):
                    code = ""
                _atomic_json(cooldown, {
                    "until_epoch": time.time() + 180, "job_id": job_id,
                    "receipt_path": str(receipt_path),
                    "reason": code or type(exc).__name__,
                })
                response = {
                    "status": "REMOTE_EXECUTION_FAILED", "eligible": True,
                    "admission": admission, "remote_completion_unknown": True,
                    "error_type": type(exc).__name__, "retry_after_seconds": 180,
                    "local_fallback_allowed": False,
                }
                if code:
                    response["error_code"] = code
                return finish(response)
            try:
                result = (
                    adapter._verify(spec, remote)
                    if artifact_destination is None
                    else adapter._verify(spec, remote, artifact_destination=artifact_destination)
                )
            except Exception as exc:
                # A returned but unverifiable artifact is not authority to
                # dispatch the same job again or run local inference.
                _atomic_json(cooldown, {
                    "until_epoch": time.time() + 180, "job_id": job_id,
                    "receipt_path": str(receipt_path),
                    "reason": "REMOTE_RESULT_UNVERIFIED",
                })
                return finish({
                    "status": "REMOTE_EXECUTION_FAILED", "eligible": True,
                    "admission": admission, "remote_completion_unknown": True,
                    "error_type": type(exc).__name__,
                    "error_code": "REMOTE_RESULT_UNVERIFIED",
                    "retry_after_seconds": 180,
                    "local_fallback_allowed": False,
                })
            model = str(result.get("model") or "")
            if spec["op"] == "ollama" and model not in OLLAMA_MODELS:
                return finish_confirmed({"status": "REMOTE_MODEL_CONTRACT_FAILED", "eligible": True,
                               "admission": admission, "result": result,
                               "remote_execution_confirmed": True, "model_used": model,
                               "local_fallback_allowed": False})
            return finish_confirmed({"status": "ACK_COMPLETE", "eligible": True, "result": result,
                           "admission": admission, "execution_location": "remote",
                           "remote_execution_confirmed": True, "model_used": model or None,
                           "fallback_used": bool(spec["op"] == "ollama" and model != "qwen2.5:0.5b-instruct"),
                           "local_fallback_allowed": False})
    except Exception as exc:
        response = {"status": "WORKER_OFFLOAD_FAILED", "eligible": False,
                    "error_type": type(exc).__name__,
                    "remote_completion_unknown": bool(receipt["dispatch_attempted"]),
                    "local_fallback_allowed": False}
        code = str(exc).split(":", 1)[0].strip()
        if (
            3 <= len(code) <= 80
            and code.isascii()
            and code.isupper()
            and code[0].isalpha()
            and code.replace("_", "").isalnum()
        ):
            response["error_code"] = code
        return finish(response)
