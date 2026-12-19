from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from novelfinder.services.scene_replacement_agent import build_scene_replacement_package

COPYRIGHT_REMEDIATION_VERSION = "0.9.11.4-r7.3"
_TIME_RE = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?$")


def parse_claim_time(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    match = _TIME_RE.match(str(value or "").strip())
    if not match:
        return None
    hours, minutes, seconds, milliseconds = match.groups()
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int((milliseconds or "0").ljust(3, "0")) / 1000


def _action(code: str, label: str, *, mode: str, source: str) -> dict[str, str]:
    return {"code": code, "label": label, "mode": mode, "source": source}


def plan_copyright_claim_remediation(claim: dict[str, Any]) -> dict[str, Any]:
    """Produce lawful options for a declared Content ID/takedown claim without evasion."""
    kind = str(claim.get("content_type") or claim.get("type") or "unknown").casefold()
    start = parse_claim_time(claim.get("start_seconds", claim.get("start")))
    end = parse_claim_time(claim.get("end_seconds", claim.get("end")))
    has_license = bool(claim.get("license_evidence_path") or claim.get("rights_evidence"))
    has_error_evidence = bool(claim.get("misidentification_evidence"))
    segment_known = start is not None and end is not None and end > start
    actions: list[dict[str, str]] = []
    if kind in {"audio", "music", "song"}:
        actions.extend([
            _action("synthesize_original_bridge", "Criar narração e ambiente sonoro originais para a ponte de transição", mode="rebuild", source="novelfinder"),
            _action("replace_song", "Trocar a música por faixa original ou licenciada", mode="edit_copy", source="local_or_youtube_studio"),
            _action("mute_claimed_audio", "Silenciar o áudio em todo o intervalo reivindicado", mode="edit_copy", source="local_or_youtube_studio"),
            _action("trim_segment", "Remover o segmento reivindicado", mode="edit_copy", source="local_or_youtube_studio"),
        ])
    else:
        actions.extend([
            _action("synthesize_original_bridge", "Criar uma ponte audiovisual nova com imagem e voz sintéticas originais", mode="rebuild", source="novelfinder"),
            _action("replace_visual_segment", "Substituir o trecho visual por material próprio ou licenciado", mode="edit_copy", source="local"),
            _action("trim_segment", "Remover integralmente o trecho reivindicado", mode="edit_copy", source="local_or_youtube_studio"),
            _action("rebuild_with_original_assets", "Refazer a sequência usando vídeo, imagens e áudio originais", mode="rebuild", source="local"),
        ])
    dispute_eligible = has_license or has_error_evidence
    if dispute_eligible:
        actions.append(_action("prepare_evidence_review", "Reunir licença e evidências para revisão antes de contestar", mode="manual_review", source="evidence_bundle"))
    return {
        "version": COPYRIGHT_REMEDIATION_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "claim": {
            "claimant": str(claim.get("claimant") or "não informado"),
            "content_type": kind,
            "start_seconds": start,
            "end_seconds": end,
            "segment_known": segment_known,
            "reference": str(claim.get("reference") or ""),
        },
        "recommended_actions": actions,
        "evidence_review": {
            "license_or_authorization_available": has_license,
            "possible_misidentification_evidence": has_error_evidence,
            "dispute_should_be_considered": dispute_eligible,
            "message": "Contestação requer direito de uso comprovável ou evidência concreta de identificação incorreta; crédito ou posse de cópia não bastam.",
        },
        "editing_boundary": "O plano remove ou substitui material reivindicado; não propõe mascarar, acelerar, espelhar ou alterar o conteúdo para burlar identificação.",
        "original_replacement_package": build_scene_replacement_package(
            claim={**claim, "start_seconds": start, "end_seconds": end, "content_type": kind},
        ),
    }
