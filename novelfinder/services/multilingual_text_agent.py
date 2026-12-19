from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TextInterpretation:
    text: str
    original: str
    status: str
    confidence: float
    encoding: str = ""


def interpret_text(value: Any) -> TextInterpretation:
    """Interpret display text without overwriting the original source value.

    The agent repairs the established GBK/Latin-1 mojibake pattern only when
    the signal is strong. It reports lost characters instead of inventing text.
    """
    original = str(value or "").strip()
    if not original:
        return TextInterpretation("", original, "empty", 1.0)
    if "\ufffd" in original:
        return TextInterpretation("", original, "unrecoverable", 0.0)
    try:
        repaired = original.encode("latin-1").decode("gb18030")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return TextInterpretation(original, original, "unchanged", 1.0)
    source_cjk = sum("\u3400" <= char <= "\u9fff" for char in original)
    repaired_cjk = sum("\u3400" <= char <= "\u9fff" for char in repaired)
    nonspace = [char for char in original if not char.isspace()]
    latin1_high_ratio = sum(ord(char) >= 0x80 for char in nonspace) / len(nonspace) if nonspace else 0.0
    if source_cjk == 0 and repaired_cjk >= 2 and latin1_high_ratio >= 0.55:
        return TextInterpretation(repaired, original, "recovered", 0.96, "gb18030-from-latin-1")
    return TextInterpretation(original, original, "unchanged", 1.0)


class MultilingualMetadataAgent:
    """Keeps metadata text readable before the existing locale generator runs."""

    locales = ("pt-BR", "en-US", "zh-Hans")

    _title_templates = {
        "pt-BR": ("{title} | Hist\u00f3ria dublada em portugu\u00eas", "Conhe\u00e7a {title}", "{title}: uma hist\u00f3ria para descobrir"),
        "en-US": ("{title} | Story dubbed in English", "Discover {title}", "{title}: a story to explore"),
        "zh-Hans": ("{title}\uff5c\u4e2d\u6587\u6545\u4e8b", "\u53d1\u73b0\u300a{title}\u300b", "{title}\uff1a\u503c\u5f97\u53d1\u73b0\u7684\u6545\u4e8b"),
    }


    def prepare_context(self, value: Any) -> dict[str, Any]:
        interpretation = interpret_text(value)
        return {
            "text": interpretation.text,
            "status": interpretation.status,
            "confidence": interpretation.confidence,
            "original_preserved": interpretation.original != interpretation.text,
            "encoding": interpretation.encoding,
        }

    def clean_localizations(self, localizations: dict[str, Any]) -> dict[str, dict[str, str]]:
        cleaned: dict[str, dict[str, str]] = {}
        for locale, payload in dict(localizations or {}).items():
            values = dict(payload or {}) if isinstance(payload, dict) else {}
            cleaned[str(locale)] = {
                "title": interpret_text(values.get("title")).text,
                "description": interpret_text(values.get("description")).text,
            }
        return cleaned

    def creative_title_candidates(self, title: Any, locale: str) -> list[str]:
        """Create local, factual title variants without fabricating story details."""
        clean_title = interpret_text(title).text[:100]
        if not clean_title:
            return []
        templates = self._title_templates.get(str(locale), self._title_templates["pt-BR"])
        values: list[str] = []
        for template in templates:
            candidate = template.format(title=clean_title)[:100].strip()
            if candidate and candidate not in values:
                values.append(candidate)
        return values

    def metadata_reset_plan(
        self,
        *,
        source_path: Path | str,
        output_path: Path | str,
        title: Any,
        description: Any,
    ) -> dict[str, Any]:
        """Create, but never execute, a lossless metadata-reset plan for one video."""
        source = Path(source_path)
        output = Path(output_path)
        if not str(source).strip() or not str(output).strip() or source == output:
            raise ValueError("A cópia de vídeo precisa ter um caminho de saída diferente.")
        cleaned_title = interpret_text(title).text[:100]
        cleaned_description = interpret_text(description).text[:5000]
        return {
            "status": "PLAN_READY",
            "source_path": str(source),
            "output_path": str(output),
            "original_preserved": True,
            "execution_requires_approval": True,
            "removes": ["container_metadata", "chapter_metadata"],
            "applies": {"title": cleaned_title, "description": cleaned_description},
            "command": [
                "ffmpeg", "-y", "-i", str(source), "-map", "0",
                "-map_metadata", "-1", "-map_chapters", "-1", "-c", "copy",
                "-metadata", f"title={cleaned_title}",
                "-metadata", f"description={cleaned_description}", str(output),
            ],
        }

    def publication_checklist(self) -> list[dict[str, str]]:
        """Describe the complete automatic publication package without publishing it."""
        return [
            {"step": "interpret_text", "purpose": "Recuperar texto com codifica\u00e7\u00e3o revers\u00edvel e sinalizar perda irrevers\u00edvel."},
            {"step": "localized_metadata", "purpose": "Criar t\u00edtulo e descri\u00e7\u00e3o em portugu\u00eas, ingl\u00eas e chin\u00eas com fatos confirmados."},
            {"step": "title_variants", "purpose": "Preparar tr\u00eas candidatos criativos por idioma para revis\u00e3o ou teste A/B."},
            {"step": "thumbnail_candidates", "purpose": "Selecionar tr\u00eas capas a partir de cenas reais do v\u00eddeo."},
            {"step": "metadata_reset_copy", "purpose": "Remover metadados antigos apenas em uma c\u00f3pia nova do arquivo."},
            {"step": "captions_and_audio", "purpose": "Conferir faixas de \u00e1udio e legendas por idioma antes do pacote."},
            {"step": "private_review", "purpose": "Enviar como privado e exigir revis\u00e3o antes de publicar ou agendar."},
        ]
