from __future__ import annotations
import argparse, hashlib, json, os, sqlite3, sys, time, traceback, threading
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_write_json

def _connect(root: Path) -> sqlite3.Connection:
    from novelfinder.services.durable_job_server import connect
    # The daemon created the schema before claiming this job; skipping WAL/DDL
    # keeps heartbeats and progress updates free of write-lock acquisition.
    return connect(root, init_schema=False)

def _control(root: Path, job_id: str, attempts: int = 5):
    """Read this job's control row, tolerating a briefly busy writer.

    A 1 s timeout during a large server checkpoint used to raise before
    dispatch and kill the worker; now it retries, then returns None so the
    worker exits cleanly instead of crashing.
    """
    db = root / "data" / "job_server" / "jobs.sqlite"
    delay = 0.1
    for attempt in range(1, max(1, int(attempts)) + 1):
        try:
            c = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
            try:
                c.row_factory = sqlite3.Row
                return c.execute(
                    "SELECT state,worker_pid,pause_requested_at,pause_reason FROM jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
            finally:
                c.close()
        except sqlite3.OperationalError as exc:
            if attempt >= attempts:
                print(f"durable_job_worker: controle indisponivel apos {attempt} tentativas: {exc}",
                      file=sys.stderr, flush=True)
                return None
            time.sleep(delay)
            delay = min(1.0, delay * 2)



def _heartbeat_loop(root: Path, job_id: str, stop: threading.Event,
                    failures: list[int], interval: float = 2.0) -> None:
    """Refresh heartbeat_at until stop is set.

    Failures are counted, never swallowed silently: the server pauses a worker
    whose heartbeat goes stale for 30 min, so a failing write must be visible.
    After 5 consecutive failures the wait grows to 5x (still far below the
    stale threshold).
    """
    while not stop.wait(interval * 5 if failures[0] >= 5 else interval):
        try:
            _update(root, job_id, heartbeat_at=time.time())
            failures[0] = 0
        except Exception as exc:
            failures[0] += 1
            if failures[0] == 1 or failures[0] % 30 == 0:
                print(f"durable_job_worker: heartbeat falhou ({failures[0]}x): "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _venv_parent(root: Path, job_id: str, pid: int) -> bool:
    if os.name != "nt" or not pid or pid != os.getppid():
        return False
    try:
        import psutil
        parent = psutil.Process(pid)
        argv = parent.cmdline()
        return (
            Path(parent.exe()).resolve() == (root / "venv" / "Scripts" / "python.exe").resolve()
            and len(argv) == 7
            and argv[1:4] == ["-m", "novelfinder.services.durable_job_worker", "--root"]
            and Path(argv[4]).resolve() == root.resolve()
            and argv[5:] == ["--job-id", job_id]
        )
    except Exception:
        return False


def _wait_for_dispatch(root: Path, job_id: str, timeout: float = 8.0) -> bool:
    """Wait for the daemon to commit its PID. Windows venv may launch a child."""
    deadline = time.monotonic() + timeout
    while True:
        row = _control(root, job_id)
        if not row or row["state"] not in ("running", "queued"):
            return False
        pid = int(row["worker_pid"] or 0)
        if row["state"] == "running" and pid:
            if pid == os.getpid():
                return True
            if not _venv_parent(root, job_id, pid):
                # Old daemon claimed the venv launcher PID; adopt only when
                # the launcher->child identity chain verifies exactly.
                from novelfinder.services import durable_job_control as _control_module
                try:
                    identity = _control_module.process_identity(os.getpid(), root, job_id)
                except Exception:
                    identity = None
                if not identity or _control_module.verified_dispatch_binding(
                    root, job_id, pid, identity,
                ) is None:
                    return False
                return True
            c = _connect(root)
            try:
                changed = c.execute(
                    "UPDATE jobs SET worker_pid=? WHERE job_id=? AND state='running' AND worker_pid=?",
                    (os.getpid(), job_id, pid),
                ).rowcount
                c.commit()
                return changed == 1
            finally:
                c.close()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


class _CheckpointPause(BaseException):
    """Unwind only at an explicit safe point, bypassing provider retries."""


def _requested(root: Path, job_id: str) -> bool:
    row = _control(root, job_id)
    return bool(row and row["state"] == "running" and row["worker_pid"] == os.getpid()
                and row["pause_requested_at"] is not None)


def _pause_at_boundary(root: Path, job_id: str) -> None:
    if _requested(root, job_id):
        raise _CheckpointPause()


def _ack_pause(root: Path, job_id: str, *, dubbing_reason: str = "") -> bool:
    """Keep a manual request even if low memory was detected concurrently."""
    reason = dubbing_reason[:1000]
    if reason == "Memoria livre abaixo de 5 GiB":
        reason = "Memoria livre abaixo do limite aprovado de 5 GiB"
    c = _connect(root)
    try:
        now = time.time()
        changed = c.execute(
            "UPDATE jobs SET state='paused',worker_pid=0,updated_at=?,heartbeat_at=?,"
            "pause_acknowledged_at=?,pause_requested_at=COALESCE(pause_requested_at,?),"
            "pause_reason=CASE WHEN pause_requested_at IS NULL THEN ? ELSE pause_reason END,"
            "message=?,finished_at=NULL,error='' WHERE job_id=? AND state='running' AND worker_pid=? "
            "AND (pause_requested_at IS NOT NULL OR (kind='dubbing' AND ?<>''))",
            (now, now, now, now, reason, "Pausa confirmada em ponto seguro. Progresso salvo preservado.",
             job_id, os.getpid(), reason),
        ).rowcount
        c.commit()
        return changed == 1
    finally:
        c.close()


def _update(root: Path, job_id: str, **fields: Any) -> bool:
    if not fields:
        return False
    fields["updated_at"] = time.time()
    keys = list(fields)
    sql = ("UPDATE jobs SET " + ",".join(f"{k}=?" for k in keys)
           + " WHERE job_id=? AND state='running' AND worker_pid=?")
    c = _connect(root)
    try:
        changed = c.execute(sql, [fields[k] for k in keys] + [job_id, os.getpid()]).rowcount
        c.commit()
        return changed == 1
    finally:
        c.close()

def _job(root: Path, job_id: str) -> dict[str, Any]:
    c=_connect(root)
    try:
        row=c.execute("SELECT * FROM jobs WHERE job_id=?",(job_id,)).fetchone()
        if not row: raise RuntimeError("JOB_NOT_FOUND")
        return dict(row)
    finally:
        c.close()

def _translation_resource_pause_reason(result: Any) -> str:
    if not isinstance(result, dict):
        return ""
    diagnostics = result.get("translation_diagnostics")
    if not isinstance(diagnostics, dict):
        return ""
    automatic = diagnostics.get("automatic_repair")
    judge = diagnostics.get("semantic_judge")
    resource_paused = bool(
        diagnostics.get("translation_resource_paused")
        or (isinstance(automatic, dict) and automatic.get("resource_paused"))
        or (isinstance(judge, dict) and judge.get("resource_paused"))
    )
    if not resource_paused:
        return ""
    return str(
        diagnostics.get("translation_resource_pause_reason")
        or (automatic.get("resource_pause_reason") if isinstance(automatic, dict) else "")
        or (judge.get("resource_pause_reason") if isinstance(judge, dict) else "")
        or "semantic_judge_resource_pause"
    )[:180]

def _wait_for_translation_resources(root: Path, job_id: str, reason: str = "") -> bool:
    # Claim the transition only while this worker still owns the running job.
    # The transaction serializes the check with a concurrent pause.
    c = _connect(root)
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row or row["state"] != "running" or int(row["worker_pid"] or 0) != os.getpid():
            return False
        if row["pause_requested_at"] is not None:
            return False
        now = time.time()
        # Entering a new wait from running starts a new interval. The elapsed
        # translation time since a previous pause is not time spent waiting.
        # Older servers still check this timestamp against a render deadline.
        started = now
        attempts = int(row["resource_wait_attempts"] or 0) + 1
        delay = min(300.0, 30.0 * (2 ** min(4, attempts - 1)))
        message = "Aguardando RAM e avaliador local. Checkpoint preservado."
        if reason == "semantic_judge_circuit_open":
            delay = max(60.0, delay)
            message = f"Aguardando o avaliador local após falhas consecutivas. Nova tentativa em {int(delay)} s."
        changed = c.execute(
            "UPDATE jobs SET state='waiting_resource',worker_pid=0,"
            "resource_wait_started_at=?,resource_wait_attempts=?,resource_retry_at=?,"
            "heartbeat_at=?,updated_at=?,message=?,error='' "
            "WHERE job_id=? AND state='running' AND worker_pid=? AND pause_requested_at IS NULL",
            (started, attempts, now + delay, now, now,
             message, job_id, os.getpid()),
        ).rowcount
        c.commit()
        return changed == 1
    finally:
        c.close()

def _restore_openrouter(spec: Any):
    if not isinstance(spec,dict) or not spec.get("__openrouter_client__"):
        return None
    try:
        from novelfinder.config import SETTINGS
        from novelfinder.services.openrouter import OpenRouterClient
        key=str(getattr(SETTINGS,"openrouter_api_key","") or "")
        if not key:
            return None
        return OpenRouterClient(api_key=key,model=str(spec.get("model") or "openrouter/free"),timeout=float(spec.get("timeout") or 60))
    except Exception:
        return None

def _restore_ollama(spec: Any):
    if not isinstance(spec,dict) or not spec.get("__ollama_client__"):
        return None
    try:
        from novelfinder.config import SETTINGS
        from novelfinder.services.ollama_ai import OllamaClient
        return OllamaClient(
            model=str(spec.get("model") or getattr(SETTINGS,"ollama_model","qwen3.5:2b")),
            timeout=float(spec.get("timeout") or getattr(SETTINGS,"openrouter_timeout",60) or 60),
            base_url=str(getattr(SETTINGS,"ollama_base_url","http://127.0.0.1:11434/api") or "http://127.0.0.1:11434/api"),
        )
    except Exception:
        return None

def _restore_research_ai(spec: Any):
    if not isinstance(spec,dict) or not spec.get("__research_ai_client__"):
        return None
    try:
        from novelfinder.config import SETTINGS
        from novelfinder.services.research_ai import ResearchAIClient
        return ResearchAIClient(
            openrouter_api_key=str(SETTINGS.openrouter_api_key or "") if spec.get("openrouter_requested") else "",
            openrouter_model=str(spec.get("openrouter_model") or SETTINGS.openrouter_model or "openrouter/free"),
            timeout=float(spec.get("timeout") or SETTINGS.openrouter_timeout or 60),
            gemini_api_key=str(SETTINGS.gemini_api_key or "") if spec.get("gemini_requested") else "",
            gemini_model=str(spec.get("gemini_model") or SETTINGS.gemini_model or "auto"),
            use_gemini_fallback=bool(spec.get("use_gemini_fallback")),
            allow_local_only=bool(spec.get("allow_local_only")),
            ollama_enabled=bool(spec.get("ollama_enabled")),
            ollama_base_url=str(spec.get("ollama_base_url") or SETTINGS.ollama_base_url),
            ollama_model=str(spec.get("ollama_model") or SETTINGS.ollama_model),
            prefer_local=bool(spec.get("prefer_local",True)),
            use_omniroute_fallback=bool(spec.get("use_omniroute_fallback",True)),
            omniroute_model=str(spec.get("omniroute_model") or "auto"),
            omniroute_timeout=float(spec.get("omniroute_timeout") or 12.0),
        )
    except Exception:
        return None

def _restore_semantic_fit_client(spec: Any):
    """Research AI first, then direct Ollama, then direct OpenRouter; no silent default."""
    if not isinstance(spec,dict):
        return None
    client=_restore_research_ai(spec)
    if client is not None:
        return client
    client=_restore_ollama(spec)
    if client is not None:
        return client
    return _restore_openrouter(spec)

def _run_pipeline(root: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    from novelfinder.config import SETTINGS
    from novelfinder.models import PipelineOptions
    from novelfinder.pipeline import run_pipeline
    options_dict=dict(payload.get("options") or {})
    requests=dict(payload.get("secret_requests") or {})
    if requests.get("brave_api_key"):
        options_dict["brave_api_key"]=str(SETTINGS.brave_api_key or "")
    if requests.get("tavily_api_key"):
        options_dict["tavily_api_key"]=str(SETTINGS.tavily_api_key or "")
    if requests.get("jina_api_key"):
        options_dict["jina_api_key"]=str(SETTINGS.jina_api_key or "")
    if requests.get("gemini_api_key"):
        options_dict["gemini_api_key"]=str(SETTINGS.gemini_api_key or "")
    options=PipelineOptions.from_dict(options_dict)
    last=[0.0]
    def progress(message: str, value: float) -> None:
        now=time.time()
        if now-last[0] < 0.35 and float(value) < 0.999:
            return
        last[0]=now
        _update(root,job_id,message=str(message)[:1000],progress=max(0.0,min(1.0,float(value))),heartbeat_at=now)
    progress.on_boundary = lambda: _pause_at_boundary(root, job_id)
    result=run_pipeline(
        url=str(payload.get("url") or ""),
        api_key=str(SETTINGS.openrouter_api_key or "") if payload.get("openrouter_requested") else "",
        model=str(payload.get("model") or SETTINGS.openrouter_model or "openrouter/free"),
        options=options,
        progress=progress,
    )
    artifact_data = result.to_dict() if hasattr(result, "to_dict") else result
    # The browser may have closed before the durable job finishes. Keep the
    # project discoverable independently of Streamlit session state.
    from novelfinder.services.durable_pipeline_history import persist_durable_pipeline_history
    try:
        persist_durable_pipeline_history(artifact_data)
    except (OSError, ValueError, sqlite3.Error) as exc:
        # Successful analysis must remain recoverable even if the separate
        # UI-history index is temporarily unavailable.
        _update(root, job_id, message=f"Análise salva; índice do histórico pendente: {type(exc).__name__}")
    return artifact_data

def _run_multilingual(root: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    from novelfinder.config import SETTINGS
    from novelfinder.services.automatic_multilingual import prepare_automatic_multilingual_cycle
    from novelfinder.services.artifact_recovery import recover_dubbing_artifacts, recover_translation_artifacts
    from novelfinder.services.global_media import recover_language_media_from_disk
    from novelfinder.services.research_ai import ResearchAIClient
    from novelfinder.services.review_queue import ReviewQueueStore

    video_id=str(payload.get("video_id") or "")
    transcript_path=Path(str(payload.get("transcript_path") or ""))
    video_path=Path(str(payload.get("video_path") or ""))
    output_dir=Path(str(payload.get("output_dir") or ""))
    media_root=Path(str(payload.get("media_root") or output_dir.parent))
    result_path=Path(str(payload.get("result_path") or ""))
    scene_path=Path(str(payload.get("scene_analysis_path") or ""))
    result={}
    if result_path.is_file():
        try:
            loaded=json.loads(result_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded,dict): result=loaded
        except Exception:
            result={}

    allow_external=payload.get("allow_external_services") is True
    allow_azure_translator_f0 = payload.get("allow_azure_translator_f0") is True
    allow_free_online_translation = bool(allow_external and payload.get("allow_free_online_translation", True) is not False)
    if not allow_external:
        from novelfinder.services import local_only_network_guard
        local_only_network_guard.install_local_only_guard(root, job_id)
        os.environ["HF_HUB_OFFLINE"]="1"
        os.environ["TRANSFORMERS_OFFLINE"]="1"
        os.environ["TOKENIZERS_PARALLELISM"]="false"
    ollama_enabled=bool(getattr(SETTINGS,"ollama_enabled",False))
    if not ollama_enabled:
        try:
            from novelfinder.services.ollama_ai import ollama_status
            ollama_enabled=bool(ollama_status(
                base_url=str(getattr(SETTINGS,"ollama_base_url","") or ""),
                model=str(getattr(SETTINGS,"ollama_model","") or ""),
                timeout=2.0,
            ).get("available"))
        except Exception:
            ollama_enabled=False
    client=ResearchAIClient(
        openrouter_api_key=str(getattr(SETTINGS,"openrouter_api_key","") or "") if allow_external else "",
        openrouter_model=str(getattr(SETTINGS,"openrouter_model","openrouter/free") or "openrouter/free"),
        timeout=float(getattr(SETTINGS,"openrouter_timeout",60) or 60),
        gemini_api_key=str(getattr(SETTINGS,"gemini_api_key","") or "") if allow_external else "",
        gemini_model=str(getattr(SETTINGS,"gemini_model","auto") or "auto"),
        use_gemini_fallback=bool(allow_external and getattr(SETTINGS,"gemini_api_key","")),
        ollama_enabled=ollama_enabled,
        ollama_base_url=str(getattr(SETTINGS,"ollama_base_url","") or ""),
        ollama_model=str(getattr(SETTINGS,"ollama_model","") or ""),
        prefer_local=True,
        allow_local_only=not allow_external,
    )

    existing={}
    pt_translation=recover_translation_artifacts(
        output_dir=media_root, transcript_path=transcript_path,
        source_language="auto", target_language="pt-BR",
    )
    pt_dubbing={}
    if pt_translation:
        pt_dubbing=recover_dubbing_artifacts(
            output_dir=media_root, video_path=video_path,
            target_language="pt-BR", translation_artifacts=pt_translation,
        )
    existing["pt-BR"]={"translation":pt_translation or {},"dubbing":pt_dubbing or {}}
    for language in ("en-US","zh-CN"):
        lang_dir=output_dir / language.replace("-","_")
        existing[language]=recover_language_media_from_disk(
            output_dir=lang_dir, video_path=video_path,
            target_language=language, transcript_path=transcript_path,
        ) or {}

    evolutionary_path=Path(str(getattr(SETTINGS,"evolutionary_memory_path","") or ""))
    if not bool(getattr(SETTINGS,"evolutionary_memory_enabled",False)):
        evolutionary_path=Path("")

    last=[0.0]
    def progress(message: str, value: float) -> None:
        now=time.time()
        if now-last[0] < 0.35 and float(value) < 0.999:
            return
        last[0]=now
        _update(root,job_id,message=str(message)[:1000],progress=max(0.0,min(1.0,float(value))),heartbeat_at=now)
    progress.on_boundary = lambda: _pause_at_boundary(root, job_id)

    requested_languages = payload.get("languages")
    if requested_languages is not None:
        from novelfinder.services.global_media import (
            SUPPORTED_LANGUAGES,
            load_multilingual_report,
            prepare_multilingual_media,
        )

        if not isinstance(requested_languages, list) or not requested_languages:
            raise ValueError("MULTILINGUAL_LANGUAGES_MUST_BE_A_NONEMPTY_LIST")
        languages = list(dict.fromkeys(str(language) for language in requested_languages))
        unsupported = [language for language in languages if language not in SUPPORTED_LANGUAGES]
        if unsupported:
            raise ValueError(f"UNSUPPORTED_MULTILINGUAL_LANGUAGES:{','.join(unsupported)}")

        previous = load_multilingual_report(output_dir)
        previous_languages = previous.get("languages") or {}
        selected_existing = {}
        for language in languages:
            saved = previous_languages.get(language) or {}
            recovered = existing.get(language) or {}
            selected_existing[language] = {
                "translation": saved.get("translation") or recovered.get("translation") or {},
                "dubbing": saved.get("dubbing") or recovered.get("dubbing") or {},
            }
        return prepare_multilingual_media(
            languages=languages,
            transcript_path=transcript_path,
            video_path=video_path,
            output_dir=output_dir,
            result=result,
            scene_analysis_path=scene_path if scene_path.is_file() else None,
            evolutionary_memory_path=evolutionary_path if str(evolutionary_path) and evolutionary_path.is_file() else None,
            client=client,
            progress=progress,
            existing_media=selected_existing,
            allow_external_translation=allow_external,
            allow_free_online_translation=allow_free_online_translation,
            allow_azure_translator_f0=allow_azure_translator_f0,
        )

    review_store=ReviewQueueStore(Path(getattr(SETTINGS,"data_dir",root/"data")) / "learning" / "user_review_queue.sqlite")
    return prepare_automatic_multilingual_cycle(
        video_id=video_id,
        transcript_path=transcript_path,
        video_path=video_path,
        output_dir=output_dir,
        result=result,
        scene_analysis_path=scene_path if scene_path.is_file() else None,
        evolutionary_memory_path=evolutionary_path if str(evolutionary_path) and evolutionary_path.is_file() else None,
        client=client,
        progress=progress,
        existing_media=existing,
        review_store=review_store,
        allow_external_services=allow_external,
        allow_free_online_translation=allow_free_online_translation,
        allow_azure_translator_f0=allow_azure_translator_f0,
    )

def _bind_local_translation_model_environment(kwargs: dict[str, Any]) -> None:
    """Pin a local-only translation job (primary, fallback and judge) to its selected model.

    Only an offline/local-only job is bound; an explicit environment model wins.
    """
    if kwargs.get("allow_external_services") is not False or kwargs.get("allow_free_online_translation") is not False:
        return
    client=kwargs.get("client")
    client=client if isinstance(client,dict) else {}
    model=str(os.environ.get("NOVELFINDER_OLLAMA_TRANSLATION_MODEL") or client.get("ollama_model") or "").strip()
    if not model:
        return
    os.environ.setdefault("NOVELFINDER_OLLAMA_TRANSLATION_MODEL",model)
    os.environ.setdefault("NOVELFINDER_OLLAMA_TRANSLATION_FALLBACK_MODEL",model)

def _run_translation(root: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    from novelfinder.services.translation_api import save_translation_artifacts_compat
    kwargs=dict(payload.get("kwargs") or {})
    kwargs.setdefault("allow_free_online_translation", True)
    kwargs["allow_azure_translator_f0"] = kwargs.get("allow_azure_translator_f0") is True
    _bind_local_translation_model_environment(kwargs)
    if kwargs.get("allow_external_services") is False and kwargs.get("allow_free_online_translation") is False:
        from novelfinder.services import local_only_network_guard
        local_only_network_guard.install_local_only_guard(root, job_id)
        os.environ["HF_HUB_OFFLINE"]="1"
        os.environ["TRANSFORMERS_OFFLINE"]="1"
        os.environ["TOKENIZERS_PARALLELISM"]="false"
    for name in ("transcript_path", "output_dir", "scene_analysis_path", "evolutionary_memory_path", "media_path"):
        value=kwargs.get(name)
        if value not in (None, ""):
            kwargs[name]=Path(str(value))
    legacy_paths=kwargs.get("legacy_translation_paths")
    if isinstance(legacy_paths,(list,tuple)):
        kwargs["legacy_translation_paths"]=[Path(str(value)) for value in legacy_paths if value not in (None, "")]
    kwargs["client"]=_restore_research_ai(kwargs.get("client"))
    last=[0.0]
    def progress(message: str, value: float) -> None:
        now=time.time()
        if now-last[0] < 0.35 and float(value) < 0.999:
            return
        last[0]=now
        _update(root,job_id,message=str(message)[:1000],progress=max(0.0,min(0.99,float(value))),heartbeat_at=now)
    progress.pause_pending = lambda: _requested(root, job_id)
    progress.on_boundary = lambda: _pause_at_boundary(root, job_id)
    kwargs["progress"]=progress
    return save_translation_artifacts_compat(**kwargs)

def _run_dubbing(
    root: Path, job_id: str, payload: dict[str, Any], execution_policy: str = "",
) -> dict[str, Any]:
    from novelfinder.services.dubbing_api import create_dubbed_video_compat
    from novelfinder.services.artifact_recovery import save_dubbing_artifacts

    policy = str(execution_policy or "").strip().casefold()
    if policy not in {"", "local_tts_only"}:
        raise ValueError(f"UNSUPPORTED_DUBBING_EXECUTION_POLICY:{policy}")
    local_only = policy == "local_tts_only"
    kwargs = dict(payload.get("kwargs") or {})
    review_gate = kwargs.get("_translation_review_gate")
    if not isinstance(review_gate, dict):
        raise RuntimeError("DURABLE_DUBBING_REQUIRES_SEMANTIC_REVIEW_GATE")
    if local_only:
        kwargs["_local_tts_only"] = True
        kwargs["automatic_voice_fallback"] = False
        kwargs["distributed_fit_enabled"] = False
        kwargs["cast_client"] = None
        kwargs["semantic_fit_client"] = None
        kwargs["use_ai_cast"] = False
    else:
        # The policy lives on the durable job; a payload key never reaches the dispatch.
        if kwargs.pop("_local_tts_only", None):
            raise ValueError("LOCAL_TTS_POLICY_MUST_BE_PERSISTED_ON_DURABLE_JOB")
        kwargs["cast_client"] = _restore_ollama(kwargs.get("cast_client")) or _restore_openrouter(kwargs.get("cast_client"))
        kwargs["semantic_fit_client"] = _restore_semantic_fit_client(kwargs.get("semantic_fit_client"))

    last_write = [0.0]
    def progress(message: str, value: float) -> None:
        now = time.time()
        if now - last_write[0] < 0.35 and float(value) < 0.999:
            return
        last_write[0] = now
        _update(root, job_id, message=str(message)[:1000],
                progress=max(0.0, min(1.0, float(value))), heartbeat_at=now)

    pause_cache = {"checked_at": 0.0, "reason": ""}
    def pause_requested() -> str:
        now = time.monotonic()
        if now - pause_cache["checked_at"] < 0.5:
            return str(pause_cache["reason"])
        reason = ""
        db_path = root / "data" / "job_server" / "jobs.sqlite"
        try:
            connection = sqlite3.connect(
                f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.0,
            )
            connection.row_factory = sqlite3.Row
            try:
                current = connection.execute(
                    "SELECT state,worker_pid,pause_requested_at,pause_reason FROM jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
            finally:
                connection.close()
            if current is None:
                reason = "pause_control_job_missing"
            elif current["state"] != "running" or current["worker_pid"] != os.getpid():
                reason = str(current["pause_reason"] or "job_state_changed")
            elif current["pause_requested_at"] is not None:
                reason = str(current["pause_reason"] or "pause_requested")
        except Exception:
            reason = "pause_control_unavailable"
        if not reason and local_only:
            from novelfinder.services.dubbing_memory_policy import (
                MIN_FREE_MEMORY_GIB, available_memory_gib,
            )
            free = available_memory_gib()
            if free is None or free < MIN_FREE_MEMORY_GIB:
                reason = (
                    "Memoria livre abaixo do limite aprovado de "
                    f"{MIN_FREE_MEMORY_GIB:g} GiB"
                    if free is not None else "Memoria livre indisponivel; pausa segura solicitada"
                )
                # Report the reason to the renderer. The acknowledgement persists
                # the request atomically without overwriting manual control.
        pause_cache["checked_at"] = now
        pause_cache["reason"] = reason
        return reason

    kwargs["_pause_requested"] = pause_requested
    if pause_requested():
        from novelfinder.services.dubbing import DubbingPaused
        raise DubbingPaused(pause_requested())

    kwargs["progress"] = progress
    result = create_dubbed_video_compat(**kwargs)
    meta = dict(payload.get("meta") or {})
    output_dir = Path(str(kwargs.get("output_dir") or meta.get("output_dir") or ""))
    video_id = str(meta.get("video_id") or (kwargs.get("result_context") or {}).get("video_id") or "")
    target_language = str(kwargs.get("target_language") or meta.get("target_language") or "pt-BR")
    if output_dir and video_id:
        try:
            manifest = save_dubbing_artifacts(
                output_dir=output_dir, video_id=video_id, target_language=target_language,
                artifacts=result,
            )
            result["manifest_path"] = str(manifest)
        except Exception as exc:
            result["manifest_write_error"] = f"{type(exc).__name__}: {exc}"[:500]
    return result

def _run_sleep(root: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    seconds=max(0.1,float(payload.get("seconds") or 1))
    steps=max(1,int(payload.get("steps") or 5))
    for i in range(steps):
        _pause_at_boundary(root, job_id)
        time.sleep(seconds/steps)
        _update(root,job_id,message=f"teste persistente {i+1}/{steps}",progress=(i+1)/steps,heartbeat_at=time.time())
    return {"ok":True,"seconds":seconds,"pid":os.getpid()}

_SEMANTIC_JUDGE_CHUNK_ROWS = 8
_SEMANTIC_JUDGE_CONTINUATION_DELAY_SECONDS = 30.0


def _sha256_path(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def _pending_semantic_judge_rows(document: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    segments = document.get("segments") if isinstance(document, dict) else None
    for segment in segments or []:
        if not isinstance(segment, dict) or str(segment.get("semantic_judge_status") or "") != "pending":
            continue
        try:
            identifier = int(segment.get("id"))
        except (TypeError, ValueError):
            continue
        candidate = str(segment.get("translated_text") or "")
        rows.append({
            "id": identifier,
            "source": str(segment.get("text") or ""),
            "candidate": candidate,
            "draft_sha256": hashlib.sha256(candidate.encode("utf-8")).hexdigest(),
            "target_language": str(segment.get("target_language") or ""),
        })
    return rows


def _durable_semantic_judge_payload(root: Path, artifacts: dict[str, Any]) -> dict[str, Any] | None:
    """Advisory-only payload; None when there is nothing safe to judge.

    The canonical file must still match the enqueue-time fingerprints: a
    review of another translation can never be applied to this one.
    """
    artifacts = dict(artifacts or {})
    raw_path = str(artifacts.get("canonical_json_path") or "")
    if not raw_path:
        return None
    canonical_path = Path(raw_path)
    digest = _sha256_path(canonical_path)
    if not digest:
        return None
    try:
        document = json.loads(canonical_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(document, dict):
        return None
    source_fingerprint = str(
        artifacts.get("source_transcript_fingerprint") or document.get("source_transcript_fingerprint") or ""
    )
    content_fingerprint = str(
        artifacts.get("translation_content_fingerprint") or document.get("translation_content_fingerprint") or ""
    )
    for key, value in (
        ("source_transcript_fingerprint", source_fingerprint),
        ("translation_content_fingerprint", content_fingerprint),
    ):
        stored = str(document.get(key) or "")
        if stored and value and stored != value:
            return None
    rows = _pending_semantic_judge_rows(document)
    if not rows:
        return None
    canonical_resolved = canonical_path.resolve()
    fingerprint = hashlib.sha256(json.dumps({
        "canonical_json_sha256": digest,
        "source_transcript_fingerprint": source_fingerprint,
        "translation_content_fingerprint": content_fingerprint,
        "rows": [[row["id"], row["draft_sha256"]] for row in rows],
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {
        "fingerprint": fingerprint,
        "source_fingerprint": source_fingerprint,
        "translation_content_fingerprint": content_fingerprint,
        "canonical_json_sha256": digest,
        "canonical_json_path": str(canonical_resolved),
        "cache_path": str(canonical_resolved.with_name(canonical_resolved.stem + ".semantic_judge_cache.json")),
        "rows": rows,
        "source_language": str(artifacts.get("source_language") or document.get("source_language") or ""),
        "target_language": str(artifacts.get("target_language") or document.get("target_language") or ""),
        "chunk_rows": _SEMANTIC_JUDGE_CHUNK_ROWS,
    }


def _run_semantic_judge(root: Path, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Record advisory reviews in bounded chunks; never block translation."""
    from novelfinder.services import translation_auto_judge as auto_judge

    canonical_path = Path(str(payload.get("canonical_json_path") or ""))
    expected_sha = str(payload.get("canonical_json_sha256") or "")

    def stale() -> dict[str, Any]:
        try:
            _update(root, job_id, message="semantic_judge stale: translation identity changed")
        except Exception:
            pass  # Advisory bookkeeping must never turn a stale review into a failure.
        return {"status": "stale", "reason": "translation_identity_changed", "can_block_translation": False}

    if not expected_sha or _sha256_path(canonical_path) != expected_sha:
        return stale()
    rows = [dict(row) for row in payload.get("rows") or [] if isinstance(row, dict) and "id" in row]
    fingerprint = str(payload.get("fingerprint") or "")
    if not rows:
        return {"status": "empty", "can_block_translation": False, "recorded_count": 0,
                "pending_count": 0, "continuation_job_id": ""}
    chunk_size = max(1, int(payload.get("chunk_rows") or _SEMANTIC_JUDGE_CHUNK_ROWS))
    chunk = rows[:chunk_size]

    def progress(done: int, total: int) -> None:
        try:
            _update(root, job_id, progress=min(0.95, float(done) / max(1, int(total))),
                    message=f"semantic_judge {done}/{total} (consultivo)")
        except Exception:
            pass

    model = (os.environ.get("NOVELFINDER_TRANSLATION_JUDGE_MODEL")
             or os.environ.get("NOVELFINDER_OLLAMA_TRANSLATION_MODEL") or None)
    base_url = os.environ.get("NOVELFINDER_OLLAMA_URL") or None
    reviews, diagnostics = auto_judge.judge_candidates(
        chunk, model=model, base_url=base_url,
        timeout=auto_judge.judge_timeout_seconds(None), progress_callback=progress,
    )
    if _sha256_path(canonical_path) != expected_sha:
        # The model answered, but about a translation that no longer exists.
        return stale()
    cache_path = Path(str(payload.get("cache_path") or ""))
    cache: dict[str, Any] = {"fingerprint": fingerprint, "reviews": {}, "semantic_judge_runs": []}
    if cache_path.is_file():
        try:
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = None
        if isinstance(stored, dict) and str(stored.get("fingerprint") or "") == fingerprint:
            cache = {
                "fingerprint": fingerprint,
                "reviews": dict(stored.get("reviews") or {}),
                "semantic_judge_runs": list(stored.get("semantic_judge_runs") or []),
            }
    by_id = {int(row["id"]): row for row in chunk if str(row.get("id")).lstrip("-").isdigit()}
    recorded: set[int] = set()
    for key, review in (reviews or {}).items():
        try:
            identifier = int(key)
        except (TypeError, ValueError):
            continue
        row = by_id.get(identifier)
        if row is None or not isinstance(review, dict):
            continue
        advisory = dict(review)
        advisory["advisory_only"] = True
        cache["reviews"][str(identifier)] = {"draft_sha256": row.get("draft_sha256"), "review": advisory}
        recorded.add(identifier)
    remaining = [row for row in rows if int(row["id"]) not in recorded]
    safe_diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    cache["semantic_judge_runs"].append({
        "fingerprint": fingerprint,
        "recorded_count": len(recorded),
        "pending_count": len(remaining),
        "can_block_translation": False,
        "diagnostics": safe_diagnostics,
        "recorded_at": time.time(),
    })
    if recorded and cache_path.parent.is_dir():
        atomic_write_json(cache_path, cache, indent=2)
    continuation_job_id = ""
    if remaining and fingerprint:
        from novelfinder.services.durable_job_server import submit
        continuation_job_id = submit(
            root, kind="semantic_judge",
            payload={**payload, "rows": remaining},
            dedupe_key=f"semantic_judge:{fingerprint}",
            not_before_at=time.time() + _SEMANTIC_JUDGE_CONTINUATION_DELAY_SECONDS,
        )
    return {
        "status": "partial_advisory_chunk" if remaining else "advisory_recorded",
        "can_block_translation": False,
        "recorded_count": len(recorded),
        "pending_count": len(remaining),
        "continuation_job_id": continuation_job_id,
        "diagnostics": safe_diagnostics,
    }



def main() -> int:
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",required=True)
    ap.add_argument("--job-id",required=True)
    args=ap.parse_args()
    root=Path(args.root).resolve(); job_id=str(args.job_id)
    os.environ["NOVELFINDER_ROOT"] = str(root)
    # Deterministic project Python environment. A stale Chocolatey python shim
    # on the host must never be selected by uv/subprocesses used by TTS tools.
    venv_scripts = root / "venv" / "Scripts"
    venv_python = venv_scripts / "python.exe"
    current_path = str(os.environ.get("PATH") or "")
    path_parts = [part for part in current_path.split(os.pathsep) if part]
    broken_choco = str(Path(r"C:\ProgramData\chocolatey\bin")).casefold()
    clean_parts = [part for part in path_parts if str(Path(part)).casefold() != broken_choco]
    os.environ["PATH"] = os.pathsep.join([str(venv_scripts), *clean_parts])
    os.environ["VIRTUAL_ENV"] = str(root / "venv")
    if venv_python.is_file():
        os.environ["UV_PYTHON"] = str(venv_python)
        os.environ["PYTHON"] = str(venv_python)
    # Heavy media/AI workers may consume all logical CPUs. Keep full compute
    # availability but yield scheduling priority to Streamlit/browser/guardian.
    try:
        import psutil
        proc = psutil.Process()
        if os.name == "nt":
            proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            proc.nice(5)
    except Exception:
        pass
    if not _wait_for_dispatch(root, job_id):
        return 0
    row=_job(root,job_id)
    if str(row.get("state") or "").casefold() != "running":
        return 0
    kind=str(row["kind"])
    payload=json.loads(Path(row["payload_path"]).read_text(encoding="utf-8"))
    if not _update(root, job_id, heartbeat_at=time.time(), message="Worker persistente executando."):
        return 0
    heartbeat_stop=threading.Event()
    heartbeat_failures=[0]
    heartbeat_thread=threading.Thread(
        target=_heartbeat_loop, args=(root, job_id, heartbeat_stop, heartbeat_failures),
        name="NovelFinderJobHeartbeat", daemon=True,
    )
    heartbeat_thread.start()
    try:
        _pause_at_boundary(root, job_id)
        if kind=="dubbing":
            result=_run_dubbing(root,job_id,payload,str(row.get("execution_policy") or ""))
        elif kind=="pipeline":
            result=_run_pipeline(root,job_id,payload)
        elif kind=="semantic_judge":
            result=_run_semantic_judge(root,job_id,payload)
        elif kind=="translation":
            if int(row.get("resource_wait_attempts") or 0) > 0 or (
                row.get("started_at") is not None and float(row.get("progress") or 0) > 0
            ):
                # Retry this same request from its checkpoint, even if the first
                # run was explicitly started from scratch. Keep its payload intact.
                payload = {**payload, "kwargs": {**(payload.get("kwargs") or {}), "resume": True}}
            from novelfinder.services.autonomous_accept_reject import (
                run_with_decisions, validate_job_result, persist_job_decision,
            )
            # Translation has durable per-segment checkpoints. Re-execute only
            # when the decision engine recognizes a transient exception; a
            # locked output file gets longer waits and a third attempt.
            translation_resource_reason = [""]
            def run_translation_once() -> dict[str, Any]:
                value = _run_translation(root,job_id,payload)
                translation_resource_reason[0] = _translation_resource_pause_reason(value)
                return value
            try:
                result=run_with_decisions(
                    stage="translation",
                    operation=run_translation_once,
                    validator=lambda value: (
                        False if _translation_resource_pause_reason(value)
                        else validate_job_result(value,stage="translation")
                    ),
                    max_attempts=3,
                    report=lambda verdict: (
                        None if translation_resource_reason[0]
                        else persist_job_decision(root,job_id,verdict)
                    ),
                )
            except Exception as exc:
                from novelfinder.services.autonomous_accept_reject import DecisionRejected
                if isinstance(exc, DecisionRejected) and translation_resource_reason[0]:
                    heartbeat_stop.set()
                    heartbeat_thread.join(timeout=3.0)
                    if not _wait_for_translation_resources(root, job_id, translation_resource_reason[0]):
                        _ack_pause(root, job_id)
                    # A failed ownership check means another control action won.
                    # Never overwrite that state with a failure from this worker.
                    return 0
                raise
        elif kind=="multilingual":
            result=_run_multilingual(root,job_id,payload)
        elif kind=="sleep":
            result=_run_sleep(root,job_id,payload)
        else:
            raise RuntimeError(f"UNSUPPORTED_DURABLE_JOB:{kind}")
        from novelfinder.services.autonomous_accept_reject import (
            run_with_decisions, validate_job_result, validate_worker_artifacts, persist_job_decision,
        )
        # Existing worker already ran the operation. Validate its technical
        # outcome before setting "complete"; never replay side-effecting jobs.
        if kind != "translation":
            result = run_with_decisions(
                stage=kind, operation=lambda: result,
                validator=lambda value: validate_worker_artifacts(value, stage=kind),
                max_attempts=1,
                report=lambda decision: persist_job_decision(root, job_id, decision),
            )
        result_path=Path(row["result_path"]); result_path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_json(result_path, result, indent=2, attempts=8, delay_seconds=0.12)
        _update(root,job_id,state="complete",progress=1.0,message="Job concluído no servidor.",worker_pid=0,heartbeat_at=time.time(),finished_at=time.time(),error="")
        heartbeat_stop.set()
        return 0
    except _CheckpointPause:
        heartbeat_stop.set()
        _ack_pause(root, job_id)
        return 0
    except BaseException as exc:
        from novelfinder.services.dubbing import DubbingPaused
        if kind == "dubbing" and isinstance(exc, DubbingPaused):
            _ack_pause(root, job_id, dubbing_reason=str(exc) or "pause_requested")
            heartbeat_stop.set()
            return 0
        # Contended destinations are not defective dubbing jobs. Preserve the
        # checkpoint and let the daemon retry after the prior renderer exits.
        from novelfinder.services.render_ownership import RenderOwnerBusy
        if kind == "dubbing" and isinstance(exc, RenderOwnerBusy):
            c = _connect(root)
            try:
                now = time.time()
                previous = c.execute(
                    "SELECT resource_wait_started_at,resource_wait_attempts FROM jobs WHERE job_id=?",
                    (job_id,),
                ).fetchone()
                started = float(previous["resource_wait_started_at"] or now)
                attempts = int(previous["resource_wait_attempts"] or 0) + 1
                from novelfinder.services.durable_job_server import MAX_RENDER_RESOURCE_WAIT_SECONDS
                if now - started < MAX_RENDER_RESOURCE_WAIT_SECONDS:
                    changed = c.execute(
                        "UPDATE jobs SET state='waiting_resource',worker_pid=0,"
                        "resource_wait_started_at=?,resource_wait_attempts=?,resource_retry_at=?,"
                        "heartbeat_at=?,updated_at=?,message=?,error='' WHERE job_id=? "
                        "AND state='running' AND worker_pid=? AND pause_requested_at IS NULL",
                        (started,attempts,now+min(60.0,2.0*attempts),now,now,
                         "Render anterior ativo; aguardando recurso sem duplicar MP4.",job_id,os.getpid()),
                    ).rowcount
                    c.commit()
                    if not changed:
                        _ack_pause(root, job_id)
                    heartbeat_stop.set()
                    return 0
            finally:
                c.close()
        # Every failed durable worker receives a rejected technical decision
        # with a bounded recovery plan, even when the operation raises.
        try:
            from novelfinder.services.autonomous_accept_reject import (
                decision_for, persist_job_decision, DecisionRejected,
            )
            if not isinstance(exc, DecisionRejected):
                persist_job_decision(
                    root, job_id, decision_for(
                        str(row["kind"]), passed=False,
                        reason=f"{type(exc).__name__}: {exc}", max_attempts=2,
                    ),
                )
        except Exception:
            pass  # Never hide the original worker exception.
        err=f"{type(exc).__name__}: {exc}"
        log=(root/"data"/"job_server"/"logs"/f"{job_id}.log")
        log.parent.mkdir(parents=True,exist_ok=True)
        log.write_text(traceback.format_exc(),encoding="utf-8")
        _update(root,job_id,state="failed",message="Job falhou no servidor.",worker_pid=0,error=err[:4000],heartbeat_at=time.time(),finished_at=time.time())
        heartbeat_stop.set()
        return 1

if __name__=="__main__":
    raise SystemExit(main())
