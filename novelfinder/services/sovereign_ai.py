"""Persisted 'sovereign AI' routing policy: how much (if any) processing is
allowed to leave the local machine, and under what content restrictions.

Pure local state — no network calls. The actual routing decision this
policy gates (which AI backend a given call uses) is Fase 2 work.

app.py saves the sidebar's values on every render, so saving must never
damage the file: an existing file that cannot be read, or whose known keys
hold values of an unexpected type, is left exactly as it is (the values
shown come from memory and sovereign_policy_file_status() says why); keys
this module does not know are kept; the file is only written when something
changed, and atomically.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_NF_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class SovereignPolicy:
    mode: str = "local_only"
    adult_project_mode: bool = False
    allow_lawful_adult_content: bool = False
    allow_external_ai_fallback: bool = False
    allow_external_for_adult_content: bool = False

    def external_provider_allowed(self, provider: str) -> bool:
        if self.mode == "local_only":
            return False
        return bool(self.allow_external_ai_fallback)

    def external_adult_allowed(self) -> bool:
        return self.external_provider_allowed("adult") and bool(self.allow_external_for_adult_content)

    def local_system_prefix(self) -> str:
        """Rules prepended to the system prompt of adult chat intents, using the
        same limits the image flow already applies."""
        lines = ["POLÍTICA SOBERANA DO NOVELFINDER:", f"- Modo: {self.mode}."]
        if self.allow_lawful_adult_content:
            lines.append(
                "- Conteúdo adulto legal somente com personagens fictícios claramente adultos "
                "(25 anos ou mais), consentimento explícito e nenhuma pessoa real."
            )
            lines.append("- Recuse pedidos que envolvam menores, falta de consentimento ou pessoas reais.")
        else:
            lines.append("- Conteúdo adulto não está habilitado; recuse pedidos desse tipo.")
        return "\n".join(lines)


def _path(project_root: Path) -> Path:
    return Path(project_root) / "data" / "config" / "sovereign_policy.json"


_file_status: dict[str, Any] = {"preserved": False, "reason": ""}


def load_sovereign_policy(project_root: Path | None = None) -> SovereignPolicy:
    from novelfinder.services.settings_file_guard import read_object, typed_values

    raw, _problem = read_object(_path(_NF_ROOT if project_root is None else project_root))
    good, _refused = typed_values(raw or {}, asdict(SovereignPolicy()))
    return SovereignPolicy(**good)


def save_sovereign_policy(updates: dict[str, Any], project_root: Path) -> SovereignPolicy:
    """Called by app.py on every render: when the file cannot be safely
    updated it is left as it is and the values live in memory (see
    sovereign_policy_file_status()), so a render never fails over it."""
    from novelfinder.services.settings_file_guard import read_object, typed_values, write_merged

    path = _path(project_root)
    defaults = asdict(SovereignPolicy())
    raw, problem = read_object(path)
    changes, _refused_updates = typed_values(updates, defaults)
    good, bad = typed_values(raw or {}, defaults)
    policy = SovereignPolicy(**{**defaults, **good, **changes})
    if raw is None or bad:
        _file_status.update(preserved=True, reason=problem or "valores com tipo inesperado: " + ", ".join(bad))
        return policy
    write_merged(path, raw, asdict(policy))
    _file_status.update(preserved=False, reason="")
    return policy


def sovereign_policy_file_status() -> dict[str, Any]:
    """Whether the last save left an existing file untouched, and why."""
    return dict(_file_status)


def audit_provider_route(*, provider: str, allowed: bool, reason: str, project_root: Path) -> None:
    log_path = Path(project_root) / "data" / "logs" / "sovereign_provider_audit.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at": time.time(), "provider": provider, "allowed": bool(allowed), "reason": reason}
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
