from __future__ import annotations
import dataclasses, json, os, sqlite3, subprocess, sys, time
from pathlib import Path
from typing import Any
from novelfinder.services import durable_job_lineage as _lineage

TERMINAL={"complete","failed","cancelled"}

def root_path() -> Path:
    return Path(__file__).resolve().parents[2]

def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return bool(pid>0 and psutil.pid_exists(pid) and psutil.Process(pid).is_running())
    except Exception:
        return False

def _state(root: Path) -> dict[str, Any]:
    path=root/"data"/"job_server"/"server_state.json"
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value,dict) else {}
    except Exception:
        return {}

def ensure_server(root: Path|None=None) -> dict[str, Any]:
    root=Path(root or root_path()).resolve()
    state=_state(root)
    pid=int(state.get("pid") or 0)
    if _pid_alive(pid) and time.time()-float(state.get("heartbeat_at") or 0)<10:
        return {"running":True,"pid":pid,"reused":True}
    py=root/"venv"/"Scripts"/"python.exe"
    exe=str(py if py.is_file() else Path(sys.executable))
    flags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0)|getattr(subprocess,"CREATE_NO_WINDOW",0)
    proc=subprocess.Popen([exe,"-m","novelfinder.services.durable_job_server","--root",str(root)],cwd=str(root),
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags,close_fds=False)
    # venv/python launchers on Windows may spawn the real CPython child. Wait
    # briefly for the daemon heartbeat and report the actual owner PID.
    deadline=time.time()+3.0
    while time.time()<deadline:
        time.sleep(0.1)
        state=_state(root)
        actual_pid=int(state.get("pid") or 0)
        if actual_pid and _pid_alive(actual_pid) and time.time()-float(state.get("heartbeat_at") or 0)<10:
            return {"running":True,"pid":actual_pid,"launcher_pid":int(proc.pid),"reused":False}
        if proc.poll() is not None:
            break
    return {"running":True,"pid":int(proc.pid),"reused":False,"state_pending":True}

def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value,(str,int,float,bool)):
        return value
    if isinstance(value,Path):
        return str(value)
    if dataclasses.is_dataclass(value):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value,dict):
        return {str(k):_jsonable(v) for k,v in value.items()}
    if isinstance(value,(list,tuple,set)):
        return [_jsonable(v) for v in value]
    if value.__class__.__name__=="OpenRouterClient":
        return {"__openrouter_client__":True,"model":str(getattr(value,"model","openrouter/free")),"timeout":float(getattr(value,"timeout",60) or 60)}
    if value.__class__.__name__=="OllamaClient":
        return {"__ollama_client__":True,"model":str(getattr(value,"model","qwen3.5:2b")),"timeout":float(getattr(value,"timeout",60) or 60)}
    if value.__class__.__name__=="ResearchAIClient":
        return {
            "__research_ai_client__": True,
            "openrouter_requested": bool(getattr(value, "openrouter_api_key", "")),
            "openrouter_model": str(getattr(value, "openrouter_model", "openrouter/free") or "openrouter/free"),
            "timeout": float(getattr(value, "timeout", 60) or 60),
            "gemini_requested": bool(getattr(value, "gemini_api_key", "")),
            "gemini_model": str(getattr(value, "gemini_model", "auto") or "auto"),
            "use_gemini_fallback": bool(getattr(value, "use_gemini_fallback", False)),
            "allow_local_only": bool(getattr(value, "allow_local_only", False)),
            "ollama_enabled": bool(getattr(value, "ollama_enabled", False)),
            "ollama_base_url": str(getattr(value, "ollama_base_url", "") or ""),
            "ollama_model": str(getattr(value, "ollama_model", "") or ""),
            "prefer_local": bool(getattr(value, "prefer_local", True)),
            "use_omniroute_fallback": bool(getattr(value, "use_omniroute_fallback", True)),
            "omniroute_model": str(getattr(value, "omniroute_model", "auto") or "auto"),
            "omniroute_timeout": float(getattr(value, "omniroute_timeout", 12.0) or 12.0),
        }
    if hasattr(value,"to_dict") and callable(value.to_dict):
        try:return _jsonable(value.to_dict())
        except Exception:pass
    if hasattr(value,"__dict__"):
        data={k:v for k,v in vars(value).items() if not str(k).startswith("_")}
        if data:return _jsonable(data)
    return str(value)

