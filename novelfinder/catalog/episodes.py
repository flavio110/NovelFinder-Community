"""
novelfinder.catalog.episodes — episode records with editorial ordering.

Ordering is always editorial (season + episode_number fields from the source
database or manual entry), never lexical (filename or title sort).

A ``season=None`` means the season is genuinely unknown — it is stored as-is
and never invented. When sorting, unknown seasons sort after all known ones.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class EpisodeRecord:
    """Immutable episode record."""

    episode_id: str
    work_id: str
    episode_number: int        # 1-based, within the season (or overall if season unknown)
    season: Optional[int]      # None = genuinely unknown; never invent
    title: Optional[str] = None
    lang: Optional[str] = None # language of the title field
    published_at: Optional[float] = None  # editorial publish date (UTC epoch), not file date


def new_episode_id() -> str:
    return str(uuid.uuid4())


def sort_key(ep: EpisodeRecord) -> tuple:
    """
    Stable sort key: known seasons first, ordered numerically;
    unknown seasons last.  Within a season, ordered by episode_number.
    """
    season_key = (0, ep.season) if ep.season is not None else (1, 0)
    return (season_key, ep.episode_number)
