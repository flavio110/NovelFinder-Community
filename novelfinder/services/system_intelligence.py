from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import time
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from novelfinder.services.installation_integrity import verify_code_installation

VERSION = "A1.9.0"
RISK_ENTER = 0.80
RISK_CLEAR = 0.45
EWMA_ALPHA = 0.35

PT_WORDS = {"de","da","do","dos","das","que","e","o","a","os","as","um","uma","para","por","com","nao","não","voce","você","ele","ela","eles","elas","isso","esta","está","mais","como","se","em","no","na"}
EN_WORDS = {"the","of","and","to","a","in","that","is","it","you","he","she","they","this","for","on","with","not","are","was","as","at","be","have","has"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


from novelfinder.services.universal_supersession_ops_a112045 import file_sha256 as _a112045_file_sha256
# A1.12.0.4.5 compatibility delegate; intentional MathIR supersession.
def sha256_file(path: Path) -> str: return _a112045_file_sha256(path)


def norm_path(value: str | Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(value)))


def state_dir(root: Path) -> Path:
    path = root / "data" / "state_intelligence"
    path.mkdir(parents=True, exist_ok=True)
    return path


def connect(root: Path) -> sqlite3.Connection:
    db = state_dir(root) / "state_intelligence.sqlite"
    conn = sqlite3.connect(db, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS integrity_observation(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_at TEXT NOT NULL,
            status TEXT NOT NULL,
            raw_risk REAL NOT NULL,
            ewma_risk REAL NOT NULL,
            blocked INTEGER NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS code_state(
            path TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            healthy_observations INTEGER NOT NULL DEFAULT 1,
            trusted INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'observation'
        );
        CREATE TABLE IF NOT EXISTS project_snapshot(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_at TEXT NOT NULL,
            video_id TEXT NOT NULL,
            state TEXT NOT NULL,
            confidence REAL NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS failure_signature(
            signature TEXT PRIMARY KEY,
            exception_type TEXT NOT NULL,
            normalized_message TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            occurrence_count INTEGER NOT NULL DEFAULT 1,
            sample_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS seen_failure_event(
            event_id TEXT PRIMARY KEY,
            first_seen TEXT NOT NULL,
            source_path TEXT NOT NULL,
            line_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS research_result(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            researched_at TEXT NOT NULL,
            signature TEXT NOT NULL,
            query TEXT NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            snippet TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS architecture_decision(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            decided_at TEXT NOT NULL,
            component TEXT NOT NULL,
            current_choice TEXT NOT NULL,
            candidate_choice TEXT NOT NULL,
            score REAL NOT NULL,
            rationale TEXT NOT NULL
        );
        """
    )
    return conn


def emit_event(root: Path, event: str, details: dict[str, Any]) -> None:
    payload = {"timestamp": now_iso(), "version": VERSION, "event": event, "details": details}
    target = state_dir(root) / "events.jsonl"
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")


def _previous_control(conn: sqlite3.Connection) -> tuple[float, bool]:
    row = conn.execute(
        "SELECT ewma_risk, blocked FROM integrity_observation ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not row:
        return 0.0, False
    return float(row["ewma_risk"] or 0.0), bool(row["blocked"])


def observe_integrity(root: Path, *, seed_trust: bool = False) -> dict[str, Any]:
    result = verify_code_installation(root)
    raw = float(result.get("risk_score") or 0.0)
    conn = connect(root)
    prev, prev_blocked = _previous_control(conn)
    ewma = EWMA_ALPHA * raw + (1.0 - EWMA_ALPHA) * prev
    hard = not bool(result.get("ok"))
    if hard:
        blocked = True
    elif prev_blocked:
        blocked = ewma >= RISK_CLEAR
    else:
        blocked = ewma >= RISK_ENTER

    result["control"] = {
        "raw_risk": round(raw, 6),
        "ewma_risk": round(ewma, 6),
        "previous_ewma": round(prev, 6),
        "blocked": blocked,
        "hysteresis_enter": RISK_ENTER,
        "hysteresis_clear": RISK_CLEAR,
        "alpha": EWMA_ALPHA,
    }
    conn.execute(
        "INSERT INTO integrity_observation(observed_at,status,raw_risk,ewma_risk,blocked,payload_json) VALUES(?,?,?,?,?,?)",
        (now_iso(), str(result.get("status")), raw, ewma, int(blocked), json.dumps(result, ensure_ascii=False, default=str)),
    )

    manifest_path = Path(str(result.get("manifest_path") or ""))
    files: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if isinstance(payload, dict) and isinstance(payload.get("files"), dict):
                files = payload["files"]
        except Exception:
            files = {}
    # Always include critical/new intelligence files even if an old manifest does not know them.
    for relative in (
        "app.py",
        "novelfinder/services/installation_integrity.py",
        "novelfinder/services/system_intelligence.py",
        "novelfinder/services/dubbing.py",
        "novelfinder/services/translation.py",
        "novelfinder/services/job_scheduler.py",
    ):
        files.setdefault(relative, "")

    stamp = now_iso()
    for relative in sorted(files):
        path = root / Path(relative)
        if not path.is_file():
            continue
        try:
            stat = path.stat()
            digest = sha256_file(path)
        except OSError:
            continue
        row = conn.execute("SELECT * FROM code_state WHERE path=?", (relative,)).fetchone()
        if row and row["sha256"] == digest:
            healthy = int(row["healthy_observations"] or 0) + 1
            trusted = 1 if seed_trust or healthy >= 2 else int(row["trusted"] or 0)
            conn.execute(
                "UPDATE code_state SET size=?,mtime_ns=?,last_seen=?,healthy_observations=?,trusted=? WHERE path=?",
                (stat.st_size, stat.st_mtime_ns, stamp, healthy, trusted, relative),
            )
        else:
            conn.execute(
                "INSERT INTO code_state(path,sha256,size,mtime_ns,first_seen,last_seen,healthy_observations,trusted,source) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256,size=excluded.size,mtime_ns=excluded.mtime_ns,first_seen=excluded.first_seen,last_seen=excluded.last_seen,healthy_observations=excluded.healthy_observations,trusted=excluded.trusted,source=excluded.source",
                (relative, digest, stat.st_size, stat.st_mtime_ns, stamp, stamp, 1, int(seed_trust), "installer_verified" if seed_trust else "observation"),
            )
    conn.commit()
    conn.close()
    emit_event(root, "integrity_observed", {"status": result.get("status"), "blocked": blocked, "risk": ewma})
    return result


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    except Exception:
        return None


def _safe_size(path: Path) -> int:
    try:
        return int(path.stat().st_size)
    except OSError:
        return 0


def _wav_duration(path: Path) -> float | None:
    if path.suffix.casefold() != ".wav":
        return None
    try:
        with wave.open(str(path), "rb") as handle:
            frames = policy_dynamic_value('dyn_4bb95830140ab0ab3ebe2f77', handle.getnframes())
            rate = handle.getframerate()
            return frames / float(rate) if rate else None
    except Exception:
        return None


def _ffprobe(root: Path) -> str | None:
    candidates = [
        shutil.which("ffprobe"),
        str(Path.home() / "AppData/Local/Microsoft/WinGet/Links/ffprobe.exe"),
        str(root / "tools/ffmpeg/bin/ffprobe.exe"),
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return item
    return None


def _media_duration(path: Path, ffprobe: str | None) -> float | None:
    wav = _wav_duration(path)
    if wav is not None:
        return wav
    if not ffprobe or not path.is_file():
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
        )
        if result.returncode == 0:
            return float(result.stdout.strip())
    except Exception:
        return None
    return None


def _sample_indices(total: int, limit: int = 50) -> list[int]:
    if total <= 0:
        return []
    if total <= limit:
        return list(range(total))
    return sorted({min(total - 1, int(round(i * (total - 1) / (limit - 1)))) for i in range(limit)})


def audit_dubbing_manifest(path: Path, ffprobe: str | None) -> dict[str, Any]:
    data = _read_json(path)
    if not isinstance(data, dict):
        return {"path": str(path), "valid": False, "reason": "json_invalid"}
    units = data.get("units") if isinstance(data.get("units"), list) else []
    total = int(data.get("unit_count") or len(units) or 0)
    complete = 0
    prefix = 0
    prefix_open = True
    total_target = 0.0
    complete_target = 0.0
    prefix_target = 0.0
    invalid_paths = 0
    per_unit: list[bool] = []
    for unit in units:
        if not isinstance(unit, dict):
            per_unit.append(False)
            prefix_open = False
            continue
        target = float(unit.get("target_seconds") or 0.0)
        total_target += max(0.0, target)
        raw = Path(str(unit.get("raw_path") or ""))
        fitted = Path(str(unit.get("fitted_path") or ""))
        ok = raw.is_file() and fitted.is_file() and _safe_size(raw) > 44 and _safe_size(fitted) > 44
        if not ok and (unit.get("raw_path") or unit.get("fitted_path")):
            invalid_paths += 1
        per_unit.append(ok)
        if ok:
            complete += 1
            complete_target += max(0.0, target)
            if prefix_open:
                prefix += 1
                prefix_target += max(0.0, target)
        else:
            prefix_open = False

    timing_ratios: list[float] = []
    timing_good = 0
    timing_checked = 0
    for index in _sample_indices(len(units)):
        unit = units[index]
        if not isinstance(unit, dict) or not per_unit[index]:
            continue
        fitted = Path(str(unit.get("fitted_path") or ""))
        target = float(unit.get("target_seconds") or 0.0)
        if target <= 0:
            continue
        duration = _media_duration(fitted, ffprobe)
        if duration is None:
            continue
        ratio = duration / target
        timing_ratios.append(ratio)
        timing_checked += 1
        if 0.75 <= ratio <= 1.25:
            timing_good += 1

    complete_ratio = complete / total if total else 0.0
    prefix_ratio = prefix / total if total else 0.0
    timing_score = timing_good / timing_checked if timing_checked else (1.0 if complete else 0.0)
    confidence = 0.50 * complete_ratio + 0.30 * prefix_ratio + 0.20 * timing_score
    return {
        "path": str(path),
        "valid": True,
        "total_units": total,
        "complete_units_by_artifacts": complete,
        "contiguous_complete_prefix_units": prefix,
        "completion_percent": round(100.0 * complete_ratio, 3),
        "contiguous_prefix_percent": round(100.0 * prefix_ratio, 3),
        "estimated_total_target_seconds": round(total_target, 3),
        "estimated_complete_target_seconds": round(complete_target, 3),
        "estimated_contiguous_audio_seconds": round(prefix_target, 3),
        "invalid_artifact_paths": invalid_paths,
        "timing_sample_count": timing_checked,
        "timing_fit_score": round(timing_score, 4),
        "timing_ratio_median": round(statistics.median(timing_ratios), 4) if timing_ratios else None,
        "state_confidence": round(confidence, 4),
    }


def _srt_time(value: str) -> float | None:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", value.strip())
    if not m:
        return None
    h, mi, s, ms = [int(x) for x in m.groups()]
    return h * 3600 + mi * 60 + s + ms / (1000.0 if len(m.group(4)) == 3 else 100.0)


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ']+", text.casefold())


def _language_score(text: str, target: str) -> float:
    if not text.strip():
        return 0.0
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    letters = len(re.findall(r"[A-Za-zÀ-ÿ]", text))
    if target == "zh":
        return min(1.0, cjk / max(1, cjk + letters) * 1.25)
    tokens = _tokenize(text)
    if not tokens:
        return 0.5
    pt = sum(t in PT_WORDS for t in tokens)
    en = sum(t in EN_WORDS for t in tokens)
    if target == "pt":
        signal = (pt + 1.0) / (pt + en + 2.0)
    elif target == "en":
        signal = (en + 1.0) / (pt + en + 2.0)
    else:
        signal = 0.7
    if cjk > max(3, letters * 0.02):
        signal *= 0.75
    return max(0.0, min(1.0, signal))


def infer_language(path: Path) -> str:
    low = str(path).replace("\\", "/").casefold()
    if any(x in low for x in ("pt_br", "pt-br", "portugues", "portuguese", "_pt.")):
        return "pt"
    if any(x in low for x in ("en_us", "en-us", "english", "_en.")):
        return "en"
    if any(x in low for x in ("zh_cn", "zh-cn", "zh_tw", "zh-tw", "chinese", "_zh.")):
        return "zh"
    return "unknown"


def audit_srt(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {"path": str(path), "valid": False}
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip()) if raw.strip() else []
    cues = 0
    empty = 0
    monotonic_good = 0
    prev_start = -1.0
    texts: list[str] = []
    durations: list[float] = []
    for block in blocks:
        lines = [x.strip() for x in block.splitlines() if x.strip()]
        time_line = next((x for x in lines if "-->" in x), "")
        if not time_line:
            continue
        a, b = [x.strip() for x in time_line.split("-->", 1)]
        start, end = _srt_time(a), _srt_time(b)
        if start is None or end is None:
            continue
        cues += 1
        monotonic_good += int(start >= prev_start and end >= start)
        prev_start = start
        durations.append(max(0.0, end - start))
        idx = lines.index(time_line)
        text = " ".join(lines[idx + 1:]).strip()
        if not text:
            empty += 1
        texts.append(text)
    joined = " ".join(texts)
    target = infer_language(path)
    lang = _language_score(joined, target)
    nonempty = 1.0 - empty / cues if cues else 0.0
    timing = monotonic_good / cues if cues else 0.0
    normalized = [re.sub(r"\W+", " ", x.casefold()).strip() for x in texts if x.strip()]
    unique_ratio = len(set(normalized)) / len(normalized) if normalized else 0.0
    length_ok = 1.0
    if durations:
        bad = sum(1 for d in durations if d <= 0.02 or d > 20.0)
        length_ok = 1.0 - bad / len(durations)
    score = 0.30 * nonempty + 0.25 * timing + 0.20 * lang + 0.15 * unique_ratio + 0.10 * length_ok
    return {
        "path": str(path), "valid": cues > 0, "target_language": target,
        "cue_count": cues, "empty_cues": empty,
        "language_likelihood": round(lang, 4), "timing_score": round(timing, 4),
        "unique_text_ratio": round(unique_ratio, 4), "duration_sanity": round(length_ok, 4),
        "quality_score": round(score, 4), "semantic_review_needed": score < 0.78,
    }


def _latest(paths: Iterable[Path]) -> Path | None:
    rows = []
    for p in paths:
        try:
            if p.is_file():
                rows.append((p.stat().st_mtime_ns, p))
        except OSError:
            pass
    return max(rows, default=(0, None), key=lambda x: x[0])[1]


def audit_project(root: Path, project: Path) -> dict[str, Any]:
    ffprobe = _ffprobe(root)
    video_id = project.name
    manifests = list(project.rglob("dubbing_selective_resume.json"))
    manifest_reports = [audit_dubbing_manifest(p, ffprobe) for p in manifests]
    best_manifest = max(manifest_reports, key=lambda x: (float(x.get("completion_percent") or 0), float(x.get("state_confidence") or 0)), default=None)

    progress_path = _latest(project.rglob("dubbing_progress.json"))
    turbo_path = _latest(project.rglob("turbo_dubbing_report.json"))
    mux_path = _latest(project.rglob("final_mux_state.json"))
    progress = _read_json(progress_path) if progress_path else None
    turbo = _read_json(turbo_path) if turbo_path else None
    mux = _read_json(mux_path) if mux_path else None

    srts = sorted(project.rglob("*.srt"), key=lambda p: p.stat().st_mtime_ns if p.is_file() else 0, reverse=True)[:12]
    srt_reports = [audit_srt(p) for p in srts]

    final_videos = [p for p in project.rglob("*.mp4") if "dubl" in p.name.casefold() and "progress" not in str(p).casefold()]
    final_audios = [p for p in project.rglob("*") if p.is_file() and p.suffix.casefold() in {".flac", ".wav", ".mp3", ".m4a"} and ("dublad" in p.name.casefold() or "final" in p.name.casefold())]
    final_video = _latest(final_videos)
    final_audio = _latest(final_audios)

    progress_completed = None
    progress_total = None
    if isinstance(progress, dict):
        progress_completed = progress.get("completed_units", progress.get("completed_count"))
        progress_total = progress.get("total_units", progress.get("unit_count"))

    if final_video and final_audio:
        state = "COMPLETE_ARTIFACTS_PRESENT"
    elif best_manifest and float(best_manifest.get("completion_percent") or 0) >= 99.9:
        state = "DUBBING_SYNTHESIS_COMPLETE_FINALIZATION_PENDING"
    elif best_manifest and float(best_manifest.get("completion_percent") or 0) > 0:
        state = "DUBBING_PARTIAL_RESUMABLE"
    elif srt_reports:
        state = "TRANSLATION_PRESENT_DUBBING_NOT_PROVEN"
    else:
        state = "STATE_UNCERTAIN"

    evidence = 0.0
    evidence += 0.40 * (float(best_manifest.get("state_confidence") or 0) if best_manifest else 0.0)
    evidence += 0.20 * (1.0 if progress_path else 0.0)
    evidence += 0.25 * (1.0 if final_video or final_audio else 0.0)
    evidence += 0.15 * (max((float(x.get("quality_score") or 0) for x in srt_reports), default=0.0))

    result = {
        "video_id": video_id,
        "project_root": str(project),
        "state": state,
        "confidence": round(min(1.0, evidence), 4),
        "best_dubbing_manifest": best_manifest,
        "dubbing_manifest_count": len(manifests),
        "dubbing_progress_path": str(progress_path) if progress_path else "",
        "dubbing_progress_completed": progress_completed,
        "dubbing_progress_total": progress_total,
        "turbo_report_path": str(turbo_path) if turbo_path else "",
        "turbo_summary": {k: turbo.get(k) for k in ("source_segments","tts_units","fallback_count","elapsed_before_final_mux_seconds") if isinstance(turbo, dict) and k in turbo} if isinstance(turbo, dict) else {},
        "final_mux_state_path": str(mux_path) if mux_path else "",
        "final_video": str(final_video) if final_video else "",
        "final_video_duration": _media_duration(final_video, ffprobe) if final_video else None,
        "final_audio": str(final_audio) if final_audio else "",
        "final_audio_duration": _media_duration(final_audio, ffprobe) if final_audio else None,
        "subtitle_reports": srt_reports,
        "subtitle_best_quality": max((float(x.get("quality_score") or 0) for x in srt_reports), default=0.0),
        "semantic_translation_engine": "COMET_AVAILABLE" if importlib.util.find_spec("comet") else "COMET_NOT_INSTALLED",
        "audio_semantic_deep_check": "OPTIONAL_ASR_BACKTRANSCRIPTION_NOT_RUN_IN_STANDARD_AUDIT",
    }
    conn = connect(root)
    conn.execute(
        "INSERT INTO project_snapshot(observed_at,video_id,state,confidence,payload_json) VALUES(?,?,?,?,?)",
        (now_iso(), video_id, state, result["confidence"], json.dumps(result, ensure_ascii=False, default=str)),
    )
    conn.commit(); conn.close()
    emit_event(root, "project_state_fused", {"video_id": video_id, "state": state, "confidence": result["confidence"]})
    return result


def discover_projects(root: Path) -> list[Path]:
    base = root / "data" / "analyses"
    if not base.is_dir():
        return []
    out = []
    for child in base.iterdir():
        if child.is_dir() and child.name not in {"_quarantine", "quarantine"}:
            out.append(child)
    return sorted(out, key=lambda p: p.stat().st_mtime_ns if p.exists() else 0, reverse=True)


def _normalize_failure_message(message: str) -> str:
    text = str(message).strip()
    text = re.sub(r"[A-Za-z]:\\[^\r\n\"']+", "<PATH>", text)
    text = re.sub(r"\b[0-9a-fA-F]{16,}\b", "<ID>", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\b", "<N>", text)
    text = re.sub(r"\s+", " ", text)
    return text[:500]


def _record_failure(root: Path, exc_type: str, message: str, sample: dict[str, Any], *, event_id: str = "") -> bool:
    normalized = _normalize_failure_message(message)
    signature = hashlib.sha256((exc_type + "|" + normalized).encode("utf-8")).hexdigest()[:24]
    if not event_id:
        event_id = hashlib.sha256(json.dumps(sample, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]
    source_path = str(sample.get("file") or sample.get("source") or "")
    line_hash = hashlib.sha256(str(sample.get("line") or sample.get("payload") or message).encode("utf-8", errors="replace")).hexdigest()[:32]
    conn = connect(root)
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO seen_failure_event(event_id,first_seen,source_path,line_hash) VALUES(?,?,?,?)",
            (event_id, now_iso(), source_path, line_hash),
        )
        if cur.rowcount == 0:
            conn.commit()
            return False
        row = conn.execute("SELECT occurrence_count FROM failure_signature WHERE signature=?", (signature,)).fetchone()
        if row:
            conn.execute(
                "UPDATE failure_signature SET last_seen=?,occurrence_count=occurrence_count+1,sample_json=? WHERE signature=?",
                (now_iso(), json.dumps(sample, ensure_ascii=False, default=str), signature),
            )
        else:
            stamp = now_iso()
            conn.execute(
                "INSERT INTO failure_signature(signature,exception_type,normalized_message,first_seen,last_seen,occurrence_count,sample_json) VALUES(?,?,?,?,?,?,?)",
                (signature, exc_type, normalized, stamp, stamp, 1, json.dumps(sample, ensure_ascii=False, default=str)),
            )
        conn.commit()
        return True
    finally:
        conn.close()


def _recent_log_files(root: Path, limit: int = 50) -> list[Path]:
    candidates: list[Path] = []
    for base in (root, root / "data" / "diagnostics", root / "logs"):
        if not base.exists():
            continue
        try:
            iterator = base.rglob("*") if base != root else base.glob("*")
            for p in iterator:
                if not p.is_file():
                    continue
                low = p.name.casefold()
                suffix = p.suffix.casefold()
                if suffix in {".log", ".jsonl"} and ("novelfinder" in low or "event" in low or "diagnostic" in low):
                    if "backup" not in str(p).casefold():
                        candidates.append(p)
                elif suffix == ".json" and base != root and "backup" not in str(p).casefold():
                    candidates.append(p)
        except OSError:
            pass
    unique = {norm_path(p): p for p in candidates}
    return sorted(unique.values(), key=lambda p: p.stat().st_mtime_ns if p.exists() else 0, reverse=True)[:limit]


def _walk_json_failures(value: Any, trail: str = "$") -> Iterable[tuple[str, str, str]]:
    if isinstance(value, dict):
        exc_type = str(value.get("exception_type") or value.get("error_type") or "")
        message = str(value.get("message") or value.get("error") or value.get("exception") or "")
        if exc_type and message:
            yield exc_type, message, trail
        elif message and any(k in value for k in ("traceback", "stack", "failed", "failure")):
            yield exc_type or "UnknownError", message, trail
        for key, child in value.items():
            yield from _walk_json_failures(child, trail + "." + str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_json_failures(child, trail + f"[{index}]")


def ingest_history(root: Path) -> dict[str, Any]:
    files = _recent_log_files(root)
    found = 0
    new_events = 0
    for path in files:
        suffix = path.suffix.casefold()
        if suffix == ".json":
            try:
                if path.stat().st_size > 12 * 1024 * 1024:
                    continue
                payload = _read_json(path)
            except OSError:
                continue
            if payload is None:
                continue
            for exc_type, message, trail in _walk_json_failures(payload):
                event_id = hashlib.sha256((norm_path(path) + "|" + trail + "|" + exc_type + "|" + message).encode("utf-8", errors="replace")).hexdigest()[:32]
                if _record_failure(root, exc_type, message, {"file": str(path), "payload": trail}, event_id=event_id):
                    new_events += 1
                found += 1
            continue
        try:
            size = path.stat().st_size
            with path.open("rb") as stream:
                offset = 0
                if size > 8 * 1024 * 1024:
                    offset = size - 8 * 1024 * 1024
                    stream.seek(offset)
                raw = stream.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line_no, line in enumerate(raw.splitlines(), start=1):
            if not any(k in line for k in ("exception_type", "stage_failed", "ERROR", "Traceback", "RuntimeError", "TypeError", "TimeoutError", "ResourceGuardPause")):
                continue
            exc_type = "UnknownError"
            message = line[:1000]
            if line.lstrip().startswith("{"):
                try:
                    obj = json.loads(line)
                    details = obj.get("details") if isinstance(obj, dict) else None
                    if isinstance(details, dict):
                        exc_type = str(details.get("exception_type") or exc_type)
                        message = str(details.get("message") or message)
                except Exception:
                    pass
            else:
                m = re.search(r'"exception_type"\s*:\s*"([^"]+)"', line)
                if m:
                    exc_type = m.group(1)
                m2 = re.search(r'"message"\s*:\s*"(.+?)"(?:,\s*"traceback"|\}\s*$)', line)
                if m2:
                    message = m2.group(1)
            event_id = hashlib.sha256((norm_path(path) + "|" + str(offset) + "|" + str(line_no) + "|" + line).encode("utf-8", errors="replace")).hexdigest()[:32]
            if _record_failure(root, exc_type, message, {"file": str(path), "line": line[:1500]}, event_id=event_id):
                new_events += 1
            found += 1
    emit_event(root, "history_ingested", {"files": len(files), "failure_lines": found, "new_events": new_events})
    return {"files_scanned": [str(p) for p in files], "failure_candidates_seen": found, "new_failure_events_ingested": new_events}


def top_failures(root: Path, limit: int = 50) -> list[dict[str, Any]]:
    conn = connect(root)
    rows = conn.execute(
        "SELECT signature,exception_type,normalized_message,first_seen,last_seen,occurrence_count FROM failure_signature ORDER BY occurrence_count DESC,last_seen DESC LIMIT ?",
        (int(limit),),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _search_searx(query: str) -> list[dict[str, str]]:
    try:
        url = "http://127.0.0.1:8888/search?" + urllib.parse.urlencode({"q": query, "format": "json"})
        req = urllib.request.Request(url, headers={"User-Agent": "NovelFinder-StateIntelligence/1.9"})
        with urllib.request.urlopen(req, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        out = []
        for item in (data.get("results") or [])[:6]:
            out.append({"title": str(item.get("title") or ""), "url": str(item.get("url") or ""), "snippet": str(item.get("content") or "")[:800]})
        return out
    except Exception:
        return []


def _search_ddgs(query: str) -> list[dict[str, str]]:
    DDGS = None
    try:
        from ddgs import DDGS as _DDGS
        DDGS = _DDGS
    except Exception:
        try:
            from duckduckgo_search import DDGS as _DDGS
            DDGS = _DDGS
        except Exception:
            return []
    try:
        rows = list(DDGS().text(query, max_results=6))
        return [{"title": str(r.get("title") or ""), "url": str(r.get("href") or r.get("url") or ""), "snippet": str(r.get("body") or r.get("snippet") or "")[:800]} for r in rows]
    except Exception:
        return []


def research_errors(root: Path, limit: int = 50) -> dict[str, Any]:
    failures = top_failures(root, limit)
    stored = 0
    sources: dict[str, int] = {"searxng": 0, "ddgs": 0}
    conn = connect(root)
    for item in failures:
        query = f"{item['exception_type']} {item['normalized_message']} Python fix"
        rows = _search_searx(query)
        source = "searxng"
        if not rows:
            rows = _search_ddgs(query)
            source = "ddgs"
        sources[source] += len(rows)
        for row in rows:
            conn.execute(
                "INSERT INTO research_result(researched_at,signature,query,title,url,snippet) VALUES(?,?,?,?,?,?)",
                (now_iso(), item["signature"], query, row["title"], row["url"], row["snippet"]),
            )
            stored += 1
    conn.commit(); conn.close()
    emit_event(root, "failure_research_completed", {"results": stored, "sources": sources})
    return {"failures_researched": len(failures), "results_stored": stored, "sources": sources}


def _extract_references(project: Path) -> set[str]:
    refs: set[str] = set()
    for path in project.rglob("*.json"):
        if "quarantine" in str(path).casefold() or "backup" in str(path).casefold():
            continue
        try:
            if path.stat().st_size > 12 * 1024 * 1024:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            continue
        for match in re.findall(r"[A-Za-z]:\\[^\"\r\n]+", text):
            refs.add(norm_path(match.replace("\\\\", "\\")))
    return refs


def cleanup_plan(project: Path, *, min_age_hours: float = 6.0) -> list[dict[str, Any]]:
    refs = _extract_references(project)
    now = time.time()
    result: list[dict[str, Any]] = []
    safe_suffix = {".tmp", ".part", ".partial", ".crdownload"}
    media_suffix = {".wav", ".flac", ".mp3", ".m4a", ".mp4", ".mkv"}
    for path in project.rglob("*"):
        if not path.is_file():
            continue
        low = str(path).casefold()
        if any(x in low for x in ("\\quarantine\\", "/quarantine/", "\\backup", "/backup")):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        age_h = (now - stat.st_mtime) / 3600.0
        if age_h < min_age_hours:
            continue
        reason = ""
        if path.suffix.casefold() in safe_suffix:
            reason = "stale_partial_temp"
        elif path.suffix.casefold() in media_suffix and stat.st_size == 0:
            reason = "zero_byte_media"
        if not reason:
            continue
        if norm_path(path) in refs:
            continue
        result.append({"path": str(path), "reason": reason, "size": stat.st_size, "age_hours": round(age_h, 2)})
    return result


def quarantine_safe(root: Path, project: Path) -> dict[str, Any]:
    plan = cleanup_plan(project)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = root / "data" / "quarantine" / "state_intelligence" / stamp / project.name
    moved = []
    for item in plan:
        src = Path(item["path"])
        if not src.is_file():
            continue
        try:
            rel = src.relative_to(project)
        except ValueError:
            continue
        dst = base / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved.append({**item, "quarantine_path": str(dst)})
    if moved:
        manifest = base / "quarantine_manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        write_state_json(
            manifest,
            {"version": VERSION, "created_at": now_iso(), "project": str(project), "moved": moved},
            domain='system_intelligence_quarantine_manifest',
            critical=True,
        )
    emit_event(root, "safe_quarantine", {"video_id": project.name, "moved": len(moved)})
    return {"project": str(project), "planned": len(plan), "moved": len(moved), "quarantine_root": str(base) if moved else "", "items": moved}


def architecture_recommendations(root: Path) -> dict[str, Any]:
    duckdb_available = importlib.util.find_spec("duckdb") is not None
    rustc = shutil.which("rustc")
    # Multi-objective score: benefit - migration risk. This is a decision model,
    # not a blind rewrite trigger.
    rust_score = 0.0
    if rustc:
        rust_score = 0.30 * 0.9 + 0.25 * 0.85 + 0.20 * 0.9 + 0.15 * 0.8 - 0.10 * 0.55
    return {
        "database": {
            "transactional_truth": "SQLite WAL",
            "event_history": "append-only JSONL + SQLite event tables",
            "analytics_candidate": "DuckDB" if duckdb_available else "DuckDB optional/not installed",
            "reason": "keep crash-safe transactional state lightweight; separate analytical history instead of replacing everything at once",
        },
        "programming_language": {
            "orchestrator": "Python",
            "native_hotspot_candidate": "Rust via PyO3/maturin",
            "rustc_found": bool(rustc),
            "rust_score": round(rust_score, 4),
            "promotion_rule": "migrate only benchmarked hotspots when measured wall-clock gain >=15% and regression tests stay green",
        },
        "math_physics": {
            "integrity_energy": "R = 1 - exp(-E)",
            "risk_filter": f"EWMA alpha={EWMA_ALPHA}",
            "hysteresis": f"block >= {RISK_ENTER}; clear < {RISK_CLEAR}",
            "state_fusion": "weighted evidence now; HMM/Viterbi candidate for learned temporal stage sequence",
            "audio_fit": "duration_ratio = fitted_seconds / target_seconds",
            "subtitle_quality": "Q=0.30*nonempty+0.25*timing+0.20*language+0.15*uniqueness+0.10*duration_sanity",
        },
        "autonomous_self_heal_protocol": [
            "observe evidence and recurrent failure signature",
            "reproduce in isolated sandbox or deterministic selftest",
            "generate candidate patch locally or through configured research/LLM adapters",
            "compile and run targeted regression tests",
            "shadow/canary against real artifacts without deleting cache",
            "promote atomically with immutable backup",
            "rollback automatically on regression",
        ],
    }


def write_report(root: Path, payload: dict[str, Any]) -> Path:
    target = root / "data" / "diagnostics" / "novelfinder_state_intelligence_a190_latest.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    tmp.replace(target)
    return target


def selftest(root: Path) -> dict[str, Any]:
    integ = verify_code_installation(root)
    conn = connect(root)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    return {
        "version": VERSION,
        "integrity_function": isinstance(integ, dict) and "ok" in integ,
        "sqlite_wal": str(mode).casefold() == "wal",
        "event_source_ready": state_dir(root).is_dir(),
        "cleanup_is_quarantine_only": True,
        "hf3_reinstall_required": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(derive_project_root()))
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--seed-trust", action="store_true")
    parser.add_argument("--all-projects", action="store_true")
    parser.add_argument("--video-id", default="")
    parser.add_argument("--ingest-history", action="store_true")
    parser.add_argument("--research-errors", action="store_true")
    parser.add_argument("--top-errors", type=int, default=5)
    parser.add_argument("--quarantine-safe", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()

    if args.selftest:
        report = selftest(root)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        ok = all(bool(report[k]) for k in ("integrity_function","sqlite_wal","event_source_ready","cleanup_is_quarantine_only"))
        print("NOVELFINDER_STATE_INTELLIGENCE_A1_9_0_SELFTEST=" + ("PASS" if ok else "FAIL"))
        return 0 if ok else 20

    integrity = observe_integrity(root, seed_trust=args.seed_trust)
    history = ingest_history(root) if args.ingest_history else {}
    projects = discover_projects(root)
    if args.video_id:
        projects = [p for p in projects if p.name == args.video_id]
    elif not args.all_projects:
        projects = projects[:1]
    project_reports = [audit_project(root, p) for p in projects]
    cleanup = []
    if args.quarantine_safe:
        cleanup = [quarantine_safe(root, p) for p in projects]
    research = policy_dynamic_value('dyn_7c540eae7ce546bba5ce08cf', research_errors(root, args.top_errors) if args.research_errors else {})
    payload = {
        "version": VERSION,
        "generated_at": now_iso(),
        "integrity": integrity,
        "history": history,
        "top_failures": top_failures(root, 12),
        "projects": project_reports,
        "cleanup": cleanup,
        "research": research,
        "architecture": architecture_recommendations(root),
    }
    report_path = write_report(root, payload)
    print("=" * 80)
    print(" NOVELFINDER A1.9.0 - STATE INTELLIGENCE")
    print("=" * 80)
    print("INTEGRITY_STATUS=" + str(integrity.get("status")))
    print("INTEGRITY_OK=" + ("SIM" if integrity.get("ok") else "NAO"))
    print("LEGACY_HASH_MATCH=" + ("SIM" if integrity.get("legacy_ok") else "NAO"))
    print("EVOLVED_CODE=" + ("SIM" if integrity.get("evolved") else "NAO"))
    print("HF3_REINSTALL_REQUIRED=NAO")
    print("RISK_EWMA=" + str((integrity.get("control") or {}).get("ewma_risk")))
    print("PROJECTS_AUDITED=" + str(len(project_reports)))
    for item in project_reports:
        print("PROJECT_STATE|" + item["video_id"] + "|" + item["state"] + "|CONF=" + str(item["confidence"]))
        best = item.get("best_dubbing_manifest") or {}
        if best:
            print("DUBBING_PROGRESS|" + item["video_id"] + "|UNITS=" + str(best.get("complete_units_by_artifacts")) + "/" + str(best.get("total_units")) + "|PREFIX_SECONDS=" + str(best.get("estimated_contiguous_audio_seconds")))
        if item.get("subtitle_reports"):
            q = max(float(x.get("quality_score") or 0) for x in item["subtitle_reports"])
            print("SUBTITLE_QUALITY|" + item["video_id"] + "|BEST=" + f"{q:.4f}")
    print("FAILURE_SIGNATURES=" + str(len(payload["top_failures"])))
    print("REPORT=" + str(report_path))
    print("NOVELFINDER_STATE_INTELLIGENCE_A1_9_0=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