def submit_dubbing(kwargs: dict[str, Any], *, dedupe_key: str="", full_cycle_run_id: str="",
                   supersedes_job_id: str="") -> str:
    full_cycle_run_id, supersedes_job_id = _lineage.normalize_declaration(
        full_cycle_run_id=full_cycle_run_id, supersedes_job_id=supersedes_job_id,
    )
    review_gate=kwargs.get("_translation_review_gate") if isinstance(kwargs,dict) else None
    if not isinstance(review_gate,dict):
        raise ValueError("DURABLE_DUBBING_REQUIRES_SEMANTIC_REVIEW_GATE")
    automatic=review_gate.get("automatic")
    if type(automatic) is not bool:
        raise ValueError("DURABLE_DUBBING_REVIEW_GATE_REQUIRES_EXPLICIT_MODE")
    from novelfinder.services.translation_semantic_review import require_current_translation_semantic_review
    try:
        require_current_translation_semantic_review(
            str(review_gate.get("json_path") or ""),
            expected_sha256=str(review_gate.get("translation_sha256") or ""),
            expected_target_language=str(kwargs.get("target_language") or ""),
            automatic=automatic,
        )
    except (OSError, ValueError) as exc:
        raise ValueError(f"DURABLE_DUBBING_BLOCKED_BY_SEMANTIC_REVIEW: {exc}") from exc
    root=root_path()
    # Autonomia: preflight dos departamentos antes de enfileirar. Corrige o
    # seguro sozinho; bloqueia só com a decisão exata que falta.
    from novelfinder.services.autonomy_dubbing import preflight_dublagem
    _preflight=preflight_dublagem(kwargs, root=root, garantir_servidor=ensure_server)
    if not _preflight.ok:
        raise ValueError("DURABLE_DUBBING_PREFLIGHT_BLOCKED: "+_preflight.resumo())
    from novelfinder.services.durable_job_server import submit
    clean={k:_jsonable(v) for k,v in kwargs.items() if k!="progress"}
    ctx=clean.get("result_context") if isinstance(clean.get("result_context"),dict) else {}
    output_dir=str(clean.get("output_dir") or "")
    inferred_video_id=Path(output_dir).parent.name if output_dir else ""
    meta={"video_id":str(ctx.get("video_id") or inferred_video_id),"target_language":str(clean.get("target_language") or "pt-BR"),"output_dir":output_dir,"autonomia_preflight":_preflight.como_dict()}
    if not dedupe_key:
        dedupe_key="|".join((meta["video_id"],meta["target_language"],meta["output_dir"]))
    if full_cycle_run_id is not None:
        meta["full_cycle_run_id"] = full_cycle_run_id
    return submit(root,kind="dubbing",payload={"version":"1","kwargs":clean,"meta":meta},
                  dedupe_key=dedupe_key,full_cycle_run_id=full_cycle_run_id,
                  supersedes_job_id=supersedes_job_id)

def submit_pipeline(kwargs: dict[str, Any], *, dedupe_key: str="") -> str:
    root=root_path(); ensure_server(root)
    from novelfinder.services.durable_job_server import submit
    raw=dict(kwargs)
    options=raw.get("options")
    if hasattr(options,"to_dict") and callable(options.to_dict):
        options_dict=dict(options.to_dict())
    elif dataclasses.is_dataclass(options):
        options_dict=dataclasses.asdict(options)
    else:
        options_dict=dict(options or {})
    secret_fields=("brave_api_key","tavily_api_key","jina_api_key","gemini_api_key")
    secret_requests={name:bool(options_dict.get(name)) for name in secret_fields}
    for name in secret_fields:
        options_dict[name]=""
    payload={
        "version":"1",
        "url":str(raw.get("url") or ""),
        "model":str(raw.get("model") or ""),
        "openrouter_requested":bool(raw.get("api_key")),
        "options":_jsonable(options_dict),
        "secret_requests":secret_requests,
    }
    if not dedupe_key:
        dedupe_key=str(payload["url"])
    return submit(root,kind="pipeline",payload=payload,dedupe_key=dedupe_key)

