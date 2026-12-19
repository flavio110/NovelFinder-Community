from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adaptive_resource_broker_a113 import AdaptiveResourceBroker
from .completion_focus_a113 import load_focus, resource_policy
from .completion_store_a113 import CompletionStore, WorkItem

VERSION = "A1.13-code-worker-1"

FORBIDDEN_TARGET_MARKERS = (
    ".env", "api_credentials", "credential", "secret", "password", "token_store", "stable_manifest",
    "release_manifest", "license", "private_key", "id_rsa", "cookies",
)
ALLOWED_SUFFIXES = {".py", ".json", ".toml", ".yaml", ".yml", ".md", ".txt"}

# Directory prefixes the autonomous rewriter must NEVER mutate. tests/ is here so
# the rewriter can never edit the tests that define its own success criteria
# (the "make the test green by weakening the test" attack); data/ etc. are
# runtime/state, not code. This is the MUTATION boundary -- distinct from, and
# stronger than, the routing filters elsewhere. (Safety hardening 2026-09-16.)
BLOCKED_TARGET_PREFIXES = (
    "tests/", "data/", "backups/", "venv/", ".venv/", ".venv_", "sidecars/",
    "releases/", "release/", "dist/", "build/", "__pycache__/", "models/", "external/",
)

# The safety "spine": the modules that ARE the autonomous engine. It must never
# rewrite these -- otherwise a single applied patch could weaken the very gate
# that approved it (rewrite the gate to disable the gate). The machine does not
# maintain itself; a human maintains the machine, and the machine maintains the
# REST of the app (dubbing, translation, books, media, ...). Matched by BASENAME
# PATTERN so the whole engine family is covered even as new suffixed variants
# appear -- an explicit list would silently leave gaps (e.g. completion_queue_
# authority / completion_process_authority were missed by the first list).
# (Safety hardening 2026-09-16, per adversarial security review.)
_SPINE_PATTERNS = tuple(re.compile(p) for p in (
    r"^completion_.*\.py$",                  # todo o motor completion_*
    r"^codex_solo_.*\.py$",                  # os autoruns
    r"^transactional_.*\.py$",               # apply + authority transacional
    r"^autonomous_authority_issuer.*\.py$",  # emissor de autoridade
    r"^unified_policy_authority.*\.py$",     # a autoridade de politica/policy
    r"^completion_signal_bridge.*\.py$",     # a propria ponte
    r"^installation_integrity\.py$",         # o proprio verificador de integridade
))


def is_protected_target(rel: str) -> bool:
    """True if a relative path is off-limits to the autonomous rewriter (blocked
    directory or a module that IS the autonomous engine/its safety spine).
    Shared by every mutation/selection boundary so the rule is enforced
    identically everywhere."""
    low = str(rel or "").replace("\\", "/").casefold().lstrip("./")
    if low.startswith(BLOCKED_TARGET_PREFIXES):
        return True
    base = low.rsplit("/", 1)[-1]
    return any(pat.match(base) for pat in _SPINE_PATTERNS)

CODE_SYSTEM = """You are the NovelFinder focused code repair worker.
Return JSON only. Do not reveal chain-of-thought. Do not include credentials or secrets.
Propose the smallest exact text replacements needed to address the described problem.
Never bypass authentication, CAPTCHA, DRM, rate limits, provider restrictions, or access controls.
Do not modify credential stores, .env files, release/stable manifests, or private keys.
Every replacement must contain an exact non-empty OLD snippet copied verbatim from the supplied source and a NEW snippet.
Schema:
{
  "summary":"short",
  "replacements":[{"path":"relative/path.py","old":"exact existing text","new":"replacement text"}],
  "expected_effect":"short",
  "confidence":0.0
}
"""


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def _safe_rel(root: Path, raw: str) -> Path | None:
    root_resolved = root.resolve()
    rel = Path(str(raw or "").replace("\\", "/"))
    if rel.is_absolute():
        # Accept an absolute path only if it lies under root, relativizing it so
        # the SAME suffix/forbidden/protected checks below still apply. Discovery
        # and eligibility (has_authoritative_python_hint) already accept absolute
        # .py paths under root, so target resolution must agree -- otherwise the
        # engine reports SOLO_CODE_FRAGMENT_SOURCE_UNAVAILABLE for targets it
        # should resolve. (Spine consistency fix 2026-09-16; every protection
        # still runs against the relativized path.)
        try:
            rel = rel.resolve().relative_to(root_resolved)
        except (ValueError, OSError):
            return None
    if ".." in rel.parts or rel.suffix.lower() not in ALLOWED_SUFFIXES:
        return None
    low = str(rel).casefold()
    if any(marker in low for marker in FORBIDDEN_TARGET_MARKERS):
        return None
    # Mutation-boundary denylist: blocked dirs (tests/, data/, ...) and spine modules.
    if is_protected_target(str(rel)):
        return None
    path = (root / rel).resolve()
    try:
        path.relative_to(root_resolved)
    except ValueError:
        return None
    return path


