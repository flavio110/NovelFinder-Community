from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import hashlib
import http.client
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .completion_store_a113 import CompletionStore

VERSION = "A1.13.12.3-authoritative-fullcycle-ui-recycle-bridge-1"
TERMINAL_RUN_STATES = {"complete", "completed", "done", "success", "passed", "cancelled", "obsolete"}
WAKE_ACTION = "wake_existing_full_cycle"

# Exact, project-owned launchers already present in the NovelFinder runtime.
# No model-generated shell command is ever executed.
KNOWN_LAUNCHERS: dict[str, tuple[str, str]] = {
    "self_optimization_loop_r47.json": ("EXECUTAR_SELF_OPTIMIZATION_R47.cmd", "R4.7 Self Optimization"),
    "validated_evolution_candidate_builder_r49.json": ("EXECUTAR_VALIDATED_EVOLUTION_CANDIDATES_R49.cmd", "R4.9 Validated Evolution Candidates"),
    "governed_candidate_evaluation_r410.json": ("EXECUTAR_GOVERNED_CANDIDATE_EVALUATION_R410.cmd", "R4.10 Candidate Evaluation"),
    "integration_target_binder_r411.json": ("EXECUTAR_INTEGRATION_TARGET_BINDER_R411.cmd", "R4.11 Integration Target Binder"),
    "zero_cost_compute_mesh_r451_handoff.json": ("EXECUTAR_ZERO_COST_COMPUTE_MESH_R451.cmd", "R4.5.1 Zero Cost Compute Mesh"),
    "resource_autopilot_state.json": ("EXECUTAR_RESOURCE_INTELLIGENCE.cmd", "Resource Intelligence"),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _replace_with_retry(temp_name: str, path: Path, attempts: int = 9) -> None:
    last: OSError | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            os.replace(temp_name, path)
            return
        except OSError as exc:
            last = exc
            if attempt + 1 >= attempts:
                break
            time.sleep(min(0.45, 0.035 * (2 ** attempt)))
    if last is not None:
        raise last


def atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}



def known_launcher_spec(root: Path | str, item: dict[str, Any]) -> dict[str, Any] | None:
    source = Path(str(item.get("source") or ""))
    pair = KNOWN_LAUNCHERS.get(source.name.casefold())
    if pair is None:
        return None
    launcher_name, label = pair
    launcher = Path(root).resolve() / launcher_name
    if not launcher.is_file():
        return None
    try:
        digest = hashlib.sha256(launcher.read_bytes()).hexdigest().upper()
    except OSError:
        digest = ""
    return {
        "launcher_name": launcher_name,
        "launcher_path": str(launcher),
        "launcher_sha256": digest,
        "label": label,
        "source_name": source.name,
    }

def _app_wake_contract(root: Path) -> dict[str, Any]:
    app = root / "app.py"
    if not app.is_file():
        return {"ok": False, "reason": "app_py_missing", "path": str(app)}
    try:
        text = app.read_text(encoding="utf-8-sig", errors="replace")
    except Exception as exc:
        return {"ok": False, "reason": f"app_read_error:{type(exc).__name__}", "path": str(app)}
    markers = {
        "wake_file": "autoresume_wake.json" in text,
        "wake_action": "wake_existing_full_cycle" in text,
        "latest_run_pin": "AUTORESUME_RUN_ID_NOT_LATEST" in text,
        "create_or_resume": "cycle_store.create_or_resume(" in text,
    }
    return {"ok": all(markers.values()), "path": str(app), "markers": markers}


