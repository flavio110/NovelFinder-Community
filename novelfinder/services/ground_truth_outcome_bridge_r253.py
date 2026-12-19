from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import hashlib
import importlib.util
import json
import math
import os
import shutil
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "LCF-R2.5.3-ground-truth-outcome-bridge"
DEFAULT_ROOT = derive_project_root()
ACCEPTED_SOURCES = ("unit_test", "execution", "tool_result", "math_physics_verifier", "gold_corpus")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "teacher_output_is_not_ground_truth": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "require_prompt_sha256": True,
    "require_response_sha256": True,
    "accepted_sources": list(ACCEPTED_SOURCES),
    "gold_corpus_min_match": 0.95,
    "reconcile_after_accept": True,
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha_text(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="replace")).hexdigest()


def canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as h:
        h.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        h.flush()
        try:
            os.fsync(h.fileno())
        except OSError:
            pass


def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot import module: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def user_text(item: Mapping[str, Any]) -> str:
    msgs = item.get("messages") or []
    if isinstance(msgs, list):
        for msg in reversed(msgs):
            if isinstance(msg, dict) and str(msg.get("role")) == "user":
                return str(msg.get("content") or "")
    return ""


def assistant_text(item: Mapping[str, Any]) -> str:
    return str(item.get("assistant_response") or "")


