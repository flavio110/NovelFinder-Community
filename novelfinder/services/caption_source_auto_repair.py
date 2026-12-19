"""Automatic, evidence-bound source repair. No inference and no human receipt.

Use caption_source_native for admission and application. This implementation
is isolated for review; no live writer has been changed. Evidence stays local.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from array import array
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import unicodedata
import sys
import tempfile
import uuid
import wave
from typing import Any, Callable

from .caption_integrity import CAPTION_INTEGRITY_VERSION, caption_integrity_flags

POLICY = "caption-source-repair-two-asr-exact-v2"
FILES = ("transcript.txt", "transcript.segments.json", "transcription_quality.json")
RECEIPT = "transcript.source_repair.json"
PENDING = ".caption_source_repair.pending.json"
ARCHIVE = "source_repair_archive"
IO_POLICY = "caption-source-transaction-io-v4"
_IO_CONTEXT = ContextVar("caption_source_transaction_io", default=None)
STAGES = ("translation", "translation_quality", "dubbing", "multilingual_media", "final_validation", "learning", "publication")
HUMAN_FLAGS = ("human_reviewed", "human_audio_checked", "human_text_verified", "human_timing_verified")
MIN_WORD = .85
MEAN_WORD = .90
MIN_LOGPROB = -.4
MAX_NO_SPEECH = .20
MIN_COVERAGE = .90
_HEX = re.compile(r"^[0-9a-f]{64}$")
_NUMBER = re.compile(r"[0-9]+(?:[.,:/%+\-][0-9]+)*|[零〇一二三四五六七八九十百千万萬亿億两兩]+")
_NEGATION = re.compile(r"[不没無无未别非勿莫]")


class SourceRepairError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _need(condition: Any, code: str) -> None:
    if not condition:
        raise SourceRepairError(code)


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _sha(value: bytes) -> str:
    return sha256(value).hexdigest()


def _file_sha(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _path(root: Path, relative: str) -> Path:
    selected = Path(relative)
    _need(not selected.is_absolute() and ".." not in selected.parts and relative != "", "PATH_ESCAPE")
    target = root / selected
    _need(not target.is_symlink() and target.resolve().is_relative_to(root.resolve()), "PATH_ESCAPE")
    for parent in target.parents:
        if parent == root:
            break
        _need(not parent.is_symlink(), "PATH_ESCAPE")
    return target


def _object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise SourceRepairError("JSON_UNREADABLE") from exc
    _need(isinstance(value, dict), "JSON_NOT_OBJECT")
    return value


def _durable_create(path: Path, value: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _atomic(path: Path, value: bytes) -> None:
    scope = _IO_CONTEXT.get()
    if scope is not None:
        matches = [name for name, (target, expected) in scope["values"].items()
                   if target == path and expected == value]
        _need(bool(matches), "UNDECLARED_TRANSACTION_WRITE")
        temp = _owned_temporary(scope, matches[0], value)
        # Its exact operation, transaction, expected hash and bytes are already
        # described by the durable immutable intent. Keep an interrupted file.
        _durable_create(temp, value)
        os.replace(temp, path)
        return
    # Bootstrap only: before PENDING is installed no source/archive/catalog
    # mutation is allowed. An interrupted unreferenced bootstrap file conveys
    # no authority and is never accepted or deleted by suffix matching.
    fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".source-repair-", suffix=".tmp")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        # Only our still-open-at-entry temporary output; never an original or
        # historical archive. Power-loss leftovers have unique names and cannot
        # block a later recovery write.
        temp.unlink(missing_ok=True)


def _owned_temporary(scope, operation, value):
    journal = scope["journal"]
    folder = _path(scope["root"], ARCHIVE + "/" + journal["revision"] + "/.io/" + journal["transaction_id"])
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (operation + "." + _sha(value) + "." + uuid.uuid4().hex + ".tmp")


def _prepared_marker(journal):
    return {"protocol": IO_POLICY, "revision": journal["revision"],
            "transaction_id": journal["transaction_id"], "intent_sha256": _sha(_json_bytes(journal))}


def _validate_transaction_intent(journal, plan):
    _need(journal.get("io_protocol") == IO_POLICY and journal.get("protocol") == POLICY
          and bool(re.fullmatch(r"[0-9a-f]{32}", str(journal.get("transaction_id", ""))))
          and journal.get("revision") == plan.get("revision")
          and journal.get("preparing_plan") == plan and journal.get("baseline") == plan.get("baseline")
          and journal.get("dependent_artifacts") == plan.get("dependent_artifacts")
          and _sha(_json_bytes({k: v for k, v in plan.items() if k != "revision"})) == plan.get("revision"),
          "TRANSACTION_INTENT_INVALID")
    intent = journal.get("native_catalog_intent")
    _need(isinstance(intent, dict) and journal.get("native_catalog_sha256") == _sha(_json_bytes(intent)),
          "CATALOG_ROLLBACK_JOURNAL_CHANGED")
    return journal


def _io_values(root, journal, original):
    root = Path(root); plan = journal["preparing_plan"]
    _validate_transaction_intent(journal, plan)
    outputs = _outputs(plan, original)
    _need({name: _sha(value) for name, value in outputs.items()} == journal.get("output_hashes"), "JOURNAL_INVALID")
    from .caption_source_native import validate_catalog_intent
    validate_catalog_intent(plan, journal["native_catalog_intent"], _fingerprint(outputs))
    archive = _path(root, ARCHIVE + "/" + journal["revision"])
    receipt = _source_receipt_body(plan, outputs, _sha(_json_bytes(plan)))
    receipt["transaction_intent_sha256"] = _sha(_json_bytes(journal))
    receipt["native_catalog_invalidation"] = {"revision": plan["revision"],
        "journal_sha256": journal["native_catalog_sha256"], "invalidated_stages": list(STAGES), "database": "full_cycle.sqlite"}
    values = {"prepared": (archive / "prepared.json", _json_bytes(_prepared_marker(journal))),
              "catalog": (archive / "native_catalog.json", _json_bytes(journal["native_catalog_intent"])),
              "receipt": (root / RECEIPT, _json_bytes(receipt)),
              "commit": (archive / "commit.json", _json_bytes({"receipt_sha256": _sha(_json_bytes(receipt))}))}
    values.update({"source" + str(i): (root / name, outputs[name]) for i, name in enumerate(FILES)})
    values.update({"restore" + str(i): (root / name, original[name]) for i, name in enumerate(FILES) if original[name] is not None})
    return values


@contextmanager
def transaction_io(root, journal, original):
    scope = {"root": Path(root), "journal": journal, "values": _io_values(root, journal, original)}
    token = _IO_CONTEXT.set(scope)
    try: yield scope
    finally: _IO_CONTEXT.reset(token)


def _prepared(root, journal):
    path = _path(Path(root), ARCHIVE + "/" + journal["revision"] + "/prepared.json")
    if not path.exists(): return False
    expected = _json_bytes(_prepared_marker(journal)); raw = path.read_bytes()
    _need(expected.startswith(raw), "PREPARATION_MARKER_CHANGED")
    return raw == expected


def _owned_io_files(root, archive, journal, original, *, rollback_record=None, allowed_operations=None):
    values = _io_values(root, journal, original)
    if rollback_record is not None: values["rollback"] = (archive / "rollback.json", _json_bytes(rollback_record))
    folder = _path(archive, ".io")
    if not folder.exists(): return {}
    _need(folder.is_dir(), "UNKNOWN_TRANSACTION_TEMPORARY")
    entries = list(folder.iterdir())
    _need(all(p.name == journal["transaction_id"] and p.is_dir() and not p.is_symlink() for p in entries), "UNKNOWN_TRANSACTION_TEMPORARY")
    files = list(entries[0].iterdir()) if entries else []
    _need(len(files) <= 512, "TRANSACTION_TEMPORARY_LIMIT")
    result = {}
    for path in files:
        parts = path.name.split(".")
        _need(path.is_file() and not path.is_symlink() and len(parts) == 4 and parts[3] == "tmp"
              and bool(_HEX.fullmatch(parts[1])) and bool(re.fullmatch(r"[0-9a-f]{32}", parts[2])), "UNKNOWN_TRANSACTION_TEMPORARY")
        operation = parts[0]
        _need(allowed_operations is None or operation in allowed_operations, "UNKNOWN_TRANSACTION_TEMPORARY")
        if operation == "rollback" and rollback_record is None:
            continue  # Checked against the final record after its non-temp inventory is assembled.
        _need(operation in values, "UNKNOWN_TRANSACTION_TEMPORARY")
        expected = values[operation][1]
        _need(parts[1] == _sha(expected) and expected.startswith(path.read_bytes()), "TRANSACTION_TEMPORARY_CHANGED")
        result[path.relative_to(archive).as_posix()] = _file_sha(path)
    return result


def preserve_interrupted_output(operation):
    """Move only an intended prefix; it is evidence of interruption, not commit."""
    scope = _IO_CONTEXT.get()
    _need(scope is not None and operation in scope["values"], "TRANSACTION_IO_REQUIRED")
    path, expected = scope["values"][operation]
    _need(not path.is_symlink(), "TRANSACTION_OUTPUT_CHANGED")
    if not path.exists(): return "missing"
    raw = path.read_bytes()
    if raw == expected: return "complete"
    _need(expected.startswith(raw), "TRANSACTION_OUTPUT_CHANGED")
    os.replace(path, _owned_temporary(scope, operation, expected))
    return "interrupted_preserved"


def validate_archive_members(archive, hashes, plan, journal):
    """Do not close rollback around an unowned file, even with a .tmp suffix."""
    directories = {"original", "evidence", "derived", ".io", ".io/" + journal["transaction_id"]}
    names = list(hashes)
    names.extend("derived/" + Path(entry["path"]).as_posix()
                 for entries in plan["dependent_artifacts"].values() for entry in entries)
    for name in names: directories.update(p.as_posix() for p in Path(name).parents if str(p) != ".")
    pending = [archive]; count = 0
    while pending:
        for path in pending.pop().iterdir():
            count += 1; relative = path.relative_to(archive).as_posix()
            _need(count <= len(hashes) + len(directories) and not path.is_symlink(), "UNKNOWN_ARCHIVE_MEMBER")
            if path.is_dir():
                _need(relative in directories, "UNKNOWN_ARCHIVE_MEMBER"); pending.append(path)
            else:
                _need(relative in hashes, "UNKNOWN_ARCHIVE_MEMBER")
                _need(_file_sha(path) == hashes[relative], "ROLLBACK_ARCHIVE_CHANGED")


def _fingerprint(raw: dict[str, bytes | None]) -> str:
    digest = sha256()
    for name in FILES[:2]:
        digest.update(name.encode()); digest.update(b"\0")
        digest.update(raw[name] or b""); digest.update(b"\0")
    return digest.hexdigest()


def _files(root: Path) -> dict[str, bytes | None]:
    _need(root.is_dir() and not root.is_symlink(), "ANALYSIS_ROOT_INVALID")
    result = {name: (_path(root, name).read_bytes() if _path(root, name).is_file() else None) for name in FILES}
    _need(all(result[name] is not None for name in FILES[:2]), "SOURCE_FILES_MISSING")
    return result


def _snapshot(root: Path, raw: dict[str, bytes | None], media_digest: Callable[[Path], str] | None = None) -> dict[str, Any]:
    media = _path(root, "source.mp4")
    _need(media.is_file() and media.stat().st_size > 0, "MEDIA_MISSING")
    return {"files": {k: _sha(v) if v is not None else None for k, v in raw.items()},
            "source_fingerprint": _fingerprint(raw), "media_sha256": (media_digest or _file_sha)(media),
            "media_size": media.stat().st_size}


def _rows(raw: dict[str, bytes | None]) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    try:
        source = json.loads(raw[FILES[1]])
        rows = source["segments"]
        indexed = {r["id"]: r for r in rows}
        valid = bool(rows) and len(indexed) == len(rows) and all(
            type(k) is int and k > 0 and isinstance(r["text"], str)
            and math.isfinite(float(r["start"])) and math.isfinite(float(r["end"]))
            and 0 <= float(r["start"]) < float(r["end"]) for k, r in indexed.items())
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise SourceRepairError("SOURCE_STRUCTURE_INVALID") from exc
    _need(valid, "SOURCE_STRUCTURE_INVALID")
    return source, indexed


def _required(rows: dict[int, dict[str, Any]]) -> list[int]:
    return sorted(k for k, r in rows.items() if caption_integrity_flags(
        r["text"], duration_seconds=float(r["end"]) - float(r["start"])))


def _number(value: Any) -> float:
    _need(type(value) in (int, float) and math.isfinite(value), "NONFINITE_EVIDENCE")
    return float(value)


def _span(row: dict[str, Any]) -> tuple[float, float]:
    a, b = _number(row["start"]), _number(row["end"])
    _need(0 <= a < b, "EVIDENCE_INTERVAL_INVALID")
    return a, b


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0., min(a[1], b[1]) - max(a[0], b[0]))


def _coverage(spans: list[tuple[float, float]], target: tuple[float, float]) -> float:
    end, total = target[0], 0.
    for a, b in sorted(spans):
        left, right = max(target[0], a, end), min(target[1], b)
        if right > left:
            total += right - left
            end = right
    return total / (target[1] - target[0])


def _literal(text: str) -> str:
    # Never use pinyin. Keep signs, decimal points, slashes and numeric commas.
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if not c.isspace() and c not in "。！？!?“”‘’\"")


def _evidence(root: Path, path: Path, baseline: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    _need(not path.is_symlink(), "EVIDENCE_SYMLINK")
    doc = _object(path)
    _need(doc.get("protocol") == "caption-source-repair-evidence-v1", "EVIDENCE_PROTOCOL")
    _need(doc.get("source_fingerprint_before") == doc.get("source_fingerprint_after") == baseline["source_fingerprint"], "EVIDENCE_SOURCE_STALE")
    _need(doc.get("source_sidecar_sha256") == baseline["files"][FILES[1]], "EVIDENCE_SOURCE_STALE")
    _need(doc.get("media_sha256") == baseline["media_sha256"], "EVIDENCE_MEDIA_STALE")
    artifacts = doc.get("artifacts", {})
    _need(isinstance(artifacts, dict), "EVIDENCE_ARTIFACTS_INVALID")
    for rel, digest in artifacts.items():
        _need(bool(_HEX.fullmatch(str(digest))) and _file_sha(_path(path.parent, rel)) == digest, "EVIDENCE_ARTIFACT_CHANGED")
    verified_activity = {}
    for activity in doc.get("audio_activity", []):
        audio_rel, vad_rel = activity["audio_artifact"], activity["vad_artifact"]
        _need(artifacts.get(audio_rel) == activity.get("audio_sha256") and vad_rel in artifacts, "AUDIO_ACTIVITY_UNBOUND")
        audio = _path(path.parent, audio_rel)
        _need(audio.stat().st_size <= 8_000_000, "AUDIO_ACTIVITY_TOO_LARGE")
        cue = _span(activity); origin = _number(activity["audio_excerpt_start"])
        _need(origin <= cue[0], "AUDIO_ACTIVITY_OUTSIDE_CLIP")
        with wave.open(str(audio), "rb") as wav:
            _need(wav.getnchannels() == 1 and wav.getsampwidth() == 2 and wav.getframerate() == 16000, "AUDIO_ACTIVITY_FORMAT")
            start_frame = round((cue[0] - origin) * 16000)
            count = round((cue[1] - cue[0]) * 16000)
            _need(start_frame + count <= wav.getnframes(), "AUDIO_ACTIVITY_OUTSIDE_CLIP")
            wav.setpos(start_frame); samples = array("h", wav.readframes(count))
        if sys.byteorder != "little": samples.byteswap()
        _need(len(samples) == count and count > 0, "AUDIO_ACTIVITY_PARTIAL")
        rms = math.sqrt(sum(value * value for value in samples) / count) / 32768
        rms_dbfs = 20 * math.log10(rms) if rms > 0 else -200.
        vad = _object(_path(path.parent, vad_rel))
        vad_rows = [r for r in vad.get("segments", []) if r.get("segment_id") == activity["segment_id"]]
        _need(vad.get("protocol") == "caption_offline_speech_activity_triage_v1"
              and vad.get("source_sha256") == baseline["files"][FILES[1]] and len(vad_rows) == 1, "VAD_PROVENANCE_INVALID")
        vad_row = vad_rows[0]
        _need(vad_row.get("cue_span_seconds") == list(cue)
              and vad_row.get("audio_excerpt_sha256") == artifacts[audio_rel], "VAD_PROVENANCE_INVALID")
        peak = _number(vad_row["cue_speech_probability_max"])
        _need(0 <= peak <= 1 and abs(_number(activity["rms_dbfs"]) - rms_dbfs) <= .2
              and activity.get("vad_peak") == peak, "AUDIO_ACTIVITY_METRICS_CHANGED")
        verified_activity[activity["segment_id"]] = {"sample_count": count, "rms_dbfs": rms_dbfs, "vad_peak": peak}
    doc["_verified_audio_activity"] = verified_activity
    reports = doc.get("asr_reports")
    _need(isinstance(reports, list) and len(reports) == 2, "TWO_ASR_REPORTS_REQUIRED")
    identities = []
    for report in reports:
        identity = report.get("model_artifact_sha256", "")
        _need(bool(_HEX.fullmatch(identity)), "MODEL_IDENTITY_UNBOUND")
        identities.append(identity)
        windows = report.get("windows")
        _need(report.get("verified") is True and report.get("offline") is True
              and report.get("engine") == "faster_whisper" and report.get("status") == "complete"
              and report.get("media_sha256") == baseline["media_sha256"]
              and isinstance(windows, list) and bool(windows)
              and type(report.get("requested_windows")) is int
              and report["requested_windows"] == report.get("completed_windows") == len(windows), "ASR_COLLECTION_INCOMPLETE")
        for window in windows:
            bounds = _span(window)
            _need(window.get("status") == "complete" and isinstance(window.get("segments"), list), "ASR_WINDOW_INCOMPLETE")
            for segment in window["segments"]:
                a, b = _span(segment)
                _need(bounds[0] <= a < b <= bounds[1] and isinstance(segment.get("text"), str), "ASR_OUTSIDE_WINDOW")
                _need(-100 <= _number(segment["avg_logprob"]) <= 0
                      and 0 <= _number(segment["no_speech_prob"]) <= 1, "ASR_SCORE_INVALID")
                for word in segment.get("words", []):
                    left, right = _span(word)
                    _need(a <= left < right <= b and 0 <= _number(word["probability"]) <= 1
                          and isinstance(word.get("text"), str), "WORD_EVIDENCE_INVALID")
    _need(len(set(identities)) == 2, "MODELS_NOT_INDEPENDENT")
    return doc, reports


def _segments(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for window in report["windows"] for row in window["segments"]]


def _visual_proof(evidence: dict[str, Any], sid: int, original: str) -> bool:
    proofs = [r for r in evidence.get("visual_records", []) if r.get("segment_id") == sid]
    if len(proofs) != 1:
        return False
    p = proofs[0]
    if (p.get("source_text_sha256") != _sha(original.encode())
            or p.get("media_sha256") != evidence["media_sha256"]
            or p.get("frame_sha256") not in evidence.get("artifacts", {}).values()):
        return False
    recognized = p.get("ocr", [])
    tokens = sorted(_NUMBER.findall(_literal(original)))
    return bool(len(recognized) == 2 and len({r.get("engine") for r in recognized}) == 2
                and all(r.get("region") == "visual_overlay" and _number(r.get("confidence")) >= .90
                        and sorted(r.get("numeric_tokens", [])) == tokens for r in recognized))


def _speech_proof(original: dict[str, Any], change: dict[str, Any], evidence: dict[str, Any], reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    target = str(change.get("text") or "").strip()
    bounds, old = _span(change), _span(original)
    _need(bool(target) and not caption_integrity_flags(target, duration_seconds=bounds[1] - bounds[0]), "PROPOSED_SOURCE_ANOMALOUS")
    _need(_NEGATION.findall(_literal(original["text"])) == _NEGATION.findall(_literal(target)), "NEGATION_CHANGED")
    if _NUMBER.findall(_literal(original["text"])) != _NUMBER.findall(_literal(target)):
        _need(_visual_proof(evidence, original["id"], original["text"]), "NUMERIC_CONTENT_NOT_DISCRIMINATED")
    first_words = []
    for report in reports:
        spans = [_span(w) for w in report["windows"]]
        _need(_coverage(spans, old) >= .999999 and _coverage(spans, bounds) >= .999999, "EVIDENCE_WINDOW_PARTIAL")
        words = []
        for line in _segments(report):
            if not (_overlap(_span(line), bounds) or _overlap(_span(line), old)):
                continue
            _need(isinstance(line.get("words"), list) and bool(line["words"]), "TIMED_WORDS_MISSING")
            _need(_number(line["avg_logprob"]) >= MIN_LOGPROB and _number(line["no_speech_prob"]) <= MAX_NO_SPEECH, "ASR_CONFIDENCE_LOW")
            for word in line["words"]:
                span = _span(word)
                if _overlap(span, bounds) or _overlap(span, old):
                    _need(span[0] >= bounds[0] - .10 and span[1] <= bounds[1] + .10, "SPEECH_DROPPED_BY_TIMING")
                    words.append(word)
        # Repeated overlapping extraction windows cannot duplicate a word.
        unique = {}
        for word in words:
            key = (float(word["start"]), float(word["end"]), word["text"])
            _need(key not in unique or unique[key] == word, "DUPLICATE_WORD_EVIDENCE_CONFLICT")
            unique[key] = word
        words = sorted(unique.values(), key=lambda w: (w["start"], w["end"]))
        _need(bool(words) and _literal("".join(w["text"] for w in words)) == _literal(target), "HANZI_OR_CONTENT_DISAGREEMENT")
        probabilities = [_number(w["probability"]) for w in words]
        _need(min(probabilities) >= MIN_WORD and sum(probabilities) / len(probabilities) >= MEAN_WORD, "WORD_CONFIDENCE_LOW")
        _need(_coverage([_span(w) for w in words], bounds) >= MIN_COVERAGE, "SPEECH_COVERAGE_LOW")
        if not first_words:
            first_words = deepcopy(words)
    return first_words


def _absence_proof(original: dict[str, Any], evidence: dict[str, Any], reports: list[dict[str, Any]]) -> None:
    cue = _span(original)
    _need(not re.search(r"[\u3400-\u9fffA-Za-z]", original["text"]), "LEXICAL_SOURCE_CANNOT_BE_EXCLUDED")
    for report in reports:
        _need(_coverage([_span(w) for w in report["windows"]], cue) >= .999999, "EVIDENCE_WINDOW_PARTIAL")
        # Any raw ASR hypothesis denies absence, including low-confidence ones.
        _need(not any(_overlap(_span(line), cue) > 0 for line in _segments(report)), "SPEECH_ABSENCE_UNPROVEN")
    activity = [r for r in evidence.get("audio_activity", []) if r.get("segment_id") == original["id"]]
    _need(len(activity) == 1, "AUDIO_ACTIVITY_MISSING")
    row = activity[0]
    measured = evidence.get("_verified_audio_activity", {}).get(original["id"], {})
    _need(_span(row) == cue and row.get("media_sha256") == evidence["media_sha256"]
          and row.get("audio_sha256") in evidence.get("artifacts", {}).values(), "AUDIO_ACTIVITY_UNBOUND")
    _need(measured and _number(measured.get("vad_peak")) <= .02 and _number(measured.get("rms_dbfs")) <= -50
          and row.get("sample_rate") == 16000
          and type(row.get("sample_count")) is int
          and row["sample_count"] == measured["sample_count"], "SILENCE_NOT_ESTABLISHED")


def _dependency_manifest(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    _need(set(manifest) == set(STAGES), "DEPENDENCY_CATALOG_INCOMPLETE")
    seen = set()
    for entries in manifest.values():
        _need(isinstance(entries, list), "DEPENDENCY_CATALOG_INVALID")
        for entry in entries:
            rel = entry["path"]
            _need(rel not in seen and rel not in (*FILES, "source.mp4", RECEIPT, PENDING)
                  and Path(rel).parts[0] != ARCHIVE, "DEPENDENCY_CATALOG_INVALID")
            seen.add(rel)
            path = _path(root, rel)
            _need(path.is_file() and _file_sha(path) == entry.get("sha256"), "DEPENDENCY_CHANGED")
    return deepcopy(manifest)


def _candidate(source: dict[str, Any], rows: dict[int, dict[str, Any]], evidence: dict[str, Any], reports: list[dict[str, Any]], changes: list[dict[str, Any]]) -> tuple[dict[str, Any], list[int], list[int], list[dict[str, Any]]]:
    required = _required(rows)
    _need(isinstance(changes, list) and all(isinstance(r, dict) and type(r.get("id")) is int for r in changes), "DECISION_IDS_INVALID")
    indexed = {r["id"]: r for r in changes}
    _need(len(indexed) == len(changes) and set(indexed).issubset(required), "DECISION_IDS_INVALID")
    result_rows, excluded, pending, accepted = deepcopy(rows), [], [], []
    for sid in required:
        change = indexed.get(sid)
        if change is None:
            pending.append({"id": sid, "code": "DECISION_MISSING"}); continue
        try:
            if change.get("action") == "replace_spoken":
                words = _speech_proof(rows[sid], change, evidence, reports)
                candidate = {**deepcopy(rows[sid]), "text": str(change["text"]).strip(),
                             "start": float(change["start"]), "end": float(change["end"]),
                             "words": words, **{flag: False for flag in HUMAN_FLAGS}, "caption_integrity_flags": [],
                             "caption_integrity_review_required": False,
                             "confidence_is_source_prior": False,
                             "confidence": min(w["probability"] for w in words), "low_confidence": False}
                for other_id, other in rows.items():
                    if other_id != sid:
                        _need(_overlap(_span(candidate), _span(other)) <= _overlap(_span(rows[sid]), _span(other)) + .001, "NEW_NEIGHBOUR_COLLISION")
                result_rows[sid] = candidate
            elif change.get("action") == "exclude_non_speech":
                _absence_proof(rows[sid], evidence, reports)
                excluded.append(deepcopy(rows[sid])); del result_rows[sid]
            else:
                raise SourceRepairError("DECISION_INCONCLUSIVE")
            accepted.append(sid)
        except (SourceRepairError, KeyError, TypeError, ValueError, OverflowError) as exc:
            pending.append({"id": sid, "code": exc.code if isinstance(exc, SourceRepairError) else "EVIDENCE_MALFORMED"})
    candidate = deepcopy(source)
    candidate["segments"] = [result_rows[r["id"]] for r in source["segments"] if r["id"] in result_rows]
    candidate["excluded_non_speech_segments"] = excluded
    return candidate, required, accepted, pending


def prepare_plan(analysis_dir: Path | str, evidence_path: Path | str, changes: list[dict[str, Any]], dependent_artifacts: dict[str, Any], *, native_catalog: dict[str, Any] | None = None, _media_digest: Callable[[Path], str] | None = None) -> dict[str, Any]:
    """Read-only plan. Every current anomaly needs a supported decision."""
    root, evidence_path = Path(analysis_dir), Path(evidence_path)
    _need(not (root / PENDING).exists(), "SOURCE_TRANSACTION_PENDING")
    raw = _files(root); baseline = _snapshot(root, raw, _media_digest)
    source, rows = _rows(raw)
    evidence, reports = _evidence(root, evidence_path, baseline)
    candidate, required, accepted, pending = _candidate(source, rows, evidence, reports, changes)
    manifest = _dependency_manifest(root, dependent_artifacts)
    core = {"protocol": POLICY, "decision_mode": "automatic", **{k: False for k in HUMAN_FLAGS},
            "status": "ready" if required and not pending and not _required({r['id']: r for r in candidate['segments']}) else "pending",
            "baseline": baseline, "evidence_sha256": _file_sha(evidence_path),
            "required_ids": required, "accepted_ids": accepted, "pending": pending,
            "changes": deepcopy(changes), "candidate": candidate,
            "dependent_artifacts": manifest, "native_catalog": native_catalog, "dubbing_authorized": False, "publication_authorized": False}
    core["revision"] = _sha(_json_bytes(core))
    return core


def _outputs(plan: dict[str, Any], original: dict[str, bytes | None]) -> dict[str, bytes]:
    source = deepcopy(plan["candidate"])
    source.update({flag: False for flag in HUMAN_FLAGS})
    source.update(source_repair_revision=plan["revision"], source_repair_policy=POLICY,
                  source_repair_decision_mode="automatic", translation_revalidation_required=True,
                  caption_integrity_version=CAPTION_INTEGRITY_VERSION,
                  caption_integrity_anomaly_count=0, caption_integrity_review_required=False)
    for flag in ("shadow_only", "automatic_source_approved", "dubbing_authorized", "publication_authorized"):
        source.pop(flag, None)
    def timestamp(value: float) -> str:
        ms = round(value * 1000); hours, ms = divmod(ms, 3_600_000)
        minutes, ms = divmod(ms, 60_000); seconds, ms = divmod(ms, 1000)
        return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"
    lines = [f"# Idioma detectado: {source.get('language', 'zh')}", f"# Fonte: {source.get('source', '')}", ""]
    lines += [f"[{timestamp(float(r['start']))}] {r['text']}" for r in source["segments"]]
    quality = json.loads(original[FILES[2]]) if original[FILES[2]] else {}
    quality.update({flag: False for flag in HUMAN_FLAGS})
    quality.update(source=source.get("source"), segment_count=len(source["segments"]),
                   state="complete", successful=True, caption_integrity_version=CAPTION_INTEGRITY_VERSION,
                   caption_integrity_anomaly_count=0, caption_integrity_review_required=False,
                   source_repair_revision=plan["revision"], source_repair_decision_mode="automatic",
                   translation_revalidation_required=True, dubbing_authorized=False, publication_authorized=False)
    return {FILES[0]: ("\n".join(lines).strip() + "\n").encode(), FILES[1]: _json_bytes(source), FILES[2]: _json_bytes(quality)}


def _source_receipt_body(plan, outputs, plan_sha256):
    return {"protocol": POLICY, "status": "committed", "decision_mode": "automatic",
            **{k: False for k in HUMAN_FLAGS}, "revision": plan["revision"],
            "plan_sha256": plan_sha256, "evidence_sha256": plan["evidence_sha256"],
            "media_sha256": plan["baseline"]["media_sha256"], "new_source_fingerprint": _fingerprint(outputs),
            "output_hashes": {name: _sha(value) for name, value in outputs.items()},
            "invalidated_stages": list(STAGES), "previous_dependent_artifacts": plan["dependent_artifacts"],
            "dubbing_authorized": False, "publication_authorized": False}


def _rollback_record(archive, plan, original, journal):
    """Describe only fully known archive members after a verified rollback."""
    values = _io_values(archive.parent.parent, journal, original)
    hashes = {"plan.json": _sha(_json_bytes(plan)), "evidence/evidence.json": plan["evidence_sha256"],
              "transaction.json": _sha(_json_bytes(journal)), "prepared.json": _sha(values["prepared"][1])}
    hashes.update({"original/" + name: digest for name, digest in plan["baseline"]["files"].items() if digest is not None})
    evidence = _object(archive / "evidence" / "evidence.json")
    hashes.update({"evidence/" + Path(rel).as_posix(): digest for rel, digest in evidence.get("artifacts", {}).items()})
    for entries in plan["dependent_artifacts"].values():
        for entry in entries:
            relative = "derived/" + Path(entry["path"]).as_posix()
            if _path(archive, relative).exists(): hashes[relative] = entry["sha256"]
    if (archive / "native_catalog.json").exists():
        hashes["native_catalog.json"] = journal["native_catalog_sha256"]
    if (archive / "commit.json").exists():
        _need("native_catalog.json" in hashes, "ROLLBACK_COMMIT_CONFLICT")
        _need((archive / "commit.json").read_bytes() == values["commit"][1], "ROLLBACK_COMMIT_CONFLICT")
        hashes["commit.json"] = _sha(values["commit"][1])
    hashes.update(_owned_io_files(archive.parent.parent, archive, journal, original))
    for relative, digest in hashes.items():
        _need(_file_sha(_path(archive, relative)) == digest, "ROLLBACK_ARCHIVE_CHANGED")
    record = {"protocol": POLICY, "status": "rolled_back", "decision_mode": "automatic",
            **{k: False for k in HUMAN_FLAGS}, "revision": plan["revision"],
            "source_fingerprint": plan["baseline"]["source_fingerprint"], "archive_files_sha256": hashes,
            "transaction_intent_sha256": hashes["transaction.json"], "rollback_temporaries": "validated_against_this_record"}
    _owned_io_files(archive.parent.parent, archive, journal, original, rollback_record=record)
    return record


def apply_plan(analysis_dir: Path | str, evidence_path: Path | str, plan: dict[str, Any], *, admission: Any, finalize_catalog: Callable[..., dict[str, Any]], restore_catalog: Callable[..., None], finish_catalog: Callable[..., None], catalog_intent=None, fault_hook: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Apply only inside the native maintenance authority; no boolean admission."""
    root, evidence_path = Path(analysis_dir), Path(evidence_path)
    from .caption_source_native import require_maintenance_admission
    require_maintenance_admission(root, admission)
    _need(not (root / RECEIPT).exists(), "EXISTING_SOURCE_REVISION")
    _need(plan.get("status") == "ready", "PLAN_PENDING")
    current = prepare_plan(root, evidence_path, plan["changes"], plan["dependent_artifacts"], native_catalog=plan.get("native_catalog"), _media_digest=admission.media_digest)
    _need(current == plan, "PLAN_OR_BASELINE_CHANGED")
    original = _files(root)
    _need(_snapshot(root, original, admission.media_digest) == plan["baseline"], "SOURCE_CHANGED_BEFORE_COMMIT")
    outputs = _outputs(plan, original)
    archive = root / ARCHIVE / plan["revision"]
    _need(not archive.exists(), "REVISION_ARCHIVE_EXISTS")
    journal = {"protocol": POLICY, "revision": plan["revision"], "baseline": plan["baseline"],
               "output_hashes": {k: _sha(v) for k, v in outputs.items()}, "dependent_artifacts": plan["dependent_artifacts"],
               "phase": "preparing", "preparing_plan": plan, "evidence_source": str(evidence_path.resolve()),
               "io_protocol": IO_POLICY, "transaction_id": uuid.uuid4().hex,
               "native_catalog_intent": catalog_intent, "native_catalog_sha256": _sha(_json_bytes(catalog_intent))}
    _io_values(root, journal, original)  # Validate the complete recipe before publishing its authority.
    _need(not (root / PENDING).exists(), "SOURCE_TRANSACTION_PENDING")
    _atomic(root / PENDING, _json_bytes(journal))
    fault = fault_hook or (lambda phase: None)
    with transaction_io(root, journal, original):
        try:
            fault("preparation_journal_written")
            archive.mkdir(parents=True)
            fault("archive_created")
            (archive / "original").mkdir(); (archive / "evidence").mkdir(); (archive / "derived").mkdir()
            _durable_create(archive / "transaction.json", _json_bytes(journal))
            for name, value in original.items():
                if value is not None: _durable_create(archive / "original" / name, value)
                fault("original_archived:" + name)
            _durable_create(archive / "plan.json", _json_bytes(plan))
            evidence = _object(evidence_path)
            _durable_create(archive / "evidence" / "evidence.json", evidence_path.read_bytes())
            for rel in evidence.get("artifacts", {}):
                target = _path(archive / "evidence", rel); target.parent.mkdir(parents=True, exist_ok=True)
                _durable_create(target, _path(evidence_path.parent, rel).read_bytes())
            _atomic(archive / "prepared.json", _json_bytes(_prepared_marker(journal)))
            fault("prepared")
            _need(_snapshot(root, _files(root), admission.media_digest) == plan["baseline"], "SOURCE_CHANGED_BEFORE_COMMIT")
            for name, value in outputs.items():
                _atomic(root / name, value); fault("source:" + name)
            for entries in plan["dependent_artifacts"].values():
                for entry in entries:
                    path = _path(root, entry["path"])
                    _need(_file_sha(path) == entry["sha256"], "DEPENDENCY_CHANGED_DURING_COMMIT")
                    target = _path(archive / "derived", entry["path"]); target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, target); fault("dependency:" + entry["path"])
            # Strong archive proof is paid once at commit, never by UI queries.
            for entries in plan["dependent_artifacts"].values():
                for entry in entries:
                    _need(_file_sha(_path(archive / "derived", entry["path"])) == entry["sha256"], "DEPENDENT_ARCHIVE_CHANGED")
            receipt = _source_receipt_body(plan, outputs, _file_sha(archive / "plan.json"))
            receipt["transaction_intent_sha256"] = _sha(_json_bytes(journal))
            receipt["native_catalog_invalidation"] = finalize_catalog(archive, receipt)
            fault("native_catalog_invalidated")
            _atomic(root / RECEIPT, _json_bytes(receipt))
            _atomic(archive / "commit.json", _json_bytes({"receipt_sha256": _file_sha(root / RECEIPT)}))
            fault("receipt_written")
            _need(all(_file_sha(root / n) == digest for n, digest in journal["output_hashes"].items()), "SOURCE_CHANGED_DURING_COMMIT")
            _need(_file_sha(root / RECEIPT) == _object(archive / "commit.json")["receipt_sha256"], "REPAIR_RECEIPT_TAMPERED")
            finish_catalog(archive, receipt)
            fault("native_catalog_activated")
            (root / PENDING).unlink()
            return {"applicable": True, "revision": plan["revision"],
                    "source_transcript_fingerprint": receipt["new_source_fingerprint"],
                    "decision_mode": "automatic", "dubbing_authorized": False, "publication_authorized": False}
        except Exception:
            if not _prepared(root, journal):
                from .caption_source_native import recover_preparing_archive
                recover_preparing_archive(root, admission=admission)
            else:
                restore_catalog(archive)
                rollback_pending(root, admission=admission)
            raise


