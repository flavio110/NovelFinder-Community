"""Cooperative checkpoint control and fencing for one durable worker attempt.

No process is terminated here. The legacy daemon CLI remains supported: a new
worker binds its identity only after the daemon claims its exact PID. Existing
workers with the old code continue unchanged until they finish.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import sys
import time
from typing import Any
import uuid

from .safe_io import atomic_write_json


class AttemptSuperseded(RuntimeError):
    """This worker no longer owns the durable job and must not publish."""


class JobCheckpointPause(BaseException):
    """A committed checkpoint boundary, deliberately outside failure retries."""
    def __init__(self, checkpoint: dict[str, Any]):
        self.checkpoint = dict(checkpoint)
        super().__init__('Pausa confirmada após persistir o checkpoint da tentativa.')


@dataclass(frozen=True)
class Attempt:
    root: Path
    job_id: str
    token: str
    pid: int


_CURRENT: Attempt | None = None


def _command_hash(command: list[str]) -> str:
    return hashlib.sha256(json.dumps(command, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def process_identity(pid: int, root: Path, job_id: str) -> dict[str, Any] | None:
    """Read creation/executable/command identity; PID existence is insufficient."""
    try:
        import psutil
        process = psutil.Process(int(pid))
        command = [str(x) for x in process.cmdline()]
        if any(flag not in command or command.index(flag)+1 >= len(command) for flag in ('-m','--job-id','--root')):
            return {'pid':int(pid),'mismatch':True}
        if command[command.index('-m')+1] != 'novelfinder.services.durable_job_worker':
            return {'pid':int(pid),'mismatch':True}
        if command[command.index('--job-id')+1] != str(job_id):
            return {'pid':int(pid),'mismatch':True}
        if Path(command[command.index('--root')+1]).resolve() != Path(root).resolve():
            return {'pid':int(pid),'mismatch':True}
        executable = Path(process.exe()).resolve()
        expected = Path(root)/'venv/Scripts/python.exe'
        if expected.is_file():
            allowed={expected.resolve()}
            # Windows venv python.exe is a launcher. Its real interpreter has a
            # different PID/executable, while retaining the verified module,
            # root and job command. Trust only this installation's base runtime.
            if Path(sys.prefix).resolve()==(Path(root)/'venv').resolve():
                allowed.add(Path(getattr(sys,'_base_executable',sys.executable)).resolve())
            if executable not in allowed:
                return {'pid':int(pid),'mismatch':True}
        return {'pid':int(pid), 'created_at':float(process.create_time()),
                'executable':str(executable), 'command_sha256':_command_hash(command)}
    except Exception as exc:
        # psutil exceptions include AccessDenied/NoSuchProcess. Missing proof
        # never authorizes termination or ownership adoption.
        return {'pid':int(pid),'missing':True} if type(exc).__name__ == 'NoSuchProcess' else None


def identity_matches(root: Path, job: dict[str, Any]) -> bool | None:
    """None means a legacy or unverifiable identity, not permission to kill."""
    if not job.get('worker_created_at') or not job.get('worker_cmdline_sha256') or not job.get('worker_executable'):
        return None
    identity = process_identity(int(job.get('worker_pid') or 0), root, str(job.get('job_id') or ''))
    if identity is None:
        return None
    if identity.get('missing') or identity.get('mismatch'):
        return False
    return (abs(identity['created_at']-float(job['worker_created_at'])) < .01
            and Path(identity['executable']).resolve() == Path(job['worker_executable']).resolve()
            and identity['command_sha256'] == job['worker_cmdline_sha256'])


def verified_dispatch_binding(root: Path, job_id: str, dispatch_pid: int,
                              worker_identity: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Accept own PID or its exact verified venv launcher, never PID existence."""
    own_pid=os.getpid()
    if int(dispatch_pid)==own_pid:
        return {'mode':'direct','claimed_pid':own_pid}
    try:
        import psutil
        if int(psutil.Process(own_pid).ppid())!=int(dispatch_pid):
            return None
        parent=process_identity(int(dispatch_pid),root,job_id)
        child=worker_identity or process_identity(own_pid,root,job_id)
        if not parent or not child or not parent.get('created_at') or not child.get('created_at'):
            return None
        if Path(parent['executable']).resolve()!=(Path(root)/'venv/Scripts/python.exe').resolve():
            return None
        elapsed=float(child['created_at'])-float(parent['created_at'])
        if not 0<=elapsed<=30:
            return None
        return {'mode':'verified_windows_venv_child','claimed_pid':int(dispatch_pid),
                'launcher_identity':parent}
    except Exception:
        return None


