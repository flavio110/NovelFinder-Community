from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

"""Atomic, idempotent claim/lease/ACK authority for completion handoffs."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any


VERSION = "A1.13.12.10.13A-atomic-handoff-queue-1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_id(value: Any) -> str:
    token = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "").strip())[:120]
    if not token:
        raise ValueError("empty work id")
    return token


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


class AtomicHandoffQueue:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.base = self.root / "data" / "work_control" / "codex_solo_queue"
        self.inbox = self.base / "inbox"
        self.claimed = self.base / "claimed"
        self.completed = self.base / "completed"
        self.failed = self.base / "failed"
        for directory in (self.inbox, self.claimed, self.completed, self.failed):
            directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def fingerprint(payload: dict[str, Any]) -> str:
        selected = {
            "work_id": payload.get("work_id"), "requested_action": payload.get("requested_action"),
            "input_fingerprint": payload.get("input_fingerprint"), "source": payload.get("source"),
        }
        if (payload.get("requested_action") == "review_validated_candidate"
                and payload.get("candidate") and payload.get("receipt")):
            selected["candidate"] = payload["candidate"]
            selected["receipt"] = payload["receipt"]
        blob = json.dumps(selected, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()

    def enqueue(self, payload: dict[str, Any]) -> dict[str, Any]:
        work_id = _safe_id(payload.get("work_id"))
        fingerprint = self.fingerprint(payload)
        legacy_fingerprint = self.fingerprint({**payload, "candidate": None, "receipt": None})
        if fingerprint != legacy_fingerprint:
            # Preserve idempotency for reviews created before candidate identity
            # was part of the key. Old evidence is never rewritten or deleted.
            for directory in (self.inbox, self.claimed, self.completed):
                for previous in directory.glob(f"{work_id}__{legacy_fingerprint[:16]}*.json"):
                    value = _read(previous)
                    same_candidate = (
                        value.get("candidate") == payload.get("candidate")
                        and value.get("receipt") == payload.get("receipt")
                    )
                    if same_candidate or directory in (self.inbox, self.claimed) or not value:
                        return {"status": "ALREADY_CLAIMED_OR_COMPLETED",
                                "fingerprint": legacy_fingerprint}
        path = self.inbox / f"{work_id}__{fingerprint[:16]}.json"
        if path.exists():
            return {"status": "ALREADY_QUEUED", "path": str(path), "fingerprint": fingerprint}
        for directory in (self.claimed, self.completed):
            if any(directory.glob(f"{work_id}__{fingerprint[:16]}*.json")):
                return {"status": "ALREADY_CLAIMED_OR_COMPLETED", "fingerprint": fingerprint}
        body = {
            **payload, "version": VERSION, "queue_state": "queued", "work_id": work_id,
            "fingerprint": fingerprint, "queued_at": utc_now(), "attempt": int(payload.get("attempt") or 0),
            "raw_ai_response_persisted": False,
        }
        _atomic_json(path, body)
        return {"status": "QUEUED", "path": str(path), "fingerprint": fingerprint}

    def claim_next(
        self,
        worker_id: str,
        lease_seconds: int = 300,
        requested_actions: set[str] | None = None,
    ) -> dict[str, Any]:
        """Atomically claim the next compatible handoff.

        requested_actions is optional so all previous callers retain the old
        behaviour.  A filtered consumer never steals work belonging to another
        execution lane.
        """

        worker = policy_dynamic_value(
            'dyn_334eba56396bab29e7e78f84',
            _safe_id(worker_id),
        )

        allowed = {
            str(value or "").strip().casefold()
            for value in (
                requested_actions
                or set()
            )
            if str(value or "").strip()
        }

        for source in sorted(
            self.inbox.glob("*.json"),
            key=lambda p: (
                p.stat().st_mtime_ns,
                p.name,
            ),
        ):
            if allowed:
                preview = _read(source)

                action = str(
                    preview.get(
                        "requested_action"
                    )
                    or ""
                ).strip().casefold()

                if action not in allowed:
                    continue

            target = (
                self.claimed
                / f"{source.stem}__{worker}.json"
            )

            try:
                os.replace(
                    source,
                    target,
                )
            except (
                FileNotFoundError,
                PermissionError,
                OSError,
            ):
                continue

            payload = _read(
                target
            )

            payload.update({
                "queue_state": "claimed",
                "worker_id": worker,
                "claimed_at": utc_now(),
                "lease_until_epoch": (
                    time.time()
                    + max(
                        30,
                        int(
                            lease_seconds
                        ),
                    )
                ),
            })

            _atomic_json(
                target,
                payload,
            )

            return {
                "status": "CLAIMED",
                "path": str(target),
                "payload": payload,
            }

        return {
            "status": "EMPTY"
        }

    def acknowledge(self, claimed_path: Path | str, *, success: bool, result: dict[str, Any] | None = None) -> dict[str, Any]:
        source = Path(claimed_path)
        if source.parent.resolve() != self.claimed.resolve() or not source.is_file():
            return {"status": "INVALID_CLAIM"}
        payload = _read(source)
        payload.update({
            "queue_state": "completed" if success else "failed",
            "acknowledged_at": utc_now(), "result": dict(result or {}),
        })
        destination = (self.completed if success else self.failed) / source.name
        _atomic_json(source, payload)
        os.replace(source, destination)
        return {"status": "ACK_COMPLETE" if success else "ACK_FAILED", "path": str(destination)}

    def recover_expired(self, max_attempts: int = 3) -> dict[str, Any]:
        now = time.time()
        recovered = 0
        quarantined = 0
        for source in list(self.claimed.glob("*.json")):
            payload = _read(source)
            if float(payload.get("lease_until_epoch") or 0.0) > now:
                continue
            attempt = int(payload.get("attempt") or 0) + 1
            payload["attempt"] = attempt
            payload["recovered_at"] = utc_now()
            if attempt >= max(1, int(max_attempts)):
                payload["queue_state"] = "failed"
                payload["failure_reason"] = "lease_expired_retry_limit"
                _atomic_json(source, payload)
                os.replace(source, self.failed / source.name)
                quarantined += 1
                continue
            payload["queue_state"] = "queued"
            payload.pop("worker_id", None)
            payload.pop("lease_until_epoch", None)
            payload.pop("claimed_at", None)
            destination = self.inbox / (source.name.rsplit("__", 1)[0] + ".json")
            _atomic_json(source, payload)
            os.replace(source, destination)
            recovered += 1
        return {"status": "PASS", "recovered": recovered, "quarantined": quarantined}

    def reconcile_invalid_legacy_materializations(self) -> dict[str, Any]:
        """Retire only invalid handoffs produced by the old .15.17 bridge.

        This is intentionally narrow. A legitimate queue item is never touched.
        Evidence is preserved by moving the item to completed with an ACK result.
        """
        retired = 0
        retained = 0
        details: list[dict[str, Any]] = []

        for source in sorted(
            self.inbox.glob("*.json"),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
        ):
            payload = _read(source)

            legacy = (
                str(payload.get("materialized_by") or "")
                == "A1.13.13A.10.9.15.17"
            )
            requested_action = str(
                payload.get("requested_action") or ""
            ).strip()

            if not legacy or requested_action:
                retained += 1
                continue

            payload.update({
                "queue_state": "completed",
                "acknowledged_at": utc_now(),
                "result": {
                    "status": "RETIRED_INVALID_LEGACY_HANDOFF",
                    "reason": "a1517_generic_materialization_without_requested_action",
                    "reconciled_by": "A1.13.13A.10.9.15.19",
                },
            })

            destination = self.completed / source.name
            _atomic_json(source, payload)
            os.replace(source, destination)

            retired += 1
            details.append({
                "work_id": str(payload.get("work_id") or ""),
                "from": str(source),
                "to": str(destination),
            })

        return {
            "status": "PASS",
            "version": "A1.13.13A.10.9.15.19",
            "retired": retired,
            "retained": retained,
            "details": details,
            "counts": self.counts(),
        }

    def counts(self) -> dict[str, int]:
        return {
            "queued": len(list(self.inbox.glob("*.json"))),
            "claimed": len(list(self.claimed.glob("*.json"))),
            "completed": len(list(self.completed.glob("*.json"))),
            "failed": len(list(self.failed.glob("*.json"))),
        }
