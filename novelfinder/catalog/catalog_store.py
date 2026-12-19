"""
novelfinder.catalog.catalog_store — SQLite-backed canonical catalog.

Design decisions:
  - Works are never merged automatically by title alone; explicit ``approve_merge``
    required.
  - Merge is reversible: ``revert_merge`` restores the redirected work's independent
    state without data loss.
  - ``search_by_title`` returns ALL matching works (including homonyms) so the
    caller can present options rather than picking arbitrarily.
  - Episode ordering is editorial (season + episode_number), never lexical.
  - WAL + foreign_keys via novelfinder.core.db.connection.

Schema (inline DDL — applied by ``ensure_schema``):
  works       — identity + optional redirect
  aliases     — multilingual alternate titles
  merge_log   — audit trail; records when A was merged into B (and reverted)
  episodes    — editorial episode data
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from novelfinder.core.db.connection import ConnectionOptions, open_connection
from novelfinder.catalog.work import (
    AliasRecord,
    WorkIdentity,
    WorkKind,
    new_alias_id,
    new_work_id,
)
from novelfinder.catalog.episodes import EpisodeRecord, new_episode_id, sort_key


class CatalogError(Exception):
    """Base for all catalog-level errors."""


class WorkNotFoundError(CatalogError):
    pass


class AlreadyMergedError(CatalogError):
    pass


class MergeNotFoundError(CatalogError):
    pass


_DDL = """
CREATE TABLE IF NOT EXISTS works (
    work_id       TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    canonical_title TEXT NOT NULL,
    created_at    REAL NOT NULL,
    merged_into   TEXT REFERENCES works(work_id)
);

CREATE INDEX IF NOT EXISTS idx_works_merged ON works(merged_into);

CREATE TABLE IF NOT EXISTS aliases (
    alias_id  TEXT PRIMARY KEY,
    work_id   TEXT NOT NULL REFERENCES works(work_id),
    lang      TEXT NOT NULL,
    title     TEXT NOT NULL,
    source    TEXT
);

