from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
from typing import Any

from novelfinder.services.module_registry import module_catalog
from novelfinder.services.project_state_v2 import UniversalProjectState
from novelfinder.services.safe_io_policy import sqlite_connection, validated_json_write

BENCHMARK_VERSION = "1.1-foundation-1"


def run_foundation_benchmark(root: Path | str | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    checks: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(condition), "detail": detail})

    with tempfile.TemporaryDirectory(prefix="novelfinder_foundation_") as td:
        base = Path(td)
        artifact = base / "artifact.bin"
        artifact.write_bytes(b"valid-artifact")
        state = UniversalProjectState(base / "project_state.json")
        state.mark_complete("translation", input_value={"lang":"pt-BR","text":"hello"}, artifacts=[artifact])
        check("state_reuse", state.reusable("translation", input_value={"lang":"pt-BR","text":"hello"}))
        check("state_fingerprint_change", not state.reusable("translation", input_value={"lang":"pt-BR","text":"changed"}))

        # Metadata-only must not invalidate translation/TTS/master, only metadata and publication.
        for stage in ("tts","master_video","metadata","publication"):
            state.mark_complete(stage, input_value={"stage":stage}, artifacts=[artifact])
        invalid = set(state.invalidate_metadata_only())
        check("metadata_minimal_invalidation", invalid <= {"metadata","publication"} and "translation" not in invalid and "tts" not in invalid and "master_video" not in invalid, str(sorted(invalid)))

        # Voice change must not invalidate translation, but should invalidate voice-dependent outputs.
        state2 = UniversalProjectState(base / "project_state_voice.json")
        for stage in ("translation","voice_cast","tts","dubbing","audio_mix","master_video","metadata","publication"):
            state2.mark_complete(stage, input_value={"stage":stage}, artifacts=[artifact])
        invalid2 = set(state2.invalidate_voice())
        check("voice_minimal_invalidation", "translation" not in invalid2 and {"voice_cast","tts","dubbing","audio_mix","master_video","publication"} <= invalid2, str(sorted(invalid2)))

        db = base / "handles.sqlite"
        with sqlite_connection(db) as con:
            con.execute("create table sample(x integer)")
            con.execute("insert into sample values(1)")
        renamed = base / "handles.renamed.sqlite"
        db.replace(renamed)
        renamed.unlink()
        check("sqlite_handle_closed", not renamed.exists())

        doc = base / "validated.json"
        validated_json_write(doc, {"ok":True,"version":BENCHMARK_VERSION})
        check("atomic_json_valid", json.loads(doc.read_text(encoding="utf-8"))["ok"] is True)
        check("module_registry_14", len(module_catalog()) == 14, str(len(module_catalog())))

    result = {
        "version": BENCHMARK_VERSION,
        "mode": "economic_foundation_only",
        "expensive_steps_executed": [],
        "elapsed_seconds": round(time.perf_counter() - started, 4),
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
    }
    if root is not None:
        target = Path(root) / "diagnostics" / "FOUNDATION_BENCHMARK_1_1.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        validated_json_write(target, result)
    return result
