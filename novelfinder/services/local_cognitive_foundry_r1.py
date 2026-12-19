from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

VERSION = "LCF-R1.0"
ROOT = derive_project_root()
SETTINGS_PATH = ROOT / "data" / "settings" / "local_cognitive_foundry_r1.json"
RUNTIME_DIR = ROOT / "data" / "runtime" / "local_cognitive_foundry_r1"
EXPERIENCE_DIR = ROOT / "data" / "experience" / "local_cognitive_foundry_r1"
TRAINING_DIR = policy_dynamic_value('dyn_bdca0282551f0e0c64c88edb', ROOT / "data" / "training" / "local_cognitive_foundry_r1")
WEB_LEARNING_DIR = ROOT / "data" / "knowledge" / "internet_learning_inbox_r1"
DIAG_DIR = ROOT / "data" / "diagnostics" / "local_cognitive_foundry_r1"
LOCK_DIR = RUNTIME_DIR / "teacher.lock"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "ollama_base_url": DEFAULT_BASE_URL,
    "sparse_single_teacher": True,
    "unload_after_response": True,
    "lock_timeout_seconds": 240,
    "stale_lock_seconds": 900,
    "orphan_lock_grace_seconds": 5,
    "request_timeout_seconds": 300,
    "experience_logging": True,
    "redact_credentials_from_training": True,
    "internet_learning_enabled": True,
    "internet_retrieval_owner": "novelfinder",
    "teacher_direct_external_network": False,
    "roles": {
        "reasoning": {
            "models": ["qwen3.5:2b"],
            "think": True,
            "temperature": 0.35,
        },
        "adult_language": {
            "models": ["qwen3.5:2b"],
            "think": False,
            "temperature": 0.65,
        },
        "tools": {
            "models": ["qwen3.5:2b"],
            "think": False,
            "temperature": 0.25,
        },
        "code": {
            "models": ["qwen3.5:2b"],
            "think": False,
            "temperature": 0.2,
        },
    },
    "task_routes": {
        "planning": "reasoning",
        "reasoning": "reasoning",
        "research": "reasoning",
        "analysis": "reasoning",
        "translation": "reasoning",
        "adult": "adult_language",
        "adult_language": "adult_language",
        "roleplay": "adult_language",
        "tool": "tools",
        "tools": "tools",
        "agent": "tools",
        "command": "tools",
        "code": "code",
        "debug": "code",
        "devops": "code",
    },
}

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(sk-[A-Za-z0-9._-]{8,})\b"),
    re.compile(r"(?i)\b(hf_[A-Za-z0-9._-]{8,})\b"),
    re.compile(r"(?i)\b(gsk_[A-Za-z0-9._-]{8,})\b"),
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s]+"),
    re.compile(r"(?i)(api[_ -]?key\s*[=:]\s*)[^\s,;]+"),
    re.compile(r"(?i)(password\s*[=:]\s*)[^\s,;]+"),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass


