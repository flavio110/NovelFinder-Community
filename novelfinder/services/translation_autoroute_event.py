"""Bounded, non-blocking post-save routing event for NovelFinder translations.

Only schedules local READ-ONLY planning; it cannot start providers, TTS,
jobs or publication, or set machine approvals. An event is never treated as
a successful translation review.
"""
from __future__ import annotations
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

POLICY="translation-auto-route-postsave-v1"
RUNNER=Path("tools/route_single_translation_event.py")


def _sha(raw:bytes)->str:
    return hashlib.sha256(raw).hexdigest()


def notify_translation_saved(
    result:dict[str,Any],
    *,
    project_root:Path|None=None,
    audit_root:Path|None=None,
    spawn:Callable[..., Any]|None=None,
)->dict[str,Any]:
    """Schedule at most one read-only planner per immutable artifact hash.

    It runs outside the foreground translation worker. Any scheduling error
    is observable in returned metadata but never fabricates quality approval.
    """
    root=(project_root or Path(__file__).resolve().parents[2]).resolve()
    audit=(audit_root or Path.home()/"Documents"/"NovelFinder-auditorias").resolve()
    if not isinstance(result,dict):
        return {"status":"skipped_invalid_translation_result"}
    raw_path=str(result.get("json_path") or "").strip()
    if not raw_path:
        return {"status":"skipped_without_translation_json"}
    src=Path(raw_path).resolve()
    if (src.suffix.lower()!=".json" or not src.is_file()
            or not src.is_relative_to(root) or src.is_symlink()):
        return {"status":"skipped_untrusted_translation_path"}
    runner=(root/RUNNER).resolve()
    if not runner.is_file():
        return {"status":"skipped_runner_not_installed"}
    raw=src.read_bytes()
    if len(raw)>48*1024*1024:
        return {"status":"skipped_artifact_too_large"}
    sha=_sha(raw)
    event_key=_sha((str(src)+"\0"+sha+"\0"+POLICY).encode("utf8"))
    events=audit/"translation_route_events"
    events.mkdir(parents=True,exist_ok=True)
    request=events/(event_key+".request.json")
    if request.exists():
        return {"status":"already_scheduled","key":event_key}
    event={
        "policy":POLICY,
        "source_path":str(src),
        "source_sha256":sha,
        "project_root":str(root),
        "request_key":event_key,
        "automatic_dubbing_authorized":False,
    }
    try:
        with request.open("x",encoding="utf8") as f:
            json.dump(event,f,ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        return {"status":"already_scheduled","key":event_key}
    command=[sys.executable,"-B","-X","utf8",str(runner),"--request",str(request)]
    env=os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"]="1"
    env["PYTHONPATH"]=str(root)
    try:
        subprocess_spawn=spawn or subprocess.Popen
        child=subprocess_spawn(
            command,cwd=str(root),env=env,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
        )
    except Exception as exc:
        try:
            request.unlink()
        except OSError:
            pass
        return {"status":"schedule_failed","reason":type(exc).__name__}
    return {"status":"scheduled","key":event_key,"pid":getattr(child,"pid",None)}
