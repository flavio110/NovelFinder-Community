"""
novelfinder.translation.checkpoint — translation checkpoint storage.

Design rules (TR-04, TR-05):
  - SQLite is the canonical authority; JSON snapshot is export/import only.
  - Old snapshot cannot overwrite a higher revision in the store.
  - APPROVED is terminal: never overwritten by retry or import.
  - Conflicts are surfaced explicitly; no silent substitution.
  - Text + state saved atomically per segment.
  - Incomplete streaming translation does NOT advance to TRANSLATED.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from novelfinder.translation.models import SegmentState, SegmentTranslation


@dataclass
class CheckpointRecord:
    """
    One persisted segment translation.

    revision:
        Monotonically increasing version counter.  Higher revision = newer.
    fingerprint:
        Hash of the TranslationRequest that produced this translation.
        If the request changes, future translations carry a different fingerprint
        and the old checkpoint is stale.
    saved_at:
        Unix timestamp when this record was saved.
    is_streaming_complete:
        False while a streaming response is still arriving.
        Only when True may the state advance to TRANSLATED.
    """
    segment_id: str
    translated_text: str
    state: SegmentState
    engine_name: str
    fingerprint: str
    revision: int
    saved_at: float = field(default_factory=time.time)
    is_streaming_complete: bool = True

    def is_approved(self) -> bool:
        return self.state == SegmentState.APPROVED


@dataclass(frozen=True)
class ConflictReport:
    """
    Conflict detected when importing a JSON snapshot into the checkpoint store.

    local_revision:
        The store's current revision for this segment.
    snapshot_revision:
        The revision carried by the snapshot.
    reason:
        Human-readable explanation.
    """
    segment_id: str
    local_revision: int
    snapshot_revision: int
    reason: str


@dataclass
class ImportResult:
    """
    Outcome of importing a JSON snapshot.

    imported_count:
        Number of segments successfully imported.
    skipped_approved:
        Segments skipped because local state is APPROVED.
    conflicts:
        Segments where the snapshot revision is older than the local one.
    """
    imported_count: int = 0
    skipped_approved: int = 0
    conflicts: List[ConflictReport] = field(default_factory=list)

    def is_clean(self) -> bool:
        return not self.conflicts


class CheckpointStore:
    """
    In-memory checkpoint store for contract tests.

    Implements the same interface as a SQLite-backed store so tests can
    exercise the logic without a database.

    Rules enforced:
      - APPROVED → terminal (never overwritten).
      - Save text + state in the same atomic operation.
      - Incomplete streaming result must not be saved as TRANSLATED.
      - Old snapshot revision cannot overwrite newer local revision.
    """

    def __init__(self) -> None:
        self._records: Dict[str, CheckpointRecord] = {}
        self._next_revision: int = 1

    # ------------------------------------------------------------------
    # Write path
    # ------------------------------------------------------------------

    def save(
        self,
        segment_id: str,
        translated_text: str,
        state: SegmentState,
        engine_name: str,
        fingerprint: str,
        is_streaming_complete: bool = True,
    ) -> CheckpointRecord:
        """
        Save (or update) one segment translation atomically.

        Rules:
          - If the segment is already APPROVED, raise ApprovedSegmentError.
          - If state is TRANSLATED but streaming is not complete, raise
            StreamingIncompleteError.
        """
        existing = self._records.get(segment_id)
        if existing is not None and existing.is_approved():
            raise ApprovedSegmentError(
                f"Segment {segment_id!r} is APPROVED and cannot be overwritten"
            )
        if state == SegmentState.TRANSLATED and not is_streaming_complete:
            raise StreamingIncompleteError(
                f"Segment {segment_id!r} streaming not complete; cannot set TRANSLATED"
            )
        revision = self._next_revision
        self._next_revision += 1
        record = CheckpointRecord(
            segment_id=segment_id,
            translated_text=translated_text,
            state=state,
            engine_name=engine_name,
            fingerprint=fingerprint,
            revision=revision,
            is_streaming_complete=is_streaming_complete,
        )
        self._records[segment_id] = record
        return record

    def approve(self, segment_id: str) -> CheckpointRecord:
        """Advance segment to APPROVED state (terminal)."""
        record = self._records.get(segment_id)
        if record is None:
            raise KeyError(f"Segment {segment_id!r} not found in checkpoint")
        if record.is_approved():
            return record  # idempotent
        updated = CheckpointRecord(
            segment_id=segment_id,
            translated_text=record.translated_text,
            state=SegmentState.APPROVED,
            engine_name=record.engine_name,
            fingerprint=record.fingerprint,
            revision=self._next_revision,
            is_streaming_complete=record.is_streaming_complete,
        )
        self._next_revision += 1
        self._records[segment_id] = updated
        return updated

    # ------------------------------------------------------------------
    # Read path
    # ------------------------------------------------------------------

    def get(self, segment_id: str) -> Optional[CheckpointRecord]:
        return self._records.get(segment_id)

    def get_all(self) -> Dict[str, CheckpointRecord]:
        return dict(self._records)

    def get_by_state(self, state: SegmentState) -> List[CheckpointRecord]:
        return [r for r in self._records.values() if r.state == state]

    # ------------------------------------------------------------------
    # Snapshot import (TR-04)
    # ------------------------------------------------------------------

    def import_snapshot(
        self,
        snapshot_records: List[dict],
        expected_fingerprint: Optional[str] = None,
    ) -> ImportResult:
        """
        Import translated segments from a JSON snapshot.

        Rules (TR-04):
          - Segment already APPROVED → skip and count in skipped_approved.
          - Snapshot revision <= local revision → ConflictReport, do not import.
          - Snapshot fingerprint mismatch → ConflictReport per affected segment.
          - Only segments with is_streaming_complete=True and
            state != FAILED are imported.
        """
        result = ImportResult()

        for entry in snapshot_records:
            sid = entry["segment_id"]
            snap_revision = entry.get("revision", 0)
            snap_fingerprint = entry.get("fingerprint", "")
            snap_state_str = entry.get("state", "translated")
            snap_state = SegmentState(snap_state_str)
            snap_text = entry.get("translated_text", "")
            snap_engine = entry.get("engine_name", "unknown")
            snap_complete = entry.get("is_streaming_complete", True)

            local = self._records.get(sid)

            # Rule: approved is terminal
            if local is not None and local.is_approved():
                result.skipped_approved += 1
                continue

            # Rule: snapshot revision must be newer than local
            local_revision = local.revision if local is not None else 0
            if snap_revision <= local_revision and local is not None:
                result.conflicts.append(ConflictReport(
                    segment_id=sid,
                    local_revision=local_revision,
                    snapshot_revision=snap_revision,
                    reason="Snapshot revision is not newer than local revision",
                ))
                continue

            # Rule: fingerprint must match if expected_fingerprint is given
            if expected_fingerprint is not None and snap_fingerprint != expected_fingerprint:
                result.conflicts.append(ConflictReport(
                    segment_id=sid,
                    local_revision=local_revision,
                    snapshot_revision=snap_revision,
                    reason=(
                        f"Fingerprint mismatch: expected {expected_fingerprint!r}, "
                        f"got {snap_fingerprint!r}"
                    ),
                ))
                continue

            # Rule: only import complete, non-failed segments
            if not snap_complete or snap_state == SegmentState.FAILED:
                continue

            record = CheckpointRecord(
                segment_id=sid,
                translated_text=snap_text,
                state=snap_state,
                engine_name=snap_engine,
                fingerprint=snap_fingerprint,
                revision=snap_revision,
                is_streaming_complete=snap_complete,
            )
            self._records[sid] = record
            result.imported_count += 1

        return result

    # ------------------------------------------------------------------
    # Snapshot export
    # ------------------------------------------------------------------

    def export_snapshot(self) -> List[dict]:
        """Export all records as a list of dicts for JSON serialization."""
        return [
            {
                "segment_id": r.segment_id,
                "translated_text": r.translated_text,
                "state": r.state.value,
                "engine_name": r.engine_name,
                "fingerprint": r.fingerprint,
                "revision": r.revision,
                "saved_at": r.saved_at,
                "is_streaming_complete": r.is_streaming_complete,
            }
            for r in self._records.values()
        ]


class ApprovedSegmentError(Exception):
    pass


class StreamingIncompleteError(Exception):
    pass