def _fullcycle_identity(path: Path, requested_run_id: str, requested_stage: str) -> dict[str, Any]:
    if not path.is_file():
        return {"ok": False, "reason": "full_cycle_db_missing", "db": str(path)}
    conn: sqlite3.Connection | None = None
    try:
        uri = "file:" + path.as_posix() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if not {"full_cycle_runs", "full_cycle_stages"}.issubset(tables):
            return {"ok": False, "reason": "full_cycle_schema_missing", "db": str(path)}
        # Match the bridge already installed in app.py: newest recoverable run wins.
        latest = conn.execute(
            """
            SELECT * FROM full_cycle_runs
            WHERE lower(COALESCE(status,'')) NOT IN
              ('complete','completed','done','success','passed','cancelled','obsolete')
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()
        if latest is None:
            return {"ok": False, "reason": "no_recoverable_run", "db": str(path)}
        latest_d = dict(latest)
        latest_run_id = str(latest_d.get("run_id") or "")
        if requested_run_id and latest_run_id != requested_run_id:
            return {
                "ok": False,
                "reason": "requested_run_not_latest_recoverable",
                "db": str(path),
                "requested_run_id": requested_run_id,
                "latest_run_id": latest_run_id,
                "video_id": str(latest_d.get("video_id") or ""),
            }
        stage = None
        if requested_stage:
            stage = conn.execute(
                "SELECT * FROM full_cycle_stages WHERE run_id=? AND stage=? LIMIT 1",
                (latest_run_id, requested_stage),
            ).fetchone()
        stage_rows = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM full_cycle_stages WHERE run_id=? ORDER BY stage",
                (latest_run_id,),
            ).fetchall()
        ]
        progress_payload = {"run": latest_d, "stages": stage_rows}
        progress_fingerprint = hashlib.sha256(
            json.dumps(
                progress_payload, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":")
            ).encode("utf-8", "replace")
        ).hexdigest()
        pending_stages = [
            str(row.get("stage") or "")
            for row in stage_rows
            if str(row.get("status") or "").casefold()
            not in {"complete", "completed", "done", "success", "passed", "cancelled", "obsolete", "skipped"}
        ]
        return {
            "ok": True,
            "db": str(path),
            "run_id": latest_run_id,
            "video_id": str(latest_d.get("video_id") or ""),
            "run_status": str(latest_d.get("status") or ""),
            "stage": dict(stage) if stage is not None else {},
            "stage_rows": stage_rows,
            "pending_stages": pending_stages,
            "progress_fingerprint": progress_fingerprint,
        }
    except Exception as exc:
        return {"ok": False, "reason": f"full_cycle_read_error:{type(exc).__name__}:{exc}", "db": str(path)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _parse_utc_epoch(value: Any) -> float:
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except Exception:
        return 0.0


def _wake_age_seconds(payload: dict[str, Any]) -> float:
    created = _parse_utc_epoch(payload.get("created_at"))
    if created <= 0:
        return 1.0e9
    return max(0.0, time.time() - created)


def _streamlit_health(port: int = 8501, timeout: float = 0.2) -> bool:
    connection = None
    healthy = False
    try:
        connection = http.client.HTTPConnection(
            "127.0.0.1", int(port), timeout=max(0.2, float(timeout)),
        )
        connection.request("GET", "/_stcore/health")
        response = connection.getresponse()
        healthy = int(getattr(response, "status", 0) or 0) == 200
    except Exception:
        healthy = False
    if connection is not None:
        try:
            connection.close()
        except Exception:
            healthy = False
    return healthy


def _open_loopback_ui(port: int = 8501) -> bool:
    """Compatibility shim.

    Automatic browser opening is permanently disabled for server/recovery
    paths. The already-open browser tab reconnects to the fixed loopback URL.
    """
    return False

def _start_streamlit(root: Path, port: int = 8501) -> dict[str, Any]:
    # Starting the local server and opening a browser are separate concerns.
    # Recovery may always start the headless server, but must never open tabs.
    if _streamlit_health(port):
        return {
            "status": "ALREADY_HEALTHY",
            "started": False,
            "healthy": True,
            "browser_opened": False,
        }

    candidates = [
        root / "venv" / "Scripts" / "pythonw.exe",
        root / "venv" / "Scripts" / "python.exe",
        root / "venv" / "bin" / "python",
    ]
    python = next((path for path in candidates if path.is_file()), None)
    app = root / "app.py"
    if python is None or not app.is_file():
        return {
            "status": "RUNTIME_NOT_FOUND",
            "started": False,
            "healthy": False,
            "browser_opened": False,
        }

    command = [
        str(python), "-m", "streamlit", "run", str(app),
        "--server.address", "127.0.0.1",
        "--server.port", str(int(port)),
        "--server.fileWatcherType", "none",
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]
    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": {
            **os.environ,
            "NOVELFINDER_ROOT": str(root),
            "PYTHONPATH": str(root),
            "NOVELFINDER_A11312_DISABLE_UI_NUDGE": "1",
        },
    }
    if os.name == "nt":
        flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        flags |= int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        flags |= int(getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0x00000020))
        if flags:
            kwargs["creationflags"] = flags

    try:
        proc = subprocess.Popen(command, **kwargs)
    except Exception as exc:
        return {
            "status": "START_FAILED",
            "started": False,
            "healthy": False,
            "browser_opened": False,
            "error_type": type(exc).__name__,
        }

    healthy = False
    for _ in range(16):
        time.sleep(0.35)
        if _streamlit_health(port, timeout=0.5):
            healthy = True
            break
        if proc.poll() is not None:
            break

    return {
        "status": "STARTED_HEALTHY" if healthy else "STARTED_HEALTH_PENDING",
        "started": True,
        "healthy": healthy,
        "pid": int(proc.pid),
        "browser_opened": False,
    }

def _norm_path_text(value: Any) -> str:
    try:
        return str(Path(str(value or "")).resolve()).replace("\\", "/").casefold()
    except Exception:
        return str(value or "").replace("\\", "/").casefold()


def _snapshot_is_novelfinder_streamlit(root: Path, cmd: str, cwd: str = "") -> bool:
    root_text = _norm_path_text(root)
    app_text = _norm_path_text(root / "app.py")
    cmd_text = str(cmd or "").replace("\\", "/").casefold()
    cwd_text = _norm_path_text(cwd) if cwd else ""
    has_streamlit = "streamlit" in cmd_text
    has_app = app_text in cmd_text or ("app.py" in cmd_text and root_text in cmd_text)
    rooted = root_text in cmd_text or (cwd_text and cwd_text == root_text)
    return bool(has_streamlit and has_app and rooted)


def _find_novelfinder_streamlit(root: Path) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    try:
        import psutil  # type: ignore
        for proc in psutil.process_iter(["pid", "name", "cmdline", "cwd", "create_time"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
                cwd = str(proc.info.get("cwd") or "")
                if _snapshot_is_novelfinder_streamlit(root, cmd, cwd):
                    found.append({
                        "pid": int(proc.info.get("pid") or 0),
                        "name": str(proc.info.get("name") or ""),
                        "cmd": cmd,
                        "cwd": cwd,
                        "create_time": float(proc.info.get("create_time") or 0.0),
                    })
            except Exception:
                continue
    except Exception:
        return []
    return found


def _other_fullcycle_running(root: Path, target_db: Path, target_run: str) -> list[dict[str, str]]:
    active: list[dict[str, str]] = []
    analyses = root / "data" / "analyses"
    if not analyses.exists():
        return active
    try:
        dbs = list(analyses.glob("*/full_cycle.sqlite"))
    except Exception:
        dbs = []
    target_key = _norm_path_text(target_db)
    for db in dbs:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=0.5)
            rows = conn.execute(
                "SELECT run_id,stage,status FROM full_cycle_stages WHERE lower(COALESCE(status,''))='running' LIMIT 4"
            ).fetchall()
            for run_id, stage, status in rows:
                if _norm_path_text(db) == target_key and str(run_id or "") == str(target_run or ""):
                    continue
                active.append({"db": str(db), "run_id": str(run_id or ""), "stage": str(stage or ""), "status": str(status or "")})
        except Exception:
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return active[:12]


def recycle_fullcycle_ui(
    root: Path | str,
    *,
    video_id: str,
    run_id: str,
    source_db: Path | str | None = None,
    force: bool = False,
    cooldown_seconds: float = 30.0,
) -> dict[str, Any]:
    """Recycle only the proven NovelFinder Streamlit process when safe.

    This is an escalation for an old durable wake that a healthy-but-idle server
    has not consumed.  It never kills unrelated Python processes, never touches
    FullCycle checkpoints, and refuses to recycle while another FullCycle stage
    is running.
    """
    root_path = Path(root).resolve()
    if os.getenv("NOVELFINDER_A11312_DISABLE_UI_NUDGE") == "1":
        return {"status": "DISABLED_BY_ENV", "recycled": False}
    db = Path(source_db) if source_db else root_path / "data" / "analyses" / str(video_id) / "full_cycle.sqlite"
    identity = _fullcycle_identity(db, str(run_id or ""), "")
    if not identity.get("ok"):
        return {"status": "RECYCLE_IDENTITY_NOT_PROVEN", "recycled": False, "identity": identity}
    pending = list(identity.get("pending_stages") or [])
    next_stage = str(pending[0] if pending else "")
    stage_row = next((dict(row) for row in identity.get("stage_rows") or [] if str(row.get("stage") or "") == next_stage), {})
    next_status = str(stage_row.get("status") or "").casefold()
    if not next_stage or next_status not in {"pending", "blocked"}:
        return {
            "status": "RECYCLE_DEFERRED_STAGE_NOT_IDLE",
            "recycled": False,
            "next_stage": next_stage,
            "next_stage_status": next_status,
        }
    other_running = _other_fullcycle_running(root_path, db, str(run_id or ""))
    if other_running:
        return {"status": "RECYCLE_DEFERRED_OTHER_FULLCYCLE_RUNNING", "recycled": False, "other_running": other_running}

    state_path = root_path / "data" / "diagnostics" / "a113_completion" / "fullcycle_ui_recycle.json"
    previous = _read_json(state_path) if state_path.is_file() else {}
    now = time.time()
    same = str(previous.get("video_id") or "") == str(video_id or "") and str(previous.get("run_id") or "") == str(run_id or "")
    last = float(previous.get("recycle_epoch") or 0.0)
    if not force and same and last > 0.0 and now - last < max(60.0, float(cooldown_seconds)):
        return {"status": "RECYCLE_COOLDOWN", "recycled": False, "seconds_since_recycle": round(now - last, 3)}

    processes = _find_novelfinder_streamlit(root_path)
    if _streamlit_health(8501) and not processes:
        return {"status": "RECYCLE_STREAMLIT_IDENTITY_UNPROVEN", "recycled": False, "healthy": True}

    stopped: list[int] = []
    errors: list[str] = []
    if processes:
        try:
            import psutil  # type: ignore
            proc_map = {}
            for row in processes:
                pid = int(row.get("pid") or 0)
                if not pid:
                    continue
                try:
                    proc = psutil.Process(pid)
                    proc_map[pid] = proc
                    proc.terminate()
                except Exception as exc:
                    errors.append(f"terminate:{pid}:{type(exc).__name__}:{exc}"[:800])
            if proc_map:
                _, alive = psutil.wait_procs(list(proc_map.values()), timeout=8.0)
                for proc in alive:
                    try:
                        proc.kill()
                    except Exception as exc:
                        errors.append(f"kill:{proc.pid}:{type(exc).__name__}:{exc}"[:800])
                if alive:
                    psutil.wait_procs(alive, timeout=4.0)
            for pid in proc_map:
                try:
                    if not psutil.pid_exists(pid):
                        stopped.append(pid)
                except Exception:
                    stopped.append(pid)
        except Exception as exc:
            return {"status": "RECYCLE_STOP_FAILED", "recycled": False, "error": f"{type(exc).__name__}:{exc}"}

    # Give the socket a brief chance to close before starting the replacement.
    for _ in range(20):
        if not _streamlit_health(8501, timeout=0.25):
            break
        time.sleep(0.2)
    started = _start_streamlit(root_path, port=8501)
    recycled = bool(started.get("started") and started.get("healthy")) or (not processes and bool(started.get("healthy")))
    evidence = {
        "version": VERSION,
        "recycle_at": utc_now(),
        "recycle_epoch": now,
        "video_id": str(video_id or ""),
        "run_id": str(run_id or ""),
        "source_db": str(db),
        "next_stage": next_stage,
        "next_stage_status": next_status,
        "matched_streamlit_pids": [int(row.get("pid") or 0) for row in processes],
        "stopped_pids": stopped,
        "errors": errors,
        "start": started,
        "recycled": recycled,
        "checkpoint_reset": False,
    }
    atomic_json(state_path, evidence)
    return {
        "status": "RECYCLED_HEALTHY" if recycled else "RECYCLE_START_PENDING",
        "recycled": recycled,
        "evidence_path": str(state_path),
        **evidence,
    }


def nudge_fullcycle_ui(
    root: Path | str,
    *,
    video_id: str,
    run_id: str,
    force: bool = False,
    cooldown_seconds: float = 30.0,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    state_path = root_path / "data" / "diagnostics" / "a113_completion" / "fullcycle_ui_nudge.json"
    previous = _read_json(state_path) if state_path.is_file() else {}
    now = time.time()
    same_run = (
        str(previous.get("video_id") or "") == str(video_id or "")
        and str(previous.get("run_id") or "") == str(run_id or "")
    )
    last_epoch = float(previous.get("nudge_epoch") or 0.0)
    if not force and same_run and last_epoch > 0 and now - last_epoch < max(30.0, float(cooldown_seconds)):
        return {
            "status": "COOLDOWN",
            "video_id": str(video_id or ""),
            "run_id": str(run_id or ""),
            "seconds_since_nudge": round(now - last_epoch, 3),
        }
    result = _start_streamlit(root_path, port=8501)
    evidence = {
        "version": VERSION,
        "nudge_at": utc_now(),
        "nudge_epoch": now,
        "video_id": str(video_id or ""),
        "run_id": str(run_id or ""),
        "loopback_only": True,
        "result": result,
    }
    atomic_json(state_path, evidence)
    return {**result, "evidence_path": str(state_path), "video_id": str(video_id or ""), "run_id": str(run_id or "")}


class NativeExecutionBridge:
    """Bind A1.13 work to already-authoritative NovelFinder executors.

    The first native binding intentionally targets FullCycle because NovelFinder
    already has a durable wake bridge in app.py. We do NOT call FullCycleRunner
    with a partial handler map: that runner marks missing handlers as skipped.
    Instead we write the exact durable wake request the existing app consumes.
    """

    def __init__(self, root: Path | str, store: CompletionStore) -> None:
        self.root = Path(root).resolve()
        self.store = store

    @property
    def wake_path(self) -> Path:
        return self.root / "data" / "diagnostics" / "boot_guardian" / "autoresume_wake.json"

    def binding_for(self, item: dict[str, Any], metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        metadata = dict(metadata or item.get("metadata") or {})
        action = str(metadata.get("ai_action_kind") or "").casefold()
        if action == "distributed_compute":
            from .distributed_worker_executor_a351 import validate
            try:
                validate(metadata.get("compute_spec"))
            except (ValueError, TypeError):
                return {"bound": False, "executor_id": "nf_worker01_cpu", "reason": "INVALID_COMPUTE_SPEC"}
            return {"bound": True, "executor_id": "nf_worker01_cpu", "executor_name": "NovelFinder bounded CPU worker", "reason": "ResourceComputeBroker + AtomicHandoffQueue"}
        source = Path(str(item.get("source") or ""))
        run_id = str(metadata.get("full_cycle_run_id") or "")
        if action == "code_fix" or str(item.get("domain") or "") == "code":
            return {
                "bound": action == "code_fix",
                "executor_id": "a113_code_worker",
                "executor_name": "A1.13 Code Worker transacional",
                "reason": "Correções de código são aplicadas pelo worker A1.13 com backup, compilação, testes e rollback.",
            }
        if source.name.casefold() in {"full_cycle.sqlite", "full_cycle.sqlite3"} and run_id:
            contract = _app_wake_contract(self.root)
            return {
                "bound": bool(contract.get("ok")),
                "executor_id": "fullcycle_autoresume_wake_bridge",
                "executor_name": "FullCycle Auto Resume Wake Bridge",
                "reason": (
                    "Usa o pedido durável autoresume_wake.json para acionar o create_or_resume já existente; "
                    "não chama o runner com handlers incompletos."
                ),
                "contract": contract,
                "wake_path": str(self.wake_path),
                "run_id": run_id,
                "video_id": str(metadata.get("full_cycle_video_id") or item.get("project_id") or ""),
            }
        launcher = known_launcher_spec(self.root, item)
        if launcher is not None:
            return {
                "bound": True,
                "executor_id": "novelfinder_known_launcher",
                "executor_name": launcher["label"],
                "reason": "Executor oficial existente no próprio NovelFinder, selecionado por mapeamento exato da fonte; nenhum shell é gerado pela IA.",
                **launcher,
            }
        return {
            "bound": False,
            "executor_id": "structured_handoff",
            "executor_name": "Handoff estruturado",
            "reason": "Ainda não há adapter nativo comprovado para este tipo de trabalho; o pedido fica disponível para o worker existente.",
        }


    def _execute_known_launcher(
        self, work_id: str, item: dict[str, Any], metadata: dict[str, Any], binding: dict[str, Any]
    ) -> dict[str, Any]:
        launcher = Path(str(binding.get("launcher_path") or ""))
        if not launcher.is_file() or launcher.parent.resolve() != self.root:
            return {"status": "NATIVE_BINDING_UNAVAILABLE", "work_id": work_id, "binding": binding}
        with self.store.lease(work_id, "a113_native_launcher", ttl_seconds=1200.0) as lease_id:
            if not lease_id:
                return {"status": "NATIVE_EXECUTOR_LEASE_BUSY", "work_id": work_id, "binding": binding}
            started = utc_now()
            log_dir = self.root / "data" / "diagnostics" / "a113_native_exec"
            log_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            log_path = log_dir / f"{work_id}_{stamp}.log"
            try:
                if os.name != "nt":
                    raise RuntimeError("known_cmd_launcher_requires_windows")
                comspec = os.environ.get("COMSPEC") or "cmd.exe"
                proc = subprocess.run(
                    [comspec, "/d", "/s", "/c", f'call "{launcher}"'],
                    cwd=str(self.root), input="\n" * 32, capture_output=True, text=True,
                    timeout=900, env={**os.environ, "NOVELFINDER_ROOT": str(self.root), "PYTHONPATH": str(self.root)},
                )
                output = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-120000:]
                output = re.sub(r"(?i)(api[_ -]?key|token|secret|password)(\s*[:=]\s*)\S+", r"\1\2<REDACTED>", output)
                output = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~-]+", "Bearer <REDACTED>", output)
                output = re.sub(r"\bsk-[A-Za-z0-9_-]{10,}\b", "<REDACTED>", output)
                log_path.write_text(output, encoding="utf-8", errors="replace")
                passed = proc.returncode == 0
                self.store.patch_metadata(work_id, {
                    "native_executor": binding, "native_dispatch_status": "LAUNCHER_COMPLETED" if passed else "LAUNCHER_FAILED",
                    "native_dispatch_at": started, "native_launcher_returncode": int(proc.returncode),
                    "native_launcher_log": str(log_path),
                }, touch_action=True)
                self.store.emit(work_id, "native_known_launcher", {
                    "launcher": str(launcher), "sha256": binding.get("launcher_sha256"),
                    "returncode": int(proc.returncode), "log": str(log_path),
                })
                if not passed:
                    self.store.bump_attempt(work_id, reason=f"native_launcher_rc_{proc.returncode}")
                return {
                    "status": "NATIVE_LAUNCHER_COMPLETED" if passed else "NATIVE_LAUNCHER_FAILED",
                    "work_id": work_id, "returncode": int(proc.returncode), "log_path": str(log_path),
                    "binding": binding,
                }
            except subprocess.TimeoutExpired as exc:
                log_path.write_text(str(exc), encoding="utf-8")
                self.store.bump_attempt(work_id, reason="native_launcher_timeout")
                self.store.patch_metadata(work_id, {
                    "native_executor": binding, "native_dispatch_status": "LAUNCHER_TIMEOUT",
                    "native_dispatch_at": started, "native_launcher_log": str(log_path),
                }, touch_action=True)
                return {"status": "NATIVE_LAUNCHER_TIMEOUT", "work_id": work_id, "log_path": str(log_path), "binding": binding}
            except Exception as exc:
                log_path.write_text(f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
                self.store.patch_metadata(work_id, {
                    "native_executor": binding, "native_dispatch_status": "LAUNCHER_ERROR",
                    "native_dispatch_at": started, "native_launcher_log": str(log_path),
                }, touch_action=True)
                return {
                    "status": "NATIVE_LAUNCHER_ERROR", "work_id": work_id,
                    "error": f"{type(exc).__name__}:{exc}", "log_path": str(log_path), "binding": binding,
                }

    def execute(self, work_id: str, item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any] | None:
        action = str(metadata.get("ai_action_kind") or "").casefold()
        binding = self.binding_for(item, metadata)
        if action == "distributed_compute":
            if not binding.get("bound"):
                return {"status": "NATIVE_BINDING_UNAVAILABLE", "work_id": work_id, "binding": binding}
            from .resource_compute_broker import ResourceComputeBroker
            result = ResourceComputeBroker(self.root).execute_cpu_task(metadata["compute_spec"], allow_local_fallback=bool(metadata.get("allow_local_fallback", True)))
            self.store.patch_metadata(work_id, {"native_executor": binding, "native_compute_result": result}, touch_action=True)
            self.store.emit(work_id, "native_distributed_compute", result)
            # Completion is reconciled by the owner from a verified ACK; this
            # bridge does not claim the whole parent pipeline is done.
            return {**result, "work_id": work_id, "binding": binding}
        if binding.get("executor_id") == "novelfinder_known_launcher" and action in {"resume", "retry", "research", "inspect", "verify"}:
            return self._execute_known_launcher(work_id, item, metadata, binding)
        if action not in {"resume", "create_or_resume", "wake_existing_full_cycle"} or binding.get("executor_id") != "fullcycle_autoresume_wake_bridge":
            return None
        if not binding.get("bound"):
            return {
                "status": "NATIVE_BINDING_UNAVAILABLE",
                "work_id": work_id,
                "binding": binding,
            }
        source_db = Path(str(item.get("source") or ""))
        requested_run = str(metadata.get("full_cycle_run_id") or "")
        requested_stage = str(item.get("stage") or "")
        identity = _fullcycle_identity(source_db, requested_run, requested_stage)
        if not identity.get("ok"):
            reason = str(identity.get("reason") or "")
            if reason == "no_recoverable_run":
                # A1.13.12.3: the native bridge is an executor, not the source of
                # truth for terminal FullCycle state.  A transient observation must
                # never mark the derived work item done.  Discovery will reconcile
                # it from the authoritative SQLite on the next scan.
                try:
                    self.store.patch_metadata(work_id, {
                        "native_terminal_observation": reason,
                        "native_terminal_observed_at": utc_now(),
                    }, touch_action=False)
                except Exception:
                    pass
                return {"status": "ALREADY_COMPLETE_OR_NOT_RECOVERABLE", "work_id": work_id, "identity": identity, "binding": binding}
            if reason == "requested_run_not_latest_recoverable":
                try:
                    self.store.set_state(work_id, "obsolete", details={"reason": reason, "latest_run_id": identity.get("latest_run_id")})
                except Exception:
                    pass
                return {"status": "SUPERSEDED_BY_NEWER_FULLCYCLE_RUN", "work_id": work_id, "identity": identity, "binding": binding}
            return {"status": "NATIVE_PRECHECK_FAILED", "work_id": work_id, "identity": identity, "binding": binding}

        video_id = str(identity.get("video_id") or "")
        run_id = str(identity.get("run_id") or "")
        if not video_id or not run_id:
            return {"status": "NATIVE_IDENTITY_INCOMPLETE", "work_id": work_id, "identity": identity, "binding": binding}

        current_fingerprint = str(identity.get("progress_fingerprint") or "")
        prior_fingerprint = str(metadata.get("native_progress_fingerprint") or "")
        prior_progress_epoch = float(metadata.get("native_progress_epoch") or 0.0)
        if prior_fingerprint and current_fingerprint and current_fingerprint != prior_fingerprint:
            now_epoch = time.time()
            self.store.patch_metadata(work_id, {
                "native_executor": binding,
                "native_dispatch_status": "PROGRESS_OBSERVED",
                "native_progress_fingerprint": current_fingerprint,
                "native_progress_epoch": now_epoch,
                "native_progress_at": utc_now(),
                "native_pending_stages": list(identity.get("pending_stages") or []),
            }, touch_action=True)
            self.store.emit(work_id, "native_fullcycle_progress", {
                "video_id": video_id,
                "run_id": run_id,
                "stage": requested_stage,
                "pending_stages": list(identity.get("pending_stages") or []),
            })
            return {
                "status": "NATIVE_FULLCYCLE_PROGRESS_OBSERVED",
                "work_id": work_id,
                "video_id": video_id,
                "run_id": run_id,
                "stage": requested_stage,
                "pending_stages": list(identity.get("pending_stages") or []),
                "progress_fingerprint": current_fingerprint,
                "binding": binding,
            }

        existing = _read_json(self.wake_path) if self.wake_path.is_file() else {}
        if existing:
            same = (
                str(existing.get("action") or "") == WAKE_ACTION
                and str(existing.get("video_id") or "") == video_id
                and str(existing.get("run_id") or "") == run_id
            )
            if same:
                age_seconds = _wake_age_seconds(existing)
                waiting_status = "WAKE_PENDING_PROGRESS"
                nudge: dict[str, Any] = {}
                if age_seconds >= 90.0:
                    nudge = nudge_fullcycle_ui(self.root, video_id=video_id, run_id=run_id, force=False)
                    if str(nudge.get("status") or "") == "COOLDOWN":
                        waiting_status = "WAKE_STALE_NUDGE_COOLDOWN"
                    elif bool(nudge.get("healthy")):
                        waiting_status = "WAKE_UI_NUDGED"
                    elif str(nudge.get("status") or "") == "DISABLED_BY_ENV":
                        waiting_status = "WAKE_STALE_NUDGE_DISABLED"
                    else:
                        waiting_status = "WAKE_WAITING_STREAMLIT"

                    # A1.13.12.3 escalation: an old wake + unchanged authoritative
                    # fingerprint + idle pending stage means a healthy port did not
                    # execute the app session. Recycle only the proven NovelFinder
                    # Streamlit process, with a long cooldown and no checkpoint reset.
                    stage_status = str((identity.get("stage") or {}).get("status") or "").casefold()
                    unchanged = bool(prior_fingerprint and current_fingerprint == prior_fingerprint)
                    if age_seconds >= 180.0 and unchanged and stage_status in {"pending", "blocked"}:
                        recycle = recycle_fullcycle_ui(
                            self.root, video_id=video_id, run_id=run_id, source_db=source_db, force=False
                        )
                        nudge = {**nudge, "recycle": recycle}
                        if bool(recycle.get("recycled")):
                            waiting_status = "WAKE_UI_RECYCLED"
                        elif str(recycle.get("status") or "").startswith("RECYCLE_DEFERRED") or str(recycle.get("status") or "") in {"RECYCLE_COOLDOWN", "RECYCLE_STREAMLIT_IDENTITY_UNPROVEN"}:
                            waiting_status = "WAKE_RECYCLE_DEFERRED"
                self.store.patch_metadata(work_id, {
                    "native_executor": binding,
                    "native_dispatch_status": waiting_status,
                    "native_wait_observed_at": utc_now(),
                    "native_wake_age_seconds": round(age_seconds, 3),
                    "native_progress_fingerprint": current_fingerprint or prior_fingerprint,
                    "native_pending_stages": list(identity.get("pending_stages") or []),
                    "native_ui_nudge": nudge,
                }, touch_action=False)
                return {
                    "status": "NATIVE_" + waiting_status,
                    "work_id": work_id,
                    "wake_path": str(self.wake_path),
                    "wake_age_seconds": round(age_seconds, 3),
                    "video_id": video_id,
                    "run_id": run_id,
                    "pending_stages": list(identity.get("pending_stages") or []),
                    "progress_fingerprint": current_fingerprint,
                    "ui_nudge": nudge,
                    "binding": binding,
                }
            self.store.patch_metadata(work_id, {
                "native_executor": binding,
                "native_dispatch_status": "WAKE_BUSY_OTHER_RUN",
                "native_wait_observed_at": utc_now(),
                "native_busy_video_id": str(existing.get("video_id") or ""),
                "native_busy_run_id": str(existing.get("run_id") or ""),
            }, touch_action=False)
            return {
                "status": "NATIVE_WAKE_BUSY_OTHER_RUN",
                "work_id": work_id,
                "wake_path": str(self.wake_path),
                "existing_video_id": str(existing.get("video_id") or ""),
                "existing_run_id": str(existing.get("run_id") or ""),
                "binding": binding,
            }

        # A1.13.12.2: the UI may have consumed the durable wake after it proved
        # that the exact FullCycle run is bound to the current Streamlit runtime.
        # That receipt is stronger than a missing wake file and must be honored
        # before creating another request.  This avoids a wake/nudge loop while
        # the existing automatic translation path is already entering work.
        handshake_path = (
            self.root
            / "data"
            / "diagnostics"
            / "a113_completion"
            / "fullcycle_wake_runtime_handshake.json"
        )
        handshake = _read_json(handshake_path) if handshake_path.is_file() else {}
        handshake_matches = bool(
            str(handshake.get("status") or "") == "CONSUMED_RUNTIME_BOUND"
            and str(handshake.get("video_id") or "") == video_id
            and str(handshake.get("run_id") or "") == run_id
        )
        handshake_epoch = float(handshake.get("consumed_epoch") or 0.0)
        handshake_age = (
            max(0.0, time.time() - handshake_epoch)
            if handshake_epoch > 0.0
            else 1.0e9
        )
        if handshake_matches and handshake_age < 21600.0:
            self.store.patch_metadata(work_id, {
                "native_executor": binding,
                "native_dispatch_status": "RUNTIME_BOUND_SETTLING",
                "native_wait_observed_at": utc_now(),
                "native_progress_fingerprint": current_fingerprint or prior_fingerprint,
                "native_pending_stages": list(identity.get("pending_stages") or []),
                "native_runtime_handshake": {
                    "status": str(handshake.get("status") or ""),
                    "video_id": video_id,
                    "run_id": run_id,
                    "consumed_at": str(handshake.get("consumed_at") or ""),
                    "age_seconds": round(handshake_age, 3),
                    "path": str(handshake_path),
                },
            }, touch_action=False)
            return {
                "status": "NATIVE_FULLCYCLE_PROGRESS_SETTLING",
                "settling_reason": "runtime_wake_consumed_and_exact_run_bound",
                "work_id": work_id,
                "video_id": video_id,
                "run_id": run_id,
                "stage": requested_stage,
                "pending_stages": list(identity.get("pending_stages") or []),
                "progress_fingerprint": current_fingerprint,
                "runtime_handshake": handshake,
                "runtime_handshake_path": str(handshake_path),
                "binding": binding,
            }

        # A wake may have just been consumed by Streamlit after DB progress. Give
        # discovery a short settling window instead of immediately recreating it.
        if prior_progress_epoch > 0.0 and time.time() - prior_progress_epoch < 180.0:
            self.store.patch_metadata(work_id, {
                "native_executor": binding,
                "native_dispatch_status": "PROGRESS_SETTLING",
                "native_wait_observed_at": utc_now(),
                "native_progress_fingerprint": current_fingerprint or prior_fingerprint,
            }, touch_action=False)
            return {
                "status": "NATIVE_FULLCYCLE_PROGRESS_SETTLING",
                "work_id": work_id,
                "video_id": video_id,
                "run_id": run_id,
                "stage": requested_stage,
                "binding": binding,
            }

        payload = {
            "version": VERSION,
            "created_at": utc_now(),
            "action": WAKE_ACTION,
            "video_id": video_id,
            "run_id": run_id,
            "source": "a113_native_completion_supervisor",
            "pipeline_status": str(identity.get("run_status") or ""),
            "a113": {
                "work_id": work_id,
                "stage": requested_stage,
                "source_db": str(source_db),
                "identity_sha256": hashlib.sha256(f"{video_id}|{run_id}|{requested_stage}".encode("utf-8")).hexdigest(),
                "progress_fingerprint": current_fingerprint,
            },
        }
        atomic_json(self.wake_path, payload)
        self.store.patch_metadata(work_id, {
            "native_executor": binding,
            "native_dispatch_status": "WAKE_REQUESTED",
            "native_dispatch_at": utc_now(),
            "native_wake_path": str(self.wake_path),
            "native_progress_fingerprint": current_fingerprint,
            "native_progress_epoch": float(metadata.get("native_progress_epoch") or 0.0),
            "native_pending_stages": list(identity.get("pending_stages") or []),
        }, touch_action=True)
        self.store.emit(work_id, "native_fullcycle_wake", {
            "wake_path": str(self.wake_path),
            "video_id": video_id,
            "run_id": run_id,
            "stage": requested_stage,
            "progress_fingerprint": current_fingerprint,
        })
        return {
            "status": "NATIVE_FULLCYCLE_WAKE_REQUESTED",
            "work_id": work_id,
            "wake_path": str(self.wake_path),
            "video_id": video_id,
            "run_id": run_id,
            "stage": requested_stage,
            "pending_stages": list(identity.get("pending_stages") or []),
            "progress_fingerprint": current_fingerprint,
            "binding": binding,
        }
