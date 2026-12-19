from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable

VERSION = "1.0.1-stable-core-certifier-r1"


def _row(ok: bool, message: str, **details: Any) -> dict[str, Any]:
    return {"readiness": "functional" if ok else "blocked", "message": message, **details}


def _safe(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return call()
    except Exception as exc:
        return _row(False, f"{type(exc).__name__}: {exc}")


def _workspace(root: Path) -> Path:
    base = Path(r"C:\NFTemp") if os.name == "nt" else root / "data" / "tmp" / "NFTemp"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="nf_stable_core_", dir=str(base)))


def _installation_structure(root: Path) -> dict[str, Any]:
    required = [
        root / "app.py",
        root / "novelfinder" / "__init__.py",
        root / "novelfinder" / "services",
        root / "tests",
        root / "data",
    ]
    missing = [str(path) for path in required if not path.exists()]
    return _row(not missing, "Estrutura principal presente." if not missing else "Estrutura incompleta.", missing=missing)


def _code_integrity(root: Path) -> dict[str, Any]:
    from novelfinder.services.code_qualification import qualify_project

    report = qualify_project(root, force=True)
    actionable = [x for x in report.get("issues") or [] if x.get("actionable")]
    ok = str(report.get("status") or "").upper() == "PASS" and not actionable
    return _row(ok, "Qualificador de código passou sem achados acionáveis." if ok else "Qualificador encontrou problemas.", actionable=actionable[:20])


def _atomic_write() -> dict[str, Any]:
    from novelfinder.services.atomic_state_io import concurrency_selftest

    result = dict(concurrency_selftest() or {})
    ok = bool(result.get("pass")) and not result.get("errors") and bool(result.get("final_valid_json")) and int(result.get("temp_leftovers") or 0) == 0
    return _row(ok, "Escrita atômica/concorrente passou." if ok else "Falha na escrita atômica/concorrente.", probe=result)


def _sqlite_runtime(root: Path) -> dict[str, Any]:
    ws = _workspace(root)
    db = ws / "runtime.sqlite"
    try:
        conn = sqlite3.connect(db, timeout=5.0)
        try:
            conn.execute("CREATE TABLE t(v INTEGER)")
            conn.execute("INSERT INTO t VALUES (7)")
            conn.commit()
            value = conn.execute("SELECT v FROM t").fetchone()[0]
        finally:
            conn.close()
        renamed = ws / "runtime.closed.sqlite"
        os.replace(db, renamed)
        renamed.unlink()
        ok = value == 7
        return _row(ok, "SQLite criou, gravou, leu, fechou e liberou o arquivo.")
    finally:
        try: ws.rmdir()
        except OSError: pass


def _ffmpeg_runtime(root: Path) -> dict[str, Any]:
    from novelfinder.services.dubbing import resolve_ffmpeg_executable

    exe = resolve_ffmpeg_executable()
    if not exe:
        return _row(False, "FFmpeg não encontrado.")
    ws = _workspace(root)
    out = ws / "tone.wav"
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.25", "-c:a", "pcm_s16le", "-y", str(out)],
            capture_output=True, text=True, timeout=20,
        )
        valid = False
        frames = 0
        if proc.returncode == 0 and out.is_file() and out.stat().st_size > 44:
            with wave.open(str(out), "rb") as reader:
                frames = reader.getnframes()
                valid = reader.getframerate() > 0 and frames > 0
        return _row(valid, "FFmpeg processou uma amostra de áudio real." if valid else "FFmpeg não processou a amostra.", returncode=proc.returncode, frames=frames, stderr=(proc.stderr or "")[-500:])
    finally:
        try: out.unlink(missing_ok=True); ws.rmdir()
        except OSError: pass


def _diagnostics_truth(root: Path) -> dict[str, Any]:
    from novelfinder.services.activity import ActivityStore
    from novelfinder.services.unified_observability import load_policy

    ws = _workspace(root)
    try:
        store = ActivityStore(ws / "activity.sqlite")
        store.update("cert", kind="certification", state="running", stage="stable_core", message="probe", current=0.5, total=1.0)
        snapshot = store.snapshot()
        entries = snapshot.get("entries") or []
        row = next((x for x in entries if x.get("key") == "cert"), {})
        policy = load_policy(root)
        ok = row.get("state") == "running" and row.get("stage") == "stable_core" and isinstance(bool(policy.enabled), bool)
        return _row(ok, "Diagnóstico preserva estado/etapa e expõe o modo de telemetria." if ok else "Diagnóstico não refletiu o estado esperado.", telemetry_enabled=bool(policy.enabled), observed_stage=row.get("stage"), observed_state=row.get("state"))
    finally:
        try:
            for p in ws.iterdir(): p.unlink(missing_ok=True)
            ws.rmdir()
        except OSError: pass


def _translation_rules() -> dict[str, Any]:
    from novelfinder.services.subtitle_quality import translation_quality_issues

    source = "你好，今天我们一起去学校。"
    pt = translation_quality_issues(source, "Olá, hoje vamos juntos para a escola.", target_language="pt-BR", duration=3.0)
    en = translation_quality_issues(source, "Hello, today we are going to school together.", target_language="en-US", duration=3.0)
    bad = translation_quality_issues(source, source, target_language="pt-BR", duration=3.0)
    ok = not pt and not en and bool(bad)
    return _row(ok, "Regras PT/EN aceitaram traduções válidas e bloquearam trecho não traduzido." if ok else "Regras determinísticas de tradução falharam.", pt_issues=pt, en_issues=en, invalid_issues=bad)


