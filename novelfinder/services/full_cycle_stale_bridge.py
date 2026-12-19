"""Low-frequency UI wake bridge for orphaned full-cycle dubbing claims."""
from __future__ import annotations

import json
import math
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from .full_cycle import stale_dubbing_claim_recovery_due

RECENT_DUBBING_ACTIVITY_SECONDS = 600.0
RERUN_COOLDOWN_SECONDS = 180.0


def has_recent_dubbing_activity(project_root: str | Path, video_id: str) -> bool:
    """Fail closed if this video's dubbing or self-healing activity is recent."""
    video_id = str(video_id or "").strip()
    if not video_id:
        return True
    database = Path(project_root).resolve() / "data" / "runtime_activity.sqlite"
    if database.is_symlink() or not database.is_file():
        return True
    connection = None
    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.25)
        connection.execute("PRAGMA query_only=ON")
        prefix = f"dubbing-{video_id}-"
        rows = connection.execute(
            "SELECT key, state, worker_count, metadata, updated_at FROM activity "
            "WHERE kind='dubbing' AND substr(key,1,?)=?",
            (len(prefix), prefix),
        ).fetchall()
        now = time.time()
        active_states = {"running", "active", "processing", "waiting", "slow", "blocked", "paused"}
        for activity_key, state, worker_count, raw_metadata, updated_at in rows:
            key_text = str(activity_key or "")
            if not key_text.startswith(prefix):
                continue
            normalized_state = str(state or "").casefold()
            if normalized_state not in active_states:
                continue
            # A recent pause record remains guarded by the progress-age check below.
            # Explicit user pauses are checked separately by the caller.
            try:
                active_workers = int(worker_count or 0)
            except (TypeError, ValueError, OverflowError):
                return True
            if active_workers < 0:
                return True
            try:
                metadata = json.loads(raw_metadata or "{}")
            except (TypeError, ValueError):
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}
            # Durable job state is checked by run_id; this snapshot expires by age.
            try:
                last_progress = float(metadata.get("progress_updated_at") or updated_at or 0.0)
            except (TypeError, ValueError, OverflowError):
                return True
            if not math.isfinite(last_progress):
                return True
            # worker_count is only a snapshot counter; a live runtime marker or durable job is
            # checked by the caller. A stale counter must not keep an orphaned claim stuck.
            if now - last_progress <= RECENT_DUBBING_ACTIVITY_SECONDS:
                return True
        return False
    except (OSError, sqlite3.Error):
        return True
    finally:
        if connection is not None:
            connection.close()


def has_active_durable_cycle_job(
    project_root: str | Path, run_id: str, *, exclude_job_id: str = ""
) -> bool:
    """Fail closed while this cycle has queued or executing work."""
    run_id = str(run_id or "").strip()
    if not run_id:
        return True
    database = Path(project_root).resolve() / "data" / "job_server" / "jobs.sqlite"
    if database.is_symlink() or not database.is_file():
        return True
    connection = None
    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.25)
        connection.execute("PRAGMA query_only=ON")
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
        }
        if not {"job_id", "kind", "state", "full_cycle_run_id"}.issubset(columns):
            return True
        row = connection.execute(
            "SELECT 1 FROM jobs WHERE full_cycle_run_id=? AND ("
            "((kind IN ('translation','dubbing','multilingual_media')) "
            "AND state IN ('queued','running','waiting_resource')) OR "
            "(kind='fullcycle_recovery' "
            "AND state IN ('queued','running','paused','waiting_resource'))) "
            "AND (?='' OR job_id<>?) LIMIT 1",
            (run_id, str(exclude_job_id or ""), str(exclude_job_id or "")),
        ).fetchone()
        return row is not None
    except (OSError, sqlite3.Error):
        return True
    finally:
        if connection is not None:
            connection.close()




def latest_stale_dubbing_recovery_job(
    project_root: str | Path, run_id: str, video_id: str
) -> tuple[str, str]:
    """Find a terminal recovery job after the Streamlit session has been lost."""
    run_id = str(run_id or "").strip()
    video_id = str(video_id or "").strip()
    if not run_id or not video_id:
        return "", ""
    root = Path(project_root).resolve()
    database = root / "data" / "job_server" / "jobs.sqlite"
    if database.is_symlink() or not database.is_file():
        return "", ""
    connection = None
    try:
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.25)
        connection.execute("PRAGMA query_only=ON")
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
        }
        if not {"job_id", "kind", "state", "payload_path", "full_cycle_run_id"}.issubset(columns):
            return "", ""
        rows = connection.execute(
            "SELECT job_id,state,payload_path FROM jobs "
            "WHERE full_cycle_run_id=? AND kind='fullcycle_recovery' "
            "AND state IN ('complete','failed') ORDER BY updated_at DESC LIMIT 8",
            (run_id,),
        ).fetchall()
        payload_root = (root / "data" / "job_server" / "payloads").resolve()
        for job_id, state, raw_payload_path in rows:
            job_id = str(job_id or "").strip()
            state = str(state or "").casefold()
            path = Path(str(raw_payload_path or ""))
            if not job_id or state not in {"complete", "failed"} or path.is_symlink():
                continue
            try:
                resolved = path.resolve(strict=True)
                if str(resolved.parent).casefold() != str(payload_root).casefold():
                    continue
                if resolved.name.casefold() != f"{job_id}.json".casefold():
                    continue
                if resolved.stat().st_size > 64 * 1024:
                    continue
                payload = json.loads(resolved.read_text(encoding="utf-8-sig"))
            except (OSError, TypeError, ValueError):
                continue
            if (
                isinstance(payload, dict)
                and str(payload.get("run_id") or "") == run_id
                and str(payload.get("video_id") or "") == video_id
                and str(payload.get("recovery") or "") == "stale_dubbing_claim"
            ):
                return job_id, state
        return "", ""
    except (OSError, sqlite3.Error, ValueError):
        return "", ""
    finally:
        if connection is not None:
            connection.close()


