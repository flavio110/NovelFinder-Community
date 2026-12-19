"""Opt-in coordinator for an already approved interrupted archive.
No automatic discovery, new archive creation, original deletion, or OS changes.
Production activation requires a trusted live safety verifier and explicit approval.
"""
from __future__ import annotations
import datetime, json, math, os, re, time, uuid
from pathlib import Path
from dataclasses import dataclass
from typing import Callable

from novelfinder.services.project_archiver_v1 import archive_analysis_project

MAX_ATTEMPTS=4  # additional calls, after the initial archive attempt
MAX_REPORT_AGE=150
MAX_GATE_AGE=60
REQUIRED_GATES=("legacy_copy_resolved","runtime_security_confirmed","supported_os",
                "identity_recovery_verified","transport_storage_acl_verified",
                "authorized_canary_verified","pilot_restore_verified","automation_approved")
PROJECT_ID=re.compile(r"[A-Za-z0-9_-]{1,128}")
ARCHIVE_ID=re.compile(r"[0-9a-f]{32}")
STATES=frozenset(("WAIT_RECONNECT","RETRYING","ARCHIVED","REVIEW_REQUIRED"))

@dataclass(frozen=True)
class SafetyEvidence:
    """Construct only from a trusted, read-only live verifier; not remote JSON."""
    observed_epoch: float
    archive_root: str
    project_id: str
    archive_id: str
    gates: dict[str,bool]
    active_jobs: int
    available_ram_mib: int
    destination_space_ok: bool

def valid_ticket(t):
    if not isinstance(t,dict) or set(t)!={"schema","project_id","archive_id","state","attempts","not_before_epoch","reason"}:return False
    return (t["schema"]=="nf-archive-retry-v1"
        and isinstance(t["project_id"],str) and bool(PROJECT_ID.fullmatch(t["project_id"]))
        and isinstance(t["archive_id"],str) and bool(ARCHIVE_ID.fullmatch(t["archive_id"]))
        and isinstance(t["state"],str) and t["state"] in STATES and type(t["attempts"]) is int and 0<=t["attempts"]<=MAX_ATTEMPTS
        and type(t["not_before_epoch"]) in (float,int) and math.isfinite(t["not_before_epoch"]) and t["not_before_epoch"]>=0
        and isinstance(t["reason"],str) and len(t["reason"])<=120)

def make_ticket(result):
    """Only a genuine WAIT_RECONNECT outcome with an exact archive identity.
    The trusted caller must already have authorization to repeat that operation.
    """
    if not isinstance(result,dict) or result.get("status")!="WAIT_RECONNECT" or result.get("dry_run") is not False:
        raise ValueError("NOT_AN_INTERRUPTED_TRANSFER")
    plan=result.get("plan")
    if not isinstance(plan,dict) or plan.get("eligible") is not True:
        raise ValueError("PLAN_NOT_ELIGIBLE")
    ticket={"schema":"nf-archive-retry-v1","project_id":plan.get("project_id"),
            "archive_id":plan.get("archive_id"),"state":"WAIT_RECONNECT","attempts":0,
            "not_before_epoch":0,"reason":"INITIAL_INTERRUPTION"}
    if not valid_ticket(ticket):raise ValueError("TICKET_CONTRACT")
    return ticket

def fresh_network(report,now):
    if not isinstance(report,dict) or report.get("schema")!="nf-network-recovery-v1" or report.get("state")!="ONLINE" or report.get("reason")!="HEALTHY":return False
    try:
        t=datetime.datetime.fromisoformat(report["observed_utc"])
        if t.tzinfo is None or t.utcoffset() is None:return False
        age=(datetime.datetime.fromtimestamp(now,datetime.timezone.utc)-t).total_seconds()
        return 0<=age<=MAX_REPORT_AGE and all(report["observed"].get(k) is True for k in ("dns","smb","ssh","share","fresh"))
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return False

def decision(ticket,network,safety,archive_root,now):
    if not valid_ticket(ticket):return "TICKET_INVALID"
    if ticket["state"]=="RETRYING":return "UNCERTAIN_RETRY_REQUIRES_REVIEW"
    if ticket["state"]!="WAIT_RECONNECT":return "TERMINAL"
    if ticket["attempts"]>=MAX_ATTEMPTS:return "ATTEMPT_LIMIT"
    if now<ticket["not_before_epoch"]:return "BACKOFF"
    if not fresh_network(network,now):return "NETWORK_NOT_READY"
    if not isinstance(safety,SafetyEvidence):return "LIVE_SAFETY_UNAVAILABLE"
    if (type(safety.observed_epoch) not in (int,float) or not math.isfinite(safety.observed_epoch)
        or not 0<=now-safety.observed_epoch<=MAX_GATE_AGE):return "LIVE_SAFETY_STALE"
    if (safety.archive_root!=str(archive_root) or safety.project_id!=ticket["project_id"]
        or safety.archive_id!=ticket["archive_id"]):return "SAFETY_SCOPE_MISMATCH"
    if not isinstance(safety.gates,dict) or any(safety.gates.get(g) is not True for g in REQUIRED_GATES):
        return "SAFETY_GATES_CLOSED"
    if type(safety.active_jobs) is not int or safety.active_jobs!=0:return "ACTIVE_OR_UNKNOWN_JOBS"
    if type(safety.available_ram_mib) is not int or safety.available_ram_mib<5120:return "RAM_RESERVE"
    if safety.destination_space_ok is not True:return "DESTINATION_SPACE_UNCONFIRMED"
    return "READY"

