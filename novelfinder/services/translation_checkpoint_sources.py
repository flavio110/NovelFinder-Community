"""Keep a checkpointed translation attached to the source text it was made from.

Source recovery translates the recovered text, but every run starts again from
the original captions. Restoring that translation under the original caption
hides the caption from recovery and leaves its group incomplete.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any


def checkpoint_rows_from_other_source(
    stored_hashes: Mapping[int, str], source_by_id: Mapping[int, str], source_hash: Callable[[str], str],
) -> set[int]:
    return {
        int(identifier) for identifier, stored in stored_hashes.items()
        if stored and identifier in source_by_id and stored != source_hash(source_by_id[identifier])
    }


def foreign_recovery_translation_ids(
    segments: Iterable[Any], translations: Mapping[int, str], memory: Mapping[str, Any],
) -> set[int]:
    """Implausibly dense captions holding a translation remembered for a recovered text.

    Covers rows already saved under the wrong caption: the remembered text is
    not a caption of this video, but is contained in the defective caption.
    """
    from .translation_source_recovery import _han_text, source_anomaly_reasons
    rows = list(segments)
    captions = {str(item.text or "") for item in rows}
    by_translation: dict[str, list[str]] = {}
    for source, value in memory.items():
        if source not in captions:
            by_translation.setdefault(str(value or "").strip(), []).append(str(source))
    found: set[int] = set()
    for item in rows:
        value = str(translations.get(int(item.id)) or "").strip()
        sources = by_translation.get(value) if value else None
        if not sources or str(memory.get(str(item.text or "")) or "").strip() == value:
            continue
        caption = _han_text(str(item.text or ""))
        if any(len(_han_text(source)) >= 2 and _han_text(source) in caption and _han_text(source) != caption
               for source in sources) and "implausible_han_density" in source_anomaly_reasons(item):
            found.add(int(item.id))
    return found