def _clip_source(text: str, error_text: str, limit: int = 50) -> str:
    if len(text) <= limit:
        return text
    terms = []
    for token in str(error_text or "").replace("(", " ").replace(")", " ").replace(":", " ").split():
        if len(token) >= 4 and token.isidentifier():
            terms.append(token)
    for term in terms[:12]:
        idx = text.find(term)
        if idx >= 0:
            start = max(0, idx - limit // 2)
            return text[start : start + limit]
    return text[:limit]


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, default=str), encoding="utf-8")
    os.replace(temp, path)


def _update_item(store: CompletionStore, item: dict[str, Any], metadata: dict[str, Any]) -> None:
    store.upsert(WorkItem(
        work_id=str(item.get("work_id") or ""), domain=str(item.get("domain") or "code"),
        project_id=str(item.get("project_id") or ""), stage=str(item.get("stage") or ""),
        state=str(item.get("state") or "discovered"), priority=float(item.get("priority") or 0),
        source=str(item.get("source") or ""), summary=str(item.get("summary") or ""),
        error_hash=str(item.get("error_hash") or ""), error_text=str(item.get("error_text") or ""),
        attempts=int(item.get("attempts") or 0), external_dependency=bool(item.get("external_dependency")),
        estimated_cost_usd=float(item.get("estimated_cost_usd") or 0),
        input_fingerprint=str(item.get("input_fingerprint") or ""), metadata=metadata,
    ))