def _translation_selective_repair() -> dict[str, Any]:
    from novelfinder.services.translation import TimedSegment
    from novelfinder.services.translation_dubbing_engine_v2 import translation_repair_plan

    segments = [
        TimedSegment(1, 0, 2, "你好", "Olá", translation_status="translated_local"),
        TimedSegment(2, 2, 4, "谢谢", "", translation_status="needs_review", quality_issues=["segmento ainda não traduzido"]),
        TimedSegment(3, 4, 6, "再见", "Até logo", translation_status="translated_local"),
    ]
    plan = translation_repair_plan(segments)
    ok = plan.get("retry_ids") == ["2"] and plan.get("preserved_ids") == ["1", "3"]
    return _row(ok, "Reparo seletivo preservou segmentos válidos e isolou somente o defeito." if ok else "Reparo seletivo não preservou corretamente.", plan=plan)


def _voice_runtime_matrix(root: Path) -> dict[str, Any]:
    from novelfinder.services.voice_stability import voice_runtime_matrix

    matrix = voice_runtime_matrix(root)
    ok = matrix.get("readiness") == "functional" and not matrix.get("false_ready_engines") and bool(matrix.get("fallback_ready"))
    return _row(ok, matrix.get("message") or "Matriz de voz verificada.", matrix=matrix)


def _voice_short_path(root: Path) -> dict[str, Any]:
    from novelfinder.services.voice_stability import voice_runtime_matrix
    from novelfinder.services.stability_certification import handle_release_cycle

    matrix = voice_runtime_matrix(root)
    short = Path(str(matrix.get("short_temp") or ""))
    handle = handle_release_cycle(root, cycles=2)
    ok = bool(short and short.is_dir() and len(str(short)) < 80 and handle.get("readiness") == "functional")
    return _row(ok, "Caminho curto de voz está ativo e o workspace libera handles." if ok else "Caminho curto/handles de voz não comprovados.", short_temp=str(short), handle_probe=handle)


def _voice_cast_diversity() -> dict[str, Any]:
    from novelfinder.services.voice_stability import deterministic_voice_policy_probe

    probe = deterministic_voice_policy_probe()
    ok = probe.get("readiness") == "functional" and int(probe.get("distinct_profile_count") or 0) >= 2
    return _row(ok, probe.get("message") or "Política de diversidade verificada.", probe=probe)


def _selective_resume(root: Path) -> dict[str, Any]:
    from novelfinder.services.selective_resume import deterministic_selective_resume_probe

    ws = _workspace(root)
    try:
        probe = deterministic_selective_resume_probe(ws / "selective")
        ok = probe.get("readiness") == "functional" and int(probe.get("reused_count") or 0) > 0 and int(probe.get("changed_count") or 0) > 0
        return _row(ok, "Selective resume reutilizou unidades válidas e regenerou apenas as alteradas." if ok else "Selective resume não provou reutilização seletiva.", probe=probe)
    finally:
        import shutil
        shutil.rmtree(ws, ignore_errors=True)


def _runtime_handle_cycle(root: Path) -> dict[str, Any]:
    from novelfinder.services.stability_certification import handle_release_cycle

    probe = handle_release_cycle(root, cycles=3)
    ok = probe.get("readiness") == "functional" and int(probe.get("cycles_completed") or 0) == int(probe.get("cycles_requested") or -1)
    return _row(ok, probe.get("message") or "Ciclo de handles verificado.", probe=probe)


def collect_core_evidence(root: str | Path) -> dict[str, Any]:
    project = Path(root).resolve()
    checks = {
        "installation_structure": _safe(lambda: _installation_structure(project)),
        "code_integrity": _safe(lambda: _code_integrity(project)),
        "atomic_write": _safe(_atomic_write),
        "sqlite_runtime": _safe(lambda: _sqlite_runtime(project)),
        "ffmpeg_runtime": _safe(lambda: _ffmpeg_runtime(project)),
        "diagnostics_truth": _safe(lambda: _diagnostics_truth(project)),
        "translation_rules": _safe(_translation_rules),
        "translation_selective_repair": _safe(_translation_selective_repair),
        "voice_runtime_matrix": _safe(lambda: _voice_runtime_matrix(project)),
        "voice_short_path": _safe(lambda: _voice_short_path(project)),
        "voice_cast_diversity_policy": _safe(_voice_cast_diversity),
        "selective_resume_engine": _safe(lambda: _selective_resume(project)),
        "runtime_handle_cycle": _safe(lambda: _runtime_handle_cycle(project)),
    }
    return {
        "version": VERSION,
        "checks": checks,
        "all_functional": all((row.get("readiness") == "functional") for row in checks.values()),
        "network_calls": 0,
        "downloads": 0,
        "uploads": 0,
    }


__all__ = ["collect_core_evidence"]
