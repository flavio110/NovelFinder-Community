from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .token_economy_router_a1 import estimate_tokens

VERSION = "A1.0-context-budget"


@dataclass(frozen=True)
class ContextChunk:
    text: str
    priority: int = 50
    label: str = "context"


@dataclass(frozen=True)
class ContextBuild:
    text: str
    estimated_tokens: int
    included_labels: tuple[str, ...]
    dropped_labels: tuple[str, ...]
    truncated: bool


def _truncate_to_tokens(text: str, token_budget: int) -> str:
    if token_budget <= 0:
        return ""
    max_chars = max(0, token_budget * 3)
    if len(text) <= max_chars:
        return text
    if max_chars <= 32:
        return text[:max_chars]
    return text[: max_chars - 20] + "\n...[TRUNCATED]..."


def build_context(*, task: str, chunks: Iterable[ContextChunk] = (), token_budget: int = 24000, reserve_output_tokens: int = 1200) -> ContextBuild:
    usable = max(64, int(token_budget) - max(0, int(reserve_output_tokens)))
    task = str(task or "")
    task_block = "[TASK]\n" + task
    remaining = max(0, usable - estimate_tokens(task_block))

    ordered = sorted(list(chunks), key=lambda item: (-int(item.priority), item.label))
    included: list[str] = []
    dropped: list[str] = []
    parts: list[str] = []
    truncated = False

    for chunk in ordered:
        text = str(chunk.text or "").strip()
        if not text:
            continue
        prefix = f"[{chunk.label}]\n"
        prefix_tokens = estimate_tokens(prefix)
        if remaining <= prefix_tokens:
            dropped.append(chunk.label)
            continue
        full = prefix + text
        need = estimate_tokens(full)
        if need <= remaining:
            parts.append(full)
            included.append(chunk.label)
            remaining -= need
            continue
        content_budget = max(0, remaining - prefix_tokens)
        if content_budget >= 32:
            reduced = _truncate_to_tokens(text, content_budget)
            if reduced:
                parts.append(prefix + reduced)
                included.append(chunk.label)
                truncated = True
                remaining = 0
                continue
        dropped.append(chunk.label)

    final = ("\n\n".join(parts) + "\n\n" if parts else "") + task_block
    return ContextBuild(
        text=final,
        estimated_tokens=estimate_tokens(final),
        included_labels=tuple(included),
        dropped_labels=tuple(dropped),
        truncated=truncated or bool(dropped),
    )
