"""Candidate A351 operation. No listener, startup, model load or live configuration.

Deployment is deliberately absent. The public contract and the installed
nf-compute package both need reviewed promotion before dispatch can succeed.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import time
import uuid
import zlib

OP = "rapidocr_cpu_v1"
SCHEMA = 1
MiB, GiB = 1024**2, 1024**3
MAX_IMAGE_BYTES, MAX_PIXELS, MAX_SIDE = 4 * MiB, 2 * 1024**2, 2048
MAX_LINES, MAX_OUTPUT_BYTES = 64, 128 * 1024
RESERVE_BYTES, ESTIMATED_OPERATION_BYTES = 2 * GiB, GiB
DEADLINE_SECONDS = 60
DEPENDENCIES = {"rapidocr-onnxruntime": "1.4.4", "onnxruntime": "1.30.0"}
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_SPEC_KEYS = {"op", "input", "input_sha256", "input_bytes", "frame_id",
              "timestamp_ms", "language", "width", "height", "origin_x",
              "origin_y", "frame_width", "frame_height", "requested_utc",
              "bundle_sha256"}


def _fail(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def _stamp(value):
    _fail(isinstance(value, str) and len(value) <= 40, "OCR_TIMESTAMP_FORMAT")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        _fail(parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0,
              "OCR_TIMESTAMP_UTC_REQUIRED")
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("OCR_TIMESTAMP_FORMAT") from exc


def _integer(value, minimum, maximum, reason):
    _fail(type(value) is int and minimum <= value <= maximum, reason)


def png_shape(raw):
    _fail(isinstance(raw, bytes) and 33 <= len(raw) <= MAX_IMAGE_BYTES,
          "OCR_IMAGE_SIZE")
    _fail(raw[:8] == b"\x89PNG\r\n\x1a\n", "OCR_PNG_REQUIRED")
    offset, shape, seen_data, ended = 8, None, False, False
    while offset + 12 <= len(raw):
        size = struct.unpack(">I", raw[offset:offset + 4])[0]
        end = offset + 12 + size
        _fail(end <= len(raw), "OCR_PNG_TRUNCATED")
        kind, data = raw[offset + 4:offset + 8], raw[offset + 8:end - 4]
        crc = struct.unpack(">I", raw[end - 4:end])[0]
        _fail(zlib.crc32(kind + data) & 0xffffffff == crc, "OCR_PNG_CRC")
        _fail(kind not in {b"acTL", b"fcTL", b"fdAT"}, "OCR_ANIMATED_PNG_REJECTED")
        if offset == 8:
            _fail(kind == b"IHDR" and size == 13, "OCR_PNG_HEADER")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", data)
            _integer(width, 1, MAX_SIDE, "OCR_IMAGE_DIMENSIONS")
            _integer(height, 1, MAX_SIDE, "OCR_IMAGE_DIMENSIONS")
            _fail(width * height <= MAX_PIXELS, "OCR_IMAGE_PIXEL_LIMIT")
            _fail(depth == 8 and color in {0, 2, 6} and
                  compression == filtering == interlace == 0, "OCR_PNG_ENCODING")
            shape = (width, height)
        elif kind == b"IHDR":
            raise ValueError("OCR_DUPLICATE_HEADER")
        if kind == b"IDAT":
            seen_data = True
        if kind == b"IEND":
            _fail(size == 0 and end == len(raw), "OCR_PNG_TRAILING_DATA")
            ended = True
            break
        offset = end
    _fail(shape is not None and seen_data and ended, "OCR_PNG_INCOMPLETE")
    return shape


def make_spec(raw, *, frame_id, timestamp_ms, language, bundle_sha256,
              origin_x=0, origin_y=0, frame_width=None, frame_height=None,
              requested_utc=None):
    width, height = png_shape(raw)
    digest = sha256(raw)
    spec = dict(op=OP, input=f"incoming/ocr_v1/{digest}.png", input_sha256=digest,
                input_bytes=len(raw), frame_id=frame_id, timestamp_ms=timestamp_ms,
                language=language, width=width, height=height, origin_x=origin_x,
                origin_y=origin_y, frame_width=width if frame_width is None else frame_width,
                frame_height=height if frame_height is None else frame_height, bundle_sha256=bundle_sha256,
                requested_utc=requested_utc or utcnow())
    return validate_spec(spec)


def validate_spec(spec):
    _fail(type(spec) is dict and set(spec) == _SPEC_KEYS and spec.get("op") == OP,
          "OCR_SPEC_CONTRACT")
    for name in ("input_sha256", "bundle_sha256"):
        _fail(isinstance(spec[name], str) and _SHA.fullmatch(spec[name]), "OCR_HASH_FORMAT")
    _fail(spec["input"] == f"incoming/ocr_v1/{spec['input_sha256']}.png", "OCR_INPUT_PATH")
    _fail(isinstance(spec["frame_id"], str) and _ID.fullmatch(spec["frame_id"]), "OCR_FRAME_ID")
    _fail(spec["language"] in {"ch", "en"}, "OCR_LANGUAGE_UNSUPPORTED")
    _integer(spec["input_bytes"], 33, MAX_IMAGE_BYTES, "OCR_IMAGE_SIZE")
    _integer(spec["timestamp_ms"], 0, 24 * 60 * 60 * 1000, "OCR_FRAME_TIMESTAMP")
    for name in ("width", "height"):
        _integer(spec[name], 1, MAX_SIDE, "OCR_IMAGE_DIMENSIONS")
    _fail(spec["width"] * spec["height"] <= MAX_PIXELS, "OCR_IMAGE_PIXEL_LIMIT")
    for name in ("frame_width", "frame_height"):
        _integer(spec[name], 1, 16384, "OCR_FRAME_DIMENSIONS")
    for axis, extent, frame in (("origin_x", "width", "frame_width"),
                                ("origin_y", "height", "frame_height")):
        _integer(spec[axis], 0, spec[frame] - spec[extent], "OCR_CROP_BOUNDS")
    _stamp(spec["requested_utc"])
    return spec


def identity(spec):
    return sha256(canonical(validate_spec(spec)))


def verify_image(spec, raw):
    validate_spec(spec)
    _fail(len(raw) == spec["input_bytes"] and sha256(raw) == spec["input_sha256"],
          "OCR_INPUT_INTEGRITY")
    _fail(png_shape(raw) == (spec["width"], spec["height"]), "OCR_DIMENSION_MISMATCH")


def _safe_path(root, relative):
    _fail(isinstance(relative, str) and relative and "\\" not in relative and
          ":" not in relative and not relative.startswith("/") and
          all(p not in {"", ".", ".."} for p in relative.split("/")), "OCR_RELATIVE_PATH")
    root = Path(root).resolve()
    current = root
    for part in relative.split("/"):
        current /= part
        if current.exists() or current.is_symlink():
            stat = current.lstat()
            _fail(not current.is_symlink() and not
                  (getattr(stat, "st_file_attributes", 0) & 0x400), "OCR_REPARSE_PATH")
    _fail(current.resolve().is_relative_to(root), "OCR_PATH_OUTSIDE_ROOT")
    return current


def _atomic_bytes(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def execution_slot(root):
    """Same path/locking protocol as A351, never a separate OCR queue."""
    path = _safe_path(root, "compute_jobs/execution.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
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
        except OSError as exc:
            raise RuntimeError("OCR_CONCURRENCY_LIMIT_1") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def normalize_rows(rows, spec):
    _fail(rows is None or isinstance(rows, (list, tuple)), "OCR_ROWS_CONTRACT")
    rows = [] if rows is None else rows
    _fail(len(rows) <= MAX_LINES, "OCR_LINE_QUOTA_EXCEEDED")
    output = []
    for row in rows:
        _fail(isinstance(row, (list, tuple)) and len(row) == 3, "OCR_ROW_CONTRACT")
        box, text, score = row
        text = text.strip() if isinstance(text, str) else text
        _fail(isinstance(text, str) and 0 < len(text.encode("utf-8")) <= 512 and
              all(ord(c) >= 32 for c in text), "OCR_TEXT_CONTRACT")
        _fail(not isinstance(score, bool) and math.isfinite(float(score)) and
              0 <= float(score) <= 1, "OCR_CONFIDENCE_CONTRACT")
        _fail(len(box) == 4 and all(len(point) == 2 for point in box), "OCR_BOX_CONTRACT")
        points = []
        for x, y in box:
            _fail(not isinstance(x, bool) and not isinstance(y, bool) and
                  math.isfinite(float(x)) and math.isfinite(float(y)) and
                  0 <= float(x) <= spec["width"] and 0 <= float(y) <= spec["height"],
                  "OCR_BOX_BOUNDS")
            points.append([round(float(x) + spec["origin_x"], 4),
                           round(float(y) + spec["origin_y"], 4)])
        output.append(dict(text=text, confidence=float(score), box=points))
    return output


def verify_document(spec, document, *, now_utc=None):
    expected = {"schema", "op", "request_id", "frame_id", "timestamp_ms", "language",
                "input_sha256", "bundle_sha256", "started_utc", "completed_utc",
                "device", "versions", "lines"}
    _fail(type(document) is dict and set(document) == expected, "OCR_OUTPUT_CONTRACT")
    _fail(type(document["schema"]) is int and document["schema"] == SCHEMA and
          document["op"] == OP and document["request_id"] == identity(spec), "OCR_OUTPUT_IDENTITY")
    for key in ("frame_id", "timestamp_ms", "language", "input_sha256", "bundle_sha256"):
        _fail(type(document[key]) is type(spec[key]) and document[key] == spec[key],
              "OCR_OUTPUT_BINDING")
    _fail(document["device"] == "CPU" and document["versions"] == DEPENDENCIES,
          "OCR_OUTPUT_RUNTIME")
    start, finish = _stamp(document["started_utc"]), _stamp(document["completed_utc"])
    now = _stamp(now_utc or utcnow())
    _fail(_stamp(spec["requested_utc"]) - 5 <= start <= finish <= now + 5 and
          finish - start <= DEADLINE_SECONDS and now - finish <= 300, "OCR_OUTPUT_TIME")
    rows = []
    _fail(isinstance(document["lines"], list), "OCR_ROWS_CONTRACT")
    for line in document["lines"]:
        _fail(type(line) is dict and set(line) == {"text", "confidence", "box"}, "OCR_ROW_CONTRACT")
        _fail(isinstance(line["box"], list) and len(line["box"]) == 4 and
              all(isinstance(point, list) and len(point) == 2 and
                  all(type(value) in (int, float) for value in point)
                  for point in line["box"]), "OCR_BOX_CONTRACT")
        rows.append(([[float(x) - spec["origin_x"], float(y) - spec["origin_y"]]
                      for x, y in line["box"]], line["text"], line["confidence"]))
    normalized = normalize_rows(rows, spec)
    _fail(normalized == document["lines"], "OCR_OUTPUT_NORMALIZATION")
    _fail(len(canonical(document)) <= MAX_OUTPUT_BYTES, "OCR_OUTPUT_SIZE")
    return [line["text"] for line in normalized]


def _available_bytes():
    import psutil
    return psutil.virtual_memory().available


def make_cpu_engine(bundle, model_root):
    """Lazy, pinned, CPU-only engine. Models are local, explicit and hash checked."""
    import importlib.metadata as metadata
    for name, version in DEPENDENCIES.items():
        _fail(metadata.version(name) == version, "OCR_RUNTIME_VERSION_MISMATCH")
    _fail(set(bundle) == {"schema", "artifacts"} and bundle["schema"] == 1 and
          set(bundle["artifacts"]) == {"det", "cls", "rec"}, "OCR_BUNDLE_CONTRACT")
    paths = {}
    for role, artifact in bundle["artifacts"].items():
        _fail(set(artifact) == {"path", "sha256", "bytes"} and
              _SHA.fullmatch(artifact["sha256"]), "OCR_BUNDLE_ARTIFACT")
        path = _safe_path(model_root, artifact["path"])
        _fail(path.is_file() and path.stat().st_size == artifact["bytes"] and
              0 < artifact["bytes"] <= 64 * MiB, "OCR_MODEL_SIZE")
        _fail(sha256(path.read_bytes()) == artifact["sha256"], "OCR_MODEL_HASH")
        paths[role + "_model_path"] = str(path)
    import onnxruntime as ort
    _fail("CPUExecutionProvider" in ort.get_available_providers() and
          set(ort.get_available_providers()) <= {"CPUExecutionProvider", "AzureExecutionProvider"},
          "OCR_CPU_RUNTIME_REQUIRED")
    ort.disable_telemetry_events()
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR(**paths, det_use_cuda=False, cls_use_cuda=False, rec_use_cuda=False,
                      det_use_dml=False, cls_use_dml=False, rec_use_dml=False,
                      intra_op_num_threads=2, inter_op_num_threads=1,
                      det_limit_type="max", det_limit_side_len=960,
                      cls_batch_num=1, rec_batch_num=1)
    # Inspect only the engine we just created, not global processes/models.
    sessions, configuration, pending, seen = [], [], [(engine, 0)], set()
    while pending:
        value, depth = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, ort.InferenceSession):
            sessions.append(value.get_providers())
            opts = value.get_session_options()
            configuration.append(dict(intra=opts.intra_op_num_threads, inter=opts.inter_op_num_threads,
                                      execution_mode=str(opts.execution_mode)))
        elif depth < 3 and type(value).__module__.startswith("rapidocr_onnxruntime"):
            pending.extend((item, depth + 1) for item in vars(value).values())
    _fail(len(sessions) == 3 and all(p == ["CPUExecutionProvider"] for p in sessions),
          "OCR_SESSION_PROVIDER_UNVERIFIED")

    def recognize(raw):
        import numpy as np
        from PIL import Image
        expected = png_shape(raw)
        with Image.open(io.BytesIO(raw)) as image:
            _fail(image.format == "PNG" and image.size == expected and
                  getattr(image, "n_frames", 1) == 1, "OCR_DECODE_CONTRACT")
            # RapidOCR's ndarray interface expects OpenCV BGR order.
            array = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
        rows, _ = engine(array)
        return rows
    recognize.session_providers = sessions
    recognize.session_configuration = configuration
    return recognize


def execute_ocr_child(spec, share, *, bundle, model_root,
                      engine_factory=make_cpu_engine, available_bytes=_available_bytes):
    """Called inside A351's existing bounded child and execution.lock.

    The outer process must enforce DEADLINE_SECONDS and its memory quota. This
    function's admission is a check, not an OS quota or a new transport.
    """
    validate_spec(spec)
    _fail(-5 <= _stamp(utcnow()) - _stamp(spec["requested_utc"]) <= 300, "OCR_REQUEST_STALE")
    _fail(available_bytes() >= RESERVE_BYTES + ESTIMATED_OPERATION_BYTES, "OCR_RAM_ADMISSION")
    _fail(sha256(canonical(bundle)) == spec["bundle_sha256"], "OCR_BUNDLE_PIN_MISMATCH")
    path = _safe_path(share, spec["input"])
    _fail(path.is_file() and path.stat().st_size == spec["input_bytes"], "OCR_INPUT_FILE")
    with path.open("rb") as source:
        raw = source.read(MAX_IMAGE_BYTES + 1)
    verify_image(spec, raw)
    started = utcnow()
    engine = engine_factory(bundle, model_root)
    lines = normalize_rows(engine(raw), spec)
    document = dict(schema=SCHEMA, op=OP, request_id=identity(spec),
                    frame_id=spec["frame_id"], timestamp_ms=spec["timestamp_ms"],
                    language=spec["language"], input_sha256=spec["input_sha256"],
                    bundle_sha256=spec["bundle_sha256"], started_utc=started,
                    completed_utc=utcnow(), device="CPU", versions=DEPENDENCIES.copy(), lines=lines)
    verify_document(spec, document)
    output_raw = canonical(document)
    relative = f"compute_jobs/{identity(spec)}/ocr.json"
    _atomic_bytes(_safe_path(share, relative), output_raw)
    return dict(ok=True, node=socket.gethostname(), op=OP, job_id=identity(spec),
                paid=False, gpu=False, output=relative, sha256=sha256(output_raw), bytes=len(output_raw))


def _strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            _fail(key not in result, "OCR_DUPLICATE_JSON_KEY")
            result[key] = value
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("OCR_NONFINITE_JSON")))


def consume_result(spec, response, share, *, expected_node="NF-WORKER01"):
    _fail(response.get("status") == "ACK_COMPLETE" and
          response.get("remote_execution_confirmed") is True, "OCR_ACK_REQUIRED")
    result = response.get("result", {})
    _fail(result.get("ok") is True and result.get("paid") is False and result.get("gpu") is False and
          result.get("op") == OP and result.get("job_id") == identity(spec), "OCR_RECEIPT_IDENTITY")
    _fail(isinstance(result.get("node"), str) and
          result["node"].casefold() == expected_node.casefold(), "OCR_RECEIPT_NODE")
    relative = f"compute_jobs/{identity(spec)}/ocr.json"
    _fail(result.get("output") == relative, "OCR_OUTPUT_PATH")
    _integer(result.get("bytes"), 1, MAX_OUTPUT_BYTES, "OCR_OUTPUT_SIZE")
    path = _safe_path(share, relative)
    _fail(path.is_file() and path.stat().st_size == result["bytes"], "OCR_OUTPUT_SIZE")
    with path.open("rb") as source:
        raw = source.read(MAX_OUTPUT_BYTES + 1)
    _fail(len(raw) == result["bytes"] and sha256(raw) == result.get("sha256"), "OCR_OUTPUT_HASH")
    document = _strict_json(raw)
    texts = verify_document(spec, document)
    return dict(status="ACK_COMPLETE", accepted=True, texts=texts, document=document,
                receipt=response, local_fallback_allowed=False)


def dispatch_png(raw, *, frame_id, timestamp_ms, language, deployment=None,
                 adapter=None, public_validate=None, **geometry):
    """Official adapter only. Missing installation fails before status or staging."""
    if not deployment:
        return dict(status="OCR_CAPABILITY_NOT_INSTALLED", accepted=False,
                    dispatch_attempted=False, local_fallback_allowed=True)
    _fail(set(deployment) == {"executor_sha256", "bundle_sha256"} and
          all(_SHA.fullmatch(v) for v in deployment.values()), "OCR_DEPLOYMENT_PIN")
    spec = make_spec(raw, frame_id=frame_id, timestamp_ms=timestamp_ms, language=language,
                     bundle_sha256=deployment["bundle_sha256"], **geometry)
    verify_image(spec, raw)
    if public_validate is None:
        from .distributed_worker_executor_a351 import validate as public_validate
    try:
        public_validate(spec)
    except ValueError:
        return dict(status="OCR_PUBLIC_TRANSPORT_UNSUPPORTED", accepted=False,
                    dispatch_attempted=False, local_fallback_allowed=True)
    # No constructor reads production config. The owner supplies its authorized
    # existing adapter only after the package has legitimately been promoted.
    if adapter is None:
        return dict(status="OCR_OFFICIAL_ADAPTER_REQUIRED", accepted=False,
                    dispatch_attempted=False, local_fallback_allowed=True)
    health = adapter.status()
    package = health.get("executor_package", {})
    cap = health.get("capabilities", {}).get(OP)
    if not (health.get("eligible") is True and package.get("installed_matches_package") is True and
            str(package.get("installed_executor_sha256", "")).lower() == deployment["executor_sha256"] and
            isinstance(cap, dict) and cap.get("bundle_sha256") == deployment["bundle_sha256"] and
            cap.get("device") == "CPU" and cap.get("schema") == SCHEMA):
        return dict(status="OCR_CAPABILITY_NOT_VERIFIED", accepted=False,
                    dispatch_attempted=False, local_fallback_allowed=True)
    age = health.get("heartbeat_age_seconds")
    memory = health.get("memory", {}).get("available_bytes")
    if (not isinstance(age, (int, float)) or isinstance(age, bool) or not math.isfinite(age) or
            not 0 <= age <= 10 or type(memory) is not int or
            memory < RESERVE_BYTES + ESTIMATED_OPERATION_BYTES):
        return dict(status="OCR_RESOURCE_ADMISSION_REFUSED", accepted=False,
                    dispatch_attempted=False, local_fallback_allowed=True)
    _atomic_bytes(_safe_path(adapter.share, spec["input"]), raw)
    try:
        response = adapter.execute(spec, allow_local_fallback=False)
        if response.get("status") != "ACK_COMPLETE":
            return dict(status=str(response.get("status") or "OCR_COMPLETION_UNKNOWN"),
                        accepted=False, dispatch_attempted=True, remote_completion_unknown=True,
                        local_fallback_allowed=False, receipt=response)
        return consume_result(spec, response, adapter.share)
    except Exception as exc:
        return dict(status="OCR_RESULT_UNVERIFIED", accepted=False, dispatch_attempted=True,
                    reason=f"{type(exc).__name__}:{exc}"[:240], local_fallback_allowed=False)


class WorkerOCRDeferred(RuntimeError):
    """No local retry after a remote operation whose completion is uncertain."""


def png_from_input(image):
    """Normalize only an already authorized frame/crop; reject rather than resize."""
    from PIL import Image
    if isinstance(image, (str, Path)):
        path = Path(image)
        _fail(path.is_file() and path.stat().st_size <= MAX_IMAGE_BYTES, "OCR_IMAGE_SIZE")
        with Image.open(path) as source:
            width, height = source.size
            _fail(0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and
                  width * height <= MAX_PIXELS and getattr(source, "n_frames", 1) == 1,
                  "OCR_IMAGE_DIMENSIONS")
            converted = source.convert("RGB")
    else:
        import numpy as np
        _fail(isinstance(image, np.ndarray) and image.dtype == np.uint8 and
              image.ndim in {2, 3}, "OCR_ARRAY_CONTRACT")
        height, width = image.shape[:2]
        _fail(0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and
              width * height <= MAX_PIXELS, "OCR_IMAGE_DIMENSIONS")
        if image.ndim == 3:
            _fail(image.shape[2] == 3, "OCR_ARRAY_CHANNELS")
            converted = Image.fromarray(image[:, :, ::-1]).convert("RGB")
        else:
            converted = Image.fromarray(image).convert("RGB")
    output = io.BytesIO()
    converted.save(output, format="PNG")
    raw = output.getvalue()
    png_shape(raw)
    return raw


def frame_identity(image_path, timestamp_ms, ordinal):
    return "frame_" + sha256(canonical(dict(path=str(image_path), timestamp_ms=timestamp_ms,
                                           ordinal=ordinal)))[:32]


def make_remote_callable(*, deployment=None, adapter=None):
    def remote(image, **fields):
        if not deployment:
            return dict(status="OCR_CAPABILITY_NOT_INSTALLED", accepted=False,
                        dispatch_attempted=False, local_fallback_allowed=True)
        return dispatch_png(png_from_input(image), deployment=deployment, adapter=adapter, **fields)
    return remote


def remote_or_local(remote, image, *, frame_id, timestamp_ms, language, local, **geometry):
    """Small consumer for run_ocr; default caller can keep its existing local path."""
    response = remote(image, frame_id=frame_id, timestamp_ms=timestamp_ms,
                      language=language, **geometry)
    if response.get("status") == "ACK_COMPLETE" and response.get("accepted") is True:
        return response["texts"]
    if response.get("dispatch_attempted") is False and response.get("local_fallback_allowed") is True:
        return local(image, language=language)
    raise WorkerOCRDeferred(str(response.get("status") or "OCR_COMPLETION_UNKNOWN"))