def latest_pipeline() -> dict[str, Any]:
    root=root_path()
    from novelfinder.services.durable_job_server import connect
    c=connect(root)
    try:
        row=c.execute("SELECT * FROM jobs WHERE kind='pipeline' ORDER BY created_at DESC LIMIT 1").fetchone()
        return dict(row) if row else {}
    finally:
        c.close()

def submit_translation(kwargs: dict[str, Any], *, dedupe_key: str="", full_cycle_run_id: str="",
                       supersedes_job_id: str="") -> str:
    full_cycle_run_id, supersedes_job_id = _lineage.normalize_declaration(
        full_cycle_run_id=full_cycle_run_id, supersedes_job_id=supersedes_job_id,
    )
    root=root_path(); ensure_server(root)
    from novelfinder.services.durable_job_server import submit
    clean={k:_jsonable(v) for k,v in kwargs.items() if k!="progress"}
    output_dir=str(clean.get("output_dir") or "")
    target=str(clean.get("target_language") or "")
    transcript=str(clean.get("transcript_path") or "")
    if not dedupe_key:
        dedupe_key="|".join((transcript,target,output_dir))
    payload={"version":"1","kwargs":clean}
    if full_cycle_run_id is not None:
        payload["full_cycle_run_id"]=full_cycle_run_id
    return submit(root,kind="translation",payload=payload,dedupe_key=dedupe_key,
                  full_cycle_run_id=full_cycle_run_id,supersedes_job_id=supersedes_job_id)

TRANSLATION_QUERY_REVISION = 1
_TRANSLATION_ACTIVE = ("queued", "running", "waiting_resource")


def _translation_status(*, active_only: bool, output_dir: str | Path, target_language: str,
                        transcript_path: str | Path) -> dict[str, Any]:
    """Read without schema changes. An older live job takes precedence over history."""
    from novelfinder.services.durable_job_server import paths
    db = paths(root_path())["db"]
    try:
        db.stat()
    except FileNotFoundError:
        return {}
    c = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)
    c.row_factory = sqlite3.Row
    try:
        rows = c.execute(
            "SELECT * FROM jobs WHERE kind='translation' AND state IN (?,?,?) "
            "ORDER BY created_at DESC, rowid DESC", _TRANSLATION_ACTIVE,
        ).fetchall()
        if not active_only:
            rows.extend(c.execute(
                "SELECT * FROM jobs WHERE kind='translation' AND state NOT IN (?,?,?) "
                "ORDER BY created_at DESC, rowid DESC LIMIT 20", _TRANSLATION_ACTIVE,
            ).fetchall())
    finally:
        c.close()
    uncertain = False
    for row in rows:
        if uncertain and row["state"] not in _TRANSLATION_ACTIVE:
            break
        if not (output_dir or target_language or transcript_path):
            return dict(row)
        try:
            payload = json.loads(Path(row["payload_path"]).read_text(encoding="utf-8-sig"))
            kwargs = payload["kwargs"]
            if not isinstance(kwargs, dict) or any(
                expected and not kwargs.get(key) for key, expected in (
                    ("target_language", target_language), ("output_dir", output_dir),
                    ("transcript_path", transcript_path),
                )
            ):
                raise ValueError("incomplete translation payload")
        except (OSError, ValueError, TypeError, KeyError):
            if row["state"] in _TRANSLATION_ACTIVE:
                uncertain = True
            continue
        if target_language and str(kwargs.get("target_language")) != str(target_language):
            continue
        if output_dir and os.path.normcase(str(kwargs["output_dir"])) != os.path.normcase(str(output_dir)):
            continue
        if transcript_path and os.path.normcase(str(kwargs["transcript_path"])) != os.path.normcase(str(transcript_path)):
            continue
        return dict(row)
    if uncertain:
        raise RuntimeError("Active translation could not be identified")
    return {}