def save(path,ticket):
    if not valid_ticket(ticket):raise ValueError("TICKET_CONTRACT")
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    try:
        with tmp.open("x",encoding="utf-8") as f:
            json.dump(ticket,f,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)

def load(path):
    with path.open("rb") as f:raw=f.read(8193)
    if len(raw)>8192:raise ValueError("TICKET_LIMIT")
    t=json.loads(raw.decode("utf-8"))
    if not valid_ticket(t):raise ValueError("TICKET_CONTRACT")
    return t

def step(ticket_path,*,analyses_root,archive_root,catalog_path,network,
         verify_safety: Callable[[dict],SafetyEvidence | None] | None=None,now=None):
    """One retry per call. Roots supplied by trusted caller, never by ticket.
    No default verifier, no default authorization. A crash leaves RETRYING and
    the exclusive lock for manual reconciliation; never retry uncertain work.
    """
    path=Path(ticket_path)
    lock=path.with_name(path.name+".lock")
    use_wall_clock=now is None
    now=time.time() if use_wall_clock else now
    try:
        f=lock.open("x",encoding="utf-8")
    except FileExistsError:return {"decision":"LOCK_PRESENT_REVIEW","transfer_called":False}
    with f:f.write(str(os.getpid()))
    try:
        t=load(path)
        # Do not invoke the verifier or touch the archive if the network is down.
        preliminary=decision(t,network,None,archive_root,now)
        if preliminary!="LIVE_SAFETY_UNAVAILABLE":
            return {"decision":preliminary,"transfer_called":False}
        safety=verify_safety(dict(t)) if verify_safety else None
        current=time.time() if use_wall_clock else now
        verdict=decision(t,network,safety,archive_root,current)
        if verdict!="READY":return {"decision":verdict,"transfer_called":False}
        t.update(state="RETRYING",attempts=t["attempts"]+1,reason="DISPATCH_STARTED")
        save(path,t)  # durable before dispatch
        try:
            r=archive_analysis_project(project_id=t["project_id"],analyses_root=analyses_root,
                archive_root=archive_root,catalog_path=catalog_path,destination_protected=True,
                dry_run=False,resume_interrupted=True,resume_archive_id=t["archive_id"])
        except Exception:
            t.update(state="REVIEW_REQUIRED",reason="DISPATCH_EXCEPTION_UNCERTAIN")
            save(path,t)
            return {"decision":"REVIEW_REQUIRED","transfer_called":True}
        result_status=r.get("status") if isinstance(r,dict) else None
        plan=r.get("plan") if isinstance(r,dict) else None
        same=isinstance(plan,dict) and plan.get("project_id")==t["project_id"] and plan.get("archive_id")==t["archive_id"]
        if same and result_status in ("ARCHIVED","ALREADY_ARCHIVED"):
            entry=r.get("catalog_entry")
            valid=isinstance(entry,dict) and entry.get("archive_id")==t["archive_id"] and entry.get("project_id")==t["project_id"] and isinstance(entry.get("manifest_sha256"),str) and bool(re.fullmatch(r"[0-9a-f]{64}",entry["manifest_sha256"]))
            t.update(state="ARCHIVED" if valid else "REVIEW_REQUIRED",reason="CATALOG_VERIFIED" if valid else "CATALOG_EVIDENCE_MISSING")
        elif same and result_status=="WAIT_RECONNECT" and t["attempts"]<MAX_ATTEMPTS:
            t.update(state="WAIT_RECONNECT",reason="TRANSIENT_INTERRUPTION",
                     not_before_epoch=current+min(900,60*2**(t["attempts"]-1)))
        else:
            t.update(state="REVIEW_REQUIRED",reason="RETRY_REFUSED_OR_UNCERTAIN")
        save(path,t)
        return {"decision":t["state"],"transfer_called":True,"attempts":t["attempts"],"reason":t["reason"]}
    finally:
        lock.unlink(missing_ok=True)