def rollback_pending(analysis_dir: Path | str, *, admission: Any) -> dict[str, Any]:
    """Restore exact originals only when all current files are known versions."""
    root = Path(analysis_dir)
    from .caption_source_native import require_maintenance_admission
    require_maintenance_admission(root, admission)
    journal = _object(root / PENDING)
    revision = journal.get("revision", "")
    _need(bool(_HEX.fullmatch(revision)), "JOURNAL_INVALID")
    archive = _path(root, ARCHIVE + "/" + revision)
    plan = _object(archive / "plan.json")
    _validate_transaction_intent(journal, plan)
    _need((archive / "transaction.json").read_bytes() == _json_bytes(journal), "TRANSACTION_INTENT_CHANGED")
    _need(admission.media_digest(root / "source.mp4") == plan["baseline"]["media_sha256"], "ROLLBACK_MEDIA_CHANGED")
    _need(_sha(_json_bytes({k: v for k, v in plan.items() if k != "revision"})) == revision
          and plan.get("revision") == revision and plan.get("baseline") == journal.get("baseline")
          and plan.get("dependent_artifacts") == journal.get("dependent_artifacts"), "JOURNAL_INVALID")
    old = {n: ((archive / "original" / n).read_bytes() if (archive / "original" / n).is_file() else None) for n in FILES}
    _need({n: _sha(b) for n, b in _outputs(plan, old).items()} == journal.get("output_hashes"), "JOURNAL_INVALID")
    if (root / RECEIPT).exists():
        _need((root / RECEIPT).read_bytes() == _io_values(root, journal, old)["receipt"][1], "ROLLBACK_RECEIPT_CONFLICT")
    preserve_interrupted_output("commit")
    for name, expected in journal["baseline"]["files"].items():
        saved, current = archive / "original" / name, root / name
        _need((not saved.exists() and expected is None) or (saved.is_file() and _file_sha(saved) == expected), "ROLLBACK_BACKUP_CHANGED")
        _need(not current.exists() or _file_sha(current) in {expected, journal["output_hashes"][name]}, "ROLLBACK_SOURCE_CONFLICT")
    for entries in journal["dependent_artifacts"].values():
        for entry in entries:
            live, saved = _path(root, entry["path"]), _path(archive / "derived", entry["path"])
            _need((live.is_file() and _file_sha(live) == entry["sha256"]) or (saved.is_file() and _file_sha(saved) == entry["sha256"]), "ROLLBACK_DEPENDENCY_MISSING")
            _need(not live.exists() or _file_sha(live) == entry["sha256"], "ROLLBACK_DEPENDENCY_CONFLICT")
    for name, expected in journal["baseline"]["files"].items():
        if expected is None:
            (root / name).unlink(missing_ok=True)
        elif not (root / name).is_file() or _file_sha(root / name) != expected:
            _atomic(root / name, (archive / "original" / name).read_bytes())
    for entries in journal["dependent_artifacts"].values():
        for entry in entries:
            live, saved = _path(root, entry["path"]), _path(archive / "derived", entry["path"])
            if not live.exists(): live.parent.mkdir(parents=True, exist_ok=True); os.replace(saved, live)
    record = _rollback_record(archive, plan, old, journal)
    marker = archive / "rollback.json"
    hashes = {**record["archive_files_sha256"], **_owned_io_files(root, archive, journal, old, rollback_record=record)}
    if marker.exists():
        _need(_object(marker) == record, "ROLLBACK_RECORD_CHANGED")
        hashes["rollback.json"] = _sha(_json_bytes(record))
    validate_archive_members(archive, hashes, plan, journal)
    if not marker.exists():
        _IO_CONTEXT.get()["values"]["rollback"] = (marker, _json_bytes(record))
        _atomic(marker, _json_bytes(record))
    (root / RECEIPT).unlink(missing_ok=True)
    (root / PENDING).unlink()
    return {"status": "rolled_back", "source_fingerprint": _fingerprint(_files(root))}


