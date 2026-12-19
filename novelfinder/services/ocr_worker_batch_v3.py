"""Production A351 client bridge for the reviewed OCR batch candidate.

This module is deliberately opt-in through run_ocr(use_paddle=True). It persists
an uncertainty fence before dispatch and never retries or falls back locally
after a request may have reached NF-WORKER01.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import uuid

from . import ocr_batch_candidate as batch
from . import worker_ocr_v1 as ocr

GiB = 1024 ** 3
MiB = 1024 ** 2
MAX_LEDGER_BYTES = 8 * MiB
MAX_LEDGER_ENTRIES = 512
DEPLOYMENT_REL = "agent/a351/OCR_DEPLOYMENT.json"
LEDGER_REL = Path("data/runtime/ocr_worker_batch_v3/ledger.json")
LOCK_REL = Path("data/runtime/ocr_worker_batch_v3/dispatch.lock")

logger = logging.getLogger(__name__)


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _canonical(value)
    if len(raw) > MAX_LEDGER_BYTES:
        raise RuntimeError("OCR_LOCAL_LEDGER_LIMIT")
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _ledger_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise batch.BatchDeferred("OCR_LOCAL_DISPATCH_BUSY") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _load_ledger(path: Path) -> dict:
    if not path.exists():
        return {"schema": 1, "entries": {}}
    if path.is_symlink() or path.stat().st_size > MAX_LEDGER_BYTES:
        raise batch.BatchDeferred("OCR_LOCAL_LEDGER_INVALID")
    try:
        value = batch.strict_json(path.read_bytes())
    except Exception as exc:
        raise batch.BatchDeferred("OCR_LOCAL_LEDGER_INVALID") from exc
    if type(value) is not dict or value.get("schema") != 1 or type(value.get("entries")) is not dict:
        raise batch.BatchDeferred("OCR_LOCAL_LEDGER_SCHEMA")
    return value


def _save_entry(path: Path, ledger: dict, key: str, value: dict) -> None:
    ledger["entries"][key] = value
    # Remove only acknowledged cache entries. DISPATCHING/UNCERTAIN entries
    # are never evicted because they prevent a duplicate remote execution.
    while (len(ledger["entries"]) > MAX_LEDGER_ENTRIES or
           len(_canonical(ledger)) > MAX_LEDGER_BYTES):
        acknowledged = [
            (entry.get("updated_utc", ""), entry_key)
            for entry_key, entry in ledger["entries"].items()
            if entry_key != key and entry.get("state") == "ACK_COMPLETE"
        ]
        if not acknowledged:
            raise RuntimeError("OCR_LOCAL_LEDGER_CAPACITY")
        _, oldest = min(acknowledged)
        del ledger["entries"][oldest]
    _atomic_json(path, ledger)


def _read_shared_file(share: Path, relative: str, max_bytes: int) -> bytes:
    path = ocr._safe_path(share, relative)
    if not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError("OCR_SHARED_FILE_LIMIT")
    with path.open("rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("OCR_SHARED_FILE_LIMIT")
    return raw


def _deployment(adapter):
    try:
        raw = _read_shared_file(Path(adapter.share), DEPLOYMENT_REL, 64 * 1024)
        value = batch.strict_json(raw)
    except Exception:
        return None
    if (type(value) is not dict or value.get("schema") != 1 or value.get("active") is not True or
            value.get("operation") != "rapidocr_cpu_v1" or
            value.get("batch_operation") != batch.OP):
        return None
    executor_hash = str(value.get("executor_sha256") or "").lower()
    bundle_hash = str(value.get("bundle_sha256") or "").lower()
    if (len(executor_hash) != 64 or set(executor_hash) - set("0123456789abcdef") or
            len(bundle_hash) != 64 or set(bundle_hash) - set("0123456789abcdef")):
        return None
    return {**value, "executor_sha256": executor_hash, "bundle_sha256": bundle_hash}


def _preflight(adapter, deployment) -> bool:
    try:
        health = adapter.status()
        package = dict(health.get("executor_package") or {})
        age = health.get("heartbeat_age_seconds")
        memory = dict(health.get("memory") or {})
        if health.get("eligible") is not True:
            return False
        if package.get("installed_matches_package") is not True:
            return False
        if str(package.get("installed_executor_sha256") or "").lower() != deployment["executor_sha256"]:
            return False
        if not isinstance(age, (int, float)) or isinstance(age, bool) or not 0 <= age <= 10:
            return False
        if type(memory.get("available_bytes")) is int:
            available = memory["available_bytes"]
        else:
            available = int(float(memory.get("available_gb", 0)) * GiB) - 8 * MiB
        return available >= 3 * GiB
    except Exception:
        return False


def _stable_key(specs: list[dict]) -> str:
    # Intentionally excludes requested_utc and model version. An uncertain
    # frame set stays fenced even if a caller retries later or the bundle changes.
    return _digest([
        {key: spec[key] for key in (
            "frame_id", "timestamp_ms", "language", "input_sha256", "input_bytes",
            "width", "height", "origin_x", "origin_y", "frame_width", "frame_height",
        )}
        for spec in specs
    ])


def _frame_fence_key(spec: dict) -> str:
    # frame_id contains the caller's ordinal. A different partition or order
    # must not let the same input escape a previous uncertain execution.
    return _digest({key: spec[key] for key in (
        "timestamp_ms", "language", "input_sha256", "input_bytes", "width", "height",
        "origin_x", "origin_y", "frame_width", "frame_height",
    )})


def _check_pending(ledger: dict, frames, language: str, *, prepared_specs=None) -> None:
    pending = set()
    try:
        for entry in ledger["entries"].values():
            if type(entry) is not dict or entry.get("state") not in {
                "PREPARED", "NOT_DISPATCHED", "DISPATCHING", "UNCERTAIN", "ACK_COMPLETE",
            }:
                raise ValueError("OCR_LOCAL_LEDGER_ENTRY")
            if entry["state"] not in {"DISPATCHING", "UNCERTAIN"}:
                continue
            old_batch = batch.validate_batch(entry["batch"], validate_frame=ocr.validate_spec)
            pending.update(_frame_fence_key(item["spec"]) for item in old_batch["items"]
                           if item["spec"]["language"] == language)
        if not pending:
            return
        if prepared_specs is not None:
            if any(_frame_fence_key(spec) in pending for spec in prepared_specs):
                raise batch.BatchDeferred("OCR_PRIOR_REMOTE_OUTCOME_UNCERTAIN")
            return
        for frame in frames:
            raw = ocr.png_from_input(frame.image_path)
            width, height = ocr.png_shape(raw)
            key = _frame_fence_key(dict(
                timestamp_ms=int(round(float(frame.timestamp_seconds) * 1000)),
                language=language, input_sha256=ocr.sha256(raw), input_bytes=len(raw),
                width=width, height=height, origin_x=0, origin_y=0,
                frame_width=width, frame_height=height,
            ))
            if key in pending:
                raise batch.BatchDeferred("OCR_PRIOR_REMOTE_OUTCOME_UNCERTAIN")
    except batch.BatchDeferred:
        raise
    except Exception as exc:
        # Failure to establish that these inputs are disjoint is not evidence
        # that a previous dispatch did not run.
        raise batch.BatchDeferred("OCR_PRIOR_REMOTE_OUTCOME_UNCERTAIN") from exc


def _pack_batches(prepared, public_validate):
    result, part, batch_spec = [], [], None
    for row in prepared:
        if len(part) == batch.MAX_FRAMES:
            result.append((batch_spec, part))
            part = []
        try:
            candidate = batch.make_batch([item[0] for item in [*part, row]],
                                         validate_frame=ocr.validate_spec)
        except ValueError as exc:
            if not part or str(exc) != "BATCH_SERIALIZED_LIMIT":
                raise
            result.append((batch_spec, part))
            part = []
            candidate = batch.make_batch([row[0]], validate_frame=ocr.validate_spec)
        # validate_batch checks both canonical bytes and the default ASCII JSON
        # representation actually written to the executor's 16,000-char stdin.
        public_validate(candidate)
        part = [*part, row]
        batch_spec = candidate
    if part:
        result.append((batch_spec, part))
    return result


def _verify_one(share: Path, spec: dict, receipt: dict, *, verification_utc=None) -> dict:
    expected = "compute_jobs/" + ocr.identity(spec) + "/ocr.json"
    if receipt.get("output") != expected:
        raise ValueError("OCR_FRAME_OUTPUT_PATH")
    raw = _read_shared_file(share, expected, ocr.MAX_OUTPUT_BYTES)
    if len(raw) != receipt.get("bytes") or ocr.sha256(raw) != receipt.get("sha256"):
        raise ValueError("OCR_FRAME_OUTPUT_HASH")
    document = ocr._strict_json(raw)
    ocr.verify_document(spec, document, now_utc=verification_utc)
    return document


def _consume(share: Path, batch_spec: dict, response: dict, *, verification_utc=None) -> dict:
    return batch.consume_batch_response(
        batch_spec, response, validate_frame=ocr.validate_spec,
        read_bytes=lambda relative, limit: _read_shared_file(share, relative, limit),
        verify_one=lambda spec, receipt: _verify_one(
            share, spec, receipt, verification_utc=verification_utc),
        expected_node="NF-WORKER01",
    )


def _response_for_consumer(response: dict) -> dict:
    # The generic A351 cache may add this metadata. The reviewed batch receipt
    # contract is intentionally exact, so strip it only at this boundary.
    copied = dict(response)
    result = copied.get("result")
    if type(result) is dict and "reused" in result:
        if type(result["reused"]) is not bool:
            raise ValueError("OCR_REUSED_METADATA_TYPE")
        copied["result"] = {key: value for key, value in result.items() if key != "reused"}
    return copied


def _dispatch_attempted(root: Path, response: dict) -> bool | None:
    path_text = str(response.get("receipt_path") or "")
    if not path_text:
        return None
    try:
        path = Path(path_text).resolve()
        expected = (root / "data/runtime/worker_offload/receipts").resolve()
        if not path.is_relative_to(expected) or not path.is_file() or path.stat().st_size > 64 * 1024:
            return None
        receipt = batch.strict_json(path.read_bytes())
        return receipt.get("dispatch_attempted") if type(receipt) is dict else None
    except Exception:
        return None


def _texts_by_index(accepted: dict, indexes: dict[str, int]) -> dict[int, list[str]]:
    result = {}
    for item in accepted["items"]:
        document = item["document"]
        result[indexes[item["frame_id"]]] = [line["text"] for line in document["lines"]]
    return result


def _report_progress(callback, batch_index: int, total_batches: int) -> None:
    if callback is None:
        return
    try:
        ratio = batch_index / max(total_batches, 1)
        callback(f"RapidOCR no NF-WORKER01: lote {batch_index}/{total_batches}", 0.48 + ratio * 0.12)
    except Exception:
        pass


def execute_remote_batch(frames, *, language: str, root: Path | None = None,
                         adapter=None, progress=None) -> dict[int, list[str]] | None:
    """Return remote OCR by one-based frame index, or None before dispatch.

    None means no remote request could have run, so the caller may use its
    existing local OCR path. Once dispatch starts, uncertainty is fenced and
    raised as BatchDeferred.
    """
    if language not in {"ch", "en"} or not frames:
        return None
    if root is None:
        root = Path(__file__).resolve().parents[2]
    root = Path(root).resolve()
    frames = list(frames)
    # The same lock covers every possible fallback and every dispatch, including
    # preflight and preparation. A concurrent producer cannot insert uncertainty
    # between the check and a return to the local OCR path.
    with _ledger_lock(root / LOCK_REL):
        ledger = _load_ledger(root / LEDGER_REL)
        _check_pending(ledger, frames, language)
        result = _execute_locked(frames, language=language, root=root, adapter=adapter,
                                 progress=progress, ledger=ledger)
        if result is None:
            _check_pending(ledger, frames, language)
        return result


def _execute_locked(frames, *, language, root, adapter, progress, ledger):
    try:
        if adapter is None:
            from .distributed_worker_adapter_a351 import DistributedWorkerAdapter
            adapter = DistributedWorkerAdapter(root)
        deployment = _deployment(adapter)
        if deployment is None:
            logger.warning("OCR remote batch unavailable before dispatch: deployment missing or invalid")
            return None
        if not _preflight(adapter, deployment):
            logger.warning("OCR remote batch unavailable before dispatch: worker preflight refused")
            return None
        from .distributed_worker_executor_a351 import validate as public_validate
    except Exception as exc:
        # Pre-dispatch refusal is safe (local fallback), but never silent:
        # a broken validator/deployment must be diagnosable from the log.
        logger.warning("OCR remote batch unavailable before dispatch: %s: %s",
                       type(exc).__name__, exc)
        return None

    scratch_root = root / "work" / "ocr_worker_batch_v3"
    requested_utc = ocr.utcnow()
    all_batches = []
    indexes: dict[str, int] = {}
    scratch_directory = None
    try:
        scratch_root.mkdir(parents=True, exist_ok=True)
        scratch_directory = tempfile.TemporaryDirectory(prefix="batch-", dir=str(scratch_root))
        scratch = Path(scratch_directory.name)
        prepared = []
        for index, frame in enumerate(frames, start=1):
            timestamp_ms = int(round(float(frame.timestamp_seconds) * 1000))
            raw = ocr.png_from_input(frame.image_path)
            frame_id = ocr.frame_identity(str(frame.image_path), timestamp_ms, index - 1)
            spec = ocr.make_spec(
                raw, frame_id=frame_id, timestamp_ms=timestamp_ms,
                language=language, bundle_sha256=deployment["bundle_sha256"],
                requested_utc=requested_utc,
            )
            path = scratch / (str(index) + "-" + spec["input_sha256"] + ".png")
            path.write_bytes(raw)
            prepared.append((spec, path, index))
            indexes[frame_id] = index
        all_batches = _pack_batches(prepared, public_validate)
    except Exception as exc:
        if scratch_directory is not None:
            scratch_directory.cleanup()
        logger.warning("OCR remote batch preparation failed before dispatch: %s: %s",
                       type(exc).__name__, exc)
        return None

    try:
        return _dispatch_prepared(root=root, adapter=adapter, deployment=deployment,
                                  all_batches=all_batches, indexes=indexes,
                                  progress=progress, ledger=ledger)
    finally:
        scratch_directory.cleanup()


def _dispatch_prepared(*, root, adapter, deployment, all_batches, indexes, progress, ledger):
    accepted_texts: dict[int, list[str]] = {}
    accepted_count = 0
    for batch_index, (batch_spec, part) in enumerate(all_batches, start=1):
        specs = [row[0] for row in part]
        _check_pending(ledger, (), specs[0]["language"], prepared_specs=specs)
        key = _stable_key(specs)
        ledger_path = root / LEDGER_REL
        entry = ledger["entries"].get(key)
        if type(entry) is dict and entry.get("state") in {"DISPATCHING", "UNCERTAIN"}:
            raise batch.BatchDeferred("OCR_PRIOR_REMOTE_OUTCOME_UNCERTAIN")
        if (type(entry) is dict and entry.get("state") == "ACK_COMPLETE" and
                entry.get("bundle_sha256") == deployment["bundle_sha256"] and
                entry.get("executor_sha256") == deployment["executor_sha256"]):
            try:
                cached_batch = entry["batch"]
                cached_response = entry["response"]
                verified_utc = entry.get("verified_utc", entry["updated_utc"])
                if batch.timestamp(verified_utc) > batch.timestamp(ocr.utcnow()) + 5:
                    raise ValueError("OCR_CACHE_VERIFICATION_TIME")
                cached = _consume(Path(adapter.share), cached_batch, cached_response,
                                  verification_utc=verified_utc)
                accepted_texts.update(_texts_by_index(cached, indexes))
                accepted_count += len(part)
                _report_progress(progress, batch_index, len(all_batches))
                continue
            except Exception as exc:
                entry["state"] = "UNCERTAIN"
                entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
                _save_entry(ledger_path, ledger, key, entry)
                raise batch.BatchDeferred("OCR_CACHED_RESULT_UNVERIFIED") from exc

        # Only these not-yet-dispatched inputs receive a new request time. Earlier
        # batches may have taken minutes; their immutable ACKs/claims above keep
        # the original specs. Never refresh an uncertain or cached request.
        requested_utc = ocr.utcnow()
        try:
            part = [({**spec, "requested_utc": requested_utc}, path, index)
                    for spec, path, index in part]
            batch_spec = batch.make_batch([row[0] for row in part],
                                          validate_frame=ocr.validate_spec)
        except Exception as exc:
            if accepted_count:
                raise batch.BatchDeferred("OCR_UNSENT_BATCH_PREPARATION") from exc
            return None

        entry = {
            "state": "PREPARED", "updated_utc": datetime.now(timezone.utc).isoformat(),
            "bundle_sha256": deployment["bundle_sha256"],
            "executor_sha256": deployment["executor_sha256"],
            "batch": batch_spec,
        }
        try:
            _save_entry(ledger_path, ledger, key, entry)
        except Exception as exc:
            if accepted_count:
                raise batch.BatchDeferred("OCR_LOCAL_LEDGER_UNAVAILABLE") from exc
            return None
        share = Path(adapter.share)
        try:
            for spec, local_path, _ in part:
                raw = local_path.read_bytes()
                ocr.verify_image(spec, raw)
                ocr._atomic_bytes(ocr._safe_path(share, spec["input"]), raw)
        except Exception as exc:
            entry["state"] = "NOT_DISPATCHED"
            entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
            try:
                _save_entry(ledger_path, ledger, key, entry)
            except Exception:
                pass
            if accepted_count:
                raise batch.BatchDeferred("OCR_PARTIAL_INPUT_STAGING") from exc
            return None
        entry["state"] = "DISPATCHING"
        entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
        try:
            _save_entry(ledger_path, ledger, key, entry)
        except Exception as exc:
            if accepted_count:
                raise batch.BatchDeferred("OCR_LOCAL_LEDGER_UNAVAILABLE") from exc
            return None
        try:
            response = adapter.execute(batch_spec, allow_local_fallback=False)
            if response.get("status") != "ACK_COMPLETE":
                attempted = _dispatch_attempted(root, response)
                if attempted is False and accepted_count == 0:
                    entry["state"] = "NOT_DISPATCHED"
                    entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
                    entry["reason"] = str(response.get("status") or "PREFLIGHT_REFUSED")[:120]
                    _save_entry(ledger_path, ledger, key, entry)
                    return None
                entry["state"] = "UNCERTAIN"
                entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
                entry["reason"] = str(response.get("status") or "OCR_COMPLETION_UNKNOWN")[:120]
                _save_entry(ledger_path, ledger, key, entry)
                raise batch.BatchDeferred(entry["reason"])
            response = _response_for_consumer(response)
            accepted = _consume(share, batch_spec, response)
            entry.update(
                state="ACK_COMPLETE", updated_utc=datetime.now(timezone.utc).isoformat(),
                response=response, verified_utc=ocr.utcnow(),
            )
            _save_entry(ledger_path, ledger, key, entry)
            accepted_texts.update(_texts_by_index(accepted, indexes))
            accepted_count += len(part)
            _report_progress(progress, batch_index, len(all_batches))
        except batch.BatchDeferred:
            if entry.get("state") == "DISPATCHING":
                entry["state"] = "UNCERTAIN"
                entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
                _save_entry(ledger_path, ledger, key, entry)
            raise
        except Exception as exc:
            # DISPATCHING is already durable; if its state update fails,
            # it still blocks a future request.
            entry["state"] = "UNCERTAIN"
            entry["updated_utc"] = datetime.now(timezone.utc).isoformat()
            try:
                _save_entry(ledger_path, ledger, key, entry)
            except Exception:
                pass
            raise batch.BatchDeferred(type(exc).__name__ + ":" + str(exc)[:160]) from exc
    return accepted_texts
