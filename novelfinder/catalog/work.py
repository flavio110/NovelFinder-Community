"""
novelfinder.catalog.work — work identity and alias records.

A "work" is a single creative title (novel, manhua, anime, webtoon, etc.).
Works are identified by a stable UUID-style ``work_id``, NOT by title alone —
two works may share the same title (homonyms) and must never be auto-merged.

Aliases capture alternate titles in multiple languages or from different sources.
Merge redirects (work_A → work_B) are stored here as ``merged_into``.
"""
from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from typing import Optional


class WorkKind(str, enum.Enum):
    NOVEL = "novel"
    MANHUA = "manhua"
    MANHWA = "manhwa"
    MANGA = "manga"
    ANIME = "anime"
    WEBTOON = "webtoon"
    DONGHUA = "donghua"
    OTHER = "other"


@dataclass(frozen=True)
class WorkIdentity:
    """Immutable snapshot of a work record."""

    work_id: str
    kind: WorkKind
    canonical_title: str
    created_at: float
    merged_into: Optional[str] = None  # work_id of canonical if this was merged

    @property
    def is_merged(self) -> bool:
        return self.merged_into is not None


@dataclass(frozen=True)
class AliasRecord:
    """One alternate title for a work in a specific language/source."""

    alias_id: str
    work_id: str
    lang: str          # BCP 47, e.g. "pt-BR", "en", "zh-Hant"
    title: str
    source: Optional[str] = None   # e.g. "anilist", "user", "importer"


def new_work_id() -> str:
    return str(uuid.uuid4())


def new_alias_id() -> str:
    return str(uuid.uuid4())
