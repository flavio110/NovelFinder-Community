"""Writes a small heartbeat file so external watchers (boot scripts, health
checks) can tell which UI stage the Streamlit process has reached."""
from __future__ import annotations

import json
import time
from pathlib import Path


def publish(project_root: Path, stage: str, ready: bool) -> None:
    liveness_path = Path(project_root) / "data" / "logs" / "ui_liveness.json"
    liveness_path.parent.mkdir(parents=True, exist_ok=True)
    from novelfinder.services.safe_io import atomic_write_text

    atomic_write_text(
        liveness_path,
        json.dumps({"stage": stage, "ready": ready, "updated_at": time.time()}),
        encoding="utf-8",
    )
