"""Compact translation-status strip shown inline during translation setup.

The status reads durable artifacts from st.session_state, where
translation_api.save_translation_artifacts_compat results are stashed under
keys shaped exactly like
"translation_artifacts_{video_id}_{source_language}_{target_language}"
(app.py builds that key at the point it calls save_translation_artifacts).
Language codes never contain underscores, so splitting from the right edge
safely recovers video_id even when it itself contains underscores.
"""
from __future__ import annotations

from typing import Any

_PREFIX = "translation_artifacts_"
TRANSLATION_STATUS_REVISION = 1


def _parse_key(key: str) -> tuple[str, str, str] | None:
    if not key.startswith(_PREFIX):
        return None
    stem = key[len(_PREFIX):]
    parts = stem.rsplit("_", 2)
    if len(parts) != 3 or not all(parts):
        return None
    return parts[0], parts[1], parts[2]


def render_translation_status(video_id: str | None = None) -> None:
    import streamlit as st

    from novelfinder.services.workflow_coordinator import normalized_translation_quality

    entries: list[tuple[str, str, str, dict[str, Any]]] = []
    for key, value in st.session_state.items():
        parsed = _parse_key(str(key))
        if parsed and isinstance(value, dict) and (video_id is None or parsed[0] == str(video_id)):
            entries.append((*parsed, value))

    if not entries:
        st.caption("Nenhuma tradução iniciada ainda para este vídeo.")
        return

    for video_id, source_language, target_language, artifacts in entries:
        quality = normalized_translation_quality(artifacts)
        status = str(artifacts.get("translation_status") or "desconhecido")
        coverage = quality["coverage_percent"]
        blockers = quality["blocker_count"]
        pending = quality["pending_count"]
        parts = [f"{source_language} → {target_language}: {status} · cobertura {coverage:.1f}%"]
        if blockers:
            parts.append(f"{blockers} bloqueio(s)")
        if pending:
            parts.append(f"{pending} pendente(s)")
        if quality["safe_for_full_dubbing"]:
            st.caption("✅ " + " · ".join(parts))
        else:
            st.caption("⏳ " + " · ".join(parts))
