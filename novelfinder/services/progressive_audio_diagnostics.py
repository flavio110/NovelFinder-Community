from __future__ import annotations
import json
from pathlib import Path
from typing import Any

VERSION = "0.9.11.4-r7.2.3.33+REV18.5"


def scan_progressive_audio(root: Path | str) -> dict[str, Any]:
    root = Path(root)
    results = []
    for state_path in root.rglob("progressive_mix_state.json"):
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        files = [Path(x) for x in (state.get("files") or [])]
        missing = [str(p) for p in files if not p.is_file()]
        results.append({
            "state_path": str(state_path),
            "fingerprint": state.get("fingerprint"),
            "chunk_count": state.get("chunk_count"),
            "cache_hits": state.get("cache_hits"),
            "repaired_invalid_chunks": state.get("repaired_invalid_chunks") or [],
            "missing_files": missing,
            "final_audio_path": state.get("final_audio_path"),
            "final_audio_validation": state.get("final_audio_validation"),
            "concat_mode": (state.get("final_audio_validation") or {}).get("mode"),
            "concat_batch_count": (state.get("final_audio_validation") or {}).get("batch_count"),
        })
    report = {
        "version": VERSION,
        "mix_states": results,
        "count": len(results),
    }
    out = root / "diagnostics" / "progressive_audio_rev18_2.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)
    return report
