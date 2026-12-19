"""
novelfinder.storage.artifact_ref — artifact state machine and reference type.

States:
  STAGED     — temporary file written, not yet promoted to final path
  PROMOTING  — intent to promote recorded in the database; crash-safe marker
  READY      — file promoted and hash verified; safe to read
  MISSING    — file no longer exists on disk
  CORRUPTED  — file exists but hash does not match the recorded digest

Derivation: an artifact may declare derived_from pointing to the artifact_id
of its source (e.g. a transcript is derived from a video artifact).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional


class ArtifactState(enum.Enum):
    STAGED = "STAGED"
    PROMOTING = "PROMOTING"
    READY = "READY"
    MISSING = "MISSING"
    CORRUPTED = "CORRUPTED"


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: str
    path: str
    content_hash: str           # SHA-256 hex of file content
    state: ArtifactState
    scope: str                  # logical grouping, e.g. "project/{project_id}"
    derived_from: Optional[str] = None  # artifact_id of source, if any
    created_at: float = 0.0
    promoted_at: Optional[float] = None

    def is_usable(self) -> bool:
        return self.state == ArtifactState.READY

    def with_state(self, new_state: ArtifactState, **kwargs: object) -> "ArtifactRef":
        from dataclasses import replace
        return replace(self, state=new_state, **kwargs)
