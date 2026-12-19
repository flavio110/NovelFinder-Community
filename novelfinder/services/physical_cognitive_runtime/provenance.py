from __future__ import annotations
import hashlib
import json
from threading import RLock
from .models import ProvenanceRecord


def stable_hash(value) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class ProvenanceDAG:
    def __init__(self) -> None:
        self._lock = RLock()
        self._nodes: dict[str, ProvenanceRecord] = {}
        self._children: dict[str, set[str]] = {}

    def add(self, node_id: str, node_type: str, payload, parents: list[str] | None = None, metadata=None) -> ProvenanceRecord:
        parents = list(parents or [])
        with self._lock:
            for p in parents:
                if p not in self._nodes:
                    raise KeyError(f"unknown provenance parent: {p}")
            rec = ProvenanceRecord(node_id=node_id, node_type=node_type, parents=parents,
                                   payload_hash=stable_hash(payload), metadata=dict(metadata or {}))
            self._nodes[node_id] = rec
            for p in parents:
                self._children.setdefault(p, set()).add(node_id)
            return rec

    def descendants(self, node_id: str) -> set[str]:
        out: set[str] = set()
        stack = [node_id]
        while stack:
            cur = stack.pop()
            for child in self._children.get(cur, set()):
                if child not in out:
                    out.add(child); stack.append(child)
        return out
