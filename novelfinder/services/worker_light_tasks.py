"""Typed light jobs whose accepted output is the final result, without a local LLM."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any
import uuid

TASK_TYPES = frozenset({"plan_order", "plan_order_exact", "text_statistics", "normalize_lines"})
MAX_TEXT_BYTES = 16 * 1024
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,23}\Z")


def _plan_contract(task: dict[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    if set(task) != {"type", "tasks"} or not isinstance(task["tasks"], list) or not 1 <= len(task["tasks"]) <= 8:
        raise ValueError("PLAN_TASKS_CONTRACT")
    ids: list[str] = []
    dependencies: dict[str, list[str]] = {}
    for row in task["tasks"]:
        if not isinstance(row, dict) or set(row) - {"id", "after"}:
            raise ValueError("PLAN_ROW_CONTRACT")
        name = row.get("id")
        after = row.get("after", [])
        if not isinstance(name, str) or not _ID.fullmatch(name) or name in ids:
            raise ValueError("PLAN_ID_CONTRACT")
        if not isinstance(after, list) or len(after) > 7 or any(not isinstance(item, str) for item in after) or len(set(after)) != len(after):
            raise ValueError("PLAN_DEPENDENCIES_CONTRACT")
        ids.append(name)
        dependencies[name] = after
    if any(dep not in ids or dep == name for name, after in dependencies.items() for dep in after):
        raise ValueError("PLAN_UNKNOWN_OR_SELF_DEPENDENCY")
    # Check feasibility before spending remote inference on an impossible graph.
    seen: set[str] = set()
    while len(seen) < len(ids):
        ready = [name for name in ids if name not in seen and set(dependencies[name]) <= seen]
        if not ready:
            raise ValueError("PLAN_CYCLIC_DEPENDENCIES")
        seen.update(ready)
    return ids, dependencies


def validate_plan_order(value: Any, ids: list[str], dependencies: dict[str, list[str]]) -> list[str]:
    if not isinstance(value, dict) or set(value) != {"order"} or not isinstance(value["order"], list):
        raise ValueError("PLAN_OUTPUT_CONTRACT")
    order = value["order"]
    if any(not isinstance(item, str) for item in order) or len(order) != len(ids) or set(order) != set(ids):
        raise ValueError("PLAN_OUTPUT_IDS")
    positions = {name: index for index, name in enumerate(order)}
    if any(positions[dep] >= positions[name] for name, after in dependencies.items() for dep in after):
        raise ValueError("PLAN_OUTPUT_DEPENDENCIES")
    return order


def _exact_plan(ids: list[str], dependencies: dict[str, list[str]]) -> list[str]:
    """Stable Kahn topological sort in O(V+E); no network or inference."""
    from collections import deque
    indegree = {name: len(dependencies[name]) for name in ids}
    successors: dict[str, list[str]] = {name: [] for name in ids}
    for name in ids:
        for dep in dependencies[name]:
            successors[dep].append(name)
    ready = deque(name for name in ids if indegree[name] == 0)
    order: list[str] = []
    while ready:
        name = ready.popleft()
        order.append(name)
        for successor in successors[name]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                ready.append(successor)
    if len(order) != len(ids):
        raise ValueError("PLAN_CYCLIC_DEPENDENCIES")
    return validate_plan_order({"order": order}, ids, dependencies)


def _read_verified_output(adapter: Any, result: dict[str, Any], *, max_bytes: int) -> bytes:
    relative = str(result.get("output") or "")
    share = Path(adapter.share).resolve()
    path = (share / Path(relative.replace("/", os.sep))).resolve()
    if not relative or not path.is_relative_to(share) or not path.is_file():
        raise ValueError("LIGHT_OUTPUT_PATH")
    size = path.stat().st_size
    if not 0 < size <= max_bytes or size != result.get("bytes"):
        raise ValueError("LIGHT_OUTPUT_SIZE")
    with path.open("rb") as source:
        raw = source.read(max_bytes + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != result.get("sha256"):
        raise ValueError("LIGHT_OUTPUT_HASH")
    return raw


def _stage_text(adapter: Any, text: str) -> tuple[str, str]:
    raw = text.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    share = Path(adapter.share)
    relative = "incoming/light_text/" + digest + ".txt"
    target = share / Path(relative.replace("/", os.sep))
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return relative, digest
    temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(raw)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return relative, digest


def _validation_receipt(response: dict[str, Any], task_type: str, *, accepted: bool, reason: str) -> None:
    from .worker_offload_policy import _atomic_json
    path = response.get("receipt_path")
    if not path:
        raise ValueError("LIGHT_DISPATCH_RECEIPT_MISSING")
    _atomic_json(Path(str(path) + ".validation.json"), {
        "task_type": task_type, "job_id": response.get("job_id"),
        "transport_status": response.get("status"), "output_accepted": accepted,
        "validation_reason": reason, "local_llm_used": False,
    })


def execute_light_task(root: Path | str, task: dict[str, Any], *, adapter: Any = None) -> dict[str, Any]:
    """Only explicit types enter the worker lane; free text is never classified by length."""
    task_type = str(task.get("type") or "") if isinstance(task, dict) else ""
    if task_type not in TASK_TYPES:
        return {"ok": False, "reason": "UNSUPPORTED_LIGHT_TASK_TYPE", "local_llm_used": False}
    try:
        if task_type == "plan_order_exact":
            ids, dependencies = _plan_contract(task)
            order = _exact_plan(ids, dependencies)
            return {"ok": True, "text": "\n".join(f"{index}. {name}" for index, name in enumerate(order, 1)),
                    "value": {"order": order}, "task_type": task_type,
                    "execution_location": "local_deterministic", "algorithm": "kahn_topological_sort",
                    "provider": "deterministic", "model": None, "local_llm_used": False,
                    "remote_dispatch_performed": False, "local_fallback_performed": False}
        if task_type == "plan_order":
            ids, dependencies = _plan_contract(task)
            prompt = (
                'Return only JSON {"order":["id",...]}. Use every supplied id exactly once. '
                'Every id listed in after must occur before that task. No text or extra keys. Tasks: '
                + json.dumps(task["tasks"], ensure_ascii=True, separators=(",", ":"))
            )
            if len(prompt) > 2000:
                raise ValueError("PLAN_PROMPT_LIMIT")
            spec = {"op": "ollama", "prompt": prompt}
        else:
            if set(task) != {"type", "text"} or not isinstance(task["text"], str):
                raise ValueError("TEXT_TASK_CONTRACT")
            text = task["text"]
            if not text or len(text.encode("utf-8")) > MAX_TEXT_BYTES or "\x00" in text:
                raise ValueError("TEXT_TASK_SIZE_OR_ENCODING")
            spec = {"op": "python" if task_type == "text_statistics" else "preprocess",
                    "input": "incoming/light_text/pending.txt", "input_sha256": "0" * 64}
    except (TypeError, ValueError, UnicodeError) as exc:
        return {"ok": False, "reason": str(exc), "local_llm_used": False}

    if adapter is None:
        from .distributed_worker_adapter_a351 import DistributedWorkerAdapter
        adapter = DistributedWorkerAdapter(Path(root))
    response: dict[str, Any] = {}
    try:
        if task_type != "plan_order":
            # Probe the existing transport before accessing SMB for a new input.
            # The adapter rechecks admission under its single dispatch lock.
            import time
            from .worker_offload_policy import resource_admission
            before = time.monotonic()
            health = adapter.status()
            admission = resource_admission(spec, health, probe_seconds=time.monotonic() - before)
            if not health.get("eligible") or not admission.get("allowed"):
                return {"ok": False, "reason": "WORKER_TEXT_STAGING_REFUSED",
                        "admission": admission, "local_llm_used": False}
            relative, digest = _stage_text(adapter, text)
            spec.update(input=relative, input_sha256=digest)
        response = adapter.execute(spec, allow_local_fallback=False)
        if response.get("status") != "ACK_COMPLETE":
            return {"ok": False, "reason": str(response.get("status") or "WORKER_DISPATCH_FAILED"),
                    "worker": response, "local_llm_used": False}
        result = dict(response.get("result") or {})
        if task_type == "plan_order":
            raw = _read_verified_output(adapter, result, max_bytes=2048)
            order = validate_plan_order(json.loads(raw.decode("utf-8")), ids, dependencies)
            value = {"order": order}
            rendered = "\n".join(f"{index}. {name}" for index, name in enumerate(order, 1))
        elif task_type == "text_statistics":
            # UTF-8-sig and universal-newline semantics are part of the fixed op.
            decoded = text[1:] if text.startswith("\ufeff") else text
            decoded = decoded.replace("\r\n", "\n").replace("\r", "\n")
            value = {"characters": len(decoded), "words": len(decoded.split()), "lines": len(decoded.splitlines())}
            if any(type(result.get(key)) is not int or result[key] != expected for key, expected in value.items()):
                raise ValueError("TEXT_STATISTICS_OUTPUT_MISMATCH")
            rendered = f"{value['characters']} caracteres; {value['words']} palavras; {value['lines']} linhas."
        else:
            decoded = text[1:] if text.startswith("\ufeff") else text
            decoded = decoded.replace("\r\n", "\n").replace("\r", "\n")
            expected = ("\n".join(line.rstrip() for line in decoded.splitlines()) + "\n")
            raw = _read_verified_output(adapter, result, max_bytes=MAX_TEXT_BYTES * 2 + 2)
            # Windows Path.write_text may materialize LF as CRLF.
            actual = raw.decode("utf-8").replace("\r\n", "\n")
            if actual != expected:
                raise ValueError("TEXT_NORMALIZATION_OUTPUT_MISMATCH")
            value, rendered = {"text": expected}, expected
        _validation_receipt(response, task_type, accepted=True, reason="DETERMINISTIC_CONTRACT_PASSED")
        return {"ok": True, "text": rendered, "value": value, "task_type": task_type,
                "worker": response, "execution_location": "remote",
                "model": result.get("model"), "local_llm_used": False}
    except Exception as exc:
        reason = f"{type(exc).__name__}:{exc}"[:240]
        if response.get("status") == "ACK_COMPLETE":
            try:
                _validation_receipt(response, task_type, accepted=False, reason=reason)
            except Exception:
                pass
        return {"ok": False, "reason": reason, "worker": response,
                "local_llm_used": False, "local_fallback_performed": False}
