from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

PUBLIC_RELEASE_RISK_AGENT_VERSION = "0.9.11.4-r7.3"


_ALTERNATIVES: dict[str, list[dict[str, str]]] = {
    "origin_missing": [
        {"action": "registrar_origem", "label": "Registrar a origem e a licença antes de publicar"},
        {"action": "use_original", "label": "Substituir por material próprio ou com licença verificável"},
        {"action": "keep_private", "label": "Manter como privado até concluir a revisão"},
    ],
    "rights_evidence": [
        {"action": "replace_asset", "label": "Trocar vídeo, música, imagem ou trecho por ativo licenciado/original"},
        {"action": "license_asset", "label": "Obter e guardar licença ou autorização verificável"},
        {"action": "remove_segment", "label": "Cortar o trecho de terceiro da cópia de publicação"},
    ],
    "reused_content": [
        {"action": "create_original", "label": "Criar vídeo e áudio originais para a publicação"},
        {"action": "licensed_adaptation", "label": "Publicar somente com licença que permita adaptação e distribuição"},
        {"action": "remove_from_release", "label": "Retirar o material reutilizado do pacote público"},
    ],
    "image_privacy": [
        {"action": "blur_copy", "label": "Aplicar desfoque na cópia de publicação"},
        {"action": "crop_or_cut", "label": "Recortar ou remover a cena da cópia"},
        {"action": "obtain_consent", "label": "Registrar consentimento quando aplicável"},
    ],
    "possible_license_plates": [
        {"action": "blur_copy", "label": "Aplicar desfoque automático nas regiões marcadas"},
        {"action": "crop_or_cut", "label": "Recortar ou remover os segundos marcados"},
        {"action": "manual_review", "label": "Conferir os frames antes do envio"},
    ],
    "trademarks": [
        {"action": "remove_or_blur_brand", "label": "Remover, desfocar ou trocar a marca na cópia"},
        {"action": "remove_affiliation_claim", "label": "Retirar alegação de parceria, patrocínio ou afiliação"},
        {"action": "seek_permission", "label": "Obter autorização para o uso pretendido"},
    ],
    "metadata_truth": [
        {"action": "rewrite_metadata", "label": "Reescrever título, descrição e miniatura para refletir o conteúdo"},
        {"action": "remove_unverified_claim", "label": "Retirar nomes, promessas ou afirmações não verificadas"},
    ],
    "synthetic_disclosure": [
        {"action": "add_disclosure", "label": "Adicionar a informação de mídia sintética onde a plataforma exigir"},
        {"action": "review_platform_rules", "label": "Revisar a regra da plataforma antes do envio"},
    ],
    "audio_rights": [
        {"action": "replace_audio", "label": "Trocar por trilha, voz ou efeito com licença verificável"},
        {"action": "license_audio", "label": "Obter autorização de distribuição para a faixa"},
        {"action": "remove_audio_segment", "label": "Remover a faixa ou o trecho da cópia pública"},
    ],
}


def _finding(code: str, level: str, area: str, message: str) -> dict[str, Any]:
    return {"code": code, "level": level, "area": area, "message": message, "alternatives": _ALTERNATIVES.get(code, [])}


def assess_public_release_risks(
    *,
    provenance: dict[str, Any] | None,
    privacy_report: dict[str, Any] | None = None,
    contains_synthetic_media: bool = False,
    assets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Evidence-based pre-publication warnings; it does not make legal conclusions."""
    origin = (provenance or {}).get("origin") if isinstance((provenance or {}).get("origin"), dict) else {}
    findings: list[dict[str, str]] = []
    if str(origin.get("status") or "") != "informada":
        findings.append(_finding("origin_missing", "high", "direitos autorais", "A origem do vídeo ainda não foi registrada; revise titularidade, licença ou autorização antes do envio."))
    findings.extend([
        _finding("rights_evidence", "high", "direitos autorais", "Guarde prova de licença, cessão ou autorização para vídeo, áudio, música, imagens e trechos de terceiros."),
        _finding("reused_content", "high", "plataforma", "Dublagem, cortes, nova capa ou metadados não comprovam originalidade nem autorização; revise riscos de Content ID e conteúdo reutilizado."),
        _finding("image_privacy", "medium", "privacidade", "Revise rostos, placas, endereços, documentos, telas de celular, vozes identificáveis e pessoas vulneráveis antes da publicação."),
        _finding("trademarks", "medium", "marcas", "Revise uso de logotipos, embalagens, nomes comerciais e alegações que possam sugerir patrocínio ou afiliação inexistente."),
        _finding("metadata_truth", "medium", "metadados", "Título, descrição e miniatura devem representar o vídeo; não use nomes, obras ou promessas que induzam o público ao erro."),
    ])
    if contains_synthetic_media:
        findings.append(_finding("synthetic_disclosure", "medium", "mídia sintética", "Registre que há mídia sintética e revise as exigências de rotulagem da plataforma escolhida."))
    privacy_count = int(((privacy_report or {}).get("summary") or {}).get("possible_license_plates") or 0)
    if privacy_count:
        findings.append(_finding("possible_license_plates", "high", "privacidade", f"OCR encontrou {privacy_count} possível(is) placa(s); revise e aplique desfoque na cópia de publicação."))
    audio_assets = [item for item in (assets or []) if isinstance(item, dict) and item.get("available") and item.get("kind") == "audio"]
    if audio_assets:
        findings.append(_finding("audio_rights", "high", "áudio", "Faixas de áudio adicionais também exigem verificação de licença e direitos de distribuição."))
    blocking = [item["code"] for item in findings if item["level"] == "high"]
    return {
        "version": PUBLIC_RELEASE_RISK_AGENT_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "triagem preventiva para publicação pública",
        "findings": findings,
        "summary": {"high_risk_count": len(blocking), "requires_human_review": bool(blocking), "blocking_codes": blocking},
        "scope": "alertas operacionais; não substitui licença, autorização ou aconselhamento jurídico.",
    }