class GroundTruthOutcomeBridgeR253:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = self.root / "data" / "settings" / "ground_truth_outcome_bridge_r253.json"
        self.runtime_dir = self.root / "data" / "runtime" / "ground_truth_outcome_bridge_r253"
        self.diag_dir = self.root / "data" / "diagnostics" / "ground_truth_outcome_bridge_r253"
        self.inbox_dir = self.runtime_dir / "inbox"
        self.archive_dir = self.runtime_dir / "archive"
        self.rejected_dir = self.runtime_dir / "rejected"
        self.bridge_ledger = self.runtime_dir / "bridge_events.jsonl"
        self.processed_ledger = self.runtime_dir / "processed_outcomes.jsonl"
        self.latest_path = self.diag_dir / "outcome_bridge_latest.json"
        self.r252_path = self.root / "novelfinder" / "services" / "verified_experience_engine_r252.py"
        self.config = self._load_config()
        for p in (self.runtime_dir, self.diag_dir, self.inbox_dir, self.archive_dir, self.rejected_dir):
            p.mkdir(parents=True, exist_ok=True)
        self._check_prerequisites()
        mod = load_module(self.r252_path, f"novelfinder_r252_for_r253_{os.getpid()}_{id(self)}")
        self.engine = mod.VerifiedExperienceEngineR252(root=self.root)

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        existing = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(existing, dict):
            cfg.update(existing)
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["student_training_started"] = False
        cfg["automatic_weight_training"] = False
        if not self.config_path.exists():
            atomic_json(self.config_path, cfg)
        return cfg

    def _check_prerequisites(self) -> None:
        if not self.r252_path.exists():
            raise RuntimeError("R2.5.2.1 verified-experience service is required")
        recon = load_json(self.root / "data" / "diagnostics" / "verified_experience_r252" / "reconciliation_latest.json", {})
        if not isinstance(recon, dict) or str(recon.get("status")) != "PASS":
            raise RuntimeError("R2.5.2.1 PASS reconciliation is required")
        if int(recon.get("operational_smoke_experiences") or 0) < 6:
            raise RuntimeError("R2.5.2.1 historical smoke lineage reconciliation is required")
        # R2.5.12 lifecycle migration: verified non-smoke training candidates are now expected.
        # Their existence must not prevent the ground-truth bridge from restarting.
        if int(recon.get("candidate_for_training") or 0) < 0:
            raise RuntimeError("invalid negative training candidate count")
        if bool(recon.get("student_training_started")):
            raise RuntimeError("Student training must still be OFF")

    def pending(self) -> dict[str, dict[str, Any]]:
        return self.engine.pending()

    def experience_binding(self, experience_id: str) -> dict[str, Any]:
        item = self.pending().get(str(experience_id))
        if not item:
            raise KeyError("experience not found")
        prompt = user_text(item)
        response = assistant_text(item)
        return {
            "experience_id": str(experience_id),
            "role": item.get("role"),
            "teacher_model": item.get("teacher_model"),
            "prompt_sha256": sha_text(prompt),
            "response_sha256": sha_text(response),
            "raw_prompt_persisted_by_bridge": False,
            "raw_response_persisted_by_bridge": False,
            "operational_smoke": str(experience_id) in self.engine.operational_smoke_ids(),
        }

    def _processed(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for ev in load_jsonl(self.processed_ledger):
            oid = str(ev.get("outcome_id") or "")
            fp = str(ev.get("fingerprint") or "")
            if oid:
                out[oid] = fp
        return out

    def _last_bridge_hash(self) -> str | None:
        events = load_jsonl(self.bridge_ledger)
        if not events:
            return None
        return str(events[-1].get("event_hash") or "") or None

    def _append_bridge_event(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        base = {
            "schema": "novelfinder.ground_truth_outcome_bridge_event.r253",
            "created_at": utcnow(),
            **dict(payload),
            "previous_event_hash": self._last_bridge_hash(),
            "student_training_started": False,
        }
        clone = dict(base)
        base["event_hash"] = sha_text(canonical_json(clone))
        append_jsonl(self.bridge_ledger, base)
        return base

    def _normalize(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ValueError("outcome must be a JSON object")
        source = str(raw.get("source") or "")
        if source not in set(self.config.get("accepted_sources") or ACCEPTED_SOURCES):
            raise ValueError("unsupported automatic ground-truth source")
        verdict = str(raw.get("verdict") or "").upper()
        if verdict not in {"PASS", "FAIL"}:
            raise ValueError("verdict must be PASS or FAIL")
        outcome_id = str(raw.get("outcome_id") or "").strip()
        if not outcome_id:
            raise ValueError("outcome_id is required")
        experience_id = str(raw.get("experience_id") or "").strip()
        if not experience_id:
            raise ValueError("experience_id is required")
        producer = str(raw.get("producer") or "").strip()
        run_id = str(raw.get("producer_run_id") or "").strip()
        if not producer or not run_id:
            raise ValueError("producer and producer_run_id are required")
        details = raw.get("details") or {}
        if not isinstance(details, dict):
            raise ValueError("details must be a JSON object")
        return {
            "schema": "novelfinder.ground_truth_outcome.r253",
            "outcome_id": outcome_id,
            "experience_id": experience_id,
            "source": source,
            "verdict": verdict,
            "producer": producer,
            "producer_run_id": run_id,
            "prompt_sha256": str(raw.get("prompt_sha256") or "").lower(),
            "response_sha256": str(raw.get("response_sha256") or "").lower(),
            "details": details,
        }

    def _validate_binding(self, obj: Mapping[str, Any]) -> dict[str, Any]:
        binding = self.experience_binding(str(obj["experience_id"]))
        if bool(self.config.get("require_prompt_sha256", True)):
            if str(obj.get("prompt_sha256") or "").lower() != str(binding["prompt_sha256"]).lower():
                raise ValueError("prompt_sha256 does not bind to the target experience")
        if bool(self.config.get("require_response_sha256", True)):
            if str(obj.get("response_sha256") or "").lower() != str(binding["response_sha256"]).lower():
                raise ValueError("response_sha256 does not bind to the target experience")
        return binding

    def _validate_source_semantics(self, obj: Mapping[str, Any]) -> tuple[str, float, dict[str, Any]]:
        source = str(obj["source"])
        verdict = str(obj["verdict"])
        d = dict(obj.get("details") or {})
        normalized: dict[str, Any] = {"producer": obj.get("producer"), "producer_run_id": obj.get("producer_run_id")}
        if source == "unit_test":
            total = int(d.get("total") if d.get("total") is not None else -1)
            failed = int(d.get("failed") if d.get("failed") is not None else -1)
            if total < 1 or failed < 0 or failed > total:
                raise ValueError("unit_test requires total>=1 and 0<=failed<=total")
            expected = "PASS" if failed == 0 else "FAIL"
            if verdict != expected:
                raise ValueError("unit_test verdict conflicts with failed count")
            normalized.update({"total": total, "failed": failed})
            return verdict, 1.0, normalized
        if source == "execution":
            if "exit_code" not in d:
                raise ValueError("execution requires exit_code")
            exit_code = int(d["exit_code"])
            expected_exit = int(d.get("expected_exit_code", 0))
            expected = "PASS" if exit_code == expected_exit else "FAIL"
            if verdict != expected:
                raise ValueError("execution verdict conflicts with exit_code")
            normalized.update({"exit_code": exit_code, "expected_exit_code": expected_exit})
            return verdict, 1.0, normalized
        if source == "tool_result":
            if not isinstance(d.get("success"), bool):
                raise ValueError("tool_result requires boolean success")
            expected = "PASS" if bool(d["success"]) else "FAIL"
            if verdict != expected:
                raise ValueError("tool_result verdict conflicts with success")
            normalized.update({"success": bool(d["success"]), "tool_name_sha256": sha_text(str(d.get("tool_name") or "")) if d.get("tool_name") else None})
            return verdict, 1.0, normalized
        if source == "math_physics_verifier":
            vs = str(d.get("verifier_status") or "").upper()
            if vs not in {"PASS", "FAIL"}:
                raise ValueError("math_physics_verifier requires verifier_status PASS/FAIL")
            if verdict != vs:
                raise ValueError("math_physics_verifier verdict conflicts with verifier_status")
            normalized.update({
                "verifier_status": vs,
                "numeric_ok": d.get("numeric_ok"),
                "dimensional_ok": d.get("dimensional_ok"),
                "symbolic_ok": d.get("symbolic_ok"),
            })
            return verdict, 1.0, normalized
        if source == "gold_corpus":
            if "match_score" not in d:
                raise ValueError("gold_corpus requires match_score")
            score = max(0.0, min(1.0, float(d["match_score"])))
            threshold = policy_dynamic_value('dyn_7ff2f0202c9aa0bc00f4e4ce', float(self.config.get("gold_corpus_min_match", 0.95)))
            expected = "PASS" if score >= threshold else "FAIL"
            if verdict != expected:
                raise ValueError("gold_corpus verdict conflicts with match_score threshold")
            normalized.update({"match_score": score, "threshold": threshold, "corpus_item_sha256": str(d.get("corpus_item_sha256") or "") or None})
            return verdict, score if verdict == "PASS" else 1.0, normalized
        raise ValueError("unsupported source")

    def ingest(self, raw: Mapping[str, Any], *, origin: str = "direct") -> dict[str, Any]:
        obj = self._normalize(raw)
        fingerprint = sha_text(canonical_json(obj))
        prior = self._processed()
        oid = str(obj["outcome_id"])
        if oid in prior:
            if prior[oid] != fingerprint:
                raise ValueError("outcome_id collision with different payload")
            return {"status": "DUPLICATE", "outcome_id": oid, "fingerprint": fingerprint, "evidence_recorded": False, "student_training_started": False}
        binding = self._validate_binding(obj)
        verdict, score, normalized_details = self._validate_source_semantics(obj)
        evidence_descriptor = canonical_json({
            "outcome_id": oid,
            "source": obj["source"],
            "producer": obj["producer"],
            "producer_run_id": obj["producer_run_id"],
            "details": normalized_details,
        })
        ev = self.engine.record_evidence(
            str(obj["experience_id"]), verdict,
            source=str(obj["source"]), score=float(score),
            evidence=evidence_descriptor, auto=True,
            details={
                "r253_outcome_id": oid,
                "r253_outcome_fingerprint": fingerprint,
                "producer_sha256": sha_text(str(obj["producer"])),
                "producer_run_id_sha256": sha_text(str(obj["producer_run_id"])),
                "binding_prompt_sha256": binding["prompt_sha256"],
                "binding_response_sha256": binding["response_sha256"],
                "operational_smoke": binding["operational_smoke"],
                **normalized_details,
            },
        )
        processed = {
            "schema": "novelfinder.ground_truth_outcome_processed.r253",
            "created_at": utcnow(),
            "outcome_id": oid,
            "fingerprint": fingerprint,
            "experience_id": obj["experience_id"],
            "source": obj["source"],
            "verdict": verdict,
            "evidence_event_id": ev.get("id"),
            "origin": origin,
        }
        append_jsonl(self.processed_ledger, processed)
        self._append_bridge_event({
            "event": "OUTCOME_ACCEPTED",
            "outcome_id": oid,
            "fingerprint": fingerprint,
            "experience_id": obj["experience_id"],
            "source": obj["source"],
            "verdict": verdict,
            "evidence_event_id": ev.get("id"),
            "origin": origin,
            "raw_outcome_persisted": False,
        })
        decision = None
        if bool(self.config.get("reconcile_after_accept", True)):
            recon = self.engine.reconcile(run_auto=False)
            decision = (recon.get("decisions") or {}).get(str(obj["experience_id"])) if isinstance(recon, dict) else None
        result = {
            "status": "ACCEPTED",
            "outcome_id": oid,
            "experience_id": obj["experience_id"],
            "source": obj["source"],
            "verdict": verdict,
            "score": round(float(score), 6),
            "fingerprint": fingerprint,
            "evidence_event_id": ev.get("id"),
            "operational_smoke": binding["operational_smoke"],
            "decision": decision,
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.latest_path, result)
        return result

    def ingest_file(self, path: Path | str, *, origin: str = "file") -> dict[str, Any]:
        p = Path(path)
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        return self.ingest(raw, origin=origin)

    def process_inbox(self) -> dict[str, Any]:
        accepted = 0
        duplicates = 0
        rejected = 0
        results: list[dict[str, Any]] = []
        for p in sorted(self.inbox_dir.glob("*.json")):
            try:
                out = self.ingest_file(p, origin="inbox")
                status = str(out.get("status"))
                target_dir = self.archive_dir
                if status == "ACCEPTED": accepted += 1
                elif status == "DUPLICATE": duplicates += 1
                else: accepted += 1
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / p.name
                if target.exists():
                    target = target_dir / f"{p.stem}_{uuid.uuid4().hex[:8]}{p.suffix}"
                os.replace(p, target)
                results.append({"file": p.name, "status": status, "outcome_id": out.get("outcome_id")})
            except Exception as exc:
                rejected += 1
                err = {"file": p.name, "status": "REJECTED", "reason": type(exc).__name__, "error_sha256": sha_text(str(exc))}
                self._append_bridge_event({"event": "OUTCOME_REJECTED", **err, "raw_outcome_persisted": False})
                target = self.rejected_dir / p.name
                if target.exists():
                    target = self.rejected_dir / f"{p.stem}_{uuid.uuid4().hex[:8]}{p.suffix}"
                os.replace(p, target)
                results.append(err)
        payload = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "PASS" if rejected == 0 else "PARTIAL",
            "accepted": accepted,
            "duplicates": duplicates,
            "rejected": rejected,
            "processed": accepted + duplicates + rejected,
            "results": results,
            "student_training_started": False,
        }
        atomic_json(self.diag_dir / "inbox_processing_latest.json", payload)
        return payload

    def audit_chain(self) -> dict[str, Any]:
        prev = None
        errors: list[str] = []
        checked = 0
        for ev in load_jsonl(self.bridge_ledger):
            if ev.get("previous_event_hash") != prev:
                errors.append(f"bridge_prev_mismatch_at_{checked}")
            expected = str(ev.get("event_hash") or "")
            clone = dict(ev); clone.pop("event_hash", None)
            actual = sha_text(canonical_json(clone))
            if expected != actual:
                errors.append(f"bridge_hash_mismatch_at_{checked}")
            prev = expected or None
            checked += 1
        evidence_audit = self.engine.audit_chain()
        if str(evidence_audit.get("status")) != "PASS":
            errors.append("r252_evidence_chain_failed")
        return {"status": "PASS" if not errors else "FAIL", "bridge_events": checked, "r252_evidence_events": evidence_audit.get("checked_events", 0), "errors": errors}

    def status(self) -> dict[str, Any]:
        latest_recon = load_json(self.engine.decision_latest, {})
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "candidate_only": True,
            "math_physics_primary_foundation": True,
            "accepted_sources": list(self.config.get("accepted_sources") or []),
            "cryptographic_experience_binding": True,
            "outcome_idempotency": True,
            "source_semantic_validation": True,
            "raw_outcome_persisted": False,
            "teacher_output_is_not_ground_truth": True,
            "inbox_files": len(list(self.inbox_dir.glob("*.json"))),
            "processed_outcomes": len(load_jsonl(self.processed_ledger)),
            "bridge_chain_audit": self.audit_chain(),
            "last_decision_counts": latest_recon.get("decision_counts", {}) if isinstance(latest_recon, dict) else {},
            "candidate_for_training": latest_recon.get("candidate_for_training", 0) if isinstance(latest_recon, dict) else 0,
            "student_training_started": False,
            "automatic_weight_training": False,
        }


def emit_outcome(root: Path | str, *, experience_id: str, source: str, verdict: str, producer: str, producer_run_id: str, details: Mapping[str, Any], outcome_id: str | None = None) -> Path:
    """Producer API: write a cryptographically bound outcome into the R2.5.3 inbox."""
    svc = GroundTruthOutcomeBridgeR253(root=root)
    binding = svc.experience_binding(experience_id)
    payload = {
        "schema": "novelfinder.ground_truth_outcome.r253",
        "outcome_id": outcome_id or uuid.uuid4().hex,
        "experience_id": experience_id,
        "source": source,
        "verdict": str(verdict).upper(),
        "producer": producer,
        "producer_run_id": producer_run_id,
        "prompt_sha256": binding["prompt_sha256"],
        "response_sha256": binding["response_sha256"],
        "details": dict(details),
    }
    path = svc.inbox_dir / f"{payload['outcome_id']}.json"
    atomic_json(path, payload)
    return path


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inspect-experience"); i.add_argument("experience_id")
    f = sub.add_parser("ingest-file"); f.add_argument("path")
    sub.add_parser("process-inbox")
    sub.add_parser("status")
    sub.add_parser("audit-chain")
    a = p.parse_args(argv)
    svc = GroundTruthOutcomeBridgeR253(root=a.root)
    if a.cmd == "inspect-experience": out = svc.experience_binding(a.experience_id)
    elif a.cmd == "ingest-file": out = svc.ingest_file(a.path)
    elif a.cmd == "process-inbox": out = svc.process_inbox()
    elif a.cmd == "audit-chain": out = svc.audit_chain()
    else: out = svc.status()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