def _strong_source_revision_guard(analysis_dir: Path | str) -> dict[str, Any]:
    """Full source/media/evidence proof, only at commit or stage admission."""
    root = Path(analysis_dir)
    _need(not (root / PENDING).exists(), "SOURCE_TRANSACTION_PENDING")
    sidecar = _object(root / FILES[1]) if (root / FILES[1]).is_file() else {}
    marked = sidecar.get("source_repair_revision")
    receipt_path = root / RECEIPT
    if not marked and not receipt_path.exists():
        return {"applicable": False, "revision": ""}
    _need(bool(_HEX.fullmatch(str(marked or ""))) and receipt_path.is_file(), "REPAIR_RECEIPT_MISSING")
    receipt = _object(receipt_path); archive = _path(root, ARCHIVE + "/" + marked)
    seal, plan = _object(archive / "commit.json"), _object(archive / "plan.json")
    _need(seal.get("receipt_sha256") == _file_sha(receipt_path) and receipt.get("plan_sha256") == _file_sha(archive / "plan.json"), "REPAIR_RECEIPT_TAMPERED")
    _need(receipt.get("protocol") == POLICY and receipt.get("status") == "committed"
          and receipt.get("decision_mode") == "automatic" and all(receipt.get(k) is False for k in HUMAN_FLAGS)
          and receipt.get("dubbing_authorized") is False and receipt.get("publication_authorized") is False
          and receipt.get("revision") == marked == plan.get("revision"), "REPAIR_RECEIPT_INVALID")
    core = {k: v for k, v in plan.items() if k != "revision"}
    _need(_sha(_json_bytes(core)) == marked and plan.get("status") == "ready"
          and all(plan.get(k) is False for k in HUMAN_FLAGS), "PLAN_TAMPERED")
    original = {n: ((archive / "original" / n).read_bytes() if (archive / "original" / n).is_file() else None) for n in FILES}
    _need({n: _sha(v) if v is not None else None for n, v in original.items()} == plan["baseline"]["files"], "ORIGINAL_ARCHIVE_CHANGED")
    transaction = _object(archive / "transaction.json")
    _validate_transaction_intent(transaction, plan)
    _need(receipt.get("transaction_intent_sha256") == _file_sha(archive / "transaction.json")
          and (archive / "prepared.json").read_bytes() == _json_bytes(_prepared_marker(transaction)), "TRANSACTION_INTENT_CHANGED")
    _need(receipt_path.read_bytes() == _io_values(root, transaction, original)["receipt"][1], "REPAIR_RECEIPT_INVALID")
    evidence_path = archive / "evidence" / "evidence.json"
    _need(_file_sha(evidence_path) == receipt.get("evidence_sha256") == plan["evidence_sha256"], "EVIDENCE_CHANGED")
    actual = _snapshot(root, _files(root))
    _need(actual["media_sha256"] == plan["baseline"]["media_sha256"] == receipt.get("media_sha256"), "SOURCE_MEDIA_CHANGED")
    evidence, reports = _evidence(root, evidence_path, plan["baseline"])
    old_source, old_rows = _rows(original)
    _need(_required(old_rows) == plan["required_ids"] == sorted(plan["accepted_ids"]) and not plan["pending"], "PLAN_INCOMPLETE")
    # Rebuild both decisions and the complete candidate from the archived source.
    rebuilt, required, accepted, pending = _candidate(old_source, old_rows, evidence, reports, plan["changes"])
    _need(not pending and required == plan["required_ids"] and accepted == plan["accepted_ids"]
          and rebuilt == plan["candidate"], "PLAN_PROOF_OR_CONSERVATION_FAILED")
    expected_outputs = _outputs(plan, original)
    expected_hashes = {n: _sha(b) for n, b in expected_outputs.items()}
    _need(actual["files"] == expected_hashes == receipt.get("output_hashes")
          and actual["source_fingerprint"] == receipt.get("new_source_fingerprint") == _fingerprint(expected_outputs), "REPAIRED_SOURCE_CHANGED")
    _need(set(receipt.get("invalidated_stages", [])) == set(STAGES)
          and receipt.get("previous_dependent_artifacts") == plan["dependent_artifacts"], "DEPENDENCY_INVALIDATION_MISSING")
    return {"applicable": True, "revision": marked, "source_transcript_fingerprint": actual["source_fingerprint"],
            "decision_mode": "automatic", "verification": "strong_sha256",
            "dubbing_authorized": False, "publication_authorized": False}


