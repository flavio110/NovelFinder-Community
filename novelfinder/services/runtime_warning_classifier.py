from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

VERSION = "0.9.11.4-r7.2.3.42.2-runtime-warning-classifier"

BENIGN_PATTERNS = (
    "dropout option adds dropout after all but last recurrent layer",
    "torch.nn.utils.weight_norm is deprecated",
    "Device set to use cuda:0",
)


def classify_runtime_line(text: str) -> dict[str, Any]:
    value = str(text or "")
    low = value.casefold()
    for pattern in BENIGN_PATTERNS:
        if pattern.casefold() in low:
            return {
                "severity": "info",
                "benign": True,
                "reason": pattern,
                "text": value,
            }
    return {"severity": "unknown", "benign": False, "text": value}


def write_runtime_health_note(root: Path | str, *, notes: list[dict[str, Any]]) -> Path:
    root = Path(root)
    out = root / "diagnostics" / "runtime_warning_classification.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": VERSION, "created_at": time.time(), "notes": notes[-200:]}
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    tmp.replace(out)
    return out