def bind_current_attempt(root: Path, job_id: str, *, identity: dict[str, Any] | None = None) -> Attempt:
    """Adopt old-daemon dispatch by exact PID with a CAS; never adopt another PID."""
    from .durable_job_server import connect
    root = Path(root).resolve()
    pid = os.getpid()
    identity = identity or process_identity(pid, root, job_id)
    if not identity or not identity.get('created_at') or int(identity.get('pid') or 0) != pid:
        raise AttemptSuperseded('DURABLE_WORKER_PROCESS_IDENTITY_UNVERIFIED')
    connection = connect(root)
    try:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
        if row is None or row['state'] != 'running':
            raise AttemptSuperseded('DURABLE_WORKER_DISPATCH_OWNER_CHANGED')
        claimed_pid=int(row['worker_pid'] or 0)
        binding=verified_dispatch_binding(root,job_id,claimed_pid,identity)
        if binding is None:
            raise AttemptSuperseded('DURABLE_WORKER_DISPATCH_OWNER_CHANGED')
        # A worker process is created immediately before the daemon claims it.
        # An old stale row that happens to reuse this PID cannot be adopted.
        created = float(identity['created_at'])
        if not created-2 <= float(row['updated_at']) <= created+60:
            raise AttemptSuperseded('DURABLE_WORKER_DISPATCH_TIME_MISMATCH')
        token = uuid.uuid4().hex
        previous_token = row['attempt_token']
        changed = connection.execute(
            'UPDATE jobs SET attempt_token=?,attempt_version=attempt_version+1,worker_created_at=?, '
            'worker_executable=?,worker_cmdline_sha256=?,updated_at=?,worker_pid=? '
            "WHERE job_id=? AND state='running' AND worker_pid=? AND attempt_token IS ? AND attempt_version IS ?",
            (token,created,str(identity['executable']),str(identity['command_sha256']),time.time(),pid,
             job_id,claimed_pid,previous_token,int(row['attempt_version'] or 0)),
        )
        if changed.rowcount != 1:
            raise AttemptSuperseded('DURABLE_WORKER_ATTEMPT_CLAIM_CONFLICT')
        connection.commit()
        attempt = Attempt(root, job_id, token, pid)
        receipt = {'job_id':job_id,'attempt_token':token,'attempt_version':int(row['attempt_version'] or 0)+1,
            'worker_identity':identity,'payload_path':str(row['payload_path']),
            'payload_sha256':hashlib.sha256(Path(row['payload_path']).read_bytes()).hexdigest(),
            'bound_at':time.time(),'legacy_daemon_cli_compatible':True,'dispatch_binding':binding}
        atomic_write_json(attempt_directory(attempt)/'dispatch.json',receipt)
        return attempt
    finally:
        connection.close()


def activate(attempt: Attempt | None) -> None:
    global _CURRENT
    _CURRENT = attempt


def current(root: Path | None = None, job_id: str | None = None) -> Attempt | None:
    value = _CURRENT
    if value is None or (root is not None and value.root != Path(root).resolve()) or (job_id is not None and value.job_id != str(job_id)):
        return None
    return value


def attempt_directory(attempt: Attempt) -> Path:
    return attempt.root/'data/job_server/attempts'/attempt.job_id/attempt.token


def _owned(connection: sqlite3.Connection, attempt: Attempt) -> dict[str, Any]:
    row = connection.execute('SELECT * FROM jobs WHERE job_id=?',(attempt.job_id,)).fetchone()
    data = dict(row) if row else {}
    if (data.get('state')!='running' or data.get('attempt_token')!=attempt.token
            or int(data.get('worker_pid') or 0)!=attempt.pid):
        raise AttemptSuperseded('DURABLE_WORKER_ATTEMPT_SUPERSEDED')
    return data


