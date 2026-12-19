from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from novelfinder.services.xml_safety import parse_untrusted_xml
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "LCF-R2.5.4-real-producer-adapters"
DEFAULT_ROOT = derive_project_root()
RECEIPT_KINDS = ("unit_test", "execution", "tool_result", "math_physics_verifier", "gold_corpus")

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "math_physics_primary_foundation": True,
    "teacher_output_is_not_ground_truth": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "shell_execution": False,
    "require_cwd_under_root": True,
    "execution_timeout_seconds": 180,
    "gold_corpus_min_match": 0.95,
    "raw_stdout_persisted": False,
    "raw_stderr_persisted": False,
    "raw_receipt_persisted": False,
    "accepted_receipt_kinds": list(RECEIPT_KINDS),
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_text(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="replace")).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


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


def under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


def normalize_text(text: str) -> str:
    return " ".join(str(text or "").casefold().split())


class RealProducerAdaptersR254:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.config_path = self.root / "data" / "settings" / "real_producer_adapters_r254.json"
        self.runtime_dir = self.root / "data" / "runtime" / "real_producer_adapters_r254"
        self.diag_dir = self.root / "data" / "diagnostics" / "real_producer_adapters_r254"
        self.receipt_inbox = self.runtime_dir / "receipts_inbox"
        self.receipt_archive = self.runtime_dir / "receipts_archive"
        self.receipt_rejected = self.runtime_dir / "receipts_rejected"
        self.event_ledger = self.runtime_dir / "producer_adapter_events.jsonl"
        self.latest_path = self.diag_dir / "producer_adapter_latest.json"
        self.r253_path = self.root / "novelfinder" / "services" / "ground_truth_outcome_bridge_r253.py"
        self.config = self._load_config()
        for p in (self.runtime_dir, self.diag_dir, self.receipt_inbox, self.receipt_archive, self.receipt_rejected):
            p.mkdir(parents=True, exist_ok=True)
        if not self.r253_path.exists():
            raise RuntimeError("R2.5.3 ground-truth bridge is required")
        mod = load_module(self.r253_path, f"novelfinder_r253_for_r254_{os.getpid()}_{id(self)}")
        self.r253 = mod
        self.bridge = mod.GroundTruthOutcomeBridgeR253(root=self.root)
        audit = self.bridge.audit_chain()
        if str(audit.get("status")) != "PASS":
            raise RuntimeError("R2.5.3 bridge chain audit must PASS")

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        old = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(old, dict):
            cfg.update(old)
        cfg["version"] = VERSION
        cfg["local_only"] = True
        cfg["candidate_only"] = True
        cfg["student_training_started"] = False
        cfg["automatic_weight_training"] = False
        cfg["shell_execution"] = False
        if not self.config_path.exists():
            atomic_json(self.config_path, cfg)
        return cfg

    def _last_event_hash(self) -> str | None:
        rows = load_jsonl(self.event_ledger)
        return str(rows[-1].get("event_hash") or "") or None if rows else None

    def _event(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        base = {
            "schema": "novelfinder.real_producer_adapter_event.r254",
            "created_at": utcnow(),
            **dict(payload),
            "previous_event_hash": self._last_event_hash(),
            "student_training_started": False,
        }
        clone = dict(base)
        base["event_hash"] = sha_text(canonical_json(clone))
        append_jsonl(self.event_ledger, base)
        return base

    def _run_id(self, producer: str, supplied: str | None) -> str:
        return str(supplied or f"{producer}-{uuid.uuid4().hex}")

    def _outcome_id(self, experience_id: str, source: str, producer: str, producer_run_id: str, details: Mapping[str, Any]) -> str:
        return sha_text(canonical_json({
            "experience_id": experience_id,
            "source": source,
            "producer": producer,
            "producer_run_id": producer_run_id,
            "details": dict(details),
        }))[:32]

    def _accept(self, *, experience_id: str, source: str, verdict: str, producer: str, producer_run_id: str, details: Mapping[str, Any], observation_mode: str) -> dict[str, Any]:
        binding = self.bridge.experience_binding(experience_id)
        oid = self._outcome_id(experience_id, source, producer, producer_run_id, details)
        payload = {
            "schema": "novelfinder.ground_truth_outcome.r253",
            "outcome_id": oid,
            "experience_id": experience_id,
            "source": source,
            "verdict": str(verdict).upper(),
            "producer": producer,
            "producer_run_id": producer_run_id,
            "prompt_sha256": binding["prompt_sha256"],
            "response_sha256": binding["response_sha256"],
            "details": dict(details),
        }
        result = self.bridge.ingest(payload, origin=f"r254:{observation_mode}")
        self._event({
            "event": "GROUND_TRUTH_FORWARDED",
            "experience_id": experience_id,
            "source": source,
            "verdict": str(verdict).upper(),
            "producer_sha256": sha_text(producer),
            "producer_run_id_sha256": sha_text(producer_run_id),
            "outcome_id": oid,
            "r253_status": result.get("status"),
            "observation_mode": observation_mode,
            "raw_receipt_persisted": False,
        })
        out = {
            "version": VERSION,
            "status": "PASS",
            "adapter_source": source,
            "experience_id": experience_id,
            "outcome_id": oid,
            "verdict": str(verdict).upper(),
            "r253_status": result.get("status"),
            "decision": result.get("decision"),
            "operational_smoke": result.get("operational_smoke"),
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.latest_path, out)
        return out

    def record_unit_test(self, *, experience_id: str, total: int, failed: int, producer: str, producer_run_id: str | None = None, suite_sha256: str | None = None, observation_mode: str = "internal_receipt") -> dict[str, Any]:
        total = int(total); failed = int(failed)
        if total < 1 or failed < 0 or failed > total:
            raise ValueError("unit-test adapter requires total>=1 and 0<=failed<=total")
        run_id = self._run_id(producer, producer_run_id)
        details = {"total": total, "failed": failed, "suite_sha256": suite_sha256}
        return self._accept(experience_id=experience_id, source="unit_test", verdict="PASS" if failed == 0 else "FAIL", producer=producer, producer_run_id=run_id, details=details, observation_mode=observation_mode)

    def ingest_junit(self, *, experience_id: str, junit_xml: Path | str, producer: str = "r254-junit", producer_run_id: str | None = None) -> dict[str, Any]:
        p = Path(junit_xml)
        if not p.exists():
            raise FileNotFoundError(str(p))
        tree = parse_untrusted_xml(p)
        root = tree.getroot()
        suites = [root] if root.tag.endswith("testsuite") else [n for n in root.iter() if n.tag.endswith("testsuite")]
        total = 0; failed = 0
        for s in suites:
            total += int(float(s.attrib.get("tests", 0) or 0))
            failed += int(float(s.attrib.get("failures", 0) or 0)) + int(float(s.attrib.get("errors", 0) or 0))
        if total < 1:
            raise ValueError("JUnit XML contains no tests")
        return self.record_unit_test(experience_id=experience_id, total=total, failed=failed, producer=producer, producer_run_id=producer_run_id, suite_sha256=sha_file(p), observation_mode="junit_xml")

    def run_execution(self, *, experience_id: str, argv: Sequence[str], producer: str = "r254-execution", producer_run_id: str | None = None, cwd: Path | str | None = None, expected_exit_code: int = 0, timeout_seconds: int | None = None) -> dict[str, Any]:
        args = [str(x) for x in argv if str(x)]
        if not args:
            raise ValueError("execution argv is empty")
        work = Path(cwd) if cwd is not None else self.root
        if bool(self.config.get("require_cwd_under_root", True)) and not under(work, self.root):
            raise ValueError("execution cwd must stay under NovelFinder root")
        timeout = policy_dynamic_value('dyn_8e3dc90c68c179d824a08b36', int(timeout_seconds or self.config.get("execution_timeout_seconds", 180)))
        started = datetime.now(timezone.utc)
        try:
            cp = subprocess.run(args, cwd=str(work), shell=False, capture_output=True, text=True, timeout=timeout)
            exit_code = int(cp.returncode)
            timed_out = False
            stdout_sha = sha_text(cp.stdout or "")
            stderr_sha = sha_text(cp.stderr or "")
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            timed_out = True
            stdout_sha = sha_text((exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or ""))
            stderr_sha = sha_text((exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or ""))
        expected = int(expected_exit_code)
        run_id = self._run_id(producer, producer_run_id)
        details = {"exit_code": exit_code, "expected_exit_code": expected}
        out = self._accept(experience_id=experience_id, source="execution", verdict="PASS" if exit_code == expected else "FAIL", producer=producer, producer_run_id=run_id, details=details, observation_mode="direct_subprocess")
        out["execution_observation"] = {
            "argv_sha256": sha_text("\x1f".join(args)),
            "cwd_sha256": sha_text(str(work.resolve())),
            "stdout_sha256": stdout_sha,
            "stderr_sha256": stderr_sha,
            "timed_out": timed_out,
            "raw_stdout_persisted": False,
            "raw_stderr_persisted": False,
            "elapsed_seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 6),
        }
        atomic_json(self.latest_path, out)
        return out

    def record_tool_result(self, *, experience_id: str, success: bool, tool_name: str, producer: str, producer_run_id: str | None = None, result_fingerprint: str | None = None, observation_mode: str = "internal_receipt") -> dict[str, Any]:
        run_id = self._run_id(producer, producer_run_id)
        details = {"success": bool(success), "tool_name": str(tool_name), "result_fingerprint": result_fingerprint}
        return self._accept(experience_id=experience_id, source="tool_result", verdict="PASS" if success else "FAIL", producer=producer, producer_run_id=run_id, details=details, observation_mode=observation_mode)

    def record_math_physics(self, *, experience_id: str, verifier_status: str, producer: str, producer_run_id: str | None = None, numeric_ok: bool | None = None, dimensional_ok: bool | None = None, symbolic_ok: bool | None = None, verifier_fingerprint: str | None = None, observation_mode: str = "internal_verifier") -> dict[str, Any]:
        vs = str(verifier_status).upper()
        if vs not in {"PASS", "FAIL"}:
            raise ValueError("verifier_status must be PASS or FAIL")
        run_id = self._run_id(producer, producer_run_id)
        details = {"verifier_status": vs, "numeric_ok": numeric_ok, "dimensional_ok": dimensional_ok, "symbolic_ok": symbolic_ok, "verifier_fingerprint": verifier_fingerprint}
        return self._accept(experience_id=experience_id, source="math_physics_verifier", verdict=vs, producer=producer, producer_run_id=run_id, details=details, observation_mode=observation_mode)

    def verify_gold_corpus(self, *, experience_id: str, reference_file: Path | str, producer: str = "r254-gold-corpus", producer_run_id: str | None = None) -> dict[str, Any]:
        p = Path(reference_file)
        if not p.exists():
            raise FileNotFoundError(str(p))
        item = self.bridge.pending().get(str(experience_id))
        if not item:
            raise KeyError("experience not found")
        ref = p.read_text(encoding="utf-8-sig", errors="replace")
        response = str(item.get("assistant_response") or "")
        a = normalize_text(response); b = normalize_text(ref)
        score = 1.0 if a == b and a else SequenceMatcher(a=a, b=b, autojunk=False).ratio()
        threshold = policy_dynamic_value('dyn_f86da65c6e9098c082ab1fac', float(self.bridge.config.get("gold_corpus_min_match", self.config.get("gold_corpus_min_match", 0.95))))
        verdict = "PASS" if score >= threshold else "FAIL"
        run_id = self._run_id(producer, producer_run_id)
        details = {"match_score": float(score), "corpus_item_sha256": sha_file(p)}
        out = self._accept(experience_id=experience_id, source="gold_corpus", verdict=verdict, producer=producer, producer_run_id=run_id, details=details, observation_mode="local_gold_compare")
        out["match_score"] = round(float(score), 6)
        atomic_json(self.latest_path, out)
        return out

    def ingest_receipt(self, raw: Mapping[str, Any], *, origin: str = "receipt") -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ValueError("receipt must be object")
        kind = str(raw.get("kind") or raw.get("source") or "")
        if kind not in set(self.config.get("accepted_receipt_kinds") or RECEIPT_KINDS):
            raise ValueError("unsupported receipt kind")
        eid = str(raw.get("experience_id") or "").strip()
        producer = str(raw.get("producer") or "").strip()
        run_id = str(raw.get("producer_run_id") or "").strip() or None
        d = raw.get("details") or {}
        if not eid or not producer or not isinstance(d, dict):
            raise ValueError("receipt requires experience_id, producer and details")
        if kind == "unit_test":
            return self.record_unit_test(experience_id=eid, total=int(d.get("total", -1)), failed=int(d.get("failed", -1)), producer=producer, producer_run_id=run_id, suite_sha256=d.get("suite_sha256"), observation_mode=origin)
        if kind == "execution":
            if "exit_code" not in d:
                raise ValueError("execution receipt requires exit_code")
            expected = int(d.get("expected_exit_code", 0)); exit_code = int(d["exit_code"])
            details = {"exit_code": exit_code, "expected_exit_code": expected}
            return self._accept(experience_id=eid, source="execution", verdict="PASS" if exit_code == expected else "FAIL", producer=producer, producer_run_id=self._run_id(producer, run_id), details=details, observation_mode=origin)
        if kind == "tool_result":
            if not isinstance(d.get("success"), bool):
                raise ValueError("tool receipt requires boolean success")
            return self.record_tool_result(experience_id=eid, success=bool(d["success"]), tool_name=str(d.get("tool_name") or ""), producer=producer, producer_run_id=run_id, result_fingerprint=d.get("result_fingerprint"), observation_mode=origin)
        if kind == "math_physics_verifier":
            return self.record_math_physics(experience_id=eid, verifier_status=str(d.get("verifier_status") or ""), producer=producer, producer_run_id=run_id, numeric_ok=d.get("numeric_ok"), dimensional_ok=d.get("dimensional_ok"), symbolic_ok=d.get("symbolic_ok"), verifier_fingerprint=d.get("verifier_fingerprint"), observation_mode=origin)
        if kind == "gold_corpus":
            score = float(d.get("match_score"))
            threshold = policy_dynamic_value('dyn_c71909932f92bcfc9df20fd4', float(self.bridge.config.get("gold_corpus_min_match", 0.95)))
            details = {"match_score": score, "corpus_item_sha256": str(d.get("corpus_item_sha256") or "") or None}
            return self._accept(experience_id=eid, source="gold_corpus", verdict="PASS" if score >= threshold else "FAIL", producer=producer, producer_run_id=self._run_id(producer, run_id), details=details, observation_mode=origin)
        raise ValueError("unsupported receipt kind")

    def process_receipts(self) -> dict[str, Any]:
        accepted = duplicates = rejected = 0
        results: list[dict[str, Any]] = []
        for p in sorted(self.receipt_inbox.glob("*.json")):
            try:
                raw = json.loads(p.read_text(encoding="utf-8-sig"))
                out = self.ingest_receipt(raw, origin="producer_receipt_inbox")
                if str(out.get("r253_status")) == "DUPLICATE": duplicates += 1
                else: accepted += 1
                target = self.receipt_archive / p.name
                if target.exists(): target = self.receipt_archive / f"{p.stem}_{uuid.uuid4().hex[:8]}.json"
                os.replace(p, target)
                results.append({"file": p.name, "status": out.get("status"), "r253_status": out.get("r253_status"), "outcome_id": out.get("outcome_id")})
            except Exception as exc:
                rejected += 1
                err = {"file": p.name, "status": "REJECTED", "reason": type(exc).__name__, "error_sha256": sha_text(str(exc))}
                self._event({"event": "RECEIPT_REJECTED", **err, "raw_receipt_persisted": False})
                target = self.receipt_rejected / p.name
                if target.exists(): target = self.receipt_rejected / f"{p.stem}_{uuid.uuid4().hex[:8]}.json"
                os.replace(p, target)
                results.append(err)
        report = {"version": VERSION, "created_at": utcnow(), "status": "PASS" if rejected == 0 else "PARTIAL", "accepted": accepted, "duplicates": duplicates, "rejected": rejected, "processed": accepted + duplicates + rejected, "results": results, "student_training_started": False}
        atomic_json(self.diag_dir / "receipt_processing_latest.json", report)
        return report

    def audit_chain(self) -> dict[str, Any]:
        prev = None; errors: list[str] = []; checked = 0
        for ev in load_jsonl(self.event_ledger):
            if ev.get("previous_event_hash") != prev: errors.append(f"producer_prev_mismatch_at_{checked}")
            expected = str(ev.get("event_hash") or "")
            clone = dict(ev); clone.pop("event_hash", None)
            actual = sha_text(canonical_json(clone))
            if expected != actual: errors.append(f"producer_hash_mismatch_at_{checked}")
            prev = expected or None; checked += 1
        r253 = self.bridge.audit_chain()
        if str(r253.get("status")) != "PASS": errors.append("r253_chain_failed")
        return {"status": "PASS" if not errors else "FAIL", "producer_events": checked, "r253_bridge_events": r253.get("bridge_events", 0), "r252_evidence_events": r253.get("r252_evidence_events", 0), "errors": errors}

    def status(self) -> dict[str, Any]:
        b = self.bridge.status()
        return {
            "version": VERSION,
            "enabled": bool(self.config.get("enabled", True)),
            "local_only": True,
            "candidate_only": True,
            "math_physics_primary_foundation": True,
            "adapters": list(RECEIPT_KINDS),
            "direct_execution_shell": False,
            "cryptographic_experience_binding_via_r253": True,
            "receipt_inbox_files": len(list(self.receipt_inbox.glob("*.json"))),
            "producer_events": len(load_jsonl(self.event_ledger)),
            "r253_processed_outcomes": b.get("processed_outcomes", 0),
            "chain_audit": self.audit_chain(),
            "candidate_for_training": b.get("candidate_for_training", 0),
            "teacher_output_is_not_ground_truth": True,
            "student_training_started": False,
            "automatic_weight_training": False,
        }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("audit")
    sub.add_parser("process-receipts")
    j = sub.add_parser("junit"); j.add_argument("experience_id"); j.add_argument("xml"); j.add_argument("--producer", default="r254-junit"); j.add_argument("--run-id")
    x = sub.add_parser("run-execution"); x.add_argument("experience_id"); x.add_argument("--producer", default="r254-execution"); x.add_argument("--run-id"); x.add_argument("--cwd"); x.add_argument("--expected-exit", type=int, default=0); x.add_argument("--timeout", type=int); x.add_argument("argv", nargs=argparse.REMAINDER)
    t = sub.add_parser("tool"); t.add_argument("experience_id"); t.add_argument("success"); t.add_argument("tool_name"); t.add_argument("--producer", required=True); t.add_argument("--run-id"); t.add_argument("--result-fingerprint")
    m = sub.add_parser("math"); m.add_argument("experience_id"); m.add_argument("verifier_status"); m.add_argument("--producer", required=True); m.add_argument("--run-id"); m.add_argument("--numeric-ok"); m.add_argument("--dimensional-ok"); m.add_argument("--symbolic-ok"); m.add_argument("--verifier-fingerprint")
    g = sub.add_parser("gold"); g.add_argument("experience_id"); g.add_argument("reference_file"); g.add_argument("--producer", default="r254-gold-corpus"); g.add_argument("--run-id")
    a = p.parse_args(argv)
    svc = RealProducerAdaptersR254(root=a.root)
    if a.cmd == "status": out = svc.status()
    elif a.cmd == "audit": out = svc.audit_chain()
    elif a.cmd == "process-receipts": out = svc.process_receipts()
    elif a.cmd == "junit": out = svc.ingest_junit(experience_id=a.experience_id, junit_xml=a.xml, producer=a.producer, producer_run_id=a.run_id)
    elif a.cmd == "run-execution":
        args = list(a.argv)
        if args and args[0] == "--": args = args[1:]
        out = svc.run_execution(experience_id=a.experience_id, argv=args, producer=a.producer, producer_run_id=a.run_id, cwd=a.cwd, expected_exit_code=a.expected_exit, timeout_seconds=a.timeout)
    elif a.cmd == "tool": out = svc.record_tool_result(experience_id=a.experience_id, success=str(a.success).lower() in {"1","true","yes","sim","pass"}, tool_name=a.tool_name, producer=a.producer, producer_run_id=a.run_id, result_fingerprint=a.result_fingerprint)
    elif a.cmd == "math":
        cv=lambda v: None if v is None else str(v).lower() in {"1","true","yes","sim","pass"}
        out = svc.record_math_physics(experience_id=a.experience_id, verifier_status=a.verifier_status, producer=a.producer, producer_run_id=a.run_id, numeric_ok=cv(a.numeric_ok), dimensional_ok=cv(a.dimensional_ok), symbolic_ok=cv(a.symbolic_ok), verifier_fingerprint=a.verifier_fingerprint)
    else: out = svc.verify_gold_corpus(experience_id=a.experience_id, reference_file=a.reference_file, producer=a.producer, producer_run_id=a.run_id)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
