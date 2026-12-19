from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import ast
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable


def safe_filename(value: str, max_length: int = 90) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", normalized)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._")
    return (cleaned[:max_length] or "arquivo").strip()


def timestamp_hhmmss(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def timestamp_hhmmss_millis(seconds: float) -> str:
    """Preserve millisecond onset precision in machine-readable transcripts."""
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, rem = divmod(milliseconds, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def chunk_text(text: str, size: int = 14000, overlap: int = 700) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if size <= overlap:
        raise ValueError("O tamanho do bloco deve ser maior que a sobreposição.")

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            break_at = max(
                text.rfind("\n", start, end),
                text.rfind(". ", start, end),
                text.rfind("。", start, end),
                text.rfind("！", start, end),
                text.rfind("？", start, end),
            )
            if break_at > start + size // 2:
                end = break_at + 1

        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)

    return [item for item in chunks if item]


def limit_chunks(chunks: list[str], maximum: int) -> list[str]:
    """Seleciona blocos representativos sem criar prompts gigantes.

    Versões antigas concatenavam dezenas de blocos quando a transcrição era
    longa. Isso mantinha o número de chamadas baixo, mas podia produzir prompts
    enormes e fazer modelos gratuitos falharem por contexto/tokens. Agora o
    começo, meio e fim do vídeo são amostrados uniformemente, mantendo cada
    prompt no tamanho original de ``chunk_text``.
    """
    if maximum <= 0 or not chunks:
        return []
    if len(chunks) <= maximum:
        return chunks
    if maximum == 1:
        return [chunks[len(chunks) // 2]]

    last = len(chunks) - 1
    indexes = [
        round(position * last / (maximum - 1))
        for position in range(maximum)
    ]
    # ``round`` pode repetir índice em listas pequenas; preserve a ordem e
    # complete com índices ainda não usados quando necessário.
    unique_indexes: list[int] = []
    seen: set[int] = set()
    for index in indexes:
        if index not in seen:
            seen.add(index)
            unique_indexes.append(index)
    if len(unique_indexes) < maximum:
        for index in range(len(chunks)):
            if index not in seen:
                seen.add(index)
                unique_indexes.append(index)
                if len(unique_indexes) >= maximum:
                    break
    unique_indexes.sort()
    return [chunks[index] for index in unique_indexes[:maximum]]


def _balanced_json_candidates(text: str) -> list[str]:
    """Extrai objetos JSON completos respeitando strings e escapes."""
    candidates: list[str] = []
    starts: list[int] = []
    depth = 0
    in_string = False
    escaped = policy_site_value('legacy.novelfinder.utils.escaped.L102', 'site_c09c294b6f0b54e06e48bced')

    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = policy_site_value('legacy.novelfinder.utils.escaped.L107', 'site_483cd2c8f4a97997549eb37f')
            elif char == "\\":
                escaped = policy_site_value('legacy.novelfinder.utils.escaped.L109', 'site_1ba36d5eb1f0cb3d80129263')
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                starts.append(index)
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and starts:
                candidates.append(text[starts.pop():index + 1])

    return candidates


def _repair_json_text(candidate: str) -> str:
    """Faz reparos conservadores em JSON truncado ou com vírgula final."""
    candidate = candidate.strip().lstrip("\ufeff")
    candidate = candidate.replace("“", '"').replace("”", '"')
    candidate = candidate.replace("‘", "'").replace("’", "'")
    candidate = re.sub(r",\s*([}\]])", r"\1", candidate)

    output: list[str] = []
    stack: list[str] = []
    in_string = False
    escaped = policy_site_value('legacy.novelfinder.utils.escaped.L138', 'site_cb7e544da08cd564dbced5fd')

    for char in candidate:
        if in_string:
            if escaped:
                output.append(char)
                escaped = policy_site_value('legacy.novelfinder.utils.escaped.L144', 'site_28e0d9ea1b4ea96aa572b465')
                continue
            if char == "\\":
                output.append(char)
                escaped = policy_site_value('legacy.novelfinder.utils.escaped.L148', 'site_ed25cff4e05507e9cd685417')
                continue
            if char == '"':
                output.append(char)
                in_string = False
                continue
            if char in "\r\n":
                output.append("\\n")
                continue
            if ord(char) < 0x20:
                continue
            output.append(char)
            continue

        if char == '"':
            in_string = True
            output.append(char)
        elif char == "{":
            stack.append("}")
            output.append(char)
        elif char == "[":
            stack.append("]")
            output.append(char)
        elif char in "}]":
            if stack and stack[-1] == char:
                stack.pop()
                output.append(char)
            elif not stack:
                # Ignora fechamento extra no final.
                continue
            else:
                # Fecha estruturas intermediárias antes do caractere atual.
                while stack and stack[-1] != char:
                    output.append(stack.pop())
                if stack:
                    stack.pop()
                    output.append(char)
        else:
            output.append(char)

    if escaped:
        output.append("\\")
    if in_string:
        output.append('"')
    while stack:
        output.append(stack.pop())

    repaired = "".join(output)
    repaired = re.sub(r",\s*([}\]])", r"\1", repaired)
    return repaired


def extract_json_object(text: str) -> dict[str, Any]:
    """Lê JSON puro, cercado por markdown ou levemente malformado."""
    text = text.strip().lstrip("\ufeff")
    candidates: list[str] = []

    fenced_blocks = re.findall(
        r"```(?:json)?\s*(.*?)\s*```",
        text,
        flags=re.S | re.I,
    )
    candidates.extend(fenced_blocks)
    candidates.extend(_balanced_json_candidates(text))

    first = text.find("{")
    last = text.rfind("}")
    if first >= 0 and last > first:
        candidates.append(text[first:last + 1])
    elif first >= 0:
        candidates.append(text[first:])
    candidates.append(text)

    unique_candidates: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        candidate = candidate.strip()
        if candidate and candidate not in seen:
            seen.add(candidate)
            unique_candidates.append(candidate)

    last_error: Exception | None = None
    for candidate in unique_candidates:
        variants = [candidate, _repair_json_text(candidate)]
        for variant in variants:
            try:
                value = json.loads(variant)
                if isinstance(value, dict):
                    return value
            except Exception as exc:  # noqa: BLE001
                last_error = exc

            # Fallback seguro para respostas parecidas com dicionário Python.
            try:
                value = ast.literal_eval(variant)
                if isinstance(value, dict):
                    return value
            except Exception as exc:  # noqa: BLE001
                last_error = exc

    preview = text[:800].replace("\n", " ")
    raise ValueError(
        "A IA não devolveu um JSON recuperável. "
        f"Início da resposta: {preview}"
    ) from last_error


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_text
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def unique_strings(values: Iterable[str], limit: int | None = None) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        value = str(value).strip()
        key = value.casefold()
        if not value or key in seen:
            continue
        seen.add(key)
        output.append(value)
        if limit is not None and len(output) >= limit:
            break
    return output
