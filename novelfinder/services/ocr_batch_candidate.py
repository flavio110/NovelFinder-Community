"""Review-only bounded OCR batch contract. No transport, service or production import.

Official integration must provide native claim/journal/commit callbacks. The
candidate operation below is NOT registered with A351. A separate child per PNG
cannot reuse this factory across jobs: one batch operation or supervised resident
child is required. Every failure/defer path forbids automatic local fallback.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import time

OP = "rapidocr_cpu_batch_v1"
SINGLE_OP = "rapidocr_cpu_v1"
MAX_FRAMES = 32
MiB, GiB = 1024**2, 1024**3
MAX_FRAME_INPUT = 4 * MiB
MAX_TOTAL_INPUT = MAX_FRAMES * MAX_FRAME_INPUT
MAX_FRAME_OUTPUT = 128 * 1024
MAX_TOTAL_OUTPUT = MAX_FRAMES * MAX_FRAME_OUTPUT
MAX_ENVELOPE = 256 * 1024
# Observed public executor reads sys.stdin.read(16000). Not proof of installed parser.
MAX_SERIALIZED_BATCH = 16000
LIFETIME_SECONDS = 45.0
RESERVE_BYTES, OPERATION_BYTES = 2 * GiB, GiB
SHA = re.compile(r"[0-9a-f]{64}\Z")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
GEOMETRY = ("width", "height", "origin_x", "origin_y", "frame_width", "frame_height")
RECEIPT_KEYS = {"ok", "node", "op", "job_id", "paid", "gpu", "output", "sha256", "bytes"}

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")

def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()

def clone(value):
    return json.loads(canonical(value))

def safe_error(error):
    message = str(error)
    return message if re.fullmatch(r"[A-Z0-9_]{1,80}", message) else "CALLBACK_ERROR"

def utcnow():
    return datetime.now(timezone.utc).isoformat()

def require(condition, code):
    if not condition:
        raise ValueError(code)

def integer(value, low, high, code):
    require(type(value) is int and low <= value <= high, code)

def timestamp(value):
    require(isinstance(value, str) and len(value) <= 40, "BATCH_TIMESTAMP")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(parsed.tzinfo is not None and parsed.utcoffset().total_seconds() == 0,
            "BATCH_UTC_REQUIRED")
    return parsed.timestamp()

def serialized_sizes(batch):
    default_json = json.dumps(batch, ensure_ascii=True, allow_nan=False)
    return dict(canonical_ascii_bytes=len(canonical(batch)),
                default_ascii_characters=len(default_json),
                default_ascii_bytes=len(default_json.encode("utf-8")))

def batch_identity(batch):
    return digest({key: value for key, value in batch.items() if key != "batch_id"})

def make_batch(specs, *, validate_frame):
    require(type(specs) is list and 1 <= len(specs) <= MAX_FRAMES, "BATCH_FRAME_LIMIT")
    # Preserve the caller's exact requested_utc and every original per-frame spec.
    data = {"schema": 1, "op": OP, "requested_utc": specs[0]["requested_utc"],
            "bundle_sha256": specs[0]["bundle_sha256"],
            "items": [{"sequence": i, "spec": clone(spec)} for i, spec in enumerate(specs)]}
    data["batch_id"] = batch_identity(data)
    return validate_batch(data, validate_frame=validate_frame)

def validate_batch(batch, *, validate_frame):
    require(type(batch) is dict and set(batch) ==
            {"schema", "op", "batch_id", "bundle_sha256", "requested_utc", "items"},
            "BATCH_CONTRACT")
    require(type(batch["schema"]) is int and batch["schema"] == 1 and batch["op"] == OP,
            "BATCH_SCHEMA")
    for key in ("batch_id", "bundle_sha256"):
        require(isinstance(batch[key], str) and SHA.fullmatch(batch[key]), "BATCH_HASH")
    timestamp(batch["requested_utc"])
    require(type(batch["items"]) is list and 1 <= len(batch["items"]) <= MAX_FRAMES,
            "BATCH_FRAME_LIMIT")
    ids, same_hash, total, last_timestamp = set(), {}, 0, -1
    for index, item in enumerate(batch["items"]):
        require(type(item) is dict and set(item) == {"sequence", "spec"} and
                type(item["sequence"]) is int and item["sequence"] == index, "BATCH_ORDER")
        spec = item["spec"]
        require(type(spec) is dict, "BATCH_FRAME_SPEC")
        before = digest(spec)
        validate_frame(spec)
        require(digest(spec) == before, "BATCH_SPEC_MUTATED_BY_VALIDATOR")
        require(spec["op"] == SINGLE_OP and spec["bundle_sha256"] == batch["bundle_sha256"],
                "BATCH_FRAME_BUNDLE")
        require(spec["requested_utc"] == batch["requested_utc"], "BATCH_REQUEST_TIME_CHANGED")
        require(isinstance(spec["frame_id"], str) and ID.fullmatch(spec["frame_id"]) and
                spec["frame_id"] not in ids, "BATCH_DUPLICATE_OR_INVALID_FRAME_ID")
        ids.add(spec["frame_id"])
        require(isinstance(spec["input_sha256"], str) and SHA.fullmatch(spec["input_sha256"]),
                "BATCH_INPUT_HASH")
        require(spec["input"] == "incoming/ocr_v1/" + spec["input_sha256"] + ".png",
                "BATCH_INPUT_PATH")
        integer(spec["input_bytes"], 33, MAX_FRAME_INPUT, "BATCH_INPUT_SIZE")
        integer(spec["timestamp_ms"], 0, 24*60*60*1000, "BATCH_FRAME_TIME")
        require(spec["timestamp_ms"] >= last_timestamp, "BATCH_TIMESTAMP_ORDER")
        last_timestamp = spec["timestamp_ms"]
        for key in GEOMETRY:
            integer(spec[key], 0 if key.startswith("origin") else 1, 16384, "BATCH_GEOMETRY")
        require(spec["width"] <= 2048 and spec["height"] <= 2048 and
                spec["width"]*spec["height"] <= 2*1024**2 and
                spec["origin_x"] + spec["width"] <= spec["frame_width"] and
                spec["origin_y"] + spec["height"] <= spec["frame_height"], "BATCH_GEOMETRY")
        metadata = (spec["input_bytes"], spec["width"], spec["height"])
        require(spec["input_sha256"] not in same_hash or
                same_hash[spec["input_sha256"]] == metadata, "BATCH_HASH_METADATA_DIVERGENCE")
        same_hash[spec["input_sha256"]] = metadata
        total += spec["input_bytes"]
    require(total <= MAX_TOTAL_INPUT, "BATCH_TOTAL_INPUT_LIMIT")
    require(batch["batch_id"] == batch_identity(batch), "BATCH_IDENTITY_CHANGED")
    require(max(serialized_sizes(batch).values()) <= MAX_SERIALIZED_BATCH,
            "BATCH_SERIALIZED_LIMIT")
    return clone(batch)

def check_receipt(spec, receipt, node):
    require(type(receipt) is dict and set(receipt) == RECEIPT_KEYS, "BATCH_FRAME_RECEIPT")
    require(receipt["ok"] is True and receipt["paid"] is False and receipt["gpu"] is False and
            receipt["node"].casefold() == node.casefold() and receipt["op"] == SINGLE_OP and
            receipt["job_id"] == digest(spec), "BATCH_FRAME_RECEIPT_IDENTITY")
    require(receipt["output"] == "compute_jobs/" + digest(spec) + "/ocr.json",
            "BATCH_FRAME_OUTPUT_PATH")
    integer(receipt["bytes"], 1, MAX_FRAME_OUTPUT, "BATCH_FRAME_OUTPUT_LIMIT")
    require(isinstance(receipt["sha256"], str) and SHA.fullmatch(receipt["sha256"]),
            "BATCH_FRAME_OUTPUT_HASH")

def check_document(spec, document):
    require(type(document) is dict, "BATCH_FRAME_DOCUMENT")
    expected = dict(schema=1, op=SINGLE_OP, request_id=digest(spec), frame_id=spec["frame_id"],
                    input_sha256=spec["input_sha256"], bundle_sha256=spec["bundle_sha256"],
                    timestamp_ms=spec["timestamp_ms"], language=spec["language"], device="CPU")
    require(all(type(document.get(key)) is type(value) and document.get(key) == value
                for key, value in expected.items()), "BATCH_FRAME_DOCUMENT_BINDING")

def item_summary(item, receipt):
    spec = item["spec"]
    return dict(sequence=item["sequence"], frame_id=spec["frame_id"], request_id=digest(spec),
                input_sha256=spec["input_sha256"], bundle_sha256=spec["bundle_sha256"],
                timestamp_ms=spec["timestamp_ms"],
                geometry={key: spec[key] for key in GEOMETRY}, result=clone(receipt))

def check_envelope_receipt(batch, receipt, raw, node):
    require(type(receipt) is dict and set(receipt) == RECEIPT_KEYS, "BATCH_COMMIT_RECEIPT")
    require(receipt["ok"] is True and receipt["paid"] is False and receipt["gpu"] is False and
            isinstance(receipt["node"], str) and receipt["node"].casefold() == node.casefold() and
            receipt["op"] == OP and receipt["job_id"] == batch["batch_id"] and
            receipt["output"] == "compute_jobs/" + batch["batch_id"] + "/ocr_batch.json",
            "BATCH_COMMIT_IDENTITY")
    integer(receipt["bytes"], 1, MAX_ENVELOPE, "BATCH_ENVELOPE_LIMIT")
    require(receipt["bytes"] == len(raw) and
            receipt["sha256"] == hashlib.sha256(raw).hexdigest(), "BATCH_COMMIT_INTEGRITY")

@dataclass(frozen=True)
class BatchPorts:
    validate_frame: object
    validate_input: object
    create_factory: object
    execute_one: object
    verify_one: object
    claim_batch: object
    record_progress: object
    commit_batch: object

def execute_batch(batch, ports, *, available_bytes, clock=time.monotonic,
                  now_utc=utcnow, node="NF-WORKER01"):
    """Run only after native claim. Callbacks must honor the injected supervisor.

    claim_batch receives the immutable full spec and must atomically query/claim
    the native ledger, atomically covering batch_id AND all individual request_ids
    in the same namespace as single-PNG jobs and other batches. A NEW response must
    also include ordered request_claims=[{'request_id':..., 'state':'CLAIMED_NEW'}].
    No partial native claim is allowed; callback ambiguity requires reconciliation.
    Existing/uncertain claims require owner reconciliation, never local fallback.
    record_progress must return only after its native durable write.
    commit_batch(batch, document, raw) atomically persists the exact envelope AND
    commits the native terminal state, then returns the typed output receipt.
    No new journal/transport is created here. Hard 60 s/1 GiB is external.
    """
    began, started_utc = clock(), now_utc()
    frozen, completed, attempts = None, [], []
    uncommitted, last_result = None, None
    phase, current, inflight, claimed, prior_uncertain = "contract", None, False, False, True
    factory_count, total_output = 0, 0
    def gate():
        require(clock()-began < LIFETIME_SECONDS, "BATCH_LIFETIME_EXPIRED")
        free = available_bytes()
        require(type(free) is int and free >= RESERVE_BYTES+OPERATION_BYTES, "BATCH_RAM_ADMISSION")
    def failed(error):
        known_id = frozen["batch_id"] if frozen else None
        return dict(status="BATCH_INCOMPLETE" if claimed else "BATCH_DEFERRED", accepted=False,
                    batch_id=known_id, local_fallback_allowed=False,
                    execution_outcome_uncertain=bool(prior_uncertain or inflight or phase in {"claim","journal","commit"}),
                    completed_count=len(completed), items=clone(completed),
                    attempted_sequences=list(attempts), failed_sequence=current,
                    uncommitted_item=clone(uncommitted), last_unverified_result=clone(last_result),
                    phase=phase, error_type=type(error).__name__, error_code=safe_error(error),
                    elapsed_seconds=clock()-began, factory_instances_created=factory_count,
                    result=None, transport_confirmation="requires_official_wrapper")
    try:
        frozen = validate_batch(clone(batch), validate_frame=ports.validate_frame)
        # Query existing state before resource/input/factory failures can occur.
        phase = "claim"
        claim = ports.claim_batch(clone(frozen))
        require(type(claim) is dict and claim.get("batch_id") == frozen["batch_id"],
                "BATCH_CLAIM_IDENTITY")
        require(claim.get("state") == "CLAIMED_NEW", "BATCH_EXISTING_OR_UNCERTAIN_CLAIM")
        expected_claims = [{"request_id": digest(item["spec"]), "state": "CLAIMED_NEW"}
                           for item in frozen["items"]]
        require(claim.get("request_claims") == expected_claims,
                "BATCH_INDIVIDUAL_CLAIMS_REQUIRED")
        claimed, prior_uncertain = True, False
        gate()
        require(-5 <= timestamp(now_utc())-timestamp(frozen["requested_utc"]) <= 300,
                "BATCH_REQUEST_STALE")
        phase = "input_preflight"
        for item in frozen["items"]:
            current = item["sequence"]
            spec = clone(item["spec"])
            ports.validate_input(spec)
            require(canonical(spec) == canonical(item["spec"]), "BATCH_SPEC_MUTATED_DURING_PREFLIGHT")
            gate()
        current = None
        phase = "factory"
        factory = ports.create_factory(max_requests=len(frozen["items"]), max_seconds=LIFETIME_SECONDS)
        factory_count += 1
        require(callable(factory), "BATCH_FACTORY_CONTRACT")
        gate()
        for item in frozen["items"]:
            current = item["sequence"]
            spec = clone(item["spec"])
            phase = "input_recheck"
            ports.validate_input(spec)  # execute_one must also verify the actual bytes it consumes.
            require(canonical(spec) == canonical(item["spec"]), "BATCH_SPEC_CHANGED_BEFORE_EXECUTE")
            gate()
            phase = "journal"
            ports.record_progress(dict(kind="FRAME_STARTED", batch_id=frozen["batch_id"],
                                       sequence=current, request_id=digest(spec)))
            gate()
            attempts.append(current)
            phase, inflight = "execute", True
            receipt = ports.execute_one(spec, factory)  # owner explicitly passes engine_factory=factory.
            require(canonical(spec) == canonical(item["spec"]), "BATCH_SPEC_MUTATED_DURING_EXECUTE")
            check_receipt(spec, receipt, node)
            last_result = clone(receipt)
            gate()
            phase = "verify"
            receipt_before_verify = canonical(receipt)
            document = ports.verify_one(spec, receipt)
            require(canonical(receipt) == receipt_before_verify, "BATCH_RECEIPT_MUTATED_DURING_VERIFY")
            check_receipt(spec, receipt, node)
            require(canonical(spec) == canonical(item["spec"]), "BATCH_SPEC_MUTATED_DURING_VERIFY")
            check_document(spec, document)
            total_output += receipt["bytes"]
            require(total_output <= MAX_TOTAL_OUTPUT, "BATCH_TOTAL_OUTPUT_LIMIT")
            gate()
            uncommitted = item_summary(item, receipt)
            phase = "journal"
            ports.record_progress(dict(kind="FRAME_VERIFIED", batch_id=frozen["batch_id"],
                                       item=clone(uncommitted)))
            completed.append(uncommitted)
            uncommitted, last_result, inflight = None, None, False
            gate()
        phase, current = "commit", None
        document = dict(schema=1, op=OP, batch_id=frozen["batch_id"], node=node,
                        status="BATCH_COMPLETE", accepted=True, local_fallback_allowed=False,
                        execution_outcome_uncertain=False, completed_count=len(completed),
                        items=clone(completed), started_utc=started_utc, completed_utc=now_utc())
        raw = canonical(document)
        require(len(raw) <= MAX_ENVELOPE, "BATCH_ENVELOPE_LIMIT")
        result = ports.commit_batch(clone(frozen), clone(document), raw)
        check_envelope_receipt(frozen, result, raw, node)
        gate()
        return dict(status="BATCH_COMPLETE", accepted=True, batch_id=frozen["batch_id"],
                    local_fallback_allowed=False, execution_outcome_uncertain=False,
                    completed_count=len(completed), items=clone(completed), document=document,
                    result=clone(result), elapsed_seconds=clock()-began,
                    factory_instances_created=factory_count,
                    transport_confirmation="requires_official_wrapper")
    except Exception as error:
        return failed(error)

class BatchDeferred(RuntimeError):
    local_fallback_allowed = False
    execution_outcome_uncertain = True

def strict_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, "BATCH_DUPLICATE_JSON_KEY")
            value[key] = item
        return value
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("BATCH_NONFINITE_JSON")))

def consume_batch_response(batch, response, *, validate_frame, read_bytes, verify_one,
                           expected_node="NF-WORKER01"):
    """Principal seam: require a real batch ACK, then verify every output in order.

    read_bytes(relative_path,max_bytes) uses the already-authorized official share.
    verify_one(spec, per_frame_receipt) verifies bytes/hash and the full current
    public document contract; it must not fabricate separate per-frame ACKs.
    Any exception or partial/uncertain envelope raises BatchDeferred with local
    fallback forbidden. This function neither dispatches nor grants permission.
    """
    try:
        frozen = validate_batch(clone(batch), validate_frame=validate_frame)
        require(type(response) is dict and response.get("status") == "ACK_COMPLETE" and
                response.get("remote_execution_confirmed") is True, "BATCH_ACK_REQUIRED")
        receipt = response.get("result")
        require(type(receipt) is dict and set(receipt) == RECEIPT_KEYS, "BATCH_ENVELOPE_RECEIPT")
        integer(receipt["bytes"], 1, MAX_ENVELOPE, "BATCH_ENVELOPE_LIMIT")
        expected_path = "compute_jobs/" + frozen["batch_id"] + "/ocr_batch.json"
        require(receipt["output"] == expected_path, "BATCH_ENVELOPE_PATH")
        raw = read_bytes(expected_path, MAX_ENVELOPE+1)
        require(type(raw) is bytes, "BATCH_ENVELOPE_BYTES")
        check_envelope_receipt(frozen, receipt, raw, expected_node)
        document = strict_json(raw)
        require(type(document) is dict and type(document.get("schema")) is int and document.get("schema") == 1 and
                document.get("op") == OP and document.get("batch_id") == frozen["batch_id"] and
                document.get("node") == expected_node and document.get("status") == "BATCH_COMPLETE" and
                document.get("accepted") is True and document.get("execution_outcome_uncertain") is False and
                document.get("local_fallback_allowed") is False, "BATCH_NOT_COMPLETE")
        began = timestamp(document.get("started_utc"))
        ended = timestamp(document.get("completed_utc"))
        requested = timestamp(frozen["requested_utc"])
        require(requested-5 <= began <= ended <= requested+300 and ended-began <= 60,
                "BATCH_OUTPUT_TIMESTAMP")
        items = document.get("items")
        require(type(items) is list and type(document.get("completed_count")) is int and
                len(items) == document["completed_count"] == len(frozen["items"]), "BATCH_PARTIAL_OUTPUT")
        validated, total = [], 0
        for expected, observed in zip(frozen["items"], items):
            spec = clone(expected["spec"])
            require(type(observed) is dict and "result" in observed, "BATCH_OUTPUT_ITEM")
            check_receipt(spec, observed["result"], expected_node)
            require(canonical(observed) == canonical(item_summary(expected, observed["result"])),
                    "BATCH_OUTPUT_ORDER_OR_BINDING")
            total += observed["result"]["bytes"]
            require(total <= MAX_TOTAL_OUTPUT, "BATCH_TOTAL_OUTPUT_LIMIT")
            receipt_before_verify = canonical(observed["result"])
            frame_document = clone(verify_one(spec, observed["result"]))
            require(canonical(observed["result"]) == receipt_before_verify,
                    "BATCH_RECEIPT_MUTATED_IN_CONSUMER")
            check_receipt(spec, observed["result"], expected_node)
            require(canonical(spec) == canonical(expected["spec"]), "BATCH_SPEC_MUTATED_IN_CONSUMER")
            check_document(spec, frame_document)
            validated.append(dict(sequence=expected["sequence"], frame_id=spec["frame_id"],
                                  request_id=digest(spec), document=frame_document))
        return dict(status="BATCH_ACCEPTED", accepted=True, batch_id=frozen["batch_id"],
                    items=validated, local_fallback_allowed=False, execution_outcome_uncertain=False)
    except Exception as error:
        raise BatchDeferred(type(error).__name__ + ":" + safe_error(error)) from error