def owned_job(attempt: Attempt | None = None) -> dict[str, Any]:
    attempt = attempt or _CURRENT
    if attempt is None:
        raise AttemptSuperseded('DURABLE_WORKER_ATTEMPT_NOT_BOUND')
    database=attempt.root/'data/job_server/jobs.sqlite'
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=1)) as connection:
        connection.row_factory=sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        return _owned(connection,attempt)


def guard_checkpoint_ownership() -> None:
    if _CURRENT is not None:
        owned_job(_CURRENT)


def pause_requested() -> bool:
    return bool(owned_job().get('pause_requested_at')) if _CURRENT is not None else False


def record_translation_checkpoint(*, checkpoint_path: Path | None, store_path: Path | None, fingerprint: str) -> None:
    """Called only after the producer commits; no-op outside a durable worker."""
    attempt = _CURRENT
    if attempt is None:
        return
    job = owned_job(attempt)
    payload=json.loads(Path(job['payload_path']).read_text(encoding='utf-8'))
    directory=str(payload.get('output_dir') or (payload.get('kwargs') or {}).get('output_dir') or '')
    allowed=Path(directory).resolve() if directory else None
    analyses=attempt.root/'data/analyses'
    artifact=Path(store_path or checkpoint_path).resolve() if (store_path or checkpoint_path) else None
    if not allowed or not allowed.is_relative_to(analyses) or artifact is None or not artifact.is_relative_to(allowed) or not artifact.is_file():
        raise ValueError('DURABLE_CHECKPOINT_OWNER_PATH_INVALID')
    if store_path is not None:
        store_path=artifact
        with closing(sqlite3.connect(store_path.as_uri()+'?mode=ro',uri=True,timeout=1)) as connection:
            connection.execute('PRAGMA query_only=ON')
            saved=connection.execute('SELECT fingerprint FROM translation_runs WHERE fingerprint=?',(str(fingerprint),)).fetchone()
    else:
        saved=json.loads(artifact.read_text(encoding='utf-8-sig')).get('fingerprint')==str(fingerprint)
    if not saved:
        raise ValueError('DURABLE_CHECKPOINT_FINGERPRINT_NOT_COMMITTED')
    receipt_path=attempt_directory(attempt)/'checkpoint_ownership.json'
    old=json.loads(receipt_path.read_text(encoding='utf-8')) if receipt_path.is_file() else {}
    bindings=list(old.get('bindings') or [])
    binding={'checkpoint_db_path':str(store_path or ''),'fingerprint':str(fingerprint),
        'checkpoint_json_path':str(checkpoint_path or ''),'committed_at':time.time()}
    bindings=[x for x in bindings if (x.get('checkpoint_db_path'),x.get('fingerprint'))!=(str(store_path or ''),str(fingerprint))]
    bindings.append(binding)
    receipt={'job_id':attempt.job_id,'attempt_token':attempt.token,'worker_pid':attempt.pid,
        'payload_sha256':hashlib.sha256(Path(job['payload_path']).read_bytes()).hexdigest(),
        'bindings':bindings,'updated_at':time.time()}
    atomic_write_json(receipt_path,receipt)
    if pause_requested():
        raise JobCheckpointPause({'ownership_path':str(receipt_path),'checkpoint_db_path':str(store_path),
            'fingerprint':str(fingerprint),'committed_at':binding['committed_at']})


def operation_boundary(result: Any) -> None:
    """Fallback for operations without incremental checkpoints: finish the unit."""
    if _CURRENT is None or not pause_requested():
        return
    path=attempt_directory(_CURRENT)/'operation_checkpoint.json'
    atomic_write_json(path,{'job_id':_CURRENT.job_id,'attempt_token':_CURRENT.token,
        'status':'operation_persisted_before_pause','result':result,'saved_at':time.time()})
    raise JobCheckpointPause({'operation_checkpoint_path':str(path),'committed_at':time.time()})