class FocusedCodeWorker:
    def __init__(self, root: Path | str, store: CompletionStore) -> None:
        self.root = Path(root).resolve()
        self.store = store

    def execute(self, work_id: str) -> dict[str, Any]:
        item = self.store.get(work_id)
        if not item:
            return {"status": "NOT_FOUND", "work_id": work_id}
        focus = load_focus(self.root)
        policy = policy_dynamic_value('dyn_2a52b8036ba5a462f6f8c053', resource_policy(focus, work_id))
        metadata = dict(item.get("metadata") or {})
        focused = bool(policy.get("focused"))
        if focused and not policy.get("auto_apply_validated_code"):
            return {"status": "AUTO_APPLY_DISABLED", "work_id": work_id}
        if not focused:
            confidence = float(metadata.get("ai_confidence") or 0.0)
            priority = float(item.get("priority") or 0.0)
            if confidence < 0.85 or priority < 85.0:
                return {"status": "BACKGROUND_GATE_NOT_MET", "work_id": work_id, "confidence": confidence, "priority": priority, "required_confidence": 0.85, "required_priority": 85.0}
        targets = [str(x) for x in (metadata.get("ai_target_files") or []) if str(x).strip()]
        if not targets:
            return {"status": "NO_TARGET_FILES", "work_id": work_id}
        source_blocks: list[dict[str, Any]] = []
        for rel in targets[:4]:
            path = _safe_rel(self.root, rel)
            if not path or not path.exists() or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8-sig")
            except Exception:
                continue
            source_blocks.append({
                "path": str(path.relative_to(self.root)).replace("\\", "/"),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "content": _clip_source(text, str(item.get("error_text") or "")),
            })
        if not source_blocks:
            return {"status": "NO_SAFE_TARGET", "work_id": work_id}
        if not focused:
            background_paths = [self.root / block["path"] for block in source_blocks]
            target_tests = self._target_tests(background_paths)
            try:
                probe = subprocess.run([sys.executable, "-c", "import pytest"], cwd=str(self.root), capture_output=True, text=True, timeout=30)
                pytest_available = probe.returncode == 0
            except Exception:
                pytest_available = False
            if not target_tests or not pytest_available:
                return {"status": "BACKGROUND_REQUIRES_FOCUS", "work_id": work_id, "reason": "background_auto_apply_requires_related_tests_and_pytest", "target_test_count": len(target_tests), "pytest_available": pytest_available}

        broker_settings = {
            "allow_paid_external": bool(policy.get("allow_paid_external", False)),
            "automatic_paid": bool(policy.get("automatic_paid", False)),
            "max_cost_per_task_usd": float(policy.get("max_cost_per_task_usd") or 0.0),
            "max_cost_per_hour_usd": float(policy.get("max_cost_per_hour_usd") or 0.0),
            "max_cost_per_day_usd": float(policy.get("max_cost_per_day_usd") or 0.0),
            "max_identical_paid_retry": int(policy.get("max_identical_paid_retry") or 2),
            "local_first_when_efficient": not bool(policy.get("prefer_external_when_faster")),
            "existing_paid_capacity_first": True,
            "max_output_tokens": 1800,
        }
        broker = AdaptiveResourceBroker(self.root, self.store, broker_settings)
        user = json.dumps({
            "work": {
                "summary": item.get("summary"), "stage": item.get("stage"), "state": item.get("state"),
                "error": str(item.get("error_text") or "")[:2400], "diagnosis": metadata.get("ai_diagnosis"),
                "next_action": metadata.get("ai_next_action"), "validation": metadata.get("ai_validation"),
            },
            "sources": source_blocks,
        }, ensure_ascii=False, indent=2)
        proposal, ai_meta = broker.ask_json(work_id, system=CODE_SYSTEM, user=user, role="code", task_priority=max(90.0, float(item.get("priority") or 0.0)))
        validated = self._validate_proposal(proposal, source_blocks)
        if not validated["ok"]:
            self.store.bump_attempt(work_id, error_hash=validated["error_hash"], error_text=validated["reason"])
            return {"status": "PROPOSAL_REJECTED", "work_id": work_id, "reason": validated["reason"], "provider": ai_meta}
        return self._apply_transaction(work_id, item, metadata, validated["replacements"], proposal, ai_meta)

    def _validate_proposal(self, proposal: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, Any]:
        source_map = {
            str(x["path"]): x
            for x in sources
        }

        replacements = []

        rejection_counts = {
            "not_dict": 0,
            "unsafe_or_unknown_path": 0,
            "empty_old": 0,
            "old_too_large": 0,
            "new_too_large": 0,
            "unchanged": 0,
            "read_failed": 0,
            "old_not_found": 0,
            "old_not_unique": 0,
        }

        inspected = 0

        for change in (
            proposal.get("replacements")
            or []
        )[:6]:

            inspected += 1

            if not isinstance(change, dict):
                rejection_counts[
                    "not_dict"
                ] += 1
                continue

            rel = str(
                change.get("path") or ""
            ).replace("\\", "/")

            old = str(
                change.get("old") or ""
            )

            new = str(
                change.get("new") or ""
            )

            path = _safe_rel(
                self.root,
                rel,
            )

            if (
                not path
                or rel not in source_map
            ):
                rejection_counts[
                    "unsafe_or_unknown_path"
                ] += 1
                continue

            if not old:
                rejection_counts[
                    "empty_old"
                ] += 1
                continue

            if len(old) > 16000:
                rejection_counts[
                    "old_too_large"
                ] += 1
                continue

            if len(new) > 20000:
                rejection_counts[
                    "new_too_large"
                ] += 1
                continue

            if old == new:
                rejection_counts[
                    "unchanged"
                ] += 1
                continue

            try:
                current = path.read_text(
                    encoding="utf-8-sig"
                )
            except Exception:
                rejection_counts[
                    "read_failed"
                ] += 1
                continue

            occurrences = current.count(old)

            if occurrences == 0:
                rejection_counts[
                    "old_not_found"
                ] += 1
                continue

            if occurrences != 1:
                rejection_counts[
                    "old_not_unique"
                ] += 1
                continue

            replacements.append({
                "path": rel,
                "old": old,
                "new": new,
            })

        if not replacements:

            active = {
                key: value
                for key, value
                in rejection_counts.items()
                if value
            }

            reason = (
                "No exact, unique, safe replacement "
                "survived validation."
                f" inspected={inspected};"
                f" rejection_counts={active}"
            )

            return {
                "ok": False,
                "reason": reason,
                "error_hash": hashlib.sha256(
                    reason.encode(
                        "utf-8",
                        "replace",
                    )
                ).hexdigest(),
                "rejection_counts": active,
                "inspected": inspected,
            }

        return {
            "ok": True,
            "replacements": replacements,
            "rejection_counts": {
                key: value
                for key, value
                in rejection_counts.items()
                if value
            },
            "inspected": inspected,
        }

    def _apply_transaction(self, work_id: str, item: dict[str, Any], metadata: dict[str, Any], replacements: list[dict[str, str]], proposal: dict[str, Any], ai_meta: dict[str, Any]) -> dict[str, Any]:
        stamp = utc_stamp()
        backup_root = self.root / "backups" / "a113_completion" / stamp
        candidate_root = self.root / "data" / "work_control" / "a113_candidates" / work_id / stamp
        touched: dict[Path, str] = {}
        before_hash: dict[str, str] = {}
        try:
            for change in replacements:
                path = _safe_rel(self.root, change["path"])
                assert path is not None
                if path not in touched:
                    original = path.read_text(encoding="utf-8-sig")
                    touched[path] = original
                    before_hash[change["path"]] = hashlib.sha256(path.read_bytes()).hexdigest()
                original = touched[path]
                touched[path] = original.replace(change["old"], change["new"], 1)

            for path, new_text in touched.items():
                rel = path.relative_to(self.root)
                backup = backup_root / rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup)
                candidate = candidate_root / rel
                candidate.parent.mkdir(parents=True, exist_ok=True)
                candidate.write_text(new_text, encoding="utf-8")
                if path.suffix.lower() == ".py":
                    ast.parse(new_text, filename=str(path))

            # Commit candidate text atomically before integration tests; rollback on any failure.
            for path, new_text in touched.items():
                temp = path.with_suffix(path.suffix + ".a113.tmp")
                temp.write_text(new_text, encoding="utf-8")
                os.replace(temp, path)

            validation = self._validate_live(list(touched))
            if not validation["passed"]:
                self._rollback(touched, backup_root)
                reason = "validation_failed: " + "; ".join(validation.get("failures") or [])[:3000]
                err_hash = hashlib.sha256(reason.encode("utf-8", "replace")).hexdigest()
                self.store.bump_attempt(work_id, error_hash=err_hash, error_text=reason)
                self.store.emit(work_id, "code_rollback", {"validation": validation, "backup_root": str(backup_root)})
                return {"status": "ROLLED_BACK", "work_id": work_id, "validation": validation, "backup_root": str(backup_root), "provider": ai_meta}

            after_hash = {str(p.relative_to(self.root)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest() for p in touched}
            handoff = {
                "version": VERSION, "work_id": work_id, "status": "APPLIED_VALIDATED", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "proposal_summary": str(proposal.get("summary") or "")[:1000], "expected_effect": str(proposal.get("expected_effect") or "")[:1000],
                "provider": {k: v for k, v in ai_meta.items() if k not in {"tried"}},
                "files": [{"path": rel, "before_sha256": before_hash.get(rel), "after_sha256": after_hash.get(rel)} for rel in after_hash],
                "validation": validation, "backup_root": str(backup_root), "candidate_root": str(candidate_root),
                "raw_ai_response_persisted": False,
            }
            handoff_path = self.root / "data" / "diagnostics" / "a113_completion" / f"code_apply_{work_id}_{stamp}.json"
            _write_json(handoff_path, handoff)
            metadata.update({
                "last_code_apply": handoff, "last_code_apply_path": str(handoff_path), "last_code_apply_status": "APPLIED_VALIDATED",
            })
            _update_item(self.store, item, metadata)
            self.store.emit(work_id, "code_applied", {"handoff": str(handoff_path), "files": list(after_hash), "validation_grade": validation.get("grade")})
            return {"status": "APPLIED_VALIDATED", "work_id": work_id, "validation": validation, "handoff": str(handoff_path), "backup_root": str(backup_root), "provider": ai_meta}
        except Exception as exc:
            try:
                self._rollback(touched, backup_root)
            except Exception:
                pass
            reason = f"{type(exc).__name__}: {exc}"
            err_hash = hashlib.sha256(reason.encode("utf-8", "replace")).hexdigest()
            self.store.bump_attempt(work_id, error_hash=err_hash, error_text=reason)
            return {"status": "ROLLED_BACK_EXCEPTION", "work_id": work_id, "error": reason, "error_hash": err_hash, "backup_root": str(backup_root)}

    def _validate_live(self, paths: list[Path]) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        failures: list[str] = []
        python_files = [p for p in paths if p.suffix.lower() == ".py"]
        for path in python_files:
            result = subprocess.run([sys.executable, "-m", "py_compile", str(path)], cwd=str(self.root), capture_output=True, text=True, timeout=60)
            ok = result.returncode == 0
            checks.append({"kind": "py_compile", "path": str(path.relative_to(self.root)), "passed": ok, "returncode": result.returncode, "stderr": result.stderr[-1600:]})
            if not ok:
                failures.append(f"py_compile:{path.name}")
        test_files = self._target_tests(paths)
        pytest_available = False
        if test_files:
            try:
                probe = subprocess.run([sys.executable, "-c", "import pytest"], cwd=str(self.root), capture_output=True, text=True, timeout=30)
                pytest_available = probe.returncode == 0
            except Exception:
                pytest_available = False
        if test_files and not pytest_available:
            checks.append({"kind": "pytest_available", "passed": False, "informational": True, "reason": "pytest_not_installed_in_runtime"})
        if pytest_available:
            for test in test_files[:3]:
                try:
                    result = subprocess.run([sys.executable, "-m", "pytest", "-q", str(test)], cwd=str(self.root), capture_output=True, text=True, timeout=240)
                    ok = result.returncode == 0
                    checks.append({"kind": "pytest", "path": str(test.relative_to(self.root)), "passed": ok, "returncode": result.returncode, "stdout_tail": result.stdout[-2000:], "stderr_tail": result.stderr[-1200:]})
                    if not ok:
                        failures.append(f"pytest:{test.name}")
                except subprocess.TimeoutExpired:
                    checks.append({"kind": "pytest", "path": str(test.relative_to(self.root)), "passed": False, "timeout": True})
                    failures.append(f"pytest_timeout:{test.name}")
        passed = not failures
        grade = "compile_and_target_tests" if test_files and pytest_available and passed else "compile_only" if passed else "failed"
        return {"passed": passed, "grade": grade, "checks": checks, "failures": failures, "target_test_count": len(test_files), "pytest_available": pytest_available}

    def _target_tests(self, paths: list[Path]) -> list[Path]:
        tests = self.root / "tests"
        if not tests.exists():
            return []
        needles = set()
        for path in paths:
            needles.add(path.stem.casefold())
            try:
                needles.add(".".join(path.relative_to(self.root).with_suffix("").parts).casefold())
            except Exception:
                pass
        scored: list[tuple[int, Path]] = []
        for test in tests.glob("test_*.py"):
            try:
                text = test.read_text(encoding="utf-8-sig", errors="ignore").casefold()
            except Exception:
                continue
            score = sum(1 for needle in needles if needle and needle in text)
            if score:
                scored.append((score, test))
        scored.sort(key=lambda row: (-row[0], row[1].name))
        return [p for _, p in scored]

    def _rollback(self, touched: dict[Path, str], backup_root: Path) -> None:
        for path in touched:
            rel = path.relative_to(self.root)
            backup = backup_root / rel
            if backup.exists():
                temp = path.with_suffix(path.suffix + ".rollback.tmp")
                shutil.copy2(backup, temp)
                os.replace(temp, path)


def execute_focused_code(root: Path | str, store: CompletionStore, work_id: str) -> dict[str, Any]:
    return FocusedCodeWorker(root, store).execute(work_id)
