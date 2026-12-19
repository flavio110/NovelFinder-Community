"""Hash-bound study drafts with optimistic concurrency and immutable history.

Drafts are NOT human approvals, Gold examples, model training or publishing
authorization. Concurrent clients must provide the revision they last read.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from novelfinder.services.language_study_human_review import _decision_path, _source
from novelfinder.services.safe_io import atomic_write_bytes, atomic_write_json

_THREAD_LOCK = threading.RLock()
_MAX_DRAFT_BYTES = 40_000
_MAX_HISTORY_RESULTS = 30


def _draft_path(root, source_sha256, row_index):
    if (not isinstance(source_sha256, str) or len(source_sha256) != 64
            or any(ch not in "0123456789abcdef" for ch in source_sha256)
            or type(row_index) is not int or not 0 <= row_index < 5000):
        raise ValueError("INVALID_STUDY_DRAFT_ID")
    return (Path(root).resolve() / "data/learning/study_review_drafts"
            / f"{source_sha256}_{row_index}.json")


def _verified_source(root, source_path, source_sha256, row_index):
    path, digest, rows = _source(root, source_path)
    _draft_path(root, digest, row_index)
    if digest != source_sha256 or row_index >= len(rows):
        raise ValueError("STUDY_DRAFT_SOURCE_CHANGED")
    return path, digest


def _read_record(path, original, digest, row_index):
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_DRAFT_BYTES:
        raise ValueError("INVALID_STUDY_DRAFT")
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    if (not isinstance(data, dict)
            or data.get("source_sha256") != digest
            or data.get("source_path") != str(original)
            or type(data.get("row_index")) is not int or data["row_index"] != row_index
            or data.get("status") != "unapproved_draft"
            or data.get("human_approved") is not False
            or data.get("production_approved") is not False
            or data.get("training_performed") is not False
            or type(data.get("pt")) is not str or type(data.get("en")) is not str
            or len(data["pt"]) > 2000 or len(data["en"]) > 2000):
        raise ValueError("INVALID_STUDY_DRAFT")
    return data, hashlib.sha256(raw).hexdigest(), raw


@contextmanager
def _exclusive_draft_lock(path):
    """Cross-process OS byte-range lock; never deletes an in-use lock file."""
    with _THREAD_LOCK:
        marker = path.with_suffix(".lock")
        marker.parent.mkdir(parents=True, exist_ok=True)
        with marker.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            import msvcrt
            end = time.monotonic() + 3.0
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= end:
                        raise ValueError("STUDY_DRAFT_LOCK_BUSY") from exc
                    time.sleep(0.04)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def read_study_draft_receipt(root, *, source_path, source_sha256, row_index):
    original, digest = _verified_source(root, source_path, source_sha256, row_index)
    value = _read_record(_draft_path(root, digest, row_index), original, digest, row_index)
    if value is None:
        return None
    payload, revision, _raw = value
    return {"pt": payload["pt"], "en": payload["en"], "revision": revision}


def read_study_draft(root, *, source_path, source_sha256, row_index):
    receipt = read_study_draft_receipt(
        root, source_path=source_path, source_sha256=source_sha256,
        row_index=row_index,
    )
    return {"pt": receipt["pt"], "en": receipt["en"]} if receipt else None


def _archive_previous(destination, old):
    if old is None:
        return
    _data, revision, raw = old
    history = destination.parent / "_history" / destination.stem
    archive = history / f"{revision}.json"
    if archive.exists():
        if archive.read_bytes() != raw:
            raise ValueError("STUDY_DRAFT_HISTORY_CONFLICT")
    else:
        atomic_write_bytes(archive, raw)


def save_study_draft(
    root, *, source_path, source_sha256, row_index, pt, en,
    expected_revision=None, with_receipt=False,
):
    """Compare-and-save. None means no draft existed when this session opened."""
    original, digest = _verified_source(root, source_path, source_sha256, row_index)
    if expected_revision is not None and (
        not isinstance(expected_revision, str) or len(expected_revision) != 64
        or any(ch not in "0123456789abcdef" for ch in expected_revision)
    ):
        raise ValueError("INVALID_STUDY_DRAFT_REVISION")
    pt, en = str(pt).strip(), str(en).strip()
    if len(pt) > 2000 or len(en) > 2000:
        raise ValueError("STUDY_DRAFT_TOO_LONG")
    destination = _draft_path(root, digest, row_index)
    with _exclusive_draft_lock(destination):
        if _decision_path(root, digest, row_index).exists():
            raise ValueError("STUDY_DRAFT_ALREADY_REVIEWED")
        old = _read_record(destination, original, digest, row_index)
        old_revision = old[1] if old else None
        if old_revision != expected_revision:
            raise ValueError("STUDY_DRAFT_CONFLICT")
        if old is not None and old[0]["pt"] == pt and old[0]["en"] == en:
            revision = old_revision
        else:
            current_path, current_digest = _verified_source(root, source_path, source_sha256, row_index)
            if current_path != original or current_digest != digest:
                raise ValueError("STUDY_DRAFT_SOURCE_CHANGED")
            _archive_previous(destination, old)
            payload = {
                "source_path": str(original), "source_sha256": digest,
                "row_index": row_index, "pt": pt, "en": en,
                "status": "unapproved_draft", "human_approved": False,
                "production_approved": False, "training_performed": False,
                "saved_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            atomic_write_json(destination, payload, attempts=3)
            revision = _read_record(destination, original, digest, row_index)[1]
    receipt = {"path": str(destination), "revision": revision}
    return receipt if with_receipt else receipt["path"]


def list_study_draft_history(
    root, *, source_path, source_sha256, row_index, limit=10,
):
    original, digest = _verified_source(root, source_path, source_sha256, row_index)
    directory = _draft_path(root, digest, row_index)
    history = directory.parent / "_history" / directory.stem
    entries = []
    for path in history.glob("*.json") if history.exists() else ():
        if len(entries) >= _MAX_HISTORY_RESULTS:
            break
        revision = path.stem
        record = _read_record(path, original, digest, row_index)
        if record is None or revision != record[1]:
            raise ValueError("STUDY_DRAFT_HISTORY_HASH_MISMATCH")
        data = record[0]
        entries.append({
            "revision": revision, "saved_at_utc": data.get("saved_at_utc") or "",
            "pt": data["pt"], "en": data["en"],
        })
    entries.sort(key=lambda x: x["saved_at_utc"], reverse=True)
    return entries[:max(1, min(int(limit), _MAX_HISTORY_RESULTS))]


def restore_study_draft(
    root, *, source_path, source_sha256, row_index,
    history_revision, expected_revision,
):
    original, digest = _verified_source(root, source_path, source_sha256, row_index)
    _draft_path(root, history_revision, row_index)
    destination = _draft_path(root, digest, row_index)
    archived = (destination.parent / "_history" / destination.stem
                / f"{history_revision}.json")
    record = _read_record(archived, original, digest, row_index)
    if record is None or record[1] != history_revision:
        raise ValueError("STUDY_DRAFT_HISTORY_VERSION_MISSING")
    return save_study_draft(
        root, source_path=source_path, source_sha256=source_sha256,
        row_index=row_index, pt=record[0]["pt"], en=record[0]["en"],
        expected_revision=expected_revision, with_receipt=True,
    )