def source_revision_guard(analysis_dir: Path | str, *, require_stage: bool = False) -> dict[str, Any]:
    """Small-file integrity query. It does not assert a newly computed media hash.

    Actual producers request require_stage=True inside verified_source_stage.
    That context holds read-only file handles and a project lease after one
    strong check. UI queries never read videos, WAVs or derived media.
    """
    root = Path(analysis_dir)
    _need(root.is_dir() and not root.is_symlink(), "ANALYSIS_ROOT_INVALID")
    _need(not (root / PENDING).exists(), "SOURCE_TRANSACTION_PENDING")
    source = _object(root / FILES[1]) if (root / FILES[1]).is_file() else {}
    revision = source.get("source_repair_revision")
    receipt_path = root / RECEIPT
    if not revision and not receipt_path.exists():
        from .caption_source_native import has_native_revision
        _need(not has_native_revision(root), "REPAIR_RECEIPT_MISSING")
        return {"applicable": False, "revision": ""}
    _need(bool(_HEX.fullmatch(str(revision or ""))) and receipt_path.is_file(), "REPAIR_RECEIPT_MISSING")
    receipt = _object(receipt_path)
    archive = _path(root, ARCHIVE + "/" + revision)
    seal = _object(archive / "commit.json")
    _need(seal.get("receipt_sha256") == _file_sha(receipt_path), "REPAIR_RECEIPT_TAMPERED")
    _need(receipt.get("protocol") == POLICY and receipt.get("status") == "committed"
          and receipt.get("revision") == revision and receipt.get("decision_mode") == "automatic"
          and all(receipt.get(k) is False for k in HUMAN_FLAGS)
          and receipt.get("dubbing_authorized") is False and receipt.get("publication_authorized") is False,
          "REPAIR_RECEIPT_INVALID")
    raw = _files(root)
    _need({n: _sha(b) if b is not None else None for n, b in raw.items()} == receipt.get("output_hashes")
          and _fingerprint(raw) == receipt.get("new_source_fingerprint"), "REPAIRED_SOURCE_CHANGED")
    state = {"applicable": True, "revision": revision,
             "source_transcript_fingerprint": receipt["new_source_fingerprint"],
             "decision_mode": "automatic", "verification": "metadata_only",
             "media_sha256_at_commit": receipt["media_sha256"],
             "dubbing_authorized": False, "publication_authorized": False}
    if require_stage:
        from .caption_source_native import require_verified_source
        require_verified_source(root, state)
        state["verification"] = "held_stage_sha256_proof"
    return state