def commit_result(attempt: Attempt, result: Any) -> bool:
    """Fence both the file and the terminal row under the same writer lock."""
    from .durable_job_server import connect
    connection=connect(attempt.root)
    try:
        connection.execute('BEGIN IMMEDIATE')
        job=_owned(connection,attempt)
        if job.get('pause_requested_at'):
            checkpoint_path=attempt_directory(attempt)/'operation_checkpoint.json'
            atomic_write_json(checkpoint_path,{'job_id':attempt.job_id,'attempt_token':attempt.token,
                'status':'operation_persisted_before_pause','result':result,'saved_at':time.time()})
            raise JobCheckpointPause({'operation_checkpoint_path':str(checkpoint_path),'committed_at':time.time()})
        result_path=attempt_directory(attempt)/'result.json'
        atomic_write_json(result_path,result,indent=2,attempts=8,delay_seconds=.12)
        now=time.time()
        changed=connection.execute(
            "UPDATE jobs SET state='complete',result_path=?,progress=1.0,message=?,worker_pid=0,"
            "heartbeat_at=?,finished_at=?,updated_at=?,error='' WHERE job_id=? AND state='running' "
            'AND attempt_token=? AND worker_pid=?',
            (str(result_path),'Job concluído no servidor.',now,now,now,attempt.job_id,attempt.token,attempt.pid),
        )
        if changed.rowcount!=1:
            raise AttemptSuperseded('DURABLE_RESULT_OWNER_CHANGED')
        connection.commit()
        return True
    finally:
        connection.close()


def acknowledge_pause(attempt: Attempt, checkpoint: dict[str, Any]) -> bool:
    from .durable_job_server import connect, _mark_translation_runs_paused, _sync_fullcycle_dubbing
    connection=connect(attempt.root)
    try:
        connection.execute('BEGIN IMMEDIATE')
        job=_owned(connection,attempt)
        if not job.get('pause_requested_at'):
            raise AttemptSuperseded('DURABLE_PAUSE_REQUEST_NO_LONGER_CURRENT')
        proof=dict(checkpoint)
        if proof.get('checkpoint_path'):
            path=Path(proof['checkpoint_path'])
            raw=path.read_bytes()
            payload=json.loads(raw.decode('utf-8-sig'))
            if payload.get('status')!='paused':
                raise ValueError('DUBBING_PAUSE_CHECKPOINT_NOT_COMMITTED')
            proof['checkpoint_sha256']=hashlib.sha256(raw).hexdigest()
        elif not any(proof.get(k) and Path(proof[k]).is_file() for k in ('ownership_path','operation_checkpoint_path')):
            raise ValueError('DURABLE_PAUSE_CHECKPOINT_PROOF_MISSING')
        now=time.time()
        acknowledgement = {
            'job_id': attempt.job_id,
            'attempt_token': attempt.token,
            'checkpoint': proof,
            'requested_at': job['pause_requested_at'],
            'acknowledged_at': now,
            'worker_identity_preserved': True,
        }
        try:
            payload_path_text = str(job.get('payload_path') or '')
            payload_path = Path(payload_path_text) if payload_path_text else None
            payload_root = (attempt.root / 'data' / 'job_server').resolve()
            if payload_path is not None and not payload_path.is_symlink():
                payload_path = payload_path.resolve()
                if payload_path.is_relative_to(payload_root) and payload_path.is_file():
                    payload_digest = hashlib.sha256()
                    with payload_path.open('rb') as payload_stream:
                        for chunk in iter(lambda: payload_stream.read(1024 * 1024), b''):
                            payload_digest.update(chunk)
                    acknowledgement['payload_sha256'] = payload_digest.hexdigest()
        except (OSError, ValueError, RuntimeError):
            pass
        atomic_write_json(
            attempt_directory(attempt) / 'pause_acknowledgement.json',
            acknowledgement,
        )
        changed=connection.execute(
            "UPDATE jobs SET state='paused',worker_pid=0,pause_acknowledged_at=?,updated_at=?,heartbeat_at=?,message=? "
            "WHERE job_id=? AND state='running' AND attempt_token=? AND worker_pid=? AND pause_requested_at IS NOT NULL",
            (now,now,now,'Pausa confirmada após checkpoint; progresso e arquivos preservados.',attempt.job_id,attempt.token,attempt.pid),
        )
        if changed.rowcount!=1:
            raise AttemptSuperseded('DURABLE_PAUSE_ACK_OWNER_CHANGED')
        connection.commit()
        _mark_translation_runs_paused(attempt.root,job)
        if job.get('kind')=='dubbing':
            # A new worker projects its own acknowledgement even if the daemon
            # is still resident on the previous source version.
            _sync_fullcycle_dubbing(attempt.root,connection,job_id=attempt.job_id)
        return True
    finally:
        connection.close()
