"""Adult-content creative studio panel.

The full authoring/monetization pipeline this panel is meant to front
(licensed-content profiles, adult-review workflow, monetization) is not
ported yet. When the sovereign policy has adult mode disabled — the
default — this renders nothing, matching the rest of the app's behavior of
staying silent about features the user hasn't opted into. When enabled, it
shows real pending-review counts from the review queue rather than a mock
UI for functionality that doesn't exist yet.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


def render_adult_creative_studio(st: Any, project_root: Path, review_queue_store: Any, enabled: bool) -> None:
    if not enabled:
        return
    with st.expander("🔞 Estúdio criativo +18", expanded=False):
        try:
            pending_count = len(review_queue_store.list("pending", limit=1000))
        except Exception:
            pending_count = 0
        st.caption(f"{pending_count} item(ns) aguardando aprovação humana antes de qualquer publicação.")
        st.info("A esteira completa de autoria/monetização +18 ainda não foi portada para esta versão.")
