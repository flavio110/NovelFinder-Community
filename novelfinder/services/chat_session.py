"""Chat session state: message history, context compression for system/user injection."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any


_MAX_HISTORY_PAIRS = 20  # last N user+assistant pairs kept in context
_CONTEXT_CHARS = 5000    # max chars injected as history block


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant" | "tool"
    content: str
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


class ChatSession:
    def __init__(self, session_id: str = "") -> None:
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.messages: list[ChatMessage] = []

    def add(self, role: str, content: str, **meta: Any) -> ChatMessage:
        msg = ChatMessage(role=role, content=content, meta=meta)
        self.messages.append(msg)
        return msg

    def history_prompt(self, max_chars: int = _CONTEXT_CHARS) -> str:
        """Last N conversation pairs serialized as a context block."""
        pairs = [m for m in self.messages if m.role in ("user", "assistant")]
        pairs = pairs[-(_MAX_HISTORY_PAIRS * 2):]
        lines: list[str] = []
        for m in pairs:
            label = "Usuário" if m.role == "user" else "Assistente"
            lines.append(f"{label}: {m.content}")
        block = "\n".join(lines)
        if len(block) > max_chars:
            block = "...(histórico truncado)...\n" + block[-max_chars:]
        return block

    def last_user(self) -> str:
        for m in reversed(self.messages):
            if m.role == "user":
                return m.content
        return ""

    def clear(self) -> None:
        self.messages.clear()

    def to_list(self) -> list[dict[str, Any]]:
        return [
            {"role": m.role, "content": m.content, "meta": m.meta, "ts": m.created_at}
            for m in self.messages
        ]
