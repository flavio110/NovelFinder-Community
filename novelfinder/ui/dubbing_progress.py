"""Read the selected cycle without changing a job or its persisted stages."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from novelfinder.services.production_plan import STAGE_LABELS_PT, STATUS_LABELS_PT

DUBBING_PROGRESS_CURRENT_RUN_REVISION = 3
_STATUS_ICONS = {"complete": "✅", "running": "🔄", "paused": "⏸️", "failed": "❌", "blocked": "⏸️", "pending": "⚪"}


def stale_dubbing_presentation(
    stage: str,
    status: str,
    stale_reasons: list[str] | None,
) -> dict[str, str] | None:
    reasons = [str(item).strip() for item in (stale_reasons or []) if str(item).strip()]
    if stage != "dubbing" or status != "complete" or not reasons:
        return None
    return {
        "kind": "stale",
        "label": "desatualizada (requer nova validação)",
        "next_action": "Gerar uma nova dublagem somente depois que a tradução atual passar pelos portões.",
        "detail": "; ".join(reasons),
    }


def _latest_run_summary(multimedia_dir: str, *, cycle_run_id: str = "") -> dict[str, Any] | None:
    """Read the progress strip without opening a writer or changing run state."""
    db_path = Path(multimedia_dir).parent / "full_cycle.sqlite"
    if not db_path.is_file():
        return None
    conn = None
    try:
        from novelfinder.core.db.connection import open_connection
        from novelfinder.services.full_cycle import RUN_TERMINAL_STATUSES, TERMINAL_STATUSES

        conn = open_connection(db_path, readonly=True)
        conn.execute("BEGIN")  # one consistent, read-only snapshot for both queries
        if cycle_run_id:
            row = conn.execute(
                "SELECT run_id,status FROM full_cycle_runs WHERE run_id=? "
                "AND lower(COALESCE(status,'')) NOT IN ('obsolete','cancelled')",
                (cycle_run_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT run_id,status FROM full_cycle_runs "
                "WHERE lower(COALESCE(status,'')) NOT IN ('complete','cancelled','obsolete') "
                "ORDER BY updated_at DESC, created_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        run_id = str(row["run_id"])
        stage_rows = conn.execute(
            "SELECT stage,status,error,started_at,updated_at,attempts FROM full_cycle_stages "
            "WHERE run_id=? ORDER BY stage_order", (run_id,),
        ).fetchall()
        stages = []
        for item in stage_rows:
            started_at = item["started_at"]
            elapsed = max(0.0, (item["updated_at"] or 0) - started_at) if started_at else 0.0
            stages.append({
                "stage": item["stage"], "status": item["status"],
                "error": item["error"] or "", "attempts": int(item["attempts"] or 0),
                "elapsed_seconds": elapsed,
            })
        def _is_terminal(item) -> bool:
            if item["status"] not in TERMINAL_STATUSES:
                return False
            # Legacy partial translation was persisted as complete with a
            # warning; presentation must not claim that stage is done.
            if (str(item["stage"]) == "translation" and item["status"] == "complete"
                    and "parcial" in str(item.get("error") or "").casefold()):
                return False
            return True
        next_stage = next((str(item["stage"]) for item in stages
                           if not _is_terminal(item)), "")
        run_status = str(row["status"] or "unknown")
        if not next_stage and run_status not in RUN_TERMINAL_STATUSES:
            run_status = "complete"  # presentation only; never write the run
        terminal = sum(_is_terminal(item) for item in stages)
        return {"run_id": run_id, "status": run_status, "stages": stages,
                "next_stage": next_stage,
                "progress_percent": round(100.0 * terminal / max(1, len(stages)), 1)}
    except Exception:
        return None
    finally:
        if conn is not None:
            conn.close()


def render_dubbing_progress(
    multimedia_dir: str, *, cycle_run_id: str = "", dubbing_stale_reasons: list[str] | None = None,
) -> None:
    import streamlit as st

    summary = _latest_run_summary(multimedia_dir, cycle_run_id=cycle_run_id)
    if not summary:
        st.caption("Nenhum ciclo multilíngue automático em andamento para este vídeo.")
        return
    stages = summary.get("stages") or []
    percent = float(summary.get("progress_percent") or 0.0)
    if dubbing_stale_reasons and any(
        item.get("stage") == "dubbing" and item.get("status") == "complete" for item in stages
    ):
        percent -= 100.0 / len(stages)
    st.progress(int(max(0.0, min(100.0, percent))))
    for stage in stages:
        name = str(stage.get("stage") or "")
        status = str(stage.get("status") or "pending")
        icon = _STATUS_ICONS.get(status, "⚪")
        label = STAGE_LABELS_PT.get(name, name)
        stale = stale_dubbing_presentation(name, status, dubbing_stale_reasons)
        if stale:
            st.caption(f"\U0001f7e1 {label} {stale['label']} \u2014 {stale['detail'][:160]}")
            continue
        line = f"{icon} {label}: {STATUS_LABELS_PT.get(status, status)}"
        error = str(stage.get("error") or "")
        if error:
            line += f" — {error[:160]}"
        st.caption(line)
