from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = "LCF-R2.5.7-shadow-evidence-bindings"
REQUIRED_SELECTION_VERSION = "LCF-R2.5.6-evidence-producer-binding-selection"
R256_REQUIRED_SHA256 = "B9053A12A2BD39A6F591AD74BE3918977E527493E1103EBE3260B90294196EF6"
R254_REQUIRED_SHA256 = "6ED4E4811E24B75CAE2D2F1D866E88DC65CB78DAAF1F15E950E6ECDC61A13967"
DEFAULT_ROOT = derive_project_root()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": VERSION,
    "enabled": True,
    "local_only": True,
    "candidate_only": True,
    "shadow_binding_activation": True,
    "production_binding_activation": False,
    "source_mutation": False,
    "r253_forwarding": False,
    "attribution_certificate_required": True,
    "math_physics_primary_foundation": True,
    "student_training_started": False,
    "automatic_weight_training": False,
    "require_source_hash_match": True,
    "raw_output_persisted": False,
    "test_timeout_seconds": 120,
    "test_pool_default_max": 2,
}

ALLOWED_VERDICTS = {"PASS", "FAIL", "UNKNOWN"}
KIND_MODE = {
    "unit_test": "shadow_test_observer",
    "execution": "shadow_execution_wrapper",
    "tool_result": "shadow_result_receipt",
    "math_physics_verifier": "shadow_verifier_receipt",
    "gold_corpus": "shadow_reference_receipt",
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_text(text: str) -> str:
    return sha_bytes(str(text).encode("utf-8"))


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def load_json(path: Path, default: Any = None) -> Any:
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
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")) + "\n")
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass


def safe_under(root: Path, rel: str) -> Path | None:
    try:
        p = (root / Path(str(rel).replace("\\", "/").lstrip("./"))).resolve()
        p.relative_to(root.resolve())
        return p
    except Exception:
        return None


def parse_unittest_count(text: str) -> int:
    m = re.search(r"Ran\s+(\d+)\s+tests?", text, flags=re.I)
    return int(m.group(1)) if m else 0


def parse_failed_count(text: str, rc: int, total: int) -> int:
    failures = 0
    errors = 0
    mf = re.search(r"failures=(\d+)", text, flags=re.I)
    me = re.search(r"errors=(\d+)", text, flags=re.I)
    if mf:
        failures = int(mf.group(1))
    if me:
        errors = int(me.group(1))
    known = failures + errors
    if rc != 0 and known == 0:
        return 1 if total <= 0 else min(total, 1)
    return known


class ShadowEvidenceBindingsR257:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.selection_path = self.root / "data" / "diagnostics" / "evidence_producer_binding_selection_r256" / "selection_latest.json"
        self.r256_path = self.root / "novelfinder" / "services" / "evidence_producer_binding_selection_r256.py"
        self.r254_path = self.root / "novelfinder" / "services" / "real_producer_adapters_r254.py"
        self.config_path = self.root / "data" / "settings" / "shadow_evidence_bindings_r257.json"
        self.runtime_dir = self.root / "data" / "runtime" / "shadow_evidence_bindings_r257"
        self.diag_dir = self.root / "data" / "diagnostics" / "shadow_evidence_bindings_r257"
        self.registry_path = self.runtime_dir / "shadow_binding_registry.json"
        self.event_ledger = self.runtime_dir / "shadow_binding_events.jsonl"
        self.observation_ledger = self.runtime_dir / "shadow_observations.jsonl"
        self.receipt_inbox = self.runtime_dir / "receipts_inbox"
        self.receipt_archive = self.runtime_dir / "receipts_archive"
        self.receipt_rejected = self.runtime_dir / "receipts_rejected"
        self.latest_path = self.diag_dir / "shadow_bindings_latest.json"
        self.config = self._load_config()
        for p in (self.runtime_dir, self.diag_dir, self.receipt_inbox, self.receipt_archive, self.receipt_rejected):
            p.mkdir(parents=True, exist_ok=True)

    def _load_config(self) -> dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        old = load_json(self.config_path, {}) if self.config_path.exists() else {}
        if isinstance(old, dict):
            for key in ("test_timeout_seconds", "test_pool_default_max"):
                if key in old:
                    cfg[key] = old[key]
        cfg.update({
            "version": VERSION,
            "local_only": True,
            "candidate_only": True,
            "shadow_binding_activation": True,
            "production_binding_activation": False,
            "source_mutation": False,
            "r253_forwarding": False,
            "attribution_certificate_required": True,
            "math_physics_primary_foundation": True,
            "student_training_started": False,
            "automatic_weight_training": False,
            "raw_output_persisted": False,
            "require_source_hash_match": True,
        })
        return cfg

    def _selection(self) -> dict[str, Any]:
        data = load_json(self.selection_path, {})
        if not isinstance(data, dict) or str(data.get("version") or "") != REQUIRED_SELECTION_VERSION:
            raise RuntimeError("R2.5.6 selection_latest.json missing or version mismatch")
        if str(data.get("status") or "") != "PASS" or data.get("coverage_ok") is not True:
            raise RuntimeError("R2.5.6 selection must PASS with coverage")
        if bool(data.get("binding_activation")) or bool(data.get("source_mutation")) or bool(data.get("student_training_started")):
            raise RuntimeError("R2.5.6 selection contract was violated")
        selected = data.get("selected") if isinstance(data.get("selected"), list) else []
        if int(data.get("selected_count") or 0) != len(selected) or not selected:
            raise RuntimeError("R2.5.6 selected count is inconsistent")
        return data

    def _base_integrity(self) -> list[dict[str, Any]]:
        errors: list[dict[str, Any]] = []
        for label, path, expected in (
            ("r256", self.r256_path, R256_REQUIRED_SHA256),
            ("r254", self.r254_path, R254_REQUIRED_SHA256),
        ):
            if not path.is_file():
                errors.append({"error": f"{label}_missing"})
                continue
            current = sha_file(path)
            if current.casefold() != expected.casefold():
                errors.append({"error": f"{label}_source_drift", "current_sha256": current, "expected_sha256": expected})
        return errors

    def _last_event_hash(self) -> str | None:
        rows = load_jsonl(self.event_ledger)
        return str(rows[-1].get("event_hash") or "") or None if rows else None

    def _event(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        base = {
            "schema": "novelfinder.shadow_binding_event.r257",
            "created_at": utcnow(),
            **dict(payload),
            "previous_event_hash": self._last_event_hash(),
            "r253_forwarded": False,
            "student_training_started": False,
        }
        clone = dict(base)
        base["event_hash"] = sha_text(canonical_json(clone))
        append_jsonl(self.event_ledger, base)
        return base

    def _registry(self) -> dict[str, Any]:
        data = load_json(self.registry_path, {})
        return data if isinstance(data, dict) else {}

    def _binding_map(self) -> dict[str, dict[str, Any]]:
        registry = self._registry()
        out: dict[str, dict[str, Any]] = {}
        for item in registry.get("bindings") or []:
            if isinstance(item, dict) and item.get("binding_id"):
                out[str(item["binding_id"])] = item
        return out

    def activate(self) -> dict[str, Any]:
        errors = self._base_integrity()
        if errors:
            raise RuntimeError("base integrity failed: " + canonical_json(errors))
        selection = self._selection()
        bindings: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        for item in selection.get("selected") or []:
            if not isinstance(item, dict):
                continue
            source_path = str(item.get("source_path") or "")
            source = safe_under(self.root, source_path)
            if source is None or not source.is_file():
                raise RuntimeError("selected source missing or escapes root: " + source_path)
            current = sha_file(source)
            expected = str(item.get("source_sha256") or "").casefold()
            if not expected or current.casefold() != expected:
                raise RuntimeError("selected source drift: " + source_path)
            key = source_path.replace("\\", "/").casefold()
            if key in seen_paths:
                raise RuntimeError("duplicate selected source path: " + source_path)
            seen_paths.add(key)
            kind = str(item.get("kind") or "")
            if kind not in KIND_MODE:
                raise RuntimeError("unsupported selected kind: " + kind)
            binding_id = sha_text(canonical_json({
                "candidate_id": item.get("candidate_id"),
                "source_path": source_path,
                "source_sha256": current,
                "kind": kind,
                "selection_sha256": sha_file(self.selection_path),
            }))[:32]
            bindings.append({
                "binding_id": binding_id,
                "candidate_id": item.get("candidate_id"),
                "source_path": source_path,
                "source_sha256": current,
                "kind": kind,
                "mode": KIND_MODE[kind],
                "selection_class": item.get("selection_class"),
                "binding_utility": item.get("binding_utility"),
                "domains": item.get("domains") or [],
                "coverage_domain": item.get("coverage_domain"),
                "shadow_active": True,
                "production_active": False,
                "source_mutation": False,
                "r253_forwarding_allowed": False,
                "attribution_certificate_required": True,
                "student_training_started": False,
            })
        registry = {
            "schema": "novelfinder.shadow_binding_registry.r257",
            "version": VERSION,
            "created_at": utcnow(),
            "selection_sha256": sha_file(self.selection_path),
            "selection_project_fingerprint_sha256": selection.get("discovery_project_fingerprint_sha256"),
            "selected_count": len(bindings),
            "shadow_binding_active_count": len(bindings),
            "production_binding_active_count": 0,
            "r253_forwarding_count": 0,
            "source_mutation_count": 0,
            "bindings": bindings,
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.registry_path, registry)
        self._event({
            "event": "SHADOW_REGISTRY_ACTIVATED",
            "selection_sha256": registry["selection_sha256"],
            "selected_count": len(bindings),
            "shadow_binding_active_count": len(bindings),
            "production_binding_active_count": 0,
            "source_mutation_count": 0,
        })
        out = {
            "version": VERSION,
            "status": "PASS",
            "shadow_binding_registry": "ACTIVE",
            "selected_count": len(bindings),
            "shadow_binding_active_count": len(bindings),
            "production_binding_active_count": 0,
            "r253_forwarding_count": 0,
            "attribution_certificate_required": True,
            "source_mutation_count": 0,
            "student_training_started": False,
            "automatic_weight_training": False,
        }
        atomic_json(self.latest_path, out)
        return out

    def _sanitize_details(self, kind: str, details: Mapping[str, Any]) -> dict[str, Any]:
        allowed = {
            "unit_test": {"total", "failed", "errors", "exit_code", "suite_sha256", "stdout_sha256", "stderr_sha256", "elapsed_seconds", "timed_out"},
            "execution": {"exit_code", "expected_exit_code", "argv_sha256", "stdout_sha256", "stderr_sha256", "elapsed_seconds", "timed_out"},
            "tool_result": {"success", "tool_name_sha256", "result_fingerprint", "elapsed_seconds"},
            "math_physics_verifier": {"verifier_status", "numeric_ok", "dimensional_ok", "symbolic_ok", "verifier_fingerprint", "elapsed_seconds"},
            "gold_corpus": {"match_score", "corpus_item_sha256", "reference_sha256", "elapsed_seconds"},
        }.get(kind, set())
        return {str(k): v for k, v in dict(details).items() if str(k) in allowed}

    def record_observation(self, *, binding_id: str, verdict: str, details: Mapping[str, Any] | None = None, observation_id: str | None = None, experience_id: str | None = None, origin: str = "direct_shadow") -> dict[str, Any]:
        verdict = str(verdict).upper()
        if verdict not in ALLOWED_VERDICTS:
            raise ValueError("shadow verdict must be PASS, FAIL or UNKNOWN")
        binding = self._binding_map().get(str(binding_id))
        if not binding:
            raise KeyError("shadow binding not found")
        source = safe_under(self.root, str(binding.get("source_path") or ""))
        if source is None or not source.is_file():
            raise RuntimeError("shadow binding source missing")
        current = sha_file(source)
        if current.casefold() != str(binding.get("source_sha256") or "").casefold():
            raise RuntimeError("shadow binding source drift")
        clean = self._sanitize_details(str(binding.get("kind") or ""), details or {})
        oid = str(observation_id or sha_text(canonical_json({
            "binding_id": binding_id,
            "verdict": verdict,
            "details": clean,
            "experience_id": experience_id,
            "origin": origin,
        }))[:32])
        fingerprint = sha_text(canonical_json({
            "binding_id": binding_id,
            "verdict": verdict,
            "details": clean,
            "experience_id": experience_id,
            "origin": origin,
        }))
        for old in load_jsonl(self.observation_ledger):
            if str(old.get("observation_id") or "") == oid:
                if str(old.get("fingerprint") or "") != fingerprint:
                    raise RuntimeError("observation_id collision with different payload")
                return {"version": VERSION, "status": "DUPLICATE", "observation_id": oid, "r253_forwarded": False, "student_training_started": False}
        row = {
            "schema": "novelfinder.shadow_observation.r257",
            "created_at": utcnow(),
            "observation_id": oid,
            "fingerprint": fingerprint,
            "binding_id": binding_id,
            "candidate_id": binding.get("candidate_id"),
            "source_path": binding.get("source_path"),
            "source_sha256": binding.get("source_sha256"),
            "kind": binding.get("kind"),
            "verdict": verdict,
            "details": clean,
            "experience_id": str(experience_id) if experience_id else None,
            "origin": str(origin),
            "raw_output_persisted": False,
            "production_binding_active": False,
            "r253_forwarded": False,
            "r253_forwarding_block_reason": "ATTRIBUTION_CERTIFICATE_REQUIRED",
            "candidate_for_training": False,
            "student_training_started": False,
        }
        append_jsonl(self.observation_ledger, row)
        self._event({
            "event": "SHADOW_OBSERVATION_RECORDED",
            "observation_id": oid,
            "binding_id": binding_id,
            "kind": binding.get("kind"),
            "verdict": verdict,
            "observation_fingerprint": fingerprint,
            "experience_id_sha256": sha_text(str(experience_id)) if experience_id else None,
            "raw_output_persisted": False,
        })
        return {
            "version": VERSION,
            "status": "RECORDED",
            "observation_id": oid,
            "binding_id": binding_id,
            "kind": binding.get("kind"),
            "verdict": verdict,
            "r253_forwarded": False,
            "r253_forwarding_block_reason": "ATTRIBUTION_CERTIFICATE_REQUIRED",
            "candidate_for_training": False,
            "student_training_started": False,
        }

    def process_receipts(self) -> dict[str, Any]:
        accepted = duplicates = rejected = 0
        results: list[dict[str, Any]] = []
        for path in sorted(self.receipt_inbox.glob("*.json")):
            try:
                raw = load_json(path, {})
                if not isinstance(raw, dict) or str(raw.get("schema") or "") != "novelfinder.shadow_producer_receipt.r257":
                    raise ValueError("invalid shadow receipt schema")
                result = self.record_observation(
                    binding_id=str(raw.get("binding_id") or ""),
                    verdict=str(raw.get("verdict") or "UNKNOWN"),
                    details=raw.get("details") if isinstance(raw.get("details"), dict) else {},
                    observation_id=str(raw.get("observation_id") or "") or None,
                    experience_id=str(raw.get("experience_id") or "") or None,
                    origin="receipt_inbox",
                )
                if result.get("status") == "DUPLICATE":
                    duplicates += 1
                else:
                    accepted += 1
                dest = self.receipt_archive / path.name
                if dest.exists():
                    dest = self.receipt_archive / (path.stem + "-" + uuid.uuid4().hex[:8] + path.suffix)
                shutil.move(str(path), str(dest))
                results.append({"file": path.name, "status": result.get("status")})
            except Exception as exc:
                rejected += 1
                dest = self.receipt_rejected / path.name
                if dest.exists():
                    dest = self.receipt_rejected / (path.stem + "-" + uuid.uuid4().hex[:8] + path.suffix)
                try:
                    shutil.move(str(path), str(dest))
                except Exception:
                    pass
                results.append({"file": path.name, "status": "REJECTED", "error": f"{type(exc).__name__}: {exc}"})
        return {
            "version": VERSION,
            "status": "PASS" if rejected == 0 else "PARTIAL",
            "accepted": accepted,
            "duplicates": duplicates,
            "rejected": rejected,
            "processed": accepted + duplicates + rejected,
            "results": results,
            "r253_forwarding_count": 0,
            "student_training_started": False,
        }

    def run_test_pool(self, *, max_tests: int | None = None, timeout_seconds: int | None = None) -> dict[str, Any]:
        registry = self._registry()
        if str(registry.get("version") or "") != VERSION:
            raise RuntimeError("activate R2.5.7 shadow registry first")
        limit = policy_dynamic_value('dyn_8b1b03671dd1404604bdc7b4', int(max_tests if max_tests is not None else self.config.get("test_pool_default_max", 2)))
        timeout = policy_dynamic_value('dyn_71ec8b0193545f1d5d0e3f10', int(timeout_seconds if timeout_seconds is not None else self.config.get("test_timeout_seconds", 120)))
        tests = [x for x in registry.get("bindings") or [] if isinstance(x, dict) and x.get("kind") == "unit_test"][:max(0, limit)]
        results: list[dict[str, Any]] = []
        for binding in tests:
            source = safe_under(self.root, str(binding.get("source_path") or ""))
            if source is None or not source.is_file():
                results.append({"binding_id": binding.get("binding_id"), "status": "MISSING"})
                continue
            if sha_file(source).casefold() != str(binding.get("source_sha256") or "").casefold():
                results.append({"binding_id": binding.get("binding_id"), "status": "DRIFT"})
                continue
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["NOVELFINDER_R257_SHADOW"] = "1"
            env["NOVELFINDER_R257_NO_FORWARD"] = "1"
            started = time.monotonic()
            timed_out = False
            try:
                cp = subprocess.run(
                    [sys.executable, "-m", "unittest", str(binding.get("source_path"))],
                    cwd=str(self.root), shell=False, capture_output=True, text=True,
                    timeout=max(1, timeout), env=env,
                )
                rc = int(cp.returncode)
                stdout = cp.stdout or ""
                stderr = cp.stderr or ""
            except subprocess.TimeoutExpired as exc:
                rc = 124
                timed_out = True
                stdout = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
                stderr = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
            combined = stdout + "\n" + stderr
            total = parse_unittest_count(combined)
            failed = parse_failed_count(combined, rc, total)
            verdict = "PASS" if rc == 0 and total > 0 else "FAIL" if rc != 0 else "UNKNOWN"
            obs = self.record_observation(
                binding_id=str(binding.get("binding_id")), verdict=verdict,
                details={
                    "total": total,
                    "failed": failed,
                    "errors": 0,
                    "exit_code": rc,
                    "suite_sha256": binding.get("source_sha256"),
                    "stdout_sha256": sha_text(stdout),
                    "stderr_sha256": sha_text(stderr),
                    "elapsed_seconds": round(time.monotonic() - started, 6),
                    "timed_out": timed_out,
                },
                observation_id=sha_text(canonical_json({"binding": binding.get("binding_id"), "source": binding.get("source_sha256"), "rc": rc, "stdout": sha_text(stdout), "stderr": sha_text(stderr)}))[:32],
                origin="shadow_test_pool",
            )
            results.append({
                "binding_id": binding.get("binding_id"),
                "source_path": binding.get("source_path"),
                "status": verdict,
                "tests": total,
                "failed": failed,
                "exit_code": rc,
                "timed_out": timed_out,
                "observation_id": obs.get("observation_id"),
                "r253_forwarded": False,
            })
        payload = {
            "version": VERSION,
            "created_at": utcnow(),
            "status": "PASS" if results and all(x.get("status") == "PASS" for x in results) else "PARTIAL",
            "executed_bindings": len(results),
            "passed_bindings": sum(1 for x in results if x.get("status") == "PASS"),
            "results": results,
            "raw_output_persisted": False,
            "r253_forwarding_count": 0,
            "candidate_for_training": 0,
            "student_training_started": False,
        }
        atomic_json(self.diag_dir / "shadow_test_pool_latest.json", payload)
        return payload

    def audit_event_chain(self) -> dict[str, Any]:
        previous: str | None = None
        errors: list[dict[str, Any]] = []
        rows = load_jsonl(self.event_ledger)
        for idx, row in enumerate(rows):
            if row.get("previous_event_hash") != previous:
                errors.append({"index": idx, "error": "previous_event_hash_mismatch"})
            clone = dict(row)
            expected = str(clone.pop("event_hash", ""))
            actual = sha_text(canonical_json(clone))
            if expected != actual:
                errors.append({"index": idx, "error": "event_hash_mismatch"})
            previous = expected or None
        return {"status": "PASS" if not errors else "FAIL", "events": len(rows), "errors": errors}

    def audit(self) -> dict[str, Any]:
        errors = self._base_integrity()
        registry = self._registry()
        if str(registry.get("version") or "") != VERSION:
            errors.append({"error": "shadow_registry_missing_or_wrong_version"})
        try:
            selection = self._selection()
            current_selection_sha = sha_file(self.selection_path)
            if str(registry.get("selection_sha256") or "").casefold() != current_selection_sha.casefold():
                errors.append({"error": "selection_sha_drift", "current": current_selection_sha, "expected": registry.get("selection_sha256")})
            if int(registry.get("selected_count") or 0) != int(selection.get("selected_count") or 0):
                errors.append({"error": "selection_count_mismatch"})
        except Exception as exc:
            errors.append({"error": "selection_invalid", "detail": f"{type(exc).__name__}: {exc}"})
        checked = shadow_active = production_active = mutation_count = forwarding_count = 0
        for binding in registry.get("bindings") or []:
            if not isinstance(binding, dict):
                continue
            checked += 1
            if binding.get("shadow_active") is True:
                shadow_active += 1
            if binding.get("production_active") is True:
                production_active += 1
            if binding.get("source_mutation") is True:
                mutation_count += 1
            if binding.get("r253_forwarding_allowed") is True:
                forwarding_count += 1
            source = safe_under(self.root, str(binding.get("source_path") or ""))
            if source is None or not source.is_file():
                errors.append({"binding_id": binding.get("binding_id"), "error": "source_missing_or_escape"})
                continue
            current = sha_file(source)
            if current.casefold() != str(binding.get("source_sha256") or "").casefold():
                errors.append({"binding_id": binding.get("binding_id"), "source_path": binding.get("source_path"), "error": "source_hash_drift", "current_sha256": current, "expected_sha256": binding.get("source_sha256")})
        if production_active:
            errors.append({"error": "production_binding_activation_detected", "count": production_active})
        if mutation_count:
            errors.append({"error": "source_mutation_detected", "count": mutation_count})
        if forwarding_count:
            errors.append({"error": "r253_forwarding_enabled_without_attribution", "count": forwarding_count})
        chain = self.audit_event_chain()
        if chain.get("status") != "PASS":
            errors.append({"error": "shadow_event_chain_failed", "detail": chain.get("errors")})
        observations = load_jsonl(self.observation_ledger)
        return {
            "version": VERSION,
            "status": "PASS" if not errors else "DRIFT_OR_INVALID",
            "checked_shadow_bindings": checked,
            "shadow_binding_active_count": shadow_active,
            "production_binding_active_count": production_active,
            "source_mutation_count": mutation_count,
            "r253_forwarding_count": forwarding_count,
            "shadow_observation_count": len(observations),
            "event_chain": chain,
            "errors": errors,
            "student_training_started": False,
            "automatic_weight_training": False,
        }

    def status(self) -> dict[str, Any]:
        registry = self._registry()
        observations = load_jsonl(self.observation_ledger)
        audit = self.audit() if registry else {"status": "NO_REGISTRY", "checked_shadow_bindings": 0, "errors": []}
        kind_counts: dict[str, int] = {}
        for binding in registry.get("bindings") or []:
            if isinstance(binding, dict):
                kind = str(binding.get("kind") or "unknown")
                kind_counts[kind] = kind_counts.get(kind, 0) + 1
        obs_counts: dict[str, int] = {}
        for row in observations:
            kind = str(row.get("kind") or "unknown")
            obs_counts[kind] = obs_counts.get(kind, 0) + 1
        return {
            "version": VERSION,
            "enabled": True,
            "local_only": True,
            "candidate_only": True,
            "shadow_binding_activation": True,
            "production_binding_activation": False,
            "source_mutation": False,
            "math_physics_primary_foundation": True,
            "attribution_certificate_required": True,
            "r253_forwarding": False,
            "selected_count": registry.get("selected_count", 0) if isinstance(registry, dict) else 0,
            "shadow_binding_active_count": registry.get("shadow_binding_active_count", 0) if isinstance(registry, dict) else 0,
            "binding_kind_counts": kind_counts,
            "shadow_observation_count": len(observations),
            "shadow_observation_kind_counts": obs_counts,
            "r253_forwarding_count": 0,
            "candidate_for_training": 0,
            "audit": audit,
            "student_training_started": False,
            "automatic_weight_training": False,
        }

    def attribution_status(self) -> dict[str, Any]:
        return {
            "version": VERSION,
            "status": "BLOCKED_ATTRIBUTION_CERTIFICATE_REQUIRED",
            "r253_forwarding": False,
            "reason": "R2.5.7 observes producer outcomes but cannot claim that a project-wide outcome verified a specific teacher experience without causal attribution.",
            "next": "R2.5.8_CAUSAL_EXPERIENCE_ARTIFACT_ATTRIBUTION",
            "student_training_started": False,
        }


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["activate", "audit", "status", "process-receipts", "test-pool", "attribution-status", "record"])
    p.add_argument("--root", default=str(DEFAULT_ROOT))
    p.add_argument("--max-tests", type=int, default=None)
    p.add_argument("--timeout-seconds", type=int, default=None)
    p.add_argument("--binding-id", default="")
    p.add_argument("--verdict", default="UNKNOWN")
    p.add_argument("--details-json", default="{}")
    p.add_argument("--experience-id", default="")
    args = p.parse_args(argv)
    svc = ShadowEvidenceBindingsR257(args.root)
    if args.command == "activate":
        out = svc.activate()
    elif args.command == "audit":
        out = svc.audit()
    elif args.command == "status":
        out = svc.status()
    elif args.command == "process-receipts":
        out = svc.process_receipts()
    elif args.command == "test-pool":
        out = svc.run_test_pool(max_tests=args.max_tests, timeout_seconds=args.timeout_seconds)
    elif args.command == "attribution-status":
        out = svc.attribution_status()
    else:
        try:
            details = json.loads(args.details_json)
        except Exception:
            details = {}
        out = svc.record_observation(binding_id=args.binding_id, verdict=args.verdict, details=details if isinstance(details, dict) else {}, experience_id=args.experience_id or None)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    status = str(out.get("status") or out.get("audit", {}).get("status") or "PASS")
    return 0 if status in {"PASS", "RECORDED", "DUPLICATE", "NO_REGISTRY", "PARTIAL", "BLOCKED_ATTRIBUTION_CERTIFICATE_REQUIRED"} else 4


if __name__ == "__main__":
    raise SystemExit(main())
