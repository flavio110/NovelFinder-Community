from __future__ import annotations

from typing import Any

from novelfinder.services.original_asset_evidence import inspect_original_asset_evidence
from novelfinder.services.family_human_review import review_input_fingerprint, validate_family_human_review


REQUIRED_LOCALES = frozenset({"pt-BR", "en-US", "zh-Hans"})
FORBIDDEN_SOURCE_REUSE = frozenset({
    "claimed work title",
    "claimed work character names",
    "claimed work dialogue",
    "reference URLs",
    "existing video thumbnails",
})


def evaluate_family_recreation_review(
    plan: dict[str, Any] | None,
    brief: dict[str, Any] | None,
    asset_evidence: dict[str, Any] | None = None,
    human_review: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a local planning package without producing, uploading, or editing media."""
    plan = dict(plan or {})
    brief = dict(brief or {})
    scope = dict(plan.get("scope") or {})
    localizations = [item for item in (brief.get("localizations") or []) if isinstance(item, dict)]
    locales = {str(item.get("locale") or "") for item in localizations}
    evidence_record = dict(asset_evidence or {})
    evidence_inspection = inspect_original_asset_evidence(evidence_record.get("assets") or [])
    current_review_fingerprint = review_input_fingerprint(plan, brief, evidence_record)
    human_review_verdict = validate_family_human_review(
        human_review, expected_input_fingerprint=current_review_fingerprint,
    )
    checks = [
        {
            "name": "original_base",
            "ready": bool(plan) and scope.get("work_type") == "new_original_audiovisual_base",
            "message": "A base deve ser uma obra audiovisual nova.",
        },
        {
            "name": "no_claimed_material_reuse",
            "ready": scope.get("claimed_material_reused") is False,
            "message": "Nenhum material da obra reivindicada pode ser reutilizado.",
        },
        {
            "name": "no_youtube_action",
            "ready": str(scope.get("youtube_actions") or "").startswith("none"),
            "message": "O pacote deve continuar sem ações automáticas no YouTube.",
        },
        {
            "name": "three_localizations",
            "ready": REQUIRED_LOCALES.issubset(locales),
            "message": "Português, inglês e chinês simplificado devem estar preparados.",
        },
        {
            "name": "new_thumbnail_briefs",
            "ready": bool(localizations) and all(
                str(item.get("thumbnail_brief") or "").strip()
                and str(item.get("provenance") or "") == "new_original_metadata_and_thumbnail_brief"
                for item in localizations
            ),
            "message": "Cada idioma precisa de uma orientação de capa nova.",
        },
        {
            "name": "source_reuse_exclusions",
            "ready": FORBIDDEN_SOURCE_REUSE.issubset(
                {str(item) for item in (brief.get("forbidden_source_reuse") or [])}
            ),
            "message": "As exclusões de título, personagens, diálogos, URLs e miniaturas devem constar no briefing.",
        },
        {
            "name": "human_review_gate",
            "ready": bool(str(brief.get("review_gate") or "").strip()),
            "message": "A revisão humana final precisa estar registrada.",
        },
    ]
    pending = [check["name"] for check in checks if not check["ready"]]
    evidence_pending = [] if human_review_verdict.get("valid") else ["final_human_review"]
    if not evidence_inspection.get("ready"):
        evidence_pending = ["original_media_file", "asset_provenance_records", *evidence_pending]
    return {
        "ready_for_original_production_review": not pending,
        "publication_allowed": False,
        "media_generation_started": False,
        "publication_evidence_ready": not evidence_pending,
        "publication_evidence_pending": evidence_pending,
        "asset_evidence": evidence_inspection,
        "human_review": human_review_verdict,
        "checks": checks,
        "pending": pending,
    }
