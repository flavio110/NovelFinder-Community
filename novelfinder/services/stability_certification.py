from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import wave
from typing import Any

CERTIFICATION_VERSION = "1.0.1-rc1-foundation-5"
EVIDENCE_RELATIVE = Path("data") / "diagnostics" / "stable_101_rc1_evidence.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _short_base(root: Path) -> Path:
    if os.name == "nt":
        candidate = Path(r"C:\NFTemp")
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except OSError:
            pass
    candidate = root / "data" / "tmp" / "NFTemp"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def handle_release_cycle(root: Path, *, cycles: int = 2) -> dict[str, Any]:
    """Prove that SQLite, WAV and ordinary files can be closed and deleted.

    This is intentionally small and offline. On Windows, rename/delete after close is
    a practical detector for the handle leaks that previously produced WinError 32.
    """
    root = Path(root).resolve()
    cycles = max(1, min(int(cycles), 5))
    base = _short_base(root)
    failures: list[dict[str, str]] = []
    completed = 0

    for index in range(cycles):
        workspace = Path(tempfile.mkdtemp(prefix=f"nf_handle_{index}_", dir=str(base)))
        try:
            db = workspace / "probe.sqlite"
            with closing(sqlite3.connect(db, timeout=5.0)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE probe(id INTEGER PRIMARY KEY, value TEXT)")
                conn.execute("INSERT INTO probe(value) VALUES (?)", ("ok",))
                conn.commit()
                value = conn.execute("SELECT value FROM probe LIMIT 1").fetchone()
                if not value or value[0] != "ok":
                    raise RuntimeError("sqlite_readback_failed")
            for suffix in ("-wal", "-shm"):
                Path(str(db) + suffix).unlink(missing_ok=True)
            db_renamed = workspace / "probe.closed.sqlite"
            os.replace(db, db_renamed)
            db_renamed.unlink()

            wav = workspace / "probe.wav"
            with wave.open(str(wav), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16000)
                writer.writeframes(b"\x00\x00" * 1600)
            with wave.open(str(wav), "rb") as reader:
                if reader.getnchannels() != 1 or reader.getframerate() != 16000:
                    raise RuntimeError("wav_readback_failed")
                reader.readframes(64)
            wav_renamed = workspace / "probe.closed.wav"
            os.replace(wav, wav_renamed)
            wav_renamed.unlink()

            ordinary = workspace / "probe.bin"
            with ordinary.open("wb") as stream:
                stream.write(b"novelfinder")
            ordinary_renamed = workspace / "probe.closed.bin"
            os.replace(ordinary, ordinary_renamed)
            ordinary_renamed.unlink()

            workspace.rmdir()
            completed += 1
        except Exception as exc:  # noqa: BLE001
            failures.append({"cycle": str(index + 1), "error": f"{type(exc).__name__}: {exc}"})
            try:
                for item in workspace.iterdir():
                    item.unlink(missing_ok=True)
                workspace.rmdir()
            except OSError:
                pass

    readiness = "functional" if completed == cycles and not failures else "blocked"
    return {
        "readiness": readiness,
        "message": (
            f"{completed}/{cycles} ciclos SQLite/WAV liberaram os arquivos sem resíduos."
            if readiness == "functional"
            else f"Liberação de handles falhou em {len(failures)} ciclo(s)."
        ),
        "cycles_requested": cycles,
        "cycles_completed": completed,
        "failures": failures,
        "base": str(base),
        "windows_lock_semantics": os.name == "nt",
    }


def load_evidence(root: Path) -> dict[str, Any]:
    path = Path(root) / EVIDENCE_RELATIVE
    if not path.is_file():
        return {"version": CERTIFICATION_VERSION, "installer_consecutive_passes": 0, "history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {"version": CERTIFICATION_VERSION, "installer_consecutive_passes": 0, "history": []}


def record_installer_pass(root: Path, *, patch_id: str, success: bool) -> dict[str, Any]:
    root = Path(root).resolve()
    data = load_evidence(root)
    previous = int(data.get("installer_consecutive_passes") or 0)
    count = previous + 1 if success else 0
    history = list(data.get("history") or [])[-19:]
    history.append({"timestamp_utc": _utc_now(), "kind": "installer", "patch_id": patch_id, "success": bool(success)})
    data.update({
        "version": CERTIFICATION_VERSION,
        "installer_consecutive_passes": count,
        "history": history,
        "updated_at_utc": _utc_now(),
    })
    _atomic_json(root / EVIDENCE_RELATIVE, data)
    return data


def record_runtime_evidence(root: Path, key: str, readiness: str, **details: Any) -> dict[str, Any]:
    root = Path(root).resolve()
    data = load_evidence(root)
    runtime = dict(data.get("runtime_evidence") or {})
    runtime[str(key)] = {"readiness": str(readiness), "timestamp_utc": _utc_now(), **details}
    data["runtime_evidence"] = runtime
    data["updated_at_utc"] = _utc_now()
    _atomic_json(root / EVIDENCE_RELATIVE, data)
    return data


def gate_evidence(root: Path) -> dict[str, Any]:
    data = load_evidence(root)
    result = dict(data.get("runtime_evidence") or {})
    result["installer_consecutive_passes"] = int(data.get("installer_consecutive_passes") or 0)
    return result