def _merge_dict(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = _merge_dict(out[key], value)  # type: ignore[arg-type]
        else:
            out[key] = value
    return out


def load_config(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                cfg = _merge_dict(DEFAULT_CONFIG, raw)
        except Exception:
            pass
    cfg["version"] = VERSION
    return cfg


def ensure_default_config(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    cfg = load_config(path)
    if not path.exists():
        _atomic_json_write(path, cfg)
    return cfg


def _local_base_url(value: str) -> str:
    url = str(value or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").casefold()
    if parsed.scheme != "http" or host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Local Cognitive Foundry accepts only loopback Ollama URLs")
    return url


def _http_json(
    base_url: str,
    path: str,
    payload: Mapping[str, Any] | None = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    base = _local_base_url(base_url)
    url = base + path
    data = None
    headers = {"Accept": "application/json"}
    method = "GET"
    if payload is not None:
        data = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=float(timeout)) as response:
        raw = response.read()
    if not raw:
        return {}
    value = json.loads(raw.decode("utf-8", errors="replace"))
    return value if isinstance(value, dict) else {}


def _redact_text(text: Any) -> str:
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 2:
            value = pattern.sub(lambda m: (m.group(1) or "") + "[REDACTED]", value)
        elif pattern.groups == 1 and pattern.pattern.casefold().startswith("(?i)(authorization"):
            value = pattern.sub(lambda m: (m.group(1) or "") + "[REDACTED]", value)
        else:
            value = pattern.sub("[REDACTED]", value)
    return value


def _sanitize_message(message: Mapping[str, Any], redact: bool) -> dict[str, Any]:
    role = str(message.get("role") or "user")
    content = policy_dynamic_value('dyn_37af64e37c35ff14e1bc7a9a', message.get("content"))
    if isinstance(content, str) and redact:
        content = policy_dynamic_value('dyn_5cb324bf4c770719732e139e', _redact_text(content))
    return {"role": role, "content": content}


def _pid_alive(pid: Any) -> bool:
    try:
        value = int(pid)
    except Exception:
        return False
    if value <= 0:
        return False
    if value == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            process_query_limited_information = 4096
            synchronize = 0x00100000
            wait_timeout = 258
            handle = kernel32.OpenProcess(
                process_query_limited_information | synchronize,
                False,
                value,
            )
            if handle:
                try:
                    return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
                finally:
                    kernel32.CloseHandle(handle)
            # Access denied means a process exists but cannot be queried.
            if ctypes.get_last_error() == 5:
                return True
            return False
        except Exception:
            pass
    try:
        os.kill(value, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock_owner(owner_path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(owner_path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _lock_age_seconds() -> float:
    try:
        return max(0.0, time.time() - LOCK_DIR.stat().st_mtime)
    except OSError:
        return 0.0


def _lock_reclaim_reason(config: Mapping[str, Any], owner_path: Path) -> tuple[str | None, dict[str, Any]]:
    timeout = policy_dynamic_value('dyn_e9fe03f7c7eebbe3084a61a0', max(1.0, float(config.get("lock_timeout_seconds", 240))))
    stale = max(timeout, float(config.get("stale_lock_seconds", 900)))
    grace = max(1.0, min(stale, float(config.get("orphan_lock_grace_seconds", 5))))
    age = _lock_age_seconds()
    owner = _read_lock_owner(owner_path)
    host = str(owner.get("host") or "").strip().casefold()
    current_host = socket.gethostname().strip().casefold()
    pid = owner.get("pid")
    alive: bool | None = None

    if host and host == current_host and pid is not None:
        alive = _pid_alive(pid)
        if alive:
            return None, {"age_seconds": age, "owner": owner, "owner_alive": True}
        return "same_host_owner_pid_not_alive", {"age_seconds": age, "owner": owner, "owner_alive": False}

    if not owner and age >= grace:
        return "owner_metadata_missing_after_grace", {"age_seconds": age, "owner": owner, "owner_alive": None}

    if owner and not host and age >= grace:
        return "owner_host_missing_after_grace", {"age_seconds": age, "owner": owner, "owner_alive": None}

    # A lock copied from another host cannot be validated by local PID probing.
    # In that uncommon case the historical stale timeout remains the fallback.
    if age > stale:
        return "stale_lock_timeout", {"age_seconds": age, "owner": owner, "owner_alive": alive}

    return None, {"age_seconds": age, "owner": owner, "owner_alive": alive}


def _audit_lock_recovery(reason: str, detail: Mapping[str, Any]) -> None:
    try:
        _append_jsonl(
            DIAG_DIR / "teacher_lock_recovery_r241.jsonl",
            {
                "event": "orphan_teacher_lock_recovered",
                "revision": "R2.4.1",
                "reason": reason,
                "detail": dict(detail),
                "recovered_at": _utc_now(),
                "recovering_pid": os.getpid(),
                "host": socket.gethostname(),
            },
        )
    except Exception:
        pass


def _reclaim_orphan_lock(reason: str, detail: Mapping[str, Any]) -> bool:
    quarantine = RUNTIME_DIR / ("teacher.lock.recovered." + uuid.uuid4().hex)
    try:
        LOCK_DIR.rename(quarantine)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        shutil.rmtree(quarantine, ignore_errors=True)
    finally:
        _audit_lock_recovery(reason, detail)
    return True


@contextlib.contextmanager
def _teacher_lock(config: Mapping[str, Any]) -> Iterator[None]:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    timeout = policy_dynamic_value('dyn_d591e854c5b86fdcc3e57960', max(1.0, float(config.get("lock_timeout_seconds", 240))))
    deadline = time.monotonic() + timeout
    owner_path = LOCK_DIR / "owner.json"
    ownership_token = uuid.uuid4().hex
    while True:
        try:
            LOCK_DIR.mkdir(parents=False, exist_ok=False)
            _atomic_json_write(
                owner_path,
                {
                    "pid": os.getpid(),
                    "created_at": _utc_now(),
                    "host": socket.gethostname(),
                    "token": ownership_token,
                    "lock_revision": "R2.4.1",
                },
            )
            break
        except FileExistsError:
            reason, detail = _lock_reclaim_reason(config, owner_path)
            if reason and _reclaim_orphan_lock(reason, detail):
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError("another local teacher request owns the resource lock")
            time.sleep(0.2)
    try:
        yield
    finally:
        # Never delete a lock that has been replaced by another owner.
        owner = _read_lock_owner(owner_path)
        if str(owner.get("token") or "") == ownership_token:
            shutil.rmtree(LOCK_DIR, ignore_errors=True)


class LocalCognitiveFoundry:
    def __init__(self, root: Path | str | None = None, config_path: Path | str | None = None):
        global ROOT, SETTINGS_PATH, RUNTIME_DIR, EXPERIENCE_DIR, TRAINING_DIR, WEB_LEARNING_DIR, DIAG_DIR, LOCK_DIR
        if root is not None:
            ROOT = Path(root)
            SETTINGS_PATH = ROOT / "data" / "settings" / "local_cognitive_foundry_r1.json"
            RUNTIME_DIR = ROOT / "data" / "runtime" / "local_cognitive_foundry_r1"
            EXPERIENCE_DIR = ROOT / "data" / "experience" / "local_cognitive_foundry_r1"
            TRAINING_DIR = policy_dynamic_value('dyn_60970b54bb871731d14c427f', ROOT / "data" / "training" / "local_cognitive_foundry_r1")
            WEB_LEARNING_DIR = ROOT / "data" / "knowledge" / "internet_learning_inbox_r1"
            DIAG_DIR = ROOT / "data" / "diagnostics" / "local_cognitive_foundry_r1"
            LOCK_DIR = RUNTIME_DIR / "teacher.lock"
        self.config_path = Path(config_path) if config_path is not None else SETTINGS_PATH
        self.config = ensure_default_config(self.config_path)
        self.base_url = _local_base_url(str(self.config.get("ollama_base_url") or DEFAULT_BASE_URL))

    @property
    def timeout(self) -> float:
        return float(self.config.get("request_timeout_seconds", 300))

    def installed_models(self) -> list[str]:
        data = _http_json(self.base_url, "/api/tags", timeout=min(self.timeout, 10.0))
        out: list[str] = []
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if name and name not in out:
                out.append(name)
        return out

    def loaded_models(self) -> list[str]:
        try:
            data = _http_json(self.base_url, "/api/ps", timeout=min(self.timeout, 10.0))
        except Exception:
            return []
        out: list[str] = []
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("model") or "").strip()
            if name and name not in out:
                out.append(name)
        return out

    def model_for_role(self, role: str) -> str:
        roles = self.config.get("roles") or {}
        spec = roles.get(role) if isinstance(roles, dict) else None
        if not isinstance(spec, dict):
            raise KeyError(f"unknown teacher role: {role}")
        candidates = [str(x).strip() for x in (spec.get("models") or []) if str(x).strip()]
        if not candidates:
            raise RuntimeError(f"no model configured for role: {role}")
        installed = set(self.installed_models())
        for candidate in candidates:
            if candidate in installed:
                return candidate
        raise RuntimeError(
            f"no installed model for role {role}; candidates=" + ",".join(candidates)
        )

    def role_for_task(self, task: str) -> str:
        key = str(task or "reasoning").strip().casefold()
        routes = self.config.get("task_routes") or {}
        if isinstance(routes, dict) and key in routes:
            return str(routes[key])
        return "reasoning"

    def unload_model(self, model: str) -> dict[str, Any]:
        return _http_json(
            self.base_url,
            "/api/generate",
            {"model": str(model), "prompt": "", "stream": False, "keep_alive": 0},
            timeout=min(self.timeout, 60.0),
        )

    def configured_teacher_models(self) -> set[str]:
        known: set[str] = set()
        roles = self.config.get("roles") or {}
        if isinstance(roles, dict):
            for spec in roles.values():
                if not isinstance(spec, dict):
                    continue
                for item in spec.get("models") or []:
                    name = str(item or "").strip()
                    if name:
                        known.add(name)
        return known

    def release_loaded_teachers(self, except_model: str | None = None) -> list[str]:
        released: list[str] = []
        known = self.configured_teacher_models()
        for model in self.loaded_models():
            if model not in known:
                continue
            if except_model and model == except_model:
                continue
            try:
                self.unload_model(model)
                released.append(model)
            except Exception:
                continue
        return released

    def status(self) -> dict[str, Any]:
        error = None
        installed: list[str] = []
        loaded: list[str] = []
        try:
            installed = self.installed_models()
            loaded = self.loaded_models()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        role_status: dict[str, Any] = {}
        roles = self.config.get("roles") or {}
        if isinstance(roles, dict):
            for role, spec in roles.items():
                candidates = spec.get("models") if isinstance(spec, dict) else []
                candidates = [str(x) for x in (candidates or [])]
                chosen = next((x for x in candidates if x in installed), None)
                role_status[str(role)] = {
                    "candidates": candidates,
                    "selected_if_called": chosen,
                    "ready": bool(chosen),
                }
        return {
            "version": VERSION,
            "local_only": True,
            "ollama_base_url": self.base_url,
            "ollama_error": error,
            "installed_models": installed,
            "loaded_models": loaded,
            "roles": role_status,
            "sparse_single_teacher": bool(self.config.get("sparse_single_teacher", True)),
            "unload_after_response": bool(self.config.get("unload_after_response", True)),
            "experience_logging": bool(self.config.get("experience_logging", True)),
            "internet_learning_enabled": bool(self.config.get("internet_learning_enabled", True)),
            "teacher_direct_external_network": False,
        }

    def _record_experience(
        self,
        *,
        role: str,
        task: str,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        response_text: str,
        raw: Mapping[str, Any],
        elapsed_seconds: float,
    ) -> str | None:
        if not bool(self.config.get("experience_logging", True)):
            return None
        redact = bool(self.config.get("redact_credentials_from_training", True))
        event_id = uuid.uuid4().hex
        safe_messages = [_sanitize_message(m, redact) for m in messages]
        safe_response = _redact_text(response_text) if redact else response_text
        record = {
            "schema": "novelfinder.teacher_experience.v1",
            "id": event_id,
            "created_at": _utc_now(),
            "task": task,
            "role": role,
            "teacher_model": model,
            "messages": safe_messages,
            "assistant_response": safe_response,
            "metrics": {
                "elapsed_seconds": round(float(elapsed_seconds), 6),
                "total_duration_ns": raw.get("total_duration"),
                "load_duration_ns": raw.get("load_duration"),
                "prompt_eval_count": raw.get("prompt_eval_count"),
                "eval_count": raw.get("eval_count"),
            },
            "local_only": True,
            "candidate_for_training": True,
        }
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        _append_jsonl(EXPERIENCE_DIR / f"teacher_experience_{day}.jsonl", record)
        return event_id

    def chat(
        self,
        *,
        role: str,
        messages: Sequence[Mapping[str, Any]],
        task: str | None = None,
        max_tokens: int = 768,
        temperature: float | None = None,
    ) -> dict[str, Any]:
        if not bool(self.config.get("enabled", True)):
            raise RuntimeError("Local Cognitive Foundry is disabled")
        if not messages:
            raise ValueError("messages cannot be empty")
        task_name = str(task or role)
        model = self.model_for_role(role)
        roles = self.config.get("roles") or {}
        spec = roles.get(role) if isinstance(roles, dict) else {}
        spec = spec if isinstance(spec, dict) else {}
        temp = float(spec.get("temperature", 0.4) if temperature is None else temperature)
        think = bool(spec.get("think", False))
        payload: dict[str, Any] = {
            "model": model,
            "messages": [dict(m) for m in messages],
            "stream": False,
            "keep_alive": 0,
            "options": {
                "temperature": temp,
                "num_predict": max(1, int(max_tokens)),
            },
        }
        if role == "reasoning":
            payload["think"] = think
        started = time.monotonic()
        raw: dict[str, Any] = {}
        with _teacher_lock(self.config):
            if bool(self.config.get("sparse_single_teacher", True)):
                self.release_loaded_teachers(except_model=model)
            try:
                raw = _http_json(self.base_url, "/api/chat", payload, timeout=self.timeout)
            finally:
                if bool(self.config.get("unload_after_response", True)):
                    try:
                        self.unload_model(model)
                    except Exception:
                        pass
        elapsed = time.monotonic() - started
        msg = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        response_text = str(msg.get("content") or raw.get("response") or "")
        event_id = self._record_experience(
            role=role,
            task=task_name,
            model=model,
            messages=messages,
            response_text=response_text,
            raw=raw,
            elapsed_seconds=elapsed,
        )
        return {
            "status": "ok",
            "version": VERSION,
            "role": role,
            "task": task_name,
            "model": model,
            "response": response_text,
            "thinking": msg.get("thinking"),
            "experience_id": event_id,
            "elapsed_seconds": elapsed,
            "resources_released": bool(self.config.get("unload_after_response", True)),
            "raw_metrics": {
                "total_duration": raw.get("total_duration"),
                "load_duration": raw.get("load_duration"),
                "prompt_eval_count": raw.get("prompt_eval_count"),
                "eval_count": raw.get("eval_count"),
            },
        }

    def ask(
        self,
        task: str,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 768,
    ) -> dict[str, Any]:
        role = self.role_for_task(task)
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": str(prompt)})
        return self.chat(role=role, messages=messages, task=task, max_tokens=max_tokens)

    def ingest_web_learning(
        self,
        *,
        url: str,
        content: str,
        title: str = "",
        source_type: str = "web",
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not bool(self.config.get("internet_learning_enabled", True)):
            raise RuntimeError("internet learning inbox is disabled")
        text = str(content or "").strip()
        if not text:
            raise ValueError("content cannot be empty")
        digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        item = {
            "schema": "novelfinder.internet_learning.v1",
            "id": uuid.uuid4().hex,
            "created_at": _utc_now(),
            "url": str(url or ""),
            "title": str(title or ""),
            "source_type": str(source_type or "web"),
            "sha256": digest,
            "content": text,
            "metadata": dict(metadata or {}),
            "retrieved_by": "novelfinder",
            "teacher_direct_network": False,
            "review_state": "pending",
        }
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        _append_jsonl(WEB_LEARNING_DIR / f"internet_learning_{day}.jsonl", item)
        return {"status": "stored", "id": item["id"], "sha256": digest}

    def export_training_dataset(self, output: Path | str | None = None) -> dict[str, Any]:
        target = Path(output) if output else TRAINING_DIR / "teacher_distillation_dataset_r1.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        models: dict[str, int] = {}
        roles: dict[str, int] = {}
        with target.open("w", encoding="utf-8", newline="\n") as out:
            for source in sorted(EXPERIENCE_DIR.glob("teacher_experience_*.jsonl")):
                for line in source.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        item = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(item, dict) or not item.get("candidate_for_training"):
                        continue
                    messages = item.get("messages")
                    response = str(item.get("assistant_response") or "")
                    if not isinstance(messages, list) or not response.strip():
                        continue
                    training = policy_dynamic_value('dyn_eebc2ab0e60e50961b69b3ef', {
                        "messages": [*messages, {"role": "assistant", "content": response}],
                        "metadata": {
                            "source": "local_teacher_distillation",
                            "teacher_model": item.get("teacher_model"),
                            "role": item.get("role"),
                            "task": item.get("task"),
                            "experience_id": item.get("id"),
                        },
                    })
                    out.write(json.dumps(training, ensure_ascii=False, separators=(",", ":")) + "\n")
                    count += 1
                    model = str(item.get("teacher_model") or "unknown")
                    role = str(item.get("role") or "unknown")
                    models[model] = models.get(model, 0) + 1
                    roles[role] = roles.get(role, 0) + 1
        manifest = {
            "version": VERSION,
            "created_at": _utc_now(),
            "dataset": str(target),
            "examples": count,
            "teacher_models": models,
            "roles": roles,
        }
        _atomic_json_write(target.with_suffix(target.suffix + ".manifest.json"), manifest)
        return manifest


def _cli() -> int:
    parser = argparse.ArgumentParser(description="NovelFinder Local Cognitive Foundry R1")
    parser.add_argument("--root", default=str(derive_project_root()))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("release")
    ask_p = sub.add_parser("ask")
    ask_p.add_argument("--task", default="reasoning")
    ask_p.add_argument("--prompt", required=True)
    ask_p.add_argument("--max-tokens", type=int, default=384)
    exp_p = sub.add_parser("export")
    exp_p.add_argument("--output", default="")
    args = parser.parse_args()
    foundry = LocalCognitiveFoundry(root=args.root)
    if args.command == "status":
        print(json.dumps(foundry.status(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "release":
        print(json.dumps({"released": foundry.release_loaded_teachers()}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "ask":
        result = foundry.ask(args.task, args.prompt, max_tokens=args.max_tokens)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "export":
        result = foundry.export_training_dataset(args.output or None)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
