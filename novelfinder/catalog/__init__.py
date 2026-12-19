# novelfinder.catalog — canonical work catalog with aliases, merge, and episodes
from novelfinder.catalog.work import (
    AliasRecord,
    WorkIdentity,
    WorkKind,
    new_alias_id,
    new_work_id,
)
from novelfinder.catalog.episodes import EpisodeRecord, new_episode_id, sort_key
from novelfinder.catalog.catalog_store import (
    AlreadyMergedError,
    CatalogError,
    CatalogStore,
    MergeNotFoundError,
    WorkNotFoundError,
)

__all__ = [
    "AliasRecord",
    "WorkIdentity",
    "WorkKind",
    "new_alias_id",
    "new_work_id",
    "EpisodeRecord",
    "new_episode_id",
    "sort_key",
    "AlreadyMergedError",
    "CatalogError",
    "CatalogStore",
    "MergeNotFoundError",
    "WorkNotFoundError",
]