CREATE INDEX IF NOT EXISTS idx_aliases_work ON aliases(work_id);
CREATE INDEX IF NOT EXISTS idx_aliases_title ON aliases(title COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS merge_log (
    log_id        TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL,
    target_id     TEXT NOT NULL,
    merged_at     REAL NOT NULL,
    reverted_at   REAL
);

CREATE TABLE IF NOT EXISTS episodes (
    episode_id    TEXT PRIMARY KEY,
    work_id       TEXT NOT NULL REFERENCES works(work_id),
    episode_number INTEGER NOT NULL,
    season        INTEGER,
    title         TEXT,
    lang          TEXT,
    published_at  REAL
);

CREATE INDEX IF NOT EXISTS idx_episodes_work ON episodes(work_id);
"""


class CatalogStore:
    """
    Canonical catalog stored in a SQLite database.

    Parameters
    ----------
    db_path:
        Path to the SQLite file. Created if it does not exist.
    """

    def __init__(self, db_path: "str | Path"):
        self._db_path = Path(db_path)
        self._options = ConnectionOptions()
        self.ensure_schema()

    # ── Schema ──────────────────────────────────────────────────────────────

    def ensure_schema(self) -> None:
        conn = open_connection(self._db_path, options=self._options)
        try:
            conn.executescript(_DDL)
            conn.commit()
        finally:
            conn.close()

    # ── Works ────────────────────────────────────────────────────────────────

    def create_work(
        self,
        kind: "WorkKind | str",
        canonical_title: str,
        *,
        _now: Optional[float] = None,
    ) -> WorkIdentity:
        """Create a new work and return its identity."""
        if _now is None:
            _now = time.time()
        wid = new_work_id()
        kind_val = WorkKind(kind) if not isinstance(kind, WorkKind) else kind
        conn = open_connection(self._db_path, options=self._options)
        try:
            conn.execute(
                "INSERT INTO works(work_id, kind, canonical_title, created_at) VALUES (?,?,?,?)",
                (wid, kind_val.value, canonical_title, _now),
            )
            conn.commit()
        finally:
            conn.close()
        return WorkIdentity(
            work_id=wid,
            kind=kind_val,
            canonical_title=canonical_title,
            created_at=_now,
        )

    def get_work(self, work_id: str) -> WorkIdentity:
        """Return a work by ID. Raises ``WorkNotFoundError`` if absent."""
        conn = open_connection(self._db_path, readonly=True, options=self._options)
        try:
            row = conn.execute(
                "SELECT work_id, kind, canonical_title, created_at, merged_into "
                "FROM works WHERE work_id=?",
                (work_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            raise WorkNotFoundError(f"Work not found: {work_id!r}")
        return WorkIdentity(
            work_id=row[0],
            kind=WorkKind(row[1]),
            canonical_title=row[2],
            created_at=row[3],
            merged_into=row[4],
        )

    def resolve(self, work_id: str) -> WorkIdentity:
        """
        Follow redirect chain and return the canonical work.

        If work A is merged into B, returns B. If B is also merged into C,
        returns C. Stops at the first non-merged work.
        """
        seen: set[str] = set()
        current = work_id
        while True:
            if current in seen:
                raise CatalogError(f"Circular merge chain detected at {current!r}")
            seen.add(current)
            work = self.get_work(current)
            if work.merged_into is None:
                return work
            current = work.merged_into

    # ── Aliases ──────────────────────────────────────────────────────────────

    def add_alias(
        self,
        work_id: str,
        lang: str,
        title: str,
        *,
        source: Optional[str] = None,
    ) -> AliasRecord:
        """Add an alternate title for a work."""
        aid = new_alias_id()
        conn = open_connection(self._db_path, options=self._options)
        try:
            conn.execute(
                "INSERT INTO aliases(alias_id, work_id, lang, title, source) VALUES (?,?,?,?,?)",
                (aid, work_id, lang, title, source),
            )
            conn.commit()
        finally:
            conn.close()
        return AliasRecord(alias_id=aid, work_id=work_id, lang=lang, title=title, source=source)

    def get_aliases(self, work_id: str) -> list[AliasRecord]:
        conn = open_connection(self._db_path, readonly=True, options=self._options)
        try:
            rows = conn.execute(
                "SELECT alias_id, work_id, lang, title, source FROM aliases WHERE work_id=?",
                (work_id,),
            ).fetchall()
        finally:
            conn.close()
        return [AliasRecord(*r) for r in rows]

    def search_by_title(self, title: str) -> list[WorkIdentity]:
        """
        Return all works whose canonical title OR any alias matches ``title``
        (case-insensitive). Returns ALL matches — callers must handle homonyms.
        """
        conn = open_connection(self._db_path, readonly=True, options=self._options)
        try:
            # Works whose canonical title matches
            rows_canonical = conn.execute(
                "SELECT work_id, kind, canonical_title, created_at, merged_into "
                "FROM works WHERE canonical_title = ? COLLATE NOCASE",
                (title,),
            ).fetchall()
            # Works with a matching alias
            rows_alias = conn.execute(
                """
                SELECT w.work_id, w.kind, w.canonical_title, w.created_at, w.merged_into
                FROM works w
                JOIN aliases a ON a.work_id = w.work_id
                WHERE a.title = ? COLLATE NOCASE
                """,
                (title,),
            ).fetchall()
        finally:
            conn.close()

        seen: set[str] = set()
        results: list[WorkIdentity] = []
        for row in rows_canonical + rows_alias:
            wid = row[0]
            if wid not in seen:
                seen.add(wid)
                results.append(
                    WorkIdentity(
                        work_id=wid,
                        kind=WorkKind(row[1]),
                        canonical_title=row[2],
                        created_at=row[3],
                        merged_into=row[4],
                    )
                )
        return results

    # ── Merge / Revert ────────────────────────────────────────────────────────

    def approve_merge(
        self,
        source_id: str,
        target_id: str,
        *,
        _now: Optional[float] = None,
    ) -> None:
        """
        Redirect ``source_id`` to ``target_id``.

        ``source_id`` must not already be merged. The merge is recorded in
        ``merge_log`` for reversibility.

        Raises
        ------
        WorkNotFoundError
            If either work does not exist.
        AlreadyMergedError
            If ``source_id`` is already merged into another work.
        """
        if _now is None:
            _now = time.time()
        source = self.get_work(source_id)
        self.get_work(target_id)  # existence check
        if source.merged_into is not None:
            raise AlreadyMergedError(
                f"Work {source_id!r} is already merged into {source.merged_into!r}"
            )
        import uuid as _uuid
        log_id = str(_uuid.uuid4())
        conn = open_connection(self._db_path, options=self._options)
        try:
            conn.execute(
                "UPDATE works SET merged_into=? WHERE work_id=?",
                (target_id, source_id),
            )
            conn.execute(
                "INSERT INTO merge_log(log_id, source_id, target_id, merged_at) VALUES (?,?,?,?)",
                (log_id, source_id, target_id, _now),
            )
            conn.commit()
        finally:
            conn.close()

    def revert_merge(
        self,
        source_id: str,
        target_id: str,
        *,
        _now: Optional[float] = None,
    ) -> None:
        """
        Undo a previously approved merge of ``source_id`` → ``target_id``.

        Restores ``source_id`` as an independent work. Productions remain
        associated with their original work_id — nothing is lost.

        Raises
        ------
        MergeNotFoundError
            If no active merge of ``source_id`` → ``target_id`` exists.
        """
        if _now is None:
            _now = time.time()
        conn = open_connection(self._db_path, options=self._options)
        try:
            # Verify the merge exists
            row = conn.execute(
                "SELECT log_id FROM merge_log "
                "WHERE source_id=? AND target_id=? AND reverted_at IS NULL",
                (source_id, target_id),
            ).fetchone()
            if row is None:
                raise MergeNotFoundError(
                    f"No active merge found: {source_id!r} → {target_id!r}"
                )
            log_id = row[0]
            conn.execute(
                "UPDATE works SET merged_into=NULL WHERE work_id=?",
                (source_id,),
            )
            conn.execute(
                "UPDATE merge_log SET reverted_at=? WHERE log_id=?",
                (_now, log_id),
            )
            conn.commit()
        finally:
            conn.close()

    # ── Episodes ─────────────────────────────────────────────────────────────

    def add_episode(
        self,
        work_id: str,
        episode_number: int,
        *,
        season: Optional[int] = None,
        title: Optional[str] = None,
        lang: Optional[str] = None,
        published_at: Optional[float] = None,
    ) -> EpisodeRecord:
        """Add an episode to a work."""
        eid = new_episode_id()
        conn = open_connection(self._db_path, options=self._options)
        try:
            conn.execute(
                "INSERT INTO episodes(episode_id, work_id, episode_number, season, title, lang, published_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (eid, work_id, episode_number, season, title, lang, published_at),
            )
            conn.commit()
        finally:
            conn.close()
        return EpisodeRecord(
            episode_id=eid,
            work_id=work_id,
            episode_number=episode_number,
            season=season,
            title=title,
            lang=lang,
            published_at=published_at,
        )

    def get_ordered_episodes(self, work_id: str) -> list[EpisodeRecord]:
        """
        Return all episodes for ``work_id``, ordered editorially:
        known seasons first (ascending), then unknown seasons;
        within each season, ascending by episode_number.
        """
        conn = open_connection(self._db_path, readonly=True, options=self._options)
        try:
            rows = conn.execute(
                "SELECT episode_id, work_id, episode_number, season, title, lang, published_at "
                "FROM episodes WHERE work_id=?",
                (work_id,),
            ).fetchall()
        finally:
            conn.close()
        episodes = [
            EpisodeRecord(
                episode_id=r[0],
                work_id=r[1],
                episode_number=r[2],
                season=r[3],
                title=r[4],
                lang=r[5],
                published_at=r[6],
            )
            for r in rows
        ]
        return sorted(episodes, key=sort_key)