def register_stale_dubbing_claim_bridge(
    streamlit: Any,
    *,
    cycle_store: Any,
    run_id: str,
    project_root: str | Path,
    video_id: str,
    explicitly_paused: bool,
    runtime_status: Callable[[], Any],
) -> bool:
    """Submit durable recovery for a stale claim; UI itself only reads state."""
    fragment = getattr(streamlit, "fragment", None)
    if not callable(fragment):
        return False

    @fragment(run_every=15.0)
    def _bridge() -> None:
        try:
            status = cycle_store.stage_status(run_id, "dubbing")
            age = cycle_store.stage_age_seconds(run_id, "dubbing")
            details = cycle_store.stage_details(run_id, "dubbing")

            job_key = f"_nf_stale_dubbing_recovery_job:{run_id}"
            attempt_key = f"_nf_stale_dubbing_recovery_attempt:{run_id}"
            previous_job_id = str(streamlit.session_state.get(job_key) or "").strip()
            previous_state = ""
            if previous_job_id:
                try:
                    from .durable_job_client import status as durable_job_status
                    previous_job = durable_job_status(previous_job_id)
                except Exception:
                    return
                previous_state = str(previous_job.get("state") or "").casefold()
                if previous_state in {"queued", "running", "paused", "waiting_resource"}:
                    return
            elif str(status or "").casefold() == "pending":
                previous_job_id, previous_state = latest_stale_dubbing_recovery_job(
                    project_root, run_id, video_id
                )

            # Recovery commits the stage back to pending. Wake the normal producer
            # once after that durable job terminates; running-age checks apply only
            # to orphaned running claims.
            if (
                str(status or "").casefold() == "pending"
                and previous_job_id
                and previous_state in {"complete", "failed"}
            ):
                if explicitly_paused or has_active_durable_cycle_job(project_root, run_id):
                    return
                try:
                    wake_runtime = runtime_status()
                except Exception:
                    return
                if not isinstance(wake_runtime, dict) or "active" not in wake_runtime:
                    return
                if bool(wake_runtime["active"]) or has_recent_dubbing_activity(project_root, video_id):
                    return
                wake_key = f"_nf_stale_dubbing_recovery_wake:{previous_job_id}"
                if streamlit.session_state.get(wake_key):
                    return
                streamlit.session_state[wake_key] = time.monotonic()
                try:
                    streamlit.rerun(scope="app")
                except TypeError:
                    streamlit.rerun()
                return

            if not stale_dubbing_claim_recovery_due(
                status,
                age,
                worker_active=False,
                explicitly_paused=explicitly_paused,
                claim_details=details,
            ):
                return

            if has_active_durable_cycle_job(project_root, run_id):
                return
            runtime = runtime_status()
            if not isinstance(runtime, dict) or "active" not in runtime:
                return
            activity_active = has_recent_dubbing_activity(project_root, video_id)
            if not stale_dubbing_claim_recovery_due(
                status,
                age,
                worker_active=(bool(runtime["active"]) or activity_active),
                explicitly_paused=explicitly_paused,
                claim_details=details,
            ):
                return

            # Recheck runtime, activity, stage age and durable jobs before enqueueing.
            try:
                latest_runtime = runtime_status()
            except Exception:
                return
            if not isinstance(latest_runtime, dict) or "active" not in latest_runtime:
                return
            current_status = cycle_store.stage_status(run_id, "dubbing")
            current_age = cycle_store.stage_age_seconds(run_id, "dubbing")
            current_details = cycle_store.stage_details(run_id, "dubbing")
            current_activity = has_recent_dubbing_activity(project_root, video_id)
            if not stale_dubbing_claim_recovery_due(
                current_status,
                current_age,
                worker_active=(bool(latest_runtime["active"]) or current_activity),
                explicitly_paused=explicitly_paused,
                claim_details=current_details,
            ):
                return
            if has_active_durable_cycle_job(project_root, run_id):
                return

            now = time.monotonic()
            previous_attempt = streamlit.session_state.get(attempt_key)
            if isinstance(previous_attempt, (int, float)) and not isinstance(previous_attempt, bool):
                if now - float(previous_attempt) < RERUN_COOLDOWN_SECONDS:
                    return

            if str(current_status or "").casefold() != "running":
                return

            from .durable_job_client import submit_stale_dubbing_recovery
            recovery_job_id = submit_stale_dubbing_recovery(
                project_root, video_id=video_id, run_id=run_id
            )
            streamlit.session_state[attempt_key] = now
            streamlit.session_state[job_key] = str(recovery_job_id)
            try:
                streamlit.rerun(scope="app")
            except TypeError:
                streamlit.rerun()
        except Exception as exc:
            try:
                streamlit.session_state["_nf_stale_dubbing_bridge_error"] = type(exc).__name__
            except Exception:
                pass

    _bridge()
    return True
