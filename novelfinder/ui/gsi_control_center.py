"""Central GSI — the idle/landing screen shown before any video has been
analyzed (app.py shows this instead of the main title whenever the user opens
it from the "Abrir Central GSI" button and no last_artifacts exist yet).

Deliberately cheap and read-only: it must not require TTS transports or
multimedia orchestrators merely to display its control surface (app.py starts
those only after the landing decision). gsi_media_pipeline_status() is real,
already-implemented local state normalization (channel intake + claim
recovery handoff) with no prior UI consumer — this is its first one.
"""
from __future__ import annotations

from typing import Any


def render_gsi_control_center(st: Any) -> None:
    from novelfinder.config import SETTINGS
    from novelfinder.services.gsi_media_pipeline import gsi_media_pipeline_status

    st.title("🤖 Central GSI")
    st.caption("Painel local de handoff: canais aguardando fonte e casos de recuperação de reivindicação.")

    try:
        status = gsi_media_pipeline_status(SETTINGS.project_root)
    except Exception as exc:
        st.error("Não foi possível ler o estado local do pipeline.")
        st.exception(exc)
        return

    summary = status.get("summary") or {}
    col1, col2, col3 = st.columns(3)
    col1.metric("Canais aguardando fonte", int(summary.get("channels_waiting_source") or 0))
    col2.metric("Casos de reivindicação (somente revisão)", int(summary.get("claim_cases_review_only") or 0))
    col3.metric("Ações no YouTube já iniciadas", int(summary.get("youtube_actions") or 0))

    if status.get("available") and status.get("rows"):
        st.dataframe(status["rows"], width="stretch", hide_index=True)
    else:
        st.info("Nenhum item pendente de handoff no momento.")

    for guarantee in status.get("guarantees") or []:
        st.caption(f"🔒 {guarantee}")
