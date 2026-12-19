"""Keep local Argos translation strictly offline.

Argos Translate 1.11 splits sentences with ``argostranslate.sbd.StanzaSentencizer``,
which builds ``stanza.Pipeline(...)`` without ``download_method``. Stanza 1.10
then defaults to ``DownloadMethod.DOWNLOAD_RESOURCES`` and fetches
``https://raw.githubusercontent.com/stanfordnlp/stanza-resources/main/resources_<v>.json``
every time a pipeline is created. That is the external HTTPS socket that paused
the local-only translation jobs on 2026-11-22 (traced with a blocking audit
hook: stack ``stanza/resources/common.py:request_file``). No translated text is
part of that request, but it breaks the local-only route, and once egress is
blocked Argos fails on every line.

The Argos packages already ship ``stanza/resources.json`` and the tokenizer
models, so ``download_method=None`` runs fully offline (verified: en->pt and
zh->en translate with zero egress attempts). ``ensure_argos_offline()`` makes
that the default for every ``stanza.Pipeline`` created in this process. An
explicit ``download_method`` passed by a caller is respected. If a resource is
genuinely missing, Stanza now fails locally instead of downloading.
"""
from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()
MARKER = "_novelfinder_offline_pipeline"


def ensure_argos_offline() -> bool:
    """Idempotently make ``stanza.Pipeline`` default to ``download_method=None``.

    Returns False only when Stanza is not importable (Argos then uses its
    non-Stanza sentence splitter, which needs no resources download).
    """
    try:
        import stanza
    except Exception:
        return False
    with _lock:
        current = getattr(stanza, "Pipeline", None)
        if current is None:
            return False
        if getattr(current, MARKER, False):
            return True

        original: Any = current

        class OfflinePipeline(original):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                # download_method is the 9th positional parameter of Pipeline; Argos passes keywords only.
                if "download_method" not in kwargs and len(args) < 9:
                    kwargs["download_method"] = None
                super().__init__(*args, **kwargs)

        setattr(OfflinePipeline, MARKER, True)
        OfflinePipeline.__name__ = getattr(original, "__name__", "Pipeline")
        OfflinePipeline.__qualname__ = getattr(original, "__qualname__", "Pipeline")
        OfflinePipeline.__module__ = getattr(original, "__module__", "stanza")
        stanza.Pipeline = OfflinePipeline
        try:
            import stanza.pipeline.core as core

            if getattr(core, "Pipeline", None) is original:
                core.Pipeline = OfflinePipeline
        except Exception:
            pass
    return True