def active_translation(*, output_dir: str | Path = "", target_language: str = "",
                       transcript_path: str | Path = "") -> dict[str, Any]:
    return _translation_status(active_only=True, output_dir=output_dir,
                               target_language=target_language, transcript_path=transcript_path)


def latest_translation(*, output_dir: str | Path = "", target_language: str = "",
                       transcript_path: str | Path = "") -> dict[str, Any]:
    return _translation_status(active_only=False, output_dir=output_dir,
                               target_language=target_language, transcript_path=transcript_path)

def active_multilingual(*, video_id: str="", output_dir: str|Path="") -> dict[str, Any]:
    root=root_path()
    from novelfinder.services.durable_job_server import connect
    c=connect(root)
    try:
        rows=c.execute(
            "SELECT * FROM jobs WHERE kind='multilingual' AND state IN ('queued','running') "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    finally:
        c.close()
    for row in rows:
        data=dict(row)
        try:
            payload=json.loads(Path(data["payload_path"]).read_text(encoding="utf-8"))
        except Exception:
            payload={}
        if video_id and str(payload.get("video_id") or "") != str(video_id):
            continue
        if output_dir and str(payload.get("output_dir") or "") != str(output_dir):
            continue
        return data
    return {}

def submit_sleep(seconds: float=4.0, steps: int=8, dedupe_key: str="test") -> str:
    root=root_path(); ensure_server(root)
    from novelfinder.services.durable_job_server import submit
    return submit(root,kind="sleep",payload={"seconds":seconds,"steps":steps},dedupe_key=dedupe_key)

def status(job_id: str) -> dict[str, Any]:
    from novelfinder.services.durable_job_server import snapshot
    return snapshot(root_path(),job_id)

def pause(job_id: str, reason: str = "Job pausado; checkpoints preservados.") -> dict[str, Any]:
    from novelfinder.services.durable_job_server import pause_job
    return pause_job(root_path(), job_id, reason=reason)

def resume(job_id: str) -> dict[str, Any]:
    root=root_path(); ensure_server(root)
    from novelfinder.services.durable_job_server import resume_job
    return resume_job(root,job_id)

def result(job_id: str) -> Any:
    row=status(job_id)
    state=str(row.get("state") or "")
    if state=="failed":
        raise RuntimeError(str(row.get("error") or "durable job failed"))
    if state!="complete":
        raise RuntimeError("DURABLE_JOB_NOT_COMPLETE")
    path=Path(str(row.get("result_path") or ""))
    data=json.loads(path.read_text(encoding="utf-8"))
    if str(row.get("kind") or "")=="pipeline":
        from novelfinder.models import PipelineArtifacts
        return PipelineArtifacts.from_dict(data)
    return data

def active_dubbing(*, output_dir: str|Path="", target_language: str="", video_id: str="") -> dict[str, Any]:
    """Return a live job first, then a matching paused job for manual resumption."""
    root=root_path()
    from novelfinder.services.durable_job_server import paths
    db_path=paths(root)["db"]
    if not db_path.is_file():
        return {}
    from novelfinder.core.db.connection import open_connection
    c=open_connection(db_path, readonly=True)
    try:
        active_rows=c.execute(
            "SELECT * FROM jobs WHERE kind='dubbing' AND state IN ('queued','running','waiting_resource') "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        paused_rows=c.execute(
            "SELECT * FROM jobs WHERE kind='dubbing' AND state='paused' ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
        rows=[*active_rows,*paused_rows]
    finally:c.close()
    for row in rows:
        data=dict(row)
        try: payload=json.loads(Path(data["payload_path"]).read_text(encoding="utf-8"))
        except Exception: payload={}
        meta=payload.get("meta") or {}
        if output_dir and str(meta.get("output_dir") or "")!=str(output_dir): continue
        if target_language and str(meta.get("target_language") or "")!=str(target_language): continue
        if video_id and str(meta.get("video_id") or "")!=str(video_id): continue
        return data
    return {}


def latest_dubbing(*, output_dir: str|Path="", target_language: str="",
                   video_id: str="") -> dict[str, Any]:
    """Latest dubbing job (any state) matching the filters; handle closed
    before returning so callers never retain a read-only SQLite handle."""
    root=root_path()
    from novelfinder.services.durable_job_server import paths
    db_path=paths(root)["db"]
    if not db_path.is_file():
        return {}
    c=sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.25)
    c.row_factory=sqlite3.Row
    try:
        rows=c.execute(
            "SELECT * FROM jobs WHERE kind='dubbing' ORDER BY created_at DESC, rowid DESC LIMIT 100"
        ).fetchall()
    finally:
        c.close()
    for row in rows:
        data=dict(row)
        try:
            payload=json.loads(Path(str(data.get("payload_path") or "")).read_text(encoding="utf-8-sig"))
        except Exception:
            payload={}
        meta=payload.get("meta") or {}
        kwargs=payload.get("kwargs") or {}
        row_output=str(meta.get("output_dir") or kwargs.get("output_dir") or payload.get("output_dir") or "")
        row_target=str(meta.get("target_language") or kwargs.get("target_language") or "")
        row_video=str(meta.get("video_id") or kwargs.get("video_id") or "")
        if output_dir and os.path.normcase(row_output)!=os.path.normcase(str(output_dir)):
            continue
        if target_language and row_target.casefold()!=str(target_language).casefold():
            continue
        if video_id and row_video!=str(video_id):
            continue
        return data
    return {}


def resume_dubbing(job_id: str, kwargs: dict[str, Any], *, full_cycle_run_id: str="",
                   resume_saved_configuration: bool=False) -> str:
    """Resume the SAME paused dubbing job; never resubmit or rewrite payload.

    Exact mode requires identical inputs. Saved-configuration mode restores
    the persisted configuration (voice/context may differ in the UI) but the
    selected translation review (path + sha256) must be identical, otherwise
    the resume is refused and the job stays paused. The daemon is not
    restarted here: the queued job is picked up by the resident server.
    """
    root=root_path()
    from novelfinder.services.durable_job_server import resume_job, snapshot
    row=snapshot(root, job_id)
    if not row:
        raise KeyError(f"JOB_NOT_FOUND:{job_id}")
    if str(row.get("kind") or "")!="dubbing":
        raise ValueError("DURABLE_RESUME_NOT_DUBBING_JOB")
    payload=json.loads(Path(str(row["payload_path"])).read_text(encoding="utf-8-sig"))
    saved=payload.get("kwargs") or {}
    meta=payload.get("meta") or {}
    saved_run=str(meta.get("full_cycle_run_id") or payload.get("full_cycle_run_id") or "")
    if full_cycle_run_id and saved_run and str(full_cycle_run_id)!=saved_run:
        raise ValueError("DURABLE_RESUME_FULL_CYCLE_RUN_CHANGED")
    supplied={k:_jsonable(v) for k,v in dict(kwargs or {}).items() if k!="progress"}
    if resume_saved_configuration:
        for key in ("output_dir", "target_language", "video_path"):
            if key in supplied and key in saved and str(supplied[key])!=str(saved[key]):
                raise ValueError("DURABLE_RESUME_INPUTS_CHANGED")
        saved_gate=saved.get("_translation_review_gate")
        supplied_gate=supplied.get("_translation_review_gate")
        if isinstance(saved_gate, dict) or isinstance(supplied_gate, dict):
            saved_gate=saved_gate if isinstance(saved_gate, dict) else {}
            supplied_gate=supplied_gate if isinstance(supplied_gate, dict) else {}
            if (os.path.normcase(str(supplied_gate.get("json_path") or ""))
                    !=os.path.normcase(str(saved_gate.get("json_path") or ""))
                    or str(supplied_gate.get("translation_sha256") or "")
                    !=str(saved_gate.get("translation_sha256") or "")):
                raise ValueError("DURABLE_RESUME_REVIEW_CHANGED")
    elif supplied!=saved:
        raise ValueError("DURABLE_RESUME_INPUTS_CHANGED")
    resume_job(root, job_id)
    return str(job_id)
