"""Override aprovado de texto de linha traduzida, aplicado no fim de translate_segments.

config/translation_line_overrides.json guarda, para cada linha, o texto aprovado pelo dono e a
identidade exata do transcript (fingerprint da fonte), do modo semantico e do par de idiomas.
A troca so acontece se a fonte e o texto anterior baterem exatamente; caso contrario a traducao
para com erro explicito (OVERRIDE_*), para que uma mudanca de transcript ou de traducao nunca seja
aplicada as cegas. A linha trocada passa pelas mesmas funcoes deterministicas do pipeline e, em
seguida, _classify_final_quality recalcula quality_issues e acceptance_status de todas as linhas.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "translation_line_overrides.json"
SCHEMA = "translation_line_overrides_v1"
_FIELDS = (
    "approval_ref",
    "source_transcript_fingerprint",
    "translation_semantic_version",
    "source_language",
    "target_language",
    "row_id",
    "expected_source_text",
    "expected_old_text",
    "new_text",
)


@dataclass(frozen=True)
class LineOverride:
    approval_ref: str
    source_transcript_fingerprint: str
    translation_semantic_version: str
    source_language: str
    target_language: str
    row_id: int
    expected_source_text: str
    expected_old_text: str
    new_text: str
    enabled: bool
    note: str


def _lang(value: Any) -> str:
    return str(value or "").strip().replace("_", "-").casefold()


def _text(raw: dict[str, Any], key: str, index: int) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} sem texto em '{key}'")
    return value


def load_overrides(path: Path = CONFIG_PATH) -> list[LineOverride]:
    """Read the approved overrides. A missing file means none; any malformed entry raises."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"OVERRIDE_CONFIG_INVALID: {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("overrides"), list):
        raise ValueError(f"OVERRIDE_CONFIG_INVALID: {path.name}: schema '{SCHEMA}' e lista 'overrides' sao obrigatorios")
    items: list[LineOverride] = []
    keys: set[tuple[str, str, int]] = set()
    for index, raw in enumerate(data["overrides"]):
        if not isinstance(raw, dict):
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} nao e objeto")
        missing = [field for field in _FIELDS if field not in raw]
        if missing:
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} sem {missing}")
        row_id = raw["row_id"]
        if type(row_id) is not int or row_id <= 0:
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} com row_id invalido")
        enabled = raw.get("enabled", True)
        if type(enabled) is not bool:
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} com 'enabled' nao booleano")
        item = LineOverride(
            approval_ref=_text(raw, "approval_ref", index).strip(),
            source_transcript_fingerprint=_text(raw, "source_transcript_fingerprint", index).strip(),
            translation_semantic_version=_text(raw, "translation_semantic_version", index).strip(),
            source_language=_text(raw, "source_language", index).strip(),
            target_language=_text(raw, "target_language", index).strip(),
            row_id=row_id,
            expected_source_text=_text(raw, "expected_source_text", index),
            expected_old_text=_text(raw, "expected_old_text", index),
            new_text=_text(raw, "new_text", index),
            enabled=enabled,
            note=str(raw.get("note") or ""),
        )
        if item.new_text.strip() == item.expected_old_text.strip():
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} nao altera o texto (NO_CHANGE)")
        key = (item.source_transcript_fingerprint, _lang(item.target_language), item.row_id)
        if key in keys:
            raise ValueError(f"OVERRIDE_CONFIG_INVALID: entrada {index} repete a linha {row_id} do mesmo transcript e idioma")
        keys.add(key)
        items.append(item)
    return items


def _record(item: LineOverride, *, status: str, previous: str, warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "approval_ref": item.approval_ref,
        "row_id": item.row_id,
        "source_transcript_fingerprint": item.source_transcript_fingerprint,
        "translation_semantic_version": item.translation_semantic_version,
        "source_text": item.expected_source_text,
        "previous_text": previous,
        "new_text": item.new_text.strip(),
        "warnings": list(warnings or [])[:12],
    }


def apply_line_overrides(
    segments: list[Any],
    *,
    diagnostics: dict[str, Any],
    source_language: str,
    target_language: str,
    entity_bindings: list[tuple[str, str, str]] | None = None,
    config_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Apply the approved overrides that match this transcript, mode and language pair.

    Mutates the matching TimedSegment rows in place and stores the audit list in
    diagnostics['line_overrides']. Raises ValueError (OVERRIDE_*) when a matching row does not
    have the expected source text or previous text, or when the new text has a blocking issue.
    Entries for another transcript, mode or language are ignored.
    """
    from novelfinder.services.subtitle_quality import has_blocking_quality_issue
    from novelfinder.services.translation import (
        _is_real_translation,
        _quality_issues,
        _source_contexts_by_id,
        build_tts_text,
    )

    fingerprint = str(diagnostics.get("source_transcript_fingerprint") or "")
    mode = str(diagnostics.get("translation_semantic_version") or "")
    source_config = CONFIG_PATH if config_path is None else Path(config_path)
    wanted = [
        item for item in load_overrides(source_config)
        if item.enabled
        and item.source_transcript_fingerprint == fingerprint
        and item.translation_semantic_version == mode
        and _lang(item.source_language) == _lang(source_language)
        and _lang(item.target_language) == _lang(target_language)
    ]
    if not wanted:
        return []
    contexts = _source_contexts_by_id(segments)
    records: list[dict[str, Any]] = []
    for item in wanted:
        matches = [segment for segment in segments if int(segment.id) == item.row_id]
        if len(matches) != 1:
            raise ValueError(f"OVERRIDE_ROW_NOT_UNIQUE_OR_MISSING: linha {item.row_id}")
        segment = matches[0]
        if str(segment.text or "") != item.expected_source_text:
            raise ValueError(f"OVERRIDE_SOURCE_TEXT_MISMATCH: linha {item.row_id}")
        new_text = item.new_text.strip()
        current = str(segment.translated_text or "").strip()
        if current == new_text:
            records.append(_record(item, status="already_applied", previous=current))
            continue
        if current != item.expected_old_text.strip():
            raise ValueError(f"OVERRIDE_OLD_TEXT_MISMATCH: linha {item.row_id}: {current[:120]!r}")
        context = contexts.get(int(segment.id), {})
        probe = replace(segment, translated_text=new_text)
        issues = _quality_issues(
            probe,
            target_language,
            entity_bindings or [],
            context_before=context.get("before", ""),
            context_after=context.get("after", ""),
        )
        if has_blocking_quality_issue(issues) or not _is_real_translation(
            segment.text, new_text, target_language=target_language,
        ):
            raise ValueError(f"OVERRIDE_QUALITY_BLOCKER: linha {item.row_id}: {issues[:4]}")
        previous = segment.translated_text
        segment.translated_text = new_text
        segment.tts_text = build_tts_text(new_text, target_language)
        records.append(_record(item, status="applied", previous=previous, warnings=issues))
    diagnostics["line_overrides"] = records
    return records
